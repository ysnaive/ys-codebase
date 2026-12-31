"""Lightweight persistent validation cache for `dev check` diagnostics-only compiles."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
import hashlib
import json
import time
from typing import Final, Literal, Optional

from core.surface.sdk import SemanticUri, TaskContext, YscbError
from core.surface.sdk.advanced import JsonValue
from yscb.agents_workflow.sdk import AwConfig, MacroDiagnostic

from ._vfs_cache import BoundedFifoMap, CompileDependencyRecorder, _relative_entry_names
from .i18n import resolve_effective_locale_chain

_VAL_CACHE_URI: Final[SemanticUri] = SemanticUri("cache", "agents-workflow/compile_validation_cache.json")
_VAL_CACHE_SCHEMA_VERSION: Final[int] = 2
_VAL_CACHE_MAX_ENTRIES: Final[int] = 4
_RACY_CLEAN_NS: Final[int] = 2_000_000_000


def _blake2b16_bytes(data: bytes) -> str:
    return hashlib.blake2b(data, digest_size=16).hexdigest()


def _stat_tuple(ctx: TaskContext, uri: SemanticUri | str) -> Optional[tuple[bool, bool, int, int]]:
    try:
        st = ctx.vfs.stat(uri)
    except (AttributeError, ValueError, YscbError, OSError):
        return None
    if not st.exists:
        return (False, False, 0, 0)
    return (True, bool(st.is_dir), int(st.size_bytes), int(st.mtime_ns or 0))


def _stat_dir_children(ctx: TaskContext, dir_uri: SemanticUri, suffix: str, prefix: str = "") -> list[object]:
    out: list[object] = []
    try:
        entries = sorted(ctx.vfs.iter_entries(dir_uri, recursive=False), key=lambda e: e.name)
    except (AttributeError, FileNotFoundError, NotADirectoryError, ValueError, YscbError, OSError):
        return out
    for ent in entries:
        if suffix and not ent.name.endswith(suffix):
            continue
        if prefix and not ent.name.startswith(prefix):
            continue
        out.append((ent.name, _stat_tuple(ctx, ent)))
    return out


def compute_validation_env_fp(
    ctx: TaskContext,
    aw_cfg: AwConfig,
    locale_chain: Optional[Sequence[str]] = None,
) -> str:
    """Fingerprint engine code/queries, physical space roots, and locale chain files for disk validation cache."""
    eff_chain = tuple(locale_chain) if locale_chain is not None else resolve_effective_locale_chain(ctx, aw_cfg)
    roots: list[str] = []
    for scheme in ("project", "yscb.host", "storage.local"):
        try:
            phys = ctx.vfs.try_get_physical_path(SemanticUri(scheme, ""))
            roots.append(str(phys) if phys is not None else "")
        except (AttributeError, ValueError, YscbError, OSError):
            roots.append("")
    payload = {
        "aw_mf": _stat_tuple(ctx, SemanticUri("module", "agents-workflow/manifest.json")),
        "aw_py": _stat_dir_children(ctx, SemanticUri("module", "agents-workflow/agents_workflow"), ".py"),
        "ast_mf": _stat_tuple(ctx, SemanticUri("module", "ast/manifest.json")),
        "ast_ctb": _stat_tuple(ctx, SemanticUri("module", "ast/contributes/ast.json")),
        "ast_md_scm": _stat_dir_children(ctx, SemanticUri("module", "ast/assets/queries"), ".scm", "markdown"),
        "roots": roots,
        "locale_chain": list(eff_chain),
        "mod_locales": [
            (tag, _stat_tuple(ctx, SemanticUri("module", f"agents-workflow/locales/{tag}.json")))
            for tag in eff_chain
        ],
        "cfg_locales": _stat_dir_children(ctx, SemanticUri("config", "agents-workflow/locales"), ".json"),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class ValidationDiskEntry:
    """Serializable diagnostics-only validation cache entry (never holds compiled artifacts)."""

    diagnostics: tuple[MacroDiagnostic, ...]
    file_stats: tuple[tuple[str, Optional[tuple[bool, bool, int, int]]], ...]
    exists_probes: tuple[tuple[str, bool], ...]
    dir_entries: tuple[tuple[str, bool, Optional[tuple[str, ...]]], ...]
    config_fingerprints: tuple[tuple[str, str], ...]
    module_text_hashes: tuple[tuple[str, Optional[tuple[bool, bool, int, int]], Optional[str]], ...]
    module_bytes_hashes: tuple[tuple[str, Optional[tuple[bool, bool, int, int]], Optional[str]], ...]
    module_exists_probes: tuple[tuple[str, bool], ...]
    module_dir_entries: tuple[tuple[str, bool, Optional[tuple[str, ...]]], ...]
    written_at_ns: int = 0
    file_hashes: tuple[tuple[str, Optional[str]], ...] = ()


@dataclass(frozen=True, slots=True)
class ValidationDepIndex:
    """Pre-bucketed per-donor view of module:// dependency tables for O(donor_files) verification."""

    text_by_mod: Mapping[str, tuple[tuple[str, Optional[str]], ...]]
    bytes_by_mod: Mapping[str, tuple[tuple[str, Optional[str]], ...]]
    exists_by_mod: Mapping[str, tuple[tuple[str, bool], ...]]
    dir_by_mod: Mapping[str, tuple[tuple[str, bool, Optional[tuple[str, ...]]], ...]]


