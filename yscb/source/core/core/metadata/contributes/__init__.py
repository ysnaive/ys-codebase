"""Contributes 2.0 強型別擴充引擎與溯源圖套件門面。
職責邊界：再匯出契約、編譯器、溯源圖、驗證器、聚合器與橋接 API；不做解析或業務運算。
信任等級：純符號門面，不可信組態由各子模組入口結合 foundation 值物件守門。
並發與 I/O：受控 PEP 562 按需匯入，匯入期零 VFS/磁碟 I/O 且無可變狀態。
"""

from importlib import import_module
from operator import attrgetter
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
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
        ValidatedHealthCheckEntry,
        ValidatedUriSchemeSpec,
        extract_parsed_space_contributions,
        extract_validated_health_checks,
        extract_validated_uri_schemes,
        hash_json_dir_shallow,
        hash_workspace_surface_trees,
        is_permitted_contributed_mount_root,
        probe_workspace_host_dir,
        resolve_workspace_project_root,
    )
    from core.metadata.contributes.locale_validator import validate_locale_bundle
    from core.metadata.contributes.validator import (
        ValidationIssue,
        ValidationReport,
        ValidationSeverity,
    )
    from core.metadata.contributes.workspace_builtins import (
        CoreGatedAllowRule,
        CoreHealthCheckContribution,
        CoreSpaceContribution,
        CoreUriSchemeContribution,
        core_builtin_extension_points,
        discover_installed_manifests_map,
        is_control_plane_reserved_path,
        load_workspace_locale_catalog,
        scan_workspace_locale_dictionaries,
    )

_LAZY_EXPORTS: MappingProxyType[str, str] = MappingProxyType(
    {
        "AggregatedContributes": "core.metadata.contributes.aggregator",
        "ContribField": "core.metadata.contributes.spec",
        "ContributesAggregator": "core.metadata.contributes.aggregator",
        "ContributesSchemaBundle": "core.metadata.contributes.spec",
        "CoreGatedAllowRule": "core.metadata.contributes.workspace_builtins",
        "CoreHealthCheckContribution": "core.metadata.contributes.workspace_builtins",
        "CoreSpaceContribution": "core.metadata.contributes.workspace_builtins",
        "CoreUriSchemeContribution": "core.metadata.contributes.workspace_builtins",
        "ExtensionPointSpec": "core.metadata.contributes.spec",
        "MergeStrategy": "core.metadata.contributes.spec",
        "ParsedSpaceContribution": "core.metadata.contributes.surface_helpers",
        "ProvenanceEntry": "core.metadata.contributes.provenance",
        "ProvenanceGraph": "core.metadata.contributes.provenance",
        "ResolvedProjectRoot": "core.metadata.contributes.surface_helpers",
        "ValidatedHealthCheckEntry": "core.metadata.contributes.surface_helpers",
        "ValidatedUriSchemeSpec": "core.metadata.contributes.surface_helpers",
        "ValidationIssue": "core.metadata.contributes.validator",
        "ValidationReport": "core.metadata.contributes.validator",
        "ValidationSeverity": "core.metadata.contributes.validator",
        "compile_extension_points": "core.metadata.contributes.compiler",
        "core_builtin_extension_points": "core.metadata.contributes.workspace_builtins",
        "discover_installed_manifests_map": "core.metadata.contributes.workspace_builtins",
        "extract_parsed_space_contributions": "core.metadata.contributes.surface_helpers",
        "extract_validated_health_checks": "core.metadata.contributes.surface_helpers",
        "extract_validated_uri_schemes": "core.metadata.contributes.surface_helpers",
        "hash_json_dir_shallow": "core.metadata.contributes.surface_helpers",
        "hash_workspace_surface_trees": "core.metadata.contributes.surface_helpers",
        "is_control_plane_reserved_path": "core.metadata.contributes.workspace_builtins",
        "is_permitted_contributed_mount_root": "core.metadata.contributes.surface_helpers",
        "load_workspace_locale_catalog": "core.metadata.contributes.workspace_builtins",
        "probe_workspace_host_dir": "core.metadata.contributes.surface_helpers",
        "resolve_workspace_project_root": "core.metadata.contributes.surface_helpers",
        "scan_workspace_locale_dictionaries": "core.metadata.contributes.workspace_builtins",
        "validate_locale_bundle": "core.metadata.contributes.locale_validator",
    }
)


def __getattr__(name: str) -> object:
    """入屬性名->依PEP 562按需載入contributes子模組並快取->回屬性值|拋AttributeError"""
    mod_name = _LAZY_EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    val: object = attrgetter(name)(import_module(mod_name))
    globals()[name] = val
    return val


__all__ = (
    "AggregatedContributes",
    "ContribField",
    "ContributesAggregator",
    "ContributesSchemaBundle",
    "CoreGatedAllowRule",
    "CoreHealthCheckContribution",
    "CoreSpaceContribution",
    "CoreUriSchemeContribution",
    "ExtensionPointSpec",
    "MergeStrategy",
    "ParsedSpaceContribution",
    "ProvenanceEntry",
    "ProvenanceGraph",
    "ResolvedProjectRoot",
    "ValidatedHealthCheckEntry",
    "ValidatedUriSchemeSpec",
    "ValidationIssue",
    "ValidationReport",
    "ValidationSeverity",
    "compile_extension_points",
    "core_builtin_extension_points",
    "discover_installed_manifests_map",
    "extract_parsed_space_contributions",
    "extract_validated_health_checks",
    "extract_validated_uri_schemes",
    "hash_json_dir_shallow",
    "hash_workspace_surface_trees",
    "is_control_plane_reserved_path",
    "is_permitted_contributed_mount_root",
    "load_workspace_locale_catalog",
    "probe_workspace_host_dir",
    "resolve_workspace_project_root",
    "scan_workspace_locale_dictionaries",
    "validate_locale_bundle",
)
