"""提供全內核零外部依賴之不可變領域值物件（Domain Value Objects）、受控環境變數白名單與工具鏈環境萃取、跨平台路徑與重解析點安全原語、嚴格 int64/UTF-8/有限浮點 JSON 解析與深拷貝，以及線性時間無回溯 POSIX Glob 匹配器。

職責邊界：
- 負責：在資料進入內核時一次性完成型別收窄、字串正規化、路徑穿越與保留裝置名封鎖、JSON 數值／深度／重複鍵／孤立 surrogate 攔截，提供下游各功能域可直接信賴其建構不變量之基礎型別與純驗證函式。
- 不負責：不建立或修改任何磁碟檔案、不管理檔案鎖或進程生命週期、不執行結構化 `ErrorCode` 包裝（本模組驗證失敗統一拋出標準 `ValueError` / `TypeError` / `RuntimeError`，由上層編解碼器或邊界轉譯為 `YscbError`）。

信任等級：
- 邊界守衛入口（承接外部不可信原始輸入）：各值物件建構子與 `.parse()`、`extract_toolchain_env`、`is_valid_relative_segment` / `validate_relative_segment`、`strict_parse_json_object` / `clone_strict_json_object` / `validate_wire_json_object` / `validate_json_primitive`、`require_pure_*` / `require_typed_*`、`clamp_wait_sec`、`compile_posix_glob_matcher`。
- 內部強型別受信任區：一旦取得 `ModuleId`、`TaskId`、`EventId`、`HostPath`、`SemVer4`、`VersionConstraint`、`SemanticUri`、`SpaceId`、`SpacePath`、`SnapshotGen`、`EnvHash` 實例，其內部欄位不變量恆成立，下游模組無須重複檢核格式或編碼。

並發與跨平台不變量：
- 所有匯出常數與值物件皆為不可變（`Final`、`frozenset`、`tuple`、`@dataclass(frozen=True, slots=True)`），零模組層級可變全域狀態，可跨多執行緒無鎖共享。
- 路徑區段驗證於所有作業系統一致強制套用 Windows 保留裝置名、尾隨點空白與 NTFS `:` 資料流禁令，確保跨平台工作區與離線套件包 100% 互通；所有執行期關鍵不變量均不使用 `assert`，於 `python3 -O` 最佳化模式下維持同等防禦強度。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import json
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
import sys
import threading
from types import MappingProxyType
from typing import (
    Callable,
    Final,
    ForwardRef,
    Iterable,
    Literal,
    Mapping,
    Optional,
    Sequence,
    TYPE_CHECKING,
    TypeAlias,
    TypeVar,
    cast,
    get_args,
    get_origin,
    overload,
)

if sys.version_info >= (3, 12):
    from typing import TypeAliasType

    TYPE_ALIAS_TYPES: Final[tuple[type[object], ...]] = (TypeAliasType,)
else:
    TYPE_ALIAS_TYPES: Final[tuple[type[object], ...]] = ()

# 定義嚴格 JSON 遞迴型別別名、跨平台旗標與公開／工具鏈環境變數白名單
# Python 3.12+ 使用 PEP 695 TypeAliasType 作為不可展開葉節點，避免 Python 3.14 PEP 649 get_type_hints 在消費端模組作用域求值內嵌 ForwardRef("JsonValue")
if TYPE_CHECKING:
    JsonPrimitive: TypeAlias = None | bool | int | float | str
    JsonValue: TypeAlias = JsonPrimitive | Sequence["JsonValue"] | Mapping[str, "JsonValue"]
    JsonObject: TypeAlias = Mapping[str, JsonValue]
    MutableJsonObject: TypeAlias = dict[str, JsonValue]
else:
    JsonPrimitive: TypeAlias = None | bool | int | float | str
    if sys.version_info >= (3, 12):
        JsonValue = TypeAliasType(
            "JsonValue",
            JsonPrimitive | Sequence["JsonValue"] | Mapping[str, "JsonValue"],
        )
    else:
        JsonValue: TypeAlias = JsonPrimitive | Sequence["JsonValue"] | Mapping[str, "JsonValue"]
        for _json_branch in get_args(JsonValue):
            for _json_arg in get_args(_json_branch):
                if isinstance(_json_arg, ForwardRef):
                    object.__setattr__(_json_arg, "__forward_module__", __name__)
    JsonObject: TypeAlias = Mapping[str, JsonValue]
    MutableJsonObject: TypeAlias = dict[str, JsonValue]
IS_WINDOWS: Final[bool] = sys.platform == "win32"
PRIVATE_ENV_PREFIX: Final[str] = "_YSCB_"
TREE_ID_ENV_KEY: Final[str] = "_YSCB_TREE_ID"
TEST_SANDBOX_ENV_KEY: Final[str] = "_YSCB_TEST_SANDBOX"
PUBLIC_TEST_SANDBOX_ENV_KEY: Final[str] = "YSCB_TEST_SANDBOX"
FORCE_FLIGHT_LOGS_ENV_KEY: Final[str] = "_YSCB_FORCE_FLIGHT_LOGS"
HOST_DIR_ENV_KEY: Final[str] = "_YSCB_HOST_DIR"
ROOT_DIR_ENV_KEY: Final[str] = "_YSCB_ROOT_DIR"
PUBLIC_ENV_ALLOWLIST: Final[frozenset[str]] = frozenset(
    {
        "YSCB_NO_DAEMON",
        "YSCB_FORCE_DAEMON",
        "YSCB_LOG_LEVEL",
        "YSCB_NO_UPDATE_CHECK",
        "YSCB_LOCALE",
        "YSCB_OFFLINE",
        "YSCB_CALLER_MODE",
        "YSCB_CI_APPROVE_GATED",
        "YSCB_PROFILE_MEM",
        "YSCB_TEST_SANDBOX",
        "YSCB_AGENT_MODEL",
    }
)
TOOLCHAIN_ENV_ALLOWLIST: Final[frozenset[str]] = frozenset(
    {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
        "NODE_EXTRA_CA_CERTS",
        "SSH_AUTH_SOCK",
        "GIT_SSH_COMMAND",
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL",
        "CARGO_HOME",
        "RUSTUP_HOME",
        "GOPATH",
        "GOMODCACHE",
        "NPM_CONFIG_REGISTRY",
        "HF_ENDPOINT",
        "HF_HUB_OFFLINE",
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
    }
)
PYTHON_LAUNCHER_HIJACK_ENV_KEYS: Final[tuple[str, ...]] = (
    "__PYVENV_LAUNCHER__",
    "PYTHONSTARTUP",
    "PYTHONINSPECT",
)

WIN_IO_REPARSE_TAG_MOUNT_POINT: Final[int] = 0xA0000003
WIN_IO_REPARSE_TAG_SYMLINK: Final[int] = 0xA000000C
_WIN_FILE_ATTRIBUTE_REPARSE_POINT: Final[int] = stat.FILE_ATTRIBUTE_REPARSE_POINT if IS_WINDOWS else 0x0400
_WIN_BLOCKED_REPARSE_TAGS: Final[frozenset[int]] = frozenset(
    {WIN_IO_REPARSE_TAG_MOUNT_POINT, WIN_IO_REPARSE_TAG_SYMLINK}
)

_CI_BOOL_ENV_KEYS: Final[tuple[str, ...]] = (
    "CI",
    "GITHUB_ACTIONS",
    "GITLAB_CI",
    "TF_BUILD",
    "BUILDKITE",
    "CIRCLECI",
    "TRAVIS",
)
_CI_NONEMPTY_ENV_KEYS: Final[tuple[str, ...]] = (
    "JENKINS_URL",
    "BITBUCKET_BUILD_NUMBER",
)
_ANTIGRAVITY_ENV_KEYS: Final[tuple[str, ...]] = (
    "ANTIGRAVITY_AGENT",
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_TRAJECTORY_ID",
    "ANTIGRAVITY_SESSION",
    "AGY_AGENT",
    "AGY_SESSION",
)
_CLAUDE_ENV_KEYS: Final[tuple[str, ...]] = (
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_SSE_PORT",
)
_CODEX_ENV_KEYS: Final[tuple[str, ...]] = (
    "CODEX_SANDBOX",
    "CODEX_THREAD_ID",
    "CODEX_CI",
)
_GEMINI_ENV_KEYS: Final[tuple[str, ...]] = ("GEMINI_CLI",)
_CURSOR_ENV_KEYS: Final[tuple[str, ...]] = ("CURSOR_AGENT",)
_OPENCODE_ENV_KEYS: Final[tuple[str, ...]] = ("OPENCODE",)
_OTHER_AGENT_ENV_KEYS: Final[tuple[str, ...]] = (
    "AIDER_SESSION",
    "WINDSURF_AGENT",
)
_AGENT_EXACT_ENV_KEYS: Final[tuple[str, ...]] = (
    *_ANTIGRAVITY_ENV_KEYS,
    *_CLAUDE_ENV_KEYS,
    *_CODEX_ENV_KEYS,
    *_GEMINI_ENV_KEYS,
    *_CURSOR_ENV_KEYS,
    *_OPENCODE_ENV_KEYS,
    *_OTHER_AGENT_ENV_KEYS,
)
_FALSY_ENV_TOKENS: Final[frozenset[str]] = frozenset({"", "0", "false", "no", "off"})
EXPLICIT_CALLER_MODE_ALIASES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "agent": "agent",
        "ai_agent": "agent",
        "ci": "ci",
        "ci_pipeline": "ci_pipeline",
        "non_tty": "non_tty",
        "noninteractive": "non_tty",
        "human": "human",
        "human_tty": "human",
    }
)
EXPLICIT_CALLER_MODE_RANK: Final[Mapping[str, int]] = MappingProxyType(
    {
        "agent": 5,
        "ci": 4,
        "ci_pipeline": 4,
        "__unknown__": 3,
        "non_tty": 2,
        "human": 1,
    }
)


_HIJACK_ENV_UPPER: Final[frozenset[str]] = frozenset(k.upper() for k in PYTHON_LAUNCHER_HIJACK_ENV_KEYS)
_INLINE_PROXY_CRED_RE: Final[re.Pattern[str]] = re.compile(r"(?:^|(?<=[\s,;]))([a-zA-Z][a-zA-Z0-9+.-]*://|//)?[^/\s?#]+@")


def _scrub_inline_url_credentials(raw_val: str) -> str:
    """輸入前提：`raw_val` 為環境變數 URL 純 `str`。核心轉換：以正則剝除 URL 協議頭後方內嵌之 `user:pass@` 憑證區段。回傳保證與拋錯條件：回傳脫敏後純 `str`，不拋出例外。"""
    return _INLINE_PROXY_CRED_RE.sub(lambda m: m.group(1) or "", raw_val)


# 從不可信宿主環境篩選安全開發工具鏈變數，剝除內嵌憑證與命令注入字元
def extract_toolchain_env(raw_env: Mapping[str, str]) -> dict[str, str]:
    """輸入前提：`raw_env` 必須實作 `Mapping` 介面（通常為 `os.environ` 或呼叫端環境字典；內部會逐項過濾非純 `str` 鍵值）。核心轉換／檢查：以大小寫不敏感方式篩選命中 `TOOLCHAIN_ENV_ALLOWLIST` 之開發工具鏈、代理、CA 憑證路徑與 SSH Agent 變數；強制剔除含空字串、`=`、NUL 字元、孤立 UTF-16 surrogate、`PYTHON_LAUNCHER_HIJACK_ENV_KEYS`、`PYTHON*`、`PIP_*`、`_YSCB_*`、`YSCB_*`、`VIRTUAL_ENV`，攔截含命令注入字元之 `GIT_SSH_COMMAND`，並剝除代理與套件庫 URL 內嵌之 `user:pass@` 憑證。回傳保證與拋錯條件：當 `raw_env` 非 `Mapping` 時拋出 `ValueError`；否則回傳已完成憑證脫敏與注入過濾之全新 `dict[str, str]`。"""
    if not isinstance(raw_env, Mapping):
        raise ValueError(f"extract_toolchain_env requires a Mapping[str, str], got {type(raw_env).__name__}")
    out: dict[str, str] = {}
    for k, v in raw_env.items():
        if type(k) is not str or type(v) is not str or not k or "=" in k or "\x00" in k or "\x00" in v:
            continue
        try:
            k.encode("utf-8")
            v.encode("utf-8")
        except UnicodeEncodeError:
            continue
        ku = k.upper()
        if (
            ku in _HIJACK_ENV_UPPER
            or ku.startswith(("PYTHON", "PIP_", PRIVATE_ENV_PREFIX, "YSCB_"))
            or ku == "VIRTUAL_ENV"
        ):
            continue
        if ku in TOOLCHAIN_ENV_ALLOWLIST:
            if ku == "GIT_SSH_COMMAND" and any(ch in v for ch in (";", "&", "|", "`", "\n", "\r", "$", "<", ">")):
                continue
            if ku in ("HTTP_PROXY", "HTTPS_PROXY", "NPM_CONFIG_REGISTRY", "HF_ENDPOINT"):
                out[k] = _scrub_inline_url_credentials(v)
            else:
                out[k] = v
    return out
_POSIX_SYS_ROOT_LINKS: Final[frozenset[str]] = frozenset({"tmp", "var", "etc", "run"})
# JSON 巢狀深度護欄與跨平台（含 Windows 保留裝置名與重解析點）路徑區段驗證原語
MAX_USER_JSON_DEPTH: Final[int] = 128
MAX_ENVELOPE_JSON_DEPTH: Final[int] = MAX_USER_JSON_DEPTH + 6
MAX_PARSE_JSON_DEPTH: Final[int] = MAX_ENVELOPE_JSON_DEPTH + 2
_T = TypeVar("_T")

_WIN_RESERVED_DEVICE_STEMS: Final[frozenset[str]] = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        "clock$",
        "conin$",
        "conout$",
        *(f"com{s}" for s in (*range(1, 10), "\u00b9", "\u00b2", "\u00b3")),
        *(f"lpt{s}" for s in (*range(1, 10), "\u00b9", "\u00b2", "\u00b3")),
    }
)


_INVALID_SEGMENT_CHAR_RE: Final[re.Pattern[str]] = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]')
_CTRL_CHAR_RE: Final[re.Pattern[str]] = re.compile(r"[\x00-\x1f\x7f]")
_WIN_DEVICE_NS_RE: Final[re.Pattern[str]] = re.compile(r"^[\\/]{2,}[.?](?:[\\/]|$)")


def is_valid_relative_segment(segment: str) -> bool:
    """輸入前提：`segment` 為待檢驗之任意執行期物件（函式內部以 `type(segment) is str` 嚴格把關）。核心轉換／檢查：驗證 `segment` 為非空純 `str`、不為 `.` 或 `..`、不含控制字元與 Windows 非法字元（涵蓋 `< > : " / | ? *` 與反斜線）、不以 `.` 或空白結尾、可通過嚴格 UTF-8 編碼，且主檔名不命中 Windows 保留裝置名稱。回傳保證與拋錯條件：永不拋出例外；僅當區段在 POSIX 與 Windows 雙平台皆為安全單層相對名稱時回傳 `True`，否則回傳 `False`。"""
    if type(segment) is not str or not segment or segment in (".", ".."):
        return False
    if segment[-1] in (".", " "):
        return False
    if _INVALID_SEGMENT_CHAR_RE.search(segment) is not None:
        return False
    if not segment.isascii():
        try:
            segment.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            return False
    dot_pos = segment.find(".")
    raw_stem = segment[:dot_pos] if dot_pos >= 0 else segment
    if len(raw_stem) > 6 and raw_stem[-1] not in (".", " "):
        return True
    stem = raw_stem.rstrip(". ").lower()
    return stem not in _WIN_RESERVED_DEVICE_STEMS


def validate_relative_segment(segment: str, *, label: str = "path segment") -> str:
    """輸入前提：`segment` 預期為單層相對路徑區段純 `str`；`label` 為錯誤訊息標籤字串。核心轉換／檢查：先呼叫 `require_pure_str` 驗證精確 `str` 與合法 UTF-8，再透過 `is_valid_relative_segment` 執行跨平台單層路徑區段安全檢核。回傳保證與拋錯條件：若非精確 `str`、含孤立 surrogate、含路徑穿越／分隔符／NTFS `:`／尾隨點空白或命中 Windows 保留裝置名，拋出 `ValueError`；成功時原樣回傳 `segment`。"""
    require_pure_str(segment, label)
    if not is_valid_relative_segment(segment):
        raise ValueError(f"Invalid {label}: {segment!r}")
    return segment


_MODULE_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_QUALIFIED_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9_-]*(\.[a-z0-9][a-z0-9_-]*)+$")
_URI_SCHEME_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)*$")
_SEMVER4_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:v|V)?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:\.(?P<rev>0|[1-9]\d*|build))?"
    r"(?:-(?P<pre>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
_PRERELEASE_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*$")
_NON_NEG_INT_SEG_RE: Final[re.Pattern[str]] = re.compile(r"^(?:0|[1-9]\d*)$")
_ENV_HASH_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{16,64}$")
_CONSTRAINT_OPS: Final[tuple[str, ...]] = (">=", "<=", "!=", "==", "~=", "^=", "^", ">", "<", "=")


# 核心識別符與宿主實體路徑不可變值物件（建構時完成正規化，下游免重複驗證）
@dataclass(frozen=True, slots=True)
class ModuleId:
    """經驗證並去除首尾空白之模組唯一識別符不可變值物件（如 `'core'`、`'knowledge-db'`）。生命週期角色：作為全內核模組註冊、組態隔離、VFS `@` 展開與依賴歸屬主鍵。Post-init Invariants：凍結可雜湊，`value` 保證為已 `strip()` 之純 ASCII `str` 且匹配 `^[a-z0-9][a-z0-9_-]*$`（絕不含 `.`、`/`、反斜線或空白）。"""

    value: str

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構子寫入 `self.value` 後自動呼叫。核心轉換／檢查：檢查 `type(self.value) is str`，執行 `.strip()` 並驗證匹配 `_MODULE_ID_RE`，以 `object.__setattr__` 寫回正規化字串。回傳保證與拋錯條件：型別不符或格式不符時拋出 `ValueError`；成功時回傳 `None`。"""
        if type(self.value) is not str:
            raise ValueError(f"ModuleId requires a plain str, got {self.value!r}")
        cleaned = self.value.strip()
        if not cleaned or not _MODULE_ID_RE.match(cleaned):
            raise ValueError(f"Invalid ModuleId: {self.value!r}")
        object.__setattr__(self, "value", cleaned)

    def __str__(self) -> str:
        """輸入前提：`self` 為已驗證之 `ModuleId` 實例。核心轉換／檢查：直接回傳已正規化之 `self.value`。回傳保證與拋錯條件：永不拋錯；回傳匹配 `^[a-z0-9][a-z0-9_-]*$` 之純 `str`。"""
        return self.value


