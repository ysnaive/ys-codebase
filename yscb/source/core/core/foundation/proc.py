"""跨平台子進程樹監管、脫離式背景常駐進程啟動、防偽存活探測與主執行緒無鎖訊號協調原語。

職責邊界：
- 負責：跨平台受監管子進程樹（`ManagedProcessTree`）、脫離父樹連坐之獨立背景進程衍生（`spawn_detached`）、排除殭屍態與退出碼偽裝之存活探測（`is_process_alive`）、防 PID 重用之啟動時間指紋（`get_process_start_tag`）、無鎖訊號攔截守衛（`SignalWakeupGuard`），以及受控公開環境讀取與隔離 Python 子進程環境建構（`build_isolated_python_env`）。
- 不負責：高階任務排程、RPC 協定編解碼、飛行日誌輪替，亦不自動背景排空 `capture_output=True` 管道。

信任等級：
- 外部與 OS 邊界入口：`is_process_alive` 與 `get_process_start_tag` 對非法參數或已消亡 PID 靜默回傳 `False`/`None`；`ManagedProcessTree` 與 `spawn_detached` 強制驗證 `HostPath`、純 `str` 參數與 UTF-8 環境映射並剝離啟動器劫持變數；環境讀取函式實施白名單過濾與 URL 憑證脫敏。

並發、訊號與跨平台資源釋放不變量：
- `0 ResourceWarning` 確定性回收：所有根 `Popen` 與標準管道皆冪等收割關閉；Windows 綁定 `KILL_ON_JOB_CLOSE` Job Object，POSIX 結合進程組、`WNOWAIT`、`_YSCB_TREE_ID` 與啟動時間戳精準連坐擊殺並豁免合法脫離進程；`SignalWakeupGuard` C handler 無鎖推入 `SimpleQueue`，並於釋放註冊鎖後才 `join` 工作執行緒防死鎖。
"""

from __future__ import annotations

from dataclasses import dataclass
import errno
import json
import math
import os
from pathlib import Path
from queue import SimpleQueue
import signal
import subprocess
import sys
import _thread
import threading
import time
from typing import BinaryIO, Callable, ClassVar, Final, Mapping, Optional, Sequence, cast
import uuid

from core.foundation.errors import safe_exception_summary
from core.foundation.primitives import (
    FORCE_FLIGHT_LOGS_ENV_KEY,
    IS_WINDOWS,
    PUBLIC_ENV_ALLOWLIST,
    PUBLIC_TEST_SANDBOX_ENV_KEY,
    PYTHON_LAUNCHER_HIJACK_ENV_KEYS,
    TEST_SANDBOX_ENV_KEY,
    TREE_ID_ENV_KEY,
    HostPath,
    _HIJACK_ENV_UPPER,
    _scrub_inline_url_credentials,
    clamp_wait_sec,
    extract_toolchain_env,
    invoke_observer_safely,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    require_typed_tuple,
    safe_real_to_float,
)

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    class _JobObjectBasicLimitInfo(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        )

    class _IoCounters(ctypes.Structure):
        _fields_ = (
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        )

    class _JobObjectExtendedLimitInfo(ctypes.Structure):
        _fields_ = (
            ("BasicLimitInformation", _JobObjectBasicLimitInfo),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        )

    _WIN_K32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _WIN_OPEN_PROC = _WIN_K32.OpenProcess
    _WIN_OPEN_PROC.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _WIN_OPEN_PROC.restype = wintypes.HANDLE

    _WIN_CLOSE_HANDLE = _WIN_K32.CloseHandle
    _WIN_CLOSE_HANDLE.argtypes = (wintypes.HANDLE,)
    _WIN_CLOSE_HANDLE.restype = wintypes.BOOL

    _WIN_WAIT_SINGLE = _WIN_K32.WaitForSingleObject
    _WIN_WAIT_SINGLE.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _WIN_WAIT_SINGLE.restype = wintypes.DWORD

    _WIN_GET_EXIT = _WIN_K32.GetExitCodeProcess
    _WIN_GET_EXIT.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    _WIN_GET_EXIT.restype = wintypes.BOOL

    _WIN_GET_TIMES = _WIN_K32.GetProcessTimes
    _WIN_GET_TIMES.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    )
    _WIN_GET_TIMES.restype = wintypes.BOOL

    _WIN_CREATE_JOB = _WIN_K32.CreateJobObjectW
    _WIN_CREATE_JOB.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    _WIN_CREATE_JOB.restype = wintypes.HANDLE

    _WIN_SET_JOB_INFO = _WIN_K32.SetInformationJobObject
    _WIN_SET_JOB_INFO.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _WIN_SET_JOB_INFO.restype = wintypes.BOOL

    _WIN_ASSIGN_JOB = _WIN_K32.AssignProcessToJobObject
    _WIN_ASSIGN_JOB.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _WIN_ASSIGN_JOB.restype = wintypes.BOOL

    _WIN_TERM_JOB = _WIN_K32.TerminateJobObject
    _WIN_TERM_JOB.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _WIN_TERM_JOB.restype = wintypes.BOOL

    _WIN_QUERY_JOB_INFO = _WIN_K32.QueryInformationJobObject
    _WIN_QUERY_JOB_INFO.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    _WIN_QUERY_JOB_INFO.restype = wintypes.BOOL

    class _JobObjectBasicProcessIdList(ctypes.Structure):
        _fields_ = (
            ("NumberOfAssignedProcesses", wintypes.DWORD),
            ("NumberOfProcessIdsInList", wintypes.DWORD),
            ("ProcessIdList", ctypes.c_size_t * 64),
        )

    _WIN_GET_CONSOLE_WINDOW = _WIN_K32.GetConsoleWindow
    _WIN_GET_CONSOLE_WINDOW.argtypes = ()
    _WIN_GET_CONSOLE_WINDOW.restype = wintypes.HWND

    _WIN_GEN_CTRL_EVENT = _WIN_K32.GenerateConsoleCtrlEvent
    _WIN_GEN_CTRL_EVENT.argtypes = (wintypes.DWORD, wintypes.DWORD)
    _WIN_GEN_CTRL_EVENT.restype = wintypes.BOOL

    _WIN_NTDLL = ctypes.WinDLL("ntdll", use_last_error=True)
    _WIN_RESUME_PROC = _WIN_NTDLL.NtResumeProcess
    _WIN_RESUME_PROC.argtypes = (wintypes.HANDLE,)
    _WIN_RESUME_PROC.restype = wintypes.LONG

    class _WinProcessMemoryCounters(ctypes.Structure):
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

    class _WinMemoryStatusEx(ctypes.Structure):
        _fields_ = (
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_uint64),
            ("ullAvailPhys", ctypes.c_uint64),
            ("ullTotalPageFile", ctypes.c_uint64),
            ("ullAvailPageFile", ctypes.c_uint64),
            ("ullTotalVirtual", ctypes.c_uint64),
            ("ullAvailVirtual", ctypes.c_uint64),
            ("ullAvailExtendedVirtual", ctypes.c_uint64),
        )

    _WIN_K32_MEM_INFO = _WIN_K32.K32GetProcessMemoryInfo
    _WIN_K32_MEM_INFO.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_WinProcessMemoryCounters),
        wintypes.DWORD,
    )
    _WIN_K32_MEM_INFO.restype = wintypes.BOOL

    _WIN_GLOBAL_MEM_STATUS_EX = _WIN_K32.GlobalMemoryStatusEx
    _WIN_GLOBAL_MEM_STATUS_EX.argtypes = (ctypes.POINTER(_WinMemoryStatusEx),)
    _WIN_GLOBAL_MEM_STATUS_EX.restype = wintypes.BOOL
elif sys.platform == "darwin":
    import ctypes

    class _DarwinProcBsdInfo(ctypes.Structure):
        _fields_ = (
            ("pbi_flags", ctypes.c_uint32),
            ("pbi_status", ctypes.c_uint32),
            ("pbi_xstatus", ctypes.c_uint32),
            ("pbi_pid", ctypes.c_uint32),
            ("pbi_ppid", ctypes.c_uint32),
            ("pbi_uid", ctypes.c_uint32),
            ("pbi_gid", ctypes.c_uint32),
            ("pbi_ruid", ctypes.c_uint32),
            ("pbi_rgid", ctypes.c_uint32),
            ("pbi_svuid", ctypes.c_uint32),
            ("pbi_svgid", ctypes.c_uint32),
            ("rfu_1", ctypes.c_uint32),
            ("pbi_comm", ctypes.c_char * 16),
            ("pbi_name", ctypes.c_char * 32),
            ("pbi_nfiles", ctypes.c_uint32),
            ("pbi_pgid", ctypes.c_uint32),
            ("pbi_pjobc", ctypes.c_uint32),
            ("e_tdev", ctypes.c_uint32),
            ("e_tpgid", ctypes.c_uint32),
            ("pbi_nice", ctypes.c_int32),
            ("pbi_start_tvsec", ctypes.c_uint64),
            ("pbi_start_tvusec", ctypes.c_uint64),
        )

    _DARWIN_LIBSYS = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    _DARWIN_PROC_PIDINFO = _DARWIN_LIBSYS.proc_pidinfo
    _DARWIN_PROC_PIDINFO.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int)
    _DARWIN_PROC_PIDINFO.restype = ctypes.c_int

    _DARWIN_PROC_LISTPIDS = _DARWIN_LIBSYS.proc_listpids
    _DARWIN_PROC_LISTPIDS.argtypes = (ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int)
    _DARWIN_PROC_LISTPIDS.restype = ctypes.c_int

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


