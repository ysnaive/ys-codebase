"""Space-key predicates, JSON detail/import codecs, and SQL-row <-> Linker DTO projections."""

from __future__ import annotations

from collections.abc import Sequence
import hashlib
import json
from typing import Final, Optional

from .grammar_registry import normalize_space_id
from .link_types import (
    LinkFileRecord,
    LinkRawEdge,
    LinkSymbolHeader,
    ResolvedEdgeRow,
)
from .models import (
    CallableDetail,
    EdgeKind,
    FileSymbolGraph,
    ImportSpec,
    ResolutionStatus,
    SectionDetail,
    Span,
    SymbolDetail,
    SymbolNode,
    TypeDetail,
    ValueDetail,
    detail_to_dict,
)

LINK_SYM_COLS: Final[str] = (
    "symbol_id, file_path, parent_id, name, fqn, scope_json, kind, language, "
    "is_code_domain, visibility, is_exported, is_partial, "
    "start_byte, end_byte, start_line, start_col, end_line, end_col, detail_json"
)
TYPE_KINDS_STORE: Final[frozenset[str]] = frozenset({"class", "struct", "interface", "enum", "type_alias", "union"})
TYPE_KINDS_SQL: Final[str] = "('class','struct','interface','enum','type_alias','union')"


def _escape_sql_glob(text: str) -> str:
    """Escape SQLite GLOB metacharacters (*, ?, [) so space keys match literally."""
    return "".join(f"[{ch}]" if ch in ("*", "?", "[") else ch for ch in text)


def build_space_key_match(spaces: Sequence[str], col_expr: str = "space_key") -> tuple[str, tuple[object, ...]]:
    """Build SQL predicate matching normalized exact space IDs and '/name' union spaces."""
    parts: list[str] = []
    params: list[object] = []
    for sp in spaces:
        norm = normalize_space_id(sp)
        if norm.startswith("/"):
            parts.append(f"({col_expr} = ? OR {col_expr} GLOB ?)")
            params.extend((norm, f"*{_escape_sql_glob(norm)}"))
        else:
            parts.append(f"{col_expr} = ?")
            params.append(norm)
    return (" OR ".join(parts), tuple(params))


def space_key_matches_targets(space_key: str, target_spaces: Sequence[str]) -> bool:
    """Return True if normalized space_key matches any exact or '/name' union space target."""
    norm_key = normalize_space_id(space_key)
    for sp in target_spaces:
        norm_t = normalize_space_id(sp)
        if norm_key == norm_t:
            return True
        if norm_t.startswith("/") and norm_key.endswith(norm_t):
            return True
    return False


def expand_union_target_spaces(
    target_spaces: Sequence[str],
    configured_spaces: Sequence[str],
) -> tuple[str, ...]:
    """Expand '/name' union targets to matching configured owned spaces unless '/name' is directly configured."""
    cfg_norm = tuple(normalize_space_id(s) for s in configured_spaces)
    cfg_set = frozenset(cfg_norm)
    out: list[str] = []
    seen: set[str] = set()
    for sp in target_spaces:
        norm = normalize_space_id(sp)
        if norm.startswith("/") and norm not in cfg_set:
            matched = [c for c in cfg_norm if c != norm and c.endswith(norm)]
            if matched:
                for m in matched:
                    if m not in seen:
                        seen.add(m)
                        out.append(m)
                continue
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return tuple(out)


def build_space_filter_clause(
    spaces: Sequence[str],
    file_path_col: str,
) -> tuple[str, tuple[object, ...]]:
    """Build an M:N file_spaces EXISTS predicate supporting exact and '/name' union space IDs."""
    if not spaces:
        return ("", ())
    cond, params = build_space_key_match(spaces, "fs.space_key")
    return (
        f"EXISTS (SELECT 1 FROM file_spaces fs WHERE fs.file_path = {file_path_col} AND ({cond}))",
        params,
    )


def encode_detail_json(detail: Optional[SymbolDetail]) -> Optional[str]:
    """Serialize role-typed SymbolDetail to compact JSON string."""
    doc = detail_to_dict(detail)
    if doc is None:
        return None
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=False)


