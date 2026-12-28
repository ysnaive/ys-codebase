"""Lock-free space-aware multi-literal text search (`yscb ast grep`)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final, Optional

from core.surface.sdk import ErrorCode, SemanticUri, TaskContext, YscbError

from ._prof import prof_scope

from .models import GrepFileHit, GrepInput, GrepOutput, GrepPatternResult

_MAX_GREP_FILE_BYTES: Final[int] = 1_048_576
_MAX_GREP_LINES_PER_FILE: Final[int] = 8
_GREP_CHAR_BUDGET: Final[int] = 4_000


def _parse_csv_tokens(raw_items: Sequence[str], *, strip_dot: bool = False) -> tuple[str, ...]:
    out: list[str] = []
    for item in raw_items:
        for part in item.split(","):
            norm = part.strip().replace("\\", "/")
            while norm.startswith("./"):
                norm = norm[2:]
            norm = norm.lstrip("/").lower()
            if strip_dot:
                norm = norm.lstrip(".")
            if norm and norm not in out:
                out.append(norm)
    return tuple(out)


def _matches_file_filters(rel_path: str, file_filters: Sequence[str]) -> bool:
    if not file_filters:
        return True
    low = rel_path.lower()
    return any(low == flt or flt in low for flt in file_filters)


def _matches_ftypes(rel_path: str, ftypes: Sequence[str]) -> bool:
    if not ftypes:
        return True
    low = rel_path.lower()
    return any(low.endswith(f".{ext}") for ext in ftypes)


def _has_special_splitlines_eol(raw_bytes: bytes) -> bool:
    return (
        (b"\r" in raw_bytes and raw_bytes.count(b"\r") != raw_bytes.count(b"\r\n"))
        or b"\x0b" in raw_bytes
        or b"\x0c" in raw_bytes
        or b"\x1c" in raw_bytes
        or b"\x1d" in raw_bytes
        or b"\x1e" in raw_bytes
        or b"\xc2\x85" in raw_bytes
        or b"\xe2\x80\xa8" in raw_bytes
        or b"\xe2\x80\xa9" in raw_bytes
    )


def _scan_bytes_literal_hits(
    raw_bytes: bytes,
    b_ndl: bytes,
) -> tuple[int, tuple[int, ...], str]:
    pos = raw_bytes.find(b_ndl)
    if pos < 0:
        return (0, (), "")
    ndl_len = len(b_ndl)
    line_no = 1
    last_pos = 0
    last_recorded_line = 0
    count = 0
    line_nos: list[int] = []
    sample = ""
    while pos >= 0:
        line_no += raw_bytes.count(b"\n", last_pos, pos)
        last_pos = pos
        count += 1
        if line_no != last_recorded_line:
            last_recorded_line = line_no
            if len(line_nos) < _MAX_GREP_LINES_PER_FILE:
                line_nos.append(line_no)
            if not sample:
                ls = raw_bytes.rfind(b"\n", 0, pos) + 1
                le = raw_bytes.find(b"\n", pos)
                if le < 0:
                    le = len(raw_bytes)
                if le > ls and raw_bytes[le - 1] == 13:
                    le -= 1
                line_txt = raw_bytes[ls:le].decode("utf-8", errors="replace")
                sample = " ".join(line_txt.strip().split())[:100]
        pos = raw_bytes.find(b_ndl, pos + ndl_len)
    return (count, tuple(line_nos), sample)


def _can_use_bytes_fast_path(patterns: Sequence[str], ignore_case: bool) -> Optional[tuple[tuple[str, bytes], ...]]:
    if ignore_case:
        return None
    pairs: list[tuple[str, bytes]] = []
    for pat in patterns:
        if "\ufffd" in pat or pat.splitlines() != [pat]:
            return None
        try:
            b_pat = pat.encode("utf-8")
        except UnicodeEncodeError:
            return None
        pairs.append((pat, b_pat))
    return tuple(pairs)


def execute_space_grep(
    ctx: TaskContext,
    req: GrepInput,
    target_spaces: Sequence[str],
    space_warnings: Sequence[str],
) -> GrepOutput:
    """Scan all files across registered AST spaces for one or more exact literal patterns."""
    patterns: list[str] = []
    for raw_p in (*req.patterns, *req.grep):
        if raw_p and raw_p not in patterns:
            patterns.append(raw_p)
    if not patterns:
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            "At least one search pattern is required (e.g. 'yscb ast grep \"Foo\" \"Bar\"' or '-g \"Foo\"').",
        )
    if req.limit < 0:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"--limit must be >= 0 (got {req.limit}).")

    file_filters = _parse_csv_tokens(req.files)
    ftypes = _parse_csv_tokens(req.ftype, strip_dot=True)
    warnings: list[str] = list(space_warnings)

    uri_by_path: dict[str, tuple[SemanticUri, str, bool]] = {}
    root_uri_cache: dict[str, Optional[SemanticUri]] = {}
    dir_uri_cache: dict[str, Optional[SemanticUri]] = {}
    with prof_scope(ctx, "Ast/GrepCollectFiles"):
        for sp_id in target_spaces:
            ctx.cancel_token.raise_if_cancelled()
            try:
                entries = ctx.spaces.list_files(sp_id, include_hashes=False)
            except YscbError as exc:
                if exc.detail.code in (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED):
                    continue
                raise
            for entry in entries:
                if entry.size_bytes <= 0 or entry.size_bytes > _MAX_GREP_FILE_BYTES:
                    continue
                rel = str(entry.rel_path).replace("\\", "/")
                if rel in uri_by_path:
                    continue
                if not _matches_ftypes(rel, ftypes) or not _matches_file_filters(rel, file_filters):
                    continue
                abs_str = str(entry.abs_path)
                norm_abs = abs_str.replace("\\", "/") if "\\" in abs_str else abs_str
                resolved_uri: Optional[SemanticUri] = None
                from_root_prefix = False
                suffix = "/" + rel
                if len(norm_abs) > len(suffix) and norm_abs.endswith(suffix):
                    root_dir = norm_abs[: -len(suffix)]
                    if root_dir in root_uri_cache:
                        root_uri = root_uri_cache[root_dir]
                    else:
                        try:
                            root_uri = ctx.resolve_uri(root_dir)
                        except (YscbError, ValueError):
                            root_uri = None
                        root_uri_cache[root_dir] = root_uri
                    if root_uri is not None:
                        try:
                            resolved_uri = root_uri.join(rel)
                            from_root_prefix = True
                        except ValueError:
                            resolved_uri = None
                if resolved_uri is None:
                    sep_idx = norm_abs.rfind("/")
                    parent_dir = norm_abs[:sep_idx] if sep_idx > 0 else ""
                    fname = norm_abs[sep_idx + 1 :] if sep_idx >= 0 else ""
                    if parent_dir and fname:
                        if parent_dir in dir_uri_cache:
                            dir_uri = dir_uri_cache[parent_dir]
                        else:
                            try:
                                dir_uri = ctx.resolve_uri(parent_dir)
                            except (YscbError, ValueError):
                                dir_uri = None
                            dir_uri_cache[parent_dir] = dir_uri
                        if dir_uri is not None:
                            try:
                                resolved_uri = dir_uri.join(fname)
                            except ValueError:
                                resolved_uri = None
                if resolved_uri is not None:
                    uri_by_path[rel] = (resolved_uri, abs_str, from_root_prefix)
                    continue
                try:
                    uri_by_path[rel] = (ctx.resolve_uri(abs_str), abs_str, False)
                except YscbError:
                    try:
                        uri_by_path[rel] = (ctx.spaces.resolve_uri(sp_id, entry.rel_path), abs_str, False)
                    except YscbError:
                        uri_by_path[rel] = (SemanticUri.parse(f"project://{rel}"), abs_str, False)

    if not uri_by_path and (file_filters or ftypes) and target_spaces:
        flt_desc = ", ".join((*req.files, *(f"*.{e}" for e in ftypes)))
        warnings.append(f"[WARNING] File filter(s) matched 0 files in registered spaces: {flt_desc}.")

    ignore_case = req.ignore_case
    byte_needle_pairs = _can_use_bytes_fast_path(patterns, ignore_case)
    single_byte_pair = byte_needle_pairs[0] if (byte_needle_pairs is not None and len(byte_needle_pairs) == 1) else None
    needle_pairs = tuple((pat, pat.lower() if ignore_case else pat) for pat in patterns)
    raw_hits: dict[str, list[GrepFileHit]] = {pat: [] for pat in patterns}
    per_pat_matches: dict[str, int] = {pat: 0 for pat in patterns}

    with prof_scope(ctx, "Ast/GrepScanFiles"):
        for rel, (file_uri, abs_str, from_root_prefix) in uri_by_path.items():
            ctx.cancel_token.raise_if_cancelled()
            try:
                raw_bytes = ctx.vfs.read_bytes(file_uri)
            except YscbError as exc:
                if from_root_prefix and exc.detail.code == ErrorCode.ACCESS_DENIED:
                    try:
                        raw_bytes = ctx.vfs.read_bytes(ctx.resolve_uri(abs_str))
                    except YscbError:
                        continue
                else:
                    continue
            if raw_bytes.find(b"\x00", 0, 4096) != -1:
                continue
            if single_byte_pair is not None:
                pat_s, b_ndl_s = single_byte_pair
                if b_ndl_s not in raw_bytes:
                    continue
                if not _has_special_splitlines_eol(raw_bytes):
                    count, line_nos, sample = _scan_bytes_literal_hits(raw_bytes, b_ndl_s)
                    if count > 0:
                        per_pat_matches[pat_s] += count
                        raw_hits[pat_s].append(GrepFileHit(file_path=rel, match_count=count, lines=line_nos, sample=sample))
                    continue
                text = raw_bytes.decode("utf-8", errors="replace")
                orig_lines = text.splitlines()
                cmp_lines = orig_lines
                hit_needles = [(pat_s, pat_s)]
            elif byte_needle_pairs is not None:
                hit_bytes = [(pat, b_ndl) for pat, b_ndl in byte_needle_pairs if b_ndl in raw_bytes]
                if not hit_bytes:
                    continue
                if not _has_special_splitlines_eol(raw_bytes):
                    for pat, b_ndl in hit_bytes:
                        count, line_nos, sample = _scan_bytes_literal_hits(raw_bytes, b_ndl)
                        if count > 0:
                            per_pat_matches[pat] += count
                            raw_hits[pat].append(GrepFileHit(file_path=rel, match_count=count, lines=line_nos, sample=sample))
                    continue
                text = raw_bytes.decode("utf-8", errors="replace")
                orig_lines = text.splitlines()
                cmp_lines = orig_lines
                hit_needles = [(pat, pat) for pat, _ in hit_bytes]
            else:
                text = raw_bytes.decode("utf-8", errors="replace")
                haystack = text.lower() if ignore_case else text
                hit_needles = [(pat, ndl) for pat, ndl in needle_pairs if ndl in haystack]
                if not hit_needles:
                    continue
                orig_lines = text.splitlines()
                cmp_lines = haystack.splitlines() if ignore_case else orig_lines
            for pat, ndl in hit_needles:
                line_nos_fb: list[int] = []
                sample_fb = ""
                count_fb = 0
                for idx, cmp_ln in enumerate(cmp_lines, start=1):
                    c = cmp_ln.count(ndl)
                    if c > 0:
                        count_fb += c
                        if len(line_nos_fb) < _MAX_GREP_LINES_PER_FILE:
                            line_nos_fb.append(idx)
                        if not sample_fb and idx <= len(orig_lines):
                            sample_fb = " ".join(orig_lines[idx - 1].strip().split())[:100]
                if count_fb > 0:
                    per_pat_matches[pat] += count_fb
                    raw_hits[pat].append(GrepFileHit(file_path=rel, match_count=count_fb, lines=tuple(line_nos_fb), sample=sample_fb))

    per_pat_budget = max(1200, _GREP_CHAR_BUDGET // max(1, len(patterns)))
    results: list[GrepPatternResult] = []
    for pat in patterns:
        ordered = sorted(raw_hits[pat], key=lambda h: (-h.match_count, h.file_path))
        kept: list[GrepFileHit] = []
        if req.limit > 0:
            kept = ordered[: req.limit]
        else:
            used = 0
            for h in ordered:
                est = len(h.file_path) + len(h.sample) + 32
                if kept and used + est > per_pat_budget:
                    break
                kept.append(h)
                used += est
        results.append(
            GrepPatternResult(
                pattern=pat,
                total_files=len(ordered),
                total_matches=per_pat_matches[pat],
                hits=tuple(kept),
                omitted_files=max(0, len(ordered) - len(kept)),
            )
        )
    return GrepOutput(
        scanned_files=len(uri_by_path),
        results=tuple(results),
        warnings=tuple(warnings),
    )
