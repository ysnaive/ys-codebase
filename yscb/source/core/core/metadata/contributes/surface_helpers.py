"""職責：探測 host_dir、雜湊 JSON 樹與預驗 uri_schemes/spaces；不建 ScopedVfs/SpaceRegistry 或執行期方言表。
信任：HostPath 已正規化；磁碟樹、ConfigStore 值與 raw_merged 不可信，須驗 symlink 與 ProvenanceGraph。
並發與 I/O：全無可變全域狀態且探測雜湊皆唯讀。
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Callable, Final, Mapping, Optional

from core.filesystem.fs import (
    has_symlink_raw_path,
    is_symlink_or_reparse,
    try_resolve_contained_subpath,
)
from core.foundation import (
    IS_WINDOWS,
    HostPath,
    ModuleId,
    SemanticUri,
    SpaceId,
    YscbError,
)
from core.metadata.config import (
    CORE_MODULE_ID,
    ConfigStore,
    collect_ancestor_dirs_nonsymlink,
    resolve_nonsymlink_path,
)
from core.metadata.contributes.aggregator import AggregatedContributes
from core.metadata.contributes.core_policy import (
    CTB_RESERVED_BUILTIN_URI_SCHEMES,
    CtbSpaceClosureNode,
    ctb_audit_readonly_closure_nodes,
    ctb_check_contributed_target_uri,
    ctb_check_space_uri_boundary,
    ctb_extract_embedded_space_rule_uri,
)
from core.metadata.contributes.provenance import ctb_join_pointer
from core.metadata.contributes.workspace_builtins import (
    CoreHealthCheckContribution,
    is_control_plane_reserved_path,
)

_MODULES_DIR: Final[str] = ".modules"
_VALID_SPACE_HASH_POLICIES: Final[frozenset[str]] = frozenset({"stat_only", "adaptive", "full_hash"})


def _lookup_dotted_in_raw_doc(doc_node: Mapping[str, object], dotted: str) -> object:
    """doc_node 與點號鍵 -> 優先查字面鍵，否則遞迴切分查巢狀映射（無I/O） -> 命中回傳值，未命中回傳 None。"""
    if dotted in doc_node:
        return doc_node[dotted]
    segs = dotted.split(".")
    for split_i in range(1, len(segs)):
        head = ".".join(segs[:split_i])
        tail = ".".join(segs[split_i:])
        if head in doc_node and isinstance(doc_node[head], Mapping):
            found = _lookup_dotted_in_raw_doc(doc_node[head], tail)
            if found is not None:
                return found
    return None


def probe_workspace_host_dir(target_ws: HostPath) -> Optional[HostPath]:
    """target_ws -> 拒 symlink 與半限定路徑，向上 64 層讀 yscb.config.json（唯讀I/O） -> 回傳吻合 HostPath 或 None。"""
    raw_target = str(target_ws)
    if has_symlink_raw_path(raw_target) or is_symlink_or_reparse(raw_target) or not os.path.isdir(raw_target):
        return None
    for cur_anc in collect_ancestor_dirs_nonsymlink(target_ws):
        cfg_file = cur_anc / "yscb.config.json"
        if cfg_file.is_file() and not is_symlink_or_reparse(str(cfg_file)):
            try:
                anc_hp = HostPath(cur_anc)
                probe_store = ConfigStore(host_dir=anc_hp, yscb_root=target_ws)
                host_cfg = probe_store.load_host_config()
                resolved_cand = resolve_nonsymlink_path(cur_anc, host_cfg.yscb_root)
                if resolved_cand is not None and resolved_cand == target_ws:
                    return anc_hp
            except (OSError, ValueError, YscbError):
                pass
    return None


def hash_json_dir_shallow(update_fn: Callable[[bytes], None], tag: str, dir_path: str) -> None:
    """update_fn、tag 與 dir_path -> 排序掃非 symlink .json 餵 mtime_ns/size（唯讀I/O） -> OSError 略過。"""
    try:
        with os.scandir(dir_path) as it_entries:
            entries = sorted(it_entries, key=lambda e: e.name)
        for ent in entries:
            if not ent.name.endswith(".json"):
                continue
            if ent.is_symlink() or (IS_WINDOWS and is_symlink_or_reparse(ent.path)):
                continue
            if ent.is_file(follow_symlinks=False):
                st_f = ent.stat(follow_symlinks=False)
                update_fn(f"{tag}:{ent.name}:{st_f.st_mtime_ns}:{st_f.st_size}\n".encode("utf-8", errors="surrogateescape"))
    except OSError:
        pass


def _hash_module_json_tree_bounded(
    update_fn: Callable[[bytes], None],
    mod_name: str,
    mod_dir_path: str,
    *,
    include_tasks_index: bool,
) -> None:
    """update_fn、mod_name 與目錄 -> 深度<6 走訪非 symlink .json 餵雜湊（唯讀I/O） -> OSError 容錯。"""
    stack: list[tuple[str, str, int]] = [("", mod_dir_path, 0)]
    while stack:
        rel_pfx, cur_dir, depth = stack.pop()
        try:
            with os.scandir(cur_dir) as it_d:
                entries = sorted(it_d, key=lambda e: e.name, reverse=True)
        except OSError:
            continue
        for ent in entries:
            ent_name = ent.name
            if ent_name.startswith(".") or ent_name == "__pycache__":
                continue
            if ent.is_symlink() or (IS_WINDOWS and is_symlink_or_reparse(ent.path)):
                continue
            rel_posix = f"{rel_pfx}/{ent_name}" if rel_pfx else ent_name
            try:
                if ent.is_dir(follow_symlinks=False):
                    if depth < 6:
                        stack.append((rel_posix, ent.path, depth + 1))
                elif ent_name.endswith(".json") and ent.is_file(follow_symlinks=False):
                    if not include_tasks_index and rel_posix == "tasks.index.json":
                        continue
                    st_j = ent.stat(follow_symlinks=False)
                    update_fn(
                        f"mjson:{mod_name}/{rel_posix}:{st_j.st_mtime_ns}:{st_j.st_size}\n".encode(
                            "utf-8",
                            errors="surrogateescape",
                        )
                    )
            except OSError:
                continue


def hash_workspace_surface_trees(
    update_fn: Callable[[bytes], None],
    yscb_root: HostPath,
    *,
    include_space_db: bool = False,
    include_tasks_index: bool = False,
) -> None:
    """update_fn、yscb_root 與旗標 -> 雜湊 config/config.local/state.db/.modules JSON（唯讀I/O） -> 異常略過。"""
    for cfg_tree_name in ("config", "config.local"):
        cfg_root = try_resolve_contained_subpath(yscb_root, cfg_tree_name)
        if cfg_root is None or is_symlink_or_reparse(str(cfg_root)) or not os.path.isdir(str(cfg_root)):
            continue
        hash_json_dir_shallow(update_fn, f"{cfg_tree_name}/root", str(cfg_root))
        try:
            with os.scandir(str(cfg_root)) as it_cfg:
                cfg_dirs = sorted(it_cfg, key=lambda e: e.name)
            for mod_ent in cfg_dirs:
                if mod_ent.is_symlink() or is_symlink_or_reparse(mod_ent.path) or not mod_ent.is_dir(follow_symlinks=False):
                    continue
                hash_json_dir_shallow(update_fn, f"{cfg_tree_name}/{mod_ent.name}", mod_ent.path)
        except OSError:
            pass
    if include_space_db:
        sp_db_dir = try_resolve_contained_subpath(yscb_root, "storage.local", "core", "space")
        if sp_db_dir is not None and not is_symlink_or_reparse(str(sp_db_dir)) and os.path.isdir(str(sp_db_dir)):
            for db_fname in ("state.db", "state.db-wal"):
                db_fp_p = os.path.join(str(sp_db_dir), db_fname)
                try:
                    if not is_symlink_or_reparse(db_fp_p) and os.path.isfile(db_fp_p):
                        st_db = os.stat(db_fp_p, follow_symlinks=False)
                        update_fn(
                            f"spdb:{db_fname}:{st_db.st_mtime_ns}:{st_db.st_size}\n".encode(
                                "utf-8",
                                errors="surrogateescape",
                            )
                        )
                except OSError:
                    pass
    mods_hp = try_resolve_contained_subpath(yscb_root, _MODULES_DIR)
    if mods_hp is not None and not is_symlink_or_reparse(str(mods_hp)) and os.path.isdir(str(mods_hp)):
        try:
            with os.scandir(str(mods_hp)) as it_mods:
                mod_entries = sorted(it_mods, key=lambda e: e.name)
        except OSError:
            mod_entries = []
        for me in mod_entries:
            if me.name.startswith(".") or me.is_symlink() or is_symlink_or_reparse(me.path):
                continue
            try:
                if not me.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            update_fn(f"mod:{me.name}\n".encode("utf-8", errors="surrogateescape"))
            _hash_module_json_tree_bounded(
                update_fn,
                me.name,
                me.path,
                include_tasks_index=include_tasks_index,
            )


@dataclass(frozen=True, slots=True)
class ResolvedProjectRoot:
    """project_root 解析值物件。Post-init Invariants：frozen 不可變，disabled 時路徑為 None。"""

    project_root: Optional[HostPath]
    disabled: bool


def resolve_workspace_project_root(host_dir: HostPath, cfg_store: ConfigStore) -> ResolvedProjectRoot:
    """host_dir 與 ConfigStore -> 讀 project_root 判 !undefined 並攔 symlink（唯讀I/O） -> 回傳 ResolvedProjectRoot。"""
    try:
        raw_proj = cfg_store.get_module_value(CORE_MODULE_ID, "project_root", default=None)
    except YscbError:
        return ResolvedProjectRoot(None, False)
    if type(raw_proj) is not str:
        return ResolvedProjectRoot(None, False)
    rel_txt = raw_proj.strip()
    if not rel_txt or rel_txt.lower() == "!undefined":
        return ResolvedProjectRoot(None, True)
    return ResolvedProjectRoot(resolve_nonsymlink_path(host_dir.path, rel_txt), False)


@dataclass(frozen=True, slots=True)
class ValidatedUriSchemeSpec:
    """經驗證 uri_schemes 規格。Post-init Invariants：frozen 不可變，target_path/target_uri 互斥。"""

    scheme: str
    owner: str
    target_path: Optional[HostPath]
    target_uri: Optional[SemanticUri]
    provider_module: Optional[ModuleId]
    config_binding: Optional[str]
    description: str


def _resolve_uri_scheme_config_binding(
    cfg_bind: object,
    *,
    owner: str,
    host_dir: HostPath,
    cfg_store: ConfigStore,
    proj_cache: list[Optional[ResolvedProjectRoot]],
) -> tuple[bool, Optional[SemanticUri], Optional[HostPath]]:
    """解算 uri_schemes 條目之 config_binding（支援 SemanticUri 與受限實體路徑） -> 回 (ok, target_uri, target_path)。"""
    if type(cfg_bind) is not str or "." not in cfg_bind:
        return (False, None, None)
    mod_part, key_part = cfg_bind.split(".", 1)
    try:
        bound_mod_id: Optional[ModuleId] = ModuleId(mod_part)
        bound_val: object = cfg_store.get_module_value(bound_mod_id, key_part, default=None)
    except (ValueError, YscbError):
        bound_mod_id = None
        bound_val = None
    if (
        bound_mod_id is None
        or type(bound_val) is not str
        or not bound_val.strip()
        or bound_val.strip().lower() == "!undefined"
    ):
        return (True, None, None)
    if "://" in bound_val:
        try:
            cand_uri = SemanticUri.parse(bound_val.strip())
        except ValueError:
            return (False, None, None)
        if owner != "core":
            if ctb_check_contributed_target_uri(cand_uri, owner) is not None:
                return (False, None, None)
            if owner != "project" and cand_uri.uses_module_placeholder:
                cand_uri = cand_uri.bind_module(ModuleId(owner))
        elif cand_uri.uses_module_placeholder:
            cand_uri = cand_uri.bind_module(bound_mod_id)
        return (True, cand_uri, None)
    in_local_cfg = False
    if owner != "core":
        try:
            local_only_doc = cfg_store.get_module_local_dict(bound_mod_id)
        except YscbError:
            local_only_doc = {}
        in_local_cfg = _lookup_dotted_in_raw_doc(local_only_doc, key_part) == bound_val
        if not in_local_cfg:
            if proj_cache[0] is None:
                proj_cache[0] = resolve_workspace_project_root(host_dir, cfg_store)
            if proj_cache[0].project_root is None or proj_cache[0].disabled:
                return (False, None, None)
    cand_hp = resolve_nonsymlink_path(host_dir.path, bound_val)
    if cand_hp is None:
        return (False, None, None)
    if owner != "core" and not in_local_cfg:
        if proj_cache[0] is None:
            proj_cache[0] = resolve_workspace_project_root(host_dir, cfg_store)
        proj_info = proj_cache[0]
        in_explicit_proj = (
            proj_info.project_root is not None
            and not proj_info.disabled
            and (cand_hp == proj_info.project_root or proj_info.project_root.path in cand_hp.path.parents)
        )
        if not in_explicit_proj:
            return (False, None, None)
    return (True, None, cand_hp)


def _extract_single_uri_scheme_spec(
    scheme_name: str,
    spec_raw: object,
    *,
    host_dir: HostPath,
    cfg_store: ConfigStore,
    core_agg: AggregatedContributes,
    proj_cache: list[Optional[ResolvedProjectRoot]],
) -> Optional[ValidatedUriSchemeSpec]:
    """單筆 uri_schemes 條目驗證與解算 -> 合規回 ValidatedUriSchemeSpec，無效回 None。"""
    if not isinstance(spec_raw, Mapping):
        return None
    tok_raw = spec_raw.get("token")
    if tok_raw is not None and (type(tok_raw) is not str or tok_raw != scheme_name):
        return None
    scheme_ptr = ctb_join_pointer("/uri_schemes", scheme_name)
    prov_entry = core_agg.provenance.origin_for(scheme_ptr)
    if prov_entry is None:
        return None
    desc = spec_raw.get("description") if type(spec_raw.get("description")) is str else ""
    t_uri_s = spec_raw.get("target_uri")
    cfg_bind = spec_raw.get("config_binding")
    if t_uri_s is not None and cfg_bind is not None:
        return None
    route_prov = (
        core_agg.provenance.origin_for(f"{scheme_ptr}/target_uri")
        if t_uri_s is not None
        else (core_agg.provenance.origin_for(f"{scheme_ptr}/config_binding") if cfg_bind is not None else None)
    )
    owner = route_prov.final_owner if route_prov is not None else prov_entry.final_owner
    prov_s = spec_raw.get("provider_module")
    prov_mod: Optional[ModuleId] = None
    if prov_s is not None:
        if type(prov_s) is not str:
            return None
        try:
            prov_mod = ModuleId(prov_s)
        except ValueError:
            return None
    if owner != "core" and scheme_name in CTB_RESERVED_BUILTIN_URI_SCHEMES:
        return None
    if owner not in ("core", "project"):
        try:
            donor_mod = ModuleId(owner)
        except ValueError:
            return None
        if prov_mod is not None and prov_mod != donor_mod:
            return None
        prov_mod = donor_mod
        if cfg_bind is not None and (type(cfg_bind) is not str or "." not in cfg_bind or cfg_bind.split(".", 1)[0] != owner):
            return None
    elif owner == "project" and (prov_mod is not None or cfg_bind is not None):
        return None

    target_uri: Optional[SemanticUri] = None
    target_path: Optional[HostPath] = None
    if t_uri_s is not None:
        if type(t_uri_s) is not str or not t_uri_s.strip():
            return None
        try:
            target_uri = SemanticUri.parse(t_uri_s.strip())
        except ValueError:
            return None
        if owner != "core":
            if ctb_check_contributed_target_uri(target_uri, owner) is not None:
                return None
            if owner != "project" and target_uri.uses_module_placeholder:
                target_uri = target_uri.bind_module(ModuleId(owner))
    elif cfg_bind is not None:
        ok, target_uri, target_path = _resolve_uri_scheme_config_binding(
            cfg_bind, owner=owner, host_dir=host_dir, cfg_store=cfg_store, proj_cache=proj_cache
        )
        if not ok:
            return None
    return ValidatedUriSchemeSpec(
        scheme=scheme_name,
        owner=owner,
        target_path=target_path,
        target_uri=target_uri,
        provider_module=prov_mod,
        config_binding=cfg_bind if type(cfg_bind) is str else None,
        description=desc,
    )


# Why: 專案外第三方 config_binding 須核對 get_module_local_dict，防版控組態越界掛載。
def extract_validated_uri_schemes(
    host_dir: HostPath,
    cfg_store: ConfigStore,
    core_agg: AggregatedContributes,
) -> tuple[ValidatedUriSchemeSpec, ...]:
    """host_dir、cfg_store 與 core_agg -> 驗溯源、綁 @，config_binding 支援 SemanticUri 與受限實體路徑（唯讀I/O） -> 回傳 tuple。"""
    raw_schemes = core_agg.raw_merged.get("uri_schemes")
    if not isinstance(raw_schemes, Mapping):
        return ()
    proj_cache: list[Optional[ResolvedProjectRoot]] = [None]
    validated: list[ValidatedUriSchemeSpec] = []
    for scheme_name, spec_raw in sorted((k, v) for k, v in raw_schemes.items() if type(k) is str):
        item = _extract_single_uri_scheme_spec(
            scheme_name, spec_raw, host_dir=host_dir, cfg_store=cfg_store, core_agg=core_agg, proj_cache=proj_cache
        )
        if item is not None:
            validated.append(item)
    return tuple(validated)


def is_permitted_contributed_mount_root(
    resolved_hp: Optional[HostPath],
    *,
    owner: str,
    host_dir: HostPath,
    yscb_root: HostPath,
    proj_info: ResolvedProjectRoot,
) -> bool:
    """resolved_hp、owner 與邊界 -> 委派 is_control_plane_reserved_path 攔截祖先、跨模組區與保留路徑（無I/O） -> core/None 放行，餘回傳 bool。"""
    if owner == "core" or resolved_hp is None:
        return True
    return not is_control_plane_reserved_path(
        resolved_hp,
        yscb_root=yscb_root,
        host_dir=host_dir,
        project_root=proj_info.project_root,
        project_root_disabled=proj_info.disabled,
        owner=owner,
    )


@dataclass(frozen=True, slots=True)
class ParsedSpaceContribution:
    """經驗證 spaces 規格。Post-init Invariants：frozen 不可變，entries 皆 SemanticUri。"""

    space_id: SpaceId
    entries: tuple[SemanticUri, ...]
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    presets: tuple[str, ...]
    compose: tuple[str, ...]
    watch: bool
    hash_policy_name: str
    description: str


def _require_str_seq(raw_seq: object) -> Optional[tuple[str, ...]]:
    """raw_seq -> 驗為 list/tuple 且元素 type 皆 str（無I/O） -> 合規回傳 tuple[str, ...]，否則 None。"""
    if not isinstance(raw_seq, (list, tuple)):
        return None
    if not all(type(x) is str for x in raw_seq):
        return None
    return tuple(raw_seq)


@dataclass(frozen=True, slots=True)
class ValidatedHealthCheckEntry:
    """經驗證之模組 health_checks 貢獻條目（frozen/slots 不可變）。"""

    donor_module: str
    check_key: str
    contribution: CoreHealthCheckContribution


def extract_validated_health_checks(
    core_agg: AggregatedContributes,
) -> tuple[ValidatedHealthCheckEntry, ...]:
    """core_agg -> 將 core.health_checks 分桶負載轉為排序強型別 ValidatedHealthCheckEntry 元組（無 I/O） -> 回傳 tuple。"""
    raw_buckets = core_agg.raw_merged.get("health_checks")
    if not isinstance(raw_buckets, Mapping):
        return ()
    entries: list[ValidatedHealthCheckEntry] = []
    for donor_id in sorted(k for k in raw_buckets.keys() if type(k) is str):
        bucket = raw_buckets[donor_id]
        if not isinstance(bucket, Mapping):
            continue
        for check_key in sorted(k for k in bucket.keys() if type(k) is str):
            raw_item = bucket[check_key]
            if not isinstance(raw_item, Mapping):
                continue
            raw_tid = raw_item.get("task_id")
            raw_lbl = raw_item.get("label", "")
            raw_rem = raw_item.get("supports_remote", False)
            raw_tmo = raw_item.get("timeout_sec", 5.0)
            raw_en = raw_item.get("enabled", True)
            if type(raw_rem) is not bool or type(raw_en) is not bool:
                continue
            if type(raw_tmo) not in (int, float) or not (0.0 < float(raw_tmo) <= 60.0):
                continue
            tid_str: Optional[str] = None
            if raw_tid is not None:
                if type(raw_tid) is not str or not raw_tid.strip():
                    continue
                tid_str = raw_tid.strip()
                if donor_id != "core" and not tid_str.startswith(f"{donor_id}."):
                    continue
            if raw_lbl is not None and type(raw_lbl) is not str:
                continue
            contrib = CoreHealthCheckContribution(
                task_id=tid_str,
                label=raw_lbl if raw_lbl is not None else "",
                supports_remote=raw_rem,
                timeout_sec=float(raw_tmo),
                enabled=raw_en,
            )
            entries.append(
                ValidatedHealthCheckEntry(
                    donor_module=donor_id,
                    check_key=check_key,
                    contribution=contrib,
                )
            )
    return tuple(entries)


def _space_uri_violates_boundary(
    uri: SemanticUri,
    *,
    clean_donor: str,
    sid: SpaceId,
    list_ptr: str,
    idx: int,
    list_contribs: frozenset[str],
    core_agg: AggregatedContributes,
    auth_map: Mapping[str, frozenset[str]],
) -> bool:
    """判定單一 space 規則或入口 URI 是否觸犯所屬權限與唯讀空間授權邊界（無 I/O）。"""
    item_contribs = core_agg.provenance.contributors_for(f"{list_ptr}/{idx}")
    from_proj = (
        clean_donor == "project"
        or ("project" in item_contribs)
        or (not item_contribs and "project" in list_contribs)
    )
    eff_owner = "project" if from_proj else sid.owner
    is_ro = sid.name == "readonly"
    auth = auth_map.get(eff_owner, frozenset()) if is_ro else frozenset()
    return ctb_check_space_uri_boundary(uri, eff_owner, is_readonly_space=is_ro, authorized_schemes=auth) is not None


def _parse_single_space_entry(
    donor_key: str,
    clean_donor: str,
    sp_name: str,
    sp_raw: object,
    *,
    core_agg: AggregatedContributes,
    auth_map: Mapping[str, frozenset[str]],
) -> Optional[ParsedSpaceContribution]:
    """驗證並解析單筆 spaces 條目 -> 合規回 ParsedSpaceContribution，違規回 None。"""
    if not isinstance(sp_raw, Mapping):
        return None
    try:
        sid = SpaceId.parse(sp_name) if "/" in sp_name else SpaceId(clean_donor, sp_name)
        if sid.owner != clean_donor:
            return None
        sp_ptr = ctb_join_pointer(ctb_join_pointer("/spaces", donor_key), sp_name)
        sp_contribs = core_agg.provenance.contributors_for(sp_ptr)
        if clean_donor == "core" and "project" in sp_contribs:
            return None
        if clean_donor != "project" and sid.name == "readonly" and "project" in sp_contribs:
            return None
        entries_s = _require_str_seq(sp_raw.get("entries", []))
        inc_s = _require_str_seq(sp_raw.get("include", []))
        exc_s = _require_str_seq(sp_raw.get("exclude", []))
        pre_s = _require_str_seq(sp_raw.get("presets", []))
        comp_s = _require_str_seq(sp_raw.get("compose", []))
        if entries_s is None or inc_s is None or exc_s is None or pre_s is None or comp_s is None:
            return None
        raw_hp = sp_raw.get("hash_policy", "adaptive")
        if raw_hp is None:
            eff_hp_name = "adaptive"
        elif type(raw_hp) is str:
            hp_low = raw_hp.strip().lower()
            eff_hp_name = hp_low if hp_low in _VALID_SPACE_HASH_POLICIES else "adaptive"
        else:
            return None
        raw_desc = sp_raw.get("description", "")
        if raw_desc is None:
            desc_s = ""
        elif type(raw_desc) is str:
            desc_s = raw_desc
        else:
            return None
        raw_watch = sp_raw.get("watch")
        if raw_watch is None:
            eff_watch = False if sid.name in ("gitignore", "readonly") else True
        elif type(raw_watch) is bool:
            eff_watch = raw_watch
        else:
            return None
        parsed_entry_uris = tuple(SemanticUri.parse(u) for u in entries_s)
        ent_ptr = ctb_join_pointer(sp_ptr, "entries")
        list_contribs = core_agg.provenance.contributors_for(ent_ptr)
        for idx_u, u in enumerate(parsed_entry_uris):
            if _space_uri_violates_boundary(
                u, clean_donor=clean_donor, sid=sid, list_ptr=ent_ptr, idx=idx_u,
                list_contribs=list_contribs, core_agg=core_agg, auth_map=auth_map,
            ):
                return None
        for r_field, r_seq in (("include", inc_s), ("exclude", exc_s)):
            r_ptr = ctb_join_pointer(sp_ptr, r_field)
            r_list_contribs = core_agg.provenance.contributors_for(r_ptr)
            for idx_r, r_str in enumerate(r_seq):
                if "://" not in r_str:
                    continue
                emb_u = ctb_extract_embedded_space_rule_uri(r_str)
                if emb_u is not None and _space_uri_violates_boundary(
                    emb_u, clean_donor=clean_donor, sid=sid, list_ptr=r_ptr, idx=idx_r,
                    list_contribs=r_list_contribs, core_agg=core_agg, auth_map=auth_map,
                ):
                    return None
        return ParsedSpaceContribution(
            space_id=sid, entries=parsed_entry_uris, include=inc_s, exclude=exc_s,
            presets=pre_s, compose=comp_s, watch=eff_watch, hash_policy_name=eff_hp_name, description=desc_s,
        )
    except (ValueError, YscbError):
        return None


def extract_parsed_space_contributions(
    core_agg: AggregatedContributes,
    *,
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
) -> tuple[ParsedSpaceContribution, ...]:
    """core_agg -> 走訪分桶 spaces，驗 SpaceId 並依溯源與唯讀授權擋 project 改 core/readonly 或禁區 URI（無I/O） -> 回傳 tuple。"""
    auth_map: Mapping[str, frozenset[str]] = authorized_readonly_schemes or {}
    raw_bucket = core_agg.raw_merged.get("spaces")
    if not isinstance(raw_bucket, Mapping):
        return ()
    parsed: list[ParsedSpaceContribution] = []
    for donor_key, donor_spaces in sorted((k, v) for k, v in raw_bucket.items() if type(k) is str):
        clean_donor = donor_key.strip()
        if not clean_donor or not isinstance(donor_spaces, Mapping):
            continue
        for sp_name, sp_raw in sorted((k, v) for k, v in donor_spaces.items() if type(k) is str):
            entry = _parse_single_space_entry(
                donor_key, clean_donor, sp_name, sp_raw, core_agg=core_agg, auth_map=auth_map
            )
            if entry is not None:
                parsed.append(entry)
    nodes_by_owner: dict[str, dict[str, CtbSpaceClosureNode]] = {}
    for item in parsed:
        nodes_by_owner.setdefault(item.space_id.owner, {})[item.space_id.name] = CtbSpaceClosureNode(
            entries=item.entries,
            include=item.include,
            exclude=item.exclude,
            presets=item.presets,
            compose=item.compose,
        )
    invalid_ro_owners: set[str] = set()
    for cand_owner, owner_nodes in nodes_by_owner.items():
        if cand_owner != "core" and "readonly" in owner_nodes:
            cand_auth = auth_map.get(cand_owner, frozenset())
            if ctb_audit_readonly_closure_nodes(cand_owner, owner_nodes, authorized_schemes=cand_auth) is not None:
                invalid_ro_owners.add(cand_owner)
    if invalid_ro_owners:
        parsed = [
            item
            for item in parsed
            if not (item.space_id.name == "readonly" and item.space_id.owner in invalid_ro_owners)
        ]
    return tuple(parsed)


__all__ = (
    "ParsedSpaceContribution",
    "ResolvedProjectRoot",
    "ValidatedHealthCheckEntry",
    "ValidatedUriSchemeSpec",
    "extract_parsed_space_contributions",
    "extract_validated_health_checks",
    "extract_validated_uri_schemes",
    "hash_json_dir_shallow",
    "hash_workspace_surface_trees",
    "is_permitted_contributed_mount_root",
    "probe_workspace_host_dir",
    "resolve_workspace_project_root",
)
