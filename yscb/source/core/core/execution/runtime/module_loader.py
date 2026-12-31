"""職責:隔離載入_ScopedModuleFinder與yscb.<mod>.sdk虛擬命名空間;不管模組槽狀態機。
信任:Honest-but-Buggy;路徑防symlink,yscb.<mod>.sdk驗直接依賴DAG;描述符經契約驗證。
並發:單例_ScopedFinderState以RLock與sdk_load_lock護sys.meta_path及SDK快取。
"""

from __future__ import annotations

from abc import ABC
import builtins
from collections import deque
from dataclasses import dataclass, field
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
import types
from typing import ClassVar, Mapping, Optional, Protocol, Sequence, cast
import uuid

from core.execution.runtime.cli_contracts import CORE_MODULE_ID, MODULES_DIRNAME
from core.execution.runtime.contracts import ModuleDescriptor, YscbModule, YscbModuleConvertible
from core.execution.runtime.wire import ModuleSdkCatalogEntry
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
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.primitives import HostPath, ModuleId, require_pure_str

_SCOPED_PKG_PREFIX = "_yscb_v2_mod_"
_SDK_PKG_PREFIX = "_yscb_v2_sdk_"


@dataclass(slots=True)
class LoadedModuleArtifact:
    """產物;Post-init:鎖護in_flight"""

    instance: YscbModule
    package_key: str
    in_flight: int = 0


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


def ensure_scoped_finder() -> _ScopedModuleFinder:
    """入()->確保Finder置於meta_path首位->回Finder"""
    st = _ScopedFinderState.instance()
    with st.lock:
        if not sys.meta_path or sys.meta_path[0] is not st.finder:
            while st.finder in sys.meta_path:
                sys.meta_path.remove(st.finder)
            sys.meta_path.insert(0, st.finder)
    return st.finder


def ensure_sdk_catalog_entries(
    workspace_key: str,
    entries: Sequence[ModuleSdkCatalogEntry],
) -> None:
    """入ws與目錄序列->補登未註冊之SDK目錄項->回None"""
    _ScopedFinderState.instance().finder.ensure_sdk_catalog_entries(workspace_key, entries)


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
            finder = ensure_scoped_finder()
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
            finder = ensure_scoped_finder()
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
                    if ABC in raw_obj.__bases__ or Protocol in raw_obj.__bases__ or raw_obj.__dict__.get("_is_protocol") is True or inspect.isabstract(raw_obj):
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
