"""Per-instance bounded read cache for strictly immutable installed `module://` VFS URIs."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import json
from typing import Callable, Final, Optional, TypeVar

from core.surface.sdk import SemanticUri, TaskContext, YscbError

_TVal = TypeVar("_TVal", str, bytes)

_MAX_ENTRIES: Final[int] = 512
_MODULE_ROOT_URI: Final[SemanticUri] = SemanticUri("module", "")


@dataclass(slots=True)
class ModuleVfsCache:
    """Instance-owned bounded cache for read-only `module://` reads, cleared on workspace reload."""

    text_cache: dict[tuple[str, str], Optional[str]] = field(default_factory=dict)
    bytes_cache: dict[tuple[str, str], Optional[bytes]] = field(default_factory=dict)
    json_cache: dict[tuple[str, str], object] = field(default_factory=dict)
    entries_cache: dict[tuple[str, str, bool], Optional[tuple[SemanticUri, ...]]] = field(default_factory=dict)
    exists_cache: dict[tuple[str, str], bool] = field(default_factory=dict)
    phys_cache: dict[tuple[str, str], Optional[str]] = field(default_factory=dict)
    decoded_workflow_regs: Optional[tuple[object, object]] = None

    def clear(self) -> None:
        """Clear all cached read-only `module://` entries."""
        self.text_cache.clear()
        self.bytes_cache.clear()
        self.json_cache.clear()
        self.entries_cache.clear()
        self.exists_cache.clear()
        self.phys_cache.clear()
        self.decoded_workflow_regs = None


_ACTIVE_CACHE_VAR: Final[ContextVar[Optional[tuple[ModuleVfsCache, str]]]] = ContextVar(
    "aw_module_vfs_cache",
    default=None,
)


@dataclass(slots=True)
class CompileDependencyRecorder:
    """Tracks non-`module://` and `module://` VFS probes during a single workspace compile."""

    file_stats: dict[str, Optional[tuple[bool, bool, int, int]]] = field(default_factory=dict)
    exists_probes: dict[str, bool] = field(default_factory=dict)
    dir_entries: dict[tuple[str, bool], Optional[tuple[str, ...]]] = field(default_factory=dict)
    module_text_reads: dict[str, Optional[str]] = field(default_factory=dict)
    module_bytes_reads: dict[str, Optional[bytes]] = field(default_factory=dict)
    module_exists_probes: dict[str, bool] = field(default_factory=dict)
    module_dir_entries: dict[tuple[str, bool], Optional[tuple[str, ...]]] = field(default_factory=dict)
    non_cacheable: bool = False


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
    if uri.scheme == "module" and active is not None:
        cache, root_key = active
        key = (root_key, uri.rel_path)
        if key in cache.json_cache:
            return cache.json_cache[key]
        raw_txt = vfs_read_text_cached(ctx, uri)
        parsed = json.loads(raw_txt)
        if len(cache.json_cache) >= _MAX_ENTRIES:
            cache.json_cache.clear()
        cache.json_cache[key] = parsed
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


def _record_non_module_file(ctx: TaskContext, uri: SemanticUri) -> None:
    rec = _ACTIVE_RECORDER_VAR.get()
    if rec is None or uri.scheme == "module":
        return
    u_str = str(uri)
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
    if mtime_ns <= 0:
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
    try:
        root_hp = ctx.vfs.try_get_physical_path(_MODULE_ROOT_URI)
        root_key = str(root_hp) if root_hp is not None else ""
    except (ValueError, YscbError):
        root_key = ""
    token = _ACTIVE_CACHE_VAR.set((cache, root_key))
    try:
        yield cache
    finally:
        _ACTIVE_CACHE_VAR.reset(token)


def _vfs_read_cached(
    ctx: TaskContext,
    uri: SemanticUri,
    reader: Callable[[SemanticUri], _TVal],
    bucket_getter: Callable[[ModuleVfsCache], dict[tuple[str, str], Optional[_TVal]]],
    rec_bucket_getter: Callable[[CompileDependencyRecorder], dict[str, Optional[_TVal]]],
) -> _TVal:
    if uri.scheme != "module":
        _record_non_module_file(ctx, uri)
        return reader(uri)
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
    bucket = bucket_getter(cache)
    key = (root_key, uri.rel_path)
    if key in bucket:
        val = bucket[key]
        if rec is not None:
            rec_bucket_getter(rec)[uri.rel_path] = val
        if val is None:
            raise FileNotFoundError(str(uri))
        return val
    try:
        data = reader(uri)
    except FileNotFoundError:
        if len(bucket) >= _MAX_ENTRIES:
            bucket.clear()
        bucket[key] = None
        cache.exists_cache[key] = False
        if rec is not None:
            rec_bucket_getter(rec)[uri.rel_path] = None
        raise
    if len(bucket) >= _MAX_ENTRIES:
        bucket.clear()
    bucket[key] = data
    cache.exists_cache[key] = True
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
    key = (root_key, uri.rel_path, recursive)
    if key in cache.entries_cache:
        cached = cache.entries_cache[key]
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
        if len(cache.entries_cache) >= _MAX_ENTRIES:
            cache.entries_cache.clear()
        cache.entries_cache[key] = None
        if rec is not None:
            rec.module_dir_entries[(uri.rel_path, recursive)] = None
        raise
    if len(cache.entries_cache) >= _MAX_ENTRIES:
        cache.entries_cache.clear()
    cache.entries_cache[key] = entries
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
    key = (root_key, uri.rel_path)
    cached = cache.exists_cache.get(key)
    if cached is not None:
        if rec is not None:
            rec.module_exists_probes[uri.rel_path] = cached
        return cached
    exists = ctx.vfs.exists(uri)
    if len(cache.exists_cache) >= _MAX_ENTRIES:
        cache.exists_cache.clear()
    cache.exists_cache[key] = exists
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
    key = (root_key, uri.rel_path)
    if key in cache.phys_cache:
        return cache.phys_cache[key]
    try:
        hp = ctx.vfs.try_get_physical_path(uri)
    except (ValueError, YscbError):
        hp = None
    norm = str(hp).replace("\\", "/") if hp is not None else None
    if len(cache.phys_cache) >= _MAX_ENTRIES:
        cache.phys_cache.clear()
    cache.phys_cache[key] = norm
    return norm
