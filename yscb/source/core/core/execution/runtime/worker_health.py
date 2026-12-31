"""職責:單一Tier1群組常駐Worker三維度記憶體健康評估器與遙測快照;不管池狀態機。
信任:RSS與宿主記憶體快照經非負邊界夾限防除零或異常值。
並發:內部獨立Lock保護基線校準樣本、棘輪計數與回收冷卻時戳。
"""

from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Final, Optional

from core.foundation.proc import HostMemorySnapshot


@dataclass(frozen=True, slots=True)
class WorkerMemoryTelemetry:
    """群組Worker記憶體健康遙測快照。"""

    rss_mb: float
    baseline_rss_mb: float
    peak_rss_mb: float
    recycle_count: int
    last_recycle_reason: Optional[str]


class GroupMemoryHealthMonitor:
    """單一Tier1群組之常駐Worker三維度記憶體健康評估器；採中位數基線校準與60s冷卻防震盪。"""

    MIN_BASELINE_FLOOR_MB: Final[float] = 256.0
    CALIBRATION_SAMPLES: Final[int] = 3
    RATCHET_STEP_MB: Final[float] = 64.0
    RATCHET_WINDOWS_REQUIRED: Final[int] = 5
    RECYCLE_COOLDOWN_SEC: Final[float] = 60.0

    def __init__(self) -> None:
        """無參->初始化群組記憶體遙測與校準鎖->回None"""
        self._lock = threading.Lock()
        self._baseline_rss_mb: float = 0.0
        self._current_rss_mb: float = 0.0
        self._peak_rss_mb: float = 0.0
        self._consecutive_growth_windows: int = 0
        self._recycle_count: int = 0
        self._last_recycle_reason: Optional[str] = None
        self._last_recycle_time: Optional[float] = None
        self._calibration_samples: list[float] = []
        self._last_idle_sample_mb: float = 0.0

    @property
    def effective_baseline_mb(self) -> float:
        """無參->取含256MB下限之有效基線MB->回float"""
        with self._lock:
            return max(self._baseline_rss_mb, self.MIN_BASELINE_FLOOR_MB)

    def reset_for_new_worker(self, initial_rss_mb: float = 0.0) -> None:
        """入新Worker初始RSS(MB)->重置基線與棘輪計數並保留累積回收遙測->回None"""
        with self._lock:
            self._calibration_samples.clear()
            self._consecutive_growth_windows = 0
            self._last_idle_sample_mb = 0.0
            val = max(0.0, float(initial_rss_mb))
            self._current_rss_mb = val
            self._peak_rss_mb = val
            if val > 0.0:
                self._calibration_samples.append(val)
                self._baseline_rss_mb = max(val, self.MIN_BASELINE_FLOOR_MB)
                self._last_idle_sample_mb = val
            else:
                self._baseline_rss_mb = 0.0

    def record_sample(self, rss_mb: float, *, is_idle: bool = False) -> None:
        """入RSS(MB)與空閒旗標->更新即時/峰值RSS並於校準期計算中位數基線->回None"""
        if rss_mb <= 0.0:
            return
        val = float(rss_mb)
        with self._lock:
            self._current_rss_mb = val
            if val > self._peak_rss_mb:
                self._peak_rss_mb = val
            if is_idle and len(self._calibration_samples) < self.CALIBRATION_SAMPLES:
                if not self._calibration_samples or val <= self._baseline_rss_mb:
                    self._calibration_samples.append(val)
                    sorted_s = sorted(self._calibration_samples)
                    med = sorted_s[len(sorted_s) // 2]
                    self._baseline_rss_mb = max(med, self.MIN_BASELINE_FLOOR_MB)
                if self._last_idle_sample_mb <= 0.0:
                    self._last_idle_sample_mb = val

    def evaluate(
        self,
        current_rss_mb: float,
        host_mem: Optional[HostMemorySnapshot] = None,
        *,
        is_idle: bool = True,
        now_sec: Optional[float] = None,
        commit_recycle: bool = False,
    ) -> tuple[bool, str]:
        """入空閒RSS與宿主記憶體快照->依三維度準則判定是否回收(可選即時提交遙測)->回(bool, reason)"""
        if current_rss_mb <= 0.0:
            return (False, "")
        val = float(current_rss_mb)
        self.record_sample(val, is_idle=is_idle)
        if not is_idle:
            return (False, "")
        now = time.monotonic() if now_sec is None else float(now_sec)
        with self._lock:
            if self._last_recycle_time is not None and (now - self._last_recycle_time) < self.RECYCLE_COOLDOWN_SEC:
                return (False, "")
            if self._baseline_rss_mb <= 0.0:
                self._baseline_rss_mb = max(val, self.MIN_BASELINE_FLOOR_MB)
            base = max(self._baseline_rss_mb, self.MIN_BASELINE_FLOOR_MB)
            if self._last_idle_sample_mb > 0.0:
                if (val - self._last_idle_sample_mb) >= self.RATCHET_STEP_MB:
                    self._consecutive_growth_windows += 1
                    self._last_idle_sample_mb = val
                elif val < self._last_idle_sample_mb:
                    self._consecutive_growth_windows = 0
                    self._last_idle_sample_mb = val
            else:
                self._last_idle_sample_mb = val
            expansion = val / base if base > 0.0 else 1.0
            delta_mb = val - base
            avail_ratio = (
                host_mem.available_ratio
                if (host_mem is not None and host_mem.total_kb > 0)
                else 1.0
            )
            reason = ""
            if expansion >= 3.5 and delta_mb >= 512.0:
                reason = (
                    f"Severe working-set bloat: RSS={val:.1f}MB "
                    f"(baseline={base:.1f}MB, expansion={expansion:.2f}x, delta=+{delta_mb:.1f}MB)"
                )
            elif avail_ratio < 0.15 and expansion >= 2.2 and delta_mb >= 256.0:
                reason = (
                    f"Host memory pressure ({avail_ratio * 100.0:.1f}% free) with worker bloat: "
                    f"RSS={val:.1f}MB (baseline={base:.1f}MB, expansion={expansion:.2f}x)"
                )
            elif (
                self._consecutive_growth_windows >= self.RATCHET_WINDOWS_REQUIRED
                and expansion >= 2.5
                and delta_mb >= 384.0
            ):
                reason = (
                    f"Sustained monotonic RSS ratcheting ({self._consecutive_growth_windows} windows): "
                    f"RSS={val:.1f}MB (baseline={base:.1f}MB, expansion={expansion:.2f}x)"
                )
            if reason and commit_recycle:
                self._recycle_count += 1
                self._last_recycle_reason = reason
                self._last_recycle_time = now
                self._consecutive_growth_windows = 0
            return (bool(reason), reason)

    def record_recycle(self, reason: str, *, now_sec: Optional[float] = None) -> None:
        """入回收原因->確認空閒摘除後遞增計數、記冷卻時戳並歸零棘輪視窗->回None"""
        now = time.monotonic() if now_sec is None else float(now_sec)
        with self._lock:
            self._recycle_count += 1
            self._last_recycle_reason = reason
            self._last_recycle_time = now
            self._consecutive_growth_windows = 0

    def snapshot_telemetry(self, *, live_rss_mb: float = 0.0) -> WorkerMemoryTelemetry:
        """入選配即時RSS->更新樣本並回傳記憶體健康遙測快照->回WorkerMemoryTelemetry"""
        if live_rss_mb > 0.0:
            self.record_sample(live_rss_mb, is_idle=False)
        with self._lock:
            eff_base = max(self._baseline_rss_mb, self.MIN_BASELINE_FLOOR_MB) if self._baseline_rss_mb > 0.0 else 0.0
            return WorkerMemoryTelemetry(
                rss_mb=round(self._current_rss_mb, 1),
                baseline_rss_mb=round(eff_base, 1),
                peak_rss_mb=round(self._peak_rss_mb, 1),
                recycle_count=self._recycle_count,
                last_recycle_reason=self._last_recycle_reason,
            )
