"""Backlog & scheduling engine: roadmap, todo, and zero-footprint optional queue."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Annotated, Final, Optional

from core.surface.sdk import (
    Arg,
    ErrorCode,
    HumanRenderable,
    Option,
    SemanticUri,
    TaskContext,
    YscbError,
)
from yscb.agents_workflow.sdk import AwConfig

from .plan_engine import (
    PlanMutateStepsInput,
    PlanNewInput,
    run_plan_add,
    run_plan_new,
)
from .plan_ledger import resolve_plan_selector

_TODO_ID_RE: Final[re.Pattern[str]] = re.compile(r"\*\*TODO-(\d{2,})\*\*")
_TODO_ID_INPUT_RE: Final[re.Pattern[str]] = re.compile(r"^(?:TODO-)?(\d+)$", re.IGNORECASE)
_TODO_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*-\s+\[([ xX])\]\s+\*\*(TODO-\d{2,})\*\*(.*)$")
_QUEUE_ITEM_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(\d+)\.\s+(.*)$")
_RESERVED_ROADMAP_NAMES: Final[frozenset[str]] = frozenset({"todo", "todo.md", "queue", "queue.md"})
_ROADMAP_H1_RE: Final[re.Pattern[str]] = re.compile(r"^#\s+(.+?)\s*$")
_ROADMAP_META_RE: Final[re.Pattern[str]] = re.compile(r"^>\s*(?:\*\*)?([^:*：]+?)(?:\*\*)?[：:]\s*(.+?)\s*$")


@dataclass(frozen=True, slots=True)
class RoadmapListOutput(HumanRenderable):
    """Output for `yscb aw roadmap list`."""

    items: tuple[str, ...]

    def render_text(self) -> str:
        if not self.items:
            return "Roadmap is empty."
        return "Roadmap proposals:\n" + "\n".join(f"  - {it}" for it in self.items)


@dataclass(frozen=True, slots=True)
class RoadmapPromoteInput:
    """Input for `yscb aw roadmap promote <topic> [--slug <slug>] [--plan <selector>]`."""

    topic: Annotated[str, Arg(name="topic", summary="Roadmap topic filename, stem, or unique substring")]
    slug: Annotated[Optional[str], Option(summary="Optional override slug for the promoted plan")] = None
    plan: Annotated[
        Optional[str],
        Option(short="p", summary="Attach roadmap proposal into an existing plan instead of creating a new one"),
    ] = None
    steps: Annotated[tuple[str, ...], Option(short="s", summary="Optional initial workflow steps (default aw.discuss)")] = ()
    model: Annotated[Optional[str], Option(summary="Model name for audit log")] = None


@dataclass(frozen=True, slots=True)
class RoadmapPromoteOutput(HumanRenderable):
    """Output for `yscb aw roadmap promote`."""

    source_file: str
    plan_rel: str
    moved_to: str

    def render_text(self) -> str:
        return f"Promoted roadmap '{self.source_file}' -> plan '{self.plan_rel}' ({self.moved_to})."


@dataclass(frozen=True, slots=True)
class TodoAddInput:
    """Input for `yscb aw todo add <text>`."""

    text: Annotated[str, Arg(name="text", summary="Concise description of the TODO item")]
    tag: Annotated[Optional[str], Option(summary="Optional short category tag")] = None


@dataclass(frozen=True, slots=True)
class TodoAddOutput(HumanRenderable):
    """Output for `yscb aw todo add`."""

    todo_id: str
    file_uri: str

    def render_text(self) -> str:
        return f"Appended {self.todo_id} to {self.file_uri}."


@dataclass(frozen=True, slots=True)
class TodoListInput:
    """Input for `yscb aw todo list`."""

    all_items: Annotated[bool, Option(short="a", summary="Include already completed [x] TODO items")] = False
    tag: Annotated[Optional[str], Option(summary="Filter TODO items by [tag] (case-insensitive)")] = None


@dataclass(frozen=True, slots=True)
class TodoListOutput(HumanRenderable):
    """Output for `yscb aw todo list`."""

    items: tuple[str, ...]

    def render_text(self) -> str:
        if not self.items:
            return "No matching TODO items."
        return "TODO items:\n" + "\n".join(f"  - {it}" for it in self.items)


@dataclass(frozen=True, slots=True)
class TodoPromoteInput:
    """Input for `yscb aw todo promote <ids...> [--slug <slug>]`."""

    todo_ids: Annotated[tuple[str, ...], Arg(name="todo_id", summary="One or more TODO-XX identifiers")]
    slug: Annotated[Optional[str], Option(summary="Create a new plan with this slug; omit to append to active plan")] = None
    plan: Annotated[Optional[str], Option(short="p", summary="Target plan selector when omitting --slug")] = None
    model: Annotated[Optional[str], Option(summary="Model name for audit log")] = None


@dataclass(frozen=True, slots=True)
class TodoPromoteOutput(HumanRenderable):
    """Output for `yscb aw todo promote`."""

    plan_rel: str
    created_new: bool
    added_steps: tuple[str, ...]

    def render_text(self) -> str:
        verb = "Created plan" if self.created_new else "Appended to plan"
        return f"{verb} '{self.plan_rel}' with steps: {', '.join(self.added_steps)}."


@dataclass(frozen=True, slots=True)
class QueueAddInput:
    """Input for `yscb aw queue add <entry>` (always appends to tail)."""

    entry: Annotated[str, Arg(name="entry", summary="Task description or plan reference")]


@dataclass(frozen=True, slots=True)
class QueueItemInput:
    """Input for `yscb aw queue insert <entry> [--index N]`."""

    entry: Annotated[str, Arg(name="entry", summary="Task description or plan reference")]
    index: Annotated[Optional[int], Option(summary="1-based position for insert (defaults to 1)")] = None


@dataclass(frozen=True, slots=True)
class QueueRemoveInput:
    """Input for `yscb aw queue remove <index>`."""

    index: Annotated[int, Arg(name="index", summary="1-based index of the item to remove")]


@dataclass(frozen=True, slots=True)
class QueueStateOutput(HumanRenderable):
    """Output for all `yscb aw queue` operations."""

    action: str
    popped: Optional[str]
    items: tuple[str, ...]

    def render_text(self) -> str:
        lines: list[str] = []
        if self.popped is not None:
            lines.append(f"Popped: {self.popped}")
        if not self.items:
            lines.append("Queue is empty (no QUEUE.md file on disk).")
        else:
            lines.append(f"Queue ({len(self.items)} item(s)):")
            for idx, it in enumerate(self.items, start=1):
                lines.append(f"  {idx}. {it}")
        return "\n".join(lines)


def _clean_slug(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw.strip()).strip("_")
    if not cleaned:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid slug {raw!r}.")
    return cleaned


def _parse_roadmap_summary(text: str) -> tuple[str, str, str]:
    """Extract (title, status, created_date) metadata from a roadmap proposal Markdown file."""
    title = ""
    topic_meta = ""
    doc_status = ""
    created_date = ""
    for raw_ln in text.splitlines()[:40]:
        stripped = raw_ln.strip()
        if not title:
            mh = _ROADMAP_H1_RE.match(stripped)
            if mh is not None:
                title = mh.group(1).strip()
                continue
        mm = _ROADMAP_META_RE.match(stripped)
        if mm is None:
            continue
        k = mm.group(1).strip()
        v = mm.group(2).strip()
        if "提案主題" in k and v and not v.startswith("["):
            topic_meta = v
        elif "狀態" in k:
            doc_status = v
        elif "建立日期" in k:
            created_date = v
    effective_title = topic_meta or title
    return (effective_title, doc_status, created_date)


def _normalize_todo_id(raw_id: str) -> str:
    """Normalize '1' / 'TODO-1' / '[TODO-01]' into canonical 'TODO-01'."""
    cleaned = raw_id.strip().strip("[]").strip().upper()
    m = _TODO_ID_INPUT_RE.match(cleaned)
    if m is not None:
        return f"TODO-{int(m.group(1)):02d}"
    if not cleaned.startswith("TODO-"):
        return f"TODO-{cleaned}"
    return cleaned


def run_roadmap_list(ctx: TaskContext, *, status: Optional[str] = None) -> RoadmapListOutput:
    """List roadmap proposals under workflow.roadmap:// with parsed title/status/date summary."""
    aw_cfg = ctx.load_config(AwConfig)
    rm_dir = aw_cfg.paths.roadmap
    if not ctx.vfs.exists(rm_dir):
        return RoadmapListOutput(items=())
    status_filter = status.strip().lower() if status and status.strip() else None
    items: list[str] = []
    for ent in sorted(ctx.vfs.iter_entries(rm_dir, recursive=False), key=lambda u: u.name):
        st = ctx.vfs.stat(ent)
        if not (st.exists and not st.is_dir and ent.name.endswith(".md")):
            continue
        if ent.name.lower() in ("todo.md", "queue.md"):
            continue
        title, doc_status, created_date = _parse_roadmap_summary(ctx.vfs.read_text(ent))
        if status_filter is not None:
            if not doc_status or status_filter not in doc_status.lower():
                continue
        meta_parts = [p for p in (doc_status, created_date) if p]
        meta_tail = f" [{' | '.join(meta_parts)}]" if meta_parts else ""
        title_part = f" — {title}" if title else ""
        items.append(f"{ent.name}{title_part}{meta_tail}")
    return RoadmapListOutput(items=tuple(items))


