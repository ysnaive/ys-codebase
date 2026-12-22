"""Nine pure-SDK read-only plan gate implementations for agents-workflow-coding 2.0."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Final, Optional

from core.surface.sdk import SemanticUri, TaskContext
from yscb.agents_workflow.sdk import (
    AW_VERIFY_MARKDOWN_REF,
    PlanGateIssue,
    PlanGateRequest,
    PlanGateResult,
    VerifyMarkdownInput,
    VerifyMarkdownOutput,
    extract_active_requirement_ids,
)

_AUTO_CARRIER_RE: Final[re.Pattern[str]] = re.compile(r"^P(\d{2})-(\d{2})_auto\.md$")
_R_FILE_RE: Final[re.Pattern[str]] = re.compile(r"^R\d{2,}_.+\.md$")
_TEST_CASE_ID_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:FT|ET|RT)-\d{2,}\b")
_UNESCAPED_PIPE_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\\)\|")
_TABLE_SEP_CELL_RE: Final[re.Pattern[str]] = re.compile(r"^:?-{2,}:?$")
_SEC2_BAD_STATUS_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:pending|failed|fail|error)\b", re.IGNORECASE)
_SEC2_PASS_STATUS_RE: Final[re.Pattern[str]] = re.compile(r"(?:\b(?:passed|pass|ok)\b|通過)", re.IGNORECASE)
_CHECKED_UX_VERDICT_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*[-*]\s+\[[xX]\].*\[(?:測試通過|跳過/免測)\]",
    re.MULTILINE,
)
_MAJOR_OR_CRITICAL_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:Major|Critical)\b", re.IGNORECASE)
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
) -> tuple[Optional[VerifyMarkdownOutput], tuple[PlanGateIssue, ...]]:
    out = ctx.call(
        AW_VERIFY_MARKDOWN_REF,
        VerifyMarkdownInput(
            file_uri=file_uri,
            template_uri=SemanticUri("template", template_name),
            is_sub_plan=is_sub_plan,
            section_heading_prefix=section_prefix,
            check_portability=True,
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


def _extract_p01_text(ctx: TaskContext, req: PlanGateRequest) -> tuple[Optional[str], Optional[str]]:
    p01_files = next((s.files for s in req.ledger_steps if s.action_id == "code.P01" and s.files), ())
    if p01_files:
        u = req.plan_dir.join(p01_files[0])
        if ctx.vfs.exists(u):
            return (p01_files[0], ctx.vfs.read_text(u))
    car = _resolve_phase_carrier(ctx, req.plan_dir, 1)
    if car.status == "OK":
        return (car.filename, ctx.vfs.read_text(req.plan_dir.join(car.filename)))
    return (None, None)


def _check_backprop_deviations(filename: str, text: str) -> tuple[PlanGateIssue, ...]:
    """Require explicit '已回寫' annotation on every Major/Critical deviation table row."""
    issues: list[PlanGateIssue] = []
    for line_no, raw_ln in enumerate(text.splitlines(), start=1):
        stripped = raw_ln.strip()
        if not stripped.startswith("|") or stripped.startswith("| :---") or "偏差等級" in stripped:
            continue
        if _MAJOR_OR_CRITICAL_RE.search(stripped) is not None and "已回寫" not in stripped:
            issues.append(
                PlanGateIssue(
                    file=filename,
                    category="BACKPROP",
                    message="Major/Critical implementation deviation row is missing explicit '已回寫' sync confirmation.",
                    fix_hint="Back-propagate the architectural/API change to P02/P03 (or §2/§3) and mark '已回寫' in the deviation row.",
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


def run_gate_p02(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify P02 architecture plan; split mode enforces companion P06_test_plan.md draft."""
    car, md_out, early = _verify_phase_carrier(ctx, req, 2)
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
                        message="Split-mode P02 requires companion 'P06_test_plan.md' test draft.",
                        fix_hint="Initialize 'P06_test_plan.md' from template://P06_test_plan.tmpl.md alongside P02.",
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


