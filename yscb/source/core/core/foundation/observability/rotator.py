"""結構化日誌載體、日誌協定與防符號連結逃逸之跨進程原子日誌輪替器。

職責邊界：
- 負責：`LogLevel`、`LogRecord`、`StructuredLogger`、`LogRotator` 及底層原子寫盤／跨進程輪替鎖原語。
- 不負責：取消權杖、標準輸出攔截、多語系查表與飛行日誌 3+1 路由。

並發與鎖順序不變量：
- `LogRotator` 採單向鎖序 `self._lock -> _advisory_log_lock`（Win32 `msvcrt.LK_NBLCK` / POSIX `fcntl.flock` 之 `<log>.rot.lock`）並以 `O_APPEND` 與 `.tmp -> os.replace` 重試完成原子輪替。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum
import errno
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
from types import MappingProxyType
from typing import Final, Iterator, Optional, Protocol, Sequence

from core.foundation.errors import ErrorCode, YscbError
from core.foundation.json_strict import (
    JsonObject,
    MutableJsonObject,
    clone_strict_json_object,
    strict_parse_json_object,
)
from core.foundation.primitives import (
    INT64_MAX,
    IS_WINDOWS,
    HostPath,
    is_allowed_posix_root_symlink,
    is_path_symlink_or_reparse,
    is_stat_symlink_or_reparse,
    require_pure_int,
    require_pure_str,
)

if IS_WINDOWS:
    import msvcrt
else:
    import fcntl

_ROT_TMP_INFIX: Final[str] = ".rot_tmp_"
_STALE_ROT_TMP_MAX_AGE_SEC: Final[float] = 60.0
_HEX12_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{12}$")
_WIN_FILE_RETRY_ATTEMPTS: Final[int] = 8
_WIN_FILE_RETRY_BASE_SEC: Final[float] = 0.005
_WIN_REPLACE_RETRY_ATTEMPTS: Final[int] = 5
_WIN_REPLACE_RETRY_BASE_SEC: Final[float] = 0.01
_WIN_LOCK_TIMEOUT_SEC: Final[float] = 10.0
_WIN_LOCK_POLL_SEC: Final[float] = 0.005


class LogLevel(Enum):
    """結構化日誌嚴重度等級列舉（`debug`、`info`、`warning`、`error`）。Post-init Invariants：成員值固定為小寫英文嚴重度字串。"""

    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class LogRecord:
    """不可變結構化日誌事件紀錄載體（含追蹤與常駐進程關聯欄位）。Post-init Invariants：字串欄位皆為合法 UTF-8 純 `str`、`pid` 為非負 int64 純 `int`，`fields` 為經深拷貝驗證後以 `MappingProxyType` 凍結之唯讀映射。"""

    ts_utc: str
    level: LogLevel
    logger_name: str
    message: str
    fields: JsonObject = field(default_factory=dict)
    trace_id: str = ""
    span_id: str = ""
    task_id: str = ""
    exec_mode: str = ""
    daemon_boot_id: str = ""
    pid: int = 0

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證時間戳、等級、紀錄器名、關聯字串與非負 `pid`，並以 `clone_strict_json_object` 深拷貝凍結 `fields`。回傳保證與拋錯條件：通過回傳 `None`；任一欄位型別或 JSON 結構非法時拋出 `ValueError`。"""
        require_pure_str(self.ts_utc, "LogRecord.ts_utc", non_empty=True)
        if not isinstance(self.level, LogLevel):
            raise ValueError(f"LogRecord.level must be LogLevel, got {self.level!r}")
        require_pure_str(self.logger_name, "LogRecord.logger_name", non_empty=True)
        require_pure_str(self.message, "LogRecord.message")
        cloned_fields = clone_strict_json_object(self.fields, label="LogRecord.fields")
        object.__setattr__(self, "fields", MappingProxyType(cloned_fields))
        require_pure_str(self.trace_id, "LogRecord.trace_id")
        require_pure_str(self.span_id, "LogRecord.span_id")
        require_pure_str(self.task_id, "LogRecord.task_id")
        require_pure_str(self.exec_mode, "LogRecord.exec_mode")
        require_pure_str(self.daemon_boot_id, "LogRecord.daemon_boot_id")
        require_pure_int(self.pid, "LogRecord.pid", min_val=0, max_val=INT64_MAX)


