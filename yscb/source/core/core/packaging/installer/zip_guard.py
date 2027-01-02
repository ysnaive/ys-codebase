"""職責:O_NOFOLLOW Inode 防抽換、路徑碰撞追蹤與 Zip 壓縮炸彈串流安全檢驗引擎。
信任:磁碟 Zip 歸檔與內部成員皆視為不可信輸入，強制無連結開啟、體積上限、SHA-256 與壓縮比守衛。
不變量:全程零可變全域狀態；POSIX 開啟帶 O_NOFOLLOW|O_NONBLOCK 並複驗 (st_dev, st_ino) 防 TOCTOU。
"""

from __future__ import annotations

import hashlib
import os
import stat
from typing import BinaryIO, Callable, Final, Optional
import zipfile
import zlib

from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    has_symlink_raw_path,
    is_symlink_or_reparse,
)
from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary
from core.foundation.json_strict import strict_parse_json_object
from core.foundation.primitives import (
    IS_WINDOWS,
    HostPath,
    ModuleId,
    SemVer4,
    is_valid_relative_segment,
    require_pure_bool,
    require_pure_str,
)
from core.metadata.config import ModuleManifest
from core.packaging.installer.models import INS_SHA256_HEX_RE, ins_parse_manifest_dict

INS_ZIP_RATIO_CHECK_MIN_BYTES: Final[int] = 1024 * 1024
INS_MAX_ZIP_COMPRESSION_RATIO: Final[int] = 200
INS_MAX_ZIP_MEMBERS: Final[int] = 4096
INS_MAX_ZIP_SINGLE_BYTES: Final[int] = 32 * 1024 * 1024
INS_MAX_ZIP_TOTAL_BYTES: Final[int] = 128 * 1024 * 1024
INS_MAX_ZIP_ARCHIVE_BYTES: Final[int] = 64 * 1024 * 1024
_ZIP_NOFOLLOW_OPEN_FLAGS: Final[int] = (
    os.O_RDONLY
    | (os.O_BINARY if IS_WINDOWS else 0)
    | (0 if IS_WINDOWS else os.O_NOFOLLOW | os.O_NONBLOCK)
)


class InsZipPathCollisionTracker:
    """Zip 路徑碰撞追蹤器；以 casefold 攔截大小寫衝突與檔案/目錄重疊。"""

    def __init__(self) -> None:
        """入self->建casefold表->init"""
        self._dirs_by_folded: dict[str, tuple[str, str]] = {}
        self._files_by_folded: dict[str, str] = {}

    def register(
        self,
        parts: tuple[str, ...],
        *,
        is_dir: bool,
        raw_name: str,
        archive_label: str,
    ) -> None:
        """入parts->驗碰撞->拋錯"""
        dir_depth_end = len(parts) + 1 if is_dir else len(parts)
        for depth in range(1, dir_depth_end):
            dir_slice = parts[:depth]
            exact_dir = "/".join(dir_slice)
            folded_dir = "/".join(seg.casefold() for seg in dir_slice)
            prev_file = self._files_by_folded.get(folded_dir)
            if prev_file is not None:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"File/directory path collision between {prev_file!r} and {raw_name!r} in '{archive_label}'.",
                )
            prev_dir = self._dirs_by_folded.get(folded_dir)
            if prev_dir is not None:
                prev_exact, prev_raw = prev_dir
                if prev_exact != exact_dir:
                    raise YscbError(
                        ErrorCode.PACKAGE_INTEGRITY_ERROR,
                        f"Case-inconsistent directory path between {prev_raw!r} and {raw_name!r} in '{archive_label}'.",
                    )
            else:
                self._dirs_by_folded[folded_dir] = (exact_dir, raw_name)

        if not is_dir:
            folded_file = "/".join(seg.casefold() for seg in parts)
            prev_file_hit = self._files_by_folded.get(folded_file)
            if prev_file_hit is not None:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Duplicate or case-colliding zip entries {prev_file_hit!r} and {raw_name!r} in '{archive_label}'.",
                )
            prev_dir_hit = self._dirs_by_folded.get(folded_file)
            if prev_dir_hit is not None:
                _prev_exact, prev_dir_raw = prev_dir_hit
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Directory/file path collision between {prev_dir_raw!r} and {raw_name!r} in '{archive_label}'.",
                )
            self._files_by_folded[folded_file] = raw_name