@dataclass(frozen=True, slots=True)
class TaskId:
    """經驗證之限定任務識別符不可變值物件（格式 `'<module>.<task_name>'`）。生命週期角色：作為 `execution.runtime` 任務派發、同步防環與飛行日誌追蹤之路由鍵。Post-init Invariants：凍結可雜湊，`value` 為已 `strip()` 之純 ASCII `str`，至少含一個 `.` 且首段必為合法 `ModuleId`。"""

    value: str

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構子寫入 `self.value` 後自動呼叫。核心轉換／檢查：檢查 `type(self.value) is str`，去除首尾空白後驗證匹配 `_QUALIFIED_ID_RE` 並寫回。回傳保證與拋錯條件：非精確 `str`、缺少 `.` 或區段含非法字元時拋出 `ValueError`；成功時回傳 `None`。"""
        if type(self.value) is not str:
            raise ValueError(f"TaskId requires a plain str, got {self.value!r}")
        cleaned = self.value.strip()
        if not cleaned or not _QUALIFIED_ID_RE.match(cleaned):
            raise ValueError(f"Invalid TaskId (expected '<module>.<name>'): {self.value!r}")
        object.__setattr__(self, "value", cleaned)

    @property
    def module_id(self) -> ModuleId:
        """輸入前提：`self` 為已驗證之 `TaskId` 實例。核心轉換／檢查：以首個 `.` 切分 `self.value` 取出最左段並封裝為 `ModuleId`。回傳保證與拋錯條件：永不拋錯，回傳所屬模組之 `ModuleId`。"""
        return ModuleId(self.value.split(".", 1)[0])

    def __str__(self) -> str:
        """輸入前提：`self` 為已驗證之 `TaskId` 實例。核心轉換／檢查：直接回傳 `self.value`。回傳保證與拋錯條件：永不拋錯；回傳正規化之 `'<module>.<name>'` 純 `str`。"""
        return self.value


@dataclass(frozen=True, slots=True)
class EventId:
    """經驗證之限定領域事件識別符不可變值物件（格式 `'<module>.<event_name>'`）。生命週期角色：作為雙緩衝事件匯流排路由、訂閱匹配與因果血緣防環主鍵。Post-init Invariants：凍結可雜湊，`value` 為已 `strip()` 之純 ASCII `str`，至少含一個 `.` 且首段必為合法 `ModuleId`。"""

    value: str

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構子寫入 `self.value` 後自動呼叫。核心轉換／檢查：檢查 `type(self.value) is str`，執行 `.strip()` 並驗證匹配 `_QUALIFIED_ID_RE` 後寫回。回傳保證與拋錯條件：非精確 `str` 或格式不符時拋出 `ValueError`；成功時回傳 `None`。"""
        if type(self.value) is not str:
            raise ValueError(f"EventId requires a plain str, got {self.value!r}")
        cleaned = self.value.strip()
        if not cleaned or not _QUALIFIED_ID_RE.match(cleaned):
            raise ValueError(f"Invalid EventId (expected '<module>.<name>'): {self.value!r}")
        object.__setattr__(self, "value", cleaned)

    @property
    def module_id(self) -> ModuleId:
        """輸入前提：`self` 為已驗證之 `EventId` 實例。核心轉換／檢查：擷取 `self.value` 首個 `.` 前區段並建構 `ModuleId`。回傳保證與拋錯條件：永不拋錯；回傳發出該事件之模組 `ModuleId`。"""
        return ModuleId(self.value.split(".", 1)[0])

    def __str__(self) -> str:
        """輸入前提：`self` 為已驗證之 `EventId` 實例。核心轉換／檢查：直接回傳 `self.value`。回傳保證與拋錯條件：永不拋錯；回傳正規化之 `'<module>.<event_name>'` 純 `str`。"""
        return self.value


class _TrustedCanonicalHostPath(os.PathLike[str]):
    """內部已驗證規範化 POSIX 絕對路徑載體，專供 HostPath.join 免重複 realpath 與祖先段校驗。"""

    __slots__ = ("_raw",)

    def __init__(self, raw: str) -> None:
        """封裝已驗 POSIX 規範絕對路徑字串。"""
        self._raw = raw

    def __fspath__(self) -> str:
        """回傳封裝之絕對路徑字串。"""
        return self._raw


def _validate_and_canonicalize_host_path_str(
    raw_str: str,
    *,
    parent_realpath_memo: Optional[dict[str, str]] = None,
) -> tuple[Path, str]:
    """驗證絕對路徑字串與區段合法性並完成規範化（POSIX 可選單次呼叫父目錄 realpath 備忘錄）；回傳 (Path, comparison_key)。"""
    if type(raw_str) is not str or not raw_str or "\x00" in raw_str:
        raise ValueError(f"HostPath requires a non-empty absolute path: {raw_str!r}")
    if IS_WINDOWS:
        if not Path(raw_str).is_absolute():
            raise ValueError(f"HostPath requires a non-empty absolute path: {raw_str!r}")
    elif not raw_str.startswith("/"):
        raise ValueError(f"HostPath requires a non-empty absolute path: {raw_str!r}")
    if not IS_WINDOWS and parent_realpath_memo is not None and not (len(raw_str) > 1 and raw_str.endswith("/")):
        parent_str, tail = os.path.split(raw_str)
        if parent_str and tail and tail not in (".", "..") and ":" not in tail and is_valid_relative_segment(tail):
            if not tail.isascii():
                try:
                    tail.encode("utf-8", errors="strict")
                except UnicodeEncodeError as exc:
                    raise ValueError(f"HostPath requires valid UTF-8 path without lone surrogates: {raw_str!r}") from exc
            real_parent_str = parent_realpath_memo.get(parent_str)
            if real_parent_str is None:
                if not parent_str.isascii():
                    try:
                        parent_str.encode("utf-8", errors="strict")
                    except UnicodeEncodeError as exc:
                        raise ValueError(
                            f"HostPath requires valid UTF-8 path without lone surrogates: {raw_str!r}"
                        ) from exc
                _validate_host_path_segments(parent_str)
                real_parent_str = safe_realpath(parent_str)
                if real_parent_str != parent_str:
                    _validate_host_path_segments(real_parent_str)
                    if not real_parent_str.isascii():
                        try:
                            real_parent_str.encode("utf-8", errors="strict")
                        except UnicodeEncodeError as exc:
                            raise ValueError(
                                f"Resolved HostPath contains non-UTF-8 surrogates: {real_parent_str!r}"
                            ) from exc
                parent_realpath_memo[parent_str] = real_parent_str
            cand_str = f"/{tail}" if real_parent_str == "/" else f"{real_parent_str}/{tail}"
            if not os.path.islink(cand_str):
                return (Path(cand_str), cand_str)
    if not raw_str.isascii():
        try:
            raw_str.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise ValueError(f"HostPath requires valid UTF-8 path without lone surrogates: {raw_str!r}") from exc
    _validate_host_path_segments(raw_str)
    resolved = _resolve_canonical_host_path(raw_str)
    resolved_str = str(resolved)
    if resolved_str != raw_str:
        _validate_host_path_segments(resolved_str)
        if not resolved_str.isascii():
            try:
                resolved_str.encode("utf-8", errors="strict")
            except UnicodeEncodeError as exc:
                raise ValueError(f"Resolved HostPath contains non-UTF-8 surrogates: {resolved_str!r}") from exc
    norm_key = os.path.normcase(resolved_str) if IS_WINDOWS else resolved_str
    return (resolved, norm_key)


