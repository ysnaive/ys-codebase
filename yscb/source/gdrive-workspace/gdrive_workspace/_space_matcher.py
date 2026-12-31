"""Pure-SDK conservative fast matcher for /gdws_sync baseline paths (falls back on any edge case)."""

from __future__ import annotations

from dataclasses import dataclass
import sys
from typing import Final, Literal, Optional, Sequence

from core.surface.sdk import ErrorCode, SemanticUri, SpaceSpec, TaskContext, YscbError

from .config import SYNC_SPACE_NAME

_IS_WIN: Final[bool] = sys.platform == "win32"
_WILDCARD_CHARS: Final[frozenset[str]] = frozenset("*?[]")
_UNIVERSAL_GLOBS: Final[frozenset[str]] = frozenset({"*", "**", "**/*"})
_YSCB_PROTECTED_FIRST: Final[frozenset[str]] = frozenset(
    {
        ".modules",
        ".build",
        ".mirror",
        ".snapshots",
        ".temp",
        ".venv",
        ".cache",
        "config.local",
        "storage.local",
    }
)
_YSCB_PROTECTED_TWO_SEG: Final[frozenset[str]] = frozenset(
    {
        "config/core",
        "storage/core",
    }
)


def _normcase(text: str) -> str:
    return text.lower() if _IS_WIN else text


@dataclass(frozen=True, slots=True)
class _SimpleRuleSet:
    has_all: bool
    exact_names: frozenset[str]
    ext_suffixes: tuple[str, ...]
    rel_exact: frozenset[str]
    rel_prefixes: tuple[str, ...]

    def matches(self, project_rel: str, entry_rel: str, parts: tuple[str, ...]) -> bool:
        if self.has_all:
            return True
        if self.exact_names and any(seg in self.exact_names for seg in parts):
            return True
        if self.ext_suffixes and any(seg.endswith(self.ext_suffixes) for seg in parts):
            return True
        if self.rel_exact or self.rel_prefixes:
            for rel_v in (project_rel, entry_rel):
                if not rel_v:
                    continue
                if rel_v in self.rel_exact:
                    return True
                if self.rel_prefixes and rel_v.startswith(self.rel_prefixes):
                    return True
        return False


def _compile_simple_rules(patterns: Sequence[str]) -> Optional[_SimpleRuleSet]:
    has_all = False
    exact_names: set[str] = set()
    ext_suffixes: list[str] = []
    rel_exact: set[str] = set()
    rel_prefixes: list[str] = []
    for raw_item in patterns:
        raw = raw_item.strip()
        if not raw or raw.startswith("#"):
            continue
        norm_raw = raw.replace("\\", "/")
        if "://" in norm_raw:
            return None
        if norm_raw.endswith("/") and norm_raw != "/":
            return None
        had_path_slash = "/" in norm_raw.rstrip("/")
        clean_pat = norm_raw.strip("/")
        if not clean_pat:
            continue
        if clean_pat in _UNIVERSAL_GLOBS and not norm_raw.startswith("/"):
            has_all = True
            continue
        if clean_pat.endswith("/**"):
            return None
        has_wild = any(ch in _WILDCARD_CHARS for ch in clean_pat)
        norm_pat = _normcase(clean_pat)
        if "/" in norm_pat or had_path_slash:
            if has_wild:
                return None
            rel_exact.add(norm_pat)
            rel_prefixes.append(f"{norm_pat}/")
        elif not has_wild:
            exact_names.add(norm_pat)
        elif norm_pat.startswith("*.") and not any(ch in _WILDCARD_CHARS for ch in norm_pat[1:]):
            ext_suffixes.append(norm_pat[1:])
        else:
            return None
    return _SimpleRuleSet(
        has_all=has_all,
        exact_names=frozenset(exact_names),
        ext_suffixes=tuple(dict.fromkeys(ext_suffixes)),
        rel_exact=frozenset(rel_exact),
        rel_prefixes=tuple(dict.fromkeys(rel_prefixes)),
    )


@dataclass(frozen=True, slots=True)
class _CompiledEntry:
    entry_uri: SemanticUri
    ws_prefix: str
    norm_ws_prefix_slash: str
    depth: int
    under_yscb_root: bool


