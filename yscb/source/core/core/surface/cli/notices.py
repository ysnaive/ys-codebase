"""職責:CLI模組漂移快篩、未知指令補救提示與12小時節流更新通知;不管路由與內核派發。
信任:磁碟組態與快取檔均禁符號連結唯讀解析,異常一律fail-open不阻斷主指令。
並發:純無狀態提示與唯讀掃描函式,僅輸出至stderr絕不污染stdout。
"""

from __future__ import annotations

import os
import time
from typing import Final, Mapping, Optional

from core.execution.runtime import CORE_MODULE_ID, DEFAULT_CACHE_DIRNAME, MODULES_DIRNAME
from core.filesystem.fs import (
    IGNORED_FS_PREFIXES,
    is_atomic_staging_filename,
    is_symlink_or_reparse,
    read_json_dict,
    try_resolve_contained_subpath,
)
import core.foundation as _fnd
from core.foundation import (
    ErrorCode,
    ErrorDetail,
    HostPath,
    JsonValue,
    ModuleId,
    MutableJsonObject,
    SemVer4,
    YscbError,
)
import core.metadata.config as _cfg
from core.surface.cli.caller_mode import CliOutputStream
from core.surface.cli.render import safe_write_cli_stream
from core.surface.cli.security_policy import (
    TRUTHY_ENV_VALUES,
    deep_merge_plain_json_objects,
    lookup_env_case_insensitive,
    read_optional_core_layer_doc,
)

CLI_DEFAULT_PROVIDER_URL: Final[str] = "https://dl.ysnaive.com/yscb"
CLI_DEFAULT_SELF_UPDATE_URL: Final[str] = "https://dl.ysnaive.com/yscb/yscb.py"
_UPDATE_CHECK_THROTTLE_SEC: Final[float] = 12 * 3600.0
_CLI_HOST_LOCAL_ALLOWED_KEYS: Final[frozenset[str]] = frozenset({"yscb_root", "default_provider"})
_CLI_RESERVED_NON_MODULE_IDS: Final[frozenset[str]] = frozenset(
    {"locks", "wheels", "daemon", "logs", "project", "config.local", "storage.local"}
)


def _derive_self_update_url(host_dir: HostPath, host_cfg: _cfg.HostConfig) -> str:
    """入host_dir與HostConfig -> 依local.default_provider > installed.core.provider > base.default_provider推導伴隨yscb.py更新來源 -> 回URL或路徑字串。"""
    local_prov = ""
    local_cfg_hp = try_resolve_contained_subpath(host_dir, "yscb.config.local.json")
    if local_cfg_hp is not None and not is_symlink_or_reparse(str(local_cfg_hp)):
        local_doc = read_json_dict(local_cfg_hp)
        if local_doc is not None and type(local_doc.get("default_provider")) is str:
            local_prov = str(local_doc["default_provider"]).strip()
    core_rec = host_cfg.installed_modules.get(CORE_MODULE_ID)
    core_prov = core_rec.provider.strip() if core_rec is not None else ""
    base_prov = host_cfg.default_provider.strip()
    prov = local_prov or core_prov or base_prov
    if not prov:
        return CLI_DEFAULT_SELF_UPDATE_URL
    if prov.lower().startswith(("http://", "https://", "file://")):
        trimmed = prov.rstrip("/\\")
        return f"{trimmed}/yscb.py"
    return os.path.join(prov, "yscb.py")


