"""將 ExtensionPointSpec 編譯為 Draft 2020-12 JSON Schema 契約包之編譯器。
職責邊界：萃取 ContribField、特化 $defs、放寬物件並封裝契約；不做 I/O 或合併。
信任等級：輸入為已驗內部邊界，基礎反射委由 SchemaExporter 守門。
並發與 I/O：純函式零 VFS/磁碟 I/O，局部狀態封閉於呼叫棧，可無鎖並行呼叫。
"""

from __future__ import annotations

import collections.abc as cabc
import copy
import dataclasses
from dataclasses import dataclass
from enum import Enum
import functools
import operator
from types import UnionType
from typing import (
    Annotated,
    Final,
    Literal,
    Mapping,
    Optional,
    Sequence,
    TypeVar,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)

from core.foundation.codec import SchemaExporter, resolve_dataclass_init_hints
from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary
from core.foundation.json_strict import JsonValue, MutableJsonObject
from core.foundation.primitives import (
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
    require_typed_tuple,
)
from core.metadata.contributes.spec import (
    ContribField,
    ContributesSchemaBundle,
    ExtensionPointSpec,
    MergeStrategy,
)

_CTB_DRAFT_2020_12_URI: Final[str] = "https://json-schema.org/draft/2020-12/schema"
_CTB_SCHEMA_BUNDLE_VERSION: Final[int] = 2
_CTB_VO_TYPE_NAMES: Final[frozenset[type[object]]] = frozenset(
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
        EnvHash,
    }
)


@dataclass(frozen=True, slots=True)
class _CtbExtractedFieldMeta:
    """封裝剝離 Annotated 後基底型別與 ContribField 之值物件。Post-init Invariants：frozen/slots 唯讀，未標註欄為 None，無需鎖。"""
    base_type: object
    merge: Optional[MergeStrategy] = None
    description: Optional[str] = None
    dedupe: Optional[bool] = None


def _ctb_extract_contrib_field(tp: object) -> _CtbExtractedFieldMeta:
    """輸入型別 tp -> 由外而內剝離 Annotated（含穿透 Optional）提取首個 ContribField，無鎖無 I/O -> 回傳 _CtbExtractedFieldMeta。"""
    cur = tp
    merge_val: Optional[MergeStrategy] = None
    desc_val: Optional[str] = None
    dedupe_val: Optional[bool] = None
    while True:
        orig = get_origin(cur)
        if orig is Annotated:
            ann_args = get_args(cur)
            if not ann_args:
                break
            for meta in ann_args[1:]:
                if isinstance(meta, ContribField):
                    if meta.merge is not None and merge_val is None:
                        merge_val = meta.merge
                    if meta.description.strip() and desc_val is None:
                        desc_val = meta.description.strip()
                    if dedupe_val is None:
                        dedupe_val = meta.dedupe
            cur = ann_args[0]
            continue
        if orig in (Union, UnionType):
            u_args = get_args(cur)
            non_none = [a for a in u_args if a is not type(None)]
            # Why: Optional[Annotated[T, ContribField]] 展開為二元 Union，需穿透提取策略並保留可選聯集。
            if len(non_none) == 1 and len(u_args) == 2 and get_origin(non_none[0]) is Annotated:
                inner_meta = _ctb_extract_contrib_field(non_none[0])
                if inner_meta.merge is not None and merge_val is None:
                    merge_val = inner_meta.merge
                if inner_meta.description is not None and desc_val is None:
                    desc_val = inner_meta.description
                if inner_meta.dedupe is not None and dedupe_val is None:
                    dedupe_val = inner_meta.dedupe
            break
        break
    return _CtbExtractedFieldMeta(
        base_type=cur,
        merge=merge_val,
        description=desc_val,
        dedupe=dedupe_val,
    )


def _ctb_rebuild_generic_alias(tp: object, origin: object, new_args: tuple[object, ...]) -> object:
    """輸入原始型別 tp、泛型 origin 與轉換後參數元組 -> 重組 Union/UnionType 或下標泛型別名，無鎖無 I/O -> 失敗退回 tp。"""
    if origin in (Union, UnionType):
        if len(new_args) == 1:
            return new_args[0]
        try:
            return functools.reduce(operator.or_, new_args)
        except TypeError:
            return Union[new_args]
    try:
        return operator.getitem(origin, new_args[0] if len(new_args) == 1 else new_args)
    except TypeError:
        return tp


