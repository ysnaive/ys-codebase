"""結構化遙測欄位、內嵌憑證與 CLI 命令列參數之非變異機密脫敏引擎。

職責邊界：
- 負責：`CliRedactionFlagSpec`、`is_sensitive_key`、`redact_sensitive_value`、`redact_cli_args`。
- 不負責：剖析計時樹與飛行日誌落盤路由。
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Final, Mapping, Optional, Sequence

from core.foundation.errors import sanitize_utf8_text
from core.foundation.primitives import (
    MAX_USER_JSON_DEPTH,
    JsonValue,
    MutableJsonObject,
    require_pure_str,
    require_typed_frozenset,
    require_typed_tuple,
)

_REDACTED_LITERAL: Final[str] = "[REDACTED]"
_SENSITIVE_KEY_TOKENS: Final[tuple[str, ...]] = (
    "token",
    "secret",
    "password",
    "passwd",
    "passphrase",
    "api_key",
    "apikey",
    "api-key",
    "access_key",
    "access-key",
    "encryption_key",
    "encryption-key",
    "signing_key",
    "signing-key",
    "master_key",
    "master-key",
    "session_key",
    "session-key",
    "auth",
    "credential",
    "cookie",
    "bearer",
    "private_key",
    "private-key",
    "_yscb_",
)
_SENSITIVE_CLI_FLAGS: Final[frozenset[str]] = frozenset(
    {
        "--token",
        "--secret",
        "--password",
        "--passwd",
        "--passphrase",
        "--api-key",
        "--apikey",
        "--access-key",
        "--encryption-key",
        "--signing-key",
        "--master-key",
        "--session-key",
        "--auth",
        "--credential",
        "--cookie",
        "--bearer",
        "--private-key",
        "-token",
        "-secret",
        "-password",
        "-passwd",
        "-passphrase",
        "-apikey",
        "-api-key",
        "-auth",
        "-bearer",
    }
)


@dataclass(frozen=True, slots=True)
class CliRedactionFlagSpec:
    """由上層 CLI 注入之旗標脫敏規格（底座零硬編碼上層 CLI 旗標）。"""

    sensitive_flags: frozenset[str] = frozenset()
    non_value_flags: frozenset[str] = frozenset()
    two_token_value_flags: frozenset[str] = frozenset()
    known_eq_flags: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        """輸入前提：建構期自動驗證並正規化四組旗標集合為小寫不可變 `frozenset[str]`。"""
        for attr_name, raw_val in (
            ("sensitive_flags", self.sensitive_flags),
            ("non_value_flags", self.non_value_flags),
            ("two_token_value_flags", self.two_token_value_flags),
            ("known_eq_flags", self.known_eq_flags),
        ):
            raw_set = require_typed_frozenset(raw_val, str, f"CliRedactionFlagSpec.{attr_name}")
            object.__setattr__(self, attr_name, frozenset(tok.lower() for tok in raw_set))


_URL_CRED_RE: Final[re.Pattern[str]] = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s?#]+)@")
_BEARER_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"(?i)\bBearer\s+\S+")
_URL_QUERY_PARAM_RE: Final[re.Pattern[str]] = re.compile(r"([?&])([A-Za-z0-9_.-]+)=([^&#\s]*)")
_CLEAN_CLI_ASSIGN_LHS_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_.-]+$")


def _is_sensitive_key(key: str) -> bool:
    """輸入前提：`key` 為內部已確認之純 `str`。核心轉換：去除空白轉小寫後比對是否包含 `_SENSITIVE_KEY_TOKENS` 任一機密特徵子字串。回傳保證與拋錯條件：命中回傳 `True`，否則回傳 `False`；不拋出例外。"""
    lowered = key.strip().lower()
    if not lowered:
        return False
    return any(tok in lowered for tok in _SENSITIVE_KEY_TOKENS)


def is_sensitive_key(key: str) -> bool:
    """輸入前提：`key` 預期為純 `str`。核心轉換：先以 `require_pure_str` 執行公開邊界校驗，再委派 `_is_sensitive_key` 比對。回傳保證與拋錯條件：回傳純 `bool`；非純 `str` 拋出 `ValueError`。"""
    require_pure_str(key, "is_sensitive_key.key")
    return _is_sensitive_key(key)


def _scrub_url_query_param(match: re.Match[str]) -> str:
    """輸入前提：`match` 為 `_URL_QUERY_PARAM_RE` 匹配物件。核心轉換：檢查查詢參數名是否命中 `_is_sensitive_key`，命中則將值替換為 `'[REDACTED]'`。回傳保證與拋錯條件：回傳脫敏後片段 `str`，不拋出例外。"""
    sep, param_key, _param_val = match.group(1), match.group(2), match.group(3)
    if _is_sensitive_key(param_key):
        return f"{sep}{param_key}={_REDACTED_LITERAL}"
    return match.group(0)


def _replace_lone_surrogates_ufffd(text: str) -> str:
    """輸入前提：`text` 為純 `str`。核心轉換：偵測孤立代理碼位（U+D800..U+DFFF）並逐一替換為 `U+FFFD`（避免轉成 `'?'` 干擾 URL 與鍵值遮罩正則），再經 `sanitize_utf8_text` 保底合法 UTF-8。回傳保證與拋錯條件：回傳合法 UTF-8 `str`，不拋出例外。"""
    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
        text = "".join("\ufffd" if 0xD800 <= ord(ch) <= 0xDFFF else ch for ch in text)
    return sanitize_utf8_text(text)


def _scrub_inline_secrets(text: str) -> str:
    """輸入前提：`text` 為純 `str`。核心轉換：先將孤立代理碼位轉為 `U+FFFD` 保底合法 UTF-8，再依序遮罩 URL `user:pass@`、`Bearer <token>` 與敏感查詢參數值，不變異原輸入。回傳保證與拋錯條件：回傳完成洗滌且合法 UTF-8 之新 `str`，不拋出例外。"""
    clean_text = _replace_lone_surrogates_ufffd(text)
    scrubbed = _URL_CRED_RE.sub(r"\1[REDACTED]@", clean_text)
    scrubbed = _BEARER_TOKEN_RE.sub("Bearer [REDACTED]", scrubbed)
    return _URL_QUERY_PARAM_RE.sub(_scrub_url_query_param, scrubbed)


def _redact_value_recursive(value: JsonValue, *, key_hint: str, depth: int) -> JsonValue:
    """輸入前提：`value` 為任意巢狀 `JsonValue`，`key_hint` 為欄位鍵名，`depth` 為當前深度。核心轉換：超深立即回傳 `'[REDACTED]'`；命中敏感鍵時保留 `None`/`''` 並遮罩非空值，遞迴處理容器與字串內嵌機密且不變異原容器。回傳保證與拋錯條件：回傳脫敏後 `JsonValue` 副本，不拋出例外。"""
    if depth > MAX_USER_JSON_DEPTH:
        return _REDACTED_LITERAL
    if _is_sensitive_key(key_hint):
        if value is None:
            return None
        if isinstance(value, str) and not value:
            return ""
        return _REDACTED_LITERAL
    if isinstance(value, Mapping):
        out_map: MutableJsonObject = {}
        for k, v in value.items():
            k_str = k if type(k) is str else str(k)
            out_map[k_str] = _redact_value_recursive(v, key_hint=k_str, depth=depth + 1)
        return out_map
    if isinstance(value, list):
        return [_redact_value_recursive(item, key_hint="", depth=depth + 1) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value_recursive(item, key_hint="", depth=depth + 1) for item in value)
    if isinstance(value, str):
        return _scrub_inline_secrets(value)
    return value


def redact_sensitive_value(value: JsonValue, *, key_hint: str = "") -> JsonValue:
    """輸入前提：`value` 為待脫敏 `JsonValue`，`key_hint` 為選填純 `str`。核心轉換：校驗 `key_hint` 後啟動 `_redact_value_recursive` 深層非變異脫敏。回傳保證與拋錯條件：回傳安全 `JsonValue`；`key_hint` 非純 `str` 拋出 `ValueError`。"""
    require_pure_str(key_hint, "redact_sensitive_value.key_hint")
    return _redact_value_recursive(value, key_hint=key_hint, depth=0)


def _is_truthy_local_flag_tokens(raw_args: tuple[str, ...]) -> bool:
    """輸入前提：`raw_args` 為純字串元組。核心轉換：掃描 `'--'` 前最後一次出現之 `--local` / `--no-local` / `--local=<val>` 判定最終本地寫入旗標狀態。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    after_dd = False
    state = False
    for tok in raw_args:
        if not after_dd and tok == "--":
            after_dd = True
            continue
        if after_dd:
            continue
        low = tok.lower()
        if low == "--local":
            state = True
        elif low == "--no-local":
            state = False
        elif low.startswith("--local="):
            rhs = low.split("=", 1)[1].strip()
            state = rhs not in ("0", "false", "no", "off", "")
    return state