@dataclass(frozen=True, slots=True)
class HostMemorySnapshot:
    """宿主實體記憶體可用容量唯讀快照（單位 KiB）。Post-init Invariants：凍結可雜湊，total_kb >= 0、available_kb >= 0、available_ratio 介於 [0.0, 1.0]。"""

    total_kb: int
    available_kb: int
    available_ratio: float

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後觸發。核心轉換：驗證非負純整數 KiB 與 [0.0, 1.0] 有限浮點比例。回傳保證與拋錯條件：通過回傳 `None`，違規拋 `ValueError`。"""
        require_pure_int(self.total_kb, "HostMemorySnapshot.total_kb", min_val=0)
        require_pure_int(self.available_kb, "HostMemorySnapshot.available_kb", min_val=0)
        ratio = safe_real_to_float(self.available_ratio, label="HostMemorySnapshot.available_ratio")
        if not math.isfinite(ratio) or ratio < 0.0 or ratio > 1.0:
            raise ValueError(f"HostMemorySnapshot.available_ratio must be in [0.0, 1.0], got {self.available_ratio!r}")
        if type(self.available_ratio) is not float:
            object.__setattr__(self, "available_ratio", ratio)


def read_pid_rss_kb(pid: int) -> int:
    """輸入前提：`pid` 為待查進程整數 PID（非法型別、bool、非正或越界一律 fail-open 回 0）。OS 互動：Linux 讀 `/proc/<pid>/status` `VmRSS:`，Windows 經 `OpenProcess` + `K32GetProcessMemoryInfo` 讀 `WorkingSetSize // 1024`，macOS 經 `proc_pidinfo(PROC_PIDTASKINFO)` 讀 `pti_resident_size // 1024`。回傳保證與拋錯條件：回傳非負純 `int`（KiB），失敗或不可讀時恆回傳 `0` 且不拋出例外。"""
    max_pid = 0xFFFFFFFF if IS_WINDOWS else 0x7FFFFFFF
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 or pid > max_pid:
        return 0
    if IS_WINDOWS:
        handle = _WIN_OPEN_PROC(0x1000 | 0x0010, False, pid)
        if not handle:
            handle = _WIN_OPEN_PROC(0x1000, False, pid)
        if not handle:
            return 0
        try:
            counters = _WinProcessMemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            if _WIN_K32_MEM_INFO(handle, ctypes.byref(counters), counters.cb):
                return max(0, int(counters.WorkingSetSize) // 1024)
        except OSError:
            pass
        finally:
            _WIN_CLOSE_HANDLE(handle)
        return 0
    if sys.platform == "darwin":
        tinfo = _DarwinProcTaskInfo()
        sz = ctypes.sizeof(tinfo)
        ret = int(_DARWIN_PROC_PIDINFO(pid, 4, 0, ctypes.byref(tinfo), sz))
        if ret == sz:
            return max(0, int(tinfo.pti_resident_size) // 1024)
        return 0
    if sys.platform.startswith("linux"):
        try:
            raw = Path(f"/proc/{pid}/status").read_text(encoding="ascii", errors="ignore")
        except OSError:
            return 0
        for line in raw.splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return max(0, int(parts[1]))
                return 0
    return 0


def read_host_memory_info() -> Optional[HostMemorySnapshot]:
    """輸入前提：無參數。OS 互動：Linux 解析 `/proc/meminfo` 之 `MemTotal` 與 `MemAvailable`，Windows 呼叫 `GlobalMemoryStatusEx` 讀取實體總量與可用量，其餘平台或讀取失敗 fail-open 回傳 `None`。回傳保證與拋錯條件：成功回傳 `HostMemorySnapshot`，失敗或不支援回傳 `None`，絕不拋出例外。"""
    if IS_WINDOWS:
        try:
            status = _WinMemoryStatusEx()
            status.dwLength = ctypes.sizeof(status)
            if _WIN_GLOBAL_MEM_STATUS_EX(ctypes.byref(status)):
                total_kb = max(0, int(status.ullTotalPhys) // 1024)
                avail_kb = max(0, int(status.ullAvailPhys) // 1024)
                if total_kb <= 0:
                    return None
                clamped_avail = min(avail_kb, total_kb)
                return HostMemorySnapshot(
                    total_kb=total_kb,
                    available_kb=clamped_avail,
                    available_ratio=clamped_avail / float(total_kb),
                )
        except OSError:
            return None
        return None
    if sys.platform.startswith("linux"):
        try:
            raw = Path("/proc/meminfo").read_text(encoding="ascii", errors="ignore")
        except OSError:
            return None
        total_kb_opt: Optional[int] = None
        avail_kb_opt: Optional[int] = None
        for line in raw.splitlines():
            if line.startswith("MemTotal:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    total_kb_opt = int(parts[1])
            elif line.startswith("MemAvailable:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    avail_kb_opt = int(parts[1])
            if total_kb_opt is not None and avail_kb_opt is not None:
                break
        if total_kb_opt is None or avail_kb_opt is None or total_kb_opt <= 0:
            return None
        clamped_avail = min(max(0, avail_kb_opt), total_kb_opt)
        return HostMemorySnapshot(
            total_kb=total_kb_opt,
            available_kb=clamped_avail,
            available_ratio=clamped_avail / float(total_kb_opt),
        )
    return None


# 跨平台進程存活探測、殭屍態過濾、啟動時間指紋與 Win32 Job Object 綁定原語
def _create_win32_kill_on_close_job(pid: int) -> Optional[int]:
    """輸入前提：`pid` 為剛以 `CREATE_SUSPENDED` 建立之子進程正整數 PID，非 Windows 直接短路。OS 互動与資源副作用：建立設定 `KILL_ON_JOB_CLOSE | BREAKAWAY_OK` 之 Win32 Job Object，綁定子進程後呼叫 `NtResumeProcess` 恢復執行，並於 `finally` 釋放進程句柄。回傳保證與拋錯條件：成功回傳 Job `HANDLE` 正整數，失敗或非 Windows 回傳 `None`，不拋出例外。"""
    if not IS_WINDOWS:
        return None
    job = _WIN_CREATE_JOB(None, None)
    if not job:
        return None
    info = _JobObjectExtendedLimitInfo()
    # Allow explicit CREATE_BREAKAWAY_FROM_JOB (spawn_detached) while killing normal child trees on job close.
    info.BasicLimitInformation.LimitFlags = 0x00002000 | 0x00000800
    if not _WIN_SET_JOB_INFO(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        _WIN_CLOSE_HANDLE(job)
        return None
    proc_handle = _WIN_OPEN_PROC(0x0001 | 0x0100 | 0x0800, False, pid)
    if not proc_handle:
        _WIN_CLOSE_HANDLE(job)
        return None
    try:
        if not _WIN_ASSIGN_JOB(job, proc_handle):
            _WIN_CLOSE_HANDLE(job)
            return None
        if int(_WIN_RESUME_PROC(proc_handle)) < 0:
            _WIN_TERM_JOB(job, 1)
            _WIN_CLOSE_HANDLE(job)
            return None
        return int(job)
    finally:
        _WIN_CLOSE_HANDLE(proc_handle)


def _snapshot_win32_job_pids(job_handle: int) -> tuple[int, ...]:
    """查詢 Win32 Job Object 內當前全部活躍進程 PID（`JobObjectBasicProcessIdList = 3`）。"""
    if not IS_WINDOWS:
        return ()
    job_h = wintypes.HANDLE(job_handle)
    pid_list = _JobObjectBasicProcessIdList()
    if not _WIN_QUERY_JOB_INFO(job_h, 3, ctypes.byref(pid_list), ctypes.sizeof(pid_list), None):
        if int(ctypes.get_last_error()) != 234:  # ERROR_MORE_DATA
            return ()
    count = min(int(pid_list.NumberOfProcessIdsInList), len(pid_list.ProcessIdList))
    return tuple(int(pid_list.ProcessIdList[i]) for i in range(count) if int(pid_list.ProcessIdList[i]) > 0)


def _terminate_and_drain_win32_job(job_handle: int, timeout_sec: float = 1.5) -> None:
    """對齊 POSIX `_await_posix_descendants_dead`：先取 Job 內進程 `SYNCHRONIZE` 句柄再呼叫 `TerminateJobObject` 並等待核心完成全部子進程終止。"""
    if not IS_WINDOWS:
        return
    job_h = wintypes.HANDLE(job_handle)
    proc_handles: list[int] = []
    try:
        for pid in _snapshot_win32_job_pids(job_handle):
            h = _WIN_OPEN_PROC(0x00100000, False, pid)
            if h:
                proc_handles.append(int(h))
        _WIN_TERM_JOB(job_h, 1)
        deadline = time.monotonic() + max(0.05, timeout_sec)
        for ph in proc_handles:
            rem_ms = int(max(0.0, (deadline - time.monotonic()) * 1000.0))
            _WIN_WAIT_SINGLE(wintypes.HANDLE(ph), rem_ms)
    finally:
        for ph in proc_handles:
            _WIN_CLOSE_HANDLE(wintypes.HANDLE(ph))


def _is_process_alive_windows(pid: int) -> bool:
    """輸入前提：僅於 Windows 呼叫且 `pid` 為合法正整數。OS 互動：優先以 `SYNCHRONIZE` 執行零逾時 `WaitForSingleObject`（防退出碼 `259` 偽裝存活），受限時降級查 `GetExitCodeProcess` 或 `ERROR_ACCESS_DENIED`，句柄於 `finally` 關閉。回傳保證與拋錯條件：未終止回傳 `True`，否則回傳 `False`；不拋出例外。"""
    synchronize = 0x00100000
    process_query_limited = 0x1000
    wait_timeout = 0x00000102
    error_access_denied = 5

    # Why: Windows 子進程若刻意以 exit(259) 退出會使 GetExitCodeProcess 誤判為 STILL_ACTIVE，必須優先用 WaitForSingleObject(0) 探測
    handle = _WIN_OPEN_PROC(synchronize | process_query_limited, False, pid)
    if handle:
        try:
            return int(_WIN_WAIT_SINGLE(handle, 0)) == wait_timeout
        finally:
            _WIN_CLOSE_HANDLE(handle)

    handle = _WIN_OPEN_PROC(process_query_limited, False, pid)
    if not handle:
        return int(ctypes.get_last_error()) == error_access_denied
    try:
        exit_code = wintypes.DWORD(0)
        if _WIN_GET_EXIT(handle, ctypes.byref(exit_code)):
            return int(exit_code.value) == 259
        return True
    finally:
        _WIN_CLOSE_HANDLE(handle)


@dataclass(frozen=True, slots=True)
class _DarwinBsdStat:
    """封裝 macOS XNU `proc_bsdinfo` 單次查詢之進程狀態與親緣關係不可變快照。Post-init Invariants：凍結結構，`status == 5` 表殭屍態，`ppid`/`pgid`/`start_us` 為非負整數。"""
    status: int
    ppid: int
    pgid: int
    start_us: int


def _darwin_query_bsdinfo(pid: int) -> tuple[Optional[_DarwinBsdStat], int]:
    """輸入前提：`pid` 為待查整數 PID，非 `darwin` 或 `pid <= 0` 短路。OS 互動：透過 `libSystem` `proc_pidinfo` (`PROC_PIDTBSDINFO`) 填充堆疊結構，零子進程衍生。回傳保證與拋錯條件：成功回傳 `(_DarwinBsdStat, 0)`，失敗回傳 `(None, errno)`；不拋出例外。"""
    if sys.platform != "darwin" or pid <= 0:
        return (None, 0)
    info = _DarwinProcBsdInfo()
    sz = ctypes.sizeof(info)
    ctypes.set_errno(0)
    ret = int(_DARWIN_PROC_PIDINFO(pid, 3, 0, ctypes.byref(info), sz))
    if ret != sz:
        return (None, int(ctypes.get_errno()))
    start_us = int(info.pbi_start_tvsec) * 1_000_000 + int(info.pbi_start_tvusec)
    return (_DarwinBsdStat(int(info.pbi_status), int(info.pbi_ppid), int(info.pbi_pgid), start_us), 0)


def _check_proc_zombie_stat(pid: int) -> bool:
    """輸入前提：`pid` 為已存在之正整數 POSIX PID。OS 互動：優先讀 `/proc/<pid>/stat` 或呼叫 `_darwin_query_bsdinfo`，備援衍生 `ps -o stat=`（逾時 `1.0` 秒）檢查殭屍態。回傳保證與拋錯條件：確認為 `Z` 殭屍態或已消亡回傳 `True`，否則回傳 `False`；不拋出例外。"""
    stat_file = Path(f"/proc/{pid}/stat")
    if stat_file.is_file():
        try:
            raw = stat_file.read_bytes()
        except OSError:
            return False
        rparen = raw.rfind(b")")
        return rparen != -1 and len(raw) > rparen + 2 and raw[rparen + 2 : rparen + 3] == b"Z"
    if sys.platform == "darwin":
        bsd_st, err_no = _darwin_query_bsdinfo(pid)
        if bsd_st is not None:
            return bsd_st.status == 5
        if err_no == errno.ESRCH:
            return True
    if sys.platform == "darwin" or "bsd" in sys.platform:
        try:
            cp = subprocess.run(
                ["ps", "-o", "stat=", "-p", str(pid)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=1.0,
                check=False,
            )
            st_str = cp.stdout.strip()
            return not st_str or st_str.startswith("Z")
        except (OSError, subprocess.SubprocessError):
            return False
    return False


def _is_process_alive_posix(pid: int) -> bool:
    """輸入前提：非 Windows 且 `pid` 為合法正整數。OS 互動：先執行 `os.kill(pid, 0)` 探測存在性，同權限下接續呼叫 `_check_proc_zombie_stat` 排除殭屍進程。回傳保證與拋錯條件：存活且非殭屍（含跨使用者 `PermissionError`）回傳 `True`，否則回傳 `False`；不拋出例外。"""
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno != errno.ESRCH
    return not _check_proc_zombie_stat(pid)


def is_process_alive(pid: int) -> bool:
    """輸入前提：`pid` 為任意外部傳入物件（內部嚴格驗證純 `int` 與平台範圍，拒絕 `bool`）。OS 互動：依 `IS_WINDOWS` 分派 Windows 句柄同步探測或 POSIX 零訊號加殭屍過濾探測。回傳保證與拋錯條件：存活且非殭屍回傳 `True`，非法輸入或已結束回傳 `False`；絕不拋出例外。"""
    max_pid = 0xFFFFFFFF if IS_WINDOWS else 0x7FFFFFFF
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 or pid > max_pid:
        return False
    return _is_process_alive_windows(pid) if IS_WINDOWS else _is_process_alive_posix(pid)


def _read_windows_proc_starttime(pid: int) -> Optional[int]:
    """輸入前提：Windows 正整數 `pid`。OS 互動：開啟有限查詢句柄呼叫 `GetProcessTimes` 擷取 64 位元 `FILETIME` 建立時間並於 `finally` 關閉句柄。回傳保證與拋錯條件：成功回傳 64 位元整數，失敗或非 Windows 回傳 `None`；不拋出例外。"""
    if not IS_WINDOWS or pid <= 0:
        return None
    handle = _WIN_OPEN_PROC(0x1000, False, pid)
    if not handle:
        return None
    try:
        ct = wintypes.FILETIME()
        et = wintypes.FILETIME()
        kt = wintypes.FILETIME()
        ut = wintypes.FILETIME()
        if not _WIN_GET_TIMES(handle, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
            return None
        return (int(ct.dwHighDateTime) << 32) | int(ct.dwLowDateTime)
    finally:
        _WIN_CLOSE_HANDLE(handle)


def get_process_start_tag(pid: int) -> Optional[str]:
    """輸入前提：`pid` 為任意輸入。OS 互動：先經 `is_process_alive` 驗證存活，再讀取 Windows `FILETIME`、macOS 微秒啟動時間或 Linux `/proc/<pid>/stat` 開機 ticks。回傳保證與拋錯條件：成功回傳十進位時間戳 `str`，不存在或不支援回傳 `None`；絕不拋出例外。"""
    if not is_process_alive(pid):
        return None
    st = _read_windows_proc_starttime(pid) if IS_WINDOWS else _read_posix_proc_starttime(pid)
    return str(st) if st is not None else None


# 子進程命令參數消毒與透過短命中繼進程零句柄洩漏啟動背景守護進程 spawn_detached
def _validate_proc_argv_and_cwd(argv: Sequence[str], cwd: HostPath, label: str) -> list[str]:
    """輸入前提：`argv` 為命令參數序列，`cwd` 須為 `HostPath`。核心轉換／檢查：純記憶體檢查 `cwd` 型別與 `argv` 非空、純 `str` 且無 NUL 字元。回傳保證與拋錯條件：回傳新 `list[str]` 副本；違規時拋出 `ValueError`。"""
    if not isinstance(cwd, HostPath):
        raise ValueError(f"{label} cwd must be HostPath, got {cwd!r}")
    tup = require_typed_tuple(argv, str, f"{label} argv")
    if not tup or any("\x00" in seg for seg in tup):
        raise ValueError(f"{label} argv must be a non-empty NUL-free Sequence[str].")
    return list(tup)


_STRIPPED_LAUNCHER_ENV_KEYS: Final[tuple[str, ...]] = (
    TREE_ID_ENV_KEY,
    *PYTHON_LAUNCHER_HIJACK_ENV_KEYS,
)
_STRIPPED_LAUNCHER_ENV_UPPER: Final[frozenset[str]] = frozenset(k.upper() for k in _STRIPPED_LAUNCHER_ENV_KEYS)


def _validate_process_env_map(env: Mapping[str, str], label: str) -> dict[str, str]:
    """輸入前提：`env` 為環境變數映射物件。核心轉換／檢查：驗證 `Mapping` 型別及所有鍵值皆為純 `str`、鍵非空且無 `=`、無 NUL 且通過嚴格 UTF-8 編碼。回傳保證與拋錯條件：回傳新 `dict[str, str]` 淺拷貝；違規時拋出 `ValueError`。"""
    if not isinstance(env, Mapping):
        raise ValueError(f"{label} must be Mapping[str, str], got {type(env).__name__}")
    cleaned: dict[str, str] = {}
    for k, v in env.items():
        if type(k) is not str or type(v) is not str:
            raise ValueError(f"{label} entries must be plain str->str")
        if not k or "=" in k or "\x00" in k or "\x00" in v:
            raise ValueError(f"{label} contains invalid NUL or '=' in key/value: {k!r}")
        try:
            k.encode("utf-8", errors="strict")
            v.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise ValueError(f"{label} contains non-UTF-8 surrogates") from exc
        cleaned[k] = v
    return cleaned


def _strip_launcher_env_keys(env_map: dict[str, str]) -> None:
    """輸入前提：`env_map` 為可變 `dict[str, str]`。核心轉換：原地大小寫不敏感刪除 `_YSCB_TREE_ID` 與 Python 啟動器劫持鍵。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
    for k in [key for key in env_map if key.upper() in _STRIPPED_LAUNCHER_ENV_UPPER]:
        env_map.pop(k, None)


