"""Read-only VS Code ViewProtocol v1 providers and offline snapshot sync for agents-workflow."""

from __future__ import annotations

from collections.abc import Mapping
import json
import re
from typing import Final, Literal, Optional

from core.surface.sdk import SemanticUri, TaskContext, YscbError
from core.surface.sdk.advanced import TaskId
from yscb.agents_workflow.sdk import AwConfig, StepSpec

from .ast_adapter import begin_region_cache_scope
from .backlog import _parse_roadmap_summary
from .plan_engine import (
    _active_frontier_index,
    _classify_ledger_status,
    _evaluate_step_gates,
    _on_resume_step_ids,
)
from .plan_ledger import (
    PLAN_LEDGER_FILENAME,
    PlanState,
    normalize_single_frontier,
    parse_plan_ledger,
    read_active_plan_rel,
)
from .vscode_dtos import (
    ViewHeaderCard,
    ViewNode,
    ViewNodeCommand,
    ViewTreeResponse,
    WorkspaceDiagnosticItem,
    WorkspaceDiagnosticsResponse,
)

VSCODE_PLANS_SNAPSHOT_URI: Final[SemanticUri] = SemanticUri("cache", "agents-workflow/vscode_plans_view.json")
_TODO_OPEN_RE: Final[re.Pattern[str]] = re.compile(r"^\s*-\s+\[\s\]\s+\*\*(TODO-\d+)\*\*(.*)$")
_QUEUE_ITEM_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(\d+)\.\s+(.*)$")
_DATE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}_\d{2}_\d{2}(?:_\d{4})?_")
_SUB_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^sub_(\d+)_(.*)$")
_UPPER_TOKENS: Final[Mapping[str, str]] = {
    "ui": "UI",
    "ux": "UX",
    "api": "API",
    "cli": "CLI",
    "sdk": "SDK",
    "aw": "AW",
    "ast": "AST",
    "kdb": "KDB",
    "gcp": "GCP",
    "mcp": "MCP",
    "db": "DB",
    "rpc": "RPC",
    "ttl": "TTL",
    "id": "ID",
    "json": "JSON",
    "dag": "DAG",
    "ci": "CI",
    "e2e": "E2E",
    "vscode": "VS Code",
    "gdrive": "GDrive",
}
_MINOR_WORDS: Final[frozenset[str]] = frozenset({"and", "or", "of", "in", "to", "for", "on", "the"})
_ICON_COLOR = Literal["", "green", "yellow", "red", "blue", "muted"]


def _strip_date_prefix(name: str) -> str:
    stripped = _DATE_PREFIX_RE.sub("", name, count=1)
    return stripped or name


def _humanize_slug(slug: str) -> str:
    tokens = [t for t in slug.replace("-", "_").split("_") if t]
    if not tokens:
        return slug
    out: list[str] = []
    for idx, tok in enumerate(tokens):
        low = tok.lower()
        if low in _UPPER_TOKENS:
            out.append(_UPPER_TOKENS[low])
        elif len(low) >= 2 and low[0] == "v" and low[1:].isdigit():
            out.append(low)
        elif idx > 0 and low in _MINOR_WORDS:
            out.append(low)
        else:
            out.append(tok[0].upper() + tok[1:])
    return " ".join(out)


def _format_plan_title(name: str) -> str:
    """Format raw plan/sub-plan directory name into compact Title Case (sub_XX_foo -> #XX Foo)."""
    leaf = _strip_date_prefix(name.rsplit("/", 1)[-1])
    m = _SUB_PREFIX_RE.match(leaf)
    if m is not None:
        return f"#{m.group(1)} {_humanize_slug(m.group(2))}"
    return _humanize_slug(leaf)


def _truncate(text: str, limit: int = 64) -> str:
    clean = " ".join(text.split())
    if len(clean) <= limit:
        return clean
    return clean[: max(1, limit - 1)].rstrip() + "…"


def _plan_visual(state: PlanState) -> tuple[str, _ICON_COLOR]:
    if state == "ACTIVE":
        return ("play-circle", "blue")
    if state == "PAUSED":
        return ("debug-pause", "yellow")
    if state == "CLOSED":
        return ("pass-filled", "green")
    return ("circle-outline", "muted")


