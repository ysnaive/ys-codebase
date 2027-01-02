"""Contributes 2.0 通用五大合併策略（MERGE/EXTEND/REPLACE/UNIQUE/BUCKET_BY_DONOR）與溯源套用引擎。

職責邊界：
- 負責：聯集分支相容判定、`UNIQUE` 跨模組衝突偵測與擁有者登記、列表擴充去重、子樹替換修剪與已淨化擴充點合併套用。
- 不負責：磁碟 I/O、快取協調（歸屬 `aggregator.py`）與 `core` 內建安全政策檢核（歸屬 `core_policy.py`）。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Optional

from core.foundation.json_strict import JsonObject, JsonValue, MutableJsonObject
from core.metadata.contributes.provenance import CtbProvenanceTracker, ctb_join_pointer
from core.metadata.contributes.spec import ContributesSchemaBundle, MergeStrategy
from core.metadata.contributes.validator import (
    ValidationIssue,
    ValidationSeverity,
    ctb_canonical_json_key,
    ctb_deref_schema,
    ctb_deref_schema_info,
    ctb_extract_unique_item_id,
    ctb_schema_branch_matches_strict,
)

_UNKNOWN_UNIQUE_OWNER: Final[str] = "<unknown>"
_CTB_UNIQUE_SCAN_MAX_DEPTH: Final[int] = 64
_CTB_UNIQUE_SCAN_MAX_NODES: Final[int] = 2048


@dataclass(slots=True)
class _CtbMergeCtx:
    """單次貢獻合併期間傳遞嚴格度、專案覆寫旗標、UNIQUE 擁有者表、診斷串列與記憶化表之私有短期可變上下文。"""

    source_label: str
    strict: bool
    is_project_override: bool
    unique_owners: dict[str, dict[str, str]]
    issues: list[ValidationIssue]
    unique_schema_memo: dict[int, bool] = field(default_factory=dict)
    unique_schema_pinned: list[object] = field(default_factory=list)


def _ctb_clone_json_value(val: JsonValue) -> JsonValue:
    """輸入合法 JsonValue -> 遞迴將映射轉新 dict、序列轉新 list，純量保留（無鎖無 I/O） -> 回傳結構隔離之可變副本，正常輸入不拋錯。"""
    if isinstance(val, Mapping):
        return {k: _ctb_clone_json_value(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_ctb_clone_json_value(item) for item in val]
    return val


def _ctb_parse_strategy_tag(raw_tag: object, *, default: MergeStrategy) -> MergeStrategy:
    """輸入 x-yscb-merge 原始值與預設策略 -> 檢查純 str 並比對 MergeStrategy 列舉值（無鎖無 I/O） -> 命中回傳成員，否則回退 default 不拋錯。"""
    if type(raw_tag) is str:
        for member in MergeStrategy:
            if member.value == raw_tag:
                return member
    return default


def _ctb_deref_preserving_meta(branch: JsonObject, defs: JsonObject) -> JsonObject:
    """輸入 Schema 分支與 $defs -> 以 ctb_deref_schema 解參照並補回外層合併與去重標籤（無 I/O） -> 回傳保留註記之 JsonObject 不拋錯。"""
    deref = ctb_deref_schema(branch, defs)
    extra_merge = branch.get("x-yscb-merge")
    extra_dedupe = branch.get("x-yscb-dedupe")
    need_merge = extra_merge is not None and "x-yscb-merge" not in deref
    need_dedupe = extra_dedupe is not None and "x-yscb-dedupe" not in deref
    if not need_merge and not need_dedupe:
        return deref
    copied = dict(deref)
    if need_merge:
        copied["x-yscb-merge"] = extra_merge
    if need_dedupe:
        copied["x-yscb-dedupe"] = extra_dedupe
    return copied


# Why: 外部 _schema.json 可能含深層 anyOf 或循環 $ref，須以 _pinned 釘住解參照字典避免 GC 重用 id() 污染記憶化，並限制深度 64 與 4096 步防範複雜度爆炸。
def _ctb_iter_candidate_branches(
    schema: JsonObject,
    defs: JsonObject,
    *,
    _seen_refs: frozenset[str] = frozenset(),
    _seen_ids: frozenset[int] = frozenset(),
    _visited_memo: Optional[set[tuple[int, Optional[str], Optional[str]]]] = None,
    _pinned: Optional[list[object]] = None,
    _budget: Optional[list[int]] = None,
    _inh_merge: Optional[str] = None,
    _inh_dedupe: Optional[str] = None,
    _depth: int = 0,
) -> tuple[JsonObject, ...]:
    """輸入含 $ref/anyOf 之 Schema 與 $defs -> 在深度 64、4096 步預算與 _pinned 記憶化下展開非 null 葉分支（無 I/O） -> 回傳分支元組，超限回空。"""
    if _depth > 64 or id(schema) in _seen_ids:
        return ()
    eff_memo = _visited_memo if _visited_memo is not None else set()
    eff_pinned = _pinned if _pinned is not None else []
    eff_budget = _budget if _budget is not None else [4096]
    eff_budget[0] -= 1
    if eff_budget[0] < 0:
        return ()
    ref_val = schema.get("$ref")
    ref_key: Optional[str] = None
    if type(ref_val) is str and ref_val.startswith("#/$defs/"):
        ref_key = ref_val[len("#/$defs/") :]
        if ref_key in _seen_refs:
            return ()
    d_info = ctb_deref_schema_info(schema, defs)
    if d_info.has_unresolved_ref:
        return ()
    resolved = _ctb_deref_preserving_meta(schema, defs)
    eff_pinned.append(d_info.base_target)
    if id(d_info.base_target) in _seen_ids and d_info.base_target is not schema:
        return ()
    cur_merge_raw = resolved.get("x-yscb-merge")
    cur_dedupe_raw = resolved.get("x-yscb-dedupe")
    eff_merge = cur_merge_raw if type(cur_merge_raw) is str else _inh_merge
    eff_dedupe = cur_dedupe_raw if type(cur_dedupe_raw) is str else _inh_dedupe
    visit_key = (id(d_info.base_target), eff_merge, eff_dedupe)
    if visit_key in eff_memo:
        return ()
    eff_memo.add(visit_key)
    next_refs = (_seen_refs | {ref_key}) if ref_key is not None else _seen_refs
    next_ids = _seen_ids | {id(schema), id(d_info.base_target)}
    any_of = resolved.get("anyOf")
    if not isinstance(any_of, (list, tuple)):
        if resolved.get("type") == "null":
            return ()
        patched_leaf = dict(resolved)
        leaf_changed = False
        if "x-yscb-merge" not in patched_leaf and eff_merge is not None:
            patched_leaf["x-yscb-merge"] = eff_merge
            leaf_changed = True
        if "x-yscb-dedupe" not in patched_leaf and eff_dedupe is not None:
            patched_leaf["x-yscb-dedupe"] = eff_dedupe
            leaf_changed = True
        return (patched_leaf if leaf_changed else resolved,)
    out: list[JsonObject] = []
    for branch in any_of:
        if isinstance(branch, Mapping):
            for sub_b in _ctb_iter_candidate_branches(
                branch,
                defs,
                _seen_refs=next_refs,
                _seen_ids=next_ids,
                _visited_memo=eff_memo,
                _pinned=eff_pinned,
                _budget=eff_budget,
                _inh_merge=eff_merge,
                _inh_dedupe=eff_dedupe,
                _depth=_depth + 1,
            ):
                out.append(sub_b)
    return tuple(out)


def _ctb_unwrap_non_null_branch(schema: JsonObject, defs: JsonObject) -> JsonObject:
    """輸入可能含 null 之 Schema 與 $defs -> 取首個展開非空葉分支，無候選回退 ctb_deref_schema（無 I/O） -> 保證回傳單一 JsonObject 不拋錯。"""
    cands = _ctb_iter_candidate_branches(schema, defs)
    if cands:
        return cands[0]
    return ctb_deref_schema(schema, defs)


def _ctb_branch_matches_value(
    branch: JsonObject | bool,
    val: JsonValue,
    defs: JsonObject,
    _depth: int = 0,
    _seen: frozenset[tuple[int, int]] = frozenset(),
    _memo: Optional[dict[tuple[int, int], bool]] = None,
    _pinned: Optional[list[object]] = None,
    _budget: Optional[list[int]] = None,
) -> bool:
    """輸入候選分支、JsonValue 與 $defs -> 在深度 32 與 4096 步預算內遞迴寬鬆核對型別與結構並記憶化（無 I/O） -> 相容回傳 True，不符或超限回 False。"""
    if _depth > 32:
        return False
    if type(branch) is bool:
        return bool(branch)
    eff_memo = _memo if _memo is not None else {}
    eff_pinned = _pinned if _pinned is not None else []
    eff_budget = _budget if _budget is not None else [4096]
    d_info = ctb_deref_schema_info(branch, defs)
    if d_info.has_unresolved_ref:
        return False
    resolved = d_info.resolved
    eff_pinned.append(d_info.base_target)
    m_key = (id(d_info.base_target), id(val))
    if m_key in eff_memo:
        return eff_memo[m_key]
    if m_key in _seen:
        return False
    eff_budget[0] -= 1
    if eff_budget[0] < 0:
        return False
    next_seen = _seen | {m_key}
    any_of = resolved.get("anyOf")
    if isinstance(any_of, (list, tuple)):
        res_any = any(
            (isinstance(b, Mapping) or type(b) is bool)
            and _ctb_branch_matches_value(b, val, defs, _depth + 1, next_seen, eff_memo, eff_pinned, eff_budget)
            for b in any_of
        )
        if eff_budget[0] >= 0:
            eff_memo[m_key] = res_any
        return res_any
    if "const" in resolved:
        c_val = resolved["const"]
        res_const = type(val) is type(c_val) and val == c_val
        eff_memo[m_key] = res_const
        return res_const
    if "enum" in resolved and isinstance(resolved["enum"], (list, tuple)):
        res_enum = any(type(val) is type(ev) and val == ev for ev in resolved["enum"])
        eff_memo[m_key] = res_enum
        return res_enum
    b_type = resolved.get("type")
    if isinstance(b_type, (list, tuple)):
        t_list = [t for t in b_type if type(t) is str]
        if t_list:
            sub_b = [{**{k: v for k, v in resolved.items() if k != "type"}, "type": t} for t in t_list]
            res_t = any(
                _ctb_branch_matches_value(sb, val, defs, _depth + 1, next_seen, eff_memo, eff_pinned, eff_budget)
                for sb in sub_b
            )
            if eff_budget[0] >= 0:
                eff_memo[m_key] = res_t
            return res_t
        return True
    if b_type is None:
        eff_memo[m_key] = True
        return True
    if b_type == "null":
        return val is None
    if b_type == "boolean":
        return type(val) is bool
    if b_type == "integer":
        return type(val) is int
    if b_type == "number":
        return type(val) in (int, float)
    if b_type == "string":
        return type(val) is str
    if b_type == "array":
        if not isinstance(val, list):
            return False
        min_items = resolved.get("minItems")
        max_items = resolved.get("maxItems")
        if type(min_items) is int and len(val) < min_items:
            return False
        if type(max_items) is int and len(val) > max_items:
            return False
        pfx = resolved.get("prefixItems")
        if isinstance(pfx, (list, tuple)):
            if len(val) != len(pfx):
                return False
            res_pfx = all(
                isinstance(ps, Mapping)
                and _ctb_branch_matches_value(ps, pv, defs, _depth + 1, next_seen, eff_memo, eff_pinned, eff_budget)
                for ps, pv in zip(pfx, val)
            )
            eff_memo[m_key] = res_pfx
            return res_pfx
        items_sc = resolved.get("items")
        if items_sc is False:
            return len(val) == 0
        if isinstance(items_sc, Mapping):
            res_it = all(
                _ctb_branch_matches_value(items_sc, elem, defs, _depth + 1, next_seen, eff_memo, eff_pinned, eff_budget)
                for elem in val
            )
            eff_memo[m_key] = res_it
            return res_it
        return True
    if b_type == "object":
        if not isinstance(val, Mapping):
            return False
        props = resolved.get("properties")
        add_props = resolved.get("additionalProperties", True)
        if isinstance(props, Mapping):
            for k, v in val.items():
                if k in props:
                    p_sc = props[k]
                    if isinstance(p_sc, Mapping) and not _ctb_branch_matches_value(
                        p_sc, v, defs, _depth + 1, next_seen, eff_memo, eff_pinned, eff_budget
                    ):
                        eff_memo[m_key] = False
                        return False
                elif add_props is False:
                    eff_memo[m_key] = False
                    return False
                elif isinstance(add_props, Mapping):
                    if not _ctb_branch_matches_value(add_props, v, defs, _depth + 1, next_seen, eff_memo, eff_pinned, eff_budget):
                        eff_memo[m_key] = False
                        return False
            eff_memo[m_key] = True
            return True
        if add_props is False and bool(val):
            return False
        if isinstance(add_props, Mapping):
            res_add = all(
                _ctb_branch_matches_value(add_props, v, defs, _depth + 1, next_seen, eff_memo, eff_pinned, eff_budget)
                for v in val.values()
            )
            eff_memo[m_key] = res_add
            return res_add
        return True
    return False


def _ctb_select_branch_for_value(
    schema: JsonObject,
    val: JsonValue,
    defs: JsonObject,
) -> JsonObject:
    """輸入 Schema、JsonValue 與 $defs -> 展開分支後依序嘗試嚴格與寬鬆匹配，未命中回退首分支或解參照節點（無 I/O） -> 回傳單一 JsonObject 分支不拋錯。"""
    cands = _ctb_iter_candidate_branches(schema, defs)
    if len(cands) <= 1:
        return cands[0] if cands else ctb_deref_schema(schema, defs)
    for cand in cands:
        if ctb_schema_branch_matches_strict(val, cand, defs):
            return cand
    for cand in cands:
        if _ctb_branch_matches_value(cand, val, defs):
            return cand
    return cands[0]


def _ctb_resolve_compatible_branch(
    schema: JsonObject,
    existing: JsonValue,
    incoming: JsonValue,
    defs: JsonObject,
) -> Optional[JsonObject]:
    """輸入聯集 Schema、新舊值與 $defs -> 求匹配分支交集並對雙映射預組淺合併驗相容性（無 I/O） -> 相容回傳共同分支，互斥變體回傳 None 觸發替換。"""
    cands = _ctb_iter_candidate_branches(schema, defs)
    if len(cands) <= 1:
        return cands[0] if cands else ctb_deref_schema(schema, defs)
    strict_exist = [
        idx for idx, c in enumerate(cands) if ctb_schema_branch_matches_strict(existing, c, defs)
    ]
    strict_inc = [
        idx for idx, c in enumerate(cands) if ctb_schema_branch_matches_strict(incoming, c, defs)
    ]
    exist_matches = strict_exist if strict_exist else [idx for idx, c in enumerate(cands) if _ctb_branch_matches_value(c, existing, defs)]
    inc_matches = strict_inc if strict_inc else [idx for idx, c in enumerate(cands) if _ctb_branch_matches_value(c, incoming, defs)]
    use_strict_preview = bool(strict_exist and strict_inc)
    if exist_matches and inc_matches:
        inc_set = set(inc_matches)
        for idx in exist_matches:
            if idx in inc_set:
                cand = cands[idx]
                if isinstance(existing, Mapping) and isinstance(incoming, Mapping):
                    preview: dict[str, JsonValue] = {**existing, **incoming}
                    ok_prev = (
                        ctb_schema_branch_matches_strict(preview, cand, defs)
                        if use_strict_preview
                        else _ctb_branch_matches_value(cand, preview, defs)
                    )
                    if not ok_prev:
                        continue
                return cand
        return None
    if inc_matches:
        return cands[inc_matches[0]]
    return cands[0]


def _ctb_extract_child_strategy(
    raw_child_sc: JsonObject,
    defs: JsonObject,
    child_val: JsonValue,
) -> tuple[JsonObject, Optional[MergeStrategy]]:
    """輸入原始子欄位 Schema、$defs 與可選子值 -> 解參照保留標籤並解析顯式 x-yscb-merge（無 I/O） -> 回傳 (子 Schema, 策略或 None)。"""
    deref_sc = _ctb_deref_preserving_meta(raw_child_sc, defs)
    raw_m = deref_sc.get("x-yscb-merge")
    if raw_m is None:
        branch_sc = (
            _ctb_select_branch_for_value(deref_sc, child_val, defs)
            if child_val is not None
            else _ctb_unwrap_non_null_branch(deref_sc, defs)
        )
        raw_m = branch_sc.get("x-yscb-merge")
    explicit = _ctb_parse_strategy_tag(raw_m, default=MergeStrategy.MERGE) if type(raw_m) is str else None
    return (deref_sc, explicit)


def _ctb_resolve_child_schema(
    parent_schema: JsonObject,
    key: str,
    defs: JsonObject,
    child_val: JsonValue = None,
) -> tuple[JsonObject, Optional[MergeStrategy]]:
    """輸入父 Schema、子鍵、$defs 與可選子值 -> 剝除非空分支查 properties 或 additionalProperties（無 I/O） -> 回傳 (子 Schema, 策略或 None)。"""
    resolved_parent = _ctb_unwrap_non_null_branch(parent_schema, defs)
    props = resolved_parent.get("properties")
    if isinstance(props, Mapping) and isinstance(props.get(key), Mapping):
        return _ctb_extract_child_strategy(props[key], defs, child_val)
    add_props = resolved_parent.get("additionalProperties")
    if isinstance(add_props, Mapping):
        return _ctb_extract_child_strategy(add_props, defs, child_val)
    return ({}, None)


def _ctb_resolve_array_item_schema(parent_schema: JsonObject, defs: JsonObject) -> JsonObject:
    """輸入陣列父 Schema 與 $defs -> 剝除非空分支後解參照映射型 items 並保留合併標籤（無鎖無 I/O） -> 回傳元素 JsonObject，未定義則回傳空字典。"""
    resolved_parent = _ctb_unwrap_non_null_branch(parent_schema, defs)
    items_sc = resolved_parent.get("items")
    return _ctb_deref_preserving_meta(items_sc, defs) if isinstance(items_sc, Mapping) else {}


def _ctb_prune_unique_owners(ptr: str, ctx: _CtbMergeCtx) -> None:
    """輸入遭替換之 JSON Pointer ptr 與 _CtbMergeCtx -> 原地刪除 unique_owners 中等於 ptr 或具該前綴之舊紀錄（無 I/O） -> 無回傳不拋錯。"""
    if ptr == "":
        ctx.unique_owners.clear()
        return
    prefix = f"{ptr}/"
    stale_keys = [k for k in ctx.unique_owners if k == ptr or k.startswith(prefix)]
    for k in stale_keys:
        del ctx.unique_owners[k]


def _ctb_schema_has_unique_strategy(
    schema: JsonObject,
    defs: JsonObject,
    ctx: _CtbMergeCtx,
) -> bool:
    """輸入 Schema、$defs 與合併上下文 -> 檢查子樹是否含 x-yscb-merge=='unique'（防循環 $ref 汙染與 id() ABA） -> 含 unique 回傳 True。"""
    if not schema:
        return False
    memo = ctx.unique_schema_memo
    pinned = ctx.unique_schema_pinned
    budget = [_CTB_UNIQUE_SCAN_MAX_NODES]

    def _walk(node: JsonObject, depth: int, visiting: frozenset[int]) -> tuple[bool, bool]:
        if not node:
            return (False, False)
        if depth > _CTB_UNIQUE_SCAN_MAX_DEPTH or budget[0] <= 0:
            return (True, True)
        budget[0] -= 1
        if node.get("x-yscb-merge") == "unique":
            return (True, False)
        d_info = ctb_deref_schema_info(node, defs)
        resolved = d_info.resolved
        if resolved.get("x-yscb-merge") == "unique":
            return (True, False)
        cache_obj = d_info.base_target if resolved is d_info.base_target else node
        key = id(cache_obj)
        cached = memo.get(key)
        if cached is not None:
            return (cached, False)
        if key in visiting:
            return (False, True)
        next_vis = visiting | {key}
        saw_cycle = False
        for seq_k in ("anyOf", "oneOf", "allOf", "prefixItems"):
            seq = resolved.get(seq_k)
            if isinstance(seq, (list, tuple)):
                for item in seq:
                    if isinstance(item, Mapping):
                        found, cyc = _walk(item, depth + 1, next_vis)
                        if found:
                            memo[key] = True
                            pinned.append(cache_obj)
                            return (True, False)
                        if cyc:
                            saw_cycle = True
        props = resolved.get("properties")
        if isinstance(props, Mapping):
            for prop_sc in props.values():
                if isinstance(prop_sc, Mapping):
                    found, cyc = _walk(prop_sc, depth + 1, next_vis)
                    if found:
                        memo[key] = True
                        pinned.append(cache_obj)
                        return (True, False)
                    if cyc:
                        saw_cycle = True
        for single_k in ("additionalProperties", "items"):
            sub_sc = resolved.get(single_k)
            if isinstance(sub_sc, Mapping):
                found, cyc = _walk(sub_sc, depth + 1, next_vis)
                if found:
                    memo[key] = True
                    pinned.append(cache_obj)
                    return (True, False)
                if cyc:
                    saw_cycle = True
        if not saw_cycle:
            memo[key] = False
            pinned.append(cache_obj)
        return (False, saw_cycle)

    found_root, _ = _walk(schema, 0, frozenset())
    return found_root


def _ctb_seed_unique_owners_recursive(
    ptr: str,
    val: JsonValue,
    schema: JsonObject,
    defs: JsonObject,
    donor: str,
    ctx: _CtbMergeCtx,
) -> None:
    """輸入新節點 ptr、val、schema、$defs、donor 與上下文 -> 對 UNIQUE 層登記擁有者並遞迴走訪子樹（無 I/O） -> 原地更新 unique_owners 不拋錯。"""
    if not _ctb_schema_has_unique_strategy(schema, defs, ctx):
        return
    resolved = _ctb_deref_preserving_meta(schema, defs)
    active_sc = _ctb_select_branch_for_value(resolved, val, defs)
    raw_m = resolved.get("x-yscb-merge")
    if raw_m is None:
        raw_m = active_sc.get("x-yscb-merge")
    strat = _ctb_parse_strategy_tag(raw_m, default=MergeStrategy.MERGE)
    if strat == MergeStrategy.UNIQUE:
        owners = ctx.unique_owners.setdefault(ptr, {})
        if isinstance(val, Mapping):
            for k in val:
                owners[k] = donor
        elif isinstance(val, list):
            for item in val:
                owners[ctb_extract_unique_item_id(item)] = donor
        else:
            owners["__self__"] = donor
    if isinstance(val, Mapping):
        for k, v in val.items():
            child_sc, _ = _ctb_resolve_child_schema(active_sc, k, defs, v)
            _ctb_seed_unique_owners_recursive(ctb_join_pointer(ptr, k), v, child_sc, defs, donor, ctx)
    elif isinstance(val, list):
        pfx = active_sc.get("prefixItems")
        if isinstance(pfx, (list, tuple)):
            for idx, item in enumerate(val):
                elem_sc = pfx[idx] if idx < len(pfx) and isinstance(pfx[idx], Mapping) else {}
                _ctb_seed_unique_owners_recursive(f"{ptr}/{idx}", item, elem_sc, defs, donor, ctx)
        else:
            item_sc = _ctb_resolve_array_item_schema(active_sc, defs)
            for idx, item in enumerate(val):
                _ctb_seed_unique_owners_recursive(f"{ptr}/{idx}", item, item_sc, defs, donor, ctx)


def _ctb_extend_list(
    existing: list[JsonValue],
    incoming: list[JsonValue],
    ptr: str,
    dedupe: bool,
    donor: str,
    prov: CtbProvenanceTracker,
) -> list[JsonValue]:
    """輸入新舊 list、ptr、dedupe、donor 與溯源器 -> 依規範鍵可選去重，深拷貝附加新元素並記溯源（無鎖無 I/O） -> 回傳擴充後 existing 串列不拋錯。"""
    prov.touch(ptr, donor)
    if dedupe:
        seen_canon: dict[str, int] = {
            ctb_canonical_json_key(item): idx for idx, item in enumerate(existing)
        }
        for item in incoming:
            ck = ctb_canonical_json_key(item)
            if ck in seen_canon:
                dup_idx = seen_canon[ck]
                prov.touch(f"{ptr}/{dup_idx}", donor, update_owner=False)
            else:
                new_idx = len(existing)
                cloned_item = _ctb_clone_json_value(item)
                existing.append(cloned_item)
                seen_canon[ck] = new_idx
                prov.record_subtree(f"{ptr}/{new_idx}", cloned_item, donor)
    else:
        for item in incoming:
            new_idx = len(existing)
            cloned_item = _ctb_clone_json_value(item)
            existing.append(cloned_item)
            prov.record_subtree(f"{ptr}/{new_idx}", cloned_item, donor)
    return existing


def _ctb_merge_unique_container(
    existing: JsonValue,
    incoming: JsonValue,
    ptr: str,
    schema: JsonObject,
    defs: JsonObject,
    donor: str,
    prov: CtbProvenanceTracker,
    ctx: _CtbMergeCtx,
) -> JsonValue:
    """輸入 UNIQUE 新舊值、Schema、donor、溯源器與上下文 -> 攔截跨模組碰撞記診斷，放行專案覆寫並互斥清理 /uri_schemes（無 I/O） -> 回傳合併值不拋錯。"""
    owners = ctx.unique_owners.setdefault(ptr, {})
    severity = ValidationSeverity.ERROR if ctx.strict else ValidationSeverity.WARNING

    if isinstance(existing, dict) and isinstance(incoming, Mapping):
        active_map_sc = _ctb_resolve_compatible_branch(schema, existing, incoming, defs)
        if active_map_sc is None:
            active_map_sc = _ctb_select_branch_for_value(schema, incoming, defs)
        touched_any = False
        for key, raw_inc in incoming.items():
            child_ptr = ctb_join_pointer(ptr, key)
            child_sc, _ = _ctb_resolve_child_schema(active_map_sc, key, defs, raw_inc)
            if key in existing:
                prev_owner = owners.get(key, _UNKNOWN_UNIQUE_OWNER)
                if not ctx.is_project_override and prev_owner != donor:
                    ctx.issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=ctx.source_label,
                            json_pointer=child_ptr,
                            message=(
                                f"Unique key collision on {key!r}: already declared by '{prev_owner}', "
                                f"cannot be redeclared by '{donor}'."
                            ),
                        )
                    )
                    continue
                touched_any = True
                # Why: 專案覆寫既有 URI scheme 切換 target_uri 與 config_binding 時，須同步剔除舊互斥欄與 provider_module 並修剪溯源，維持單一來源不變量。
                if ctx.is_project_override and ptr == "/uri_schemes" and isinstance(existing[key], dict) and isinstance(raw_inc, Mapping):
                    ex_scheme_dict = existing[key]
                    if isinstance(ex_scheme_dict, dict):
                        if raw_inc.get("target_uri") is not None:
                            if "config_binding" in ex_scheme_dict:
                                ex_scheme_dict.pop("config_binding", None)
                                prov.prune_pointer(ctb_join_pointer(child_ptr, "config_binding"))
                            if "provider_module" not in raw_inc and "provider_module" in ex_scheme_dict:
                                ex_scheme_dict.pop("provider_module", None)
                                prov.prune_pointer(ctb_join_pointer(child_ptr, "provider_module"))
                        elif raw_inc.get("config_binding") is not None and "target_uri" in ex_scheme_dict:
                            ex_scheme_dict.pop("target_uri", None)
                            prov.prune_pointer(ctb_join_pointer(child_ptr, "target_uri"))
                existing[key] = _ctb_merge_node(
                    existing[key], raw_inc, child_ptr, child_sc, defs, MergeStrategy.MERGE, donor, prov, ctx
                )
            else:
                touched_any = True
                cloned_v = _ctb_clone_json_value(raw_inc)
                existing[key] = cloned_v
                owners[key] = donor
                _ctb_seed_unique_owners_recursive(child_ptr, cloned_v, child_sc, defs, donor, ctx)
                prov.record_subtree(child_ptr, cloned_v, donor)
        if touched_any:
            prov.touch(ptr, donor)
        return existing

    if isinstance(existing, list) and isinstance(incoming, list):
        active_list_sc = _ctb_select_branch_for_value(schema, incoming, defs)
        item_sc = _ctb_resolve_array_item_schema(active_list_sc, defs)
        id_to_idx: dict[str, int] = {
            ctb_extract_unique_item_id(elem): idx for idx, elem in enumerate(existing)
        }
        touched_any = False
        for raw_inc in incoming:
            uid = ctb_extract_unique_item_id(raw_inc)
            if uid in id_to_idx:
                exist_idx = id_to_idx[uid]
                elem_ptr = f"{ptr}/{exist_idx}"
                prev_owner = owners.get(uid, _UNKNOWN_UNIQUE_OWNER)
                if not ctx.is_project_override and prev_owner != donor:
                    ctx.issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=ctx.source_label,
                            json_pointer=elem_ptr,
                            message=(
                                f"Unique item collision ({uid}) at '{ptr}': already declared by '{prev_owner}', "
                                f"cannot be redeclared by '{donor}'."
                            ),
                        )
                    )
                    continue
                touched_any = True
                existing[exist_idx] = _ctb_merge_node(
                    existing[exist_idx], raw_inc, elem_ptr, item_sc, defs, MergeStrategy.MERGE, donor, prov, ctx
                )
            else:
                touched_any = True
                new_idx = len(existing)
                cloned_item = _ctb_clone_json_value(raw_inc)
                existing.append(cloned_item)
                id_to_idx[uid] = new_idx
                owners[uid] = donor
                _ctb_seed_unique_owners_recursive(f"{ptr}/{new_idx}", cloned_item, item_sc, defs, donor, ctx)
                prov.record_subtree(f"{ptr}/{new_idx}", cloned_item, donor)
        if touched_any:
            prov.touch(ptr, donor)
        return existing

    prev_scalar_owner = owners.get("__self__", _UNKNOWN_UNIQUE_OWNER)
    if not ctx.is_project_override and prev_scalar_owner != donor:
        ctx.issues.append(
            ValidationIssue(
                severity=severity,
                source_label=ctx.source_label,
                json_pointer=ptr,
                message=(
                    f"Unique value collision at '{ptr}': already declared by '{prev_scalar_owner}', "
                    f"cannot be redeclared by '{donor}'."
                ),
            )
        )
        return existing
    cloned_val = _ctb_clone_json_value(incoming)
    prov.prune_descendants(ptr)
    _ctb_prune_unique_owners(ptr, ctx)
    _ctb_seed_unique_owners_recursive(ptr, cloned_val, schema, defs, donor, ctx)
    prov.record_subtree(ptr, cloned_val, donor)
    return cloned_val


def _ctb_replace_subtree(
    incoming: JsonValue,
    ptr: str,
    schema: JsonObject,
    defs: JsonObject,
    donor: str,
    prov: CtbProvenanceTracker,
    ctx: _CtbMergeCtx,
) -> JsonValue:
    """輸入替換新值、ptr、Schema、donor、溯源器與上下文 -> 深拷貝並修剪舊子孫溯源／唯一鍵後重建子樹紀錄（無 I/O） -> 回傳新值。"""
    cloned = _ctb_clone_json_value(incoming)
    prov.prune_descendants(ptr)
    _ctb_prune_unique_owners(ptr, ctx)
    _ctb_seed_unique_owners_recursive(ptr, cloned, schema, defs, donor, ctx)
    prov.record_subtree(ptr, cloned, donor)
    return cloned


def _ctb_merge_node(
    existing: JsonValue,
    incoming: JsonValue,
    ptr: str,
    raw_schema: JsonObject,
    defs: JsonObject,
    strategy: MergeStrategy,
    donor: str,
    prov: CtbProvenanceTracker,
    ctx: _CtbMergeCtx,
) -> JsonValue:
    """輸入新舊值、ptr、Schema、策略、donor、溯源器與上下文 -> 分派非分桶策略並在覆寫時修剪重建溯源與唯一鍵表（無 I/O） -> 回傳合併後 JsonValue 不拋錯。"""
    schema = _ctb_deref_preserving_meta(raw_schema, defs)
    if strategy == MergeStrategy.REPLACE:
        return _ctb_replace_subtree(incoming, ptr, schema, defs, donor, prov, ctx)

    if strategy == MergeStrategy.UNIQUE:
        return _ctb_merge_unique_container(existing, incoming, ptr, schema, defs, donor, prov, ctx)

    if strategy == MergeStrategy.EXTEND:
        if isinstance(existing, list) and isinstance(incoming, list):
            compat_list_sc = _ctb_resolve_compatible_branch(schema, existing, incoming, defs)
            if compat_list_sc is not None and "prefixItems" not in compat_list_sc:
                dedupe = (schema.get("x-yscb-dedupe") is not False) and (
                    compat_list_sc.get("x-yscb-dedupe") is not False
                )
                return _ctb_extend_list(existing, incoming, ptr, dedupe, donor, prov)
        return _ctb_replace_subtree(incoming, ptr, schema, defs, donor, prov, ctx)

    if isinstance(existing, dict) and isinstance(incoming, Mapping):
        compat_obj_sc = _ctb_resolve_compatible_branch(schema, existing, incoming, defs)
        if compat_obj_sc is None:
            return _ctb_replace_subtree(incoming, ptr, schema, defs, donor, prov, ctx)
        if not incoming:
            prov.touch(ptr, donor)
            return existing
        any_child_touched = False
        for key, raw_inc in incoming.items():
            child_ptr = ctb_join_pointer(ptr, key)
            child_sc, explicit_strat = _ctb_resolve_child_schema(compat_obj_sc, key, defs, raw_inc)
            if key in existing:
                eff_strat = explicit_strat if explicit_strat is not None else MergeStrategy.MERGE
                existing[key] = _ctb_merge_node(
                    existing[key], raw_inc, child_ptr, child_sc, defs, eff_strat, donor, prov, ctx
                )
                if prov.has_donor(child_ptr, donor):
                    any_child_touched = True
            else:
                any_child_touched = True
                cloned_v = _ctb_clone_json_value(raw_inc)
                existing[key] = cloned_v
                _ctb_seed_unique_owners_recursive(child_ptr, cloned_v, child_sc, defs, donor, ctx)
                prov.record_subtree(child_ptr, cloned_v, donor)
        if any_child_touched:
            prov.touch(ptr, donor)
        return existing

    if isinstance(existing, list) and isinstance(incoming, list):
        compat_arr_sc = _ctb_resolve_compatible_branch(schema, existing, incoming, defs)
        if compat_arr_sc is None or "prefixItems" in schema or "prefixItems" in compat_arr_sc:
            return _ctb_replace_subtree(incoming, ptr, schema, defs, donor, prov, ctx)
        dedupe = (schema.get("x-yscb-dedupe") is not False) and (compat_arr_sc.get("x-yscb-dedupe") is not False)
        return _ctb_extend_list(existing, incoming, ptr, dedupe, donor, prov)

    return _ctb_replace_subtree(incoming, ptr, schema, defs, donor, prov, ctx)


def ctb_apply_validated_donor_points(
    *,
    raw_merged: MutableJsonObject,
    sanitized_points: Mapping[str, JsonValue],
    bundle: Optional[ContributesSchemaBundle],
    donor: str,
    source_label: str,
    strict: bool,
    is_project_override: bool,
    prov: CtbProvenanceTracker,
    unique_owners: dict[str, dict[str, str]],
    issues: list[ValidationIssue],
    donor_bucket_overrides: Optional[Mapping[str, Mapping[str, MutableJsonObject]]] = None,
) -> None:
    """輸入累積 raw_merged、淨化擴充點與桶覆寫、Bundle、溯源器及唯一鍵表 -> 套用專案桶覆寫與分桶或策略合併並更新溯源（無 I/O） -> 原地更新無回傳不拋錯。"""
    if (not sanitized_points and not donor_bucket_overrides) or bundle is None:
        return
    raw_props = bundle.points_schema.get("properties")
    points_props: Mapping[str, JsonValue] = raw_props if isinstance(raw_props, Mapping) else {}
    raw_defs = bundle.points_schema.get("$defs")
    defs_map: JsonObject = raw_defs if isinstance(raw_defs, Mapping) else {}
    merge_ctx = _CtbMergeCtx(
        source_label=source_label,
        strict=strict,
        is_project_override=is_project_override,
        unique_owners=unique_owners,
        issues=issues,
    )
    if is_project_override and donor_bucket_overrides:
        for point_name, targeted_map in donor_bucket_overrides.items():
            if not targeted_map:
                continue
            raw_pt_sc = points_props.get(point_name)
            pt_schema_ov: JsonObject = raw_pt_sc if isinstance(raw_pt_sc, Mapping) else {}
            point_ptr = ctb_join_pointer("", point_name)
            existing_bucket = raw_merged.get(point_name)
            if not isinstance(existing_bucket, dict):
                existing_bucket = {}
                raw_merged[point_name] = existing_bucket
            bucket_touched = False
            for tgt_d, bk_val in targeted_map.items():
                tgt_ptr = ctb_join_pointer(point_ptr, tgt_d)
                if tgt_d in existing_bucket:
                    existing_bucket[tgt_d] = _ctb_merge_node(
                        existing_bucket[tgt_d], bk_val, tgt_ptr, pt_schema_ov, defs_map, MergeStrategy.MERGE, donor, prov, merge_ctx
                    )
                    if prov.has_donor(tgt_ptr, donor):
                        bucket_touched = True
                else:
                    bucket_touched = True
                    cloned_t = _ctb_clone_json_value(bk_val)
                    existing_bucket[tgt_d] = cloned_t
                    _ctb_seed_unique_owners_recursive(tgt_ptr, cloned_t, pt_schema_ov, defs_map, donor, merge_ctx)
                    prov.record_subtree(tgt_ptr, cloned_t, donor)
            if bucket_touched:
                prov.touch("", donor)
                prov.touch(point_ptr, donor)

    for point_name, point_val in sanitized_points.items():
        raw_pt_sc = points_props.get(point_name)
        pt_schema: JsonObject = raw_pt_sc if isinstance(raw_pt_sc, Mapping) else {}
        point_ptr = ctb_join_pointer("", point_name)
        is_bucket = (
            pt_schema.get("x-yscb-bucket-by-donor") is True
            or pt_schema.get("x-yscb-merge") == MergeStrategy.BUCKET_BY_DONOR.value
        )
        if is_bucket:
            existing_bucket = raw_merged.get(point_name)
            if not isinstance(existing_bucket, dict):
                existing_bucket = {}
                raw_merged[point_name] = existing_bucket
            donor_ptr = ctb_join_pointer(point_ptr, donor)
            if donor in existing_bucket:
                existing_bucket[donor] = _ctb_merge_node(
                    existing_bucket[donor], point_val, donor_ptr, pt_schema, defs_map, MergeStrategy.MERGE, donor, prov, merge_ctx
                )
                if prov.has_donor(donor_ptr, donor):
                    prov.touch("", donor)
                    prov.touch(point_ptr, donor)
            else:
                cloned_bucket_val = _ctb_clone_json_value(point_val)
                existing_bucket[donor] = cloned_bucket_val
                _ctb_seed_unique_owners_recursive(donor_ptr, cloned_bucket_val, pt_schema, defs_map, donor, merge_ctx)
                prov.touch("", donor)
                prov.touch(point_ptr, donor)
                prov.record_subtree(donor_ptr, cloned_bucket_val, donor)
            continue

        pt_strategy = _ctb_parse_strategy_tag(pt_schema.get("x-yscb-merge"), default=MergeStrategy.MERGE)
        if point_name in raw_merged:
            raw_merged[point_name] = _ctb_merge_node(
                raw_merged[point_name], point_val, point_ptr, pt_schema, defs_map, pt_strategy, donor, prov, merge_ctx
            )
            if prov.has_donor(point_ptr, donor):
                prov.touch("", donor)
        else:
            cloned_pt = _ctb_clone_json_value(point_val)
            raw_merged[point_name] = cloned_pt
            _ctb_seed_unique_owners_recursive(point_ptr, cloned_pt, pt_schema, defs_map, donor, merge_ctx)
            prov.touch("", donor)
            prov.record_subtree(point_ptr, cloned_pt, donor)
