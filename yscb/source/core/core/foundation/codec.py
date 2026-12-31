"""純標準庫強型別雙向編解碼器、型別註記反射解析與 JSON Schema Draft 2020-12 導出模組。

【職責邊界】
- 負責：提供零外部依賴之 `DataclassCodec`（執行不可變 `@dataclass`、純量、標準容器、`Enum`、`Literal`、`Union` 與 `core.foundation.primitives` 全系列值物件之間的嚴格雙向 JSON 值轉換與正規化雜湊）、敏感組態欄位描述器 `secret_field`、跨 MRO／外層巢狀類別／函式閉包之初始化欄位型別解析 `resolve_dataclass_init_hints`、映射器首個 `Sequence[TPayload]` 元素型別推導 `infer_sequence_element_dataclass`，以及標準 JSON Schema Draft 2020-12 導出器 `SchemaExporter`。
- 不負責：原始 JSON 字串或檔案位元組流之語法解析與磁碟 I/O（由 `primitives.strict_parse_json_object` 或上層傳輸層負責）、日誌與 CLI 參數之執行期字串遮罩脫敏（由 `profiler.redact_sensitive_value` 與 `redact_cli_args` 負責），以及任意自訂 Python 類別序列化。

【信任等級】
- 不可信輸入防禦入口：`DataclassCodec.decode` 與 `DataclassCodec.decode_envelope` 直接承接外部不可信 JSON／`Mapping` 結構，強制執行 Schema 合法性預檢、巢狀深度上限、`bool` 與 `int` 嚴格分離、`int64` 溢位邊界、有限浮點數、合法 UTF-8 字串、Canonical Base64、未知欄位拒絕與重複鍵碰撞攔截；`DataclassCodec.encode*` 與 `canonical_hash` 對執行期物件執行深度上限與循環參照偵測；`SchemaExporter.export` 對機密欄位隱匿非空預設值。
- 受信任內部區：`_CodecMetadataCache` 與所有私有 `_validate_*`、`_decode_*`、`_encode_*`、`_export_*` 輔助函式均假設呼叫端已由公開入口建立執行緒區域備忘錄並完成前置檢查。

【並發與重入不變量】
- 全域快取併發安全：`_CodecMetadataCache` 以 `_INIT_LOCK` 雙重檢查鎖保證單例初始化，並以 `RLock` 保護所有 `WeakKeyDictionary`／`WeakSet` 快取表；凡涉及 `.<locals>.`、依賴外部 `localns` 之 `ForwardRef` 或自參照循環之 dataclass 一律禁止寫入全域快取。
- 同執行緒重入與循環隔離：單次呼叫暫態快取存放於 `threading.local` 子類別 `_ActiveCodecMemo`，由最外層入口於 `finally` 歸零；執行期循環參照由單次呼叫獨立持有之 `active_ids` 配合 `try...finally` 追蹤與釋放。
"""

from __future__ import annotations

import base64
import binascii
import collections.abc as cabc
import dataclasses
from dataclasses import dataclass
from enum import Enum
import functools
import inspect
import hashlib
import json
import math
import operator
import re
import sys
import threading
import types
import typing
from types import UnionType
from typing import (
    Annotated,
    Callable,
    ClassVar,
    Final,
    ForwardRef,
    Literal,
    Mapping,
    Optional,
    Sequence,
    Tuple,
    TypeVar,
    Union,
    cast,
    get_args,
    get_origin,
    get_type_hints,
    overload,
)
import weakref

if sys.version_info >= (3, 14):
    import annotationlib

from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary
from core.foundation.primitives import (
    INT64_MAX,
    INT64_MIN,
    IS_WINDOWS,
    MAX_USER_JSON_DEPTH,
    SCALAR_VO_TYPES,
    TYPE_ALIAS_TYPES,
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
    _TrustedCanonicalHostPath,
    _validate_and_canonicalize_host_path_str,
    clone_strict_json_object,
    require_pure_bool,
    require_pure_str,
)

T = TypeVar("T")
SECRET_FIELD_METADATA_KEY: Final[str] = "yscb_secret"


# 機密欄位元資料標記描述器與編解碼執行緒局部／全域弱引用快取底座
def secret_field(
    *,
    default: object = dataclasses.MISSING,
    default_factory: object = dataclasses.MISSING,
    init: bool = True,
    repr: bool = False,
    compare: bool = True,
    metadata: Optional[Mapping[str, object]] = None,
) -> object:
    """輸入前提：`default` 與 `default_factory` 不可同時指定，`init`、`repr`、`compare` 必須為純 `bool`，`metadata` 為 `None` 或鍵為非空純 `str` 之 `Mapping`。核心轉換／檢查：複製 `metadata` 並強制寫入 `SECRET_FIELD_METADATA_KEY: True`，委派 `dataclasses.field` 建立欄位描述器（預設 `repr=False` 防洩漏）。回傳保證與拋錯條件：回傳帶機密元資料之 `Field`；違反前提時拋出 `ValueError` 或 `TypeError`。"""
    require_pure_bool(init, "secret_field.init")
    require_pure_bool(repr, "secret_field.repr")
    require_pure_bool(compare, "secret_field.compare")
    if default is not dataclasses.MISSING and default_factory is not dataclasses.MISSING:
        raise ValueError("cannot specify both default and default_factory")
    if default_factory is not dataclasses.MISSING and not callable(default_factory):
        raise ValueError("secret_field.default_factory must be callable")
    merged_meta: dict[str, object] = {}
    if metadata is not None:
        if not isinstance(metadata, Mapping):
            raise ValueError("secret_field.metadata must be a Mapping or None")
        for mk, mv in metadata.items():
            require_pure_str(mk, "secret_field.metadata key", non_empty=True)
            merged_meta[mk] = mv
    merged_meta[SECRET_FIELD_METADATA_KEY] = True
    if default_factory is not dataclasses.MISSING:
        return dataclasses.field(
            default_factory=cast(Callable[[], object], default_factory),
            init=init,
            repr=repr,
            compare=compare,
            metadata=merged_meta,
        )
    if default is not dataclasses.MISSING:
        return dataclasses.field(
            default=default,
            init=init,
            repr=repr,
            compare=compare,
            metadata=merged_meta,
        )
    return dataclasses.field(
        init=init,
        repr=repr,
        compare=compare,
        metadata=merged_meta,
    )
_JSON_SCHEMA_DRAFT_URI: Final[str] = "https://json-schema.org/draft/2020-12/schema"
_CANONICAL_INT_KEY_RE: Final[re.Pattern[str]] = re.compile(r"(?:0|-?[1-9][0-9]*)")
_MAX_CODEC_DEPTH: Final[int] = MAX_USER_JSON_DEPTH
_ENVELOPE_DEPTH_HEADROOM: Final[int] = 6
_STR_PARSE_ONLY_VO_TYPES: Final[frozenset[type[object]]] = frozenset(
    {SemVer4, VersionConstraint, SemanticUri, SpaceId, SpacePath}
)
_STR_INIT_VO_TYPES: Final[frozenset[type[object]]] = frozenset(
    {ModuleId, TaskId, EventId, HostPath, EnvHash}
)
_STR_VO_TYPES: Final[frozenset[type[object]]] = _STR_PARSE_ONLY_VO_TYPES | _STR_INIT_VO_TYPES
_SCALAR_VO_TYPES: Final[frozenset[type[object]]] = SCALAR_VO_TYPES
_SCALAR_MAP_KEY_TYPES: Final[frozenset[type[object]]] = frozenset({bool, int, *_SCALAR_VO_TYPES})
_SUPPORTED_SCALAR_CLASSES: Final[tuple[type[object], ...]] = (
    bool,
    int,
    float,
    str,
    bytes,
    ModuleId,
    TaskId,
    EventId,
    HostPath,
    SemVer4,
    VersionConstraint,
    SemanticUri,
    SpaceId,
    SpacePath,
    SnapshotGen,
    EnvHash,
)
_UNPARAM_SCHEMA_FORMS: Final[tuple[object, ...]] = (
    JsonValue,
    JsonObject,
    MutableJsonObject,
    type(None),
    dict,
    cabc.Mapping,
    Mapping,
    list,
    cabc.Sequence,
    Sequence,
    tuple,
    Tuple,
    frozenset,
)

FieldGetter = tuple[str, Callable[[object], object]]
DcMeta = tuple[tuple[tuple[str, bool], ...], dict[str, object], frozenset[str]]


class _UnresolvedLocalHintError(Exception):
    """模組內部專用暫態控制流例外，於解析 PEP 563 延遲字串型別註記遭遇無法解析之區域閉包或名稱時拋出。Post-init Invariants：僅於 `codec.py` 內部捕獲並轉譯為 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)` 或布林降級訊號，絕不直接逃逸至公開呼叫端。"""


class _ActiveCodecMemo(threading.local):
    """繼承自 `threading.local` 之每執行緒單次頂層操作暫態備忘錄，供遞迴或區域型別共享已解析 `DcMeta` 與已驗證 Schema 集合。Post-init Invariants：首次存取時 `dc_meta = None` 且 `valid_schemas = None`，僅在頂層入口執行期間設為臨時容器並由最外層 `finally` 重設回 `None`。"""

    def __init__(self) -> None:
        """輸入前提：由 `threading.local` 於各執行緒首次存取時自動觸發。核心轉換：將當前執行緒專屬之 `self.dc_meta`、`self.valid_schemas`、`self.dc_getters`、`self.valid_encode_dcs` 與 `self.dc_plans` 初始化為 `None`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        self.dc_meta: Optional[dict[type[object], DcMeta]] = None
        self.valid_schemas: Optional[set[object]] = None
        self.dc_getters: Optional[dict[type[object], tuple[FieldGetter, ...]]] = None
        self.valid_encode_dcs: Optional[set[type[object]]] = None
        self.dc_plans: Optional[dict[type[object], _DcCodecPlan]] = None
        self.parent_realpath_memo: Optional[dict[str, str]] = None


@dataclass(frozen=True, slots=True)
class _DcFieldPlan:
    """預編譯非泛型 @dataclass 單一欄位之快速編解碼計畫；避免熱迴圈重複反射與字串拼接。"""

    name: str
    is_required: bool
    getter: Callable[[object], object]
    raw_type: object
    kind: int
    aux_type: Optional[type[object]] = None
    union_dcs: Optional[frozenset[type[object]]] = None
    union_tag_field: str = ""
    union_tag_map: Optional[Mapping[tuple[type[object], object], type[object]]] = None


@dataclass(frozen=True, slots=True)
class _DcCodecPlan:
    """預編譯非泛型 @dataclass 全欄位快速編解碼計畫。"""

    fields: tuple[_DcFieldPlan, ...]
    known: frozenset[str]


_FP_GENERIC: Final[int] = 0
_FP_STR: Final[int] = 1
_FP_INT: Final[int] = 2
_FP_BOOL: Final[int] = 3
_FP_FLOAT: Final[int] = 4
_FP_OPT_STR: Final[int] = 5
_FP_OPT_INT: Final[int] = 6
_FP_TUPLE_STR: Final[int] = 7
_FP_DC: Final[int] = 8
_FP_OPT_DC: Final[int] = 9
_FP_UNION_DC: Final[int] = 10
_FP_OPT_UNION_DC: Final[int] = 11
_FP_TUPLE_DC: Final[int] = 12
_FP_STR_VO: Final[int] = 13


class _CodecMetadataCache:
    """行程級執行緒安全弱引用元資料快取單例，集中儲存可快取 `@dataclass` 之屬性讀取器、`DcMeta`、`Enum` 對照表、已驗證靜態型別與負載推導結果。Post-init Invariants：所有 `WeakKeyDictionary`／`WeakSet` 之讀寫皆須在持有 `self.lock` (`RLock`) 下進行，且絕不快取含 `.<locals>.` 或循環參照之類別。"""

    _INSTANCE: ClassVar[Optional[_CodecMetadataCache]] = None
    _INIT_LOCK: ClassVar[threading.Lock] = threading.Lock()

    @classmethod
    def instance(cls) -> _CodecMetadataCache:
        """輸入前提：無參數類別方法。核心轉換：先無鎖快篩讀取 `cls._INSTANCE`，未初始化時獲取 `cls._INIT_LOCK` 執行雙重檢查建立單例。回傳保證與拋錯條件：回傳行程內唯一 `_CodecMetadataCache` 實例，不拋出例外。"""
        inst = cls._INSTANCE
        if inst is not None:
            return inst
        with cls._INIT_LOCK:
            if cls._INSTANCE is None:
                cls._INSTANCE = cls()
            return cls._INSTANCE

    def __init__(self) -> None:
        """輸入前提：由 `_CodecMetadataCache.instance` 首次初始化時呼叫。核心轉換：建立 `self.active`、`self.lock` (`RLock`) 及五組空弱引用快取表。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        self.active = _ActiveCodecMemo()
        self.lock = threading.RLock()
        self.dc_getters: weakref.WeakKeyDictionary[type[object], tuple[FieldGetter, ...]] = weakref.WeakKeyDictionary()
        self.dc_meta: weakref.WeakKeyDictionary[type[object], DcMeta] = weakref.WeakKeyDictionary()
        self.dc_plans: weakref.WeakKeyDictionary[type[object], _DcCodecPlan] = weakref.WeakKeyDictionary()
        self.enum_tables: weakref.WeakKeyDictionary[type[Enum], tuple[tuple[JsonValue, str], ...]] = weakref.WeakKeyDictionary()
        self.valid_type_schemas: weakref.WeakSet[type[object]] = weakref.WeakSet()
        self.valid_encode_dcs: weakref.WeakSet[type[object]] = weakref.WeakSet()
        self.callable_payloads: weakref.WeakKeyDictionary[object, tuple[bool, Optional[object]]] = weakref.WeakKeyDictionary()


# 基礎純量邊界檢查、Annotated 解包與嚴格 JSON 結構正規化輔助原語
def _is_untyped_wildcard(tp: object) -> bool:
    """輸入前提：`tp` 為任意型別標記物件。核心轉換／檢查：以 `tp is object` 檢查是否為顯式無約束萬用根型別 `object`。回傳保證與拋錯條件：僅當 `tp` 為內建 `object` 時回傳 `True`，其餘（含 `typing.Any`）皆回傳 `False`；不拋出例外。"""
    return tp is object


def _is_forbidden_any_type(tp: object) -> bool:
    """輸入前提：`tp` 為任意型別註記或 `ForwardRef`。核心轉換／檢查：檢查是否為 `typing.Any` 或指向 `"Any"` 之 `ForwardRef`。回傳保證與拋錯條件：代表禁用 `Any` 時回傳 `True`，否則回傳 `False`；不拋出例外。"""
    return repr(tp) == "typing.Any" or (isinstance(tp, ForwardRef) and tp.__forward_arg__ == "Any")


def _assert_int64_range(val: int, *, path: str) -> int:
    """輸入前提：`val` 為純 `int`，`path` 為錯誤定位 JSON 路徑字串。核心轉換／檢查：驗證 `INT64_MIN <= val <= INT64_MAX`。回傳保證與拋錯條件：通過時原樣回傳 `val`；越界時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if val < INT64_MIN or val > INT64_MAX:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Integer out of int64 range at {path}")
    return val


def _check_finite_float(val: float, *, path: str) -> float:
    """輸入前提：`val` 為 `float`，`path` 為錯誤定位 JSON 路徑字串。核心轉換／檢查：以 `math.isfinite(val)` 攔截 `NaN` 與正負 `Infinity`。回傳保證與拋錯條件：通過時原樣回傳 `val`；非有限值時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if not math.isfinite(val):
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Non-finite float at {path}")
    return val


def _check_str_valid_utf8(s: str, *, path: str) -> str:
    """輸入前提：`s` 為 `str`，`path` 為錯誤定位 JSON 路徑字串。核心轉換／檢查：ASCII 字串直接通過，非 ASCII 執行 `s.encode("utf-8")` 攔截孤立 UTF-16 Surrogate 字元。回傳保證與拋錯條件：通過時原樣回傳 `s`；失敗時鏈式拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if s.isascii():
        return s
    try:
        s.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid UTF-8 surrogate string at {path}: {safe_exception_summary(exc)}") from exc
    return s


def _unwrap_annotated(tp: object) -> object:
    """輸入前提：`tp` 為任意型別標記（可含多層 `typing.Annotated`）。核心轉換：迴圈剝離所有外層 `Annotated` 取出底層核心型別 `args[0]`。回傳保證與拋錯條件：回傳底層核心型別物件，不拋出例外。"""
    cur = tp
    while get_origin(cur) is Annotated:
        args = get_args(cur)
        if not args:
            break
        cur = args[0]
    return cur


def _is_explicit_empty_tuple_type(tp: object) -> bool:
    """輸入前提：`tp` 為任意型別標記。核心轉換／檢查：剝離 `Annotated` 並排除裸 `tuple` 後，判定是否為顯式空元組 `tuple[()]`。回傳保證與拋錯條件：僅於 `tuple[()]` 時回傳 `True`，否則回傳 `False`；不拋出例外。"""
    unwrapped = _unwrap_annotated(tp)
    if unwrapped is tuple or unwrapped == Tuple:
        return False
    return get_origin(unwrapped) is tuple and get_args(unwrapped) in ((), ((),))


def _first_match(candidates: tuple[object, ...], fn: Callable[[object], T], err_msg: str) -> T:
    """輸入前提：`candidates` 為依宣告順序排列之候選型別分支元組，`fn` 為單分支轉換函式，`err_msg` 為全失敗錯誤訊息。核心轉換：依序呼叫 `fn(cand)`，捕獲 `YscbError` 則嘗試下一分支，首個成功即短路返回。回傳保證與拋錯條件：回傳首個成功結果；全失敗時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    for cand in candidates:
        try:
            return fn(cand)
        except YscbError:
            pass
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, err_msg)


def _decode_str_vo_instance(tp: type[object], raw_str: str) -> object:
    """輸入前提：`tp` 為 `_STR_VO_TYPES` 字串值物件類別，`raw_str` 為合法 UTF-8 純 `str`。核心轉換：對僅提供工廠解析器之類別呼叫 `.parse(raw_str)`，其餘直接呼叫 `tp(raw_str)`。回傳保證與拋錯條件：回傳對應不可變值物件實例；格式不合法時由底層拋出 `ValueError`、`TypeError` 或 `YscbError`。"""
    if tp is SemVer4:
        return SemVer4.parse(raw_str)
    if tp is VersionConstraint:
        return VersionConstraint.parse(raw_str)
    if tp is SemanticUri:
        return SemanticUri.parse(raw_str)
    if tp is SpaceId:
        return SpaceId.parse(raw_str)
    if tp is SpacePath:
        return SpacePath.parse(raw_str)
    if tp is HostPath and not IS_WINDOWS:
        memo = _CodecMetadataCache.instance().active.parent_realpath_memo
        if memo is not None:
            _resolved, norm_key = _validate_and_canonicalize_host_path_str(raw_str, parent_realpath_memo=memo)
            return HostPath(_TrustedCanonicalHostPath(norm_key))
    return tp(raw_str)