@dataclass(frozen=True, slots=True)
class _CompiledSyncSpace:
    entries: tuple[_CompiledEntry, ...]
    include: _SimpleRuleSet
    exclude: _SimpleRuleSet
    pos_compose: tuple[_CompiledSyncSpace, ...]
    neg_compose: tuple[_CompiledSyncSpace, ...]

    def match_entry(
        self, rp: str, norm_rp: str, parts: tuple[str, ...], *, in_yscb: bool
    ) -> Optional[tuple[SemanticUri, str]]:
        hit: Optional[tuple[SemanticUri, str]] = None
        for ent in self.entries:
            if in_yscb and not ent.under_yscb_root:
                continue
            if not ent.ws_prefix:
                ent_rel = rp
                norm_ent_rel = norm_rp
            elif norm_rp.startswith(ent.norm_ws_prefix_slash):
                ent_rel = rp[len(ent.ws_prefix) + 1 :]
                norm_ent_rel = norm_rp[len(ent.norm_ws_prefix_slash) :]
            else:
                continue
            if self.exclude.matches(norm_rp, norm_ent_rel, parts):
                continue
            if self.include.matches(norm_rp, norm_ent_rel, parts):
                hit = (ent.entry_uri, ent_rel)
                break
        if hit is None:
            for child in self.pos_compose:
                child_hit = child.match_entry(rp, norm_rp, parts, in_yscb=in_yscb)
                if child_hit is not None:
                    hit = child_hit
                    break
        if hit is not None:
            for neg in self.neg_compose:
                if neg.match_entry(rp, norm_rp, parts, in_yscb=in_yscb) is not None:
                    return None
            return hit
        return None


class SyncSpaceFastMatcher:
    """In-memory /gdws_sync evaluator for missing baseline paths with VFS existence/symlink check."""

    __slots__ = (
        "_ctx",
        "_sync_specs",
        "_known_local_dirs",
        "_yscb_prefix_slash_norm",
        "_exact_entry_prefixes",
        "_has_non_project_owner",
        "_has_neg_compose",
    )

    def __init__(
        self,
        ctx: TaskContext,
        sync_specs: tuple[_CompiledSyncSpace, ...],
        known_local_dirs: frozenset[str],
        yscb_rel_prefix: str,
        exact_entry_prefixes: frozenset[str],
        *,
        has_non_project_owner: bool = False,
        has_neg_compose: bool = False,
    ) -> None:
        self._ctx = ctx
        self._sync_specs = sync_specs
        self._known_local_dirs = known_local_dirs
        self._yscb_prefix_slash_norm = f"{_normcase(yscb_rel_prefix)}/" if yscb_rel_prefix else ""
        self._exact_entry_prefixes = exact_entry_prefixes
        self._has_non_project_owner = has_non_project_owner
        self._has_neg_compose = has_neg_compose

    def try_match(
        self,
        rel_path: str,
        *,
        allow_out_of_space: bool = False,
    ) -> Optional[Literal["in_space", "out_of_space", "security_denied"]]:
        """Return exact space verdict for a deleted baseline path, or None to fall back to match_spaces."""
        if "/" not in rel_path:
            return None
        parent_dir, leaf = rel_path.rsplit("/", 1)
        if not parent_dir or _normcase(parent_dir) not in self._known_local_dirs:
            return None
        if not leaf or leaf.startswith(".") or _normcase(leaf).endswith(("~", ".tmp")):
            return None

        norm_rp = _normcase(rel_path)
        if len(norm_rp) != len(rel_path):
            return None
        if norm_rp in self._exact_entry_prefixes:
            return None
        in_yscb = bool(self._yscb_prefix_slash_norm and norm_rp.startswith(self._yscb_prefix_slash_norm))
        is_source_core = False
        if in_yscb:
            rel_yscb = norm_rp[len(self._yscb_prefix_slash_norm) :].lower()
            slash_idx = rel_yscb.find("/")
            if slash_idx == -1:
                return None
            first_seg = rel_yscb[:slash_idx]
            if first_seg.startswith((".staging_", ".tmp_")) or first_seg in _YSCB_PROTECTED_FIRST:
                return None
            if first_seg == "config" and self._has_non_project_owner:
                return None
            rest_yscb = rel_yscb[slash_idx + 1 :]
            slash2 = rest_yscb.find("/")
            second_seg = rest_yscb if slash2 == -1 else rest_yscb[:slash2]
            two_seg = f"{first_seg}/{second_seg}"
            if two_seg in _YSCB_PROTECTED_TWO_SEG:
                return None
            if two_seg == "source/core":
                if self._has_neg_compose:
                    return None
                is_source_core = True
        parts = tuple(norm_rp.split("/"))

        matched_entry: Optional[tuple[SemanticUri, str]] = None
        for spec in self._sync_specs:
            hit = spec.match_entry(rel_path, norm_rp, parts, in_yscb=in_yscb)
            if hit is not None:
                matched_entry = hit
                break

        if is_source_core and (matched_entry is None or matched_entry[0].scheme != "module.source"):
            return None

        if matched_entry is None:
            return "out_of_space" if allow_out_of_space else None

        ent_uri, ent_rel = matched_entry
        base_rel = ent_uri.rel_path.rstrip("/")
        full_rel = f"{base_rel}/{ent_rel}" if base_rel else ent_rel
        cand_uri = SemanticUri(scheme=ent_uri.scheme, rel_path=full_rel)
        try:
            st = self._ctx.vfs.stat(cand_uri)
        except YscbError as exc:
            if exc.detail.code in (ErrorCode.ACCESS_DENIED, ErrorCode.SECURITY_GATED):
                return "security_denied"
            return None
        except ValueError:
            return None
        if st.exists:
            return None
        return "in_space"


