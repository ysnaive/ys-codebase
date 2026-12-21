"""Markdown CST structural verifier backing `AW_VERIFY_MARKDOWN_REF`.

Validates plan artifacts against `template://*.tmpl.md` using AST 2.0 built-in `markdown`
regions and headings:
- Immutable top metadata & absence of residual HTML comments / dynamic `[...]` placeholders
  outside fenced code blocks and inline code spans
- Heading alignment with negation-aware matching and `<50% QUICK_PATCH` vs `>=50% FULL_REWRITE`
- Optional H2 section slicing (`section_heading_prefix`) for `P{XX}-{YY}_auto.md`
- Per-H2 section unchecked task counts (`unchecked_by_section`) and bodies (`section_bodies`)
- Portability warning check for local absolute paths (`file:///`, `C:\\`, `/Users/`, `/home/`)
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import re
from typing import Final, Optional

from core.surface.sdk import TaskContext
from yscb.agents_workflow.sdk import (
    PlanGateIssue,
    VerifyMarkdownInput,
    VerifyMarkdownOutput,
)
from yscb.ast.sdk import SyntaxRegion

from .ast_adapter import (
    MarkdownRegionItem,
    extract_html_comment_byte_spans,
    query_markdown_regions_chunked,
)

_H2_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^##\s+(.+?)\s*$")
_H3_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^###\s+(.+?)\s*$")
_SECTION_NUM_RE: Final[re.Pattern[str]] = re.compile(r"^(\d+)(?:\.|\s|$)")
_UNCHECKED_BOX_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s+\[ \]\s+")
_PLACEHOLDER_RE: Final[re.Pattern[str]] = re.compile(
    r"\[(?:待填寫|填寫[^\]]*|YYYY-MM-DD[^\]]*|功能名稱|計畫名稱|所屬主計畫|平台宣告[^\]]*|TBD|TODO_PLACEHOLDER)\]"
)
_PORTABILITY_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:file:///|[A-Za-z]:\\(?:Users|Windows|Program Files|agents_workspace)|/(?:Users|home)/[A-Za-z0-9._-]+/)"
)
_NEGATION_HEADING_RE: Final[re.Pattern[str]] = re.compile(r"(?:^|\s)(?:非|不|無|免|NOT|NO)\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class _ParsedH2Section:
    raw_heading: str
    section_key: str
    start_line: int
    body_lines: tuple[str, ...]
    h3_headings: tuple[str, ...]


def _line_byte_starts(raw_bytes: bytes) -> list[int]:
    starts = [0]
    pos = 0
    while True:
        nl = raw_bytes.find(b"\n", pos)
        if nl < 0:
            break
        starts.append(nl + 1)
        pos = nl + 1
    return starts


def _collect_excluded_code_spans(regions: Sequence[SyntaxRegion]) -> tuple[tuple[int, int], ...]:
    spans: list[tuple[int, int]] = []
    for reg in regions:
        if reg.kind in ("fenced_code_block", "code_span"):
            spans.append((reg.span.start_byte, reg.span.end_byte))
    spans.sort()
    return tuple(spans)


def _overlaps_any(start: int, end: int, spans: Sequence[tuple[int, int]]) -> bool:
    for s_b, e_b in spans:
        if e_b <= start:
            continue
        if s_b >= end:
            break
        return True
    return False


def _extract_h2_sections(
    text: str,
    code_spans: Sequence[tuple[int, int]],
) -> list[_ParsedH2Section]:
    raw_bytes = text.encode("utf-8")
    starts = _line_byte_starts(raw_bytes)
    lines = text.splitlines()
    sections: list[_ParsedH2Section] = []
    cur_heading: Optional[str] = None
    cur_key = ""
    cur_start = 1
    cur_body: list[str] = []
    cur_h3: list[str] = []

    for idx, line in enumerate(lines):
        line_b = starts[idx] if idx < len(starts) else len(raw_bytes)
        in_code = _overlaps_any(line_b, line_b + max(1, len(line.encode("utf-8"))), code_spans)
        if not in_code:
            m2 = _H2_LINE_RE.match(line)
            if m2 is not None:
                if cur_heading is not None:
                    sections.append(
                        _ParsedH2Section(
                            raw_heading=cur_heading,
                            section_key=cur_key,
                            start_line=cur_start,
                            body_lines=tuple(cur_body),
                            h3_headings=tuple(cur_h3),
                        )
                    )
                cur_heading = m2.group(1).strip()
                m_num = _SECTION_NUM_RE.match(cur_heading)
                cur_key = m_num.group(1) if m_num is not None else cur_heading
                cur_start = idx + 1
                cur_body = []
                cur_h3 = []
                continue
            m3 = _H3_LINE_RE.match(line)
            if m3 is not None and cur_heading is not None:
                cur_h3.append(m3.group(1).strip())
        if cur_heading is not None:
            cur_body.append(line)

    if cur_heading is not None:
        sections.append(
            _ParsedH2Section(
                raw_heading=cur_heading,
                section_key=cur_key,
                start_line=cur_start,
                body_lines=tuple(cur_body),
                h3_headings=tuple(cur_h3),
            )
        )
    return sections


def _normalize_heading_title(raw: str) -> str:
    no_num = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", raw.strip())
    no_paren = re.sub(r"\([^)]*\)", "", no_num)
    return re.sub(r"\s+", " ", no_paren).strip().lower()


def _heading_matches(expected_raw: str, actual_raw: str) -> bool:
    exp_neg = _NEGATION_HEADING_RE.search(expected_raw) is not None
    act_neg = _NEGATION_HEADING_RE.search(actual_raw) is not None
    if exp_neg != act_neg:
        return False
    exp_num_m = _SECTION_NUM_RE.match(expected_raw.strip())
    act_num_m = _SECTION_NUM_RE.match(actual_raw.strip())
    if exp_num_m is not None and act_num_m is not None and exp_num_m.group(1) == act_num_m.group(1):
        return True
    exp_norm = _normalize_heading_title(expected_raw)
    act_norm = _normalize_heading_title(actual_raw)
    if not exp_norm or not act_norm:
        return False
    return exp_norm == act_norm or exp_norm in act_norm or act_norm in exp_norm


def _match_prefix(section: _ParsedH2Section, prefix: str) -> bool:
    clean = prefix.strip()
    if not clean:
        return True
    if section.raw_heading.startswith(clean):
        return True
    num_clean = clean.rstrip(".")
    return section.section_key == num_clean


def verify_markdown_document(
    ctx: TaskContext,
    req: VerifyMarkdownInput,
) -> VerifyMarkdownOutput:
    """Verify a Markdown artifact against its template using AST 2.0 built-in markdown regions."""
    file_label = req.file_uri.name or str(req.file_uri)
    if not ctx.vfs.exists(req.file_uri):
        return VerifyMarkdownOutput(
            issues=(
                PlanGateIssue(
                    file=file_label,
                    category="MISSING_FILE",
                    message=f"Target Markdown file not found: '{req.file_uri}'.",
                    fix_hint=f"Create '{file_label}' from template '{req.template_uri}'.",
                ),
            )
        )
    if not ctx.vfs.exists(req.template_uri):
        return VerifyMarkdownOutput(
            issues=(
                PlanGateIssue(
                    file=file_label,
                    category="MISSING_TEMPLATE",
                    message=f"Template file not found: '{req.template_uri}'.",
                    fix_hint="Run 'yscb aw release' or verify template URI.",
                ),
            )
        )

    doc_text = ctx.vfs.read_text(req.file_uri)
    tmpl_text = ctx.vfs.read_text(req.template_uri)
    regions_map = query_markdown_regions_chunked(
        ctx,
        (
            MarkdownRegionItem(path="__doc__.md", content=doc_text),
            MarkdownRegionItem(path="__tmpl__.md", content=tmpl_text),
        ),
    )
    doc_regions = regions_map["__doc__.md"].regions
    tmpl_regions = regions_map["__tmpl__.md"].regions

    doc_bytes = doc_text.encode("utf-8")
    doc_code_spans = _collect_excluded_code_spans(doc_regions)
    tmpl_code_spans = _collect_excluded_code_spans(tmpl_regions)
    doc_line_starts = _line_byte_starts(doc_bytes)
    doc_lines = doc_text.splitlines()

    issues: list[PlanGateIssue] = []
    warnings: list[PlanGateIssue] = []

    if not any(line.startswith("# ") for line in doc_lines[:10]):
        issues.append(
            PlanGateIssue(
                file=file_label,
                category="HEADER",
                message="Missing top-level '# ' title header in document.",
                fix_hint="Add a top-level '# <Title>' heading matching the template.",
                line=1,
            )
        )

    comment_spans = extract_html_comment_byte_spans(doc_bytes, doc_regions)
    for c_start, c_end in comment_spans:
        if _overlaps_any(c_start, c_end, doc_code_spans):
            continue
        line_no = doc_bytes[:c_start].count(b"\n") + 1
        issues.append(
            PlanGateIssue(
                file=file_label,
                category="HTML_COMMENT",
                message="Residual HTML comment ('<!-- ... -->') found outside code blocks.",
                fix_hint="Remove template instructional HTML comments before verification.",
                line=line_no,
            )
        )

    for idx, line in enumerate(doc_lines):
        lb = doc_line_starts[idx] if idx < len(doc_line_starts) else len(doc_bytes)
        le = lb + len(line.encode("utf-8"))
        if _overlaps_any(lb, max(lb + 1, le), doc_code_spans):
            continue
        m_ph = _PLACEHOLDER_RE.search(line)
        if m_ph is not None:
            issues.append(
                PlanGateIssue(
                    file=file_label,
                    category="PLACEHOLDER",
                    message=f"Unreplaced template placeholder '{m_ph.group(0)}' on line {idx + 1}.",
                    fix_hint="Replace all template placeholders with concrete content.",
                    line=idx + 1,
                )
            )
        if req.check_portability:
            m_port = _PORTABILITY_RE.search(line)
            if m_port is not None:
                warnings.append(
                    PlanGateIssue(
                        file=file_label,
                        category="PORTABILITY",
                        message=f"Non-portable local absolute path fragment '{m_port.group(0)}' on line {idx + 1}.",
                        fix_hint="Prefer workspace-relative or SemanticUri paths over machine-local absolute paths.",
                        severity="WARN",
                        line=idx + 1,
                    )
                )

    doc_sections = _extract_h2_sections(doc_text, doc_code_spans)
    tmpl_sections = _extract_h2_sections(tmpl_text, tmpl_code_spans)
    if req.section_heading_prefix:
        expected_sections = [s for s in tmpl_sections if _match_prefix(s, req.section_heading_prefix)]
        scoped_doc_sections = [s for s in doc_sections if _match_prefix(s, req.section_heading_prefix)]
    else:
        expected_sections = tmpl_sections
        scoped_doc_sections = doc_sections

    missing_headings: list[str] = []
    for exp in expected_sections:
        if not any(_heading_matches(exp.raw_heading, act.raw_heading) for act in scoped_doc_sections):
            missing_headings.append(exp.raw_heading)

    if expected_sections and missing_headings:
        ratio = len(missing_headings) / len(expected_sections)
        triage = "FULL_REWRITE" if ratio >= 0.5 else "QUICK_PATCH"
        joined_miss = ", ".join(missing_headings)
        issues.append(
            PlanGateIssue(
                file=file_label,
                category="SECTION_STRUCTURE",
                message=f"[TRIAGE: {triage}] Missing required template section(s): {joined_miss}.",
                fix_hint=(
                    f"Re-read '{req.template_uri}' and restore missing section(s): {joined_miss}."
                    if triage == "FULL_REWRITE"
                    else f"Patch missing section(s) in '{file_label}': {joined_miss}."
                ),
            )
        )

    unchecked_by_section: dict[str, int] = {}
    section_bodies: dict[str, str] = {}
    total_unchecked = 0
    for sec in scoped_doc_sections:
        body_text = "\n".join(sec.body_lines)
        section_bodies[sec.section_key] = body_text
        cnt = 0
        for rel_i, line in enumerate(sec.body_lines):
            abs_idx = sec.start_line + rel_i
            lb = doc_line_starts[abs_idx] if abs_idx < len(doc_line_starts) else len(doc_bytes)
            le = lb + len(line.encode("utf-8"))
            if _overlaps_any(lb, max(lb + 1, le), doc_code_spans):
                continue
            if _UNCHECKED_BOX_RE.match(line) is not None:
                cnt += 1
        unchecked_by_section[sec.section_key] = cnt
        total_unchecked += cnt

    return VerifyMarkdownOutput(
        issues=tuple(issues),
        warnings=tuple(warnings),
        unchecked_count=total_unchecked,
        unchecked_by_section=unchecked_by_section,
        section_bodies=section_bodies,
    )
