"""組態機密路徑收集、合併層遮罩與本機層機密剝離引擎。

職責邊界：
- 負責：從 `@dataclass` 欄位與 JSON Schema 收集 `writeOnly`/`x-yscb-secret` 路徑，執行合併層脫敏（`cfg_redact_merged_node`）與本機覆寫層機密剝離（`cfg_strip_local_secrets`）。
- 不負責：組態檔磁碟讀寫、Schema 驗證與 `.tmpl` 部署。
"""

from __future__ import annotations

import collections.abc as cabc
from dataclasses import dataclass
import dataclasses
import re
import types
from typing import Annotated, Final, Mapping, Optional, Sequence, TypeAlias, Union, get_args, get_origin

from core.foundation.codec import (
    SECRET_FIELD_METADATA_KEY,
    SchemaExporter,
    resolve_dataclass_init_hints,
)
from core.foundation.errors import YscbError
from core.foundation.json_strict import JsonObject, JsonValue, MutableJsonObject
from core.foundation.profiler import is_sensitive_key, redact_sensitive_value
from core.metadata.config.schema_validator import (
    _CFG_MAX_REGEX_PATTERN_LEN,
    _CFG_MAX_SCHEMA_DEPTH,
    _CFG_MAX_SCHEMA_VISITS,
    _cfg_expand_active_schema_nodes,
)

_CFG_REDACTED_LITERAL: Final[str] = "[REDACTED]"
_CfgSecretPathToken: TypeAlias = tuple[bool, str]
_CfgSecretPath: TypeAlias = tuple[_CfgSecretPathToken, ...]


def _cfg_walk_type_hint_secret_paths(
    hint_tp: object,
    prefix: _CfgSecretPath,
    out: set[_CfgSecretPath],
    ancestors: frozenset[type[object]],
    depth: int = 0,
) -> None:
    """入 hint_tp, prefix, ancestors -> 深<=24 展開 Union/容器與 dataclass -> 機密路徑寫入 out。"""
    if depth > 24 or hint_tp is None:
        return
    orig = get_origin(hint_tp)
    if orig is Annotated:
        args = get_args(hint_tp)
        if args:
            _cfg_walk_type_hint_secret_paths(args[0], prefix, out, ancestors, depth + 1)
        return
    if orig is Union or orig is types.UnionType:
        for arg in get_args(hint_tp):
            if arg is not type(None):
                _cfg_walk_type_hint_secret_paths(arg, prefix, out, ancestors, depth + 1)
        return
    if orig is tuple:
        t_args = get_args(hint_tp)
        if t_args and Ellipsis not in t_args:
            for idx_t, arg in enumerate(t_args):
                _cfg_walk_type_hint_secret_paths(arg, (*prefix, (True, f"idx:{idx_t}")), out, ancestors, depth + 1)
            return
        wild_t_prefix = (*prefix, (True, "idx:*"))
        for arg in t_args:
            if arg is not Ellipsis:
                _cfg_walk_type_hint_secret_paths(arg, wild_t_prefix, out, ancestors, depth + 1)
        return
    if orig in (list, Sequence, cabc.Sequence, set, frozenset):
        wild_prefix = (*prefix, (True, "idx:*"))
        for arg in get_args(hint_tp):
            if arg is not Ellipsis:
                _cfg_walk_type_hint_secret_paths(arg, wild_prefix, out, ancestors, depth + 1)
        return
    if orig in (dict, Mapping, cabc.Mapping):
        args = get_args(hint_tp)
        if len(args) == 2:
            _cfg_walk_type_hint_secret_paths(args[1], (*prefix, (True, "")), out, ancestors, depth + 1)
        return
    target_tp = orig if isinstance(orig, type) else hint_tp
    if isinstance(target_tp, type) and dataclasses.is_dataclass(target_tp):
        _cfg_collect_dataclass_secret_paths(target_tp, prefix, out, ancestors)


