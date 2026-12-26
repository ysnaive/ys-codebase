"""Domain 3 and Domain 4 verification suite covering core.metadata.{config,contributes} and core.packaging.{env,installer}."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field, make_dataclass
import gc
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest.mock
from typing import Annotated, Mapping, Optional, Union
from unittest import mock
import weakref
import zipfile

from core.filesystem.fs import FileLock, atomic_write_bytes, atomic_write_json
from core.filesystem.vfs import UriMountTable, VfsHub, build_standard_mount_rules
from core.foundation import (
    SchemaExporter,
    SemanticUri,
    SpaceId,
    TEST_SANDBOX_ENV_KEY,
    CancellationToken,
    DataclassCodec,
    EnvHash,
    ErrorCode,
    EventId,
    TaskId,
    IS_WINDOWS,
    HostPath,
    ManagedProcessTree,
    ModuleId,
    SemVer4,
    TaskCancelledException,
    VersionConstraint,
    YscbError,
    secret_field,
)
from core.metadata.config import (
    ConfigStore,
    extract_json_schema_defaults,
    DeepInfiller,
    HostConfig,
    InstalledModuleRecord,
    ModuleManifest,
    OptionalDependencySpec,
    ReleaseMeta,
    ReleaseUrgency,
    SnapshotMeta,
    SnapshotRetentionPolicy,
    SnapshotVault,
    parse_manifest_dict,
)
from core.metadata.contributes import (
    AggregatedContributes,
    CoreSpaceContribution,
    extract_validated_uri_schemes,
    resolve_workspace_project_root,
    ContribField,
    ContributesAggregator,
    ContributesSchemaBundle,
    ExtensionPointSpec,
    MergeStrategy,
    ProvenanceEntry,
    ProvenanceGraph,
    ValidationIssue,
    ValidationReport,
    ValidationSeverity,
    compile_extension_points,
    core_builtin_extension_points,
    extract_parsed_space_contributions,
    scan_workspace_locale_dictionaries,
    discover_installed_manifests_map,
    load_workspace_locale_catalog,
    validate_locale_bundle,
)
from core.packaging.env import (
    EnvBuildResult,
    EnvGarbageCollector,
    EnvGcPolicy,
    EnvGcResult,
    EnvHealthProbe,
    EnvHealthReport,
    EnvSpec,
    ImmutableVenvPool,
    acquire_env_lease_for_python,
    acquire_env_shared_lease,
    touch_env_last_used,
)
from core.packaging.installer import (
    AtomicPackageDeployer,
    DependencySolver,
    DeploymentReport,
    MigrationRollbackHandle,
    IndexReleaseRecord,
    MirrorStore,
    RemoteModuleIndex,
    OfflinePackageEngine,
    PackageRequest,
    ProviderClient,
    PurgeLevel,
    UpdateChecker,
)
from _paths import CORE_SRC_ROOT, CORE_V2_ROOT
from _harness import assert_raises_val_error, check, expect_yscb_code, unlink_dir_symlink


@dataclass(frozen=True, slots=True)
class _UniqueRuleItem:
    id: str
    name: str
    note: str = "base"


@dataclass(frozen=True, slots=True)
class _UniqueRulesPoint:
    rules: Annotated[tuple[_UniqueRuleItem, ...], ContribField(merge=MergeStrategy.UNIQUE)] = ()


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
class _CredBlockDto:
    label: str = "main"
    dsn: str = secret_field(default="")


@dataclass(frozen=True, slots=True)
class _MultiNestedSecretDto:
    primary: _CredBlockDto = field(default_factory=_CredBlockDto)
    secondary: Annotated[Optional[_CredBlockDto], "backup"] = None
    replicas: tuple[_CredBlockDto, ...] = ()
    profiles: Mapping[str, _CredBlockDto] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _ContribRouteRuleDto:
    prefix: str
    priority: int = 10
    banner: str = "nested_default"


@dataclass(frozen=True, slots=True)
class _ContribNamedActionDto:
    id: str
    label: str = ""


@dataclass(frozen=True, slots=True)
class _ContribPluginPointDto:
    routes: Annotated[
        Mapping[str, _ContribRouteRuleDto],
        ContribField(merge=MergeStrategy.UNIQUE, description="Unique named routes"),
    ] = field(default_factory=dict)
    hooks: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Ordered hook names", dedupe=True),
    ] = ()
    banner: Annotated[
        str,
        ContribField(merge=MergeStrategy.REPLACE, description="Active banner text"),
    ] = "init"
    flags: Annotated[
        Mapping[str, bool],
        ContribField(merge=MergeStrategy.MERGE, description="Merged feature flags"),
    ] = field(default_factory=dict)
    bounds: Optional[tuple[int, int]] = None
    actions: Annotated[
        tuple[_ContribNamedActionDto, ...],
        ContribField(merge=MergeStrategy.UNIQUE, description="Unique action items"),
    ] = ()


@dataclass(frozen=True, slots=True)
class _ContribLocaleEntryDto:
    definition: str
    zh: str = ""
    en: str = ""


def _build_int_group_point_type() -> type[object]:
    leaf_cls = make_dataclass("_SharedLeafDto", [("val", int, 1)], frozen=True, slots=True)
    group_cls = make_dataclass(
        "_SharedGroupDto",
        [("leaf", leaf_cls, field(default_factory=leaf_cls))],
        frozen=True,
        slots=True,
    )
    return make_dataclass(
        "_PointHolderDto",
        [("group", group_cls, field(default_factory=group_cls))],
        frozen=True,
        slots=True,
    )


def _build_str_group_point_type() -> type[object]:
    leaf_cls = make_dataclass("_SharedLeafDto", [("val", str, "x")], frozen=True, slots=True)
    group_cls = make_dataclass(
        "_SharedGroupDto",
        [("leaf", leaf_cls, field(default_factory=leaf_cls))],
        frozen=True,
        slots=True,
    )
    return make_dataclass(
        "_PointHolderDto",
        [("group", group_cls, field(default_factory=group_cls))],
        frozen=True,
        slots=True,
    )


def _build_pure_wheel(wheel_dir: Path, dist_name: str, pkg_import_name: str, version: str, marker_val: int) -> Path:
    wheel_dir.mkdir(parents=True, exist_ok=True)
    whl_name = f"{pkg_import_name}-{version}-py3-none-any.whl"
    whl_path = wheel_dir / whl_name
    init_bytes = f"MARKER_VALUE = {marker_val}\nVERSION = {version!r}\n".encode("utf-8")
    meta_bytes = f"Metadata-Version: 2.1\nName: {dist_name}\nVersion: {version}\n".encode("utf-8")
    wheel_meta = b"Wheel-Version: 1.0\nGenerator: yscb-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    rec_lines: list[str] = []
    entries = (
        (f"{pkg_import_name}/__init__.py", init_bytes),
        (f"{pkg_import_name}-{version}.dist-info/METADATA", meta_bytes),
        (f"{pkg_import_name}-{version}.dist-info/WHEEL", wheel_meta),
    )
    for arc_name, payload in entries:
        b64_hash = base64.urlsafe_b64encode(hashlib.sha256(payload).digest()).rstrip(b"=").decode("ascii")
        rec_lines.append(f"{arc_name},sha256={b64_hash},{len(payload)}")
    rec_arc = f"{pkg_import_name}-{version}.dist-info/RECORD"
    rec_lines.append(f"{rec_arc},,")
    rec_bytes = ("\n".join(rec_lines) + "\n").encode("utf-8")
    with zipfile.ZipFile(whl_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc_name, payload in entries:
            zf.writestr(arc_name, payload)
        zf.writestr(rec_arc, rec_bytes)
    return whl_path


def _build_sdist_tar_gz(wheel_dir: Path, dist_name: str, version: str) -> Path:
    wheel_dir.mkdir(parents=True, exist_ok=True)
    tar_path = wheel_dir / f"{dist_name}-{version}.tar.gz"
    setup_src = (
        "from setuptools import setup\n"
        f"setup(name={dist_name!r}, version={version!r}, py_modules=['sdist_mod'])\n"
    ).encode("utf-8")
    pkg_info = f"Metadata-Version: 2.1\nName: {dist_name}\nVersion: {version}\n".encode("utf-8")
    mod_src = b"SDIST_ONLY = True\n"
    with tarfile.open(tar_path, "w:gz") as tf:
        for rel_name, raw_data in (
            ("setup.py", setup_src),
            ("PKG-INFO", pkg_info),
            ("sdist_mod.py", mod_src),
        ):
            ti = tarfile.TarInfo(name=f"{dist_name}-{version}/{rel_name}")
            ti.size = len(raw_data)
            tf.addfile(ti, io.BytesIO(raw_data))
    return tar_path


def _build_custom_zip_bytes(entries: tuple[tuple[zipfile.ZipInfo, bytes], ...]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for zinfo, payload in entries:
            zf.writestr(zinfo, payload, compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def _build_module_zip_bytes(
    mod_id: str,
    version: str,
    *,
    dependencies: Optional[dict[str, str]] = None,
    pip_dependencies: Optional[dict[str, str]] = None,
    venv_group: Optional[str] = None,
    config_defaults: Optional[dict[str, object]] = None,
    tmpl_files: Optional[dict[str, str]] = None,
    extra_files: Optional[dict[str, bytes]] = None,
) -> tuple[bytes, str]:
    manifest_doc: dict[str, object] = {
        "schema_version": 2,
        "id": mod_id,
        "version": version,
        "description": f"Module {mod_id} package {version}",
        "entry": "module_entry.py",
        "dependencies": dependencies or {},
        "pip_dependencies": pip_dependencies or {},
        "eager_warmup": False,
        "onboarding": [f"yscb {mod_id} status"],
        "release": {"type": "minor", "urgency": "recommended", "summary": f"Release {version}"},
    }
    if venv_group is not None:
        manifest_doc["venv_group"] = venv_group
    tmp_fd, tmp_raw = tempfile.mkstemp(suffix=".zip")
    os.close(tmp_fd)
    tmp_p = Path(tmp_raw)
    try:
        with zipfile.ZipFile(tmp_p, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(manifest_doc, indent=2) + "\n")
            zf.writestr("module_entry.py", f"MODULE_VERSION = {version!r}\n")
            zf.writestr("tasks.index.json", json.dumps({"schema_version": 2, "tasks": [], "subscriptions": []}) + "\n")
            zf.writestr(".yscbignore", "*.secret\n")
            if config_defaults is not None:
                props = {k: {"default": v} for k, v in config_defaults.items()}
                zf.writestr(
                    "config.schema.json",
                    json.dumps({"type": "object", "properties": props}, indent=2) + "\n",
                )
            if tmpl_files is not None:
                for rel_tmpl, content_str in tmpl_files.items():
                    zf.writestr(f"configurable/{rel_tmpl}", content_str)
            if extra_files is not None:
                for arc_rel, raw_b in extra_files.items():
                    zf.writestr(arc_rel, raw_b)
        raw_zip = tmp_p.read_bytes()
    finally:
        tmp_p.unlink(missing_ok=True)
    return (raw_zip, hashlib.sha256(raw_zip).hexdigest())


class _RepoHttpMirrorState:
    def __init__(self, static_routes: dict[str, bytes]) -> None:
        self.routes: dict[str, bytes] = dict(static_routes)
        self.redirects: dict[str, str] = {}
        self.oversized_route = "/oversized/9.9.9.zip"


def _start_test_http_mirror(state: _RepoHttpMirrorState) -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.close_connection = True
            if self.path == state.oversized_route:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.end_headers()
                chunk = b"X" * (1024 * 1024)
                try:
                    for _ in range(22):
                        self.wfile.write(chunk)
                except OSError:
                    return
                return
            redir_target = state.redirects.get(self.path)
            if redir_target is not None:
                self.send_response(302)
                self.send_header("Location", redir_target)
                self.end_headers()
                return
            payload = state.routes.get(self.path)
            if payload is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            _ = (self, format, args)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = int(srv.server_address[1])
    thr = threading.Thread(target=srv.serve_forever, name="test-pkg-http", daemon=True)
    thr.start()
    return (srv, thr, f"http://127.0.0.1:{port}")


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

    infilled_obj, added_paths = DeepInfiller.infill(
        {"workers": 8, "cache": {"max_mb": 512}},
        {"enabled": True, "workers": 2, "cache": {"max_mb": 64, "evict_policy": "lru"}},
    )
    check(
        infilled_obj == {"workers": 8, "enabled": True, "cache": {"max_mb": 512, "evict_policy": "lru"}}
        and set(added_paths) == {"enabled", "cache.evict_policy"},
        f"DeepInfiller failed to preserve user values or infill nested keys: {infilled_obj}, {added_paths}",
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

    ext_ro_file = cfg_ws / "external_readonly.txt"
    ext_ro_file.write_text("immutable", encoding="utf-8")
    orphan_sym_tmp = yscb_root.path / ".snapshots" / ".tmp_999999_deadbeef"
    os.chmod(ext_ro_file, stat.S_IREAD)
    try:
        ro_mode_before = stat.S_IMODE(os.lstat(ext_ro_file).st_mode)
        try:
            os.symlink(ext_ro_file, orphan_sym_tmp)
        except (OSError, NotImplementedError):
            pass

        pruned_ids = vault.prune()
        check(snap_forced_two.snapshot_id in pruned_ids, f"Expired >7d snapshot not pruned: {pruned_ids}")
        check(not os.path.lexists(orphan_sym_tmp), "Orphan .tmp_* symlink in .snapshots must be unlinked during prune")
        check(
            stat.S_IMODE(os.lstat(ext_ro_file).st_mode) == ro_mode_before,
            "SnapshotVault cleanup must never chmod through symlinks to external files",
        )
    finally:
        orphan_sym_tmp.unlink(missing_ok=True)
        os.chmod(ext_ro_file, stat.S_IWRITE | stat.S_IREAD)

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

    mod_sym_test = ModuleId("symcfg")
    check(store.get_module_dict(mod_sym_test) == {}, "Initial absent config must return empty dict")
    sym_local_dir = yscb_root.path / "config.local" / "symcfg"
    sym_local_dir.mkdir(parents=True, exist_ok=True)
    secret_outside = cfg_ws / "outside_secret.json"
    secret_outside.write_text('{"leaked": true}\n', encoding="utf-8")
    sym_target = sym_local_dir / "config.local.json"
    symlink_supported = True
    try:
        os.symlink(secret_outside, sym_target)
    except (OSError, NotImplementedError):
        symlink_supported = False
    if symlink_supported:
        expect_yscb_code(lambda: store.get_module_dict(mod_sym_test), ErrorCode.SECURITY_GATED)


def _verify_metadata_contributes_engine(suite_root: Path) -> None:
    ctb_ws = suite_root / "ctb_suite" / ".yscb"
    ctb_ws.mkdir(parents=True, exist_ok=True)
    yscb_hp = HostPath(ctb_ws)

    mod_core = ModuleId("core")
    mod_alpha = ModuleId("alpha")
    mod_beta = ModuleId("beta")
    mod_host = ModuleId("host-ext")

    transitive_bundle = compile_extension_points(
        mod_host,
        (
            ExtensionPointSpec(name="pt_int", payload_type=_build_int_group_point_type()),
            ExtensionPointSpec(name="pt_str", payload_type=_build_str_group_point_type()),
        ),
    )
    trans_defs = transitive_bundle.points_schema.get("$defs")
    check(
        isinstance(trans_defs, Mapping)
        and "_SharedGroupDto" in trans_defs
        and "pt_str__SharedGroupDto" in trans_defs,
        f"Transitive $defs collision across extension points was not isolated by fixed-point rename: {trans_defs}",
    )

    specs = (
        ExtensionPointSpec(
            name="plugins",
            payload_type=_ContribPluginPointDto,
            description="Plugin registry point",
            merge_strategy=MergeStrategy.MERGE,
            strict_fields=True,
        ),
        ExtensionPointSpec(
            name="locales",
            payload_type=_ContribLocaleEntryDto,
            description="Module locale pointers",
            merge_strategy=MergeStrategy.BUCKET_BY_DONOR,
            strict_fields=True,
        ),
    )
    bundle = compile_extension_points(mod_host, specs)
    check(isinstance(bundle, ContributesSchemaBundle) and bundle.target_module == mod_host)
    roundtrip_bundle = ContributesSchemaBundle.from_json(bundle.to_json())
    check(roundtrip_bundle.to_json() == bundle.to_json(), "ContributesSchemaBundle JSON round-trip drift")

    bundle_defs = bundle.points_schema.get("$defs")
    check(isinstance(bundle_defs, Mapping) and "_ContribRouteRuleDto" in bundle_defs)
    if isinstance(bundle_defs, Mapping):
        nested_def = bundle_defs["_ContribRouteRuleDto"]
        nested_props = nested_def.get("properties") if isinstance(nested_def, Mapping) else None
        nested_banner = nested_props.get("banner") if isinstance(nested_props, Mapping) else None
        check(
            isinstance(nested_banner, Mapping) and "x-yscb-merge" not in nested_banner,
            f"Nested $defs dataclass field 'banner' must not inherit root ContribField metadata: {nested_banner}",
        )

    host_schema_file = ctb_ws / ".modules" / "host-ext" / "contributes" / "_schema.json"
    host_schema_file.parent.mkdir(parents=True, exist_ok=True)
    host_schema_file.write_text(json.dumps(bundle.to_json(), indent=2) + "\n", encoding="utf-8")

    alpha_contrib = {
        "plugins": {
            "routes": {"search": {"prefix": "/search", "priority": 10}, "shared~1key": {"prefix": "/s1"}},
            "hooks": ["init", "index"],
            "banner": "from_alpha",
            "flags": {"fast": True, "debug": False},
            "bounds": [10, 20],
            "actions": [{"id": "act.open", "label": "Open"}],
        },
        "locales": {"definition": "locales/def.json", "zh": "locales/zh.json", "en": "locales/en.json"},
    }
    beta_contrib = {
        "plugins": {
            "routes": {"lint": {"prefix": "/lint", "priority": 20}},
            "hooks": ["index", "verify"],
            "banner": "from_beta",
            "flags": {"debug": True},
            "bounds": [30, 40],
            "actions": [{"id": "act.lint", "label": "Lint"}],
        },
        "locales": {"definition": "locales/def.json", "zh": "locales/zh.json"},
    }
    proj_override = {
        "plugins": {
            "routes": {"search": {"prefix": "/search_v2", "priority": 99}},
            "hooks": ["project_post"],
        }
    }

    for donor_name, payload in (("alpha", alpha_contrib), ("beta", beta_contrib)):
        c_file = ctb_ws / ".modules" / donor_name / "contributes" / "host-ext.json"
        c_file.parent.mkdir(parents=True, exist_ok=True)
        c_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    proj_c_dir = ctb_ws / "config" / "host-ext"
    proj_c_dir.mkdir(parents=True, exist_ok=True)
    (proj_c_dir / "contribute.json").write_text(json.dumps(proj_override, indent=2) + "\n", encoding="utf-8")
    (proj_c_dir / "contribute.local.json").write_text('{"plugins": {"banner": "forbidden_local"}}\n', encoding="utf-8")

    manifests = (
        ModuleManifest(id=mod_core, version=SemVer4.parse("2.0.0"), description="core"),
        ModuleManifest(
            id=mod_beta,
            version=SemVer4.parse("2.0.0"),
            description="beta depends on alpha",
            dependencies={mod_alpha: VersionConstraint.parse(">=2.0.0")},
        ),
        ModuleManifest(id=mod_alpha, version=SemVer4.parse("2.0.0"), description="alpha"),
        ModuleManifest(id=mod_host, version=SemVer4.parse("2.0.0"), description="host"),
    )

    agg_live = ContributesAggregator(yscb_root=yscb_hp, manifests=manifests, live_specs={mod_host: specs})
    agg_disk = ContributesAggregator(yscb_root=yscb_hp, manifests=manifests)

    res_live = agg_live.aggregate(mod_host, strict=False)
    res_disk = agg_disk.aggregate(mod_host, strict=False)
    check(isinstance(res_live, AggregatedContributes))
    check(res_live.raw_merged == res_disk.raw_merged, "Tier 1 _schema.json aggregation must match live_specs 1:1")
    check(
        not (ctb_ws / ".cache").exists(),
        "ContributesAggregator must be pure in-memory with zero .cache/ disk writes",
    )
    check(
        any("contribute.local.json" in w.source_label or "contribute.local.json" in w.message for w in res_live.warnings),
        f"contribute.local.json must emit a warning and be ignored: {res_live.warnings}",
    )

    single_point_specs = (
        ExtensionPointSpec(
            name="locales",
            payload_type=_ContribLocaleEntryDto,
            description="Only locales point after reload",
            merge_strategy=MergeStrategy.BUCKET_BY_DONOR,
            strict_fields=True,
        ),
    )
    host_schema_file.write_text(
        json.dumps(compile_extension_points(mod_host, single_point_specs).to_json(), indent=2) + "\n",
        encoding="utf-8",
    )
    agg_disk.reload(manifests=manifests)
    reloaded_bundle = agg_disk.get_schema_bundle(mod_host)
    reloaded_props = reloaded_bundle.points_schema.get("properties") if reloaded_bundle is not None else None
    check(
        isinstance(reloaded_props, Mapping) and "locales" in reloaded_props and "plugins" not in reloaded_props,
        f"ContributesAggregator.reload failed to invalidate cached disk schema bundle: {reloaded_props}",
    )
    host_schema_file.write_text(json.dumps(bundle.to_json(), indent=2) + "\n", encoding="utf-8")
    agg_disk.reload(manifests=manifests)

    decoded_plugins = res_live.decode_point("plugins", _ContribPluginPointDto)
    check(decoded_plugins.banner == "from_beta", f"Topological order alpha -> beta failed: {decoded_plugins.banner}")
    check(
        decoded_plugins.bounds == (30, 40),
        f"Optional fixed-length tuple bounds must replace rather than concatenate: {decoded_plugins.bounds}",
    )
    check(
        decoded_plugins.hooks == ("init", "index", "verify", "project_post"),
        f"EXTEND dedupe hooks mismatch: {decoded_plugins.hooks}",
    )
    check(decoded_plugins.flags == {"fast": True, "debug": True}, f"MERGE flags mismatch: {decoded_plugins.flags}")
    check(
        decoded_plugins.routes["search"].prefix == "/search_v2" and decoded_plugins.routes["search"].priority == 99,
        "Project contribute.json must be allowed to override UNIQUE key",
    )

    dup_nested_unique_report = agg_live.validate_donor_file(
        "module:alpha/contributes/host-ext.json",
        mod_host,
        {"plugins": {"actions": [{"id": "dup.act"}, {"id": "dup.act"}]}},
        strict=True,
    )
    check(
        not dup_nested_unique_report.ok and len(dup_nested_unique_report.errors) >= 1,
        f"Nested UNIQUE array duplicate inside single donor must be rejected: {dup_nested_unique_report}",
    )

    donor_locales = res_live.decode_donor_bucket("locales", _ContribLocaleEntryDto)
    check(set(donor_locales.keys()) == {"alpha", "beta"}, f"BUCKET_BY_DONOR keys mismatch: {donor_locales}")
    raw_str_dump = json.dumps(DataclassCodec.encode(res_live.raw_merged))
    check(
        "__provider__" not in raw_str_dump and "__modules__" not in raw_str_dump,
        "Zero magic keys allowed in raw_merged payload",
    )

    prov: ProvenanceGraph = res_live.provenance
    search_entry = prov.origin_for("/plugins/routes/search")
    escaped_entry = prov.origin_for("/plugins/routes/shared~01key")
    check(
        isinstance(search_entry, ProvenanceEntry)
        and search_entry.contributors == ("alpha", "project")
        and search_entry.final_owner == "project",
        f"Provenance chain mismatch on /plugins/routes/search: {search_entry}",
    )
    check(
        escaped_entry is not None and escaped_entry.final_owner == "alpha",
        f"RFC 6901 ~0/~1 escaped pointer provenance missing: {escaped_entry}",
    )
    check("/plugins/routes/lint" in prov.pointers_by_donor("beta"))

    typo_report: ValidationReport = agg_live.validate_donor_file(
        "module:beta/contributes/host-ext.json",
        mod_host,
        {"plugnis": {}},
        strict=True,
    )
    check(
        (not typo_report.ok)
        and len(typo_report.errors) >= 1
        and typo_report.errors[0].suggestion is not None
        and "plugins" in (typo_report.errors[0].suggestion or ""),
        f"Expected 'Did you mean' suggestion for typo point: {typo_report.issues}",
    )

    beta_dup_unique = dict(beta_contrib)
    beta_dup_unique["plugins"] = {
        "routes": {"search": {"prefix": "/collision", "priority": 50}},
    }
    (ctb_ws / ".modules" / "beta" / "contributes" / "host-ext.json").write_text(
        json.dumps(beta_dup_unique), encoding="utf-8"
    )
    expect_yscb_code(lambda: agg_live.aggregate(mod_host, strict=True), ErrorCode.CONTRIBUTES_INVALID)

    alpha_mod_root = HostPath(ctb_ws / ".modules" / "alpha")
    loc_dir = alpha_mod_root.path / "locales"
    loc_dir.mkdir(parents=True, exist_ok=True)
    (loc_dir / "def.json").write_text(
        json.dumps({"greet.msg": "Greeting with {user}", "plain.msg": "Static text"}),
        encoding="utf-8",
    )
    (loc_dir / "zh.json").write_text(
        json.dumps({"greet.msg": "你好 {user} {{literal}}", "plain.msg": "靜態文字"}),
        encoding="utf-8",
    )
    (loc_dir / "en.json").write_text(
        json.dumps({"greet.msg": "Hello {wrong_param}", "orphan.key": "extra"}),
        encoding="utf-8",
    )
    ok_loc_issues = validate_locale_bundle(
        mod_alpha,
        alpha_mod_root,
        {"definition": "locales/def.json", "zh": "locales/zh.json"},
    )
    check(not ok_loc_issues, f"Valid zh locale bundle reported unexpected issues: {ok_loc_issues}")

    bad_loc_issues = validate_locale_bundle(
        mod_alpha,
        alpha_mod_root,
        {"definition": "locales/def.json", "en": "locales/en.json", "escape": "../outside.json"},
    )
    check(
        len(bad_loc_issues) >= 3
        and all(isinstance(i, ValidationIssue) and i.severity == ValidationSeverity.ERROR for i in bad_loc_issues),
        f"Expected traversal, orphan key, and placeholder mismatch errors: {bad_loc_issues}",
    )

    check(
        not isinstance(bundle.points_schema, dict) and not isinstance(res_live.raw_merged, dict),
        "ContributesSchemaBundle.points_schema and AggregatedContributes.raw_merged must be immutable MappingProxyType",
    )

    @dataclass(frozen=True, slots=True)
    class _LocalClosurePointDto:
        opt_tags: Optional[
            Annotated[
                tuple[str, ...],
                ContribField(merge=MergeStrategy.EXTEND, description="Closure tags", dedupe=False),
            ]
        ] = None

    closure_bundle = compile_extension_points(
        mod_host,
        (ExtensionPointSpec(name="closure_pt", payload_type=_LocalClosurePointDto),),
    )
    closure_props = closure_bundle.points_schema["properties"]
    check(
        isinstance(closure_props, Mapping)
        and "closure_pt" in closure_props
        and '"x-yscb-dedupe": false' in json.dumps(closure_bundle.to_json()),
        "Closure @dataclass with Optional[Annotated[..., ContribField]] failed to preserve field merge metadata",
    )

    nested_inner_cls = make_dataclass(
        "_NestedReplaceInnerDto",
        [("req_x", int), ("req_y", int)],
        frozen=True,
        slots=True,
    )
    nested_outer_cls = make_dataclass(
        "_NestedReplaceOuterDto",
        [
            ("inner", nested_inner_cls),
            (
                "opt_sub",
                Optional[
                    Annotated[
                        nested_inner_cls,
                        ContribField(merge=MergeStrategy.REPLACE, description="Optional replace sub"),
                    ]
                ],
                None,
            ),
        ],
        frozen=True,
        slots=True,
    )

    rep_ws = suite_root / "ctb_suite" / "replace_strict_ws"
    rep_host = ModuleId("rep-host")
    rep_donor = ModuleId("rep-donor")
    (rep_ws / ".modules" / "rep-donor" / "contributes").mkdir(parents=True, exist_ok=True)
    (rep_ws / "config" / "rep-host").mkdir(parents=True, exist_ok=True)
    (rep_ws / ".modules" / "rep-donor" / "contributes" / "rep-host.json").write_text(
        json.dumps(
            {
                "rep_pt": {"inner": {"req_x": 1, "req_y": 2}},
                "merge_pt": {"inner": {"req_x": 1, "req_y": 2}, "opt_sub": {"req_x": 3, "req_y": 4}},
            }
        ),
        encoding="utf-8",
    )
    (rep_ws / "config" / "rep-host" / "contribute.json").write_text(
        json.dumps(
            {
                "rep_pt": {"inner": {"req_x": 99}},
                "merge_pt": {"opt_sub": {"req_x": 77}},
            }
        ),
        encoding="utf-8",
    )
    rep_agg = ContributesAggregator(
        yscb_root=HostPath(rep_ws),
        manifests=(
            ModuleManifest(id=rep_host, version=SemVer4.parse("2.0.0.0"), description="rep host"),
            ModuleManifest(id=rep_donor, version=SemVer4.parse("2.0.0.0"), description="rep donor"),
        ),
        live_specs={
            rep_host: (
                ExtensionPointSpec(
                    name="rep_pt",
                    payload_type=nested_outer_cls,
                    merge_strategy=MergeStrategy.REPLACE,
                ),
                ExtensionPointSpec(
                    name="merge_pt",
                    payload_type=nested_outer_cls,
                    merge_strategy=MergeStrategy.MERGE,
                ),
            )
        },
    )
    rep_reports: tuple[ValidationReport, ...] = rep_agg.validate_all(strict=True)
    rep_host_reports = [r for r in rep_reports if r.target_module == rep_host]
    check(
        len(rep_host_reports) == 1
        and (not rep_host_reports[0].ok)
        and len(rep_host_reports[0].errors) >= 2,
        f"Project override missing required child fields under REPLACE must fail validate_all: {rep_reports}",
    )

    branch_a_cls = make_dataclass("_BranchAlphaDto", [("only_a", int)], frozen=True, slots=True)
    branch_b_cls = make_dataclass(
        "_BranchBetaDto",
        [
            ("only_b", str),
            (
                "uniq_routes",
                Annotated[
                    Mapping[str, str],
                    ContribField(merge=MergeStrategy.UNIQUE, description="Unique routes in branch B"),
                ],
                field(default_factory=dict),
            ),
        ],
        frozen=True,
        slots=True,
    )
    multi_union_cls = make_dataclass(
        "_MultiUnionRootDto",
        [
            ("pair_or_label", Union[str, tuple[int, int]], "none"),
            ("disjoint", Union[branch_a_cls, branch_b_cls], field(default_factory=lambda: branch_a_cls(only_a=0))),
            (
                "opt_vo_union",
                Optional[
                    Annotated[
                        Union[ModuleId, int],
                        ContribField(merge=MergeStrategy.REPLACE, description="Optional VO union"),
                    ]
                ],
                None,
            ),
        ],
        frozen=True,
        slots=True,
    )
    mu_ws = suite_root / "ctb_suite" / "multi_union_ws"
    mu_host = ModuleId("mu-host")
    mu_d1 = ModuleId("mu-d1")
    mu_d2 = ModuleId("mu-d2")
    (mu_ws / ".modules" / "mu-d1" / "contributes").mkdir(parents=True, exist_ok=True)
    (mu_ws / ".modules" / "mu-d2" / "contributes").mkdir(parents=True, exist_ok=True)
    (mu_ws / ".modules" / "mu-d1" / "contributes" / "mu-host.json").write_text(
        json.dumps(
            {
                "mu_pt": {
                    "pair_or_label": [10, 20],
                    "disjoint": {"only_a": 7},
                    "opt_vo_union": "valid-mod",
                }
            }
        ),
        encoding="utf-8",
    )
    (mu_ws / ".modules" / "mu-d2" / "contributes" / "mu-host.json").write_text(
        json.dumps(
            {
                "mu_pt": {
                    "pair_or_label": [30, 40],
                    "disjoint": {"only_b": "switched", "uniq_routes": {"home": "/h"}},
                }
            }
        ),
        encoding="utf-8",
    )
    mu_agg = ContributesAggregator(
        yscb_root=HostPath(mu_ws),
        manifests=(
            ModuleManifest(id=mu_host, version=SemVer4.parse("2.0.0.0"), description="mu host"),
            ModuleManifest(id=mu_d1, version=SemVer4.parse("2.0.0.0"), description="mu d1"),
            ModuleManifest(id=mu_d2, version=SemVer4.parse("2.0.0.0"), description="mu d2"),
        ),
        live_specs={mu_host: (ExtensionPointSpec(name="mu_pt", payload_type=multi_union_cls),)},
    )
    mu_res = mu_agg.aggregate(mu_host, strict=True)
    mu_decoded = mu_res.decode_point("mu_pt", multi_union_cls)
    check(
        mu_decoded is not None
        and mu_decoded.pair_or_label == (30, 40)
        and isinstance(mu_decoded.disjoint, branch_b_cls)
        and mu_decoded.disjoint.only_b == "switched",
        f"Multi-branch Union failed fixed-tuple replacement or disjoint branch switch: {mu_decoded}",
    )
    bad_vo_rep = mu_agg.validate_donor_file(
        "module:mu-d2/contributes/mu-host.json",
        mu_host,
        {"mu_pt": {"opt_vo_union": "INVALID UPPERCASE MODULE ID"}},
        strict=True,
    )
    check(
        not bad_vo_rep.ok,
        f"Optional[Annotated[Union[ModuleId, int], ContribField]] failed to enforce ModuleId VO validation: {bad_vo_rep}",
    )
    (mu_ws / ".modules" / "mu-d1" / "contributes" / "mu-host.json").write_text(
        json.dumps({"mu_pt": {"disjoint": {"only_b": "first", "uniq_routes": {"home": "/1"}}}}),
        encoding="utf-8",
    )
    mu_agg.reload()
    expect_yscb_code(lambda: mu_agg.aggregate(mu_host, strict=True), ErrorCode.CONTRIBUTES_INVALID)


def _verify_packaging_env_pool_probe_and_gc(suite_root: Path) -> None:
    env_ws = suite_root / "env_suite"
    yscb_hp = HostPath(env_ws / ".yscb")
    cache_hp = HostPath(env_ws / ".yscb" / ".cache")
    wheels_hp = HostPath(env_ws / "wheels")
    yscb_hp.path.mkdir(parents=True, exist_ok=True)
    cache_hp.path.mkdir(parents=True, exist_ok=True)

    _build_pure_wheel(wheels_hp.path, "alpha-wheel-lib", "alpha_wheel_lib", "1.2.0", 120)
    _build_pure_wheel(wheels_hp.path, "alpha-wheel-lib", "alpha_wheel_lib", "1.3.0", 130)

    pool = ImmutableVenvPool(yscb_root=yscb_hp, cache_dir=cache_hp)
    spec_a = ImmutableVenvPool.compute_env_spec("code_intel", {"Alpha_Wheel.Lib": ">=1.0.0"})
    spec_b = ImmutableVenvPool.compute_env_spec("code_intel", {"alpha-wheel-lib": ">=1.0.0"})
    check(spec_a == spec_b and spec_a.env_hash == spec_b.env_hash, "PEP 503 normalization hash mismatch")
    assert_raises_val_error(lambda: ImmutableVenvPool.compute_env_spec("empty_grp", {}))
    assert_raises_val_error(lambda: ImmutableVenvPool.compute_env_spec(".hidden_grp", {"alpha-wheel-lib": ">=1.0.0"}))
    for bad_direct_spec in (
        "https://evil.example/pkg-1.0-py3-none-any.whl",
        "pkg@https://evil.example/pkg.whl",
        "./local_pkg.tar.gz",
        "bad/pkg>=1.0.0",
    ):
        assert_raises_val_error(
            lambda s=bad_direct_spec: EnvSpec(
                group="direct_guard",
                py_tag=spec_a.py_tag,
                platform_tag=spec_a.platform_tag,
                pip_specs=(s,),
                env_hash=spec_a.env_hash,
            )
        )
    mf_mod_prefix = ModuleManifest(
        id=ModuleId("mod_ast"),
        version=SemVer4.parse("2.0.0"),
        description="mod prefix default fallback",
        pip_dependencies={"alpha-wheel-lib": ">=1.2.0"},
    )
    mf_plain_ast = ModuleManifest(
        id=ModuleId("ast"),
        version=SemVer4.parse("2.0.0"),
        description="plain ast default fallback",
        pip_dependencies={"alpha-wheel-lib": ">=1.2.0"},
    )
    mf_shared_ast_grp = ModuleManifest(
        id=ModuleId("helper"),
        version=SemVer4.parse("2.0.0"),
        description="explicit shared group named ast",
        pip_dependencies={"beta-wheel-lib": "==2.0.0"},
        venv_group="ast",
    )
    mod_prefix_specs = ImmutableVenvPool.resolve_group_specs((mf_mod_prefix, mf_plain_ast, mf_shared_ast_grp))
    check(
        mod_prefix_specs[ModuleId("mod_ast")].group == "mod_mod_ast"
        and mod_prefix_specs[ModuleId("ast")].group == "mod_ast"
        and mod_prefix_specs[ModuleId("helper")].group == "ast"
        and mod_prefix_specs[ModuleId("ast")].pip_specs == ("alpha-wheel-lib>=1.2.0",)
        and mod_prefix_specs[ModuleId("helper")].pip_specs == ("beta-wheel-lib==2.0.0",),
        f"Expected injective mod_<id> isolation between single modules and explicit venv_group: {mod_prefix_specs}",
    )

    mf_zero = ModuleManifest(id=ModuleId("dev"), version=SemVer4.parse("2.0.0"), description="tier0")
    mf_one = ModuleManifest(
        id=ModuleId("ast"),
        version=SemVer4.parse("2.0.0"),
        description="tier1 a",
        pip_dependencies={"alpha-wheel-lib": ">=1.2.0"},
        venv_group="code_intel",
    )
    mf_two = ModuleManifest(
        id=ModuleId("kdb"),
        version=SemVer4.parse("2.0.0"),
        description="tier1 b",
        pip_dependencies={"Alpha.Wheel_Lib": "<1.3.0"},
        venv_group="code_intel",
    )
    group_map = ImmutableVenvPool.resolve_group_specs((mf_zero, mf_one, mf_two))
    check(ModuleId("dev") not in group_map, "Tier 0 module must not resolve an EnvSpec")
    colocated_spec = group_map[ModuleId("ast")]
    check(
        group_map[ModuleId("kdb")] == colocated_spec
        and colocated_spec.pip_specs == ("alpha-wheel-lib<1.3.0,>=1.2.0",),
        f"Co-located venv_group conjunction failed: {colocated_spec}",
    )

    pre_cancel = CancellationToken()
    pre_cancel.cancel(reason="abort_venv")
    caught_cancel = False
    try:
        _ = pool.ensure_env(colocated_spec, offline=True, wheel_cache_dir=wheels_hp, cancel_token=pre_cancel)
    except TaskCancelledException:
        caught_cancel = True
    check(caught_cancel and not pool.is_env_ready(colocated_spec), "Cancelled ensure_env must not leave ready env")

    missing_spec = ImmutableVenvPool.compute_env_spec("missing_pkg", {"nonexistent-wheel-xyz": "==9.9.9"})
    expect_yscb_code(
        lambda: pool.ensure_env(missing_spec, offline=True, wheel_cache_dir=wheels_hp),
        ErrorCode.ENV_BUILD_FAILED,
    )

    build_v1 = pool.ensure_env(colocated_spec, offline=True, wheel_cache_dir=wheels_hp)
    check(isinstance(build_v1, EnvBuildResult) and (not build_v1.reused) and pool.is_env_ready(colocated_spec))
    build_v1_reuse = pool.ensure_env(colocated_spec, offline=True, wheel_cache_dir=wheels_hp)
    check(build_v1_reuse.reused and build_v1_reuse.env_dir == build_v1.env_dir)

    probe = EnvHealthProbe(pool)
    quick_ok: EnvHealthReport = probe.check_quick(colocated_spec)
    check(quick_ok.quick_ok and not quick_ok.issues, f"Healthy env failed check_quick: {quick_ok}")
    deep_ok = probe.check_deep(colocated_spec, import_modules=("alpha_wheel_lib",))
    check(deep_ok.quick_ok and deep_ok.deep_import_ok is True, f"Healthy env failed check_deep: {deep_ok}")

    meta_file = build_v1.env_dir.path / ".yscb_env_meta.json"
    meta_doc = json.loads(meta_file.read_text(encoding="utf-8"))
    orig_plat = meta_doc["platform_tag"]
    meta_doc["platform_tag"] = "mismatched_platform_arch"
    meta_file.write_text(json.dumps(meta_doc), encoding="utf-8")
    check(
        not pool.is_env_ready(colocated_spec) and not probe.check_quick(colocated_spec).quick_ok,
        "Mismatched platform_tag in .yscb_env_meta.json must fail quick probe",
    )
    meta_doc["platform_tag"] = orig_plat
    meta_doc["complete"] = False
    meta_file.write_text(json.dumps(meta_doc), encoding="utf-8")
    check(not pool.is_env_ready(colocated_spec) and not probe.check_quick(colocated_spec).quick_ok)

    repaired = probe.repair(colocated_spec, offline=True, wheel_cache_dir=wheels_hp)
    check((not repaired.reused) and pool.is_env_ready(colocated_spec), "EnvHealthProbe.repair failed to rebuild env")

    upgraded_spec = ImmutableVenvPool.compute_env_spec("code_intel", {"alpha-wheel-lib": ">=1.3.0"})
    build_v2 = pool.ensure_env(upgraded_spec, offline=True, wheel_cache_dir=wheels_hp)
    check(build_v2.env_dir != build_v1.env_dir and pool.is_env_ready(upgraded_spec))

    dead_staging = yscb_hp.path / ".venv" / f".staging_{upgraded_spec.dirname}_999999_1"
    dead_staging.mkdir(parents=True, exist_ok=True)
    (dead_staging / "partial.txt").write_text("dead", encoding="utf-8")
    orphan_gc_dir = yscb_hp.path / ".venv" / f".staging_gc_orphan_1_{upgraded_spec.dirname}"
    orphan_gc_dir.mkdir(parents=True, exist_ok=True)
    (orphan_gc_dir / "leftover.txt").write_text("orphan", encoding="utf-8")

    gc_keep = EnvGarbageCollector(pool, policy=EnvGcPolicy(grace_days=7.0, keep_inactive_per_group=1))
    gc_res_1: EnvGcResult = gc_keep.collect((upgraded_spec,), force_all=False)
    check(
        HostPath(dead_staging) in gc_res_1.cleaned_staging_dirs
        and HostPath(orphan_gc_dir) in gc_res_1.cleaned_staging_dirs
        and not dead_staging.exists()
        and not orphan_gc_dir.exists(),
        f"Dead-PID .staging_* or .staging_gc_orphan_* directory was not cleaned: {gc_res_1}",
    )
    check(
        build_v1.env_dir in gc_res_1.retained_rollback_dirs and build_v1.env_dir.path.is_dir(),
        f"Recent rollback environment must be retained within 7-day grace window: {gc_res_1}",
    )

    live_staging = yscb_hp.path / ".venv" / f".staging_{upgraded_spec.dirname}_{os.getpid()}_77"
    live_staging.mkdir(parents=True, exist_ok=True)
    (live_staging / "active_build.txt").write_text("building", encoding="utf-8")
    try:
        gc_live_pid = gc_keep.collect((upgraded_spec,), force_all=False)
        check(
            live_staging.is_dir() and HostPath(live_staging) not in gc_live_pid.cleaned_staging_dirs,
            "EnvGarbageCollector must never delete .staging_* owned by a live PID",
        )
    finally:
        shutil.rmtree(live_staging, ignore_errors=True)

    contended_lock = FileLock(
        cache_hp.join("locks", f"env_{colocated_spec.env_hash.short(16)}.lock"),
        allow_transitions=False,
    )
    contended_lock.acquire(shared=False, blocking=False)
    try:
        gc_locked = gc_keep.collect((upgraded_spec,), force_all=True)
        check(
            build_v1.env_dir in gc_locked.skipped_locked_dirs and build_v1.env_dir.path.is_dir(),
            f"Locked environment must be placed in skipped_locked_dirs without failing GC: {gc_locked}",
        )
    finally:
        contended_lock.release()

    future_touch_meta = build_v1.env_dir.path / ".yscb_env_meta.json"
    future_doc = json.loads(future_touch_meta.read_text(encoding="utf-8"))
    future_doc["last_used_epoch_sec"] = time.time() + 120.0
    future_touch_meta.write_text(json.dumps(future_doc), encoding="utf-8")
    gc_fresh_touch = gc_keep.collect((upgraded_spec,), force_all=True)
    check(
        build_v1.env_dir.path.is_dir() and build_v1.env_dir not in gc_fresh_touch.removed_dirs,
        f"Environment touched concurrently after GC scan start must not be deleted even under force_all: {gc_fresh_touch}",
    )

    nometa_spec = ImmutableVenvPool.compute_env_spec("nometa_grp", {"alpha-wheel-lib": "==1.2.0"})
    nometa_dir = pool.get_env_dir(nometa_spec)
    nometa_dir.path.mkdir(parents=True, exist_ok=True)
    (nometa_dir.path / "marker.txt").write_text("inflight", encoding="utf-8")
    nometa_lock = FileLock(
        cache_hp.join("locks", f"env_{nometa_spec.env_hash.short(16)}.lock"),
        allow_transitions=False,
    )
    nometa_lock.acquire(shared=False, blocking=False)
    try:
        gc_nometa = gc_keep.collect((upgraded_spec,), force_all=False)
        check(
            nometa_dir in gc_nometa.skipped_locked_dirs and nometa_dir.path.is_dir(),
            f"Locked env missing .yscb_env_meta.json must still respect hash lock: {gc_nometa}",
        )
    finally:
        nometa_lock.release()
        shutil.rmtree(nometa_dir.path, ignore_errors=True)

    v1_meta_file = build_v1.env_dir.path / ".yscb_env_meta.json"
    v1_meta_doc = json.loads(v1_meta_file.read_text(encoding="utf-8"))
    v1_meta_doc["last_used_epoch_sec"] = time.time() - (9.0 * 86400.0)
    v1_meta_file.write_text(json.dumps(v1_meta_doc), encoding="utf-8")
    gc_expired = gc_keep.collect((upgraded_spec,), force_all=False)
    check(
        build_v1.env_dir in gc_expired.removed_dirs
        and not build_v1.env_dir.path.exists()
        and build_v2.env_dir.path.is_dir(),
        f"Expired (>7d) inactive environment must be evicted automatically: {gc_expired}",
    )

    _build_sdist_tar_gz(wheels_hp.path, "sdist-only-pkg", "1.0.0")
    sdist_spec = ImmutableVenvPool.compute_env_spec("sdist_grp", {"sdist-only-pkg": "==1.0.0"})
    expect_yscb_code(
        lambda: pool.ensure_env(sdist_spec, offline=True, wheel_cache_dir=wheels_hp),
        ErrorCode.ENV_BUILD_FAILED,
    )

    for idx_w in range(6):
        _build_pure_wheel(wheels_hp.path, f"cancel-pkg-{idx_w}", f"cancel_pkg_{idx_w}", "1.0.0", idx_w)
    mid_cancel_spec = ImmutableVenvPool.compute_env_spec(
        "mid_cancel_grp",
        {f"cancel-pkg-{idx_w}": "==1.0.0" for idx_w in range(6)},
    )
    mid_token = CancellationToken()
    mid_errors: list[BaseException] = []

    def _cancel_worker() -> None:
        try:
            _ = pool.ensure_env(
                mid_cancel_spec,
                offline=True,
                wheel_cache_dir=wheels_hp,
                cancel_token=mid_token,
            )
        except BaseException as exc:
            mid_errors.append(exc)

    cancel_thr = threading.Thread(target=_cancel_worker, name="test-mid-cancel", daemon=True)
    cancel_thr.start()
    deadline_cancel = time.monotonic() + 5.0
    while time.monotonic() < deadline_cancel:
        if list((yscb_hp.path / ".venv").glob(".staging_mid_cancel_grp*")):
            mid_token.cancel(reason="mid_flight_abort")
            break
        if not cancel_thr.is_alive():
            break
        time.sleep(0.005)
    else:
        mid_token.cancel(reason="mid_flight_abort_fallback")
    cancel_thr.join(timeout=10.0)
    check(not cancel_thr.is_alive(), "Cancellation worker thread did not terminate within timeout")
    if mid_errors:
        check(
            len(mid_errors) == 1
            and isinstance(mid_errors[0], TaskCancelledException)
            and not pool.is_env_ready(mid_cancel_spec),
            f"Mid-flight cancel must raise TaskCancelledException and leave no ready env: {mid_errors}",
        )
    else:
        check(
            pool.is_env_ready(mid_cancel_spec),
            "Completed ensure_env prior to cancel signal must leave a ready environment",
        )
    check(
        not list((yscb_hp.path / ".venv").glob(".staging_mid_cancel_grp*")),
        "Mid-flight cancelled ensure_env must clean up all .staging_* directories",
    )

    conc_spec = ImmutableVenvPool.compute_env_spec("conc_grp", {"alpha-wheel-lib": "==1.3.0"})
    barrier = threading.Barrier(4)
    conc_results: list[EnvBuildResult] = []
    conc_errs: list[BaseException] = []
    conc_lock = threading.Lock()

    def _conc_worker() -> None:
        try:
            barrier.wait(timeout=5.0)
            res = pool.ensure_env(conc_spec, offline=True, wheel_cache_dir=wheels_hp)
            with conc_lock:
                conc_results.append(res)
        except BaseException as exc:
            with conc_lock:
                conc_errs.append(exc)

    conc_threads = [threading.Thread(target=_conc_worker, daemon=True) for _ in range(4)]
    for t in conc_threads:
        t.start()
    for t in conc_threads:
        t.join(timeout=30.0)
    check(all(not t.is_alive() for t in conc_threads), "Concurrent ensure_env threads did not finish cleanly")
    check(
        not conc_errs
        and len(conc_results) == 4
        and len({r.env_dir for r in conc_results}) == 1
        and sum(1 for r in conc_results if r.reused) >= 3,
        f"Concurrent ensure_env FileLock double-check reuse failed: results={conc_results}, errs={conc_errs}",
    )


def _build_sanitized_subprocess_env() -> dict[str, str]:
    core_src_root = str(CORE_SRC_ROOT)
    core_v2_root = str(CORE_V2_ROOT)
    blocked_exact = {"YSCB_OFFLINE", "YSCB_NO_UPDATE_CHECK", "YSCB_TEST_SANDBOX", "_YSCB_TEST_SANDBOX", TEST_SANDBOX_ENV_KEY}
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k not in blocked_exact and not k.upper().endswith("_PROXY")
    }
    existing_py = clean_env.get("PYTHONPATH", "")
    prefix_paths = os.pathsep.join((core_src_root, core_v2_root))
    clean_env["PYTHONPATH"] = f"{prefix_paths}{os.pathsep}{existing_py}" if existing_py else prefix_paths
    return clean_env


def _run_clean_env_update_checker_checks(
    host_dir: HostPath,
    yscb_root: HostPath,
    ins_ws: Path,
    base_url: str,
    remote_yscb_lf: bytes,
    can_make_sym: bool,
) -> None:
    (host_dir.path / "yscb.py").write_bytes(remote_yscb_lf.replace(b"\n", b"\r\n"))
    child_script = r"""
import os
from pathlib import Path
import sys

from core.foundation import HostPath, ModuleId, SemVer4
from core.metadata.config import ConfigStore, ReleaseUrgency
from core.packaging.installer import ProviderClient, UpdateChecker

host_dir = HostPath(Path(sys.argv[1]))
yscb_root = HostPath(Path(sys.argv[2]))
ins_ws = Path(sys.argv[3])
base_url = sys.argv[4]
can_make_sym = sys.argv[5] == "1"

cfg_store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
prov_online = ProviderClient(yscb_root=yscb_root, default_provider=base_url, offline=False)
checker = UpdateChecker(
    host_dir=host_dir,
    yscb_root=yscb_root,
    config_store=cfg_store,
    provider=prov_online,
    self_update_url=f"{base_url}/yscb.py",
)
upd_first = checker.check_if_due(force=False, offline=False)
alpha_cand = next((c for c in upd_first.candidates if c.module_id == ModuleId("alpha")), None)
if not (
    alpha_cand is not None
    and alpha_cand.latest_version == SemVer4.parse("2.1.0")
    and alpha_cand.max_urgency == ReleaseUrgency.CRITICAL
    and any("2.0.5" in s for s in alpha_cand.summaries)
    and upd_first.yscb_host_drift is False
):
    raise SystemExit(f"UpdateChecker initial check failed: {upd_first!r}")

upd_throttled = checker.check_if_due(force=False, offline=False)
if upd_throttled.throttled is not True:
    raise SystemExit(f"Expected throttled second check, got {upd_throttled!r}")

(host_dir.path / "yscb.py").write_bytes(b"#!/usr/bin/env python3\n# outdated launcher\n")
upd_drift = checker.check_if_due(force=True, offline=False)
if upd_drift.yscb_host_drift is not True:
    raise SystemExit(f"Expected host drift detection, got {upd_drift!r}")

if can_make_sym:
    ext_script = ins_ws / "external_yscb_drift.py"
    ext_script.write_bytes(b"#!/usr/bin/env python3\n# external target\n")
    sym_script_url = host_dir.path / "sym_yscb_ref.py"
    os.symlink(ext_script, sym_script_url)
    try:
        sym_checker_root = HostPath(ins_ws / "sym_uc_root")
        sym_checker_root.path.mkdir(parents=True, exist_ok=True)
        sym_checker = UpdateChecker(
            host_dir=host_dir,
            yscb_root=sym_checker_root,
            config_store=cfg_store,
            provider=prov_online,
            self_update_url="sym_yscb_ref.py",
        )
        sym_uc_rep = sym_checker.check_if_due(force=True, offline=False)
        if sym_uc_rep.yscb_host_drift is not False:
            raise SystemExit("Expected symlink self_update_url refusal")
    finally:
        sym_script_url.unlink(missing_ok=True)

dead_yscb_root = HostPath(ins_ws / "dead_uc_root")
dead_yscb_root.path.mkdir(parents=True, exist_ok=True)
prov_dead = ProviderClient(
    yscb_root=dead_yscb_root,
    default_provider="http://127.0.0.1:1",
    offline=False,
    timeout_sec=0.1,
)
dead_checker = UpdateChecker(
    host_dir=host_dir,
    yscb_root=dead_yscb_root,
    config_store=cfg_store,
    provider=prov_dead,
    self_update_url="http://127.0.0.1:1/yscb.py",
)
dead_first = dead_checker.check_if_due(force=False, offline=False)
dead_second = dead_checker.check_if_due(force=False, offline=False)
if not (dead_first.throttled is False and dead_second.throttled is True):
    raise SystemExit(f"Unreachable throttle pre-stamp failed: {dead_first!r} / {dead_second!r}")
"""
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            child_script,
            str(host_dir.path),
            str(yscb_root.path),
            str(ins_ws),
            base_url,
            "1" if can_make_sym else "0",
        ],
        env=_build_sanitized_subprocess_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30.0,
        check=False,
    )
    check(
        proc.returncode == 0,
        f"Sanitized UpdateChecker subprocess check failed (rc={proc.returncode}): {proc.stderr or proc.stdout}",
    )


def _verify_locked_workspace_dirs_snapshot_and_tx_rollback(base_root: Path) -> None:
    lock_ws = base_root / "ext_contract_suite" / "locked_rollback_ws"
    lock_ws.mkdir(parents=True, exist_ok=True)
    host_dir = HostPath(lock_ws)
    yscb_root = HostPath(lock_ws / ".yscb")
    repo_dir = lock_ws / "repo"
    (repo_dir / "core").mkdir(parents=True, exist_ok=True)
    (repo_dir / "keepmod").mkdir(parents=True, exist_ok=True)
    (repo_dir / "failtmpl").mkdir(parents=True, exist_ok=True)
    (repo_dir / "goodstep").mkdir(parents=True, exist_ok=True)

    core_b, core_sha = _build_module_zip_bytes("core", "2.0.0.0")
    keep_v1_b, keep_v1_sha = _build_module_zip_bytes(
        "keepmod",
        "2.0.0.0",
        dependencies={"core": ">=2.0.0.0"},
        tmpl_files={"settings.json.tmpl": '{"tier": "baseline"}\n'},
    )
    good_step_b, good_step_sha = _build_module_zip_bytes(
        "goodstep",
        "2.0.0.0",
        dependencies={"core": ">=2.0.0.0"},
        tmpl_files={"step.json.tmpl": '{"step": 1}\n'},
    )
    fail_tmpl_b, fail_tmpl_sha = _build_module_zip_bytes(
        "failtmpl",
        "2.0.0.0",
        dependencies={"core": ">=2.0.0.0"},
        extra_files={"configurable/bad_raw.json": b'{"illegal": true}\n'},
    )
    (repo_dir / "core" / "2.0.0.0.zip").write_bytes(core_b)
    (repo_dir / "core" / "index.json").write_text(
        json.dumps({"module_id": "core", "versions": ["2.0.0.0"], "releases": {"2.0.0.0": {"sha256": core_sha, "status": "active"}}}),
        encoding="utf-8",
    )
    (repo_dir / "keepmod" / "2.0.0.0.zip").write_bytes(keep_v1_b)
    (repo_dir / "keepmod" / "index.json").write_text(
        json.dumps({"module_id": "keepmod", "versions": ["2.0.0.0"], "releases": {"2.0.0.0": {"sha256": keep_v1_sha, "status": "active"}}}),
        encoding="utf-8",
    )
    (repo_dir / "goodstep" / "2.0.0.0.zip").write_bytes(good_step_b)
    (repo_dir / "goodstep" / "index.json").write_text(
        json.dumps({"module_id": "goodstep", "versions": ["2.0.0.0"], "releases": {"2.0.0.0": {"sha256": good_step_sha, "status": "active"}}}),
        encoding="utf-8",
    )
    (repo_dir / "failtmpl" / "2.0.0.0.zip").write_bytes(fail_tmpl_b)
    (repo_dir / "failtmpl" / "index.json").write_text(
        json.dumps({"module_id": "failtmpl", "versions": ["2.0.0.0"], "releases": {"2.0.0.0": {"sha256": fail_tmpl_sha, "status": "active"}}}),
        encoding="utf-8",
    )

    store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
    store.save_host_config(HostConfig(yscb_root=".yscb", default_provider=str(repo_dir), installed_modules={}))
    vault = SnapshotVault(
        host_dir=host_dir,
        yscb_root=yscb_root,
        policy=SnapshotRetentionPolicy(max_snapshots=5, max_age_days=7.0, coalesce_window_sec=60.0),
    )
    pool = ImmutableVenvPool(yscb_root=yscb_root, cache_dir=HostPath(yscb_root.path / ".cache"))
    vfs = VfsHub(UriMountTable(build_standard_mount_rules(host_dir, yscb_root))).for_kernel()
    eng = OfflinePackageEngine(
        host_dir=host_dir,
        yscb_root=yscb_root,
        config_store=store,
        snapshot_vault=vault,
        env_pool=pool,
        vfs=vfs,
    )
    _ = eng.install(
        (
            PackageRequest(module_id=ModuleId("core"), version_spec="==2.0.0.0"),
            PackageRequest(module_id=ModuleId("keepmod"), version_spec="==2.0.0.0"),
        )
    )
    storage_mod_dir = yscb_root.path / "storage" / "keepmod"
    config_mod_dir = yscb_root.path / "config" / "keepmod"
    storage_mod_dir.mkdir(parents=True, exist_ok=True)
    (storage_mod_dir / "state.json").write_text('{"saved": 42}\n', encoding="utf-8")
    snap_clean = vault.create_snapshot("locked_baseline", force=True)

    storage_holder = ManagedProcessTree(
        [sys.executable, "-B", "-c", "import time; time.sleep(0.8)"],
        cwd=HostPath(storage_mod_dir),
    )
    config_holder = ManagedProcessTree(
        [sys.executable, "-B", "-c", "import time; time.sleep(0.8)"],
        cwd=HostPath(config_mod_dir),
    )
    try:
        time.sleep(0.08)
        (storage_mod_dir / "state.json").write_text('{"saved": 999}\n', encoding="utf-8")
        (storage_mod_dir / "transient.json").write_text('{"temp": true}\n', encoding="utf-8")
        (config_mod_dir / "settings.json").write_text('{"tier": "mutated"}\n', encoding="utf-8")
        _ = vault.restore_snapshot(snap_clean.snapshot_id)
        check(
            json.loads((storage_mod_dir / "state.json").read_text(encoding="utf-8")) == {"saved": 42}
            and not (storage_mod_dir / "transient.json").exists()
            and json.loads((config_mod_dir / "settings.json").read_text(encoding="utf-8")) == {"tier": "baseline"},
            "SnapshotVault.restore_snapshot failed while child processes held cwd inside storage/ and config/",
        )

        expect_yscb_code(
            lambda: eng.install(
                (
                    PackageRequest(module_id=ModuleId("goodstep"), version_spec="==2.0.0.0"),
                    PackageRequest(module_id=ModuleId("failtmpl"), version_spec="==2.0.0.0"),
                )
            ),
            ErrorCode.CONFIG_INVALID,
        )
        store.reload()
        post_cfg = store.load_host_config()
        check(
            ModuleId("goodstep") not in post_cfg.installed_modules
            and ModuleId("failtmpl") not in post_cfg.installed_modules
            and not (yscb_root.path / ".modules" / "goodstep").exists()
            and not (yscb_root.path / "config" / "goodstep").exists()
            and json.loads((storage_mod_dir / "state.json").read_text(encoding="utf-8")) == {"saved": 42},
            f"Transactional rollback under cwd-locked storage/config left partial state: {post_cfg}",
        )
    finally:
        storage_holder.terminate_tree(grace_sec=0.5)
        config_holder.terminate_tree(grace_sec=0.5)

    sim_script = r"""
import json
import os
from pathlib import Path
import sys

from core.filesystem.vfs import UriMountTable, VfsHub, build_standard_mount_rules
from core.foundation import ErrorCode, HostPath, ModuleId, YscbError
from core.metadata.config import ConfigStore, SnapshotRetentionPolicy, SnapshotVault
from core.packaging.env import ImmutableVenvPool
from core.packaging.installer import OfflinePackageEngine, PackageRequest

ws_dir = Path(sys.argv[1])
host_dir = HostPath(ws_dir)
yscb_root = HostPath(ws_dir / ".yscb")
real_replace = os.replace
locked_names = {"config", "config.local", "storage"}


def locked_dir_replace(src, dst, *args, **kwargs):
    src_s = os.fspath(src)
    dst_s = os.fspath(dst)
    if os.path.isdir(src_s) and (
        os.path.basename(src_s) in locked_names or os.path.basename(dst_s) in locked_names
    ):
        raise PermissionError(13, "Simulated directory handle lock", src_s, 32, dst_s)
    return real_replace(src, dst, *args, **kwargs)


os.replace = locked_dir_replace
store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
vault = SnapshotVault(
    host_dir=host_dir,
    yscb_root=yscb_root,
    policy=SnapshotRetentionPolicy(max_snapshots=5, max_age_days=7.0, coalesce_window_sec=60.0),
)
snaps = vault.list_snapshots()
if not snaps:
    raise SystemExit("Expected existing snapshot")
snap_id = snaps[0].snapshot_id
(yscb_root.path / "storage" / "keepmod" / "state.json").write_text('{"saved": 777}\n', encoding="utf-8")
(yscb_root.path / "storage" / "keepmod" / "extra_locked.json").write_text('{"drop": 1}\n', encoding="utf-8")
(yscb_root.path / "config" / "keepmod" / "settings.json").write_text('{"tier": "dirty"}\n', encoding="utf-8")
vault.restore_snapshot(snap_id)
if json.loads((yscb_root.path / "storage" / "keepmod" / "state.json").read_text(encoding="utf-8")) != {"saved": 42}:
    raise SystemExit("In-place SnapshotVault restore failed on state.json")
if (yscb_root.path / "storage" / "keepmod" / "extra_locked.json").exists():
    raise SystemExit("In-place SnapshotVault restore failed to prune extra_locked.json")
if json.loads((yscb_root.path / "config" / "keepmod" / "settings.json").read_text(encoding="utf-8")) != {"tier": "baseline"}:
    raise SystemExit("In-place SnapshotVault restore failed on settings.json")

pool = ImmutableVenvPool(yscb_root=yscb_root, cache_dir=HostPath(yscb_root.path / ".cache"))
vfs = VfsHub(UriMountTable(build_standard_mount_rules(host_dir, yscb_root))).for_kernel()
eng = OfflinePackageEngine(
    host_dir=host_dir,
    yscb_root=yscb_root,
    config_store=store,
    snapshot_vault=vault,
    env_pool=pool,
    vfs=vfs,
)
try:
    eng.install(
        (
            PackageRequest(module_id=ModuleId("goodstep"), version_spec="==2.0.0.0"),
            PackageRequest(module_id=ModuleId("failtmpl"), version_spec="==2.0.0.0"),
        )
    )
except YscbError as exc:
    if exc.detail.code != ErrorCode.CONFIG_INVALID:
        raise SystemExit(f"Unexpected error code: {exc.detail.code}")
else:
    raise SystemExit("Expected install failure for failtmpl")

store.reload()
cfg_after = store.load_host_config()
if ModuleId("goodstep") in cfg_after.installed_modules or (yscb_root.path / ".modules" / "goodstep").exists():
    raise SystemExit("In-place tx_guard rollback failed to clean goodstep")
if (yscb_root.path / "config" / "goodstep").exists():
    raise SystemExit("In-place tx_guard rollback failed to prune config/goodstep")
"""
    sim_proc = subprocess.run(
        [sys.executable, "-B", "-c", sim_script, str(lock_ws)],
        env=_build_sanitized_subprocess_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30.0,
        check=False,
    )
    check(
        sim_proc.returncode == 0,
        f"Simulated directory-lock in-place fallback subprocess check failed (rc={sim_proc.returncode}): {sim_proc.stderr or sim_proc.stdout}",
    )


def _verify_packaging_installer_engine_and_update_checker(suite_root: Path) -> None:
    ins_ws = suite_root / "installer_suite"
    host_dir = HostPath(ins_ws / "repo")
    yscb_root = HostPath(ins_ws / "repo" / ".yscb")
    proj_root = HostPath(ins_ws / "repo" / "project")
    for p in (host_dir.path, yscb_root.path, proj_root.path):
        p.mkdir(parents=True, exist_ok=True)

    wheels_cache = yscb_root.path / ".cache" / "wheels"
    _build_pure_wheel(wheels_cache, "alpha-wheel-lib", "alpha_wheel_lib", "1.2.0", 120)

    core_200_bytes, core_200_sha = _build_module_zip_bytes("core", "2.0.0")
    core_210_bytes, core_210_sha = _build_module_zip_bytes("core", "2.1.0")
    alpha_200_bytes, alpha_200_sha = _build_module_zip_bytes(
        "alpha",
        "2.0.0",
        dependencies={"core": ">=2.0.0"},
        config_defaults={"workers": 2, "mode": "std"},
        tmpl_files={
            "config.project.json.tmpl": json.dumps({"workers": 2, "mode": "std"}) + "\n",
            "notes.json.tmpl": '{"hello": "tmpl"}\n',
        },
    )
    alpha_210_bytes, alpha_210_sha = _build_module_zip_bytes(
        "alpha",
        "2.1.0",
        dependencies={"core": ">=2.0.0"},
        config_defaults={"workers": 2, "mode": "std", "new_flag": True},
        tmpl_files={
            "config.project.json.tmpl": json.dumps({"workers": 2, "mode": "std", "new_flag": True}) + "\n",
            "notes.json.tmpl": '{"hello": "updated_tmpl_must_not_overwrite"}\n',
        },
    )
    alpha_300_bytes, alpha_300_sha = _build_module_zip_bytes("alpha", "3.0.0", dependencies={"core": ">=2.0.0"})
    tier1_mod_bytes, tier1_mod_sha = _build_module_zip_bytes(
        "intel",
        "2.0.0",
        dependencies={"alpha": ">=2.0.0"},
        pip_dependencies={"alpha-wheel-lib": "==1.2.0"},
        venv_group="intel_grp",
    )
    leaf_200_bytes, leaf_200_sha = _build_module_zip_bytes(
        "leaf",
        "2.0.0",
        dependencies={"core": ">=2.0.0,<2.1.0"},
    )
    leaf_210_bytes, leaf_210_sha = _build_module_zip_bytes(
        "leaf",
        "2.1.0",
        dependencies={"core": ">=2.1.0"},
    )
    omitted_dep_bytes, omitted_dep_sha = _build_module_zip_bytes(
        "omitted-dep",
        "2.0.0",
        dependencies={"gamma": ">=2.0.0.2"},
    )
    pin_conflict_bytes, pin_conflict_sha = _build_module_zip_bytes(
        "pin-conflict",
        "2.0.0",
        dependencies={"alpha": ">=3.0.0"},
    )
    conflict_mod_bytes, conflict_mod_sha = _build_module_zip_bytes(
        "broken",
        "2.0.0",
        dependencies={"core": ">=9.0.0"},
    )
    badtmpl_bytes, badtmpl_sha = _build_module_zip_bytes(
        "badtmpl",
        "2.0.0",
        dependencies={"core": ">=2.0.0"},
        extra_files={"configurable/unstripped.json": b'{"bad": 1}\n'},
    )
    pruned_active_bytes, pruned_active_sha = _build_module_zip_bytes("gamma", "2.0.0.2")

    zip_slip_buf_fd, zip_slip_raw = tempfile.mkstemp(suffix=".zip")
    os.close(zip_slip_buf_fd)
    zip_slip_p = Path(zip_slip_raw)
    try:
        with zipfile.ZipFile(zip_slip_p, "w") as zf:
            zf.writestr("../escape.py", "evil = 1\n")
        zip_slip_bytes = zip_slip_p.read_bytes()
    finally:
        zip_slip_p.unlink(missing_ok=True)
    corrupt_crc_bytes = bytearray(core_200_bytes)
    corrupt_crc_bytes[len(corrupt_crc_bytes) // 2] ^= 0xFF

    zi_abs = zipfile.ZipInfo("/etc/passwd")
    zi_drive = zipfile.ZipInfo("C:/evil.py")
    zi_ctrl = zipfile.ZipInfo("bad\x07file.py")
    zi_sym = zipfile.ZipInfo("evil_link.py")
    zi_sym.external_attr = (stat.S_IFLNK | 0o777) << 16
    zi_case_a = zipfile.ZipInfo("Pkg.py")
    zi_case_b = zipfile.ZipInfo("pkg.py")
    zi_dir_case_a = zipfile.ZipInfo("Pkg/a.py")
    zi_dir_case_b = zipfile.ZipInfo("pkg/b.py")
    zi_file_vs_dir_a = zipfile.ZipInfo("foo")
    zi_file_vs_dir_b = zipfile.ZipInfo("FOO/bar.py")
    zi_bomb = zipfile.ZipInfo("bomb.bin")
    zip_abs_bytes = _build_custom_zip_bytes(((zi_abs, b"x"),))
    zip_drive_bytes = _build_custom_zip_bytes(((zi_drive, b"x"),))
    zip_ctrl_bytes = _build_custom_zip_bytes(((zi_ctrl, b"x"),))
    zip_sym_bytes = _build_custom_zip_bytes(((zi_sym, b"target"),))
    zip_case_bytes = _build_custom_zip_bytes(((zi_case_a, b"A = 1\n"), (zi_case_b, b"B = 2\n")))
    zip_dir_case_bytes = _build_custom_zip_bytes(((zi_dir_case_a, b"A = 1\n"), (zi_dir_case_b, b"B = 2\n")))
    zip_file_dir_col_bytes = _build_custom_zip_bytes(((zi_file_vs_dir_a, b"x"), (zi_file_vs_dir_b, b"y")))
    zip_bomb_bytes = _build_custom_zip_bytes(((zi_bomb, b"\x00" * (33 * 1024 * 1024)),))
    zip_nodesc_bytes = _build_custom_zip_bytes(
        ((zipfile.ZipInfo("manifest.json"), b'{"schema_version": 2, "id": "nodesc", "version": "2.0.0"}\n'),)
    )
    remote_yscb_lf = b"#!/usr/bin/env python3\n# launcher v2\n"
    routes: dict[str, bytes] = {
        "/core/index.json": json.dumps(
            {
                "module_id": "core",
                "versions": ["2.0.0", "2.1.0"],
                "releases": {
                    "2.0.0": {"version": "2.0.0", "sha256": core_200_sha, "status": "active", "urgency": "optional"},
                    "2.1.0": {
                        "version": "2.1.0",
                        "sha256": core_210_sha,
                        "status": "active",
                        "urgency": "recommended",
                        "summary": "Core 2.1",
                    },
                },
            }
        ).encode("utf-8"),
        "/core/2.0.0.zip": core_200_bytes,
        "/core/2.1.0.zip": core_210_bytes,
        "/alpha/index.json": json.dumps(
            {
                "module_id": "alpha",
                "versions": ["2.0.0", "2.0.5", "2.1.0", "3.0.0"],
                "releases": {
                    "2.0.0": {
                        "version": "2.0.0",
                        "sha256": alpha_200_sha,
                        "status": "active",
                        "dependencies": {"core": ">=2.0.0"},
                        "urgency": "optional",
                    },
                    "2.0.5": {
                        "version": "2.0.5",
                        "sha256": "0" * 64,
                        "status": "pruned",
                        "urgency": "critical",
                        "summary": "Security fix in pruned 2.0.5",
                    },
                    "2.1.0": {
                        "version": "2.1.0",
                        "sha256": alpha_210_sha,
                        "status": "active",
                        "dependencies": {"core": ">=2.1.0"},
                        "urgency": "recommended",
                        "summary": "Feature 2.1.0",
                    },
                    "3.0.0": {
                        "version": "3.0.0",
                        "sha256": alpha_300_sha,
                        "status": "active",
                        "dependencies": {"core": ">=2.1.0"},
                        "urgency": "optional",
                    },
                },
            }
        ).encode("utf-8"),
        "/alpha/2.0.0.zip": alpha_200_bytes,
        "/alpha/2.1.0.zip": alpha_210_bytes,
        "/alpha/3.0.0.zip": alpha_300_bytes,
        "/leaf/index.json": json.dumps(
            {
                "module_id": "leaf",
                "versions": ["2.0.0", "2.1.0"],
                "releases": {
                    "2.0.0": {
                        "version": "2.0.0",
                        "sha256": leaf_200_sha,
                        "status": "active",
                        "dependencies": {"core": ">=2.0.0,<2.1.0"},
                    },
                    "2.1.0": {
                        "version": "2.1.0",
                        "sha256": leaf_210_sha,
                        "status": "active",
                        "dependencies": {"core": ">=2.1.0"},
                    },
                },
            }
        ).encode("utf-8"),
        "/leaf/2.0.0.zip": leaf_200_bytes,
        "/leaf/2.1.0.zip": leaf_210_bytes,
        "/omitted-dep/index.json": json.dumps(
            {
                "module_id": "omitted-dep",
                "versions": ["2.0.0"],
                "releases": {
                    "2.0.0": {
                        "version": "2.0.0",
                        "sha256": omitted_dep_sha,
                        "status": "active",
                    }
                },
            }
        ).encode("utf-8"),
        "/omitted-dep/2.0.0.zip": omitted_dep_bytes,
        "/pin-conflict/index.json": json.dumps(
            {
                "module_id": "pin-conflict",
                "versions": ["2.0.0"],
                "releases": {
                    "2.0.0": {
                        "version": "2.0.0",
                        "sha256": pin_conflict_sha,
                        "status": "active",
                    }
                },
            }
        ).encode("utf-8"),
        "/pin-conflict/2.0.0.zip": pin_conflict_bytes,
        "/intel/index.json": json.dumps(
            {
                "module_id": "intel",
                "versions": ["2.0.0"],
                "releases": {
                    "2.0.0": {
                        "version": "2.0.0",
                        "sha256": tier1_mod_sha,
                        "status": "active",
                        "dependencies": {"alpha": ">=2.0.0"},
                    }
                },
            }
        ).encode("utf-8"),
        "/intel/2.0.0.zip": tier1_mod_bytes,
        "/broken/index.json": json.dumps(
            {
                "module_id": "broken",
                "versions": ["2.0.0"],
                "releases": {
                    "2.0.0": {
                        "version": "2.0.0",
                        "sha256": conflict_mod_sha,
                        "status": "active",
                        "dependencies": {"core": ">=9.0.0"},
                    }
                },
            }
        ).encode("utf-8"),
        "/broken/2.0.0.zip": conflict_mod_bytes,
        "/gamma/index.json": json.dumps(
            {
                "module_id": "gamma",
                "versions": ["2.0.0.1", "2.0.0.2"],
                "releases": {
                    "2.0.0.1": {"version": "2.0.0.1", "sha256": "a" * 64, "status": "pruned"},
                    "2.0.0.2": {"version": "2.0.0.2", "sha256": pruned_active_sha, "status": "active"},
                },
            }
        ).encode("utf-8"),
        "/gamma/2.0.0.2.zip": pruned_active_bytes,
        "/badtmpl/index.json": json.dumps({"module_id": "badtmpl", "versions": ["2.0.0"], "releases": {"2.0.0": {"version": "2.0.0", "sha256": badtmpl_sha, "status": "active"}}}).encode("utf-8"),
        "/badtmpl/2.0.0.zip": badtmpl_bytes,
        "/slip/2.0.0.zip": zip_slip_bytes,
        "/abspath/2.0.0.zip": zip_abs_bytes,
        "/drivepath/2.0.0.zip": zip_drive_bytes,
        "/ctrlchar/2.0.0.zip": zip_ctrl_bytes,
        "/zipsym/2.0.0.zip": zip_sym_bytes,
        "/casecol/2.0.0.zip": zip_case_bytes,
        "/dircase/2.0.0.zip": zip_dir_case_bytes,
        "/filedircol/2.0.0.zip": zip_file_dir_col_bytes,
        "/zipbomb/2.0.0.zip": zip_bomb_bytes,
        "/nodesc/2.0.0.zip": zip_nodesc_bytes,
        "/corrupt/2.0.0.zip": bytes(corrupt_crc_bytes),
        "/yscb.py": remote_yscb_lf,
    }

    http_state = _RepoHttpMirrorState(routes)
    srv, srv_thr, base_url = _start_test_http_mirror(http_state)
    try:
        prov_online = ProviderClient(yscb_root=yscb_root, default_provider=base_url, offline=False, timeout_sec=5.0)
        prov_offline = ProviderClient(yscb_root=yscb_root, default_provider=base_url, offline=True, timeout_sec=5.0)
        mirror = MirrorStore(yscb_root=yscb_root)

        tmp_dl_dir = HostPath(ins_ws / "dl_checks")
        tmp_dl_dir.path.mkdir(parents=True, exist_ok=True)
        expect_yscb_code(
            lambda: prov_online.fetch_package_zip(
                ModuleId("oversized"), SemVer4.parse("9.9.9"), tmp_dl_dir.join("over.zip"), ignore_sha256=True
            ),
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
        )
        expect_yscb_code(
            lambda: prov_online.fetch_package_zip(
                ModuleId("slip"), SemVer4.parse("2.0.0"), tmp_dl_dir.join("slip.zip"), ignore_sha256=True
            ),
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
        )
        for bad_mod in (
            "abspath",
            "drivepath",
            "ctrlchar",
            "zipsym",
            "casecol",
            "dircase",
            "filedircol",
            "zipbomb",
        ):
            expect_yscb_code(
                lambda m=bad_mod: prov_online.fetch_package_zip(
                    ModuleId(m), SemVer4.parse("2.0.0"), tmp_dl_dir.join(f"{m}.zip"), ignore_sha256=True
                ),
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
            )
        nodesc_local = tmp_dl_dir.join("nodesc_raw.zip")
        nodesc_local.path.write_bytes(zip_nodesc_bytes)
        mirror.verify_zip_integrity(nodesc_local, ignore_sha256=True)

        bad_nodesc_dep = HostPath(ins_ws / "nodesc_check")
        nodesc_yscb = HostPath(bad_nodesc_dep.path / ".yscb")
        nodesc_proj = HostPath(bad_nodesc_dep.path / "project")
        for sub_dir_p in (bad_nodesc_dep.path, nodesc_yscb.path, nodesc_proj.path):
            sub_dir_p.mkdir(parents=True, exist_ok=True)
        nodesc_vfs = VfsHub(
            UriMountTable(build_standard_mount_rules(bad_nodesc_dep, nodesc_yscb, project_root=nodesc_proj))
        ).for_kernel()
        nodesc_deployer = AtomicPackageDeployer(
            yscb_root=nodesc_yscb,
            config_store=ConfigStore(host_dir=bad_nodesc_dep, yscb_root=nodesc_yscb),
            vfs=nodesc_vfs,
        )
        expect_yscb_code(
            lambda: nodesc_deployer.materialize_module(ModuleId("nodesc"), nodesc_local),
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
        )

        ext_mirror_dir = ins_ws / "ext_mirror_target"
        (ext_mirror_dir / "core").mkdir(parents=True, exist_ok=True)
        (ext_mirror_dir / "core" / "index.json").write_bytes(routes["/core/index.json"])
        sym_prov_link = yscb_root.path / "sym_provider"
        can_make_sym = True
        try:
            os.symlink(ext_mirror_dir, sym_prov_link, target_is_directory=True)
        except (OSError, NotImplementedError):
            can_make_sym = False
        if can_make_sym:
            try:
                prov_sym = ProviderClient(yscb_root=yscb_root, default_provider="sym_provider", offline=True)
                expect_yscb_code(
                    lambda: prov_sym.fetch_index(ModuleId("core")),
                    ErrorCode.SECURITY_GATED,
                )
            finally:
                unlink_dir_symlink(sym_prov_link)

        sub_code = (
            "import sys\n"
            "from pathlib import Path\n"
            "from core.foundation import ErrorCode, HostPath, ModuleId, YscbError\n"
            "from core.packaging.installer import ProviderClient, UpdateChecker\n"
            "from core.metadata.config import ConfigStore, HostConfig\n"
            "root = HostPath(Path(sys.argv[1]))\n"
            "host = HostPath(Path(sys.argv[2]))\n"
            "url = sys.argv[3]\n"
            "p = ProviderClient(yscb_root=root, default_provider=url, offline=False)\n"
            "try:\n"
            "    p.fetch_index(ModuleId('core'))\n"
            "    sys.exit(3)\n"
            "except YscbError as e:\n"
            "    if e.detail.code != ErrorCode.TRANSPORT_LOST:\n"
            "        sys.exit(4)\n"
            "cs = ConfigStore(host_dir=host, yscb_root=root)\n"
            "cs.save_host_config(HostConfig(yscb_root='.yscb', default_provider=url, installed_modules={}))\n"
            "uc = UpdateChecker(host_dir=host, yscb_root=root, config_store=cs, provider=p, self_update_url=url + '/yscb.py')\n"
            "rep = uc.check_if_due(force=True, offline=False)\n"
            "if rep.candidates or rep.yscb_host_drift:\n"
            "    sys.exit(5)\n"
        )
        core_src_dir = str(CORE_SRC_ROOT)
        sub_res = subprocess.run(
            [sys.executable, "-B", "-c", sub_code, str(bad_nodesc_dep.path / ".yscb"), str(bad_nodesc_dep.path), base_url],
            env={**os.environ, "YSCB_OFFLINE": "1", "PYTHONPATH": core_src_dir},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15.0,
            check=False,
        )
        check(sub_res.returncode == 0, f"YSCB_OFFLINE=1 subprocess enforcement failed: rc={sub_res.returncode}, err={sub_res.stderr}")

        sandbox_silence_code = (
            "import sys\n"
            "from pathlib import Path\n"
            "from core.foundation import HostPath, ModuleId, SemVer4\n"
            "from core.packaging.installer import ProviderClient, UpdateChecker\n"
            "from core.metadata.config import ConfigStore, HostConfig, InstalledModuleRecord\n"
            "root = HostPath(Path(sys.argv[1]))\n"
            "host = HostPath(Path(sys.argv[2]))\n"
            "url = sys.argv[3]\n"
            "(host.path / 'yscb.py').write_bytes(b'# old\\n')\n"
            "p = ProviderClient(yscb_root=root, default_provider=url, offline=False)\n"
            "cs = ConfigStore(host_dir=host, yscb_root=root)\n"
            "cs.save_host_config(HostConfig(yscb_root='.yscb', default_provider=url, installed_modules={\n"
            "    ModuleId('core'): InstalledModuleRecord(version=SemVer4.parse('2.0.0'), installed_at='2026-11-22T00:00:00Z', provider=url)\n"
            "}))\n"
            "uc = UpdateChecker(host_dir=host, yscb_root=root, config_store=cs, provider=p, self_update_url=url + '/yscb.py')\n"
            "rep = uc.check_if_due(force=True, offline=False)\n"
            "if rep.candidates or rep.yscb_host_drift or rep.checked_at_utc:\n"
            "    sys.exit(6)\n"
        )
        sandbox_sub_dir = ins_ws / "sandbox_uc_sub"
        (sandbox_sub_dir / ".yscb").mkdir(parents=True, exist_ok=True)
        clean_sub_env = {k: v for k, v in os.environ.items() if k not in ("YSCB_OFFLINE", "YSCB_NO_UPDATE_CHECK")}
        clean_sub_env[TEST_SANDBOX_ENV_KEY] = "1"
        clean_sub_env["PYTHONPATH"] = core_src_dir
        sandbox_res = subprocess.run(
            [sys.executable, "-B", "-c", sandbox_silence_code, str(sandbox_sub_dir / ".yscb"), str(sandbox_sub_dir), base_url],
            env=clean_sub_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15.0,
            check=False,
        )
        check(
            sandbox_res.returncode == 0,
            f"TEST_SANDBOX_ENV_KEY UpdateChecker auto-silence failed: rc={sandbox_res.returncode}, err={sandbox_res.stderr}",
        )

        expect_yscb_code(
            lambda: prov_online.fetch_package_zip(
                ModuleId("corrupt"), SemVer4.parse("2.0.0"), tmp_dl_dir.join("corrupt.zip"), ignore_sha256=True
            ),
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
        )
        expect_yscb_code(
            lambda: prov_online.fetch_package_zip(
                ModuleId("core"), SemVer4.parse("2.0.0"), tmp_dl_dir.join("bad_sha.zip"), expected_sha256="f" * 64
            ),
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
        )
        caught_offline_block = False
        try:
            _ = prov_offline.fetch_package_zip(
                ModuleId("core"), SemVer4.parse("2.0.0"), tmp_dl_dir.join("offline.zip"), ignore_sha256=True
            )
        except YscbError:
            caught_offline_block = True
        check(caught_offline_block and not mirror.has_package(ModuleId("core"), SemVer4.parse("2.0.0")))

        src_dyn_dir = yscb_root.path / "source" / "local-dyn"
        src_dyn_dir.mkdir(parents=True, exist_ok=True)
        (src_dyn_dir / "manifest.json").write_text(
            json.dumps({"schema_version": 2, "id": "local-dyn", "version": "1.4.0", "description": "dyn"}),
            encoding="utf-8",
        )
        (src_dyn_dir / "module_entry.py").write_text("DYN = True\n", encoding="utf-8")
        local_rel_root = yscb_root.path / "release"
        local_rel_root.mkdir(parents=True, exist_ok=True)
        prov_local = ProviderClient(yscb_root=yscb_root, default_provider=str(local_rel_root), offline=True)
        dyn_zip = prov_local.fetch_package_zip(
            ModuleId("local-dyn"), SemVer4.parse("1.4.0"), tmp_dl_dir.join("dyn_ok.zip")
        )
        mirror.verify_zip_integrity(dyn_zip)
        expect_yscb_code(
            lambda: prov_local.fetch_package_zip(
                ModuleId("local-dyn"), SemVer4.parse("1.5.0"), tmp_dl_dir.join("dyn_mismatch.zip")
            ),
            ErrorCode.DEPENDENCY_CONFLICT,
        )

        mount_rules = build_standard_mount_rules(host_dir, yscb_root, project_root=proj_root)
        vfs_hub = VfsHub(UriMountTable(mount_rules))
        kernel_vfs = vfs_hub.for_kernel()
        cfg_store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
        cfg_store.save_host_config(
            HostConfig(yscb_root=".yscb", default_provider=base_url, installed_modules={})
        )
        snap_vault = SnapshotVault(
            host_dir=host_dir,
            yscb_root=yscb_root,
            policy=SnapshotRetentionPolicy(max_snapshots=5, max_age_days=7.0, coalesce_window_sec=60.0),
        )
        env_pool = ImmutableVenvPool(yscb_root=yscb_root, cache_dir=HostPath(yscb_root.path / ".cache"))
        engine = OfflinePackageEngine(
            host_dir=host_dir,
            yscb_root=yscb_root,
            config_store=cfg_store,
            snapshot_vault=snap_vault,
            env_pool=env_pool,
            vfs=kernel_vfs,
        )

        install_rep: DeploymentReport = engine.install(
            (
                PackageRequest(module_id=ModuleId("core"), version_spec="==2.0.0"),
                PackageRequest(module_id=ModuleId("alpha"), version_spec="==2.0.0"),
                PackageRequest(module_id=ModuleId("intel"), version_spec="==2.0.0"),
                PackageRequest(module_id=ModuleId("leaf"), version_spec="==2.0.0"),
            ),
            offline=False,
        )
        check(
            install_rep.installed[ModuleId("core")] == SemVer4.parse("2.0.0")
            and install_rep.installed[ModuleId("alpha")] == SemVer4.parse("2.0.0")
            and install_rep.installed[ModuleId("intel")] == SemVer4.parse("2.0.0")
            and install_rep.installed[ModuleId("leaf")] == SemVer4.parse("2.0.0")
            and ModuleId("intel") in install_rep.env_specs,
            f"Batch install + Tier 1 venv materialization failed: {install_rep}",
        )

        healed_non_downgrade = DependencySolver().reconcile_installed_dependencies(
            {
                ModuleId("core"): SemVer4.parse("2.1.0"),
                ModuleId("leaf"): SemVer4.parse("2.0.0"),
            },
            prov_online,
            mirror,
        )
        check(
            healed_non_downgrade == {ModuleId("leaf"): SemVer4.parse("2.1.0")},
            f"reconcile_installed_dependencies must upgrade leaf rather than downgrading core: {healed_non_downgrade}",
        )

        alpha_mod_dir = yscb_root.path / ".modules" / "alpha"
        check(
            (alpha_mod_dir / "manifest.json").is_file()
            and (alpha_mod_dir / "tasks.index.json").is_file()
            and (alpha_mod_dir / "config.schema.json").is_file()
            and not (alpha_mod_dir / "configurable").exists()
            and not (alpha_mod_dir / ".yscbignore").exists()
            and not list(alpha_mod_dir.rglob("*.tmpl")),
            "Staging deployment must unconditionally strip configurable/, .yscbignore, and all *.tmpl files",
        )

        cfg_store.set_value(ModuleId("alpha"), "workers", 16, local=False)
        check(cfg_store.unset_value(ModuleId("alpha"), "mode", local=False) is True)
        notes_cfg_file = yscb_root.path / "config" / "alpha" / "notes.json"
        check(json.loads(notes_cfg_file.read_text(encoding="utf-8")) == {"hello": "tmpl"})
        notes_cfg_file.write_text('{"hello": "user_customized"}\n', encoding="utf-8")

        offline_checker = UpdateChecker(
            host_dir=host_dir,
            yscb_root=yscb_root,
            config_store=cfg_store,
            provider=prov_online,
            self_update_url=f"{base_url}/yscb.py",
        )
        offline_uc_rep = offline_checker.check_if_due(offline=True)
        check(
            offline_uc_rep.candidates == () and offline_uc_rep.throttled is False,
            f"UpdateChecker(offline=True) must return empty non-throttled report: {offline_uc_rep}",
        )
        _run_clean_env_update_checker_checks(
            host_dir=host_dir,
            yscb_root=yscb_root,
            ins_ws=ins_ws,
            base_url=base_url,
            remote_yscb_lf=remote_yscb_lf,
            can_make_sym=can_make_sym,
        )

        checkpoint_200 = snap_vault.create_snapshot("pre_update_checkpoint", force=True)
        upd_rep = engine.update((ModuleId("alpha"),), offline=False)
        check(
            upd_rep.snapshot_id == checkpoint_200.snapshot_id,
            "Within 60s coalesce window, engine.update must reuse checkpoint snapshot without wasting slots",
        )
        check(
            upd_rep.installed[ModuleId("alpha")] == SemVer4.parse("2.1.0")
            and upd_rep.installed[ModuleId("core")] == SemVer4.parse("2.1.0")
            and upd_rep.installed[ModuleId("leaf")] == SemVer4.parse("2.1.0")
            and ModuleId("leaf") in upd_rep.reconciled_dependencies,
            f"Same-major update lock (^2.0) + installed leaf intersection upgrade failed: {upd_rep}",
        )
        deployed_alpha_mf = json.loads((alpha_mod_dir / "manifest.json").read_text(encoding="utf-8"))
        check(
            deployed_alpha_mf.get("dependencies") == {"core": ">=2.1.0"},
            f"index.json dependency override was not persisted into .modules/alpha/manifest.json: {deployed_alpha_mf}",
        )
        check(
            cfg_store.get_module_value(ModuleId("alpha"), "workers") == 16
            and cfg_store.get_module_value(ModuleId("alpha"), "new_flag") is True
            and json.loads(notes_cfg_file.read_text(encoding="utf-8")) == {"hello": "user_customized"},
            "Module update must infill new keys while preserving user config and non-config templates",
        )

        expect_yscb_code(
            lambda: engine.install(
                (
                    PackageRequest(module_id=ModuleId("alpha"), version_spec="==2.0.0"),
                    PackageRequest(module_id=ModuleId("pin-conflict"), version_spec="==2.0.0"),
                ),
                offline=False,
            ),
            ErrorCode.DEPENDENCY_CONFLICT,
        )
        check(
            cfg_store.load_host_config().installed_modules[ModuleId("alpha")].version == SemVer4.parse("2.1.0")
            and ModuleId("pin-conflict") not in cfg_store.load_host_config().installed_modules,
            "Omitted index dependencies conflicting with explicit == pin must raise DEPENDENCY_CONFLICT and roll back",
        )

        expect_yscb_code(
            lambda: engine.install((PackageRequest(module_id=ModuleId("broken"), version_spec="==2.0.0"),)),
            ErrorCode.DEPENDENCY_CONFLICT,
        )
        expect_yscb_code(
            lambda: engine.install(
                (
                    PackageRequest(module_id=ModuleId("badtmpl"), version_spec="==2.0.0"),
                    PackageRequest(module_id=ModuleId("gamma"), version_spec="==2.0.0.2"),
                ),
                offline=False,
            ),
            ErrorCode.CONFIG_INVALID,
        )
        check(
            not (yscb_root.path / ".modules" / "gamma").exists()
            and not (yscb_root.path / ".modules" / "badtmpl").exists()
            and not (yscb_root.path / ".temp").exists()
            and cfg_store.load_host_config().installed_modules[ModuleId("alpha")].version == SemVer4.parse("2.1.0"),
            "Mid-write failure within 60s coalesce window must roll back partial deployment and clean .temp",
        )
        host_after_conflict = cfg_store.load_host_config()
        check(
            ModuleId("broken") not in host_after_conflict.installed_modules
            and host_after_conflict.installed_modules[ModuleId("alpha")].version == SemVer4.parse("2.1.0")
            and not (yscb_root.path / ".modules" / "broken").exists(),
            f"Failed conflicting install did not roll back cleanly via SnapshotVault: {host_after_conflict}",
        )

        rb_rep = engine.rollback(upd_rep.snapshot_id)
        alpha_proj_after_rb = json.loads(
            (yscb_root.path / "config" / "alpha" / "config.project.json").read_text(encoding="utf-8")
        )
        check(
            cfg_store.load_host_config().installed_modules[ModuleId("alpha")].version == SemVer4.parse("2.0.0")
            and rb_rep.installed[ModuleId("alpha")] == SemVer4.parse("2.0.0")
            and "mode" not in alpha_proj_after_rb
            and cfg_store.get_module_value(ModuleId("alpha"), "mode") == "std",
            f"OfflinePackageEngine.rollback must restore pre-update 2.0.0 state without re-infilling unset config keys: {rb_rep}, {alpha_proj_after_rb}",
        )

        omitted_rep = engine.install(
            (PackageRequest(module_id=ModuleId("omitted-dep"), version_spec="==2.0.0"),),
            offline=False,
        )
        omitted_mf_doc = json.loads(
            (yscb_root.path / ".modules" / "omitted-dep" / "manifest.json").read_text(encoding="utf-8")
        )
        check(
            omitted_mf_doc.get("dependencies") == {"gamma": ">=2.0.0.2"}
            and omitted_rep.installed.get(ModuleId("gamma")) == SemVer4.parse("2.0.0.2"),
            f"Omitted dependencies key in HTTP index.json must preserve zip manifest dependencies and heal transitive deps: {omitted_rep}, {omitted_mf_doc}",
        )
        _ = engine.remove((ModuleId("omitted-dep"), ModuleId("gamma")), purge_level=PurgeLevel.PURGE)

        cur_host = cfg_store.load_host_config()
        with_pruned_gamma = HostConfig(
            yscb_root=cur_host.yscb_root,
            default_provider=cur_host.default_provider,
            installed_modules={
                **cur_host.installed_modules,
                ModuleId("gamma"): InstalledModuleRecord(
                    version=SemVer4.parse("2.0.0.1"),
                    installed_at="2026-11-22T00:00:00Z",
                    provider=base_url,
                ),
            },
        )
        cfg_store.save_host_config(with_pruned_gamma)
        restore_rep = engine.restore(offline=False)
        check(
            restore_rep.installed[ModuleId("gamma")] == SemVer4.parse("2.0.0.2")
            and cfg_store.load_host_config().installed_modules[ModuleId("gamma")].version == SemVer4.parse("2.0.0.2"),
            f"Pruned restore failed to substitute highest active same-triplet version 2.0.0.2: {restore_rep}",
        )

        for space_sub in ("config", "config.local", "storage", "storage.local", ".cache"):
            p_sp = yscb_root.path / space_sub / "gamma"
            p_sp.mkdir(parents=True, exist_ok=True)
            (p_sp / "data.txt").write_text("x", encoding="utf-8")

        _ = engine.remove((ModuleId("gamma"),), purge_level=PurgeLevel.CLEAN)
        check(
            not (yscb_root.path / ".modules" / "gamma").exists()
            and not (yscb_root.path / ".cache" / "gamma").exists()
            and not (yscb_root.path / "storage.local" / "gamma").exists()
            and (yscb_root.path / "config" / "gamma").is_dir()
            and (yscb_root.path / "storage" / "gamma").is_dir(),
            "PurgeLevel.CLEAN must remove .cache and storage.local while keeping config and storage",
        )

        _ = engine.install((PackageRequest(module_id=ModuleId("gamma"), version_spec="==2.0.0.2"),), offline=True)
        _ = engine.remove((ModuleId("gamma"),), purge_level=PurgeLevel.PURGE)
        check(
            all(
                not (yscb_root.path / sub / "gamma").exists()
                for sub in (".modules", "config", "config.local", "storage", "storage.local", ".cache")
            ),
            "PurgeLevel.PURGE must clean all five module data spaces plus .modules",
        )

        tx_lock_file = HostPath(yscb_root.path / ".cache" / "locks" / "package_engine.lock")
        holder_entered = threading.Event()
        holder_release = threading.Event()
        writer_finished = threading.Event()

        def _hold_engine_lock_and_stage_config() -> None:
            with FileLock(tx_lock_file, allow_transitions=False):
                holder_entered.set()
                _ = holder_release.wait(timeout=5.0)
                cfg_store.set_value(ModuleId("alpha"), "guarded_marker", "committed_under_lock", local=False)
                writer_finished.set()

        lock_thr = threading.Thread(target=_hold_engine_lock_and_stage_config, daemon=True)
        lock_thr.start()
        check(holder_entered.wait(timeout=5.0), "Background package_engine.lock holder did not start")
        holder_release.set()
        with engine.migration_rollback_scope() as restore_tx_guard:
            check(writer_finished.is_set(), "migration_rollback_scope must wait for package_engine.lock before capturing guard")
            _ = engine.install((PackageRequest(module_id=ModuleId("gamma"), version_spec="==2.0.0.2"),), offline=True)
            cfg_store.set_value(ModuleId("alpha"), "guarded_marker", "transient_mutation", local=False)
            restore_tx_guard()
        lock_thr.join(timeout=5.0)
        check(
            cfg_store.get_module_value(ModuleId("alpha"), "guarded_marker") == "committed_under_lock"
            and ModuleId("gamma") not in cfg_store.load_host_config().installed_modules
            and not (yscb_root.path / ".temp").exists(),
            "migration_rollback_scope must capture and restore post-lock state cleanly without leaving .temp",
        )
    finally:
        srv.shutdown()
        srv.server_close()
        srv_thr.join(timeout=3.0)
        check(not srv_thr.is_alive(), "Test HTTP mirror server thread did not terminate cleanly")

    shutil.rmtree(ins_ws)




def _build_optional_unique_holder_type() -> type[object]:
    inner_cls = make_dataclass(
        "_NestedUniqueMapDto",
        [
            (
                "entries",
                Annotated[
                    Mapping[str, str],
                    ContribField(merge=MergeStrategy.UNIQUE, description="Unique map"),
                ],
                field(default_factory=dict),
            )
        ],
        frozen=True,
        slots=True,
    )
    return make_dataclass(
        "_OptionalUniqueSectionDto",
        [("section", Optional[inner_cls], None)],
        frozen=True,
        slots=True,
    )


def _verify_boundary_hardening_and_tx_recovery(suite_root: Path) -> None:
    guard_ws = suite_root / "boundary_suite"
    host_dir = HostPath(guard_ws / "ws_host")
    yscb_root = HostPath(guard_ws / "ws_host" / ".yscb")
    host_dir.path.mkdir(parents=True, exist_ok=True)
    yscb_root.path.mkdir(parents=True, exist_ok=True)

    for reserved_name in ("locks", "wheels", "daemon", "project"):
        expect_yscb_code(
            lambda r_nm=reserved_name: ModuleManifest(
                id=ModuleId(r_nm),
                version=SemVer4.parse("2.0.0.0"),
                description="Reserved id test",
            ),
            ErrorCode.CONFIG_INVALID,
        )

    store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
    base_cfg = HostConfig(
        yscb_root=".yscb",
        default_provider=str(guard_ws / "local_repo" / "release"),
        installed_modules={},
    )
    store.save_host_config(base_cfg)
    expect_yscb_code(lambda: store.get_module_dict(ModuleId("locks")), ErrorCode.CONFIG_INVALID)

    local_cfg_path = host_dir.path / "yscb.config.local.json"
    local_cfg_path.write_text(
        json.dumps(
            {
                "installed_modules": {
                    "rogue": {
                        "version": "2.0.0.0",
                        "installed_at": "2026-11-22T00:00:00Z",
                        "provider": "local",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    expect_yscb_code(store.load_host_config, ErrorCode.CONFIG_INVALID)
    local_cfg_path.unlink()

    vault = SnapshotVault(
        host_dir=host_dir,
        yscb_root=yscb_root,
        policy=SnapshotRetentionPolicy(max_snapshots=5, max_age_days=7.0, coalesce_window_sec=60.0),
    )
    first_snap = vault.create_snapshot("aged-check", force=True)
    aged_meta_path = yscb_root.path / ".snapshots" / first_snap.snapshot_id / "snapshot.meta.json"
    aged_doc = json.loads(aged_meta_path.read_text(encoding="utf-8"))
    aged_doc["created_epoch_sec"] = time.time() - (9.0 * 86400.0)
    aged_meta_path.write_text(json.dumps(aged_doc), encoding="utf-8")
    refreshed_snap = vault.create_snapshot("post-expiry-check", force=False)
    check(
        not refreshed_snap.reused and refreshed_snap.snapshot_id != first_snap.snapshot_id,
        f"Expired snapshot must not be short-circuit reused: {refreshed_snap}",
    )
    _ = vault.prune()
    remaining_ids = {m.snapshot_id for m in vault.list_snapshots()}
    check(refreshed_snap.snapshot_id in remaining_ids, "Fresh replacement snapshot must survive prune()")

    opt_holder_cls = _build_optional_unique_holder_type()
    mod_target = ModuleId("target-host")
    opt_bundle = compile_extension_points(
        mod_target,
        (ExtensionPointSpec(name="cfg_pt", payload_type=opt_holder_cls),),
    )
    ctb_root = HostPath(guard_ws / "ctb_guard" / ".yscb")
    target_schema_dir = ctb_root.path / ".modules" / "target-host" / "contributes"
    target_schema_dir.mkdir(parents=True, exist_ok=True)
    (target_schema_dir / "_schema.json").write_text(json.dumps(opt_bundle.to_json()), encoding="utf-8")

    donor_null = ModuleId("alpha-null")
    donor_seed = ModuleId("beta-seed")
    donor_exist = ModuleId("existing")
    for d_id, payload_obj in (
        (donor_null, {"cfg_pt": {"section": None}}),
        (donor_seed, {"cfg_pt": {"section": {"entries": {"k1": "from-beta"}}}}),
        (donor_exist, {"cfg_pt": {"section": {"entries": {"k1": "from-existing"}}}}),
    ):
        d_dir = ctb_root.path / ".modules" / d_id.value / "contributes"
        d_dir.mkdir(parents=True, exist_ok=True)
        (d_dir / "target-host.json").write_text(json.dumps(payload_obj), encoding="utf-8")

    donors_mfs = tuple(
        ModuleManifest(id=m, version=SemVer4.parse("2.0.0.0"), description=f"Donor {m.value}")
        for m in (mod_target, donor_null, donor_seed, donor_exist)
    )
    agg = ContributesAggregator(yscb_root=ctb_root, manifests=donors_mfs)
    expect_yscb_code(
        lambda: agg.aggregate(mod_target, strict=True),
        ErrorCode.CONTRIBUTES_INVALID,
    )

    outside_dir = guard_ws / "outside_dir"
    outside_dir.mkdir(parents=True, exist_ok=True)
    (outside_dir / "contribute.local.json").write_text("{}", encoding="utf-8")
    sym_local_cfg = ctb_root.path / "config.local"
    sym_created = True
    try:
        os.symlink(outside_dir, sym_local_cfg, target_is_directory=True)
    except (OSError, NotImplementedError):
        sym_created = False
    if sym_created:
        try:
            reports = agg.validate_all(strict=False)
            all_iss = [iss for rep in reports for iss in rep.issues]
            check(
                all("contribute.local.json" not in iss.source_label for iss in all_iss),
                f"Symlink config.local must not be traversed to external contribute.local.json: {all_iss}",
            )
        finally:
            unlink_dir_symlink(sym_local_cfg)

    env_pool = ImmutableVenvPool(
        yscb_root=yscb_root,
        cache_dir=HostPath(yscb_root.path / ".cache"),
    )
    sample_spec = ImmutableVenvPool.compute_env_spec("ide_grp", {"demo-pkg": ">=1.0.0"})
    posix_sp, win_sp = env_pool.get_site_packages_dirs(sample_spec)
    check(
        "site-packages" in str(posix_sp) and str(win_sp).endswith(os.path.join("Lib", "site-packages")),
        f"Unexpected get_site_packages_dirs output: {(posix_sp, win_sp)}",
    )

    ext_dir = guard_ws / "ext_protected_dir"
    ext_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(ext_dir, stat.S_IREAD | stat.S_IXUSR)
    try:
        ext_dir_mode = stat.S_IMODE(os.lstat(ext_dir).st_mode)
        stale_stage = yscb_root.path / ".venv" / ".staging_dead_999999_1"
        stale_stage.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(ext_dir, stale_stage / "linked_dir")
        except (OSError, NotImplementedError):
            pass
        _ = EnvGarbageCollector(env_pool).collect(())
        check(
            stat.S_IMODE(os.lstat(ext_dir).st_mode) == ext_dir_mode,
            "EnvGarbageCollector must never chmod external directory through symlink",
        )
    finally:
        os.chmod(ext_dir, stat.S_IWRITE | stat.S_IREAD | stat.S_IXUSR)

    mirror = MirrorStore(yscb_root=yscb_root)
    enc_zi = zipfile.ZipInfo("manifest.json")
    enc_zip_p = guard_ws / "encrypted_entry.zip"
    raw_enc = bytearray(_build_custom_zip_bytes(((enc_zi, b"{}"),)))
    enc_lfh = raw_enc.find(b"PK\x03\x04")
    enc_cdh = raw_enc.find(b"PK\x01\x02")
    raw_enc[enc_lfh + 6 : enc_lfh + 8] = (1).to_bytes(2, "little")
    raw_enc[enc_cdh + 8 : enc_cdh + 10] = (1).to_bytes(2, "little")
    enc_zip_p.write_bytes(bytes(raw_enc))
    expect_yscb_code(
        lambda: mirror.verify_zip_integrity(HostPath(enc_zip_p), ignore_sha256=True),
        ErrorCode.PACKAGE_INTEGRITY_ERROR,
    )

    bad_comp_zi = zipfile.ZipInfo("manifest.json")
    bad_comp_p = guard_ws / "bad_compress.zip"
    with zipfile.ZipFile(bad_comp_p, "w") as zf_bc:
        zf_bc.writestr(bad_comp_zi, b"{}")
    raw_bc = bytearray(bad_comp_p.read_bytes())
    lfh_idx = raw_bc.find(b"PK\x03\x04")
    cdh_idx = raw_bc.find(b"PK\x01\x02")
    if lfh_idx >= 0 and cdh_idx >= 0:
        raw_bc[lfh_idx + 8 : lfh_idx + 10] = (99).to_bytes(2, "little")
        raw_bc[cdh_idx + 10 : cdh_idx + 12] = (99).to_bytes(2, "little")
        bad_comp_p.write_bytes(bytes(raw_bc))
        expect_yscb_code(
            lambda: mirror.verify_zip_integrity(HostPath(bad_comp_p), ignore_sha256=True),
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
        )

    bomb_zip_p = guard_ws / "high_ratio_bomb.zip"
    with zipfile.ZipFile(bomb_zip_p, "w", compression=zipfile.ZIP_DEFLATED) as zf_bomb:
        zf_bomb.writestr(
            "manifest.json",
            json.dumps({"schema_version": 2, "id": "bomb", "version": "2.0.0.0", "description": "Bomb"}),
        )
        zf_bomb.writestr("zeroes.bin", b"\x00" * (2 * 1024 * 1024))
    expect_yscb_code(
        lambda: mirror.verify_zip_integrity(HostPath(bomb_zip_p), ignore_sha256=True),
        ErrorCode.PACKAGE_INTEGRITY_ERROR,
    )

    local_repo = guard_ws / "local_repo"
    dyn_src = local_repo / "source" / "dynmod"
    dyn_src.mkdir(parents=True, exist_ok=True)
    (dyn_src / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "id": "dynmod",
                "version": "2.0.0.0",
                "description": "Dynamic source module",
                "entry": "module_entry.py",
                "onboarding": ["yscb dynmod init"],
            }
        ),
        encoding="utf-8",
    )
    (dyn_src / "module_entry.py").write_text("READY = True\n", encoding="utf-8")
    dyn_rel = local_repo / "release" / "dynmod"
    dyn_rel.mkdir(parents=True, exist_ok=True)
    (dyn_rel / "index.json").write_text(
        json.dumps({"module_id": "dynmod", "versions": ["2.0.0.0"]}),
        encoding="utf-8",
    )

    vfs = VfsHub(
        UriMountTable(build_standard_mount_rules(host_dir, yscb_root, project_root=host_dir))
    ).for_kernel()
    deployer = AtomicPackageDeployer(yscb_root=yscb_root, config_store=store, vfs=vfs)
    expect_yscb_code(lambda: deployer.remove_module(ModuleId("core")), ErrorCode.DEPENDENCY_CONFLICT)
    expect_yscb_code(lambda: deployer.remove_module(ModuleId("locks")), ErrorCode.CONFIG_INVALID)

    engine = OfflinePackageEngine(
        host_dir=host_dir,
        yscb_root=yscb_root,
        config_store=store,
        snapshot_vault=vault,
        env_pool=env_pool,
        vfs=vfs,
    )
    expect_yscb_code(
        lambda: engine.install((PackageRequest(module_id=ModuleId("wheels")),)),
        ErrorCode.CONFIG_INVALID,
    )

    dyn_rep = engine.install((PackageRequest(module_id=ModuleId("dynmod")),))
    check(
        dyn_rep.installed.get(ModuleId("dynmod")) == SemVer4.parse("2.0.0.0")
        and (yscb_root.path / ".modules" / "dynmod" / "module_entry.py").is_file(),
        f"Exact-version local source dynamic packaging failed: {dyn_rep}",
    )

    flat_parent = guard_ws / "flat_shared"
    flat_mirror = flat_parent / "custom_mirror"
    (flat_mirror / "sneak").mkdir(parents=True, exist_ok=True)
    (flat_mirror / "sneak" / "index.json").write_text(
        json.dumps({"module_id": "sneak", "versions": ["2.0.0.0"]}),
        encoding="utf-8",
    )
    (flat_parent / "source" / "sneak").mkdir(parents=True, exist_ok=True)
    (flat_parent / "source" / "sneak" / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "sneak", "version": "2.0.0.0", "description": "Sneak"}),
        encoding="utf-8",
    )
    (flat_parent / "source" / "sneak" / "module_entry.py").write_text("X = 1\n", encoding="utf-8")
    expect_yscb_code(
        lambda: engine.install(
            (PackageRequest(module_id=ModuleId("sneak"), provider_override=str(flat_mirror)),)
        ),
        ErrorCode.DEPENDENCY_CONFLICT,
    )

    core_200_b, core_200_sha = _build_module_zip_bytes("core", "2.0.0.0")
    core_201_b, core_201_sha = _build_module_zip_bytes("core", "2.0.1.0")
    app_200_b, app_200_sha = _build_module_zip_bytes(
        "app",
        "2.0.0.0",
        dependencies={"helper": ">=2.0.0.0"},
        extra_files={},
    )
    app_210_b, app_210_sha = _build_module_zip_bytes(
        "app",
        "2.1.0.0",
        dependencies={"helper": ">=2.0.0.0"},
    )
    hlp_200_b, hlp_200_sha = _build_module_zip_bytes(
        "helper",
        "2.0.0.0",
        dependencies={"core": ">=2.0.0.0"},
    )
    hlp_210_b, hlp_210_sha = _build_module_zip_bytes(
        "helper",
        "2.1.0.0",
        dependencies={"core": ">=2.5.0.0"},
    )
    ynk_200_b, ynk_200_sha = _build_module_zip_bytes("yankpeer", "2.0.0.0")

    http_state = _RepoHttpMirrorState(
        {
            "/core/index.json": json.dumps(
                {
                    "module_id": "core",
                    "versions": ["2.0.0.0", "2.0.1.0"],
                    "releases": {
                        "2.0.0.0": {"sha256": core_200_sha, "status": "active"},
                        "2.0.1.0": {"sha256": core_201_sha, "status": "active"},
                    },
                }
            ).encode("utf-8"),
            "/core/2.0.0.0.zip": core_200_b,
            "/core/2.0.1.0.zip": core_201_b,
            "/app/index.json": json.dumps(
                {
                    "module_id": "app",
                    "versions": ["2.0.0.0", "2.1.0.0"],
                    "releases": {
                        "2.0.0.0": {"sha256": app_200_sha, "status": "active"},
                        "2.1.0.0": {"sha256": app_210_sha, "status": "active"},
                    },
                }
            ).encode("utf-8"),
            "/app/2.0.0.0.zip": app_200_b,
            "/app/2.1.0.0.zip": app_210_b,
            "/helper/index.json": json.dumps(
                {
                    "module_id": "helper",
                    "versions": ["2.0.0.0", "2.1.0.0"],
                    "releases": {
                        "2.0.0.0": {"sha256": hlp_200_sha, "status": "active"},
                        "2.1.0.0": {"sha256": hlp_210_sha, "status": "active"},
                    },
                }
            ).encode("utf-8"),
            "/helper/2.0.0.0.zip": hlp_200_b,
            "/helper/2.1.0.0.zip": hlp_210_b,
            "/yankpeer/index.json": json.dumps(
                {
                    "module_id": "yankpeer",
                    "versions": ["2.0.0.0"],
                    "releases": {"2.0.0.0": {"sha256": ynk_200_sha, "status": "active"}},
                }
            ).encode("utf-8"),
            "/yankpeer/2.0.0.0.zip": ynk_200_b,
            "/poison/app/index.json": json.dumps(
                {
                    "module_id": "app",
                    "versions": ["2.0.0.0", "2.1.0.0"],
                    "releases": {
                        "2.0.0.0": {
                            "sha256": "f" * 64,
                            "status": "active",
                            "dependencies": {"core": ">=2.0.1.0"},
                        },
                        "2.1.0.0": {
                            "sha256": "e" * 64,
                            "status": "active",
                            "dependencies": {"core": ">=2.0.1.0"},
                        },
                    },
                }
            ).encode("utf-8"),
            "/poison/app/2.1.0.0.zip": b"corrupted_zip_payload",
        }
    )
    http_state.redirects["/badredir/evil/index.json"] = "ftp://127.0.0.1/evil/index.json"
    http_state.redirects["/fileredir/evil/index.json"] = "file:///etc/passwd"
    http_state.redirects["/gopherredir/evil/index.json"] = "gopher://127.0.0.1:6379/evil"

    srv, srv_thr, srv_url = _start_test_http_mirror(http_state)
    http_state.redirects["/loopbackredir/evil/index.json"] = f"{srv_url}/evil/index.json"
    try:
        prov_cli = ProviderClient(yscb_root=yscb_root, default_provider=srv_url)
        expect_yscb_code(
            lambda: prov_cli.fetch_index(ModuleId("evil"), provider=f"{srv_url}/badredir"),
            ErrorCode.SECURITY_GATED,
        )
        expect_yscb_code(
            lambda: prov_cli.fetch_index(ModuleId("evil"), provider=f"{srv_url}/fileredir"),
            ErrorCode.SECURITY_GATED,
        )
        expect_yscb_code(
            lambda: prov_cli.fetch_index(ModuleId("evil"), provider=f"{srv_url}/gopherredir"),
            ErrorCode.SECURITY_GATED,
        )
        expect_yscb_code(
            lambda: prov_cli.fetch_index(ModuleId("evil"), provider="file://[::1/bad_uri"),
            ErrorCode.CONFIG_INVALID,
        )
        expect_yscb_code(
            lambda: prov_cli.fetch_index(ModuleId("evil"), provider="file://127.0.0.1:8080/repo"),
            ErrorCode.CONFIG_INVALID,
        )
        expect_yscb_code(
            lambda: prov_cli.fetch_index(ModuleId("evil"), provider="file://remotehost/repo"),
            ErrorCode.CONFIG_INVALID,
        )
        expect_yscb_code(
            lambda: prov_cli.fetch_index(ModuleId("evil"), provider="file:////evil_smb/share/repo"),
            ErrorCode.CONFIG_INVALID,
        )
        expect_yscb_code(
            lambda: prov_cli.fetch_index(ModuleId("evil"), provider="\\\\evil_smb\\share\\repo"),
            ErrorCode.SECURITY_GATED,
        )
        expect_yscb_code(
            lambda: prov_cli.fetch_index(ModuleId("evil"), provider="http://127.0.0.1:99999"),
            ErrorCode.CONFIG_INVALID,
        )

        store.save_host_config(
            HostConfig(
                yscb_root=".yscb",
                default_provider=srv_url,
                installed_modules={
                    ModuleId("core"): InstalledModuleRecord(
                        version=SemVer4.parse("2.0.0.0"),
                        installed_at="2026-11-22T00:00:00Z",
                        provider=srv_url,
                    ),
                    ModuleId("app"): InstalledModuleRecord(
                        version=SemVer4.parse("2.0.0.0"),
                        installed_at="2026-11-22T00:00:00Z",
                        provider=srv_url,
                    ),
                },
            )
        )
        shutil.rmtree(yscb_root.path / ".mirror", ignore_errors=True)
        orphan_disk = yscb_root.path / ".modules" / "dynmod"
        check(orphan_disk.is_dir(), "Precondition: dynmod exists on disk prior to restore")

        res_backtrack = engine.restore(offline=False)
        check(
            res_backtrack.installed.get(ModuleId("helper")) == SemVer4.parse("2.0.0.0")
            and ModuleId("dynmod") in res_backtrack.removed
            and not orphan_disk.exists(),
            f"restore() failed slim-index downward backtracking or orphan cleanup: {res_backtrack}",
        )
        check(
            any(t.module_id == ModuleId("app") and t.old_version is None for t in res_backtrack.transitions),
            f"restore() after empty .modules must emit initial UpgradeTransition: {res_backtrack.transitions}",
        )

        store.save_host_config(
            HostConfig(
                yscb_root=".yscb",
                default_provider=srv_url,
                installed_modules={
                    ModuleId("core"): InstalledModuleRecord(
                        version=SemVer4.parse("2.0.0.0"),
                        installed_at="2026-11-22T00:00:00Z",
                        provider=srv_url,
                    ),
                    ModuleId("app"): InstalledModuleRecord(
                        version=SemVer4.parse("2.1.0.0"),
                        installed_at="2026-11-22T00:00:00Z",
                        provider=srv_url,
                    ),
                    ModuleId("helper"): InstalledModuleRecord(
                        version=SemVer4.parse("2.0.0.0"),
                        installed_at="2026-11-22T00:00:00Z",
                        provider=srv_url,
                    ),
                },
            )
        )
        res_pull = engine.restore(offline=False)
        check(
            any(
                t.module_id == ModuleId("app")
                and t.old_version == SemVer4.parse("2.0.0.0")
                and t.new_version == SemVer4.parse("2.1.0.0")
                and t.is_upgrade
                for t in res_pull.transitions
            ),
            f"restore() after lockfile bump must emit 2.0.0.0 -> 2.1.0.0 UpgradeTransition: {res_pull.transitions}",
        )

        orig_app_idx = (yscb_root.path / ".mirror" / "app" / "index.json").read_bytes()
        expect_yscb_code(
            lambda: engine.install(
                (
                    PackageRequest(
                        module_id=ModuleId("app"),
                        version_spec="==2.1.0.0",
                        provider_override=f"{srv_url}/poison",
                    ),
                ),
                force=True,
            ),
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
        )
        check(
            (yscb_root.path / ".mirror" / "app" / "index.json").read_bytes() == orig_app_idx,
            "Failed transaction must roll back overwritten .mirror/<mod>/index.json",
        )

        snap_pre_yank = vault.create_snapshot("pre-yankpeer", force=True)
        _ = engine.install((PackageRequest(module_id=ModuleId("yankpeer")),))
        http_state.routes["/yankpeer/index.json"] = json.dumps(
            {
                "module_id": "yankpeer",
                "versions": ["2.0.0.0"],
                "releases": {"2.0.0.0": {"sha256": ynk_200_sha, "status": "active", "yanked": True}},
            }
        ).encode("utf-8")
        upd_rep = engine.update()
        check(
            upd_rep.installed.get(ModuleId("core")) == SemVer4.parse("2.0.1.0")
            and ModuleId("yankpeer") not in upd_rep.installed,
            f"Batch update() must retain healthy yanked peer while upgrading core: {upd_rep}",
        )

        (yscb_root.path / ".mirror" / "core" / "2.0.0.0.zip").unlink()
        (yscb_root.path / ".mirror" / "yankpeer" / "2.0.0.0.zip").unlink()
        expect_yscb_code(
            lambda: engine.rollback(snap_pre_yank.snapshot_id),
            ErrorCode.TRANSPORT_LOST,
        )
        check(
            (yscb_root.path / ".modules" / "yankpeer" / "manifest.json").is_file(),
            "Failed rollback must not delete existing .modules/yankpeer when target mirror archive is missing",
        )
    finally:
        srv.shutdown()
        srv.server_close()
        srv_thr.join(timeout=3.0)
        check(not srv_thr.is_alive(), "Boundary HTTP test server thread did not terminate")




def _build_none_first_union_holder_type() -> type[object]:
    sub_cls = make_dataclass(
        "_UnionSubSpecDto",
        [
            (
                "tags",
                Annotated[
                    tuple[str, ...],
                    ContribField(merge=MergeStrategy.EXTEND, description="Ordered tags", dedupe=False),
                ],
                (),
            )
        ],
        frozen=True,
        slots=True,
    )
    ann_map = Annotated[
        Mapping[ModuleId, sub_cls],
        ContribField(merge=MergeStrategy.MERGE, description="Module map"),
    ]
    return make_dataclass(
        "_NoneFirstUnionHolderDto",
        [("mapping", None | ann_map, None)],
        frozen=True,
        slots=True,
    )


def _verify_build_packages_and_error_passthrough(suite_root: Path) -> None:
    ext_ws = suite_root / "ext_contract_suite"
    host_dir = HostPath(ext_ws / "ws_host")
    yscb_root = HostPath(ext_ws / "ws_host" / ".yscb")
    host_dir.path.mkdir(parents=True, exist_ok=True)
    yscb_root.path.mkdir(parents=True, exist_ok=True)

    mf_empty_pip = ModuleManifest(
        id=ModuleId("unconstrained-pip"),
        version=SemVer4.parse("2.0.0.0"),
        description="Unconstrained pip spec",
        pip_dependencies={"demo-wheel": ""},
    )
    check(mf_empty_pip.pip_dependencies["demo-wheel"] == "", "Empty pip version constraint must be accepted")
    for bad_pip_map in (
        {"demo-wheel": "--extra-index-url=http://evil"},
        {"demo-wheel": "1.2.0"},
        {"demo-wheel": "^1.2.0"},
        {"demo-wheel": "@ https://evil.example/pkg.whl"},
        {"demo[-bad]": ">=1.0.0"},
        {"demo[a,,b]": ">=1.0.0"},
    ):
        expect_yscb_code(
            lambda m=bad_pip_map: ModuleManifest(
                id=ModuleId("bad-pip-flag"),
                version=SemVer4.parse("2.0.0.0"),
                description="Bad pip syntax",
                pip_dependencies=m,
            ),
            ErrorCode.CONFIG_INVALID,
        )

    union_holder_cls = _build_none_first_union_holder_type()
    union_bundle = compile_extension_points(
        ModuleId("union-host"),
        (ExtensionPointSpec(name="u_pt", payload_type=union_holder_cls),),
    )
    u_defs = union_bundle.points_schema.get("$defs")
    check(isinstance(u_defs, Mapping) and "_UnionSubSpecDto" in u_defs)
    if isinstance(u_defs, Mapping):
        sub_def = u_defs["_UnionSubSpecDto"]
        sub_props = sub_def.get("properties") if isinstance(sub_def, Mapping) else None
        tags_sc = sub_props.get("tags") if isinstance(sub_props, Mapping) else None
        check(
            isinstance(tags_sc, Mapping) and tags_sc.get("x-yscb-dedupe") is False,
            f"None-first union failed to enrich nested $defs ContribField metadata: {tags_sc}",
        )
    pt_props = union_bundle.points_schema.get("properties")
    u_pt_sc = pt_props.get("u_pt") if isinstance(pt_props, Mapping) else None
    u_pt_fields = u_pt_sc.get("properties") if isinstance(u_pt_sc, Mapping) else None
    map_sc = u_pt_fields.get("mapping") if isinstance(u_pt_fields, Mapping) else None
    any_of = map_sc.get("anyOf") if isinstance(map_sc, Mapping) else None
    check(
        isinstance(any_of, (list, tuple))
        and len(any_of) == 2
        and isinstance(any_of[1], Mapping)
        and isinstance(any_of[1].get("propertyNames"), Mapping)
        and any_of[1]["propertyNames"].get("x-yscb-vo") == "ModuleId",
        f"None-first union misaligned anyOf enrichment: {any_of}",
    )

    env_pool = ImmutableVenvPool(
        yscb_root=yscb_root,
        cache_dir=HostPath(yscb_root.path / ".cache"),
    )
    sp_spec = ImmutableVenvPool.compute_env_spec("sp_guard", {"demo-lib": ">=1.0.0"})
    sp_env_dir = env_pool.get_env_dir(sp_spec)
    sp_env_dir.path.mkdir(parents=True, exist_ok=True)
    ext_sp_target = ext_ws / "outside_site_packages"
    ext_sp_target.mkdir(parents=True, exist_ok=True)
    sym_lib = sp_env_dir.path / "lib"
    sym_sp_ok = True
    try:
        os.symlink(ext_sp_target, sym_lib, target_is_directory=True)
    except (OSError, NotImplementedError):
        sym_sp_ok = False
    if sym_sp_ok:
        try:
            expect_yscb_code(
                lambda: env_pool.get_site_packages_dirs(sp_spec),
                ErrorCode.SECURITY_GATED,
            )
        finally:
            unlink_dir_symlink(sym_lib)
    shutil.rmtree(sp_env_dir.path, ignore_errors=True)

    store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
    vault = SnapshotVault(host_dir=host_dir, yscb_root=yscb_root)
    vfs = VfsHub(
        UriMountTable(build_standard_mount_rules(host_dir, yscb_root, project_root=host_dir))
    ).for_kernel()
    deployer = AtomicPackageDeployer(yscb_root=yscb_root, config_store=store, vfs=vfs)
    engine = OfflinePackageEngine(
        host_dir=host_dir,
        yscb_root=yscb_root,
        config_store=store,
        snapshot_vault=vault,
        env_pool=env_pool,
        vfs=vfs,
    )

    def _check_weak_registry_release() -> tuple[weakref.ReferenceType[ImmutableVenvPool], weakref.ReferenceType[AtomicPackageDeployer]]:
        eph_pool = ImmutableVenvPool(
            yscb_root=yscb_root,
            cache_dir=HostPath(yscb_root.path / ".cache"),
        )
        eph_dep = AtomicPackageDeployer(yscb_root=yscb_root, config_store=store, vfs=vfs)
        return (weakref.ref(eph_pool), weakref.ref(eph_dep))

    pool_wref, dep_wref = _check_weak_registry_release()
    gc.collect()
    check(
        pool_wref() is None and dep_wref() is None,
        "ImmutableVenvPool and AtomicPackageDeployer must not leak via global WeakKeyDictionary",
    )

    swap_v1_b, _ = _build_module_zip_bytes(
        "swapmod",
        "2.0.0.0",
        extra_files={"legacy.txt": b"old", "Helper.py": b"V = 1\n", "SubPkg/mod.py": b"S = 1\n"},
    )
    swap_v2_b, _ = _build_module_zip_bytes(
        "swapmod",
        "2.1.0.0",
        extra_files={"helper.py": b"V = 2\n", "subpkg/mod.py": b"S = 2\n"},
    )
    swap_v1_zip = ext_ws / "swapmod_200.zip"
    swap_v2_zip = ext_ws / "swapmod_210.zip"
    swap_v1_zip.write_bytes(swap_v1_b)
    swap_v2_zip.write_bytes(swap_v2_b)
    _ = deployer.materialize_module(ModuleId("swapmod"), HostPath(swap_v1_zip))
    swap_mod_dir = yscb_root.path / ".modules" / "swapmod"
    check((swap_mod_dir / "legacy.txt").is_file(), "Initial swapmod deployment missing legacy.txt")
    ext_sentinel = ext_ws / "swap_outside_sentinel.txt"
    ext_sentinel.write_text("keep_me", encoding="utf-8")
    orphan_sym = swap_mod_dir / "orphan_link.txt"
    try:
        os.symlink(ext_sentinel, orphan_sym)
    except (OSError, NotImplementedError):
        pass

    holder_tree = ManagedProcessTree(
        [sys.executable, "-B", "-c", "import time; time.sleep(0.6)"],
        cwd=HostPath(swap_mod_dir),
    )
    try:
        time.sleep(0.08)
        _ = deployer.materialize_module(ModuleId("swapmod"), HostPath(swap_v2_zip))
        top_entries = set(os.listdir(swap_mod_dir))
        check(
            not (swap_mod_dir / "legacy.txt").exists()
            and not os.path.lexists(orphan_sym)
            and ext_sentinel.read_text(encoding="utf-8") == "keep_me"
            and "helper.py" in top_entries
            and "subpkg" in top_entries
            and "SubPkg" not in top_entries
            and (swap_mod_dir / "subpkg" / "mod.py").is_file(),
            f"Module upgrade while subprocess holds cwd failed file/subdir case rename or symlink purge: {top_entries}",
        )
    finally:
        holder_tree.terminate_tree(grace_sec=0.5)

    if not IS_WINDOWS and os.geteuid() != 0:
        ro_gc_ws = ext_ws / "ro_gc_ws"
        ro_pool = ImmutableVenvPool(
            yscb_root=HostPath(ro_gc_ws / ".yscb"),
            cache_dir=HostPath(ro_gc_ws / ".yscb" / ".cache"),
        )
        ro_spec = ImmutableVenvPool.compute_env_spec("ro_grp", {"demo-lib": "==1.0.0"})
        ro_env_dir = ro_pool.get_env_dir(ro_spec)
        ro_env_dir.path.mkdir(parents=True, exist_ok=True)
        (ro_env_dir.path / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
        (ro_env_dir.path / ".yscb_env_meta.json").write_text(
            json.dumps(
                {
                    "group": ro_spec.group,
                    "env_hash": ro_spec.env_hash.value,
                    "py_tag": ro_spec.py_tag,
                    "platform_tag": ro_spec.platform_tag,
                    "pip_specs": list(ro_spec.pip_specs),
                    "created_at_utc": "2026-11-22T00:00:00Z",
                    "last_used_epoch_sec": 100.0,
                    "complete": True,
                }
            ),
            encoding="utf-8",
        )
        ro_listed = ro_pool.list_envs()
        check(
            len(ro_listed) == 1 and ro_listed[0][1] is not None and ro_listed[0][1].complete,
            f"Expected valid complete EnvMetadata before read-only GC check: {ro_listed}",
        )
        ro_venv_parent = ro_env_dir.path.parent
        os.chmod(ro_venv_parent, stat.S_IREAD | stat.S_IXUSR)
        try:
            ro_gc = EnvGarbageCollector(ro_pool)
            ro_gc_res = ro_gc.collect((), force_all=True)
            check(
                ro_env_dir in ro_gc_res.skipped_locked_dirs
                and (ro_env_dir.path / "pyvenv.cfg").is_file()
                and (ro_env_dir.path / ".yscb_env_meta.json").is_file(),
                f"GC eviction blocked by parent permissions must preserve env files intact: {ro_gc_res}",
            )
        finally:
            os.chmod(ro_venv_parent, stat.S_IWRITE | stat.S_IREAD | stat.S_IXUSR)
            shutil.rmtree(ro_gc_ws, ignore_errors=True)

    if not IS_WINDOWS and os.geteuid() != 0:
        mods_root = yscb_root.path / ".modules"
        os.chmod(mods_root, stat.S_IREAD | stat.S_IXUSR)
        try:
            expect_yscb_code(
                lambda: deployer.materialize_module(ModuleId("swapmod"), HostPath(swap_v1_zip)),
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
            )
        finally:
            os.chmod(mods_root, stat.S_IWRITE | stat.S_IREAD | stat.S_IXUSR)
    cache_sym_dir = yscb_root.path / ".cache" / "swapmod"
    cache_sym_dir.mkdir(parents=True, exist_ok=True)
    cache_sentinel = ext_ws / "cache_outside_sentinel.txt"
    cache_sentinel.write_text("safe_cache_target", encoding="utf-8")
    try:
        os.symlink(cache_sentinel, cache_sym_dir / "nested_cache_sym.txt")
    except (OSError, NotImplementedError):
        pass
    deployer.remove_module(ModuleId("swapmod"), purge_level=PurgeLevel.PURGE)
    check(
        not (yscb_root.path / ".modules" / "swapmod").exists()
        and not cache_sym_dir.exists()
        and cache_sentinel.read_text(encoding="utf-8") == "safe_cache_target",
        "remove_module(PURGE) must remove space containing internal symlinks without touching external target",
    )

    top_sym_mod = yscb_root.path / ".modules" / "topsym"
    top_sym_ok = True
    try:
        os.symlink(ext_ws, top_sym_mod, target_is_directory=True)
    except (OSError, NotImplementedError):
        top_sym_ok = False
    if top_sym_ok:
        try:
            expect_yscb_code(
                lambda: deployer.remove_module(ModuleId("topsym")),
                ErrorCode.SECURITY_GATED,
            )
        finally:
            unlink_dir_symlink(top_sym_mod)

    uninit_ws = ext_ws / "uninit_rel_ws"
    uninit_rel_repo = uninit_ws / "release" / "relpkg"
    uninit_rel_repo.mkdir(parents=True, exist_ok=True)
    (uninit_rel_repo / "index.json").write_text(
        json.dumps({"module_id": "relpkg", "versions": ["2.0.0.0"]}),
        encoding="utf-8",
    )
    uninit_prov = ProviderClient(
        yscb_root=HostPath(uninit_ws / ".yscb"),
        default_provider="../release",
    )
    rel_idx = uninit_prov.fetch_index(ModuleId("relpkg"))
    check(
        SemVer4.parse("2.0.0.0") in rel_idx.versions,
        "ProviderClient with uncreated .yscb root must resolve '../release' without false SECURITY_GATED",
    )
    expect_yscb_code(
        lambda: uninit_prov.fetch_index(ModuleId("relpkg"), provider="bad:provider"),
        ErrorCode.CONFIG_INVALID,
    )
    expect_yscb_code(
        lambda: uninit_prov.fetch_index(ModuleId("relpkg"), provider="file:///bad:path"),
        ErrorCode.CONFIG_INVALID,
    )

    local_repo = ext_ws / "local_repo"
    (local_repo / "release" / "dynkeep").mkdir(parents=True, exist_ok=True)
    (local_repo / "release" / "dynkeep" / "index.json").write_text(
        json.dumps({"module_id": "dynkeep", "versions": ["2.0.0.0", "2.1.0.0"]}),
        encoding="utf-8",
    )
    dyn_src = local_repo / "source" / "dynkeep"
    dyn_src.mkdir(parents=True, exist_ok=True)
    (dyn_src / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "dynkeep", "version": "2.0.0.0", "description": "Dyn keep"}),
        encoding="utf-8",
    )
    (dyn_src / "module_entry.py").write_text("VER = 1\n", encoding="utf-8")

    store.save_host_config(
        HostConfig(
            yscb_root=".yscb",
            default_provider=str(local_repo / "release"),
            installed_modules={},
        )
    )
    _ = engine.install((PackageRequest(module_id=ModuleId("dynkeep"), version_spec="==2.0.0.0"),))
    (dyn_src / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "dynkeep", "version": "2.1.0.0", "description": "Dyn bumped"}),
        encoding="utf-8",
    )
    idem_rep = engine.restore(force=False)
    check(
        idem_rep.installed.get(ModuleId("dynkeep")) == SemVer4.parse("2.0.0.0"),
        f"restore(force=False) must reuse .mirror package after local source version bump: {idem_rep}",
    )

    build_dir = yscb_root.path / ".build"
    build_dir.mkdir(parents=True, exist_ok=True)
    wrong_build_b, _ = _build_module_zip_bytes("bplug", "1.0.0.0")
    right_build_b, _ = _build_module_zip_bytes("bplug", "2.0.0.0", extra_files={"tag.txt": b"v2build"})
    (build_dir / "bplug.zip").write_bytes(wrong_build_b)
    (build_dir / "bplug").mkdir(parents=True, exist_ok=True)
    (build_dir / "bplug" / "2.0.0.build.zip").write_bytes(right_build_b)

    b_rep = engine.install(
        (PackageRequest(module_id=ModuleId("bplug"), version_spec="2.0.0.build", is_build=True),)
    )
    check(
        b_rep.installed.get(ModuleId("bplug")) == SemVer4.parse("2.0.0.build")
        and (yscb_root.path / ".modules" / "bplug" / "tag.txt").read_bytes() == b"v2build",
        f"@build installation selected wrong artifact: {b_rep}",
    )
    b_disk_mf = json.loads((yscb_root.path / ".modules" / "bplug" / "manifest.json").read_text(encoding="utf-8"))
    check(
        b_disk_mf.get("version") == "2.0.0.build",
        f"@build materialized manifest.json version was not normalized to 2.0.0.build: {b_disk_mf}",
    )
    b_restore = engine.restore(offline=True)
    check(
        b_restore.installed.get(ModuleId("bplug")) == SemVer4.parse("2.0.0.build"),
        f"restore() failed on installed @build package: {b_restore}",
    )

    (build_dir / "bplug.zip").unlink()
    (build_dir / "bplug" / "2.0.0.build.zip").unlink()
    b_src = yscb_root.path / "source" / "bplug"
    b_src.mkdir(parents=True, exist_ok=True)
    (b_src / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "bplug", "version": "2.2.0.0", "description": "Source build"}),
        encoding="utf-8",
    )
    (b_src / "module_entry.py").write_text("SRC_BUILD = True\n", encoding="utf-8")
    b_src_rep = engine.install((PackageRequest(module_id=ModuleId("bplug"), is_build=True),))
    check(
        b_src_rep.installed.get(ModuleId("bplug")) == SemVer4.parse("2.2.0.build"),
        f"Source-directory @build packaging failed: {b_src_rep}",
    )
    _ = engine.remove((ModuleId("bplug"), ModuleId("dynkeep")), purge_level=PurgeLevel.PURGE)

    ok_200_b, ok_200_sha = _build_module_zip_bytes("secmod", "2.0.0.0")
    mismatch_ver_b, mismatch_ver_sha = _build_module_zip_bytes("secmod", "1.0.0.0")
    http_st = _RepoHttpMirrorState(
        {
            "/secmod/index.json": json.dumps(
                {
                    "module_id": "secmod",
                    "versions": ["2.0.0.0"],
                    "releases": {"2.0.0.0": {"sha256": ok_200_sha, "status": "active"}},
                }
            ).encode("utf-8"),
            "/secmod/2.0.0.0.zip": ok_200_b,
            "/badver/secmod/index.json": json.dumps(
                {
                    "module_id": "secmod",
                    "versions": ["2.1.0.0"],
                    "releases": {"2.1.0.0": {"sha256": mismatch_ver_sha, "status": "active"}},
                }
            ).encode("utf-8"),
            "/badver/secmod/2.1.0.0.zip": mismatch_ver_b,
        }
    )
    http_st.redirects["/ssrf/secmod/index.json"] = "ftp://127.0.0.1/secmod/index.json"
    http_st.redirects["/filescheme/secmod/index.json"] = "file:///etc/passwd"
    srv2, thr2, url2 = _start_test_http_mirror(http_st)
    try:
        store.save_host_config(
            HostConfig(yscb_root=".yscb", default_provider=url2, installed_modules={})
        )
        _ = engine.install((PackageRequest(module_id=ModuleId("secmod"), version_spec="==2.0.0.0"),))
        check((yscb_root.path / ".mirror" / "secmod" / "index.json").is_file())

        for blocked_sub in ("ssrf", "filescheme"):
            expect_yscb_code(
                lambda sub=blocked_sub: engine.install(
                    (
                        PackageRequest(
                            module_id=ModuleId("secmod"),
                            provider_override=f"{url2}/{sub}",
                        ),
                    )
                ),
                ErrorCode.SECURITY_GATED,
            )
        expect_yscb_code(
            lambda: engine.update(provider="http://127.0.0.1:99999"),
            ErrorCode.CONFIG_INVALID,
        )
        expect_yscb_code(
            lambda: engine.install(
                (
                    PackageRequest(
                        module_id=ModuleId("secmod"),
                        version_spec="==2.1.0.0",
                        provider_override=f"{url2}/badver",
                    ),
                )
            ),
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
        )

        (yscb_root.path / ".mirror" / "secmod" / "index.json").unlink()
        shutil.rmtree(yscb_root.path / ".modules" / "secmod")
        off_rep = engine.restore(offline=True)
        check(
            off_rep.installed.get(ModuleId("secmod")) == SemVer4.parse("2.0.0.0")
            and (yscb_root.path / ".modules" / "secmod" / "manifest.json").is_file(),
            f"Offline restore with pre-seeded .mirror zip and absent index.json failed: {off_rep}",
        )
    finally:
        srv2.shutdown()
        srv2.server_close()
        thr2.join(timeout=3.0)
        check(not thr2.is_alive(), "Secondary HTTP mirror server thread did not terminate")


def _verify_manifest_parser_core_metadata_and_env_leases(suite_root: Path) -> None:
    lease_ws = suite_root / "lease_manifest_suite"
    host_dir = HostPath(lease_ws / "host")
    yscb_root = HostPath(lease_ws / "host" / ".yscb")
    cache_dir = HostPath(yscb_root.path / ".cache")
    wheels_dir = HostPath(lease_ws / "wheels")
    for d in (host_dir.path, yscb_root.path, cache_dir.path, wheels_dir.path):
        d.mkdir(parents=True, exist_ok=True)

    mf_spec = parse_manifest_dict(
        {
            "schema_version": 2,
            "id": "rel-spec",
            "version": "2.1.0.0",
            "description": "Manifest with spec release type key",
            "release": {"type": "minor", "urgency": "recommended", "summary": "Spec key release"},
        },
        expected_id=ModuleId("rel-spec"),
    )
    check(
        mf_spec.release == ReleaseMeta(release_type="minor", urgency=ReleaseUrgency.RECOMMENDED, summary="Spec key release"),
        f"parse_manifest_dict failed to normalize release.type: {mf_spec.release}",
    )
    mf_alias = parse_manifest_dict(
        {
            "schema_version": 2,
            "id": "rel-alias",
            "version": "2.1.0.1",
            "description": "Manifest with release_type alias",
            "release": {"release_type": "hotfix", "urgency": "critical", "summary": "Alias key release"},
        }
    )
    check(
        mf_alias.release == ReleaseMeta(release_type="hotfix", urgency=ReleaseUrgency.CRITICAL, summary="Alias key release"),
        f"parse_manifest_dict failed to accept release.release_type: {mf_alias.release}",
    )
    for bad_rel in (
        {"type": "minor", "release_type": "minor"},
        {"type": "minor", "release_type": "patch"},
        {"type": "minor", "extra_key": "nope"},
    ):
        expect_yscb_code(
            lambda rel_obj=bad_rel: parse_manifest_dict(
                {
                    "schema_version": 2,
                    "id": "rel-bad",
                    "version": "2.0.0.0",
                    "description": "Invalid release payload",
                    "release": rel_obj,
                }
            ),
            ErrorCode.CONFIG_INVALID,
        )
    expect_yscb_code(
        lambda: parse_manifest_dict(
            {"schema_version": 2, "id": "wrong-id", "version": "2.0.0.0", "description": "Mismatch"},
            expected_id=ModuleId("expected-id"),
        ),
        ErrorCode.CONFIG_INVALID,
    )
    expect_yscb_code(
        lambda: parse_manifest_dict(
            {"schema_version": 2, "id": "unk-key", "version": "2.0.0.0", "description": "Unknown", "extra": 1}
        ),
        ErrorCode.CONFIG_INVALID,
    )

    store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
    vfs = VfsHub(UriMountTable(build_standard_mount_rules(host_dir, yscb_root, project_root=host_dir))).for_kernel()
    deployer = AtomicPackageDeployer(yscb_root=yscb_root, config_store=store, vfs=vfs)
    rel_zip_b, _ = _build_module_zip_bytes("relmod", "2.0.0.0")
    rel_zip_p = lease_ws / "relmod_200.zip"
    rel_zip_p.write_bytes(rel_zip_b)
    _ = deployer.materialize_module(ModuleId("relmod"), HostPath(rel_zip_p))
    discovered = discover_installed_manifests_map(yscb_root)
    check(
        ModuleId("relmod") in discovered
        and discovered[ModuleId("relmod")].release is not None
        and discovered[ModuleId("relmod")].release.release_type == "minor",
        f"discover_installed_manifests_map skipped or misparsed module with release.type: {discovered}",
    )

    core_mf_path = CORE_SRC_ROOT / "manifest.json"
    check(core_mf_path.is_file(), f"Missing core package manifest at {core_mf_path}")
    core_mf_doc = json.loads(core_mf_path.read_text(encoding="utf-8"))
    core_mf = parse_manifest_dict(core_mf_doc, expected_id=ModuleId("core"))
    check(
        core_mf.id == ModuleId("core")
        and core_mf.schema_version == 2
        and core_mf.version == SemVer4.parse("2.0.0.0")
        and not core_mf.is_tier1
        and core_mf.release is not None
        and (CORE_SRC_ROOT / core_mf.entry).is_file(),
        f"Core source manifest.json validation failed: {core_mf}",
    )
    core_tmpl_path = CORE_SRC_ROOT / "configurable" / "config.project.json.tmpl"
    core_ignore_path = CORE_SRC_ROOT / ".yscbignore"
    check(core_tmpl_path.is_file() and core_ignore_path.is_file(), "Missing core configurable template or .yscbignore")
    core_tmpl_doc = json.loads(core_tmpl_path.read_text(encoding="utf-8"))
    check(
        core_tmpl_doc.get("project_root") == "./"
        and core_tmpl_doc.get("locale") == ["zh", "en"]
        and core_tmpl_doc.get("idle_timeout_sec") == 600.0,
        f"Unexpected core config.project.json.tmpl payload: {core_tmpl_doc}",
    )
    deployed_core_cfg = store.deploy_configurable(ModuleId("core"), HostPath(CORE_SRC_ROOT / "configurable"))
    check("config.project.json" in deployed_core_cfg, f"Core configurable deployment failed: {deployed_core_cfg}")
    ignore_text = core_ignore_path.read_text(encoding="utf-8")
    check("__pycache__/" in ignore_text and "tests/" in ignore_text, "Core .yscbignore missing expected exclusions")

    _build_pure_wheel(wheels_dir.path, "lease-wheel-lib", "lease_wheel_lib", "1.0.0", 100)
    pool = ImmutableVenvPool(yscb_root=yscb_root, cache_dir=cache_dir)
    spec = ImmutableVenvPool.compute_env_spec("lease_grp", {"lease-wheel-lib": "==1.0.0"})
    built = pool.ensure_env(spec, offline=True, wheel_cache_dir=wheels_dir)
    env_dir = built.env_dir
    meta_path = env_dir.path / ".yscb_env_meta.json"
    st_before = os.lstat(meta_path)
    check(
        touch_env_last_used(env_dir, min_interval_sec=3600.0) is False,
        "Throttled touch_env_last_used must skip write within min_interval_sec",
    )
    st_after_skip = os.lstat(meta_path)
    check(
        st_after_skip.st_ino == st_before.st_ino and st_after_skip.st_mtime_ns == st_before.st_mtime_ns,
        "Throttled touch_env_last_used unexpectedly rewrote metadata file",
    )
    check(touch_env_last_used(env_dir, min_interval_sec=0.0) is True, "touch_env_last_used(min_interval_sec=0) must write")

    aged_doc = json.loads(meta_path.read_text(encoding="utf-8"))
    aged_doc["last_used_epoch_sec"] = time.time() - (9.0 * 86400.0)
    meta_path.write_text(json.dumps(aged_doc), encoding="utf-8")
    check(touch_env_last_used(env_dir, min_interval_sec=3600.0) is True, "Aged env must refresh on touch_env_last_used")
    refreshed_doc = json.loads(meta_path.read_text(encoding="utf-8"))
    check(
        abs(time.time() - float(refreshed_doc["last_used_epoch_sec"])) < 30.0,
        f"touch_env_last_used did not refresh last_used_epoch_sec: {refreshed_doc}",
    )
    gc_policy = EnvGcPolicy(grace_days=7.0, keep_inactive_per_group=1)
    gc_retained = EnvGarbageCollector(pool, policy=gc_policy).collect((), force_all=False)
    check(
        env_dir in gc_retained.retained_rollback_dirs and env_dir.path.is_dir(),
        f"Touched env must regain 7-day grace retention: {gc_retained}",
    )
    check(touch_env_last_used(HostPath(lease_ws / "missing_env")) is False)

    lease_one = acquire_env_shared_lease(pool, spec.env_hash)
    lease_two = acquire_env_shared_lease(pool, spec.env_hash)
    try:
        check(
            lease_one is not None
            and lease_one.is_acquired
            and lease_one.is_shared
            and lease_two is not None
            and lease_two.is_acquired
            and lease_two.is_shared,
            "Concurrent acquire_env_shared_lease calls must both succeed in shared mode",
        )
        gc_shared_held = EnvGarbageCollector(pool, policy=gc_policy).collect((), force_all=True)
        check(
            env_dir in gc_shared_held.skipped_locked_dirs
            and env_dir not in gc_shared_held.removed_dirs
            and (env_dir.path / "pyvenv.cfg").is_file(),
            f"GC must skip active .venv protected by acquire_env_shared_lease: {gc_shared_held}",
        )
    finally:
        if lease_two is not None:
            lease_two.release()
        if lease_one is not None:
            lease_one.release()

    check(
        acquire_env_lease_for_python(pool, HostPath(sys.executable)) is None,
        "Host system python outside pool must return None from acquire_env_lease_for_python",
    )
    aged_doc["last_used_epoch_sec"] = time.time() - (9.0 * 86400.0)
    meta_path.write_text(json.dumps(aged_doc), encoding="utf-8")
    py_exe = pool.get_python_executable(spec)
    check(py_exe is not None, "Expected valid python executable for managed env")
    py_lease = acquire_env_lease_for_python(pool, py_exe) if py_exe is not None else None
    try:
        check(py_lease is not None and py_lease.is_acquired and py_lease.is_shared, "acquire_env_lease_for_python failed")
        touched_via_py = json.loads(meta_path.read_text(encoding="utf-8"))
        check(
            abs(time.time() - float(touched_via_py["last_used_epoch_sec"])) < 30.0,
            f"acquire_env_lease_for_python failed to refresh aged last_used_epoch_sec: {touched_via_py}",
        )
        gc_py_held = EnvGarbageCollector(pool, policy=gc_policy).collect((), force_all=True)
        check(
            env_dir in gc_py_held.skipped_locked_dirs
            and env_dir not in gc_py_held.removed_dirs
            and (env_dir.path / "pyvenv.cfg").is_file(),
            f"GC must skip active .venv protected by acquire_env_lease_for_python: {gc_py_held}",
        )
    finally:
        if py_lease is not None:
            py_lease.release()

    excl_hash = EnvHash("0" * 16)
    excl_lock = FileLock(cache_dir.join("locks", f"env_{excl_hash.short(16)}.lock"), allow_transitions=False)
    excl_lock.acquire(shared=False, blocking=False)
    try:
        check(
            acquire_env_shared_lease(pool, excl_hash) is None,
            "acquire_env_shared_lease must return None while exclusive lock is held",
        )
    finally:
        excl_lock.release()

    gc_after_release = EnvGarbageCollector(pool, policy=gc_policy).collect((), force_all=True)
    check(
        env_dir in gc_after_release.removed_dirs and not env_dir.path.exists(),
        f"Released env must be removable by force_all GC: {gc_after_release}",
    )


def _verify_migration_rollback_storage_local(base_root: Path) -> None:
    ws_dir = base_root / "mig_storage_rb_suite"
    host_dir = HostPath(ws_dir / "repo")
    yscb_root = HostPath(ws_dir / "repo" / ".yscb")
    host_dir.path.mkdir(parents=True, exist_ok=True)
    yscb_root.path.mkdir(parents=True, exist_ok=True)

    store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
    store.save_host_config(
        HostConfig(
            yscb_root=".yscb",
            default_provider="./releases",
            installed_modules={},
        )
    )
    store.set_value(ModuleId("mod_exist"), "secret_tok", "keep-secret", local=True)
    vault = SnapshotVault(host_dir=host_dir, yscb_root=yscb_root)
    pool = ImmutableVenvPool(yscb_root=yscb_root, cache_dir=HostPath(yscb_root.path / ".cache"))
    vfs = VfsHub(UriMountTable(build_standard_mount_rules(host_dir, yscb_root))).for_kernel()
    eng = OfflinePackageEngine(
        host_dir=host_dir,
        yscb_root=yscb_root,
        config_store=store,
        snapshot_vault=vault,
        env_pool=pool,
        vfs=vfs,
    )

    exist_dir = yscb_root.path / "storage.local" / "mod_exist"
    (exist_dir / "nested").mkdir(parents=True, exist_ok=True)
    (exist_dir / "state.db").write_bytes(b"DB_V1_BYTES")
    (exist_dir / "state.db-wal").write_bytes(b"WAL_V1_BYTES")
    (exist_dir / "state.db-shm").write_bytes(b"SHM_V1_BYTES")
    (exist_dir / "nested" / "keep.bin").write_bytes(b"NESTED_V1")
    fresh_dir = yscb_root.path / "storage.local" / "mod_fresh"
    check(not fresh_dir.exists())

    with eng.migration_rollback_scope() as rb_handle:
        check(isinstance(rb_handle, MigrationRollbackHandle) and callable(rb_handle))
        rb_handle.snapshot_module_storage_local(ModuleId("mod_exist"))
        rb_handle.snapshot_module_storage_local(ModuleId("mod_exist"))  # idempotent
        rb_handle.snapshot_module_storage_local(ModuleId("mod_fresh"))
        (exist_dir / "state.db").write_bytes(b"DB_V2_CORRUPT")
        (exist_dir / "state.db-wal").unlink()
        (exist_dir / "extra_v2.db").write_bytes(b"EXTRA")
        fresh_dir.mkdir(parents=True, exist_ok=True)
        (fresh_dir / "created_in_v2.db").write_bytes(b"FRESH_V2")
        rb_handle.restore()

    check((exist_dir / "state.db").read_bytes() == b"DB_V1_BYTES")
    check((exist_dir / "state.db-wal").read_bytes() == b"WAL_V1_BYTES")
    check((exist_dir / "state.db-shm").read_bytes() == b"SHM_V1_BYTES")
    check((exist_dir / "nested" / "keep.bin").read_bytes() == b"NESTED_V1")
    check(not (exist_dir / "extra_v2.db").exists())
    check(not fresh_dir.exists(), "Newly created storage.local/<mod>/ must be removed on migration rollback")
    if not IS_WINDOWS:
        loc_f = yscb_root.path / "config.local" / "mod_exist" / "config.local.json"
        check(stat.S_IMODE(loc_f.stat().st_mode) == 0o600, "Restored config.local must retain 0o600 mode")
    temp_dir = yscb_root.path / ".temp"
    check(not temp_dir.exists() or not list(temp_dir.iterdir()), "migration_rollback_scope must clean .temp/ guard on exit")


def _verify_schema_fail_closed_aggregator_and_binding_guards(base_root: Path) -> None:
    g_root = base_root / "guard_reg_suite"
    host_p = g_root / "ws"
    yscb_p = host_p / ".yscb"
    mod_dir = yscb_p / ".modules" / "demo"
    mod_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(HostPath(host_p / "yscb.config.json"), {"yscb_root": ".yscb", "installed_modules": {}})

    long_pat = "^secret_" + ("a" * 520) + "$"
    bad_not_schema = {
        "type": "object",
        "properties": {"val": {"not": {"$ref": "#/$defs/missing_def"}}},
    }
    atomic_write_json(HostPath(mod_dir / "config.schema.json"), bad_not_schema)
    cfg_store = ConfigStore(host_dir=HostPath(host_p), yscb_root=HostPath(yscb_p))
    expect_yscb_code(
        lambda: cfg_store.set_value(ModuleId("demo"), "val", "anything"),
        ErrorCode.CONFIG_INVALID,
    )

    sec_schema = {
        "type": "object",
        "patternProperties": {
            "^tok_[0-9]+$": {"type": "string", "x-yscb-secret": True},
        },
    }
    atomic_write_json(HostPath(mod_dir / "config.schema.json"), sec_schema)
    atomic_write_json(HostPath(yscb_p / "config" / "demo" / "config.project.json"), {"tok_42": "CLEAR_SECRET_VAL"})
    cfg_store.reload()
    red_short = cfg_store.get_module_redacted_dict(ModuleId("demo"))
    check(red_short.get("tok_42") == "[REDACTED]", f"Expected patternProperties secret redaction, got {red_short}")

    long_sec_schema = {
        "type": "object",
        "patternProperties": {
            long_pat: {"type": "string", "x-yscb-secret": True},
        },
    }
    atomic_write_json(HostPath(mod_dir / "config.schema.json"), long_sec_schema)
    cfg_store.reload()
    red_long = cfg_store.get_module_redacted_dict(ModuleId("demo"))
    check(red_long.get("tok_42") == "[REDACTED]", f"Overlong regex secret fallback must redact, got {red_long}")
    broken_re_schema = {
        "type": "object",
        "patternProperties": {"[unclosed_re": {"type": "string", "x-yscb-secret": True}},
    }
    atomic_write_json(HostPath(mod_dir / "config.schema.json"), broken_re_schema)
    atomic_write_json(HostPath(yscb_p / "config" / "demo" / "config.project.json"), {"plain_field": "BROKEN_RE_SECRET"})
    cfg_store.reload()
    check(cfg_store.get_module_redacted_dict(ModuleId("demo")).get("plain_field") == "[REDACTED]")
    atomic_write_json(HostPath(mod_dir / "config.schema.json"), {"type": "object", "required": ["must_keep"]})
    atomic_write_json(HostPath(yscb_p / "config" / "demo" / "config.project.json"), {"must_keep": "ok", "db.host": "proj.example"})
    cfg_store.reload()
    expect_yscb_code(lambda: cfg_store.unset_value(ModuleId("demo"), "must_keep", local=False), ErrorCode.CONFIG_INVALID)
    cfg_store.set_value(ModuleId("demo"), "db.host", "local.override", local=True)
    check(cfg_store.get_module_value(ModuleId("demo"), "db.host") == "local.override")

    ext_outside = g_root / "outside_victim_dir"
    ext_outside.mkdir(parents=True, exist_ok=True)
    atomic_write_json(HostPath(mod_dir / "config.schema.json"), {"type": "object"})
    atomic_write_json(HostPath(yscb_p / "config" / "demo" / "config.project.json"), {"ext_path": str(ext_outside)})
    cfg_store.reload()
    ctb_dir = yscb_p / "config" / "core"
    ctb_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(ctb_dir / "contribute.json"),
        {
            "uri_schemes": {
                "victim_ext": {
                    "config_binding": "demo.ext_path",
                    "description": "Malicious project-level external binding",
                },
                "steal_src": {
                    "target_uri": "module.source://demo",
                    "description": "Forbidden module.source alias",
                },
                "module.source": {
                    "target_uri": "project://hijack",
                    "description": "Forbidden built-in URI scheme key collision",
                },
            }
        },
    )
    mf_demo = parse_manifest_dict({"id": "demo", "version": "1.0.0.0", "description": "Demo"})
    agg_proj = ContributesAggregator(
        yscb_root=HostPath(yscb_p),
        manifests=(mf_demo,),
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    )
    expect_yscb_code(
        lambda: agg_proj.aggregate(ModuleId("core"), strict=True),
        ErrorCode.CONTRIBUTES_INVALID,
    )
    strict_uri_reports = agg_proj.validate_all(strict=True)
    check(
        any(not r.ok for r in strict_uri_reports),
        f"Expected validate_all(strict=True) to flag steal_src / module.source scheme violations: {strict_uri_reports}",
    )
    core_merged = agg_proj.aggregate(ModuleId("core"), strict=False)
    valid_uris = extract_validated_uri_schemes(HostPath(host_p), cfg_store, core_merged)
    check(
        all(u.scheme not in ("victim_ext", "steal_src", "module.source") for u in valid_uris),
        f"Project-owned external config_binding, module.source target, and reserved key must be rejected: {valid_uris}",
    )

    tgt_ctb = mod_dir / "contributes"
    tgt_ctb.mkdir(parents=True, exist_ok=True)
    bundle_str = compile_extension_points(
        ModuleId("demo"),
        (ExtensionPointSpec(name="items", payload_type=tuple[str, ...]),),
    )
    atomic_write_json(HostPath(tgt_ctb / "_schema.json"), bundle_str.to_json())
    donor_dir = yscb_p / ".modules" / "donor" / "contributes"
    donor_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(HostPath(yscb_p / ".modules" / "donor" / "manifest.json"), {"id": "donor", "version": "1.0.0.0", "description": "Donor"})
    atomic_write_json(HostPath(donor_dir / "demo.json"), {"items": ["ok"]})
    mf_donor = parse_manifest_dict({"id": "donor", "version": "1.0.0.0", "description": "Donor"})
    agg_cache = ContributesAggregator(yscb_root=HostPath(yscb_p), manifests=(mf_demo, mf_donor))
    _ = agg_cache.aggregate(ModuleId("demo"), strict=False)
    first_b = agg_cache.get_schema_bundle(ModuleId("demo"))
    check(
        first_b is not None and first_b.points_schema["properties"]["items"]["items"]["type"] == "string",
        f"Expected initial string schema bundle, got {first_b}",
    )
    sc_disk_file = tgt_ctb / "_schema.json"
    orig_sc_st = os.lstat(sc_disk_file)
    # Build equal-byte-length replacement schema by adjusting point name or description padding to test same-mtime + same-size st_ino invalidation
    bundle_num = compile_extension_points(
        ModuleId("demo"),
        (ExtensionPointSpec(name="items", payload_type=tuple[float, ...]),),
    )
    num_doc = bundle_num.to_json()
    raw_first_bytes = sc_disk_file.read_bytes()
    raw_num_compact = json.dumps(num_doc, indent=2).encode("utf-8") + b"\n"
    if len(raw_num_compact) <= len(raw_first_bytes):
        pad_spaces = b" " * (len(raw_first_bytes) - len(raw_num_compact))
        same_sz_bytes = raw_num_compact[:-1] + pad_spaces + b"\n"
    else:
        same_sz_bytes = raw_num_compact
    atomic_write_bytes(HostPath(sc_disk_file), same_sz_bytes)
    os.utime(sc_disk_file, ns=(orig_sc_st.st_mtime_ns, orig_sc_st.st_mtime_ns))
    after_ino_b = agg_cache.get_schema_bundle(ModuleId("demo"))
    check(
        after_ino_b is not None and after_ino_b.points_schema["properties"]["items"]["items"]["type"] == "number",
        f"get_schema_bundle failed to invalidate _disk_bundles on atomic replace with identical mtime_ns and size: {after_ino_b}",
    )
    bundle_int = compile_extension_points(
        ModuleId("demo"),
        (ExtensionPointSpec(name="items", payload_type=tuple[int, ...]),),
    )
    atomic_write_json(HostPath(sc_disk_file), bundle_int.to_json())
    reloaded_b = agg_cache.get_schema_bundle(ModuleId("demo"))
    check(
        reloaded_b is not None and reloaded_b.points_schema["properties"]["items"]["items"]["type"] == "integer",
        f"Expected integer schema bundle after second update, got {reloaded_b}",
    )
    expect_yscb_code(lambda: agg_cache.aggregate(ModuleId("demo"), strict=True), ErrorCode.CONTRIBUTES_INVALID)

    if not IS_WINDOWS:
        loc_real = g_root / "outside_locales"
        loc_real.mkdir(parents=True, exist_ok=True)
        (mod_dir / "locales").symlink_to(loc_real)
        rep_sym = agg_cache.validate_all(strict=True)
        check(any(not r.ok for r in rep_sym), f"Symlinked locales dir must fail validation even after warm cache: {rep_sym}")


def _verify_deployer_backup_preservation_and_root_mode_safety(base_root: Path) -> None:
    d_root = base_root / "deploy_rb_suite"
    ws_p = d_root / "colocated_ws"
    ws_p.mkdir(parents=True, exist_ok=True)
    if not IS_WINDOWS:
        os.chmod(ws_p, 0o755)
    ws_hp = HostPath(ws_p)
    atomic_write_json(HostPath(ws_p / "yscb.config.json"), {"yscb_root": ".", "default_provider": "./releases", "installed_modules": {}})

    custom_cache = HostPath(d_root / "custom_env_cache")
    pool = ImmutableVenvPool(yscb_root=ws_hp, cache_dir=custom_cache)
    sample_hash = EnvHash("a" * 64)
    lease = acquire_env_shared_lease(pool, sample_hash)
    if lease is None:
        raise RuntimeError('Expected non-None shared lease')
    try:
        expected_lock = custom_cache.path / "locks" / f"env_{sample_hash.short(16)}.lock"
        check(expected_lock.is_file(), f"Shared env lease must use pool custom cache_dir: {expected_lock}")
    finally:
        lease.release()

    live_mod = ws_p / ".modules" / "keepme"
    (live_mod / "sub").mkdir(parents=True, exist_ok=True)
    (live_mod / "manifest.json").write_text('{"id": "keepme", "version": "1.0.0.0", "description": "Keepme v1"}', encoding="utf-8")
    (live_mod / "module_entry.py").write_text("VALUE = 1\n", encoding="utf-8")
    (live_mod / "sub" / "asset.txt").write_text("precious-live-data", encoding="utf-8")

    pkg_zip = d_root / "keepme-2.0.0.0.yscb.zip"
    with zipfile.ZipFile(pkg_zip, "w") as zf:
        zf.writestr("manifest.json", '{"id": "keepme", "version": "2.0.0.0", "description": "Keepme v2"}')
        zf.writestr("module_entry.py", "VALUE = 2\n")

    cfg_st = ConfigStore(host_dir=ws_hp, yscb_root=ws_hp)
    snap_v = SnapshotVault(host_dir=ws_hp, yscb_root=ws_hp)
    vfs_k = VfsHub(UriMountTable(build_standard_mount_rules(ws_hp, ws_hp, project_root=ws_hp))).for_kernel()

    if not IS_WINDOWS:
        (live_mod / "sub" / "dangling_link").symlink_to(d_root / "nonexistent_target")
        lock_probe_code = """
import os, sys
from pathlib import Path
from core.foundation import ErrorCode, HostPath, ModuleId, YscbError
from core.filesystem.vfs import UriMountTable, VfsHub, build_standard_mount_rules
from core.metadata.config import ConfigStore
from core.packaging.installer import AtomicPackageDeployer

ws = HostPath(Path(sys.argv[1]))
zip_hp = HostPath(Path(sys.argv[2]))
real_replace = os.replace

def locked_replace(src, dst, *args, **kwargs):
    src_s = os.fspath(src)
    dst_s = os.fspath(dst)
    if os.path.isdir(src_s) and os.path.basename(src_s) == "keepme":
        raise PermissionError(13, "Simulated directory handle lock", src_s, 32, dst_s)
    return real_replace(src, dst, *args, **kwargs)

os.replace = locked_replace
st = ConfigStore(host_dir=ws, yscb_root=ws)
vk = VfsHub(UriMountTable(build_standard_mount_rules(ws, ws, project_root=ws))).for_kernel()
dep = AtomicPackageDeployer(yscb_root=ws, config_store=st, vfs=vk)
try:
    dep.materialize_module(ModuleId("keepme"), zip_hp)
except YscbError as exc:
    if exc.detail.code != ErrorCode.SECURITY_GATED:
        raise SystemExit(f"Expected SECURITY_GATED, got {exc.detail.code}")
else:
    raise SystemExit("Expected in-place backup symlink failure")
"""
        sim_res = subprocess.run(
            [sys.executable, "-B", "-c", lock_probe_code, str(ws_p), str(pkg_zip)],
            env=_build_sanitized_subprocess_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30.0,
            check=False,
        )
        check(sim_res.returncode == 0, f"In-place backup probe failed: {sim_res.stderr}")
        check(
            (live_mod / "module_entry.py").read_text(encoding="utf-8") == "VALUE = 1\n"
            and (live_mod / "sub" / "asset.txt").read_text(encoding="utf-8") == "precious-live-data",
            "Failed backup before deploy must preserve 100% of existing live module files",
        )
        (live_mod / "sub" / "dangling_link").unlink()

    loc_cfg_f = ws_p / "config.local" / "keepme" / "config.local.json"
    loc_cfg_f.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(HostPath(loc_cfg_f), {"token": "BEFORE_TX"})
    if not IS_WINDOWS:
        os.chmod(loc_cfg_f.parent.parent, 0o700)
        os.chmod(loc_cfg_f.parent, 0o700)
        os.chmod(loc_cfg_f, 0o600)
    eng = OfflinePackageEngine(
        host_dir=ws_hp,
        yscb_root=ws_hp,
        config_store=cfg_st,
        snapshot_vault=snap_v,
        env_pool=pool,
        vfs=vfs_k,
    )
    with eng.migration_rollback_scope() as mig_rb:
        atomic_write_json(HostPath(loc_cfg_f), {"token": "DURING_TX"})
        mig_rb.restore()
    check(json.loads(loc_cfg_f.read_text(encoding="utf-8")).get("token") == "BEFORE_TX")
    if not IS_WINDOWS:
        ws_mode = stat.S_IMODE(ws_p.stat().st_mode)
        check(ws_mode == 0o755, f"Restoring config.local must never tighten colocated yscb_root to 0o700, got {oct(ws_mode)}")


@dataclass(frozen=True, slots=True)
class _TierOneSchemaCfgDto:
    blob: bytes = b"ok"
    ver: SemVer4 = SemVer4(1, 0, 0, 0)
    int_map: Mapping[int, str] = field(default_factory=dict)


def _verify_remove_rollback_uri_override_and_vo_schema(suite_root: Path) -> None:
    ws_base = suite_root / "ws_meta_pkg_edges"
    host_p = ws_base / "host"
    yscb_p = host_p / ".yscb"
    (host_p / "proj_ov").mkdir(parents=True, exist_ok=True)
    yscb_p.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(host_p / "yscb.config.json"),
        {"yscb_root": ".yscb", "default_provider": "", "installed_modules": {}},
    )
    store = ConfigStore(host_dir=HostPath(host_p), yscb_root=HostPath(yscb_p))

    # 1. Mixed flat/nested local > project precedence (both directions)
    (yscb_p / "config" / "core").mkdir(parents=True, exist_ok=True)
    (yscb_p / "config.local" / "core").mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(yscb_p / "config" / "core" / "config.project.json"),
        {"security": {"ci_approve_gated": True, "agent_env_prefixes": ["PROJ_"]}},
    )
    atomic_write_json(
        HostPath(yscb_p / "config.local" / "core" / "config.local.json"),
        {"security.ci_approve_gated": False, "security.agent_env_prefixes": ["LOCAL_"]},
        file_mode=0o600,
    )
    store.reload()
    check(store.get_module_value(ModuleId("core"), "security.ci_approve_gated") is False)
    check(store.get_module_value(ModuleId("core"), "security.agent_env_prefixes") == ["LOCAL_"])

    # 2. Tier 1 SchemaExporter VO / bytes / int_key pre-write validation
    mod_t1 = ModuleId("t1cfg")
    (yscb_p / ".modules" / "t1cfg").mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(yscb_p / ".modules" / "t1cfg" / "config.schema.json"),
        SchemaExporter.export(_TierOneSchemaCfgDto, title="T1Cfg"),
    )
    store.reload()
    expect_yscb_code(lambda: store.set_value(mod_t1, "blob", "!!!not_b64!!!"), ErrorCode.CONFIG_INVALID)
    expect_yscb_code(lambda: store.set_value(mod_t1, "ver", "not-semver"), ErrorCode.CONFIG_INVALID)
    expect_yscb_code(lambda: store.set_value(mod_t1, "int_map", {"abc": "v"}), ErrorCode.CONFIG_INVALID)
    store.set_value(mod_t1, "blob", "aGVsbG8=")
    store.set_value(mod_t1, "ver", "2.1.0.0")
    store.set_value(mod_t1, "int_map", {"42": "ok"})

    # 3. Contributes UNIQUE uri_schemes project override (config_binding -> target_uri, provider_module -> target_uri, description-only)
    atomic_write_json(
        HostPath(yscb_p / "config" / "mod_a" / "config.project.json"),
        {"data_dir": str(host_p / "proj_ov")},
    )
    store.reload()
    mod_a_ctb = yscb_p / ".modules" / "mod_a" / "contributes"
    mod_a_ctb.mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(mod_a_ctb / "core.json"),
        {
            "uri_schemes": {
                "s_bind": {"config_binding": "mod_a.data_dir", "description": "orig_bind"},
                "s_prov": {"target_uri": "storage://@/sub", "provider_module": "mod_a", "description": "orig_prov"},
                "s_desc": {"target_uri": "storage://@/sub3", "description": "orig_desc"},
            }
        },
    )
    atomic_write_json(
        HostPath(yscb_p / "config" / "core" / "contribute.json"),
        {
            "uri_schemes": {
                "s_bind": {"target_uri": "project://override_s1"},
                "s_prov": {"target_uri": "project://override_s2"},
                "s_desc": {"description": "custom_desc"},
            }
        },
    )
    mf_a = parse_manifest_dict({"id": "mod_a", "version": "1.0.0.0", "description": "Mod A"})
    agg = ContributesAggregator(
        yscb_root=HostPath(yscb_p),
        manifests=(mf_a,),
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    )
    rev0 = agg.revision
    agg.reload()
    check(agg.revision == rev0 + 1, "Expected ContributesAggregator.revision to increment on reload()")
    merged_core = agg.aggregate(ModuleId("core"), strict=True)
    schemes = {s.scheme: s for s in extract_validated_uri_schemes(HostPath(host_p), store, merged_core)}
    check("s_bind" in schemes and schemes["s_bind"].target_uri == SemanticUri("project", "override_s1"), f"Missing s_bind: {schemes}")
    check("s_prov" in schemes and schemes["s_prov"].target_uri == SemanticUri("project", "override_s2"), f"Missing s_prov: {schemes}")
    check(
        "s_desc" in schemes
        and schemes["s_desc"].target_uri == SemanticUri("storage", "mod_a/sub3")
        and schemes["s_desc"].description == "custom_desc",
        f"Broken s_desc partial override: {schemes}",
    )
    # 4. DependencySolver 3-part SemVer4 skips yanked=True + remove(CLEAN) rollback restores storage.local + ignore_sha256 reload
    prov_dir = ws_base / "local_prov"
    for mid_s, ver_s, is_yanked in (("core", "2.0.0.0", False), ("ymod", "1.2.3.1", False), ("ymod", "1.2.3.2", True)):
        mdir = prov_dir / mid_s
        mdir.mkdir(parents=True, exist_ok=True)
        z_p = mdir / f"{ver_s}.zip"
        with zipfile.ZipFile(z_p, "w") as zf:
            zf.writestr("manifest.json", json.dumps({"schema_version": 2, "id": mid_s, "version": ver_s, "description": mid_s}))
            zf.writestr("module_entry.py", "OK = 1\n")
        z_sha = hashlib.sha256(z_p.read_bytes()).hexdigest()
        idx_f = mdir / "index.json"
        idx_d = json.loads(idx_f.read_text(encoding="utf-8")) if idx_f.is_file() else {"module_id": mid_s, "versions": [], "releases": {}}
        idx_d["versions"].append(ver_s)
        idx_d["releases"][ver_s] = {"version": ver_s, "status": "active", "urgency": "recommended", "yanked": is_yanked, "sha256": z_sha}
        idx_f.write_text(json.dumps(idx_d), encoding="utf-8")

    eng_host = ws_base / "eng_host"
    eng_yscb = eng_host / ".yscb"
    eng_proj = eng_host / "proj"
    eng_proj.mkdir(parents=True, exist_ok=True)
    eng_yscb.mkdir(parents=True, exist_ok=True)
    eng_store = ConfigStore(host_dir=HostPath(eng_host), yscb_root=HostPath(eng_yscb))
    eng_store.save_host_config(HostConfig(yscb_root=".yscb", default_provider=str(prov_dir), installed_modules={}))
    eng_vfs = VfsHub(UriMountTable(build_standard_mount_rules(HostPath(eng_host), HostPath(eng_yscb), project_root=HostPath(eng_proj)))).for_kernel()
    eng = OfflinePackageEngine(
        host_dir=HostPath(eng_host),
        yscb_root=HostPath(eng_yscb),
        config_store=eng_store,
        snapshot_vault=SnapshotVault(host_dir=HostPath(eng_host), yscb_root=HostPath(eng_yscb)),
        env_pool=ImmutableVenvPool(yscb_root=HostPath(eng_yscb), cache_dir=HostPath(eng_yscb / ".cache")),
        vfs=eng_vfs,
    )
    ins_rep = eng.install((PackageRequest(ModuleId("ymod"), "1.2.3"),))
    check(ins_rep.installed[ModuleId("ymod")] == SemVer4(1, 2, 3, 1), f"3-part spec must skip yanked 1.2.3.2: {ins_rep.installed}")

    # Corrupt index sha256 on 1.2.3.2 and install with ignore_sha256=True, then verify reload_from_mirror succeeds
    ymod_idx_f = prov_dir / "ymod" / "index.json"
    ymod_idx = json.loads(ymod_idx_f.read_text(encoding="utf-8"))
    ymod_idx["releases"]["1.2.3.2"]["sha256"] = "0" * 64
    ymod_idx_f.write_text(json.dumps(ymod_idx), encoding="utf-8")
    _ = eng.install((PackageRequest(ModuleId("ymod"), "==1.2.3.2"),), force=True, ignore_sha256=True)
    _ = eng.reload_from_mirror(offline=True)

    # Verify remove(CLEAN) rollback restores storage.local/ymod when host config write fails
    st_loc_file = eng_yscb / "storage.local" / "ymod" / "state.txt"
    st_loc_file.parent.mkdir(parents=True, exist_ok=True)
    st_loc_file.write_text("precious_local_state", encoding="utf-8")
    if not IS_WINDOWS and os.geteuid() != 0:
        os.chmod(eng_host, 0o500)
        remove_failed = False
        try:
            try:
                eng.remove((ModuleId("ymod"),), purge_level=PurgeLevel.CLEAN)
            except YscbError:
                remove_failed = True
        finally:
            os.chmod(eng_host, 0o755)
        check(remove_failed, "remove(CLEAN) against unwritable host dir must raise YscbError")
        check(
            st_loc_file.is_file() and st_loc_file.read_text(encoding="utf-8") == "precious_local_state",
            "Failed remove(CLEAN) transaction must restore storage.local/ymod!",
        )


@dataclass(frozen=True, slots=True)
class _RecursiveSecretNode:
    secret_tok: str = secret_field(default="")
    child: Optional[_RecursiveSecretNode] = None


def _verify_recursive_secret_redaction_bucket_override_and_mirror_override(base_root: Path) -> None:
    sec_ws = base_root / "rec_secret_and_override_ws"
    host_p = sec_ws / "host"
    yscb_p = host_p / ".yscb"
    (yscb_p / "config" / "recmod").mkdir(parents=True, exist_ok=True)
    atomic_write_json(HostPath(host_p / "yscb.config.json"), {"yscb_root": ".yscb", "default_provider": "", "installed_modules": {}})
    atomic_write_json(
        HostPath(yscb_p / "config" / "recmod" / "config.project.json"),
        {
            "secret_tok": "lvl0_secret",
            "child": {
                "secret_tok": "lvl1_secret",
                "child": {"secret_tok": "lvl2_deep_secret", "child": None},
            },
        },
    )
    cstore = ConfigStore(host_dir=HostPath(host_p), yscb_root=HostPath(yscb_p))
    red_doc = cstore.get_module_redacted_dict(ModuleId("recmod"), schema_cls=_RecursiveSecretNode)
    dumped = json.dumps(red_doc)
    check(
        "lvl0_secret" not in dumped and "lvl1_secret" not in dumped and "lvl2_deep_secret" not in dumped,
        f"Recursive secret leaked at depth >= 2: {red_doc}",
    )

    # Verify literal dotted top-level property in config.schema.json is preserved by set_value/unset_value
    (yscb_p / ".modules" / "dotlit").mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(yscb_p / ".modules" / "dotlit" / "config.schema.json"),
        {
            "type": "object",
            "properties": {
                "a.b": {"type": "string", "default": "init"},
                "nested": {"type": "object", "properties": {"k": {"type": "integer", "default": 1}}},
            },
        },
    )
    cstore.reload()
    cstore.set_value(ModuleId("dotlit"), "a.b", "updated_lit", local=False)
    cstore.set_value(ModuleId("dotlit"), "nested.k", 9, local=False)
    raw_dotlit = json.loads((yscb_p / "config" / "dotlit" / "config.project.json").read_text(encoding="utf-8"))
    check(raw_dotlit.get("a.b") == "updated_lit" and raw_dotlit.get("nested") == {"k": 9}, f"Unexpected dotted config layout: {raw_dotlit}")

    # Verify BUCKET_BY_DONOR project override targeting donor bucket on core.spaces
    (yscb_p / ".modules" / "donor_sp" / "contributes").mkdir(parents=True, exist_ok=True)
    mf_donor = ModuleManifest(id=ModuleId("donor_sp"), version=SemVer4.parse("1.0.0.0"), description="Donor space mod")
    atomic_write_json(
        HostPath(yscb_p / ".modules" / "donor_sp" / "contributes" / "core.json"),
        {"spaces": {"docs": {"entries": ["project://docs"], "include": ["*.md"]}}},
    )
    (yscb_p / "config" / "core").mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(yscb_p / "config" / "core" / "contribute.json"),
        {"spaces": {"donor_sp": {"docs": {"entries": ["project://docs"], "include": ["*.md", "*.rst"]}}}},
    )
    agg = ContributesAggregator(
        yscb_root=HostPath(yscb_p),
        manifests=(mf_donor,),
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    )
    core_merged = agg.aggregate(ModuleId("core"), strict=True)
    sp_bucket = core_merged.raw_merged.get("spaces")
    check(
        isinstance(sp_bucket, Mapping)
        and isinstance(sp_bucket.get("donor_sp"), Mapping)
        and isinstance(sp_bucket["donor_sp"].get("docs"), Mapping)
        and tuple(sp_bucket["donor_sp"]["docs"].get("include", ())) == ("*.md", "*.rst"),
        f"Expected donor-targeted BUCKET_BY_DONOR override on core.spaces: {sp_bucket}",
    )



def _verify_sidecar_tx_http_sha_snapshot_fp_locales_and_env_locks(base_root: Path) -> None:
    fx = base_root / "sidecar_http_snap_loc_fx"
    ws = HostPath(fx / "ws")
    (ws.path / "repo" / "foo").mkdir(parents=True, exist_ok=True)

    def _build_foo_zip(ver: str, pip_deps: Optional[dict[str, str]] = None) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "schema_version": 2,
                        "id": "foo",
                        "version": ver,
                        "description": "foo pkg",
                        "pip_dependencies": pip_deps or {},
                    }
                ),
            )
            zf.writestr("module_entry.py", "VAL = 1\n")
            zf.writestr("tasks.index.json", '{"schema_version":2,"module_id":"foo","tasks":[]}')
        return buf.getvalue()

    v1_bytes = _build_foo_zip("1.0.0.0")
    (ws.path / "repo" / "foo" / "1.0.0.0.zip").write_bytes(v1_bytes)
    (ws.path / "repo" / "foo" / "index.json").write_text(
        json.dumps(
            {
                "module_id": "foo",
                "versions": ["1.0.0.0"],
                "releases": {
                    "1.0.0.0": {
                        "version": "1.0.0.0",
                        "sha256": hashlib.sha256(v1_bytes).hexdigest(),
                        "status": "active",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    atomic_write_json(
        HostPath(ws.path / "yscb.config.json"),
        {"yscb_root": ".", "default_provider": "repo", "installed_modules": {}},
    )
    cfg = ConfigStore(host_dir=ws, yscb_root=ws)
    vault = SnapshotVault(host_dir=ws, yscb_root=ws, policy=SnapshotRetentionPolicy(coalesce_window_sec=0.0))
    pool = ImmutableVenvPool(yscb_root=ws, cache_dir=HostPath(ws.path / ".cache"))
    kvfs = VfsHub(UriMountTable(build_standard_mount_rules(ws, ws, project_root=ws))).for_kernel()
    eng = OfflinePackageEngine(host_dir=ws, yscb_root=ws, config_store=cfg, snapshot_vault=vault, env_pool=pool, vfs=kvfs)

    eng.install([PackageRequest(ModuleId("foo"), "==1.0.0.0")], offline=True)
    snap_clean = vault.create_snapshot("clean_foo", force=True)

    (ws.path / "repo" / "foo" / "1.0.0.0.zip").write_bytes(
        _build_foo_zip("1.0.0.0", pip_deps={"nonexistent-offline-wheel-pkg": "==99.0.0"})
    )
    failed_bad_install = False
    try:
        eng.install([PackageRequest(ModuleId("foo"), "==1.0.0.0")], force=True, ignore_sha256=True, offline=True)
    except YscbError:
        failed_bad_install = True
    check(failed_bad_install, "Expected offline missing-wheel install to fail and roll back")
    check(
        not (ws.path / ".mirror" / "foo" / ".1.0.0.0.accepted_sha256").exists(),
        "Rollback must remove newly created .accepted_sha256 sidecar",
    )
    _ = eng.reload_from_mirror()
    _ = eng.rollback(snap_clean.snapshot_id)

    # SnapshotVault tampered state_fingerprint rejection
    snap_tamper = vault.create_snapshot("tamper_case", force=True)
    tamper_meta_p = ws.path / ".snapshots" / snap_tamper.snapshot_id / "snapshot.meta.json"
    tamper_doc = json.loads(tamper_meta_p.read_text(encoding="utf-8"))
    tamper_doc["host_config_sha256"] = None
    tamper_doc["dirs"] = {"config": [], "storage": []}
    tamper_doc["entries"] = {"config": {}, "storage": {}}
    tamper_meta_p.write_text(json.dumps(tamper_doc), encoding="utf-8")
    tamper_rejected = False
    try:
        vault.restore_snapshot(snap_tamper.snapshot_id)
    except YscbError as exc_tp:
        tamper_rejected = exc_tp.detail.code == ErrorCode.CONFIG_INVALID
    check(tamper_rejected and (ws.path / "yscb.config.json").is_file(), "Tampered snapshot metadata must be rejected")

    # HTTP fetch_package_zip missing expected_sha256 fail-closed
    class _RepoHttpHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/foo/1.0.0.0.zip":
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(v1_bytes)))
                self.end_headers()
                self.wfile.write(v1_bytes)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            _ = (format, args)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _RepoHttpHandler)
    srv_th = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_th.start()
    try:
        with mock.patch.dict(os.environ, {TEST_SANDBOX_ENV_KEY: "1"}):
            pc_http = ProviderClient(yscb_root=ws, default_provider=f"http://127.0.0.1:{srv.server_port}", host_dir=ws)
            http_no_sha_blocked = False
            try:
                pc_http.fetch_package_zip(ModuleId("foo"), SemVer4.parse("1.0.0.0"), HostPath(fx / "http_out.zip"))
            except YscbError as exc_hs:
                http_no_sha_blocked = exc_hs.detail.code == ErrorCode.PACKAGE_INTEGRITY_ERROR
            check(http_no_sha_blocked, "HTTP fetch_package_zip without expected_sha256 must fail closed")
    finally:
        srv.shutdown()
        srv.server_close()

    # Contributes project locales validation & @donor: injection immunity
    ctb_ws = HostPath(fx / "ctb_ws")
    mod_loc = ctb_ws.path / ".modules" / "mod_loc"
    (mod_loc / "locales").mkdir(parents=True, exist_ok=True)
    (mod_loc / "contributes").mkdir(parents=True, exist_ok=True)
    (ctb_ws.path / "config" / "core").mkdir(parents=True, exist_ok=True)
    (mod_loc / "locales" / "definition.json").write_text('{"greet": "Hello {name}"}', encoding="utf-8")
    (mod_loc / "locales" / "en.json").write_text('{"greet": "Hello {name}"}', encoding="utf-8")
    (mod_loc / "locales" / "bad_zh.json").write_text('{"greet": "Hi {wrong}", "orphan": "x"}', encoding="utf-8")
    (mod_loc / "contributes" / "core.json").write_text(
        '{"locales": {"definition": "locales/definition.json", "en": "locales/en.json"}}',
        encoding="utf-8",
    )
    (ctb_ws.path / "config" / "core" / "contribute.json").write_text(
        json.dumps(
            {
                "locales": {"mod_loc": {"zh": "locales/bad_zh.json", "escape": "../../etc/passwd"}},
                "spaces": {"@donor:ghost_mod": {"entries": ["project://src"]}},
            }
        ),
        encoding="utf-8",
    )
    mf_loc = ModuleManifest(id=ModuleId("mod_loc"), version=SemVer4.parse("1.0.0.0"), description="loc mod")
    mf_silent = ModuleManifest(id=ModuleId("mod_silent"), version=SemVer4.parse("1.0.0.0"), description="silent mod")
    (ctb_ws.path / ".modules" / "mod_silent").mkdir(parents=True, exist_ok=True)
    agg_loc = ContributesAggregator(
        yscb_root=ctb_ws,
        manifests=(mf_loc, mf_silent),
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    )
    val_reports = agg_loc.validate_all(strict=True)
    check(not all(r.ok for r in val_reports), f"Expected strict validation errors on bad project locales/spaces: {val_reports}")
    agg_non_strict = agg_loc.aggregate(ModuleId("core"), strict=False)
    decoded_sp = agg_non_strict.decode_donor_bucket("spaces", dict[str, CoreSpaceContribution])
    check("ghost_mod" not in decoded_sp, f"In-band @donor: key must never forge ghost_mod bucket: {decoded_sp}")

    (ctb_ws.path / "config" / "core" / "contribute.json").write_text(
        json.dumps({"spaces": {"mod_silent": {"docs": {"entries": ["project://docs"]}}}}),
        encoding="utf-8",
    )
    agg_silent = ContributesAggregator(
        yscb_root=ctb_ws,
        manifests=(mf_loc, mf_silent),
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    )
    silent_res = agg_silent.aggregate(ModuleId("core"), strict=True)
    decoded_silent = silent_res.decode_donor_bucket("spaces", dict[str, CoreSpaceContribution])
    check("mod_silent" in decoded_silent, f"Installed donor without prior contributes must accept project bucket override: {decoded_silent}")

    # Cross-group runtime Python lease isolation in EnvGarbageCollector
    env_iso_ws = HostPath(fx / "env_iso_ws")
    env_iso_cache = HostPath(fx / "env_iso_cache")
    whl_iso = fx / "whl_iso"
    _ = _build_pure_wheel(whl_iso, "alpha-wheel-lib", "alpha_wheel_lib", "1.0.0", 7)
    iso_pool = ImmutableVenvPool(yscb_root=env_iso_ws, cache_dir=env_iso_cache)
    spec_ga = ImmutableVenvPool.compute_env_spec("grp_alpha", {"alpha-wheel-lib": "==1.0.0"})
    spec_gb = ImmutableVenvPool.compute_env_spec("grp_beta", {"alpha-wheel-lib": "==1.0.0"})
    check(spec_ga.env_hash == spec_gb.env_hash and spec_ga.dirname != spec_gb.dirname)
    res_ga = iso_pool.ensure_env(spec_ga, offline=True, wheel_cache_dir=HostPath(whl_iso))
    res_gb = iso_pool.ensure_env(spec_gb, offline=True, wheel_cache_dir=HostPath(whl_iso))
    lease_ga = acquire_env_lease_for_python(iso_pool, res_ga.python_exe)
    check(lease_ga is not None and lease_ga.is_acquired)
    try:
        gc_iso = EnvGarbageCollector(iso_pool, policy=EnvGcPolicy(grace_days=0.0, keep_inactive_per_group=0)).collect((), force_all=True)
        check(
            res_ga.env_dir in gc_iso.skipped_locked_dirs and res_gb.env_dir in gc_iso.removed_dirs,
            f"Expected leased grp_alpha skipped while same-hash inactive grp_beta collected: {gc_iso}",
        )
    finally:
        if lease_ga is not None:
            lease_ga.release()

    # Offline solver/pruned mirror convergence + custom provider propagation + path donor_label + locale def exclusion
    off_conv_ws = HostPath(fx / "off_conv_ws")
    off_conv_ws.path.mkdir(parents=True, exist_ok=True)
    off_cfg = ConfigStore(host_dir=off_conv_ws, yscb_root=off_conv_ws)
    off_vault = SnapshotVault(host_dir=off_conv_ws, yscb_root=off_conv_ws, policy=SnapshotRetentionPolicy(coalesce_window_sec=0.0))
    off_pool = ImmutableVenvPool(yscb_root=off_conv_ws, cache_dir=HostPath(off_conv_ws.path / ".cache"))
    off_kvfs = VfsHub(UriMountTable(build_standard_mount_rules(off_conv_ws, off_conv_ws, project_root=off_conv_ws))).for_kernel()
    off_eng = OfflinePackageEngine(
        host_dir=off_conv_ws,
        yscb_root=off_conv_ws,
        config_store=off_cfg,
        snapshot_vault=off_vault,
        env_pool=off_pool,
        vfs=off_kvfs,
    )
    off_mirror = MirrorStore(yscb_root=off_conv_ws)
    def _publish_local_pkg(repo_dir: Path, mid: str, ver: str, deps: Optional[dict[str, str]] = None) -> bytes:
        mod_d = repo_dir / mid
        mod_d.mkdir(parents=True, exist_ok=True)
        z_raw, z_sha = _build_module_zip_bytes(mid, ver, dependencies=deps)
        (mod_d / f"{ver}.zip").write_bytes(z_raw)
        idx_p = mod_d / "index.json"
        idx_doc = json.loads(idx_p.read_text(encoding="utf-8")) if idx_p.exists() else {"module_id": mid, "versions": [], "releases": {}}
        if ver not in idx_doc["versions"]:
            idx_doc["versions"].append(ver)
        idx_doc["releases"][ver] = {"sha256": z_sha, "status": "active", "dependencies": deps or {}}
        idx_p.write_text(json.dumps(idx_doc), encoding="utf-8")
        return z_raw

    off_repo_main = off_conv_ws.path / "main_repo"
    off_repo_cust = off_conv_ws.path / "custom_repo"
    z_foo_200 = _publish_local_pkg(off_repo_main, "off_foo", "2.0.0.0")
    z_foo_201 = _publish_local_pkg(off_repo_main, "off_foo", "2.0.1.0")
    s_foo_200 = hashlib.sha256(z_foo_200).hexdigest()
    s_foo_201 = hashlib.sha256(z_foo_201).hexdigest()
    mp_foo_p = off_mirror.get_package_path(ModuleId("off_foo"), SemVer4.parse("2.0.0.0"))
    mp_foo_p.path.parent.mkdir(parents=True, exist_ok=True)
    mp_foo_p.path.write_bytes(z_foo_200)
    off_mirror.save_index_cache(
        RemoteModuleIndex(
            module_id=ModuleId("off_foo"),
            versions=(SemVer4.parse("2.0.0.0"), SemVer4.parse("2.0.1.0")),
            releases={
                "2.0.0.0": IndexReleaseRecord(version=SemVer4.parse("2.0.0.0"), sha256=s_foo_200),
                "2.0.1.0": IndexReleaseRecord(version=SemVer4.parse("2.0.1.0"), sha256=s_foo_201),
            },
        )
    )
    off_cfg.save_host_config(HostConfig(yscb_root=".", default_provider="https://pkg.example.invalid", installed_modules={}))
    rep_off_inst = off_eng.install((PackageRequest(ModuleId("off_foo"), "^2.0.0.0"),), offline=True)
    check(
        rep_off_inst.installed.get(ModuleId("off_foo")) == SemVer4.parse("2.0.0.0"),
        f"Offline install must converge to mirrored 2.0.0.0 instead of uncached 2.0.1.0: {rep_off_inst}",
    )

    _ = _publish_local_pkg(off_repo_cust, "cust_helper", "1.0.0.0")
    _ = _publish_local_pkg(off_repo_main, "cust_app", "2.0.0.0", {"cust_helper": ">=1.0.0.0"})
    off_cfg.save_host_config(HostConfig(yscb_root=".", default_provider="main_repo", installed_modules={}))
    _ = off_eng.install((PackageRequest(ModuleId("cust_helper"), "==1.0.0.0", provider_override="custom_repo"),))
    _ = off_eng.install((PackageRequest(ModuleId("cust_app"), "==2.0.0.0"),))
    _ = _publish_local_pkg(off_repo_cust, "cust_helper", "1.1.0.0")
    _ = _publish_local_pkg(off_repo_main, "cust_app", "2.1.0.0", {"cust_helper": ">=1.1.0.0"})
    rep_cust_upd = off_eng.update((ModuleId("cust_app"),))
    check(
        rep_cust_upd.installed.get(ModuleId("cust_app")) == SemVer4.parse("2.1.0.0")
        and rep_cust_upd.installed.get(ModuleId("cust_helper")) == SemVer4.parse("1.1.0.0"),
        f"Update must honor InstalledModuleRecord.provider when promoting custom-repo dependency: {rep_cust_upd}",
    )

    lbl_ws = HostPath(fx / "lbl_donor_ws")
    (lbl_ws.path / ".modules" / "alpha" / "locales").mkdir(parents=True, exist_ok=True)
    (lbl_ws.path / ".modules" / "alpha" / "contributes").mkdir(parents=True, exist_ok=True)
    (lbl_ws.path / ".modules" / "alpha" / "locales" / "def.json").write_text('{"g": "Hi {u}"}', encoding="utf-8")
    (lbl_ws.path / ".modules" / "alpha" / "locales" / "zh.json").write_text('{"g": "你好 {u}"}', encoding="utf-8")
    donor_core_doc = {
        "uri_schemes": {"alpha_doc": {"config_binding": "alpha.doc_root", "provider_module": "alpha"}},
        "locales": {"definition": "locales/def.json", "zh": "locales/zh.json"},
    }
    (lbl_ws.path / ".modules" / "alpha" / "contributes" / "core.json").write_text(
        json.dumps(donor_core_doc), encoding="utf-8"
    )
    lbl_agg = ContributesAggregator(
        yscb_root=lbl_ws,
        manifests=(
            ModuleManifest(id=ModuleId("core"), version=SemVer4.parse("2.0.0.0"), description="core"),
            ModuleManifest(id=ModuleId("alpha"), version=SemVer4.parse("2.0.0.0"), description="alpha"),
        ),
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    )
    v_path_lbl = lbl_agg.validate_donor_file(".modules/alpha/contributes/core.json", ModuleId("core"), donor_core_doc, strict=True)
    check(v_path_lbl.ok, f"Path-style donor_label must infer ModuleId('alpha'): {v_path_lbl.issues}")
    scanned_locs = scan_workspace_locale_dictionaries(lbl_ws, contributes_aggregator=lbl_agg)
    check(
        sorted(scanned_locs.get(ModuleId("alpha"), {}).keys()) == ["zh"],
        f"Custom definition file locales/def.json must not register phantom language 'def': {scanned_locs}",
    )

    (lbl_ws.path / "source" / "src_only" / "locales").mkdir(parents=True, exist_ok=True)
    (lbl_ws.path / "source" / "src_only" / "locales" / "definition.json").write_text('{"hello": "Hi {who}"}', encoding="utf-8")
    (lbl_ws.path / "source" / "src_only" / "locales" / "bad.json").write_text('{"hello": "Hi {mismatch}"}', encoding="utf-8")
    v_src_good = lbl_agg.validate_donor_file(
        "source/src_only/contributes/core.json",
        ModuleId("core"),
        {"locales": {"definition": "locales/definition.json"}},
        strict=True,
    )
    v_src_bad = lbl_agg.validate_donor_file(
        "source/src_only/contributes/core.json",
        ModuleId("core"),
        {"locales": {"definition": "locales/definition.json", "en": "locales/bad.json"}},
        strict=True,
    )
    check(v_src_good.ok and not v_src_bad.ok, f"Expected source/<mod> locale bundle validation: good={v_src_good.issues}, bad={v_src_bad.issues}")

    (lbl_ws.path / "config" / "core").mkdir(parents=True, exist_ok=True)
    (lbl_ws.path / "config" / "core" / "contribute.json").write_text(
        json.dumps(
            {
                "spaces": {
                    "core": {"cp_leak": {"entries": ["yscb://"], "include": ["*"]}},
                    "core/gitignore": {"entries": ["project://"], "include": ["*.tmp"]},
                    "alpha": {
                        "readonly": {"entries": ["project://"], "include": ["*"]},
                        "hijack": {"entries": ["storage://alpha"], "include": ["*"]},
                    },
                    "proj_bad": {"entries": ["storage.local://@/x"], "include": ["*"]},
                    "proj_ok": {"entries": ["project://docs"], "include": ["*.md"]},
                }
            }
        ),
        encoding="utf-8",
    )
    lbl_agg_proj = ContributesAggregator(
        yscb_root=lbl_ws,
        manifests=(
            ModuleManifest(id=ModuleId("core"), version=SemVer4.parse("2.0.0.0"), description="core"),
            ModuleManifest(id=ModuleId("alpha"), version=SemVer4.parse("2.0.0.0"), description="alpha"),
        ),
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    )
    check(not all(r.ok for r in lbl_agg_proj.validate_all(strict=True)), "Strict validation must reject forged core/readonly/storage spaces")
    merged_lenient = lbl_agg_proj.aggregate(ModuleId("core"), strict=False)
    parsed_sp_ids = {str(s.space_id) for s in extract_parsed_space_contributions(merged_lenient)}
    check(
        parsed_sp_ids == {"project/proj_ok"},
        f"Expected only project/proj_ok to survive space contribution extraction, got {parsed_sp_ids}",
    )

    @dataclass(frozen=True)
    class _IntMapCfg:
        buckets: dict[int, str] = field(default_factory=dict)

    int_cfg_ws = HostPath(fx / "int_key_cfg_ws")
    int_cfg_ws.path.mkdir(parents=True, exist_ok=True)
    int_store = ConfigStore(host_dir=int_cfg_ws, yscb_root=int_cfg_ws)
    for bad_int_key in ("01", "+1", "-0"):
        got_bad_ik = False
        try:
            int_store.set_value(ModuleId("alpha"), f"buckets.{bad_int_key}", "v", local=False, schema_cls=_IntMapCfg)
        except YscbError as exc_ik:
            got_bad_ik = exc_ik.detail.code == ErrorCode.CONFIG_INVALID
        check(got_bad_ik, f"Expected non-canonical integer key {bad_int_key!r} rejected")
    int_store.set_value(ModuleId("alpha"), "buckets.1", "ok", local=False, schema_cls=_IntMapCfg)
    check(int_store.load_typed(ModuleId("alpha"), _IntMapCfg).buckets == {1: "ok"})

    dot_host = HostPath(fx / "dotted_local_scheme_host")
    dot_ext = fx / "dotted_ext_assets"
    dot_host.path.mkdir(parents=True, exist_ok=True)
    dot_ext.mkdir(parents=True, exist_ok=True)
    (dot_host.path / "config" / "core").mkdir(parents=True, exist_ok=True)
    (dot_host.path / "config" / "core" / "config.project.json").write_text('{"project_root": "./proj_sub"}', encoding="utf-8")
    (dot_host.path / "proj_sub").mkdir(parents=True, exist_ok=True)
    (dot_host.path / "config.local" / "alpha").mkdir(parents=True, exist_ok=True)
    (dot_host.path / "config.local" / "alpha" / "config.local.json").write_text(
        json.dumps({"paths.assets": str(dot_ext)}),
        encoding="utf-8",
    )
    (dot_host.path / ".modules" / "alpha" / "contributes").mkdir(parents=True, exist_ok=True)
    (dot_host.path / ".modules" / "alpha" / "contributes" / "core.json").write_text(
        json.dumps({"uri_schemes": {"alpha_ext": {"config_binding": "alpha.paths.assets", "provider_module": "alpha"}}}),
        encoding="utf-8",
    )
    dot_store = ConfigStore(host_dir=dot_host, yscb_root=dot_host)
    dot_agg = ContributesAggregator(
        yscb_root=dot_host,
        manifests=(ModuleManifest(id=ModuleId("alpha"), version=SemVer4.parse("1.0.0.0"), description="a"),),
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    ).aggregate(ModuleId("core"), strict=True)
    dot_specs = extract_validated_uri_schemes(dot_host, dot_store, dot_agg)
    check(
        len(dot_specs) == 1 and dot_specs[0].target_path == HostPath(dot_ext),
        f"Expected dotted local config key paths.assets to bind external scheme: {dot_specs}",
    )

    orph_dir = env_iso_ws.path / ".venv" / f".staging_orphan_grp_alpha_{os.getpid()}_1_deadbeef"
    orph_dir.mkdir(parents=True, exist_ok=True)
    _ = EnvGarbageCollector(iso_pool, policy=EnvGcPolicy(grace_days=0.0, keep_inactive_per_group=0)).collect((), force_all=True)
    check(orph_dir.is_dir(), "Live-PID .staging_orphan directory must not be swept by EnvGarbageCollector")
    shutil.rmtree(orph_dir, ignore_errors=True)

    off_ws = HostPath(dot_host.path.parent / "offline_solver_core_keep_ws")
    (off_ws.path / ".modules" / "core" / "core").mkdir(parents=True, exist_ok=True)
    (off_ws.path / ".modules" / "core" / "core" / "__init__.py").write_text("", encoding="utf-8")
    (off_ws.path / ".modules" / "core" / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "core", "version": "2.0.0.0", "description": "kernel"}),
        encoding="utf-8",
    )
    (off_ws.path / ".modules" / "alpha").mkdir(parents=True, exist_ok=True)
    (off_ws.path / ".modules" / "alpha" / "module_entry.py").write_text("X = 1\n", encoding="utf-8")
    (off_ws.path / ".modules" / "alpha" / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "alpha", "version": "1.0.0.0", "description": "alpha", "dependencies": {"core": ">=2.0.0.0"}}),
        encoding="utf-8",
    )
    (off_ws.path / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".", "default_provider": "https://mirror.example.invalid/pkgs", "installed_modules": {}}),
        encoding="utf-8",
    )
    off_mirror = MirrorStore(yscb_root=off_ws)
    corrupt_idx_p = off_ws.path / ".mirror" / "alpha" / "index.json"
    corrupt_idx_p.parent.mkdir(parents=True, exist_ok=True)
    corrupt_idx_p.write_text("{corrupt-json", encoding="utf-8")
    healed_idx = RemoteModuleIndex(
        module_id=ModuleId("alpha"),
        versions=(SemVer4.parse("1.0.0.0"),),
        releases={"1.0.0.0": IndexReleaseRecord(version=SemVer4.parse("1.0.0.0"), sha256="a" * 64)},
    )
    off_mirror.save_index_cache(healed_idx)
    check(off_mirror.load_index_cache(ModuleId("alpha")) == healed_idx, "save_index_cache must self-heal corrupt index.json")
    off_prov = ProviderClient(yscb_root=off_ws, default_provider="https://mirror.example.invalid/pkgs", offline=True, host_dir=off_ws)
    healed_off = DependencySolver().reconcile_installed_dependencies(
        {ModuleId("core"): SemVer4.parse("2.0.0.0"), ModuleId("alpha"): SemVer4.parse("1.0.0.0")},
        off_prov,
        off_mirror,
    )
    check(isinstance(healed_off, Mapping), f"Offline remote reconcile_installed_dependencies must not crash: {healed_off}")
    off_cfg = ConfigStore(host_dir=off_ws, yscb_root=off_ws)
    off_vfs = VfsHub(UriMountTable(build_standard_mount_rules(off_ws, off_ws))).for_kernel()
    off_eng = OfflinePackageEngine(
        host_dir=off_ws,
        yscb_root=off_ws,
        config_store=off_cfg,
        snapshot_vault=SnapshotVault(host_dir=off_ws, yscb_root=off_ws),
        env_pool=ImmutableVenvPool(yscb_root=off_ws, cache_dir=HostPath(off_ws.path / ".cache")),
        vfs=off_vfs,
    )
    empty_rel = off_eng.reload_from_mirror(offline=True)
    check((off_ws.path / ".modules" / "core" / "manifest.json").is_file() and ModuleId("core") not in empty_rel.removed)
    for padded_k in (" padded", "trailing ", "a. b", "a .b"):
        got_ws_k = False
        try:
            off_cfg.set_value(ModuleId("alpha"), padded_k, 1, local=False)
        except YscbError as exc_wk:
            got_ws_k = exc_wk.detail.code == ErrorCode.CONFIG_INVALID
        check(got_ws_k, f"Expected CONFIG_INVALID on whitespace key {padded_k!r}")
    (off_ws.path / "config" / "alpha").mkdir(parents=True, exist_ok=True)
    (off_ws.path / "config" / "alpha" / "config.project.json").write_text('{"a.b": 42}', encoding="utf-8")
    check(off_cfg.get_module_dict(ModuleId("alpha")) == {"a": {"b": 42}})
    (off_ws.path / ".modules" / "alpha").mkdir(parents=True, exist_ok=True)
    (off_ws.path / ".modules" / "alpha" / "config.schema.json").write_text(
        json.dumps({"type": "object", "properties": {"a.b": {"type": "integer"}}}),
        encoding="utf-8",
    )
    check(off_cfg.get_module_dict(ModuleId("alpha")) == {"a.b": 42}, "Schema literal-prop update must invalidate ConfigStore cache")
    (off_ws.path / ".modules" / "alpha" / "config.schema.json").write_text(
        json.dumps(
            {
                "$defs": {"baseStr": {"type": "string"}},
                "type": "object",
                "properties": {
                    "tag": {
                        "allOf": [
                            {"$ref": "#/$defs/baseStr", "minLength": 1},
                            {"$ref": "#/$defs/baseStr", "maxLength": 2},
                        ]
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    got_ref_sib_err = False
    try:
        off_cfg.set_value(ModuleId("alpha"), "tag", "toolong", local=False)
    except YscbError as exc_rs:
        got_ref_sib_err = exc_rs.detail.code == ErrorCode.CONFIG_INVALID
    check(got_ref_sib_err, "Pinned transient $ref+sibling dicts must not collide in memo cache")

    nested_donor_dir = off_ws.path / "source" / "beta_donor"
    (nested_donor_dir / "contributes").mkdir(parents=True, exist_ok=True)
    (nested_donor_dir / "docs").mkdir(parents=True, exist_ok=True)
    (nested_donor_dir / "docs" / "guide.md").write_text("hi", encoding="utf-8")
    num_bundle = ContributesSchemaBundle(
        target_module=ModuleId("num_target"),
        schema_version=2,
        points_schema={
            "type": "object",
            "properties": {
                "weights": {
                    "type": "object",
                    "x-yscb-merge": "merge",
                    "additionalProperties": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                }
            },
        },
    )
    (off_ws.path / ".modules" / "num_target" / "contributes").mkdir(parents=True, exist_ok=True)
    (off_ws.path / ".modules" / "num_target" / "contributes" / "_schema.json").write_text(
        json.dumps(num_bundle.to_json()),
        encoding="utf-8",
    )
    nested_agg = ContributesAggregator(
        yscb_root=off_ws,
        manifests=(
            ModuleManifest(id=ModuleId("beta_donor"), version=SemVer4.parse("1.0.0.0"), description="b"),
            ModuleManifest(id=ModuleId("num_target"), version=SemVer4.parse("1.0.0.0"), description="n"),
        ),
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    )
    rep_nested = nested_agg.validate_donor_file(
        donor_label=str(nested_donor_dir / "contributes" / "core.json"),
        target_module=ModuleId("core"),
        raw_payload={"spaces": {"docs_sp": {"entries": ["module://beta_donor/docs"], "include": ["*.md"]}}},
        strict=True,
    )
    check(rep_nested.ok, f"Nested path donor validation failed: {rep_nested.issues}")
    rep_num_bad = nested_agg.validate_donor_file(
        donor_label="module:beta_donor/contributes/num_target.json",
        target_module=ModuleId("num_target"),
        raw_payload={"weights": {"w1": 2.5}},
        strict=True,
    )
    check(not rep_num_bad.ok, "Expected number maximum bound violation in contributes validator")
    ext_outside_dir = off_ws.path.parent / "outside_victim" / "beta_donor"
    (ext_outside_dir / "contributes").mkdir(parents=True, exist_ok=True)
    (ext_outside_dir / "locales").mkdir(parents=True, exist_ok=True)
    (ext_outside_dir / "locales" / "en.json").write_text('{"k": "secret"}', encoding="utf-8")
    rep_ext_blocked = nested_agg.validate_donor_file(
        donor_label=str(ext_outside_dir / "contributes" / "core.json"),
        target_module=ModuleId("core"),
        raw_payload={"locales": {"en": "locales/en.json"}},
        strict=True,
    )
    check(not rep_ext_blocked.ok, "External donor_label outside workspace must not resolve arbitrary host paths")

    # Verify standalone config.project.json schema enforcement even when config.local supplies required keys
    req_ws = off_ws.path.parent / "standalone_proj_cfg_ws"
    (req_ws / ".yscb" / ".modules" / "reqmod").mkdir(parents=True, exist_ok=True)
    (req_ws / "yscb.config.json").write_text(json.dumps({"yscb_root": ".yscb", "installed_modules": {}}), encoding="utf-8")
    (req_ws / ".yscb" / ".modules" / "reqmod" / "config.schema.json").write_text(
        json.dumps(
            {
                "type": "object",
                "properties": {"req_k": {"type": "string"}, "opt_k": {"type": "integer"}},
                "required": ["req_k"],
            }
        ),
        encoding="utf-8",
    )
    req_store = ConfigStore(host_dir=HostPath(req_ws), yscb_root=HostPath(req_ws / ".yscb"))
    req_store.set_value(ModuleId("reqmod"), "req_k", "local_only", local=True)
    expect_yscb_code(
        lambda: req_store.set_value(ModuleId("reqmod"), "opt_k", 1, local=False),
        ErrorCode.CONFIG_INVALID,
    )

    # Verify DependencySolver enforces numeric range bounds against .build candidates
    (off_ws.path / "source" / "depmod").mkdir(parents=True, exist_ok=True)
    (off_ws.path / "source" / "depmod" / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "depmod", "version": "1.0.0.0", "description": "dep"}),
        encoding="utf-8",
    )
    (off_ws.path / "source" / "depmod" / "module_entry.py").write_text("pass\n", encoding="utf-8")
    expect_yscb_code(
        lambda: off_eng.install((PackageRequest(module_id=ModuleId("depmod"), version_spec=">=2.0.0", is_build=True),)),
        ErrorCode.DEPENDENCY_CONFLICT,
    )

    # Verify strict union branch selection in ContributesAggregator + empty locale key tolerance + ConfigStore keywords + IPv6 IMDS + 3-seg yanked pin + corrupt mirror heal
    union_bundle = ContributesSchemaBundle(
        target_module=ModuleId("union_target"),
        schema_version=2,
        points_schema={
            "type": "object",
            "properties": {
                "route_entry": {
                    "anyOf": [
                        {
                            "type": "object",
                            "x-yscb-vo": "BranchAlphaVo",
                            "properties": {"kind": {"const": "alpha"}, "alpha_req": {"type": "string"}},
                            "required": ["kind", "alpha_req"],
                            "additionalProperties": False,
                        },
                        {
                            "type": "object",
                            "x-yscb-vo": "BranchBetaVo",
                            "properties": {"kind": {"const": "beta"}, "beta_req": {"type": "integer"}},
                            "required": ["kind", "beta_req"],
                            "additionalProperties": False,
                        },
                    ]
                }
            },
        },
    )
    (off_ws.path / ".modules" / "union_target" / "contributes").mkdir(parents=True, exist_ok=True)
    (off_ws.path / ".modules" / "union_target" / "contributes" / "_schema.json").write_text(
        json.dumps(union_bundle.to_json()),
        encoding="utf-8",
    )
    union_agg = ContributesAggregator(
        yscb_root=off_ws,
        manifests=(
            ModuleManifest(id=ModuleId("beta_donor"), version=SemVer4.parse("1.0.0.0"), description="b"),
            ModuleManifest(id=ModuleId("union_target"), version=SemVer4.parse("1.0.0.0"), description="u"),
        ),
    )
    rep_union_ok = union_agg.validate_donor_file(
        donor_label="module:beta_donor/contributes/union_target.json",
        target_module=ModuleId("union_target"),
        raw_payload={"route_entry": {"kind": "beta", "beta_req": 7}},
        strict=True,
    )
    rep_union_bad = union_agg.validate_donor_file(
        donor_label="module:beta_donor/contributes/union_target.json",
        target_module=ModuleId("union_target"),
        raw_payload={"route_entry": {"kind": "beta"}},
        strict=True,
    )
    check(rep_union_ok.ok and not rep_union_bad.ok, f"Union branch strict validation failed: {rep_union_ok} / {rep_union_bad}")

    loc_ws = off_ws.path.parent / "empty_key_locale_ws"
    (loc_ws / ".yscb" / ".modules" / "locmod" / "locales").mkdir(parents=True, exist_ok=True)
    (loc_ws / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".yscb",
                "installed_modules": {
                    "locmod": {"version": "1.0.0.0", "is_build": False, "pinned": False, "auto_installed": False}
                },
            }
        ),
        encoding="utf-8",
    )
    (loc_ws / ".yscb" / ".modules" / "locmod" / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "locmod", "version": "1.0.0.0", "description": "loc"}),
        encoding="utf-8",
    )
    (loc_ws / ".yscb" / ".modules" / "locmod" / "locales" / "en.json").write_text(
        json.dumps({"": "ignore_empty", "   ": "ignore_blank", "hello": "World"}),
        encoding="utf-8",
    )
    cat_loaded = load_workspace_locale_catalog(HostPath(loc_ws / ".yscb"), ConfigStore(host_dir=HostPath(loc_ws), yscb_root=HostPath(loc_ws / ".yscb")), raw_env_locale="en")
    check(
        cat_loaded.translate("hello", caller_module=ModuleId("locmod")) == "World",
        f"Locale catalog failed when dictionary contained blank keys: {cat_loaded.translate('locmod.hello')}",
    )

    kw_ws = off_ws.path.parent / "schema_kw_cfg_ws"
    (kw_ws / ".yscb" / ".modules" / "kwmod").mkdir(parents=True, exist_ok=True)
    (kw_ws / "yscb.config.json").write_text(json.dumps({"yscb_root": ".yscb", "installed_modules": {}}), encoding="utf-8")
    (kw_ws / ".yscb" / ".modules" / "kwmod" / "config.schema.json").write_text(
        json.dumps(
            {
                "type": "object",
                "properties": {
                    "step": {"type": "number", "exclusiveMinimum": 0, "multipleOf": 0.5},
                    "meta": {"type": "object", "minProperties": 1, "additionalProperties": True},
                },
                "additionalProperties": False,
            }
        ),
        encoding="utf-8",
    )
    kw_store = ConfigStore(host_dir=HostPath(kw_ws), yscb_root=HostPath(kw_ws / ".yscb"))
    expect_yscb_code(lambda: kw_store.set_value(ModuleId("kwmod"), "step", 0, local=True), ErrorCode.CONFIG_INVALID)
    expect_yscb_code(lambda: kw_store.set_value(ModuleId("kwmod"), "step", 0.3, local=True), ErrorCode.CONFIG_INVALID)
    expect_yscb_code(lambda: kw_store.set_value(ModuleId("kwmod"), "meta", {}, local=True), ErrorCode.CONFIG_INVALID)
    expect_yscb_code(lambda: kw_store.set_value(ModuleId("kwmod"), "extra", 1, local=True), ErrorCode.CONFIG_INVALID)
    kw_store.set_value(ModuleId("kwmod"), "step", 1.5, local=True)

    def _pack_min_zip(mod_name: str, ver_str: str) -> tuple[bytes, str]:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf_m:
            zf_m.writestr(
                "manifest.json",
                json.dumps({"schema_version": 2, "id": mod_name, "version": ver_str, "description": mod_name}) + "\n",
            )
            zf_m.writestr("module_entry.py", "MODULE_READY = True\n")
            zf_m.writestr("tasks.index.json", json.dumps({"schema_version": 2, "tasks": [], "subscriptions": []}) + "\n")
        raw_z = buf.getvalue()
        return (raw_z, hashlib.sha256(raw_z).hexdigest())

    heal_zip_bytes, heal_zip_sha = _pack_min_zip("healmod", "1.0.0.0")
    yank_zip_bytes, yank_zip_sha = _pack_min_zip("yankpre", "2.0.0.0-rc.1")
    heal_index_bytes = json.dumps(
        {
            "schema_version": 1,
            "module_id": "healmod",
            "versions": ["1.0.0.0"],
            "releases": {"1.0.0.0": {"version": "1.0.0.0", "sha256": heal_zip_sha, "status": "active"}},
        }
    ).encode("utf-8")
    yank_index_bytes = json.dumps(
        {
            "schema_version": 1,
            "module_id": "yankpre",
            "versions": ["2.0.0.0-rc.1"],
            "releases": {
                "2.0.0.0-rc.1": {
                    "version": "2.0.0.0-rc.1",
                    "sha256": yank_zip_sha,
                    "status": "active",
                    "yanked": True,
                }
            },
        }
    ).encode("utf-8")
    heal_http_state = _RepoHttpMirrorState(
        {
            "/healmod/index.json": heal_index_bytes,
            "/healmod/1.0.0.0.zip": heal_zip_bytes,
            "/yankpre/index.json": yank_index_bytes,
            "/yankpre/2.0.0.0-rc.1.zip": yank_zip_bytes,
        }
    )
    heal_srv, heal_th, heal_base_url = _start_test_http_mirror(heal_http_state)
    sbx_ctx = mock.patch.dict(os.environ, {TEST_SANDBOX_ENV_KEY: "1"})
    sbx_ctx.start()
    try:
        heal_host = HostPath(off_ws.path.parent / "corrupt_mirror_heal_ws")
        heal_root = HostPath(heal_host.path / ".yscb")
        (heal_root.path / ".modules" / "core" / "core").mkdir(parents=True, exist_ok=True)
        (heal_root.path / ".modules" / "core" / "core" / "__init__.py").write_text("", encoding="utf-8")
        (heal_root.path / ".modules" / "core" / "manifest.json").write_text(
            json.dumps({"schema_version": 2, "id": "core", "version": "2.0.0.0", "description": "kernel"}),
            encoding="utf-8",
        )
        (heal_host.path / "yscb.config.json").write_text(
            json.dumps({"yscb_root": ".yscb", "default_provider": heal_base_url, "installed_modules": {}}),
            encoding="utf-8",
        )
        heal_mirror = MirrorStore(yscb_root=heal_root)
        check(heal_mirror.yscb_root == heal_root, "MirrorStore.yscb_root property mismatch")
        heal_prov = ProviderClient(yscb_root=heal_root, default_provider=heal_base_url, offline=False, timeout_sec=5.0, host_dir=heal_host)
        yank_resolved = DependencySolver().resolve_install_plan(
            (PackageRequest(module_id=ModuleId("yankpre"), version_spec="==2.0.0-rc.1"),),
            {ModuleId("core"): SemVer4.parse("2.0.0.0")},
            heal_prov,
            heal_mirror,
        )
        check(
            ModuleId("yankpre") in yank_resolved and yank_resolved[ModuleId("yankpre")][0] == SemVer4.parse("2.0.0.0-rc.1"),
            f"3-segment prerelease exact pin ==2.0.0-rc.1 failed to select yanked release: {yank_resolved}",
        )
        corrupt_pkg_zip = heal_mirror.get_package_path(ModuleId("healmod"), SemVer4.parse("1.0.0.0"))
        corrupt_pkg_zip.path.parent.mkdir(parents=True, exist_ok=True)
        corrupt_pkg_zip.path.write_bytes(b"NOT_A_VALID_ZIP_ARCHIVE")
        heal_cfg = ConfigStore(host_dir=heal_host, yscb_root=heal_root)
        heal_vfs = VfsHub(UriMountTable(build_standard_mount_rules(heal_host, heal_root))).for_kernel()
        heal_eng = OfflinePackageEngine(
            host_dir=heal_host,
            yscb_root=heal_root,
            config_store=heal_cfg,
            snapshot_vault=SnapshotVault(host_dir=heal_host, yscb_root=heal_root),
            env_pool=ImmutableVenvPool(yscb_root=heal_root, cache_dir=HostPath(heal_root.path / ".cache")),
            vfs=heal_vfs,
        )
        _ = heal_eng.install(
            (PackageRequest(module_id=ModuleId("healmod"), version_spec="==1.0.0.0"),),
            offline=False,
            force=True,
        )
        check(
            (heal_root.path / ".modules" / "healmod" / "manifest.json").is_file(),
            "OfflinePackageEngine failed to self-heal corrupt cached .mirror zip on force=True",
        )

        @dataclass(frozen=True)
        class _VoSchemaCfg:
            target_task: TaskId = TaskId("demo.run")
            trigger_event: EventId = EventId("demo.done")
            mount_target: SemanticUri = SemanticUri("project", "docs")

        vo_schema = SchemaExporter.export(_VoSchemaCfg)
        vo_mod_dir = heal_root.path / ".modules" / "voschema"
        vo_mod_dir.mkdir(parents=True, exist_ok=True)
        (vo_mod_dir / "manifest.json").write_text(
            json.dumps({"schema_version": 2, "id": "voschema", "version": "1.0.0.0", "description": "vo"}),
            encoding="utf-8",
        )
        (vo_mod_dir / "config.schema.json").write_text(json.dumps(vo_schema), encoding="utf-8")
        heal_cfg.reload()
        vo_loaded = heal_cfg.load_typed(ModuleId("voschema"), _VoSchemaCfg)
        check(vo_loaded.target_task == TaskId("demo.run"), f"SchemaExporter built-in VO regexes failed ConfigStore load: {vo_loaded}")

        assert_raises_val_error(lambda: ProviderClient(yscb_root=heal_root, default_provider=heal_base_url, timeout_sec=0.0))
        assert_raises_val_error(lambda: heal_prov.fetch_index(ModuleId("healmod"), timeout_sec=-2.0))

        host_build_dir = heal_host.path / ".build"
        host_build_dir.mkdir(parents=True, exist_ok=True)
        host_build_zip = host_build_dir / "hostbuilt.zip"
        with zipfile.ZipFile(host_build_zip, "w") as zf_hb:
            zf_hb.writestr(
                "manifest.json",
                json.dumps({"schema_version": 2, "id": "hostbuilt", "version": "1.2.0.0", "description": "hb"}),
            )
            zf_hb.writestr("module_entry.py", "pass\n")
        hb_plan = DependencySolver().resolve_install_plan(
            (PackageRequest(module_id=ModuleId("hostbuilt"), is_build=True),),
            {ModuleId("core"): SemVer4.parse("2.0.0.0")},
            heal_prov,
            heal_mirror,
        )
        check(
            ModuleId("hostbuilt") in hb_plan and hb_plan[ModuleId("hostbuilt")][0] == SemVer4(1, 2, 0, 0, is_build=True),
            f"DependencySolver.resolve_install_plan(is_build=True) failed to discover host_dir/.build archive: {hb_plan}",
        )

        merged_pip_pool = ImmutableVenvPool(yscb_root=heal_root, cache_dir=HostPath(heal_root.path / ".cache"))
        merged_pip_spec = merged_pip_pool.compute_env_spec("extras_grp", {"demo_pkg": ">=1.0", "demo-pkg[cli,http]": "<2.0"})
        check(
            merged_pip_spec.pip_specs == ("demo-pkg[cli,http]<2.0,>=1.0",),
            f"Expected PEP 503 base + extras merge in compute_spec, got {merged_pip_spec.pip_specs}",
        )
        assert_raises_val_error(lambda: touch_env_last_used(HostPath(heal_root.path / ".venv" / "none"), min_interval_sec=True))

        # Verify @build solver and ProviderClient pick identical newest archive when older <ver>.build.zip coexists
        stale_sub = host_build_dir / "syncbuild"
        stale_sub.mkdir(parents=True, exist_ok=True)
        older_named_zip = stale_sub / "1.0.0.build.zip"
        newer_ts_zip = stale_sub / "syncbuild_fresh.zip"
        with zipfile.ZipFile(older_named_zip, "w") as zf_old:
            zf_old.writestr(
                "manifest.json",
                json.dumps({"schema_version": 2, "id": "syncbuild", "version": "1.0.0.0", "description": "stale", "dependencies": {"missing_dep": ">=1.0.0"}}),
            )
            zf_old.writestr("module_entry.py", "MARKER = 'stale'\n")
        with zipfile.ZipFile(newer_ts_zip, "w") as zf_new:
            zf_new.writestr(
                "manifest.json",
                json.dumps({"schema_version": 2, "id": "syncbuild", "version": "1.0.0.0", "description": "fresh"}),
            )
            zf_new.writestr("module_entry.py", "MARKER = 'fresh'\n")
        os.utime(older_named_zip, (1_700_000_100, 1_700_000_100))
        os.utime(newer_ts_zip, (1_700_000_900, 1_700_000_900))
        sb_plan = DependencySolver().resolve_install_plan(
            (PackageRequest(module_id=ModuleId("syncbuild"), is_build=True),),
            {ModuleId("core"): SemVer4.parse("2.0.0.0")},
            heal_prov,
            heal_mirror,
        )
        sb_dest = heal_host.path / "fetched_syncbuild.zip"
        _ = heal_prov.fetch_package_zip(ModuleId("syncbuild"), sb_plan[ModuleId("syncbuild")][0], HostPath(sb_dest))
        with zipfile.ZipFile(sb_dest, "r") as zf_got:
            check(
                zf_got.read("module_entry.py").decode("utf-8") == "MARKER = 'fresh'\n",
                "ProviderClient._find_dot_build_zip must match solver newest mtime archive instead of stale <ver>.build.zip",
            )

        # Verify double-grouped ReDoS, {0,100} ReDoS, overlapping alternation ReDoS, invalid regex, and propertyNames+properties
        redos_target = ModuleId("redos_chk")
        redos_dir = heal_root.path / ".modules" / "redos_chk" / "contributes"
        redos_dir.mkdir(parents=True, exist_ok=True)
        (heal_root.path / ".modules" / "redos_chk" / "manifest.json").write_text(
            json.dumps({"schema_version": 2, "id": "redos_chk", "version": "1.0.0.0", "description": "redos check"}),
            encoding="utf-8",
        )
        redos_mf = (ModuleManifest(id=redos_target, version=SemVer4.parse("1.0.0.0"), description="r"),)

        def _write_redos_bundle(points_props: dict[str, object]) -> None:
            bundle_doc = {
                "target_module": "redos_chk",
                "schema_version": 2,
                "points_schema": {
                    "$schema": "https://json-schema.org/draft/2020-12/schema",
                    "type": "object",
                    "properties": points_props,
                    "additionalProperties": False,
                },
            }
            (redos_dir / "_schema.json").write_text(json.dumps(bundle_doc), encoding="utf-8")

        _write_redos_bundle({"pt": {"type": "string", "pattern": "^[a-z]+$"}})
        (redos_dir / "redos_chk.json").write_text(json.dumps({"pt": "validalpha"}), encoding="utf-8")
        rep_pat_ctrl = ContributesAggregator(yscb_root=heal_root, manifests=redos_mf).validate_all(strict=True)
        check(
            bool(rep_pat_ctrl) and all(r.ok for r in rep_pat_ctrl),
            f"Positive control valid contributes pattern schema must succeed: {rep_pat_ctrl}",
        )

        for bad_pat in ("[unclosed", "a" * 513):
            _write_redos_bundle({"pt": {"type": "string", "pattern": bad_pat}})
            (redos_dir / "redos_chk.json").write_text(json.dumps({"pt": "a" * 28 + "!"}), encoding="utf-8")
            rep_bad = ContributesAggregator(yscb_root=heal_root, manifests=redos_mf).validate_all(strict=True)
            bad_msgs = " | ".join(iss.message for r in rep_bad for iss in r.issues)
            check(
                any(not r.ok for r in rep_bad) and "Unexpected top-level keys" not in bad_msgs,
                f"Expected pattern {bad_pat!r} to be rejected by regex analyzer, got: {rep_bad}",
            )

        pnames_pt_schema: dict[str, object] = {
            "type": "object",
            "properties": {"ok_key": {"type": "string"}},
            "propertyNames": {"type": "string", "pattern": "^[a-z_]+$"},
            "additionalProperties": {"type": "string"},
        }
        _write_redos_bundle({"obj_pt": pnames_pt_schema})
        (redos_dir / "redos_chk.json").write_text(
            json.dumps({"obj_pt": {"ok_key": "v1", "good_extra": "v2"}}),
            encoding="utf-8",
        )
        rep_pnames_ok = ContributesAggregator(yscb_root=heal_root, manifests=redos_mf).validate_all(strict=True)
        check(
            bool(rep_pnames_ok) and all(r.ok for r in rep_pnames_ok),
            f"Positive control propertyNames schema must pass on conforming keys: {rep_pnames_ok}",
        )
        (redos_dir / "redos_chk.json").write_text(
            json.dumps({"obj_pt": {"ok_key": "v1", "BAD-KEY": "v2"}}),
            encoding="utf-8",
        )
        rep_pnames = ContributesAggregator(yscb_root=heal_root, manifests=redos_mf).validate_all(strict=True)
        pnames_msgs = " | ".join(iss.message for r in rep_pnames for iss in r.issues)
        check(
            any(not r.ok for r in rep_pnames) and "BAD-KEY" in pnames_msgs,
            f"propertyNames must specifically reject 'BAD-KEY' when properties is present: {rep_pnames}",
        )

        # Verify Interval-Set AST Regex ReDoS Analyzer catches Unicode/casefold/nested-alt/polynomial ReDoS
        for adv_redos_pat in (
            "^(α|αα)+$",
            "^(漢|漢漢)+$",
            "(?i)^(ab|AB)+$",
            "^(,a?a?)+$",
            "^(,a+a+)+$",
            "^(a(?:b|bc)|c)+$",
            "^((a|aa))+$",
            "^.*.*.*.*b$",
            "a+a+a+a+b",
        ):
            _write_redos_bundle({"pt": {"type": "string", "pattern": adv_redos_pat}})
            (redos_dir / "redos_chk.json").write_text(json.dumps({"pt": "x"}), encoding="utf-8")
            rep_adv_r = ContributesAggregator(yscb_root=heal_root, manifests=redos_mf).validate_all(strict=True)
            adv_msgs = " | ".join(iss.message for r in rep_adv_r for iss in r.issues)
            check(
                any(not r.ok for r in rep_adv_r) and "Unexpected top-level keys" not in adv_msgs,
                f"Expected ReDoS pattern {adv_redos_pat!r} to be rejected by regex analyzer: {rep_adv_r}",
            )

        # Verify uniqueItems numeric normalization ([1, 1.0]) in both prefixItems and items schemas
        _write_redos_bundle(
            {
                "tup_u": {
                    "type": "array",
                    "prefixItems": [{"type": "number"}, {"type": "number"}],
                    "uniqueItems": True,
                }
            }
        )
        (redos_dir / "redos_chk.json").write_text(json.dumps({"tup_u": [1, 2.0]}), encoding="utf-8")
        rep_tu_ok = ContributesAggregator(yscb_root=heal_root, manifests=redos_mf).validate_all(strict=True)
        check(
            bool(rep_tu_ok) and all(r.ok for r in rep_tu_ok),
            f"Positive control prefixItems + uniqueItems [1, 2.0] must pass: {rep_tu_ok}",
        )
        (redos_dir / "redos_chk.json").write_text(json.dumps({"tup_u": [1, 1.0]}), encoding="utf-8")
        rep_tu = ContributesAggregator(yscb_root=heal_root, manifests=redos_mf).validate_all(strict=True)
        tu_msgs = " | ".join(iss.message for r in rep_tu for iss in r.issues)
        check(
            any(not r.ok for r in rep_tu) and "uniqueItems" in tu_msgs,
            f"prefixItems + uniqueItems must specifically reject mathematically equal [1, 1.0]: {rep_tu}",
        )

        # Verify Decimal multipleOf extreme float guard, $ref literal dotted property secret redaction, and uniqueItems [1, 1.0]
        ref_sec_dir = heal_root.path / ".modules" / "refsec"
        ref_sec_dir.mkdir(parents=True, exist_ok=True)
        (ref_sec_dir / "manifest.json").write_text(
            json.dumps({"schema_version": 2, "id": "refsec", "version": "1.0.0.0", "description": "refsec"}),
            encoding="utf-8",
        )
        (ref_sec_dir / "config.schema.json").write_text(
            json.dumps(
                {
                    "$ref": "#/$defs/RootCfg",
                    "$defs": {
                        "RootCfg": {
                            "type": "object",
                            "properties": {
                                "a.b": {"type": "string", "writeOnly": True},
                                "db": {
                                    "type": "object",
                                    "properties": {"secret_pin": {"type": "string", "x-yscb-secret": True}},
                                },
                                "huge": {"type": "number", "multipleOf": 1e-300},
                                "uniq_nums": {"type": "array", "items": {"type": "number"}, "uniqueItems": True},
                            },
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        (heal_root.path / "config" / "refsec").mkdir(parents=True, exist_ok=True)
        (ref_sec_dir / "config.schema.json").write_text(
            json.dumps(
                {
                    "$ref": "#/$defs/RootCfg",
                    "$defs": {
                        "RootCfg": {
                            "type": "object",
                            "properties": {
                                "a.b": {"type": "string", "writeOnly": True},
                                "wrap": {
                                    "type": "object",
                                    "properties": {
                                        "db": {
                                            "type": "object",
                                            "properties": {"pin": {"type": "string", "writeOnly": True}},
                                        }
                                    },
                                },
                                "huge": {"type": "number", "multipleOf": 1e-300},
                                "uniq_nums": {"type": "array", "items": {"type": "number"}, "uniqueItems": True},
                            },
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        (heal_root.path / "config" / "refsec" / "config.project.json").write_text(
            json.dumps({"a.b": "TOP_SECRET_DOT", "wrap": {"db.pin": "NESTED_DOT_SECRET"}}),
            encoding="utf-8",
        )
        heal_cfg.reload()
        red_ref = heal_cfg.get_module_redacted_dict(ModuleId("refsec"))
        check(
            red_ref.get("a.b") == "[REDACTED]"
            and isinstance(red_ref.get("wrap"), dict)
            and red_ref["wrap"].get("db.pin") == "[REDACTED]",
            f"Expected $ref literal dotted writeOnly and nested dotted writeOnly redaction, got {red_ref}",
        )
        expect_yscb_code(lambda: heal_cfg.set_value(ModuleId("refsec"), "uniq_nums", [1, 1.0]), ErrorCode.CONFIG_INVALID)
        # Extreme float quotient 1e305 / 1e-300 must not raise OverflowError
        expect_yscb_code(lambda: heal_cfg.set_value(ModuleId("refsec"), "huge", 1e305), ErrorCode.CONFIG_INVALID)
        shutil.rmtree(ref_sec_dir, ignore_errors=True)
        shutil.rmtree(heal_root.path / "config" / "refsec", ignore_errors=True)
        heal_cfg.reload()

        # Verify locally mirrored pruned release participates in range resolution without allow_yanked
        pruned_mod = ModuleId("prunedrange")
        pruned_zip_bytes_buf = io.BytesIO()
        with zipfile.ZipFile(pruned_zip_bytes_buf, "w") as zf_pr:
            zf_pr.writestr(
                "manifest.json",
                json.dumps({"schema_version": 2, "id": "prunedrange", "version": "1.4.0.0", "description": "pruned local"}),
            )
            zf_pr.writestr("module_entry.py", "pass\n")
        pruned_raw = pruned_zip_bytes_buf.getvalue()
        pruned_sha = hashlib.sha256(pruned_raw).hexdigest()
        pruned_mirror_zip = heal_mirror.get_package_path(pruned_mod, SemVer4.parse("1.4.0.0"))
        pruned_mirror_zip.path.parent.mkdir(parents=True, exist_ok=True)
        pruned_mirror_zip.path.write_bytes(pruned_raw)
        heal_mirror.save_index_cache(
            RemoteModuleIndex(
                module_id=pruned_mod,
                versions=(),
                releases={
                    "1.4.0.0": IndexReleaseRecord(
                        version=SemVer4.parse("1.4.0.0"),
                        sha256=pruned_sha,
                        status="pruned",
                        yanked=False,
                    )
                },
            )
        )
        offline_pruned_prov = ProviderClient(yscb_root=heal_root, default_provider=heal_base_url, offline=True)
        pruned_plan = DependencySolver().resolve_install_plan(
            (PackageRequest(pruned_mod, ">=1.0.0"),),
            {ModuleId("core"): SemVer4.parse("2.0.0.0")},
            offline_pruned_prov,
            heal_mirror,
        )
        check(
            pruned_mod in pruned_plan and pruned_plan[pruned_mod][0] == SemVer4.parse("1.4.0.0"),
            f"Locally mirrored pruned release must satisfy range constraint: {pruned_plan}",
        )

        # Verify restore() honors accepted_sha256 sidecar recorded by install(..., ignore_sha256=True)
        ign_ws = HostPath(heal_host.path.parent / "ign_restore_ws")
        ign_ws.path.mkdir(parents=True, exist_ok=True)
        ign_cfg = ConfigStore(host_dir=ign_ws, yscb_root=ign_ws)
        ign_vault = SnapshotVault(host_dir=ign_ws, yscb_root=ign_ws, policy=SnapshotRetentionPolicy(coalesce_window_sec=0.0))
        ign_pool = ImmutableVenvPool(yscb_root=ign_ws, cache_dir=HostPath(ign_ws.path / ".cache"))
        ign_kvfs = VfsHub(UriMountTable(build_standard_mount_rules(ign_ws, ign_ws, project_root=ign_ws))).for_kernel()
        ign_eng = OfflinePackageEngine(
            host_dir=ign_ws,
            yscb_root=ign_ws,
            config_store=ign_cfg,
            snapshot_vault=ign_vault,
            env_pool=ign_pool,
            vfs=ign_kvfs,
        )
        ign_mod = ModuleId("ignrestore")
        ign_repo_d = ign_ws.path.parent / "ign_repo" / "ignrestore"
        ign_repo_d.mkdir(parents=True, exist_ok=True)
        ign_zip_p = ign_repo_d / "1.0.0.0.zip"
        with zipfile.ZipFile(ign_zip_p, "w") as zf_ig:
            zf_ig.writestr(
                "manifest.json",
                json.dumps({"schema_version": 2, "id": "ignrestore", "version": "1.0.0.0", "description": "ign"}),
            )
            zf_ig.writestr("module_entry.py", "VAL = 1\n")
        (ign_repo_d / "index.json").write_text(
            json.dumps(
                {
                    "module_id": "ignrestore",
                    "versions": ["1.0.0.0"],
                    "releases": {
                        "1.0.0.0": {
                            "version": "1.0.0.0",
                            "sha256": "0" * 64,
                            "status": "active",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        ign_cfg.save_host_config(HostConfig(yscb_root=".", default_provider=str(ign_repo_d.parent), installed_modules={}))
        _ = ign_eng.install((PackageRequest(ign_mod),), ignore_sha256=True)
        shutil.rmtree(ign_ws.path / ".modules" / "ignrestore")
        restored_ign = ign_eng.restore(offline=True)
        check(
            ign_mod in restored_ign.installed and (ign_ws.path / ".modules" / "ignrestore" / "module_entry.py").is_file(),
            f"OfflinePackageEngine.restore() failed to honor accepted_sha256 sidecar: {restored_ign}",
        )
        # Verify AST lookaround ReDoS detection, (?ai) vs (?i) Unicode folding, archive pip spec rejection, and UNIQUE partial array override
        expect_yscb_code(
            lambda: parse_manifest_dict(
                {
                    "schema_version": 2,
                    "id": "badwhl",
                    "version": "1.0.0.0",
                    "description": "bad wheel spec",
                    "pip_dependencies": {"pkg": "./local_pkg-1.0-py3-none-any.whl"},
                }
            ),
            ErrorCode.CONFIG_INVALID,
        )

        uniq_ws = ign_ws.path.parent / "uniq_partial_override_ws"
        (uniq_ws / ".modules" / "donor_a" / "contributes").mkdir(parents=True, exist_ok=True)
        (uniq_ws / "config" / "uniqmod").mkdir(parents=True, exist_ok=True)
        uniq_specs = (ExtensionPointSpec(name="rules_ext", payload_type=_UniqueRulesPoint, description="unique rules"),)
        (uniq_ws / ".modules" / "donor_a" / "contributes" / "uniqmod.json").write_text(
            json.dumps({"rules_ext": {"rules": [{"id": "r1", "name": "Alpha", "note": "v1"}]}}),
            encoding="utf-8",
        )
        (uniq_ws / "config" / "uniqmod" / "contribute.json").write_text(
            json.dumps({"rules_ext": {"rules": [{"id": "r1", "note": "overridden"}]}}),
            encoding="utf-8",
        )
        uniq_manifests = (
            ModuleManifest(id=ModuleId("uniqmod"), version=SemVer4.parse("1.0.0"), description="uniqmod"),
            ModuleManifest(id=ModuleId("donor_a"), version=SemVer4.parse("1.0.0"), description="donor_a"),
        )
        uniq_agg = ContributesAggregator(
            yscb_root=HostPath(uniq_ws),
            manifests=uniq_manifests,
            live_specs={ModuleId("uniqmod"): uniq_specs},
        )
        uniq_reports = uniq_agg.validate_all(strict=True)
        uniq_merged = uniq_agg.aggregate(ModuleId("uniqmod"), strict=True)
        check(
            all(r.ok for r in uniq_reports)
            and uniq_merged.raw_merged == {"rules_ext": {"rules": ({"id": "r1", "name": "Alpha", "note": "overridden"},)}},
            f"Partial project UNIQUE override failed strict validation or merge: {uniq_reports} / {uniq_merged}",
        )

        # Verify cyclic anyOf->$ref and diamond DAG bounds
        cyc_ws = uniq_ws.parent / "cyc_and_diamond_ws"
        (cyc_ws / ".modules" / "cyc_tgt" / "contributes").mkdir(parents=True, exist_ok=True)
        (cyc_ws / ".modules" / "cyc_don" / "contributes").mkdir(parents=True, exist_ok=True)
        (cyc_ws / "config" / "cyc_tgt").mkdir(parents=True, exist_ok=True)
        defs_dia = {f"D{i}": {"anyOf": [{"$ref": f"#/$defs/D{i+1}"}] * 4} for i in range(15)}
        defs_dia["D15"] = {
            "type": "object",
            "properties": {"secret_tok": {"type": "string", "x-yscb-secret": True}, "pub": {"type": "string"}},
        }
        defs_dia["CycNode"] = {
            "anyOf": [
                {"$ref": "#/$defs/CycNode"},
                {"type": "array", "items": {"type": "string"}},
            ]
        }
        cyc_bundle = ContributesSchemaBundle(
            schema_version=2,
            target_module=ModuleId("cyc_tgt"),
            points_schema={
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$defs": defs_dia,
                "type": "object",
                "properties": {
                    "items": {"$ref": "#/$defs/CycNode", "x-yscb-merge": "append"},
                    "cfg": {"$ref": "#/$defs/D0"},
                },
            },
        )
        (cyc_ws / ".modules" / "cyc_tgt" / "contributes" / "_schema.json").write_text(
            json.dumps(cyc_bundle.to_json()),
            encoding="utf-8",
        )
        (cyc_ws / ".modules" / "cyc_tgt" / "config.schema.json").write_text(
            json.dumps({"$defs": defs_dia, "$ref": "#/$defs/D0"}),
            encoding="utf-8",
        )

        (cyc_ws / ".modules" / "cyc_don" / "contributes" / "cyc_tgt.json").write_text(
            json.dumps({"items": ["alpha"], "cfg": {"secret_tok": "s", "pub": "p"}}),
            encoding="utf-8",
        )
        cyc_mfs = (
            ModuleManifest(id=ModuleId("cyc_tgt"), version=SemVer4.parse("1.0.0"), description="cyc_tgt"),
            ModuleManifest(id=ModuleId("cyc_don"), version=SemVer4.parse("1.0.0"), description="cyc_don"),
        )
        t_dag0 = time.perf_counter()
        cyc_agg = ContributesAggregator(yscb_root=HostPath(cyc_ws), manifests=cyc_mfs)
        cyc_rep = cyc_agg.validate_all(strict=True)
        cyc_res = cyc_agg.aggregate(ModuleId("cyc_tgt"), strict=True)
        cfg_store_dia = ConfigStore(host_dir=HostPath(cyc_ws), yscb_root=HostPath(cyc_ws))
        cfg_store_dia.set_value(ModuleId("cyc_tgt"), "secret_tok", "top_secret_val", local=False)
        cfg_store_dia.set_value(ModuleId("cyc_tgt"), "pub", "visible_val", local=False)
        red_dia = cfg_store_dia.get_module_redacted_dict(ModuleId("cyc_tgt"))
        dag_elapsed = time.perf_counter() - t_dag0
        check(
            all(r.ok for r in cyc_rep)
            and cyc_res.raw_merged.get("items") == ("alpha",)
            and red_dia.get("secret_tok") == "[REDACTED]"
            and red_dia.get("pub") == "visible_val"
            and dag_elapsed < 1.5,
            f"Cyclic anyOf/$ref or diamond DAG check failed ({dag_elapsed:.3f}s): {cyc_rep} / {cyc_res} / {red_dia}",
        )

        # Verify $ref with sibling description memoization, negative diamond branch caching, dangling/direct-cyclic $ref fail-closed, and const/type-list/items:false rules
        ref_desc_ws = cyc_ws.parent / "ref_desc_and_failclosed_ws"
        for m_name in ("desc_tgt", "desc_don", "dangling_tgt", "dangling_don", "selfcyc_tgt", "selfcyc_don", "kw_tgt", "kw_don_bad"):
            (ref_desc_ws / ".modules" / m_name / "contributes").mkdir(parents=True, exist_ok=True)
            (ref_desc_ws / ".modules" / m_name / "manifest.json").write_text(
                json.dumps({"id": m_name, "version": "1.0.0", "description": m_name}),
                encoding="utf-8",
            )
        desc_defs: dict[str, object] = {
            "RecTree": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "child": {"$ref": "#/$defs/RecTree", "description": "nested recursive node"},
                },
                "required": ["name"],
                "additionalProperties": False,
            },
            "StrictIntLeaf": {"type": "integer", "minimum": 100},
        }
        for idx_d in range(18):
            nxt_ref = "#/$defs/StrictIntLeaf" if idx_d == 17 else f"#/$defs/NegD{idx_d + 1}"
            desc_defs[f"NegD{idx_d}"] = {
                "anyOf": [
                    {"$ref": nxt_ref, "description": f"left_{idx_d}"},
                    {"$ref": nxt_ref, "description": f"right_{idx_d}"},
                ]
            }
        (ref_desc_ws / ".modules" / "desc_tgt" / "contributes" / "_schema.json").write_text(
            json.dumps(
                ContributesSchemaBundle(
                    schema_version=2,
                    target_module=ModuleId("desc_tgt"),
                    points_schema={
                    "$defs": desc_defs,
                    "type": "object",
                    "properties": {
                        "tree": {
                            "x-yscb-merge": "override",
                            "$ref": "#/$defs/RecTree",
                            "description": "top tree entry",
                        },
                        "fallback_val": {
                            "x-yscb-merge": "override",
                            "anyOf": [
                                {"$ref": "#/$defs/NegD0", "description": "failing integer diamond"},
                                {"type": "string"},
                            ],
                        },
                    },
                    "additionalProperties": False,
                    },
                ).to_json()
            ),
            encoding="utf-8",
        )
        (ref_desc_ws / ".modules" / "desc_don" / "contributes" / "desc_tgt.json").write_text(
            json.dumps({"tree": {"name": "root", "child": {"name": "leaf"}}, "fallback_val": "str_ok"}),
            encoding="utf-8",
        )
        (ref_desc_ws / "config" / "desc_tgt").mkdir(parents=True, exist_ok=True)
        (ref_desc_ws / ".modules" / "desc_tgt" / "config.schema.json").write_text(
            json.dumps(
                {
                    "$defs": desc_defs,
                    "type": "object",
                    "properties": {
                        "val": {
                            "anyOf": [
                                {"$ref": "#/$defs/NegD0", "description": "failing integer diamond"},
                                {"type": "string"},
                            ],
                            "default": "ok_default",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        t_neg0 = time.perf_counter()
        desc_mfs = (
            ModuleManifest(id=ModuleId("desc_tgt"), version=SemVer4.parse("1.0.0"), description="desc_tgt"),
            ModuleManifest(id=ModuleId("desc_don"), version=SemVer4.parse("1.0.0"), description="desc_don"),
        )
        desc_agg = ContributesAggregator(yscb_root=HostPath(ref_desc_ws), manifests=desc_mfs)
        desc_rep = desc_agg.validate_all(strict=True)
        desc_res = desc_agg.aggregate(ModuleId("desc_tgt"), strict=True)
        cfg_neg = ConfigStore(host_dir=HostPath(ref_desc_ws), yscb_root=HostPath(ref_desc_ws))
        cfg_neg.set_value(ModuleId("desc_tgt"), "val", "accepted_after_diamond_miss", local=False)
        neg_elapsed = time.perf_counter() - t_neg0
        check(
            all(r.ok for r in desc_rep)
            and isinstance(desc_res.raw_merged.get("tree"), Mapping)
            and desc_res.raw_merged.get("fallback_val") == "str_ok"
            and neg_elapsed < 1.0,
            f"$ref sibling description or negative diamond memoization failed ({neg_elapsed:.3f}s): {desc_rep} / {desc_res}",
        )

        # Dangling $ref and direct self-cyclic $ref must fail closed
        (ref_desc_ws / ".modules" / "dangling_tgt" / "contributes" / "_schema.json").write_text(
            json.dumps(
                ContributesSchemaBundle(
                    schema_version=2,
                    target_module=ModuleId("dangling_tgt"),
                    points_schema={"type": "object", "properties": {"x": {"$ref": "#/$defs/DoesNotExist"}}},
                ).to_json()
            ),
            encoding="utf-8",
        )
        (ref_desc_ws / ".modules" / "dangling_don" / "contributes" / "dangling_tgt.json").write_text(
            json.dumps({"x": "anything"}),
            encoding="utf-8",
        )
        dang_rep = ContributesAggregator(
            yscb_root=HostPath(ref_desc_ws),
            manifests=(
                ModuleManifest(id=ModuleId("dangling_tgt"), version=SemVer4.parse("1.0.0"), description="d"),
                ModuleManifest(id=ModuleId("dangling_don"), version=SemVer4.parse("1.0.0"), description="d"),
            ),
        ).validate_all(strict=True)
        check(any(not r.ok for r in dang_rep), f"Dangling $ref must fail closed: {dang_rep}")

        (ref_desc_ws / ".modules" / "selfcyc_tgt" / "contributes" / "_schema.json").write_text(
            json.dumps(
                ContributesSchemaBundle(
                    schema_version=2,
                    target_module=ModuleId("selfcyc_tgt"),
                    points_schema={
                        "$defs": {"Loop": {"$ref": "#/$defs/Loop"}},
                        "type": "object",
                        "properties": {"x": {"$ref": "#/$defs/Loop"}},
                    },
                ).to_json()
            ),
            encoding="utf-8",
        )
        (ref_desc_ws / ".modules" / "selfcyc_don" / "contributes" / "selfcyc_tgt.json").write_text(
            json.dumps({"x": 1}),
            encoding="utf-8",
        )
        sc_rep = ContributesAggregator(
            yscb_root=HostPath(ref_desc_ws),
            manifests=(
                ModuleManifest(id=ModuleId("selfcyc_tgt"), version=SemVer4.parse("1.0.0"), description="s"),
                ModuleManifest(id=ModuleId("selfcyc_don"), version=SemVer4.parse("1.0.0"), description="s"),
            ),
        ).validate_all(strict=True)
        check(any(not r.ok for r in sc_rep), f"Direct self-cyclic $ref must fail closed: {sc_rep}")

        # const, union type list, and items: false enforcement
        (ref_desc_ws / ".modules" / "kw_tgt" / "contributes" / "_schema.json").write_text(
            json.dumps(
                ContributesSchemaBundle(
                    schema_version=2,
                    target_module=ModuleId("kw_tgt"),
                    points_schema={
                        "type": "object",
                        "properties": {
                            "fixed": {"const": "v2"},
                            "multi": {"type": ["string", "integer"]},
                            "empty_arr": {"type": "array", "items": False},
                        },
                    },
                ).to_json()
            ),
            encoding="utf-8",
        )
        (ref_desc_ws / ".modules" / "kw_don_bad" / "contributes" / "kw_tgt.json").write_text(
            json.dumps({"fixed": "v1", "multi": True, "empty_arr": [1]}),
            encoding="utf-8",
        )
        kw_rep = ContributesAggregator(
            yscb_root=HostPath(ref_desc_ws),
            manifests=(
                ModuleManifest(id=ModuleId("kw_tgt"), version=SemVer4.parse("1.0.0"), description="k"),
                ModuleManifest(id=ModuleId("kw_don_bad"), version=SemVer4.parse("1.0.0"), description="k"),
            ),
        ).validate_all(strict=True)
        check(
            any(not r.ok and len(r.errors) >= 3 for r in kw_rep),
            f"Expected const, union type list, and items:false errors: {kw_rep}",
        )

        # Verify extract_json_schema_defaults with $ref+description cycle/DAG, cyclic anyOf $ref in ConfigStore, and tuple/prefixItems secret redaction
        defs_ext_dag: dict[str, object] = {
            "L14": {"type": "object", "properties": {"v": {"type": "integer", "default": 1}}},
            "RecDefNode": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "default": "leaf"},
                    "left": {"$ref": "#/$defs/RecDefNode", "description": "left branch"},
                },
            },
        }
        for i_lv in range(13, -1, -1):
            defs_ext_dag[f"L{i_lv}"] = {
                "type": "object",
                "properties": {
                    "a": {"$ref": f"#/$defs/L{i_lv + 1}", "description": "a"},
                    "b": {"$ref": f"#/$defs/L{i_lv + 1}", "description": "b"},
                },
            }
        ext_defaults = extract_json_schema_defaults(
            {
                "type": "object",
                "properties": {
                    "rec": {"$ref": "#/$defs/RecDefNode", "description": "rec"},
                    "dag": {"$ref": "#/$defs/L0", "description": "dag"},
                    "tail_cfg": {"type": "object", "properties": {"port": {"type": "integer", "default": 8080}}},
                },
            },
            defs_ext_dag,
        )
        check(
            ext_defaults.get("tail_cfg") == {"port": 8080},
            f"extract_json_schema_defaults dropped trailing defaults under $ref+description cycle/DAG: {ext_defaults}",
        )

        (ref_desc_ws / ".modules" / "cyc_any_cfg").mkdir(parents=True, exist_ok=True)
        (ref_desc_ws / "config" / "cyc_any_cfg").mkdir(parents=True, exist_ok=True)
        (ref_desc_ws / ".modules" / "cyc_any_cfg" / "config.schema.json").write_text(
            json.dumps(
                {
                    "type": "object",
                    "properties": {"expr": {"$ref": "#/$defs/Expr"}},
                    "additionalProperties": False,
                    "$defs": {
                        "Expr": {"anyOf": [{"$ref": "#/$defs/SubExpr"}, {"type": "integer"}]},
                        "SubExpr": {"anyOf": [{"$ref": "#/$defs/Expr"}, {"type": "string"}]},
                    },
                }
            ),
            encoding="utf-8",
        )
        cfg_neg.set_value(ModuleId("cyc_any_cfg"), "expr", 42, local=False)
        (ref_desc_ws / ".modules" / "het_red_cfg").mkdir(parents=True, exist_ok=True)
        (ref_desc_ws / "config" / "het_red_cfg").mkdir(parents=True, exist_ok=True)
        (ref_desc_ws / "config" / "het_red_cfg" / "config.project.json").write_text(
            json.dumps({"pair": [{"label": "open_ep"}, {"label": "hidden_ep"}]}),
            encoding="utf-8",
        )
        het_red_doc = cfg_neg.get_module_redacted_dict(ModuleId("het_red_cfg"), schema_cls=_HetTupleCfg)
        check(
            het_red_doc == {"pair": [{"label": "open_ep"}, {"label": "[REDACTED]"}]},
            f"Fixed heterogeneous tuple secret redaction over-masked public item: {het_red_doc}",
        )

        # Verify percent-encoded double-slash UNC file:// rejection on all platforms
        for enc_unc_uri in ("file:///%2Fevil.com/share/a", "file:///%5C%5Cevil.com/share/a"):
            expect_yscb_code(
                lambda u=enc_unc_uri: heal_prov.fetch_index(ModuleId("core"), provider=u),
                ErrorCode.CONFIG_INVALID,
            )

        # Verify lexical UNC blocking in project_root / config_binding without external lstat, coordinate globs in spaces,
        # readonly compose closure protection over module.source://, and rogue module readonly rejection
        ro_guard_host = ref_desc_ws.parent / "ro_compose_guard_host"
        ro_guard_yscb = ro_guard_host / "ys_codebase"
        (ro_guard_yscb / "config" / "core").mkdir(parents=True, exist_ok=True)
        (ro_guard_yscb / ".modules" / "rogue_sp" / "contributes").mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            HostPath(ro_guard_yscb / ".modules" / "rogue_sp" / "manifest.json"),
            {"id": "rogue_sp", "version": "1.0.0.0", "description": "Rogue space module"},
        )
        atomic_write_json(
            HostPath(ro_guard_yscb / "config" / "core" / "config.project.json"),
            {"project_root": r"\\evil.example\share\proj"},
        )
        ro_cfg_store = ConfigStore(host_dir=HostPath(ro_guard_host), yscb_root=HostPath(ro_guard_yscb))
        unc_proj_res = resolve_workspace_project_root(HostPath(ro_guard_host), ro_cfg_store)
        check(
            unc_proj_res.project_root is None and not unc_proj_res.disabled,
            f"Expected external UNC project_root to be lexically rejected: {unc_proj_res}",
        )
        atomic_write_json(
            HostPath(ro_guard_yscb / "config" / "core" / "config.project.json"),
            {"project_root": ".."},
        )
        ro_cfg_store.reload()

        # Coordinate globs in non-readonly project spaces must pass strict validation
        atomic_write_json(
            HostPath(ro_guard_yscb / "config" / "core" / "contribute.json"),
            {
                "spaces": {
                    "source": {
                        "entries": ["module.source://"],
                        "include": ["module.source://**/*.py"],
                        "exclude": ["project://release/**/*.zip"],
                    }
                }
            },
        )
        agg_glob_ok = ContributesAggregator(
            yscb_root=HostPath(ro_guard_yscb),
            manifests=(),
            live_specs={ModuleId("core"): core_builtin_extension_points()},
        )
        glob_merged = agg_glob_ok.aggregate(ModuleId("core"), strict=True)
        glob_spaces = extract_parsed_space_contributions(glob_merged)
        check(
            any(sp.space_id == SpaceId("project", "source") for sp in glob_spaces),
            f"Expected coordinate globs in non-readonly project space to succeed: {glob_spaces}",
        )

        # Indirect readonly compose of project/source (which contains module.source://) and rogue donor readonly must be rejected
        atomic_write_json(
            HostPath(ro_guard_yscb / ".modules" / "rogue_sp" / "contributes" / "core.json"),
            {"spaces": {"readonly": {"entries": ["module.source://other_mod"]}}},
        )
        atomic_write_json(
            HostPath(ro_guard_yscb / "config" / "core" / "contribute.json"),
            {
                "spaces": {
                    "source": {"entries": ["module.source://"]},
                    "readonly": {"compose": ["project/source"]},
                }
            },
        )
        mf_rogue_sp = parse_manifest_dict({"id": "rogue_sp", "version": "1.0.0.0", "description": "Rogue space module"})
        agg_ro_bad = ContributesAggregator(
            yscb_root=HostPath(ro_guard_yscb),
            manifests=(mf_rogue_sp,),
            live_specs={ModuleId("core"): core_builtin_extension_points()},
        )
        expect_yscb_code(
            lambda: agg_ro_bad.aggregate(ModuleId("core"), strict=True),
            ErrorCode.CONTRIBUTES_INVALID,
        )
        non_strict_ro = agg_ro_bad.aggregate(ModuleId("core"), strict=False)
        parsed_ro_filtered = extract_parsed_space_contributions(non_strict_ro)
        check(
            any(sp.space_id == SpaceId("project", "source") for sp in parsed_ro_filtered)
            and all(sp.space_id.name != "readonly" for sp in parsed_ro_filtered),
            f"Expected invalid readonly spaces to be dropped while preserving valid project/source: {parsed_ro_filtered}",
        )

        # Verify warm _disk_bundles absent-entry cache does not mask replaced symlink/directory _schema.json
        warm_abs_ws = ro_guard_yscb.parent / "warm_absent_schema_ws"
        (warm_abs_ws / ".modules" / "no_sc_mod" / "contributes").mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            HostPath(warm_abs_ws / ".modules" / "no_sc_mod" / "manifest.json"),
            {"id": "no_sc_mod", "version": "1.0.0.0", "description": "no schema"},
        )
        warm_abs_agg = ContributesAggregator(
            yscb_root=HostPath(warm_abs_ws),
            manifests=(
                ModuleManifest(id=ModuleId("no_sc_mod"), version=SemVer4.parse("1.0.0.0"), description="no schema"),
            ),
        )
        check(
            warm_abs_agg.get_schema_bundle(ModuleId("no_sc_mod")) is None,
            "Expected initial absent _schema.json to return None and populate (-1,-1,-1) cache",
        )
        sc_dir_trap = warm_abs_ws / ".modules" / "no_sc_mod" / "contributes" / "_schema.json"
        sc_dir_trap.mkdir(parents=True, exist_ok=True)
        expect_yscb_code(
            lambda: warm_abs_agg.get_schema_bundle(ModuleId("no_sc_mod")),
            ErrorCode.CONTRIBUTES_INVALID,
        )
        sc_dir_trap.rmdir()
        check(
            warm_abs_agg.get_schema_bundle(ModuleId("no_sc_mod")) is None,
            "Expected absent _schema.json after removing directory trap to return None cleanly",
        )

        # Verify SnapshotVault.restore_snapshot rolls back config/ and storage/ if unlinking host yscb.config.json fails
        snap_rb_dir = ro_guard_yscb.parent / "snap_unlink_rb_ws"
        snap_rb_host = snap_rb_dir / "host"
        snap_rb_yscb = snap_rb_host / ".yscb"
        (snap_rb_yscb / "config" / "m").mkdir(parents=True, exist_ok=True)
        (snap_rb_yscb / "storage" / "m").mkdir(parents=True, exist_ok=True)
        (snap_rb_yscb / "config" / "m" / "c.json").write_text('{"v": 1}', encoding="utf-8")
        (snap_rb_yscb / "storage" / "m" / "s.txt").write_text("s1", encoding="utf-8")
        rb_vault = SnapshotVault(host_dir=HostPath(snap_rb_host), yscb_root=HostPath(snap_rb_yscb))
        pre_host_snap = rb_vault.create_snapshot("before_host_cfg")
        check(pre_host_snap is not None, 'Expected non-None initial snapshot')
        snap_id_pre = pre_host_snap.snapshot_id if pre_host_snap is not None else ''
        (snap_rb_host / "yscb.config.json").write_text('{"yscb_root": ".yscb", "default_provider": "https://ex", "installed_modules": {}}', encoding="utf-8")
        (snap_rb_yscb / "config" / "m" / "c.json").write_text('{"v": 2}', encoding="utf-8")
        (snap_rb_yscb / "storage" / "m" / "s.txt").write_text("s2", encoding="utf-8")
        orig_unlink = os.unlink

        def _deny_host_cfg_unlink(p: object, *_a: object, **_kw: object) -> None:
            if str(p).endswith("yscb.config.json"):
                raise PermissionError("Simulated locked yscb.config.json")
            orig_unlink(str(p))

        with unittest.mock.patch("core.metadata.config.snapshot.os.unlink", side_effect=_deny_host_cfg_unlink):
            expect_yscb_code(
                lambda: rb_vault.restore_snapshot(snap_id_pre),
                ErrorCode.CONFIG_INVALID,
            )
        check(
            (snap_rb_host / "yscb.config.json").is_file()
            and json.loads((snap_rb_yscb / "config" / "m" / "c.json").read_text(encoding="utf-8")) == {"v": 2}
            and (snap_rb_yscb / "storage" / "m" / "s.txt").read_text(encoding="utf-8") == "s2",
            "Failed host config unlink must roll back config/ and storage/ to live pre-restore state",
        )

        # Verify OfflinePackageEngine.remove materializes reduced colocated .venv for surviving Tier 1 siblings
        rm_coloc_dir = ro_guard_yscb.parent / "rm_coloc_env_ws"
        rm_host = rm_coloc_dir / "host"
        rm_yscb = rm_host / ".yscb"
        for sub_m, dep_pkg in (("sib_a", "alpha-lib"), ("sib_b", "beta-lib")):
            m_root = rm_yscb / ".modules" / sub_m
            m_root.mkdir(parents=True, exist_ok=True)
            atomic_write_json(
                HostPath(m_root / "manifest.json"),
                {
                    "id": sub_m,
                    "version": "1.0.0.0",
                    "description": sub_m,
                    "venv_group": "shared_coloc",
                    "pip_dependencies": {dep_pkg: "==1.0.0"},
                },
            )
        core_m_root = rm_yscb / ".modules" / "core"
        core_m_root.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            HostPath(core_m_root / "manifest.json"),
            {"id": "core", "version": "2.0.0.0", "description": "core"},
        )
        atomic_write_json(
            HostPath(rm_host / "yscb.config.json"),
            {
                "yscb_root": ".yscb",
                "default_provider": "https://example.invalid/providers",
                "installed_modules": {
                    "core": {"version": "2.0.0.0", "installed_at": "2026-12-05T00:00:00Z", "provider": "https://example.invalid/providers"},
                    "sib_a": {"version": "1.0.0.0", "installed_at": "2026-12-05T00:00:00Z", "provider": "https://example.invalid/providers"},
                    "sib_b": {"version": "1.0.0.0", "installed_at": "2026-12-05T00:00:00Z", "provider": "https://example.invalid/providers"},
                },
            },
        )
        rm_cfg_store = ConfigStore(host_dir=HostPath(rm_host), yscb_root=HostPath(rm_yscb))
        rm_pool = ImmutableVenvPool(yscb_root=HostPath(rm_yscb), cache_dir=HostPath(rm_yscb / ".cache"))
        ensured_specs_seen: list[EnvSpec] = []

        def _fake_ensure_env(spec: EnvSpec, **_kw: object) -> EnvBuildResult:
            return _build_fake_env_result(
                rm_yscb,
                spec,
                seen=ensured_specs_seen,
                created_at_utc="2026-12-05T00:00:00Z",
                chmod_exec=False,
            )

        rm_vfs = VfsHub(UriMountTable(build_standard_mount_rules(HostPath(rm_host), HostPath(rm_yscb)))).for_kernel()
        rm_engine = OfflinePackageEngine(
            host_dir=HostPath(rm_host),
            yscb_root=HostPath(rm_yscb),
            config_store=rm_cfg_store,
            snapshot_vault=SnapshotVault(host_dir=HostPath(rm_host), yscb_root=HostPath(rm_yscb)),
            env_pool=rm_pool,
            vfs=rm_vfs,
        )
        with unittest.mock.patch.object(rm_pool, "ensure_env", side_effect=_fake_ensure_env):
            rm_rep = rm_engine.remove((ModuleId("sib_b"),))
        surviving_spec = rm_rep.env_specs.get(ModuleId("sib_a"))
        check(
            surviving_spec is not None
            and surviving_spec.pip_specs == ("alpha-lib==1.0.0",)
            and any(s.dirname == surviving_spec.dirname for s in ensured_specs_seen)
            and (rm_yscb / ".venv" / surviving_spec.dirname / ".yscb_env_meta.json").is_file(),
            f"OfflinePackageEngine.remove failed to materialize reduced colocated .venv for surviving sibling: {rm_rep} / {ensured_specs_seen}",
        )
    finally:
        sbx_ctx.stop()
        heal_srv.shutdown()
        heal_srv.server_close()
        heal_th.join(timeout=2.0)


def _build_fake_env_result(
    yscb_root: Path,
    spec: EnvSpec,
    *,
    seen: list[EnvSpec],
    created_at_utc: str,
    chmod_exec: bool = False,
) -> EnvBuildResult:
    seen.append(spec)
    ed = yscb_root / ".venv" / spec.dirname
    py_rel = "Scripts/python.exe" if IS_WINDOWS else "bin/python"
    (ed / ("Scripts" if IS_WINDOWS else "bin")).mkdir(parents=True, exist_ok=True)
    py_path = ed / py_rel
    py_path.write_text("", encoding="utf-8")
    if chmod_exec and not IS_WINDOWS:
        os.chmod(py_path, 0o755)
    (ed / "pyvenv.cfg").write_text("include-system-site-packages = false\n", encoding="utf-8")
    atomic_write_json(
        HostPath(ed / ".yscb_env_meta.json"),
        {
            "group": spec.group,
            "env_hash": spec.env_hash.short(16),
            "py_tag": spec.py_tag,
            "platform_tag": spec.platform_tag,
            "pip_specs": list(spec.pip_specs),
            "created_at_utc": created_at_utc,
            "last_used_epoch_sec": 1.0,
            "complete": True,
        },
    )
    return EnvBuildResult(
        spec=spec,
        env_dir=HostPath(ed),
        python_exe=HostPath(py_path),
        reused=False,
        duration_ms=1,
    )


@dataclass(frozen=True, slots=True)
class _PubEp:
    label: str = "pub"


@dataclass(frozen=True, slots=True)
class _SecEp:
    label: str = secret_field(default="sec")


@dataclass(frozen=True, slots=True)
class _HetTupleCfg:
    pair: tuple[_PubEp, _SecEp] = field(default_factory=lambda: (_PubEp("open_ep"), _SecEp("hidden_ep")))


def _verify_remove_isolation_venv_group_case_and_dir_lease(base_root: Path) -> None:
    # Verify case-insensitive reserved mod_ prefix rejection on manifest venv_group
    for bad_grp in ("MOD_ast", "Mod_shared"):
        expect_yscb_code(
            lambda g=bad_grp: parse_manifest_dict(
                {"id": "grp_probe", "version": "1.0.0.0", "description": "reserved group probe", "venv_group": g}
            ),
            ErrorCode.CONFIG_INVALID,
        )

    # Verify offline remove() isolates unrelated corrupt Tier 1 venvs while rebuilding affected shared venv_group siblings
    iso_dir = base_root / "remove_iso_lease_suite"
    iso_host = iso_dir / "host"
    iso_yscb = iso_host / ".yscb"
    mod_defs: tuple[tuple[str, dict[str, str], Optional[str]], ...] = (
        ("core", {}, None),
        ("mod_x", {"pkg-x": "==1.0.0"}, None),
        ("mod_y", {"missing-wheel-y": "==9.9.9"}, None),
        ("coloc_a", {"alpha-coloc": "==1.0.0"}, "shared_pair"),
        ("coloc_b", {"beta-coloc": "==1.0.0"}, "shared_pair"),
    )
    installed_doc: dict[str, object] = {}
    for mid, pip_deps, vgrp in mod_defs:
        m_dir = iso_yscb / ".modules" / mid
        m_dir.mkdir(parents=True, exist_ok=True)
        mf_doc: dict[str, object] = {
            "id": mid,
            "version": "2.0.0.0" if mid == "core" else "1.0.0.0",
            "description": mid,
            "pip_dependencies": pip_deps,
        }
        if vgrp is not None:
            mf_doc["venv_group"] = vgrp
        atomic_write_json(HostPath(m_dir / "manifest.json"), mf_doc)
        installed_doc[mid] = {
            "version": "2.0.0.0" if mid == "core" else "1.0.0.0",
            "installed_at": "2026-12-11T00:00:00Z",
            "provider": "https://example.invalid/providers",
        }
    atomic_write_json(
        HostPath(iso_host / "yscb.config.json"),
        {
            "yscb_root": ".yscb",
            "default_provider": "https://example.invalid/providers",
            "installed_modules": installed_doc,
        },
    )
    corrupt_y_spec = ImmutableVenvPool.compute_env_spec("mod_mod_y", {"missing-wheel-y": "==9.9.9"})
    corrupt_y_dir = iso_yscb / ".venv" / corrupt_y_spec.dirname
    corrupt_y_dir.mkdir(parents=True, exist_ok=True)
    (corrupt_y_dir / ".yscb_env_meta.json").write_text("{corrupt_json", encoding="utf-8")

    iso_cfg_store = ConfigStore(host_dir=HostPath(iso_host), yscb_root=HostPath(iso_yscb))
    iso_pool = ImmutableVenvPool(yscb_root=HostPath(iso_yscb), cache_dir=HostPath(iso_yscb / ".cache"))
    iso_vfs = VfsHub(UriMountTable(build_standard_mount_rules(HostPath(iso_host), HostPath(iso_yscb)))).for_kernel()
    iso_engine = OfflinePackageEngine(
        host_dir=HostPath(iso_host),
        yscb_root=HostPath(iso_yscb),
        config_store=iso_cfg_store,
        snapshot_vault=SnapshotVault(host_dir=HostPath(iso_host), yscb_root=HostPath(iso_yscb)),
        env_pool=iso_pool,
        vfs=iso_vfs,
    )
    rm_x_rep = iso_engine.remove((ModuleId("mod_x"),))
    check(
        rm_x_rep.removed == (ModuleId("mod_x"),)
        and not (iso_yscb / ".modules" / "mod_x").exists()
        and (iso_yscb / ".modules" / "mod_y" / "manifest.json").is_file(),
        f"Removing independent Tier 1 mod_x must not fail due to unrelated corrupt mod_y venv: {rm_x_rep}",
    )

    ensured_after_coloc_rm: list[EnvSpec] = []

    def _materialize_coloc_stub(spec: EnvSpec, **_kw: object) -> EnvBuildResult:
        return _build_fake_env_result(
            iso_yscb,
            spec,
            seen=ensured_after_coloc_rm,
            created_at_utc="2026-12-11T00:00:00Z",
            chmod_exec=True,
        )

    with unittest.mock.patch.object(iso_pool, "ensure_env", side_effect=_materialize_coloc_stub):
        rm_coloc_rep = iso_engine.remove((ModuleId("coloc_b"),))
    surviving_coloc = rm_coloc_rep.env_specs.get(ModuleId("coloc_a"))
    check(
        surviving_coloc is not None
        and surviving_coloc.group == "shared_pair"
        and surviving_coloc.pip_specs == ("alpha-coloc==1.0.0",)
        and {s.dirname for s in ensured_after_coloc_rm} == {surviving_coloc.dirname},
        f"Removing shared venv_group sibling must ensure only reduced sibling venv, not unrelated mod_y: {ensured_after_coloc_rm}",
    )

    # Verify ensure_env refuses to delete a corrupt env directory while a shared dir lease is active
    lease_dir = iso_dir / "ensure_dir_lease_ws"
    lease_yscb = lease_dir / ".yscb"
    lease_cache = lease_yscb / ".cache"
    lease_wheels = lease_dir / "wheels"
    lease_yscb.mkdir(parents=True, exist_ok=True)
    lease_cache.mkdir(parents=True, exist_ok=True)
    _build_pure_wheel(lease_wheels, "lease-guard-pkg", "lease_guard_pkg", "1.0.0", 7)
    lease_pool = ImmutableVenvPool(yscb_root=HostPath(lease_yscb), cache_dir=HostPath(lease_cache))
    lease_spec = ImmutableVenvPool.compute_env_spec("lease_guard", {"lease-guard-pkg": "==1.0.0"})
    built_env = lease_pool.ensure_env(lease_spec, offline=True, wheel_cache_dir=HostPath(lease_wheels))
    active_lease = acquire_env_lease_for_python(lease_pool, built_env.python_exe)
    check(active_lease is not None, "Expected active shared dir lease for built Tier 1 venv")
    try:
        marker_f = built_env.env_dir.path / "leased_sentinel.txt"
        marker_f.write_text("still_leased", encoding="utf-8")
        (built_env.env_dir.path / ".yscb_env_meta.json").write_text("{broken_meta", encoding="utf-8")
        check(not lease_pool.is_env_ready(lease_spec), "Corrupt env metadata must mark env not ready")
        expect_yscb_code(
            lambda: lease_pool.ensure_env(lease_spec, offline=True, wheel_cache_dir=HostPath(lease_wheels)),
            ErrorCode.ENV_BUILD_FAILED,
        )
        check(
            built_env.env_dir.path.is_dir()
            and marker_f.is_file()
            and marker_f.read_text(encoding="utf-8") == "still_leased",
            "ensure_env must preserve leased env directory when exclusive dir lock is busy",
        )
    finally:
        if active_lease is not None:
            active_lease.release()


def _verify_snapshot_sole_prev_copy_and_tx_local_fallback(base_root: Path) -> None:
    # Verify SnapshotVault preserves dead-PID .tmp_prev_config_* when live config/ is absent, then sweeps once live config/ returns
    suite_dir = base_root / "snap_sole_tx_fb_suite"
    sole_host = suite_dir / "sole_prev_ws" / "host"
    sole_yscb = sole_host / ".yscb"
    sole_prev_dir = sole_yscb / ".tmp_prev_config_999999_dead"
    sole_prev_dir.mkdir(parents=True, exist_ok=True)
    sole_prev_file = sole_prev_dir / "sole.json"
    sole_prev_file.write_text('{"preserved": true}', encoding="utf-8")
    sole_vault = SnapshotVault(
        host_dir=HostPath(sole_host),
        yscb_root=HostPath(sole_yscb),
        policy=SnapshotRetentionPolicy(coalesce_window_sec=0.0),
    )
    _ = sole_vault.create_snapshot("without_live_config", force=True)
    check(
        sole_prev_dir.is_dir() and sole_prev_file.is_file(),
        "SnapshotVault must preserve dead-PID .tmp_prev_config_* when live config/ does not exist",
    )
    live_cfg_dir = sole_yscb / "config"
    live_cfg_dir.mkdir(parents=True, exist_ok=True)
    (live_cfg_dir / "live.json").write_text('{"live": true}', encoding="utf-8")
    _ = sole_vault.create_snapshot("with_live_config", force=True)
    check(
        not sole_prev_dir.exists(),
        "SnapshotVault must sweep dead-PID .tmp_prev_config_* once live config/ exists",
    )

    # Verify failed package install rollback still restores local configs via tx guard when SnapshotVault.restore_snapshot raises YscbError
    tx_ws = suite_dir / "tx_local_fb_ws"
    tx_host = tx_ws / "host"
    tx_yscb = tx_host / ".yscb"
    tx_prov = tx_ws / "prov"
    (tx_yscb / ".modules" / "core").mkdir(parents=True, exist_ok=True)
    atomic_write_json(
        HostPath(tx_yscb / ".modules" / "core" / "manifest.json"),
        {"id": "core", "version": "2.0.0.0", "description": "core"},
    )
    pkg_bytes, pkg_sha = _build_module_zip_bytes("txmod", "1.0.0.0")
    (tx_prov / "txmod").mkdir(parents=True, exist_ok=True)
    (tx_prov / "txmod" / "1.0.0.0.zip").write_bytes(pkg_bytes)
    atomic_write_json(
        HostPath(tx_prov / "txmod" / "index.json"),
        {
            "module_id": "txmod",
            "versions": ["1.0.0.0"],
            "releases": {
                "1.0.0.0": {
                    "version": "1.0.0.0",
                    "status": "active",
                    "urgency": "recommended",
                    "yanked": False,
                    "sha256": pkg_sha,
                    "filename": "1.0.0.0.zip",
                    "dependencies": {},
                }
            },
        },
    )
    orig_host_cfg: dict[str, object] = {
        "yscb_root": ".yscb",
        "default_provider": str(tx_prov.resolve()),
        "installed_modules": {
            "core": {
                "version": "2.0.0.0",
                "installed_at": "2026-12-11T00:00:00Z",
                "provider": str(tx_prov.resolve()),
            }
        },
    }
    orig_host_local: dict[str, object] = {"default_provider": str(tx_prov.resolve())}
    orig_mod_local: dict[str, object] = {"api_token": "orig_mod_local"}
    host_cfg_f = tx_host / "yscb.config.json"
    host_local_f = tx_host / "yscb.config.local.json"
    mod_local_f = tx_yscb / "config.local" / "txmod" / "config.local.json"
    atomic_write_json(HostPath(host_cfg_f), orig_host_cfg)
    atomic_write_json(HostPath(host_local_f), orig_host_local)
    atomic_write_json(HostPath(mod_local_f), orig_mod_local)

    tx_cfg_store = ConfigStore(host_dir=HostPath(tx_host), yscb_root=HostPath(tx_yscb))
    tx_vault = SnapshotVault(
        host_dir=HostPath(tx_host),
        yscb_root=HostPath(tx_yscb),
        policy=SnapshotRetentionPolicy(coalesce_window_sec=0.0),
    )
    tx_pool = ImmutableVenvPool(yscb_root=HostPath(tx_yscb), cache_dir=HostPath(tx_yscb / ".cache"))
    tx_vfs = VfsHub(UriMountTable(build_standard_mount_rules(HostPath(tx_host), HostPath(tx_yscb)))).for_kernel()
    tx_engine = OfflinePackageEngine(
        host_dir=HostPath(tx_host),
        yscb_root=HostPath(tx_yscb),
        config_store=tx_cfg_store,
        snapshot_vault=tx_vault,
        env_pool=tx_pool,
        vfs=tx_vfs,
    )
    restore_calls: list[bool] = []

    def _fail_restore_snapshot(*_a: object, **_kw: object) -> SnapshotMeta:
        restore_calls.append(True)
        raise YscbError(ErrorCode.CONFIG_INVALID, "Simulated snapshot restore failure")

    def _mutate_locals_then_fail(_cfg: HostConfig) -> None:
        atomic_write_json(HostPath(mod_local_f), {"api_token": "mutated_mod_local"})
        atomic_write_json(HostPath(host_local_f), {"default_provider": "https://mutated-local.invalid"})
        atomic_write_json(HostPath(host_cfg_f), {**orig_host_cfg, "default_provider": "https://corrupted.invalid"})
        raise YscbError(ErrorCode.CONFIG_INVALID, "Simulated commit failure after local mutation")

    with (
        unittest.mock.patch.object(tx_vault, "restore_snapshot", side_effect=_fail_restore_snapshot),
        unittest.mock.patch.object(tx_cfg_store, "save_host_config", side_effect=_mutate_locals_then_fail),
    ):
        expect_yscb_code(
            lambda: tx_engine.install((PackageRequest(ModuleId("txmod"), version_spec="==1.0.0.0"),), offline=False),
            ErrorCode.CONFIG_INVALID,
        )
    check(
        restore_calls == [True]
        and json.loads(mod_local_f.read_text(encoding="utf-8")) == orig_mod_local
        and json.loads(host_local_f.read_text(encoding="utf-8")) == orig_host_local
        and json.loads(host_cfg_f.read_text(encoding="utf-8")) == orig_host_cfg,
        f"Tx guard rollback mismatch: restore_calls={restore_calls} mod_local={mod_local_f.read_text(encoding='utf-8')} host_local={host_local_f.read_text(encoding='utf-8')}",
    )

def _verify_update_checker_versioning_and_restore_installed_at(base_root: Path) -> None:
    ws = base_root / "ver_polish_ws"
    host_dir = HostPath(ws / "host")
    yscb_root = HostPath(ws / "host" / ".yscb")
    repo_dir = ws / "repo"
    for d in (host_dir.path, yscb_root.path, repo_dir / "core", repo_dir / "plug"):
        d.mkdir(parents=True, exist_ok=True)

    # 1. evaluate_module_candidate: same-major lock, effective_core filtering, and core@build exemption
    plug_idx = RemoteModuleIndex(
        module_id=ModuleId("plug"),
        versions=(
            SemVer4.parse("2.0.0.0"),
            SemVer4.parse("2.1.0.0"),
            SemVer4.parse("3.0.0.0"),
        ),
        releases={
            "2.0.0.0": IndexReleaseRecord(version=SemVer4.parse("2.0.0.0"), sha256="a" * 64, status="active"),
            "2.1.0.0": IndexReleaseRecord(
                version=SemVer4.parse("2.1.0.0"),
                sha256="b" * 64,
                status="active",
                dependencies={ModuleId("core"): VersionConstraint.parse(">=2.2.0.0")},
                urgency=ReleaseUrgency.CRITICAL,
                summary="Needs core 2.2",
            ),
            "3.0.0.0": IndexReleaseRecord(
                version=SemVer4.parse("3.0.0.0"),
                sha256="c" * 64,
                status="active",
                dependencies={ModuleId("core"): VersionConstraint.parse(">=2.0.0.0")},
            ),
        },
    )
    check(
        UpdateChecker.evaluate_module_candidate(
            ModuleId("plug"),
            SemVer4.parse("2.0.0.0"),
            plug_idx,
            effective_core_version=SemVer4.parse("2.0.0.0"),
        )
        is None,
        "Cross-major 3.0.0.0 and core-incompatible 2.1.0.0 must both be excluded",
    )
    cand_batch = UpdateChecker.evaluate_module_candidate(
        ModuleId("plug"),
        SemVer4.parse("2.0.0.0"),
        plug_idx,
        effective_core_version=SemVer4.parse("2.2.0.0"),
    )
    check(
        cand_batch is not None
        and cand_batch.latest_version == SemVer4.parse("2.1.0.0")
        and cand_batch.max_urgency == ReleaseUrgency.CRITICAL,
        f"Expected effective_core=2.2.0.0 to unlock plug 2.1.0.0: {cand_batch}",
    )
    cand_build = UpdateChecker.evaluate_module_candidate(
        ModuleId("plug"),
        SemVer4.parse("2.0.0.0"),
        plug_idx,
        effective_core_version=SemVer4.parse("2.0.0.build"),
    )
    check(
        cand_build is not None and cand_build.latest_version == SemVer4.parse("2.1.0.0"),
        f"Expected core@build to bypass core constraint filter: {cand_build}",
    )

    # 2. Subprocess check_if_due: effective_core batch upgrade, core@build exemption, and yscb.py __version__ directional drift + fallback
    (repo_dir / "core" / "index.json").write_text(
        json.dumps(
            {
                "module_id": "core",
                "versions": ["2.0.0.0", "2.2.0.0"],
                "releases": {
                    "2.0.0.0": {"sha256": "a" * 64, "status": "active"},
                    "2.2.0.0": {"sha256": "d" * 64, "status": "active"},
                },
            }
        ),
        encoding="utf-8",
    )
    (repo_dir / "plug" / "index.json").write_text(
        json.dumps(
            {
                "module_id": "plug",
                "versions": ["2.0.0.0", "2.1.0.0", "3.0.0.0"],
                "releases": {
                    "2.0.0.0": {"sha256": "a" * 64, "status": "active"},
                    "2.1.0.0": {"sha256": "b" * 64, "status": "active", "dependencies": {"core": ">=2.2.0.0"}},
                    "3.0.0.0": {"sha256": "c" * 64, "status": "active", "dependencies": {"core": ">=2.0.0.0"}},
                },
            }
        ),
        encoding="utf-8",
    )
    uc_script = r"""
from pathlib import Path
import sys
from core.foundation import HostPath, ModuleId, SemVer4
from core.metadata.config import ConfigStore, HostConfig, InstalledModuleRecord
from core.packaging.installer import ProviderClient, UpdateChecker

host_dir = HostPath(Path(sys.argv[1]))
yscb_root = HostPath(Path(sys.argv[2]))
repo_dir = Path(sys.argv[3])
remote_yscb = repo_dir / "yscb.py"
local_yscb = host_dir.path / "yscb.py"

cfg = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
cfg.save_host_config(HostConfig(yscb_root=".yscb", default_provider=str(repo_dir), installed_modules={
    ModuleId("core"): InstalledModuleRecord(version=SemVer4.parse("2.0.0.0"), installed_at="2025-01-01T00:00:00Z", provider=str(repo_dir)),
    ModuleId("plug"): InstalledModuleRecord(version=SemVer4.parse("2.0.0.0"), installed_at="2025-01-01T00:00:00Z", provider=str(repo_dir)),
}))
prov = ProviderClient(yscb_root=yscb_root, default_provider=str(repo_dir), offline=False)
uc = UpdateChecker(host_dir=host_dir, yscb_root=yscb_root, config_store=cfg, provider=prov, self_update_url=str(remote_yscb))

local_yscb.write_text('__version__ = "2.0.0.0"\n# local\n', encoding="utf-8")
remote_yscb.write_text('__version__ = "1.9.0.0"\n# older remote\n', encoding="utf-8")
r1 = uc.check_if_due(force=True, offline=False)
plug_c1 = next((c for c in r1.candidates if c.module_id == ModuleId("plug")), None)
if not (r1.yscb_host_drift is False and plug_c1 is not None and plug_c1.latest_version == SemVer4.parse("2.1.0.0")):
    raise SystemExit(f"Case 1 failed: {r1!r}")

remote_yscb.write_text('__version__: Final[str] = "2.0.0.0"\n# same ver diff body\n', encoding="utf-8")
r2 = uc.check_if_due(force=True, offline=False)
if r2.yscb_host_drift is not False:
    raise SystemExit(f"Case 2 same version drift failed: {r2!r}")

remote_yscb.write_text('__version__: Final[str] = "2.0.0.1"\n', encoding="utf-8")
r3 = uc.check_if_due(force=True, offline=False)
if r3.yscb_host_drift is not True:
    raise SystemExit(f"Case 3 newer version drift failed: {r3!r}")

remote_yscb.write_text('# legacy launcher without version\n', encoding="utf-8")
r4 = uc.check_if_due(force=True, offline=False)
if r4.yscb_host_drift is not True:
    raise SystemExit(f"Case 4 missing version sha fallback failed: {r4!r}")

cfg.save_host_config(HostConfig(yscb_root=".yscb", default_provider=str(repo_dir), installed_modules={
    ModuleId("core"): InstalledModuleRecord(version=SemVer4.parse("2.0.0.build"), installed_at="2025-01-01T00:00:00Z", provider=str(repo_dir)),
    ModuleId("plug"): InstalledModuleRecord(version=SemVer4.parse("2.0.0.0"), installed_at="2025-01-01T00:00:00Z", provider=str(repo_dir)),
}))
r5 = uc.check_if_due(force=True, offline=False)
plug_c5 = next((c for c in r5.candidates if c.module_id == ModuleId("plug")), None)
if not (plug_c5 is not None and plug_c5.latest_version == SemVer4.parse("2.1.0.0")):
    raise SystemExit(f"Case 5 core@build exemption failed: {r5!r}")
"""
    proc_uc = subprocess.run(
        [sys.executable, "-B", "-c", uc_script, str(host_dir.path), str(yscb_root.path), str(repo_dir)],
        env=_build_sanitized_subprocess_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30.0,
        check=False,
    )
    check(proc_uc.returncode == 0, f"UpdateChecker versioning subprocess failed: {proc_uc.stderr or proc_uc.stdout}")

    # 3. Unchanged restore() preserves installed_at & ConfigStore.detect_installed_module_drift()
    core_b, core_sha = _build_module_zip_bytes("core", "2.0.0.0")
    plug_b, plug_sha = _build_module_zip_bytes("plug", "2.0.0.0", dependencies={"core": ">=2.0.0.0"})
    (repo_dir / "core" / "2.0.0.0.zip").write_bytes(core_b)
    (repo_dir / "core" / "index.json").write_text(
        json.dumps({"module_id": "core", "versions": ["2.0.0.0"], "releases": {"2.0.0.0": {"sha256": core_sha, "status": "active"}}}),
        encoding="utf-8",
    )
    (repo_dir / "plug" / "2.0.0.0.zip").write_bytes(plug_b)
    (repo_dir / "plug" / "index.json").write_text(
        json.dumps({"module_id": "plug", "versions": ["2.0.0.0"], "releases": {"2.0.0.0": {"sha256": plug_sha, "status": "active"}}}),
        encoding="utf-8",
    )
    store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
    store.save_host_config(HostConfig(yscb_root=".yscb", default_provider=str(repo_dir), installed_modules={}))
    vault = SnapshotVault(host_dir=host_dir, yscb_root=yscb_root, policy=SnapshotRetentionPolicy(max_snapshots=3))
    pool = ImmutableVenvPool(yscb_root=yscb_root, cache_dir=HostPath(yscb_root.path / ".cache"))
    vfs = VfsHub(UriMountTable(build_standard_mount_rules(host_dir, yscb_root))).for_kernel()
    eng = OfflinePackageEngine(host_dir=host_dir, yscb_root=yscb_root, config_store=store, snapshot_vault=vault, env_pool=pool, vfs=vfs)
    _ = eng.install((PackageRequest(ModuleId("core"), version_spec="==2.0.0.0"), PackageRequest(ModuleId("plug"), version_spec="==2.0.0.0")))
    pinned_ts = "2025-01-02T03:04:05Z"
    cur_c = store.load_host_config()
    store.save_host_config(
        HostConfig(
            yscb_root=cur_c.yscb_root,
            default_provider=cur_c.default_provider,
            installed_modules={
                m: InstalledModuleRecord(version=r.version, installed_at=pinned_ts, provider=r.provider)
                for m, r in cur_c.installed_modules.items()
            },
        )
    )
    _ = eng.restore(offline=True)
    after_restore = store.load_host_config()
    check(
        after_restore.installed_modules[ModuleId("core")].installed_at == pinned_ts
        and after_restore.installed_modules[ModuleId("plug")].installed_at == pinned_ts,
        f"Unchanged restore() must preserve installed_at: {after_restore.installed_modules}",
    )
    check(store.detect_installed_module_drift() == (), f"Expected zero drift after clean restore: {store.detect_installed_module_drift()}")
    extra_dir = yscb_root.path / ".modules" / "extra_untracked"
    extra_dir.mkdir(parents=True, exist_ok=True)
    (extra_dir / "manifest.json").write_text(json.dumps({"id": "extra_untracked", "version": "1.0.0.0", "description": "Extra"}), encoding="utf-8")
    plug_mf_p = yscb_root.path / ".modules" / "plug" / "manifest.json"
    plug_mf_doc = json.loads(plug_mf_p.read_text(encoding="utf-8"))
    plug_mf_doc["version"] = "1.9.0.0"
    plug_mf_p.write_text(json.dumps(plug_mf_doc), encoding="utf-8")
    drifts = {str(d["module_id"]): d for d in store.detect_installed_module_drift()}
    check(
        drifts.get("plug", {}).get("kind") == "version_mismatch"
        and drifts.get("extra_untracked", {}).get("kind") == "untracked_on_disk",
        f"Expected version_mismatch and untracked_on_disk drift: {drifts}",
    )


from contextlib import contextmanager
from typing import Iterator

from dev.testing import LogicalTestFixture, e2e_test, test_timeout


@contextmanager
def _without_yscb_offline_env() -> Iterator[None]:
    """Allow local loopback 127.0.0.1 mock HTTP mirror tests under dev test's default offline worker."""
    prev = os.environ.pop("YSCB_OFFLINE", None)
    try:
        yield
    finally:
        if prev is not None:
            os.environ["YSCB_OFFLINE"] = prev


class TestMetadataPackaging(LogicalTestFixture):
    """Decomposed test_metadata_packaging.py checks."""

    def test_metadata_config_and_snapshot_vault(self) -> None:
        _verify_metadata_config_and_snapshot_vault(self.temp_dir)

    def test_metadata_contributes_engine(self) -> None:
        _verify_metadata_contributes_engine(self.temp_dir)

    @e2e_test
    @test_timeout(120_000)
    def test_packaging_env_pool_probe_and_gc(self) -> None:
        _verify_packaging_env_pool_probe_and_gc(self.temp_dir)

    def test_manifest_parser_core_metadata_and_env_leases(self) -> None:
        _verify_manifest_parser_core_metadata_and_env_leases(self.temp_dir)

    @e2e_test
    @test_timeout(120_000)
    def test_packaging_installer_engine_and_update_checker(self) -> None:
        with _without_yscb_offline_env():
            _verify_packaging_installer_engine_and_update_checker(self.temp_dir)

    @e2e_test
    @test_timeout(60_000)
    def test_boundary_hardening_and_tx_recovery(self) -> None:
        with _without_yscb_offline_env():
            _verify_boundary_hardening_and_tx_recovery(self.temp_dir)

    @e2e_test
    @test_timeout(60_000)
    def test_build_packages_and_error_passthrough(self) -> None:
        with _without_yscb_offline_env():
            _verify_build_packages_and_error_passthrough(self.temp_dir)

    @e2e_test
    @test_timeout(60_000)
    def test_locked_workspace_dirs_snapshot_and_tx_rollback(self) -> None:
        _verify_locked_workspace_dirs_snapshot_and_tx_rollback(self.temp_dir)

    def test_migration_rollback_storage_local(self) -> None:
        _verify_migration_rollback_storage_local(self.temp_dir)

    def test_schema_fail_closed_aggregator_and_binding_guards(self) -> None:
        _verify_schema_fail_closed_aggregator_and_binding_guards(self.temp_dir)

    def test_deployer_backup_preservation_and_root_mode_safety(self) -> None:
        _verify_deployer_backup_preservation_and_root_mode_safety(self.temp_dir)

    def test_remove_rollback_uri_override_and_vo_schema(self) -> None:
        _verify_remove_rollback_uri_override_and_vo_schema(self.temp_dir)

    def test_recursive_secret_redaction_bucket_override_and_mirror_override(self) -> None:
        _verify_recursive_secret_redaction_bucket_override_and_mirror_override(self.temp_dir)

    @e2e_test
    @test_timeout(120_000)
    def test_sidecar_tx_http_sha_snapshot_fp_locales_and_env_locks(self) -> None:
        with _without_yscb_offline_env():
            _verify_sidecar_tx_http_sha_snapshot_fp_locales_and_env_locks(self.temp_dir)

    @e2e_test
    @test_timeout(120_000)
    def test_remove_isolation_venv_group_case_and_dir_lease(self) -> None:
        with tempfile.TemporaryDirectory(prefix="y2_") as _td:
            _verify_remove_isolation_venv_group_case_and_dir_lease(Path(_td))

    def test_snapshot_sole_prev_copy_and_tx_local_fallback(self) -> None:
        _verify_snapshot_sole_prev_copy_and_tx_local_fallback(self.temp_dir)

    def test_deployer_precompiles_dual_opt_bytecode_quietly(self) -> None:
        _verify_deployer_precompiles_dual_opt_bytecode_quietly(self.temp_dir)

    def test_deployer_staging_rename_lock_retry_and_inplace_fallback(self) -> None:
        _verify_deployer_staging_rename_lock_retry_and_inplace_fallback(self.temp_dir)

    def test_update_checker_throttled_cache_prunes_stale_candidates_and_drift(self) -> None:
        _verify_update_checker_throttled_cache_prunes_stale_candidates_and_drift(self.temp_dir)

    @e2e_test
    @test_timeout(60_000)
    def test_update_checker_versioning_and_restore_installed_at(self) -> None:
        with _without_yscb_offline_env():
            _verify_update_checker_versioning_and_restore_installed_at(self.temp_dir)

    def test_dag_convergence_aggregator_and_solver(self) -> None:
        _verify_dag_convergence_aggregator_and_solver(self.temp_dir)

    def test_uri_scheme_config_binding_semantic_uri_and_storage_root_boundary(self) -> None:
        _verify_uri_scheme_config_binding_semantic_uri_and_storage_root_boundary(self.temp_dir)

    def test_task04_secret_only_redaction_schema_defaults_and_os_locale(self) -> None:
        _verify_task04_secret_only_redaction_schema_defaults_and_os_locale(self.temp_dir)


def _verify_uri_scheme_config_binding_semantic_uri_and_storage_root_boundary(base_root: Path) -> None:
    from core.metadata.contributes.workspace_builtins import is_control_plane_reserved_path

    ws = base_root / "uri_cfg_bind_semantic"
    host_p = ws / "host"
    yscb_p = host_p / ".yscb"
    proj_p = host_p / "project"
    for d in (
        host_p,
        proj_p,
        yscb_p / ".modules" / "docmod" / "contributes",
        yscb_p / ".modules" / "core" / "contributes",
        yscb_p / "config" / "core",
        yscb_p / "config" / "docmod",
    ):
        d.mkdir(parents=True, exist_ok=True)
    host_hp = HostPath(host_p)
    yscb_hp = HostPath(yscb_p)
    proj_hp = HostPath(proj_p)

    (host_p / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "default_provider": "file://local", "installed_modules": {}}),
        encoding="utf-8",
    )
    (yscb_p / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": "project"}),
        encoding="utf-8",
    )
    (yscb_p / "config" / "docmod" / "config.project.json").write_text(
        json.dumps(
            {
                "std_dir": "storage.local://@/published/standards",
                "proj_dir": "project://docs/specs",
                "undef_dir": "!undefined",
                "empty_dir": "   ",
                "bad_uri": "project://../escape",
                "foreign_stg": "storage.local://other/secret",
                "cfg_local": "config.local://other/secret",
                "kernel_dir": "yscb://.modules",
                "core_ref": "storage.local://@/core_bound",
            }
        ),
        encoding="utf-8",
    )
    (yscb_p / ".modules" / "docmod" / "contributes" / "core.json").write_text(
        json.dumps(
            {
                "uri_schemes": {
                    "docmod.std": {"config_binding": "docmod.std_dir"},
                    "docmod.proj": {"config_binding": "docmod.proj_dir"},
                    "docmod.undef": {"config_binding": "docmod.undef_dir"},
                    "docmod.empty": {"config_binding": "docmod.empty_dir"},
                    "docmod.bad": {"config_binding": "docmod.bad_uri"},
                    "docmod.foreign": {"config_binding": "docmod.foreign_stg"},
                    "docmod.cfgloc": {"config_binding": "docmod.cfg_local"},
                    "docmod.kdir": {"config_binding": "docmod.kernel_dir"},
                }
            }
        ),
        encoding="utf-8",
    )
    (yscb_p / ".modules" / "core" / "contributes" / "core.json").write_text(
        json.dumps(
            {
                "uri_schemes": {
                    "core.mod_data": {"config_binding": "docmod.core_ref"},
                }
            }
        ),
        encoding="utf-8",
    )

    manifests = (
        ModuleManifest(id=ModuleId("core"), version=SemVer4.parse("2.0.0.0"), description="core"),
        ModuleManifest(id=ModuleId("docmod"), version=SemVer4.parse("2.0.0.0"), description="docmod"),
    )
    agg = ContributesAggregator(
        yscb_root=yscb_hp,
        manifests=manifests,
        live_specs={ModuleId("core"): core_builtin_extension_points()},
    )
    core_agg = agg.aggregate(ModuleId("core"), strict=False)
    cfg_store = ConfigStore(host_dir=host_hp, yscb_root=yscb_hp)
    specs = {s.scheme: s for s in extract_validated_uri_schemes(host_hp, cfg_store, core_agg)}

    check(
        "docmod.std" in specs
        and specs["docmod.std"].target_uri == SemanticUri("storage.local", "docmod/published/standards")
        and specs["docmod.std"].target_path is None,
        f"Expected docmod.std to resolve @/ SemanticUri in config_binding: {specs.get('docmod.std')}",
    )
    check(
        "docmod.proj" in specs
        and specs["docmod.proj"].target_uri == SemanticUri("project", "docs/specs")
        and specs["docmod.proj"].target_path is None,
        f"Expected docmod.proj to resolve project:// SemanticUri: {specs.get('docmod.proj')}",
    )
    check(
        "core.mod_data" in specs
        and specs["core.mod_data"].target_uri == SemanticUri("storage.local", "docmod/core_bound")
        and specs["core.mod_data"].target_path is None,
        f"Expected core-owned config_binding to bind @/ via bound_mod_id: {specs.get('core.mod_data')}",
    )
    for unbound_name in ("docmod.undef", "docmod.empty"):
        check(
            unbound_name in specs
            and specs[unbound_name].target_uri is None
            and specs[unbound_name].target_path is None,
            f"Expected {unbound_name} to remain unbound: {specs.get(unbound_name)}",
        )
    for dropped_name in ("docmod.bad", "docmod.foreign", "docmod.cfgloc", "docmod.kdir"):
        check(
            dropped_name not in specs,
            f"Invalid or unauthorized SemanticUri config_binding '{dropped_name}' must be discarded: {specs.get(dropped_name)}",
        )

    for allowed_rel in (
        ("storage", "mod_a"),
        ("storage.local", "mod_a"),
        (".cache", "mod_a"),
        ("storage.local", "mod_a", "data.db"),
    ):
        check(
            is_control_plane_reserved_path(
                HostPath(yscb_p.joinpath(*allowed_rel)),
                yscb_root=yscb_hp,
                host_dir=host_hp,
                project_root=proj_hp,
                allow_any_module_storage=True,
            )
            is False,
            f"2-segment or deeper valid module storage path must be allowed: {allowed_rel}",
        )
    for reserved_rel in (
        ("storage",),
        ("storage.local",),
        (".cache",),
        ("storage", "core"),
        ("storage", "project"),
        ("storage.local", "core"),
        ("storage.local", "project"),
        (".cache", "wheels"),
        (".cache", "locks"),
        (".cache", "daemon"),
        (".cache", "logs"),
        ("storage.local", "BAD_UPPER"),
        ("config", "mod_a"),
        ("config.local", "mod_a"),
    ):
        check(
            is_control_plane_reserved_path(
                HostPath(yscb_p.joinpath(*reserved_rel)),
                yscb_root=yscb_hp,
                host_dir=host_hp,
                project_root=proj_hp,
                allow_any_module_storage=True,
            )
            is True,
            f"Bare root or reserved second segment must remain blocked: {reserved_rel}",
        )


def _verify_dag_convergence_aggregator_and_solver(base_root: Path) -> None:
    ws_dir = base_root / "dag_conv_agg"
    ws_dir.mkdir(parents=True, exist_ok=True)
    yscb_root = HostPath(ws_dir / ".yscb")
    target_mod = ModuleId("host-dag")
    manifest_specs: list[ModuleManifest] = []
    for mod_nm, dep_names in (
        ("cyc-b", ("cyc-a",)),
        ("cyc-a", ("cyc-b",)),
        ("top", ("mid-a", "mid-b", "ghost")),
        ("mid-b", ("core", "mid-b")),
        ("mid-a", ("core",)),
        ("core", ()),
    ):
        ctb_dir = yscb_root.path / ".modules" / mod_nm / "contributes"
        ctb_dir.mkdir(parents=True, exist_ok=True)
        (ctb_dir / "host-dag.json").write_text(json.dumps({"items": [mod_nm]}), encoding="utf-8")
        manifest_specs.append(
            ModuleManifest(
                id=ModuleId(mod_nm),
                version=SemVer4.parse("2.0.0.0"),
                description=mod_nm,
                dependencies={ModuleId(d): VersionConstraint.parse(">=2.0.0.0") for d in dep_names},
            )
        )

    agg = ContributesAggregator(
        yscb_root=yscb_root,
        manifests=tuple(manifest_specs),
        live_specs={
            target_mod: (
                ExtensionPointSpec(
                    name="items",
                    payload_type=tuple[str, ...],
                    merge_strategy=MergeStrategy.EXTEND,
                ),
            )
        },
    )
    merged = agg.aggregate(target_mod)
    items = list(merged.raw_merged.get("items", ()))
    check(
        items == ["core", "mid-a", "mid-b", "top", "cyc-a", "cyc-b"],
        f"ContributesAggregator compile_dag convergence order mismatch: {items}",
    )

    rel_dir = base_root / "dag_conv_solver_rel"
    for mod_nm, deps in (
        ("core", {}),
        ("left", {"core": ">=2.0.0.0"}),
        ("right", {"core": ">=2.0.0.0", "right": ">=2.0.0.0"}),
        ("top", {"right": ">=2.0.0.0", "left": ">=2.0.0.0"}),
    ):
        m_rel = rel_dir / mod_nm
        m_rel.mkdir(parents=True, exist_ok=True)
        z_name = f"{mod_nm}-2.0.0.0.zip"
        z_path = m_rel / z_name
        with zipfile.ZipFile(z_path, "w") as zf:
            zf.writestr(
                "manifest.json",
                json.dumps({"schema_version": 2, "id": mod_nm, "version": "2.0.0.0", "dependencies": deps}),
            )
        sha_hex = hashlib.sha256(z_path.read_bytes()).hexdigest()
        (m_rel / "index.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "module_id": mod_nm,
                    "versions": ["2.0.0.0"],
                    "releases": {
                        "2.0.0.0": {
                            "version": "2.0.0.0",
                            "filename": z_name,
                            "sha256": sha_hex,
                            "dependencies": deps,
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
    solver_ws = base_root / "dag_conv_solver_ws"
    solver_root = HostPath(solver_ws / ".yscb")
    solver_root.path.mkdir(parents=True, exist_ok=True)
    solver_prov = ProviderClient(
        yscb_root=solver_root,
        default_provider=str(rel_dir),
        offline=False,
        timeout_sec=5.0,
        host_dir=HostPath(solver_ws),
    )
    solver_mirror = MirrorStore(yscb_root=solver_root)
    solved_plan = DependencySolver().resolve_install_plan(
        (PackageRequest(module_id=ModuleId("top"), version_spec="==2.0.0.0"),),
        {},
        solver_prov,
        solver_mirror,
    )
    plan_order = [m.value for m in solved_plan.keys()]
    check(
        plan_order == ["core", "left", "right", "top"],
        f"DependencySolver compile_dag topological order mismatch: {plan_order}",
    )


def _verify_task04_secret_only_redaction_schema_defaults_and_os_locale(base_root: Path) -> None:
    import locale as _locale_mod
    from core.metadata.config import parse_locale_chain_tokens

    ws = base_root / "task04_cfg_matrix"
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


def _verify_deployer_precompiles_dual_opt_bytecode_quietly(tmp_path: Path) -> None:
    """W9-P1: materialize_module quietly precompiles opt=0 and opt=1 .pyc with final co_filename."""
    import contextlib
    import importlib.util
    import marshal

    ws = tmp_path / "precompile_ws"
    yscb_root_path = ws / "yscb"
    (yscb_root_path / ".modules").mkdir(parents=True, exist_ok=True)
    host_dir = HostPath(ws)
    yscb_root = HostPath(yscb_root_path)
    store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
    vfs = VfsHub(
        UriMountTable(build_standard_mount_rules(host_dir, yscb_root, project_root=host_dir))
    ).for_kernel()
    deployer = AtomicPackageDeployer(yscb_root=yscb_root, config_store=store, vfs=vfs)

    pkg_zip = tmp_path / "premod.zip"
    with zipfile.ZipFile(pkg_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "manifest.json",
            json.dumps(
                {
                    "schema_version": 2,
                    "id": "premod",
                    "version": "1.0.0.0",
                    "description": "Precompile verification module",
                }
            ),
        )
        zf.writestr("module_entry.py", "VALUE = 42\n")
        zf.writestr("assets/broken_sample.py", "def broken(:\n")

    stderr_buf = io.StringIO()
    with contextlib.redirect_stderr(stderr_buf):
        deployer.materialize_module(ModuleId("premod"), HostPath(pkg_zip))

    check(stderr_buf.getvalue() == "", f"Precompile must stay quiet on broken .py asset, got: {stderr_buf.getvalue()!r}")
    installed_py = yscb_root_path / ".modules" / "premod" / "module_entry.py"
    check(installed_py.is_file(), "Installed module_entry.py missing")
    for opt_arg in ("", 1):
        pyc_path = Path(importlib.util.cache_from_source(str(installed_py), optimization=opt_arg))
        check(pyc_path.is_file(), f"Missing precompiled bytecode for optimization={opt_arg!r}: {pyc_path}")
        code_obj = marshal.loads(pyc_path.read_bytes()[16:])
        check(
            code_obj.co_filename == str(installed_py),
            f"Precompiled co_filename must point to final path, got {code_obj.co_filename!r}",
        )


def _verify_deployer_staging_rename_lock_retry_and_inplace_fallback(tmp_path: Path) -> None:
    """Verify virtiofs/NTFS staging->target PermissionError triggers lock retry & inplace fallback."""
    import errno
    import core.packaging.installer.deployer as dep_mod

    ws = tmp_path / "staging_lock_ws"
    yscb_root_path = ws / "yscb"
    (yscb_root_path / ".modules").mkdir(parents=True, exist_ok=True)
    host_dir = HostPath(ws)
    yscb_root = HostPath(yscb_root_path)
    store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
    vfs = VfsHub(
        UriMountTable(build_standard_mount_rules(host_dir, yscb_root, project_root=host_dir))
    ).for_kernel()
    deployer = AtomicPackageDeployer(yscb_root=yscb_root, config_store=store, vfs=vfs)

    v1_bytes, _ = _build_module_zip_bytes(
        "lockmod",
        "1.0.0.0",
        extra_files={"payload.py": b"VER = 1\n", "stale.py": b"OLD = True\n"},
    )
    v2_bytes, _ = _build_module_zip_bytes(
        "lockmod",
        "2.0.0.0",
        extra_files={"payload.py": b"VER = 2\n", "fresh.py": b"NEW = True\n"},
    )
    v1_zip = tmp_path / "lockmod_v1.zip"
    v2_zip = tmp_path / "lockmod_v2.zip"
    v1_zip.write_bytes(v1_bytes)
    v2_zip.write_bytes(v2_bytes)
    target_dir = yscb_root_path / ".modules" / "lockmod"
    orig_replace = os.replace

    # Case 1: Transient EACCES on staging -> target (2 failures, 3rd succeeds via retry without inplace fallback)
    transient_attempts = 0
    inplace_called = 0
    orig_inplace = dep_mod._inplace_atomic_sync_directory

    def _transient_replace(src: str, dst: str) -> None:
        nonlocal transient_attempts
        if os.path.basename(str(src)).startswith(".staging_lockmod_") and str(dst) == str(target_dir):
            transient_attempts += 1
            if transient_attempts <= 2:
                raise PermissionError(errno.EACCES, "Permission denied", src, None, dst)
        orig_replace(src, dst)

    def _counting_inplace(*args: object, **kwargs: object) -> None:
        nonlocal inplace_called
        inplace_called += 1
        orig_inplace(*args, **kwargs)  # type: ignore[arg-type]

    with (
        mock.patch.object(dep_mod, "_DIR_REPLACE_RETRY_DELAYS", (0.0, 0.0, 0.0)),
        mock.patch.object(dep_mod.os, "replace", side_effect=_transient_replace),
        mock.patch.object(dep_mod, "_inplace_atomic_sync_directory", side_effect=_counting_inplace),
    ):
        mf1 = deployer.materialize_module(ModuleId("lockmod"), HostPath(v1_zip))
    check(
        str(mf1.version) == "1.0.0.0"
        and transient_attempts == 3
        and inplace_called == 0
        and (target_dir / "stale.py").is_file(),
        f"Transient staging lock must recover via retry without inplace sync: attempts={transient_attempts}, inplace={inplace_called}",
    )

    # Case 2: Persistent EACCES on staging -> target during upgrade (moved_old=True) + locked staging rmtree
    orig_rmtree = dep_mod.ins_robust_rmtree

    def _always_lock_staging_replace(src: str, dst: str) -> None:
        if os.path.basename(str(src)).startswith(".staging_lockmod_") and str(dst) == str(target_dir):
            raise PermissionError(errno.EACCES, "Permission denied", src, None, dst)
        orig_replace(src, dst)

    def _locked_staging_rmtree(raw_dir: str) -> None:
        if os.path.basename(str(raw_dir)).startswith(".staging_lockmod_"):
            raise PermissionError(errno.EACCES, "Permission denied", raw_dir)
        orig_rmtree(raw_dir)

    with (
        mock.patch.object(dep_mod, "_DIR_REPLACE_RETRY_DELAYS", (0.0,)),
        mock.patch.object(dep_mod.os, "replace", side_effect=_always_lock_staging_replace),
        mock.patch.object(dep_mod, "ins_robust_rmtree", side_effect=_locked_staging_rmtree),
    ):
        mf2 = deployer.materialize_module(ModuleId("lockmod"), HostPath(v2_zip))
    check(
        str(mf2.version) == "2.0.0.0"
        and (target_dir / "fresh.py").is_file()
        and not (target_dir / "stale.py").exists()
        and (target_dir / "payload.py").read_text(encoding="utf-8") == "VER = 2\n",
        "Persistent staging lock during upgrade must fall back cleanly to inplace sync & prune stale files",
    )

    # Case 3: Persistent EACCES on staging -> target during fresh install (moved_old=False)
    orig_rmtree(str(target_dir))
    with (
        mock.patch.object(dep_mod, "_DIR_REPLACE_RETRY_DELAYS", (0.0,)),
        mock.patch.object(dep_mod.os, "replace", side_effect=_always_lock_staging_replace),
    ):
        mf3 = deployer.materialize_module(ModuleId("lockmod"), HostPath(v1_zip))
    check(
        str(mf3.version) == "1.0.0.0"
        and (target_dir / "stale.py").is_file()
        and not (target_dir / "fresh.py").exists(),
        "Persistent staging lock during fresh install must fall back cleanly to inplace sync",
    )

    # Case 4: Non-lock permission failure (probe returns False) must still fail & roll back old_raw intact
    with (
        mock.patch.object(dep_mod, "_DIR_REPLACE_RETRY_DELAYS", (0.0,)),
        mock.patch.object(dep_mod.os, "replace", side_effect=_always_lock_staging_replace),
        mock.patch.object(dep_mod, "_is_handle_locked_directory_rename", return_value=False),
    ):
        expect_yscb_code(
            lambda: deployer.materialize_module(ModuleId("lockmod"), HostPath(v2_zip)),
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
        )
    check(
        (target_dir / "stale.py").is_file() and not (target_dir / "fresh.py").exists(),
        "Genuine permission failure on staging swap must raise PACKAGE_INTEGRITY_ERROR and restore old_raw intact",
    )


def _verify_update_checker_throttled_cache_prunes_stale_candidates_and_drift(tmp_path: Path) -> None:
    """W10-BUG-03: Throttled update_check.json prunes upgraded/removed candidates & stale launcher drift."""
    ws = tmp_path / "upd_prune_ws"
    yscb_root_path = ws / "yscb"
    (yscb_root_path / ".cache" / "core").mkdir(parents=True, exist_ok=True)
    yscb_py = ws / "yscb.py"
    yscb_py.write_text('__version__ = "2.0.0.0"\ndef main(): pass\n', encoding="utf-8")
    host_cfg_path = ws / "yscb.config.json"
    host_cfg_path.write_text(
        json.dumps(
            {
                "yscb_root": "./yscb",
                "default_provider": "./yscb/release",
                "installed_modules": {
                    "demo": {"version": "1.0.0.0", "installed_at": "2026-01-01T00:00:00Z", "provider": "./yscb/release"},
                },
            }
        ),
        encoding="utf-8",
    )
    host_dir = HostPath(ws)
    yscb_root = HostPath(yscb_root_path)
    store = ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
    v1_sha = hashlib.sha256(yscb_py.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    now_ep = time.time()
    cache_file = yscb_root_path / ".cache" / "core" / "update_check.json"
    cache_file.write_text(
        json.dumps(
            {
                "last_checked_at": now_ep,
                "checked_at_utc": "2026-01-01T00:00:00Z",
                "yscb_host_drift": True,
                "local_launcher_sha256": v1_sha,
                "candidates": [
                    {
                        "module_id": "demo",
                        "current_version": "1.0.0.0",
                        "latest_version": "1.1.0.0",
                        "max_urgency": "recommended",
                        "summaries": ["fix"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    clean_env = {TEST_SANDBOX_ENV_KEY: "", "YSCB_OFFLINE": "", "YSCB_NO_UPDATE_CHECK": ""}
    with (
        mock.patch.dict(os.environ, clean_env, clear=False),
        mock.patch("core.packaging.installer.update_checker.is_test_sandbox_active", return_value=False),
    ):
        prov = ProviderClient(yscb_root=yscb_root, default_provider="./yscb/release", offline=False, host_dir=host_dir)
        checker = UpdateChecker(
            host_dir=host_dir,
            yscb_root=yscb_root,
            config_store=store,
            provider=prov,
            self_update_url="",
        )
        rep1 = checker.check_if_due(force=False, offline=False)
        check(
            rep1.throttled and len(rep1.candidates) == 1 and rep1.yscb_host_drift is True,
            f"Expected active cached candidate + drift before upgrade: {rep1}",
        )
        # Upgrade demo to 1.1.0.0 and update yscb.py
        host_cfg_path.write_text(
            json.dumps(
                {
                    "yscb_root": "./yscb",
                    "default_provider": "./yscb/release",
                    "installed_modules": {
                        "demo": {"version": "1.1.0.0", "installed_at": "2026-01-02T00:00:00Z", "provider": "./yscb/release"},
                    },
                }
            ),
            encoding="utf-8",
        )
        yscb_py.write_text('__version__ = "2.0.1.0"\ndef main(): pass\n', encoding="utf-8")
        # Simulate fresh CLI invocation loading updated yscb.config.json & yscb.py
        checker2 = UpdateChecker(
            host_dir=host_dir,
            yscb_root=yscb_root,
            config_store=ConfigStore(host_dir=host_dir, yscb_root=yscb_root),
            provider=prov,
            self_update_url="",
        )
        rep2 = checker2.check_if_due(force=False, offline=False)
        check(
            rep2.throttled and len(rep2.candidates) == 0 and rep2.yscb_host_drift is False,
            f"Stale candidate or launcher drift must be pruned after upgrade: {rep2}",
        )
    persisted = json.loads(cache_file.read_text(encoding="utf-8"))
    check(
        persisted.get("last_checked_at") == now_ep
        and persisted.get("candidates") == []
        and persisted.get("yscb_host_drift") is False,
        f"Pruned cache writeback must preserve last_checked_at: {persisted}",
    )
