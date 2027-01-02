"""組態矩陣專用 JSON Schema Draft 2020-12 驗證器與預設值提取器。

職責邊界：
- 負責：`$ref` 有界解參照、預設值提取（`extract_json_schema_defaults`）、節點驗證（`_cfg_validate_json_schema_node`）與活躍 Schema 展開。
- 不負責：組態檔磁碟讀寫、2x2 狀態機、機密遮罩與 `.tmpl` 部署。
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass, field
import decimal
import json
import math
import re
from types import MappingProxyType
from typing import Callable, Final, Mapping, Optional, Sequence

from core.foundation.errors import ErrorCode, YscbError
from core.foundation.json_strict import JsonObject, JsonValue, MutableJsonObject
from core.foundation.primitives import (
    INT64_MAX,
    INT64_MIN,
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
)
from core.metadata.config.infill import cfg_clone_json_object, cfg_clone_json_value

_CFG_MAX_SCHEMA_DEPTH: Final[int] = 32
_CFG_MAX_SCHEMA_VISITS: Final[int] = 4096
_CFG_MAX_REGEX_PATTERN_LEN: Final[int] = 512
_CFG_CANONICAL_INT_KEY_RE: Final[re.Pattern[str]] = re.compile(r"^(?:0|-?[1-9][0-9]*)$")


def cfg_validate_int_key(raw: str) -> int:
    """入 raw: str -> 驗正規十進位格式且於 int64 內 -> 回 int，違規拋 ValueError。"""
    if not raw or raw.strip() != raw or not _CFG_CANONICAL_INT_KEY_RE.fullmatch(raw):
        raise ValueError(f"Non-canonical integer mapping key: {raw!r}")
    val = int(raw, 10)
    if val < INT64_MIN or val > INT64_MAX:
        raise ValueError("Integer mapping key out of 64-bit signed range")
    return val


def _cfg_validate_snapshot_gen_str(raw: str) -> SnapshotGen:
    """入 raw: str -> 經 cfg_validate_int_key 轉 SnapshotGen -> 負值或格式錯拋 ValueError。"""
    return SnapshotGen(cfg_validate_int_key(raw))


SCHEMA_VO_VALIDATORS: Final[Mapping[str, Callable[[str], object]]] = MappingProxyType(
    {
        "ModuleId": ModuleId,
        "TaskId": TaskId,
        "EventId": EventId,
        "SemVer4": SemVer4.parse,
        "VersionConstraint": VersionConstraint.parse,
        "SemanticUri": SemanticUri.parse,
        "SpaceId": SpaceId.parse,
        "SpacePath": SpacePath,
        "EnvHash": EnvHash,
        "HostPath": HostPath,
        "SnapshotGen": _cfg_validate_snapshot_gen_str,
        "int_key": cfg_validate_int_key,
        "SnapshotGen_key": _cfg_validate_snapshot_gen_str,
    }
)


def validate_strict_base64_str(raw_str: str) -> Optional[str]:
    """入 raw_str -> 驗無空白、嚴格 ASCII b64decode 並重編碼核對標準填充（無 I/O） -> 合法回 None，否則回錯誤字串。"""
    if any(ch.isspace() for ch in raw_str):
        return "invalid base64 whitespace."
    try:
        raw_b = base64.b64decode(raw_str.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
        return f"invalid base64 string: {exc}"
    if base64.b64encode(raw_b).decode("ascii") != raw_str:
        return "non-canonical base64 padding."
    return None


def cfg_normalize_json_numbers(item: JsonValue) -> JsonValue:
    """入 item: JsonValue -> 遞迴將有限整數值 float 轉 int，保留 bool 與 int 區別 -> 回 JsonValue。"""
    if type(item) is float and math.isfinite(item) and item.is_integer():
        return int(item)
    if isinstance(item, (list, tuple)):
        return [cfg_normalize_json_numbers(sub) for sub in item]
    if isinstance(item, Mapping):
        return {str(k): cfg_normalize_json_numbers(v) for k, v in item.items()}
    return item


def canonical_json_key(item: JsonValue) -> str:
    """入 item: JsonValue -> 正規化 float 後轉排序鍵禁 NaN JSON -> 回 str，含 NaN 拋 ValueError。"""
    return json.dumps(
        cfg_normalize_json_numbers(item),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )


# Why: 區分 Schema 損毀與值失配，防 not/anyOf/oneOf 吞沒循環 $ref 或危險正則錯誤。
class _CfgSchemaDefinitionError(YscbError):
    """Schema 損毀(循環 $ref、危險正則、超限)例外；禁被組合器吞沒。"""


class _CfgUnproductiveCycleError(YscbError):
    """Schema 遞迴無進展循環例外，防組合器誤吞循環。"""


@dataclass(slots=True)
class _CfgSchemaEvalCtx:
    """封裝 JSON Schema 遞迴評估之共享定義、預算、備忘錄與防環狀態。"""

    defs: JsonObject
    visits: int = 0
    memo: dict[tuple[object, int, str], Optional[str]] = field(default_factory=dict)
    pinned: list[object] = field(default_factory=list)
    in_progress: set[tuple[object, int, str]] = field(default_factory=set)


def _cfg_matches_single_json_type(val: JsonValue, expected_type: str) -> bool:
    """入 val, expected_type -> 以 type(val) 嚴格區分 bool 與 int/float -> 回匹配 bool。"""
    if expected_type == "null":
        return val is None
    if expected_type == "boolean":
        return type(val) is bool
    if expected_type == "integer":
        return type(val) is int
    if expected_type == "number":
        return type(val) in (int, float)
    if expected_type == "string":
        return type(val) is str
    if expected_type == "array":
        return isinstance(val, list)
    if expected_type == "object":
        return isinstance(val, Mapping)
    return True


def _cfg_deref_json_schema_with_key(
    schema: JsonObject,
    defs: JsonObject,
    depth: int = 0,
    pinned_out: Optional[list[object]] = None,
) -> tuple[JsonObject, object]:
    """入 schema, defs -> 深<=32 解 $ref 併 allOf -> 回 (節點, key) 或拋結構例外。"""
    cur = schema
    seen_refs: set[str] = set()
    sibling_layers: list[str] = []
    base_target: JsonObject = schema
    hops = 0
    while type(cur.get("$ref")) is str:
        if depth + hops > _CFG_MAX_SCHEMA_DEPTH or hops >= 24:
            raise _CfgSchemaDefinitionError(
                ErrorCode.CONFIG_INVALID,
                "Configuration schema exceeded maximum $ref resolution depth.",
            )
        ref_str = str(cur["$ref"])
        ref_name: Optional[str] = None
        if ref_str.startswith("#/$defs/"):
            ref_name = ref_str[len("#/$defs/") :]
        elif ref_str.startswith("#/definitions/"):
            ref_name = ref_str[len("#/definitions/") :]
        if ref_name is None or not isinstance(defs.get(ref_name), Mapping):
            raise _CfgSchemaDefinitionError(
                ErrorCode.CONFIG_INVALID,
                f"Unresolved $ref {ref_str!r} in configuration schema.",
            )
        if ref_name in seen_refs:
            raise _CfgSchemaDefinitionError(
                ErrorCode.CONFIG_INVALID,
                f"Cyclic $ref {ref_str!r} detected in configuration schema.",
            )
        seen_refs.add(ref_name)
        target = defs[ref_name]
        if not isinstance(target, Mapping):
            raise _CfgSchemaDefinitionError(
                ErrorCode.CONFIG_INVALID,
                f"Invalid non-object $ref target {ref_str!r} in configuration schema.",
            )
        base_target = target
        if pinned_out is not None:
            pinned_out.append(target)
        siblings = {k: v for k, v in cur.items() if k != "$ref"}
        functional_sibs = {k: v for k, v in siblings.items() if k not in ("description", "title")}
        if functional_sibs:
            sibling_layers.append(canonical_json_key(functional_sibs))
        if siblings:
            merged_ref: MutableJsonObject = dict(target)
            existing_all = merged_ref.get("allOf")
            all_list = list(existing_all) if isinstance(existing_all, list) else []
            all_list.append(siblings)
            merged_ref["allOf"] = all_list
            cur = merged_ref
        else:
            cur = target
        hops += 1
    if pinned_out is not None:
        pinned_out.append(base_target)
    key_obj: object = (id(base_target), tuple(sibling_layers)) if sibling_layers else id(base_target)
    return (cur, key_obj)


def _cfg_extract_json_schema_defaults_bounded(
    schema: JsonObject,
    defs: JsonObject,
    depth: int,
    active_keys: frozenset[object],
    budget: list[int],
    memo: Optional[dict[object, MutableJsonObject]] = None,
    pinned: Optional[list[object]] = None,
) -> MutableJsonObject:
    """入 schema, defs 與預算<=4096 -> 解 $ref 深拷貝 default -> 回 dict(超限回 {})。"""
    if depth > 16 or budget[0] > _CFG_MAX_SCHEMA_VISITS:
        return {}
    eff_memo: dict[object, MutableJsonObject] = memo if memo is not None else {}
    eff_pinned: list[object] = pinned if pinned is not None else []
    try:
        resolved, sc_key = _cfg_deref_json_schema_with_key(schema, defs, depth, eff_pinned)
    except YscbError:
        return {}
    eff_pinned.append(resolved)
    if sc_key in active_keys:
        return {}
    if sc_key in eff_memo:
        return cfg_clone_json_object(eff_memo[sc_key], label="config schema default")
    budget[0] += 1
    if budget[0] > _CFG_MAX_SCHEMA_VISITS:
        return {}
    next_active = active_keys | {sc_key}
    out: MutableJsonObject = {}
    top_def = resolved.get("default")
    if isinstance(top_def, Mapping):
        out = cfg_clone_json_object(top_def, label="config schema default")
    raw_parent_req = resolved.get("required")
    parent_req = {r for r in raw_parent_req if type(r) is str} if isinstance(raw_parent_req, list) else set()
    props = resolved.get("properties")
    if isinstance(props, Mapping):
        for prop_key, prop_sc in props.items():
            if type(prop_key) is not str or not isinstance(prop_sc, Mapping):
                continue
            if "default" in prop_sc:
                out[prop_key] = cfg_clone_json_value(prop_sc["default"], label=f"schema default {prop_key}")
                continue
            try:
                res_prop, _ = _cfg_deref_json_schema_with_key(prop_sc, defs, depth + 1, eff_pinned)
            except YscbError:
                continue
            if "default" in res_prop:
                out[prop_key] = cfg_clone_json_value(res_prop["default"], label=f"schema default {prop_key}")
            elif (
                (res_prop.get("type") == "object" or isinstance(res_prop.get("properties"), Mapping))
                and prop_key not in out
                and prop_key not in parent_req
            ):
                sub_defs = _cfg_extract_json_schema_defaults_bounded(
                    prop_sc, defs, depth + 1, next_active, budget, eff_memo, eff_pinned
                )
                req_list = res_prop.get("required", ())
                has_unfilled_req = isinstance(req_list, list) and any(
                    type(r) is str and r not in sub_defs for r in req_list
                )
                if sub_defs and not has_unfilled_req:
                    out[prop_key] = sub_defs
    if budget[0] <= _CFG_MAX_SCHEMA_VISITS and depth <= 16:
        eff_memo[sc_key] = cfg_clone_json_object(out, label="config schema default")
    return out


def extract_json_schema_defaults(schema: JsonObject, defs: JsonObject) -> MutableJsonObject:
    """入 schema, defs -> 非 Mapping 回 {}，否則有界提取 default -> 回深拷貝 MutableJsonObject。"""
    if not isinstance(schema, Mapping) or not isinstance(defs, Mapping):
        return {}
    return _cfg_extract_json_schema_defaults_bounded(schema, defs, 0, frozenset(), [0])


def _cfg_validate_json_schema_node_ctx(
    val: JsonValue,
    raw_schema: JsonObject | bool,
    ptr: str,
    depth: int,
    ctx: _CfgSchemaEvalCtx,
) -> None:
    """入 val、raw_schema 與上下文 -> 解 $ref 攔深>32/節點>4096/循環快取 -> 違規拋 YscbError。"""
    loc = ptr or "/"
    if depth > _CFG_MAX_SCHEMA_DEPTH:
        raise _CfgSchemaDefinitionError(
            ErrorCode.CONFIG_INVALID,
            f"Config violation at '{loc}': schema or payload nesting exceeded maximum depth ({_CFG_MAX_SCHEMA_DEPTH}).",
        )
    if type(raw_schema) is bool:
        if raw_schema is False:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': schema forbids value (false).")
        return
    schema, schema_key = _cfg_deref_json_schema_with_key(raw_schema, ctx.defs, depth, ctx.pinned)
    ctx.pinned.append(schema)
    memo_key = (schema_key, id(val), ptr)
    if memo_key in ctx.memo:
        cached_err = ctx.memo[memo_key]
        if cached_err is None:
            return
        raise YscbError(ErrorCode.CONFIG_INVALID, cached_err)
    if memo_key in ctx.in_progress:
        raise _CfgUnproductiveCycleError(
            ErrorCode.CONFIG_INVALID,
            f"Config violation at '{loc}': unproductive recursive schema cycle.",
        )
    ctx.visits += 1
    if ctx.visits > _CFG_MAX_SCHEMA_VISITS:
        raise _CfgSchemaDefinitionError(
            ErrorCode.CONFIG_INVALID,
            f"Config violation at '{loc}': schema validation exceeded maximum node budget ({_CFG_MAX_SCHEMA_VISITS}).",
        )
    ctx.in_progress.add(memo_key)
    try:
        _cfg_validate_json_schema_node_body(val, schema, ptr, loc, depth, ctx)
    except (_CfgSchemaDefinitionError, _CfgUnproductiveCycleError):
        raise
    except YscbError as exc:
        ctx.memo[memo_key] = exc.detail.message
        raise
    finally:
        ctx.in_progress.discard(memo_key)
    ctx.memo[memo_key] = None


def cfg_validate_json_schema_node(
    val: JsonValue,
    raw_schema: JsonObject | bool,
    defs: JsonObject,
    ptr: str,
    depth: int = 0,
) -> None:
    """入 val, raw_schema, defs, ptr -> 建立評估上下文執行有界 JSON Schema 驗證 -> 違規拋 YscbError。"""
    _cfg_validate_json_schema_node_ctx(val, raw_schema, ptr, depth, _CfgSchemaEvalCtx(defs=defs))


def _cfg_validate_combinators(
    val: JsonValue,
    schema: JsonObject,
    ptr: str,
    loc: str,
    depth: int,
    ctx: _CfgSchemaEvalCtx,
) -> None:
    """驗 not / allOf / anyOf / oneOf 組合器約束，保留結構損毀與無進展循環例外不吞沒。"""
    not_sc = schema.get("not")
    if isinstance(not_sc, Mapping) or type(not_sc) is bool:
        matched_not = False
        saw_not_cycle = False
        try:
            _cfg_validate_json_schema_node_ctx(val, not_sc, ptr, depth + 1, ctx)
            matched_not = True
        except _CfgSchemaDefinitionError:
            raise
        except _CfgUnproductiveCycleError:
            saw_not_cycle = True
        except YscbError:
            pass
        if saw_not_cycle:
            raise _CfgUnproductiveCycleError(
                ErrorCode.CONFIG_INVALID,
                f"Config violation at '{loc}': unproductive recursive cycle inside 'not' schema.",
            )
        if matched_not:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': value matched forbidden 'not' schema.")

    comb_list = schema.get("allOf")
    if isinstance(comb_list, list):
        for sub_sc in comb_list:
            if isinstance(sub_sc, Mapping) or type(sub_sc) is bool:
                _cfg_validate_json_schema_node_ctx(val, sub_sc, ptr, depth + 1, ctx)

    any_of = schema.get("anyOf")
    if isinstance(any_of, list):
        matched_any = False
        saw_any_cycle = False
        for branch in any_of:
            if branch is True:
                matched_any = True
                break
            if branch is False or not isinstance(branch, Mapping):
                continue
            try:
                _cfg_validate_json_schema_node_ctx(val, branch, ptr, depth + 1, ctx)
                matched_any = True
                break
            except _CfgSchemaDefinitionError:
                raise
            except _CfgUnproductiveCycleError:
                saw_any_cycle = True
            except YscbError:
                pass
        if not matched_any:
            err_cls = _CfgUnproductiveCycleError if saw_any_cycle else YscbError
            raise err_cls(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': value {val!r} did not match anyOf schema.")

    one_of = schema.get("oneOf")
    if isinstance(one_of, list):
        match_cnt = 0
        saw_one_cycle = False
        for branch in one_of:
            if branch is True:
                match_cnt += 1
                continue
            if branch is False or not isinstance(branch, Mapping):
                continue
            try:
                _cfg_validate_json_schema_node_ctx(val, branch, ptr, depth + 1, ctx)
                match_cnt += 1
            except _CfgSchemaDefinitionError:
                raise
            except _CfgUnproductiveCycleError:
                saw_one_cycle = True
            except YscbError:
                pass
        if match_cnt != 1:
            err_cls = _CfgUnproductiveCycleError if saw_one_cycle else YscbError
            raise err_cls(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': value {val!r} matched {match_cnt} oneOf branches (expected 1).")

def _cfg_validate_number_constraints(val: int | float, schema: JsonObject, loc: str) -> None:
    """驗數值範圍與 Decimal 精度 multipleOf 約束，違規拋 YscbError。"""
    min_v = schema.get("minimum")
    max_v = schema.get("maximum")
    ex_min = schema.get("exclusiveMinimum")
    ex_max = schema.get("exclusiveMaximum")
    mult_of = schema.get("multipleOf")
    if type(min_v) in (int, float) and val < min_v:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} < minimum {min_v}.")
    if type(max_v) in (int, float) and val > max_v:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} > maximum {max_v}.")
    if type(ex_min) in (int, float) and val <= ex_min:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} <= exclusiveMinimum {ex_min}.")
    if type(ex_max) in (int, float) and val >= ex_max:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} >= exclusiveMaximum {ex_max}.")
    if type(mult_of) in (int, float) and math.isfinite(mult_of) and mult_of > 0:
        if type(val) is int and type(mult_of) is int:
            if val % mult_of != 0:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} is not a multipleOf {mult_of}.")
            return
        if not math.isfinite(val):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} is not a multipleOf {mult_of}.")
        try:
            with decimal.localcontext() as dctx:
                dctx.prec = 64
                d_val = decimal.Decimal(str(val))
                d_mult = decimal.Decimal(str(mult_of))
                rem = abs(d_val % d_mult)
                tol = decimal.Decimal("1e-9") * d_mult
                is_mult = rem <= tol or abs(rem - d_mult) <= tol
        except (ArithmeticError, ValueError) as exc:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Config violation at '{loc}': {val} is not a multipleOf {mult_of}.",
            ) from exc
        if not is_mult:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} is not a multipleOf {mult_of}.")


def _cfg_validate_string_constraints(val: str, schema: JsonObject, loc: str) -> None:
    """驗字串長度、有界正則、嚴格 Base64 與 x-yscb-vo 值物件約束。"""
    min_l = schema.get("minLength")
    max_l = schema.get("maxLength")
    if type(min_l) is int and len(val) < min_l:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': string shorter than minLength {min_l}.")
    if type(max_l) is int and len(val) > max_l:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': string longer than maxLength {max_l}.")
    raw_pat = schema.get("pattern")
    if type(raw_pat) is str:
        if len(raw_pat) > _CFG_MAX_REGEX_PATTERN_LEN:
            raise _CfgSchemaDefinitionError(
                ErrorCode.CONFIG_INVALID,
                f"Oversized regex pattern (>{_CFG_MAX_REGEX_PATTERN_LEN} chars) at '{loc}'.",
            )
        try:
            compiled_pat = re.compile(raw_pat)
        except re.error as exc:
            raise _CfgSchemaDefinitionError(ErrorCode.CONFIG_INVALID, f"Invalid regex pattern at '{loc}': {exc}") from exc
        if compiled_pat.search(val) is None:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': string {val!r} does not match pattern {raw_pat!r}.")
    if schema.get("contentEncoding") == "base64":
        b64_err = validate_strict_base64_str(val)
        if b64_err is not None:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {b64_err}")
    vo_tag = schema.get("x-yscb-vo")
    if type(vo_tag) is str and vo_tag in SCHEMA_VO_VALIDATORS:
        try:
            SCHEMA_VO_VALIDATORS[vo_tag](val)
        except (TypeError, ValueError) as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': invalid {vo_tag} {val!r}: {exc}") from exc


def _cfg_validate_array_constraints(
    val: list[JsonValue],
    schema: JsonObject,
    ptr: str,
    loc: str,
    depth: int,
    ctx: _CfgSchemaEvalCtx,
) -> None:
    """驗陣列長度、uniqueItems、prefixItems 與 items 約束。"""
    min_i = schema.get("minItems")
    max_i = schema.get("maxItems")
    if type(min_i) is int and len(val) < min_i:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': array has fewer than {min_i} items.")
    if type(max_i) is int and len(val) > max_i:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': array exceeds {max_i} items.")
    if schema.get("uniqueItems") is True:
        seen_u: set[str] = set()
        for item_u in val:
            uk = canonical_json_key(item_u)
            if uk in seen_u:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': duplicate array item violates uniqueItems.")
            seen_u.add(uk)
    pfx_items = schema.get("prefixItems")
    if isinstance(pfx_items, list):
        if schema.get("items") is False and len(val) > len(pfx_items):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': tuple array exceeds {len(pfx_items)} elements.")
        for idx, (sub_v, sub_s) in enumerate(zip(val, pfx_items)):
            if isinstance(sub_s, Mapping) or type(sub_s) is bool:
                _cfg_validate_json_schema_node_ctx(sub_v, sub_s, f"{ptr}/{idx}", depth + 1, ctx)
    items_sc = schema.get("items")
    if items_sc is False and not isinstance(pfx_items, list) and len(val) > 0:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': non-empty array rejected by items: false.")
    if isinstance(items_sc, Mapping):
        start_i = len(pfx_items) if isinstance(pfx_items, list) else 0
        for idx in range(start_i, len(val)):
            _cfg_validate_json_schema_node_ctx(val[idx], items_sc, f"{ptr}/{idx}", depth + 1, ctx)

def _cfg_validate_object_constraints(
    val: Mapping[str, JsonValue],
    schema: JsonObject,
    ptr: str,
    loc: str,
    depth: int,
    ctx: _CfgSchemaEvalCtx,
) -> None:
    """驗物件屬性數、必填鍵、propertyNames、properties、patternProperties 與 additionalProperties。"""
    min_p = schema.get("minProperties")
    max_p = schema.get("maxProperties")
    if type(min_p) is int and len(val) < min_p:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': object has fewer than {min_p} properties.")
    if type(max_p) is int and len(val) > max_p:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': object exceeds {max_p} properties.")
    req_keys = schema.get("required")
    if isinstance(req_keys, list):
        for rk in req_keys:
            if type(rk) is str and rk not in val:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': missing required property {rk!r}.")
    prop_names_sc = schema.get("propertyNames")
    props = schema.get("properties")
    props_map = props if isinstance(props, Mapping) else {}
    pat_props = schema.get("patternProperties")
    pat_props_list: list[tuple[re.Pattern[str], JsonObject | bool]] = []
    if isinstance(pat_props, Mapping):
        for p_rx_raw, p_rx_sc in pat_props.items():
            if type(p_rx_raw) is str and (isinstance(p_rx_sc, Mapping) or type(p_rx_sc) is bool):
                if len(p_rx_raw) > _CFG_MAX_REGEX_PATTERN_LEN:
                    raise _CfgSchemaDefinitionError(
                        ErrorCode.CONFIG_INVALID,
                        f"Oversized patternProperties regex (>{_CFG_MAX_REGEX_PATTERN_LEN} chars) at '{loc}'.",
                    )
                try:
                    pat_props_list.append((re.compile(p_rx_raw), p_rx_sc))
                except re.error as exc:
                    raise _CfgSchemaDefinitionError(
                        ErrorCode.CONFIG_INVALID,
                        f"Invalid patternProperties regex at '{loc}': {exc}",
                    ) from exc
    add_props = schema.get("additionalProperties", True)
    for k, v in val.items():
        child_ptr = f"{ptr}/{k}"
        if (isinstance(prop_names_sc, Mapping) or type(prop_names_sc) is bool) and type(k) is str:
            _cfg_validate_json_schema_node_ctx(k, prop_names_sc, child_ptr, depth + 1, ctx)
        matched_prop_or_pat = False
        if k in props_map:
            matched_prop_or_pat = True
            p_sc = props_map[k]
            if isinstance(p_sc, Mapping) or type(p_sc) is bool:
                _cfg_validate_json_schema_node_ctx(v, p_sc, child_ptr, depth + 1, ctx)
        if type(k) is str and pat_props_list:
            for comp_rx, rx_sc in pat_props_list:
                if comp_rx.search(k) is not None:
                    matched_prop_or_pat = True
                    _cfg_validate_json_schema_node_ctx(v, rx_sc, child_ptr, depth + 1, ctx)
        if not matched_prop_or_pat:
            if add_props is False:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': unknown configuration property {k!r}.")
            if isinstance(add_props, Mapping):
                _cfg_validate_json_schema_node_ctx(v, add_props, child_ptr, depth + 1, ctx)


def _cfg_validate_json_schema_node_body(
    val: JsonValue,
    schema: JsonObject,
    ptr: str,
    loc: str,
    depth: int,
    ctx: _CfgSchemaEvalCtx,
) -> None:
    """入 schema, val 與上下文 -> 線性分派 const/enum、組合器、型別與各型別細部約束 -> 違規拋 YscbError。"""
    if "const" in schema:
        expected_c = schema["const"]
        if type(val) is not type(expected_c) or val != expected_c:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': expected const {expected_c!r}.")
    raw_enum = schema.get("enum")
    if isinstance(raw_enum, list):
        if not any(type(val) is type(ev) and val == ev for ev in raw_enum):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': value {val!r} not in enum {raw_enum!r}.")
    _cfg_validate_combinators(val, schema, ptr, loc, depth, ctx)
    raw_type = schema.get("type")
    if type(raw_type) is str:
        if not _cfg_matches_single_json_type(val, raw_type):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': expected JSON type '{raw_type}', got {type(val).__name__}.")
    elif isinstance(raw_type, list) and raw_type:
        type_names = [t for t in raw_type if type(t) is str]
        if type_names and not any(_cfg_matches_single_json_type(val, t) for t in type_names):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': expected JSON type in {type_names!r}, got {type(val).__name__}.")
    if type(val) in (int, float):
        _cfg_validate_number_constraints(val, schema, loc)
    elif type(val) is str:
        _cfg_validate_string_constraints(val, schema, loc)
    elif isinstance(val, list):
        _cfg_validate_array_constraints(val, schema, ptr, loc, depth, ctx)
    elif isinstance(val, Mapping):
        _cfg_validate_object_constraints(val, schema, ptr, loc, depth, ctx)


def _cfg_expand_active_schema_nodes(
    nodes: Sequence[tuple[Mapping[str, JsonValue], JsonObject]],
) -> tuple[tuple[Mapping[str, JsonValue], JsonObject], ...]:
    """入 (schema, defs) 序列 -> 4096 預算內 DFS 展開 $ref 與組合器 -> 回 tuple，超限拋 YscbError。"""
    expanded: list[tuple[Mapping[str, JsonValue], JsonObject]] = []
    visited_keys: set[tuple[int, int]] = set()
    visits = 0
    for start_node, defs in nodes:
        stack: list[tuple[Mapping[str, JsonValue], frozenset[str]]] = [(start_node, frozenset())]
        while stack:
            cur_n, seen_refs = stack.pop()
            v_key = (id(cur_n), id(defs))
            if v_key in visited_keys:
                continue
            visited_keys.add(v_key)
            visits += 1
            if visits > _CFG_MAX_SCHEMA_VISITS:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Configuration schema expansion exceeded maximum node budget ({_CFG_MAX_SCHEMA_VISITS}).",
                )
            expanded.append((cur_n, defs))
            ref = cur_n.get("$ref")
            if type(ref) is str and (ref.startswith("#/$defs/") or ref.startswith("#/definitions/")):
                ref_name = ref.split("/", 2)[-1]
                if ref_name not in seen_refs:
                    ref_target = defs.get(ref_name)
                    if isinstance(ref_target, Mapping):
                        stack.append((ref_target, seen_refs | {ref_name}))
            for combo_k in ("anyOf", "oneOf", "allOf"):
                branches = cur_n.get(combo_k)
                if isinstance(branches, Sequence) and not isinstance(branches, (str, bytes)):
                    for br in branches:
                        if isinstance(br, Mapping):
                            stack.append((br, seen_refs))
    return tuple(expanded)


def _cfg_extract_literal_schema_props_from_doc(sc: Optional[JsonObject]) -> frozenset[str]:
    """入可選 sc -> 展開根 $ref/組合器取含 '.' 屬性名 -> 回 frozenset[str] 或拋錯。"""
    if not isinstance(sc, Mapping):
        return frozenset()
    raw_defs = sc.get("$defs")
    if not isinstance(raw_defs, Mapping):
        raw_defs = sc.get("definitions")
    defs_map: JsonObject = raw_defs if isinstance(raw_defs, Mapping) else {}
    found: set[str] = set()
    for node_sc, _d in _cfg_expand_active_schema_nodes(((sc, defs_map),)):
        props = node_sc.get("properties")
        if isinstance(props, Mapping):
            for k in props.keys():
                if type(k) is str and "." in k:
                    found.add(k)
    return frozenset(found)


def cfg_extract_schema_defaults_and_literals(
    disk_schema: Optional[JsonObject],
) -> tuple[MutableJsonObject, frozenset[str]]:
    """入可選 disk_schema -> 提取 default 基底層與含 '.' 字面屬性集 -> 回 (defaults, lit_props)。"""
    if not isinstance(disk_schema, Mapping):
        return ({}, frozenset())
    try:
        lit_props = _cfg_extract_literal_schema_props_from_doc(disk_schema)
    except YscbError:
        lit_props = frozenset()
    raw_defs = disk_schema.get("$defs")
    if not isinstance(raw_defs, Mapping):
        raw_defs = disk_schema.get("definitions")
    defs_map: JsonObject = raw_defs if isinstance(raw_defs, Mapping) else {}
    return (extract_json_schema_defaults(disk_schema, defs_map), lit_props)