def ins_stat_verified_zip_file(
    zip_path: HostPath,
    *,
    max_bytes: int = INS_MAX_ZIP_ARCHIVE_BYTES,
) -> os.stat_result:
    """入zip路徑與上限->拒連結驗常規檔與體積->回stat_result或拋錯"""
    raw_zip = str(zip_path)
    if is_symlink_or_reparse(raw_zip) or has_symlink_raw_path(raw_zip):
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Refusing symlink or reparse zip archive path: '{zip_path}'.",
        )
    try:
        st = os.lstat(raw_zip)
    except OSError as exc:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Package zip archive not found or unreadable at '{zip_path}': {safe_exception_summary(exc)}",
        ) from exc
    if not stat.S_ISREG(st.st_mode):
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Package zip archive is not a regular file: '{zip_path}'.",
        )
    if st.st_size > max_bytes:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Package zip archive '{zip_path}' exceeds {max_bytes} bytes limit.",
        )
    return st


def ins_open_verified_regular_fd(
    raw_path: str,
    lstat_res: os.stat_result,
    *,
    max_bytes: int,
    open_label: str,
    item_label: str,
) -> int:
    """入path/lstat->禁連結開啟並核驗inode與大小->回blocking fd"""
    try:
        fd = os.open(raw_path, _ZIP_NOFOLLOW_OPEN_FLAGS)
    except OSError as exc:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Failed opening {open_label} '{raw_path}': {safe_exception_summary(exc)}",
        ) from exc
    try:
        # Why: 複驗inode防TOCTOU抽換
        f_st = os.fstat(fd)
        if not stat.S_ISREG(f_st.st_mode):
            raise YscbError(
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
                f"{item_label} '{raw_path}' is not a regular file.",
            )
        if not IS_WINDOWS and (f_st.st_dev, f_st.st_ino) != (lstat_res.st_dev, lstat_res.st_ino):
            raise YscbError(
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
                f"Detected file swap race while opening {open_label} '{raw_path}'.",
            )
        if f_st.st_size > max_bytes:
            raise YscbError(
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
                f"{item_label} '{raw_path}' exceeds {max_bytes} bytes limit.",
            )
        if not IS_WINDOWS:
            os.set_blocking(fd, True)
        return fd
    except BaseException:
        os.close(fd)
        raise


def ins_open_verified_zip_stream(zip_path: HostPath) -> BinaryIO:
    """入path->禁連結驗inode->回IO"""
    if not isinstance(zip_path, HostPath):
        raise ValueError(f"zip_path must be HostPath, got {zip_path!r}")
    raw_zip = str(zip_path)
    st = ins_stat_verified_zip_file(zip_path, max_bytes=INS_MAX_ZIP_ARCHIVE_BYTES)
    fd = ins_open_verified_regular_fd(
        raw_zip,
        st,
        max_bytes=INS_MAX_ZIP_ARCHIVE_BYTES,
        open_label="package zip archive",
        item_label="Package zip archive",
    )
    try:
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def ins_validate_zip_member_info(info: zipfile.ZipInfo, *, archive_label: str) -> tuple[str, ...]:
    """入info->拒穿越連結與裝置檔->回分段tuple"""
    raw_name = info.filename
    if type(raw_name) is not str or not raw_name or "\x00" in raw_name:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Empty or NUL-containing zip entry in '{archive_label}'.",
        )
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_name):
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Control characters forbidden in zip entry {raw_name!r} of '{archive_label}'.",
        )
    if raw_name.startswith(("/", "\\")) or ":" in raw_name or "\\" in raw_name:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Zip Slip path syntax rejected in entry {raw_name!r} of '{archive_label}'.",
        )
    if info.flag_bits & 0x1:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Encrypted zip entry {raw_name!r} forbidden in '{archive_label}'.",
        )
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Unsupported zip compression method {info.compress_type} on {raw_name!r} in '{archive_label}'.",
        )
    unix_mode = info.external_attr >> 16
    if stat.S_ISLNK(unix_mode):
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Symbolic link entry {raw_name!r} forbidden in zip archive '{archive_label}'.",
        )
    if unix_mode != 0:
        file_fmt = stat.S_IFMT(unix_mode)
        if file_fmt != 0 and not (stat.S_ISREG(unix_mode) or stat.S_ISDIR(unix_mode)):
            raise YscbError(
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
                f"Special device/FIFO entry {raw_name!r} forbidden in zip archive '{archive_label}'.",
            )
    is_dir = info.is_dir() or raw_name.endswith("/")
    if not is_dir and info.compress_type == zipfile.ZIP_STORED and info.file_size != info.compress_size:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Mismatched stored zip entry size on {raw_name!r} in '{archive_label}'.",
        )
    trimmed = raw_name[:-1] if raw_name.endswith("/") else raw_name
    if not trimmed:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Invalid root-only directory entry {raw_name!r} in '{archive_label}'.",
        )
    parts = tuple(trimmed.split("/"))
    if any(not seg or seg in (".", "..") or not is_valid_relative_segment(seg) for seg in parts):
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Unsafe or traversing zip entry path {raw_name!r} in '{archive_label}'.",
        )
    return () if (is_dir and not parts) else parts


