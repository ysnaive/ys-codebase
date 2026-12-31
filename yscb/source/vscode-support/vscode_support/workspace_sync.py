"""Desired-state reconciliation (status / sync / revert) and dev check validator."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
from typing import Final, Optional

from core.surface.sdk import ErrorCode, SemanticUri, TaskContext, YscbError
from core.surface.sdk.advanced import JsonValue

from sdk import (
    CONTRIB_ID_PATTERN,
    VscodeProjectionReport,
    VscodeSupportConfig,
)
from vscode_support._paths import (
    list_files_recursive,
    norm_host_posix,
    rel_posix_path,
    sha256_hex,
    zero_touch_write_bytes,
)
from vscode_support.ext_synthesizer import (
    EXT_ROOT_REL,
    remove_local_extension,
    synthesize_local_extension,
)
from vscode_support.jsonc import (
    MANAGED_SETTINGS_KEYS,
    parse_jsonc_object,
    patch_jsonc_top_level,
)
from vscode_support.schema_projector import (
    project_workspace_schemas,
    remove_workspace_schemas,
)
from vscode_support.stub_bridge import (
    inspect_pylance_stub_status,
    remove_pylance_stub_bridge,
    sync_pylance_stub_bridge,
)

SETTINGS_URI: Final[SemanticUri] = SemanticUri("project", ".vscode/settings.json")
_DEFAULT_WATCHER_EXCLUDES: Final[tuple[str, ...]] = (
    "**/.cache/**",
    "**/.venv/**",
    "**/.snapshots/**",
    "**/.build/**",
    "**/.mirror/**",
)
_DEFAULT_SEARCH_EXCLUDES: Final[tuple[str, ...]] = (
    "**/.cache/**",
    "**/.venv/**",
    "**/.snapshots/**",
    "**/.build/**",
    "**/.mirror/**",
    "**/.modules/**",
)


@dataclass(frozen=True, slots=True)
class _WorkspaceCoords:
    project_abs: str
    host_rel: str
    yscb_rel: str


@dataclass(frozen=True, slots=True)
class DevCheckFinding:
    """Wire-compatible mirror of dev.sdk.CheckFinding."""

    rule_id: str
    severity: str
    message: str
    file: Optional[str] = None
    line: Optional[int] = None


@dataclass(frozen=True, slots=True)
class DevCheckValidatorInput:
    """Wire-compatible mirror of dev.sdk.CheckValidatorInput."""

    module_id: str
    source_root_uri: str
    contributes_targets: tuple[str, ...] = ()
    tasks_index: Optional[Mapping[str, JsonValue]] = None


@dataclass(frozen=True, slots=True)
class DevCheckValidatorOutput:
    """Wire-compatible mirror of dev.sdk.CheckValidatorOutput."""

    findings: tuple[DevCheckFinding, ...] = ()


def _resolve_uri_path(ctx: TaskContext, uri_str: str) -> str:
    try:
        phys = ctx.vfs.try_get_physical_path(SemanticUri.parse(uri_str))
    except (YscbError, ValueError) as exc:
        raise YscbError(ErrorCode.URI_UNDEFINED, f"Cannot resolve required URI '{uri_str}'.") from exc
    if phys is None:
        raise YscbError(ErrorCode.URI_UNDEFINED, f"Empty physical path for URI '{uri_str}'.")
    return str(phys)


def _derive_yscb_abs_from_config(cfg_abs: str) -> str:
    """Derive the YSCB root directory from config:// physical path without corrupting drive roots."""
    yscb_norm = norm_host_posix(cfg_abs)
    drive = yscb_norm[:2] if (len(yscb_norm) >= 2 and yscb_norm[1] == ":" and yscb_norm[0].isalpha()) else ""
    rest = yscb_norm[len(drive) :]
    is_abs = rest.startswith("/")
    parts = [seg for seg in rest.split("/") if seg]
    if parts and parts[-1] == "config":
        parts.pop()
    body = "/".join(parts)
    if drive:
        return f"{drive}/{body}" if is_abs else f"{drive}{body}"
    if is_abs:
        return f"/{body}"
    return body or "."


