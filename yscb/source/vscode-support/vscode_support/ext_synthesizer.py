"""Route A local workspace extension synthesizer (.vscode/extensions/yscb-vscode/)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import sys
from typing import Final, Optional

from core.surface.sdk import SemanticUri, TaskContext, YscbError
from core.surface.sdk.advanced import AggregatedContributes, JsonValue

from sdk import (
    ContributedDiagnosticsSpec,
    ContributedStatusBarSpec,
    ContributedViewSpec,
    VIEW_PROTOCOL_VERSION,
    ViewActionSpec,
    VscodeSupportConfig,
    validate_contrib_identifier,
)
from vscode_support._paths import (
    encode_deterministic_json,
    norm_host_posix,
    rel_posix_path,
    sha256_hex,
    zero_touch_write_bytes,
)

EXT_ROOT_REL: Final[str] = ".vscode/extensions/yscb-vscode"
_TOP_BUILTIN_VIEWS: Final[tuple[dict[str, str], ...]] = (
    {"id": "yscb.daemonRuntime", "name": "Daemon & Runtime", "type": "webview"},
)
_BOTTOM_BUILTIN_VIEWS: Final[tuple[dict[str, str], ...]] = (
    {"id": "yscb.daemonProfiling", "name": "Daemon Profiling", "type": "webview"},
    {"id": "yscb.modulesConfig", "name": "Modules & Config"},
)
_BUILTIN_COMMANDS: Final[tuple[dict[str, str], ...]] = (
    {"command": "yscb.startDaemon", "title": "YSCB: Start Daemon", "icon": "$(play)"},
    {"command": "yscb.reloadDaemon", "title": "YSCB: Reload Daemon", "icon": "$(refresh)"},
    {"command": "yscb.stopDaemon", "title": "YSCB: Stop Daemon", "icon": "$(debug-stop)"},
    {"command": "yscb.refreshAll", "title": "YSCB: Refresh All Views", "icon": "$(sync)"},
    {"command": "yscb.openConsole", "title": "YSCB: Open Console & Activity Stream", "icon": "$(terminal)"},
    {"command": "yscb.openConfigGui", "title": "YSCB: Open Module Config GUI", "icon": "$(settings-gear)"},
    {"command": "yscb.syncWorkspace", "title": "YSCB: Sync VS Code Projection", "icon": "$(tools)"},
    {"command": "yscb.daemonStatusBarMenu", "title": "YSCB: Daemon Quick Actions", "icon": "$(pulse)"},
    {"command": "yscb.openLatestDaemonLog", "title": "YSCB: Open Latest Daemon Log", "icon": "$(output)"},
    {"command": "yscb.hideModule", "title": "YSCB: Hide Module UI (Local)", "icon": "$(eye-closed)"},
    {"command": "yscb.unhideModule", "title": "YSCB: Unhide Module UI (Local)", "icon": "$(eye)"},
    {"command": "yscb.node.openInEditor", "title": "Open in Editor", "icon": "$(go-to-file)"},
    {"command": "yscb.node.openPreview", "title": "Open Preview", "icon": "$(open-preview)"},
    {"command": "yscb.node.openPreviewSide", "title": "Open Preview to the Side", "icon": "$(open-preview)"},
    {"command": "yscb.node.revealInExplorer", "title": "Reveal in Explorer", "icon": "$(folder-opened)"},
    {"command": "yscb.node.copyRelativePath", "title": "Copy Relative Path", "icon": "$(copy)"},
    {"command": "yscb.node.copyPath", "title": "Copy Path", "icon": "$(clippy)"},
)
_BUILTIN_VIEW_TITLE_MENUS: Final[tuple[dict[str, str], ...]] = (
    {"command": "yscb.startDaemon", "when": "view == yscb.daemonRuntime && !yscb.daemonOnline && yscb.daemonHover", "group": "navigation@1"},
    {"command": "yscb.reloadDaemon", "when": "view == yscb.daemonRuntime && yscb.daemonOnline && yscb.daemonHover", "group": "navigation@1"},
    {"command": "yscb.stopDaemon", "when": "view == yscb.daemonRuntime && yscb.daemonOnline && yscb.daemonHover", "group": "navigation@2"},
    {"command": "yscb.openConsole", "when": "view == yscb.daemonRuntime && yscb.daemonHover", "group": "navigation@3"},
    {"command": "yscb.refreshAll", "when": "view == yscb.daemonRuntime && yscb.daemonHover", "group": "navigation@4"},
    {"command": "yscb.openConfigGui", "when": "view == yscb.modulesConfig", "group": "navigation@1"},
    {"command": "yscb.syncWorkspace", "when": "view == yscb.modulesConfig", "group": "navigation@2"},
)
_BUILTIN_VIEW_ITEM_MENUS: Final[tuple[dict[str, str], ...]] = (
    {"command": "yscb.hideModule", "when": "view == yscb.modulesConfig && viewItem =~ /\\bact:hide_module\\b/", "group": "inline@1"},
    {"command": "yscb.unhideModule", "when": "view == yscb.modulesConfig && viewItem =~ /\\bact:unhide_module\\b/", "group": "inline@1"},
    {"command": "yscb.node.openInEditor", "when": "view =~ /^yscb\\.contrib\\./ && viewItem =~ /\\bres:file\\b/", "group": "0_open@1"},
    {"command": "yscb.node.openPreview", "when": "view =~ /^yscb\\.contrib\\./ && viewItem =~ /\\bres:md\\b/", "group": "0_open@2"},
    {"command": "yscb.node.openPreviewSide", "when": "view =~ /^yscb\\.contrib\\./ && viewItem =~ /\\bres:md\\b/", "group": "0_open@3"},
    {"command": "yscb.node.revealInExplorer", "when": "view =~ /^yscb\\.contrib\\./ && viewItem =~ /\\bres:any\\b/", "group": "2_nav@1"},
    {"command": "yscb.node.copyRelativePath", "when": "view =~ /^yscb\\.contrib\\./ && viewItem =~ /\\bres:any\\b/", "group": "2_nav@2"},
    {"command": "yscb.node.copyPath", "when": "view =~ /^yscb\\.contrib\\./ && viewItem =~ /\\bres:any\\b/", "group": "2_nav@3"},
)
_BUILTIN_WEBVIEW_CONTEXT_MENUS: Final[tuple[dict[str, str], ...]] = (
    {"command": "yscb.node.openInEditor", "when": "webviewSection == yscbNode && yscbResFile", "group": "0_open@1"},
    {"command": "yscb.node.openPreview", "when": "webviewSection == yscbNode && yscbResMd", "group": "0_open@2"},
    {"command": "yscb.node.openPreviewSide", "when": "webviewSection == yscbNode && yscbResMd", "group": "0_open@3"},
    {"command": "yscb.node.revealInExplorer", "when": "webviewSection == yscbNode && yscbResAny", "group": "2_nav@1"},
    {"command": "yscb.node.copyRelativePath", "when": "webviewSection == yscbNode && yscbResAny", "group": "2_nav@2"},
    {"command": "yscb.node.copyPath", "when": "webviewSection == yscbNode && yscbResAny", "group": "2_nav@3"},
)
_BUILTIN_COMMAND_PALETTE_MENUS: Final[tuple[dict[str, str], ...]] = (
    {"command": "yscb.hideModule", "when": "false"},
    {"command": "yscb.unhideModule", "when": "false"},
    {"command": "yscb.node.openInEditor", "when": "false"},
    {"command": "yscb.node.openPreview", "when": "false"},
    {"command": "yscb.node.openPreviewSide", "when": "false"},
    {"command": "yscb.node.revealInExplorer", "when": "false"},
    {"command": "yscb.node.copyRelativePath", "when": "false"},
    {"command": "yscb.node.copyPath", "when": "false"},
)


@dataclass(frozen=True, slots=True)
class ExtensionSynthesisResult:
    """Outcome of synthesizing Route A local workspace extension assets."""

    extension_synced: bool
    synthesized_views: tuple[str, ...]
    warnings: tuple[str, ...]


def _normalize_owner_label(raw_owner: object, fallback_mod: str) -> str:
    """Normalize contributor owner label from ProvenanceEntry.final_owner."""
    if isinstance(raw_owner, str):
        raw = raw_owner.strip()
        if raw.startswith("module:"):
            raw = raw[len("module:") :]
        if raw and raw != "project":
            return raw
    return fallback_mod


def _collect_uri_mounts(ctx: TaskContext, project_abs: str) -> dict[str, str]:
    """Query core.uri.list and export visible URI mount roots relative to project:// without per-scheme RPCs."""
    list_res = ctx.call("core.uri.list", {})
    if not list_res.ok or not isinstance(list_res.value, Mapping):
        return {"project": "."}
    data = list_res.value.get("data")
    schemes = data.get("schemes") if isinstance(data, Mapping) else None
    if not isinstance(schemes, list):
        return {"project": "."}
    mounts: dict[str, str] = {}
    for entry in schemes:
        if not isinstance(entry, Mapping):
            continue
        scheme = entry.get("scheme")
        if not isinstance(scheme, str) or not scheme:
            continue
        raw_path = entry.get("target_path")
        if not isinstance(raw_path, str) or not raw_path:
            try:
                phys = ctx.vfs.try_get_physical_path(SemanticUri(scheme, ""))
            except (YscbError, ValueError):
                phys = None
            raw_path = str(phys) if phys is not None else None
        if not isinstance(raw_path, str) or not raw_path:
            continue
        rel = rel_posix_path(project_abs, raw_path)
        if rel is not None:
            mounts[scheme] = norm_host_posix(rel)
    if "project" not in mounts:
        mounts["project"] = "."
    return dict(sorted(mounts.items()))


