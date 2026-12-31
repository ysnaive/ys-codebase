"""職責：metadata.config 門面，匯出 docs/core/metadata.md 所載之 18 項公開符號，隱藏 cfg_*。
信任：純重匯出層，驗證由各子模組入口把關。
並發與 I/O：受控 PEP 562 按需匯入，無鎖、零 I/O。
"""

from importlib import import_module
from operator import attrgetter
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.metadata.config.infill import infill_json_object
    from core.metadata.config.installed_probe import (
        discover_installed_modules_with_fingerprint,
        extract_registered_module_ids_strict,
    )
    from core.metadata.config.manifest import (
        ModuleManifest,
        OptionalDependencySpec,
        ReleaseMeta,
        ReleaseUrgency,
        lookup_compiled_module_group_summaries,
        lookup_compiled_module_root_default_tasks,
        lookup_compiled_module_surface_meta,
        normalize_pep503_token,
        parse_manifest_dict,
        parse_pip_constraint_clauses,
        parse_pip_package_and_extras,
        parse_raw_dependencies_dict,
        register_compiled_module_surface_meta,
    )
    from core.metadata.config.locale_chain import parse_locale_chain_tokens
    from core.metadata.config.matrix import (
        ConfigStore,
        HostConfig,
        InstalledModuleRecord,
    )
    from core.metadata.config.schema_validator import extract_json_schema_defaults
    from core.metadata.config.snapshot import SnapshotMeta, SnapshotRetentionPolicy, SnapshotVault

_LAZY_EXPORTS: MappingProxyType[str, str] = MappingProxyType(
    {
        "ConfigStore": "core.metadata.config.matrix",
        "HostConfig": "core.metadata.config.matrix",
        "InstalledModuleRecord": "core.metadata.config.matrix",
        "ModuleManifest": "core.metadata.config.manifest",
        "OptionalDependencySpec": "core.metadata.config.manifest",
        "ReleaseMeta": "core.metadata.config.manifest",
        "ReleaseUrgency": "core.metadata.config.manifest",
        "SnapshotMeta": "core.metadata.config.snapshot",
        "SnapshotRetentionPolicy": "core.metadata.config.snapshot",
        "SnapshotVault": "core.metadata.config.snapshot",
        "discover_installed_modules_with_fingerprint": "core.metadata.config.installed_probe",
        "extract_json_schema_defaults": "core.metadata.config.schema_validator",
        "extract_registered_module_ids_strict": "core.metadata.config.installed_probe",
        "infill_json_object": "core.metadata.config.infill",
        "lookup_compiled_module_group_summaries": "core.metadata.config.manifest",
        "lookup_compiled_module_root_default_tasks": "core.metadata.config.manifest",
        "lookup_compiled_module_surface_meta": "core.metadata.config.manifest",
        "normalize_pep503_token": "core.metadata.config.manifest",
        "parse_locale_chain_tokens": "core.metadata.config.locale_chain",
        "parse_manifest_dict": "core.metadata.config.manifest",
        "parse_pip_constraint_clauses": "core.metadata.config.manifest",
        "parse_pip_package_and_extras": "core.metadata.config.manifest",
        "parse_raw_dependencies_dict": "core.metadata.config.manifest",
        "register_compiled_module_surface_meta": "core.metadata.config.manifest",
    }
)


def __getattr__(name: str) -> object:
    """入屬性名->依PEP 562按需載入config子模組並快取->回屬性值|拋AttributeError"""
    mod_name = _LAZY_EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    val: object = attrgetter(name)(import_module(mod_name))
    globals()[name] = val
    return val


__all__ = (
    "ConfigStore",
    "HostConfig",
    "InstalledModuleRecord",
    "ModuleManifest",
    "OptionalDependencySpec",
    "ReleaseMeta",
    "ReleaseUrgency",
    "SnapshotMeta",
    "SnapshotRetentionPolicy",
    "SnapshotVault",
    "discover_installed_modules_with_fingerprint",
    "extract_json_schema_defaults",
    "extract_registered_module_ids_strict",
    "infill_json_object",
    "lookup_compiled_module_group_summaries",
    "lookup_compiled_module_root_default_tasks",
    "lookup_compiled_module_surface_meta",
    "normalize_pep503_token",
    "parse_locale_chain_tokens",
    "parse_manifest_dict",
    "parse_pip_constraint_clauses",
    "parse_pip_package_and_extras",
    "parse_raw_dependencies_dict",
    "register_compiled_module_surface_meta",
)