def decode_detail_json(raw: Optional[str]) -> Optional[SymbolDetail]:
    """Deserialize compact JSON string back into typed SymbolDetail."""
    if not raw:
        return None
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        return None
    dk = doc.get("detail_kind")
    if dk == "callable":
        return CallableDetail(
            signature=str(doc.get("signature", "")),
            return_type=str(doc.get("return_type", "")),
            arg_count=int(doc.get("arg_count", 0)),
            visibility=str(doc.get("visibility", "public")),
            modifiers=tuple(str(x) for x in doc.get("modifiers", ())),
            decorators=tuple(str(x) for x in doc.get("decorators", ())),
        )
    if dk == "type":
        return TypeDetail(
            signature=str(doc.get("signature", "")),
            bases=tuple(str(x) for x in doc.get("bases", ())),
            visibility=str(doc.get("visibility", "public")),
            modifiers=tuple(str(x) for x in doc.get("modifiers", ())),
            decorators=tuple(str(x) for x in doc.get("decorators", ())),
        )
    if dk == "value":
        return ValueDetail(
            type_expr=str(doc.get("type_expr", "")),
            visibility=str(doc.get("visibility", "public")),
            modifiers=tuple(str(x) for x in doc.get("modifiers", ())),
        )
    if dk == "section":
        return SectionDetail(level=int(doc.get("level", 1)))
    return None


def encode_imports_json(imports: Sequence[ImportSpec]) -> str:
    """Serialize L0 ImportSpec sequence into files.raw_imports_json."""
    items = [
        {
            "a": imp.local_alias,
            "t": imp.target_expr,
            "r": imp.relative_level,
            "f": list(imp.flags),
            "s": [
                imp.span.start_byte, imp.span.end_byte,
                imp.span.start_line, imp.span.start_col,
                imp.span.end_line, imp.span.end_col,
            ],
        }
        for imp in imports
    ]
    return json.dumps(items, separators=(",", ":"), ensure_ascii=False)


def decode_imports_json(raw: str) -> tuple[ImportSpec, ...]:
    """Deserialize files.raw_imports_json back into ImportSpec tuple."""
    if not raw:
        return ()
    data = json.loads(raw)
    if not isinstance(data, list):
        return ()
    out: list[ImportSpec] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        sp_raw = item.get("s", [0, 0, 1, 0, 1, 0])
        sp = Span(int(sp_raw[0]), int(sp_raw[1]), int(sp_raw[2]), int(sp_raw[3]), int(sp_raw[4]), int(sp_raw[5]))
        out.append(
            ImportSpec(
                local_alias=str(item.get("a", "")),
                target_expr=str(item.get("t", "")),
                span=sp,
                relative_level=int(item.get("r", 0)),
                flags=tuple(str(x) for x in item.get("f", ())),
            )
        )
    return tuple(out)


