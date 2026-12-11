"""Contributes 2.0 JSON Schema Draft 2020-12 雙模驗證器與語系包契約校驗模組。
職責邊界：負責擴充點 Strict Egress / Tolerant Ingress 驗證、$ref 解參照記憶化、專案分桶覆寫分流及 locales 路徑圍欄與佔位符核驗；不負責 ExtensionPointSpec 編譯、拓撲合併、ProvenanceGraph 或 DataclassCodec 解碼。
信任等級：外部 contributes/<target>.json、config/<target>/contribute.json 與磁碟語系檔皆視為不可信輸入，強制執行深度／節點預算、ReDoS 守門、無符號連結圍欄與 UTF-8 淨化；ContributesSchemaBundle、ModuleId 與 HostPath 為受信任內部邊界。
並發與 I/O 不變量：全模組無全域可變狀態且無鎖（Lock-Free），快取與訪問預算隔離於單次呼叫私有 _CtbSchemaEvalCtx；Schema 驗證零 I/O，僅 validate_locale_bundle 執行無符號連結唯讀磁碟 I/O 且絕不寫盤。
"""

from __future__ import annotations

import collections.abc as cabc
import base64
import binascii
import dataclasses
from dataclasses import dataclass, field
import difflib
from enum import Enum
import json
import math
import os
import re
import types
from typing import TypeVar, Annotated, Final, Mapping, Optional, Sequence, Union, get_args, get_origin

from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    has_symlink_raw_path,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    resolve_contained_subpath,
)
from core.foundation.codec import resolve_dataclass_init_hints
from core.foundation.errors import YscbError, safe_exception_summary, sanitize_utf8_text
from core.foundation.primitives import (
    INT64_MAX,
    INT64_MIN,
    IS_WINDOWS,
    MAX_USER_JSON_DEPTH,
    EnvHash,
    EventId,
    HostPath,
    JsonObject,
    JsonValue,
    ModuleId,
    MutableJsonObject,
    SemVer4,
    SemanticUri,
    SnapshotGen,
    SpaceId,
    SpacePath,
    TaskId,
    VersionConstraint,
    clone_strict_json_object,
    is_valid_relative_segment,
    require_pure_str,
    require_typed_tuple,
    strict_parse_json_object,
)
from core.metadata.config import has_regex_redos_risk
from core.metadata.contributes.provenance import ctb_join_pointer
from core.metadata.contributes.spec import ContributesSchemaBundle

_CTB_LOCALE_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"\{\{|\}\}|\{([a-zA-Z0-9_.:-]+)\}")
_CTB_CANONICAL_INT_STR_RE: Final[re.Pattern[str]] = re.compile(r"^(?:0|-?[1-9][0-9]*)$")
_CTB_WIN_DEVICE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^[\\/]{2}[.?][\\/]")


def ctb_check_lexical_host_path_unc(raw_str: str, anchor: Optional[HostPath]) -> None:
    """接收待驗字串與基準根 -> Windows 下零系統呼叫攔截裝置前綴與跨 Share 或未授權外部 UNC -> 違規拋 ValueError。"""
    if not IS_WINDOWS or type(raw_str) is not str:
        return
    if _CTB_WIN_DEVICE_PREFIX_RE.match(raw_str) is not None:
        if raw_str[:8].replace("/", "\\").lower() != "\\\\?\\unc\\":
            raise ValueError(f"Win32 device namespace forbidden in HostPath: {raw_str!r}")
        unc_body = raw_str[8:]
    elif len(raw_str) >= 2 and raw_str[0] in ("\\", "/") and raw_str[1] in ("\\", "/"):
        unc_body = raw_str.lstrip("\\/")
    else:
        return
    cand_parts = [p for p in re.split(r"[\\/]+", unc_body) if p]
    if len(cand_parts) < 2:
        raise ValueError(f"Incomplete Windows UNC path in HostPath: {raw_str!r}")
    cand_share = (cand_parts[0].lower(), cand_parts[1].lower())
    anchor_share: Optional[tuple[str, str]] = None
    if anchor is not None:
        anc_s = str(anchor)
        if len(anc_s) >= 2 and anc_s[0] in ("\\", "/") and anc_s[1] in ("\\", "/"):
            anc_body = anc_s[8:] if anc_s[:8].replace("/", "\\").lower() == "\\\\?\\unc\\" else anc_s.lstrip("\\/")
            anc_parts = [p for p in re.split(r"[\\/]+", anc_body) if p]
            if len(anc_parts) >= 2:
                anchor_share = (anc_parts[0].lower(), anc_parts[1].lower())
    if cand_share != anchor_share:
        raise ValueError(f"External or cross-share UNC path forbidden in HostPath: {raw_str!r}")


def _ctb_extract_generic_type_params(dc_cls: type[object]) -> tuple[object, ...]:
    """接收泛型或一般 @dataclass 類別 -> 安全讀取 __parameters__ 型別參數序列 -> 回傳 tuple。"""
    try:
        raw_p = dc_cls.__parameters__
    except AttributeError:
        return ()
    return raw_p if isinstance(raw_p, tuple) else ()


def _ctb_substitute_hint_typevars(tp: object, tv_map: Mapping[object, object]) -> object:
    """接收型別標註與 TypeVar 代換表 -> 遞迴展開參數化泛型欄位型別（零 I/O） -> 回傳具體化型別標註。"""
    if not tv_map:
        return tp
    if isinstance(tp, TypeVar):
        return tv_map.get(tp, tp)
    orig = get_origin(tp)
    args = get_args(tp)
    if orig is None or not args:
        return tp
    if orig is Annotated:
        sub_first = _ctb_substitute_hint_typevars(args[0], tv_map)
        return Annotated[(sub_first, *args[1:])] if sub_first != args[0] else tp
    new_args = tuple(_ctb_substitute_hint_typevars(a, tv_map) for a in args)
    if new_args == args:
        return tp
    if orig is Union or orig is types.UnionType:
        acc = new_args[0]
        for nxt in new_args[1:]:
            acc = Union[acc, nxt]
        return acc
    try:
        return orig[new_args]
    except TypeError:
        return tp


def ctb_precheck_typed_host_paths(
    hint_tp: object,
    raw_val: object,
    anchor: Optional[HostPath],
    seen_containers: frozenset[int] = frozenset(),
    depth: int = 0,
    tv_map: Optional[Mapping[object, object]] = None,
) -> None:
    """接收型別標註、原始 JSON 值與基準根 -> 支援自遞迴與泛型 @dataclass 遞迴攔截越界 UNC HostPath（零 I/O） -> 違規或超深拋 ValueError。"""
    if not IS_WINDOWS or hint_tp is None or raw_val is None:
        return
    if depth > 128:
        raise ValueError("Maximum nesting depth exceeded during HostPath precheck")
    eff_tv: Mapping[object, object] = tv_map if tv_map is not None else {}
    cur_tp = _ctb_substitute_hint_typevars(hint_tp, eff_tv) if eff_tv else hint_tp
    if isinstance(cur_tp, TypeVar):
        if cur_tp in eff_tv and eff_tv[cur_tp] is not cur_tp:
            ctb_precheck_typed_host_paths(eff_tv[cur_tp], raw_val, anchor, seen_containers, depth, eff_tv)
            return
        if cur_tp.__constraints__:
            for c_tp in cur_tp.__constraints__:
                ctb_precheck_typed_host_paths(c_tp, raw_val, anchor, seen_containers, depth, eff_tv)
            return
        if cur_tp.__bound__ is not None:
            ctb_precheck_typed_host_paths(cur_tp.__bound__, raw_val, anchor, seen_containers, depth, eff_tv)
        return
    orig = get_origin(cur_tp)
    if orig is Annotated:
        args = get_args(cur_tp)
        if args:
            ctb_precheck_typed_host_paths(args[0], raw_val, anchor, seen_containers, depth, eff_tv)
        return
    if cur_tp is HostPath:
        if type(raw_val) is str:
            ctb_check_lexical_host_path_unc(raw_val, anchor)
        return
    if orig is Union or orig is types.UnionType:
        for arg in get_args(cur_tp):
            if arg is not type(None):
                ctb_precheck_typed_host_paths(arg, raw_val, anchor, seen_containers, depth, eff_tv)
        return
    if isinstance(raw_val, (list, tuple, Mapping)):
        vid = id(raw_val)
        if vid in seen_containers:
            raise ValueError("Circular container reference detected during HostPath precheck")
        next_seen = seen_containers | {vid}
    else:
        next_seen = seen_containers
    if orig is tuple and isinstance(raw_val, (list, tuple)):
        t_args = get_args(cur_tp)
        if t_args and Ellipsis not in t_args:
            for sub_v, sub_tp in zip(raw_val, t_args):
                ctb_precheck_typed_host_paths(sub_tp, sub_v, anchor, next_seen, depth + 1, eff_tv)
            return
        for sub_tp in t_args:
            if sub_tp is not Ellipsis:
                for sub_v in raw_val:
                    ctb_precheck_typed_host_paths(sub_tp, sub_v, anchor, next_seen, depth + 1, eff_tv)
        return
    if orig in (list, Sequence, cabc.Sequence, set, frozenset) and isinstance(raw_val, (list, tuple)):
        for sub_tp in get_args(cur_tp):
            if sub_tp is not Ellipsis:
                for sub_v in raw_val:
                    ctb_precheck_typed_host_paths(sub_tp, sub_v, anchor, next_seen, depth + 1, eff_tv)
        return
    if orig in (dict, Mapping, cabc.Mapping) and isinstance(raw_val, Mapping):
        m_args = get_args(cur_tp)
        if len(m_args) == 2:
            for mk, mv in raw_val.items():
                ctb_precheck_typed_host_paths(m_args[0], mk, anchor, next_seen, depth + 1, eff_tv)
                ctb_precheck_typed_host_paths(m_args[1], mv, anchor, next_seen, depth + 1, eff_tv)
        return
    target_tp = orig if isinstance(orig, type) else cur_tp
    if isinstance(target_tp, type) and dataclasses.is_dataclass(target_tp) and isinstance(raw_val, Mapping):
        try:
            hints = resolve_dataclass_init_hints(target_tp)
        except (YscbError, NameError, TypeError, ValueError):
            return
        child_tv_map: Mapping[object, object] = eff_tv
        if isinstance(orig, type):
            params = _ctb_extract_generic_type_params(orig)
            g_args = get_args(cur_tp)
            if params and g_args:
                merged_tv = dict(eff_tv)
                for p_var, a_val in zip(params, g_args):
                    merged_tv[p_var] = _ctb_substitute_hint_typevars(a_val, eff_tv)
                child_tv_map = merged_tv
        for fld in dataclasses.fields(target_tp):
            if fld.init and fld.name in raw_val and fld.name in hints:
                ctb_precheck_typed_host_paths(
                    hints[fld.name],
                    raw_val[fld.name],
                    anchor,
                    next_seen,
                    depth + 1,
                    child_tv_map,
                )