def _next_unfilled_cfg_slot(filled: set[str]) -> Optional[str]:
    """輸入前提：`filled` 為已填槽位集合。核心轉換：依 `('module', 'key', 'value')` 順序回傳首個未填槽位名。回傳保證與拋錯條件：回傳槽位 `str` 或 `None`，不拋出例外。"""
    for cand in ("module", "key", "value"):
        if cand not in filled:
            return cand
    return None


def _scan_config_set_has_secret_key(
    raw_args: tuple[str, ...],
    *,
    eff_sensitive_flags: frozenset[str],
    eff_non_value_flags: frozenset[str],
    eff_two_token_flags: frozenset[str],
) -> bool:
    """預掃描 `config set` 命令參數是否指定敏感鍵名，供後續亂序位置或具名值遮罩判定。"""
    cfg_secret_key = False
    scan_dd = False
    scan_in_cfg_set = False
    scan_seen_cfg = False
    scan_slots: set[str] = set()
    scan_skip_val = False
    scan_expect_key = False
    for raw_t in raw_args:
        if scan_expect_key:
            if _is_sensitive_key(raw_t):
                cfg_secret_key = True
            scan_expect_key = False
            continue
        if scan_skip_val:
            scan_skip_val = False
            if scan_dd or re.fullmatch(r"^--?[A-Za-z][A-Za-z0-9_-]*$", raw_t) is None:
                continue
        if not scan_dd and raw_t == "--":
            scan_dd = True
            continue
        tl = raw_t.lower()
        if not scan_dd:
            if tl in eff_non_value_flags or tl == "--no-local":
                continue
            if scan_in_cfg_set and tl in ("--module", "--key", "--value"):
                if tl == "--module":
                    scan_skip_val = True
                    scan_slots.add("module")
                elif tl == "--key":
                    scan_expect_key = True
                    scan_slots.add("key")
                else:
                    scan_skip_val = True
                    scan_slots.add("value")
                continue
            if scan_in_cfg_set and tl.startswith(("--module=", "--key=", "--value=")):
                lhs_s, _, rhs_s = raw_t.partition("=")
                lhs_sl = lhs_s.lower()
                if lhs_sl == "--module":
                    scan_slots.add("module")
                elif lhs_sl == "--key":
                    if _is_sensitive_key(rhs_s):
                        cfg_secret_key = True
                    scan_slots.add("key")
                elif lhs_sl == "--value":
                    scan_slots.add("value")
                continue
            if tl in eff_two_token_flags:
                scan_skip_val = True
                continue
            if raw_t.startswith("-") and "=" in raw_t:
                continue
            if (
                tl in eff_sensitive_flags
                or (raw_t.startswith("--") and _is_sensitive_key(raw_t[2:]))
                or (len(raw_t) > 2 and raw_t.startswith("-") and not raw_t.startswith("--") and _is_sensitive_key(raw_t[1:]))
            ):
                scan_skip_val = True
                continue
        is_pos_s = scan_dd or not raw_t.startswith("-")
        if scan_in_cfg_set and is_pos_s:
            nxt_s = _next_unfilled_cfg_slot(scan_slots)
            if nxt_s is not None:
                if nxt_s == "key" and _is_sensitive_key(raw_t):
                    cfg_secret_key = True
                scan_slots.add(nxt_s)
                continue
        if is_pos_s:
            if raw_t == "core.config.set":
                scan_in_cfg_set = True
                scan_slots.clear()
            elif scan_seen_cfg and raw_t == "set":
                scan_in_cfg_set = True
                scan_slots.clear()
            else:
                scan_seen_cfg = raw_t == "config"
    return cfg_secret_key


