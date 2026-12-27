"""職責：實證偵測背景常駐進程遭沙盒靜默回收（spawn_probe.json），依主機指紋追蹤連續異常消失次數。
信任：spawn_probe.json 屬可損毀觀測資料，嚴防符號連結且所有磁碟 I/O 失敗皆 fail-open 降級。
並發：透過 spawn_probe.lock 跨進程建議鎖序列化讀改寫，並以 atomic_write_json 原子落盤。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import math
import os
import socket
import sys
import time
from typing import Callable, Final, Iterator, Mapping, Optional, Sequence

from core.execution.rpc import DAEMON_ENDPOINT_FILENAME, DAEMON_SUBDIR, probe_daemon_endpoint
from core.execution.runtime import DaemonSpawner
from core.filesystem.fs import (
    FileLock,
    atomic_write_json,
    has_symlink_raw_path,
    is_symlink_or_reparse,
    read_json_dict,
    resolve_contained_subpath,
    try_resolve_contained_subpath,
)
from core.foundation.errors import YscbError
from core.foundation.observability import clamp_wait_sec
from core.foundation.primitives import (
    HostPath,
    JsonObject,
    JsonValue,
    MutableJsonObject,
    require_pure_int,
    safe_real_to_float,
)
from core.foundation.proc import is_process_alive, is_public_env_truthy, spawn_detached

_SPAWN_PROBE_FILENAME: Final[str] = "spawn_probe.json"
_SPAWN_PROBE_LOCK_FILENAME: Final[str] = "spawn_probe.lock"
_DAEMON_LOCK_FILENAME: Final[str] = "daemon.lock"
_SPAWN_LOCK_FILENAME: Final[str] = "spawn.lock"
_SPAWN_LEASE_FILENAME: Final[str] = "spawn_lease.json"
REAP_THRESHOLD: Final[int] = 2


def env_fingerprint() -> str:
    """無參->組當前主機名與平台指紋鍵防跨主機污染->回str"""
    return f"{socket.gethostname()}|{sys.platform}"


@contextmanager
def _probe_file_lock(cache_dir: HostPath) -> Iterator[None]:
    """入cache_dir->盡力取得跨進程spawn_probe.lock(逾時1s降級無鎖)->yield"""
    lock: Optional[FileLock] = None
    acquired = False
    try:
        lock_hp = resolve_contained_subpath(cache_dir, DAEMON_SUBDIR, _SPAWN_PROBE_LOCK_FILENAME)
        lock = FileLock(lock_hp, allow_transitions=False)
        acquired = lock.acquire(blocking=True, timeout_sec=1.0)
    except (OSError, ValueError, YscbError):
        acquired = False
    try:
        yield
    finally:
        if acquired and lock is not None:
            try:
                lock.release()
            except OSError:
                pass


def _load_probe_map(cache_dir: HostPath) -> MutableJsonObject:
    """入cache_dir->無連結讀取spawn_probe.json並於失敗降級空dict->回MutableJsonObject"""
    probe_hp = try_resolve_contained_subpath(cache_dir, DAEMON_SUBDIR, _SPAWN_PROBE_FILENAME)
    if probe_hp is None:
        return {}
    raw_p = str(probe_hp)
    if has_symlink_raw_path(raw_p) or is_symlink_or_reparse(raw_p):
        return {}
    loaded = read_json_dict(probe_hp)
    return dict(loaded) if loaded is not None else {}


def _save_probe_map(cache_dir: HostPath, data: Mapping[str, JsonValue]) -> None:
    """入cache_dir與映射->無連結原子落盤spawn_probe.json(失敗靜默降級)->回None"""
    probe_hp = try_resolve_contained_subpath(cache_dir, DAEMON_SUBDIR, _SPAWN_PROBE_FILENAME)
    if probe_hp is None:
        return
    raw_p = str(probe_hp)
    if has_symlink_raw_path(raw_p) or is_symlink_or_reparse(raw_p):
        return
    try:
        atomic_write_json(probe_hp, data)
    except (OSError, ValueError, YscbError):
        return


@dataclass(frozen=True, slots=True)
class _SpawnProbeEntry:
    """單一主機指紋之背景拉起紀錄與回收計數快照。"""

    pid: int = 0
    spawned_at: float = 0.0
    clean_exit: bool = False
    reaped_count: int = 0


def _parse_probe_entry(data: Mapping[str, JsonValue], fp: str) -> _SpawnProbeEntry:
    """入總表與指紋->安全解析_SpawnProbeEntry->回_SpawnProbeEntry"""
    raw = data.get(fp)
    if not isinstance(raw, Mapping):
        return _SpawnProbeEntry()
    raw_pid = raw.get("pid", 0)
    pid = raw_pid if type(raw_pid) is int and raw_pid > 0 else 0
    try:
        spawned_at = safe_real_to_float(raw.get("spawned_at", 0.0))
        if not math.isfinite(spawned_at) or spawned_at < 0.0:
            spawned_at = 0.0
    except ValueError:
        spawned_at = 0.0
    clean_exit = raw.get("clean_exit") is True
    raw_reaped = raw.get("reaped_count", 0)
    reaped = raw_reaped if type(raw_reaped) is int and raw_reaped > 0 else 0
    return _SpawnProbeEntry(pid=pid, spawned_at=spawned_at, clean_exit=clean_exit, reaped_count=reaped)


def _encode_probe_entry(entry: _SpawnProbeEntry) -> MutableJsonObject:
    """入紀錄快照->封裝為純JSON物件->回MutableJsonObject"""
    return {
        "pid": entry.pid,
        "spawned_at": entry.spawned_at,
        "clean_exit": entry.clean_exit,
        "reaped_count": entry.reaped_count,
    }


def record_spawn(cache_dir: HostPath, pid: int) -> None:
    """入cache_dir與衍生PID->記錄本次背景拉起並清除clean_exit旗標->回None"""
    if not isinstance(cache_dir, HostPath):
        raise ValueError(f"record_spawn.cache_dir must be HostPath, got {cache_dir!r}")
    valid_pid = require_pure_int(pid, "record_spawn.pid", min_val=1)
    fp = env_fingerprint()
    with _probe_file_lock(cache_dir):
        data = _load_probe_map(cache_dir)
        old = _parse_probe_entry(data, fp)
        data[fp] = _encode_probe_entry(
            _SpawnProbeEntry(pid=valid_pid, spawned_at=time.time(), clean_exit=False, reaped_count=old.reaped_count)
        )
        _save_probe_map(cache_dir, data)


def bind_daemon_pid(cache_dir: HostPath, pid: int) -> None:
    """入cache_dir與守護PID->將待定啟動紀錄重綁至實際守護PID->回None"""
    if not isinstance(cache_dir, HostPath):
        raise ValueError(f"bind_daemon_pid.cache_dir must be HostPath, got {cache_dir!r}")
    valid_pid = require_pure_int(pid, "bind_daemon_pid.pid", min_val=1)
    fp = env_fingerprint()
    with _probe_file_lock(cache_dir):
        data = _load_probe_map(cache_dir)
        if fp not in data:
            return
        old = _parse_probe_entry(data, fp)
        if old.clean_exit:
            return
        data[fp] = _encode_probe_entry(
            _SpawnProbeEntry(pid=valid_pid, spawned_at=old.spawned_at, clean_exit=False, reaped_count=old.reaped_count)
        )
        _save_probe_map(cache_dir, data)


def mark_clean_exit(cache_dir: HostPath) -> None:
    """入cache_dir->標記守護正常退出並將當前環境回收計數歸零->回None"""
    if not isinstance(cache_dir, HostPath):
        raise ValueError(f"mark_clean_exit.cache_dir must be HostPath, got {cache_dir!r}")
    fp = env_fingerprint()
    with _probe_file_lock(cache_dir):
        data = _load_probe_map(cache_dir)
        old = _parse_probe_entry(data, fp)
        data[fp] = _encode_probe_entry(
            _SpawnProbeEntry(pid=0, spawned_at=old.spawned_at, clean_exit=True, reaped_count=0)
        )
        _save_probe_map(cache_dir, data)


def _is_daemon_lock_held(cache_dir: HostPath) -> bool:
    """入cache_dir->非阻塞試探daemon.lock是否被活躍守護持有->回bool"""
    lock_hp = try_resolve_contained_subpath(cache_dir, DAEMON_SUBDIR, _DAEMON_LOCK_FILENAME)
    if lock_hp is None:
        return False
    raw_lk = str(lock_hp)
    if not os.path.isfile(raw_lk) or has_symlink_raw_path(raw_lk) or is_symlink_or_reparse(raw_lk):
        return False
    probe_lock = FileLock(lock_hp, allow_transitions=False)
    try:
        if not probe_lock.acquire(blocking=False):
            return True
    except (OSError, YscbError):
        return False
    probe_lock.release()
    return False


def _is_daemon_active(cache_dir: HostPath, workspace_root: Optional[HostPath]) -> bool:
    """入cache_dir與選配workspace_root->優先探端點PID存活再回退daemon.lock檢查->回bool"""
    if workspace_root is not None:
        if probe_daemon_endpoint(cache_dir, workspace_root) is not None:
            return True
    else:
        ep_hp = try_resolve_contained_subpath(cache_dir, DAEMON_SUBDIR, DAEMON_ENDPOINT_FILENAME)
        if ep_hp is not None and not has_symlink_raw_path(str(ep_hp)) and not is_symlink_or_reparse(str(ep_hp)):
            ep_doc = read_json_dict(ep_hp)
            if ep_doc is not None:
                raw_pid = ep_doc.get("pid", 0)
                if type(raw_pid) is int and raw_pid > 0 and is_process_alive(raw_pid):
                    return True
    return _is_daemon_lock_held(cache_dir)


def inspect_spawn_probe(cache_dir: HostPath) -> tuple[bool, int]:
    """入cache_dir->純唯讀檢視當前主機指紋之背景回收熔斷態與次數（零寫入）->回(reaping_paused, reaped_count)"""
    if not isinstance(cache_dir, HostPath):
        raise ValueError(f"inspect_spawn_probe.cache_dir must be HostPath, got {cache_dir!r}")
    fp = env_fingerprint()
    data = _load_probe_map(cache_dir)
    if fp not in data:
        return (False, 0)
    entry = _parse_probe_entry(data, fp)
    return (entry.reaped_count >= REAP_THRESHOLD, entry.reaped_count)


def is_reaping_env(
    cache_dir: HostPath,
    *,
    workspace_root: Optional[HostPath] = None,
    daemon_active: Optional[bool] = None,
) -> bool:
    """入cache_dir->消耗異常死亡紀錄遞增reaped_count並判是否達REAP_THRESHOLD->回bool"""
    if not isinstance(cache_dir, HostPath):
        raise ValueError(f"is_reaping_env.cache_dir must be HostPath, got {cache_dir!r}")
    if workspace_root is not None and not isinstance(workspace_root, HostPath):
        raise ValueError(f"is_reaping_env.workspace_root must be HostPath or None, got {workspace_root!r}")
    fp = env_fingerprint()
    with _probe_file_lock(cache_dir):
        data = _load_probe_map(cache_dir)
        if fp not in data:
            return False
        entry = _parse_probe_entry(data, fp)
        reaped = entry.reaped_count
        if entry.pid > 0 and not entry.clean_exit and not is_process_alive(entry.pid):
            active = daemon_active if daemon_active is not None else _is_daemon_active(cache_dir, workspace_root)
            if not active:
                reaped += 1
                data[fp] = _encode_probe_entry(
                    _SpawnProbeEntry(pid=0, spawned_at=entry.spawned_at, clean_exit=False, reaped_count=reaped)
                )
                _save_probe_map(cache_dir, data)
        return reaped >= REAP_THRESHOLD


def _is_spawn_lease_active(
    lease_data: Optional[JsonObject],
    now_epoch: float,
    cooldown_sec: float,
    *,
    ignore_pid: Optional[int] = None,
) -> bool:
    """入dict/時戳/冷卻秒->驗視窗內且PID存活->回bool"""
    if lease_data is None:
        return False
    ts_raw, pid_raw = lease_data.get("spawned_epoch", 0.0), lease_data.get("pid", 0)
    try:
        last_ts = safe_real_to_float(ts_raw)
    except ValueError:
        return False
    lease_pid = pid_raw if isinstance(pid_raw, int) and not isinstance(pid_raw, bool) else 0
    return (
        math.isfinite(last_ts)
        and lease_pid > 0
        and lease_pid != ignore_pid
        and 0.0 <= (now_epoch - last_ts) < cooldown_sec
        and is_process_alive(lease_pid)
    )


class SingleFlightDaemonSpawner(DaemonSpawner):
    """單飛啟動器,非阻塞spawn鎖與租約防啟動風暴"""

    def __init__(
        self, cache_dir: HostPath, daemon_argv_builder: Callable[[HostPath], Sequence[str]],
        *, lease_cooldown_sec: float = 1.5, sandbox_restricted: bool = False,
    ) -> None:
        """入cache/builder->夾限冷卻秒->回None/拋錯"""
        self._cache_dir, self._argv_builder = cache_dir, daemon_argv_builder
        self._lease_cooldown_sec = clamp_wait_sec(lease_cooldown_sec, allow_inf=False, allow_none=False, label="lease_cooldown_sec")
        self._sandbox_restricted = sandbox_restricted

    def can_spawn_in_environment(self) -> bool:
        """入self->依沙盒旗標與實證背景回收探測判可否拉起->回bool"""
        if self._sandbox_restricted:
            return False
        if is_public_env_truthy("YSCB_FORCE_DAEMON"):
            return True
        return not is_reaping_env(self._cache_dir)

    def try_spawn_background(self, workspace_root: HostPath) -> bool:
        """入root->探端點驗回收探針持spawn鎖拉起並紀錄PID->回bool"""
        if probe_daemon_endpoint(self._cache_dir, workspace_root) is not None:
            return False
        if self._sandbox_restricted:
            return False
        if not is_public_env_truthy("YSCB_FORCE_DAEMON") and is_reaping_env(
            self._cache_dir,
            workspace_root=workspace_root,
            daemon_active=False,
        ):
            return False
        try:
            lock = FileLock(resolve_contained_subpath(self._cache_dir, DAEMON_SUBDIR, _SPAWN_LOCK_FILENAME), allow_transitions=False)
            if not lock.acquire(blocking=False):
                return False
        except (OSError, ValueError, YscbError):
            return False
        try:
            if probe_daemon_endpoint(self._cache_dir, workspace_root) is not None:
                return False
            lease_path = resolve_contained_subpath(self._cache_dir, DAEMON_SUBDIR, _SPAWN_LEASE_FILENAME)
            now_epoch = time.time()
            if _is_spawn_lease_active(read_json_dict(lease_path), now_epoch, self._lease_cooldown_sec):
                return False
            spawned_pid = spawn_detached(list(self._argv_builder(workspace_root)), cwd=workspace_root)
            atomic_write_json(lease_path, {"spawned_epoch": now_epoch, "pid": spawned_pid})
            record_spawn(self._cache_dir, spawned_pid)
            return True
        except (OSError, ValueError, YscbError):
            return False
        finally:
            lock.release()