def _mod_of_rel(rel_path: str) -> str:
    return rel_path.split("/", 1)[0]


def build_validation_dep_index(
    text_items: Iterable[tuple[str, Optional[str]]],
    bytes_items: Iterable[tuple[str, Optional[str]]],
    exists_items: Iterable[tuple[str, bool]],
    dir_items: Iterable[tuple[str, bool, Optional[tuple[str, ...]]]],
) -> ValidationDepIndex:
    """Bucket module:// hashed dependency entries by donor module_id once per cache entry."""
    t_map: dict[str, list[tuple[str, Optional[str]]]] = {}
    for rel_path, digest in text_items:
        t_map.setdefault(_mod_of_rel(rel_path), []).append((rel_path, digest))
    b_map: dict[str, list[tuple[str, Optional[str]]]] = {}
    for rel_path, digest in bytes_items:
        b_map.setdefault(_mod_of_rel(rel_path), []).append((rel_path, digest))
    e_map: dict[str, list[tuple[str, bool]]] = {}
    for rel_path, ex in exists_items:
        e_map.setdefault(_mod_of_rel(rel_path), []).append((rel_path, ex))
    d_map: dict[str, list[tuple[str, bool, Optional[tuple[str, ...]]]]] = {}
    for rel_path, rec, rels in dir_items:
        d_map.setdefault(_mod_of_rel(rel_path), []).append((rel_path, rec, rels))
    return ValidationDepIndex(
        text_by_mod={k: tuple(v) for k, v in t_map.items()},
        bytes_by_mod={k: tuple(v) for k, v in b_map.items()},
        exists_by_mod={k: tuple(v) for k, v in e_map.items()},
        dir_by_mod={k: tuple(v) for k, v in d_map.items()},
    )


def build_dep_index_from_recorder(deps: CompileDependencyRecorder) -> ValidationDepIndex:
    """Build a hashed per-donor dependency index from an in-memory CompileDependencyRecorder."""
    return build_validation_dep_index(
        ((r, _blake2b16_bytes(t.encode("utf-8")) if t is not None else None) for r, t in deps.module_text_reads.items()),
        ((r, _blake2b16_bytes(b) if b is not None else None) for r, b in deps.module_bytes_reads.items()),
        deps.module_exists_probes.items(),
        ((u, rec, val) for (u, rec), val in deps.module_dir_entries.items()),
    )