def _ctb_strip_all_annotated(tp: object) -> object:
    """輸入型別 tp -> 遞迴剝除頂層與泛型參數（略過 Literal/Ellipsis）之 Annotated 並重組，無鎖無 I/O -> 回傳純淨型別，失敗退回 tp。"""
    while get_origin(tp) is Annotated:
        ann_args = get_args(tp)
        if not ann_args:
            return tp
        tp = ann_args[0]
    origin = get_origin(tp)
    args = get_args(tp)
    if origin is None or origin is Literal or not args:
        return tp
    stripped_args = tuple(Ellipsis if a is Ellipsis else _ctb_strip_all_annotated(a) for a in args)
    return _ctb_rebuild_generic_alias(tp, origin, stripped_args)


def _ctb_substitute_tv(tp: object, tv_map: Mapping[object, object]) -> object:
    """輸入泛型欄位 tp 與 tv_map -> 保留 Annotated 並遞迴替換 TypeVar 為具體型別後重組，無鎖無 I/O -> 回傳具象化型別，失敗退回 tp。"""
    if not tv_map:
        return tp
    if get_origin(tp) is Annotated:
        ann_args = get_args(tp)
        if not ann_args:
            return tp
        inner_sub = _ctb_substitute_tv(ann_args[0], tv_map)
        return Annotated[(inner_sub, *ann_args[1:])]
    if isinstance(tp, TypeVar):
        return tv_map.get(tp, tp)
    origin = get_origin(tp)
    args = get_args(tp)
    if origin is None or origin is Literal or not args:
        return tp
    sub_args = tuple(Ellipsis if a is Ellipsis else _ctb_substitute_tv(a, tv_map) for a in args)
    return _ctb_rebuild_generic_alias(tp, origin, sub_args)


def _ctb_canonical_enum_or_lit_key(val: object) -> Optional[str]:
    """輸入 Enum 或 Literal 值 val -> 解包 Enum 並按純型別轉 bool/int/str 為字串鍵，無鎖無 I/O -> 回傳 str 或不支援時 None。"""
    raw = val.value if isinstance(val, Enum) else val
    if type(raw) is bool:
        return "true" if raw else "false"
    if type(raw) is int:
        return str(raw)
    if type(raw) is str:
        return raw
    return None


def _ctb_export_map_key_schema(key_tp: object) -> MutableJsonObject:
    """輸入鍵型別 key_tp -> 解析 TypeVar、Union、Literal、Enum、純量與值物件建構鍵約束，無鎖無 I/O -> 回傳 propertyNames 字典。"""
    unwrapped = _ctb_extract_contrib_field(key_tp).base_type
    if isinstance(unwrapped, TypeVar):
        branches = unwrapped.__constraints__ or ((unwrapped.__bound__,) if unwrapped.__bound__ is not None else ())
        if not branches:
            return {"type": "string"}
        if len(branches) == 1:
            return _ctb_export_map_key_schema(branches[0])
        return {"anyOf": [_ctb_export_map_key_schema(b) for b in branches]}
    origin = get_origin(unwrapped)
    args = get_args(unwrapped)
    if origin in (Union, UnionType):
        return {"anyOf": [_ctb_export_map_key_schema(b) for b in args]}
    if origin is Literal:
        lit_keys: list[JsonValue] = []
        for arg in args:
            mapped = _ctb_canonical_enum_or_lit_key(arg)
            if mapped is not None:
                lit_keys.append(mapped)
        return {"type": "string", "enum": lit_keys}
    if unwrapped is str:
        return {"type": "string"}
    if unwrapped is bool:
        return {"type": "string", "enum": ["true", "false"]}
    if unwrapped is int:
        return {"type": "string", "pattern": "^(?:0|-?[1-9][0-9]*)$", "x-yscb-vo": "int_key"}
    if unwrapped is SnapshotGen:
        return {"type": "string", "pattern": "^(?:0|[1-9][0-9]*)$", "x-yscb-vo": "SnapshotGen_key"}
    if isinstance(unwrapped, type) and unwrapped in _CTB_VO_TYPE_NAMES:
        return {"type": "string", "x-yscb-vo": unwrapped.__name__}
    if isinstance(unwrapped, type) and issubclass(unwrapped, Enum):
        enum_keys: list[JsonValue] = []
        for member in unwrapped:
            mapped = _ctb_canonical_enum_or_lit_key(member)
            if mapped is not None:
                enum_keys.append(mapped)
        return {"type": "string", "enum": enum_keys}
    return {"type": "string"}


