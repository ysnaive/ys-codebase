"""Query ranking, bottom-up ancestor collapse for ast.find, and import/type_expr ref helpers."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
import re
from types import MappingProxyType
from typing import Final, Optional

from core.surface.sdk.advanced import SnapshotReader

from .models import EdgeKind, RelationEdge, ResolutionStatus, Span, SymbolNode
from .store import SQLITE_IN_CHUNK_SIZE, iter_chunks

_TYPE_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"\w+")


@dataclass(frozen=True, slots=True)
class RefIndexCache:
    """Immutable snapshot-keyed inverted index for import_bindings and type_expr references."""

    cache_key: tuple[int, int, str]
    imp_by_target: Mapping[str, tuple[tuple[str, str, str], ...]]
    file_sym_by_path: Mapping[str, str]
    type_by_token: Mapping[str, tuple[tuple[str, str, int, int, int, int, int, int, str], ...]]


def build_ref_index_cache(reader: SnapshotReader, cache_key: tuple[int, int, str]) -> RefIndexCache:
    """Build an immutable inverted index over import_bindings, file symbols, and type_expr rows."""
    imp_acc: dict[str, list[tuple[str, str, str]]] = {}
    for row in reader.query_all(
        "SELECT source_file, local_alias, target_expr, target_ids_json "
        "FROM import_bindings WHERE target_ids_json IS NOT NULL AND target_ids_json != '[]'"
    ):
        raw_tids = str(row[3] or "")
        if not raw_tids or raw_tids == "[]":
            continue
        try:
            t_ids = json.loads(raw_tids)
        except json.JSONDecodeError:
            continue
        if not isinstance(t_ids, list) or not t_ids:
            continue
        rec = (str(row[0]), str(row[1] or ""), str(row[2] or ""))
        for tid in t_ids:
            if isinstance(tid, str) and tid:
                imp_acc.setdefault(tid, []).append(rec)

    file_sym_map: dict[str, str] = {}
    for row in reader.query_all("SELECT file_path, symbol_id FROM symbols WHERE kind = 'file'"):
        fp = str(row[0])
        if fp not in file_sym_map:
            file_sym_map[fp] = str(row[1])

    type_acc: dict[str, list[tuple[str, str, int, int, int, int, int, int, str]]] = {}
    for r in reader.query_all(
        "SELECT s.symbol_id, s.file_path, s.start_byte, s.end_byte, s.start_line, s.start_col, "
        "s.end_line, s.end_col, s.detail_json "
        "FROM symbols s WHERE +s.is_code_domain = 1 AND instr(s.detail_json, '\"type_expr\"') > 0"
    ):
        try:
            detail = json.loads(str(r[8] or "{}"))
        except json.JSONDecodeError:
            continue
        t_expr = str(detail.get("type_expr", "") or "")
        if not t_expr:
            continue
        tokens = set(_TYPE_TOKEN_RE.findall(t_expr))
        if not tokens:
            continue
        t_rec = (
            str(r[0]),
            str(r[1]),
            int(str(r[2])),
            int(str(r[3])),
            int(str(r[4])),
            int(str(r[5])),
            int(str(r[6])),
            int(str(r[7])),
            t_expr,
        )
        for tok in tokens:
            if len(tok) >= 2:
                type_acc.setdefault(tok, []).append(t_rec)

    return RefIndexCache(
        cache_key=cache_key,
        imp_by_target=MappingProxyType({k: tuple(v) for k, v in imp_acc.items()}),
        file_sym_by_path=MappingProxyType(file_sym_map),
        type_by_token=MappingProxyType({k: tuple(v) for k, v in type_acc.items()}),
    )

_TOP_CONTAINER_KINDS: Final[frozenset[str]] = frozenset(
    {"class", "interface", "struct", "enum", "type_alias", "function", "trait", "protocol", "module"}
)
_TYPE_REF_SEED_KINDS: Final[frozenset[str]] = frozenset(
    {"class", "interface", "struct", "enum", "type_alias", "trait", "protocol"}
)
_PLURAL_KIND: Final[dict[str, str]] = {
    "class": "classes",
    "property": "properties",
    "method": "methods",
    "field": "fields",
    "function": "functions",
    "constant": "constants",
}


def _format_collapsed_counts(counts: Counter[str]) -> str:
    parts: list[str] = []
    for k in sorted(counts.keys()):
        n = counts[k]
        label = k if n == 1 else _PLURAL_KIND.get(k, f"{k}s")
        parts.append(f"{n} {label}")
    return "+" + ", ".join(parts)


def rank_and_collapse_find_nodes(
    nodes: Sequence[SymbolNode],
    *,
    parent_by_id: Mapping[str, Optional[str]],
    query: str,
    collapse: bool,
) -> tuple[tuple[SymbolNode, ...], tuple[tuple[str, str], ...]]:
    """Rank matched nodes (exact > prefix > substring, top-level > member) and collapse leaf children under matched parents."""
    if not nodes:
        return ((), ())

    collapsed_by_parent: dict[str, Counter[str]] = {}
    kept: list[SymbolNode]
    if collapse:
        by_id = {n.id: n for n in nodes}
        # Track which matched nodes have at least one matched descendant
        has_matched_child: set[str] = set()
        for n in nodes:
            pid = parent_by_id.get(n.id)
            if pid and pid in by_id:
                has_matched_child.add(pid)

        kept = []
        for n in nodes:
            # Leaf match whose parent is also matched -> fold up into parent's summary
            pid = parent_by_id.get(n.id)
            if pid and pid in by_id and n.id not in has_matched_child:
                collapsed_by_parent.setdefault(pid, Counter())[n.kind] += 1
            else:
                kept.append(n)
    else:
        kept = list(nodes)

    q_low = query.strip().lower()

    def _sort_key(n: SymbolNode) -> tuple[int, int, str, int, int, str]:
        if q_low:
            n_low = n.name.lower()
            if n_low == q_low:
                match_tier = 0
            elif n_low.startswith(q_low):
                match_tier = 1
            else:
                match_tier = 2
            kind_tier = 0 if n.kind in _TOP_CONTAINER_KINDS else 1
        else:
            match_tier = 0
            kind_tier = 0
        return (match_tier, kind_tier, n.file_path, n.span.start_line, n.span.start_byte, n.id)

    kept.sort(key=_sort_key)
    if collapsed_by_parent:
        by_id_notes = {n.id: n for n in kept}
        ordered_pids = sorted(
            collapsed_by_parent.keys(),
            key=lambda pid: (
                by_id_notes[pid].file_path,
                by_id_notes[pid].span.start_line,
                by_id_notes[pid].span.start_byte,
                pid,
            )
            if pid in by_id_notes
            else ("", 0, 0, pid),
        )
        notes = tuple(
            (pid, _format_collapsed_counts(collapsed_by_parent[pid]))
            for pid in ordered_pids
            if collapsed_by_parent[pid]
        )
    else:
        notes = ()
    return (tuple(kept), notes)


def query_import_and_type_refs(
    reader: SnapshotReader,
    seed_nodes: Sequence[SymbolNode],
    *,
    include_imports: bool,
    include_type_refs: bool,
    sp_clause: str,
    sp_extra: tuple[object, ...],
    ref_index: Optional[RefIndexCache] = None,
    allowed_files: Optional[frozenset[str]] = None,
) -> tuple[list[tuple[str, RelationEdge]], set[str]]:
    """Discover extra incoming symbol-level import_bindings and type_expr references for seed nodes."""
    extra_edges: list[tuple[str, RelationEdge]] = []
    extra_source_ids: set[str] = set()
    seed_by_id = {s.id: s for s in seed_nodes}
    seed_id_set = set(seed_by_id.keys())

    if include_imports and seed_id_set:
        if ref_index is not None:
            for seed in seed_nodes:
                for src_file, local_alias, tgt_expr in ref_index.imp_by_target.get(seed.id, ()):
                    if src_file == seed.file_path:
                        continue
                    if allowed_files is not None and src_file not in allowed_files:
                        continue
                    src_id = ref_index.file_sym_by_path.get(src_file)
                    if not src_id or src_id in seed_id_set:
                        continue
                    extra_source_ids.add(src_id)
                    extra_edges.append(
                        (
                            src_id,
                            RelationEdge(
                                source_id=src_id,
                                target_expr=tgt_expr or seed.name,
                                kind=EdgeKind.IMPORTS,
                                span=Span(0, 0, 1, 0, 1, 0),
                                snippet=f"import {local_alias or seed.name}",
                                status=ResolutionStatus.RESOLVED,
                                resolved_target_ids=(seed.id,),
                            ),
                        )
                    )
        else:
            pending_imps: list[tuple[SymbolNode, str, str, str]] = []
            needed_src_files: list[str] = []
            seen_src_files: set[str] = set()
            for seed in seed_nodes:
                needle = json.dumps(seed.id, ensure_ascii=False)
                imp_rows = reader.query_all(
                    "SELECT ib.source_file, ib.local_alias, ib.target_expr, ib.target_ids_json "
                    "FROM import_bindings ib "
                    "WHERE instr(ib.target_ids_json, ?) > 0",
                    (needle,),
                )
                for row in imp_rows:
                    src_file = str(row[0])
                    if src_file == seed.file_path:
                        continue
                    try:
                        t_ids = json.loads(str(row[3] or "[]"))
                    except json.JSONDecodeError:
                        continue
                    if seed.id not in t_ids:
                        continue
                    pending_imps.append((seed, src_file, str(row[1] or ""), str(row[2] or "")))
                    if src_file not in seen_src_files:
                        seen_src_files.add(src_file)
                        needed_src_files.append(src_file)
            file_sym_lookup: dict[str, str] = {}
            if needed_src_files:
                chunk_sz = max(1, SQLITE_IN_CHUNK_SIZE - len(sp_extra))
                for f_chunk in iter_chunks(needed_src_files, chunk_sz):
                    f_ph = ",".join("?" for _ in f_chunk)
                    for f_row in reader.query_all(
                        f"SELECT s.file_path, s.symbol_id FROM symbols s "
                        f"WHERE s.file_path IN ({f_ph}) AND s.kind = 'file'{sp_clause}",
                        (*f_chunk, *sp_extra),
                    ):
                        fp = str(f_row[0])
                        if fp not in file_sym_lookup:
                            file_sym_lookup[fp] = str(f_row[1])
            for seed, src_file, local_alias, tgt_expr in pending_imps:
                src_id = file_sym_lookup.get(src_file)
                if not src_id or src_id in seed_id_set:
                    continue
                extra_source_ids.add(src_id)
                extra_edges.append(
                    (
                        src_id,
                        RelationEdge(
                            source_id=src_id,
                            target_expr=tgt_expr or seed.name,
                            kind=EdgeKind.IMPORTS,
                            span=Span(0, 0, 1, 0, 1, 0),
                            snippet=f"import {local_alias or seed.name}",
                            status=ResolutionStatus.RESOLVED,
                            resolved_target_ids=(seed.id,),
                        ),
                    )
                )

    if include_type_refs:
        type_seeds = [s for s in seed_nodes if s.kind in _TYPE_REF_SEED_KINDS and len(s.name) >= 2]
        for seed in type_seeds:
            if ref_index is not None and _TYPE_TOKEN_RE.fullmatch(seed.name) is not None:
                for src_id, fp, sb, eb, sl, sc, el, ec, t_expr in ref_index.type_by_token.get(seed.name, ()):
                    if src_id in seed_id_set:
                        continue
                    if allowed_files is not None and fp not in allowed_files:
                        continue
                    extra_source_ids.add(src_id)
                    extra_edges.append(
                        (
                            src_id,
                            RelationEdge(
                                source_id=src_id,
                                target_expr=t_expr,
                                kind=EdgeKind.REFERENCES,
                                span=Span(sb, eb, sl, sc, el, ec),
                                snippet=f"type: {t_expr}",
                                status=ResolutionStatus.RESOLVED,
                                resolved_target_ids=(seed.id,),
                            ),
                        )
                    )
                continue
            pat = re.compile(rf"\b{re.escape(seed.name)}\b")
            json_seed_name = json.dumps(seed.name, ensure_ascii=False)[1:-1]
            rows = reader.query_all(
                "SELECT s.symbol_id, s.file_path, s.start_byte, s.end_byte, s.start_line, s.start_col, "
                "s.end_line, s.end_col, s.detail_json "
                f"FROM symbols s WHERE +s.is_code_domain = 1 AND instr(s.detail_json, '\"type_expr\"') > 0 "
                f"AND instr(s.detail_json, ?) > 0{sp_clause}",
                (json_seed_name, *sp_extra),
            )
            for r in rows:
                src_id = str(r[0])
                if src_id in seed_id_set:
                    continue
                try:
                    detail = json.loads(str(r[8] or "{}"))
                except json.JSONDecodeError:
                    continue
                t_expr = str(detail.get("type_expr", "") or "")
                if not t_expr or pat.search(t_expr) is None:
                    continue
                extra_source_ids.add(src_id)
                extra_edges.append(
                    (
                        src_id,
                        RelationEdge(
                            source_id=src_id,
                            target_expr=t_expr,
                            kind=EdgeKind.REFERENCES,
                            span=Span(int(str(r[2])), int(str(r[3])), int(str(r[4])), int(str(r[5])), int(str(r[6])), int(str(r[7]))),
                            snippet=f"type: {t_expr}",
                            status=ResolutionStatus.RESOLVED,
                            resolved_target_ids=(seed.id,),
                        ),
                    )
                )

    return (extra_edges, extra_source_ids)
