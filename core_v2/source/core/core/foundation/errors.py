"""全內核統一結構化錯誤碼列舉、UTF-8 孤立代理字元消毒、不可變診斷負載值物件與標準例外階層。

職責邊界：
- 負責：定義跨執行期、RPC 傳輸、安全沙盒、儲存、封裝與生命週期之正規 `ErrorCode` 列舉；提供容錯例外摘要與孤立 UTF-16 Surrogate 轉義工具（`sanitize_utf8_text`、`safe_exception_summary`）；提供可跨進程序列化之 `ErrorDetail` 及對應例外階層（`YscbError`、`EventCycleError`、`CallCycleError`、`TaskCancelledException`）。
- 不負責：不包含業務重試策略、終端機語系翻譯渲染或飛行日誌落盤路由。

信任等級：
- 邊界消毒入口：`sanitize_utf8_text`、`safe_exception_summary` 與 `ErrorDetail.__post_init__` 承接可能夾帶 POSIX `os.fsdecode` 非法位元組或損毀 `__str__` 實作之外部例外與訊息，保證轉換後 100% 可安全編碼為嚴格 UTF-8 JSON。
- 內部受信任區：建構完成後之 `ErrorDetail` 實例保證欄位不可變且字串皆為合法 UTF-8。

並發與跨平台不變量：
- 零模組層級可變全域狀態，`FATAL_TURN_ERROR_CODES` 為不可變 `frozenset`，所有類別與純函式皆可跨執行緒無鎖安全呼叫。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Final, NoReturn, Optional


# 跨子系統正規錯誤碼列舉與 UTF-8 診斷字串消毒原語
class ErrorCode(Enum):
    """全內核跨功能域共用之正規化機器可讀錯誤碼列舉。Post-init Invariants：所有成員值皆為唯一小寫蛇形 ASCII 字串，可直接作為跨進程 RPC 與飛行日誌錯誤分類鍵。"""

    TASK_NOT_FOUND = "task_not_found"
    EXPOSURE_DENIED = "exposure_denied"
    SECURITY_GATED = "security_gated"
    TTY_REQUIRED = "tty_required"
    COLD_DISPATCH_FORBIDDEN = "cold_dispatch_forbidden"
    DAEMON_UNAVAILABLE = "daemon_unavailable"
    HOT_MUTATION_FORBIDDEN = "hot_mutation_forbidden"
    CALL_CYCLE_DETECTED = "call_cycle_detected"
    EVENT_CYCLE_DETECTED = "event_cycle_detected"
    ILLEGAL_LOCK_REENTRANCY = "illegal_lock_reentrancy"
    TASK_CANCELLED = "task_cancelled"
    TASK_PREEMPTED = "task_preempted"
    TASK_TIMEOUT = "task_timeout"
    TRANSPORT_LOST = "transport_lost"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    CODEC_VALIDATION_FAILED = "codec_validation_failed"
    WORKER_CRASHED = "worker_crashed"
    MODULE_DEGRADED = "module_degraded"
    TEARDOWN_ERROR = "teardown_error"
    BUSINESS_FAILURE = "business_failure"
    URI_UNDEFINED = "uri_undefined"
    URI_CYCLE = "uri_cycle"
    ACCESS_DENIED = "access_denied"
    READONLY_VIOLATION = "readonly_violation"
    SPACE_CYCLE = "space_cycle"
    SPACE_NOT_FOUND = "space_not_found"
    STORAGE_CORRUPT = "storage_corrupt"
    SCHEMA_MIGRATION_ERROR = "schema_migration_error"
    CONFIG_INVALID = "config_invalid"
    CONTRIBUTES_INVALID = "contributes_invalid"
    DEPENDENCY_CONFLICT = "dependency_conflict"
    PACKAGE_INTEGRITY_ERROR = "package_integrity_error"
    ENV_BUILD_FAILED = "env_build_failed"


def sanitize_utf8_text(text: str) -> str:
    """輸入前提：`text` 必須為精確 `str`（拒絕 `str` 子類別與非字串）。核心轉換／檢查：嘗試以嚴格 UTF-8 編碼；若含孤立 UTF-16 Surrogate 字元（如 `os.fsdecode` 產物），則以 `backslashreplace` 轉義為合法 ASCII 序列。回傳保證與拋錯條件：回傳 100% 合法 UTF-8 純 `str`；非精確 `str` 時拋出 `ValueError`。"""
    if type(text) is not str:
        raise ValueError(f"Expected plain str text, got {text!r}")
    try:
        text.encode("utf-8")
        return text
    except UnicodeEncodeError:
        return text.encode("utf-8", errors="backslashreplace").decode("utf-8")


def safe_exception_summary(exc: BaseException) -> str:
    """輸入前提：`exc` 為任意 `BaseException` 實例。核心轉換／檢查：擷取例外類別名並呼叫 `str(exc)` 經 `sanitize_utf8_text` 消毒；即使自訂例外之 `__str__` 本身拋出任何 `BaseException` 亦安全攔截降級。回傳保證與拋錯條件：永不拋出例外，保證回傳合法 UTF-8 之 `'TypeName: detail'` 或 `'TypeName'` 摘要字串。"""
    cls_name = type(exc).__name__
    try:
        detail = sanitize_utf8_text(str(exc))
    except BaseException:
        return f"{cls_name}: <unprintable exception>"
    return f"{cls_name}: {detail}" if detail else cls_name


# 可序列化結構化錯誤載體與 YscbError 標準例外階層
@dataclass(frozen=True, slots=True)
class ErrorDetail:
    """可跨進程傳輸與落盤之不可變結構化錯誤診斷載體（`@dataclass(frozen=True, slots=True)`）。Post-init Invariants：`code` 必為 `ErrorCode` 成員，`message` 及非空之 `remediation`、`source_task` 均已完成 `sanitize_utf8_text` 嚴格 UTF-8 消毒。"""

    code: ErrorCode
    message: str
    remediation: Optional[str] = None
    source_task: Optional[str] = None

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證 `self.code` 為 `ErrorCode`，並對 `message`、`remediation`、`source_task` 執行 `sanitize_utf8_text` 消毒寫回。回傳保證與拋錯條件：成功回傳 `None`；`code` 型別錯誤或欄位非精確 `str` 時拋出 `ValueError`。"""
        if not isinstance(self.code, ErrorCode):
            raise ValueError(f"ErrorDetail.code must be ErrorCode, got {self.code!r}")
        object.__setattr__(self, "message", sanitize_utf8_text(self.message))
        if self.remediation is not None:
            object.__setattr__(self, "remediation", sanitize_utf8_text(self.remediation))
        if self.source_task is not None:
            object.__setattr__(self, "source_task", sanitize_utf8_text(self.source_task))

    def with_fallback_task(self, task_id: str) -> ErrorDetail:
        """輸入前提：`task_id` 為純 `str` 任務識別字串。核心轉換：若當前 `self.source_task` 已設定則直接回傳 `self`；否則回傳補上 `source_task=task_id` 之新 `ErrorDetail` 實例。回傳保證與拋錯條件：回傳不可變 `ErrorDetail`；當未設定且 `task_id` 非精確 `str` 時拋出 `ValueError`。"""
        if self.source_task is not None:
            return self
        return ErrorDetail(
            code=self.code,
            message=self.message,
            remediation=self.remediation,
            source_task=task_id,
        )

    def raise_as_exception(self) -> NoReturn:
        """輸入前提：`self` 為合法 `ErrorDetail` 實例。核心轉換：依 `self.code` 精確還原對應之特定子類別（`EventCycleError`、`CallCycleError`、`TaskCancelledException`）或基底 `YscbError` 並立即拋出。回傳保證與拋錯條件：型別為 `NoReturn`，必定拋出攜帶等效診斷資訊之 `YscbError`（或其子類別）。"""
        if self.code == ErrorCode.EVENT_CYCLE_DETECTED:
            raise EventCycleError(self.message, remediation=self.remediation, source_task=self.source_task)
        if self.code == ErrorCode.CALL_CYCLE_DETECTED:
            raise CallCycleError(self.message, remediation=self.remediation, source_task=self.source_task)
        if self.code in (ErrorCode.TASK_CANCELLED, ErrorCode.TASK_PREEMPTED):
            raise TaskCancelledException(
                self.message,
                preempted=(self.code == ErrorCode.TASK_PREEMPTED),
                remediation=self.remediation,
                source_task=self.source_task,
            )
        raise YscbError(self.code, self.message, remediation=self.remediation, source_task=self.source_task)


