"""職責：VFS掛載重建、唯讀匹配器回綁、.gitignore與OS唯讀鎖同步、Daemon同步/建置與資源收尾。
信任：持久化 readonly_managed.json 與 Daemon RPC 皆不可信，嚴防符號連結與控制面路徑外洩。
並發與I/O：檔案系統與 IPC 操作皆於內核 _reload_lock 鎖外執行，並採顯式參數避免跨類別私有存取。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import math
import os
import threading
import time
from typing import Callable, Iterator, Mapping, Optional, Sequence
import weakref

from core.execution.daemon import (
    DaemonReloadControl,
    DaemonResumeControl,
    DaemonStopControl,
    DaemonWatcherConfig,
    SingleFlightDaemonSpawner,
    WorkspaceDaemon,
    query_daemon_control,
)
from core.execution.rpc import (
    DAEMON_SUBDIR,
    FrameKind,
    call_ephemeral_daemon_rpc,
    probe_daemon_endpoint,
)
from core.execution.runtime import (
    CallPropagationContext,
    ClientRoutingPolicy,
    ConfigViewPort,
    DaemonRpcInvokeEnvelope,
    DaemonRpcInvokeReply,
    InvokeRequest,
    LOCKS_SUBDIR,
    ModuleRuntimeServices,
    RuntimeDispatcher,
    build_extra_mount_rules,
    build_workspace_module_services_factory,
    extract_contributed_spaces,
    resolve_vfs_access_policy,
)
from core.filesystem.fs import (
    FileLock,
    MAX_JSON_FILE_BYTES,
    atomic_write_json,
    has_symlink_raw_path,
    is_symlink_or_reparse,
    read_json_dict,
    read_nofollow_regular_bytes,
    resolve_contained_subpath,
    try_resolve_contained_subpath,
)
from core.filesystem.space import GitignoreMaterializer, SpaceRegistry, SpaceScanner, SpaceSpec
from core.filesystem.storage import ModuleDatabase
from core.filesystem.vfs import (
    KernelVfs,
    ReadonlyPolicy,
    UriMountTable,
    VfsEchoGuard,
    VfsHub,
    build_standard_mount_rules,
)
from core.foundation import (
    CancellationToken,
    DataclassCodec,
    ErrorCode,
    FlightLogRouter,
    HostPath,
    IS_WINDOWS,
    JsonObject,
    LocaleCatalog,
    ModuleId,
    Profiler,
    TaskId,
    YscbError,
    is_process_alive,
    safe_real_to_float,
    strict_parse_json_object,
)
from core.metadata.config import ConfigStore, SnapshotVault
from core.metadata.contributes import (
    AggregatedContributes,
    ContributesAggregator,
    is_control_plane_reserved_path,
    load_workspace_locale_catalog,
    resolve_workspace_project_root,
)
from core.packaging.env import ImmutableVenvPool
from core.packaging.installer import OfflinePackageEngine
from core.surface.bootstrap.provider_adapter import (
    filter_authorized_readonly_schemes,
    safe_aggregate_core,
)
from core.surface.sdk import MigrationRequest


@dataclass(frozen=True, slots=True)
class VfsRebuildResult:
    """VFS與掛載表重建之不可變輸出包"""
    project_root: Optional[HostPath]
    project_root_disabled: bool
    active_custom_mount_roots: tuple[HostPath, ...]
    mount_table: UriMountTable
    authorized_readonly_schemes: dict[str, frozenset[str]]
    vfs_hub: VfsHub
    kernel_vfs: KernelVfs


def build_vfs_from_core_agg(
    host_dir: HostPath,
    yscb_root: HostPath,
    config_store: ConfigStore,
    core_agg: AggregatedContributes,
    *,
    readonly_policy: ReadonlyPolicy,
    echo_guard: VfsEchoGuard,
) -> VfsRebuildResult:
    """入組態與貢獻->建置掛載表與VfsHub->回VfsRebuildResult"""
    proj_info = resolve_workspace_project_root(host_dir, config_store)
    proj_root, proj_disabled = proj_info.project_root, proj_info.disabled
    extra_mounts = build_extra_mount_rules(
        host_dir,
        yscb_root,
        proj_info,
        config_store,
        core_agg,
    )
    active_roots: list[HostPath] = []
    seen_root_keys: set[str] = set()
    raw_cand_roots: list[HostPath] = []
    if not proj_disabled and proj_root is not None:
        raw_cand_roots.append(proj_root)
    for m_rule in extra_mounts:
        if m_rule.target_path is not None:
            raw_cand_roots.append(m_rule.target_path)
    for cand_r in raw_cand_roots:
        if cand_r.path in host_dir.path.parents or cand_r.path in yscb_root.path.parents:
            continue
        r_ck = cand_r.comparison_key
        if r_ck not in seen_root_keys:
            seen_root_keys.add(r_ck)
            active_roots.append(cand_r)
    mount_table = UriMountTable(
        build_standard_mount_rules(
            host_dir,
            yscb_root,
            project_root=proj_root,
            extra_rules=extra_mounts,
        )
    )
    acc_policy = resolve_vfs_access_policy(config_store)
    auth_ro = filter_authorized_readonly_schemes(acc_policy.extra_writable_schemes)
    vfs_hub = VfsHub(
        mount_table,
        readonly_policy=readonly_policy,
        echo_guard=echo_guard,
        access_policy=acc_policy,
    )
    return VfsRebuildResult(
        project_root=proj_root,
        project_root_disabled=proj_disabled,
        active_custom_mount_roots=tuple(active_roots),
        mount_table=mount_table,
        authorized_readonly_schemes=auth_ro,
        vfs_hub=vfs_hub,
        kernel_vfs=vfs_hub.for_kernel(),
    )


def rebind_readonly_matcher_impl(
    space_registry: SpaceRegistry,
    readonly_policy: ReadonlyPolicy,
    is_reserved_path_fn: Callable[..., bool],
) -> None:
    """入空間表與唯讀策略->回綁全域與擁有者唯讀匹配器（按不可變快照物件身分快取 readonly 規格並先做前綴/規則匹配再驗保留區）->回None"""
    last_specs_ref: list[Optional[tuple[SpaceSpec, ...]]] = [None]
    cached_ro_specs: list[tuple[SpaceSpec, ...]] = [()]

    def _get_ro_specs() -> tuple[SpaceSpec, ...]:
        specs = space_registry.list_spaces()
        if specs is not last_specs_ref[0]:
            last_specs_ref[0] = specs
            cached_ro_specs[0] = tuple(
                sp for sp in specs if sp.space_id.owner != "" and sp.space_id.name == "readonly"
            )
        return cached_ro_specs[0]

    def _matches_readonly_space(hp: HostPath) -> bool:
        for spec in _get_ro_specs():
            try:
                if not space_registry.match_path(spec.space_id, hp).matched:
                    continue
            except YscbError:
                continue
            if spec.space_id.owner != "core" and is_reserved_path_fn(
                hp,
                owner=spec.space_id.owner,
            ):
                continue
            return True
        return False

    def _matches_readonly_owner(hp: HostPath, owner: str) -> bool:
        if owner != "core" and is_reserved_path_fn(hp, owner=owner):
            return False
        has_own = False
        for spec in _get_ro_specs():
            sp_owner = spec.space_id.owner
            try:
                matched = space_registry.match_path(spec.space_id, hp).matched
            except YscbError:
                continue
            if not matched:
                continue
            if sp_owner != "core" and is_reserved_path_fn(hp, owner=sp_owner):
                continue
            if sp_owner != owner:
                return False
            has_own = True
        return has_own

    readonly_policy.update_matcher(_matches_readonly_space, owner_matcher=_matches_readonly_owner)


@dataclass(frozen=True, slots=True)
class _PersistedReadonlyState:
    """持久化唯讀管理清冊解析快照"""
    managed_hps: tuple[HostPath, ...]
    core_keys: frozenset[str]
    managed_roots: tuple[HostPath, ...]


def _load_persisted_readonly_state(
    ro_state_hp: HostPath,
    host_dir: HostPath,
    yscb_root: HostPath,
) -> _PersistedReadonlyState:
    """入持久化狀態檔->安全解析舊受管唯讀路徑與根->回快照"""
    persisted_hps: list[HostPath] = []
    persisted_core_keys: set[str] = set()
    persisted_roots: list[HostPath] = []
    try:
        raw_st_bytes = read_nofollow_regular_bytes(str(ro_state_hp), max_bytes=MAX_JSON_FILE_BYTES)
    except OSError:
        raw_st_bytes = None
    if raw_st_bytes is None:
        return _PersistedReadonlyState((), frozenset(), ())
    try:
        st_doc = strict_parse_json_object(raw_st_bytes.decode("utf-8"))
        raw_mp = st_doc.get("managed_paths")
        if isinstance(raw_mp, (list, tuple)):
            for item_p in raw_mp:
                if type(item_p) is str and item_p and not has_symlink_raw_path(item_p) and not is_symlink_or_reparse(item_p):
                    try:
                        persisted_hps.append(HostPath(item_p))
                    except (OSError, RuntimeError, ValueError):
                        continue
        raw_cmp = st_doc.get("core_managed_paths")
        if isinstance(raw_cmp, (list, tuple)):
            for c_item_p in raw_cmp:
                if type(c_item_p) is str and c_item_p and not has_symlink_raw_path(c_item_p) and not is_symlink_or_reparse(c_item_p):
                    try:
                        persisted_core_keys.add(HostPath(c_item_p).comparison_key)
                    except (OSError, RuntimeError, ValueError):
                        continue
        raw_mr = st_doc.get("managed_roots")
        if isinstance(raw_mr, (list, tuple)):
            for r_item_p in raw_mr:
                if type(r_item_p) is str and r_item_p and not has_symlink_raw_path(r_item_p) and not is_symlink_or_reparse(r_item_p):
                    try:
                        cand_mr = HostPath(r_item_p)
                        if cand_mr.path not in host_dir.path.parents and cand_mr.path not in yscb_root.path.parents:
                            persisted_roots.append(cand_mr)
                    except (OSError, RuntimeError, ValueError):
                        continue
    except (UnicodeDecodeError, ValueError):
        return _PersistedReadonlyState((), frozenset(), ())
    return _PersistedReadonlyState(
        managed_hps=tuple(persisted_hps),
        core_keys=frozenset(persisted_core_keys),
        managed_roots=tuple(persisted_roots),
    )


@dataclass(frozen=True, slots=True)
class _UnlockStaleResult:
    """退管唯讀解鎖與留存紀錄"""
    extra_unlocked: int
    carryover_locked: tuple[HostPath, ...]
    core_carryover_locked: tuple[HostPath, ...]
    carryover_roots: tuple[HostPath, ...]


def _unlock_stale_readonly_paths(
    persisted: _PersistedReadonlyState,
    seen_ro_keys: set[str],
    *,
    host_dir: HostPath,
    yscb_root: HostPath,
    cur_mt: UriMountTable,
    retired_mts: Sequence[UriMountTable],
    retired_roots: Sequence[HostPath],
    readonly_policy: ReadonlyPolicy,
    is_reserved_path_fn: Callable[..., bool],
) -> _UnlockStaleResult:
    """入舊狀態與掛載表->解鎖退管唯讀檔->回_UnlockStaleResult"""
    candidate_prev_roots = (*persisted.managed_roots, *retired_roots)
    venv_root_hp = try_resolve_contained_subpath(yscb_root, ".venv")
    extra_unlocked = 0
    carryover_locked: list[HostPath] = []
    core_carryover_locked: list[HostPath] = []
    carryover_roots: list[HostPath] = []
    for prev_hp in persisted.managed_hps:
        prev_ck = prev_hp.comparison_key
        if prev_ck in seen_ro_keys:
            continue
        raw_prev = str(prev_hp)
        if not os.path.lexists(raw_prev) or is_symlink_or_reparse(raw_prev) or has_symlink_raw_path(raw_prev):
            continue
        matched_prev_root: Optional[HostPath] = next(
            (r_hp for r_hp in candidate_prev_roots if prev_hp == r_hp or r_hp.path in prev_hp.path.parents),
            None,
        )
        in_known_roots = (
            cur_mt.to_uri(prev_hp) is not None
            or matched_prev_root is not None
            or any(old_mt.to_uri(prev_hp) is not None for old_mt in retired_mts)
            or host_dir.path in prev_hp.path.parents
            or yscb_root.path in prev_hp.path.parents
        )
        if not in_known_roots:
            continue
        was_core_ro = prev_ck in persisted.core_keys
        if was_core_ro and venv_root_hp is not None and (
            prev_hp == venv_root_hp or venv_root_hp.path in prev_hp.path.parents
        ):
            continue
        prev_owner = "core" if was_core_ro else None
        is_reserved_prev = is_reserved_path_fn(
            prev_hp,
            owner=prev_owner,
            allow_any_module_storage=True,
        )
        if is_reserved_prev and matched_prev_root is not None:
            is_reserved_prev = is_control_plane_reserved_path(
                prev_hp,
                yscb_root=yscb_root,
                host_dir=host_dir,
                project_root=matched_prev_root,
                project_root_disabled=False,
                owner=prev_owner,
                allow_any_module_storage=True,
            )
        if is_reserved_prev:
            continue
        try:
            if readonly_policy.is_os_readonly(prev_hp):
                if readonly_policy.unlock_file(prev_hp):
                    extra_unlocked += 1
                elif readonly_policy.is_os_readonly(prev_hp):
                    carryover_locked.append(prev_hp)
                    if matched_prev_root is not None:
                        carryover_roots.append(matched_prev_root)
                    if was_core_ro:
                        core_carryover_locked.append(prev_hp)
        except (OSError, YscbError):
            carryover_locked.append(prev_hp)
            if matched_prev_root is not None:
                carryover_roots.append(matched_prev_root)
            if was_core_ro:
                core_carryover_locked.append(prev_hp)
    return _UnlockStaleResult(
        extra_unlocked=extra_unlocked,
        carryover_locked=tuple(carryover_locked),
        core_carryover_locked=tuple(core_carryover_locked),
        carryover_roots=tuple(carryover_roots),
    )


def sync_gitignore_and_readonly_impl(
    host_dir: HostPath,
    yscb_root: HostPath,
    gi_mat: GitignoreMaterializer,
    sp_reg: SpaceRegistry,
    cur_mt: UriMountTable,
    *,
    retired_mts: Sequence[UriMountTable],
    active_roots: Sequence[HostPath],
    retired_roots: Sequence[HostPath],
    readonly_policy: ReadonlyPolicy,
    is_reserved_path_fn: Callable[..., bool],
    on_prune_retired: Callable[[UriMountTable, Sequence[HostPath]], None],
) -> JsonObject:
    """入快照與回呼->同步.gitignore與OS唯讀屬性並寫持久化狀態->回統計dict"""
    gi_modified = False
    try:
        gi_res = gi_mat.sync()
        gi_modified = gi_res.changed
    except YscbError:
        gi_modified = False

    ro_files: list[HostPath] = []
    seen_ro_keys: set[str] = set()
    core_ro_keys: set[str] = set()
    for spec in sp_reg.list_spaces():
        if spec.space_id.owner == "":
            continue
        if spec.space_id.name == "readonly":
            is_core_ro = spec.space_id.owner == "core"
            try:
                entries = list(sp_reg.iter_raw_files(spec.space_id))
            except YscbError:
                continue
            for entry in entries:
                if not is_core_ro and is_reserved_path_fn(
                    entry.abs_path,
                    owner=spec.space_id.owner,
                ):
                    continue
                ck = entry.abs_path.comparison_key
                if is_core_ro:
                    core_ro_keys.add(ck)
                if ck not in seen_ro_keys:
                    seen_ro_keys.add(ck)
                    ro_files.append(entry.abs_path)

    ro_state_hp = resolve_contained_subpath(
        yscb_root,
        "storage.local",
        "core",
        "space",
        "readonly_managed.json",
    )
    persisted = _load_persisted_readonly_state(ro_state_hp, host_dir, yscb_root)
    stale_res = _unlock_stale_readonly_paths(
        persisted,
        seen_ro_keys,
        host_dir=host_dir,
        yscb_root=yscb_root,
        cur_mt=cur_mt,
        retired_mts=retired_mts,
        retired_roots=retired_roots,
        readonly_policy=readonly_policy,
        is_reserved_path_fn=is_reserved_path_fn,
    )
    on_prune_retired(cur_mt, stale_res.carryover_locked)
    ro_res = readonly_policy.sync_files(ro_files)
    active_ro_existing = [
        hp_item
        for hp_item in ro_files
        if os.path.isfile(str(hp_item)) and not is_symlink_or_reparse(str(hp_item))
    ]
    next_managed = sorted(
        {
            *(str(hp_item) for hp_item in active_ro_existing),
            *(str(hp_item) for hp_item in stale_res.carryover_locked),
        }
    )
    next_core_managed = sorted(
        {
            *(
                str(hp_item)
                for hp_item in active_ro_existing
                if hp_item.comparison_key in core_ro_keys
            ),
            *(str(hp_item) for hp_item in stale_res.core_carryover_locked),
        }
    )
    next_roots_set: set[str] = {str(r_hp) for r_hp in stale_res.carryover_roots}
    if active_ro_existing:
        for act_r in active_roots:
            if any(
                hp_item == act_r or act_r.path in hp_item.path.parents
                for hp_item in active_ro_existing
            ):
                next_roots_set.add(str(act_r))
    try:
        atomic_write_json(
            ro_state_hp,
            {
                "managed_paths": next_managed,
                "core_managed_paths": next_core_managed,
                "managed_roots": sorted(next_roots_set),
            },
        )
    except (OSError, ValueError, YscbError):
        pass

    return {
        "gitignore_modified": gi_modified,
        "readonly_locked": ro_res.locked_count,
        "readonly_already_locked": ro_res.already_locked_count,
        "readonly_unlocked": stale_res.extra_unlocked + ro_res.unlocked_count,
    }


def deliver_daemon_sync_pair(
    cache_dir: HostPath,
    yscb_root: HostPath,
    *,
    quiesced: bool,
    quiesce_epoch: Optional[int],
    core_restart: bool,
) -> None:
    """入同步旗標->向線上Daemon發停機、恢復或重載控制幀->回None"""
    if probe_daemon_endpoint(cache_dir, yscb_root) is None:
        return
    if core_restart:
        stop_payload = DataclassCodec.encode_object(DaemonStopControl(force=False))
        stop_rep = query_daemon_control(
            cache_dir,
            yscb_root,
            FrameKind.CONTROL_STOP,
            stop_payload,
            timeout_ms=10000,
        )
        if (stop_rep is None or stop_rep.get("ok") is not True) and quiesced:
            force_payload = DataclassCodec.encode_object(DaemonStopControl(force=True))
            _ = query_daemon_control(
                cache_dir,
                yscb_root,
                FrameKind.CONTROL_STOP,
                force_payload,
                timeout_ms=5000,
            )
        return
    if quiesced:
        res_payload = DataclassCodec.encode_object(DaemonResumeControl(expected_epoch=quiesce_epoch))
        res_rep = query_daemon_control(
            cache_dir,
            yscb_root,
            FrameKind.CONTROL_RESUME,
            res_payload,
            timeout_ms=5000,
        )
        if isinstance(res_rep, Mapping) and res_rep.get("reloaded") is False and not res_rep.get("restart_required"):
            rel_payload = DataclassCodec.encode_object(DaemonReloadControl(modules=()))
            _ = query_daemon_control(
                cache_dir,
                yscb_root,
                FrameKind.CONTROL_RELOAD,
                rel_payload,
                timeout_ms=5000,
            )
    else:
        rel_payload = DataclassCodec.encode_object(DaemonReloadControl(modules=()))
        _ = query_daemon_control(
            cache_dir,
            yscb_root,
            FrameKind.CONTROL_RELOAD,
            rel_payload,
            timeout_ms=5000,
        )


def notify_dynamic_space_mutation(
    cache_dir: HostPath,
    host_dir: HostPath,
    yscb_root: HostPath,
) -> bool:
    """入路徑->發動態空間異動RPC至線上Daemon->回是否需重試(notify_failed)"""
    if probe_daemon_endpoint(cache_dir, yscb_root) is None:
        return False
    notify_failed = False
    notify_timeout_ms = 5000 if IS_WINDOWS else 2000
    try:
        wire_payload = DataclassCodec.encode_envelope(
            DaemonRpcInvokeEnvelope(
                task_id=TaskId("core.space.on_dynamic_mutated"),
                raw_input={},
                workspace_root=yscb_root,
                caller_cwd=host_dir,
                timeout_ms=notify_timeout_ms,
                allow_conditional=True,
            )
        )
        rpc_out = call_ephemeral_daemon_rpc(
            (cache_dir, yscb_root),
            wire_payload,
            cancel_token=CancellationToken(),
            timeout_ms=notify_timeout_ms + 250,
        )
        if rpc_out is None:
            notify_failed = probe_daemon_endpoint(cache_dir, yscb_root) is not None
        elif rpc_out.transport_lost or rpc_out.error_code is not None or rpc_out.result_payload is None:
            notify_failed = rpc_out.error_code in (
                ErrorCode.TASK_TIMEOUT,
                ErrorCode.DAEMON_UNAVAILABLE,
                ErrorCode.TRANSPORT_LOST,
            ) or (probe_daemon_endpoint(cache_dir, yscb_root) is not None)
        else:
            reply = DataclassCodec.decode_envelope(DaemonRpcInvokeReply, rpc_out.result_payload)
            if not reply.ok:
                err_code = reply.error.code if reply.error is not None else None
                notify_failed = err_code in (
                    ErrorCode.TASK_TIMEOUT,
                    ErrorCode.DAEMON_UNAVAILABLE,
                    ErrorCode.TRANSPORT_LOST,
                    ErrorCode.TASK_CANCELLED,
                    ErrorCode.TASK_PREEMPTED,
                ) or (probe_daemon_endpoint(cache_dir, yscb_root) is not None)
    except (OSError, ValueError, YscbError):
        notify_failed = probe_daemon_endpoint(cache_dir, yscb_root) is not None
    return notify_failed


def is_daemon_spawn_in_progress(cache_dir: HostPath) -> bool:
    """入cache_dir->驗租約PID是否仍在啟動視窗內->回bool"""
    lease_hp = resolve_contained_subpath(cache_dir, DAEMON_SUBDIR, "spawn_lease.json")
    lease_doc = read_json_dict(lease_hp)
    if lease_doc is None:
        return False
    try:
        spawned_ts = safe_real_to_float(lease_doc.get("spawned_epoch", 0.0))
    except ValueError:
        return False
    raw_pid = lease_doc.get("pid", 0)
    lease_pid = raw_pid if type(raw_pid) is int and raw_pid > 0 else 0
    now_epoch = time.time()
    spawn_window_sec = 10.0 if IS_WINDOWS else 5.0
    return bool(
        math.isfinite(spawned_ts)
        and lease_pid > 0
        and 0.0 <= (now_epoch - spawned_ts) < spawn_window_sec
        and is_process_alive(lease_pid)
    )


def build_daemon_impl(
    host_dir: HostPath,
    yscb_root: HostPath,
    cache_dir: HostPath,
    *,
    echo_guard: VfsEchoGuard,
    space_registry: SpaceRegistry,
    dispatcher: RuntimeDispatcher,
    config_view: ConfigViewPort,
    flight_log_router: FlightLogRouter,
    daemon_boot_id: str,
    watcher_debounce_sec: float = 0.5,
) -> WorkspaceDaemon:
    """入組件->組裝監看設定並實例化WorkspaceDaemon->回WorkspaceDaemon"""
    cfg_roots: list[HostPath] = []
    for host_cfg_name in ("yscb.config.json", "yscb.config.local.json"):
        hp = try_resolve_contained_subpath(host_dir, host_cfg_name)
        if hp is not None and not is_symlink_or_reparse(str(hp)):
            cfg_roots.append(hp)
    for sub_cfg in ("config", "config.local"):
        sub_hp = try_resolve_contained_subpath(yscb_root, sub_cfg)
        if sub_hp is not None and not is_symlink_or_reparse(str(sub_hp)):
            if sub_cfg == "config.local":
                os.makedirs(str(sub_hp), mode=0o700, exist_ok=True)
                if not IS_WINDOWS:
                    try:
                        os.chmod(str(sub_hp), 0o700)
                    except OSError:
                        pass
            else:
                os.makedirs(str(sub_hp), exist_ok=True)
            cfg_roots.append(sub_hp)

    watch_cfg = DaemonWatcherConfig(
        echo_guard=echo_guard,
        space_watch_roots=space_registry.collect_watch_roots(),
        config_watch_roots=tuple(cfg_roots),
        on_space_changed_task=TaskId("core.watcher"),
        on_config_changed_task=TaskId("core.config.on_changed"),
        watcher_debounce_sec=watcher_debounce_sec,
        space_ignored_dir_names=frozenset(),
        space_dir_pruner=space_registry.is_watch_dir_pruned,
    )
    use_kernel_router = bool(daemon_boot_id)
    return WorkspaceDaemon(
        workspace_root=yscb_root,
        cache_dir=cache_dir,
        dispatcher=dispatcher,
        config_view=config_view,
        watch_config=watch_cfg,
        flight_log_router=flight_log_router if use_kernel_router else None,
        daemon_boot_id=daemon_boot_id if use_kernel_router else "",
    )


def spawn_background_daemon_impl(
    cache_dir: HostPath,
    yscb_root: HostPath,
    spawner: SingleFlightDaemonSpawner,
) -> JsonObject:
    """入spawner->背景拉起或等待上線->回狀態dict"""
    can_spawn = spawner.can_spawn_in_environment()
    if probe_daemon_endpoint(cache_dir, yscb_root) is not None:
        return {
            "mode": "background",
            "already_running": True,
            "spawned": False,
            "online": True,
            "sandbox_restricted": not can_spawn,
        }
    spawned = spawner.try_spawn_background(yscb_root)
    if spawned or can_spawn:
        deadline = time.monotonic() + (10.0 if IS_WINDOWS else 5.0)
        while time.monotonic() < deadline:
            if probe_daemon_endpoint(cache_dir, yscb_root) is not None:
                break
            if not spawned and can_spawn and not is_daemon_spawn_in_progress(cache_dir):
                spawned = spawner.try_spawn_background(yscb_root)
            time.sleep(0.03)
    online = probe_daemon_endpoint(cache_dir, yscb_root) is not None
    return {
        "mode": "background",
        "already_running": bool(online and not spawned),
        "spawned": spawned,
        "online": online,
        "sandbox_restricted": not can_spawn,
    }


def teardown_kernel_resources(
    *,
    owned_children: Sequence[Callable[[], None]],
    daemon_refs: Sequence[weakref.ReferenceType[WorkspaceDaemon]],
    dispatcher: RuntimeDispatcher,
    mark_closed_and_drain_fn: Callable[[], tuple[Sequence[Callable[[], None]], bool]],
    unbind_hooks_fn: Callable[[], None],
    close_space_db_fn: Callable[[], None],
    flight_log_router: FlightLogRouter,
    deliver_pending_sync_fn: Optional[Callable[[], None]],
    notify_space_fn: Callable[[], None],
    initial_notify_space: bool,
) -> None:
    """入資源關閉回呼->依序關子核、Daemon、派發器、DB與日誌並補發同步->回None或拋首錯"""
    first_exc: Optional[BaseException] = None
    for close_child in reversed(owned_children):
        try:
            close_child()
        except BaseException as exc:
            if first_exc is None:
                first_exc = exc

    for d_ref in reversed(daemon_refs):
        d_inst = d_ref()
        if d_inst is not None:
            try:
                d_inst.request_shutdown(force=True)
            except BaseException as exc:
                if first_exc is None:
                    first_exc = exc

    try:
        _ = dispatcher.shutdown()
    except BaseException as exc:
        if first_exc is None:
            first_exc = exc

    late_children: Sequence[Callable[[], None]] = ()
    notify_space = initial_notify_space
    try:
        late_children, extra_notify = mark_closed_and_drain_fn()
        if extra_notify:
            notify_space = True
    except BaseException as exc:
        if first_exc is None:
            first_exc = exc
    finally:
        unbind_hooks_fn()

    for close_late in reversed(late_children):
        try:
            close_late()
        except BaseException as exc:
            if first_exc is None:
                first_exc = exc

    try:
        close_space_db_fn()
    except BaseException as exc:
        if first_exc is None:
            first_exc = exc

    try:
        flight_log_router.close()
    except BaseException as exc:
        if first_exc is None:
            first_exc = exc

    if deliver_pending_sync_fn is not None:
        try:
            deliver_pending_sync_fn()
        except BaseException as exc:
            if first_exc is None:
                first_exc = exc

    if notify_space:
        try:
            notify_space_fn()
        except BaseException as exc:
            if first_exc is None:
                first_exc = exc

    if first_exc is not None:
        raise first_exc


class ReentrantFileLockGuard:
    """可重入跨進程檔案排他鎖守衛；_op_lock保護深度計數"""

    def __init__(self, cache_dir: HostPath, lock_filename: str, *, timeout_sec: float) -> None:
        """入快取根與鎖檔名->初始化可重入鎖狀態->回None"""
        self._cache_dir = cache_dir
        self._lock_filename = lock_filename
        self._timeout_sec = timeout_sec
        self._op_lock = threading.RLock()
        self._depth = 0

    @property
    def op_lock(self) -> threading.RLock:
        """入self->讀底層執行緒鎖->回RLock"""
        return self._op_lock

    @contextmanager
    def acquire(self, cancel_token: Optional[CancellationToken] = None) -> Iterator[None]:
        """入選配cancel_token->取跨進程排他檔鎖->回CtxMgr"""
        with self._op_lock:
            if self._depth > 0:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            lock_hp = resolve_contained_subpath(self._cache_dir, LOCKS_SUBDIR, self._lock_filename)
            os.makedirs(str(lock_hp.path.parent), exist_ok=True)
            flock = FileLock(lock_hp, allow_transitions=False)
            flock.acquire(
                shared=False,
                blocking=True,
                timeout_sec=self._timeout_sec,
                cancel_token=cancel_token,
            )
            self._depth = 1
            try:
                yield
            finally:
                self._depth = 0
                flock.release()


@dataclass(frozen=True, slots=True)
class SpaceAndServicesBundle:
    """空間登錄、掃描、忽略、套件引擎、語系與模組服務工廠組合包"""
    space_registry: SpaceRegistry
    gitignore: GitignoreMaterializer
    package_engine: OfflinePackageEngine
    locale: LocaleCatalog
    svc_factory: Callable[[ModuleId], ModuleRuntimeServices]
    space_scanner: SpaceScanner


def build_space_and_services_bundle(
    *,
    host_dir: HostPath,
    yscb_root: HostPath,
    config_store: ConfigStore,
    snapshot_vault: SnapshotVault,
    env_pool: ImmutableVenvPool,
    contributes: ContributesAggregator,
    core_agg: AggregatedContributes,
    vfs_hub: VfsHub,
    kernel_vfs: KernelVfs,
    space_db: ModuleDatabase,
    authorized_readonly_schemes: Mapping[str, frozenset[str]],
    readonly_policy: ReadonlyPolicy,
    is_reserved_path_fn: Callable[..., bool],
    dialect: Optional[str],
    raw_env_locale: Optional[str],
    locale_getter_fn: Callable[[], LocaleCatalog],
    kernel_profiler: Profiler,
) -> SpaceAndServicesBundle:
    """入組件與貢獻->建置空間、忽略、套件引擎與服務工廠->回組合包"""
    static_spaces = extract_contributed_spaces(
        core_agg,
        authorized_readonly_schemes=authorized_readonly_schemes,
    )
    space_registry = SpaceRegistry(
        kernel_vfs,
        space_db,
        static_specs=static_spaces,
        authorized_readonly_schemes=authorized_readonly_schemes,
    )
    gitignore = GitignoreMaterializer(space_registry, kernel_vfs)
    package_engine = OfflinePackageEngine(
        host_dir=host_dir,
        yscb_root=yscb_root,
        config_store=config_store,
        snapshot_vault=snapshot_vault,
        env_pool=env_pool,
        vfs=kernel_vfs,
    )
    rebind_readonly_matcher_impl(space_registry, readonly_policy, is_reserved_path_fn)
    locale = load_workspace_locale_catalog(
        yscb_root,
        config_store,
        contributes_aggregator=contributes,
        dialect=dialect,
        raw_env_locale=raw_env_locale,
    )
    svc_factory = build_workspace_module_services_factory(
        host_dir,
        yscb_root,
        config_store=config_store,
        contributes_aggregator=contributes,
        vfs_hub=vfs_hub,
        locale_getter=locale_getter_fn,
    )
    space_scanner = SpaceScanner(
        space_registry,
        space_db,
        profiler=kernel_profiler,
    )
    return SpaceAndServicesBundle(
        space_registry=space_registry,
        gitignore=gitignore,
        package_engine=package_engine,
        locale=locale,
        svc_factory=svc_factory,
        space_scanner=space_scanner,
    )


@dataclass(frozen=True, slots=True)
class DynamicSpaceRefreshResult:
    """動態空間重建之組件與差異清單"""
    space_registry: SpaceRegistry
    space_scanner: SpaceScanner
    gitignore: GitignoreMaterializer
    diff_ids: tuple[str, ...]


def refresh_dynamic_spaces_bundle(
    *,
    prev_space_registry: SpaceRegistry,
    contributes: ContributesAggregator,
    kernel_vfs: KernelVfs,
    space_db: ModuleDatabase,
    authorized_readonly_schemes: Mapping[str, frozenset[str]],
    readonly_policy: ReadonlyPolicy,
    is_reserved_path_fn: Callable[..., bool],
    kernel_profiler: Profiler,
) -> DynamicSpaceRefreshResult:
    """入舊空間表與貢獻->重建動態空間與掃描器並計算差異->回結果"""
    before_specs = {
        str(s.space_id): s for s in prev_space_registry.list_spaces() if s.space_id.owner != ""
    }
    core_agg = safe_aggregate_core(contributes)
    static_spaces = extract_contributed_spaces(
        core_agg,
        authorized_readonly_schemes=authorized_readonly_schemes,
    )
    space_registry = SpaceRegistry(
        kernel_vfs,
        space_db,
        static_specs=static_spaces,
        authorized_readonly_schemes=authorized_readonly_schemes,
    )
    space_scanner = SpaceScanner(
        space_registry,
        space_db,
        profiler=kernel_profiler,
    )
    gitignore = GitignoreMaterializer(space_registry, kernel_vfs)
    rebind_readonly_matcher_impl(space_registry, readonly_policy, is_reserved_path_fn)
    after_specs = {
        str(s.space_id): s for s in space_registry.list_spaces() if s.space_id.owner != ""
    }
    diff_ids = tuple(
        sorted(
            sid
            for sid in (set(before_specs.keys()) | set(after_specs.keys()))
            if before_specs.get(sid) != after_specs.get(sid)
        )
    )
    return DynamicSpaceRefreshResult(
        space_registry=space_registry,
        space_scanner=space_scanner,
        gitignore=gitignore,
        diff_ids=diff_ids,
    )


def prune_retired_mount_records_impl(
    cur_mt: UriMountTable,
    retired_mount_tables: list[UriMountTable],
    retired_custom_mount_roots: list[HostPath],
    carryover_locked: Sequence[HostPath],
) -> tuple[list[UriMountTable], list[HostPath]]:
    """入退管清單與留存鎖->修剪無用退管掛載表與根->回新清單組"""
    if not carryover_locked:
        return ([], [])
    next_mts = [
        old_mt
        for old_mt in retired_mount_tables
        if any(
            cur_mt.to_uri(c_hp) is None and old_mt.to_uri(c_hp) is not None
            for c_hp in carryover_locked
        )
    ]
    next_roots = [
        old_r
        for old_r in retired_custom_mount_roots
        if any(c_hp == old_r or old_r.path in c_hp.path.parents for c_hp in carryover_locked)
    ]
    return (next_mts, next_roots)


def invoke_internal_migration_impl(
    dispatcher: RuntimeDispatcher,
    host_dir: HostPath,
    yscb_root: HostPath,
    module_id: ModuleId,
    mig_req: MigrationRequest,
    call_tree_id: Optional[str],
    *,
    cancel_token: Optional[CancellationToken] = None,
) -> None:
    """入派發器與遷移請求->冷派發內部遷移任務->回None或拋錯"""
    mig_tid = TaskId(f"{module_id.value}.yscb_on_migrate")
    out = dispatcher.invoke(
        InvokeRequest(
            task_id=mig_tid,
            raw_input=DataclassCodec.encode_object(mig_req),
            workspace_root=yscb_root,
            caller_cwd=host_dir,
            routing_policy=ClientRoutingPolicy.FORCE_COLD,
            propagation=CallPropagationContext(
                call_tree_id=call_tree_id,
                is_internal_trigger=True,
            ),
            skip_module_init=True,
        ),
        cancel_token=cancel_token,
    )
    if not out.ok:
        err = out.error
        if err is not None:
            raise YscbError(err.code, err.message, remediation=err.remediation, source_task=err.source_task)
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Migration task '{mig_tid}' failed.")


def rebuild_locale_and_services_for_dialect(
    *,
    host_dir: HostPath,
    yscb_root: HostPath,
    config_store: ConfigStore,
    contributes: ContributesAggregator,
    vfs_hub: VfsHub,
    dialect: Optional[str],
    raw_env_locale: Optional[str],
    locale_getter_fn: Callable[[], LocaleCatalog],
) -> tuple[LocaleCatalog, Callable[[ModuleId], ModuleRuntimeServices]]:
    """入語系覆寫->重建LocaleCatalog與模組服務工廠->回tuple"""
    locale = load_workspace_locale_catalog(
        yscb_root,
        config_store,
        contributes_aggregator=contributes,
        dialect=dialect,
        raw_env_locale=raw_env_locale,
    )
    svc_factory = build_workspace_module_services_factory(
        host_dir,
        yscb_root,
        config_store=config_store,
        contributes_aggregator=contributes,
        vfs_hub=vfs_hub,
        locale_getter=locale_getter_fn,
    )
    return (locale, svc_factory)
