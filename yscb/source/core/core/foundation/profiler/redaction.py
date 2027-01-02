"""結構化遙測欄位、內嵌憑證與 CLI 命令列參數之非變異機密脫敏引擎。

職責邊界：
- 負責：`ConditionalValueRedactionRule`、`DEFAULT_CONDITIONAL_VALUE_REDACTION_RULES`、`CliRedactionFlagSpec`、`is_sensitive_key`、`redact_sensitive_value`、`redact_cli_args`。
- 不負責：剖析計時樹與飛行日誌落盤路由。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from types import MappingProxyType
from typing import Final, Mapping, Optional, Sequence

from core.foundation.errors import sanitize_utf8_text
from core.foundation.json_strict import MAX_USER_JSON_DEPTH, JsonValue, MutableJsonObject
from core.foundation.primitives import (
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
_URL_CRED_RE: Final[re.Pattern[str]] = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^/\s?#]+)@")
_BEARER_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"(?i)\bBearer\s+\S+")
_URL_QUERY_PARAM_RE: Final[re.Pattern[str]] = re.compile(r"([?&])([A-Za-z0-9_.-]+)=([^&#\s]*)")
_CLEAN_CLI_ASSIGN_LHS_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_.-]+$")
_CLI_FLAG_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"^--?[A-Za-z][A-Za-z0-9_-]*$")
_FALSY_FLAG_VALUES: Final[frozenset[str]] = frozenset({"0", "false", "no", "off", ""})


@dataclass(frozen=True, slots=True)
class ConditionalValueRedactionRule:
    """宣告式命令槽位條件脫敏規格（當鍵槽命中敏感特徵或條件旗標為真時遮罩值槽位）。"""

    command_sequences: tuple[tuple[str, ...], ...]
    positional_slots: tuple[str, ...]
    key_slot: str
    value_slot: str
    slot_flags: Mapping[str, str]
    force_redact_true_flags: frozenset[str] = frozenset()
    force_redact_false_flags: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        """建構期驗證並正規化所有命令序列、槽位與小寫旗標映射。"""
        if not isinstance(self.command_sequences, (tuple, list)) or not self.command_sequences:
            raise ValueError("ConditionalValueRedactionRule.command_sequences must be a non-empty tuple of tuples.")
        norm_seqs: list[tuple[str, ...]] = []
        for seq in self.command_sequences:
            clean_seq = require_typed_tuple(seq, str, "ConditionalValueRedactionRule.command_sequences[]")
            if not clean_seq or any(not tok.strip() for tok in clean_seq):
                raise ValueError("ConditionalValueRedactionRule command sequence must contain non-empty str tokens.")
            norm_seqs.append(clean_seq)
        slots = require_typed_tuple(self.positional_slots, str, "ConditionalValueRedactionRule.positional_slots")
        if not slots or any(not s.strip() for s in slots):
            raise ValueError("ConditionalValueRedactionRule.positional_slots must be non-empty str tuple.")
        key_s = require_pure_str(self.key_slot, "ConditionalValueRedactionRule.key_slot", non_empty=True)
        val_s = require_pure_str(self.value_slot, "ConditionalValueRedactionRule.value_slot", non_empty=True)
        if key_s not in slots or val_s not in slots:
            raise ValueError("ConditionalValueRedactionRule key_slot and value_slot must exist in positional_slots.")
        if not isinstance(self.slot_flags, Mapping):
            raise ValueError("ConditionalValueRedactionRule.slot_flags must be a Mapping[str, str].")
        norm_flags: dict[str, str] = {}
        for flg, target_slot in self.slot_flags.items():
            clean_flg = require_pure_str(flg, "ConditionalValueRedactionRule.slot_flags key", non_empty=True).lower()
            clean_slot = require_pure_str(target_slot, "ConditionalValueRedactionRule.slot_flags val", non_empty=True)
            if clean_slot not in slots:
                raise ValueError(f"ConditionalValueRedactionRule.slot_flags target {clean_slot!r} not in positional_slots.")
            norm_flags[clean_flg] = clean_slot
        true_flgs = frozenset(
            tok.lower()
            for tok in require_typed_frozenset(
                self.force_redact_true_flags, str, "ConditionalValueRedactionRule.force_redact_true_flags"
            )
        )
        false_flgs = frozenset(
            tok.lower()
            for tok in require_typed_frozenset(
                self.force_redact_false_flags, str, "ConditionalValueRedactionRule.force_redact_false_flags"
            )
        )
        object.__setattr__(self, "command_sequences", tuple(norm_seqs))
        object.__setattr__(self, "positional_slots", slots)
        object.__setattr__(self, "slot_flags", MappingProxyType(norm_flags))
        object.__setattr__(self, "force_redact_true_flags", true_flgs)
        object.__setattr__(self, "force_redact_false_flags", false_flgs)


DEFAULT_CONDITIONAL_VALUE_REDACTION_RULES: Final[tuple[ConditionalValueRedactionRule, ...]] = (
    ConditionalValueRedactionRule(
        command_sequences=(("core.config.set",), ("config", "set")),
        positional_slots=("module", "key", "value"),
        key_slot="key",
        value_slot="value",
        slot_flags=MappingProxyType({"--module": "module", "--key": "key", "--value": "value"}),
        force_redact_true_flags=frozenset({"--local"}),
        force_redact_false_flags=frozenset({"--no-local"}),
    ),
)


@dataclass(frozen=True, slots=True)
class CliRedactionFlagSpec:
    """由上層 CLI 注入之旗標與命令槽位脫敏規格（底座零硬編碼上層旗標，預設保留條件值保底規則）。"""

    sensitive_flags: frozenset[str] = frozenset()
    non_value_flags: frozenset[str] = frozenset()
    two_token_value_flags: frozenset[str] = frozenset()
    known_eq_flags: frozenset[str] = frozenset()
    conditional_value_rules: tuple[ConditionalValueRedactionRule, ...] = DEFAULT_CONDITIONAL_VALUE_REDACTION_RULES

    def __post_init__(self) -> None:
        """輸入前提：建構期自動驗證並正規化四組旗標集合與條件脫敏規則元組。"""
        for attr_name, raw_val in (
            ("sensitive_flags", self.sensitive_flags),
            ("non_value_flags", self.non_value_flags),
            ("two_token_value_flags", self.two_token_value_flags),
            ("known_eq_flags", self.known_eq_flags),
        ):
            raw_set = require_typed_frozenset(raw_val, str, f"CliRedactionFlagSpec.{attr_name}")
            object.__setattr__(self, attr_name, frozenset(tok.lower() for tok in raw_set))
        rules = require_typed_tuple(
            self.conditional_value_rules,
            ConditionalValueRedactionRule,
            "CliRedactionFlagSpec.conditional_value_rules",
        )
        object.__setattr__(self, "conditional_value_rules", rules)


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


def _is_sensitive_cli_flag_token(tok: str, tok_lower: str, eff_sensitive_flags: frozenset[str]) -> bool:
    """判定 CLI 權杖是否為敏感鍵名旗標（精確集合、長旗標 `--<secret>` 或多字元短旗標 `-<secret>`）。"""
    return (
        tok_lower in eff_sensitive_flags
        or (tok.startswith("--") and _is_sensitive_key(tok[2:]))
        or (len(tok) > 2 and tok.startswith("-") and not tok.startswith("--") and _is_sensitive_key(tok[1:]))
    )


def _evaluate_force_redact_flags(raw_args: tuple[str, ...], rule: ConditionalValueRedactionRule) -> bool:
    """掃描 `'--'` 前最後一次出現之條件強制脫敏開關旗標狀態。"""
    if not rule.force_redact_true_flags and not rule.force_redact_false_flags:
        return False
    state = False
    for tok in raw_args:
        if tok == "--":
            break
        low = tok.lower()
        if low in rule.force_redact_true_flags:
            state = True
        elif low in rule.force_redact_false_flags:
            state = False
        elif "=" in low:
            lhs, _, rhs = low.partition("=")
            if lhs in rule.force_redact_true_flags:
                state = rhs.strip() not in _FALSY_FLAG_VALUES
    return state


@dataclass(frozen=True, slots=True)
class _CliRedactionContext:
    """不可變單次掃描設定上下文。"""

    sensitive_flags: frozenset[str]
    non_value_flags: frozenset[str]
    two_token_flags: frozenset[str]
    known_eq_flags: frozenset[str]
    conditional_rules: tuple[ConditionalValueRedactionRule, ...]
    force_redact_by_rule: tuple[bool, ...]


@dataclass(slots=True)
class _RuleMatchState:
    """單趟 CLI 權杖掃描期間之條件規則狀態追蹤器。"""

    active_rule_idx: int = -1
    filled_slots: set[str] = field(default_factory=set)
    pos_history: list[str] = field(default_factory=list)
    key_is_secret: bool = False


def _next_unfilled_slot(rule: ConditionalValueRedactionRule, filled: set[str]) -> Optional[str]:
    for cand in rule.positional_slots:
        if cand not in filled:
            return cand
    return None


def _try_activate_rule(
    pos_history: list[str],
    rules: tuple[ConditionalValueRedactionRule, ...],
) -> int:
    """檢查位置權杖尾段是否命中任一條件規則之命令序列；命中回傳規則索引，否則回傳 `-1`。"""
    hist_len = len(pos_history)
    for idx, rule in enumerate(rules):
        for seq in rule.command_sequences:
            seq_len = len(seq)
            if hist_len >= seq_len and tuple(pos_history[-seq_len:]) == seq:
                return idx
    return -1


def _run_cli_token_pass(
    raw_args: tuple[str, ...],
    ctx: _CliRedactionContext,
    *,
    emit_output: bool,
    preknown_secret_rules: frozenset[int],
) -> tuple[tuple[str, ...], frozenset[int]]:
    """單一權杖狀態機：同時承擔敏感鍵預掃描（`emit_output=False`）與實際脫敏輸出（`emit_output=True`）。"""
    out: list[str] = []
    secret_rules: set[int] = set(preknown_secret_rules)
    st = _RuleMatchState()
    after_dd = False
    redact_next = False
    skip_next_val = False
    pending_slot_name: Optional[str] = None

    all_false_flags = frozenset().union(*(r.force_redact_false_flags for r in ctx.conditional_rules))
    for tok in raw_args:
        active_rule = ctx.conditional_rules[st.active_rule_idx] if st.active_rule_idx >= 0 else None
        rule_should_redact = (
            st.active_rule_idx >= 0
            and (ctx.force_redact_by_rule[st.active_rule_idx] or st.active_rule_idx in secret_rules or st.key_is_secret)
        )
        if redact_next:
            if emit_output:
                out.append(_REDACTED_LITERAL)
            tok_l = tok.lower()
            is_next_sens_flag = (
                not after_dd
                and _CLI_FLAG_TOKEN_RE.fullmatch(tok) is not None
                and _is_sensitive_cli_flag_token(tok, tok_l, ctx.sensitive_flags)
            )
            redact_next = is_next_sens_flag
            continue
        if pending_slot_name is not None and active_rule is not None:
            slot_kind = pending_slot_name
            pending_slot_name = None
            if slot_kind == active_rule.key_slot and _is_sensitive_key(tok):
                st.key_is_secret = True
                secret_rules.add(st.active_rule_idx)
            if emit_output:
                if slot_kind == active_rule.value_slot and rule_should_redact:
                    out.append(_REDACTED_LITERAL)
                else:
                    out.append(_scrub_inline_secrets(tok))
            continue
        if skip_next_val:
            skip_next_val = False
            if emit_output:
                out.append(_scrub_inline_secrets(tok))
                continue
            if after_dd or _CLI_FLAG_TOKEN_RE.fullmatch(tok) is None:
                continue
        if not after_dd and tok == "--":
            after_dd = True
            if emit_output:
                out.append(tok)
            continue
        tok_lower = tok.lower()
        next_slot = _next_unfilled_slot(active_rule, st.filled_slots) if active_rule is not None else None
        is_pending_secret_val = (
            active_rule is not None and next_slot == active_rule.value_slot and rule_should_redact
        )
        if not after_dd:
            if tok_lower in ctx.non_value_flags or tok_lower in all_false_flags:
                if emit_output:
                    out.append(tok)
                continue
            if active_rule is not None and tok_lower in active_rule.slot_flags:
                mapped_slot = active_rule.slot_flags[tok_lower]
                st.filled_slots.add(mapped_slot)
                pending_slot_name = mapped_slot
                if emit_output:
                    out.append(tok)
                continue
            if active_rule is not None and "=" in tok:
                lhs_c, _, rhs_c = tok.partition("=")
                lhs_cl = lhs_c.lower()
                if lhs_cl in active_rule.slot_flags:
                    mapped_slot = active_rule.slot_flags[lhs_cl]
                    st.filled_slots.add(mapped_slot)
                    if mapped_slot == active_rule.key_slot and _is_sensitive_key(rhs_c):
                        st.key_is_secret = True
                        secret_rules.add(st.active_rule_idx)
                    if emit_output:
                        if mapped_slot == active_rule.value_slot and (
                            rule_should_redact or st.active_rule_idx in secret_rules
                        ):
                            out.append(f"{lhs_c}={_REDACTED_LITERAL}")
                        else:
                            out.append(f"{lhs_c}={_scrub_inline_secrets(rhs_c)}")
                    continue
            if tok_lower in ctx.two_token_flags:
                skip_next_val = True
                if emit_output:
                    out.append(tok)
                continue
            if tok.startswith("-") and "=" in tok:
                if emit_output:
                    lhs, _, rhs = tok.partition("=")
                    lhs_lower = lhs.lower()
                    if lhs_lower in ctx.sensitive_flags:
                        out.append(f"{lhs}={_REDACTED_LITERAL}")
                    elif lhs_lower in ctx.known_eq_flags:
                        out.append(f"{lhs}={_scrub_inline_secrets(rhs)}")
                    elif not is_pending_secret_val and _is_sensitive_key(lhs.lstrip("-")):
                        out.append(f"{lhs}={_REDACTED_LITERAL}")
                    elif is_pending_secret_val and active_rule is not None:
                        out.append(_REDACTED_LITERAL)
                        st.filled_slots.add(active_rule.value_slot)
                    else:
                        out.append(f"{_scrub_inline_secrets(lhs)}={_scrub_inline_secrets(rhs)}")
                continue
        if is_pending_secret_val and active_rule is not None:
            st.filled_slots.add(active_rule.value_slot)
            if emit_output:
                out.append(_REDACTED_LITERAL)
            continue
        if not after_dd and _is_sensitive_cli_flag_token(tok, tok_lower, ctx.sensitive_flags):
            if emit_output:
                out.append(tok)
            redact_next = True
            continue
        is_positional = after_dd or not tok.startswith("-")
        if active_rule is not None and is_positional and next_slot is not None:
            if next_slot == active_rule.key_slot and _is_sensitive_key(tok):
                st.key_is_secret = True
                secret_rules.add(st.active_rule_idx)
            st.filled_slots.add(next_slot)
            if emit_output:
                out.append(_scrub_inline_secrets(tok))
            continue
        if "=" in tok and not after_dd:
            if emit_output:
                out.append(_redact_assignment_token(tok))
            continue
        if is_positional:
            st.pos_history.append(tok)
            matched_idx = _try_activate_rule(st.pos_history, ctx.conditional_rules)
            if matched_idx >= 0:
                st.active_rule_idx = matched_idx
                st.filled_slots.clear()
                st.key_is_secret = False
        if emit_output:
            out.append(_scrub_inline_secrets(tok))
    return (tuple(out), frozenset(secret_rules))


def _redact_assignment_token(tok: str) -> str:
    """脫敏位置賦值權杖 `key=value` 或含行內憑證之一般字串。"""
    lhs, _, rhs = tok.partition("=")
    if lhs.startswith("-"):
        return f"{_scrub_inline_secrets(lhs)}={_scrub_inline_secrets(rhs)}"
    if _CLEAN_CLI_ASSIGN_LHS_RE.fullmatch(lhs) is not None:
        if _is_sensitive_key(lhs):
            return f"{lhs}={_REDACTED_LITERAL}"
        return f"{lhs}={_scrub_inline_secrets(rhs)}"
    if "://" not in lhs and "?" not in lhs and "/" not in lhs and " " not in lhs and _is_sensitive_key(lhs):
        return f"{_scrub_inline_secrets(lhs)}={_REDACTED_LITERAL}"
    return _scrub_inline_secrets(tok)


def redact_cli_args(
    args: Sequence[str],
    *,
    flag_spec: Optional[CliRedactionFlagSpec] = None,
) -> tuple[str, ...]:
    """輸入前提：`args` 為純 `str` 序列，`flag_spec` 為選配之 `CliRedactionFlagSpec`。核心轉換：轉不可變元組並結合注入旗標規格與宣告式條件值規則，遮罩敏感雙詞旗標值、`--flag=secret`、`key=secret` 及行內憑證。回傳保證與拋錯條件：回傳等長脫敏 `tuple[str, ...]`；型別違規時拋出 `ValueError`。"""
    if isinstance(args, (str, bytes, bytearray)):
        raise ValueError("redact_cli_args.args must be a non-string Sequence[str]")
    if flag_spec is not None and not isinstance(flag_spec, CliRedactionFlagSpec):
        raise ValueError(f"redact_cli_args.flag_spec must be CliRedactionFlagSpec or None, got {flag_spec!r}")
    eff_rules = (
        flag_spec.conditional_value_rules
        if flag_spec is not None
        else DEFAULT_CONDITIONAL_VALUE_REDACTION_RULES
    )
    cleaned_in = tuple(_replace_lone_surrogates_ufffd(s) if type(s) is str else s for s in args)
    raw_args = require_typed_tuple(cleaned_in, str, "redact_cli_args.args")
    ctx = _CliRedactionContext(
        sensitive_flags=_SENSITIVE_CLI_FLAGS | (flag_spec.sensitive_flags if flag_spec is not None else frozenset()),
        non_value_flags=flag_spec.non_value_flags if flag_spec is not None else frozenset(),
        two_token_flags=flag_spec.two_token_value_flags if flag_spec is not None else frozenset(),
        known_eq_flags=flag_spec.known_eq_flags if flag_spec is not None else frozenset(),
        conditional_rules=eff_rules,
        force_redact_by_rule=tuple(_evaluate_force_redact_flags(raw_args, r) for r in eff_rules),
    )
    preknown_secret_rules: frozenset[int] = frozenset()
    if eff_rules:
        _, preknown_secret_rules = _run_cli_token_pass(
            raw_args,
            ctx,
            emit_output=False,
            preknown_secret_rules=frozenset(),
        )
    redacted, _ = _run_cli_token_pass(
        raw_args,
        ctx,
        emit_output=True,
        preknown_secret_rules=preknown_secret_rules,
    )
    return redacted
