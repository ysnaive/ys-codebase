"""Single-identity re-export of `yscb.ast.sdk` plus internal coordinate helpers."""

from __future__ import annotations

from typing import Optional

from yscb.ast.sdk import (
    AST_CLEAN_REF,
    AST_EXTENSION_POINTS,
    AST_GREP_REF,
    AST_INDEX_UPDATED_EVENT,
    AST_OUTLINE_REF,
    AST_PARSE_FILES_REF,
    AST_QUERY_NODES_REF,
    AST_QUERY_REGIONS_REF,
    AST_RESOLVE_REF,
    AST_SLICE_PARTS_REF,
    AST_STATUS_REF,
    AST_SYNC_REF,
    AST_TRAVERSE_EDGES_REF,
    AstConfig,
    AstContributesSpec,
    AstIndexUpdatedPayload,
    BindingFilter,
    CallableDetail,
    CleanInput,
    CleanOutput,
    CustomParseInput,
    CustomParseItem,
    EdgeKind,
    FileOutline,
    FileParseItem,
    FileRegionsResult,
    FileSymbolGraph,
    GrepFileHit,
    GrepInput,
    GrepOutput,
    GrepPatternResult,
    ImportSpec,
    InlineGrammarSpec,
    JsonScalar,
    LanguageSpec,
    MemberCategoryFilter,
    OutlineInput,
    OutlineNode,
    OutlineOutput,
    ParsedSelector,
    ParseFilesInput,
    ParseFilesOutput,
    PartialSiblingHint,
    PostParseRefineInput,
    PostParseRefineItem,
    QueryNodesInput,
    QueryNodesOutput,
    QueryRegionsInput,
    QueryRegionsOutput,
    ReachedNodeLayer,
    ReceiverAliasesSpec,
    RelationEdge,
    ResolutionStatus,
    ResolvedSelectorItem,
    ResolveInput,
    ResolveOutput,
    ScopeRulesSpec,
    SectionDetail,
    SlicePartKind,
    SlicedPartItem,
    SlicePartsInput,
    SlicePartsOutput,
    SpaceIndexStats,
    Span,
    StatusInput,
    StatusOutput,
    SymbolDetail,
    SymbolFoldingSpec,
    SymbolNode,
    AST_CATCH_UP_SYNC_REF,
    SyncInput,
    SyncOutput,
    SyntaxRegion,
    TraverseDirection,
    TraverseEdgesInput,
    TraverseEdgesOutput,
    TypeDetail,
    ValueDetail,
    VisibilityFilter,
    VisibilityRulesSpec,
    parse_selector,
)


def make_span_from_points(
    source: bytes,
    start_byte: int,
    end_byte: int,
    start_point: tuple[int, int],
    end_point: tuple[int, int],
) -> Span:
    """Build a 1-based Span from 0-based Tree-sitter points, converging trailing-newline end_line."""
    src_len = len(source)
    sb = 0 if start_byte < 0 else (src_len if start_byte > src_len else start_byte)
    eb = sb if end_byte < sb else (src_len if end_byte > src_len else end_byte)
    start_line = start_point[0] + 1
    start_col = start_point[1]
    end_line = end_point[0] + 1
    end_col = end_point[1]
    if eb > sb and end_col == 0 and end_line > start_line and source[eb - 1] == 10:
        prev_end = eb - 1
        if prev_end > sb and source[prev_end - 1] == 13:
            prev_end -= 1
        prev_nl = source.rfind(b"\n", 0, prev_end)
        end_line = end_line - 1
        end_col = prev_end - (prev_nl + 1) if prev_nl >= 0 else prev_end
    return Span(
        start_byte=sb,
        end_byte=eb,
        start_line=start_line,
        start_col=start_col,
        end_line=start_line if end_line < start_line else end_line,
        end_col=0 if end_col < 0 else end_col,
    )