def _ctb_generic_params(dc_cls: type[object]) -> tuple[object, ...]:
    """輸入 dataclass dc_cls -> 安全讀取 __parameters__ 並驗為 tuple，無鎖無 I/O -> 具泛型參數回傳該 tuple，否則回傳 ()。"""
    try:
        params = dc_cls.__parameters__
    except AttributeError:
        return ()
    return params if isinstance(params, tuple) else ()


def _ctb_resolve_dc_hints(dc_cls: type[object]) -> dict[str, object]:
    """輸入 dataclass dc_cls -> 優先解析 init 提示，遇前向引用異常降級至 get_type_hints 與 fields，無鎖無 I/O -> 回傳欄位型別字典。"""
    try:
        return resolve_dataclass_init_hints(dc_cls)
    except (YscbError, NameError, TypeError, AttributeError, ValueError):
        try:
            return dict(get_type_hints(dc_cls, include_extras=True))
        except (NameError, TypeError, AttributeError):
            return {fld.name: fld.type for fld in dataclasses.fields(dc_cls) if fld.init}


@dataclass
class _CtbDefEnrichState:
    """富化期管理 $defs 模板、簽章分身與防循環之局部狀態。Post-init Invariants：pristine_defs 保原始快照，active_defs 防重入，限單執行緒局部用。"""
    pristine_defs: dict[str, MutableJsonObject]
    enriched_by_sig: dict[tuple[str, object], str]
    used_def_names: set[str]
    active_defs: set[str]


def _ctb_contrib_type_sig(tp: object, seen: frozenset[int] = frozenset()) -> object:
    """輸入型別 tp 與已訪 id 集 -> 以 id 阻斷自引用循環並結合 ContribField 計算特徵，無鎖無 I/O -> 回傳可雜湊 tuple 簽章。"""
    obj_id = id(tp)
    if obj_id in seen:
        return ("cycle",)
    next_seen = seen | {obj_id}
    meta = _ctb_extract_contrib_field(tp)
    meta_sig = (
        meta.merge.value if meta.merge is not None else None,
        meta.description,
        meta.dedupe,
    )
    base = meta.base_type
    orig = get_origin(base)
    args = get_args(base)
    if orig is not None:
        return (
            "gen",
            meta_sig,
            repr(orig),
            tuple("..." if a is Ellipsis else _ctb_contrib_type_sig(a, next_seen) for a in args),
        )
    return ("leaf", meta_sig, repr(base))


def _ctb_enrich_dc_fields(
    dc_cls: type[object],
    type_args: tuple[object, ...],
    dc_schema: MutableJsonObject,
    defs: dict[str, MutableJsonObject],
    state: _CtbDefEnrichState,
) -> None:
    """輸入 dataclass、泛型引數與節點 -> 替換欄位 TypeVar 後逐欄委派 _ctb_enrich_schema_node 原位富化，無鎖無 I/O -> 回傳 None。"""
    raw_props = dc_schema.get("properties")
    if not isinstance(raw_props, dict):
        return
    tv_map = dict(zip(_ctb_generic_params(dc_cls), type_args)) if type_args else {}
    hints = _ctb_resolve_dc_hints(dc_cls)
    for fld in dataclasses.fields(dc_cls):
        if not fld.init or fld.name not in raw_props or fld.name not in hints:
            continue
        prop_node = raw_props[fld.name]
        if not isinstance(prop_node, dict):
            continue
        field_tp = _ctb_substitute_tv(hints[fld.name], tv_map) if tv_map else hints[fld.name]
        _ctb_enrich_schema_node(field_tp, prop_node, defs, state)