def _write_all_fd(fd: int, payload: bytes) -> None:
    """輸入前提：`fd` 為已開啟可寫檔案描述符，`payload` 為待寫入 `bytes`。核心轉換與 I/O：以 `memoryview` 迴圈呼叫 `os.write` 直至全部位元組寫畢，防範短寫（Short Write）截斷日誌行。回傳保證與拋錯條件：全部寫完回傳 `None`；回傳 `<= 0` 或寫入失敗時拋出 `OSError`。"""
    view = memoryview(payload)
    written = 0
    total = len(view)
    while written < total:
        n_bytes = os.write(fd, view[written:])
        if n_bytes <= 0:
            raise OSError("Short or zero write on log file descriptor.")
        written += n_bytes


def _ensure_log_parent_dir(parent_dir: Path, *, create_missing: bool) -> None:
    """輸入前提：`parent_dir` 為目標父目錄 `Path`，`create_missing` 控制是否以 `0o700` 建立缺失目錄。核心轉換與 I/O：檢查現存祖先目錄皆非符號連結（豁免合法 POSIX 根別名），再按需建立缺失目錄。回傳保證與拋錯條件：通過回傳 `None`；偵測到符號連結或非目錄節點時拋出 `YscbError(ErrorCode.ACCESS_DENIED, ...)`。"""
    chain = (*reversed(parent_dir.parents[:-1]), parent_dir) if parent_dir.parents else ()
    parent_exists = bool(chain)
    for anc in chain:
        try:
            a_st = os.lstat(anc)
        except FileNotFoundError:
            parent_exists = False
            break
        if is_stat_symlink_or_reparse(a_st):
            if is_allowed_posix_root_symlink(anc):
                continue
            raise YscbError(ErrorCode.ACCESS_DENIED, f"LogRotator refuses symlinked ancestor directory: {anc}")
        if not stat.S_ISDIR(a_st.st_mode):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"LogRotator ancestor is not a directory: {anc}")
    if create_missing and not parent_exists:
        os.makedirs(parent_dir, mode=0o700, exist_ok=True)


def _verify_log_target(target: Path, *, verify_parent: bool = True) -> Optional[os.stat_result]:
    """輸入前提：`target` 為目標檔案 `Path`，`verify_parent` 控制是否檢核現存祖先目錄。核心轉換與 I/O：確認目標若存在則非符號連結且為常規檔案（`S_ISREG`）。回傳保證與拋錯條件：檔案不存在回傳 `None`，存在且安全回傳 `stat_result`；若為連結或非一般檔案則拋出 `YscbError(ErrorCode.ACCESS_DENIED, ...)`。"""
    if verify_parent:
        _ensure_log_parent_dir(target.parent, create_missing=False)
    try:
        st = os.lstat(target)
    except FileNotFoundError:
        return None
    if is_stat_symlink_or_reparse(st) or not stat.S_ISREG(st.st_mode):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"LogRotator refuses symlink or non-regular file: {target}")
    return st


def _open_read_bytes_retry(target: Path) -> Optional[bytes]:
    """讀取目標檔案位元組；Windows 並發輪替遇短暫 PermissionError 時有限退避重試，缺失回傳 None。"""
    max_attempts = _WIN_FILE_RETRY_ATTEMPTS if IS_WINDOWS else 1
    for attempt in range(max_attempts):
        try:
            with open(target, "rb") as fh:
                return fh.read()
        except FileNotFoundError:
            return None
        except PermissionError:
            if not IS_WINDOWS or attempt + 1 >= max_attempts:
                raise
            time.sleep(_WIN_FILE_RETRY_BASE_SEC * (attempt + 1))
    return None