def _resolve_workspace_coords(ctx: TaskContext) -> _WorkspaceCoords:
    project_abs = _resolve_uri_path(ctx, "project://")
    host_abs = _resolve_uri_path(ctx, "yscb.host://")
    try:
        yscb_phys = ctx.vfs.try_get_physical_path(SemanticUri("yscb", ""))
    except (YscbError, ValueError):
        yscb_phys = None
    if yscb_phys is not None:
        yscb_abs = norm_host_posix(str(yscb_phys))
    else:
        cfg_abs = _resolve_uri_path(ctx, "config://")
        yscb_abs = _derive_yscb_abs_from_config(cfg_abs)
    host_rel = rel_posix_path(project_abs, host_abs) or "."
    yscb_rel = rel_posix_path(project_abs, yscb_abs) or "yscb"
    return _WorkspaceCoords(
        project_abs=project_abs,
        host_rel=host_rel,
        yscb_rel=yscb_rel,
    )


def _read_settings_text(ctx: TaskContext, *, default: str) -> tuple[bool, str]:
    """Read and UTF-8 decode .vscode/settings.json; raise CONFIG_INVALID on invalid UTF-8."""
    if not ctx.vfs.exists(SETTINGS_URI):
        return (False, default)
    raw = ctx.vfs.read_bytes(SETTINGS_URI)
    try:
        return (True, raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f".vscode/settings.json is not valid UTF-8: {exc}",
        ) from exc


def _merge_bool_map(
    existing: JsonValue,
    prev_managed_keys: list[str],
    desired_keys: tuple[str, ...],
) -> dict[str, JsonValue]:
    """Soft-merge managed boolean exclude keys into an existing VS Code exclude map."""
    out: dict[str, JsonValue] = dict(existing) if isinstance(existing, Mapping) else {}
    desired_set = set(desired_keys)
    for old_k in prev_managed_keys:
        if old_k not in desired_set:
            out.pop(old_k, None)
    for new_k in desired_keys:
        out[new_k] = True
    return out


def _merge_extra_paths(
    existing: JsonValue,
    prev_managed: list[str],
    desired: tuple[str, ...],
) -> list[JsonValue]:
    """Soft-merge managed extraPaths while preserving user custom entries."""
    prev_set = set(prev_managed)
    user_entries: list[str] = []
    if isinstance(existing, list):
        for item in existing:
            if isinstance(item, str) and item not in prev_set and item not in desired:
                user_entries.append(item)
    return [*desired, *user_entries]


def _merge_json_schemas(
    existing: JsonValue,
    prev_managed_urls: list[str],
    desired: tuple[dict[str, JsonValue], ...],
) -> list[JsonValue]:
    """Soft-merge managed json.schemas entries while preserving user custom entries."""
    prev_set = set(prev_managed_urls)
    desired_urls = {str(item.get("url", "")) for item in desired}
    user_entries: list[JsonValue] = []
    if isinstance(existing, list):
        for item in existing:
            if isinstance(item, Mapping):
                u = item.get("url")
                if isinstance(u, str) and (u in prev_set or u in desired_urls):
                    continue
            user_entries.append(item)
    return [*user_entries, *desired]


def _read_prev_managed(existing: Mapping[str, JsonValue]) -> dict[str, JsonValue]:
    raw = existing.get("_yscb_managed")
    if isinstance(raw, Mapping) and raw.get("schema_version") == 2:
        return dict(raw)
    return {}


def _as_str_list(val: JsonValue) -> list[str]:
    if isinstance(val, list):
        return [x for x in val if isinstance(x, str)]
    return []