def _read_core_agent_env_prefixes(ctx: TaskContext) -> list[str]:
    """Read core security.agent_env_prefixes if configured; default empty list."""
    res = ctx.call("core.config.get", {"module": "core", "key": "security.agent_env_prefixes"})
    if not res.ok or not isinstance(res.value, Mapping):
        return []
    data = res.value.get("data")
    val = data.get("value") if isinstance(data, Mapping) else None
    if isinstance(val, list):
        return [str(x).strip() for x in val if isinstance(x, str) and x.strip()]
    return []


def _load_module_tasks_by_id(
    ctx: TaskContext,
    mod_id: str,
    cache: dict[str, dict[str, Mapping[str, object]]],
) -> dict[str, Mapping[str, object]]:
    """Read and cache module://<mod_id>/tasks.index.json entries keyed by task_id."""
    cached = cache.get(mod_id)
    if cached is not None:
        return cached
    by_id: dict[str, Mapping[str, object]] = {}
    idx_uri = SemanticUri("module", f"{mod_id}/tasks.index.json")
    if ctx.vfs.exists(idx_uri):
        try:
            raw_doc = json.loads(ctx.vfs.read_text(idx_uri))
        except (ValueError, YscbError):
            raw_doc = None
        if isinstance(raw_doc, Mapping) and isinstance(raw_doc.get("tasks"), list):
            for entry in raw_doc["tasks"]:
                if isinstance(entry, Mapping):
                    tid = entry.get("task_id")
                    if isinstance(tid, str) and tid:
                        by_id[tid] = entry
    cache[mod_id] = by_id
    return by_id


