"""AST 2.0 built-in Markdown L0 adapter (chunked query_regions + parse_files + HTML comment filter).

Directly reuses AST 2.0's built-in `language="markdown"` (which already extracts frontmatter,
fenced_code_block, table_row, code_span, link_destination, html_block, html_tag, list_item,
task_checkbox, and headings) without registering a duplicate dialect.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import hashlib
import json
from typing import Final, Optional

from core.surface.sdk import ErrorCode, TaskContext, YscbError
from yscb.ast.sdk import (
    AST_QUERY_REGIONS_REF,
    FileParseItem,
    FileRegionsResult,
    QueryRegionsInput,
    Span,
    SyntaxRegion,
)

from ._vfs_cache import bounded_fifo_put

MAX_AST_REGION_BATCH: Final[int] = 128
_REGION_CACHE_MAX_ENTRIES: Final[int] = 512
_MD_REGION_DISK_CACHE_URI: Final[str] = "cache://agents-workflow/md_region_cache.json"
_MD_REGION_DISK_CACHE_VERSION: Final[int] = 2
_AST_ENGINE_FP_URIS: Final[tuple[str, ...]] = (
    "module://ast/manifest.json",
    "module://ast/contributes/ast.json",
    "module://ast/assets/queries/markdown.regions.scm",
    "module://ast/assets/queries/markdown.inline.regions.scm",
    "module://ast/assets/queries/markdown.scm",
)


def _compute_ast_engine_fp(ctx: TaskContext) -> str:
    """Compute a lightweight fingerprint of the installed AST module manifest and query contributes."""
    try:
        vfs = ctx.vfs
    except AttributeError:
        return ""
    h = hashlib.sha256()
    h.update(f"v{_MD_REGION_DISK_CACHE_VERSION}\0".encode("utf-8"))
    for uri in _AST_ENGINE_FP_URIS:
        try:
            data = vfs.read_bytes(uri)
        except (AttributeError, FileNotFoundError, OSError, ValueError, YscbError):
            data = b""
        h.update(uri.encode("utf-8"))
        h.update(b"\0")
        h.update(data)
        h.update(b"\0")
    return h.hexdigest()[:16]

_RegionKey = tuple[str, tuple[str, ...]]
_RegionCacheEntry = tuple[str, tuple[SyntaxRegion, ...]]
_RegionCacheMap = dict[_RegionKey, _RegionCacheEntry]


@dataclass(frozen=True, slots=True)
class _RegionSnapshot:
    engine_fp: Optional[str]
    entries: _RegionCacheMap
    order: deque[_RegionKey]


@dataclass(slots=True)
class RegionCacheState:
    """Instance-owned Markdown region cache with atomic snapshot swaps and bounded FIFO eviction."""

    _snapshot: _RegionSnapshot = field(default_factory=lambda: _RegionSnapshot(None, {}, deque()))

    @property
    def entries(self) -> _RegionCacheMap:
        return self._snapshot.entries

    @property
    def hydrated_engine_fp(self) -> Optional[str]:
        return self._snapshot.engine_fp

    def clear(self) -> None:
        self._snapshot = _RegionSnapshot(None, {}, deque())


_REGION_CACHE_VAR: Final[ContextVar[Optional[RegionCacheState]]] = ContextVar(
    "aw_markdown_region_cache",
    default=None,
)
_SCOPE_ENGINE_FP_VAR: Final[ContextVar[Optional[str]]] = ContextVar(
    "aw_markdown_region_scope_fp",
    default=None,
)


def _encode_region_disk_key(digest: str, kinds_key: tuple[str, ...]) -> str:
    return f"{digest}|{','.join(kinds_key)}"


def _decode_region_disk_key(raw_key: str) -> Optional[tuple[str, tuple[str, ...]]]:
    digest, sep, kinds_s = raw_key.partition("|")
    if not sep or not digest:
        return None
    kinds_key = tuple(k for k in kinds_s.split(",") if k) if kinds_s else ()
    return (digest, kinds_key)


def _load_disk_region_cache(
    ctx: TaskContext,
    target: _RegionCacheMap,
    order: deque[_RegionKey],
    engine_fp: str,
) -> None:
    try:
        vfs = ctx.vfs
    except AttributeError:
        return
    try:
        raw_txt = vfs.read_text(_MD_REGION_DISK_CACHE_URI)
    except (AttributeError, OSError, YscbError):
        return
    try:
        doc = json.loads(raw_txt)
    except ValueError:
        return
    if (
        not isinstance(doc, Mapping)
        or doc.get("schema_version") != _MD_REGION_DISK_CACHE_VERSION
        or doc.get("engine_fp") != engine_fp
    ):
        return
    raw_entries = doc.get("entries")
    if not isinstance(raw_entries, Mapping):
        return
    for raw_k, raw_v in raw_entries.items():
        if not isinstance(raw_k, str) or not isinstance(raw_v, list) or len(raw_v) != 2:
            continue
        ckey = _decode_region_disk_key(raw_k)
        c_hash, raw_regs = raw_v[0], raw_v[1]
        if ckey is None or not isinstance(c_hash, str) or not isinstance(raw_regs, list):
            continue
        if ckey in target:
            continue
        regs: list[SyntaxRegion] = []
        ok = True
        for item in raw_regs:
            if not isinstance(item, list) or len(item) != 4:
                ok = False
                break
            kind, sp_raw, attrs, pidx = item
            if (
                not isinstance(kind, str)
                or not isinstance(sp_raw, list)
                or len(sp_raw) != 6
                or not all(isinstance(n, int) and not isinstance(n, bool) for n in sp_raw)
                or not isinstance(attrs, dict)
                or (pidx is not None and (not isinstance(pidx, int) or isinstance(pidx, bool)))
            ):
                ok = False
                break
            regs.append(
                SyntaxRegion(
                    kind=kind,
                    span=Span(sp_raw[0], sp_raw[1], sp_raw[2], sp_raw[3], sp_raw[4], sp_raw[5]),
                    attributes=attrs,
                    parent_index=pidx,
                )
            )
        if ok:
            bounded_fifo_put(target, order, ckey, (c_hash, tuple(regs)), _REGION_CACHE_MAX_ENTRIES)


def _save_disk_region_cache(ctx: TaskContext, source: _RegionCacheMap, engine_fp: str) -> None:
    snap_copy = source.copy()
    items = list(snap_copy.items())[-_REGION_CACHE_MAX_ENTRIES:]
    entries: dict[str, object] = {}
    for ckey, (c_hash, regs) in items:
        entries[_encode_region_disk_key(ckey[0], ckey[1])] = [
            c_hash,
            [
                [
                    r.kind,
                    [
                        r.span.start_byte,
                        r.span.end_byte,
                        r.span.start_line,
                        r.span.start_col,
                        r.span.end_line,
                        r.span.end_col,
                    ],
                    dict(r.attributes),
                    r.parent_index,
                ]
                for r in regs
            ],
        ]
    try:
        ctx.vfs.write_text(
            _MD_REGION_DISK_CACHE_URI,
            json.dumps(
                {
                    "schema_version": _MD_REGION_DISK_CACHE_VERSION,
                    "engine_fp": engine_fp,
                    "entries": entries,
                },
                separators=(",", ":"),
                ensure_ascii=False,
            ),
        )
    except (AttributeError, OSError, YscbError):
        pass


@contextmanager
def begin_region_cache_scope(
    backing: Optional[RegionCacheState | _RegionCacheMap] = None,
) -> Iterator[_RegionCacheMap]:
    """Open a per-invocation (or caller-backed bounded) Markdown region cache keyed by (sha256(content), kinds).

    Nested scopes reuse the active cache state so multi-step checks (e.g. `run_plan_check`)
    deduplicate identical Markdown documents and templates across all steps without leaking
    state across invocations.
    """
    existing = _REGION_CACHE_VAR.get()
    if existing is not None:
        yield existing.entries
        return
    if isinstance(backing, RegionCacheState):
        state = backing
    elif backing is not None:
        state = RegionCacheState(_snapshot=_RegionSnapshot(None, backing, deque(backing.keys())))
    else:
        state = RegionCacheState()
    token = _REGION_CACHE_VAR.set(state)
    fp_token = _SCOPE_ENGINE_FP_VAR.set(None)
    try:
        yield state.entries
    finally:
        _SCOPE_ENGINE_FP_VAR.reset(fp_token)
        _REGION_CACHE_VAR.reset(token)


@dataclass(frozen=True, slots=True)
class MarkdownRegionItem:
    """Logical path + inline UTF-8 content pair submitted to AST L0 Markdown analysis."""

    path: str
    content: str


def query_markdown_regions_chunked(
    ctx: TaskContext,
    items: Sequence[MarkdownRegionItem],
    *,
    kinds: tuple[str, ...] = (),
) -> dict[str, FileRegionsResult]:
    """Batch-query AST built-in Markdown regions while honoring AstConfig.max_batch_size."""
    if not items:
        return {}
    scoped_state = _REGION_CACHE_VAR.get()
    out: dict[str, FileRegionsResult] = {}
    if scoped_state is None:
        engine_fp = _compute_ast_engine_fp(ctx)
        cache: _RegionCacheMap = {}
        order: deque[_RegionKey] = deque()
        _load_disk_region_cache(ctx, cache, order, engine_fp)
    else:
        cached_fp = _SCOPE_ENGINE_FP_VAR.get()
        if cached_fp is None:
            engine_fp = _compute_ast_engine_fp(ctx)
            _SCOPE_ENGINE_FP_VAR.set(engine_fp)
        else:
            engine_fp = cached_fp
        snap = scoped_state._snapshot
        if snap.engine_fp != engine_fp:
            fresh_entries: _RegionCacheMap = {}
            fresh_order: deque[_RegionKey] = deque()
            if snap.engine_fp is None and snap.entries:
                for k_ex, v_ex in snap.entries.copy().items():
                    bounded_fifo_put(fresh_entries, fresh_order, k_ex, v_ex, _REGION_CACHE_MAX_ENTRIES)
            _load_disk_region_cache(ctx, fresh_entries, fresh_order, engine_fp)
            snap = _RegionSnapshot(engine_fp, fresh_entries, fresh_order)
            scoped_state._snapshot = snap
        cache = snap.entries
        order = snap.order

    kinds_key = tuple(kinds)
    pending_by_key: dict[tuple[str, tuple[str, ...]], list[MarkdownRegionItem]] = {}
    for it in items:
        digest = hashlib.sha256(it.content.encode("utf-8")).hexdigest()
        ckey = (digest, kinds_key)
        hit = cache.get(ckey)
        if hit is not None:
            c_hash, c_regs = hit
            out[it.path] = FileRegionsResult(
                target=it.path,
                language="markdown",
                content_hash=c_hash,
                regions=c_regs,
            )
        else:
            pending_by_key.setdefault(ckey, []).append(it)

    if pending_by_key:
        unique_pairs = list(pending_by_key.items())
        for start in range(0, len(unique_pairs), MAX_AST_REGION_BATCH):
            chunk_pairs = unique_pairs[start : start + MAX_AST_REGION_BATCH]
            rep_by_path: dict[str, tuple[tuple[str, tuple[str, ...]], list[MarkdownRegionItem]]] = {}
            parse_items: list[FileParseItem] = []
            for ckey, group in chunk_pairs:
                rep = group[0]
                rep_by_path[rep.path] = (ckey, group)
                parse_items.append(
                    FileParseItem(
                        target=rep.path,
                        language="markdown",
                        inline_content=rep.content,
                    )
                )
            req = QueryRegionsInput(items=tuple(parse_items), kinds=kinds)
            outcome = ctx.call(AST_QUERY_REGIONS_REF, req)
            if not outcome.ok or outcome.value is None:
                msg = outcome.error.message if outcome.error is not None else "ast.query_regions failed"
                raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Markdown region extraction failed: {msg}")
            for res in outcome.value.results:
                mapped = rep_by_path.get(res.target)
                if mapped is None:
                    out[res.target] = res
                    continue
                ckey, group = mapped
                bounded_fifo_put(cache, order, ckey, (res.content_hash, res.regions), _REGION_CACHE_MAX_ENTRIES)
                for member in group:
                    out[member.path] = FileRegionsResult(
                        target=member.path,
                        language=res.language,
                        content_hash=res.content_hash,
                        regions=res.regions,
                    )
        _save_disk_region_cache(ctx, cache, engine_fp)
    return out


def extract_html_comment_byte_spans(
    raw_bytes: bytes,
    regions: Sequence[SyntaxRegion],
) -> tuple[tuple[int, int], ...]:
    """Identify exact byte spans of HTML comments (`<!-- ... -->`) from html_block/html_tag regions."""
    spans: list[tuple[int, int]] = []
    for reg in regions:
        if reg.kind not in ("html_block", "html_tag"):
            continue
        start = reg.span.start_byte
        end = reg.span.end_byte
        if start < 0 or end > len(raw_bytes) or end <= start:
            continue
        chunk = raw_bytes[start:end]
        pos = 0
        while True:
            open_idx = chunk.find(b"<!--", pos)
            if open_idx < 0:
                break
            close_idx = chunk.find(b"-->", open_idx + 4)
            if close_idx < 0:
                spans.append((start + open_idx, end))
                break
            spans.append((start + open_idx, start + close_idx + 3))
            pos = close_idx + 3
    spans.sort()
    return tuple(spans)


def byte_offset_in_spans(offset: int, spans: Sequence[tuple[int, int]]) -> bool:
    """Return True if byte offset lies strictly inside any [start, end) span."""
    for start, end in spans:
        if offset < start:
            return False
        if start <= offset < end:
            return True
    return False