def run_status(ctx: TaskContext) -> VscodeProjectionReport:
    """Read-only inspection of current VS Code settings, schemas, SDK bridge, and extension hash."""
    warnings: list[str] = []
    with ctx.profiler.scope_relative("Vscode/CoordsAndSettings"):
        cfg = ctx.load_config(VscodeSupportConfig)
        coords = _resolve_workspace_coords(ctx)
        _settings_existed, existing_text = _read_settings_text(ctx, default="{}")
        existing = parse_jsonc_object(existing_text)
        prev = _read_prev_managed(existing)
        prev_stub = prev.get("stubPath") if isinstance(prev.get("stubPath"), str) else None
        if not prev:
            warnings.append("VS Code workspace settings are not synced yet; run 'python yscb.py vscode sync'.")

    with ctx.profiler.scope_relative("Vscode/StubBridgeStatus"):
        bridged_modules, stub_warnings = inspect_pylance_stub_status(
            ctx,
            enabled=cfg.sync_pylance_stubs,
            project_abs=coords.project_abs,
            yscb_rel=coords.yscb_rel,
            existing_settings=existing,
            prev_managed_stub_path=prev_stub,
        )
        warnings.extend(stub_warnings)

    with ctx.profiler.scope_relative("Vscode/SchemasAndExtStatus"):
        with ctx.profiler.scope_relative("Vscode/SchemasAndExtStatus/ScanSchemas"):
            schemas_root = SemanticUri("project", ".vscode/schemas")
            projected_schemas = len(list_files_recursive(ctx.vfs, schemas_root))
        with ctx.profiler.scope_relative("Vscode/SchemasAndExtStatus/VerifyExtension"):
            ext_ws_uri = SemanticUri("project", f"{EXT_ROOT_REL}/yscb-workspace.json")
            ext_pkg_uri = SemanticUri("project", f"{EXT_ROOT_REL}/package.json")
            ext_dist_uri = SemanticUri("project", f"{EXT_ROOT_REL}/dist/extension.js")
            ext_synced = ctx.vfs.exists(ext_ws_uri) and ctx.vfs.exists(ext_pkg_uri) and ctx.vfs.exists(ext_dist_uri)
            synthesized_views: tuple[str, ...] = ()
            if cfg.sync_local_extension and not ext_synced:
                warnings.append("Local workspace extension is missing; run 'python yscb.py vscode sync'.")
            elif ext_synced:
                try:
                    ws_doc = json.loads(ctx.vfs.read_bytes(ext_ws_uri).decode("utf-8"))
                    pkg_bytes = ctx.vfs.read_bytes(ext_pkg_uri)
                    dist_bytes = ctx.vfs.read_bytes(ext_dist_uri)
                    dist_sha = sha256_hex(dist_bytes)
                    if isinstance(ws_doc, Mapping):
                        exp_pkg_sha = ws_doc.get("package_json_sha256")
                        if isinstance(exp_pkg_sha, str) and exp_pkg_sha != sha256_hex(pkg_bytes):
                            warnings.append("Local extension package.json hash differs from yscb-workspace.json; run 'python yscb.py vscode sync'.")
                        exp_dist_sha = ws_doc.get("extension_bundle_sha256")
                        if isinstance(exp_dist_sha, str) and exp_dist_sha != dist_sha:
                            warnings.append("Local extension dist/extension.js hash differs from yscb-workspace.json; run 'python yscb.py vscode sync'.")
                        mod_dist_uri = SemanticUri("module", "vscode-support/assets/extension/dist/extension.js")
                        try:
                            if ctx.vfs.read_bytes(mod_dist_uri) != dist_bytes:
                                warnings.append(
                                    "Local extension dist/extension.js is outdated vs installed vscode-support module; run 'python yscb.py vscode sync'."
                                )
                        except (FileNotFoundError, OSError, YscbError):
                            pass
                        ctb = ws_doc.get("contributes")
                        raw_v = ctb.get("views") if isinstance(ctb, Mapping) else None
                        if isinstance(raw_v, list):
                            synthesized_views = tuple(
                                str(v["view_id"]) for v in raw_v if isinstance(v, Mapping) and isinstance(v.get("view_id"), str)
                            )
                except (OSError, UnicodeDecodeError, ValueError, YscbError) as exc:
                    warnings.append(f"Failed to read local extension state: {exc}")

    return VscodeProjectionReport(
        ok=True,
        dry_run=False,
        status_mode=True,
        settings_updated=False,
        extension_synced=ext_synced,
        bridged_sdk_modules=bridged_modules,
        projected_schemas=projected_schemas,
        synthesized_views=synthesized_views,
        warnings=tuple(warnings),
    )


