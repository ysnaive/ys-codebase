"""Contributes 2.0 強型別擴充引擎與溯源圖套件門面。
職責邊界：再匯出契約、編譯器、溯源圖、驗證器、聚合器與橋接 API；不做解析或業務運算。
信任等級：純符號門面，不可信組態由各子模組入口結合 foundation 值物件守門。
並發與 I/O：匯入期零 VFS/磁碟 I/O 且無可變狀態；執行期並發由具狀態元件內部鎖保證。
"""

# Why: 依底層契約至上層聚合與橋接順序匯入，確保載入期零循環依賴與零 I/O。
from core.metadata.contributes.aggregator import AggregatedContributes, ContributesAggregator
from core.metadata.contributes.compiler import compile_extension_points
from core.metadata.contributes.provenance import ProvenanceEntry, ProvenanceGraph
from core.metadata.contributes.spec import (
    ContribField,
    ContributesSchemaBundle,
    ExtensionPointSpec,
    MergeStrategy,
)
from core.metadata.contributes.surface_helpers import (
    ParsedSpaceContribution,
    ResolvedProjectRoot,
    ValidatedUriSchemeSpec,
    extract_parsed_space_contributions,
    extract_validated_uri_schemes,
    hash_json_dir_shallow,
    hash_workspace_surface_trees,
    is_permitted_contributed_mount_root,
    probe_workspace_host_dir,
    resolve_workspace_project_root,
)
from core.metadata.contributes.validator import (
    ValidationIssue,
    ValidationReport,
    ValidationSeverity,
    validate_locale_bundle,
)
from core.metadata.contributes.workspace_builtins import (
    CoreSpaceContribution,
    CoreUriSchemeContribution,
    core_builtin_extension_points,
    discover_installed_manifests_map,
    is_control_plane_reserved_path,
    load_workspace_locale_catalog,
    parse_locale_chain_tokens,
    scan_workspace_locale_dictionaries,
)

# Why: 公開匯出清單 1:1 對齊 contributes.md 活規格，穩定跨領域匯入邊界。
__all__ = (
    "AggregatedContributes",
    "ContribField",
    "ContributesAggregator",
    "ContributesSchemaBundle",
    "CoreSpaceContribution",
    "CoreUriSchemeContribution",
    "ExtensionPointSpec",
    "MergeStrategy",
    "ParsedSpaceContribution",
    "ProvenanceEntry",
    "ProvenanceGraph",
    "ResolvedProjectRoot",
    "ValidatedUriSchemeSpec",
    "ValidationIssue",
    "ValidationReport",
    "ValidationSeverity",
    "compile_extension_points",
    "core_builtin_extension_points",
    "discover_installed_manifests_map",
    "extract_parsed_space_contributions",
    "extract_validated_uri_schemes",
    "hash_json_dir_shallow",
    "hash_workspace_surface_trees",
    "is_control_plane_reserved_path",
    "is_permitted_contributed_mount_root",
    "load_workspace_locale_catalog",
    "parse_locale_chain_tokens",
    "probe_workspace_host_dir",
    "resolve_workspace_project_root",
    "scan_workspace_locale_dictionaries",
    "validate_locale_bundle",
)