def _build_plan_file_nodes(
    ctx: TaskContext,
    plan_rel: str,
    plan_u: SemanticUri,
    *,
    prescanned_files: Optional[tuple[SemanticUri, ...]] = None,
    include_ledger: bool = True,
) -> tuple[ViewNode, ...]:
    """List real document files inside plan_u with plan.md pinned first when included; .md opens in Markdown Preview."""
    entries: list[SemanticUri] = []
    if prescanned_files is not None:
        entries = list(prescanned_files)
    else:
        try:
            raw_entries = ctx.vfs.iter_entries(plan_u, recursive=False)
        except (OSError, YscbError):
            return ()
        for ent in raw_entries:
            if ent.name.startswith("."):
                continue
            try:
                st = ctx.vfs.stat(ent)
            except (OSError, YscbError):
                continue
            if not st.exists or st.is_dir:
                continue
            entries.append(ent)
    if not include_ledger:
        entries = [ent for ent in entries if ent.name != PLAN_LEDGER_FILENAME]
    entries.sort(key=lambda u: (0 if u.name == PLAN_LEDGER_FILENAME else 1, u.name.lower(), u.name))

    nodes: list[ViewNode] = []
    for ent in entries:
        is_md = ent.name.lower().endswith(".md")
        is_ledger = ent.name == PLAN_LEDGER_FILENAME
        icon = "book" if is_ledger else ("markdown" if is_md else "file")
        icon_color: _ICON_COLOR = "blue" if is_ledger else "muted"
        tip = f"Open {ent} (Markdown Preview)" if is_md else f"Open {ent}"
        nodes.append(
            ViewNode(
                id=f"aw:file:{plan_rel}:{ent.name}",
                label=ent.name,
                tooltip=tip,
                icon=icon,
                icon_color=icon_color,
                command=ViewNodeCommand(kind="open_file", target_uri=ent, preview=is_md),
            )
        )
    return tuple(nodes)


def _scan_plans_with_files(
    ctx: TaskContext,
    aw_cfg: AwConfig,
) -> list[tuple[str, SemanticUri, tuple[SemanticUri, ...], list[tuple[str, SemanticUri]]]]:
    """Single-pass scan of plans root collecting top-level files and valid sub-plan directories."""
    plans_root = aw_cfg.paths.plans
    try:
        top_entries = sorted(ctx.vfs.iter_entries(plans_root, recursive=False), key=lambda u: u.name)
    except (OSError, YscbError):
        return []
    archived_str = str(aw_cfg.paths.archived).rstrip("/")
    roadmap_str = str(aw_cfg.paths.roadmap).rstrip("/")
    results: list[tuple[str, SemanticUri, tuple[SemanticUri, ...], list[tuple[str, SemanticUri]]]] = []

    for ent in top_entries:
        ent_s = str(ent).rstrip("/")
        if ent_s in (archived_str, roadmap_str) or ent.name in ("archived", "roadmap"):
            continue
        try:
            st = ctx.vfs.stat(ent)
        except (OSError, YscbError):
            continue
        if not st.exists or not st.is_dir:
            continue
        try:
            child_entries = sorted(ctx.vfs.iter_entries(ent, recursive=False), key=lambda u: u.name)
        except (OSError, YscbError):
            continue
        has_ledger = False
        top_files: list[SemanticUri] = []
        subs: list[tuple[str, SemanticUri]] = []
        for ch in child_entries:
            try:
                ch_st = ctx.vfs.stat(ch)
            except (OSError, YscbError):
                continue
            if not ch_st.exists:
                continue
            if ch_st.is_dir:
                try:
                    if ctx.vfs.exists(ch.join(PLAN_LEDGER_FILENAME)):
                        subs.append((f"{ent.name}/{ch.name}", ch))
                except (OSError, YscbError):
                    continue
            else:
                if ch.name == PLAN_LEDGER_FILENAME:
                    has_ledger = True
                if not ch.name.startswith("."):
                    top_files.append(ch)
        if not has_ledger:
            continue
        results.append((ent.name, ent, tuple(top_files), subs))
    return results


