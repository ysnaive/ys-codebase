"""Deterministic D1-D4 managed document consistency checker with zero-false-positive scoping."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import re
import time
from typing import Final, Optional
from urllib.parse import unquote

from core.surface.sdk import ProgressEvent, ScopedVfs, SemanticUri, TaskContext, TaskOutcome, TaskRef, YscbError
from core.surface.sdk.advanced import NullProfiler, Profiler, VfsStat

from .._prof import prof_scope
from yscb.ast.sdk import (
    AST_QUERY_NODES_REF,
    AST_RESOLVE_REF,
    AST_TRAVERSE_EDGES_REF,
    EdgeKind,
    QueryNodesInput,
    ResolutionStatus,
    ResolveInput,
    Span,
    SymbolNode,
    TraverseDirection,
    TraverseEdgesInput,
)

from ...sdk import (
    DocCheckCategory,
    DocIssueSeverity,
    DocsCheckOutput,
    DocValidationIssue,
)
from ..store.models import ManagedDocRow
from ..store.repository import KdbRepository, parse_json_str_tuple
from ..store.schema import WM_ACKED_AST_GEN
from .gfm import extract_markdown_heading_slugs

_WIN_ABS_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z]:[/\\]")
_LINE_ANCHOR_RE: Final[re.Pattern[str]] = re.compile(r"^L\d+(?:-L?\d+)?$")
_TYPE_KINDS: Final[frozenset[str]] = frozenset(
    {"class", "struct", "interface", "enum", "type_alias", "trait", "protocol"}
)
_MD_EXTS: Final[frozenset[str]] = frozenset({".md", ".markdown"})
_FILENAME_EXTS: Final[frozenset[str]] = frozenset(
    {
        "cs", "py", "pyi", "md", "txt", "json", "jsonl", "yaml", "yml", "toml",
        "xml", "html", "htm", "css", "scss", "less", "js", "jsx", "ts", "tsx",
        "mjs", "cjs", "cpp", "hpp", "cc", "hh", "cxx", "rs",
        "java", "kt", "kts", "swift", "rb", "php", "lua", "sql", "sh", "bash",
        "bat", "ps1", "csproj", "sln", "ini", "conf",
        "csv", "tsv", "png", "jpg", "jpeg", "gif",
        "webp", "svg", "ico", "bmp", "pdf", "zip", "tar", "gz", "whl", "dll",
        "exe", "so", "dylib", "onnx", "sqlite", "sqlite3",
        "spice", "cir", "scm", "uxml", "uss", "shader", "hlsl", "cginc",
        "asmdef", "meta", "asset", "prefab", "unity", "mat",
    }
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
_AST_FILE_BATCH_SIZE: Final[int] = 256
_AST_TRAVERSE_BATCH_SIZE: Final[int] = 64
_AST_TRAVERSE_LIMIT: Final[int] = 1000
_DOCS_CHECK_PROGRESS_BATCH: Final[int] = 32
_ZERO_SPAN: Final[Span] = Span(0, 0, 1, 0, 1, 0)


def _is_filename_or_path_expr(target_expr: str) -> bool:
    """Return True when a backtick expression is a filename or file path rather than Type.Member."""
    if "/" in target_expr or "\\" in target_expr:
        return True
    if "." not in target_expr:
        return False
    raw_ext = target_expr.rsplit(".", 1)[-1]
    if not (raw_ext.islower() or raw_ext.isupper()):
        return False
    return raw_ext.lower() in _FILENAME_EXTS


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


@dataclass(frozen=True, slots=True)
class _ParsedDocMeta:
    """Single-pass parsed JSON fields for one ManagedDocRow during a run_docs_check pass."""

    source_paths: tuple[str, ...]
    related_docs: tuple[str, ...]
    norm_source_paths: tuple[tuple[str, str, str, str, bool], ...]
    backtick_refs: tuple[tuple[str, str, int], ...]
    link_refs: tuple[tuple[str, str, int], ...]


def _parse_doc_meta(doc: ManagedDocRow) -> _ParsedDocMeta:
    source_paths = parse_json_str_tuple(doc.source_paths_json)
    related_docs = parse_json_str_tuple(doc.related_docs_json)
    doc_refs = _parse_doc_refs(doc.doc_refs_json)
    norm_sps: list[tuple[str, str, str, str, bool]] = []
    for raw_sp in source_paths:
        path_part, _, _ = raw_sp.partition("#")
        norm_sp = path_part.strip().replace("\\", "/")
        if not norm_sp:
            continue
        is_abs = _is_host_absolute(norm_sp, "")
        if is_abs:
            norm_sps.append((raw_sp, "", "", "", True))
        else:
            uri, rel_path, sym_anchor = _normalize_source_path_entry(raw_sp)
            norm_sps.append((raw_sp, uri, rel_path, sym_anchor, False))
    bt_refs: list[tuple[str, str, int]] = []
    lnk_refs: list[tuple[str, str, int]] = []
    for ref in doc_refs:
        raw_te = ref.get("target_expr")
        target_expr = raw_te.strip() if type(raw_te) is str else (str(raw_te or "").strip())
        if not target_expr:
            continue
        raw_sn = ref.get("snippet")
        snippet = raw_sn.strip() if type(raw_sn) is str else (str(raw_sn or "").strip())
        if not snippet:
            continue
        ch0 = snippet[0]
        if ch0 == "`":
            if "." in target_expr and not _is_filename_or_path_expr(target_expr):
                prefix, member = target_expr.split(".", 1)
                member_head = member.split(".", 1)[0]
                if prefix and member_head:
                    raw_ln = ref.get("line")
                    line_no = raw_ln if type(raw_ln) is int else int(str(raw_ln or 1))
                    bt_refs.append((prefix, member_head, line_no))
        elif ch0 == "[" or snippet.startswith("!["):
            raw_ln = ref.get("line")
            line_no = raw_ln if type(raw_ln) is int else int(str(raw_ln or 1))
            lnk_refs.append((target_expr, snippet, line_no))
    return _ParsedDocMeta(
        source_paths=source_paths,
        related_docs=related_docs,
        norm_source_paths=tuple(norm_sps),
        backtick_refs=tuple(bt_refs),
        link_refs=tuple(lnk_refs),
    )


def _posix_ext_lower(path_str: str) -> str:
    base = path_str.rsplit("/", 1)[-1]
    dot = base.rfind(".")
    return base[dot:].lower() if dot > 0 else ""


def _build_indexed_dir_prefixes(indexed_files: frozenset[str]) -> frozenset[str]:
    """Build O(1) lookup set of non-empty directory prefixes containing at least one indexed file."""
    prefixes: set[str] = set()
    for fp in indexed_files:
        idx = fp.find("/")
        while idx != -1:
            prefixes.add(fp[:idx])
            idx = fp.find("/", idx + 1)
    return frozenset(prefixes)


def _parse_doc_refs(raw: str) -> tuple[dict[str, object], ...]:
    if not raw or raw == "[]":
        return ()
    try:
        val = json.loads(raw)
    except json.JSONDecodeError:
        return ()
    if not isinstance(val, list):
        return ()
    return tuple(item for item in val if isinstance(item, dict))


def _is_host_absolute(target_expr: str, snippet: str) -> bool:
    if target_expr:
        if target_expr[0] == "/":
            return True
        if ":" in target_expr:
            if _WIN_ABS_RE.match(target_expr) or "file:///" in target_expr.lower():
                return True
    if snippet and ":" in snippet and "file:///" in snippet.lower():
        return True
    return False


def _normalize_rel_path(doc_file_path: str, raw_target: str) -> Optional[str]:
    clean = raw_target.strip().replace("\\", "/")
    if not clean or clean.startswith("#"):
        return doc_file_path
    if "://" in clean:
        return clean
    if clean.startswith("/"):
        joined = clean
    else:
        slash = doc_file_path.rfind("/")
        joined = f"{doc_file_path[:slash]}/{clean}" if slash >= 0 else clean
    parts: list[str] = []
    for seg in joined.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(seg)
    return "/".join(parts)


def _to_vfs_uri(path_or_uri: str) -> str:
    if "://" in path_or_uri:
        return path_or_uri
    return f"project://{path_or_uri.lstrip('/')}"


def _read_heading_slugs_cached(
    vfs: ScopedVfs,
    target_path: str,
    cache: dict[str, frozenset[str]],
) -> frozenset[str]:
    if target_path in cache:
        return cache[target_path]
    uri = _to_vfs_uri(target_path)
    if not vfs.exists(uri):
        cache[target_path] = frozenset()
        return frozenset()
    try:
        raw = vfs.read_bytes(uri).decode("utf-8", errors="replace")
    except (OSError, ValueError, YscbError):
        cache[target_path] = frozenset()
        return frozenset()
    slugs = extract_markdown_heading_slugs(raw)
    cache[target_path] = slugs
    return slugs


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
    """Batch-resolve direct (file_path, fqn, sep, member_name) via AST_RESOLVE_REF.

    Returns (resolved_keys={(file_path, fqn, member_name)}, rpc_available).
    """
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


def _symbol_exists_in_sql_file(
    rows: Sequence[tuple[str, str, str, str]],
    sym_anchor: str,
) -> bool:
    want = sym_anchor.strip()
    if not want:
        return True
    want_low = want.lower()
    for _sid, name, fqn, _kind in rows:
        if name == want or fqn == want or name.lower() == want_low or fqn.lower() == want_low:
            return True
        if fqn.lower().endswith(f".{want_low}") or fqn.lower().endswith(f"::{want_low}"):
            return True
    return False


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


def _strip_leading_dot_slash(path_str: str) -> str:
    cleaned = path_str.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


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


_BYTECODE_JUNK_SUFFIXES: Final[tuple[str, ...]] = (".pyc", ".pyo")
_ADAPTIVE_SPARSE_HASH_THRESHOLD_BYTES: Final[int] = 262_144


def _is_bytecode_junk_rel_path(rel_path: str) -> bool:
    """判斷 VFS 相對路徑是否為 Python 位元組碼快取（__pycache__ 目錄或 .pyc/.pyo 檔）。"""
    clean = rel_path.strip("/")
    if not clean:
        return False
    low = clean.lower()
    if low.endswith(_BYTECODE_JUNK_SUFFIXES):
        return True
    return "__pycache__" in clean.split("/")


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


def _collect_scoped_own_types(
    ctx: TaskContext,
    source_paths: Sequence[str],
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    vfs_exists_cache: dict[str, bool],
    dir_files_cache: dict[str, tuple[str, ...]],
) -> dict[str, SymbolNode]:
    """Collect explicit single-file types and unambiguous directory-unique types for D4 scoping."""
    own_types: dict[str, SymbolNode] = {}
    dir_type_counts: dict[str, list[SymbolNode]] = {}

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
                    own_types[n.name] = n
        else:
            prefix = rel_path.rstrip("/")
            for child_rel in _list_dir_files_cached(ctx.vfs, uri, prefix, dir_files_cache):
                nodes = _query_file_symbols_cached(ctx, child_rel, file_sym_cache)
                for n in nodes:
                    if n.kind.lower() in _TYPE_KINDS:
                        dir_type_counts.setdefault(n.name, []).append(n)

    for type_name, matches in dir_type_counts.items():
        if type_name not in own_types and len(matches) == 1:
            own_types[type_name] = matches[0]
    return own_types


def _type_has_member_with_inheritance(
    ctx: TaskContext,
    type_node: SymbolNode,
    member_name: str,
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
    sql_file_syms: Optional[dict[str, tuple[tuple[str, str, str, str], ...]]] = None,
) -> bool:
    """Check if member_name exists on type_node or any ancestor reached via AST_TRAVERSE_EDGES_REF."""
    if type_node.id in ancestor_cache:
        chain_types = ancestor_cache[type_node.id]
    else:
        chain_types = _traverse_single_type_ancestors(ctx, type_node, ancestor_cache)

    for t_node in chain_types:
        exact_dot = f"{t_node.fqn}.{member_name}"
        exact_col = f"{t_node.fqn}::{member_name}"
        t_fp = _strip_leading_dot_slash(t_node.file_path)
        if sql_file_syms is not None and t_fp in sql_file_syms:
            for _sid, s_name, s_fqn, _s_kind in sql_file_syms[t_fp]:
                if s_name == member_name and (s_fqn == exact_dot or s_fqn == exact_col):
                    return True
            continue
        file_nodes = _query_file_symbols_cached(ctx, t_node.file_path, file_sym_cache)
        expected_scope = (*t_node.scope_path, t_node.name)
        for sym in file_nodes:
            if sym.name != member_name:
                continue
            if sym.scope_path == expected_scope or sym.fqn == exact_dot or sym.fqn == exact_col:
                return True
    return False


def _validate_single_doc(
    ctx: TaskContext,
    doc: ManagedDocRow,
    *,
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    vfs_exists_cache: dict[str, bool],
    sql_file_syms: Optional[dict[str, tuple[tuple[str, str, str, str], ...]]] = None,
    parsed_meta: Optional[_ParsedDocMeta] = None,
) -> list[DocValidationIssue]:
    issues: list[DocValidationIssue] = []

    for msg in parse_json_str_tuple(doc.header_issues_json):
        issues.append(
            DocValidationIssue(
                file_path=doc.file_path,
                line=1,
                category=DocCheckCategory.D1_HEADER_SCHEMA,
                severity=DocIssueSeverity.ERROR,
                message=msg,
                fix_hint="請於頂部 YAML Frontmatter 補齊 doc_type 與 status (draft | active | deprecated | archived)。",
            )
        )

    if doc.status in ("deprecated", "archived"):
        return issues

    meta = parsed_meta if parsed_meta is not None else _parse_doc_meta(doc)
    for sp, uri, rel_path, sym_anchor, is_abs in meta.norm_source_paths:
        if is_abs:
            issues.append(
                DocValidationIssue(
                    file_path=doc.file_path,
                    line=1,
                    category=DocCheckCategory.D2_SOURCE_PATH_MISSING,
                    severity=DocIssueSeverity.ERROR,
                    message=f"source_paths 禁止使用主機絕對路徑: '{sp}'",
                    fix_hint="請改用工作區相對路徑或 SemanticUri。",
                )
            )
            continue
        if not uri or not _vfs_exists_safe(ctx.vfs, uri, vfs_exists_cache):
            issues.append(
                DocValidationIssue(
                    file_path=doc.file_path,
                    line=1,
                    category=DocCheckCategory.D2_SOURCE_PATH_MISSING,
                    severity=DocIssueSeverity.ERROR,
                    message=f"source_paths 綁定路徑不存在: '{sp}'",
                    fix_hint="目標源碼已搬移或退役，請更新或移除該筆 source_paths 綁定。",
                )
            )
            continue
        if sym_anchor and not _LINE_ANCHOR_RE.match(sym_anchor) and rel_path:
            if sql_file_syms is not None and rel_path in sql_file_syms:
                found_sym = _symbol_exists_in_sql_file(sql_file_syms[rel_path], sym_anchor)
            else:
                nodes = _query_file_symbols_cached(ctx, rel_path, file_sym_cache)
                found_sym = _symbol_exists_in_file(nodes, sym_anchor)
            if not found_sym:
                issues.append(
                    DocValidationIssue(
                        file_path=doc.file_path,
                        line=1,
                        category=DocCheckCategory.D4_BROKEN_SYMBOL_ANCHOR,
                        severity=DocIssueSeverity.ERROR,
                        message=f"source_paths 符號錨點不存在: '{sp}'",
                        fix_hint=f"請核對 '{rel_path}' 現有符號名稱並更新 #{sym_anchor}。",
                    )
                )
    return issues


def _resolve_link_path_with_unquote(
    vfs: ScopedVfs,
    doc_path: str,
    path_part: str,
    vfs_exists_cache: dict[str, bool],
) -> tuple[Optional[str], bool, bool]:
    """Resolve relative link path_part against doc_path, falling back to URL-decoded path when missing."""
    resolved = _normalize_rel_path(doc_path, path_part)
    if resolved is not None and _vfs_exists_safe(vfs, _to_vfs_uri(resolved), vfs_exists_cache):
        return (resolved, True, False)
    if "%" in path_part:
        decoded = unquote(path_part)
        if decoded != path_part:
            if _is_host_absolute(decoded, ""):
                return (None, False, True)
            dec_resolved = _normalize_rel_path(doc_path, decoded)
            if dec_resolved is not None and _vfs_exists_safe(vfs, _to_vfs_uri(dec_resolved), vfs_exists_cache):
                return (dec_resolved, True, False)
    return (resolved, False, False)


def _validate_doc_links_and_members(
    ctx: TaskContext,
    doc: ManagedDocRow,
    *,
    strict: bool,
    slug_cache: dict[str, frozenset[str]],
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
    vfs_exists_cache: dict[str, bool],
    dir_files_cache: dict[str, tuple[str, ...]],
    precomputed_own_types: Optional[dict[str, SymbolNode]] = None,
    direct_member_hits: Optional[frozenset[tuple[str, str, str]]] = None,
    sql_file_syms: Optional[dict[str, tuple[tuple[str, str, str, str], ...]]] = None,
    parsed_meta: Optional[_ParsedDocMeta] = None,
) -> list[DocValidationIssue]:
    issues: list[DocValidationIssue] = []
    if doc.status in ("deprecated", "archived"):
        return issues
    meta = parsed_meta if parsed_meta is not None else _parse_doc_meta(doc)

    def _check_link_target(raw_target: str, line_no: int, snippet: str) -> None:
        if _is_host_absolute(raw_target, snippet):
            issues.append(
                DocValidationIssue(
                    file_path=doc.file_path,
                    line=line_no,
                    category=DocCheckCategory.D3_BROKEN_LINK_OR_ANCHOR,
                    severity=DocIssueSeverity.ERROR,
                    message=f"連結禁止使用主機絕對路徑或 file:///: '{snippet or raw_target}'",
                    fix_hint="請改用相對於當前文檔的相對路徑（不含 file:/// 或主機絕對前綴）。",
                )
            )
            return

        path_part, has_hash, anchor = raw_target.partition("#")
        resolved, target_exists, decoded_is_abs = _resolve_link_path_with_unquote(
            ctx.vfs, doc.file_path, path_part, vfs_exists_cache
        )
        if decoded_is_abs:
            issues.append(
                DocValidationIssue(
                    file_path=doc.file_path,
                    line=line_no,
                    category=DocCheckCategory.D3_BROKEN_LINK_OR_ANCHOR,
                    severity=DocIssueSeverity.ERROR,
                    message=f"連結禁止使用主機絕對路徑或 file:///: '{snippet or raw_target}'",
                    fix_hint="請改用相對於當前文檔的相對路徑（不含 file:/// 或主機絕對前綴）。",
                )
            )
            return
        if resolved is None:
            issues.append(
                DocValidationIssue(
                    file_path=doc.file_path,
                    line=line_no,
                    category=DocCheckCategory.D3_BROKEN_LINK_OR_ANCHOR,
                    severity=DocIssueSeverity.ERROR,
                    message=f"相對連結超出工作區邊界: '{raw_target}'",
                    fix_hint="請修正相對路徑層級。",
                )
            )
            return

        if not target_exists:
            issues.append(
                DocValidationIssue(
                    file_path=doc.file_path,
                    line=line_no,
                    category=DocCheckCategory.D3_BROKEN_LINK_OR_ANCHOR,
                    severity=DocIssueSeverity.ERROR,
                    message=f"相對連結目標不存在: '{raw_target}'",
                    fix_hint=f"目標檔案 '{resolved}' 不存在，請更新或移除該連結。",
                )
            )
            return

        if has_hash and anchor:
            ext = _posix_ext_lower(resolved)
            if ext in _MD_EXTS:
                decoded_anchor = unquote(anchor).strip().lower()
                slugs = _read_heading_slugs_cached(ctx.vfs, resolved, slug_cache)
                if decoded_anchor not in slugs and anchor.lower() not in slugs:
                    issues.append(
                        DocValidationIssue(
                            file_path=doc.file_path,
                            line=line_no,
                            category=DocCheckCategory.D3_BROKEN_LINK_OR_ANCHOR,
                            severity=DocIssueSeverity.ERROR,
                            message=f"相對連結標題錨點不存在: '{raw_target}'",
                            fix_hint=f"請核對 '{resolved}' 現有章節 GFM Slug 並更新 #{anchor}。",
                        )
                    )
            elif not _LINE_ANCHOR_RE.match(anchor) and "://" not in resolved:
                if sql_file_syms is not None and resolved in sql_file_syms:
                    found_sym = _symbol_exists_in_sql_file(sql_file_syms[resolved], anchor)
                else:
                    nodes = _query_file_symbols_cached(ctx, resolved, file_sym_cache)
                    found_sym = _symbol_exists_in_file(nodes, anchor)
                if not found_sym:
                    issues.append(
                        DocValidationIssue(
                            file_path=doc.file_path,
                            line=line_no,
                            category=DocCheckCategory.D4_BROKEN_SYMBOL_ANCHOR,
                            severity=DocIssueSeverity.ERROR,
                            message=f"連結指定之源碼符號不存在: '{raw_target}'",
                            fix_hint=f"請核對 '{resolved}' 現有符號並更新 #{anchor}。",
                        )
                    )

    for rel_doc in meta.related_docs:
        _check_link_target(rel_doc, 1, "")

    if precomputed_own_types is not None:
        own_types = precomputed_own_types
    else:
        source_paths = meta.source_paths
        own_types = (
            _collect_scoped_own_types(ctx, source_paths, file_sym_cache, vfs_exists_cache, dir_files_cache)
            if source_paths
            else {}
        )
    d4_sev = DocIssueSeverity.ERROR if strict else DocIssueSeverity.WARN

    for prefix, member_head, line_no in meta.backtick_refs:
        if direct_member_hits is not None and (doc.file_path, prefix, member_head) in direct_member_hits:
            continue
        if not own_types:
            continue
        type_node = own_types.get(prefix)
        if type_node is None:
            continue
        if not _type_has_member_with_inheritance(
            ctx, type_node, member_head, file_sym_cache, ancestor_cache, sql_file_syms
        ):
            issues.append(
                DocValidationIssue(
                    file_path=doc.file_path,
                    line=line_no,
                    category=DocCheckCategory.D4_STALE_MEMBER_REF,
                    severity=d4_sev,
                    message=f"source_paths 綁定型別 '{prefix}' 下已不存在成員 '{member_head}'",
                    fix_hint="若該成員已更名或遷移，請同步更新文檔正文描述。",
                )
            )
    for target_expr, snippet, line_no in meta.link_refs:
        _check_link_target(target_expr, line_no, snippet)

    return issues


def _collect_doc_anchor_files(
    ctx: TaskContext,
    managed_rows: Sequence[ManagedDocRow],
    vfs_exists_cache: dict[str, bool],
    parsed_meta_by_doc: dict[str, _ParsedDocMeta],
) -> list[str]:
    """Collect code files explicitly targeted by #Symbol anchors in source_paths or Markdown links."""
    needed: list[str] = []
    seen: set[str] = set()

    def _add(rel: str) -> None:
        if rel and rel not in seen:
            seen.add(rel)
            needed.append(rel)

    def _collect_link_file(doc_path: str, raw_target: str, snippet: str) -> None:
        if _is_host_absolute(raw_target, snippet):
            return
        path_part, has_hash, anchor = raw_target.partition("#")
        if not (has_hash and anchor):
            return
        resolved, target_exists, decoded_is_abs = _resolve_link_path_with_unquote(
            ctx.vfs, doc_path, path_part, vfs_exists_cache
        )
        if decoded_is_abs or not target_exists or resolved is None or "://" in resolved:
            return
        ext = _posix_ext_lower(resolved)
        if ext in _MD_EXTS or _LINE_ANCHOR_RE.match(anchor):
            return
        _add(resolved)

    for doc in managed_rows:
        if doc.status in ("deprecated", "archived"):
            continue
        meta = parsed_meta_by_doc[doc.file_path]
        for _raw_sp, uri, rel_path, sym_anchor, is_abs in meta.norm_source_paths:
            if not is_abs and sym_anchor and not _LINE_ANCHOR_RE.match(sym_anchor) and uri and rel_path:
                if _vfs_exists_safe(ctx.vfs, uri, vfs_exists_cache):
                    _add(rel_path)
        for rel_doc in meta.related_docs:
            _collect_link_file(doc.file_path, rel_doc, "")
        for target_expr, snippet, _line_no in meta.link_refs:
            _collect_link_file(doc.file_path, target_expr, snippet)
    return needed


