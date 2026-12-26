"""L0 stateless parsing, SyntaxRegion extraction, outline, and lossless slicing coordinator."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import PurePosixPath
from typing import Optional

from core.surface.sdk import ErrorCode, ProgressEvent, SemanticUri, TaskContext, TaskRef, YscbError

from ._prof import prof_scope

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
    SyntaxRegion,
    parse_selector,
)
from .parsers.custom_parsers import (
    parse_css_items,
    parse_html_items,
    parse_spice_items,
    refine_markdown_items,
)
from .parsers.treesitter_driver import TreeSitterDriver
from .slicer import build_file_outline, find_symbols_in_graph, slice_symbol_part, suggest_similar_symbols


def _strip_dot_slash(path_str: str) -> str:
    """Safely remove leading './' segments without corrupting dotfiles such as '.agents/...'."""
    norm = path_str.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _normalize_utf8_bytes(data: bytes) -> bytes:
    """Ensure bytes are valid UTF-8 once before parsing/slicing so byte spans always align."""
    if data.isascii():
        return data
    try:
        data.decode("utf-8")
        return data
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace").encode("utf-8")


def _is_abs_host_path(raw: str) -> bool:
    """Detect POSIX or Windows absolute path strings without importing os.path."""
    if raw.startswith("/") or raw.startswith("\\"):
        return True
    return len(raw) >= 2 and raw[1] == ":" and raw[0].isalpha()


def _resolve_target_uri(ctx: TaskContext, raw: str) -> SemanticUri:
    """Resolve explicit semantic URI, absolute path, caller_cwd-relative path, or project:// relative path."""
    if "://" in raw:
        return ctx.vfs.bind_uri(raw)
    if _is_abs_host_path(raw):
        return ctx.resolve_uri(raw)
    try:
        cand = ctx.resolve_uri(raw)
        if ctx.vfs.exists(cand):
            return cand
    except (YscbError, ValueError, OSError):
        pass
    return ctx.vfs.bind_uri(f"project://{_strip_dot_slash(raw)}")


def resolve_vfs_source_bytes(ctx: TaskContext, target: str) -> tuple[str, bytes]:
    """Read target path or semantic URI via ScopedVfs and return (normalized_path, utf8_bytes)."""
    raw = target.strip()
    try:
        uri_obj = _resolve_target_uri(ctx, raw)
        data = ctx.vfs.read_bytes(uri_obj)
        norm = uri_obj.rel_path if uri_obj.rel_path else str(uri_obj)
        return (_strip_dot_slash(norm), _normalize_utf8_bytes(data))
    except ValueError as exc:
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Invalid target '{raw}': {exc}") from exc
    except OSError as exc:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Cannot read target '{raw}': {exc.strerror or type(exc).__name__}",
        ) from exc


_PARSE_PROGRESS_STEP: int = 64
_REGION_CACHE_MAX_ENTRIES: int = 512


