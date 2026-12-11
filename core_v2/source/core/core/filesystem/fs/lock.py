"""職責邊界：提供跨行程／跨執行緒可取消建議鎖 FileLock（支援共享鎖、獨占鎖與無死鎖升降級）以及三件式跨行程租約釘選原語（.lock / .owner.json / .pin）；不負責業務狀態持久化或 VFS 路徑權限判定。
信任等級：公開建構與輔助函式要求已正規化之 HostPath 與純型別控制參數，且在開啟鎖檔與轉換閘門檔前後強制執行無 Symlink/Reparse 驗證與 S_ISREG 常規檔核對。
並發與跨平台 I/O 不變量：以 Condition(RLock) _guard 保護五階段狀態機與 _acquire_gen 世代號，支援任意執行緒安全呼叫 release() 中斷等待；鎖升級嚴格遵守 .upg 預留閘 -> .xchg 轉換閘 -> 主鎖之全域鎖序，封裝 POSIX flock 原地轉換（含 inode 置換偵測）與 Win32 LockFileEx [0, 1) 位元組區間重鎖。
"""

from __future__ import annotations

from dataclasses import dataclass
import errno
from enum import Enum
import os
import stat
import threading
import time
import uuid
from typing import Callable, Optional

from core.filesystem.fs.atomic import (
    is_symlink_or_reparse,
    assert_no_symlink_raw_path,
    atomic_write_json,
    has_symlink_raw_path,
    read_json_dict,
    resolve_contained_subpath,
    silent_unlink,
)
from core.foundation.errors import ErrorCode, TaskCancelledException, YscbError, safe_exception_summary
from core.foundation.observability import (
    CancellationToken,
    clamp_wait_sec,
)
from core.foundation.primitives import IS_WINDOWS, HostPath, JsonObject, require_pure_bool, require_pure_str
from core.foundation.proc import get_process_start_tag, is_process_alive

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _K32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _Overlapped(ctypes.Structure):
        """封裝 Win32 LockFileEx / UnlockFileEx 所需之 OVERLAPPED C 結構，固定鎖定檔案起始位移 [0, 1) 位元組區間。Post-init Invariants：所有位移與事件控制代碼欄位初始化為零值。"""
        _fields_ = (
            ("Internal", ctypes.c_void_p),
            ("InternalHigh", ctypes.c_void_p),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        )

    _LOCKFILE_EXCLUSIVE_LOCK = 0x00000002
    _LOCKFILE_FAIL_IMMEDIATELY = 0x00000001
    _WIN_LOCK_EX = _K32.LockFileEx
    _WIN_LOCK_EX.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_Overlapped),
    )
    _WIN_LOCK_EX.restype = wintypes.BOOL
    _WIN_UNLOCK_EX = _K32.UnlockFileEx
    _WIN_UNLOCK_EX.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(_Overlapped),
    )
    _WIN_UNLOCK_EX.restype = wintypes.BOOL
else:
    import fcntl

_LOCK_OPEN_FLAGS = os.O_CREAT | os.O_RDWR | (0 if IS_WINDOWS else os.O_NOFOLLOW)


def _map_lock_os_error(raw_path: str, exc: OSError) -> YscbError:
    """接收原始鎖檔路徑 raw_path 與底層 OSError，若 errno 為 ELOOP 或路徑檢出 Symlink/Reparse 則映射為 SECURITY_GATED，其餘檔案系統錯誤統一映射為 DAEMON_UNAVAILABLE 之 YscbError 回傳。"""
    if exc.errno == errno.ELOOP or is_symlink_or_reparse(raw_path):
        return YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink lock file: {raw_path}")
    return YscbError(
        ErrorCode.DAEMON_UNAVAILABLE,
        f"Filesystem lock I/O error on '{raw_path}': {safe_exception_summary(exc)}",
    )


# Why: 開啟前後雙驗無連結並強制 O_NOFOLLOW 與 fstat S_ISREG，防止攻擊者將鎖檔導向敏感檔案或命名管道 FIFO。
def _open_nofollow_lock_fd(raw_path: str) -> int:
    """接收原始鎖檔路徑 raw_path，於開啟前後雙重驗證無連結並以 O_CREAT|O_RDWR|O_NOFOLLOW 開啟後透過 fstat 確認為常規檔（S_ISREG）；成功回傳 int fd，違規立即關閉 fd 並拋出 YscbError。"""
    assert_no_symlink_raw_path(raw_path)
    try:
        fd = os.open(raw_path, _LOCK_OPEN_FLAGS, 0o666)
    except OSError as exc:
        raise _map_lock_os_error(raw_path, exc) from exc
    try:
        f_st = os.fstat(fd)
        if not stat.S_ISREG(f_st.st_mode) or has_symlink_raw_path(raw_path):
            raise YscbError(
                ErrorCode.SECURITY_GATED if has_symlink_raw_path(raw_path) else ErrorCode.DAEMON_UNAVAILABLE,
                f"Lock target is not a regular non-symlink file: {raw_path}",
            )
        return fd
    except BaseException:
        _safe_close_fd(fd)
        raise