def _prewarm_demand_driven_sql(
    ctx: TaskContext,
    repo: KdbRepository,
    managed_rows: Sequence[ManagedDocRow],
    doc_backtick_refs: dict[str, tuple[tuple[str, str], ...]],
    parsed_meta_by_doc: dict[str, _ParsedDocMeta],
    *,
    indexed_files: frozenset[str],
    indexed_dirs: frozenset[str],
    type_files_by_name: dict[str, tuple[str, ...]],
    anchor_files: Sequence[str],
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
    vfs_exists_cache: dict[str, bool],
    vfs_is_dir_cache: dict[str, Optional[bool]],
    dir_files_cache: dict[str, tuple[str, ...]],
    trust_indexed_paths: bool = False,
) -> tuple[dict[str, dict[str, SymbolNode]], frozenset[tuple[str, str, str]], dict[str, tuple[tuple[str, str, str, str], ...]]]:
    """Optional demand-driven D4 prewarm when repo exposes local symbol lookup hooks."""
    sql_files: list[str] = []
    seen_sql: set[str] = set()
    ast_files: list[str] = []
    seen_ast: set[str] = set()

    def _add_sql(fp: str) -> None:
        if fp and fp not in seen_sql:
            seen_sql.add(fp)
            sql_files.append(fp)

    def _add_ast(fp: str) -> None:
        if fp and fp not in seen_ast:
            seen_ast.add(fp)
            ast_files.append(fp)

    for afp in anchor_files:
        if afp in indexed_files:
            _add_sql(afp)
        elif trust_indexed_paths:
            file_sym_cache[afp] = ()
        else:
            _add_ast(afp)

    doc_sp_entries: dict[str, tuple[tuple[str, str, bool], ...]] = {}
    for doc in managed_rows:
        if doc.status in ("deprecated", "archived"):
            continue
        refs = doc_backtick_refs.get(doc.file_path, ())
        if not refs:
            continue
        ref_names = {p for p, _ in refs}
        entries: list[tuple[str, str, bool]] = []
        for _raw_sp, uri, rel_path, _anchor, is_abs in parsed_meta_by_doc[doc.file_path].norm_source_paths:
            if is_abs or not uri or not rel_path or not _vfs_exists_safe(ctx.vfs, uri, vfs_exists_cache):
                continue
            is_dir = _vfs_is_dir_safe(ctx.vfs, uri, vfs_is_dir_cache)
            if is_dir is None:
                continue
            entries.append((uri, rel_path, is_dir))
            if not is_dir:
                if rel_path in indexed_files:
                    if any(rel_path in type_files_by_name.get(t, ()) for t in ref_names):
                        _add_sql(rel_path)
                elif trust_indexed_paths:
                    file_sym_cache[rel_path] = ()
                else:
                    _add_ast(rel_path)
            else:
                prefix = rel_path.rstrip("/")
                if prefix in indexed_dirs:
                    pref_slash = f"{prefix}/" if prefix else ""
                    for tname in ref_names:
                        for tfp in type_files_by_name.get(tname, ()):
                            if not pref_slash or tfp.startswith(pref_slash):
                                _add_sql(tfp)
                elif not trust_indexed_paths:
                    for child_rel in _list_dir_files_cached(ctx.vfs, uri, prefix, dir_files_cache):
                        _add_ast(child_rel)
        doc_sp_entries[doc.file_path] = tuple(entries)

    sql_file_syms = repo.load_file_symbol_index(sql_files) if sql_files else {}
    if ast_files:
        _batch_query_file_symbols(ctx, ast_files, file_sym_cache)

    return _resolve_sql_hits_and_ast_ancestors(
        ctx,
        repo,
        managed_rows,
        doc_backtick_refs,
        doc_sp_entries,
        indexed_files=indexed_files,
        indexed_dirs=indexed_dirs,
        type_files_by_name=type_files_by_name,
        sql_file_syms=sql_file_syms,
        file_sym_cache=file_sym_cache,
        ancestor_cache=ancestor_cache,
        dir_files_cache=dir_files_cache,
        trust_indexed_paths=trust_indexed_paths,
    )


