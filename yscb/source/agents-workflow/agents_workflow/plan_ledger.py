"""Axiom-0 plan.md ledger parser/renderer, single-frontier normalizer, state classifier, and local focus cache."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
from typing import Final, Literal, Optional

from core.surface.sdk import ErrorCode, SemanticUri, TaskContext, YscbError
from yscb.agents_workflow.sdk import AwConfig, LedgerStepSnapshot

from .workflow_dag import parse_step_instance_id

PLAN_LEDGER_FILENAME: Final[str] = "plan.md"
ACTIVE_PLAN_CACHE_URI: Final[SemanticUri] = SemanticUri("cache", "agents-workflow/active_plan.json")
PlanState = Literal["ACTIVE", "PAUSED", "IDLE", "CLOSED"]

_STEP_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*-\s+\[([ /xX-])\]\s+`([^`]+)`(?:\s*(?:—|--|-)\s*(.*))?$"
)
_MD_LINK_RE: Final[re.Pattern[str]] = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
_META_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^>\s*\*\*([^*]+)\*\*[：:]\s*(.+?)\s*$")
_UNESCAPED_PIPE_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\\)\|")


def _sanitize_single_line(text: str) -> str:
    """Collapse CR/LF into single spaces so rendered ledger lines never corrupt Markdown structure."""
    return re.sub(r"[\r\n]+", " ", text).strip()


def _escape_table_cell(text: str) -> str:
    """Sanitize line breaks and escape Markdown pipe delimiters inside changelog audit table cells."""
    return _sanitize_single_line(text).replace("|", r"\|")


def _unescape_table_cell(text: str) -> str:
    """Unescape escaped pipe delimiters when parsing changelog audit table cells."""
    return text.replace(r"\|", "|").strip()


def _parse_audit_row(stripped: str) -> Optional[tuple[str, str, str, str]]:
    """Parse a 4-column Markdown audit table row supporting escaped '\\|' inside cell values."""
    if not (stripped.startswith("|") and stripped.endswith("|")):
        return None
    parts = _UNESCAPED_PIPE_RE.split(stripped[1:-1])
    if len(parts) != 4:
        return None
    c1, c2, c3, c4 = (_unescape_table_cell(p) for p in parts)
    if not c1 or c1.startswith(":---") or c1.startswith("---") or c1 == "日期時間":
        return None
    return (c1, c2, c3, c4)

_STATE_TO_CHAR: Final[dict[Literal["pending", "active", "passed", "skipped"], str]] = {
    "pending": " ",
    "active": "/",
    "passed": "x",
    "skipped": "-",
}
_CHAR_TO_STATE: Final[dict[str, Literal["pending", "active", "passed", "skipped"]]] = {
    " ": "pending",
    "/": "active",
    "x": "passed",
    "X": "passed",
    "-": "skipped",
}


@dataclass(frozen=True, slots=True)
class AuditLogEntry:
    """Single immutable audit row in plan.md §2 Changelog."""

    timestamp: str
    action: str
    model: str
    summary: str


@dataclass(frozen=True, slots=True)
class ParsedPlanLedger:
    """Structured representation of a plan's plan.md ledger."""

    plan_name: str
    created_at: str
    parent_plan: Optional[str]
    steps: tuple[LedgerStepSnapshot, ...]
    audit_log: tuple[AuditLogEntry, ...]


