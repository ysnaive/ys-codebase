"""Built-in generic (scaffold_outputs/check_outputs) and 20 domain-agnostic aw.* plan hook @tasks."""

from __future__ import annotations

import re
from typing import Final, Optional

from core.surface.sdk import ErrorCode, SemanticUri, TaskContext, YscbError
from yscb.agents_workflow.sdk import (
    AwConfig,
    PlanGateIssue,
    PlanGateRequest,
    PlanGateResult,
    PlanPrepareRequest,
    PlanPrepareResult,
    PlanResumeRequest,
    PlanResumeResult,
    VerifyMarkdownInput,
)

from .ast_adapter import (
    MarkdownRegionItem,
    extract_html_comment_byte_spans,
    query_markdown_regions_chunked,
)
from .markdown_verifier import (
    _PLACEHOLDER_RE,
    _collect_excluded_code_spans,
    _line_byte_starts,
    _match_overlaps_code,
    _overlaps_any,
    verify_markdown_document,
)
from .plan_ledger import (
    PLAN_LEDGER_FILENAME,
    classify_plan_state,
    normalize_single_frontier,
    parse_plan_ledger,
    utc_now_label,
)

_REV_NUM_RE: Final[re.Pattern[str]] = re.compile(r"^REV-(\d+)$")
_SEQ_NUM_RE: Final[re.Pattern[str]] = re.compile(r"^(\d+)$")
_R_FILE_RE: Final[re.Pattern[str]] = re.compile(r"^R(\d{2,})_(.+)\.md$")
_SUB_DIR_SLUG_RE: Final[re.Pattern[str]] = re.compile(r"^sub_(\d{2})_(.+)$")
_SLUG_CLEAN_RE: Final[re.Pattern[str]] = re.compile(r"[^a-zA-Z0-9_-]+")
_TODO_NUM_RE: Final[re.Pattern[str]] = re.compile(r"^(?:TODO-)?(\d+)$")
_UNCHECKED_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s+\[ \]\s+", re.MULTILINE)
_CHECKED_BOX_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s+\[[xX]\]\s+", re.MULTILINE)
_EMPTY_FIELD_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s+\*\*([^*]+)\*\*[：:]\s*$")
_TABLE_SEP_CELL_RE: Final[re.Pattern[str]] = re.compile(r"^:?-{2,}:?$")
_DI_ID_RE: Final[re.Pattern[str]] = re.compile(r"\bDI-\d{2,}\b")
_FENCE_OPEN_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]*(`{3,}|~{3,})([^\n]*)$")
_HTML_COMMENT_STRIP_RE: Final[re.Pattern[str]] = re.compile(r"<!--.*?-->", re.DOTALL)


def _update_fence_state(
    raw_ln: str,
    active_fence: Optional[tuple[str, int]],
) -> tuple[Optional[tuple[str, int]], bool]:
    """Track CommonMark code fences by (char, min_len) with CRLF tolerance."""
    stripped = raw_ln.strip()
    if active_fence is None:
        m = _FENCE_OPEN_RE.match(raw_ln)
        if m is None:
            return (None, False)
        marker, info = m.group(1), m.group(2)
        if marker[0] == "`" and "`" in info:
            return (None, False)
        return ((marker[0], len(marker)), True)
    f_char, f_len = active_fence
    if stripped and len(stripped) >= f_len and all(ch == f_char for ch in stripped):
        return (None, True)
    return (active_fence, False)


def _strip_fenced_blocks(text: str) -> str:
    """Strip CommonMark fenced code blocks line-by-line preserving non-fenced text."""
    out: list[str] = []
    fence: Optional[tuple[str, int]] = None
    for raw_ln in text.splitlines(keepends=True):
        fence, is_fence_ln = _update_fence_state(raw_ln, fence)
        if is_fence_ln or fence is not None:
            continue
        out.append(raw_ln)
    return "".join(out)
_NO_DEFERRED_ONLY_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:[-*]\s+)?(?:\*\*[^*]+\*\*[：:]\s*)?(?:無延後議題|無待審計項目|無|no deferred issues?|no pending items?|none|n/a)[。.\s]*$",
    re.IGNORECASE,
)


def _scan_placeholders_and_comments(
    ctx: TaskContext,
    filename: str,
    text: str,
) -> tuple[PlanGateIssue, ...]:
    """Scan Markdown text for residual HTML comments and placeholders while excluding code spans/blocks."""
    key = f"__scan_{filename}__"
    regions_map = query_markdown_regions_chunked(ctx, (MarkdownRegionItem(path=key, content=text),))
    doc_regions = regions_map[key].regions
    doc_bytes = text.encode("utf-8")
    code_spans = _collect_excluded_code_spans(doc_regions)
    line_starts = _line_byte_starts(doc_bytes)
    issues: list[PlanGateIssue] = []

    for c_start, c_end in extract_html_comment_byte_spans(doc_bytes, doc_regions):
        if _overlaps_any(c_start, c_end, code_spans):
            continue
        line_no = doc_bytes[:c_start].count(b"\n") + 1
        issues.append(
            PlanGateIssue(
                file=filename,
                category="HTML_COMMENT",
                message="Residual HTML comment ('<!-- ... -->') found outside code blocks.",
                fix_hint=f"Remove template instructional HTML comments in {filename}.",
                line=line_no,
            )
        )

    for idx, line in enumerate(text.splitlines()):
        lb = line_starts[idx] if idx < len(line_starts) else len(doc_bytes)
        for m_ph in _PLACEHOLDER_RE.finditer(line):
            if _match_overlaps_code(line, lb, m_ph, code_spans):
                continue
            issues.append(
                PlanGateIssue(
                    file=filename,
                    category="PLACEHOLDER",
                    message=f"Unreplaced template placeholder '{m_ph.group(0)}' on line {idx + 1}.",
                    fix_hint=f"Replace all template placeholders in {filename}.",
                    line=idx + 1,
                )
            )
    return tuple(issues)


def _read_template_or_fallback(ctx: TaskContext, template_uri_str: Optional[str], fallback_body: str) -> str:
    if template_uri_str:
        try:
            u = SemanticUri.parse(template_uri_str)
            if ctx.vfs.exists(u):
                return ctx.vfs.read_text(u)
        except ValueError:
            pass
    return fallback_body


def _substitute_param(pattern: str, param: Optional[str]) -> str:
    return pattern.replace("{param}", param) if param is not None else pattern


def run_scaffold_outputs(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult:
    """Generic prepare hook: require param if path uses {param}, scaffold missing files from templates."""
    needs_param = any("{param}" in out.path for out in req.outputs)
    if needs_param and not req.raw_param:
        return PlanPrepareResult(
            issues=(
                PlanGateIssue(
                    file=req.step_id,
                    category="MISSING_PARAM",
                    message=f"Step '{req.step_id}' requires an instance parameter '@<param>'.",
                    fix_hint=f"Pass '{req.step_id}@<param>' when running plan new/add/insert.",
                ),
            )
        )
    bound_files: list[str] = []
    for out in req.outputs:
        fname = _substitute_param(out.path, req.raw_param)
        file_uri = req.plan_dir.join(fname)
        if not ctx.vfs.exists(file_uri) and out.template:
            tmpl_text = _read_template_or_fallback(
                ctx,
                out.template,
                f"# {fname}\n\n> 建立日期：{utc_now_label()}\n> 狀態帳本：[plan.md](./plan.md)\n\n## 1. 內容\n\n- [ ] 待辦項\n",
            )
            ctx.vfs.write_text(file_uri, tmpl_text)
        bound_files.append(fname)
    return PlanPrepareResult(resolved_param=req.raw_param, files=tuple(bound_files))


def run_check_outputs(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Generic gate hook: verify every declared output file exists, matches template, and closes checkboxes."""
    bound_files: list[str] = []
    all_issues: list[PlanGateIssue] = []
    all_warnings: list[PlanGateIssue] = []
    total_unchecked = 0
    for out in req.outputs:
        fname = _substitute_param(out.path, req.param)
        bound_files.append(fname)
        file_uri = req.plan_dir.join(fname)
        if not ctx.vfs.exists(file_uri):
            return PlanGateResult(status="NOT_STARTED", files=tuple(bound_files))
        if out.template:
            t_uri = SemanticUri.parse(out.template)
            if ctx.vfs.exists(t_uri):
                md_out = verify_markdown_document(
                    ctx,
                    VerifyMarkdownInput(file_uri=file_uri, template_uri=t_uri),
                )
                all_issues.extend(md_out.issues)
                all_warnings.extend(md_out.warnings)
                total_unchecked += md_out.unchecked_count
                continue
        raw_txt = ctx.vfs.read_text(file_uri)
        total_unchecked += len(_UNCHECKED_RE.findall(raw_txt))

    if all_issues:
        return PlanGateResult(status="FAIL", files=tuple(bound_files), issues=(*all_issues, *all_warnings))
    if total_unchecked > 0:
        return PlanGateResult(
            status="IN_PROGRESS",
            summary=f"尚餘 {total_unchecked} 項待辦未勾選",
            files=tuple(bound_files),
            issues=tuple(all_warnings),
        )
    return PlanGateResult(status="PASS", files=tuple(bound_files), issues=tuple(all_warnings))


def run_prepare_discuss(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult:
    """Prepare aw.discuss: default param='init' and scaffold discuss_{param}.md."""
    resolved = req.raw_param or "init"
    fname = f"discuss_{resolved}.md"
    file_uri = req.plan_dir.join(fname)
    if not ctx.vfs.exists(file_uri):
        tmpl_uri = req.outputs[0].template if req.outputs else "aw.template://discuss.tmpl.md"
        body = _read_template_or_fallback(
            ctx,
            tmpl_uri,
            (
                f"# 目標對齊與決策討論 ({resolved})\n\n"
                f"> 建立日期：{utc_now_label()}\n"
                "> 狀態帳本：[plan.md](./plan.md)\n\n"
                "## 1. 背景與目標\n\n- 待補充\n\n"
                "## 2. 決策紀錄 (DR)\n\n- [ ] 確認核心決策與排除邊界\n"
            ),
        )
        ctx.vfs.write_text(file_uri, body)
    return PlanPrepareResult(resolved_param=resolved, summary="目標對齊與決策討論", files=(fname,))


def run_check_discuss(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.discuss: verify discuss_{param}.md exists, has no placeholders, and all checkboxes checked."""
    param = req.param or "init"
    fname = f"discuss_{param}.md"
    file_uri = req.plan_dir.join(fname)
    if not ctx.vfs.exists(file_uri):
        return PlanGateResult(
            status="NOT_STARTED",
            issues=(
                PlanGateIssue(
                    fname,
                    "MISSING_FILE",
                    f"Missing discuss file '{fname}'.",
                    "Create the discuss file from template or re-run 'yscb aw plan add aw.discuss'.",
                ),
            ),
        )
    tpl_u = SemanticUri("aw.template", "discuss.tmpl.md")
    if ctx.vfs.exists(tpl_u):
        res = verify_markdown_document(
            ctx,
            VerifyMarkdownInput(file_uri=file_uri, template_uri=tpl_u, check_portability=True),
        )
        if res.issues:
            return PlanGateResult(status="FAIL", files=(fname,), issues=(*res.issues, *res.warnings))
        if res.unchecked_count > 0:
            return PlanGateResult(
                status="IN_PROGRESS",
                files=(fname,),
                status_label="WAITING_APPROVAL",
                issues=(
                    PlanGateIssue(
                        fname,
                        "CHECKLIST",
                        f"'{fname}' still has {res.unchecked_count} unchecked checklist item(s).",
                        "Confirm all discussion checkpoints with [x].",
                        severity="INFO",
                    ),
                ),
            )
        return PlanGateResult(status="PASS", summary=f"完成討論對齊（{param}）", files=(fname,), issues=res.warnings)
    text = ctx.vfs.read_text(file_uri)
    if not text.strip() or _PLACEHOLDER_RE.search(text) is not None or "待補充" in text:
        return PlanGateResult(
            status="FAIL",
            files=(fname,),
            issues=(PlanGateIssue(fname, "PLACEHOLDER", f"'{fname}' contains unresolved placeholders.", "Replace all placeholders with actual decisions."),),
        )
    if _UNCHECKED_RE.search(text) is not None:
        return PlanGateResult(
            status="IN_PROGRESS",
            files=(fname,),
            status_label="WAITING_APPROVAL",
            issues=(PlanGateIssue(fname, "CHECKLIST", f"'{fname}' still has unchecked items.", "Check off confirmed items with [x].", severity="INFO"),),
        )
    return PlanGateResult(status="PASS", summary=f"完成討論對齊（{param}）", files=(fname,))


_REV_H3_SCAN_RE: Final[re.Pattern[str]] = re.compile(r"^###\s+\[REV-(\d+)\]")
_H2_SEC1_RE: Final[re.Pattern[str]] = re.compile(r"^##\s+1(?:\.|\s|$)")
_H2_ANY_RE: Final[re.Pattern[str]] = re.compile(r"^##\s+\S")


def _scan_max_rev_in_text(text: str) -> int:
    """Scan revision_log.md outside fenced code blocks for the highest ### [REV-NN] index."""
    max_n = 0
    fence: Optional[tuple[str, int]] = None
    for raw_ln in text.splitlines():
        fence, is_fence_ln = _update_fence_state(raw_ln, fence)
        if is_fence_ln or fence is not None:
            continue
        m = _REV_H3_SCAN_RE.match(raw_ln.strip())
        if m is not None:
            max_n = max(max_n, int(m.group(1)))
    return max_n


def _insert_rev_section_in_sec1(existing: str, section_block: str) -> str:
    """Insert a new ### [REV-NN] block at the end of §1 (before any subsequent ## H2 section)."""
    lines = existing.splitlines(keepends=True)
    fence: Optional[tuple[str, int]] = None
    in_sec1 = False
    insert_idx: Optional[int] = None
    for idx, raw_ln in enumerate(lines):
        fence, is_fence_ln = _update_fence_state(raw_ln, fence)
        if is_fence_ln or fence is not None:
            continue
        stripped = raw_ln.strip()
        if not in_sec1:
            if _H2_SEC1_RE.match(stripped) is not None:
                in_sec1 = True
        elif _H2_ANY_RE.match(stripped) is not None:
            insert_idx = idx
            break
    if insert_idx is None:
        return existing.rstrip("\n") + "\n" + section_block
    # Keep any preceding horizontal rule (---) visually attached to the following H2 section.
    cut = insert_idx
    while cut > 0 and not lines[cut - 1].strip():
        cut -= 1
    if cut > 0 and lines[cut - 1].strip() in ("---", "***", "___"):
        cut -= 1
        while cut > 0 and not lines[cut - 1].strip():
            cut -= 1
    before = "".join(lines[:cut]).rstrip("\n")
    after = "".join(lines[cut:]).lstrip("\n")
    return before + "\n" + section_block + "\n" + after


def run_prepare_revision(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult:
    """Prepare aw.revision: always assign monotonic #01/#02 and append ### [REV-NN] to revision_log.md."""
    max_n = 0
    for st in req.ledger_steps:
        if st.step_id != "aw.revision":
            continue
        if st.instance_key:
            m_seq = _SEQ_NUM_RE.match(st.instance_key)
            if m_seq is not None:
                max_n = max(max_n, int(m_seq.group(1)))
                continue
        if st.param:
            m_rev = _REV_NUM_RE.match(st.param)
            if m_rev is not None:
                max_n = max(max_n, int(m_rev.group(1)))
    rev_uri = req.plan_dir.join("revision_log.md")
    existing: Optional[str] = ctx.vfs.read_text(rev_uri) if ctx.vfs.exists(rev_uri) else None
    if existing is not None:
        max_n = max(max_n, _scan_max_rev_in_text(existing))
    key = f"{max_n + 1:02d}"
    resolved_param = req.raw_param.strip() if (req.raw_param and req.raw_param.strip()) else None
    tpl_u = SemanticUri("aw.template", "revision_log.tmpl.md")
    tpl_text = ctx.vfs.read_text(tpl_u) if ctx.vfs.exists(tpl_u) else None
    ref_text = tpl_text if tpl_text is not None else existing
    is_en_tpl = ref_text is not None and re.search(r"[\u4e00-\u9fff]", ref_text) is None
    if is_en_tpl:
        heading = f"### [REV-{key}] {resolved_param}" if resolved_param else f"### [REV-{key}] Iterative Revision"
        section_block = (
            f"\n{heading}\n"
            "- **Modified Files**: \n"
            "- **Change Summary**: \n"
            "- **Verification**: \n"
            "- [ ] Completed changes and regression verification\n"
        )
    else:
        heading = f"### [REV-{key}] {resolved_param}" if resolved_param else f"### [REV-{key}] 快速迭代推進"
        section_block = (
            f"\n{heading}\n"
            "- **異動檔案**：\n"
            "- **變更摘要**：\n"
            "- **驗證結果**：\n"
            "- [ ] 完成變更與回歸驗證\n"
        )
    if existing is None:
        if tpl_text is not None:
            m_sample = re.search(r"^###\s+\[REV-\d+\]", tpl_text, re.MULTILINE)
            prefix = tpl_text[: m_sample.start()].rstrip("\n") if m_sample is not None else tpl_text.rstrip("\n")
            header = prefix.replace("[YYYY-MM-DD]", utc_now_label()) + "\n"
        else:
            header = (
                "# 快速迭代紀錄書 (Revision Log)\n\n"
                f"> 建立日期：{utc_now_label()}\n"
                "> 狀態帳本：[plan.md](./plan.md)\n\n"
                "## 1. 迭代紀錄清單\n"
            )
        ctx.vfs.write_text(rev_uri, header + section_block)
    elif f"### [REV-{key}]" not in existing:
        ctx.vfs.write_text(rev_uri, _insert_rev_section_in_sec1(existing, section_block))
    summary = f"快速迭代推進（{resolved_param}）" if resolved_param else "快速迭代推進"
    return PlanPrepareResult(
        resolved_param=resolved_param,
        instance_key=key,
        summary=summary,
        files=("revision_log.md",),
    )


def _check_revision_section_fields(sec_body: str, tag: str, start_line: int) -> list[PlanGateIssue]:
    """Ensure the target revision section has body content and no blank '- **Field**：' lines."""
    issues: list[PlanGateIssue] = []
    sec_lines = sec_body.splitlines()
    has_content = any(ln.strip() for ln in sec_lines[1:])
    if not has_content:
        issues.append(
            PlanGateIssue(
                file="revision_log.md",
                category="EMPTY",
                message=f"Revision section '{tag}' has no content.",
                fix_hint=f"Fill in change summary, modified files, and verification results under '{tag}'.",
                line=start_line,
            )
        )
        return issues

    fence: Optional[tuple[str, int]] = None
    for rel_idx, ln in enumerate(sec_lines[1:], start=1):
        fence, is_fence_ln = _update_fence_state(ln, fence)
        if is_fence_ln or fence is not None:
            continue
        m_empty = _EMPTY_FIELD_LINE_RE.match(ln)
        if m_empty is None:
            continue
        has_sub_content = False
        for nxt_ln in sec_lines[rel_idx + 1 :]:
            if not nxt_ln.strip():
                continue
            if nxt_ln.startswith(("  ", "\t")) and not nxt_ln.lstrip().startswith("###"):
                has_sub_content = True
            break
        if not has_sub_content:
            field_name = m_empty.group(1).strip()
            issues.append(
                PlanGateIssue(
                    file="revision_log.md",
                    category="EMPTY_FIELD",
                    message=f"Revision section '{tag}' has empty field '{field_name}'.",
                    fix_hint=f"Fill in a concrete value for '{field_name}' under '{tag}'.",
                    line=start_line + rel_idx,
                )
            )
    return issues


def run_check_revision(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate aw.revision: verify template compliance, target ### [REV-0N] non-empty fields, and checklist."""
    rev_uri = req.plan_dir.join("revision_log.md")
    if not ctx.vfs.exists(rev_uri):
        return PlanGateResult(status="NOT_STARTED", files=("revision_log.md",))
    text = ctx.vfs.read_text(rev_uri)
    warnings: tuple[PlanGateIssue, ...] = ()
    tpl_u = SemanticUri("aw.template", "revision_log.tmpl.md")
    if ctx.vfs.exists(tpl_u):
        md_res = verify_markdown_document(
            ctx,
            VerifyMarkdownInput(
                file_uri=rev_uri,
                template_uri=tpl_u,
                check_portability=True,
                ignore_extra_sections=True,
            ),
        )
        warnings = md_res.warnings
        if md_res.issues:
            return PlanGateResult(status="FAIL", files=("revision_log.md",), issues=(*md_res.issues, *warnings))
    else:
        scan_issues = _scan_placeholders_and_comments(ctx, "revision_log.md", text)
        if scan_issues:
            return PlanGateResult(status="FAIL", files=("revision_log.md",), issues=scan_issues)

    if req.instance_key:
        tag = f"### [REV-{req.instance_key}]"
    elif req.param:
        tag = f"### [{req.param}]" if req.param.startswith("REV-") else f"### [REV-{req.param}]"
    else:
        tag = "### ["
    all_lines = text.splitlines(keepends=True)
    sec_start_idx: Optional[int] = None
    sec_end_idx = len(all_lines)
    fence_scan: Optional[tuple[str, int]] = None
    for idx, raw_ln in enumerate(all_lines):
        fence_scan, is_fence_ln = _update_fence_state(raw_ln, fence_scan)
        if is_fence_ln or fence_scan is not None:
            continue
        if sec_start_idx is None:
            if raw_ln.startswith(tag):
                sec_start_idx = idx
        elif raw_ln.startswith("### [") or raw_ln.startswith("## "):
            sec_end_idx = idx
            break
    if sec_start_idx is None:
        return PlanGateResult(
            status="FAIL",
            files=("revision_log.md",),
            issues=(
                PlanGateIssue(
                    file="revision_log.md",
                    category="SECTION_STRUCTURE",
                    message=f"Missing revision section '{tag}' in revision_log.md.",
                    fix_hint=f"Add '{tag}' entry with summary and verification checklist.",
                ),
                *warnings,
            ),
        )
    sec_body = "".join(all_lines[sec_start_idx:sec_end_idx])
    start_line = sec_start_idx + 1
    field_issues = _check_revision_section_fields(sec_body, tag, start_line)
    if field_issues:
        return PlanGateResult(status="FAIL", files=("revision_log.md",), issues=(*field_issues, *warnings))
    if _UNCHECKED_RE.search(_strip_fenced_blocks(sec_body)) is not None:
        return PlanGateResult(status="IN_PROGRESS", summary="快速迭代推進中", files=("revision_log.md",), issues=warnings)
    first_line = sec_body.splitlines()[0]
    title_part = first_line.replace(tag, "").strip()
    summary = f"快速迭代推進：{title_part}" if title_part and title_part != "快速迭代推進" else "快速迭代推進"
    return PlanGateResult(status="PASS", summary=summary, files=("revision_log.md",), issues=warnings)


def run_prepare_handoff(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult:
    """Prepare aw.handoff: assign monotonic #01/#02 instance_key and scaffold handoff.md."""
    max_n = 0
    for st in req.ledger_steps:
        if st.step_id != "aw.handoff":
            continue
        raw_seq = st.instance_key or st.param or ""
        m = _SEQ_NUM_RE.match(raw_seq)
        if m is not None:
            max_n = max(max_n, int(m.group(1)))
    key = f"{max_n + 1:02d}"
    h_uri = req.plan_dir.join("handoff.md")
    if not ctx.vfs.exists(h_uri):
        tmpl_uri = req.outputs[0].template if req.outputs else "aw.template://handoff.tmpl.md"
        body = _read_template_or_fallback(
            ctx,
            tmpl_uri,
            (
                "# 中斷現場交接快照 (Handoff)\n\n"
                f"> 建立日期：{utc_now_label()}\n"
                "> 狀態帳本：[plan.md](./plan.md)\n\n"
                "## 1. 已完成事項\n\n- \n\n"
                "## 2. 下一步行動\n\n- \n"
            ),
        )
        ctx.vfs.write_text(h_uri, body)
    return PlanPrepareResult(resolved_param=None, instance_key=key, summary="中斷現場凍結交接", files=("handoff.md",))


def run_check_handoff(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate aw.handoff: consumed passed handoff is permanently immune; active handoff validates handoff.md via AST."""
    h_uri = req.plan_dir.join("handoff.md")
    cur_step = next((s for s in req.ledger_steps if s.instance_id == req.instance_id), None)
    if cur_step is not None and cur_step.state == "passed" and (not cur_step.files or not ctx.vfs.exists(h_uri)):
        return PlanGateResult(status="PASS", summary=cur_step.summary or "中斷現場凍結交接（已消費清除）", files=())
    if not ctx.vfs.exists(h_uri):
        return PlanGateResult(status="NOT_STARTED", files=("handoff.md",))
    text = ctx.vfs.read_text(h_uri)
    if not text.strip():
        return PlanGateResult(
            status="FAIL",
            files=("handoff.md",),
            issues=(PlanGateIssue("handoff.md", "EMPTY", "handoff.md cannot be empty.", "Write handoff context before pausing."),),
        )
    tpl_u = SemanticUri("aw.template", "handoff.tmpl.md")
    if ctx.vfs.exists(tpl_u):
        res = verify_markdown_document(
            ctx,
            VerifyMarkdownInput(file_uri=h_uri, template_uri=tpl_u, check_portability=True),
        )
        filtered_issues = tuple(
            iss for iss in res.issues
            if not (iss.category == "SECTION_STRUCTURE" and len(res.section_bodies) >= 2)
        )
        if filtered_issues:
            return PlanGateResult(status="FAIL", files=("handoff.md",), issues=(*filtered_issues, *res.warnings))
        return PlanGateResult(status="PASS", summary="中斷現場凍結交接", files=("handoff.md",), issues=res.warnings)

    scan_issues = _scan_placeholders_and_comments(ctx, "handoff.md", text)
    if scan_issues:
        return PlanGateResult(status="FAIL", files=("handoff.md",), issues=scan_issues)
    return PlanGateResult(status="PASS", summary="中斷現場凍結交接", files=("handoff.md",))


def run_resume_handoff(ctx: TaskContext, req: PlanResumeRequest) -> PlanResumeResult:
    """on_resume hook for aw.handoff: burn-after-reading handoff.md and clear files binding."""
    h_uri = req.plan_dir.join("handoff.md")
    content = ""
    if ctx.vfs.exists(h_uri):
        content = ctx.vfs.read_text(h_uri)
        ctx.vfs.delete(h_uri, recursive=False)
    return PlanResumeResult(
        output_text=content,
        summary="中斷現場凍結交接（已消費清除）",
        files=(),
    )


def run_prepare_todo(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult:
    """Prepare hook for aw.todo: normalize TODO-XX into instance_key (#TODO-XX) without new file."""
    _ = ctx
    raw = (req.raw_param or "").strip().strip("[]").strip().upper()
    if not raw:
        raise YscbError(ErrorCode.CONFIG_INVALID, "aw.todo requires a param such as 'aw.todo@TODO-01'.")
    m_num = _TODO_NUM_RE.match(raw)
    if m_num is not None:
        tid = f"TODO-{int(m_num.group(1)):02d}"
    elif raw.startswith("TODO-"):
        tid = raw
    else:
        tid = f"TODO-{raw}"
    return PlanPrepareResult(
        resolved_param=None,
        instance_key=tid,
        summary=f"處理待辦 {tid}",
        files=(),
    )


def run_check_todo(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.todo: verify bound TODO entry exists and is marked completed in TODO.md."""
    todo_id = (req.instance_key or req.param or "").strip()
    if not todo_id:
        return PlanGateResult(
            status="FAIL",
            issues=(PlanGateIssue("TODO.md", "CONTRACT", "aw.todo step is missing #TODO-XX identifier.", "Use aw.todo@TODO-XX."),),
        )
    aw_cfg = ctx.load_config(AwConfig)
    todo_uri = aw_cfg.paths.roadmap.join("TODO.md")
    if not ctx.vfs.exists(todo_uri):
        return PlanGateResult(
            status="FAIL",
            issues=(PlanGateIssue("TODO.md", "MISSING_FILE", f"Cannot locate '{todo_uri}'.", "Create TODO.md via 'yscb aw todo add'."),),
        )
    content = ctx.vfs.read_text(todo_uri)
    done_pat = re.compile(rf"^\s*-\s+\[[xX]\]\s+\*\*{re.escape(todo_id)}\*\*", re.MULTILINE)
    open_pat = re.compile(rf"^\s*-\s+\[\s\]\s+\*\*{re.escape(todo_id)}\*\*", re.MULTILINE)
    if done_pat.search(content) is not None:
        return PlanGateResult(status="PASS", summary=f"已完成待辦 {todo_id}", files=())
    if open_pat.search(content) is not None:
        return PlanGateResult(
            status="IN_PROGRESS",
            issues=(
                PlanGateIssue(
                    "TODO.md",
                    "CHECKLIST",
                    f"TODO item '{todo_id}' is still unchecked in TODO.md.",
                    f"Mark '- [x] **{todo_id}**' in TODO.md after completion.",
                    severity="WARN",
                ),
            ),
        )
    return PlanGateResult(
        status="FAIL",
        issues=(
            PlanGateIssue("TODO.md", "NOT_FOUND", f"TODO item '{todo_id}' not found in '{todo_uri}'.", "Verify TODO ID in TODO.md."),
        ),
    )


def _next_research_file_name(ctx: TaskContext, plan_dir: SemanticUri, topic: str) -> str:
    max_n = 0
    if ctx.vfs.exists(plan_dir):
        for ent in ctx.vfs.iter_entries(plan_dir, recursive=False):
            m = _R_FILE_RE.match(ent.name)
            if m is not None:
                max_n = max(max_n, int(m.group(1)))
    clean_topic = re.sub(r"[^a-zA-Z0-9_-]+", "_", topic.strip()).strip("_") or "topic"
    return f"R{max_n + 1:02d}_{clean_topic}.md"


def _find_research_report_file(ctx: TaskContext, req: PlanGateRequest) -> Optional[str]:
    for st in req.ledger_steps:
        if st.instance_id == req.instance_id and st.files:
            for fn in st.files:
                if fn.endswith(".md") and fn.startswith("R"):
                    return fn
    if req.param is not None:
        for st in reversed(req.ledger_steps):
            if st.step_id.startswith("aw.research-") and st.param == req.param and st.files:
                for fn in st.files:
                    if fn.endswith(".md") and fn.startswith("R"):
                        return fn
        topic = req.param.strip()
        if topic and ctx.vfs.exists(req.plan_dir):
            clean_topic = re.sub(r"[^a-zA-Z0-9_-]+", "_", topic).strip("_")
            for ent in sorted(ctx.vfs.iter_entries(req.plan_dir, recursive=False), key=lambda u: u.name):
                if ent.name.startswith("R") and ent.name.endswith(f"_{clean_topic}.md"):
                    return ent.name
        return None

    # Parameterless fallback (e.g. `aw.research` invoked without `@topic`)
    cur_idx = next((i for i, st in enumerate(req.ledger_steps) if st.instance_id == req.instance_id), len(req.ledger_steps))
    for st in reversed(req.ledger_steps[:cur_idx]):
        if st.step_id == "aw.research-frame" and st.files:
            for fn in st.files:
                if fn.endswith(".md") and fn.startswith("R"):
                    return fn
    for st in reversed(req.ledger_steps):
        if st.step_id == "aw.research-frame" and st.files:
            for fn in st.files:
                if fn.endswith(".md") and fn.startswith("R"):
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


def run_prepare_research(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult:
    """Prepare hook for aw.research-frame: scaffold R{NN}_{topic}.md once per topic."""
    topic = (req.raw_param or "topic").strip()
    clean_topic = re.sub(r"[^a-zA-Z0-9_-]+", "_", topic).strip("_") or "topic"
    existing: Optional[str] = None
    if ctx.vfs.exists(req.plan_dir):
        for ent in sorted(ctx.vfs.iter_entries(req.plan_dir, recursive=False), key=lambda u: u.name):
            if re.match(rf"^R\d{{2,}}_{re.escape(clean_topic)}\.md$", ent.name):
                existing = ent.name
                break
    fname = existing or _next_research_file_name(ctx, req.plan_dir, clean_topic)
    target_u = req.plan_dir.join(fname)
    if not ctx.vfs.exists(target_u):
        tpl = _read_template_or_fallback(
            ctx,
            "aw.template://RXX_research_report.tmpl.md",
            (
                f"# 專題調研與分析報告：{topic}\n\n"
                "> 狀態帳本：[plan.md](./plan.md)\n\n"
                "## 1. 背景與調研目標 (Background & Objectives)\n\n[待填寫]\n\n"
                "## 2. 核心分析與實證評估 (Core Analysis & Evaluation)\n\n[待填寫]\n\n"
                "## 3. 結論與後續建議 (Conclusion & Next Steps)\n\n[待填寫]\n\n"
                "- [ ] 確認開發者對調研結論與後續方向之拍板\n"
            ),
        )
        ctx.vfs.write_text(target_u, tpl)
    return PlanPrepareResult(
        resolved_param=req.raw_param.strip() if (req.raw_param and req.raw_param.strip()) else None,
        summary=f"命題定界：{topic}",
        files=(fname,),
    )


def _check_research_section(
    ctx: TaskContext,
    req: PlanGateRequest,
    *,
    section_hint: str,
    pass_label: str,
) -> PlanGateResult:
    fname = _find_research_report_file(ctx, req)
    if fname is None:
        return PlanGateResult(
            status="NOT_STARTED",
            issues=(
                PlanGateIssue("RXX_research.md", "MISSING_FILE", "Research report file R{NN}_{topic}.md not found.", "Scaffold via aw.research-frame prepare."),
            ),
        )
    target_u = req.plan_dir.join(fname)
    if not ctx.vfs.exists(target_u):
        return PlanGateResult(
            status="NOT_STARTED",
            issues=(
                PlanGateIssue(fname, "MISSING_FILE", f"Missing research file '{fname}'.", "Create the research report file."),
            ),
        )
    tpl_u = SemanticUri("aw.template", "RXX_research_report.tmpl.md")
    is_conclude = section_hint.rstrip(".") == "3"
    if ctx.vfs.exists(tpl_u):
        res = verify_markdown_document(
            ctx,
            VerifyMarkdownInput(
                file_uri=target_u,
                template_uri=tpl_u,
                section_heading_prefix=section_hint,
                check_portability=True,
            ),
        )
        if res.issues:
            return PlanGateResult(status="FAIL", files=(fname,), issues=(*res.issues, *res.warnings))
        if is_conclude and res.unchecked_count > 0:
            return PlanGateResult(
                status="IN_PROGRESS",
                summary=f"調研結論待開發者確認（尚餘 {res.unchecked_count} 項未勾選）",
                files=(fname,),
                status_label="WAITING_APPROVAL",
                issues=(
                    PlanGateIssue(
                        fname,
                        "CHECKLIST",
                        f"Section §3 still has {res.unchecked_count} unchecked developer confirmation item(s).",
                        "Present conclusion summary to developer, confirm next action, and check off '- [x]' in §3.",
                        severity="INFO",
                    ),
                    *res.warnings,
                ),
            )
        return PlanGateResult(
            status="PASS",
            summary=f"{pass_label}（{req.param or fname}）",
            files=(fname,),
            issues=res.warnings,
        )
    raw_txt = ctx.vfs.read_text(target_u)
    sec_re = re.compile(rf"^##\s+{re.escape(section_hint)}.*?$", re.MULTILINE)
    m = sec_re.search(raw_txt)
    if m is None:
        return PlanGateResult(
            status="FAIL",
            files=(fname,),
            issues=(PlanGateIssue(fname, "TEMPLATE", f"Missing section '## {section_hint}'.", f"Add heading '## {section_hint}'."),),
        )
    after = raw_txt[m.end() :]
    next_h2 = re.search(r"^##\s+", after, re.MULTILINE)
    sec_body = after[: next_h2.start()] if next_h2 is not None else after
    if not sec_body.strip() or _PLACEHOLDER_RE.search(sec_body) is not None:
        return PlanGateResult(
            status="FAIL",
            files=(fname,),
            issues=(PlanGateIssue(fname, "PLACEHOLDER", f"Section '## {section_hint}' is empty or has placeholder.", f"Fill section '## {section_hint}'."),),
        )
    if is_conclude and _UNCHECKED_RE.search(sec_body) is not None:
        return PlanGateResult(
            status="IN_PROGRESS",
            summary="調研結論待開發者確認",
            files=(fname,),
            status_label="WAITING_APPROVAL",
            issues=(
                PlanGateIssue(
                    fname,
                    "CHECKLIST",
                    "Section §3 still has unchecked developer confirmation item(s).",
                    "Present conclusion summary to developer, confirm next action, and check off '- [x]' in §3.",
                    severity="INFO",
                ),
            ),
        )
    return PlanGateResult(status="PASS", summary=f"{pass_label}（{req.param or fname}）", files=(fname,))


def run_check_research_frame(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.research-frame: verify §1 Background & Objectives."""
    return _check_research_section(ctx, req, section_hint="1.", pass_label="完成問題界定")


def run_check_research_analyze(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.research-analyze: verify §2 Core Analysis & Empirical Evaluation."""
    return _check_research_section(ctx, req, section_hint="2.", pass_label="完成核心分析與實證評估")


def run_check_research_conclude(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.research-conclude: verify §3 Conclusion & Next Steps with developer confirmation."""
    return _check_research_section(ctx, req, section_hint="3.", pass_label="完成調研收斂")


def run_prepare_sub_plan(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult:
    """Prepare hook for aw.sub-plan: enforce max depth 2, allocate monotonic NN, and defer dir creation (JIT)."""
    if req.parent_plan is not None:
        return PlanPrepareResult(
            issues=(
                PlanGateIssue(
                    file=PLAN_LEDGER_FILENAME,
                    category="NESTING_LIMIT",
                    message="Maximum plan nesting depth is 2; sub-plans cannot add aw.sub-plan.",
                    fix_hint="Add sibling sub-plans under the top-level parent plan instead.",
                ),
            )
        )
    slug = _SLUG_CLEAN_RE.sub("_", (req.raw_param or "").strip()).strip("_")
    if not slug:
        return PlanPrepareResult(
            issues=(
                PlanGateIssue(
                    file=PLAN_LEDGER_FILENAME,
                    category="MISSING_PARAM",
                    message="aw.sub-plan requires a non-empty '@<slug>' parameter.",
                    fix_hint="Pass 'aw.sub-plan@<slug>' when adding a sub-plan step.",
                ),
            )
        )
    for st in req.ledger_steps:
        if st.step_id == "aw.sub-plan" and st.param == slug:
            return PlanPrepareResult(
                issues=(
                    PlanGateIssue(
                        file=PLAN_LEDGER_FILENAME,
                        category="DUPLICATE_SUB_PLAN",
                        message=f"Sub-plan slug '{slug}' already exists in plan ledger.",
                        fix_hint="Choose a distinct '@<slug>' for the new sub-plan.",
                    ),
                )
            )

    max_nn = 0
    if ctx.vfs.exists(req.plan_dir):
        for ent in sorted(ctx.vfs.iter_entries(req.plan_dir, recursive=False), key=lambda u: u.name):
            est = ctx.vfs.stat(ent)
            if not (est.exists and est.is_dir):
                continue
            m_sub = _SUB_DIR_SLUG_RE.match(ent.name)
            if m_sub is None:
                continue
            nn_val = int(m_sub.group(1))
            max_nn = max(max_nn, nn_val)
            if m_sub.group(2) == slug and ctx.vfs.exists(ent.join(PLAN_LEDGER_FILENAME)):
                nn_str = m_sub.group(1)
                return PlanPrepareResult(
                    resolved_param=slug,
                    instance_key=nn_str,
                    summary=f"子計畫 {slug}",
                    files=(f"sub_{nn_str}_{slug}/{PLAN_LEDGER_FILENAME}",),
                )

    for st in req.ledger_steps:
        if st.step_id == "aw.sub-plan" and st.instance_key:
            m_seq = _SEQ_NUM_RE.match(st.instance_key)
            if m_seq is not None:
                max_nn = max(max_nn, int(m_seq.group(1)))

    next_nn = f"{max_nn + 1:02d}"
    return PlanPrepareResult(
        resolved_param=slug,
        instance_key=next_nn,
        summary=f"子計畫 {slug}",
        files=(),
    )


def run_check_sub_plan(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.sub-plan: wait until child sub_{NN}_{slug}/plan.md reaches CLOSED state."""
    slug = (req.param or "").strip()
    key = (req.instance_key or "").strip()
    if not slug or not key:
        return PlanGateResult(
            status="FAIL",
            issues=(
                PlanGateIssue(
                    file=PLAN_LEDGER_FILENAME,
                    category="CONTRACT",
                    message=f"Malformed aw.sub-plan instance '{req.instance_id}' (expected aw.sub-plan@<slug>#<NN>).",
                    fix_hint="Re-add the sub-plan step via 'yscb aw plan add aw.sub-plan@<slug>'.",
                ),
            ),
        )
    sub_dir_name = f"sub_{key}_{slug}"
    sub_rel_plan = f"{sub_dir_name}/{PLAN_LEDGER_FILENAME}"
    sub_plan_uri = req.plan_dir.join(sub_dir_name).join(PLAN_LEDGER_FILENAME)
    if not ctx.vfs.exists(sub_plan_uri):
        return PlanGateResult(
            status="IN_PROGRESS",
            status_label="WAITING_SUB_PLAN",
            summary=f"等待子計畫 {sub_dir_name} 初始化",
            files=(),
            issues=(
                PlanGateIssue(
                    file=sub_rel_plan,
                    category="WAITING_SUB_PLAN",
                    message=f"Child ledger '{sub_rel_plan}' does not exist yet.",
                    fix_hint=f"Initialize child plan and run 'yscb aw plan add <step> -p .../{sub_dir_name}'.",
                    severity="INFO",
                ),
            ),
        )

    child_ld = parse_plan_ledger(ctx.vfs.read_text(sub_plan_uri), fallback_name=sub_dir_name)
    child_norm = normalize_single_frontier(child_ld.steps)
    child_state = classify_plan_state(child_norm)
    if child_state != "CLOSED":
        f_step = next((s.instance_id for s in child_norm if s.state == "active"), None)
        if not child_norm:
            msg = f"Sub-plan '{sub_dir_name}' is IDLE (empty timeline; awaiting 'plan add')."
        elif f_step is not None:
            msg = f"Sub-plan '{sub_dir_name}' is {child_state} at frontier '{f_step}'."
        else:
            msg = f"Sub-plan '{sub_dir_name}' is {child_state} (awaiting 'aw.close')."
        return PlanGateResult(
            status="IN_PROGRESS",
            status_label="WAITING_SUB_PLAN",
            summary=f"等待子計畫 {sub_dir_name} 結案（{child_state}）",
            files=(sub_rel_plan,),
            issues=(
                PlanGateIssue(
                    file=sub_rel_plan,
                    category="WAITING_SUB_PLAN",
                    message=msg,
                    fix_hint=f"Complete child '{sub_dir_name}' and pass 'aw.close' via 'yscb aw plan check'.",
                    severity="INFO",
                ),
            ),
        )
    return PlanGateResult(status="PASS", summary=f"子計畫 {sub_dir_name} 已結案", files=(sub_rel_plan,))


def run_prepare_close(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult:
    """Prepare hook for aw.close: first close has no #key; subsequent closes allocate monotonic #02/#03."""
    _ = ctx
    prior_closes = [st for st in req.ledger_steps if st.step_id == "aw.close"]
    if not prior_closes:
        inst_key: Optional[str] = None
    else:
        max_n = len(prior_closes)
        for st in prior_closes:
            if st.instance_key:
                m_seq = _SEQ_NUM_RE.match(st.instance_key)
                if m_seq is not None:
                    max_n = max(max_n, int(m_seq.group(1)))
        inst_key = f"{max_n + 1:02d}"
    return PlanPrepareResult(resolved_param=None, instance_key=inst_key, summary="計畫結案守門", files=())


def run_check_close(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.close: pure 0-file closing gate requiring prior completed work and no dangling handoff.md."""
    cur_idx = next((i for i, st in enumerate(req.ledger_steps) if st.instance_id == req.instance_id), len(req.ledger_steps))
    preceding = req.ledger_steps[:cur_idx]
    issues: list[PlanGateIssue] = []
    if not any(st.step_id != "aw.close" for st in preceding):
        issues.append(
            PlanGateIssue(
                file=PLAN_LEDGER_FILENAME,
                category="NO_PRIOR_WORK",
                message="aw.close requires at least one preceding non-close step.",
                fix_hint="Add and complete at least one work step before closing the plan.",
            )
        )
    unfinished = [st.instance_id for st in preceding if st.state not in ("passed", "skipped")]
    if unfinished:
        issues.append(
            PlanGateIssue(
                file=PLAN_LEDGER_FILENAME,
                category="PRECEDING_UNFINISHED",
                message=f"Preceding step(s) are not finished: {', '.join(unfinished)}.",
                fix_hint="Finish or override all preceding steps before passing aw.close.",
            )
        )
    cur_step = req.ledger_steps[cur_idx] if cur_idx < len(req.ledger_steps) else None
    is_historical_reopened_close = (
        cur_step is not None
        and cur_step.state == "passed"
        and cur_idx < len(req.ledger_steps) - 1
    )
    if not is_historical_reopened_close and ctx.vfs.exists(req.plan_dir.join("handoff.md")):
        issues.append(
            PlanGateIssue(
                file="handoff.md",
                category="DANGLING_HANDOFF",
                message="Dangling 'handoff.md' exists in plan directory.",
                fix_hint="Consume via 'yscb aw plan resume' or delete stale handoff.md before closing.",
            )
        )
    if issues:
        return PlanGateResult(status="FAIL", files=(), issues=tuple(issues))
    return PlanGateResult(status="PASS", summary="完成計畫結案守門", files=())


def _extract_h2_body_fallback(text: str, section_num: str) -> Optional[str]:
    """Extract H2 section body by numeric prefix when template verification is unavailable."""
    m = re.search(rf"^##\s+{re.escape(section_num)}\..*?$", text, re.MULTILINE)
    if m is None:
        return None
    after = text[m.end() :]
    nxt = re.search(r"^##\s+", after, re.MULTILINE)
    return after[: nxt.start()] if nxt is not None else after


def _meaningful_body_lines(section_text: str) -> tuple[str, ...]:
    """Return non-empty content lines excluding fenced code blocks, HTML comments, blockquotes, and rules."""
    cleaned = _HTML_COMMENT_STRIP_RE.sub("", _strip_fenced_blocks(section_text))
    lines: list[str] = []
    for raw_ln in cleaned.splitlines():
        s = raw_ln.strip()
        if not s or s.startswith(">") or s in ("---", "***", "___"):
            continue
        lines.append(s)
    return tuple(lines)


def _is_md_table_separator(line: str) -> bool:
    """Return True if a stripped Markdown pipe line is a table header separator row."""
    if not (line.startswith("|") and line.endswith("|")):
        return False
    cells = [c.strip() for c in line[1:-1].split("|")]
    non_empty = [c for c in cells if c]
    return bool(non_empty) and all(_TABLE_SEP_CELL_RE.match(c) is not None for c in non_empty)


def _iter_md_table_data_rows(lines: list[str] | tuple[str, ...]) -> tuple[tuple[str, list[str]], ...]:
    """Extract only Markdown table body rows strictly following a table separator line."""
    rows: list[tuple[str, list[str]]] = []
    in_body = False
    n = len(lines)
    for i, ln in enumerate(lines):
        if not (ln.startswith("|") and ln.endswith("|")):
            in_body = False
            continue
        if _is_md_table_separator(ln):
            in_body = True
            continue
        if i + 1 < n and _is_md_table_separator(lines[i + 1]):
            in_body = False
            continue
        if in_body:
            rows.append((ln, [c.strip() for c in ln[1:-1].split("|")]))
    return tuple(rows)


def _count_sub_plan_table_rows(sec2_text: str) -> int:
    """Count concrete Markdown table data rows in batch_blueprint.md §2."""
    count = 0
    for _ln, cells in _iter_md_table_data_rows(_meaningful_body_lines(sec2_text)):
        non_empty = [c for c in cells if c.strip("`*_—- ")]
        if len(non_empty) >= 2:
            count += 1
    return count


def _inspect_deferred_issues_file(ctx: TaskContext, plan_dir: SemanticUri) -> tuple[bool, tuple[str, ...], bool]:
    """Inspect optional deferred_issues.md for concrete entries, DI-XX IDs, and partial placeholders."""
    di_uri = plan_dir.join("deferred_issues.md")
    if not ctx.vfs.exists(di_uri):
        return (False, (), False)
    raw = ctx.vfs.read_text(di_uri)
    cleaned = _HTML_COMMENT_STRIP_RE.sub("", _strip_fenced_blocks(raw))
    lines = [ln.strip() for ln in cleaned.splitlines()]
    di_ids: list[str] = []
    has_content = False
    has_partial_placeholder = False

    def _record_ids(text_wo_ph: str) -> None:
        for m in _DI_ID_RE.finditer(text_wo_ph):
            if m.group(0) not in di_ids:
                di_ids.append(m.group(0))

    in_table_body = False
    n = len(lines)
    for i, s in enumerate(lines):
        if not s or s.startswith("#") or s.startswith(">") or s in ("---", "***", "___"):
            in_table_body = False
            continue
        if s.startswith("|") and s.endswith("|"):
            if _is_md_table_separator(s):
                in_table_body = True
                continue
            if i + 1 < n and _is_md_table_separator(lines[i + 1]):
                in_table_body = False
                continue
            if not in_table_body:
                continue
            has_ph = _PLACEHOLDER_RE.search(s) is not None
            wo_ph = _PLACEHOLDER_RE.sub("", s)
            cells = [c.strip() for c in wo_ph[1:-1].split("|")]
            concrete = [c for c in cells if c.strip("`*_—- ")]
            if not concrete or all(_NO_DEFERRED_ONLY_RE.match(c) is not None for c in concrete):
                continue
            has_content = True
            if has_ph:
                has_partial_placeholder = True
            _record_ids(wo_ph)
            continue
        in_table_body = False
        has_ph = _PLACEHOLDER_RE.search(s) is not None
        wo_ph = _PLACEHOLDER_RE.sub("", s).strip(" -*•\t")
        if not wo_ph or _NO_DEFERRED_ONLY_RE.match(wo_ph) is not None:
            continue
        has_content = True
        if has_ph:
            has_partial_placeholder = True
        _record_ids(wo_ph)
    return (has_content, tuple(di_ids), has_partial_placeholder)


def run_prepare_batch_plan(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult:
    """Prepare hook for aw.batch-plan: scaffold batch_blueprint.md from template."""
    fname = "batch_blueprint.md"
    bp_uri = req.plan_dir.join(fname)
    if not ctx.vfs.exists(bp_uri):
        tmpl_uri = req.outputs[0].template if req.outputs else "aw.template://batch_blueprint.tmpl.md"
        body = _read_template_or_fallback(
            ctx,
            tmpl_uri,
            (
                "# 批次子計畫藍圖與授權契約 (Batch Blueprint)\n\n"
                f"> **建立日期**：{utc_now_label()}\n"
                "> **狀態帳本**：[plan.md](./plan.md)\n\n"
                "## 1. 批次總目標與範圍邊界 (Batch Goal & Scope)\n\n- **批次總目標**：[待填寫]\n\n"
                "## 2. 子計畫拆解與依賴拓撲 (Sub-Plans & Dependency Topology)\n\n"
                "| 順序 | 子計畫 Slug | 預定工作流 | 交付目標摘要 | 前置依賴 |\n"
                "| :---: | :--- | :--- | :--- | :--- |\n"
                "| 01 | [待填寫：sub_slug] | [待填寫] | [待填寫] | 無 |\n\n"
                "## 3. 批次授權與雙軌熔斷協議 (Batch Waiver & Triage Policy)\n\n"
                "- **阻斷性／非阻斷性紅線**：[待填寫]\n\n"
                "## 4. 批次藍圖簽核 (Blueprint Approval)\n\n"
                "- [ ] 確認子計畫拆解清單、依賴拓撲、批次中繼停靠豁免授權與阻斷／非阻斷雙軌熔斷協議\n"
            ),
        )
        ctx.vfs.write_text(bp_uri, body)
    return PlanPrepareResult(resolved_param=None, summary="批次子計畫藍圖與授權契約", files=(fname,))


def _verify_batch_carrier_sections(
    ctx: TaskContext,
    plan_dir: SemanticUri,
    fname: str,
    template_name: str,
) -> tuple[Optional[PlanGateResult], tuple[str, str, str, str], int, tuple[PlanGateIssue, ...]]:
    """Shared carrier verification preamble for batch_blueprint.md and batch_summary.md."""
    doc_uri = plan_dir.join(fname)
    if not ctx.vfs.exists(doc_uri):
        return (PlanGateResult(status="NOT_STARTED", files=(fname,)), ("", "", "", ""), 0, ())
    tpl_u = SemanticUri("aw.template", template_name)
    if ctx.vfs.exists(tpl_u):
        md_res = verify_markdown_document(
            ctx, VerifyMarkdownInput(file_uri=doc_uri, template_uri=tpl_u, check_portability=True)
        )
        warnings = md_res.warnings
        if md_res.issues:
            return (PlanGateResult(status="FAIL", files=(fname,), issues=(*md_res.issues, *warnings)), ("", "", "", ""), 0, warnings)
        secs = (
            md_res.section_bodies.get("1", ""),
            md_res.section_bodies.get("2", ""),
            md_res.section_bodies.get("3", ""),
            md_res.section_bodies.get("4", ""),
        )
        return (None, secs, md_res.unchecked_count, warnings)
    raw_txt = ctx.vfs.read_text(doc_uri)
    scan_issues = _scan_placeholders_and_comments(ctx, fname, raw_txt)
    if scan_issues:
        return (PlanGateResult(status="FAIL", files=(fname,), issues=scan_issues), ("", "", "", ""), 0, ())
    raw_secs = {k: _extract_h2_body_fallback(raw_txt, k) for k in ("1", "2", "3", "4")}
    missing = [k for k, v in raw_secs.items() if v is None]
    if missing:
        return (
            PlanGateResult(
                status="FAIL",
                files=(fname,),
                issues=(PlanGateIssue(fname, "SECTION_STRUCTURE", f"Missing required section(s): {', '.join(missing)}.", f"Restore all 4 required H2 sections in {fname}."),),
            ),
            ("", "", "", ""),
            0,
            (),
        )
    secs = (raw_secs["1"] or "", raw_secs["2"] or "", raw_secs["3"] or "", raw_secs["4"] or "")
    return (None, secs, len(_UNCHECKED_RE.findall(raw_txt)), ())


def run_check_batch_plan(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.batch-plan: verify batch_blueprint.md structure, sub-plan rows, waiver policy, and sign-off."""
    fname = "batch_blueprint.md"
    early, (sec1, sec2, sec3, sec4), unchecked_cnt, warnings = _verify_batch_carrier_sections(
        ctx, req.plan_dir, fname, "batch_blueprint.tmpl.md"
    )
    if early is not None:
        return early

    if not _meaningful_body_lines(sec1) or not _meaningful_body_lines(sec3):
        return PlanGateResult(
            status="FAIL",
            files=(fname,),
            issues=(PlanGateIssue(fname, "EMPTY", "§1 goal/scope or §3 batch waiver/triage policy is empty.", f"Fill in concrete goal/scope (§1) and waiver/triage policy (§3) in {fname}."), *warnings),
        )
    if _count_sub_plan_table_rows(sec2) < 1:
        return PlanGateResult(
            status="FAIL",
            files=(fname,),
            issues=(PlanGateIssue(fname, "SUB_PLAN_TABLE", "§2 sub-plan breakdown table must contain at least 1 concrete sub-plan row.", f"Add at least one concrete sub-plan entry to the §2 table in {fname}."), *warnings),
        )
    if unchecked_cnt > 0:
        return PlanGateResult(
            status="IN_PROGRESS",
            status_label="WAITING_APPROVAL",
            summary=f"批次藍圖備妥，待開發者簽核（尚餘 {unchecked_cnt} 項未勾選）",
            files=(fname,),
            issues=(PlanGateIssue(fname, "CHECKLIST", f"'{fname}' still has {unchecked_cnt} unchecked approval item(s).", "Confirm blueprint and check off '- [x]' in §4.", severity="INFO"), *warnings),
        )
    if _CHECKED_BOX_RE.search(_strip_fenced_blocks(sec4)) is None:
        return PlanGateResult(
            status="FAIL",
            files=(fname,),
            issues=(PlanGateIssue(fname, "SIGN_OFF", "§4 blueprint approval checkbox '- [x]' is missing.", f"Restore and check '- [x]' approval checkbox in §4 of {fname}."), *warnings),
        )
    return PlanGateResult(status="PASS", summary="完成批次子計畫藍圖與授權簽核", files=(fname,), issues=warnings)


def run_check_batch_review(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.batch-review: verify >=1 aw.sub-plan, deferred_issues disposition, and final sign-off."""
    fname = "batch_summary.md"
    early, (sec1, sec2, sec3, sec4), unchecked_cnt, warnings = _verify_batch_carrier_sections(
        ctx, req.plan_dir, fname, "batch_summary.tmpl.md"
    )
    if early is not None:
        return early

    cur_idx = next((i for i, st in enumerate(req.ledger_steps) if st.instance_id == req.instance_id), len(req.ledger_steps))
    preceding_subs = [st for st in req.ledger_steps[:cur_idx] if st.step_id == "aw.sub-plan"]
    if not preceding_subs:
        return PlanGateResult(
            status="FAIL",
            files=(fname,),
            issues=(
                PlanGateIssue(
                    file=PLAN_LEDGER_FILENAME,
                    category="MISSING_SUB_PLANS",
                    message="aw.batch-review requires at least one preceding 'aw.sub-plan' step in plan.md.",
                    fix_hint="Insert sub-plans ahead of aw.batch-review via 'yscb aw plan insert aw.sub-plan@<slug>' and complete them before review.",
                ),
                *warnings,
            ),
        )

    if not _meaningful_body_lines(sec1) or not _meaningful_body_lines(sec3):
        return PlanGateResult(
            status="FAIL",
            files=(fname,),
            issues=(PlanGateIssue(fname, "EMPTY", "§1 deliverables summary or §3 overall summary is empty.", f"Fill in concrete deliverables (§1) and overall summary (§3) in {fname}."), *warnings),
        )

    has_deferred, di_ids, has_partial_ph = _inspect_deferred_issues_file(ctx, req.plan_dir)
    if has_partial_ph:
        return PlanGateResult(
            status="FAIL",
            files=(fname, "deferred_issues.md"),
            issues=(
                PlanGateIssue(
                    file="deferred_issues.md",
                    category="PLACEHOLDER",
                    message="Non-empty 'deferred_issues.md' still contains unresolved template placeholder(s).",
                    fix_hint="Replace all '[待填寫...]' placeholders in deferred_issues.md before batch review.",
                ),
                *warnings,
            ),
        )
    if has_deferred:
        sec2_lines = _meaningful_body_lines(sec2)
        if not sec2_lines or all(_NO_DEFERRED_ONLY_RE.match(ln) is not None for ln in sec2_lines):
            return PlanGateResult(
                status="FAIL",
                files=(fname,),
                issues=(
                    PlanGateIssue(
                        file=fname,
                        category="DEFERRED_DISPOSITION",
                        message="Non-empty 'deferred_issues.md' exists, but §2 lacks deferred issues disposition.",
                        fix_hint=f"Adjudicate all entries from deferred_issues.md in §2 of {fname}.",
                    ),
                    *warnings,
                ),
            )
        sec2_ids = set(_DI_ID_RE.findall(_HTML_COMMENT_STRIP_RE.sub("", _strip_fenced_blocks(sec2))))
        missing_di = [did for did in di_ids if did not in sec2_ids]
        if missing_di:
            return PlanGateResult(
                status="FAIL",
                files=(fname,),
                issues=(
                    PlanGateIssue(
                        file=fname,
                        category="DEFERRED_DISPOSITION",
                        message=f"§2 disposition is missing deferred issue ID(s) from deferred_issues.md: {', '.join(missing_di)}.",
                        fix_hint=f"Cover {', '.join(missing_di)} with explicit disposition recommendations in §2 of {fname}.",
                    ),
                    *warnings,
                ),
            )

    if unchecked_cnt > 0:
        return PlanGateResult(
            status="IN_PROGRESS",
            status_label="WAITING_APPROVAL",
            summary=f"批次總驗收報告備妥，待開發者簽核（尚餘 {unchecked_cnt} 項未勾選）",
            files=(fname,),
            issues=(PlanGateIssue(fname, "CHECKLIST", f"'{fname}' still has {unchecked_cnt} unchecked approval item(s).", "Confirm batch summary and check off '- [x]' in §4.", severity="INFO"), *warnings),
        )
    if _CHECKED_BOX_RE.search(_strip_fenced_blocks(sec4)) is None:
        return PlanGateResult(
            status="FAIL",
            files=(fname,),
            issues=(PlanGateIssue(fname, "SIGN_OFF", "§4 batch acceptance checkbox '- [x]' is missing.", f"Restore and check '- [x]' acceptance checkbox in §4 of {fname}."), *warnings),
        )
    return PlanGateResult(status="PASS", summary="完成批次總驗收與延後項裁決", files=(fname,), issues=warnings)
