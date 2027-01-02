"""階層式效能剖析、常駐記憶體探測、機密脫敏與 3 軌 JSONL 飛行日誌路由門面。

職責邊界：
- 負責：匯聚 `rss`、`redaction`、`session` 與 `flight_log` 四個正交子模組並維持 `core.foundation.profiler` 匯入路徑相容。
- 不負責：底層單檔滾動輪替實作（委派 `observability.LogRotator`）、通用模型編解碼（歸屬 `codec.py`）。
"""

from core.foundation.profiler.flight_log import (
    DaemonLogRecord,
    DailyEventRecord,
    ExecutionTraceRecord,
    FlightLogConfig,
    FlightLogRouter,
    ProfilerRingBuffer,
)
from core.foundation.profiler.redaction import (
    DEFAULT_CONDITIONAL_VALUE_REDACTION_RULES,
    CliRedactionFlagSpec,
    ConditionalValueRedactionRule,
    is_sensitive_key,
    redact_cli_args,
    redact_sensitive_value,
)
from core.foundation.profiler.rss import read_process_rss_kb
from core.foundation.profiler.session import (
    MemoryTrackingGuard,
    NullProfiler,
    Profiler,
    ProfilerNodeSnapshot,
    ProfilerSession,
    decode_profiler_snapshot,
    render_profiler_tree,
)

__all__ = (
    "DEFAULT_CONDITIONAL_VALUE_REDACTION_RULES",
    "CliRedactionFlagSpec",
    "ConditionalValueRedactionRule",
    "DaemonLogRecord",
    "DailyEventRecord",
    "ExecutionTraceRecord",
    "FlightLogConfig",
    "FlightLogRouter",
    "MemoryTrackingGuard",
    "NullProfiler",
    "Profiler",
    "ProfilerNodeSnapshot",
    "ProfilerRingBuffer",
    "ProfilerSession",
    "decode_profiler_snapshot",
    "is_sensitive_key",
    "read_process_rss_kb",
    "redact_cli_args",
    "redact_sensitive_value",
    "render_profiler_tree",
)
