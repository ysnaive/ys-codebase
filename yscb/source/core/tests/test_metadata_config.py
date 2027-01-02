"""Unit tests for core.metadata.config (ConfigStore, SnapshotVault, schema validation, redaction, locale)."""

from __future__ import annotations

from dataclasses import dataclass, field
import gc
import json
import os
from pathlib import Path
import shutil
import stat
import time
from typing import Annotated, Mapping, Optional
from unittest import mock

from dev.testing import LogicalTestFixture, TestRequirement, requires

from core.filesystem.fs import atomic_write_json
from core.foundation import (
    DataclassCodec,
    ErrorCode,
    EventId,
    HostPath,
    IS_WINDOWS,
    ModuleId,
    SchemaExporter,
    SemVer4,
    SemanticUri,
    TaskId,
    VersionConstraint,
    YscbError,
    secret_field,
)
from core.metadata.config import (
    ConfigStore,
    HostConfig,
    InstalledModuleRecord,
    ModuleConfigLayersSnapshot,
    ModuleManifest,
    OptionalDependencySpec,
    ReleaseMeta,
    ReleaseUrgency,
    SnapshotMeta,
    SnapshotRetentionPolicy,
    SnapshotVault,
    discover_installed_modules_with_fingerprint,
    extract_json_schema_defaults,
    infill_json_object,
    lookup_compiled_module_group_summaries,
    lookup_compiled_module_root_default_tasks,
    lookup_compiled_module_surface_meta,
    parse_manifest_dict,
    register_compiled_module_surface_meta,
)
from _paths import CORE_SRC_ROOT
from _unit_helpers import assert_raises_val_error, check, expect_yscb_code


@dataclass(frozen=True, slots=True)
class _NestedCacheConfigDto:
    max_mb: int = 64
    evict_policy: str = "lru"


@dataclass(frozen=True, slots=True)
class _SampleModuleConfigDto:
    enabled: bool = True
    workers: int = 2
    tags: tuple[str, ...] = ("default",)
    cache: _NestedCacheConfigDto = field(default_factory=_NestedCacheConfigDto)


@dataclass(frozen=True, slots=True)
class _TypedKeyQuotaConfigDto:
    quotas: Mapping[ModuleId, int] = field(default_factory=lambda: {ModuleId("core"): 16})


@dataclass(frozen=True, slots=True)
class _HetPubEpDto:
    label: str = "pub"


@dataclass(frozen=True, slots=True)
class _HetSecEpDto:
    label: str = secret_field(default="sec")


@dataclass(frozen=True, slots=True)
class _HetPairDto:
    pair: tuple[_HetPubEpDto, _HetSecEpDto] = field(default_factory=lambda: (_HetPubEpDto(), _HetSecEpDto()))


@dataclass(frozen=True, slots=True)
class _CredBlockDto:
    label: str = "main"
    dsn: str = secret_field(default="")


@dataclass(frozen=True, slots=True)
class _MultiNestedSecretDto:
    primary: _CredBlockDto = field(default_factory=_CredBlockDto)
    secondary: Annotated[Optional[_CredBlockDto], "backup"] = None
    replicas: tuple[_CredBlockDto, ...] = ()
    profiles: Mapping[str, _CredBlockDto] = field(default_factory=dict)




