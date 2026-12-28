"""Eleven pure-SDK read-only plan gate implementations for agents-workflow-coding 2.0."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Final, Optional

from core.surface.sdk import SemanticUri, TaskContext, YscbError

from ._prof import prof_scope
from yscb.agents_workflow_coding.sdk import AwCodingConfig
from yscb.agents_workflow.sdk import (
    AW_VERIFY_MARKDOWN_REF,
    PlanGateIssue,
    PlanGateRequest,
    PlanGateResult,
    PlanPrepareRequest,
    PlanPrepareResult,
    VerifyMarkdownInput,
    VerifyMarkdownOutput,
    extract_active_requirement_ids,
)

_AUTO_CARRIER_RE: Final[re.Pattern[str]] = re.compile(r"^P(\d{2})-(\d{2})_auto\.md$")
_TEST_CASE_ID_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:FT|ET|RT)-\d{2,}\b")
_UNESCAPED_PIPE_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\\)\|")
_TABLE_SEP_CELL_RE: Final[re.Pattern[str]] = re.compile(r"^:?-{2,}:?$")
_SEC2_BAD_STATUS_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_-])(?:pending|failed|fail|error)(?![A-Za-z0-9_-]|::)",
    re.IGNORECASE,
)
_PYTHON_W_FLAG_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|\s)-W\s*(?:error|default|ignore|always|module|once)(?::[^\s,`\"']*)*",
    re.IGNORECASE,
)
_H2_SEC0_RE: Final[re.Pattern[str]] = re.compile(r"^##\s+0(?:\.|\s|$)")
_H2_SEC1_RE: Final[re.Pattern[str]] = re.compile(r"^##\s+1(?:\.|\s|$)")
_H2_SEC2_RE: Final[re.Pattern[str]] = re.compile(r"^##\s+2(?:\.|\s|$)")
_PERF_STATUS_COL_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:執行狀態|狀態|結果|status|result|verdict)",
    re.IGNORECASE,
)
_FENCE_OPEN_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]*(`{3,}|~{3,})([^\n]*)$")
_SEC2_PASS_STATUS_RE: Final[re.Pattern[str]] = re.compile(r"(?:\b(?:passed|pass|ok)\b|通過)", re.IGNORECASE)
_CHECKED_UX_VERDICT_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*[-*]\s+\[[xX]\].*\[(?:測試通過|跳過/免測|PASSED|SKIPPED/WAIVED)\]",
    re.MULTILINE | re.IGNORECASE,
)
_BACKPROP_SYNCED_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:已回寫|\b(?:synced|back[- ]?propagated)\b)",
    re.IGNORECASE,
)
_MAJOR_OR_CRITICAL_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:Major|Critical)\b", re.IGNORECASE)
_HTML_COMMENT_STRIP_RE: Final[re.Pattern[str]] = re.compile(r"<!--.*?-->", re.DOTALL)
_STRIKE_STRIP_RE: Final[re.Pattern[str]] = re.compile(r"~~.*?~~", re.DOTALL)
_REV_ID_RE: Final[re.Pattern[str]] = re.compile(r"\bREV-\d{2,}\b")
_REV_H3_RE: Final[re.Pattern[str]] = re.compile(r"^###\s+\[(REV-\d{2,})\](.*)$")
_BULLET_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s+\S")
_EMPTY_FIELD_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*[-*]\s+(?:\*\*([^*]+?)\*\*[：:]|\*\*([^*]+?)[：:]\*\*|([^：:\n]+?)[：:])\s*$"
)
_CHECKED_BOX_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s+\[[xX]\]\s+", re.MULTILINE)
_PERF_LAUNCH_CHECKED_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*[-*]\s+\[[xX]\][^\n]*\[(?:授權啟動|LAUNCH\s+AUTHORIZED)\]",
    re.MULTILINE | re.IGNORECASE,
)
_PERF_ABORT_CHECKED_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*[-*]\s+\[[xX]\][^\n]*\[(?:自檢未過[／/]中止|PREFLIGHT\s+FAILED\s*[／/]\s*ABORTED)\]",
    re.MULTILINE | re.IGNORECASE,
)
_PERF_ANY_LAUNCH_BOX_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*[-*]\s+\[[ xX]\][^\n]*\[(?:授權啟動|自檢未過[／/]中止|LAUNCH\s+AUTHORIZED|PREFLIGHT\s+FAILED\s*[／/]\s*ABORTED)\]",
    re.MULTILINE | re.IGNORECASE,
)
_PERF_REVIEW_PASS_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*[-*]\s+\[[xX]\][^\n]*\[(?:驗收通過|ACCEPTED)\]",
    re.MULTILINE | re.IGNORECASE,
)
_PERF_REVIEW_REJECT_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*[-*]\s+\[[xX]\][^\n]*\[(?:退回重修|REWORK\s+REQUIRED)\]",
    re.MULTILINE | re.IGNORECASE,
)
_PERF_ANY_REVIEW_BOX_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*[-*]\s+\[[ xX]\][^\n]*\[(?:驗收通過|退回重修|ACCEPTED|REWORK\s+REQUIRED)\]",
    re.MULTILINE | re.IGNORECASE,
)
_PERF_VERDICT_CELL_RE: Final[re.Pattern[str]] = re.compile(r"^(?:KEEP|REVERT|Exit\s*B)$", re.IGNORECASE)
_PERF_ALL_EXIT_B_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:Exit\s*B|全數分流|無合規熱點|全數收斂|零\s*KEEP|\bzero\s+keep\b|\ball\s+deferred\b|\bno\s+compliant\s+hotspots\b)",
    re.IGNORECASE,
)
_PERF_PENDING_STOP_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:pending|tbd|wip)\b|\bin\s+progress\b|\bnot\s+yet\s+stopped\b|\bto\s+be\s+filled\b|尚未停機|進行中|待收官|未停機|待填寫)",
    re.IGNORECASE,
)
_PERF_SEC3_H2_RE: Final[re.Pattern[str]] = re.compile(r"^##\s+3(?:\.|\s|$)")
_H2_ANY_RE: Final[re.Pattern[str]] = re.compile(r"^##\s+\S")
_PERF_ZERO_FAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b0\s*(?:failed|fail|errors?)\b|\b(?:failed|fail|errors?)\s*[=:]\s*0\b|(?:0|零|無)\s*(?:失敗|錯誤|errors?|fail(?:ed)?))",
    re.IGNORECASE,
)
_PERF_NONZERO_FAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b[1-9]\d*\s*(?:failed|fail|errors?)\b|\b(?:failed|fail|errors?)\s*[=:]\s*[1-9]\d*\b)",
    re.IGNORECASE,
)
_PERF_TEMP_GOAL_MARKER: Final[str] = "YSCB_TEMP_LOOP_GOAL"
_PERF_TEMP_GOAL_ANCHOR_RE: Final[re.Pattern[str]] = re.compile(r"<!--\s*===\s*YSCB_TEMP_LOOP_GOAL\b")
_PERF_HOST_ENTRY_CANDIDATES: Final[tuple[str, ...]] = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")
_SPLIT_TEMPLATES: Final[dict[int, str]] = {
    1: "P01_requirements_spec.tmpl.md",
    2: "P02_architecture_plan.tmpl.md",
    3: "P03_api_spec.tmpl.md",
    4: "P04_implementation_plan.tmpl.md",
    5: "P05_task.tmpl.md",
}


@dataclass(frozen=True, slots=True)
class _CarrierResolution:
    status: str  # "OK" | "NOT_STARTED" | "FAIL"
    filename: str = ""
    is_auto: bool = False
    issues: tuple[PlanGateIssue, ...] = ()


def _is_sub_plan_dir(plan_dir: SemanticUri) -> bool:
    return plan_dir.name.startswith("sub_")


def _resolve_phase_carrier(ctx: TaskContext, plan_dir: SemanticUri, phase_num: int) -> _CarrierResolution:
    """Locate single split P0N_*.md or generalized P{XX}-{YY}_auto.md carrier with split-brain conflict guard."""
    if not ctx.vfs.exists(plan_dir):
        return _CarrierResolution(status="NOT_STARTED")

    split_re = re.compile(rf"^P0{phase_num}_.+\.md$")
    matches: list[tuple[str, bool]] = []
    invalid_issues: list[PlanGateIssue] = []

    for ent in sorted(ctx.vfs.iter_entries(plan_dir, recursive=False), key=lambda u: u.name):
        st = ctx.vfs.stat(ent)
        if not st.exists or st.is_dir or not ent.name.endswith(".md"):
            continue
        m_auto = _AUTO_CARRIER_RE.match(ent.name)
        if m_auto is not None:
            s_p = int(m_auto.group(1))
            e_p = int(m_auto.group(2))
            if not (1 <= s_p < e_p <= 5):
                invalid_issues.append(
                    PlanGateIssue(
                        file=ent.name,
                        category="INVALID_CARRIER",
                        message=f"Invalid auto-merged range '{ent.name}': requires 01 <= XX < YY <= 05.",
                        fix_hint="Rename to a valid ascending phase range such as 'P01-05_auto.md' or 'P01-04_auto.md'.",
                    )
                )
                continue
            if s_p <= phase_num <= e_p:
                matches.append((ent.name, True))
            continue
        if split_re.match(ent.name) is not None and not ent.name.endswith("_auto.md"):
            matches.append((ent.name, False))

    if invalid_issues:
        return _CarrierResolution(status="FAIL", issues=tuple(invalid_issues))
    if not matches:
        return _CarrierResolution(status="NOT_STARTED")
    if len(matches) > 1:
        names = ", ".join(m[0] for m in matches)
        return _CarrierResolution(
            status="FAIL",
            issues=(
                PlanGateIssue(
                    file=matches[0][0],
                    category="CONFLICT",
                    message=f"Split-brain conflict for phase P0{phase_num}: multiple overlapping carriers found ({names}).",
                    fix_hint=f"Keep exactly one carrier for phase P0{phase_num} and remove redundant/overlapping file(s).",
                ),
            ),
        )
    return _CarrierResolution(status="OK", filename=matches[0][0], is_auto=matches[0][1])


def _call_verify_md(
    ctx: TaskContext,
    file_uri: SemanticUri,
    template_name: str,
    *,
    is_sub_plan: bool,
    section_prefix: Optional[str] = None,
    ignore_extra_sections: bool = False,
) -> tuple[Optional[VerifyMarkdownOutput], tuple[PlanGateIssue, ...]]:
    with prof_scope(ctx, "AwCoding/VerifyMarkdown"):
        out = ctx.call(
            AW_VERIFY_MARKDOWN_REF,
            VerifyMarkdownInput(
                file_uri=file_uri,
                template_uri=SemanticUri("aw.template", template_name),
                is_sub_plan=is_sub_plan,
                section_heading_prefix=section_prefix,
                check_portability=True,
                ignore_extra_sections=ignore_extra_sections,
            ),
        )
    if not out.ok or out.value is None:
        msg = out.error.message if out.error is not None else "Markdown verification failed."
        return (
            None,
            (PlanGateIssue(file_uri.name, "VERIFY_ERROR", msg, "Ensure templates are released via 'yscb aw release'."),),
        )
    return (out.value, ())


def _verify_phase_carrier(
    ctx: TaskContext,
    req: PlanGateRequest,
    phase_num: int,
) -> tuple[Optional[_CarrierResolution], Optional[VerifyMarkdownOutput], Optional[PlanGateResult]]:
    car = _resolve_phase_carrier(ctx, req.plan_dir, phase_num)
    if car.status == "NOT_STARTED":
        return (None, None, PlanGateResult(status="NOT_STARTED"))
    if car.status == "FAIL":
        return (None, None, PlanGateResult(status="FAIL", issues=car.issues))

    tpl_name = "PXX-YY_auto.tmpl.md" if car.is_auto else _SPLIT_TEMPLATES[phase_num]
    sec_pfx = f"{phase_num}." if car.is_auto else None
    md_out, call_errs = _call_verify_md(
        ctx,
        req.plan_dir.join(car.filename),
        tpl_name,
        is_sub_plan=_is_sub_plan_dir(req.plan_dir),
        section_prefix=sec_pfx,
    )
    if call_errs or md_out is None:
        return (car, None, PlanGateResult(status="FAIL", files=(car.filename,), issues=call_errs))
    if md_out.issues:
        return (car, md_out, PlanGateResult(status="FAIL", files=(car.filename,), issues=(*md_out.issues, *md_out.warnings)))
    return (car, md_out, None)


def _verify_single_doc(
    ctx: TaskContext,
    req: PlanGateRequest,
    filename: str,
    template_name: str,
    *,
    ignore_extra_sections: bool = False,
) -> tuple[SemanticUri, Optional[VerifyMarkdownOutput], Optional[PlanGateResult]]:
    """Verify a single fixed-name plan document against its template with standard NOT_STARTED/FAIL handling."""
    doc_uri = req.plan_dir.join(filename)
    if not ctx.vfs.exists(doc_uri):
        return (doc_uri, None, PlanGateResult(status="NOT_STARTED"))
    md_out, call_errs = _call_verify_md(
        ctx,
        doc_uri,
        template_name,
        is_sub_plan=_is_sub_plan_dir(req.plan_dir),
        ignore_extra_sections=ignore_extra_sections,
    )
    if call_errs or md_out is None:
        return (doc_uri, None, PlanGateResult(status="FAIL", files=(filename,), issues=call_errs))
    if md_out.issues:
        return (doc_uri, md_out, PlanGateResult(status="FAIL", files=(filename,), issues=(*md_out.issues, *md_out.warnings)))
    return (doc_uri, md_out, None)


def _slice_auto_p01_section(filename: str, text: str) -> str:
    if _AUTO_CARRIER_RE.match(filename) is None:
        return text
    span = _find_h2_section_span(text, _H2_SEC1_RE)
    if span is None:
        return text
    start_ln, end_ln = span
    lines = text.splitlines(keepends=True)
    return "".join(lines[start_ln - 1 : (end_ln - 1 if end_ln is not None else len(lines))])


def _extract_p01_text(ctx: TaskContext, req: PlanGateRequest) -> tuple[Optional[str], Optional[str]]:
    p01_files = next((s.files for s in req.ledger_steps if s.step_id == "code.p01" and s.files), ())
    if p01_files:
        u = req.plan_dir.join(p01_files[0])
        if ctx.vfs.exists(u):
            return (p01_files[0], _slice_auto_p01_section(p01_files[0], ctx.vfs.read_text(u)))
    car = _resolve_phase_carrier(ctx, req.plan_dir, 1)
    if car.status == "OK":
        return (car.filename, _slice_auto_p01_section(car.filename, ctx.vfs.read_text(req.plan_dir.join(car.filename))))
    return (None, None)


def _check_backprop_deviations(filename: str, text: str) -> tuple[PlanGateIssue, ...]:
    """Require explicit 'Synced' / '已回寫' annotation on every Major/Critical deviation table row."""
    issues: list[PlanGateIssue] = []
    fence: Optional[tuple[str, int]] = None
    in_table = False
    severity_col_idx: Optional[int] = None
    has_header = False
    for line_no, raw_ln in enumerate(text.splitlines(), start=1):
        fence, is_fence_ln = _update_fence_state(raw_ln, fence)
        if is_fence_ln or fence is not None:
            continue
        stripped = raw_ln.strip()
        if not stripped.startswith("|"):
            in_table = False
            severity_col_idx = None
            has_header = False
            continue
        raw_inner = stripped[1:-1] if stripped.endswith("|") and len(stripped) > 1 else stripped[1:]
        cells = [c.strip() for c in _UNESCAPED_PIPE_RE.split(raw_inner)]
        if cells and all(_TABLE_SEP_CELL_RE.match(c) is not None for c in cells if c):
            in_table = True
            continue
        if not in_table:
            in_table = True
            has_header = True
            severity_col_idx = None
            for idx_c, cell in enumerate(cells):
                low = cell.lower()
                if "偏差等級" in cell or "severity" in low or "deviation level" in low:
                    severity_col_idx = idx_c
                    break
            if severity_col_idx is not None:
                continue
        if has_header and severity_col_idx is None:
            continue
        if severity_col_idx is not None:
            if severity_col_idx >= len(cells):
                continue
            sev_cell = cells[severity_col_idx].strip("*_`[] ")
            is_major_crit = _MAJOR_OR_CRITICAL_RE.search(sev_cell) is not None
        else:
            is_major_crit = _MAJOR_OR_CRITICAL_RE.search(stripped) is not None
        if is_major_crit and _BACKPROP_SYNCED_RE.search(stripped) is None:
            issues.append(
                PlanGateIssue(
                    file=filename,
                    category="BACKPROP",
                    message="Major/Critical implementation deviation row is missing explicit 'Synced' / '已回寫' sync confirmation.",
                    fix_hint="Back-propagate the architectural/API change to P02/P03 (or §2/§3) and mark 'Synced' (or '已回寫') in the deviation row.",
                    line=line_no,
                )
            )
    return tuple(issues)


def run_gate_p01(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify P01 requirements spec (split or merged) and ensure active FR/EC/NFR IDs exist."""
    car, md_out, early = _verify_phase_carrier(ctx, req, 1)
    if early is not None or car is None or md_out is None:
        return early if early is not None else PlanGateResult(status="NOT_STARTED")
    scope_text = md_out.section_bodies.get("1", "") if car.is_auto else ctx.vfs.read_text(req.plan_dir.join(car.filename))
    ids = extract_active_requirement_ids(scope_text)
    if not ids:
        return PlanGateResult(
            status="FAIL",
            files=(car.filename,),
            issues=(
                PlanGateIssue(
                    file=car.filename,
                    category="ID_MATRIX",
                    message="No active FR-XX, EC-XX, or NFR-XX requirement IDs found in P01.",
                    fix_hint="Declare concrete requirement IDs (e.g. FR-01, EC-01, NFR-01) in P01.",
                ),
            ),
        )
    return PlanGateResult(status="PASS", summary="需求規格轉譯", files=(car.filename,), issues=md_out.warnings)