def _safe_plan_file_uri(plan_u: SemanticUri, raw_file: str) -> SemanticUri:
    """Resolve an issue file reference inside plan_u, falling back to plan.md on invalid paths."""
    fallback = plan_u.join(PLAN_LEDGER_FILENAME)
    clean = raw_file.strip()
    if not clean:
        return fallback
    if "://" in clean:
        try:
            return SemanticUri.parse(clean)
        except (ValueError, YscbError):
            return fallback
    if clean.startswith("./"):
        clean = clean[2:]
    if not clean or clean.startswith("/") or "\\" in clean or ":" in clean:
        return fallback
    segs = [s for s in clean.split("/") if s]
    if not segs or any(s in (".", "..") for s in segs):
        return fallback
    try:
        return plan_u.join("/".join(segs))
    except (ValueError, YscbError):
        return fallback


def _load_step_specs(ctx: TaskContext) -> dict[str, StepSpec]:
    agg = ctx.load_contributes()
    return dict(agg.decode_point("steps", dict[str, StepSpec])) if agg.has_point("steps") else {}


def _load_plan_status(
    ctx: TaskContext,
    plan_u: SemanticUri,
    plan_rel: str,
    step_specs: Mapping[str, StepSpec],
    on_resume_steps: frozenset[str],
) -> Optional[tuple[PlanState, Optional[str], int, int]]:
    try:
        ledger_text = ctx.vfs.read_text(plan_u.join(PLAN_LEDGER_FILENAME))
    except (OSError, UnicodeDecodeError, YscbError):
        return None
    ld = parse_plan_ledger(ledger_text, fallback_name=plan_rel)
    norm_steps = normalize_single_frontier(ld.steps, on_resume_steps=on_resume_steps)
    return _classify_ledger_status(norm_steps, step_specs, on_resume_steps)


def _plan_dir_actions(
    plan_rel: str,
    plan_u: SemanticUri,
    p_state: PlanState,
    *,
    is_active: bool,
    is_top_level: bool,
) -> tuple[tuple[str, ...], dict[str, dict[str, str]]]:
    """Build context-menu action IDs and arguments for a plan or sub-plan directory node."""
    ledger_uri = str(plan_u.join(PLAN_LEDGER_FILENAME))
    action_ids: list[str] = ["open_plan_editor", "open_plan_preview"]
    action_args: dict[str, dict[str, str]] = {
        "open_plan_editor": {"target_uri": ledger_uri},
        "open_plan_preview": {"target_uri": ledger_uri},
    }
    if not is_active:
        action_ids.append("set_active_plan")
        action_args["set_active_plan"] = {"selector": plan_rel}
    if is_top_level and p_state == "CLOSED":
        action_ids.append("archive_plan")
        action_args["archive_plan"] = {"selector": plan_rel}
    return (tuple(action_ids), action_args)


def _build_plan_node(
    ctx: TaskContext,
    plan_rel: str,
    plan_u: SemanticUri,
    step_specs: Mapping[str, StepSpec],
    on_resume_steps: frozenset[str],
    *,
    display_name: str,
    expanded: bool,
    is_active: bool = False,
    sub_nodes: tuple[ViewNode, ...] = (),
    prescanned_files: Optional[tuple[SemanticUri, ...]] = None,
    icon_override: Optional[str] = None,
) -> Optional[ViewNode]:
    status = _load_plan_status(ctx, plan_u, plan_rel, step_specs, on_resume_steps)
    if status is None:
        return None
    p_state, f_id, done, total = status
    icon, color = _plan_visual(p_state)
    if icon_override:
        icon = icon_override
    desc = f"{p_state} · {f_id} ({done}/{total})" if f_id else f"{p_state} ({done}/{total})"
    file_nodes = _build_plan_file_nodes(ctx, plan_rel, plan_u, prescanned_files=prescanned_files)
    children = (*file_nodes, *sub_nodes)
    act_ids, act_args = _plan_dir_actions(
        plan_rel,
        plan_u,
        p_state,
        is_active=is_active,
        is_top_level="/" not in plan_rel,
    )
    return ViewNode(
        id=f"aw:plan:{plan_rel}",
        label=display_name,
        description=desc,
        tooltip=f"{plan_rel}\n{desc}",
        icon=icon,
        icon_color=color,
        expanded=expanded,
        command=None,
        action_ids=act_ids,
        action_args=act_args,
        children=children,
        resource_uri=plan_u,
        resource_kind="dir",
    )