def _verify_metadata_config_and_snapshot_vault(suite_root: Path) -> None:
    cfg_ws = suite_root / "cfg_suite"
    host_dir = HostPath(cfg_ws / "repo")
    yscb_root = HostPath(cfg_ws / "repo" / ".yscb")
    host_dir.path.mkdir(parents=True, exist_ok=True)
    yscb_root.path.mkdir(parents=True, exist_ok=True)

    mf_t0 = ModuleManifest(
        id=ModuleId("dev"),
        version=SemVer4.parse("2.0.0"),
        description="Developer workflow tools",
        dependencies={ModuleId("core"): VersionConstraint.parse(">=2.0.0")},
        optional={ModuleId("ast"): OptionalDependencySpec(VersionConstraint.parse("^2.0.0"), hint="AST checks")},
        onboarding=("yscb dev check",),
        release=ReleaseMeta(release_type="minor", urgency=ReleaseUrgency.RECOMMENDED, summary="Init"),
    )
    check(not mf_t0.is_tier1, "Empty pip_dependencies must classify as Tier 0")
    mf_roundtrip = DataclassCodec.decode(ModuleManifest, DataclassCodec.encode(mf_t0))
    check(mf_roundtrip == mf_t0, "ModuleManifest DataclassCodec round-trip mismatch")

    mf_t1 = ModuleManifest(
        id=ModuleId("ast"),
        version=SemVer4.parse("2.1.0.0"),
        description="AST indexer",
        pip_dependencies={"tree-sitter": ">=0.23.0"},
        venv_group="code_intel",
        eager_warmup=True,
    )
    check(mf_t1.is_tier1, "Non-empty pip_dependencies must classify as Tier 1")

    expect_yscb_code(
        lambda: ModuleManifest(id=ModuleId("ast"), version=SemVer4.parse("2.0.0"), description="x", schema_version=1),
        ErrorCode.CONFIG_INVALID,
    )
    expect_yscb_code(
        lambda: ModuleManifest(
            id=ModuleId("ast"), version=SemVer4.parse("2.0.0"), description="x", venv_group="mod_reserved"
        ),
        ErrorCode.CONFIG_INVALID,
    )
    expect_yscb_code(
        lambda: ModuleManifest(id=ModuleId("ast"), version=SemVer4.parse("2.0.0"), description="x", entry="../bad.py"),
        ErrorCode.CONFIG_INVALID,
    )

    store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
    expect_yscb_code(store.load_host_config, ErrorCode.CONFIG_INVALID)

    base_host_cfg = HostConfig(
        yscb_root=".yscb",
        default_provider="https://mirror.example.invalid/yscb",
        installed_modules={
            ModuleId("core"): InstalledModuleRecord(
                version=SemVer4.parse("2.0.0"),
                installed_at="2026-11-22T00:00:00Z",
                provider="local",
            )
        },
    )
    store.save_host_config(base_host_cfg)
    check(store.load_host_config() == base_host_cfg, "HostConfig save/load mismatch")

    atomic_write_json(HostPath(host_dir.path / "yscb.config.local.json"), {"default_provider": "./local_mirror"})
    overlaid_host = store.load_host_config()
    check(
        overlaid_host.default_provider == "./local_mirror"
        and ModuleId("core") in overlaid_host.installed_modules,
        f"yscb.config.local.json overlay failed: {overlaid_host}",
    )
    roundtrip_overlaid = store.load_host_config()
    store.save_host_config(roundtrip_overlaid)
    raw_saved_base = json.loads((host_dir.path / "yscb.config.json").read_text(encoding="utf-8"))
    check(
        raw_saved_base["default_provider"] == "https://mirror.example.invalid/yscb"
        and store.load_host_config().default_provider == "./local_mirror",
        f"save_host_config leaked local overlay into git-tracked yscb.config.json: {raw_saved_base}",
    )

    typed_key_cfg = store.load_typed(ModuleId("quota-mod"), _TypedKeyQuotaConfigDto)
    check(
        typed_key_cfg.quotas == {ModuleId("core"): 16},
        f"ConfigStore.load_typed failed on Mapping[ModuleId, int] default value: {typed_key_cfg}",
    )

    fp_initial = store.fingerprint()
    mod_kdb = ModuleId("kdb")
    store.set_value(mod_kdb, "workers", 4, local=False, schema_cls=_SampleModuleConfigDto)
    store.set_value(mod_kdb, "cache.max_mb", 256, local=False, schema_cls=_SampleModuleConfigDto)
    store.set_value(mod_kdb, "cache.evict_policy", "fifo", local=True, schema_cls=_SampleModuleConfigDto)
    fp_after = store.fingerprint()
    check(fp_after != fp_initial, "ConfigStore.fingerprint() must update on module config write")

    typed_cfg = store.load_typed(mod_kdb, _SampleModuleConfigDto)
    check(
        typed_cfg.workers == 4
        and typed_cfg.cache.max_mb == 256
        and typed_cfg.cache.evict_policy == "fifo"
        and typed_cfg.enabled is True,
        f"2x2 config matrix overlay failed: {typed_cfg}",
    )
    check(store.get_module_value(mod_kdb, "cache.max_mb") == 256)

    expect_yscb_code(
        lambda: store.set_value(mod_kdb, "workers", "not_an_int", local=False, schema_cls=_SampleModuleConfigDto),
        ErrorCode.CONFIG_INVALID,
    )
    check(store.load_typed(mod_kdb, _SampleModuleConfigDto).workers == 4, "Failed schema check must not mutate disk")
    if not IS_WINDOWS:
        local_cfg_file = yscb_root.path / "config.local" / "kdb" / "config.local.json"
        check(
            stat.S_IMODE(local_cfg_file.stat().st_mode) == 0o600
            and stat.S_IMODE(local_cfg_file.parent.stat().st_mode) == 0o700
            and stat.S_IMODE((yscb_root.path / "config.local").stat().st_mode) == 0o700,
            "config.local.json and config.local/ directories must enforce 0o600/0o700 permissions",
        )
    check(store.unset_value(mod_kdb, "cache.evict_policy", local=True) is True)
    if not IS_WINDOWS:
        local_cfg_file = yscb_root.path / "config.local" / "kdb" / "config.local.json"
        check(
            stat.S_IMODE(local_cfg_file.stat().st_mode) == 0o600,
            "unset_value(..., local=True) must preserve 0o600 permissions",
        )
    check(store.load_typed(mod_kdb, _SampleModuleConfigDto).cache.evict_policy == "lru")

    @dataclass(frozen=True, slots=True)
    class _SecretModCfgDto:
        endpoint: str = "https://default.example"
        api_token: str = secret_field(default="")
        nested: _NestedCacheConfigDto = field(default_factory=_NestedCacheConfigDto)

    mod_sec = ModuleId("seccfg")
    store.set_value(mod_sec, "endpoint", "https://proj.example", local=False, schema_cls=_SecretModCfgDto)
    store.set_value(mod_sec, "nested.max_mb", 128, local=False, schema_cls=_SecretModCfgDto)
    store.set_value(mod_sec, "nested.evict_policy", "secret_local_policy", local=True, schema_cls=_SecretModCfgDto)
    store.set_value(mod_sec, "api_token", "sk-live-secret-123", local=True, schema_cls=_SecretModCfgDto)
    check(
        store.get_module_local_dict(mod_sec)
        == {"nested": {"evict_policy": "secret_local_policy"}, "api_token": "sk-live-secret-123"},
        f"Unexpected get_module_local_dict: {store.get_module_local_dict(mod_sec)}",
    )
    redacted_sec = store.get_module_redacted_dict(mod_sec, schema_cls=_SecretModCfgDto)
    check(
        redacted_sec["endpoint"] == "https://proj.example"
        and redacted_sec["api_token"] == "[REDACTED]"
        and isinstance(redacted_sec["nested"], dict)
        and redacted_sec["nested"]["max_mb"] == 128
        and redacted_sec["nested"]["evict_policy"] == "secret_local_policy",
        f"Unexpected get_module_redacted_dict: {redacted_sec}",
    )
    unredacted_sec = store.load_typed(mod_sec, _SecretModCfgDto)
    check(unredacted_sec.api_token == "sk-live-secret-123" and unredacted_sec.nested.evict_policy == "secret_local_policy")

    mod_disk_sec = ModuleId("disksec")
    disk_schema_dir = yscb_root.path / ".modules" / "disksec"
    disk_schema_dir.mkdir(parents=True, exist_ok=True)
    (disk_schema_dir / "config.schema.json").write_text(
        json.dumps(
            {
                "type": "object",
                "properties": {
                    "custom_key": {"type": "string", "writeOnly": True},
                    "plain_key": {"type": "string"},
                },
            }
        ),
        encoding="utf-8",
    )
    store.set_value(mod_disk_sec, "custom_key", "hidden-by-disk-schema", local=False)
    store.set_value(mod_disk_sec, "plain_key", "visible-plain", local=False)
    redacted_disk = store.get_module_redacted_dict(mod_disk_sec)
    check(
        redacted_disk == {"custom_key": "[REDACTED]", "plain_key": "visible-plain"},
        f"Disk config.schema.json writeOnly redaction failed: {redacted_disk}",
    )

    mod_multi_sec = ModuleId("multisec")
    store.set_value(mod_multi_sec, "primary", {"label": "p1", "dsn": "pg://secret-primary"}, local=False)
    store.set_value(mod_multi_sec, "secondary", {"label": "p2", "dsn": "pg://secret-secondary"}, local=False)
    store.set_value(mod_multi_sec, "replicas", [{"label": "r1", "dsn": "pg://secret-rep"}], local=False)
    store.set_value(mod_multi_sec, "profiles", {"prod": {"label": "m1", "dsn": "pg://secret-map"}}, local=False)
    red_multi = store.get_module_redacted_dict(mod_multi_sec, schema_cls=_MultiNestedSecretDto)
    check(
        red_multi == {
            "primary": {"label": "p1", "dsn": "[REDACTED]"},
            "secondary": {"label": "p2", "dsn": "[REDACTED]"},
            "replicas": [{"label": "r1", "dsn": "[REDACTED]"}],
            "profiles": {"prod": {"label": "m1", "dsn": "[REDACTED]"}},
        },
        f"Sibling/list/map secret_field redaction failed: {red_multi}",
    )
    disk_multi_dir = yscb_root.path / ".modules" / "diskmulti"
    disk_multi_dir.mkdir(parents=True, exist_ok=True)
    (disk_multi_dir / "config.schema.json").write_text(
        json.dumps(
            {
                "type": "object",
                "properties": {
                    "items_cfg": {"type": "array", "items": {"type": "object", "properties": {"dsn": {"type": "string", "writeOnly": True}, "name": {"type": "string"}}}},
                    "map_cfg": {"type": "object", "additionalProperties": {"type": "object", "properties": {"dsn": {"type": "string", "x-yscb-secret": True}}}},
                },
            }
        ),
        encoding="utf-8",
    )
    mod_disk_multi = ModuleId("diskmulti")
    store.set_value(mod_disk_multi, "items_cfg", [{"dsn": "hidden-item", "name": "ok"}], local=False)
    store.set_value(mod_disk_multi, "map_cfg", {"eu": {"dsn": "hidden-map"}}, local=False)
    red_disk_multi = store.get_module_redacted_dict(mod_disk_multi)
    check(
        red_disk_multi == {"items_cfg": [{"dsn": "[REDACTED]", "name": "ok"}], "map_cfg": {"eu": {"dsn": "[REDACTED]"}}},
        f"Disk schema array/map secret redaction failed: {red_disk_multi}",
    )

    infilled_obj, added_paths = infill_json_object(
        {"workers": 8, "cache": {"max_mb": 512}},
        {"enabled": True, "workers": 2, "cache": {"max_mb": 64, "evict_policy": "lru"}},
    )
    check(
        infilled_obj == {"workers": 8, "enabled": True, "cache": {"max_mb": 512, "evict_policy": "lru"}}
        and set(added_paths) == {"enabled", "cache.evict_policy"},
        f"infill_json_object failed to preserve user values or infill nested keys: {infilled_obj}, {added_paths}",
    )

    staging_cfg = HostPath(cfg_ws / "staging_configurable")
    staging_cfg.path.mkdir(parents=True, exist_ok=True)
    (staging_cfg.path / "config.project.json.tmpl").write_text(
        json.dumps({"enabled": False, "workers": 1, "tags": ["tmpl"], "cache": {"max_mb": 32, "evict_policy": "arc"}}),
        encoding="utf-8",
    )
    (staging_cfg.path / "contribute.json.tmpl").write_text('{"hooks": ["from_tmpl"]}\n', encoding="utf-8")
    existing_contrib = yscb_root.path / "config" / "kdb" / "extra.json"
    existing_contrib.parent.mkdir(parents=True, exist_ok=True)
    existing_contrib.write_text('{"user_kept": true}\n', encoding="utf-8")
    (staging_cfg.path / "extra.json.tmpl").write_text('{"user_kept": false}\n', encoding="utf-8")

    deployed_files = store.deploy_configurable(mod_kdb, staging_cfg)
    check("contribute.json" in deployed_files and "extra.json" not in deployed_files, f"Unexpected deploy: {deployed_files}")
    check(
        json.loads(existing_contrib.read_text(encoding="utf-8")) == {"user_kept": True},
        "Existing non-config .tmpl target must never be overwritten",
    )
    post_deploy_typed = store.load_typed(mod_kdb, _SampleModuleConfigDto)
    check(
        post_deploy_typed.workers == 4 and post_deploy_typed.cache.max_mb == 256 and post_deploy_typed.enabled is False,
        f"deploy_configurable clobbered user-edited config.project.json keys: {post_deploy_typed}",
    )

    bad_staging_cfg = HostPath(cfg_ws / "bad_staging_configurable")
    bad_staging_cfg.path.mkdir(parents=True, exist_ok=True)
    (bad_staging_cfg.path / "raw_without_tmpl.json").write_text("{}\n", encoding="utf-8")
    expect_yscb_code(lambda: store.deploy_configurable(mod_kdb, bad_staging_cfg), ErrorCode.CONFIG_INVALID)

    local_db_sentinel = yscb_root.path / "storage.local" / "kdb" / "index.db"
    local_cfg_sentinel = yscb_root.path / "config.local" / "kdb" / "config.local.json"
    cache_sentinel = yscb_root.path / ".cache" / "kdb" / "ephemeral.bin"
    tracked_storage_file = yscb_root.path / "storage" / "kdb" / "glossary.json"
    local_db_sentinel.parent.mkdir(parents=True, exist_ok=True)
    cache_sentinel.parent.mkdir(parents=True, exist_ok=True)
    tracked_storage_file.parent.mkdir(parents=True, exist_ok=True)
    local_db_sentinel.write_bytes(b"sqlite_v1_keep")
    cache_sentinel.write_bytes(b"cache_v1_keep")
    tracked_storage_file.write_text('{"ver": 1}\n', encoding="utf-8")
    store.set_value(mod_kdb, "cache.evict_policy", "local_v1", local=True, schema_cls=_SampleModuleConfigDto)

    vault = SnapshotVault(
        host_dir=host_dir,
        yscb_root=yscb_root,
        policy=SnapshotRetentionPolicy(max_snapshots=3, max_age_days=7.0, coalesce_window_sec=60.0),
    )
    snap_one = vault.create_snapshot("pre_install")
    check(isinstance(snap_one, SnapshotMeta) and not snap_one.reused)
    check(
        not (yscb_root.path / ".snapshots" / snap_one.snapshot_id / "config_local").exists(),
        "SnapshotVault must NEVER back up config.local/ secrets into .snapshots/",
    )
    snap_zero_diff = vault.create_snapshot("repeat_noop")
    check(snap_zero_diff.reused and snap_zero_diff.snapshot_id == snap_one.snapshot_id, "Zero-diff must short-circuit")

    tracked_storage_file.write_text('{"ver": 2}\n', encoding="utf-8")
    snap_burst = vault.create_snapshot("burst_within_60s")
    check(
        snap_burst.reused and snap_burst.snapshot_id == snap_one.snapshot_id,
        "Burst coalesce window (<60s) must preserve window-start snapshot",
    )

    snap_forced_two = vault.create_snapshot("forced_v2", force=True)
    check((not snap_forced_two.reused) and snap_forced_two.snapshot_id != snap_one.snapshot_id)
    tracked_storage_file.write_text('{"ver": 3}\n', encoding="utf-8")
    snap_forced_three = vault.create_snapshot("forced_v3", force=True)
    tracked_storage_file.write_text('{"ver": 4}\n', encoding="utf-8")
    snap_forced_four = vault.create_snapshot("forced_v4", force=True)
    listed_snaps = vault.list_snapshots()
    check(
        len(listed_snaps) == 3
        and {s.snapshot_id for s in listed_snaps}
        == {snap_forced_two.snapshot_id, snap_forced_three.snapshot_id, snap_forced_four.snapshot_id},
        f"max_snapshots=3 failed to prune oldest snapshot: {listed_snaps}",
    )

    oldest_dir = yscb_root.path / ".snapshots" / snap_forced_two.snapshot_id
    expired_meta_file = oldest_dir / "snapshot.meta.json"
    if expired_meta_file.is_file():
        meta_doc = json.loads(expired_meta_file.read_text(encoding="utf-8"))
        meta_doc["created_epoch_sec"] = time.time() - (9.0 * 86400.0)
        expired_meta_file.write_text(json.dumps(meta_doc), encoding="utf-8")
    old_mtime = time.time() - (9.0 * 86400.0)
    os.utime(oldest_dir, (old_mtime, old_mtime))

    pruned_ids = vault.prune()
    check(snap_forced_two.snapshot_id in pruned_ids, f"Expired >7d snapshot not pruned: {pruned_ids}")

    local_db_sentinel.write_bytes(b"sqlite_v2_must_survive_restore")
    cache_sentinel.write_bytes(b"cache_v2_must_survive_restore")
    store.set_value(mod_kdb, "cache.evict_policy", "local_v2_must_survive", local=True, schema_cls=_SampleModuleConfigDto)
    tracked_storage_file.write_text('{"ver": 999}\n', encoding="utf-8")
    store.set_value(mod_kdb, "workers", 99, local=False, schema_cls=_SampleModuleConfigDto)

    restored_meta = vault.restore_snapshot(snap_forced_three.snapshot_id)
    check(restored_meta.snapshot_id == snap_forced_three.snapshot_id)
    check(
        json.loads(tracked_storage_file.read_text(encoding="utf-8")) == {"ver": 3}
        and store.load_typed(mod_kdb, _SampleModuleConfigDto).workers == 4,
        "SnapshotVault.restore_snapshot failed to restore tracked storage and config",
    )
    check(
        local_db_sentinel.read_bytes() == b"sqlite_v2_must_survive_restore"
        and cache_sentinel.read_bytes() == b"cache_v2_must_survive_restore"
        and json.loads(local_cfg_sentinel.read_text(encoding="utf-8")).get("cache", {}).get("evict_policy")
        == "local_v2_must_survive",
        "SnapshotVault MUST NEVER back up or overwrite config.local/, storage.local/, or .cache/",
    )



