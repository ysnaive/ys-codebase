"""職責:隔離載入_ScopedModuleFinder、yscb.<mod>.sdk虛擬命名空間與模組槽狀態機;不管池。
信任:Honest-but-Buggy;路徑防symlink,yscb.<mod>.sdk驗直接依賴DAG;描述符經契約驗證。
並發:先放_lock再取load_lock跑鉤,以epoch與in_flight防復活。
"""

from __future__ import annotations

from abc import ABC
import builtins
import dataclasses
from collections import deque
from dataclasses import dataclass, field, replace
from enum import Enum
import hashlib
import importlib
import inspect
from importlib.abc import MetaPathFinder
from importlib.machinery import ModuleSpec, PathFinder, SourceFileLoader
from importlib.util import spec_from_file_location
import os
from pathlib import Path
import sys
import threading
import time
import types
from typing import Callable, ClassVar, Mapping, Optional, Protocol, Sequence, TypeVar, cast, overload
import uuid

from core.execution.event import CausalLineage, EventMetadata, TaskLocalOutbox
from core.execution.lifecycle import ContainerState, LifoResourceStack, WorkerContainerLifecycle
from core.filesystem.space import SpaceFileEntry
from core.execution.runtime.cli_contracts import (
    CORE_MODULE_ID,
    MODULES_DIRNAME,
    ClientRoutingPolicy,
    Empty,
    ExecutionPriority,
    TaskOutcome,
    TaskRouteSpec,
)
from core.execution.runtime.contracts import (
    BoundTask,
    ModuleDescriptor,
    ModuleRuntimeServices,
    TaskContext,
    TaskRef,
    YscbModule,
    YscbModuleConvertible,
    decode_outcome_as,
)
from core.execution.runtime.context_vars import (
    active_lazy_module_services_scope,
    active_module_services_scope,
    active_step_caller_env_scope,
    active_step_invocation_scope,
    resolve_active_call_tree_id,
    resolve_active_profiler,
)
from core.execution.runtime.services import (
    build_default_module_services,
    unwrap_active_profiler,
)
from core.execution.runtime.wire import ModuleSdkCatalogEntry, WorkerMapBatchReply, WorkerStepReply
from core.filesystem.vfs import ScopedVfs
from core.filesystem.fs import (
    IGNORED_FS_PREFIXES,
    is_contained_nonsymlink_path,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    resolve_contained_child_dir,
    try_resolve_contained_subpath,
    walk_nonsymlink_dir_tree,
)
from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorCode, ErrorDetail, TaskCancelledException, YscbError, is_fatal_error_code, safe_exception_summary
from core.foundation.observability import (
    CancellationToken,
    LocaleCatalog,
    ProgressEvent,
    StructuredLogger,
    clamp_wait_sec,
    guard_standard_streams,
    tty_read_stdin_line,
    tty_read_stdin_secret,
    tty_write_stdout,
)
from core.foundation.profiler import Profiler
from core.metadata.contributes import AggregatedContributes
from core.foundation.primitives import (
    EventId,
    HostPath,
    JsonObject,
    JsonValue,
    ModuleId,
    TaskId,
    invoke_observer_safely,
    require_non_none,
    require_pure_str,
)

TIn = TypeVar("TIn")
TOut = TypeVar("TOut")
TPayload = TypeVar("TPayload")
TConfig = TypeVar("TConfig")

_SCOPED_PKG_PREFIX = "_yscb_v2_mod_"
_SDK_PKG_PREFIX = "_yscb_v2_sdk_"
TaggedCloser = tuple[str, Callable[[], Sequence[ErrorDetail]]]


@dataclass(slots=True)
class LoadedModuleArtifact:
    """產物;Post-init:鎖護in_flight"""

    instance: YscbModule
    package_key: str
    in_flight: int = 0


@dataclass(frozen=True, slots=True)
class StepContextCallbacks:
    """回呼集;Post-init:frozen"""

    on_emit_imm: Callable[[EventId, JsonObject, CausalLineage, bool], None]
    on_invoke_task: Callable[[TaskId, JsonObject, Optional[HostPath], Optional[ClientRoutingPolicy]], TaskOutcome[JsonValue]]
    on_progress: Callable[[JsonObject], None]
    on_invoke_task_typed: Optional[
        Callable[
            [
                TaskId,
                JsonObject,
                Optional[HostPath],
                Optional[ClientRoutingPolicy],
                Optional[type[object]],
                Optional[list[object]],
            ],
            TaskOutcome[JsonValue],
        ]
    ] = None


@dataclass(frozen=True, slots=True)
class LocalStepExecutionSpec:
    """單步Spec;Post-init:frozen"""

    task_id: TaskId
    raw_input: JsonObject
    caller_cwd: HostPath
    caller_env: Mapping[str, str]
    base_lineage: CausalLineage
    cancel_token: CancellationToken
    priority_getter: Callable[[], ExecutionPriority]
    callbacks: StepContextCallbacks
    interactive_tty: bool = False
    include_presentation: bool = False
    skip_module_init: bool = False
    foreground_waiters_probe: Optional[Callable[[], bool]] = None
    task_path: tuple[str, ...] = ()
    expected_typed_output: Optional[type[object]] = None
    typed_output_sink: Optional[list[object]] = None


def build_progress_task_path(
    call_stack: Sequence[tuple[HostPath, TaskId]],
    task_id: TaskId,
) -> tuple[str, ...]:
    """入呼叫棧與當前TaskId -> 擷取任務鏈並去除相鄰重複 -> 回tuple[str, ...]。"""
    chain: list[str] = []
    for _ws, tid in call_stack:
        tid_s = str(tid)
        if not chain or chain[-1] != tid_s:
            chain.append(tid_s)
    cur_s = str(task_id)
    if not chain or chain[-1] != cur_s:
        chain.append(cur_s)
    return tuple(chain)


def _entry_is_contained_py(ent: os.DirEntry[str], mod_dir: Path) -> bool:
    """入e,d->驗無symlink py->回bool"""
    if not ent.name.endswith(".py") or ent.is_symlink() or is_symlink_or_reparse(ent.path):
        return False
    try:
        return ent.is_file(follow_symlinks=False) and is_contained_nonsymlink_path(mod_dir, ent.path)
    except OSError:
        return False


def _subdir_has_nonsymlink_py(sub_dir: Path, mod_dir: Path) -> bool:
    """入s,d->禁symlink探py->回bool"""
    if not is_contained_nonsymlink_path(mod_dir, sub_dir, is_dir=True):
        return False
    for _cur_dir, entries in walk_nonsymlink_dir_tree(str(sub_dir), ignored_dir_prefixes=(".", *IGNORED_FS_PREFIXES)):
        if any(_entry_is_contained_py(ent, mod_dir) for ent in entries):
            return True
    return False


def _dir_is_scoped_package(sub_dir: Path, mod_dir: Path, top_name: Optional[str]) -> bool:
    """入s,d->驗受限pkg->回bool"""
    if not sub_dir.is_dir() or not is_contained_nonsymlink_path(mod_dir, sub_dir, is_dir=True):
        return False
    init_py = sub_dir / "__init__.py"
    if init_py.is_file() and is_contained_nonsymlink_path(mod_dir, init_py):
        return True
    if top_name is not None and (
        top_name in sys.stdlib_module_names or PathFinder.find_spec(top_name) is not None
    ):
        return False
    try:
        return _subdir_has_nonsymlink_py(sub_dir, mod_dir)
    except OSError:
        return False


def _has_contained_sibling(mod_dir: Path, top_name: str) -> bool:
    """入d,n->探同層mod->回bool"""
    if not top_name or top_name.startswith((".", *IGNORED_FS_PREFIXES)) or top_name in sys.stdlib_module_names:
        return False
    py_file = mod_dir / f"{top_name}.py"
    if py_file.is_file() and is_contained_nonsymlink_path(mod_dir, py_file):
        return True
    return _dir_is_scoped_package(mod_dir / top_name, mod_dir, top_name=top_name)


def _resolve_scoped_sibling_target(
    unique_pkg: str,
    mod_dir: Path,
    name: str,
) -> Optional[tuple[str, str]]:
    """入pkg,n->映隔離名->回tuple|None"""
    if not name or name.startswith("."):
        return None
    top = name.split(".", 1)[0]
    if top == "core" or top.startswith(_SCOPED_PKG_PREFIX) or not _has_contained_sibling(mod_dir, top):
        return None
    return (f"{unique_pkg}.{name}", f"{unique_pkg}.{top}")


def _normalize_sdk_workspace_key(workspace_key: str) -> str:
    """入ws_key->驗非空正規化->回str"""
    clean_ws = require_pure_str(workspace_key, "workspace_key", non_empty=True)
    return os.path.normcase(clean_ws)


def _sdk_workspace_hash(norm_ws_key: str) -> str:
    """入ws->雜湊8碼工作區簽章->回str"""
    return hashlib.sha256(norm_ws_key.encode("utf-8")).hexdigest()[:8]


def build_sdk_catalog_entries(descriptors: Sequence[ModuleDescriptor]) -> tuple[ModuleSdkCatalogEntry, ...]:
    """入描述子序列->擷非core模組SDK目錄->回排序元組"""
    by_id: dict[ModuleId, ModuleSdkCatalogEntry] = {}
    for desc in descriptors:
        if desc.module_id == CORE_MODULE_ID:
            continue
        by_id[desc.module_id] = ModuleSdkCatalogEntry(
            module_id=desc.module_id,
            module_dir=desc.module_dir,
            direct_dependencies=desc.direct_dependencies,
        )
    return tuple(by_id[mid] for mid in sorted(by_id.keys(), key=lambda m: m.value))


def expand_reverse_dependent_modules(
    seed_modules: frozenset[ModuleId],
    all_descriptors: Sequence[ModuleDescriptor],
) -> frozenset[ModuleId]:
    """入異動模組集與全描述子->沿反向依賴DAG展開下游->回frozenset"""
    if not seed_modules:
        return frozenset()
    rev_adj: dict[ModuleId, list[ModuleId]] = {}
    for desc in all_descriptors:
        for dep in desc.direct_dependencies:
            rev_adj.setdefault(dep, []).append(desc.module_id)
    expanded: set[ModuleId] = set(seed_modules)
    queue: deque[ModuleId] = deque(seed_modules)
    while queue:
        cur = queue.popleft()
        for child in rev_adj.get(cur, ()):
            if child != CORE_MODULE_ID and child not in expanded:
                expanded.add(child)
                queue.append(child)
    return frozenset(expanded)


class _YscbVirtualNamespaceShell(types.ModuleType):
    """單次授權虛擬命名空間殼層;Post-init:僅暴露單一授權子屬性"""

    def __init__(self, name: str, child_name: str, child_obj: object) -> None:
        """入名與授權子物件->建輕量殼層->回None"""
        super().__init__(name)
        self._shell_name = name
        self._child_name = child_name
        self._child_obj = child_obj

    def __getattr__(self, attr: str) -> object:
        """入屬性名->核對單一授權子項->回物件或拋AttributeError"""
        if attr == self._child_name:
            return self._child_obj
        raise AttributeError(f"module {self._shell_name!r} has no attribute {attr!r}")


@dataclass(frozen=True, slots=True)
class _ParsedVirtualSdkTarget:
    """解析後之yscb.<mod>.sdk目標描述"""

    mod_pkg: str
    sub_parts: tuple[str, ...]
    is_from_mod_import_sdk: bool


@dataclass(frozen=True, slots=True)
class _SdkRootMeta:
    """已註冊公開SDK根模組之物理邊界與封裝型態"""

    root_dir: Path
    entry_file: Path
    is_package: bool


def _parse_virtual_sdk_target(
    raw_name: str,
    fromlist: Optional[Sequence[object]],
) -> _ParsedVirtualSdkTarget:
    """入虛擬名與fromlist->驗yscb.<mod>.sdk語法->回目標或拋ImportError"""
    if raw_name == "yscb":
        raise ImportError(
            "Direct import of virtual namespace 'yscb' is forbidden; import 'yscb.<module>.sdk' instead.",
            name=raw_name,
        )
    parts = raw_name.split(".")
    if len(parts) < 2 or parts[0] != "yscb" or not parts[1]:
        raise ImportError(f"Invalid virtual SDK import path '{raw_name}'.", name=raw_name)
    if len(parts) == 2:
        only_sdk = bool(fromlist) and all(type(s) is str and s == "sdk" for s in fromlist)
        if not only_sdk:
            raise ImportError(
                f"Module cannot import '{raw_name}'; only 'yscb.<module>.sdk' is exposed.",
                name=raw_name,
            )
        return _ParsedVirtualSdkTarget(mod_pkg=parts[1], sub_parts=(), is_from_mod_import_sdk=True)
    if parts[2] != "sdk":
        raise ImportError(
            f"Module cannot import '{raw_name}'; only 'yscb.<module>.sdk' is exposed.",
            name=raw_name,
        )
    sub_parts = tuple(parts[3:])
    if any(not seg or seg.startswith(".") for seg in sub_parts):
        raise ImportError(f"Invalid virtual SDK submodule path '{raw_name}'.", name=raw_name)
    return _ParsedVirtualSdkTarget(mod_pkg=parts[1], sub_parts=sub_parts, is_from_mod_import_sdk=False)