_CTB_UNIQUE_ID_FIELDS: Final[tuple[str, ...]] = ("token", "id", "name", "key")


class ValidationSeverity(Enum):
    """擴充點與語系契約檢查之診斷嚴重度列舉（WARNING 與 ERROR），供嚴格與寬容雙模驗證分流判定。列舉成員於定義後全域不可變且無鎖需求。"""

    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """單筆結構化驗證診斷載體，記錄嚴重度、來源標籤、RFC 6901 JSON Pointer 與可選拼寫建議。Post-init 保證 frozen=True 不可變，文字欄位皆經 UTF-8 淨化為非空純 str 且 json_pointer 為空或 '/' 開頭，無鎖且執行緒安全。"""

    severity: ValidationSeverity
    source_label: str
    json_pointer: str
    message: str
    suggestion: Optional[str] = None

    def __post_init__(self) -> None:
        """接收初始欄位 -> 驗 severity 型別與 json_pointer 前綴，以 sanitize_utf8_text 淨化回寫純 str（零鎖零 I/O） -> 非法時拋 ValueError/TypeError。"""
        if not isinstance(self.severity, ValidationSeverity):
            raise ValueError(
                f"ValidationIssue.severity must be ValidationSeverity, got {self.severity!r}"
            )
        clean_src = sanitize_utf8_text(
            require_pure_str(self.source_label, "ValidationIssue.source_label", non_empty=True)
        )
        object.__setattr__(self, "source_label", clean_src)
        require_pure_str(self.json_pointer, "ValidationIssue.json_pointer")
        if self.json_pointer != "" and not self.json_pointer.startswith("/"):
            raise ValueError(
                f"ValidationIssue.json_pointer must be '' or start with '/', got {self.json_pointer!r}"
            )
        clean_msg = sanitize_utf8_text(
            require_pure_str(self.message, "ValidationIssue.message", non_empty=True)
        )
        object.__setattr__(self, "message", clean_msg)
        if self.suggestion is not None:
            clean_sug = sanitize_utf8_text(
                require_pure_str(self.suggestion, "ValidationIssue.suggestion", non_empty=True)
            )
            object.__setattr__(self, "suggestion", clean_sug)


@dataclass(frozen=True, slots=True)
class ValidationReport:
    """單一目標模組（target_module）全部驗證診斷之不可變彙整報告。Post-init 保證 frozen=True 不可變，target_module 必為 ModuleId 且 issues 為純 ValidationIssue 元組，無鎖且可跨執行緒讀取。"""

    target_module: ModuleId
    issues: tuple[ValidationIssue, ...] = ()

    def __post_init__(self) -> None:
        """接收初始欄位 -> 驗 target_module 為 ModuleId 並將 issues 轉寫為 ValidationIssue 元組（零鎖零 I/O） -> 型別不符時拋 ValueError/TypeError。"""
        if not isinstance(self.target_module, ModuleId):
            raise ValueError(
                f"ValidationReport.target_module must be ModuleId, got {self.target_module!r}"
            )
        object.__setattr__(
            self,
            "issues",
            require_typed_tuple(self.issues, ValidationIssue, "ValidationReport.issues"),
        )

    @property
    def ok(self) -> bool:
        """讀取已驗證 self.issues -> 純記憶體無鎖掃描是否完全不含 ERROR 等級診斷（零 I/O，允許含 WARNING） -> 無錯誤回傳 True、否則回傳 False，絕不拋錯。"""
        return not any(issue.severity == ValidationSeverity.ERROR for issue in self.issues)

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        """讀取已驗證 self.issues -> 純記憶體無鎖保序篩選所有 severity 為 ERROR 之診斷項（零副作用、零 I/O） -> 回傳錯誤元組，無匹配回傳空元組且不拋錯。"""
        return tuple(issue for issue in self.issues if issue.severity == ValidationSeverity.ERROR)

    @property
    def warnings(self) -> tuple[ValidationIssue, ...]:
        """讀取已驗證 self.issues -> 純記憶體無鎖保序篩選所有 severity 為 WARNING 之診斷項（零副作用、零 I/O） -> 回傳警告元組，無匹配回傳空元組且不拋錯。"""
        return tuple(issue for issue in self.issues if issue.severity == ValidationSeverity.WARNING)


@dataclass(frozen=True, slots=True)
class _CtbNodeValidation:
    """內部單一 JSON 節點驗證結果載體，封裝合規旗標 valid 與淨化後之 sanitized 值。採 frozen=True 不可變設計，僅於單次呼叫堆疊內傳遞而無鎖需求。"""
    valid: bool
    sanitized: JsonValue


@dataclass(frozen=True, slots=True)
class _CtbDonorValidation:
    """單一貢獻來源驗證結果載體，封裝淨化擴充點字典、診斷元組與跨模組分桶覆寫表。外層參照凍結不可變，內部字典僅供單執行緒聚合消費，無鎖且不跨執行緒共享。"""
    sanitized_points: MutableJsonObject
    issues: tuple[ValidationIssue, ...]
    donor_bucket_overrides: Mapping[str, Mapping[str, MutableJsonObject]] = field(default_factory=dict)


_CTB_MAX_SCHEMA_VISITS: Final[int] = 8192


_CtbMemoKey = tuple[int, tuple[tuple[str, str], ...], int, int, str]


@dataclass(frozen=True, slots=True)
class _CtbSchemaEvalCtx:
    """單一擴充點 Schema 遞迴評估上下文，管理來源標籤、$defs、嚴格旗標、8192 節點預算與記憶化快取。外層 frozen=True，內部 visit_budget、memo、in_progress 與防位址重用 pinned_refs 限單次呼叫局部讀寫，無鎖且禁跨執行緒共用。"""
    source_label: str
    defs: JsonObject
    strict: bool
    point_strict_fields: bool
    is_project_override: bool
    yscb_root: Optional[HostPath] = None
    visit_budget: list[int] = field(default_factory=lambda: [_CTB_MAX_SCHEMA_VISITS])
    memo: dict[_CtbMemoKey, tuple[_CtbNodeValidation, tuple[ValidationIssue, ...]]] = field(
        default_factory=dict
    )
    in_progress: set[_CtbMemoKey] = field(default_factory=set)
    # Why: 釘住解參照取得之基底綱要物件生命週期，防止 GC 回收導致 id(base_target) 位址重用而污染 memo 快取。
    pinned_refs: list[object] = field(default_factory=list)


def ctb_suggest_close_match(word: str, candidates: Sequence[str]) -> Optional[str]:
    """接收待測詞與候選序列 -> 去重排序後以 get_close_matches（閾值 0.6）執行純記憶體無鎖模糊比對（零 I/O） -> 命中回傳 Did you mean 提示，否則回傳 None 且不拋錯。"""
    if not word or not candidates:
        return None
    matches = difflib.get_close_matches(word, sorted(set(candidates)), n=1, cutoff=0.6)
    return f"Did you mean '{matches[0]}'?" if matches else None


def _ctb_normalize_json_numbers(val: JsonValue) -> JsonValue:
    """接收任意合法 JsonValue -> 純記憶體無鎖遞迴將有限整數值 float 轉為 int 並嚴格保留 bool 與 int 區別（零 I/O） -> 回傳正規化新容器或純量，不改原值且不拋錯。"""
    if type(val) is float and math.isfinite(val) and val.is_integer():
        return int(val)
    if isinstance(val, (list, tuple)):
        return [_ctb_normalize_json_numbers(sub) for sub in val]
    if isinstance(val, Mapping):
        return {str(k): _ctb_normalize_json_numbers(v) for k, v in val.items()}
    return val


