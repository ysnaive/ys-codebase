"""Per-instance bounded read cache for strictly immutable installed `module://` VFS URIs."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import hashlib
import json
import time
from typing import Callable, Final, Generic, Optional, TypeVar

from core.surface.sdk import ScopedVfs, SemanticUri, TaskContext, YscbError

_TKey = TypeVar("_TKey")
_TItem = TypeVar("_TItem")
_TVal = TypeVar("_TVal", str, bytes)

_MAX_ENTRIES: Final[int] = 512
_MODULE_ROOT_URI: Final[SemanticUri] = SemanticUri("module", "")
_MISSING: Final[object] = object()


def _blake2b16_bytes(data: bytes) -> str:
    return hashlib.blake2b(data, digest_size=16).hexdigest()


def bounded_fifo_put(
    store: dict[_TKey, _TItem],
    order: deque[_TKey],
    key: _TKey,
    value: _TItem,
    max_entries: int,
) -> Optional[_TKey]:
    """Insert into a bounded FIFO dict using C-atomic dict/deque operations without locks."""
    is_new = key not in store
    store[key] = value
    if is_new:
        order.append(key)
    evicted: Optional[_TKey] = None
    while len(store) > max_entries:
        try:
            old_k = order.popleft()
        except IndexError:
            break
        if old_k != key and store.pop(old_k, _MISSING) is not _MISSING:
            evicted = old_k
    max_order = max_entries * 2
    while len(order) > max_order:
        try:
            order.popleft()
        except IndexError:
            break
    return evicted


class BoundedFifoMap(Generic[_TKey, _TItem]):
    """Lock-free concurrency-safe bounded FIFO map backed by atomic dict+deque swaps."""

    __slots__ = ("_max_entries", "_state")

    def __init__(self, max_entries: int = _MAX_ENTRIES) -> None:
        self._max_entries = max_entries
        self._state: tuple[dict[_TKey, _TItem], deque[_TKey]] = ({}, deque())

    def get(self, key: _TKey, default: object = _MISSING) -> object:
        data, _order = self._state
        return data.get(key, default)

    def lookup(self, key: _TKey) -> tuple[bool, Optional[_TItem]]:
        data, _order = self._state
        if key not in data:
            return (False, None)
        val = data.get(key, _MISSING)
        if val is _MISSING:
            return (False, None)
        return (True, val)

    def put(self, key: _TKey, value: _TItem) -> Optional[_TKey]:
        data, order = self._state
        return bounded_fifo_put(data, order, key, value, self._max_entries)

    def snapshot(self) -> dict[_TKey, _TItem]:
        data, _order = self._state
        return data.copy()

    def clear(self) -> None:
        self._state = ({}, deque())

    def __len__(self) -> int:
        return len(self._state[0])


@dataclass(frozen=True, slots=True)
class _ModuleVfsSnapshot:
    text_cache: BoundedFifoMap[tuple[str, str], Optional[str]] = field(default_factory=BoundedFifoMap)
    bytes_cache: BoundedFifoMap[tuple[str, str], Optional[bytes]] = field(default_factory=BoundedFifoMap)
    json_cache: BoundedFifoMap[tuple[str, str], object] = field(default_factory=BoundedFifoMap)
    entries_cache: BoundedFifoMap[tuple[str, str, bool], Optional[tuple[SemanticUri, ...]]] = field(
        default_factory=BoundedFifoMap
    )
    exists_cache: BoundedFifoMap[tuple[str, str], bool] = field(default_factory=BoundedFifoMap)
    phys_cache: BoundedFifoMap[tuple[str, str], Optional[str]] = field(default_factory=BoundedFifoMap)


@dataclass(slots=True)
class ModuleVfsCache:
    """Instance-owned bounded cache for read-only `module://` reads, cleared atomically on reload."""

    _snap: _ModuleVfsSnapshot = field(default_factory=_ModuleVfsSnapshot)
    decoded_workflow_regs: Optional[tuple[object, object]] = None
    root_key_by_vfs: Optional[tuple[object, str]] = None

    def clear(self) -> None:
        """Atomically swap to fresh bounded buckets and drop decoded workflow registries."""
        self._snap = _ModuleVfsSnapshot()
        self.decoded_workflow_regs = None
        self.root_key_by_vfs = None


_ACTIVE_CACHE_VAR: Final[ContextVar[Optional[tuple[ModuleVfsCache, str]]]] = ContextVar(
    "aw_module_vfs_cache",
    default=None,
)


@dataclass(slots=True)
class CompileDependencyRecorder:
    """Tracks non-`module://` and `module://` VFS probes during a single workspace compile."""

    file_stats: dict[str, Optional[tuple[bool, bool, int, int]]] = field(default_factory=dict)
    file_hashes: dict[str, Optional[str]] = field(default_factory=dict)
    exists_probes: dict[str, bool] = field(default_factory=dict)
    dir_entries: dict[tuple[str, bool], Optional[tuple[str, ...]]] = field(default_factory=dict)
    module_text_reads: dict[str, Optional[str]] = field(default_factory=dict)
    module_bytes_reads: dict[str, Optional[bytes]] = field(default_factory=dict)
    module_exists_probes: dict[str, bool] = field(default_factory=dict)
    module_dir_entries: dict[tuple[str, bool], Optional[tuple[str, ...]]] = field(default_factory=dict)
    non_cacheable: bool = False
    recorded_at_ns: int = field(default_factory=time.time_ns)


_ACTIVE_RECORDER_VAR: Final[ContextVar[Optional[CompileDependencyRecorder]]] = ContextVar(
    "aw_compile_dep_recorder",
    default=None,
)


def get_active_module_root_key() -> str:
    """Return the active workspace `module://` physical root key, or '' if unscoped."""
    active = _ACTIVE_CACHE_VAR.get()
    return active[1] if active is not None else ""


def get_active_module_vfs_cache() -> Optional[ModuleVfsCache]:
    """Return the active instance-scoped ModuleVfsCache, or None if unscoped."""
    active = _ACTIVE_CACHE_VAR.get()
    return active[0] if active is not None else None


def vfs_read_json_cached(ctx: TaskContext, uri: SemanticUri) -> object:
    """Read and parse a strictly read-only `module://` JSON file with bounded caching."""
    active = _ACTIVE_CACHE_VAR.get()
    if uri.scheme == "module" and active is not None and active[1]:
        cache, root_key = active
        snap = cache._snap
        key = (root_key, uri.rel_path)
        hit = snap.json_cache.get(key)
        if hit is not _MISSING:
            rec = _ACTIVE_RECORDER_VAR.get()
            if rec is not None and uri.rel_path not in rec.module_text_reads:
                cached_txt = snap.text_cache.get(key)
                if cached_txt is not _MISSING:
                    rec.module_text_reads[uri.rel_path] = cached_txt if isinstance(cached_txt, str) else None
                else:
                    vfs_read_text_cached(ctx, uri)
            return hit
        raw_txt = vfs_read_text_cached(ctx, uri)
        parsed = json.loads(raw_txt)
        snap.json_cache.put(key, parsed)
        return parsed
    return json.loads(vfs_read_text_cached(ctx, uri))


def mark_compile_non_cacheable() -> None:
    """Flag the active compile dependency recorder as non-cacheable (e.g. external RPC macro)."""
    rec = _ACTIVE_RECORDER_VAR.get()
    if rec is not None:
        rec.non_cacheable = True


@contextmanager
def begin_compile_dep_recorder() -> Iterator[CompileDependencyRecorder]:
    """Record all non-`module://` VFS reads/probes executed inside the block."""
    rec = CompileDependencyRecorder()
    token = _ACTIVE_RECORDER_VAR.set(rec)
    try:
        yield rec
    finally:
        _ACTIVE_RECORDER_VAR.reset(token)


def _record_non_module_file(
    ctx: TaskContext,
    uri: SemanticUri,
    *,
    content_bytes: Optional[bytes] = None,
    missing: bool = False,
) -> None:
    rec = _ACTIVE_RECORDER_VAR.get()
    if rec is None or uri.scheme == "module":
        return
    u_str = str(uri)
    if missing:
        rec.file_hashes.setdefault(u_str, None)
    elif content_bytes is not None:
        rec.file_hashes[u_str] = _blake2b16_bytes(content_bytes)
    if u_str in rec.file_stats:
        return
    try:
        st = ctx.vfs.stat(uri)
    except (ValueError, YscbError, OSError):
        rec.file_stats[u_str] = None
        return
    if not st.exists:
        rec.file_stats[u_str] = (False, False, 0, 0)
        return
    mtime_ns = st.mtime_ns if st.mtime_ns is not None else 0
    if mtime_ns <= 0 and u_str not in rec.file_hashes:
        rec.non_cacheable = True
    rec.file_stats[u_str] = (True, bool(st.is_dir), int(st.size_bytes), int(mtime_ns))


@contextmanager
def begin_module_vfs_cache_scope(
    ctx: TaskContext,
    backing: Optional[ModuleVfsCache] = None,
) -> Iterator[ModuleVfsCache]:
    """Activate a bounded `module://` VFS cache scoped to the current workspace's module root."""
    existing = _ACTIVE_CACHE_VAR.get()
    if existing is not None:
        yield existing[0]
        return
    cache = backing if backing is not None else ModuleVfsCache()
    cached_rk = cache.root_key_by_vfs
    if cached_rk is not None and cached_rk[0] is ctx.vfs:
        root_key = cached_rk[1]
    else:
        try:
            root_hp = ctx.vfs.try_get_physical_path(_MODULE_ROOT_URI)
            root_key = str(root_hp) if root_hp is not None else ""
        except (ValueError, YscbError):
            root_key = ""
        if isinstance(ctx.vfs, ScopedVfs):
            cache.root_key_by_vfs = (ctx.vfs, root_key)
    token = _ACTIVE_CACHE_VAR.set((cache, root_key))
    try:
        yield cache
    finally:
        _ACTIVE_CACHE_VAR.reset(token)


