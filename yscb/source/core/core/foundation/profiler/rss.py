"""跨平台當前進程常駐記憶體（RSS）探測原語（統一正規化為 KiB）。

職責邊界：
- 負責：跨平台讀取當前進程 RSS（Linux `/proc/self/status` 與 `/proc/self/statm`、Windows `K32GetProcessMemoryInfo`、POSIX `resource.getrusage`），異常一律 fail-open 回傳 `0`。
- 不負責：跨 PID 進程樹監控（歸屬 `proc.py`）。
"""

from __future__ import annotations

import os
from pathlib import Path
import sys

from core.foundation.primitives import IS_WINDOWS

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    class _WinProcessMemoryCounters(ctypes.Structure):
        """Win32 PROCESS_MEMORY_COUNTERS 結構映射。Post-init Invariants：欄位順序與寬度嚴格對齊 psapi/kernel32 C ABI。"""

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

    _PROF_K32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _PROF_GET_CURRENT_PROC = _PROF_K32.GetCurrentProcess
    _PROF_GET_CURRENT_PROC.argtypes = ()
    _PROF_GET_CURRENT_PROC.restype = wintypes.HANDLE
    _PROF_K32_MEM_INFO = _PROF_K32.K32GetProcessMemoryInfo
    _PROF_K32_MEM_INFO.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_WinProcessMemoryCounters),
        wintypes.DWORD,
    )
    _PROF_K32_MEM_INFO.restype = wintypes.BOOL
else:
    import resource


def _read_linux_rss_kb() -> int:
    """輸入前提：無參數，預期於 Linux 環境呼叫。核心轉換與 I/O：優先讀取 `/proc/self/status` 之 `VmRSS`（KiB），失敗則退回 `/proc/self/statm` 乘以分頁大小轉為 KiB。回傳保證與拋錯條件：回傳非負純 `int`，任何異常均 fail-open 回傳 `0`。"""
    try:
        raw = Path("/proc/self/status").read_bytes()
        pos = raw.find(b"\nVmRSS:")
        if pos >= 0:
            line_end = raw.find(b"\n", pos + 7)
            parts = raw[pos + 7 : line_end if line_end >= 0 else len(raw)].split()
            if parts and parts[0].isdigit():
                return int(parts[0])
        elif raw.startswith(b"VmRSS:"):
            line_end = raw.find(b"\n")
            parts = raw[6 : line_end if line_end >= 0 else len(raw)].split()
            if parts and parts[0].isdigit():
                return int(parts[0])
    except OSError:
        pass
    try:
        statm_parts = Path("/proc/self/statm").read_bytes().split()
        if len(statm_parts) >= 2 and statm_parts[1].isdigit():
            page_size = os.sysconf("SC_PAGE_SIZE")
            return max(0, (int(statm_parts[1]) * int(page_size)) // 1024)
    except (OSError, ValueError, AttributeError):
        pass
    return 0


def _read_windows_rss_kb() -> int:
    """輸入前提：無參數，非 Windows 立即短路。核心轉換與 I/O：透過 `K32GetProcessMemoryInfo` 讀取 `WorkingSetSize` 並整除 `1024` 轉為 KiB。回傳保證與拋錯條件：回傳非負純 `int`，失敗時 fail-open 回傳 `0`。"""
    if not IS_WINDOWS:
        return 0
    try:
        counters = _WinProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        handle = _PROF_GET_CURRENT_PROC()
        if _PROF_K32_MEM_INFO(handle, ctypes.byref(counters), counters.cb):
            return max(0, int(counters.WorkingSetSize) // 1024)
    except OSError:
        pass
    return 0


def read_process_rss_kb() -> int:
    """輸入前提：無參數，跨平台隨時可呼叫。核心轉換與 I/O：Windows 委派 `_read_windows_rss_kb`，Linux 優先讀 `/proc` 失敗退回 `getrusage`，macOS 將 `ru_maxrss`（Bytes）整除 `1024`、其餘 POSIX 原值保留為 KiB。回傳保證與拋錯條件：回傳非負純 `int`（KiB），絕不拋出例外。"""
    if IS_WINDOWS:
        return _read_windows_rss_kb()
    if sys.platform.startswith("linux"):
        linux_rss = _read_linux_rss_kb()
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
