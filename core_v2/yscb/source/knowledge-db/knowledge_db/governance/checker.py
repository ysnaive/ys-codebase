"""Deterministic D1-D4 managed document consistency checker with zero-false-positive scoping."""

from __future__ import annotations

from collections.abc import Sequence
import json
from pathlib import PurePosixPath
import re
from typing import Final, Optional
from urllib.parse import unquote

from core.surface.sdk import ScopedVfs, TaskContext, YscbError
from yscb.ast.sdk import (
    AST_QUERY_NODES_REF,
    AST_TRAVERSE_EDGES_REF,
    EdgeKind,
    QueryNodesInput,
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
from ..store.repository import KdbRepository
from ..store.schema import WM_ACKED_AST_GEN
from .gfm import extract_markdown_heading_slugs

_WIN_ABS_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z]:[/\\]")
_LINE_ANCHOR_RE: Final[re.Pattern[str]] = re.compile(r"^L\d+(?:-L?\d+)?$")
_TYPE_KINDS: Final[frozenset[str]] = frozenset(
    {"class", "struct", "interface", "enum", "type_alias", "trait", "protocol"}
)
_MD_EXTS: Final[frozenset[str]] = frozenset({".md", ".markdown"})


def _vfs_exists_safe(vfs: ScopedVfs, uri: str) -> bool:
    try:
        return vfs.exists(uri)
    except (YscbError, ValueError):
        return False


def _parse_json_str_list(raw: str) -> tuple[str, ...]:
    if not raw:
        return ()
    try:
        val = json.loads(raw)
    except json.JSONDecodeError:
        return ()
    if not isinstance(val, list):
        return ()
    return tuple(str(x) for x in val if isinstance(x, str))


def _parse_doc_refs(raw: str) -> tuple[dict[str, object], ...]:
    if not raw:
        return ()
    try:
        val = json.loads(raw)
    except json.JSONDecodeError:
        return ()
    if not isinstance(val, list):
        return ()
    return tuple(item for item in val if isinstance(item, dict))


def _is_host_absolute(target_expr: str, snippet: str) -> bool:
    low_t = target_expr.strip().lower()
    low_s = snippet.lower()
    if "file:///" in low_t or "file:///" in low_s:
        return True
    if target_expr.startswith("/") or _WIN_ABS_RE.match(target_expr):
        return True
    return False


def _normalize_rel_path(doc_file_path: str, raw_target: str) -> Optional[str]:
    clean = raw_target.strip().replace("\\", "/")
    if not clean or clean.startswith("#"):
        return doc_file_path
    if "://" in clean:
        return clean
    base_dir = PurePosixPath(doc_file_path).parent
    joined = (base_dir / clean).as_posix()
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
    except Exception:
        cache[target_path] = frozenset()
        return frozenset()
    slugs = extract_markdown_heading_slugs(raw)
    cache[target_path] = slugs
    return slugs


def _query_file_symbols_cached(
    ctx: TaskContext,
    rel_path: str,
    cache: dict[str, tuple[SymbolNode, ...]],
) -> tuple[SymbolNode, ...]:
    if rel_path in cache:
        return cache[rel_path]
    res = ctx.call(
        AST_QUERY_NODES_REF,
        QueryNodesInput(files=(rel_path,), include_markup=False, limit=0),
    )
    nodes = res.value.nodes if (res.ok and res.value is not None) else ()
    cache[rel_path] = nodes
    return nodes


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


def _collect_scoped_own_types(
    ctx: TaskContext,
    source_paths: Sequence[str],
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
) -> dict[str, SymbolNode]:
    """Collect explicit single-file types and unambiguous directory-unique types for D4 scoping."""
    own_types: dict[str, SymbolNode] = {}
    dir_type_counts: dict[str, list[SymbolNode]] = {}

    for raw_sp in source_paths:
        uri, rel_path, _anchor = _normalize_source_path_entry(raw_sp)
        if not uri or not rel_path:
            continue
        if not _vfs_exists_safe(ctx.vfs, uri):
            continue
        try:
            st = ctx.vfs.stat(uri)
        except Exception:
            continue
        if not st.is_dir:
            nodes = _query_file_symbols_cached(ctx, rel_path, file_sym_cache)
            for n in nodes:
                if n.kind.lower() in _TYPE_KINDS:
                    own_types[n.name] = n
        else:
            prefix = rel_path.rstrip("/")
            for child_uri in ctx.vfs.iter_entries(uri, recursive=True):
                try:
                    c_st = ctx.vfs.stat(child_uri)
                except Exception:
                    continue
                if c_st.is_dir:
                    continue
                child_rel = child_uri.rel_path.lstrip("/")
                if not child_rel.startswith(prefix):
                    continue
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
) -> bool:
    """Check if member_name exists on type_node or any ancestor reached via AST_TRAVERSE_EDGES_REF."""
    if type_node.id in ancestor_cache:
        chain_types = ancestor_cache[type_node.id]
    else:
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
        chain_types = tuple(seen.values())
        ancestor_cache[type_node.id] = chain_types

    for t_node in chain_types:
        file_nodes = _query_file_symbols_cached(ctx, t_node.file_path, file_sym_cache)
        expected_scope = (*t_node.scope_path, t_node.name)
        exact_dot = f"{t_node.fqn}.{member_name}"
        exact_col = f"{t_node.fqn}::{member_name}"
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
    strict: bool,
    slug_cache: dict[str, frozenset[str]],
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
) -> list[DocValidationIssue]:
    issues: list[DocValidationIssue] = []

    for msg in _parse_json_str_list(doc.header_issues_json):
        issues.append(
            DocValidationIssue(
                file_path=doc.file_path,
                line=1,
                category=DocCheckCategory.D1_HEADER_SCHEMA,
                severity=DocIssueSeverity.ERROR,
                message=msg,
                fix_hint="請於頂部 YAML Frontmatter 補齊 target、doc_type 與 status (draft | active | deprecated | archived)。",
            )
        )

    if doc.status in ("deprecated", "archived"):
        return issues

    source_paths = _parse_json_str_list(doc.source_paths_json)
    for sp in source_paths:
        path_part, _, sym_anchor = sp.partition("#")
        norm_sp = path_part.strip().replace("\\", "/")
        if not norm_sp:
            continue
        if _is_host_absolute(norm_sp, ""):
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
        uri, rel_path, sym_anchor = _normalize_source_path_entry(sp)
        if not uri or not _vfs_exists_safe(ctx.vfs, uri):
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
            nodes = _query_file_symbols_cached(ctx, rel_path, file_sym_cache)
            if not _symbol_exists_in_file(nodes, sym_anchor):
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


