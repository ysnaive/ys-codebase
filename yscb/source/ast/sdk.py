"""YS-Codebase 2.0 AST public read-only contract facade (`yscb.ast.sdk`).

Provides immutable coordinate and symbol graph DTOs, zero-I/O selector parsing,
Contributes 2.0 flat extension point definitions, configuration schema, 12
orthogonal TaskRef descriptors, and the `AST_INDEX_UPDATED_EVENT` contract.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
import re
from typing import Annotated, Final, Literal, Optional, TypeAlias

from core.surface.sdk import (
    Arg,
    ContribField,
    EventMetadata,
    ExitCodeProvider,
    ExtensionPointSpec,
    HumanRenderable,
    MergeStrategy,
    Option,
    SemanticUri,
    TaskRef,
    define_event,
)
from core.surface.sdk.advanced import TaskId

JsonScalar: TypeAlias = str | int | float | bool | None
VisibilityFilter: TypeAlias = Literal["public", "non-private", "protected", "internal", "private"]
BindingFilter: TypeAlias = Literal["static", "non-static"]
MemberCategoryFilter: TypeAlias = Literal["methods", "fields", "properties", "types"]
_VALID_MEMBER_CATEGORIES: Final[frozenset[str]] = frozenset({"methods", "fields", "properties", "types"})

_KIND_ALIASES: Final[Mapping[str, str]] = {
    "cls": "class",
    "class": "class",
    "struct": "struct",
    "iface": "interface",
    "interface": "interface",
    "enum": "enum",
    "type": "type_alias",
    "type_alias": "type_alias",
    "fn": "callable",
    "func": "callable",
    "def": "callable",
    "function": "function",
    "meth": "method",
    "method": "method",
    "ctor": "constructor",
    "constructor": "constructor",
    "prop": "property",
    "property": "property",
    "field": "field",
    "const": "constant",
    "constant": "constant",
    "var": "variable",
    "variable": "variable",
    "event": "event",
    "macro": "macro",
    "sec": "section",
    "section": "section",
    "subckt": "subcircuit",
    "subcircuit": "subcircuit",
    "model": "model",
}
_ORDINAL_TAIL_RE: Final[re.Pattern[str]] = re.compile(r"^(.*)#([1-9][0-9]*)$")


@dataclass(frozen=True, slots=True)
class InlineGrammarSpec:
    """Dual-layer inline grammar specification for languages such as Markdown."""

    grammar: str
    query_files: Annotated[
        tuple[SemanticUri, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Inline-layer symbol/edge .scm query URIs"),
    ] = ()
    region_query_files: Annotated[
        tuple[SemanticUri, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Inline-layer SyntaxRegion .regions.scm query URIs"),
    ] = ()


@dataclass(frozen=True, slots=True)
class VisibilityRulesSpec:
    """Declarative visibility inference rules eliminating hardcoded language branches."""

    default_top_level: str = "public"
    default_by_parent_kind: Annotated[
        Mapping[str, str],
        ContribField(merge=MergeStrategy.MERGE, description="Default member visibility keyed by enclosing symbol kind"),
    ] = field(default_factory=dict)
    sibling_access_node: str = ""
    prefix_rules: Annotated[
        Mapping[str, str],
        ContribField(merge=MergeStrategy.MERGE, description="Leading name prefix -> visibility mapping"),
    ] = field(default_factory=dict)
    preserve_dunder_public: bool = False


@dataclass(frozen=True, slots=True)
class ScopeRulesSpec:
    """Declarative scope separator, out-of-line qualified definitions, and EOF containers."""

    separator: str = "."
    out_of_line_qualified_defs: bool = False
    eof_container_nodes: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="CST node types whose scope extends to EOF"),
    ] = ()


@dataclass(frozen=True, slots=True)
class ReceiverAliasesSpec:
    """Receiver semantic aliases for L0 arg-count deduction and L1 member dispatch."""

    self_aliases: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Aliases referring to current enclosing type"),
    ] = ()
    super_aliases: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Aliases referring strictly to base type ancestors"),
    ] = ()


@dataclass(frozen=True, slots=True)
class SymbolFoldingSpec:
    """Cross-file partial declaration folding and header/implementation pairing rules."""

    partial_modifier: str = ""
    header_extensions: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Declaration/header file extensions"),
    ] = ()
    impl_extensions: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Implementation file extensions"),
    ] = ()


@dataclass(frozen=True, slots=True)
class LanguageSpec:
    """Zero-privilege declarative specification for a language or structural dialect."""

    name: str = ""
    extensions: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Lowercase extensions with leading dot; empty for inline-only dialects"),
    ] = ()
    is_code_domain: bool = True
    spaces: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Optional core.space filter; empty applies workspace-wide"),
    ] = ()
    grammar: str = ""
    grammar_by_extension: Annotated[
        Mapping[str, str],
        ContribField(merge=MergeStrategy.MERGE, description="Per-extension '<pkg>[:<entry_fn>]' override such as .tsx"),
    ] = field(default_factory=dict)
    query_files: Annotated[
        tuple[SemanticUri, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Primary symbol/import/edge .scm query URIs"),
    ] = ()
    region_query_files: Annotated[
        tuple[SemanticUri, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Primary SyntaxRegion .regions.scm query URIs"),
    ] = ()
    inline: Optional[InlineGrammarSpec] = None
    visibility_rules: VisibilityRulesSpec = field(default_factory=VisibilityRulesSpec)
    scope_rules: ScopeRulesSpec = field(default_factory=ScopeRulesSpec)
    barrel_filenames: Annotated[
        tuple[str, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Package barrel filenames such as __init__.py or index.ts"),
    ] = ()
    receiver_aliases: ReceiverAliasesSpec = field(default_factory=ReceiverAliasesSpec)
    symbol_folding: SymbolFoldingSpec = field(default_factory=SymbolFoldingSpec)
    parser_task: Optional[TaskId] = None
    post_parse_tasks: Annotated[
        tuple[TaskId, ...],
        ContribField(merge=MergeStrategy.EXTEND, description="Additive batch post-parse FileSymbolGraph refinement TaskIds"),
    ] = ()


@dataclass(frozen=True, slots=True)
class AstContributesSpec:
    """Aggregated Contributes 2.0 snapshot composed from flat spaces and languages extension points."""

    spaces: tuple[str, ...] = ()
    languages: Mapping[str, LanguageSpec] = field(default_factory=dict)


AST_EXTENSION_POINTS: Final[tuple[ExtensionPointSpec[object], ...]] = (
    ExtensionPointSpec(
        name="spaces",
        payload_type=tuple[str, ...],
        merge_strategy=MergeStrategy.EXTEND,
        description="Workspace core.space IDs indexed by L1 symbol graph.",
    ),
    ExtensionPointSpec(
        name="languages",
        payload_type=dict[str, LanguageSpec],
        merge_strategy=MergeStrategy.MERGE,
        description="Registered polyglot grammars, SyntaxRegion .scm queries, post-parse hooks, and linking rules.",
    ),
)


@dataclass(frozen=True, slots=True)
class AstConfig:
    """Strongly typed configuration contract for config://ast."""

    default_spaces: tuple[str, ...] = ()
    auto_sync_max_dirty_files: int = 5
    max_batch_size: int = 256
    max_traverse_depth: int = 16
    max_traverse_nodes: int = 2000