def ins_verify_zip_archive(
    zip_path: HostPath,
    *,
    expected_sha256: Optional[str] = None,
    ignore_sha256: bool = False,
) -> None:
    """入Zip->驗SHA256壓縮比->拋錯"""
    if not isinstance(zip_path, HostPath):
        raise ValueError(f"zip_path must be HostPath, got {zip_path!r}")
    require_pure_bool(ignore_sha256, "ignore_sha256")
    if expected_sha256 is not None:
        require_pure_str(expected_sha256, "expected_sha256")

    with ins_open_verified_zip_stream(zip_path) as raw_stream:
        if not ignore_sha256 and expected_sha256 is not None:
            exp_clean = expected_sha256.strip().lower()
            if INS_SHA256_HEX_RE.fullmatch(exp_clean) is None:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Invalid expected SHA-256 digest {expected_sha256!r} for '{zip_path}'.",
                )
            try:
                raw_stream.seek(0)
                hasher = hashlib.sha256()
                hashed_bytes = 0
                while True:
                    chunk = raw_stream.read(65536)
                    if not chunk:
                        break
                    hashed_bytes += len(chunk)
                    if hashed_bytes > INS_MAX_ZIP_ARCHIVE_BYTES:
                        raise YscbError(
                            ErrorCode.PACKAGE_INTEGRITY_ERROR,
                            f"Zip archive '{zip_path}' exceeds {INS_MAX_ZIP_ARCHIVE_BYTES} bytes limit.",
                        )
                    hasher.update(chunk)
                raw_stream.seek(0)
            except YscbError:
                raise
            except OSError as exc:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Failed hashing zip archive '{zip_path}': {safe_exception_summary(exc)}",
                ) from exc
            actual_sha = hasher.hexdigest()
            if actual_sha != exp_clean:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"SHA-256 mismatch for '{zip_path}': expected {exp_clean}, got {actual_sha}.",
                )

        ins_stream_verified_zip_archive(
            zip_path,
            raw_stream,
            error_context=f"Corrupted or invalid zip archive '{zip_path}'",
        )