def build_dep_index_from_disk_entry(entry: ValidationDiskEntry) -> ValidationDepIndex:
    """Build a per-donor dependency index from a persisted ValidationDiskEntry."""
    return build_validation_dep_index(
        ((r, h) for r, _st, h in entry.module_text_hashes),
        ((r, h) for r, _st, h in entry.module_bytes_hashes),
        entry.module_exists_probes,
        entry.module_dir_entries,
    )


def _is_config_scheme_uri(u_str: str) -> bool:
    return u_str.startswith("config://") or u_str.startswith("config.local://")


def build_validation_disk_entry(
    ctx: TaskContext,
    diagnostics: Sequence[MacroDiagnostic],
    deps: CompileDependencyRecorder,
    config_fps: Sequence[tuple[str, str]],
) -> ValidationDiskEntry:
    """Snapshot diagnostics, non-module probes/hashes, config hashes, and 4 module:// dep tables."""
    snapshot_ns = deps.recorded_at_ns if deps.recorded_at_ns > 0 else time.time_ns()
    mod_texts: list[tuple[str, Optional[tuple[bool, bool, int, int]], Optional[str]]] = []
    for rel_path, txt in sorted(deps.module_text_reads.items()):
        st = _stat_tuple(ctx, SemanticUri("module", rel_path))
        digest = _blake2b16_bytes(txt.encode("utf-8")) if txt is not None else None
        mod_texts.append((rel_path, st, digest))
    mod_bytes: list[tuple[str, Optional[tuple[bool, bool, int, int]], Optional[str]]] = []
    for rel_path, raw in sorted(deps.module_bytes_reads.items()):
        st = _stat_tuple(ctx, SemanticUri("module", rel_path))
        digest = _blake2b16_bytes(raw) if raw is not None else None
        mod_bytes.append((rel_path, st, digest))
    return ValidationDiskEntry(
        diagnostics=tuple(diagnostics),
        file_stats=tuple(sorted(deps.file_stats.items())),
        exists_probes=tuple(sorted(deps.exists_probes.items())),
        dir_entries=tuple((u, rec, val) for (u, rec), val in sorted(deps.dir_entries.items())),
        config_fingerprints=tuple(sorted(config_fps)),
        module_text_hashes=tuple(mod_texts),
        module_bytes_hashes=tuple(mod_bytes),
        module_exists_probes=tuple(sorted(deps.module_exists_probes.items())),
        module_dir_entries=tuple((u, rec, val) for (u, rec), val in sorted(deps.module_dir_entries.items())),
        written_at_ns=snapshot_ns,
        file_hashes=tuple(sorted(deps.file_hashes.items())),
    )


def _encode_stat_opt(st: Optional[tuple[bool, bool, int, int]]) -> Optional[list[object]]:
    return None if st is None else [st[0], st[1], st[2], st[3]]


def _decode_stat_opt(raw: object) -> Optional[tuple[bool, bool, int, int]]:
    if raw is None:
        return None
    if isinstance(raw, list) and len(raw) == 4 and type(raw[0]) is bool and type(raw[1]) is bool and type(raw[2]) is int and type(raw[3]) is int:
        return (raw[0], raw[1], raw[2], raw[3])
    raise ValueError("Invalid stat tuple")


def _encode_entry(entry: ValidationDiskEntry) -> dict[str, object]:
    return {
        "diagnostics": [
            {
                "call_id": d.call_id,
                "message": d.message,
                "line": d.line,
                "fix_hint": d.fix_hint,
                "severity": d.severity,
            }
            for d in entry.diagnostics
        ],
        "file_stats": [[u, _encode_stat_opt(st)] for u, st in entry.file_stats],
        "exists_probes": [[u, ex] for u, ex in entry.exists_probes],
        "dir_entries": [[u, rec, list(val) if val is not None else None] for u, rec, val in entry.dir_entries],
        "config_fingerprints": [[m, fp] for m, fp in entry.config_fingerprints],
        "module_text_hashes": [[r, _encode_stat_opt(st), h] for r, st, h in entry.module_text_hashes],
        "module_bytes_hashes": [[r, _encode_stat_opt(st), h] for r, st, h in entry.module_bytes_hashes],
        "module_exists_probes": [[r, ex] for r, ex in entry.module_exists_probes],
        "module_dir_entries": [[r, rec, list(val) if val is not None else None] for r, rec, val in entry.module_dir_entries],
        "written_at_ns": entry.written_at_ns,
        "file_hashes": [[u, h] for u, h in entry.file_hashes],
    }