def run_sync(
    ctx: TaskContext,
    *,
    dry_run: bool = False,
    cfg: Optional[VscodeSupportConfig] = None,
) -> VscodeProjectionReport:
    """Reconcile SDK stubs, JSON schemas, .vscode/settings.json, and Route A local extension."""
    warnings: list[str] = []
    notes: list[str] = []
    with ctx.profiler.scope_relative("Vscode/CoordsAndSettings"):
        ext_pkg_uri = SemanticUri("project", f"{EXT_ROOT_REL}/package.json")
        ext_existed_before = ctx.vfs.exists(ext_pkg_uri)
        eff_cfg = cfg if cfg is not None else ctx.load_config(VscodeSupportConfig)
        cfg = eff_cfg
        coords = _resolve_workspace_coords(ctx)
        settings_existed, existing_text = _read_settings_text(ctx, default="{}\n")
        existing = parse_jsonc_object(existing_text)
        prev = _read_prev_managed(existing)
        prev_stub = prev.get("stubPath") if isinstance(prev.get("stubPath"), str) else None
        agg = ctx.load_contributes()

    with ctx.profiler.scope_relative("Vscode/StubBridge"):
        stub_plan = sync_pylance_stub_bridge(
            ctx,
            enabled=cfg.sync_pylance_stubs,
            project_abs=coords.project_abs,
            yscb_rel=coords.yscb_rel,
            existing_settings=existing,
            prev_managed_stub_path=prev_stub,
            dry_run=dry_run,
        )
        warnings.extend(stub_plan.warnings)

    with ctx.profiler.scope_relative("Vscode/SchemaProjector"):
        schema_res = project_workspace_schemas(ctx, yscb_rel=coords.yscb_rel, dry_run=dry_run, agg=agg)
        warnings.extend(schema_res.warnings)

    with ctx.profiler.scope_relative("Vscode/ExtSynthesizer"):
        ext_res = synthesize_local_extension(
            ctx,
            cfg=cfg,
            project_abs=coords.project_abs,
            host_rel=coords.host_rel,
            yscb_rel=coords.yscb_rel,
            dry_run=dry_run,
            agg=agg,
        )
        warnings.extend(ext_res.warnings)
        if not dry_run and not ext_existed_before and ext_res.extension_synced:
            notes.append(
                "Local VS Code extension materialized at .vscode/extensions/yscb-vscode/. "
                "Open the workspace in VS Code and click 'Install Workspace Extension' (or run 'Extensions: Install Workspace Extension') once to activate the sidebar."
            )

    with ctx.profiler.scope_relative("Vscode/PatchSettings"):
        updates: dict[str, JsonValue] = {}
        removals: set[str] = set()
        cur_sp = existing.get("python.analysis.stubPath")
        managed_stub_record: Optional[str] = stub_plan.stub_path
        if cfg.sync_pylance_stubs and stub_plan.stub_path is not None:
            updates["python.analysis.stubPath"] = stub_plan.stub_path
        elif cfg.sync_pylance_stubs and prev_stub is not None:
            # Retain revert ownership when an external pyrightconfig/pyproject conflict appears after prior managed sync
            if isinstance(cur_sp, str) and norm_host_posix(cur_sp) == norm_host_posix(prev_stub):
                managed_stub_record = prev_stub
        elif not cfg.sync_pylance_stubs and prev_stub is not None:
            if isinstance(cur_sp, str) and norm_host_posix(cur_sp) == norm_host_posix(prev_stub):
                removals.add("python.analysis.stubPath")

        updates["python.analysis.extraPaths"] = _merge_extra_paths(
            existing.get("python.analysis.extraPaths"),
            _as_str_list(prev.get("extraPaths")),
            stub_plan.extra_paths,
        )
        updates["files.watcherExclude"] = _merge_bool_map(
            existing.get("files.watcherExclude"),
            _as_str_list(prev.get("watcherExclude")),
            _DEFAULT_WATCHER_EXCLUDES,
        )
        updates["search.exclude"] = _merge_bool_map(
            existing.get("search.exclude"),
            _as_str_list(prev.get("searchExclude")),
            _DEFAULT_SEARCH_EXCLUDES,
        )
        updates["json.schemas"] = _merge_json_schemas(
            existing.get("json.schemas"),
            _as_str_list(prev.get("jsonSchemas")),
            schema_res.json_schemas,
        )
        updates["_yscb_managed"] = {
            "schema_version": 2,
            "stubPath": managed_stub_record,
            "extraPaths": list(stub_plan.extra_paths),
            "watcherExclude": list(_DEFAULT_WATCHER_EXCLUDES),
            "searchExclude": list(_DEFAULT_SEARCH_EXCLUDES),
            "jsonSchemas": [str(item.get("url", "")) for item in schema_res.json_schemas],
        }

        patched_text = patch_jsonc_top_level(
            existing_text,
            updates=updates,
            removals=frozenset(removals),
            managed_keys=MANAGED_SETTINGS_KEYS,
        )
        if settings_existed and patched_text == existing_text:
            settings_updated = False
        else:
            settings_updated = zero_touch_write_bytes(
                ctx.vfs,
                SETTINGS_URI,
                patched_text.encode("utf-8"),
                dry_run=dry_run,
                retry_permission=True,
                exists_hint=settings_existed,
            )

    return VscodeProjectionReport(
        ok=True,
        dry_run=dry_run,
        settings_updated=settings_updated,
        extension_synced=ext_res.extension_synced,
        bridged_sdk_modules=stub_plan.bridged_modules,
        projected_schemas=schema_res.projected_count,
        synthesized_views=ext_res.synthesized_views,
        warnings=tuple(warnings),
        notes=tuple(notes),
    )