def _ctb_enrich_schema_node(
    tp: object,
    schema_node: MutableJsonObject,
    defs: dict[str, MutableJsonObject],
    state: _CtbDefEnrichState,
) -> None:
    """輸入型別 tp、節點與 $defs 狀態 -> 寫入 x-yscb-*、按簽章對共用 $defs 寫時複製分身並遞迴容器，無鎖無 I/O -> active_defs 保終止。"""
    meta = _ctb_extract_contrib_field(tp)
    if meta.merge is not None:
        schema_node["x-yscb-merge"] = meta.merge.value
    if meta.description is not None:
        schema_node["description"] = meta.description
    if meta.dedupe is not None:
        schema_node["x-yscb-dedupe"] = meta.dedupe

    base = meta.base_type
    if isinstance(base, type) and base in _CTB_VO_TYPE_NAMES:
        schema_node["x-yscb-vo"] = base.__name__
        return

    ref_str = schema_node.get("$ref")
    if type(ref_str) is str and ref_str.startswith("#/$defs/"):
        def_name = ref_str[len("#/$defs/") :]
        # Why: 同一 @dataclass 掛載相異 ContribField 時，須按簽章對共用 $defs 寫時複製分身防污染。
        sig_key = (def_name, _ctb_contrib_type_sig(base))
        existing_target = state.enriched_by_sig.get(sig_key)
        if existing_target is not None:
            schema_node["$ref"] = f"#/$defs/{existing_target}"
            return
        if def_name in state.active_defs:
            return
        pristine_src = state.pristine_defs.get(def_name)
        if pristine_src is None and isinstance(defs.get(def_name), dict):
            pristine_src = copy.deepcopy(defs[def_name])
            state.pristine_defs[def_name] = pristine_src
        if isinstance(pristine_src, dict):
            if def_name not in state.used_def_names:
                actual_def = def_name
            else:
                seq = 2
                actual_def = f"{def_name}__{seq}"
                while actual_def in defs or actual_def in state.used_def_names:
                    seq += 1
                    actual_def = f"{def_name}__{seq}"
                defs[actual_def] = copy.deepcopy(pristine_src)
                schema_node["$ref"] = f"#/$defs/{actual_def}"
            state.used_def_names.add(actual_def)
            state.enriched_by_sig[sig_key] = actual_def
            target_def = defs.get(actual_def)
            if isinstance(target_def, dict):
                state.active_defs.add(actual_def)
                try:
                    orig_dc = get_origin(base)
                    if isinstance(orig_dc, type) and orig_dc not in _CTB_VO_TYPE_NAMES and dataclasses.is_dataclass(orig_dc):
                        _ctb_enrich_dc_fields(orig_dc, get_args(base), target_def, defs, state)
                    elif isinstance(base, type) and base not in _CTB_VO_TYPE_NAMES and dataclasses.is_dataclass(base):
                        _ctb_enrich_dc_fields(base, (), target_def, defs, state)
                finally:
                    state.active_defs.discard(actual_def)
        return

    origin = get_origin(base)
    args = get_args(base)
    if isinstance(origin, type) and origin not in _CTB_VO_TYPE_NAMES and dataclasses.is_dataclass(origin):
        _ctb_enrich_dc_fields(origin, args, schema_node, defs, state)
        return
    if isinstance(base, type) and base not in _CTB_VO_TYPE_NAMES and dataclasses.is_dataclass(base):
        _ctb_enrich_dc_fields(base, (), schema_node, defs, state)
        return

    if origin in (Union, UnionType):
        any_of = schema_node.get("anyOf")
        if isinstance(any_of, list) and len(any_of) == len(args):
            for branch_tp, branch_sc in zip(args, any_of):
                if isinstance(branch_sc, dict):
                    _ctb_enrich_schema_node(branch_tp, branch_sc, defs, state)
        else:
            collapsed = _ctb_strip_all_annotated(base)
            col_origin = get_origin(collapsed)
            col_args = get_args(collapsed)
            if col_origin in (Union, UnionType) and isinstance(any_of, list) and len(any_of) == len(col_args):
                for branch_tp, branch_sc in zip(col_args, any_of):
                    if isinstance(branch_sc, dict):
                        _ctb_enrich_schema_node(branch_tp, branch_sc, defs, state)
            elif col_origin not in (Union, UnionType) and "anyOf" not in schema_node:
                _ctb_enrich_schema_node(collapsed, schema_node, defs, state)
    elif origin is tuple:
        if len(args) == 2 and args[1] is Ellipsis:
            items_sc = schema_node.get("items")
            if isinstance(items_sc, dict):
                _ctb_enrich_schema_node(args[0], items_sc, defs, state)
        else:
            pfx = schema_node.get("prefixItems")
            if isinstance(pfx, list) and len(pfx) == len(args):
                for elem_tp, elem_sc in zip(args, pfx):
                    if isinstance(elem_sc, dict):
                        _ctb_enrich_schema_node(elem_tp, elem_sc, defs, state)
    elif origin in (list, Sequence, cabc.Sequence, frozenset) and args:
        items_sc = schema_node.get("items")
        if isinstance(items_sc, dict):
            _ctb_enrich_schema_node(args[0], items_sc, defs, state)
    elif origin in (dict, Mapping, cabc.Mapping) and len(args) == 2:
        if args[0] is not str:
            schema_node["propertyNames"] = _ctb_export_map_key_schema(args[0])
        add_props = schema_node.get("additionalProperties")
        if isinstance(add_props, dict):
            _ctb_enrich_schema_node(args[1], add_props, defs, state)