class SlicePartKind(Enum):
    """Lossless read-only source part slice slot enumeration."""

    OUTER = "outer"
    NAME = "name"
    SIGNATURE = "signature"
    PARAMETERS = "parameters"
    RETURN_TYPE = "return_type"
    DOC = "doc"
    BODY = "body"
    SKELETON = "skeleton"


class EdgeKind(Enum):
    """Unified directed semantic relation edge kind."""

    CALLS = "calls"
    IMPORTS = "imports"
    INHERITS = "inherits"
    IMPLEMENTS = "implements"
    REFERENCES = "references"
    DECLARES = "declares"
    MERGES_WITH = "merges_with"


class ResolutionStatus(Enum):
    """Deterministic symbol and edge disambiguation status."""

    RESOLVED = "resolved"
    OVERLOAD_GROUP = "overload_group"
    AMBIGUOUS = "ambiguous"
    EXTERNAL = "external"
    UNRESOLVED = "unresolved"
    NOT_FOUND = "not_found"


class TraverseDirection(Enum):
    """Directed graph traversal direction."""

    IN = "in"
    OUT = "out"
    BOTH = "both"


@dataclass(frozen=True, slots=True)
class Span:
    """UTF-8 byte [start_byte, end_byte) half-open range and 1-based [start_line, end_line] closed range."""

    start_byte: int
    end_byte: int
    start_line: int
    start_col: int
    end_line: int
    end_col: int

    @property
    def line_count(self) -> int:
        """Return inclusive 1-based physical line count (>= 1)."""
        return max(1, self.end_line - self.start_line + 1)

    def contains(self, other: Span) -> bool:
        """Return True when this byte range fully encloses `other`."""
        return self.start_byte <= other.start_byte and other.end_byte <= self.end_byte

    def union(self, other: Span) -> Span:
        """Return the minimal bounding Span covering both `self` and `other`."""
        if self.start_byte < other.start_byte:
            sb, sl, sc = self.start_byte, self.start_line, self.start_col
        elif other.start_byte < self.start_byte:
            sb, sl, sc = other.start_byte, other.start_line, other.start_col
        else:
            sb, sl = self.start_byte, min(self.start_line, other.start_line)
            sc = min(self.start_col, other.start_col) if self.start_line == other.start_line else (
                self.start_col if self.start_line < other.start_line else other.start_col
            )
        if self.end_byte > other.end_byte:
            eb, el, ec = self.end_byte, self.end_line, self.end_col
        elif other.end_byte > self.end_byte:
            eb, el, ec = other.end_byte, other.end_line, other.end_col
        else:
            eb, el = self.end_byte, max(self.end_line, other.end_line)
            ec = max(self.end_col, other.end_col) if self.end_line == other.end_line else (
                self.end_col if self.end_line > other.end_line else other.end_col
            )
        return Span(sb, eb, sl, sc, el, ec)

    def slice_bytes(self, source: bytes) -> bytes:
        """Extract clamped UTF-8 byte slice `[start_byte, end_byte)` from `source`."""
        sb = max(0, min(self.start_byte, len(source)))
        eb = max(sb, min(self.end_byte, len(source)))
        return source[sb:eb]

    def slice_text(self, source: bytes, encoding: str = "utf-8") -> str:
        """Decode the clamped byte slice from `source` using `encoding` with replacement errors."""
        return self.slice_bytes(source).decode(encoding, errors="replace")


@dataclass(frozen=True, slots=True)
class SyntaxRegion:
    """L0 unnamed CST structural region ordered outer-first without entering L1 symbol tables."""

    kind: str
    span: Span
    attributes: Mapping[str, JsonScalar] = field(default_factory=dict)
    parent_index: Optional[int] = None


@dataclass(frozen=True, slots=True)
class CallableDetail:
    """Role-specific detail payload for callable symbols (function, method, constructor)."""

    detail_kind: Literal["callable"] = "callable"
    signature: str = ""
    return_type: str = ""
    arg_count: int = 0
    visibility: str = "public"
    modifiers: tuple[str, ...] = ()
    decorators: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TypeDetail:
    """Role-specific detail payload for type containers (class, struct, interface, enum, type_alias)."""

    detail_kind: Literal["type"] = "type"
    signature: str = ""
    bases: tuple[str, ...] = ()
    visibility: str = "public"
    modifiers: tuple[str, ...] = ()
    decorators: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ValueDetail:
    """Role-specific detail payload for value and field declarations."""

    detail_kind: Literal["value"] = "value"
    type_expr: str = ""
    visibility: str = "public"
    modifiers: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SectionDetail:
    """Role-specific detail payload for structured document headings and sections."""

    detail_kind: Literal["section"] = "section"
    level: int = 1


SymbolDetail: TypeAlias = CallableDetail | TypeDetail | ValueDetail | SectionDetail


@dataclass(frozen=True, slots=True)
class SymbolNode:
    """Named semantic symbol node with line-shift-immune canonical ID and role-typed detail."""

    id: str
    name: str
    scope_path: tuple[str, ...]
    fqn: str
    kind: str
    language: str
    span: Span
    doc_summary: str = ""
    semantic_hash: str = ""
    detail: Optional[SymbolDetail] = None
    parts: Mapping[str, Span] = field(default_factory=dict)
    children: tuple[SymbolNode, ...] = ()

    @property
    def file_path(self) -> str:
        """Return normalized file path prefix extracted from canonical `id`."""
        return self.id.split("::", 1)[0] if "::" in self.id else ""


@dataclass(frozen=True, slots=True)
class ImportSpec:
    """L0 single-file import fact."""

    local_alias: str
    target_expr: str
    span: Span
    relative_level: int = 0
    flags: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RelationEdge:
    """Directed semantic relation edge between symbols or file anchors."""

    source_id: str
    target_expr: str
    kind: EdgeKind
    span: Span
    arg_count: Optional[int] = None
    snippet: str = ""
    status: ResolutionStatus = ResolutionStatus.UNRESOLVED
    resolved_target_ids: tuple[str, ...] = ()

    @property
    def source_file(self) -> str:
        """Return normalized source file path prefix extracted from `source_id`."""
        return self.source_id.split("::", 1)[0] if "::" in self.source_id else ""


@dataclass(frozen=True, slots=True)
class FileSymbolGraph:
    """Immutable single-file semantic subgraph carrying three orthogonal hash fingerprints."""

    file_path: str
    language: str
    content_hash: str
    decl_sig_hash: str
    semantic_hash: str
    module_doc_summary: str = ""
    is_barrel: bool = False
    exported_names: tuple[str, ...] = ()
    root_nodes: tuple[SymbolNode, ...] = ()
    imports: tuple[ImportSpec, ...] = ()
    outgoing_edges: tuple[RelationEdge, ...] = ()
    regions: tuple[SyntaxRegion, ...] = ()
    total_lines: int = 0