def _resolve_sdk_entry_file(mod_dir: Path, raw_name: str, target_mod_id: ModuleId) -> tuple[Path, bool]:
    """入模組目錄->禁symlink解析sdk/__init__.py或sdk.py->回(路徑, 是否封裝)"""
    sdk_init = mod_dir / "sdk" / "__init__.py"
    if sdk_init.is_file() and is_contained_nonsymlink_path(mod_dir, sdk_init):
        return (sdk_init, True)
    sdk_file = mod_dir / "sdk.py"
    if sdk_file.is_file() and is_contained_nonsymlink_path(mod_dir, sdk_file):
        return (sdk_file, False)
    raise ImportError(
        f"Module '{target_mod_id}' does not expose a public SDK (missing sdk.py or sdk/__init__.py).",
        name=raw_name,
    )


def _import_virtual_sdk(
    caller_pkg: str,
    raw_name: str,
    fromlist: Optional[Sequence[object]],
    *,
    return_top_shell: bool,
) -> object:
    """入呼叫端pkg與虛擬SDK名->驗直接依賴DAG、純契約載入與循環偵測->回模組或單次授權殼"""
    parsed = _parse_virtual_sdk_target(raw_name, fromlist)
    st = _ScopedFinderState.instance()
    finder = st.finder
    caller_is_sdk = finder.is_sdk_package(caller_pkg)
    caller_owner = finder.get_package_owner(caller_pkg)
    ws_key = finder.get_package_workspace(caller_pkg)
    if caller_owner is None or ws_key is None:
        raise ImportError(
            f"Scoped module '{caller_pkg}' is missing workspace metadata required to resolve '{raw_name}'.",
            name=raw_name,
        )
    caller_mod_pkg = caller_owner.replace("-", "_")
    target_mod_pkg = parsed.mod_pkg
    target_entry = finder.get_sdk_catalog_entry(ws_key, target_mod_pkg)
    if target_entry is None and not caller_is_sdk and target_mod_pkg == caller_mod_pkg:
        caller_root = finder.get_package_root(caller_pkg)
        if caller_root is not None:
            caller_deps = finder.get_package_direct_deps(caller_pkg) or frozenset()
            target_entry = ModuleSdkCatalogEntry(
                module_id=ModuleId(caller_owner),
                module_dir=HostPath(caller_root),
                direct_dependencies=tuple(sorted(caller_deps, key=lambda m: m.value)),
            )
    if target_entry is None:
        raise ImportError(
            f"Module '{caller_owner}' cannot import 'yscb.{target_mod_pkg}.sdk': target module is not registered in this workspace.",
            name=raw_name,
        )
    if target_mod_pkg != caller_mod_pkg:
        caller_entry = finder.get_sdk_catalog_entry(ws_key, caller_mod_pkg)
        if caller_is_sdk:
            allowed_deps = frozenset(caller_entry.direct_dependencies) if caller_entry is not None else frozenset()
        else:
            pkg_deps = finder.get_package_direct_deps(caller_pkg)
            allowed_deps = (
                pkg_deps
                if (pkg_deps is not None and bool(pkg_deps))
                else (frozenset(caller_entry.direct_dependencies) if caller_entry is not None else frozenset())
            )
        if target_entry.module_id not in allowed_deps:
            raise ImportError(
                f"Direct dependency gate denied: module '{caller_owner}' does not directly declare '{target_entry.module_id}' in dependencies or optional.",
                name=raw_name,
            )
    return _load_and_wrap_virtual_sdk(
        st,
        ws_key=ws_key,
        caller_owner=caller_owner,
        caller_mod_pkg=caller_mod_pkg,
        target_entry=target_entry,
        parsed=parsed,
        raw_name=raw_name,
        fromlist=fromlist,
        return_top_shell=return_top_shell,
    )


def _load_and_wrap_virtual_sdk(
    st: _ScopedFinderState,
    *,
    ws_key: str,
    caller_owner: str,
    caller_mod_pkg: str,
    target_entry: ModuleSdkCatalogEntry,
    parsed: _ParsedVirtualSdkTarget,
    raw_name: str,
    fromlist: Optional[Sequence[object]],
    return_top_shell: bool,
) -> object:
    """入驗證後目標->持sdk_load_lock隔離載入並視需求包單次授權殼->回模組物件"""
    finder = st.finder
    target_mod_pkg = parsed.mod_pkg
    with st.sdk_load_lock:
        active_mods = st.active_sdk_mods()
        active_fulls = st.active_sdk_fulls()
        mod_key = (ws_key, target_mod_pkg)
        if target_mod_pkg != caller_mod_pkg and mod_key in active_mods:
            raise ImportError(
                f"Circular SDK dependency detected while importing 'yscb.{target_mod_pkg}.sdk' from '{caller_owner}'.",
                name=raw_name,
            )
        if target_mod_pkg == caller_mod_pkg and not parsed.sub_parts and mod_key in active_mods:
            raise ImportError(
                f"Circular self SDK import detected in '{caller_owner}'.",
                name=raw_name,
            )
        newly_created_root = False
        with st.lock:
            cached_root = finder.get_loaded_sdk_root(ws_key, target_mod_pkg)
            if cached_root is not None and cached_root in sys.modules:
                sdk_unique_pkg = cached_root
                existing_meta = finder.get_sdk_root_meta(sdk_unique_pkg)
                is_pkg_sdk = existing_meta.is_package if existing_meta is not None else False
            else:
                entry_file, is_pkg_sdk = _resolve_sdk_entry_file(target_entry.module_dir.path, raw_name, target_entry.module_id)
                ws8 = _sdk_workspace_hash(ws_key)
                gen = finder.get_sdk_generation(ws_key, target_mod_pkg)
                sdk_unique_pkg = f"{_SDK_PKG_PREFIX}{ws8}_{target_mod_pkg}_{gen}"
                sdk_root_dir = (target_entry.module_dir.path / "sdk") if is_pkg_sdk else target_entry.module_dir.path
                finder.register_sdk_package(
                    sdk_unique_pkg,
                    sdk_root_dir,
                    target_entry.module_id.value,
                    ws_key,
                    entry_file,
                    is_pkg_sdk,
                )
                newly_created_root = True
        if parsed.sub_parts and not is_pkg_sdk:
            if newly_created_root:
                with st.lock:
                    finder.unregister_package(sdk_unique_pkg)
            raise ModuleNotFoundError(
                f"No module named '{raw_name}'; 'yscb.{target_mod_pkg}.sdk' is not a package",
                name=raw_name,
            )
        internal_full = ".".join((sdk_unique_pkg, *parsed.sub_parts)) if parsed.sub_parts else sdk_unique_pkg
        if internal_full in active_fulls:
            raise ImportError(f"Circular SDK submodule import detected for '{raw_name}'.", name=raw_name)
        pushed_mod = mod_key not in active_mods
        if pushed_mod:
            active_mods.append(mod_key)
        active_fulls.append(internal_full)
        try:
            eff_fl = () if parsed.is_from_mod_import_sdk else (fromlist or ())
            if eff_fl:
                loaded_mod = builtins.__import__(internal_full, None, None, eff_fl, 0)
            else:
                loaded_mod = builtins.__import__(internal_full, None, None, ("__doc__",), 0)
            if newly_created_root:
                with st.lock:
                    finder.mark_sdk_root_loaded(ws_key, target_mod_pkg, sdk_unique_pkg)
            sdk_root_mod = sys.modules[sdk_unique_pkg]
        except BaseException:
            if newly_created_root:
                with st.lock:
                    finder.unregister_package(sdk_unique_pkg)
                DataclassCodec.evict_module_prefix(sdk_unique_pkg)
            raise
        finally:
            if active_fulls and active_fulls[-1] == internal_full:
                active_fulls.pop()
            elif internal_full in active_fulls:
                active_fulls.remove(internal_full)
            if pushed_mod:
                if active_mods and active_mods[-1] == mod_key:
                    active_mods.pop()
                elif mod_key in active_mods:
                    active_mods.remove(mod_key)
    if parsed.is_from_mod_import_sdk:
        return _YscbVirtualNamespaceShell(f"yscb.{target_mod_pkg}", "sdk", sdk_root_mod)
    if return_top_shell:
        mod_shell = _YscbVirtualNamespaceShell(f"yscb.{target_mod_pkg}", "sdk", sdk_root_mod)
        return _YscbVirtualNamespaceShell("yscb", target_mod_pkg, mod_shell)
    return loaded_mod


def _make_scoped_builtins(unique_pkg: str, mod_dir: Path, *, is_sdk: bool = False) -> dict[str, object]:
    """入pkg,d->建模組局部builtins轉發->回dict"""

    def _scoped_import(
        name: str,
        globals_ns: Optional[Mapping[str, object]] = None,
        locals_ns: Optional[Mapping[str, object]] = None,
        fromlist: Sequence[str] = (),
        level: int = 0,
    ) -> object:
        if level == 0:
            if name == "yscb" or name.startswith("yscb."):
                norm_fl = tuple(fromlist) if fromlist else ()
                return _import_virtual_sdk(unique_pkg, name, norm_fl, return_top_shell=(not bool(norm_fl)))
            if not is_sdk:
                resolved = _resolve_scoped_sibling_target(unique_pkg, mod_dir, name)
                if resolved is not None:
                    scoped_full, scoped_top = resolved
                    if fromlist:
                        return builtins.__import__(scoped_full, globals_ns, locals_ns, fromlist, 0)
                    builtins.__import__(scoped_full, globals_ns, locals_ns, ("__doc__",), 0)
                    return sys.modules[scoped_top]
        return builtins.__import__(name, globals_ns, locals_ns, fromlist, level)

    ns = dict(builtins.__dict__)
    ns["__import__"] = _scoped_import
    return ns


class _ScopedSourceLoader(SourceFileLoader):
    """隔離Loader;Post-init:禁symlink"""

    def __init__(self, fullname: str, path_str: str, unique_pkg: str, mod_dir: Path, *, is_sdk: bool = False) -> None:
        """入n,p,pkg->init->回None"""
        super().__init__(fullname, path_str)
        self._unique_pkg = unique_pkg
        self._mod_dir = mod_dir
        self._is_sdk = is_sdk

    def get_data(self, path: str) -> bytes:
        """入p->禁symlink讀->回bytes/拋Err"""
        if not is_contained_nonsymlink_path(self._mod_dir, path):
            raise OSError(f"Module source path escaped or traversed symlink: {path}")
        data = read_nofollow_regular_bytes(path)
        if data is None:
            raise OSError(f"Module source is not a readable non-symlink regular file: {path}")
        return data

    def exec_module(self, module: types.ModuleType) -> None:
        """入m->注模組局部builtins跑->回None"""
        module.__dict__["__builtins__"] = _make_scoped_builtins(self._unique_pkg, self._mod_dir, is_sdk=self._is_sdk)
        super().exec_module(module)


def _build_contained_subspec(
    fullname: str,
    unique_pkg: str,
    mod_dir: Path,
    rel_parts: Sequence[str],
    *,
    is_sdk: bool = False,
) -> Optional[ModuleSpec]:
    """入n,d->建受限Spec->回Spec|None"""
    rel_target = mod_dir.joinpath(*rel_parts)
    init_py = rel_target / "__init__.py"
    if init_py.is_file() and is_contained_nonsymlink_path(mod_dir, init_py):
        loader = _ScopedSourceLoader(fullname, str(init_py), unique_pkg, mod_dir, is_sdk=is_sdk)
        pkg_spec = spec_from_file_location(
            fullname,
            str(init_py),
            loader=loader,
            submodule_search_locations=[],
        )
        if pkg_spec is not None and pkg_spec.submodule_search_locations is not None:
            pkg_spec.submodule_search_locations.clear()
        return pkg_spec
    mod_py = rel_target.with_suffix(".py")
    if mod_py.is_file() and is_contained_nonsymlink_path(mod_dir, mod_py):
        loader = _ScopedSourceLoader(fullname, str(mod_py), unique_pkg, mod_dir, is_sdk=is_sdk)
        return spec_from_file_location(fullname, str(mod_py), loader=loader)
    if is_sdk:
        return None
    top_chk = rel_parts[0] if len(rel_parts) == 1 else None
    if not rel_parts[-1].startswith((".", *IGNORED_FS_PREFIXES)) and _dir_is_scoped_package(
        rel_target, mod_dir, top_name=top_chk
    ):
        ns_spec = ModuleSpec(fullname, None, is_package=True)
        ns_spec.submodule_search_locations = []
        return ns_spec
    return None


