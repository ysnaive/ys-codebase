"""職責：計算單檔 Blake2b-128 指紋(STAT_ONLY/ADAPTIVE/FULL_HASH)與空間 Merkle Root，不管走訪與持久化。
信任：接收已驗 HostPath 與 stat，視實體檔案系統為不可信，防符號連結 TOCTOU 與 FIFO 阻塞。
並發：無狀態無鎖，fd 設不可繼承並於例外或離開時立即關閉。
I/O：POSIX 用 O_NOFOLLOW|O_NONBLOCK 配 fstat(S_ISREG)，Windows 開啟前後驗祖先連結並對鎖退避重試。
"""

from __future__ import annotations

from dataclasses import dataclass
import errno
import hashlib
import io
import os
import stat
import struct
import time
from typing import Callable, Final, Optional, Sequence

from core.filesystem.fs import has_symlink_raw_path, is_symlink_or_reparse
from core.filesystem.space.rules import HashPolicy
from core.foundation.primitives import IS_WINDOWS, HostPath

SPC_BLAKE2B_DIGEST_SIZE: Final[int] = 16
SPC_ADAPTIVE_THRESHOLD_BYTES: Final[int] = 256 * 1024
SPC_SPARSE_CHUNK_BYTES: Final[int] = 64 * 1024

# Why: POSIX O_NOFOLLOW 拒開連結，O_NONBLOCK 防 FIFO 阻塞
_NOFOLLOW_OPEN_FLAGS: Final[int] = (
    os.O_RDONLY
    | (os.O_BINARY if IS_WINDOWS else 0)
    | (0 if IS_WINDOWS else os.O_NOFOLLOW | os.O_NONBLOCK)
)


@dataclass(frozen=True, slots=True)
class SpcMerkleItem:
    """參與 Merkle Root 計算之唯讀單檔紀錄。保存 POSIX rel_path、size_bytes 與 32 hex content_hash。"""

    rel_path: str
    size_bytes: int
    content_hash: str


def _is_hash_path_symlink_blocked(raw_path: str, *, trusted_parent_verified: bool) -> bool:
    """raw_path,trusted_parent_verified -> 若父目錄已驗證則 POSIX 交由 O_NOFOLLOW、Win 驗葉節點，否則全鏈驗 has_symlink_raw_path -> 回 bool。"""
    if not trusted_parent_verified:
        return has_symlink_raw_path(raw_path)
    if IS_WINDOWS:
        return is_symlink_or_reparse(raw_path)
    return False


def _open_nofollow_regular_reader(
    raw_path: str,
    *,
    trusted_parent_verified: bool = False,
) -> Optional[io.BufferedReader]:
    """開啟 raw_path 前後驗無連結，以 O_NOFOLLOW|O_NONBLOCK 開啟並 fstat 驗 S_ISREG(Win鎖退避4次)；回傳 BufferedReader，連結或非常規檔回傳 None，餘拋 OSError。"""
    for attempt in range(4):
        if _is_hash_path_symlink_blocked(raw_path, trusted_parent_verified=trusted_parent_verified):
            return None
        try:
            fd = os.open(raw_path, _NOFOLLOW_OPEN_FLAGS)
        except PermissionError:
            if IS_WINDOWS and attempt < 3 and not _is_hash_path_symlink_blocked(
                raw_path, trusted_parent_verified=trusted_parent_verified
            ):
                time.sleep(0.005 * (attempt + 1))
                continue
            raise
        except OSError as exc:
            if not IS_WINDOWS and exc.errno in (errno.ELOOP, errno.ENXIO, errno.EOPNOTSUPP, errno.EMLINK):
                return None
            raise
        fd_owned = True
        try:
            f_st = os.fstat(fd)
            # Why: fstat 確認已開 fd 為常規檔，封堵特殊裝置檔風險
            if not stat.S_ISREG(f_st.st_mode):
                os.close(fd)
                fd_owned = False
                return None
            if not IS_WINDOWS:
                os.set_blocking(fd, True)
            os.set_inheritable(fd, False)
            raw_io = io.FileIO(fd, "rb", closefd=True)
            fd_owned = False
            reader = io.BufferedReader(raw_io)
        except BaseException:
            if fd_owned:
                try:
                    os.close(fd)
                except OSError:
                    pass
            raise
        if _is_hash_path_symlink_blocked(raw_path, trusted_parent_verified=trusted_parent_verified):
            reader.close()
            return None
        return reader
    return None