@dataclass(frozen=True, slots=True)
class ParsedSelector:
    """Parsed structured symbol selector: '[kind ] [file_or_uri::]qualified_name[(param_types)][#ordinal]'."""

    raw: str
    qualified_name: str
    file_prefix: Optional[str] = None
    kind_filter: Optional[str] = None
    param_types: Optional[tuple[str, ...]] = None
    ordinal: Optional[int] = None


def _split_selector_params(inner: str) -> tuple[str, ...]:
    """Split top-level comma-separated parameter types while respecting <...>, (...), [...], {...}."""
    if not inner:
        return ()
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in inner:
        if ch in "<([{":
            depth += 1
            buf.append(ch)
        elif ch in ">)]}":
            depth = max(0, depth - 1)
            buf.append(ch)
        elif ch == "," and depth == 0:
            seg = "".join(buf).strip()
            if seg:
                parts.append(seg)
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return tuple(parts)


def parse_selector(expr: str) -> ParsedSelector:
    """Deterministically parse a symbol selector, distinguishing file prefix '::' from C++ scope '::'."""
    raw = expr.strip()
    if not raw:
        raise ValueError("Symbol selector cannot be empty")
    rest = raw
    kind_filter: Optional[str] = None
    if " " in rest:
        head, tail = rest.split(None, 1)
        mapped = _KIND_ALIASES.get(head.lower())
        if mapped is not None and tail.strip():
            kind_filter = mapped
            rest = tail.strip()
    ordinal: Optional[int] = None
    m_ord = _ORDINAL_TAIL_RE.match(rest)
    if m_ord is not None:
        rest = m_ord.group(1).strip()
        ordinal = int(m_ord.group(2))
    param_types: Optional[tuple[str, ...]] = None
    if rest.endswith(")") and "(" in rest:
        depth = 0
        lpar = -1
        for i in range(len(rest) - 1, -1, -1):
            ch = rest[i]
            if ch == ")":
                depth += 1
            elif ch == "(":
                depth -= 1
                if depth == 0:
                    lpar = i
                    break
        if lpar >= 0:
            inner = rest[lpar + 1 : -1].strip()
            rest = rest[:lpar].strip()
            param_types = _split_selector_params(inner)
    file_prefix: Optional[str] = None
    if "::" in rest:
        left, right = rest.split("::", 1)
        if "/" in left or "\\" in left or "://" in left or "." in left:
            file_prefix = left.replace("\\", "/").strip()
            rest = right.strip()
    if not rest:
        raise ValueError(f"Invalid symbol selector missing qualified name: {expr!r}")
    return ParsedSelector(
        raw=raw,
        qualified_name=rest,
        file_prefix=file_prefix,
        kind_filter=kind_filter,
        param_types=param_types,
        ordinal=ordinal,
    )


@dataclass(frozen=True, slots=True)
class CustomParseItem:
    """Single file payload passed to LanguageSpec.parser_task."""

    file_path: str
    language: str
    content: str
    content_hash: str
    include_parts: bool = False
    include_regions: bool = False
    region_kinds: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CustomParseInput:
    """Batch input DTO for LanguageSpec.parser_task (returns ParseFilesOutput)."""

    items: tuple[CustomParseItem, ...]


@dataclass(frozen=True, slots=True)
class PostParseRefineItem:
    """Single file payload passed to LanguageSpec.post_parse_tasks."""

    file_path: str
    content: str
    graph: FileSymbolGraph


@dataclass(frozen=True, slots=True)
class PostParseRefineInput:
    """Batch input DTO for LanguageSpec.post_parse_tasks (returns ParseFilesOutput)."""

    items: tuple[PostParseRefineItem, ...]


@dataclass(frozen=True, slots=True)
class FileParseItem:
    """Target file or in-memory inline_content item for L0 parsing."""

    target: str
    inline_content: Optional[str] = None
    language: Optional[str] = None


@dataclass(frozen=True, slots=True)
class ParseFilesInput:
    """Batch input DTO for ast.parse_files."""

    items: tuple[FileParseItem, ...]
    include_parts: bool = False
    include_regions: bool = False
    region_kinds: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ParseFilesOutput:
    """Batch output DTO for ast.parse_files and parser/post-parse hooks."""

    graphs: tuple[FileSymbolGraph, ...]
    errors: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class QueryRegionsInput:
    """Batch input DTO for ast.query_regions (skips symbol tree and post_parse_tasks)."""

    items: tuple[FileParseItem, ...]
    kinds: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class FileRegionsResult:
    """Single-file SyntaxRegion extraction result."""

    target: str
    language: str
    content_hash: str
    regions: tuple[SyntaxRegion, ...]


@dataclass(frozen=True, slots=True)
class QueryRegionsOutput:
    """Batch output DTO for ast.query_regions."""

    results: tuple[FileRegionsResult, ...]
    errors: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class OutlineInput:
    """Input DTO for ast.outline (pure L0 zero-lock default when merged=False)."""

    files: Annotated[tuple[str, ...], Arg(summary="Target file path(s) or semantic URI(s)")]
    visibility: Annotated[
        Optional[VisibilityFilter],
        Option(short="v", summary="Filter by visibility"),
    ] = None
    binding: Annotated[
        Optional[BindingFilter],
        Option(short="b", summary="Filter static vs non-static"),
    ] = None
    kind: Annotated[
        Optional[str],
        Option(short="k", summary="Filter category (comma-separated): methods | fields | properties | types"),
    ] = None
    merged: Annotated[
        bool,
        Option(short="m", summary="Fold cross-file partial declarations via L1 snapshot"),
    ] = False
    doc: Annotated[
        bool,
        Option(summary="Include 1-line doc_summary (pass --no-doc to omit)"),
    ] = True

    def __post_init__(self) -> None:
        if self.kind is not None:
            parts = tuple(p.strip() for p in self.kind.split(",") if p.strip())
            if not parts:
                raise ValueError("Invalid kind: expected one or more of [methods | fields | properties | types].")
            invalid = [p for p in parts if p not in _VALID_MEMBER_CATEGORIES]
            if invalid:
                raise ValueError(
                    f"Invalid kind {invalid[0]!r}: expected one or more of [methods | fields | properties | types]."
                )


@dataclass(frozen=True, slots=True)
class PartialSiblingHint:
    """Cross-file partial sibling coordinate hint."""

    file_path: str
    start_line: int
    end_line: int
    member_count: int


@dataclass(frozen=True, slots=True)
class OutlineNode:
    """Structured outline tree node."""

    name: str
    fqn: str
    kind: str
    span: Span
    signature: str = ""
    doc_summary: str = ""
    visibility: str = "public"
    modifiers: tuple[str, ...] = ()
    children: tuple[OutlineNode, ...] = ()
    partial_siblings: tuple[PartialSiblingHint, ...] = ()
    source_file: str = ""


@dataclass(frozen=True, slots=True)
class FileOutline:
    """Single-file outline view."""

    file_path: str
    language: str
    module_doc_summary: str = ""
    merged: bool = False
    nodes: tuple[OutlineNode, ...] = ()
    error: str = ""
    total_lines: int = 0


_AST_DOC_SUMMARY_MAX_CHARS: Final[int] = 100
_AST_RENDER_CHAR_BUDGET: Final[int] = 8000
_AST_RENDER_MIN_ITEMS: Final[int] = 10
_AST_LARGE_FILE_LINES: Final[int] = 150


