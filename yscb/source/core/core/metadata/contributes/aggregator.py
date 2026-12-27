"""純記憶體兩階拓撲擴充點聚合器與強型別解碼協調模組。
職責邊界：負責模組拓撲序與專案覆寫之五大 MergeStrategy 合併、ProvenanceGraph 溯源、core 內建擴充點附加校驗及解碼；不負責 Schema 編譯、基礎驗證、快取落盤或 VFS 掛載組裝。
信任等級：磁碟 _schema.json、contributes/*.json、contribute.json 與 validate_donor_file 輸入屬外部不可信組態，須經防連結包含讀取、strict_parse_json_object 與驗證器淨化；HostPath、ModuleId、ModuleManifest 與 DataclassCodec 屬已驗證內部邊界。
並發與鎖順序／I/O 不變量：ContributesAggregator 以單一 RLock 保護 _reload_gen、拓撲清單與快取映射；所有磁碟 stat／讀取與合併皆於鎖外執行，僅於世代與前後 stat 簽章一致時短暫持鎖更新快取，嚴守零持鎖 I/O 與零磁碟寫入。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import os
import re
import stat
import threading
from types import MappingProxyType
from typing import Final, Optional, Sequence

from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    has_symlink_raw_path,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    try_resolve_contained_subpath,
)
from core.foundation.codec import DataclassCodec
from core.foundation.dag import DagNodeSpec, compile_dag
from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary
from core.foundation.primitives import (
    IS_WINDOWS,
    HostPath,
    JsonObject,
    JsonValue,
    ModuleId,
    MutableJsonObject,
    SemanticUri,
    SpaceId,
    TaskId,
    clone_strict_json_object,
    is_valid_type_annotation,
    require_pure_bool,
    require_pure_str,
    require_typed_tuple,
    strict_parse_json_object,
)
from core.metadata.config import ModuleManifest
from core.metadata.contributes.compiler import compile_extension_points
from core.metadata.contributes.provenance import (
    CtbProvenanceTracker,
    ProvenanceGraph,
    ctb_join_pointer,
)
from core.metadata.contributes.spec import (
    ContributesSchemaBundle,
    ExtensionPointSpec,
    MergeStrategy,
    TPoint,
    ctb_deep_freeze_json,
)
from core.metadata.contributes.validator import (
    ValidationIssue,
    ValidationReport,
    ValidationSeverity,
    ctb_canonical_json_key,
    ctb_deref_schema,
    ctb_deref_schema_info,
    ctb_extract_unique_item_id,
    ctb_schema_branch_matches_strict,
    ctb_validate_donor_payload,
    validate_locale_bundle,
)

_EMPTY_LIVE_SPECS: Final[Mapping[ModuleId, Sequence[ExtensionPointSpec[object]]]] = MappingProxyType({})
_PROJECT_DONOR_LABEL: Final[str] = "project"
_CORE_TARGET_ID: Final[ModuleId] = ModuleId("core")
@dataclass(frozen=True, slots=True)
class AggregatedContributes:
    """承載單一目標聚合後純淨業務 JSON、ProvenanceGraph 與警告之不可變結果容器。Post-init Invariants：frozen=True，raw_merged 經深拷貝並以 ctb_deep_freeze_json 遞迴凍結（零魔術鍵），warnings 恆為 ValidationIssue 元組，無內部鎖。"""

    target_module: ModuleId
    raw_merged: JsonObject
    provenance: ProvenanceGraph
    warnings: tuple[ValidationIssue, ...] = ()

    def __post_init__(self) -> None:
        """輸入建構欄位 -> 驗證型別並將 raw_merged 深拷貝與遞迴凍結（無鎖無 I/O） -> 無回傳；型別或純 JSON 違規拋錯。"""
        if not isinstance(self.target_module, ModuleId):
            raise ValueError(
                f"AggregatedContributes.target_module must be ModuleId, got {self.target_module!r}"
            )
        cloned = clone_strict_json_object(
            self.raw_merged,
            label="AggregatedContributes.raw_merged",
        )
        object.__setattr__(self, "raw_merged", ctb_deep_freeze_json(cloned))
        if not isinstance(self.provenance, ProvenanceGraph):
            raise ValueError(
                f"AggregatedContributes.provenance must be ProvenanceGraph, got {self.provenance!r}"
            )
        object.__setattr__(
            self,
            "warnings",
            require_typed_tuple(self.warnings, ValidationIssue, "AggregatedContributes.warnings"),
        )

    def has_point(self, point_name: str) -> bool:
        """輸入 point_name -> 驗證非空純 str 後查唯讀 raw_merged 頂層鍵（無鎖無 I/O） -> 存在回傳 True 否則 False；非法字串拋錯。"""
        require_pure_str(point_name, "point_name", non_empty=True)
        return point_name in self.raw_merged

    def decode_point(self, point_name: str, target_cls: type[TPoint]) -> TPoint:
        """輸入非空 point_name 與 target_cls -> 驗標註與鍵存在後委由 DataclassCodec 解碼（無 I/O） -> 回傳 TPoint；缺席或解碼失敗拋 YscbError。"""
        require_pure_str(point_name, "point_name", non_empty=True)
        if not is_valid_type_annotation(target_cls):
            raise YscbError(
                ErrorCode.CONTRIBUTES_INVALID,
                f"Invalid target_cls annotation {target_cls!r} when decoding '{point_name}'.",
            )
        if point_name not in self.raw_merged:
            raise YscbError(
                ErrorCode.CONTRIBUTES_INVALID,
                f"Extension point '{point_name}' is not present in aggregated contributes for '{self.target_module.value}'.",
            )
        try:
            decoded: TPoint = DataclassCodec.decode(target_cls, self.raw_merged[point_name])
            return decoded
        except (YscbError, TypeError, ValueError) as exc:
            raise YscbError(
                ErrorCode.CONTRIBUTES_INVALID,
                f"Failed to decode extension point '{point_name}' on '{self.target_module.value}': {safe_exception_summary(exc)}",
            ) from exc

    def decode_donor_bucket(self, point_name: str, item_cls: type[TPoint]) -> Mapping[str, TPoint]:
        """輸入分桶名與 item_cls -> 逐 donor 以 DataclassCodec 解碼並封裝唯讀映射（無 I/O） -> 缺席回傳空映射否則唯讀桶；非映射或失敗拋 YscbError。"""
        require_pure_str(point_name, "point_name", non_empty=True)
        if not is_valid_type_annotation(item_cls):
            raise YscbError(
                ErrorCode.CONTRIBUTES_INVALID,
                f"Invalid item_cls annotation {item_cls!r} when decoding donor bucket '{point_name}'.",
            )
        if point_name not in self.raw_merged:
            return MappingProxyType({})
        raw_bucket = self.raw_merged[point_name]
        if not isinstance(raw_bucket, Mapping):
            raise YscbError(
                ErrorCode.CONTRIBUTES_INVALID,
                f"Extension point '{point_name}' on '{self.target_module.value}' is not a donor bucket mapping.",
            )
        decoded_bucket: dict[str, TPoint] = {}
        for donor_key, donor_payload in raw_bucket.items():
            try:
                decoded_item: TPoint = DataclassCodec.decode(item_cls, donor_payload)
            except (YscbError, TypeError, ValueError) as exc:
                raise YscbError(
                    ErrorCode.CONTRIBUTES_INVALID,
                    f"Failed to decode donor '{donor_key}' in extension point '{point_name}': {safe_exception_summary(exc)}",
                ) from exc
            decoded_bucket[donor_key] = decoded_item
        return MappingProxyType(decoded_bucket)


@dataclass(slots=True)
class _CtbMergeCtx:
    """單次貢獻合併期間傳遞嚴格度、專案覆寫旗標、UNIQUE 擁有者表、診斷串列與工作區根路徑之私有短期可變上下文。Post-init Invariants：僅於單執行緒合併堆疊內存活且無鎖保護，unique_owners 與 issues 原地累積不直接外洩。"""
    source_label: str
    strict: bool
    is_project_override: bool
    unique_owners: dict[str, dict[str, str]]
    issues: list[ValidationIssue]
    unique_schema_memo: dict[int, bool] = field(default_factory=dict)
    unique_schema_pinned: list[object] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _CtbLoadedJsonResult:
    """封裝受限目錄可選 JSON 檔之非跟隨讀取結果，區分缺席、成功載入與違規錯誤之私有不可變物件。Post-init Invariants：frozen=True 無鎖；present=False 時負載與錯誤皆 None，present=True 時兩者互斥非空。"""
    present: bool
    payload: Optional[MutableJsonObject]
    error_message: Optional[str]


def _ctb_clone_json_value(val: JsonValue) -> JsonValue:
    """輸入合法 JsonValue -> 遞迴將映射轉新 dict、序列轉新 list，純量保留（無鎖無 I/O） -> 回傳結構隔離之可變副本，正常輸入不拋錯。"""
    if isinstance(val, Mapping):
        return {k: _ctb_clone_json_value(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_ctb_clone_json_value(item) for item in val]
    return val


def _ctb_topo_rank_key(mod_id: ModuleId) -> tuple[int, str]:
    """輸入已驗證 ModuleId -> 將 'core' 賦予優先序 0、其餘賦予 1 並配對字典序（無鎖無 I/O） -> 回傳決定性 (int, str) 比較鍵不拋錯。"""
    return (0 if mod_id.value == "core" else 1, mod_id.value)


def _ctb_sort_manifests_topologically(manifests: Sequence[ModuleManifest]) -> tuple[ModuleManifest, ...]:
    """輸入 ModuleManifest 序列 -> 驗唯一 ID 後委派 compile_dag 執行 Kahn 拓撲排序並決定性附加循環項（無 I/O） -> 回傳拓撲元組；重複或型別錯拋錯。"""
    manifest_tuple = require_typed_tuple(manifests, ModuleManifest, "manifests")
    by_id: dict[ModuleId, ModuleManifest] = {}
    for manifest in manifest_tuple:
        if manifest.id in by_id:
            raise ValueError(f"Duplicate ModuleManifest id in ContributesAggregator: {manifest.id.value!r}")
        by_id[manifest.id] = manifest

    dag_nodes = tuple(
        DagNodeSpec(
            id=mid,
            after=tuple(dep_id for dep_id in manifest.dependencies.keys() if dep_id != mid),
        )
        for mid, manifest in by_id.items()
    )
    compiled = compile_dag(
        dag_nodes,
        key_fn=_ctb_topo_rank_key,
        missing_target="ignore",
        on_cycle="append_remaining",
    )
    return tuple(by_id[mid] for mid in compiled.order)


def _ctb_compile_live_specs_map(
    live_specs: Mapping[ModuleId, Sequence[ExtensionPointSpec[object]]],
) -> dict[ModuleId, ContributesSchemaBundle]:
    """輸入 ModuleId 對 ExtensionPointSpec 序列映射 -> 驗證型別後逐模組呼叫 compile_extension_points（無 I/O） -> 回傳契約字典；非法輸入拋錯。"""
    if not isinstance(live_specs, Mapping):
        raise ValueError(f"ContributesAggregator.live_specs must be a Mapping, got {live_specs!r}")
    compiled: dict[ModuleId, ContributesSchemaBundle] = {}
    for mod_id, specs in live_specs.items():
        if not isinstance(mod_id, ModuleId):
            raise ValueError(f"live_specs key must be ModuleId, got {mod_id!r}")
        compiled[mod_id] = compile_extension_points(mod_id, specs)
    return compiled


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
                isinstance(ps, Mapping) and _ctb_branch_matches_value(ps, pv, defs, _depth + 1, next_seen, eff_memo, eff_pinned, eff_budget)
                for ps, pv in zip(pfx, val)
            )
            eff_memo[m_key] = res_pfx
            return res_pfx
        items_sc = resolved.get("items")
        if items_sc is False:
            return len(val) == 0
        if isinstance(items_sc, Mapping):
            res_it = all(
                _ctb_branch_matches_value(items_sc, elem, defs, _depth + 1, next_seen, eff_memo, eff_pinned, eff_budget) for elem in val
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
                _ctb_branch_matches_value(add_props, v, defs, _depth + 1, next_seen, eff_memo, eff_pinned, eff_budget) for v in val.values()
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


_UNKNOWN_UNIQUE_OWNER: Final[str] = "<unknown>"


def _ctb_prune_unique_owners(ptr: str, ctx: _CtbMergeCtx) -> None:
    """輸入遭替換之 JSON Pointer ptr 與 _CtbMergeCtx -> 原地刪除 unique_owners 中等於 ptr 或具該前綴之舊紀錄（無 I/O） -> 無回傳不拋錯。"""
    if ptr == "":
        ctx.unique_owners.clear()
        return
    prefix = f"{ptr}/"
    stale_keys = [k for k in ctx.unique_owners if k == ptr or k.startswith(prefix)]
    for k in stale_keys:
        del ctx.unique_owners[k]


_CTB_UNIQUE_SCAN_MAX_DEPTH: Final[int] = 64
_CTB_UNIQUE_SCAN_MAX_NODES: Final[int] = 2048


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
                    existing[key],
                    raw_inc,
                    child_ptr,
                    child_sc,
                    defs,
                    MergeStrategy.MERGE,
                    donor,
                    prov,
                    ctx,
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
                    existing[exist_idx],
                    raw_inc,
                    elem_ptr,
                    item_sc,
                    defs,
                    MergeStrategy.MERGE,
                    donor,
                    prov,
                    ctx,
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


# Why: 嚴禁非 core 組態覆寫內建 14 組標準掛載與控制面保留 URI Scheme，亦禁止經由 spaces 或 readonly compose 越權掛載受保護子樹。
CTB_RESERVED_BUILTIN_URI_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "yscb",
        "yscb.host",
        "project",
        "module",
        "module.source",
        "module.build",
        "module.mirror",
        "config",
        "config.local",
        "cache",
        "storage",
        "storage.local",
        "snapshot",
        "yscb.venv",
        "yscb.mirror",
        "yscb.snapshots",
        "temp",
    }
)
_FORBIDDEN_NONCORE_TARGET_URI_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "yscb.host",
        "module",
        "module.source",
        "module.build",
        "module.mirror",
        "snapshot",
        "yscb.venv",
        "yscb.mirror",
        "yscb.snapshots",
        "temp",
    }
)
_RESERVED_YSCB_TARGET_FIRST_SEGS: Final[frozenset[str]] = frozenset(
    {
        ".modules",
        ".build",
        ".mirror",
        ".snapshots",
        ".temp",
        ".venv",
        ".git",
        ".cache",
        "config",
        "config.local",
        "storage",
        "storage.local",
        "source",
        "yscb.config.json",
        "yscb.config.local.json",
        "yscb.py",
        ".gitignore",
        ".yscbignore",
    }
)
_ISOLATED_MODULE_TARGET_URI_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "config",
        "config.local",
        "cache",
        "storage",
        "storage.local",
    }
)
_FORBIDDEN_PROJECT_SPACE_ENTRY_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "yscb",
        "yscb.host",
        "yscb.venv",
        "yscb.mirror",
        "yscb.snapshots",
        "snapshot",
        "module",
        "module.build",
        "module.mirror",
        "config",
        "config.local",
        "storage",
        "storage.local",
        "cache",
        "temp",
    }
)
_KERNEL_ONLY_SPACE_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "yscb",
        "module.mirror",
        "snapshot",
        "yscb.venv",
        "yscb.mirror",
        "yscb.snapshots",
        "temp",
    }
)
_RULE_WILDCARD_CHARS: Final[frozenset[str]] = frozenset({"*", "?", "["})


@dataclass(frozen=True, slots=True)
class CtbSpaceClosureNode:
    """空間閉包檢查節點。Post-init Invariants：frozen 不可變，供 readonly 遞迴審計 compose 與 presets。"""

    entries: tuple[SemanticUri, ...]
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    presets: tuple[str, ...]
    compose: tuple[str, ...]


def ctb_extract_embedded_space_rule_uri(raw_pattern: str) -> Optional[SemanticUri]:
    """輸入 include/exclude 規則字串 -> 剝除註解與 '!' 並擷取萬用字元前靜態基底 URI 交 SemanticUri.parse（無鎖無 I/O） -> 回傳 SemanticUri 或 None，語法錯誤拋 ValueError。"""
    cleaned = raw_pattern.strip()
    if not cleaned or cleaned.startswith("#"):
        return None
    if cleaned.startswith("!"):
        cleaned = cleaned[1:].strip()
    if "://" not in cleaned:
        return None
    scheme_part, rest_part = cleaned.split("://", 1)
    scheme_clean = scheme_part.strip()
    rest_clean = rest_part.strip().lstrip("/\\").replace("\\", "/").rstrip("/")
    wildcard_idx = -1
    for idx, ch in enumerate(rest_clean):
        if ch in _RULE_WILDCARD_CHARS:
            wildcard_idx = idx
            break
    if wildcard_idx == -1:
        base_rel = rest_clean
    else:
        static_prefix = rest_clean[:wildcard_idx]
        base_rel = static_prefix.rsplit("/", 1)[0] if "/" in static_prefix else ""
    raw_uri_str = f"{scheme_clean}://{base_rel}" if base_rel else f"{scheme_clean}://"
    return SemanticUri.parse(raw_uri_str)


def ctb_check_contributed_target_uri(target_uri: SemanticUri, owner: str) -> Optional[str]:
    """輸入 uri_schemes 目標 SemanticUri 與擁有者 -> 攔截控制面禁區、專案級 '@/' 與跨模組私有區越權（無鎖無 I/O） -> 合法回 None，違規回錯誤訊息。"""
    if owner == "core":
        return None
    if owner == "project" and target_uri.uses_module_placeholder:
        return f"Project URI scheme cannot use '@/' module placeholder in '{target_uri}'."
    bound = target_uri
    if owner != "project" and target_uri.uses_module_placeholder:
        try:
            bound = target_uri.bind_module(ModuleId(owner))
        except ValueError as exc:
            return str(exc)
    if bound.scheme == "yscb":
        if not bound.rel_path:
            return f"URI scheme owner '{owner}' cannot alias bare 'yscb://' workspace root."
        segs = [s.casefold() for s in bound.rel_path.split("/") if s]
        if not segs or any(s == ".git" for s in segs):
            return f"URI scheme owner '{owner}' cannot alias protected yscb subtree '{target_uri}'."
        first_seg = segs[0]
        if first_seg in _RESERVED_YSCB_TARGET_FIRST_SEGS or first_seg.startswith((".staging_", ".tmp_")):
            return f"URI scheme owner '{owner}' cannot alias protected yscb subtree '{target_uri}'."
        return None
    if bound.scheme in _FORBIDDEN_NONCORE_TARGET_URI_SCHEMES:
        return f"URI scheme owner '{owner}' cannot alias protected scheme '{bound.scheme}://'."
    if owner == "project":
        if bound.scheme in _ISOLATED_MODULE_TARGET_URI_SCHEMES:
            return f"Project URI scheme cannot alias module-scoped scheme '{bound.scheme}://'."
        return None
    if bound.scheme in _ISOLATED_MODULE_TARGET_URI_SCHEMES:
        first_seg = bound.rel_path.split("/", 1)[0] if bound.rel_path else ""
        if first_seg != owner:
            return f"Module '{owner}' URI scheme cannot alias foreign '{bound.scheme}://' target '{target_uri}'."
    return None


def ctb_check_space_uri_boundary(
    uri: SemanticUri,
    owner: str,
    *,
    is_readonly_space: bool = False,
    authorized_schemes: frozenset[str] = frozenset(),
) -> Optional[str]:
    """輸入 spaces 內 SemanticUri、擁有者、唯讀旗標與授權 Scheme 集合 -> 對齊 SpaceRegistry 攔截核心保留區、'@/' 誤用、跨模組私有區與未授權 readonly 鎖定（無 I/O） -> 合法回 None，違規回錯誤訊息。"""
    if owner == "core":
        return None
    scheme = uri.scheme
    if scheme in _KERNEL_ONLY_SPACE_SCHEMES:
        return f"Space owner '{owner or 'project'}' cannot reference kernel-reserved scheme '{scheme}://'."
    if owner in ("", "project"):
        if uri.uses_module_placeholder:
            return f"Project space override cannot use '@/' module placeholder in '{uri}'."
        if scheme in _FORBIDDEN_PROJECT_SPACE_ENTRY_SCHEMES or (is_readonly_space and scheme == "module.source"):
            return f"Project space override cannot reference protected or module-scoped scheme '{scheme}://'."
        return None
    if is_readonly_space and scheme in authorized_schemes:
        return None
    if is_readonly_space and scheme in ("module", "config", "yscb.host"):
        return f"Module readonly space '{owner}/readonly' cannot lock '{scheme}://'."
    bound = uri
    if uri.uses_module_placeholder:
        try:
            bound = uri.bind_module(ModuleId(owner))
        except ValueError as exc:
            return str(exc)
    first_seg = bound.rel_path.split("/", 1)[0] if bound.rel_path else ""
    if is_readonly_space and scheme in ("config.local", "cache", "storage.local", "storage", "module.source", "module.build"):
        if first_seg != owner:
            return f"Module readonly space '{owner}/readonly' cannot lock foreign '{scheme}://' URI '{uri}'."
    if scheme in ("module", "config.local", "cache", "storage.local", "config") and first_seg != owner:
        return f"Module space owner '{owner}' cannot reference foreign '{scheme}://' URI '{uri}'."
    return None


def ctb_audit_readonly_closure_nodes(
    owner: str,
    owner_nodes: Mapping[str, CtbSpaceClosureNode],
    *,
    authorized_schemes: frozenset[str] = frozenset(),
) -> Optional[str]:
    """輸入非 core 擁有者、空間節點映射與授權 Scheme -> 遞迴審計 readonly 之正向 compose 與 presets 閉包是否含環、越界擁有者或唯讀禁鎖 URI（無 I/O） -> 合法回 None，違規回原因字串。"""
    if owner == "core" or "readonly" not in owner_nodes:
        return None
    visited: set[str] = set()

    def _dfs(sp_short: str, path_stack: tuple[str, ...]) -> Optional[str]:
        if sp_short in path_stack:
            return f"Circular compose/preset reference in readonly space '{owner}/readonly': {' -> '.join((*path_stack, sp_short))}"
        if sp_short in visited:
            return None
        node = owner_nodes.get(sp_short)
        if node is None:
            return f"Readonly space '{owner}/readonly' references undefined space '{owner}/{sp_short}'."
        for ent_u in node.entries:
            err_u = ctb_check_space_uri_boundary(
                ent_u, owner, is_readonly_space=True, authorized_schemes=authorized_schemes
            )
            if err_u is not None:
                return err_u
        for raw_rule in (*node.include, *node.exclude):
            try:
                emb_u = ctb_extract_embedded_space_rule_uri(raw_rule)
            except ValueError as exc:
                return f"Invalid embedded URI in '{owner}/{sp_short}': {exc}"
            if emb_u is not None:
                err_ru = ctb_check_space_uri_boundary(
                    emb_u, owner, is_readonly_space=True, authorized_schemes=authorized_schemes
                )
                if err_ru is not None:
                    return err_ru
        next_stack = (*path_stack, sp_short)
        for raw_pre in node.presets:
            pre_s = raw_pre.strip()
            if not pre_s or pre_s.startswith("!"):
                continue
            if "/" in pre_s:
                try:
                    pre_sid = SpaceId.parse(pre_s)
                except ValueError as exc:
                    return f"Invalid preset SpaceId '{pre_s}' in '{owner}/{sp_short}': {exc}"
                if pre_sid.owner == "core":
                    continue
                if pre_sid.owner != owner or pre_sid.name not in owner_nodes:
                    return f"Readonly space '{owner}/readonly' cannot inherit foreign or missing preset '{pre_s}'."
                sub_err = _dfs(pre_sid.name, next_stack)
                if sub_err is not None:
                    return sub_err
            elif pre_s in owner_nodes:
                sub_err = _dfs(pre_s, next_stack)
                if sub_err is not None:
                    return sub_err
            elif pre_s not in ("workspace", "gitignore"):
                return f"Readonly space '{owner}/readonly' references unknown preset '{pre_s}'."
        for raw_comp in node.compose:
            comp_s = raw_comp.strip()
            if not comp_s:
                continue
            is_neg = comp_s.startswith("!")
            comp_body = comp_s[1:].strip() if is_neg else comp_s
            if is_neg:
                if "/" in comp_body:
                    try:
                        neg_sid = SpaceId.parse(comp_body)
                    except ValueError as exc:
                        return f"Invalid negated compose SpaceId '{comp_body}': {exc}"
                    if neg_sid.owner == owner and neg_sid.name not in owner_nodes:
                        return f"Readonly space '{owner}/readonly' negates undefined space '{comp_body}'."
                continue
            if "/" not in comp_body:
                return f"Non-core readonly space '{owner}/readonly' cannot compose union space '{comp_body}'."
            try:
                comp_sid = SpaceId.parse(comp_body)
            except ValueError as exc:
                return f"Invalid compose SpaceId '{comp_body}' in '{owner}/{sp_short}': {exc}"
            if comp_sid.owner != owner or comp_sid.name not in owner_nodes:
                return f"Non-core readonly space '{owner}/readonly' cannot compose foreign or missing space '{comp_body}'."
            sub_err = _dfs(comp_sid.name, next_stack)
            if sub_err is not None:
                return sub_err
        visited.add(sp_short)
        return None

    return _dfs("readonly", ())


def _ctb_build_closure_node_from_raw(sp_val: Mapping[str, JsonValue]) -> Optional[CtbSpaceClosureNode]:
    """輸入原始 space 字典 -> 解析 entries/include/exclude/presets/compose 為 CtbSpaceClosureNode（無 I/O） -> 合法回節點，型別不符回 None。"""
    raw_ents = sp_val.get("entries", [])
    raw_inc = sp_val.get("include", [])
    raw_exc = sp_val.get("exclude", [])
    raw_pre = sp_val.get("presets", [])
    raw_comp = sp_val.get("compose", [])
    for seq in (raw_ents, raw_inc, raw_exc, raw_pre, raw_comp):
        if not isinstance(seq, Sequence) or isinstance(seq, (str, bytes)) or not all(type(x) is str for x in seq):
            return None
    try:
        ents = tuple(SemanticUri.parse(str(u)) for u in raw_ents)
    except ValueError:
        return None
    return CtbSpaceClosureNode(
        entries=ents,
        include=tuple(str(x) for x in raw_inc),
        exclude=tuple(str(x) for x in raw_exc),
        presets=tuple(str(x) for x in raw_pre),
        compose=tuple(str(x) for x in raw_comp),
    )


def _ctb_validate_owner_space_spec_entry(
    sp_name: str,
    sp_val: JsonValue,
    base_ptr: str,
    *,
    owner: str,
    forbid_readonly: bool,
    severity: ValidationSeverity,
    source_label: str,
    issues: list[ValidationIssue],
    authorized_schemes: frozenset[str] = frozenset(),
) -> bool:
    """輸入單一 space 鍵值、指標、擁有者與 forbid_readonly -> 驗 SpaceId 歸屬、entries 與含萬用字元之 include/exclude 內嵌 URI 邊界（無 I/O） -> 合法回 True，違規記診斷回 False。"""
    if not isinstance(sp_val, Mapping):
        return True
    try:
        sid = SpaceId.parse(sp_name) if "/" in sp_name else SpaceId(owner, sp_name)
    except ValueError as exc:
        issues.append(
            ValidationIssue(
                severity=severity,
                source_label=source_label,
                json_pointer=base_ptr,
                message=f"Invalid SpaceId '{sp_name}': {exc}",
            )
        )
        return False
    if sid.owner != owner:
        issues.append(
            ValidationIssue(
                severity=severity,
                source_label=source_label,
                json_pointer=base_ptr,
                message=f"Space '{sp_name}' owner '{sid.owner}' does not match '{owner}'.",
            )
        )
        return False
    clean_sp = sid.name
    if forbid_readonly and clean_sp == "readonly":
        issues.append(
            ValidationIssue(
                severity=severity,
                source_label=source_label,
                json_pointer=base_ptr,
                message="Project override cannot define or modify donor 'readonly' protection space.",
            )
        )
        return False
    is_ro = clean_sp == "readonly"
    raw_ents = sp_val.get("entries")
    if isinstance(raw_ents, Sequence) and not isinstance(raw_ents, (str, bytes)):
        for idx_e, ent_item in enumerate(raw_ents):
            if type(ent_item) is str:
                try:
                    parsed_u = SemanticUri.parse(ent_item)
                except ValueError as exc:
                    u_err: Optional[str] = f"Invalid SemanticUri {ent_item!r}: {exc}"
                else:
                    u_err = ctb_check_space_uri_boundary(
                        parsed_u,
                        owner,
                        is_readonly_space=is_ro,
                        authorized_schemes=authorized_schemes if is_ro else frozenset(),
                    )
                if u_err is not None:
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(ctb_join_pointer(base_ptr, "entries"), str(idx_e)),
                            message=u_err,
                        )
                    )
                    return False
    for rule_field in ("include", "exclude"):
        raw_rules = sp_val.get(rule_field)
        if isinstance(raw_rules, Sequence) and not isinstance(raw_rules, (str, bytes)):
            for idx_r, r_item in enumerate(raw_rules):
                if type(r_item) is str and "://" in r_item:
                    try:
                        emb_u = ctb_extract_embedded_space_rule_uri(r_item)
                    except ValueError as exc:
                        r_err: Optional[str] = f"Invalid embedded URI in rule {r_item!r}: {exc}"
                    else:
                        r_err = (
                            ctb_check_space_uri_boundary(
                                emb_u,
                                owner,
                                is_readonly_space=is_ro,
                                authorized_schemes=authorized_schemes if is_ro else frozenset(),
                            )
                            if emb_u is not None
                            else None
                        )
                    if r_err is not None:
                        issues.append(
                            ValidationIssue(
                                severity=severity,
                                source_label=source_label,
                                json_pointer=ctb_join_pointer(ctb_join_pointer(base_ptr, rule_field), str(idx_r)),
                                message=r_err,
                            )
                        )
                        return False
    return True


def _ctb_filter_owner_spaces_point(
    out_points: MutableJsonObject,
    *,
    owner: str,
    severity: ValidationSeverity,
    source_label: str,
    issues: list[ValidationIssue],
    strict: bool,
    authorized_schemes: frozenset[str] = frozenset(),
    initial_closure_source: Optional[Mapping[str, JsonValue]] = None,
) -> None:
    """入out_points與owner->校驗spaces條目與readonly閉包並依strict過濾->回None"""
    spaces_raw = out_points.get("spaces")
    if not isinstance(spaces_raw, Mapping):
        return
    kept_sp: dict[str, JsonValue] = {}
    closure_nodes: dict[str, CtbSpaceClosureNode] = {}
    if isinstance(initial_closure_source, Mapping):
        for ex_k, ex_v in initial_closure_source.items():
            if type(ex_k) is str and isinstance(ex_v, Mapping):
                ex_node = _ctb_build_closure_node_from_raw(ex_v)
                if ex_node is not None:
                    closure_nodes[ex_k.split("/", 1)[-1] if "/" in ex_k else ex_k] = ex_node
    ro_key: Optional[str] = None
    dropped_sp = False
    for sp_k, sp_v in spaces_raw.items():
        if type(sp_k) is not str:
            continue
        if _ctb_validate_owner_space_spec_entry(
            sp_k,
            sp_v,
            ctb_join_pointer("/spaces", sp_k),
            owner=owner,
            forbid_readonly=False,
            severity=severity,
            source_label=source_label,
            issues=issues,
            authorized_schemes=authorized_schemes,
        ):
            kept_sp[sp_k] = sp_v
            if isinstance(sp_v, Mapping):
                c_node = _ctb_build_closure_node_from_raw(sp_v)
                short_k = sp_k.split("/", 1)[-1] if "/" in sp_k else sp_k
                if c_node is not None:
                    closure_nodes[short_k] = c_node
                if short_k == "readonly":
                    ro_key = sp_k
        else:
            dropped_sp = True
    if ro_key is not None:
        ro_err = ctb_audit_readonly_closure_nodes(
            owner,
            closure_nodes,
            authorized_schemes=authorized_schemes,
        )
        if ro_err is not None:
            issues.append(
                ValidationIssue(
                    severity=severity,
                    source_label=source_label,
                    json_pointer=ctb_join_pointer("/spaces", ro_key),
                    message=ro_err,
                )
            )
            kept_sp.pop(ro_key, None)
            dropped_sp = True
    if dropped_sp:
        if strict:
            out_points.pop("spaces", None)
        elif kept_sp:
            out_points["spaces"] = kept_sp
        else:
            out_points.pop("spaces", None)


def _ctb_validate_core_builtin_extras(
    *,
    yscb_root: HostPath,
    target_module: ModuleId,
    donor_module: Optional[ModuleId],
    source_label: str,
    sanitized_points: Mapping[str, JsonValue],
    strict: bool,
    issues: list[ValidationIssue],
    existing_merged: Optional[Mapping[str, JsonValue]] = None,
    donor_bucket_overrides: Optional[Mapping[str, Mapping[str, MutableJsonObject]]] = None,
    is_project_override: bool = False,
    donor_root_override: Optional[HostPath] = None,
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
) -> tuple[Mapping[str, JsonValue], Mapping[str, Mapping[str, MutableJsonObject]]]:
    """輸入目標與 donor、初驗擴充點與桶覆寫及根路徑 -> 對 core 校驗 uri_schemes、讀檔驗 locales 及攔截越權 spaces -> 回傳過濾後雙映射並記診斷。"""
    clean_bucket_ov: dict[str, dict[str, MutableJsonObject]] = (
        {pt: {dk: dict(dv) for dk, dv in dm.items()} for pt, dm in donor_bucket_overrides.items()}
        if donor_bucket_overrides
        else {}
    )
    if target_module != _CORE_TARGET_ID or (not sanitized_points and not clean_bucket_ov):
        return (sanitized_points, clean_bucket_ov)

    severity = ValidationSeverity.ERROR if strict else ValidationSeverity.WARNING
    out_points: dict[str, JsonValue] = dict(sanitized_points)

    raw_schemes = out_points.get("uri_schemes")
    if isinstance(raw_schemes, Mapping):
        filtered_schemes: dict[str, JsonValue] = {}
        changed_schemes = False
        is_noncore_scheme_donor = is_project_override or (donor_module is not None and donor_module != _CORE_TARGET_ID)
        eff_scheme_owner = (
            "project"
            if is_project_override
            else (donor_module.value if donor_module is not None else "core")
        )
        for scheme_key, spec_val in raw_schemes.items():
            if isinstance(spec_val, Mapping):
                sc_ptr = ctb_join_pointer("/uri_schemes", scheme_key)
                if is_noncore_scheme_donor and scheme_key in CTB_RESERVED_BUILTIN_URI_SCHEMES:
                    changed_schemes = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=sc_ptr,
                            message=f"URI scheme '{scheme_key}' is reserved by core and cannot be defined or overridden.",
                        )
                    )
                    continue
                tok_val = spec_val.get("token")
                if tok_val is not None and tok_val != scheme_key:
                    changed_schemes = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(sc_ptr, "token"),
                            message=f"URI scheme token {tok_val!r} must match outer mapping key {scheme_key!r}.",
                        )
                    )
                    continue
                t_u = spec_val.get("target_uri")
                c_b = spec_val.get("config_binding")
                p_m = spec_val.get("provider_module")
                ex_schemes_map = existing_merged.get("uri_schemes") if isinstance(existing_merged, Mapping) else None
                has_existing_scheme = (
                    is_project_override
                    and isinstance(ex_schemes_map, Mapping)
                    and scheme_key in ex_schemes_map
                )
                if ((t_u is None and c_b is None) and not has_existing_scheme) or (t_u is not None and c_b is not None):
                    changed_schemes = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=sc_ptr,
                            message=f"URI scheme '{scheme_key}' must specify exactly one of 'target_uri' or 'config_binding'.",
                        )
                    )
                    continue
                if t_u is not None:
                    if type(t_u) is not str or not t_u.strip():
                        tu_err_msg: Optional[str] = f"URI scheme '{scheme_key}' target_uri must be a non-empty string."
                    else:
                        try:
                            parsed_tu = SemanticUri.parse(t_u.strip())
                        except ValueError as exc:
                            tu_err_msg = f"Invalid target_uri {t_u!r} for URI scheme '{scheme_key}': {exc}"
                        else:
                            tu_err_msg = ctb_check_contributed_target_uri(parsed_tu, eff_scheme_owner)
                    if tu_err_msg is not None:
                        changed_schemes = True
                        issues.append(
                            ValidationIssue(
                                severity=severity,
                                source_label=source_label,
                                json_pointer=ctb_join_pointer(sc_ptr, "target_uri"),
                                message=tu_err_msg,
                            )
                        )
                        continue
                if donor_module is not None and donor_module != _CORE_TARGET_ID:
                    if p_m is not None and p_m != donor_module.value:
                        changed_schemes = True
                        issues.append(
                            ValidationIssue(
                                severity=severity,
                                source_label=source_label,
                                json_pointer=ctb_join_pointer(sc_ptr, "provider_module"),
                                message=f"Module '{donor_module}' cannot set foreign provider_module {p_m!r}.",
                            )
                        )
                        continue
                    if type(c_b) is str and (not c_b.startswith(f"{donor_module.value}.")):
                        changed_schemes = True
                        issues.append(
                            ValidationIssue(
                                severity=severity,
                                source_label=source_label,
                                json_pointer=ctb_join_pointer(sc_ptr, "config_binding"),
                                message=f"Module '{donor_module}' config_binding {c_b!r} must start with '{donor_module.value}.'.",
                            )
                        )
                        continue
                elif is_project_override:
                    if c_b is not None or p_m is not None:
                        changed_schemes = True
                        issues.append(
                            ValidationIssue(
                                severity=severity,
                                source_label=source_label,
                                json_pointer=sc_ptr,
                                message=f"Project-level URI scheme '{scheme_key}' cannot declare config_binding or provider_module.",
                            )
                        )
                        continue
            filtered_schemes[scheme_key] = spec_val
        if changed_schemes:
            out_points["uri_schemes"] = filtered_schemes

    raw_gated_rules = out_points.get("gated_allow_rules")
    if isinstance(raw_gated_rules, Mapping):
        filtered_gated_rules: dict[str, JsonValue] = {}
        changed_gated_rules = False
        ex_gated_map = existing_merged.get("gated_allow_rules") if isinstance(existing_merged, Mapping) else None
        for rule_key, rule_val in raw_gated_rules.items():
            if isinstance(rule_val, Mapping):
                rule_ptr = ctb_join_pointer("/gated_allow_rules", rule_key)
                has_existing_rule = (
                    is_project_override
                    and isinstance(ex_gated_map, Mapping)
                    and rule_key in ex_gated_map
                )
                pat_val = rule_val.get("pattern")
                if pat_val is None:
                    if not has_existing_rule:
                        changed_gated_rules = True
                        issues.append(
                            ValidationIssue(
                                severity=severity,
                                source_label=source_label,
                                json_pointer=rule_ptr,
                                message=f"gated_allow_rules entry '{rule_key}' must specify a non-empty 'pattern' regex.",
                            )
                        )
                        continue
                else:
                    if type(pat_val) is not str or not pat_val.strip():
                        changed_gated_rules = True
                        issues.append(
                            ValidationIssue(
                                severity=severity,
                                source_label=source_label,
                                json_pointer=ctb_join_pointer(rule_ptr, "pattern"),
                                message=f"gated_allow_rules entry '{rule_key}' pattern must be a non-empty string.",
                            )
                        )
                        continue
                    try:
                        _ = re.compile(pat_val)
                    except re.error as exc:
                        changed_gated_rules = True
                        issues.append(
                            ValidationIssue(
                                severity=severity,
                                source_label=source_label,
                                json_pointer=ctb_join_pointer(rule_ptr, "pattern"),
                                message=f"Invalid regex pattern in gated_allow_rules '{rule_key}': {exc}",
                            )
                        )
                        continue
                en_val = rule_val.get("enabled")
                if en_val is not None and type(en_val) is not bool:
                    changed_gated_rules = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(rule_ptr, "enabled"),
                            message=f"gated_allow_rules entry '{rule_key}' enabled must be a boolean.",
                        )
                    )
                    continue
            filtered_gated_rules[rule_key] = rule_val
        if changed_gated_rules:
            out_points["gated_allow_rules"] = filtered_gated_rules

    raw_health_checks = out_points.get("health_checks")
    if isinstance(raw_health_checks, Mapping):
        filtered_hc: dict[str, JsonValue] = {}
        changed_hc = False
        for hc_key, hc_val in raw_health_checks.items():
            if isinstance(hc_val, Mapping):
                hc_ptr = ctb_join_pointer("/health_checks", hc_key)
                tid_val = hc_val.get("task_id")
                if type(tid_val) is not str or not tid_val.strip():
                    changed_hc = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(hc_ptr, "task_id"),
                            message=f"health_checks entry '{hc_key}' must specify a non-empty 'task_id'.",
                        )
                    )
                    continue
                try:
                    parsed_tid = TaskId(tid_val.strip())
                except ValueError as exc:
                    changed_hc = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(hc_ptr, "task_id"),
                            message=f"Invalid task_id in health_checks '{hc_key}': {exc}",
                        )
                    )
                    continue
                if donor_module is not None and parsed_tid.module_id != donor_module:
                    changed_hc = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(hc_ptr, "task_id"),
                            message=(
                                f"health_checks entry '{hc_key}' task_id '{parsed_tid.value}' "
                                f"must belong to donor module '{donor_module.value}'."
                            ),
                        )
                    )
                    continue
                sr_val = hc_val.get("supports_remote")
                if sr_val is not None and type(sr_val) is not bool:
                    changed_hc = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(hc_ptr, "supports_remote"),
                            message=f"health_checks entry '{hc_key}' supports_remote must be a boolean.",
                        )
                    )
                    continue
                en_hc = hc_val.get("enabled")
                if en_hc is not None and type(en_hc) is not bool:
                    changed_hc = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(hc_ptr, "enabled"),
                            message=f"health_checks entry '{hc_key}' enabled must be a boolean.",
                        )
                    )
                    continue
                to_val = hc_val.get("timeout_sec")
                if to_val is not None and (
                    isinstance(to_val, bool)
                    or not isinstance(to_val, (int, float))
                    or not (0.1 <= float(to_val) <= 60.0)
                ):
                    changed_hc = True
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(hc_ptr, "timeout_sec"),
                            message=f"health_checks entry '{hc_key}' timeout_sec must be between 0.1 and 60.0.",
                        )
                    )
                    continue
            filtered_hc[hc_key] = hc_val
        if changed_hc:
            out_points["health_checks"] = filtered_hc

    if donor_module is not None and "locales" in out_points:
        raw_loc_ptrs = out_points["locales"]
        if isinstance(raw_loc_ptrs, Mapping):
            str_ptrs = {k: v for k, v in raw_loc_ptrs.items() if type(k) is str and type(v) is str}
            donor_root = (
                donor_root_override
                if donor_root_override is not None
                else try_resolve_contained_subpath(yscb_root, ".modules", donor_module.value)
            )
            if donor_root is None:
                issues.append(
                    ValidationIssue(
                        severity=severity,
                        source_label=source_label,
                        json_pointer="/locales",
                        message=f"Donor module directory missing or unsafe for '{donor_module.value}'.",
                    )
                )
                if strict:
                    out_points.pop("locales", None)
            else:
                loc_issues = validate_locale_bundle(donor_module, donor_root, str_ptrs)
                if strict:
                    issues.extend(loc_issues)
                    if any(li.severity == ValidationSeverity.ERROR for li in loc_issues):
                        out_points.pop("locales", None)
                else:
                    for li in loc_issues:
                        issues.append(
                            ValidationIssue(
                                severity=ValidationSeverity.WARNING,
                                source_label=li.source_label,
                                json_pointer=li.json_pointer,
                                message=li.message,
                                suggestion=li.suggestion,
                            )
                        )
    if donor_module is not None and donor_module != _CORE_TARGET_ID and "spaces" in out_points:
        donor_auth_schemes = (
            authorized_readonly_schemes.get(donor_module.value, frozenset())
            if authorized_readonly_schemes is not None
            else frozenset()
        )
        _ctb_filter_owner_spaces_point(
            out_points,
            owner=donor_module.value,
            severity=severity,
            source_label=source_label,
            issues=issues,
            strict=strict,
            authorized_schemes=donor_auth_schemes,
        )
    elif is_project_override:
        if "locales" in out_points:
            issues.append(
                ValidationIssue(
                    severity=severity,
                    source_label=source_label,
                    json_pointer="/locales",
                    message="Project-level 'locales' override must target an installed donor module ID.",
                )
            )
            if strict:
                out_points.pop("locales", None)
        loc_bucket_ov = clean_bucket_ov.get("locales")
        if loc_bucket_ov:
            ex_locs_raw = existing_merged.get("locales") if isinstance(existing_merged, Mapping) else None
            ex_locs_map: Mapping[str, JsonValue] = ex_locs_raw if isinstance(ex_locs_raw, Mapping) else {}
            valid_loc_ov: dict[str, MutableJsonObject] = {}
            for tgt_d_str, ov_map in loc_bucket_ov.items():
                tgt_ptr_base = ctb_join_pointer("/locales", tgt_d_str)
                try:
                    tgt_mid = ModuleId(tgt_d_str)
                except ValueError:
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=tgt_ptr_base,
                            message=f"Invalid donor module ID '{tgt_d_str}' in project 'locales' override.",
                        )
                    )
                    if not strict:
                        valid_loc_ov[tgt_d_str] = ov_map
                    continue
                donor_root = try_resolve_contained_subpath(yscb_root, ".modules", tgt_mid.value)
                if donor_root is None or not os.path.isdir(str(donor_root)) or is_symlink_or_reparse(str(donor_root)):
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=tgt_ptr_base,
                            message=f"Donor module directory missing or unsafe for '{tgt_mid.value}'.",
                        )
                    )
                    if not strict:
                        valid_loc_ov[tgt_d_str] = ov_map
                    continue
                base_entry = ex_locs_map.get(tgt_d_str)
                merged_loc_ptrs: dict[str, str] = {}
                if isinstance(base_entry, Mapping):
                    for bk, bv in base_entry.items():
                        if type(bk) is str and type(bv) is str:
                            merged_loc_ptrs[bk] = bv
                for ok, ov in ov_map.items():
                    if type(ok) is str and type(ov) is str:
                        merged_loc_ptrs[ok] = ov
                loc_issues = validate_locale_bundle(tgt_mid, donor_root, merged_loc_ptrs)
                has_err = False
                for li in loc_issues:
                    sub_tail = li.json_pointer[len("/locales") :] if li.json_pointer.startswith("/locales") else ""
                    mapped_ptr = f"{tgt_ptr_base}{sub_tail}"
                    eff_sev = li.severity if strict else ValidationSeverity.WARNING
                    if eff_sev == ValidationSeverity.ERROR:
                        has_err = True
                    issues.append(
                        ValidationIssue(
                            severity=eff_sev,
                            source_label=source_label,
                            json_pointer=mapped_ptr,
                            message=li.message,
                            suggestion=li.suggestion,
                        )
                    )
                if not (strict and has_err):
                    valid_loc_ov[tgt_d_str] = ov_map
            if valid_loc_ov:
                clean_bucket_ov["locales"] = valid_loc_ov
            else:
                clean_bucket_ov.pop("locales", None)

        ex_sp_bucket = existing_merged.get("spaces") if isinstance(existing_merged, Mapping) else None
        ex_proj_map = ex_sp_bucket.get("project") if isinstance(ex_sp_bucket, Mapping) else None
        _ctb_filter_owner_spaces_point(
            out_points,
            owner="project",
            severity=severity,
            source_label=source_label,
            issues=issues,
            strict=strict,
            initial_closure_source=ex_proj_map if isinstance(ex_proj_map, Mapping) else None,
        )

        sp_bucket_ov = clean_bucket_ov.get("spaces")
        if sp_bucket_ov:
            valid_sp_ov: dict[str, MutableJsonObject] = {}
            dropped_any_sp_ov = False
            for tgt_d_sp, sp_map in sp_bucket_ov.items():
                if tgt_d_sp == "core":
                    issues.append(
                        ValidationIssue(
                            severity=severity,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer("/spaces", tgt_d_sp),
                            message="Project override cannot define or modify 'core/*' spaces.",
                        )
                    )
                    dropped_any_sp_ov = True
                    continue
                kept_d_sp: MutableJsonObject = {}
                for sp_k, sp_v in sp_map.items():
                    sp_ptr = ctb_join_pointer(ctb_join_pointer("/spaces", tgt_d_sp), sp_k)
                    sp_sub_name = sp_k.split("/", 1)[-1] if "/" in sp_k else sp_k
                    if "/" in sp_k and sp_k.split("/", 1)[0] not in (tgt_d_sp, ""):
                        issues.append(
                            ValidationIssue(
                                severity=severity,
                                source_label=source_label,
                                json_pointer=sp_ptr,
                                message=f"Space key '{sp_k}' does not match bucket owner '{tgt_d_sp}'.",
                            )
                        )
                        dropped_any_sp_ov = True
                        continue
                    if _ctb_validate_owner_space_spec_entry(
                        sp_sub_name,
                        sp_v,
                        sp_ptr,
                        owner="project",
                        forbid_readonly=True,
                        severity=severity,
                        source_label=source_label,
                        issues=issues,
                    ):
                        kept_d_sp[sp_k] = sp_v
                    else:
                        dropped_any_sp_ov = True
                if kept_d_sp:
                    valid_sp_ov[tgt_d_sp] = kept_d_sp
            if strict and dropped_any_sp_ov:
                clean_bucket_ov.pop("spaces", None)
            elif valid_sp_ov:
                clean_bucket_ov["spaces"] = valid_sp_ov
            else:
                clean_bucket_ov.pop("spaces", None)

    return (out_points, clean_bucket_ov)


def _ctb_apply_validated_donor_points(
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
                        existing_bucket[tgt_d],
                        bk_val,
                        tgt_ptr,
                        pt_schema_ov,
                        defs_map,
                        MergeStrategy.MERGE,
                        donor,
                        prov,
                        merge_ctx,
                    )
                    if prov.has_donor(tgt_ptr, donor):
                        bucket_touched = True
                else:
                    bucket_touched = True
                    cloned_t = _ctb_clone_json_value(bk_val)
                    existing_bucket[tgt_d] = cloned_t
                    _ctb_seed_unique_owners_recursive(
                        tgt_ptr,
                        cloned_t,
                        pt_schema_ov,
                        defs_map,
                        donor,
                        merge_ctx,
                    )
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
                    existing_bucket[donor],
                    point_val,
                    donor_ptr,
                    pt_schema,
                    defs_map,
                    MergeStrategy.MERGE,
                    donor,
                    prov,
                    merge_ctx,
                )
                if prov.has_donor(donor_ptr, donor):
                    prov.touch("", donor)
                    prov.touch(point_ptr, donor)
            else:
                cloned_bucket_val = _ctb_clone_json_value(point_val)
                existing_bucket[donor] = cloned_bucket_val
                _ctb_seed_unique_owners_recursive(
                    donor_ptr,
                    cloned_bucket_val,
                    pt_schema,
                    defs_map,
                    donor,
                    merge_ctx,
                )
                prov.touch("", donor)
                prov.touch(point_ptr, donor)
                prov.record_subtree(donor_ptr, cloned_bucket_val, donor)
            continue

        pt_strategy = _ctb_parse_strategy_tag(
            pt_schema.get("x-yscb-merge"),
            default=MergeStrategy.MERGE,
        )
        if point_name in raw_merged:
            raw_merged[point_name] = _ctb_merge_node(
                raw_merged[point_name],
                point_val,
                point_ptr,
                pt_schema,
                defs_map,
                pt_strategy,
                donor,
                prov,
                merge_ctx,
            )
            if prov.has_donor(point_ptr, donor):
                prov.touch("", donor)
        else:
            cloned_pt = _ctb_clone_json_value(point_val)
            raw_merged[point_name] = cloned_pt
            _ctb_seed_unique_owners_recursive(point_ptr, cloned_pt, pt_schema, defs_map, donor, merge_ctx)
            prov.touch("", donor)
            prov.record_subtree(point_ptr, cloned_pt, donor)


def _ctb_read_optional_contained_json(root: HostPath, *subparts: str) -> _CtbLoadedJsonResult:
    """輸入 HostPath 根與子路徑 -> 逐層防連結與包含檢查後以 nofollow 讀一般檔並解析嚴格 UTF-8 JSON（無鎖） -> 回傳 _CtbLoadedJsonResult 不外拋。"""
    cur_raw = str(root)
    if is_symlink_or_reparse(cur_raw):
        return _CtbLoadedJsonResult(
            present=True,
            payload=None,
            error_message=f"Refusing symlinked workspace root: '{root}'.",
        )
    for seg in subparts[:-1]:
        cur_raw = os.path.join(cur_raw, seg)
        if is_symlink_or_reparse(cur_raw):
            return _CtbLoadedJsonResult(
                present=True,
                payload=None,
                error_message=f"Refusing symlinked intermediate directory along '{'/'.join(subparts)}'.",
            )
        if not os.path.lexists(cur_raw):
            return _CtbLoadedJsonResult(present=False, payload=None, error_message=None)

    leaf_raw = os.path.join(cur_raw, subparts[-1])
    if is_symlink_or_reparse(leaf_raw):
        return _CtbLoadedJsonResult(
            present=True,
            payload=None,
            error_message=f"Refusing symlinked JSON file '{'/'.join(subparts)}'.",
        )
    if not os.path.lexists(leaf_raw):
        return _CtbLoadedJsonResult(present=False, payload=None, error_message=None)

    resolved = try_resolve_contained_subpath(root, *subparts)
    if resolved is None:
        return _CtbLoadedJsonResult(
            present=True,
            payload=None,
            error_message=f"Path containment check failed for '{'/'.join(subparts)}'.",
        )
    try:
        raw_bytes = read_nofollow_regular_bytes(str(resolved), max_bytes=MAX_JSON_FILE_BYTES)
    except OSError as exc:
        return _CtbLoadedJsonResult(
            present=True,
            payload=None,
            error_message=f"Failed reading JSON file '{'/'.join(subparts)}': {exc}",
        )
    if raw_bytes is None:
        return _CtbLoadedJsonResult(
            present=True,
            payload=None,
            error_message=f"Refusing non-regular, symlinked, or oversized JSON file '{'/'.join(subparts)}'.",
        )
    try:
        parsed = strict_parse_json_object(raw_bytes.decode("utf-8"))
        return _CtbLoadedJsonResult(present=True, payload=parsed, error_message=None)
    except (UnicodeDecodeError, ValueError) as exc:
        return _CtbLoadedJsonResult(
            present=True,
            payload=None,
            error_message=f"Malformed JSON object in '{'/'.join(subparts)}': {safe_exception_summary(exc)}",
        )


def _ctb_load_disk_schema_bundle(yscb_root: HostPath, target_module: ModuleId) -> Optional[ContributesSchemaBundle]:
    """輸入 yscb_root 與 target_module -> 安全讀取 _schema.json 反序列化並核對模組 ID（無鎖） -> 缺席回 None，成功回 Bundle，損毀拋 YscbError。"""
    loaded = _ctb_read_optional_contained_json(
        yscb_root, ".modules", target_module.value, "contributes", "_schema.json"
    )
    if not loaded.present:
        return None
    if loaded.error_message is not None or loaded.payload is None:
        raise YscbError(
            ErrorCode.CONTRIBUTES_INVALID,
            f"Corrupt schema bundle for '{target_module.value}': {loaded.error_message}",
        )
    bundle = ContributesSchemaBundle.from_json(loaded.payload)
    if bundle.target_module != target_module:
        raise YscbError(
            ErrorCode.CONTRIBUTES_INVALID,
            f"Schema bundle target_module '{bundle.target_module.value}' mismatches directory '{target_module.value}'.",
        )
    return bundle


def _ctb_collect_forbidden_local_override_issues(
    yscb_root: HostPath,
    target_module: ModuleId,
    *,
    strict: bool,
    issues: list[ValidationIssue],
) -> None:
    """輸入 yscb_root、target_module、strict 與 issues -> 防連結探測並攔截忽略禁用之 contribute.local.json（無鎖不讀內容） -> 記診斷不拋錯。"""
    if has_symlink_raw_path(str(yscb_root)) or is_symlink_or_reparse(str(yscb_root)):
        return
    for local_dir in ("config", "config.local"):
        dir_l1 = os.path.join(str(yscb_root), local_dir)
        if is_symlink_or_reparse(dir_l1):
            if local_dir == "config.local":
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR if strict else ValidationSeverity.WARNING,
                        source_label=f"project:{local_dir}",
                        json_pointer="",
                        message=f"Refusing symlink directory '{local_dir}' during contributes aggregation.",
                    )
                )
            continue
        dir_l2 = os.path.join(dir_l1, target_module.value)
        if os.path.lexists(dir_l1) and is_symlink_or_reparse(dir_l2):
            if local_dir == "config.local":
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR if strict else ValidationSeverity.WARNING,
                        source_label=f"project:{local_dir}/{target_module.value}",
                        json_pointer="",
                        message=(
                            f"Refusing symlink directory '{local_dir}/{target_module.value}' "
                            "during contributes aggregation."
                        ),
                    )
                )
            continue
        mod_cfg_dir = try_resolve_contained_subpath(yscb_root, local_dir, target_module.value)
        if mod_cfg_dir is not None and os.path.lexists(os.path.join(str(mod_cfg_dir), "contribute.local.json")):
            issues.append(
                ValidationIssue(
                    severity=ValidationSeverity.WARNING,
                    source_label=f"project:{local_dir}/{target_module.value}/contribute.local.json",
                    json_pointer="",
                    message=(
                        f"Local contributes override '{local_dir}/{target_module.value}/contribute.local.json' "
                        "is forbidden and has been ignored."
                    ),
                    suggestion=f"Move team-shared overrides into 'config/{target_module.value}/contribute.json'.",
                )
            )


class ContributesAggregator:
    """常駐或單次運行之純記憶體兩階拓撲擴充點聚合與驗證協調器，支援 reload 世代切換與基於 stat 簽章之無寫盤快取。Post-init Invariants：self._lock（RLock）獨占保護 _reload_gen、拓撲清單與雙快取映射；所有磁碟探測與讀取皆於鎖外執行且零磁碟寫入。"""

    def __init__(
        self,
        *,
        yscb_root: HostPath,
        manifests: Sequence[ModuleManifest],
        live_specs: Mapping[ModuleId, Sequence[ExtensionPointSpec[object]]] = _EMPTY_LIVE_SPECS,
        authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
    ) -> None:
        """輸入 yscb_root、manifests 與可選 live_specs -> 驗根路徑、建 RLock、拓撲排序並預編譯契約（零 I/O） -> 無回傳；型別錯、ID 重複或規格非法拋錯。"""
        if not isinstance(yscb_root, HostPath):
            raise ValueError(f"ContributesAggregator.yscb_root must be HostPath, got {yscb_root!r}")
        self._lock = threading.RLock()
        self._yscb_root: HostPath = yscb_root
        self._topo_manifests: tuple[ModuleManifest, ...] = _ctb_sort_manifests_topologically(manifests)
        self._live_bundles: dict[ModuleId, ContributesSchemaBundle] = _ctb_compile_live_specs_map(live_specs)
        self._authorized_readonly_schemes: dict[str, frozenset[str]] = (
            {str(k): frozenset(v) for k, v in authorized_readonly_schemes.items()}
            if authorized_readonly_schemes is not None
            else {}
        )
        self._disk_bundles: dict[ModuleId, tuple[Optional[tuple[int, int, int]], Optional[ContributesSchemaBundle]]] = {}
        self._pipeline_cache: dict[
            tuple[ModuleId, bool],
            tuple[tuple[tuple[str, int, int], ...], AggregatedContributes, tuple[ValidationIssue, ...]],
        ] = {}
        self._reload_gen: int = 0

    @property
    def revision(self) -> int:
        """輸入已初始化聚合器實例 -> 短暫持 self._lock 讀取單調遞增之重載世代計數器 _reload_gen（零磁碟 I/O） -> 回傳非負純 int 供對齊快取，不拋錯。"""
        with self._lock:
            return self._reload_gen

    def reload(
        self,
        manifests: Optional[Sequence[ModuleManifest]] = None,
        live_specs: Optional[Mapping[ModuleId, Sequence[ExtensionPointSpec[object]]]] = None,
        *,
        authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
    ) -> None:
        """輸入可選新 manifests 與 live_specs -> 鎖外完成排序與編譯後，持 self._lock 遞增世代、換設定並清快取（零 I/O） -> 無回傳；驗證失敗於改狀態前拋錯。"""
        new_topo = _ctb_sort_manifests_topologically(manifests) if manifests is not None else None
        new_live = _ctb_compile_live_specs_map(live_specs) if live_specs is not None else None
        new_auth = (
            {str(k): frozenset(v) for k, v in authorized_readonly_schemes.items()}
            if authorized_readonly_schemes is not None
            else None
        )
        with self._lock:
            self._reload_gen += 1
            if new_topo is not None:
                self._topo_manifests = new_topo
            if new_live is not None:
                self._live_bundles = new_live
            if new_auth is not None:
                self._authorized_readonly_schemes = new_auth
            self._disk_bundles.clear()
            self._pipeline_cache.clear()

    @staticmethod
    def _stat_disk_schema_sig(yscb_root: HostPath, target_module: ModuleId) -> Optional[tuple[int, int, int]]:
        """輸入 yscb_root 與 target_module -> 鎖外逐段核對非連結目錄與一般檔，區分乾淨缺檔 (-1,-1,-1) 與不可信路徑 None -> 回傳三元組簽章或 None。"""
        cur_raw = str(yscb_root)
        if has_symlink_raw_path(cur_raw) or is_symlink_or_reparse(cur_raw):
            return None
        subparts = (".modules", target_module.value, "contributes", "_schema.json")
        for seg in subparts[:-1]:
            cur_raw = os.path.join(cur_raw, seg)
            if is_symlink_or_reparse(cur_raw):
                return None
            try:
                st_dir = os.lstat(cur_raw)
            except FileNotFoundError:
                return (-1, -1, -1)
            except OSError:
                return None
            if stat.S_ISLNK(st_dir.st_mode) or not stat.S_ISDIR(st_dir.st_mode):
                return None
        leaf_raw = os.path.join(cur_raw, subparts[-1])
        if is_symlink_or_reparse(leaf_raw):
            return None
        try:
            st = os.lstat(leaf_raw)
        except FileNotFoundError:
            return (-1, -1, -1)
        except OSError:
            return None
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return None
        if try_resolve_contained_subpath(yscb_root, *subparts) is None:
            return None
        return (int(st.st_mtime_ns), int(st.st_size), int(st.st_ino))

    def _resolve_bundle_for_gen(
        self,
        target_module: ModuleId,
        observed_gen: int,
        yscb_root: HostPath,
    ) -> Optional[ContributesSchemaBundle]:
        """輸入目標模組、觀測世代與根路徑 -> 鎖外讀 _schema.json 並僅於簽章可信且世代未變時寫入快取 -> 回傳 Bundle 或 None；損毀拋 YscbError。"""
        stat_sig = self._stat_disk_schema_sig(yscb_root, target_module)
        bundle = _ctb_load_disk_schema_bundle(yscb_root, target_module)
        if stat_sig is not None:
            with self._lock:
                if self._reload_gen == observed_gen:
                    self._disk_bundles[target_module] = (stat_sig, bundle)
        return bundle

    def get_schema_bundle(self, target_module: ModuleId) -> Optional[ContributesSchemaBundle]:
        """輸入 target_module -> 持鎖先查 _live_bundles，否則鎖外核對可信 _schema.json 簽章按需重載 -> 回傳 Bundle 或 None；型別錯或損毀拋錯。"""
        if not isinstance(target_module, ModuleId):
            raise ValueError(f"get_schema_bundle target_module must be ModuleId, got {target_module!r}")
        with self._lock:
            if target_module in self._live_bundles:
                return self._live_bundles[target_module]
            yscb_root = self._yscb_root
            observed_gen = self._reload_gen
            cached_entry = self._disk_bundles.get(target_module)
        cur_sig = self._stat_disk_schema_sig(yscb_root, target_module)
        if cached_entry is not None and cur_sig is not None and cached_entry[0] == cur_sig:
            return cached_entry[1]
        return self._resolve_bundle_for_gen(target_module, observed_gen, yscb_root)

    def list_extension_points(
        self,
        target_module: Optional[ModuleId] = None,
    ) -> Mapping[ModuleId, ContributesSchemaBundle]:
        """輸入可選 target_module -> 單查或持鎖取拓撲清單後於鎖外逐一呼叫 get_schema_bundle 解析契約 -> 回傳唯讀映射；參數型別錯拋 ValueError，損毀拋 YscbError。"""
        if target_module is not None:
            if not isinstance(target_module, ModuleId):
                raise ValueError(
                    f"list_extension_points target_module must be ModuleId or None, got {target_module!r}"
                )
            single = self.get_schema_bundle(target_module)
            return MappingProxyType({target_module: single}) if single is not None else MappingProxyType({})

        with self._lock:
            candidates = self._ordered_target_ids_locked()
        result: dict[ModuleId, ContributesSchemaBundle] = {}
        for mod_id in candidates:
            bundle = self.get_schema_bundle(mod_id)
            if bundle is not None:
                result[mod_id] = bundle
        return MappingProxyType(result)

    def _ordered_target_ids_locked(self) -> tuple[ModuleId, ...]:
        """輸入前提為已持 self._lock -> 依 _topo_manifests 去重收集 ID 並按 _ctb_topo_rank_key 附加額外 _live_bundles 模組（零 I/O） -> 回傳決定性元組。"""
        seen: set[ModuleId] = set()
        ordered: list[ModuleId] = []
        for manifest in self._topo_manifests:
            if manifest.id not in seen:
                seen.add(manifest.id)
                ordered.append(manifest.id)
        extra_live = sorted(
            (mid for mid in self._live_bundles if mid not in seen),
            key=_ctb_topo_rank_key,
        )
        ordered.extend(extra_live)
        return tuple(ordered)

    @staticmethod
    def _merge_module_donors(
        *,
        yscb_root: HostPath,
        target_module: ModuleId,
        topo_donors: tuple[ModuleManifest, ...],
        bundle: Optional[ContributesSchemaBundle],
        strict: bool,
        record_read_issues: bool,
        raw_merged: MutableJsonObject,
        prov: CtbProvenanceTracker,
        unique_owners: dict[str, dict[str, str]],
        issues: list[ValidationIssue],
        authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
    ) -> None:
        """輸入根路徑、目標模組與拓撲清單 -> 鎖外依序讀取、驗證與合併第一階模組貢獻（含唯讀 I/O） -> 原地更新 raw_merged、prov 與 issues。"""
        for donor_manifest in topo_donors:
            donor_id = donor_manifest.id
            donor_label = f"module:{donor_id.value}/contributes/{target_module.value}.json"
            loaded = _ctb_read_optional_contained_json(
                yscb_root, ".modules", donor_id.value, "contributes", f"{target_module.value}.json"
            )
            if not loaded.present:
                continue
            if loaded.error_message is not None or loaded.payload is None:
                if record_read_issues:
                    issues.append(
                        ValidationIssue(
                            severity=ValidationSeverity.ERROR if strict else ValidationSeverity.WARNING,
                            source_label=donor_label,
                            json_pointer="",
                            message=loaded.error_message or f"Failed to read '{donor_label}'.",
                        )
                    )
                continue
            val_res = ctb_validate_donor_payload(
                source_label=donor_label,
                target_module=target_module,
                raw_payload=loaded.payload,
                bundle=bundle,
                strict=strict,
                is_project_override=False,
                existing_merged=raw_merged,
            )
            if record_read_issues:
                issues.extend(val_res.issues)
            eff_donor_points, _ = _ctb_validate_core_builtin_extras(
                yscb_root=yscb_root,
                target_module=target_module,
                donor_module=donor_id,
                source_label=donor_label,
                sanitized_points=val_res.sanitized_points,
                strict=strict,
                issues=issues,
                authorized_readonly_schemes=authorized_readonly_schemes,
            )
            _ctb_apply_validated_donor_points(
                raw_merged=raw_merged,
                sanitized_points=eff_donor_points,
                bundle=bundle,
                donor=donor_id.value,
                source_label=donor_label,
                strict=strict,
                is_project_override=False,
                prov=prov,
                unique_owners=unique_owners,
                issues=issues,
            )

    @staticmethod
    def _compute_target_stat_sig(
        yscb_root: HostPath,
        target_module: ModuleId,
        topo_donors: tuple[ModuleManifest, ...],
    ) -> Optional[tuple[tuple[str, int, int], ...]]:
        """輸入根路徑、目標模組與拓撲清單 -> 鎖外防連結掃描契約、覆寫、貢獻檔及 core 語系 JSON 並取 lstat 簽章 -> 安全回傳元組否則 None。"""
        root_raw = str(yscb_root)
        if is_symlink_or_reparse(root_raw):
            return None
        probes: list[tuple[str, str]] = [
            ("schema", os.path.join(root_raw, ".modules", target_module.value, "contributes", "_schema.json")),
            ("proj", os.path.join(root_raw, "config", target_module.value, "contribute.json")),
            ("forbid_cfg", os.path.join(root_raw, "config", target_module.value, "contribute.local.json")),
            ("forbid_loc", os.path.join(root_raw, "config.local", target_module.value, "contribute.local.json")),
        ]
        pre_stat_items: list[tuple[str, int, int]] = []
        mods_dir_checked = False
        for dm in topo_donors:
            probes.append(
                (
                    f"d:{dm.id.value}",
                    os.path.join(root_raw, ".modules", dm.id.value, "contributes", f"{target_module.value}.json"),
                )
            )
            if target_module.value == "core":
                if not mods_dir_checked:
                    if has_symlink_raw_path(os.path.join(root_raw, ".modules")):
                        return None
                    mods_dir_checked = True
                mod_base = os.path.join(root_raw, ".modules", dm.id.value)
                if os.path.lexists(mod_base):
                    if is_symlink_or_reparse(mod_base) or not os.path.isdir(mod_base):
                        return None
                    mod_base_prefix_len = len(mod_base) + 1
                    dm_id_str = dm.id.value
                    mod_json_items: list[tuple[str, int, int]] = []
                    dir_stack: list[str] = [mod_base]
                    while dir_stack:
                        cur_d = dir_stack.pop()
                        try:
                            with os.scandir(cur_d) as sc_it:
                                sc_ents = list(sc_it)
                        except OSError:
                            return None
                        for ent in sc_ents:
                            ent_name = ent.name
                            if ent_name.startswith("__pycache__"):
                                continue
                            if ent.is_symlink() or (IS_WINDOWS and is_symlink_or_reparse(ent.path)):
                                return None
                            if ent.is_dir(follow_symlinks=False):
                                dir_stack.append(ent.path)
                            elif len(ent_name) >= 5 and ent_name[-5:].lower() == ".json":
                                try:
                                    ent_st = ent.stat(follow_symlinks=False)
                                except OSError:
                                    return None
                                if stat.S_ISLNK(ent_st.st_mode) or not stat.S_ISREG(ent_st.st_mode):
                                    return None
                                rel_j = (
                                    os.path.relpath(ent.path, mod_base).replace("\\", "/")
                                    if IS_WINDOWS
                                    else ent.path[mod_base_prefix_len:]
                                )
                                mod_json_items.append(
                                    (f"mj:{dm_id_str}:{rel_j}", ent_st.st_mtime_ns ^ (ent_st.st_ino << 8), ent_st.st_size)
                                )
                    if len(mod_json_items) > 1:
                        mod_json_items.sort(key=lambda item: item[0])
                    pre_stat_items.extend(mod_json_items)
        sig_items: list[tuple[str, int, int]] = []
        for label, raw_p in probes:
            if has_symlink_raw_path(raw_p):
                return None
            try:
                st = os.lstat(raw_p)
            except FileNotFoundError:
                sig_items.append((label, -1, -1))
                continue
            except OSError:
                return None
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                return None
            sig_items.append((label, st.st_mtime_ns ^ (st.st_ino << 8), st.st_size))
        sig_items.extend(pre_stat_items)
        return tuple(sig_items)

    def _run_target_pipeline(
        self,
        target_module: ModuleId,
        *,
        strict: bool,
    ) -> tuple[AggregatedContributes, tuple[ValidationIssue, ...]]:
        """輸入 target_module 與 strict -> 鎖外比對 stat 簽章命中即回傳，否則執行兩階驗證合併並於簽章及世代一致時持鎖快取 -> 回傳 (聚合結果, issues) 不外拋。"""
        with self._lock:
            topo_donors = self._topo_manifests
            yscb_root = self._yscb_root
            observed_gen = self._reload_gen
            auth_ro_schemes = dict(self._authorized_readonly_schemes)
            cache_entry = self._pipeline_cache.get((target_module, strict))

        pre_sig = self._compute_target_stat_sig(yscb_root, target_module, topo_donors)
        if cache_entry is not None and pre_sig is not None and cache_entry[0] == pre_sig:
            return (cache_entry[1], cache_entry[2])

        with self._lock:
            if self._reload_gen != observed_gen:
                observed_gen = self._reload_gen
                topo_donors = self._topo_manifests
                yscb_root = self._yscb_root
                auth_ro_schemes = dict(self._authorized_readonly_schemes)
                pre_sig = None
            if target_module not in self._live_bundles:
                self._disk_bundles.pop(target_module, None)
            has_cached_bundle = target_module in self._live_bundles
            cached_bundle = self._live_bundles.get(target_module)

        issues: list[ValidationIssue] = []
        raw_merged: MutableJsonObject = {}
        prov = CtbProvenanceTracker(yscb_root=yscb_root)
        unique_owners: dict[str, dict[str, str]] = {}

        bundle: Optional[ContributesSchemaBundle] = cached_bundle
        if not has_cached_bundle:
            try:
                bundle = self._resolve_bundle_for_gen(target_module, observed_gen, yscb_root)
            except YscbError as exc:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR if strict else ValidationSeverity.WARNING,
                        source_label=f"module:{target_module.value}/contributes/_schema.json",
                        json_pointer="",
                        message=exc.detail.message,
                    )
                )
                agg_empty = AggregatedContributes(
                    target_module=target_module,
                    raw_merged={},
                    provenance=prov.build(),
                    warnings=tuple(i for i in issues if i.severity == ValidationSeverity.WARNING),
                )
                return (agg_empty, tuple(issues))

        _ctb_collect_forbidden_local_override_issues(
            yscb_root,
            target_module,
            strict=strict,
            issues=issues,
        )

        self._merge_module_donors(
            yscb_root=yscb_root,
            target_module=target_module,
            topo_donors=topo_donors,
            bundle=bundle,
            strict=strict,
            record_read_issues=True,
            raw_merged=raw_merged,
            prov=prov,
            unique_owners=unique_owners,
            issues=issues,
            authorized_readonly_schemes=auth_ro_schemes,
        )

        proj_label = f"project:config/{target_module.value}/contribute.json"
        proj_loaded = _ctb_read_optional_contained_json(
            yscb_root, "config", target_module.value, "contribute.json"
        )
        if proj_loaded.present:
            if proj_loaded.error_message is not None or proj_loaded.payload is None:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR if strict else ValidationSeverity.WARNING,
                        source_label=proj_label,
                        json_pointer="",
                        message=proj_loaded.error_message or f"Failed to read '{proj_label}'.",
                    )
                )
            else:
                installed_donor_set = frozenset(m.id.value for m in topo_donors)
                proj_val = ctb_validate_donor_payload(
                    source_label=proj_label,
                    target_module=target_module,
                    raw_payload=proj_loaded.payload,
                    bundle=bundle,
                    strict=strict,
                    is_project_override=True,
                    existing_merged=raw_merged,
                    installed_donor_ids=installed_donor_set,
                )
                issues.extend(proj_val.issues)
                eff_proj_points, eff_proj_bucket_ov = _ctb_validate_core_builtin_extras(
                    yscb_root=yscb_root,
                    target_module=target_module,
                    donor_module=None,
                    source_label=proj_label,
                    sanitized_points=proj_val.sanitized_points,
                    strict=strict,
                    issues=issues,
                    existing_merged=raw_merged,
                    donor_bucket_overrides=proj_val.donor_bucket_overrides,
                    is_project_override=True,
                )
                _ctb_apply_validated_donor_points(
                    raw_merged=raw_merged,
                    sanitized_points=eff_proj_points,
                    bundle=bundle,
                    donor=_PROJECT_DONOR_LABEL,
                    source_label=proj_label,
                    strict=strict,
                    is_project_override=True,
                    prov=prov,
                    unique_owners=unique_owners,
                    issues=issues,
                    donor_bucket_overrides=eff_proj_bucket_ov,
                )

        warnings_tuple = tuple(i for i in issues if i.severity == ValidationSeverity.WARNING)
        aggregated = AggregatedContributes(
            target_module=target_module,
            raw_merged=raw_merged,
            provenance=prov.build(),
            warnings=warnings_tuple,
        )
        issues_tup = tuple(issues)
        # Why: 管線全程於鎖外讀檔，寫回快取前須重算完整 stat 簽章（含 core 語系 JSON）並核對 _reload_gen 未變，防止並發改檔或 reload 造成 TOCTOU 快取污染。
        post_sig = self._compute_target_stat_sig(yscb_root, target_module, topo_donors)
        if pre_sig is not None and post_sig == pre_sig:
            with self._lock:
                if self._reload_gen == observed_gen:
                    self._pipeline_cache[(target_module, strict)] = (post_sig, aggregated, issues_tup)
        return (aggregated, issues_tup)

    def aggregate(self, target_module: ModuleId, *, strict: bool = False) -> AggregatedContributes:
        """輸入 target_module 與純布林 strict -> 執行兩階聚合管線（鎖外 I/O），strict 含錯時拋 YscbError -> 回傳凍結聚合結果；參數非法拋錯。"""
        if not isinstance(target_module, ModuleId):
            raise ValueError(f"aggregate target_module must be ModuleId, got {target_module!r}")
        require_pure_bool(strict, "strict")
        aggregated, all_issues = self._run_target_pipeline(target_module, strict=strict)
        errors = [i for i in all_issues if i.severity == ValidationSeverity.ERROR]
        if strict and errors:
            first = errors[0]
            loc = f"{first.source_label} ({first.json_pointer or '/'})"
            suffix = f" (+{len(errors) - 1} more error(s))" if len(errors) > 1 else ""
            raise YscbError(
                ErrorCode.CONTRIBUTES_INVALID,
                f"Contributes validation failed for '{target_module.value}' at {loc}: {first.message}{suffix}",
                remediation=first.suggestion,
            )
        return aggregated

    def validate_all(self, *, strict: bool = True) -> tuple[ValidationReport, ...]:
        """輸入純布林 strict -> 持鎖取拓撲清單後於鎖外逐一執行 _run_target_pipeline 彙整診斷（含 I/O） -> 回傳 ValidationReport 元組；非純布林拋 TypeError。"""
        require_pure_bool(strict, "strict")
        with self._lock:
            targets = self._ordered_target_ids_locked()
        reports: list[ValidationReport] = []
        for target_id in targets:
            _, issues = self._run_target_pipeline(target_id, strict=strict)
            reports.append(ValidationReport(target_module=target_id, issues=issues))
        return tuple(reports)

    def validate_donor_file(
        self,
        donor_label: str,
        target_module: ModuleId,
        raw_payload: JsonObject,
        *,
        strict: bool = True,
    ) -> ValidationReport:
        """輸入非空 donor_label、target_module、raw_payload 與 strict -> 取契約（專案覆寫先聚模組層）並執行 Schema 與 core 附加驗證 -> 回傳報告；參數非法拋錯。"""
        clean_label = require_pure_str(donor_label, "donor_label", non_empty=True)
        if not isinstance(target_module, ModuleId):
            raise ValueError(f"validate_donor_file target_module must be ModuleId, got {target_module!r}")
        require_pure_bool(strict, "strict")
        try:
            bundle = self.get_schema_bundle(target_module)
        except YscbError as exc:
            return ValidationReport(
                target_module=target_module,
                issues=(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR if strict else ValidationSeverity.WARNING,
                        source_label=clean_label,
                        json_pointer="",
                        message=exc.detail.message,
                    ),
                ),
            )
        norm_lbl = clean_label.replace("\\", "/").strip("/")
        while norm_lbl.startswith("./"):
            norm_lbl = norm_lbl[2:].strip("/")
        if norm_lbl.startswith(".yscb/"):
            norm_lbl = norm_lbl[len(".yscb/"):].strip("/")
        proj_cfg_rel = f"config/{target_module.value}/contribute.json"
        is_proj = (
            clean_label == _PROJECT_DONOR_LABEL
            or clean_label.startswith("project:")
            or norm_lbl == proj_cfg_rel
            or norm_lbl.endswith(f"/{proj_cfg_rel}")
        )
        with self._lock:
            topo_donors = self._topo_manifests
            yscb_root = self._yscb_root
            val_auth_ro = dict(self._authorized_readonly_schemes)
        proj_base_merged: Optional[JsonObject] = None
        if is_proj:
            tier1_merged: MutableJsonObject = {}
            self._merge_module_donors(
                yscb_root=yscb_root,
                target_module=target_module,
                topo_donors=topo_donors,
                bundle=bundle,
                strict=False,
                record_read_issues=False,
                raw_merged=tier1_merged,
                prov=CtbProvenanceTracker(),
                unique_owners={},
                issues=[],
                authorized_readonly_schemes=val_auth_ro,
            )
            proj_base_merged = tier1_merged
            installed_ids_for_proj = frozenset(m.id.value for m in topo_donors)
        else:
            installed_ids_for_proj = frozenset()

        res = ctb_validate_donor_payload(
            source_label=clean_label,
            target_module=target_module,
            raw_payload=raw_payload,
            bundle=bundle,
            strict=strict,
            is_project_override=is_proj,
            existing_merged=proj_base_merged,
            installed_donor_ids=installed_ids_for_proj,
        )
        all_issues: list[ValidationIssue] = list(res.issues)
        inferred_donor: Optional[ModuleId] = None
        donor_root_ov: Optional[HostPath] = None
        if not is_proj:
            tail_lbl = norm_lbl.split(":", 1)[-1].strip("/") if clean_label.startswith("module:") else norm_lbl
            lbl_parts = [p for p in tail_lbl.split("/") if p]
            if len(lbl_parts) >= 3 and lbl_parts[-2] == "contributes":
                cand_d = lbl_parts[-3]
                is_source_lbl = len(lbl_parts) >= 4 and lbl_parts[-4] == "source"
            else:
                is_source_lbl = len(lbl_parts) >= 2 and lbl_parts[0] == "source"
                if len(lbl_parts) >= 2 and lbl_parts[0] in (".modules", "source"):
                    cand_d = lbl_parts[1]
                elif lbl_parts:
                    cand_d = lbl_parts[0]
                else:
                    cand_d = ""
            try:
                inferred_donor = ModuleId(cand_d)
            except ValueError:
                inferred_donor = None
            if inferred_donor is not None:
                cand_mod_hp = try_resolve_contained_subpath(yscb_root, ".modules", inferred_donor.value)
                if cand_mod_hp is not None and os.path.isdir(str(cand_mod_hp)):
                    donor_root_ov = cand_mod_hp
                if donor_root_ov is None and (
                    is_source_lbl
                    or (not clean_label.startswith("module:") and len(lbl_parts) >= 3 and lbl_parts[-2] == "contributes")
                ):
                    cand_src = try_resolve_contained_subpath(yscb_root, "source", inferred_donor.value)
                    if cand_src is None or not os.path.isdir(str(cand_src)):
                        parent_hp = HostPath(yscb_root.path.parent)
                        cand_alt = try_resolve_contained_subpath(parent_hp, "source", inferred_donor.value)
                        if cand_alt is not None and os.path.isdir(str(cand_alt)):
                            cand_src = cand_alt
                    donor_root_ov = cand_src
        _ = _ctb_validate_core_builtin_extras(
            yscb_root=yscb_root,
            target_module=target_module,
            donor_module=inferred_donor,
            source_label=clean_label,
            sanitized_points=res.sanitized_points,
            strict=strict,
            issues=all_issues,
            existing_merged=proj_base_merged,
            donor_bucket_overrides=res.donor_bucket_overrides,
            is_project_override=is_proj,
            donor_root_override=donor_root_ov,
            authorized_readonly_schemes=val_auth_ro,
        )
        return ValidationReport(target_module=target_module, issues=tuple(all_issues))
