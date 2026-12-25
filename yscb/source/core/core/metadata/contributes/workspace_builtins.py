"""職責：定義內建擴充點、保留路徑守門與清單／語系載入；不做拓撲聚合與執行期服務註冊。
信任：HostPath/ConfigStore 已驗型別；manifest/語系 JSON 與候選路徑不可信，強制 O_NOFOLLOW 與限額檢查。
並發與 I/O：全無可變全域狀態且掃描皆唯讀。
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Final, Mapping, Optional

from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    try_resolve_contained_subpath,
)
from core.foundation import (
    HostPath,
    LocaleCatalog,
    ModuleId,
    SemVer4,
    YscbError,
    strict_parse_json_object,
)
from core.metadata.config import ConfigStore, ModuleManifest, parse_locale_chain_tokens, parse_manifest_dict
from core.metadata.contributes.aggregator import ContributesAggregator
from core.metadata.contributes.spec import ExtensionPointSpec, MergeStrategy

_CORE_ID: Final[ModuleId] = ModuleId("core")
_MODULES_DIR: Final[str] = ".modules"


_PROTECTED_YSCB_SUBTREES: Final[tuple[str, ...]] = (
    ".modules",
    ".build",
    ".mirror",
    ".snapshots",
    ".temp",
    ".venv",
    "config/core",
    "config.local/core",
    "storage/core",
    "storage/project",
    "storage.local/core",
    "storage.local/project",
    ".cache/core",
    ".cache/project",
    ".cache/locks",
    ".cache/wheels",
    ".cache/daemon",
    ".cache/logs",
    ".cache/tasks.index.json",
)
_RESERVED_STORAGE_SECOND_SEGS: Final[frozenset[str]] = frozenset(
    {"core", "locks", "wheels", "daemon", "logs", "project"}
)
_ISOLATED_YSCB_SUBTREES: Final[tuple[str, ...]] = (
    "config",
    "config.local",
    "storage",
    "storage.local",
    ".cache",
)
_HOST_CONTROL_FILENAMES: Final[frozenset[str]] = frozenset(
    {
        "yscb.config.json",
        "yscb.config.local.json",
        "yscb.py",
        ".gitignore",
    }
)


_PROTECTED_YSCB_SUBTREES_CF: Final[tuple[str, ...]] = tuple(s.casefold() for s in _PROTECTED_YSCB_SUBTREES)
_ISOLATED_YSCB_SUBTREES_CF: Final[tuple[str, ...]] = tuple(s.casefold() for s in _ISOLATED_YSCB_SUBTREES)
_HOST_CONTROL_FILENAMES_CF: Final[frozenset[str]] = frozenset(n.casefold() for n in _HOST_CONTROL_FILENAMES)


def _posix_is_proper_ancestor(anc: str, desc: str) -> bool:
    """兩正規化 POSIX 絕對路徑字串 -> 判斷 anc 是否為 desc 之真祖先（無 I/O） -> 回傳 bool。"""
    if anc == "/":
        return len(desc) > 1 and desc.startswith("/")
    a_len = len(anc)
    return len(desc) > a_len and desc.startswith(anc) and desc[a_len] == "/"


def _posix_rel_parts(desc: str, anc: str) -> Optional[tuple[str, ...]]:
    """兩正規化 POSIX 絕對路徑字串 -> 取 desc 相對 anc 之分段元組（相等回 ()，無關回 None） -> 回傳 tuple 或 None。"""
    if desc == anc:
        return ()
    if anc == "/":
        return tuple(s for s in desc[1:].split("/") if s) if desc.startswith("/") else None
    a_len = len(anc)
    if len(desc) > a_len and desc.startswith(anc) and desc[a_len] == "/":
        return tuple(desc[a_len + 1 :].split("/"))
    return None


def _posix_parent_and_name(raw_path: str) -> tuple[str, str]:
    """正規化 POSIX 絕對路徑字串 -> 拆為 (parent_str, name) -> 回傳二元組。"""
    if raw_path == "/":
        return ("/", "")
    idx = raw_path.rfind("/")
    if idx <= 0:
        return ("/", raw_path[1:] if idx == 0 else raw_path)
    return (raw_path[:idx], raw_path[idx + 1 :])


# Why: 全程 casefold 比對，防大小寫不敏感系統繞過 .git、config 或跨模組 storage 隔離。
def is_control_plane_reserved_path(
    hp: HostPath,
    *,
    yscb_root: HostPath,
    host_dir: HostPath,
    project_root: Optional[HostPath],
    project_root_disabled: bool = False,
    owner: Optional[str] = None,
    allow_any_module_storage: bool = False,
    authorized_schemes: frozenset[str] = frozenset(),
) -> bool:
    """HostPath、邊界與 owner -> 以 casefold 比對 .git、保護樹與跨模組區（無I/O） -> 觸禁區回傳 True。"""
    if owner == "core":
        return False
    if os.name != "nt":
        p_s = str(hp)
        yscb_s = str(yscb_root)
        host_s = str(host_dir)
        if _posix_is_proper_ancestor(p_s, yscb_s) or _posix_is_proper_ancestor(p_s, host_s) or p_s == host_s:
            return True
        eff_proj_s: Optional[str] = (
            None
            if project_root_disabled
            else (str(project_root) if project_root is not None else None)
        )
        rel_yscb = _posix_rel_parts(p_s, yscb_s)
        if rel_yscb is not None:
            norm_segs = [seg.casefold() for seg in rel_yscb if seg and seg != "."]
            if not norm_segs or any(seg == ".git" for seg in norm_segs):
                return True
            norm_rel = "/".join(norm_segs)
            for prot_norm in _PROTECTED_YSCB_SUBTREES_CF:
                if (
                    norm_rel == prot_norm
                    or norm_rel.startswith(f"{prot_norm}/")
                    or prot_norm.startswith(f"{norm_rel}/")
                ):
                    return True
            iso_hit = any(
                norm_rel == iso_n or norm_rel.startswith(f"{iso_n}/") or iso_n.startswith(f"{norm_rel}/")
                for iso_n in _ISOLATED_YSCB_SUBTREES_CF
            )
            if iso_hit:
                top = norm_segs[0]
                if top in ("config", "config.local"):
                    return True
                if allow_any_module_storage:
                    if not (len(norm_segs) >= 2 and top in ("storage", "storage.local", ".cache")):
                        return True
                    seg_mod = rel_yscb[1] if len(rel_yscb) >= 2 else ""
                    if seg_mod.casefold() in _RESERVED_STORAGE_SECOND_SEGS:
                        return True
                    try:
                        _ = ModuleId(seg_mod)
                    except ValueError:
                        return True
                else:
                    if owner is None or owner in ("", "project"):
                        return True
                    owner_nc = owner.casefold()
                    allowed_prefixes = (
                        f"storage/{owner_nc}",
                        f"storage.local/{owner_nc}",
                        f".cache/{owner_nc}",
                    )
                    if not any(norm_rel == pfx or norm_rel.startswith(f"{pfx}/") for pfx in allowed_prefixes):
                        return True
            else:
                top_seg = norm_segs[0]
                if top_seg in _HOST_CONTROL_FILENAMES_CF or top_seg.startswith((".staging_", ".tmp_")) or top_seg == ".yscbignore":
                    return True
                overlaps_project = (
                    eff_proj_s is not None
                    and (yscb_s == eff_proj_s or _posix_is_proper_ancestor(yscb_s, eff_proj_s))
                    and (p_s == eff_proj_s or _posix_is_proper_ancestor(eff_proj_s, p_s))
                )
                if top_seg == "source":
                    is_own_source = (
                        owner is not None
                        and owner not in ("", "project")
                        and len(norm_segs) >= 2
                        and norm_segs[1] == owner.casefold()
                    )
                    if not (
                        overlaps_project
                        or allow_any_module_storage
                        or ("module.source" in authorized_schemes)
                        or is_own_source
                    ):
                        return True
                elif yscb_s == host_s or owner is None:
                    if not (overlaps_project or allow_any_module_storage):
                        return True
        elif _posix_is_proper_ancestor(host_s, p_s) and not allow_any_module_storage:
            if eff_proj_s is None or not (p_s == eff_proj_s or _posix_is_proper_ancestor(eff_proj_s, p_s)):
                return True
        p_parent, p_name = _posix_parent_and_name(p_s)
        p_name_cf = p_name.casefold()
        if p_parent == host_s and p_name_cf in _HOST_CONTROL_FILENAMES_CF:
            return True
        proj_s = str(project_root) if project_root is not None else None
        if proj_s is not None and p_parent == proj_s and p_name_cf == ".gitignore":
            return True
        for base_s in (host_s, proj_s):
            if base_s is None:
                continue
            rel_out = _posix_rel_parts(p_s, base_s)
            if rel_out is not None and any(seg.casefold() == ".git" for seg in rel_out):
                return True
        return False

    p = hp.path
    yscb_p = yscb_root.path
    host_p = host_dir.path
    if p in yscb_p.parents or p in host_p.parents or p == host_p:
        return True
    eff_proj_p: Optional[Path] = (
        None
        if project_root_disabled
        else (project_root.path if project_root is not None else None)
    )
    if p == yscb_p or yscb_p in p.parents:
        rel_parts = () if p == yscb_p else p.relative_to(yscb_p).parts
        norm_segs = [seg.casefold() for seg in rel_parts if seg and seg != "."]
        if not norm_segs or any(seg == ".git" for seg in norm_segs):
            return True
        norm_rel = "/".join(norm_segs)
        for prot_norm in _PROTECTED_YSCB_SUBTREES_CF:
            if (
                norm_rel == prot_norm
                or norm_rel.startswith(f"{prot_norm}/")
                or prot_norm.startswith(f"{norm_rel}/")
            ):
                return True
        iso_norms = _ISOLATED_YSCB_SUBTREES_CF
        iso_hit = any(
            norm_rel == iso_n or norm_rel.startswith(f"{iso_n}/") or iso_n.startswith(f"{norm_rel}/")
            for iso_n in iso_norms
        )
        if iso_hit:
            top = norm_segs[0]
            if top in ("config", "config.local"):
                return True
            if allow_any_module_storage:
                if not (
                    len(norm_segs) >= 2
                    and top in ("storage", "storage.local", ".cache")
                ):
                    return True
                seg_mod = rel_parts[1] if len(rel_parts) >= 2 else ""
                if seg_mod.casefold() in _RESERVED_STORAGE_SECOND_SEGS:
                    return True
                try:
                    _ = ModuleId(seg_mod)
                except ValueError:
                    return True
            else:
                if owner is None or owner in ("", "project"):
                    return True
                owner_nc = owner.casefold()
                allowed_prefixes = (
                    f"storage/{owner_nc}",
                    f"storage.local/{owner_nc}",
                    f".cache/{owner_nc}",
                )
                if not any(norm_rel == pfx or norm_rel.startswith(f"{pfx}/") for pfx in allowed_prefixes):
                    return True
        else:
            top_seg = norm_segs[0]
            if top_seg in _HOST_CONTROL_FILENAMES_CF or top_seg.startswith((".staging_", ".tmp_")) or top_seg == ".yscbignore":
                return True
            overlaps_project = (
                eff_proj_p is not None
                and (yscb_p == eff_proj_p or yscb_p in eff_proj_p.parents)
                and (p == eff_proj_p or eff_proj_p in p.parents)
            )
            if top_seg == "source":
                is_own_source = (
                    owner is not None
                    and owner not in ("", "project")
                    and len(norm_segs) >= 2
                    and norm_segs[1] == owner.casefold()
                )
                if not (
                    overlaps_project
                    or allow_any_module_storage
                    or ("module.source" in authorized_schemes)
                    or is_own_source
                ):
                    return True
            elif yscb_p == host_p or owner is None:
                if not (overlaps_project or allow_any_module_storage):
                    return True
    elif host_p in p.parents and not allow_any_module_storage:
        if eff_proj_p is None or not (p == eff_proj_p or eff_proj_p in p.parents):
            return True

    if p.parent == host_p and p.name.casefold() in _HOST_CONTROL_FILENAMES_CF:
        return True
    if project_root is not None and p.parent == project_root.path and p.name.casefold() == ".gitignore":
        return True
    for base_dir in (host_p, project_root.path if project_root is not None else None):
        if base_dir is None:
            continue
        try:
            rel_parts_out = p.relative_to(base_dir).parts
        except ValueError:
            continue
        if any(seg.casefold() == ".git" for seg in rel_parts_out):
            return True
    return False



@dataclass(frozen=True, slots=True)
class CoreUriSchemeContribution:
    """uri_schemes 項目契約。Post-init Invariants：frozen/slots 不可變。"""

    token: Optional[str] = None
    target_uri: Optional[str] = None
    config_binding: Optional[str] = None
    provider_module: Optional[str] = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class CoreSpaceContribution:
    """spaces 項目契約。Post-init Invariants：frozen/slots 不可變。"""

    entries: tuple[str, ...] = ()
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    presets: tuple[str, ...] = ()
    compose: tuple[str, ...] = ()
    watch: Optional[bool] = None
    hash_policy: str = "adaptive"
    description: str = ""


@dataclass(frozen=True, slots=True)
class CoreGatedAllowRule:
    """gated_allow_rules 項目契約。Post-init Invariants：frozen/slots 不可變。"""

    pattern: Optional[str] = None
    description: str = ""
    enabled: bool = True


def core_builtin_extension_points() -> tuple[ExtensionPointSpec[object], ...]:
    """無參數 -> 組裝 uri_schemes、spaces、locales、gated_allow_rules 四項 ExtensionPointSpec（無I/O） -> 回傳元組。"""
    return (
        ExtensionPointSpec(
            name="uri_schemes",
            payload_type=dict[str, CoreUriSchemeContribution],
            description="Semantic VFS URI scheme declarations contributed to core.",
            merge_strategy=MergeStrategy.UNIQUE,
        ),
        ExtensionPointSpec(
            name="spaces",
            payload_type=dict[str, CoreSpaceContribution],
            description="Logical file space declarations contributed to core.",
            merge_strategy=MergeStrategy.BUCKET_BY_DONOR,
        ),
        ExtensionPointSpec(
            name="locales",
            payload_type=dict[str, str],
            description="Module locale dictionary file pointers contributed to core.",
            merge_strategy=MergeStrategy.BUCKET_BY_DONOR,
        ),
        ExtensionPointSpec(
            name="gated_allow_rules",
            payload_type=dict[str, CoreGatedAllowRule],
            description="Canonical CLI regex allowlist rules downgrading matching GATED invocations to CONDITIONAL.",
            merge_strategy=MergeStrategy.UNIQUE,
        ),
    )


def discover_installed_manifests_map(yscb_root: HostPath) -> dict[ModuleId, ModuleManifest]:
    """yscb_root -> O_NOFOLLOW 限額掃 .modules/*/manifest.json 並補 core（唯讀I/O） -> 回傳清單 dict。"""
    mods_hp = try_resolve_contained_subpath(yscb_root, _MODULES_DIR)
    found: dict[ModuleId, ModuleManifest] = {}
    if mods_hp is not None and os.path.isdir(str(mods_hp)) and not is_symlink_or_reparse(str(mods_hp)):
        try:
            with os.scandir(str(mods_hp)) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            entries = []
        for ent in entries:
            if ent.name.startswith(".") or ent.is_symlink() or is_symlink_or_reparse(ent.path):
                continue
            try:
                if not ent.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            mf_path = Path(ent.path) / "manifest.json"
            try:
                raw = read_nofollow_regular_bytes(str(mf_path), max_bytes=MAX_JSON_FILE_BYTES)
            except OSError:
                raw = None
            if raw is None:
                continue
            try:
                parsed = strict_parse_json_object(raw.decode("utf-8"))
                mf = parse_manifest_dict(parsed)
            except (UnicodeDecodeError, ValueError, YscbError):
                continue
            if mf.id.value == ent.name:
                found[mf.id] = mf
    if _CORE_ID not in found:
        found[_CORE_ID] = ModuleManifest(
            id=_CORE_ID,
            version=SemVer4.parse("2.0.0.0"),
            description="YS-Codebase Core Microkernel",
        )
    return found


def _read_string_kv_json(file_path: str) -> dict[str, str]:
    """JSON 路徑 -> read_nofollow_regular_bytes 限額讀非空純 str 鍵值（唯讀I/O） -> 異常回傳空 dict。"""
    try:
        raw = read_nofollow_regular_bytes(file_path, max_bytes=MAX_JSON_FILE_BYTES)
    except OSError:
        return {}
    if raw is None:
        return {}
    try:
        parsed = strict_parse_json_object(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    return {k: v for k, v in parsed.items() if type(k) is str and bool(k.strip()) and type(v) is str}


def scan_workspace_locale_dictionaries(
    yscb_root: HostPath,
    *,
    contributes_aggregator: Optional[ContributesAggregator] = None,
) -> dict[ModuleId, dict[str, dict[str, str]]]:
    """yscb_root 與聚合器 -> 讀 core.locales 語系檔並補掃 locales/*.json（唯讀I/O） -> 回傳三層 dict。"""
    dicts: dict[ModuleId, dict[str, dict[str, str]]] = {}
    mods_hp = try_resolve_contained_subpath(yscb_root, _MODULES_DIR)
    contributed_locales: Mapping[str, object] = {}
    if contributes_aggregator is not None:
        try:
            core_agg = contributes_aggregator.aggregate(_CORE_ID, strict=False)
            raw_loc_bucket = core_agg.raw_merged.get("locales")
            if isinstance(raw_loc_bucket, Mapping):
                contributed_locales = raw_loc_bucket
        except YscbError:
            contributed_locales = {}

    if mods_hp is not None and os.path.isdir(str(mods_hp)) and not is_symlink_or_reparse(str(mods_hp)):
        bound_locale_files: dict[ModuleId, set[str]] = {}
        for donor_key, ptr_map in sorted(contributed_locales.items()):
            if donor_key == "project" or type(donor_key) is not str or not isinstance(ptr_map, Mapping):
                continue
            try:
                donor_id = ModuleId(donor_key)
            except ValueError:
                continue
            donor_root = try_resolve_contained_subpath(mods_hp, donor_id.value)
            if donor_root is None or not os.path.isdir(str(donor_root)) or is_symlink_or_reparse(str(donor_root)):
                continue
            lang_map: dict[str, dict[str, str]] = {}
            donor_bound = bound_locale_files.setdefault(donor_id, set())
            for lang_id, rel_ptr in sorted(ptr_map.items()):
                if type(lang_id) is not str or not lang_id.strip() or type(rel_ptr) is not str:
                    continue
                rel_parts = tuple(p for p in rel_ptr.replace("\\", "/").split("/") if p)
                if not rel_parts:
                    continue
                target_hp = try_resolve_contained_subpath(donor_root, *rel_parts)
                if target_hp is None or is_symlink_or_reparse(str(target_hp)):
                    continue
                donor_bound.add(target_hp.comparison_key)
                if lang_id == "definition":
                    continue
                kv = _read_string_kv_json(str(target_hp))
                if kv:
                    lang_map[lang_id.strip()] = kv
            if lang_map:
                dicts[donor_id] = lang_map

        try:
            with os.scandir(str(mods_hp)) as it:
                mod_entries = sorted(it, key=lambda e: e.name)
        except OSError:
            mod_entries = []
        for ent in mod_entries:
            if ent.name.startswith(".") or ent.is_symlink() or is_symlink_or_reparse(ent.path):
                continue
            try:
                mod_id = ModuleId(ent.name)
            except ValueError:
                continue
            loc_dir = Path(ent.path) / "locales"
            if not loc_dir.is_dir() or is_symlink_or_reparse(str(loc_dir)):
                continue
            lang_map = dicts.setdefault(mod_id, {})
            try:
                with os.scandir(loc_dir) as lit:
                    loc_files = sorted(lit, key=lambda f: f.name)
            except OSError:
                loc_files = []
            for lf in loc_files:
                if not lf.name.endswith(".json") or lf.is_symlink() or is_symlink_or_reparse(lf.path):
                    continue
                stem = lf.name[:-5].strip()
                if not stem or stem == "definition" or stem in lang_map:
                    continue
                mod_bound = bound_locale_files.get(mod_id)
                if mod_bound:
                    try:
                        lf_key = HostPath(lf.path).comparison_key
                    except (OSError, ValueError):
                        continue
                    if lf_key in mod_bound:
                        continue
                kv = _read_string_kv_json(lf.path)
                if kv:
                    lang_map[stem] = kv
            if not lang_map:
                dicts.pop(mod_id, None)
    return dicts


def load_workspace_locale_catalog(
    yscb_root: HostPath,
    cfg_store: ConfigStore,
    *,
    contributes_aggregator: Optional[ContributesAggregator] = None,
    dialect: Optional[str] = None,
    raw_env_locale: Optional[str] = None,
) -> LocaleCatalog:
    """yscb_root、ConfigStore 與方言 -> 掃描模組語系並算回退鏈（唯讀I/O） -> 回傳建構之 LocaleCatalog。"""
    dicts = scan_workspace_locale_dictionaries(yscb_root, contributes_aggregator=contributes_aggregator)
    chain = parse_locale_chain_tokens(raw_env_locale, cfg_store, dialect=dialect)
    return LocaleCatalog(dicts, default_chain=chain)


__all__ = (
    "CoreGatedAllowRule",
    "CoreSpaceContribution",
    "CoreUriSchemeContribution",
    "core_builtin_extension_points",
    "discover_installed_manifests_map",
    "is_control_plane_reserved_path",
    "load_workspace_locale_catalog",
    "parse_locale_chain_tokens",
    "scan_workspace_locale_dictionaries",
)