def _truncate_doc_summary(text: str, max_chars: int = _AST_DOC_SUMMARY_MAX_CHARS) -> str:
    """Collapse whitespace and bound rendered doc summaries to prevent verbose comment bloat."""
    cleaned = " ".join(text.split())
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max(1, max_chars - 1)].rstrip() + "…"


def _format_top_files_summary(file_counts: Sequence[tuple[str, int]], *, max_files: int = 8) -> str:
    """Format compact per-file hit counts for progressive disclosure footers."""
    if not file_counts:
        return ""
    shown = file_counts[:max_files]
    parts = [f"{fp} ({cnt})" for fp, cnt in shown]
    extra = len(file_counts) - len(shown)
    if extra > 0:
        parts.append(f"+{extra} more files")
    return ", ".join(parts)


def _format_line_range(start_line: int, end_line: int) -> str:
    return f"L{start_line}" if start_line == end_line else f"L{start_line}-{end_line}"


def _format_compact_mods(visibility: str, modifiers: tuple[str, ...]) -> str:
    extra = [m for m in modifiers if m and m != visibility and m != "public"]
    vis_list = ([visibility] if visibility and visibility != "public" else []) + extra
    return f" ({', '.join(vis_list)})" if vis_list else ""


def _format_outline_display_label(node: OutlineNode) -> str:
    label = node.signature if node.signature else node.name
    low = label.lstrip().lower()
    if low.startswith((f"{node.kind} ", "def ", "async def ", "class ", "interface ", "struct ", "enum ", "type ")):
        return label
    return f"{node.kind} {label}"


def _render_outline_nodes(
    nodes: tuple[OutlineNode, ...],
    indent: int,
    merged: bool,
    out: list[str],
    *,
    include_doc: bool = True,
    fold_methods: bool = False,
) -> None:
    pad = "  " * indent
    # Group plain leaf fields inside the same container onto one lossless summary line
    field_buf: list[str] = []
    method_buf: list[str] = []

    def _flush_fields() -> None:
        if field_buf:
            out.append(f"{pad}fields: {', '.join(field_buf)}")
            field_buf.clear()

    def _flush_methods() -> None:
        if method_buf:
            out.append(f"{pad}methods: {', '.join(method_buf)}")
            method_buf.clear()

    for node in nodes:
        is_plain_field = (
            node.kind == "field"
            and not node.children
            and not node.partial_siblings
            and not (merged and node.source_file)
            and (not include_doc or not node.doc_summary)
        )
        if is_plain_field:
            _flush_methods()
            field_buf.append(f"{node.name}({_format_line_range(node.span.start_line, node.span.end_line)})")
            continue

        is_foldable_method = (
            fold_methods
            and node.kind in ("method", "function", "property")
            and not node.children
            and not node.partial_siblings
            and not (merged and node.source_file)
        )
        if is_foldable_method:
            _flush_fields()
            method_buf.append(f"{node.name}({_format_line_range(node.span.start_line, node.span.end_line)})")
            continue

        _flush_fields()
        _flush_methods()
        mod_str = _format_compact_mods(node.visibility, node.modifiers)
        display_label = _format_outline_display_label(node)
        if merged and node.source_file:
            loc = f"[{node.source_file} {_format_line_range(node.span.start_line, node.span.end_line)}]"
        elif merged and node.partial_siblings:
            loc = f"[merged: {len(node.partial_siblings) + 1} files]"
        else:
            loc = f"[{_format_line_range(node.span.start_line, node.span.end_line)}]"
        out.append(f"{pad}{display_label} {loc}{mod_str}")
        if include_doc and node.doc_summary:
            doc_txt = _truncate_doc_summary(node.doc_summary)
            if doc_txt:
                out.append(f"{pad}  doc: {doc_txt}")
        if not merged and node.partial_siblings:
            sibs = ", ".join(
                f"{s.file_path} {_format_line_range(s.start_line, s.end_line)} ({s.member_count} members)"
                for s in node.partial_siblings
            )
            out.append(f"{pad}  [Partial Siblings: {sibs}]")
        if node.children:
            _render_outline_nodes(
                node.children,
                indent + 1,
                merged,
                out,
                include_doc=include_doc,
                fold_methods=fold_methods,
            )
    _flush_fields()
    _flush_methods()


@dataclass(frozen=True, slots=True)
class OutlineOutput(HumanRenderable, ExitCodeProvider):
    """Batch output DTO for ast.outline with lossless progressive compaction under 8,000-char budget."""

    files: tuple[FileOutline, ...]

    def exit_code(self) -> int:
        return 1 if any(f.error for f in self.files) else 0

    def _render_at_density(self, *, include_doc: bool, fold_methods: bool) -> str:
        lines: list[str] = []
        for f in self.files:
            tag_parts = [f.language] if f.language else []
            if f.total_lines > 0:
                if f.total_lines > _AST_LARGE_FILE_LINES:
                    tag_parts.append(f"{f.total_lines}L -> large: slice")
                else:
                    tag_parts.append(f"{f.total_lines}L")
            if f.merged:
                tag_parts.append("merged")
            tag = ", ".join(tag_parts)
            lines.append(f"=== {f.file_path} [{tag}] ===")
            if f.error:
                lines.append(f"  [ERROR] {f.error}")
                continue
            if include_doc and f.module_doc_summary:
                mod_doc = _truncate_doc_summary(f.module_doc_summary)
                if mod_doc:
                    lines.append(f"  doc: {mod_doc}")
            _render_outline_nodes(f.nodes, 1, f.merged, lines, include_doc=include_doc, fold_methods=fold_methods)
        return "\n".join(lines)

    def render_text(self) -> str:
        full_txt = self._render_at_density(include_doc=True, fold_methods=False)
        if len(full_txt) <= _AST_RENDER_CHAR_BUDGET:
            return full_txt
        l1_txt = self._render_at_density(include_doc=False, fold_methods=False)
        if len(l1_txt) <= _AST_RENDER_CHAR_BUDGET:
            return l1_txt + "\n[budget] Auto-omitted doc summaries to fit 8,000-char limit (all symbols listed)."
        l2_txt = self._render_at_density(include_doc=False, fold_methods=True)
        return (
            l2_txt
            + "\n[budget] Auto-folded method signatures to fit 8,000-char limit (all files & symbols listed; "
            "run 'yscb ast outline <single_file>' for full signatures)."
        )


@dataclass(frozen=True, slots=True)
class SlicePartsInput:
    """Input DTO for ast.slice_parts."""

    targets: Annotated[
        tuple[str, ...],
        Arg(summary="One or more '<path>::<fqn>' (pure L0) or '<selector>' targets"),
    ]
    part: Annotated[
        SlicePartKind,
        Option(short="p", summary="Slot: outer | signature | doc | body | skeleton | name | parameters | return_type"),
    ] = SlicePartKind.OUTER
    raw: Annotated[
        bool,
        Option(summary="Output raw source without header or line-number ruler"),
    ] = False