def _resolve_sql_hits_and_ast_ancestors(
    ctx: TaskContext,
    repo: KdbRepository,
    managed_rows: Sequence[ManagedDocRow],
    doc_backtick_refs: dict[str, tuple[tuple[str, str], ...]],
    doc_sp_entries: dict[str, tuple[tuple[str, str, bool], ...]],
    *,
    indexed_files: frozenset[str],
    indexed_dirs: frozenset[str],
    type_files_by_name: dict[str, tuple[str, ...]],
    sql_file_syms: dict[str, tuple[tuple[str, str, str, str], ...]],
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
    dir_files_cache: dict[str, tuple[str, ...]],
    trust_indexed_paths: bool = False,
) -> tuple[dict[str, dict[str, SymbolNode]], frozenset[tuple[str, str, str]], dict[str, tuple[tuple[str, str, str, str], ...]]]:
    """Resolve direct member hits from optional local symbol tables and batch-traverse remaining types."""
    member_pair_cache: dict[str, frozenset[tuple[str, str]]] = {}

    def _member_pairs(fp: str) -> frozenset[tuple[str, str]]:
        cached = member_pair_cache.get(fp)
        if cached is not None:
            return cached
        if fp in sql_file_syms:
            res = frozenset((name, fqn) for _sid, name, fqn, _kind in sql_file_syms[fp])
        elif fp in file_sym_cache:
            res = frozenset((n.name, n.fqn) for n in file_sym_cache[fp])
        else:
            res = frozenset()
        member_pair_cache[fp] = res
        return res

    doc_own_types: dict[str, dict[str, SymbolNode]] = {}
    direct_hits: set[tuple[str, str, str]] = set()
    pending_ast_types: list[tuple[str, str, str, str, str]] = []
    verify_files: list[str] = []
    seen_verify: set[str] = set()

    for doc in managed_rows:
        if doc.status in ("deprecated", "archived"):
            continue
        doc_own_types[doc.file_path] = {}
        refs = doc_backtick_refs.get(doc.file_path, ())
        if not refs:
            continue
        ref_names = {p for p, _ in refs}
        own_sql: dict[str, tuple[str, str, str, str]] = {}
        dir_counts: dict[str, list[tuple[str, str, str, str]]] = {}
        for uri, rel_path, is_dir in doc_sp_entries.get(doc.file_path, ()):
            if not is_dir:
                if rel_path in indexed_files:
                    for sid, name, fqn, kind in sql_file_syms.get(rel_path, ()):
                        if name in ref_names and kind in _TYPE_KINDS:
                            own_sql[name] = (sid, rel_path, name, fqn)
                else:
                    for n in file_sym_cache.get(rel_path, ()):
                        if n.name in ref_names and n.kind.lower() in _TYPE_KINDS:
                            own_sql[n.name] = (n.id, rel_path, n.name, n.fqn)
            else:
                prefix = rel_path.rstrip("/")
                if prefix in indexed_dirs:
                    pref_slash = f"{prefix}/" if prefix else ""
                    for tname in ref_names:
                        for tfp in type_files_by_name.get(tname, ()):
                            if not pref_slash or tfp.startswith(pref_slash):
                                for sid, name, fqn, kind in sql_file_syms.get(tfp, ()):
                                    if name == tname and kind in _TYPE_KINDS:
                                        dir_counts.setdefault(tname, []).append((sid, tfp, name, fqn))
                elif not trust_indexed_paths:
                    for child_rel in _list_dir_files_cached(ctx.vfs, uri, prefix, dir_files_cache):
                        for n in file_sym_cache.get(child_rel, ()):
                            if n.name in ref_names and n.kind.lower() in _TYPE_KINDS:
                                dir_counts.setdefault(n.name, []).append((n.id, child_rel, n.name, n.fqn))
        for tname, matches in dir_counts.items():
            if tname not in own_sql and len(matches) == 1:
                own_sql[tname] = matches[0]

        for prefix, member_head in refs:
            entry = own_sql.get(prefix)
            if entry is None:
                continue
            sid, tfp, _tname, tfqn = entry
            mpairs = _member_pairs(tfp)
            if (member_head, f"{tfqn}.{member_head}") in mpairs or (member_head, f"{tfqn}::{member_head}") in mpairs:
                direct_hits.add((doc.file_path, prefix, member_head))
            else:
                pending_ast_types.append((doc.file_path, prefix, sid, tfp, tfqn))
                if (not trust_indexed_paths or tfp not in indexed_files) and tfp not in file_sym_cache and tfp not in seen_verify:
                    seen_verify.add(tfp)
                    verify_files.append(tfp)

    if verify_files:
        _batch_query_file_symbols(ctx, verify_files, file_sym_cache)

    needed_types: list[SymbolNode] = []
    seen_type_ids: set[str] = set()
    for doc_path, prefix, sid, tfp, tfqn in pending_ast_types:
        matched: Optional[SymbolNode] = None
        if tfp in file_sym_cache:
            nodes = file_sym_cache.get(tfp, ())
            matched = next((n for n in nodes if n.id == sid), None)
            if matched is None:
                matched = next((n for n in nodes if n.name == prefix and n.kind.lower() in _TYPE_KINDS), None)
        elif tfp in indexed_files:
            matched = SymbolNode(
                id=sid,
                name=prefix,
                scope_path=(),
                fqn=tfqn,
                kind="class",
                language="",
                span=_ZERO_SPAN,
            )
        if matched is not None:
            doc_own_types[doc_path][prefix] = matched
            if matched.id not in seen_type_ids:
                seen_type_ids.add(matched.id)
                needed_types.append(matched)

    if needed_types:
        _batch_traverse_ancestors(ctx, needed_types, ancestor_cache)
        anc_sql_files: list[str] = []
        seen_anc_sql: set[str] = set()
        anc_ast_files: list[str] = []
        seen_anc_ast: set[str] = set()
        for chain in ancestor_cache.values():
            for t_node in chain:
                anc_fp = _strip_leading_dot_slash(t_node.file_path)
                if not anc_fp:
                    continue
                if anc_fp in indexed_files:
                    if anc_fp not in sql_file_syms and anc_fp not in seen_anc_sql:
                        seen_anc_sql.add(anc_fp)
                        anc_sql_files.append(anc_fp)
                elif anc_fp not in file_sym_cache and anc_fp not in seen_anc_ast:
                    seen_anc_ast.add(anc_fp)
                    anc_ast_files.append(anc_fp)
        if anc_sql_files:
            sql_file_syms.update(repo.load_file_symbol_index(anc_sql_files))
        if anc_ast_files:
            _batch_query_file_symbols(ctx, anc_ast_files, file_sym_cache)

    return (doc_own_types, frozenset(direct_hits), sql_file_syms)


