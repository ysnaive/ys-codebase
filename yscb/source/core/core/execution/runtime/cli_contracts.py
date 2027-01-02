"""職責邊界：提供 CLI 路由、安全層級、環境白名單淨化與輕量呼叫結果契約；零 event/vfs/space 依賴。
信任等級：caller_env、raw_input 與訂閱過濾映射屬外部不可信，強制純型別、UTF-8 與凍結校驗。
並發與 I/O：全數 DTO 皆為 frozen slots 不可變資料，零 I/O、零背景執行緒。
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from enum import Enum
import json
import math
import re
from types import MappingProxyType
from typing import Final, Generic, Mapping, Optional, Protocol, Sequence, TypeVar, runtime_checkable

from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorDetail
from core.foundation.env_policy import (
    PRIVATE_ENV_PREFIX,
    PUBLIC_ENV_ALLOWLIST,
    PYTHON_LAUNCHER_HIJACK_ENV_KEYS,
    TREE_ID_ENV_KEY,
)
from core.foundation.json_strict import JsonPrimitive, validate_json_primitive
from core.foundation.primitives import (
    INT64_MAX,
    EnvHash,
    EventId,
    HostPath,
    ModuleId,
    SemVer4,
    SemanticUri,
    SnapshotGen,
    SpaceId,
    SpacePath,
    TaskId,
    VersionConstraint,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    require_typed_tuple,
    safe_real_to_float,
)
import core.foundation as _fnd

TOut_co = TypeVar("TOut_co", covariant=True)

_ALLOWED_ENV_EXACT: frozenset[str] = frozenset(
    {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        "all_proxy",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
        "LANG",
        "TZ",
        "TERM",
        "COLORTERM",
        "FORCE_COLOR",
        "NO_COLOR",
        "HF_ENDPOINT",
        "HF_HUB_OFFLINE",
        "YSCB_AGENT_MODEL",
    }
)
_URL_CRED_ENV_UPPER: frozenset[str] = frozenset(
    {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "HF_ENDPOINT",
        "PIP_INDEX_URL",
        "PIP_EXTRA_INDEX_URL",
        "UV_INDEX_URL",
        "NPM_CONFIG_REGISTRY",
    }
)
_INLINE_ENV_URL_CRED_RE = re.compile(r"(?:^|(?<=[\s,;]))([a-zA-Z][a-zA-Z0-9+.-]*://|//)?[^/\s?#]+@")
WORKER_AUTH_ENV_KEY: str = "_YSCB_WORKER_AUTH_TOKEN"
LOCKS_SUBDIR: str = "locks"
MODULES_DIRNAME: str = ".modules"
DEFAULT_CACHE_DIRNAME: str = ".cache"
CORE_MODULE_ID: ModuleId = ModuleId("core")
RESERVED_GLOBAL_CLI_FLAGS: Final[frozenset[str]] = frozenset(
    {"-h", "--help", "--json", "--cold", "--approve", "--host-dir", "--profile", "--profile-mem", "-y", "--yes"}
)


@dataclass(frozen=True, slots=True)
class Empty:
    """無載荷Task預設佔位frozen類型"""


@runtime_checkable
class HumanRenderable(Protocol):
    """自訂CLI文字之runtime Protocol"""

    def render_text(self) -> str:
        """入self->轉CLI可讀文字->回str"""
        ...


@runtime_checkable
class ExitCodeProvider(Protocol):
    """提供CLI結束碼runtime Protocol"""

    def exit_code(self) -> int:
        """入self->算CLI結束碼->回int"""
        ...


def format_output(output: object) -> tuple[str, int]:
    """入output->轉文字與碼->回(str,int)"""
    code = (
        require_pure_int(output.exit_code(), "ExitCodeProvider.exit_code()", min_val=None, max_val=None)
        if isinstance(output, ExitCodeProvider)
        else 0
    )
    if isinstance(output, HumanRenderable):
        return (require_pure_str(output.render_text(), "HumanRenderable.render_text()"), code)
    if isinstance(output, Enum) and not isinstance(output, type):
        output = output.value
    if output is None or isinstance(output, Empty):
        return ("", code)
    if type(output) is str:
        return (output, code)
    if isinstance(
        output,
        (
            bool,
            int,
            float,
            ModuleId,
            TaskId,
            EventId,
            HostPath,
            SemVer4,
            VersionConstraint,
            SemanticUri,
            SpaceId,
            SpacePath,
            SnapshotGen,
            EnvHash,
        ),
    ):
        return (str(output), code)
    if (dataclasses.is_dataclass(output) and not isinstance(output, type)) or isinstance(
        output, (Mapping, list, tuple, frozenset)
    ):
        return (json.dumps(DataclassCodec.encode(output), indent=2, ensure_ascii=False), code)
    return (str(output), code)


_ALLOWED_ENV_PREFIXES: tuple[str, ...] = ("LC_",)
_ALLOWED_PUBLIC_YSCB_UPPER: frozenset[str] = PUBLIC_ENV_ALLOWLIST | frozenset({"YSCB_TRACE"})
_FORBIDDEN_ENV_UPPER: frozenset[str] = frozenset(
    {
        WORKER_AUTH_ENV_KEY.upper(),
        TREE_ID_ENV_KEY.upper(),
        *(k.upper() for k in PYTHON_LAUNCHER_HIJACK_ENV_KEYS),
    }
)


def _is_valid_env_str(val: str, *, forbid_eq: bool = False) -> bool:
    """入val->驗無NUL等號UTF-8->回bool"""
    if "\x00" in val or (forbid_eq and "=" in val):
        return False
    try:
        val.encode("utf-8", errors="strict")
        return True
    except UnicodeEncodeError:
        return False


def sanitize_caller_env(raw_env: Mapping[str, str]) -> dict[str, str]:
    """入raw_env->白名單遮憑證->回dict"""
    cleaned: dict[str, str] = {}
    seen_yscb_upper: dict[str, str] = {}
    for k, v in raw_env.items():
        if type(k) is not str or type(v) is not str or not k:
            continue
        k_up = k.upper()
        if (
            not k_up.startswith(PRIVATE_ENV_PREFIX)
            and k_up not in _FORBIDDEN_ENV_UPPER
            and (k in _ALLOWED_ENV_EXACT or k.startswith(_ALLOWED_ENV_PREFIXES) or k_up in _ALLOWED_PUBLIC_YSCB_UPPER)
            and _is_valid_env_str(k, forbid_eq=True)
            and _is_valid_env_str(v)
        ):
            # Why: 消除跨平台大小寫撞名歧義，並搭配後續規則遮罩代理與套件庫URL憑證。
            if k_up.startswith("YSCB_"):
                prev_k = seen_yscb_upper.get(k_up)
                if prev_k is not None and prev_k != k:
                    cleaned.pop(prev_k, None)
                seen_yscb_upper[k_up] = k
            cleaned[k] = _INLINE_ENV_URL_CRED_RE.sub(lambda m: m.group(1) or "", v) if k_up in _URL_CRED_ENV_UPPER else v
    return cleaned


class CallerSurface(Enum):
    """區分SDK與CLI來源之Enum"""
    SDK = "sdk"
    CLI = "cli"


class TaskExposure(Enum):
    """定義任務暴露與內部觸發Enum"""
    CLI_AND_SDK = "cli_and_sdk"
    SDK_ONLY = "sdk_only"
    INTERNAL_TRIGGER = "internal_trigger"


class DispatchMode(Enum):
    """定義混合純冷純常駐派發Enum"""
    HYBRID = "hybrid"
    COLD_ONLY = "cold_only"
    DAEMON_ONLY = "daemon_only"


class SelfMutationScope(Enum):
    """定義模組或核心自變更Enum"""
    NONE = "none"
    MUTATES_MODULES = "mutates_modules"
    MUTATES_CORE = "mutates_core"


class SecurityTier(Enum):
    """定義SAFE至CRITICAL安全Enum"""
    SAFE = "safe"
    CONDITIONAL = "conditional"
    GATED = "gated"
    CRITICAL = "critical"


class ConcurrencyMode(Enum):
    """定義平行序列與搶佔Enum"""
    PARALLEL = "parallel"
    SERIALIZE = "serialize"
    PREEMPT = "preempt"


class ExecutionPriority(Enum):
    """定義前景與背景優先級Enum"""
    FOREGROUND = "foreground"
    BACKGROUND = "background"


class ClientRoutingPolicy(Enum):
    """定義自動拉起或冷熱路由Enum"""
    AUTO_SPAWN = "auto_spawn"
    AUTO_NO_SPAWN = "auto_no_spawn"
    FORCE_COLD = "force_cold"
    STRICT_HOT = "strict_hot"


def _normalize_payload_filter_local(
    payload_filter: Optional[Mapping[str, Sequence[JsonPrimitive]]],
) -> Optional[Mapping[str, tuple[JsonPrimitive, ...]]]:
    """入Mapping->驗str鍵與基礎序列凍結->回MappingProxyType/拋錯"""
    if payload_filter is None:
        return None
    if not isinstance(payload_filter, Mapping):
        raise ValueError(f"payload_filter must be a Mapping, got {payload_filter!r}")
    normalized: dict[str, tuple[JsonPrimitive, ...]] = {}
    for key, allowed in payload_filter.items():
        require_pure_str(key, "payload_filter key")
        if isinstance(allowed, (str, bytes, bytearray)) or not isinstance(allowed, Sequence):
            raise ValueError(f"payload_filter[{key!r}] must be a non-string Sequence of JsonPrimitive.")
        items = tuple(allowed)
        for item in items:
            validate_json_primitive(item, f"payload_filter[{key!r}]")
        normalized[key] = items
    return MappingProxyType(normalized)


@dataclass(frozen=True, slots=True)
class PeriodicScheduleSpec:
    """支援組態開關間隔frozen規格"""

    default_interval_sec: float
    enabled_config_key: Optional[str] = None
    interval_config_key: Optional[str] = None

    def __post_init__(self) -> None:
        """入間隔與鍵->驗正秒UTF-8->過或拋錯"""
        f_iv = safe_real_to_float(self.default_interval_sec, label="default_interval_sec")
        if not math.isfinite(f_iv) or f_iv <= 0.0:
            raise ValueError(
                f"PeriodicScheduleSpec default_interval_sec must be finite and > 0, got {self.default_interval_sec!r}"
            )
        object.__setattr__(self, "default_interval_sec", f_iv)
        for key_val, label in (
            (self.enabled_config_key, "enabled_config_key"),
            (self.interval_config_key, "interval_config_key"),
        ):
            if key_val is not None:
                require_pure_str(key_val, f"PeriodicScheduleSpec.{label}", non_empty=True)
                if not _is_valid_env_str(key_val):
                    raise ValueError(f"PeriodicScheduleSpec {label} must be a non-empty plain UTF-8 str.")


@dataclass(frozen=True, slots=True)
class CliBindingSpec:
    """宣告CLI路徑與別名frozen規格"""
    command_path: tuple[str, ...]
    summary: str
    aliases: tuple[str, ...] = ()
    usage_pros: tuple[str, ...] = ()
    usage_cons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """入欄位->驗UTF-8禁空白連字號->過或拋錯"""
        cp_tup = require_typed_tuple(self.command_path, str, "CliBindingSpec.command_path")
        al_tup = require_typed_tuple(self.aliases, str, "CliBindingSpec.aliases")
        pros_tup = require_typed_tuple(self.usage_pros, str, "CliBindingSpec.usage_pros")
        cons_tup = require_typed_tuple(self.usage_cons, str, "CliBindingSpec.usage_cons")
        require_pure_str(self.summary, "CliBindingSpec.summary", non_empty=True)
        object.__setattr__(self, "command_path", cp_tup)
        object.__setattr__(self, "aliases", al_tup)
        object.__setattr__(self, "usage_pros", pros_tup)
        object.__setattr__(self, "usage_cons", cons_tup)
        if not self.command_path or any(
            (not seg.strip() or any(ch.isspace() for ch in seg) or not _is_valid_env_str(seg))
            for seg in self.command_path
        ):
            raise ValueError("CliBindingSpec command_path must contain non-empty valid UTF-8 whitespace-free segments.")
        if not self.summary or not self.summary.strip() or not _is_valid_env_str(self.summary):
            raise ValueError("CliBindingSpec summary must be non-empty valid UTF-8.")
        if any((not alias.strip() or any(ch.isspace() for ch in alias) or not _is_valid_env_str(alias)) for alias in self.aliases):
            raise ValueError("CliBindingSpec aliases must contain non-empty valid UTF-8 whitespace-free entries.")
        if len(set(self.aliases)) != len(self.aliases):
            raise ValueError("CliBindingSpec aliases must not contain duplicates.")
        if any(seg.startswith("-") for seg in self.command_path) or any(a.startswith("-") for a in self.aliases):
            raise ValueError("CliBindingSpec command_path segments and aliases must not start with '-'.")
        if len(self.command_path) == 1 and self.command_path[0] in self.aliases:
            raise ValueError("CliBindingSpec single-segment command_path must not duplicate an alias.")
        for note_seq, note_label in ((self.usage_pros, "usage_pros"), (self.usage_cons, "usage_cons")):
            if any((not line.strip() or not _is_valid_env_str(line)) for line in note_seq):
                raise ValueError(f"CliBindingSpec {note_label} entries must be non-empty valid UTF-8 strings.")


@dataclass(frozen=True, slots=True)
class SubscriptionRouteSpec:
    """免載Tier1靜態訂閱frozen規格"""

    event_id: EventId
    payload_filter: Optional[Mapping[str, tuple[JsonPrimitive, ...]]] = None
    background_only: bool = False

    def __post_init__(self) -> None:
        """入eid與filter->正規化並驗背景旗標->過或拋錯"""
        if not isinstance(self.event_id, EventId):
            raise ValueError(f"SubscriptionRouteSpec.event_id must be EventId, got {self.event_id!r}")
        require_pure_bool(self.background_only, "SubscriptionRouteSpec.background_only")
        object.__setattr__(self, "payload_filter", _normalize_payload_filter_local(self.payload_filter))


def _normalize_resource_key(raw_key: Optional[str]) -> Optional[str]:
    """入raw_key->去空白驗UTF-8->回str或None"""
    if raw_key is None:
        return None
    require_pure_str(raw_key, "resource_key")
    stripped = raw_key.strip()
    if stripped and not _is_valid_env_str(stripped):
        raise ValueError("resource_key must be valid UTF-8 without NUL or lone surrogates.")
    return stripped if stripped else None


def _validate_route_invariants(spec: TaskRouteSpec) -> None:
    """入spec->驗鎖鍵TTY自變更安全->過或拋錯"""
    if spec.concurrency_mode != ConcurrencyMode.PARALLEL and not spec.resource_key:
        raise ValueError(f"Task '{spec.task_id}' with mode={spec.concurrency_mode} requires non-empty resource_key.")
    if spec.interactive_tty and spec.dispatch_mode != DispatchMode.COLD_ONLY:
        raise ValueError(f"Task '{spec.task_id}' with interactive_tty=True must declare COLD_ONLY.")
    if spec.interactive_tty and spec.exposure == TaskExposure.SDK_ONLY:
        raise ValueError(f"SDK_ONLY Task '{spec.task_id}' cannot declare interactive_tty=True.")
    if spec.mutation_scope != SelfMutationScope.NONE and spec.dispatch_mode != DispatchMode.COLD_ONLY:
        raise ValueError(f"Task '{spec.task_id}' with mutation_scope={spec.mutation_scope} must declare COLD_ONLY.")
    if spec.exposure == TaskExposure.INTERNAL_TRIGGER and (
        spec.interactive_tty or spec.mutation_scope != SelfMutationScope.NONE
    ):
        raise ValueError(f"INTERNAL_TRIGGER Task '{spec.task_id}' cannot declare interactive_tty or mutation_scope.")
    if (spec.interactive_tty or spec.mutation_scope != SelfMutationScope.NONE) and (
        spec.subscriptions or spec.periodic is not None
    ):
        raise ValueError(f"Task '{spec.task_id}' with TTY or mutation scope cannot bind background triggers.")
    if spec.timeout_ms is not None:
        require_pure_int(spec.timeout_ms, f"Task '{spec.task_id}' timeout_ms", min_val=1, max_val=INT64_MAX)
    if spec.dispatch_mode == DispatchMode.COLD_ONLY and (spec.periodic is not None or spec.subscriptions):
        raise ValueError(f"COLD_ONLY Task '{spec.task_id}' cannot bind daemon periodic timer or event subscriptions.")
    if spec.security_tier in (SecurityTier.GATED, SecurityTier.CRITICAL):
        if spec.exposure == TaskExposure.INTERNAL_TRIGGER or spec.subscriptions or spec.periodic is not None:
            raise ValueError(f"{spec.security_tier.name} Task '{spec.task_id}' cannot bind INTERNAL_TRIGGER, events, or periodic timers.")
    if spec.cli is not None and spec.exposure != TaskExposure.CLI_AND_SDK:
        raise ValueError(f"Task '{spec.task_id}' with exposure={spec.exposure} cannot bind a CLI command.")
    if len({s.event_id for s in spec.subscriptions}) != len(spec.subscriptions):
        raise ValueError(f"Task '{spec.task_id}' cannot subscribe multiple times to the same EventId.")


@dataclass(frozen=True, slots=True)
class TaskRouteSpec:
    """Tier0免載Tier1守門frozen規格"""

    task_id: TaskId
    exposure: TaskExposure = TaskExposure.CLI_AND_SDK
    cli: Optional[CliBindingSpec] = None
    dispatch_mode: DispatchMode = DispatchMode.HYBRID
    mutation_scope: SelfMutationScope = SelfMutationScope.NONE
    interactive_tty: bool = False
    security_tier: SecurityTier = SecurityTier.SAFE
    resource_key: Optional[str] = None
    concurrency_mode: ConcurrencyMode = ConcurrencyMode.PARALLEL
    timeout_ms: Optional[int] = None
    subscriptions: tuple[SubscriptionRouteSpec, ...] = ()
    periodic: Optional[PeriodicScheduleSpec] = None

    def __post_init__(self) -> None:
        """入欄位->驗Enum與不變量->過或拋錯"""
        if not isinstance(self.task_id, TaskId):
            raise ValueError(f"TaskRouteSpec.task_id must be TaskId, got {self.task_id!r}")
        for enum_val, enum_cls, label in (
            (self.exposure, TaskExposure, "exposure"),
            (self.dispatch_mode, DispatchMode, "dispatch_mode"),
            (self.mutation_scope, SelfMutationScope, "mutation_scope"),
            (self.security_tier, SecurityTier, "security_tier"),
            (self.concurrency_mode, ConcurrencyMode, "concurrency_mode"),
        ):
            if not isinstance(enum_val, enum_cls):
                raise ValueError(f"TaskRouteSpec.{label} must be {enum_cls.__name__}, got {enum_val!r}")
        require_pure_bool(self.interactive_tty, "TaskRouteSpec.interactive_tty")
        subs_tup = require_typed_tuple(self.subscriptions, SubscriptionRouteSpec, "TaskRouteSpec.subscriptions")
        if self.cli is not None and not isinstance(self.cli, CliBindingSpec):
            raise ValueError("TaskRouteSpec.cli must be CliBindingSpec or None.")
        if self.periodic is not None and not isinstance(self.periodic, PeriodicScheduleSpec):
            raise ValueError("TaskRouteSpec.periodic must be PeriodicScheduleSpec or None.")
        object.__setattr__(self, "subscriptions", subs_tup)
        object.__setattr__(self, "resource_key", _normalize_resource_key(self.resource_key))
        _validate_route_invariants(self)


def validate_host_task_pairs(raw: object, label: str) -> tuple[tuple[HostPath, TaskId], ...]:
    """入raw->驗(HostPath,TaskId)->回tuple"""
    if isinstance(raw, (str, bytes, bytearray, memoryview)) or not isinstance(raw, Sequence):
        raise ValueError(f"{label} must be a Sequence of (HostPath, TaskId).")
    out: list[tuple[HostPath, TaskId]] = []
    for item in raw:
        if isinstance(item, (str, bytes, bytearray, memoryview)) or not isinstance(item, Sequence) or len(item) != 2:
            raise ValueError(f"{label} entry must be a 2-element (HostPath, TaskId) pair.")
        hp, tid = item[0], item[1]
        if not isinstance(hp, HostPath) or not isinstance(tid, TaskId):
            raise ValueError(f"{label} entry requires (HostPath, TaskId), got {item!r}")
        out.append((hp, tid))
    return tuple(out)


def validate_profiler_contract(prof: _fnd.Profiler, label: str) -> None:
    """入prof->驗五剖析方法->過或拋錯"""
    try:
        m_scope = prof.scope
        m_rel = prof.scope_relative
        m_merge = prof.merge_subtree
        m_snap = prof.snapshot
        m_span = prof.current_span_path
    except AttributeError as exc:
        raise ValueError(f"Invalid Profiler on {label}: {prof!r}") from exc
    if not (
        callable(m_scope)
        and callable(m_rel)
        and callable(m_merge)
        and callable(m_snap)
        and callable(m_span)
    ):
        raise ValueError(f"Invalid Profiler methods on {label}: {prof!r}")


@dataclass(frozen=True, slots=True)
class TaskOutcome(Generic[TOut_co]):
    """承載結果錯誤與診斷frozen容器"""

    ok: bool
    value: Optional[TOut_co] = None
    error: Optional[ErrorDetail] = None
    event_diagnostics: tuple[ErrorDetail, ...] = ()
    teardown_diagnostics: tuple[ErrorDetail, ...] = ()
    executed_hot: bool = False
    rendered_text: Optional[str] = None
    exit_code: Optional[int] = None

    def __post_init__(self) -> None:
        """入欄位->驗bool錯誤凍結診斷->過或拋錯"""
        for flag, label in ((self.ok, "ok"), (self.executed_hot, "executed_hot")):
            require_pure_bool(flag, f"TaskOutcome.{label}")
        if self.error is not None and not isinstance(self.error, ErrorDetail):
            raise ValueError("TaskOutcome.error must be ErrorDetail or None.")
        if self.rendered_text is not None and type(self.rendered_text) is not str:
            raise ValueError("TaskOutcome.rendered_text must be str or None.")
        if self.exit_code is not None and type(self.exit_code) is not int:
            raise ValueError("TaskOutcome.exit_code must be int or None.")
        for diag_seq, attr_nm in (
            (self.event_diagnostics, "event_diagnostics"),
            (self.teardown_diagnostics, "teardown_diagnostics"),
        ):
            object.__setattr__(self, attr_nm, require_typed_tuple(diag_seq, ErrorDetail, f"TaskOutcome.{attr_nm}"))
