"""職責:Tier1 Worker群組指紋計算、子進程淨化環境組裝與0o600無符號連結啟動檔交握衍生。
信任:剝除Python劫持變數與敏感env,無跟隨讀檔雜湊並於雙端finally即刪啟動檔。
並發:純無狀態衍生流程,每進程獨佔.wboot_<boot_id>.json與隨機迴路監聽埠。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import time
from typing import Callable, Final, Mapping, Optional, Sequence
import uuid

from core.execution.rpc import InboundCallHandler, MultiplexedChannel, accept_worker_handshake, bind_loopback_ephemeral
from core.execution.runtime.cli_contracts import (
    DEFAULT_CACHE_DIRNAME,
    WORKER_AUTH_ENV_KEY,
    sanitize_caller_env,
)
from core.execution.runtime.context_vars import resolve_active_profiler
from core.execution.runtime.contracts import EnvLeaseAcquireFn, ModuleDescriptor
from core.execution.runtime.services import (
    HOST_DIALECT_ENV_KEY,
    BoundLocaleDialect,
    lookup_cold_workspace_dialect_state,
)
from core.execution.runtime.wire import ModuleSdkCatalogEntry, WorkerBootstrapConfig
from core.execution.runtime.worker_handle import ActiveWorkerHandle
from core.filesystem.fs import (
    has_symlink_raw_path,
    hash_nofollow_regular_sha256,
    is_contained_nonsymlink_path,
    is_symlink_or_reparse,
    resolve_contained_subpath,
    walk_nonsymlink_dir_tree,
)
from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary
from core.foundation.observability import DeadlineGuard
from core.foundation.env_policy import (
    PYTHON_LAUNCHER_HIJACK_ENV_KEYS,
    detect_host_dialect_from_env,
    normalize_upper_env,
    resolve_explicit_caller_mode_token,
)
from core.foundation.json_strict import JsonObject
from core.foundation.primitives import (
    HostPath,
    ModuleId,
    invoke_observer_safely,
    require_non_none,
)
from core.foundation.proc import (
    ManagedProcessTree,
    build_isolated_python_env,
    read_flight_log_env,
)


def _fingerprint_tier1_descriptor_files(desc: ModuleDescriptor) -> str:
    """入d->雜湊venv與源碼->回str"""
    h = hashlib.sha256()
    if desc.venv_python is not None:
        try:
            vp_st = os.lstat(desc.venv_python.path)
            h.update(f"vp:{vp_st.st_mtime_ns}:{vp_st.st_size}\n".encode("utf-8"))
        except OSError:
            pass
    root_s = str(desc.module_dir)
    if has_symlink_raw_path(root_s) or is_symlink_or_reparse(root_s):
        return h.hexdigest()
    file_hashes: list[tuple[str, str]] = []
    for _cur_dir, entries in walk_nonsymlink_dir_tree(root_s, ignored_dir_prefixes=(".", "__pycache__")):
        for ent in entries:
            if ent.name.startswith(".") or ent.name in ("__pycache__", ".git", ".venv") or ent.is_symlink() or is_symlink_or_reparse(ent.path):
                continue
            if not (ent.name == "manifest.json" or ent.name.endswith((".py", ".json", ".so", ".pyd", ".dll", ".dylib"))):
                continue
            try:
                if not ent.is_file(follow_symlinks=False):
                    continue
                digest = hash_nofollow_regular_sha256(ent.path)
                if not digest:
                    continue
                rel_name = os.path.relpath(ent.path, root_s).replace("\\", "/")
                file_hashes.append((rel_name, digest))
            except (OSError, ValueError, YscbError):
                continue
    for rel_name, digest in sorted(file_hashes):
        h.update(f"f:{rel_name}:{digest}\n".encode("utf-8"))
    return h.hexdigest()


def _fingerprint_module_sdk_files(mod_dir: HostPath) -> str:
    """入模組目錄->雜湊sdk.py與sdk/下無連結py檔->回str"""
    h = hashlib.sha256()
    root_s = str(mod_dir)
    if has_symlink_raw_path(root_s) or is_symlink_or_reparse(root_s):
        return h.hexdigest()
    file_hashes: list[tuple[str, str]] = []
    sdk_file = mod_dir.path / "sdk.py"
    if sdk_file.is_file() and is_contained_nonsymlink_path(mod_dir.path, sdk_file):
        try:
            digest = hash_nofollow_regular_sha256(str(sdk_file))
            if digest:
                file_hashes.append(("sdk.py", digest))
        except (OSError, ValueError, YscbError):
            pass
    sdk_dir = mod_dir.path / "sdk"
    if sdk_dir.is_dir() and is_contained_nonsymlink_path(mod_dir.path, sdk_dir, is_dir=True):
        for _cur_dir, entries in walk_nonsymlink_dir_tree(str(sdk_dir), ignored_dir_prefixes=(".", "__pycache__")):
            for ent in entries:
                if ent.name.startswith(".") or ent.name == "__pycache__" or ent.is_symlink() or is_symlink_or_reparse(ent.path):
                    continue
                if not ent.name.endswith(".py"):
                    continue
                try:
                    if not ent.is_file(follow_symlinks=False):
                        continue
                    digest = hash_nofollow_regular_sha256(ent.path)
                    if not digest:
                        continue
                    rel_name = os.path.relpath(ent.path, root_s).replace("\\", "/")
                    file_hashes.append((rel_name, digest))
                except (OSError, ValueError, YscbError):
                    continue
    for rel_name, digest in sorted(file_hashes):
        h.update(f"sdk:{rel_name}:{digest}\n".encode("utf-8"))
    return h.hexdigest()


def _collect_upstream_sdk_entries(
    descs: Sequence[ModuleDescriptor],
    sdk_catalog: Sequence[ModuleSdkCatalogEntry],
) -> list[ModuleSdkCatalogEntry]:
    """入ds與SDK目錄->BFS展開所有上游直接與遞移依賴條目->回排序list"""
    if not sdk_catalog:
        return []
    cat_by_id = {entry.module_id: entry for entry in sdk_catalog}
    visited: set[ModuleId] = set()
    queue: deque[ModuleId] = deque()
    for d in descs:
        for dep in d.direct_dependencies:
            if dep not in visited:
                visited.add(dep)
                queue.append(dep)
    out: list[ModuleSdkCatalogEntry] = []
    while queue:
        cur_id = queue.popleft()
        entry = cat_by_id.get(cur_id)
        if entry is None:
            continue
        out.append(entry)
        for sub_dep in entry.direct_dependencies:
            if sub_dep not in visited:
                visited.add(sub_dep)
                queue.append(sub_dep)
    return out


def _compute_group_fingerprint_impl(
    descs: Sequence[ModuleDescriptor],
    sdk_catalog: Sequence[ModuleSdkCatalogEntry],
    *,
    include_file_hashes: bool,
) -> str:
    """入ds、SDK目錄與檔案雜湊旗標->排序彙算群組與上游SDK指紋->回str"""
    items = sorted(
        [
            str(d.module_id),
            d.module_dir.comparison_key,
            d.entry_file,
            d.venv_group or "",
            d.venv_python.comparison_key if d.venv_python is not None else "",
            d.eager_warmup,
            [DataclassCodec.encode_object(t) for t in d.declared_tasks],
            [str(dep) for dep in d.direct_dependencies],
            *(
                (_fingerprint_tier1_descriptor_files(d),)
                if include_file_hashes
                else ()
            ),
        ]
        for d in descs
    )
    upstream_entries = _collect_upstream_sdk_entries(descs, sdk_catalog)
    if upstream_entries:
        upstream_items = sorted(
            [
                str(entry.module_id),
                entry.module_dir.comparison_key,
                [str(sub_dep) for sub_dep in entry.direct_dependencies],
                *(
                    (_fingerprint_module_sdk_files(entry.module_dir),)
                    if include_file_hashes
                    else ()
                ),
            ]
            for entry in upstream_entries
        )
        return DataclassCodec.canonical_hash([items, upstream_items])
    return DataclassCodec.canonical_hash(items)


def compute_group_meta_fingerprint(
    descs: Sequence[ModuleDescriptor],
    sdk_catalog: Sequence[ModuleSdkCatalogEntry] = (),
) -> str:
    """入ds與SDK目錄->純記憶體彙算群組與上游SDK元資料指紋(零磁碟I/O)->回str"""
    return _compute_group_fingerprint_impl(descs, sdk_catalog, include_file_hashes=False)


def compute_group_desc_fingerprint(
    descs: Sequence[ModuleDescriptor],
    sdk_catalog: Sequence[ModuleSdkCatalogEntry] = (),
) -> str:
    """入ds與SDK目錄->排序彙算群組與上游SDK指紋->回str"""
    return _compute_group_fingerprint_impl(descs, sdk_catalog, include_file_hashes=True)


def _accept_authenticated_worker_channel(
    listen_sock: socket.socket, proc_tree: ManagedProcessTree, handle: ActiveWorkerHandle,
    group_key: str, auth_token: str, boot_id: str, workspace_root: HostPath, guard: DeadlineGuard,
) -> MultiplexedChannel:
    """入s,p->accept驗交握->回Ch/拋Err"""
    listen_sock.settimeout(0.05)
    boot_deadline = time.monotonic() + 8.0
    while time.monotonic() < boot_deadline:
        if guard.cancel_token is not None:
            guard.cancel_token.raise_if_cancelled()
        if guard.deadline is not None and time.monotonic() >= guard.deadline:
            raise YscbError(ErrorCode.TASK_TIMEOUT, f"Timed out waiting for Tier 1 worker {group_key!r} startup.")
        rc = proc_tree.poll()
        if rc is not None:
            raise YscbError(ErrorCode.WORKER_CRASHED, f"Tier 1 worker {group_key!r} exited during startup with code {rc}.")
        try:
            conn, _addr = listen_sock.accept()
        except socket.timeout:
            continue
        rem_cap = min(boot_deadline - time.monotonic(), (guard.deadline - time.monotonic()) if guard.deadline is not None else 0.5)
        conn.settimeout(max(0.05, min(0.5, rem_cap)))
        ch = accept_worker_handshake(
            conn, expected_auth_token=auth_token, boot_id=boot_id, handler=handle, expected_workspace_root=workspace_root,
        )
        if ch is not None:
            return ch
    raise YscbError(ErrorCode.WORKER_CRASHED, f"Tier 1 worker {group_key!r} timed out connecting.")


@dataclass(frozen=True, slots=True)
class WorkerSpawnOpts:
    """衍生選項;Post-init:frozen"""

    group_key: str
    is_hot: bool = True
    inherit_tty: bool = False
    on_module_init: Optional[Callable[[ActiveWorkerHandle, ModuleId], None]] = None
    host_dir: Optional[HostPath] = None
    bound_dialect: Optional[BoundLocaleDialect] = None
    env_lease_acquire: Optional[EnvLeaseAcquireFn] = None
    daemon_boot_id: str = ""
    flight_log_config: Optional[JsonObject] = None
    cache_dir: Optional[HostPath] = None
    sdk_catalog: tuple[ModuleSdkCatalogEntry, ...] = ()
    host_env: Optional[Mapping[str, str]] = None
    precomputed_fingerprint: Optional[str] = None
    precomputed_meta_key: Optional[str] = None


_STRIPPED_WORKER_PYTHON_ENV_UPPER: frozenset[str] = frozenset(
    k.upper() for k in (*PYTHON_LAUNCHER_HIJACK_ENV_KEYS, "PYTHONHOME", "VIRTUAL_ENV", "PYTHONUSERBASE")
)


def _infer_env_host_dialect(env_map: dict[str, str]) -> Optional[str]:
    """入env->推宿主方言（委派 foundation 共用環境偵測表）->回str|None"""
    if resolve_explicit_caller_mode_token(env_map) == "non_tty":
        return None
    return detect_host_dialect_from_env(normalize_upper_env(env_map))


def _strip_env_key_ci(env_map: dict[str, str], target_key: str) -> None:
    """入env,k->大小寫刪鍵->回None"""
    target_up = target_key.upper()
    for existing_k in [k for k in env_map if k.upper() == target_up]:
        env_map.pop(existing_k, None)


_DEFAULT_WORKER_THREAD_CAPS: Final[tuple[tuple[str, str], ...]] = (
    ("OMP_NUM_THREADS", "1"),
    ("OPENBLAS_NUM_THREADS", "1"),
    ("MKL_NUM_THREADS", "1"),
    ("NUMEXPR_NUM_THREADS", "1"),
    ("ORT_INTRA_OP_NUM_THREADS", "2"),
    ("ORT_INTER_OP_NUM_THREADS", "1"),
    ("RAYON_NUM_THREADS", "2"),
    ("TOKENIZERS_PARALLELISM", "false"),
)


def _apply_default_worker_thread_caps(env_map: dict[str, str]) -> None:
    """Apply conservative thread-pool defaults unless explicitly set by host/caller."""
    existing_up = {k.upper() for k in env_map}
    for cap_k, cap_v in _DEFAULT_WORKER_THREAD_CAPS:
        if cap_k not in existing_up:
            env_map[cap_k] = cap_v


def _build_worker_subproc_env(auth_token: str, workspace_root: HostPath, opts: WorkerSpawnOpts) -> dict[str, str]:
    """入tok,o->建淨化env->回dict"""
    raw_host_env = dict(opts.host_env) if opts.host_env is not None else {}
    env = build_isolated_python_env(include_toolchain_env=True)
    for pub_k, pub_v in sanitize_caller_env(raw_host_env).items():
        _strip_env_key_ci(env, pub_k)
        env[pub_k] = pub_v
    for fl_k, fl_v in read_flight_log_env().items():
        _strip_env_key_ci(env, fl_k)
        env[fl_k] = fl_v
    for reserved_k in (*_STRIPPED_WORKER_PYTHON_ENV_UPPER, "PYTHONPATH", WORKER_AUTH_ENV_KEY, HOST_DIALECT_ENV_KEY):
        _strip_env_key_ci(env, reserved_k)
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONPATH"] = str(HostPath(__file__).path.parents[3])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if sys.flags.optimize > 0:
        env["PYTHONOPTIMIZE"] = str(sys.flags.optimize)
    _apply_default_worker_thread_caps(env)
    env[WORKER_AUTH_ENV_KEY] = auth_token
    if opts.is_hot:
        return env
    bd = opts.bound_dialect
    if bd is not None:
        if not bd.is_daemon_host and bd.dialect is not None:
            env[HOST_DIALECT_ENV_KEY] = bd.dialect
        if bd.is_daemon_host or not bd.inherit_host_env_locale or bd.raw_env_locale_override is not None:
            _strip_env_key_ci(env, "YSCB_LOCALE")
            if bd.raw_env_locale_override:
                env["YSCB_LOCALE"] = bd.raw_env_locale_override
        return env
    cold_state = lookup_cold_workspace_dialect_state(workspace_root)
    if cold_state.has_active_kernel:
        if cold_state.dialect is not None:
            env[HOST_DIALECT_ENV_KEY] = cold_state.dialect
        return env
    inferred_dialect = _infer_env_host_dialect(raw_host_env)
    if inferred_dialect is not None:
        env[HOST_DIALECT_ENV_KEY] = inferred_dialect
    return env


def spawn_connected_worker(
    *,
    workspace_root: HostPath,
    descriptors: Sequence[ModuleDescriptor],
    master_callback_handler: InboundCallHandler,
    opts: WorkerSpawnOpts,
    guard: DeadlineGuard,
) -> ActiveWorkerHandle:
    """入ds->建0o600檔交握->回H/拋Err"""
    group_key = opts.group_key
    py_paths = {require_non_none(d.venv_python) for d in descriptors}
    if len(py_paths) != 1:
        raise YscbError(ErrorCode.MODULE_DEGRADED, f"Conflicting venv_python interpreters in Tier 1 group '{group_key}'.")
    venv_python = next(iter(py_paths))
    env_lease_release: Optional[Callable[[], None]] = None
    listen_sock: Optional[socket.socket] = None
    proc_tree: Optional[ManagedProcessTree] = None
    channel: Optional[MultiplexedChannel] = None
    handle: Optional[ActiveWorkerHandle] = None
    boot_cfg_file: Optional[Path] = None
    try:
        with resolve_active_profiler().scope_relative("WorkerSpawn", group_key):
            if opts.env_lease_acquire is not None:
                env_lease_release = opts.env_lease_acquire(venv_python)
            listen_sock = bind_loopback_ephemeral(backlog=16)
            port = int(listen_sock.getsockname()[1])
            boot_id, auth_token = uuid.uuid4().hex, uuid.uuid4().hex
            mods = tuple(
                ModuleDescriptor(
                    module_id=d.module_id,
                    module_dir=d.module_dir,
                    entry_file=d.entry_file,
                    eager_warmup=d.eager_warmup,
                    declared_tasks=d.declared_tasks,
                    direct_dependencies=d.direct_dependencies,
                )
                for d in descriptors
            )
            cfg_arg = json.dumps(
                DataclassCodec.encode_object(
                    WorkerBootstrapConfig(
                        "127.0.0.1",
                        port,
                        boot_id,
                        workspace_root,
                        mods,
                        opts.is_hot,
                        opts.host_dir,
                        opts.daemon_boot_id,
                        opts.flight_log_config,
                        opts.cache_dir,
                        opts.sdk_catalog,
                    )
                ),
                separators=(",", ":"),
                ensure_ascii=False,
            )
            boot_dir_hp = (
                opts.cache_dir
                if opts.cache_dir is not None
                else resolve_contained_subpath(workspace_root, DEFAULT_CACHE_DIRNAME)
            )
            if has_symlink_raw_path(str(boot_dir_hp)) or is_symlink_or_reparse(str(boot_dir_hp)):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Worker bootstrap cache path contains symlink: {boot_dir_hp}")
            boot_dir_hp.path.mkdir(parents=True, exist_ok=True)
            if has_symlink_raw_path(str(boot_dir_hp)) or is_symlink_or_reparse(str(boot_dir_hp)):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Worker bootstrap cache path contains symlink: {boot_dir_hp}")
            if opts.cache_dir is None and not is_contained_nonsymlink_path(workspace_root.path, boot_dir_hp.path, is_dir=True):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Worker bootstrap cache directory escaped workspace: {boot_dir_hp}")
            cand_boot_file = boot_dir_hp.path / f".wboot_{boot_id}.json"
            open_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | (os.O_BINARY if os.name == "nt" else os.O_NOFOLLOW)
            boot_fd: Optional[int] = os.open(str(cand_boot_file), open_flags, 0o600)
            boot_cfg_file = cand_boot_file
            try:
                bf = os.fdopen(boot_fd, "wb")
                boot_fd = None
                with bf:
                    bf.write(cfg_arg.encode("utf-8"))
            except BaseException:
                if boot_fd is not None:
                    try:
                        os.close(boot_fd)
                    except OSError:
                        pass
                raise
            boot_entry_code = "from core.execution.runtime.worker_entry import worker_main; raise SystemExit(worker_main())"
            argv = [str(venv_python), "-c", boot_entry_code, f"--boot-file={boot_cfg_file}"]
            try:
                proc_tree = ManagedProcessTree(
                    argv,
                    cwd=workspace_root,
                    env=_build_worker_subproc_env(auth_token, workspace_root, opts),
                    inherit_tty=opts.inherit_tty,
                    pipe_stdin=False,
                )
            except OSError as exc:
                venv_str = str(venv_python)
                if ".yscb_unready_tier1_" in venv_str:
                    first_mod = descriptors[0].module_id.value if descriptors else group_key
                    raise YscbError(
                        ErrorCode.WORKER_CRASHED,
                        f"Tier 1 virtual environment for '{group_key}' is not ready ({venv_python}). "
                        f"Run 'yscb env repair {first_mod}' to build or repair it.",
                        remediation=f"Run 'yscb env repair {first_mod}' to build or repair the Tier 1 virtual environment.",
                    ) from exc
                raise YscbError(
                    ErrorCode.WORKER_CRASHED,
                    f"Failed to spawn Tier 1 worker '{group_key}' ({venv_python}): {safe_exception_summary(exc)}",
                ) from exc
            handle = ActiveWorkerHandle(
                proc_tree,
                group_key,
                master_callback_handler,
                opts.on_module_init,
                venv_python=venv_python,
                env_lease_release=env_lease_release,
            )
            env_lease_release = None
            channel = _accept_authenticated_worker_channel(
                listen_sock, proc_tree, handle, group_key, auth_token, boot_id, workspace_root, guard
            )
            handle.bind_channel(channel)
            handle.boot_fingerprint = (
                opts.precomputed_fingerprint
                if opts.precomputed_fingerprint is not None
                else compute_group_desc_fingerprint(descriptors, opts.sdk_catalog)
            )
            handle.boot_meta_key = (
                opts.precomputed_meta_key
                if opts.precomputed_meta_key is not None
                else compute_group_meta_fingerprint(descriptors, opts.sdk_catalog)
            )
            handle.bound_modules = frozenset(d.module_id for d in descriptors)
            return handle
    except BaseException:
        if handle is not None:
            handle.kill_immediately()
        else:
            if channel is not None:
                channel.close()
            if proc_tree is not None:
                proc_tree.kill_tree_now()
            if env_lease_release is not None:
                invoke_observer_safely(env_lease_release)
        raise
    finally:
        if boot_cfg_file is not None:
            try:
                boot_cfg_file.unlink(missing_ok=True)
            except OSError:
                pass
        if listen_sock is not None:
            try:
                listen_sock.close()
            except OSError:
                pass
