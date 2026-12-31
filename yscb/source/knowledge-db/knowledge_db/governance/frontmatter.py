"""BOM/CRLF-safe Markdown frontmatter parser and managed/unmanaged dual-table classifier."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import hashlib
import json
import re
from typing import Final, Literal, Optional

from ..store.models import ManagedDocRow, UnmanagedDocRow
from ..sync.coordinator import DocClassifierFn

MANAGED_SIGNATURE_KEYS: Final[frozenset[str]] = frozenset(
    {"doc_type", "source_paths", "related_docs"}
)
ALLOWED_DOC_STATUSES: Final[frozenset[str]] = frozenset(
    {"draft", "active", "deprecated", "archived"}
)
_DATE_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_KEY_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$")


@dataclass(frozen=True, slots=True)
class ParsedDocClassification:
    """Result of classifying a Markdown file into managed_docs or unmanaged_docs."""

    managed: Optional[ManagedDocRow]
    unmanaged: Optional[UnmanagedDocRow]
    frontmatter_end_line: int


def _strip_yaml_inline_comment(raw: str) -> str:
    in_quote: Optional[str] = None
    escaped = False
    out: list[str] = []
    idx = 0
    length = len(raw)
    while idx < length:
        ch = raw[idx]
        if in_quote == '"':
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_quote = None
            idx += 1
            continue
        if in_quote == "'":
            out.append(ch)
            if ch == "'":
                if idx + 1 < length and raw[idx + 1] == "'":
                    out.append("'")
                    idx += 2
                    continue
                in_quote = None
            idx += 1
            continue
        if ch in ('"', "'") and (not out or out[-1].isspace() or out[-1] in ("[", ",")):
            in_quote = ch
            out.append(ch)
            idx += 1
            continue
        if ch == "#" and (idx == 0 or raw[idx - 1].isspace()):
            break
        out.append(ch)
        idx += 1
    return "".join(out).strip()


def _is_valid_single_quoted(text: str) -> bool:
    if len(text) < 2 or text[0] != "'" or text[-1] != "'":
        return False
    idx = 1
    end = len(text) - 1
    while idx < end:
        if text[idx] == "'":
            if idx + 1 < end and text[idx + 1] == "'":
                idx += 2
                continue
            return False
        idx += 1
    return True


def _unquote_scalar(raw: str) -> str:
    s = _strip_yaml_inline_comment(raw)
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded.strip()
        except json.JSONDecodeError:
            pass
        return s
    if _is_valid_single_quoted(s):
        return s[1:-1].replace("''", "'").strip()
    return s


def _split_inline_list_items(inner: str) -> Optional[list[str]]:
    items: list[str] = []
    buf: list[str] = []
    in_quote: Optional[str] = None
    escaped = False
    idx = 0
    length = len(inner)
    while idx < length:
        ch = inner[idx]
        if in_quote == '"':
            buf.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_quote = None
            idx += 1
            continue
        if in_quote == "'":
            buf.append(ch)
            if ch == "'":
                if idx + 1 < length and inner[idx + 1] == "'":
                    buf.append("'")
                    idx += 2
                    continue
                in_quote = None
            idx += 1
            continue
        if ch in ('"', "'") and not "".join(buf).strip():
            in_quote = ch
            buf.append(ch)
            idx += 1
            continue
        if ch == ",":
            part = "".join(buf).strip()
            if part:
                items.append(part)
            buf.clear()
            idx += 1
            continue
        buf.append(ch)
        idx += 1
    if in_quote is not None:
        return None
    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return items


def _parse_inline_list(raw: str) -> Optional[list[str]]:
    s = raw.strip()
    if not (s.startswith("[") and s.endswith("]")):
        return None
    inner = s[1:-1].strip()
    if not inner:
        return []
    try:
        loaded = json.loads(s)
        if isinstance(loaded, list):
            if any(not isinstance(x, str) for x in loaded):
                return None
            return [x.strip() for x in loaded if x.strip()]
    except json.JSONDecodeError:
        pass
    parts = _split_inline_list_items(inner)
    if parts is None:
        return None
    out: list[str] = []
    for part in parts:
        val = _unquote_scalar(part)
        if val:
            out.append(val)
    return out


def _parse_leading_frontmatter(norm_text: str) -> tuple[Optional[dict[str, str | list[str]]], int, list[str]]:
    """Parse leading YAML-subset frontmatter starting at line 1; returns (fields, end_line, errors)."""
    lines = norm_text.split("\n")
    if not lines or lines[0].strip() != "---":
        return (None, 0, [])

    end_idx = -1
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx < 0:
        return (None, 0, [])

    fields: dict[str, str | list[str]] = {}
    parse_errors: list[str] = []
    cur_list_key: Optional[str] = None

    for raw_ln in lines[1:end_idx]:
        stripped = raw_ln.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped == "-" or stripped.startswith(("- ", "-\t")):
            if cur_list_key is not None and isinstance(fields.get(cur_list_key), list):
                lst = fields[cur_list_key]
                if isinstance(lst, list):
                    item_val = _unquote_scalar(stripped[1:].strip()) if len(stripped) > 1 else ""
                    if item_val:
                        lst.append(item_val)
            else:
                parse_errors.append(f"Unexpected list item in frontmatter: {stripped}")
            continue
        m = _KEY_LINE_RE.match(raw_ln)
        if not m:
            cur_list_key = None
            continue
        key = m.group(1).strip()
        val_raw = _strip_yaml_inline_comment(m.group(2))
        if not val_raw:
            fields[key] = []
            cur_list_key = key
            continue
        cur_list_key = None
        inline_list = _parse_inline_list(val_raw)
        if inline_list is not None:
            fields[key] = inline_list
        else:
            fields[key] = _unquote_scalar(val_raw)
    return (fields, end_idx + 1, parse_errors)


def _extract_first_heading(norm_text: str, start_line: int) -> str:
    for line in norm_text.split("\n")[start_line:]:
        st = line.strip()
        if st.startswith("#"):
            title = st.lstrip("#").strip()
            if title:
                return title
    return ""


def classify_markdown_document(
    file_path: str,
    raw_text: str,
    ref_edges: Sequence[dict[str, object]],
) -> ParsedDocClassification:
    """Classify one Markdown file into managed_docs or unmanaged_docs with open-tag D1 header diagnostics."""
    norm = raw_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    content_hash = hashlib.blake2b(norm.encode("utf-8"), digest_size=8).hexdigest()
    fields, fm_end_line, parse_errors = _parse_leading_frontmatter(norm)

    if fields is None or not (set(fields.keys()) & MANAGED_SIGNATURE_KEYS):
        fm_kind: Literal["none", "other"] = "none" if fields is None else "other"
        title = _extract_first_heading(norm, fm_end_line)
        return ParsedDocClassification(
            managed=None,
            unmanaged=UnmanagedDocRow(
                file_path=file_path,
                title=title,
                frontmatter_kind=fm_kind,
                content_hash=content_hash,
            ),
            frontmatter_end_line=fm_end_line,
        )

    issues: list[str] = list(parse_errors)
    missing_req: list[str] = []

    raw_dtype = fields.get("doc_type")
    doc_type = raw_dtype.strip() if isinstance(raw_dtype, str) else ""
    if not doc_type:
        missing_req.append("doc_type")

    raw_status = fields.get("status")
    status = raw_status.strip() if isinstance(raw_status, str) else ""
    if not status:
        missing_req.append("status")
    elif status not in ALLOWED_DOC_STATUSES:
        issues.append(f"status '{status}' 非法（允許值: draft | active | deprecated | archived）")

    if missing_req:
        issues.insert(0, f"託管文檔 Header 缺少必填欄位: {', '.join(missing_req)}")

    raw_sp = fields.get("source_paths", [])
    if isinstance(raw_sp, list):
        source_paths = [s for s in raw_sp if s]
    else:
        source_paths = []
        issues.append("source_paths 必須為字串陣列")

    raw_rd = fields.get("related_docs", [])
    if isinstance(raw_rd, list):
        related_docs = [s for s in raw_rd if s]
    else:
        related_docs = []
        issues.append("related_docs 必須為字串陣列")

    raw_lu = fields.get("last_updated", "")
    last_updated = raw_lu.strip() if isinstance(raw_lu, str) else ""
    if last_updated and not _DATE_RE.match(last_updated):
        issues.append(f"last_updated '{last_updated}' 格式錯誤（須為 YYYY-MM-DD）")

    filtered_refs = [
        edge for edge in ref_edges if int(str(edge.get("line", 0) or 0)) > fm_end_line
    ]
    managed_row = ManagedDocRow(
        file_path=file_path,
        doc_type=doc_type,
        status=status,
        source_paths_json=json.dumps(source_paths, ensure_ascii=False),
        related_docs_json=json.dumps(related_docs, ensure_ascii=False),
        last_updated=last_updated,
        header_issues_json=json.dumps(issues, ensure_ascii=False),
        doc_refs_json=json.dumps(filtered_refs, ensure_ascii=False),
        content_hash=content_hash,
    )
    return ParsedDocClassification(managed=managed_row, unmanaged=None, frontmatter_end_line=fm_end_line)


def make_doc_classifier() -> DocClassifierFn:
    """Build an open-tag DocClassifierFn callback for sync_docs_workspace."""

    def _classify(
        file_path: str,
        raw_text: str,
        ref_edges: Sequence[dict[str, object]],
    ) -> tuple[Optional[ManagedDocRow], Optional[UnmanagedDocRow]]:
        res = classify_markdown_document(file_path, raw_text, ref_edges)
        return (res.managed, res.unmanaged)

    return _classify
