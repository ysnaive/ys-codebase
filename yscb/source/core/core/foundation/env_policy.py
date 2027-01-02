"""受控環境變數白名單、工具鏈環境清洗與 AI/CI 呼叫端方言偵測策略。

職責邊界：
- 負責：公開／私有環境變數鍵常數、工具鏈環境白名單萃取與共用清洗器、嚴格真值與寬鬆非假判定，以及 `YSCB_CALLER_MODE` / CI / AI Agent 方言識別規則。
- 不負責：直接讀取 `os.environ`（由 `proc.py` 承接）、領域值物件與路徑驗證（歸屬 `primitives.py`）。
"""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Final, Mapping, Optional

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
_TOOLCHAIN_URL_CRED_KEYS: Final[frozenset[str]] = frozenset(
    {"HTTP_PROXY", "HTTPS_PROXY", "NPM_CONFIG_REGISTRY", "HF_ENDPOINT"}
)
_GIT_SSH_INJECTION_CHARS: Final[tuple[str, ...]] = (";", "&", "|", "`", "\n", "\r", "$", "<", ">")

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
_STRICT_TRUTHY_ENV_TOKENS: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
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
HIJACK_ENV_UPPER: Final[frozenset[str]] = frozenset(k.upper() for k in PYTHON_LAUNCHER_HIJACK_ENV_KEYS)
_INLINE_PROXY_CRED_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|(?<=[\s,;]))([a-zA-Z][a-zA-Z0-9+.-]*://|//)?[^/\s?#]+@"
)


def scrub_inline_url_credentials(raw_val: str) -> str:
    """輸入前提：`raw_val` 為環境變數 URL 純 `str`。核心轉換：以正則剝除 URL 協議頭後方內嵌之 `user:pass@` 憑證區段。回傳保證與拋錯條件：回傳脫敏後純 `str`，不拋出例外。"""
    return _INLINE_PROXY_CRED_RE.sub(lambda m: m.group(1) or "", raw_val)


def sanitize_env_mapping_entries(
    raw_env: Mapping[str, str],
    *,
    allowlist: frozenset[str],
    allow_prefixes: tuple[str, ...] = (),
    url_cred_keys: frozenset[str] = frozenset(),
    block_git_ssh_injection: bool = False,
) -> dict[str, str]:
    """依受控大寫白名單與前綴篩選合法 UTF-8 環境鍵值，統一封殺劫持／私用／Python 變數並按需脫敏代理 URL 憑證。"""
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
            ku in HIJACK_ENV_UPPER
            or ku.startswith(("PYTHON", "PIP_", PRIVATE_ENV_PREFIX, "YSCB_"))
            or ku == "VIRTUAL_ENV"
        ):
            continue
        if ku not in allowlist and not (allow_prefixes and ku.startswith(allow_prefixes)):
            continue
        if block_git_ssh_injection and ku == "GIT_SSH_COMMAND":
            if any(ch in v for ch in _GIT_SSH_INJECTION_CHARS):
                continue
        out[k] = scrub_inline_url_credentials(v) if ku in url_cred_keys else v
    return out


def extract_toolchain_env(raw_env: Mapping[str, str]) -> dict[str, str]:
    """輸入前提：`raw_env` 必須實作 `Mapping` 介面。核心轉換／檢查：以大小寫不敏感方式篩選命中 `TOOLCHAIN_ENV_ALLOWLIST` 之開發工具鏈變數，剔除劫持鍵與 `GIT_SSH_COMMAND` 命令注入，並剝除代理與套件庫 URL 內嵌憑證。回傳保證與拋錯條件：非 `Mapping` 拋出 `ValueError`，否則回傳乾淨 `dict[str, str]`。"""
    if not isinstance(raw_env, Mapping):
        raise ValueError(f"extract_toolchain_env requires a Mapping[str, str], got {type(raw_env).__name__}")
    return sanitize_env_mapping_entries(
        raw_env,
        allowlist=TOOLCHAIN_ENV_ALLOWLIST,
        url_cred_keys=_TOOLCHAIN_URL_CRED_KEYS,
        block_git_ssh_injection=True,
    )


def is_env_token_truthy(val: Optional[str]) -> bool:
    """輸入前提：`val` 為選配環境變數值字串。核心轉換：採寬鬆負向表決（非空且非 `0`/`false`/`no`/`off` 即真，適用於 `CI=anything`）。回傳保證：回傳純 `bool`，不拋錯。"""
    if val is None:
        return False
    return val.strip().lower() not in _FALSY_ENV_TOKENS


def is_strict_truthy_env_token(val: Optional[str]) -> bool:
    """輸入前提：`val` 為選配環境變數值字串。核心轉換：採嚴格正向白名單（僅 `1`/`true`/`yes`/`on` 為真，適用於沙盒與功能開關）。回傳保證：回傳純 `bool`，不拋錯。"""
    return type(val) is str and val.strip().lower() in _STRICT_TRUTHY_ENV_TOKENS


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