def run_revert(ctx: TaskContext) -> VscodeProjectionReport:
    """Reversibly strip all 2.0 managed settings entries and delete schemas, extension, and typings."""
    settings_updated = False
    with ctx.profiler.scope_relative("Vscode/RevertSettings"):
        settings_existed, existing_text = _read_settings_text(ctx, default="")
        if settings_existed:
            existing = parse_jsonc_object(existing_text)
            prev = _read_prev_managed(existing)
            if prev:
                updates: dict[str, JsonValue] = {}
                removals: set[str] = {"_yscb_managed"}
                prev_stub = prev.get("stubPath")
                cur_stub = existing.get("python.analysis.stubPath")
                if isinstance(prev_stub, str) and isinstance(cur_stub, str) and norm_host_posix(cur_stub) == norm_host_posix(prev_stub):
                    removals.add("python.analysis.stubPath")
                rem_extra = _merge_extra_paths(existing.get("python.analysis.extraPaths"), _as_str_list(prev.get("extraPaths")), ())
                if rem_extra:
                    updates["python.analysis.extraPaths"] = rem_extra
                elif "python.analysis.extraPaths" in existing:
                    removals.add("python.analysis.extraPaths")
                rem_watch = _merge_bool_map(existing.get("files.watcherExclude"), _as_str_list(prev.get("watcherExclude")), ())
                if rem_watch:
                    updates["files.watcherExclude"] = rem_watch
                elif "files.watcherExclude" in existing:
                    removals.add("files.watcherExclude")
                rem_search = _merge_bool_map(existing.get("search.exclude"), _as_str_list(prev.get("searchExclude")), ())
                if rem_search:
                    updates["search.exclude"] = rem_search
                elif "search.exclude" in existing:
                    removals.add("search.exclude")
                rem_schemas = _merge_json_schemas(existing.get("json.schemas"), _as_str_list(prev.get("jsonSchemas")), ())
                if rem_schemas:
                    updates["json.schemas"] = rem_schemas
                elif "json.schemas" in existing:
                    removals.add("json.schemas")
                patched = patch_jsonc_top_level(
                    existing_text,
                    updates=updates,
                    removals=frozenset(removals),
                    managed_keys=MANAGED_SETTINGS_KEYS,
                )
                if patched != existing_text:
                    settings_updated = zero_touch_write_bytes(
                        ctx.vfs, SETTINGS_URI, patched.encode("utf-8"), retry_permission=True, exists_hint=True
                    )

    with ctx.profiler.scope_relative("Vscode/RevertArtifacts"):
        remove_workspace_schemas(ctx)
        remove_local_extension(ctx)
        remove_pylance_stub_bridge(ctx)
    return VscodeProjectionReport(
        ok=True,
        dry_run=False,
        settings_updated=settings_updated,
        extension_synced=False,
    )