@dataclass(frozen=True, slots=True)
class SlicedPartItem:
    """Single part slice result item."""

    target: str
    symbol_id: str
    file_path: str
    part: SlicePartKind
    span: Span
    content: str
    error: str = ""
    line_numbers: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class SlicePartsOutput(HumanRenderable, ExitCodeProvider):
    """Output DTO for ast.slice_parts (preserves true 1-based line jumps in skeleton mode)."""

    items: tuple[SlicedPartItem, ...]
    raw: bool = False

    def exit_code(self) -> int:
        return 1 if any(i.error for i in self.items) else 0

    def render_text(self) -> str:
        blocks: list[str] = []
        for item in self.items:
            if item.error:
                blocks.append(f"=== {item.target} [ERROR] ===\n  {item.error}")
                continue
            if self.raw:
                blocks.append(item.content)
                continue
            sym_label = item.symbol_id.split("::", 1)[1] if "::" in item.symbol_id else item.target
            header = f"=== {item.file_path} :: {sym_label} [{item.part.value}] L{item.span.start_line}-L{item.span.end_line} ==="
            src_lines = item.content.splitlines()
            if item.line_numbers and len(item.line_numbers) == len(src_lines):
                nums = item.line_numbers
            else:
                nums = tuple(range(item.span.start_line, item.span.start_line + len(src_lines)))
            width = max(3, len(str(nums[-1]))) if nums else 3
            body_lines = [f"{ln:>{width}} | {txt}" for ln, txt in zip(nums, src_lines)]
            blocks.append("\n".join([header, *body_lines]))
        return "\n\n".join(blocks)


@dataclass(frozen=True, slots=True)
class SpaceIndexStats:
    """AST index watermark and counts for a single logical space."""

    space_id: str
    space_generation: int
    indexed_space_generation: int
    pending_dirty_files: int
    file_count: int
    symbol_count: int


@dataclass(frozen=True, slots=True)
class StatusInput:
    """Input DTO for ast.status."""

    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Filter specific space IDs")] = ()


@dataclass(frozen=True, slots=True)
class StatusOutput(HumanRenderable):
    """O(1) lock-free status snapshot output DTO for ast.status."""

    ast_generation: int
    config_hash: str
    db_exists: bool
    is_stale: bool
    total_files: int
    total_symbols: int
    total_edges: int
    spaces: tuple[SpaceIndexStats, ...]
    available_grammars: tuple[str, ...]
    missing_grammars: tuple[str, ...] = ()

    def render_text(self) -> str:
        lines: list[str] = [
            f"AST Status: gen={self.ast_generation} db={'ready' if self.db_exists else 'missing'} "
            f"stale={self.is_stale} files={self.total_files} symbols={self.total_symbols} edges={self.total_edges}",
        ]
        for sp in self.spaces:
            lines.append(
                f"  space {sp.space_id}: space_gen={sp.space_generation} indexed={sp.indexed_space_generation} "
                f"dirty={sp.pending_dirty_files} files={sp.file_count} symbols={sp.symbol_count}"
            )
        if not self.spaces:
            lines.append(
                "  spaces: (none configured; contribute L1 spaces via config://core/contribute.json + config://ast/contribute.json)"
            )
        lines.append(f"  grammars available ({len(self.available_grammars)}): {', '.join(self.available_grammars)}")
        if self.missing_grammars:
            lines.append(f"  grammars missing ({len(self.missing_grammars)}): {', '.join(self.missing_grammars)}")
        if self.spaces and not self.db_exists:
            lines.append("  Hint: L1 index is not built yet; run 'python yscb.py ast sync'.")
        elif self.is_stale:
            lines.append("  Hint: L1 index is stale; run 'python yscb.py ast sync'.")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class SyncInput:
    """Input DTO for ast.sync."""

    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Specific space IDs to sync")] = ()
    rebuild: Annotated[bool, Option(summary="Force clean full rebuild of all indexed tables")] = False


@dataclass(frozen=True, slots=True)
class SyncOutput(HumanRenderable):
    """Output DTO for ast.sync."""

    ast_generation: int
    relink_mode: Literal["noop", "body_only", "contract_relink", "rebuild"]
    parsed_files: int
    deleted_files: int
    rewritten_edge_files: int
    total_symbols: int
    total_edges: int
    elapsed_ms: float
    scanned_spaces: tuple[str, ...] = ()

    def render_text(self) -> str:
        return (
            f"AST Sync [{self.relink_mode}]: gen={self.ast_generation} parsed={self.parsed_files} "
            f"deleted={self.deleted_files} edge_files={self.rewritten_edge_files} "
            f"symbols={self.total_symbols} edges={self.total_edges} ({self.elapsed_ms:.1f}ms)"
        )


@dataclass(frozen=True, slots=True)
class CleanInput:
    """Input DTO for ast.clean (CONDITIONAL + COLD_ONLY)."""

    spaces: Annotated[
        tuple[str, ...],
        Option(short="s", summary="Specific spaces to purge; empty purges entire AST DB"),
    ] = ()


@dataclass(frozen=True, slots=True)
class CleanOutput(HumanRenderable):
    """Output DTO for ast.clean."""

    purged_spaces: tuple[str, ...]
    db_removed: bool

    def render_text(self) -> str:
        sp = ", ".join(self.purged_spaces) if self.purged_spaces else "(all)"
        return f"AST Clean: db_removed={self.db_removed} purged_spaces={sp}"


@dataclass(frozen=True, slots=True)
class ResolveInput:
    """Batch deterministic symbol selector resolution input DTO."""

    selectors: tuple[str, ...]
    spaces: tuple[str, ...] = ()
    sync: bool = False


@dataclass(frozen=True, slots=True)
class ResolvedSelectorItem:
    """Single selector disambiguation result."""

    selector: str
    status: ResolutionStatus
    targets: tuple[SymbolNode, ...] = ()
    ambiguous_candidates: tuple[SymbolNode, ...] = ()


@dataclass(frozen=True, slots=True)
class ResolveOutput:
    """Batch output DTO for ast.resolve."""

    ast_generation: int
    is_stale: bool
    pending_dirty_files: int
    results: tuple[ResolvedSelectorItem, ...]


@dataclass(frozen=True, slots=True)
class QueryNodesInput:
    """Input DTO for ast.query_nodes / CLI 'ast find'."""

    query: Annotated[str, Arg(summary="Symbol name, FQN prefix, or substring pattern (empty matches all)")] = ""
    files: Annotated[tuple[str, ...], Option(short="f", summary="Filter by relative file path(s) or path substring(s)")] = ()
    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Filter by space IDs")] = ()
    languages: Annotated[tuple[str, ...], Option(short="l", summary="Filter by language IDs")] = ()
    kinds: Annotated[tuple[str, ...], Option(short="k", summary="Filter by symbol kinds")] = ()
    names: Annotated[tuple[str, ...], Option(summary="Filter by exact symbol name(s)")] = ()
    visibility: Annotated[Optional[VisibilityFilter], Option(short="v", summary="Filter by visibility")] = None
    orphans_only: Annotated[
        bool,
        Option(summary="Return only 0-external-incoming-edge code symbols"),
    ] = False
    include_exported_orphans: Annotated[
        bool,
        Option(summary="When --orphans-only is set, also include exported symbols"),
    ] = False
    min_lines: Annotated[
        int,
        Option(summary="Filter symbols whose physical line count >= N"),
    ] = 0
    include_markup: Annotated[
        bool,
        Option(summary="Include non-code markup domain symbols (is_code_domain=False)"),
    ] = False
    since_gen: Annotated[
        Optional[int],
        Option(summary="Return only symbols in files updated after this ast_generation"),
    ] = None
    sync: Annotated[bool, Option(summary="Force full catch-up sync before querying")] = False
    limit: Annotated[int, Option(summary="Maximum returned symbols (0 returns all matches)")] = 50
    offset: Annotated[int, Option(summary="Pagination offset")] = 0