def edge_fingerprint(rows: Sequence[ResolvedEdgeRow]) -> str:
    """Compute canonical SHA-256 fingerprint of a file's resolved edge rows for diff-only writeback."""
    payload = [
        (
            1 if r.is_synthetic else 0,
            r.edge_ord,
            r.target_ord,
            r.source_id,
            r.target_id,
            r.target_file,
            r.edge_kind.value,
            1 if r.is_code_edge else 0,
            r.target_expr,
            r.arg_count,
            r.resolution_status.value,
            r.span.start_byte,
            r.span.end_byte,
            r.span.start_line,
            r.span.start_col,
            r.span.end_line,
            r.span.end_col,
            r.snippet,
        )
        for r in rows
    ]
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def graph_to_link_record(
    graph: FileSymbolGraph,
    space_key: str,
    is_code_domain: bool,
    partial_modifier: str,
) -> LinkFileRecord:
    """Convert an L0 FileSymbolGraph into an in-memory LinkFileRecord."""
    headers: list[LinkSymbolHeader] = []
    exported_set = set(graph.exported_names)

    def _walk(nodes: tuple[SymbolNode, ...], parent_id: Optional[str]) -> None:
        for nd in nodes:
            vis = "public"
            mods: tuple[str, ...] = ()
            arg_cnt: Optional[int] = None
            t_expr = ""
            bases: tuple[str, ...] = ()
            if isinstance(nd.detail, CallableDetail):
                vis, mods, arg_cnt = nd.detail.visibility, nd.detail.modifiers, nd.detail.arg_count
            elif isinstance(nd.detail, TypeDetail):
                vis, mods, bases = nd.detail.visibility, nd.detail.modifiers, nd.detail.bases
            elif isinstance(nd.detail, ValueDetail):
                vis, mods, t_expr = nd.detail.visibility, nd.detail.modifiers, nd.detail.type_expr
            is_exp = (parent_id is None) and (("exported" in mods) or (nd.name in exported_set))
            is_part = bool(partial_modifier) and (partial_modifier in mods)
            headers.append(
                LinkSymbolHeader(
                    symbol_id=nd.id,
                    file_path=graph.file_path,
                    parent_id=parent_id,
                    name=nd.name,
                    fqn=nd.fqn,
                    scope_path=nd.scope_path,
                    kind=nd.kind,
                    language=graph.language,
                    is_code_domain=is_code_domain,
                    visibility=vis,
                    is_exported=is_exp,
                    is_partial=is_part,
                    span=nd.span,
                    arg_count=arg_cnt,
                    type_expr=t_expr,
                    bases=bases,
                    modifiers=mods,
                )
            )
            if nd.children:
                _walk(nd.children, nd.id)

    _walk(graph.root_nodes, None)
    return LinkFileRecord(
        file_path=graph.file_path,
        space_key=space_key,
        language=graph.language,
        is_code_domain=is_code_domain,
        is_barrel=graph.is_barrel,
        decl_sig_hash=graph.decl_sig_hash,
        exported_names=graph.exported_names,
        imports=graph.imports,
        symbols=tuple(headers),
        raw_edges=(),
        outgoing_edges=graph.outgoing_edges,
    )


def row_to_link_symbol_header(r: Sequence[object]) -> LinkSymbolHeader:
    """Decode one LINK_SYM_COLS SQLite row into an immutable LinkSymbolHeader."""
    det = decode_detail_json(str(r[18]) if r[18] is not None else None)
    arg_cnt = det.arg_count if isinstance(det, CallableDetail) else None
    t_expr = det.type_expr if isinstance(det, ValueDetail) else ""
    bases = det.bases if isinstance(det, TypeDetail) else ()
    mods = det.modifiers if isinstance(det, (CallableDetail, TypeDetail, ValueDetail)) else ()
    sp = Span(
        int(str(r[12])), int(str(r[13])), int(str(r[14])),
        int(str(r[15])), int(str(r[16])), int(str(r[17])),
    )
    return LinkSymbolHeader(
        symbol_id=str(r[0]), file_path=str(r[1]),
        parent_id=str(r[2]) if r[2] is not None else None,
        name=str(r[3]), fqn=str(r[4]),
        scope_path=tuple(str(x) for x in json.loads(str(r[5]))),
        kind=str(r[6]), language=str(r[7]),
        is_code_domain=bool(r[8]), visibility=str(r[9]),
        is_exported=bool(r[10]), is_partial=bool(r[11]),
        span=sp, arg_count=arg_cnt, type_expr=t_expr, bases=bases, modifiers=mods,
    )


