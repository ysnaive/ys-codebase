"""Lock-free space-aware multi-literal text search (`yscb ast grep`)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final, Optional

from core.surface.sdk import ErrorCode, SemanticUri, TaskContext, YscbError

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

    uri_by_path: dict[str, str] = {}
    dir_uri_cache: dict[str, Optional[SemanticUri]] = {}
    for sp_id in target_spaces:
        ctx.cancel_token.raise_if_cancelled()
        try:
            ctx.spaces.scan(sp_id)
            entries = ctx.spaces.list_files(sp_id)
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
            sep_idx = norm_abs.rfind("/")
            parent_dir = norm_abs[:sep_idx] if sep_idx > 0 else ""
            fname = norm_abs[sep_idx + 1 :] if sep_idx >= 0 else ""
            resolved_uri: Optional[str] = None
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
                        resolved_uri = str(dir_uri.join(fname))
                    except ValueError:
                        resolved_uri = None
            if resolved_uri is not None:
                uri_by_path[rel] = resolved_uri
                continue
            try:
                uri_by_path[rel] = str(ctx.resolve_uri(abs_str))
            except YscbError:
                try:
                    uri_by_path[rel] = str(ctx.spaces.resolve_uri(sp_id, entry.rel_path))
                except YscbError:
                    uri_by_path[rel] = f"project://{rel}"

    if not uri_by_path and (file_filters or ftypes) and target_spaces:
        flt_desc = ", ".join((*req.files, *(f"*.{e}" for e in ftypes)))
        warnings.append(f"[WARNING] File filter(s) matched 0 files in registered spaces: {flt_desc}.")

    ignore_case = req.ignore_case
    needle_pairs = tuple((pat, pat.lower() if ignore_case else pat) for pat in patterns)
    raw_hits: dict[str, list[GrepFileHit]] = {pat: [] for pat in patterns}
    per_pat_matches: dict[str, int] = {pat: 0 for pat in patterns}

    for rel in sorted(uri_by_path.keys()):
        ctx.cancel_token.raise_if_cancelled()
        try:
            raw_bytes = ctx.vfs.read_bytes(uri_by_path[rel])
        except YscbError:
            continue
        if b"\x00" in raw_bytes[:4096]:
            continue
        text = raw_bytes.decode("utf-8", errors="replace")
        haystack = text.lower() if ignore_case else text
        hit_needles = [(pat, ndl) for pat, ndl in needle_pairs if ndl in haystack]
        if not hit_needles:
            continue
        orig_lines = text.splitlines()
        cmp_lines = haystack.splitlines() if ignore_case else orig_lines
        for pat, ndl in hit_needles:
            line_nos: list[int] = []
            sample = ""
            count = 0
            for idx, cmp_ln in enumerate(cmp_lines, start=1):
                c = cmp_ln.count(ndl)
                if c > 0:
                    count += c
                    if len(line_nos) < _MAX_GREP_LINES_PER_FILE:
                        line_nos.append(idx)
                    if not sample and idx <= len(orig_lines):
                        sample = " ".join(orig_lines[idx - 1].strip().split())[:100]
            if count > 0:
                per_pat_matches[pat] += count
                raw_hits[pat].append(GrepFileHit(file_path=rel, match_count=count, lines=tuple(line_nos), sample=sample))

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