def _strict_json(
    raw: object, *, as_wire: bool, path: str, depth: int, max_depth: int, active_ids: Optional[set[int]] = None
) -> JsonValue:
    """輸入前提：`raw` 為待驗證與正規化物件，`as_wire` 指定序列轉 `list` 或 `tuple`，`depth`/`max_depth` 控制深度，`active_ids` 追蹤活躍容器。核心轉換／檢查：驗證深度、精確分派純量與容器（攔截未編碼 `Enum`），並對容器執行防環遞迴深拷貝。回傳保證與拋錯條件：回傳嚴格 JSON 子集副本；違規時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if depth > max_depth:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Maximum nesting depth exceeded at {path}")
    t = type(raw)
    if t is str:
        return raw if raw.isascii() else _check_str_valid_utf8(raw, path=path)
    if raw is None or t is bool:
        return raw
    if t is int:
        if raw < INT64_MIN or raw > INT64_MAX:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Integer out of int64 range at {path}")
        return raw
    if t is float:
        if not math.isfinite(raw):
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Non-finite float at {path}")
        return raw
    if t is dict:
        obj_id = id(raw)
        if active_ids is not None:
            if obj_id in active_ids:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Circular reference detected at {path}")
            active_ids.add(obj_id)
        try:
            next_d = depth + 1
            out: MutableJsonObject = {}
            for k, v in raw.items():
                if type(k) is not str:
                    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected plain string key at {path}")
                if not k.isascii():
                    _check_str_valid_utf8(k, path=path)
                out[k] = _strict_json(v, as_wire=as_wire, path=f"{path}.{k}", depth=next_d, max_depth=max_depth, active_ids=active_ids)
            return out
        finally:
            if active_ids is not None:
                active_ids.remove(obj_id)
    if t is list or t is tuple:
        obj_id = id(raw)
        if active_ids is not None:
            if obj_id in active_ids:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Circular reference detected at {path}")
            active_ids.add(obj_id)
        try:
            next_d = depth + 1
            seq = [
                _strict_json(x, as_wire=as_wire, path=f"{path}[{i}]", depth=next_d, max_depth=max_depth, active_ids=active_ids)
                for i, x in enumerate(raw)
            ]
            return seq if as_wire else tuple(seq)
        finally:
            if active_ids is not None:
                active_ids.remove(obj_id)
    if isinstance(raw, Enum):
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unencoded Enum {t.__name__} forbidden at {path}")
    if isinstance(raw, (list, tuple, cabc.Mapping)):
        obj_id = id(raw)
        if active_ids is not None:
            if obj_id in active_ids:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Circular reference detected at {path}")
            active_ids.add(obj_id)
        try:
            if isinstance(raw, (list, tuple)):
                next_d = depth + 1
                seq = [
                    _strict_json(x, as_wire=as_wire, path=f"{path}[{i}]", depth=next_d, max_depth=max_depth, active_ids=active_ids)
                    for i, x in enumerate(raw)
                ]
                return seq if as_wire else tuple(seq)
            return _strict_json_object(raw, as_wire=as_wire, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids)
        finally:
            if active_ids is not None:
                active_ids.remove(obj_id)
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid JSON value of type {t.__name__} at {path}")


def _strict_json_object(
    raw: object, *, as_wire: bool, path: str, depth: int, max_depth: int, active_ids: Optional[set[int]] = None
) -> MutableJsonObject:
    """輸入前提：`raw` 預期為 `Mapping`，其餘參數同 `_strict_json`。核心轉換／檢查：驗證深度與 `Mapping` 型別，確認所有鍵為合法 UTF-8 純 `str` 並遞迴轉換子值為新字典。回傳保證與拋錯條件：回傳全新 `MutableJsonObject`；違規時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if depth > max_depth:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Maximum nesting depth exceeded at {path}")
    if type(raw) is not dict and not isinstance(raw, cabc.Mapping):
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected JSON object at {path}")
    next_d = depth + 1
    out: MutableJsonObject = {}
    for k, v in raw.items():
        if type(k) is not str:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected plain string key at {path}")
        if not k.isascii():
            _check_str_valid_utf8(k, path=path)
        out[k] = _strict_json(v, as_wire=as_wire, path=f"{path}.{k}", depth=next_d, max_depth=max_depth, active_ids=active_ids)
    return out


def _generic_type_params(cls: type[object]) -> tuple[object, ...]:
    """輸入前提：`cls` 為任意類別物件。核心轉換：安全讀取 `cls.__parameters__` 並確認為 `tuple`。回傳保證與拋錯條件：具備泛型參數時回傳該元組，否則回傳 `()`；不拋出例外。"""
    try:
        params = cls.__parameters__
    except AttributeError:
        return ()
    return params if isinstance(params, tuple) else ()


def _rebuild_resolved_generic(orig: object, resolved_args: tuple[object, ...], fallback: object) -> object:
    """輸入前提：`orig` 為泛型原點，`resolved_args` 為已解析參數元組，`fallback` 為退回原值。核心轉換：針對 `Union`／`UnionType` 或一般泛型原點重組具體化泛型別名。回傳保證與拋錯條件：回傳重組後型別，不支援索引時回傳 `fallback`；不拋出例外。"""
    if orig in (Union, UnionType):
        if len(resolved_args) == 1:
            return resolved_args[0]
        try:
            return functools.reduce(operator.or_, resolved_args)
        except TypeError:
            return Union[resolved_args]
    try:
        return operator.getitem(orig, resolved_args[0] if len(resolved_args) == 1 else resolved_args)
    except TypeError:
        return fallback


def _substitute_typevars(tp: object, tv_map: Mapping[object, object]) -> object:
    """輸入前提：`tp` 為待替換型別標記，`tv_map` 為 `TypeVar -> 具體型別` 映射表。核心轉換：剝離 `Annotated`，查表替換 `TypeVar` 或遞迴替換複合泛型子參數後重組。回傳保證與拋錯條件：回傳完成代換後之型別標記，不拋出例外。"""
    tp = _unwrap_annotated(tp)
    if isinstance(tp, TypeVar):
        return tv_map.get(tp, tp)
    if _is_explicit_empty_tuple_type(tp):
        return tuple[()]
    origin, args = get_origin(tp), get_args(tp)
    if origin is None or origin is Literal or not args:
        return tp
    return _rebuild_resolved_generic(origin, tuple(_substitute_typevars(a, tv_map) for a in args), tp)


def _try_mark_seen(seen: set[object], key: object) -> bool:
    """輸入前提：`seen` 為單次型別圖走訪集合，`key` 為任意型別節點。核心轉換：將 `key` 加入 `seen`（不可雜湊時自動退回 `("unhashable", id(key))`）。回傳保證與拋錯條件：首次拜訪回傳 `True`，已拜訪回傳 `False`；不拋出例外。"""
    try:
        if key in seen:
            return False
        seen.add(key)
        return True
    except TypeError:
        fallback = ("unhashable", id(key))
        if fallback in seen:
            return False
        seen.add(fallback)
        return True


def _is_dataclass_or_generic_dc(tp: object) -> bool:
    """輸入前提：`tp` 為任意型別標記。核心轉換／檢查：剝離 `Annotated`、排除純量值物件 `_SCALAR_VO_TYPES`，判定本身或其泛型原點是否為 `@dataclass`。回傳保證與拋錯條件：為一般或泛型 `@dataclass` 時回傳 `True`，否則回傳 `False`；不拋出例外。"""
    tp = _unwrap_annotated(tp)
    if tp in _SCALAR_VO_TYPES:
        return False
    orig = get_origin(tp)
    return (isinstance(tp, type) and dataclasses.is_dataclass(tp)) or (
        isinstance(orig, type) and orig not in _SCALAR_VO_TYPES and dataclasses.is_dataclass(orig)
    )


# 跨 MRO、外層巢狀類別與函式閉包之 PEP 563 延遲型別註記反射解析引擎
def _copy_fn_closure_cells(fn_obj: types.FunctionType, out: dict[str, object]) -> None:
    """輸入前提：`fn_obj` 為 `FunctionType`，`out` 為命名空間收集字典。核心轉換：配對走訪 `co_freevars` 與 `__closure__`，將非空 cell 值寫入 `out`。回傳保證與拋錯條件：原地擴充 `out` 並回傳 `None`，不拋出例外。"""
    for var_name, cell in zip(fn_obj.__code__.co_freevars, fn_obj.__closure__ or ()):
        try:
            out[var_name] = cell.cell_contents
        except ValueError:
            continue


def _populate_module_and_outer_classes(mod: types.ModuleType, qualname: str, out: dict[str, object]) -> None:
    """輸入前提：`mod` 為模組物件，`qualname` 為限定名稱，`out` 為命名空間字典。核心轉換：補入模組非雙底線全域符號，並沿 `qualname` 外層巢狀類別（遇 `<locals>` 停止）補入外層類別及其公開屬性。回傳保證與拋錯條件：原地更新 `out` 並回傳 `None`，不拋出例外。"""
    for k, v in mod.__dict__.items():
        if not k.startswith("__") and k not in out:
            out[k] = v
    cur_ns: Mapping[str, object] = mod.__dict__
    for part in qualname.split(".")[:-1]:
        if part == "<locals>":
            break
        nxt = cur_ns.get(part)
        if not isinstance(nxt, type):
            break
        out.update({ck: cv for ck, cv in nxt.__dict__.items() if not ck.startswith("__")})
        out[part] = nxt
        cur_ns = nxt.__dict__


def _populate_single_mro_base(base: type[object], out: dict[str, object]) -> None:
    """輸入前提：`base` 為 MRO 單一基底類別，`out` 為命名空間字典。核心轉換：將 `base` 之泛型 `__parameters__`、`__orig_bases__` 具體型別名與方法閉包變數補入 `out`。回傳保證與拋錯條件：原地擴充 `out` 並回傳 `None`，不拋出例外。"""
    raw_params = base.__dict__.get("__parameters__", ())
    for p_var in (raw_params if isinstance(raw_params, tuple) else ()):
        if isinstance(p_var, TypeVar) and p_var.__name__ not in out:
            out[p_var.__name__] = p_var
    raw_bases = base.__dict__.get("__orig_bases__", ())
    for orig_b in (raw_bases if isinstance(raw_bases, tuple) else ()):
        for b_arg in get_args(orig_b):
            if isinstance(b_arg, type) and b_arg.__name__ not in out:
                out[b_arg.__name__] = b_arg
    for member in base.__dict__.values():
        raw_fn = member.__func__ if isinstance(member, (staticmethod, classmethod)) else member
        if isinstance(raw_fn, types.FunctionType):
            _copy_fn_closure_cells(raw_fn, out)


def _populate_qualname_and_closure_ns(mod_name: str, qualname: str, cls_or_fn: object, out: dict[str, object]) -> None:
    """輸入前提：`mod_name`、`qualname`、`cls_or_fn` 為目標類別或函式資訊，`out` 為命名空間字典。核心轉換：載入所屬模組與外層類別符號，並依 `type`（走訪 MRO）或 `FunctionType`（合併 `__globals__` 與閉包）建構完整解析命名空間。回傳保證與拋錯條件：原地更新 `out` 並回傳 `None`，不拋出例外。"""
    mod = sys.modules.get(mod_name)
    if mod is not None:
        _populate_module_and_outer_classes(mod, qualname, out)
    if isinstance(cls_or_fn, type):
        for base in cls_or_fn.__mro__:
            _populate_single_mro_base(base, out)
        out[cls_or_fn.__name__] = cls_or_fn
    elif isinstance(cls_or_fn, types.FunctionType):
        for k, v in cls_or_fn.__globals__.items():
            if not k.startswith("__") and k not in out:
                out[k] = v
        _copy_fn_closure_cells(cls_or_fn, out)


def infer_sequence_element_dataclass(fn: object, *, strict_unresolved: bool) -> tuple[bool, Optional[object]]:
    """輸入前提：`fn` 為任意物件（可呼叫映射器、`partial` 或方法），`strict_unresolved` 控制無法解析註記時是否拋錯。核心轉換：查詢快取；未命中時拆解 `partial` 與綁定參數鎖定首個未綁定參數，解析其型別註記是否為 `Sequence[T]`／`list[T]`／`tuple[T, ...]` 且 `T` 為使用者 `@dataclass`，成功時寫入弱引用快取。回傳保證與拋錯條件：回傳 `(resolved_ok, inferred_dc_or_None)`；`strict_unresolved=True` 且註記無法解析時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if not callable(fn):
        return (True, None)
    cache = _CodecMetadataCache.instance()
    with cache.lock:
        try:
            cached = cache.callable_payloads.get(fn)
        except TypeError:
            cached = None
    if cached is not None and cached[0]:
        return cached
    cur_fn: object = fn
    skip_pos, bound_kw = 0, set()
    while isinstance(cur_fn, functools.partial):
        skip_pos += len(cur_fn.args)
        if cur_fn.keywords:
            bound_kw.update(cur_fn.keywords.keys())
        cur_fn = cur_fn.func
    owner_cls: Optional[type[object]] = None
    if isinstance(cur_fn, types.MethodType):
        owner_cls = cur_fn.__self__ if isinstance(cur_fn.__self__, type) else type(cur_fn.__self__)
        target_fn = cur_fn.__func__ if isinstance(cur_fn.__func__, types.FunctionType) else None
        skip_pos += 1
    elif isinstance(cur_fn, types.FunctionType):
        target_fn = cur_fn
    elif isinstance(cur_fn, type):
        owner_cls = cur_fn
        target_fn = cur_fn.__init__ if isinstance(cur_fn.__init__, types.FunctionType) else None
        skip_pos += 1
    else:
        owner_cls = type(cur_fn)
        call_m = owner_cls.__call__
        target_fn = call_m if isinstance(call_m, types.FunctionType) else None
        skip_pos += 1
    if target_fn is None:
        return (True, None)
    code = target_fn.__code__
    candidates = [
        *code.co_varnames[: code.co_argcount][skip_pos:],
        *code.co_varnames[code.co_argcount : code.co_argcount + code.co_kwonlyargcount],
    ]
    param_name = next((p for p in candidates if p not in bound_kw), None)
    if param_name is None:
        return (True, None)
    localns: dict[str, object] = {}
    if owner_cls is not None:
        _populate_qualname_and_closure_ns(owner_cls.__module__, owner_cls.__qualname__, owner_cls, localns)
    _populate_qualname_and_closure_ns(target_fn.__module__, target_fn.__qualname__, target_fn, localns)
    try:
        hints = get_type_hints(target_fn, localns=localns)
    except (NameError, TypeError, AttributeError) as exc:
        if strict_unresolved and param_name in _get_own_annotations(target_fn, as_string=True):
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unresolvable mapper hint: {safe_exception_summary(exc)}") from exc
        return (False, None)
    inferred: Optional[object] = None
    if param_name in hints:
        param_tp = _unwrap_annotated(hints[param_name])
        if get_origin(param_tp) in (list, tuple, Sequence, cabc.Sequence):
            args = get_args(param_tp)
            elem_tp = _unwrap_annotated(args[0]) if args else None
            if elem_tp is not None and _is_dataclass_or_generic_dc(elem_tp):
                inferred = elem_tp
    with cache.lock:
        try:
            cache.callable_payloads[fn] = (True, inferred)
        except TypeError:
            pass
    return (True, inferred)


def _type_tree_any(tp: object, pred: cabc.Callable[[object], bool], seen: Optional[set[int]] = None) -> bool:
    """輸入前提：`tp` 為型別樹根節點，`pred` 為布林斷言函式，`seen` 為防環 `id` 集合。核心轉換：以 `id(tp)` 防自指死迴圈，遞迴檢查 `Annotated` metadata、自身、`TypeVar` 約束、`origin` 與 `get_args` 子節點是否滿足 `pred`。回傳保證與拋錯條件：任一節點滿足即短路回傳 `True`，否則回傳 `False`；不拋出例外。"""
    walk_seen = seen if seen is not None else set()
    obj_id = id(tp)
    if obj_id in walk_seen:
        return False
    walk_seen.add(obj_id)
    if get_origin(tp) is Annotated:
        if any(pred(m) or _type_tree_any(m, pred, walk_seen) for m in tp.__metadata__):
            return True
        tp = get_args(tp)[0]
    if pred(tp):
        return True
    if isinstance(tp, TypeVar):
        return (tp.__bound__ is not None and _type_tree_any(tp.__bound__, pred, walk_seen)) or any(
            _type_tree_any(c, pred, walk_seen) for c in tp.__constraints__
        )
    origin = get_origin(tp)
    return (origin is not None and pred(origin)) or any(_type_tree_any(a, pred, walk_seen) for a in get_args(tp))


def _get_own_annotations(owner: object, *, as_string: bool = False) -> Mapping[str, object]:
    """輸入前提：`owner` 為類別或可呼叫物件，`as_string` 決定是否要求純字串格式。核心轉換：Python 3.14+ 經 `annotationlib.get_annotations` 依 PEP 649 安全讀取目標自身註記（不觸發 `Format.VALUE` 提前求值與 MRO 繼承）；舊版經 `inspect.get_annotations` 讀取目標自身註記。回傳保證與拋錯條件：回傳註記映射，無註記時回傳空字典。"""
    if sys.version_info >= (3, 14):
        fmt = annotationlib.Format.STRING if as_string else annotationlib.Format.FORWARDREF
        anns = annotationlib.get_annotations(owner, format=fmt)
        return anns if isinstance(anns, Mapping) else {}
    anns = inspect.get_annotations(owner)
    return anns if isinstance(anns, Mapping) else {}


def _obj_in_module_prefix(obj: object, prefix: str, dot_pkg: str) -> bool:
    """輸入前提：`obj` 為類別、函式、`TypeVar`、`TypeAliasType` 或實例，`prefix` 為模組前綴，`dot_pkg` 為帶尾隨點號前綴。核心轉換：檢查所屬 `__module__` 是否等於 `prefix` 或以 `dot_pkg` 開頭。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    mod_nm = (
        obj.__module__
        if isinstance(obj, (type, types.FunctionType, TypeVar, *TYPE_ALIAS_TYPES))
        else type(obj).__module__
    )
    return isinstance(mod_nm, str) and (mod_nm == prefix or mod_nm.startswith(dot_pkg))


def _node_mentions_module_prefix(node: object, prefix: str, dot_pkg: str) -> bool:
    """輸入前提：`node` 為型別樹節點，`prefix` 與 `dot_pkg` 為前綴字串。核心轉換：檢查 `ForwardRef`、`type`、`Enum`、`TypeVar`、`TypeAliasType` 或非內建物件是否隸屬指定模組前綴（未綁定模組之 `ForwardRef` 保守視為命中以確保熱卸載乾淨）。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    if isinstance(node, ForwardRef):
        fmod = node.__forward_module__
        return fmod is None or fmod == prefix or fmod.startswith(dot_pkg)
    if isinstance(node, (type, Enum, TypeVar, *TYPE_ALIAS_TYPES)):
        return _obj_in_module_prefix(node, prefix, dot_pkg)
    return type(node).__module__ not in ("builtins", "typing", "types") and _obj_in_module_prefix(node, prefix, dot_pkg)


def _type_mentions_module_prefix(tp: object, prefix: str) -> bool:
    """輸入前提：`tp` 為任意型別樹，`prefix` 為模組前綴。核心轉換：去除前後點號後委派 `_type_tree_any` 遞迴掃描是否引用目標模組。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    clean_p = prefix.strip(".")
    return bool(clean_p) and _type_tree_any(tp, lambda node: _node_mentions_module_prefix(node, clean_p, f"{clean_p}."))


def _needs_localns_for_forward_ref(tp: object) -> bool:
    """輸入前提：`tp` 為任意型別註記。核心轉換：剝離 `Annotated` 後遞迴檢查是否存在無法單靠 `sys.modules` 全域字典解析之 `ForwardRef`（排除內建 `'JsonValue'`）。回傳保證與拋錯條件：依賴區域命名空間時回傳 `True`，否則回傳 `False`。"""
    tp = _unwrap_annotated(tp)
    if isinstance(tp, ForwardRef):
        if tp.__forward_arg__ == "JsonValue":
            return False
        mod_name = tp.__forward_module__
        return not (mod_name and mod_name in sys.modules and tp.__forward_arg__ in sys.modules[mod_name].__dict__)
    return any(_needs_localns_for_forward_ref(a) for a in get_args(tp))