def _prewarm_phase1_resolve_fast_path(
    ctx: TaskContext,
    managed_rows: Sequence[ManagedDocRow],
    parsed_meta_by_doc: dict[str, _ParsedDocMeta],
    doc_backtick_refs: dict[str, tuple[tuple[str, str], ...]],
    type_files_by_name: dict[str, tuple[str, ...]],
    type_nodes_by_file: dict[str, tuple[SymbolNode, ...]],
    anchor_files: Sequence[str],
    *,
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
    vfs_exists_cache: dict[str, bool],
    vfs_is_dir_cache: dict[str, Optional[bool]],
) -> tuple[dict[str, dict[str, SymbolNode]], frozenset[tuple[str, str, str]], dict[str, tuple[tuple[str, str, str, str], ...]]]:
    """Use Phase-1 type nodes + AST_RESOLVE_REF so only unresolved/inherited misses load full file symbols."""
    doc_own_types: dict[str, dict[str, SymbolNode]] = {}
    ref_bindings: list[tuple[str, str, str, SymbolNode]] = []
    resolve_queries: list[tuple[str, str, str, str]] = []

    for doc in managed_rows:
        if doc.status in ("deprecated", "archived"):
            continue
        refs = doc_backtick_refs.get(doc.file_path, ())
        if not refs:
            doc_own_types[doc.file_path] = {}
            continue
        ref_names = {p for p, _ in refs}
        own_types: dict[str, SymbolNode] = {}
        dir_counts: dict[str, list[SymbolNode]] = {}
        for _raw_sp, uri, rel_path, _anchor, is_abs in parsed_meta_by_doc[doc.file_path].norm_source_paths:
            if is_abs or not uri or not rel_path or not _vfs_exists_safe(ctx.vfs, uri, vfs_exists_cache):
                continue
            is_dir = _vfs_is_dir_safe(ctx.vfs, uri, vfs_is_dir_cache)
            if is_dir is False:
                for n in type_nodes_by_file.get(rel_path, ()):
                    if n.name in ref_names:
                        own_types[n.name] = n
            elif is_dir is True:
                prefix = rel_path.rstrip("/")
                pref_slash = f"{prefix}/" if prefix else ""
                for tname in ref_names:
                    for tfp in type_files_by_name.get(tname, ()):
                        if not pref_slash or tfp.startswith(pref_slash):
                            for n in type_nodes_by_file.get(tfp, ()):
                                if n.name == tname:
                                    dir_counts.setdefault(tname, []).append(n)
        for tname, matches in dir_counts.items():
            if tname not in own_types and len(matches) == 1:
                own_types[tname] = matches[0]
        doc_own_types[doc.file_path] = own_types
        for prefix, member_head in refs:
            t_node = own_types.get(prefix)
            if t_node is None:
                continue
            t_fp = _strip_leading_dot_slash(t_node.file_path)
            sep = "::" if t_node.language in ("cpp", "c") else "."
            ref_bindings.append((doc.file_path, prefix, member_head, t_node))
            resolve_queries.append((t_fp, t_node.fqn, sep, member_head))

    resolved_keys, _rpc_ok = _batch_resolve_direct_members(ctx, resolve_queries)
    direct_hits: set[tuple[str, str, str]] = set()
    needed_files: list[str] = list(anchor_files)
    seen_files: set[str] = set(anchor_files)
    needed_types: list[SymbolNode] = []
    seen_type_ids: set[str] = set()

    for doc_path, prefix, member_head, t_node in ref_bindings:
        t_fp = _strip_leading_dot_slash(t_node.file_path)
        if (t_fp, t_node.fqn, member_head) in resolved_keys:
            direct_hits.add((doc_path, prefix, member_head))
            continue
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
    return (doc_own_types, frozenset(direct_hits), {})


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