class YscbError(Exception):
    """全內核標準結構化基底例外類別，內部封裝不可變 `ErrorDetail` 供跨層與跨進程無損傳遞。Post-init Invariants：`self.detail` 恆為已完成 UTF-8 消毒之 `ErrorDetail` 實例。"""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        remediation: Optional[str] = None,
        source_task: Optional[str] = None,
    ) -> None:
        """輸入前提：`code` 為 `ErrorCode`，`message` 為純 `str`，`remediation` 與 `source_task` 為選填純 `str`。核心轉換：呼叫 `Exception.__init__(message)` 並建構綁定 `self.detail = ErrorDetail(...)`。回傳保證與拋錯條件：完成初始化回傳 `None`；參數型別不合法時由 `ErrorDetail` 拋出 `ValueError`。"""
        super().__init__(message)
        self.detail = ErrorDetail(
            code=code,
            message=message,
            remediation=remediation,
            source_task=source_task,
        )


# 強制中止單輪事件級聯與同步呼叫鏈之致命錯誤碼集合
FATAL_TURN_ERROR_CODES: Final[frozenset[ErrorCode]] = frozenset(
    {
        ErrorCode.EVENT_CYCLE_DETECTED,
        ErrorCode.CALL_CYCLE_DETECTED,
        ErrorCode.ILLEGAL_LOCK_REENTRANCY,
    }
)


