"""Built-in generic (scaffold_outputs/check_outputs) and 9 domain-agnostic aw.* plan hook @tasks."""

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
from .plan_ledger import utc_now_label

_REV_NUM_RE: Final[re.Pattern[str]] = re.compile(r"^REV-(\d+)$")
_SEQ_NUM_RE: Final[re.Pattern[str]] = re.compile(r"^(\d+)$")
_R_FILE_RE: Final[re.Pattern[str]] = re.compile(r"^R(\d{2,})_(.+)\.md$")
_UNCHECKED_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s+\[ \]\s+", re.MULTILINE)
_EMPTY_FIELD_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s+\*\*([^*]+)\*\*[：:]\s*$")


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
                    file=req.action_id,
                    category="MISSING_PARAM",
                    message=f"Action '{req.action_id}' requires an instance parameter '@<param>'.",
                    fix_hint=f"Pass '{req.action_id}@<param>' when running plan new/add/insert.",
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
                f"# {fname}\n\n> 建立日期：{utc_now_label()}\n> 狀態帳本：[changelog.md](./changelog.md)\n\n## 1. 內容\n\n- [ ] 待辦項\n",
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
        tmpl_uri = req.outputs[0].template if req.outputs else "template://discuss.tmpl.md"
        body = _read_template_or_fallback(
            ctx,
            tmpl_uri,
            (
                f"# 目標對齊與決策討論 ({resolved})\n\n"
                f"> 建立日期：{utc_now_label()}\n"
                "> 狀態帳本：[changelog.md](./changelog.md)\n\n"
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
                PlanGateIssue(fname, "MISSING_FILE", f"Missing discuss file '{fname}'.", "Scaffold via aw.discuss prepare."),
            ),
        )
    tpl_u = SemanticUri("template", "discuss.tmpl.md")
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