def _format_template_ref(ctx: TaskContext, filename: str) -> str:
    """Resolve aw.template://<filename> to a project-relative display path when possible."""
    uri = SemanticUri("aw.template", filename)
    try:
        proj = ctx.vfs.try_get_physical_path(SemanticUri("project", ""))
        tpl = ctx.vfs.try_get_physical_path(uri)
        if proj is not None and tpl is not None:
            proj_s = str(proj).replace("\\", "/").rstrip("/")
            tpl_s = str(tpl).replace("\\", "/")
            if tpl_s.startswith(proj_s + "/"):
                return tpl_s[len(proj_s) + 1 :]
    except (YscbError, ValueError):
        pass
    return str(uri)


def run_gate_p02(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify P02 architecture plan; split mode enforces companion P06_test_plan.md draft."""
    car, md_out, early = _verify_phase_carrier(ctx, req, 2)
    if early is not None or car is None or md_out is None:
        return early if early is not None else PlanGateResult(status="NOT_STARTED")
    if not car.is_auto:
        p06_u = req.plan_dir.join("P06_test_plan.md")
        if not ctx.vfs.exists(p06_u):
            tpl_ref = _format_template_ref(ctx, "P06_test_plan.tmpl.md")
            return PlanGateResult(
                status="FAIL",
                files=(car.filename,),
                issues=(
                    PlanGateIssue(
                        file="P06_test_plan.md",
                        category="COMPANION",
                        message="Split-mode P02 requires companion 'P06_test_plan.md' test draft.",
                        fix_hint=f"Initialize 'P06_test_plan.md' from {tpl_ref} alongside P02.",
                    ),
                ),
            )
        return PlanGateResult(
            status="PASS",
            summary="架構設計與 P06 草案建立",
            files=(car.filename, "P06_test_plan.md"),
            issues=md_out.warnings,
        )
    return PlanGateResult(status="PASS", summary="架構設計與影響面盤點", files=(car.filename,), issues=md_out.warnings)


def run_gate_p03(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify P03 API & exception contract specification."""
    car, md_out, early = _verify_phase_carrier(ctx, req, 3)
    if early is not None or car is None or md_out is None:
        return early if early is not None else PlanGateResult(status="NOT_STARTED")
    return PlanGateResult(status="PASS", summary="介面與例外契約規格", files=(car.filename,), issues=md_out.warnings)


def _is_testing_enabled(ctx: TaskContext) -> bool:
    """Return True unless project config explicitly disables automated testing ('testing': 'off')."""
    return ctx.load_config(AwCodingConfig).testing != "off"


def run_gate_p04(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify P04 implementation plan & doc impact; split mode left-shifts P01<->P06 traceability."""
    car, md_out, early = _verify_phase_carrier(ctx, req, 4)
    if early is not None or car is None or md_out is None:
        return early if early is not None else PlanGateResult(status="NOT_STARTED")
    if not car.is_auto:
        p06_u = req.plan_dir.join("P06_test_plan.md")
        if not ctx.vfs.exists(p06_u):
            return PlanGateResult(
                status="FAIL",
                files=(car.filename,),
                issues=(
                    PlanGateIssue(
                        file="P06_test_plan.md",
                        category="COMPANION",
                        message="Split-mode P04 requires 'P06_test_plan.md' for left-shifted requirement traceability.",
                        fix_hint="Create and align 'P06_test_plan.md' before coding.",
                    ),
                ),
            )
        if _is_testing_enabled(ctx):
            p01_name, p01_text = _extract_p01_text(ctx, req)
            if p01_name and p01_text:
                missing = sorted(extract_active_requirement_ids(p01_text) - extract_active_requirement_ids(ctx.vfs.read_text(p06_u)))
                if missing:
                    joined = ", ".join(missing)
                    return PlanGateResult(
                        status="FAIL",
                        files=(car.filename,),
                        issues=(
                            PlanGateIssue(
                                file="P06_test_plan.md",
                                category="TRACEABILITY",
                                message=f"Left-shift traceability failed: P01 IDs missing in P06_test_plan.md: {joined}.",
                                fix_hint=f"Map {joined} into 'P06_test_plan.md' §1 before proceeding to P05.",
                            ),
                        ),
                    )
    if md_out.unchecked_count > 0:
        return PlanGateResult(
            status="IN_PROGRESS",
            summary="待完成 P04 前置檢核清單",
            files=(car.filename,),
            issues=md_out.warnings,
        )
    return PlanGateResult(status="PASS", summary="實作規劃與文檔衝擊定稿", files=(car.filename,), issues=md_out.warnings)


def run_gate_p05(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify P05 task checklist completion (IN_PROGRESS if unchecked) and explicit BACKPROP sync."""
    car, md_out, early = _verify_phase_carrier(ctx, req, 5)
    if early is not None or car is None or md_out is None:
        return early if early is not None else PlanGateResult(status="NOT_STARTED")
    if md_out.unchecked_count > 0:
        return PlanGateResult(
            status="IN_PROGRESS",
            summary=f"實作進行中（尚餘 {md_out.unchecked_count} 項未完成）",
            files=(car.filename,),
        )
    scope_text = md_out.section_bodies.get("5", "") if car.is_auto else ctx.vfs.read_text(req.plan_dir.join(car.filename))
    bp_issues = _check_backprop_deviations(car.filename, scope_text)
    if bp_issues:
        return PlanGateResult(status="FAIL", files=(car.filename,), issues=bp_issues)
    return PlanGateResult(status="PASS", summary="任務實作與偏差紀錄", files=(car.filename,), issues=md_out.warnings)


def _update_fence_state(
    raw_ln: str,
    active_fence: Optional[tuple[str, int]],
) -> tuple[Optional[tuple[str, int]], bool]:
    """Track CommonMark code fences by (char, min_len) so nested ``` inside ```` or ~~~ stay enclosed."""
    stripped = raw_ln.strip()
    if active_fence is None:
        m = _FENCE_OPEN_RE.match(raw_ln)
        if m is None:
            return (None, False)
        marker = m.group(1)
        info = m.group(2)
        if marker[0] == "`" and "`" in info:
            return (None, False)
        return ((marker[0], len(marker)), True)
    f_char, f_len = active_fence
    if stripped and len(stripped) >= f_len and all(ch == f_char for ch in stripped):
        return (None, True)
    return (active_fence, False)


def _strip_fenced_blocks(text: str) -> str:
    """Remove CommonMark fenced code blocks line-by-line preserving non-fenced text."""
    out: list[str] = []
    fence: Optional[tuple[str, int]] = None
    for raw_ln in text.splitlines(keepends=True):
        fence, is_fence_ln = _update_fence_state(raw_ln, fence)
        if is_fence_ln or fence is not None:
            continue
        out.append(raw_ln)
    return "".join(out)


def _verify_p06_sec2_execution_log(sec2_text: str) -> Optional[str]:
    """Validate P06 §2 execution log table status column (2nd cell) or non-table pass evidence."""
    stripped_all = sec2_text.strip()
    if not stripped_all:
        return "§2 automated test execution log is empty."

    table_data_rows = 0
    pass_rows = 0
    bad_rows: list[str] = []
    prose_lines: list[str] = []
    fence: Optional[tuple[str, int]] = None

    for raw_ln in stripped_all.splitlines():
        fence, is_fence_ln = _update_fence_state(raw_ln, fence)
        if is_fence_ln or fence is not None:
            continue
        stripped = raw_ln.strip()
        if stripped.startswith("|") and stripped.endswith("|") and len(stripped) > 2:
            cells = [c.strip() for c in _UNESCAPED_PIPE_RE.split(stripped[1:-1])]
            if len(cells) >= 2:
                if all(_TABLE_SEP_CELL_RE.match(c) is not None for c in cells if c):
                    continue
                first_low = cells[0].lower()
                second_low = cells[1].lower()
                if (
                    "測試編號" in cells[0]
                    or "執行狀態" in cells[1]
                    or first_low in ("id", "test id", "check id", "case id", "suite", "check")
                    or second_low in ("status", "execution status", "result")
                ):
                    continue
                table_data_rows += 1
                status_val = cells[1].strip().strip("`*_[] ").strip()
                if _has_unresolved_regression_marker(status_val):
                    bad_rows.append(f"{cells[0]}={status_val}")
                elif _SEC2_PASS_STATUS_RE.search(status_val) is not None:
                    pass_rows += 1
                continue
        prose_lines.append(stripped)

    if table_data_rows > 0:
        if bad_rows:
            return f"§2 automated test execution log contains unresolved status row(s): {', '.join(bad_rows)}."
        if pass_rows == 0:
            return "§2 automated test execution log requires at least one Passed/PASS status row."
        return None

    prose_body = "\n".join(prose_lines).strip()
    if not prose_body or _SEC2_PASS_STATUS_RE.search(prose_body) is None:
        return "§2 automated test execution log lacks Passed/PASS execution evidence."
    if _has_unresolved_regression_marker(prose_body):
        return "§2 automated test execution log prose contains unresolved Pending/Failed/Error status."
    return None


def run_gate_p06(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify P06 test matrix, §2 execution log, 1:1 traceability, and §3 binary UX sign-off."""
    test_uri, md_out, early = _verify_single_doc(ctx, req, "P06_test_plan.md", "P06_test_plan.tmpl.md")
    if early is not None or md_out is None:
        return early if early is not None else PlanGateResult(status="FAIL", files=("P06_test_plan.md",))

    testing_on = _is_testing_enabled(ctx)
    if testing_on:
        test_text = ctx.vfs.read_text(test_uri)
        if _TEST_CASE_ID_RE.search(test_text) is None:
            return PlanGateResult(
                status="FAIL",
                files=("P06_test_plan.md",),
                issues=(
                    PlanGateIssue(
                        file="P06_test_plan.md",
                        category="ID_MATRIX",
                        message="P06_test_plan.md must contain at least one FT-XX, ET-XX, or RT-XX test case ID.",
                        fix_hint="Add FT-01/ET-01/RT-01 test cases in P06_test_plan.md §1.",
                    ),
                ),
            )

        sec2_text = md_out.section_bodies.get("2", "").strip()
        sec2_err = _verify_p06_sec2_execution_log(sec2_text)
        if sec2_err is not None:
            return PlanGateResult(
                status="FAIL",
                files=("P06_test_plan.md",),
                issues=(
                    PlanGateIssue(
                        file="P06_test_plan.md",
                        category="TEST_EXECUTION",
                        message=sec2_err,
                        fix_hint="Record passing automated test results (Passed/PASS) with zero Pending/Failed/Error rows in P06_test_plan.md §2.",
                    ),
                ),
            )

        has_p01 = any(st.step_id == "code.p01" for st in req.ledger_steps)
        has_iterate_dev = any(st.step_id == "code.iterate-dev" for st in req.ledger_steps)
        if not has_p01 and has_iterate_dev:
            rev_uri = req.plan_dir.join("revision_log.md")
            if not ctx.vfs.exists(rev_uri):
                return PlanGateResult(
                    status="FAIL",
                    files=("P06_test_plan.md",),
                    issues=(
                        PlanGateIssue(
                            file="revision_log.md",
                            category="TRACEABILITY",
                            message="Missing 'revision_log.md' required for code.iterate-dev REV-XX traceability.",
                            fix_hint="Ensure 'revision_log.md' from code.iterate-dev exists before verifying code.p06.",
                        ),
                    ),
                )
            rev_text = ctx.vfs.read_text(rev_uri)
            sec1_span = _find_h2_section_span(rev_text, _H2_SEC1_RE)
            if sec1_span is not None:
                rev_lines = rev_text.splitlines()
                s_l, e_l = sec1_span
                rev_scope_text = "\n".join(rev_lines[s_l - 1 : (e_l - 1 if e_l is not None else len(rev_lines))])
            else:
                rev_scope_text = rev_text
            expected_revs = _extract_active_rev_ids(rev_scope_text) - _claimed_single_rev_ids(req)
            covered_revs = _extract_active_rev_ids(md_out.section_bodies.get("1", ""))
            missing_revs = sorted(expected_revs - covered_revs)
            if missing_revs:
                joined = ", ".join(missing_revs)
                return PlanGateResult(
                    status="FAIL",
                    files=("P06_test_plan.md",),
                    issues=(
                        PlanGateIssue(
                            file="P06_test_plan.md",
                            category="TRACEABILITY",
                            message=f"Iteration IDs from 'revision_log.md' are missing in P06_test_plan.md §1: {joined}.",
                            fix_hint=f"Map {joined} into P06_test_plan.md §1 test cases.",
                        ),
                    ),
                )
        else:
            p01_name, p01_text = _extract_p01_text(ctx, req)
            if p01_name and p01_text:
                missing_ids = sorted(extract_active_requirement_ids(p01_text) - extract_active_requirement_ids(test_text))
                if missing_ids:
                    joined = ", ".join(missing_ids)
                    return PlanGateResult(
                        status="FAIL",
                        files=("P06_test_plan.md",),
                        issues=(
                            PlanGateIssue(
                                file="P06_test_plan.md",
                                category="TRACEABILITY",
                                message=f"Requirement IDs from '{p01_name}' are missing in P06_test_plan.md: {joined}.",
                                fix_hint=f"Map {joined} into P06_test_plan.md §1 test cases.",
                            ),
                        ),
                    )

    non_s3_unchecked = sum(cnt for sec_k, cnt in md_out.unchecked_by_section.items() if sec_k != "3")
    if non_s3_unchecked > 0:
        return PlanGateResult(
            status="FAIL",
            files=("P06_test_plan.md",),
            issues=(
                PlanGateIssue(
                    file="P06_test_plan.md",
                    category="UNCHECKED_ITEM",
                    message=f"§1/§2 still has {non_s3_unchecked} unchecked verification item(s).",
                    fix_hint="Complete and check off all §1 and §2 items in P06_test_plan.md.",
                ),
            ),
        )

    if md_out.unchecked_by_section.get("3", 0) > 0:
        wait_summary = (
            "自動化測試與追溯通過，待開發者驗收簽核"
            if testing_on
            else "建置與靜態核對完成（testing=off，免自動化測試），待開發者驗收簽核"
        )
        wait_msg = (
            "Automated tests and traceability passed; awaiting developer §3 UX sign-off."
            if testing_on
            else "Verification checklist ready (agents-workflow-coding.testing='off'); awaiting developer §3 UX sign-off."
        )
        return PlanGateResult(
            status="IN_PROGRESS",
            summary=wait_summary,
            files=("P06_test_plan.md",),
            status_label="WAITING_APPROVAL",
            issues=(
                PlanGateIssue(
                    file="P06_test_plan.md",
                    category="SIGN_OFF",
                    message=wait_msg,
                    fix_hint="Confirm UX result ('[PASSED]'/'[SKIPPED/WAIVED]' or '[測試通過]'/'[跳過/免測]') and check off '- [x]' in §3.",
                    severity="INFO",
                ),
            ),
        )

    sec3_text = md_out.section_bodies.get("3", "")
    if _CHECKED_UX_VERDICT_RE.search(sec3_text) is None:
        return PlanGateResult(
            status="FAIL",
            files=("P06_test_plan.md",),
            issues=(
                PlanGateIssue(
                    file="P06_test_plan.md",
                    category="UX_VERDICT",
                    message="§3 sign-off is checked without explicit '[PASSED]'/'[SKIPPED/WAIVED]' or '[測試通過]'/'[跳過/免測]' on the checked line.",
                    fix_hint="Include '[PASSED]'/'[SKIPPED/WAIVED]' (or '[測試通過]'/'[跳過/免測]') on the checked '- [x]' line in §3.",
                ),
            ),
        )

    return PlanGateResult(status="PASS", summary="自動化測試與實機驗收守門", files=("P06_test_plan.md",), issues=md_out.warnings)


def run_gate_p07(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify P07 walkthrough and 2-tier documentation alignment (docs/ + Docstrings; no global CHANGELOG.md)."""
    _wt_uri, md_out, early = _verify_single_doc(ctx, req, "P07_walkthrough.md", "P07_walkthrough.tmpl.md")
    if early is not None or md_out is None:
        return early if early is not None else PlanGateResult(status="FAIL", files=("P07_walkthrough.md",))
    if md_out.unchecked_count > 0:
        return PlanGateResult(
            status="IN_PROGRESS",
            summary=f"結案檢查進行中（尚餘 {md_out.unchecked_count} 項未勾選）",
            files=("P07_walkthrough.md",),
        )
    return PlanGateResult(status="PASS", summary="完工總結與雙層文檔結案", files=("P07_walkthrough.md",), issues=md_out.warnings)


def _extract_active_rev_ids(text: str) -> frozenset[str]:
    """Extract active REV-XX IDs after stripping code fences, HTML comments, and strikethrough."""
    cleaned = _strip_fenced_blocks(text)
    cleaned = _HTML_COMMENT_STRIP_RE.sub("", cleaned)
    cleaned = _STRIKE_STRIP_RE.sub("", cleaned)
    return frozenset(_REV_ID_RE.findall(cleaned))


def _claimed_single_rev_ids(req: PlanGateRequest) -> frozenset[str]:
    """Return REV-XX IDs owned by single-instance ledger steps sharing revision_log.md."""
    claimed: set[str] = set()
    for st in req.ledger_steps:
        if st.instance_id == req.instance_id or not st.instance_key:
            continue
        if not st.instance_key.isdigit():
            continue
        if "revision_log.md" in st.files or st.step_id == "aw.revision":
            claimed.add(f"REV-{st.instance_key}")
    return frozenset(claimed)


def _extract_h2_block(doc_text: str, heading_re: re.Pattern[str]) -> Optional[str]:
    span = _find_h2_section_span(doc_text, heading_re)
    if span is None:
        return None
    lines = doc_text.splitlines()
    s_l, e_l = span
    end_idx = e_l - 1 if e_l is not None else len(lines)
    chunk = "\n".join(lines[s_l - 1 : end_idx]).strip()
    while chunk.endswith(("---", "***", "___")):
        chunk = chunk[:-3].rstrip()
    return chunk or None


def run_prepare_iterate_dev(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult:
    """Scaffold fresh revision_log.md or painlessly upgrade an existing one in place for code.iterate-dev."""
    rev_uri = req.plan_dir.join("revision_log.md")
    tpl_uri = SemanticUri("aw.template", "iterate_revision_log.tmpl.md")
    tpl_text = ctx.vfs.read_text(tpl_uri) if ctx.vfs.exists(tpl_uri) else ""

    if not ctx.vfs.exists(rev_uri):
        if tpl_text:
            ctx.vfs.write_text(rev_uri, tpl_text)
        else:
            ctx.vfs.write_text(
                rev_uri,
                "# 特別授權高頻迭代紀錄書 (Iterate Revision Log)\n\n"
                "## 0. 特別授權聲明 (Special Authorization Scope)\n\n"
                "- **授權範圍與目標**：[待填寫：經開發者顯式授權之高頻短循環開發範疇與排除邊界]\n\n"
                "---\n\n"
                "## 1. 迭代紀錄清單 (Short-Cycle Iterations)\n\n"
                "---\n\n"
                "## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)\n\n"
                "- [ ] 開發者確認高頻迭代結束，進入 code.p06 驗收\n",
            )
        return PlanPrepareResult(summary="特別授權高頻短循環開發", files=("revision_log.md",))

    existing = ctx.vfs.read_text(rev_uri)
    updated = existing
    if _find_h2_section_span(updated, _H2_SEC0_RE) is None:
        sec0_block = (
            _extract_h2_block(tpl_text, _H2_SEC0_RE)
            if tpl_text
            else None
        ) or (
            "## 0. 特別授權聲明 (Special Authorization Scope)\n\n"
            "- **授權範圍與目標**：[待填寫：經開發者顯式授權之高頻短循環開發範疇與排除邊界]"
        )
        sec1_span = _find_h2_section_span(updated, _H2_SEC1_RE)
        if sec1_span is not None:
            lines = updated.splitlines(keepends=True)
            idx = sec1_span[0] - 1
            before = "".join(lines[:idx]).rstrip("\n")
            after = "".join(lines[idx:]).lstrip("\n")
            updated = f"{before}\n\n{sec0_block}\n\n---\n\n{after}"
        else:
            updated = updated.rstrip("\n") + f"\n\n{sec0_block}\n"

    if _find_h2_section_span(updated, _H2_SEC2_RE) is None:
        sec2_block = (
            _extract_h2_block(tpl_text, _H2_SEC2_RE)
            if tpl_text
            else None
        ) or (
            "## 2. 迭代結束與進入驗收確認 (Iteration Handoff Gate)\n\n"
            "- [ ] 開發者確認高頻迭代結束，進入 code.p06 驗收"
        )
        updated = updated.rstrip("\n") + f"\n\n---\n\n{sec2_block}\n"

    if updated != existing:
        ctx.vfs.write_text(rev_uri, updated)
    return PlanPrepareResult(summary="特別授權高頻短循環開發", files=("revision_log.md",))


def _verify_iterate_rev_sections(
    sec1_text: str,
    *,
    skip_rev_ids: frozenset[str] = frozenset(),
) -> tuple[PlanGateIssue, ...]:
    """Ensure §1 contains >=1 iterate-owned '### [REV-XX]' section and each has non-empty bullet fields."""
    rev_sections: list[tuple[str, list[str]]] = []
    cur_rev: Optional[str] = None
    cur_lines: list[str] = []
    fence: Optional[tuple[str, int]] = None

    for raw_ln in sec1_text.splitlines():
        fence, is_fence_ln = _update_fence_state(raw_ln, fence)
        if is_fence_ln:
            if cur_rev is not None:
                cur_lines.append(raw_ln)
            continue
        if fence is None and raw_ln.startswith("### "):
            if cur_rev is not None:
                rev_sections.append((cur_rev, cur_lines))
                cur_rev = None
                cur_lines = []
            m_rev = _REV_H3_RE.match(raw_ln.strip())
            if m_rev is not None:
                cur_rev = m_rev.group(1)
                cur_lines = []
            continue
        if cur_rev is not None:
            cur_lines.append(raw_ln)

    if cur_rev is not None:
        rev_sections.append((cur_rev, cur_lines))

    own_rev_sections = [(rid, bl) for rid, bl in rev_sections if rid not in skip_rev_ids]
    if not own_rev_sections:
        max_existing = 0
        for rid, _ in rev_sections:
            tail = rid.split("-", 1)[1] if "-" in rid else ""
            if tail.isdigit():
                max_existing = max(max_existing, int(tail))
        next_tag = f"REV-{max_existing + 1:02d}"
        return (
            PlanGateIssue(
                file="revision_log.md",
                category="SECTION_STRUCTURE",
                message="No iterate-owned '### [REV-XX]' record found in §1 of revision_log.md.",
                fix_hint=f"Add at least one '### [{next_tag}] <goal>' section with modified files, summary, and verification results in §1.",
            ),
        )

    issues: list[PlanGateIssue] = []
    for rev_id, body_lines in own_rev_sections:
        has_non_empty_bullet = False
        rev_empty_fields = 0
        sec_fence: Optional[tuple[str, int]] = None
        for idx, ln in enumerate(body_lines):
            sec_fence, is_sec_fence = _update_fence_state(ln, sec_fence)
            if is_sec_fence or sec_fence is not None:
                continue
            m_empty = _EMPTY_FIELD_LINE_RE.match(ln)
            if m_empty is not None:
                has_sub = False
                for nxt in body_lines[idx + 1 :]:
                    if not nxt.strip():
                        continue
                    if nxt.startswith(("  ", "\t")) and not nxt.lstrip().startswith("###"):
                        has_sub = True
                    break
                if has_sub:
                    has_non_empty_bullet = True
                else:
                    rev_empty_fields += 1
                    fname = (m_empty.group(1) or m_empty.group(2) or m_empty.group(3) or "").strip()
                    issues.append(
                        PlanGateIssue(
                            file="revision_log.md",
                            category="EMPTY_FIELD",
                            message=f"Iteration section '[{rev_id}]' has empty field '{fname}'.",
                            fix_hint=f"Fill in concrete details for '{fname}' under '[{rev_id}]'.",
                        )
                    )
                continue
            if _BULLET_LINE_RE.match(ln) is not None:
                has_non_empty_bullet = True

        if not has_non_empty_bullet and rev_empty_fields == 0:
            issues.append(
                PlanGateIssue(
                    file="revision_log.md",
                    category="EMPTY",
                    message=f"Iteration section '[{rev_id}]' has no bullet content.",
                    fix_hint=f"Add bullet entries (異動檔案 / 變更摘要 / 實機驗證結果) under '[{rev_id}]'.",
                )
            )
    return tuple(issues)


def run_gate_iterate_dev(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify code.iterate-dev revision_log.md short-cycle records and §2 developer handoff gate."""
    _rev_uri, md_out, early = _verify_single_doc(
        ctx,
        req,
        "revision_log.md",
        "iterate_revision_log.tmpl.md",
        ignore_extra_sections=True,
    )
    if early is not None or md_out is None:
        return early if early is not None else PlanGateResult(status="FAIL", files=("revision_log.md",))

    rev_issues = _verify_iterate_rev_sections(
        md_out.section_bodies.get("1", ""),
        skip_rev_ids=_claimed_single_rev_ids(req),
    )
    if rev_issues:
        return PlanGateResult(status="FAIL", files=("revision_log.md",), issues=(*rev_issues, *md_out.warnings))

    if md_out.unchecked_by_section.get("2", 0) > 0:
        return PlanGateResult(
            status="IN_PROGRESS",
            status_label="WAITING_APPROVAL",
            files=("revision_log.md",),
            issues=(
                PlanGateIssue(
                    file="revision_log.md",
                    category="SIGN_OFF",
                    message="High-frequency short-cycle iteration in progress; awaiting §2 handoff confirmation.",
                    fix_hint="Confirm iteration completion with developer and check off '- [x]' in §2 to enter code.p06.",
                    severity="INFO",
                ),
                *md_out.warnings,
            ),
            summary="高頻短循環迭代進行中，待開發者勾選結束確認項進入 code.p06",
        )

    sec2_text = md_out.section_bodies.get("2", "")
    if _CHECKED_BOX_RE.search(sec2_text) is None:
        return PlanGateResult(
            status="FAIL",
            files=("revision_log.md",),
            issues=(
                PlanGateIssue(
                    file="revision_log.md",
                    category="SIGN_OFF",
                    message="§2 handoff gate is missing a checked '- [x]' confirmation checkbox.",
                    fix_hint="Restore and check off '- [x] 開發者確認高頻迭代結束，進入 code.p06 驗收' in §2.",
                ),
                *md_out.warnings,
            ),
        )

    return PlanGateResult(
        status="PASS",
        summary="特別授權高頻短循環迭代完成，移交 code.p06 驗收",
        files=("revision_log.md",),
        issues=md_out.warnings,
    )


def _strip_fences_and_comments(text: str) -> str:
    return _HTML_COMMENT_STRIP_RE.sub("", _strip_fenced_blocks(text))


def _meaningful_section_lines(section_text: str) -> tuple[str, ...]:
    cleaned = _strip_fences_and_comments(section_text)
    out: list[str] = []
    for raw_ln in cleaned.splitlines():
        s = raw_ln.strip()
        if not s or s.startswith(">") or s in ("---", "***", "___"):
            continue
        out.append(s)
    return tuple(out)


def _find_h2_section_span(doc_text: str, heading_re: re.Pattern[str]) -> Optional[tuple[int, Optional[int]]]:
    fence: Optional[tuple[str, int]] = None
    start_line: Optional[int] = None
    for idx, raw_ln in enumerate(doc_text.splitlines(), start=1):
        fence, is_fence_ln = _update_fence_state(raw_ln, fence)
        if is_fence_ln or fence is not None:
            continue
        stripped = raw_ln.strip()
        if start_line is None:
            if heading_re.match(stripped) is not None:
                start_line = idx
        elif _H2_ANY_RE.match(stripped) is not None:
            return (start_line, idx)
    return (start_line, None) if start_line is not None else None


def _evaluate_dual_verdict_checked_errors(
    *,
    filename: str,
    positive_checked: bool,
    negative_checked: bool,
    any_checked: bool,
    pos_label: str,
    neg_label: str,
    neg_category: str,
    neg_message: str,
    neg_fix_hint: str,
    warnings: tuple[PlanGateIssue, ...],
) -> Optional[PlanGateResult]:
    """Check conflicting, rejected/aborted, or unlabeled §4 dual-verdict checkboxes."""
    if positive_checked and negative_checked:
        return PlanGateResult(
            status="FAIL",
            files=(filename,),
            issues=(
                PlanGateIssue(
                    file=filename,
                    category="SIGN_OFF",
                    message=f"Both '{pos_label}' and '{neg_label}' are checked in §4; select exactly one.",
                    fix_hint=f"Keep only one checked verdict box in §4 of {filename}.",
                ),
                *warnings,
            ),
        )
    if negative_checked:
        return PlanGateResult(
            status="FAIL",
            files=(filename,),
            issues=(
                PlanGateIssue(
                    file=filename,
                    category=neg_category,
                    message=neg_message,
                    fix_hint=neg_fix_hint,
                ),
                *warnings,
            ),
        )
    if any_checked and not positive_checked:
        return PlanGateResult(
            status="FAIL",
            files=(filename,),
            issues=(
                PlanGateIssue(
                    file=filename,
                    category="SIGN_OFF",
                    message=f"§4 sign-off is checked without explicit '{pos_label}' or '{neg_label}' verdict.",
                    fix_hint=f"Include '{pos_label}' or '{neg_label}' on the checked '- [x]' line in §4.",
                ),
                *warnings,
            ),
        )
    return None


def _finalize_dual_verdict_signoff(
    *,
    filename: str,
    sec4_clean: str,
    any_box_re: re.Pattern[str],
    positive_checked: bool,
    missing_message: str,
    missing_fix_hint: str,
    wait_summary: str,
    wait_message: str,
    wait_fix_hint: str,
    pass_summary: str,
    warnings: tuple[PlanGateIssue, ...],
) -> PlanGateResult:
    """Validate §4 box presence and return WAITING_APPROVAL or PASS."""
    if any_box_re.search(sec4_clean) is None:
        return PlanGateResult(
            status="FAIL",
            files=(filename,),
            issues=(
                PlanGateIssue(
                    file=filename,
                    category="SIGN_OFF",
                    message=missing_message,
                    fix_hint=missing_fix_hint,
                ),
                *warnings,
            ),
        )
    if not positive_checked:
        return PlanGateResult(
            status="IN_PROGRESS",
            status_label="WAITING_APPROVAL",
            summary=wait_summary,
            files=(filename,),
            issues=(
                PlanGateIssue(
                    file=filename,
                    category="SIGN_OFF",
                    message=wait_message,
                    fix_hint=wait_fix_hint,
                    severity="INFO",
                ),
                *warnings,
            ),
        )
    return PlanGateResult(
        status="PASS",
        summary=pass_summary,
        files=(filename,),
        issues=warnings,
    )


def run_gate_perf_preflight(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify code.perf-preflight perf_charter.md 3 readiness checks, stop conditions, and §4 sign-off."""
    if not _is_testing_enabled(ctx):
        return PlanGateResult(
            status="FAIL",
            files=("perf_charter.md",),
            issues=(
                PlanGateIssue(
                    file="perf_charter.md",
                    category="TESTING_DISABLED",
                    message="Project config 'agents-workflow-coding.testing' is 'off'; code.perf-loop requires an automated regression test suite.",
                    fix_hint="Establish automated regression tests and set agents-workflow-coding.testing='on', or switch to code.full.",
                ),
            ),
        )
    _charter_uri, md_out, early = _verify_single_doc(ctx, req, "perf_charter.md", "perf_charter.tmpl.md")
    if early is not None or md_out is None:
        return early if early is not None else PlanGateResult(status="FAIL", files=("perf_charter.md",))

    sec1_clean = _strip_fences_and_comments(md_out.section_bodies.get("1", ""))
    sec3_clean = _strip_fences_and_comments(md_out.section_bodies.get("3", ""))
    sec4_clean = _strip_fences_and_comments(md_out.section_bodies.get("4", ""))

    sec1_checked = len(_CHECKED_BOX_RE.findall(sec1_clean))
    sec3_checked = len(_CHECKED_BOX_RE.findall(sec3_clean))
    launch_checked = _PERF_LAUNCH_CHECKED_RE.search(sec4_clean) is not None
    abort_checked = _PERF_ABORT_CHECKED_RE.search(sec4_clean) is not None
    any_sec4_checked = _CHECKED_BOX_RE.search(sec4_clean) is not None

    early_signoff = _evaluate_dual_verdict_checked_errors(
        filename="perf_charter.md",
        positive_checked=launch_checked,
        negative_checked=abort_checked,
        any_checked=any_sec4_checked,
        pos_label="[LAUNCH AUTHORIZED] / [授權啟動]",
        neg_label="[PREFLIGHT FAILED/ABORTED] / [自檢未過／中止]",
        neg_category="PREFLIGHT_ABORTED",
        neg_message="Pre-flight readiness audit did not pass / aborted ('[PREFLIGHT FAILED/ABORTED]' / '[自檢未過／中止]'); code.perf-loop halted.",
        neg_fix_hint="Resolve missing readiness prerequisites before re-running pre-flight, or close/re-scope the plan.",
        warnings=md_out.warnings,
    )
    if early_signoff is not None:
        return early_signoff

    sec1_unchecked = md_out.unchecked_by_section.get("1", 0)
    if sec1_checked < 3 or sec1_unchecked > 0:
        return PlanGateResult(
            status="FAIL",
            files=("perf_charter.md",),
            issues=(
                PlanGateIssue(
                    file="perf_charter.md",
                    category="PREFLIGHT_READINESS",
                    message=f"§1 pre-flight readiness audit requires all readiness checks passed & checked (checked={sec1_checked}, unchecked={sec1_unchecked}).",
                    fix_hint="Verify all pre-flight checks (tests, reproducible profiling/benchmark, clean Git isolation) and check '- [x]' for each.",
                ),
                *md_out.warnings,
            ),
        )

    if sec3_checked < 1:
        return PlanGateResult(
            status="FAIL",
            files=("perf_charter.md",),
            issues=(
                PlanGateIssue(
                    file="perf_charter.md",
                    category="STOP_CONDITION",
                    message="§3 requires at least 1 checked stop condition before launching code.perf-run.",
                    fix_hint="Check at least one stop condition (time cap, round cap, convergence cap, or target metric) in §3.",
                ),
                *md_out.warnings,
            ),
        )

    return _finalize_dual_verdict_signoff(
        filename="perf_charter.md",
        sec4_clean=sec4_clean,
        any_box_re=_PERF_ANY_LAUNCH_BOX_RE,
        positive_checked=launch_checked,
        missing_message="§4 launch sign-off checkboxes ('[LAUNCH AUTHORIZED]' / '[PREFLIGHT FAILED/ABORTED]' or '[授權啟動]' / '[自檢未過／中止]') are missing.",
        missing_fix_hint=f"Restore the §4 sign-off checkboxes from {_format_template_ref(ctx, 'perf_charter.tmpl.md')}.",
        wait_summary="前置自檢與契約備妥，待開發者 §4 啟動簽核",
        wait_message="Pre-flight readiness audit and charter passed; awaiting developer §4 launch sign-off.",
        wait_fix_hint="Review §1-§3 with developer and check '[LAUNCH AUTHORIZED]'/'[PREFLIGHT FAILED/ABORTED]' (or '[授權啟動]'/'[自檢未過／中止]') in §4.",
        pass_summary="效能閉環前置自檢全過並獲開發者啟動簽核",
        warnings=md_out.warnings,
    )


def _has_perf_experiment_row(sec1_text: str) -> bool:
    """Return True if §1 table has >=1 KEEP/REVERT/Exit B verdict cell or explicit all-Exit-B note."""
    cleaned = _strip_fences_and_comments(sec1_text)
    non_table_lines: list[str] = []
    for raw_ln in cleaned.splitlines():
        stripped = raw_ln.strip()
        if not stripped or stripped.startswith(">"):
            continue
        if stripped.startswith("|") and stripped.endswith("|") and len(stripped) > 2:
            cells = [c.strip() for c in _UNESCAPED_PIPE_RE.split(stripped[1:-1])]
            if len(cells) >= 2:
                if all(_TABLE_SEP_CELL_RE.match(c) is not None for c in cells if c):
                    continue
                if (
                    "輪次" in cells[0]
                    or cells[0].lower() in ("round", "iter", "iteration")
                    or any("裁決" in c or c.lower() == "verdict" for c in cells)
                ):
                    continue
                for cell in cells:
                    norm = cell.strip().strip("`*_[] ").strip()
                    if _PERF_VERDICT_CELL_RE.match(norm) is not None:
                        return True
                continue
        non_table_lines.append(stripped)
    return _PERF_ALL_EXIT_B_RE.search("\n".join(non_table_lines)) is not None


def run_gate_perf_run(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify code.perf-run dual carriers (experiment_log.md & deferred_audit.md) and §3 stop declaration."""
    log_uri = req.plan_dir.join("experiment_log.md")
    audit_uri = req.plan_dir.join("deferred_audit.md")
    log_exists = ctx.vfs.exists(log_uri)
    audit_exists = ctx.vfs.exists(audit_uri)

    if not log_exists and not audit_exists:
        return PlanGateResult(status="NOT_STARTED")
    if not audit_exists:
        return PlanGateResult(
            status="FAIL",
            files=("experiment_log.md",),
            issues=(
                PlanGateIssue(
                    file="deferred_audit.md",
                    category="COMPANION",
                    message="Missing required companion 'deferred_audit.md' alongside 'experiment_log.md'.",
                    fix_hint=f"Create 'deferred_audit.md' from {_format_template_ref(ctx, 'perf_deferred_audit.tmpl.md')} (record Exit B items or explicit '無待審計項目').",
                ),
            ),
        )
    if not log_exists:
        return PlanGateResult(
            status="FAIL",
            files=("deferred_audit.md",),
            issues=(
                PlanGateIssue(
                    file="experiment_log.md",
                    category="COMPANION",
                    message="Missing required 'experiment_log.md' alongside 'deferred_audit.md'.",
                    fix_hint=f"Create 'experiment_log.md' from {_format_template_ref(ctx, 'perf_experiment_log.tmpl.md')} with Step 0 baseline and iteration rows.",
                ),
            ),
        )

    is_sub = _is_sub_plan_dir(req.plan_dir)
    audit_out, audit_errs = _call_verify_md(ctx, audit_uri, "perf_deferred_audit.tmpl.md", is_sub_plan=is_sub)
    if audit_errs or audit_out is None:
        return PlanGateResult(status="FAIL", files=("experiment_log.md", "deferred_audit.md"), issues=audit_errs)
    if audit_out.issues:
        return PlanGateResult(
            status="FAIL",
            files=("experiment_log.md", "deferred_audit.md"),
            issues=(*audit_out.issues, *audit_out.warnings),
        )

    log_out, log_errs = _call_verify_md(ctx, log_uri, "perf_experiment_log.tmpl.md", is_sub_plan=is_sub)
    if log_errs or log_out is None:
        return PlanGateResult(status="FAIL", files=("experiment_log.md", "deferred_audit.md"), issues=log_errs)

    log_text = ctx.vfs.read_text(log_uri)
    sec3_span = _find_h2_section_span(log_text, _PERF_SEC3_H2_RE)
    sec3_ph_issues: list[PlanGateIssue] = []
    hard_issues: list[PlanGateIssue] = []
    for iss in log_out.issues:
        in_sec3 = (
            sec3_span is not None
            and iss.line is not None
            and iss.line >= sec3_span[0]
            and (sec3_span[1] is None or iss.line < sec3_span[1])
        )
        if iss.category == "PLACEHOLDER" and in_sec3:
            sec3_ph_issues.append(iss)
        else:
            hard_issues.append(iss)

    warnings = (*log_out.warnings, *audit_out.warnings)
    if hard_issues:
        return PlanGateResult(
            status="FAIL",
            files=("experiment_log.md", "deferred_audit.md"),
            issues=(*hard_issues, *warnings),
        )

    if not _meaningful_section_lines(log_out.section_bodies.get("0", "")):
        return PlanGateResult(
            status="FAIL",
            files=("experiment_log.md", "deferred_audit.md"),
            issues=(
                PlanGateIssue(
                    file="experiment_log.md",
                    category="EMPTY",
                    message="§0 Step 0 baseline and hotspot inventory is empty.",
                    fix_hint="Record isolated branch, baseline benchmark metrics, and hotspot profile in §0.",
                ),
                *warnings,
            ),
        )

    if not _has_perf_experiment_row(log_out.section_bodies.get("1", "")):
        return PlanGateResult(
            status="FAIL",
            files=("experiment_log.md", "deferred_audit.md"),
            issues=(
                PlanGateIssue(
                    file="experiment_log.md",
                    category="EXPERIMENT_LOG",
                    message="§1 iteration summary table must contain at least one KEEP or REVERT row (or explicit all-Exit-B convergence note).",
                    fix_hint="Add at least one completed KEEP/REVERT experiment row in §1 of experiment_log.md.",
                ),
                *warnings,
            ),
        )

    sec3_lines = _meaningful_section_lines(log_out.section_bodies.get("3", ""))
    sec3_text = "\n".join(sec3_lines)
    if sec3_ph_issues or not sec3_lines or _PERF_PENDING_STOP_RE.search(sec3_text) is not None:
        return PlanGateResult(
            status="IN_PROGRESS",
            summary="效能閉環實驗進行中，尚未宣告 §3 停機原因",
            files=("experiment_log.md", "deferred_audit.md"),
            issues=(
                PlanGateIssue(
                    file="experiment_log.md",
                    category="LOOP_ACTIVE",
                    message="§3 stop-reason declaration is still blank or pending; performance loop remains in progress.",
                    fix_hint="Continue iterations until a charter stop condition triggers, then write the concrete stop reason in §3.",
                    severity="INFO",
                ),
                *warnings,
            ),
        )

    return PlanGateResult(
        status="PASS",
        summary="效能閉環實驗完成並已宣告停機收官",
        files=("experiment_log.md", "deferred_audit.md"),
        issues=warnings,
    )


def _has_unresolved_regression_marker(text: str) -> bool:
    if _PERF_NONZERO_FAIL_RE.search(text) is not None:
        return True
    scrubbed = _PYTHON_W_FLAG_RE.sub("", _PERF_ZERO_FAIL_RE.sub("", text))
    return _SEC2_BAD_STATUS_RE.search(scrubbed) is not None


def _verify_perf_review_sec1(sec1_text: str) -> Optional[str]:
    """Ensure §1 final regression evidence has >=1 real entry and zero unresolved Pending/Failed/Error markers."""
    lines = _meaningful_section_lines(sec1_text)
    if not lines:
        return "§1 final regression verification evidence is empty."
    evidence_count = 0
    status_col_indices: Optional[tuple[int, ...]] = None
    in_table_body = False
    n_lines = len(lines)
    for line_idx, ln in enumerate(lines):
        if ln.startswith("|") and ln.endswith("|") and len(ln) > 2:
            cells = [c.strip() for c in _UNESCAPED_PIPE_RE.split(ln[1:-1])]
            if all(_TABLE_SEP_CELL_RE.match(c) is not None for c in cells if c):
                in_table_body = True
                continue
            if not in_table_body:
                next_is_sep = False
                if line_idx + 1 < n_lines:
                    nxt = lines[line_idx + 1]
                    if nxt.startswith("|") and nxt.endswith("|") and len(nxt) > 2:
                        nxt_cells = [c.strip() for c in _UNESCAPED_PIPE_RE.split(nxt[1:-1])]
                        next_is_sep = all(_TABLE_SEP_CELL_RE.match(c) is not None for c in nxt_cells if c)
                is_header = next_is_sep or (
                    any(h in ln for h in ("執行狀態", "測試編號"))
                    or (bool(cells) and cells[0].lower() in ("id", "check", "suite", "module", "模組", "項目"))
                )
                if is_header:
                    matched_cols = tuple(
                        idx for idx, hdr in enumerate(cells) if _PERF_STATUS_COL_HEADER_RE.search(hdr) is not None
                    )
                    status_col_indices = matched_cols if matched_cols else None
                    continue
                in_table_body = True
            if any(c.strip().strip("-— ") for c in cells):
                evidence_count += 1
            for idx, cell in enumerate(cells):
                val = cell.strip().strip("`*_[] ").strip()
                if not val:
                    continue
                if _PERF_NONZERO_FAIL_RE.search(val) is not None:
                    return f"§1 final regression evidence contains unresolved status cell '{val}'."
                check_status_word = status_col_indices is None or idx in status_col_indices
                if check_status_word and _has_unresolved_regression_marker(val):
                    return f"§1 final regression evidence contains unresolved status cell '{val}'."
            continue
        in_table_body = False
        status_col_indices = None
        if _EMPTY_FIELD_LINE_RE.match(ln) is not None:
            continue
        evidence_count += 1
        if _PERF_NONZERO_FAIL_RE.search(ln) is not None:
            return f"§1 final regression evidence contains unresolved Pending/Failed status: '{ln}'."
        if _has_unresolved_regression_marker(ln):
            return f"§1 final regression evidence contains unresolved Pending/Failed status: '{ln}'."
    if evidence_count == 0:
        return "§1 final regression verification evidence has no concrete test results or data rows."
    return None


def _find_residual_temp_loop_goal_files(ctx: TaskContext) -> tuple[str, ...]:
    """Scan standard project root host entry files for unremoved YSCB_TEMP_LOOP_GOAL blocks."""
    hits: list[str] = []
    for filename in _PERF_HOST_ENTRY_CANDIDATES:
        uri = SemanticUri("project", filename)
        try:
            st = ctx.vfs.stat(uri)
            if not st.exists or st.is_dir:
                continue
            text = ctx.vfs.read_text(uri)
        except (YscbError, OSError):
            continue
        if _PERF_TEMP_GOAL_ANCHOR_RE.search(text) is not None:
            hits.append(filename)
    return tuple(hits)


def run_gate_perf_review(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify code.perf-review temp-goal cleanup, perf_summary.md regression evidence, gains summary, and §4 sign-off."""
    _summary_uri, md_out, early = _verify_single_doc(ctx, req, "perf_summary.md", "perf_summary.tmpl.md")
    if early is not None or md_out is None:
        return early if early is not None else PlanGateResult(status="FAIL", files=("perf_summary.md",))

    residual_goal_files = _find_residual_temp_loop_goal_files(ctx)
    if residual_goal_files:
        joined = ", ".join(residual_goal_files)
        return PlanGateResult(
            status="FAIL",
            files=("perf_summary.md",),
            issues=(
                PlanGateIssue(
                    file=residual_goal_files[0],
                    category="TEMP_GOAL_RESIDUAL",
                    message=f"Temporary loop goal anchor '{_PERF_TEMP_GOAL_MARKER}' is still present in host entry file(s): {joined}.",
                    fix_hint="Remove the temporary 'YSCB_TEMP_LOOP_GOAL' block from the host entry file(s) before final code.perf-review verification.",
                ),
                *md_out.warnings,
            ),
        )

    sec1_err = _verify_perf_review_sec1(md_out.section_bodies.get("1", ""))
    if sec1_err is not None:
        return PlanGateResult(
            status="FAIL",
            files=("perf_summary.md",),
            issues=(
                PlanGateIssue(
                    file="perf_summary.md",
                    category="REGRESSION_EVIDENCE",
                    message=sec1_err,
                    fix_hint="Run full regression suite and record passing results with zero Pending/Failed markers in §1.",
                ),
                *md_out.warnings,
            ),
        )

    if not _meaningful_section_lines(md_out.section_bodies.get("2", "")):
        return PlanGateResult(
            status="FAIL",
            files=("perf_summary.md",),
            issues=(
                PlanGateIssue(
                    file="perf_summary.md",
                    category="EMPTY",
                    message="§2 cumulative quantitative performance summary is empty.",
                    fix_hint="Record total rounds, KEEP/REVERT counts, baseline-vs-final speedup, and KEEP commit list in §2.",
                ),
                *md_out.warnings,
            ),
        )

    sec4_clean = _strip_fences_and_comments(md_out.section_bodies.get("4", ""))
    approved_checked = _PERF_REVIEW_PASS_RE.search(sec4_clean) is not None
    rejected_checked = _PERF_REVIEW_REJECT_RE.search(sec4_clean) is not None
    any_sec4_checked = _CHECKED_BOX_RE.search(sec4_clean) is not None

    early_signoff = _evaluate_dual_verdict_checked_errors(
        filename="perf_summary.md",
        positive_checked=approved_checked,
        negative_checked=rejected_checked,
        any_checked=any_sec4_checked,
        pos_label="[ACCEPTED] / [驗收通過]",
        neg_label="[REWORK REQUIRED] / [退回重修]",
        neg_category="REVIEW_REJECTED",
        neg_message="Developer selected '[REWORK REQUIRED]' / '[退回重修]' in §4; rework required before acceptance.",
        neg_fix_hint="Address developer review feedback, re-run full regression, and re-submit perf_summary.md.",
        warnings=md_out.warnings,
    )
    if early_signoff is not None:
        return early_signoff

    return _finalize_dual_verdict_signoff(
        filename="perf_summary.md",
        sec4_clean=sec4_clean,
        any_box_re=_PERF_ANY_REVIEW_BOX_RE,
        positive_checked=approved_checked,
        missing_message="§4 acceptance sign-off checkboxes ('[ACCEPTED]' / '[REWORK REQUIRED]' or '[驗收通過]' / '[退回重修]') are missing.",
        missing_fix_hint=f"Restore the §4 sign-off checkboxes from {_format_template_ref(ctx, 'perf_summary.tmpl.md')}.",
        wait_summary="最終全量回歸與成果總結備妥，待開發者 §4 驗收簽核",
        wait_message="Final regression verification and summary passed; awaiting developer §4 acceptance sign-off.",
        wait_fix_hint="Confirm regression results and Exit B disposition with developer, then check '[ACCEPTED]'/'[REWORK REQUIRED]' (or '[驗收通過]'/'[退回重修]') in §4.",
        pass_summary="效能閉環全量回歸與量化成果已獲開發者驗收通過",
        warnings=md_out.warnings,
    )
