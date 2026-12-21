"""L0 stateless parsing, SyntaxRegion extraction, outline, and lossless slicing coordinator."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Optional

from core.surface.sdk import ErrorCode, TaskContext, TaskRef, YscbError

from .grammar_registry import GrammarRegistry, RegisteredLanguage
from .hashing import compute_content_hash, compute_decl_sig_hash
from .models import (
    AstConfig,
    CustomParseInput,
    CustomParseItem,
    FileOutline,
    FileParseItem,
    FileRegionsResult,
    FileSymbolGraph,
    OutlineInput,
    OutlineOutput,
    ParseFilesInput,
    ParseFilesOutput,
    PartialSiblingHint,
    PostParseRefineInput,
    PostParseRefineItem,
    QueryRegionsInput,
    QueryRegionsOutput,
    SlicedPartItem,
    SlicePartsInput,
    SlicePartsOutput,
    Span,
    parse_selector,
)
from .parsers.treesitter_driver import TreeSitterDriver
from .slicer import build_file_outline, find_symbols_in_graph, slice_symbol_part


def resolve_vfs_source_bytes(ctx: TaskContext, target: str) -> tuple[str, bytes]:
    """Read target path or semantic URI via ScopedVfs and return (normalized_path, utf8_bytes)."""
    raw = target.strip()
    try:
        if "://" in raw:
            data = ctx.vfs.read_bytes(raw)
            bound = ctx.vfs.bind_uri(raw)
            norm = bound.rel_path if bound.rel_path else raw
            return (norm.replace("\\", "/"), data)
        norm_rel = raw.replace("\\", "/").lstrip("./")
        data = ctx.vfs.read_bytes(f"project://{norm_rel}")
        return (norm_rel, data)
    except OSError as exc:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Cannot read target '{raw}': {exc.strerror or type(exc).__name__}",
        ) from exc


class L0Service:
    """Stateless L0 coordinator supporting Tree-sitter, custom parser_task, post_parse_tasks, outline, and slice."""

    def __init__(self, registry: GrammarRegistry) -> None:
        self._registry = registry
        self._query_cache: dict[str, str] = {}

    def _make_query_loader(self, ctx: TaskContext) -> Callable[[str], str]:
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
        """Batch-parse VFS files or inline_content via Tree-sitter or parser_task, then apply post_parse_tasks."""
        if len(req.items) > cfg.max_batch_size:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Batch size {len(req.items)} exceeds AstConfig.max_batch_size ({cfg.max_batch_size}).",
            )
        driver = TreeSitterDriver(self._registry, self._make_query_loader(ctx))
        errors: dict[str, str] = {}
        ordered_results: dict[int, tuple[FileSymbolGraph, RegisteredLanguage, str]] = {}
        custom_buckets: dict[str, list[tuple[int, str, RegisteredLanguage, CustomParseItem]]] = {}

        for idx, item in enumerate(req.items):
            try:
                norm_path, source_bytes = self._load_item_bytes(ctx, item)
            except YscbError as exc:
                errors[item.target] = exc.detail.message
                continue
            lang = self._resolve_language(item, norm_path)
            if lang is None:
                errors[item.target] = f"Unsupported or unregistered language for target '{item.target}'."
                continue
            content_text = source_bytes.decode("utf-8", errors="replace")
            if lang.spec.parser_task is not None:
                c_item = CustomParseItem(
                    file_path=norm_path,
                    language=lang.lang_id,
                    content=content_text,
                    content_hash=compute_content_hash(source_bytes),
                    include_parts=req.include_parts,
                    include_regions=req.include_regions,
                    region_kinds=req.region_kinds,
                )
                custom_buckets.setdefault(lang.spec.parser_task.value, []).append((idx, item.target, lang, c_item))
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
                errors[item.target] = exc.detail.message
                continue
            ordered_results[idx] = (graph, lang, content_text)

        for tid_str, bucket in custom_buckets.items():
            ref = TaskRef(tid_str, CustomParseInput, ParseFilesOutput)
            outcome = ctx.call(ref, CustomParseInput(items=tuple(b[3] for b in bucket)))
            if not outcome.ok or outcome.value is None:
                err_msg = outcome.error.message if outcome.error is not None else f"parser_task '{tid_str}' failed."
                for _i, orig_t, _l, _ci in bucket:
                    errors[orig_t] = err_msg
                continue
            out_val = outcome.value
            by_path: dict[str, FileSymbolGraph] = {g.file_path: g for g in out_val.graphs}
            for b_idx, orig_t, b_lang, b_ci in bucket:
                if b_ci.file_path in out_val.errors:
                    errors[orig_t] = out_val.errors[b_ci.file_path]
                elif b_ci.file_path in by_path:
                    ordered_results[b_idx] = (by_path[b_ci.file_path], b_lang, b_ci.content)
                else:
                    errors[orig_t] = f"parser_task '{tid_str}' omitted graph for '{orig_t}'."

        self._apply_post_parse_tasks(ctx, ordered_results)
        final_graphs = tuple(ordered_results[i][0] for i in sorted(ordered_results.keys()))
        return ParseFilesOutput(graphs=final_graphs, errors=errors)

    def _apply_post_parse_tasks(
        self,
        ctx: TaskContext,
        ordered_results: dict[int, tuple[FileSymbolGraph, RegisteredLanguage, str]],
    ) -> None:
        """Apply post_parse_tasks in topological donor order and seal decl_sig_hash afterward."""
        task_order: list[str] = []
        seen_tasks: set[str] = set()
        for idx in sorted(ordered_results.keys()):
            _g, lang, _content = ordered_results[idx]
            for tid in lang.spec.post_parse_tasks:
                if tid.value not in seen_tasks:
                    seen_tasks.add(tid.value)
                    task_order.append(tid.value)

        touched_indices: set[int] = set()
        for tid_str in task_order:
            batch_indices: list[int] = []
            batch_items: list[PostParseRefineItem] = []
            for idx in sorted(ordered_results.keys()):
                g, lang, content = ordered_results[idx]
                if any(t.value == tid_str for t in lang.spec.post_parse_tasks):
                    batch_indices.append(idx)
                    batch_items.append(PostParseRefineItem(file_path=g.file_path, content=content, graph=g))
            if not batch_items:
                continue
            ref = TaskRef(tid_str, PostParseRefineInput, ParseFilesOutput)
            outcome = ctx.call(ref, PostParseRefineInput(items=tuple(batch_items)))
            if outcome.ok and outcome.value is not None:
                by_path: dict[str, FileSymbolGraph] = {g.file_path: g for g in outcome.value.graphs}
                for idx in batch_indices:
                    old_g, lang, content = ordered_results[idx]
                    new_g = by_path.get(old_g.file_path)
                    if new_g is not None:
                        ordered_results[idx] = (new_g, lang, content)
                        touched_indices.add(idx)

        for idx in touched_indices:
            g, lang, content = ordered_results[idx]
            sealed_hash = compute_decl_sig_hash(g.imports, g.is_barrel, g.exported_names, g.root_nodes)
            if sealed_hash != g.decl_sig_hash:
                ordered_results[idx] = (replace(g, decl_sig_hash=sealed_hash), lang, content)

    def query_regions(self, ctx: TaskContext, req: QueryRegionsInput, cfg: AstConfig) -> QueryRegionsOutput:
        """Fast L0 SyntaxRegion extraction strictly skipping symbol tree building and post_parse_tasks."""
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
                errors[item.target] = exc.detail.message
                continue
            lang = self._resolve_language(item, norm_path)
            if lang is None:
                errors[item.target] = f"Unsupported or unregistered language for target '{item.target}'."
                continue
            try:
                regions = driver.extract_regions(lang, norm_path, source_bytes, kinds=req.kinds)
            except YscbError as exc:
                errors[item.target] = exc.detail.message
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

    def outline(
        self,
        ctx: TaskContext,
        req: OutlineInput,
        cfg: AstConfig,
        *,
        partial_siblings_provider: Optional[Callable[[str], Mapping[str, tuple[PartialSiblingHint, ...]]]] = None,
    ) -> OutlineOutput:
        """Produce structured file outlines via pure L0 parsing (optionally attaching L1 sibling hints)."""
        parse_out = self.parse_files(
            ctx,
            ParseFilesInput(items=tuple(FileParseItem(target=f) for f in req.files), include_parts=False),
            cfg,
        )
        by_path = {g.file_path: g for g in parse_out.graphs}
        out_files: list[FileOutline] = []
        for raw_f in req.files:
            if raw_f in parse_out.errors:
                out_files.append(FileOutline(file_path=raw_f, language="", error=parse_out.errors[raw_f]))
                continue
            if "://" in raw_f:
                try:
                    norm = ctx.vfs.bind_uri(raw_f).rel_path.replace("\\", "/")
                except YscbError:
                    norm = raw_f.replace("\\", "/")
            else:
                norm = raw_f.replace("\\", "/").lstrip("./")
            g = by_path.get(norm)
            if g is None:
                for cand in parse_out.graphs:
                    if cand.file_path == raw_f or cand.file_path.endswith(f"/{norm}"):
                        g = cand
                        break
            if g is None:
                out_files.append(FileOutline(file_path=raw_f, language="", error=f"Failed to parse '{raw_f}'."))
                continue
            sibs = partial_siblings_provider(g.file_path) if partial_siblings_provider is not None else None
            out_files.append(build_file_outline(g, req, partial_siblings_by_fqn=sibs))
        return OutlineOutput(files=tuple(out_files))

    def slice_parts(
        self,
        ctx: TaskContext,
        req: SlicePartsInput,
        cfg: AstConfig,
        *,
        l1_target_resolver: Optional[Callable[[str], tuple[Optional[str], Optional[str], str]]] = None,
    ) -> SlicePartsOutput:
        """Losslessly slice symbol parts; '<path>::<fqn>' targets run 100% pure L0 without L1 index."""
        items_out: list[SlicedPartItem] = []
        empty_span = Span(0, 0, 1, 0, 1, 0)
        for raw_target in req.targets:
            try:
                sel = parse_selector(raw_target)
            except ValueError as exc:
                items_out.append(SlicedPartItem(raw_target, "", "", req.part, empty_span, "", error=str(exc)))
                continue
            file_target = sel.file_prefix
            eff_sel = sel
            if file_target is None:
                if l1_target_resolver is None:
                    items_out.append(
                        SlicedPartItem(
                            raw_target, "", "", req.part, empty_span, "",
                            error=f"Target '{raw_target}' has no file prefix and L1 index resolver is unavailable.",
                        )
                    )
                    continue
                res_file, res_sym_id, res_err = l1_target_resolver(raw_target)
                if res_err or res_file is None:
                    items_out.append(SlicedPartItem(raw_target, "", "", req.part, empty_span, "", error=res_err or "Not found"))
                    continue
                file_target = res_file
                if res_sym_id is not None and "::" in res_sym_id:
                    eff_sel = parse_selector(res_sym_id)
            try:
                norm_path, source_bytes = resolve_vfs_source_bytes(ctx, file_target)
            except YscbError as exc:
                items_out.append(SlicedPartItem(raw_target, "", file_target, req.part, empty_span, "", error=exc.detail.message))
                continue
            parsed = self.parse_files(
                ctx,
                ParseFilesInput(
                    items=(FileParseItem(target=norm_path, inline_content=source_bytes.decode("utf-8", errors="replace")),),
                    include_parts=True,
                ),
                cfg,
            )
            if not parsed.graphs:
                err_msg = parsed.errors.get(norm_path, f"Failed to parse '{norm_path}'.")
                items_out.append(SlicedPartItem(raw_target, "", norm_path, req.part, empty_span, "", error=err_msg))
                continue
            matches = find_symbols_in_graph(parsed.graphs[0], eff_sel)
            if not matches:
                items_out.append(
                    SlicedPartItem(raw_target, "", norm_path, req.part, empty_span, "", error=f"Symbol '{eff_sel.qualified_name}' not found in '{norm_path}'.")
                )
                continue
            node = matches[0]
            try:
                content, span, line_nums = slice_symbol_part(source_bytes, node, req.part)
            except ValueError as exc:
                items_out.append(SlicedPartItem(raw_target, node.id, norm_path, req.part, node.span, "", error=str(exc)))
                continue
            items_out.append(SlicedPartItem(raw_target, node.id, norm_path, req.part, span, content, line_numbers=line_nums))
        return SlicePartsOutput(items=tuple(items_out), raw=req.raw)