def _resolve_forward_ref(ref: ForwardRef, *, localns: Optional[Mapping[str, object]]) -> object:
    """輸入前提：`ref` 為 `ForwardRef`，`localns` 為選填區域命名空間。核心轉換：優先處理 `'JsonValue'`，次查 `localns`，再查 `sys.modules[__forward_module__]`。回傳保證與拋錯條件：回傳解析後型別物件；查無目標時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if ref.__forward_arg__ == "JsonValue":
        return JsonValue
    if localns is not None and ref.__forward_arg__ in localns:
        return localns[ref.__forward_arg__]
    mod_name = ref.__forward_module__
    if mod_name and mod_name in sys.modules and ref.__forward_arg__ in sys.modules[mod_name].__dict__:
        return sys.modules[mod_name].__dict__[ref.__forward_arg__]
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unresolved ForwardRef {ref.__forward_arg__!r}")


_JSON_PRIMITIVE_BRANCHES: Final[frozenset[object]] = frozenset({type(None), bool, int, float, str})


def _is_json_value_type(tp: object) -> bool:
    """輸入前提：`tp` 為已剝離 `Annotated` 之型別節點。核心轉換：相容 Python 3.12+ `TypeAliasType` 與 Python 3.11 `get_type_hints` 單層展開 `ForwardRef('JsonValue')` 聯集，遞迴判定是否等價於 `JsonValue`。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    if tp is JsonValue or tp == JsonValue:
        return True
    if isinstance(tp, ForwardRef) and tp.__forward_arg__ == "JsonValue":
        return True
    origin = get_origin(tp)
    if origin not in (Union, UnionType):
        return False
    args = get_args(tp)
    if len(args) != 7:
        return False
    seen_prims: set[object] = set()
    has_seq = False
    has_map = False
    for branch in args:
        if branch in _JSON_PRIMITIVE_BRANCHES:
            seen_prims.add(branch)
            continue
        b_orig = get_origin(branch)
        b_args = get_args(branch)
        if b_orig in (Sequence, cabc.Sequence) and len(b_args) == 1 and _is_json_value_type(b_args[0]):
            has_seq = True
        elif b_orig in (Mapping, cabc.Mapping) and len(b_args) == 2 and b_args[0] is str and _is_json_value_type(b_args[1]):
            has_map = True
        else:
            return False
    return seen_prims == _JSON_PRIMITIVE_BRANCHES and has_seq and has_map


def _is_typing_json_object_type(tp: object) -> bool:
    """判定型別是否等價於 `JsonObject`（含 Python 3.11 單層展開 `ForwardRef('JsonValue')` 之 `typing.Mapping[str, JsonValue]`）。"""
    if tp is JsonObject or tp == JsonObject:
        return True
    if type(tp) is not type(JsonObject):
        return False
    args = get_args(tp)
    return get_origin(tp) in (Mapping, cabc.Mapping) and len(args) == 2 and args[0] is str and _is_json_value_type(args[1])


def _is_mutable_json_object_type(tp: object) -> bool:
    """判定型別是否等價於 `MutableJsonObject`（含 Python 3.11 單層展開 `ForwardRef('JsonValue')` 之 `dict[str, JsonValue]`）。"""
    if tp is MutableJsonObject or tp == MutableJsonObject:
        return True
    args = get_args(tp)
    return get_origin(tp) is dict and len(args) == 2 and args[0] is str and _is_json_value_type(args[1])


def _unwrap_ref_leaf(tp: object, *, localns: Optional[Mapping[str, object]]) -> object:
    """輸入前提：`tp` 為型別標記，`localns` 為選填命名空間。核心轉換：以迴圈剝離外層 `Annotated` 並解開連續 `ForwardRef` 鏈，同時以 `ref_chain` 攔截自指循環別名。回傳保證與拋錯條件：回傳非 `ForwardRef` 之底層型別；遇循環或未定義引用拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    cur = _unwrap_annotated(tp)
    ref_chain: set[str] = set()
    while isinstance(cur, ForwardRef):
        if cur.__forward_arg__ == "JsonValue":
            return JsonValue
        if cur.__forward_arg__ in ref_chain:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Cyclic ForwardRef {cur.__forward_arg__!r}")
        ref_chain.add(cur.__forward_arg__)
        cur = _unwrap_annotated(_resolve_forward_ref(cur, localns=localns))
    return cur


def _resolve_schema_refs(tp: object, localns: Optional[Mapping[str, object]], ref_stack: frozenset[str] = frozenset()) -> object:
    """輸入前提：`tp` 為型別標記，`localns` 為選填命名空間，`ref_stack` 為防環堆疊。核心轉換：解開頂層與泛型參數內所有 `ForwardRef`、攔截禁用之 `typing.Any` 並重建具體泛型型別。回傳保證與拋錯條件：回傳無殘留 `ForwardRef` 之型別；遇循環引用或 `Any` 拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    cur = _unwrap_annotated(tp)
    while isinstance(cur, ForwardRef):
        if cur.__forward_arg__ == "JsonValue":
            return JsonValue
        if cur.__forward_arg__ in ref_stack:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Cyclic ForwardRef {cur.__forward_arg__!r}")
        ref_stack = ref_stack | {cur.__forward_arg__}
        cur = _unwrap_annotated(_resolve_forward_ref(cur, localns=localns))
    if _is_forbidden_any_type(cur):
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "typing.Any is forbidden in DataclassCodec schema")
    orig, args = get_origin(cur), get_args(cur)
    if (
        orig is None
        or orig in (Literal, ClassVar)
        or not args
        or not _type_tree_any(cur, lambda n: isinstance(n, ForwardRef) and n.__forward_arg__ != "JsonValue")
    ):
        return cur
    resolved_args = tuple(Ellipsis if a is Ellipsis else _resolve_schema_refs(a, localns, ref_stack) for a in args)
    return _rebuild_resolved_generic(orig, resolved_args, cur)


def _resolve_node_dataclass(node: object, localns: Optional[Mapping[str, object]] = None) -> Optional[type[object]]:
    """輸入前提：`node` 為型別節點，`localns` 為選填命名空間。核心轉換：解開 `ForwardRef` 與 `Annotated`，排除純量值物件 `_SCALAR_VO_TYPES` 後提取使用者 `@dataclass` 類別（含泛型原點）。回傳保證與拋錯條件：回傳 `@dataclass` `type` 或 `None`，不拋出例外。"""
    if isinstance(node, ForwardRef):
        if node.__forward_arg__ == "JsonValue":
            return None
        try:
            return _resolve_node_dataclass(_resolve_forward_ref(node, localns=localns), localns)
        except YscbError:
            return None
    node = _unwrap_annotated(node)
    if not isinstance(node, cabc.Hashable) or node in _SCALAR_VO_TYPES:
        return None
    orig = get_origin(node)
    if isinstance(orig, type) and orig not in _SCALAR_VO_TYPES and dataclasses.is_dataclass(orig):
        return orig
    return node if isinstance(node, type) and dataclasses.is_dataclass(node) else None


def _is_uncacheable_local_node(node: object) -> bool:
    """輸入前提：`node` 為型別節點。核心轉換：判定是否為非常數 `ForwardRef` 或定義於函式局部作用域（`__qualname__` 含 `'.<locals>.'`）之不可全域快取型別。回傳保證與拋錯條件：不可快取回傳 `True`，否則回傳 `False`。"""
    if isinstance(node, ForwardRef):
        return node.__forward_arg__ != "JsonValue"
    return ".<locals>." in (node.__qualname__ if isinstance(node, type) else type(node).__qualname__)


def _substitute_preserving_annotated(tp: object, tv_map: Mapping[object, object]) -> object:
    """輸入前提：`tp` 為可能帶外層 `Annotated` 之型別，`tv_map` 為 `TypeVar` 代換表。核心轉換：對底層核心型別執行 `_substitute_typevars` 後原樣保留外層 `Annotated` 附加元資料重組。回傳保證與拋錯條件：回傳保留元資料之代換後型別，不拋出例外。"""
    if not tv_map:
        return tp
    if get_origin(tp) is Annotated:
        ann_args = get_args(tp)
        if ann_args:
            sub_base = _substitute_typevars(ann_args[0], tv_map)
            return operator.getitem(Annotated, (sub_base, *ann_args[1:]))
    return _substitute_typevars(tp, tv_map)


def _build_mro_generic_tv_envs(dc_cls: type[object]) -> dict[type[object], dict[object, object]]:
    """輸入前提：`dc_cls` 為 `@dataclass` 類別。核心轉換：沿 `__mro__` 由子至父解析 `__orig_bases__` 泛型綁定關係，建構每個基底類別專屬之 `TypeVar -> 具體型別` 映射表。回傳保證與拋錯條件：回傳 `dict[type, dict]`，不拋出例外。"""
    envs: dict[type[object], dict[object, object]] = {dc_cls: {}}
    for sub_cls in dc_cls.__mro__:
        if sub_cls is object:
            continue
        sub_env = envs.get(sub_cls, {})
        orig_bases = dict(inspect.getmembers_static(sub_cls)).get("__orig_bases__", ())
        if not isinstance(orig_bases, tuple):
            continue
        for ob in orig_bases:
            ob_orig = get_origin(ob)
            ob_args = get_args(ob)
            if isinstance(ob_orig, type) and ob_args:
                ob_params = _generic_type_params(ob_orig)
                if ob_params:
                    resolved_args = tuple(_substitute_preserving_annotated(a, sub_env) for a in ob_args)
                    merged_base_env = dict(envs.get(ob_orig, {}))
                    merged_base_env.update(zip(ob_params, resolved_args))
                    envs[ob_orig] = merged_base_env
    return envs


def _resolve_single_class_hints(
    dc_cls: type[object], init_names: set[str], parent_localns: Optional[Mapping[str, object]]
) -> dict[str, object]:
    """輸入前提：`dc_cls` 為目標 `@dataclass`，`init_names` 為參與初始化之欄位集合，`parent_localns` 為選填外層命名空間。核心轉換：沿 MRO 自父至子逐層收集模組、外層巢狀類別與閉包變數，以探針類別呼叫 `get_type_hints(..., include_extras=True)` 並套用泛型 `TypeVar` 代換。回傳保證與拋錯條件：回傳 `欄位名 -> 型別` 字典；無法解析區域註記時拋出內部 `_UnresolvedLocalHintError`。"""
    out: dict[str, object] = {}
    mro_envs = _build_mro_generic_tv_envs(dc_cls)
    for cls in reversed(dc_cls.__mro__):
        if cls is object:
            continue
        own_anns = _get_own_annotations(cls)
        if not own_anns:
            continue
        field_anns = {k: v for k, v in own_anns.items() if k in init_names}
        if not field_anns:
            continue
        own_lns: dict[str, object] = dict(parent_localns) if parent_localns is not None else {}
        _populate_qualname_and_closure_ns(cls.__module__, cls.__qualname__, cls, own_lns)
        probe = type(cls.__name__, (), {"__annotations__": field_anns, "__module__": cls.__module__})
        mod = sys.modules.get(cls.__module__)
        globalns = mod.__dict__ if mod is not None else own_lns
        try:
            cls_hints = get_type_hints(probe, globalns=globalns, localns=own_lns, include_extras=True)
        except (NameError, TypeError, AttributeError) as exc:
            raise _UnresolvedLocalHintError(f"Unresolvable type hint on {cls.__name__}: {safe_exception_summary(exc)}") from exc
        cls_tv_env = mro_envs.get(cls)
        if cls_tv_env:
            for k_h, v_h in cls_hints.items():
                out[k_h] = _substitute_preserving_annotated(v_h, cls_tv_env)
        else:
            out.update(cls_hints)
    return out


def resolve_dataclass_init_hints(dc_cls: type[object]) -> dict[str, object]:
    """輸入前提：`dc_cls` 必須為 `@dataclass` 類別（非實例）。核心轉換：收集所有 `init=True` 欄位並委派 `_resolve_single_class_hints` 跨 MRO、外層類別與閉包解析完整型別註記（保留 `Annotated` 元資料）。回傳保證與拋錯條件：回傳新字典；非 `@dataclass` 類別拋出 `ValueError`，註記無法解析拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if not isinstance(dc_cls, type) or not dataclasses.is_dataclass(dc_cls):
        raise ValueError(f"Expected @dataclass type, got {dc_cls!r}")
    init_names = {f.name for f in dataclasses.fields(dc_cls) if f.init}
    try:
        return _resolve_single_class_hints(dc_cls, init_names, None)
    except _UnresolvedLocalHintError as exc:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, str(exc)) from exc


def _is_dc_cyclic(dc_cls: type[object], hints: Mapping[str, object], localns: Optional[Mapping[str, object]]) -> bool:
    """輸入前提：`dc_cls` 為根 `@dataclass`，`hints` 為其欄位型別表，`localns` 為選填命名空間。核心轉換：以深度優先搜尋走訪所有巢狀 `@dataclass` 欄位型別，偵測是否存在回到 `dc_cls` 本身之循環參照或未決區域註記。回傳保證與拋錯條件：具循環或不可快取時回傳 `True`，否則回傳 `False`。"""
    cache = _CodecMetadataCache.instance() if localns is None else None
    act_meta = cache.active.dc_meta if cache is not None else None
    seen, stack = set(), list(hints.values())
    while stack:
        raw_cur = stack.pop()
        if isinstance(raw_cur, list):
            stack.extend(a for a in raw_cur if a not in (Ellipsis, type(None)))
            continue
        cur = _unwrap_annotated(raw_cur)
        for arg_item in get_args(cur):
            if isinstance(arg_item, list):
                stack.extend(x for x in arg_item if x not in (Ellipsis, type(None)))
            elif arg_item not in (Ellipsis, type(None)):
                stack.append(arg_item)
        sub = _resolve_node_dataclass(cur, localns)
        if sub is None:
            continue
        if sub is dc_cls:
            return True
        if sub not in seen:
            seen.add(sub)
            cached_sub: Optional[DcMeta] = None
            if act_meta is not None:
                cached_sub = act_meta.get(sub)
            if cached_sub is None and cache is not None and ".<locals>." not in sub.__qualname__:
                with cache.lock:
                    cached_sub = cache.dc_meta.get(sub)
            if cached_sub is not None:
                sub_hints: Mapping[str, object] = cached_sub[1]
            else:
                try:
                    sub_hints = _resolve_single_class_hints(sub, {f.name for f in dataclasses.fields(sub) if f.init}, localns)
                except _UnresolvedLocalHintError:
                    return True
            stack.extend(sub_hints.values())
    return False


def _get_dc_meta(dc_cls: type[object], localns: Optional[Mapping[str, object]]) -> DcMeta:
    """輸入前提：`dc_cls` 為 `@dataclass` 類別，`localns` 為選填命名空間。核心轉換／鎖狀態：先查執行緒局部 `_ActiveCodecMemo`，次於 `cache.lock` 下查全域弱引用快取；未命中時解析初始化欄位必填規格與型別表，僅在非局部、無未決引用且無循環時寫入全域快取。回傳保證與拋錯條件：回傳 `(init_specs, hints)` 二元組；註記無法解析時拋出 `_UnresolvedLocalHintError`。"""
    cache = _CodecMetadataCache.instance()
    act_meta = cache.active.dc_meta if localns is None else None
    if act_meta is not None and dc_cls in act_meta:
        return act_meta[dc_cls]
    if localns is None and ".<locals>." not in dc_cls.__qualname__:
        with cache.lock:
            cached = cache.dc_meta.get(dc_cls)
            if cached is not None:
                if act_meta is not None:
                    act_meta[dc_cls] = cached
                return cached
    init_specs = tuple((f.name, f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING) for f in dataclasses.fields(dc_cls) if f.init)
    known_names = frozenset(fn for fn, _req in init_specs)
    hints = _resolve_single_class_hints(dc_cls, set(known_names), localns)
    meta: DcMeta = (init_specs, hints, known_names)
    if act_meta is not None:
        act_meta[dc_cls] = meta
    cacheable = (
        localns is None
        and ".<locals>." not in dc_cls.__qualname__
        and not any(_needs_localns_for_forward_ref(ft) or _type_tree_any(ft, _is_uncacheable_local_node) for ft in hints.values())
        and not _is_dc_cyclic(dc_cls, hints, None)
    )
    if cacheable:
        with cache.lock:
            cache.dc_meta[dc_cls] = meta
    return meta


# 靜態 Schema 合法性預檢（封鎖 typing.Any、ClassVar 與非法映射鍵型別）
def _type_satisfies_bound(arg: object, bound: object, _seen: frozenset[tuple[int, int]] = frozenset()) -> bool:
    """輸入前提：`arg` 為實際型別參數，`bound` 為 `TypeVar` 上界或約束型別。核心轉換：剝離 `Annotated` 後遞迴檢驗 `object` 萬用上界、`TypeAliasType` 展開、`TypeVar` 傳遞、`Union` 分支與 `issubclass` 子類別相容性。回傳保證與拋錯條件：相容回傳 `True`，否則回傳 `False`；不拋出例外。"""
    arg_u, bound_u = _unwrap_annotated(arg), _unwrap_annotated(bound)
    if _is_untyped_wildcard(bound_u):
        return True
    if arg_u == bound_u:
        return True
    pair = (id(arg_u), id(bound_u))
    if pair in _seen:
        return False
    next_seen = _seen | {pair}
    if TYPE_ALIAS_TYPES and isinstance(bound_u, TYPE_ALIAS_TYPES):
        return _type_satisfies_bound(arg_u, bound_u.__value__, next_seen)
    if TYPE_ALIAS_TYPES and isinstance(arg_u, TYPE_ALIAS_TYPES):
        return _type_satisfies_bound(arg_u.__value__, bound_u, next_seen)
    if isinstance(arg_u, TypeVar):
        if arg_u.__bound__ is not None:
            return _type_satisfies_bound(arg_u.__bound__, bound_u, next_seen)
        return bool(arg_u.__constraints__) and all(_type_satisfies_bound(c, bound_u, next_seen) for c in arg_u.__constraints__)
    if get_origin(bound_u) in (Union, UnionType):
        return any(_type_satisfies_bound(arg_u, b, next_seen) for b in get_args(bound_u))
    if get_origin(arg_u) in (Union, UnionType):
        return all(_type_satisfies_bound(a, bound_u, next_seen) for a in get_args(arg_u))
    arg_cls = get_origin(arg_u) if get_origin(arg_u) is not None else arg_u
    return isinstance(arg_cls, type) and isinstance(bound_u, type) and issubclass(arg_cls, bound_u)


def _validate_enum_wire_val(val: object, enum_cls: type[Enum], member_name: str) -> JsonValue:
    """輸入前提：`val` 為 `Enum` 成員原始值，`enum_cls` 與 `member_name` 供錯誤定位。核心轉換／檢查：確認成員值僅限 `None`、純 `bool`、int64 純 `int`、有限純 `float` 或合法 UTF-8 純 `str`。回傳保證與拋錯條件：回傳合法 `JsonValue`；不支援型別或越界時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    path = f"{enum_cls.__name__}.{member_name}"
    if val is None or type(val) is bool:
        return val
    if type(val) is int:
        return _assert_int64_range(val, path=path)
    if type(val) is float:
        return _check_finite_float(val, path=path)
    if type(val) is str:
        return _check_str_valid_utf8(val, path=path)
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported Enum value type {type(val).__name__} on {path}")


def _get_enum_table(tp: type[Enum]) -> tuple[tuple[JsonValue, str], ...]:
    """輸入前提：`tp` 為 `Enum` 子類別。核心轉換／鎖狀態：非局部列舉優先於 `cache.lock` 下讀取 `enum_tables` 快取，未命中時驗證全部成員線路值並快取 `(wire_val, member_name)` 元組。回傳保證與拋錯條件：回傳不可變對照元組；成員值非法時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    cache = _CodecMetadataCache.instance()
    local_enum = ".<locals>." in tp.__qualname__
    if not local_enum:
        with cache.lock:
            cached = cache.enum_tables.get(tp)
            if cached is not None:
                return cached
    table = tuple((_validate_enum_wire_val(m.value, tp, m.name), m.name) for m in tp)
    if not local_enum:
        with cache.lock:
            cache.enum_tables[tp] = table
    return table


def _canonical_map_key_str(val: object, *, path: str) -> str:
    """輸入前提：`val` 為待作為 JSON 物件鍵之純量、值物件或 `Enum` 實例。核心轉換／檢查：將純 `bool`（`'true'`/`'false'`）、int64 `int`、`SnapshotGen`、`str`、字串值物件與合法 `Enum` 轉為唯一正規化字串鍵。回傳保證與拋錯條件：回傳合法 UTF-8 純 `str`；不支援作為鍵或越界時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if type(val) is bool:
        return "true" if val else "false"
    if type(val) is int:
        return str(_assert_int64_range(val, path=path))
    if type(val) is SnapshotGen:
        return str(val.value)
    if type(val) is str:
        return _check_str_valid_utf8(val, path=path)
    if type(val) in _STR_VO_TYPES:
        return str(val)
    if isinstance(val, Enum):
        _get_enum_table(type(val))
        mv = val.value
        if type(mv) is str:
            return mv
        if type(mv) is int:
            return str(mv)
        if type(mv) is bool:
            return "true" if mv else "false"
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported map key {type(val).__name__} at {path}")