class _ScopedModuleFinder(MetaPathFinder):
    """隔離Finder;Post-init:RLock護表"""

    def __init__(self, lock: threading.RLock) -> None:
        """入lk->建pkg與SDK表->回None"""
        self._lock = lock
        self._roots: dict[str, Path] = {}
        self._owners: dict[str, str] = {}
        self._pkg_ws: dict[str, str] = {}
        self._pkg_direct_deps: dict[str, frozenset[ModuleId]] = {}
        self._sdk_pkgs: set[str] = set()
        self._sdk_root_meta: dict[str, _SdkRootMeta] = {}
        self._sdk_catalog: dict[str, dict[str, ModuleSdkCatalogEntry]] = {}
        self._dir_to_ws: dict[str, str] = {}
        self._sdk_generations: dict[tuple[str, str], int] = {}
        self._sdk_loaded_roots: dict[tuple[str, str], str] = {}

    def register_package(
        self,
        unique_pkg: str,
        mod_dir: Path,
        owner_module: str = "",
        *,
        workspace_key: str = "",
        direct_dependencies: Sequence[ModuleId] = (),
    ) -> None:
        """入pkg,d->lock登pkg與工作區依賴->回None"""
        with self._lock:
            self._roots[unique_pkg] = mod_dir
            if owner_module:
                self._owners[unique_pkg] = owner_module
            eff_ws = os.path.normcase(workspace_key) if workspace_key else self._dir_to_ws.get(os.path.normcase(str(mod_dir)), "")
            if eff_ws:
                self._pkg_ws[unique_pkg] = eff_ws
            self._pkg_direct_deps[unique_pkg] = frozenset(direct_dependencies)

    def register_sdk_package(
        self,
        sdk_pkg: str,
        sdk_root_dir: Path,
        owner_module: str,
        workspace_key: str,
        entry_file: Path,
        is_package: bool,
    ) -> None:
        """入sdk_pkg與邊界->lock登錄公開SDK套件->回None"""
        with self._lock:
            self._roots[sdk_pkg] = sdk_root_dir
            self._owners[sdk_pkg] = owner_module
            self._pkg_ws[sdk_pkg] = workspace_key
            self._sdk_pkgs.add(sdk_pkg)
            self._sdk_root_meta[sdk_pkg] = _SdkRootMeta(root_dir=sdk_root_dir, entry_file=entry_file, is_package=is_package)

    def get_package_root(self, unique_pkg: str) -> Optional[Path]:
        """入pkg->lock查根->回Path|None"""
        with self._lock:
            return self._roots.get(unique_pkg)

    def get_package_owner(self, unique_pkg: str) -> Optional[str]:
        """入pkg->lock查主->回str|None"""
        with self._lock:
            return self._owners.get(unique_pkg)

    def get_package_workspace(self, unique_pkg: str) -> Optional[str]:
        """入pkg->lock查所屬工作區->回str|None"""
        with self._lock:
            return self._pkg_ws.get(unique_pkg)

    def get_package_direct_deps(self, unique_pkg: str) -> Optional[frozenset[ModuleId]]:
        """入pkg->lock查直接依賴->回frozenset|None"""
        with self._lock:
            return self._pkg_direct_deps.get(unique_pkg)

    def is_sdk_package(self, unique_pkg: str) -> bool:
        """入pkg->lock判是否公開SDK->回bool"""
        with self._lock:
            return unique_pkg in self._sdk_pkgs

    def get_sdk_root_meta(self, sdk_pkg: str) -> Optional[_SdkRootMeta]:
        """入sdk_pkg->lock查SDK根元資料->回Meta|None"""
        with self._lock:
            return self._sdk_root_meta.get(sdk_pkg)

    def get_sdk_catalog_entry(self, workspace_key: str, mod_pkg: str) -> Optional[ModuleSdkCatalogEntry]:
        """入ws,mod_pkg->lock查目錄項->回Entry|None"""
        with self._lock:
            return self._sdk_catalog.get(workspace_key, {}).get(mod_pkg)

    def get_sdk_generation(self, workspace_key: str, mod_pkg: str) -> int:
        """入ws,mod_pkg->lock讀SDK世代->回int"""
        with self._lock:
            return self._sdk_generations.get((workspace_key, mod_pkg), 0)

    def get_loaded_sdk_root(self, workspace_key: str, mod_pkg: str) -> Optional[str]:
        """入ws,mod_pkg->lock查已載入SDK根名->回str|None"""
        with self._lock:
            return self._sdk_loaded_roots.get((workspace_key, mod_pkg))

    def mark_sdk_root_loaded(self, workspace_key: str, mod_pkg: str, sdk_pkg: str) -> None:
        """入ws,mod_pkg,sdk_pkg->lock標已載入->回None"""
        with self._lock:
            self._sdk_loaded_roots[(workspace_key, mod_pkg)] = sdk_pkg

    def register_sdk_catalog(
        self,
        workspace_key: str,
        entries: Sequence[ModuleSdkCatalogEntry],
    ) -> tuple[str, ...]:
        """入ws與目錄序列->lock取代目錄並淘汰變更項->回待清Codec前綴"""
        with self._lock:
            old_cat = self._sdk_catalog.get(workspace_key, {})
            new_cat: dict[str, ModuleSdkCatalogEntry] = {}
            for entry in entries:
                if entry.module_id == CORE_MODULE_ID:
                    continue
                mod_pkg = entry.module_id.value.replace("-", "_")
                new_cat[mod_pkg] = entry
                self._dir_to_ws[entry.module_dir.comparison_key] = workspace_key
            evict_prefixes: list[str] = []
            for old_pkg, old_entry in old_cat.items():
                new_entry = new_cat.get(old_pkg)
                if new_entry is None or new_entry != old_entry:
                    evict_prefixes.extend(self.invalidate_sdk(workspace_key, old_entry.module_id))
            self._sdk_catalog[workspace_key] = new_cat
            return tuple(evict_prefixes)

    def ensure_sdk_catalog_entries(
        self,
        workspace_key: str,
        entries: Sequence[ModuleSdkCatalogEntry],
    ) -> None:
        """入ws與目錄序列->lock補登缺失項不覆寫既有跨Tier項->回None"""
        with self._lock:
            cur_cat = self._sdk_catalog.setdefault(workspace_key, {})
            for entry in entries:
                if entry.module_id == CORE_MODULE_ID:
                    continue
                mod_pkg = entry.module_id.value.replace("-", "_")
                if mod_pkg not in cur_cat:
                    cur_cat[mod_pkg] = entry
                    self._dir_to_ws[entry.module_dir.comparison_key] = workspace_key

    def invalidate_sdk(
        self,
        workspace_key: str,
        module_id: Optional[ModuleId] = None,
    ) -> tuple[str, ...]:
        """入ws與選填mod_id->lock清除已載入SDK並升代->回待清Codec前綴"""
        ws8 = _sdk_workspace_hash(workspace_key)
        evict_pkgs: set[str] = set()
        with self._lock:
            if module_id is None:
                all_pkgs = {k[1] for k in self._sdk_loaded_roots if k[0] == workspace_key} | set(
                    self._sdk_catalog.get(workspace_key, {}).keys()
                )
                for mod_pkg in all_pkgs:
                    loaded_pkg = self._sdk_loaded_roots.pop((workspace_key, mod_pkg), None)
                    if loaded_pkg is not None:
                        evict_pkgs.add(loaded_pkg.split(".", 1)[0])
                        self.unregister_package(loaded_pkg)
                    self._sdk_generations[(workspace_key, mod_pkg)] = self._sdk_generations.get((workspace_key, mod_pkg), 0) + 1
                ws_pfx = f"{_SDK_PKG_PREFIX}{ws8}_"
                for key in list(sys.modules.keys()):
                    if key.startswith(ws_pfx):
                        sys.modules.pop(key, None)
                        evict_pkgs.add(key.split(".", 1)[0])
            else:
                mod_pkg = module_id.value.replace("-", "_")
                loaded_pkg = self._sdk_loaded_roots.pop((workspace_key, mod_pkg), None)
                if loaded_pkg is not None:
                    evict_pkgs.add(loaded_pkg.split(".", 1)[0])
                    self.unregister_package(loaded_pkg)
                self._sdk_generations[(workspace_key, mod_pkg)] = self._sdk_generations.get((workspace_key, mod_pkg), 0) + 1
                mod_pfx = f"{_SDK_PKG_PREFIX}{ws8}_{mod_pkg}_"
                for key in list(sys.modules.keys()):
                    if key.startswith(mod_pfx):
                        tail = key[len(mod_pfx) :]
                        if tail.split(".", 1)[0].isdigit():
                            sys.modules.pop(key, None)
                            evict_pkgs.add(key.split(".", 1)[0])
        return tuple(sorted(evict_pkgs))

    def unregister_package(self, pkg_or_entry: str) -> bool:
        """入pkg->lock清pkg表->回bool"""
        unique_pkg = pkg_or_entry.split(".", 1)[0]
        prefix = f"{unique_pkg}."
        with self._lock:
            self._roots.pop(unique_pkg, None)
            self._owners.pop(unique_pkg, None)
            self._pkg_ws.pop(unique_pkg, None)
            self._pkg_direct_deps.pop(unique_pkg, None)
            self._sdk_pkgs.discard(unique_pkg)
            self._sdk_root_meta.pop(unique_pkg, None)
            sys.modules.pop(unique_pkg, None)
            for key, val in list(sys.modules.items()):
                if key.startswith(prefix) or (isinstance(val, types.ModuleType) and val.__name__.startswith(prefix)):
                    sys.modules.pop(key, None)
            return bool(self._roots)

    def find_spec(
        self,
        fullname: str,
        path: Optional[Sequence[str]] = None,
        target: Optional[types.ModuleType] = None,
    ) -> Optional[ModuleSpec]:
        """入n->依已註冊套件與SDK表建Spec->回Spec|None"""
        _ = (path, target)
        if fullname.startswith(_SDK_PKG_PREFIX):
            parts = fullname.split(".")
            meta = self.get_sdk_root_meta(parts[0])
            if meta is None:
                return None
            if len(parts) == 1:
                loader = _ScopedSourceLoader(fullname, str(meta.entry_file), parts[0], meta.root_dir, is_sdk=True)
                if meta.is_package:
                    pkg_spec = spec_from_file_location(
                        fullname,
                        str(meta.entry_file),
                        loader=loader,
                        submodule_search_locations=[],
                    )
                    if pkg_spec is not None and pkg_spec.submodule_search_locations is not None:
                        pkg_spec.submodule_search_locations.clear()
                    return pkg_spec
                return spec_from_file_location(fullname, str(meta.entry_file), loader=loader)
            if not meta.is_package:
                return None
            return _build_contained_subspec(fullname, parts[0], meta.root_dir, parts[1:], is_sdk=True)
        if not fullname.startswith(_SCOPED_PKG_PREFIX):
            return None
        parts = fullname.split(".")
        if len(parts) < 2:
            return None
        mod_dir = self.get_package_root(parts[0])
        if mod_dir is None:
            return None
        return _build_contained_subspec(fullname, parts[0], mod_dir, parts[1:])


@dataclass(slots=True)
class _ScopedFinderState:
    """Finder單例;Post-init:RLock護表"""
    _INSTANCE: ClassVar[Optional[_ScopedFinderState]] = None
    _INIT_LOCK: ClassVar[threading.Lock] = threading.Lock()

    lock: threading.RLock
    finder: _ScopedModuleFinder
    sdk_load_lock: threading.RLock = field(default_factory=threading.RLock)
    sdk_tls: threading.local = field(default_factory=threading.local)

    def active_sdk_mods(self) -> list[tuple[str, str]]:
        """入()->取當執行緒載入中SDK模組棧->回list"""
        try:
            stack = self.sdk_tls.mods
        except AttributeError:
            stack = []
            self.sdk_tls.mods = stack
        return stack

    def active_sdk_fulls(self) -> list[str]:
        """入()->取當執行緒載入中SDK子模組棧->回list"""
        try:
            stack = self.sdk_tls.fulls
        except AttributeError:
            stack = []
            self.sdk_tls.fulls = stack
        return stack

    @classmethod
    def instance(cls) -> _ScopedFinderState:
        """入()->雙檢取單例->回State"""
        inst = cls._INSTANCE
        if inst is not None:
            return inst
        with cls._INIT_LOCK:
            if cls._INSTANCE is None:
                rlk = threading.RLock()
                cls._INSTANCE = cls(rlk, _ScopedModuleFinder(rlk))
            return cls._INSTANCE