def _symbol_visibility(node: SymbolNode) -> str:
    if isinstance(node.detail, (CallableDetail, TypeDetail, ValueDetail)):
        return node.detail.visibility
    return "public"


def _symbol_signature_or_fqn(node: SymbolNode) -> str:
    if isinstance(node.detail, (CallableDetail, TypeDetail)) and node.detail.signature:
        return node.detail.signature
    return node.fqn


@dataclass(frozen=True, slots=True)
class QueryNodesOutput(HumanRenderable):
    """Output DTO for ast.query_nodes / CLI 'ast find'."""

    ast_generation: int
    is_stale: bool
    pending_dirty_files: int
    total_matched: int
    nodes: tuple[SymbolNode, ...]
    offset: int = 0
    file_hit_counts: tuple[tuple[str, int], ...] = ()
    warnings: tuple[str, ...] = ()
    collapsed_notes: tuple[tuple[str, str], ...] = ()

    def render_text(self) -> str:
        lines: list[str] = list(self.warnings)
        if self.is_stale:
            if self.ast_generation == 0:
                lines.append(
                    f"[INDEX NOT BUILT: {self.pending_dirty_files} files; run 'python yscb.py ast sync' or pass --sync]"
                )
            else:
                lines.append(
                    f"[STALE SNAPSHOT: gen={self.ast_generation}, {self.pending_dirty_files} dirty files pending; pass --sync to catch up]"
                )
        plural = "symbol" if self.total_matched == 1 else "symbols"
        lines.append(f"Matched {self.total_matched} {plural} (gen={self.ast_generation}):")
        collapse_map = dict(self.collapsed_notes)
        grouped: dict[str, list[SymbolNode]] = {}
        file_order: list[str] = []
        for node in self.nodes:
            if node.file_path not in grouped:
                file_order.append(node.file_path)
            grouped.setdefault(node.file_path, []).append(node)
        char_used = sum(len(ln) + 1 for ln in lines)
        rendered_count = 0
        budget_stopped = False
        omitted_in_page: list[tuple[str, int]] = []
        for fpath in file_order:
            file_nodes = grouped[fpath]
            if budget_stopped:
                omitted_in_page.append((fpath, len(file_nodes)))
                continue
            header_ln = f"  {fpath}"
            file_lines: list[str] = []
            for idx, node in enumerate(file_nodes):
                if rendered_count >= _AST_RENDER_MIN_ITEMS and char_used >= _AST_RENDER_CHAR_BUDGET:
                    budget_stopped = True
                    omitted_in_page.append((fpath, len(file_nodes) - idx))
                    break
                vis = _symbol_visibility(node)
                label = _symbol_signature_or_fqn(node)
                display_label = label if label.startswith(f"{node.kind} ") else f"{node.kind} {label}"
                lc = f" ({node.span.line_count} lines)" if node.span.line_count > 1 else ""
                col_note = collapse_map.get(node.id, "")
                col_part = f" ({col_note})" if col_note else ""
                doc_short = _truncate_doc_summary(node.doc_summary) if node.doc_summary else ""
                doc_part = f" — {doc_short}" if doc_short else ""
                entry_ln = f"    L{node.span.start_line}-L{node.span.end_line}{lc}: {display_label} ({vis}){col_part}{doc_part}"
                file_lines.append(entry_ln)
                char_used += len(entry_ln) + 1
                rendered_count += 1
            if file_lines:
                lines.append(header_ln)
                char_used += len(header_ln) + 1
                lines.extend(file_lines)
        if rendered_count < self.total_matched:
            offset_note = f", offset={self.offset}" if self.offset > 0 else ""
            budget_note = "; 8,000-char render budget reached" if budget_stopped else ""
            lines.append(f"... [showing {rendered_count} of {self.total_matched} symbols{offset_note}{budget_note}]")
            top_files = (
                self.file_hit_counts
                if self.file_hit_counts
                else tuple(sorted(omitted_in_page, key=lambda kv: (-kv[1], kv[0])))
            )
            if top_files:
                lines.append(f"  Top files by hits: {_format_top_files_summary(top_files)}")
            lines.append(
                "  Hint: drill down with 'yscb ast outline <file>' or 'yscb ast find \"<query>\" -f <file>' (or pass --limit/--offset)."
            )
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class TraverseEdgesInput:
    """Input DTO for ast.traverse_edges unified directed graph traversal primitive."""

    seeds: Annotated[tuple[str, ...], Arg(summary="One or more seed symbol selectors")]
    direction: Annotated[
        TraverseDirection,
        Option(short="d", summary="Traversal direction: in | out | both"),
    ] = TraverseDirection.IN
    edge_kinds: Annotated[
        tuple[EdgeKind, ...],
        Option(short="k", summary="Edge kinds to traverse"),
    ] = (EdgeKind.CALLS, EdgeKind.INHERITS, EdgeKind.IMPLEMENTS)
    depth: Annotated[int, Option(summary="Maximum BFS hop depth")] = 1
    spaces: Annotated[tuple[str, ...], Option(short="s", summary="Restrict reached symbols to spaces")] = ()
    expand_overrides: Annotated[
        bool,
        Option(summary="Expand abstract/interface methods to concrete implementations"),
    ] = True
    status_filter: Annotated[
        Optional[ResolutionStatus],
        Option(summary="Optional edge status filter (e.g. 'unresolved' to audit broken calls)"),
    ] = None
    sync: Annotated[bool, Option(summary="Force full catch-up sync before traversal")] = False
    limit: Annotated[int, Option(summary="Maximum reached nodes (0 for config max)")] = 50


def _format_node_edge_note(rel_list: Sequence[RelationEdge]) -> str:
    """Collapse multiple call/reference sites for the same node onto one concise bracket note."""
    if not rel_list:
        return ""
    first_e = rel_list[0]
    src_name = first_e.source_file.rsplit("/", 1)[-1]
    seen_lines: list[int] = []
    for e in rel_list:
        if e.kind == first_e.kind and e.source_file == first_e.source_file and e.span.start_line not in seen_lines:
            seen_lines.append(e.span.start_line)
    if len(seen_lines) <= 1:
        line_str = f"L{first_e.span.start_line}"
    else:
        shown = ", ".join(f"L{ln}" for ln in seen_lines[:5])
        extra = len(seen_lines) - 5
        line_str = f"{shown} (+{extra} more)" if extra > 0 else shown
    snip = f" `{first_e.snippet}`" if first_e.snippet else ""
    return f" [{first_e.kind.value} @ {src_name}:{line_str}{snip}]"


