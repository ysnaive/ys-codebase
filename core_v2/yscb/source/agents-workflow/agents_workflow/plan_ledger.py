"""Axiom-0 changelog.md ledger parser/renderer, single-frontier normalizer, and local focus cache."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import re
from typing import Final, Literal, Optional

from core.surface.sdk import ErrorCode, SemanticUri, TaskContext, YscbError
from yscb.agents_workflow.sdk import AwConfig, LedgerStepSnapshot

ACTIVE_PLAN_CACHE_URI: Final[SemanticUri] = SemanticUri("cache", "agents-workflow/active_plan.json")

_STEP_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*-\s+\[([ /xX-])\]\s+`([^`]+)`(?:\s*(?:—|--|-)\s*(.*))?$"
)
_FILES_TAIL_RE: Final[re.Pattern[str]] = re.compile(r"\s*\(((?:`[^`]+`(?:\s*,\s*`[^`]+`)*))\)\s*$")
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
    """Single immutable audit row in changelog.md §2."""

    timestamp: str
    action: str
    model: str
    summary: str


@dataclass(frozen=True, slots=True)
class ParsedChangelog:
    """Structured representation of a plan's changelog.md."""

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


def parse_changelog_ledger(text: str, *, fallback_name: str = "") -> ParsedChangelog:
    """Parse changelog.md envelope metadata, §1 steps, and §2 audit table."""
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
            files: tuple[str, ...] = ()
            mf = _FILES_TAIL_RE.search(rest)
            if mf is not None:
                files = tuple(re.findall(r"`([^`]+)`", mf.group(1)))
                rest = rest[: mf.start()].strip()
            if "@" in inst_id:
                act_id, param = inst_id.split("@", 1)
            else:
                act_id, param = inst_id, None
            steps.append(
                LedgerStepSnapshot(
                    instance_id=inst_id,
                    action_id=act_id,
                    param=param,
                    state=_CHAR_TO_STATE.get(ch, "pending"),
                    summary=rest,
                    files=files,
                )
            )
        elif section == 2:
            parsed_row = _parse_audit_row(stripped)
            if parsed_row is None:
                continue
            audit.append(AuditLogEntry(*parsed_row))

    return ParsedChangelog(
        plan_name=plan_name,
        created_at=created_at or utc_now_label(),
        parent_plan=parent_plan,
        steps=tuple(steps),
        audit_log=tuple(audit),
    )


def is_consumed_on_resume_step(
    step: LedgerStepSnapshot,
    on_resume_actions: Optional[frozenset[str]] = None,
) -> bool:
    """Return True if a passed step was already consumed by on_resume (burned after reading, files=())."""
    if step.state != "passed" or step.files:
        return False
    if step.action_id == "aw.handoff":
        return True
    return on_resume_actions is not None and step.action_id in on_resume_actions


def normalize_single_frontier(
    steps: Sequence[LedgerStepSnapshot],
    *,
    on_resume_actions: Optional[frozenset[str]] = None,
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
                    LedgerStepSnapshot(st.instance_id, st.action_id, st.param, "active", st.summary, st.files)
                )
        else:
            next_state: Literal["pending", "passed", "skipped"]
            if st.state == "skipped":
                next_state = "skipped"
            elif is_consumed_on_resume_step(st, on_resume_actions):
                next_state = "passed"
            else:
                next_state = "pending"
            out.append(
                LedgerStepSnapshot(st.instance_id, st.action_id, st.param, next_state, st.summary, st.files)
            )
    return tuple(out)


def render_changelog_ledger(ledger: ParsedChangelog) -> str:
    """Render structured changelog back to canonical Axiom-0 Markdown."""
    lines = [
        "# 計畫狀態與變更帳本 (Plan Changelog)",
        "",
        f"> **計畫名稱**：`{_sanitize_single_line(ledger.plan_name)}`",
        f"> **建立日期**：{_sanitize_single_line(ledger.created_at)}",
    ]
    if ledger.parent_plan:
        lines.append(f"> **所屬主計畫**：`{_sanitize_single_line(ledger.parent_plan)}`")
    lines.extend(["", "## 1. 工作流步階清單 (Workflow Steps)", ""])
    for st in ledger.steps:
        ch = _STATE_TO_CHAR[st.state]
        clean_sum = _sanitize_single_line(st.summary)
        tail = f" — {clean_sum}" if clean_sum else ""
        files_part = ""
        if st.files:
            joined_f = ", ".join(f"`{fn}`" for fn in st.files)
            files_part = f" ({joined_f})"
        lines.append(f"- [{ch}] `{st.instance_id}`{tail}{files_part}")
    lines.extend(
        [
            "",
            "## 2. 變更與過站紀錄 (Audit Log)",
            "",
            "| 日期時間 | 動作 / 步階 | 模型 | 摘要 |",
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
    """Scan plans root for Axiom-0 top-level plans (dir + changelog.md) and their dynamic sub_XX children."""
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
        if not ctx.vfs.exists(ent.join("changelog.md")):
            continue
        subs: list[tuple[str, SemanticUri]] = []
        for sub_ent in sorted(ctx.vfs.iter_entries(ent, recursive=False), key=lambda u: u.name):
            sub_st = ctx.vfs.stat(sub_ent)
            if sub_st.exists and sub_st.is_dir and ctx.vfs.exists(sub_ent.join("changelog.md")):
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