class L0Service:
    """Stateless L0 coordinator supporting Tree-sitter, custom parser_task, post_parse_tasks, outline, and slice."""

    def __init__(self, registry: GrammarRegistry) -> None:
        self._registry = registry
        self._query_cache: dict[str, str] = {}
        self._region_cache: dict[tuple[str, str, str, tuple[str, ...]], tuple[SyntaxRegion, ...]] = {}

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

    def _resolve_language(
        self,
        ctx: TaskContext,
        item: FileParseItem,
        norm_path: str,
        space_id: Optional[str] = None,
    ) -> Optional[RegisteredLanguage]:
        if item.language is not None and item.language.strip():
            return self._registry.get_language_by_id(item.language.strip())
        if space_id is not None:
            return self._registry.match_extension(norm_path, space_id=space_id)
        if self._registry.has_space_scoped_language(norm_path):
            probe_target = item.target if "://" in item.target else f"project://{norm_path}"
            try:
                matched_spaces = tuple(str(sp) for sp in ctx.spaces.match_spaces(probe_target))
            except (YscbError, ValueError):
                matched_spaces = ()
            if matched_spaces:
                return self._registry.match_extension(norm_path, space_ids=matched_spaces)
        return self._registry.match_extension(norm_path)

    def _load_item_bytes(self, ctx: TaskContext, item: FileParseItem) -> tuple[str, bytes]:
        if item.inline_content is not None:
            return (_strip_dot_slash(item.target), item.inline_content.encode("utf-8"))
        return resolve_vfs_source_bytes(ctx, item.target)

    def parse_files(
        self,
        ctx: TaskContext,
        req: ParseFilesInput,
        cfg: AstConfig,
        *,
        space_by_target: Optional[Mapping[str, str]] = None,
        raw_bytes_by_target: Optional[Mapping[str, bytes]] = None,
        report_progress: Optional[Callable[[ProgressEvent], None]] = None,
    ) -> ParseFilesOutput:
        """Batch-parse VFS files or inline_content via Tree-sitter or parser_task, then apply post_parse_tasks."""
        if len(req.items) > cfg.max_batch_size:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Batch size {len(req.items)} exceeds AstConfig.max_batch_size ({cfg.max_batch_size}).",
            )
        driver = TreeSitterDriver(self._registry, self._make_query_loader(ctx))
        errors: dict[str, str] = {}
        ordered_results: dict[int, tuple[FileSymbolGraph, RegisteredLanguage, str]] = {}
        orig_target_by_idx: dict[int, str] = {}
        custom_buckets: dict[str, list[tuple[int, str, RegisteredLanguage, CustomParseItem]]] = {}
        total_items = len(req.items)
        progress_cb = report_progress if total_items > 1 else None
        last_reported = 0
        if progress_cb is not None:
            progress_cb(
                ProgressEvent(
                    phase="parse",
                    completed=0,
                    total=total_items,
                    message=f"Parsing files (0/{total_items})",
                )
            )

        with prof_scope(ctx, "Ast/L0TreeSitterBatch"):
            for idx, item in enumerate(req.items):
                ctx.cancel_token.raise_if_cancelled()
                if progress_cb is not None and idx > 0 and (idx - last_reported) >= _PARSE_PROGRESS_STEP:
                    progress_cb(
                        ProgressEvent(
                            phase="parse",
                            completed=idx,
                            total=total_items,
                            message=f"Parsing files ({idx}/{total_items})",
                        )
                    )
                    last_reported = idx
                orig_target_by_idx[idx] = item.target
                if raw_bytes_by_target is not None and item.target in raw_bytes_by_target:
                    norm_path = _strip_dot_slash(item.target)
                    raw_b = raw_bytes_by_target[item.target]
                    source_bytes = raw_b if raw_b.isascii() else _normalize_utf8_bytes(raw_b)
                else:
                    try:
                        norm_path, source_bytes = self._load_item_bytes(ctx, item)
                    except YscbError as exc:
                        errors[item.target] = exc.detail.message
                        continue
                sp_hint = (
                    space_by_target.get(item.target) or space_by_target.get(norm_path)
                    if space_by_target is not None
                    else None
                )
                lang = self._resolve_language(ctx, item, norm_path, space_id=sp_hint)
                if lang is None:
                    errors[item.target] = f"Unsupported or unregistered language for target '{item.target}'."
                    continue
                if lang.spec.parser_task is not None:
                    content_text = source_bytes.decode("utf-8", errors="replace")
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
                content_text = source_bytes.decode("utf-8", errors="replace") if lang.spec.post_parse_tasks else ""
                ordered_results[idx] = (graph, lang, content_text)

        if custom_buckets:
            with prof_scope(ctx, "Ast/L0CustomParsers"):
                for tid_str, bucket in custom_buckets.items():
                    ctx.cancel_token.raise_if_cancelled()
                    custom_req = CustomParseInput(items=tuple(b[3] for b in bucket))
                    out_val: Optional[ParseFilesOutput] = None
                    err_msg = ""
                    if tid_str == "ast.parse_html":
                        out_val = parse_html_items(custom_req)
                    elif tid_str == "ast.parse_css":
                        out_val = parse_css_items(custom_req)
                    elif tid_str == "ast.parse_spice":
                        out_val = parse_spice_items(custom_req)
                    else:
                        ref = TaskRef(tid_str, CustomParseInput, ParseFilesOutput)
                        outcome = ctx.call(ref, custom_req)
                        if outcome.ok and outcome.value is not None:
                            out_val = outcome.value
                        else:
                            err_msg = outcome.error.message if outcome.error is not None else f"parser_task '{tid_str}' failed."
                    if out_val is None:
                        for _i, orig_t, _l, _ci in bucket:
                            errors[orig_t] = err_msg
                        continue
                    by_path: dict[str, FileSymbolGraph] = {g.file_path: g for g in out_val.graphs}
                    for b_idx, orig_t, b_lang, b_ci in bucket:
                        if b_ci.file_path in out_val.errors:
                            errors[orig_t] = out_val.errors[b_ci.file_path]
                        elif b_ci.file_path in by_path:
                            ordered_results[b_idx] = (by_path[b_ci.file_path], b_lang, b_ci.content)
                        else:
                            errors[orig_t] = f"parser_task '{tid_str}' omitted graph for '{orig_t}'."

        with prof_scope(ctx, "Ast/L0PostParseTasks"):
            self._apply_post_parse_tasks(ctx, ordered_results, orig_target_by_idx, errors)
        if progress_cb is not None:
            progress_cb(
                ProgressEvent(
                    phase="parse",
                    completed=total_items,
                    total=total_items,
                    message=f"Parsing files ({total_items}/{total_items})",
                )
            )
        final_graphs = tuple(ordered_results[i][0] for i in sorted(ordered_results.keys()))
        return ParseFilesOutput(graphs=final_graphs, errors=errors)

    def _apply_post_parse_tasks(
        self,
        ctx: TaskContext,
        ordered_results: dict[int, tuple[FileSymbolGraph, RegisteredLanguage, str]],
        orig_target_by_idx: Mapping[int, str],
        errors: dict[str, str],
    ) -> None:
        """Apply post_parse_tasks in topological donor order, propagating failures and sealing decl_sig_hash."""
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
            refine_req = PostParseRefineInput(items=tuple(batch_items))
            out_val_ref: Optional[ParseFilesOutput] = None
            err_msg_ref = ""
            if tid_str == "ast.refine_markdown":
                out_val_ref = refine_markdown_items(refine_req)
            else:
                ref = TaskRef(tid_str, PostParseRefineInput, ParseFilesOutput)
                outcome = ctx.call(ref, refine_req)
                if outcome.ok and outcome.value is not None:
                    out_val_ref = outcome.value
                else:
                    err_msg_ref = (
                        outcome.error.message if outcome.error is not None else f"post_parse_task '{tid_str}' failed."
                    )
            if out_val_ref is None:
                for idx in batch_indices:
                    errors[orig_target_by_idx.get(idx, ordered_results[idx][0].file_path)] = err_msg_ref
                continue
            out_val = out_val_ref
            by_path: dict[str, FileSymbolGraph] = {g.file_path: g for g in out_val.graphs}
            for idx in batch_indices:
                old_g, lang, content = ordered_results[idx]
                orig_t = orig_target_by_idx.get(idx, old_g.file_path)
                if old_g.file_path in out_val.errors:
                    errors[orig_t] = out_val.errors[old_g.file_path]
                elif orig_t in out_val.errors:
                    errors[orig_t] = out_val.errors[orig_t]
                new_g = by_path.get(old_g.file_path)
                if new_g is not None:
                    ordered_results[idx] = (new_g, lang, content)
                    touched_indices.add(idx)

        for idx in touched_indices:
            g, lang, content = ordered_results[idx]
            sealed_hash = compute_decl_sig_hash(g.imports, g.is_barrel, g.exported_names, g.root_nodes)
            if sealed_hash != g.decl_sig_hash:
                ordered_results[idx] = (replace(g, decl_sig_hash=sealed_hash), lang, content)

    def query_regions(
        self,
        ctx: TaskContext,
        req: QueryRegionsInput,
        cfg: AstConfig,
        *,
        space_by_target: Optional[Mapping[str, str]] = None,
    ) -> QueryRegionsOutput:
        """Fast L0 SyntaxRegion extraction strictly skipping symbol tree building and post_parse_tasks."""
        if len(req.items) > cfg.max_batch_size:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Batch size {len(req.items)} exceeds AstConfig.max_batch_size ({cfg.max_batch_size}).",
            )
        driver = TreeSitterDriver(self._registry, self._make_query_loader(ctx))
        results: list[FileRegionsResult] = []
        errors: dict[str, str] = {}
        with prof_scope(ctx, "Ast/L0QueryRegions"):
            for item in req.items:
                try:
                    norm_path, source_bytes = self._load_item_bytes(ctx, item)
                except YscbError as exc:
                    errors[item.target] = exc.detail.message
                    continue
                sp_hint = (
                    space_by_target.get(item.target) or space_by_target.get(norm_path)
                    if space_by_target is not None
                    else None
                )
                lang = self._resolve_language(ctx, item, norm_path, space_id=sp_hint)
                if lang is None:
                    errors[item.target] = f"Unsupported or unregistered language for target '{item.target}'."
                    continue
                content_hash = compute_content_hash(source_bytes)
                if lang.spec.parser_task is not None and not lang.spec.grammar:
                    results.append(
                        FileRegionsResult(
                            target=item.target,
                            language=lang.lang_id,
                            content_hash=content_hash,
                            regions=(),
                        )
                    )
                    continue
                grammar_ref = lang.grammar_ref_for_extension(PurePosixPath(norm_path).suffix)
                cache_key = (lang.lang_id, grammar_ref, content_hash, req.kinds)
                cached_regs = self._region_cache.get(cache_key)
                if cached_regs is not None:
                    results.append(
                        FileRegionsResult(
                            target=item.target,
                            language=lang.lang_id,
                            content_hash=content_hash,
                            regions=cached_regs,
                        )
                    )
                    continue
                try:
                    regions = driver.extract_regions(lang, norm_path, source_bytes, kinds=req.kinds)
                except YscbError as exc:
                    errors[item.target] = exc.detail.message
                    continue
                if len(self._region_cache) >= _REGION_CACHE_MAX_ENTRIES:
                    self._region_cache.pop(next(iter(self._region_cache)))
                self._region_cache[cache_key] = regions
                results.append(
                    FileRegionsResult(
                        target=item.target,
                        language=lang.lang_id,
                        content_hash=content_hash,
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
            try:
                bound = _resolve_target_uri(ctx, raw_f)
                norm = _strip_dot_slash(bound.rel_path if bound.rel_path else str(bound))
            except (YscbError, ValueError):
                norm = _strip_dot_slash(raw_f)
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
        file_bytes_cache: dict[str, tuple[Optional[tuple[str, bytes]], str]] = {}
        parsed_cache: dict[str, tuple[Optional[FileSymbolGraph], str]] = {}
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
            cached_bytes = file_bytes_cache.get(file_target)
            if cached_bytes is None:
                try:
                    cached_bytes = (resolve_vfs_source_bytes(ctx, file_target), "")
                except YscbError as exc:
                    cached_bytes = (None, exc.detail.message)
                file_bytes_cache[file_target] = cached_bytes
            loaded_pair, load_err = cached_bytes
            if loaded_pair is None:
                items_out.append(SlicedPartItem(raw_target, "", file_target, req.part, empty_span, "", error=load_err))
                continue
            norm_path, source_bytes = loaded_pair
            cached_graph = parsed_cache.get(norm_path)
            if cached_graph is None:
                parsed = self.parse_files(
                    ctx,
                    ParseFilesInput(
                        items=(FileParseItem(target=norm_path),),
                        include_parts=True,
                    ),
                    cfg,
                    raw_bytes_by_target={norm_path: source_bytes},
                )
                if parsed.graphs:
                    cached_graph = (parsed.graphs[0], "")
                else:
                    cached_graph = (None, parsed.errors.get(norm_path, f"Failed to parse '{norm_path}'."))
                parsed_cache[norm_path] = cached_graph
            graph, parse_err = cached_graph
            if graph is None:
                items_out.append(SlicedPartItem(raw_target, "", norm_path, req.part, empty_span, "", error=parse_err))
                continue
            matches = find_symbols_in_graph(graph, eff_sel)
            if not matches:
                hint = suggest_similar_symbols(graph, eff_sel.qualified_name)
                msg = f"Symbol '{eff_sel.qualified_name}' not found in '{norm_path}'."
                if hint:
                    msg = f"{msg} {hint}"
                items_out.append(SlicedPartItem(raw_target, "", norm_path, req.part, empty_span, "", error=msg))
                continue
            node = matches[0]
            try:
                content, span, line_nums = slice_symbol_part(source_bytes, node, req.part)
            except ValueError as exc:
                items_out.append(SlicedPartItem(raw_target, node.id, norm_path, req.part, node.span, "", error=str(exc)))
                continue
            items_out.append(SlicedPartItem(raw_target, node.id, norm_path, req.part, span, content, line_numbers=line_nums))
        return SlicePartsOutput(items=tuple(items_out), raw=req.raw)