def _validate_literal_schema_args(args: tuple[object, ...]) -> None:
    """輸入前提：`args` 為 `Literal[...]` 之參數元組。核心轉換／檢查：拒絕空 `Literal`，逐項驗證參數僅限合法 `Enum`、int64 純 `int`、合法 UTF-8 純 `str`、`None`、`bool` 或 `bytes`（拒絕 `float`）。回傳保證與拋錯條件：通過回傳 `None`；違規拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if not args:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "Empty Literal[...] is forbidden")
    for arg in args:
        if isinstance(arg, Enum):
            _get_enum_table(type(arg))
        elif type(arg) is int:
            _assert_int64_range(arg, path="Literal")
        elif type(arg) is str:
            _check_str_valid_utf8(arg, path="Literal")
        elif arg is not None and type(arg) not in (bool, bytes):
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported Literal argument {arg!r}")


def _validate_map_key_schema(key_tp: object, *, localns: Optional[Mapping[str, object]]) -> None:
    """輸入前提：`key_tp` 為映射鍵型別標記，`localns` 為選填命名空間。核心轉換／檢查：解析引用後驗證鍵型別僅限受約束 `TypeVar`、`Union`、`Literal`、`str`、`_SCALAR_MAP_KEY_TYPES` 或無字串碰撞之 `Enum`（拒絕 `float`、`bytes` 與複雜容器當鍵）。回傳保證與拋錯條件：通過回傳 `None`；違規或列舉鍵碰撞時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    k = _resolve_schema_refs(key_tp, localns)
    if isinstance(k, TypeVar):
        branches = k.__constraints__ or ((k.__bound__,) if k.__bound__ is not None else ())
        if not branches:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unbounded TypeVar {k.__name__} forbidden as map key")
        for b in branches:
            _validate_map_key_schema(b, localns=localns)
        return
    origin, args = get_origin(k), get_args(k)
    if origin in (Union, UnionType):
        for branch in args:
            _validate_map_key_schema(branch, localns=localns)
        return
    if origin is Literal:
        if not args:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "Empty Literal[...] map key is forbidden")
        for arg in args:
            if not (type(arg) in (bool, int, str) or isinstance(arg, Enum)):
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported Literal map key {arg!r}")
            _canonical_map_key_str(arg, path="LiteralMapKey")
        return
    if k is str or k in _SCALAR_MAP_KEY_TYPES:
        return
    if isinstance(k, type) and issubclass(k, Enum):
        seen_strs: set[str] = set()
        for wv, m_name in _get_enum_table(k):
            if type(wv) not in (bool, int, str):
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Enum {k.__name__}.{m_name} invalid as map key")
            s_key = _canonical_map_key_str(k[m_name], path=f"{k.__name__}.{m_name}")
            if s_key in seen_strs:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Colliding Enum map key string {s_key!r} on {k.__name__}")
            seen_strs.add(s_key)
        return
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported map key type {k!r}")


def _validate_generic_dc_type_args(
    orig: type[object], args: tuple[object, ...], *, localns: Optional[Mapping[str, object]], seen: set[object]
) -> None:
    """輸入前提：`orig` 為泛型 `@dataclass` 原點，`args` 為實際型別參數，`seen` 為已驗集合。核心轉換／檢查：驗證參數個數與宣告之 `TypeVar` 一致，並逐一驗證子 Schema 與 `TypeVar` `bound`/`constraints` 相容性。回傳保證與拋錯條件：通過回傳 `None`；個數或約束不符拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    params = _generic_type_params(orig)
    if not params or len(args) != len(params):
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Generic dataclass {orig.__name__} arity mismatch")
    for param, arg in zip(params, args):
        _validate_schema(arg, localns=localns, seen=seen)
        if isinstance(param, TypeVar):
            if param.__constraints__ and not any(_type_satisfies_bound(arg, c) for c in param.__constraints__):
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"TypeVar {param.__name__} constraint violation")
            if param.__bound__ is not None and not _type_satisfies_bound(arg, param.__bound__):
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"TypeVar {param.__name__} bound violation")


def _validate_dc_fields_schema(
    dc_cls: type[object], tv_map: Mapping[object, object], *, localns: Optional[Mapping[str, object]], seen: set[object]
) -> None:
    """輸入前提：`dc_cls` 為 `@dataclass`，`tv_map` 為泛型代換表，`seen` 為已驗集合。核心轉換／檢查：取得欄位元資料，確認所有 `init=True` 欄位皆有型別註記並遞迴驗證每個欄位 Schema。回傳保證與拋錯條件：通過回傳 `None`；缺註記或欄位型別不支援時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    init_specs, hints, _known = _get_dc_meta(dc_cls, localns)
    for field_name, _req in init_specs:
        if field_name not in hints:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Missing type hint for {dc_cls.__name__}.{field_name}")
        _validate_schema(_substitute_typevars(hints[field_name], tv_map) if tv_map else hints[field_name], localns=localns, seen=seen)


def _validate_schema(tp: object, *, localns: Optional[Mapping[str, object]], seen: set[object]) -> None:
    """輸入前提：`tp` 為待驗目標 Schema 型別，`localns` 為選填命名空間，`seen` 防遞迴死循環。核心轉換／檢查：解開 `Annotated`/`ForwardRef` 後單次攔截禁用之 `Any` 與 `ClassVar`，於鎖保護下查詢有效型別快取，並依序驗證純量、`Literal`、`Union`、`tuple`、`list`/`Sequence`、`frozenset`、`dict`/`Mapping`、`Enum` 及一般／泛型 `@dataclass` 結構合法性。回傳保證與拋錯條件：通過回傳 `None`；含禁用或不支援型別時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    cur = _unwrap_ref_leaf(tp, localns=localns)
    if _is_forbidden_any_type(cur) or get_origin(cur) is ClassVar:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "Forbidden Any or ClassVar in DataclassCodec schema")
    if cur in _UNPARAM_SCHEMA_FORMS or _is_untyped_wildcard(cur) or _is_explicit_empty_tuple_type(cur):
        return
    if isinstance(cur, TypeVar):
        if not _try_mark_seen(seen, cur):
            return
        if cur.__bound__ is not None:
            _validate_schema(cur.__bound__, localns=localns, seen=seen)
        for constraint in cur.__constraints__:
            _validate_schema(constraint, localns=localns, seen=seen)
        return
    if localns is None and isinstance(cur, type):
        cache = _CodecMetadataCache.instance()
        with cache.lock:
            if cur in cache.valid_type_schemas:
                return
    if not _try_mark_seen(seen, cur):
        return
    origin, args = get_origin(cur), get_args(cur)
    if origin is Literal:
        _validate_literal_schema_args(args)
    elif origin in (Union, UnionType):
        for branch in args:
            _validate_schema(branch, localns=localns, seen=seen)
    elif origin is tuple:
        if len(args) == 2 and args[1] is Ellipsis:
            if args[0] is Ellipsis:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "Invalid tuple[..., ...] schema")
            _validate_schema(args[0], localns=localns, seen=seen)
        else:
            if Ellipsis in args:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Misplaced Ellipsis in tuple schema {cur!r}")
            for item_tp in args:
                _validate_schema(item_tp, localns=localns, seen=seen)
    elif origin in (list, Sequence, cabc.Sequence, frozenset):
        if len(args) != 1:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected 1 type arg for {cur!r}")
        _validate_schema(args[0], localns=localns, seen=seen)
    elif origin in (dict, Mapping, cabc.Mapping):
        if len(args) != 2:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected 2 type args for {cur!r}")
        _validate_map_key_schema(args[0], localns=localns)
        _validate_schema(args[1], localns=localns, seen=seen)
    elif isinstance(origin, type) and origin not in _SCALAR_VO_TYPES and dataclasses.is_dataclass(origin):
        _validate_generic_dc_type_args(origin, args, localns=localns, seen=seen)
        _validate_dc_fields_schema(origin, dict(zip(_generic_type_params(origin), args)), localns=localns, seen=seen)
    elif origin is not None:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported generic schema type {cur!r}")
    elif cur in _SUPPORTED_SCALAR_CLASSES:
        return
    elif isinstance(cur, type) and issubclass(cur, Enum):
        _get_enum_table(cur)
    elif isinstance(cur, type) and dataclasses.is_dataclass(cur):
        _validate_dc_fields_schema(cur, {}, localns=localns, seen=seen)
    else:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported schema type {cur!r}")


def _ensure_schema_valid_once(tp: object, *, localns: Optional[Mapping[str, object]]) -> None:
    """輸入前提：`tp` 為待編解碼或匯出之根型別，`localns` 為選填命名空間。核心轉換／鎖狀態：先查執行緒局部 `valid_schemas` 與全域 `valid_type_schemas` 快取，未命中時執行 `_validate_schema` 並對可快取全域型別寫入弱引用快取。回傳保證與拋錯條件：通過回傳 `None`；Schema 非法時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    cache = _CodecMetadataCache.instance()
    act_valid = cache.active.valid_schemas if localns is None else None
    if act_valid is not None:
        try:
            if tp in act_valid:
                return
        except TypeError:
            pass
    cacheable = localns is None and isinstance(tp, type) and ".<locals>." not in tp.__qualname__
    if cacheable:
        with cache.lock:
            if tp in cache.valid_type_schemas:
                if act_valid is not None:
                    act_valid.add(tp)
                return
    try:
        _validate_schema(tp, localns=localns, seen=set())
    except _UnresolvedLocalHintError as exc:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, str(exc)) from exc
    if act_valid is not None:
        try:
            act_valid.add(tp)
        except TypeError:
            pass
    if cacheable and not _type_tree_any(tp, _is_uncacheable_local_node):
        with cache.lock:
            cache.valid_type_schemas.add(tp)


# 不可信 JSON 至強型別 Dataclass／值物件之嚴格遞迴解碼管線
def _decode_enum(tp: type[Enum], raw: object, *, path: str) -> Enum:
    """輸入前提：`tp` 為目標 `Enum` 類別，`raw` 為待解碼線路值。核心轉換／檢查：以精確型別匹配（`type(raw) is type(wire_val)`，防 `True == 1` 混淆）查表還原列舉成員。回傳保證與拋錯條件：回傳對應 `Enum` 成員；未匹配時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    table = _get_enum_table(tp)
    if raw is None or type(raw) in (bool, int, float, str):
        for wire_val, member_name in table:
            if type(raw) is type(wire_val) and raw == wire_val:
                return tp[member_name]
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid {tp.__name__} value {raw!r} at {path}")


def _decode_bytes(raw: object, *, path: str) -> bytes:
    """輸入前提：`raw` 預期為標準 Canonical Base64 字串。核心轉換／檢查：驗證精確 `str` 與 ASCII Base64 解碼，並強制重新編碼比對是否與原字串完全一致（拒絕非正規填充或尾隨雜訊位元）。回傳保證與拋錯條件：回傳解碼後 `bytes`；非字串或非正規 Base64 時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if type(raw) is not str:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected base64 str for bytes at {path}")
    try:
        decoded = base64.b64decode(raw.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error) as exc:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid base64 bytes at {path}: {safe_exception_summary(exc)}") from exc
    if base64.b64encode(decoded).decode("ascii") != raw:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Non-canonical base64 bytes at {path}")
    return decoded


def _decode_literal(tp: object, raw: object, *, path: str) -> object:
    """輸入前提：`tp` 為 `Literal[...]` 型別，`raw` 為待解碼值。核心轉換／檢查：逐一比對候選字面量（支援 `Enum` 線路值、Canonical Base64 `bytes` 與精確型別純量，並檢核 int64 與 UTF-8）。回傳保證與拋錯條件：回傳匹配之字面量值；不匹配時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    for arg in get_args(tp):
        if isinstance(arg, Enum):
            if type(raw) is type(arg.value) and raw == arg.value:
                return arg
        elif type(arg) is bytes:
            if type(raw) is str:
                try:
                    if _decode_bytes(raw, path=path) == arg:
                        return arg
                except YscbError:
                    pass
        elif type(raw) is type(arg) and raw == arg:
            if type(arg) is int:
                _assert_int64_range(raw, path=path)
            elif type(arg) is str:
                _check_str_valid_utf8(raw, path=path)
            return arg
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Value {raw!r} does not match {tp!r} at {path}")


def _decode_map_key(key_tp: object, raw_key: object, *, path: str, localns: Optional[Mapping[str, object]]) -> object:
    """輸入前提：`key_tp` 為鍵型別，`raw_key` 必須為合法 UTF-8 純 `str` JSON 鍵。核心轉換／檢查：將字串鍵嚴格解析為 `str`、`bool`（僅 `'true'`/`'false'`）、正規無前導零 int64 `int`、`SnapshotGen`、字串值物件、`Enum`、`Literal` 或 `Union`。回傳保證與拋錯條件：回傳強型別鍵物件；格式非正規或越界拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if type(raw_key) is not str:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected string JSON map key at {path}")
    _check_str_valid_utf8(raw_key, path=path)
    k = _resolve_schema_refs(key_tp, localns)
    if isinstance(k, TypeVar):
        branches = k.__constraints__ or ((k.__bound__,) if k.__bound__ is not None else ())
        if not branches:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unresolved TypeVar map key {k.__name__} at {path}")
        return _first_match(branches, lambda b: _decode_map_key(b, raw_key, path=path, localns=localns), f"Map key failed TypeVar {k.__name__} at {path}")
    origin, args = get_origin(k), get_args(k)
    if origin in (Union, UnionType):
        return _first_match(args, lambda b: _decode_map_key(b, raw_key, path=path, localns=localns), f"Map key {raw_key!r} failed union {k!r} at {path}")
    if origin is Literal:
        for arg in args:
            if _canonical_map_key_str(arg, path=path) == raw_key:
                return arg
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Map key {raw_key!r} does not match {k!r} at {path}")
    if k is str:
        return raw_key
    if k is bool:
        if raw_key in ("true", "false"):
            return raw_key == "true"
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid bool map key {raw_key!r} at {path}")
    if k is int:
        if _CANONICAL_INT_KEY_RE.fullmatch(raw_key) is None:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Non-canonical int map key {raw_key!r} at {path}")
        return _assert_int64_range(int(raw_key), path=path)
    if k is SnapshotGen:
        if _CANONICAL_INT_KEY_RE.fullmatch(raw_key) is None:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Non-canonical SnapshotGen map key {raw_key!r} at {path}")
        try:
            return SnapshotGen(_assert_int64_range(int(raw_key), path=path))
        except ValueError as exc:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid SnapshotGen map key at {path}: {safe_exception_summary(exc)}") from exc
    if isinstance(k, type) and k in _STR_VO_TYPES:
        try:
            return _decode_str_vo_instance(k, raw_key)
        except (YscbError, ValueError, TypeError) as exc:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid {k.__name__} map key at {path}: {safe_exception_summary(exc)}") from exc
    if isinstance(k, type) and issubclass(k, Enum):
        for _wv, m_name in _get_enum_table(k):
            member = k[m_name]
            if _canonical_map_key_str(member, path=path) == raw_key:
                return member
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid {k.__name__} map key {raw_key!r} at {path}")
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported map key schema {k!r} at {path}")


def _decode_scalar(tp: type[object], raw: object, *, path: str) -> object:
    """輸入前提：`tp` 為純量、值物件或 `Enum` 類別，`raw` 為待解碼 JSON 值。核心轉換／檢查：嚴格禁止跨型別隱式轉型（唯 `float` 允許接受 int64 純 `int` 轉為有限 `float`），驗證範圍與編碼後建構目標純量或值物件。回傳保證與拋錯條件：回傳目標型別實例；型別或格式錯誤拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if tp is str:
        if type(raw) is not str:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected str at {path}, got {type(raw).__name__}")
        return _check_str_valid_utf8(raw, path=path)
    if tp is int:
        if type(raw) is not int:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected int at {path}, got {type(raw).__name__}")
        return _assert_int64_range(raw, path=path)
    if tp is bool:
        if type(raw) is not bool:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected bool at {path}, got {type(raw).__name__}")
        return raw
    if tp is float:
        if type(raw) is float:
            return _check_finite_float(raw, path=path)
        if type(raw) is int:
            _assert_int64_range(raw, path=path)
            return _check_finite_float(float(raw), path=path)
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected float at {path}, got {type(raw).__name__}")
    if tp is SnapshotGen:
        if type(raw) is not int:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected int for SnapshotGen at {path}, got {type(raw).__name__}")
        try:
            return SnapshotGen(_assert_int64_range(raw, path=path))
        except ValueError as exc:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid SnapshotGen at {path}: {safe_exception_summary(exc)}") from exc
    if tp is bytes:
        return _decode_bytes(raw, path=path)
    if tp in _STR_VO_TYPES:
        if type(raw) is not str:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected str for {tp.__name__} at {path}")
        _check_str_valid_utf8(raw, path=path)
        try:
            return _decode_str_vo_instance(tp, raw)
        except (YscbError, ValueError, TypeError) as exc:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid {tp.__name__} at {path}: {safe_exception_summary(exc)}") from exc
    if issubclass(tp, Enum):
        return _decode_enum(tp, raw, path=path)
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported scalar type {tp.__name__} at {path}")


def _ensure_json_seq(raw: object, *, path: str) -> cabc.Sequence[object]:
    """輸入前提：`raw` 為待解碼序列欄位值。核心轉換／檢查：確認 `raw` 僅為 `list` 或 `tuple`（防止 `str` 或 `bytes` 被當作字元序列拆解）。回傳保證與拋錯條件：原樣回傳序列；非 `list`/`tuple` 拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if not isinstance(raw, (list, tuple)):
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected sequence at {path}, got {type(raw).__name__}")
    return raw