def _ctb_rewrite_def_refs(node: JsonValue, rename_map: Mapping[str, str]) -> JsonValue:
    """輸入子樹與 rename_map -> 非空時遞迴重建容器並改寫 '#/$defs/<old>' 引用，無鎖無 I/O -> 回傳新 JsonValue（表空原樣回傳）。"""
    if not rename_map:
        return node
    if isinstance(node, dict):
        rewritten: MutableJsonObject = {}
        for k, v in node.items():
            if k == "$ref" and type(v) is str and v.startswith("#/$defs/"):
                old_def = v[len("#/$defs/") :]
                new_def = rename_map.get(old_def, old_def)
                rewritten[k] = f"#/$defs/{new_def}"
            else:
                rewritten[k] = _ctb_rewrite_def_refs(v, rename_map)
        return rewritten
    if isinstance(node, list):
        return [_ctb_rewrite_def_refs(item, rename_map) for item in node]
    return node


def _ctb_relax_closed_object_schemas(node: object) -> None:
    """輸入非嚴格節點 -> 遞迴走訪容器（跳過 default 值）將封閉物件 additionalProperties 改為 True，無鎖無 I/O -> 原位修改回傳 None。"""
    if isinstance(node, dict):
        if node.get("type") == "object" and "properties" in node and node.get("additionalProperties") is False:
            node["additionalProperties"] = True
        for k, sub in node.items():
            # Why: 放寬非嚴格物件時須跳過 default 鍵，避免將業務預設字典誤判為 Schema 節點竄改。
            if k != "default":
                _ctb_relax_closed_object_schemas(sub)
    elif isinstance(node, list):
        for item in node:
            _ctb_relax_closed_object_schemas(item)