_DETACHED_LAUNCHER_TAG: Final[str] = "_yscb_detached_launcher_v2"


def spawn_detached(
    argv: Sequence[str],
    *,
    cwd: HostPath,
    extra_env: Optional[Mapping[str, str]] = None,
) -> int:
    """輸入前提：`argv` 為非空純 `str` 序列，`cwd` 為 `HostPath`，`extra_env` 為選配環境映射。OS 互動與資源副作用：經 `stdin` 傳遞組態予短命 Python 中繼進程（防命令列洩密），剝離 `_YSCB_TREE_ID` 並以跨平台脫離旗標衍生孫進程，同步收割中繼進程確保零句柄殘留。回傳保證與拋錯條件：回傳背景孫進程正整數 PID；參數非法拋出 `ValueError`，啟動失敗或逾時拋出 `OSError`。"""
    clean_argv = _validate_proc_argv_and_cwd(argv, cwd, "spawn_detached")
    merged_extra = _validate_process_env_map(extra_env, "spawn_detached extra_env") if extra_env is not None else {}
    _strip_launcher_env_keys(merged_extra)
    launcher_code = "\n".join(
        (
            f"# {_DETACHED_LAUNCHER_TAG}",
            "import json, os, subprocess, sys, warnings",
            "warnings.simplefilter('ignore', ResourceWarning)",
            "cfg = json.loads(sys.stdin.read())",
            "env = dict(os.environ)",
            "extra = cfg.get('extra_env') or {}",
            "if os.name == 'nt':",
            "    for ek, ev in extra.items():",
            "        eu = ek.upper()",
            "        for ok in [x for x in env if x.upper() == eu]: env.pop(ok, None)",
            "        env[ek] = ev",
            "else:",
            "    env.update(extra)",
            f"stripped = {sorted(_STRIPPED_LAUNCHER_ENV_UPPER)!r}",
            "for k in [x for x in env if x.upper() in stripped]: env.pop(k, None)",
            "kw = {'cwd': cfg['cwd'], 'env': env, 'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL, 'close_fds': True}",
            "if os.name == 'nt':",
            "    try:",
            "        p = subprocess.Popen(cfg['argv'], **{**kw, 'creationflags': 0x00000008 | 0x00000200 | 0x01000000})",
            "    except OSError:",
            "        p = subprocess.Popen(cfg['argv'], **{**kw, 'creationflags': 0x00000008 | 0x00000200})",
            "else:",
            "    p = subprocess.Popen(cfg['argv'], **{**kw, 'start_new_session': True})",
            "sys.stdout.write(str(p.pid))",
            "sys.stdout.flush()",
            "os._exit(0)",
        )
    )
    outer_env = dict(os.environ)
    _strip_launcher_env_keys(outer_env)
    if sys.dont_write_bytecode:
        if IS_WINDOWS:
            for ok in [x for x in outer_env if x.upper() == "PYTHONDONTWRITEBYTECODE"]:
                outer_env.pop(ok, None)
        outer_env["PYTHONDONTWRITEBYTECODE"] = "1"
        if not (IS_WINDOWS and any(k.upper() == "PYTHONDONTWRITEBYTECODE" for k in merged_extra)):
            merged_extra.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    if sys.flags.optimize > 0:
        if IS_WINDOWS:
            for ok in [x for x in outer_env if x.upper() == "PYTHONOPTIMIZE"]:
                outer_env.pop(ok, None)
        outer_env["PYTHONOPTIMIZE"] = str(sys.flags.optimize)
        if not (IS_WINDOWS and any(k.upper() == "PYTHONOPTIMIZE" for k in merged_extra)):
            merged_extra.setdefault("PYTHONOPTIMIZE", str(sys.flags.optimize))
    opt_flags = [f"-{'O' * min(2, sys.flags.optimize)}"] if sys.flags.optimize > 0 else []
    payload = json.dumps({"argv": clean_argv, "cwd": str(cwd), "extra_env": merged_extra})
    launcher_argv = [sys.executable, *(["-B"] if sys.dont_write_bytecode else []), *opt_flags, "-c", launcher_code]
    try:
        if IS_WINDOWS:
            try:
                completed = subprocess.run(
                    launcher_argv,
                    input=payload,
                    cwd=str(cwd),
                    env=outer_env,
                    creationflags=0x00000200 | 0x01000000 | 0x08000000,
                    capture_output=True,
                    text=True,
                    timeout=10.0,
                    check=True,
                )
            except OSError:
                completed = subprocess.run(
                    launcher_argv,
                    input=payload,
                    cwd=str(cwd),
                    env=outer_env,
                    creationflags=0x00000200 | 0x08000000,
                    capture_output=True,
                    text=True,
                    timeout=10.0,
                    check=True,
                )
        else:
            completed = subprocess.run(
                launcher_argv,
                input=payload,
                cwd=str(cwd),
                env=outer_env,
                start_new_session=True,
                capture_output=True,
                text=True,
                timeout=10.0,
                check=True,
            )
        return int(completed.stdout.strip())
    except subprocess.CalledProcessError as exc:
        err_tail = (exc.stderr or "").strip()[:200]
        raise OSError(f"Failed to spawn detached process (rc={exc.returncode}): {err_tail}") from None
    except subprocess.TimeoutExpired as exc:
        raise OSError(f"Timed out spawning detached process after {exc.timeout}s") from None
    except (subprocess.SubprocessError, ValueError) as exc:
        raise OSError(f"Failed to spawn detached process: {safe_exception_summary(exc)}") from exc


# POSIX 進程拓撲快照、孤兒 PGID 追捕與 _YSCB_TREE_ID 環境權杖防逃逸掃描
@dataclass(frozen=True, slots=True)
class _PosixPsSnapshot:
    """保存單一時間點 POSIX 活動進程之 `by_ppid` 與 `by_pgid` 雙向鄰接映射不可變快照。Post-init Invariants：凍結結構且已排除殭屍進程。"""
    by_ppid: dict[int, list[int]]
    by_pgid: dict[int, list[int]]