def _cfg_collect_dataclass_secret_paths(
    schema_cls: type[object],
    prefix: _CfgSecretPath,
    out: set[_CfgSecretPath],
    ancestors: frozenset[type[object]],
) -> None:
    """入 schema_cls, prefix, ancestors -> 掃 SECRET_FIELD_METADATA_KEY 與型別 -> 寫入 out。"""
    if not isinstance(schema_cls, type) or not dataclasses.is_dataclass(schema_cls) or schema_cls in ancestors:
        return
    next_ancestors = ancestors | {schema_cls}
    try:
        hints = resolve_dataclass_init_hints(schema_cls)
    except YscbError:
        hints = {}
    for fld in dataclasses.fields(schema_cls):
        fp = (*prefix, (False, fld.name))
        if fld.metadata.get(SECRET_FIELD_METADATA_KEY) is True:
            out.add(fp)
        hint_tp = hints.get(fld.name)
        if hint_tp is not None:
            _cfg_walk_type_hint_secret_paths(hint_tp, fp, out, next_ancestors, 0)


def _cfg_collect_schema_secret_paths(
    node: Mapping[str, JsonValue],
    defs: JsonObject,
    prefix: _CfgSecretPath,
    out: set[_CfgSecretPath],
    depth: int = 0,
    seen_refs: frozenset[str] = frozenset(),
    budget: Optional[list[int]] = None,
    memo: Optional[set[tuple[int, _CfgSecretPath]]] = None,
) -> None:
    """入 node, defs -> 有界收集 writeOnly/x-yscb-secret(超限萬用遮罩) -> 寫入 out 回 None。"""
    eff_budget = budget if budget is not None else [0]
    eff_memo = memo if memo is not None else set()
    memo_k = (id(node), prefix)
    if memo_k in eff_memo:
        return
    eff_memo.add(memo_k)
    eff_budget[0] += 1
    if depth > _CFG_MAX_SCHEMA_DEPTH or eff_budget[0] > _CFG_MAX_SCHEMA_VISITS:
        out.add(prefix if prefix else ((True, ""),))
        return
    ref = node.get("$ref")
    if type(ref) is str and (ref.startswith("#/$defs/") or ref.startswith("#/definitions/")):
        ref_name = ref.split("/", 2)[-1]
        if ref_name not in seen_refs:
            ref_target = defs.get(ref_name)
            if isinstance(ref_target, Mapping):
                _cfg_collect_schema_secret_paths(
                    ref_target, defs, prefix, out, depth + 1, seen_refs | {ref_name}, eff_budget, eff_memo
                )
    if (node.get("writeOnly") is True or node.get("x-yscb-secret") is True) and prefix:
        out.add(prefix)
    for combo_key in ("anyOf", "oneOf", "allOf"):
        branches = node.get(combo_key)
        if isinstance(branches, Sequence) and not isinstance(branches, (str, bytes)):
            for br in branches:
                if isinstance(br, Mapping):
                    _cfg_collect_schema_secret_paths(br, defs, prefix, out, depth + 1, seen_refs, eff_budget, eff_memo)
    props = node.get("properties")
    if isinstance(props, Mapping):
        for pk, pv in props.items():
            if type(pk) is str and isinstance(pv, Mapping):
                _cfg_collect_schema_secret_paths(
                    pv, defs, (*prefix, (False, pk)), out, depth + 1, seen_refs, eff_budget, eff_memo
                )
    prefix_items = node.get("prefixItems")
    has_prefix_items = isinstance(prefix_items, Sequence) and not isinstance(prefix_items, (str, bytes))
    if has_prefix_items and isinstance(prefix_items, Sequence):
        for idx_p, p_item in enumerate(prefix_items):
            if isinstance(p_item, Mapping):
                _cfg_collect_schema_secret_paths(
                    p_item, defs, (*prefix, (True, f"idx:{idx_p}")), out, depth + 1, seen_refs, eff_budget, eff_memo
                )
    items_node = node.get("items")
    if isinstance(items_node, Mapping):
        items_tok = (
            f"idx>={len(prefix_items)}" if (has_prefix_items and isinstance(prefix_items, Sequence)) else "idx:*"
        )
        _cfg_collect_schema_secret_paths(
            items_node, defs, (*prefix, (True, items_tok)), out, depth + 1, seen_refs, eff_budget, eff_memo
        )
    pat_props = node.get("patternProperties")
    if isinstance(pat_props, Mapping):
        for pat_key, pat_sc in pat_props.items():
            if type(pat_key) is str and isinstance(pat_sc, Mapping):
                safe_tok = pat_key if len(pat_key) <= _CFG_MAX_REGEX_PATTERN_LEN else ""
                _cfg_collect_schema_secret_paths(
                    pat_sc, defs, (*prefix, (True, safe_tok)), out, depth + 1, seen_refs, eff_budget, eff_memo
                )
    add_props = node.get("additionalProperties")
    if isinstance(add_props, Mapping):
        _cfg_collect_schema_secret_paths(
            add_props, defs, (*prefix, (True, "")), out, depth + 1, seen_refs, eff_budget, eff_memo
        )