def ctb_canonical_json_key(val: JsonValue) -> str:
    """接收 JsonValue -> 整數正規化後以排序鍵與 allow_nan=False 序列化（零鎖零 I/O） -> 回傳決定性 JSON 字串，含 NaN 或非法型別拋 ValueError/TypeError。"""
    return json.dumps(_ctb_normalize_json_numbers(val), sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def ctb_extract_unique_item_id(item: JsonValue) -> str:
    """接收 UNIQUE 陣列元素 -> 字典依序取 token/id/name/key 非空 str 或純 int，否則回退標準化 JSON 或純量型別前綴（零鎖零 I/O） -> 回傳命名空間隔離之唯一鍵字串。"""
    if isinstance(item, Mapping):
        for field_key in _CTB_UNIQUE_ID_FIELDS:
            if field_key in item:
                raw_id = item[field_key]
                if type(raw_id) is str and raw_id.strip():
                    return f"{field_key}:{raw_id}"
                if type(raw_id) is int:
                    return f"{field_key}:{raw_id}"
        return f"object:{ctb_canonical_json_key(item)}"
    if item is None or type(item) in (bool, int, float, str):
        return f"scalar:{type(item).__name__}:{item}"
    return f"value:{ctb_canonical_json_key(item)}"


@dataclass(frozen=True, slots=True)
class CtbDerefResult:
    """封裝 $ref 鏈解參照後之合併綱要、基底節點、正規化擴充屬性快取鍵與未解參照旗標。採 frozen=True 不可變設計且 extras_key 為純字串雙層元組，無鎖安全支援快取鍵雜湊。"""
    resolved: JsonObject
    base_target: JsonObject
    extras_key: tuple[tuple[str, str], ...]
    has_unresolved_ref: bool


_CTB_PRESERVED_EXTRA_KEYS: Final[tuple[str, ...]] = (
    "x-yscb-merge",
    "x-yscb-dedupe",
    "x-yscb-strict-fields",
    "x-yscb-bucket-by-donor",
    "description",
)


def ctb_deref_schema_info(schema: JsonObject, defs: JsonObject) -> CtbDerefResult:
    """接收 schema 與 defs -> 無鎖追蹤 $defs 鏈並覆疊外層保留標註（零 I/O） -> 回傳 CtbDerefResult，斷鏈或循環設 has_unresolved_ref=True 不拋錯。"""
    cur: JsonObject = schema
    seen_refs: set[str] = set()
    outer_extras: MutableJsonObject = {}
    for extra_key in _CTB_PRESERVED_EXTRA_KEYS:
        if extra_key in schema:
            outer_extras[extra_key] = schema[extra_key]
    has_unresolved = False
    while "$ref" in cur:
        ref_val = cur.get("$ref")
        if type(ref_val) is not str:
            has_unresolved = True
            break
        if ref_val.startswith("#/$defs/"):
            def_name = ref_val[len("#/$defs/") :]
        elif ref_val.startswith("#/definitions/"):
            def_name = ref_val[len("#/definitions/") :]
        else:
            has_unresolved = True
            break
        if not def_name or def_name in seen_refs:
            has_unresolved = True
            break
        seen_refs.add(def_name)
        resolved = defs.get(def_name)
        if not isinstance(resolved, Mapping):
            has_unresolved = True
            break
        cur = resolved
        for extra_key in _CTB_PRESERVED_EXTRA_KEYS:
            if extra_key in cur and extra_key not in outer_extras:
                outer_extras[extra_key] = cur[extra_key]
    extras_key = tuple(
        sorted((k, ctb_canonical_json_key(v)) for k, v in outer_extras.items() if k != "description")
    )
    if not outer_extras or cur is schema:
        merged_out: JsonObject = cur
    else:
        merged_dict: MutableJsonObject = dict(cur)
        merged_dict.update(outer_extras)
        merged_out = merged_dict
    return CtbDerefResult(
        resolved=merged_out,
        base_target=cur,
        extras_key=extras_key,
        has_unresolved_ref=has_unresolved,
    )


def ctb_deref_schema(schema: JsonObject, defs: JsonObject) -> JsonObject:
    """接收 schema 與 defs -> 委派 ctb_deref_schema_info 解開 $ref 鏈並保留外層擴充標註（純記憶體零鎖零 I/O） -> 回傳合併後 JsonObject，斷鏈時回傳末節點且不拋錯。"""
    return ctb_deref_schema_info(schema, defs).resolved


def _ctb_issue_severity(strict: bool) -> ValidationSeverity:
    """接收布林旗標 strict -> 依雙模驗證規則執行純記憶體常數映射（零鎖、零狀態、零 I/O） -> strict 為 True 回傳 ERROR，否則回傳 WARNING 且絕不拋錯。"""
    return ValidationSeverity.ERROR if strict else ValidationSeverity.WARNING


def _ctb_validate_vo_string(
    vo_tag: str,
    raw_str: str,
    *,
    yscb_root: Optional[HostPath] = None,
) -> Optional[str]:
    """接收 x-yscb-vo 標籤、字串與可選基準根 -> 先執行詞法 UNC 守門再分派值物件解析 -> 合規回傳 None，違規回傳淨化錯誤摘要。"""
    try:
        if vo_tag == "ModuleId":
            ModuleId(raw_str)
        elif vo_tag == "TaskId":
            TaskId(raw_str)
        elif vo_tag == "EventId":
            EventId(raw_str)
        elif vo_tag == "HostPath":
            ctb_check_lexical_host_path_unc(raw_str, yscb_root)
            HostPath(raw_str)
        elif vo_tag == "SemVer4":
            SemVer4.parse(raw_str)
        elif vo_tag == "VersionConstraint":
            VersionConstraint.parse(raw_str)
        elif vo_tag == "SemanticUri":
            SemanticUri.parse(raw_str)
        elif vo_tag == "SpaceId":
            SpaceId.parse(raw_str)
        elif vo_tag == "SpacePath":
            SpacePath.parse(raw_str)
        elif vo_tag == "EnvHash":
            EnvHash(raw_str)
        elif vo_tag == "int_key":
            if _CTB_CANONICAL_INT_STR_RE.fullmatch(raw_str) is None:
                return f"Invalid canonical integer key {raw_str!r}."
            parsed_i = int(raw_str)
            if not (INT64_MIN <= parsed_i <= INT64_MAX):
                return f"Integer key {raw_str!r} out of int64 range."
        elif vo_tag == "SnapshotGen_key":
            if _CTB_CANONICAL_INT_STR_RE.fullmatch(raw_str) is None:
                return f"Invalid SnapshotGen key {raw_str!r}."
            SnapshotGen(int(raw_str))
    except (ValueError, TypeError, YscbError) as exc:
        return safe_exception_summary(exc)
    return None


def _ctb_validate_base64_str(raw_str: str) -> Optional[str]:
    """接收待驗字串 -> 以 ASCII 執行 b64decode(validate=True) 並重編碼核對標準填充（零鎖零 I/O） -> 合規回傳 None，非 ASCII、非法字元或非標準編碼回傳錯誤字串且不拋錯。"""
    try:
        decoded = base64.b64decode(raw_str.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error) as exc:
        return f"Invalid base64 string: {safe_exception_summary(exc)}"
    if base64.b64encode(decoded).decode("ascii") != raw_str:
        return "Non-canonical base64 string encoding."
    return None


def _ctb_validate_string_constraints(
    val: str,
    schema: JsonObject,
    ptr: str,
    ctx: _CtbSchemaEvalCtx,
    issues: list[ValidationIssue],
) -> bool:
    """接收純 str、綱要、ptr、ctx 與 issues -> 驗長度、ReDoS 守門、pattern、Base64 及 x-yscb-vo（零鎖零 I/O） -> 全過回傳 True，違規記診斷回傳 False。"""
    min_len = schema.get("minLength")
    if type(min_len) is int and len(val) < min_len:
        issues.append(
            ValidationIssue(
                severity=_ctb_issue_severity(ctx.strict),
                source_label=ctx.source_label,
                json_pointer=ptr,
                message=f"String length {len(val)} is less than minimum {min_len}.",
            )
        )
        return False
    max_len = schema.get("maxLength")
    if type(max_len) is int and len(val) > max_len:
        issues.append(
            ValidationIssue(
                severity=_ctb_issue_severity(ctx.strict),
                source_label=ctx.source_label,
                json_pointer=ptr,
                message=f"String length {len(val)} exceeds maximum {max_len}.",
            )
        )
        return False
    pat = schema.get("pattern")
    if type(pat) is str:
        # Why: 外部或跨階層模組 _schema.json 自磁碟載入，匹配正則前須限制長度並攔截巢狀量詞以防範災難性回溯 (ReDoS)。
        if has_regex_redos_risk(pat, unanchored_search=True):
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"Unsafe or oversized regex pattern {pat!r}.",
                )
            )
            return False
        try:
            matched = re.search(pat, val) is not None
        except re.error as exc:
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"Invalid regex pattern {pat!r}: {exc}",
                )
            )
            return False
        if not matched:
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"String {val!r} does not match required pattern {pat!r}.",
                )
            )
            return False
    if schema.get("contentEncoding") == "base64":
        b64_err = _ctb_validate_base64_str(val)
        if b64_err is not None:
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=b64_err,
                )
            )
            return False
    vo_tag = schema.get("x-yscb-vo")
    if type(vo_tag) is str:
        vo_err = _ctb_validate_vo_string(vo_tag, val, yscb_root=ctx.yscb_root)
        if vo_err is not None:
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"Invalid {vo_tag} value {val!r}: {vo_err}",
                )
            )
            return False
    return True


