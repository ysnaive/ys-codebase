"""職責:SDK工作區探索、tasks.index.json路由解析、Tier1虛擬環境驗證與磁碟狀態指紋。
信任:磁碟檔案與JSON不可信,執行無連結邊界檢查與限額常規檔讀取。
並發:純無狀態探索函式與RLock保護之SdkWorkspaceModuleProvider。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
import sys
import threading
from typing import Callable, Final, Mapping, Optional, Sequence

from core.execution.event import normalize_payload_filter
from core.execution.runtime import (
    CORE_MODULE_ID,
    MODULES_DIRNAME,
    CliBindingSpec,
    ConcurrencyMode,
    DispatchMode,
    ModuleDescriptor,
    ModuleProviderPort,
    PeriodicScheduleSpec,
    SecurityTier,
    SelfMutationScope,
    SubscriptionRouteSpec,
    TaskExposure,
    TaskRouteSpec,
)
from core.foundation import (
    IS_WINDOWS,
    EventId,
    HostPath,
    JsonPrimitive,
    ModuleId,
    TaskId,
    YscbError,
    is_allowed_posix_root_symlink,
    is_path_symlink_or_reparse,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    strict_parse_json_object,
    validate_relative_segment,
)
from core.metadata.config import (
    ConfigStore,
    ModuleManifest,
    extract_registered_module_ids_strict,
    parse_pip_constraint_clauses,
    parse_pip_package_and_extras,
)
from core.metadata.contributes import discover_installed_manifests_map

_MAX_INDEX_FILE_BYTES: Final[int] = 8 * 1024 * 1024
_MAX_ENV_META_BYTES: Final[int] = 65536
_ENV_GROUP_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_-]+$")


def is_symlink_or_reparse_path(path: Path) -> bool:
    """入p->委派 `is_path_symlink_or_reparse` 驗符號連結與危險 Windows 重解析點->回bool"""
    return is_path_symlink_or_reparse(path)


def has_forbidden_symlink_in_path(path: Path) -> bool:
    """入p->掃祖先禁連結（豁免POSIX根別名）->回bool"""
    parts = path.parts
    if not parts:
        return True
    cur = Path(parts[0])
    for seg in parts[1:]:
        cur = cur / seg
        if is_symlink_or_reparse_path(cur) and not is_allowed_posix_root_symlink(cur):
            return True
    return False


def _read_nofollow_bounded_bytes(target_file: Path, max_bytes: int) -> Optional[bytes]:
    """入p/max->驗無連結與常規檔後限額讀->回bytes|None"""
    if has_forbidden_symlink_in_path(target_file) or is_symlink_or_reparse_path(target_file):
        return None
    try:
        st = os.lstat(target_file)
        if not stat.S_ISREG(st.st_mode) or st.st_size > max_bytes:
            return None
        with open(target_file, "rb") as fh:
            data = fh.read(max_bytes + 1)
    except OSError:
        return None
    return data if len(data) <= max_bytes else None


def _parse_str_tuple_field(
    raw_val: object,
    label: str,
    *,
    non_empty: bool,
    forbid_ws_or_ctrl: bool = False,
) -> tuple[str, ...]:
    """入val->驗str禁控制碼->回tuple|拋錯"""
    if raw_val is None:
        return ()
    if not isinstance(raw_val, list):
        raise ValueError(f"Expected list for {label}")
    out: list[str] = []
    for item in raw_val:
        s = require_pure_str(item, label, non_empty=non_empty)
        if forbid_ws_or_ctrl and any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in s):
            raise ValueError(f"Illegal whitespace or control character in {label}: {s!r}")
        out.append(s)
    return tuple(out)


def _parse_subscription_specs(raw_subs: object) -> tuple[SubscriptionRouteSpec, ...]:
    """入list->解析EventId/filter->回tuple|拋錯"""
    if raw_subs is None:
        return ()
    if not isinstance(raw_subs, list):
        raise ValueError("Expected list for subscriptions")
    out: list[SubscriptionRouteSpec] = []
    for sub_item in raw_subs:
        if not isinstance(sub_item, Mapping):
            raise ValueError("Expected object in subscriptions")
        eid = EventId(require_pure_str(sub_item.get("event_id"), "subscription.event_id", non_empty=True))
        raw_f = sub_item.get("payload_filter")
        norm_f: Optional[Mapping[str, tuple[JsonPrimitive, ...]]] = None
        if raw_f is not None:
            if not isinstance(raw_f, Mapping):
                raise ValueError("Expected mapping for payload_filter")
            parsed_f: dict[str, tuple[JsonPrimitive, ...]] = {}
            for fk, fv in raw_f.items():
                key_s = require_pure_str(fk, "payload_filter key", non_empty=True)
                if not isinstance(fv, list):
                    raise ValueError("Expected list in payload_filter")
                prims: list[JsonPrimitive] = []
                for elem in fv:
                    if elem is None or isinstance(elem, (bool, int, float, str)):
                        prims.append(elem)
                    else:
                        raise ValueError("Non-primitive in payload_filter")
                parsed_f[key_s] = tuple(prims)
            norm_f = normalize_payload_filter(parsed_f)
        bg_only = require_pure_bool(sub_item.get("background_only", False), "subscription.background_only")
        out.append(SubscriptionRouteSpec(event_id=eid, payload_filter=norm_f, background_only=bg_only))
    return tuple(out)


def _parse_periodic_spec(raw_periodic: object) -> Optional[PeriodicScheduleSpec]:
    """入dict->驗週期與鍵->回spec|None|拋錯"""
    if raw_periodic is None:
        return None
    if not isinstance(raw_periodic, Mapping):
        raise ValueError("Expected mapping for periodic")
    raw_iv = raw_periodic.get("default_interval_sec")
    if isinstance(raw_iv, bool) or not isinstance(raw_iv, (int, float)):
        raise ValueError("Invalid default_interval_sec")
    raw_ik = raw_periodic.get("interval_config_key")
    raw_ek = raw_periodic.get("enabled_config_key")
    return PeriodicScheduleSpec(
        default_interval_sec=float(raw_iv),
        interval_config_key=require_pure_str(raw_ik, "interval_config_key", non_empty=True) if raw_ik is not None else None,
        enabled_config_key=require_pure_str(raw_ek, "enabled_config_key", non_empty=True) if raw_ek is not None else None,
    )


def _parse_single_indexed_route_spec(item: Mapping[str, object]) -> TaskRouteSpec:
    """入dict->驗路由/CLI->回TaskRouteSpec|拋錯"""
    tid = TaskId(require_pure_str(item.get("task_id"), "task_id", non_empty=True))
    exposure = TaskExposure(require_pure_str(item.get("exposure"), "exposure", non_empty=True))
    security_tier = SecurityTier(require_pure_str(item.get("security_tier"), "security_tier", non_empty=True))
    dispatch_mode = DispatchMode(require_pure_str(item.get("dispatch_mode"), "dispatch_mode", non_empty=True))
    for list_key in ("args", "options"):
        raw_seq = item.get(list_key)
        if raw_seq is not None and (
            not isinstance(raw_seq, list) or not all(isinstance(elem, Mapping) for elem in raw_seq)
        ):
            raise ValueError(f"Expected list of objects for {list_key}")
    mutation_scope = SelfMutationScope(
        require_pure_str(item.get("mutation_scope", "none"), "mutation_scope", non_empty=True)
    )
    concurrency_mode = ConcurrencyMode(
        require_pure_str(item.get("concurrency_mode", "parallel"), "concurrency_mode", non_empty=True)
    )
    interactive_tty = require_pure_bool(item.get("interactive_tty", False), "interactive_tty")
    cmd_path = _parse_str_tuple_field(
        item.get("command_path", []),
        "command_path",
        non_empty=True,
        forbid_ws_or_ctrl=True,
    )
    aliases = _parse_str_tuple_field(
        item.get("aliases", []),
        "aliases",
        non_empty=True,
        forbid_ws_or_ctrl=True,
    )
    summary = require_pure_str(item.get("summary", ""), "summary")
    usage_pros = _parse_str_tuple_field(item.get("usage_pros", []), "usage_pros", non_empty=False)
    usage_cons = _parse_str_tuple_field(item.get("usage_cons", []), "usage_cons", non_empty=False)
    cli_spec: Optional[CliBindingSpec] = None
    if exposure == TaskExposure.CLI_AND_SDK:
        if not cmd_path:
            if tid.module_id == CORE_MODULE_ID or aliases:
                raise ValueError("Invalid empty command_path on core or aliased CLI task")
            eff_cp = (tid.module_id.value,)
        else:
            eff_cp = cmd_path
        cli_spec = CliBindingSpec(
            command_path=eff_cp,
            summary=summary or f"Execute {tid}",
            aliases=aliases,
            usage_pros=usage_pros,
            usage_cons=usage_cons,
        )
    raw_rk = item.get("resource_key")
    resource_key = require_pure_str(raw_rk, "resource_key", non_empty=True) if raw_rk is not None else None
    raw_tmo = item.get("timeout_ms")
    timeout_ms = require_pure_int(raw_tmo, "timeout_ms", min_val=1) if raw_tmo is not None else None
    return TaskRouteSpec(
        task_id=tid,
        exposure=exposure,
        cli=cli_spec,
        dispatch_mode=dispatch_mode,
        mutation_scope=mutation_scope,
        interactive_tty=interactive_tty,
        security_tier=security_tier,
        resource_key=resource_key,
        concurrency_mode=concurrency_mode,
        timeout_ms=timeout_ms,
        subscriptions=_parse_subscription_specs(item.get("subscriptions")),
        periodic=_parse_periodic_spec(item.get("periodic")),
    )


def parse_indexed_route_specs(idx_file: Path, mod_id: ModuleId) -> tuple[TaskRouteSpec, ...]:
    """入檔/id->無連結讀驗路由->回tuple"""
    raw_bytes = _read_nofollow_bounded_bytes(idx_file, _MAX_INDEX_FILE_BYTES)
    if raw_bytes is None:
        return ()
    try:
        doc = strict_parse_json_object(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return ()
    ver = doc.get("schema_version")
    if type(ver) is not int or ver != 2 or doc.get("module_id") != mod_id.value:
        return ()
    try:
        _ = require_pure_str(doc.get("description", ""), "description")
        _ = _parse_str_tuple_field(
            doc.get("module_aliases", []),
            "module_aliases",
            non_empty=True,
            forbid_ws_or_ctrl=True,
        )
    except ValueError:
        return ()
    raw_tasks = doc.get("tasks")
    if not isinstance(raw_tasks, list):
        return ()
    routes: list[TaskRouteSpec] = []
    seen_tids: set[TaskId] = set()
    seen_cli_paths: set[tuple[str, ...]] = set()
    try:
        for item in raw_tasks:
            if not isinstance(item, Mapping):
                return ()
            spec = _parse_single_indexed_route_spec(item)
            if spec.task_id.module_id != mod_id or spec.task_id in seen_tids:
                return ()
            if spec.cli is not None:
                if spec.cli.command_path in seen_cli_paths:
                    return ()
                seen_cli_paths.add(spec.cli.command_path)
            seen_tids.add(spec.task_id)
            routes.append(spec)
    except (TypeError, ValueError, YscbError):
        return ()
    return tuple(routes)


def load_disk_core_route_specs(workspace_root: HostPath) -> tuple[TaskRouteSpec, ...]:
    """入root->讀core索引->回tuple"""
    ws_path = workspace_root.path
    if has_forbidden_symlink_in_path(ws_path) or not ws_path.is_dir():
        return ()
    core_idx = ws_path / MODULES_DIRNAME / CORE_MODULE_ID.value / "tasks.index.json"
    return parse_indexed_route_specs(core_idx, CORE_MODULE_ID)


def _build_unready_tier1_sentinel(workspace_root: HostPath, token: str) -> HostPath:
    """入root/tok->組哨兵路徑->回HostPath"""
    stem = f".yscb_unready_tier1_{token}"
    cand_dir = workspace_root.path / stem
    suffix_idx = 1
    while os.path.lexists(cand_dir):
        cand_dir = workspace_root.path / f"{stem}_{suffix_idx}"
        suffix_idx += 1
    rel_py = ("Scripts", "python.exe") if IS_WINDOWS else ("bin", "python")
    return HostPath(cand_dir.joinpath(*rel_py))


def _pyvenv_cfg_enforces_isolated(raw_cfg_bytes: bytes) -> bool:
    """入bytes->驗isolated=false->回bool"""
    found = False
    for line in raw_cfg_bytes.decode("utf-8", errors="replace").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        if k.strip().lower() == "include-system-site-packages":
            if v.strip().lower() != "false":
                return False
            found = True
    return found


@dataclasses.dataclass(frozen=True, slots=True)
class _ExpectedEnvIdentity:
    """venv身分DTO;存group/tag/digest16"""

    group: str
    py_tag: str
    platform_tag: str
    canonical_specs: list[str]
    digest16: str

    @property
    def dirname(self) -> str:
        """入()->拼group_py_digest->回str"""
        return f"{self.group}_{self.py_tag}_{self.digest16}"


def _resolve_verified_venv_python(
    workspace_root: HostPath,
    venv_root: Path,
    expected: _ExpectedEnvIdentity,
) -> HostPath:
    """入root/id->驗cfg/meta/exe->回HostPath"""
    unready_tok = expected.group
    if is_symlink_or_reparse_path(venv_root) or not venv_root.is_dir():
        return _build_unready_tier1_sentinel(workspace_root, unready_tok)
    env_dir = venv_root / expected.dirname
    if is_symlink_or_reparse_path(env_dir) or not env_dir.is_dir():
        return _build_unready_tier1_sentinel(workspace_root, unready_tok)

    cfg_bytes = _read_nofollow_bounded_bytes(env_dir / "pyvenv.cfg", _MAX_ENV_META_BYTES)
    if cfg_bytes is None or not _pyvenv_cfg_enforces_isolated(cfg_bytes):
        return _build_unready_tier1_sentinel(workspace_root, unready_tok)

    meta_bytes = _read_nofollow_bounded_bytes(env_dir / ".yscb_env_meta.json", _MAX_ENV_META_BYTES)
    if meta_bytes is None:
        return _build_unready_tier1_sentinel(workspace_root, unready_tok)
    try:
        meta_doc = strict_parse_json_object(meta_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return _build_unready_tier1_sentinel(workspace_root, unready_tok)
    if (
        meta_doc.get("complete") is not True
        or meta_doc.get("group") != expected.group
        or meta_doc.get("env_hash") != expected.digest16
        or meta_doc.get("py_tag") != expected.py_tag
        or meta_doc.get("platform_tag") != expected.platform_tag
        or meta_doc.get("pip_specs") != expected.canonical_specs
    ):
        return _build_unready_tier1_sentinel(workspace_root, unready_tok)

    bin_sub = env_dir / ("Scripts" if IS_WINDOWS else "bin")
    if is_symlink_or_reparse_path(bin_sub) or not bin_sub.is_dir():
        return _build_unready_tier1_sentinel(workspace_root, unready_tok)
    exe_cand = bin_sub / ("python.exe" if IS_WINDOWS else "python")
    if not os.path.lexists(exe_cand) or not os.path.isfile(exe_cand):
        return _build_unready_tier1_sentinel(workspace_root, unready_tok)
    if not IS_WINDOWS and not os.access(exe_cand, os.X_OK):
        return _build_unready_tier1_sentinel(workspace_root, unready_tok)
    try:
        return HostPath(exe_cand)
    except ValueError:
        return _build_unready_tier1_sentinel(workspace_root, unready_tok)


def _resolve_tier1_venv_pythons(
    workspace_root: HostPath,
    manifests: Mapping[ModuleId, ModuleManifest],
) -> dict[ModuleId, HostPath]:
    """入root/mfs->算雜湊驗venv->回dict"""
    venv_root = workspace_root.path / ".venv"
    py_tag = f"py{sys.version_info.major}{sys.version_info.minor}"
    machine_lower = platform.machine().lower()
    platform_tag = f"{sys.platform}_{machine_lower}"
    members_by_group: dict[str, list[ModuleId]] = {}
    clauses_by_group: dict[str, dict[str, set[str]]] = {}
    extras_by_group: dict[str, dict[str, set[str]]] = {}
    resolved_py: dict[ModuleId, HostPath] = {}

    for mf in manifests.values():
        if not mf.is_tier1:
            continue
        fallback_tok = f"mod_{mf.id.value}"
        try:
            raw_src = mf.venv_group if mf.venv_group is not None else f"mod_{mf.id.value}"
            clean_group = validate_relative_segment(raw_src, label="venv group")
            if _ENV_GROUP_NAME_RE.fullmatch(clean_group) is None:
                raise ValueError("Invalid venv group token")
            fallback_tok = clean_group
            pkg_bucket: dict[str, set[str]] = {}
            ext_bucket: dict[str, set[str]] = {}
            for raw_pkg, raw_ver in mf.pip_dependencies.items():
                norm_base, pkg_extras = parse_pip_package_and_extras(raw_pkg)
                pkg_bucket.setdefault(norm_base, set()).update(parse_pip_constraint_clauses(raw_ver))
                ext_bucket.setdefault(norm_base, set()).update(pkg_extras)
            if not pkg_bucket:
                raise ValueError("Empty Tier 1 dependencies")
        except ValueError:
            resolved_py[mf.id] = _build_unready_tier1_sentinel(workspace_root, fallback_tok)
            continue

        members_by_group.setdefault(clean_group, []).append(mf.id)
        grp_map = clauses_by_group.setdefault(clean_group, {})
        grp_ext = extras_by_group.setdefault(clean_group, {})
        for base_pkg, cls_set in pkg_bucket.items():
            grp_map.setdefault(base_pkg, set()).update(cls_set)
            grp_ext.setdefault(base_pkg, set()).update(ext_bucket.get(base_pkg, set()))

    for clean_group, mod_ids in members_by_group.items():
        grp_map = clauses_by_group[clean_group]
        grp_ext = extras_by_group[clean_group]
        canonical_specs = [
            f"{base_pkg}{('[' + ','.join(sorted(grp_ext[base_pkg])) + ']') if grp_ext.get(base_pkg) else ''}{','.join(sorted(grp_map[base_pkg]))}"
            for base_pkg in sorted(grp_map)
        ]
        hash_payload = {
            "canonical_pip_specs": canonical_specs,
            "machine": machine_lower,
            "platform": sys.platform,
            "py_tag": py_tag,
        }
        canonical_json = json.dumps(hash_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        digest16 = hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()[:16]
        expected_id = _ExpectedEnvIdentity(
            group=clean_group,
            py_tag=py_tag,
            platform_tag=platform_tag,
            canonical_specs=canonical_specs,
            digest16=digest16,
        )
        group_py = _resolve_verified_venv_python(workspace_root, venv_root, expected_id)
        for mid in mod_ids:
            resolved_py[mid] = group_py
    return resolved_py


def discover_initialized_host_context(
    workspace_root: HostPath,
) -> tuple[Optional[HostPath], Optional[ConfigStore]]:
    """入root->向上尋組態->回tuple"""
    ws_path = workspace_root.path
    if has_forbidden_symlink_in_path(ws_path) or is_symlink_or_reparse_path(ws_path):
        return (None, None)
    cur_anc = ws_path
    for _depth in range(64):
        if has_forbidden_symlink_in_path(cur_anc) or is_symlink_or_reparse_path(cur_anc):
            break
        cfg_file = cur_anc / "yscb.config.json"
        if cfg_file.is_file() and not is_symlink_or_reparse_path(cfg_file):
            try:
                anc_hp = HostPath(cur_anc)
                probe_store = ConfigStore(host_dir=anc_hp, yscb_root=workspace_root)
                host_cfg = probe_store.load_host_config()
                root_cand = Path(host_cfg.yscb_root.strip())
                if (root_cand.drive or root_cand.anchor) and not root_cand.is_absolute():
                    raise ValueError("Half-qualified yscb_root")
                raw_root_cand = root_cand if root_cand.is_absolute() else (cur_anc / root_cand)
                if has_forbidden_symlink_in_path(raw_root_cand) or is_symlink_or_reparse_path(raw_root_cand):
                    raise ValueError("Symlinked yscb_root")
                if HostPath(raw_root_cand) == workspace_root:
                    return (anc_hp, probe_store)
            except (OSError, ValueError, YscbError):
                pass
        if cur_anc.parent == cur_anc:
            break
        cur_anc = cur_anc.parent
    return (None, None)


def _feed_stat_token(update_fn: Callable[[bytes], object], tag: str, target: Path) -> None:
    """入fn/tag/p->stat入雜湊->無"""
    if is_symlink_or_reparse_path(target):
        return
    try:
        st = os.lstat(target)
    except OSError:
        return
    if stat.S_ISREG(st.st_mode):
        update_fn(f"{tag}:{st.st_mtime_ns}:{st.st_size}\n".encode("utf-8"))


def _feed_json_tree_token(update_fn: Callable[[bytes], object], tag: str, root_dir: Path) -> None:
    """入fn/tag/dir->掃JSON入雜湊->無"""
    if is_symlink_or_reparse_path(root_dir) or not root_dir.is_dir():
        return
    stack: list[tuple[str, Path]] = [(tag, root_dir)]
    while stack:
        cur_tag, cur_p = stack.pop()
        try:
            with os.scandir(cur_p) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        for ent in entries:
            if ent.name.startswith(".tmp") or ent.is_symlink():
                continue
            ent_p = cur_p / ent.name
            if is_symlink_or_reparse_path(ent_p):
                continue
            try:
                if ent.is_dir(follow_symlinks=False):
                    stack.append((f"{cur_tag}/{ent.name}", ent_p))
                elif ent.name.endswith(".json") and ent.is_file(follow_symlinks=False):
                    fst = ent.stat(follow_symlinks=False)
                    update_fn(f"{cur_tag}/{ent.name}:{fst.st_mtime_ns}:{fst.st_size}\n".encode("utf-8"))
            except OSError:
                continue


def compute_sdk_disk_tokens(
    workspace_root: HostPath,
    bound_host_dir: Optional[HostPath],
) -> tuple[str, str]:
    """入root/host->算模組與組態指紋->回雙str"""
    ws_p = workspace_root.path
    if has_forbidden_symlink_in_path(ws_p) or is_symlink_or_reparse_path(ws_p):
        return ("", "")
    mods_h = hashlib.sha256()
    cfg_h = hashlib.sha256()
    cand_hosts: list[Path] = []
    if bound_host_dir is not None:
        cand_hosts.append(bound_host_dir.path)
    else:
        disc_host, _disc_store = discover_initialized_host_context(workspace_root)
        if disc_host is not None:
            cand_hosts.append(disc_host.path)
        else:
            anc = ws_p
            for _ in range(64):
                if has_forbidden_symlink_in_path(anc) or is_symlink_or_reparse_path(anc):
                    break
                cand_hosts.append(anc)
                if anc.parent == anc:
                    break
                anc = anc.parent
    for idx_h, h_dir in enumerate(cand_hosts):
        _feed_stat_token(mods_h.update, f"h{idx_h}:cfg", h_dir / "yscb.config.json")
        _feed_stat_token(cfg_h.update, f"h{idx_h}:cfg", h_dir / "yscb.config.json")
        _feed_stat_token(cfg_h.update, f"h{idx_h}:lcfg", h_dir / "yscb.config.local.json")
    mods_dir = ws_p / MODULES_DIRNAME
    if not is_symlink_or_reparse_path(mods_dir) and mods_dir.is_dir():
        try:
            with os.scandir(mods_dir) as it:
                mod_ents = sorted(it, key=lambda e: e.name)
        except OSError:
            mod_ents = []
        for me in mod_ents:
            if me.name.startswith(".") or me.is_symlink():
                continue
            mp = mods_dir / me.name
            if is_symlink_or_reparse_path(mp):
                continue
            _feed_stat_token(mods_h.update, f"mf:{me.name}", mp / "manifest.json")
            _feed_stat_token(mods_h.update, f"ti:{me.name}", mp / "tasks.index.json")
            _feed_json_tree_token(cfg_h.update, f"contrib:{me.name}", mp / "contributes")
    venvs_dir = ws_p / ".venv"
    if not is_symlink_or_reparse_path(venvs_dir) and venvs_dir.is_dir():
        try:
            with os.scandir(venvs_dir) as vit:
                venv_ents = sorted(vit, key=lambda e: e.name)
        except OSError:
            venv_ents = []
        for ve in venv_ents:
            if ve.name.startswith(".") or ve.is_symlink():
                continue
            vp = venvs_dir / ve.name
            if is_symlink_or_reparse_path(vp):
                continue
            _feed_stat_token(mods_h.update, f"vm:{ve.name}", vp / ".yscb_env_meta.json")
            _feed_stat_token(mods_h.update, f"vc:{ve.name}", vp / "pyvenv.cfg")
    _feed_json_tree_token(cfg_h.update, "cfg", ws_p / "config")
    _feed_json_tree_token(cfg_h.update, "lcfg", ws_p / "config.local")
    sp_base = ws_p / "storage.local" / "core" / "space"
    if not is_symlink_or_reparse_path(sp_base):
        for db_name in ("state.db", "state.db-wal", "state.db-shm"):
            _feed_stat_token(cfg_h.update, f"sp:{db_name}", sp_base / db_name)
    return (mods_h.hexdigest()[:24], cfg_h.hexdigest()[:24])


class SdkWorkspaceModuleProvider(ModuleProviderPort):
    """模組提供者;RLock護_cached與排除集"""

    def __init__(
        self,
        workspace_root: HostPath,
        excluded_ids: frozenset[ModuleId],
        host_dir: Optional[HostPath] = None,
    ) -> None:
        """入root/ex/host->建RLock->無"""
        self._workspace_root = workspace_root
        self._excluded = excluded_ids
        self._host_dir = host_dir
        self._lock = threading.RLock()
        self._cached: Optional[tuple[ModuleDescriptor, ...]] = None

    def _scan_disk_descriptors(self) -> tuple[ModuleDescriptor, ...]:
        """入()->掃清單/venv/索引->回tuple"""
        ws_path = self._workspace_root.path
        if has_forbidden_symlink_in_path(ws_path) or is_symlink_or_reparse_path(ws_path):
            return ()
        mods_root = ws_path / MODULES_DIRNAME
        if is_symlink_or_reparse_path(mods_root) or not mods_root.is_dir():
            return ()
        raw_manifests = discover_installed_manifests_map(self._workspace_root)
        disc_host, _unused_store = discover_initialized_host_context(self._workspace_root)
        has_explicit_or_std_cfg = False
        for chk_dir in (
            *([self._host_dir.path] if self._host_dir is not None else []),
            self._workspace_root.path,
            *([self._workspace_root.path.parent] if self._workspace_root.path.name == ".yscb" else []),
        ):
            cand_cfg = chk_dir / "yscb.config.json"
            if cand_cfg.is_file() and not is_symlink_or_reparse_path(cand_cfg):
                has_explicit_or_std_cfg = True
                if disc_host is None:
                    try:
                        disc_host = HostPath(chk_dir)
                    except (OSError, ValueError, YscbError):
                        disc_host = None
                break
        allowed_mids: Optional[frozenset[ModuleId]] = None
        if disc_host is not None:
            extracted = extract_registered_module_ids_strict(disc_host, self._workspace_root)
            allowed_mids = extracted if extracted is not None else frozenset({CORE_MODULE_ID})
        elif has_explicit_or_std_cfg:
            allowed_mids = frozenset({CORE_MODULE_ID})
        manifests = (
            {mid: mf for mid, mf in raw_manifests.items() if mid in allowed_mids}
            if allowed_mids is not None
            else raw_manifests
        )
        tier1_pythons = _resolve_tier1_venv_pythons(self._workspace_root, manifests)
        out: list[ModuleDescriptor] = []
        for mod_id in sorted(manifests.keys(), key=lambda m: m.value):
            if mod_id == CORE_MODULE_ID or mod_id in self._excluded:
                continue
            mf = manifests[mod_id]
            mod_dir_cand = mods_root / mod_id.value
            if is_symlink_or_reparse_path(mod_dir_cand) or not mod_dir_cand.is_dir():
                continue
            mod_dir = HostPath(mod_dir_cand)
            declared = parse_indexed_route_specs(mod_dir.path / "tasks.index.json", mod_id)
            direct_deps = tuple(
                sorted(
                    (
                        dep
                        for dep in (*mf.dependencies.keys(), *mf.optional.keys())
                        if dep != CORE_MODULE_ID and dep != mod_id and dep in manifests
                    ),
                    key=lambda m: m.value,
                )
            )
            out.append(
                ModuleDescriptor(
                    module_id=mod_id,
                    module_dir=mod_dir,
                    entry_file=mf.entry,
                    venv_group=mf.venv_group,
                    venv_python=tier1_pythons.get(mod_id),
                    eager_warmup=mf.eager_warmup,
                    declared_tasks=declared,
                    direct_dependencies=direct_deps,
                )
            )
        return tuple(out)

    def list_modules(self) -> Sequence[ModuleDescriptor]:
        """入()->鎖掃快取->回Sequence"""
        with self._lock:
            if self._cached is None:
                self._cached = self._scan_disk_descriptors()
            return self._cached

    def get_module(self, module_id: ModuleId) -> Optional[ModuleDescriptor]:
        """入id->查快取->回描述子|None"""
        for desc in self.list_modules():
            if desc.module_id == module_id:
                return desc
        return None

    def reload(self) -> None:
        """入()->鎖清_cached->無"""
        with self._lock:
            self._cached = None
