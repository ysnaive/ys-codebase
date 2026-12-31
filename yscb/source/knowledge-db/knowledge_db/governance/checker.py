"""Deterministic D1-D4 managed document consistency checker with zero-false-positive scoping."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import re
from typing import Final, Optional
from urllib.parse import unquote

from core.surface.sdk import ProgressEvent, ScopedVfs, TaskContext, YscbError
from yscb.ast.sdk import SymbolNode
from yscb.knowledge_db.sdk import (
    DocCheckCategory,
    DocIssueSeverity,
    DocsCheckOutput,
    DocValidationIssue,
)

from .._prof import prof_scope
from ..store.models import ManagedDocRow
from ..store.repository import KdbRepository, parse_json_str_tuple
from ..store.schema import WM_ACKED_AST_GEN
from .ast_adapter import (
    ParsedDocMeta,
    _build_indexed_dir_prefixes,
    _collect_scoped_own_types,
    _normalize_source_path_entry,
    _posix_ext_lower,
    _prewarm_docs_ast_caches,
    _query_file_symbols_cached,
    _strip_leading_dot_slash,
    _symbol_exists_in_file,
    _type_has_member_with_inheritance,
    _vfs_exists_safe,
)
from .gfm import extract_markdown_heading_slugs
from .probe_cache import (
    DocsCheckCacheEntry,
    _ProbeTaskContext,
    build_docs_check_cache_entry,
    revalidate_docs_check_cache_entry,
)

_WIN_DRIVE_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z]:(?!//)")
_LINE_ANCHOR_RE: Final[re.Pattern[str]] = re.compile(r"^L\d+(?:-L?\d+)?$")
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
_DOCS_CHECK_PROGRESS_BATCH: Final[int] = 32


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


def _is_raw_host_absolute(candidate: str) -> bool:
    s = candidate.strip()
    if not s:
        return False
    if s.startswith("/") or s.startswith("\\\\"):
        return True
    if _WIN_DRIVE_RE.match(s):
        return True
    if s.lower().startswith("file://"):
        return True
    return False


def _extract_snippet_link_destination(snippet: str) -> str:
    idx = snippet.rfind("](")
    if idx < 0:
        return ""
    tail = snippet[idx + 2 :].lstrip()
    if not tail:
        return ""
    if tail.startswith("<"):
        end = tail.find(">")
        return tail[1:end].strip() if end > 0 else tail[1:].strip()
    end_paren = tail.find(")")
    raw_dest = tail[:end_paren] if end_paren >= 0 else tail
    parts = raw_dest.strip().split(None, 1)
    return parts[0] if parts else ""


def _is_host_absolute(target_expr: str, snippet: str) -> bool:
    if _is_raw_host_absolute(target_expr):
        return True
    if snippet:
        dest = _extract_snippet_link_destination(snippet)
        if dest and _is_raw_host_absolute(dest):
            return True
    return False


def _parse_backtick_member_ref(target_expr: str) -> tuple[str, str]:
    if _is_filename_or_path_expr(target_expr):
        return ("", "")
    if "::" in target_expr:
        prefix, member = target_expr.split("::", 1)
        member_head = member.split("::", 1)[0].split(".", 1)[0]
        return (prefix, member_head) if (prefix and member_head) else ("", "")
    if "." in target_expr:
        prefix, member = target_expr.split(".", 1)
        member_head = member.split(".", 1)[0].split("::", 1)[0]
        return (prefix, member_head) if (prefix and member_head) else ("", "")
    return ("", "")


def _parse_doc_meta(doc: ManagedDocRow) -> ParsedDocMeta:
    source_paths = parse_json_str_tuple(doc.source_paths_json)
    related_docs = parse_json_str_tuple(doc.related_docs_json)
    doc_refs = _parse_doc_refs(doc.doc_refs_json)
    norm_sps: list[tuple[str, str, str, str, bool]] = []
    for raw_sp in source_paths:
        path_part, _, _ = raw_sp.partition("#")
        raw_path_clean = path_part.strip()
        if not raw_path_clean:
            continue
        if _is_host_absolute(raw_path_clean, ""):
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
            prefix, member_head = _parse_backtick_member_ref(target_expr)
            if prefix and member_head:
                raw_ln = ref.get("line")
                line_no = raw_ln if type(raw_ln) is int else int(str(raw_ln or 1))
                bt_refs.append((prefix, member_head, line_no))
        elif ch0 == "[" or snippet.startswith("!["):
            raw_ln = ref.get("line")
            line_no = raw_ln if type(raw_ln) is int else int(str(raw_ln or 1))
            lnk_refs.append((target_expr, snippet, line_no))
    return ParsedDocMeta(
        source_paths=source_paths,
        related_docs=related_docs,
        norm_source_paths=tuple(norm_sps),
        backtick_refs=tuple(bt_refs),
        link_refs=tuple(lnk_refs),
    )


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


def _validate_single_doc(
    ctx: TaskContext,
    doc: ManagedDocRow,
    *,
    file_sym_cache: dict[str, tuple[SymbolNode, ...]],
    vfs_exists_cache: dict[str, bool],
    parsed_meta: Optional[ParsedDocMeta] = None,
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
    vfs_exists_cache: dict[str, bool],
    dir_files_cache: dict[str, tuple[str, ...]],
    precomputed_own_types: Optional[dict[str, tuple[SymbolNode, ...]]] = None,
    direct_member_hits: Optional[frozenset[tuple[str, str, str]]] = None,
    parsed_meta: Optional[ParsedDocMeta] = None,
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

    for rel_doc in meta.related_docs:
        _check_link_target(rel_doc, 1, "")

    if precomputed_own_types is not None:
        own_types = precomputed_own_types
    else:
        own_types = (
            _collect_scoped_own_types(ctx, meta.source_paths, file_sym_cache, vfs_exists_cache, dir_files_cache)
            if meta.source_paths
            else {}
        )
    d4_sev = DocIssueSeverity.ERROR if strict else DocIssueSeverity.WARN

    for prefix, member_head, line_no in meta.backtick_refs:
        if direct_member_hits is not None and (doc.file_path, prefix, member_head) in direct_member_hits:
            continue
        if not own_types:
            continue
        type_nodes = own_types.get(prefix)
        if not type_nodes:
            continue
        if not any(
            _type_has_member_with_inheritance(ctx, type_node, member_head, file_sym_cache, ancestor_cache)
            for type_node in type_nodes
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
    parsed_meta_by_doc: dict[str, ParsedDocMeta],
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


def _run_docs_check_core(
    ctx: TaskContext | _ProbeTaskContext,
    repo: KdbRepository,
    *,
    path_prefixes: Sequence[str] = (),
    strict: bool = False,
    stamp_watermark: bool = True,
    trust_indexed_paths: bool = False,
    max_rendered_issues: int = 25,
) -> tuple[DocsCheckOutput, set[str]]:
    """Run deterministic D1-D4 checks over managed_docs and stamp last_docs_check_gen if full & clean."""
    with prof_scope(ctx, "Kdb/DocsCheckLoadMeta"):
        managed_rows, unmanaged_count = repo.load_managed_doc_rows(path_prefixes=path_prefixes)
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

        parsed_meta_by_doc: dict[str, ParsedDocMeta] = {
            doc.file_path: _parse_doc_meta(doc) for doc in managed_rows if doc.status not in ("deprecated", "archived")
        }

    with prof_scope(ctx, "Kdb/DocsCheckPrewarmAst"):
        vfs_is_dir_cache: dict[str, Optional[bool]] = {}
        if trust_indexed_paths:
            try:
                list_indexed = repo.list_indexed_files
            except AttributeError:
                list_indexed = None
            if list_indexed is not None:
                indexed_files = list_indexed()
                if indexed_files:
                    for fp in indexed_files:
                        uri_fp = f"project://{fp}"
                        vfs_exists_cache[uri_fp] = True
                        vfs_is_dir_cache[uri_fp] = False
                    for d_pfx in _build_indexed_dir_prefixes(indexed_files):
                        uri_dir = f"project://{d_pfx}"
                        vfs_exists_cache[uri_dir] = True
                        vfs_is_dir_cache[uri_dir] = True
        anchor_files = _collect_doc_anchor_files(ctx, managed_rows, vfs_exists_cache, parsed_meta_by_doc)
        doc_own_types, direct_member_hits = _prewarm_docs_ast_caches(
            ctx,
            managed_rows,
            parsed_meta_by_doc,
            anchor_files,
            file_sym_cache=file_sym_cache,
            ancestor_cache=ancestor_cache,
            vfs_exists_cache=vfs_exists_cache,
            vfs_is_dir_cache=vfs_is_dir_cache,
            dir_files_cache=dir_files_cache,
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
    if stamp_watermark and not path_prefixes:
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
        for t_nodes in own_map.values():
            for t_node in t_nodes:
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
    entry = build_docs_check_cache_entry(
        ctx,
        probe_ctx,
        report,
        ast_touched_files,
        kdb_db_gen=kdb_db_gen,
        ast_sync_ok=ast_sync_ok,
        ast_total_symbols=ast_total_symbols,
        ast_total_edges=ast_total_edges,
        space_ids=space_ids,
        space_merkles=space_merkles,
        covered_space_files=covered_space_files,
    )
    return (report, entry)


__all__: Final[tuple[str, ...]] = (
    "DocsCheckCacheEntry",
    "revalidate_docs_check_cache_entry",
    "run_docs_check",
    "run_docs_check_with_probes",
)