def _cfg_matches_secret_token(is_wild: bool, tok: str, seg: Optional[str | int]) -> bool:
    """入 is_wild, tok, seg -> 比對字面鍵、idx 規則或正則(re.error 回 True) -> 回匹配 bool。"""
    if not is_wild:
        return type(seg) is str and seg == tok
    if not tok:
        return type(seg) is str or seg is None
    if tok == "idx:*":
        return type(seg) is int or seg is None
    if tok.startswith("idx:"):
        return type(seg) is int and seg == int(tok[4:])
    if tok.startswith("idx>="):
        return type(seg) is int and seg >= int(tok[5:])
    if type(seg) is not str:
        return False
    try:
        return re.search(tok, seg) is not None
    except re.error:
        return True


def _cfg_matches_secret_path(
    secret_paths: frozenset[_CfgSecretPath],
    actual_path: tuple[Optional[str | int], ...],
) -> bool:
    """入 secret_paths, actual_path -> 比對非空等長路徑各段是否匹配 token -> 回匹配 bool。"""
    n = len(actual_path)
    if n == 0 or not secret_paths:
        return False
    for sp in secret_paths:
        if len(sp) != n:
            continue
        if all(_cfg_matches_secret_token(is_wild, tok, seg) for (is_wild, tok), seg in zip(sp, actual_path)):
            return True
    return False


def _cfg_mask_secret_leaf(val: JsonValue) -> JsonValue:
    """入 val: JsonValue -> 保留 None 與 ''，其餘替換為 '[REDACTED]' -> 回遮罩 JsonValue。"""
    if val is None:
        return None
    if type(val) is str and not val:
        return ""
    return _CFG_REDACTED_LITERAL


def _cfg_advance_schema_for_prop(
    expanded_nodes: Sequence[tuple[Mapping[str, JsonValue], JsonObject]],
    prop_key: str,
) -> tuple[tuple[Mapping[str, JsonValue], JsonObject], ...]:
    """入展開 Schema 與 prop_key -> 取命中屬性/pattern/additional 展開 -> 回 tuple 或拋錯。"""
    next_nodes: list[tuple[Mapping[str, JsonValue], JsonObject]] = []
    for sc_node, defs in expanded_nodes:
        props = sc_node.get("properties")
        if isinstance(props, Mapping) and isinstance(props.get(prop_key), Mapping):
            child_p = props[prop_key]
            if isinstance(child_p, Mapping):
                next_nodes.append((child_p, defs))
        pat_props = sc_node.get("patternProperties")
        if isinstance(pat_props, Mapping):
            for pat_k, pat_sc in pat_props.items():
                if type(pat_k) is str and isinstance(pat_sc, Mapping):
                    if len(pat_k) > _CFG_MAX_REGEX_PATTERN_LEN:
                        next_nodes.append((pat_sc, defs))
                        continue
                    try:
                        if re.search(pat_k, prop_key) is not None:
                            next_nodes.append((pat_sc, defs))
                    except re.error:
                        next_nodes.append((pat_sc, defs))
        add_props = sc_node.get("additionalProperties")
        if isinstance(add_props, Mapping):
            next_nodes.append((add_props, defs))
    return _cfg_expand_active_schema_nodes(next_nodes)


