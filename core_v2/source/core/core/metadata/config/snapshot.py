"""職責：宿主檔、config/、storage/ 去重折疊快照、淘汰與原子回滾；排除 .config.local/ 等本機層。
信任：入參須無 symlink HostPath；.snapshots 載入還原前重驗路徑與 SHA-256 指紋。
並發與 I/O：嚴守 _guard RLock -> .vault.lock FileLock 順序，全程 nofollow。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import threading
import time
from typing import Final, Mapping, Optional
import uuid

from core.filesystem.fs import (
    IGNORED_FS_PREFIXES,
    FileLock,
    MAX_JSON_FILE_BYTES,
    assert_no_symlink_raw_path,
    atomic_write_bytes,
    atomic_write_json,
    has_symlink_raw_path,
    is_atomic_staging_filename,
    is_symlink_or_reparse,
    read_json_dict,
    read_nofollow_regular_bytes,
    resolve_contained_subpath,
    hash_nofollow_regular_sha256,
    silent_unlink,
    sync_tree_from_manifest,
    walk_nonsymlink_dir_tree,
)
from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary
from core.foundation.proc import is_process_alive
from core.foundation.primitives import (
    IS_WINDOWS,
    HostPath,
    JsonObject,
    JsonValue,
    MutableJsonObject,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    safe_real_to_float,
    is_valid_relative_segment,
    validate_relative_segment,
)

_CFG_SNAPSHOTS_DIRNAME: Final[str] = ".snapshots"
_CFG_SNAP_META_FILENAME: Final[str] = "snapshot.meta.json"
_CFG_HOST_CONFIG_FILENAME: Final[str] = "yscb.config.json"
_CFG_SNAP_ID_RE: Final[re.Pattern[str]] = re.compile(r"^snap_\d{8}T\d{12}Z_(\d+)$")
_CFG_SHA256_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$")
# Why: 僅備份 config/ 與 storage/，排除 0o600 .config.local/ 與快取。
_CFG_BACKUP_AREAS: Final[tuple[tuple[str, str], ...]] = (
    ("config", "config"),
    ("storage", "storage"),
)


@dataclass(frozen=True, slots=True)
class _CfgAreaCapture:
    """單區擷取凍結快照(frozen/slots)；含 exists、dirs 與 (rel_posix, sha256, bytes)。"""
    exists: bool
    dirs: tuple[str, ...]
    files: tuple[tuple[str, str, bytes], ...]


@dataclass(frozen=True, slots=True)
class _CfgLiveWorkspaceCapture:
    """工作區擷取凍結容器(frozen/slots)；含宿主檔 bytes/SHA-256、areas 與指紋。"""
    host_config_bytes: Optional[bytes]
    host_config_sha256: Optional[str]
    areas: Mapping[str, _CfgAreaCapture]
    state_fingerprint: str


@dataclass(frozen=True, slots=True)
class _CfgStoredSnapshotRecord:
    """磁碟快照凍結紀錄(frozen/slots)；含 SnapshotMeta、seq_num、snap_dir 與雜湊映射。"""
    meta: SnapshotMeta
    seq_num: int
    snap_dir: HostPath
    host_config_sha256: Optional[str]
    area_dirs: Mapping[str, tuple[str, ...]]
    area_files: Mapping[str, Mapping[str, str]]


@dataclass(frozen=True, slots=True)
class _CfgVerifiedAreaPayload:
    """通過 SHA-256 與指紋核驗之待還原凍結負載(frozen/slots)；含 dirs 與 bytes。"""
    exists: bool
    dirs: tuple[str, ...]
    files: tuple[tuple[str, bytes], ...]


def _cfg_snapshot_sort_key(rec: _CfgStoredSnapshotRecord) -> tuple[int, float, str]:
    """入 rec: _CfgStoredSnapshotRecord -> 取 (seq_num, epoch, id) 鍵(無I/O) -> 回升冪三元組。"""
    return (rec.seq_num, rec.meta.created_epoch_sec, rec.meta.snapshot_id)


def _cfg_require_vault_host_path(val: object, label: str) -> HostPath:
    """入 val, label -> 驗 HostPath 並經 lstat 拒 symlink -> 回 HostPath，違規拋 YscbError。"""
    if not isinstance(val, HostPath):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"{label} must be HostPath, got {val!r}")
    if has_symlink_raw_path(str(val)):
        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink {label}: {val}")
    return val


def _cfg_replace_dir_with_nt_retry(src_dir: str, dst_dir: str) -> None:
    """入 src_dir, dst_dir -> os.replace 原子更名，Windows 退避重試 8 次 -> 耗盡拋 OSError。"""
    if not IS_WINDOWS:
        os.replace(src_dir, dst_dir)
        return
    for attempt in range(8):
        try:
            os.replace(src_dir, dst_dir)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.015 * (attempt + 1))


def _cfg_unlink_host_file_strict(dest: HostPath) -> None:
    """入 dest: HostPath -> lstat 拒絕連結與目錄，清唯讀並支援 Windows 重試刪檔 -> 缺檔忽略，其餘失敗拋 YscbError。"""
    raw_dest = str(dest)
    if not os.path.lexists(raw_dest):
        return
    if is_symlink_or_reparse(raw_dest):
        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing to unlink symlinked host config: {dest}")
    try:
        st = os.lstat(raw_dest)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Failed stating host config '{dest}' before removal: {safe_exception_summary(exc)}",
        ) from exc
    if stat.S_ISLNK(st.st_mode):
        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing to unlink symlinked host config: {dest}")
    if stat.S_ISDIR(st.st_mode):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Expected regular host config file, found directory: {dest}")
    _cfg_chmod_writable_best_effort(raw_dest, is_dir=False)
    max_tries = 8 if IS_WINDOWS else 1
    for attempt in range(max_tries):
        try:
            os.unlink(raw_dest)
            return
        except FileNotFoundError:
            return
        except PermissionError as exc:
            if not IS_WINDOWS or attempt == max_tries - 1:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Failed removing host config '{dest}' during snapshot restore: {safe_exception_summary(exc)}",
                ) from exc
            _cfg_chmod_writable_best_effort(raw_dest, is_dir=False)
            time.sleep(0.015 * (attempt + 1))
        except OSError as exc:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Failed removing host config '{dest}' during snapshot restore: {safe_exception_summary(exc)}",
            ) from exc


def _cfg_chmod_writable_best_effort(raw_path: str, *, is_dir: bool) -> None:
    """入 raw_path, is_dir -> lstat 確認非連結後設 0o700/0o600 解唯讀 -> 回 None，失敗忽略。"""
    if not raw_path or is_symlink_or_reparse(raw_path):
        return
    try:
        st = os.lstat(raw_path)
        if stat.S_ISLNK(st.st_mode):
            return
        os.chmod(raw_path, 0o700 if is_dir else 0o600)
    except OSError:
        return


def _cfg_unlink_link_or_reparse(raw_path: str) -> None:
    """入 raw_path 連結或 Junction -> 先試 os.unlink，失敗退回 os.rmdir 拆掛載點 -> 回 None。"""
    try:
        os.unlink(raw_path)
        return
    except FileNotFoundError:
        return
    except OSError:
        try:
            os.rmdir(raw_path)
        except OSError:
            return


def _cfg_unlink_nofollow_retry(raw_path: str) -> None:
    """入 raw_path -> 連結拆本體，一般檔重試 6 次 os.unlink 並補權限退避 -> 回 None，失敗返回。"""
    if is_symlink_or_reparse(raw_path):
        _cfg_unlink_link_or_reparse(raw_path)
        return
    for attempt in range(6):
        try:
            os.unlink(raw_path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            _cfg_chmod_writable_best_effort(raw_path, is_dir=False)
            if attempt == 5:
                return
            if IS_WINDOWS:
                time.sleep(0.01 * (attempt + 1))
        except OSError:
            return


def _cfg_rmtree_nofollow_best_effort(root_dir: str) -> None:
    """入 root_dir -> 不跟隨連結，前序刪檔拆連結後逆序重試 os.rmdir -> 回 None，鎖定容錯。"""
    if not os.path.lexists(root_dir):
        return
    if is_symlink_or_reparse(root_dir):
        _cfg_unlink_link_or_reparse(root_dir)
        return
    try:
        st = os.lstat(root_dir)
    except OSError:
        return
    if not stat.S_ISDIR(st.st_mode):
        _cfg_unlink_nofollow_retry(root_dir)
        return

    dirs_postorder: list[str] = []
    stack: list[str] = [root_dir]
    while stack:
        cur = stack.pop()
        dirs_postorder.append(cur)
        _cfg_chmod_writable_best_effort(cur, is_dir=True)
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError:
            continue
        for ent in entries:
            if ent.is_symlink() or is_symlink_or_reparse(ent.path):
                _cfg_unlink_link_or_reparse(ent.path)
                continue
            try:
                if ent.is_dir(follow_symlinks=False):
                    stack.append(ent.path)
                else:
                    _cfg_unlink_nofollow_retry(ent.path)
            except OSError:
                _cfg_unlink_nofollow_retry(ent.path)

    for dir_path in reversed(dirs_postorder):
        for attempt in range(6):
            try:
                os.rmdir(dir_path)
                break
            except FileNotFoundError:
                break
            except PermissionError:
                _cfg_chmod_writable_best_effort(dir_path, is_dir=True)
                if IS_WINDOWS and attempt < 5:
                    time.sleep(0.01 * (attempt + 1))
                else:
                    break
            except OSError:
                break


def _cfg_capture_single_area(
    yscb_root: HostPath,
    subdir_name: str,
    *,
    include_bytes: bool = True,
) -> _CfgAreaCapture:
    """入 yscb_root, subdir_name, include_bytes -> 非連結讀檔或算雜湊 -> 回 _CfgAreaCapture 或拋錯。"""
    area_root = resolve_contained_subpath(yscb_root, subdir_name)
    raw_area = str(area_root)
    if not os.path.lexists(raw_area):
        return _CfgAreaCapture(exists=False, dirs=(), files=())
    if is_symlink_or_reparse(raw_area) or has_symlink_raw_path(raw_area):
        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlinked directory during snapshot: {area_root}")
    if not os.path.isdir(raw_area):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Expected directory at '{area_root}', found non-directory.")

    rel_dirs: list[str] = ["."]
    captured_files: list[tuple[str, str, bytes]] = []
    for cur_dir, entries in walk_nonsymlink_dir_tree(raw_area):
        rel_cur = os.path.relpath(cur_dir, raw_area)
        dir_parts = () if rel_cur in ("", ".") else tuple(Path(rel_cur).parts)
        if dir_parts:
            rel_dirs.append("/".join(dir_parts))
        for ent in entries:
            if ent.name.startswith(IGNORED_FS_PREFIXES) or is_atomic_staging_filename(ent.name):
                continue
            if ent.is_symlink() or is_symlink_or_reparse(ent.path):
                raise YscbError(
                    ErrorCode.SECURITY_GATED,
                    f"Refusing symlink inside '{area_root}': {ent.path}",
                )
            try:
                is_reg = ent.is_file(follow_symlinks=False)
            except OSError as exc:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Failed reading '{ent.path}' during snapshot: {safe_exception_summary(exc)}",
                ) from exc
            if not is_reg:
                continue
            if include_bytes:
                raw_bytes = read_nofollow_regular_bytes(ent.path)
                if raw_bytes is None:
                    if has_symlink_raw_path(ent.path):
                        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlinked file: {ent.path}")
                    raise YscbError(ErrorCode.CONFIG_INVALID, f"Failed reading regular file during snapshot: {ent.path}")
                digest = hashlib.sha256(raw_bytes).hexdigest()
            else:
                digest = hash_nofollow_regular_sha256(ent.path)
                if not digest:
                    if has_symlink_raw_path(ent.path):
                        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlinked file: {ent.path}")
                    raise YscbError(ErrorCode.CONFIG_INVALID, f"Failed hashing regular file during snapshot: {ent.path}")
                raw_bytes = b""
            rel_posix = "/".join((*dir_parts, ent.name))
            captured_files.append((rel_posix, digest, raw_bytes))

    rel_dirs.sort()
    captured_files.sort(key=lambda item: item[0])
    return _CfgAreaCapture(
        exists=True,
        dirs=tuple(rel_dirs),
        files=tuple(captured_files),
    )


def _cfg_compute_state_fingerprint(
    host_sha256: Optional[str],
    areas: Mapping[str, _CfgAreaCapture],
) -> str:
    """入 host_sha256, areas -> 序列化鍵排序緊湊 JSON 算 SHA-256(無I/O) -> 回 64 位 hex 指紋。"""
    manifest_doc: MutableJsonObject = {
        "host_config": host_sha256,
        "areas": {
            area_key: {
                "exists": area_cap.exists,
                "dirs": list(area_cap.dirs),
                "files": [[rel_p, sha] for rel_p, sha, _data in area_cap.files],
            }
            for area_key, _subdir in _CFG_BACKUP_AREAS
            for area_cap in (areas[area_key],)
        },
    }
    wire = json.dumps(
        manifest_doc,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(wire).hexdigest()


def _cfg_capture_live_workspace(
    host_dir: HostPath,
    yscb_root: HostPath,
    *,
    include_bytes: bool = True,
) -> _CfgLiveWorkspaceCapture:
    """入雙根與 include_bytes -> nofollow 讀宿主與雙區算指紋 -> 回 _CfgLiveWorkspaceCapture 或拋錯。"""
    host_cfg_path = resolve_contained_subpath(host_dir, _CFG_HOST_CONFIG_FILENAME)
    raw_host_cfg = str(host_cfg_path)
    host_bytes: Optional[bytes] = None
    host_sha: Optional[str] = None
    if os.path.lexists(raw_host_cfg):
        if include_bytes:
            host_bytes = read_nofollow_regular_bytes(raw_host_cfg, max_bytes=MAX_JSON_FILE_BYTES)
            if host_bytes is None:
                if has_symlink_raw_path(raw_host_cfg):
                    raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlinked {_CFG_HOST_CONFIG_FILENAME}")
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Unreadable {_CFG_HOST_CONFIG_FILENAME}: {host_cfg_path}")
            host_sha = hashlib.sha256(host_bytes).hexdigest()
        else:
            if has_symlink_raw_path(raw_host_cfg):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlinked {_CFG_HOST_CONFIG_FILENAME}")
            try:
                st_host = os.lstat(raw_host_cfg)
            except OSError as exc:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Unreadable {_CFG_HOST_CONFIG_FILENAME}: {host_cfg_path}") from exc
            if not stat.S_ISREG(st_host.st_mode) or st_host.st_size > MAX_JSON_FILE_BYTES:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Unreadable {_CFG_HOST_CONFIG_FILENAME}: {host_cfg_path}")
            streamed_sha = hash_nofollow_regular_sha256(raw_host_cfg, expected_stat=st_host)
            if not streamed_sha:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Unreadable {_CFG_HOST_CONFIG_FILENAME}: {host_cfg_path}")
            host_sha = streamed_sha

    areas: dict[str, _CfgAreaCapture] = {}
    for area_key, subdir_name in _CFG_BACKUP_AREAS:
        areas[area_key] = _cfg_capture_single_area(yscb_root, subdir_name, include_bytes=include_bytes)

    fp = _cfg_compute_state_fingerprint(host_sha, areas)
    return _CfgLiveWorkspaceCapture(
        host_config_bytes=host_bytes,
        host_config_sha256=host_sha,
        areas=areas,
        state_fingerprint=fp,
    )


def _cfg_validate_rel_posix_path(raw_rel: object, *, allow_dot: bool) -> Optional[str]:
    """入 raw_rel, allow_dot -> 驗純 str 與安全相對段(無I/O) -> 合法回正規化路徑，否則回 None。"""
    if type(raw_rel) is not str or not raw_rel:
        return None
    if allow_dot and raw_rel == ".":
        return "."
    if "\\" in raw_rel or raw_rel.startswith("/") or raw_rel.endswith("/"):
        return None
    segs = raw_rel.split("/")
    if not segs or any(not s for s in segs):
        return None
    for seg in segs:
        if not is_valid_relative_segment(seg):
            return None
    return "/".join(segs)


def _cfg_parse_stored_snapshot(snap_dir: HostPath, expected_id: str) -> Optional[_CfgStoredSnapshotRecord]:
    """入 snap_dir, expected_id -> 驗命名、讀 meta 並重算比對指紋 -> 有效回紀錄，損毀回 None。"""
    m_id = _CFG_SNAP_ID_RE.fullmatch(expected_id)
    if m_id is None:
        return None
    seq_num = int(m_id.group(1))
    doc = read_json_dict(snap_dir, _CFG_SNAP_META_FILENAME)
    if doc is None or doc.get("schema_version") != 2:
        return None
    snap_id = doc.get("snapshot_id")
    created_utc = doc.get("created_at_utc")
    created_ep = doc.get("created_epoch_sec")
    tag = doc.get("tag")
    state_fp = doc.get("state_fingerprint")
    host_sha = doc.get("host_config_sha256")
    raw_dirs = doc.get("dirs")
    raw_entries = doc.get("entries")
    if (
        snap_id != expected_id
        or type(created_utc) is not str
        or type(tag) is not str
        or type(state_fp) is not str
        or _CFG_SHA256_RE.fullmatch(state_fp) is None
        or type(created_ep) not in (int, float)
        or not isinstance(raw_dirs, Mapping)
        or not isinstance(raw_entries, Mapping)
    ):
        return None
    if host_sha is not None and (type(host_sha) is not str or _CFG_SHA256_RE.fullmatch(host_sha) is None):
        return None

    parsed_dirs: dict[str, tuple[str, ...]] = {}
    parsed_files: dict[str, Mapping[str, str]] = {}
    rebuilt_areas: dict[str, _CfgAreaCapture] = {}
    for area_key, _subdir in _CFG_BACKUP_AREAS:
        d_list = raw_dirs.get(area_key)
        f_map = raw_entries.get(area_key)
        if not isinstance(d_list, list) or not isinstance(f_map, Mapping):
            return None
        clean_d: list[str] = []
        for item in d_list:
            norm_d = _cfg_validate_rel_posix_path(item, allow_dot=True)
            if norm_d is None:
                return None
            clean_d.append(norm_d)
        clean_f: dict[str, str] = {}
        for rk, rv in f_map.items():
            norm_f = _cfg_validate_rel_posix_path(rk, allow_dot=False)
            if norm_f is None or type(rv) is not str or _CFG_SHA256_RE.fullmatch(rv) is None:
                return None
            clean_f[norm_f] = rv
        sorted_d = tuple(sorted(clean_d))
        parsed_dirs[area_key] = sorted_d
        parsed_files[area_key] = clean_f
        area_payload_hp = resolve_contained_subpath(snap_dir, "payload", area_key)
        raw_area_payload = str(area_payload_hp)
        area_exists_on_disk = os.path.isdir(raw_area_payload) and not is_symlink_or_reparse(raw_area_payload)
        if (sorted_d or clean_f) and not area_exists_on_disk:
            return None
        rebuilt_areas[area_key] = _CfgAreaCapture(
            exists=area_exists_on_disk,
            dirs=sorted_d,
            files=tuple((k, clean_f[k], b"") for k in sorted(clean_f)),
        )

    if _cfg_compute_state_fingerprint(host_sha, rebuilt_areas) != state_fp:
        return None

    try:
        meta = SnapshotMeta(
            snapshot_id=expected_id,
            created_at_utc=created_utc,
            created_epoch_sec=float(created_ep),
            tag=tag,
            state_fingerprint=state_fp,
            reused=False,
        )
    except YscbError:
        return None

    return _CfgStoredSnapshotRecord(
        meta=meta,
        seq_num=seq_num,
        snap_dir=snap_dir,
        host_config_sha256=host_sha,
        area_dirs=parsed_dirs,
        area_files=parsed_files,
    )


def _cfg_scan_stored_snapshots(yscb_root: HostPath) -> list[_CfgStoredSnapshotRecord]:
    """入 yscb_root -> 掃 .snapshots 子目錄解析有效紀錄並排序 -> 回 list 或拋 CONFIG_INVALID。"""
    snaps_root = resolve_contained_subpath(yscb_root, _CFG_SNAPSHOTS_DIRNAME)
    raw_root = str(snaps_root)
    if not os.path.lexists(raw_root):
        return []
    if is_symlink_or_reparse(raw_root) or not os.path.isdir(raw_root):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid .snapshots root: {snaps_root}")
    records: list[_CfgStoredSnapshotRecord] = []
    try:
        with os.scandir(raw_root) as it:
            entries = list(it)
    except OSError as exc:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Failed scanning '{snaps_root}': {safe_exception_summary(exc)}",
        ) from exc
    for ent in entries:
        if ent.name.startswith(".") or ent.is_symlink() or is_symlink_or_reparse(ent.path):
            continue
        try:
            if not ent.is_dir(follow_symlinks=False):
                continue
            child_hp = resolve_contained_subpath(snaps_root, ent.name)
        except (OSError, ValueError, YscbError):
            continue
        rec = _cfg_parse_stored_snapshot(child_hp, ent.name)
        if rec is not None:
            records.append(rec)
    records.sort(key=_cfg_snapshot_sort_key)
    return records


def _cfg_materialize_area_tree(
    area_root: HostPath,
    dirs: tuple[str, ...],
    files: tuple[tuple[str, bytes], ...],
) -> None:
    """入已驗證 area_root、相對目錄與檔案位元組序列 -> 建構目錄骨架並以 atomic_write_bytes 寫入全數檔案。"""
    os.makedirs(str(area_root), exist_ok=True)
    for rel_dir in dirs:
        if rel_dir != ".":
            sub_hp = resolve_contained_subpath(area_root, *rel_dir.split("/"))
            os.makedirs(str(sub_hp), exist_ok=True)
    for rel_posix, f_bytes in files:
        f_hp = resolve_contained_subpath(area_root, *rel_posix.split("/"))
        atomic_write_bytes(f_hp, f_bytes)


def _cfg_write_snapshot_staging(
    staging_dir: HostPath,
    snap_id: str,
    created_utc: str,
    created_epoch: float,
    tag: str,
    capture: _CfgLiveWorkspaceCapture,
) -> None:
    """入 staging_dir, 元資訊, capture -> 驗無連結建目錄，原子寫宿主、各區與 meta JSON -> 失敗拋錯。"""
    raw_staging = str(staging_dir)
    assert_no_symlink_raw_path(raw_staging)
    os.makedirs(raw_staging, exist_ok=False)

    if capture.host_config_bytes is not None:
        host_dst = resolve_contained_subpath(staging_dir, "payload", "host", _CFG_HOST_CONFIG_FILENAME)
        atomic_write_bytes(host_dst, capture.host_config_bytes)

    dirs_json: MutableJsonObject = {}
    entries_json: MutableJsonObject = {}
    for area_key, _subdir in _CFG_BACKUP_AREAS:
        area_cap = capture.areas[area_key]
        dirs_list: list[JsonValue] = list(area_cap.dirs)
        files_map: MutableJsonObject = {rel_posix: sha_hex for rel_posix, sha_hex, _fb in area_cap.files}
        if area_cap.exists:
            area_payload_root = resolve_contained_subpath(staging_dir, "payload", area_key)
            _cfg_materialize_area_tree(
                area_payload_root,
                area_cap.dirs,
                tuple((rel_posix, file_bytes) for rel_posix, _sha, file_bytes in area_cap.files),
            )
        dirs_json[area_key] = dirs_list
        entries_json[area_key] = files_map

    meta_doc: JsonObject = {
        "schema_version": 2,
        "snapshot_id": snap_id,
        "created_at_utc": created_utc,
        "created_epoch_sec": created_epoch,
        "tag": tag,
        "state_fingerprint": capture.state_fingerprint,
        "host_config_sha256": capture.host_config_sha256,
        "dirs": dirs_json,
        "entries": entries_json,
    }
    meta_dst = resolve_contained_subpath(staging_dir, _CFG_SNAP_META_FILENAME)
    # Why: meta JSON 最後原子落盤充當提交標記。
    atomic_write_json(meta_dst, meta_doc)


def _cfg_verify_and_load_snapshot_payload(
    rec: _CfgStoredSnapshotRecord,
) -> tuple[Optional[bytes], Mapping[str, _CfgVerifiedAreaPayload]]:
    """入 rec -> nofollow 讀檔驗 SHA-256 與總指紋 -> 回 (host_bytes, areas) 或拋 CONFIG_INVALID。"""
    host_bytes: Optional[bytes] = None
    if rec.host_config_sha256 is not None:
        host_src = resolve_contained_subpath(rec.snap_dir, "payload", "host", _CFG_HOST_CONFIG_FILENAME)
        try:
            host_bytes = read_nofollow_regular_bytes(str(host_src), max_bytes=MAX_JSON_FILE_BYTES)
        except OSError:
            host_bytes = None
        if host_bytes is None or hashlib.sha256(host_bytes).hexdigest() != rec.host_config_sha256:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Snapshot '{rec.meta.snapshot_id}' failed integrity check for {_CFG_HOST_CONFIG_FILENAME}.",
            )

    verified_areas: dict[str, _CfgVerifiedAreaPayload] = {}
    for area_key, _subdir in _CFG_BACKUP_AREAS:
        d_tup = rec.area_dirs[area_key]
        f_map = rec.area_files[area_key]
        area_src_root = resolve_contained_subpath(rec.snap_dir, "payload", area_key)
        exists_flag = (os.path.isdir(str(area_src_root)) and not is_symlink_or_reparse(str(area_src_root))) or bool(d_tup or f_map)
        loaded_files: list[tuple[str, bytes]] = []
        if exists_flag:
            for rel_posix, exp_sha in sorted(f_map.items()):
                f_src = resolve_contained_subpath(area_src_root, *rel_posix.split("/"))
                try:
                    f_bytes = read_nofollow_regular_bytes(str(f_src))
                except OSError:
                    f_bytes = None
                if f_bytes is None or hashlib.sha256(f_bytes).hexdigest() != exp_sha:
                    raise YscbError(
                        ErrorCode.CONFIG_INVALID,
                        f"Snapshot '{rec.meta.snapshot_id}' failed integrity check for '{area_key}/{rel_posix}'.",
                    )
                loaded_files.append((rel_posix, f_bytes))
        verified_areas[area_key] = _CfgVerifiedAreaPayload(
            exists=exists_flag,
            dirs=d_tup,
            files=tuple(loaded_files),
        )
    recomputed_areas = {
        area_key: _CfgAreaCapture(
            exists=vp.exists,
            dirs=vp.dirs,
            files=tuple((rel_p, rec.area_files[area_key][rel_p], b"") for rel_p, _fb in vp.files),
        )
        for area_key, vp in verified_areas.items()
    }
    if _cfg_compute_state_fingerprint(rec.host_config_sha256, recomputed_areas) != rec.meta.state_fingerprint:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Snapshot '{rec.meta.snapshot_id}' failed state_fingerprint integrity check.",
        )
    return (host_bytes, verified_areas)


def _cfg_materialize_restore_staging_dir(
    staging_dir: HostPath,
    payload: _CfgVerifiedAreaPayload,
) -> None:
    """入 staging_dir, payload -> 驗無連結建目錄骨架並 atomic_write_bytes 寫全數檔案 -> 失敗拋錯。"""
    raw_staging = str(staging_dir)
    assert_no_symlink_raw_path(raw_staging)
    os.makedirs(raw_staging, exist_ok=False)
    _cfg_materialize_area_tree(staging_dir, payload.dirs, payload.files)


def _cfg_sync_area_in_place(
    live_hp: HostPath,
    payload: _CfgVerifiedAreaPayload,
) -> None:
    """入 live_hp, payload -> sync_tree_from_manifest(private_mode=False) 就地對齊目錄檔案 -> 失敗拋錯。"""
    sync_tree_from_manifest(
        live_hp,
        dict(payload.files),
        dirs=payload.dirs,
        exists=payload.exists,
        private_mode=False,
    )


def _cfg_extract_temp_owner_pid(entry_name: str) -> Optional[int]:
    """入 entry_name: str -> 取底線切分倒數第二段純數字(<=10位)為 PID(無I/O) -> 回 int 或 None。"""
    tokens = entry_name.split("_")
    if len(tokens) >= 3 and tokens[-2].isdigit() and len(tokens[-2]) <= 10:
        return int(tokens[-2])
    return None


def _cfg_sweep_orphan_restore_temps(yscb_root: HostPath) -> None:
    """入 yscb_root -> 掃還原暫存，確認 PID 非自身且已死後 nofollow 清除（.tmp_prev_* 僅於對應現行目錄已存在時始刪除，防毀損唯一倖存備份）-> 回 None，失敗忽略。"""
    raw_root = str(yscb_root)
    if not os.path.isdir(raw_root) or is_symlink_or_reparse(raw_root):
        return
    my_pid = os.getpid()
    area_subdirs = dict(_CFG_BACKUP_AREAS)
    try:
        with os.scandir(raw_root) as it:
            for ent in it:
                if not ent.name.startswith((".staging_restore_", ".tmp_prev_")):
                    continue
                owner_pid = _cfg_extract_temp_owner_pid(ent.name)
                if owner_pid is None or owner_pid == my_pid or is_process_alive(owner_pid):
                    continue
                if ent.name.startswith(".tmp_prev_"):
                    # Why: 若崩潰或回滾失敗致現行目錄遺失，.tmp_prev_<area>_* 為唯一殘存資料副本，未確認現行目錄存在前絕不刪除。
                    suffix = ent.name[len(".tmp_prev_") :]
                    parts = suffix.rsplit("_", 2)
                    if len(parts) != 3:
                        continue
                    live_subdir = area_subdirs.get(parts[0])
                    if live_subdir is None:
                        continue
                    live_dir_raw = os.path.join(raw_root, live_subdir)
                    if not os.path.isdir(live_dir_raw) or is_symlink_or_reparse(live_dir_raw):
                        continue
                _cfg_rmtree_nofollow_best_effort(ent.path)
    except OSError:
        pass


def _cfg_execute_atomic_restore_swap(
    host_dir: HostPath,
    yscb_root: HostPath,
    host_bytes: Optional[bytes],
    areas: Mapping[str, _CfgVerifiedAreaPayload],
) -> None:
    """入雙根與負載 -> 物化置換現行區(鎖檔就地同步)並寫宿主檔，失敗逆序回滾 -> 異常拋 YscbError。"""
    nonce = f"{os.getpid()}_{uuid.uuid4().hex[:10]}"
    os.makedirs(str(yscb_root), exist_ok=True)
    os.makedirs(str(host_dir), exist_ok=True)

    host_cfg_dest = resolve_contained_subpath(host_dir, _CFG_HOST_CONFIG_FILENAME)
    raw_host_dest = str(host_cfg_dest)
    had_prev_host = os.path.lexists(raw_host_dest)
    prev_host_bytes: Optional[bytes] = None
    if had_prev_host:
        try:
            prev_host_bytes = read_nofollow_regular_bytes(raw_host_dest, max_bytes=MAX_JSON_FILE_BYTES)
        except OSError as exc:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Cannot read existing {_CFG_HOST_CONFIG_FILENAME} prior to snapshot restore: {safe_exception_summary(exc)}",
            ) from exc
        if prev_host_bytes is None:
            if has_symlink_raw_path(raw_host_dest) or is_symlink_or_reparse(raw_host_dest):
                raise YscbError(
                    ErrorCode.SECURITY_GATED,
                    f"Refusing symlinked {_CFG_HOST_CONFIG_FILENAME} during snapshot restore.",
                )
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Existing {_CFG_HOST_CONFIG_FILENAME} is non-regular or exceeds size limit.",
            )

    staged_paths: dict[str, HostPath] = {}
    backup_paths: dict[str, HostPath] = {}
    displaced_live: list[tuple[HostPath, HostPath]] = []
    placed_live: list[HostPath] = []
    inplace_backups: list[tuple[HostPath, _CfgVerifiedAreaPayload]] = []
    host_mutated = False
    commit_ok = False

    try:
        for area_key, _subdir_name in _CFG_BACKUP_AREAS:
            area_payload = areas[area_key]
            if area_payload.exists:
                stg_hp = resolve_contained_subpath(
                    yscb_root,
                    f".staging_restore_{area_key}_{nonce}",
                )
                _cfg_materialize_restore_staging_dir(stg_hp, area_payload)
                staged_paths[area_key] = stg_hp

        for area_key, subdir_name in _CFG_BACKUP_AREAS:
            live_hp = resolve_contained_subpath(yscb_root, subdir_name)
            raw_live = str(live_hp)
            if os.path.lexists(raw_live) and (is_symlink_or_reparse(raw_live) or has_symlink_raw_path(raw_live)):
                raise YscbError(
                    ErrorCode.SECURITY_GATED,
                    f"Refusing symlinked directory during snapshot restore: {live_hp}",
                )
            if os.path.lexists(raw_live):
                bak_hp = resolve_contained_subpath(
                    yscb_root,
                    f".tmp_prev_{area_key}_{nonce}",
                )
                try:
                    _cfg_replace_dir_with_nt_retry(raw_live, str(bak_hp))
                except OSError:
                    if not os.path.isdir(raw_live) or is_symlink_or_reparse(raw_live):
                        raise
                    # Why: Windows 目錄鎖定致 replace 失敗時，先備份再就地同步保可回滾。
                    prev_cap = _cfg_capture_single_area(yscb_root, subdir_name)
                    inplace_backups.append(
                        (
                            live_hp,
                            _CfgVerifiedAreaPayload(
                                exists=prev_cap.exists,
                                dirs=prev_cap.dirs,
                                files=tuple((rp, fb) for rp, _sh, fb in prev_cap.files),
                            ),
                        )
                    )
                    _cfg_sync_area_in_place(live_hp, areas[area_key])
                    continue
                backup_paths[area_key] = bak_hp
                displaced_live.append((live_hp, bak_hp))
            stg_hp_opt = staged_paths.get(area_key)
            if stg_hp_opt is not None:
                _cfg_replace_dir_with_nt_retry(str(stg_hp_opt), raw_live)
                staged_paths.pop(area_key, None)
                placed_live.append(live_hp)

        host_mutated = True
        if host_bytes is not None:
            if IS_WINDOWS and os.path.lexists(str(host_cfg_dest)) and not is_symlink_or_reparse(str(host_cfg_dest)):
                _cfg_chmod_writable_best_effort(str(host_cfg_dest), is_dir=False)
            atomic_write_bytes(host_cfg_dest, host_bytes)
        else:
            _cfg_unlink_host_file_strict(host_cfg_dest)
        commit_ok = True
    except BaseException as exc:
        if host_mutated:
            if had_prev_host and prev_host_bytes is not None:
                try:
                    if IS_WINDOWS and os.path.lexists(str(host_cfg_dest)) and not is_symlink_or_reparse(str(host_cfg_dest)):
                        _cfg_chmod_writable_best_effort(str(host_cfg_dest), is_dir=False)
                    atomic_write_bytes(host_cfg_dest, prev_host_bytes)
                except (OSError, ValueError, YscbError):
                    pass
            elif not had_prev_host:
                silent_unlink(host_cfg_dest)
        for live_hp, prev_payload in reversed(inplace_backups):
            try:
                _cfg_sync_area_in_place(live_hp, prev_payload)
            except (OSError, ValueError, YscbError):
                pass
        for placed_hp in reversed(placed_live):
            _cfg_rmtree_nofollow_best_effort(str(placed_hp))
        for live_hp, bak_hp in reversed(displaced_live):
            if os.path.lexists(str(bak_hp)):
                if os.path.lexists(str(live_hp)):
                    _cfg_rmtree_nofollow_best_effort(str(live_hp))
                try:
                    _cfg_replace_dir_with_nt_retry(str(bak_hp), str(live_hp))
                except OSError:
                    pass
        if isinstance(exc, YscbError):
            raise
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Atomic snapshot restore failed and was rolled back: {safe_exception_summary(exc)}",
        ) from exc
    finally:
        for stg_rem in staged_paths.values():
            _cfg_rmtree_nofollow_best_effort(str(stg_rem))
        if commit_ok:
            for bak_rem in backup_paths.values():
                if os.path.lexists(str(bak_rem)):
                    _cfg_rmtree_nofollow_best_effort(str(bak_rem))


@dataclass(frozen=True, slots=True)
class SnapshotRetentionPolicy:
    """快照上限、天數與折疊秒數凍結策略(frozen/slots)；保證 max_snapshots>=1 且閾值非負有限。"""

    max_snapshots: int = 3
    max_age_days: float = 7.0
    coalesce_window_sec: float = 60.0

    def __post_init__(self) -> None:
        """入三項策略欄位 -> 驗正整數與非負有限 float 寫回(無I/O) -> 回 None，違規拋 CONFIG_INVALID。"""
        try:
            require_pure_int(self.max_snapshots, "SnapshotRetentionPolicy.max_snapshots", min_val=1)
            max_age = safe_real_to_float(self.max_age_days, label="SnapshotRetentionPolicy.max_age_days")
            coalesce = safe_real_to_float(
                self.coalesce_window_sec,
                label="SnapshotRetentionPolicy.coalesce_window_sec",
            )
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
        if not math.isfinite(max_age) or max_age < 0.0:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"SnapshotRetentionPolicy.max_age_days must be finite and >= 0, got {self.max_age_days!r}",
            )
        if not math.isfinite(coalesce) or coalesce < 0.0:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"SnapshotRetentionPolicy.coalesce_window_sec must be finite and >= 0, got {self.coalesce_window_sec!r}",
            )
        object.__setattr__(self, "max_age_days", max_age)
        object.__setattr__(self, "coalesce_window_sec", coalesce)


@dataclass(frozen=True, slots=True)
class SnapshotMeta:
    """快照凍結元資料(frozen/slots)；保證安全單段 snapshot_id、非負秒數與 64 位 SHA-256 指紋。"""

    snapshot_id: str
    created_at_utc: str
    created_epoch_sec: float
    tag: str
    state_fingerprint: str
    reused: bool = False

    def __post_init__(self) -> None:
        """入元資料欄位 -> 驗純型別、安全 snapshot_id、非負秒數與 64 位指紋(無I/O) -> 違規拋 CONFIG_INVALID。"""
        try:
            require_pure_str(self.snapshot_id, "SnapshotMeta.snapshot_id", non_empty=True)
            validate_relative_segment(self.snapshot_id, label="SnapshotMeta.snapshot_id")
            require_pure_str(self.created_at_utc, "SnapshotMeta.created_at_utc", non_empty=True)
            epoch_val = safe_real_to_float(self.created_epoch_sec, label="SnapshotMeta.created_epoch_sec")
            require_pure_str(self.tag, "SnapshotMeta.tag", non_empty=True)
            require_pure_str(self.state_fingerprint, "SnapshotMeta.state_fingerprint", non_empty=True)
            require_pure_bool(self.reused, "SnapshotMeta.reused")
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
        if self.snapshot_id.startswith("."):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"SnapshotMeta.snapshot_id cannot start with '.': {self.snapshot_id!r}",
            )
        if not math.isfinite(epoch_val) or epoch_val < 0.0:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"SnapshotMeta.created_epoch_sec must be finite and >= 0, got {self.created_epoch_sec!r}",
            )
        if _CFG_SHA256_RE.fullmatch(self.state_fingerprint) is None:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"SnapshotMeta.state_fingerprint must be 64-char lowercase hex SHA-256, got {self.state_fingerprint!r}",
            )
        object.__setattr__(self, "created_epoch_sec", epoch_val)


class SnapshotVault:
    """雙層組態原子快照庫；持無 symlink HostPath，以「_guard RLock -> .vault.lock FileLock」護變異。"""

    def __init__(
        self,
        *,
        host_dir: HostPath,
        yscb_root: HostPath,
        policy: SnapshotRetentionPolicy = SnapshotRetentionPolicy(),
    ) -> None:
        """入 host_dir, yscb_root, policy -> 驗無連結 HostPath 與策略並建 RLock -> 違規拋 YscbError。"""
        self._host_dir = _cfg_require_vault_host_path(host_dir, "SnapshotVault.host_dir")
        self._yscb_root = _cfg_require_vault_host_path(yscb_root, "SnapshotVault.yscb_root")
        if not isinstance(policy, SnapshotRetentionPolicy):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"SnapshotVault.policy must be SnapshotRetentionPolicy, got {policy!r}",
            )
        self._policy = policy
        self._guard = threading.RLock()

    # Why: 固定 _guard RLock -> .vault.lock FileLock 順序防死鎖。
    def _acquire_vault_file_lock(self) -> FileLock:
        """已持 _guard -> 驗無連結建 .snapshots，對 .vault.lock 以 30s 逾時取排他鎖 -> 回 FileLock 或拋錯。"""
        snaps_root = resolve_contained_subpath(self._yscb_root, _CFG_SNAPSHOTS_DIRNAME)
        assert_no_symlink_raw_path(str(snaps_root))
        os.makedirs(str(snaps_root), exist_ok=True)
        lock_hp = resolve_contained_subpath(snaps_root, ".vault.lock")
        v_lock = FileLock(lock_hp, allow_transitions=False)
        v_lock.acquire(shared=False, blocking=True, timeout_sec=30.0)
        return v_lock

    def _prune_locked(self, now_epoch: float, *, protected_id: Optional[str]) -> tuple[str, ...]:
        """雙鎖下入 now_epoch, protected_id -> 清孤兒暫存，留配額內未過期快照並刪舊檔 -> 回已刪 ID tuple。"""
        _cfg_sweep_orphan_restore_temps(self._yscb_root)
        snaps_root = resolve_contained_subpath(self._yscb_root, _CFG_SNAPSHOTS_DIRNAME)
        raw_root = str(snaps_root)
        if not os.path.lexists(raw_root):
            return ()
        try:
            with os.scandir(raw_root) as it:
                for ent in it:
                    if ent.name.startswith((".tmp_", ".staging_")):
                        owner_pid = _cfg_extract_temp_owner_pid(ent.name)
                        if owner_pid is not None and is_process_alive(owner_pid):
                            continue
                        _cfg_rmtree_nofollow_best_effort(ent.path)
                    elif (
                        _CFG_SNAP_ID_RE.fullmatch(ent.name) is not None
                        and not ent.is_symlink()
                        and ent.is_dir(follow_symlinks=False)
                        and not os.path.lexists(os.path.join(ent.path, _CFG_SNAP_META_FILENAME))
                    ):
                        _cfg_rmtree_nofollow_best_effort(ent.path)
        except OSError:
            pass

        records = _cfg_scan_stored_snapshots(self._yscb_root)
        if not records:
            return ()

        max_age_sec = self._policy.max_age_days * 86400.0
        newest_first = list(reversed(records))
        retained_count = 0
        removed_ids: list[str] = []

        for rec in newest_first:
            sid = rec.meta.snapshot_id
            if sid == protected_id:
                retained_count += 1
                continue
            raw_age = now_epoch - rec.meta.created_epoch_sec
            age_sec = raw_age if raw_age >= 0.0 else 0.0
            age_expired = (
                True
                if self._policy.max_age_days == 0.0
                else (age_sec > max_age_sec)
            )
            if age_expired or retained_count >= self._policy.max_snapshots:
                prune_tmp = resolve_contained_subpath(
                    snaps_root,
                    f".tmp_prune_{sid}_{os.getpid()}_{uuid.uuid4().hex[:8]}",
                )
                try:
                    _cfg_replace_dir_with_nt_retry(str(rec.snap_dir), str(prune_tmp))
                except OSError:
                    meta_hp = resolve_contained_subpath(rec.snap_dir, _CFG_SNAP_META_FILENAME)
                    _cfg_unlink_nofollow_retry(str(meta_hp))
                    if os.path.lexists(str(meta_hp)):
                        retained_count += 1
                    else:
                        _cfg_rmtree_nofollow_best_effort(str(rec.snap_dir))
                        removed_ids.append(sid)
                else:
                    _cfg_rmtree_nofollow_best_effort(str(prune_tmp))
                    removed_ids.append(sid)
            else:
                retained_count += 1

        removed_ids.reverse()
        return tuple(removed_ids)

    def create_snapshot(self, tag: str, *, force: bool = False) -> SnapshotMeta:
        """入 tag, force -> 驗型別後取雙鎖建立或復用快照並確保釋鎖 -> 回 SnapshotMeta 或拋 YscbError。"""
        try:
            clean_tag = require_pure_str(tag, "SnapshotVault.create_snapshot tag", non_empty=True)
            require_pure_bool(force, "SnapshotVault.create_snapshot force")
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc

        with self._guard:
            v_lock = self._acquire_vault_file_lock()
            try:
                return self._create_snapshot_under_locks(clean_tag, force=force)
            finally:
                v_lock.release()

    def _create_snapshot_under_locks(self, clean_tag: str, *, force: bool) -> SnapshotMeta:
        """雙鎖下入 clean_tag, force -> 先折疊與探針去重，否則寫 .tmp_* 更名淘汰 -> 回 SnapshotMeta。"""
        now_epoch = time.time()
        now_dt = datetime.now(timezone.utc)
        existing = _cfg_scan_stored_snapshots(self._yscb_root)
        if not force and existing:
            latest = existing[-1]
            raw_delta = now_epoch - latest.meta.created_epoch_sec
            latest_age = raw_delta if raw_delta >= 0.0 else 0.0
            clock_skewed_back = raw_delta < -1.0
            latest_expired = (
                True
                if self._policy.max_age_days == 0.0
                else (latest_age > self._policy.max_age_days * 86400.0)
            )
            if not latest_expired:
                if not clock_skewed_back and latest_age < self._policy.coalesce_window_sec:
                    self._prune_locked(now_epoch, protected_id=latest.meta.snapshot_id)
                    return replace(latest.meta, reused=True)
                probe_cap = _cfg_capture_live_workspace(self._host_dir, self._yscb_root, include_bytes=False)
                if latest.meta.state_fingerprint == probe_cap.state_fingerprint:
                    self._prune_locked(now_epoch, protected_id=latest.meta.snapshot_id)
                    return replace(latest.meta, reused=True)

        capture = _cfg_capture_live_workspace(self._host_dir, self._yscb_root, include_bytes=True)

        next_seq = (existing[-1].seq_num + 1) if existing else 1
        utc_compact = now_dt.strftime("%Y%m%dT%H%M%S%fZ")
        created_utc = now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        snap_id = f"snap_{utc_compact}_{next_seq:04d}"

        snaps_root = resolve_contained_subpath(self._yscb_root, _CFG_SNAPSHOTS_DIRNAME)
        assert_no_symlink_raw_path(str(snaps_root))
        os.makedirs(str(snaps_root), exist_ok=True)
        staging_dir = resolve_contained_subpath(
            snaps_root,
            f".tmp_{snap_id}_{os.getpid()}_{uuid.uuid4().hex[:8]}",
        )
        final_dir = resolve_contained_subpath(snaps_root, snap_id)
        try:
            _cfg_write_snapshot_staging(
                staging_dir,
                snap_id,
                created_utc,
                now_epoch,
                clean_tag,
                capture,
            )
            assert_no_symlink_raw_path(str(final_dir))
            _cfg_replace_dir_with_nt_retry(str(staging_dir), str(final_dir))
        except YscbError:
            _cfg_rmtree_nofollow_best_effort(str(staging_dir))
            raise
        except (OSError, ValueError) as exc:
            _cfg_rmtree_nofollow_best_effort(str(staging_dir))
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Failed creating workspace snapshot '{snap_id}': {safe_exception_summary(exc)}",
            ) from exc

        self._prune_locked(now_epoch, protected_id=snap_id)
        return SnapshotMeta(
            snapshot_id=snap_id,
            created_at_utc=created_utc,
            created_epoch_sec=now_epoch,
            tag=clean_tag,
            state_fingerprint=capture.state_fingerprint,
            reused=False,
        )

    def list_snapshots(self) -> tuple[SnapshotMeta, ...]:
        """入 SnapshotVault -> 持 _guard 唯讀掃 .snapshots(不建目錄不取檔鎖) -> 回由新至舊 SnapshotMeta tuple。"""
        with self._guard:
            records = _cfg_scan_stored_snapshots(self._yscb_root)
            return tuple(rec.meta for rec in reversed(records))

    def restore_snapshot(self, snapshot_id: Optional[str] = None) -> SnapshotMeta:
        """入選配 snapshot_id -> 驗安全 ID 後取雙鎖核驗並原子回滾 -> 回 SnapshotMeta，失敗拋 YscbError。"""
        target_id: Optional[str] = None
        if snapshot_id is not None:
            try:
                target_id = require_pure_str(snapshot_id, "snapshot_id", non_empty=True)
                validate_relative_segment(target_id, label="snapshot_id")
            except ValueError as exc:
                raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
            if target_id.startswith("."):
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Invalid snapshot_id {target_id!r}",
                )

        with self._guard:
            v_lock = self._acquire_vault_file_lock()
            try:
                return self._restore_snapshot_under_locks(target_id)
            finally:
                v_lock.release()

    def _restore_snapshot_under_locks(self, target_id: Optional[str]) -> SnapshotMeta:
        """雙鎖下入 target_id -> 清孤兒暫存、全量驗 SHA-256 後原子置換回滾 -> 回 SnapshotMeta 或拋 YscbError。"""
        _cfg_sweep_orphan_restore_temps(self._yscb_root)
        records = _cfg_scan_stored_snapshots(self._yscb_root)
        if not records:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                "No valid snapshots available in SnapshotVault to restore.",
            )
        if target_id is None:
            chosen = records[-1]
        else:
            matched = next((r for r in records if r.meta.snapshot_id == target_id), None)
            if matched is None:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Snapshot '{target_id}' not found in SnapshotVault.",
                )
            chosen = matched

        host_bytes, verified_areas = _cfg_verify_and_load_snapshot_payload(chosen)
        _cfg_execute_atomic_restore_swap(
            self._host_dir,
            self._yscb_root,
            host_bytes,
            verified_areas,
        )
        return chosen.meta

    def prune(self) -> tuple[str, ...]:
        """入 SnapshotVault -> 持 _guard 若無 .snapshots 回 ()，否則取檔鎖淘汰舊檔 -> 回已刪 ID tuple。"""
        with self._guard:
            snaps_root = resolve_contained_subpath(self._yscb_root, _CFG_SNAPSHOTS_DIRNAME)
            if not os.path.lexists(str(snaps_root)):
                return ()
            v_lock = self._acquire_vault_file_lock()
            try:
                return self._prune_locked(time.time(), protected_id=None)
            finally:
                v_lock.release()