def _decode_container(
    origin: object, args: tuple[object, ...], raw: object, *, path: str, depth: int, max_depth: int, localns: Optional[Mapping[str, object]]
) -> object:
    """輸入前提：`origin` 與 `args` 為參數化容器型別，`raw` 為輸入容器，`depth`/`max_depth` 控制深度。核心轉換／檢查：將序列解碼為定長／變長 `tuple`、`list`（抽象 `Sequence` 一律解為不可變 `tuple`）或 `frozenset`；將映射解碼為 `dict` 或唯讀 `MappingProxyType`（並攔截解碼後鍵碰撞）。回傳保證與拋錯條件：回傳目標強型別容器；長度不符、不可雜湊或鍵碰撞時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if origin is tuple:
        seq = _ensure_json_seq(raw, path=path)
        if not args or args == ((),):
            if seq:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected empty tuple at {path}")
            return ()
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_decode_value(args[0], item, path=f"{path}[{i}]", depth=depth + 1, max_depth=max_depth, localns=localns) for i, item in enumerate(seq))
        if len(seq) != len(args):
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected tuple length {len(args)} at {path}, got {len(seq)}")
        return tuple(_decode_value(t_i, v_i, path=f"{path}[{i}]", depth=depth + 1, max_depth=max_depth, localns=localns) for i, (t_i, v_i) in enumerate(zip(args, seq)))
    if origin in (list, Sequence, cabc.Sequence):
        seq = _ensure_json_seq(raw, path=path)
        decoded = [_decode_value(args[0], item, path=f"{path}[{i}]", depth=depth + 1, max_depth=max_depth, localns=localns) for i, item in enumerate(seq)]
        return decoded if origin is list else tuple(decoded)
    if origin is frozenset:
        seq = _ensure_json_seq(raw, path=path)
        try:
            return frozenset(_decode_value(args[0], item, path=f"{path}[{i}]", depth=depth + 1, max_depth=max_depth, localns=localns) for i, item in enumerate(seq))
        except TypeError as exc:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unhashable frozenset element at {path}: {safe_exception_summary(exc)}") from exc
    if not isinstance(raw, cabc.Mapping):
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected mapping at {path}, got {type(raw).__name__}")
    out: dict[object, object] = {}
    for rk, rv in raw.items():
        dk = _decode_map_key(args[0], rk, path=f"{path}[{rk!r}]", localns=localns)
        if dk in out:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Duplicate decoded map key at {path}")
        out[dk] = _decode_value(args[1], rv, path=f"{path}.{rk}", depth=depth + 1, max_depth=max_depth, localns=localns)
    return out if origin is dict else types.MappingProxyType(out)


def _is_concrete_codec_dc(tp: object) -> bool:
    """入tp->判是否為非純量值物件且非泛型之具體@dataclass->回bool"""
    return isinstance(tp, type) and tp not in _SCALAR_VO_TYPES and dataclasses.is_dataclass(tp) and not _generic_type_params(tp)


def _detect_union_dc_discriminator(
    dcs: tuple[type[object], ...],
) -> tuple[str, Optional[Mapping[object, type[object]]]]:
    """入具體@dataclass分支元組->嘗試偵測唯一Literal鑑別欄位供O(1)解碼分派->回(欄位名,對照表或None)"""
    if len(dcs) < 2:
        return ("", None)
    branch_literals: list[dict[str, object]] = []
    for dc in dcs:
        try:
            _, b_hints, _ = _get_dc_meta(dc, None)
        except (_UnresolvedLocalHintError, YscbError):
            return ("", None)
        lits: dict[str, object] = {}
        for fn, ft in b_hints.items():
            try:
                u = _unwrap_ref_leaf(ft, localns=None)
            except YscbError:
                continue
            if get_origin(u) is Literal:
                l_args = get_args(u)
                if len(l_args) == 1 and isinstance(l_args[0], (str, int, bool)):
                    lits[fn] = l_args[0]
        if not lits:
            return ("", None)
        branch_literals.append(lits)
    common_keys = set(branch_literals[0].keys())
    for bl in branch_literals[1:]:
        common_keys &= set(bl.keys())
    for cand_field in sorted(common_keys):
        tag_map: dict[tuple[type[object], object], type[object]] = {}
        ok = True
        for dc, bl in zip(dcs, branch_literals):
            lv = bl[cand_field]
            tk = (type(lv), lv)
            if tk in tag_map:
                ok = False
                break
            tag_map[tk] = dc
        if ok:
            return (cand_field, types.MappingProxyType(tag_map))
    return ("", None)


def _classify_dc_field_plan(
    name: str,
    is_required: bool,
    getter: Callable[[object], object],
    raw_type: object,
) -> _DcFieldPlan:
    """入欄位元資料->預分類為快速編解碼計畫->回_DcFieldPlan"""
    try:
        cur = _unwrap_ref_leaf(raw_type, localns=None)
    except YscbError:
        return _DcFieldPlan(name, is_required, getter, raw_type, _FP_GENERIC)
    if type(cur) is type:
        if cur is str:
            return _DcFieldPlan(name, is_required, getter, raw_type, _FP_STR)
        if cur is int:
            return _DcFieldPlan(name, is_required, getter, raw_type, _FP_INT)
        if cur is bool:
            return _DcFieldPlan(name, is_required, getter, raw_type, _FP_BOOL)
        if cur is float:
            return _DcFieldPlan(name, is_required, getter, raw_type, _FP_FLOAT)
        if cur in _STR_VO_TYPES:
            return _DcFieldPlan(name, is_required, getter, raw_type, _FP_STR_VO, aux_type=cur)
        if _is_concrete_codec_dc(cur):
            return _DcFieldPlan(name, is_required, getter, raw_type, _FP_DC, aux_type=cur)
        return _DcFieldPlan(name, is_required, getter, raw_type, _FP_GENERIC)
    origin, args = get_origin(cur), get_args(cur)
    if origin is tuple and len(args) == 2 and args[1] is Ellipsis:
        elem = args[0]
        if elem is str:
            return _DcFieldPlan(name, is_required, getter, raw_type, _FP_TUPLE_STR)
        if _is_concrete_codec_dc(elem):
            return _DcFieldPlan(name, is_required, getter, raw_type, _FP_TUPLE_DC, aux_type=elem)
    if origin in (Union, UnionType):
        has_none = type(None) in args
        non_none = tuple(a for a in args if a is not type(None))
        if has_none and len(non_none) == 1:
            inner = non_none[0]
            if inner is str:
                return _DcFieldPlan(name, is_required, getter, raw_type, _FP_OPT_STR)
            if inner is int:
                return _DcFieldPlan(name, is_required, getter, raw_type, _FP_OPT_INT)
            if _is_concrete_codec_dc(inner):
                return _DcFieldPlan(name, is_required, getter, raw_type, _FP_OPT_DC, aux_type=inner)
        if non_none and all(_is_concrete_codec_dc(b) for b in non_none):
            dc_branches = cast(tuple[type[object], ...], non_none)
            tag_f, tag_m = _detect_union_dc_discriminator(dc_branches)
            return _DcFieldPlan(
                name,
                is_required,
                getter,
                raw_type,
                _FP_OPT_UNION_DC if has_none else _FP_UNION_DC,
                union_dcs=frozenset(dc_branches),
                union_tag_field=tag_f,
                union_tag_map=tag_m,
            )
    return _DcFieldPlan(name, is_required, getter, raw_type, _FP_GENERIC)


def _get_dc_codec_plan(dc_cls: type[object]) -> Optional[_DcCodecPlan]:
    """入非泛型@dataclass->查執行緒暫態備忘錄或弱引用欄位計畫快取(區域類別回None)->回_DcCodecPlan?"""
    if ".<locals>." in dc_cls.__qualname__ or _generic_type_params(dc_cls):
        return None
    cache = _CodecMetadataCache.instance()
    act_plans = cache.active.dc_plans
    if act_plans is not None:
        act_hit = act_plans.get(dc_cls)
        if act_hit is not None:
            return act_hit
    with cache.lock:
        hit = cache.dc_plans.get(dc_cls)
    if hit is not None:
        if act_plans is not None:
            act_plans[dc_cls] = hit
        return hit
    try:
        init_specs, hints, known = _get_dc_meta(dc_cls, None)
    except (_UnresolvedLocalHintError, YscbError):
        return None
    getters_by_name = dict(_get_dataclass_field_getters(dc_cls))
    if any(fn not in getters_by_name for fn, _ in init_specs):
        return None
    plans = tuple(
        _classify_dc_field_plan(fn, is_req, getters_by_name[fn], hints[fn])
        for fn, is_req in init_specs
    )
    plan = _DcCodecPlan(fields=plans, known=known)
    if act_plans is not None:
        act_plans[dc_cls] = plan
    with cache.lock:
        if dc_cls in cache.dc_meta:
            cache.dc_plans[dc_cls] = plan
    return plan


def _decode_field_fast(
    fp: _DcFieldPlan,
    rv: object,
    *,
    parent_path: str,
    next_depth: int,
    max_depth: int,
) -> object:
    """入欄位計畫與原始值->依預分類標籤無反射快速解碼並保留完整錯誤路徑->回強型別值"""
    if next_depth > max_depth:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Maximum nesting depth exceeded at {parent_path}.{fp.name}")
    k = fp.kind
    if k == _FP_STR:
        if type(rv) is str and rv.isascii():
            return rv
        return _decode_value(str, rv, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, localns=None)
    if k == _FP_INT:
        if type(rv) is int and INT64_MIN <= rv <= INT64_MAX:
            return rv
        return _decode_value(int, rv, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, localns=None)
    if k == _FP_BOOL:
        if type(rv) is bool:
            return rv
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected bool at {parent_path}.{fp.name}, got {type(rv).__name__}")
    if k == _FP_FLOAT:
        if type(rv) is float and math.isfinite(rv):
            return rv
        return _decode_value(float, rv, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, localns=None)
    if k == _FP_STR_VO and fp.aux_type is not None:
        if type(rv) is str:
            if not rv.isascii():
                _check_str_valid_utf8(rv, path=f"{parent_path}.{fp.name}")
            try:
                return _decode_str_vo_instance(fp.aux_type, rv)
            except YscbError:
                raise
            except (ValueError, TypeError) as exc:
                raise YscbError(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"Invalid {fp.aux_type.__name__} at {parent_path}.{fp.name}: {safe_exception_summary(exc)}",
                ) from exc
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"Expected string for {fp.aux_type.__name__} at {parent_path}.{fp.name}, got {type(rv).__name__}",
        )
    if k == _FP_OPT_STR:
        if rv is None:
            return None
        if type(rv) is str and rv.isascii():
            return rv
        return _decode_value(str, rv, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, localns=None)
    if k == _FP_OPT_INT:
        if rv is None:
            return None
        if type(rv) is int and INT64_MIN <= rv <= INT64_MAX:
            return rv
        return _decode_value(int, rv, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, localns=None)
    if k == _FP_TUPLE_STR:
        if isinstance(rv, (list, tuple)):
            if not rv:
                return ()
            if next_depth + 1 <= max_depth and all(type(x) is str and x.isascii() for x in rv):
                return tuple(rv)
        return _decode_value(fp.raw_type, rv, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, localns=None)
    if k == _FP_DC and fp.aux_type is not None:
        return _decode_dataclass(fp.aux_type, {}, rv, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, localns=None)
    if k == _FP_OPT_DC and fp.aux_type is not None:
        if rv is None:
            return None
        return _decode_dataclass(fp.aux_type, {}, rv, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, localns=None)
    if k == _FP_TUPLE_DC and fp.aux_type is not None:
        if isinstance(rv, (list, tuple)):
            if not rv:
                return ()
            dc_elem = fp.aux_type
            elem_depth = next_depth + 1
            if elem_depth <= max_depth:
                f_path = f"{parent_path}.{fp.name}"
                return tuple(_decode_dataclass(dc_elem, {}, item, path=f"{f_path}[{i}]", depth=elem_depth, max_depth=max_depth, localns=None) for i, item in enumerate(rv))
        return _decode_value(fp.raw_type, rv, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, localns=None)
    if k == _FP_OPT_UNION_DC and rv is None:
        return None
    if k in (_FP_UNION_DC, _FP_OPT_UNION_DC) and fp.union_tag_map is not None and isinstance(rv, cabc.Mapping):
        tag_val = rv.get(fp.union_tag_field)
        target_dc = (
            fp.union_tag_map.get((type(tag_val), tag_val))
            if type(tag_val) in (str, int, bool)
            else None
        )
        if target_dc is not None:
            return _decode_dataclass(target_dc, {}, rv, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, localns=None)
    return _decode_value(fp.raw_type, rv, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, localns=None)


def _decode_dataclass(
    dc_cls: type[object],
    tv_map: Mapping[object, object],
    raw: object,
    *,
    path: str,
    depth: int,
    max_depth: int,
    localns: Optional[Mapping[str, object]],
) -> object:
    """輸入前提：`dc_cls` 為目標 `@dataclass`，`tv_map` 為泛型代換表，`raw` 預期為 `Mapping`。核心轉換／檢查：拒絕任何未知多餘欄位與非 UTF-8 鍵、強制檢查必填欄位存在性，遞迴解碼各欄位後呼叫 `dc_cls(**init_kwargs)` 並捕獲 `__post_init__` 例外轉譯為 `CODEC_VALIDATION_FAILED`。回傳保證與拋錯條件：回傳目標 `@dataclass` 實例；缺欄、多欄或欄位校驗失敗時拋出 `YscbError`。"""
    if not isinstance(raw, cabc.Mapping):
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected mapping for {dc_cls.__name__} at {path}")
    plan = _get_dc_codec_plan(dc_cls) if (not tv_map and localns is None) else None
    if plan is not None:
        known = plan.known
        for raw_k in raw:
            if type(raw_k) is not str:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected string field key on {dc_cls.__name__} at {path}")
            if raw_k not in known:
                _check_str_valid_utf8(raw_k, path=path)
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unexpected field {raw_k!r} for {dc_cls.__name__} at {path}")
        next_depth = depth + 1
        init_kwargs: dict[str, object] = {}
        for fp in plan.fields:
            if fp.name in raw:
                init_kwargs[fp.name] = _decode_field_fast(fp, raw[fp.name], parent_path=path, next_depth=next_depth, max_depth=max_depth)
            elif fp.is_required:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Missing required field {dc_cls.__name__}.{fp.name} at {path}")
    else:
        init_specs, hints, known = _get_dc_meta(dc_cls, localns)
        for raw_k in raw:
            if type(raw_k) is not str:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected string field key on {dc_cls.__name__} at {path}")
            if raw_k not in known:
                _check_str_valid_utf8(raw_k, path=path)
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unexpected field {raw_k!r} for {dc_cls.__name__} at {path}")
        init_kwargs = {}
        for field_name, is_required in init_specs:
            if field_name in raw:
                ft = _substitute_typevars(hints[field_name], tv_map) if tv_map else hints[field_name]
                init_kwargs[field_name] = _decode_value(ft, raw[field_name], path=f"{path}.{field_name}", depth=depth + 1, max_depth=max_depth, localns=localns)
            elif is_required:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Missing required field {dc_cls.__name__}.{field_name} at {path}")
    try:
        return dc_cls(**init_kwargs)
    except YscbError:
        raise
    except (TypeError, ValueError) as exc:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Dataclass init failed for {dc_cls.__name__}: {safe_exception_summary(exc)}") from exc


def _decode_value(
    tp: object, raw: object, *, path: str, depth: int, max_depth: int, localns: Optional[Mapping[str, object]]
) -> object:
    """輸入前提：`tp` 為任意受支援目標型別，`raw` 為輸入值，`depth <= max_depth`。核心轉換／檢查：檢查深度上限，分派處理 `JsonValue`／裸容器、`TypeVar`、`Literal`、`Union`、參數化容器、純量與 `@dataclass`。回傳保證與拋錯條件：回傳解碼完成之強型別物件；超深或驗證失敗時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if depth > max_depth:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Maximum nesting depth exceeded at {path}")
    if type(tp) is type:
        if tp is str:
            if type(raw) is not str:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected str at {path}, got {type(raw).__name__}")
            return raw if raw.isascii() else _check_str_valid_utf8(raw, path=path)
        if tp is int:
            if type(raw) is not int:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected int at {path}, got {type(raw).__name__}")
            return _assert_int64_range(raw, path=path)
        if tp is bool:
            if type(raw) is not bool:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected bool at {path}, got {type(raw).__name__}")
            return raw
        if tp is float:
            if type(raw) is float:
                return _check_finite_float(raw, path=path)
            if type(raw) is int:
                _assert_int64_range(raw, path=path)
                return _check_finite_float(float(raw), path=path)
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected float at {path}, got {type(raw).__name__}")
        if tp is type(None):
            if raw is not None:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected None at {path}")
            return None
        if tp in _STR_VO_TYPES:
            if type(raw) is not str:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected str for {tp.__name__} at {path}")
            if not raw.isascii():
                _check_str_valid_utf8(raw, path=path)
            try:
                return _decode_str_vo_instance(tp, raw)
            except (YscbError, ValueError, TypeError) as exc:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Invalid {tp.__name__} at {path}: {safe_exception_summary(exc)}") from exc
        if tp is dict:
            return _strict_json_object(raw, as_wire=False, path=path, depth=depth, max_depth=max_depth)
        if tp not in _SCALAR_VO_TYPES and dataclasses.is_dataclass(tp) and not _generic_type_params(tp):
            return _decode_dataclass(tp, {}, raw, path=path, depth=depth, max_depth=max_depth, localns=localns)
    cur = _unwrap_ref_leaf(tp, localns=localns)
    origin = get_origin(cur)
    if _is_json_value_type(cur) or _is_untyped_wildcard(cur):
        return _strict_json(raw, as_wire=False, path=path, depth=depth, max_depth=max_depth)
    if cur is type(None):
        if raw is not None:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected None at {path}")
        return None
    if cur in (cabc.Mapping, Mapping) or _is_typing_json_object_type(cur):
        return types.MappingProxyType(_strict_json_object(raw, as_wire=False, path=path, depth=depth, max_depth=max_depth))
    if cur is dict or _is_mutable_json_object_type(cur):
        return _strict_json_object(raw, as_wire=False, path=path, depth=depth, max_depth=max_depth)
    if cur is list:
        return [_strict_json(x, as_wire=False, path=f"{path}[{i}]", depth=depth + 1, max_depth=max_depth) for i, x in enumerate(_ensure_json_seq(raw, path=path))]
    if cur in (cabc.Sequence, Sequence, tuple, Tuple):
        return tuple(_strict_json(x, as_wire=False, path=f"{path}[{i}]", depth=depth + 1, max_depth=max_depth) for i, x in enumerate(_ensure_json_seq(raw, path=path)))
    if cur is frozenset:
        try:
            return frozenset(_strict_json(x, as_wire=False, path=f"{path}[{i}]", depth=depth + 1, max_depth=max_depth) for i, x in enumerate(_ensure_json_seq(raw, path=path)))
        except TypeError as exc:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unhashable frozenset element at {path}: {safe_exception_summary(exc)}") from exc
    if isinstance(cur, TypeVar):
        if cur.__constraints__:
            return _first_match(cur.__constraints__, lambda b: _decode_value(b, raw, path=path, depth=depth, max_depth=max_depth, localns=localns), f"Value failed TypeVar {cur.__name__} at {path}")
        if cur.__bound__ is not None:
            return _decode_value(cur.__bound__, raw, path=path, depth=depth, max_depth=max_depth, localns=localns)
        return _strict_json(raw, as_wire=False, path=path, depth=depth, max_depth=max_depth)
    args = get_args(cur)
    if origin is Literal:
        return _decode_literal(cur, raw, path=path)
    if origin in (Union, UnionType):
        if raw is None and type(None) in args:
            return None
        if len(args) == 2 and type(None) in args:
            other_tp = args[0] if args[1] is type(None) else args[1]
            return _decode_value(other_tp, raw, path=path, depth=depth, max_depth=max_depth, localns=localns)
        return _first_match(args, lambda b: _decode_value(b, raw, path=path, depth=depth, max_depth=max_depth, localns=localns), f"Value failed union {cur!r} at {path}")
    if origin in (tuple, list, Sequence, cabc.Sequence, frozenset, dict, Mapping, cabc.Mapping):
        return _decode_container(origin, args, raw, path=path, depth=depth, max_depth=max_depth, localns=localns)
    if isinstance(origin, type) and origin not in _SCALAR_VO_TYPES and dataclasses.is_dataclass(origin):
        return _decode_dataclass(origin, dict(zip(_generic_type_params(origin), args)), raw, path=path, depth=depth, max_depth=max_depth, localns=localns)
    if isinstance(cur, type) and (cur in _SUPPORTED_SCALAR_CLASSES or issubclass(cur, Enum)):
        return _decode_scalar(cur, raw, path=path)
    if isinstance(cur, type) and dataclasses.is_dataclass(cur):
        return _decode_dataclass(cur, {}, raw, path=path, depth=depth, max_depth=max_depth, localns=localns)
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported target type {cur!r} at {path}")


