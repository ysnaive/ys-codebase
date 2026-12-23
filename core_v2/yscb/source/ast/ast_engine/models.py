"""Single-identity re-export of `yscb.ast.sdk` plus internal coordinate helpers."""

from __future__ import annotations

from typing import Final

from core.surface.sdk import TaskRef
from core.surface.sdk.advanced import TaskId

from yscb.ast.sdk import (
    AST_CLEAN_REF,
    AST_EXTENSION_POINTS,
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


AST_CATCH_UP_SYNC_REF: Final[TaskRef[SyncInput, SyncOutput]] = TaskRef(
    TaskId("ast.catch_up_sync"), SyncInput, SyncOutput
)


def make_span_from_points(
    source: bytes,
    start_byte: int,
    end_byte: int,
    start_point: tuple[int, int],
    end_point: tuple[int, int],
) -> Span:
    """Build a 1-based Span from 0-based Tree-sitter points, converging trailing-newline end_line."""
    sb = max(0, min(start_byte, len(source)))
    eb = max(sb, min(end_byte, len(source)))
    start_line = start_point[0] + 1
    start_col = start_point[1]
    end_line = end_point[0] + 1
    end_col = end_point[1]
    if eb > sb and end_col == 0 and end_line > start_line and source[eb - 1 : eb] == b"\n":
        prev_end = eb - 1
        if prev_end > sb and source[prev_end - 1 : prev_end] == b"\r":
            prev_end -= 1
        prev_nl = source.rfind(b"\n", 0, prev_end)
        end_line = end_line - 1
        end_col = prev_end - (prev_nl + 1) if prev_nl >= 0 else prev_end
    return Span(
        start_byte=sb,
        end_byte=eb,
        start_line=start_line,
        start_col=start_col,
        end_line=max(start_line, end_line),
        end_col=max(0, end_col),
    )


__all__ = [
    "AST_CATCH_UP_SYNC_REF",
    "AST_CLEAN_REF",
    "AST_EXTENSION_POINTS",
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
    "make_span_from_points",
    "parse_selector",
]