def ins_stream_verified_zip_archive(
    zip_path: HostPath,
    raw_stream: BinaryIO,
    *,
    error_context: str,
    on_dir: Optional[Callable[[tuple[str, ...]], None]] = None,
    open_file_sink: Optional[Callable[[str, tuple[str, ...], int], BinaryIO]] = None,
) -> None:
    """入Zip與串流->驗成員數/碰撞/上限/壓縮比並選配寫入->拋PACKAGE_INTEGRITY_ERROR"""
    raw_zip = str(zip_path)
    try:
        with zipfile.ZipFile(raw_stream, "r") as zf:
            infos = zf.infolist()
            if len(infos) > INS_MAX_ZIP_MEMBERS:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Zip archive '{zip_path}' contains {len(infos)} entries, exceeding {INS_MAX_ZIP_MEMBERS} limit.",
                )
            collision_tracker = InsZipPathCollisionTracker()
            total_uncompressed = 0
            for info in infos:
                parts = ins_validate_zip_member_info(info, archive_label=raw_zip)
                if not parts:
                    continue
                is_dir_entry = info.is_dir() or info.filename.endswith("/")
                collision_tracker.register(
                    parts,
                    is_dir=is_dir_entry,
                    raw_name=info.filename,
                    archive_label=raw_zip,
                )
                if is_dir_entry:
                    if on_dir is not None:
                        on_dir(parts)
                    continue
                if info.file_size > INS_MAX_ZIP_SINGLE_BYTES:
                    raise YscbError(
                        ErrorCode.PACKAGE_INTEGRITY_ERROR,
                        f"Zip entry {info.filename!r} in '{zip_path}' exceeds {INS_MAX_ZIP_SINGLE_BYTES} bytes limit.",
                    )
                unix_mode = (info.external_attr >> 16) & 0xFFFF
                out_f: Optional[BinaryIO] = (
                    open_file_sink(info.filename, parts, unix_mode) if open_file_sink is not None else None
                )
                try:
                    entry_bytes = 0
                    with zf.open(info, "r") as zf_stream:
                        while True:
                            chunk = zf_stream.read(65536)
                            if not chunk:
                                break
                            entry_bytes += len(chunk)
                            total_uncompressed += len(chunk)
                            if entry_bytes > INS_MAX_ZIP_SINGLE_BYTES:
                                raise YscbError(
                                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                                    f"Decompressed zip entry {info.filename!r} exceeded {INS_MAX_ZIP_SINGLE_BYTES} bytes limit.",
                                )
                            if total_uncompressed > INS_MAX_ZIP_TOTAL_BYTES:
                                raise YscbError(
                                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                                    f"Decompressed zip archive '{zip_path}' exceeded {INS_MAX_ZIP_TOTAL_BYTES} total bytes limit.",
                                )
                            if entry_bytes >= INS_ZIP_RATIO_CHECK_MIN_BYTES and (
                                info.compress_size <= 0
                                or entry_bytes > info.compress_size * INS_MAX_ZIP_COMPRESSION_RATIO
                            ):
                                raise YscbError(
                                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                                    f"Zip entry {info.filename!r} in '{zip_path}' exceeded compression ratio limit ({INS_MAX_ZIP_COMPRESSION_RATIO}:1).",
                                )
                            if out_f is not None:
                                out_f.write(chunk)
                finally:
                    if out_f is not None:
                        out_f.close()
    except YscbError:
        raise
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        zlib.error,
        EOFError,
        OSError,
        ValueError,
        RuntimeError,
        NotImplementedError,
    ) as exc:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"{error_context}: {safe_exception_summary(exc)}",
        ) from exc


def ins_peek_zip_manifest(
    zip_path: HostPath,
    *,
    expected_module_id: Optional[ModuleId] = None,
    expected_version: Optional[SemVer4] = None,
) -> ModuleManifest:
    """入Zip->讀mf驗版->回mf"""
    raw_zip = str(zip_path)
    try:
        with ins_open_verified_zip_stream(zip_path) as raw_stream, zipfile.ZipFile(raw_stream, "r") as zf:
            try:
                mf_info = zf.getinfo("manifest.json")
            except KeyError as exc:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Archive '{zip_path}' is missing root manifest.json.",
                ) from exc
            ins_validate_zip_member_info(mf_info, archive_label=raw_zip)
            if mf_info.file_size > MAX_JSON_FILE_BYTES:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"manifest.json in '{zip_path}' exceeds size limit.",
                )
            with zf.open(mf_info, "r") as mf_in:
                raw_bytes = mf_in.read(MAX_JSON_FILE_BYTES + 1)
            if len(raw_bytes) > MAX_JSON_FILE_BYTES:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Decompressed manifest.json in '{zip_path}' exceeds {MAX_JSON_FILE_BYTES} bytes limit.",
                )
    except YscbError:
        raise
    except (
        zipfile.BadZipFile,
        zipfile.LargeZipFile,
        zlib.error,
        EOFError,
        OSError,
        ValueError,
        RuntimeError,
        NotImplementedError,
    ) as exc:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Failed reading manifest.json from '{zip_path}': {safe_exception_summary(exc)}",
        ) from exc
    try:
        doc = strict_parse_json_object(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Malformed manifest.json in '{zip_path}': {safe_exception_summary(exc)}",
        ) from exc
    parsed_mf = ins_parse_manifest_dict(doc, expected_module_id=expected_module_id)
    if expected_version is not None and parsed_mf.version != expected_version:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Package manifest version '{parsed_mf.version}' in '{zip_path}' does not match expected version '{expected_version}'.",
        )
    return parsed_mf
