"""職責:5層CallerMode與AI方言偵測
信任:防偽造human/ci降級
並發:無鎖零I/O
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import os
import sys
from types import MappingProxyType
from typing import Final, Mapping, Optional, Protocol, Sequence

from core.foundation import require_pure_bool, require_pure_str, require_typed_tuple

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
_FALSY_TOKENS: Final[frozenset[str]] = frozenset({"", "0", "false", "no", "off"})


class CliInputStream(Protocol):
    """輸入Protocol;定義isatty與readline"""

    def isatty(self) -> bool:
        """入()->探輸入TTY->回bool"""
        ...
    def readline(self) -> str:
        """入()->讀單行->回str"""
        ...


class CliOutputStream(Protocol):
    """輸出Protocol;定義isatty/write/flush"""

    def isatty(self) -> bool:
        """入()->探輸出TTY->回bool"""
        ...
    def write(self, s: str) -> object:
        """入s->寫串流->回object"""
        ...
    def flush(self) -> None:
        """入()->沖緩衝->無"""
        ...


class CallerMode(Enum):
    """5層枚舉;HUMAN_TTY/NON_TTY/AGENT/CI"""

    HUMAN_TTY = "human"
    NON_TTY = "non_tty"
    AGENT = "agent"
    CI_PIPELINE = "ci"


@dataclass(frozen=True, slots=True)
class CallerEnvironment:
    """環境DTO;驗mode/dialect/TTY"""

    mode: CallerMode
    dialect: Optional[str] = None
    stdin_isatty: bool = False
    stdout_isatty: bool = False

    def __post_init__(self) -> None:
        """入()->驗mode/dialect/TTY->無|拋錯"""
        if not isinstance(self.mode, CallerMode):
            raise ValueError(f"CallerEnvironment.mode must be CallerMode, got {self.mode!r}")
        if self.dialect is not None:
            require_pure_str(self.dialect, "CallerEnvironment.dialect", non_empty=True)
        require_pure_bool(self.stdin_isatty, "CallerEnvironment.stdin_isatty")
        require_pure_bool(self.stdout_isatty, "CallerEnvironment.stdout_isatty")


def _is_env_truthy(val: Optional[str]) -> bool:
    """入val->判非空非假->回bool"""
    if val is None:
        return False
    return val.strip().lower() not in _FALSY_TOKENS


_EXPLICIT_MODE_ALIASES: Final[Mapping[str, str]] = MappingProxyType({
    "agent": "agent",
    "ai_agent": "agent",
    "ci": "ci",
    "ci_pipeline": "ci_pipeline",
    "non_tty": "non_tty",
    "noninteractive": "non_tty",
    "human": "human",
    "human_tty": "human",
})
_EXPLICIT_MODE_RANK: Final[Mapping[str, int]] = MappingProxyType({
    "agent": 5,
    "ci": 4,
    "ci_pipeline": 4,
    "__unknown__": 3,
    "non_tty": 2,
    "human": 1,
})


def _normalize_upper_env(env_map: Mapping[str, str]) -> dict[str, str]:
    """入map->大寫鍵保真值->回dict"""
    out: dict[str, str] = {}
    exact_seen: set[str] = set()
    for k, v in env_map.items():
        if not (isinstance(k, str) and isinstance(v, str)):
            continue
        up = k.upper()
        is_exact = k == up
        new_truthy = _is_env_truthy(v)
        if up not in out:
            out[up] = v
            if is_exact:
                exact_seen.add(up)
        else:
            old_truthy = _is_env_truthy(out[up])
            if new_truthy and not old_truthy:
                out[up] = v
                if is_exact:
                    exact_seen.add(up)
            elif new_truthy and old_truthy and is_exact and up not in exact_seen:
                out[up] = v
                exact_seen.add(up)
    return out


def _canonical_explicit_mode_token(raw_val: str) -> str:
    """入val->正規化別名->回str"""
    cleaned = raw_val.strip().lower().replace("-", "_")
    if not cleaned:
        return ""
    return _EXPLICIT_MODE_ALIASES.get(cleaned, "__unknown__")


def _resolve_explicit_caller_mode_token(env_map: Mapping[str, str]) -> str:
    """入map->依嚴格度取模式->回str"""
    if "YSCB_CALLER_MODE" in env_map and isinstance(env_map["YSCB_CALLER_MODE"], str):
        exact_tok = _canonical_explicit_mode_token(env_map["YSCB_CALLER_MODE"])
        if exact_tok:
            return exact_tok
    best_tok = ""
    best_rank = 0
    for k, v in env_map.items():
        if isinstance(k, str) and isinstance(v, str) and k.upper() == "YSCB_CALLER_MODE":
            cand = _canonical_explicit_mode_token(v)
            rank = _EXPLICIT_MODE_RANK.get(cand, 0)
            if rank > best_rank:
                best_rank = rank
                best_tok = cand
    return best_tok


def _resolve_term_token(env_map: Mapping[str, str], upper_env: Mapping[str, str]) -> str:
    """入原始與大寫環境映射 -> 優先讀取精確TERM再回退不分大小寫鍵並轉小寫修剪（無I/O） -> 回終端機型別字串或空字串。"""
    if "TERM" in env_map and isinstance(env_map["TERM"], str) and env_map["TERM"].strip():
        return env_map["TERM"].strip().lower()
    for k, v in env_map.items():
        if isinstance(k, str) and isinstance(v, str) and k.upper() == "TERM" and v.strip().lower() == "dumb":
            return "dumb"
    return upper_env.get("TERM", "").strip().lower()


def _safe_isatty(stream: Optional[CliInputStream | CliOutputStream]) -> bool:
    """入選配標準流物件 -> 安全呼叫isatty並攔截關閉流或虛擬流例外回退False（無洩漏） -> 回純bool。"""
    if stream is None:
        return False
    try:
        return bool(stream.isatty())
    except (OSError, ValueError, AttributeError):
        return False


def _detect_host_dialect(upper_env: Mapping[str, str]) -> Optional[str]:
    """入大寫環境映射 -> 依優先序比對Antigravity、Claude、Codex、Gemini、Cursor與OpenCode宿主環境變數（無I/O） -> 回方言識別字串或None。"""
    if any(_is_env_truthy(upper_env.get(key)) for key in _ANTIGRAVITY_ENV_KEYS):
        return "nouns-antigravity"
    if any(_is_env_truthy(upper_env.get(key)) for key in _CLAUDE_ENV_KEYS):
        return "nouns-claude"
    if any(_is_env_truthy(upper_env.get(key)) for key in _CODEX_ENV_KEYS):
        return "nouns-codex"
    if any(_is_env_truthy(upper_env.get(key)) for key in _GEMINI_ENV_KEYS):
        return "nouns-gemini"
    if any(_is_env_truthy(upper_env.get(key)) for key in _CURSOR_ENV_KEYS):
        return "nouns-cursor"
    if any(_is_env_truthy(upper_env.get(key)) for key in _OPENCODE_ENV_KEYS):
        return "nouns-opencode"
    return None


def _matches_ci_env(upper_env: Mapping[str, str]) -> bool:
    """入大寫環境映射 -> 核對布林型與非空型CI環境變數集合判定是否處於持續整合管線（無I/O） -> 回純bool。"""
    for key in _CI_BOOL_ENV_KEYS:
        if _is_env_truthy(upper_env.get(key)):
            return True
    for key in _CI_NONEMPTY_ENV_KEYS:
        raw = upper_env.get(key)
        if raw is not None and raw.strip() and _is_env_truthy(raw):
            return True
    return False


def _matches_agent_env(upper_env: Mapping[str, str], extra_prefixes_upper: tuple[str, ...]) -> bool:
    """入大寫環境映射與自訂前綴元組 -> 比對內建Agent環境鍵及使用者組態擴充前綴（無I/O） -> 命中回True，否則回False。"""
    for exact_key in _AGENT_EXACT_ENV_KEYS:
        if _is_env_truthy(upper_env.get(exact_key)):
            return True
    if not extra_prefixes_upper:
        return False
    for key, val in upper_env.items():
        if not _is_env_truthy(val):
            continue
        if any(key.startswith(pfx) for pfx in extra_prefixes_upper if pfx):
            return True
    return False


def detect_caller_environment(
    *,
    env: Optional[Mapping[str, str]] = None,
    stdin_stream: Optional[CliInputStream] = None,
    stdout_stream: Optional[CliOutputStream] = None,
    extra_agent_env_prefixes: Sequence[str] = (),
) -> CallerEnvironment:
    """入選配環境映射、輸入輸出流與擴充前綴 -> 依五層優先序防降級分類呼叫者模式、宿主方言與TTY狀態 -> 回凍結CallerEnvironment。"""
    raw_env: Mapping[str, str] = env if env is not None else os.environ
    upper_env = _normalize_upper_env(raw_env)
    eff_in: Optional[CliInputStream] = stdin_stream if stdin_stream is not None else sys.stdin
    eff_out: Optional[CliOutputStream] = stdout_stream if stdout_stream is not None else sys.stdout
    extra_pfxs_upper = tuple(
        s.strip().upper()
        for s in require_typed_tuple(extra_agent_env_prefixes, str, "extra_agent_env_prefixes")
        if s.strip()
    )

    stdin_tty = _safe_isatty(eff_in)
    stdout_tty = _safe_isatty(eff_out)
    both_tty = stdin_tty and stdout_tty
    is_agent_env = _matches_agent_env(upper_env, extra_pfxs_upper)
    is_ci_env = _matches_ci_env(upper_env)

    term_val = _resolve_term_token(raw_env, upper_env)
    explicit_raw = _resolve_explicit_caller_mode_token(raw_env)
    # Why: 顯式 YSCB_CALLER_MODE 僅允許收緊安全限制，嚴禁在 Agent、CI 或非 TTY 環境下偽裝升級為 HUMAN_TTY。
    if explicit_raw:
        if explicit_raw == "agent":
            return CallerEnvironment(CallerMode.AGENT, _detect_host_dialect(upper_env), stdin_tty, stdout_tty)
        if explicit_raw in ("ci", "ci_pipeline") and not is_agent_env:
            return CallerEnvironment(CallerMode.CI_PIPELINE, None, stdin_tty, stdout_tty)
        if explicit_raw == "non_tty":
            return CallerEnvironment(CallerMode.NON_TTY, None, stdin_tty, stdout_tty)
        if explicit_raw == "__unknown__":
            if is_agent_env:
                return CallerEnvironment(CallerMode.AGENT, _detect_host_dialect(upper_env), stdin_tty, stdout_tty)
            if is_ci_env:
                return CallerEnvironment(CallerMode.CI_PIPELINE, None, stdin_tty, stdout_tty)
            return CallerEnvironment(CallerMode.NON_TTY, None, stdin_tty, stdout_tty)
        if explicit_raw == "human" and both_tty and term_val != "dumb" and not is_agent_env and not is_ci_env:
            return CallerEnvironment(CallerMode.HUMAN_TTY, None, stdin_tty, stdout_tty)

    if is_agent_env:
        return CallerEnvironment(CallerMode.AGENT, _detect_host_dialect(upper_env), stdin_tty, stdout_tty)

    if is_ci_env:
        return CallerEnvironment(CallerMode.CI_PIPELINE, None, stdin_tty, stdout_tty)
    # Why: 單邊重導向或 dumb 終端機無法安全完成雙向互動確認，強制歸類為 NON_TTY。
    if not stdin_tty or not stdout_tty or term_val == "dumb":
        return CallerEnvironment(CallerMode.NON_TTY, None, stdin_tty, stdout_tty)

    return CallerEnvironment(CallerMode.HUMAN_TTY, None, stdin_tty, stdout_tty)


def detect_caller_mode(
    *,
    env: Optional[Mapping[str, str]] = None,
    stdin_stream: Optional[CliInputStream] = None,
    stdout_stream: Optional[CliOutputStream] = None,
    extra_agent_env_prefixes: Sequence[str] = (),
) -> CallerMode:
    """入選配環境映射、輸入輸出流與擴充前綴 -> 委派detect_caller_environment解析並提取最終CallerMode枚舉 -> 回CallerMode。"""
    return detect_caller_environment(
        env=env,
        stdin_stream=stdin_stream,
        stdout_stream=stdout_stream,
        extra_agent_env_prefixes=extra_agent_env_prefixes,
    ).mode