def build_sync_space_fast_matcher(
    ctx: TaskContext,
    *,
    workspace_roots: tuple[str, str, str],
    known_local_paths: frozenset[str],
) -> Optional[SyncSpaceFastMatcher]:
    """Compile visible /gdws_sync SpaceSpecs via a single list_spaces() RPC; return None to fall back."""
    host_root, project_root, yscb_prefix = workspace_roots
    host_norm = host_root.replace("\\", "/").rstrip("/") if host_root else ""
    proj_norm = project_root.replace("\\", "/").rstrip("/") if project_root else ""
    ws_str = str(ctx.workspace_root).replace("\\", "/").rstrip("/")
    host_cmp = _normcase(host_norm)
    proj_cmp = _normcase(proj_norm)
    ws_cmp = _normcase(ws_str)
    separated = bool(host_cmp and proj_cmp and host_cmp != proj_cmp)
    base_root_norm = proj_norm or host_norm or ws_str
    if not base_root_norm:
        return None
    base_root_cmp = _normcase(base_root_norm)
    if len(base_root_cmp) != len(base_root_norm) or len(host_cmp) != len(host_norm):
        return None
    if separated:
        yscb_rel_prefix = yscb_prefix.replace("\\", "/").rstrip("/") if yscb_prefix else ""
    elif ws_cmp.startswith(base_root_cmp + "/"):
        if len(ws_cmp) != len(ws_str):
            return None
        yscb_rel_prefix = ws_str[len(base_root_norm) + 1 :]
    else:
        yscb_rel_prefix = ""
    yscb_rel_prefix_cmp = _normcase(yscb_rel_prefix)

    try:
        all_specs: Sequence[SpaceSpec] = ctx.spaces.list_spaces()
    except (AttributeError, YscbError):
        return None
    sync_specs = [sp for sp in all_specs if sp.space_id.name == SYNC_SPACE_NAME and sp.space_id.owner != ""]
    if not sync_specs:
        return None

    specs_by_str: dict[str, SpaceSpec] = {str(sp.space_id): sp for sp in all_specs}
    compiled_cache: dict[str, _CompiledSyncSpace] = {}
    visiting: set[str] = set()

    def _entry_ws_prefix(ent_norm: str) -> Optional[str]:
        ent_cmp = _normcase(ent_norm)
        if len(ent_cmp) != len(ent_norm):
            return None
        if ent_cmp == base_root_cmp:
            return ""
        if ent_cmp.startswith(base_root_cmp + "/"):
            return ent_norm[len(base_root_norm) + 1 :]
        if separated and host_cmp and yscb_rel_prefix_cmp:
            yscb_host_cmp = f"{host_cmp}/{yscb_rel_prefix_cmp}"
            if ent_cmp == yscb_host_cmp or ent_cmp.startswith(yscb_host_cmp + "/"):
                return ent_norm[len(host_norm) + 1 :]
        return None

    def _compile_spec(sp: SpaceSpec) -> Optional[_CompiledSyncSpace]:
        sid_str = str(sp.space_id)
        if sid_str in compiled_cache:
            return compiled_cache[sid_str]
        if sid_str in visiting or sp.presets:
            return None
        visiting.add(sid_str)
        eff_include = sp.include
        if sp.space_id.name != "gitignore" and not any(p.strip() for p in eff_include):
            eff_include = ("*",)
        inc = _compile_simple_rules(eff_include)
        exc = _compile_simple_rules(sp.exclude)
        if inc is None or exc is None:
            return None

        comp_entries: list[_CompiledEntry] = []
        for ent_uri in sp.entries:
            if ent_uri.uses_module_placeholder:
                return None
            try:
                ent_hp = ctx.vfs.try_get_physical_path(ent_uri)
            except (YscbError, ValueError):
                return None
            if ent_hp is None:
                return None
            ent_norm = str(ent_hp).replace("\\", "/").rstrip("/")
            ent_ws_prefix = _entry_ws_prefix(ent_norm)
            if ent_ws_prefix is None:
                return None
            norm_ws_prefix = _normcase(ent_ws_prefix)
            if len(norm_ws_prefix) != len(ent_ws_prefix):
                return None
            under_yscb = bool(
                yscb_rel_prefix_cmp
                and (
                    norm_ws_prefix == yscb_rel_prefix_cmp
                    or norm_ws_prefix.startswith(yscb_rel_prefix_cmp + "/")
                )
            )
            depth = len([seg for seg in ent_norm.split("/") if seg])
            comp_entries.append(
                _CompiledEntry(
                    ent_uri,
                    ent_ws_prefix,
                    f"{norm_ws_prefix}/" if norm_ws_prefix else "",
                    depth,
                    under_yscb,
                )
            )
        comp_entries.sort(key=lambda e: e.depth, reverse=True)

        pos_children: list[_CompiledSyncSpace] = []
        neg_children: list[_CompiledSyncSpace] = []
        for item in sp.compose:
            is_neg = item.startswith("!")
            target_key = item[1:].strip() if is_neg else item
            child_sp = specs_by_str.get(target_key)
            if child_sp is None:
                return None
            child_comp = _compile_spec(child_sp)
            if child_comp is None:
                return None
            if is_neg:
                neg_children.append(child_comp)
            else:
                pos_children.append(child_comp)

        visiting.discard(sid_str)
        res = _CompiledSyncSpace(
            entries=tuple(comp_entries),
            include=inc,
            exclude=exc,
            pos_compose=tuple(pos_children),
            neg_compose=tuple(neg_children),
        )
        compiled_cache[sid_str] = res
        return res

    compiled_roots: list[_CompiledSyncSpace] = []
    for sp in sync_specs:
        comp = _compile_spec(sp)
        if comp is None:
            return None
        compiled_roots.append(comp)

    exact_entry_prefixes = frozenset(
        _normcase(ent.ws_prefix)
        for comp in compiled_cache.values()
        for ent in comp.entries
        if ent.ws_prefix
    )
    known_local_dirs = frozenset(
        _normcase(p.rsplit("/", 1)[0]) for p in known_local_paths if "/" in p
    )
    has_non_project_owner = any(
        specs_by_str[sid].space_id.owner not in ("", "project") and comp.entries
        for sid, comp in compiled_cache.items()
    )
    has_neg_compose = any(comp.neg_compose for comp in compiled_cache.values())
    return SyncSpaceFastMatcher(
        ctx,
        tuple(compiled_roots),
        known_local_dirs,
        yscb_rel_prefix,
        exact_entry_prefixes,
        has_non_project_owner=has_non_project_owner,
        has_neg_compose=has_neg_compose,
    )