def _decode_entry(raw: object) -> ValidationDiskEntry:
    if not isinstance(raw, Mapping):
        raise ValueError("Entry must be mapping")
    diags: list[MacroDiagnostic] = []
    for d in raw["diagnostics"]:
        sev: Literal["ERROR", "WARN"] = "WARN" if d["severity"] == "WARN" else "ERROR"
        line_val = d.get("line")
        diags.append(
            MacroDiagnostic(
                call_id=str(d["call_id"]),
                message=str(d["message"]),
                line=int(line_val) if type(line_val) is int else None,
                fix_hint=str(d.get("fix_hint", "")),
                severity=sev,
            )
        )
    return ValidationDiskEntry(
        diagnostics=tuple(diags),
        file_stats=tuple((str(u), _decode_stat_opt(st)) for u, st in raw["file_stats"]),
        exists_probes=tuple((str(u), bool(ex)) for u, ex in raw["exists_probes"]),
        dir_entries=tuple((str(u), bool(rec), tuple(str(x) for x in val) if val is not None else None) for u, rec, val in raw["dir_entries"]),
        config_fingerprints=tuple((str(m), str(fp)) for m, fp in raw["config_fingerprints"]),
        module_text_hashes=tuple((str(r), _decode_stat_opt(st), str(h) if h is not None else None) for r, st, h in raw["module_text_hashes"]),
        module_bytes_hashes=tuple((str(r), _decode_stat_opt(st), str(h) if h is not None else None) for r, st, h in raw["module_bytes_hashes"]),
        module_exists_probes=tuple((str(r), bool(ex)) for r, ex in raw["module_exists_probes"]),
        module_dir_entries=tuple((str(r), bool(rec), tuple(str(x) for x in val) if val is not None else None) for r, rec, val in raw["module_dir_entries"]),
        written_at_ns=int(raw["written_at_ns"]) if type(raw.get("written_at_ns")) is int else 0,
        file_hashes=tuple(
            (str(u), str(h) if h is not None else None) for u, h in raw.get("file_hashes", ())
        ),
    )


def load_validation_disk_cache(ctx: TaskContext) -> dict[str, ValidationDiskEntry]:
    """Fail-open load of bounded diagnostics-only validation cache from cache://."""
    try:
        if not ctx.vfs.exists(_VAL_CACHE_URI):
            return {}
        doc = json.loads(ctx.vfs.read_text(_VAL_CACHE_URI))
        if not isinstance(doc, Mapping) or doc.get("schema_version") != _VAL_CACHE_SCHEMA_VERSION:
            return {}
        raw_entries = doc.get("entries")
        if not isinstance(raw_entries, Mapping):
            return {}
        out: dict[str, ValidationDiskEntry] = {}
        for k, v in raw_entries.items():
            if type(k) is str and len(out) < _VAL_CACHE_MAX_ENTRIES:
                out[k] = _decode_entry(v)
        return out
    except (AttributeError, KeyError, TypeError, OSError, ValueError, YscbError):
        return {}


