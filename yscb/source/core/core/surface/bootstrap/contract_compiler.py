"""職責：契約與任務索引隔離編譯、Tier 0 磁碟型別快取解析與輸出排版還原。
信任：子行程輸出、磁碟 manifest.json 與 tasks.index.json 皆不可信，經嚴格解析與重解析點防禦。
並發與I/O：外部模組匯入與子行程編譯嚴禁於 _reload_lock 持鎖內執行，避免重入死鎖。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import threading
from typing import Callable, Final, Iterable, Mapping, Optional, Sequence

from core.execution.runtime import (
    CORE_MODULE_ID,
    DEFAULT_CACHE_DIRNAME,
    MODULES_DIRNAME,
    ModuleDescriptor,
    ModuleProviderPort,
    ModuleSdkCatalogEntry,
    ProtectedModuleLoader,
    resolve_active_profiler,
)
from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    atomic_write_bytes,
    atomic_write_json,
    is_symlink_or_reparse,
    read_json_dict,
    read_nofollow_regular_bytes,
    resolve_contained_subpath,
    try_resolve_contained_subpath,
)
from core.foundation import (
    DataclassCodec,
    ErrorCode,
    HostPath,
    IS_WINDOWS,
    JsonObject,
    JsonValue,
    MAX_ENVELOPE_JSON_DEPTH,
    ModuleId,
    SchemaExporter,
    TaskId,
    YscbError,
    build_isolated_python_env,
    clone_strict_json_object,
    guard_standard_streams,
    require_pure_int,
    safe_exception_summary,
    strict_parse_json_object,
)
from core.metadata.config import ConfigStore, ModuleManifest, extract_json_schema_defaults, parse_manifest_dict
from core.metadata.contributes import compile_extension_points, core_builtin_extension_points
import core.packaging.env as _env
from core.surface.bootstrap.provider_adapter import (
    ProbedModuleArtifacts,
    build_manifest_sdk_catalog,
    compute_dir_py_fingerprint,
    load_valid_disk_tasks_index,
    resolve_manifest_direct_dependencies,
)
from core.surface.bootstrap.system_contracts import CompileContractsOutput
from core.surface.bootstrap.system_module import CoreSystemModule
from core.surface.cli import IndexedTaskEntry, ModuleTasksIndex, compile_tasks_index
from core.surface.sdk import ExitCodeProvider
from core.surface.sdk.advanced import format_output, lookup_compiled_module_contracts


_TIER1_COMPILE_INDEX_SNIPPET: Final[str] = (
    "import dataclasses, json, os, sys\n"
    "_proto_fd = os.dup(1)\n"
    "os.set_inheritable(_proto_fd, False)\n"
    "os.dup2(2, 1)\n"
    "_proto_out = os.fdopen(_proto_fd, 'w', encoding='utf-8', closefd=True)\n"
    "try:\n"
    "    from core.execution.runtime import ModuleDescriptor, ModuleSdkCatalogEntry, ProtectedModuleLoader\n"
    "    from core.foundation import DataclassCodec, HostPath, SchemaExporter, guard_standard_streams\n"
    "    from core.metadata.contributes import compile_extension_points\n"
    "    from core.surface.cli import compile_tasks_index\n"
    "    from core.surface.sdk.advanced import lookup_compiled_module_contracts\n"
    "    ws = HostPath(sys.argv[1])\n"
    "    desc = DataclassCodec.decode(ModuleDescriptor, json.loads(sys.argv[2]))\n"
    "    mf_desc = sys.argv[3]\n"
    "    sdk_entries = tuple(DataclassCodec.decode(ModuleSdkCatalogEntry, item) for item in json.loads(sys.argv[4])) if len(sys.argv) > 4 and sys.argv[4] else ()\n"
    "    mod_root = HostPath(sys.argv[5]) if len(sys.argv) > 5 and sys.argv[5] else None\n"
    "    try:\n"
    "        with guard_standard_streams():\n"
    "            ProtectedModuleLoader.register_sdk_catalog(ws.comparison_key, sdk_entries)\n"
    "            loader = ProtectedModuleLoader(ws, modules_root=mod_root)\n"
    "            art = loader.load_module_artifact(desc)\n"
    "            try:\n"
    "                idx = compile_tasks_index(art.instance)\n"
    "                if not idx.description and mf_desc:\n"
    "                    idx = dataclasses.replace(idx, description=mf_desc)\n"
    "                m_cfg, m_eps = lookup_compiled_module_contracts(art.instance)\n"
    "                cfg_sc = SchemaExporter.export(m_cfg, title=f'{desc.module_id.value}Config') if m_cfg is not None else None\n"
    "                ext_sc = compile_extension_points(desc.module_id, m_eps).to_json() if m_eps else None\n"
    "                _payload = json.dumps({'ok': True, 'index': idx.to_json_dict(), 'config_schema': cfg_sc, 'contributes_schema': ext_sc}, ensure_ascii=False)\n"
    "            finally:\n"
    "                loader.cleanup_package(art.package_key)\n"
    "    except ImportError as _imp_exc:\n"
    "        _payload = json.dumps({'ok': False, 'error_kind': 'import_error', 'error': f'{type(_imp_exc).__name__}: {_imp_exc}'}, ensure_ascii=False)\n"
    "    except Exception as _cmp_exc:\n"
    "        _payload = json.dumps({'ok': False, 'error_kind': 'compile_error', 'error': f'{type(_cmp_exc).__name__}: {_cmp_exc}'}, ensure_ascii=False)\n"
    "    _proto_out.write(_payload)\n"
    "    _proto_out.flush()\n"
    "finally:\n"
    "    _proto_out.close()\n"
)


_CORE_COMPILE_CONTRACTS_SNIPPET: Final[str] = (
    "import dataclasses, json, os, sys\n"
    "_proto_fd = os.dup(1)\n"
    "os.set_inheritable(_proto_fd, False)\n"
    "os.dup2(2, 1)\n"
    "_proto_out = os.fdopen(_proto_fd, 'w', encoding='utf-8', closefd=True)\n"
    "try:\n"
    "    _src_dir = sys.argv[1]\n"
    "    _mf_desc = sys.argv[2]\n"
    "    sys.path[:] = [_src_dir, *(p for p in sys.path if p not in ('', _src_dir))]\n"
    "    try:\n"
    "        from core.execution.runtime import CORE_MODULE_ID\n"
    "        from core.foundation import SchemaExporter, guard_standard_streams\n"
    "        from core.metadata.contributes import compile_extension_points, core_builtin_extension_points\n"
    "        from core.surface.bootstrap import CoreSystemModule\n"
    "        from core.surface.cli import compile_tasks_index\n"
    "        from core.surface.sdk.advanced import lookup_compiled_module_contracts\n"
    "        with guard_standard_streams():\n"
    "            idx = compile_tasks_index(CoreSystemModule)\n"
    "            if not idx.description and _mf_desc:\n"
    "                idx = dataclasses.replace(idx, description=_mf_desc)\n"
    "            m_cfg, _m_eps = lookup_compiled_module_contracts(CoreSystemModule)\n"
    "            cfg_sc = SchemaExporter.export(m_cfg, title='coreConfig') if m_cfg is not None else None\n"
    "            ext_sc = compile_extension_points(CORE_MODULE_ID, core_builtin_extension_points()).to_json()\n"
    "            _payload = json.dumps({'ok': True, 'index': idx.to_json_dict(), 'config_schema': cfg_sc, 'contributes_schema': ext_sc}, ensure_ascii=False)\n"
    "    except ImportError as _imp_exc:\n"
    "        _payload = json.dumps({'ok': False, 'error_kind': 'import_error', 'error': f'{type(_imp_exc).__name__}: {_imp_exc}'}, ensure_ascii=False)\n"
    "    except Exception as _cmp_exc:\n"
    "        _payload = json.dumps({'ok': False, 'error_kind': 'compile_error', 'error': f'{type(_cmp_exc).__name__}: {_cmp_exc}'}, ensure_ascii=False)\n"
    "    _proto_out.write(_payload)\n"
    "    _proto_out.flush()\n"
    "finally:\n"
    "    _proto_out.close()\n"
)


@dataclass(frozen=True, slots=True)
class Tier0OutputCacheEntry:
    """Tier0指紋與輸出型別凍結快取項"""
    fingerprint: str
    package_key: str
    output_types: Mapping[TaskId, object]


def resolve_tier0_disk_output_type(
    yscb_root: HostPath,
    module_provider: ModuleProviderPort,
    desc: ModuleDescriptor,
    task_id: TaskId,
    *,
    reload_lock: threading.RLock,
    is_closed_fn: Callable[[], bool],
    tier0_output_cache: dict[ModuleId, Tier0OutputCacheEntry],
    tier0_loaded_pkgs: list[str],
) -> Optional[object]:
    """入d/tid->鎖外載入型別持鎖快取->回object?"""
    fp = f"{desc.module_dir.comparison_key}:{desc.entry_file}:{compute_dir_py_fingerprint(desc.module_dir)}"
    with reload_lock:
        if is_closed_fn():
            return None
        pre_cached = tier0_output_cache.get(desc.module_id)
        if pre_cached is not None and pre_cached.fingerprint == fp:
            return pre_cached.output_types.get(task_id)

    disk_sdk_entries = tuple(
        ModuleSdkCatalogEntry(
            module_id=d.module_id,
            module_dir=d.module_dir,
            direct_dependencies=d.direct_dependencies,
        )
        for d in module_provider.list_modules()
        if d.module_id != CORE_MODULE_ID
    )
    ProtectedModuleLoader.register_sdk_catalog(yscb_root.comparison_key, disk_sdk_entries)
    loader = ProtectedModuleLoader(yscb_root)
    loaded_pkg_key: Optional[str] = None
    try:
        with guard_standard_streams():
            art = loader.load_module_artifact(desc)
            loaded_pkg_key = art.package_key
            mapping: dict[TaskId, object] = {
                bt.task_id: bt.metadata.output_type
                for bt in art.instance.tasks()
            }
    except (Exception, SystemExit):
        if loaded_pkg_key is not None:
            ProtectedModuleLoader.cleanup_package(loaded_pkg_key)
        return None
    except BaseException:
        if loaded_pkg_key is not None:
            ProtectedModuleLoader.cleanup_package(loaded_pkg_key)
        raise

    stale_pkg_key: Optional[str] = None
    committed_new_pkg = False
    try:
        with reload_lock:
            if is_closed_fn():
                return None
            cur_cached = tier0_output_cache.get(desc.module_id)
            if cur_cached is not None and cur_cached.fingerprint == fp:
                return cur_cached.output_types.get(task_id)
            cur_live_fp = (
                f"{desc.module_dir.comparison_key}:{desc.entry_file}:{compute_dir_py_fingerprint(desc.module_dir)}"
            )
            if cur_cached is not pre_cached or cur_live_fp != fp:
                if cur_cached is not None and cur_cached.fingerprint == cur_live_fp:
                    return cur_cached.output_types.get(task_id)
                return mapping.get(task_id)
            if cur_cached is not None:
                if cur_cached.package_key in tier0_loaded_pkgs:
                    tier0_loaded_pkgs.remove(cur_cached.package_key)
                stale_pkg_key = cur_cached.package_key
            if loaded_pkg_key is not None:
                tier0_loaded_pkgs.append(loaded_pkg_key)
                tier0_output_cache[desc.module_id] = Tier0OutputCacheEntry(
                    fingerprint=fp,
                    package_key=loaded_pkg_key,
                    output_types=mapping,
                )
                committed_new_pkg = True
            return mapping.get(task_id)
    finally:
        if not committed_new_pkg and loaded_pkg_key is not None:
            ProtectedModuleLoader.cleanup_package(loaded_pkg_key)
        if stale_pkg_key is not None:
            ProtectedModuleLoader.cleanup_package(stale_pkg_key)


def decode_task_presentation(
    output_tp: object,
    raw_value: JsonValue,
    *,
    render_human: bool,
) -> tuple[Optional[str], Optional[int]]:
    """入型別與原始值->於標準串流防護下解碼並格式化->回(人讀文字?,退出碼?)"""
    try:
        with guard_standard_streams():
            typed_val = DataclassCodec.decode(output_tp, raw_value)
            if not render_human:
                eff_code_only = (
                    require_pure_int(
                        typed_val.exit_code(),
                        "ExitCodeProvider.exit_code()",
                        min_val=None,
                        max_val=None,
                    )
                    if isinstance(typed_val, ExitCodeProvider)
                    else 0
                )
                return (None, eff_code_only)
            txt, code = format_output(typed_val)
        eff_code = int(code) if isinstance(typed_val, ExitCodeProvider) else 0
        return (txt, eff_code)
    except (TypeError, ValueError, YscbError):
        return (None, None)


def resolve_task_presentation_impl(
    yscb_root: HostPath,
    module_provider: ModuleProviderPort,
    output_types: Mapping[TaskId, object],
    task_entry: IndexedTaskEntry,
    raw_value: JsonValue,
    *,
    render_human: bool,
    reload_lock: threading.RLock,
    is_closed_fn: Callable[[], bool],
    tier0_output_cache: dict[ModuleId, Tier0OutputCacheEntry],
    tier0_loaded_pkgs: list[str],
) -> tuple[Optional[str], Optional[int]]:
    """入t/v->解碼排版->回tuple"""
    with reload_lock:
        if is_closed_fn():
            return (None, None)
    mem_tp = output_types.get(task_entry.task_id)
    if mem_tp is not None:
        if not render_human and not task_entry.custom_exit_code:
            return (None, 0)
        return decode_task_presentation(mem_tp, raw_value, render_human=render_human)

    needs_custom = (render_human and task_entry.custom_render) or task_entry.custom_exit_code
    if not needs_custom:
        return (None, None)

    desc = module_provider.get_module(task_entry.task_id.module_id)
    if desc is None or desc.module_id == CORE_MODULE_ID:
        return (None, None)
    if desc.venv_python is None:
        disk_tp = resolve_tier0_disk_output_type(
            yscb_root,
            module_provider,
            desc,
            task_entry.task_id,
            reload_lock=reload_lock,
            is_closed_fn=is_closed_fn,
            tier0_output_cache=tier0_output_cache,
            tier0_loaded_pkgs=tier0_loaded_pkgs,
        )
        if disk_tp is None:
            return (None, None)
        return decode_task_presentation(disk_tp, raw_value, render_human=render_human)

    return (None, None)


def persist_core_disk_index_if_present(
    yscb_root: HostPath,
    *,
    expected_task_ids: Optional[frozenset[str]] = None,
) -> None:
    """入root->寫core索引->回None"""
    core_dir = try_resolve_contained_subpath(yscb_root, MODULES_DIRNAME, CORE_MODULE_ID.value)
    if core_dir is None or not os.path.isdir(str(core_dir)) or is_symlink_or_reparse(str(core_dir)):
        return
    idx_hp = try_resolve_contained_subpath(core_dir, "tasks.index.json")
    running_disk_core = core_dir.path in Path(__file__).resolve().parents
    existing_doc: Optional[JsonObject] = None
    existing_valid = False
    existing_task_ids: Optional[frozenset[str]] = None
    idx_mtime_ns: int = -1
    if idx_hp is not None and os.path.isfile(str(idx_hp)) and not is_symlink_or_reparse(str(idx_hp)):
        try:
            idx_mtime_ns = os.lstat(str(idx_hp)).st_mtime_ns
            raw_existing = read_nofollow_regular_bytes(str(idx_hp), max_bytes=MAX_JSON_FILE_BYTES)
            if raw_existing is not None:
                parsed_doc = strict_parse_json_object(raw_existing.decode("utf-8"))
                parsed_idx = ModuleTasksIndex.from_json_dict(parsed_doc)
                if parsed_idx.module_id == CORE_MODULE_ID:
                    existing_doc = parsed_doc
                    existing_valid = True
                    existing_task_ids = frozenset(t.task_id.value for t in parsed_idx.tasks)
        except (OSError, UnicodeDecodeError, ValueError, YscbError):
            pass
    if existing_valid and not running_disk_core:
        return
    if (
        existing_valid
        and running_disk_core
        and expected_task_ids is not None
        and existing_task_ids == expected_task_ids
        and idx_mtime_ns >= 0
    ):
        boot_dir = Path(__file__).resolve().parent
        src_paths = [
            core_dir.path / "manifest.json",
            boot_dir / "system_module.py",
            boot_dir / "system_groups.py",
            boot_dir / "system_pkg_ops.py",
            boot_dir / "system_render.py",
            boot_dir / "system_contracts.py",
            boot_dir.parent / "cli" / "index_compiler.py",
        ]
        max_src_ns = 0
        src_ok = True
        for sp in src_paths:
            try:
                st_ns = os.lstat(str(sp)).st_mtime_ns
                if st_ns > max_src_ns:
                    max_src_ns = st_ns
            except OSError:
                src_ok = False
                break
        if src_ok and idx_mtime_ns >= max_src_ns:
            return
    expected_doc = compile_tasks_index(CoreSystemModule).to_json_dict()
    if existing_valid and existing_doc == expected_doc:
        return
    try:
        dest = resolve_contained_subpath(core_dir, "tasks.index.json")
        atomic_write_json(dest, expected_doc)
    except (OSError, ValueError, YscbError):
        pass


def _execute_compile_subprocess(
    yscb_root: HostPath,
    cmd: list[str],
    pythonpath: str,
    *,
    label: str,
) -> tuple[Optional[ProbedModuleArtifacts], str, str]:
    """入指令列與PYTHONPATH->於隔離UTF-8子行程執行契約編譯並解析JSON回傳->回(產物?,錯誤類,詳情)"""
    with resolve_active_profiler().scope_relative("Contracts/SubprocessCompile", label):
        sub_env = build_isolated_python_env()
        sub_env["PYTHONPATH"] = pythonpath
        sub_env["PYTHONDONTWRITEBYTECODE"] = "1"
        sub_env["PYTHONUTF8"] = "1"
        sub_env["PYTHONIOENCODING"] = "utf-8"
        win_flags = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0
        try:
            cp = subprocess.run(
                cmd,
                cwd=str(yscb_root),
                env=sub_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15.0,
                check=False,
                creationflags=win_flags,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return (None, "subprocess_error", safe_exception_summary(exc))
        raw_out = cp.stdout.strip()
        if not raw_out:
            err_msg = cp.stderr.strip() or f"subprocess exited with code {cp.returncode}"
            return (None, "subprocess_error", err_msg)
        try:
            doc = strict_parse_json_object(raw_out)
            if doc.get("ok") is not True:
                err_kind = str(doc.get("error_kind") or "compile_error")
                err_txt = str(doc.get("error") or cp.stderr.strip() or "unknown compile error")
                return (None, err_kind, err_txt)
            if not isinstance(doc.get("index"), Mapping):
                return (None, "compile_error", f"Missing 'index' object in {label} output.")
            idx_obj = ModuleTasksIndex.from_json_dict(doc["index"])
            raw_cfg_sc = doc.get("config_schema")
            raw_ext_sc = doc.get("contributes_schema")
            return (
                ProbedModuleArtifacts(
                    tasks_index=idx_obj,
                    config_schema=dict(raw_cfg_sc) if isinstance(raw_cfg_sc, Mapping) else None,
                    contributes_schema=dict(raw_ext_sc) if isinstance(raw_ext_sc, Mapping) else None,
                ),
                "",
                "",
            )
        except (ValueError, YscbError) as exc:
            return (None, "compile_error", safe_exception_summary(exc))


def _run_contract_compile_subprocess(
    yscb_root: HostPath,
    python_exe: HostPath,
    desc: ModuleDescriptor,
    mf_description: str,
    sdk_catalog: Sequence[ModuleSdkCatalogEntry] = (),
    *,
    modules_root: Optional[HostPath] = None,
) -> tuple[Optional[ProbedModuleArtifacts], str, str]:
    """入py/d/選配modules_root->隔離子行程編譯契約->回(產物?,錯誤類,詳情)"""
    desc_json = json.dumps(DataclassCodec.encode_object(desc), separators=(",", ":"), ensure_ascii=False)
    sdk_cat_json = json.dumps(
        [DataclassCodec.encode_object(entry) for entry in sdk_catalog],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    mod_root_arg = str(modules_root) if modules_root is not None else ""
    return _execute_compile_subprocess(
        yscb_root,
        [
            str(python_exe),
            "-X",
            "utf8",
            "-B",
            "-c",
            _TIER1_COMPILE_INDEX_SNIPPET,
            str(yscb_root),
            desc_json,
            mf_description,
            sdk_cat_json,
            mod_root_arg,
        ],
        str(Path(__file__).resolve().parents[3]),
        label="contract compiler",
    )


def _compile_tier1_tasks_index(
    yscb_root: HostPath,
    venv_py: HostPath,
    desc: ModuleDescriptor,
    mf_description: str,
    sdk_catalog: Sequence[ModuleSdkCatalogEntry] = (),
) -> Optional[ProbedModuleArtifacts]:
    """入py/d->隔stdout探索引->回產物?"""
    art, _kind, _err = _run_contract_compile_subprocess(
        yscb_root,
        venv_py,
        desc,
        mf_description,
        sdk_catalog,
    )
    return art


_CONTRACTS_CACHE_MAX_ENTRIES: Final[int] = 32
_CONTRACTS_DISK_CACHE_SCHEMA_VERSION: Final[int] = 1
_SIBLING_MANIFEST_CACHE_MAX_ENTRIES: Final[int] = 64


@dataclass(frozen=True, slots=True)
class FileStatStamp:
    """檔案身分指紋（mtime_ns + size + ino），防同 tick 原子替換殘留。"""

    mtime_ns: int
    size: int
    ino: int


@dataclass(frozen=True, slots=True)
class ContractsDiskSnapshot:
    """契約磁碟快取檔之驗證快照。"""

    path_key: str
    stamp: FileStatStamp
    entries: dict[str, dict[str, object]]


@dataclass(frozen=True, slots=True)
class SiblingManifestSnapshot:
    """兄弟模組 source/*/manifest.json 之驗證快照。"""

    stamp: FileStatStamp
    manifest: ModuleManifest


@dataclass(frozen=True, slots=True)
class InstalledManifestsSnapshot:
    """已安裝模組清單快取快照（以 callable 身分、yscb.config*.json 與 .modules/*/manifest.json 驗證）。"""

    fn_ref: Callable[[], dict[ModuleId, ModuleManifest]]
    stamps: tuple[tuple[str, Optional[FileStatStamp]], ...]
    manifests: dict[ModuleId, ModuleManifest]


@dataclass(slots=True)
class ContractsCompileRuntimeCache:
    """WorkspaceKernel 實例持有之契約編譯期記憶體快取容器。"""

    compiled: dict[tuple[str, str], tuple[str, CompileContractsOutput]] = field(default_factory=dict)
    disk_snapshot: Optional[ContractsDiskSnapshot] = None
    sibling_manifests: dict[str, SiblingManifestSnapshot] = field(default_factory=dict)
    installed_manifests: Optional[InstalledManifestsSnapshot] = None

    def clear(self) -> None:
        """入->清空所有契約編譯快取快照->回None"""
        self.compiled.clear()
        self.disk_snapshot = None
        self.sibling_manifests.clear()
        self.installed_manifests = None


def _stat_path_entry(path_str: str) -> Optional[FileStatStamp]:
    """入路徑->以 lstat 取非符號連結檔案或目錄指紋->回 FileStatStamp?"""
    try:
        st = os.lstat(path_str)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode) or (IS_WINDOWS and is_symlink_or_reparse(path_str)):
        return None
    return FileStatStamp(mtime_ns=st.st_mtime_ns, size=st.st_size, ino=st.st_ino)


def _compute_installed_manifests_stamps(
    yscb_root: HostPath,
    *,
    host_dir: Optional[HostPath] = None,
) -> tuple[tuple[str, Optional[FileStatStamp]], ...]:
    """收集影響 discover_manifests_fn 結果之設定檔與 .modules/*/manifest.json 指紋。"""
    stamps: list[tuple[str, Optional[FileStatStamp]]] = []
    eff_host_dir = str(host_dir) if host_dir is not None else str(yscb_root.path.parent)
    for cfg_name in ("yscb.config.json", "yscb.config.local.json"):
        cfg_p = os.path.join(eff_host_dir, cfg_name)
        stamps.append((cfg_p, _stat_path_entry(cfg_p)))
    mods_dir = os.path.join(str(yscb_root), MODULES_DIRNAME)
    stamps.append((mods_dir, _stat_path_entry(mods_dir)))
    try:
        with os.scandir(mods_dir) as it:
            names = sorted(e.name for e in it if not e.is_symlink() and e.is_dir(follow_symlinks=False))
    except OSError:
        names = []
    for nm in names:
        mf_p = os.path.join(mods_dir, nm, "manifest.json")
        stamps.append((mf_p, _stat_path_entry(mf_p)))
    return tuple(stamps)


def _resolve_installed_manifests_cached(
    yscb_root: HostPath,
    discover_manifests_fn: Callable[[], dict[ModuleId, ModuleManifest]],
    *,
    host_dir: Optional[HostPath] = None,
    runtime_cache: Optional[ContractsCompileRuntimeCache] = None,
    cache_lock: Optional[threading.RLock] = None,
) -> dict[ModuleId, ModuleManifest]:
    """於 runtime_cache 可用時依設定檔與 .modules 指紋重用已安裝模組清單。"""
    if runtime_cache is None:
        return dict(discover_manifests_fn())
    cur_stamps = _compute_installed_manifests_stamps(yscb_root, host_dir=host_dir)
    if cache_lock is not None:
        with cache_lock:
            snap = runtime_cache.installed_manifests
    else:
        snap = runtime_cache.installed_manifests
    if snap is not None and snap.fn_ref is discover_manifests_fn and snap.stamps == cur_stamps:
        return dict(snap.manifests)
    fresh = dict(discover_manifests_fn())
    new_snap = InstalledManifestsSnapshot(
        fn_ref=discover_manifests_fn,
        stamps=cur_stamps,
        manifests=dict(fresh),
    )
    if cache_lock is not None:
        with cache_lock:
            runtime_cache.installed_manifests = new_snap
    else:
        runtime_cache.installed_manifests = new_snap
    return fresh


def _stat_regular_file(path_str: str) -> Optional[FileStatStamp]:
    """入路徑->以 lstat 驗證一般檔案且非符號連結->回 FileStatStamp?"""
    try:
        st = os.lstat(path_str)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or is_symlink_or_reparse(path_str):
        return None
    return FileStatStamp(mtime_ns=st.st_mtime_ns, size=st.st_size, ino=st.st_ino)


def _build_compile_sdk_catalog(
    yscb_root: HostPath,
    discover_manifests_fn: Callable[[], dict[ModuleId, ModuleManifest]],
    target_mf: ModuleManifest,
    target_source_dir: HostPath,
    *,
    host_dir: Optional[HostPath] = None,
    runtime_cache: Optional[ContractsCompileRuntimeCache] = None,
    cache_lock: Optional[threading.RLock] = None,
) -> tuple[tuple[ModuleSdkCatalogEntry, ...], dict[ModuleId, ModuleManifest]]:
    """入目標清單與源碼目錄->合併已安裝與source/兄弟模組SDK目錄->回(條目元組,合併清單表)"""
    manifests: dict[ModuleId, ModuleManifest] = _resolve_installed_manifests_cached(
        yscb_root,
        discover_manifests_fn,
        host_dir=host_dir,
        runtime_cache=runtime_cache,
        cache_lock=cache_lock,
    )
    dirs_by_id: dict[ModuleId, HostPath] = {}
    for mod_id in manifests:
        if mod_id == CORE_MODULE_ID:
            continue
        mod_dir = try_resolve_contained_subpath(yscb_root, MODULES_DIRNAME, mod_id.value)
        if mod_dir is not None and os.path.isdir(str(mod_dir)) and not is_symlink_or_reparse(str(mod_dir)):
            dirs_by_id[mod_id] = mod_dir
    src_root = try_resolve_contained_subpath(yscb_root, "source")
    if src_root is not None and os.path.isdir(str(src_root)) and not is_symlink_or_reparse(str(src_root)):
        try:
            with os.scandir(str(src_root)) as it:
                for ent in it:
                    if ent.is_symlink() or not ent.is_dir(follow_symlinks=False):
                        continue
                    sib_dir = try_resolve_contained_subpath(src_root, ent.name)
                    if sib_dir is None or is_symlink_or_reparse(str(sib_dir)):
                        continue
                    mf_hp = try_resolve_contained_subpath(sib_dir, "manifest.json")
                    if mf_hp is None:
                        continue
                    mf_stamp = _stat_regular_file(str(mf_hp))
                    if mf_stamp is None:
                        continue
                    mf_key = mf_hp.comparison_key
                    cached_sib: Optional[SiblingManifestSnapshot] = None
                    if runtime_cache is not None:
                        if cache_lock is not None:
                            with cache_lock:
                                cached_sib = runtime_cache.sibling_manifests.get(mf_key)
                        else:
                            cached_sib = runtime_cache.sibling_manifests.get(mf_key)
                    if cached_sib is not None and cached_sib.stamp == mf_stamp:
                        sib_mf = cached_sib.manifest
                    else:
                        try:
                            sib_mf = parse_manifest_dict(read_json_dict(mf_hp))
                        except (OSError, ValueError, YscbError):
                            continue
                        if runtime_cache is not None:
                            snap = SiblingManifestSnapshot(stamp=mf_stamp, manifest=sib_mf)
                            if cache_lock is not None:
                                with cache_lock:
                                    if (
                                        len(runtime_cache.sibling_manifests) >= _SIBLING_MANIFEST_CACHE_MAX_ENTRIES
                                        and mf_key not in runtime_cache.sibling_manifests
                                    ):
                                        runtime_cache.sibling_manifests.pop(next(iter(runtime_cache.sibling_manifests)))
                                    runtime_cache.sibling_manifests[mf_key] = snap
                            else:
                                if (
                                    len(runtime_cache.sibling_manifests) >= _SIBLING_MANIFEST_CACHE_MAX_ENTRIES
                                    and mf_key not in runtime_cache.sibling_manifests
                                ):
                                    runtime_cache.sibling_manifests.pop(next(iter(runtime_cache.sibling_manifests)))
                                runtime_cache.sibling_manifests[mf_key] = snap
                    if sib_mf.id != CORE_MODULE_ID:
                        manifests[sib_mf.id] = sib_mf
                        dirs_by_id[sib_mf.id] = sib_dir
        except OSError:
            pass
    manifests[target_mf.id] = target_mf
    if target_mf.id != CORE_MODULE_ID:
        dirs_by_id[target_mf.id] = target_source_dir
    entries: list[ModuleSdkCatalogEntry] = []
    for mod_id in sorted(dirs_by_id.keys(), key=lambda m: m.value):
        entries.append(
            ModuleSdkCatalogEntry(
                module_id=mod_id,
                module_dir=dirs_by_id[mod_id],
                direct_dependencies=resolve_manifest_direct_dependencies(manifests[mod_id], manifests),
            )
        )
    return (tuple(entries), manifests)


def _run_core_source_compile_subprocess(
    yscb_root: HostPath,
    source_dir: HostPath,
    mf_description: str,
) -> tuple[Optional[ProbedModuleArtifacts], str, str]:
    """入source_dir->隔離子行程由磁碟源碼編譯core契約->回(產物?,錯誤類,詳情)"""
    return _execute_compile_subprocess(
        yscb_root,
        [
            sys.executable,
            "-X",
            "utf8",
            "-B",
            "-c",
            _CORE_COMPILE_CONTRACTS_SNIPPET,
            str(source_dir),
            mf_description,
        ],
        str(source_dir),
        label="core contract compiler",
    )


def _contracts_disk_cache_path(yscb_root: HostPath) -> Optional[HostPath]:
    """入倉根->定位磁碟契約編譯快取檔路徑->回HostPath?"""
    return try_resolve_contained_subpath(
        yscb_root, DEFAULT_CACHE_DIRNAME, "core", "contracts_compile_cache.json"
    )


def _read_contracts_disk_entries(
    cache_hp: Optional[HostPath],
    *,
    runtime_cache: Optional[ContractsCompileRuntimeCache] = None,
    cache_lock: Optional[threading.RLock] = None,
) -> dict[str, dict[str, object]]:
    """入快取路徑->以 lstat 快照或安全磁碟讀取有效 v1 快取條目表->回dict"""
    if cache_hp is None:
        return {}
    stamp = _stat_regular_file(str(cache_hp))
    if stamp is None:
        if runtime_cache is not None:
            if cache_lock is not None:
                with cache_lock:
                    if (
                        runtime_cache.disk_snapshot is not None
                        and runtime_cache.disk_snapshot.path_key == cache_hp.comparison_key
                    ):
                        runtime_cache.disk_snapshot = None
            elif (
                runtime_cache.disk_snapshot is not None
                and runtime_cache.disk_snapshot.path_key == cache_hp.comparison_key
            ):
                runtime_cache.disk_snapshot = None
        return {}
    path_key = cache_hp.comparison_key
    if runtime_cache is not None:
        if cache_lock is not None:
            with cache_lock:
                snap = runtime_cache.disk_snapshot
        else:
            snap = runtime_cache.disk_snapshot
        if snap is not None and snap.path_key == path_key and snap.stamp == stamp:
            return snap.entries
    try:
        raw_b = read_nofollow_regular_bytes(str(cache_hp), max_bytes=MAX_JSON_FILE_BYTES)
        if raw_b is None:
            return {}
        doc = strict_parse_json_object(raw_b.decode("utf-8"))
        if doc.get("schema_version") != _CONTRACTS_DISK_CACHE_SCHEMA_VERSION:
            return {}
        raw_entries = doc.get("entries")
        if not isinstance(raw_entries, Mapping):
            return {}
        out: dict[str, dict[str, object]] = {}
        for k, v in raw_entries.items():
            if type(k) is str and isinstance(v, Mapping):
                fp_v = v.get("fp")
                out_v = v.get("out")
                if type(fp_v) is str and isinstance(out_v, Mapping):
                    out[k] = {"fp": fp_v, "out": dict(out_v)}
        if runtime_cache is not None:
            new_snap = ContractsDiskSnapshot(path_key=path_key, stamp=stamp, entries=out)
            if cache_lock is not None:
                with cache_lock:
                    runtime_cache.disk_snapshot = new_snap
            else:
                runtime_cache.disk_snapshot = new_snap
        return out
    except (OSError, UnicodeDecodeError, ValueError, YscbError):
        return {}


def _lookup_contracts_cache(
    yscb_root: HostPath,
    cache_key: tuple[str, str],
    fp: str,
    contracts_cache: Optional[dict[tuple[str, str], tuple[str, CompileContractsOutput]]],
    cache_lock: Optional[threading.RLock],
    *,
    runtime_cache: Optional[ContractsCompileRuntimeCache] = None,
) -> Optional[CompileContractsOutput]:
    """入鍵與指紋->先查記憶體再查磁碟LRU快取並回填記憶體->回CompileContractsOutput?"""
    if not fp:
        return None
    mem_cache = runtime_cache.compiled if runtime_cache is not None else contracts_cache
    if mem_cache is not None:
        if cache_lock is not None:
            with cache_lock:
                cached_item = mem_cache.get(cache_key)
        else:
            cached_item = mem_cache.get(cache_key)
        if cached_item is not None and cached_item[0] == fp:
            return cached_item[1]
    cache_hp = _contracts_disk_cache_path(yscb_root)
    disk_key = f"{cache_key[0]}|{cache_key[1]}"
    disk_entries = _read_contracts_disk_entries(
        cache_hp,
        runtime_cache=runtime_cache,
        cache_lock=cache_lock,
    )
    hit = disk_entries.get(disk_key)
    if hit is None or hit.get("fp") != fp:
        return None
    try:
        decoded = DataclassCodec.decode(CompileContractsOutput, hit["out"])
    except (TypeError, ValueError, YscbError):
        return None
    if mem_cache is not None:
        if cache_lock is not None:
            with cache_lock:
                if len(mem_cache) >= _CONTRACTS_CACHE_MAX_ENTRIES and cache_key not in mem_cache:
                    mem_cache.pop(next(iter(mem_cache)))
                mem_cache[cache_key] = (fp, decoded)
        else:
            if len(mem_cache) >= _CONTRACTS_CACHE_MAX_ENTRIES and cache_key not in mem_cache:
                mem_cache.pop(next(iter(mem_cache)))
            mem_cache[cache_key] = (fp, decoded)
    return decoded


def _store_contracts_cache(
    yscb_root: HostPath,
    cache_key: tuple[str, str],
    fp: str,
    out: CompileContractsOutput,
    contracts_cache: Optional[dict[tuple[str, str], tuple[str, CompileContractsOutput]]],
    cache_lock: Optional[threading.RLock],
    *,
    runtime_cache: Optional[ContractsCompileRuntimeCache] = None,
) -> None:
    """入編譯結果->寫入記憶體與磁碟有界LRU快取（失敗靜默容忍）->回None"""
    if not fp:
        return
    mem_cache = runtime_cache.compiled if runtime_cache is not None else contracts_cache
    if mem_cache is not None:
        if cache_lock is not None:
            with cache_lock:
                if len(mem_cache) >= _CONTRACTS_CACHE_MAX_ENTRIES and cache_key not in mem_cache:
                    mem_cache.pop(next(iter(mem_cache)))
                mem_cache[cache_key] = (fp, out)
        else:
            if len(mem_cache) >= _CONTRACTS_CACHE_MAX_ENTRIES and cache_key not in mem_cache:
                mem_cache.pop(next(iter(mem_cache)))
            mem_cache[cache_key] = (fp, out)
    cache_hp = _contracts_disk_cache_path(yscb_root)
    if cache_hp is None:
        return
    disk_key = f"{cache_key[0]}|{cache_key[1]}"
    try:
        entries = dict(
            _read_contracts_disk_entries(
                cache_hp,
                runtime_cache=runtime_cache,
                cache_lock=cache_lock,
            )
        )
        entries.pop(disk_key, None)
        entries[disk_key] = {"fp": fp, "out": DataclassCodec.encode_object(out)}
        while len(entries) > _CONTRACTS_CACHE_MAX_ENTRIES:
            entries.pop(next(iter(entries)))
        os.makedirs(str(cache_hp.path.parent), exist_ok=True)
        normalized = clone_strict_json_object(
            {"schema_version": _CONTRACTS_DISK_CACHE_SCHEMA_VERSION, "entries": entries},
            max_depth=MAX_ENVELOPE_JSON_DEPTH + 1,
            label="contracts_compile_cache",
        )
        encoded = (
            json.dumps(normalized, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n"
        ).encode("utf-8")
        atomic_write_bytes(cache_hp, encoded)
        if runtime_cache is not None:
            new_stamp = _stat_regular_file(str(cache_hp))
            new_snap = (
                ContractsDiskSnapshot(
                    path_key=cache_hp.comparison_key,
                    stamp=new_stamp,
                    entries=entries,
                )
                if new_stamp is not None
                else None
            )
            if cache_lock is not None:
                with cache_lock:
                    runtime_cache.disk_snapshot = new_snap
            else:
                runtime_cache.disk_snapshot = new_snap
    except (OSError, TypeError, ValueError, YscbError):
        pass


_CONTRACTS_FP_EXCLUDE_DIRS: Final[frozenset[str]] = frozenset({"node_modules"})
_CONTRACTS_FP_ROOT_EXCLUDE_DIRS: Final[frozenset[str]] = frozenset({"tests", "extension_src"})


def _sdk_dir_fingerprint_token(mod_dir: HostPath) -> str:
    """入模組目錄->組裝sdk.py與sdk/子樹之mtime+size指紋字串->回str"""
    parts: list[str] = []
    mod_s = str(mod_dir)
    sdk_py = os.path.join(mod_s, "sdk.py")
    try:
        st_f = os.lstat(sdk_py)
        if stat.S_ISREG(st_f.st_mode) and (not IS_WINDOWS or not is_symlink_or_reparse(sdk_py)):
            parts.append(f"sdk.py:{st_f.st_mtime_ns}:{st_f.st_size}")
    except OSError:
        pass
    sdk_dir_p = os.path.join(mod_s, "sdk")
    try:
        st_d = os.lstat(sdk_dir_p)
        if stat.S_ISDIR(st_d.st_mode) and (not IS_WINDOWS or not is_symlink_or_reparse(sdk_dir_p)):
            sdk_dir = try_resolve_contained_subpath(mod_dir, "sdk")
            if sdk_dir is not None:
                parts.append(f"sdk/:{compute_dir_py_fingerprint(sdk_dir)}")
    except OSError:
        pass
    return ";".join(parts)


def _compute_contracts_cache_fingerprint(
    source_dir: HostPath,
    mf_hp: HostPath,
    sdk_catalog: Sequence[ModuleSdkCatalogEntry],
    *,
    target_module_id: Optional[ModuleId] = None,
) -> str:
    """入源碼目錄、manifest與SDK目錄->算確定性mtime+size指紋->回hex字串"""
    h = hashlib.sha256()
    h.update(f"py:{sys.executable}\n".encode("utf-8"))
    try:
        st_cc = os.stat(__file__, follow_symlinks=False)
        h.update(f"cc:{st_cc.st_mtime_ns}:{st_cc.st_size}\n".encode("utf-8"))
    except OSError:
        pass
    try:
        st_mf = os.stat(str(mf_hp), follow_symlinks=False)
        h.update(f"mf:{st_mf.st_mtime_ns}:{st_mf.st_size}\n".encode("utf-8"))
    except OSError:
        h.update(b"mf:missing\n")
    src_fp = compute_dir_py_fingerprint(
        source_dir,
        exclude_dirs=_CONTRACTS_FP_EXCLUDE_DIRS,
        root_exclude_dirs=_CONTRACTS_FP_ROOT_EXCLUDE_DIRS,
    )
    h.update(f"src:{src_fp}\n".encode("utf-8"))
    relevant_entries: Sequence[ModuleSdkCatalogEntry] = sdk_catalog
    if target_module_id is not None and sdk_catalog:
        by_id = {e.module_id: e for e in sdk_catalog}
        needed: set[ModuleId] = set()
        stack: list[ModuleId] = [target_module_id]
        while stack:
            cur_id = stack.pop()
            if cur_id in needed:
                continue
            needed.add(cur_id)
            cur_ent = by_id.get(cur_id)
            if cur_ent is not None:
                for dep_id in cur_ent.direct_dependencies:
                    if dep_id not in needed:
                        stack.append(dep_id)
        relevant_entries = [e for e in sdk_catalog if e.module_id in needed]
    for entry in relevant_entries:
        h.update(
            f"dep:{entry.module_id.value}:{entry.module_dir.comparison_key}:{entry.direct_dependencies}:{_sdk_dir_fingerprint_token(entry.module_dir)}\n".encode("utf-8")
        )
    return h.hexdigest()


def compile_module_source_contracts_impl(
    yscb_root: HostPath,
    env_pool: _env.ImmutableVenvPool,
    discover_manifests_fn: Callable[[], dict[ModuleId, ModuleManifest]],
    module_id: ModuleId,
    source_dir: HostPath,
    *,
    host_dir: Optional[HostPath] = None,
    contracts_cache: Optional[dict[tuple[str, str], tuple[str, CompileContractsOutput]]] = None,
    cache_lock: Optional[threading.RLock] = None,
    runtime_cache: Optional[ContractsCompileRuntimeCache] = None,
) -> CompileContractsOutput:
    """入模組ID與源碼路徑->驗證manifest.json並隔離編譯三份靜態契約->回CompileContractsOutput"""
    if is_symlink_or_reparse(str(source_dir)) or not os.path.isdir(str(source_dir)):
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Module source directory not found: '{source_dir}'.",
        )
    mf_hp = try_resolve_contained_subpath(source_dir, "manifest.json")
    if mf_hp is None or is_symlink_or_reparse(str(mf_hp)) or not os.path.isfile(str(mf_hp)):
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Missing manifest.json in module source directory '{source_dir}'.",
        )
    try:
        raw_mf = read_json_dict(mf_hp)
    except (OSError, ValueError, YscbError) as exc:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Failed to read manifest.json for '{module_id.value}': {safe_exception_summary(exc)}",
        ) from exc
    mf = parse_manifest_dict(raw_mf, expected_id=module_id)
    tier = 1 if mf.pip_dependencies else 0
    cache_key = (module_id.value, source_dir.comparison_key)
    if module_id == CORE_MODULE_ID:
        core_bs_dir = try_resolve_contained_subpath(source_dir, "core", "surface", "bootstrap")
        has_disk_bootstrap = (
            core_bs_dir is not None
            and os.path.isdir(str(core_bs_dir))
            and not is_symlink_or_reparse(str(core_bs_dir))
        )
        if has_disk_bootstrap:
            core_fp = _compute_contracts_cache_fingerprint(source_dir, mf_hp, ())
            cached_core = _lookup_contracts_cache(
                yscb_root,
                cache_key,
                core_fp,
                contracts_cache,
                cache_lock,
                runtime_cache=runtime_cache,
            )
            if cached_core is not None:
                return cached_core
            core_probed, _core_err_kind, core_err_detail = _run_core_source_compile_subprocess(
                yscb_root,
                source_dir,
                mf.description,
            )
            if core_probed is None:
                raise YscbError(
                    ErrorCode.BUSINESS_FAILURE,
                    f"Failed to compile contracts for module 'core' from disk source: {core_err_detail}",
                )
            core_out = CompileContractsOutput(
                module_id=mf.id.value,
                version=str(mf.version),
                tier=tier,
                tasks_index=core_probed.tasks_index.to_json_dict(),
                config_schema=core_probed.config_schema,
                contributes_schema=core_probed.contributes_schema,
                compiled_with="core_subprocess",
            )
            _store_contracts_cache(
                yscb_root,
                cache_key,
                core_fp,
                core_out,
                contracts_cache,
                cache_lock,
                runtime_cache=runtime_cache,
            )
            return core_out
        raw_idx = compile_tasks_index(CoreSystemModule)
        if not raw_idx.description and mf.description:
            raw_idx = replace(raw_idx, description=mf.description)
        ext_sc = compile_extension_points(CORE_MODULE_ID, core_builtin_extension_points()).to_json()
        return CompileContractsOutput(
            module_id=mf.id.value,
            version=str(mf.version),
            tier=tier,
            tasks_index=raw_idx.to_json_dict(),
            config_schema=None,
            contributes_schema=ext_sc,
            compiled_with="core_builtin",
        )
    entry_hp = try_resolve_contained_subpath(source_dir, mf.entry)
    if entry_hp is None or is_symlink_or_reparse(str(entry_hp)) or not os.path.isfile(str(entry_hp)):
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Module '{module_id.value}' entry file '{mf.entry}' not found under '{source_dir}'.",
        )
    sdk_catalog, all_manifests = _build_compile_sdk_catalog(
        yscb_root,
        discover_manifests_fn,
        mf,
        source_dir,
        host_dir=host_dir,
        runtime_cache=runtime_cache,
        cache_lock=cache_lock,
    )
    mod_fp = _compute_contracts_cache_fingerprint(
        source_dir,
        mf_hp,
        sdk_catalog,
        target_module_id=mf.id,
    )
    cached_mod = _lookup_contracts_cache(
        yscb_root,
        cache_key,
        mod_fp,
        contracts_cache,
        cache_lock,
        runtime_cache=runtime_cache,
    )
    if cached_mod is not None:
        return cached_mod
    direct_deps = resolve_manifest_direct_dependencies(mf, all_manifests)
    src_parent = HostPath(str(source_dir.path.parent))
    base_desc = ModuleDescriptor(
        module_id=module_id,
        module_dir=source_dir,
        entry_file=mf.entry,
        venv_group=mf.venv_group,
        eager_warmup=mf.eager_warmup,
        direct_dependencies=direct_deps,
    )
    probed, err_kind, err_detail = _run_contract_compile_subprocess(
        yscb_root,
        HostPath(sys.executable),
        base_desc,
        mf.description,
        sdk_catalog,
        modules_root=src_parent,
    )
    compiled_with = "core_subprocess"
    if probed is None and err_kind == "import_error" and tier == 1:
        installed_manifests = dict(discover_manifests_fn())
        candidate_manifest_sets: list[tuple[ModuleManifest, ...]] = []
        if module_id in installed_manifests:
            merged_installed = dict(installed_manifests)
            merged_installed[module_id] = mf
            candidate_manifest_sets.append(tuple(merged_installed.values()))
            candidate_manifest_sets.append(tuple(installed_manifests.values()))
        candidate_manifest_sets.append((mf,))
        venv_py: Optional[HostPath] = None
        for cand_mfs in candidate_manifest_sets:
            try:
                group_specs = _env.ImmutableVenvPool.resolve_group_specs(cand_mfs)
            except (ValueError, YscbError):
                continue
            env_spec = group_specs.get(module_id)
            if env_spec is not None:
                found_py = env_pool.get_python_executable(env_spec)
                if found_py is not None:
                    venv_py = found_py
                    break
        if venv_py is None:
            raise YscbError(
                ErrorCode.ENV_BUILD_FAILED,
                f"Tier 1 module '{module_id.value}' failed to import during contract compilation and no matching .venv is installed: {err_detail}",
                remediation="Defer third-party pip imports inside on_init()/@task methods, or install the module's .venv before running dev build.",
            )
        venv_desc = replace(base_desc, venv_python=venv_py)
        probed, err_kind, err_detail = _run_contract_compile_subprocess(
            yscb_root,
            venv_py,
            venv_desc,
            mf.description,
            sdk_catalog,
            modules_root=src_parent,
        )
        compiled_with = "venv_subprocess"
        if probed is None and err_kind == "import_error":
            raise YscbError(
                ErrorCode.ENV_BUILD_FAILED,
                f"Tier 1 module '{module_id.value}' failed to import even inside its .venv: {err_detail}",
                remediation="Verify pip_dependencies in manifest.json and run 'yscb env repair' before rebuilding.",
            )
    if probed is None:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Failed to compile contracts for module '{module_id.value}': {err_detail}",
        )
    out_contracts = CompileContractsOutput(
        module_id=mf.id.value,
        version=str(mf.version),
        tier=tier,
        tasks_index=probed.tasks_index.to_json_dict(),
        config_schema=probed.config_schema,
        contributes_schema=probed.contributes_schema,
        compiled_with=compiled_with,
    )
    _store_contracts_cache(
        yscb_root,
        cache_key,
        mod_fp,
        out_contracts,
        contracts_cache,
        cache_lock,
        runtime_cache=runtime_cache,
    )
    return out_contracts


def _load_schema_probe_versions(probes_hp: Optional[HostPath]) -> dict[str, str]:
    """入探測檔路徑->載入版本對照表->回dict"""
    probed_versions: dict[str, str] = {}
    if probes_hp is None or not os.path.isfile(str(probes_hp)) or is_symlink_or_reparse(str(probes_hp)):
        return probed_versions
    try:
        raw_probes_b = read_nofollow_regular_bytes(str(probes_hp), max_bytes=MAX_JSON_FILE_BYTES)
        if raw_probes_b is not None:
            probes_doc = strict_parse_json_object(raw_probes_b.decode("utf-8"))
            raw_sv = probes_doc.get("schema_version")
            raw_mods = probes_doc.get("modules")
            if type(raw_sv) is int and raw_sv == 1 and isinstance(raw_mods, Mapping):
                for k_mod, v_ver in raw_mods.items():
                    if type(k_mod) is str and type(v_ver) is str and k_mod and v_ver:
                        probed_versions[k_mod] = v_ver
    except (OSError, UnicodeDecodeError, ValueError, YscbError):
        return {}
    return probed_versions


def ensure_installed_tasks_indices_impl(
    yscb_root: HostPath,
    config_store: ConfigStore,
    env_pool: Optional[_env.ImmutableVenvPool],
    discover_manifests_fn: Callable[[], dict[ModuleId, ModuleManifest]],
    *,
    reload_lock: threading.RLock,
    is_closed_fn: Callable[[], bool],
    module_ids: Optional[Iterable[ModuleId]] = None,
    parsed_indices_out: Optional[dict[ModuleId, ModuleTasksIndex]] = None,
    initial_manifests: Optional[Mapping[ModuleId, ModuleManifest]] = None,
) -> bool:
    """入參數->補齊已安裝模組索引與Schema並回傳是否合成新Schema->回bool"""
    with reload_lock:
        if is_closed_fn():
            return False
        if module_ids is not None:
            config_store.reload()
    manifests = dict(initial_manifests) if (initial_manifests is not None and module_ids is None) else discover_manifests_fn()
    group_specs = _env.env_resolve_manifest_specs(tuple(manifests.values()))
    sdk_catalog = build_manifest_sdk_catalog(yscb_root, manifests)
    ProtectedModuleLoader.register_sdk_catalog(yscb_root.comparison_key, sdk_catalog)
    targets = (
        tuple(dict.fromkeys(module_ids))
        if module_ids is not None
        else tuple(sorted(manifests.keys(), key=lambda m: m.value))
    )
    probes_hp = try_resolve_contained_subpath(
        yscb_root, DEFAULT_CACHE_DIRNAME, "core", "schema_probes.json"
    )
    probed_versions = _load_schema_probe_versions(probes_hp)
    probes_dirty = False
    synthesized_any_schema = False
    for mod_id in targets:
        with reload_lock:
            if is_closed_fn():
                return False
        if mod_id == CORE_MODULE_ID:
            continue
        mf = manifests.get(mod_id)
        if mf is None:
            continue
        mod_dir = try_resolve_contained_subpath(yscb_root, MODULES_DIRNAME, mod_id.value)
        if mod_dir is None or not os.path.isdir(str(mod_dir)) or is_symlink_or_reparse(str(mod_dir)):
            continue
        idx_hp = try_resolve_contained_subpath(mod_dir, "tasks.index.json")
        loaded_idx = load_valid_disk_tasks_index(idx_hp, mod_id)
        idx_ok = loaded_idx is not None
        if loaded_idx is not None and parsed_indices_out is not None:
            parsed_indices_out[mod_id] = loaded_idx
        cfg_sc_hp = try_resolve_contained_subpath(mod_dir, "config.schema.json")
        has_cfg_sc = cfg_sc_hp is not None and os.path.isfile(str(cfg_sc_hp)) and not is_symlink_or_reparse(str(cfg_sc_hp))
        ext_sc_hp = try_resolve_contained_subpath(mod_dir, "contributes", "_schema.json")
        has_ext_sc = ext_sc_hp is not None and os.path.isfile(str(ext_sc_hp)) and not is_symlink_or_reparse(str(ext_sc_hp))
        marker_ver_ok = probed_versions.get(mod_id.value) == str(mf.version)
        if idx_ok and ((has_cfg_sc and has_ext_sc) or marker_ver_ok):
            continue

        probed: Optional[ProbedModuleArtifacts] = None
        direct_deps = resolve_manifest_direct_dependencies(mf, manifests)
        if not mf.is_tier1:
            probe_desc = ModuleDescriptor(
                module_id=mod_id,
                module_dir=mod_dir,
                entry_file=mf.entry,
                eager_warmup=mf.eager_warmup,
                direct_dependencies=direct_deps,
            )
            loader = ProtectedModuleLoader(yscb_root)
            try:
                with guard_standard_streams():
                    art = loader.load_module_artifact(probe_desc)
            except (Exception, SystemExit):
                art = None
            if art is not None:
                try:
                    with guard_standard_streams():
                        raw_idx = compile_tasks_index(art.instance)
                        m_cfg, m_eps = lookup_compiled_module_contracts(art.instance)
                        cfg_sc_doc = (
                            SchemaExporter.export(m_cfg, title=f"{mod_id.value}Config")
                            if (m_cfg is not None and not has_cfg_sc)
                            else None
                        )
                        ext_sc_doc = (
                            compile_extension_points(mod_id, m_eps).to_json()
                            if (m_eps and not has_ext_sc)
                            else None
                        )
                    if not raw_idx.description and mf.description:
                        raw_idx = replace(raw_idx, description=mf.description)
                    probed = ProbedModuleArtifacts(
                        tasks_index=raw_idx,
                        config_schema=cfg_sc_doc,
                        contributes_schema=ext_sc_doc,
                    )
                except (Exception, SystemExit):
                    probed = None
                finally:
                    ProtectedModuleLoader.cleanup_package(art.package_key)
        else:
            env_spec = group_specs.get(mod_id)
            if env_spec is not None:
                venv_py = (
                    env_pool.get_python_executable(env_spec)
                    if env_pool is not None
                    else _env.env_probe_ready_python(yscb_root, env_spec)
                )
            else:
                venv_py = None
            if venv_py is not None:
                probe_desc = ModuleDescriptor(
                    module_id=mod_id,
                    module_dir=mod_dir,
                    entry_file=mf.entry,
                    venv_group=mf.venv_group,
                    venv_python=venv_py,
                    eager_warmup=mf.eager_warmup,
                    direct_dependencies=direct_deps,
                )
                probed = _compile_tier1_tasks_index(yscb_root, venv_py, probe_desc, mf.description, sdk_catalog)

        if probed is not None:
            if not idx_ok:
                try:
                    dest_idx = resolve_contained_subpath(mod_dir, "tasks.index.json")
                    atomic_write_json(dest_idx, probed.tasks_index.to_json_dict())
                except (OSError, ValueError, YscbError):
                    pass
            if not has_cfg_sc and probed.config_schema is not None:
                try:
                    dest_cfg_sc = resolve_contained_subpath(mod_dir, "config.schema.json")
                    atomic_write_json(dest_cfg_sc, probed.config_schema)
                    raw_defs = probed.config_schema.get("$defs")
                    defs_obj: JsonObject = raw_defs if isinstance(raw_defs, Mapping) else {}
                    schema_defaults = extract_json_schema_defaults(probed.config_schema, defs_obj)
                    staging_cfg_dir = resolve_contained_subpath(mod_dir, "configurable")
                    _ = config_store.deploy_configurable(
                        mod_id,
                        staging_cfg_dir,
                        default_config_template=schema_defaults,
                    )
                    synthesized_any_schema = True
                except (OSError, ValueError, YscbError):
                    pass
            if not has_ext_sc and probed.contributes_schema is not None:
                try:
                    ctb_dir = resolve_contained_subpath(mod_dir, "contributes")
                    os.makedirs(str(ctb_dir), exist_ok=True)
                    dest_ext_sc = resolve_contained_subpath(ctb_dir, "_schema.json")
                    atomic_write_json(dest_ext_sc, probed.contributes_schema)
                    synthesized_any_schema = True
                except (OSError, ValueError, YscbError):
                    pass
            if probed_versions.get(mod_id.value) != str(mf.version):
                probed_versions[mod_id.value] = str(mf.version)
                probes_dirty = True

    if probes_dirty and probes_hp is not None and not is_symlink_or_reparse(str(probes_hp)):
        try:
            cache_core_hp = try_resolve_contained_subpath(yscb_root, DEFAULT_CACHE_DIRNAME, "core")
            if cache_core_hp is not None and not is_symlink_or_reparse(str(cache_core_hp)):
                os.makedirs(str(cache_core_hp), exist_ok=True)
                atomic_write_json(
                    probes_hp,
                    {"schema_version": 1, "modules": dict(sorted(probed_versions.items()))},
                )
        except (OSError, ValueError, YscbError):
            pass

    return synthesized_any_schema
