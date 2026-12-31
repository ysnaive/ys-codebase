"""協作式取消、單調期限守衛、執行緒局部標準輸出攔截、原子日誌輪替與多語系查表門面。

職責邊界：
- 負責：匯聚 `cancel`、`streams`、`rotator` 與 `locale` 四個正交子模組之所有契約並維持 `core.foundation.observability` 匯入路徑相容。
- 不負責：階層式效能剖析與飛行日誌脫敏路由（歸屬 `profiler`）、子進程樹監管（歸屬 `proc.py`）。
"""

from core.foundation.observability.cancel import (
    MAX_TIMEOUT_MS,
    CancellationToken,
    DeadlineGuard,
    ProgressEvent,
    clamp_positive_sec,
    ms_to_safe_sec,
)
from core.foundation.observability.locale import (
    MAX_LOCALE_INTERPOLATION_DEPTH,
    LocaleCatalog,
)
from core.foundation.observability.rotator import (
    LogLevel,
    LogRecord,
    LogRotator,
    StructuredLogger,
    _is_symlink_path,
)
from core.foundation.observability.streams import (
    guard_standard_streams,
    tty_read_stdin_line,
    tty_read_stdin_secret,
    tty_write_stdout,
)
from core.foundation.primitives import (
    MAX_SAFE_WAIT_SEC,
    clamp_wait_sec,
    safe_real_to_float,
)

__all__ = (
    "MAX_LOCALE_INTERPOLATION_DEPTH",
    "MAX_SAFE_WAIT_SEC",
    "MAX_TIMEOUT_MS",
    "CancellationToken",
    "DeadlineGuard",
    "LocaleCatalog",
    "LogLevel",
    "LogRecord",
    "LogRotator",
    "ProgressEvent",
    "StructuredLogger",
    "_is_symlink_path",
    "clamp_positive_sec",
    "clamp_wait_sec",
    "guard_standard_streams",
    "ms_to_safe_sec",
    "safe_real_to_float",
    "tty_read_stdin_line",
    "tty_read_stdin_secret",
    "tty_write_stdout",
)