def _validate_contrib_id_map(
    findings: list[DevCheckFinding],
    doc: Mapping[str, object],
    point_name: str,
    rel_file: str,
) -> None:
    raw = doc.get(point_name)
    if not isinstance(raw, Mapping):
        return
    for key, val in raw.items():
        if type(key) is not str or CONTRIB_ID_PATTERN.fullmatch(key) is None:
            findings.append(
                DevCheckFinding(
                    rule_id="VSCODE_CONTRIB_ID_INVALID",
                    severity="fail",
                    message=f"{point_name} key {key!r} must match '^[a-z][a-z0-9_]{{0,63}}$'.",
                    file=rel_file,
                )
            )
        if point_name == "views" and isinstance(val, Mapping):
            for field_name in ("header_actions", "item_actions"):
                acts = val.get(field_name)
                if not isinstance(acts, list):
                    continue
                seen_ids: set[str] = set()
                for act in acts:
                    if not isinstance(act, Mapping):
                        continue
                    aid = act.get("id")
                    if type(aid) is not str or CONTRIB_ID_PATTERN.fullmatch(aid) is None:
                        findings.append(
                            DevCheckFinding(
                                rule_id="VSCODE_ACTION_ID_INVALID",
                                severity="fail",
                                message=f"views.{key}.{field_name} action id {aid!r} must match '^[a-z][a-z0-9_]{{0,63}}$'.",
                                file=rel_file,
                            )
                        )
                    elif aid in seen_ids:
                        findings.append(
                            DevCheckFinding(
                                rule_id="VSCODE_ACTION_ID_DUPLICATE",
                                severity="fail",
                                message=f"Duplicate action id {aid!r} in views.{key}.{field_name}.",
                                file=rel_file,
                            )
                        )
                    else:
                        seen_ids.add(aid)


