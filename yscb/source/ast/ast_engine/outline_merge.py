"""Cross-file `-m` partial outline merging over L0 outlines and L1 sibling hints."""

from __future__ import annotations

from dataclasses import replace
from typing import Optional

from core.surface.sdk import TaskContext

from .grammar_registry import GrammarRegistry
from .l0_service import L0Service
from .models import AstConfig, FileOutline, OutlineInput, OutlineNode, OutlineOutput, PartialSiblingHint
from .slicer import matches_outline_filter_values
from .snapshot_ready import ensure_snapshot_ready
from .store import AstStore, read_partial_siblings


def _tag_outline_source(nodes: tuple[OutlineNode, ...], src_file: str) -> tuple[OutlineNode, ...]:
    return tuple(
        replace(
            n,
            source_file=n.source_file or src_file,
            children=_tag_outline_source(n.children, src_file),
        )
        for n in nodes
    )


def _find_outline_by_fqn(nodes: tuple[OutlineNode, ...], target_fqn: str) -> Optional[OutlineNode]:
    for n in nodes:
        if n.fqn == target_fqn:
            return n
        sub = _find_outline_by_fqn(n.children, target_fqn)
        if sub is not None:
            return sub
    return None


def _filter_outline_nodes(nodes: tuple[OutlineNode, ...], req: OutlineInput) -> tuple[OutlineNode, ...]:
    if req.visibility is None and req.binding is None and req.kind is None:
        return nodes
    out: list[OutlineNode] = []
    for n in nodes:
        kids = _filter_outline_nodes(n.children, req)
        if matches_outline_filter_values(n.kind, n.visibility, n.modifiers, req) or kids:
            out.append(replace(n, children=kids))
    return tuple(out)


def _merge_outline_nodes(
    nodes: tuple[OutlineNode, ...],
    cur_file: str,
    sibling_outlines: dict[str, FileOutline],
) -> tuple[OutlineNode, ...]:
    merged: list[OutlineNode] = []
    for n in nodes:
        kids = _merge_outline_nodes(n.children, cur_file, sibling_outlines)
        if n.partial_siblings:
            combined_kids: list[OutlineNode] = list(_tag_outline_source(kids, cur_file))
            for sib in sorted(n.partial_siblings, key=lambda s: (s.file_path, s.start_line)):
                sib_out = sibling_outlines.get(sib.file_path)
                if sib_out is None or sib_out.error:
                    continue
                match = _find_outline_by_fqn(sib_out.nodes, n.fqn)
                if match is not None:
                    combined_kids.extend(_tag_outline_source(match.children, sib.file_path))
            merged.append(replace(n, children=tuple(combined_kids)))
        else:
            merged.append(replace(n, children=kids))
    return tuple(merged)


def outline_with_merge(
    ctx: TaskContext,
    store: AstStore,
    registry: GrammarRegistry,
    l0: L0Service,
    req: OutlineInput,
    cfg: AstConfig,
) -> OutlineOutput:
    """Produce pure L0 file outlines with lock-free L1 partial sibling hints or cross-file `-m` merge."""
    if req.merged:
        ensure_snapshot_ready(ctx, store, registry, cfg, (), force_sync=False)

    def _sib_provider(fp: str) -> dict[str, tuple[PartialSiblingHint, ...]]:
        if not store.db_exists(ctx.vfs):
            return {}
        db = store.get_or_open()
        with db.read_snapshot() as reader:
            return read_partial_siblings(reader, fp)

    if not req.merged:
        return l0.outline(ctx, req, cfg, partial_siblings_provider=_sib_provider)

    # Collect partial_siblings BEFORE applying -v/-k/-b filters so cross-file partial containers survive
    unfiltered_req = OutlineInput(files=req.files, merged=False, doc=req.doc)
    base_out = l0.outline(ctx, unfiltered_req, cfg, partial_siblings_provider=_sib_provider)
    sib_paths: list[str] = []
    seen_sib: set[str] = set()

    def _collect_sibs(nodes: tuple[OutlineNode, ...]) -> None:
        for n in nodes:
            for sh in n.partial_siblings:
                if sh.file_path not in seen_sib:
                    seen_sib.add(sh.file_path)
                    sib_paths.append(sh.file_path)
            _collect_sibs(n.children)

    for fo in base_out.files:
        _collect_sibs(fo.nodes)
    if not sib_paths:
        return OutlineOutput(
            files=tuple(replace(f, merged=True, nodes=_filter_outline_nodes(f.nodes, req)) for f in base_out.files)
        )

    sib_req = OutlineInput(files=tuple(sib_paths), merged=False, doc=req.doc)
    sib_res = l0.outline(ctx, sib_req, cfg)
    sib_map = {fo.file_path: fo for fo in sib_res.files}
    merged_files = tuple(
        replace(
            fo,
            merged=True,
            nodes=_filter_outline_nodes(_merge_outline_nodes(fo.nodes, fo.file_path, sib_map), req),
        )
        for fo in base_out.files
    )
    return OutlineOutput(files=merged_files)