def run_prepare_revision(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult:
    """Prepare aw.revision: auto-increment REV-0N and append ### [REV-0N] section to revision_log.md."""
    if req.raw_param:
        resolved = req.raw_param
    else:
        max_n = 0
        for st in req.ledger_steps:
            if st.action_id == "aw.revision" and st.param:
                m = _REV_NUM_RE.match(st.param)
                if m is not None:
                    max_n = max(max_n, int(m.group(1)))
        resolved = f"REV-{max_n + 1:02d}"

    rev_uri = req.plan_dir.join("revision_log.md")
    section_block = (
        f"\n### [{resolved}] 快速迭代推進\n"
        "- **異動檔案**：\n"
        "- **變更摘要**：\n"
        "- **驗證結果**：\n"
        "- [ ] 完成變更與回歸驗證\n"
    )
    if not ctx.vfs.exists(rev_uri):
        header = (
            "# 快速迭代紀錄書 (Revision Log)\n\n"
            f"> 建立日期：{utc_now_label()}\n"
            "> 狀態帳本：[changelog.md](./changelog.md)\n\n"
            "## 1. 迭代紀錄清單\n"
        )
        ctx.vfs.write_text(rev_uri, header + section_block)
    else:
        existing = ctx.vfs.read_text(rev_uri)
        if f"### [{resolved}]" not in existing:
            ctx.vfs.write_text(rev_uri, existing.rstrip("\n") + "\n" + section_block)
    return PlanPrepareResult(resolved_param=resolved, summary="快速迭代推進", files=("revision_log.md",))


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

    in_fence = False
    for rel_idx, ln in enumerate(sec_lines[1:], start=1):
        stripped = ln.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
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
    tpl_u = SemanticUri("template", "revision_log.tmpl.md")
    if ctx.vfs.exists(tpl_u):
        md_res = verify_markdown_document(
            ctx,
            VerifyMarkdownInput(file_uri=rev_uri, template_uri=tpl_u, check_portability=True),
        )
        warnings = md_res.warnings
        if md_res.issues:
            return PlanGateResult(status="FAIL", files=("revision_log.md",), issues=(*md_res.issues, *warnings))
    else:
        scan_issues = _scan_placeholders_and_comments(ctx, "revision_log.md", text)
        if scan_issues:
            return PlanGateResult(status="FAIL", files=("revision_log.md",), issues=scan_issues)

    tag = f"### [{req.param}]" if req.param else "### ["
    pos = text.find(tag)
    if pos < 0:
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
    nxt = text.find("\n### [", pos + len(tag))
    sec_body = text[pos:nxt] if nxt >= 0 else text[pos:]
    start_line = text[:pos].count("\n") + 1
    field_issues = _check_revision_section_fields(sec_body, tag, start_line)
    if field_issues:
        return PlanGateResult(status="FAIL", files=("revision_log.md",), issues=(*field_issues, *warnings))
    if _UNCHECKED_RE.search(sec_body) is not None:
        return PlanGateResult(status="IN_PROGRESS", summary="快速迭代推進中", files=("revision_log.md",), issues=warnings)
    first_line = sec_body.splitlines()[0]
    title_part = first_line.replace(tag, "").strip()
    summary = f"快速迭代推進：{title_part}" if title_part and title_part != "快速迭代推進" else "快速迭代推進"
    return PlanGateResult(status="PASS", summary=summary, files=("revision_log.md",), issues=warnings)


def run_prepare_handoff(ctx: TaskContext, req: PlanPrepareRequest) -> PlanPrepareResult:
    """Prepare aw.handoff: auto-increment @01/@02 and scaffold handoff.md."""
    if req.raw_param:
        resolved = req.raw_param
    else:
        max_n = 0
        for st in req.ledger_steps:
            if st.action_id == "aw.handoff" and st.param:
                m = _SEQ_NUM_RE.match(st.param)
                if m is not None:
                    max_n = max(max_n, int(m.group(1)))
        resolved = f"{max_n + 1:02d}"
    h_uri = req.plan_dir.join("handoff.md")
    if not ctx.vfs.exists(h_uri):
        tmpl_uri = req.outputs[0].template if req.outputs else "template://handoff.tmpl.md"
        body = _read_template_or_fallback(
            ctx,
            tmpl_uri,
            (
                "# 中斷現場交接快照 (Handoff)\n\n"
                f"> 建立日期：{utc_now_label()}\n"
                "> 狀態帳本：[changelog.md](./changelog.md)\n\n"
                "## 1. 已完成事項\n\n- \n\n"
                "## 2. 下一步行動\n\n- \n"
            ),
        )
        ctx.vfs.write_text(h_uri, body)
    return PlanPrepareResult(resolved_param=resolved, summary="中斷現場凍結交接", files=("handoff.md",))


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
    tpl_u = SemanticUri("template", "handoff.tmpl.md")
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
    """Prepare hook for aw.todo: verify param ID and record lightweight binding without new file."""
    _ = ctx
    todo_id = (req.raw_param or "").strip()
    if not todo_id:
        raise YscbError(ErrorCode.CONFIG_INVALID, "aw.todo requires a param such as 'aw.todo@TODO-01'.")
    return PlanPrepareResult(
        resolved_param=todo_id,
        summary=f"處理待辦 {todo_id}",
        files=(),
    )


def run_check_todo(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.todo: verify bound TODO entry exists and is marked completed in TODO.md."""
    todo_id = (req.param or "").strip()
    if not todo_id:
        return PlanGateResult(
            status="FAIL",
            issues=(PlanGateIssue("TODO.md", "CONTRACT", "aw.todo step is missing @TODO-XX param.", "Use aw.todo@TODO-XX."),),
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
            if st.action_id.startswith("aw.research_") and st.param == req.param and st.files:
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
        if st.action_id == "aw.research_frame" and st.files:
            for fn in st.files:
                if fn.endswith(".md") and fn.startswith("R"):
                    return fn
    for st in reversed(req.ledger_steps):
        if st.action_id == "aw.research_frame" and st.files:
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
    """Prepare hook for aw.research_frame: scaffold R{NN}_{topic}.md once per topic."""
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
            "template://RXX_research_report.tmpl.md",
            (
                f"# 技術調研報告：{topic}\n\n"
                f"> 狀態帳本：[changelog.md](./changelog.md)\n\n"
                "## 1. 命題定義與限制邊界 (Problem Statement & Constraints)\n\n[待填寫]\n\n"
                "## 2. 現況盤點與事實證據 (Evidence & Baseline)\n\n[待填寫]\n\n"
                "## 3. 候選方案對比矩陣 (Options Comparison)\n\n[待填寫]\n\n"
                "## 4. 可行性驗證與風險評估 (Feasibility & Risks)\n\n[待填寫]\n\n"
                "## 5. 結論與落地建議 (Recommendation & Next Exit)\n\n[待填寫]\n"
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
                PlanGateIssue("RXX_research.md", "MISSING_FILE", "Research report file R{NN}_{topic}.md not found.", "Scaffold via aw.research_frame prepare."),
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
    tpl_u = SemanticUri("template", "RXX_research_report.tmpl.md")
    is_sec5 = section_hint.rstrip(".") == "5"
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
        if is_sec5 and res.unchecked_count > 0:
            return PlanGateResult(
                status="IN_PROGRESS",
                summary=f"調研定論待開發者簽核（尚餘 {res.unchecked_count} 項未勾選）",
                files=(fname,),
                status_label="WAITING_APPROVAL",
                issues=(
                    PlanGateIssue(
                        fname,
                        "CHECKLIST",
                        f"Section §5 still has {res.unchecked_count} unchecked developer sign-off item(s).",
                        "Confirm developer sign-off and check off '- [x]' in §5.",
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
    if is_sec5 and _UNCHECKED_RE.search(sec_body) is not None:
        return PlanGateResult(
            status="IN_PROGRESS",
            summary="調研定論待開發者簽核",
            files=(fname,),
            status_label="WAITING_APPROVAL",
            issues=(
                PlanGateIssue(
                    fname,
                    "CHECKLIST",
                    "Section §5 still has unchecked developer sign-off item(s).",
                    "Confirm developer sign-off and check off '- [x]' in §5.",
                    severity="INFO",
                ),
            ),
        )
    return PlanGateResult(status="PASS", summary=f"{pass_label}（{req.param or fname}）", files=(fname,))


def run_check_research_frame(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.research_frame: verify §1 Problem Statement."""
    return _check_research_section(ctx, req, section_hint="1.", pass_label="完成命題定界")


def run_check_research_evidence(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.research_evidence: verify §2 Evidence & Baseline."""
    return _check_research_section(ctx, req, section_hint="2.", pass_label="完成事實蒐證")


def run_check_research_analyze(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.research_analyze: verify §3 Options Comparison."""
    return _check_research_section(ctx, req, section_hint="3.", pass_label="完成方案對比")


def run_check_research_challenge(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.research_challenge: verify §4 Feasibility & Risks."""
    return _check_research_section(ctx, req, section_hint="4.", pass_label="完成風險驗證")


def run_check_research_conclude(ctx: TaskContext, req: PlanGateRequest) -> PlanGateResult:
    """Gate hook for aw.research_conclude: verify §5 Recommendation & Next Exit."""
    return _check_research_section(ctx, req, section_hint="5.", pass_label="完成調研定論")