def _verify_p06_sec2_execution_log(sec2_text: str) -> Optional[str]:
    """Validate P06 §2 execution log table status column (2nd cell) or non-table pass evidence."""
    stripped_all = sec2_text.strip()
    if not stripped_all:
        return "§2 automated test execution log is empty."

    table_data_rows = 0
    pass_rows = 0
    bad_rows: list[str] = []
    prose_lines: list[str] = []
    in_fence = False

    for raw_ln in stripped_all.splitlines():
        stripped = raw_ln.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if stripped.startswith("|") and stripped.endswith("|") and len(stripped) > 2:
            cells = [c.strip() for c in _UNESCAPED_PIPE_RE.split(stripped[1:-1])]
            if len(cells) >= 2:
                if all(_TABLE_SEP_CELL_RE.match(c) is not None for c in cells if c):
                    continue
                first_low = cells[0].lower()
                second_low = cells[1].lower()
                if "測試編號" in cells[0] or "執行狀態" in cells[1] or first_low in ("id", "test id") or second_low == "status":
                    continue
                table_data_rows += 1
                status_val = cells[1].strip().strip("`*_[] ").strip()
                if _SEC2_BAD_STATUS_RE.search(status_val) is not None:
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
    return None


def run_gate_p06(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify P06 test matrix, §2 execution log, 1:1 traceability, and §3 binary UX sign-off."""
    test_uri = req.plan_dir.join("P06_test_plan.md")
    if not ctx.vfs.exists(test_uri):
        return PlanGateResult(status="NOT_STARTED")
    md_out, call_errs = _call_verify_md(
        ctx,
        test_uri,
        "P06_test_plan.tmpl.md",
        is_sub_plan=_is_sub_plan_dir(req.plan_dir),
    )
    if call_errs or md_out is None:
        return PlanGateResult(status="FAIL", files=("P06_test_plan.md",), issues=call_errs)
    if md_out.issues:
        return PlanGateResult(status="FAIL", files=("P06_test_plan.md",), issues=(*md_out.issues, *md_out.warnings))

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
        return PlanGateResult(
            status="IN_PROGRESS",
            summary="自動化測試與追溯通過，待開發者驗收簽核",
            files=("P06_test_plan.md",),
            status_label="WAITING_APPROVAL",
            issues=(
                PlanGateIssue(
                    file="P06_test_plan.md",
                    category="SIGN_OFF",
                    message="Automated tests and traceability passed; awaiting developer §3 UX sign-off.",
                    fix_hint="Confirm UX result ('[測試通過]' or '[跳過/免測]') and check off '- [x]' in §3.",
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
                    message="§3 sign-off is checked without explicit '[測試通過]' or '[跳過/免測]' on the checked line.",
                    fix_hint="Include '[測試通過]' or '[跳過/免測]' on the checked '- [x]' line in §3.",
                ),
            ),
        )

    return PlanGateResult(status="PASS", summary="自動化測試與實機驗收守門", files=("P06_test_plan.md",), issues=md_out.warnings)


def run_gate_p07(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify P07 walkthrough and 2-tier documentation alignment (docs/ + Docstrings; no global CHANGELOG.md)."""
    wt_uri = req.plan_dir.join("P07_walkthrough.md")
    if not ctx.vfs.exists(wt_uri):
        return PlanGateResult(status="NOT_STARTED")
    md_out, call_errs = _call_verify_md(
        ctx,
        wt_uri,
        "P07_walkthrough.tmpl.md",
        is_sub_plan=_is_sub_plan_dir(req.plan_dir),
    )
    if call_errs or md_out is None:
        return PlanGateResult(status="FAIL", files=("P07_walkthrough.md",), issues=call_errs)
    if md_out.issues:
        return PlanGateResult(status="FAIL", files=("P07_walkthrough.md",), issues=(*md_out.issues, *md_out.warnings))
    if md_out.unchecked_count > 0:
        return PlanGateResult(
            status="IN_PROGRESS",
            summary=f"結案檢查進行中（尚餘 {md_out.unchecked_count} 項未勾選）",
            files=("P07_walkthrough.md",),
        )
    return PlanGateResult(status="PASS", summary="完工總結與雙層文檔結案", files=("P07_walkthrough.md",), issues=md_out.warnings)


def _find_research_file(ctx: TaskContext, req: PlanGateRequest) -> Optional[str]:
    if req.param is not None:
        for st in reversed(req.ledger_steps):
            if st.action_id == "aw.research_frame" and st.param == req.param and st.files:
                return st.files[0]
        topic = req.param.strip()
        if topic and ctx.vfs.exists(req.plan_dir):
            clean_t = re.sub(r"[^a-zA-Z0-9_-]+", "_", topic).strip("_")
            for ent in sorted(ctx.vfs.iter_entries(req.plan_dir, recursive=False), key=lambda u: u.name):
                if ent.name.startswith("R") and ent.name.endswith(f"_{clean_t}.md"):
                    return ent.name
        return None

    # Parameterless fallback (e.g. `code.research` invoked without `@topic`)
    cur_idx = next((i for i, st in enumerate(req.ledger_steps) if st.instance_id == req.instance_id), len(req.ledger_steps))
    for st in reversed(req.ledger_steps[:cur_idx]):
        if st.action_id == "aw.research_frame" and st.files:
            for fn in st.files:
                if fn.startswith("R") and fn.endswith(".md"):
                    return fn
    for st in reversed(req.ledger_steps):
        if st.action_id == "aw.research_frame" and st.files:
            for fn in st.files:
                if fn.startswith("R") and fn.endswith(".md"):
                    return fn
    if ctx.vfs.exists(req.plan_dir):
        disk_r = [
            ent.name
            for ent in sorted(ctx.vfs.iter_entries(req.plan_dir, recursive=False), key=lambda u: u.name)
            if _R_FILE_RE.match(ent.name) is not None
        ]
        if len(disk_r) == 1:
            return disk_r[0]
    return None


def _verify_research_subsection(
    ctx: TaskContext,
    req: PlanGateRequest,
    *,
    section_key: str,
    required_heading_hint: str,
    pass_summary: str,
) -> PlanGateResult:
    fname = _find_research_file(ctx, req)
    if fname is None:
        return PlanGateResult(status="NOT_STARTED")
    r_uri = req.plan_dir.join(fname)
    if not ctx.vfs.exists(r_uri):
        return PlanGateResult(status="NOT_STARTED")
    md_out, call_errs = _call_verify_md(
        ctx,
        r_uri,
        "RXX_research_report.tmpl.md",
        is_sub_plan=_is_sub_plan_dir(req.plan_dir),
        section_prefix=f"{section_key}.",
    )
    if call_errs or md_out is None:
        return PlanGateResult(status="FAIL", files=(fname,), issues=call_errs)
    if md_out.issues:
        return PlanGateResult(status="FAIL", files=(fname,), issues=(*md_out.issues, *md_out.warnings))
    body = md_out.section_bodies.get(section_key, "")
    if required_heading_hint not in body:
        return PlanGateResult(
            status="FAIL",
            files=(fname,),
            issues=(
                PlanGateIssue(
                    file=fname,
                    category="RESEARCH_SUBSECTION",
                    message=f"Section §{section_key} of '{fname}' is missing required subsection '{required_heading_hint}'.",
                    fix_hint=f"Add a '### {required_heading_hint}' subsection with concrete evidence inside §{section_key}.",
                ),
            ),
        )
    return PlanGateResult(status="PASS", summary=pass_summary, files=(fname,), issues=md_out.warnings)


def run_gate_r_verify_api(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify code.research §2 includes verified internal/external API & source baseline evidence."""
    return _verify_research_subsection(
        ctx,
        req,
        section_key="2",
        required_heading_hint="API",
        pass_summary="完成內外部實際 API 與源碼基線核實",
    )


def run_gate_r_impact(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Verify code.research §4 includes architecture compatibility & caller impact assessment."""
    return _verify_research_subsection(
        ctx,
        req,
        section_key="4",
        required_heading_hint="衝擊",
        pass_summary="完成架構相容性與呼叫端衝擊預檢",
    )