def save_validation_disk_cache(ctx: TaskContext, entries: Mapping[str, ValidationDiskEntry]) -> None:
    """Fail-open atomic write of bounded diagnostics-only validation cache to cache://."""
    try:
        snap = entries.copy() if isinstance(entries, dict) else dict(entries)
        items = list(snap.items())[-_VAL_CACHE_MAX_ENTRIES:]
        payload = {
            "schema_version": _VAL_CACHE_SCHEMA_VERSION,
            "entries": {k: _encode_entry(v) for k, v in items},
        }
        ctx.vfs.write_text(
            _VAL_CACHE_URI,
            json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
        )
    except (AttributeError, OSError, ValueError, YscbError):
        return


def _is_racy_clean(written_at_ns: int, mtime_ns: int) -> bool:
    """Return True iff file mtime is strictly older than the entry snapshot by at least _RACY_CLEAN_NS."""
    return written_at_ns > 0 and mtime_ns > 0 and (written_at_ns - mtime_ns) >= _RACY_CLEAN_NS


def _verify_live_module_hash_entry(
    ctx: TaskContext,
    rel_path: str,
    expected_stat: Optional[tuple[bool, bool, int, int]],
    expected_hash: Optional[str],
    *,
    is_text: bool,
    written_at_ns: int,
) -> bool:
    uri = SemanticUri("module", rel_path)
    cur_stat = _stat_tuple(ctx, uri)
    if cur_stat is None:
        return expected_stat is None and expected_hash is None
    if not cur_stat[0]:
        return expected_hash is None
    if (
        expected_stat is not None
        and cur_stat == expected_stat
        and _is_racy_clean(written_at_ns, cur_stat[3])
    ):
        return True
    try:
        if is_text:
            raw_b = ctx.vfs.read_text(uri).encode("utf-8")
        else:
            raw_b = ctx.vfs.read_bytes(uri)
    except FileNotFoundError:
        return expected_hash is None
    except (ValueError, YscbError, OSError):
        return False
    return expected_hash is not None and _blake2b16_bytes(raw_b) == expected_hash


def _read_uri_blake2b16(ctx: TaskContext, u_str: str) -> Optional[str]:
    try:
        return _blake2b16_bytes(ctx.vfs.read_bytes(u_str))
    except FileNotFoundError:
        try:
            return _blake2b16_bytes(ctx.vfs.read_text(u_str).encode("utf-8"))
        except FileNotFoundError:
            return None
        except (ValueError, YscbError, OSError):
            return ""
    except (ValueError, YscbError, OSError):
        return ""


def revalidate_vfs_probes(
    ctx: TaskContext,
    *,
    file_stats: Iterable[tuple[str, Optional[tuple[bool, bool, int, int]]]],
    exists_probes: Iterable[tuple[str, bool]],
    dir_entries: Iterable[tuple[str, bool, Optional[tuple[str, ...]]]],
    file_hashes: Optional[Mapping[str, Optional[str]] | Iterable[tuple[str, Optional[str]]]] = None,
    written_at_ns: int = 0,
    skip_config_schemes: bool = False,
) -> bool:
    """Revalidate non-module VFS stat/hash, exists, and directory listing probes."""
    hash_map: Mapping[str, Optional[str]]
    if file_hashes is None:
        hash_map = {}
    elif isinstance(file_hashes, Mapping):
        hash_map = file_hashes
    else:
        hash_map = dict(file_hashes)

    for u_str, expected in file_stats:
        if skip_config_schemes and _is_config_scheme_uri(u_str):
            continue
        cur = _stat_tuple(ctx, u_str)
        if cur != expected:
            return False
        if cur is not None and cur[0] and not cur[1] and not _is_racy_clean(written_at_ns, cur[3]):
            if u_str in hash_map:
                exp_h = hash_map[u_str]
                cur_h = _read_uri_blake2b16(ctx, u_str)
                if cur_h == "" or cur_h != exp_h:
                    return False
            elif file_hashes is not None:
                return False
    for u_str, expected_ex in exists_probes:
        if skip_config_schemes and _is_config_scheme_uri(u_str):
            continue
        try:
            if ctx.vfs.exists(u_str) != expected_ex:
                return False
        except (ValueError, YscbError, OSError):
            return False
    for u_str, recursive, expected_list in dir_entries:
        if skip_config_schemes and _is_config_scheme_uri(u_str):
            continue
        try:
            cur_list = tuple(str(e) for e in ctx.vfs.iter_entries(u_str, recursive=recursive))
        except (FileNotFoundError, NotADirectoryError):
            if expected_list is not None:
                return False
            continue
        except (ValueError, YscbError, OSError):
            return False
        if cur_list != expected_list:
            return False
    return True