def redact_cli_args(
    args: Sequence[str],
    *,
    flag_spec: Optional[CliRedactionFlagSpec] = None,
) -> tuple[str, ...]:
    """輸入前提：`args` 為純 `str` 序列，`flag_spec` 為選配之 `CliRedactionFlagSpec`。核心轉換：轉不可變元組並結合注入旗標規格與通用敏感鍵規則，遮罩敏感雙詞旗標值、`--flag=secret`、`key=secret` 及行內憑證。回傳保證與拋錯條件：回傳等長脫敏 `tuple[str, ...]`；型別違規時拋出 `ValueError`。"""
    if isinstance(args, (str, bytes, bytearray)):
        raise ValueError("redact_cli_args.args must be a non-string Sequence[str]")
    if flag_spec is not None and not isinstance(flag_spec, CliRedactionFlagSpec):
        raise ValueError(f"redact_cli_args.flag_spec must be CliRedactionFlagSpec or None, got {flag_spec!r}")
    eff_sensitive_flags = _SENSITIVE_CLI_FLAGS | (flag_spec.sensitive_flags if flag_spec is not None else frozenset())
    eff_non_value_flags = flag_spec.non_value_flags if flag_spec is not None else frozenset()
    eff_two_token_flags = flag_spec.two_token_value_flags if flag_spec is not None else frozenset()
    eff_known_eq_flags = flag_spec.known_eq_flags if flag_spec is not None else frozenset()
    cleaned_in = tuple(_replace_lone_surrogates_ufffd(s) if type(s) is str else s for s in args)
    raw_args = require_typed_tuple(cleaned_in, str, "redact_cli_args.args")
    out: list[str] = []
    redact_next = False
    skip_next_flag_val = False
    seen_config = False
    in_config_set = False
    expect_named_cfg_key = False
    expect_named_cfg_val = False
    filled_cfg_slots: set[str] = set()
    after_double_dash = False
    has_local_flag = _is_truthy_local_flag_tokens(raw_args)
    cfg_secret_key = _scan_config_set_has_secret_key(
        raw_args,
        eff_sensitive_flags=eff_sensitive_flags,
        eff_non_value_flags=eff_non_value_flags,
        eff_two_token_flags=eff_two_token_flags,
    )
    for tok in raw_args:
        if redact_next:
            out.append(_REDACTED_LITERAL)
            tok_l = tok.lower()
            is_next_sens_flag = (
                not after_double_dash
                and re.fullmatch(r"^--?[A-Za-z][A-Za-z0-9_-]*$", tok) is not None
                and (
                    tok_l in eff_sensitive_flags
                    or (tok.startswith("--") and _is_sensitive_key(tok[2:]))
                    or (len(tok) > 2 and tok.startswith("-") and not tok.startswith("--") and _is_sensitive_key(tok[1:]))
                )
            )
            redact_next = is_next_sens_flag
            continue
        if expect_named_cfg_val:
            if has_local_flag or cfg_secret_key:
                out.append(_REDACTED_LITERAL)
            else:
                out.append(_scrub_inline_secrets(tok))
            expect_named_cfg_val = False
            continue
        if expect_named_cfg_key:
            if _is_sensitive_key(tok):
                cfg_secret_key = True
            out.append(_scrub_inline_secrets(tok))
            expect_named_cfg_key = False
            continue
        if skip_next_flag_val:
            out.append(_scrub_inline_secrets(tok))
            skip_next_flag_val = False
            continue
        if not after_double_dash and tok == "--":
            after_double_dash = True
            out.append(tok)
            continue
        tok_lower = tok.lower()
        next_cfg_slot = _next_unfilled_cfg_slot(filled_cfg_slots) if in_config_set else None
        is_pending_cfg_secret_val = (
            in_config_set and next_cfg_slot == "value" and (cfg_secret_key or has_local_flag)
        )
        if not after_double_dash:
            if tok_lower in eff_non_value_flags or tok_lower == "--no-local":
                out.append(tok)
                continue
            if in_config_set and tok_lower in ("--module", "--key", "--value"):
                out.append(tok)
                if tok_lower == "--module":
                    skip_next_flag_val = True
                    filled_cfg_slots.add("module")
                elif tok_lower == "--key":
                    expect_named_cfg_key = True
                    filled_cfg_slots.add("key")
                else:
                    expect_named_cfg_val = True
                    filled_cfg_slots.add("value")
                continue
            if in_config_set and tok_lower.startswith(("--module=", "--key=", "--value=")):
                lhs_c, _, rhs_c = tok.partition("=")
                lhs_cl = lhs_c.lower()
                if lhs_cl == "--module":
                    filled_cfg_slots.add("module")
                elif lhs_cl == "--key":
                    if _is_sensitive_key(rhs_c):
                        cfg_secret_key = True
                    filled_cfg_slots.add("key")
                elif lhs_cl == "--value":
                    filled_cfg_slots.add("value")
                if lhs_cl == "--value" and (has_local_flag or cfg_secret_key):
                    out.append(f"{lhs_c}={_REDACTED_LITERAL}")
                else:
                    out.append(f"{lhs_c}={_scrub_inline_secrets(rhs_c)}")
                continue
            if tok_lower in eff_two_token_flags:
                out.append(tok)
                skip_next_flag_val = True
                continue
            if tok.startswith("-") and "=" in tok:
                lhs, _, rhs = tok.partition("=")
                lhs_lower = lhs.lower()
                if lhs_lower in eff_sensitive_flags:
                    out.append(f"{lhs}={_REDACTED_LITERAL}")
                    continue
                if lhs_lower in eff_known_eq_flags:
                    out.append(f"{lhs}={_scrub_inline_secrets(rhs)}")
                    continue
                if not is_pending_cfg_secret_val and _is_sensitive_key(lhs.lstrip("-")):
                    out.append(f"{lhs}={_REDACTED_LITERAL}")
                    continue
        if is_pending_cfg_secret_val:
            out.append(_REDACTED_LITERAL)
            filled_cfg_slots.add("value")
            continue
        if not after_double_dash and (
            tok_lower in eff_sensitive_flags
            or (tok.startswith("--") and _is_sensitive_key(tok[2:]))
            or (len(tok) > 2 and tok.startswith("-") and not tok.startswith("--") and _is_sensitive_key(tok[1:]))
        ):
            out.append(tok)
            redact_next = True
            continue
        is_positional = after_double_dash or not tok.startswith("-")
        if in_config_set and is_positional and next_cfg_slot is not None:
            if next_cfg_slot == "key" and _is_sensitive_key(tok):
                cfg_secret_key = True
            filled_cfg_slots.add(next_cfg_slot)
            out.append(_scrub_inline_secrets(tok))
            continue
        if "=" in tok and not after_double_dash:
            lhs, _, rhs = tok.partition("=")
            if lhs.startswith("-"):
                out.append(f"{_scrub_inline_secrets(lhs)}={_scrub_inline_secrets(rhs)}")
            elif _CLEAN_CLI_ASSIGN_LHS_RE.fullmatch(lhs) is not None:
                if _is_sensitive_key(lhs):
                    out.append(f"{lhs}={_REDACTED_LITERAL}")
                else:
                    out.append(f"{lhs}={_scrub_inline_secrets(rhs)}")
            elif "://" not in lhs and "?" not in lhs and "/" not in lhs and " " not in lhs and _is_sensitive_key(lhs):
                out.append(f"{_scrub_inline_secrets(lhs)}={_REDACTED_LITERAL}")
            else:
                out.append(_scrub_inline_secrets(tok))
            continue
        if is_positional:
            if tok == "core.config.set":
                in_config_set = True
                filled_cfg_slots.clear()
            elif seen_config and tok == "set":
                in_config_set = True
                filled_cfg_slots.clear()
            elif tok == "config":
                seen_config = True
        out.append(_scrub_inline_secrets(tok))
    return tuple(out)