def _ensure_lock_parent_dir(lock_path: HostPath) -> None:
    """接收鎖檔 HostPath lock_path，於建立父目錄前後執行 assert_no_symlink_raw_path 確保整條父目錄鏈無符號連結；成功回傳 None，含連結或建立失敗拋 YscbError。"""
    raw_lock = str(lock_path)
    assert_no_symlink_raw_path(raw_lock)
    try:
        os.makedirs(str(lock_path.path.parent), exist_ok=True)
    except OSError as exc:
        raise _map_lock_os_error(raw_lock, exc) from exc
    assert_no_symlink_raw_path(raw_lock)


class _LockPhase(Enum):
    """定義 FileLock 內部五階段生命週期列舉（IDLE、ACQUIRING、HELD、TRANSITIONING、RELEASING）。Post-init Invariants：所有狀態轉移均在實例 _guard 條件鎖保護下執行，協調跨執行緒 release() 搶占取消。"""
    IDLE = "idle"
    ACQUIRING = "acquiring"
    HELD = "held"
    TRANSITIONING = "transitioning"
    RELEASING = "releasing"


def _try_os_lock(fd: int, *, shared: bool) -> bool:
    """接收已開啟鎖檔 fd 與 shared 布林旗標，以非阻塞模式呼叫 Win32 LockFileEx(LOCKFILE_FAIL_IMMEDIATELY) 或 POSIX fcntl.flock(LOCK_NB)；成功取鎖回傳 True，鎖衝突或暫時不可得回傳 False。"""
    if IS_WINDOWS:
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(fd))
        flags = _LOCKFILE_FAIL_IMMEDIATELY | (0 if shared else _LOCKFILE_EXCLUSIVE_LOCK)
        ov = _Overlapped()
        return bool(_WIN_LOCK_EX(handle, flags, 0, 1, 0, ctypes.byref(ov)))
    mode = (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB
    try:
        fcntl.flock(fd, mode)
        return True
    except (BlockingIOError, PermissionError, OSError):
        return False


def _os_unlock(fd: int) -> None:
    """接收已開啟鎖檔 fd，呼叫 Win32 UnlockFileEx 解鎖 [0, 1) 位元組區間或 POSIX fcntl.flock(LOCK_UN) 釋放建議鎖，任何底層 OSError 靜默吞除以保證清理路徑冪等不拋錯。"""
    if IS_WINDOWS:
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(fd))
        ov = _Overlapped()
        _WIN_UNLOCK_EX(handle, 0, 1, 0, ctypes.byref(ov))
    else:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass


def _try_acquire_under_xchg_fd(fd: int, xchg_fd: Optional[int], *, shared: bool) -> bool:
    """接收主鎖 fd、可選 Win32 .xchg 閘門鎖 xchg_fd 與 shared 旗標；若有 xchg_fd 則先非阻塞取得其共享鎖防止與升降級視窗交錯，嘗試鎖定主鎖後於 finally 解鎖 xchg_fd，回傳是否成功取鎖之 bool。"""
    if xchg_fd is None:
        return _try_os_lock(fd, shared=shared)
    if not _try_os_lock(xchg_fd, shared=True):
        return False
    try:
        return _try_os_lock(fd, shared=shared)
    finally:
        _os_unlock(xchg_fd)


def _safe_close_fd(fd: int) -> None:
    """接收作業系統檔案描述符 fd，執行 os.close(fd) 並靜默忽略 OSError（如已關閉之 EBADF），確保異常回滾與釋放路徑零洩漏且不拋錯。"""
    try:
        os.close(fd)
    except OSError:
        pass


class _ExternalLockDisplacedError(Exception):
    """標記 POSIX 升級輪詢期間原持有之共享鎖遭外部行程刪除重建或搶占之內部控制流例外。Post-init Invariants：僅於模組內部捕獲並轉譯為 YscbError(DAEMON_UNAVAILABLE)。"""


