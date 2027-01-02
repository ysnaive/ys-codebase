"""職責:守護進程IdleTtlMonitor與組態閘控fixed-delay定時排程器PeriodicTriggerLoop。
信任:持久化排程狀態檔禁止符號連結,組態開關與間隔夾限驗證。
並發:IdleTtlMonitor以Lock護單調時鐘;PeriodicTriggerLoop以Condition護休眠排水與獨立Lock落盤。
"""

from __future__ import annotations

import math
import threading
import time
from typing import Callable, Optional

from core.execution.runtime import ConfigViewPort, RuntimeDispatcher, TaskRouteSpec
from core.filesystem.fs import (
    atomic_write_json,
    has_symlink_raw_path,
    is_symlink_or_reparse,
    read_json_dict,
)
from core.foundation.errors import ErrorCode, ErrorDetail, YscbError, safe_exception_summary
from core.foundation.observability import clamp_positive_sec
from core.foundation.primitives import clamp_wait_sec
from core.foundation.json_strict import JsonObject, MutableJsonObject
from core.foundation.primitives import (
    MAX_SAFE_WAIT_SEC,
    HostPath,
    TaskId,
    require_non_none,
    safe_real_to_float,
)


def normalize_idle_ttl_sec(ttl_sec: Optional[float]) -> Optional[float]:
    """入ttl->拒NaN將非正或inf轉None夾限->回float|None"""
    if ttl_sec is None:
        return None
    f_val = safe_real_to_float(ttl_sec, label="ttl_sec")
    if math.isnan(f_val):
        raise ValueError(f"IdleTtlMonitor ttl_sec must be a real number or None, got {ttl_sec!r}")
    return None if (f_val <= 0.0 or math.isinf(f_val)) else min(MAX_SAFE_WAIT_SEC, f_val)


class IdleTtlMonitor:
    """前景活動單調時鐘計時器,Lock護_last_activity"""

    def __init__(self, ttl_sec: Optional[float]) -> None:
        """入ttl->正規化記初始monotonic->回None/拋錯"""
        self._ttl_sec = normalize_idle_ttl_sec(ttl_sec)
        self._lock = threading.Lock()
        self._last_activity = time.monotonic()

    @property
    def ttl_sec(self) -> Optional[float]:
        """入self->讀_ttl_sec->回float|None"""
        return self._ttl_sec

    def record_external_activity(self) -> None:
        """入self->加鎖刷_last_activity->回None"""
        with self._lock:
            self._last_activity = time.monotonic()

    def remaining_sec(self) -> Optional[float]:
        """入self->算單調時鐘非負剩餘秒->回float|None"""
        if self._ttl_sec is None:
            return None
        with self._lock:
            elapsed = time.monotonic() - self._last_activity
        return max(0.0, self._ttl_sec - elapsed)

    def is_expired(self) -> bool:
        """入self->判啟用計時且剩餘歸零->回bool"""
        rem = self.remaining_sec()
        return rem is not None and rem <= 0.0