def _prewarm_docs_ast_caches(
    ctx: TaskContext,
    repo: KdbRepository,
    managed_rows: Sequence[ManagedDocRow],
    parsed_meta_by_doc: dict[str, _ParsedDocMeta],
    *,
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
    vfs_exists_cache: dict[str, bool],
    dir_files_cache: dict[str, tuple[str, ...]],
    trust_indexed_paths: bool = False,
) -> tuple[dict[str, dict[str, SymbolNode]], frozenset[tuple[str, str, str]], dict[str, tuple[tuple[str, str, str, str], ...]]]:
    """Pre-collect referenced files/types via batched AST RPCs (or optional repo symbol hooks if present)."""
    vfs_is_dir_cache: dict[str, Optional[bool]] = {}
    indexed_files: frozenset[str] = frozenset()
    indexed_dirs: frozenset[str] = frozenset()
    try:
        list_indexed = repo.list_indexed_files
    except AttributeError:
        list_indexed = None
    if list_indexed is not None:
        indexed_files = list_indexed()
    if indexed_files:
        indexed_dirs = _build_indexed_dir_prefixes(indexed_files)
    if trust_indexed_paths and indexed_files:
        for fp in indexed_files:
            uri_fp = f"project://{fp}"
            vfs_exists_cache[uri_fp] = True
            vfs_is_dir_cache[uri_fp] = False
        for d_pfx in indexed_dirs:
            uri_dir = f"project://{d_pfx}"
            vfs_exists_cache[uri_dir] = True
            vfs_is_dir_cache[uri_dir] = True

    anchor_files = _collect_doc_anchor_files(ctx, managed_rows, vfs_exists_cache, parsed_meta_by_doc)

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

    has_type_lookup = False
    type_files_by_name: dict[str, tuple[str, ...]] = {}
    try:
        find_type_files = repo.find_type_files_by_names
    except AttributeError:
        find_type_files = None
    if find_type_files is not None:
        has_type_lookup = True
        if all_ref_types:
            type_files_by_name = find_type_files(tuple(sorted(all_ref_types)))

    try:
        load_file_syms = repo.load_file_symbol_index
    except AttributeError:
        load_file_syms = None

    if has_type_lookup and load_file_syms is not None and indexed_files:
        return _prewarm_demand_driven_sql(
            ctx,
            repo,
            managed_rows,
            doc_backtick_refs,
            parsed_meta_by_doc,
            indexed_files=indexed_files,
            indexed_dirs=indexed_dirs,
            type_files_by_name=type_files_by_name,
            anchor_files=anchor_files,
            file_sym_cache=file_sym_cache,
            ancestor_cache=ancestor_cache,
            vfs_exists_cache=vfs_exists_cache,
            vfs_is_dir_cache=vfs_is_dir_cache,
            dir_files_cache=dir_files_cache,
            trust_indexed_paths=trust_indexed_paths,
        )

    needed_files: list[str] = list(anchor_files)
    seen_files: set[str] = set(anchor_files)

    def _add_file(rel: str) -> None:
        if rel and rel not in seen_files:
            seen_files.add(rel)
            needed_files.append(rel)

    use_type_filter = has_type_lookup and bool(type_files_by_name)
    if not use_type_filter and all_ref_types:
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

    for doc in managed_rows:
        if doc.status in ("deprecated", "archived"):
            continue
        ref_names = {p for p, _ in doc_backtick_refs.get(doc.file_path, ())}
        if not ref_names:
            continue
        for _raw_sp, uri, rel_path, _anchor, is_abs in parsed_meta_by_doc[doc.file_path].norm_source_paths:
            if is_abs or not uri or not rel_path or not _vfs_exists_safe(ctx.vfs, uri, vfs_exists_cache):
                continue
            is_dir = _vfs_is_dir_safe(ctx.vfs, uri, vfs_is_dir_cache)
            if is_dir is None:
                continue
            if not is_dir:
                if not use_type_filter or any(rel_path in type_files_by_name.get(t, ()) for t in ref_names):
                    _add_file(rel_path)
            else:
                prefix = rel_path.rstrip("/")
                if use_type_filter:
                    pref_slash = f"{prefix}/" if prefix else ""
                    for tname in ref_names:
                        for tfp in type_files_by_name.get(tname, ()):
                            if not pref_slash or tfp.startswith(pref_slash):
                                _add_file(tfp)
                else:
                    for child_rel in _list_dir_files_cached(ctx.vfs, uri, prefix, dir_files_cache):
                        _add_file(child_rel)

    if needed_files:
        with prof_scope(ctx, "Kdb/PrewarmFileSymbols"):
            _batch_query_file_symbols(ctx, needed_files, file_sym_cache)

    doc_own_types: dict[str, dict[str, SymbolNode]] = {}
    needed_types: list[SymbolNode] = []
    seen_type_ids: set[str] = set()
    for doc in managed_rows:
        if doc.status in ("deprecated", "archived"):
            continue
        pmeta = parsed_meta_by_doc[doc.file_path]
        ref_names = {p for p, _ in doc_backtick_refs.get(doc.file_path, ())}
        if use_type_filter:
            own_types: dict[str, SymbolNode] = {}
            dir_counts: dict[str, list[SymbolNode]] = {}
            for _raw_sp, uri, rel_path, _anchor, is_abs in pmeta.norm_source_paths:
                if is_abs or not uri or not rel_path or not _vfs_exists_safe(ctx.vfs, uri, vfs_exists_cache):
                    continue
                is_dir = _vfs_is_dir_safe(ctx.vfs, uri, vfs_is_dir_cache)
                if is_dir is False:
                    for n in file_sym_cache.get(rel_path, ()):
                        if n.name in ref_names and n.kind.lower() in _TYPE_KINDS:
                            own_types[n.name] = n
                elif is_dir is True:
                    prefix = rel_path.rstrip("/")
                    pref_slash = f"{prefix}/" if prefix else ""
                    for tname in ref_names:
                        for tfp in type_files_by_name.get(tname, ()):
                            if not pref_slash or tfp.startswith(pref_slash):
                                for n in file_sym_cache.get(tfp, ()):
                                    if n.name == tname and n.kind.lower() in _TYPE_KINDS:
                                        dir_counts.setdefault(tname, []).append(n)
            for tname, matches in dir_counts.items():
                if tname not in own_types and len(matches) == 1:
                    own_types[tname] = matches[0]
        else:
            own_types = (
                _collect_scoped_own_types(ctx, pmeta.source_paths, file_sym_cache, vfs_exists_cache, dir_files_cache)
                if pmeta.source_paths
                else {}
            )
        doc_own_types[doc.file_path] = own_types
        if not own_types:
            continue
        for prefix, _member in doc_backtick_refs.get(doc.file_path, ()):
            t_node = own_types.get(prefix)
            if t_node is not None and t_node.id not in seen_type_ids:
                seen_type_ids.add(t_node.id)
                needed_types.append(t_node)

    _prewarm_ancestor_file_symbols(ctx, needed_types, file_sym_cache, ancestor_cache)
    return (doc_own_types, frozenset(), {})


