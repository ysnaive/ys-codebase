"""定義擴充點契約、欄位合併標註與靜態 Schema 包之值物件模組。
職責邊界：負責 MergeStrategy、ContribField、ExtensionPointSpec 與契約包守門及往返；不做編譯或 I/O。
信任等級：建構子清洗純型別與控制字元；from_json 守門不可信 _schema.json 並轉拋 CONTRIBUTES_INVALID。
並發與 I/O：純記憶體零 I/O 無全域狀態；契約皆 frozen 且 Schema 深層凍結，可無鎖共享。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Generic, Mapping, Optional, TypeVar

from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary, sanitize_utf8_text
from core.foundation.json_strict import JsonObject, MutableJsonObject, clone_strict_json_object
from core.foundation.primitives import (
    ModuleId,
    is_valid_type_annotation,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
)

TPoint = TypeVar("TPoint")


def ctb_deep_freeze_json(val: object) -> object:
    """輸入無循環 JSON 容器或純量 val -> 遞迴將 Mapping 轉 MappingProxyType、序列轉 tuple，無鎖無 I/O -> 回傳深層不可變結構。"""
    if isinstance(val, Mapping):
        return MappingProxyType({k: ctb_deep_freeze_json(v) for k, v in val.items()})
    if isinstance(val, (list, tuple)):
        return tuple(ctb_deep_freeze_json(item) for item in val)
    return val


class MergeStrategy(Enum):
    """定義擴充點與欄位層級之五種決定性拓撲合併策略列舉。Post-init Invariants：Enum 字串值與 x-yscb-merge 1:1 對應且全域不可變。"""

    MERGE = "merge"
    EXTEND = "extend"
    REPLACE = "replace"
    UNIQUE = "unique"
    BUCKET_BY_DONOR = "bucket_by_donor"


@dataclass(frozen=True, slots=True)
class ContribField:
    """掛載於 Annotated 之欄位合併策略、去重與描述值物件。Post-init Invariants：frozen/slots 唯讀，description 經 UTF-8 淨化，無需鎖。"""

    merge: Optional[MergeStrategy] = None
    description: str = ""
    dedupe: bool = True

    def __post_init__(self) -> None:
        """輸入欄位標註參數 -> 驗 merge 列舉型別、淨化純 str 描述並驗純 bool dedupe，無鎖無 I/O -> 通過回傳 None；違規拋 ValueError。"""
        if self.merge is not None and not isinstance(self.merge, MergeStrategy):
            raise ValueError(f"ContribField.merge must be MergeStrategy or None, got {self.merge!r}")
        clean_desc = sanitize_utf8_text(require_pure_str(self.description, "ContribField.description"))
        object.__setattr__(self, "description", clean_desc)
        require_pure_bool(self.dedupe, "ContribField.dedupe")


@dataclass(frozen=True, slots=True)
class ExtensionPointSpec(Generic[TPoint]):
    """宿主宣告單一強型別擴充點契約之泛型不可變真理來源。Post-init Invariants：frozen/slots 唯讀，name 禁空白、控制字元與 '$schema'。"""

    name: str
    payload_type: type[TPoint]
    description: str = ""
    merge_strategy: MergeStrategy = MergeStrategy.MERGE
    strict_fields: bool = True

    def __post_init__(self) -> None:
        """輸入擴充點參數 -> 修剪並阻擋空白、控制字元與 '$schema' 名稱，驗 payload_type 與旗標純型別，無鎖無 I/O -> 違規拋 ValueError。"""
        raw_name = require_pure_str(self.name, "ExtensionPointSpec.name", non_empty=True)
        clean_name = raw_name.strip()
        if (
            not clean_name
            # Why: 貢獻檔與契約檔頂層皆保留 '$schema' 供 IDE 驗證，禁宣告同名擴充點以免碰撞。
            or clean_name == "$schema"
            or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in clean_name)
        ):
            raise ValueError(f"Invalid ExtensionPointSpec.name: {self.name!r}")
        object.__setattr__(self, "name", clean_name)
        if not is_valid_type_annotation(self.payload_type):
            raise ValueError(
                f"ExtensionPointSpec.payload_type must be a valid type annotation, got {self.payload_type!r}"
            )
        clean_desc = sanitize_utf8_text(require_pure_str(self.description, "ExtensionPointSpec.description"))
        object.__setattr__(self, "description", clean_desc)
        if not isinstance(self.merge_strategy, MergeStrategy):
            raise ValueError(
                f"ExtensionPointSpec.merge_strategy must be MergeStrategy, got {self.merge_strategy!r}"
            )
        require_pure_bool(self.strict_fields, "ExtensionPointSpec.strict_fields")


def _ctb_validate_points_schema_structure(schema_obj: JsonObject) -> None:
    """輸入已由 clone_strict_json_object 驗證之 schema_obj -> 驗選填 properties 與 $defs 為非空鍵之 Mapping，無鎖無 I/O -> 違規拋 ValueError。"""
    raw_props = schema_obj.get("properties")
    if raw_props is not None:
        if not isinstance(raw_props, Mapping):
            raise ValueError("points_schema.properties must be a JSON object mapping.")
        for pt_name, pt_schema in raw_props.items():
            if not pt_name.strip() or not isinstance(pt_schema, Mapping):
                raise ValueError(f"Invalid extension point schema entry for {pt_name!r}.")
    raw_defs = schema_obj.get("$defs")
    if raw_defs is not None:
        if not isinstance(raw_defs, Mapping):
            raise ValueError("points_schema.$defs must be a JSON object mapping.")
        for def_name, def_schema in raw_defs.items():
            if not def_name or not isinstance(def_schema, Mapping):
                raise ValueError(f"Invalid $defs schema entry for {def_name!r}.")


@dataclass(frozen=True, slots=True)
class ContributesSchemaBundle:
    """封裝目標模組 Draft 2020-12 JSON Schema 契約之不可變載體（對應 _schema.json）。Post-init Invariants：frozen/slots 唯讀，版本 1..2，Schema 深層凍結。"""

    target_module: ModuleId
    schema_version: int
    points_schema: JsonObject

    def __post_init__(self) -> None:
        """輸入 ModuleId、版本與 points_schema -> 驗版本 1..2、嚴格 JSON 深拷貝與結構檢查後深層凍結寫回，無鎖無 I/O -> 違規拋 ValueError/TypeError。"""
        if not isinstance(self.target_module, ModuleId):
            raise ValueError(
                f"ContributesSchemaBundle.target_module must be ModuleId, got {self.target_module!r}"
            )
        require_pure_int(self.schema_version, "ContributesSchemaBundle.schema_version", min_val=1, max_val=2)
        cloned = clone_strict_json_object(
            self.points_schema,
            label="ContributesSchemaBundle.points_schema",
        )
        _ctb_validate_points_schema_structure(cloned)
        # Why: 聚合器直接回傳快取契約包實例，深層凍結可防止外部呼叫端就地竄改共享 Schema。
        object.__setattr__(self, "points_schema", ctb_deep_freeze_json(cloned))

    def to_json(self) -> MutableJsonObject:
        """輸入唯讀契約包 -> 將 target_module 字串、版本號與解凍深拷貝之 points_schema 組裝為字典，無鎖無 I/O -> 回傳獨立 MutableJsonObject。"""
        return {
            "target_module": self.target_module.value,
            "schema_version": self.schema_version,
            "points_schema": clone_strict_json_object(
                self.points_schema,
                label="ContributesSchemaBundle.points_schema",
            ),
        }

    @classmethod
    def from_json(cls, raw: JsonObject) -> ContributesSchemaBundle:
        """輸入外部 _schema.json 字典 raw -> 驗頂層四鍵白名單與純量欄位並由 __post_init__ 單次深拷貝凍結，無鎖無 I/O -> 失敗轉拋 CONTRIBUTES_INVALID。"""
        if not isinstance(raw, Mapping) or any(type(k) is not str for k in raw):
            raise YscbError(
                ErrorCode.CONTRIBUTES_INVALID,
                "Invalid contributes schema bundle JSON: expected JSON object with string keys.",
            )
        # Why: Tier 1 _schema.json 屬不可信磁碟邊界，強制頂層白名單並將異常轉拋 CONTRIBUTES_INVALID。
        allowed_keys = frozenset({"$schema", "target_module", "schema_version", "points_schema"})
        extra_keys = sorted(k for k in raw if k not in allowed_keys)
        if extra_keys:
            raise YscbError(
                ErrorCode.CONTRIBUTES_INVALID,
                f"Unexpected top-level keys in contributes schema bundle: {extra_keys}",
            )
        if "$schema" in raw and type(raw["$schema"]) is not str:
            raise YscbError(ErrorCode.CONTRIBUTES_INVALID, "Field '$schema' in schema bundle must be a string.")
        raw_target = raw.get("target_module")
        raw_ver = raw.get("schema_version")
        raw_points = raw.get("points_schema")
        if type(raw_target) is not str:
            raise YscbError(ErrorCode.CONTRIBUTES_INVALID, "Missing or non-string 'target_module' in schema bundle.")
        if type(raw_ver) is not int:
            raise YscbError(ErrorCode.CONTRIBUTES_INVALID, "Missing or non-integer 'schema_version' in schema bundle.")
        if not isinstance(raw_points, Mapping):
            raise YscbError(ErrorCode.CONTRIBUTES_INVALID, "Missing or non-object 'points_schema' in schema bundle.")
        try:
            mod_id = ModuleId(raw_target)
            return cls(
                target_module=mod_id,
                schema_version=raw_ver,
                points_schema=raw_points,
            )
        except (TypeError, ValueError) as exc:
            raise YscbError(
                ErrorCode.CONTRIBUTES_INVALID,
                f"Malformed contributes schema bundle for '{raw_target}': {safe_exception_summary(exc)}",
            ) from exc