def _ctb_hoist_point_defs(
    point_name: str,
    point_schema: MutableJsonObject,
    local_defs: dict[str, MutableJsonObject],
    merged_defs: dict[str, MutableJsonObject],
) -> MutableJsonObject:
    """輸入點名、Schema、local_defs 與 merged_defs -> 以不動點迴圈重命名異構定義並重寫 $ref 後匯入，無鎖無 I/O -> 回傳對齊字典。"""
    if not local_defs:
        return point_schema
    if not merged_defs:
        merged_defs.update(local_defs)
        return point_schema
    rename_map: dict[str, str] = {}
    used_targets: set[str] = set()
    changed = True
    while changed:
        changed = False
        for def_key, def_val in local_defs.items():
            if def_key in rename_map:
                continue
            rewritten_cand = _ctb_rewrite_def_refs(def_val, rename_map)
            # Why: 採不動點重命名迴圈，確保跨點直接與間接衝突之 $ref 連鎖更新且同構定義共用。
            if def_key in merged_defs and merged_defs[def_key] != rewritten_cand:
                cand = f"{point_name}_{def_key}"
                seq = 2
                while cand in merged_defs or cand in local_defs or cand in used_targets:
                    cand = f"{point_name}_{def_key}_{seq}"
                    seq += 1
                rename_map[def_key] = cand
                used_targets.add(cand)
                changed = True

    for def_key, def_val in local_defs.items():
        target_key = rename_map.get(def_key, def_key)
        rewritten_def = _ctb_rewrite_def_refs(def_val, rename_map)
        if isinstance(rewritten_def, dict):
            merged_defs[target_key] = rewritten_def

    rewritten_point = _ctb_rewrite_def_refs(point_schema, rename_map)
    return rewritten_point if isinstance(rewritten_point, dict) else point_schema


def compile_extension_points(
    target_module: ModuleId,
    specs: Sequence[ExtensionPointSpec[object]],
) -> ContributesSchemaBundle:
    """輸入 ModuleId 與 specs -> 驗唯一性、匯出富化 Schema 並合併 $defs，無鎖無 I/O -> 回傳契約包；型別錯拋 ValueError，重名或失敗拋 YscbError。"""
    if not isinstance(target_module, ModuleId):
        raise ValueError(f"compile_extension_points target_module must be ModuleId, got {target_module!r}")
    spec_tuple = require_typed_tuple(specs, ExtensionPointSpec, "compile_extension_points.specs")

    seen_names: set[str] = set()
    points_props: MutableJsonObject = {}
    merged_defs: dict[str, MutableJsonObject] = {}

    for spec in spec_tuple:
        if spec.name in seen_names:
            raise YscbError(
                ErrorCode.CONTRIBUTES_INVALID,
                f"Duplicate extension point '{spec.name}' declared on module '{target_module.value}'.",
            )
        seen_names.add(spec.name)
        try:
            exported = SchemaExporter.export(spec.payload_type, title=spec.name)
        except YscbError as exc:
            raise YscbError(
                ErrorCode.CONTRIBUTES_INVALID,
                f"Failed to compile extension point '{spec.name}' on '{target_module.value}': {safe_exception_summary(exc)}",
            ) from exc

        exported.pop("$schema", None)
        raw_local_defs = exported.pop("$defs", {})
        local_defs: dict[str, MutableJsonObject] = {}
        if isinstance(raw_local_defs, dict):
            for dk, dv in raw_local_defs.items():
                if type(dk) is str and isinstance(dv, dict):
                    local_defs[dk] = dv

        enrich_state = _CtbDefEnrichState(
            pristine_defs={},
            enriched_by_sig={},
            used_def_names=set(),
            active_defs=set(),
        )
        _ctb_enrich_schema_node(spec.payload_type, exported, local_defs, enrich_state)

        if not spec.strict_fields:
            _ctb_relax_closed_object_schemas(exported)
            for def_node in local_defs.values():
                if isinstance(def_node, dict):
                    _ctb_relax_closed_object_schemas(def_node)
        hoisted_point = _ctb_hoist_point_defs(spec.name, exported, local_defs, merged_defs)
        hoisted_point["x-yscb-merge"] = spec.merge_strategy.value
        hoisted_point["x-yscb-strict-fields"] = spec.strict_fields
        if spec.merge_strategy == MergeStrategy.BUCKET_BY_DONOR:
            hoisted_point["x-yscb-bucket-by-donor"] = True
        if spec.description:
            hoisted_point["description"] = spec.description

        points_props[spec.name] = hoisted_point

    points_schema: MutableJsonObject = {
        "$schema": _CTB_DRAFT_2020_12_URI,
        "title": f"{target_module.value}.contributes",
        "type": "object",
        "properties": points_props,
        "additionalProperties": False,
        "$defs": merged_defs,
    }
    return ContributesSchemaBundle(
        target_module=target_module,
        schema_version=_CTB_SCHEMA_BUNDLE_VERSION,
        points_schema=points_schema,
    )
