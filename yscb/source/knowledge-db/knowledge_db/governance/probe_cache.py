"""VFS and AST probe recording and strict cache revalidation for docs_check."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
import hashlib
import time
from typing import Final, Optional

from core.surface.sdk import ProgressEvent, ScopedVfs, SemanticUri, TaskContext, TaskOutcome, TaskRef, YscbError
from core.surface.sdk.advanced import NullProfiler, Profiler, VfsStat
from yscb.ast.sdk import QueryNodesInput
from yscb.knowledge_db.sdk import DocsCheckOutput

from .._prof import prof_scope
from .ast_adapter import _is_bytecode_junk_rel_path, _strip_leading_dot_slash

_RACY_CLEAN_WINDOW_NS: Final[int] = 2_000_000_000
_ADAPTIVE_SPARSE_HASH_THRESHOLD_BYTES: Final[int] = 262_144


@dataclass(frozen=True, slots=True)
class DocsCheckCacheEntry:
    """Bounded instance-level cache entry for KnowledgeDbModule.docs_check with full VFS probe snapshot."""

    ast_generation: int
    kdb_db_gen: int
    ast_total_symbols: int
    ast_total_edges: int
    space_ids: tuple[str, ...]
    space_merkles: tuple[tuple[str, str], ...]
    stat_probes: tuple[tuple[str, bool, bool, int, int], ...]
    racy_file_hashes: tuple[tuple[str, str], ...]
    dir_probes: tuple[tuple[str, bool, tuple[str, ...]], ...]
    read_md_probes: tuple[tuple[str, int, int, str], ...]
    cached_at_ns: int
    report: DocsCheckOutput


class _ProbeVfs:
    """Explicit read-only VFS wrapper recording every stat/exists/read/iter_entries touch during docs_check."""

    __slots__ = ("_inner", "stat_uris", "dir_entries", "md_reads", "vfs_read_ok")

    def __init__(self, inner: ScopedVfs) -> None:
        self._inner = inner
        self.stat_uris: set[str] = set()
        self.dir_entries: dict[tuple[str, bool], tuple[str, ...]] = {}
        self.md_reads: dict[str, tuple[int, int, str]] = {}
        self.vfs_read_ok: bool = True

    def exists(self, uri: SemanticUri | str) -> bool:
        key = str(uri)
        self.stat_uris.add(key)
        return self._inner.exists(uri)

    def stat(self, uri: SemanticUri | str) -> VfsStat:
        key = str(uri)
        self.stat_uris.add(key)
        return self._inner.stat(uri)

    def read_bytes(self, uri: SemanticUri | str) -> bytes:
        key = str(uri)
        self.stat_uris.add(key)
        try:
            raw = self._inner.read_bytes(uri)
            st = self._inner.stat(uri)
        except (OSError, ValueError, YscbError):
            self.vfs_read_ok = False
            raise
        if not st.exists or st.is_dir:
            self.vfs_read_ok = False
        else:
            self.md_reads[key] = (
                int(st.mtime_ns),
                int(st.size_bytes),
                hashlib.blake2b(raw, digest_size=16).hexdigest(),
            )
        return raw

    def iter_entries(self, uri: SemanticUri | str, *, recursive: bool = False) -> Iterator[SemanticUri]:
        key = str(uri)
        self.stat_uris.add(key)
        try:
            items = tuple(self._inner.iter_entries(uri, recursive=recursive))
        except (OSError, ValueError, YscbError):
            self.vfs_read_ok = False
            raise
        self.dir_entries[(key, bool(recursive))] = tuple(
            str(it) for it in items if not _is_bytecode_junk_rel_path(it.rel_path)
        )
        return iter(items)


class _ProbeTaskContext:
    """Explicit TaskContext wrapper recording AST RPC health and queried source files during docs_check."""

    __slots__ = ("_inner", "vfs", "rpc_ok", "ast_source_files")

    def __init__(self, inner: TaskContext) -> None:
        self._inner = inner
        self.vfs = _ProbeVfs(inner.vfs)
        self.rpc_ok: bool = True
        self.ast_source_files: set[str] = set()

    def report_progress(self, progress: ProgressEvent) -> None:
        self._inner.report_progress(progress)

    @property
    def profiler(self) -> Profiler:
        try:
            prof = self._inner.profiler
        except AttributeError:
            return NullProfiler()
        return prof if prof is not None else NullProfiler()

    def call(self, ref: TaskRef[object, object], payload: object) -> TaskOutcome[object]:
        if isinstance(payload, QueryNodesInput):
            for fp in payload.files:
                norm_fp = _strip_leading_dot_slash(fp)
                if norm_fp:
                    self.ast_source_files.add(norm_fp)
        res = self._inner.call(ref, payload)
        if not res.ok or res.value is None:
            self.rpc_ok = False
        return res


def revalidate_docs_check_cache_entry(
    vfs: ScopedVfs,
    entry: DocsCheckCacheEntry,
    *,
    ast_gen: int,
    kdb_db_gen: int,
    ast_sync_ok: bool,
    ast_relink_mode: str,
    ast_total_symbols: int,
    ast_total_edges: int,
    space_ids: tuple[str, ...],
    space_merkles: tuple[tuple[str, str], ...],
) -> bool:
    """Verify generations, AST totals, space merkles, and all recorded VFS probes for a cached DocsCheckOutput."""
    if not ast_sync_ok or ast_relink_mode != "noop" or ast_gen <= 0 or kdb_db_gen <= 0:
        return False
    if (
        ast_gen != entry.ast_generation
        or kdb_db_gen != entry.kdb_db_gen
        or ast_total_symbols != entry.ast_total_symbols
        or ast_total_edges != entry.ast_total_edges
        or space_ids != entry.space_ids
        or space_merkles != entry.space_merkles
    ):
        return False
    racy_map = dict(entry.racy_file_hashes)
    try:
        for uri, exp_exists, exp_is_dir, exp_mtime, exp_size in entry.stat_probes:
            st = vfs.stat(uri)
            if not st.exists:
                if exp_exists:
                    return False
                continue
            if not exp_exists or bool(st.is_dir) != exp_is_dir:
                return False
            if not exp_is_dir:
                if int(st.mtime_ns) != exp_mtime or int(st.size_bytes) != exp_size:
                    return False
                if abs(entry.cached_at_ns - int(st.mtime_ns)) < _RACY_CLEAN_WINDOW_NS:
                    exp_h = racy_map.get(uri)
                    if exp_h is None:
                        return False
                    cur_h = hashlib.blake2b(vfs.read_bytes(uri), digest_size=16).hexdigest()
                    if cur_h != exp_h:
                        return False
        for uri, recursive, exp_items in entry.dir_probes:
            cur_items = tuple(
                str(it)
                for it in vfs.iter_entries(uri, recursive=recursive)
                if not _is_bytecode_junk_rel_path(it.rel_path)
            )
            if cur_items != exp_items:
                return False
        for uri, exp_mtime, exp_size, exp_hash in entry.read_md_probes:
            st = vfs.stat(uri)
            if not st.exists or st.is_dir:
                return False
            if int(st.mtime_ns) != exp_mtime or int(st.size_bytes) != exp_size:
                return False
            if abs(entry.cached_at_ns - int(st.mtime_ns)) < _RACY_CLEAN_WINDOW_NS:
                cur_h = hashlib.blake2b(vfs.read_bytes(uri), digest_size=16).hexdigest()
                if cur_h != exp_hash:
                    return False
    except (OSError, ValueError, YscbError):
        return False
    return True


def build_docs_check_cache_entry(
    ctx: TaskContext,
    probe_ctx: _ProbeTaskContext,
    report: DocsCheckOutput,
    ast_touched_files: set[str],
    *,
    kdb_db_gen: int,
    ast_sync_ok: bool,
    ast_total_symbols: int,
    ast_total_edges: int,
    space_ids: tuple[str, ...],
    space_merkles: tuple[tuple[str, str], ...],
    covered_space_files: Optional[Mapping[str, tuple[int, int]]] = None,
) -> Optional[DocsCheckCacheEntry]:
    """Snapshot recorded VFS/AST probes into an immutable DocsCheckCacheEntry when eligible."""
    if (
        not ast_sync_ok
        or not probe_ctx.rpc_ok
        or not probe_ctx.vfs.vfs_read_ok
        or report.ast_generation <= 0
        or kdb_db_gen <= 0
    ):
        return None

    with prof_scope(ctx, "Kdb/DocsCheckBuildProbes"):
        all_stat_uris: set[str] = set(probe_ctx.vfs.stat_uris)
        for fp in ast_touched_files | probe_ctx.ast_source_files:
            if fp:
                all_stat_uris.add(f"project://{fp}")

        now_ns = time.time_ns()
        stat_probes: list[tuple[str, bool, bool, int, int]] = []
        racy_hashes: list[tuple[str, str]] = []
        md_read_uris = probe_ctx.vfs.md_reads
        try:
            for uri in sorted(all_stat_uris):
                if uri in md_read_uris:
                    continue
                st = ctx.vfs.stat(uri)
                if not st.exists:
                    stat_probes.append((uri, False, False, 0, 0))
                elif st.is_dir:
                    stat_probes.append((uri, True, True, 0, 0))
                else:
                    m_ns = int(st.mtime_ns)
                    sz = int(st.size_bytes)
                    is_racy = abs(now_ns - m_ns) < _RACY_CLEAN_WINDOW_NS
                    if (
                        not is_racy
                        and sz <= _ADAPTIVE_SPARSE_HASH_THRESHOLD_BYTES
                        and covered_space_files is not None
                        and covered_space_files.get(uri) == (m_ns, sz)
                    ):
                        continue
                    stat_probes.append((uri, True, False, m_ns, sz))
                    if is_racy:
                        h_hex = hashlib.blake2b(ctx.vfs.read_bytes(uri), digest_size=16).hexdigest()
                        racy_hashes.append((uri, h_hex))
        except (OSError, ValueError, YscbError):
            return None

    dir_probes = tuple(
        (uri, rec, items)
        for (uri, rec), items in sorted(probe_ctx.vfs.dir_entries.items())
    )
    read_md_probes = tuple(
        (uri, m_ns, sz, h_hex)
        for uri, (m_ns, sz, h_hex) in sorted(md_read_uris.items())
        if not (
            abs(now_ns - m_ns) >= _RACY_CLEAN_WINDOW_NS
            and sz <= _ADAPTIVE_SPARSE_HASH_THRESHOLD_BYTES
            and covered_space_files is not None
            and covered_space_files.get(uri) == (m_ns, sz)
        )
    )
    return DocsCheckCacheEntry(
        ast_generation=report.ast_generation,
        kdb_db_gen=kdb_db_gen,
        ast_total_symbols=ast_total_symbols,
        ast_total_edges=ast_total_edges,
        space_ids=space_ids,
        space_merkles=space_merkles,
        stat_probes=tuple(stat_probes),
        racy_file_hashes=tuple(racy_hashes),
        dir_probes=dir_probes,
        read_md_probes=read_md_probes,
        cached_at_ns=now_ns,
        report=report,
    )