def utc_now_label() -> str:
    """Return current UTC timestamp formatted as YYYY-MM-DD HH:MM."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")


def utc_now_slug_prefix() -> str:
    """Return current UTC timestamp slug prefix YYYY_MM_DD_HHMM."""
    return datetime.now(timezone.utc).strftime("%Y_%m_%d_%H%M")


def classify_plan_state(
    steps: Sequence[LedgerStepSnapshot],
    *,
    paused: bool = False,
) -> PlanState:
    """Classify normalized ledger steps into ACTIVE, PAUSED, IDLE, or CLOSED."""
    if any(st.state == "active" for st in steps):
        return "PAUSED" if paused else "ACTIVE"
    if steps and steps[-1].step_id == "aw.close" and steps[-1].state == "passed":
        return "CLOSED"
    return "IDLE"


def _strip_rel_prefix(path_str: str) -> str:
    clean = path_str.strip()
    return clean[2:] if clean.startswith("./") else clean


def _format_ledger_file_link(rel_path: str) -> str:
    clean = _strip_rel_prefix(rel_path)
    label = clean[: -len(PLAN_LEDGER_FILENAME)] if clean.endswith(f"/{PLAN_LEDGER_FILENAME}") else clean
    return f"[{label}](./{clean})"


def parse_plan_ledger(text: str, *, fallback_name: str = "") -> ParsedPlanLedger:
    """Parse plan.md envelope metadata, §1 Timeline steps, and §2 Changelog table."""
    plan_name = fallback_name
    created_at = ""
    parent_plan: Optional[str] = None
    steps: list[LedgerStepSnapshot] = []
    audit: list[AuditLogEntry] = []

    section = 0
    in_fence = False
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if stripped.startswith("## 1."):
            section = 1
            continue
        if stripped.startswith("## 2."):
            section = 2
            continue
        if section == 0:
            mm = _META_LINE_RE.match(stripped)
            if mm is not None:
                k = mm.group(1).strip()
                v = mm.group(2).strip().strip("`")
                if "計畫名稱" in k or "功能名稱" in k:
                    plan_name = v
                elif "建立日期" in k:
                    created_at = v
                elif "所屬主計畫" in k and v and v != "無":
                    parent_plan = v
        elif section == 1:
            ms = _STEP_LINE_RE.match(raw_line)
            if ms is None:
                continue
            ch = ms.group(1)
            inst_id = ms.group(2).strip()
            rest = (ms.group(3) or "").strip()
            files = tuple(_strip_rel_prefix(m) for m in _MD_LINK_RE.findall(rest) if _strip_rel_prefix(m))
            step_id, param, instance_key = parse_step_instance_id(inst_id)
            steps.append(
                LedgerStepSnapshot(
                    instance_id=inst_id,
                    step_id=step_id,
                    param=param,
                    instance_key=instance_key,
                    state=_CHAR_TO_STATE.get(ch, "pending"),
                    summary="",
                    files=files,
                )
            )
        elif section == 2:
            parsed_row = _parse_audit_row(stripped)
            if parsed_row is None:
                continue
            audit.append(AuditLogEntry(*parsed_row))

    return ParsedPlanLedger(
        plan_name=plan_name,
        created_at=created_at or utc_now_label(),
        parent_plan=parent_plan,
        steps=tuple(steps),
        audit_log=tuple(audit),
    )


def is_consumed_on_resume_step(
    step: LedgerStepSnapshot,
    on_resume_steps: Optional[frozenset[str]] = None,
) -> bool:
    """Return True if a passed step was already consumed by on_resume (burned after reading, files=())."""
    if step.state != "passed" or step.files:
        return False
    if step.step_id == "aw.handoff":
        return True
    return on_resume_steps is not None and step.step_id in on_resume_steps


def normalize_single_frontier(
    steps: Sequence[LedgerStepSnapshot],
    *,
    on_resume_steps: Optional[frozenset[str]] = None,
) -> tuple[LedgerStepSnapshot, ...]:
    """Enforce single active frontier invariant while preserving skipped and already-consumed on_resume steps."""
    out: list[LedgerStepSnapshot] = []
    frontier_set = False
    for st in steps:
        if not frontier_set:
            if st.state in ("passed", "skipped"):
                out.append(st)
            else:
                frontier_set = True
                out.append(
                    LedgerStepSnapshot(
                        st.instance_id, st.step_id, st.param, st.instance_key, "active", st.summary, st.files
                    )
                )
        else:
            next_state: Literal["pending", "passed", "skipped"]
            if st.state == "skipped":
                next_state = "skipped"
            elif is_consumed_on_resume_step(st, on_resume_steps):
                next_state = "passed"
            else:
                next_state = "pending"
            out.append(
                LedgerStepSnapshot(
                    st.instance_id, st.step_id, st.param, st.instance_key, next_state, st.summary, st.files
                )
            )
    return tuple(out)


def render_plan_ledger(ledger: ParsedPlanLedger) -> str:
    """Render structured plan ledger back to canonical Axiom-0 plan.md Markdown."""
    lines = [
        "# 計畫狀態與變更帳本 (Plan Ledger)",
        "",
        f"> **計畫名稱**：`{_sanitize_single_line(ledger.plan_name)}`",
        f"> **建立日期**：{_sanitize_single_line(ledger.created_at)}",
    ]
    if ledger.parent_plan:
        lines.append(f"> **所屬主計畫**：`{_sanitize_single_line(ledger.parent_plan)}`")
    lines.extend(["", "## 1. Timeline", ""])
    for st in ledger.steps:
        ch = _STATE_TO_CHAR[st.state]
        if st.files:
            links_part = ", ".join(_format_ledger_file_link(fn) for fn in st.files)
            lines.append(f"- [{ch}] `{st.instance_id}` — {links_part}")
        else:
            lines.append(f"- [{ch}] `{st.instance_id}`")
    lines.extend(
        [
            "",
            "## 2. Changelog",
            "",
            "| 日期時間 | 事件 | 模型 | 摘要 |",
            "| :--- | :--- | :--- | :--- |",
        ]
    )
    for row in ledger.audit_log:
        lines.append(
            f"| {_escape_table_cell(row.timestamp)} | {_escape_table_cell(row.action)} "
            f"| {_escape_table_cell(row.model)} | {_escape_table_cell(row.summary)} |"
        )
    return "\n".join(lines) + "\n"


def read_active_plan_rel(ctx: TaskContext) -> Optional[str]:
    """Read local focus pointer from cache://agents-workflow/active_plan.json (None if unset)."""
    if not ctx.vfs.exists(ACTIVE_PLAN_CACHE_URI):
        return None
    try:
        raw = json.loads(ctx.vfs.read_text(ACTIVE_PLAN_CACHE_URI))
    except (ValueError, YscbError):
        return None
    if not isinstance(raw, dict):
        return None
    val = raw.get("active_plan")
    return str(val).strip("/") if type(val) is str and val.strip("/") else None