@dataclass(frozen=True, slots=True)
class HostPath:
    """經符號連結解析、跨平台區段消毒與大小寫正規化比較鍵封裝之宿主實體絕對路徑值物件。生命週期角色：內核操作宿主磁碟之唯一受信任實體路徑載體，徹底解耦隱式 `os.getcwd()`。Post-init Invariants：凍結且以 `os.path.normcase` 之 `comparison_key` 定義相等與雜湊；`path` 為已絕對化且經 `safe_realpath` 解析之 `Path`（保留 `.venv` Python 啟動器頂層符號連結），所有區段保證無 NUL、無孤立 surrogate、無 NTFS ADS `:` 與無 Windows 保留裝置名。"""

    path: Path
    comparison_key: str

    def __init__(self, raw: str | os.PathLike[str] | Path) -> None:
        """輸入前提：`raw` 必須為代表絕對路徑之精確 `str`、`Path` 或 `os.PathLike[str]`（拒絕 `bytes`、`Enum`、`str` 子類別及相對路徑）。核心轉換／檢查：經 `os.fspath` 取純 `str`，驗證非空、無 NUL、具絕對錨點且合法 UTF-8；對原始與 `_resolve_canonical_host_path` 解析後路徑雙重驗證區段合法性（並檢核尾隨斜線目標必為目錄），最後寫入 `comparison_key`。回傳保證與拋錯條件：違反任一條件時拋出 `ValueError`；成功時完成凍結欄位綁定。"""
        if type(raw) is _TrustedCanonicalHostPath:
            cand_str = os.fspath(raw)
            object.__setattr__(self, "path", Path(cand_str))
            object.__setattr__(self, "comparison_key", cand_str)
            return
        if isinstance(raw, (bytes, bytearray, Enum)) or (isinstance(raw, str) and type(raw) is not str):
            raise ValueError(f"HostPath requires a plain str or PathLike[str], got {raw!r}")
        try:
            raw_str = os.fspath(raw)
        except TypeError as exc:
            raise ValueError(f"HostPath requires a plain str or PathLike[str], got {raw!r}") from exc
        resolved, norm_key = _validate_and_canonicalize_host_path_str(raw_str)
        object.__setattr__(self, "path", resolved)
        object.__setattr__(self, "comparison_key", norm_key)

    def join(self, *parts: str) -> HostPath:
        """輸入前提：`self` 為合法 `HostPath`；`parts` 為零或多個相對路徑字串區段（禁止空字串、絕對路徑、磁碟機錨點、`:`、`..` 或 `.`）。核心轉換／檢查：若 `parts` 為空回傳 `self`；否則逐段以 `require_pure_str` 與 `is_valid_relative_segment` 驗證，保留最末參數尾隨分隔符語意後拼接並建構新 `HostPath`。回傳保證與拋錯條件：任一區段非法或尾隨斜線指向現存檔案時拋出 `ValueError`；成功時回傳新 `HostPath`。"""
        if not parts:
            return self
        if not IS_WINDOWS:
            base_str = self.comparison_key
            if not os.path.islink(base_str):
                cur_str = base_str
                fast_ok = True
                for part in parts:
                    if (
                        type(part) is str
                        and part
                        and "/" not in part
                        and "\\" not in part
                        and ":" not in part
                        and "\x00" not in part
                        and is_valid_relative_segment(part)
                    ):
                        cur_str = f"/{part}" if cur_str == "/" else f"{cur_str}/{part}"
                        if os.path.islink(cur_str):
                            fast_ok = False
                            break
                    else:
                        fast_ok = False
                        break
                if fast_ok:
                    return HostPath(_TrustedCanonicalHostPath(cur_str))
        seps = "/\\" if IS_WINDOWS else "/"
        cleaned: list[str] = []
        for idx, part in enumerate(parts):
            require_pure_str(part, "HostPath.join part")
            cand_p = Path(part)
            if not part or "\x00" in part or ":" in part or cand_p.is_absolute() or bool(cand_p.anchor):
                raise ValueError(f"HostPath.join requires relative non-traversing segments, got {part!r}")
            sub_segs = [s for s in re.split(r"[\\/]+", part) if s]
            if not sub_segs or any(not is_valid_relative_segment(s) for s in sub_segs):
                raise ValueError(f"HostPath.join requires relative non-traversing segments, got {part!r}")
            trailing = os.sep if (idx == len(parts) - 1 and part.endswith(tuple(seps))) else ""
            cleaned.append(os.sep.join(sub_segs) + trailing)
        base = str(self.path).rstrip(seps) or str(self.path)
        prefix = base if base.endswith(tuple(seps)) else f"{base}{os.sep}"
        return HostPath(prefix + os.sep.join(cleaned))

    def resolve_caller_relative(self, target: str | os.PathLike[str]) -> HostPath:
        """輸入前提：`self` 為基準目錄 `HostPath`；`target` 為相對或絕對 `str | os.PathLike[str]`。核心轉換／檢查：絕對路徑於 Windows 額外攔截從本機磁碟跳轉至未授權 UNC 路徑後建構 `HostPath`；相對路徑拒絕磁碟機前綴與 `:`，允許 `.` 與 `..` 同時驗證一般區段合法性，拼接於 `self` 後正規化解析。回傳保證與拋錯條件：型別非法、空路徑、本機跳 UNC 或區段非法時拋出 `ValueError`；成功時回傳 `HostPath`。"""
        if isinstance(target, (bytes, bytearray, Enum)) or (isinstance(target, str) and type(target) is not str):
            raise ValueError(f"resolve_caller_relative requires plain str or PathLike[str], got {target!r}")
        try:
            raw_t = os.fspath(target)
        except TypeError as exc:
            raise ValueError(f"resolve_caller_relative requires plain str or PathLike[str], got {target!r}") from exc
        require_pure_str(raw_t, "resolve_caller_relative target")
        if not raw_t or "\x00" in raw_t:
            raise ValueError(f"resolve_caller_relative requires non-empty path: {target!r}")
        cand = Path(raw_t)
        if cand.is_absolute():
            if IS_WINDOWS and _has_unc_slash_prefix(raw_t):
                if _extract_unc_share_pair(raw_t) != _extract_unc_share_pair(str(self.path)):
                    raise ValueError(f"Uncovered UNC network target forbidden from HostPath: {target!r}")
            return HostPath(raw_t)
        if bool(cand.anchor) or raw_t.startswith(("/", "\\")) or ":" in raw_t:
            raise ValueError(f"Anchor-relative or stream path forbidden in resolve_caller_relative: {target!r}")
        raw_segs = [s for s in re.split(r"[\\/]+", raw_t) if s]
        if not raw_segs:
            raise ValueError(f"resolve_caller_relative requires non-empty relative segments: {target!r}")
        for seg in raw_segs:
            if seg not in (".", ".."):
                validate_relative_segment(seg, label="resolve_caller_relative segment")
        trailing = os.sep if raw_t.endswith(("/", "\\")) else ""
        norm_rel = os.sep.join(raw_segs) + trailing
        seps = "/\\" if IS_WINDOWS else "/"
        base = str(self.path).rstrip(seps) or str(self.path)
        prefix = base if base.endswith(tuple(seps)) else f"{base}{os.sep}"
        return HostPath(f"{prefix}{norm_rel}")

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `HostPath` 實例。核心轉換／檢查：將 `self.path` 轉為作業系統原生路徑字串。回傳保證與拋錯條件：永不拋錯；回傳合法 UTF-8 之絕對路徑 `str`。"""
        return str(self.path)

    def __eq__(self, other: object) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換／檢查：非 `HostPath` 回傳 `NotImplemented`，否則比對雙方經 `os.path.normcase` 正規化之 `comparison_key`。回傳保證與拋錯條件：永不拋錯，於 Windows 大小寫不敏感、於 POSIX 大小寫敏感判定相等。"""
        if not isinstance(other, HostPath):
            return NotImplemented
        return self.comparison_key == other.comparison_key

    def __hash__(self) -> int:
        """輸入前提：`self` 為合法 `HostPath`。核心轉換：直接計算 `hash(self.comparison_key)` 以維持與 `__eq__` 嚴格一致之雜湊契約。回傳保證與拋錯條件：永不拋錯，回傳 `int`。"""
        return hash(self.comparison_key)


# 四段式語義化版本 SemVer4 與逗號交集版本約束 VersionConstraint 解析引擎
def _compare_prerelease_tags(left_pre: str, right_pre: str) -> int:
    """輸入前提：`left_pre` 與 `right_pre` 為非空預發布標籤純 `str`。核心轉換：依點號切分並逐段按 SemVer 規則比較（純數字區段按整數值比較且優先序低於英數區段，前綴相同時段數較多者較大）。回傳保證與拋錯條件：回傳 `-1`、`0` 或 `1`，不拋出例外。"""
    if left_pre == right_pre:
        return 0
    left_parts = left_pre.split(".")
    right_parts = right_pre.split(".")
    for left_tok, right_tok in zip(left_parts, right_parts):
        if left_tok == right_tok:
            continue
        left_num = left_tok.isdigit()
        right_num = right_tok.isdigit()
        if left_num and right_num:
            left_i = int(left_tok)
            right_i = int(right_tok)
            if left_i != right_i:
                return 1 if left_i > right_i else -1
            continue
        if left_num and not right_num:
            return -1
        if not left_num and right_num:
            return 1
        return 1 if left_tok > right_tok else -1
    if len(left_parts) == len(right_parts):
        return 0
    return 1 if len(left_parts) > len(right_parts) else -1


@dataclass(frozen=True, slots=True)
class SemVer4:
    """四段式語義化版本不可變值物件（支援 `major.minor.patch[.revision][-prerelease]` 與開發態 `major.minor.patch.build`）。Post-init Invariants：四段整數皆為 `[0, INT64_MAX]` 純 `int`；`is_build=True` 時強制 `revision == 0` 且無 `prerelease`，非空 `prerelease` 符合無前導零數字區段之 SemVer 規範。"""

    major: int
    minor: int
    patch: int
    revision: int = 0
    is_build: bool = False
    prerelease: str = ""

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證四段非負 int64 純整數、`is_build` 純布林與 `prerelease` 格式（阻擋 `is_build` 混用非零 `revision` 或 `prerelease`，並拒絕數字預發布區段含前導零）。回傳保證與拋錯條件：通過回傳 `None`；違反任一規則拋出 `ValueError`。"""
        require_pure_int(self.major, "SemVer4.major", min_val=0, max_val=INT64_MAX)
        require_pure_int(self.minor, "SemVer4.minor", min_val=0, max_val=INT64_MAX)
        require_pure_int(self.patch, "SemVer4.patch", min_val=0, max_val=INT64_MAX)
        require_pure_int(self.revision, "SemVer4.revision", min_val=0, max_val=INT64_MAX)
        require_pure_bool(self.is_build, "SemVer4.is_build")
        require_pure_str(self.prerelease, "SemVer4.prerelease")
        if self.is_build and self.revision != 0:
            raise ValueError("SemVer4 with is_build=True requires revision=0.")
        if self.is_build and self.prerelease:
            raise ValueError("SemVer4 with is_build=True cannot carry a prerelease tag.")
        if self.prerelease:
            if _PRERELEASE_RE.fullmatch(self.prerelease) is None:
                raise ValueError(f"Invalid SemVer4 prerelease tag: {self.prerelease!r}")
            if any(seg.isdigit() and len(seg) > 1 and seg.startswith("0") for seg in self.prerelease.split(".")):
                raise ValueError(f"Leading zero forbidden in numeric SemVer4 prerelease identifier: {self.prerelease!r}")

    @classmethod
    def parse(cls, raw: str) -> SemVer4:
        """輸入前提：`raw` 為非空純 `str` 版本字串（允許首尾空白與前導 `v`/`V`）。核心轉換：以 `_SEMVER4_RE` 解析三段或四段版號、`.build` 開發標記與 `-prerelease` 標籤並建構 `SemVer4`。回傳保證與拋錯條件：回傳合法 `SemVer4`；語法或區間非法時拋出 `ValueError`。"""
        require_pure_str(raw, "SemVer4", non_empty=True)
        cleaned = raw.strip()
        m = _SEMVER4_RE.fullmatch(cleaned)
        if m is None:
            raise ValueError(f"Invalid SemVer4 string: {raw!r}")
        major = int(m.group("major"))
        minor = int(m.group("minor"))
        patch = int(m.group("patch"))
        raw_rev = m.group("rev")
        prerelease = m.group("pre") or ""
        if raw_rev == "build":
            return cls(major=major, minor=minor, patch=patch, revision=0, is_build=True, prerelease=prerelease)
        revision = int(raw_rev) if raw_rev is not None else 0
        return cls(major=major, minor=minor, patch=patch, revision=revision, is_build=False, prerelease=prerelease)

    def triple(self) -> tuple[int, ...]:
        """輸入前提：`self` 為合法 `SemVer4`。核心轉換：提取前三段主次修訂版號組裝為三元組。回傳保證與拋錯條件：永不拋錯，回傳 `(major, minor, patch)`。"""
        return (self.major, self.minor, self.patch)

    def compare_precedence(self, other: SemVer4) -> int:
        """輸入前提：`other` 必須為 `SemVer4` 實例。核心轉換：依序比較 `(major, minor, patch)`、正式版高於 `.build`、`revision` 大小、正式版高於預發布版，最後委派 `_compare_prerelease_tags`。回傳保證與拋錯條件：回傳 `-1`、`0` 或 `1`；`other` 非 `SemVer4` 時拋出 `ValueError`。"""
        if not isinstance(other, SemVer4):
            raise ValueError(f"SemVer4.compare_precedence requires SemVer4, got {other!r}")
        self_trip = (self.major, self.minor, self.patch)
        other_trip = (other.major, other.minor, other.patch)
        if self_trip > other_trip:
            return 1
        if self_trip < other_trip:
            return -1
        if not self.is_build and other.is_build:
            return 1
        if self.is_build and not other.is_build:
            return -1
        if self.revision > other.revision:
            return 1
        if self.revision < other.revision:
            return -1
        if not self.prerelease and other.prerelease:
            return 1
        if self.prerelease and not other.prerelease:
            return -1
        if self.prerelease and other.prerelease:
            pre_cmp = _compare_prerelease_tags(self.prerelease, other.prerelease)
            if pre_cmp != 0:
                return pre_cmp
        return 0

    def __lt__(self, other: SemVer4) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換：非 `SemVer4` 回傳 `NotImplemented`，否則回傳 `self.compare_precedence(other) < 0`。回傳保證與拋錯條件：永不拋錯。"""
        if not isinstance(other, SemVer4):
            return NotImplemented
        return self.compare_precedence(other) < 0

    def __le__(self, other: SemVer4) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換：非 `SemVer4` 回傳 `NotImplemented`，否則回傳 `self.compare_precedence(other) <= 0`。回傳保證與拋錯條件：永不拋錯。"""
        if not isinstance(other, SemVer4):
            return NotImplemented
        return self.compare_precedence(other) <= 0

    def __gt__(self, other: SemVer4) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換：非 `SemVer4` 回傳 `NotImplemented`，否則回傳 `self.compare_precedence(other) > 0`。回傳保證與拋錯條件：永不拋錯。"""
        if not isinstance(other, SemVer4):
            return NotImplemented
        return self.compare_precedence(other) > 0

    def __ge__(self, other: SemVer4) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換：非 `SemVer4` 回傳 `NotImplemented`，否則回傳 `self.compare_precedence(other) >= 0`。回傳保證與拋錯條件：永不拋錯。"""
        if not isinstance(other, SemVer4):
            return NotImplemented
        return self.compare_precedence(other) >= 0

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `SemVer4`。核心轉換：格式化為正規字串（`.build` 輸出四段 `.build`；預發布且 `revision == 0` 省略第四段；一般正式版固定輸出四段）。回傳保證與拋錯條件：永不拋錯，回傳純 `str`。"""
        if self.is_build:
            return f"{self.major}.{self.minor}.{self.patch}.build"
        if self.prerelease:
            rev_part = f".{self.revision}" if self.revision != 0 else ""
            return f"{self.major}.{self.minor}.{self.patch}{rev_part}-{self.prerelease}"
        return f"{self.major}.{self.minor}.{self.patch}.{self.revision}"


@dataclass(frozen=True, slots=True)
class _FndConstraintClause:
    """單一版本約束子句之內部已解析結構（承載正規化比較運算子、萬用字元前綴或目標 `SemVer4` 及是否顯式指定第四段）。Post-init Invariants：實例凍結不可變，僅由 `_parse_single_constraint_clause` 產生。"""
    op: str
    wildcard_prefix: Optional[tuple[int, ...]] = None
    target: Optional[SemVer4] = None
    explicit_fourth: bool = False


def _parse_single_constraint_clause(raw_clause: str) -> _FndConstraintClause:
    """輸入前提：`raw_clause` 為逗號切分後之單一版本約束純 `str`。核心轉換／檢查：正規化前導運算子（`=` 轉 `==`、`^` 轉 `^=`），分別解析全萬用 `*`、`build` 相等比對、`X.Y.*` 前綴萬用或標準 `SemVer4` 目標與第四段顯式旗標。回傳保證與拋錯條件：回傳 `_FndConstraintClause`；語法或運算子組合非法時拋出 `ValueError`。"""
    clause = raw_clause.strip()
    if not clause:
        raise ValueError("Empty VersionConstraint clause.")
    if clause == "*":
        return _FndConstraintClause(op="*")
    op = "=="
    target_text = clause
    for cand_op in _CONSTRAINT_OPS:
        if clause.startswith(cand_op):
            op = "==" if cand_op == "=" else ("^=" if cand_op == "^" else cand_op)
            target_text = clause[len(cand_op) :].strip()
            break
    if not target_text:
        raise ValueError(f"Missing target version in VersionConstraint clause: {raw_clause!r}")
    if target_text == "*":
        if op == "==":
            return _FndConstraintClause(op="*")
        raise ValueError(f"Wildcard '*' cannot combine with operator {op!r}: {raw_clause!r}")
    if target_text == "build":
        if op in ("==", "!="):
            return _FndConstraintClause(op="build_eq" if op == "==" else "build_ne")
        raise ValueError(f"Tag 'build' only supports equality operators, got {raw_clause!r}")
    if target_text.endswith(".*"):
        if op not in ("==", "!="):
            raise ValueError(f"Wildcard prefix {target_text!r} only supports == or !=, got {raw_clause!r}")
        raw_segs = target_text[:-2].lstrip("vV").split(".")
        if not (1 <= len(raw_segs) <= 3) or any(_NON_NEG_INT_SEG_RE.fullmatch(s) is None for s in raw_segs):
            raise ValueError(f"Invalid wildcard prefix in VersionConstraint: {raw_clause!r}")
        prefix_ints = tuple(int(s) for s in raw_segs)
        return _FndConstraintClause(op="wild_eq" if op == "==" else "wild_ne", wildcard_prefix=prefix_ints)
    parsed_ver = SemVer4.parse(target_text)
    core_part = target_text.lstrip("vV").partition("-")[0]
    has_fourth = core_part.count(".") >= 3
    return _FndConstraintClause(op=op, target=parsed_ver, explicit_fourth=has_fourth)