def _resolve_roadmap_proposal(ctx: TaskContext, rm_dir: SemanticUri, raw_topic: str) -> SemanticUri:
    """Resolve roadmap proposal by exact filename/stem or unique case-insensitive substring."""
    if not ctx.vfs.exists(rm_dir):
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Roadmap directory '{rm_dir}' does not exist.",
            remediation="Create a proposal under plans/roadmap/ first.",
        )
    candidates: list[SemanticUri] = []
    for ent in sorted(ctx.vfs.iter_entries(rm_dir, recursive=False), key=lambda u: u.name):
        st = ctx.vfs.stat(ent)
        if st.exists and not st.is_dir and ent.name.endswith(".md") and ent.name.lower() not in ("todo.md", "queue.md"):
            candidates.append(ent)

    exact_fname = raw_topic if raw_topic.endswith(".md") else f"{raw_topic}.md"
    for cand in candidates:
        if cand.name == exact_fname:
            return cand
    low_exact = exact_fname.lower()
    for cand in candidates:
        if cand.name.lower() == low_exact:
            return cand

    q_low = raw_topic.lower()
    fuzzy = [cand for cand in candidates if q_low in cand.name.lower()]
    if len(fuzzy) == 1:
        return fuzzy[0]
    if len(fuzzy) > 1:
        matched = ", ".join(c.name for c in fuzzy)
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Ambiguous roadmap topic '{raw_topic}'; matches: {matched}.",
            remediation="Provide a more specific proposal filename or stem.",
        )
    raise YscbError(
        ErrorCode.BUSINESS_FAILURE,
        f"Roadmap proposal '{raw_topic}' not found under '{rm_dir}'.",
        remediation="Run 'yscb aw roadmap list' to view available proposals.",
    )