def _ctb_validate_any_of(
    val: JsonValue,
    branches: Sequence[JsonValue],
    ptr: str,
    ctx: _CtbSchemaEvalCtx,
    existing_node: JsonValue,
    depth: int,
    issues: list[ValidationIssue],
) -> _CtbNodeValidation:
    """接收值、anyOf 分支、ptr、ctx、舊節點與 issues -> 逐支試算優先取零問題分支，次取最少問題有效分支，全敗寫入最匹配診斷（零鎖零 I/O） -> 回傳 _CtbNodeValidation 且不拋錯。"""
    if any(b is True for b in branches):
        return _CtbNodeValidation(valid=True, sanitized=val)
    dict_branches = [b for b in branches if isinstance(b, Mapping)]
    if not dict_branches:
        if any(b is False for b in branches):
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message="Value did not match anyOf schema (all branches false).",
                )
            )
            return _CtbNodeValidation(valid=False, sanitized=None)
        return _CtbNodeValidation(valid=True, sanitized=val)

    partial_hit: Optional[tuple[_CtbNodeValidation, list[ValidationIssue]]] = None
    best_fail_issues: list[ValidationIssue] = []
    best_type_match = False

    for branch in dict_branches:
        branch_issues: list[ValidationIssue] = []
        res = _ctb_validate_schema_value(
            val,
            branch,
            ptr,
            ctx,
            existing_node=existing_node,
            depth=depth + 1,
            issues=branch_issues,
        )
        if res.valid and not branch_issues:
            return res
        if res.valid and (partial_hit is None or len(branch_issues) < len(partial_hit[1])):
            partial_hit = (res, branch_issues)
        b_type = ctb_deref_schema_info(branch, ctx.defs).resolved.get("type")
        same_container = (isinstance(val, Mapping) and b_type == "object") or (
            isinstance(val, (list, tuple)) and b_type == "array"
        )
        if same_container and not best_type_match:
            best_type_match = True
            best_fail_issues = branch_issues
        elif not best_fail_issues and b_type != "null":
            best_fail_issues = branch_issues

    if partial_hit is not None:
        issues.extend(partial_hit[1])
        return partial_hit[0]
    if best_fail_issues:
        issues.extend(best_fail_issues)
    else:
        issues.append(
            ValidationIssue(
                severity=_ctb_issue_severity(ctx.strict),
                source_label=ctx.source_label,
                json_pointer=ptr,
                message=f"Value of type '{type(val).__name__}' did not match any union schema branch.",
            )
        )
    return _CtbNodeValidation(valid=False, sanitized=None)


def _ctb_validate_array_node(
    val: JsonValue,
    schema: JsonObject,
    ptr: str,
    ctx: _CtbSchemaEvalCtx,
    existing_node: JsonValue,
    depth: int,
    issues: list[ValidationIssue],
) -> _CtbNodeValidation:
    """接收值、array 綱要、ptr、ctx、舊節點與 issues -> 驗長度、元組或元素（支援唯一鍵對齊覆寫）、uniqueItems 與同源去重（零鎖零 I/O） -> 回傳 _CtbNodeValidation。"""
    if not isinstance(val, (list, tuple)):
        issues.append(
            ValidationIssue(
                severity=_ctb_issue_severity(ctx.strict),
                source_label=ctx.source_label,
                json_pointer=ptr,
                message=f"Expected JSON array, got {type(val).__name__}.",
            )
        )
        return _CtbNodeValidation(valid=False, sanitized=None)

    min_items = schema.get("minItems")
    max_items = schema.get("maxItems")
    if type(min_items) is int and len(val) < min_items:
        issues.append(
            ValidationIssue(
                severity=_ctb_issue_severity(ctx.strict),
                source_label=ctx.source_label,
                json_pointer=ptr,
                message=f"Array length {len(val)} is less than minimum {min_items}.",
            )
        )
        return _CtbNodeValidation(valid=False, sanitized=None)
    if type(max_items) is int and len(val) > max_items:
        issues.append(
            ValidationIssue(
                severity=_ctb_issue_severity(ctx.strict),
                source_label=ctx.source_label,
                json_pointer=ptr,
                message=f"Array length {len(val)} exceeds maximum {max_items}.",
            )
        )
        return _CtbNodeValidation(valid=False, sanitized=None)

    prefix_items = schema.get("prefixItems")
    if isinstance(prefix_items, (list, tuple)):
        if schema.get("items") is False and len(val) > len(prefix_items):
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"Expected tuple of length {len(prefix_items)}, got {len(val)}.",
                )
            )
            return _CtbNodeValidation(valid=False, sanitized=None)
        sanitized_tuple: list[JsonValue] = []
        seen_tuple_canon: set[str] = set()
        tuple_unique_req = schema.get("uniqueItems") is True
        all_ok = True
        for idx, item in enumerate(val):
            item_ptr = f"{ptr}/{idx}"
            item_sc = prefix_items[idx] if idx < len(prefix_items) else schema.get("items")
            san_t_item: JsonValue = item
            if isinstance(item_sc, Mapping):
                res = _ctb_validate_schema_value(
                    item, item_sc, item_ptr, ctx, existing_node=None, depth=depth + 1, issues=issues
                )
                if not res.valid:
                    all_ok = False
                    sanitized_tuple.append(None)
                    continue
                san_t_item = res.sanitized
            if tuple_unique_req:
                t_ck = ctb_canonical_json_key(san_t_item)
                if t_ck in seen_tuple_canon:
                    issues.append(
                        ValidationIssue(
                            severity=_ctb_issue_severity(ctx.strict),
                            source_label=ctx.source_label,
                            json_pointer=item_ptr,
                            message="Duplicate array item violates uniqueItems constraint.",
                        )
                    )
                    all_ok = False
                else:
                    seen_tuple_canon.add(t_ck)
            sanitized_tuple.append(san_t_item)
        return _CtbNodeValidation(valid=all_ok, sanitized=sanitized_tuple if all_ok else None)

    item_schema = schema.get("items")
    if item_schema is False and len(val) > 0:
        issues.append(
            ValidationIssue(
                severity=_ctb_issue_severity(ctx.strict),
                source_label=ctx.source_label,
                json_pointer=ptr,
                message="Non-empty array rejected by items: false.",
            )
        )
        return _CtbNodeValidation(valid=False, sanitized=None)
    unique_req = schema.get("uniqueItems") is True
    seen_canon: set[str] = set()
    out_items: list[JsonValue] = []
    had_error = False

    existing_by_uid: dict[str, JsonValue] = {}
    if ctx.is_project_override and schema.get("x-yscb-merge") == "unique" and isinstance(existing_node, (list, tuple)):
        for ex_item in existing_node:
            if isinstance(ex_item, Mapping):
                ex_uid = ctb_extract_unique_item_id(ex_item)
                if ex_uid and ex_uid not in existing_by_uid:
                    existing_by_uid[ex_uid] = ex_item

    for idx, item in enumerate(val):
        item_ptr = f"{ptr}/{idx}"
        san_item: JsonValue = item
        if isinstance(item_schema, Mapping):
            matched_existing: JsonValue = None
            if existing_by_uid and isinstance(item, Mapping):
                cand_uid = ctb_extract_unique_item_id(item)
                if cand_uid:
                    matched_existing = existing_by_uid.get(cand_uid)
            res = _ctb_validate_schema_value(
                item, item_schema, item_ptr, ctx, existing_node=matched_existing, depth=depth + 1, issues=issues
            )
            if not res.valid:
                had_error = True
                continue
            san_item = res.sanitized
        if unique_req:
            ck = ctb_canonical_json_key(san_item)
            if ck in seen_canon:
                issues.append(
                    ValidationIssue(
                        severity=_ctb_issue_severity(ctx.strict),
                        source_label=ctx.source_label,
                        json_pointer=item_ptr,
                        message="Duplicate array item violates uniqueItems constraint.",
                    )
                )
                had_error = True
                continue
            seen_canon.add(ck)
        out_items.append(san_item)

    if schema.get("x-yscb-merge") == "unique":
        prev_issue_len = len(issues)
        out_items = _ctb_check_intra_donor_unique_list(
            out_items, ptr, ctx.source_label, ctx.strict, issues
        )
        if len(issues) > prev_issue_len:
            had_error = True
    if ctx.strict and had_error:
        return _CtbNodeValidation(valid=False, sanitized=None)
    return _CtbNodeValidation(valid=True, sanitized=out_items)


