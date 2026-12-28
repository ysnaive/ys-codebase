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

from ._vfs_cache import CompileDependencyRecorder, _relative_entry_names
from .i18n import resolve_effective_locale_chain

_VAL_CACHE_URI: Final[SemanticUri] = SemanticUri("cache", "agents-workflow/compile_validation_cache.json")
_VAL_CACHE_SCHEMA_VERSION: Final[int] = 1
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


def build_validation_disk_entry(
    ctx: TaskContext,
    diagnostics: Sequence[MacroDiagnostic],
    deps: CompileDependencyRecorder,
    config_fps: Sequence[tuple[str, str]],
) -> ValidationDiskEntry:
    """Snapshot diagnostics, non-module probes, config hashes, and 4 module:// dep tables."""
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
        items = list(entries.items())[-_VAL_CACHE_MAX_ENTRIES:]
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


def _verify_live_module_hash_entry(
    ctx: TaskContext,
    rel_path: str,
    expected_stat: Optional[tuple[bool, bool, int, int]],
    expected_hash: Optional[str],
    *,
    is_text: bool,
    now_ns: int,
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
        and cur_stat[3] > 0
        and abs(now_ns - cur_stat[3]) >= _RACY_CLEAN_NS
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


def revalidate_vfs_probes(
    ctx: TaskContext,
    *,
    file_stats: Iterable[tuple[str, Optional[tuple[bool, bool, int, int]]]],
    exists_probes: Iterable[tuple[str, bool]],
    dir_entries: Iterable[tuple[str, bool, Optional[tuple[str, ...]]]],
) -> bool:
    """Revalidate non-module VFS stat, exists, and directory listing probes."""
    for u_str, expected in file_stats:
        cur = _stat_tuple(ctx, u_str)
        if cur != expected:
            return False
    for u_str, expected_ex in exists_probes:
        try:
            if ctx.vfs.exists(u_str) != expected_ex:
                return False
        except (ValueError, YscbError, OSError):
            return False
    for u_str, recursive, expected_list in dir_entries:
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
) -> bool:
    """Revalidate non-module probes, live configs, and optionally all 4 immutable module:// dep tables."""
    if not revalidate_vfs_probes(
        ctx,
        file_stats=entry.file_stats,
        exists_probes=entry.exists_probes,
        dir_entries=entry.dir_entries,
    ):
        return False
    for mod_id, expected_fp in entry.config_fingerprints:
        live_eff, live_sc = inspect_config_fn(ctx, mod_id)
        if compute_cfg_fp_fn(live_eff, live_sc) != expected_fp:
            return False
    if skip_module_deps:
        return True
    now_ns = time.time_ns()
    for rel_path, exp_stat, exp_hash in entry.module_text_hashes:
        if not _verify_live_module_hash_entry(ctx, rel_path, exp_stat, exp_hash, is_text=True, now_ns=now_ns):
            return False
    for rel_path, exp_stat, exp_hash in entry.module_bytes_hashes:
        if not _verify_live_module_hash_entry(ctx, rel_path, exp_stat, exp_hash, is_text=False, now_ns=now_ns):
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
) -> bool:
    """Verify every recorded module://<donor>/... dependency matches source_root_uri."""
    prefix = f"{module_id}/"
    src_root = SemanticUri.parse(source_root_uri)
    tasks_index_rel = f"{module_id}/tasks.index.json" if has_donor_tasks_index else ""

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
        if expected_text is None:
            try:
                if ctx.vfs.exists(src_uri):
                    return False
            except (ValueError, YscbError, OSError):
                return False
            continue
        if hash_content:
            try:
                cur_val: Optional[str] = _blake2b16_bytes(ctx.vfs.read_bytes(src_uri))
            except FileNotFoundError:
                try:
                    cur_val = _blake2b16_bytes(ctx.vfs.read_text(src_uri).encode("utf-8"))
                except FileNotFoundError:
                    cur_val = None
                except (ValueError, YscbError, OSError):
                    return False
            except (ValueError, YscbError, OSError):
                return False
        else:
            try:
                cur_val = ctx.vfs.read_text(src_uri)
            except FileNotFoundError:
                cur_val = None
            except (ValueError, YscbError, OSError):
                return False
        if cur_val != expected_text:
            return False
    for rel_path, expected_bytes in bytes_items:
        src_uri = _map_rel(rel_path)
        if src_uri is None:
            continue
        try:
            raw_b = ctx.vfs.read_bytes(src_uri)
            cur_b: Optional[bytes | str] = _blake2b16_bytes(raw_b) if hash_content else raw_b
        except FileNotFoundError:
            cur_b = None
        except (ValueError, YscbError, OSError):
            return False
        if cur_b != expected_bytes:
            return False
    for rel_path, expected_exists in exists_items:
        src_uri = _map_rel(rel_path)
        if src_uri is None:
            continue
        try:
            if ctx.vfs.exists(src_uri) != expected_exists:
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
) -> bool:
    """Verify every recorded module://<donor>/... hashed dep matches source_root_uri."""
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
    )