def run_roadmap_promote(ctx: TaskContext, req: RoadmapPromoteInput) -> RoadmapPromoteOutput:
    """Promote a roadmap proposal into a new plan or attach to an existing plan via --plan."""
    raw_t = req.topic.strip()
    if not raw_t:
        raise YscbError(ErrorCode.CONFIG_INVALID, "Roadmap topic cannot be empty.")
    if raw_t.lower() in _RESERVED_ROADMAP_NAMES:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"'{raw_t}' is a reserved backlog file and cannot be promoted as a roadmap proposal.",
            remediation="Use 'yscb aw todo promote <TODO-XX>' for TODO items or select a proposal from 'yscb aw roadmap list'.",
        )
    aw_cfg = ctx.load_config(AwConfig)
    rm_dir = aw_cfg.paths.roadmap
    src_u = _resolve_roadmap_proposal(ctx, rm_dir, raw_t)
    fname = src_u.name

    if req.plan and req.plan.strip():
        plan_rel, plan_u = resolve_plan_selector(ctx, aw_cfg, req.plan.strip())
        dst_u = plan_u.join("roadmap.md")
        if ctx.vfs.exists(dst_u):
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Plan '{plan_rel}' already contains a 'roadmap.md'.",
                remediation="Remove or merge the existing roadmap.md before attaching another proposal.",
            )
        ctx.vfs.move(src_u, dst_u)
        return RoadmapPromoteOutput(source_file=fname, plan_rel=plan_rel, moved_to=str(dst_u))

    slug = _clean_slug(req.slug or fname[:-3])
    init_steps = req.steps if req.steps else ("aw.discuss",)
    created = run_plan_new(
        ctx,
        PlanNewInput(slug=slug, steps=init_steps, parent=None, no_active=False, model=req.model),
    )
    dst_u = aw_cfg.paths.plans.join(created.plan_rel).join("roadmap.md")
    ctx.vfs.move(src_u, dst_u)
    return RoadmapPromoteOutput(source_file=fname, plan_rel=created.plan_rel, moved_to=str(dst_u))