def _verify_dir_rel_entries_match(
    ctx: TaskContext,
    dir_uri: SemanticUri,
    recursive: bool,
    expected_rels: Optional[tuple[str, ...]],
) -> bool:
    try:
        entries = tuple(ctx.vfs.iter_entries(dir_uri, recursive=recursive))
    except (FileNotFoundError, NotADirectoryError):
        return expected_rels is None
    except (ValueError, YscbError, OSError):
        return False
    if expected_rels is None:
        return False
    return _relative_entry_names(dir_uri, entries) == expected_rels


def revalidate_validation_disk_entry(
    ctx: TaskContext,
    entry: ValidationDiskEntry,
    inspect_config_fn: Callable[[TaskContext, str], tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]],
    compute_cfg_fp_fn: Callable[[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]], str],
    *,
    skip_module_deps: bool = False,
    skip_config_schemes: bool = False,
    skip_config_fingerprints: bool = False,
    prefetched_configs: Optional[Mapping[str, tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]]] = None,
    verified_config_fp_cache: Optional[BoundedFifoMap[tuple[str, str], tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]]] = None,
) -> bool:
    """Revalidate non-module probes, live configs, and optionally all 4 immutable module:// dep tables."""
    if not revalidate_vfs_probes(
        ctx,
        file_stats=entry.file_stats,
        exists_probes=entry.exists_probes,
        dir_entries=entry.dir_entries,
        file_hashes=entry.file_hashes,
        written_at_ns=entry.written_at_ns,
        skip_config_schemes=skip_config_schemes,
    ):
        return False
    if not skip_config_fingerprints:
        for mod_id, expected_fp in entry.config_fingerprints:
            if prefetched_configs is not None and mod_id in prefetched_configs:
                live_eff, live_sc = prefetched_configs[mod_id]
            else:
                live_eff, live_sc = inspect_config_fn(ctx, mod_id)
            if verified_config_fp_cache is not None:
                prev_pair = verified_config_fp_cache.get((mod_id, expected_fp))
                if (
                    isinstance(prev_pair, tuple)
                    and len(prev_pair) == 2
                    and prev_pair[0] == live_eff
                    and prev_pair[1] == live_sc
                ):
                    continue
            if compute_cfg_fp_fn(live_eff, live_sc) != expected_fp:
                return False
            if verified_config_fp_cache is not None:
                verified_config_fp_cache.put((mod_id, expected_fp), (live_eff, live_sc))
    if skip_module_deps:
        return True
    for rel_path, exp_stat, exp_hash in entry.module_text_hashes:
        if not _verify_live_module_hash_entry(
            ctx, rel_path, exp_stat, exp_hash, is_text=True, written_at_ns=entry.written_at_ns
        ):
            return False
    for rel_path, exp_stat, exp_hash in entry.module_bytes_hashes:
        if not _verify_live_module_hash_entry(
            ctx, rel_path, exp_stat, exp_hash, is_text=False, written_at_ns=entry.written_at_ns
        ):
            return False
    for rel_path, exp_ex in entry.module_exists_probes:
        try:
            if ctx.vfs.exists(SemanticUri("module", rel_path)) != exp_ex:
                return False
        except (ValueError, YscbError, OSError):
            return False
    for rel_path, recursive, exp_rels in entry.module_dir_entries:
        if not _verify_dir_rel_entries_match(ctx, SemanticUri("module", rel_path), recursive, exp_rels):
            return False
    return True