def _serialize_action_spec(
    act: ViewActionSpec,
    ctx: TaskContext,
    tasks_cache: dict[str, dict[str, Mapping[str, object]]],
) -> dict[str, JsonValue]:
    out: dict[str, JsonValue] = {
        "id": act.id,
        "title": act.title,
        "icon": act.icon,
        "inline": act.inline,
        "run_in_terminal": act.run_in_terminal,
        "default_args": dict(act.default_args),
    }
    if act.task_id is not None:
        out["task_id"] = str(act.task_id)
    if act.local_command is not None:
        out["local_command"] = act.local_command
    if act.confirm_message is not None:
        out["confirm_message"] = act.confirm_message
    if act.task_id is None:
        return out
    mod_id = act.task_id.module_id.value
    meta = _load_module_tasks_by_id(ctx, mod_id, tasks_cache).get(str(act.task_id))
    if isinstance(meta, Mapping):
        raw_path = meta.get("command_path")
        if isinstance(raw_path, list) and all(isinstance(s, str) and s for s in raw_path) and raw_path:
            cmd_path: list[JsonValue] = list(raw_path) if mod_id == "core" else [mod_id, *raw_path]
            out["cli_command_path"] = cmd_path
        raw_args = meta.get("args")
        if isinstance(raw_args, list):
            pos_fields: list[JsonValue] = [
                str(a["field"])
                for a in raw_args
                if isinstance(a, Mapping) and isinstance(a.get("field"), str) and a["field"]
            ]
            if pos_fields:
                out["cli_positional_fields"] = pos_fields
        raw_sec = meta.get("security_tier")
        if isinstance(raw_sec, str) and raw_sec.strip():
            out["security_tier"] = raw_sec.strip().lower()
        out["interactive_tty"] = bool(meta.get("interactive_tty", False))
    return out


