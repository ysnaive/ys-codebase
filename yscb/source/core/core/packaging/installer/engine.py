"""職責:編排安裝/升級/還原/移除/回滾
信任:遠端不可信;快照/守衛/日誌保一致
不變量:_op_lock->FileLock->租約;失敗回滾
"""

from __future__ import annotations

import contextlib
import contextvars
from dataclasses import dataclass
import os
import threading
from typing import Callable, Final, Iterator, Mapping, Optional, Sequence

from core.filesystem.fs import (
    FileLock,
    assert_no_symlink_raw_path,
    atomic_write_bytes,
    has_symlink_raw_path,
    hash_nofollow_regular_sha256,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    resolve_contained_subpath,
    silent_unlink,
    try_resolve_contained_subpath,
)
from core.filesystem.vfs import KernelVfs
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.observability import CancellationToken
from core.foundation.primitives import (
    HostPath,
    ModuleId,
    SemVer4,
    is_valid_relative_segment,
    require_pure_bool,
    require_pure_str,
    require_typed_tuple,
)
from core.foundation.proc import is_public_env_truthy
from core.metadata.config import (
    ConfigStore,
    HostConfig,
    InstalledModuleRecord,
    ModuleManifest,
    SnapshotVault,
)
from core.packaging.env import acquire_env_shared_lease, EnvSpec, ImmutableVenvPool
from core.packaging.installer.deployer import AtomicPackageDeployer
from core.packaging.installer.mirror import MirrorStore
from core.packaging.installer.models import (
    INS_NON_FALLBACK_ERROR_CODES,
    INS_RESERVED_NON_MODULE_IDS,
    DeploymentReport,
    IndexReleaseRecord,
    PackageRequest,
    PurgeLevel,
    UpgradeTransition,
    ins_assert_not_reserved_module_id,
    ins_has_dependencies_override,
    ins_override_manifest_dependencies,
    ins_peek_zip_manifest,
    ins_read_manifest_file,
    ins_robust_rmtree,
    ins_utc_now_iso,
    ins_verify_zip_archive,
)
from core.packaging.installer.provider import ProviderClient, ins_is_http_provider
from core.packaging.installer.solver import (
    DependencySolver,
    ins_is_module_healthy_on_disk,
    ins_version_satisfies_constraint,
)
from core.packaging.installer.tx_guard import (
    _TX_GUARD_AREAS,
    MigrationRollbackHandle,
    InsMirrorTxJournal,
    _InsTxWorkspaceGuard,
    ins_capture_module_storage_local_backup,
    ins_capture_tx_workspace_guard,
    _remove_empty_temp_root,
    _restore_storage_local_backups,
    ins_restore_tx_workspace_guard,
)

_CORE_MODULE_ID: Final[ModuleId] = ModuleId("core")
_MAX_RECONCILE_ROUNDS: Final[int] = 32
_ENGINE_LOCK_TIMEOUT_SEC: Final[float] = 120.0


def _make_installed_provider_resolver(
    host_cfg: HostConfig,
    prov_override: Optional[str],
    cancel_token: Optional[CancellationToken],
) -> Callable[[ModuleId], str]:
    """入宿主組態、覆寫來源與取消權杖->回傳依已裝紀錄回退預設來源之解析閉包->回Callable"""
    def _resolve(target_mod: ModuleId) -> str:
        _check_cancel(cancel_token)
        return (
            prov_override
            or (
                host_cfg.installed_modules[target_mod].provider
                if target_mod in host_cfg.installed_modules
                else ""
            )
            or host_cfg.default_provider
        )

    return _resolve


@dataclass(frozen=True, slots=True)
class _InsPlannedPackage:
    """待部署DTO;凍結ver/prov/mf"""
    module_id: ModuleId
    version: SemVer4
    release_record: Optional[IndexReleaseRecord]
    provider: str
    zip_path: HostPath
    manifest: ModuleManifest




def _core_first_key(mod_id: ModuleId) -> tuple[int, str]:
    """入id->core置首->回tuple"""
    return (0 if mod_id == _CORE_MODULE_ID else 1, mod_id.value)


def _check_cancel(cancel_token: Optional[CancellationToken]) -> None:
    """入token->驗取消->拋錯"""
    if cancel_token is not None:
        cancel_token.raise_if_cancelled()


def _resolve_wheel_cache_dir(yscb_root: HostPath) -> Optional[HostPath]:
    """入root->挑whl目->回HostPath|None"""
    first_existing: Optional[HostPath] = None
    for parts in ((".cache", "wheels"), (".mirror", "wheels")):
        cand = try_resolve_contained_subpath(yscb_root, *parts)
        if cand is not None and os.path.isdir(str(cand)) and not is_symlink_or_reparse(str(cand)):
            if first_existing is None:
                first_existing = cand
            try:
                with os.scandir(str(cand)) as it:
                    if any(
                        ent.name.endswith(".whl") and not ent.is_symlink() and ent.is_file(follow_symlinks=False)
                        for ent in it
                    ):
                        return cand
            except OSError:
                continue
    return first_existing


def _select_same_triplet_active_fallback(
    requested_version: SemVer4,
    provider: ProviderClient,
    mirror: MirrorStore,
    module_id: ModuleId,
    provider_url: str,
) -> Optional[tuple[SemVer4, Optional[IndexReleaseRecord]]]:
    """入ver->挑同三元組版->回tuple|None"""
    if requested_version.is_build:
        return None
    try:
        idx = provider.fetch_index(module_id, provider=provider_url if provider_url else None)
        mirror.save_index_cache(idx)
    except YscbError as exc:
        if exc.detail.code in INS_NON_FALLBACK_ERROR_CODES:
            raise
        cached = mirror.load_index_cache(module_id)
        if cached is None:
            return None
        idx = cached

    req_triple = requested_version.triple()
    candidates: list[SemVer4] = []
    for cand_v in idx.versions:
        if cand_v.is_build or cand_v.triple() != req_triple:
            continue
        rec = idx.releases.get(str(cand_v))
        if rec is not None and (rec.status != "active" or rec.yanked):
            continue
        if cand_v not in candidates:
            candidates.append(cand_v)
    for rec in idx.releases.values():
        cand_v = rec.version
        if (
            not cand_v.is_build
            and cand_v.triple() == req_triple
            and rec.status == "active"
            and not rec.yanked
            and cand_v not in candidates
        ):
            candidates.append(cand_v)

    if not candidates:
        return None
    mirrored_cands = [c for c in candidates if mirror.has_package(module_id, c)]
    prefer_mirrored = not provider_url or (provider.is_offline and ins_is_http_provider(provider_url))
    best_v = max(mirrored_cands) if (prefer_mirrored and mirrored_cands) else max(candidates)
    return (best_v, idx.releases.get(str(best_v)))





def _ins_read_accepted_sha256_sidecar(mirror_zip: HostPath, version: SemVer4) -> Optional[str]:
    """入Zip/ver->讀hex->回str|None"""
    acc_sidecar = resolve_contained_subpath(HostPath(mirror_zip.path.parent), f".{version}.accepted_sha256")
    if not os.path.lexists(str(acc_sidecar)):
        return None
    acc_bytes = read_nofollow_regular_bytes(str(acc_sidecar), max_bytes=128)
    if acc_bytes is None:
        return None
    acc_hex = acc_bytes.decode("ascii", errors="ignore").strip().lower()
    if len(acc_hex) == 64 and all(ch in "0123456789abcdef" for ch in acc_hex):
        return acc_hex
    return None