class FileLock:
    """支援共享／獨占模式、線上鎖升降級、CancellationToken 取消與跨執行緒安全釋放之跨行程檔案建議鎖。Post-init Invariants：_guard 統轄 _fd、_phase 與 _acquire_gen；退出或失敗後保證關閉所有輔助閘門與底層 fd 並回到 IDLE。"""

    def __init__(self, lock_path: HostPath, *, allow_transitions: bool = True) -> None:
        """接收鎖檔 HostPath lock_path 與純 bool 旗標 allow_transitions，驗證型別後初始化 _guard 條件鎖、IDLE 狀態與世代計數器（建構期零磁碟 I/O）；型別不符拋 ValueError。"""
        require_pure_bool(allow_transitions, "FileLock allow_transitions")
        self._lock_path = lock_path
        self._allow_transitions = allow_transitions
        self._guard = threading.Condition(threading.RLock())
        self._fd: Optional[int] = None
        self._held_shared: Optional[bool] = None
        self._phase: _LockPhase = _LockPhase.IDLE
        self._owner_tid: Optional[int] = None
        self._acquire_gen: int = 0
        self._release_cancel = CancellationToken()

    @property
    def lock_path(self) -> HostPath:
        """無鎖回傳建構時綁定之不可變鎖檔 HostPath 實例（零 I/O）。"""
        return self._lock_path

    @property
    def is_acquired(self) -> bool:
        """於 _guard 保護下檢查底層 _fd 非 None 且當前階段處於 HELD 或 TRANSITIONING，回傳當前是否有效持鎖之 bool。"""
        with self._guard:
            return self._fd is not None and self._phase in (_LockPhase.HELD, _LockPhase.TRANSITIONING)

    @property
    def is_shared(self) -> bool:
        """於 _guard 保護下檢查目前有效持鎖且 _held_shared 為 True，回傳當前是否處於共享鎖模式之 bool。"""
        with self._guard:
            return bool(self._fd is not None and self._held_shared is True)

    def _fd_matches_lock_inode(self, fd: int) -> bool:
        """驗證已開啟鎖檔 fd 是否仍對應磁碟路徑當前實體：Win32 因刪除鎖定保護直接回傳 True；POSIX 比對 fstat(fd) 與 lstat(_lock_path) 皆為常規檔且 (st_dev, st_ino) 完全一致，防止鎖定遭 unlink 孤立之舊 inode。"""
        if IS_WINDOWS:
            return True
        try:
            f_st = os.fstat(fd)
            p_st = os.lstat(str(self._lock_path))
            return stat.S_ISREG(p_st.st_mode) and (f_st.st_dev, f_st.st_ino) == (p_st.st_dev, p_st.st_ino)
        except OSError:
            return False

    def _commit_acquired_fd(self, fd: int, *, shared: bool) -> None:
        """於取得作業系統鎖與 inode 驗證通過後在 _guard 下提交狀態：若未遭跨執行緒 release() 標記為 RELEASING 則寫入 _fd 並轉為 HELD；否則立即回滾解鎖關閉 fd、喚醒等待者並拋出 TaskCancelledException（TASK_CANCELLED）。"""
        aborted = False
        with self._guard:
            if self._phase == _LockPhase.RELEASING:
                aborted = True
                self._held_shared = None
                self._phase = _LockPhase.IDLE
                self._owner_tid = None
                self._guard.notify_all()
            else:
                self._fd = fd
                self._held_shared = shared
                self._phase = _LockPhase.HELD
                self._owner_tid = None
                self._guard.notify_all()
        if aborted:
            try:
                _os_unlock(fd)
            finally:
                _safe_close_fd(fd)
            raise TaskCancelledException(f"FileLock released during acquire: {self._lock_path}")

    def _wait_poll_slice(
        self,
        max_slice: float,
        deadline: Optional[float],
        cancel_token: Optional[CancellationToken] = None,
    ) -> None:
        """於輪詢取鎖等待期間註冊 CancellationToken 回呼喚醒 _guard，依剩餘期限與切片上限進入 _guard.wait 休眠（finally 解除註冊回呼），避免忙等並確保取消或 release() 零延遲喚醒。"""
        rem = max_slice if deadline is None else min(max_slice, max(0.001, deadline - time.monotonic()))

        def _notify(_p: bool, _r: str) -> None:
            with self._guard:
                self._guard.notify_all()

        unreg = cancel_token.register_callback(_notify) if cancel_token is not None else None
        try:
            with self._guard:
                if self._phase == _LockPhase.RELEASING or (cancel_token is not None and cancel_token.is_cancelled):
                    return
                self._guard.wait(timeout=rem)
        finally:
            if unreg is not None:
                unreg()

    def acquire(
        self,
        *,
        shared: bool = False,
        blocking: bool = True,
        timeout_sec: Optional[float] = None,
        cancel_token: Optional[CancellationToken] = None,
    ) -> bool:
        """接收 shared、blocking、timeout_sec 與 cancel_token，檢查非重入後開啟無連結鎖檔（啟用升降級時同步開啟 .xchg 閘門）並輪詢取鎖及核對 inode；成功回傳 True，非阻塞衝突回傳 False，重入拋 RuntimeError，取消或逾時關閉 fd 並拋 YscbError。"""
        require_pure_bool(shared, "FileLock.acquire shared")
        require_pure_bool(blocking, "FileLock.acquire blocking")
        safe_timeout = clamp_wait_sec(timeout_sec, allow_inf=False, label="FileLock timeout_sec")
        with self._guard:
            if self._phase != _LockPhase.IDLE or self._fd is not None:
                raise RuntimeError(f"FileLock already acquired or busy on this instance: {self._lock_path}")
            self._acquire_gen += 1
            acq_gen = self._acquire_gen
            self._phase = _LockPhase.ACQUIRING
            self._owner_tid = threading.get_ident()
            self._release_cancel = CancellationToken()

        fd: Optional[int] = None
        xchg_fd: Optional[int] = None
        try:
            _ensure_lock_parent_dir(self._lock_path)
            raw_path = str(self._lock_path)
            fd = _open_nofollow_lock_fd(raw_path)
            if self._allow_transitions and not raw_path.endswith((".xchg", ".upg")):
                xchg_fd = _open_nofollow_lock_fd(f"{raw_path}.xchg")
            deadline = (time.monotonic() + safe_timeout) if safe_timeout is not None else None
            displaced_retries = 0
            while True:
                if cancel_token is not None:
                    cancel_token.raise_if_cancelled()
                with self._guard:
                    if self._phase == _LockPhase.RELEASING:
                        raise TaskCancelledException(f"FileLock aborted during acquire: {self._lock_path}")
                if _try_acquire_under_xchg_fd(fd, xchg_fd, shared=shared):
                    if self._fd_matches_lock_inode(fd):
                        committed_fd = fd
                        fd = None
                        self._commit_acquired_fd(committed_fd, shared=shared)
                        return True
                    # Why: POSIX 下等待期間鎖檔若遭外部 unlink 重建，必須釋放孤立舊 inode 並重開新路徑重試，防止雙獨占鎖失守。
                    _os_unlock(fd)
                    _safe_close_fd(fd)
                    fd = None
                    displaced_retries += 1
                    if not blocking and displaced_retries > 2:
                        with self._guard:
                            self._held_shared = None
                            self._phase = _LockPhase.IDLE
                            self._owner_tid = None
                            self._guard.notify_all()
                        return False
                    if deadline is not None and time.monotonic() >= deadline:
                        raise YscbError(ErrorCode.TASK_TIMEOUT, f"Timed out waiting for file lock: {self._lock_path}")
                    _ensure_lock_parent_dir(self._lock_path)
                    fd = _open_nofollow_lock_fd(raw_path)
                    continue
                if not blocking:
                    _safe_close_fd(fd)
                    fd = None
                    with self._guard:
                        self._held_shared = None
                        self._phase = _LockPhase.IDLE
                        self._owner_tid = None
                        self._guard.notify_all()
                    return False
                if deadline is not None and time.monotonic() >= deadline:
                    raise YscbError(ErrorCode.TASK_TIMEOUT, f"Timed out waiting for file lock: {self._lock_path}")
                self._wait_poll_slice(0.01, deadline, cancel_token)
        except BaseException:
            if fd is not None:
                _safe_close_fd(fd)
            rollback_fd: Optional[int] = None
            with self._guard:
                if self._acquire_gen == acq_gen:
                    rollback_fd = self._fd
                    self._fd = None
                    self._held_shared = None
                    self._phase = _LockPhase.IDLE
                    self._owner_tid = None
                    self._guard.notify_all()
            if rollback_fd is not None:
                try:
                    _os_unlock(rollback_fd)
                finally:
                    _safe_close_fd(rollback_fd)
            raise
        finally:
            if xchg_fd is not None:
                _safe_close_fd(xchg_fd)

    def release(self) -> None:
        """允許由任意執行緒冪等呼叫以釋放鎖定：IDLE 直接返回；HELD 立即摘除 _fd 於鎖外解鎖關閉；若他緒正處於 ACQUIRING 或 TRANSITIONING 則觸發 _release_cancel 並等待該世代安全歸零為 IDLE。"""
        cur_tid = threading.get_ident()
        fd_to_close: Optional[int] = None
        rel_tok: Optional[CancellationToken] = None
        seen_gen = 0
        with self._guard:
            if self._phase == _LockPhase.IDLE:
                return
            seen_gen = self._acquire_gen
            if self._phase in (_LockPhase.ACQUIRING, _LockPhase.TRANSITIONING, _LockPhase.RELEASING):
                self._phase = _LockPhase.RELEASING
                rel_tok = self._release_cancel
                self._guard.notify_all()
            else:
                fd_to_close = self._fd
                self._fd = None
                self._held_shared = None
                self._phase = _LockPhase.RELEASING
                self._owner_tid = cur_tid
                self._guard.notify_all()
        if rel_tok is not None:
            rel_tok.cancel(reason=f"FileLock released: {self._lock_path}")
            with self._guard:
                while (
                    self._acquire_gen == seen_gen
                    and self._owner_tid != cur_tid
                    and self._phase != _LockPhase.IDLE
                ):
                    self._guard.wait(timeout=0.02)
            return
        try:
            if fd_to_close is not None:
                try:
                    _os_unlock(fd_to_close)
                finally:
                    _safe_close_fd(fd_to_close)
        finally:
            with self._guard:
                self._phase = _LockPhase.IDLE
                self._owner_tid = None
                self._guard.notify_all()

    def _begin_transition(self) -> Optional[int]:
        """於升降級入口在 _guard 下驗證 allow_transitions 已啟用、目前處於 HELD 且無併發轉換，檢查是否已在目標模式後將狀態切換為 TRANSITIONING 並綁定當前執行緒 ID；回傳底層 fd（無須轉換回傳 None），違規拋 RuntimeError。"""
        if not self._allow_transitions:
            raise RuntimeError(f"Lock transitions disabled on FileLock: {self._lock_path}")
        with self._guard:
            if self._phase != _LockPhase.HELD or self._fd is None:
                return None
            self._phase = _LockPhase.TRANSITIONING
            self._owner_tid = threading.get_ident()
            return self._fd

    def _poll_lock_mode(
        self,
        fd: int,
        *,
        shared: bool,
        deadline: Optional[float],
        cancel_token: Optional[CancellationToken],
        timeout_code: ErrorCode,
        timeout_msg: str,
    ) -> None:
        """接收鎖檔 fd、目標 shared 模式、絕對截止時間與合併取消權杖，以 5ms 退避切片輪詢 _try_os_lock 直至成功；途中若取消或逾時則拋出對應 YscbError。"""
        while True:
            with self._guard:
                if self._phase == _LockPhase.RELEASING:
                    raise TaskCancelledException(f"FileLock released during transition: {self._lock_path}")
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            if _try_os_lock(fd, shared=shared):
                return
            if deadline is not None and time.monotonic() >= deadline:
                raise YscbError(timeout_code, timeout_msg)
            self._wait_poll_slice(0.005, deadline, cancel_token)

    def _end_transition(self, fd: int, *, close_now: bool, raising: bool) -> None:
        """於升降級結束之 finally 區段收斂狀態：若未失鎖且未遭跨執行緒 release() 則切回 HELD；否則解鎖關閉 fd 並歸零為 IDLE，若係遭外部 release() 中斷且當前未拋錯則補拋 TaskCancelledException（TASK_CANCELLED）。"""
        was_released = False
        with self._guard:
            was_released = self._phase == _LockPhase.RELEASING
            if not (close_now or was_released):
                self._phase = _LockPhase.HELD
                self._owner_tid = None
                self._guard.notify_all()
                return
            self._fd = None
            self._held_shared = None
            self._phase = _LockPhase.RELEASING
        try:
            try:
                _os_unlock(fd)
            finally:
                _safe_close_fd(fd)
        finally:
            with self._guard:
                self._phase = _LockPhase.IDLE
                self._owner_tid = None
                self._guard.notify_all()
        if was_released and not raising:
            raise TaskCancelledException(f"FileLock released during transition: {self._lock_path}")

    def _try_restore_shared_after_failed_upgrade(
        self,
        fd: int,
        timeout_sec: Optional[float],
    ) -> bool:
        """於 Win32 釋放共享鎖嘗試升級獨占鎖失敗後，在未遭 release() 前提下先立即重試取得共享鎖，未果則於 0.5..2.0 秒救援視窗內輪詢恢復原共享鎖；成功恢復回傳 True，否則回傳 False 交由呼叫端作廢 fd。"""
        with self._guard:
            if self._phase == _LockPhase.RELEASING:
                return False
        if _try_os_lock(fd, shared=True):
            return True
        eff_tmo = 2.0 if timeout_sec is None else min(2.0, max(0.5, timeout_sec))
        try:
            restore_dl = time.monotonic() + eff_tmo
            self._poll_lock_mode(
                fd,
                shared=True,
                deadline=restore_dl,
                cancel_token=self._release_cancel,
                timeout_code=ErrorCode.TASK_TIMEOUT,
                timeout_msg="Timed out restoring shared file lock after failed upgrade.",
            )
            return True
        except Exception:
            return False

    def _acquire_transition_gate(
        self,
        timeout_sec: Optional[float],
        cancel_token: Optional[CancellationToken],
        timeout_code: ErrorCode,
    ) -> FileLock:
        """組合外部 cancel_token 與內部 _release_cancel，在給定時限內阻塞取得 <lock_path>.xchg 獨占轉換閘門鎖以阻擋新進取鎖者介入升降級視窗；成功回傳已取鎖之閘門 FileLock，失敗拋 YscbError。"""
        xchg_raw = f"{self._lock_path}.xchg"
        if has_symlink_raw_path(xchg_raw) or has_symlink_raw_path(str(self._lock_path)):
            raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink lock transition gate: {xchg_raw}")
        merged_tok, detach_merged = CancellationToken.combine(self._release_cancel, cancel_token)
        gate = FileLock(HostPath(xchg_raw), allow_transitions=False)
        try:
            gate.acquire(shared=False, blocking=True, timeout_sec=timeout_sec, cancel_token=merged_tok)
        except TaskCancelledException as exc:
            if self._release_cancel.is_cancelled and (cancel_token is None or not cancel_token.is_cancelled):
                raise TaskCancelledException(f"FileLock released during transition: {self._lock_path}") from exc
            raise
        except YscbError as exc:
            if exc.detail.code == ErrorCode.TASK_TIMEOUT and timeout_code != ErrorCode.TASK_TIMEOUT:
                raise YscbError(
                    timeout_code,
                    f"Timed out waiting on lock transition gate: {self._lock_path}",
                ) from exc
            raise
        finally:
            detach_merged()
        return gate

    def _acquire_upgrade_reservation_gate(self) -> FileLock:
        """於 shared -> exclusive 升級最前端非阻塞嘗試取得 <lock_path>.upg 獨占預留閘門鎖；成功回傳閘門 FileLock，若已被另一升級者持有則立即拋出 YscbError(ILLEGAL_LOCK_REENTRANCY) 阻斷雙讀端互等死鎖。"""
        upg_raw = f"{self._lock_path}.upg"
        if has_symlink_raw_path(upg_raw) or has_symlink_raw_path(str(self._lock_path)):
            raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink lock upgrade reservation: {upg_raw}")
        upg_gate = FileLock(HostPath(upg_raw), allow_transitions=False)
        if not upg_gate.acquire(shared=False, blocking=False):
            raise YscbError(
                ErrorCode.ILLEGAL_LOCK_REENTRANCY,
                f"Concurrent shared-to-exclusive lock upgrade deadlock detected on: {self._lock_path}",
            )
        return upg_gate

    def _poll_posix_upgrade_preserving_shared(
        self,
        fd: int,
        deadline: Optional[float],
        cancel_token: Optional[CancellationToken],
        shared_at_risk: list[bool],
    ) -> None:
        """於 POSIX 升級期間輪詢 flock(LOCK_EX|LOCK_NB) 原地升級並驗證路徑 inode 未遭置換；每次未取得獨占鎖時重申 LOCK_SH 驗證原共享鎖仍在，若遭搶占或置換則拋出 _ExternalLockDisplacedError。"""
        while True:
            with self._guard:
                if self._phase == _LockPhase.RELEASING:
                    raise TaskCancelledException(f"FileLock released during transition: {self._lock_path}")
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            shared_at_risk[0] = True
            if _try_os_lock(fd, shared=False):
                if not self._fd_matches_lock_inode(fd):
                    _os_unlock(fd)
                    raise _ExternalLockDisplacedError()
                shared_at_risk[0] = False
                return
            if not _try_os_lock(fd, shared=True) or not self._fd_matches_lock_inode(fd):
                raise _ExternalLockDisplacedError()
            shared_at_risk[0] = False
            if deadline is not None and time.monotonic() >= deadline:
                raise YscbError(
                    ErrorCode.TASK_TIMEOUT,
                    f"Timed out upgrading shared lock to exclusive: {self._lock_path}",
                )
            self._wait_poll_slice(0.005, deadline, cancel_token)

    # Why: 嚴格依序取得 .upg 非阻塞預留閘與 .xchg 獨占轉換閘，消除雙共享鎖同升死鎖並阻絕 Win32 解鎖重鎖瞬間遭外部插隊。
    def upgrade_to_exclusive(
        self,
        *,
        timeout_sec: Optional[float] = None,
        cancel_token: Optional[CancellationToken] = None,
    ) -> None:
        """將當前持有之共享鎖原子或受閘門保護升級為獨占鎖：依序取得 .upg 非阻塞預留閘與 .xchg 獨占轉換閘後執行 POSIX 原地升級或 Win32 重鎖（失敗嘗試恢復共享鎖，無法恢復則關閉 fd 轉 IDLE 並拋錯）。"""
        safe_timeout = clamp_wait_sec(timeout_sec, allow_inf=False, label="FileLock transition timeout_sec")
        fd = self._begin_transition()
        if fd is None:
            raise RuntimeError(f"FileLock not currently held for upgrade: {self._lock_path}")
        deadline = (time.monotonic() + safe_timeout) if safe_timeout is not None else None
        failed_unrestored = False
        unlocked_win32 = False
        posix_shared_at_risk = [False]
        raising = False
        upg_gate: Optional[FileLock] = None
        xchg_gate: Optional[FileLock] = None
        try:
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            if self._held_shared is False:
                return
            upg_gate = self._acquire_upgrade_reservation_gate()
            rem_gate = None if deadline is None else max(0.0, deadline - time.monotonic())
            xchg_gate = self._acquire_transition_gate(rem_gate, cancel_token, ErrorCode.TASK_TIMEOUT)
            if IS_WINDOWS:
                _os_unlock(fd)
                unlocked_win32 = True
                self._poll_lock_mode(
                    fd,
                    shared=False,
                    deadline=deadline,
                    cancel_token=cancel_token,
                    timeout_code=ErrorCode.TASK_TIMEOUT,
                    timeout_msg=f"Timed out upgrading shared lock to exclusive: {self._lock_path}",
                )
            else:
                self._poll_posix_upgrade_preserving_shared(fd, deadline, cancel_token, posix_shared_at_risk)
            with self._guard:
                self._held_shared = False
        except _ExternalLockDisplacedError as exc:
            raising = True
            failed_unrestored = True
            raise YscbError(
                ErrorCode.DAEMON_UNAVAILABLE,
                f"Shared lock displaced by external exclusive writer during upgrade: {self._lock_path}",
            ) from exc
        except BaseException:
            raising = True
            if unlocked_win32 or posix_shared_at_risk[0]:
                failed_unrestored = not self._try_restore_shared_after_failed_upgrade(fd, safe_timeout)
            else:
                failed_unrestored = not self._fd_matches_lock_inode(fd)
            raise
        finally:
            if xchg_gate is not None:
                xchg_gate.release()
            if upg_gate is not None:
                upg_gate.release()
            self._end_transition(fd, close_now=failed_unrestored, raising=raising)

    def downgrade_to_shared(
        self,
        *,
        timeout_sec: float = 10.0,
        cancel_token: Optional[CancellationToken] = None,
    ) -> None:
        """將當前持有之獨占鎖降級為共享鎖：POSIX 直接呼叫 flock(LOCK_SH|LOCK_NB) 原地降級；Win32 先取得 .xchg 獨占閘門再解鎖重取共享鎖，若途中失鎖則關閉 fd 轉 IDLE 並拋出 DAEMON_UNAVAILABLE。"""
        assert_t = clamp_wait_sec(timeout_sec, allow_inf=False, allow_none=False, label="FileLock downgrade timeout_sec")
        fd = self._begin_transition()
        if fd is None:
            raise RuntimeError(f"FileLock not currently held for downgrade: {self._lock_path}")
        deadline = time.monotonic() + assert_t
        failed_close = False
        unlocked_for_downgrade = False
        raising = False
        xchg_gate: Optional[FileLock] = None
        try:
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            if self._held_shared is True:
                return
            acquired_fast = False
            if IS_WINDOWS:
                rem_gate = max(0.0, deadline - time.monotonic())
                xchg_gate = self._acquire_transition_gate(rem_gate, cancel_token, ErrorCode.TASK_TIMEOUT)
                _os_unlock(fd)
                unlocked_for_downgrade = True
                if _try_os_lock(fd, shared=True):
                    unlocked_for_downgrade = False
                    acquired_fast = True
            if not acquired_fast:
                self._poll_lock_mode(
                    fd,
                    shared=True,
                    deadline=deadline,
                    cancel_token=cancel_token,
                    timeout_code=ErrorCode.TASK_TIMEOUT,
                    timeout_msg=f"Timed out downgrading exclusive lock to shared: {self._lock_path}",
                )
                unlocked_for_downgrade = False
            if not self._fd_matches_lock_inode(fd):
                raise YscbError(
                    ErrorCode.DAEMON_UNAVAILABLE,
                    f"Lock file inode displaced during downgrade: {self._lock_path}",
                )
            with self._guard:
                self._held_shared = True
        except BaseException:
            raising = True
            failed_close = unlocked_for_downgrade or not self._fd_matches_lock_inode(fd)
            raise
        finally:
            if xchg_gate is not None:
                xchg_gate.release()
            self._end_transition(fd, close_now=failed_close, raising=raising)

    def __enter__(self) -> FileLock:
        """支援 with 上下文管理器進入點，以預設獨占阻塞模式呼叫 self.acquire(blocking=True) 並回傳 self；取鎖失敗依 acquire 契約拋錯。"""
        self.acquire(blocking=True)
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        """支援 with 上下文管理器退出點，無條件呼叫 self.release() 釋放作業系統鎖並關閉底層 fd，回傳 None 不吞除區塊內例外。"""
        _ = (exc_type, exc, tb)
        self.release()


