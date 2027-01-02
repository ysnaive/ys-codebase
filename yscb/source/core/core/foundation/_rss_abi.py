"""跨平台進程常駐記憶體（RSS）底層 ABI 原語（統一正規化為 KiB）。

職責邊界：
- 負責：提供 Win32 `K32GetProcessMemoryInfo`、macOS `proc_pidinfo(PROC_PIDTASKINFO)` 與 Linux `/proc/<pid|self>/status` 之單一底層實作，供 `profiler/rss.py` 與 `proc.py` 共用，維持 `profiler` 零反向依賴 `proc`。
- 不負責：進程樹監管、宿主總記憶體查詢或剖析樹會話。
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Final

from core.foundation.primitives import IS_WINDOWS

_WIN_PROCESS_QUERY_LIMITED_INFORMATION: Final[int] = 0x1000
_WIN_PROCESS_VM_READ: Final[int] = 0x0010
_DARWIN_PROC_PIDTASKINFO: Final[int] = 4

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    class _WinProcessMemoryCounters(ctypes.Structure):
        """Win32 PROCESS_MEMORY_COUNTERS 結構映射，欄位順序與寬度對齊 psapi/kernel32 C ABI。"""

        _fields_ = (
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        )

    _RSS_K32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _RSS_GET_CURRENT_PROC = _RSS_K32.GetCurrentProcess
    _RSS_GET_CURRENT_PROC.argtypes = ()
    _RSS_GET_CURRENT_PROC.restype = wintypes.HANDLE

    _RSS_OPEN_PROC = _RSS_K32.OpenProcess
    _RSS_OPEN_PROC.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _RSS_OPEN_PROC.restype = wintypes.HANDLE

    _RSS_CLOSE_HANDLE = _RSS_K32.CloseHandle
    _RSS_CLOSE_HANDLE.argtypes = (wintypes.HANDLE,)
    _RSS_CLOSE_HANDLE.restype = wintypes.BOOL

    _RSS_K32_MEM_INFO = _RSS_K32.K32GetProcessMemoryInfo
    _RSS_K32_MEM_INFO.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_WinProcessMemoryCounters),
        wintypes.DWORD,
    )
    _RSS_K32_MEM_INFO.restype = wintypes.BOOL
elif sys.platform == "darwin":
    import ctypes
    import resource

    class _DarwinProcTaskInfo(ctypes.Structure):
        _fields_ = (
            ("pti_virtual_size", ctypes.c_uint64),
            ("pti_resident_size", ctypes.c_uint64),
            ("pti_total_user", ctypes.c_uint64),
            ("pti_total_system", ctypes.c_uint64),
            ("pti_threads_user", ctypes.c_uint64),
            ("pti_threads_system", ctypes.c_uint64),
            ("pti_policy", ctypes.c_int32),
            ("pti_faults", ctypes.c_int32),
            ("pti_pageins", ctypes.c_int32),
            ("pti_cow_faults", ctypes.c_int32),
            ("pti_messages_sent", ctypes.c_int32),
            ("pti_messages_received", ctypes.c_int32),
            ("pti_syscalls_mach", ctypes.c_int32),
            ("pti_syscalls_unix", ctypes.c_int32),
            ("pti_csw", ctypes.c_int32),
            ("pti_threadnum", ctypes.c_int32),
            ("pti_numrunning", ctypes.c_int32),
            ("pti_priority", ctypes.c_int32),
        )

    _RSS_DARWIN_LIBSYS = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    _RSS_DARWIN_PROC_PIDINFO = _RSS_DARWIN_LIBSYS.proc_pidinfo
    _RSS_DARWIN_PROC_PIDINFO.argtypes = (
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint64,
        ctypes.c_void_p,
        ctypes.c_int,
    )
    _RSS_DARWIN_PROC_PIDINFO.restype = ctypes.c_int
else:
    import resource


def _read_linux_proc_status_rss_kb(proc_segment: str) -> int:
    """讀取 `/proc/<proc_segment>/status` 之 `VmRSS:` 欄位（KiB）；失敗回傳 `0`。"""
    try:
        raw = Path(f"/proc/{proc_segment}/status").read_bytes()
    except OSError:
        return 0
    pos = raw.find(b"\nVmRSS:")
    if pos >= 0:
        line_end = raw.find(b"\n", pos + 7)
        parts = raw[pos + 7 : line_end if line_end >= 0 else len(raw)].split()
        if parts and parts[0].isdigit():
            return max(0, int(parts[0]))
        return 0
    if raw.startswith(b"VmRSS:"):
        line_end = raw.find(b"\n")
        parts = raw[6 : line_end if line_end >= 0 else len(raw)].split()
        if parts and parts[0].isdigit():
            return max(0, int(parts[0]))
    return 0


def _read_linux_self_statm_rss_kb() -> int:
    """於 `/proc/self/status` 不可用時，改讀 `/proc/self/statm` 乘以頁大小換算 KiB。"""
    try:
        statm_parts = Path("/proc/self/statm").read_bytes().split()
        if len(statm_parts) >= 2 and statm_parts[1].isdigit():
            page_size = os.sysconf("SC_PAGE_SIZE")
            return max(0, (int(statm_parts[1]) * int(page_size)) // 1024)
    except (OSError, ValueError, AttributeError):
        pass
    return 0


def _read_windows_handle_rss_kb(handle: object) -> int:
    """以既得 Win32 進程句柄讀取 `WorkingSetSize // 1024`（KiB）。"""
    if not IS_WINDOWS:
        return 0
    try:
        counters = _WinProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        if _RSS_K32_MEM_INFO(handle, ctypes.byref(counters), counters.cb):
            return max(0, int(counters.WorkingSetSize) // 1024)
    except OSError:
        pass
    return 0


def _read_darwin_pid_rss_kb(pid: int) -> int:
    """於 macOS 經 `proc_pidinfo(PROC_PIDTASKINFO)` 讀取目標進程即時駐留記憶體（KiB）。"""
    if sys.platform != "darwin":
        return 0
    tinfo = _DarwinProcTaskInfo()
    sz = ctypes.sizeof(tinfo)
    ret = int(_RSS_DARWIN_PROC_PIDINFO(pid, _DARWIN_PROC_PIDTASKINFO, 0, ctypes.byref(tinfo), sz))
    if ret == sz:
        return max(0, int(tinfo.pti_resident_size) // 1024)
    return 0


def read_current_process_rss_kb() -> int:
    """跨平台讀取當前進程即時 RSS（KiB）；macOS 優先取即時 `proc_pidinfo` 並以 `getrusage` 保底，異常一律 fail-open 回傳 `0`。"""
    if IS_WINDOWS:
        try:
            return _read_windows_handle_rss_kb(_RSS_GET_CURRENT_PROC())
        except OSError:
            return 0
    if sys.platform == "darwin":
        cur_rss = _read_darwin_pid_rss_kb(os.getpid())
        if cur_rss > 0:
            return cur_rss
    elif sys.platform.startswith("linux"):
        linux_rss = _read_linux_proc_status_rss_kb("self")
        if linux_rss <= 0:
            linux_rss = _read_linux_self_statm_rss_kb()
        if linux_rss > 0:
            return linux_rss
    try:
        max_rss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except (OSError, ValueError):
        return 0
    if max_rss <= 0:
        return 0
    # Why: macOS getrusage.ru_maxrss 單位為 Bytes，而 Linux 與 BSD 為 KiB，必須按平台正規化
    return max_rss // 1024 if sys.platform == "darwin" else max_rss


def read_target_pid_rss_kb(pid: int) -> int:
    """跨平台讀取指定 PID 之即時常駐記憶體（KiB）；無效 PID 或不可讀時 fail-open 回傳 `0`。"""
    max_pid = 0xFFFFFFFF if IS_WINDOWS else 0x7FFFFFFF
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 or pid > max_pid:
        return 0
    if IS_WINDOWS:
        handle = _RSS_OPEN_PROC(_WIN_PROCESS_QUERY_LIMITED_INFORMATION | _WIN_PROCESS_VM_READ, False, pid)
        if not handle:
            handle = _RSS_OPEN_PROC(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return 0
        try:
            return _read_windows_handle_rss_kb(handle)
        finally:
            _RSS_CLOSE_HANDLE(handle)
    if sys.platform == "darwin":
        return _read_darwin_pid_rss_kb(pid)
    if sys.platform.startswith("linux"):
        return _read_linux_proc_status_rss_kb(str(pid))
    return 0
