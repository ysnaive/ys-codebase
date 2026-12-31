"""Read-only VS Code ViewProtocol v1 providers and offline snapshot sync for gdrive-workspace."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import json
from typing import Final, Literal, Optional

from core.surface.sdk import ErrorCode, ModuleDatabase, SemanticUri, TaskContext, YscbError
from core.surface.sdk.advanced import TaskId
from sdk import ConflictItem, StatusInput, StatusOutput

from ._prof import prof_scope
from .classifier import CompiledEligibilityClassifier, normalize_rel_path
from .config import GdriveWorkspaceConfig, STATE_DB_URI, SYNC_SPACE_ID
from .git_probe import probe_git_branch
from .quarantine import inspect_local_quarantine, resolve_workspace_uri
from .state_store import open_state_db
from .status_projector import compute_status_with_details
from .vscode_dtos import (
    StatusBarBadgeResponse,
    ViewHeaderCard,
    ViewMetricItem,
    ViewNode,
    ViewNodeCommand,
    ViewTreeResponse,
    WorkspaceDiagnosticItem,
    WorkspaceDiagnosticsResponse,
)

VSCODE_VIEW_SNAPSHOT_URI: Final[SemanticUri] = SemanticUri("cache", "gdrive-workspace/vscode_view.json")
VSCODE_STATUS_BAR_SNAPSHOT_URI: Final[SemanticUri] = SemanticUri("cache", "gdrive-workspace/vscode_status_bar.json")
LAST_SYNC_SUMMARY_URI: Final[SemanticUri] = SemanticUri("cache", "gdrive-workspace/last_sync_summary.json")
_ICON_COLOR = Literal["", "green", "yellow", "red", "blue", "muted"]


def _format_bytes(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KiB"
    if num_bytes < 1024 * 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.1f} MiB"
    return f"{num_bytes / (1024 * 1024 * 1024):.2f} GiB"


def _format_utc_ms(epoch_ms: int, *, short: bool = False) -> str:
    if epoch_ms <= 0:
        return "Never"
    try:
        dt = datetime.fromtimestamp(epoch_ms / 1000.0, tz=timezone.utc)
        return dt.strftime("%m-%d %H:%M UTC") if short else dt.strftime("%Y-%m-%d %H:%M UTC")
    except (OSError, OverflowError, ValueError):
        return "Never"


def _safe_resolve_file_uri(ctx: TaskContext, rel_path: str) -> Optional[SemanticUri]:
    try:
        return resolve_workspace_uri(ctx, rel_path)
    except (ValueError, YscbError):
        return None


def _serialize_conflict(item: ConflictItem) -> dict[str, object]:
    return {
        "branch_key": item.branch_key,
        "rel_path": item.rel_path,
        "kind": item.kind,
        "local_sha256": item.local_sha256,
        "remote_sha256": item.remote_sha256,
        "remediation": item.remediation,
    }


def load_last_sync_conflicts(ctx: TaskContext, root_folder_id: str) -> tuple[ConflictItem, ...]:
    """Read persisted unresolved sync conflicts from cache without creating any DB or network call."""
    if not root_folder_id:
        return ()
    try:
        if not ctx.vfs.exists(LAST_SYNC_SUMMARY_URI):
            return ()
        raw = json.loads(ctx.vfs.read_text(LAST_SYNC_SUMMARY_URI))
    except (OSError, UnicodeDecodeError, ValueError, YscbError):
        return ()
    if not isinstance(raw, Mapping) or str(raw.get("root_folder_id") or "").strip() != root_folder_id:
        return ()
    raw_items = raw.get("conflicts")
    if not isinstance(raw_items, list):
        return ()
    out: list[ConflictItem] = []
    for rec in raw_items:
        if not isinstance(rec, Mapping):
            continue
        raw_kind = str(rec.get("kind") or "")
        rel_path = str(rec.get("rel_path") or "").strip()
        if not rel_path:
            continue
        parsed_kind: Optional[Literal["CONTENT_CONFLICT", "REMOTE_DUPLICATE", "CASE_COLLISION", "ROUTE_SHADOW"]]
        if raw_kind == "CONTENT_CONFLICT":
            parsed_kind = "CONTENT_CONFLICT"
        elif raw_kind == "REMOTE_DUPLICATE":
            parsed_kind = "REMOTE_DUPLICATE"
        elif raw_kind == "CASE_COLLISION":
            parsed_kind = "CASE_COLLISION"
        elif raw_kind == "ROUTE_SHADOW":
            parsed_kind = "ROUTE_SHADOW"
        else:
            continue
        out.append(
            ConflictItem(
                branch_key=str(rec.get("branch_key") or "main"),
                rel_path=rel_path,
                kind=parsed_kind,
                local_sha256=str(rec["local_sha256"]) if isinstance(rec.get("local_sha256"), str) else None,
                remote_sha256=str(rec["remote_sha256"]) if isinstance(rec.get("remote_sha256"), str) else None,
                remediation=str(rec.get("remediation") or ""),
            )
        )
    return tuple(out)


def persist_last_sync_conflicts(
    ctx: TaskContext,
    root_folder_id: str,
    conflicts: Sequence[ConflictItem],
    *,
    target_paths: Sequence[str] = (),
) -> None:
    """Persist latest unresolved conflicts for zero-network VS Code view, status bar, and Problems panel."""
    clean_root = root_folder_id.strip()
    norm_targets = tuple(p for p in (normalize_rel_path(r) for r in target_paths) if p)
    if norm_targets:
        prior = load_last_sync_conflicts(ctx, clean_root)
        by_key: dict[tuple[str, str, str], ConflictItem] = {}
        for item in prior:
            norm_rel = normalize_rel_path(item.rel_path)
            if not any(norm_rel == t or norm_rel.startswith(f"{t}/") for t in norm_targets):
                by_key[(item.branch_key, item.rel_path, item.kind)] = item
        for item in conflicts:
            by_key[(item.branch_key, item.rel_path, item.kind)] = item
        merged = tuple(sorted(by_key.values(), key=lambda c: (c.rel_path, c.branch_key, c.kind)))
    else:
        merged = tuple(conflicts)

    doc = {
        "root_folder_id": clean_root,
        "conflicts": [_serialize_conflict(c) for c in merged],
    }
    try:
        _write_json_if_changed(ctx, LAST_SYNC_SUMMARY_URI, doc)
    except (OSError, UnicodeDecodeError, YscbError) as exc:
        ctx.logger.warning(f"Failed to persist gdrive-workspace conflict summary: {exc}")


def _summarize_local_sizes(
    local_sizes: Mapping[str, int],
    *,
    warn_mb: int,
) -> tuple[int, tuple[tuple[str, int, int], ...], int, int]:
    """Summarize already-classified local file sizes by top-level directory plus large-file stats."""
    threshold_bytes = max(1, warn_mb) * 1024 * 1024
    buckets: dict[str, list[int]] = {}
    large_count = 0
    large_bytes = 0
    for norm, size_b in local_sizes.items():
        if size_b >= threshold_bytes:
            large_count += 1
            large_bytes += size_b
        top = norm.split("/", 1)[0] if "/" in norm else "(root)"
        stat = buckets.setdefault(top, [0, 0])
        stat[0] += 1
        stat[1] += size_b
    summary = tuple((k, v[0], v[1]) for k, v in sorted(buckets.items()))
    return (len(local_sizes), summary, large_count, large_bytes)


def _collect_synced_space_groups(
    ctx: TaskContext,
    cfg: GdriveWorkspaceConfig,
) -> tuple[int, tuple[tuple[str, int, int], ...], int, int]:
    """Summarize opted-in /gdws_sync files grouped by top-level directory plus large-file stats (pure read-only)."""
    try:
        entries = ctx.spaces.list_files(SYNC_SPACE_ID)
    except YscbError:
        return (0, (), 0, 0)
    classifier = CompiledEligibilityClassifier(cfg)
    local_sizes: dict[str, int] = {}
    for ent in entries:
        norm = normalize_rel_path(str(ent.rel_path))
        if not norm or classifier.classify(norm) != "eligible":
            continue
        local_sizes[norm] = int(ent.size_bytes)
    return _summarize_local_sizes(local_sizes, warn_mb=cfg.git_large_file_warn_mb)


def _collect_readonly_status(
    ctx: TaskContext,
    cfg: GdriveWorkspaceConfig,
    *,
    watch_paused_reason: str = "",
    db: Optional[ModuleDatabase] = None,
) -> tuple[StatusOutput, tuple[str, ...], tuple[tuple[str, int, int], ...], int, int]:
    """Compute strictly read-only offline status without creating state.db when absent."""
    clean_root = cfg.root_folder_id.strip()
    rebind_reason = ""
    if clean_root:
        db_uri = SemanticUri.parse(STATE_DB_URI)
        eff_db: Optional[ModuleDatabase] = db
        owned_db = False
        if eff_db is None and ctx.vfs.exists(db_uri):
            with prof_scope(ctx, "Gdws/VscodeView/OpenStateDb"):
                eff_db = open_state_db(ctx.vfs)
                owned_db = True
        if eff_db is not None:
            local_sizes: dict[str, int] = {}
            try:
                with prof_scope(ctx, "Gdws/VscodeView/ReadonlyStatus"):
                    st_out, pending_paths = compute_status_with_details(
                        ctx,
                        eff_db,
                        cfg,
                        StatusInput(remote=False),
                        include_large_file_warnings=False,
                        collect_local_sizes=local_sizes,
                    )
                with prof_scope(ctx, "Gdws/VscodeView/SpaceGroups"):
                    _, space_groups, large_cnt, large_bytes = _summarize_local_sizes(
                        local_sizes, warn_mb=cfg.git_large_file_warn_mb
                    )
                return (st_out, pending_paths, space_groups, large_cnt, large_bytes)
            except YscbError as exc:
                if exc.detail.code in (ErrorCode.CONFIG_INVALID, ErrorCode.BUSINESS_FAILURE) and (
                    "rebind" in exc.detail.message.lower() or "root_folder_id" in exc.detail.message.lower()
                ):
                    rebind_reason = exc.detail.message
                else:
                    raise
            finally:
                if owned_db:
                    eff_db.close()

    with prof_scope(ctx, "Gdws/VscodeView/SpaceGroups"):
        opted_count, space_groups, large_cnt, large_bytes = _collect_synced_space_groups(ctx, cfg)
    with prof_scope(ctx, "Gdws/VscodeView/FallbackProbe"):
        branch_state = probe_git_branch(ctx, cfg)
        q_stats = inspect_local_quarantine(ctx)
    fallback = StatusOutput(
        root_folder_id=clean_root,
        drive_id="",
        watermark_initialized=False,
        active_branch=branch_state.active_branch,
        detached_head=branch_state.detached_head,
        watch_enabled=cfg.watch_enabled,
        last_full_sync_ms=0,
        local_quarantine_files=q_stats.file_count,
        local_quarantine_bytes=q_stats.total_bytes,
        pending_push_count=opted_count,
        pending_pull_count=0,
        skipped_security_excluded=(),
        conflicts=(),
        large_git_file_warnings=(),
        watch_paused_reason=rebind_reason or watch_paused_reason,
        remote_checked=False,
        opted_in_files=opted_count,
    )
    return (fallback, (), space_groups, large_cnt, large_bytes)


def build_workspace_view_response(
    ctx: TaskContext,
    *,
    watch_paused_reason: str = "",
    db: Optional[ModuleDatabase] = None,
) -> ViewTreeResponse:
    """Build the strictly read-only Google Drive Workspace TreeView payload (zero network, zero DB creation)."""
    with prof_scope(ctx, "Gdws/VscodeView"):
        cfg = ctx.load_config(GdriveWorkspaceConfig)
        st, pending_paths, space_groups, large_cnt, large_bytes = _collect_readonly_status(
            ctx, cfg, watch_paused_reason=watch_paused_reason, db=db
        )
        with prof_scope(ctx, "Gdws/VscodeView/LoadConflicts"):
            conflicts = load_last_sync_conflicts(ctx, st.root_folder_id)
        paused_reason = watch_paused_reason or st.watch_paused_reason

        # 1. Dashboard Hero + 2x2 KPI metrics card (Large Files strictly stats-only, zero Warning nodes)
        branch_desc = f"{st.active_branch} (DETACHED)" if st.detached_head else st.active_branch
        watch_badge: str
        watch_tone: _ICON_COLOR
        if not st.root_folder_id:
            watch_badge, watch_tone = "UNBOUND", "yellow"
        elif paused_reason:
            watch_badge, watch_tone = "WATCH PAUSED", "yellow"
        elif st.watch_enabled:
            watch_badge, watch_tone = "WATCH ON", "green"
        else:
            watch_badge, watch_tone = "WATCH OFF", "muted"

        if st.root_folder_id:
            short_id = f"{st.root_folder_id[:10]}…" if len(st.root_folder_id) > 10 else st.root_folder_id
            card_title = branch_desc
            card_sub = f"Root {short_id} · {_format_utc_ms(st.last_full_sync_ms, short=True)}"
        else:
            card_title = "Not Bound"
            card_sub = "Run 'yscb gdrive-workspace init <folder>'"

        pending_tip = (
            "\n".join(pending_paths[:15]) + (f"\n… +{len(pending_paths) - 15} more" if len(pending_paths) > 15 else "")
            if pending_paths
            else "All opted-in files are up to date."
        )
        spaces_tip = (
            "\n".join(f"{d}/: {cnt} file(s) ({_format_bytes(sz)})" if d != "(root)" else f"(root): {cnt} file(s) ({_format_bytes(sz)})" for d, cnt, sz in space_groups[:15])
            if space_groups
            else "No files opted into /gdws_sync. Configure in config://core/contribute.json."
        )
        metrics = (
            ViewMetricItem(
                label="Pending Push",
                value=str(st.pending_push_count),
                subtext="to push" if st.pending_push_count > 0 else "synced",
                tone="blue" if st.pending_push_count > 0 else "muted",
                tooltip=pending_tip,
            ),
            ViewMetricItem(
                label="Opted-in",
                value=str(st.opted_in_files),
                subtext=f"{len(space_groups)} dirs" if st.opted_in_files > 0 else "0 dirs",
                tone="" if st.opted_in_files > 0 else "yellow",
                tooltip=spaces_tip,
            ),
            ViewMetricItem(
                label="Quarantine",
                value=f"{st.local_quarantine_files} file(s)",
                subtext=_format_bytes(st.local_quarantine_bytes),
                tone="muted",
                tooltip=f"Local quarantine: {st.local_quarantine_files} file(s), {_format_bytes(st.local_quarantine_bytes)}",
            ),
            ViewMetricItem(
                label=f"Large ≥{cfg.git_large_file_warn_mb}M",
                value=f"{large_cnt} file(s)",
                subtext=f"{_format_bytes(large_bytes)}" if large_cnt > 0 else "0 B",
                tone="muted",
                tooltip="Statistical count of opted-in large files (non-blocking, zero warnings).",
            ),
        )
        header_card = ViewHeaderCard(
            title=card_title,
            subtitle=card_sub,
            badge=watch_badge,
            badge_tone=watch_tone,
            alert_text=f"Watch Paused: {paused_reason}" if paused_reason else "",
            alert_tone="yellow" if paused_reason else "",
            metrics=metrics,
        )

        # Fixed single-line Conflicts strip (fixed-height dashboard, zero layout jump)
        if conflicts:
            first_c = conflicts[0]
            first_uri = _safe_resolve_file_uri(ctx, first_c.rel_path)
            is_md = first_c.rel_path.lower().endswith(".md")
            extra_tag = f" (+{len(conflicts) - 1})" if len(conflicts) > 1 else ""
            tip_lines = [f"[{c.kind}] {c.rel_path} — {c.remediation}" for c in conflicts[:10]]
            conflict_strip = ViewNode(
                id="gdws:conflicts:strip",
                label=f"Conflicts ({len(conflicts)})",
                description=f"{first_c.rel_path}{extra_tag}",
                tooltip="\n".join(tip_lines),
                icon="error",
                icon_color="red",
                command=ViewNodeCommand(kind="open_file", target_uri=first_uri, preview=is_md) if first_uri is not None else None,
                action_ids=("resolve_prefer_local", "resolve_prefer_remote"),
                action_args={
                    "resolve_prefer_local": {"paths": [first_c.rel_path], "prefer": "local"},
                    "resolve_prefer_remote": {"paths": [first_c.rel_path], "prefer": "remote"},
                },
                resource_uri=first_uri,
                resource_kind="file" if first_uri is not None else "",
            )
        else:
            conflict_strip = ViewNode(
                id="gdws:conflicts:strip",
                label="Conflicts",
                description="0 · Clean",
                tooltip="No unresolved Google Drive sync conflicts.",
                icon="pass-filled",
                icon_color="green",
            )
        return ViewTreeResponse(nodes=(conflict_strip,), empty_message="", header_card=header_card)


def build_status_bar_response(
    ctx: TaskContext,
    *,
    watch_paused_reason: str = "",
) -> StatusBarBadgeResponse:
    """Build conditional status bar alert badge (hidden when healthy; zero network, zero DB creation)."""
    with prof_scope(ctx, "Gdws/VscodeStatusBar"):
        cfg = ctx.load_config(GdriveWorkspaceConfig)
        with prof_scope(ctx, "Gdws/VscodeStatusBar/LoadConflicts"):
            conflicts = load_last_sync_conflicts(ctx, cfg.root_folder_id.strip())
        if conflicts:
            return StatusBarBadgeResponse(
                visible=True,
                text=f"$(cloud-offline) Drive: {len(conflicts)} conflict(s)",
                tooltip="\n".join(
                    [
                        f"Google Drive Workspace has {len(conflicts)} unresolved sync conflict(s):",
                        *(f"- [{c.kind}] {c.rel_path}" for c in conflicts[:5]),
                    ]
                ),
                severity="error",
            )
        if watch_paused_reason:
            return StatusBarBadgeResponse(
                visible=True,
                text="$(warning) Drive: Watch Paused",
                tooltip=f"Google Drive background watch is paused: {watch_paused_reason}",
                severity="warning",
            )
        return StatusBarBadgeResponse(visible=False, text="", tooltip="", severity="normal")


def build_diagnostics_response(ctx: TaskContext) -> WorkspaceDiagnosticsResponse:
    """Project unresolved Google Drive sync conflicts as Problems errors (strictly zero Large File warnings)."""
    with prof_scope(ctx, "Gdws/VscodeDiagnostics"):
        cfg = ctx.load_config(GdriveWorkspaceConfig)
        with prof_scope(ctx, "Gdws/VscodeDiagnostics/LoadConflicts"):
            conflicts = load_last_sync_conflicts(ctx, cfg.root_folder_id.strip())
        items: list[WorkspaceDiagnosticItem] = []
        for c in conflicts:
            f_uri = _safe_resolve_file_uri(ctx, c.rel_path)
            if f_uri is None:
                continue
            msg = f"[{c.kind}] {c.remediation}" if c.remediation else f"[{c.kind}] Sync conflict on {c.rel_path}"
            items.append(
                WorkspaceDiagnosticItem(
                    file_uri=f_uri,
                    message=msg,
                    line=1,
                    column=1,
                    severity="error",
                    code=f"gdrive:{c.kind}",
                )
            )
        return WorkspaceDiagnosticsResponse(items=tuple(items))


def _encode_wire_value(val: object) -> object:
    if isinstance(val, (SemanticUri, TaskId)):
        return str(val)
    if isinstance(val, Mapping):
        return {str(k): _encode_wire_value(v) for k, v in val.items()}
    if isinstance(val, (tuple, list)):
        return [_encode_wire_value(x) for x in val]
    return val


def _encode_command(cmd: Optional[ViewNodeCommand]) -> Optional[dict[str, object]]:
    if cmd is None:
        return None
    return {
        "kind": cmd.kind,
        "target_uri": str(cmd.target_uri) if cmd.target_uri is not None else None,
        "left_uri": str(cmd.left_uri) if cmd.left_uri is not None else None,
        "right_uri": str(cmd.right_uri) if cmd.right_uri is not None else None,
        "line": cmd.line,
        "preview": cmd.preview,
        "task_id": str(cmd.task_id) if cmd.task_id is not None else None,
        "args": _encode_wire_value(cmd.args),
        "pick_placeholder": cmd.pick_placeholder,
        "pick_arg_key": cmd.pick_arg_key,
        "pick_items": [
            {"label": it.label, "value": it.value, "description": it.description}
            for it in cmd.pick_items
        ],
        "target_module": cmd.target_module,
    }


def _encode_node(node: ViewNode) -> dict[str, object]:
    return {
        "id": node.id,
        "label": node.label,
        "description": node.description,
        "tooltip": node.tooltip,
        "icon": node.icon,
        "icon_color": node.icon_color,
        "expanded": node.expanded,
        "command": _encode_command(node.command),
        "action_ids": list(node.action_ids),
        "action_args": _encode_wire_value(node.action_args),
        "children": [_encode_node(ch) for ch in node.children],
        "resource_uri": str(node.resource_uri) if node.resource_uri is not None else None,
        "resource_kind": node.resource_kind,
    }


def _write_json_if_changed(ctx: TaskContext, uri: SemanticUri, doc: Mapping[str, object]) -> None:
    payload = json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if ctx.vfs.exists(uri):
        try:
            if ctx.vfs.read_text(uri) == payload:
                return
        except (OSError, UnicodeDecodeError, YscbError):
            pass
    ctx.vfs.write_text(uri, payload)


def _encode_header_card(hc: Optional[ViewHeaderCard]) -> Optional[dict[str, object]]:
    if hc is None:
        return None
    return {
        "title": hc.title,
        "subtitle": hc.subtitle,
        "badge": hc.badge,
        "badge_tone": hc.badge_tone,
        "breadcrumb_label": hc.breadcrumb_label,
        "breadcrumb_tooltip": hc.breadcrumb_tooltip,
        "breadcrumb_command": _encode_command(hc.breadcrumb_command),
        "breadcrumb_resource_uri": str(hc.breadcrumb_resource_uri) if hc.breadcrumb_resource_uri is not None else None,
        "progress_done": hc.progress_done,
        "progress_total": hc.progress_total,
        "progress_label": hc.progress_label,
        "alert_text": hc.alert_text,
        "alert_tone": hc.alert_tone,
        "metrics": [
            {"label": m.label, "value": m.value, "subtext": m.subtext, "tone": m.tone, "tooltip": m.tooltip}
            for m in hc.metrics
        ],
        "resource_uri": str(hc.resource_uri) if hc.resource_uri is not None else None,
        "resource_kind": hc.resource_kind,
        "command": _encode_command(hc.command),
        "action_ids": list(hc.action_ids),
        "action_args": _encode_wire_value(hc.action_args),
    }


def refresh_vscode_snapshots(
    ctx: TaskContext,
    *,
    watch_paused_reason: str = "",
    db: Optional[ModuleDatabase] = None,
) -> None:
    """Persist VS Code TreeView and conditional status bar snapshots for zero-wake offline reads."""
    with prof_scope(ctx, "Gdws/VscodeRefreshSnapshots"):
        try:
            view_resp = build_workspace_view_response(ctx, watch_paused_reason=watch_paused_reason, db=db)
            sb_resp = build_status_bar_response(ctx, watch_paused_reason=watch_paused_reason)
            with prof_scope(ctx, "Gdws/VscodeRefreshSnapshots/WriteSnapshots"):
                _write_json_if_changed(
                    ctx,
                    VSCODE_VIEW_SNAPSHOT_URI,
                    {
                        "protocol_version": view_resp.protocol_version,
                        "nodes": [_encode_node(n) for n in view_resp.nodes],
                        "empty_message": view_resp.empty_message,
                        "header_card": _encode_header_card(view_resp.header_card),
                    },
                )
                _write_json_if_changed(
                    ctx,
                    VSCODE_STATUS_BAR_SNAPSHOT_URI,
                    {
                        "visible": sb_resp.visible,
                        "text": sb_resp.text,
                        "tooltip": sb_resp.tooltip,
                        "severity": sb_resp.severity,
                        "command": _encode_command(sb_resp.command),
                    },
                )
        except (OSError, UnicodeDecodeError, YscbError) as exc:
            ctx.logger.warning(f"Failed to refresh gdrive-workspace VS Code snapshots: {exc}")