def _validate_doc_links_and_members(
    ctx: TaskContext,
    doc: ManagedDocRow,
    *,
    strict: bool,
    slug_cache: dict[str, frozenset[str]],
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    ancestor_cache: dict[str, tuple[SymbolNode, ...]],
) -> list[DocValidationIssue]:
    issues: list[DocValidationIssue] = []
    if doc.status in ("deprecated", "archived"):
        return issues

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
        resolved = _normalize_rel_path(doc.file_path, path_part)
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

        uri = _to_vfs_uri(resolved)
        if not _vfs_exists_safe(ctx.vfs, uri):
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
            ext = PurePosixPath(resolved).suffix.lower()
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
                nodes = _query_file_symbols_cached(ctx, resolved, file_sym_cache)
                if not _symbol_exists_in_file(nodes, anchor):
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

    for rel_doc in _parse_json_str_list(doc.related_docs_json):
        _check_link_target(rel_doc, 1, "")

    source_paths = _parse_json_str_list(doc.source_paths_json)
    own_types = _collect_scoped_own_types(ctx, source_paths, file_sym_cache) if source_paths else {}
    d4_sev = DocIssueSeverity.ERROR if strict else DocIssueSeverity.WARN

    for ref in _parse_doc_refs(doc.doc_refs_json):
        target_expr = str(ref.get("target_expr", "") or "").strip()
        snippet = str(ref.get("snippet", "") or "").strip()
        line_no = int(str(ref.get("line", 1) or 1))
        if not target_expr:
            continue
        if snippet.startswith("`"):
            if "." not in target_expr or not own_types:
                continue
            prefix, member = target_expr.split(".", 1)
            member_head = member.split(".", 1)[0]
            type_node = own_types.get(prefix)
            if type_node is None or not member_head:
                continue
            if not _type_has_member_with_inheritance(ctx, type_node, member_head, file_sym_cache, ancestor_cache):
                issues.append(
                    DocValidationIssue(
                        file_path=doc.file_path,
                        line=line_no,
                        category=DocCheckCategory.D4_STALE_MEMBER_REF,
                        severity=d4_sev,
                        message=f"source_paths 綁定型別 '{prefix}' 下已不存在成員 '{member_head}'",
                        fix_hint=f"若該成員已更名或遷移，請同步更新文檔正文描述。",
                    )
                )
        elif snippet.startswith("[") or snippet.startswith("!["):
            _check_link_target(target_expr, line_no, snippet)

    return issues


def run_docs_check(
    ctx: TaskContext,
    repo: KdbRepository,
    *,
    path_prefix: Optional[str] = None,
    strict: bool = False,
    stamp_watermark: bool = True,
) -> DocsCheckOutput:
    """Run deterministic D1-D4 checks over managed_docs and stamp last_docs_check_gen if full & clean."""
    managed_rows, unmanaged_count = repo.load_managed_doc_rows(path_prefix=path_prefix)
    summary = repo.read_summary("")
    ast_gen = int(summary.watermarks.get(WM_ACKED_AST_GEN, "0") or 0)

    slug_cache: dict[str, frozenset[str]] = {}
    file_sym_cache: dict[str, tuple[SymbolNode, ...]] = {}
    ancestor_cache: dict[str, tuple[SymbolNode, ...]] = {}

    all_issues: list[DocValidationIssue] = []
    for doc in managed_rows:
        all_issues.extend(
            _validate_single_doc(
                ctx,
                doc,
                strict=strict,
                slug_cache=slug_cache,
                file_sym_cache=file_sym_cache,
                ancestor_cache=ancestor_cache,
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
            )
        )

    err_cnt = sum(1 for i in all_issues if i.severity == DocIssueSeverity.ERROR)
    warn_cnt = sum(1 for i in all_issues if i.severity == DocIssueSeverity.WARN)
    stamped = False
    if stamp_watermark and not path_prefix and err_cnt == 0:
        repo.stamp_docs_check_gen(ast_gen)
        stamped = True

    return DocsCheckOutput(
        ast_generation=ast_gen,
        checked_managed_count=len(managed_rows),
        unmanaged_count=unmanaged_count,
        error_count=err_cnt,
        warn_count=warn_cnt,
        watermark_stamped=stamped,
        issues=tuple(all_issues),
    )