@dataclass(frozen=True, slots=True)
class ReachedNodeLayer:
    """Single BFS hop depth layer of reached symbols."""

    depth: int
    nodes: tuple[SymbolNode, ...]


@dataclass(frozen=True, slots=True)
class TraverseEdgesOutput(HumanRenderable, ExitCodeProvider):
    """Shared output DTO for ast.traverse_edges and the 5 semantic CLI topology subcommands."""

    ast_generation: int
    is_stale: bool
    pending_dirty_files: int
    resolution_status: ResolutionStatus
    seed_nodes: tuple[SymbolNode, ...]
    ambiguous_candidates: tuple[SymbolNode, ...] = ()
    layers: tuple[ReachedNodeLayer, ...] = ()
    edges: tuple[RelationEdge, ...] = ()
    polymorphic_implementations: Mapping[str, tuple[SymbolNode, ...]] = field(default_factory=dict)
    truncated: bool = False
    total_edges: int = 0
    warnings: tuple[str, ...] = ()

    def exit_code(self) -> int:
        if self.resolution_status in (ResolutionStatus.NOT_FOUND, ResolutionStatus.AMBIGUOUS):
            return 1
        return 0

    def render_text(self) -> str:
        lines: list[str] = list(self.warnings)
        if self.is_stale:
            if self.ast_generation == 0:
                lines.append(
                    f"[INDEX NOT BUILT: {self.pending_dirty_files} files; run 'python yscb.py ast sync' or pass --sync]"
                )
            else:
                lines.append(
                    f"[STALE SNAPSHOT: gen={self.ast_generation}, {self.pending_dirty_files} dirty files pending; pass --sync to catch up]"
                )
        if self.resolution_status == ResolutionStatus.AMBIGUOUS:
            lines.append(
                f"[AMBIGUOUS] Matched {len(self.ambiguous_candidates)} unrelated symbols across types/files (exit_code=1):"
            )
            for cand in self.ambiguous_candidates[:20]:
                vis = _symbol_visibility(cand)
                lines.append(
                    f"  - {cand.id} [L{cand.span.start_line}-L{cand.span.end_line}] ({cand.kind}, {vis})"
                )
            if len(self.ambiguous_candidates) > 20:
                lines.append(f"  ... (+{len(self.ambiguous_candidates) - 20} more candidates)")
            lines.append("Hint: Re-run with an explicit scope or file prefix, e.g. '<file>::<fqn>'.")
            return "\n".join(lines)
        if self.resolution_status == ResolutionStatus.NOT_FOUND:
            lines.append(f"[NOT_FOUND] No matching symbol found (gen={self.ast_generation}, exit_code=1).")
            return "\n".join(lines)
        if not self.layers and self.edges and all(e.status == ResolutionStatus.UNRESOLVED for e in self.edges):
            tot_e = self.total_edges if self.total_edges > len(self.edges) else len(self.edges)
            lines.append(f"Unresolved incoming/outgoing edges check (gen={self.ast_generation}, total={tot_e}):")
            char_used = sum(len(ln) + 1 for ln in lines)
            shown_e = 0
            budget_cut = False
            for edge in self.edges:
                if shown_e >= _AST_RENDER_MIN_ITEMS and char_used >= _AST_RENDER_CHAR_BUDGET:
                    budget_cut = True
                    break
                snip = f" `{edge.snippet}`" if edge.snippet else ""
                l1 = f"  [{edge.status.value}] {edge.source_id} [L{edge.span.start_line}]"
                l2 = f"    {edge.kind.value}{snip} -> target_expr={edge.target_expr!r} (status={edge.status.value})"
                lines.extend((l1, l2))
                char_used += len(l1) + len(l2) + 2
                shown_e += 1
            if self.truncated or budget_cut or shown_e < tot_e:
                b_note = "; 8,000-char render budget reached" if budget_cut else ""
                lines.append(f"  [TRUNCATED: showing {shown_e} of {tot_e} unresolved edges{b_note}; pass --limit=<N> or -s <space>]")
            return "\n".join(lines)
        for seed in self.seed_nodes:
            lines.append(f"Seed: {seed.id} [L{seed.span.start_line}-L{seed.span.end_line}] (gen={self.ast_generation})")
        total_reached = sum(len(layer.nodes) for layer in self.layers)
        if total_reached == 0:
            lines.append("  (0 matching relations found)")
            return "\n".join(lines)
        total_files = len({n.file_path for layer in self.layers for n in layer.nodes})
        lines.append(f"Reached: {total_reached} symbols across {total_files} files:")
        edges_by_node: dict[str, list[RelationEdge]] = {}
        for edge in self.edges:
            edges_by_node.setdefault(edge.source_id, []).append(edge)
            for tid in edge.resolved_target_ids:
                edges_by_node.setdefault(tid, []).append(edge)
        char_used = sum(len(ln) + 1 for ln in lines)
        rendered_nodes = 0
        budget_stopped = False
        omitted_files: dict[str, int] = {}
        for layer in self.layers:
            grouped: dict[str, list[SymbolNode]] = {}
            for node in layer.nodes:
                grouped.setdefault(node.file_path, []).append(node)
            for fpath in sorted(grouped.keys()):
                fnodes = sorted(grouped[fpath], key=lambda n: (n.span.start_line, n.span.start_byte))
                if budget_stopped:
                    omitted_files[fpath] = omitted_files.get(fpath, 0) + len(fnodes)
                    continue
                file_lines: list[str] = []
                for idx, node in enumerate(fnodes):
                    if rendered_nodes >= _AST_RENDER_MIN_ITEMS and char_used >= _AST_RENDER_CHAR_BUDGET:
                        budget_stopped = True
                        omitted_files[fpath] = omitted_files.get(fpath, 0) + (len(fnodes) - idx)
                        break
                    label = _symbol_signature_or_fqn(node)
                    edge_note = _format_node_edge_note(edges_by_node.get(node.id, ()))
                    entry_ln = f"    L{node.span.start_line}: {label}{edge_note}"
                    file_lines.append(entry_ln)
                    char_used += len(entry_ln) + 1
                    rendered_nodes += 1
                    impls = self.polymorphic_implementations.get(node.id, ())
                    if impls:
                        hdr_i = f"      [Implementations: {len(impls)}]"
                        file_lines.append(hdr_i)
                        char_used += len(hdr_i) + 1
                        for impl in impls:
                            iln = f"        - {impl.id} [L{impl.span.start_line}-L{impl.span.end_line}]"
                            file_lines.append(iln)
                            char_used += len(iln) + 1
                if file_lines:
                    grp_hdr = f"  [depth={layer.depth}] {fpath}"
                    lines.append(grp_hdr)
                    char_used += len(grp_hdr) + 1
                    lines.extend(file_lines)
        if self.truncated or budget_stopped:
            b_note = "; 8,000-char render budget reached" if budget_stopped else "; traversal limit reached"
            lines.append(f"  [TRUNCATED: showing {rendered_nodes} of {total_reached} symbols{b_note}]")
            if omitted_files:
                top_omitted = sorted(omitted_files.items(), key=lambda kv: (-kv[1], kv[0]))
                lines.append(f"  Omitted files: {_format_top_files_summary(top_omitted)}")
            lines.append("  Hint: pass --limit=<N>, -s <space>, or run 'yscb ast outline <file>' to inspect specific files.")
        return "\n".join(lines)