def _eval_constraint_clause(clause: _FndConstraintClause, ver: SemVer4) -> bool:
    """輸入前提：`clause` 為合法 `_FndConstraintClause`，`ver` 為待測 `SemVer4`。核心轉換：執行萬用字元、`build` 標記、三段式家族匹配（不含預發布與 `.build`）、預發布 `<` 邊界排除或同 `major` 相容（`~=`/`^=`）判定。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    if clause.op == "*":
        return True
    if clause.op == "build_eq":
        return ver.is_build
    if clause.op == "build_ne":
        return not ver.is_build
    if clause.op in ("wild_eq", "wild_ne"):
        prefix = require_non_none(clause.wildcard_prefix)
        matched = (not ver.prerelease) and (not ver.is_build) and ver.triple()[: len(prefix)] == prefix
        return matched if clause.op == "wild_eq" else (not matched)
    target = require_non_none(clause.target)
    is_three_seg = (not clause.explicit_fourth) and (not target.prerelease) and (not target.is_build)
    in_three_family = is_three_seg and (not ver.prerelease) and (not ver.is_build) and ver.triple() == target.triple()
    if clause.op == "==":
        return in_three_family if is_three_seg else (ver.compare_precedence(target) == 0)
    if clause.op == "!=":
        return (not in_three_family) if is_three_seg else (ver.compare_precedence(target) != 0)
    if clause.op == ">":
        return ((not in_three_family) and ver.compare_precedence(target) > 0) if is_three_seg else (ver.compare_precedence(target) > 0)
    if clause.op == ">=":
        return ver.compare_precedence(target) >= 0
    if clause.op == "<":
        if (not target.prerelease) and (not target.is_build) and (ver.prerelease or ver.is_build):
            return (*ver.triple(), ver.revision) < (*target.triple(), target.revision)
        return ver.compare_precedence(target) < 0
    if clause.op == "<=":
        return (in_three_family or ver.compare_precedence(target) <= 0) if is_three_seg else (ver.compare_precedence(target) <= 0)
    if clause.op in ("~=", "^="):
        return ver.compare_precedence(target) >= 0 and ver.major == target.major
    return False


@dataclass(frozen=True, slots=True)
class VersionConstraint:
    """支援多子句逗號交集（AND）之依賴版本約束不可變值物件。Post-init Invariants：`raw` 為已去除首尾空白之非空純 `str`，且預解析子句快取於私有 `_clauses` 元組免除後續重複正則解析。"""

    raw: str
    _clauses: tuple[_FndConstraintClause, ...] = field(default=(), init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證 `self.raw` 為非空純 `str`，切分逗號子句拒絕空白空項，將 `_parse_single_constraint_clause` 解析結果快取至 `_clauses` 並寫回 `cleaned`。回傳保證與拋錯條件：通過回傳 `None`；任一子句非法時拋出 `ValueError`。"""
        require_pure_str(self.raw, "VersionConstraint", non_empty=True)
        cleaned = self.raw.strip()
        parts = [p.strip() for p in cleaned.split(",")]
        if not parts or any(not p for p in parts):
            raise ValueError(f"Invalid VersionConstraint: {self.raw!r}")
        clauses = tuple(_parse_single_constraint_clause(part) for part in parts)
        object.__setattr__(self, "raw", cleaned)
        object.__setattr__(self, "_clauses", clauses)

    @classmethod
    def parse(cls, raw: str) -> VersionConstraint:
        """輸入前提：`raw` 為版本約束字串。核心轉換：直接委派建構子 `cls(raw=raw)` 執行正規化與語法校驗。回傳保證與拋錯條件：回傳 `VersionConstraint`；非法輸入拋出 `ValueError`。"""
        return cls(raw=raw)

    @classmethod
    def compatible_same_major(cls, ver: SemVer4) -> VersionConstraint:
        """輸入前提：`ver` 必須為 `SemVer4` 實例。核心轉換：建立同主版號相容約束 `^{ver}`。回傳保證與拋錯條件：回傳 `VersionConstraint`；`ver` 非 `SemVer4` 時拋出 `ValueError`。"""
        if not isinstance(ver, SemVer4):
            raise ValueError(f"compatible_same_major requires SemVer4, got {ver!r}")
        return cls(raw=f"^{ver}")

    def satisfies(self, ver: SemVer4) -> bool:
        """輸入前提：`ver` 必須為 `SemVer4` 實例。核心轉換：直接走訪建構期預解析快取之 `self._clauses` 評估所有約束子句是否同時對 `ver` 成立。回傳保證與拋錯條件：全部滿足回傳 `True`，否則回傳 `False`；`ver` 非 `SemVer4` 時拋出 `ValueError`。"""
        if not isinstance(ver, SemVer4):
            raise ValueError(f"VersionConstraint.satisfies requires SemVer4, got {ver!r}")
        return all(_eval_constraint_clause(cl, ver) for cl in self._clauses)

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `VersionConstraint`。核心轉換：回傳已去空白之原始約束字串 `self.raw`。回傳保證與拋錯條件：永不拋錯。"""
        return self.raw


# 語義化 URI、邏輯檔案空間識別符、快照世代與環境雜湊值物件
def _normalize_semantic_rel_path(raw_rel: str, *, allow_leading_at: bool) -> str:
    """輸入前提：`raw_rel` 為純 `str`，`allow_leading_at` 控制是否允許首段為模組佔位符 `'@'`。核心轉換／檢查：拒絕控制字元，統一反斜線為 `'/'` 並折疊重複斜線，逐段驗證安全相對名稱（阻擋 `.`、`..`、`:` 與保留裝置名）。回傳保證與拋錯條件：回傳正規化 POSIX 相對路徑字串（根路徑為 `''`）；違規時拋出 `ValueError`。"""
    require_pure_str(raw_rel, "SemanticUri.rel_path")
    if _CTRL_CHAR_RE.search(raw_rel) is not None:
        raise ValueError(f"Control characters forbidden in SemanticUri path: {raw_rel!r}")
    norm_slashes = raw_rel.replace("\\", "/") if "\\" in raw_rel else raw_rel
    parts = [seg for seg in norm_slashes.split("/") if seg]
    for idx, seg in enumerate(parts):
        if seg == "@":
            if idx == 0 and allow_leading_at:
                continue
            raise ValueError(f"Module placeholder '@' is only allowed as the first path segment: {raw_rel!r}")
        if not is_valid_relative_segment(seg):
            raise ValueError(f"Invalid SemanticUri segment: {seg!r}")
    return "/".join(parts)


@dataclass(frozen=True, slots=True)
class SemanticUri:
    """強制顯式 `<scheme>://` 且杜絕路徑穿越之語義化 URI 不可變值物件。Post-init Invariants：`scheme` 為小寫正規格式，`rel_path` 為無前導／尾隨斜線之正規 POSIX 相對路徑（僅首段允許為 `'@'` 模組佔位符）。"""

    scheme: str
    rel_path: str = ""

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證 `scheme` 轉小寫後匹配 `_URI_SCHEME_RE`，並以 `_normalize_semantic_rel_path` 正規化 `rel_path`（僅於值有變更時寫回）。回傳保證與拋錯條件：通過回傳 `None`；`scheme` 或路徑區段非法時拋出 `ValueError`。"""
        require_pure_str(self.scheme, "SemanticUri.scheme", non_empty=True)
        clean_scheme = self.scheme if self.scheme.islower() and self.scheme == self.scheme.strip() else self.scheme.strip().lower()
        if _URI_SCHEME_RE.fullmatch(clean_scheme) is None:
            raise ValueError(f"Invalid SemanticUri scheme: {self.scheme!r}")
        clean_rel = _normalize_semantic_rel_path(self.rel_path, allow_leading_at=True)
        if clean_scheme != self.scheme:
            object.__setattr__(self, "scheme", clean_scheme)
        if clean_rel != self.rel_path:
            object.__setattr__(self, "rel_path", clean_rel)

    @classmethod
    def parse(cls, raw: str) -> SemanticUri:
        """輸入前提：`raw` 為非空純 `str` 且必須包含顯式 `'://'`。核心轉換：切分 `scheme`（禁止含空白）與 `rel_path` 並建構 `SemanticUri`。回傳保證與拋錯條件：回傳 `SemanticUri`；缺少 `'://'` 或格式非法時拋出 `ValueError`。"""
        require_pure_str(raw, "SemanticUri", non_empty=True)
        if "://" not in raw:
            raise ValueError(f"SemanticUri requires explicit '<scheme>://': {raw!r}")
        scheme_part, rel_part = raw.split("://", 1)
        if not scheme_part or scheme_part != scheme_part.strip():
            raise ValueError(f"Invalid SemanticUri scheme in {raw!r}")
        return cls(scheme=scheme_part, rel_path=rel_part)

    @property
    def uses_module_placeholder(self) -> bool:
        """輸入前提：唯讀屬性。核心轉換：檢查 `self.rel_path` 是否為 `'@'` 或以 `'@/'` 開頭。回傳保證與拋錯條件：回傳純 `bool`，永不拋錯。"""
        return self.rel_path == "@" or self.rel_path.startswith("@/")

    @property
    def name(self) -> str:
        """輸入前提：唯讀屬性。核心轉換：回傳 `rel_path` 最末端區段名稱（空路徑回傳 `''`）。回傳保證與拋錯條件：回傳純 `str`，永不拋錯。"""
        if not self.rel_path:
            return ""
        return PurePosixPath(self.rel_path).name

    @property
    def suffix(self) -> str:
        """輸入前提：唯讀屬性。核心轉換：回傳末端區段副檔名（空路徑或單獨 `'@'` 回傳 `''`）。回傳保證與拋錯條件：回傳純 `str`，永不拋錯。"""
        if not self.rel_path or self.rel_path == "@":
            return ""
        return PurePosixPath(self.rel_path).suffix

    @property
    def parent(self) -> Optional[SemanticUri]:
        """輸入前提：唯讀屬性。核心轉換：若已位於 `scheme://` 根部則回傳 `None`，否則剝除最末段回傳父層 `SemanticUri`。回傳保證與拋錯條件：回傳 `Optional[SemanticUri]`，永不拋錯。"""
        if not self.rel_path:
            return None
        if "/" not in self.rel_path:
            return SemanticUri(scheme=self.scheme, rel_path="")
        parent_rel = self.rel_path.rsplit("/", 1)[0]
        return SemanticUri(scheme=self.scheme, rel_path=parent_rel)

    def bind_module(self, module_id: ModuleId) -> SemanticUri:
        """輸入前提：`module_id` 必須為 `ModuleId` 實例。核心轉換：若首段含 `'@'` 佔位符則替換為 `module_id.value` 並回傳新 `SemanticUri`，否則原樣回傳 `self`。回傳保證與拋錯條件：回傳已綁定之 `SemanticUri`；`module_id` 非 `ModuleId` 時拋出 `ValueError`。"""
        if not isinstance(module_id, ModuleId):
            raise ValueError(f"SemanticUri.bind_module requires ModuleId, got {module_id!r}")
        if not self.uses_module_placeholder:
            return self
        if self.rel_path == "@":
            return SemanticUri(scheme=self.scheme, rel_path=module_id.value)
        return SemanticUri(scheme=self.scheme, rel_path=f"{module_id.value}/{self.rel_path[2:]}")

    def join(self, *parts: str) -> SemanticUri:
        """輸入前提：`*parts` 為零或多個非空純 `str` 相對子路徑。核心轉換／檢查：拒絕前導斜線與空區段，複用 `_normalize_semantic_rel_path` 驗證新增子路徑（僅當前綴為空且為首參數首段時允許 `'@'`）後組裝新 `SemanticUri`。回傳保證與拋錯條件：回傳拼接後 `SemanticUri`；任一區段非法時拋出 `ValueError`。"""
        if not parts:
            return self
        joined_segs: list[str] = [self.rel_path] if self.rel_path else []
        for idx, part in enumerate(parts):
            require_pure_str(part, "SemanticUri.join part", non_empty=True)
            if part.startswith(("/", "\\")):
                raise ValueError(f"Invalid SemanticUri.join segment: {part!r}")
            norm_part = _normalize_semantic_rel_path(part, allow_leading_at=(not joined_segs and idx == 0))
            if not norm_part:
                raise ValueError(f"Empty SemanticUri.join segment: {part!r}")
            joined_segs.append(norm_part)
        return SemanticUri(scheme=self.scheme, rel_path="/".join(joined_segs))

    def __truediv__(self, part: str) -> SemanticUri:
        """輸入前提：`part` 為單一相對路徑純 `str`。核心轉換：語法糖直接委派 `self.join(part)`。回傳保證與拋錯條件：回傳新 `SemanticUri`；區段非法拋出 `ValueError`。"""
        return self.join(part)

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `SemanticUri`。核心轉換：格式化為 `'{scheme}://{rel_path}'`。回傳保證與拋錯條件：永不拋錯，回傳純 `str`。"""
        return f"{self.scheme}://{self.rel_path}"


@dataclass(frozen=True, slots=True)
class SpaceId:
    """邏輯檔案空間識別符不可變值物件（具名空間 `'<owner>/<name>'` 或 `owner=''` 之合成聯集空間 `'/<name>'`）。Post-init Invariants：`name` 必符合 `_MODULE_ID_RE`，`owner` 為 `''` 或符合 `_MODULE_ID_RE`。"""

    owner: str
    name: str

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證 `owner`（禁止純空白字串）與 `name` 純型別及 `_MODULE_ID_RE` 語法後去除首尾空白寫回。回傳保證與拋錯條件：通過回傳 `None`；格式不符拋出 `ValueError`。"""
        require_pure_str(self.owner, "SpaceId.owner")
        require_pure_str(self.name, "SpaceId.name", non_empty=True)
        clean_owner = self.owner.strip()
        if self.owner and not clean_owner:
            raise ValueError(f"SpaceId.owner cannot be whitespace-only: {self.owner!r}")
        if clean_owner and _MODULE_ID_RE.fullmatch(clean_owner) is None:
            raise ValueError(f"Invalid SpaceId.owner: {self.owner!r}")
        clean_name = self.name.strip()
        if not clean_name or _MODULE_ID_RE.fullmatch(clean_name) is None:
            raise ValueError(f"Invalid SpaceId.name: {self.name!r}")
        object.__setattr__(self, "owner", clean_owner)
        object.__setattr__(self, "name", clean_name)

    @classmethod
    def parse(cls, raw: str) -> SpaceId:
        """輸入前提：`raw` 為非空純 `str`，格式須為 `'<owner>/<name>'` 或 `'/<name>'`（恰含一個 `'/'`）。核心轉換：切分擁有者與空間名並建構 `SpaceId`。回傳保證與拋錯條件：回傳 `SpaceId`；斜線數量或名稱不合法時拋出 `ValueError`。"""
        require_pure_str(raw, "SpaceId", non_empty=True)
        cleaned = raw.strip()
        if "/" not in cleaned:
            raise ValueError(f"Invalid SpaceId (expected '<owner>/<name>' or '/<name>'): {raw!r}")
        owner_part, name_part = cleaned.split("/", 1)
        if "/" in name_part or not name_part:
            raise ValueError(f"Invalid SpaceId format: {raw!r}")
        return cls(owner=owner_part, name=name_part)

    @property
    def is_synthetic(self) -> bool:
        """輸入前提：唯讀屬性。核心轉換：判定 `self.owner == ''` 是否成立（代表跨模組合成空間）。回傳保證與拋錯條件：回傳純 `bool`，永不拋錯。"""
        return self.owner == ""

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `SpaceId`。核心轉換：合成空間輸出 `'/{name}'`，具名空間輸出 `'{owner}/{name}'`。回傳保證與拋錯條件：永不拋錯，回傳純 `str`。"""
        return f"/{self.name}" if not self.owner else f"{self.owner}/{self.name}"


class _TrustedSpacePath:
    """內部已驗證正規 POSIX 空間相對路徑載體，專供掃描與受信任路徑免重複逐段正則校驗。"""

    __slots__ = ("raw",)

    def __init__(self, raw: str) -> None:
        """封裝已驗 POSIX 空間相對路徑字串。"""
        self.raw = raw


@dataclass(frozen=True, slots=True)
class SpacePath:
    """邏輯空間內部無前導／尾隨斜線且無穿越區段之正規 POSIX 相對路徑值物件。Post-init Invariants：`rel_path` 為非空 `'/'` 分隔字串，且每一段皆通過 `validate_relative_segment` 雙平台檔名安全驗證。"""

    rel_path: str

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：拒絕前導或尾隨斜線、轉換反斜線為 `'/'`、拒絕空區段並逐段執行 `validate_relative_segment` 後寫回。回傳保證與拋錯條件：通過回傳 `None`；含斜線邊界、空段或非法區段時拋出 `ValueError`。"""
        if type(self.rel_path) is _TrustedSpacePath:
            object.__setattr__(self, "rel_path", self.rel_path.raw)
            return
        require_pure_str(self.rel_path, "SpacePath.rel_path", non_empty=True)
        if self.rel_path.startswith(("/", "\\")) or self.rel_path.endswith(("/", "\\")):
            raise ValueError(f"SpacePath forbids leading or trailing slashes: {self.rel_path!r}")
        norm = self.rel_path.replace("\\", "/") if "\\" in self.rel_path else self.rel_path
        segs = norm.split("/")
        if not segs or any(not s for s in segs):
            raise ValueError(f"SpacePath forbids empty segments: {self.rel_path!r}")
        for seg in segs:
            if not is_valid_relative_segment(seg):
                raise ValueError(f"Invalid SpacePath segment: {seg!r}")
        if norm != self.rel_path:
            object.__setattr__(self, "rel_path", norm)

    @classmethod
    def parse(cls, raw: str) -> SpacePath:
        """輸入前提：`raw` 為相對路徑字串。核心轉換：直接委派 `cls(rel_path=raw)` 建構。回傳保證與拋錯條件：回傳 `SpacePath`；非法路徑拋出 `ValueError`。"""
        return cls(rel_path=raw)

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `SpacePath`。核心轉換：直接回傳 `self.rel_path`。回傳保證與拋錯條件：永不拋錯，回傳純 `str`。"""
        return self.rel_path


def make_trusted_host_path(raw: str) -> HostPath:
    """內部快速建構已核驗規範化之 POSIX HostPath。"""
    return HostPath(_TrustedCanonicalHostPath(raw))


def make_trusted_space_path(norm: str) -> SpacePath:
    """內部快速建構已逐段驗證之正規 POSIX SpacePath。"""
    trusted: object = _TrustedSpacePath(norm)
    return SpacePath(rel_path=trusted)


@dataclass(frozen=True, slots=True)
class SnapshotGen:
    """單調非遞減之非負整數快照世代編號不可變值物件。Post-init Invariants：`value` 保證為 `[0, INT64_MAX]` 範圍內之精確純 `int`（排除 `bool`）。"""

    value: int

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：呼叫 `require_pure_int` 驗證 `0 <= self.value <= INT64_MAX`。回傳保證與拋錯條件：通過回傳 `None`；負數、溢位或非純 `int` 拋出 `ValueError`。"""
        require_pure_int(self.value, "SnapshotGen.value", min_val=0, max_val=INT64_MAX)

    def next(self) -> SnapshotGen:
        """輸入前提：`self` 為合法 `SnapshotGen`。核心轉換：建構並回傳世代值加 1 之新 `SnapshotGen`。回傳保證與拋錯條件：回傳下一世代 `SnapshotGen`；超過 `INT64_MAX` 時拋出 `ValueError`。"""
        return SnapshotGen(self.value + 1)

    def __lt__(self, other: SnapshotGen) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換：非 `SnapshotGen` 回傳 `NotImplemented`，否則比較 `self.value < other.value`。回傳保證與拋錯條件：永不拋錯。"""
        if not isinstance(other, SnapshotGen):
            return NotImplemented
        return self.value < other.value

    def __le__(self, other: SnapshotGen) -> bool:
        """輸入前提：`other` 為任意物件。核心轉換：非 `SnapshotGen` 回傳 `NotImplemented`，否則比較 `self.value <= other.value`。回傳保證與拋錯條件：永不拋錯。"""
        if not isinstance(other, SnapshotGen):
            return NotImplemented
        return self.value <= other.value


@dataclass(frozen=True, slots=True)
class EnvHash:
    """不可變虛擬環境內容雜湊識別符值物件（16 至 64 位小寫十六進位字串）。Post-init Invariants：`value` 為已 `strip()` 且嚴格匹配 `^[0-9a-f]{16,64}$` 之純 ASCII `str`。"""

    value: str

    def __post_init__(self) -> None:
        """輸入前提：由 `@dataclass` 建構後自動觸發。核心轉換／檢查：驗證非空純 `str`、去除空白並檢核 16..64 位小寫 hex 格式後寫回。回傳保證與拋錯條件：通過回傳 `None`；長度或字元不符時拋出 `ValueError`。"""
        require_pure_str(self.value, "EnvHash.value", non_empty=True)
        cleaned = self.value.strip()
        if _ENV_HASH_RE.fullmatch(cleaned) is None:
            raise ValueError(f"EnvHash requires 16..64 lowercase hex characters, got {self.value!r}")
        object.__setattr__(self, "value", cleaned)

    def short(self, length: int = 16) -> str:
        """輸入前提：`length` 為 `[1, 64]` 範圍內且不超過 `len(self.value)` 之純 `int`（預設 `16`）。核心轉換：截取前 `length` 位十六進位前綴供目錄命名使用。回傳保證與拋錯條件：回傳前綴純 `str`；型別錯誤或長度越界時拋出 `ValueError`。"""
        require_pure_int(length, "EnvHash.short length", min_val=1, max_val=64)
        if length > len(self.value):
            raise ValueError(f"Requested short length {length} exceeds EnvHash length {len(self.value)}.")
        return self.value[:length]

    def __str__(self) -> str:
        """輸入前提：`self` 為合法 `EnvHash`。核心轉換：回傳完整雜湊字串 `self.value`。回傳保證與拋錯條件：永不拋錯。"""
        return self.value


SCALAR_VO_TYPES: Final[frozenset[type[object]]] = frozenset(
    {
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
    }
)


# HostPath 底層跨平台路徑錨點檢核與保留 .venv 啟動器符號連結之正規化解析
def _has_unc_slash_prefix(raw: str) -> bool:
    """輸入前提：`raw` 為純 `str` 路徑。核心轉換：檢查是否以雙斜線（正或反斜線）開頭或具 UNC drive 前綴。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    return (len(raw) >= 2 and raw[0] in ("\\", "/") and raw[1] in ("\\", "/")) or PureWindowsPath(raw).drive.startswith("\\\\")