def _vfs_read_cached(
    ctx: TaskContext,
    uri: SemanticUri,
    reader: Callable[[SemanticUri], _TVal],
    bucket_getter: Callable[[_ModuleVfsSnapshot], BoundedFifoMap[tuple[str, str], Optional[_TVal]]],
    rec_bucket_getter: Callable[[CompileDependencyRecorder], dict[str, Optional[_TVal]]],
) -> _TVal:
    if uri.scheme != "module":
        try:
            data = reader(uri)
        except FileNotFoundError:
            _record_non_module_file(ctx, uri, missing=True)
            raise
        raw_b = data.encode("utf-8") if isinstance(data, str) else data
        _record_non_module_file(ctx, uri, content_bytes=raw_b)
        return data
    rec = _ACTIVE_RECORDER_VAR.get()
    active = _ACTIVE_CACHE_VAR.get()
    if active is None or not active[1]:
        try:
            data = reader(uri)
        except FileNotFoundError:
            if rec is not None:
                rec_bucket_getter(rec)[uri.rel_path] = None
            raise
        if rec is not None:
            rec_bucket_getter(rec)[uri.rel_path] = data
        return data
    cache, root_key = active
    snap = cache._snap
    bucket = bucket_getter(snap)
    key = (root_key, uri.rel_path)
    found, val = bucket.lookup(key)
    if found:
        if rec is not None:
            rec_bucket_getter(rec)[uri.rel_path] = val
        if val is None:
            raise FileNotFoundError(str(uri))
        return val
    try:
        data = reader(uri)
    except FileNotFoundError:
        bucket.put(key, None)
        snap.exists_cache.put(key, False)
        if rec is not None:
            rec_bucket_getter(rec)[uri.rel_path] = None
        raise
    bucket.put(key, data)
    snap.exists_cache.put(key, True)
    if rec is not None:
        rec_bucket_getter(rec)[uri.rel_path] = data
    return data