def _ensure_scoped_finder() -> _ScopedModuleFinder:
    """入()->確保Finder置於meta_path首位->回Finder"""
    st = _ScopedFinderState.instance()
    with st.lock:
        if not sys.meta_path or sys.meta_path[0] is not st.finder:
            while st.finder in sys.meta_path:
                sys.meta_path.remove(st.finder)
            sys.meta_path.insert(0, st.finder)
    return st.finder



class ProtectedModuleLoader:
    """隔離模組載入器;Post-init:透過sys.meta_path載入與清理"""

    def __init__(self, workspace_root: HostPath, *, modules_root: Optional[HostPath] = None) -> None:
        """入root與選配模組根->綁定工作區與載入邊界->回None"""
        self._workspace_root = workspace_root
        self._modules_root = modules_root

    @staticmethod
    def _ensure_finder_pinned_at_head_locked(st: _ScopedFinderState) -> None:
        """入st->lock置頂Finder->回None"""
        if not sys.meta_path or sys.meta_path[0] is not st.finder:
            while st.finder in sys.meta_path:
                sys.meta_path.remove(st.finder)
            sys.meta_path.insert(0, st.finder)

    @classmethod
    def register_sdk_catalog(
        cls,
        workspace_key: str,
        entries: Sequence[ModuleSdkCatalogEntry],
    ) -> None:
        """入工作區鍵與SDK目錄->登錄並汰換變更SDK->回None"""
        norm_ws = _normalize_sdk_workspace_key(workspace_key)
        if isinstance(entries, (str, bytes)) or not isinstance(entries, Sequence):
            raise ValueError("entries must be a Sequence of ModuleSdkCatalogEntry.")
        valid_entries = tuple(entries)
        for item in valid_entries:
            if not isinstance(item, ModuleSdkCatalogEntry):
                raise ValueError("entries elements must be ModuleSdkCatalogEntry.")
        st = _ScopedFinderState.instance()
        with st.sdk_load_lock:
            finder = _ensure_scoped_finder()
            evict_prefixes = finder.register_sdk_catalog(norm_ws, valid_entries)
        for pfx in evict_prefixes:
            DataclassCodec.evict_module_prefix(pfx)

    @classmethod
    def invalidate_module_sdk(
        cls,
        workspace_key: str,
        module_id: Optional[ModuleId] = None,
    ) -> None:
        """入工作區鍵與選填ModuleId->清除SDK快取與Codec->回None"""
        norm_ws = _normalize_sdk_workspace_key(workspace_key)
        if module_id is not None and not isinstance(module_id, ModuleId):
            raise ValueError("module_id must be ModuleId or None.")
        st = _ScopedFinderState.instance()
        with st.sdk_load_lock:
            evict_prefixes = st.finder.invalidate_sdk(norm_ws, module_id)
        for pfx in evict_prefixes:
            DataclassCodec.evict_module_prefix(pfx)

    @classmethod
    def cleanup_package(cls, pkg_or_entry: str) -> None:
        """入pkg->清pkg與Codec->回None"""
        unique_pkg = pkg_or_entry.split(".", 1)[0]
        if not unique_pkg:
            return
        st = _ScopedFinderState.instance()
        with st.lock:
            still_has_pkgs = st.finder.unregister_package(unique_pkg)
            if not still_has_pkgs:
                cls._ensure_finder_pinned_at_head_locked(st)
        DataclassCodec.evict_module_prefix(unique_pkg)

    def load_module_artifact(self, descriptor: ModuleDescriptor) -> LoadedModuleArtifact:
        """入d->驗邊界載mod->回產物/拋Err"""
        entry_path, mod_hp = self._verify_containment_and_resolve_entry(descriptor)
        safe_id = str(descriptor.module_id).replace("-", "_")
        unique_pkg = f"{_SCOPED_PKG_PREFIX}{safe_id}_{uuid.uuid4().hex[:8]}"
        mod_dir = mod_hp.path
        with _ScopedFinderState.instance().lock:
            finder = _ensure_scoped_finder()
            finder.register_package(
                unique_pkg,
                mod_dir,
                str(descriptor.module_id),
                workspace_key=self._workspace_root.comparison_key,
                direct_dependencies=descriptor.direct_dependencies,
            )
        try:
            pkg_mod = types.ModuleType(unique_pkg)
            pkg_mod.__path__ = []
            pkg_mod.__package__ = unique_pkg
            sys.modules[unique_pkg] = pkg_mod
            rel_parts = entry_path.path.relative_to(mod_dir).parts[:-1]
            parent_pkg = ".".join((unique_pkg, *rel_parts)) if rel_parts else unique_pkg
            if entry_path.path.name == "__init__.py" and rel_parts:
                py_mod = importlib.import_module(parent_pkg)
                entry_mod_name = parent_pkg
            else:
                if rel_parts:
                    importlib.import_module(parent_pkg)
                entry_mod_name = f"{parent_pkg}.__entry__"
                loader = _ScopedSourceLoader(entry_mod_name, str(entry_path), unique_pkg, mod_dir)
                spec = spec_from_file_location(entry_mod_name, str(entry_path), loader=loader)
                if spec is None:
                    raise YscbError(ErrorCode.MODULE_DEGRADED, f"Cannot create module spec for {entry_path}")
                py_mod = importlib.util.module_from_spec(spec)
                py_mod.__package__ = parent_pkg
                sys.modules[entry_mod_name] = py_mod
                loader.exec_module(py_mod)
            if "create_module" in py_mod.__dict__:
                factory = py_mod.__dict__.get("create_module")
                if not callable(factory):
                    raise YscbError(
                        ErrorCode.MODULE_DEGRADED,
                        f"Module '{descriptor.module_id}' defines non-callable create_module.",
                    )
                instance = factory()
                if not isinstance(instance, YscbModule):
                    raise YscbError(
                        ErrorCode.MODULE_DEGRADED,
                        f"create_module() in '{descriptor.module_id}' did not return a YscbModule.",
                    )
            else:
                seen_cls: set[type[object]] = set()
                candidates: list[type[object]] = []
                for raw_obj in py_mod.__dict__.values():
                    if not isinstance(raw_obj, type) or raw_obj in seen_cls:
                        continue
                    seen_cls.add(raw_obj)
                    if raw_obj.__module__ != entry_mod_name or raw_obj is YscbModule:
                        continue
                    if ABC in raw_obj.__bases__ or Protocol in raw_obj.__mro__ or inspect.isabstract(raw_obj):
                        continue
                    is_direct = issubclass(raw_obj, YscbModule)
                    is_conv = any(
                        callable(dict(inspect.getmembers_static(base)).get("to_yscb_module"))
                        for base in raw_obj.__mro__
                        if base is not object
                    )
                    if is_direct or is_conv:
                        candidates.append(raw_obj)
                if len(candidates) != 1:
                    raise YscbError(
                        ErrorCode.MODULE_DEGRADED,
                        f"Module '{descriptor.module_id}' must define create_module() or exactly one concrete Module subclass (found {len(candidates)}).",
                    )
                cand_obj = candidates[0]()
                instance = cand_obj if isinstance(cand_obj, YscbModule) else cast(YscbModuleConvertible, cand_obj).to_yscb_module()
                if not isinstance(instance, YscbModule):
                    raise YscbError(
                        ErrorCode.MODULE_DEGRADED,
                        f"Auto-discovered module class '{candidates[0].__name__}' in '{descriptor.module_id}' did not produce a YscbModule.",
                    )
            return LoadedModuleArtifact(instance=instance, package_key=entry_mod_name)
        except BaseException:
            self.cleanup_package(unique_pkg)
            raise

    def _verify_containment_and_resolve_entry(self, descriptor: ModuleDescriptor) -> tuple[HostPath, HostPath]:
        """入d->驗無symlink入口->回tuple/拋Err"""
        mods_hp = (
            self._modules_root
            if self._modules_root is not None
            else try_resolve_contained_subpath(self._workspace_root, MODULES_DIRNAME)
        )
        mod_hp = (
            resolve_contained_child_dir(mods_hp, descriptor.module_dir, guarded_name=str(descriptor.module_id))
            if mods_hp is not None
            else None
        )
        if mod_hp is None or descriptor.module_id == CORE_MODULE_ID or mod_hp.path.name.lower() == "core":
            raise YscbError(
                ErrorCode.SECURITY_GATED,
                f"Module '{descriptor.module_id}' directory '{descriptor.module_dir}' violates .modules/ boundary.",
            )
        rel_entry = Path(descriptor.entry_file)
        raw_entry = mod_hp.path.joinpath(*rel_entry.parts) if not rel_entry.is_absolute() else rel_entry
        if rel_entry.is_absolute() or ".." in rel_entry.parts or not is_contained_nonsymlink_path(
            mod_hp.path, raw_entry
        ):
            raise YscbError(
                ErrorCode.SECURITY_GATED,
                f"Module '{descriptor.module_id}' entry_file '{descriptor.entry_file}' escapes or traverses symlink.",
            )
        if not raw_entry.is_file():
            raise YscbError(ErrorCode.TASK_NOT_FOUND, f"Module entry file missing: {raw_entry}")
        return (HostPath(raw_entry), mod_hp)


class _ScopedCancelTokenProxy(CancellationToken):
    """取消代理;Post-init:重建隔離範疇"""

    def __init__(
        self,
        inner: CancellationToken,
        workspace_root: HostPath,
        module_id: ModuleId,
        fallback_tree_id: str,
        services_getter: Callable[[], ModuleRuntimeServices],
    ) -> None:
        """入tok,id->建代理->回None"""
        super().__init__()
        self._inner = inner
        self._workspace_root = workspace_root
        self._module_id = module_id
        self._fallback_tree_id = fallback_tree_id
        self._services_getter = services_getter

    @property
    def is_cancelled(self) -> bool:
        """入()->查取消態->回bool"""
        return self._inner.is_cancelled

    @property
    def is_preempted(self) -> bool:
        """入()->查搶佔態->回bool"""
        return self._inner.is_preempted

    @property
    def reason(self) -> str:
        """入()->讀取消因->回str"""
        return self._inner.reason

    def cancel_deferred(self, *, preempted: bool = False, reason: str = "cancelled") -> tuple[Callable[[], None], ...]:
        """入r->取延遲回呼->回tuple"""
        return self._inner.cancel_deferred(preempted=preempted, reason=reason)

    def cancel(self, *, preempted: bool = False, reason: str = "cancelled") -> None:
        """入r->觸發取消->回None"""
        self._inner.cancel(preempted=preempted, reason=reason)

    def wait(self, timeout_sec: Optional[float] = None) -> bool:
        """入s->等取消->回bool"""
        return self._inner.wait(timeout_sec)

    def raise_if_cancelled(self) -> None:
        """入()->取消拋Err->回None"""
        self._inner.raise_if_cancelled()

    def register_callback(self, fn: Callable[[bool, str], None]) -> Callable[[], None]:
        """入fn->包服務範疇登回呼->回fn"""
        captured_tree = resolve_active_call_tree_id() or self._fallback_tree_id
        ws_root = self._workspace_root
        mod_id = self._module_id
        svc_getter = self._services_getter

        def _scoped_cb(preempted: bool, reason: str) -> None:
            _ = _ensure_scoped_finder()
            with (
                guard_standard_streams(),
                active_step_invocation_scope(mod_id, captured_tree),
                active_lazy_module_services_scope(ws_root, mod_id, svc_getter),
            ):
                fn(preempted, reason)

        return self._inner.register_callback(_scoped_cb)


