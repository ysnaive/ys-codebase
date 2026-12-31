"""Batched AST RPC adapter and D4 symbol-cache prewarming for document governance."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Optional

from core.surface.sdk import ScopedVfs, TaskContext, YscbError
from yscb.ast.sdk import (
    AST_QUERY_NODES_REF,
    AST_RESOLVE_REF,
    AST_TRAVERSE_EDGES_REF,
    EdgeKind,
    QueryNodesInput,
    ResolutionStatus,
    ResolveInput,
    SymbolNode,
    TraverseDirection,
    TraverseEdgesInput,
)

from .._prof import prof_scope
from ..store.models import ManagedDocRow

_TYPE_KINDS: Final[frozenset[str]] = frozenset(
    {"class", "struct", "interface", "enum", "type_alias", "trait", "protocol"}
)
_NON_CODE_ASSET_EXTS: Final[frozenset[str]] = frozenset(
    {
        ".md", ".markdown", ".json", ".jsonl", ".yaml", ".yml", ".toml", ".tmpl",
        ".txt", ".rst", ".html", ".htm", ".css", ".scss", ".less", ".scm", ".lock",
        ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".bmp", ".webp", ".pdf",
        ".zip", ".tar", ".gz", ".whl", ".pyc", ".pyo", ".db", ".sqlite", ".sqlite3",
        ".wal", ".shm", ".csv", ".tsv", ".log",
    }
)
_BYTECODE_JUNK_SUFFIXES: Final[tuple[str, ...]] = (".pyc", ".pyo")
_AST_FILE_BATCH_SIZE: Final[int] = 256
_AST_TRAVERSE_BATCH_SIZE: Final[int] = 64
_AST_TRAVERSE_LIMIT: Final[int] = 1000
_DOUBLE_COLON_LANGUAGES: Final[frozenset[str]] = frozenset({"cpp", "c", "rust"})


@dataclass(frozen=True, slots=True)
class ParsedDocMeta:
    """Single-pass parsed JSON fields for one ManagedDocRow during a docs check pass."""

    source_paths: tuple[str, ...]
    related_docs: tuple[str, ...]
    norm_source_paths: tuple[tuple[str, str, str, str, bool], ...]
    backtick_refs: tuple[tuple[str, str, int], ...]
    link_refs: tuple[tuple[str, str, int], ...]


def _strip_leading_dot_slash(path_str: str) -> str:
    cleaned = path_str.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _posix_ext_lower(path_str: str) -> str:
    base = path_str.rsplit("/", 1)[-1]
    dot = base.rfind(".")
    return base[dot:].lower() if dot > 0 else ""


def _is_bytecode_junk_rel_path(rel_path: str) -> bool:
    """Return True when a VFS relative path points to Python bytecode cache artifacts."""
    clean = rel_path.strip("/")
    if not clean:
        return False
    low = clean.lower()
    if low.endswith(_BYTECODE_JUNK_SUFFIXES):
        return True
    return "__pycache__" in clean.split("/")


def _vfs_exists_safe(vfs: ScopedVfs, uri: str, cache: Optional[dict[str, bool]] = None) -> bool:
    if cache is not None and uri in cache:
        return cache[uri]
    try:
        res = vfs.exists(uri)
    except (YscbError, ValueError):
        res = False
    if cache is not None:
        cache[uri] = res
    return res


def _vfs_is_dir_safe(vfs: ScopedVfs, uri: str, cache: Optional[dict[str, Optional[bool]]] = None) -> Optional[bool]:
    if cache is not None and uri in cache:
        return cache[uri]
    try:
        res: Optional[bool] = bool(vfs.stat(uri).is_dir)
    except (OSError, ValueError, YscbError):
        res = None
    if cache is not None:
        cache[uri] = res
    return res


def _build_indexed_dir_prefixes(indexed_files: frozenset[str]) -> frozenset[str]:
    """Build O(1) lookup set of non-empty directory prefixes containing at least one indexed file."""
    prefixes: set[str] = set()
    for fp in indexed_files:
        idx = fp.find("/")
        while idx != -1:
            prefixes.add(fp[:idx])
            idx = fp.find("/", idx + 1)
    return frozenset(prefixes)


def _normalize_source_path_entry(raw_sp: str) -> tuple[str, str, str]:
    """Normalize a source_paths entry into (vfs_uri, workspace_rel_path_or_empty, symbol_anchor)."""
    path_part, _, sym_anchor = raw_sp.partition("#")
    norm_sp = path_part.strip().replace("\\", "/")
    if not norm_sp:
        return ("", "", "")
    if norm_sp.startswith("project://"):
        rel = _strip_leading_dot_slash(norm_sp[len("project://") :])
        return (f"project://{rel}" if rel else "project://", rel, sym_anchor)
    if "://" in norm_sp:
        return (norm_sp, "", sym_anchor)
    rel = _strip_leading_dot_slash(norm_sp)
    return (f"project://{rel}" if rel else "", rel, sym_anchor)


def _list_dir_files_cached(
    vfs: ScopedVfs,
    uri: str,
    prefix: str,
    dir_files_cache: dict[str, tuple[str, ...]],
) -> tuple[str, ...]:
    if uri in dir_files_cache:
        return dir_files_cache[uri]
    found: list[str] = []
    for child_uri in vfs.iter_entries(uri, recursive=True):
        if _is_bytecode_junk_rel_path(child_uri.rel_path):
            continue
        try:
            c_st = vfs.stat(child_uri)
        except (YscbError, OSError):
            continue
        if c_st.is_dir:
            continue
        child_rel = child_uri.rel_path.lstrip("/")
        if child_rel.startswith(prefix):
            found.append(child_rel)
    res = tuple(found)
    dir_files_cache[uri] = res
    return res


def _batch_query_file_type_map(
    ctx: TaskContext,
    rel_paths: Sequence[str],
    *,
    type_names: Sequence[str] = (),
) -> tuple[dict[str, tuple[str, ...]], dict[str, tuple[SymbolNode, ...]], bool]:
    """Phase-1 lightweight AST query fetching only type-kind symbols per candidate file."""
    pending = tuple(dict.fromkeys(fp for fp in rel_paths if fp))
    if not pending:
        return ({}, {}, True)
    type_kinds = tuple(sorted(_TYPE_KINDS))
    norm_names = tuple(dict.fromkeys(n for n in type_names if n))
    by_name: dict[str, list[str]] = {}
    by_file: dict[str, list[SymbolNode]] = {}
    all_ok = True
    for start in range(0, len(pending), _AST_FILE_BATCH_SIZE):
        batch = pending[start : start + _AST_FILE_BATCH_SIZE]
        batch_set = frozenset(batch)
        res = ctx.call(
            AST_QUERY_NODES_REF,
            QueryNodesInput(
                files=batch,
                kinds=type_kinds,
                names=norm_names,
                include_markup=False,
                sync=False,
                limit=0,
            ),
        )
        if not res.ok or res.value is None:
            all_ok = False
            continue
        for node in res.value.nodes:
            if node.kind.lower() not in _TYPE_KINDS:
                continue
            norm_fp = _strip_leading_dot_slash(node.file_path)
            if not norm_fp or norm_fp not in batch_set:
                continue
            bucket = by_name.setdefault(node.name, [])
            if norm_fp not in bucket:
                bucket.append(norm_fp)
            by_file.setdefault(norm_fp, []).append(node)
    return (
        {name: tuple(fps) for name, fps in by_name.items()},
        {fp: tuple(nodes) for fp, nodes in by_file.items()},
        all_ok,
    )


def _batch_resolve_direct_members(
    ctx: TaskContext,
    queries: Sequence[tuple[str, str, str, str]],
) -> tuple[frozenset[tuple[str, str, str]], bool]:
    """Batch-resolve direct (file_path, fqn, sep, member_name) via AST_RESOLVE_REF."""
    unique_specs = tuple(dict.fromkeys(queries))
    if not unique_specs:
        return (frozenset(), True)
    selectors: list[str] = []
    spec_by_selector: dict[str, tuple[str, str, str]] = {}
    for fp, fqn, sep, member in unique_specs:
        sel = f"{fp}::{fqn}{sep}{member}"
        if sel not in spec_by_selector:
            spec_by_selector[sel] = (fp, fqn, member)
            selectors.append(sel)
    hits: set[tuple[str, str, str]] = set()
    for start in range(0, len(selectors), _AST_FILE_BATCH_SIZE):
        batch = tuple(selectors[start : start + _AST_FILE_BATCH_SIZE])
        res = ctx.call(AST_RESOLVE_REF, ResolveInput(selectors=batch, sync=False))
        if not res.ok or res.value is None:
            return (frozenset(hits), False)
        for item in res.value.results:
            if item.status == ResolutionStatus.NOT_FOUND:
                continue
            spec = spec_by_selector.get(item.selector)
            if spec is None:
                continue
            t_fp, t_fqn, member_head = spec
            exact_fqns = (f"{t_fqn}.{member_head}", f"{t_fqn}::{member_head}")
            cands = (*item.targets, *item.ambiguous_candidates)
            if any(
                _strip_leading_dot_slash(c.file_path) == t_fp
                and c.name == member_head
                and c.fqn in exact_fqns
                for c in cands
            ):
                hits.add(spec)
    return (frozenset(hits), True)


def _batch_query_file_symbols(
    ctx: TaskContext,
    rel_paths: Sequence[str],
    cache: dict[str, tuple[SymbolNode, ...]],
) -> None:
    """Batch-fetch AST symbols for missing rel_paths in 256-file RPC chunks."""
    pending = tuple(dict.fromkeys(fp for fp in rel_paths if fp and fp not in cache))
    for start in range(0, len(pending), _AST_FILE_BATCH_SIZE):
        batch = pending[start : start + _AST_FILE_BATCH_SIZE]
        res = ctx.call(
            AST_QUERY_NODES_REF,
            QueryNodesInput(files=batch, include_markup=False, sync=False, limit=0),
        )
        grouped: dict[str, list[SymbolNode]] = {fp: [] for fp in batch}
        if res.ok and res.value is not None:
            for node in res.value.nodes:
                norm_fp = _strip_leading_dot_slash(node.file_path)
                if norm_fp in grouped:
                    grouped[norm_fp].append(node)
                elif node.file_path in grouped:
                    grouped[node.file_path].append(node)
        for fp in batch:
            cache[fp] = tuple(grouped[fp])


def _query_file_symbols_cached(
    ctx: TaskContext,
    rel_path: str,
    cache: dict[str, tuple[SymbolNode, ...]],
) -> tuple[SymbolNode, ...]:
    if rel_path not in cache:
        _batch_query_file_symbols(ctx, (rel_path,), cache)
    return cache.get(rel_path, ())


def _traverse_single_type_ancestors(
    ctx: TaskContext,
    type_node: SymbolNode,
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
) -> tuple[SymbolNode, ...]:
    trav_res = ctx.call(
        AST_TRAVERSE_EDGES_REF,
        TraverseEdgesInput(
            seeds=(type_node.id,),
            direction=TraverseDirection.OUT,
            edge_kinds=(EdgeKind.INHERITS, EdgeKind.IMPLEMENTS, EdgeKind.MERGES_WITH),
            depth=8,
            expand_overrides=False,
            sync=False,
        ),
    )
    seen: dict[str, SymbolNode] = {type_node.id: type_node}
    if trav_res.ok and trav_res.value is not None:
        for layer in trav_res.value.layers:
            for node in layer.nodes:
                seen[node.id] = node
    chain = tuple(seen.values())
    ancestor_cache[type_node.id] = chain
    return chain


def _batch_traverse_ancestors(
    ctx: TaskContext,
    type_nodes: Sequence[SymbolNode],
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
) -> None:
    """Batch-fetch inheritance/implementation/merge ancestors for unique type nodes."""
    pending_map: dict[str, SymbolNode] = {}
    for tn in type_nodes:
        if tn.id not in ancestor_cache and tn.id not in pending_map:
            pending_map[tn.id] = tn
    pending_ids = tuple(pending_map.keys())
    for start in range(0, len(pending_ids), _AST_TRAVERSE_BATCH_SIZE):
        batch_ids = pending_ids[start : start + _AST_TRAVERSE_BATCH_SIZE]
        trav_res = ctx.call(
            AST_TRAVERSE_EDGES_REF,
            TraverseEdgesInput(
                seeds=batch_ids,
                direction=TraverseDirection.OUT,
                edge_kinds=(EdgeKind.INHERITS, EdgeKind.IMPLEMENTS, EdgeKind.MERGES_WITH),
                depth=8,
                expand_overrides=False,
                sync=False,
                limit=_AST_TRAVERSE_LIMIT,
            ),
        )
        if not (trav_res.ok and trav_res.value is not None):
            for sid in batch_ids:
                ancestor_cache[sid] = (pending_map[sid],)
            continue
        val = trav_res.value
        if val.truncated or (len(batch_ids) > 1 and val.layers and not val.edges):
            for sid in batch_ids:
                _traverse_single_type_ancestors(ctx, pending_map[sid], ancestor_cache)
            continue
        nodes_by_id: dict[str, SymbolNode] = {sid: pending_map[sid] for sid in batch_ids}
        for s_node in val.seed_nodes:
            nodes_by_id[s_node.id] = s_node
        for layer in val.layers:
            for node in layer.nodes:
                nodes_by_id[node.id] = node
        if len(batch_ids) == 1 and not val.edges:
            ancestor_cache[batch_ids[0]] = tuple(nodes_by_id.values())
            continue
        adj: dict[str, list[str]] = {}
        for edge in val.edges:
            adj.setdefault(edge.source_id, []).extend(edge.resolved_target_ids)
        for sid in batch_ids:
            seen: dict[str, SymbolNode] = {sid: nodes_by_id[sid]}
            q: deque[tuple[str, int]] = deque([(sid, 0)])
            while q:
                cur_id, depth = q.popleft()
                if depth >= 8:
                    continue
                for nxt_id in adj.get(cur_id, ()):
                    if nxt_id not in seen and nxt_id in nodes_by_id:
                        seen[nxt_id] = nodes_by_id[nxt_id]
                        q.append((nxt_id, depth + 1))
            ancestor_cache[sid] = tuple(seen.values())


def _symbol_exists_in_file(nodes: Sequence[SymbolNode], sym_anchor: str) -> bool:
    want = sym_anchor.strip()
    if not want:
        return True
    want_low = want.lower()
    for n in nodes:
        if n.name == want or n.fqn == want or n.name.lower() == want_low or n.fqn.lower() == want_low:
            return True
        if n.fqn.lower().endswith(f".{want_low}") or n.fqn.lower().endswith(f"::{want_low}"):
            return True
    return False


def _merge_scoped_own_types(
    explicit_types: dict[str, dict[str, SymbolNode]],
    dir_types: dict[str, dict[str, SymbolNode]],
) -> dict[str, tuple[SymbolNode, ...]]:
    own_types: dict[str, tuple[SymbolNode, ...]] = {
        name: tuple(by_id.values()) for name, by_id in explicit_types.items() if by_id
    }
    for type_name, by_id in dir_types.items():
        if type_name not in own_types and len(by_id) == 1:
            own_types[type_name] = (next(iter(by_id.values())),)
    return own_types


def _collect_scoped_own_types(
    ctx: TaskContext,
    source_paths: Sequence[str],
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    vfs_exists_cache: dict[str, bool],
    dir_files_cache: dict[str, tuple[str, ...]],
) -> dict[str, tuple[SymbolNode, ...]]:
    """Collect explicit single-file types (preserving same-name types) and id-deduped directory-unique types."""
    explicit_types: dict[str, dict[str, SymbolNode]] = {}
    dir_types: dict[str, dict[str, SymbolNode]] = {}

    for raw_sp in source_paths:
        uri, rel_path, _anchor = _normalize_source_path_entry(raw_sp)
        if not uri or not rel_path:
            continue
        if not _vfs_exists_safe(ctx.vfs, uri, vfs_exists_cache):
            continue
        try:
            st = ctx.vfs.stat(uri)
        except (YscbError, OSError):
            continue
        if not st.is_dir:
            nodes = _query_file_symbols_cached(ctx, rel_path, file_sym_cache)
            for n in nodes:
                if n.kind.lower() in _TYPE_KINDS:
                    explicit_types.setdefault(n.name, {})[n.id] = n
        else:
            prefix = rel_path.rstrip("/")
            for child_rel in _list_dir_files_cached(ctx.vfs, uri, prefix, dir_files_cache):
                nodes = _query_file_symbols_cached(ctx, child_rel, file_sym_cache)
                for n in nodes:
                    if n.kind.lower() in _TYPE_KINDS:
                        dir_types.setdefault(n.name, {})[n.id] = n

    return _merge_scoped_own_types(explicit_types, dir_types)


def _type_has_member_with_inheritance(
    ctx: TaskContext,
    type_node: SymbolNode,
    member_name: str,
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
) -> bool:
    """Check if member_name exists on type_node or any ancestor reached via AST_TRAVERSE_EDGES_REF."""
    if type_node.id in ancestor_cache:
        chain_types = ancestor_cache[type_node.id]
    else:
        chain_types = _traverse_single_type_ancestors(ctx, type_node, ancestor_cache)

    for t_node in chain_types:
        exact_dot = f"{t_node.fqn}.{member_name}"
        exact_col = f"{t_node.fqn}::{member_name}"
        file_nodes = _query_file_symbols_cached(ctx, t_node.file_path, file_sym_cache)
        expected_scope = (*t_node.scope_path, t_node.name)
        for sym in file_nodes:
            if sym.name != member_name:
                continue
            if sym.scope_path == expected_scope or sym.fqn == exact_dot or sym.fqn == exact_col:
                return True
    return False


def _prewarm_ancestor_file_symbols(
    ctx: TaskContext,
    needed_types: Sequence[SymbolNode],
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
) -> None:
    if not needed_types:
        return
    _batch_traverse_ancestors(ctx, needed_types, ancestor_cache)
    ancestor_files = [
        _strip_leading_dot_slash(t_node.file_path)
        for chain in ancestor_cache.values()
        for t_node in chain
        if t_node.file_path and _strip_leading_dot_slash(t_node.file_path) not in file_sym_cache
    ]
    if ancestor_files:
        _batch_query_file_symbols(ctx, ancestor_files, file_sym_cache)


def _prewarm_phase1_resolve_fast_path(
    ctx: TaskContext,
    managed_rows: Sequence[ManagedDocRow],
    parsed_meta_by_doc: dict[str, ParsedDocMeta],
    doc_backtick_refs: dict[str, tuple[tuple[str, str], ...]],
    type_files_by_name: dict[str, tuple[str, ...]],
    type_nodes_by_file: dict[str, tuple[SymbolNode, ...]],
    anchor_files: Sequence[str],
    *,
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
    vfs_exists_cache: dict[str, bool],
    vfs_is_dir_cache: dict[str, Optional[bool]],
) -> tuple[dict[str, dict[str, tuple[SymbolNode, ...]]], frozenset[tuple[str, str, str]]]:
    """Use Phase-1 type nodes + AST_RESOLVE_REF so only unresolved/inherited misses load full file symbols."""
    doc_own_types: dict[str, dict[str, tuple[SymbolNode, ...]]] = {}
    ref_bindings: list[tuple[str, str, str, tuple[SymbolNode, ...]]] = []
    resolve_queries: list[tuple[str, str, str, str]] = []

    for doc in managed_rows:
        if doc.status in ("deprecated", "archived"):
            continue
        refs = doc_backtick_refs.get(doc.file_path, ())
        if not refs:
            doc_own_types[doc.file_path] = {}
            continue
        ref_names = {p for p, _ in refs}
        explicit_types: dict[str, dict[str, SymbolNode]] = {}
        dir_types: dict[str, dict[str, SymbolNode]] = {}
        for _raw_sp, uri, rel_path, _anchor, is_abs in parsed_meta_by_doc[doc.file_path].norm_source_paths:
            if is_abs or not uri or not rel_path or not _vfs_exists_safe(ctx.vfs, uri, vfs_exists_cache):
                continue
            is_dir = _vfs_is_dir_safe(ctx.vfs, uri, vfs_is_dir_cache)
            if is_dir is False:
                for n in type_nodes_by_file.get(rel_path, ()):
                    if n.name in ref_names:
                        explicit_types.setdefault(n.name, {})[n.id] = n
            elif is_dir is True:
                prefix = rel_path.rstrip("/")
                pref_slash = f"{prefix}/" if prefix else ""
                for tname in ref_names:
                    for tfp in type_files_by_name.get(tname, ()):
                        if not pref_slash or tfp.startswith(pref_slash):
                            for n in type_nodes_by_file.get(tfp, ()):
                                if n.name == tname:
                                    dir_types.setdefault(tname, {})[n.id] = n
        own_types = _merge_scoped_own_types(explicit_types, dir_types)
        doc_own_types[doc.file_path] = own_types
        for prefix, member_head in refs:
            t_nodes = own_types.get(prefix)
            if not t_nodes:
                continue
            ref_bindings.append((doc.file_path, prefix, member_head, t_nodes))
            for t_node in t_nodes:
                t_fp = _strip_leading_dot_slash(t_node.file_path)
                sep = "::" if t_node.language in _DOUBLE_COLON_LANGUAGES else "."
                resolve_queries.append((t_fp, t_node.fqn, sep, member_head))

    resolved_keys, _rpc_ok = _batch_resolve_direct_members(ctx, resolve_queries)
    direct_hits: set[tuple[str, str, str]] = set()
    needed_files: list[str] = list(anchor_files)
    seen_files: set[str] = set(anchor_files)
    needed_types: list[SymbolNode] = []
    seen_type_ids: set[str] = set()

    for doc_path, prefix, member_head, t_nodes in ref_bindings:
        if any(
            (_strip_leading_dot_slash(t_node.file_path), t_node.fqn, member_head) in resolved_keys
            for t_node in t_nodes
        ):
            direct_hits.add((doc_path, prefix, member_head))
            continue
        for t_node in t_nodes:
            t_fp = _strip_leading_dot_slash(t_node.file_path)
            if t_fp and t_fp not in seen_files:
                seen_files.add(t_fp)
                needed_files.append(t_fp)
            if t_node.id not in seen_type_ids:
                seen_type_ids.add(t_node.id)
                needed_types.append(t_node)

    if needed_files:
        with prof_scope(ctx, "Kdb/PrewarmFileSymbols"):
            _batch_query_file_symbols(ctx, needed_files, file_sym_cache)
    _prewarm_ancestor_file_symbols(ctx, needed_types, file_sym_cache, ancestor_cache)
    return (doc_own_types, frozenset(direct_hits))


def _prewarm_docs_ast_caches(
    ctx: TaskContext,
    managed_rows: Sequence[ManagedDocRow],
    parsed_meta_by_doc: dict[str, ParsedDocMeta],
    anchor_files: Sequence[str],
    *,
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
    vfs_exists_cache: dict[str, bool],
    vfs_is_dir_cache: dict[str, Optional[bool]],
    dir_files_cache: dict[str, tuple[str, ...]],
) -> tuple[dict[str, dict[str, tuple[SymbolNode, ...]]], frozenset[tuple[str, str, str]]]:
    """Pre-collect referenced files and types via batched AST RPCs."""
    doc_backtick_refs: dict[str, tuple[tuple[str, str], ...]] = {}
    all_ref_types: set[str] = set()
    for doc in managed_rows:
        if doc.status in ("deprecated", "archived"):
            continue
        bt = parsed_meta_by_doc[doc.file_path].backtick_refs
        if bt:
            pairs = tuple((prefix, member_head) for prefix, member_head, _ln in bt)
            doc_backtick_refs[doc.file_path] = pairs
            for prefix, _member in pairs:
                all_ref_types.add(prefix)

    if all_ref_types:
        candidate_files: list[str] = []
        seen_cands: set[str] = set()
        with prof_scope(ctx, "Kdb/PrewarmDiscoverFiles"):
            for doc in managed_rows:
                if doc.status in ("deprecated", "archived"):
                    continue
                if not doc_backtick_refs.get(doc.file_path):
                    continue
                for _raw_sp, uri, rel_path, _anchor, is_abs in parsed_meta_by_doc[doc.file_path].norm_source_paths:
                    if is_abs or not uri or not rel_path or not _vfs_exists_safe(ctx.vfs, uri, vfs_exists_cache):
                        continue
                    is_dir = _vfs_is_dir_safe(ctx.vfs, uri, vfs_is_dir_cache)
                    if is_dir is False:
                        if rel_path not in seen_cands and _posix_ext_lower(rel_path) not in _NON_CODE_ASSET_EXTS:
                            seen_cands.add(rel_path)
                            candidate_files.append(rel_path)
                    elif is_dir is True:
                        prefix = rel_path.rstrip("/")
                        for child_rel in _list_dir_files_cached(ctx.vfs, uri, prefix, dir_files_cache):
                            if child_rel not in seen_cands and _posix_ext_lower(child_rel) not in _NON_CODE_ASSET_EXTS:
                                seen_cands.add(child_rel)
                                candidate_files.append(child_rel)
        if len(candidate_files) > 16:
            with prof_scope(ctx, "Kdb/PrewarmPhase1Types"):
                p1_by_name, p1_by_file, p1_ok = _batch_query_file_type_map(
                    ctx,
                    candidate_files,
                    type_names=tuple(sorted(all_ref_types)),
                )
            if p1_ok:
                with prof_scope(ctx, "Kdb/PrewarmResolveMembers"):
                    return _prewarm_phase1_resolve_fast_path(
                        ctx,
                        managed_rows,
                        parsed_meta_by_doc,
                        doc_backtick_refs,
                        p1_by_name,
                        p1_by_file,
                        anchor_files,
                        file_sym_cache=file_sym_cache,
                        ancestor_cache=ancestor_cache,
                        vfs_exists_cache=vfs_exists_cache,
                        vfs_is_dir_cache=vfs_is_dir_cache,
                    )

    needed_files: list[str] = list(anchor_files)
    seen_files: set[str] = set(anchor_files)

    def _add_file(rel: str) -> None:
        if rel and rel not in seen_files:
            seen_files.add(rel)
            needed_files.append(rel)

    for doc in managed_rows:
        if doc.status in ("deprecated", "archived"):
            continue
        if not doc_backtick_refs.get(doc.file_path):
            continue
        for _raw_sp, uri, rel_path, _anchor, is_abs in parsed_meta_by_doc[doc.file_path].norm_source_paths:
            if is_abs or not uri or not rel_path or not _vfs_exists_safe(ctx.vfs, uri, vfs_exists_cache):
                continue
            is_dir = _vfs_is_dir_safe(ctx.vfs, uri, vfs_is_dir_cache)
            if is_dir is False:
                _add_file(rel_path)
            elif is_dir is True:
                prefix = rel_path.rstrip("/")
                for child_rel in _list_dir_files_cached(ctx.vfs, uri, prefix, dir_files_cache):
                    _add_file(child_rel)

    if needed_files:
        with prof_scope(ctx, "Kdb/PrewarmFileSymbols"):
            _batch_query_file_symbols(ctx, needed_files, file_sym_cache)

    doc_own_types: dict[str, dict[str, tuple[SymbolNode, ...]]] = {}
    needed_types: list[SymbolNode] = []
    seen_type_ids: set[str] = set()
    for doc in managed_rows:
        if doc.status in ("deprecated", "archived"):
            continue
        pmeta = parsed_meta_by_doc[doc.file_path]
        own_types = (
            _collect_scoped_own_types(ctx, pmeta.source_paths, file_sym_cache, vfs_exists_cache, dir_files_cache)
            if pmeta.source_paths
            else {}
        )
        doc_own_types[doc.file_path] = own_types
        if not own_types:
            continue
        for prefix, _member in doc_backtick_refs.get(doc.file_path, ()):
            for t_node in own_types.get(prefix, ()):
                if t_node.id not in seen_type_ids:
                    seen_type_ids.add(t_node.id)
                    needed_types.append(t_node)

    _prewarm_ancestor_file_symbols(ctx, needed_types, file_sym_cache, ancestor_cache)
    return (doc_own_types, frozenset())