def vfs_read_text_cached(ctx: TaskContext, uri: SemanticUri) -> str:
    """Read UTF-8 text from VFS, caching strictly immutable `module://` entries when scoped."""
    return _vfs_read_cached(ctx, uri, ctx.vfs.read_text, lambda c: c.text_cache, lambda r: r.module_text_reads)


def vfs_read_bytes_cached(ctx: TaskContext, uri: SemanticUri) -> bytes:
    """Read raw bytes from VFS, caching strictly immutable `module://` entries when scoped."""
    return _vfs_read_cached(ctx, uri, ctx.vfs.read_bytes, lambda c: c.bytes_cache, lambda r: r.module_bytes_reads)


def _relative_entry_names(dir_uri: SemanticUri, entries: tuple[SemanticUri, ...]) -> tuple[str, ...]:
    base_rel = dir_uri.rel_path.rstrip("/")
    prefix = f"{base_rel}/" if base_rel else ""
    return tuple(
        sorted(
            e.rel_path[len(prefix) :] if prefix and e.rel_path.startswith(prefix) else e.name
            for e in entries
        )
    )


def vfs_iter_entries_cached(ctx: TaskContext, uri: SemanticUri, *, recursive: bool) -> tuple[SemanticUri, ...]:
    """List directory entries via VFS, caching strictly immutable `module://` directories."""
    rec = _ACTIVE_RECORDER_VAR.get()
    if uri.scheme != "module":
        try:
            entries = tuple(ctx.vfs.iter_entries(uri, recursive=recursive))
        except (FileNotFoundError, NotADirectoryError):
            if rec is not None:
                rec.dir_entries[(str(uri), recursive)] = None
            raise
        if rec is not None:
            rec.dir_entries[(str(uri), recursive)] = tuple(str(e) for e in entries)
        return entries
    active = _ACTIVE_CACHE_VAR.get()
    if active is None or not active[1]:
        try:
            entries = tuple(ctx.vfs.iter_entries(uri, recursive=recursive))
        except (FileNotFoundError, NotADirectoryError):
            if rec is not None:
                rec.module_dir_entries[(uri.rel_path, recursive)] = None
            raise
        if rec is not None:
            rec.module_dir_entries[(uri.rel_path, recursive)] = _relative_entry_names(uri, entries)
        return entries
    cache, root_key = active
    snap = cache._snap
    key = (root_key, uri.rel_path, recursive)
    found, cached = snap.entries_cache.lookup(key)
    if found:
        if rec is not None:
            rec.module_dir_entries[(uri.rel_path, recursive)] = (
                None if cached is None else _relative_entry_names(uri, cached)
            )
        if cached is None:
            raise FileNotFoundError(str(uri))
        return cached
    try:
        entries = tuple(ctx.vfs.iter_entries(uri, recursive=recursive))
    except (FileNotFoundError, NotADirectoryError):
        snap.entries_cache.put(key, None)
        if rec is not None:
            rec.module_dir_entries[(uri.rel_path, recursive)] = None
        raise
    snap.entries_cache.put(key, entries)
    if rec is not None:
        rec.module_dir_entries[(uri.rel_path, recursive)] = _relative_entry_names(uri, entries)
    return entries