def _verify_source_file_hashed(
    ctx: TaskContext,
    src_uri: SemanticUri,
    expected_hash: Optional[str],
    *,
    is_text: bool,
    source_hash_cache: Optional[BoundedFifoMap[tuple[str, str], tuple[tuple[bool, bool, int, int], str, int]]],
    cache_root_key: str,
    seen_exists: dict[str, bool],
) -> bool:
    u_str = str(src_uri)
    cur_stat = _stat_tuple(ctx, src_uri)
    if cur_stat is not None:
        if not cur_stat[0]:
            seen_exists[u_str] = False
            return expected_hash is None
        seen_exists[u_str] = True
        if expected_hash is None or cur_stat[1]:
            return False
        if source_hash_cache is not None and cache_root_key:
            cached = source_hash_cache.get((cache_root_key, u_str))
            if (
                isinstance(cached, tuple)
                and len(cached) == 3
                and cached[0] == cur_stat
                and _is_racy_clean(cached[2], cur_stat[3])
            ):
                return cached[1] == expected_hash
    elif expected_hash is None:
        try:
            ex = ctx.vfs.exists(src_uri)
        except (ValueError, YscbError, OSError):
            return False
        seen_exists[u_str] = ex
        return not ex
    try:
        raw_b = ctx.vfs.read_bytes(src_uri)
    except FileNotFoundError:
        if is_text:
            try:
                raw_b = ctx.vfs.read_text(src_uri).encode("utf-8")
            except FileNotFoundError:
                seen_exists[u_str] = False
                return expected_hash is None
            except (ValueError, YscbError, OSError):
                return False
        else:
            seen_exists[u_str] = False
            return expected_hash is None
    except (ValueError, YscbError, OSError):
        return False
    seen_exists[u_str] = True
    cur_h = _blake2b16_bytes(raw_b)
    if source_hash_cache is not None and cache_root_key and cur_stat is not None and cur_stat[3] > 0:
        source_hash_cache.put((cache_root_key, u_str), (cur_stat, cur_h, time.time_ns()))
    return cur_h == expected_hash