def run_validate_contributes_and_bundle(
    ctx: TaskContext,
    req: DevCheckValidatorInput,
) -> DevCheckValidatorOutput:
    """Validate contributes/vscode-support.json identifiers and extension_src/ bundle SHA-256 sync."""
    findings: list[DevCheckFinding] = []
    root_uri = SemanticUri.parse(req.source_root_uri)
    base_rel = root_uri.rel_path.rstrip("/")

    with ctx.profiler.scope_relative("Vscode/ValidateContributes"):
        contrib_rel = f"{base_rel}/contributes/vscode-support.json" if base_rel else "contributes/vscode-support.json"
        contrib_uri = SemanticUri(root_uri.scheme, contrib_rel)
        doc: object = None
        try:
            contrib_bytes = ctx.vfs.read_bytes(contrib_uri)
        except FileNotFoundError:
            contrib_bytes = None
        except (OSError, ValueError, YscbError) as exc:
            findings.append(
                DevCheckFinding(
                    rule_id="VSCODE_CONTRIB_JSON_INVALID",
                    severity="fail",
                    message=f"Failed to parse contributes/vscode-support.json: {exc}",
                    file="contributes/vscode-support.json",
                )
            )
            contrib_bytes = None
        if contrib_bytes is not None:
            try:
                doc = json.loads(contrib_bytes.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                findings.append(
                    DevCheckFinding(
                        rule_id="VSCODE_CONTRIB_JSON_INVALID",
                        severity="fail",
                        message=f"Failed to parse contributes/vscode-support.json: {exc}",
                        file="contributes/vscode-support.json",
                    )
                )
                doc = None
            if isinstance(doc, Mapping):
                for pt in ("views", "status_bar", "json_schemas", "diagnostics"):
                    _validate_contrib_id_map(findings, doc, pt, "contributes/vscode-support.json")

    if req.module_id == "vscode-support":
        with ctx.profiler.scope_relative("Vscode/ValidateBundle"):
            ext_src_uri = SemanticUri(root_uri.scheme, f"{base_rel}/extension_src/src" if base_rel else "extension_src/src")
            if ctx.vfs.exists(ext_src_uri):
                bm_rel = f"{base_rel}/assets/extension/bundle_manifest.json" if base_rel else "assets/extension/bundle_manifest.json"
                dist_rel = f"{base_rel}/assets/extension/dist/extension.js" if base_rel else "assets/extension/dist/extension.js"
                bm_uri = SemanticUri(root_uri.scheme, bm_rel)
                dist_uri = SemanticUri(root_uri.scheme, dist_rel)
                try:
                    bm_bytes = ctx.vfs.read_bytes(bm_uri)
                    dist_bytes = ctx.vfs.read_bytes(dist_uri)
                except FileNotFoundError:
                    findings.append(
                        DevCheckFinding(
                            rule_id="VSCODE_BUNDLE_MISSING",
                            severity="fail",
                            message="assets/extension/bundle_manifest.json or dist/extension.js is missing.",
                            file="assets/extension/bundle_manifest.json",
                        )
                    )
                except (OSError, ValueError, YscbError) as exc:
                    findings.append(
                        DevCheckFinding(
                            rule_id="VSCODE_BUNDLE_CHECK_ERROR",
                            severity="fail",
                            message=f"Failed to verify extension bundle: {exc}",
                            file="assets/extension/bundle_manifest.json",
                        )
                    )
                else:
                    try:
                        bm = json.loads(bm_bytes.decode("utf-8"))
                        if len(dist_bytes) >= 200 * 1024:
                            findings.append(
                                DevCheckFinding(
                                    rule_id="VSCODE_BUNDLE_TOO_LARGE",
                                    severity="fail",
                                    message=f"dist/extension.js ({len(dist_bytes)} bytes) exceeds 200 KiB limit.",
                                    file="assets/extension/dist/extension.js",
                                )
                            )
                        if not isinstance(bm, Mapping) or bm.get("dist_sha256") != sha256_hex(dist_bytes):
                            findings.append(
                                DevCheckFinding(
                                    rule_id="VSCODE_BUNDLE_DRIFT",
                                    severity="fail",
                                    message="assets/extension/dist/extension.js SHA-256 mismatches bundle_manifest.json; rebuild extension_src.",
                                    file="assets/extension/bundle_manifest.json",
                                )
                            )
                        recorded = bm.get("sources") if isinstance(bm, Mapping) else None
                        actual_src_files = list_files_recursive(ctx.vfs, ext_src_uri)
                        actual_map = {
                            rel_f: sha256_hex(
                                ctx.vfs.read_bytes(
                                    SemanticUri(
                                        root_uri.scheme,
                                        f"{base_rel}/extension_src/src/{rel_f}" if base_rel else f"extension_src/src/{rel_f}",
                                    )
                                )
                            )
                            for rel_f in actual_src_files
                            if rel_f.endswith(".ts")
                        }
                        if not isinstance(recorded, Mapping) or dict(recorded) != actual_map:
                            findings.append(
                                DevCheckFinding(
                                    rule_id="VSCODE_BUNDLE_SRC_DRIFT",
                                    severity="fail",
                                    message="extension_src/src/*.ts hashes mismatch assets/extension/bundle_manifest.json; run extension_src/build.mjs.",
                                    file="assets/extension/bundle_manifest.json",
                                )
                            )
                    except (OSError, UnicodeDecodeError, ValueError, YscbError) as exc:
                        findings.append(
                            DevCheckFinding(
                                rule_id="VSCODE_BUNDLE_CHECK_ERROR",
                                severity="fail",
                                message=f"Failed to verify extension bundle sync: {exc}",
                                file="assets/extension/bundle_manifest.json",
                            )
                        )
    return DevCheckValidatorOutput(findings=tuple(findings))