def _ctb_validate_object_node(
    val: JsonValue,
    schema: JsonObject,
    ptr: str,
    ctx: _CtbSchemaEvalCtx,
    existing_node: JsonValue,
    depth: int,
    issues: list[ValidationIssue],
) -> _CtbNodeValidation:
    """接收值、object 綱要、ptr、ctx、舊節點與 issues -> 驗鍵名、欄位、未知鍵建議與必填項（非 replace 覆寫可沿用舊鍵，零鎖零 I/O） -> 回傳 _CtbNodeValidation。"""
    if not isinstance(val, Mapping):
        issues.append(
            ValidationIssue(
                severity=_ctb_issue_severity(ctx.strict),
                source_label=ctx.source_label,
                json_pointer=ptr,
                message=f"Expected JSON object, got {type(val).__name__}.",
            )
        )
        return _CtbNodeValidation(valid=False, sanitized=None)

    existing_map: Optional[Mapping[str, JsonValue]] = existing_node if isinstance(existing_node, Mapping) else None
    props = schema.get("properties")
    if isinstance(props, Mapping):
        req_raw = schema.get("required")
        required_set = (
            {r for r in req_raw if type(r) is str}
            if isinstance(req_raw, (list, tuple))
            else set()
        )
        known_fields = [k for k in props.keys() if type(k) is str]
        prop_names_sc = schema.get("propertyNames")
        add_props = schema.get("additionalProperties", True)
        out_obj: MutableJsonObject = {}
        fatal_obj = False

        for key, raw_v in val.items():
            key_ptr = ctb_join_pointer(ptr, key)
            if isinstance(prop_names_sc, Mapping):
                key_res = _ctb_validate_schema_value(
                    key, prop_names_sc, key_ptr, ctx, existing_node=None, depth=depth + 1, issues=issues
                )
                if not key_res.valid:
                    if ctx.strict or (key in required_set and not (existing_map is not None and key in existing_map)):
                        fatal_obj = True
                    continue
            prop_sc = props.get(key)
            if isinstance(prop_sc, Mapping):
                child_existing = existing_map.get(key) if existing_map is not None else None
                res = _ctb_validate_schema_value(
                    raw_v,
                    prop_sc,
                    key_ptr,
                    ctx,
                    existing_node=child_existing,
                    depth=depth + 1,
                    issues=issues,
                )
                if res.valid:
                    out_obj[key] = res.sanitized
                elif ctx.strict:
                    fatal_obj = True
                elif key in required_set and not (existing_map is not None and key in existing_map):
                    fatal_obj = True
            elif isinstance(add_props, Mapping):
                res = _ctb_validate_schema_value(
                    raw_v, add_props, key_ptr, ctx, existing_node=None, depth=depth + 1, issues=issues
                )
                if res.valid:
                    out_obj[key] = res.sanitized
                elif ctx.strict:
                    fatal_obj = True
            elif not ctx.point_strict_fields:
                continue
            elif add_props is False:
                hint = ctb_suggest_close_match(key, known_fields)
                issues.append(
                    ValidationIssue(
                        severity=_ctb_issue_severity(ctx.strict),
                        source_label=ctx.source_label,
                        json_pointer=key_ptr,
                        message=f"Unknown field '{key}'.",
                        suggestion=hint,
                    )
                )
                if ctx.strict:
                    fatal_obj = True
            else:
                out_obj[key] = raw_v

        eff_merge = schema.get("x-yscb-merge")
        allow_existing_fill = (
            ctx.is_project_override
            and existing_map is not None
            and eff_merge != "replace"
        )
        for req_key in sorted(required_set):
            present_now = req_key in out_obj
            present_before = allow_existing_fill and existing_map is not None and req_key in existing_map
            if not present_now and not present_before:
                req_ptr = ctb_join_pointer(ptr, req_key)
                if req_key not in val:
                    issues.append(
                        ValidationIssue(
                            severity=_ctb_issue_severity(ctx.strict),
                            source_label=ctx.source_label,
                            json_pointer=req_ptr,
                            message=f"Missing required field '{req_key}'.",
                        )
                    )
                fatal_obj = True

        if fatal_obj:
            return _CtbNodeValidation(valid=False, sanitized=None)
        return _CtbNodeValidation(valid=True, sanitized=out_obj)

    prop_names_sc = schema.get("propertyNames")
    add_props_sc = schema.get("additionalProperties", True)
    dyn_out: MutableJsonObject = {}
    had_dyn_err = False

    for key, raw_v in val.items():
        key_ptr = ctb_join_pointer(ptr, key)
        if isinstance(prop_names_sc, Mapping):
            key_res = _ctb_validate_schema_value(
                key, prop_names_sc, key_ptr, ctx, existing_node=None, depth=depth + 1, issues=issues
            )
            if not key_res.valid:
                had_dyn_err = True
                continue
        if isinstance(add_props_sc, Mapping):
            child_existing = existing_map.get(key) if existing_map is not None else None
            val_res = _ctb_validate_schema_value(
                raw_v,
                add_props_sc,
                key_ptr,
                ctx,
                existing_node=child_existing,
                depth=depth + 1,
                issues=issues,
            )
            if not val_res.valid:
                had_dyn_err = True
                continue
            dyn_out[key] = val_res.sanitized
        elif add_props_sc is False:
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=key_ptr,
                    message=f"Unexpected property '{key}' in closed object.",
                )
            )
            had_dyn_err = True
        else:
            dyn_out[key] = raw_v

    if ctx.strict and had_dyn_err:
        return _CtbNodeValidation(valid=False, sanitized=None)
    return _CtbNodeValidation(valid=True, sanitized=dyn_out)


def _ctb_validate_schema_value(
    val: JsonValue,
    raw_schema: JsonObject | bool,
    ptr: str,
    ctx: _CtbSchemaEvalCtx,
    *,
    existing_node: JsonValue,
    depth: int,
    issues: list[ValidationIssue],
) -> _CtbNodeValidation:
    """接收值、綱要、ptr、ctx、舊節點、深度與 issues -> 守門深度、斷鏈 $ref、循環與預算，釘住綱要並讀寫 memo 評估（零鎖零 I/O） -> 回傳 _CtbNodeValidation 不拋錯。"""
    if depth > MAX_USER_JSON_DEPTH:
        issues.append(
            ValidationIssue(
                severity=_ctb_issue_severity(ctx.strict),
                source_label=ctx.source_label,
                json_pointer=ptr,
                message=f"Maximum schema validation depth ({MAX_USER_JSON_DEPTH}) exceeded.",
            )
        )
        return _CtbNodeValidation(valid=False, sanitized=None)
    if type(raw_schema) is bool:
        if raw_schema is False:
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message="Schema forbids value (false).",
                )
            )
            return _CtbNodeValidation(valid=False, sanitized=None)
        return _CtbNodeValidation(valid=True, sanitized=val)
    d_info = ctb_deref_schema_info(raw_schema, ctx.defs)
    if d_info.has_unresolved_ref:
        issues.append(
            ValidationIssue(
                severity=_ctb_issue_severity(ctx.strict),
                source_label=ctx.source_label,
                json_pointer=ptr,
                message=f"Unresolved or cyclic $ref in schema: {raw_schema.get('$ref')!r}.",
            )
        )
        return _CtbNodeValidation(valid=False, sanitized=None)
    resolved_sc = d_info.resolved
    ctx.pinned_refs.append(d_info.base_target)
    eff_exist = None if resolved_sc.get("x-yscb-merge") == "replace" else existing_node
    memo_key: _CtbMemoKey = (id(d_info.base_target), d_info.extras_key, id(val), id(eff_exist), ptr)
    cached_hit = ctx.memo.get(memo_key)
    if cached_hit is not None:
        issues.extend(cached_hit[1])
        return cached_hit[0]
    if memo_key in ctx.in_progress:
        issues.append(
            ValidationIssue(
                severity=_ctb_issue_severity(ctx.strict),
                source_label=ctx.source_label,
                json_pointer=ptr,
                message="Cyclic $ref/anyOf schema branch skipped.",
            )
        )
        return _CtbNodeValidation(valid=False, sanitized=None)
    ctx.visit_budget[0] -= 1
    if ctx.visit_budget[0] < 0:
        issues.append(
            ValidationIssue(
                severity=_ctb_issue_severity(ctx.strict),
                source_label=ctx.source_label,
                json_pointer=ptr,
                message=f"Maximum schema validation node budget ({_CTB_MAX_SCHEMA_VISITS}) exceeded.",
            )
        )
        return _CtbNodeValidation(valid=False, sanitized=None)
    start_issue_idx = len(issues)
    ctx.in_progress.add(memo_key)
    try:
        res_out = _ctb_validate_schema_value_uncached(
            val,
            resolved_sc,
            ptr,
            ctx,
            existing_node=eff_exist,
            depth=depth,
            issues=issues,
        )
    finally:
        ctx.in_progress.discard(memo_key)
    new_issues = tuple(issues[start_issue_idx:])
    hit_limit = ctx.visit_budget[0] < 0 or any(
        "Maximum schema validation" in iss.message or "Cyclic $ref/anyOf" in iss.message for iss in new_issues
    )
    if not hit_limit:
        ctx.memo[memo_key] = (res_out, new_issues)
    return res_out