_RACY_CLEAN_WINDOW_NS: Final[int] = 2_000_000_000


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


def _run_docs_check_core(
    ctx: TaskContext | _ProbeTaskContext,
    repo: KdbRepository,
    *,
    path_prefix: Optional[str] = None,
    path_prefixes: Sequence[str] = (),
    strict: bool = False,
    stamp_watermark: bool = True,
    trust_indexed_paths: bool = False,
    max_rendered_issues: int = 25,
) -> tuple[DocsCheckOutput, set[str]]:
    """Run deterministic D1-D4 checks over managed_docs and stamp last_docs_check_gen if full & clean."""
    with prof_scope(ctx, "Kdb/DocsCheckLoadMeta"):
        if path_prefixes:
            managed_rows, unmanaged_count = repo.load_managed_doc_rows(path_prefixes=path_prefixes)
        else:
            managed_rows, unmanaged_count = repo.load_managed_doc_rows(path_prefix=path_prefix)
        wms = repo.read_watermarks()
        ast_gen = int(wms.get(WM_ACKED_AST_GEN, "0") or 0)
        total_docs = len(managed_rows)
        ctx.report_progress(
            ProgressEvent(
                phase="docs_check",
                completed=0,
                total=total_docs,
                message=f"Checked 0/{total_docs} managed docs",
            )
        )

        slug_cache: dict[str, frozenset[str]] = {}
        file_sym_cache: dict[str, tuple[SymbolNode, ...]] = {}
        ancestor_cache: dict[str, tuple[SymbolNode, ...]] = {}
        vfs_exists_cache: dict[str, bool] = {}
        dir_files_cache: dict[str, tuple[str, ...]] = {}

        parsed_meta_by_doc: dict[str, _ParsedDocMeta] = {
            doc.file_path: _parse_doc_meta(doc) for doc in managed_rows if doc.status not in ("deprecated", "archived")
        }

    with prof_scope(ctx, "Kdb/DocsCheckPrewarmAst"):
        doc_own_types, direct_member_hits, sql_file_syms = _prewarm_docs_ast_caches(
            ctx,
            repo,
            managed_rows,
            parsed_meta_by_doc,
            file_sym_cache=file_sym_cache,
            ancestor_cache=ancestor_cache,
            vfs_exists_cache=vfs_exists_cache,
            dir_files_cache=dir_files_cache,
            trust_indexed_paths=trust_indexed_paths,
        )

    all_issues: list[DocValidationIssue] = []
    checked = 0
    last_reported = 0
    with prof_scope(ctx, "Kdb/DocsCheckValidateLoop"):
        for doc in managed_rows:
            pmeta = parsed_meta_by_doc.get(doc.file_path)
            all_issues.extend(
                _validate_single_doc(
                    ctx,
                    doc,
                    file_sym_cache=file_sym_cache,
                    vfs_exists_cache=vfs_exists_cache,
                    sql_file_syms=sql_file_syms,
                    parsed_meta=pmeta,
                )
            )
            all_issues.extend(
                _validate_doc_links_and_members(
                    ctx,
                    doc,
                    strict=strict,
                    slug_cache=slug_cache,
                    file_sym_cache=file_sym_cache,
                    ancestor_cache=ancestor_cache,
                    vfs_exists_cache=vfs_exists_cache,
                    dir_files_cache=dir_files_cache,
                    precomputed_own_types=doc_own_types.get(doc.file_path),
                    direct_member_hits=direct_member_hits,
                    sql_file_syms=sql_file_syms,
                    parsed_meta=pmeta,
                )
            )
            checked += 1
            if checked - last_reported >= _DOCS_CHECK_PROGRESS_BATCH or checked == total_docs:
                ctx.report_progress(
                    ProgressEvent(
                        phase="docs_check",
                        completed=checked,
                        total=total_docs,
                        message=f"Checked {checked}/{total_docs} managed docs",
                    )
                )
                last_reported = checked

    err_cnt = sum(1 for i in all_issues if i.severity == DocIssueSeverity.ERROR)
    warn_cnt = sum(1 for i in all_issues if i.severity == DocIssueSeverity.WARN)
    stamped = False
    if stamp_watermark and not path_prefix and not path_prefixes:
        if err_cnt == 0:
            repo.stamp_docs_check_gen(ast_gen)
            stamped = True
        else:
            repo.stamp_docs_check_gen(0)

    ast_touched_files: set[str] = set(file_sym_cache.keys())
    for chain in ancestor_cache.values():
        for t_node in chain:
            if t_node.file_path:
                ast_touched_files.add(_strip_leading_dot_slash(t_node.file_path))
    for own_map in doc_own_types.values():
        for t_node in own_map.values():
            if t_node.file_path:
                ast_touched_files.add(_strip_leading_dot_slash(t_node.file_path))

    report = DocsCheckOutput(
        ast_generation=ast_gen,
        checked_managed_count=len(managed_rows),
        unmanaged_count=unmanaged_count,
        error_count=err_cnt,
        warn_count=warn_cnt,
        watermark_stamped=stamped,
        issues=tuple(all_issues),
        max_rendered_issues=max_rendered_issues,
    )
    return (report, ast_touched_files)