def maybe_emit_update_notice(
    host_dir: HostPath,
    yscb_root: HostPath,
    env_map: Mapping[str, str],
    stderr_stream: CliOutputStream,
    *,
    suppress: bool,
) -> None:
    """入雙根、環境映射、stderr流與抑制旗標 -> 非抑制且工作區就緒時按12小時週期檢查更新並輸出提示至stderr -> 回None。"""
    if suppress or _fnd.is_test_sandbox_active(env_map):
        return
    if lookup_env_case_insensitive(env_map, "YSCB_OFFLINE").lower() in TRUTHY_ENV_VALUES:
        return
    if lookup_env_case_insensitive(env_map, "YSCB_NO_UPDATE_CHECK").lower() in TRUTHY_ENV_VALUES:
        return
    # Why: 12 小時內已檢查且無候選更新或宿主漂移時直接返回，避免每次熱 CLI 尾端載入 packaging.installer。
    state_hp = try_resolve_contained_subpath(yscb_root, DEFAULT_CACHE_DIRNAME, "core", "update_check.json")
    if state_hp is not None and not is_symlink_or_reparse(str(state_hp)):
        cached_upd = read_json_dict(state_hp)
        if cached_upd is not None:
            raw_last = cached_upd.get("last_checked_at")
            raw_drift = cached_upd.get("yscb_host_drift")
            raw_cands = cached_upd.get("candidates")
            if (
                type(raw_last) in (int, float)
                and float(raw_last) > 0.0
                and 0.0 <= (time.time() - float(raw_last)) < _UPDATE_CHECK_THROTTLE_SEC
                and raw_drift is False
                and isinstance(raw_cands, list)
                and not raw_cands
            ):
                return
    try:
        from core.packaging.installer import ProviderClient, UpdateChecker

        cfg_store = _cfg.ConfigStore(host_dir=host_dir, yscb_root=yscb_root)
        host_cfg = cfg_store.load_host_config()
        prov_url = host_cfg.default_provider.strip() or CLI_DEFAULT_PROVIDER_URL
        provider = ProviderClient(yscb_root=yscb_root, default_provider=prov_url, host_dir=host_dir)
        checker = UpdateChecker(
            host_dir=host_dir,
            yscb_root=yscb_root,
            config_store=cfg_store,
            provider=provider,
            self_update_url=_derive_self_update_url(host_dir, host_cfg),
        )
        report = checker.check_if_due(force=False, offline=False)
        if report.candidates:
            mods_str = ", ".join(
                f"{c.module_id.value} ({c.current_version} -> {c.latest_version})"
                for c in report.candidates
            )
            has_critical = any(c.max_urgency == _cfg.ReleaseUrgency.CRITICAL for c in report.candidates)
            if has_critical:
                notice_lines: list[str] = [
                    f"[CRITICAL UPDATE] {mods_str}. Run 'yscb update' to upgrade."
                ]
                for cand in report.candidates:
                    if not cand.summaries:
                        continue
                    shown_sums = cand.summaries[:2]
                    extra_s = f" (+{len(cand.summaries) - 2} more)" if len(cand.summaries) > 2 else ""
                    notice_lines.append(f"  - {cand.module_id.value}: {'; '.join(shown_sums)}{extra_s}")
                safe_write_cli_stream(stderr_stream, "\n".join(notice_lines) + "\n")
            else:
                safe_write_cli_stream(
                    stderr_stream,
                    f"[Update Available] {mods_str}. Run 'yscb update' to upgrade.\n",
                )
        if report.yscb_host_drift:
            safe_write_cli_stream(
                stderr_stream,
                "[Launcher Update] Newer yscb.py detected. Run 'yscb self-update' to sync.\n",
            )
    except (OSError, ValueError, YscbError):
        pass


