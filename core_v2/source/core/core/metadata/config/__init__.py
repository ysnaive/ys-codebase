"""職責：metadata.config 門面，1:1 匯出 config.md 19 項符號，隱藏 cfg_*。
信任：純重匯出層，驗證由各子模組入口把關。
並發與 I/O：靜態綁定，無鎖、零 I/O。
"""

from core.metadata.config.infill import DeepInfiller
from core.metadata.config.manifest import (
    ModuleManifest,
    OptionalDependencySpec,
    ReleaseMeta,
    ReleaseUrgency,
    lookup_compiled_module_group_summaries,
    lookup_compiled_module_root_default_tasks,
    lookup_compiled_module_surface_meta,
    parse_manifest_dict,
    register_compiled_module_surface_meta,
)
from core.metadata.config.matrix import (
    ConfigStore,
    HostConfig,
    InstalledModuleRecord,
    extract_json_schema_defaults,
    parse_locale_chain_tokens,
)
from core.metadata.config.snapshot import SnapshotMeta, SnapshotRetentionPolicy, SnapshotVault

__all__ = (
    "ConfigStore",
    "DeepInfiller",
    "HostConfig",
    "InstalledModuleRecord",
    "ModuleManifest",
    "OptionalDependencySpec",
    "ReleaseMeta",
    "ReleaseUrgency",
    "SnapshotMeta",
    "SnapshotRetentionPolicy",
    "SnapshotVault",
    "extract_json_schema_defaults",
    "lookup_compiled_module_group_summaries",
    "lookup_compiled_module_root_default_tasks",
    "lookup_compiled_module_surface_meta",
    "parse_locale_chain_tokens",
    "parse_manifest_dict",
    "register_compiled_module_surface_meta",
)