def _read_lf_lines_strict(target: Path, *, verify_parent: bool = True) -> list[str]:
    """輸入前提：`target` 為待讀日誌檔 `Path`，`verify_parent` 控制是否檢查祖先鏈。核心轉換與 I/O：驗證常規檔案後讀取全檔，以 UTF-8 `replace` 解碼、切分換行並剝除行尾 `\\r` 與最末空元素。回傳保證與拋錯條件：回傳不含換行符之 `list[str]`（檔案不存在回傳 `[]`）；遇符號連結拋出 `YscbError(ErrorCode.ACCESS_DENIED, ...)`。"""
    if _verify_log_target(target, verify_parent=verify_parent) is None:
        return []
    raw_bytes = _open_read_bytes_retry(target)
    if not raw_bytes:
        return []
    raw_text = raw_bytes.decode("utf-8", errors="replace")
    parts = raw_text.split("\n")
    if parts and parts[-1] == "":
        parts.pop()
    return [ln[:-1] if ln.endswith("\r") else ln for ln in parts]


def _replace_with_retry(src_path: Path, dst_path: Path) -> None:
    """輸入前提：`src_path` 為已寫妥暫存檔或來源檔，`dst_path` 為目標路徑。核心轉換與 I/O：確認目標非連結後執行原子 `os.replace`，針對 Windows 短暫句柄共享衝突（`PermissionError`）執行有限次線性退避重試。回傳保證與拋錯條件：替換成功回傳 `None`；重試耗盡仍失敗時拋出最後一次 `PermissionError`。"""
    _verify_log_target(dst_path, verify_parent=False)
    last_exc: Optional[OSError] = None
    for attempt in range(_WIN_REPLACE_RETRY_ATTEMPTS):
        try:
            os.replace(str(src_path), str(dst_path))
            return
        except PermissionError as exc:
            last_exc = exc
            if attempt + 1 < _WIN_REPLACE_RETRY_ATTEMPTS:
                time.sleep(_WIN_REPLACE_RETRY_BASE_SEC * (attempt + 1))
    if last_exc is not None:
        raise last_exc


def _atomic_rewrite_lines(target_path: Path, lines: Sequence[str], *, seq_num: int) -> None:
    """輸入前提：`target_path` 為目標日誌檔，`lines` 為待寫入行序列，`seq_num` 為輪替序號。核心轉換與 I/O：於同目錄以 `O_CREAT | O_EXCL` 建立私密暫存檔，寫入完整內容並 `os.fsync` 刷盤後透過 `_replace_with_retry` 原子覆寫目標，且於 `finally` 清理殘留暫存檔。回傳保證與拋錯條件：回傳 `None`；路徑違規或 I/O 失敗拋出 `YscbError` 或 `OSError`。"""
    parent_dir = target_path.parent
    _ensure_log_parent_dir(parent_dir, create_missing=True)
    _verify_log_target(target_path, verify_parent=False)
    rand_hex = os.urandom(6).hex()
    tmp_name = f".{target_path.name}{_ROT_TMP_INFIX}{os.getpid()}_{seq_num}_{rand_hex}"
    tmp_path = parent_dir / tmp_name
    encoded = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
    tmp_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | (os.O_BINARY if IS_WINDOWS else 0)
    fd = os.open(str(tmp_path), tmp_flags, 0o600)
    try:
        os.set_inheritable(fd, False)
        _write_all_fd(fd, encoded)
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        _replace_with_retry(tmp_path, target_path)
    finally:
        if os.path.lexists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _cleanup_stale_rotation_temps(log_file: Path) -> None:
    """輸入前提：`log_file` 為日誌主檔 `Path`。核心轉換與 I/O：掃描同目錄下匹配 `.rot_tmp_` 前綴之孤兒暫存檔，略過當前 PID 擁有或修改時間未滿 60 秒之活躍暫存檔並靜默刪除陳舊殘檔。回傳保證與拋錯條件：回傳 `None`，任何權限或 I/O 異常均靜默忽略。"""
    parent_dir = log_file.parent
    try:
        _ensure_log_parent_dir(parent_dir, create_missing=False)
    except (YscbError, OSError):
        return
    if not parent_dir.is_dir() or parent_dir.is_symlink():
        return
    prefix = f".{log_file.name}{_ROT_TMP_INFIX}"
    cur_pid = os.getpid()
    now_sec = time.time()
    try:
        with os.scandir(parent_dir) as it:
            for entry in it:
                if not entry.name.startswith(prefix) or entry.is_symlink():
                    continue
                tail = entry.name[len(prefix) :]
                parts = tail.split("_")
                if (
                    len(parts) == 3
                    and parts[0].isdigit()
                    and parts[1].isdigit()
                    and _HEX12_RE.fullmatch(parts[2]) is not None
                ):
                    if int(parts[0]) == cur_pid:
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                        if (now_sec - st.st_mtime) < _STALE_ROT_TMP_MAX_AGE_SEC:
                            continue
                    except OSError:
                        continue
                try:
                    os.unlink(entry.path)
                except OSError:
                    pass
    except OSError:
        pass