def assemble_link_file_records(
    file_rows: Sequence[Sequence[object]],
    sym_rows: Sequence[Sequence[object]],
    edge_rows: Sequence[Sequence[object]],
) -> tuple[dict[str, LinkFileRecord], dict[str, str]]:
    """Assemble LinkFileRecords and existing edge fingerprints from queried file/symbol/edge rows."""
    syms_by_file: dict[str, list[LinkSymbolHeader]] = {}
    for r in sym_rows:
        hdr = row_to_link_symbol_header(r)
        syms_by_file.setdefault(hdr.file_path, []).append(hdr)

    raw_edges_by_file: dict[str, list[LinkRawEdge]] = {}
    existing_resolved_by_file: dict[str, list[ResolvedEdgeRow]] = {}
    for r in edge_rows:
        sf = str(r[0])
        is_syn = bool(r[1])
        e_ord = int(r[2])
        t_ord = int(r[3])
        sp = Span(int(r[12]), int(r[13]), int(r[14]), int(r[15]), int(r[16]), int(r[17]))
        ek = EdgeKind(str(r[7]))
        rs = ResolutionStatus(str(r[11]))
        arg_c = int(r[10]) if r[10] is not None else None
        existing_resolved_by_file.setdefault(sf, []).append(
            ResolvedEdgeRow(
                sf, is_syn, e_ord, t_ord, str(r[4]),
                str(r[5]) if r[5] is not None else None,
                str(r[6]) if r[6] is not None else None,
                ek, bool(r[8]), str(r[9]), arg_c, rs, sp, str(r[18]),
            )
        )
        if not is_syn and t_ord == 0:
            raw_edges_by_file.setdefault(sf, []).append(
                LinkRawEdge(e_ord, str(r[4]), str(r[9]), ek, bool(r[8]), sp, arg_c, str(r[18]))
            )

    records: dict[str, LinkFileRecord] = {}
    for fr in file_rows:
        fp = str(fr[0])
        records[fp] = LinkFileRecord(
            file_path=fp, space_key=str(fr[1]), language=str(fr[2]),
            is_code_domain=bool(fr[3]), is_barrel=bool(fr[4]), decl_sig_hash=str(fr[5]),
            exported_names=tuple(str(x) for x in json.loads(str(fr[6]))),
            imports=decode_imports_json(str(fr[7])),
            symbols=tuple(syms_by_file.get(fp, ())),
            raw_edges=tuple(raw_edges_by_file.get(fp, ())),
        )
    prev_fps = {fp: edge_fingerprint(rows) for fp, rows in existing_resolved_by_file.items()}
    return (records, prev_fps)


def append_file_symbol_rows(
    sym_rows: list[tuple[object, ...]],
    graph: FileSymbolGraph,
    is_code_int: int,
    partial_modifier: str,
    *,
    inserted_ids: Optional[set[str]] = None,
) -> None:
    """Append synthetic __file__ row and flattened SymbolNode rows for one FileSymbolGraph."""
    fp = graph.file_path
    file_sym_id = f"{fp}::__file__"
    slash_idx = fp.rfind("/")
    base_name = fp[slash_idx + 1 :] if slash_idx >= 0 else fp
    if inserted_ids is not None:
        inserted_ids.add(file_sym_id)
    sym_rows.append(
        (
            file_sym_id, fp, None, base_name, "__file__", "[]", "file", graph.language,
            is_code_int, "public", 0, 0, 0, 0, 1, 0, 1, 0, 1,
            graph.module_doc_summary, graph.semantic_hash, None,
        )
    )
    exported_set = set(graph.exported_names) if graph.exported_names else None

    def _collect(nodes: tuple[SymbolNode, ...], parent_id: Optional[str]) -> None:
        for nd in nodes:
            vis = "public"
            mods: tuple[str, ...] = ()
            det = nd.detail
            if isinstance(det, (CallableDetail, TypeDetail, ValueDetail)):
                vis, mods = det.visibility, det.modifiers
            is_exp = (
                1
                if (
                    parent_id is None
                    and (("exported" in mods) or (exported_set is not None and nd.name in exported_set))
                )
                else 0
            )
            is_part = 1 if (partial_modifier and partial_modifier in mods) else 0
            if inserted_ids is not None:
                inserted_ids.add(nd.id)
            sp = nd.span
            scope_json = (
                json.dumps(list(nd.scope_path), separators=(",", ":"), ensure_ascii=False)
                if nd.scope_path
                else "[]"
            )
            sym_rows.append(
                (
                    nd.id, fp, parent_id, nd.name, nd.fqn, scope_json, nd.kind, nd.language,
                    is_code_int, vis, is_exp, is_part,
                    sp.start_byte, sp.end_byte, sp.start_line, sp.start_col, sp.end_line, sp.end_col, sp.line_count,
                    nd.doc_summary, nd.semantic_hash, encode_detail_json(det),
                )
            )
            if nd.children:
                _collect(nd.children, nd.id)

    _collect(graph.root_nodes, None)
