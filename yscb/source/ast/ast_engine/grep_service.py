"""Lock-free space-aware multi-literal text search (`yscb ast grep`)."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
import time
from typing import Final, Optional, TypeVar

from core.surface.sdk import ErrorCode, SemanticUri, TaskContext, YscbError

from ._prof import prof_scope

from .models import GrepFileHit, GrepInput, GrepOutput, GrepPatternResult

_MAX_GREP_FILE_BYTES: Final[int] = 1_048_576
_MAX_GREP_LINES_PER_FILE: Final[int] = 8
_GREP_CHAR_BUDGET: Final[int] = 4_000
_RACY_CLEAN_WINDOW_NS: Final[int] = 2_000_000_000
_GREP_CACHE_MAX_FILES: Final[int] = 4_096
_GREP_CACHE_MAX_BYTES: Final[int] = 32 * 1024 * 1024
_GREP_URI_CACHE_MAX_ENTRIES: Final[int] = 8_192
_GREP_DIR_URI_CACHE_MAX_ENTRIES: Final[int] = 1_024

_TK = TypeVar("_TK")
_TV = TypeVar("_TV")


def _fifo_put(store: dict[_TK, _TV], order: deque[_TK], key: _TK, value: _TV, max_entries: int) -> None:
    """Insert into a bounded FIFO dict using atomic dict/deque ops without locks."""
    is_new = key not in store
    store[key] = value
    if is_new:
        order.append(key)
    while len(store) > max_entries:
        try:
            old_k = order.popleft()
        except IndexError:
            break
        if old_k != key:
            store.pop(old_k, None)
    max_order = max_entries * 2
    while len(order) > max_order:
        try:
            order.popleft()
        except IndexError:
            break


@dataclass(frozen=True, slots=True)
class _CachedFileBlob:
    """Metadata-validated cached bytes for one physical file (`raw_bytes=None` denotes binary)."""

    file_uri: SemanticUri
    size_bytes: int
    mtime_ns: int
    raw_bytes: Optional[bytes]


class _GrepCacheState:
    """Per-ScopedVfs-generation lock-free bounded cache for grep URIs and file bytes."""

    __slots__ = (
        "vfs_ref",
        "root_uri_cache",
        "root_uri_order",
        "dir_uri_cache",
        "dir_uri_order",
        "uri_cache",
        "uri_order",
        "blobs",
        "_blob_order",
        "_approx_bytes",
        "_max_files",
        "_max_bytes",
    )

    def __init__(
        self,
        vfs_ref: object,
        *,
        max_files: int = _GREP_CACHE_MAX_FILES,
        max_bytes: int = _GREP_CACHE_MAX_BYTES,
    ) -> None:
        self.vfs_ref = vfs_ref
        self.root_uri_cache: dict[str, Optional[SemanticUri]] = {}
        self.root_uri_order: deque[str] = deque()
        self.dir_uri_cache: dict[str, Optional[SemanticUri]] = {}
        self.dir_uri_order: deque[str] = deque()
        self.uri_cache: dict[tuple[str, str, str], tuple[SemanticUri, bool]] = {}
        self.uri_order: deque[tuple[str, str, str]] = deque()
        self.blobs: dict[str, _CachedFileBlob] = {}
        self._blob_order: deque[str] = deque()
        self._approx_bytes: int = 0
        self._max_files = max(1, max_files)
        self._max_bytes = max(1, max_bytes)

    def put_uri(self, key: tuple[str, str, str], val: tuple[SemanticUri, bool]) -> None:
        _fifo_put(self.uri_cache, self.uri_order, key, val, _GREP_URI_CACHE_MAX_ENTRIES)

    def put_root_uri(self, key: str, val: Optional[SemanticUri]) -> None:
        _fifo_put(self.root_uri_cache, self.root_uri_order, key, val, _GREP_DIR_URI_CACHE_MAX_ENTRIES)

    def put_dir_uri(self, key: str, val: Optional[SemanticUri]) -> None:
        _fifo_put(self.dir_uri_cache, self.dir_uri_order, key, val, _GREP_DIR_URI_CACHE_MAX_ENTRIES)

    def evict_blob(self, key: str) -> None:
        removed = self.blobs.pop(key, None)
        if removed is not None and removed.raw_bytes is not None:
            self._approx_bytes = max(0, self._approx_bytes - len(removed.raw_bytes))

    def _recover_blob_order_and_bytes(self, keep_key: str) -> bool:
        blobs_snapshot = self.blobs.copy()
        self._approx_bytes = sum(
            len(b.raw_bytes)
            for b in blobs_snapshot.values()
            if b.raw_bytes is not None
        )
        if len(self.blobs) > self._max_files or self._approx_bytes > self._max_bytes:
            for stale_k in blobs_snapshot:
                if stale_k == keep_key:
                    continue
                self.evict_blob(stale_k)
                if len(self.blobs) <= self._max_files and self._approx_bytes <= self._max_bytes:
                    break
        existing_order = set(self._blob_order.copy())
        for live_k in self.blobs.copy():
            if live_k != keep_key and live_k not in existing_order:
                self._blob_order.append(live_k)
        return keep_key in self.blobs and keep_key not in existing_order

    def put_blob(self, key: str, blob: _CachedFileBlob) -> None:
        blob_size = len(blob.raw_bytes) if blob.raw_bytes is not None else 0
        if blob_size > self._max_bytes:
            self.evict_blob(key)
            return
        prev = self.blobs.get(key)
        self.blobs[key] = blob
        if prev is None:
            self._blob_order.append(key)
            self._approx_bytes += blob_size
        else:
            prev_size = len(prev.raw_bytes) if prev.raw_bytes is not None else 0
            self._approx_bytes = max(0, self._approx_bytes + blob_size - prev_size)
        requeue_key = False
        while len(self.blobs) > self._max_files or self._approx_bytes > self._max_bytes:
            try:
                old_k = self._blob_order.popleft()
            except IndexError:
                if self._recover_blob_order_and_bytes(key):
                    requeue_key = True
                break
            if old_k == key:
                requeue_key = True
                continue
            self.evict_blob(old_k)
        if requeue_key and key in self.blobs:
            self._blob_order.append(key)
        max_order = self._max_files * 2
        while len(self._blob_order) > max_order:
            try:
                self._blob_order.popleft()
            except IndexError:
                break


class GrepCache:
    """Instance-owned lock-free grep cache bound by strong `ScopedVfs` identity."""

    __slots__ = ("_max_files", "_max_bytes", "_state")

    def __init__(
        self,
        *,
        max_files: int = _GREP_CACHE_MAX_FILES,
        max_bytes: int = _GREP_CACHE_MAX_BYTES,
    ) -> None:
        self._max_files = max_files
        self._max_bytes = max_bytes
        self._state: Optional[_GrepCacheState] = None

    def state_for_vfs(self, vfs_ref: object) -> _GrepCacheState:
        """Return cache state bound to `vfs_ref`, atomically resetting on VFS generation change."""
        st = self._state
        if st is not None and st.vfs_ref is vfs_ref:
            return st
        fresh = _GrepCacheState(vfs_ref, max_files=self._max_files, max_bytes=self._max_bytes)
        self._state = fresh
        return fresh

    def clear(self) -> None:
        """Drop all cached URIs and file blobs."""
        self._state = None


def _parse_csv_tokens(raw_items: Sequence[str], *, strip_dot: bool = False) -> tuple[str, ...]:
    out: list[str] = []
    for item in raw_items:
        for part in item.split(","):
            norm = part.strip().replace("\\", "/")
            while norm.startswith("./"):
                norm = norm[2:]
            norm = norm.lstrip("/").lower()
            if strip_dot:
                norm = norm.lstrip(".")
            if norm and norm not in out:
                out.append(norm)
    return tuple(out)


def _matches_file_filters(rel_path: str, file_filters: Sequence[str]) -> bool:
    if not file_filters:
        return True
    low = rel_path.lower()
    return any(low == flt or flt in low for flt in file_filters)


def _matches_ftypes(rel_path: str, ftypes: Sequence[str]) -> bool:
    if not ftypes:
        return True
    low = rel_path.lower()
    return any(low.endswith(f".{ext}") for ext in ftypes)


def _has_special_splitlines_eol(raw_bytes: bytes) -> bool:
    return (
        (b"\r" in raw_bytes and raw_bytes.count(b"\r") != raw_bytes.count(b"\r\n"))
        or b"\x0b" in raw_bytes
        or b"\x0c" in raw_bytes
        or b"\x1c" in raw_bytes
        or b"\x1d" in raw_bytes
        or b"\x1e" in raw_bytes
        or b"\xc2\x85" in raw_bytes
        or b"\xe2\x80\xa8" in raw_bytes
        or b"\xe2\x80\xa9" in raw_bytes
    )


def _scan_bytes_literal_hits(
    raw_bytes: bytes,
    b_ndl: bytes,
) -> tuple[int, tuple[int, ...], str]:
    pos = raw_bytes.find(b_ndl)
    if pos < 0:
        return (0, (), "")
    ndl_len = len(b_ndl)
    line_no = 1
    last_pos = 0
    last_recorded_line = 0
    count = 0
    line_nos: list[int] = []
    sample = ""
    while pos >= 0:
        line_no += raw_bytes.count(b"\n", last_pos, pos)
        last_pos = pos
        count += 1
        if line_no != last_recorded_line:
            last_recorded_line = line_no
            if len(line_nos) < _MAX_GREP_LINES_PER_FILE:
                line_nos.append(line_no)
            if not sample:
                ls = raw_bytes.rfind(b"\n", 0, pos) + 1
                le = raw_bytes.find(b"\n", pos)
                if le < 0:
                    le = len(raw_bytes)
                if le > ls and raw_bytes[le - 1] == 13:
                    le -= 1
                line_txt = raw_bytes[ls:le].decode("utf-8", errors="replace")
                sample = " ".join(line_txt.strip().split())[:100]
        pos = raw_bytes.find(b_ndl, pos + ndl_len)
    return (count, tuple(line_nos), sample)


def _can_use_bytes_fast_path(patterns: Sequence[str], ignore_case: bool) -> Optional[tuple[tuple[str, bytes], ...]]:
    if ignore_case:
        return None
    pairs: list[tuple[str, bytes]] = []
    for pat in patterns:
        if "\ufffd" in pat or pat.splitlines() != [pat]:
            return None
        try:
            b_pat = pat.encode("utf-8")
        except UnicodeEncodeError:
            return None
        pairs.append((pat, b_pat))
    return tuple(pairs)


_GrepTarget = tuple[SemanticUri, str, str, int, int, bool]


def _resolve_cached_dir_uri(
    ctx: TaskContext,
    dir_key: str,
    uri_map: dict[str, Optional[SemanticUri]],
    cache_state: Optional[_GrepCacheState],
    *,
    is_root: bool,
) -> Optional[SemanticUri]:
    if dir_key in uri_map:
        return uri_map[dir_key]
    try:
        resolved = ctx.resolve_uri(dir_key)
    except (YscbError, ValueError):
        resolved = None
    if cache_state is not None:
        if is_root:
            cache_state.put_root_uri(dir_key, resolved)
        else:
            cache_state.put_dir_uri(dir_key, resolved)
    else:
        uri_map[dir_key] = resolved
    return resolved


def _resolve_entry_uri(
    ctx: TaskContext,
    sp_id: str,
    raw_rel: str,
    rel: str,
    abs_str: str,
    norm_abs: str,
    cache_state: Optional[_GrepCacheState],
    root_uri_cache: dict[str, Optional[SemanticUri]],
    dir_uri_cache: dict[str, Optional[SemanticUri]],
) -> tuple[SemanticUri, bool]:
    suffix = "/" + rel
    if len(norm_abs) > len(suffix) and norm_abs.endswith(suffix):
        root_dir = norm_abs[: -len(suffix)]
        root_uri = _resolve_cached_dir_uri(ctx, root_dir, root_uri_cache, cache_state, is_root=True)
        if root_uri is not None:
            try:
                return (root_uri.join(rel), True)
            except ValueError:
                pass
    sep_idx = norm_abs.rfind("/")
    parent_dir = norm_abs[:sep_idx] if sep_idx > 0 else ""
    fname = norm_abs[sep_idx + 1 :] if sep_idx >= 0 else ""
    if parent_dir and fname:
        dir_uri = _resolve_cached_dir_uri(ctx, parent_dir, dir_uri_cache, cache_state, is_root=False)
        if dir_uri is not None:
            try:
                return (dir_uri.join(fname), False)
            except ValueError:
                pass
    try:
        return (ctx.resolve_uri(abs_str), False)
    except YscbError:
        pass
    try:
        return (ctx.spaces.resolve_uri(sp_id, raw_rel), False)
    except YscbError:
        return (SemanticUri.parse(f"project://{rel}"), False)


def _list_grep_space_entries(
    ctx: TaskContext, target_spaces: Sequence[str]
) -> list[tuple[str, Sequence[object]]]:
    """List files for target spaces in one batch RPC, falling back per space on missing/denied."""
    if not target_spaces:
        return []
    if len(target_spaces) >= 2:
        ctx.cancel_token.raise_if_cancelled()
        try:
            batched = ctx.spaces.list_files_many(target_spaces, include_hashes=False)
            return list(zip(target_spaces, batched))
        except YscbError as exc:
            if exc.detail.code not in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                raise
    pairs: list[tuple[str, Sequence[object]]] = []
    for sp_id in target_spaces:
        ctx.cancel_token.raise_if_cancelled()
        try:
            pairs.append((sp_id, ctx.spaces.list_files(sp_id, include_hashes=False)))
        except YscbError as exc:
            if exc.detail.code in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                continue
            raise
    return pairs


def _collect_grep_targets(
    ctx: TaskContext,
    target_spaces: Sequence[str],
    file_filters: Sequence[str],
    ftypes: Sequence[str],
    cache_state: Optional[_GrepCacheState],
) -> dict[tuple[str, str], _GrepTarget]:
    uri_by_key: dict[tuple[str, str], _GrepTarget] = {}
    seen_abs: set[str] = set()
    root_uri_cache: dict[str, Optional[SemanticUri]] = (
        cache_state.root_uri_cache if cache_state is not None else {}
    )
    dir_uri_cache: dict[str, Optional[SemanticUri]] = (
        cache_state.dir_uri_cache if cache_state is not None else {}
    )
    uri_cache = cache_state.uri_cache if cache_state is not None else None
    for sp_id, entries in _list_grep_space_entries(ctx, target_spaces):
        ctx.cancel_token.raise_if_cancelled()
        for entry in entries:
            size_bytes = entry.size_bytes
            if size_bytes <= 0 or size_bytes > _MAX_GREP_FILE_BYTES:
                continue
            raw_rel = str(entry.rel_path)
            rel = raw_rel.replace("\\", "/") if "\\" in raw_rel else raw_rel
            file_key = (sp_id, rel)
            if file_key in uri_by_key:
                continue
            if ftypes and not _matches_ftypes(rel, ftypes):
                continue
            if file_filters and not _matches_file_filters(rel, file_filters):
                continue
            abs_str = str(entry.abs_path)
            norm_abs = abs_str.replace("\\", "/") if "\\" in abs_str else abs_str
            if norm_abs:
                if norm_abs in seen_abs:
                    continue
                seen_abs.add(norm_abs)
            try:
                raw_mtime = entry.mtime_ns
            except AttributeError:
                raw_mtime = 0
            mtime_ns = raw_mtime if type(raw_mtime) is int and raw_mtime > 0 else 0
            uri_cache_key = (sp_id, rel, abs_str)
            cached_uri = uri_cache.get(uri_cache_key) if uri_cache is not None else None
            if cached_uri is not None:
                uri_by_key[file_key] = (
                    cached_uri[0],
                    abs_str,
                    norm_abs,
                    size_bytes,
                    mtime_ns,
                    cached_uri[1],
                )
                continue
            resolved_uri, from_root_prefix = _resolve_entry_uri(
                ctx,
                sp_id,
                raw_rel,
                rel,
                abs_str,
                norm_abs,
                cache_state,
                root_uri_cache,
                dir_uri_cache,
            )
            if cache_state is not None:
                cache_state.put_uri(uri_cache_key, (resolved_uri, from_root_prefix))
            uri_by_key[file_key] = (resolved_uri, abs_str, norm_abs, size_bytes, mtime_ns, from_root_prefix)
    return uri_by_key


def _read_file_bytes_cached(
    ctx: TaskContext,
    sp_id: str,
    rel: str,
    target: _GrepTarget,
    cache_state: Optional[_GrepCacheState],
    blobs: Optional[dict[str, _CachedFileBlob]],
    racy_cutoff_ns: int,
) -> Optional[bytes]:
    file_uri, abs_str, norm_abs, entry_size, mtime_ns, from_root_prefix = target
    cache_eligible = (
        cache_state is not None
        and bool(norm_abs)
        and mtime_ns > 0
        and mtime_ns <= racy_cutoff_ns
    )
    if cache_eligible and blobs is not None:
        cached_blob = blobs.get(norm_abs)
        if (
            cached_blob is not None
            and cached_blob.size_bytes == entry_size
            and cached_blob.mtime_ns == mtime_ns
            and (cached_blob.file_uri is file_uri or cached_blob.file_uri == file_uri)
        ):
            return cached_blob.raw_bytes
    eff_uri = file_uri
    try:
        raw_bytes = ctx.vfs.read_bytes(file_uri)
    except YscbError as exc:
        if not (from_root_prefix and exc.detail.code == ErrorCode.ACCESS_DENIED):
            if cache_state is not None and norm_abs:
                cache_state.evict_blob(norm_abs)
            return None
        try:
            eff_uri = ctx.resolve_uri(abs_str)
            raw_bytes = ctx.vfs.read_bytes(eff_uri)
        except YscbError:
            if cache_state is not None and norm_abs:
                cache_state.evict_blob(norm_abs)
            return None
        if cache_state is not None:
            cache_state.put_uri((sp_id, rel, abs_str), (eff_uri, False))
    is_binary = raw_bytes.find(b"\x00", 0, 4096) != -1
    if cache_state is not None and norm_abs:
        if cache_eligible and len(raw_bytes) == entry_size:
            cache_state.put_blob(
                norm_abs,
                _CachedFileBlob(
                    file_uri=eff_uri,
                    size_bytes=entry_size,
                    mtime_ns=mtime_ns,
                    raw_bytes=None if is_binary else raw_bytes,
                ),
            )
        else:
            cache_state.evict_blob(norm_abs)
    return None if is_binary else raw_bytes


def _scan_text_lines(
    orig_lines: Sequence[str],
    cmp_lines: Sequence[str],
    hit_needles: Sequence[tuple[str, str]],
    display_path: str,
    per_pat_matches: dict[str, int],
    raw_hits: dict[str, list[GrepFileHit]],
) -> None:
    for pat, ndl in hit_needles:
        line_nos: list[int] = []
        sample = ""
        count = 0
        for idx, cmp_ln in enumerate(cmp_lines, start=1):
            c = cmp_ln.count(ndl)
            if c <= 0:
                continue
            count += c
            if len(line_nos) < _MAX_GREP_LINES_PER_FILE:
                line_nos.append(idx)
            if not sample and idx <= len(orig_lines):
                sample = " ".join(orig_lines[idx - 1].strip().split())[:100]
        if count > 0:
            per_pat_matches[pat] += count
            raw_hits[pat].append(
                GrepFileHit(
                    file_path=display_path,
                    match_count=count,
                    lines=tuple(line_nos),
                    sample=sample,
                )
            )


def _scan_file_patterns(
    raw_bytes: bytes,
    sp_id: str,
    rel: str,
    rel_counts: dict[str, int],
    single_byte_pair: Optional[tuple[str, bytes]],
    byte_needle_pairs: Optional[tuple[tuple[str, bytes], ...]],
    needle_pairs: tuple[tuple[str, str], ...],
    ignore_case: bool,
    per_pat_matches: dict[str, int],
    raw_hits: dict[str, list[GrepFileHit]],
) -> None:
    if single_byte_pair is not None:
        pat_s, b_ndl_s = single_byte_pair
        if b_ndl_s not in raw_bytes:
            return
        display_path = rel if rel_counts[rel] == 1 else f"{sp_id}:{rel}"
        if not _has_special_splitlines_eol(raw_bytes):
            count, line_nos, sample = _scan_bytes_literal_hits(raw_bytes, b_ndl_s)
            if count > 0:
                per_pat_matches[pat_s] += count
                raw_hits[pat_s].append(
                    GrepFileHit(file_path=display_path, match_count=count, lines=line_nos, sample=sample)
                )
            return
        orig_lines = raw_bytes.decode("utf-8", errors="replace").splitlines()
        _scan_text_lines(orig_lines, orig_lines, ((pat_s, pat_s),), display_path, per_pat_matches, raw_hits)
        return
    if byte_needle_pairs is not None:
        hit_bytes: Optional[list[tuple[str, bytes]]] = None
        for pair in byte_needle_pairs:
            if pair[1] not in raw_bytes:
                continue
            if hit_bytes is None:
                hit_bytes = [pair]
            else:
                hit_bytes.append(pair)
        if hit_bytes is None:
            return
        display_path = rel if rel_counts[rel] == 1 else f"{sp_id}:{rel}"
        if not _has_special_splitlines_eol(raw_bytes):
            for pat, b_ndl in hit_bytes:
                count, line_nos, sample = _scan_bytes_literal_hits(raw_bytes, b_ndl)
                if count > 0:
                    per_pat_matches[pat] += count
                    raw_hits[pat].append(
                        GrepFileHit(file_path=display_path, match_count=count, lines=line_nos, sample=sample)
                    )
            return
        orig_lines = raw_bytes.decode("utf-8", errors="replace").splitlines()
        hit_needles = [(pat, pat) for pat, _ in hit_bytes]
        _scan_text_lines(orig_lines, orig_lines, hit_needles, display_path, per_pat_matches, raw_hits)
        return
    text = raw_bytes.decode("utf-8", errors="replace")
    haystack = text.lower() if ignore_case else text
    hit_needles = [(pat, ndl) for pat, ndl in needle_pairs if ndl in haystack]
    if not hit_needles:
        return
    display_path = rel if rel_counts[rel] == 1 else f"{sp_id}:{rel}"
    orig_lines = text.splitlines()
    cmp_lines = haystack.splitlines() if ignore_case else orig_lines
    _scan_text_lines(orig_lines, cmp_lines, hit_needles, display_path, per_pat_matches, raw_hits)


def _build_grep_results(
    patterns: Sequence[str],
    raw_hits: dict[str, list[GrepFileHit]],
    per_pat_matches: dict[str, int],
    limit: int,
) -> tuple[GrepPatternResult, ...]:
    per_pat_budget = max(1200, _GREP_CHAR_BUDGET // max(1, len(patterns)))
    results: list[GrepPatternResult] = []
    for pat in patterns:
        ordered = sorted(raw_hits[pat], key=lambda h: (-h.match_count, h.file_path))
        if limit > 0:
            kept = ordered[:limit]
        else:
            kept = []
            used = 0
            for h in ordered:
                est = len(h.file_path) + len(h.sample) + 32
                if kept and used + est > per_pat_budget:
                    break
                kept.append(h)
                used += est
        results.append(
            GrepPatternResult(
                pattern=pat,
                total_files=len(ordered),
                total_matches=per_pat_matches[pat],
                hits=tuple(kept),
                omitted_files=max(0, len(ordered) - len(kept)),
            )
        )
    return tuple(results)


def execute_space_grep(
    ctx: TaskContext,
    req: GrepInput,
    target_spaces: Sequence[str],
    space_warnings: Sequence[str],
    *,
    cache: Optional[GrepCache] = None,
) -> GrepOutput:
    """Scan all files across registered AST spaces for one or more exact literal patterns."""
    patterns: list[str] = []
    for raw_p in (*req.patterns, *req.grep):
        if raw_p and raw_p not in patterns:
            patterns.append(raw_p)
    if not patterns:
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            "At least one search pattern is required (e.g. 'yscb ast grep \"Foo\" \"Bar\"' or '-g \"Foo\"').",
        )
    if req.limit < 0:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"--limit must be >= 0 (got {req.limit}).")

    file_filters = _parse_csv_tokens(req.files)
    ftypes = _parse_csv_tokens(req.ftype, strip_dot=True)
    warnings: list[str] = list(space_warnings)

    scan_start_ns = time.time_ns()
    cache_state = cache.state_for_vfs(ctx.vfs) if cache is not None else None
    with prof_scope(ctx, "Ast/GrepCollectFiles"):
        uri_by_key = _collect_grep_targets(ctx, target_spaces, file_filters, ftypes, cache_state)

    if not uri_by_key and (file_filters or ftypes) and target_spaces:
        flt_desc = ", ".join((*req.files, *(f"*.{e}" for e in ftypes)))
        warnings.append(f"[WARNING] File filter(s) matched 0 files in registered spaces: {flt_desc}.")

    rel_counts: dict[str, int] = {}
    for _sp_id, rel in uri_by_key:
        rel_counts[rel] = rel_counts.get(rel, 0) + 1

    ignore_case = req.ignore_case
    byte_needle_pairs = _can_use_bytes_fast_path(patterns, ignore_case)
    single_byte_pair = byte_needle_pairs[0] if (byte_needle_pairs is not None and len(byte_needle_pairs) == 1) else None
    needle_pairs = tuple((pat, pat.lower() if ignore_case else pat) for pat in patterns)
    raw_hits: dict[str, list[GrepFileHit]] = {pat: [] for pat in patterns}
    per_pat_matches: dict[str, int] = {pat: 0 for pat in patterns}

    blobs = cache_state.blobs if cache_state is not None else None
    racy_cutoff_ns = scan_start_ns - _RACY_CLEAN_WINDOW_NS

    with prof_scope(ctx, "Ast/GrepScanFiles"):
        for (sp_id, rel), target in uri_by_key.items():
            ctx.cancel_token.raise_if_cancelled()
            raw_bytes = _read_file_bytes_cached(
                ctx, sp_id, rel, target, cache_state, blobs, racy_cutoff_ns
            )
            if raw_bytes is None:
                continue
            _scan_file_patterns(
                raw_bytes,
                sp_id,
                rel,
                rel_counts,
                single_byte_pair,
                byte_needle_pairs,
                needle_pairs,
                ignore_case,
                per_pat_matches,
                raw_hits,
            )

    results = _build_grep_results(patterns, raw_hits, per_pat_matches, req.limit)
    return GrepOutput(
        scanned_files=len(uri_by_key),
        results=results,
        warnings=tuple(warnings),
    )
