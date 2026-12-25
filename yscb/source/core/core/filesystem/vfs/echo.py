"""以 HostPath 為鍵之自寫回音抑制器，結構對齊 execution.runtime.VfsEchoGuardPort。
職責邊界: 記憶體記錄寫入 (mtime_ns, size, ino) 供監控查詢抑制; 不做監聽或 I/O，零引入 execution 層。
信任等級: 跨層公開埠口，強制驗 HostPath、>=-1 純 int 與正有限 TTL，擋 NaN/Inf。
並發與跨平台: 受單一不可重入 Lock 保護且鎖內無回呼; 用 time.monotonic 抗壁鐘跳變，容許 ino==0 相容 Windows。
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import math
import threading
import time

from core.foundation.primitives import HostPath, require_pure_int, safe_real_to_float


@dataclass(frozen=True, slots=True)
class _VfsEchoStamp:
    """單筆自寫指紋與 monotonic 到期紀錄; 僅於 VfsEchoGuard._lock 內讀寫。"""
    mtime_ns: int
    size: int
    ino: int
    expires_at: float


class VfsEchoGuard:
    """具 TTL 與 LRU 上限之執行緒安全回音抑制器; Post-init: _entries 與 _total_stamps 受 _lock 保護。"""

    def __init__(self, *, ttl_sec: float = 5.0, max_entries: int = 2048) -> None:
        """ttl_sec 與 max_entries -> 驗正有限浮點與 >=1 純 int 並建 Lock/OrderedDict -> 非法拋錯。"""
        f_ttl = safe_real_to_float(ttl_sec, label="ttl_sec")
        if not math.isfinite(f_ttl) or f_ttl <= 0.0:
            raise ValueError(f"VfsEchoGuard ttl_sec must be finite and > 0, got {ttl_sec!r}")
        safe_max = require_pure_int(max_entries, "max_entries", min_val=1)
        self._ttl_sec = f_ttl
        self._max_entries = safe_max
        self._lock = threading.Lock()
        self._entries: OrderedDict[HostPath, list[_VfsEchoStamp]] = OrderedDict()
        self._total_stamps = 0

    def record_write(self, path: HostPath, mtime_ns: int, size: int, ino: int) -> None:
        """HostPath 與 >=-1 指紋 -> 持 _lock 清過期項、刷新同指紋或追加並淘汰超限 -> 違規拋錯。"""
        if not isinstance(path, HostPath):
            raise ValueError(f"VfsEchoGuard.record_write requires HostPath, got {path!r}")
        c_mtime = require_pure_int(mtime_ns, "mtime_ns", min_val=-1, max_val=None)
        c_size = require_pure_int(size, "size", min_val=-1, max_val=None)
        c_ino = require_pure_int(ino, "ino", min_val=-1, max_val=None)
        now = time.monotonic()
        stamp = _VfsEchoStamp(
            mtime_ns=c_mtime,
            size=c_size,
            ino=c_ino,
            # Why: 用 monotonic 計時，防 NTP 或壁鐘跳變致印記失效或滯留。
            expires_at=now + self._ttl_sec,
        )
        with self._lock:
            self._prune_expired_locked(now)
            bucket = self._entries.get(path)
            if bucket is None:
                bucket = []
                self._entries[path] = bucket
            else:
                self._entries.move_to_end(path)
            for idx, existing in enumerate(bucket):
                # Why: 同指紋重寫移至桶尾延展到期點，維持桶內與 OrderedDict 全局到期時間單調遞增並防熱點桶膨脹。
                if existing.mtime_ns == c_mtime and existing.size == c_size and existing.ino == c_ino:
                    bucket.pop(idx)
                    bucket.append(stamp)
                    return
            bucket.append(stamp)
            self._total_stamps += 1
            self._evict_overflow_locked()

    def _trim_bucket_expired_locked(self, path: HostPath, bucket: list[_VfsEchoStamp], now: float) -> bool:
        """已持 _lock 與目標桶 -> 自桶頭剔除 expires_at < now 之過期印記並維護 _total_stamps -> 桶仍有存活項回傳 True，清空移除回傳 False。"""
        cut = 0
        n_stamps = len(bucket)
        while cut < n_stamps and bucket[cut].expires_at < now:
            cut += 1
        if cut:
            del bucket[:cut]
            self._total_stamps = max(0, self._total_stamps - cut)
        if not bucket:
            self._entries.pop(path, None)
            return False
        return True

    def is_suppressed(self, path: HostPath, mtime_ns: int, size: int, ino: int) -> bool:
        """HostPath 與指紋 -> 持 _lock 剔除該鍵過期項 -> 時間尺寸相符且 ino 相等或任一為 0 回 True，違規拋錯。"""
        if not isinstance(path, HostPath):
            raise ValueError(f"VfsEchoGuard.is_suppressed requires HostPath, got {path!r}")
        c_mtime = require_pure_int(mtime_ns, "mtime_ns", min_val=-1, max_val=None)
        c_size = require_pure_int(size, "size", min_val=-1, max_val=None)
        c_ino = require_pure_int(ino, "ino", min_val=-1, max_val=None)
        now = time.monotonic()
        with self._lock:
            bucket = self._entries.get(path)
            if bucket is None or not self._trim_bucket_expired_locked(path, bucket, now):
                return False
            return any(
                st.mtime_ns == c_mtime
                and st.size == c_size
                # Why: Windows 監控 st_ino 常為 0，允許退化比對 (mtime_ns, size)。
                and (st.ino == c_ino or st.ino == 0 or c_ino == 0)
                for st in bucket
            )

    def _prune_expired_locked(self, now: float) -> None:
        """已持 _lock 與 now -> 利用 OrderedDict 佇列頭最早到期單調性自頭部均攤 O(1) 彈出過期印記與空桶 -> 計數保底 >=0。"""
        while self._entries:
            oldest_hp, bucket = next(iter(self._entries.items()))
            if bucket and bucket[0].expires_at >= now:
                break
            if self._trim_bucket_expired_locked(oldest_hp, bucket, now):
                break

    def _evict_overflow_locked(self) -> None:
        """已持 _lock -> _total_stamps 超限時自 OrderedDict 頭部彈出最舊桶或印記 -> 收斂至上限。"""
        while self._total_stamps > self._max_entries and self._entries:
            _oldest_hp, bucket = next(iter(self._entries.items()))
            if len(bucket) <= 1:
                self._entries.popitem(last=False)
                self._total_stamps = max(0, self._total_stamps - len(bucket))
            else:
                bucket.pop(0)
                self._total_stamps = max(0, self._total_stamps - 1)