def vfs_exists_cached(ctx: TaskContext, uri: SemanticUri) -> bool:
    """Check VFS existence, caching strictly immutable `module://` probes when scoped."""
    rec = _ACTIVE_RECORDER_VAR.get()
    if uri.scheme != "module":
        exists = ctx.vfs.exists(uri)
        if rec is not None:
            rec.exists_probes[str(uri)] = exists
        return exists
    active = _ACTIVE_CACHE_VAR.get()
    if active is None or not active[1]:
        exists = ctx.vfs.exists(uri)
        if rec is not None:
            rec.module_exists_probes[uri.rel_path] = exists
        return exists
    cache, root_key = active
    snap = cache._snap
    key = (root_key, uri.rel_path)
    cached = snap.exists_cache.get(key)
    if cached is not _MISSING:
        exists_b = bool(cached)
        if rec is not None:
            rec.module_exists_probes[uri.rel_path] = exists_b
        return exists_b
    exists = ctx.vfs.exists(uri)
    snap.exists_cache.put(key, exists)
    if rec is not None:
        rec.module_exists_probes[uri.rel_path] = exists
    return exists


def vfs_try_phys_cached(ctx: TaskContext, uri: SemanticUri) -> Optional[str]:
    """Resolve POSIX physical path string, caching strictly immutable `module://` URIs."""
    if uri.scheme != "module":
        try:
            hp = ctx.vfs.try_get_physical_path(uri)
        except (ValueError, YscbError):
            return None
        return str(hp).replace("\\", "/") if hp is not None else None
    active = _ACTIVE_CACHE_VAR.get()
    if active is None or not active[1]:
        try:
            hp = ctx.vfs.try_get_physical_path(uri)
        except (ValueError, YscbError):
            return None
        return str(hp).replace("\\", "/") if hp is not None else None
    cache, root_key = active
    snap = cache._snap
    key = (root_key, uri.rel_path)
    hit = snap.phys_cache.get(key)
    if hit is not _MISSING:
        return hit if isinstance(hit, str) else None
    try:
        hp = ctx.vfs.try_get_physical_path(uri)
    except (ValueError, YscbError):
        hp = None
    norm = str(hp).replace("\\", "/") if hp is not None else None
    snap.phys_cache.put(key, norm)
    return norm