def detect_module_drift_fast(
    yscb_root: HostPath,
    host_doc: Optional[Mapping[str, JsonValue]],
    hloc_doc: Optional[Mapping[str, JsonValue]],
    *,
    host_corrupt: bool,
) -> tuple[MutableJsonObject, ...]:
    """入 yscb_root 與預讀宿主雙層字典 -> 零 ConfigStore 載入執行與 ConfigStore.detect_installed_module_drift 等價之漂移比對 -> 回排序元組。"""
    if host_corrupt or not isinstance(host_doc, Mapping):
        return ()
    if hloc_doc is not None:
        if not isinstance(hloc_doc, Mapping) or any(k not in _CLI_HOST_LOCAL_ALLOWED_KEYS for k in hloc_doc):
            return ()
        eff_host: Mapping[str, JsonValue] = deep_merge_plain_json_objects(host_doc, hloc_doc)
    else:
        eff_host = host_doc
    for req_k in ("yscb_root", "default_provider"):
        rv = eff_host.get(req_k)
        if type(rv) is not str or not rv.strip():
            return ()
    raw_mods = eff_host.get("installed_modules")
    if not isinstance(raw_mods, Mapping):
        return ()
    expected_mods: dict[ModuleId, SemVer4] = {}
    for raw_mid, raw_rec in raw_mods.items():
        if type(raw_mid) is not str or raw_mid in _CLI_RESERVED_NON_MODULE_IDS or not isinstance(raw_rec, Mapping):
            return ()
        try:
            mid = ModuleId(raw_mid)
        except ValueError:
            return ()
        ver_s = raw_rec.get("version")
        inst_at = raw_rec.get("installed_at")
        prov_s = raw_rec.get("provider")
        if (
            type(ver_s) is not str
            or type(inst_at) is not str
            or not inst_at.strip()
            or type(prov_s) is not str
            or not prov_s.strip()
        ):
            return ()
        try:
            expected_mods[mid] = SemVer4.parse(ver_s)
        except ValueError:
            return ()

    disk_versions: dict[ModuleId, Optional[SemVer4]] = {}
    disk_has_manifest: set[ModuleId] = set()
    modules_dir = try_resolve_contained_subpath(yscb_root, MODULES_DIRNAME)
    if (
        modules_dir is not None
        and os.path.isdir(str(modules_dir))
        and not is_symlink_or_reparse(str(modules_dir))
    ):
        try:
            with os.scandir(str(modules_dir)) as it:
                entries = list(it)
        except OSError:
            entries = []
        for ent in entries:
            if (
                ent.name.startswith(".")
                or ent.name.startswith(IGNORED_FS_PREFIXES)
                or is_atomic_staging_filename(ent.name)
                or ent.name in _CLI_RESERVED_NON_MODULE_IDS
                or ent.is_symlink()
                or is_symlink_or_reparse(ent.path)
                or not ent.is_dir(follow_symlinks=False)
            ):
                continue
            try:
                mod_id = ModuleId(ent.name)
            except ValueError:
                continue
            mf_hp = try_resolve_contained_subpath(modules_dir, mod_id.value, "manifest.json")
            if mf_hp is None or not os.path.lexists(str(mf_hp)):
                continue
            disk_has_manifest.add(mod_id)
            parsed_ver: Optional[SemVer4] = None
            if not is_symlink_or_reparse(str(mf_hp)):
                mf_doc = read_json_dict(mf_hp)
                if mf_doc is not None and type(mf_doc.get("version")) is str:
                    try:
                        parsed_ver = SemVer4.parse(str(mf_doc["version"]))
                    except ValueError:
                        parsed_ver = None
            disk_versions[mod_id] = parsed_ver

    drifts: list[tuple[tuple[int, str], MutableJsonObject]] = []
    for mod_id, exp_ver in expected_mods.items():
        sort_key = (0 if mod_id == CORE_MODULE_ID else 1, mod_id.value)
        disk_ver = disk_versions.get(mod_id)
        if mod_id not in disk_has_manifest or disk_ver is None:
            drifts.append(
                (sort_key, {"module_id": mod_id.value, "kind": "missing", "expected_version": str(exp_ver), "disk_version": None})
            )
            continue
        ver_ok = (disk_ver.triple() == exp_ver.triple()) if exp_ver.is_build else (disk_ver == exp_ver)
        if not ver_ok:
            drifts.append(
                (sort_key, {"module_id": mod_id.value, "kind": "version_mismatch", "expected_version": str(exp_ver), "disk_version": str(disk_ver)})
            )
    for mod_id in disk_has_manifest:
        if mod_id not in expected_mods and mod_id != CORE_MODULE_ID:
            d_ver = disk_versions.get(mod_id)
            drifts.append(
                ((1, mod_id.value), {"module_id": mod_id.value, "kind": "untracked_on_disk", "expected_version": None, "disk_version": str(d_ver) if d_ver is not None else None})
            )
    drifts.sort(key=lambda pair: pair[0])
    return tuple(item for _k, item in drifts)