@dataclass(frozen=True, slots=True)
class CrossProcessLockPaths:
    """封裝單一鎖定主題之三件式跨行程協調路徑（主鎖 lock_path、存活租約 owner_path、讀取釘選閘 pin_path）不可變值物件。Post-init Invariants：三個欄位皆為已通過無連結收納驗證之同目錄 HostPath。"""

    lock_file: FileLock
    owner_path: HostPath
    pin_path: HostPath

    @classmethod
    def for_stem(
        cls,
        locks_dir: HostPath,
        stem: str,
        *,
        allow_transitions: bool = True,
    ) -> CrossProcessLockPaths:
        """接收鎖目錄 HostPath locks_dir 與非空純字串主題名 stem，驗證 stem 為合法單一相對區段後解析出 <stem>.lock、<stem>.owner.json 與 <stem>.pin 三個收納 HostPath 建構實例；違規拋 TypeError/ValueError/YscbError。"""
        require_pure_str(stem, "lock stem", non_empty=True)
        return cls(
            lock_file=FileLock(
                resolve_contained_subpath(locks_dir, f"{stem}.lock"),
                allow_transitions=allow_transitions,
            ),
            owner_path=resolve_contained_subpath(locks_dir, f"{stem}.owner.json"),
            pin_path=resolve_contained_subpath(locks_dir, f"{stem}.pin"),
        )