def _build_backlog_section(
    ctx: TaskContext,
    aw_cfg: AwConfig,
    *,
    has_active_plan: bool = False,
    default_expanded: bool = False,
) -> Optional[ViewNode]:
    rm_dir = aw_cfg.paths.roadmap
    try:
        rm_entries = sorted(ctx.vfs.iter_entries(rm_dir, recursive=False), key=lambda u: u.name)
    except (OSError, YscbError):
        return None
    q_uri: Optional[SemanticUri] = None
    todo_uri: Optional[SemanticUri] = None
    roadmap_uris: list[SemanticUri] = []
    for ent in rm_entries:
        if not ent.name.endswith(".md"):
            continue
        try:
            st = ctx.vfs.stat(ent)
        except (OSError, YscbError):
            continue
        if not st.exists or st.is_dir:
            continue
        low = ent.name.lower()
        if low == "queue.md":
            q_uri = ent
        elif low == "todo.md":
            todo_uri = ent
        else:
            roadmap_uris.append(ent)

    groups: list[ViewNode] = []
    total_items = 0

    if q_uri is not None:
        try:
            q_lines = ctx.vfs.read_text(q_uri).splitlines()
        except (OSError, UnicodeDecodeError, YscbError):
            q_lines = []
        q_children: list[ViewNode] = []
        for line_no, raw_ln in enumerate(q_lines, start=1):
            m = _QUEUE_ITEM_RE.match(raw_ln)
            if m is not None and m.group(2).strip():
                entry = m.group(2).strip()
                q_children.append(
                    ViewNode(
                        id=f"aw:queue:{line_no}",
                        label=f"{m.group(1)}. {_truncate(entry, 56)}",
                        tooltip=entry,
                        icon="list-ordered",
                        icon_color="blue",
                        command=ViewNodeCommand(kind="open_file", target_uri=q_uri, line=line_no),
                        action_ids=("remove_queue_item",),
                        action_args={"remove_queue_item": {"index": int(m.group(1))}},
                    )
                )
        if q_children:
            total_items += len(q_children)
            groups.append(
                ViewNode(
                    id="aw:backlog:queue",
                    label=f"Queue ({len(q_children)})",
                    icon="list-ordered",
                    icon_color="blue",
                    expanded=False,
                    command=ViewNodeCommand(kind="open_file", target_uri=q_uri),
                    children=tuple(q_children),
                )
            )

    if todo_uri is not None:
        try:
            todo_lines = ctx.vfs.read_text(todo_uri).splitlines()
        except (OSError, UnicodeDecodeError, YscbError):
            todo_lines = []
        todo_children: list[ViewNode] = []
        for line_no, raw_ln in enumerate(todo_lines, start=1):
            m = _TODO_OPEN_RE.match(raw_ln)
            if m is None:
                continue
            tid = m.group(1)
            rest = m.group(2).strip()
            todo_act_ids: tuple[str, ...] = (
                ("promote_todo_new", "promote_todo_active") if has_active_plan else ("promote_todo_new",)
            )
            todo_slug = tid.lower().replace("-", "_")
            todo_act_args: dict[str, dict[str, object]] = {
                "promote_todo_new": {"todo_ids": [tid], "slug": todo_slug},
            }
            if has_active_plan:
                todo_act_args["promote_todo_active"] = {"todo_ids": [tid]}
            todo_children.append(
                ViewNode(
                    id=f"aw:todo:{line_no}:{tid}",
                    label=tid,
                    description=_truncate(rest, 56),
                    tooltip=f"{tid} {rest}",
                    icon="checklist",
                    icon_color="yellow",
                    command=ViewNodeCommand(kind="open_file", target_uri=todo_uri, line=line_no),
                    action_ids=todo_act_ids,
                    action_args=todo_act_args,
                )
            )
        if todo_children:
            total_items += len(todo_children)
            groups.append(
                ViewNode(
                    id="aw:backlog:todo",
                    label=f"Open TODOs ({len(todo_children)})",
                    icon="checklist",
                    icon_color="yellow",
                    expanded=False,
                    command=ViewNodeCommand(kind="open_file", target_uri=todo_uri),
                    children=tuple(todo_children),
                )
            )

    rm_children: list[ViewNode] = []
    for ent in roadmap_uris:
        try:
            title, doc_status, created_date = _parse_roadmap_summary(ctx.vfs.read_text(ent))
        except (OSError, UnicodeDecodeError, YscbError):
            continue
        meta = " | ".join(p for p in (doc_status, created_date) if p)
        rm_children.append(
            ViewNode(
                id=f"aw:roadmap:{ent.name}",
                label=ent.name,
                description=_truncate(title or meta, 56),
                tooltip="\n".join(p for p in (ent.name, title, meta) if p),
                icon="milestone",
                icon_color="muted",
                command=ViewNodeCommand(kind="open_file", target_uri=ent, preview=True),
                action_ids=("promote_roadmap",),
                action_args={"promote_roadmap": {"topic": ent.name}},
            )
        )
    if rm_children:
        total_items += len(rm_children)
        groups.append(
            ViewNode(
                id="aw:backlog:roadmap",
                label=f"Roadmap ({len(rm_children)})",
                icon="milestone",
                icon_color="muted",
                expanded=False,
                children=tuple(rm_children),
            )
        )

    if not groups:
        return None
    return ViewNode(
        id="aw:backlog",
        label=f"Backlog & Queue ({total_items})",
        icon="inbox",
        expanded=default_expanded,
        children=tuple(groups),
    )


