"""L0 stateless parsing and SyntaxRegion extraction coordinator."""

from __future__ import annotations

from typing import Optional

from core.surface.sdk import ErrorCode, TaskContext, YscbError

from .grammar_registry import GrammarRegistry, RegisteredLanguage
from .hashing import compute_content_hash
from .models import (
    AstConfig,
    FileParseItem,
    FileRegionsResult,
    FileSymbolGraph,
    ParseFilesInput,
    ParseFilesOutput,
    QueryRegionsInput,
    QueryRegionsOutput,
)
from .parsers.treesitter_driver import TreeSitterDriver


def resolve_vfs_source_bytes(ctx: TaskContext, target: str) -> tuple[str, bytes]:
    """Read target path or semantic URI via ScopedVfs and return (normalized_path, utf8_bytes)."""
    raw = target.strip()
    if "://" in raw:
        data = ctx.vfs.read_bytes(raw)
        bound = ctx.vfs.bind_uri(raw)
        norm = bound.rel_path if bound.rel_path else raw
        return (norm.replace("\\", "/"), data)
    norm_rel = raw.replace("\\", "/").lstrip("./")
    data = ctx.vfs.read_bytes(f"project://{norm_rel}")
    return (norm_rel, data)


class L0Service:
    """Stateless L0 coordinator wrapping TreeSitterDriver with ScopedVfs query caching."""

    def __init__(self, registry: GrammarRegistry) -> None:
        self._registry = registry
        self._query_cache: dict[str, str] = {}

    def _make_query_loader(self, ctx: TaskContext):
        cache = self._query_cache

        def _load(uri_str: str) -> str:
            cached = cache.get(uri_str)
            if cached is not None:
                return cached
            text = ctx.vfs.read_text(uri_str)
            cache[uri_str] = text
            return text

        return _load

    def _resolve_language(self, item: FileParseItem, norm_path: str) -> Optional[RegisteredLanguage]:
        if item.language is not None and item.language.strip():
            return self._registry.get_language_by_id(item.language.strip())
        return self._registry.match_extension(norm_path)

    def _load_item_bytes(self, ctx: TaskContext, item: FileParseItem) -> tuple[str, bytes]:
        if item.inline_content is not None:
            return (item.target.replace("\\", "/"), item.inline_content.encode("utf-8"))
        return resolve_vfs_source_bytes(ctx, item.target)

    def parse_files(self, ctx: TaskContext, req: ParseFilesInput, cfg: AstConfig) -> ParseFilesOutput:
        """Batch-parse VFS files or inline_content items into immutable FileSymbolGraphs."""
        if len(req.items) > cfg.max_batch_size:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Batch size {len(req.items)} exceeds AstConfig.max_batch_size ({cfg.max_batch_size}).",
            )
        driver = TreeSitterDriver(self._registry, self._make_query_loader(ctx))
        graphs: list[FileSymbolGraph] = []
        errors: dict[str, str] = {}
        for item in req.items:
            try:
                norm_path, source_bytes = self._load_item_bytes(ctx, item)
            except YscbError as exc:
                errors[item.target] = exc.message
                continue
            lang = self._resolve_language(item, norm_path)
            if lang is None:
                errors[item.target] = f"Unsupported or unregistered language for target '{item.target}'."
                continue
            try:
                graph = driver.parse_file(
                    lang,
                    norm_path,
                    source_bytes,
                    include_parts=req.include_parts,
                    include_regions=req.include_regions,
                    region_kinds=req.region_kinds,
                )
            except YscbError as exc:
                errors[item.target] = exc.message
                continue
            graphs.append(graph)
        return ParseFilesOutput(graphs=tuple(graphs), errors=errors)

    def query_regions(self, ctx: TaskContext, req: QueryRegionsInput, cfg: AstConfig) -> QueryRegionsOutput:
        """Fast L0 SyntaxRegion-only extraction skipping symbol tree building and post_parse_tasks."""
        if len(req.items) > cfg.max_batch_size:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Batch size {len(req.items)} exceeds AstConfig.max_batch_size ({cfg.max_batch_size}).",
            )
        driver = TreeSitterDriver(self._registry, self._make_query_loader(ctx))
        results: list[FileRegionsResult] = []
        errors: dict[str, str] = {}
        for item in req.items:
            try:
                norm_path, source_bytes = self._load_item_bytes(ctx, item)
            except YscbError as exc:
                errors[item.target] = exc.message
                continue
            lang = self._resolve_language(item, norm_path)
            if lang is None:
                errors[item.target] = f"Unsupported or unregistered language for target '{item.target}'."
                continue
            try:
                regions = driver.extract_regions(lang, norm_path, source_bytes, kinds=req.kinds)
            except YscbError as exc:
                errors[item.target] = exc.message
                continue
            results.append(
                FileRegionsResult(
                    target=item.target,
                    language=lang.lang_id,
                    content_hash=compute_content_hash(source_bytes),
                    regions=regions,
                )
            )
        return QueryRegionsOutput(results=tuple(results), errors=errors)