def _run_blake2b128_over_nofollow_reader(
    raw_path: str,
    feed_fn: Callable[[io.BufferedReader, hashlib.blake2b], None],
    *,
    trusted_parent_verified: bool = False,
) -> Optional[str]:
    """接收 raw_path 與雜湊餵入算子 feed_fn -> 安全開啟無連結常規檔、確定性關檔並於 Windows 事後二次複驗無連結 -> 回傳 32 hex 或 None。"""
    reader = _open_nofollow_regular_reader(raw_path, trusted_parent_verified=trusted_parent_verified)
    if reader is None:
        return None
    hasher = hashlib.blake2b(digest_size=SPC_BLAKE2B_DIGEST_SIZE)
    with reader:
        feed_fn(reader, hasher)
    if IS_WINDOWS and _is_hash_path_symlink_blocked(raw_path, trusted_parent_verified=trusted_parent_verified):
        return None
    return hasher.hexdigest()


def _hash_full_blake2b128(raw_path: str, *, trusted_parent_verified: bool = False) -> Optional[str]:
    """委派 _run_blake2b128_over_nofollow_reader 以 64KiB 分塊全讀計算 Blake2b-128；回傳 32 hex 或 None，I/O 失敗拋 OSError。"""
    def _feed_full(reader: io.BufferedReader, hasher: hashlib.blake2b) -> None:
        while True:
            chunk = reader.read(SPC_SPARSE_CHUNK_BYTES)
            if not chunk:
                break
            hasher.update(chunk)

    return _run_blake2b128_over_nofollow_reader(
        raw_path,
        _feed_full,
        trusted_parent_verified=trusted_parent_verified,
    )


def _hash_sparse_adaptive_blake2b128(
    raw_path: str,
    size_bytes: int,
    *,
    trusted_parent_verified: bool = False,
) -> Optional[str]:
    """委派 _run_blake2b128_over_nofollow_reader 注入 'adapt\\x00'+<Q size_bytes 後抽樣首中尾 64KiB 計算 Blake2b-128；回傳 32 hex 或 None。"""
    def _feed_sparse(reader: io.BufferedReader, hasher: hashlib.blake2b) -> None:
        # Why: 注入域前綴與 64-bit 長度，防稀疏抽樣與全讀雜湊碰撞
        hasher.update(b"adapt\x00")
        hasher.update(struct.pack("<Q", max(0, size_bytes)))
        chunk_sz = SPC_SPARSE_CHUNK_BYTES
        hasher.update(reader.read(chunk_sz))
        mid_offset = max(chunk_sz, (size_bytes // 2) - (chunk_sz // 2))
        reader.seek(mid_offset, os.SEEK_SET)
        hasher.update(reader.read(chunk_sz))
        tail_offset = max(mid_offset + chunk_sz, size_bytes - chunk_sz)
        reader.seek(tail_offset, os.SEEK_SET)
        hasher.update(reader.read(chunk_sz))

    return _run_blake2b128_over_nofollow_reader(
        raw_path,
        _feed_sparse,
        trusted_parent_verified=trusted_parent_verified,
    )


def spc_compute_file_hash(
    file_path: HostPath,
    *,
    size_bytes: int,
    mtime_ns: int,
    policy: HashPolicy,
    trusted_parent_verified: bool = False,
) -> Optional[str]:
    """依 HashPolicy 算指紋：STAT_ONLY 驗無連結算 'stat\\x00'+<Qq，ADAPTIVE 逾 256KiB 稀疏抽樣，餘全讀；回傳 32 hex 或 None，I/O 失敗拋 OSError。"""
    raw_path = str(file_path)
    if policy == HashPolicy.STAT_ONLY:
        if is_symlink_or_reparse(raw_path) if trusted_parent_verified else has_symlink_raw_path(raw_path):
            return None
        hasher = hashlib.blake2b(digest_size=SPC_BLAKE2B_DIGEST_SIZE)
        hasher.update(b"stat\x00")
        hasher.update(struct.pack("<Qq", max(0, size_bytes), mtime_ns))
        return hasher.hexdigest()

    if policy == HashPolicy.ADAPTIVE and size_bytes > SPC_ADAPTIVE_THRESHOLD_BYTES:
        return _hash_sparse_adaptive_blake2b128(
            raw_path,
            size_bytes,
            trusted_parent_verified=trusted_parent_verified,
        )
    return _hash_full_blake2b128(raw_path, trusted_parent_verified=trusted_parent_verified)


def spc_compute_merkle_root(items: Sequence[SpcMerkleItem]) -> str:
    """按 rel_path 排序 items，以 '<rel_path>\\x00<size>\\x00<hash>\\n' 餵入 Blake2b-128；回傳決定性 32 hex Merkle Root。"""
    hasher = hashlib.blake2b(digest_size=SPC_BLAKE2B_DIGEST_SIZE)
    ordered = sorted(items, key=lambda rec: rec.rel_path)
    for rec in ordered:
        payload = f"{rec.rel_path}\x00{rec.size_bytes}\x00{rec.content_hash}\n".encode("utf-8")
        hasher.update(payload)
    return hasher.hexdigest()