def enrich_unknown_command_remediation(
    err_det: ErrorDetail,
    argv_tup: tuple[str, ...],
    host_dir: HostPath,
    yscb_root: HostPath,
) -> ErrorDetail:
    """入未知指令錯誤與雙根路徑->按需比對installed_modules缺失模組並補齊remediation->回ErrorDetail"""
    if err_det.code != ErrorCode.TASK_NOT_FOUND:
        return err_det
    host_err, host_doc = read_optional_core_layer_doc(host_dir, "yscb.config.json")
    hloc_err, hloc_doc = read_optional_core_layer_doc(host_dir, "yscb.config.local.json")
    drift = detect_module_drift_fast(
        yscb_root,
        host_doc,
        hloc_doc,
        host_corrupt=bool(host_err or hloc_err),
    )
    missing = [item for item in drift if item.get("kind") == "missing" and type(item.get("module_id")) is str]
    if not missing:
        return err_det
    dd_idx = argv_tup.index("--") if "--" in argv_tup else len(argv_tup)
    first_cmd = next((tok for tok in argv_tup[:dd_idx] if tok and not tok.startswith("-")), None)
    matched = next((item for item in missing if item.get("module_id") == first_cmd), None)
    if matched is not None:
        mid = str(matched["module_id"])
        exp_v = str(matched.get("expected_version") or "")
        ver_note = f" ({exp_v})" if exp_v else ""
        remed = f"Module '{mid}' is declared in yscb.config.json{ver_note} but not materialized locally. Run 'python yscb.py restore' to sync."
    else:
        names = ", ".join(str(item["module_id"]) for item in missing[:4])
        extra = f" (+{len(missing) - 4} more)" if len(missing) > 4 else ""
        prefix = f"Missing module(s) declared in yscb.config.json: {names}{extra}. Run 'python yscb.py restore' to sync."
        remed = f"{prefix} {err_det.remediation}" if err_det.remediation else prefix
    return ErrorDetail(
        err_det.code,
        err_det.message,
        remediation=remed,
        source_task=err_det.source_task,
    )


def maybe_emit_module_drift_notice(
    host_dir: HostPath,
    yscb_root: HostPath,
    stderr_stream: CliOutputStream,
    *,
    suppress: bool,
    cfg_store: Optional[_cfg.ConfigStore] = None,
    host_doc: Optional[Mapping[str, JsonValue]] = None,
    hloc_doc: Optional[Mapping[str, JsonValue]] = None,
    host_corrupt: bool = False,
) -> None:
    """入雙根、stderr流、抑制旗標與可選ConfigStore或預讀宿主組態 -> 純本地唯讀檢查組態與磁碟模組漂移並輸出單行提示 -> 回None。"""
    if suppress:
        return
    try:
        if cfg_store is not None:
            drift = cfg_store.detect_installed_module_drift()
        elif host_doc is not None or host_corrupt:
            drift = detect_module_drift_fast(yscb_root, host_doc, hloc_doc, host_corrupt=host_corrupt)
        else:
            drift = _cfg.ConfigStore(host_dir=host_dir, yscb_root=yscb_root).detect_installed_module_drift()
        if not drift:
            return
        items: list[str] = []
        for item in drift[:4]:
            mid = str(item.get("module_id", ""))
            kind = str(item.get("kind", ""))
            if kind == "version_mismatch":
                items.append(f"{mid} ({item.get('disk_version')} != {item.get('expected_version')})")
            else:
                items.append(f"{mid} ({kind})")
        extra = f" (+{len(drift) - 4} more)" if len(drift) > 4 else ""
        safe_write_cli_stream(
            stderr_stream,
            f"[Workspace Drift] {', '.join(items)}{extra}. Run 'yscb restore' to sync.\n",
        )
    except (OSError, ValueError, YscbError):
        pass