class _StepTaskContext(TaskContext):
    """單步Context;Post-init:綁Outbox"""

    def __init__(
        self,
        workspace_root: HostPath,
        spec: LocalStepExecutionSpec,
        outbox: TaskLocalOutbox,
        services_getter: Callable[[], ModuleRuntimeServices],
    ) -> None:
        """入spec,box->建Context->回None"""
        self._workspace_root = workspace_root
        self._spec = spec
        self._caller_env: Mapping[str, str] = types.MappingProxyType(dict(spec.caller_env))
        self._outbox = outbox
        self._services_getter = services_getter
        self._cached_services: Optional[ModuleRuntimeServices] = None
        self._latched_fatal_error: Optional[ErrorDetail] = None
        self._cancel_proxy: CancellationToken = _ScopedCancelTokenProxy(
            spec.cancel_token,
            workspace_root,
            spec.task_id.module_id,
            resolve_active_call_tree_id() or f"step-{spec.task_id.value}",
            services_getter,
        )

    def latched_fatal_error(self) -> Optional[ErrorDetail]:
        """入()->讀致命錯->回Detail|None"""
        return self._latched_fatal_error

    def _latch_if_fatal(self, det: ErrorDetail) -> None:
        """入d->致命閂鎖清箱->回None"""
        if is_fatal_error_code(det.code):
            if self._latched_fatal_error is None:
                self._latched_fatal_error = det
            self._outbox.discard()

    def _svc(self) -> ModuleRuntimeServices:
        """入()->惰性取服務->回Svc"""
        if self._cached_services is None:
            self._cached_services = self._services_getter()
        return self._cached_services

    @property
    def module_id(self) -> ModuleId:
        """入()->讀ModuleId->回ModuleId"""
        return self._svc().module_id

    @property
    def workspace_root(self) -> HostPath:
        """入()->讀root->回HostPath"""
        return self._workspace_root

    @property
    def caller_cwd(self) -> HostPath:
        """入()->讀cwd->回HostPath"""
        return self._spec.caller_cwd

    @property
    def caller_env(self) -> Mapping[str, str]:
        """入()->讀唯讀env->回Mapping"""
        return self._caller_env

    @property
    def cancel_token(self) -> CancellationToken:
        """入()->取取消代理->回Token"""
        return self._cancel_proxy

    @property
    def effective_priority(self) -> ExecutionPriority:
        """入()->查優先級->回Priority"""
        return self._spec.priority_getter()

    @property
    def vfs(self) -> ScopedVfs:
        """入()->取vfs->回ScopedVfs"""
        return self._svc().vfs

    @property
    def logger(self) -> StructuredLogger:
        """入()->取logger->回Logger"""
        return self._svc().logger

    @property
    def locale(self) -> LocaleCatalog:
        """入()->取locale->回Catalog"""
        return self._svc().locale

    @property
    def profiler(self) -> Profiler:
        """入()->取Profiler->回Profiler"""
        if self._cached_services is not None:
            return unwrap_active_profiler(self._cached_services.profiler)
        return resolve_active_profiler()

    def load_config(self, config_cls: type[TConfig]) -> TConfig:
        """入cls->載cfg->回TConfig"""
        return cast(TConfig, self._svc().config_loader(config_cls))

    def load_contributes(self) -> AggregatedContributes:
        """入()->載貢獻點->回Contributes"""
        return self._svc().contributes_loader()

    def _encode_typed_event_payload(self, event_meta: EventMetadata[TPayload], payload: object) -> JsonObject:
        """入m,p->驗型別編碼->回dict/拋Err"""
        if not isinstance(event_meta, EventMetadata):
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"emit requires EventMetadata instance, got {event_meta!r}",
                source_task=str(self._spec.task_id),
            )
        try:
            return DataclassCodec.encode_object(payload, expected_type=event_meta.payload_type)
        except YscbError as exc:
            det = exc.detail.with_fallback_task(str(self._spec.task_id))
            raise YscbError(det.code, det.message, remediation=det.remediation, source_task=det.source_task) from exc

    def emit(self, event_meta: EventMetadata[TPayload], payload: TPayload) -> None:
        """入m,p->存Outbox->回None/拋Err"""
        raw_obj = self._encode_typed_event_payload(event_meta, payload)
        try:
            self._outbox.stage(event_meta.event_id, raw_obj, ordering=event_meta.ordering)
        except YscbError as exc:
            self._latch_if_fatal(exc.detail)
            raise

    def emit_imm(self, event_meta: EventMetadata[TPayload], payload: TPayload, *, strict: bool = False) -> None:
        """入m,p->同步派發->回None/拋Err"""
        if not isinstance(strict, bool):
            raise ValueError(f"emit_imm strict must be a bool, got {strict!r}")
        raw_obj = self._encode_typed_event_payload(event_meta, payload)
        try:
            imm_lin = self._outbox.compute_immediate_lineage(event_meta.event_id)
            self._spec.callbacks.on_emit_imm(event_meta.event_id, raw_obj, imm_lin, strict)
        except YscbError as exc:
            self._latch_if_fatal(exc.detail)
            raise

    @overload
    def call(
        self,
        target: TaskRef[Empty, TOut],
        input_obj: Optional[Empty] = None,
        *,
        target_workspace: Optional[HostPath] = None,
        routing_policy: Optional[ClientRoutingPolicy] = None,
    ) -> TaskOutcome[TOut]: ...

    @overload
    def call(
        self,
        target: TaskRef[TIn, TOut],
        input_obj: TIn,
        *,
        target_workspace: Optional[HostPath] = None,
        routing_policy: Optional[ClientRoutingPolicy] = None,
    ) -> TaskOutcome[TOut]: ...

    @overload
    def call(
        self,
        target: TaskId | str,
        input_obj: object = None,
        *,
        output_type: type[TOut],
        target_workspace: Optional[HostPath] = None,
        routing_policy: Optional[ClientRoutingPolicy] = None,
    ) -> TaskOutcome[TOut]: ...

    @overload
    def call(
        self,
        target: TaskId | str,
        input_obj: object = None,
        *,
        output_type: None = None,
        target_workspace: Optional[HostPath] = None,
        routing_policy: Optional[ClientRoutingPolicy] = None,
    ) -> TaskOutcome[JsonValue]: ...

    def call(
        self,
        target: TaskRef[TIn, TOut] | TaskId | str,
        input_obj: object = None,
        *,
        output_type: Optional[type[TOut]] = None,
        target_workspace: Optional[HostPath] = None,
        routing_policy: Optional[ClientRoutingPolicy] = None,
    ) -> TaskOutcome[TOut] | TaskOutcome[JsonValue]:
        """入t,in->調子Task->回Out/拋Err"""
        eff_out_type: Optional[type[object]] = output_type
        if isinstance(target, TaskRef):
            tid = target.task_id
            if output_type is not None and output_type != target.output_type:
                return TaskOutcome(
                    ok=False,
                    error=ErrorDetail(
                        ErrorCode.CODEC_VALIDATION_FAILED,
                        f"Conflicting output_type {output_type!r} for TaskRef '{tid}' expecting {target.output_type!r}.",
                        source_task=str(tid),
                    ),
                )
            eff_out_type = target.output_type
            if input_obj is None:
                if target.input_type is Empty:
                    encoded_in: JsonObject = {}
                else:
                    return TaskOutcome(
                        ok=False,
                        error=ErrorDetail(
                            ErrorCode.CODEC_VALIDATION_FAILED,
                            f"TaskRef '{tid}' requires input of type {target.input_type!r}.",
                            source_task=str(tid),
                        ),
                    )
            else:
                try:
                    encoded_in = DataclassCodec.encode_object(input_obj, expected_type=target.input_type)
                except YscbError as exc:
                    return TaskOutcome(ok=False, error=exc.detail.with_fallback_task(str(tid)))
        else:
            try:
                tid = target if isinstance(target, TaskId) else TaskId(target)
            except ValueError as exc:
                return TaskOutcome(
                    ok=False,
                    error=ErrorDetail(
                        ErrorCode.CODEC_VALIDATION_FAILED,
                        safe_exception_summary(exc),
                        source_task=str(self._spec.task_id),
                    ),
                )
            try:
                encoded_in = {} if input_obj is None else DataclassCodec.encode_object(input_obj)
            except YscbError as exc:
                return TaskOutcome(ok=False, error=exc.detail.with_fallback_task(str(tid)))
        if target_workspace is not None and not isinstance(target_workspace, HostPath):
            return TaskOutcome(
                ok=False,
                error=ErrorDetail(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"target_workspace must be HostPath or None, got {target_workspace!r}",
                    source_task=str(tid),
                ),
            )
        if routing_policy is not None and not isinstance(routing_policy, ClientRoutingPolicy):
            return TaskOutcome(
                ok=False,
                error=ErrorDetail(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"routing_policy must be ClientRoutingPolicy or None, got {routing_policy!r}",
                    source_task=str(tid),
                ),
            )
        typed_sink: Optional[list[object]] = None
        use_typed_fast_path = (
            tid.value == "core.space.files"
            and target_workspace is None
            and eff_out_type == tuple[SpaceFileEntry, ...]
            and self._spec.callbacks.on_invoke_task_typed is not None
        )
        try:
            if use_typed_fast_path and self._spec.callbacks.on_invoke_task_typed is not None:
                typed_sink = []
                raw_out = self._spec.callbacks.on_invoke_task_typed(
                    tid, encoded_in, target_workspace, routing_policy, eff_out_type, typed_sink
                )
            else:
                raw_out = self._spec.callbacks.on_invoke_task(tid, encoded_in, target_workspace, routing_policy)
        except YscbError as exc:
            self._latch_if_fatal(exc.detail)
            raise
        if not raw_out.ok and raw_out.error is not None and is_fatal_error_code(raw_out.error.code):
            self._latch_if_fatal(raw_out.error)
            raw_out.error.raise_as_exception()
        if raw_out.ok and typed_sink:
            return TaskOutcome(
                ok=True,
                value=cast(TOut, typed_sink[-1]),
                error=None,
                event_diagnostics=raw_out.event_diagnostics,
                teardown_diagnostics=raw_out.teardown_diagnostics,
                executed_hot=raw_out.executed_hot,
                rendered_text=raw_out.rendered_text,
                exit_code=raw_out.exit_code,
            )
        return (
            cast(TaskOutcome[TOut], decode_outcome_as(raw_out, eff_out_type, source_task=str(tid)))
            if eff_out_type is not None
            else raw_out
        )

    def has_foreground_waiters(self) -> bool:
        """入()->探前景等待->回bool"""
        probe = self._spec.foreground_waiters_probe
        return bool(probe()) if probe is not None else False

    def report_progress(self, progress: ProgressEvent) -> None:
        """入ev->編碼並附掛task_id與task_path後發進度回呼->回None"""
        encoded = DataclassCodec.encode_object(progress, expected_type=ProgressEvent)
        tid_str = str(self._spec.task_id)
        path_list: list[JsonValue] = (
            list(self._spec.task_path) if self._spec.task_path else [tid_str]
        )
        enriched: dict[str, JsonValue] = dict(encoded)
        enriched["task_id"] = tid_str
        enriched["task_path"] = path_list
        invoke_observer_safely(lambda: self._spec.callbacks.on_progress(enriched))

    def _require_interactive_tty_declared(self) -> None:
        """驗當前步驟宣告 interactive_tty=True，否則 Fail-Closed 拋 TTY_REQUIRED。"""
        if not self._spec.interactive_tty:
            raise YscbError(
                ErrorCode.TTY_REQUIRED,
                f"Task '{self._spec.task_id}' is not declared interactive_tty=True; TTY I/O is forbidden.",
            )

    def tty_write(self, text: str) -> None:
        """於 interactive_tty=True 步驟向終端輸出文字並 flush。"""
        clean = require_pure_str(text, "text")
        self._require_interactive_tty_declared()
        tty_write_stdout(clean)

    def tty_read_line(self, prompt: str = "") -> str:
        """於 interactive_tty=True 步驟輸出可選 prompt 並讀取一行終端輸入（去尾端換行，EOF 回空字串）。"""
        clean_prompt = require_pure_str(prompt, "prompt")
        self._require_interactive_tty_declared()
        return tty_read_stdin_line(clean_prompt)

    def tty_read_secret(self, prompt: str = "") -> str:
        """於 interactive_tty=True 步驟不回顯讀取機密字串（真實 TTY 走 getpass，測試管線回退 readline）。"""
        clean_prompt = require_pure_str(prompt, "prompt")
        self._require_interactive_tty_declared()
        return tty_read_stdin_secret(clean_prompt)


class _SlotPhase(Enum):
    """相位列舉;Post-init:四態"""
    UNLOADED = "unloaded"
    ARTIFACT_LOADED = "artifact_loaded"
    INITIALIZED = "initialized"
    STARTED = "started"


@dataclass(slots=True)
class _ModuleSlot:
    """模組槽;Post-init:雙鎖護產物"""

    module_id: ModuleId
    descriptor: Optional[ModuleDescriptor] = None
    phase: _SlotPhase = _SlotPhase.UNLOADED
    epoch: int = 0
    initializing: bool = False
    starting: bool = False
    lifecycle_owner_tid: Optional[int] = None
    lifecycle_owner_trees: set[str] = field(default_factory=set)

    def is_owned_by_lifecycle(self, tid: int, tree_id: Optional[str]) -> bool:
        """入tid,t->判鉤重入->回bool"""
        return self.lifecycle_owner_tid == tid or (bool(tree_id) and tree_id in self.lifecycle_owner_trees)
    load_lock: threading.RLock = field(default_factory=threading.RLock)
    artifact: Optional[LoadedModuleArtifact] = None
    tasks: dict[TaskId, BoundTask] = field(default_factory=dict)
    retiring: list[tuple[LoadedModuleArtifact, tuple[TaggedCloser, ...]]] = field(default_factory=list)

    def has_active_or_retiring_work(self) -> bool:
        """入()->查in_flight->回bool"""
        if self.artifact is not None and self.artifact.in_flight > 0:
            return True
        return any(r_art.in_flight > 0 for r_art, _rc in self.retiring)