def run_todo_add(ctx: TaskContext, req: TodoAddInput) -> TodoAddOutput:
    """Blind-append a monotonically numbered TODO-XX item to workflow.roadmap://TODO.md."""
    text = req.text.strip()
    if not text:
        raise YscbError(ErrorCode.CONFIG_INVALID, "TODO item description cannot be empty.")
    aw_cfg = ctx.load_config(AwConfig)
    todo_u = aw_cfg.paths.roadmap.join("TODO.md")
    if ctx.vfs.exists(todo_u):
        existing = ctx.vfs.read_text(todo_u)
    else:
        existing = "# 待辦與微觀技術債清單 (TODO Backlog)\n\n"
    max_id = 0
    for m in _TODO_ID_RE.finditer(existing):
        max_id = max(max_id, int(m.group(1)))
    next_id = f"TODO-{max_id + 1:02d}"
    tag_part = f" `[{req.tag.strip()}]`" if req.tag and req.tag.strip() else ""
    line = f"- [ ] **{next_id}**{tag_part} {text}\n"
    sep = "" if (not existing or existing.endswith("\n")) else "\n"
    ctx.vfs.write_text(todo_u, existing + sep + line)
    return TodoAddOutput(todo_id=next_id, file_uri=str(todo_u))


def run_todo_list(ctx: TaskContext, req: TodoListInput) -> TodoListOutput:
    """List open (or all) TODO-XX items from workflow.roadmap://TODO.md with optional --tag filter."""
    aw_cfg = ctx.load_config(AwConfig)
    todo_u = aw_cfg.paths.roadmap.join("TODO.md")
    if not ctx.vfs.exists(todo_u):
        return TodoListOutput(items=())
    tag_filter = f"[{req.tag.strip().strip('[]').lower()}]" if req.tag and req.tag.strip() else None
    items: list[str] = []
    for raw_ln in ctx.vfs.read_text(todo_u).splitlines():
        m = _TODO_LINE_RE.match(raw_ln)
        if m is None:
            continue
        is_done = m.group(1).lower() == "x"
        if is_done and not req.all_items:
            continue
        rest = m.group(3)
        if tag_filter is not None and tag_filter not in rest.lower():
            continue
        mark = "[x]" if is_done else "[ ]"
        items.append(f"{mark} {m.group(2)}{rest}")
    return TodoListOutput(items=tuple(items))


def run_todo_promote(ctx: TaskContext, req: TodoPromoteInput) -> TodoPromoteOutput:
    """Promote TODO-XX item(s): normalize IDs, deduplicate, reject [x] items, create new or append to active plan."""
    if not req.todo_ids:
        raise YscbError(ErrorCode.CONFIG_INVALID, "At least one TODO-XX identifier is required.")
    aw_cfg = ctx.load_config(AwConfig)
    todo_u = aw_cfg.paths.roadmap.join("TODO.md")
    if not ctx.vfs.exists(todo_u):
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Cannot promote TODO: '{todo_u}' does not exist.")
    content = ctx.vfs.read_text(todo_u)
    todo_states: dict[str, bool] = {}
    for raw_ln in content.splitlines():
        m = _TODO_LINE_RE.match(raw_ln)
        if m is not None:
            todo_states[m.group(2).upper()] = m.group(1).lower() == "x"

    norm_ids: list[str] = []
    seen: set[str] = set()
    for raw_id in req.todo_ids:
        tid = _normalize_todo_id(raw_id)
        if tid in seen:
            continue
        if tid not in todo_states:
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"TODO item '{tid}' not found in '{todo_u}'.")
        if todo_states[tid]:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"TODO item '{tid}' is already completed [x] in '{todo_u}' and cannot be promoted.",
                remediation="Select open '[ ]' TODO items from 'yscb aw todo list'.",
            )
        seen.add(tid)
        norm_ids.append(tid)

    todo_steps = tuple(f"aw.todo@{tid}" for tid in norm_ids)
    if req.slug and req.slug.strip():
        created = run_plan_new(
            ctx,
            PlanNewInput(
                slug=_clean_slug(req.slug),
                steps=("aw.discuss", *todo_steps),
                parent=None,
                no_active=False,
                model=req.model,
            ),
        )
        return TodoPromoteOutput(plan_rel=created.plan_rel, created_new=True, added_steps=created.added_or_changed)
    mut = run_plan_add(
        ctx,
        PlanMutateStepsInput(nodes=todo_steps, plan=req.plan, model=req.model),
    )
    return TodoPromoteOutput(plan_rel=mut.plan_rel, created_new=False, added_steps=mut.added_or_changed)