def write_active_plan_rel(ctx: TaskContext, plan_rel: Optional[str]) -> None:
    """Persist or clear local active plan pointer inside cache:// (excluded from Git)."""
    clean = plan_rel.strip("/") if plan_rel else None
    ctx.vfs.write_json(ACTIVE_PLAN_CACHE_URI, {"active_plan": clean})


def list_active_plan_dirs(ctx: TaskContext, aw_cfg: AwConfig) -> list[tuple[str, SemanticUri, list[tuple[str, SemanticUri]]]]:
    """Scan plans root for Axiom-0 top-level plans (dir + plan.md) and their dynamic sub_XX children."""
    plans_root = aw_cfg.paths.plans
    if not ctx.vfs.exists(plans_root):
        return []
    archived_str = str(aw_cfg.paths.archived).rstrip("/")
    roadmap_str = str(aw_cfg.paths.roadmap).rstrip("/")
    results: list[tuple[str, SemanticUri, list[tuple[str, SemanticUri]]]] = []

    for ent in sorted(ctx.vfs.iter_entries(plans_root, recursive=False), key=lambda u: u.name):
        st = ctx.vfs.stat(ent)
        if not st.exists or not st.is_dir:
            continue
        ent_s = str(ent).rstrip("/")
        if ent_s in (archived_str, roadmap_str) or ent.name in ("archived", "roadmap"):
            continue
        if not ctx.vfs.exists(ent.join(PLAN_LEDGER_FILENAME)):
            continue
        subs: list[tuple[str, SemanticUri]] = []
        for sub_ent in sorted(ctx.vfs.iter_entries(ent, recursive=False), key=lambda u: u.name):
            sub_st = ctx.vfs.stat(sub_ent)
            if sub_st.exists and sub_st.is_dir and ctx.vfs.exists(sub_ent.join(PLAN_LEDGER_FILENAME)):
                subs.append((f"{ent.name}/{sub_ent.name}", sub_ent))
        results.append((ent.name, ent, subs))
    return results


def resolve_plan_selector(
    ctx: TaskContext,
    aw_cfg: AwConfig,
    selector: Optional[str],
    *,
    top_level_only: bool = False,
) -> tuple[str, SemanticUri]:
    """Resolve explicit `-p` selector or local active_plan.json (never guesses when unset)."""
    all_plans = list_active_plan_dirs(ctx, aw_cfg)
    flat_candidates: list[tuple[str, SemanticUri, bool]] = []
    for top_rel, top_u, subs in all_plans:
        flat_candidates.append((top_rel, top_u, True))
        if not top_level_only:
            for sub_rel, sub_u in subs:
                flat_candidates.append((sub_rel, sub_u, False))

    target = selector.strip("/") if selector else read_active_plan_rel(ctx)
    if not target:
        open_top: list[tuple[str, SemanticUri]] = []
        for rel, u, is_top in flat_candidates:
            if not is_top:
                continue
            cl_u = u.join(PLAN_LEDGER_FILENAME)
            if ctx.vfs.exists(cl_u):
                try:
                    ld = parse_plan_ledger(ctx.vfs.read_text(cl_u), fallback_name=rel)
                    if classify_plan_state(ld.steps) != "CLOSED":
                        open_top.append((rel, u))
                except (ValueError, YscbError):
                    open_top.append((rel, u))
        if len(open_top) == 1:
            sole_rel, sole_u = open_top[0]
            has_subs = any(not is_top and r.startswith(f"{sole_rel}/") for r, _u, is_top in flat_candidates)
            if top_level_only or not has_subs:
                return (sole_rel, sole_u)
        avail = ", ".join(rel for rel, _u, _top in flat_candidates) or "(none)"
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            "No active plan selected (active_plan is 'none').",
            remediation=f"Run 'yscb aw plan set-active <plan>' or pass '-p <plan>'. Available: {avail}",
        )

    for rel, u, _top in flat_candidates:
        if rel == target:
            return (rel, u)

    matches = [(rel, u) for rel, u, _top in flat_candidates if target in rel]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        matched_names = ", ".join(r for r, _u in matches)
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Ambiguous plan selector '{target}'; matches: {matched_names}.",
            remediation="Provide a more specific plan directory name.",
        )
    if top_level_only:
        for _top_rel, _top_u, subs in all_plans:
            if any(target in s_rel for s_rel, _su in subs):
                raise YscbError(
                    ErrorCode.BUSINESS_FAILURE,
                    f"Target '{target}' refers to a sub-plan; this operation requires a top-level plan.",
                )
    raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Plan not found: '{target}'.")