def _verify_secret_only_redaction_schema_defaults_and_os_locale(base_root: Path) -> None:
    import locale as _locale_mod
    from core.metadata.config import parse_locale_chain_tokens

    ws = base_root / "cfg_matrix"
    host_p = ws / "repo"
    yscb_p = host_p / ".yscb"
    host_p.mkdir(parents=True, exist_ok=True)
    yscb_p.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(host_p / "yscb.config.json"),
        {"yscb_root": ".yscb", "default_provider": "file://local", "installed_modules": {}},
    )
    store = ConfigStore(host_dir=HostPath(host_p), yscb_root=HostPath(yscb_p))

    # 1. Schema defaults layer beneath config.project.json and config.local.json
    mod_def = ModuleId("defmod")
    schema_dir = yscb_p / ".modules" / "defmod"
    schema_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(schema_dir / "config.schema.json"),
        {
            "type": "object",
            "properties": {
                "subagents": {"type": "string", "default": "auto"},
                "retries": {"type": "integer", "default": 3},
                "modes": {"type": "array", "items": {"type": "string"}, "default": ["fast"]},
                "nested": {
                    "type": "object",
                    "properties": {
                        "timeout_ms": {"type": "integer", "default": 5000},
                        "label": {"type": "string", "default": "base"},
                    },
                },
                "api_secret": {"type": "string", "writeOnly": True, "default": ""},
                "x_secret": {"type": "string", "x-yscb-secret": True, "default": ""},
            },
        },
    )
    # Without config.project.json or config.local.json, defaults are visible
    check(
        store.get_module_value(mod_def, "subagents") == "auto"
        and store.get_module_value(mod_def, "retries") == 3
        and store.get_module_value(mod_def, "nested.timeout_ms") == 5000,
        f"Schema defaults layer not merged into get_module_value: {store.get_module_dict(mod_def)}",
    )
    red_init = store.get_module_redacted_dict(mod_def)
    check(
        red_init.get("subagents") == "auto"
        and red_init.get("retries") == 3
        and isinstance(red_init.get("nested"), dict)
        and red_init["nested"].get("label") == "base",
        f"Schema defaults layer not merged into get_module_redacted_dict: {red_init}",
    )

    # 2. Secret-only config.local.json redaction + precedence (local > project > defaults)
    store.set_value(mod_def, "retries", 5, local=False)
    store.set_value(mod_def, "subagents", "off", local=True)
    store.set_value(mod_def, "modes", ["safe", "strict"], local=True)
    store.set_value(mod_def, "nested.label", "local_label", local=True)
    store.set_value(mod_def, "api_secret", "super-secret-value", local=True)
    store.set_value(mod_def, "x_secret", "x-hidden-value", local=True)

    red_after = store.get_module_redacted_dict(mod_def)
    check(
        red_after.get("subagents") == "off"
        and red_after.get("retries") == 5
        and red_after.get("modes") == ["safe", "strict"]
        and isinstance(red_after.get("nested"), dict)
        and red_after["nested"].get("timeout_ms") == 5000
        and red_after["nested"].get("label") == "local_label"
        and red_after.get("api_secret") == "[REDACTED]"
        and red_after.get("x_secret") == "[REDACTED]",
        f"Secret-only config.local.json redaction mismatch: {red_after}",
    )
    # Sensitive key name / inline secret in local is still masked even without schema
    mod_noschema = ModuleId("noschema")
    store.set_value(mod_noschema, "plain_flag", "enabled", local=True)
    store.set_value(mod_noschema, "auth_token", "tok-999", local=True)
    store.set_value(mod_noschema, "proxy_url", "https://alice:pw99@proxy.example", local=True)
    red_no = store.get_module_redacted_dict(mod_noschema)
    check(
        red_no.get("plain_flag") == "enabled"
        and red_no.get("auth_token") == "[REDACTED]"
        and "pw99" not in str(red_no.get("proxy_url"))
        and "[REDACTED]" in str(red_no.get("proxy_url")),
        f"No-schema local redaction mismatch: {red_no}",
    )

    # 3. OS locale auto-detection in parse_locale_chain_tokens
    clean_loc_env = {"LC_ALL": "", "LC_MESSAGES": "", "LANG": ""}
    with mock.patch.dict(os.environ, {**clean_loc_env, "LC_ALL": "zh_TW.UTF-8"}, clear=False):
        check(
            parse_locale_chain_tokens(None, store) == ("zh-TW", "zh", "en"),
            f"LC_ALL=zh_TW.UTF-8 failed: {parse_locale_chain_tokens(None, store)}",
        )
    with mock.patch.dict(os.environ, {**clean_loc_env, "LC_MESSAGES": "ja_JP.UTF-8", "LANG": "fr_FR.UTF-8"}, clear=False):
        check(
            parse_locale_chain_tokens(None, store) == ("ja-JP", "ja", "en"),
            f"LC_MESSAGES precedence failed: {parse_locale_chain_tokens(None, store)}",
        )
    with mock.patch.dict(os.environ, {**clean_loc_env, "LANG": "en_US.UTF-8"}, clear=False):
        check(
            parse_locale_chain_tokens(None, store) == ("en-US", "en"),
            f"LANG=en_US.UTF-8 failed: {parse_locale_chain_tokens(None, store)}",
        )
    for c_loc in ("C", "POSIX", "C.UTF-8"):
        with mock.patch.dict(os.environ, {**clean_loc_env, "LC_ALL": c_loc}, clear=False):
            check(
                parse_locale_chain_tokens(None, store) == ("zh", "en"),
                f"Expected fallback ('zh', 'en') for {c_loc!r}, got {parse_locale_chain_tokens(None, store)}",
            )
    with (
        mock.patch.dict(os.environ, clean_loc_env, clear=False),
        mock.patch.object(_locale_mod, "getlocale", return_value=("zh_TW", "UTF-8")),
    ):
        check(
            parse_locale_chain_tokens(None, store) == ("zh-TW", "zh", "en"),
            "locale.getlocale() fallback failed",
        )
    with (
        mock.patch.dict(os.environ, clean_loc_env, clear=False),
        mock.patch.object(_locale_mod, "getlocale", return_value=(None, None)),
    ):
        check(
            parse_locale_chain_tokens(None, store) == ("zh", "en"),
            "Empty OS locale must fall back to ('zh', 'en')",
        )
    # Explicit core.locale overrides OS locale; explicit raw_env_locale overrides both
    store.set_value(ModuleId("core"), "locale", ["ko", "en"], local=False)
    with mock.patch.dict(os.environ, {**clean_loc_env, "LC_ALL": "zh_TW.UTF-8"}, clear=False):
        check(parse_locale_chain_tokens(None, store) == ("ko", "en"))
        check(parse_locale_chain_tokens("de", store) == ("de", "en"))