def _file_needs_newline_repair(log_file: Path, *, verify_parent: bool = True) -> tuple[int, bool]:
    """輸入前提：`log_file` 為日誌主檔 `Path`，`verify_parent` 控制是否檢查祖先鏈。核心轉換與 I/O：驗證常規檔案後定位末尾，檢查非空檔案最後一個位元組是否缺失 `\\n`（前次進程崩潰半寫入殘行）。回傳保證與拋錯條件：回傳 `(file_size_bytes, needs_leading_lf)` 二元組；檔案不存在或並發截斷回傳 `(0, False)`。"""
    if _verify_log_target(log_file, verify_parent=verify_parent) is None:
        return (0, False)
    max_attempts = _WIN_FILE_RETRY_ATTEMPTS if IS_WINDOWS else 1
    for attempt in range(max_attempts):
        try:
            with open(log_file, "rb") as fh:
                end_pos = fh.seek(0, os.SEEK_END)
                if end_pos <= 0:
                    return (0, False)
                fh.seek(end_pos - 1, os.SEEK_SET)
                tail_byte = fh.read(1)
                if not tail_byte:
                    return (0, False)
                return (end_pos, tail_byte != b"\n")
        except FileNotFoundError:
            return (0, False)
        except PermissionError:
            if not IS_WINDOWS or attempt + 1 >= max_attempts:
                raise
            time.sleep(_WIN_FILE_RETRY_BASE_SEC * (attempt + 1))
    return (0, False)


@contextmanager
def _advisory_log_lock(target: Path) -> Iterator[None]:
    """純標準庫跨進程輪替互斥鎖（Win32 msvcrt.LK_NBLCK / POSIX fcntl.flock），無 ctypes 依賴。"""
    lock_path = target.parent / f"{target.name}.rot.lock"
    if is_path_symlink_or_reparse(lock_path):
        raise YscbError(ErrorCode.ACCESS_DENIED, f"LogRotator refuses symlinked lock file: {lock_path}")
    flags = os.O_CREAT | os.O_RDWR | (os.O_BINARY if IS_WINDOWS else 0)
    fd = os.open(str(lock_path), flags, 0o600)
    locked = False
    try:
        os.set_inheritable(fd, False)
        if IS_WINDOWS:
            deadline = time.monotonic() + _WIN_LOCK_TIMEOUT_SEC
            while True:
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) or time.monotonic() >= deadline:
                        raise
                    time.sleep(_WIN_LOCK_POLL_SEC)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX)
            locked = True
        yield
    finally:
        if locked:
            try:
                if IS_WINDOWS:
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def _open_append_fd_retry(target: Path, flags: int) -> int:
    """以追加模式開啟日誌檔 fd；Windows 並發輪替遇短暫 PermissionError 時有限退避重試。"""
    max_attempts = _WIN_FILE_RETRY_ATTEMPTS if IS_WINDOWS else 1
    for attempt in range(max_attempts):
        try:
            return os.open(str(target), flags, 0o600)
        except PermissionError:
            if not IS_WINDOWS or attempt + 1 >= max_attempts:
                raise
            time.sleep(_WIN_FILE_RETRY_BASE_SEC * (attempt + 1))
    return os.open(str(target), flags, 0o600)


