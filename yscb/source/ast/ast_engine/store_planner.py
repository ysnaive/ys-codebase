"""Linker SQL planner: targeted body-only context loader, full projection, and non-code delta queries."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import json
from pathlib import PurePosixPath
from typing import Optional
from urllib.parse import unquote

from core.surface.sdk.advanced import WriteTransaction

from .link_types import (
    ImportBindingRow,
    LinkFileRecord,
    LinkSymbolHeader,
    normalize_rel_ref_path,
)
from .models import (
    EdgeKind,
    ResolutionStatus,
    strip_angle_generics,
)
from .store_codec import (
    LINK_SYM_COLS,
    TYPE_KINDS_SQL,
    TYPE_KINDS_STORE,
    assemble_link_file_records,
    row_to_link_symbol_header,
)
from .store_schema import SQLITE_IN_CHUNK_SIZE, iter_chunks


def _resolve_hop_field_types(
    tx: WriteTransaction,
    type_expr_cands: Sequence[tuple[str, str]],
    bindings_by_file: Mapping[str, Mapping[str, ImportBindingRow]],
    syms_by_id: Mapping[str, LinkSymbolHeader],
    syms_by_file_name: Mapping[tuple[str, str], Sequence[LinkSymbolHeader]],
    loaded_full_files: set[str],
    visited_types: set[str],
    next_types: set[str],
    ingest_fn: Callable[[Sequence[Sequence[object]]], list[LinkSymbolHeader]],
) -> None:
    """Resolve field type_exprs for body-only hops via all 4 _resolve_type_name paths."""
    parsed_cands: list[tuple[str, str]] = []
    seen_cands: set[tuple[str, str]] = set()
    missing_tids: set[str] = set()
    for src_file, raw_expr in type_expr_cands:
        cleaned = strip_angle_generics(raw_expr.strip(), preserve_unmatched_gt=True).split("[", 1)[0].strip()
        if not cleaned:
            continue
        short = cleaned.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
        if not short or (src_file, short) in seen_cands:
            continue
        seen_cands.add((src_file, short))
        parsed_cands.append((src_file, short))
        f_binds = bindings_by_file.get(src_file, {})
        exp_b = f_binds.get(short)
        if exp_b is not None:
            for tid in exp_b.target_ids:
                if tid not in syms_by_id:
                    missing_tids.add(tid)
        for wb in f_binds.values():
            if wb.is_wildcard:
                for tid in wb.target_ids:
                    if tid not in syms_by_id:
                        missing_tids.add(tid)
    if missing_tids:
        for chunk in iter_chunks(sorted(missing_tids)):
            ph = ",".join("?" for _ in chunk)
            ingest_fn(tx.query_all(f"SELECT {LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND symbol_id IN ({ph})", chunk))
    for src_file, short in parsed_cands:
        if src_file not in loaded_full_files and not syms_by_file_name.get((src_file, short)):
            ingest_fn(
                tx.query_all(
                    f"SELECT {LINK_SYM_COLS} FROM symbols WHERE file_path = ? AND name = ? AND kind IN {TYPE_KINDS_SQL}",
                    (src_file, short),
                )
            )
        same_tid = next(
            (s.symbol_id for s in syms_by_file_name.get((src_file, short), ()) if s.kind in TYPE_KINDS_STORE),
            None,
        )
        if same_tid is not None:
            if same_tid not in visited_types:
                next_types.add(same_tid)
            continue
        f_binds = bindings_by_file.get(src_file, {})
        exp_b = f_binds.get(short)
        if exp_b is not None:
            exp_tid = next(
                (
                    tid
                    for tid in exp_b.target_ids
                    if (ts := syms_by_id.get(tid)) is not None and ts.kind in TYPE_KINDS_STORE
                ),
                None,
            )
            if exp_tid is not None:
                if exp_tid not in visited_types:
                    next_types.add(exp_tid)
                continue
        wc_tid: Optional[str] = None
        for wb in f_binds.values():
            if not wb.is_wildcard or (wb.target_file is None and not wb.target_ids):
                continue
            if wb.target_file is not None:
                if wb.target_file not in loaded_full_files and not syms_by_file_name.get((wb.target_file, short)):
                    ingest_fn(
                        tx.query_all(
                            f"SELECT {LINK_SYM_COLS} FROM symbols WHERE file_path = ? AND name = ? AND kind IN {TYPE_KINDS_SQL}",
                            (wb.target_file, short),
                        )
                    )
                wc_tid = next(
                    (s.symbol_id for s in syms_by_file_name.get((wb.target_file, short), ()) if s.kind in TYPE_KINDS_STORE),
                    None,
                )
                if wc_tid is not None:
                    break
            wc_tid = next(
                (
                    tid
                    for tid in wb.target_ids
                    if (ts := syms_by_id.get(tid)) is not None and ts.kind in TYPE_KINDS_STORE and ts.name == short
                ),
                None,
            )
            if wc_tid is not None:
                break
        if wc_tid is not None:
            if wc_tid not in visited_types:
                next_types.add(wc_tid)
            continue
        g_rows = tx.query_all(
            f"SELECT {LINK_SYM_COLS} FROM symbols WHERE name = ? AND kind IN {TYPE_KINDS_SQL} LIMIT 2",
            (short,),
        )
        if len(g_rows) == 1:
            ingest_fn(g_rows)
            g_tid = str(g_rows[0][0])
            if g_tid not in visited_types:
                next_types.add(g_tid)


def _match_unmatched_ref_suffixes(
    tx: WriteTransaction,
    unmatched_rf: Sequence[str],
    dirty_set: set[str],
) -> set[str]:
    """Match all relative suffix references against files without arbitrary truncation."""
    hits: set[str] = set()
    if not unmatched_rf:
        return hits
    if len(unmatched_rf) <= 16:
        for cand_suf in unmatched_rf:
            esc = cand_suf.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            for r in tx.query_all(
                "SELECT file_path FROM files WHERE file_path LIKE ? ESCAPE '\\' ORDER BY file_path LIMIT 1",
                (f"%/{esc}",),
            ):
                fp_hit = str(r[0])
                if fp_hit not in dirty_set:
                    hits.add(fp_hit)
        return hits
    by_basename: dict[str, list[tuple[str, str]]] = {}
    for r in tx.query_all("SELECT file_path FROM files ORDER BY file_path"):
        fp = str(r[0])
        bn = fp.rsplit("/", 1)[-1].lower()
        by_basename.setdefault(bn, []).append((fp, fp.lower()))
    for cand_suf in unmatched_rf:
        low_suf = f"/{cand_suf.lower()}"
        bn = cand_suf.rsplit("/", 1)[-1].lower()
        for fp, fp_low in by_basename.get(bn, ()):
            if fp_low.endswith(low_suf):
                if fp not in dirty_set:
                    hits.add(fp)
                break
    return hits


def load_link_projections(
    tx: WriteTransaction,
) -> tuple[dict[str, LinkFileRecord], dict[str, str]]:
    """Project all stored files, symbol headers, raw imports, and raw edges without re-parsing source."""
    file_rows = tx.query_all(
        """SELECT file_path, space_key, language, is_code_domain, is_barrel,
                  decl_sig_hash, exported_json, raw_imports_json
           FROM files"""
    )
    sym_rows = tx.query_all(
        f"""SELECT {LINK_SYM_COLS}
            FROM symbols WHERE kind != 'file' ORDER BY file_path, start_byte"""
    )
    edge_rows = tx.query_all(
        """SELECT source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file,
                  edge_kind, is_code_edge, target_expr, arg_count, resolution_status,
                  start_byte, end_byte, start_line, start_col, end_line, end_col, snippet
           FROM edges ORDER BY source_file, is_synthetic, edge_ord, target_ord"""
    )
    return assemble_link_file_records(file_rows, sym_rows, edge_rows)


def load_body_only_context(
    tx: WriteTransaction,
    dirty_records: Mapping[str, LinkFileRecord],
) -> tuple[
    dict[str, LinkFileRecord],
    dict[str, dict[str, ImportBindingRow]],
    dict[str, list[str]],
    dict[str, list[tuple[str, str, str]]],
]:
    """Load strictly targeted neighbor symbols/bindings/folded peers for dirty files (zero full-DB scans)."""
    dirty_paths = sorted(dirty_records.keys())
    dirty_set = set(dirty_paths)
    bindings_by_file: dict[str, dict[str, ImportBindingRow]] = {}
    partial_peers: dict[str, list[str]] = {}
    pair_decls: dict[str, list[tuple[str, str, str]]] = {}
    if not dirty_paths:
        return ({}, bindings_by_file, partial_peers, pair_decls)

    def _load_bindings_for(fps: Sequence[str]) -> None:
        missing = sorted({f for f in fps if f not in bindings_by_file})
        if not missing:
            return
        for f in missing:
            bindings_by_file.setdefault(f, {})
        for chunk in iter_chunks(missing):
            ph = ",".join("?" for _ in chunk)
            rows = tx.query_all(
                "SELECT source_file, local_alias, target_expr, is_wildcard, is_reexport, "
                f"target_file, target_ids_json, resolution_status FROM import_bindings WHERE source_file IN ({ph})",
                chunk,
            )
            for r in rows:
                sf = str(r[0])
                row = ImportBindingRow(
                    source_file=sf, local_alias=str(r[1]), target_expr=str(r[2]),
                    is_wildcard=bool(r[3]), is_reexport=bool(r[4]),
                    target_file=str(r[5]) if r[5] is not None else None,
                    target_ids=tuple(str(x) for x in json.loads(str(r[6]))),
                    resolution_status=ResolutionStatus(str(r[7])),
                )
                bindings_by_file[sf][row.local_alias] = row

    has_code_or_import_dirty = any(rec.is_code_domain or bool(rec.imports) for rec in dirty_records.values())
    needed_files: set[str] = set()
    if has_code_or_import_dirty:
        _load_bindings_for(dirty_paths)
        fg_rows: list[Sequence[object]] = []
        for chunk in iter_chunks(dirty_paths):
            d_ph = ",".join("?" for _ in chunk)
            fg_rows.extend(
                tx.query_all(
                    "SELECT fg1.group_key, fg1.symbol_id, fg1.is_primary, fg2.symbol_id, fg2.file_path, fg2.is_primary, s2.fqn, s2.start_byte "
                    "FROM folded_groups fg1 "
                    "JOIN folded_groups fg2 ON fg2.group_key = fg1.group_key AND fg2.symbol_id != fg1.symbol_id "
                    "JOIN symbols s2 ON s2.symbol_id = fg2.symbol_id "
                    f"WHERE fg1.file_path IN ({d_ph})",
                    chunk,
                )
            )
        fg_rows.sort(key=lambda r: (str(r[1]), str(r[4]), int(str(r[7]))))
        for r in fg_rows:
            gk, s1, p1, s2, f2, p2, fqn2 = str(r[0]), str(r[1]), bool(r[2]), str(r[3]), str(r[4]), bool(r[5]), str(r[6])
            if gk.startswith("partial:"):
                partial_peers.setdefault(s1, []).append(s2)
            elif gk.startswith("pair:") and not p1 and p2:
                pair_decls.setdefault(s1, []).append((s2, f2, fqn2))
            if f2 not in dirty_set:
                needed_files.add(f2)

        for f_map in bindings_by_file.values():
            for b in f_map.values():
                if b.target_file and b.target_file not in dirty_set:
                    needed_files.add(b.target_file)
                for tid in b.target_ids:
                    tf = tid.split("::", 1)[0] if "::" in tid else ""
                    if tf and tf not in dirty_set:
                        needed_files.add(tf)

    cand_names: set[str] = set()
    cand_fqns: set[str] = set()
    ref_files: set[str] = set()
    ref_anchor_targets: set[str] = set()
    dirty_base_names: set[str] = set()
    dirty_field_type_names: set[str] = set()
    dirty_enc_type_ids: set[str] = set()
    chain_member_names: set[str] = set()
    for fp, rec in dirty_records.items():
        for sym in rec.symbols:
            if sym.kind in TYPE_KINDS_STORE:
                dirty_enc_type_ids.add(sym.symbol_id)
            for b_expr in sym.bases:
                cl = strip_angle_generics(b_expr.strip()).split("[", 1)[0].strip()
                if cl:
                    bn = cl.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
                    cand_names.add(bn)
                    dirty_base_names.add(bn)
            if sym.type_expr:
                cl = strip_angle_generics(sym.type_expr.strip()).split("[", 1)[0].strip()
                if cl:
                    fn_short = cl.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
                    cand_names.add(fn_short)
                    dirty_field_type_names.add(fn_short)
        for e in (rec.outgoing_edges or rec.raw_edges):
            raw_e = e.target_expr.strip().replace("?.", ".").replace("->", ".")
            cl = strip_angle_generics(raw_e)
            if e.kind == EdgeKind.REFERENCES and (
                "/" in raw_e or "#" in raw_e or (not rec.is_code_domain and "." in raw_e)
            ):
                p_part, anchor = raw_e.split("#", 1) if "#" in raw_e else (raw_e, "")
                if p_part and "://" not in p_part:
                    norm_ref = normalize_rel_ref_path(fp, p_part)
                    raw_ref = p_part.lstrip("/")
                    ref_files.add(norm_ref)
                    ref_files.add(raw_ref)
                    is_sym_anchor = bool(anchor and not anchor.lstrip("L").split("-", 1)[0].isdigit())
                    if is_sym_anchor:
                        ref_anchor_targets.add(norm_ref)
                        ref_anchor_targets.add(raw_ref)
                    if "%" in p_part:
                        dec_p = unquote(p_part)
                        if dec_p != p_part:
                            dec_norm = normalize_rel_ref_path(fp, dec_p)
                            dec_raw = dec_p.lstrip("/")
                            ref_files.add(dec_norm)
                            ref_files.add(dec_raw)
                            if is_sym_anchor:
                                ref_anchor_targets.add(dec_norm)
                                ref_anchor_targets.add(dec_raw)
            norm = cl.replace("::", ".")
            parts = [p.strip() for p in norm.split(".") if p.strip()]
            if parts:
                cand_names.add(parts[-1])
                if rec.is_code_domain or rec.imports:
                    cand_names.add(parts[0])
                    if len(parts) >= 2:
                        chain_member_names.update(parts[:-1])
            if cl:
                cand_fqns.add(cl)
            if norm:
                cand_fqns.add(norm)

    syms_by_id: dict[str, LinkSymbolHeader] = {}
    children_by_parent: dict[str, list[LinkSymbolHeader]] = {}
    syms_by_file_name: dict[tuple[str, str], list[LinkSymbolHeader]] = {}
    for rec in dirty_records.values():
        for s in rec.symbols:
            syms_by_id[s.symbol_id] = s
            if s.parent_id is not None:
                children_by_parent.setdefault(s.parent_id, []).append(s)
            syms_by_file_name.setdefault((s.file_path, s.name), []).append(s)
    extra_syms_by_file: dict[str, dict[str, LinkSymbolHeader]] = {}

    def _ingest_sym_rows(rows: Sequence[Sequence[object]]) -> list[LinkSymbolHeader]:
        added: list[LinkSymbolHeader] = []
        for r in rows:
            hdr = row_to_link_symbol_header(r)
            if hdr.file_path in dirty_set:
                continue
            if hdr.symbol_id not in syms_by_id:
                syms_by_id[hdr.symbol_id] = hdr
                extra_syms_by_file.setdefault(hdr.file_path, {})[hdr.symbol_id] = hdr
                if hdr.parent_id is not None:
                    children_by_parent.setdefault(hdr.parent_id, []).append(hdr)
                syms_by_file_name.setdefault((hdr.file_path, hdr.name), []).append(hdr)
                added.append(hdr)
        return added

    if needed_files:
        for chunk in iter_chunks(sorted(needed_files)):
            ph = ",".join("?" for _ in chunk)
            _ingest_sym_rows(tx.query_all(f"SELECT {LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND file_path IN ({ph})", chunk))
    if cand_names:
        for chunk in iter_chunks(sorted(cand_names)):
            ph = ",".join("?" for _ in chunk)
            _ingest_sym_rows(tx.query_all(f"SELECT {LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND name IN ({ph})", chunk))
    if cand_fqns:
        for chunk in iter_chunks(sorted(cand_fqns)):
            ph = ",".join("?" for _ in chunk)
            _ingest_sym_rows(tx.query_all(f"SELECT {LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND fqn IN ({ph})", chunk))

    if has_code_or_import_dirty:
        loaded_full_files: set[str] = set(needed_files) | dirty_set
        visited_types: set[str] = set()
        dual_in_chunk = max(1, SQLITE_IN_CHUNK_SIZE // 2)
        seed_type_names = dirty_base_names | dirty_field_type_names
        frontier: set[str] = set(dirty_enc_type_ids)
        for f_map in bindings_by_file.values():
            for b in f_map.values():
                for tid in b.target_ids:
                    ts = syms_by_id.get(tid)
                    if ts is not None and ts.kind in TYPE_KINDS_STORE:
                        frontier.add(tid)
        if seed_type_names:
            for s in syms_by_id.values():
                if s.kind in TYPE_KINDS_STORE and s.name in seed_type_names:
                    frontier.add(s.symbol_id)
        for _hop in range(16):
            batch = sorted(frontier - visited_types)
            if not batch:
                break
            visited_types.update(batch)
            next_types: set[str] = set()
            for chunk in iter_chunks(batch):
                b_ph = ",".join("?" for _ in chunk)
                fg_t = tx.query_all(
                    "SELECT fg1.symbol_id, fg2.symbol_id FROM folded_groups fg1 "
                    "JOIN folded_groups fg2 ON fg2.group_key = fg1.group_key AND fg2.symbol_id != fg1.symbol_id "
                    f"WHERE fg1.group_key LIKE 'partial:%' AND fg1.symbol_id IN ({b_ph})",
                    chunk,
                )
                for r in fg_t:
                    s1, s2 = str(r[0]), str(r[1])
                    if s2 not in partial_peers.get(s1, ()):
                        partial_peers.setdefault(s1, []).append(s2)
                    if s2 not in visited_types:
                        next_types.add(s2)
                inh_t = tx.query_all(
                    "SELECT target_id FROM edges WHERE edge_kind IN ('inherits', 'implements') "
                    f"AND target_id IS NOT NULL AND source_id IN ({b_ph})",
                    chunk,
                )
                for r in inh_t:
                    tid = str(r[0])
                    if tid not in visited_types:
                        next_types.add(tid)
            for chunk in iter_chunks(batch, dual_in_chunk):
                b_ph = ",".join("?" for _ in chunk)
                _ingest_sym_rows(
                    tx.query_all(
                        f"SELECT {LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND (symbol_id IN ({b_ph}) OR parent_id IN ({b_ph}))",
                        (*chunk, *chunk),
                    )
                )
            type_expr_cands: list[tuple[str, str]] = []
            binding_files_needed: set[str] = set()
            for tid in batch:
                tsym = syms_by_id.get(tid)
                if tsym is not None and tsym.bases and tsym.file_path not in bindings_by_file:
                    binding_files_needed.add(tsym.file_path)
                if chain_member_names:
                    for ch in children_by_parent.get(tid, ()):
                        if ch.type_expr and ch.name in chain_member_names:
                            type_expr_cands.append((ch.file_path, ch.type_expr))
                            if ch.file_path not in bindings_by_file:
                                binding_files_needed.add(ch.file_path)
            if binding_files_needed:
                _load_bindings_for(sorted(binding_files_needed))
            if type_expr_cands:
                _resolve_hop_field_types(
                    tx,
                    type_expr_cands,
                    bindings_by_file,
                    syms_by_id,
                    syms_by_file_name,
                    loaded_full_files,
                    visited_types,
                    next_types,
                    _ingest_sym_rows,
                )
            frontier = next_types

    extra_files = set(extra_syms_by_file.keys()) | needed_files
    if ref_files:
        matched_ref_files: set[str] = set()
        rf = sorted(f for f in ref_files if f and f not in dirty_set)
        for chunk in iter_chunks(rf):
            r_ph = ",".join("?" for _ in chunk)
            for r in tx.query_all(f"SELECT file_path FROM files WHERE file_path IN ({r_ph})", chunk):
                matched_ref_files.add(str(r[0]))
        unmatched_rf = [f for f in rf if f not in matched_ref_files]
        if unmatched_rf:
            matched_ref_files.update(_match_unmatched_ref_suffixes(tx, unmatched_rf, dirty_set))
        if matched_ref_files:
            extra_files.update(matched_ref_files)
            anchor_sym_files = (
                sorted(
                    fp_m
                    for fp_m in matched_ref_files
                    if fp_m in ref_anchor_targets
                    or any(fp_m.endswith(f"/{at}") for at in ref_anchor_targets)
                )
                if ref_anchor_targets
                else []
            )
            for chunk in iter_chunks(anchor_sym_files):
                r_ph = ",".join("?" for _ in chunk)
                _ingest_sym_rows(
                    tx.query_all(
                        f"SELECT {LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND file_path IN ({r_ph})",
                        chunk,
                    )
                )

    if has_code_or_import_dirty:
        _load_bindings_for(sorted(extra_files))
    context_files: dict[str, LinkFileRecord] = dict(dirty_records)
    if extra_files:
        ef = sorted(extra_files - dirty_set)
        for chunk in iter_chunks(ef):
            e_ph = ",".join("?" for _ in chunk)
            f_rows = tx.query_all(
                "SELECT file_path, space_key, language, is_code_domain, is_barrel, decl_sig_hash, exported_json "
                f"FROM files WHERE file_path IN ({e_ph})",
                chunk,
            )
            for fr in f_rows:
                fp = str(fr[0])
                s_list = sorted(extra_syms_by_file.get(fp, {}).values(), key=lambda x: x.span.start_byte)
                context_files[fp] = LinkFileRecord(
                    file_path=fp, space_key=str(fr[1]), language=str(fr[2]),
                    is_code_domain=bool(fr[3]), is_barrel=bool(fr[4]), decl_sig_hash=str(fr[5]),
                    exported_names=tuple(str(x) for x in json.loads(str(fr[6]))),
                    imports=(), symbols=tuple(s_list), raw_edges=(),
                )
    return (context_files, bindings_by_file, partial_peers, pair_decls)


def is_pure_non_code_delta(
    tx: WriteTransaction,
    touched_files: Sequence[str],
) -> bool:
    """Return True iff every existing DB row for touched_files is non-code, import-free, and absent from folded_groups/import_bindings."""
    uniq = sorted(set(touched_files))
    if not uniq:
        return False
    dual_in_chunk = max(1, SQLITE_IN_CHUNK_SIZE // 2)
    for chunk in iter_chunks(uniq, dual_in_chunk):
        ph = ",".join("?" for _ in chunk)
        bad_file = tx.query_one(
            f"SELECT 1 FROM files WHERE file_path IN ({ph}) AND (is_code_domain != 0 OR raw_imports_json NOT IN ('', '[]')) LIMIT 1",
            chunk,
        )
        if bad_file is not None:
            return False
        bad_fold = tx.query_one(
            f"SELECT 1 FROM folded_groups WHERE file_path IN ({ph}) LIMIT 1",
            chunk,
        )
        if bad_fold is not None:
            return False
        bad_imp = tx.query_one(
            f"SELECT 1 FROM import_bindings WHERE source_file IN ({ph}) OR target_file IN ({ph}) LIMIT 1",
            (*chunk, *chunk),
        )
        if bad_imp is not None:
            return False
    return True


def load_symbol_sigs_for_files(
    tx: WriteTransaction,
    file_paths: Sequence[str],
) -> set[tuple[str, str, str, str]]:
    """Load (symbol_id, name, fqn, kind) for all non-file symbols belonging to file_paths."""
    uniq = sorted(set(file_paths))
    if not uniq:
        return set()
    out: set[tuple[str, str, str, str]] = set()
    for chunk in iter_chunks(uniq):
        ph = ",".join("?" for _ in chunk)
        for r in tx.query_all(
            f"SELECT symbol_id, name, fqn, kind FROM symbols WHERE kind != 'file' AND file_path IN ({ph})",
            chunk,
        ):
            out.add((str(r[0]), str(r[1]), str(r[2]), str(r[3])))
    return out


def find_non_code_affected_referrers(
    tx: WriteTransaction,
    touched_files: Sequence[str],
    *,
    exclude_files: frozenset[str],
    include_resolved_by_name: bool,
    changed_norm_keys: frozenset[str] | set[str] = frozenset(),
    changed_sql_keys: frozenset[str] | set[str] = frozenset(),
) -> tuple[str, ...]:
    """Find non-dirty files holding edges pointing to touched non-code files or matching changed symbol names/FQNs."""
    uniq = sorted(set(touched_files))
    if not uniq:
        return ()
    hits: set[str] = set()
    for chunk in iter_chunks(uniq):
        ph = ",".join("?" for _ in chunk)
        for r in tx.query_all(
            f"SELECT DISTINCT source_file FROM edges WHERE target_file IN ({ph})",
            chunk,
        ):
            sf = str(r[0])
            if sf not in exclude_files:
                hits.add(sf)
    basenames = sorted({PurePosixPath(fp).name for fp in uniq if PurePosixPath(fp).name})
    if basenames:
        status_pred = "" if include_resolved_by_name else " AND resolution_status != 'resolved'"
        for chunk in iter_chunks(basenames, 100):
            like_clauses = " OR ".join("target_expr LIKE ? ESCAPE '\\'" for _ in chunk)
            params = tuple(
                f"%{bn.replace(chr(92), chr(92) * 2).replace('%', chr(92) + '%').replace('_', chr(92) + '_')}%"
                for bn in chunk
            )
            for r in tx.query_all(
                f"SELECT DISTINCT source_file FROM edges WHERE edge_kind = 'references'{status_pred} AND ({like_clauses})",
                params,
            ):
                sf = str(r[0])
                if sf not in exclude_files:
                    hits.add(sf)
    if changed_sql_keys:
        sorted_keys = sorted(changed_sql_keys)
        for chunk in iter_chunks(sorted_keys):
            ph = ",".join("?" for _ in chunk)
            for r in tx.query_all(
                f"SELECT DISTINCT source_file FROM edges WHERE target_expr IN ({ph})",
                chunk,
            ):
                sf = str(r[0])
                if sf not in exclude_files:
                    hits.add(sf)
    if changed_norm_keys:
        for r in tx.query_all(
            "SELECT DISTINCT source_file, target_expr FROM edges "
            "WHERE target_expr LIKE '%<%' OR target_expr LIKE '%->%' "
            "OR target_expr LIKE '%?.%' OR target_expr != trim(target_expr)"
        ):
            sf = str(r[0])
            if sf in exclude_files or sf in hits:
                continue
            norm_expr = strip_angle_generics(
                str(r[1]).strip().replace("?.", ".").replace("->", "."),
                preserve_unmatched_gt=True,
            ).replace("::", ".")
            if norm_expr in changed_norm_keys:
                hits.add(sf)
    return tuple(sorted(hits))


def load_file_records_by_paths(
    tx: WriteTransaction,
    file_paths: Sequence[str],
) -> tuple[dict[str, LinkFileRecord], dict[str, str]]:
    """Load LinkFileRecords and existing edge fingerprints ONLY for the given file_paths."""
    uniq = sorted(set(file_paths))
    if not uniq:
        return ({}, {})
    file_rows: list[Sequence[object]] = []
    sym_rows: list[Sequence[object]] = []
    edge_rows: list[Sequence[object]] = []
    for chunk in iter_chunks(uniq):
        ph = ",".join("?" for _ in chunk)
        file_rows.extend(
            tx.query_all(
                "SELECT file_path, space_key, language, is_code_domain, is_barrel, "
                f"decl_sig_hash, exported_json, raw_imports_json FROM files WHERE file_path IN ({ph})",
                chunk,
            )
        )
        sym_rows.extend(
            tx.query_all(
                f"SELECT {LINK_SYM_COLS} FROM symbols WHERE kind != 'file' AND file_path IN ({ph}) ORDER BY file_path, start_byte",
                chunk,
            )
        )
        edge_rows.extend(
            tx.query_all(
                "SELECT source_file, is_synthetic, edge_ord, target_ord, source_id, target_id, target_file, "
                "edge_kind, is_code_edge, target_expr, arg_count, resolution_status, "
                "start_byte, end_byte, start_line, start_col, end_line, end_col, snippet "
                f"FROM edges WHERE source_file IN ({ph}) ORDER BY source_file, is_synthetic, edge_ord, target_ord",
                chunk,
            )
        )
    return assemble_link_file_records(file_rows, sym_rows, edge_rows)