def read_live_owner_dict(owner_path: HostPath) -> Optional[JsonObject]:
    """接收租約檔 HostPath owner_path，以無連結模式讀取 JSON 物件並驗證 pid 為正整數、對應行程仍存活且 process_start_tag 與作業系統實際啟動指紋吻合（防範 PID 重用誤判）；有效回傳 JsonObject，否則回傳 None。"""
    doc = read_json_dict(owner_path)
    if doc is None:
        return None
    pid_raw = doc.get("pid")
    if type(pid_raw) is not int or pid_raw <= 0 or not is_process_alive(pid_raw):
        return None
    rec_tag = doc.get("start_tag")
    if type(rec_tag) is str and rec_tag:
        live_tag = get_process_start_tag(pid_raw)
        if live_tag is None:
            if not is_process_alive(pid_raw):
                return None
        elif live_tag != rec_tag:
            return None
    return doc


def write_cross_proc_owner_json(owner_path: HostPath, payload: JsonObject) -> None:
    """接收租約檔 HostPath owner_path 與元資料映射 payload，複製並自動補齊隨機 lease_nonce 與當前 pid 之 process_start_tag 後委派 atomic_write_json 原子落盤；非法映射或 I/O 失敗拋錯。"""
    enriched = dict(payload)
    enriched.setdefault("lease_nonce", uuid.uuid4().hex)
    pid_raw = enriched.get("pid")
    if type(pid_raw) is int and pid_raw > 0 and "start_tag" not in enriched:
        st_tag = get_process_start_tag(pid_raw)
        if st_tag is not None:
            enriched["start_tag"] = st_tag
    try:
        atomic_write_json(owner_path, enriched)
    except OSError as exc:
        raise _map_lock_os_error(str(owner_path), exc) from exc