def _cfg_advance_schema_for_index(
    expanded_nodes: Sequence[tuple[Mapping[str, JsonValue], JsonObject]],
    idx: int,
) -> tuple[tuple[Mapping[str, JsonValue], JsonObject], ...]:
    """入展開 Schema 與 idx: int -> 取 prefixItems[idx] 或 items 展開 -> 回 tuple，超限拋 YscbError。"""
    next_nodes: list[tuple[Mapping[str, JsonValue], JsonObject]] = []
    for sc_node, defs in expanded_nodes:
        p_items = sc_node.get("prefixItems")
        if isinstance(p_items, Sequence) and not isinstance(p_items, (str, bytes)):
            if idx < len(p_items):
                pi = p_items[idx]
                if isinstance(pi, Mapping):
                    next_nodes.append((pi, defs))
                continue
        items_sc = sc_node.get("items")
        if isinstance(items_sc, Mapping):
            next_nodes.append((items_sc, defs))
    return _cfg_expand_active_schema_nodes(next_nodes)


def _cfg_is_dotted_key_secret_by_schema_or_path(
    raw_key: str,
    parent_path: tuple[Optional[str | int], ...],
    parent_schemas: tuple[tuple[Mapping[str, JsonValue], JsonObject], ...],
    secret_paths: frozenset[_CfgSecretPath],
) -> bool:
    """入 raw_key, parent_path, Schema -> 驗路徑或推進 Schema 查機密標記 -> 回 bool 或拋錯。"""
    segs = tuple(s for s in raw_key.split(".") if s)
    if len(segs) < 2:
        return False
    virtual_path = (*parent_path, *segs)
    if _cfg_matches_secret_path(secret_paths, virtual_path) or is_sensitive_key(segs[-1]):
        return True
    cur_sc = parent_schemas
    for seg in segs:
        if not cur_sc:
            break
        cur_sc = _cfg_advance_schema_for_prop(cur_sc, seg)
        if any(sc_n.get("writeOnly") is True or sc_n.get("x-yscb-secret") is True for sc_n, _defs in cur_sc):
            return True
    return False


@dataclass(frozen=True, slots=True)
class _CfgSecretWalkCtx:
    """封裝組態樹機密遮罩與本機機密剝離走訪之共享上下文（無 I/O）。"""

    secret_paths: frozenset[_CfgSecretPath]
    literal_schema_props: frozenset[str] = frozenset()


def _cfg_is_secret_node(
    path: tuple[Optional[str | int], ...],
    active_schemas: tuple[tuple[Mapping[str, JsonValue], JsonObject], ...],
    ctx: _CfgSecretWalkCtx,
) -> bool:
    """入節點路徑、活躍 Schema 與上下文 -> 判定是否觸發 Schema 機密標記、機密路徑或敏感鍵名 -> 回 bool。"""
    is_sc_secret = bool(path) and any(
        sc_n.get("writeOnly") is True or sc_n.get("x-yscb-secret") is True
        for sc_n, _defs in active_schemas
    )
    return (
        is_sc_secret
        or _cfg_matches_secret_path(ctx.secret_paths, path)
        or (bool(path) and type(path[-1]) is str and is_sensitive_key(path[-1]))
    )