def _extract_unc_share_pair(raw: str) -> Optional[tuple[str, str]]:
    """輸入前提：`raw` 為純 `str` 路徑。核心轉換：詞法提取 UNC 路徑前兩段 `(server, share)` 小寫二元組（零系統呼叫）。回傳保證與拋錯條件：非 UNC 回傳 `None`，不完整 UNC 回傳 `('', '')`，永不拋錯。"""
    if not _has_unc_slash_prefix(raw):
        return None
    body = raw[8:] if raw[:8].replace("/", "\\").lower() == "\\\\?\\unc\\" else raw.lstrip("\\/")
    parts = [p for p in re.split(r"[\\/]+", body) if p]
    if len(parts) < 2:
        return ("", "")
    return (parts[0].lower(), parts[1].lower())


def _validate_windows_path_str(path_str: str) -> None:
    """輸入前提：`path_str` 為待驗 Windows 路徑純 `str`。核心轉換／檢查：封鎖 Win32 裝置命名空間前綴（`\\\\.\\` / `\\\\?\\`），分別驗證 UNC `\\\\server\\share` 或標準磁碟機錨點 `C:\\`，並攔截後續區段中之 NTFS ADS `:` 與非法檔名。回傳保證與拋錯條件：通過回傳 `None`；違規時拋出 `ValueError`。"""
    if _WIN_DEVICE_NS_RE.match(path_str) is not None:
        raise ValueError(f"Win32 device or verbatim namespace forbidden in HostPath: {path_str!r}")
    if _has_unc_slash_prefix(path_str):
        unc_parts = [p for p in re.split(r"[\\/]+", path_str.lstrip("\\/")) if p]
        if len(unc_parts) < 2:
            raise ValueError(f"Incomplete Windows UNC path in HostPath: {path_str!r}")
        server, share = unc_parts[0], unc_parts[1]
        if ":" in server or ":" in share or not is_valid_relative_segment(server) or not is_valid_relative_segment(share):
            raise ValueError(f"Invalid UNC server/share component in HostPath: {path_str!r}")
        for seg in unc_parts[2:]:
            if ":" in seg or (seg not in (".", "..") and not is_valid_relative_segment(seg)):
                raise ValueError(f"Invalid cross-platform path segment {seg!r} in HostPath: {path_str!r}")
        return
    pw = PureWindowsPath(path_str)
    drv = pw.drive
    if len(drv) != 2 or not drv[0].isascii() or not drv[0].isalpha() or drv[1] != ":" or not pw.root:
        raise ValueError(f"Invalid Windows drive anchor in HostPath: {path_str!r}")
    tail = path_str[len(pw.anchor) :]
    if ":" in tail:
        raise ValueError(f"Colon / NTFS stream syntax forbidden in HostPath: {path_str!r}")
    for seg in re.split(r"[\\/]+", tail):
        if seg and seg not in (".", "..") and not is_valid_relative_segment(seg):
            raise ValueError(f"Invalid cross-platform path segment {seg!r} in HostPath: {path_str!r}")


def _validate_host_path_segments(path_str: str) -> None:
    """輸入前提：`path_str` 為絕對路徑純 `str`。核心轉換／檢查：於 Windows 委派 `_validate_windows_path_str`；於 POSIX 剝離根錨點後攔截 `:` 資料流語法並對所有非 `.`/`..` 區段執行 `is_valid_relative_segment`。回傳保證與拋錯條件：通過回傳 `None`；含非法區段時拋出 `ValueError`。"""
    if IS_WINDOWS:
        _validate_windows_path_str(path_str)
        return
    tail = path_str.lstrip("/") if path_str.startswith("/") else path_str
    if ":" in tail:
        raise ValueError(f"Colon / NTFS stream syntax forbidden in HostPath: {path_str!r}")
    for seg in tail.split("/"):
        if seg and seg not in (".", "..") and not is_valid_relative_segment(seg):
            raise ValueError(f"Invalid cross-platform path segment {seg!r} in HostPath: {path_str!r}")


def _strip_win_extended_prefix(path_str: str) -> str:
    """輸入前提：`path_str` 為 `os.path.realpath` 產出之純 `str`。核心轉換：將暫態 `\\\\?\\UNC\\server\\share` 還原為 `\\\\server\\share`，並將 `\\\\?\\C:\\...` 還原為 `C:\\...`。回傳保證與拋錯條件：回傳剝除擴充前綴後之純 `str`，不拋出例外。"""
    if path_str.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path_str[8:]
    if path_str.startswith("\\\\?\\") and len(path_str) >= 6 and path_str[4].isalpha() and path_str[5] == ":":
        return path_str[4:]
    return path_str


def safe_realpath(raw_path: str) -> str:
    """輸入前提：`raw_path` 必須為精確純 `str`。核心轉換：呼叫 `os.path.realpath` 解析符號連結，並在 Windows 且原始輸入不含 `\\\\?\\` 時自動剝除 `ntpath.realpath` 殘留之長路徑前綴。回傳保證與拋錯條件：回傳解析後路徑 `str`；非純 `str` 拋出 `ValueError`。"""
    require_pure_str(raw_path, "raw_path")
    rp = os.path.realpath(raw_path)
    if IS_WINDOWS and not raw_path.startswith("\\\\?\\"):
        return _strip_win_extended_prefix(rp)
    return rp