def build_plans_view_response(ctx: TaskContext) -> ViewTreeResponse:
    """Build the read-only Workflow & Plans TreeView payload (ViewProtocol v1)."""
    with ctx.profiler.scope_relative("Aw/VscodePlansView"):
        with ctx.profiler.scope_relative("Aw/VscodePlansLoadSpecs"):
            aw_cfg = ctx.load_config(AwConfig)
            step_specs = _load_step_specs(ctx)
            on_resume_steps = _on_resume_step_ids(step_specs)
            active_rel = read_active_plan_rel(ctx)

        header_card: Optional[ViewHeaderCard] = None
        active_flat_nodes: list[ViewNode] = []
        other_children: list[ViewNode] = []
        with ctx.profiler.scope_relative("Aw/VscodePlansScanTrees"):
            all_plans = _scan_plans_with_files(ctx, aw_cfg)
            for top_rel, top_u, top_files, subs in all_plans:
                pretty_top = _format_plan_title(top_rel)
                matched_sub = next(((sr, su) for sr, su in subs if sr == active_rel), None)
                if active_rel == top_rel:
                    top_st = _load_plan_status(ctx, top_u, top_rel, step_specs, on_resume_steps)
                    if top_st is None:
                        continue
                    p_state, f_id, done, total = top_st
                    _icon, color = _plan_visual(p_state)
                    sub_nodes = tuple(
                        n
                        for sub_rel, sub_u in subs
                        if (
                            n := _build_plan_node(
                                ctx,
                                sub_rel,
                                sub_u,
                                step_specs,
                                on_resume_steps,
                                display_name=_format_plan_title(sub_rel),
                                expanded=False,
                            )
                        )
                        is not None
                    )
                    act_ids, act_args = _plan_dir_actions(
                        top_rel, top_u, p_state, is_active=True, is_top_level=True
                    )
                    header_card = ViewHeaderCard(
                        title=pretty_top,
                        badge=p_state,
                        badge_tone=color,
                        progress_done=done,
                        progress_total=total,
                        progress_label=f_id or p_state,
                        resource_uri=top_u,
                        resource_kind="dir",
                        command=ViewNodeCommand(kind="open_file", target_uri=top_u.join(PLAN_LEDGER_FILENAME), preview=True),
                        action_ids=act_ids,
                        action_args=act_args,
                    )
                    active_flat_nodes.extend(
                        _build_plan_file_nodes(ctx, top_rel, top_u, prescanned_files=top_files, include_ledger=False)
                    )
                    active_flat_nodes.extend(sub_nodes)
                    continue

                if matched_sub is not None:
                    sub_rel, sub_u = matched_sub
                    pretty_sub = _format_plan_title(sub_rel)
                    sub_st = _load_plan_status(ctx, sub_u, sub_rel, step_specs, on_resume_steps)
                    if sub_st is not None:
                        p_state, f_id, done, total = sub_st
                        _icon, color = _plan_visual(p_state)
                        parent_ledger_uri = top_u.join(PLAN_LEDGER_FILENAME)
                        act_ids, act_args = _plan_dir_actions(
                            sub_rel, sub_u, p_state, is_active=True, is_top_level=False
                        )
                        header_card = ViewHeaderCard(
                            title=pretty_sub,
                            badge=p_state,
                            badge_tone=color,
                            breadcrumb_label=pretty_top,
                            breadcrumb_tooltip=f"Open parent plan {parent_ledger_uri} (Markdown Preview)",
                            breadcrumb_command=ViewNodeCommand(kind="open_file", target_uri=parent_ledger_uri, preview=True),
                            breadcrumb_resource_uri=parent_ledger_uri,
                            progress_done=done,
                            progress_total=total,
                            progress_label=f_id or p_state,
                            resource_uri=sub_u,
                            resource_kind="dir",
                            command=ViewNodeCommand(kind="open_file", target_uri=sub_u.join(PLAN_LEDGER_FILENAME), preview=True),
                            action_ids=act_ids,
                            action_args=act_args,
                        )
                        active_flat_nodes.extend(_build_plan_file_nodes(ctx, sub_rel, sub_u, include_ledger=False))
                    sibling_nodes = tuple(
                        n
                        for sr, su in subs
                        if sr != sub_rel
                        and (
                            n := _build_plan_node(
                                ctx,
                                sr,
                                su,
                                step_specs,
                                on_resume_steps,
                                display_name=_format_plan_title(sr),
                                expanded=False,
                            )
                        )
                        is not None
                    )
                    parent_node = _build_plan_node(
                        ctx,
                        top_rel,
                        top_u,
                        step_specs,
                        on_resume_steps,
                        display_name=pretty_top,
                        expanded=False,
                        sub_nodes=(),
                        prescanned_files=top_files,
                        icon_override="arrow-up",
                    )
                    if parent_node is not None:
                        active_flat_nodes.append(parent_node)
                    active_flat_nodes.extend(sibling_nodes)
                    continue

                sub_nodes = tuple(
                    n
                    for sub_rel, sub_u in subs
                    if (
                        n := _build_plan_node(
                            ctx,
                            sub_rel,
                            sub_u,
                            step_specs,
                            on_resume_steps,
                            display_name=_format_plan_title(sub_rel),
                            expanded=False,
                        )
                    )
                    is not None
                )
                top_node = _build_plan_node(
                    ctx,
                    top_rel,
                    top_u,
                    step_specs,
                    on_resume_steps,
                    display_name=pretty_top,
                    expanded=False,
                    sub_nodes=sub_nodes,
                    prescanned_files=top_files,
                )
                if top_node is not None:
                    other_children.append(top_node)

        has_active = header_card is not None
        sections: list[ViewNode] = []
        if has_active:
            sections.extend(active_flat_nodes)
        if other_children:
            sections.append(
                ViewNode(
                    id="aw:section:other",
                    label=f"Other Open Plans ({len(other_children)})" if has_active else f"Open Plans ({len(other_children)})",
                    icon="folder",
                    icon_color="muted",
                    expanded=not has_active,
                    children=tuple(other_children),
                )
            )
        with ctx.profiler.scope_relative("Aw/VscodePlansBacklog"):
            backlog_node = _build_backlog_section(
                ctx,
                aw_cfg,
                has_active_plan=has_active,
                default_expanded=not has_active and not other_children,
            )
        if backlog_node is not None:
            sections.append(backlog_node)

        if not has_active:
            if not sections:
                return ViewTreeResponse(
                    nodes=(),
                    empty_message="No active plans or backlog items yet.",
                    header_card=ViewHeaderCard(
                        title="No Active Plan",
                        subtitle="No open plans or backlog items yet.",
                        badge="IDLE",
                        badge_tone="muted",
                    ),
                )
            header_card = ViewHeaderCard(
                title="No Active Plan",
                subtitle="Right-click a plan below to set active.",
                badge="IDLE",
                badge_tone="muted",
            )
        return ViewTreeResponse(nodes=tuple(sections), empty_message="", header_card=header_card)