class PeriodicTriggerLoop:
    """組態閘控fixed-delay排程器,Condition護休眠排水與獨立鎖落盤UTC基準"""

    def __init__(
        self,
        *,
        dispatcher: RuntimeDispatcher,
        config_view: Optional[ConfigViewPort],
        can_run_background: Callable[[], bool],
        execute_periodic_task: Callable[[TaskId], None],
        can_run_task: Optional[Callable[[TaskId], bool]] = None,
        on_error: Optional[Callable[[ErrorDetail], None]] = None,
        state_path: Optional[HostPath] = None,
    ) -> None:
        """入dispatcher/cfg/回呼/state_path->建_cond/_persist_lock/到期dict/在途set->回None"""
        if state_path is not None and not isinstance(state_path, HostPath):
            raise ValueError(f"PeriodicTriggerLoop.state_path must be HostPath or None, got {state_path!r}")
        self._dispatcher, self._config_view = dispatcher, config_view
        self._can_run_bg, self._can_run_task, self._exec_periodic, self._on_error = (
            can_run_background,
            can_run_task,
            execute_periodic_task,
            on_error,
        )
        self._state_path = state_path
        self._persist_lock = threading.Lock()
        self._cond = threading.Condition()
        self._wake_seq, self._stopped, self._starting = 0, True, False
        self._next_due: dict[TaskId, float] = {}
        self._last_base: dict[TaskId, float] = {}
        self._last_done_utc: dict[TaskId, float] = {}
        self._in_flight: set[TaskId] = set()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """入self->冪等算排程啟執行緒->回None/拋錯"""
        with self._cond:
            if (self._thread is not None and self._thread.is_alive()) or self._starting:
                return
            self._stopped, self._starting = False, True
        try:
            self.refresh_schedules()
        except BaseException:
            with self._cond:
                self._starting = False
            raise
        with self._cond:
            self._starting = False
            if self._stopped or (self._thread is not None and self._thread.is_alive()):
                return
            t = threading.Thread(target=self._loop, name="yscb-periodic-loop", daemon=True)
            try:
                t.start()
            except BaseException:
                self._stopped, self._thread = True, None
                raise
            self._thread = t

    def refresh_schedules(self) -> None:
        """入self->鎖外載入持久化UTC基準與路由重算_next_due喚醒->回None"""
        now, now_utc = time.monotonic(), time.time()
        specs = self._dispatcher.list_route_specs()
        persisted_utc = self._load_persisted_state()
        with self._cond:
            seen_ids: set[TaskId] = set()
            for spec in specs:
                if spec.periodic is None:
                    continue
                seen_ids.add(spec.task_id)
                persisted_ts = persisted_utc.get(spec.task_id)
                if persisted_ts is not None:
                    prev_ts = self._last_done_utc.get(spec.task_id)
                    if prev_ts is None or persisted_ts > prev_ts:
                        self._last_done_utc[spec.task_id] = persisted_ts
                enabled, interval = self._resolve_periodic_config(spec)
                if not enabled:
                    self._next_due.pop(spec.task_id, None)
                    self._last_base.pop(spec.task_id, None)
                elif spec.task_id not in self._in_flight:
                    base = self._last_base.get(spec.task_id)
                    if base is not None:
                        self._next_due[spec.task_id] = max(now, base + interval)
                    else:
                        last_done_utc = persisted_utc.get(spec.task_id)
                        if last_done_utc is None or last_done_utc > now_utc + 1.0:
                            self._next_due[spec.task_id] = now
                        else:
                            remaining = (last_done_utc + interval) - now_utc
                            if remaining > 0.0:
                                clamped_rem = min(interval, remaining)
                                self._next_due[spec.task_id] = now + clamped_rem
                                self._last_base[spec.task_id] = now - (interval - clamped_rem)
                            else:
                                self._next_due[spec.task_id] = now
            for stale_tid in tuple(self._next_due.keys() | self._last_base.keys() | self._last_done_utc.keys()):
                if stale_tid not in seen_ids:
                    self._next_due.pop(stale_tid, None)
                    self._last_base.pop(stale_tid, None)
                    self._last_done_utc.pop(stale_tid, None)
            self._wake_seq += 1
            self._cond.notify_all()

    def snapshot_schedules(self) -> tuple[JsonObject, ...]:
        """入self->無磁碟I/O彙整全部@periodic排程狀態並依task_id升冪排序->回tuple[JsonObject,...]"""
        specs = [s for s in self._dispatcher.list_route_specs() if s.periodic is not None]
        if not specs:
            return ()
        resolved: list[tuple[TaskId, bool, float]] = []
        for spec in specs:
            enabled, interval = self._resolve_periodic_config(spec)
            resolved.append((spec.task_id, enabled, interval))
        resolved.sort(key=lambda item: str(item[0]))
        with self._cond:
            now = time.monotonic()
            in_flight_copy = frozenset(self._in_flight)
            next_due_copy = dict(self._next_due)
            last_done_copy = dict(self._last_done_utc)
        rows: list[JsonObject] = []
        for tid, enabled, interval in resolved:
            is_in_flight = tid in in_flight_copy
            done_utc = last_done_copy.get(tid)
            due_at = next_due_copy.get(tid)
            next_due_in: Optional[float] = (
                round(max(0.0, due_at - now), 3)
                if (enabled and not is_in_flight and due_at is not None)
                else None
            )
            rows.append(
                {
                    "task_id": str(tid),
                    "enabled": enabled,
                    "interval_sec": round(interval, 3),
                    "in_flight": is_in_flight,
                    "last_completed_utc_ms": int(done_utc * 1000.0) if done_utc is not None else None,
                    "next_due_in_sec": next_due_in,
                }
            )
        return tuple(rows)

    def has_long_period_task(self, idle_ttl_sec: float) -> bool:
        """入idle_ttl_sec->查是否存在已啟用且週期嚴格大於idle_ttl_sec之任務->回bool"""
        ttl_val = safe_real_to_float(idle_ttl_sec, label="idle_ttl_sec")
        if math.isnan(ttl_val) or ttl_val <= 0.0 or math.isinf(ttl_val):
            return False
        for spec in self._dispatcher.list_route_specs():
            if spec.periodic is None:
                continue
            enabled, interval = self._resolve_periodic_config(spec)
            if enabled and interval > ttl_val:
                return True
        return False

    def _load_persisted_state(self) -> dict[TaskId, float]:
        """入self->於_cond外持_persist_lock無連結讀取periodic_state.json(fail-open)->回dict"""
        if self._state_path is None:
            return {}
        with self._persist_lock:
            raw_path = str(self._state_path)
            if has_symlink_raw_path(raw_path) or is_symlink_or_reparse(raw_path):
                return {}
            raw_doc = read_json_dict(self._state_path)
            if raw_doc is None:
                return {}
            loaded: dict[TaskId, float] = {}
            for raw_tid, raw_ts in raw_doc.items():
                if type(raw_tid) is not str or isinstance(raw_ts, bool) or not isinstance(raw_ts, (int, float)):
                    continue
                try:
                    tid = TaskId(raw_tid)
                    ts_val = safe_real_to_float(raw_ts)
                except ValueError:
                    continue
                if math.isfinite(ts_val) and ts_val > 0.0:
                    loaded[tid] = ts_val
            return loaded

    def _persist_task_done_utc(self, task_id: TaskId, done_utc: float) -> None:
        """入id/utc->於_cond外持_persist_lock原子寫入periodic_state.json(fail-open)->回None"""
        if self._state_path is None or not math.isfinite(done_utc) or done_utc <= 0.0:
            return
        with self._persist_lock:
            try:
                raw_path = str(self._state_path)
                if has_symlink_raw_path(raw_path) or is_symlink_or_reparse(raw_path):
                    return
                existing = read_json_dict(self._state_path)
                payload: MutableJsonObject = {}
                if existing is not None:
                    for raw_tid, raw_ts in existing.items():
                        if type(raw_tid) is not str or isinstance(raw_ts, bool) or not isinstance(raw_ts, (int, float)):
                            continue
                        try:
                            norm_tid = str(TaskId(raw_tid))
                            ts_val = safe_real_to_float(raw_ts)
                        except ValueError:
                            continue
                        if math.isfinite(ts_val) and ts_val > 0.0:
                            payload[norm_tid] = ts_val
                payload[str(task_id)] = done_utc
                atomic_write_json(self._state_path, payload)
            except (OSError, ValueError, YscbError):
                return

    def wake(self) -> None:
        """入self->加鎖增_wake_seq並notify_all->回None"""
        with self._cond:
            self._wake_seq += 1
            self._cond.notify_all()

    def stop(self, *, drain_timeout_sec: float = 3.0) -> None:
        """入逾時秒->標停止join並限時等_in_flight->回None"""
        safe_drain = clamp_wait_sec(drain_timeout_sec, min_sec=0.05, allow_inf=False, allow_none=False, label="drain_timeout_sec")
        with self._cond:
            self._stopped = True
            self._cond.notify_all()
            t, self._thread = self._thread, None
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.0)
        deadline = time.monotonic() + safe_drain
        with self._cond:
            while self._in_flight and time.monotonic() < deadline:
                self._cond.wait(timeout=0.02)

    def _emit_error(self, message: str, *, source_task: Optional[str] = None) -> None:
        """入msg/任務->封裝BUSINESS_FAILURE交回呼->回None"""
        if self._on_error is not None:
            self._on_error(ErrorDetail(ErrorCode.BUSINESS_FAILURE, message, source_task=source_task))

    def _resolve_periodic_config(self, spec: TaskRouteSpec) -> tuple[bool, float]:
        """入spec->查組態開關與間隔夾限->回(bool,float)"""
        p = require_non_none(spec.periodic)
        mod_id = spec.task_id.module_id
        enabled = (
            True
            if p.enabled_config_key is None
            else (self._config_view is not None and self._config_view.get_module_value(mod_id, p.enabled_config_key, False) is True)
        )
        interval = clamp_positive_sec(p.default_interval_sec, min_sec=0.05, max_sec=604800.0, default_sec=60.0)
        if p.interval_config_key is not None and self._config_view is not None:
            raw_iv = self._config_view.get_module_value(mod_id, p.interval_config_key, interval)
            if (
                not isinstance(raw_iv, bool)
                and isinstance(raw_iv, (int, float))
                and math.isfinite(safe_real_to_float(raw_iv))
                and safe_real_to_float(raw_iv) > 0.0
            ):
                interval = clamp_positive_sec(raw_iv, min_sec=0.05, max_sec=604800.0, default_sec=interval)
        return (enabled, interval)

    def _loop(self) -> None:
        """入self->等到期開執行緒跑並隔離異常->回None"""
        while True:
            with self._cond:
                if self._stopped:
                    return
            try:
                due_list = self._wait_and_pop_due_specs()
            except (Exception, SystemExit, GeneratorExit) as exc:
                self._emit_error(f"Periodic scheduler poll failed: {safe_exception_summary(exc)}")
                time.sleep(0.05)
                continue
            for spec in due_list:
                try:
                    threading.Thread(
                        target=self._run_periodic_once,
                        args=(spec,),
                        name=f"yscb-periodic-{spec.task_id}",
                        daemon=True,
                    ).start()
                except BaseException as exc:
                    with self._cond:
                        self._in_flight.discard(spec.task_id)
                        self._cond.notify_all()
                    if not isinstance(exc, Exception):
                        raise
                    self._emit_error(
                        f"Periodic thread spawn failed for '{spec.task_id}': {safe_exception_summary(exc)}",
                        source_task=str(spec.task_id),
                    )

    def _wait_and_pop_due_specs(self) -> list[TaskRouteSpec]:
        """入self->核序號休眠或彈到期入_in_flight->回list"""
        with self._cond:
            snap_seq = self._wake_seq
        runnable = (
            {
                s.task_id: s
                for s in self._dispatcher.list_route_specs()
                if s.periodic is not None
                and (self._can_run_task is None or self._can_run_task(s.task_id))
                and self._resolve_periodic_config(s)[0]
            }
            if self._can_run_bg()
            else {}
        )
        with self._cond:
            if self._stopped or self._wake_seq != snap_seq:
                return []
            eligible_dues = [due_at for tid, due_at in self._next_due.items() if tid in runnable and tid not in self._in_flight]
            if not eligible_dues:
                self._cond.wait(timeout=3600.0 if self._next_due else None)
                return []
            now = time.monotonic()
            wait_sec = min(eligible_dues) - now
            if wait_sec > 0:
                self._cond.wait(timeout=min(wait_sec, 3600.0))
                return []
            due_specs: list[TaskRouteSpec] = []
            for tid, due_at in list(self._next_due.items()):
                if now >= due_at and tid not in self._in_flight and tid in runnable:
                    self._next_due.pop(tid, None)
                    self._in_flight.add(tid)
                    due_specs.append(runnable[tid])
            return due_specs

    def _run_periodic_once(self, spec: TaskRouteSpec) -> None:
        """入spec->跑回呼、鎖外原子落盤UTC並fixed-delay重算_next_due->回None"""
        try:
            self._exec_periodic(spec.task_id)
        except (Exception, SystemExit, GeneratorExit) as exc:
            self._emit_error(f"Periodic task '{spec.task_id}' raised: {safe_exception_summary(exc)}", source_task=str(spec.task_id))
        finally:
            done_utc = time.time()
            self._persist_task_done_utc(spec.task_id, done_utc)
            while True:
                with self._cond:
                    snap_seq = self._wake_seq
                try:
                    latest = next((s for s in self._dispatcher.list_route_specs() if s.task_id == spec.task_id and s.periodic is not None), None)
                    enabled, interval = (False, 0.0) if latest is None else self._resolve_periodic_config(latest)
                except (Exception, SystemExit, GeneratorExit) as exc:
                    self._emit_error(f"Post-periodic schedule refresh failed for '{spec.task_id}': {safe_exception_summary(exc)}", source_task=str(spec.task_id))
                    p = spec.periodic
                    enabled, interval = (False, 0.0) if p is None else (p.enabled_config_key is None, clamp_positive_sec(p.default_interval_sec, min_sec=0.05, max_sec=604800.0, default_sec=60.0))
                with self._cond:
                    if self._wake_seq != snap_seq:
                        continue
                    self._in_flight.discard(spec.task_id)
                    if math.isfinite(done_utc) and done_utc > 0.0:
                        self._last_done_utc[spec.task_id] = done_utc
                    done_now = time.monotonic()
                    if enabled and not self._stopped:
                        self._last_base[spec.task_id], self._next_due[spec.task_id] = done_now, done_now + interval
                    else:
                        self._next_due.pop(spec.task_id, None)
                        self._last_base.pop(spec.task_id, None)
                    self._wake_seq += 1
                    self._cond.notify_all()
                    break
