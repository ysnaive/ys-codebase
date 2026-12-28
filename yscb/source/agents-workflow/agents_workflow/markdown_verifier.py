"""Markdown CST structural verifier backing `AW_VERIFY_MARKDOWN_REF`.

Validates plan artifacts against `aw.template://*.tmpl.md` using AST 2.0 built-in `markdown`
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
from pathlib import PurePosixPath
import re
from typing import Final, Optional

from core.surface.sdk import SemanticUri, TaskContext, YscbError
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
from ._prof import prof_scope

_H2_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^##\s+(.+?)\s*$")
_H3_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^###\s+(.+?)\s*$")
_SECTION_NUM_RE: Final[re.Pattern[str]] = re.compile(r"^(\d+)(?:\.|\s|$)")
_UNCHECKED_BOX_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s+\[ \]\s+")
_PLACEHOLDER_RE: Final[re.Pattern[str]] = re.compile(
    r"\[(?:"
    r"待(?:填寫|補充|確認|展開|撰寫|補齊|收斂|於|定|補)[^\]]*|"
    r"填寫[^\]]*|"
    r"YYYY-MM-DD[^\]]*|"
    r"功能名稱|計畫名稱|計畫目錄名稱|所屬主計畫|主題名稱|需求名稱|路徑|"
    r"文檔路徑或免更|源碼檔案|已更新(?:\s*/\s*免更)?|修訂簡述|待辦描述|Model|"
    r"平台宣告[^\]]*|"
    r"To be (?:filled|confirmed|completed|determined|added|written)[^\]]*|"
    r"Fill in[^\]]*|Placeholder[^\]]*|Describe [^\]]*|Insert [^\]]*|"
    r"Pending(?:\s*[—-][^\]]*)?|"
    r"type\(scope\):[^\]]*|"
    r"TBD(?:\b[^\]]*)?|TODO(?:_PLACEHOLDER|[:\s][^\]]*)"
    r")\](?!\()"
)
_PORTABILITY_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:"
    r"file:///|"
    r"(?<![A-Za-z0-9_])[A-Za-z]:\\[^\s'\"`)]+|"
    r"(?<![A-Za-z0-9_])[A-Za-z]:/(?i:Users|Windows|Program Files|agents_workspace)|"
    r"/(?:Users|home)/[A-Za-z0-9._-]+/"
    r")"
)
_NEGATION_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:非|不|無|免|(?:^|\b)(?:NOT|NO|NON)\b)",
    re.IGNORECASE,
)
_BRACKET_PLACEHOLDER_RE: Final[re.Pattern[str]] = re.compile(r"\[[^\[\]\n]{2,80}\](?![\(\[:])")
_REV_TAG_RE: Final[re.Pattern[str]] = re.compile(r"^\[REV-\d+\]$")
_KNOWN_VERDICT_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "[測試通過]",
        "[跳過/免測]",
        "[PASS]",
        "[PASSED]",
        "[FAIL]",
        "[WARN]",
        "[SKIPPED]",
        "[SKIPPED/WAIVED]",
        "[WAIVED]",
    }
)
_CJK_RUN_RE: Final[re.Pattern[str]] = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]+")
_CJK_CONNECTOR_RE: Final[re.Pattern[str]] = re.compile(r"[與及和的之]")
_ASCII_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[a-z0-9]{3,}")
_ASCII_STOPWORDS: Final[frozenset[str]] = frozenset(
    {"the", "and", "for", "with", "from", "that", "this", "into", "over", "under", "non", "not"}
)
_PHASE_PAREN_RE: Final[re.Pattern[str]] = re.compile(r"^p\d+(?:-\d+)?$")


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


def _collect_excluded_code_spans(
    regions: Sequence[SyntaxRegion],
    *,
    include_inline: bool = True,
) -> tuple[tuple[int, int], ...]:
    kinds = ("fenced_code_block", "code_span") if include_inline else ("fenced_code_block",)
    spans: list[tuple[int, int]] = []
    for reg in regions:
        if reg.kind in kinds:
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


def _match_overlaps_code(
    line: str,
    line_start_byte: int,
    match: re.Match[str],
    code_spans: Sequence[tuple[int, int]],
) -> bool:
    m_start = line_start_byte + len(line[: match.start()].encode("utf-8"))
    m_end = line_start_byte + len(line[: match.end()].encode("utf-8"))
    return _overlaps_any(m_start, max(m_start + 1, m_end), code_spans)


def _display_uri_rel_to_project(ctx: TaskContext, uri: SemanticUri) -> str:
    try:
        t_hp = ctx.vfs.try_get_physical_path(uri)
        p_hp = ctx.vfs.try_get_physical_path(SemanticUri.parse("project://"))
    except (ValueError, YscbError):
        return str(uri)
    if t_hp is None or p_hp is None:
        return str(uri)
    t_parts = [p for p in PurePosixPath(str(t_hp).replace("\\", "/")).parts if p not in ("", ".")]
    b_parts = [p for p in PurePosixPath(str(p_hp).replace("\\", "/")).parts if p not in ("", ".")]
    common = 0
    limit = min(len(t_parts), len(b_parts))
    while common < limit and t_parts[common] == b_parts[common]:
        common += 1
    up = [".."] * (len(b_parts) - common)
    down = t_parts[common:]
    return "/".join((*up, *down)) or "."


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


def _extract_template_placeholders(
    tmpl_text: str,
    tmpl_code_spans: Sequence[tuple[int, int]],
) -> frozenset[str]:
    tmpl_bytes = tmpl_text.encode("utf-8")
    starts = _line_byte_starts(tmpl_bytes)
    found: set[str] = set()
    for idx, line in enumerate(tmpl_text.splitlines()):
        lb = starts[idx] if idx < len(starts) else len(tmpl_bytes)
        for m in _BRACKET_PLACEHOLDER_RE.finditer(line):
            if _match_overlaps_code(line, lb, m, tmpl_code_spans):
                continue
            tok = m.group(0)
            inner = tok[1:-1].strip()
            if not inner or inner in ("x", "X", "/", "-"):
                continue
            if tok in _KNOWN_VERDICT_TOKENS or _REV_TAG_RE.match(tok) is not None:
                continue
            found.add(tok)
    return frozenset(found)


def _heading_title_variants(raw: str) -> tuple[str, ...]:
    no_num = re.sub(r"^\d+(?:\.\d+)*\.?\s*", "", raw.strip())
    main = re.sub(r"\s+", " ", re.sub(r"\([^)]*\)", "", no_num)).strip().lower()
    variants: list[str] = []
    if main:
        variants.append(main)
    for paren in re.findall(r"\(([^)]+)\)", no_num):
        p_norm = re.sub(r"\s+", " ", paren).strip().lower()
        if p_norm and _PHASE_PAREN_RE.match(p_norm) is None and p_norm not in variants:
            variants.append(p_norm)
    return tuple(variants)


def _heading_semantic_tokens(title: str) -> frozenset[str]:
    tokens: set[str] = set()
    for run in _CJK_RUN_RE.findall(_CJK_CONNECTOR_RE.sub(" ", title)):
        if len(run) >= 2:
            for i in range(len(run) - 1):
                tokens.add(run[i : i + 2])
    for word in _ASCII_WORD_RE.findall(title):
        if word not in _ASCII_STOPWORDS:
            tokens.add(word)
    return frozenset(tokens)


def _heading_matches(expected_raw: str, actual_raw: str) -> bool:
    exp_neg = _NEGATION_HEADING_RE.search(expected_raw) is not None
    act_neg = _NEGATION_HEADING_RE.search(actual_raw) is not None
    if exp_neg != act_neg:
        return False
    exp_variants = _heading_title_variants(expected_raw)
    act_variants = _heading_title_variants(actual_raw)
    if not exp_variants or not act_variants:
        return False
    for ev in exp_variants:
        for av in act_variants:
            if ev == av or (len(av) >= 2 and av in ev) or (len(ev) >= 2 and ev in av):
                return True
    exp_tokens: set[str] = set()
    for ev in exp_variants:
        exp_tokens.update(_heading_semantic_tokens(ev))
    act_tokens: set[str] = set()
    for av in act_variants:
        act_tokens.update(_heading_semantic_tokens(av))
    return bool(exp_tokens & act_tokens)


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
    tpl_display = _display_uri_rel_to_project(ctx, req.template_uri)
    if not ctx.vfs.exists(req.file_uri):
        return VerifyMarkdownOutput(
            issues=(
                PlanGateIssue(
                    file=file_label,
                    category="MISSING_FILE",
                    message=f"Target Markdown file not found: '{req.file_uri}'.",
                    fix_hint=f"Create '{file_label}' from template '{tpl_display}'.",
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
    with prof_scope(ctx, "Aw/VerifyMdRegions"):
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

    doc_fenced_spans = _collect_excluded_code_spans(doc_regions, include_inline=False)
    tmpl_fenced_spans = _collect_excluded_code_spans(tmpl_regions, include_inline=False)
    doc_sections = _extract_h2_sections(doc_text, doc_fenced_spans)
    tmpl_sections = _extract_h2_sections(tmpl_text, tmpl_fenced_spans)
    preamble_end_line = doc_sections[0].start_line - 1 if doc_sections else len(doc_lines)
    if req.section_heading_prefix:
        expected_sections = [s for s in tmpl_sections if _match_prefix(s, req.section_heading_prefix)]
        scoped_doc_sections = [s for s in doc_sections if _match_prefix(s, req.section_heading_prefix)]
        active_line_ranges: list[tuple[int, int]] = [(0, preamble_end_line)]
        for sec in scoped_doc_sections:
            active_line_ranges.append((sec.start_line - 1, sec.start_line + len(sec.body_lines)))
    elif req.ignore_extra_sections:
        expected_sections = tmpl_sections
        scoped_doc_sections = [
            act for act in doc_sections
            if any(_heading_matches(exp.raw_heading, act.raw_heading) for exp in expected_sections)
        ]
        active_line_ranges = [(0, preamble_end_line)]
        for sec in scoped_doc_sections:
            active_line_ranges.append((sec.start_line - 1, sec.start_line + len(sec.body_lines)))
    else:
        expected_sections = tmpl_sections
        scoped_doc_sections = doc_sections
        active_line_ranges = [(0, len(doc_lines))]

    active_byte_spans: list[tuple[int, int]] = []
    active_line_indices: set[int] = set()
    for l_start, l_end in active_line_ranges:
        if l_end <= l_start:
            continue
        b_start = doc_line_starts[l_start] if l_start < len(doc_line_starts) else len(doc_bytes)
        b_end = doc_line_starts[l_end] if l_end < len(doc_lines) else len(doc_bytes)
        if b_end > b_start:
            active_byte_spans.append((b_start, b_end))
        active_line_indices.update(range(l_start, l_end))
    active_byte_spans.sort()

    dyn_tokens = _extract_template_placeholders(tmpl_text, tmpl_code_spans)
    dyn_placeholder_re: Optional[re.Pattern[str]] = (
        re.compile("(?:" + "|".join(re.escape(tok) for tok in sorted(dyn_tokens, key=len, reverse=True)) + r")(?![\(\[])")
        if dyn_tokens
        else None
    )

    comment_spans = extract_html_comment_byte_spans(doc_bytes, doc_regions)
    for c_start, c_end in comment_spans:
        if _overlaps_any(c_start, c_end, doc_code_spans):
            continue
        if not _overlaps_any(c_start, c_end, active_byte_spans):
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

    for idx in sorted(active_line_indices):
        line = doc_lines[idx]
        lb = doc_line_starts[idx] if idx < len(doc_line_starts) else len(doc_bytes)
        reported_ph_spans: list[tuple[int, int]] = []
        for m_ph in _PLACEHOLDER_RE.finditer(line):
            if _match_overlaps_code(line, lb, m_ph, doc_code_spans):
                continue
            reported_ph_spans.append((m_ph.start(), m_ph.end()))
            issues.append(
                PlanGateIssue(
                    file=file_label,
                    category="PLACEHOLDER",
                    message=f"Unreplaced template placeholder '{m_ph.group(0)}' on line {idx + 1}.",
                    fix_hint="Replace all template placeholders with concrete content.",
                    line=idx + 1,
                )
            )
        if dyn_placeholder_re is not None:
            for m_dyn in dyn_placeholder_re.finditer(line):
                if _match_overlaps_code(line, lb, m_dyn, doc_code_spans):
                    continue
                ms, me = m_dyn.start(), m_dyn.end()
                if any(not (re_ <= ms or rs >= me) for rs, re_ in reported_ph_spans):
                    continue
                reported_ph_spans.append((ms, me))
                issues.append(
                    PlanGateIssue(
                        file=file_label,
                        category="PLACEHOLDER",
                        message=f"Unreplaced template placeholder '{m_dyn.group(0)}' on line {idx + 1}.",
                        fix_hint="Replace all template placeholders with concrete content.",
                        line=idx + 1,
                    )
                )
        if req.check_portability:
            for m_port in _PORTABILITY_RE.finditer(line):
                if _match_overlaps_code(line, lb, m_port, doc_code_spans):
                    continue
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

    missing_headings: list[str] = []
    missing_h3: list[str] = []
    for exp in expected_sections:
        matched_act = next(
            (act for act in scoped_doc_sections if _heading_matches(exp.raw_heading, act.raw_heading)),
            None,
        )
        if matched_act is None:
            missing_headings.append(exp.raw_heading)
            continue
        for exp_h3 in exp.h3_headings:
            if not any(_heading_matches(exp_h3, act_h3) for act_h3 in matched_act.h3_headings):
                missing_h3.append(f"{exp.raw_heading} -> ### {exp_h3}")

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
                    f"Re-read '{tpl_display}' and restore missing section(s): {joined_miss}."
                    if triage == "FULL_REWRITE"
                    else f"Patch missing section(s) in '{file_label}': {joined_miss}."
                ),
            )
        )
    if missing_h3:
        joined_h3 = ", ".join(missing_h3)
        issues.append(
            PlanGateIssue(
                file=file_label,
                category="SECTION_STRUCTURE",
                message=f"Missing required template H3 sub-section(s): {joined_h3}.",
                fix_hint=f"Restore missing H3 sub-section(s) from '{tpl_display}': {joined_h3}.",
            )
        )

    unchecked_by_section: dict[str, int] = {}
    section_bodies: dict[str, str] = {}
    total_unchecked = 0
    if not req.section_heading_prefix:
        preamble_unchecked = 0
        for idx in range(preamble_end_line):
            line = doc_lines[idx]
            lb = doc_line_starts[idx] if idx < len(doc_line_starts) else len(doc_bytes)
            m_box = _UNCHECKED_BOX_RE.match(line)
            if m_box is not None and not _match_overlaps_code(line, lb, m_box, doc_code_spans):
                preamble_unchecked += 1
        if preamble_unchecked > 0:
            unchecked_by_section["_preamble"] = preamble_unchecked
            total_unchecked += preamble_unchecked
    for sec in scoped_doc_sections:
        body_text = "\n".join(sec.body_lines)
        section_bodies[sec.section_key] = body_text
        cnt = 0
        for rel_i, line in enumerate(sec.body_lines):
            abs_idx = sec.start_line + rel_i
            lb = doc_line_starts[abs_idx] if abs_idx < len(doc_line_starts) else len(doc_bytes)
            m_box = _UNCHECKED_BOX_RE.match(line)
            if m_box is not None and not _match_overlaps_code(line, lb, m_box, doc_code_spans):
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