def _resolve_canonical_host_path(raw_str: str) -> Path:
    """輸入前提：`raw_str` 為已通過初步區段檢查之絕對路徑純 `str`。核心轉換／檢查：若具尾隨斜線則解析並確認已存在目標必為目錄；若末端位於含 `pyvenv.cfg` 之 `.venv/{bin,Scripts}` 下且為指向實體檔案之符號連結，刻意保留該啟動器連結本身而不穿透至系統 Python，其餘一律完全 `safe_realpath` 解析。回傳保證與拋錯條件：回傳正規化 `Path`；尾隨斜線指向非目錄時拋出 `ValueError`。"""
    if IS_WINDOWS:
        anchor = Path(raw_str).anchor
        if len(raw_str) > len(anchor) and raw_str.endswith(("/", "\\")):
            real_dir = Path(safe_realpath(raw_str))
            stripped = raw_str.rstrip("/\\")
            if (os.path.lexists(real_dir) or os.path.islink(stripped)) and not real_dir.is_dir():
                raise ValueError(f"Trailing path separator on non-directory HostPath: {raw_str!r}")
            return real_dir
    else:
        if len(raw_str) > 1 and raw_str.endswith("/"):
            real_dir = Path(safe_realpath(raw_str))
            stripped = raw_str.rstrip("/")
            if (os.path.lexists(real_dir) or os.path.islink(stripped)) and not real_dir.is_dir():
                raise ValueError(f"Trailing path separator on non-directory HostPath: {raw_str!r}")
            return real_dir
    parent_str, tail = os.path.split(raw_str)
    if tail in ("", ".", ".."):
        return Path(safe_realpath(raw_str))
    real_parent_str = safe_realpath(parent_str)
    cand_str = f"/{tail}" if (not IS_WINDOWS and real_parent_str == "/") else os.path.join(real_parent_str, tail)
    is_leaf_link = os.path.islink(cand_str)
    if not is_leaf_link and not IS_WINDOWS:
        return Path(cand_str)
    real_parent = Path(real_parent_str)
    cand = Path(cand_str)
    if (
        # Why: 虛擬環境 bin/python 常為指向系統直譯器之符號連結，必須保留該頂層連結本身否則 Python 將找不到同層級 pyvenv.cfg
        is_leaf_link
        and os.path.normcase(real_parent.name) in ("bin", "scripts")
        and (real_parent.parent / "pyvenv.cfg").is_file()
    ):
        real_target = safe_realpath(cand_str)
        if os.path.isfile(real_target) and not os.path.isdir(real_target):
            return cand
    return Path(safe_realpath(cand_str))


# 純型別執行期收窄守衛與無別名共享之嚴格 int64/UTF-8 JSON 解析與深拷貝原語
INT64_MIN: Final[int] = -(1 << 63)
INT64_MAX: Final[int] = (1 << 63) - 1


def _parse_bounded_json_int(token: str) -> int:
    """輸入前提：`token` 為 `json.loads` 傳入之整數字元序列。核心轉換／檢查：先以 20 位數上限防禦超大整數轉換 DoS，再轉為 `int` 並驗證落於 `[INT64_MIN, INT64_MAX]`。回傳保證與拋錯條件：回傳有號 64 位元 `int`；溢位時拋出 `ValueError`。"""
    digits = token[1:] if token[:1] in ("+", "-") else token
    if len(digits) > 20:
        raise ValueError("JSON integer out of int64 range.")
    val = int(token)
    if not (INT64_MIN <= val <= INT64_MAX):
        raise ValueError("JSON integer out of int64 range.")
    return val


def require_pure_str(val: object, label: str = "value", *, non_empty: bool = False) -> str:
    """輸入前提：`val` 為待驗物件，`label` 為欄位標籤，`non_empty` 控制是否要求去空白後非空。核心轉換／檢查：以 `type(val) is str` 拒絕 `str` 子類別與非字串，呼叫 `.encode('utf-8')` 攔截孤立 surrogate，並檢查非空條件。回傳保證與拋錯條件：原樣回傳純 `str`；違規時拋出 `ValueError`。"""
    if type(val) is not str:
        raise ValueError(f"{label} must be an exact str, got {val!r}")
    if not val.isascii():
        val.encode("utf-8")
    if non_empty and not val.strip():
        raise ValueError(f"{label} must be a non-empty plain str.")
    return val


def require_pure_int(
    val: object,
    label: str = "value",
    *,
    min_val: Optional[int] = INT64_MIN,
    max_val: Optional[int] = INT64_MAX,
) -> int:
    """輸入前提：`val` 為待驗物件，`min_val`/`max_val` 預設限制於 `[INT64_MIN, INT64_MAX]`。核心轉換／檢查：以 `type(val) is int` 嚴格排除 `bool` 與 `IntEnum` 子類別，並驗證上下限閉區間。回傳保證與拋錯條件：原樣回傳純 `int`；型別或範圍違規拋出 `ValueError`。"""
    if type(val) is not int:
        raise ValueError(f"{label} must be an exact int, got {val!r}")
    if (min_val is not None and val < min_val) or (max_val is not None and val > max_val):
        raise ValueError(f"{label} must be in [{min_val}, {max_val}], got {val!r}")
    return val


def invoke_observer_safely(fn: Callable[[], object]) -> None:
    """輸入前提：`fn` 為零參數觀察者或進度回呼。核心轉換：執行 `fn()` 並隔離吞沒 `Exception`、`SystemExit` 與 `GeneratorExit`（保留 `KeyboardInterrupt` 等致命訊號傳播），防止外部回呼崩潰中斷內核主流程。回傳保證與拋錯條件：回傳 `None`。"""
    try:
        fn()
    except (Exception, SystemExit, GeneratorExit):
        return


def decrement_ref_count(table: dict[_T, int], key: _T) -> int:
    """輸入前提：`table` 為鍵至正整數引用計數之可變 `dict`，`key` 為目標鍵。核心轉換：對真值 `key` 將計數減 1，當剩餘計數 `<= 0` 時自 `table` 移除該鍵以防空殼累積。回傳保證與拋錯條件：回傳非負剩餘計數 `int`，不拋出例外。"""
    if not key:
        return 0
    rem = table.get(key, 0) - 1
    if rem <= 0:
        table.pop(key, None)
        return 0
    table[key] = rem
    return rem


def require_pure_bool(val: object, label: str = "value") -> bool:
    """輸入前提：`val` 為待驗物件，`label` 為錯誤訊息標籤。核心轉換／檢查：以 `type(val) is bool` 嚴格驗證純布林值（拒絕 `0`/`1` 整數）。回傳保證與拋錯條件：原樣回傳純 `bool`；非布林時拋出 `ValueError`。"""
    if type(val) is not bool:
        raise ValueError(f"{label} must be a bool, got {val!r}")
    return val


def _validate_typed_elem(item: object, elem_type: type[_T], label: str) -> _T:
    """輸入前提：`item` 為待驗容器元素，`elem_type` 為目標型別，`label` 為錯誤前綴。核心轉換／檢查：對基礎純量強制 `type(item) is elem_type`（`str` 額外驗證 UTF-8），對一般類別執行 `isinstance` 檢查。回傳保證與拋錯條件：回傳通過校驗之元素；型別或 UTF-8 違規時拋出 `ValueError`。"""
    if elem_type in (str, int, float, bool):
        if type(item) is not elem_type:
            raise ValueError(f"{label} elements must be exact {elem_type.__name__}, got {item!r}")
        if elem_type is str and type(item) is str and not item.isascii():
            item.encode("utf-8")
    elif not isinstance(item, elem_type):
        raise ValueError(f"{label} elements must be {elem_type.__name__}, got {item!r}")
    return cast(_T, item)


def require_typed_tuple(items: object, elem_type: type[_T], label: str = "items") -> tuple[_T, ...]:
    """輸入前提：`items` 為非字串／位元組之 `Sequence`，`elem_type` 為預期元素型別。核心轉換／檢查：攔截 `str`/`bytes`/`bytearray`/`memoryview` 誤當序列展開，單次迭代驗證每個元素並收斂為 `tuple`。回傳保證與拋錯條件：回傳不可變 `tuple[_T, ...]`；容器或元素違規拋出 `ValueError`。"""
    t = type(items)
    if t is not tuple and t is not list:
        if isinstance(items, (str, bytes, bytearray, memoryview)) or not isinstance(items, Sequence):
            raise ValueError(f"{label} must be a non-string Sequence of {elem_type.__name__}.")
    if not items:
        return ()
    if elem_type is str:
        for item in items:
            if type(item) is not str:
                raise ValueError(f"{label} elements must be exact str, got {item!r}")
            if not item.isascii():
                item.encode("utf-8")
        return cast(tuple[_T, ...], items if t is tuple else tuple(items))
    if elem_type in (int, float, bool):
        for item in items:
            if type(item) is not elem_type:
                raise ValueError(f"{label} elements must be exact {elem_type.__name__}, got {item!r}")
        return cast(tuple[_T, ...], items if t is tuple else tuple(items))
    for item in items:
        if not isinstance(item, elem_type):
            raise ValueError(f"{label} elements must be {elem_type.__name__}, got {item!r}")
    return cast(tuple[_T, ...], items if t is tuple else tuple(items))


def require_typed_frozenset(items: object, elem_type: type[_T], label: str = "items") -> frozenset[_T]:
    """輸入前提：`items` 為非字串／位元組之 `Iterable`，`elem_type` 為預期可雜湊元素型別。核心轉換／檢查：攔截字串與位元組串流，單次迭代驗證所有元素後直接收斂為 `frozenset`。回傳保證與拋錯條件：回傳不可變 `frozenset[_T]`；違規時拋出 `ValueError`。"""
    t = type(items)
    if t is not frozenset and t is not set and t is not tuple and t is not list:
        if isinstance(items, (str, bytes, bytearray, memoryview)) or not isinstance(items, Iterable):
            raise ValueError(f"{label} must be an Iterable of {elem_type.__name__} (not str/bytes), got {items!r}")
    if t is frozenset and not items:
        return cast(frozenset[_T], items)
    if elem_type is str:
        if t is frozenset or t is set or t is tuple or t is list:
            for item in items:
                if type(item) is not str:
                    raise ValueError(f"{label} elements must be exact str, got {item!r}")
                if not item.isascii():
                    item.encode("utf-8")
            return cast(frozenset[_T], items if t is frozenset else frozenset(items))
    if elem_type not in (str, int, float, bool) and (t is frozenset or t is set or t is tuple or t is list):
        for item in items:
            if not isinstance(item, elem_type):
                raise ValueError(f"{label} elements must be {elem_type.__name__}, got {item!r}")
        return cast(frozenset[_T], items if t is frozenset else frozenset(items))
    return frozenset(_validate_typed_elem(item, elem_type, label) for item in items)