def _decode_contrib_point(
    eff_agg: AggregatedContributes,
    point_name: str,
    target_type: object,
    warnings: list[str],
) -> Mapping[str, object]:
    """Safely decode an extension point mapping, degrading ValueError/YscbError to a warning."""
    if not eff_agg.has_point(point_name):
        return {}
    try:
        decoded = eff_agg.decode_point(point_name, target_type)
    except (ValueError, YscbError) as exc:
        warnings.append(f"Failed to decode vscode-support '{point_name}' contributes: {exc}")
        return {}
    return decoded if isinstance(decoded, Mapping) else {}


@dataclass(slots=True)
class _ViewSynthesisStage:
    """Synthesized VS Code view, command, menu, and runtime view entries."""

    views: list[dict[str, str]]
    commands: list[dict[str, str]]
    view_title_menus: list[dict[str, str]]
    view_item_menus: list[dict[str, str]]
    webview_context_menus: list[dict[str, str]]
    command_palette_menus: list[dict[str, str]]
    synthesized_view_ids: list[str]
    runtime_views: list[dict[str, object]]


def _synthesize_view_contributions(
    ctx: TaskContext,
    eff_agg: AggregatedContributes,
    raw_views: Mapping[str, object],
    warnings: list[str],
) -> _ViewSynthesisStage:
    """Validate, order, and project contributed sidebar views and their action menus."""
    ordered_views: list[tuple[int, str, str, ContributedViewSpec]] = []
    for vid, vspec in raw_views.items():
        if not isinstance(vspec, ContributedViewSpec):
            continue
        try:
            validate_contrib_identifier(vid, label="views key")
        except ValueError as exc:
            warnings.append(str(exc))
            continue
        origin = eff_agg.provenance.origin_for(f"/views/{vid}")
        owner = _normalize_owner_label(origin.final_owner if origin is not None else None, vspec.provider_task.module_id.value)
        ordered_views.append((vspec.order, owner, vid, vspec))
    ordered_views.sort(key=lambda item: (item[0], item[1], item[2]))

    stage = _ViewSynthesisStage(
        views=[dict(v) for v in _TOP_BUILTIN_VIEWS],
        commands=[dict(c) for c in _BUILTIN_COMMANDS],
        view_title_menus=[dict(m) for m in _BUILTIN_VIEW_TITLE_MENUS],
        view_item_menus=[dict(m) for m in _BUILTIN_VIEW_ITEM_MENUS],
        webview_context_menus=[dict(m) for m in _BUILTIN_WEBVIEW_CONTEXT_MENUS],
        command_palette_menus=[dict(m) for m in _BUILTIN_COMMAND_PALETTE_MENUS],
        synthesized_view_ids=[],
        runtime_views=[],
    )
    tasks_cache: dict[str, dict[str, Mapping[str, object]]] = {}
    for _order, owner, vid, vspec in ordered_views:
        full_view_id = f"yscb.contrib.{owner}.{vid}"
        stage.synthesized_view_ids.append(full_view_id)
        view_entry: dict[str, str] = {"id": full_view_id, "name": vspec.title, "when": f"!yscb.hidden.{owner}"}
        if vspec.render_mode == "dashboard":
            view_entry["type"] = "webview"
        stage.views.append(view_entry)
        for idx, act in enumerate(vspec.header_actions):
            cmd_id = f"yscb.action.{owner}.{vid}.hdr.{act.id}"
            stage.commands.append({"command": cmd_id, "title": act.title, "icon": f"$({act.icon})"})
            stage.view_title_menus.append(
                {
                    "command": cmd_id,
                    "when": f"view == {full_view_id}",
                    "group": f"navigation@{idx + 1}",
                }
            )
        for idx, act in enumerate(vspec.item_actions):
            cmd_id = f"yscb.action.{owner}.{vid}.item.{act.id}"
            stage.commands.append({"command": cmd_id, "title": act.title, "icon": f"$({act.icon})"})
            if vspec.render_mode == "dashboard":
                stage.webview_context_menus.append(
                    {
                        "command": cmd_id,
                        "when": f"yscbViewId == {full_view_id} && webviewSection == yscbNode && yscbAct_{act.id}",
                        "group": f"1_actions@{idx + 1}",
                    }
                )
            else:
                stage.view_item_menus.append(
                    {
                        "command": cmd_id,
                        "when": f"view == {full_view_id} && viewItem =~ /\\bact:{act.id}\\b/",
                        "group": f"{'inline' if act.inline else '1_actions'}@{idx + 1}",
                    }
                )
            stage.command_palette_menus.append({"command": cmd_id, "when": "false"})
        stage.runtime_views.append(
            {
                "view_id": full_view_id,
                "owner": owner,
                "id": vid,
                "title": vspec.title,
                "provider_task": str(vspec.provider_task),
                "watch_globs": list(vspec.watch_globs),
                "order": vspec.order,
                "offline_snapshot_uri": str(vspec.offline_snapshot_uri) if vspec.offline_snapshot_uri is not None else None,
                "render_mode": vspec.render_mode,
                "include_git_changes": vspec.include_git_changes,
                "git_changes_exclude_uris": [str(u) for u in vspec.git_changes_exclude_uris],
                "header_actions": [_serialize_action_spec(a, ctx, tasks_cache) for a in vspec.header_actions],
                "item_actions": [_serialize_action_spec(a, ctx, tasks_cache) for a in vspec.item_actions],
            }
        )
    stage.views.extend(dict(v) for v in _BOTTOM_BUILTIN_VIEWS)
    return stage