# Why: 取得 .pin 共享鎖前後雙重核對 owner_pred，配合退出端獨占 .pin 刪除閘門，徹底消除跨行程探活與關機間之 TOCTOU。
def acquire_verified_cross_proc_pin(
    owner_path: HostPath,
    pin_path: HostPath,
    owner_pred: Callable[[HostPath], bool],
    *,
    timeout_sec: float,
    cancel_token: CancellationToken,
) -> Optional[FileLock]:
    """接收 owner_path、pin_path 與租約驗證述詞 owner_pred，先預檢租約有效再取得 pin_path 共享鎖，持鎖後二次重讀驗證同一租約未於競態視窗內更動或退出；通過回傳已持共享鎖之 FileLock，否則釋鎖回傳 None。"""
    if not owner_pred(owner_path):
        return None
    pin_lk = FileLock(pin_path, allow_transitions=False)
    pin_lk.acquire(shared=True, blocking=True, timeout_sec=timeout_sec, cancel_token=cancel_token)
    try:
        if owner_pred(owner_path):
            return pin_lk
    except BaseException:
        pin_lk.release()
        raise
    pin_lk.release()
    return None


def _spawn_deferred_owner_unlink(owner_path: HostPath, pin_path: HostPath, expected_doc: JsonObject) -> None:
    """於 unlink_owner_under_pin 寬限期內仍有外部讀者釘選 .pin 時啟動背景 daemon 執行緒，在最多 30 秒內等待取得 .pin 獨占鎖並核對磁碟 JSON 與預期舊租約完全一致後才執行 silent_unlink，避免誤刪新任擁有者租約。"""
    def _reap_when_unpinned() -> None:
        reap_gate = FileLock(pin_path, allow_transitions=False)
        acquired = False
        try:
            acquired = reap_gate.acquire(shared=False, blocking=True, timeout_sec=30.0)
            if acquired and read_json_dict(owner_path) == expected_doc:
                silent_unlink(owner_path)
        except YscbError:
            return
        finally:
            if acquired:
                reap_gate.release()

    try:
        threading.Thread(target=_reap_when_unpinned, name="yscb-owner-pin-reap", daemon=True).start()
    except RuntimeError:
        return