def run_docs_check(
    ctx: TaskContext,
    repo: KdbRepository,
    *,
    path_prefix: Optional[str] = None,
    path_prefixes: Sequence[str] = (),
    strict: bool = False,
    stamp_watermark: bool = True,
    trust_indexed_paths: bool = False,
    max_rendered_issues: int = 25,
) -> DocsCheckOutput:
    """Run deterministic D1-D4 checks over managed_docs and stamp last_docs_check_gen if full & clean."""
    report, _ = _run_docs_check_core(
        ctx,
        repo,
        path_prefix=path_prefix,
        path_prefixes=path_prefixes,
        strict=strict,
        stamp_watermark=stamp_watermark,
        trust_indexed_paths=trust_indexed_paths,
        max_rendered_issues=max_rendered_issues,
    )
    return report


def run_docs_check_with_probes(
    ctx: TaskContext,
    repo: KdbRepository,
    *,
    path_prefixes: Sequence[str] = (),
    strict: bool = False,
    stamp_watermark: bool = False,
    trust_indexed_paths: bool = True,
    max_rendered_issues: int = 25,
    kdb_db_gen: int = 0,
    ast_sync_ok: bool = False,
    ast_total_symbols: int = 0,
    ast_total_edges: int = 0,
    space_ids: tuple[str, ...] = (),
    space_merkles: tuple[tuple[str, str], ...] = (),
    covered_space_files: Optional[Mapping[str, tuple[int, int]]] = None,
) -> tuple[DocsCheckOutput, Optional[DocsCheckCacheEntry]]:
    """Run D1-D4 checks while recording all VFS/AST probes for bounded instance-level caching."""
    probe_ctx = _ProbeTaskContext(ctx)
    report, ast_touched_files = _run_docs_check_core(
        probe_ctx,
        repo,
        path_prefixes=path_prefixes,
        strict=strict,
        stamp_watermark=stamp_watermark,
        trust_indexed_paths=trust_indexed_paths,
        max_rendered_issues=max_rendered_issues,
    )
    if (
        not ast_sync_ok
        or not probe_ctx.rpc_ok
        or not probe_ctx.vfs.vfs_read_ok
        or report.ast_generation <= 0
        or kdb_db_gen <= 0
    ):
        return (report, None)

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
            return (report, None)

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
    entry = DocsCheckCacheEntry(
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
    return (report, entry)