def _routes_match_manifest(declared: TaskRouteSpec, actual: TaskRouteSpec) -> bool:
    """入d,a->比對Spec->回bool"""
    if actual.cli is not None and declared.cli != actual.cli:
        return False
    return dataclasses.replace(declared, cli=None) == dataclasses.replace(actual, cli=None)


def _validate_and_bind_module_tasks(
    module_id: ModuleId,
    desc: ModuleDescriptor,
    instance: YscbModule,
) -> dict[TaskId, BoundTask]:
    """入id,d,m->驗Task->回dict/拋Err"""
    if instance.module_id != module_id:
        raise YscbError(
            ErrorCode.MODULE_DEGRADED,
            f"Module '{module_id}' returned mismatched YscbModule.module_id '{instance.module_id}'.",
        )
    raw_seq = instance.tasks()
    if isinstance(raw_seq, (str, bytes, bytearray, memoryview)) or not isinstance(raw_seq, Sequence):
        raise YscbError(ErrorCode.MODULE_DEGRADED, f"Module '{module_id}'.tasks() must return a Sequence of BoundTask.")
    raw_by_id: dict[TaskId, BoundTask] = {}
    for item in raw_seq:
        if not isinstance(item, BoundTask):
            raise YscbError(ErrorCode.MODULE_DEGRADED, f"Module '{module_id}'.tasks() yielded non-BoundTask {item!r}.")
        if item.task_id.module_id != module_id:
            raise YscbError(
                ErrorCode.MODULE_DEGRADED,
                f"Module '{module_id}' cannot register foreign task '{item.task_id}'.",
            )
        rspec = item.route_spec
        if not isinstance(rspec, TaskRouteSpec) or rspec.task_id != item.task_id:
            raise YscbError(ErrorCode.MODULE_DEGRADED, f"Task '{item.task_id}' in '{module_id}' returned invalid route_spec.")
        if item.task_id in raw_by_id:
            raise YscbError(ErrorCode.MODULE_DEGRADED, f"Module '{module_id}' registered duplicate task '{item.task_id}'.")
        raw_by_id[item.task_id] = item
    if not desc.declared_tasks:
        return raw_by_id
    bound: dict[TaskId, BoundTask] = {}
    for decl_spec in desc.declared_tasks:
        actual_task = raw_by_id.get(decl_spec.task_id)
        if actual_task is None or not _routes_match_manifest(decl_spec, actual_task.route_spec):
            raise YscbError(
                ErrorCode.MODULE_DEGRADED,
                f"Task '{decl_spec.task_id}' in module '{module_id}' diverges from declared TaskRouteSpec.",
            )
        bound[decl_spec.task_id] = actual_task
    return bound


def introspect_in_memory_module_tasks(module_id: ModuleId, mod_inst: YscbModule) -> tuple[BoundTask, ...]:
    """入id,m->取Task->回tuple"""
    _ = _ensure_scoped_finder()
    with (
        guard_standard_streams(),
        active_step_invocation_scope(module_id, f"introspect-{module_id.value}"),
    ):
        return tuple(mod_inst.tasks())


def _wrap_guarded_closer(
    workspace_root: HostPath,
    module_id: ModuleId,
    pkg_key: str,
    services_getter: Callable[[], ModuleRuntimeServices],
    close_fn: Callable[[], None],
) -> Callable[[], None]:
    """入id,fn->包服務範疇closer->回fn"""
    _ = pkg_key

    def _guarded() -> None:
        _ = _ensure_scoped_finder()
        with (
            guard_standard_streams(),
            active_step_invocation_scope(module_id, f"teardown-{module_id.value}"),
            active_lazy_module_services_scope(workspace_root, module_id, services_getter),
        ):
            close_fn()

    return _guarded


def rt_active_slot_modules(reg: LocalModuleSlotRegistry) -> frozenset[ModuleId]:
    """入r->查活躍mod->回frozenset"""
    return reg._active_slot_modules()