class LogRotator:
    """純標準庫滾動日誌記錄器，支援位元組與行數雙重上限輪替、崩潰殘行換行修復與不可繼承檔案描述符。Post-init Invariants：寫入／輪替採單向鎖序 `self._lock` (`RLock`) -> `_advisory_log_lock`（Win32 `msvcrt.LK_NBLCK` / POSIX `fcntl.flock`），以 `O_APPEND` 追加與 `.tmp -> os.replace` 重試完成原子輪替；呼叫 `close()` 後拒絕一切後續寫入。"""

    def __init__(
        self,
        log_path: HostPath,
        *,
        max_bytes: int = 524288,
        max_lines: Optional[int] = None,
        keep_lines: Optional[int] = None,
        max_history_files: int = 5,
    ) -> None:
        """輸入前提：`log_path` 必須為 `HostPath`，`max_bytes >= 1`，選填之 `keep_lines <= max_lines`，`0 <= max_history_files <= 1000`。核心轉換與 I/O：校驗所有組態參數、初始化鎖與狀態，並順帶執行一次 `_cleanup_stale_rotation_temps` 清理同目錄陳舊暫存檔。回傳保證與拋錯條件：回傳 `None`；參數型別或範圍非法時拋出 `ValueError`。"""
        if not isinstance(log_path, HostPath):
            raise ValueError(f"LogRotator.log_path must be HostPath, got {log_path!r}")
        require_pure_int(max_bytes, "LogRotator.max_bytes", min_val=1, max_val=INT64_MAX)
        if max_lines is not None:
            require_pure_int(max_lines, "LogRotator.max_lines", min_val=1, max_val=INT64_MAX)
        if keep_lines is not None:
            require_pure_int(keep_lines, "LogRotator.keep_lines", min_val=1, max_val=INT64_MAX)
            if max_lines is not None and keep_lines > max_lines:
                raise ValueError(f"LogRotator.keep_lines ({keep_lines}) cannot exceed max_lines ({max_lines}).")
        require_pure_int(max_history_files, "LogRotator.max_history_files", min_val=0, max_val=1000)
        self._log_path = log_path
        self._max_bytes = max_bytes
        self._max_lines = max_lines
        self._keep_lines = keep_lines
        self._max_history_files = max_history_files
        self._lock = threading.RLock()
        self._rot_seq = 0
        self._closed = False
        _cleanup_stale_rotation_temps(self._log_path.path)

    def _history_path(self, index: int) -> Path:
        """輸入前提：`index` 為正整數歷史檔編號。核心轉換：組裝同目錄下之 `<name>.<index>` 歷史輪替檔 `Path`。回傳保證與拋錯條件：回傳 `Path`，不拋出例外。"""
        base = self._log_path.path
        return base.parent / f"{base.name}.{index}"

    def _rotate_history_files_locked(self) -> None:
        """輸入前提：呼叫端已持有 `self._lock` 與 `_advisory_log_lock` 且已完成父目錄驗證。核心轉換與 I/O：刪除編號超出 `_max_history_files` 之舊檔；若不保留歷史檔則原子清空主檔，否則由高至低依序將 `.{i}` 推移為 `.{i+1}` 並將主檔移為 `.1`（短暫 `PermissionError` 或 `FileNotFoundError` 時優雅略過）。回傳保證與拋錯條件：回傳 `None`；遇非法連結拋出 `YscbError`。"""
        base = self._log_path.path
        if _verify_log_target(base, verify_parent=False) is None:
            return
        parent_dir = base.parent
        hist_prefix = f"{base.name}."
        try:
            with os.scandir(parent_dir) as it:
                for entry in it:
                    if entry.name.startswith(hist_prefix):
                        suffix = entry.name[len(hist_prefix) :]
                        if suffix.isdigit() and int(suffix) >= self._max_history_files:
                            try:
                                os.unlink(entry.path)
                            except OSError:
                                pass
        except OSError:
            pass
        if self._max_history_files <= 0:
            self._rot_seq += 1
            try:
                _atomic_rewrite_lines(base, (), seq_num=self._rot_seq)
            except PermissionError:
                pass
            return
        for idx in range(self._max_history_files - 1, 0, -1):
            src_h = self._history_path(idx)
            if _verify_log_target(src_h, verify_parent=False) is not None:
                try:
                    _replace_with_retry(src_h, self._history_path(idx + 1))
                except (FileNotFoundError, PermissionError):
                    continue
        try:
            _replace_with_retry(base, self._history_path(1))
        except (FileNotFoundError, PermissionError):
            pass

    def _compact_tail_lines_locked(self, target_keep: int, *, jsonl_mode: bool) -> None:
        """輸入前提：呼叫端已持有 `self._lock` 且已驗證父目錄，`target_keep` 為目標保留行數，`jsonl_mode` 指定是否過濾損毀 JSON 行。核心轉換與 I/O：讀取現有行（JSONL 模式自動剔除無法通過 `strict_parse_json_object` 之殘行），截取末尾 `target_keep` 行並按 `_max_bytes` 進一步裁剪（保底至少 1 行）後原子重寫主檔。回傳保證與拋錯條件：回傳 `None`。"""
        raw_lines = _read_lf_lines_strict(self._log_path.path, verify_parent=False)
        if jsonl_mode:
            valid_lines: list[str] = []
            for ln in raw_lines:
                if not ln.strip(" \t\r"):
                    continue
                try:
                    strict_parse_json_object(ln)
                    valid_lines.append(ln)
                except ValueError:
                    continue
            kept = list(valid_lines[-target_keep:])
        else:
            kept = list(raw_lines[-target_keep:])

        if len(kept) > 1:
            line_sizes = [len(ln.encode("utf-8")) + 1 for ln in kept]
            total_bytes = sum(line_sizes)
            drop_idx = 0
            while (len(kept) - drop_idx) > 1 and total_bytes > self._max_bytes:
                total_bytes -= line_sizes[drop_idx]
                drop_idx += 1
            if drop_idx > 0:
                kept = kept[drop_idx:]

        if len(kept) == 1 and len(raw_lines) == 1 and kept[0] == raw_lines[0]:
            return

        self._rot_seq += 1
        _atomic_rewrite_lines(self._log_path.path, kept, seq_num=self._rot_seq)

    def _append_internal(self, clean_line: str, *, jsonl_mode: bool) -> None:
        """輸入前提：`clean_line` 為不含內嵌換行符之單行純 `str`，`jsonl_mode` 標示格式模式。核心轉換、鎖與 I/O：依單向鎖序取得進程內 `self._lock` 與跨進程 `_advisory_log_lock`，確保父目錄非符號連結、按位元組／行數上限觸發歷史輪替或事後就地尾端壓縮，並於已開啟 `fd` 上確認末位元組後以 `O_APPEND` 不可繼承 fd 寫入完整行。回傳保證與拋錯條件：回傳 `None`；已關閉時拋出 `YscbError(ErrorCode.TEARDOWN_ERROR, ...)`，路徑違規拋出 `ACCESS_DENIED`。"""
        encoded_line = f"{clean_line}\n".encode("utf-8")
        with self._lock:
            if self._closed:
                raise YscbError(ErrorCode.TEARDOWN_ERROR, "LogRotator is already closed.")
            target = self._log_path.path
            _ensure_log_parent_dir(target.parent, create_missing=True)
            with _advisory_log_lock(target):
                in_place_keep: Optional[int] = self._keep_lines
                if in_place_keep is None and self._max_lines is not None and self._max_history_files == 0:
                    in_place_keep = self._max_lines

                target_st = _verify_log_target(target, verify_parent=False)
                if in_place_keep is None and target_st is not None and target_st.st_size > 0:
                    cur_size = target_st.st_size
                    line_len = len(encoded_line)
                    if (cur_size + line_len) > self._max_bytes:
                        exceeds_bytes = True
                    elif (cur_size + 1 + line_len) > self._max_bytes:
                        _, needs_nl = _file_needs_newline_repair(target, verify_parent=False)
                        exceeds_bytes = needs_nl
                    else:
                        exceeds_bytes = False
                    exceeds_lines = (
                        self._max_lines is not None
                        and len(_read_lf_lines_strict(target, verify_parent=False)) >= self._max_lines
                    )
                    if exceeds_bytes or exceeds_lines:
                        self._rotate_history_files_locked()
                        _verify_log_target(target, verify_parent=False)

                append_flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | (os.O_BINARY if IS_WINDOWS else 0)
                fd = _open_append_fd_retry(target, append_flags)
                try:
                    os.set_inheritable(fd, False)
                    fd_size = os.lseek(fd, 0, os.SEEK_END)
                    fd_needs_nl = False
                    if fd_size > 0:
                        os.lseek(fd, fd_size - 1, os.SEEK_SET)
                        last_b = os.read(fd, 1)
                        fd_needs_nl = bool(last_b) and last_b != b"\n"
                    write_bytes = (b"\n" + encoded_line) if fd_needs_nl else encoded_line
                    _write_all_fd(fd, write_bytes)
                    new_size = os.lseek(fd, 0, os.SEEK_END) if in_place_keep is not None else 0
                finally:
                    os.close(fd)

                if in_place_keep is not None:
                    need_compact = new_size > self._max_bytes
                    if not need_compact and self._max_lines is not None:
                        need_compact = len(_read_lf_lines_strict(target, verify_parent=False)) > self._max_lines
                    if need_compact:
                        self._compact_tail_lines_locked(in_place_keep, jsonl_mode=jsonl_mode)

    def append_line(self, line: str) -> None:
        """輸入前提：`line` 為單行純 `str`（允許尾隨單一 `\\r\\n` 或 `\\n`，但嚴禁字串中間內嵌 `\\r` 或 `\\n` 防日誌偽造注入）。核心轉換：剝除單一尾隨換行並驗證無內嵌換行後委派 `_append_internal`。回傳保證與拋錯條件：回傳 `None`；非純 `str` 或含內嵌換行時拋出 `ValueError`。"""
        require_pure_str(line, "LogRotator.append_line line")
        stripped = line[:-1] if line.endswith("\n") else line
        if stripped.endswith("\r"):
            stripped = stripped[:-1]
        if "\n" in stripped or "\r" in stripped:
            raise ValueError("LogRotator.append_line forbids embedded CR/LF newline characters.")
        self._append_internal(stripped, jsonl_mode=False)

    def append_jsonl(self, payload: JsonObject) -> None:
        """輸入前提：`payload` 為符合嚴格 JSON 物件契約之 `Mapping`。核心轉換：經 `clone_strict_json_object` 驗證後序列化為單行緊湊 JSON（`allow_nan=False`）並委派 `_append_internal(..., jsonl_mode=True)`。回傳保證與拋錯條件：回傳 `None`；`payload` 違反嚴格 JSON 規範時拋出 `ValueError`。"""
        validated = clone_strict_json_object(payload, label="LogRotator.append_jsonl payload")
        serialized = json.dumps(validated, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        self._append_internal(serialized, jsonl_mode=True)

    def _collect_chronological_lines_locked(self) -> list[str]:
        """輸入前提：呼叫端已持有進程內 `self._lock`。核心轉換與 I/O：按時間由舊至新依序合併歷史檔 `.N`..`.1` 與當前主檔之所有行。回傳保證與拋錯條件：回傳按時間正序排列之 `list[str]`。"""
        if self._keep_lines is None and self._max_history_files > 0:
            merged: list[str] = []
            for idx in range(self._max_history_files, 0, -1):
                hist_p = self._history_path(idx)
                merged.extend(_read_lf_lines_strict(hist_p))
            merged.extend(_read_lf_lines_strict(self._log_path.path))
            return merged
        return _read_lf_lines_strict(self._log_path.path)

    def read_tail_lines(self, limit: int = 100) -> tuple[str, ...]:
        """輸入前提：`limit` 為非負 int64 純 `int`（預設 `100`）。核心轉換：於鎖保護下合併讀取歷史與主檔行並截取最後 `limit` 筆。回傳保證與拋錯條件：回傳不可變 `tuple[str, ...]`；`limit` 非法時拋出 `ValueError`。"""
        require_pure_int(limit, "LogRotator.read_tail_lines limit", min_val=0, max_val=INT64_MAX)
        if limit == 0:
            return ()
        with self._lock:
            all_lines = self._collect_chronological_lines_locked()
            return tuple(all_lines[-limit:])

    def read_jsonl(self, *, limit: Optional[int] = None) -> tuple[MutableJsonObject, ...]:
        """輸入前提：`limit` 為 `None`（讀取全部）或非負 int64 純 `int`。核心轉換：讀取時間序原始行後以 `strict_parse_json_object` 逐行解析（自動跳過空白行與損毀殘行；指定 `limit` 時由尾端反向掃描湊滿即停以省開銷），再還原時間正序。回傳保證與拋錯條件：回傳 `tuple[MutableJsonObject, ...]`；`limit` 非法拋出 `ValueError`。"""
        if limit is not None:
            require_pure_int(limit, "LogRotator.read_jsonl limit", min_val=0, max_val=INT64_MAX)
            if limit == 0:
                return ()
        with self._lock:
            raw_lines = self._collect_chronological_lines_locked()
        if limit is not None:
            collected_rev: list[MutableJsonObject] = []
            for ln in reversed(raw_lines):
                if not ln.strip(" \t\r"):
                    continue
                try:
                    collected_rev.append(strict_parse_json_object(ln))
                except ValueError:
                    continue
                if len(collected_rev) >= limit:
                    break
            collected_rev.reverse()
            return tuple(collected_rev)
        parsed_all: list[MutableJsonObject] = []
        for ln in raw_lines:
            if not ln.strip(" \t\r"):
                continue
            try:
                parsed_all.append(strict_parse_json_object(ln))
            except ValueError:
                continue
        return tuple(parsed_all)

    def close(self) -> None:
        """輸入前提：無參數，支援重複呼叫（冪等）。核心轉換：於 `self._lock` 下將 `self._closed` 設為 `True`，阻擋後續追加寫入。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        with self._lock:
            self._closed = True


class StructuredLogger(Protocol):
    """由執行環境顯式注入予 `TaskContext` 與 `ModuleEnv` 之結構化日誌記錄器 `Protocol` 協定。Post-init Invariants：取代全域單例 logger，確保日誌自動攜帶所屬任務與模組上下文。"""

    def log(self, level: LogLevel, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """輸入前提：`level` 為 `LogLevel`，`message` 為純 `str`，`fields` 為選填 `JsonObject`。核心轉換：協定方法宣告，依指定等級記錄結構化事件。回傳保證與拋錯條件：回傳 `None`。"""
        ...

    def debug(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """輸入前提：`message` 為純 `str`，`fields` 為選填 `JsonObject`。核心轉換：協定方法宣告，記錄 `LogLevel.DEBUG` 等級日誌。回傳保證與拋錯條件：回傳 `None`。"""
        ...

    def info(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """輸入前提：`message` 為純 `str`，`fields` 為選填 `JsonObject`。核心轉換：協定方法宣告，記錄 `LogLevel.INFO` 等級日誌。回傳保證與拋錯條件：回傳 `None`。"""
        ...

    def warning(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """輸入前提：`message` 為純 `str`，`fields` 為選填 `JsonObject`。核心轉換：協定方法宣告，記錄 `LogLevel.WARNING` 等級日誌。回傳保證與拋錯條件：回傳 `None`。"""
        ...

    def error(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """輸入前提：`message` 為純 `str`，`fields` 為選填 `JsonObject`。核心轉換：協定方法宣告，記錄 `LogLevel.ERROR` 等級日誌。回傳保證與拋錯條件：回傳 `None`。"""
        ...