AST_PARSE_FILES_REF: Final[TaskRef[ParseFilesInput, ParseFilesOutput]] = TaskRef(
    "ast.parse_files", ParseFilesInput, ParseFilesOutput
)
AST_QUERY_REGIONS_REF: Final[TaskRef[QueryRegionsInput, QueryRegionsOutput]] = TaskRef(
    "ast.query_regions", QueryRegionsInput, QueryRegionsOutput
)
AST_OUTLINE_REF: Final[TaskRef[OutlineInput, OutlineOutput]] = TaskRef(
    "ast.outline", OutlineInput, OutlineOutput
)
AST_SLICE_PARTS_REF: Final[TaskRef[SlicePartsInput, SlicePartsOutput]] = TaskRef(
    "ast.slice_parts", SlicePartsInput, SlicePartsOutput
)
AST_STATUS_REF: Final[TaskRef[StatusInput, StatusOutput]] = TaskRef(
    "ast.status", StatusInput, StatusOutput
)
AST_SYNC_REF: Final[TaskRef[SyncInput, SyncOutput]] = TaskRef(
    "ast.sync", SyncInput, SyncOutput
)
AST_CATCH_UP_SYNC_REF: Final[TaskRef[SyncInput, SyncOutput]] = TaskRef(
    "ast.catch_up_sync", SyncInput, SyncOutput
)
AST_CLEAN_REF: Final[TaskRef[CleanInput, CleanOutput]] = TaskRef(
    "ast.clean", CleanInput, CleanOutput
)
AST_RESOLVE_REF: Final[TaskRef[ResolveInput, ResolveOutput]] = TaskRef(
    "ast.resolve", ResolveInput, ResolveOutput
)
AST_QUERY_NODES_REF: Final[TaskRef[QueryNodesInput, QueryNodesOutput]] = TaskRef(
    "ast.query_nodes", QueryNodesInput, QueryNodesOutput
)
AST_TRAVERSE_EDGES_REF: Final[TaskRef[TraverseEdgesInput, TraverseEdgesOutput]] = TaskRef(
    "ast.traverse_edges", TraverseEdgesInput, TraverseEdgesOutput
)


@dataclass(frozen=True, slots=True)
class GrepInput:
    """Input DTO for ast.grep / CLI 'ast grep'."""

    patterns: Annotated[
        tuple[str, ...],
        Arg(summary="One or more exact literal patterns to search across registered spaces"),
    ] = ()
    grep: Annotated[
        tuple[str, ...],
        Option(short="g", summary="Additional exact literal pattern(s) (repeatable; combinable with positional patterns)"),
    ] = ()
    files: Annotated[
        tuple[str, ...],
        Option(short="f", summary="Filter by relative file path(s) or path substring(s)"),
    ] = ()
    ftype: Annotated[
        tuple[str, ...],
        Option(summary="Filter by file extension(s) without leading dot (e.g. cs, py, md, json)"),
    ] = ()
    spaces: Annotated[
        tuple[str, ...],
        Option(short="s", summary="Restrict scan to specific registered space ID(s)"),
    ] = ()
    ignore_case: Annotated[
        bool,
        Option(short="i", summary="Case-insensitive literal matching"),
    ] = False
    limit: Annotated[
        int,
        Option(summary="Maximum files rendered per pattern (0 uses adaptive 4,000-char budget)"),
    ] = 0


@dataclass(frozen=True, slots=True)
class GrepFileHit:
    """Single-file exact literal match summary for ast.grep."""

    file_path: str
    match_count: int
    lines: tuple[int, ...] = ()
    sample: str = ""


@dataclass(frozen=True, slots=True)
class GrepPatternResult:
    """Per-pattern exact literal search results across registered spaces."""

    pattern: str
    total_files: int
    total_matches: int
    hits: tuple[GrepFileHit, ...] = ()
    omitted_files: int = 0


_GREP_REGEX_HINT_TOKENS: Final[tuple[str, ...]] = (r"\.", r"\(", r"\)", r"\[", r"\b", r"\s", r"\w", r"\d", ".*", ".+")


def _looks_like_regex_pattern(pat: str) -> bool:
    if len(pat) >= 2 and (pat.startswith("^") or pat.endswith("$")):
        return True
    return any(tok in pat for tok in _GREP_REGEX_HINT_TOKENS)


@dataclass(frozen=True, slots=True)
class GrepOutput(HumanRenderable):
    """Output DTO for ast.grep / CLI 'ast grep'."""

    scanned_files: int
    results: tuple[GrepPatternResult, ...]
    warnings: tuple[str, ...] = ()

    def render_text(self) -> str:
        lines: list[str] = list(self.warnings)
        total_pats = len(self.results)
        lines.append(f"[ast grep] Literal scan across {self.scanned_files} files:")
        for idx, res in enumerate(self.results, start=1):
            prefix = f"[{idx}/{total_pats}] " if total_pats > 1 else ""
            if res.total_files == 0:
                lines.append(f"=== {prefix}Literal '{res.pattern}': 0 matches ===")
                if _looks_like_regex_pattern(res.pattern):
                    lines.append(
                        "  Hint: 'ast grep' performs exact literal substring matching (not regex); try removing regex escapes/operators."
                    )
                continue
            lines.append(
                f"=== {prefix}Literal '{res.pattern}' ({res.total_files} files / {res.total_matches} matches) ==="
            )
            for hit in res.hits:
                ln_str = ",".join(f"L{ln}" for ln in hit.lines)
                more = ",..." if hit.match_count > len(hit.lines) else ""
                loc = f"@{ln_str}{more}" if ln_str else ""
                snip = f" :: {hit.sample}" if hit.sample else ""
                lines.append(f"  {hit.file_path} [exact={hit.match_count}{loc}]{snip}")
            if res.omitted_files > 0:
                lines.append(
                    f"  ... [omitted {res.omitted_files} file(s); narrow with -f <file>, --ftype <ext>, or --limit <N>]"
                )
        return "\n".join(lines)


AST_GREP_REF: Final[TaskRef[GrepInput, GrepOutput]] = TaskRef("ast.grep", GrepInput, GrepOutput)


@dataclass(frozen=True, slots=True)
class AstIndexUpdatedPayload:
    """AST generation advancement payload emitted only when ast_generation advances or after clean."""

    action: Literal["synced", "rebuilt", "cleaned"]
    ast_generation: int
    space_generations: Mapping[str, int]
    updated_files: tuple[str, ...] = ()
    deleted_files: tuple[str, ...] = ()
    spaces_cleaned: tuple[str, ...] = ()


AST_INDEX_UPDATED_EVENT: Final[EventMetadata[AstIndexUpdatedPayload]] = define_event(
    "ast.index_updated",
    AstIndexUpdatedPayload,
    ordered=False,
    description="Emitted after L1 SQLite WAL symbol and relation graph commits a new ast_generation.",
)