def _read_queue_items(ctx: TaskContext, q_uri: SemanticUri) -> list[str]:
    if not ctx.vfs.exists(q_uri):
        return []
    out: list[str] = []
    for raw_ln in ctx.vfs.read_text(q_uri).splitlines():
        m = _QUEUE_ITEM_RE.match(raw_ln)
        if m is not None and m.group(2).strip():
            out.append(m.group(2).strip())
    return out


def _write_queue_items(ctx: TaskContext, q_uri: SemanticUri, items: list[str]) -> None:
    if not items:
        if ctx.vfs.exists(q_uri):
            ctx.vfs.delete(q_uri, recursive=False)
        return
    lines = ["# 任務排程佇列 (Task Queue)", ""]
    for idx, it in enumerate(items, start=1):
        lines.append(f"{idx}. {it}")
    ctx.vfs.write_text(q_uri, "\n".join(lines) + "\n")


def run_queue_list(ctx: TaskContext) -> QueueStateOutput:
    """List current queued items without creating QUEUE.md when empty."""
    q_uri = ctx.load_config(AwConfig).paths.roadmap.join("QUEUE.md")
    return QueueStateOutput(action="list", popped=None, items=tuple(_read_queue_items(ctx, q_uri)))


def run_queue_add(ctx: TaskContext, req: QueueAddInput) -> QueueStateOutput:
    """Append an item to the tail of QUEUE.md."""
    entry = req.entry.strip()
    if not entry:
        raise YscbError(ErrorCode.CONFIG_INVALID, "Queue entry cannot be empty.")
    q_uri = ctx.load_config(AwConfig).paths.roadmap.join("QUEUE.md")
    items = _read_queue_items(ctx, q_uri)
    items.append(entry)
    _write_queue_items(ctx, q_uri, items)
    return QueueStateOutput(action="add", popped=None, items=tuple(items))


def run_queue_insert(ctx: TaskContext, req: QueueItemInput) -> QueueStateOutput:
    """Insert an item at 1-based position (defaults to head) of QUEUE.md."""
    entry = req.entry.strip()
    if not entry:
        raise YscbError(ErrorCode.CONFIG_INVALID, "Queue entry cannot be empty.")
    if req.index is not None and req.index < 1:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Queue insert index must be >= 1 (1-based), got {req.index}.")
    q_uri = ctx.load_config(AwConfig).paths.roadmap.join("QUEUE.md")
    items = _read_queue_items(ctx, q_uri)
    pos = min(len(items), (req.index - 1) if req.index is not None else 0)
    items.insert(pos, entry)
    _write_queue_items(ctx, q_uri, items)
    return QueueStateOutput(action="insert", popped=None, items=tuple(items))


def run_queue_pop(ctx: TaskContext) -> QueueStateOutput:
    """Pop the head item of QUEUE.md and delete QUEUE.md automatically when empty."""
    q_uri = ctx.load_config(AwConfig).paths.roadmap.join("QUEUE.md")
    items = _read_queue_items(ctx, q_uri)
    if not items:
        return QueueStateOutput(action="pop", popped=None, items=())
    head = items.pop(0)
    _write_queue_items(ctx, q_uri, items)
    return QueueStateOutput(action="pop", popped=head, items=tuple(items))


def run_queue_remove(ctx: TaskContext, req: QueueRemoveInput) -> QueueStateOutput:
    """Remove an item by 1-based index and delete QUEUE.md automatically when empty."""
    q_uri = ctx.load_config(AwConfig).paths.roadmap.join("QUEUE.md")
    items = _read_queue_items(ctx, q_uri)
    if req.index < 1 or req.index > len(items):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Queue index {req.index} out of range (1..{len(items)}).")
    removed = items.pop(req.index - 1)
    _write_queue_items(ctx, q_uri, items)
    return QueueStateOutput(action="remove", popped=removed, items=tuple(items))