def _synthesize_status_bar_contributions(
    eff_agg: AggregatedContributes,
    raw_status_bar: Mapping[str, object],
    warnings: list[str],
) -> list[dict[str, object]]:
    """Validate and project contributed status_bar badges."""
    runtime_status_bars: list[dict[str, object]] = []
    for sb_id in sorted(k for k in raw_status_bar.keys() if isinstance(k, str)):
        sbspec = raw_status_bar[sb_id]
        if not isinstance(sbspec, ContributedStatusBarSpec):
            continue
        try:
            validate_contrib_identifier(sb_id, label="status_bar key")
        except ValueError as exc:
            warnings.append(str(exc))
            continue
        origin = eff_agg.provenance.origin_for(f"/status_bar/{sb_id}")
        owner = _normalize_owner_label(origin.final_owner if origin is not None else None, sbspec.provider_task.module_id.value)
        runtime_status_bars.append(
            {
                "id": f"{owner}.{sb_id}",
                "owner": owner,
                "provider_task": str(sbspec.provider_task),
                "watch_globs": list(sbspec.watch_globs),
                "offline_snapshot_uri": str(sbspec.offline_snapshot_uri) if sbspec.offline_snapshot_uri is not None else None,
                "alignment": sbspec.alignment,
                "priority": sbspec.priority,
            }
        )
    return runtime_status_bars