def _ctb_validate_schema_value_uncached(
    val: JsonValue,
    schema: JsonObject,
    ptr: str,
    ctx: _CtbSchemaEvalCtx,
    *,
    existing_node: JsonValue,
    depth: int,
    issues: list[ValidationIssue],
) -> _CtbNodeValidation:
    """接收已解參照 schema、值、ptr、ctx、已對齊舊節點與 issues -> 處理 anyOf 去重、const、enum 建議與型別分派（零鎖零 I/O） -> 回傳 _CtbNodeValidation。"""
    any_of = schema.get("anyOf")
    if isinstance(any_of, (list, tuple)):
        any_res = _ctb_validate_any_of(val, any_of, ptr, ctx, existing_node, depth, issues)
        if any_res.valid and isinstance(any_res.sanitized, list) and schema.get("x-yscb-merge") == "unique":
            prev_any_len = len(issues)
            deduped_items = _ctb_check_intra_donor_unique_list(
                any_res.sanitized, ptr, ctx.source_label, ctx.strict, issues
            )
            if ctx.strict and len(issues) > prev_any_len:
                return _CtbNodeValidation(valid=False, sanitized=None)
            return _CtbNodeValidation(valid=True, sanitized=deduped_items)
        return any_res

    if "const" in schema:
        expected_const = schema["const"]
        if type(val) is not type(expected_const) or val != expected_const:
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"Invalid const value {val!r}; expected {expected_const!r}.",
                )
            )
            return _CtbNodeValidation(valid=False, sanitized=None)

    if "enum" in schema and isinstance(schema["enum"], (list, tuple)):
        enum_vals = schema["enum"]
        matched_enum = any(type(val) is type(ev) and val == ev for ev in enum_vals)
        if not matched_enum:
            str_cands = [ev for ev in enum_vals if type(ev) is str]
            hint = ctb_suggest_close_match(val, str_cands) if type(val) is str else None
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"Invalid enum value {val!r}; expected one of {enum_vals!r}.",
                    suggestion=hint,
                )
            )
            return _CtbNodeValidation(valid=False, sanitized=None)
        return _CtbNodeValidation(valid=True, sanitized=val)

    expected_type = schema.get("type")
    if isinstance(expected_type, (list, tuple)):
        type_list = [t for t in expected_type if type(t) is str]
        if type_list:
            sub_branches = [{**{k: v for k, v in schema.items() if k != "type"}, "type": t} for t in type_list]
            return _ctb_validate_any_of(val, sub_branches, ptr, ctx, existing_node, depth, issues)
        return _CtbNodeValidation(valid=True, sanitized=val)
    if expected_type is None:
        return _CtbNodeValidation(valid=True, sanitized=val)
    if expected_type == "null":
        if val is not None:
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"Expected null, got {type(val).__name__}.",
                )
            )
            return _CtbNodeValidation(valid=False, sanitized=None)
        return _CtbNodeValidation(valid=True, sanitized=None)
    if expected_type == "boolean":
        if type(val) is not bool:
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"Expected boolean, got {type(val).__name__}.",
                )
            )
            return _CtbNodeValidation(valid=False, sanitized=None)
        return _CtbNodeValidation(valid=True, sanitized=val)
    if expected_type == "integer":
        if type(val) is not int:
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"Expected integer, got {type(val).__name__}.",
                )
            )
            return _CtbNodeValidation(valid=False, sanitized=None)
        min_v = schema.get("minimum")
        max_v = schema.get("maximum")
        if (type(min_v) is int and val < min_v) or (type(max_v) is int and val > max_v):
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"Integer {val} out of allowed bounds [{min_v}, {max_v}].",
                )
            )
            return _CtbNodeValidation(valid=False, sanitized=None)
        return _CtbNodeValidation(valid=True, sanitized=val)
    if expected_type == "number":
        if type(val) not in (int, float) or not math.isfinite(float(val)):
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"Expected finite number, got {type(val).__name__}.",
                )
            )
            return _CtbNodeValidation(valid=False, sanitized=None)
        num_min = schema.get("minimum")
        num_max = schema.get("maximum")
        if (type(num_min) in (int, float) and val < num_min) or (type(num_max) in (int, float) and val > num_max):
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"Number {val} out of allowed bounds [{num_min}, {num_max}].",
                )
            )
            return _CtbNodeValidation(valid=False, sanitized=None)
        return _CtbNodeValidation(valid=True, sanitized=val)
    if expected_type == "string":
        if type(val) is not str:
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(ctx.strict),
                    source_label=ctx.source_label,
                    json_pointer=ptr,
                    message=f"Expected string, got {type(val).__name__}.",
                )
            )
            return _CtbNodeValidation(valid=False, sanitized=None)
        ok_str = _ctb_validate_string_constraints(val, schema, ptr, ctx, issues)
        return _CtbNodeValidation(valid=ok_str, sanitized=val if ok_str else None)
    if expected_type == "array":
        return _ctb_validate_array_node(val, schema, ptr, ctx, existing_node, depth, issues)
    if expected_type == "object":
        return _ctb_validate_object_node(val, schema, ptr, ctx, existing_node, depth, issues)
    return _CtbNodeValidation(valid=True, sanitized=val)


def _ctb_check_intra_donor_unique_list(
    items: list[JsonValue],
    ptr: str,
    source_label: str,
    strict: bool,
    issues: list[ValidationIssue],
) -> list[JsonValue]:
    """接收已驗串列 items、ptr、標籤、strict 與 issues -> 以唯一鍵偵測同來源內部重複項，遇重複追加診斷並剔除後序項（零鎖零 I/O） -> 回傳保序去重新串列且不拋錯。"""
    seen_ids: set[str] = set()
    kept: list[JsonValue] = []
    for idx, item in enumerate(items):
        uid = ctb_extract_unique_item_id(item)
        if uid in seen_ids:
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(strict),
                    source_label=source_label,
                    json_pointer=f"{ptr}/{idx}",
                    message=f"Duplicate unique item ({uid}) within the same donor contribution.",
                )
            )
            continue
        seen_ids.add(uid)
        kept.append(item)
    return kept


def ctb_schema_branch_matches_strict(
    val: JsonValue,
    branch: JsonObject,
    defs: JsonObject,
    *,
    yscb_root: Optional[HostPath] = None,
) -> bool:
    """接收 JsonValue、branch、defs 與可選 yscb_root -> 以獨立嚴格上下文執行純記憶體零副作用試探驗證（零鎖零 I/O） -> 節點有效且零診斷回傳 True，否則回傳 False 且不拋錯。"""
    ctx = _CtbSchemaEvalCtx(
        source_label="<branch_probe>",
        defs=defs,
        strict=True,
        point_strict_fields=True,
        is_project_override=False,
        yscb_root=yscb_root,
    )
    probe_issues: list[ValidationIssue] = []
    res = _ctb_validate_schema_value(
        val,
        branch,
        "",
        ctx,
        existing_node=None,
        depth=0,
        issues=probe_issues,
    )
    return res.valid and not probe_issues