class TestMetadataConfig(LogicalTestFixture):
    """Unit tests for core.metadata.config."""

    def test_metadata_config_and_snapshot_vault(self) -> None:
        _verify_metadata_config_and_snapshot_vault(self.temp_dir)

    @requires(TestRequirement.SYMLINK)
    def test_snapshot_vault_prune_and_local_config_symlink_guards(self) -> None:
        cfg_ws = self.temp_dir / "cfg_symlink_ws"
        host_dir = HostPath(cfg_ws / "host")
        yscb_root = HostPath(cfg_ws / "host" / ".yscb")
        (yscb_root.path / ".snapshots").mkdir(parents=True, exist_ok=True)
        (host_dir.path / "yscb.config.json").write_text(
            json.dumps({"yscb_root": ".yscb", "default_provider": "local", "installed_modules": {}}),
            encoding="utf-8",
        )
        store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
        vault = SnapshotVault(host_dir=host_dir, yscb_root=yscb_root)

        ext_ro_file = cfg_ws / "external_readonly.txt"
        ext_ro_file.write_text("immutable", encoding="utf-8")
        orphan_sym_tmp = yscb_root.path / ".snapshots" / ".tmp_999999_deadbeef"
        os.chmod(ext_ro_file, stat.S_IREAD)
        try:
            ro_mode_before = stat.S_IMODE(os.lstat(ext_ro_file).st_mode)
            os.symlink(ext_ro_file, orphan_sym_tmp)
            _ = vault.prune()
            check(not os.path.lexists(orphan_sym_tmp), "Orphan .tmp_* symlink in .snapshots must be unlinked during prune")
            check(
                stat.S_IMODE(os.lstat(ext_ro_file).st_mode) == ro_mode_before,
                "SnapshotVault cleanup must never chmod through symlinks to external files",
            )
        finally:
            orphan_sym_tmp.unlink(missing_ok=True)
            os.chmod(ext_ro_file, stat.S_IWRITE | stat.S_IREAD)

        mod_sym_test = ModuleId("symcfg")
        check(store.get_module_dict(mod_sym_test) == {}, "Initial absent config must return empty dict")
        sym_local_dir = yscb_root.path / "config.local" / "symcfg"
        sym_local_dir.mkdir(parents=True, exist_ok=True)
        secret_outside = cfg_ws / "outside_secret.json"
        secret_outside.write_text('{"leaked": true}\n', encoding="utf-8")
        sym_target = sym_local_dir / "config.local.json"
        os.symlink(secret_outside, sym_target)
        try:
            expect_yscb_code(lambda: store.get_module_dict(mod_sym_test), ErrorCode.SECURITY_GATED)
        finally:
            sym_target.unlink(missing_ok=True)

    def test_secret_only_redaction_schema_defaults_and_os_locale(self) -> None:
        _verify_secret_only_redaction_schema_defaults_and_os_locale(self.temp_dir)

    def test_config_matrix_not_schema_cycle_rejected(self) -> None:
        ws = self.temp_dir / "not_cycle_ws"
        host_dir = ws / "host"
        yscb_root = host_dir / ".yscb"
        mod_dir = yscb_root / ".modules" / "demo_not"
        mod_dir.mkdir(parents=True, exist_ok=True)
        (host_dir / "yscb.config.json").write_text(
            json.dumps({"yscb_root": ".yscb", "default_provider": "local", "installed_modules": {}}),
            encoding="utf-8",
        )
        store = ConfigStore(host_dir=HostPath(host_dir), yscb_root=HostPath(yscb_root))
        mod_id = ModuleId("demo_not")

        cyclic_not_schema: dict[str, object] = {
            "$defs": {"loop": {"not": {"$ref": "#/$defs/loop"}}},
            "$ref": "#/$defs/loop",
        }
        (mod_dir / "config.schema.json").write_text(json.dumps(cyclic_not_schema), encoding="utf-8")
        expect_yscb_code(
            lambda: store.set_value(mod_id, "x", 1, local=False),
            ErrorCode.CONFIG_INVALID,
        )

        valid_not_schema: dict[str, object] = {
            "type": "object",
            "properties": {"mode": {"not": {"const": "forbidden"}}},
        }
        (mod_dir / "config.schema.json").write_text(json.dumps(valid_not_schema), encoding="utf-8")
        store.reload()
        store.set_value(mod_id, "mode", "allowed", local=False)
        check(store.get_module_value(mod_id, "mode") == "allowed", "Non-forbidden value should pass 'not' schema")
        expect_yscb_code(
            lambda: store.set_value(mod_id, "mode", "forbidden", local=False),
            ErrorCode.CONFIG_INVALID,
        )

    def test_snapshot_restore_passthrough_keyboard_interrupt(self) -> None:
        ws = self.temp_dir / "snap_kbint_ws"
        host_dir = ws / "host"
        yscb_root = host_dir / ".yscb"
        (yscb_root / "config" / "demo").mkdir(parents=True, exist_ok=True)
        (host_dir / "yscb.config.json").write_text(
            json.dumps({"yscb_root": ".yscb", "default_provider": "local", "installed_modules": {}}),
            encoding="utf-8",
        )
        cfg_file = yscb_root / "config" / "demo" / "config.project.json"
        cfg_file.write_text(json.dumps({"v": 1}), encoding="utf-8")

        vault = SnapshotVault(host_dir=HostPath(host_dir), yscb_root=HostPath(yscb_root))
        snap = vault.create_snapshot("before-kbint", force=True)
        cfg_file.write_text(json.dumps({"v": 2}), encoding="utf-8")

        got_kbint = False
        with mock.patch("core.metadata.config.snapshot._cfg_materialize_restore_staging_dir", side_effect=KeyboardInterrupt):
            try:
                vault.restore_snapshot(snap.snapshot_id)
            except KeyboardInterrupt:
                got_kbint = True
        check(got_kbint, "Snapshot restore must propagate KeyboardInterrupt instead of wrapping as CONFIG_INVALID")
        check(json.loads(cfg_file.read_text(encoding="utf-8")) == {"v": 2}, "Interrupted restore must leave live config intact")

    def test_config_store_schema_fail_closed_redaction_and_dotted_keys(self) -> None:
        ws = self.temp_dir / "cfg_edges"
        host_p = ws / "h"
        yscb_p = host_p / ".yscb"
        mod_dir = yscb_p / ".modules" / "demo"
        mod_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(HostPath(host_p / "yscb.config.json"), {"yscb_root": ".yscb", "installed_modules": {}})
        store = ConfigStore(host_dir=HostPath(host_p), yscb_root=HostPath(yscb_p))

        with self.subTest("reserved_ids_and_local_installed_modules_override"):
            for r_nm in ("locks", "wheels", "daemon", "project"):
                expect_yscb_code(
                    lambda n=r_nm: ModuleManifest(id=ModuleId(n), version=SemVer4.parse("2.0.0.0"), description="r"),
                    ErrorCode.CONFIG_INVALID,
                )
            expect_yscb_code(lambda: store.get_module_dict(ModuleId("locks")), ErrorCode.CONFIG_INVALID)
            loc_cfg = host_p / "yscb.config.local.json"
            loc_cfg.write_text(json.dumps({"installed_modules": {"rogue": {"version": "2.0.0.0", "installed_at": "2026-01-01T00:00:00Z", "provider": "local"}}}), encoding="utf-8")
            expect_yscb_code(store.load_host_config, ErrorCode.CONFIG_INVALID)
            loc_cfg.unlink()

        with self.subTest("not_missing_ref_pattern_secret_fallback_and_recursive_secret"):
            atomic_write_json(HostPath(mod_dir / "config.schema.json"), {"type": "object", "properties": {"val": {"not": {"$ref": "#/$defs/missing_def"}}}})
            expect_yscb_code(lambda: store.set_value(ModuleId("demo"), "val", "anything"), ErrorCode.CONFIG_INVALID)

            for pat in ("^tok_[0-9]+$", "^secret_" + ("a" * 520) + "$", "[unclosed_re"):
                atomic_write_json(HostPath(mod_dir / "config.schema.json"), {"type": "object", "patternProperties": {pat: {"type": "string", "x-yscb-secret": True}}})
                atomic_write_json(HostPath(yscb_p / "config" / "demo" / "config.project.json"), {"tok_42": "CLEAR_SECRET"})
                store.reload()
                check(store.get_module_redacted_dict(ModuleId("demo")).get("tok_42") == "[REDACTED]", f"Pattern {pat[:12]} must redact")

            @dataclass(frozen=True, slots=True)
            class _RecSec:
                secret_tok: str = secret_field(default="")
                child: Optional[_RecSec] = None

            atomic_write_json(HostPath(yscb_p / "config" / "recmod" / "config.project.json"), {"secret_tok": "s0", "child": {"secret_tok": "s1", "child": {"secret_tok": "s2"}}})
            red_rec = json.dumps(store.get_module_redacted_dict(ModuleId("recmod"), schema_cls=_RecSec))
            check("s0" not in red_rec and "s1" not in red_rec and "s2" not in red_rec, f"Recursive secret leaked: {red_rec}")

        with self.subTest("mixed_flat_nested_precedence_dotted_literal_and_whitespace_keys"):
            atomic_write_json(HostPath(yscb_p / "config" / "core" / "config.project.json"), {"security": {"ci_approve_gated": True, "agent_env_prefixes": ["P_"]}})
            atomic_write_json(HostPath(yscb_p / "config.local" / "core" / "config.local.json"), {"security.ci_approve_gated": False, "security.agent_env_prefixes": ["L_"]}, file_mode=0o600)
            store.reload()
            check(store.get_module_value(ModuleId("core"), "security.ci_approve_gated") is False)
            check(store.get_module_value(ModuleId("core"), "security.agent_env_prefixes") == ["L_"])

            atomic_write_json(HostPath(mod_dir / "config.schema.json"), {"type": "object", "required": ["must_keep"], "properties": {"must_keep": {"type": "string"}, "a.b": {"type": "string"}, "nested": {"type": "object", "properties": {"k": {"type": "integer"}}}}})
            atomic_write_json(HostPath(yscb_p / "config" / "demo" / "config.project.json"), {"must_keep": "ok", "db.host": "proj"})
            store.reload()
            expect_yscb_code(lambda: store.unset_value(ModuleId("demo"), "must_keep", local=False), ErrorCode.CONFIG_INVALID)
            store.set_value(ModuleId("demo"), "db.host", "local.ov", local=True)
            check(store.get_module_value(ModuleId("demo"), "db.host") == "local.ov")
            store.set_value(ModuleId("demo"), "a.b", "lit", local=False)
            store.set_value(ModuleId("demo"), "nested.k", 9, local=False)
            raw_demo = json.loads((yscb_p / "config" / "demo" / "config.project.json").read_text(encoding="utf-8"))
            check(raw_demo.get("a.b") == "lit" and raw_demo.get("nested") == {"k": 9})
            for bad_k in (" padded", "trailing ", "a. b", "a .b"):
                expect_yscb_code(lambda k=bad_k: store.set_value(ModuleId("demo"), k, 1, local=False), ErrorCode.CONFIG_INVALID)

        with self.subTest("vo_schema_int_keys_decimal_overflow_unique_items_and_het_tuple"):
            @dataclass(frozen=True, slots=True)
            class _VoCfg:
                blob: bytes = b"ok"
                ver: SemVer4 = SemVer4(1, 0, 0, 0)
                int_map: Mapping[int, str] = field(default_factory=dict)
                target_task: TaskId = TaskId("demo.run")
                trigger_event: EventId = EventId("demo.done")
                mount_target: SemanticUri = SemanticUri("project", "docs")

            (yscb_p / ".modules" / "t1cfg").mkdir(parents=True, exist_ok=True)
            atomic_write_json(HostPath(yscb_p / ".modules" / "t1cfg" / "config.schema.json"), SchemaExporter.export(_VoCfg, title="T1"))
            store.reload()
            expect_yscb_code(lambda: store.set_value(ModuleId("t1cfg"), "blob", "!!!not_b64!!!"), ErrorCode.CONFIG_INVALID)
            expect_yscb_code(lambda: store.set_value(ModuleId("t1cfg"), "ver", "not-semver"), ErrorCode.CONFIG_INVALID)
            for bad_ik in ("abc", "01", "+1", "-0"):
                expect_yscb_code(lambda k=bad_ik: store.set_value(ModuleId("t1cfg"), f"int_map.{k}", "v"), ErrorCode.CONFIG_INVALID)
            store.set_value(ModuleId("t1cfg"), "blob", "aGVsbG8=")
            store.set_value(ModuleId("t1cfg"), "ver", "2.1.0.0")
            store.set_value(ModuleId("t1cfg"), "int_map.42", "ok")
            check(store.load_typed(ModuleId("t1cfg"), _VoCfg).int_map == {42: "ok"})

            (yscb_p / ".modules" / "kwmod").mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                HostPath(yscb_p / ".modules" / "kwmod" / "config.schema.json"),
                {
                    "$ref": "#/$defs/Root",
                    "$defs": {
                        "Root": {
                            "type": "object",
                            "properties": {
                                "a.b": {"type": "string", "writeOnly": True},
                                "huge": {"type": "number", "multipleOf": 1e-300},
                                "step": {"type": "number", "exclusiveMinimum": 0, "multipleOf": 0.5},
                                "meta": {"type": "object", "minProperties": 1, "additionalProperties": True},
                                "uniq_nums": {"type": "array", "items": {"type": "number"}, "uniqueItems": True},
                            },
                            "additionalProperties": False,
                        }
                    },
                },
            )
            store.reload()
            expect_yscb_code(lambda: store.set_value(ModuleId("kwmod"), "step", 0, local=True), ErrorCode.CONFIG_INVALID)
            expect_yscb_code(lambda: store.set_value(ModuleId("kwmod"), "step", 0.3, local=True), ErrorCode.CONFIG_INVALID)
            expect_yscb_code(lambda: store.set_value(ModuleId("kwmod"), "meta", {}, local=True), ErrorCode.CONFIG_INVALID)
            expect_yscb_code(lambda: store.set_value(ModuleId("kwmod"), "extra", 1, local=True), ErrorCode.CONFIG_INVALID)
            expect_yscb_code(lambda: store.set_value(ModuleId("kwmod"), "uniq_nums", [1, 1.0], local=True), ErrorCode.CONFIG_INVALID)
            expect_yscb_code(lambda: store.set_value(ModuleId("kwmod"), "huge", 1e305, local=True), ErrorCode.CONFIG_INVALID)
            store.set_value(ModuleId("kwmod"), "step", 1.5, local=True)
            store.set_value(ModuleId("kwmod"), "a.b", "TOP_SECRET", local=False)
            check(store.get_module_redacted_dict(ModuleId("kwmod")).get("a.b") == "[REDACTED]")

            atomic_write_json(HostPath(yscb_p / "config" / "het" / "config.project.json"), {"pair": [{"label": "open"}, {"label": "hidden"}]})
            check(store.get_module_redacted_dict(ModuleId("het"), schema_cls=_HetPairDto) == {"pair": [{"label": "open"}, {"label": "[REDACTED]"}]})

            ext_defs = {
                "Rec": {"type": "object", "properties": {"name": {"type": "string", "default": "leaf"}, "left": {"$ref": "#/$defs/Rec", "description": "l"}}},
            }
            ext_out = extract_json_schema_defaults({"type": "object", "properties": {"rec": {"$ref": "#/$defs/Rec"}, "tail": {"type": "object", "properties": {"port": {"type": "integer", "default": 8080}}}}}, ext_defs)
            check(ext_out.get("tail") == {"port": 8080}, f"extract_json_schema_defaults failed: {ext_out}")

    def test_manifest_parser_layers_drift_probe_and_surface_registry(self) -> None:
        ws = self.temp_dir / "mf_layers"
        host_p = ws / "h"
        yscb_p = host_p / ".yscb"
        yscb_p.mkdir(parents=True, exist_ok=True)
        atomic_write_json(HostPath(host_p / "yscb.config.json"), {"yscb_root": ".yscb", "default_provider": "", "installed_modules": {}})
        store = ConfigStore(host_dir=HostPath(host_p), yscb_root=HostPath(yscb_p))

        with self.subTest("manifest_parser_release_and_pip_validation"):
            mf_spec = parse_manifest_dict(
                {"schema_version": 2, "id": "rel-spec", "version": "2.1.0.0", "description": "s", "release": {"type": "minor", "urgency": "recommended", "summary": "ok"}},
                expected_id=ModuleId("rel-spec"),
            )
            check(mf_spec.release == ReleaseMeta(release_type="minor", urgency=ReleaseUrgency.RECOMMENDED, summary="ok"))
            mf_alias = parse_manifest_dict(
                {"schema_version": 2, "id": "rel-alias", "version": "2.1.0.1", "description": "a", "release": {"release_type": "hotfix", "urgency": "critical", "summary": "fix"}}
            )
            check(mf_alias.release == ReleaseMeta(release_type="hotfix", urgency=ReleaseUrgency.CRITICAL, summary="fix"))
            for bad_rel in ({"type": "minor", "release_type": "minor"}, {"type": "minor", "extra_key": "x"}):
                expect_yscb_code(lambda r=bad_rel: parse_manifest_dict({"schema_version": 2, "id": "bad", "version": "2.0.0.0", "description": "b", "release": r}), ErrorCode.CONFIG_INVALID)
            expect_yscb_code(lambda: parse_manifest_dict({"schema_version": 2, "id": "w", "version": "2.0.0.0", "description": "m"}, expected_id=ModuleId("e")), ErrorCode.CONFIG_INVALID)
            expect_yscb_code(lambda: parse_manifest_dict({"schema_version": 2, "id": "u", "version": "2.0.0.0", "description": "u", "extra": 1}), ErrorCode.CONFIG_INVALID)
            mf_empty_pip = ModuleManifest(id=ModuleId("upip"), version=SemVer4.parse("2.0.0.0"), description="p", pip_dependencies={"demo-wheel": ""})
            check(mf_empty_pip.pip_dependencies["demo-wheel"] == "")
            for bad_pip in (
                {"demo": "--extra-index-url=http://evil"},
                {"demo": "1.2.0"},
                {"demo": "^1.2.0"},
                {"demo": "./local-1.0.whl"},
                {"demo[-bad]": ">=1.0.0"},
                {"demo[a,,b]": ">=1.0.0"},
            ):
                expect_yscb_code(lambda m=bad_pip: ModuleManifest(id=ModuleId("bpip"), version=SemVer4.parse("2.0.0.0"), description="b", pip_dependencies=m), ErrorCode.CONFIG_INVALID)
            expect_yscb_code(lambda: ModuleManifest(id=ModuleId("badgrp"), version=SemVer4.parse("2.0.0.0"), description="g", venv_group="mod_badgrp", pip_dependencies={"a": "==1.0"}), ErrorCode.CONFIG_INVALID)

            core_tmpl = CORE_SRC_ROOT / "configurable" / "config.project.json.tmpl"
            core_ign = CORE_SRC_ROOT / ".yscbignore"
            check(core_tmpl.is_file() and core_ign.is_file())
            tmpl_doc = json.loads(core_tmpl.read_text(encoding="utf-8"))
            check(tmpl_doc.get("project_root") == "./" and tmpl_doc.get("locale") == ["zh", "en"])
            check("config.project.json" in store.deploy_configurable(ModuleId("core"), HostPath(CORE_SRC_ROOT / "configurable")))

        with self.subTest("inspect_module_layers_strips_local_secrets"):
            (yscb_p / ".modules" / "secmod").mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                HostPath(yscb_p / ".modules" / "secmod" / "config.schema.json"),
                {
                    "type": "object",
                    "properties": {
                        "endpoint": {"type": "string", "default": "https://default.local"},
                        "api_key": {"type": "string", "x-yscb-secret": True},
                    },
                },
            )
            atomic_write_json(HostPath(yscb_p / "config" / "secmod" / "config.project.json"), {"endpoint": "https://proj.local"})
            atomic_write_json(HostPath(yscb_p / "config.local" / "secmod" / "config.local.json"), {"api_key": "SUPER_SECRET_123"}, file_mode=0o600)
            store.reload()
            snap = store.inspect_module_layers(ModuleId("secmod"))
            check(isinstance(snap, ModuleConfigLayersSnapshot))
            check(snap.project_layer.get("endpoint") == "https://proj.local")
            check("api_key" not in snap.local_layer and "api_key" in snap.configured_local_secrets, f"Secret leaked or omitted: {snap}")

        with self.subTest("detect_installed_module_drift_all_kinds"):
            atomic_write_json(
                HostPath(host_p / "yscb.config.json"),
                {
                    "yscb_root": ".yscb",
                    "default_provider": "./r",
                    "installed_modules": {
                        "core": {"version": "2.0.0.0", "installed_at": "2026-01-01T00:00:00Z", "provider": "./r"},
                        "plug": {"version": "1.0.0.0", "installed_at": "2026-01-01T00:00:00Z", "provider": "./r"},
                        "gone": {"version": "1.0.0.0", "installed_at": "2026-01-01T00:00:00Z", "provider": "./r"},
                        "devb": {"version": "2.0.0.build", "installed_at": "2026-01-01T00:00:00Z", "provider": "./r"},
                    },
                },
            )
            for mid, ver in (("core", "2.0.0.0"), ("plug", "1.9.0.0"), ("devb", "2.0.0.0"), ("untracked", "1.0.0.0")):
                d = yscb_p / ".modules" / mid
                d.mkdir(parents=True, exist_ok=True)
                atomic_write_json(HostPath(d / "manifest.json"), {"id": mid, "version": ver, "description": mid})
            store.reload()
            drifts = {str(d["module_id"]): d for d in store.detect_installed_module_drift()}
            check(drifts.get("plug", {}).get("kind") == "version_mismatch", f"Expected version_mismatch: {drifts}")
            check(drifts.get("gone", {}).get("kind") == "missing", f"Expected missing: {drifts}")
            check(drifts.get("untracked", {}).get("kind") == "untracked_on_disk", f"Expected untracked_on_disk: {drifts}")
            check("devb" not in drifts and "core" not in drifts, f"Build triple match or exact match must not drift: {drifts}")

        with self.subTest("installed_probe_fail_closed_and_surface_registry_weakref"):
            bad_probe_dir = ws / "bad_probe"
            bad_probe_dir.mkdir(parents=True, exist_ok=True)
            (bad_probe_dir / "yscb.config.json").write_text("{corrupt_json", encoding="utf-8")
            mods_found, _fp = discover_installed_modules_with_fingerprint(HostPath(bad_probe_dir))
            check(mods_found == frozenset({ModuleId("core")}), f"Expected Fail-Closed {{core}}, got {mods_found}")

            class _TempMod:
                pass

            tmp_obj = _TempMod()
            register_compiled_module_surface_meta(
                tmp_obj,
                aliases=("op",),
                description="Ops",
                group_summaries={"ops": "Ops group"},
                root_default_tasks=frozenset({TaskId("ops.run")}),
            )
            check(lookup_compiled_module_surface_meta(tmp_obj) == (("op",), "Ops"))
            check(dict(lookup_compiled_module_group_summaries(tmp_obj)) == {"ops": "Ops group"})
            check(lookup_compiled_module_root_default_tasks(tmp_obj) == frozenset({TaskId("ops.run")}))
            del tmp_obj
            gc.collect()

    def test_snapshot_vault_expiry_tamper_unlink_rollback_and_sole_prev(self) -> None:
        # Short paths to keep Windows MAX_PATH headroom clean
        ws = self.temp_dir / "sp"
        host_p = ws / "h"
        yscb_p = host_p / ".yscb"
        yscb_p.mkdir(parents=True, exist_ok=True)
        atomic_write_json(HostPath(host_p / "yscb.config.json"), {"yscb_root": ".yscb", "default_provider": "", "installed_modules": {}})

        with self.subTest("expired_snapshot_not_reused_and_tampered_fingerprint_rejected"):
            vault = SnapshotVault(
                host_dir=HostPath(host_p),
                yscb_root=HostPath(yscb_p),
                policy=SnapshotRetentionPolicy(max_snapshots=5, max_age_days=7.0, coalesce_window_sec=60.0),
            )
            first_snap = vault.create_snapshot("aged-check", force=True)
            aged_meta_p = yscb_p / ".snapshots" / first_snap.snapshot_id / "snapshot.meta.json"
            aged_doc = json.loads(aged_meta_p.read_text(encoding="utf-8"))
            aged_doc["created_epoch_sec"] = time.time() - (9.0 * 86400.0)
            aged_meta_p.write_text(json.dumps(aged_doc), encoding="utf-8")
            refreshed_snap = vault.create_snapshot("post-expiry", force=False)
            check(not refreshed_snap.reused and refreshed_snap.snapshot_id != first_snap.snapshot_id)
            _ = vault.prune()
            check(refreshed_snap.snapshot_id in {m.snapshot_id for m in vault.list_snapshots()})

            tamper_meta_p = yscb_p / ".snapshots" / refreshed_snap.snapshot_id / "snapshot.meta.json"
            tamper_doc = json.loads(tamper_meta_p.read_text(encoding="utf-8"))
            tamper_doc["host_config_sha256"] = None
            tamper_doc["dirs"] = {"config": [], "storage": []}
            tamper_doc["entries"] = {"config": {}, "storage": {}}
            tamper_meta_p.write_text(json.dumps(tamper_doc), encoding="utf-8")
            expect_yscb_code(lambda: vault.restore_snapshot(refreshed_snap.snapshot_id), ErrorCode.CONFIG_INVALID)
            expect_yscb_code(lambda: vault.restore_snapshot("nonexistent_snap_id"), ErrorCode.CONFIG_INVALID)

        with self.subTest("sole_prev_copy_preserved_without_live_config_then_swept"):
            sole_h = ws / "s1" / "h"
            sole_y = sole_h / ".yscb"
            sole_prev = sole_y / ".tmp_prev_config_999999_dead"
            sole_prev.mkdir(parents=True, exist_ok=True)
            (sole_prev / "sole.json").write_text('{"preserved": true}', encoding="utf-8")
            sole_v = SnapshotVault(
                host_dir=HostPath(sole_h),
                yscb_root=HostPath(sole_y),
                policy=SnapshotRetentionPolicy(coalesce_window_sec=0.0),
            )
            _ = sole_v.create_snapshot("no_live", force=True)
            check(sole_prev.is_dir() and (sole_prev / "sole.json").is_file())
            (sole_y / "config").mkdir(parents=True, exist_ok=True)
            (sole_y / "config" / "live.json").write_text('{"live": true}', encoding="utf-8")
            _ = sole_v.create_snapshot("with_live", force=True)
            check(not sole_prev.exists())

        with self.subTest("host_config_unlink_failure_rolls_back_config_and_storage"):
            rb_h = ws / "rb" / "h"
            rb_y = rb_h / ".yscb"
            (rb_y / "config" / "m").mkdir(parents=True, exist_ok=True)
            (rb_y / "storage" / "m").mkdir(parents=True, exist_ok=True)
            (rb_y / "config" / "m" / "c.json").write_text('{"v": 1}', encoding="utf-8")
            (rb_y / "storage" / "m" / "s.txt").write_text("s1", encoding="utf-8")
            rb_v = SnapshotVault(host_dir=HostPath(rb_h), yscb_root=HostPath(rb_y))
            snap_pre = rb_v.create_snapshot("before_host_cfg")
            (rb_h / "yscb.config.json").write_text('{"yscb_root": ".yscb", "default_provider": "https://ex", "installed_modules": {}}', encoding="utf-8")
            (rb_y / "config" / "m" / "c.json").write_text('{"v": 2}', encoding="utf-8")
            (rb_y / "storage" / "m" / "s.txt").write_text("s2", encoding="utf-8")
            orig_unlink = os.unlink

            def _deny_host_cfg_unlink(p: object, *_a: object, **_kw: object) -> None:
                if str(p).endswith("yscb.config.json"):
                    raise PermissionError("Simulated locked yscb.config.json")
                orig_unlink(str(p))

            with mock.patch("core.metadata.config.snapshot.os.unlink", side_effect=_deny_host_cfg_unlink):
                expect_yscb_code(lambda: rb_v.restore_snapshot(snap_pre.snapshot_id), ErrorCode.CONFIG_INVALID)
            check(
                (rb_h / "yscb.config.json").is_file()
                and json.loads((rb_y / "config" / "m" / "c.json").read_text(encoding="utf-8")) == {"v": 2}
                and (rb_y / "storage" / "m" / "s.txt").read_text(encoding="utf-8") == "s2",
                "Failed host config unlink must roll back config/ and storage/",
            )