def _synthesize_diagnostics_contributions(
    eff_agg: AggregatedContributes,
    raw_diags: Mapping[str, object],
    warnings: list[str],
) -> list[dict[str, object]]:
    """Validate and project contributed diagnostics providers."""
    runtime_diags: list[dict[str, object]] = []
    for diag_id in sorted(k for k in raw_diags.keys() if isinstance(k, str)):
        dspec = raw_diags[diag_id]
        if not isinstance(dspec, ContributedDiagnosticsSpec):
            continue
        try:
            validate_contrib_identifier(diag_id, label="diagnostics key")
        except ValueError as exc:
            warnings.append(str(exc))
            continue
        origin = eff_agg.provenance.origin_for(f"/diagnostics/{diag_id}")
        owner = _normalize_owner_label(origin.final_owner if origin is not None else None, dspec.provider_task.module_id.value)
        runtime_diags.append(
            {
                "id": f"{owner}.{diag_id}",
                "owner": owner,
                "title": dspec.title,
                "provider_task": str(dspec.provider_task),
                "watch_globs": list(dspec.watch_globs),
            }
        )
    return runtime_diags


def _assemble_package_doc(stage: _ViewSynthesisStage) -> dict[str, object]:
    """Assemble the deterministic VS Code package.json document."""
    return {
        "name": "yscb-vscode",
        "displayName": "YS-Codebase Workspace Monitor",
        "description": "YS-Codebase 2.0 Route A local workspace extension",
        "version": "2.0.0",
        "publisher": "yscb-local",
        "icon": "resources/yscb-icon.png",
        "engines": {"vscode": "^1.89.0"},
        "extensionKind": ["workspace"],
        "main": "./dist/extension.js",
        "activationEvents": ["onStartupFinished"],
        "contributes": {
            "viewsContainers": {
                "activitybar": [
                    {
                        "id": "yscb-explorer",
                        "title": "YS-Codebase",
                        "icon": "resources/yscb-activity.svg",
                    }
                ]
            },
            "views": {"yscb-explorer": stage.views},
            "commands": stage.commands,
            "menus": {
                "view/title": stage.view_title_menus,
                "view/item/context": stage.view_item_menus,
                "webview/context": stage.webview_context_menus,
                "commandPalette": stage.command_palette_menus,
            },
        },
    }


def _build_package_json_and_manifest(
    ctx: TaskContext,
    *,
    agg: Optional[AggregatedContributes] = None,
    warnings: Optional[list[str]] = None,
) -> tuple[dict[str, object], dict[str, object], tuple[str, ...]]:
    """Synthesize deterministic VS Code package.json and extension runtime contributes catalog."""
    eff_agg = agg if agg is not None else ctx.load_contributes()
    eff_warnings = warnings if warnings is not None else []

    raw_views = _decode_contrib_point(eff_agg, "views", dict[str, ContributedViewSpec], eff_warnings)
    raw_status_bar = _decode_contrib_point(eff_agg, "status_bar", dict[str, ContributedStatusBarSpec], eff_warnings)
    raw_diags = _decode_contrib_point(eff_agg, "diagnostics", dict[str, ContributedDiagnosticsSpec], eff_warnings)

    view_stage = _synthesize_view_contributions(ctx, eff_agg, raw_views, eff_warnings)
    runtime_status_bars = _synthesize_status_bar_contributions(eff_agg, raw_status_bar, eff_warnings)
    runtime_diags = _synthesize_diagnostics_contributions(eff_agg, raw_diags, eff_warnings)

    package_doc = _assemble_package_doc(view_stage)
    runtime_catalog: dict[str, object] = {
        "views": view_stage.runtime_views,
        "status_bar": runtime_status_bars,
        "diagnostics": runtime_diags,
    }
    return (package_doc, runtime_catalog, tuple(view_stage.synthesized_view_ids))