def _decode_by_type(tp: object, raw: object, *, max_depth: int, localns: Optional[Mapping[str, object]]) -> object:
    """輸入前提：`tp` 為目標型別，`raw` 為輸入資料，`max_depth` 為深度上限。核心轉換：管理當前執行緒 `_ActiveCodecMemo` 生命週期，先執行 `_ensure_schema_valid_once` 再啟動 `_decode_value`。回傳保證與拋錯條件：回傳解碼實例，並於 `finally` 確保清理執行緒暫態備忘錄；失敗時拋出 `YscbError`。"""
    cache = _CodecMetadataCache.instance()
    act = cache.active
    owns_act = act.dc_meta is None
    if owns_act:
        act.dc_meta, act.valid_schemas, act.dc_plans, act.parent_realpath_memo = {}, set(), {}, {}
    try:
        _ensure_schema_valid_once(tp, localns=localns)
        return _decode_value(tp, raw, path="$", depth=0, max_depth=max_depth, localns=localns)
    except _UnresolvedLocalHintError as exc:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, str(exc)) from exc
    finally:
        if owns_act:
            act.dc_meta, act.valid_schemas, act.dc_plans, act.parent_realpath_memo = None, None, None, None


# 強型別執行期物件至線路安全 JSON 之防循環參照遞迴編碼管線
def _get_dataclass_field_getters(dc_cls: type[object]) -> tuple[FieldGetter, ...]:
    """輸入前提：`dc_cls` 為 `@dataclass` 類別。核心轉換／鎖狀態：先查執行緒局部 `dc_getters` 備忘錄，次於非局部類別讀取 `dc_getters` 弱引用快取，未命中時為所有 `init=True` 欄位預編譯 `operator.attrgetter` 元組並快取。回傳保證與拋錯條件：回傳 `(field_name, getter)` 元組，不拋出例外。"""
    cache = _CodecMetadataCache.instance()
    act_getters = cache.active.dc_getters
    if act_getters is not None and dc_cls in act_getters:
        return act_getters[dc_cls]
    local_dc = ".<locals>." in dc_cls.__qualname__
    if not local_dc:
        with cache.lock:
            cached = cache.dc_getters.get(dc_cls)
            if cached is not None:
                if act_getters is not None:
                    act_getters[dc_cls] = cached
                return cached
    getters = tuple((f.name, operator.attrgetter(f.name)) for f in dataclasses.fields(dc_cls) if f.init)
    if act_getters is not None:
        act_getters[dc_cls] = getters
    if not local_dc:
        with cache.lock:
            cache.dc_getters[dc_cls] = getters
    return getters


def _sort_encoded_frozenset(items: list[JsonValue]) -> list[JsonValue]:
    """輸入前提：`items` 為已編碼完畢之 `frozenset` 元素 JSON 值串列。核心轉換：依正規化 JSON 字串鍵排序，確保無序集合序列化具備跨進程確定性（Canonical Determinism）。回傳保證與拋錯條件：回傳確定性排序後之 `list[JsonValue]`。"""
    if len(items) <= 1:
        return items
    return sorted(items, key=lambda x: json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False))


def _encode_untyped_value(val: object, *, path: str, depth: int, max_depth: int, active_ids: set[int]) -> JsonValue:
    """輸入前提：`val` 為未指定靜態型別之待編碼物件，`active_ids` 追蹤活躍容器與實例 `id`。核心轉換／檢查：檢查深度與循環參照，將純量、`bytes`（轉 Base64）、`Enum`、值物件、`@dataclass` 與標準容器遞迴轉為嚴格線路 JSON 值。回傳保證與拋錯條件：回傳全新 `JsonValue`；遇不支援型別（如 `set`）、超深或循環參照時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if depth > max_depth:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Maximum nesting depth exceeded at {path}")
    if val is None or type(val) is bool:
        return val
    if type(val) is int:
        return _assert_int64_range(val, path=path)
    if type(val) is float:
        return _check_finite_float(val, path=path)
    if type(val) is str:
        return _check_str_valid_utf8(val, path=path)
    if type(val) is bytes:
        return base64.b64encode(val).decode("ascii")
    if isinstance(val, Enum):
        _get_enum_table(type(val))
        return val.value
    if type(val) is SnapshotGen:
        return val.value
    if type(val) in _STR_VO_TYPES:
        return str(val)
    if isinstance(val, (type, set)):
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported value type {type(val).__name__} at {path}")
    if dataclasses.is_dataclass(val):
        return _encode_dataclass_checked(type(val), {}, val, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids)
    obj_id = id(val)
    if obj_id in active_ids:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Circular reference detected at {path}")
    if isinstance(val, (list, tuple, frozenset, cabc.Mapping)):
        active_ids.add(obj_id)
        try:
            if isinstance(val, (list, tuple)):
                return [_encode_untyped_value(x, path=f"{path}[{i}]", depth=depth + 1, max_depth=max_depth, active_ids=active_ids) for i, x in enumerate(val)]
            if isinstance(val, frozenset):
                return _sort_encoded_frozenset([_encode_untyped_value(x, path=f"{path}[{i}]", depth=depth + 1, max_depth=max_depth, active_ids=active_ids) for i, x in enumerate(val)])
            out: MutableJsonObject = {}
            for k, v in val.items():
                if type(k) is not str:
                    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected str map key at {path}")
                _check_str_valid_utf8(k, path=path)
                out[k] = _encode_untyped_value(v, path=f"{path}.{k}", depth=depth + 1, max_depth=max_depth, active_ids=active_ids)
            return out
        finally:
            active_ids.remove(obj_id)
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported value type {type(val).__name__} at {path}")


def _encode_map_key(key_tp: object, val: object, *, path: str) -> str:
    """輸入前提：`key_tp` 為宣告之映射鍵型別，`val` 為執行期鍵物件。核心轉換／檢查：驗證執行期鍵精確符合宣告之 `key_tp`（拒絕型別漂移），並透過 `_canonical_map_key_str` 轉為字串鍵。回傳保證與拋錯條件：回傳正規化字串鍵 `str`；型別不符時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    k = _resolve_schema_refs(key_tp, None)
    if isinstance(k, TypeVar):
        branches = k.__constraints__ or ((k.__bound__,) if k.__bound__ is not None else ())
        if not branches:
            return _canonical_map_key_str(val, path=path)
        return _first_match(branches, lambda b: _encode_map_key(b, val, path=path), f"Map key {val!r} failed TypeVar {k.__name__} at {path}")
    origin, args = get_origin(k), get_args(k)
    if origin in (Union, UnionType):
        return _first_match(args, lambda b: _encode_map_key(b, val, path=path), f"Map key {val!r} failed union {k!r} at {path}")
    if origin is Literal:
        for arg in args:
            if type(val) is type(arg) and val == arg:
                return _canonical_map_key_str(arg, path=path)
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Map key {val!r} does not match {k!r} at {path}")
    if k is str:
        if type(val) is not str:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected str map key at {path}")
        return _check_str_valid_utf8(val, path=path)
    if k is bool:
        if type(val) is not bool:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected bool map key at {path}")
        return "true" if val else "false"
    if k is int:
        if type(val) is not int:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected int map key at {path}")
        return str(_assert_int64_range(val, path=path))
    if isinstance(k, type) and (k in _SCALAR_VO_TYPES or issubclass(k, Enum)):
        if type(val) is not k:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected {k.__name__} map key at {path}")
        return _canonical_map_key_str(val, path=path)
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported map key schema {k!r} at {path}")


def _encode_scalar_typed(tp: type[object], val: object, *, path: str) -> JsonValue:
    """輸入前提：`tp` 為宣告之純量／值物件／`Enum` 類別，`val` 為執行期值。核心轉換／檢查：強制 `type(val) is tp` 精確匹配（不允許 `int` 冒充宣告之 `float`），驗證範圍與編碼後轉為線路 JSON 純量。回傳保證與拋錯條件：回傳合法 `JsonValue`；型別漂移或越界拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if type(val) is not tp:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected {tp.__name__} at {path}")
    if tp is str:
        return _check_str_valid_utf8(val, path=path)
    if tp is int:
        return _assert_int64_range(val, path=path)
    if tp is bool:
        return val
    if tp is float:
        return _check_finite_float(val, path=path)
    if tp is SnapshotGen:
        return val.value
    if tp is bytes:
        return base64.b64encode(val).decode("ascii")
    if tp in _STR_VO_TYPES:
        return str(val)
    if issubclass(tp, Enum):
        _get_enum_table(tp)
        return val.value
    return str(val)


def _encode_literal_typed(tp: object, val: object, *, path: str) -> JsonValue:
    """輸入前提：`tp` 為 `Literal[...]`，`val` 為執行期值。核心轉換／檢查：確認 `val` 型別與值精確命中宣告之某個字面量分支並轉為線路表示。回傳保證與拋錯條件：回傳線路 `JsonValue`；未命中拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    for arg in get_args(tp):
        if type(val) is type(arg) and val == arg:
            if isinstance(val, Enum):
                _get_enum_table(type(val))
                return val.value
            if type(val) is bytes:
                return base64.b64encode(val).decode("ascii")
            if type(val) is int:
                return _assert_int64_range(val, path=path)
            if type(val) is str:
                return _check_str_valid_utf8(val, path=path)
            return val
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Value {val!r} does not match {tp!r} at {path}")


def _encode_container_typed(
    origin: object, args: tuple[object, ...], val: object, *, path: str, depth: int, max_depth: int, active_ids: set[int]
) -> JsonValue:
    """輸入前提：`origin` 與 `args` 為宣告之參數化容器型別，`val` 為執行期容器，`active_ids` 防循環參照。核心轉換／檢查：追蹤並釋放 `id(val)`，驗證容器自身型別與長度符合宣告，遞迴編碼元素並攔截序列化後之映射鍵碰撞。回傳保證與拋錯條件：回傳全新 `list` 或 `MutableJsonObject`；循環參照、型別不符或鍵碰撞拋出 `YscbError`。"""
    obj_id = id(val)
    if obj_id in active_ids:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Circular reference detected at {path}")
    active_ids.add(obj_id)
    try:
        if origin is tuple:
            if not isinstance(val, tuple):
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected tuple at {path}, got {type(val).__name__}")
            if not args or args == ((),):
                if val:
                    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected empty tuple at {path}")
                return []
            if len(args) == 2 and args[1] is Ellipsis:
                return [_encode_declared_value(args[0], item, path=f"{path}[{i}]", depth=depth + 1, max_depth=max_depth, active_ids=active_ids) for i, item in enumerate(val)]
            if len(val) != len(args):
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected tuple length {len(args)} at {path}, got {len(val)}")
            return [_encode_declared_value(t_i, v_i, path=f"{path}[{i}]", depth=depth + 1, max_depth=max_depth, active_ids=active_ids) for i, (t_i, v_i) in enumerate(zip(args, val))]
        if origin in (list, Sequence, cabc.Sequence):
            if (origin is list and type(val) is not list) or (origin is not list and not isinstance(val, (list, tuple))):
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected sequence at {path}, got {type(val).__name__}")
            return [_encode_declared_value(args[0], item, path=f"{path}[{i}]", depth=depth + 1, max_depth=max_depth, active_ids=active_ids) for i, item in enumerate(val)]
        if origin is frozenset:
            if not isinstance(val, frozenset):
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected frozenset at {path}, got {type(val).__name__}")
            return _sort_encoded_frozenset([_encode_declared_value(args[0], item, path=f"{path}[{i}]", depth=depth + 1, max_depth=max_depth, active_ids=active_ids) for i, item in enumerate(val)])
        if (origin is dict and not isinstance(val, dict)) or (origin is not dict and not isinstance(val, cabc.Mapping)):
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected mapping at {path}, got {type(val).__name__}")
        out: MutableJsonObject = {}
        for k, v in val.items():
            k_str = _encode_map_key(args[0], k, path=f"{path}[{k!r}]")
            if k_str in out:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Duplicate serialized map key {k_str!r} at {path}")
            out[k_str] = _encode_declared_value(args[1], v, path=f"{path}.{k_str}", depth=depth + 1, max_depth=max_depth, active_ids=active_ids)
        return out
    finally:
        active_ids.remove(obj_id)


def _has_erased_or_open_generic_for_encode(tp: object, seen: Optional[set[int]] = None) -> bool:
    """輸入前提：`tp` 為待檢查之型別標記。核心轉換：遞迴判定型別樹中是否包含未具體化之泛型 `@dataclass`（Python 執行期實例擦除型別參數）、開放 `TypeVar` 或未決區域註記。回傳保證與拋錯條件：含擦除或開放泛型回傳 `True`，否則回傳 `False`。"""
    walk_seen = seen if seen is not None else set()
    obj_id = id(tp)
    if obj_id in walk_seen:
        return False
    walk_seen.add(obj_id)
    if get_origin(tp) is Annotated:
        tp = get_args(tp)[0]
    try:
        cur = _unwrap_ref_leaf(tp, localns=None)
    except YscbError:
        return True
    if _is_forbidden_any_type(cur) or get_origin(cur) is ClassVar:
        return False
    if isinstance(cur, TypeVar):
        return True
    origin, args = get_origin(cur), get_args(cur)
    if origin is not None:
        return any(_has_erased_or_open_generic_for_encode(a, walk_seen) for a in args if a is not Ellipsis)
    if isinstance(cur, type) and cur not in _SCALAR_VO_TYPES and dataclasses.is_dataclass(cur):
        if _generic_type_params(cur):
            return True
        try:
            _, sub_hints, _ = _get_dc_meta(cur, None)
        except (_UnresolvedLocalHintError, YscbError):
            return True
        return any(_has_erased_or_open_generic_for_encode(ft, walk_seen) for ft in sub_hints.values())
    return False


def _assert_no_forbidden_encode_hint(tp: object, seen: Optional[set[int]] = None) -> None:
    """輸入前提：`tp` 為執行期編碼遇到之欄位型別註記。核心轉換／檢查：即使在泛型實例型別參數被擦除時，仍遞迴掃描並強制攔截禁用之 `typing.Any` 與 `ClassVar`。回傳保證與拋錯條件：通過回傳 `None`；含禁用註記時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    walk_seen = seen if seen is not None else set()
    obj_id = id(tp)
    if obj_id in walk_seen:
        return
    walk_seen.add(obj_id)
    if _is_forbidden_any_type(tp) or get_origin(tp) is ClassVar:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "Forbidden Any or ClassVar in DataclassCodec schema")
    if get_origin(tp) is Annotated:
        _assert_no_forbidden_encode_hint(get_args(tp)[0], walk_seen)
        return
    try:
        cur = _unwrap_ref_leaf(tp, localns=None)
    except YscbError:
        return
    if _is_forbidden_any_type(cur) or get_origin(cur) is ClassVar:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "Forbidden Any or ClassVar in DataclassCodec schema")
    if isinstance(cur, TypeVar):
        if cur.__bound__ is not None:
            _assert_no_forbidden_encode_hint(cur.__bound__, walk_seen)
        for c_tp in cur.__constraints__:
            _assert_no_forbidden_encode_hint(c_tp, walk_seen)
        return
    for a_tp in get_args(cur):
        if a_tp is not Ellipsis:
            _assert_no_forbidden_encode_hint(a_tp, walk_seen)


def _encode_field_fast(
    fp: _DcFieldPlan,
    val: object,
    *,
    parent_path: str,
    next_depth: int,
    max_depth: int,
    active_ids: set[int],
) -> JsonValue:
    """入欄位計畫與執行期值->依預分類標籤無反射快速編碼並保留完整錯誤路徑->回JsonValue"""
    if next_depth > max_depth:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Maximum nesting depth exceeded at {parent_path}.{fp.name}")
    k = fp.kind
    if k == _FP_STR:
        if type(val) is str and val.isascii():
            return val
        return _encode_declared_value(str, val, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, active_ids=active_ids)
    if k == _FP_INT:
        if type(val) is int and INT64_MIN <= val <= INT64_MAX:
            return val
        return _encode_declared_value(int, val, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, active_ids=active_ids)
    if k == _FP_BOOL:
        if type(val) is bool:
            return val
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected bool at {parent_path}.{fp.name}")
    if k == _FP_FLOAT:
        if type(val) is float and math.isfinite(val):
            return val
        return _encode_declared_value(float, val, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, active_ids=active_ids)
    if k == _FP_STR_VO and fp.aux_type is not None:
        if type(val) is fp.aux_type:
            s_val = str(val)
            return s_val if s_val.isascii() else _check_str_valid_utf8(s_val, path=f"{parent_path}.{fp.name}")
        return _encode_declared_value(fp.aux_type, val, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, active_ids=active_ids)
    if k == _FP_OPT_STR:
        if val is None:
            return None
        if type(val) is str and val.isascii():
            return val
        return _encode_declared_value(str, val, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, active_ids=active_ids)
    if k == _FP_OPT_INT:
        if val is None:
            return None
        if type(val) is int and INT64_MIN <= val <= INT64_MAX:
            return val
        return _encode_declared_value(int, val, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, active_ids=active_ids)
    if k == _FP_TUPLE_STR:
        if type(val) is tuple:
            if not val:
                return []
            if next_depth + 1 <= max_depth and all(type(x) is str and x.isascii() for x in val):
                return list(val)
        return _encode_declared_value(fp.raw_type, val, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, active_ids=active_ids)
    if k == _FP_DC and fp.aux_type is not None:
        return _encode_dataclass_checked(fp.aux_type, {}, val, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, active_ids=active_ids)
    if k == _FP_OPT_DC and fp.aux_type is not None:
        if val is None:
            return None
        return _encode_dataclass_checked(fp.aux_type, {}, val, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, active_ids=active_ids)
    if k == _FP_TUPLE_DC and fp.aux_type is not None:
        if type(val) is tuple:
            if not val:
                return []
            dc_elem = fp.aux_type
            elem_depth = next_depth + 1
            if elem_depth <= max_depth:
                f_path = f"{parent_path}.{fp.name}"
                return [_encode_dataclass_checked(dc_elem, {}, item, path=f"{f_path}[{i}]", depth=elem_depth, max_depth=max_depth, active_ids=active_ids) for i, item in enumerate(val)]
        return _encode_declared_value(fp.raw_type, val, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, active_ids=active_ids)
    if k == _FP_OPT_UNION_DC and val is None:
        return None
    if k in (_FP_UNION_DC, _FP_OPT_UNION_DC) and fp.union_dcs is not None:
        v_cls = type(val)
        if v_cls in fp.union_dcs:
            return _encode_dataclass_checked(v_cls, {}, val, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, active_ids=active_ids)
    return _encode_declared_value(fp.raw_type, val, path=f"{parent_path}.{fp.name}", depth=next_depth, max_depth=max_depth, active_ids=active_ids)


def _encode_dataclass_checked(
    dc_cls: type[object], tv_map: Mapping[object, object], obj: object, *, path: str, depth: int, max_depth: int, active_ids: set[int]
) -> MutableJsonObject:
    """輸入前提：`dc_cls` 為預期 `@dataclass` 類別，`tv_map` 為泛型綁定，`obj` 為執行期實例。核心轉換／檢查：驗證深度、`type(obj) is dc_cls`（拒絕子類別混充）與循環參照，檢驗 Schema 無禁用註記後按宣告欄位編碼為新字典。回傳保證與拋錯條件：回傳全新 `MutableJsonObject`；超深、循環或欄位違規時拋出 `YscbError`。"""
    if depth > max_depth:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Maximum nesting depth exceeded at {path}")
    if type(obj) is not dc_cls:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected {dc_cls.__name__} at {path}, got {type(obj).__name__}")
    obj_id = id(obj)
    if obj_id in active_ids:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Circular reference detected at {path}")
    active_ids.add(obj_id)
    try:
        try:
            _, hints, _ = _get_dc_meta(dc_cls, None)
        except _UnresolvedLocalHintError:
            hints = None
        has_generic_params = bool(_generic_type_params(dc_cls))
        skip_field_hint_check = False
        if hints is not None and not tv_map and not has_generic_params:
            cache = _CodecMetadataCache.instance()
            act_enc = cache.active.valid_encode_dcs
            if act_enc is not None and dc_cls in act_enc:
                skip_field_hint_check = True
            else:
                globally_valid = False
                is_non_local = ".<locals>." not in dc_cls.__qualname__
                if is_non_local:
                    with cache.lock:
                        globally_valid = (dc_cls in cache.valid_type_schemas) or (dc_cls in cache.valid_encode_dcs)
                if not globally_valid:
                    if _has_erased_or_open_generic_for_encode(dc_cls):
                        for raw_ft in hints.values():
                            _assert_no_forbidden_encode_hint(raw_ft)
                    else:
                        _ensure_schema_valid_once(dc_cls, localns=None)
                    if is_non_local:
                        with cache.lock:
                            if dc_cls in cache.dc_meta:
                                cache.valid_encode_dcs.add(dc_cls)
                if act_enc is not None:
                    act_enc.add(dc_cls)
                skip_field_hint_check = True
        out: MutableJsonObject = {}
        plan = _get_dc_codec_plan(dc_cls) if (hints is not None and not tv_map and skip_field_hint_check) else None
        if plan is not None:
            next_depth = depth + 1
            for fp in plan.fields:
                out[fp.name] = _encode_field_fast(fp, fp.getter(obj), parent_path=path, next_depth=next_depth, max_depth=max_depth, active_ids=active_ids)
            return out
        for field_name, getter in _get_dataclass_field_getters(dc_cls):
            val = getter(obj)
            if hints is None:
                out[field_name] = _encode_untyped_value(val, path=f"{path}.{field_name}", depth=depth + 1, max_depth=max_depth, active_ids=active_ids)
            else:
                ft = _substitute_typevars(hints[field_name], tv_map) if tv_map else hints[field_name]
                if tv_map:
                    if _has_erased_or_open_generic_for_encode(ft):
                        _assert_no_forbidden_encode_hint(ft)
                    else:
                        _ensure_schema_valid_once(ft, localns=None)
                elif not skip_field_hint_check:
                    _assert_no_forbidden_encode_hint(ft)
                out[field_name] = _encode_declared_value(ft, val, path=f"{path}.{field_name}", depth=depth + 1, max_depth=max_depth, active_ids=active_ids)
        return out
    finally:
        active_ids.remove(obj_id)


_BARE_ENCODE_CHECKS: Final[tuple[tuple[tuple[object, ...], type[object] | tuple[type[object], ...]], ...]] = (
    ((dict,), dict),
    ((cabc.Mapping, Mapping), cabc.Mapping),
    ((list,), list),
    ((tuple, Tuple), tuple),
    ((cabc.Sequence, Sequence), (list, tuple)),
    ((frozenset,), frozenset),
)


def _encode_declared_value(
    tp: object, val: object, *, path: str, depth: int, max_depth: int, active_ids: set[int]
) -> JsonValue:
    """輸入前提：`tp` 為宣告型別，`val` 為執行期值，`depth <= max_depth`。核心轉換／檢查：依宣告型別嚴格分派驗證並序列化為線路 JSON 結構。回傳保證與拋錯條件：回傳 `JsonValue`；執行期值與宣告型別不符時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
    if depth > max_depth:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Maximum nesting depth exceeded at {path}")
    if type(tp) is type:
        if tp is str:
            if type(val) is not str:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected str at {path}")
            return val if val.isascii() else _check_str_valid_utf8(val, path=path)
        if tp is int:
            if type(val) is not int:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected int at {path}")
            return _assert_int64_range(val, path=path)
        if tp is bool:
            if type(val) is not bool:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected bool at {path}")
            return val
        if tp is float:
            if type(val) is not float:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected float at {path}")
            return _check_finite_float(val, path=path)
        if tp is type(None):
            if val is not None:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected None at {path}")
            return None
        if tp in _STR_VO_TYPES:
            if type(val) is not tp:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected {tp.__name__} at {path}")
            return str(val)
        if tp is dict:
            if not isinstance(val, dict):
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected {tp!r} at {path}")
            return _encode_untyped_value(val, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids)
        if tp not in _SCALAR_VO_TYPES and dataclasses.is_dataclass(tp) and not _generic_type_params(tp):
            return _encode_dataclass_checked(tp, {}, val, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids)
    cur = _unwrap_ref_leaf(tp, localns=None)
    origin = get_origin(cur)
    if _is_json_value_type(cur):
        return _strict_json(val, as_wire=True, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids)
    if _is_untyped_wildcard(cur):
        return _encode_untyped_value(val, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids)
    if cur is type(None):
        if val is not None:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected None at {path}")
        return None
    for forms, expected_inst in _BARE_ENCODE_CHECKS:
        if cur in forms:
            if not isinstance(val, expected_inst) or (cur is list and type(val) is not list):
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Expected {cur!r} at {path}")
            return _encode_untyped_value(val, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids)
    if isinstance(cur, TypeVar):
        if cur.__constraints__:
            return _first_match(cur.__constraints__, lambda b: _encode_declared_value(b, val, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids), f"Value failed TypeVar {cur.__name__} at {path}")
        if cur.__bound__ is not None:
            return _encode_declared_value(cur.__bound__, val, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids)
        return _encode_untyped_value(val, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids)
    args = get_args(cur)
    if origin is Literal:
        return _encode_literal_typed(cur, val, path=path)
    if origin in (Union, UnionType):
        if val is None and type(None) in args:
            return None
        if len(args) == 2 and type(None) in args:
            other_tp = args[0] if args[1] is type(None) else args[1]
            return _encode_declared_value(other_tp, val, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids)
        return _first_match(args, lambda b: _encode_declared_value(b, val, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids), f"Value failed union {cur!r} at {path}")
    if origin in (tuple, list, Sequence, cabc.Sequence, frozenset, dict, Mapping, cabc.Mapping):
        return _encode_container_typed(origin, args, val, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids)
    if isinstance(origin, type) and origin not in _SCALAR_VO_TYPES and dataclasses.is_dataclass(origin):
        return _encode_dataclass_checked(origin, dict(zip(_generic_type_params(origin), args)), val, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids)
    if isinstance(cur, type) and (cur in _SUPPORTED_SCALAR_CLASSES or issubclass(cur, Enum)):
        return _encode_scalar_typed(cur, val, path=path)
    if isinstance(cur, type) and dataclasses.is_dataclass(cur):
        return _encode_dataclass_checked(cur, {}, val, path=path, depth=depth, max_depth=max_depth, active_ids=active_ids)
    raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported declared type {cur!r} at {path}")