def strip_angle_generics(text: str, *, preserve_unmatched_gt: bool = False) -> str:
    """Strip balanced '<...>' generic or template arguments while preserving surrounding text."""
    if "<" not in text:
        return text
    out: list[str] = []
    depth = 0
    for ch in text:
        if ch == "<":
            depth += 1
        elif ch == ">":
            if depth > 0:
                depth -= 1
            elif preserve_unmatched_gt:
                out.append(ch)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def detail_to_dict(detail: Optional[SymbolDetail]) -> Optional[dict[str, object]]:
    """Serialize role-typed SymbolDetail to its canonical plain-dict representation."""
    if detail is None:
        return None
    if isinstance(detail, CallableDetail):
        return {
            "detail_kind": "callable",
            "signature": detail.signature,
            "return_type": detail.return_type,
            "arg_count": detail.arg_count,
            "visibility": detail.visibility,
            "modifiers": list(detail.modifiers),
            "decorators": list(detail.decorators),
        }
    if isinstance(detail, TypeDetail):
        return {
            "detail_kind": "type",
            "signature": detail.signature,
            "bases": list(detail.bases),
            "visibility": detail.visibility,
            "modifiers": list(detail.modifiers),
            "decorators": list(detail.decorators),
        }
    if isinstance(detail, ValueDetail):
        return {
            "detail_kind": "value",
            "type_expr": detail.type_expr,
            "visibility": detail.visibility,
            "modifiers": list(detail.modifiers),
        }
    if isinstance(detail, SectionDetail):
        return {"detail_kind": "section", "level": detail.level}
    return None


__all__ = [
    "AST_CATCH_UP_SYNC_REF",
    "AST_CLEAN_REF",
    "AST_EXTENSION_POINTS",
    "AST_GREP_REF",
    "AST_INDEX_UPDATED_EVENT",
    "AST_OUTLINE_REF",
    "AST_PARSE_FILES_REF",
    "AST_QUERY_NODES_REF",
    "AST_QUERY_REGIONS_REF",
    "AST_RESOLVE_REF",
    "AST_SLICE_PARTS_REF",
    "AST_STATUS_REF",
    "AST_SYNC_REF",
    "AST_TRAVERSE_EDGES_REF",
    "AstConfig",
    "AstContributesSpec",
    "AstIndexUpdatedPayload",
    "BindingFilter",
    "CallableDetail",
    "CleanInput",
    "CleanOutput",
    "CustomParseInput",
    "CustomParseItem",
    "EdgeKind",
    "FileOutline",
    "FileParseItem",
    "FileRegionsResult",
    "FileSymbolGraph",
    "GrepFileHit",
    "GrepInput",
    "GrepOutput",
    "GrepPatternResult",
    "ImportSpec",
    "InlineGrammarSpec",
    "JsonScalar",
    "LanguageSpec",
    "MemberCategoryFilter",
    "OutlineInput",
    "OutlineNode",
    "OutlineOutput",
    "ParsedSelector",
    "ParseFilesInput",
    "ParseFilesOutput",
    "PartialSiblingHint",
    "PostParseRefineInput",
    "PostParseRefineItem",
    "QueryNodesInput",
    "QueryNodesOutput",
    "QueryRegionsInput",
    "QueryRegionsOutput",
    "ReachedNodeLayer",
    "ReceiverAliasesSpec",
    "RelationEdge",
    "ResolutionStatus",
    "ResolvedSelectorItem",
    "ResolveInput",
    "ResolveOutput",
    "ScopeRulesSpec",
    "SectionDetail",
    "SlicePartKind",
    "SlicedPartItem",
    "SlicePartsInput",
    "SlicePartsOutput",
    "SpaceIndexStats",
    "Span",
    "StatusInput",
    "StatusOutput",
    "SymbolDetail",
    "SymbolFoldingSpec",
    "SymbolNode",
    "SyncInput",
    "SyncOutput",
    "SyntaxRegion",
    "TraverseDirection",
    "TraverseEdgesInput",
    "TraverseEdgesOutput",
    "TypeDetail",
    "ValueDetail",
    "VisibilityFilter",
    "VisibilityRulesSpec",
    "detail_to_dict",
    "make_span_from_points",
    "parse_selector",
    "strip_angle_generics",
]