def _cfg_is_dotted_secret_entry(
    k_str: str,
    depth: int,
    path: tuple[Optional[str | int], ...],
    active_schemas: tuple[tuple[Mapping[str, JsonValue], JsonObject], ...],
    ctx: _CfgSecretWalkCtx,
) -> bool:
    """入鍵名、深度、路徑與 Schema -> 判定非頂層字面屬性之點號鍵是否指向機密欄位 -> 回 bool。"""
    return (
        "." in k_str
        and not (depth == 0 and k_str in ctx.literal_schema_props)
        and _cfg_is_dotted_key_secret_by_schema_or_path(k_str, path, active_schemas, ctx.secret_paths)
    )


def _cfg_redact_walk(
    val: JsonValue,
    path: tuple[Optional[str | int], ...],
    depth: int,
    active_schemas: tuple[tuple[Mapping[str, JsonValue], JsonObject], ...],
    ctx: _CfgSecretWalkCtx,
) -> JsonValue:
    """入 val、路徑、深度與上下文 -> 遞迴遮罩機密節點並放行非機密覆寫 -> 回脫敏 JsonValue。"""
    if depth > 64:
        return _CFG_REDACTED_LITERAL
    if _cfg_is_secret_node(path, active_schemas, ctx):
        return _cfg_mask_secret_leaf(val)
    if isinstance(val, Mapping):
        out_map: MutableJsonObject = {}
        for k, v in val.items():
            k_str = k if type(k) is str else str(k)
            if _cfg_is_dotted_secret_entry(k_str, depth, path, active_schemas, ctx):
                out_map[k_str] = _cfg_mask_secret_leaf(v)
                continue
            child_schemas = _cfg_advance_schema_for_prop(active_schemas, k_str) if active_schemas else ()
            out_map[k_str] = _cfg_redact_walk(v, (*path, k_str), depth + 1, child_schemas, ctx)
        return out_map
    if isinstance(val, list):
        return [
            _cfg_redact_walk(
                item,
                (*path, idx_item),
                depth + 1,
                _cfg_advance_schema_for_index(active_schemas, idx_item) if active_schemas else (),
                ctx,
            )
            for idx_item, item in enumerate(val)
        ]
    return redact_sensitive_value(val)


# Why: 僅對 Schema 機密標記、點號私密鍵、敏感鍵名與內嵌機密字串遮罩，放行 config.local 非機密覆寫明文可見。
def cfg_redact_merged_node(
    val: JsonValue,
    secret_paths: frozenset[_CfgSecretPath],
    path: tuple[Optional[str | int], ...],
    depth: int = 0,
    active_schemas: tuple[tuple[Mapping[str, JsonValue], JsonObject], ...] = (),
    literal_schema_props: frozenset[str] = frozenset(),
) -> JsonValue:
    """入 val 與機密集 -> 遞迴遮罩深>64、Schema 機密標記與敏感項（放行非機密 local 覆寫）-> 回脫敏 JsonValue。"""
    ctx = _CfgSecretWalkCtx(secret_paths=secret_paths, literal_schema_props=literal_schema_props)
    return _cfg_redact_walk(val, path, depth, active_schemas, ctx)


def _cfg_is_non_empty_secret_value(val: JsonValue) -> bool:
    """入 val -> 判定機密值是否為已設定非空值 -> 回 bool。"""
    if val is None:
        return False
    if isinstance(val, (str, Mapping, list)):
        return len(val) > 0
    return True