def synthesize_local_extension(
    ctx: TaskContext,
    *,
    cfg: VscodeSupportConfig,
    project_abs: str,
    host_rel: str,
    yscb_rel: str,
    dry_run: bool = False,
    agg: Optional[AggregatedContributes] = None,
) -> ExtensionSynthesisResult:
    """Materialize Route A local extension in strict 4-step atomic order (assets -> bundle -> workspace -> package)."""
    ext_root = SemanticUri("project", EXT_ROOT_REL)
    if not cfg.sync_local_extension:
        if ctx.vfs.exists(ext_root) and not dry_run:
            ctx.vfs.delete(ext_root, recursive=True)
        return ExtensionSynthesisResult(
            extension_synced=False,
            synthesized_views=(),
            warnings=(),
        )

    with ctx.profiler.scope_relative("Vscode/ExtSynthesizer/ReadModuleAssets"):
        svg_bytes = ctx.vfs.read_bytes(SemanticUri("module", "vscode-support/assets/extension/resources/yscb-activity.svg"))
        icon_bytes = ctx.vfs.read_bytes(SemanticUri("module", "vscode-support/assets/extension/resources/yscb-icon.png"))
        bundle_bytes = ctx.vfs.read_bytes(SemanticUri("module", "vscode-support/assets/extension/dist/extension.js"))
        bundle_sha = sha256_hex(bundle_bytes)

    warnings: list[str] = []
    with ctx.profiler.scope_relative("Vscode/ExtSynthesizer/BuildManifests"):
        package_doc, runtime_catalog, synthesized_views = _build_package_json_and_manifest(
            ctx, agg=agg, warnings=warnings
        )
        pkg_bytes = encode_deterministic_json(package_doc)
        pkg_sha = sha256_hex(pkg_bytes)

        yscb_entry_rel = "yscb.py" if norm_host_posix(host_rel) == "." else f"{norm_host_posix(host_rel).rstrip('/')}/yscb.py"
        ws_manifest_doc: dict[str, object] = {
            "protocol_version": VIEW_PROTOCOL_VERSION,
            "host_dir_rel": norm_host_posix(host_rel),
            "yscb_root_rel": norm_host_posix(yscb_rel),
            "yscb_entry_rel": yscb_entry_rel,
            "python_executable_hint": sys.executable,
            "agent_env_prefixes": _read_core_agent_env_prefixes(ctx),
            "status_poll_ms": cfg.status_poll_ms,
            "hidden_modules": list(cfg.hidden_modules),
            "uri_mounts": _collect_uri_mounts(ctx, project_abs),
            "contributes": runtime_catalog,
            "extension_bundle_sha256": bundle_sha,
            "package_json_sha256": pkg_sha,
        }
        ws_bytes = encode_deterministic_json(ws_manifest_doc)

    # Strict atomic write order: (1) icons -> (2) dist/extension.js -> (3) yscb-workspace.json -> (4) package.json
    with ctx.profiler.scope_relative("Vscode/ExtSynthesizer/WriteExtensionFiles"):
        ordered_writes: tuple[tuple[str, bytes], ...] = (
            (f"{EXT_ROOT_REL}/resources/yscb-activity.svg", svg_bytes),
            (f"{EXT_ROOT_REL}/resources/yscb-icon.png", icon_bytes),
            (f"{EXT_ROOT_REL}/dist/extension.js", bundle_bytes),
            (f"{EXT_ROOT_REL}/yscb-workspace.json", ws_bytes),
            (f"{EXT_ROOT_REL}/package.json", pkg_bytes),
        )
        for rel_dst, payload in ordered_writes:
            zero_touch_write_bytes(ctx.vfs, SemanticUri("project", rel_dst), payload, dry_run=dry_run)

    return ExtensionSynthesisResult(
        extension_synced=True,
        synthesized_views=synthesized_views,
        warnings=tuple(warnings),
    )


def remove_local_extension(ctx: TaskContext) -> bool:
    """Remove project://.vscode/extensions/yscb-vscode/ during revert."""
    ext_root = SemanticUri("project", EXT_ROOT_REL)
    if not ctx.vfs.exists(ext_root):
        return False
    ctx.vfs.delete(ext_root, recursive=True)
    return True
