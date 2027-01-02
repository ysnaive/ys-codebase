"""純記憶體兩階拓撲擴充點聚合器與強型別解碼協調模組。
職責邊界：負責拓撲排序、stat 簽章無寫盤快取、兩階聚合管線協調與 `AggregatedContributes` 解碼；通用五大合併策略歸屬 `merger.py`，`core` 內建安全政策驗證歸屬 `core_policy.py`。
信任等級：磁碟 `_schema.json`、`contributes/*.json`、`contribute.json` 與 `validate_donor_file` 輸入屬外部不可信組態，須經防連結包含讀取、`strict_parse_json_object` 與驗證器淨化；`HostPath`、`ModuleId`、`ModuleManifest` 與 `DataclassCodec` 屬已驗證內部邊界。
並發與鎖順序／I/O 不變量：`ContributesAggregator` 以單一 `RLock` 保護 `_reload_gen`、拓撲清單與快取映射；所有磁碟 stat／讀取與合併皆於鎖外執行，僅於世代與前後 stat 簽章一致時短暫持鎖更新快取，嚴守零持鎖 I/O 與零磁碟寫入。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import os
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
from core.foundation.json_strict import (
    JsonObject,
    MutableJsonObject,
    clone_strict_json_object,
    strict_parse_json_object,
)
from core.foundation.primitives import (
    IS_WINDOWS,
    HostPath,
    ModuleId,
    is_valid_type_annotation,
    require_pure_bool,
    require_pure_str,
    require_typed_tuple,
)
from core.metadata.config import ModuleManifest
from core.metadata.contributes import core_policy as _core_policy
from core.metadata.contributes.compiler import compile_extension_points
from core.metadata.contributes.core_policy import ctb_validate_core_builtin_extras
from core.metadata.contributes.merger import ctb_apply_validated_donor_points
from core.metadata.contributes.provenance import CtbProvenanceTracker, ProvenanceGraph
from core.metadata.contributes.spec import (
    ContributesSchemaBundle,
    ExtensionPointSpec,
    TPoint,
    ctb_deep_freeze_json,
)
from core.metadata.contributes.validator import (
    ValidationIssue,
    ValidationReport,
    ValidationSeverity,
    ctb_validate_donor_payload,
)

_EMPTY_LIVE_SPECS: Final[Mapping[ModuleId, Sequence[ExtensionPointSpec[object]]]] = MappingProxyType({})
_PROJECT_DONOR_LABEL: Final[str] = "project"


def __getattr__(name: str) -> object:
    """相容轉發 `core_policy` 公開檢查原語予歷史測試匯入路徑。"""
    if name == "ctb_check_contributed_target_uri":
        return _core_policy.ctb_check_contributed_target_uri
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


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
        cloned = clone_strict_json_object(self.raw_merged, label="AggregatedContributes.raw_merged")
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


@dataclass(frozen=True, slots=True)
class _CtbLoadedJsonResult:
    """封裝受限目錄可選 JSON 檔之非跟隨讀取結果，區分缺席、成功載入與違規錯誤之私有不可變物件。Post-init Invariants：frozen=True 無鎖；present=False 時負載與錯誤皆 None，present=True 時兩者互斥非空。"""

    present: bool
    payload: Optional[MutableJsonObject]
    error_message: Optional[str]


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
            eff_donor_points, _ = ctb_validate_core_builtin_extras(
                yscb_root=yscb_root,
                target_module=target_module,
                donor_module=donor_id,
                source_label=donor_label,
                sanitized_points=val_res.sanitized_points,
                strict=strict,
                issues=issues,
                authorized_readonly_schemes=authorized_readonly_schemes,
            )
            ctb_apply_validated_donor_points(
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
        prov = CtbProvenanceTracker()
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

        _ctb_collect_forbidden_local_override_issues(yscb_root, target_module, strict=strict, issues=issues)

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
        proj_loaded = _ctb_read_optional_contained_json(yscb_root, "config", target_module.value, "contribute.json")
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
                eff_proj_points, eff_proj_bucket_ov = ctb_validate_core_builtin_extras(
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
                ctb_apply_validated_donor_points(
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
            norm_lbl = norm_lbl[len(".yscb/") :].strip("/")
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
        _ = ctb_validate_core_builtin_extras(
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
