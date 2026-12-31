"""職責:5層CallerMode與AI方言偵測
信任:防偽造human/ci降級
並發:無鎖零I/O
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import os
import sys
from typing import Mapping, Optional, Protocol, Sequence

from core.foundation import (
    detect_host_dialect_from_env,
    matches_agent_env,
    matches_ci_env,
    normalize_upper_env,
    require_pure_bool,
    require_pure_str,
    require_typed_tuple,
    resolve_explicit_caller_mode_token,
)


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


def detect_caller_environment(
    *,
    env: Optional[Mapping[str, str]] = None,
    stdin_stream: Optional[CliInputStream] = None,
    stdout_stream: Optional[CliOutputStream] = None,
    extra_agent_env_prefixes: Sequence[str] = (),
) -> CallerEnvironment:
    """入選配環境映射、輸入輸出流與擴充前綴 -> 依五層優先序防降級分類呼叫者模式、宿主方言與TTY狀態 -> 回凍結CallerEnvironment。"""
    raw_env: Mapping[str, str] = env if env is not None else os.environ
    upper_env = normalize_upper_env(raw_env)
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
    is_agent_env = matches_agent_env(upper_env, extra_pfxs_upper)
    is_ci_env = matches_ci_env(upper_env)

    term_val = _resolve_term_token(raw_env, upper_env)
    explicit_raw = resolve_explicit_caller_mode_token(raw_env)
    # Why: 顯式 YSCB_CALLER_MODE 僅允許收緊安全限制，嚴禁在 Agent、CI 或非 TTY 環境下偽裝升級為 HUMAN_TTY。
    if explicit_raw:
        if explicit_raw == "agent":
            return CallerEnvironment(CallerMode.AGENT, detect_host_dialect_from_env(upper_env), stdin_tty, stdout_tty)
        if explicit_raw in ("ci", "ci_pipeline") and not is_agent_env:
            return CallerEnvironment(CallerMode.CI_PIPELINE, None, stdin_tty, stdout_tty)
        if explicit_raw == "non_tty":
            return CallerEnvironment(CallerMode.NON_TTY, None, stdin_tty, stdout_tty)
        if explicit_raw == "__unknown__":
            if is_agent_env:
                return CallerEnvironment(CallerMode.AGENT, detect_host_dialect_from_env(upper_env), stdin_tty, stdout_tty)
            if is_ci_env:
                return CallerEnvironment(CallerMode.CI_PIPELINE, None, stdin_tty, stdout_tty)
            return CallerEnvironment(CallerMode.NON_TTY, None, stdin_tty, stdout_tty)
        if explicit_raw == "human" and both_tty and term_val != "dumb" and not is_agent_env and not is_ci_env:
            return CallerEnvironment(CallerMode.HUMAN_TTY, None, stdin_tty, stdout_tty)

    if is_agent_env:
        return CallerEnvironment(CallerMode.AGENT, detect_host_dialect_from_env(upper_env), stdin_tty, stdout_tty)

    if is_ci_env:
        return CallerEnvironment(CallerMode.CI_PIPELINE, None, stdin_tty, stdout_tty)
    # Why: 單邊重導向或 dumb 終端機無法安全完成雙向互動確認，強制歸類為 NON_TTY。
    if not stdin_tty or not stdout_tty or term_val == "dumb":
        return CallerEnvironment(CallerMode.NON_TTY, None, stdin_tty, stdout_tty)

    return CallerEnvironment(CallerMode.HUMAN_TTY, None, stdin_tty, stdout_tty)