def _encode_by_type(expected_type: Optional[object], obj: object, *, max_depth: int) -> JsonValue:
    """輸入前提：`expected_type` 為選填之宣告型別（`None` 表依執行期實例自描述編碼），`obj` 為待編碼物件。核心轉換：管理執行緒局部 `_ActiveCodecMemo` 與防環集合 `active_ids`，執行無型別或強型別編碼。回傳保證與拋錯條件：回傳線路安全 `JsonValue`；違規時拋出 `YscbError`。"""
    cache = _CodecMetadataCache.instance()
    act = cache.active
    owns_act = act.dc_meta is None
    if owns_act:
        act.dc_meta, act.valid_schemas, act.dc_getters, act.valid_encode_dcs, act.dc_plans = {}, set(), {}, set(), {}
    try:
        active_ids: set[int] = set()
        if expected_type is None:
            return _encode_untyped_value(obj, path="$", depth=0, max_depth=max_depth, active_ids=active_ids)
        _ensure_schema_valid_once(expected_type, localns=None)
        return _encode_declared_value(expected_type, obj, path="$", depth=0, max_depth=max_depth, active_ids=active_ids)
    except _UnresolvedLocalHintError as exc:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, str(exc)) from exc
    finally:
        if owns_act:
            act.dc_meta, act.valid_schemas, act.dc_getters, act.valid_encode_dcs, act.dc_plans = None, None, None, None, None


