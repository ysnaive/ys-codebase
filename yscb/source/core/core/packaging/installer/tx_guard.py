"""離線交易工作區備份守衛、鏡像預取日誌與孤兒暫存清理原語。

職責邊界：
- 負責：`_TX_GUARD_AREAS`、`_InsTxWorkspaceGuard`、`_InsMirrorTxJournal`、`MigrationRollbackHandle` 與無符號連結目錄快照／就地回滾還原原語。
- 不負責：高階安裝／升級／移除／回滾編排（歸屬 `engine.py`）。

並發與不變量：
- 由呼叫端 `OfflinePackageEngine` 持有交易鎖下呼叫；備份 `config.local` 與 `storage.local` 強制 `0o700/0o600` 權限，並於失敗路徑維持原子還原與暫存清理。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import time
from typing import Callable, Final, Mapping, Optional

from core.filesystem.fs import (
    IGNORED_FS_PREFIXES,
    MAX_JSON_FILE_BYTES,
    atomic_write_bytes,
    ensure_private_dir,
    has_symlink_raw_path,
    is_atomic_staging_filename,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    resolve_contained_subpath,
    silent_unlink,
    sync_tree_from_manifest,
    try_resolve_contained_subpath,
    walk_nonsymlink_dir_tree,
)
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.primitives import IS_WINDOWS, HostPath, ModuleId
from core.foundation.proc import is_process_alive
from core.packaging.installer.models import (
    INS_MAX_ZIP_ARCHIVE_BYTES,
    INS_RESERVED_NON_MODULE_IDS,
    ins_robust_rmtree,
)

_TX_GUARD_AREAS: Final[tuple[tuple[str, str], ...]] = (
    ("config", "config"),
    ("config_local", "config.local"),
    ("storage", "storage"),
)


@dataclass(frozen=True, slots=True)
class _InsTxWorkspaceGuard:
    """守衛DTO;凍結cfg與備份態"""

    guard_dir: HostPath
    had_host_cfg: bool
    host_cfg_bytes: Optional[bytes]
    had_host_local_cfg: bool
    host_local_cfg_bytes: Optional[bytes]
    area_present: Mapping[str, bool]
    captured_areas: tuple[tuple[str, str], ...] = _TX_GUARD_AREAS
    storage_local_backups: dict[ModuleId, bool] = field(default_factory=dict)


def _snapshot_existing_mirror_indices(yscb_root: HostPath) -> dict[HostPath, bytes]:
    """入root->讀鏡像idx->回dict"""
    captured: dict[HostPath, bytes] = {}
    mirror_root = try_resolve_contained_subpath(yscb_root, ".mirror")
    if mirror_root is None or not os.path.isdir(str(mirror_root)) or is_symlink_or_reparse(str(mirror_root)):
        return captured
    try:
        with os.scandir(str(mirror_root)) as it:
            entries = list(it)
    except OSError:
        return captured
    for ent in entries:
        if ent.name.startswith(".") or ent.name in INS_RESERVED_NON_MODULE_IDS or ent.is_symlink():
            continue
        if not ent.is_dir(follow_symlinks=False):
            continue
        idx_hp = try_resolve_contained_subpath(mirror_root, ent.name, "index.json")
        if idx_hp is None:
            continue
        try:
            raw_b = read_nofollow_regular_bytes(str(idx_hp), max_bytes=MAX_JSON_FILE_BYTES)
        except OSError:
            raw_b = None
        if raw_b is not None:
            captured[idx_hp] = raw_b
    return captured


class InsMirrorTxJournal:
    """鏡像日誌;記變更供回滾"""

    def __init__(self, yscb_root: HostPath, seq: int) -> None:
        """入root/seq->快照idx->init"""
        self._yscb_root = yscb_root
        self._seq = seq
        self._backup_dir: Optional[HostPath] = None
        self._overwritten: dict[HostPath, HostPath] = {}
        self._newly_created: set[HostPath] = set()
        self._overwritten_sidecars: dict[HostPath, bytes] = {}
        self._newly_created_sidecars: set[HostPath] = set()
        self._initial_indices: dict[HostPath, bytes] = _snapshot_existing_mirror_indices(yscb_root)
        self._item_seq = 0

    def record_sidecar_before_mutate(self, sidecar_hp: HostPath) -> None:
        """入path->備份或記新->回None"""
        if sidecar_hp in self._overwritten_sidecars or sidecar_hp in self._newly_created_sidecars:
            return
        raw_sc = str(sidecar_hp)
        if not os.path.lexists(raw_sc):
            self._newly_created_sidecars.add(sidecar_hp)
            return
        sc_bytes = read_nofollow_regular_bytes(raw_sc, max_bytes=4096)
        if sc_bytes is not None:
            self._overwritten_sidecars[sidecar_hp] = sc_bytes
        else:
            self._newly_created_sidecars.add(sidecar_hp)

    def record_before_fetch(self, mirror_zip: HostPath) -> None:
        """入Zip->備份舊檔->回None"""
        if mirror_zip.path.name.endswith(".zip"):
            ver_stem = mirror_zip.path.name[:-4]
            sc_cand = try_resolve_contained_subpath(HostPath(mirror_zip.path.parent), f".{ver_stem}.accepted_sha256")
            if sc_cand is not None:
                self.record_sidecar_before_mutate(sc_cand)
        if mirror_zip in self._overwritten or mirror_zip in self._newly_created:
            return
        raw_zip = str(mirror_zip)
        if not os.path.lexists(raw_zip):
            self._newly_created.add(mirror_zip)
            return
        orig_bytes = read_nofollow_regular_bytes(raw_zip, max_bytes=INS_MAX_ZIP_ARCHIVE_BYTES)
        if orig_bytes is None:
            return
        if self._backup_dir is None:
            temp_root = resolve_contained_subpath(self._yscb_root, ".temp")
            os.makedirs(str(temp_root), exist_ok=True)
            bak_dir = resolve_contained_subpath(temp_root, f"mirror_tx_{os.getpid()}_{self._seq}")
            if os.path.lexists(str(bak_dir)):
                ins_robust_rmtree(str(bak_dir))
            os.makedirs(str(bak_dir), exist_ok=False)
            self._backup_dir = bak_dir
        self._item_seq += 1
        bak_file = resolve_contained_subpath(self._backup_dir, f"orig_{self._item_seq}.zip")
        atomic_write_bytes(bak_file, orig_bytes)
        self._overwritten[mirror_zip] = bak_file

    def restore_on_failure(self) -> None:
        """入self->還原刪新->回None"""
        for sc_hp, sc_bytes in self._overwritten_sidecars.items():
            try:
                atomic_write_bytes(sc_hp, sc_bytes)
            except (OSError, YscbError):
                pass
        for created_sc in self._newly_created_sidecars:
            silent_unlink(created_sc)
        for target_zip, bak_file in self._overwritten.items():
            try:
                bak_bytes = read_nofollow_regular_bytes(str(bak_file), max_bytes=INS_MAX_ZIP_ARCHIVE_BYTES)
                if bak_bytes is not None:
                    atomic_write_bytes(target_zip, bak_bytes)
            except (OSError, YscbError):
                pass
        for created_zip in self._newly_created:
            try:
                silent_unlink(created_zip)
                parent_dir = str(created_zip.path.parent)
                if os.path.isdir(parent_dir) and not is_symlink_or_reparse(parent_dir) and not os.listdir(parent_dir):
                    os.rmdir(parent_dir)
            except OSError:
                pass
        for idx_hp, orig_idx_bytes in self._initial_indices.items():
            try:
                cur_idx_bytes = read_nofollow_regular_bytes(str(idx_hp), max_bytes=MAX_JSON_FILE_BYTES)
            except OSError:
                cur_idx_bytes = None
            if cur_idx_bytes != orig_idx_bytes:
                try:
                    atomic_write_bytes(idx_hp, orig_idx_bytes)
                except (OSError, YscbError):
                    pass
        mirror_root = try_resolve_contained_subpath(self._yscb_root, ".mirror")
        if mirror_root is not None and os.path.isdir(str(mirror_root)) and not is_symlink_or_reparse(str(mirror_root)):
            try:
                with os.scandir(str(mirror_root)) as it:
                    entries = list(it)
            except OSError:
                entries = []
            for ent in entries:
                if ent.name.startswith(".") or ent.name in INS_RESERVED_NON_MODULE_IDS or ent.is_symlink():
                    continue
                if not ent.is_dir(follow_symlinks=False):
                    continue
                cand_idx = try_resolve_contained_subpath(mirror_root, ent.name, "index.json")
                if cand_idx is not None and cand_idx not in self._initial_indices and os.path.lexists(str(cand_idx)):
                    silent_unlink(cand_idx)
                    mod_mirror_raw = str(cand_idx.path.parent)
                    try:
                        if os.path.isdir(mod_mirror_raw) and not is_symlink_or_reparse(mod_mirror_raw) and not os.listdir(mod_mirror_raw):
                            os.rmdir(mod_mirror_raw)
                    except OSError:
                        pass

    def cleanup(self) -> None:
        """入self->刪備份->回None"""
        if self._backup_dir is not None and os.path.lexists(str(self._backup_dir)):
            try:
                ins_robust_rmtree(str(self._backup_dir))
            except OSError:
                pass
        _remove_empty_temp_root(self._yscb_root)


def _extract_prefixed_temp_pid(entry_name: str, prefixes: tuple[str, ...], min_parts: int) -> Optional[int]:
    """入暫存項目名、前綴組與最少分段數 -> 解析倒數第二段十進位PID（無I/O） -> 回int或None。"""
    if not entry_name.startswith(prefixes):
        return None
    parts = entry_name.split("_")
    if len(parts) >= min_parts and parts[-2].isdigit() and len(parts[-2]) <= 10 and parts[-1].isdigit():
        return int(parts[-2])
    return None


def _sweep_orphan_tx_temp_dirs(yscb_root: HostPath) -> None:
    """入root->清死行程目->回None"""
    my_pid = os.getpid()
    raw_yscb = str(yscb_root)
    if os.path.isdir(raw_yscb) and not is_symlink_or_reparse(raw_yscb):
        try:
            with os.scandir(raw_yscb) as root_it:
                for r_ent in root_it:
                    st_pid = _extract_prefixed_temp_pid(r_ent.name, (".staging_txguard_", ".tmp_txprev_"), 5)
                    if st_pid is None or st_pid == my_pid or is_process_alive(st_pid):
                        continue
                    try:
                        ins_robust_rmtree(r_ent.path)
                    except OSError:
                        pass
        except OSError:
            pass
    temp_root = try_resolve_contained_subpath(yscb_root, ".temp")
    if temp_root is None or not os.path.isdir(str(temp_root)) or is_symlink_or_reparse(str(temp_root)):
        return
    try:
        with os.scandir(str(temp_root)) as it:
            entries = list(it)
    except OSError:
        return
    for ent in entries:
        owner_pid = _extract_prefixed_temp_pid(ent.name, ("tx_guard_", "mirror_tx_"), 4)
        if owner_pid is None or owner_pid == my_pid or is_process_alive(owner_pid):
            continue
        try:
            ins_robust_rmtree(ent.path)
        except OSError:
            pass


def _remove_empty_temp_root(yscb_root: HostPath) -> None:
    """入root->空根rmdir->吞錯"""
    temp_root = try_resolve_contained_subpath(yscb_root, ".temp")
    if temp_root is not None:
        raw_temp = str(temp_root)
        if os.path.isdir(raw_temp) and not is_symlink_or_reparse(raw_temp):
            try:
                os.rmdir(raw_temp)
            except OSError:
                pass


def _replace_dir_with_retry(src_raw: str, dst_raw: str) -> None:
    """入src/dst->退避replace->重拋"""
    last_exc: Optional[OSError] = None
    for attempt in range(5):
        try:
            os.replace(src_raw, dst_raw)
            return
        except OSError as exc:
            last_exc = exc
            if attempt < 4:
                time.sleep(0.015 * (attempt + 1))
    if last_exc is not None:
        raise last_exc


def _chmod_private_tx_dir(path_str: str) -> None:
    """入path->設0o700->防窺探"""
    if IS_WINDOWS:
        return
    try:
        os.chmod(path_str, 0o700)
    except OSError:
        pass


def _tighten_private_tree_permissions(root_str: str) -> None:
    """入root->設0o700/0o600->回None"""
    if IS_WINDOWS or not os.path.isdir(root_str):
        return
    _chmod_private_tx_dir(root_str)
    for cur_dir, entries in walk_nonsymlink_dir_tree(root_str):
        _chmod_private_tx_dir(cur_dir)
        for ent in entries:
            if ent.is_symlink() or is_symlink_or_reparse(ent.path):
                continue
            if ent.is_dir(follow_symlinks=False):
                _chmod_private_tx_dir(ent.path)
            elif ent.is_file(follow_symlinks=False):
                try:
                    os.chmod(ent.path, 0o600)
                except OSError:
                    pass


def ins_capture_tx_workspace_guard(
    host_dir: HostPath,
    yscb_root: HostPath,
    seq: int,
    *,
    local_only: bool = False,
) -> _InsTxWorkspaceGuard:
    """入dir->備份cfg與區->回守衛"""
    _sweep_orphan_tx_temp_dirs(yscb_root)
    temp_root = resolve_contained_subpath(yscb_root, ".temp")
    ensure_private_dir(temp_root)
    _chmod_private_tx_dir(str(temp_root))
    guard_dir = resolve_contained_subpath(temp_root, f"tx_guard_{os.getpid()}_{seq}")
    if os.path.lexists(str(guard_dir)):
        ins_robust_rmtree(str(guard_dir))
    os.makedirs(str(guard_dir), mode=0o700, exist_ok=False)
    ensure_private_dir(guard_dir)

    active_areas: tuple[tuple[str, str], ...] = (
        (("config_local", "config.local"),) if local_only else _TX_GUARD_AREAS
    )
    try:
        host_cfg_hp = resolve_contained_subpath(host_dir, "yscb.config.json")
        raw_host_cfg = str(host_cfg_hp)
        had_host = os.path.lexists(raw_host_cfg)
        host_bytes: Optional[bytes] = None
        if had_host:
            if is_symlink_or_reparse(raw_host_cfg) or has_symlink_raw_path(raw_host_cfg):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlinked yscb.config.json: '{host_cfg_hp}'")
            host_bytes = read_nofollow_regular_bytes(raw_host_cfg, max_bytes=MAX_JSON_FILE_BYTES)
            if host_bytes is None:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Unreadable yscb.config.json: '{host_cfg_hp}'")

        host_loc_hp = resolve_contained_subpath(host_dir, "yscb.config.local.json")
        raw_host_loc = str(host_loc_hp)
        had_host_loc = os.path.lexists(raw_host_loc)
        host_loc_bytes: Optional[bytes] = None
        if had_host_loc:
            if is_symlink_or_reparse(raw_host_loc) or has_symlink_raw_path(raw_host_loc):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlinked yscb.config.local.json: '{host_loc_hp}'")
            host_loc_bytes = read_nofollow_regular_bytes(raw_host_loc, max_bytes=MAX_JSON_FILE_BYTES)
            if host_loc_bytes is None:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Unreadable yscb.config.local.json: '{host_loc_hp}'")

        area_present: dict[str, bool] = {}
        for area_key, subdir_name in active_areas:
            live_hp = resolve_contained_subpath(yscb_root, subdir_name)
            raw_live = str(live_hp)
            if not os.path.lexists(raw_live):
                area_present[area_key] = False
                continue
            if is_symlink_or_reparse(raw_live) or has_symlink_raw_path(raw_live):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlinked workspace directory: '{live_hp}'")
            area_present[area_key] = True
            bak_area = resolve_contained_subpath(guard_dir, area_key)
            os.makedirs(str(bak_area), exist_ok=True)
            for cur_dir, entries in walk_nonsymlink_dir_tree(raw_live):
                rel_cur = os.path.relpath(cur_dir, raw_live)
                dir_parts = () if rel_cur in ("", ".") else tuple(Path(rel_cur).parts)
                dst_sub = resolve_contained_subpath(bak_area, *dir_parts) if dir_parts else bak_area
                os.makedirs(str(dst_sub), exist_ok=True)
                for ent in entries:
                    if ent.name.startswith(IGNORED_FS_PREFIXES) or is_atomic_staging_filename(ent.name):
                        continue
                    if ent.is_symlink() or is_symlink_or_reparse(ent.path):
                        raise YscbError(
                            ErrorCode.SECURITY_GATED,
                            f"Refusing symlink inside '{live_hp}': '{ent.path}'",
                        )
                    if ent.is_file(follow_symlinks=False):
                        f_bytes = read_nofollow_regular_bytes(ent.path)
                        if f_bytes is None:
                            if has_symlink_raw_path(ent.path):
                                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlinked file: '{ent.path}'")
                            raise YscbError(ErrorCode.CONFIG_INVALID, f"Unreadable regular file: '{ent.path}'")
                        dst_file_hp = resolve_contained_subpath(dst_sub, ent.name)
                        atomic_write_bytes(dst_file_hp, f_bytes, file_mode=0o600 if area_key == "config_local" else None)
            if area_key == "config_local":
                _tighten_private_tree_permissions(str(bak_area))
        return _InsTxWorkspaceGuard(
            guard_dir=guard_dir,
            had_host_cfg=had_host,
            host_cfg_bytes=host_bytes,
            had_host_local_cfg=had_host_loc,
            host_local_cfg_bytes=host_loc_bytes,
            area_present=area_present,
            captured_areas=active_areas,
        )
    except BaseException:
        if os.path.lexists(str(guard_dir)):
            try:
                ins_robust_rmtree(str(guard_dir))
            except OSError:
                pass
        _remove_empty_temp_root(yscb_root)
        raise


def _sync_guard_backup_in_place(
    live_hp: HostPath,
    bak_area: Optional[HostPath],
    *,
    private_mode: bool = False,
) -> None:
    """入live/bak->sync_tree->回None"""
    target_dirs: list[str] = []
    target_files: dict[str, bytes] = {}
    if bak_area is not None:
        if not os.path.isdir(str(bak_area)):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Missing rollback backup directory: '{bak_area}'",
            )
        raw_bak = str(bak_area)
        for cur_dir, entries in walk_nonsymlink_dir_tree(raw_bak):
            rel_cur = os.path.relpath(cur_dir, raw_bak)
            dir_parts = () if rel_cur in ("", ".") else tuple(Path(rel_cur).parts)
            if dir_parts:
                target_dirs.append("/".join(dir_parts))
            for ent in entries:
                if ent.is_file(follow_symlinks=False):
                    f_bytes = read_nofollow_regular_bytes(ent.path)
                    if f_bytes is None:
                        raise YscbError(
                            ErrorCode.CONFIG_INVALID,
                            f"Unreadable rollback backup file: '{ent.path}'",
                        )
                    target_files["/".join((*dir_parts, ent.name))] = f_bytes

    sync_tree_from_manifest(
        live_hp,
        target_files,
        dirs=target_dirs,
        exists=(bak_area is not None),
        private_mode=private_mode,
    )


def _restore_single_tx_guard_area(
    yscb_root: HostPath,
    guard: _InsTxWorkspaceGuard,
    area_key: str,
    subdir_name: str,
    seq: int,
) -> None:
    """入guard/key->還原單區->拋錯"""
    live_hp = resolve_contained_subpath(yscb_root, subdir_name)
    _restore_contained_dir_from_backup(
        yscb_root=yscb_root,
        live_hp=live_hp,
        bak_area=resolve_contained_subpath(guard.guard_dir, area_key) if guard.area_present.get(area_key, False) else None,
        tag=area_key,
        seq=seq,
        private_mode=(area_key == "config_local"),
    )


def _copy_private_tree_to_stage(bak_area: HostPath, stage_hp: HostPath) -> None:
    """入bak/stage->0o600複製->拋錯"""
    os.makedirs(str(stage_hp), exist_ok=True)
    _chmod_private_tx_dir(str(stage_hp))
    raw_bak = str(bak_area)
    for cur_dir, entries in walk_nonsymlink_dir_tree(raw_bak):
        rel_cur = os.path.relpath(cur_dir, raw_bak)
        dir_parts = () if rel_cur in ("", ".") else tuple(Path(rel_cur).parts)
        dst_dir_hp = resolve_contained_subpath(stage_hp, *dir_parts) if dir_parts else stage_hp
        os.makedirs(str(dst_dir_hp), exist_ok=True)
        _chmod_private_tx_dir(str(dst_dir_hp))
        for ent in entries:
            if ent.is_symlink() or is_symlink_or_reparse(ent.path):
                continue
            if ent.is_dir(follow_symlinks=False):
                sub_hp = resolve_contained_subpath(dst_dir_hp, ent.name)
                os.makedirs(str(sub_hp), exist_ok=True)
                _chmod_private_tx_dir(str(sub_hp))
            elif ent.is_file(follow_symlinks=False):
                f_bytes = read_nofollow_regular_bytes(ent.path)
                if f_bytes is None:
                    raise YscbError(
                        ErrorCode.PACKAGE_INTEGRITY_ERROR,
                        f"Unreadable private backup file during rollback staging: '{ent.path}'",
                    )
                atomic_write_bytes(resolve_contained_subpath(dst_dir_hp, ent.name), f_bytes, file_mode=0o600)


def _restore_contained_dir_from_backup(
    *,
    yscb_root: HostPath,
    live_hp: HostPath,
    bak_area: Optional[HostPath],
    tag: str,
    seq: int,
    private_mode: bool = False,
    private_parent: bool = False,
) -> None:
    """入live/bak->換目或同步->回滾"""
    raw_live = str(live_hp)
    stage_hp = resolve_contained_subpath(yscb_root, f".staging_txguard_{tag}_{os.getpid()}_{seq}")
    prev_hp = resolve_contained_subpath(yscb_root, f".tmp_txprev_{tag}_{os.getpid()}_{seq}")
    raw_stage = str(stage_hp)
    raw_prev = str(prev_hp)
    for residual in (raw_stage, raw_prev):
        if os.path.lexists(residual):
            ins_robust_rmtree(residual)
    moved_prev = False
    try:
        if bak_area is not None:
            if not os.path.isdir(str(bak_area)):
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Missing rollback backup directory: '{bak_area}'",
                )
            os.makedirs(str(live_hp.path.parent), exist_ok=True)
            if private_mode:
                _copy_private_tree_to_stage(bak_area, stage_hp)
            else:
                shutil.copytree(str(bak_area), raw_stage, symlinks=False)
            if private_mode:
                ensure_private_dir(stage_hp)
                _tighten_private_tree_permissions(raw_stage)
            if os.path.lexists(raw_live):
                if is_symlink_or_reparse(raw_live):
                    ins_robust_rmtree(raw_live)
                else:
                    try:
                        _replace_dir_with_retry(raw_live, raw_prev)
                        moved_prev = True
                    except OSError:
                        if not os.path.isdir(raw_live) or is_symlink_or_reparse(raw_live):
                            raise
                        _sync_guard_backup_in_place(live_hp, bak_area, private_mode=private_mode)
                        if private_mode:
                            _tighten_private_tree_permissions(raw_live)
                        return
            try:
                _replace_dir_with_retry(raw_stage, raw_live)
            except OSError:
                if moved_prev and os.path.lexists(raw_prev) and not os.path.lexists(raw_live):
                    try:
                        _replace_dir_with_retry(raw_prev, raw_live)
                    except OSError:
                        pass
                raise
            if private_mode:
                parent_hp = HostPath(live_hp.path.parent)
                if private_parent and parent_hp != yscb_root:
                    ensure_private_dir(parent_hp)
                ensure_private_dir(live_hp)
                _tighten_private_tree_permissions(raw_live)
        elif os.path.lexists(raw_live):
            if is_symlink_or_reparse(raw_live):
                ins_robust_rmtree(raw_live)
            else:
                try:
                    ins_robust_rmtree(raw_live)
                except OSError:
                    if not os.path.isdir(raw_live) or is_symlink_or_reparse(raw_live):
                        raise
                    _sync_guard_backup_in_place(live_hp, None)
    finally:
        for residual in (raw_stage, raw_prev):
            if os.path.lexists(residual):
                try:
                    ins_robust_rmtree(residual)
                except OSError:
                    pass


def _restore_storage_local_backups(
    yscb_root: HostPath,
    guard_dir: HostPath,
    backups: Mapping[ModuleId, bool],
    next_seq: Callable[[], int],
) -> Optional[BaseException]:
    """入雙根、備份表與序號產生器->逐一還原storage.local/<mod>並累積首錯->回首個例外或None"""
    first_err: Optional[BaseException] = None
    for mod_id, existed in backups.items():
        try:
            live_mod_hp = resolve_contained_subpath(yscb_root, "storage.local", mod_id.value)
            bak_mod_hp = (
                resolve_contained_subpath(guard_dir, "storage_local", mod_id.value)
                if existed
                else None
            )
            _restore_contained_dir_from_backup(
                yscb_root=yscb_root,
                live_hp=live_mod_hp,
                bak_area=bak_mod_hp,
                tag=f"stloc_{mod_id.value}",
                seq=next_seq(),
                private_mode=True,
                private_parent=True,
            )
        except BaseException as st_exc:
            if first_err is None:
                first_err = st_exc
    return first_err


def ins_restore_tx_workspace_guard(
    host_dir: HostPath,
    yscb_root: HostPath,
    guard: _InsTxWorkspaceGuard,
    seq: int,
    *,
    restore_host_cfg: bool = True,
) -> None:
    """入guard->還原各區cfg->重拋"""
    if not os.path.isdir(str(guard.guard_dir)):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Transaction workspace guard directory is missing: '{guard.guard_dir}'",
        )
    first_err: Optional[BaseException] = None
    for area_key, subdir_name in guard.captured_areas:
        try:
            _restore_single_tx_guard_area(yscb_root, guard, area_key, subdir_name, seq)
        except BaseException as area_exc:
            if first_err is None:
                first_err = area_exc

    st_err = _restore_storage_local_backups(
        yscb_root, guard.guard_dir, guard.storage_local_backups, lambda: seq
    )
    if first_err is None and st_err is not None:
        first_err = st_err

    if restore_host_cfg:
        try:
            host_cfg_hp = resolve_contained_subpath(host_dir, "yscb.config.json")
            if guard.had_host_cfg and guard.host_cfg_bytes is not None:
                atomic_write_bytes(host_cfg_hp, guard.host_cfg_bytes)
            elif not guard.had_host_cfg:
                silent_unlink(host_cfg_hp)
        except BaseException as cfg_exc:
            if first_err is None:
                first_err = cfg_exc

    try:
        host_loc_hp = resolve_contained_subpath(host_dir, "yscb.config.local.json")
        if guard.had_host_local_cfg and guard.host_local_cfg_bytes is not None:
            atomic_write_bytes(host_loc_hp, guard.host_local_cfg_bytes, file_mode=0o600)
        elif not guard.had_host_local_cfg:
            silent_unlink(host_loc_hp)
    except BaseException as loc_exc:
        if first_err is None:
            first_err = loc_exc

    if first_err is not None:
        raise first_err


def ins_capture_module_storage_local_backup(
    yscb_root: HostPath,
    guard_dir: HostPath,
    module_id: ModuleId,
) -> bool:
    """入id->0o600備份儲存->回bool"""
    live_mod_hp = resolve_contained_subpath(yscb_root, "storage.local", module_id.value)
    raw_live = str(live_mod_hp)
    if not os.path.lexists(raw_live):
        return False
    if is_symlink_or_reparse(raw_live) or has_symlink_raw_path(raw_live):
        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlinked storage.local directory: '{live_mod_hp}'")
    if not os.path.isdir(raw_live):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Expected directory at '{live_mod_hp}'")
    bak_mod_hp = resolve_contained_subpath(guard_dir, "storage_local", module_id.value)
    os.makedirs(str(bak_mod_hp), exist_ok=True)
    _chmod_private_tx_dir(str(bak_mod_hp.path.parent))
    _chmod_private_tx_dir(str(bak_mod_hp))
    for cur_dir, entries in walk_nonsymlink_dir_tree(raw_live):
        rel_cur = os.path.relpath(cur_dir, raw_live)
        dir_parts = () if rel_cur in ("", ".") else tuple(Path(rel_cur).parts)
        dst_sub = resolve_contained_subpath(bak_mod_hp, *dir_parts) if dir_parts else bak_mod_hp
        os.makedirs(str(dst_sub), exist_ok=True)
        _chmod_private_tx_dir(str(dst_sub))
        for ent in entries:
            if is_atomic_staging_filename(ent.name):
                continue
            if ent.is_symlink() or is_symlink_or_reparse(ent.path):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink inside '{live_mod_hp}': '{ent.path}'")
            if ent.is_file(follow_symlinks=False):
                f_bytes = read_nofollow_regular_bytes(ent.path)
                if f_bytes is None:
                    if has_symlink_raw_path(ent.path):
                        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlinked file: '{ent.path}'")
                    raise YscbError(ErrorCode.CONFIG_INVALID, f"Unreadable storage file: '{ent.path}'")
                dst_file_hp = resolve_contained_subpath(dst_sub, ent.name)
                atomic_write_bytes(dst_file_hp, f_bytes, file_mode=0o600)
    return True


class MigrationRollbackHandle:
    """遷移回滾柄;封裝快照還原閉包"""

    def __init__(
        self,
        *,
        snapshot_fn: Callable[[ModuleId], None],
        restore_fn: Callable[[], None],
    ) -> None:
        """入二fn->綁閉包->init"""
        self._snapshot_fn = snapshot_fn
        self._restore_fn = restore_fn

    def snapshot_module_storage_local(self, module_id: ModuleId) -> None:
        """入id->冪等備份->逾域拋錯"""
        if not isinstance(module_id, ModuleId):
            raise ValueError(f"snapshot_module_storage_local requires ModuleId, got {module_id!r}")
        self._snapshot_fn(module_id)

    def restore(self) -> None:
        """入self->還原工作區->拋錯"""
        self._restore_fn()

    def __call__(self) -> None:
        """入self->呼叫restore->回None"""
        self.restore()