def build_plan_diagnostics_response(ctx: TaskContext) -> WorkspaceDiagnosticsResponse:
    """Evaluate active frontier gates strictly read-only and map issues to VS Code Problems."""
    with ctx.profiler.scope_relative("Aw/VscodePlanDiagnostics"):
        with ctx.profiler.scope_relative("Aw/VscodeDiagLoadContext"):
            active_rel = read_active_plan_rel(ctx)
            if active_rel is None:
                return WorkspaceDiagnosticsResponse(items=())
            aw_cfg = ctx.load_config(AwConfig)
            plan_u = aw_cfg.paths.plans.join(active_rel)
            try:
                ledger_text = ctx.vfs.read_text(plan_u.join(PLAN_LEDGER_FILENAME))
            except (OSError, UnicodeDecodeError, YscbError):
                return WorkspaceDiagnosticsResponse(items=())

            step_specs = _load_step_specs(ctx)
            on_resume_steps = _on_resume_step_ids(step_specs)
            ld = parse_plan_ledger(ledger_text, fallback_name=active_rel)
            norm_steps = normalize_single_frontier(ld.steps, on_resume_steps=on_resume_steps)
            p_state, _f_id, _done, _total = _classify_ledger_status(norm_steps, step_specs, on_resume_steps)
            if p_state in ("IDLE", "CLOSED"):
                return WorkspaceDiagnosticsResponse(items=())

            f_idx = _active_frontier_index(norm_steps)
            if f_idx is None:
                return WorkspaceDiagnosticsResponse(items=())
            frontier = norm_steps[f_idx]
            spec = step_specs.get(frontier.step_id)
            if spec is None or not spec.gates:
                return WorkspaceDiagnosticsResponse(items=())

        with ctx.profiler.scope_relative("Aw/VscodeDiagEvalGates"), begin_region_cache_scope():
            _verdict, _summary, _files, issues, _label = _evaluate_step_gates(
                ctx,
                plan_u,
                frontier,
                spec,
                norm_steps,
                prior_state="active",
                auto=False,
            )

        with ctx.profiler.scope_relative("Aw/VscodeDiagBuildItems"):
            diag_items: list[WorkspaceDiagnosticItem] = []
            roadmap_todo_uri = aw_cfg.paths.roadmap.join("TODO.md")
            use_roadmap_todo: Optional[bool] = None
            for issue in issues:
                raw_issue_file = issue.file.strip()
                norm_issue_file = raw_issue_file[2:] if raw_issue_file.startswith("./") else raw_issue_file
                if norm_issue_file == "TODO.md":
                    if frontier.step_id == "aw.todo":
                        file_uri = roadmap_todo_uri
                    else:
                        if use_roadmap_todo is None:
                            use_roadmap_todo = not ctx.vfs.exists(plan_u.join("TODO.md")) and ctx.vfs.exists(
                                roadmap_todo_uri
                            )
                        file_uri = roadmap_todo_uri if use_roadmap_todo else _safe_plan_file_uri(plan_u, raw_issue_file)
                else:
                    file_uri = _safe_plan_file_uri(plan_u, raw_issue_file)
                line_no = issue.line if isinstance(issue.line, int) and issue.line >= 1 else 1
                sev: Literal["error", "warning", "info"] = (
                    "warning" if issue.severity == "WARN" else "info" if issue.severity == "INFO" else "error"
                )
                msg = f"{issue.message} — {issue.fix_hint}" if issue.fix_hint else issue.message
                diag_items.append(
                    WorkspaceDiagnosticItem(
                        file_uri=file_uri,
                        message=msg,
                        line=line_no,
                        column=1,
                        severity=sev,
                        code=f"{frontier.instance_id}:{issue.category}",
                    )
                )
            return WorkspaceDiagnosticsResponse(items=tuple(diag_items))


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


def refresh_vscode_plans_snapshot(ctx: TaskContext) -> None:
    """Persist the latest Workflow & Plans snapshot to cache:// for sleeping VS Code zero-wake reads."""
    with ctx.profiler.scope_relative("Aw/VscodeRefreshSnapshot"):
        try:
            resp = build_plans_view_response(ctx)
            doc = {
                "protocol_version": resp.protocol_version,
                "nodes": [_encode_node(n) for n in resp.nodes],
                "empty_message": resp.empty_message,
                "header_card": _encode_header_card(resp.header_card),
            }
            payload = json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
            if ctx.vfs.exists(VSCODE_PLANS_SNAPSHOT_URI):
                try:
                    if ctx.vfs.read_text(VSCODE_PLANS_SNAPSHOT_URI) == payload:
                        return
                except (OSError, UnicodeDecodeError, YscbError):
                    pass
            ctx.vfs.write_text(VSCODE_PLANS_SNAPSHOT_URI, payload)
        except (OSError, UnicodeDecodeError, YscbError) as exc:
            ctx.logger.warning("Failed to refresh VS Code offline plans snapshot: %s", exc)