def verify_donor_deps_against_source(
    ctx: TaskContext,
    *,
    module_id: str,
    source_root_uri: str,
    has_donor_tasks_index: bool,
    text_items: Iterable[tuple[str, Optional[str]]],
    bytes_items: Iterable[tuple[str, Optional[bytes | str]]],
    exists_items: Iterable[tuple[str, bool]],
    dir_items: Iterable[tuple[str, bool, Optional[tuple[str, ...]]]],
    hash_content: bool,
    source_hash_cache: Optional[BoundedFifoMap[tuple[str, str], tuple[tuple[bool, bool, int, int], str, int]]] = None,
    cache_root_key: str = "",
) -> bool:
    """Verify every recorded module://<donor>/... dependency matches source_root_uri."""
    prefix = f"{module_id}/"
    src_root = SemanticUri.parse(source_root_uri)
    tasks_index_rel = f"{module_id}/tasks.index.json" if has_donor_tasks_index else ""
    seen_exists: dict[str, bool] = {}

    def _map_rel(rel_path: str) -> Optional[SemanticUri]:
        if tasks_index_rel and rel_path == tasks_index_rel:
            return None
        if rel_path == module_id:
            return src_root
        if rel_path.startswith(prefix):
            return src_root.join(rel_path[len(prefix) :])
        return None

    for rel_path, expected_text in text_items:
        src_uri = _map_rel(rel_path)
        if src_uri is None:
            continue
        if hash_content:
            if not _verify_source_file_hashed(
                ctx,
                src_uri,
                expected_text,
                is_text=True,
                source_hash_cache=source_hash_cache,
                cache_root_key=cache_root_key,
                seen_exists=seen_exists,
            ):
                return False
            continue
        u_str = str(src_uri)
        if expected_text is None:
            try:
                ex = ctx.vfs.exists(src_uri)
                seen_exists[u_str] = ex
                if ex:
                    return False
            except (ValueError, YscbError, OSError):
                return False
            continue
        try:
            cur_val: Optional[str] = ctx.vfs.read_text(src_uri)
            seen_exists[u_str] = True
        except FileNotFoundError:
            seen_exists[u_str] = False
            cur_val = None
        except (ValueError, YscbError, OSError):
            return False
        if cur_val != expected_text:
            return False
    for rel_path, expected_bytes in bytes_items:
        src_uri = _map_rel(rel_path)
        if src_uri is None:
            continue
        if hash_content:
            exp_h = expected_bytes if isinstance(expected_bytes, str) else None
            if expected_bytes is not None and not isinstance(expected_bytes, str):
                exp_h = _blake2b16_bytes(expected_bytes)
            if not _verify_source_file_hashed(
                ctx,
                src_uri,
                exp_h,
                is_text=False,
                source_hash_cache=source_hash_cache,
                cache_root_key=cache_root_key,
                seen_exists=seen_exists,
            ):
                return False
            continue
        u_str = str(src_uri)
        try:
            cur_b: Optional[bytes | str] = ctx.vfs.read_bytes(src_uri)
            seen_exists[u_str] = True
        except FileNotFoundError:
            seen_exists[u_str] = False
            cur_b = None
        except (ValueError, YscbError, OSError):
            return False
        if cur_b != expected_bytes:
            return False
    for rel_path, expected_exists in exists_items:
        src_uri = _map_rel(rel_path)
        if src_uri is None:
            continue
        u_str = str(src_uri)
        if u_str in seen_exists:
            if seen_exists[u_str] != expected_exists:
                return False
            continue
        try:
            ex = ctx.vfs.exists(src_uri)
            seen_exists[u_str] = ex
            if ex != expected_exists:
                return False
        except (ValueError, YscbError, OSError):
            return False
    for rel_path, recursive, expected_rels in dir_items:
        src_uri = _map_rel(rel_path)
        if src_uri is None:
            continue
        if not _verify_dir_rel_entries_match(ctx, src_uri, recursive, expected_rels):
            return False
    return True


def verify_donor_matches_validation_entry(
    ctx: TaskContext,
    module_id: str,
    source_root_uri: str,
    has_donor_tasks_index: bool,
    entry: ValidationDiskEntry,
    *,
    dep_index: Optional[ValidationDepIndex] = None,
    source_hash_cache: Optional[BoundedFifoMap[tuple[str, str], tuple[tuple[bool, bool, int, int], str, int]]] = None,
    cache_root_key: str = "",
) -> bool:
    """Verify every recorded module://<donor>/... hashed dep matches source_root_uri."""
    if dep_index is not None:
        return verify_donor_deps_against_source(
            ctx,
            module_id=module_id,
            source_root_uri=source_root_uri,
            has_donor_tasks_index=has_donor_tasks_index,
            text_items=dep_index.text_by_mod.get(module_id, ()),
            bytes_items=dep_index.bytes_by_mod.get(module_id, ()),
            exists_items=dep_index.exists_by_mod.get(module_id, ()),
            dir_items=dep_index.dir_by_mod.get(module_id, ()),
            hash_content=True,
            source_hash_cache=source_hash_cache,
            cache_root_key=cache_root_key,
        )
    return verify_donor_deps_against_source(
        ctx,
        module_id=module_id,
        source_root_uri=source_root_uri,
        has_donor_tasks_index=has_donor_tasks_index,
        text_items=((r, h) for r, _st, h in entry.module_text_hashes),
        bytes_items=((r, h) for r, _st, h in entry.module_bytes_hashes),
        exists_items=entry.module_exists_probes,
        dir_items=entry.module_dir_entries,
        hash_content=True,
        source_hash_cache=source_hash_cache,
        cache_root_key=cache_root_key,
    )