def is_fatal_error_code(code: ErrorCode) -> bool:
    """輸入前提：`code` 為 `ErrorCode` 實例。核心轉換／檢查：無鎖查詢 `code` 是否屬於必須立即中止事件級聯與呼叫回合之 `FATAL_TURN_ERROR_CODES`（事件環、呼叫環、非法鎖重入）。回傳保證與拋錯條件：命中致命錯誤碼回傳 `True`，否則回傳 `False`；不拋出例外。"""
    return code in FATAL_TURN_ERROR_CODES


class EventCycleError(YscbError):
    """當雙緩衝事件引擎 `CausalLineage` 偵測到封閉事件觸發迴圈時立即拋出之致命例外。Post-init Invariants：`detail.code` 固定為 `ErrorCode.EVENT_CYCLE_DETECTED`，且保證具備非空修復建議 `remediation`。"""

    def __init__(
        self,
        message: str,
        *,
        remediation: Optional[str] = None,
        source_task: Optional[str] = None,
    ) -> None:
        """輸入前提：`message` 為純 `str`，`remediation` 與 `source_task` 為選填純 `str`。核心轉換：未提供 `remediation` 時填入預設解除事件訂閱環指引，並以 `ErrorCode.EVENT_CYCLE_DETECTED` 初始化基底 `YscbError`。回傳保證與拋錯條件：回傳 `None`；參數非純 `str` 時拋出 `ValueError`。"""
        eff_rem = (
            remediation
            if remediation is not None
            else "Break the cyclic event subscription chain in TaskMetadata.subscriptions."
        )
        super().__init__(
            ErrorCode.EVENT_CYCLE_DETECTED,
            message,
            remediation=eff_rem,
            source_task=source_task,
        )


class CallCycleError(YscbError):
    """當同工作區同步任務呼叫堆疊形成遞迴閉環時拋出之致命例外。Post-init Invariants：`detail.code` 固定為 `ErrorCode.CALL_CYCLE_DETECTED`，且保證具備非空修復建議 `remediation`。"""

    def __init__(
        self,
        message: str,
        *,
        remediation: Optional[str] = None,
        source_task: Optional[str] = None,
    ) -> None:
        """輸入前提：`message` 為純 `str`，`remediation` 與 `source_task` 為選填純 `str`。核心轉換：未提供 `remediation` 時填入預設移除遞迴 `ctx.call()` 指引，並以 `ErrorCode.CALL_CYCLE_DETECTED` 初始化基底 `YscbError`。回傳保證與拋錯條件：回傳 `None`；參數非純 `str` 時拋出 `ValueError`。"""
        eff_rem = (
            remediation
            if remediation is not None
            else "Remove recursive synchronous ctx.call() calls within the same workspace."
        )
        super().__init__(
            ErrorCode.CALL_CYCLE_DETECTED,
            message,
            remediation=eff_rem,
            source_task=source_task,
        )


class TaskCancelledException(YscbError):
    """當協作式 `CancellationToken` 觸發取消或高優先權搶佔時拋出之控制流例外。Post-init Invariants：依 `preempted` 旗標精確綁定 `ErrorCode.TASK_PREEMPTED` 或 `ErrorCode.TASK_CANCELLED`。"""

    def __init__(
        self,
        message: str = "Task execution cancelled.",
        *,
        preempted: bool = False,
        remediation: Optional[str] = None,
        source_task: Optional[str] = None,
    ) -> None:
        """輸入前提：`message` 為純 `str`（具預設取消訊息），`preempted` 表是否遭搶佔，`remediation` 與 `source_task` 為選填純 `str`。核心轉換：依 `preempted` 選擇 `TASK_PREEMPTED` 或 `TASK_CANCELLED` 初始化基底 `YscbError`。回傳保證與拋錯條件：回傳 `None`；字串參數非純 `str` 時拋出 `ValueError`。"""
        super().__init__(
            ErrorCode.TASK_PREEMPTED if preempted else ErrorCode.TASK_CANCELLED,
            message,
            remediation=remediation,
            source_task=source_task,
        )