def ctb_validate_donor_payload(
    *,
    source_label: str,
    target_module: ModuleId,
    raw_payload: object,
    bundle: Optional[ContributesSchemaBundle],
    strict: bool,
    is_project_override: bool = False,
    existing_merged: Optional[JsonObject] = None,
    installed_donor_ids: frozenset[str] = frozenset(),
    yscb_root: Optional[HostPath] = None,
) -> _CtbDonorValidation:
    """接收標籤、ModuleId 與不可信負載 -> 深拷貝驗純 JSON 物件，逐點評估並分流分桶覆寫與阻擋 core 保留 spaces（零鎖零 I/O） -> 回傳 _CtbDonorValidation 不拋錯。"""
    if not isinstance(raw_payload, Mapping):
        return _CtbDonorValidation(
            sanitized_points={},
            issues=(
                ValidationIssue(
                    severity=_ctb_issue_severity(strict),
                    source_label=source_label,
                    json_pointer="",
                    message=f"Contributes payload must be a JSON object, got {type(raw_payload).__name__}.",
                ),
            ),
        )
    try:
        cloned_payload = clone_strict_json_object(raw_payload, label=source_label)
    except (TypeError, ValueError) as exc:
        return _CtbDonorValidation(
            sanitized_points={},
            issues=(
                ValidationIssue(
                    severity=_ctb_issue_severity(strict),
                    source_label=source_label,
                    json_pointer="",
                    message=f"Malformed JSON object in '{source_label}': {safe_exception_summary(exc)}",
                ),
            ),
        )

    issues: list[ValidationIssue] = []
    sanitized_points: MutableJsonObject = {}
    donor_bucket_overrides: dict[str, dict[str, MutableJsonObject]] = {}

    if bundle is None:
        for key, val in cloned_payload.items():
            if key == "$schema" and type(val) is str:
                continue
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(strict),
                    source_label=source_label,
                    json_pointer=ctb_join_pointer("", key),
                    message=(
                        f"Unknown extension point '{key}': target module '{target_module.value}' "
                        "declares no extension points."
                    ),
                )
            )
        return _CtbDonorValidation(sanitized_points=sanitized_points, issues=tuple(issues), donor_bucket_overrides=donor_bucket_overrides)

    raw_props = bundle.points_schema.get("properties")
    points_props: Mapping[str, JsonValue] = raw_props if isinstance(raw_props, Mapping) else {}
    raw_defs = bundle.points_schema.get("$defs")
    defs_map: JsonObject = raw_defs if isinstance(raw_defs, Mapping) else {}
    known_names = [k for k in points_props.keys() if type(k) is str]

    for point_name, point_val in cloned_payload.items():
        if point_name == "$schema" and type(point_val) is str:
            continue
        point_ptr = ctb_join_pointer("", point_name)
        point_schema = points_props.get(point_name)
        if not isinstance(point_schema, Mapping):
            hint = ctb_suggest_close_match(point_name, known_names)
            issues.append(
                ValidationIssue(
                    severity=_ctb_issue_severity(strict),
                    source_label=source_label,
                    json_pointer=point_ptr,
                    message=f"Unknown extension point '{point_name}' for module '{target_module.value}'.",
                    suggestion=hint,
                )
            )
            continue

        strict_fields = point_schema.get("x-yscb-strict-fields") is not False
        is_bucket = (
            point_schema.get("x-yscb-bucket-by-donor") is True
            or point_schema.get("x-yscb-merge") == "bucket_by_donor"
        )
        existing_point_val: JsonValue = None
        if existing_merged is not None and point_name in existing_merged:
            if is_bucket:
                bucket_obj = existing_merged.get(point_name)
                if is_project_override and isinstance(bucket_obj, Mapping):
                    existing_point_val = bucket_obj.get("project")
            else:
                existing_point_val = existing_merged.get(point_name)

        eval_ctx = _CtbSchemaEvalCtx(
            source_label=source_label,
            defs=defs_map,
            strict=strict,
            point_strict_fields=strict_fields,
            is_project_override=is_project_override,
            yscb_root=yscb_root,
        )
        pre_issue_len = len(issues)
        # Why: config/<target>/contribute.json 採頂層同構格式，需辨識 <donor>/<subkey> 或已知模組鍵分流跨模組分桶覆寫，並阻擋覆寫 core 保留 spaces。
        if is_project_override and is_bucket and isinstance(point_val, Mapping):
            bucket_existing = (
                existing_merged.get(point_name)
                if (existing_merged is not None and isinstance(existing_merged.get(point_name), Mapping))
                else None
            )
            bucket_map: Mapping[str, JsonValue] = bucket_existing if isinstance(bucket_existing, Mapping) else {}
            forbid_core_donor = target_module.value == "core" and point_name == "spaces"
            excluded_donors = {"core", "project"} if forbid_core_donor else {"project"}
            eff_installed_donors = installed_donor_ids - excluded_donors
            known_donors = (
                frozenset(k for k in bucket_map.keys() if type(k) is str) | eff_installed_donors
            ) - excluded_donors
            deref_pt = ctb_deref_schema(point_schema, defs_map)
            raw_fixed_props = deref_pt.get("properties")
            fixed_props: frozenset[str] = (
                frozenset(k for k in raw_fixed_props.keys() if type(k) is str)
                if isinstance(raw_fixed_props, Mapping)
                else frozenset()
            )
            proj_own_entries: MutableJsonObject = {}
            donor_targeted_entries: dict[str, MutableJsonObject] = {}
            for raw_bk, raw_bv in point_val.items():
                if type(raw_bk) is not str:
                    continue
                if forbid_core_donor and (raw_bk == "core" or raw_bk.startswith("core/")):
                    issues.append(
                        ValidationIssue(
                            severity=ValidationSeverity.ERROR if strict else ValidationSeverity.WARNING,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(point_ptr, raw_bk),
                            message=f"Project override cannot define or override reserved 'core' space '{raw_bk}'.",
                        )
                    )
                    continue
                if "/" in raw_bk and not fixed_props and isinstance(raw_bv, Mapping):
                    d_part, sp_part = raw_bk.split("/", 1)
                    if d_part in known_donors and sp_part:
                        donor_targeted_entries.setdefault(d_part, {})[sp_part] = raw_bv
                        continue
                is_donor_override_obj = False
                if raw_bk in known_donors and isinstance(raw_bv, Mapping):
                    if not fixed_props or raw_bk not in fixed_props:
                        is_donor_override_obj = True
                    else:
                        prop_sc = raw_fixed_props.get(raw_bk) if isinstance(raw_fixed_props, Mapping) else None
                        deref_prop = ctb_deref_schema(prop_sc, defs_map) if isinstance(prop_sc, Mapping) else {}
                        prop_accepts_obj = (
                            deref_prop.get("type") == "object"
                            or "properties" in deref_prop
                            or "additionalProperties" in deref_prop
                        )
                        if not prop_accepts_obj:
                            is_donor_override_obj = bool(raw_bv) and all(
                                type(sk) is str and sk in fixed_props for sk in raw_bv.keys()
                            )
                        else:
                            has_sibling_own_prop = any(
                                type(ok) is str and ok != raw_bk and ok in fixed_props and ok not in known_donors
                                for ok in point_val.keys()
                            )
                            sub_props_raw = deref_prop.get("properties")
                            sub_props = (
                                frozenset(k for k in sub_props_raw.keys() if type(k) is str)
                                if isinstance(sub_props_raw, Mapping)
                                else frozenset()
                            )
                            matches_outer_props = bool(raw_bv) and all(
                                type(sk) is str and sk in fixed_props for sk in raw_bv.keys()
                            )
                            matches_inner_props = bool(raw_bv) and bool(sub_props) and all(
                                type(sk) is str and sk in sub_props for sk in raw_bv.keys()
                            )
                            if not has_sibling_own_prop and matches_outer_props and not matches_inner_props:
                                is_donor_override_obj = True
                if is_donor_override_obj and isinstance(raw_bv, Mapping):
                    sub_tgt = donor_targeted_entries.setdefault(raw_bk, {})
                    for sub_k, sub_v in raw_bv.items():
                        if type(sub_k) is str:
                            sub_tgt[sub_k] = sub_v
                else:
                    proj_own_entries[raw_bk] = raw_bv

            point_donor_san: dict[str, MutableJsonObject] = {}
            proj_own_san: Optional[MutableJsonObject] = None
            all_bucket_ok = True
            for tgt_donor, tgt_payload in donor_targeted_entries.items():
                d_res = _ctb_validate_schema_value(
                    tgt_payload,
                    point_schema,
                    ctb_join_pointer(point_ptr, tgt_donor),
                    eval_ctx,
                    existing_node=bucket_map.get(tgt_donor),
                    depth=0,
                    issues=issues,
                )
                if not d_res.valid:
                    all_bucket_ok = False
                elif isinstance(d_res.sanitized, Mapping):
                    point_donor_san[tgt_donor] = dict(d_res.sanitized)
            if proj_own_entries or not donor_targeted_entries:
                p_res = _ctb_validate_schema_value(
                    proj_own_entries,
                    point_schema,
                    point_ptr,
                    eval_ctx,
                    existing_node=existing_point_val,
                    depth=0,
                    issues=issues,
                )
                if not p_res.valid:
                    all_bucket_ok = False
                elif isinstance(p_res.sanitized, Mapping):
                    proj_own_san = dict(p_res.sanitized)
            if not all_bucket_ok:
                continue
            if strict and len(issues) > pre_issue_len:
                continue
            if point_donor_san:
                donor_bucket_overrides[point_name] = point_donor_san
            if proj_own_san is not None:
                sanitized_points[point_name] = proj_own_san
            continue

        res = _ctb_validate_schema_value(
            point_val,
            point_schema,
            point_ptr,
            eval_ctx,
            existing_node=existing_point_val,
            depth=0,
            issues=issues,
        )
        if not res.valid:
            continue
        san_val = res.sanitized
        if strict and len(issues) > pre_issue_len:
            continue
        sanitized_points[point_name] = san_val

    return _CtbDonorValidation(sanitized_points=sanitized_points, issues=tuple(issues), donor_bucket_overrides=donor_bucket_overrides)


def _ctb_extract_locale_placeholders(template: str) -> frozenset[str]:
    """接收語系模板字串 template -> 正則掃描跳過 {{ 與 }} 跳脫並無鎖萃取所有合法 {placeholder} 名稱（零 I/O） -> 回傳去重之 frozenset[str]，絕不拋錯。"""
    if "{" not in template:
        return frozenset()
    tokens: set[str] = set()
    for match in _CTB_LOCALE_TOKEN_RE.finditer(template):
        whole = match.group(0)
        if whole in ("{{", "}}"):
            continue
        tok = match.group(1)
        if tok:
            tokens.add(tok)
    return frozenset(tokens)


def _ctb_is_cross_module_noun_ref(token: str) -> bool:
    """接收佔位符 token -> 檢查冒號分隔之非空模組與鍵名，並以 ModuleId 驗證前綴合法性（零鎖零 I/O） -> 合法跨模組名詞參照回傳 True，否則回傳 False 且不拋錯。"""
    if ":" not in token:
        return False
    mod_part, key_part = token.split(":", 1)
    if not mod_part or not key_part.strip():
        return False
    try:
        ModuleId(mod_part)
        return True
    except ValueError:
        return False