def _snapshot_darwin_tree_maps() -> Optional[_PosixPsSnapshot]:
    """輸入前提：無參數，非 `darwin` 直接回傳 `None`。OS 互動：透過 `proc_listpids` 倍增緩衝重試與 `_darwin_query_bsdinfo` 建構全系統非殭屍進程拓撲，零子進程衍生。回傳保證與拋錯條件：回傳 `_PosixPsSnapshot` 或 `None`，不拋出例外。"""
    if sys.platform != "darwin":
        return None
    est_bytes = int(_DARWIN_PROC_LISTPIDS(1, 0, None, 0))
    if est_bytes <= 0:
        return None
    cap_cnt = max(256, (est_bytes // 4) + 128)
    buf = (ctypes.c_int * cap_cnt)()
    used_bytes = 0
    for _ in range(4):
        buf = (ctypes.c_int * cap_cnt)()
        used_bytes = int(_DARWIN_PROC_LISTPIDS(1, 0, ctypes.byref(buf), cap_cnt * 4))
        if used_bytes <= 0:
            return None
        if used_bytes < cap_cnt * 4:
            break
        cap_cnt *= 2
    by_ppid: dict[int, list[int]] = {}
    by_pgid: dict[int, list[int]] = {}
    for idx in range(min(cap_cnt, used_bytes // 4)):
        pid_v = int(buf[idx])
        bsd_st = _darwin_query_bsdinfo(pid_v)[0] if pid_v > 0 else None
        if bsd_st is not None and bsd_st.status != 5:
            by_ppid.setdefault(bsd_st.ppid, []).append(pid_v)
            by_pgid.setdefault(bsd_st.pgid, []).append(pid_v)
    return _PosixPsSnapshot(by_ppid, by_pgid)


def _snapshot_ps_tree_maps() -> _PosixPsSnapshot:
    """輸入前提：POSIX 平台呼叫。OS 互動：優先走 `_snapshot_darwin_tree_maps`，失敗則衍生 `ps -ax -o pid=,ppid=,pgid=`（逾時 `2.0` 秒）解析映射。回傳保證與拋錯條件：回傳 `_PosixPsSnapshot`（`OSError` 時降級空快照）。"""
    darwin_snap = _snapshot_darwin_tree_maps()
    if darwin_snap is not None:
        return darwin_snap
    try:
        cp = subprocess.run(
            ["ps", "-ax", "-o", "pid=,ppid=,pgid="],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return _PosixPsSnapshot({}, {})
    by_ppid: dict[int, list[int]] = {}
    by_pgid: dict[int, list[int]] = {}
    for line in cp.stdout.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit() and parts[2].isdigit():
            pid_v, ppid_v, pgid_v = int(parts[0]), int(parts[1]), int(parts[2])
            by_ppid.setdefault(ppid_v, []).append(pid_v)
            by_pgid.setdefault(pgid_v, []).append(pid_v)
    return _PosixPsSnapshot(by_ppid, by_pgid)


def _read_direct_proc_children(root_pid: int, ps_map: Optional[dict[int, list[int]]]) -> list[int]:
    """輸入前提：`root_pid` 為父 PID，`ps_map` 為選配預擷取映射。OS 互動：有 `ps_map` 時查記憶體表，否則遍歷 Linux `/proc/<root_pid>/task/*/children`。回傳保證與拋錯條件：回傳直接子進程 `list[int]`，不拋出例外。"""
    if ps_map is not None:
        return ps_map.get(root_pid, [])
    task_dir = Path(f"/proc/{root_pid}/task")
    if not task_dir.is_dir():
        return []
    out: list[int] = []
    try:
        tid_dirs = list(task_dir.iterdir())
    except OSError:
        return out
    for tid_dir in tid_dirs:
        try:
            raw_ch = (tid_dir / "children").read_text(encoding="utf-8")
        except OSError:
            continue
        out.extend(int(tok) for tok in raw_ch.split() if tok.isdigit())
    return out


def _read_posix_proc_starttime(pid: int) -> Optional[int]:
    """輸入前提：POSIX 正整數 `pid`。OS 互動：於 `darwin` 取 `start_us`，其餘讀取 `/proc/<pid>/stat` 第 22 欄開機 clock ticks。回傳保證與拋錯條件：成功回傳非負 `int`，失敗回傳 `None`；不拋出例外。"""
    if IS_WINDOWS or pid <= 0:
        return None
    if sys.platform == "darwin":
        bsd_st, _err = _darwin_query_bsdinfo(pid)
        return bsd_st.start_us if bsd_st is not None else None
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    rparen = raw.rfind(")")
    if rparen < 0:
        return None
    fields = raw[rparen + 2 :].split()
    return int(fields[19]) if len(fields) > 19 and fields[19].isdigit() else None


def _ps_command_contains_tree_token(cmd_text: str, token_str: str) -> bool:
    """輸入前提：`cmd_text` 為 `ps eww` 命令列字串，`token_str` 為目標十六進位權杖。核心轉換：純字串切分檢查 `_YSCB_TREE_ID=...` 逗號清單是否精確包含 `token_str`。回傳保證與拋錯條件：命中回傳 `True`，否則回傳 `False`；不拋出例外。"""
    marker = f"{TREE_ID_ENV_KEY}="
    if marker not in cmd_text or not token_str:
        return False
    for tok in cmd_text.split():
        if tok.startswith(marker) and token_str in tok[len(marker) :].split(","):
            return True
    return False


def _is_detached_untagged_session_child(
    cpid: int,
    root_sid: Optional[int],
    tree_token_bytes: bytes,
) -> bool:
    """輸入前提：`cpid` 為待檢 POSIX 子進程 PID，`root_sid` 為受管根進程 Session ID，`tree_token_bytes` 為本樹權杖。OS 互動：比較 `os.getsid(cpid)` 與 `root_sid`；若已建立獨立新 Session，進一步檢查 `/proc/<cpid>/environ` 或 `ps eww` 是否未攜帶本樹 `_YSCB_TREE_ID`（識別透過 `spawn_detached` 合法脫離之守護進程以豁免連坐擊殺）。回傳保證與拋錯條件：確認為合法脫離無標記進程回傳 `True`，否則回傳 `False`；不拋出例外。"""
    if IS_WINDOWS or root_sid is None or not tree_token_bytes:
        return False
    try:
        child_sid = os.getsid(cpid)
    except OSError:
        return False
    if child_sid == root_sid:
        return False
    if _HAS_POSIX_PROC_STAT:
        try:
            env_raw = Path(f"/proc/{cpid}/environ").read_bytes()
        except OSError:
            return False
        return not _environ_contains_tree_token(env_raw, tree_token_bytes)
    token_str = tree_token_bytes.decode("ascii", errors="ignore")
    if not token_str:
        return False
    try:
        cp = subprocess.run(
            ["ps", "eww", "-p", str(cpid), "-o", "command="],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=1.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if cp.returncode != 0 or not cp.stdout.strip():
        return False
    if _ps_command_contains_tree_token(cp.stdout, token_str):
        return False
    if _DETACHED_LAUNCHER_TAG in cp.stdout:
        return True
    return sys.platform != "darwin"


def _collect_posix_descendants_walk(
    root_pid: int,
    seen: set[int],
    ps_map: Optional[dict[int, list[int]]],
    *,
    root_sid: Optional[int] = None,
    tree_token_bytes: bytes = b"",
) -> list[int]:
    """輸入前提：`root_pid` 為起點 PID，`seen` 防重複走訪，`ps_map` 為選填快照。OS 互動：深度優先遞迴收集所有非脫離子孫進程，按「孫輩先於子輩（Post-order）」順序排列以便擊殺時減少孤兒逃逸。回傳保證與拋錯條件：回傳子孫 PID `list[int]`，不拋出例外。"""
    if root_pid <= 0 or root_pid in seen:
        return []
    seen.add(root_pid)
    ordered: list[int] = []
    for cpid in _read_direct_proc_children(root_pid, ps_map):
        if _is_detached_untagged_session_child(cpid, root_sid, tree_token_bytes):
            continue
        ordered.extend(
            _collect_posix_descendants_walk(
                cpid,
                seen,
                ps_map,
                root_sid=root_sid,
                tree_token_bytes=tree_token_bytes,
            )
        )
        ordered.append(cpid)
    return ordered


_HAS_POSIX_PROC_STAT: Final[bool] = (not IS_WINDOWS) and os.path.isfile("/proc/self/stat")


def _has_posix_proc_starttime() -> bool:
    """輸入前提：無參數。核心轉換：判定當前 POSIX 平台是否支援進程啟動時間指紋查詢（Linux `/proc` 或 macOS `darwin`）。回傳保證與拋錯條件：回傳純 `bool`，永不拋錯。"""
    return _HAS_POSIX_PROC_STAT or sys.platform == "darwin"


def _collect_posix_descendants(
    root_pid: int,
    seen: set[int],
    ps_map: Optional[dict[int, list[int]]] = None,
    *,
    tree_token_bytes: bytes = b"",
) -> list[int]:
    """輸入前提：`root_pid` 為根 PID，`seen` 為已訪集合，`tree_token_bytes` 為血統權杖。OS 互動：無 `/proc` 時自動擷取單次 `_snapshot_ps_tree_maps` 快照並查詢 `root_sid`，委派 `_collect_posix_descendants_walk` 收集子孫。回傳保證與拋錯條件：回傳子孫 PID `list[int]`，不拋出例外。"""
    if IS_WINDOWS or root_pid <= 0:
        return []
    if not _HAS_POSIX_PROC_STAT and ps_map is None:
        ps_map = _snapshot_ps_tree_maps().by_ppid
    root_sid: Optional[int] = None
    if tree_token_bytes:
        try:
            root_sid = os.getsid(root_pid)
        except OSError:
            root_sid = None
    return _collect_posix_descendants_walk(
        root_pid,
        seen,
        ps_map,
        root_sid=root_sid,
        tree_token_bytes=tree_token_bytes,
    )


def _is_targeted_descendant_alive(dpid: int, exp_st: Optional[int]) -> bool:
    """輸入前提：`dpid` 為目標子孫 PID，`exp_st` 為首次納管時記錄之預期啟動時間戳。OS 互動：確認 `dpid > 1` 且當前存活，並在支援啟動時間查詢之平台上強制核對當前啟動時間等於 `exp_st`，嚴防目標死後 OS 重用同一 PID 誤殺無辜進程。回傳保證與拋錯條件：確認為同一存活子孫回傳 `True`，否則回傳 `False`。"""
    if dpid <= 1 or not is_process_alive(dpid):
        return False
    if _has_posix_proc_starttime() and (exp_st is None or _read_posix_proc_starttime(dpid) != exp_st):
        return False
    return True


def _signal_posix_descendants(targets: dict[int, Optional[int]], sig: int) -> None:
    """輸入前提：`targets` 為 `PID -> 預期啟動時間` 映射表，`sig` 為欲發送訊號編號。OS 互動：逐一以 `_is_targeted_descendant_alive` 驗明正身後，同步嘗試 `os.killpg` 與單點 `os.kill` 發送訊號。回傳保證與拋錯條件：回傳 `None`，忽略目標剛消亡或無權限之 `OSError`。"""
    for dpid, exp_st in targets.items():
        if not _is_targeted_descendant_alive(dpid, exp_st):
            continue
        try:
            os.killpg(dpid, sig)
        except OSError:
            pass
        try:
            os.kill(dpid, sig)
        except OSError:
            pass


def _await_posix_descendants_dead(targets: dict[int, Optional[int]], max_wait_sec: float = 0.5) -> None:
    """輸入前提：`targets` 為待確認消亡之子孫映射表，`max_wait_sec` 為輪詢上限（預設 `0.5` 秒）。OS 互動：以 `2ms` 間隔輪詢直至所有目標均不再存活（或達到時間上限）。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
    if not targets:
        return
    deadline = time.monotonic() + max_wait_sec
    while time.monotonic() < deadline:
        if not any(_is_targeted_descendant_alive(dpid, exp_st) for dpid, exp_st in targets.items()):
            return
        time.sleep(0.002)


def _parse_procfs_live_stat_entry(entry_name: str) -> Optional[tuple[int, int, int]]:
    """輸入前提：`entry_name` 為 `/proc` 目錄下之子項名稱。OS 互動：若為純數字 PID，讀取 `/proc/<pid>/stat` 解析狀態碼、PPID 與 PGID，並直接過濾掉 `'Z'` 殭屍態進程。回傳保證與拋錯條件：成功回傳 `(pid, ppid, pgid)` 三元組，非進程、已消亡或為殭屍時回傳 `None`。"""
    if not entry_name.isdigit():
        return None
    pid_v = int(entry_name)
    try:
        raw = Path(f"/proc/{pid_v}/stat").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    rparen = raw.rfind(")")
    if rparen < 0:
        return None
    fields = raw[rparen + 2 :].split()
    if len(fields) < 3 or fields[0] == "Z" or not fields[1].lstrip("-").isdigit() or not fields[2].lstrip("-").isdigit():
        return None
    return (pid_v, int(fields[1]), int(fields[2]))


def _snapshot_procfs_tree_maps() -> _PosixPsSnapshot:
    """輸入前提：於具備 `/proc` 之系統呼叫。OS 互動：遍歷 `/proc` 建立全系統非殭屍進程之 `by_ppid` 與 `by_pgid` 雙向快照。回傳保證與拋錯條件：回傳 `_PosixPsSnapshot`，不拋出例外。"""
    by_ppid: dict[int, list[int]] = {}
    by_pgid: dict[int, list[int]] = {}
    try:
        entries = [e.name for e in Path("/proc").iterdir()]
    except OSError:
        return _PosixPsSnapshot({}, {})
    for name in entries:
        parsed = _parse_procfs_live_stat_entry(name)
        if parsed is None:
            continue
        pid_v, ppid_v, pgid_v = parsed
        by_ppid.setdefault(ppid_v, []).append(pid_v)
        by_pgid.setdefault(pgid_v, []).append(pid_v)
    return _PosixPsSnapshot(by_ppid, by_pgid)


def _collect_orphan_pgid_members_posix(
    root_pid: int,
    seen: set[int],
    ps_snap: Optional[_PosixPsSnapshot] = None,
    *,
    tree_token_bytes: bytes = b"",
) -> list[int]:
    """輸入前提：`root_pid` 為已退出之進程組長 PID，`seen` 為已訪集合。OS 互動：當根進程先行退出導致子進程被 `init`（PID 1）收養而斷開 PPID 鏈時，透過相同 `PGID == root_pid` 追捕殘留孤兒及其下屬子孫（豁免合法脫離進程）。回傳保證與拋錯條件：回傳孤兒 PID `list[int]`，不拋出例外。"""
    if IS_WINDOWS or root_pid <= 0 or is_process_alive(root_pid):
        return []
    snap = ps_snap or (_snapshot_procfs_tree_maps() if _HAS_POSIX_PROC_STAT else _snapshot_ps_tree_maps())
    out: list[int] = []
    for p in snap.by_pgid.get(root_pid, ()):
        if p != root_pid and p not in seen:
            seen.add(p)
            out.append(p)
    idx = 0
    while idx < len(out):
        cur = out[idx]
        idx += 1
        cur_sid: Optional[int] = None
        if tree_token_bytes:
            try:
                cur_sid = os.getsid(cur)
            except OSError:
                cur_sid = root_pid
        for ch in snap.by_ppid.get(cur, ()):
            if ch != root_pid and ch not in seen:
                if _is_detached_untagged_session_child(ch, cur_sid, tree_token_bytes):
                    continue
                seen.add(ch)
                out.append(ch)
    return out


def _environ_contains_tree_token(env_raw: bytes, token_bytes: bytes) -> bool:
    """輸入前提：`env_raw` 為自 `/proc/<pid>/environ` 讀取之 NUL 分隔原始位元組，`token_bytes` 為本樹權杖。核心轉換：精確比對 `_YSCB_TREE_ID=` 條目之逗號分隔清單是否包含 `token_bytes`。回傳保證與拋錯條件：命中回傳 `True`，否則回傳 `False`。"""
    prefix_b = f"{TREE_ID_ENV_KEY}=".encode("ascii")
    for entry in env_raw.split(b"\x00"):
        if entry.startswith(prefix_b):
            return token_bytes in entry[len(prefix_b) :].split(b",")
    return False


def _collect_ps_env_token_roots_fallback(
    token_bytes: bytes,
    root_pid: int,
    seen: set[int],
) -> list[int]:
    """輸入前提：於無 `/proc` 之 POSIX 系統（如 macOS / BSD）呼叫。OS 互動：執行 `ps eww -ax -o pid=,command=`（逾時 `1.5` 秒）掃描攜帶本樹 `_YSCB_TREE_ID` 環境權杖之逃逸進程（排除自身與根進程）。回傳保證與拋錯條件：回傳命中之逃逸根 PID `list[int]`，不拋出例外。"""
    token_str = token_bytes.decode("ascii", errors="ignore")
    if not token_str:
        return []
    me = os.getpid()
    try:
        cp = subprocess.run(
            ["ps", "eww", "-ax", "-o", "pid=,command="],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    roots: list[int] = []
    for line in cp.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) < 2 or not parts[0].isdigit():
            continue
        pid_v = int(parts[0])
        if pid_v in (me, root_pid) or pid_v in seen:
            continue
        if _ps_command_contains_tree_token(parts[1], token_str):
            roots.append(pid_v)
    return roots


def _collect_posix_env_token_pids(
    token_bytes: bytes,
    root_pid: int,
    seen: set[int],
    ps_map: Optional[dict[int, list[int]]] = None,
) -> list[int]:
    """輸入前提：`token_bytes` 為非空本樹權杖，`root_pid` 為根 PID，`seen` 為已訪集合。OS 互動：透過 `/proc/*/environ`（或無 `/proc` 時走 `ps eww` 備援）追捕即使自行呼叫 `setsid()` 脫離進程組但仍繼承 `_YSCB_TREE_ID` 之逃逸子孫及其後代。回傳保證與拋錯條件：回傳追捕之 PID `list[int]`，不拋出例外。"""
    if IS_WINDOWS or not token_bytes:
        return []
    if not _HAS_POSIX_PROC_STAT:
        fb_roots = _collect_ps_env_token_roots_fallback(token_bytes, root_pid, seen)
        return [dpid for tpid in fb_roots for dpid in (*_collect_posix_descendants(tpid, seen, ps_map, tree_token_bytes=token_bytes), tpid)]
    me = os.getpid()
    roots: list[int] = []
    try:
        entries = [e.name for e in Path("/proc").iterdir() if e.name.isdigit()]
    except OSError:
        return roots
    for name in entries:
        pid_v = int(name)
        if pid_v in (me, root_pid) or pid_v in seen:
            continue
        try:
            env_raw = Path(f"/proc/{pid_v}/environ").read_bytes()
        except OSError:
            continue
        if _environ_contains_tree_token(env_raw, token_bytes):
            roots.append(pid_v)
    return [dpid for tpid in roots for dpid in (*_collect_posix_descendants(tpid, seen, ps_map, tree_token_bytes=token_bytes), tpid)]


# 主執行緒 OS 訊號註冊與 SimpleQueue 無鎖喚醒派發守衛 SignalWakeupGuard
def _validate_signal_numbers(sig_nums: Sequence[int]) -> frozenset[int]:
    """輸入前提：`sig_nums` 為待註冊之 OS 訊號編號序列。核心轉換／檢查：拒絕 `bool` 與非整數，驗證每個編號落於 `1 <= sig < min(256, signal.NSIG)` 有效範圍並去重。回傳保證與拋錯條件：回傳不可變 `frozenset[int]`；含非法訊號值時拋出 `ValueError`。"""
    max_sig = min(256, int(signal.NSIG))
    validated: list[int] = []
    for sig_num in sig_nums:
        if isinstance(sig_num, bool) or not isinstance(sig_num, int) or not (1 <= sig_num < max_sig):
            raise ValueError(f"Invalid signal number in sig_nums: {sig_num!r}")
        validated.append(sig_num)
    return frozenset(validated)

@dataclass(slots=True)
class _RegisteredSignalEntry:
    """`SignalWakeupGuard` 向全域訊號狀態表註冊之單一守衛槽位（包含 `active` 啟用旗標與零參數觸發閉包 `fire`）。Post-init Invariants：`active` 狀態變更受 `_SignalRegState.lock` 保護。"""
    active: bool
    fire: Callable[[], None]


class _SignalRegState:
    """全進程唯一之主執行緒 OS 訊號註冊表與無鎖佇列背景派發協調器。Post-init Invariants：C 訊號處理器僅無鎖讀取不可變 `frozenset` 快照 `active_sigs` 並寫入 `SimpleQueue`（絕不在 signal handler 內搶鎖以防重入死鎖）；所有回呼皆由背景 daemon 執行緒於鎖外執行。"""

    _INSTANCE: ClassVar[Optional[_SignalRegState]] = None
    _INIT_LOCK: ClassVar[threading.Lock] = threading.Lock()

    def __init__(self) -> None:
        """輸入前提：由 `instance()` 單例工廠呼叫。核心轉換：初始化可重入鎖 `RLock`、訊號守衛映射表、不可變 `active_sigs`、原始 handler 備份表與空佇列／執行緒欄位。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        self.lock = threading.RLock()
        self.guards_by_sig: dict[int, list[_RegisteredSignalEntry]] = {}
        self.active_sigs: frozenset[int] = frozenset()
        self.orig_handlers: dict[int, object] = {}
        self.sig_queue: Optional[SimpleQueue[int]] = None
        self.worker_thread: Optional[threading.Thread] = None

    @classmethod
    def instance(cls) -> _SignalRegState:
        """輸入前提：無參數類別方法。核心轉換：以無鎖快篩搭配 `_INIT_LOCK` 雙重檢查鎖取得全進程唯一 `_SignalRegState`。回傳保證與拋錯條件：回傳單例實例，不拋出例外。"""
        if cls._INSTANCE is not None:
            return cls._INSTANCE
        with cls._INIT_LOCK:
            if cls._INSTANCE is None:
                cls._INSTANCE = cls()
            return cls._INSTANCE

    @classmethod
    def handle_os_signal(cls, sig_num: int, frame: object, owned_handler: object) -> None:
        """輸入前提：由主執行緒 OS 訊號中斷直接呼叫。OS 互動与無鎖保證：完全不獲取互斥鎖；若訊號仍在 `active_sigs` 中則直接推入無鎖 `SimpleQueue` 喚醒背景執行緒；若非主執行緒剛執行完 `close()` 尚未卸載 OS handler，則在此安全還原原始 handler 並重新觸發預設或既有訊號行為。回傳保證與拋錯條件：回傳 `None`（若轉發 `default_int_handler` 則依原語意拋出 `KeyboardInterrupt`）。"""
        st = cls._INSTANCE
        if st is None:
            return
        if sig_num in st.active_sigs:
            q = st.sig_queue
            if q is not None:
                q.put(sig_num)
            return
        orig_h = st.orig_handlers.get(sig_num, signal.SIG_DFL)
        _restore_signal_handler_if_owned(sig_num, owned_handler, orig_h)
        if orig_h == signal.SIG_IGN:
            return
        if orig_h is signal.default_int_handler:
            orig_h(sig_num, frame)
            return
        if orig_h == signal.SIG_DFL or orig_h is None:
            signal.raise_signal(sig_num)
            return
        if callable(orig_h):
            orig_h(sig_num, frame)

    def refresh_active_sigs_locked(self) -> None:
        """輸入前提：呼叫端已持有 `self.lock`。核心轉換：重新計算目前至少有一個 `active=True` 守衛之訊號集合並原子替換為新 `frozenset` 供無鎖 signal handler 讀取。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        self.active_sigs = frozenset(
            sig_num for sig_num, bucket in self.guards_by_sig.items() if any(ent.active for ent in bucket)
        )

    def detach_worker_if_idle_locked(self) -> tuple[Optional[SimpleQueue[int]], Optional[threading.Thread]]:
        """輸入前提：呼叫端已持有 `self.lock`。核心轉換：當 `active_sigs` 已完全清空時，將 `sig_queue` 與 `worker_thread` 自狀態表摘除並回傳給呼叫端於鎖外發送哨兵與 `join`。回傳保證與拋錯條件：回傳 `(queue, thread)` 二元組（仍有活躍訊號時回傳 `(None, None)`）。"""
        if self.active_sigs:
            return (None, None)
        q = self.sig_queue
        wt = self.worker_thread
        self.sig_queue = None
        self.worker_thread = None
        return (q, wt)

    def ensure_worker_locked(self) -> None:
        """輸入前提：呼叫端已持有 `self.lock`。核心轉換：若背景派發執行緒尚未啟動或已結束，建立全新 `SimpleQueue` 並啟動具名 daemon 執行緒 `'yscb-sig-wakeup'`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        if self.worker_thread is not None and self.worker_thread.is_alive() and self.sig_queue is not None:
            return
        q: SimpleQueue[int] = SimpleQueue()
        wt = threading.Thread(
            target=self._dispatch_loop,
            args=(q,),
            name="yscb-sig-wakeup",
            daemon=True,
        )
        self.sig_queue = q
        self.worker_thread = wt
        wt.start()

    def _dispatch_loop(self, q: SimpleQueue[int]) -> None:
        """輸入前提：作為背景 `'yscb-sig-wakeup'` 執行緒主迴圈執行。核心轉換／鎖狀態：阻塞等待 `q.get()`（收到 `< 0` 哨兵即退出）；短暫取 `self.lock` 複製當前活躍守衛快照後立即釋放鎖，於鎖外依序執行 `ent.fire()`；若無活躍守衛則轉發回主執行緒觸發原始處理器。回傳保證與拋錯條件：收到負數哨兵時正常返回 `None`。"""
        while True:
            sig_num = q.get()
            if sig_num < 0:
                return
            with self.lock:
                targets = tuple(ent for ent in self.guards_by_sig.get(sig_num, ()) if ent.active)
                fallback_h = None if targets else self.orig_handlers.get(sig_num, signal.SIG_DFL)
            if targets:
                for ent in targets:
                    ent.fire()
            elif fallback_h == signal.SIG_IGN:
                continue
            elif fallback_h is signal.default_int_handler or (sig_num == signal.SIGINT and fallback_h == signal.SIG_DFL):
                _thread.interrupt_main()
            else:
                _redeliver_signal_to_main(sig_num)


def _redeliver_signal_to_main(sig_num: int) -> None:
    """輸入前提：`sig_num` 為待補發予主執行緒之訊號編號。OS 互動：POSIX 優先以 `signal.pthread_kill` 精準投遞至主執行緒，Windows 或備援路徑呼叫 `signal.raise_signal`。回傳保證與拋錯條件：回傳 `None`，忽略投遞異常。"""
    try:
        if not IS_WINDOWS:
            main_ident = threading.main_thread().ident
            if main_ident is not None:
                signal.pthread_kill(main_ident, sig_num)
                return
        signal.raise_signal(sig_num)
    except (OSError, ValueError):
        return


def _stop_detached_signal_worker(
    stop_q: Optional[SimpleQueue[int]],
    stop_wt: Optional[threading.Thread],
) -> None:
    """輸入前提：呼叫端已釋放 `_SignalRegState.lock`，傳入剛摘除之佇列與執行緒。核心轉換：向佇列推入 `-1` 停止哨兵，並在非自身執行緒時執行最多 `1.0` 秒之有界 `join` 回收執行緒，杜絕持鎖 `join` 死鎖與孤兒執行緒殘留。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
    if stop_q is not None:
        stop_q.put(-1)
    if stop_wt is not None and stop_wt.is_alive() and stop_wt is not threading.current_thread():
        stop_wt.join(timeout=1.0)


def _restore_signal_handler_if_owned(sig_num: int, owned_handler: object, orig_h: object) -> None:
    """輸入前提：`sig_num` 為訊號編號，`owned_handler` 為本系統掛載之回呼，`orig_h` 為備份之原始 handler。OS 互動：僅當目前系統註冊之 handler 仍為 `owned_handler` 時才將其還原為 `orig_h`（`None` 轉 `SIG_DFL`），避免誤覆蓋外部自訂 handler。回傳保證與拋錯條件：回傳 `None`，忽略還原期間之異常。"""
    restore_h = signal.SIG_DFL if orig_h is None else orig_h
    try:
        if signal.getsignal(sig_num) is owned_handler:
            signal.signal(sig_num, restore_h)
    except (OSError, ValueError, TypeError):
        pass


class SignalWakeupGuard:
    """支援首次優雅取消與第二次強制中斷回呼、無鎖訊號佇列喚醒及自動還原原始 handler 之跨平台訊號守衛。Post-init Invariants：非主執行緒呼叫 `install()` 時安全退化為無副作用空操作；`close()` 可於任意執行緒冪等安全呼叫。"""

    @staticmethod
    def _os_signal_handler(sig_num: int, frame: object) -> None:
        """輸入前提：掛載至 `signal.signal` 之靜態回呼入口。核心轉換：直接委派 `_SignalRegState.handle_os_signal`。回傳保證與拋錯條件：同 `handle_os_signal`。"""
        _SignalRegState.handle_os_signal(sig_num, frame, SignalWakeupGuard._os_signal_handler)

    def __init__(self, sig_nums: Sequence[int], on_signal: Callable[[], None], *, on_second_signal: Optional[Callable[[], None]] = None) -> None:
        """輸入前提：`sig_nums` 為合法訊號編號序列，`on_signal` 為首次訊號回呼，`on_second_signal` 為選填之第二次訊號升級回呼。核心轉換：校驗訊號編號並初始化未啟用之 `_RegisteredSignalEntry`。回傳保證與拋錯條件：回傳 `None`；訊號編號非法時拋出 `ValueError`。"""
        self._sig_nums = _validate_signal_numbers(sig_nums)
        self._on_signal, self._on_second_signal = on_signal, on_second_signal
        self._seen_hits = 0
        self._entry = _RegisteredSignalEntry(active=False, fire=self._fire)

    def __enter__(self) -> SignalWakeupGuard:
        """輸入前提：`with` 進入區塊時呼叫。核心轉換：呼叫 `self.install()` 安裝訊號守衛並回傳 `self`。回傳保證與拋錯條件：回傳 `SignalWakeupGuard`，不拋出例外。"""
        self.install()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        """輸入前提：`with` 離開區塊時呼叫。核心轉換：呼叫 `self.close()` 卸載守衛並按需回收背景派發執行緒。回傳保證與拋錯條件：回傳 `None`（不吞沒業務例外），不拋出例外。"""
        _ = (exc_type, exc, tb)
        self.close()

    def _fire(self) -> None:
        """輸入前提：由背景派發執行緒於鎖外觸發。核心轉換：首次命中執行 `invoke_observer_safely(self._on_signal)`，第二次及後續命中（若有提供）執行 `self._on_second_signal`，隔離回呼內一般例外。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        if not self._entry.active:
            return
        was_first = self._seen_hits == 0
        self._seen_hits += 1
        if was_first:
            invoke_observer_safely(self._on_signal)
        elif self._on_second_signal is not None:
            invoke_observer_safely(self._on_second_signal)

    def install(self) -> None:
        """輸入前提：無參數（若當前非主執行緒或 `sig_nums` 為空則立即安全返回）。OS 互動與鎖狀態：於 `_SignalRegState.lock` 下啟動背景派發執行緒、備份原始 handler 並掛載 `_os_signal_handler`（若單一訊號不支援掛載則局部回滾；若全數失敗則摘除並於鎖外停止背景執行緒）。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        if threading.current_thread() is not threading.main_thread() or not self._sig_nums:
            return
        st = _SignalRegState.instance()
        stop_q: Optional[SimpleQueue[int]] = None
        stop_wt: Optional[threading.Thread] = None
        with st.lock:
            if self._entry.active:
                return
            st.ensure_worker_locked()
            self._seen_hits, self._entry.active, registered = 0, True, 0
            for sig_num in self._sig_nums:
                bucket = st.guards_by_sig.setdefault(sig_num, [])
                bucket[:] = [ent for ent in bucket if ent.active]
                added_entry = False
                saved_orig = False
                if self._entry not in bucket:
                    bucket.append(self._entry)
                    added_entry = True
                st.refresh_active_sigs_locked()
                try:
                    cur_h = signal.getsignal(sig_num)
                    if cur_h is not SignalWakeupGuard._os_signal_handler:
                        st.orig_handlers[sig_num] = cur_h
                        saved_orig = True
                        signal.signal(sig_num, SignalWakeupGuard._os_signal_handler)
                    registered += 1
                except (OSError, ValueError):
                    if added_entry and self._entry in bucket:
                        bucket.remove(self._entry)
                    if saved_orig and not bucket:
                        st.orig_handlers.pop(sig_num, None)
                    if not bucket:
                        st.guards_by_sig.pop(sig_num, None)
                    st.refresh_active_sigs_locked()
            if registered == 0:
                self._entry.active = False
            st.refresh_active_sigs_locked()
            if registered == 0:
                stop_q, stop_wt = st.detach_worker_if_idle_locked()
        _stop_detached_signal_worker(stop_q, stop_wt)

    def close(self) -> None:
        """輸入前提：無參數，支援跨執行緒與重複呼叫。OS 互動與鎖狀態：於鎖內停用並移除本守衛、刷新 `active_sigs`；若當前為主執行緒則立即還原已無守衛之原始 OS handler，並在全進程無活躍守衛時摘除背景執行緒於鎖外停止回收。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        is_main, st = threading.current_thread() is threading.main_thread(), _SignalRegState.instance()
        with st.lock:
            self._entry.active = False
            for sig_num in self._sig_nums:
                bucket = st.guards_by_sig.get(sig_num)
                if bucket is not None:
                    bucket[:] = [ent for ent in bucket if ent is not self._entry and ent.active]
                    if not bucket:
                        st.guards_by_sig.pop(sig_num, None)
            st.refresh_active_sigs_locked()
            stop_q: Optional[SimpleQueue[int]] = None
            stop_wt: Optional[threading.Thread] = None
            try:
                if is_main:
                    for stale_sig in [
                        s for s in list(st.orig_handlers)
                        if s not in st.active_sigs
                    ]:
                        _restore_signal_handler_if_owned(
                            stale_sig, SignalWakeupGuard._os_signal_handler, st.orig_handlers.pop(stale_sig)
                        )
            finally:
                stop_q, stop_wt = st.detach_worker_if_idle_locked()
        _stop_detached_signal_worker(stop_q, stop_wt)




# 跨平台受監管子進程樹 ManagedProcessTree（連坐終止、防 PID 重用與零 ResourceWarning 收割）
def _close_popen_pipes(proc: subprocess.Popen[bytes]) -> None:
    """輸入前提：`proc` 為 `subprocess.Popen` 實例。OS 互動：逐一安全關閉非空之 `stdin`、`stdout`、`stderr` 管道並忽略 `OSError`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
    for pipe in (proc.stdin, proc.stdout, proc.stderr):
        if pipe is not None:
            try:
                pipe.close()
            except OSError:
                pass


def _merge_tree_id_chains(*raw_chains: str) -> str:
    """輸入前提：`*raw_chains` 為多個可能以逗號或空白分隔之 `_YSCB_TREE_ID` 權杖字串。核心轉換：忽略含 NUL 字串，依出現順序去重串接為單一逗號分隔血統鏈（使父樹與子樹皆能追蹤深層孫進程）。回傳保證與拋錯條件：回傳正規化逗號鏈 `str`，不拋出例外。"""
    merged: list[str] = []
    for raw in raw_chains:
        if not raw or "\x00" in raw:
            continue
        for tok in raw.replace(" ", ",").split(","):
            clean = tok.strip()
            if clean and clean not in merged:
                merged.append(clean)
    return ",".join(merged)


def _build_managed_child_env(
    env: Optional[Mapping[str, str]],
    token_hex: str,
) -> Optional[dict[str, str]]:
    """輸入前提：`env` 為選填自訂環境映射，`token_hex` 為本樹十六進位權杖。核心轉換／檢查：校驗自訂 `env`、剝離啟動器劫持變數、合併父子 `_YSCB_TREE_ID` 血統鏈，並顯式向下傳遞宿主 `-B`（`PYTHONDONTWRITEBYTECODE`）與 `-O`（`PYTHONOPTIMIZE`）直譯器旗標。回傳保證與拋錯條件：回傳新環境字典或 `None`（無須覆寫時）；`env` 非法拋出 `ValueError`。"""
    validated = _validate_process_env_map(env, "ManagedProcessTree env") if env is not None else None
    parent_tree_chain = os.environ.get(TREE_ID_ENV_KEY, "").strip(",")
    has_hijack = validated is None and any(k.upper() in _HIJACK_ENV_UPPER for k in os.environ)
    need_flags = (
        sys.dont_write_bytecode
        or sys.flags.optimize > 0
        or bool(token_hex)
        or bool(parent_tree_chain)
        or has_hijack
    )
    if validated is not None:
        env_map: Optional[dict[str, str]] = {
            k: v for k, v in validated.items() if k.upper() not in _HIJACK_ENV_UPPER
        }
    elif need_flags:
        env_map = {k: v for k, v in os.environ.items() if k.upper() not in _HIJACK_ENV_UPPER}
    else:
        env_map = None
    if env_map is None:
        return None
    existing_tree_val = next((v for k, v in env_map.items() if k.upper() == TREE_ID_ENV_KEY), "")
    for dup_k in [k for k in list(env_map) if k.upper() == TREE_ID_ENV_KEY and k != TREE_ID_ENV_KEY]:
        env_map.pop(dup_k, None)
    combined_chain = _merge_tree_id_chains(parent_tree_chain, existing_tree_val, token_hex)
    if combined_chain:
        env_map[TREE_ID_ENV_KEY] = combined_chain
    if sys.dont_write_bytecode and not any(k.upper() == "PYTHONDONTWRITEBYTECODE" for k in env_map):
        env_map["PYTHONDONTWRITEBYTECODE"] = "1"
    if sys.flags.optimize > 0 and not any(k.upper() == "PYTHONOPTIMIZE" for k in env_map):
        env_map["PYTHONOPTIMIZE"] = str(sys.flags.optimize)
    return env_map


class ManagedProcessTree:
    """跨平台受監管子進程樹控制器，整合 Win32 Kill-on-Close Job Object、POSIX Session／PGID／`_YSCB_TREE_ID` 三重孤兒追捕與啟動時間戳防 PID 重用保護。Post-init Invariants：保證根進程與所有標準管道於退出或建構失敗時 `100%` 收割關閉（`0 ResourceWarning`）；鎖順序嚴守 `_term_lock -> _lock`，且 `_pipe_lock` 獨立保護管道關閉。"""

    def __init__(
        self,
        argv: Sequence[str],
        *,
        cwd: HostPath,
        env: Optional[Mapping[str, str]] = None,
        inherit_tty: bool = False,
        capture_output: bool = False,
        pipe_stdin: bool = False,
    ) -> None:
        """輸入前提：`argv` 為非空純 `str` 序列，`cwd` 為 `HostPath`，`inherit_tty` 不得與 `capture_output` 或 `pipe_stdin` 同時啟用。OS 互動與資源副作用：Windows 以 `CREATE_SUSPENDED` 啟動並綁入 `KILL_ON_JOB_CLOSE` Job Object 後恢復執行（綁定失敗時立即擊殺收割並關閉管道）；POSIX 於非 TTY 模式以 `start_new_session=True` 建立獨立進程組並注入 `_YSCB_TREE_ID`。回傳保證與拋錯條件：成功建立受管進程樹；參數衝突或非法拋出 `ValueError`，啟動或綁定失敗拋出 `OSError`。"""
        require_pure_bool(inherit_tty, "ManagedProcessTree.inherit_tty")
        require_pure_bool(capture_output, "ManagedProcessTree.capture_output")
        require_pure_bool(pipe_stdin, "ManagedProcessTree.pipe_stdin")
        if inherit_tty and (capture_output or pipe_stdin):
            raise ValueError("ManagedProcessTree cannot combine inherit_tty=True with capture_output=True or pipe_stdin=True.")
        clean_argv = _validate_proc_argv_and_cwd(argv, cwd, "ManagedProcessTree")
        self._owns_process_group = not inherit_tty
        tok_hex = "" if IS_WINDOWS else uuid.uuid4().hex
        self._tree_token_bytes = tok_hex.encode("ascii")
        stdin_target = subprocess.PIPE if pipe_stdin else (None if inherit_tty else subprocess.DEVNULL)
        out_target = subprocess.PIPE if capture_output else (None if inherit_tty else subprocess.DEVNULL)
        popen_bufsize = 0 if (capture_output or pipe_stdin) else -1
        env_map = _build_managed_child_env(env, tok_hex)
        if IS_WINDOWS:
            flags = 0x00000004 | (
                0 if inherit_tty else (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW)
            )
            self._proc = subprocess.Popen(
                clean_argv,
                cwd=str(cwd),
                env=env_map,
                stdin=stdin_target,
                stdout=out_target,
                stderr=out_target,
                bufsize=popen_bufsize,
                close_fds=True,
                creationflags=flags,
            )
            try:
                self._job_handle = _create_win32_kill_on_close_job(self._proc.pid)
                if self._job_handle is None:
                    raise OSError("Failed to bind child process to Win32 kill-on-close Job Object.")
            except BaseException:
                try:
                    try:
                        self._proc.kill()
                    except OSError:
                        pass
                    try:
                        self._proc.wait(timeout=3.0)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                finally:
                    _close_popen_pipes(self._proc)
                raise
        else:
            self._proc = subprocess.Popen(
                clean_argv,
                cwd=str(cwd),
                env=env_map,
                stdin=stdin_target,
                stdout=out_target,
                stderr=out_target,
                bufsize=popen_bufsize,
                close_fds=True,
                start_new_session=(not inherit_tty),
            )
            self._job_handle = None
        self._lock = threading.Lock()
        self._term_lock = threading.Lock()
        self._pipe_lock = threading.Lock()
        self._known_descendants: dict[int, Optional[int]] = {}
        self._tree_cleaned = False

    def __enter__(self) -> ManagedProcessTree:
        """輸入前提：`with` 進入區塊時呼叫。核心轉換：直接回傳已啟動之 `self`。回傳保證與拋錯條件：回傳 `ManagedProcessTree`。"""
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        """輸入前提：`with` 離開區塊時呼叫。OS 互動與資源副作用：先呼叫 `terminate_tree()` 終止並收割整棵子進程樹，再於 `finally` 強制呼叫 `close_pipes()` 釋放所有管道句柄。回傳保證與拋錯條件：回傳 `None`（不吞沒業務例外）。"""
        _ = (exc_type, exc, tb)
        try:
            self.terminate_tree()
        finally:
            self.close_pipes()

    @property
    def pid(self) -> int:
        """輸入前提：唯讀屬性。核心轉換：回傳根子進程之作業系統正整數 PID。回傳保證與拋錯條件：回傳 `int`，永不拋錯。"""
        return self._proc.pid

    @property
    def stdin_pipe(self) -> Optional[BinaryIO]:
        """輸入前提：唯讀屬性。核心轉換：當 `pipe_stdin=True` 時回傳可寫二進位 `stdin` 串流，否則回傳 `None`。回傳保證與拋錯條件：回傳 `Optional[BinaryIO]`。"""
        return cast(Optional[BinaryIO], self._proc.stdin)

    @property
    def stdout_pipe(self) -> Optional[BinaryIO]:
        """輸入前提：唯讀屬性。核心轉換：當 `capture_output=True` 時回傳可讀二進位 `stdout` 串流，否則回傳 `None`。回傳保證與拋錯條件：回傳 `Optional[BinaryIO]`。"""
        return cast(Optional[BinaryIO], self._proc.stdout)

    @property
    def stderr_pipe(self) -> Optional[BinaryIO]:
        """輸入前提：唯讀屬性。核心轉換：當 `capture_output=True` 時回傳可讀二進位 `stderr` 串流，否則回傳 `None`。回傳保證與拋錯條件：回傳 `Optional[BinaryIO]`。"""
        return cast(Optional[BinaryIO], self._proc.stderr)

    def _close_stdin_pipe(self) -> bool:
        """輸入前提：內部輔助呼叫。OS 互動與鎖狀態：於 `self._pipe_lock` 下冪等關閉根進程 `stdin` 管道以向子進程傳遞 EOF。回傳保證與拋錯條件：本次實際執行關閉回傳 `True`，原已為空或已關閉回傳 `False`；不拋出例外。"""
        with self._pipe_lock:
            stdin_p = self._proc.stdin
            if stdin_p is None or stdin_p.closed:
                return False
            try:
                stdin_p.close()
                return True
            except OSError:
                return False

    def close_pipes(self) -> None:
        """輸入前提：無參數，支援跨執行緒冪等呼叫。OS 互動與鎖狀態：於 `self._pipe_lock` 下委派 `_close_popen_pipes` 安全關閉所有非空管道，消除 `ResourceWarning` 與管道句柄洩漏。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        with self._pipe_lock:
            _close_popen_pipes(self._proc)

    def snapshot_descendants(self) -> None:
        """輸入前提：建議於發送 IPC 關閉指令使根進程自行退出前呼叫。OS 互動與鎖狀態：於 `self._lock` 下預先掃描並記錄當前活躍子孫 PID 與啟動時間指紋至 `_known_descendants`，防止根進程先死後子進程脫鉤漏殺。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        with self._lock:
            if not self._tree_cleaned:
                self._refresh_posix_descendants_unlocked()

    def _refresh_posix_descendants_unlocked(self) -> dict[int, Optional[int]]:
        """輸入前提：呼叫端已持有 `self._lock`。OS 互動：剔除已消亡或啟動時間不符之舊條目，聯合掃描 PPID 子樹、孤兒 PGID 成員與攜帶 `_YSCB_TREE_ID` 之逃逸進程，綁定啟動時間指紋更新 `_known_descendants`。回傳保證與拋錯條件：回傳當前存活子孫之 `PID -> 啟動時間` 字典複本。"""
        if IS_WINDOWS:
            return {}
        for dpid, exp_st in list(self._known_descendants.items()):
            cur_st = _read_posix_proc_starttime(dpid)
            if not is_process_alive(dpid) or (exp_st is not None and cur_st != exp_st):
                self._known_descendants.pop(dpid, None)
        ps_snap = None if _HAS_POSIX_PROC_STAT else _snapshot_ps_tree_maps()
        ps_map = ps_snap.by_ppid if ps_snap is not None else None
        seeds = [self._proc.pid] if self._proc.returncode is None else []
        seeds.extend(self._known_descendants.keys())
        seen: set[int] = set()
        new_pids = [
            cpid
            for spid in seeds
            for cpid in _collect_posix_descendants(
                spid, seen, ps_map, tree_token_bytes=self._tree_token_bytes
            )
            if cpid not in self._known_descendants
        ]
        if self._owns_process_group:
            for gpid in _collect_orphan_pgid_members_posix(self._proc.pid, seen, ps_snap, tree_token_bytes=self._tree_token_bytes):
                if gpid not in self._known_descendants:
                    new_pids.append(gpid)
        if self._tree_token_bytes:
            for dpid in _collect_posix_env_token_pids(self._tree_token_bytes, self._proc.pid, seen, ps_map):
                if dpid not in self._known_descendants:
                    new_pids.append(dpid)
        for cpid in new_pids:
            st = _read_posix_proc_starttime(cpid)
            if st is not None or not _has_posix_proc_starttime():
                self._known_descendants[cpid] = st
        return dict(self._known_descendants)

    def _peek_exited_without_reap_posix(self) -> bool:
        """輸入前提：呼叫端已持有 `self._lock`。OS 互動：於 POSIX 優先以 `os.waitid(P_PID, pid, WEXITED | WNOWAIT | WNOHANG)` 偷看根進程是否已結束但**故意暫不收割殭屍態**，藉此保住核心中之根 PID/PGID 不被重用，直到完成群組殘留清理後再收割。回傳保證與拋錯條件：已進入結束態回傳 `True`，仍在運行回傳 `False`。"""
        if IS_WINDOWS or self._proc.returncode is not None:
            return self._proc.returncode is not None
        try:
            # Why: 以 WNOWAIT 預檢根進程結束而不立即收割殭屍，確保根 PGID 未被核心釋放重用前先完成殘留群組 SIGKILL
            return os.waitid(os.P_PID, self._proc.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG) is not None
        except AttributeError:
            return not _is_process_alive_posix(self._proc.pid)
        except ChildProcessError:
            return True
        except OSError:
            return not _is_process_alive_posix(self._proc.pid)

    def _sweep_residual_descendants_unlocked(self, *, allow_group_kill: bool) -> None:
        """輸入前提：呼叫端已持有 `self._lock`，`allow_group_kill` 標示根進程尚未收割故可安全執行 `killpg`。OS 互動：Windows 終止並關閉 Job Object；POSIX 刷新子孫清單、按需發送群組 `SIGKILL`、逐點核對啟動時間發送 `SIGKILL` 並等待子孫消亡。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        if IS_WINDOWS:
            self._kill_residual_group()
            return
        targets = self._refresh_posix_descendants_unlocked()
        if allow_group_kill and self._owns_process_group and self._proc.returncode is None:
            self._kill_residual_group()
        _signal_posix_descendants(targets, int(signal.SIGKILL))
        _await_posix_descendants_dead(targets)

    def _finalize_exited_tree_unlocked(self, *, root_unreaped: bool) -> None:
        """輸入前提：呼叫端已持有 `self._lock`。OS 互動：若尚未執行過終局清理，呼叫 `_sweep_residual_descendants_unlocked` 掃蕩殘留孤兒並設位 `_tree_cleaned = True`。回傳保證與拋錯條件：回傳 `None`，冪等不拋出例外。"""
        if self._tree_cleaned:
            return
        self._sweep_residual_descendants_unlocked(allow_group_kill=root_unreaped)
        self._tree_cleaned = True

    def peek_alive(self) -> bool:
        """輸入前提：無參數。OS 互動與鎖狀態：於 `self._lock` 下非破壞性探測根進程是否仍在執行（不消耗殭屍收割狀態）。回傳保證與拋錯條件：存活回傳 `True`，已結束回傳 `False`；不拋出例外。"""
        with self._lock:
            if self._proc.returncode is not None or self._tree_cleaned:
                return False
            if IS_WINDOWS:
                return _is_process_alive_windows(self._proc.pid)
            return not self._peek_exited_without_reap_posix()

    def poll(self) -> Optional[int]:
        """輸入前提：無參數。OS 互動與鎖狀態：於 `self._lock` 下若偵測根進程已退出，先趁根 PID 尚未收割時掃蕩殘留子進程群組，再呼叫 `_proc.poll()` 完成收割並回傳退出碼。回傳保證與拋錯條件：運行中回傳 `None`，已結束回傳退出碼 `int`。"""
        with self._lock:
            if not self._tree_cleaned and self._peek_exited_without_reap_posix():
                self._finalize_exited_tree_unlocked(root_unreaped=True)
            rc = self._proc.poll()
            if rc is not None:
                self._finalize_exited_tree_unlocked(root_unreaped=False)
            return rc

    def _reap_if_exited_unlocked(self) -> bool:
        """輸入前提：呼叫端已持有 `self._lock`。OS 互動：搭配 `WNOWAIT` 預檢先清殘留子群組再執行 `_proc.poll()` 收割根進程。回傳保證與拋錯條件：根進程已結束並完成清理回傳 `True`，仍在運行回傳 `False`。"""
        if self._peek_exited_without_reap_posix():
            self._finalize_exited_tree_unlocked(root_unreaped=True)
            _ = self._proc.poll()
            return True
        if self._proc.poll() is not None:
            self._finalize_exited_tree_unlocked(root_unreaped=False)
            return True
        return False

    def _poll_reaped(self) -> bool:
        """輸入前提：內部輪詢呼叫。OS 互動與鎖狀態：於 `self._lock` 下檢查 `_tree_cleaned` 或嘗試收割已退出之根進程。回傳保證與拋錯條件：已清理完畢回傳 `True`，否則回傳 `False`。"""
        with self._lock:
            return self._tree_cleaned or self._reap_if_exited_unlocked()

    def _wait_graceful_exit(self, grace_sec: float) -> bool:
        """輸入前提：`grace_sec` 為正浮點寬限秒數。OS 互動：於鎖外等待根進程在寬限期內優雅退出（Windows 呼叫 `_proc.wait`，POSIX 以指數退避 `2ms..15ms` 輪詢 `_poll_reaped`），成功退出時確保完成殘留子孫清掃。回傳保證與拋錯條件：期限內退出回傳 `True`，逾時回傳 `False`。"""
        if IS_WINDOWS:
            try:
                self._proc.wait(timeout=grace_sec)
            except subprocess.TimeoutExpired:
                return False
            with self._lock:
                self._finalize_exited_tree_unlocked(root_unreaped=False)
            return True
        deadline = time.monotonic() + grace_sec
        step = 0.002
        while time.monotonic() < deadline:
            if self._poll_reaped():
                return True
            time.sleep(min(step, max(0.001, deadline - time.monotonic())))
            step = min(0.015, step * 2.0)
        return self._poll_reaped()

    def _force_kill_and_reap(self) -> None:
        """輸入前提：寬限期屆滿或呼叫強制擊殺時執行。OS 互動與鎖狀態：於 `self._lock` 下掃蕩所有子孫並對根進程發送 `kill()`，鎖外等待根進程收割後再次取鎖執行最終孤兒兜底清理並標記 `_tree_cleaned`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        with self._lock:
            if self._tree_cleaned:
                return
            self._sweep_residual_descendants_unlocked(allow_group_kill=(self._proc.returncode is None))
            if self._proc.returncode is None:
                try:
                    self._proc.kill()
                except OSError:
                    pass
        try:
            self._proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            pass
        with self._lock:
            self._finalize_exited_tree_unlocked(root_unreaped=(self._proc.returncode is None))

    def terminate_tree(self, *, grace_sec: float = 0.5) -> None:
        """輸入前提：`grace_sec` 為優雅終止寬限秒數（經 `clamp_wait_sec` 保底 `>= 0.05` 秒）。OS 互動與鎖狀態：以 `self._term_lock` 序列化終止流程，先發送群組優雅終止訊號（POSIX `SIGTERM` / Windows Console `CTRL_BREAK_EVENT`）並關閉 `stdin` 管道，逾時未退則升級至 `_force_kill_and_reap` 強制連坐擊殺。回傳保證與拋錯條件：回傳 `None`；非法 `grace_sec` 拋出 `ValueError`。"""
        safe_grace = clamp_wait_sec(grace_sec, min_sec=0.05, allow_none=False)
        with self._term_lock:
            with self._lock:
                if self._tree_cleaned or self._reap_if_exited_unlocked():
                    return
                graceful_sent = self._send_graceful_group_signal()
            closed_stdin = self._close_stdin_pipe()
            eff_grace = safe_grace if (graceful_sent or closed_stdin or not IS_WINDOWS) else min(safe_grace, 0.05)
            if self._wait_graceful_exit(eff_grace):
                return
            self._force_kill_and_reap()

    def kill_tree_now(self) -> None:
        """輸入前提：無參數，支援跨執行緒冪等呼叫。OS 互動與鎖狀態：於 `self._term_lock` 下跳過寬限期，立即關閉 `stdin` 並執行 `_force_kill_and_reap` 強制連坐終止與收割整棵進程樹。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        with self._term_lock:
            self._close_stdin_pipe()
            self._force_kill_and_reap()

    def _send_graceful_group_signal(self) -> bool:
        """輸入前提：呼叫端已持有 `self._lock` 且根進程尚未退出。OS 互動：Windows 在獨立群組且具主控台視窗時發送 `CTRL_BREAK_EVENT`；POSIX 預先快照子孫後對進程組與已知子孫發送 `SIGTERM`。回傳保證與拋錯條件：成功送出優雅訊號回傳 `True`，Windows 無主控台無法發送時回傳 `False`。"""
        if IS_WINDOWS:
            if self._owns_process_group and bool(_WIN_GET_CONSOLE_WINDOW()):
                return bool(_WIN_GEN_CTRL_EVENT(1, int(self._proc.pid)))
            return False
        targets = self._refresh_posix_descendants_unlocked()
        if self._owns_process_group:
            try:
                os.killpg(self._proc.pid, signal.SIGTERM)
            except OSError:
                try:
                    self._proc.terminate()
                except OSError:
                    pass
        else:
            try:
                self._proc.terminate()
            except OSError:
                pass
        _signal_posix_descendants(targets, int(signal.SIGTERM))
        return True

    def _kill_residual_group(self) -> None:
        """輸入前提：呼叫端已持有 `self._lock`。OS 互動：Windows 呼叫 `TerminateJobObject` 連坐終止整個 Job 內所有進程、等待子進程群組完成核心回收後再 `CloseHandle` 釋放核心句柄；POSIX 對根進程 PGID 發送 `SIGKILL`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        if IS_WINDOWS:
            job = self._job_handle
            if job is not None:
                self._job_handle = None
                try:
                    _terminate_and_drain_win32_job(job)
                finally:
                    _WIN_CLOSE_HANDLE(wintypes.HANDLE(job))
            return
        try:
            os.killpg(self._proc.pid, signal.SIGKILL)
        except OSError:
            pass


# 公開環境變數白名單讀取與無宿主套件污染之隔離 Python 子進程環境建構
_ISOLATED_SYS_ENV_ALLOW_UPPER: Final[frozenset[str]] = frozenset(
    {
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "PATH",
        "PROCESSOR_ARCHITECTURE",
        "PROCESSOR_ARCHITEW6432",
        "TEMP",
        "TMP",
        "TMPDIR",
        "HOME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "USERNAME",
        "USER",
        "LOGNAME",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
    }
)


def read_host_locale_env() -> Optional[str]:
    """無參數。OS 互動：依序讀取 `LC_ALL`、`LC_MESSAGES`、`LANG` 環境變數並去除首尾空白。回傳非空純 `str` 或 `None`，不拋出例外。"""
    for env_k in ("LC_ALL", "LC_MESSAGES", "LANG"):
        cand = os.environ.get(env_k, "").strip()
        if cand:
            return cand
    return None


def read_public_env_value(key: str) -> Optional[str]:
    """輸入前提：`key` 為非空純 `str` 且必須列於 `PUBLIC_ENV_ALLOWLIST`（或 `TEST_SANDBOX_ENV_KEY`）。OS 互動：讀取 `os.environ` 對應值並去除首尾空白。回傳保證與拋錯條件：非空時回傳純 `str`，未設定或純空白回傳 `None`；未列入白名單或非純 `str` 時拋出 `ValueError`。"""
    require_pure_str(key, "env key", non_empty=True)
    if key not in PUBLIC_ENV_ALLOWLIST and key != TEST_SANDBOX_ENV_KEY:
        raise ValueError(f"Environment key {key!r} is not in PUBLIC_ENV_ALLOWLIST.")
    raw = os.environ.get(key, "").strip()
    return raw if raw else None


def is_public_env_truthy(key: str) -> bool:
    """輸入前提：`key` 為 `PUBLIC_ENV_ALLOWLIST`（或 `TEST_SANDBOX_ENV_KEY`）內之環境變數名。核心轉換：呼叫 `read_public_env_value(key)` 並不分大小寫檢查是否屬於 `('1', 'true', 'yes', 'on')`。回傳保證與拋錯條件：回傳純 `bool`；非白名單鍵拋出 `ValueError`。"""
    val = read_public_env_value(key)
    return val is not None and val.lower() in ("1", "true", "yes", "on")


def is_test_sandbox_active(env: Optional[Mapping[str, str]] = None) -> bool:
    """輸入前提：`env` 為 `None`（讀 `os.environ`）或 `Mapping[str, str]`。核心轉換：雙相容檢查公開鍵 `YSCB_TEST_SANDBOX` 與舊私有鍵 `_YSCB_TEST_SANDBOX`（不分大小寫）是否為真值 `('1', 'true', 'yes', 'on')`。回傳保證與拋錯條件：回傳純 `bool`；若 `env` 非 `None` 且非 `Mapping` 則拋出 `ValueError`。"""
    if env is None:
        return is_public_env_truthy(PUBLIC_TEST_SANDBOX_ENV_KEY) or is_public_env_truthy(TEST_SANDBOX_ENV_KEY)
    if not isinstance(env, Mapping):
        raise ValueError(f"is_test_sandbox_active requires Mapping[str, str] or None, got {type(env).__name__}")
    target_upper = (PUBLIC_TEST_SANDBOX_ENV_KEY.upper(), TEST_SANDBOX_ENV_KEY.upper())
    for k, v in env.items():
        if type(k) is str and type(v) is str and k.upper() in target_upper:
            if v.strip().lower() in ("1", "true", "yes", "on"):
                return True
    return False


def read_flight_log_env() -> dict[str, str]:
    """輸入前提：無參數。OS 互動：自 `os.environ` 安全擷取測試沙盒（`_YSCB_TEST_SANDBOX` / `YSCB_TEST_SANDBOX`）與強制飛行日誌（`_YSCB_FORCE_FLIGHT_LOGS`）三項控制旗標快照（過濾 NUL 字元並正規化大寫鍵名）。回傳保證與拋錯條件：回傳乾淨 `dict[str, str]`，不拋出例外。"""
    allowed_upper = (
        TEST_SANDBOX_ENV_KEY.upper(),
        PUBLIC_TEST_SANDBOX_ENV_KEY.upper(),
        FORCE_FLIGHT_LOGS_ENV_KEY.upper(),
    )
    out: dict[str, str] = {}
    for k, v in os.environ.items():
        if not k or "\x00" in k or "\x00" in v:
            continue
        ku = k.upper()
        if ku in allowed_upper:
            trimmed = v.strip()
            if trimmed:
                out[ku] = trimmed
    return out


_ISOLATED_ENV_URL_CRED_KEYS: Final[frozenset[str]] = frozenset(
    {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "HF_ENDPOINT",
        "UV_INDEX_URL",
        "NPM_CONFIG_REGISTRY",
    }
)


def build_isolated_python_env(*, include_toolchain_env: bool = False) -> dict[str, str]:
    """輸入前提：`include_toolchain_env` 為純 `bool`（預設 `False`）。OS 互動與脫敏：自 `os.environ` 僅放行系統基礎路徑／語系／CA 憑證白名單（`include_toolchain_env=True` 時直接併入已完成脫敏之 `extract_toolchain_env` 結果），徹底剝離 `PYTHON*`、`PIP_*`、`VIRTUAL_ENV`、`YSCB_*`、`_YSCB_*` 與 `_HIJACK_ENV_UPPER`，遮罩代理 URL 憑證並強制寫入 `PYTHONNOUSERSITE=1` 與 `PIP_DISABLE_PIP_VERSION_CHECK=1`。回傳保證與拋錯條件：回傳隔離環境 `dict[str, str]`；旗標非純 `bool` 拋出 `ValueError`。"""
    require_pure_bool(include_toolchain_env, "build_isolated_python_env.include_toolchain_env")
    clean: dict[str, str] = {}
    for k, v in os.environ.items():
        if not k or "\x00" in k or "\x00" in v:
            continue
        try:
            k.encode("utf-8")
            v.encode("utf-8")
        except UnicodeEncodeError:
            continue
        ku = k.upper()
        if (
            ku in _HIJACK_ENV_UPPER
            or ku.startswith(("PYTHON", "PIP_", "_YSCB_", "YSCB_"))
            or ku == "VIRTUAL_ENV"
        ):
            continue
        if ku in _ISOLATED_SYS_ENV_ALLOW_UPPER or ku.startswith("LC_"):
            clean[k] = _scrub_inline_url_credentials(v) if ku in _ISOLATED_ENV_URL_CRED_KEYS else v
    if include_toolchain_env:
        clean.update(extract_toolchain_env(os.environ))
    clean["PYTHONNOUSERSITE"] = "1"
    clean["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    return clean