def is_valid_type_annotation(tp_val: object) -> bool:
    """輸入前提：`tp_val` 為任意執行期物件。核心轉換／檢查：排除 `bool` 後，判定是否為具名 `type`、具備泛型 `get_origin` 或 PEP 695 `TypeAliasType` 之合法型別標記。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    return not isinstance(tp_val, bool) and (
        isinstance(tp_val, type)
        or get_origin(tp_val) is not None
        or isinstance(tp_val, TYPE_ALIAS_TYPES)
    )


def _check_strict_json_scalar(val: object, *, label: str) -> JsonPrimitive:
    """輸入前提：`val` 為待驗純量物件，`label` 為錯誤前綴。核心轉換／檢查：明確拒絕未編碼 `Enum` 與 `int`/`float`/`str` 自訂子類別，驗證 `None`、純 `bool`、int64 純 `int`、有限純 `float` 與合法 UTF-8 純 `str`。回傳保證與拋錯條件：回傳合法 `JsonPrimitive`；子類別或數值越界拋出 `ValueError`，不支援型別拋出 `TypeError`。"""
    t = type(val)
    if t is str:
        if not val.isascii():
            val.encode("utf-8")
        return val
    if t is int:
        if val < INT64_MIN or val > INT64_MAX:
            raise ValueError(f"{label} integer out of int64 range: {val!r}")
        return val
    if val is None or t is bool:
        return val
    if t is float:
        if not math.isfinite(val):
            raise ValueError(f"{label} float must be finite: {val!r}")
        return val
    if isinstance(val, Enum):
        raise ValueError(f"{label} forbids unencoded Enum {t.__name__}")
    if isinstance(val, (int, float, str)):
        raise ValueError(f"{label} forbids custom scalar subclass {t.__name__}")
    raise TypeError(f"{label} contains unsupported JSON type {t.__name__}")


def validate_json_primitive(val: object, label: str = "payload") -> JsonPrimitive:
    """輸入前提：`val` 為待驗 JSON 純量物件。核心轉換：呼叫 `_check_strict_json_scalar` 並將 `TypeError` 統一轉譯為 `ValueError`。回傳保證與拋錯條件：回傳合法 `JsonPrimitive`；任何非合法純量皆拋出 `ValueError`。"""
    try:
        return _check_strict_json_scalar(val, label=label)
    except TypeError as exc:
        raise ValueError(f"{label} contains unsupported JSON type {type(val).__name__}") from exc


def _validate_wire_json_node(cur: object, depth: int, max_depth: int, label: str) -> None:
    """無配置驗證線路 JSON 節點：優先精確內建型別快分派，避開熱路徑 ABC isinstance 與空字典配置。"""
    if depth > max_depth:
        raise ValueError(f"{label} exceeded maximum JSON nesting depth ({max_depth}).")
    t = type(cur)
    if t is str:
        if not cur.isascii():
            cur.encode("utf-8")
        return
    if t is int:
        if cur < INT64_MIN or cur > INT64_MAX:
            raise ValueError(f"{label} integer out of int64 range: {cur!r}")
        return
    if cur is None or t is bool:
        return
    if t is float:
        if not math.isfinite(cur):
            raise ValueError(f"{label} float must be finite: {cur!r}")
        return
    if t is dict:
        next_d = depth + 1
        for k, v in cur.items():
            if type(k) is not str:
                raise TypeError(f"{label} mapping key must be exact str, got {type(k).__name__}")
            if not k.isascii():
                k.encode("utf-8")
            _validate_wire_json_node(v, next_d, max_depth, label)
        return
    if t is list or t is tuple:
        next_d = depth + 1
        for item in cur:
            _validate_wire_json_node(item, next_d, max_depth, label)
        return
    if isinstance(cur, Mapping):
        next_d = depth + 1
        for k, v in cur.items():
            if type(k) is not str:
                raise TypeError(f"{label} mapping key must be exact str, got {type(k).__name__}")
            if not k.isascii():
                k.encode("utf-8")
            _validate_wire_json_node(v, next_d, max_depth, label)
        return
    if isinstance(cur, (list, tuple)):
        next_d = depth + 1
        for item in cur:
            _validate_wire_json_node(item, next_d, max_depth, label)
        return
    _check_strict_json_scalar(cur, label=label)


def _walk_strict_json(
    cur: object,
    depth: int,
    max_depth: int,
    label: str,
    *,
    clone: bool,
) -> JsonValue:
    """輸入前提：`cur` 為待走訪 JSON 結構，`depth`/`max_depth` 控制巢狀深度，`clone` 指定是否同步建構深拷貝。核心轉換／檢查：遞迴驗證深度上限、`Mapping` 鍵必為合法 UTF-8 純 `str`、序列僅限 `list`/`tuple` 且葉節點符合 `_check_strict_json_scalar`；`clone=True` 時回傳全新 `dict`/`list` 樹。回傳保證與拋錯條件：回傳深拷貝樹或 `None`；超深、非法型別或數值越界拋出 `ValueError` / `TypeError`。"""
    if not clone:
        _validate_wire_json_node(cur, depth, max_depth, label)
        return None
    if depth > max_depth:
        raise ValueError(f"{label} exceeded maximum JSON nesting depth ({max_depth}).")
    t = type(cur)
    if t is str:
        if not cur.isascii():
            cur.encode("utf-8")
        return cur
    if t is int:
        if cur < INT64_MIN or cur > INT64_MAX:
            raise ValueError(f"{label} integer out of int64 range: {cur!r}")
        return cur
    if cur is None or t is bool:
        return cur
    if t is float:
        if not math.isfinite(cur):
            raise ValueError(f"{label} float must be finite: {cur!r}")
        return cur
    if t is dict or isinstance(cur, Mapping):
        next_d = depth + 1
        out_map: MutableJsonObject = {}
        for k, v in cur.items():
            if type(k) is not str:
                raise TypeError(f"{label} mapping key must be exact str, got {type(k).__name__}")
            if not k.isascii():
                k.encode("utf-8")
            out_map[k] = _walk_strict_json(v, next_d, max_depth, label, clone=True)
        return out_map
    if t is list or t is tuple or isinstance(cur, (list, tuple)):
        next_d = depth + 1
        return [_walk_strict_json(item, next_d, max_depth, label, clone=True) for item in cur]
    return _check_strict_json_scalar(cur, label=label)


def _parse_strict_json_float(token: str) -> float:
    """json.loads parse_float 回呼：拒絕溢位為非有限值之浮點數。"""
    val = float(token)
    if not math.isfinite(val):
        raise ValueError(f"Overflowing non-finite JSON float rejected: {token}")
    return val


def reject_nonfinite_json_constant(token: str) -> None:
    """json.loads parse_constant 回呼：拒絕 NaN / Infinity / -Infinity。"""
    raise ValueError(f"Non-finite JSON constant rejected: {token}")


def _validate_parsed_json_depth_only(cur: object, depth: int, max_depth: int, label: str) -> None:
    """僅檢查已由 json.loads 完成純量驗證且無 \\u 轉義之樹巢狀深度。"""
    if depth > max_depth:
        raise ValueError(f"{label} exceeded maximum JSON nesting depth ({max_depth}).")
    t = type(cur)
    if t is dict:
        next_d = depth + 1
        for v in cur.values():
            vt = type(v)
            if vt is dict or vt is list:
                _validate_parsed_json_depth_only(v, next_d, max_depth, label)
            elif next_d > max_depth:
                raise ValueError(f"{label} exceeded maximum JSON nesting depth ({max_depth}).")
    elif t is list:
        next_d = depth + 1
        for item in cur:
            it = type(item)
            if it is dict or it is list:
                _validate_parsed_json_depth_only(item, next_d, max_depth, label)
            elif next_d > max_depth:
                raise ValueError(f"{label} exceeded maximum JSON nesting depth ({max_depth}).")


def validate_wire_json_object(
    payload: object,
    *,
    max_depth: int = MAX_ENVELOPE_JSON_DEPTH,
    label: str = "payload",
) -> None:
    """輸入前提：`payload` 預期為頂層 JSON 物件 `Mapping`，`max_depth` 預設為 `MAX_ENVELOPE_JSON_DEPTH`。核心轉換／檢查：不配置複本（`clone=False`）直接走訪驗證整棵樹符合嚴格線路 JSON 規範，並將 `RecursionError` 轉為 `ValueError`。回傳保證與拋錯條件：通過回傳 `None`；頂層或鍵型別錯誤拋出 `TypeError`，深度／數值／UTF-8 違規拋出 `ValueError`。"""
    if not isinstance(payload, Mapping):
        raise TypeError(f"{label} must be a JSON object Mapping, got {type(payload).__name__}")
    try:
        _walk_strict_json(payload, 0, max_depth, label, clone=False)
    except RecursionError as exc:
        raise ValueError(f"{label} exceeded maximum JSON recursion depth.") from exc


def clone_strict_json_object(
    payload: object,
    *,
    max_depth: int = MAX_USER_JSON_DEPTH,
    label: str = "payload",
) -> MutableJsonObject:
    """輸入前提：`payload` 預期為 JSON 物件 `Mapping`，`max_depth` 預設為 `MAX_USER_JSON_DEPTH`。核心轉換／檢查：以 `clone=True` 執行完整嚴格 JSON 驗證並產生無容器別名共享（将 `tuple` 正規化為 `list`）之全新可變字典。回傳保證與拋錯條件：回傳全新 `MutableJsonObject`；任何型別、深度或數值違規統一拋出 `ValueError`。"""
    if not isinstance(payload, Mapping):
        raise ValueError(f"{label} must be a JSON object Mapping, got {payload!r}")
    try:
        cloned = _walk_strict_json(payload, 0, max_depth, label, clone=True)
    except (TypeError, RecursionError) as exc:
        raise ValueError(f"{label} validation failed: {exc}") from exc
    if not isinstance(cloned, dict):
        raise ValueError(f"{label} must clone to dict.")
    return cloned


def require_non_none(val: Optional[_T], message: str = "Expected non-None invariant") -> _T:
    """輸入前提：`val` 為 `Optional[_T]`，`message` 為斷言失敗訊息。核心轉換／檢查：以顯式 `if val is None: raise RuntimeError` 取代會在 `python3 -O` 下被剝除之 `assert`，收窄執行期型別。回傳保證與拋錯條件：非 `None` 時原樣回傳 `val`；為 `None` 時拋出 `RuntimeError`。"""
    if val is None:
        raise RuntimeError(message)
    return val


def _reject_duplicate_json_keys(pairs: list[tuple[str, JsonValue]]) -> MutableJsonObject:
    """輸入前提：`pairs` 為 `json.loads` `object_pairs_hook` 傳入之 `(key, value)` 序列。核心轉換／檢查：逐對寫入新字典，一旦發現同名鍵重複出現立即拒絕，防止權限或組態欄位遭重複鍵覆寫攻擊。回傳保證與拋錯條件：回傳無重複鍵之 `MutableJsonObject`；遇重複鍵拋出 `ValueError`。"""
    out: MutableJsonObject = {}
    for key, val in pairs:
        if key in out:
            raise ValueError(f"Duplicate JSON object key rejected: {key!r}")
        out[key] = val
    return out


def strict_parse_json_value(
    raw_text: str,
    *,
    max_depth: int = MAX_PARSE_JSON_DEPTH,
) -> JsonValue:
    """輸入前提：`raw_text` 為原始 JSON 文字純 `str`，`max_depth` 為正整數深度上限。核心轉換／檢查：驗證 `raw_text` 為合法 UTF-8 純字串後呼叫 `json.loads`（掛載重複鍵攔截、int64 範圍限制、有限浮點與 `NaN`/`Infinity` 常數拒絕），並驗證巢狀深度與孤立 surrogate。回傳保證與拋錯條件：回傳任意合法 `JsonValue`；語法、型別、深度或編碼違規一律拋出 `ValueError`。"""
    require_pure_str(raw_text, "raw_text")
    require_pure_int(max_depth, "strict_parse_json_value.max_depth", min_val=1)
    try:
        decoded: JsonValue = json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_json_keys,
            parse_constant=reject_nonfinite_json_constant,
            parse_float=_parse_strict_json_float,
            parse_int=_parse_bounded_json_int,
        )
    except RecursionError as exc:
        raise ValueError("JSON nesting depth limit exceeded.") from exc
    if "\\u" not in raw_text:
        try:
            _validate_parsed_json_depth_only(decoded, 0, max_depth, "JSON")
        except RecursionError as exc:
            raise ValueError("JSON exceeded maximum JSON recursion depth.") from exc
    else:
        try:
            validate_wire_json_object({"v": decoded}, max_depth=max_depth + 1, label="JSON")
        except TypeError as exc:
            raise ValueError(str(exc)) from exc
    return decoded


def strict_parse_json_object(raw_text: str) -> MutableJsonObject:
    """輸入前提：`raw_text` 為原始 JSON 文字純 `str`。核心轉換／檢查：委派 `strict_parse_json_value` 解析並確認頂層為 `dict`。回傳保證與拋錯條件：回傳全新 `MutableJsonObject`；非頂層物件、語法、深度或編碼違規一律拋出 `ValueError`。"""
    decoded = strict_parse_json_value(raw_text, max_depth=MAX_PARSE_JSON_DEPTH)
    if not isinstance(decoded, dict):
        raise ValueError("Expected top-level JSON object.")
    return decoded


# 跨平台安全等待秒數夾限、POSIX 系統根目錄符號連結白名單與線性 DP Glob 匹配器
MAX_SAFE_WAIT_SEC: Final[float] = min(86400.0 * 7.0, float(threading.TIMEOUT_MAX) * 0.5)


def safe_real_to_float(val: object, *, label: str = "value") -> float:
    """輸入前提：`val` 必須為精確 `int` 或 `float`（拒絕 `bool`、`Enum` 與數值子類別）。核心轉換：對超大純 `int` 先夾限於 `[-10**18, 10**18]` 防 `OverflowError` 再轉為純 `float`。回傳保證與拋錯條件：回傳純 `float`；型別不符時拋出 `ValueError`。"""
    if type(val) not in (int, float):
        raise ValueError(f"{label} must be an exact int or float, got {val!r}")
    if type(val) is int:
        return float(min(10**18, max(-(10**18), val)))
    return val


def _validate_min_sec(min_sec: float) -> float:
    """輸入前提：`min_sec` 為待驗最小等待秒數下限。核心轉換／檢查：經 `safe_real_to_float` 驗證有限且 `>= 0.0`，並截斷至不超過平台安全上限 `MAX_SAFE_WAIT_SEC`。回傳保證與拋錯條件：回傳 `[0.0, MAX_SAFE_WAIT_SEC]` 內之 `float`；負數、`NaN`、`Inf` 或非純數值拋出 `ValueError`。"""
    f_min = safe_real_to_float(min_sec, label="min_sec")
    if not math.isfinite(f_min) or f_min < 0.0:
        raise ValueError(f"min_sec must be finite and >= 0, got {min_sec!r}")
    return min(MAX_SAFE_WAIT_SEC, f_min)


@overload
def clamp_wait_sec(
    timeout_sec: float,
    *,
    min_sec: float = 0.0,
    allow_inf: bool = True,
    allow_none: Literal[False],
    label: str = "timeout_sec",
) -> float: ...


@overload
def clamp_wait_sec(
    timeout_sec: Optional[float],
    *,
    min_sec: float = 0.0,
    allow_inf: bool = True,
    allow_none: bool = True,
    label: str = "timeout_sec",
) -> Optional[float]: ...


def clamp_wait_sec(
    timeout_sec: Optional[float],
    *,
    min_sec: float = 0.0,
    allow_inf: bool = True,
    allow_none: bool = True,
    label: str = "timeout_sec",
) -> Optional[float]:
    """輸入前提：`timeout_sec` 為等待秒數或 `None`（由 `allow_none` 控制是否允許 `None`，`allow_inf` 控制是否允許無窮大或負值夾限），`min_sec` 為非負有限下限。核心轉換：驗證 `min_sec` 與旗標；`allow_inf=False` 時嚴格要求有限且 `>= 0.0`，`allow_inf=True` 時攔截 `NaN` 並將數值夾限於 `[safe_min, MAX_SAFE_WAIT_SEC]`。回傳保證與拋錯條件：回傳 `None`（僅當 `allow_none=True` 且輸入為 `None`）或安全區間內 `float`；違規時拋出 `ValueError`。"""
    safe_min = _validate_min_sec(min_sec)
    require_pure_bool(allow_inf, "clamp_wait_sec.allow_inf")
    require_pure_bool(allow_none, "clamp_wait_sec.allow_none")
    if timeout_sec is None:
        if not allow_none:
            raise ValueError(f"{label} must not be None")
        return None
    f_val = safe_real_to_float(timeout_sec, label=label)
    if allow_inf:
        if math.isnan(f_val):
            raise ValueError(f"{label} must not be bool or NaN, got {timeout_sec!r}")
    elif not math.isfinite(f_val) or f_val < 0.0:
        raise ValueError(f"{label} must be finite and >= 0, got {timeout_sec!r}")
    return min(MAX_SAFE_WAIT_SEC, max(safe_min, f_val))

def is_stat_symlink_or_reparse(st: os.stat_result) -> bool:
    """輸入前提：`st` 為既得 `os.lstat` 結果。核心轉換／檢查：跨平台判定是否為符號連結，並於 Windows 依 `st_reparse_tag` 僅攔截 `IO_REPARSE_TAG_SYMLINK`（`0xA000000C`）與 `IO_REPARSE_TAG_MOUNT_POINT`（`0xA0000003`），放行 OneDrive／WOF 雲端佔位符。回傳保證與拋錯條件：回傳純 `bool`，零系統呼叫不拋錯。"""
    if stat.S_ISLNK(st.st_mode):
        return True
    if not IS_WINDOWS:
        return False
    try:
        attrs = st.st_file_attributes
        tag = st.st_reparse_tag
    except AttributeError:
        return False
    return (
        isinstance(attrs, int)
        and not isinstance(attrs, bool)
        and bool(attrs & _WIN_FILE_ATTRIBUTE_REPARSE_POINT)
        and isinstance(tag, int)
        and not isinstance(tag, bool)
        and tag in _WIN_BLOCKED_REPARSE_TAGS
    )


def is_path_symlink_or_reparse(path: str | os.PathLike[str]) -> bool:
    """輸入前提：`path` 為原始路徑字串或 `os.PathLike`。核心轉換／檢查：單次 `os.lstat` 後委派 `is_stat_symlink_or_reparse` 判定符號連結與危險 Windows 重解析點。回傳保證與拋錯條件：命中回傳 `True`，缺失或異常回傳 `False`，不拋錯。"""
    try:
        st = os.lstat(os.fspath(path))
    except (OSError, ValueError, TypeError):
        return False
    return is_stat_symlink_or_reparse(st)


def is_env_token_truthy(val: Optional[str]) -> bool:
    """輸入前提：`val` 為選配環境變數值字串。核心轉換：修剪並轉小寫比對 `_FALSY_ENV_TOKENS`（空、`0`/`false`/`no`/`off` 為假）。回傳保證：回傳純 `bool`，不拋錯。"""
    if val is None:
        return False
    return val.strip().lower() not in _FALSY_ENV_TOKENS


def normalize_upper_env(env_map: Mapping[str, str]) -> dict[str, str]:
    """輸入前提：`env_map` 為原始環境變數映射。核心轉換：正規化為大寫鍵，保留真值優於假值、精確大寫鍵優於混寫鍵。回傳保證：回傳新 `dict[str, str]`。"""
    out: dict[str, str] = {}
    exact_seen: set[str] = set()
    for k, v in env_map.items():
        if not (isinstance(k, str) and isinstance(v, str)):
            continue
        up = k.upper()
        is_exact = k == up
        new_truthy = is_env_token_truthy(v)
        if up not in out:
            out[up] = v
            if is_exact:
                exact_seen.add(up)
        else:
            old_truthy = is_env_token_truthy(out[up])
            if new_truthy and not old_truthy:
                out[up] = v
                if is_exact:
                    exact_seen.add(up)
            elif new_truthy and old_truthy and is_exact and up not in exact_seen:
                out[up] = v
                exact_seen.add(up)
    return out


def _canonical_explicit_caller_mode_token(raw_val: str) -> str:
    """將 `YSCB_CALLER_MODE` 原始值正規化為標準別名或 `'__unknown__'`（空字串回 `''`）。"""
    cleaned = raw_val.strip().lower().replace("-", "_")
    if not cleaned:
        return ""
    return EXPLICIT_CALLER_MODE_ALIASES.get(cleaned, "__unknown__")


def resolve_explicit_caller_mode_token(env_map: Mapping[str, str]) -> str:
    """輸入前提：`env_map` 為環境變數映射。核心轉換：精確非空 `YSCB_CALLER_MODE` 優先鎖定，否則依 `EXPLICIT_CALLER_MODE_RANK` 取最嚴格模式權杖。回傳保證：回傳正規化權杖或空字串。"""
    exact_raw = env_map.get("YSCB_CALLER_MODE")
    if isinstance(exact_raw, str):
        exact_tok = _canonical_explicit_caller_mode_token(exact_raw)
        if exact_tok:
            return exact_tok
    best_tok = ""
    best_rank = 0
    for k, v in env_map.items():
        if isinstance(k, str) and isinstance(v, str) and k.upper() == "YSCB_CALLER_MODE":
            cand = _canonical_explicit_caller_mode_token(v)
            rank = EXPLICIT_CALLER_MODE_RANK.get(cand, 0)
            if rank > best_rank:
                best_rank = rank
                best_tok = cand
    return best_tok


def detect_host_dialect_from_env(upper_env: Mapping[str, str]) -> Optional[str]:
    """輸入前提：`upper_env` 為大寫鍵環境映射。核心轉換：依既定優先序比對內建 AI 宿主環境變數鍵群組。回傳保證：命中回傳方言識別字串，否則回傳 `None`。"""
    if any(is_env_token_truthy(upper_env.get(key)) for key in _ANTIGRAVITY_ENV_KEYS):
        return "nouns-antigravity"
    if any(is_env_token_truthy(upper_env.get(key)) for key in _CLAUDE_ENV_KEYS):
        return "nouns-claude"
    if any(is_env_token_truthy(upper_env.get(key)) for key in _CODEX_ENV_KEYS):
        return "nouns-codex"
    if any(is_env_token_truthy(upper_env.get(key)) for key in _GEMINI_ENV_KEYS):
        return "nouns-gemini"
    if any(is_env_token_truthy(upper_env.get(key)) for key in _CURSOR_ENV_KEYS):
        return "nouns-cursor"
    if any(is_env_token_truthy(upper_env.get(key)) for key in _OPENCODE_ENV_KEYS):
        return "nouns-opencode"
    return None


def matches_ci_env(upper_env: Mapping[str, str]) -> bool:
    """輸入前提：`upper_env` 為大寫鍵環境映射。核心轉換：核對布林型與非空型 CI 環境鍵集合。回傳保證：命中回傳 `True`，否則回傳 `False`。"""
    for key in _CI_BOOL_ENV_KEYS:
        if is_env_token_truthy(upper_env.get(key)):
            return True
    for key in _CI_NONEMPTY_ENV_KEYS:
        raw = upper_env.get(key)
        if raw is not None and raw.strip() and is_env_token_truthy(raw):
            return True
    return False


def matches_agent_env(upper_env: Mapping[str, str], extra_prefixes_upper: tuple[str, ...] = ()) -> bool:
    """輸入前提：`upper_env` 為大寫鍵環境映射，`extra_prefixes_upper` 為已大寫化自訂前綴元組。核心轉換：比對內建 Agent 環境鍵與擴充前綴。回傳保證：命中回傳 `True`，否則回傳 `False`。"""
    for exact_key in _AGENT_EXACT_ENV_KEYS:
        if is_env_token_truthy(upper_env.get(exact_key)):
            return True
    if not extra_prefixes_upper:
        return False
    for key, val in upper_env.items():
        if not is_env_token_truthy(val):
            continue
        if any(key.startswith(pfx) for pfx in extra_prefixes_upper if pfx):
            return True
    return False


def is_allowed_posix_root_symlink(raw_path: str | os.PathLike[str]) -> bool:
    """輸入前提：`raw_path` 為絕對或相對路徑。核心轉換／檢查：僅於非 Windows 平台且路徑為根目錄直接子項 `/tmp`、`/var`、`/etc`、`/run` 時，以 `os.lstat` 確認該連結本身為 `uid == 0`（root 擁有）之 symlink 且目標為真實目錄（相容 macOS `/var -> /private/var` 與 Linux `/run`）。回傳保證與拋錯條件：符合系統根別名條件回傳 `True`，其餘或 `OSError` 回傳 `False`；不拋出例外。"""
    if IS_WINDOWS:
        return False
    cand = Path(os.fspath(raw_path))
    if not cand.is_absolute() or cand.parent != Path("/") or cand.name not in _POSIX_SYS_ROOT_LINKS:
        return False
    try:
        l_st = os.lstat(cand)
        if not stat.S_ISLNK(l_st.st_mode) or l_st.st_uid != 0:
            return False
        r_st = os.stat(cand)
    except OSError:
        return False
    return stat.S_ISDIR(r_st.st_mode)


def normalize_posix_root_alias(raw_path: str) -> str:
    """輸入前提：`raw_path` 為精確純 `str` 路徑。核心轉換：若於 POSIX 平台且頂層區段命中經 `is_allowed_posix_root_symlink` 認證之系統根符號連結，僅將該頂層前綴展開為真實目錄並保留後方相對子路徑不解析。回傳保證與拋錯條件：回傳正規化路徑 `str`；`raw_path` 非純 `str` 拋出 `ValueError`。"""
    require_pure_str(raw_path, "raw_path")
    if IS_WINDOWS or not raw_path.startswith("/"):
        return raw_path
    trimmed = raw_path.lstrip("/")
    top, sep, rest = trimmed.partition("/")
    if top not in _POSIX_SYS_ROOT_LINKS:
        return raw_path
    top_abs = f"/{top}"
    if not is_allowed_posix_root_symlink(top_abs):
        return raw_path
    real_top = safe_realpath(top_abs).rstrip("/")
    if not real_top:
        return raw_path
    return f"{real_top}/{rest}" if sep else real_top


_GlobCharClassSpec: TypeAlias = tuple[frozenset[str], tuple[tuple[int, int], ...], bool]
_GlobSegToken: TypeAlias = tuple[str, str | _GlobCharClassSpec]


def _compile_single_glob_segment_matcher(seg_pat: str) -> Callable[[str], bool]:
    """輸入前提：`seg_pat` 為不含 `'/'` 之單層 POSIX Glob 區段字串。核心轉換／檢查：將連續 `*` 折疊為單一萬用權杖、解析 `[!...]` 字元集並檢核 `ord(c1) <= ord(c2)`，產生雙指標單星號回退之線性時間匹配閉包（最壞時間 O(|P|*|S|) 且零回溯堆疊）。回傳保證與拋錯條件：回傳 `Callable[[str], bool]`；反向字元範圍如 `[z-a]` 時拋出 `ValueError`。"""
    idx = 0
    length = len(seg_pat)
    seg_tokens: list[_GlobSegToken] = []
    while idx < length:
        ch = seg_pat[idx]
        idx += 1
        if ch == "*":
            while idx < length and seg_pat[idx] == "*":
                idx += 1
            seg_tokens.append(("*", ""))
        elif ch == "?":
            seg_tokens.append(("?", ""))
        elif ch == "[":
            cur = idx
            if cur < length and seg_pat[cur] == "!":
                cur += 1
                if cur < length and seg_pat[cur] == "]":
                    cur += 1
            elif (
                cur + 1 < length
                and seg_pat[cur] == "^"
                and seg_pat[cur + 1] == "]"
                and "]" in seg_pat[cur + 2 :]
                and "[" not in seg_pat[cur + 2 : seg_pat.index("]", cur + 2)]
            ):
                cur += 2
            elif cur < length and seg_pat[cur] == "]":
                cur += 1
            while cur < length and seg_pat[cur] != "]":
                cur += 1
            if cur >= length:
                seg_tokens.append(("L", "["))
            else:
                body = seg_pat[idx:cur]
                idx = cur + 1
                negated = body.startswith("!")
                inner = body[1:] if negated else body
                lit_chars: set[str] = set()
                ord_ranges: list[tuple[int, int]] = []
                pos_in = 0
                in_len = len(inner)
                while pos_in < in_len:
                    if pos_in + 2 < in_len and inner[pos_in + 1] == "-":
                        c1 = inner[pos_in]
                        c2 = inner[pos_in + 2]
                        if ord(c1) > ord(c2):
                            raise ValueError(
                                f"Invalid POSIX glob segment {seg_pat!r}: reversed character range '{c1}-{c2}'."
                            )
                        ord_ranges.append((ord(c1), ord(c2)))
                        pos_in += 3
                    else:
                        lit_chars.add(inner[pos_in])
                        pos_in += 1
                cls_spec: _GlobCharClassSpec = (frozenset(lit_chars), tuple(ord_ranges), negated)
                seg_tokens.append(("C", cls_spec))
        else:
            seg_tokens.append(("L", ch))

    frozen_toks = tuple(seg_tokens)
    t_len = len(frozen_toks)
    if t_len == 1 and frozen_toks[0][0] == "*":
        return lambda seg: "/" not in seg

    def _match_seg(cand_seg: str) -> bool:
        if "/" in cand_seg:
            return False
        p_i = 0
        s_i = 0
        s_len = len(cand_seg)
        star_i = -1
        match_s = 0
        while s_i < s_len:
            if p_i < t_len and frozen_toks[p_i][0] == "*":
                star_i = p_i
                match_s = s_i
                p_i += 1
            elif p_i < t_len:
                tk = frozen_toks[p_i]
                tk_kind = tk[0]
                c_ch = cand_seg[s_i]
                matched_one = False
                if tk_kind == "?":
                    matched_one = True
                elif tk_kind == "L":
                    matched_one = c_ch == tk[1]
                else:
                    cls_p = tk[1]
                    if isinstance(cls_p, tuple):
                        c_set, r_tup, is_neg = cls_p
                        cp_v = ord(c_ch)
                        in_c = (c_ch in c_set) or any(lo <= cp_v <= hi for lo, hi in r_tup)
                        matched_one = (not in_c) if is_neg else in_c
                if matched_one:
                    p_i += 1
                    s_i += 1
                elif star_i != -1:
                    p_i = star_i + 1
                    match_s += 1
                    s_i = match_s
                else:
                    return False
            elif star_i != -1:
                p_i = star_i + 1
                match_s += 1
                s_i = match_s
            else:
                return False
        while p_i < t_len and frozen_toks[p_i][0] == "*":
            p_i += 1
        return p_i == t_len

    return _match_seg


def compile_posix_glob_matcher(
    pattern: str,
    *,
    allow_dir_prefix: bool = False,
    preserve_leading_slash: bool = False,
    require_trailing_descendant: bool = False,
) -> Callable[[str], bool]:
    """輸入前提：`pattern` 為非空純 `str`，三項匹配策略旗標為純 `bool`。核心轉換：折疊連續 `**` 並將各單層區段預編譯為無回溯正則，回傳基於一維狀態陣列動態規劃（DP）之閉包匹配器，徹底消除惡意多星號萬用字元引發之指數級 ReDoS 回溯風險。回傳保證與拋錯條件：回傳執行緒安全之 `Callable[[str], bool]`（對非 `str` 候選安全回傳 `False`）；非法 pattern 或旗標型別拋出 `ValueError`。"""
    require_pure_str(pattern, "pattern", non_empty=True)
    require_pure_bool(allow_dir_prefix, "allow_dir_prefix")
    require_pure_bool(preserve_leading_slash, "preserve_leading_slash")
    require_pure_bool(require_trailing_descendant, "require_trailing_descendant")

    leading_slashes = ""
    if preserve_leading_slash:
        slash_cnt = len(pattern) - len(pattern.lstrip("/"))
        leading_slashes = "/" * slash_cnt
    body_pat = pattern[len(leading_slashes) :] if leading_slashes else pattern
    raw_segs = [seg for seg in body_pat.split("/") if seg]
    collapsed: list[str] = []
    for seg in raw_segs:
        if seg == "**" and collapsed and collapsed[-1] == "**":
            continue
        collapsed.append(seg)

    def _extract_glob_sub(candidate: str) -> Optional[str]:
        if type(candidate) is not str:
            return None
        if preserve_leading_slash:
            if leading_slashes:
                if not candidate.startswith(leading_slashes):
                    return None
                rem = candidate[len(leading_slashes) :]
                return None if rem.startswith("/") else rem
            return None if candidate.startswith("/") else candidate
        return candidate

    if not collapsed:
        if allow_dir_prefix:
            return lambda cand: _extract_glob_sub(cand) is not None
        return lambda cand: (sub := _extract_glob_sub(cand)) is not None and not sub.strip("/")

    if collapsed == ["**"]:
        if require_trailing_descendant:
            return lambda cand: (sub := _extract_glob_sub(cand)) is not None and bool(sub.strip("/"))
        return lambda cand: _extract_glob_sub(cand) is not None

    compiled_tokens: list[Optional[Callable[[str], bool]]] = []
    for seg in collapsed:
        if seg == "**":
            compiled_tokens.append(None)
        else:
            compiled_tokens.append(_compile_single_glob_segment_matcher(seg))

    tokens = tuple(compiled_tokens)
    num_tokens = len(tokens)
    trailing_ds_strict = require_trailing_descendant and tokens[-1] is None

    def _advance_epsilon(states: list[bool], *, allow_final_ds: bool) -> None:
        for t_idx in range(num_tokens):
            if states[t_idx] and tokens[t_idx] is None:
                if t_idx == num_tokens - 1 and not allow_final_ds:
                    continue
                states[t_idx + 1] = True

    def _match(candidate: str) -> bool:
        sub = _extract_glob_sub(candidate)
        if sub is None:
            return False
        cand_segs = [s for s in sub.split("/") if s]
        states = [False] * (num_tokens + 1)
        states[0] = True
        _advance_epsilon(states, allow_final_ds=(not trailing_ds_strict))
        if not cand_segs:
            return states[num_tokens]
        for s_idx, c_seg in enumerate(cand_segs):
            nxt = [False] * (num_tokens + 1)
            consumed_final_ds = False
            for t_idx in range(num_tokens):
                if not states[t_idx]:
                    continue
                tok_fn = tokens[t_idx]
                if tok_fn is None:
                    nxt[t_idx] = True
                    if t_idx == num_tokens - 1:
                        consumed_final_ds = True
                elif tok_fn(c_seg):
                    nxt[t_idx + 1] = True
            _advance_epsilon(nxt, allow_final_ds=(not trailing_ds_strict))
            if consumed_final_ds:
                nxt[num_tokens] = True
            states = nxt
            if allow_dir_prefix and states[num_tokens] and s_idx < len(cand_segs) - 1:
                return True
        return states[num_tokens]

    return _match