def unlink_owner_under_pin(
    owner_path: HostPath,
    pin_path: HostPath,
    after_unlink: Callable[[], None],
    *,
    grace_timeout_sec: float = 5.0,
) -> None:
    """於主鎖保護下安全移除跨行程租約檔：在 grace_timeout_sec 內嘗試取得 pin_path 獨占鎖等在途讀者排空後刪除 owner_path，若逾時則委派背景延遲比對刪除，並保證於 finally 執行 after_unlink 回呼與釋放 pin 鎖。"""
    safe_grace = clamp_wait_sec(grace_timeout_sec, min_sec=0.05, allow_inf=False, allow_none=False, label="grace_timeout_sec")
    pin_gate = FileLock(pin_path, allow_transitions=False)
    pin_acquired = False
    try:
        try:
            pin_acquired = pin_gate.acquire(shared=False, blocking=True, timeout_sec=safe_grace)
        except YscbError:
            pin_acquired = False
        if pin_acquired:
            silent_unlink(owner_path)
        else:
            snap_doc = read_json_dict(owner_path)
            if snap_doc is not None:
                _spawn_deferred_owner_unlink(owner_path, pin_path, snap_doc)
    finally:
        try:
            after_unlink()
        finally:
            if pin_acquired:
                pin_gate.release()


def try_acquire_contained_lock(
    root: HostPath,
    *parts: str,
    shared: bool = True,
    timeout_sec: Optional[float] = None,
    cancel_token: Optional[CancellationToken] = None,
) -> Optional[FileLock]:
    """接收基準目錄 HostPath root、相對路徑片段與取鎖參數，先解析無連結收納路徑再建立 FileLock 嘗試取鎖（timeout_sec=None 時採非阻塞模式），攔截路徑違規與取鎖錯誤；成功回傳已持鎖 FileLock，失敗確保釋放回傳 None。"""
    try:
        lock = FileLock(resolve_contained_subpath(root, *parts))
        acquired = (
            lock.acquire(shared=shared, blocking=False)
            if timeout_sec is None
            else lock.acquire(shared=shared, blocking=True, timeout_sec=timeout_sec, cancel_token=cancel_token)
        )
        return lock if acquired else None
    except (OSError, ValueError, TaskCancelledException, YscbError):
        return None