def _cfg_strip_local_walk(
    val: JsonValue,
    path: tuple[Optional[str | int], ...],
    depth: int,
    active_schemas: tuple[tuple[Mapping[str, JsonValue], JsonObject], ...],
    ctx: _CfgSecretWalkCtx,
    configured_secrets: set[str],
) -> tuple[bool, JsonValue]:
    """入本機覆寫節點與上下文 -> 遞迴剝離機密鍵並彙整已設定之點分機密鍵名 -> 回 (keep, cleaned)。"""
    if depth > 64:
        return (False, None)
    if _cfg_is_secret_node(path, active_schemas, ctx):
        if _cfg_is_non_empty_secret_value(val):
            dotted = ".".join(str(seg) for seg in path if seg is not None)
            if dotted:
                configured_secrets.add(dotted)
        return (False, None)
    if isinstance(val, Mapping):
        out_map: MutableJsonObject = {}
        had_stripped = False
        for k, v in val.items():
            k_str = k if type(k) is str else str(k)
            if _cfg_is_dotted_secret_entry(k_str, depth, path, active_schemas, ctx):
                had_stripped = True
                if _cfg_is_non_empty_secret_value(v):
                    prefix = ".".join(str(seg) for seg in path if seg is not None)
                    configured_secrets.add(f"{prefix}.{k_str}" if prefix else k_str)
                continue
            child_schemas = _cfg_advance_schema_for_prop(active_schemas, k_str) if active_schemas else ()
            keep, cleaned = _cfg_strip_local_walk(v, (*path, k_str), depth + 1, child_schemas, ctx, configured_secrets)
            if keep:
                out_map[k_str] = cleaned
            else:
                had_stripped = True
        if not out_map and had_stripped:
            return (False, None)
        return (True, out_map)
    if isinstance(val, list):
        out_list: list[JsonValue] = []
        for idx_item, item in enumerate(val):
            keep, cleaned = _cfg_strip_local_walk(
                item,
                (*path, idx_item),
                depth + 1,
                _cfg_advance_schema_for_index(active_schemas, idx_item) if active_schemas else (),
                ctx,
                configured_secrets,
            )
            if keep:
                out_list.append(cleaned)
        return (True, out_list)
    return (True, redact_sensitive_value(val))


def cfg_strip_local_secrets(
    val: JsonValue,
    secret_paths: frozenset[_CfgSecretPath],
    path: tuple[Optional[str | int], ...],
    configured_secrets: set[str],
    depth: int = 0,
    active_schemas: tuple[tuple[Mapping[str, JsonValue], JsonObject], ...] = (),
    literal_schema_props: frozenset[str] = frozenset(),
) -> tuple[bool, JsonValue]:
    """入本機覆寫節點與機密集 -> 徹底剔除機密鍵並彙整已設定之點分機密鍵名 -> 回 (keep, cleaned)。"""
    ctx = _CfgSecretWalkCtx(secret_paths=secret_paths, literal_schema_props=literal_schema_props)
    return _cfg_strip_local_walk(val, path, depth, active_schemas, ctx, configured_secrets)


def cfg_build_secret_context(
    schema_cls: Optional[type[object]],
    disk_schema: Optional[JsonObject],
) -> tuple[frozenset[_CfgSecretPath], tuple[tuple[Mapping[str, JsonValue], JsonObject], ...]]:
    """入 schema_cls 與 disk_schema -> 彙整機密路徑集與展開 Schema 節點 -> 回 (secret_paths, expanded_roots)。"""
    secret_paths: set[_CfgSecretPath] = set()
    root_schemas: list[tuple[Mapping[str, JsonValue], JsonObject]] = []
    if schema_cls is not None:
        _cfg_collect_dataclass_secret_paths(schema_cls, (), secret_paths, frozenset())
        try:
            cls_sc = SchemaExporter.export(schema_cls)
            cls_raw_defs = cls_sc.get("$defs")
            cls_defs: JsonObject = cls_raw_defs if isinstance(cls_raw_defs, Mapping) else {}
            root_schemas.append((cls_sc, cls_defs))
        except (ValueError, TypeError, YscbError):
            pass
    if disk_schema is not None:
        raw_defs = disk_schema.get("$defs")
        if not isinstance(raw_defs, Mapping):
            raw_defs = disk_schema.get("definitions")
        defs_map: JsonObject = raw_defs if isinstance(raw_defs, Mapping) else {}
        _cfg_collect_schema_secret_paths(disk_schema, defs_map, (), secret_paths, 0)
        root_schemas.append((disk_schema, defs_map))
    return (frozenset(secret_paths), _cfg_expand_active_schema_nodes(root_schemas))