def _class_or_fields_mention_prefix(dc_cls: type[object], hints: Mapping[str, object], prefix: str) -> bool:
    """輸入前提：`dc_cls` 與其欄位 `hints` 為快取項目，`prefix` 為待驅逐模組前綴。核心轉換：檢查類別本身或任一欄位型別是否引用該模組前綴。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
    return _type_mentions_module_prefix(dc_cls, prefix) or any(_type_mentions_module_prefix(ft, prefix) for ft in hints.values())


# DataclassCodec 公開靜態門面（支援雙向編解碼、正規雜湊與插件卸載快取驅逐）
class DataclassCodec:
    """純標準庫零依賴強型別雙向編解碼無狀態靜態門面類別。Post-init Invariants：提供 `@dataclass`、值物件與嚴格 JSON 間之對稱轉換、正規化 SHA-256 雜湊與插件熱卸載快取驅逐，所有驗證失敗統一拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""

    @staticmethod
    def encode(obj: object) -> JsonValue:
        """輸入前提：`obj` 為任意受支援之 `@dataclass`、值物件、列舉、標準容器或 JSON 純量。核心轉換：以使用者深度上限 `_MAX_CODEC_DEPTH` 執行自描述編碼與防環檢查。回傳保證與拋錯條件：回傳線路安全 `JsonValue`；含不支援型別、超深或循環參照時拋出 `YscbError`。"""
        return _encode_by_type(None, obj, max_depth=_MAX_CODEC_DEPTH)

    @staticmethod
    def encode_typed(expected_type: object, obj: object) -> JsonValue:
        """輸入前提：`expected_type` 為合法 Schema 型別，`obj` 為待編碼值。核心轉換：先驗證 `expected_type` Schema 合法，再強制 `obj` 嚴格匹配宣告型別進行編碼。回傳保證與拋錯條件：回傳 `JsonValue`；Schema 非法或型別不匹配時拋出 `YscbError`。"""
        return _encode_by_type(expected_type, obj, max_depth=_MAX_CODEC_DEPTH)

    @staticmethod
    def encode_object(obj: object, *, expected_type: Optional[object] = None) -> MutableJsonObject:
        """輸入前提：`obj` 預期編碼結果為頂層 JSON 物件（如 `@dataclass` 或 `Mapping`），`expected_type` 為選填宣告型別。核心轉換：執行編碼並強制確認結果為 `dict`。回傳保證與拋錯條件：回傳全新 `MutableJsonObject`；結果非 JSON 物件時拋出 `YscbError`。"""
        encoded = _encode_by_type(expected_type, obj, max_depth=_MAX_CODEC_DEPTH)
        if type(encoded) is not dict:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"encode_object expected JSON object, got {type(encoded).__name__}")
        return encoded

    @staticmethod
    def encode_envelope(obj: object) -> MutableJsonObject:
        """輸入前提：`obj` 為包裹外層協定信封之頂層結構。核心轉換：放寬深度上限至 `_MAX_CODEC_DEPTH + _ENVELOPE_DEPTH_HEADROOM`（預留信封層級緩衝）編碼並確認結果為 `dict`。回傳保證與拋錯條件：回傳 `MutableJsonObject`；非物件或超深時拋出 `YscbError`。"""
        encoded = _encode_by_type(None, obj, max_depth=_MAX_CODEC_DEPTH + _ENVELOPE_DEPTH_HEADROOM)
        if type(encoded) is not dict:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"encode_envelope expected JSON object, got {type(encoded).__name__}")
        return encoded

    @staticmethod
    def decode_envelope(target_cls: type[T], raw: JsonValue) -> T:
        """輸入前提：`target_cls` 為外層協定信封型別，`raw` 為線路 JSON 值。核心轉換：以含信封緩衝之深度上限執行強型別解碼。回傳保證與拋錯條件：回傳 `target_cls` 實例；驗證失敗拋出 `YscbError`。"""
        return _decode_by_type(target_cls, raw, max_depth=_MAX_CODEC_DEPTH + _ENVELOPE_DEPTH_HEADROOM, localns=None)

    @overload
    @staticmethod
    def decode(target_cls: type[T], raw: JsonValue, *, localns: Optional[Mapping[str, object]] = None) -> T:
        ...

    @overload
    @staticmethod
    def decode(target_cls: object, raw: JsonValue, *, localns: Optional[Mapping[str, object]] = None) -> object:
        ...

    @staticmethod
    def decode(target_cls: object, raw: JsonValue, *, localns: Optional[Mapping[str, object]] = None) -> object:
        """輸入前提：`target_cls` 為目標 `@dataclass` 或受支援 Schema 型別，`raw` 為不可信 `JsonValue`，`localns` 為選填區域型別命名空間。核心轉換：驗證目標 Schema 並以 `_MAX_CODEC_DEPTH` 執行嚴格解碼（拒絕未知欄位、隱式轉型與非正規值）。回傳保證與拋錯條件：回傳目標強型別實例；違規時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
        return _decode_by_type(target_cls, raw, max_depth=_MAX_CODEC_DEPTH, localns=localns)

    @staticmethod
    def canonical_hash(raw: object) -> str:
        """輸入前提：`raw` 為可由 `DataclassCodec.encode` 編碼之物件。核心轉換：先正規化編碼（含 `frozenset` 確定性排序），再以鍵排序緊湊 ASCII JSON 計算 SHA-256 十六進位摘要。回傳保證與拋錯條件：回傳 64 字元小寫 hex `str`；不可編碼時拋出 `YscbError`。"""
        encoded = DataclassCodec.encode(raw)
        wire_bytes = json.dumps(encoded, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")
        return hashlib.sha256(wire_bytes).hexdigest()

    @staticmethod
    def evict_module_prefix(module_prefix: str) -> None:
        """輸入前提：`module_prefix` 必須為精確純 `str` 模組前綴（如卸載中之插件套件名）。核心轉換／鎖狀態：於 `_CodecMetadataCache.lock` 下清除所有直接或透過欄位間接引用該模組前綴之快取條目，並觸發 `typing._cleanups` 釋放標準庫泛型快取以防舊類別殘留。回傳保證與拋錯條件：回傳 `None`；`module_prefix` 非純 `str` 時拋出 `YscbError`。"""
        if type(module_prefix) is not str:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, "module_prefix must be str")
        clean = module_prefix.strip(".")
        if not clean:
            return
        dot_pkg = f"{clean}."
        cache = _CodecMetadataCache.instance()
        with cache.lock:
            evicted_cls: set[type[object]] = set()
            for cls_k, meta in list(cache.dc_meta.items()):
                if _class_or_fields_mention_prefix(cls_k, meta[1], clean):
                    evicted_cls.add(cls_k)
                    cache.dc_meta.pop(cls_k, None)
            for cls_k in list(cache.dc_getters):
                if cls_k in evicted_cls or _type_mentions_module_prefix(cls_k, clean):
                    cache.dc_getters.pop(cls_k, None)
            for cls_k in list(cache.dc_plans):
                if cls_k in evicted_cls or _type_mentions_module_prefix(cls_k, clean):
                    cache.dc_plans.pop(cls_k, None)
            for enum_k in list(cache.enum_tables):
                if _obj_in_module_prefix(enum_k, clean, dot_pkg):
                    cache.enum_tables.pop(enum_k, None)
            for valid_k in list(cache.valid_type_schemas):
                if valid_k in evicted_cls or _type_mentions_module_prefix(valid_k, clean):
                    cache.valid_type_schemas.discard(valid_k)
            for valid_enc_k in list(cache.valid_encode_dcs):
                if valid_enc_k in evicted_cls or _type_mentions_module_prefix(valid_enc_k, clean):
                    cache.valid_encode_dcs.discard(valid_enc_k)
            for fn_k, cached_v in list(cache.callable_payloads.items()):
                if _obj_in_module_prefix(fn_k, clean, dot_pkg) or (cached_v[1] is not None and _type_mentions_module_prefix(cached_v[1], clean)):
                    cache.callable_payloads.pop(fn_k, None)
            try:
                # Why: Python 標準庫 typing 內部會快取參數化泛型類別引用，模組熱卸載時必須一併呼叫 _cleanups 釋放舊類別
                cleanups = typing._cleanups
            except AttributeError:
                cleanups = ()
            for cleanup in cleanups:
                if callable(cleanup):
                    cleanup()


# JSON Schema Draft 2020-12 遞迴導出與機密預設值隱匿引擎 SchemaExporter
@dataclass(slots=True)
class _FndAnnotatedMetaInfo:
    """從多層 `Annotated[...]` 擷取之底層核心型別、欄位說明文字與 `x-yscb-merge` 合併策略暫態容器。Post-init Invariants：僅於 `SchemaExporter` 單次匯出過程內部使用。"""
    base_type: object
    description: Optional[str] = None
    merge_strategy: Optional[str] = None


@dataclass(slots=True)
class _FndSchemaExportCtx:
    """單次 `SchemaExporter.export` 呼叫期間維護 `$defs` 定義表、遞迴建構中集合（防自參照無窮遞迴）與根模型自我引用標記之上下文狀態。Post-init Invariants：每次匯出獨立配置，不跨呼叫共享。"""
    defs: dict[str, MutableJsonObject]
    in_progress: set[str]
    key_to_def: dict[object, str]
    root_key: Optional[object] = None
    root_referenced: bool = False


def _extract_annotated_meta(tp: object) -> _FndAnnotatedMetaInfo:
    """輸入前提：`tp` 為可能包裹一層或多層 `Annotated` 之型別。核心轉換：由外而內剝離 `Annotated`，提取字串、字典或描述器 `@dataclass` 中之 `description`/`summary` 與 `merge` 策略列舉值。回傳保證與拋錯條件：回傳 `_FndAnnotatedMetaInfo`，不拋出例外。"""
    cur = tp
    desc: Optional[str] = None
    merge_tag: Optional[str] = None
    while get_origin(cur) is Annotated:
        for meta in cur.__metadata__:
            if type(meta) is str and meta.strip():
                desc = meta.strip()
            elif isinstance(meta, cabc.Mapping):
                raw_d = meta.get("description")
                if type(raw_d) is str and raw_d.strip():
                    desc = raw_d.strip()
            elif dataclasses.is_dataclass(meta) and not isinstance(meta, type):
                for fld in dataclasses.fields(meta):
                    f_val = operator.attrgetter(fld.name)(meta)
                    if fld.name in ("description", "summary") and type(f_val) is str and f_val.strip():
                        desc = f_val.strip()
                    elif fld.name == "merge" and isinstance(f_val, Enum) and type(f_val.value) is str:
                        merge_tag = f_val.value
        args = get_args(cur)
        if not args:
            break
        cur = args[0]
    return _FndAnnotatedMetaInfo(base_type=cur, description=desc, merge_strategy=merge_tag)


def _json_type_tag_for_wire_values(values: Sequence[JsonValue]) -> Optional[str]:
    """輸入前提：`values` 為列舉或 `Literal` 之線路值序列。核心轉換：若全部候選值均屬同一 JSON 基礎型別則推導出對應單一 `'type'` 標籤，混合型別或空序列則回傳 `None`。回傳保證與拋錯條件：回傳 JSON Schema 型別字串或 `None`。"""
    if not values:
        return None
    tags: set[str] = set()
    for val in values:
        if val is None:
            tags.add("null")
        elif type(val) is bool:
            tags.add("boolean")
        elif type(val) is int:
            tags.add("integer")
        elif type(val) is float:
            tags.add("number")
        elif type(val) is str:
            tags.add("string")
        else:
            return None
    return next(iter(tags)) if len(tags) == 1 else None


def _short_schema_type_slug(tp: object) -> str:
    """輸入前提：`tp` 為型別參數物件。核心轉換：將類別或泛型參數壓縮為僅含英數底線之簡短識別後綴，供泛型 `$defs` 命名使用。回傳保證與拋錯條件：回傳非空純 ASCII `str`。"""
    unwrapped = _unwrap_annotated(tp)
    if isinstance(unwrapped, type):
        return unwrapped.__name__
    orig = get_origin(unwrapped)
    args = get_args(unwrapped)
    if isinstance(orig, type) and args:
        arg_slug = "_".join(_short_schema_type_slug(a) for a in args if a is not Ellipsis)
        return f"{orig.__name__}_{arg_slug}" if arg_slug else orig.__name__
    return re.sub(r"[^0-9A-Za-z_]+", "_", str(unwrapped)).strip("_") or "Type"


def _allocate_def_name(dc_cls: type[object], type_args: tuple[object, ...], ctx: _FndSchemaExportCtx) -> str:
    """輸入前提：`dc_cls` 與 `type_args` 為待註冊至 `$defs` 之 `@dataclass`，`ctx` 為匯出上下文。核心轉換：優先使用簡短類別名（或帶泛型參數後綴）；若遇跨模組同名衝突則自動補上模組限定前綴與遞增序號去重。回傳保證與拋錯條件：回傳於當前 `ctx` 內唯一之 `$defs` 鍵名 `str`。"""
    base_name = (
        f"{dc_cls.__name__}_{'_'.join(_short_schema_type_slug(a) for a in type_args)}"
        if type_args
        else dc_cls.__name__
    )
    if base_name not in ctx.defs and base_name not in ctx.in_progress:
        return base_name
    qual_prefix = re.sub(r"[^0-9A-Za-z_]+", "_", f"{dc_cls.__module__}_{dc_cls.__qualname__}").strip("_")
    cand = f"{qual_prefix}_{base_name}" if type_args else qual_prefix
    seq_idx = 2
    unique = cand
    while unique in ctx.defs or unique in ctx.in_progress:
        unique = f"{cand}_{seq_idx}"
        seq_idx += 1
    return unique


def _export_scalar_schema(tp: type[object]) -> MutableJsonObject:
    """輸入前提：`tp` 為純量、值物件或 `Enum` 類別。核心轉換：產出對應之 JSON Schema Draft 2020-12 描述字典（含 int64 上下界、Base64 標記、值物件正規表示式與 `x-yscb-vo` 擴充標籤）。回傳保證與拋錯條件：回傳全新 `MutableJsonObject`。"""
    if issubclass(tp, Enum):
        wire_vals: list[JsonValue] = [wv for wv, _ in _get_enum_table(tp)]
        tp_tag = _json_type_tag_for_wire_values(wire_vals)
        out: MutableJsonObject = {"enum": wire_vals}
        if tp_tag is not None:
            out["type"] = tp_tag
        return out
    if tp is bool:
        return {"type": "boolean"}
    if tp is int:
        return {"type": "integer", "minimum": INT64_MIN, "maximum": INT64_MAX}
    if tp is SnapshotGen:
        return {"type": "integer", "minimum": 0, "maximum": INT64_MAX, "x-yscb-vo": "SnapshotGen"}
    if tp is float:
        return {"type": "number"}
    if tp is str:
        return {"type": "string"}
    if tp is bytes:
        return {"type": "string", "contentEncoding": "base64"}
    if tp is ModuleId:
        return {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]*$", "x-yscb-vo": "ModuleId"}
    if tp is TaskId:
        return {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]*(\\.[a-z0-9][a-z0-9_-]*)+$", "x-yscb-vo": "TaskId"}
    if tp is EventId:
        return {"type": "string", "pattern": "^[a-z0-9][a-z0-9_-]*(\\.[a-z0-9][a-z0-9_-]*)+$", "x-yscb-vo": "EventId"}
    if tp is SemanticUri:
        return {"type": "string", "pattern": "^[a-z][a-z0-9_-]*(\\.[a-z0-9_-]+)*://.*$", "x-yscb-vo": "SemanticUri"}
    if tp is SpaceId:
        return {"type": "string", "pattern": "^([a-z0-9][a-z0-9_-]*)?/[a-z0-9][a-z0-9_-]*$", "x-yscb-vo": "SpaceId"}
    if tp is SpacePath:
        return {"type": "string", "minLength": 1, "x-yscb-vo": "SpacePath"}
    if tp is EnvHash:
        return {"type": "string", "pattern": "^[0-9a-f]{16,64}$", "x-yscb-vo": "EnvHash"}
    if tp is SemVer4:
        return {"type": "string", "minLength": 5, "x-yscb-vo": "SemVer4"}
    if tp is VersionConstraint:
        return {"type": "string", "minLength": 1, "x-yscb-vo": "VersionConstraint"}
    if tp is HostPath:
        return {"type": "string", "minLength": 1, "x-yscb-vo": "HostPath"}
    return {"type": "string", "minLength": 1}


def _export_literal_schema(tp: object) -> MutableJsonObject:
    """輸入前提：`tp` 為已驗證之 `Literal[...]` 型別。核心轉換：將所有字面量轉為線路值組裝 `enum` 陣列，並在同質型別時附加上 `type` 標籤。回傳保證與拋錯條件：回傳全新 `MutableJsonObject`。"""
    vals: list[JsonValue] = []
    for arg in get_args(tp):
        if isinstance(arg, Enum):
            vals.append(_validate_enum_wire_val(arg.value, type(arg), arg.name))
        elif type(arg) is bytes:
            vals.append(base64.b64encode(arg).decode("ascii"))
        elif arg is None or type(arg) in (bool, int, str):
            vals.append(arg)
    out: MutableJsonObject = {"enum": vals}
    tp_tag = _json_type_tag_for_wire_values(vals)
    if tp_tag is not None:
        out["type"] = tp_tag
    return out


def _apply_annotated_extras(schema: MutableJsonObject, info: _FndAnnotatedMetaInfo) -> MutableJsonObject:
    """輸入前提：`schema` 為節點基礎 Schema 字典，`info` 為附加元資料。核心轉換：若存在 `description` 或 `merge_strategy`，淺拷貝字典並寫入 `'description'` 與 `'x-yscb-merge'`。回傳保證與拋錯條件：回傳原字典或附加元資料後之新字典。"""
    if info.description is None and info.merge_strategy is None:
        return schema
    enriched = dict(schema)
    if info.description is not None:
        enriched["description"] = info.description
    if info.merge_strategy is not None:
        enriched["x-yscb-merge"] = info.merge_strategy
    return enriched


def _try_encode_field_default(fld: dataclasses.Field[object], resolved_tp: object) -> tuple[bool, JsonValue]:
    """輸入前提：`fld` 為 `dataclasses.Field`，`resolved_tp` 為欄位解析後型別。核心轉換：提取 `default` 或呼叫無參 `default_factory()` 取樣，並透過 `DataclassCodec` 轉為線路 JSON 預設值（失敗時安全降級省略預設值）。回傳保證與拋錯條件：回傳 `(has_default, encoded_value)` 二元組，不拋出例外。"""
    if fld.default is not dataclasses.MISSING:
        try:
            return (True, DataclassCodec.encode_typed(resolved_tp, fld.default))
        except YscbError:
            try:
                return (True, DataclassCodec.encode(fld.default))
            except YscbError:
                return (False, None)
    if fld.default_factory is not dataclasses.MISSING:
        try:
            sample = fld.default_factory()
            return (True, DataclassCodec.encode_typed(resolved_tp, sample))
        except Exception:
            return (False, None)
    return (False, None)


def _export_dc_object_schema(
    dc_cls: type[object],
    tv_map: Mapping[object, object],
    schema_title: str,
    ctx: _FndSchemaExportCtx,
) -> MutableJsonObject:
    """輸入前提：`dc_cls` 為目標 `@dataclass`，`tv_map` 為泛型代換表，`schema_title` 為標題，`ctx` 為匯出上下文。核心轉換：遍歷所有 `init=True` 欄位生成屬性 Schema、必填清單與 `additionalProperties: False`；針對 `secret_field` 欄位強制標記 `writeOnly: True`、`x-yscb-secret: True` 並隱匿一切非空預設值防機密外洩。回傳保證與拋錯條件：回傳物件 Schema `MutableJsonObject`。"""
    _, hints, _ = _get_dc_meta(dc_cls, None)
    props: MutableJsonObject = {}
    required: list[JsonValue] = []
    for fld in dataclasses.fields(dc_cls):
        if not fld.init:
            continue
        raw_hint = hints[fld.name]
        outer_meta = _extract_annotated_meta(raw_hint)
        resolved_tp = _substitute_typevars(outer_meta.base_type, tv_map) if tv_map else outer_meta.base_type
        field_schema = _apply_annotated_extras(_export_schema_node(resolved_tp, ctx), outer_meta)
        is_req = fld.default is dataclasses.MISSING and fld.default_factory is dataclasses.MISSING
        if is_req:
            required.append(fld.name)
        is_secret_fld = fld.metadata.get(SECRET_FIELD_METADATA_KEY) is True
        if not is_req:
            has_dflt, enc_dflt = _try_encode_field_default(fld, resolved_tp)
            if has_dflt and (not is_secret_fld or enc_dflt in ("", None, (), [], {})):
                field_schema = dict(field_schema)
                field_schema["default"] = enc_dflt
        if is_secret_fld:
            field_schema = dict(field_schema)
            field_schema["writeOnly"] = True
            field_schema["x-yscb-secret"] = True
        props[fld.name] = field_schema
    return {
        "title": schema_title,
        "type": "object",
        "properties": props,
        "required": required,
        "additionalProperties": False,
    }


def _freeze_schema_type_key(tp: object) -> object:
    """輸入前提：`tp` 為泛型參數型別。核心轉換：將可能含不可雜湊結構或 `Annotated` 元資料之型別正規化為可雜湊鍵，供 `ctx.key_to_def` 去重查表。回傳保證與拋錯條件：回傳可安全雜湊之鍵物件。"""
    meta = _extract_annotated_meta(tp)
    orig = get_origin(meta.base_type)
    args = get_args(meta.base_type)
    frozen_base: object
    if orig is not None and args:
        frozen_base = (orig, tuple(_freeze_schema_type_key(a) for a in args))
    else:
        try:
            hash(meta.base_type)
            frozen_base = meta.base_type
        except TypeError:
            frozen_base = repr(meta.base_type)
    if meta.description is None and meta.merge_strategy is None:
        return frozen_base
    return (frozen_base, meta.description, meta.merge_strategy)


def _export_dc_ref_schema(
    dc_cls: type[object],
    type_args: tuple[object, ...],
    ctx: _FndSchemaExportCtx,
) -> MutableJsonObject:
    """輸入前提：`dc_cls` 與 `type_args` 為子節點 `@dataclass`，`ctx` 為匯出上下文。核心轉換：若已註冊（含自參照遞迴中）則直接回傳 `{'$ref': '#/$defs/...'}`（若命中根模型則標記 `root_referenced=True`）；否則分配名稱、展開寫入 `ctx.defs` 後回傳 `$ref`。回傳保證與拋錯條件：回傳 `$ref` 引用字典。"""
    frozen_args = tuple(_freeze_schema_type_key(a) for a in type_args)
    dc_key: object = (dc_cls, frozen_args) if frozen_args else dc_cls
    if dc_key in ctx.key_to_def:
        def_name = ctx.key_to_def[dc_key]
        if dc_key == ctx.root_key:
            ctx.root_referenced = True
        return {"$ref": f"#/$defs/{def_name}"}
    def_name = _allocate_def_name(dc_cls, type_args, ctx)
    ctx.key_to_def[dc_key] = def_name
    ctx.in_progress.add(def_name)
    try:
        tv_map = dict(zip(_generic_type_params(dc_cls), type_args)) if type_args else {}
        ctx.defs[def_name] = _export_dc_object_schema(dc_cls, tv_map, def_name, ctx)
    finally:
        ctx.in_progress.discard(def_name)
    return {"$ref": f"#/$defs/{def_name}"}


def _export_schema_node(tp: object, ctx: _FndSchemaExportCtx) -> MutableJsonObject:
    """輸入前提：`tp` 為任意已通過驗證之欄位或節點型別，`ctx` 為匯出上下文。核心轉換：提取內外層 `Annotated` 說明，分派匯出萬用型別、容器、`Union`（`anyOf`）、定長 `tuple`（`prefixItems`）、映射鍵約束（`propertyNames`）、純量與 `$ref` 子模型。回傳保證與拋錯條件：回傳節點 `MutableJsonObject`；遇未支援型別拋出 `YscbError`。"""
    meta_info = _extract_annotated_meta(tp)
    cur = _unwrap_ref_leaf(meta_info.base_type, localns=None)
    inner_meta = _extract_annotated_meta(cur)
    if inner_meta.description is not None and meta_info.description is None:
        meta_info.description = inner_meta.description
    if inner_meta.merge_strategy is not None and meta_info.merge_strategy is None:
        meta_info.merge_strategy = inner_meta.merge_strategy
    cur = inner_meta.base_type
    schema: MutableJsonObject
    if _is_json_value_type(cur) or _is_untyped_wildcard(cur):
        schema = {}
    elif cur is type(None):
        schema = {"type": "null"}
    elif cur in (dict, cabc.Mapping, Mapping) or _is_typing_json_object_type(cur) or _is_mutable_json_object_type(cur):
        schema = {"type": "object", "additionalProperties": True}
    elif cur in (list, cabc.Sequence, Sequence, tuple, Tuple):
        schema = {"type": "array"}
    elif cur is frozenset:
        schema = {"type": "array", "uniqueItems": True}
    elif _is_explicit_empty_tuple_type(cur):
        schema = {"type": "array", "maxItems": 0}
    elif isinstance(cur, TypeVar):
        if cur.__constraints__:
            schema = {"anyOf": [_export_schema_node(c, ctx) for c in cur.__constraints__]}
        elif cur.__bound__ is not None:
            schema = _export_schema_node(cur.__bound__, ctx)
        else:
            schema = {}
    else:
        origin, args = get_origin(cur), get_args(cur)
        if origin is Literal:
            schema = _export_literal_schema(cur)
        elif origin in (Union, UnionType):
            schema = {"anyOf": [_export_schema_node(b, ctx) for b in args]}
        elif origin is tuple:
            if len(args) == 2 and args[1] is Ellipsis:
                schema = {"type": "array", "items": _export_schema_node(args[0], ctx)}
            else:
                prefix_items: list[JsonValue] = [_export_schema_node(item_tp, ctx) for item_tp in args]
                schema = {
                    "type": "array",
                    "prefixItems": prefix_items,
                    "minItems": len(prefix_items),
                    "maxItems": len(prefix_items),
                    "items": False,
                }
        elif origin in (list, Sequence, cabc.Sequence):
            schema = {"type": "array", "items": _export_schema_node(args[0], ctx)}
        elif origin is frozenset:
            schema = {"type": "array", "items": _export_schema_node(args[0], ctx), "uniqueItems": True}
        elif origin in (dict, Mapping, cabc.Mapping):
            key_meta = _extract_annotated_meta(args[0])
            key_tp = _unwrap_annotated(_unwrap_ref_leaf(key_meta.base_type, localns=None))
            schema = {"type": "object", "additionalProperties": _export_schema_node(args[1], ctx)}
            if key_tp is int:
                schema["propertyNames"] = {"type": "string", "x-yscb-vo": "int_key"}
            elif key_tp is bool:
                schema["propertyNames"] = {"type": "string", "enum": ["true", "false"], "x-yscb-vo": "bool_key"}
            elif key_tp is SnapshotGen:
                schema["propertyNames"] = {"type": "string", "x-yscb-vo": "SnapshotGen_key"}
            elif isinstance(key_tp, type) and issubclass(key_tp, Enum):
                schema["propertyNames"] = {
                    "type": "string",
                    "enum": [_canonical_map_key_str(key_tp[m_name], path=key_tp.__name__) for _wv, m_name in _get_enum_table(key_tp)],
                }
            elif get_origin(key_tp) is Literal:
                schema["propertyNames"] = {
                    "type": "string",
                    "enum": [_canonical_map_key_str(lit_v, path="Literal") for lit_v in get_args(key_tp)],
                }
            elif key_tp is not str and isinstance(key_tp, type) and key_tp in _SUPPORTED_SCALAR_CLASSES:
                schema["propertyNames"] = _export_schema_node(args[0], ctx)
        elif isinstance(origin, type) and origin not in _SCALAR_VO_TYPES and dataclasses.is_dataclass(origin):
            schema = _export_dc_ref_schema(origin, args, ctx)
        elif isinstance(cur, type) and (cur in _SUPPORTED_SCALAR_CLASSES or issubclass(cur, Enum)):
            schema = _export_scalar_schema(cur)
        elif isinstance(cur, type) and dataclasses.is_dataclass(cur):
            schema = _export_dc_ref_schema(cur, (), ctx)
        else:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"Unsupported SchemaExporter type {cur!r}")
    return _apply_annotated_extras(schema, meta_info)


class SchemaExporter:
    """純標準庫 JSON Schema（Draft 2020-12）無狀態導出門面類別，供 Contributes 2.0 驗證、CLI 自省與 IDE 自動補全使用。Post-init Invariants：保證支援遞迴 `@dataclass` `$defs` 引用展開與 `secret_field` 非空預設值脫敏。"""

    @staticmethod
    def export(target_cls: type[object], *, title: Optional[str] = None) -> MutableJsonObject:
        """輸入前提：`target_cls` 為合法 `@dataclass` 或受支援 Schema 型別，`title` 為選填非空純 `str` 標題。核心轉換：驗證 `target_cls` Schema 合法性，展開根物件與所有巢狀 `$defs`（僅於根模型存在遞迴自引用時才將根模型複製入 `$defs`），並回傳深拷貝驗證後之獨立字典。回傳保證與拋錯條件：回傳符合 Draft 2020-12 之 `MutableJsonObject`；非法 `title` 或不支援 Schema 時拋出 `YscbError(ErrorCode.CODEC_VALIDATION_FAILED, ...)`。"""
        if title is not None:
            try:
                require_pure_str(title, "SchemaExporter.export title", non_empty=True)
            except ValueError as exc:
                raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, str(exc)) from exc
        cache = _CodecMetadataCache.instance()
        act = cache.active
        owns_act = act.dc_meta is None
        if owns_act:
            act.dc_meta, act.valid_schemas = {}, set()
        try:
            _ensure_schema_valid_once(target_cls, localns=None)
            ctx = _FndSchemaExportCtx(defs={}, in_progress=set(), key_to_def={})
            meta_info = _extract_annotated_meta(target_cls)
            resolved_root = _unwrap_ref_leaf(meta_info.base_type, localns=None)
            orig = get_origin(resolved_root)
            args = get_args(resolved_root)
            if isinstance(orig, type) and orig not in _SCALAR_VO_TYPES and dataclasses.is_dataclass(orig):
                root_dc, root_args = orig, args
            elif isinstance(resolved_root, type) and resolved_root not in _SCALAR_VO_TYPES and dataclasses.is_dataclass(resolved_root):
                root_dc, root_args = resolved_root, ()
            else:
                eff_non_dc_title = title if title is not None else _short_schema_type_slug(resolved_root)
                body = _apply_annotated_extras(_export_schema_node(target_cls, ctx), meta_info)
                return {
                    "$schema": _JSON_SCHEMA_DRAFT_URI,
                    "title": eff_non_dc_title,
                    **body,
                    "$defs": ctx.defs,
                }

            def_name = _allocate_def_name(root_dc, root_args, ctx)
            eff_title = title if title is not None else def_name
            frozen_root_args = tuple(_freeze_schema_type_key(a) for a in root_args)
            root_key: object = (root_dc, frozen_root_args) if frozen_root_args else root_dc
            ctx.root_key = root_key
            ctx.key_to_def[root_key] = def_name
            ctx.in_progress.add(def_name)
            try:
                tv_map = dict(zip(_generic_type_params(root_dc), root_args)) if root_args else {}
                root_obj = _apply_annotated_extras(_export_dc_object_schema(root_dc, tv_map, eff_title, ctx), meta_info)
            finally:
                ctx.in_progress.discard(def_name)
            if ctx.root_referenced:
                def_copy = clone_strict_json_object(root_obj, label="SchemaExporter root def")
                def_copy["title"] = def_name
                ctx.defs[def_name] = def_copy
            return {
                "$schema": _JSON_SCHEMA_DRAFT_URI,
                **root_obj,
                "$defs": ctx.defs,
            }
        except _UnresolvedLocalHintError as exc:
            raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, str(exc)) from exc
        finally:
            if owns_act:
                act.dc_meta, act.valid_schemas = None, None