def _ctb_load_contained_locale_json(
    module_root: HostPath,
    rel_raw: object,
    json_pointer: str,
    source_label: str,
    issues: list[ValidationIssue],
) -> Optional[MutableJsonObject]:
    """接收根路徑、不可信相對路徑、指標與 issues -> 攔截越界與符號連結，經圍欄與 O_NOFOLLOW 唯讀解析 JSON 物件（無鎖 I/O） -> 成功回傳字典，違規記 ERROR 回傳 None。"""
    if type(rel_raw) is not str or not rel_raw.strip():
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message="Locale file pointer must be a non-empty relative path string.",
            )
        )
        return None
    rel_clean = rel_raw.strip()
    if rel_clean.startswith(("/", "\\")) or ":" in rel_clean or "\x00" in rel_clean:
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Absolute or invalid locale file path rejected: {rel_raw!r}.",
            )
        )
        return None
    raw_segs = [seg for seg in re.split(r"[\\/]+", rel_clean) if seg]
    if not raw_segs or any(not is_valid_relative_segment(seg) for seg in raw_segs):
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Path traversal or unsafe segment rejected in locale path: {rel_raw!r}.",
            )
        )
        return None
    try:
        resolved_hp = resolve_contained_subpath(module_root, *raw_segs)
    except (OSError, ValueError, YscbError) as exc:
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Symlink or path escape rejected for locale file {rel_raw!r}: {safe_exception_summary(exc)}",
            )
        )
        return None

    target_str = str(resolved_hp)
    if is_symlink_or_reparse(target_str):
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Refusing symlinked locale file: {rel_raw!r}.",
            )
        )
        return None
    if not os.path.lexists(target_str):
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Locale file not found: {rel_raw!r}.",
            )
        )
        return None

    try:
        raw_bytes = read_nofollow_regular_bytes(target_str, max_bytes=MAX_JSON_FILE_BYTES)
    except OSError:
        raw_bytes = None
    if raw_bytes is None:
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Refusing non-regular, symlinked, or oversized locale file: {rel_raw!r}.",
            )
        )
        return None
    try:
        return strict_parse_json_object(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Invalid JSON object in locale file {rel_raw!r}: {safe_exception_summary(exc)}",
            )
        )
        return None


@dataclass(frozen=True, slots=True)
class _CtbDefKeyContract:
    """語系基準檔（definition）單一翻譯鍵契約載體，記錄佔位符集合與是否為顯式物件契約。採 frozen=True 不可變設計且 placeholders 為 frozenset[str]，僅於單次語系檢查內唯讀使用而無鎖需求。"""
    placeholders: frozenset[str]
    explicit_contract: bool


def _ctb_parse_definition_entries(
    def_obj: JsonObject,
    source_label: str,
    issues: list[ValidationIssue],
) -> dict[str, _CtbDefKeyContract]:
    """接收基準 JsonObject、標籤與 issues -> 解析字串簡寫或顯式契約（驗非空 description 與字串陣列 placeholders，零鎖零 I/O） -> 回傳契約字典，違規記 ERROR 不拋錯。"""
    contracts: dict[str, _CtbDefKeyContract] = {}
    for def_key, def_val in def_obj.items():
        if def_key == "$schema" and type(def_val) is str:
            continue
        key_ptr = ctb_join_pointer("/locales/definition", def_key)
        if type(def_val) is str:
            contracts[def_key] = _CtbDefKeyContract(
                placeholders=_ctb_extract_locale_placeholders(def_val),
                explicit_contract=False,
            )
            continue
        if isinstance(def_val, Mapping):
            has_desc = "description" in def_val
            has_phs = "placeholders" in def_val
            if not has_desc and not has_phs:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        source_label=source_label,
                        json_pointer=key_ptr,
                        message=(
                            f"Definition entry '{def_key}' must declare 'description' or 'placeholders'."
                        ),
                    )
                )
                continue
            if has_desc:
                raw_desc = def_val.get("description")
                if type(raw_desc) is not str or not raw_desc.strip():
                    issues.append(
                        ValidationIssue(
                            severity=ValidationSeverity.ERROR,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(key_ptr, "description"),
                            message=f"Definition entry '{def_key}' requires a non-empty string 'description'.",
                        )
                    )
            raw_phs = def_val.get("placeholders", [])
            if not isinstance(raw_phs, list) or any(type(p) is not str or not p.strip() for p in raw_phs):
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        source_label=source_label,
                        json_pointer=ctb_join_pointer(key_ptr, "placeholders"),
                        message=f"'placeholders' in definition entry '{def_key}' must be a list of non-empty strings.",
                    )
                )
                contracts[def_key] = _CtbDefKeyContract(placeholders=frozenset(), explicit_contract=True)
            else:
                contracts[def_key] = _CtbDefKeyContract(
                    placeholders=frozenset(p.strip() for p in raw_phs if type(p) is str),
                    explicit_contract=True,
                )
            continue
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=key_ptr,
                message=(
                    f"Definition value for '{def_key}' must be a baseline string or definition object, "
                    f"got {type(def_val).__name__}."
                ),
            )
        )
    return contracts


def validate_locale_bundle(
    donor_module: ModuleId,
    module_root: HostPath,
    locale_pointers: Mapping[str, str],
) -> tuple[ValidationIssue, ...]:
    """接收 ModuleId、HostPath 與語系指標映射 -> 防符號連結唯讀載入基準與各語系檔，驗孤兒鍵建議及扣除零參數名詞之佔位符一致性（無鎖唯讀 I/O） -> 回傳診斷元組，參數型別錯拋 ValueError。"""
    if not isinstance(donor_module, ModuleId):
        raise ValueError(f"validate_locale_bundle donor_module must be ModuleId, got {donor_module!r}")
    if not isinstance(module_root, HostPath):
        raise ValueError(f"validate_locale_bundle module_root must be HostPath, got {module_root!r}")
    if not isinstance(locale_pointers, Mapping):
        raise ValueError("validate_locale_bundle locale_pointers must be a Mapping.")

    source_label = f"module:{donor_module.value}/locales"
    issues: list[ValidationIssue] = []

    root_str = str(module_root)
    if has_symlink_raw_path(root_str) or not os.path.isdir(root_str):
        return (
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer="/locales",
                message=f"Module root directory is missing or traverses a symlink: '{module_root}'.",
            ),
        )

    if "definition" not in locale_pointers:
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer="/locales/definition",
                message="Missing required 'definition' baseline locale file pointer.",
            )
        )
        for lang_key, lang_rel in locale_pointers.items():
            if type(lang_key) is str:
                _ctb_load_contained_locale_json(
                    module_root,
                    lang_rel,
                    ctb_join_pointer("/locales", lang_key),
                    source_label,
                    issues,
                )
        return tuple(issues)

    def_obj = _ctb_load_contained_locale_json(
        module_root,
        locale_pointers["definition"],
        "/locales/definition",
        source_label,
        issues,
    )
    if def_obj is None:
        for lang_key, lang_rel in locale_pointers.items():
            if lang_key != "definition" and type(lang_key) is str:
                _ctb_load_contained_locale_json(
                    module_root,
                    lang_rel,
                    ctb_join_pointer("/locales", lang_key),
                    source_label,
                    issues,
                )
        return tuple(issues)

    contracts = _ctb_parse_definition_entries(def_obj, source_label, issues)
    defined_keys = sorted(contracts.keys())
    # Why: 隱式字串基準允許各語系自由決定是否展開同模組零參數名詞或跨模組 {mod:key} 參照，比對佔位符前須先扣除以免誤報不一致。
    zero_arg_nouns = frozenset(k for k, spec in contracts.items() if not spec.placeholders)

    for raw_lang_id, raw_lang_rel in locale_pointers.items():
        if type(raw_lang_id) is not str or not raw_lang_id.strip():
            issues.append(
                ValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    source_label=source_label,
                    json_pointer="/locales",
                    message=f"Locale language identifier must be a non-empty string, got {raw_lang_id!r}.",
                )
            )
            continue
        if raw_lang_id == "definition":
            continue
        lang_ptr = ctb_join_pointer("/locales", raw_lang_id)
        lang_obj = _ctb_load_contained_locale_json(
            module_root, raw_lang_rel, lang_ptr, source_label, issues
        )
        if lang_obj is None:
            continue

        for t_key, t_val in lang_obj.items():
            if t_key == "$schema" and type(t_val) is str:
                continue
            entry_ptr = ctb_join_pointer(lang_ptr, t_key)
            if t_key not in contracts:
                hint = ctb_suggest_close_match(t_key, defined_keys)
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        source_label=source_label,
                        json_pointer=entry_ptr,
                        message=f"Orphan locale key '{t_key}' in '{raw_lang_id}' is not defined in 'definition'.",
                        suggestion=hint,
                    )
                )
                continue
            if type(t_val) is not str:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        source_label=source_label,
                        json_pointer=entry_ptr,
                        message=f"Locale entry '{t_key}' in '{raw_lang_id}' must be a string, got {type(t_val).__name__}.",
                    )
                )
                continue

            contract = contracts[t_key]
            actual_raw = _ctb_extract_locale_placeholders(t_val)
            expected_eff = (
                contract.placeholders
                if contract.explicit_contract
                else frozenset(
                    p
                    for p in contract.placeholders
                    if p not in zero_arg_nouns and not _ctb_is_cross_module_noun_ref(p)
                )
            )
            actual_eff = frozenset(
                p
                for p in actual_raw
                if p in expected_eff or (p not in zero_arg_nouns and not _ctb_is_cross_module_noun_ref(p))
            )
            missing = sorted(expected_eff - actual_eff)
            extra = sorted(actual_eff - expected_eff)
            if missing or extra:
                details: list[str] = []
                if missing:
                    details.append(f"missing {missing}")
                if extra:
                    details.append(f"undeclared {extra}")
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        source_label=source_label,
                        json_pointer=entry_ptr,
                        message=(
                            f"Placeholder mismatch for '{t_key}' in '{raw_lang_id}': {'; '.join(details)}."
                        ),
                    )
                )

    return tuple(issues)
