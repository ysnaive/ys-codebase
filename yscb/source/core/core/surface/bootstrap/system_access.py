"""職責：系統任務跨倉隔離、呼叫者可見性過濾、空間脫敏與URI/檔案鎖存取控制。
信任：所有跨倉與非core模組輸入皆視為不可信，預設拒絕私有協議與宿主密鑰。
並發與I/O：純存取決策與唯讀路徑查驗，零寫入I/O。
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from typing import Final, Mapping, Optional, Sequence

from core.execution.runtime import (
    CORE_MODULE_ID,
    is_active_cross_workspace_call,
    resolve_active_caller_module,
)
from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    assert_no_symlink_raw_path,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    try_resolve_contained_subpath,
)
from core.filesystem.space import (
    SpaceDiffBatch,
    SpaceFileEntry,
    SpaceSpec,
    SpaceStatusSnapshot,
)
from core.foundation import (
    SchemaExporter,
    ErrorCode,
    HostPath,
    JsonObject,
    JsonValue,
    ModuleId,
    MutableJsonObject,
    SemanticUri,
    SpaceId,
    SpacePath,
    YscbError,
    require_pure_str,
    strict_parse_json_object,
)
from core.surface.bootstrap.system_contracts import (
    KERNEL_ONLY_LOCK_SCHEMES,
    SystemKernelPort,
    FsCleanInput,
)


def build_validated_raw_cli_local_path(raw: str, caller_cwd: HostPath) -> str:
    """入路徑,cwd->拒半限定冒號->回str/拋錯"""
    clean = require_pure_str(raw, "path", non_empty=True).strip()
    cand = Path(clean)
    if (cand.drive or cand.anchor) and not cand.is_absolute():
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Half-qualified drive or root-relative path is forbidden: {raw!r}")
    segs_to_check = cand.parts[1:] if cand.is_absolute() else cand.parts
    if any(":" in seg or "\x00" in seg for seg in segs_to_check):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Illegal stream or control syntax in path: {raw!r}")
    return str(cand) if cand.is_absolute() else os.path.join(str(caller_cwd), clean)


def resolve_cli_path_or_uri(kernel: SystemKernelPort, raw: str, caller_cwd: HostPath) -> HostPath:
    """入k,路徑URI->驗無symlink->回HostPath/拋錯"""
    clean = require_pure_str(raw, "path", non_empty=True).strip()
    if "://" in clean:
        uri = SemanticUri.parse(clean)
        caller_mod = resolve_active_caller_module()
        if uri.uses_module_placeholder and caller_mod is not None and not is_active_cross_workspace_call():
            uri = uri.bind_module(caller_mod)
        return kernel.mount_table.resolve_physical(uri)
    raw_abs = build_validated_raw_cli_local_path(clean, caller_cwd)
    assert_no_symlink_raw_path(raw_abs)
    return HostPath(raw_abs)


def verify_control_plane_mutation_access(action: str) -> None:
    """入動作->攔跨倉或非core->回None/拋錯"""
    if is_active_cross_workspace_call():
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Cross-workspace caller is not permitted to {action}.",
        )
    caller_mod = resolve_active_caller_module()
    if caller_mod is not None and caller_mod != CORE_MODULE_ID:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Module '{caller_mod}' is not permitted to {action}.",
        )


def reject_cross_workspace_mutation(action: str) -> None:
    """入動作->攔跨倉呼叫->回None/拋錯"""
    if is_active_cross_workspace_call():
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Cross-workspace caller is not permitted to {action}.",
        )


def _is_path_inside_module_owned_storage(kernel: SystemKernelPort, hp: HostPath, mod_id: ModuleId) -> bool:
    """入k,路徑,模組->判自有空間->回bool"""
    for sub in ("storage", "storage.local", ".cache"):
        own_root = try_resolve_contained_subpath(kernel.yscb_root, sub, mod_id.value)
        if own_root is not None and own_root.path in hp.path.parents:
            return True
    return False


def verify_file_lock_target_access(kernel: SystemKernelPort, hp: HostPath, *, action: str) -> None:
    """入k,路徑,動作->驗掛載隔離->回None/拋錯"""
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    hide_phys = cross_ws
    uri = kernel.mount_table.to_uri(hp)
    if uri is None:
        shown_unmapped = "<unmapped-target>" if hide_phys else str(hp)
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Cannot {action} '{shown_unmapped}': path is outside workspace managed mounts.",
        )
    shown_target = str(uri) if hide_phys else str(hp)
    if caller_mod != CORE_MODULE_ID:
        if action != "inspect" and cross_ws:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Cross-workspace caller is not permitted to {action} '{shown_target}'.",
            )
        strict_kernel_schemes = KERNEL_ONLY_LOCK_SCHEMES - {"yscb"}
        if uri.scheme in strict_kernel_schemes:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Cannot {action} '{shown_target}': scheme '{uri.scheme}://' is reserved for kernel control plane.",
            )
        if caller_mod is None or cross_ws:
            if cross_ws:
                if (
                    uri.scheme in {"config", "config.local", "yscb", "yscb.host", "storage", "storage.local", "cache"}
                    or kernel.is_reserved_control_plane_path(hp, owner=None, allow_any_module_storage=False)
                ):
                    raise YscbError(
                        ErrorCode.ACCESS_DENIED,
                        f"Cross-workspace caller is not permitted to {action} '{shown_target}'.",
                    )
            elif kernel.is_reserved_control_plane_path(hp, owner=None, allow_any_module_storage=True):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Cannot {action} '{shown_target}': path belongs to reserved workspace control plane.",
                )
        else:
            if action != "inspect" and not _is_path_inside_module_owned_storage(kernel, hp, caller_mod):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{caller_mod}' is only permitted to {action} files inside its own storage/cache spaces.",
                )
            first_seg = uri.rel_path.split("/", 1)[0] if uri.rel_path else ""
            if (
                uri.scheme in {"config", "config.local", "yscb", "yscb.host"}
                or (uri.scheme in {"storage", "storage.local", "cache"} and first_seg != caller_mod.value)
                or kernel.is_reserved_control_plane_path(hp, owner=caller_mod.value)
            ):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{caller_mod}' is not permitted to {action} '{shown_target}'.",
                )


def reject_nonfinite_json_constant(token: str) -> object:
    """入符號->拒NaN/Inf->恆拋ValueError"""
    raise ValueError(f"Non-standard JSON constant forbidden: {token}")


def mask_cross_ws_core_config(mid: ModuleId, doc: Mapping[str, JsonValue]) -> MutableJsonObject:
    """入ModuleId,dict->遮根路徑->回dict"""
    out = dict(doc)
    if is_active_cross_workspace_call() and mid == CORE_MODULE_ID:
        raw_pr = out.get("project_root")
        if type(raw_pr) is str and raw_pr and Path(raw_pr).is_absolute():
            out["project_root"] = "[REDACTED]"
    return out


def sanitize_isolated_path_error(exc: YscbError, target_label: str, *, hide_phys: bool) -> YscbError:
    """入例外,旗標->脫敏路徑->回YscbError"""
    if not hide_phys:
        return exc
    return YscbError(
        exc.detail.code,
        f"Access or path validation failed for '{target_label}'.",
        remediation=exc.detail.remediation,
    )


def verify_config_read_access(target_module: Optional[ModuleId]) -> None:
    """入ModuleId->驗跨倉組態讀權（同倉放行已脫敏跨模組唯讀）->回None/拋錯"""
    caller_mod = resolve_active_caller_module()
    if is_active_cross_workspace_call():
        if caller_mod != CORE_MODULE_ID and target_module != CORE_MODULE_ID:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Cross-workspace caller is only permitted to read 'core' public configuration.",
            )


def verify_config_write_access(target_module: Optional[ModuleId], *, action: str) -> None:
    """入ModuleId->驗組態寫權->回None/拋錯"""
    if is_active_cross_workspace_call():
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Cross-workspace caller is not permitted to {action} workspace configuration.",
        )
    caller_mod = resolve_active_caller_module()
    if caller_mod is not None and caller_mod != CORE_MODULE_ID:
        if target_module is None or target_module != caller_mod:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Module '{caller_mod}' is not permitted to {action} configuration for '{target_module or '*'}'.",
            )


PRIVATE_INTERNAL_URI_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "config.local",
        "yscb",
        "yscb.host",
        "yscb.venv",
        "yscb.mirror",
        "yscb.snapshots",
        "module",
        "module.mirror",
        "snapshot",
    }
)
SAME_WS_DENIED_URI_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "config.local",
        "yscb",
        "yscb.venv",
        "yscb.mirror",
        "yscb.snapshots",
        "module.mirror",
        "snapshot",
    }
)
_HOST_SECRET_FILENAMES_CF: Final[frozenset[str]] = frozenset({"yscb.config.local.json"})
_SAME_WS_DENIED_YSCB_TOP_DIRS_CF: Final[frozenset[str]] = frozenset(
    {
        "config.local",
        ".temp",
        ".venv",
        ".snapshots",
        ".mirror",
    }
)
_RESERVED_STORAGE_SEGS_CF: Final[frozenset[str]] = frozenset(
    {"", "core", "locks", "wheels", "daemon", "logs", "project"}
)


def _is_host_secret_uri(uri: SemanticUri) -> bool:
    """入URI->判是否命中宿主本機機密組態->回bool"""
    if uri.scheme != "yscb.host" or not uri.rel_path:
        return False
    return uri.rel_path.split("/", 1)[0].casefold() in _HOST_SECRET_FILENAMES_CF


def _has_deeper_allowed_mount_under_yscb(kernel: SystemKernelPort, hp: HostPath, yr: Path) -> bool:
    """入k,路徑,yscb根->查是否具深於yscb根之非黑名單涵蓋掛載->回bool"""
    for m_sch, _m_uri in kernel.mount_table.iter_covering_mounts(hp):
        if m_sch in SAME_WS_DENIED_URI_SCHEMES:
            continue
        try:
            m_root = kernel.mount_table.resolve_physical(SemanticUri(m_sch, "")).path
        except YscbError:
            continue
        if yr in m_root.parents:
            return True
    return False


def _is_same_ws_uri_read_denied_path(kernel: SystemKernelPort, hp: HostPath) -> bool:
    """入k,路徑->判同倉URI檢視是否命中機密、純yscb根區或四純內核目錄->回bool"""
    p = hp.path
    yr = kernel.yscb_root.path
    hd = kernel.host_dir.path
    if p.parent == hd and p.name.casefold() in _HOST_SECRET_FILENAMES_CF:
        return True
    proj_p: Optional[Path] = None
    try:
        proj_p = kernel.mount_table.resolve_physical(SemanticUri("project", "")).path
    except YscbError:
        proj_p = None
    is_colocated = (yr == hd) or (proj_p is not None and yr == proj_p)
    if p == yr:
        return not is_colocated
    if yr in p.parents:
        rel_parts = p.relative_to(yr).parts
        norm_segs = [seg.casefold() for seg in rel_parts if seg and seg != "."]
        if not norm_segs or any(seg == ".git" for seg in norm_segs):
            return True
        top = norm_segs[0]
        if (
            top in _SAME_WS_DENIED_YSCB_TOP_DIRS_CF
            or top in _HOST_SECRET_FILENAMES_CF
            or top.startswith((".staging_", ".tmp_"))
        ):
            return True
        if not is_colocated and not _has_deeper_allowed_mount_under_yscb(kernel, hp, yr):
            return True
    for base_dir in (hd, proj_p):
        if base_dir is None:
            continue
        try:
            rel_out = p.relative_to(base_dir).parts
        except ValueError:
            continue
        if any(seg.casefold() == ".git" for seg in rel_out):
            return True
    return False


def verify_uri_inspection_access(kernel: SystemKernelPort, uri: Optional[SemanticUri], hp: Optional[HostPath], *, action: str) -> None:
    """入k,URI,路徑->攔越權查機密與內核目錄->回None/拋錯"""
    caller_mod = resolve_active_caller_module()
    if caller_mod == CORE_MODULE_ID:
        return
    if is_active_cross_workspace_call():
        if uri is not None and uri.scheme in (PRIVATE_INTERNAL_URI_SCHEMES | {"storage.local", "cache"}):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Cross-workspace caller cannot {action} private scheme '{uri.scheme}://'.")
        if hp is not None and kernel.is_reserved_control_plane_path(hp, owner=None, allow_any_module_storage=False):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Cross-workspace caller cannot {action} reserved control-plane path.")
        return
    if caller_mod is not None:
        if uri is not None:
            if uri.scheme in SAME_WS_DENIED_URI_SCHEMES:
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Module '{caller_mod}' cannot {action} scheme '{uri.scheme}://'.")
            if _is_host_secret_uri(uri):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{caller_mod}' cannot {action} secret host configuration '{uri}'.",
                )
        if hp is not None and _is_same_ws_uri_read_denied_path(kernel, hp):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Module '{caller_mod}' cannot {action} reserved control-plane path.")


def _is_public_config_space_path(
    kernel: SystemKernelPort,
    abs_hp: HostPath,
    *,
    cfg_root: Optional[HostPath] = None,
    cfg_root_resolved: bool = False,
) -> bool:
    """入k,路徑->判是否位於公開config/目錄內且非.git->回bool"""
    eff_cfg = cfg_root if cfg_root_resolved else try_resolve_contained_subpath(kernel.yscb_root, "config")
    if eff_cfg is None:
        return False
    if os.name != "nt":
        p_s = abs_hp.comparison_key
        c_s = eff_cfg.comparison_key
        if p_s == c_s:
            return True
        if c_s == "/":
            rel_s = p_s[1:]
        else:
            c_pfx = c_s + "/"
            if not p_s.startswith(c_pfx):
                return False
            rel_s = p_s[len(c_pfx) :]
        if ".git" not in rel_s.lower():
            return True
        return not any(seg.casefold() == ".git" for seg in rel_s.split("/"))
    p = abs_hp.path
    c = eff_cfg.path
    if p != c and c not in p.parents:
        return False
    rel_parts = () if p == c else p.relative_to(c).parts
    return not any(seg.casefold() == ".git" for seg in rel_parts)


def is_space_file_visible_to_caller(
    kernel: SystemKernelPort,
    abs_hp: HostPath,
    caller_mod: Optional[ModuleId],
    cross_ws: bool,
    *,
    cfg_root: Optional[HostPath] = None,
    cfg_root_resolved: bool = False,
) -> bool:
    """入k,路徑,身分->判非控制面->回bool"""
    if caller_mod == CORE_MODULE_ID and not cross_ws:
        return True
    if cross_ws:
        return not kernel.is_reserved_control_plane_path(abs_hp, owner=None, allow_any_module_storage=False)
    if caller_mod is not None:
        if _is_public_config_space_path(kernel, abs_hp, cfg_root=cfg_root, cfg_root_resolved=cfg_root_resolved):
            return True
        return not kernel.is_reserved_control_plane_path(
            abs_hp,
            owner=caller_mod.value,
            allow_any_module_storage=True,
        )
    return True


def filter_caller_space_entries(
    kernel: SystemKernelPort,
    space_id_raw: str | SpaceId,
    entries: Sequence[SpaceFileEntry],
) -> tuple[list[SpaceFileEntry], bool]:
    """入k,空間,項目->濾控制面禁外倉->回元組"""
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    if caller_mod == CORE_MODULE_ID and not cross_ws:
        return (list(entries), False)
    if caller_mod is None and not cross_ws:
        return (list(entries), False)
    sid = space_id_raw if isinstance(space_id_raw, SpaceId) else SpaceId.parse(space_id_raw)
    cfg_root = try_resolve_contained_subpath(kernel.yscb_root, "config") if not cross_ws else None
    visible = [
        e
        for e in entries
        if is_space_file_visible_to_caller(
            kernel,
            e.abs_path,
            caller_mod,
            cross_ws,
            cfg_root=cfg_root,
            cfg_root_resolved=True,
        )
    ]
    if len(visible) < len(entries) and sid.owner not in ("", "core", "project") and (
        cross_ws or (caller_mod is not None and sid.owner != caller_mod.value)
    ):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Caller is not permitted to enumerate reserved paths inside foreign space '{sid}'.",
        )
    return (visible, cross_ws)


def filter_caller_diff_batch(
    kernel: SystemKernelPort,
    batch: SpaceDiffBatch,
) -> SpaceDiffBatch:
    """入k,批次->驗閉包濾路徑->回批次/拋錯"""
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    if (caller_mod == CORE_MODULE_ID or caller_mod is None) and not cross_ws:
        return batch
    sid = batch.space_id
    is_foreign_mod_space = sid.owner not in ("", "core", "project") and (
        cross_ws or (caller_mod is not None and sid.owner != caller_mod.value)
    )
    all_specs_map = {s.space_id: s for s in kernel.space_registry.list_spaces()}
    closure_specs: list[SpaceSpec] = []
    seen_sids: set[SpaceId] = set()
    queue_sids: list[SpaceId] = [sid]
    while queue_sids:
        cur_sid = queue_sids.pop(0)
        if cur_sid in seen_sids:
            continue
        seen_sids.add(cur_sid)
        cur_s = all_specs_map.get(cur_sid)
        if cur_s is None:
            continue
        closure_specs.append(cur_s)
        for comp_raw in cur_s.compose:
            comp_sid = _resolve_compose_ref_sid(comp_raw, cur_s.space_id.owner)
            if comp_sid is not None and comp_sid not in seen_sids:
                queue_sids.append(comp_sid)
    entry_roots: list[HostPath] = []
    cfg_root = try_resolve_contained_subpath(kernel.yscb_root, "config")
    for cur_spec in closure_specs:
        spec_owner = cur_spec.space_id.owner
        cur_foreign = is_foreign_mod_space or (
            spec_owner not in ("", "core", "project")
            and (cross_ws or (caller_mod is not None and spec_owner != caller_mod.value))
        )
        for ent_raw in cur_spec.entries:
            ent_uri: Optional[SemanticUri] = None
            if isinstance(ent_raw, SemanticUri):
                ent_uri = ent_raw
            elif isinstance(ent_raw, str) and "://" in ent_raw:
                try:
                    ent_uri = SemanticUri.parse(ent_raw)
                except (ValueError, YscbError):
                    ent_uri = None
            if ent_uri is not None:
                if spec_owner not in ("", "core", "project") and (
                    ent_uri.rel_path == "@" or ent_uri.rel_path.startswith("@/")
                ):
                    try:
                        ent_uri = ent_uri.bind_module(ModuleId(spec_owner))
                    except ValueError:
                        pass
                if cur_foreign:
                    if cross_ws:
                        if ent_uri.scheme in (PRIVATE_INTERNAL_URI_SCHEMES | {"storage", "storage.local", "cache", "config"}):
                            raise YscbError(
                                ErrorCode.ACCESS_DENIED,
                                f"Caller is not permitted to enumerate reserved paths inside foreign space '{sid}'.",
                            )
                    elif caller_mod is not None:
                        first_seg = ent_uri.rel_path.split("/", 1)[0].casefold() if ent_uri.rel_path else ""
                        if (
                            ent_uri.scheme in SAME_WS_DENIED_URI_SCHEMES
                            or _is_host_secret_uri(ent_uri)
                            or (
                                ent_uri.scheme in {"storage", "storage.local", "cache"}
                                and first_seg in _RESERVED_STORAGE_SEGS_CF
                            )
                        ):
                            raise YscbError(
                                ErrorCode.ACCESS_DENIED,
                                f"Caller is not permitted to enumerate reserved paths inside foreign space '{sid}'.",
                            )
                try:
                    phys_root = kernel.mount_table.resolve_physical(ent_uri)
                except YscbError:
                    phys_root = None
                if phys_root is not None:
                    if cur_foreign and not is_space_file_visible_to_caller(
                        kernel, phys_root, caller_mod, cross_ws, cfg_root=cfg_root, cfg_root_resolved=True
                    ):
                        raise YscbError(
                            ErrorCode.ACCESS_DENIED,
                            f"Caller is not permitted to enumerate reserved paths inside foreign space '{sid}'.",
                        )
                    entry_roots.append(phys_root)

    if not batch.has_changes:
        return batch

    live_changed_count = len(batch.added) + len(batch.modified)
    live_abs_by_rel: dict[SpacePath, HostPath] = {}
    if live_changed_count > 32:
        try:
            live_entries = list(kernel.space_registry.iter_raw_files(sid))
        except YscbError:
            live_entries = []
        live_abs_by_rel = {fe.rel_path: fe.abs_path for fe in live_entries}
    elif live_changed_count > 0:
        for sp in (*batch.added, *batch.modified):
            try:
                live_abs_by_rel[sp] = kernel.space_registry.resolve_file_path(sid, sp)
            except YscbError:
                pass

    def _is_rel_visible(rel_sp: SpacePath) -> bool:
        live_hp = live_abs_by_rel.get(rel_sp)
        if live_hp is not None:
            return is_space_file_visible_to_caller(
                kernel, live_hp, caller_mod, cross_ws, cfg_root=cfg_root, cfg_root_resolved=True
            )
        parts = tuple(p for p in rel_sp.rel_path.split("/") if p)
        cand_roots = (*entry_roots, kernel.host_dir, kernel.yscb_root)
        for base_hp in cand_roots:
            cand_hp = try_resolve_contained_subpath(base_hp, *parts) if parts else base_hp
            if cand_hp is not None and not is_space_file_visible_to_caller(
                kernel, cand_hp, caller_mod, cross_ws, cfg_root=cfg_root, cfg_root_resolved=True
            ):
                return False
        return True

    def _filter_seq(seq: Sequence[SpacePath]) -> tuple[SpacePath, ...]:
        kept: list[SpacePath] = []
        for sp in seq:
            if _is_rel_visible(sp):
                kept.append(sp)
            elif is_foreign_mod_space:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Caller is not permitted to enumerate reserved paths inside foreign space '{sid}'.",
                )
        return tuple(kept)

    return replace(
        batch,
        added=_filter_seq(batch.added),
        modified=_filter_seq(batch.modified),
        deleted=_filter_seq(batch.deleted),
    )


def _resolve_compose_ref_sid(raw_comp: str, cur_owner: str) -> Optional[SpaceId]:
    """入字串,owner->展相對名->回選配SpaceId"""
    cleaned = raw_comp.strip()
    if not cleaned:
        return None
    body = cleaned[1:].strip() if cleaned.startswith("!") else cleaned
    if not body:
        return None
    if body.startswith(("@.", "@/")):
        if not cur_owner:
            return None
        body = f"{cur_owner}/{body[2:]}"
    elif "/" not in body:
        body = f"/{body}"
    try:
        return SpaceId.parse(body)
    except ValueError:
        return None


def _spec_has_private_foreign_entries(
    spec: SpaceSpec,
    caller_mod: Optional[ModuleId],
    cross_ws: bool,
    *,
    kernel: Optional[SystemKernelPort] = None,
) -> bool:
    """入SpaceSpec,身分->查越權入口->回bool"""
    hidden_schemes = (
        (PRIVATE_INTERNAL_URI_SCHEMES | {"config", "config.local", "storage", "storage.local", "cache"})
        if cross_ws
        else (SAME_WS_DENIED_URI_SCHEMES | {"config.local"})
    )
    spec_owner = spec.space_id.owner
    for ent in spec.entries:
        eff_ent = ent
        if spec_owner not in ("", "core", "project") and (ent.rel_path == "@" or ent.rel_path.startswith("@/")):
            try:
                eff_ent = ent.bind_module(ModuleId(spec_owner))
            except ValueError:
                eff_ent = ent
        check_uris = [eff_ent]
        if kernel is not None:
            try:
                term_u = kernel.kernel_vfs.resolve_terminal_uri(eff_ent)
            except YscbError:
                term_u = eff_ent
            if term_u != eff_ent:
                check_uris.append(term_u)
        for cand_u in check_uris:
            if cand_u.scheme in hidden_schemes or _is_host_secret_uri(cand_u):
                return True
            if not cross_ws and cand_u.scheme in ("storage", "storage.local", "cache"):
                first_seg = cand_u.rel_path.split("/", 1)[0].casefold() if cand_u.rel_path else ""
                if first_seg in _RESERVED_STORAGE_SEGS_CF:
                    return True
        if kernel is not None:
            try:
                phys_hp = kernel.mount_table.resolve_physical(eff_ent)
            except YscbError:
                phys_hp = None
            if phys_hp is not None:
                p_obj = phys_hp.path
                yr_obj = kernel.yscb_root.path
                if (p_obj == yr_obj or yr_obj in p_obj.parents) and not is_space_file_visible_to_caller(
                    kernel, phys_hp, caller_mod, cross_ws
                ):
                    return True
    return False


def is_space_spec_visible_to_caller(
    spec: SpaceSpec,
    *,
    all_specs: Optional[Sequence[SpaceSpec]] = None,
    kernel: Optional[SystemKernelPort] = None,
) -> bool:
    """入SpaceSpec,全集->BFS驗可見->回bool"""
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    if (caller_mod is None or caller_mod == CORE_MODULE_ID) and not cross_ws:
        return True
    source_specs = (
        all_specs
        if all_specs is not None
        else (kernel.space_registry.list_spaces() if kernel is not None else (spec,))
    )
    specs_by_id = {s.space_id: s for s in source_specs}
    specs_by_id.setdefault(spec.space_id, spec)
    visited: set[SpaceId] = set()
    queue: list[SpaceSpec] = [spec]
    while queue:
        cur_spec = queue.pop(0)
        cur_sid = cur_spec.space_id
        if cur_sid in visited:
            continue
        visited.add(cur_sid)
        if cur_sid.name in ("gitignore", "readonly"):
            return False
        if cross_ws and cur_sid.owner not in ("core", "project"):
            return False
        if _spec_has_private_foreign_entries(cur_spec, caller_mod, cross_ws, kernel=kernel):
            return False
        for raw_comp in cur_spec.compose:
            comp_sid = _resolve_compose_ref_sid(raw_comp, cur_sid.owner)
            if comp_sid is None:
                return False
            comp_spec = specs_by_id.get(comp_sid)
            if comp_spec is None:
                return False
            if comp_sid not in visited:
                queue.append(comp_spec)
    return True


def require_visible_space_spec(kernel: SystemKernelPort, raw_space_id: str | SpaceId) -> SpaceSpec:
    """入k,ID->查空間驗可見->回SpaceSpec/拋錯"""
    sid = raw_space_id if isinstance(raw_space_id, SpaceId) else SpaceId.parse(raw_space_id)
    all_specs = kernel.space_registry.list_spaces()
    matched = next((s for s in all_specs if s.space_id == sid), None)
    if matched is None:
        raise YscbError(ErrorCode.SPACE_NOT_FOUND, f"Logical space '{sid}' is not registered.")
    if not is_space_spec_visible_to_caller(matched, all_specs=all_specs, kernel=kernel):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Caller is not permitted to access foreign or reserved space '{sid}'.",
        )
    return matched


def _is_caller_owned_cursor_name(owner: str, consumer: str) -> bool:
    """入owner,consumer->驗前綴歸屬->回bool"""
    return (
        consumer == owner
        or consumer.startswith(f"{owner}:")
        or consumer.startswith(f"{owner}/")
        or consumer.startswith(f"{owner}.")
    )


def verify_space_cursor_read_access(consumer: str) -> None:
    """入consumer->禁跨倉驗前綴->回None/拋錯"""
    clean_cons = require_pure_str(consumer, "consumer", non_empty=True)
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    if (caller_mod is None or caller_mod == CORE_MODULE_ID) and not cross_ws:
        return
    if cross_ws:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            "Cross-workspace caller is not permitted to inspect consumer cursors.",
        )
    if caller_mod is not None and not _is_caller_owned_cursor_name(caller_mod.value, clean_cons):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Module '{caller_mod}' is not permitted to inspect cursor '{clean_cons}'.",
        )


def _scrub_space_spec_for_caller(spec: SpaceSpec) -> SpaceSpec:
    """入SpaceSpec->剔越權入口->回SpaceSpec"""
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    if (caller_mod is None or caller_mod == CORE_MODULE_ID) and not cross_ws:
        return spec
    hidden_schemes = (
        (PRIVATE_INTERNAL_URI_SCHEMES | {"config", "config.local", "storage", "storage.local", "cache"})
        if cross_ws
        else (SAME_WS_DENIED_URI_SCHEMES | {"config.local"})
    )
    spec_owner = spec.space_id.owner
    kept_entries: list[SemanticUri] = []
    for ent in spec.entries:
        eff_ent = ent
        if spec_owner not in ("", "core", "project") and (ent.rel_path == "@" or ent.rel_path.startswith("@/")):
            try:
                eff_ent = ent.bind_module(ModuleId(spec_owner))
            except ValueError:
                eff_ent = ent
        if eff_ent.scheme in hidden_schemes or _is_host_secret_uri(eff_ent):
            continue
        if not cross_ws and eff_ent.scheme in ("storage", "storage.local", "cache"):
            first_seg = eff_ent.rel_path.split("/", 1)[0].casefold() if eff_ent.rel_path else ""
            if first_seg in _RESERVED_STORAGE_SEGS_CF:
                continue
        kept_entries.append(ent)
    if len(kept_entries) == len(spec.entries):
        return spec
    return replace(spec, entries=tuple(kept_entries))


def filter_visible_space_specs_for_caller(
    specs: Sequence[SpaceSpec],
    *,
    all_specs: Optional[Sequence[SpaceSpec]] = None,
    kernel: Optional[SystemKernelPort] = None,
) -> list[SpaceSpec]:
    """入空間集->篩可見並淨化->回清單"""
    eff_all = all_specs if all_specs is not None else (kernel.space_registry.list_spaces() if kernel is not None else specs)
    return [
        _scrub_space_spec_for_caller(s)
        for s in specs
        if is_space_spec_visible_to_caller(s, all_specs=eff_all, kernel=kernel)
    ]


def scrub_space_status_for_caller(st: SpaceStatusSnapshot) -> SpaceStatusSnapshot:
    """入快照->脫敏非自有游標->回快照"""
    caller_mod = resolve_active_caller_module()
    cross_ws = is_active_cross_workspace_call()
    if (caller_mod is None or caller_mod == CORE_MODULE_ID) and not cross_ws:
        return st
    if cross_ws:
        return replace(st, cursors=())
    if caller_mod is not None:
        own = caller_mod.value
        kept_cur = tuple(c for c in st.cursors if _is_caller_owned_cursor_name(own, c.consumer_id))
        if len(kept_cur) != len(st.cursors):
            return replace(st, cursors=kept_cur)
    return st


def resolve_visible_space_status(kernel: SystemKernelPort, raw_space_id: str | SpaceId) -> SpaceStatusSnapshot:
    """入k,ID->驗可見讀淨化快照->回快照/拋錯"""
    sid = raw_space_id if isinstance(raw_space_id, SpaceId) else SpaceId.parse(raw_space_id)
    all_specs = kernel.space_registry.list_spaces()
    matched = next((s for s in all_specs if s.space_id == sid), None)
    if matched is not None and not is_space_spec_visible_to_caller(matched, all_specs=all_specs, kernel=kernel):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Caller is not permitted to inspect status for foreign or reserved space '{sid}'.",
        )
    return scrub_space_status_for_caller(kernel.space_scanner.status(sid))


def verify_fs_clean_access(req: FsCleanInput) -> None:
    """入req->禁跨倉限清自有空間->回None/拋錯"""
    if is_active_cross_workspace_call():
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            "Cross-workspace caller is not permitted to clean logical space state.",
        )
    caller_mod = resolve_active_caller_module()
    if caller_mod is not None and caller_mod != CORE_MODULE_ID:
        if req.space_id is None:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Module '{caller_mod}' cannot clean all workspace spaces; specify an owned space_id.",
            )
        sp_id = SpaceId.parse(req.space_id)
        if sp_id.owner != caller_mod.value:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Module '{caller_mod}' is not permitted to clean space '{sp_id}'.",
            )
        if req.consumer is not None:
            verify_space_cursor_owner_access(req.consumer, action="clean")


def verify_space_cursor_owner_access(consumer: str, *, action: str) -> None:
    """入consumer,動作->驗游標權->回None/拋錯"""
    reject_cross_workspace_mutation(f"{action} space consumer cursor")
    caller_mod = resolve_active_caller_module()
    if caller_mod is not None and caller_mod != CORE_MODULE_ID:
        if not _is_caller_owned_cursor_name(caller_mod.value, consumer):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Module '{caller_mod}' is not permitted to {action} cursor '{consumer}'.",
            )


def resolve_module_config_schema(kernel: SystemKernelPort, mid: ModuleId) -> Optional[JsonObject]:
    """入k,ModuleId->O_NOFOLLOW讀Schema->回dict"""
    schema_hp = try_resolve_contained_subpath(kernel.yscb_root, ".modules", mid.value, "config.schema.json")
    if schema_hp is not None and not is_symlink_or_reparse(str(schema_hp)):
        try:
            raw_b = read_nofollow_regular_bytes(str(schema_hp), max_bytes=MAX_JSON_FILE_BYTES)
        except OSError:
            raw_b = None
        if raw_b is not None:
            try:
                return strict_parse_json_object(raw_b.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                pass
    schema_cls = kernel.resolve_module_config_type(mid)
    if schema_cls is not None:
        try:
            return SchemaExporter.export(schema_cls, title=f"{mid.value}Config")
        except (ValueError, TypeError, YscbError):
            return None
    return None


def resolve_isolated_match_target(
    kernel: SystemKernelPort,
    raw_target: str,
    caller_cwd: HostPath,
    caller_mod: Optional[ModuleId],
    cross_ws: bool,
    *,
    task_name: str,
) -> tuple[SemanticUri, Optional[HostPath]]:
    """入k/target/cwd/caller->隔離VFS解析並驗權->回(uri,hp)"""
    clean_tgt = require_pure_str(raw_target, "target", non_empty=True).strip()
    if cross_ws:
        if "://" not in clean_tgt:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Cross-workspace caller must pass a SemanticUri to '{task_name}'.",
            )
        if SemanticUri.parse(clean_tgt).uses_module_placeholder:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Unbound module placeholder '@/' in cross-workspace URI: {clean_tgt}",
            )
    caller_vfs = kernel.scoped_vfs_for_module(None if cross_ws else caller_mod)
    resolved_u = caller_vfs.resolve_caller_uri(clean_tgt, caller_cwd)
    target_hp = caller_vfs.try_get_physical_path(resolved_u)
    verify_uri_inspection_access(kernel, resolved_u, target_hp, action="match")
    return (resolved_u, target_hp)


def lookup_dotted_config_value(doc: JsonObject, dotted_key: str) -> JsonValue:
    """入dict,鍵->查巢狀或平鋪鍵->回值/拋錯"""
    clean = require_pure_str(dotted_key, "config key", non_empty=True).strip()
    parts = clean.split(".")
    if any(not p for p in parts):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid dotted configuration key: {dotted_key!r}")
    cur: JsonValue = doc
    nested_found = True
    for seg in parts:
        if not isinstance(cur, Mapping) or seg not in cur:
            nested_found = False
            break
        cur = cur[seg]
    if nested_found:
        return cur
    if clean in doc:
        return doc[clean]
    if dotted_key in doc:
        return doc[dotted_key]
    return None