class LocalModuleSlotRegistry:
    """槽註冊表;Post-init:RLock護代次"""

    def __init__(
        self,
        workspace_root: HostPath,
        lifo_stack: LifoResourceStack,
        *,
        container: Optional[WorkerContainerLifecycle] = None,
        is_module_quiesced: Optional[Callable[[ModuleId], bool]] = None,
        require_eager_start: bool = False,
        on_module_initialized: Optional[Callable[[ModuleId], None]] = None,
        in_memory_modules: Mapping[ModuleId, YscbModule] = types.MappingProxyType({}),
        module_services_factory: Optional[Callable[[ModuleId], ModuleRuntimeServices]] = None,
    ) -> None:
        """入root,lifo->建表->回None"""
        self._workspace_root = workspace_root
        self._loader = ProtectedModuleLoader(workspace_root)
        _ = _ensure_scoped_finder()
        self._lifo_stack = lifo_stack
        self._container = container or WorkerContainerLifecycle()
        self._is_quiesced_fn = is_module_quiesced
        self._require_eager_start = require_eager_start
        self._on_module_initialized = on_module_initialized
        self._in_memory_modules = types.MappingProxyType(dict(in_memory_modules))
        self._module_services_factory = module_services_factory
        self._default_services_cache: dict[ModuleId, ModuleRuntimeServices] = {}
        self._lock = threading.RLock()
        self._drain_cond = threading.Condition(self._lock)
        self._slots: dict[ModuleId, _ModuleSlot] = {}
        self._pending_teardown_diags: deque[ErrorDetail] = deque(maxlen=256)

    def _resolve_module_services(self, module_id: ModuleId) -> ModuleRuntimeServices:
        """入id->取或cache服務->回Svc"""
        if self._module_services_factory is not None:
            return self._module_services_factory(module_id)
        with self._lock:
            cached = self._default_services_cache.get(module_id)
        if cached is not None:
            return cached
        built = build_default_module_services(self._workspace_root, module_id)
        with self._lock:
            return self._default_services_cache.setdefault(module_id, built)

    @property
    def workspace_root(self) -> HostPath:
        """入()->讀root->回HostPath"""
        return self._workspace_root

    def _record_pending_teardown_diags(self, diags: Sequence[ErrorDetail]) -> None:
        """入d->lock存diags->回None"""
        if not diags:
            return
        with self._lock:
            self._pending_teardown_diags.extend(diags)

    def _active_slot_modules(self) -> frozenset[ModuleId]:
        """入()->lock取槽ID->回frozenset"""
        with self._lock:
            return frozenset(m for m in self._slots.keys() if m not in self._in_memory_modules)

    def drain_pending_teardown_diagnostics(self) -> tuple[ErrorDetail, ...]:
        """入()->lock排diags->回tuple"""
        with self._lock:
            if not self._pending_teardown_diags:
                return ()
            out = tuple(self._pending_teardown_diags)
            self._pending_teardown_diags.clear()
            return out

    def _slot_locked(self, module_id: ModuleId) -> _ModuleSlot:
        """入id->lock取建Slot->回Slot"""
        slot = self._slots.get(module_id)
        if slot is None:
            slot = _ModuleSlot(module_id=module_id)
            self._slots[module_id] = slot
        return slot

    def _is_unavailable_locked(self, slot: _ModuleSlot) -> bool:
        """入s->查停或靜默->回bool"""
        if self._container.state == ContainerState.STOPPED:
            return True
        return (
            slot.module_id != CORE_MODULE_ID
            and self._is_quiesced_fn is not None
            and self._is_quiesced_fn(slot.module_id)
        )

    def register_descriptors(self, descriptors: Sequence[ModuleDescriptor]) -> None:
        """入ds->升epoch卸變更->回None"""
        sdk_entries = build_sdk_catalog_entries(descriptors)
        if sdk_entries:
            _ScopedFinderState.instance().finder.ensure_sdk_catalog_entries(
                self._workspace_root.comparison_key,
                sdk_entries,
            )
        changed_slots: list[_ModuleSlot] = []
        with self._lock:
            new_map = {d.module_id: d for d in descriptors}
            for mid, slot in list(self._slots.items()):
                new_d = new_map.get(mid)
                old_d = slot.descriptor
                changed = (
                    new_d is None
                    or old_d is None
                    or new_d.module_dir != old_d.module_dir
                    or new_d.entry_file != old_d.entry_file
                    or new_d.declared_tasks != old_d.declared_tasks
                    or new_d.direct_dependencies != old_d.direct_dependencies
                )
                if changed and (slot.artifact is not None or old_d is not None):
                    slot.epoch += 1
                    changed_slots.append(slot)
                slot.descriptor = new_d
            cleared_mods = frozenset(s.module_id for s in changed_slots)
            to_close, to_purge = self._detach_slots_batch_locked(changed_slots)
            for mid, slot in list(self._slots.items()):
                if slot.descriptor is None and slot.artifact is None and not slot.retiring:
                    self._slots.pop(mid, None)
            for mid, desc in new_map.items():
                self._slot_locked(mid).descriptor = desc
        if cleared_mods:
            self._container.clear_degraded(cleared_mods)
        try:
            if to_close:
                with guard_standard_streams():
                    ev_diags = LifoResourceStack.run_closers(to_close)
                self._record_pending_teardown_diags(ev_diags)
        finally:
            for pkg in to_purge:
                ProtectedModuleLoader.cleanup_package(pkg)

    def _detach_slots_batch_locked(
        self,
        slots: Sequence[_ModuleSlot],
    ) -> tuple[tuple[TaggedCloser, ...], list[str]]:
        """入s->lock摘產物->回tuple"""
        if not slots:
            return ((), [])
        idle_prefixes: set[str] = set()
        immediate_pkgs: list[str] = []
        for slot in slots:
            art = slot.artifact
            slot.artifact = None
            slot.phase = _SlotPhase.UNLOADED
            slot.tasks.clear()
            self._default_services_cache.pop(slot.module_id, None)
            prefix = str(slot.module_id)
            if art is not None and art.in_flight > 0:
                slot.retiring.append((art, self._lifo_stack.pop_tagged_by_prefixes(frozenset({prefix}))))
            else:
                idle_prefixes.add(prefix)
                if art is not None:
                    immediate_pkgs.append(art.package_key)
        immediate_closers = self._lifo_stack.pop_tagged_by_prefixes(frozenset(idle_prefixes))
        return (immediate_closers, immediate_pkgs)

    def _raise_if_degraded(self, module_id: ModuleId, fallback_task: Optional[str] = None) -> None:
        """入id->降級拋Err->回None"""
        deg = self._container.get_degraded(module_id)
        if deg is not None:
            raise YscbError(
                deg.code,
                deg.message,
                remediation=deg.remediation,
                source_task=deg.source_task or fallback_task,
            )

    def ensure_module_artifact_loaded(self, module_id: ModuleId, *, record_runtime_degraded: bool = True) -> YscbModule:
        """入id->載mod驗未降級->回Mod/拋Err"""
        return self._ensure_artifact_loaded_impl(module_id, record_runtime_degraded=record_runtime_degraded, allow_degraded=False)

    def _ensure_artifact_loaded_impl(
        self,
        module_id: ModuleId,
        *,
        record_runtime_degraded: bool = True,
        allow_degraded: bool = False,
    ) -> YscbModule:
        """入id->load_lk載入->回Mod/拋Err"""
        for _attempt in range(3):
            with self._lock:
                slot = self._slot_locked(module_id)
                if self._is_unavailable_locked(slot):
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' is quiesced.")
                if slot.artifact is not None:
                    return slot.artifact.instance
                load_lk = slot.load_lock
            # Why: 先放註冊表鎖再取單槽鎖免阻塞他槽；重試時重取當下槽鎖防ABA跨槽並發。
            with load_lk:
                if not allow_degraded:
                    deg = self._container.get_degraded(module_id) if record_runtime_degraded else self._container.get_runtime_degraded(module_id)
                    if deg is not None:
                        raise YscbError(deg.code, deg.message, remediation=deg.remediation, source_task=deg.source_task)
                loaded = self._try_load_artifact_once(
                    module_id,
                    expected_slot=slot,
                    record_runtime_degraded=record_runtime_degraded,
                )
                if loaded is not None:
                    return loaded
        raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' concurrently reloaded during load.")

    def _try_load_artifact_once(
        self,
        module_id: ModuleId,
        *,
        expected_slot: Optional[_ModuleSlot] = None,
        record_runtime_degraded: bool = True,
    ) -> Optional[YscbModule]:
        """入id->載入核槽位與epoch->回Mod|None"""
        with self._lock:
            slot = self._slots.get(module_id)
            if slot is None:
                if expected_slot is not None and self._is_unavailable_locked(expected_slot):
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' is quiesced.")
                raise YscbError(ErrorCode.TASK_NOT_FOUND, f"Module '{module_id}' is not registered.")
            if self._is_unavailable_locked(slot):
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' is quiesced.")
            if slot.artifact is not None:
                return slot.artifact.instance
            if expected_slot is not None and slot is not expected_slot:
                return None
            desc, start_ep = slot.descriptor, slot.epoch
        if desc is None:
            raise YscbError(ErrorCode.TASK_NOT_FOUND, f"Module '{module_id}' is not registered.")
        art, bound_tasks = self._load_and_bind_tasks(module_id, desc, record_runtime_degraded=record_runtime_degraded)
        return self._commit_loaded_artifact(module_id, slot, art, bound_tasks, start_ep)

    def introspect_bound_route_specs(self, module_id: ModuleId) -> tuple[TaskRouteSpec, ...]:
        """入id->取RouteSpec->回tuple"""
        self.ensure_module_artifact_loaded(module_id, record_runtime_degraded=False)
        with self._lock:
            slot = self._slots.get(module_id)
            return tuple(t.route_spec for t in slot.tasks.values()) if slot is not None else ()

    def _load_and_bind_tasks(
        self, module_id: ModuleId, desc: ModuleDescriptor, *, record_runtime_degraded: bool,
    ) -> tuple[LoadedModuleArtifact, dict[TaskId, BoundTask]]:
        """入id,d->隔離載驗Task->回tuple"""
        try:
            in_mem = self._in_memory_modules.get(module_id)
            with resolve_active_profiler().scope_relative("LoadModule", module_id.value):
                with guard_standard_streams():
                    if module_id != CORE_MODULE_ID:
                        with (
                            active_step_invocation_scope(module_id, resolve_active_call_tree_id() or f"load-{module_id.value}"),
                            active_lazy_module_services_scope(
                                self._workspace_root,
                                module_id,
                                lambda mid=module_id: self._resolve_module_services(mid),
                            ),
                        ):
                            art = LoadedModuleArtifact(instance=in_mem, package_key="") if in_mem is not None else self._loader.load_module_artifact(desc)
                            try:
                                return (art, _validate_and_bind_module_tasks(module_id, desc, art.instance))
                            except BaseException:
                                ProtectedModuleLoader.cleanup_package(art.package_key)
                                raise
                    art = LoadedModuleArtifact(instance=in_mem, package_key="") if in_mem is not None else self._loader.load_module_artifact(desc)
                    try:
                        return (art, _validate_and_bind_module_tasks(module_id, desc, art.instance))
                    except BaseException:
                        ProtectedModuleLoader.cleanup_package(art.package_key)
                        raise
        except TaskCancelledException:
            raise
        except YscbError as exc:
            if record_runtime_degraded and exc.detail.code not in (ErrorCode.DAEMON_UNAVAILABLE, ErrorCode.TASK_NOT_FOUND):
                self._container.record_degraded(module_id, exc.detail)
            raise
        except (Exception, SystemExit, GeneratorExit) as exc:
            det = ErrorDetail(ErrorCode.MODULE_DEGRADED, f"Module '{module_id}' failed to load: {safe_exception_summary(exc)}")
            if record_runtime_degraded:
                self._container.record_degraded(module_id, det)
            raise YscbError(det.code, det.message) from exc

    def _commit_loaded_artifact(
        self,
        module_id: ModuleId,
        slot: _ModuleSlot,
        art: LoadedModuleArtifact,
        bound_tasks: dict[TaskId, BoundTask],
        start_ep: int,
    ) -> Optional[YscbModule]:
        """入s,a->核槽位與epoch提交->回Mod|None"""
        with self._lock:
            quiesced = self._is_unavailable_locked(slot)
            slot_live = self._slots.get(module_id) is slot
            epoch_ok = not quiesced and slot_live and slot.artifact is None and slot.epoch == start_ep
            if epoch_ok:
                slot.artifact, slot.tasks, slot.phase = art, bound_tasks, _SlotPhase.ARTIFACT_LOADED
                return art.instance
        ProtectedModuleLoader.cleanup_package(art.package_key)
        if quiesced:
            raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' quiesced during load.")
        return None

    def ensure_module_loaded_and_initialized(self, module_id: ModuleId) -> YscbModule:
        """入id->單飛跑init/start->回Mod"""
        cur_tid = threading.get_ident()
        cur_tree = resolve_active_call_tree_id()
        for _attempt in range(6):
            self._raise_if_degraded(module_id)
            with self._lock:
                slot = self._slot_locked(module_id)
                if self._is_unavailable_locked(slot):
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' is quiesced.")
                if slot.is_owned_by_lifecycle(cur_tid, cur_tree) and slot.artifact is not None:
                    return slot.artifact.instance
                eager_unstarted = (
                    self._require_eager_start
                    and slot.descriptor is not None
                    and slot.descriptor.eager_warmup
                    and slot.phase != _SlotPhase.STARTED
                )
                if (
                    not slot.initializing
                    and not slot.starting
                    and not eager_unstarted
                    and slot.artifact is not None
                    and slot.phase in (_SlotPhase.INITIALIZED, _SlotPhase.STARTED)
                ):
                    return slot.artifact.instance
            inst = self.ensure_module_artifact_loaded(module_id)
            start_ep = 0
            pinned_art: Optional[LoadedModuleArtifact] = None
            need_init = False
            need_start = False
            hook_tree = cur_tree or f"lc-{uuid.uuid4().hex}"
            with self._drain_cond:
                slot = self._slot_locked(module_id)
                if slot.is_owned_by_lifecycle(cur_tid, cur_tree) and slot.artifact is not None:
                    return slot.artifact.instance
                want_eager = self._require_eager_start and slot.descriptor is not None and slot.descriptor.eager_warmup
                while slot.initializing or (want_eager and slot.starting):
                    if self._is_unavailable_locked(slot):
                        raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' is quiesced.")
                    self._drain_cond.wait(timeout=0.05)
                if self._is_unavailable_locked(slot):
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' is quiesced.")
                self._raise_if_degraded(module_id)
                if slot.artifact is None or slot.artifact.instance is not inst:
                    continue
                need_init = slot.phase == _SlotPhase.ARTIFACT_LOADED
                need_start = (
                    self._require_eager_start
                    and slot.descriptor is not None
                    and slot.descriptor.eager_warmup
                    and slot.phase != _SlotPhase.STARTED
                )
                if not need_init and not need_start:
                    return slot.artifact.instance
                if need_init:
                    slot.initializing = True
                if need_start:
                    slot.starting = True
                slot.lifecycle_owner_tid = cur_tid
                slot.lifecycle_owner_trees.add(hook_tree)
                start_ep, pinned_art = slot.epoch, slot.artifact
                pinned_art.in_flight += 1
            try:
                if need_init:
                    inst = self._run_slot_lifecycle_hook(
                        module_id, inst, start_ep, _SlotPhase.INITIALIZED, "on_init", hook_tree
                    )
                if need_start:
                    self._run_slot_lifecycle_hook(
                        module_id, inst, start_ep, _SlotPhase.STARTED, "on_start", hook_tree
                    )
                return inst
            finally:
                with self._drain_cond:
                    s_fin = self._slot_locked(module_id)
                    if need_init:
                        s_fin.initializing = False
                    if need_start:
                        s_fin.starting = False
                    if s_fin.lifecycle_owner_tid == cur_tid:
                        s_fin.lifecycle_owner_tid = None
                    s_fin.lifecycle_owner_trees.discard(hook_tree)
                    self._drain_cond.notify_all()
                self._release_artifact_in_flight(module_id, require_non_none(pinned_art))
        raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' concurrently reloaded during init.")

    def _release_artifact_in_flight(self, mod_id: ModuleId, art: LoadedModuleArtifact, *, attach_to_step: bool = False) -> tuple[ErrorDetail, ...]:
        """入id,a->減數清退役->回tuple"""
        to_clean: list[tuple[LoadedModuleArtifact, tuple[TaggedCloser, ...]]] = []
        with self._drain_cond:
            slot = self._slot_locked(mod_id)
            art.in_flight = max(0, art.in_flight - 1)
            if slot.retiring:
                ready = [entry for entry in slot.retiring if entry[0].in_flight == 0]
                if ready:
                    to_clean = ready
                    slot.retiring = [entry for entry in slot.retiring if entry[0].in_flight > 0]
            if slot.descriptor is None and slot.artifact is None and not slot.retiring:
                self._slots.pop(mod_id, None)
            self._drain_cond.notify_all()
        retire_diags: list[ErrorDetail] = []
        deferred_base: Optional[BaseException] = None
        for r_art, r_closers in to_clean:
            try:
                with guard_standard_streams():
                    retire_diags.extend(LifoResourceStack.run_closers(r_closers))
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
            finally:
                ProtectedModuleLoader.cleanup_package(r_art.package_key)
        if retire_diags and not attach_to_step:
            self._record_pending_teardown_diags(retire_diags)
        if deferred_base is not None:
            raise deferred_base
        return tuple(retire_diags)

    def _run_slot_lifecycle_hook(
        self, module_id: ModuleId, inst: YscbModule, start_ep: int, target_phase: _SlotPhase, hook_tag: str,
        hook_tree_id: str,
    ) -> YscbModule:
        """入id,m->跑鉤敗逐出->回Mod"""
        _ = _ensure_scoped_finder()
        try:
            with (
                resolve_active_profiler().scope_relative("ModuleLifecycle", f"{module_id.value}.{hook_tag}"),
                guard_standard_streams(),
                active_step_invocation_scope(module_id, hook_tree_id),
            ):
                if self._require_eager_start:
                    with active_step_caller_env_scope({}):
                        with active_module_services_scope(self._resolve_module_services(module_id)):
                            close_fn = (
                                inst.on_init(self._workspace_root)
                                if target_phase == _SlotPhase.INITIALIZED
                                else inst.on_start(self._workspace_root)
                            )
                else:
                    with active_module_services_scope(self._resolve_module_services(module_id)):
                        close_fn = (
                            inst.on_init(self._workspace_root)
                            if target_phase == _SlotPhase.INITIALIZED
                            else inst.on_start(self._workspace_root)
                        )
        except TaskCancelledException:
            self._evict_failed_slot(module_id, start_ep)
            raise
        except YscbError as exc:
            self._evict_failed_slot(module_id, start_ep)
            if exc.detail.code not in (ErrorCode.DAEMON_UNAVAILABLE, ErrorCode.TASK_NOT_FOUND):
                self._container.record_degraded(module_id, exc.detail)
            raise
        except (Exception, SystemExit, GeneratorExit) as exc:
            self._evict_failed_slot(module_id, start_ep)
            label = "on_init" if target_phase == _SlotPhase.INITIALIZED else "warmup"
            det = ErrorDetail(ErrorCode.MODULE_DEGRADED, f"Module '{module_id}' {label} failed: {safe_exception_summary(exc)}")
            self._container.record_degraded(module_id, det)
            raise YscbError(det.code, det.message) from exc
        except BaseException:
            self._evict_failed_slot(module_id, start_ep)
            raise
        return self._commit_phase_or_abort(module_id, inst, start_ep, target_phase, close_fn, hook_tag)

    def _commit_phase_or_abort(
        self, module_id: ModuleId, inst: YscbModule, start_ep: int, target_phase: _SlotPhase,
        close_fn: Optional[Callable[[], None]], hook_tag: str,
    ) -> YscbModule:
        """入id,fn->核epoch推LIFO->回Mod/拋Err"""
        with self._lock:
            cur_slot_pkg = (
                self._slots[module_id].artifact.package_key
                if module_id in self._slots and self._slots[module_id].artifact is not None
                else ""
            )
        guarded_closer = (
            _wrap_guarded_closer(
                self._workspace_root,
                module_id,
                cur_slot_pkg,
                lambda mid=module_id: self._resolve_module_services(mid),
                close_fn,
            )
            if close_fn is not None
            else None
        )
        committed = False
        with self._lock:
            slot = self._slot_locked(module_id)
            if not self._is_unavailable_locked(slot) and slot.epoch == start_ep and slot.artifact is not None and slot.artifact.instance is inst:
                slot.phase = target_phase
                if guarded_closer is not None:
                    self._lifo_stack.push_closeable(f"{module_id}.{hook_tag}", guarded_closer)
                committed = True
        if committed:
            init_cb = self._on_module_initialized
            if target_phase == _SlotPhase.INITIALIZED and init_cb is not None:
                invoke_observer_safely(lambda: init_cb(module_id))
            return inst
        if guarded_closer is not None:
            void_diags = LifoResourceStack.run_void_closer(f"{module_id}.{hook_tag}", guarded_closer)
            self._record_pending_teardown_diags(void_diags)
        raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{module_id}' invalidated during {hook_tag}.")

    def _evict_failed_slot(self, module_id: ModuleId, expected_epoch: int) -> None:
        """入id,ep->升epoch清敗槽->回None"""
        to_close: tuple[TaggedCloser, ...] = ()
        to_purge: list[str] = []
        with self._lock:
            slot = self._slot_locked(module_id)
            if slot.epoch == expected_epoch:
                slot.epoch += 1
                to_close, to_purge = self._detach_slots_batch_locked((slot,))
        try:
            if to_close:
                with guard_standard_streams():
                    self._record_pending_teardown_diags(LifoResourceStack.run_closers(to_close))
        finally:
            for pkg in to_purge:
                ProtectedModuleLoader.cleanup_package(pkg)

    def warmup_modules(self, only_modules: Optional[frozenset[ModuleId]] = None) -> Mapping[ModuleId, Callable[[], None]]:
        """入only->篩預熱建鉤->回Mapping"""
        with self._lock:
            mod_ids = [
                m for m, s in self._slots.items()
                if s.descriptor is not None and s.descriptor.eager_warmup and not self._container.has_index_degraded(m)
                and (only_modules is None or m in only_modules)
            ]
        return {mid: self._build_idempotent_start_hook(mid) for mid in mod_ids}

    def _build_idempotent_start_hook(self, mod_id: ModuleId) -> Callable[[], None]:
        """入id->建start閉包->回fn"""
        def _run() -> None:
            cur_tid = threading.get_ident()
            cur_tree = resolve_active_call_tree_id()
            hook_tree = cur_tree or f"lc-{uuid.uuid4().hex}"
            inst = self.ensure_module_loaded_and_initialized(mod_id)
            with self._drain_cond:
                slot = self._slot_locked(mod_id)
                if slot.is_owned_by_lifecycle(cur_tid, cur_tree):
                    return
                while slot.starting or slot.initializing:
                    if self._is_unavailable_locked(slot):
                        raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{mod_id}' is quiesced.")
                    self._drain_cond.wait(timeout=0.05)
                if self._is_unavailable_locked(slot):
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{mod_id}' is quiesced.")
                self._raise_if_degraded(mod_id)
                if slot.phase == _SlotPhase.STARTED or slot.artifact is None or slot.artifact.instance is not inst:
                    return
                slot.starting = True
                slot.lifecycle_owner_tid = cur_tid
                slot.lifecycle_owner_trees.add(hook_tree)
                start_ep = slot.epoch
                pinned_art = slot.artifact
                pinned_art.in_flight += 1
            try:
                self._run_slot_lifecycle_hook(mod_id, inst, start_ep, _SlotPhase.STARTED, "on_start", hook_tree)
            finally:
                with self._drain_cond:
                    s_fin = self._slot_locked(mod_id)
                    s_fin.starting = False
                    if s_fin.lifecycle_owner_tid == cur_tid:
                        s_fin.lifecycle_owner_tid = None
                    s_fin.lifecycle_owner_trees.discard(hook_tree)
                    self._drain_cond.notify_all()
                self._release_artifact_in_flight(mod_id, pinned_art)

        return _run

    def is_lifecycle_owner_tree(self, tree_id: Optional[str]) -> bool:
        """入t->lock查跑鉤->回bool"""
        if not tree_id:
            return False
        with self._lock:
            return any(tree_id in slot.lifecycle_owner_trees for slot in self._slots.values())

    def map_batch_locally(self, task_id: TaskId, event_id: EventId, event_payloads: Sequence[JsonObject]) -> WorkerMapBatchReply:
        """入tid,eid->釘選映事件->回Rep"""
        pinned_art: Optional[LoadedModuleArtifact] = None
        try:
            with (
                active_lazy_module_services_scope(
                    self._workspace_root,
                    task_id.module_id,
                    lambda: self._resolve_module_services(task_id.module_id),
                ),
                active_step_invocation_scope(task_id.module_id, resolve_active_call_tree_id()),
                guard_standard_streams(),
            ):
                task, pinned_art = self._acquire_pinned_task(task_id, skip_module_init=True)
                skip, mapped_obj = task.map_subscription_batch(event_id, event_payloads)
            return WorkerMapBatchReply(ok=True, skip=skip, mapped_input=mapped_obj)
        except (TaskCancelledException, YscbError) as exc:
            return WorkerMapBatchReply(ok=False, error=exc.detail.with_fallback_task(str(task_id)))
        except (Exception, SystemExit, GeneratorExit) as exc:
            return WorkerMapBatchReply(ok=False, error=ErrorDetail(ErrorCode.BUSINESS_FAILURE, f"Event batch_mapper failed in '{task_id}': {safe_exception_summary(exc)}", source_task=str(task_id)))
        finally:
            if pinned_art is not None:
                self._release_artifact_in_flight(task_id.module_id, pinned_art)

    def unload_all_modules(self, *, grace_sec: float = 0.2) -> tuple[ErrorDetail, ...]:
        """入g->排空卸全mod->回tuple"""
        with self._lock:
            all_ids = frozenset(self._slots.keys())
        if all_ids:
            return self.unload_modules(all_ids, drain_in_flight=True, grace_sec=grace_sec, force_retire=True)
        return self.drain_pending_teardown_diagnostics()

    def unload_modules(
        self, modules: frozenset[ModuleId], *, drain_in_flight: bool = False, grace_sec: float = 2.0, force_retire: bool = False,
    ) -> tuple[ErrorDetail, ...]:
        """入mods->升epoch跑LIFO->回tuple"""
        deadline = time.monotonic() + clamp_wait_sec(grace_sec, min_sec=0.05, allow_none=False)
        forced_retiring: list[tuple[LoadedModuleArtifact, tuple[TaggedCloser, ...]]] = []
        with self._drain_cond:
            target_slots = [self._slot_locked(m) for m in modules]
            for s in target_slots:
                s.epoch += 1
            while drain_in_flight and any(s.has_active_or_retiring_work() for s in target_slots) and time.monotonic() < deadline:
                self._drain_cond.wait(timeout=0.02)
            immediate_closers, evicted_pkgs = self._detach_slots_batch_locked(target_slots)
            if force_retire:
                for s in target_slots:
                    forced_retiring.extend(s.retiring)
                    s.retiring.clear()
        self._container.clear_degraded(modules)
        with resolve_active_profiler().scope_relative("ModuleLifecycle/Unload"):
            return self._finalize_unloaded_batches(immediate_closers, evicted_pkgs, forced_retiring)

    def _finalize_unloaded_batches(
        self,
        immediate_closers: tuple[TaggedCloser, ...],
        evicted_pkgs: list[str],
        forced_retiring: list[tuple[LoadedModuleArtifact, tuple[TaggedCloser, ...]]],
    ) -> tuple[ErrorDetail, ...]:
        """入b->跑LIFO清pkg->回tuple"""
        diags: list[ErrorDetail] = list(self.drain_pending_teardown_diagnostics())
        deferred_base: Optional[BaseException] = None
        try:
            if immediate_closers:
                with guard_standard_streams():
                    diags.extend(LifoResourceStack.run_closers(immediate_closers))
        except BaseException as base_exc:
            deferred_base = base_exc
        finally:
            for pkg in evicted_pkgs:
                ProtectedModuleLoader.cleanup_package(pkg)
        for r_art, r_closers in forced_retiring:
            try:
                if r_closers:
                    with guard_standard_streams():
                        diags.extend(LifoResourceStack.run_closers(r_closers))
            except BaseException as base_exc:
                if deferred_base is None:
                    deferred_base = base_exc
            finally:
                ProtectedModuleLoader.cleanup_package(r_art.package_key)
        if deferred_base is not None:
            raise deferred_base
        return tuple(diags)

    def _acquire_pinned_task(
        self,
        task_id: TaskId,
        *,
        skip_module_init: bool = False,
    ) -> tuple[BoundTask, LoadedModuleArtifact]:
        """入tid->lock增in_flight->回tuple"""
        if not skip_module_init:
            self._raise_if_degraded(task_id.module_id, str(task_id))
        valid_phases = (
            (_SlotPhase.ARTIFACT_LOADED, _SlotPhase.INITIALIZED, _SlotPhase.STARTED)
            if skip_module_init
            else (_SlotPhase.INITIALIZED, _SlotPhase.STARTED)
        )
        cur_tid = threading.get_ident()
        cur_tree = resolve_active_call_tree_id()
        for _attempt in range(3):
            if skip_module_init:
                self._ensure_artifact_loaded_impl(task_id.module_id, allow_degraded=True)
            else:
                self.ensure_module_loaded_and_initialized(task_id.module_id)
            with self._drain_cond:
                slot = self._slot_locked(task_id.module_id)
                reentrant_lc = slot.is_owned_by_lifecycle(cur_tid, cur_tree)
                if slot.artifact is None or (slot.phase not in valid_phases and not reentrant_lc):
                    continue
                task = slot.tasks.get(task_id)
                if task is None:
                    raise YscbError(ErrorCode.TASK_NOT_FOUND, f"Task '{task_id}' not found in module '{task_id.module_id}'.", source_task=str(task_id))
                art = require_non_none(slot.artifact)
                art.in_flight += 1
                return (task, art)
        raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Module '{task_id.module_id}' concurrently reloaded during lookup.", source_task=str(task_id))

    def execute_step_locally(self, spec: LocalStepExecutionSpec) -> WorkerStepReply:
        """入spec->跑單步釋釘選->回Rep"""
        pinned_box: list[LoadedModuleArtifact] = []
        step_reply: Optional[WorkerStepReply] = None
        try:
            step_reply = self._run_counted_local_step(spec, pinned_box)
        finally:
            if pinned_box:
                retire_diags = self._release_artifact_in_flight(spec.task_id.module_id, pinned_box[0], attach_to_step=(step_reply is not None))
                if step_reply is not None and retire_diags:
                    step_reply = replace(step_reply, teardown_diagnostics=(*step_reply.teardown_diagnostics, *retire_diags))
        return require_non_none(step_reply)

    def _run_counted_local_step(self, spec: LocalStepExecutionSpec, pinned_box: list[LoadedModuleArtifact]) -> WorkerStepReply:
        """入spec->建Context跑單步->回Rep"""
        outbox = TaskLocalOutbox(spec.task_id, spec.base_lineage, workspace_scope=self._workspace_root.comparison_key)
        svc_box: list[ModuleRuntimeServices] = []

        def _get_step_services() -> ModuleRuntimeServices:
            if not svc_box:
                svc_box.append(self._resolve_module_services(spec.task_id.module_id))
            return svc_box[0]

        ctx = _StepTaskContext(self._workspace_root, spec, outbox, _get_step_services)
        try:
            spec.cancel_token.raise_if_cancelled()
            with (
                active_step_caller_env_scope(spec.caller_env),
                active_lazy_module_services_scope(self._workspace_root, spec.task_id.module_id, _get_step_services),
            ):
                task, pinned_art = self._acquire_pinned_task(spec.task_id, skip_module_init=spec.skip_module_init)
                pinned_box.append(pinned_art)
                with guard_standard_streams(allow_interactive_tty=(task.interactive_tty or spec.interactive_tty)):
                    with resolve_active_profiler().scope_relative("Task", spec.task_id.value):
                        step_out = task.execute_encoded_with_presentation(
                            spec.raw_input,
                            ctx,
                            include_presentation=spec.include_presentation,
                            expected_typed_output=spec.expected_typed_output,
                            typed_output_sink=spec.typed_output_sink,
                        )
            latched = ctx.latched_fatal_error()
            if latched is not None:
                outbox.discard()
                return WorkerStepReply(
                    ok=False,
                    fatal_abort_turn=True,
                    error=latched.with_fallback_task(str(spec.task_id)),
                )
            return WorkerStepReply(
                ok=True,
                raw_output=step_out.raw_output,
                committed_events=outbox.drain_committed(),
                rendered_text=step_out.rendered_text,
                exit_code=step_out.exit_code,
            )
        except (TaskCancelledException, YscbError) as exc:
            outbox.discard()
            latched = ctx.latched_fatal_error()
            if latched is not None:
                return WorkerStepReply(
                    ok=False,
                    fatal_abort_turn=True,
                    error=latched.with_fallback_task(str(spec.task_id)),
                )
            is_fatal = False if isinstance(exc, TaskCancelledException) else is_fatal_error_code(exc.detail.code)
            was_preempted = exc.detail.code == ErrorCode.TASK_PREEMPTED and spec.cancel_token.is_preempted
            return WorkerStepReply(ok=False, preempted=was_preempted, fatal_abort_turn=is_fatal, error=exc.detail.with_fallback_task(str(spec.task_id)))
        except (Exception, SystemExit, GeneratorExit) as exc:
            outbox.discard()
            latched = ctx.latched_fatal_error()
            if latched is not None:
                return WorkerStepReply(
                    ok=False,
                    fatal_abort_turn=True,
                    error=latched.with_fallback_task(str(spec.task_id)),
                )
            return WorkerStepReply(ok=False, error=ErrorDetail(ErrorCode.BUSINESS_FAILURE, safe_exception_summary(exc), source_task=str(spec.task_id)))