class OfflinePackageEngine:
    """離線交易引擎;雙層鎖護元件"""

    def __init__(
        self,
        *,
        host_dir: HostPath,
        yscb_root: HostPath,
        config_store: ConfigStore,
        snapshot_vault: SnapshotVault,
        env_pool: ImmutableVenvPool,
        vfs: KernelVfs,
    ) -> None:
        """入元件->拒連結建鎖->init"""
        if not isinstance(host_dir, HostPath):
            raise ValueError(f"OfflinePackageEngine.host_dir must be HostPath, got {host_dir!r}")
        if not isinstance(yscb_root, HostPath):
            raise ValueError(f"OfflinePackageEngine.yscb_root must be HostPath, got {yscb_root!r}")
        if not isinstance(config_store, ConfigStore):
            raise ValueError(
                f"OfflinePackageEngine.config_store must be ConfigStore, got {config_store!r}"
            )
        if not isinstance(snapshot_vault, SnapshotVault):
            raise ValueError(
                f"OfflinePackageEngine.snapshot_vault must be SnapshotVault, got {snapshot_vault!r}"
            )
        if not isinstance(env_pool, ImmutableVenvPool):
            raise ValueError(
                f"OfflinePackageEngine.env_pool must be ImmutableVenvPool, got {env_pool!r}"
            )
        if not isinstance(vfs, KernelVfs):
            raise ValueError(f"OfflinePackageEngine.vfs must be KernelVfs, got {vfs!r}")
        assert_no_symlink_raw_path(str(host_dir))
        assert_no_symlink_raw_path(str(yscb_root))
        self._host_dir = host_dir
        self._yscb_root = yscb_root
        self._config_store = config_store
        self._snapshot_vault = snapshot_vault
        self._env_pool = env_pool
        self._mirror = MirrorStore(yscb_root=yscb_root)
        self._solver = DependencySolver()
        self._deployer = AtomicPackageDeployer(
            yscb_root=yscb_root,
            config_store=config_store,
            vfs=vfs,
        )
        self._tx_lock = threading.Lock()
        self._tx_seq = 0
        self._op_lock = threading.RLock()
        self._env_progress_var: contextvars.ContextVar[Optional[Callable[[str, int, int], None]]] = (
            contextvars.ContextVar("yscb_env_progress_cb", default=None)
        )
        self._op_lock_depth = 0
        self._active_scope_mirror_journal: Optional[InsMirrorTxJournal] = None

    def _next_tx_seq(self) -> int:
        """入self->持鎖遞增->回int"""
        with self._tx_lock:
            self._tx_seq += 1
            return self._tx_seq

    def _invalidate_update_check_cache(self) -> None:
        """入self->安全刪除update_check.json防升級後過期提示->回None"""
        cache_hp = try_resolve_contained_subpath(self._yscb_root, ".cache", "core", "update_check.json")
        if cache_hp is None:
            return
        raw_p = str(cache_hp)
        if is_symlink_or_reparse(raw_p) or has_symlink_raw_path(raw_p):
            return
        try:
            os.unlink(raw_p)
        except OSError:
            pass

    @contextlib.contextmanager
    def _engine_tx_lock(self, cancel_token: Optional[CancellationToken] = None) -> Iterator[None]:
        """入token->_op_lock配FileLock->釋放"""
        with self._op_lock:
            file_lock: Optional[FileLock] = None
            # Why: 先_op_lock再FileLock防重入死鎖
            if self._op_lock_depth == 0:
                locks_dir = resolve_contained_subpath(self._yscb_root, ".cache", "locks")
                os.makedirs(str(locks_dir), exist_ok=True)
                lock_hp = resolve_contained_subpath(locks_dir, "package_engine.lock")
                file_lock = FileLock(lock_hp, allow_transitions=False)
                file_lock.acquire(
                    shared=False,
                    blocking=True,
                    timeout_sec=_ENGINE_LOCK_TIMEOUT_SEC,
                    cancel_token=cancel_token,
                )
            self._op_lock_depth += 1
            try:
                yield
            finally:
                self._op_lock_depth -= 1
                if file_lock is not None:
                    file_lock.release()

    def _begin_workspace_tx_protection(self, tag: str) -> tuple[str, Optional[_InsTxWorkspaceGuard]]:
        """入tag->建快照守衛->回tuple"""
        snap = self._snapshot_vault.create_snapshot(tag)
        tx_guard = ins_capture_tx_workspace_guard(
            self._host_dir,
            self._yscb_root,
            self._next_tx_seq(),
            local_only=(not snap.reused),
        )
        return (snap.snapshot_id, tx_guard)

    @contextlib.contextmanager
    def migration_rollback_scope(self) -> Iterator[MigrationRollbackHandle]:
        """入self->持鎖產柄->退出清理"""
        with self._engine_tx_lock():
            scope_seq = self._next_tx_seq()
            guard = ins_capture_tx_workspace_guard(self._host_dir, self._yscb_root, scope_seq)
            scope_mirror = InsMirrorTxJournal(self._yscb_root, scope_seq)
            prev_scope_mirror = self._active_scope_mirror_journal
            self._active_scope_mirror_journal = scope_mirror
            storage_snaps: dict[ModuleId, bool] = {}
            closed_state = [False]

            def _snapshot_storage_local(mod_id: ModuleId) -> None:
                if closed_state[0]:
                    raise YscbError(
                        ErrorCode.SCHEMA_MIGRATION_ERROR,
                        "MigrationRollbackHandle has already exited its rollback scope.",
                    )
                with self._engine_tx_lock():
                    if mod_id in storage_snaps:
                        return
                    storage_snaps[mod_id] = ins_capture_module_storage_local_backup(
                        self._yscb_root, guard.guard_dir, mod_id,
                    )

            def _restore_pre_transaction() -> None:
                if closed_state[0]:
                    raise YscbError(
                        ErrorCode.SCHEMA_MIGRATION_ERROR,
                        "MigrationRollbackHandle has already exited its rollback scope.",
                    )
                with self._engine_tx_lock():
                    first_err: Optional[BaseException] = None
                    try:
                        scope_mirror.restore_on_failure()
                    except BaseException as mir_exc:
                        first_err = mir_exc
                    try:
                        ins_restore_tx_workspace_guard(self._host_dir, self._yscb_root, guard, self._next_tx_seq())
                    except BaseException as base_exc:
                        if first_err is None:
                            first_err = base_exc
                    st_err = _restore_storage_local_backups(
                        self._yscb_root, guard.guard_dir, storage_snaps, self._next_tx_seq
                    )
                    if first_err is None and st_err is not None:
                        first_err = st_err
                    self._config_store.reload()
                    try:
                        self._reconcile_materialized_modules_from_mirror(strict_errors=True)
                    except BaseException as rec_exc:
                        if first_err is None:
                            first_err = rec_exc
                    if first_err is not None:
                        raise first_err

            handle = MigrationRollbackHandle(
                snapshot_fn=_snapshot_storage_local,
                restore_fn=_restore_pre_transaction,
            )
            try:
                yield handle
            finally:
                closed_state[0] = True
                self._active_scope_mirror_journal = prev_scope_mirror
                self._cleanup_tx_guard(guard, scope_mirror)

    def _cleanup_tx_guard(
        self,
        tx_guard: Optional[_InsTxWorkspaceGuard],
        mirror_journal: Optional[InsMirrorTxJournal] = None,
    ) -> None:
        """入guard->刪備份->回None"""
        if mirror_journal is not None:
            mirror_journal.cleanup()
        if tx_guard is not None and os.path.lexists(str(tx_guard.guard_dir)):
            try:
                ins_robust_rmtree(str(tx_guard.guard_dir))
            except OSError:
                pass
        _remove_empty_temp_root(self._yscb_root)

    def _is_module_healthy_on_disk(self, module_id: ModuleId, expected_version: SemVer4) -> bool:
        """入id/ver->委派共用磁碟健康檢查（含symlink防禦與core/__init__.py回退）->回bool"""
        return ins_is_module_healthy_on_disk(self._yscb_root, module_id, expected_version)

    def _list_materialized_module_ids(self) -> tuple[ModuleId, ...]:
        """入self->掃模組core置首->回tuple"""
        mods_dir = try_resolve_contained_subpath(self._yscb_root, ".modules")
        if mods_dir is None or not os.path.isdir(str(mods_dir)):
            return ()
        found: list[ModuleId] = []
        try:
            with os.scandir(str(mods_dir)) as it:
                for ent in it:
                    if ent.name.startswith(".") or ent.name in INS_RESERVED_NON_MODULE_IDS or ent.is_symlink():
                        continue
                    if ent.is_dir(follow_symlinks=False) and is_valid_relative_segment(ent.name):
                        try:
                            found.append(ModuleId(ent.name))
                        except ValueError:
                            continue
        except OSError:
            return ()
        found.sort(key=_core_first_key)
        return tuple(found)

    def _read_materialized_disk_versions(self) -> dict[ModuleId, SemVer4]:
        """入self->讀完好版號->回dict"""
        versions: dict[ModuleId, SemVer4] = {}
        for mod_id in self._list_materialized_module_ids():
            mf_hp = try_resolve_contained_subpath(
                self._yscb_root,
                ".modules",
                mod_id.value,
                "manifest.json",
            )
            if mf_hp is None:
                continue
            try:
                mf = ins_read_manifest_file(mf_hp, expected_module_id=mod_id)
            except YscbError:
                continue
            if mf is not None and self._is_module_healthy_on_disk(mod_id, mf.version):
                versions[mod_id] = mf.version
        return versions

    def _read_installed_manifest(self, module_id: ModuleId, version: SemVer4) -> Optional[ModuleManifest]:
        """入id/ver->讀mf套覆寫->回mf|None"""
        mf_hp = try_resolve_contained_subpath(
            self._yscb_root,
            ".modules",
            module_id.value,
            "manifest.json",
        )
        if mf_hp is not None:
            mf = ins_read_manifest_file(mf_hp, expected_module_id=module_id)
            if mf is not None and (mf.version == version or version.is_build):
                return mf
        if self._mirror.has_package(module_id, version):
            zip_hp = self._mirror.get_package_path(module_id, version)
            mf_zip = ins_peek_zip_manifest(
                zip_hp,
                expected_module_id=module_id,
                expected_version=None if version.is_build else version,
            )
            idx = self._mirror.load_index_cache(module_id)
            rel_rec = idx.releases.get(str(version)) if idx is not None else None
            if ins_has_dependencies_override(rel_rec) and rel_rec is not None:
                return ins_override_manifest_dependencies(mf_zip, rel_rec.dependencies)
            return mf_zip
        return None

    def _lookup_release_record(
        self,
        module_id: ModuleId,
        version: SemVer4,
        provider_client: ProviderClient,
        eff_provider: str,
    ) -> Optional[IndexReleaseRecord]:
        """入id/ver->查拉idx->回rec|None"""
        if version.is_build:
            return None
        cached_idx = self._mirror.load_index_cache(module_id)
        if provider_client.is_offline:
            if cached_idx is not None and str(version) in cached_idx.releases:
                return cached_idx.releases[str(version)]
            try:
                local_idx = provider_client.fetch_index(
                    module_id,
                    provider=eff_provider if eff_provider else None,
                )
                self._mirror.save_index_cache(local_idx)
                return local_idx.releases.get(str(version))
            except YscbError as exc:
                if exc.detail.code in INS_NON_FALLBACK_ERROR_CODES:
                    raise
                return cached_idx.releases.get(str(version)) if cached_idx is not None else None

        try:
            fetched_idx = provider_client.fetch_index(
                module_id,
                provider=eff_provider if eff_provider else None,
            )
            self._mirror.save_index_cache(fetched_idx)
            return fetched_idx.releases.get(str(version))
        except YscbError as exc:
            if exc.detail.code in INS_NON_FALLBACK_ERROR_CODES:
                raise
            return cached_idx.releases.get(str(version)) if cached_idx is not None else None

    def _stage_to_mirror(
        self,
        module_id: ModuleId,
        version: SemVer4,
        rel_rec: Optional[IndexReleaseRecord],
        provider_client: ProviderClient,
        eff_provider: str,
        *,
        force_fetch: bool,
        ignore_sha256: bool,
        mirror_journal: Optional[InsMirrorTxJournal] = None,
    ) -> _InsPlannedPackage:
        """入id/ver->拉鏡像驗簽->回DTO"""
        mirror_zip = self._mirror.get_package_path(module_id, version)
        has_mirror_pkg = self._mirror.has_package(module_id, version)
        need_fetch = force_fetch or version.is_build or not has_mirror_pkg

        expected_sha: Optional[str] = None
        if not version.is_build:
            if rel_rec is not None and rel_rec.sha256:
                expected_sha = rel_rec.sha256
            elif (
                not ignore_sha256
                and ins_is_http_provider(eff_provider)
                and not provider_client.is_offline
                and (need_fetch or rel_rec is not None)
            ):
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Missing SHA-256 digest in index.json for '{module_id}@{version}'.",
                )

        if need_fetch:
            if self._active_scope_mirror_journal is not None:
                self._active_scope_mirror_journal.record_before_fetch(mirror_zip)
            if mirror_journal is not None:
                mirror_journal.record_before_fetch(mirror_zip)
            provider_client.fetch_package_zip(
                module_id,
                version,
                mirror_zip,
                provider=eff_provider if eff_provider else None,
                expected_sha256=expected_sha,
                ignore_sha256=ignore_sha256 or version.is_build,
            )
        effective_expected_sha = expected_sha
        if not need_fetch and not ignore_sha256 and not version.is_build and effective_expected_sha is not None:
            accepted_hex = _ins_read_accepted_sha256_sidecar(mirror_zip, version)
            if accepted_hex is not None:
                effective_expected_sha = accepted_hex
        ins_verify_zip_archive(
            mirror_zip,
            expected_sha256=effective_expected_sha,
            ignore_sha256=ignore_sha256 or version.is_build or effective_expected_sha is None,
        )
        acc_sidecar = resolve_contained_subpath(HostPath(mirror_zip.path.parent), f".{version}.accepted_sha256")
        if (ignore_sha256 and not version.is_build) or (need_fetch and not ignore_sha256):
            if self._active_scope_mirror_journal is not None:
                self._active_scope_mirror_journal.record_sidecar_before_mutate(acc_sidecar)
            if mirror_journal is not None:
                mirror_journal.record_sidecar_before_mutate(acc_sidecar)
        if ignore_sha256 and not version.is_build:
            actual_digest = hash_nofollow_regular_sha256(str(mirror_zip))
            if actual_digest:
                atomic_write_bytes(acc_sidecar, actual_digest.encode("ascii"))
        elif need_fetch and not ignore_sha256:
            silent_unlink(acc_sidecar)
        mf = ins_peek_zip_manifest(
            mirror_zip,
            expected_module_id=module_id,
            expected_version=version,
        )
        if ins_has_dependencies_override(rel_rec) and rel_rec is not None:
            mf = ins_override_manifest_dependencies(mf, rel_rec.dependencies)
        return _InsPlannedPackage(
            module_id=module_id,
            version=version,
            release_record=rel_rec,
            provider=eff_provider,
            zip_path=mirror_zip,
            manifest=mf,
        )

    def _has_unsatisfied_effective_deps(
        self,
        merged_versions: Mapping[ModuleId, SemVer4],
        staged_by_id: Mapping[ModuleId, _InsPlannedPackage],
    ) -> bool:
        """入ver表->核相依->回bool"""
        for mod_id, ver in merged_versions.items():
            staged = staged_by_id.get(mod_id)
            mf = staged.manifest if staged is not None else self._read_installed_manifest(mod_id, ver)
            if mf is None:
                continue
            for dep_id, dep_c in mf.dependencies.items():
                cur_dep_ver = merged_versions.get(dep_id)
                if cur_dep_ver is None or not ins_version_satisfies_constraint(cur_dep_ver, dep_c):
                    return True
        return False

    def _installed_manifest_matches_override(
        self,
        module_id: ModuleId,
        version: SemVer4,
        rel_rec: Optional[IndexReleaseRecord],
    ) -> bool:
        """入id/rec->比對覆寫->回bool"""
        if not ins_has_dependencies_override(rel_rec) or rel_rec is None or rel_rec.dependencies is None:
            return True
        disk_mf = self._read_installed_manifest(module_id, version)
        if disk_mf is None:
            return False
        patched = ins_override_manifest_dependencies(disk_mf, rel_rec.dependencies)
        return dict(disk_mf.dependencies) == dict(patched.dependencies)

    def _solve_and_stage_constrained_plan(
        self,
        reqs: Sequence[PackageRequest],
        cur_installed: Mapping[ModuleId, SemVer4],
        provider_client: ProviderClient,
        prov_lookup: Callable[[ModuleId], str],
        *,
        same_major_only: bool,
        only_changed: bool,
        force_fetch: bool,
        ignore_sha256: bool,
        mirror_journal: InsMirrorTxJournal,
    ) -> list[_InsPlannedPackage]:
        """入reqs->多輪求解拉鏡像->回list"""
        staged_cache: dict[tuple[ModuleId, SemVer4], _InsPlannedPackage] = {}
        known_mods: set[ModuleId] = set(cur_installed.keys()) | {r.module_id for r in reqs}
        for _round in range(_MAX_RECONCILE_ROUNDS):
            solver_prov_ov = {m: prov_lookup(m) for m in known_mods}
            plan = self._solver.resolve_install_plan(
                reqs,
                cur_installed,
                provider_client,
                self._mirror,
                same_major_only=same_major_only,
                provider_overrides=solver_prov_ov,
            )
            known_mods.update(plan.keys())
            selected_plan = (
                {
                    m: (v, rec)
                    for m, (v, rec) in plan.items()
                    if cur_installed.get(m) != v or v.is_build or not self._installed_manifest_matches_override(m, v, rec)
                }
                if only_changed
                else dict(plan)
            )
            round_items: list[_InsPlannedPackage] = []
            merged_versions = dict(cur_installed)
            for mod_id, (ver, rel_rec) in selected_plan.items():
                pair_key = (mod_id, ver)
                cached_pkg = staged_cache.get(pair_key)
                if cached_pkg is None:
                    eff_prov = prov_lookup(mod_id)
                    eff_rel = rel_rec or self._lookup_release_record(
                        mod_id,
                        ver,
                        provider_client,
                        eff_prov,
                    )
                    cached_pkg = self._stage_to_mirror(
                        mod_id,
                        ver,
                        eff_rel,
                        provider_client,
                        eff_prov,
                        force_fetch=force_fetch,
                        ignore_sha256=ignore_sha256,
                        mirror_journal=mirror_journal,
                    )
                    staged_cache[pair_key] = cached_pkg
                round_items.append(cached_pkg)
                merged_versions[mod_id] = ver

            staged_by_id = {it.module_id: it for it in round_items}
            if not self._has_unsatisfied_effective_deps(merged_versions, staged_by_id):
                return round_items

        raise YscbError(
            ErrorCode.DEPENDENCY_CONFLICT,
            "Exceeded maximum transitive dependency resolution rounds.",
        )

    def _reconcile_restore_closure(
        self,
        staged_items: list[_InsPlannedPackage],
        merged_versions: dict[ModuleId, SemVer4],
        provider_client: ProviderClient,
        prov_lookup: Callable[[ModuleId], str],
        *,
        force_fetch: bool,
        ignore_sha256: bool,
        mirror_journal: InsMirrorTxJournal,
    ) -> list[_InsPlannedPackage]:
        """入items->補相依閉包->回list"""
        base_versions: dict[ModuleId, SemVer4] = dict(merged_versions)
        base_staged: dict[ModuleId, _InsPlannedPackage] = {
            it.module_id: it for it in staged_items
        }
        staged_cache: dict[tuple[ModuleId, SemVer4], _InsPlannedPackage] = {}
        seen_mods: set[ModuleId] = set(base_versions.keys())
        for _round in range(_MAX_RECONCILE_ROUNDS):
            prov_overrides = {m: prov_lookup(m) for m in seen_mods}
            healed = self._solver.reconcile_installed_dependencies(
                base_versions,
                provider_client,
                self._mirror,
                same_major_only=False,
                provider_overrides=prov_overrides,
            )
            if not healed:
                return staged_items
            seen_mods.update(healed.keys())
            cand_versions: dict[ModuleId, SemVer4] = dict(base_versions)
            cand_staged: dict[ModuleId, _InsPlannedPackage] = dict(base_staged)
            cand_list: list[_InsPlannedPackage] = [
                it for it in staged_items if it.module_id not in healed
            ]
            for h_mod, h_ver in healed.items():
                pair_key = (h_mod, h_ver)
                h_staged = staged_cache.get(pair_key)
                if h_staged is None:
                    h_prov = prov_lookup(h_mod)
                    h_rel = self._lookup_release_record(h_mod, h_ver, provider_client, h_prov)
                    h_staged = self._stage_to_mirror(
                        h_mod,
                        h_ver,
                        h_rel,
                        provider_client,
                        h_prov,
                        force_fetch=force_fetch,
                        ignore_sha256=ignore_sha256,
                        mirror_journal=mirror_journal,
                    )
                    staged_cache[pair_key] = h_staged
                cand_versions[h_mod] = h_ver
                cand_staged[h_mod] = h_staged
                cand_list.append(h_staged)
            if not self._has_unsatisfied_effective_deps(cand_versions, cand_staged):
                merged_versions.clear()
                merged_versions.update(cand_versions)
                return cand_list
        raise YscbError(
            ErrorCode.DEPENDENCY_CONFLICT,
            "Exceeded maximum transitive dependency reconciliation rounds.",
        )

    @contextlib.contextmanager
    def env_progress_scope(
        self,
        callback: Optional[Callable[[str, int, int], None]],
    ) -> Iterator[None]:
        """入進度回調->於當前上下文暫時綁定Tier1建置進度回報->yield後還原"""
        tok = self._env_progress_var.set(callback)
        try:
            yield
        finally:
            self._env_progress_var.reset(tok)

    def _ensure_tier1_envs(
        self,
        all_manifests: Sequence[ModuleManifest],
        *,
        offline: bool,
        cancel_token: Optional[CancellationToken],
    ) -> Mapping[ModuleId, EnvSpec]:
        """入mfs->建venv->回map"""
        env_specs = ImmutableVenvPool.resolve_group_specs(all_manifests)
        wheel_dir = _resolve_wheel_cache_dir(self._yscb_root)
        unique_specs: list[EnvSpec] = []
        seen_dirs: set[str] = set()
        for mod_id in sorted(env_specs.keys(), key=_core_first_key):
            spec = env_specs[mod_id]
            d_str = spec.dirname
            if d_str in seen_dirs:
                continue
            seen_dirs.add(d_str)
            unique_specs.append(spec)
        cb = self._env_progress_var.get()
        total_envs = len(unique_specs)
        for idx, spec in enumerate(unique_specs, 1):
            _check_cancel(cancel_token)
            if callable(cb):
                cb(spec.group, idx, total_envs)
            self._env_pool.ensure_env(
                spec,
                offline=offline,
                wheel_cache_dir=wheel_dir,
                cancel_token=cancel_token,
            )
        return env_specs

    def _reconcile_materialized_modules_from_mirror(self, *, strict_errors: bool = False) -> None:
        """入flag->重物化建venv->拋錯"""
        self._config_store.reload()
        restored_cfg = self._config_store.load_host_config()
        desired_ids = set(restored_cfg.installed_modules.keys())
        reconcile_errors: list[str] = []
        for disk_mod in self._list_materialized_module_ids():
            if disk_mod not in desired_ids and disk_mod != _CORE_MODULE_ID:
                try:
                    self._deployer.remove_module(disk_mod, purge_level=PurgeLevel.NONE)
                except (OSError, YscbError) as rm_exc:
                    reconcile_errors.append(f"remove {disk_mod}: {rm_exc}")
        for mod_id in sorted(desired_ids, key=_core_first_key):
            rec = restored_cfg.installed_modules[mod_id]
            if self._mirror.has_package(mod_id, rec.version):
                zip_hp = self._mirror.get_package_path(mod_id, rec.version)
                idx = self._mirror.load_index_cache(mod_id)
                rel_ov = idx.releases.get(str(rec.version)) if idx is not None else None
                try:
                    self._deployer.materialize_module(
                        mod_id,
                        zip_hp,
                        release_override=rel_ov,
                        deploy_configurable=False,
                    )
                except (OSError, YscbError) as mat_exc:
                    reconcile_errors.append(f"materialize {mod_id}@{rec.version}: {mat_exc}")
            elif strict_errors:
                reconcile_errors.append(f"missing mirror package for {mod_id}@{rec.version}")
        restored_mfs: list[ModuleManifest] = []
        for mod_id in sorted(desired_ids, key=_core_first_key):
            mf_hp = try_resolve_contained_subpath(self._yscb_root, ".modules", mod_id.value, "manifest.json")
            if mf_hp is not None and os.path.isfile(str(mf_hp)) and not is_symlink_or_reparse(str(mf_hp)):
                try:
                    mf = ins_read_manifest_file(mf_hp, expected_module_id=mod_id)
                except (OSError, ValueError, YscbError) as mf_exc:
                    reconcile_errors.append(f"manifest {mod_id}: {mf_exc}")
                else:
                    if mf is not None:
                        restored_mfs.append(mf)
                    elif strict_errors:
                        reconcile_errors.append(f"manifest {mod_id}: missing or unreadable manifest")
        if restored_mfs:
            try:
                _ = self._ensure_tier1_envs(tuple(restored_mfs), offline=True, cancel_token=None)
            except (OSError, YscbError) as env_exc:
                reconcile_errors.append(f"tier1 env restore: {env_exc}")
        if strict_errors and reconcile_errors:
            raise YscbError(
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
                f"Rollback failed to reconcile materialized modules: {'; '.join(reconcile_errors)}",
            )

    def _rollback_write_failure_quietly(
        self,
        snapshot_id: str,
        tx_guard: Optional[_InsTxWorkspaceGuard],
        mirror_journal: Optional[InsMirrorTxJournal] = None,
    ) -> None:
        """入id/guard->靜默還原->吞錯"""
        if mirror_journal is not None:
            try:
                mirror_journal.restore_on_failure()
            except (OSError, ValueError, YscbError):
                pass
        if tx_guard is None and not snapshot_id:
            return
        if tx_guard is not None and tx_guard.captured_areas == _TX_GUARD_AREAS:
            try:
                ins_restore_tx_workspace_guard(
                    self._host_dir,
                    self._yscb_root,
                    tx_guard,
                    self._next_tx_seq(),
                )
            except (OSError, ValueError, YscbError):
                pass
        else:
            snap_restored = False
            if snapshot_id:
                try:
                    self._snapshot_vault.restore_snapshot(snapshot_id)
                    snap_restored = True
                except (OSError, ValueError, YscbError):
                    snap_restored = False
            if tx_guard is not None:
                try:
                    ins_restore_tx_workspace_guard(
                        self._host_dir,
                        self._yscb_root,
                        tx_guard,
                        self._next_tx_seq(),
                        restore_host_cfg=(not snap_restored),
                    )
                except (OSError, ValueError, YscbError):
                    pass
        try:
            self._reconcile_materialized_modules_from_mirror()
        except (OSError, ValueError, YscbError):
            pass

    def _execute_planned_deployment(
        self,
        host_cfg: HostConfig,
        planned_items: Sequence[_InsPlannedPackage],
        explicit_requested_ids: frozenset[ModuleId],
        snapshot_id: str,
        *,
        force_materialize: bool,
        eff_offline: bool,
        cancel_token: Optional[CancellationToken],
        baseline_versions: Optional[Mapping[ModuleId, SemVer4]] = None,
        prune_unlisted_modules: bool = False,
        preserve_unchanged_installed_at: bool = False,
    ) -> DeploymentReport:
        """入items->建venv持租約->回DTO"""
        cur_versions: dict[ModuleId, SemVer4] = (
            dict(baseline_versions)
            if baseline_versions is not None
            else {m: r.version for m, r in host_cfg.installed_modules.items()}
        )
        planned_by_id: dict[ModuleId, _InsPlannedPackage] = {
            item.module_id: item for item in planned_items
        }
        final_versions: dict[ModuleId, SemVer4] = (
            {m: p.version for m, p in planned_by_id.items()}
            if prune_unlisted_modules
            else {
                **cur_versions,
                **{m: p.version for m, p in planned_by_id.items()},
            }
        )

        all_manifests: list[ModuleManifest] = []
        for mod_id in sorted(final_versions.keys(), key=_core_first_key):
            if mod_id in planned_by_id:
                all_manifests.append(planned_by_id[mod_id].manifest)
            else:
                existing_mf = self._read_installed_manifest(mod_id, final_versions[mod_id])
                if existing_mf is not None:
                    all_manifests.append(existing_mf)

        env_specs = self._ensure_tier1_envs(
            all_manifests,
            offline=eff_offline,
            cancel_token=cancel_token,
        )
        with self._hold_shared_env_leases(env_specs, offline=eff_offline, cancel_token=cancel_token):
            return self._commit_planned_deployment_under_env_leases(
                host_cfg=host_cfg,
                planned_items=planned_items,
                cur_versions=cur_versions,
                final_versions=final_versions,
                explicit_requested_ids=explicit_requested_ids,
                snapshot_id=snapshot_id,
                env_specs=env_specs,
                force_materialize=force_materialize,
                prune_unlisted_modules=prune_unlisted_modules,
                preserve_unchanged_installed_at=preserve_unchanged_installed_at,
                cancel_token=cancel_token,
            )

    @contextlib.contextmanager
    def _hold_shared_env_leases(
        self,
        env_specs: Mapping[ModuleId, EnvSpec],
        *,
        offline: bool = False,
        cancel_token: Optional[CancellationToken] = None,
    ) -> Iterator[None]:
        # Why: 按雜湊序持租約防venv回收死鎖
        """入specs->排序鎖租約->釋放"""
        held_locks: list[FileLock] = []
        unique_by_short: dict[str, EnvSpec] = {}
        unique_by_dirname: dict[str, EnvSpec] = {}
        for spec in env_specs.values():
            unique_by_short.setdefault(spec.env_hash.short(16), spec)
            unique_by_dirname.setdefault(spec.dirname, spec)
        wheel_dir = _resolve_wheel_cache_dir(self._yscb_root)
        try:
            for short_h in sorted(unique_by_short.keys()):
                spec = unique_by_short[short_h]
                fl = acquire_env_shared_lease(self._env_pool, spec.env_hash, blocking=True, timeout_sec=5.0)
                if fl is None:
                    raise YscbError(
                        ErrorCode.ILLEGAL_LOCK_REENTRANCY,
                        f"Timed out acquiring shared environment lease '{short_h}'.",
                    )
                held_locks.append(fl)
            for d_name in sorted(unique_by_dirname.keys()):
                spec = unique_by_dirname[d_name]
                if not self._env_pool.is_env_ready(spec):
                    _check_cancel(cancel_token)
                    self._env_pool.ensure_env(
                        spec,
                        offline=offline,
                        wheel_cache_dir=wheel_dir,
                        cancel_token=cancel_token,
                    )
            yield
        finally:
            for fl in reversed(held_locks):
                try:
                    fl.release()
                except OSError:
                    pass

    def _commit_planned_deployment_under_env_leases(
        self,
        *,
        host_cfg: HostConfig,
        planned_items: Sequence[_InsPlannedPackage],
        cur_versions: Mapping[ModuleId, SemVer4],
        final_versions: Mapping[ModuleId, SemVer4],
        explicit_requested_ids: frozenset[ModuleId],
        snapshot_id: str,
        env_specs: Mapping[ModuleId, EnvSpec],
        force_materialize: bool,
        prune_unlisted_modules: bool,
        cancel_token: Optional[CancellationToken],
        preserve_unchanged_installed_at: bool = False,
    ) -> DeploymentReport:
        """入items->物化存cfg->回DTO"""
        _check_cancel(cancel_token)
        transitions: list[UpgradeTransition] = []
        installed_out: dict[ModuleId, SemVer4] = {}
        onboarding: dict[ModuleId, tuple[str, ...]] = {}
        reconciled_list: list[ModuleId] = []
        updated_records: dict[ModuleId, InstalledModuleRecord] = (
            {} if prune_unlisted_modules else dict(host_cfg.installed_modules)
        )
        now_str = ins_utc_now_iso()

        for item in planned_items:
            _check_cancel(cancel_token)
            mod_id = item.module_id
            old_ver = cur_versions.get(mod_id)
            already_same = (
                old_ver is not None
                and old_ver == item.version
                and not item.version.is_build
                and self._is_module_healthy_on_disk(mod_id, item.version)
                and self._installed_manifest_matches_override(mod_id, item.version, item.release_record)
            )
            if force_materialize or not already_same:
                mat_mf = self._deployer.materialize_module(
                    mod_id,
                    item.zip_path,
                    release_override=item.release_record,
                )
            else:
                mat_mf = item.manifest

            installed_out[mod_id] = item.version
            if mat_mf.onboarding and (old_ver is None or old_ver != item.version or force_materialize):
                onboarding[mod_id] = mat_mf.onboarding
            if old_ver is None or old_ver != item.version or item.version.is_build:
                is_upg = old_ver is not None and item.version > old_ver
                transitions.append(
                    UpgradeTransition(
                        module_id=mod_id,
                        old_version=old_ver,
                        new_version=item.version,
                        is_upgrade=is_upg,
                    )
                )
            if mod_id not in explicit_requested_ids and (old_ver is None or old_ver != item.version):
                reconciled_list.append(mod_id)
            prev_rec = host_cfg.installed_modules.get(mod_id)
            keep_installed_at = (
                preserve_unchanged_installed_at
                and prev_rec is not None
                and prev_rec.version == item.version
                and prev_rec.provider == item.provider
                and not item.version.is_build
            )
            eff_installed_at = prev_rec.installed_at if (keep_installed_at and prev_rec is not None) else now_str
            updated_records[mod_id] = InstalledModuleRecord(
                version=item.version,
                installed_at=eff_installed_at,
                provider=item.provider,
            )

        removed_orphans: list[ModuleId] = []
        if prune_unlisted_modules:
            for disk_mod in self._list_materialized_module_ids():
                if disk_mod not in final_versions and disk_mod != _CORE_MODULE_ID:
                    self._deployer.remove_module(disk_mod, purge_level=PurgeLevel.NONE)
                    removed_orphans.append(disk_mod)

        self._config_store.save_host_config(
            HostConfig(
                yscb_root=host_cfg.yscb_root,
                default_provider=host_cfg.default_provider,
                installed_modules=updated_records,
            )
        )
        self._invalidate_update_check_cache()
        return DeploymentReport(
            installed=installed_out,
            removed=tuple(removed_orphans),
            transitions=tuple(transitions),
            env_specs=env_specs,
            snapshot_id=snapshot_id,
            reconciled_dependencies=tuple(reconciled_list),
            onboarding_hints=onboarding,
        )

    def _build_noop_report(self, host_cfg: HostConfig) -> DeploymentReport:
        """入HostConfig->載入已裝manifest組裝無異動DeploymentReport->回DeploymentReport"""
        cur_mfs = [
            mf
            for m, r in host_cfg.installed_modules.items()
            if (mf := self._read_installed_manifest(m, r.version)) is not None
        ]
        return DeploymentReport(
            installed={},
            removed=(),
            transitions=(),
            env_specs=ImmutableVenvPool.resolve_group_specs(cur_mfs),
            snapshot_id=None,
        )

    def install(
        self,
        requests: Sequence[PackageRequest],
        *,
        force: bool = False,
        ignore_sha256: bool = False,
        offline: bool = False,
        cancel_token: Optional[CancellationToken] = None,
    ) -> DeploymentReport:
        """入reqs->求解部署->失敗回滾"""
        req_tuple = require_typed_tuple(requests, PackageRequest, "requests")
        for req_item in req_tuple:
            ins_assert_not_reserved_module_id(req_item.module_id, label="OfflinePackageEngine.install module_id")
        require_pure_bool(force, "force")
        require_pure_bool(ignore_sha256, "ignore_sha256")
        require_pure_bool(offline, "offline")
        eff_offline = offline or is_public_env_truthy("YSCB_OFFLINE")
        _check_cancel(cancel_token)

        with self._engine_tx_lock(cancel_token):
            host_cfg = self._config_store.load_host_config()
            if not req_tuple:
                return self._build_noop_report(host_cfg)

            mirror_journal = InsMirrorTxJournal(self._yscb_root, self._next_tx_seq())
            snap_id = ""
            tx_guard: Optional[_InsTxWorkspaceGuard] = None
            try:
                provider_client = ProviderClient(
                    yscb_root=self._yscb_root,
                    host_dir=self._host_dir,
                    default_provider=host_cfg.default_provider,
                    offline=eff_offline,
                )
                cur_installed = {m: r.version for m, r in host_cfg.installed_modules.items()}
                prov_overrides: dict[ModuleId, str] = {}
                explicit_ids: set[ModuleId] = set()
                for req in req_tuple:
                    explicit_ids.add(req.module_id)
                    if req.provider_override is not None and req.provider_override.strip():
                        prov_overrides[req.module_id] = req.provider_override.strip()

                def _resolve_mod_provider(target_mod: ModuleId) -> str:
                    _check_cancel(cancel_token)
                    return (
                        prov_overrides.get(target_mod)
                        or (
                            host_cfg.installed_modules[target_mod].provider
                            if target_mod in host_cfg.installed_modules
                            else ""
                        )
                        or host_cfg.default_provider
                    )

                staged_items = self._solve_and_stage_constrained_plan(
                    req_tuple,
                    cur_installed,
                    provider_client,
                    _resolve_mod_provider,
                    same_major_only=False,
                    only_changed=False,
                    force_fetch=force,
                    ignore_sha256=ignore_sha256,
                    mirror_journal=mirror_journal,
                )

                ordered_items = sorted(
                    staged_items,
                    key=lambda it: (0 if it.module_id == _CORE_MODULE_ID else 1, staged_items.index(it)),
                )
                snap_id, tx_guard = self._begin_workspace_tx_protection("install")
                return self._execute_planned_deployment(
                    host_cfg,
                    ordered_items,
                    frozenset(explicit_ids),
                    snap_id,
                    force_materialize=force,
                    eff_offline=eff_offline,
                    cancel_token=cancel_token,
                )
            except BaseException:
                self._rollback_write_failure_quietly(snap_id, tx_guard, mirror_journal)
                raise
            finally:
                self._cleanup_tx_guard(tx_guard, mirror_journal)

    def update(
        self,
        modules: Sequence[ModuleId] = (),
        *,
        provider: Optional[str] = None,
        ignore_sha256: bool = False,
        offline: bool = False,
        cancel_token: Optional[CancellationToken] = None,
    ) -> DeploymentReport:
        """入ids->鎖主版部署->失敗回滾"""
        mod_tuple = require_typed_tuple(modules, ModuleId, "modules")
        for upd_mod in mod_tuple:
            ins_assert_not_reserved_module_id(upd_mod, label="OfflinePackageEngine.update module_id")
        if provider is not None:
            require_pure_str(provider, "provider")
        require_pure_bool(ignore_sha256, "ignore_sha256")
        require_pure_bool(offline, "offline")
        eff_offline = offline or is_public_env_truthy("YSCB_OFFLINE")
        _check_cancel(cancel_token)

        with self._engine_tx_lock(cancel_token):
            host_cfg = self._config_store.load_host_config()
            cur_installed = {m: r.version for m, r in host_cfg.installed_modules.items()}

            if mod_tuple:
                for target_m in mod_tuple:
                    if target_m not in cur_installed:
                        raise YscbError(
                            ErrorCode.DEPENDENCY_CONFLICT,
                            f"Cannot update module '{target_m}': module is not currently installed.",
                        )
                targets = sorted(set(mod_tuple), key=_core_first_key)
            else:
                targets = sorted(
                    (m for m, v in cur_installed.items() if not v.is_build),
                    key=_core_first_key,
                )

            if not targets:
                return self._build_noop_report(host_cfg)

            mirror_journal = InsMirrorTxJournal(self._yscb_root, self._next_tx_seq())
            snap_id = ""
            tx_guard: Optional[_InsTxWorkspaceGuard] = None
            try:
                prov_override = provider.strip() if (provider is not None and provider.strip()) else None
                provider_client = ProviderClient(
                    yscb_root=self._yscb_root,
                    host_dir=self._host_dir,
                    default_provider=prov_override or host_cfg.default_provider,
                    offline=eff_offline,
                )

                resolve_provider = _make_installed_provider_resolver(host_cfg, prov_override, cancel_token)
                reqs = [
                    PackageRequest(
                        module_id=m,
                        version_spec=None,
                        is_build=cur_installed[m].is_build,
                        provider_override=resolve_provider(m),
                    )
                    for m in targets
                ]

                staged_items = self._solve_and_stage_constrained_plan(
                    reqs,
                    cur_installed,
                    provider_client,
                    resolve_provider,
                    same_major_only=True,
                    only_changed=True,
                    force_fetch=False,
                    ignore_sha256=ignore_sha256,
                    mirror_journal=mirror_journal,
                )

                if not staged_items:
                    return self._build_noop_report(host_cfg)

                ordered_items = sorted(
                    staged_items,
                    key=lambda it: (0 if it.module_id == _CORE_MODULE_ID else 1, staged_items.index(it)),
                )
                snap_id, tx_guard = self._begin_workspace_tx_protection("update")
                return self._execute_planned_deployment(
                    host_cfg,
                    ordered_items,
                    frozenset(targets),
                    snap_id,
                    force_materialize=False,
                    eff_offline=eff_offline,
                    cancel_token=cancel_token,
                )
            except BaseException:
                self._rollback_write_failure_quietly(snap_id, tx_guard, mirror_journal)
                raise
            finally:
                self._cleanup_tx_guard(tx_guard, mirror_journal)

    def restore(
        self,
        *,
        provider: Optional[str] = None,
        force: bool = False,
        ignore_sha256: bool = False,
        offline: bool = False,
        cancel_token: Optional[CancellationToken] = None,
    ) -> DeploymentReport:
        """入flag->補位自癒部署->回滾"""
        if provider is not None:
            require_pure_str(provider, "provider")
        require_pure_bool(force, "force")
        require_pure_bool(ignore_sha256, "ignore_sha256")
        require_pure_bool(offline, "offline")
        eff_offline = offline or is_public_env_truthy("YSCB_OFFLINE")
        _check_cancel(cancel_token)

        with self._engine_tx_lock(cancel_token):
            host_cfg = self._config_store.load_host_config()
            disk_versions = self._read_materialized_disk_versions()
            if not host_cfg.installed_modules:
                orphan_mods = [
                    m for m in self._list_materialized_module_ids() if m != _CORE_MODULE_ID
                ]
                if not orphan_mods:
                    return DeploymentReport(
                        installed={},
                        removed=(),
                        transitions=(),
                        env_specs={},
                        snapshot_id=None,
                    )
                mj_empty = InsMirrorTxJournal(self._yscb_root, self._next_tx_seq())
                snap_empty, tx_guard_empty = self._begin_workspace_tx_protection("restore")
                try:
                    for orphan_m in orphan_mods:
                        self._deployer.remove_module(orphan_m, purge_level=PurgeLevel.NONE)
                    self._invalidate_update_check_cache()
                    return DeploymentReport(
                        installed={},
                        removed=tuple(orphan_mods),
                        transitions=(),
                        env_specs={},
                        snapshot_id=snap_empty,
                    )
                except BaseException:
                    self._rollback_write_failure_quietly(snap_empty, tx_guard_empty, mj_empty)
                    raise
                finally:
                    self._cleanup_tx_guard(tx_guard_empty, mj_empty)

            mirror_journal = InsMirrorTxJournal(self._yscb_root, self._next_tx_seq())
            snap_id = ""
            tx_guard: Optional[_InsTxWorkspaceGuard] = None
            try:
                prov_override = provider.strip() if (provider is not None and provider.strip()) else None
                provider_client = ProviderClient(
                    yscb_root=self._yscb_root,
                    host_dir=self._host_dir,
                    default_provider=prov_override or host_cfg.default_provider,
                    offline=eff_offline,
                )

                resolve_provider = _make_installed_provider_resolver(host_cfg, prov_override, cancel_token)
                staged_items: list[_InsPlannedPackage] = []
                restored_versions: dict[ModuleId, SemVer4] = {}
                ordered_ids = sorted(host_cfg.installed_modules.keys(), key=_core_first_key)

                for mod_id in ordered_ids:
                    eff_prov = resolve_provider(mod_id)
                    inst_rec = host_cfg.installed_modules[mod_id]
                    target_ver = inst_rec.version

                    has_local_mirror = self._mirror.has_package(mod_id, target_ver)
                    rel_rec = self._lookup_release_record(mod_id, target_ver, provider_client, eff_prov)

                    is_pruned_missing = (
                        not target_ver.is_build
                        and not has_local_mirror
                        and rel_rec is not None
                        and rel_rec.status == "pruned"
                    )
                    if is_pruned_missing:
                        fb = _select_same_triplet_active_fallback(
                            target_ver,
                            provider_client,
                            self._mirror,
                            mod_id,
                            eff_prov,
                        )
                        if fb is None:
                            raise YscbError(
                                ErrorCode.DEPENDENCY_CONFLICT,
                                f"Version '{mod_id}@{target_ver}' has been pruned upstream and no active same-triplet revision exists.",
                            )
                        target_ver, rel_rec = fb

                    try:
                        staged = self._stage_to_mirror(
                            mod_id,
                            target_ver,
                            rel_rec,
                            provider_client,
                            eff_prov,
                            force_fetch=force,
                            ignore_sha256=ignore_sha256,
                            mirror_journal=mirror_journal,
                        )
                    except YscbError as fetch_err:
                        can_try_pruned_fallback = (
                            not has_local_mirror
                            and not target_ver.is_build
                            and target_ver == inst_rec.version
                            and fetch_err.detail.code not in INS_NON_FALLBACK_ERROR_CODES
                        )
                        if not can_try_pruned_fallback:
                            raise
                        fb_retry = _select_same_triplet_active_fallback(
                            inst_rec.version,
                            provider_client,
                            self._mirror,
                            mod_id,
                            eff_prov,
                        )
                        if fb_retry is None or fb_retry[0] == target_ver:
                            raise
                        target_ver, rel_rec = fb_retry
                        staged = self._stage_to_mirror(
                            mod_id,
                            target_ver,
                            rel_rec,
                            provider_client,
                            eff_prov,
                            force_fetch=force,
                            ignore_sha256=ignore_sha256,
                            mirror_journal=mirror_journal,
                        )

                    staged_items.append(staged)
                    restored_versions[mod_id] = target_ver

                staged_items = self._reconcile_restore_closure(
                    staged_items,
                    restored_versions,
                    provider_client,
                    resolve_provider,
                    force_fetch=force,
                    ignore_sha256=ignore_sha256,
                    mirror_journal=mirror_journal,
                )

                ordered_items = sorted(
                    staged_items,
                    key=lambda it: (0 if it.module_id == _CORE_MODULE_ID else 1, staged_items.index(it)),
                )
                snap_id, tx_guard = self._begin_workspace_tx_protection("restore")
                return self._execute_planned_deployment(
                    host_cfg,
                    ordered_items,
                    frozenset(ordered_ids),
                    snap_id,
                    force_materialize=force,
                    eff_offline=eff_offline,
                    cancel_token=cancel_token,
                    baseline_versions=disk_versions,
                    prune_unlisted_modules=True,
                    preserve_unchanged_installed_at=True,
                )
            except BaseException:
                self._rollback_write_failure_quietly(snap_id, tx_guard, mirror_journal)
                raise
            finally:
                self._cleanup_tx_guard(tx_guard, mirror_journal)

    def validate_remove_targets(
        self,
        modules: Sequence[ModuleId],
        *,
        force: bool = False,
    ) -> tuple[ModuleId, ...]:
        """入ids->拒core驗相依->回tuple"""
        mod_tuple = require_typed_tuple(modules, ModuleId, "modules")
        for rm_mod in mod_tuple:
            ins_assert_not_reserved_module_id(rm_mod, label="OfflinePackageEngine.remove module_id")
        require_pure_bool(force, "force")
        if not mod_tuple:
            return ()

        deduped: list[ModuleId] = []
        for mod_id in mod_tuple:
            if mod_id == _CORE_MODULE_ID:
                raise YscbError(
                    ErrorCode.DEPENDENCY_CONFLICT,
                    "Core microkernel module 'core' cannot be removed.",
                )
            if mod_id not in deduped:
                deduped.append(mod_id)

        host_cfg = self._config_store.load_host_config()
        removing_set = set(deduped)
        if not force:
            for mod_id in deduped:
                if mod_id not in host_cfg.installed_modules:
                    raise YscbError(
                        ErrorCode.DEPENDENCY_CONFLICT,
                        f"Cannot remove '{mod_id}': module is not installed.",
                    )
            for rem_id, rem_rec in host_cfg.installed_modules.items():
                if rem_id in removing_set:
                    continue
                rem_mf = self._read_installed_manifest(rem_id, rem_rec.version)
                if rem_mf is None:
                    continue
                for dep_id in rem_mf.dependencies:
                    if dep_id in removing_set:
                        raise YscbError(
                            ErrorCode.DEPENDENCY_CONFLICT,
                            f"Cannot remove '{dep_id}': still required by installed module '{rem_id}@{rem_rec.version}'.",
                        )
        return tuple(deduped)

    def remove(
        self,
        modules: Sequence[ModuleId],
        *,
        purge_level: PurgeLevel = PurgeLevel.NONE,
        force: bool = False,
    ) -> DeploymentReport:
        """入ids/level->驗相依移除->回滾"""
        mod_tuple = require_typed_tuple(modules, ModuleId, "modules")
        for rm_mod in mod_tuple:
            ins_assert_not_reserved_module_id(rm_mod, label="OfflinePackageEngine.remove module_id")
        if not isinstance(purge_level, PurgeLevel):
            raise ValueError(f"purge_level must be PurgeLevel, got {purge_level!r}")
        require_pure_bool(force, "force")

        with self._engine_tx_lock():
            if not mod_tuple:
                return self._build_noop_report(self._config_store.load_host_config())

            deduped = list(self.validate_remove_targets(mod_tuple, force=force))
            host_cfg = self._config_store.load_host_config()
            removing_set = set(deduped)
            mirror_journal = InsMirrorTxJournal(self._yscb_root, self._next_tx_seq())
            snap_id, tx_guard = self._begin_workspace_tx_protection("remove")
            try:
                if purge_level in (PurgeLevel.CLEAN, PurgeLevel.PURGE) and tx_guard is not None:
                    for mod_id in deduped:
                        tx_guard.storage_local_backups[mod_id] = ins_capture_module_storage_local_backup(
                            self._yscb_root,
                            tx_guard.guard_dir,
                            mod_id,
                        )

                remaining_records = {
                    m: rec for m, rec in host_cfg.installed_modules.items() if m not in removing_set
                }
                rem_manifests = [
                    mf
                    for m, rec in remaining_records.items()
                    if (mf := self._read_installed_manifest(m, rec.version)) is not None
                ]
                removed_manifests = [
                    mf
                    for m in deduped
                    if (rec := host_cfg.installed_modules.get(m)) is not None
                    and (mf := self._read_installed_manifest(m, rec.version)) is not None
                ]
                affected_shared_groups = {
                    mf.venv_group
                    for mf in removed_manifests
                    if mf.venv_group is not None and bool(mf.pip_dependencies)
                }
                affected_manifests = tuple(
                    mf
                    for mf in rem_manifests
                    if mf.venv_group is not None
                    and mf.venv_group in affected_shared_groups
                    and bool(mf.pip_dependencies)
                )
                # Why: 僅移除顯式共享 venv_group 成員才會改變存活兄弟模組之合併雜湊；僅離線物化並租用受影響群組環境，避免無關模組破損環境阻斷 remove()。
                affected_env_specs = self._ensure_tier1_envs(
                    affected_manifests,
                    offline=True,
                    cancel_token=None,
                )
                with self._hold_shared_env_leases(affected_env_specs, offline=True, cancel_token=None):
                    for mod_id in deduped:
                        self._deployer.remove_module(mod_id, purge_level=purge_level)

                    self._config_store.save_host_config(
                        HostConfig(
                            yscb_root=host_cfg.yscb_root,
                            default_provider=host_cfg.default_provider,
                            installed_modules=remaining_records,
                        )
                    )
                self._invalidate_update_check_cache()
                return DeploymentReport(
                    installed={},
                    removed=tuple(deduped),
                    transitions=(),
                    env_specs=ImmutableVenvPool.resolve_group_specs(rem_manifests),
                    snapshot_id=snap_id,
                )
            except BaseException:
                self._rollback_write_failure_quietly(snap_id, tx_guard, mirror_journal)
                raise
            finally:
                self._cleanup_tx_guard(tx_guard, mirror_journal)

    def _materialize_desired_from_mirror_impl(
        self,
        *,
        offline: bool,
        deploy_configurable: bool,
        mirror_journal: Optional[InsMirrorTxJournal] = None,
    ) -> DeploymentReport:
        """入flag->驗鏡像物化->回DTO"""
        eff_offline = offline or is_public_env_truthy("YSCB_OFFLINE")
        host_cfg = self._config_store.load_host_config()
        provider_client = ProviderClient(
            yscb_root=self._yscb_root,
            host_dir=self._host_dir,
            default_provider=host_cfg.default_provider,
            offline=eff_offline,
        )

        desired_ids = set(host_cfg.installed_modules.keys())
        ordered_ids = sorted(desired_ids, key=_core_first_key)
        prepared: list[_InsPlannedPackage] = []
        for mod_id in ordered_ids:
            inst_rec = host_cfg.installed_modules[mod_id]
            ver = inst_rec.version
            eff_prov = inst_rec.provider or host_cfg.default_provider
            idx = self._mirror.load_index_cache(mod_id)
            rel_rec = idx.releases.get(str(ver)) if idx is not None else None
            if rel_rec is None and not ver.is_build and not eff_offline:
                rel_rec = self._lookup_release_record(mod_id, ver, provider_client, eff_prov)
            has_local_pkg = self._mirror.has_package(mod_id, ver)
            if not has_local_pkg:
                staged = self._stage_to_mirror(
                    mod_id,
                    ver,
                    rel_rec,
                    provider_client,
                    eff_prov,
                    force_fetch=False,
                    ignore_sha256=False,
                    mirror_journal=mirror_journal,
                )
                prepared.append(staged)
                continue
            mirror_zip = self._mirror.get_package_path(mod_id, ver)
            exp_sha = rel_rec.sha256 if (rel_rec is not None and rel_rec.sha256) else None
            if exp_sha is not None and not ver.is_build:
                accepted_hex = _ins_read_accepted_sha256_sidecar(mirror_zip, ver)
                if accepted_hex is not None:
                    exp_sha = accepted_hex
            ins_verify_zip_archive(
                mirror_zip,
                expected_sha256=exp_sha,
                ignore_sha256=(exp_sha is None or ver.is_build),
            )
            mf = ins_peek_zip_manifest(
                mirror_zip,
                expected_module_id=mod_id,
                expected_version=ver,
            )
            if ins_has_dependencies_override(rel_rec) and rel_rec is not None:
                mf = ins_override_manifest_dependencies(mf, rel_rec.dependencies)
            prepared.append(
                _InsPlannedPackage(
                    module_id=mod_id,
                    version=ver,
                    release_record=rel_rec,
                    provider=eff_prov,
                    zip_path=mirror_zip,
                    manifest=mf,
                )
            )

        env_specs = self._ensure_tier1_envs(
            [item.manifest for item in prepared],
            offline=eff_offline,
            cancel_token=None,
        )

        with self._hold_shared_env_leases(env_specs, offline=eff_offline, cancel_token=None):
            installed_map: dict[ModuleId, SemVer4] = {}
            for item in prepared:
                self._deployer.materialize_module(
                    item.module_id,
                    item.zip_path,
                    release_override=item.release_record,
                    deploy_configurable=deploy_configurable,
                )
                installed_map[item.module_id] = item.version

            removed_extra: list[ModuleId] = []
            for disk_mod in self._list_materialized_module_ids():
                if disk_mod not in desired_ids and disk_mod != _CORE_MODULE_ID:
                    self._deployer.remove_module(disk_mod, purge_level=PurgeLevel.NONE)
                    removed_extra.append(disk_mod)

            return DeploymentReport(
                installed=installed_map,
                removed=tuple(removed_extra),
                transitions=(),
                env_specs=env_specs,
                snapshot_id=None,
            )

    def reload_from_mirror(self, *, offline: bool = True) -> DeploymentReport:
        """入offline->持鎖重物化->回滾"""
        require_pure_bool(offline, "offline")
        with self._engine_tx_lock():
            tx_seq = self._next_tx_seq()
            rl_guard = ins_capture_tx_workspace_guard(self._host_dir, self._yscb_root, tx_seq)
            mirror_journal = InsMirrorTxJournal(self._yscb_root, tx_seq)
            try:
                return self._materialize_desired_from_mirror_impl(
                    offline=offline,
                    deploy_configurable=True,
                    mirror_journal=mirror_journal,
                )
            except BaseException:
                self._rollback_write_failure_quietly("", rl_guard, mirror_journal)
                raise
            finally:
                self._cleanup_tx_guard(rl_guard, mirror_journal)

    def rollback(self, snapshot_id: Optional[str] = None) -> DeploymentReport:
        """入snap_id->還原重物化->回DTO"""
        if snapshot_id is not None:
            require_pure_str(snapshot_id, "snapshot_id", non_empty=True)

        with self._engine_tx_lock():
            prev_installed: dict[ModuleId, SemVer4] = {}
            try:
                prev_cfg = self._config_store.load_host_config()
                prev_installed = {m: r.version for m, r in prev_cfg.installed_modules.items()}
            except (OSError, ValueError, YscbError):
                prev_installed = {}

            tx_seq = self._next_tx_seq()
            rb_guard = ins_capture_tx_workspace_guard(self._host_dir, self._yscb_root, tx_seq)
            rb_mirror_journal = InsMirrorTxJournal(self._yscb_root, tx_seq)
            try:
                restored_meta = self._snapshot_vault.restore_snapshot(snapshot_id)
                self._config_store.reload()
                host_cfg_hp = resolve_contained_subpath(self._host_dir, "yscb.config.json")
                if not os.path.lexists(str(host_cfg_hp)):
                    removed_pre_init: list[ModuleId] = []
                    for disk_mod in self._list_materialized_module_ids():
                        if disk_mod != _CORE_MODULE_ID:
                            self._deployer.remove_module(disk_mod, purge_level=PurgeLevel.NONE)
                            removed_pre_init.append(disk_mod)
                    removed_all = sorted(
                        (set(prev_installed.keys()) | set(removed_pre_init)) - {_CORE_MODULE_ID},
                        key=_core_first_key,
                    )
                    return DeploymentReport(
                        installed={},
                        removed=tuple(removed_all),
                        transitions=(),
                        env_specs={},
                        snapshot_id=restored_meta.snapshot_id,
                    )
                restored_cfg = self._config_store.load_host_config()

                desired_ids = set(restored_cfg.installed_modules.keys())
                reload_report = self._materialize_desired_from_mirror_impl(
                    offline=True,
                    deploy_configurable=False,
                    mirror_journal=rb_mirror_journal,
                )
                removed_ids = sorted(
                    (set(prev_installed.keys()) | set(reload_report.removed))
                    - desired_ids
                    - {_CORE_MODULE_ID},
                    key=_core_first_key,
                )
                transitions: list[UpgradeTransition] = []
                for mod_id in sorted(desired_ids, key=_core_first_key):
                    new_ver = restored_cfg.installed_modules[mod_id].version
                    old_ver = prev_installed.get(mod_id)
                    if old_ver != new_ver:
                        transitions.append(
                            UpgradeTransition(
                                module_id=mod_id,
                                old_version=old_ver,
                                new_version=new_ver,
                                is_upgrade=(old_ver is not None and new_ver > old_ver),
                            )
                        )

                self._invalidate_update_check_cache()
                return DeploymentReport(
                    installed=reload_report.installed,
                    removed=tuple(removed_ids),
                    transitions=tuple(transitions),
                    env_specs=reload_report.env_specs,
                    snapshot_id=restored_meta.snapshot_id,
                )
            except BaseException:
                self._rollback_write_failure_quietly("", rb_guard, rb_mirror_journal)
                raise
            finally:
                self._cleanup_tx_guard(rb_guard, rb_mirror_journal)
