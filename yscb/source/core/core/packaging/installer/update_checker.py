"""職責邊界：負責定期檢查已安裝模組可用更新與宿主yscb.py腳本漂移，並快取檢查結果；不執行實際升級寫入。
信任等級：遠端索引、self_update_url回應與快取update_check.json皆視為不可信輸入，經無連結限額讀取與嚴格欄位驗證。
並發與I/O：離線或沙盒靜音時零I/O回傳空報告，未屆週期時做O_NOFOLLOW快取讀取；寫回快取採atomic_write_json原子替換，網路異常靜默降級不阻斷主流程。
"""

from __future__ import annotations

import ast
import hashlib
from http.client import HTTPException
import io
import os
import time
from typing import Final, Mapping, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
import urllib.request

from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    assert_no_symlink_raw_path,
    atomic_write_json,
    has_symlink_raw_path,
    read_json_dict,
    read_nofollow_regular_bytes,
    resolve_contained_subpath,
    try_resolve_contained_subpath,
)
from core.foundation.errors import YscbError
from core.foundation.primitives import (
    HostPath,
    JsonValue,
    ModuleId,
    MutableJsonObject,
    SemVer4,
    require_pure_bool,
    require_pure_str,
)
from core.foundation.proc import is_public_env_truthy, is_test_sandbox_active
from core.metadata.config import ConfigStore, ReleaseUrgency
from core.packaging.installer.models import (
    RemoteModuleIndex,
    UpdateCandidate,
    UpdateCheckReport,
    ins_utc_now_iso,
)
from core.packaging.installer.provider import (
    ProviderClient,
    ins_build_safe_http_opener,
    ins_is_provider_offline,
    ins_resolve_file_uri_to_host_path,
)
from core.packaging.installer.solver import ins_version_satisfies_constraint

_CORE_MODULE_ID: Final[ModuleId] = ModuleId("core")
_URGENCY_RANK: Final[tuple[tuple[ReleaseUrgency, int], ...]] = (
    (ReleaseUrgency.OPTIONAL, 1),
    (ReleaseUrgency.RECOMMENDED, 2),
    (ReleaseUrgency.CRITICAL, 3),
)
_MAX_SCRIPT_BYTES: Final[int] = 4 * 1024 * 1024


def _rank_for_urgency(urgency: ReleaseUrgency) -> int:
    """入ReleaseUrgency -> 依critical/recommended/optional映射優先序整數（無I/O） -> 回1..3排序權重。"""
    for urg_key, rank in _URGENCY_RANK:
        if urg_key == urgency:
            return rank
    return 2


def _normalize_lf_sha256(raw_bytes: bytes) -> str:
    # Why: 正規化跨平台換行符後再算雜湊，避免 Git autocrlf 造成宿主腳本假陽性漂移警告。
    """入raw_bytes -> 正規化CRLF/CR為LF後計算SHA-256十六進位摘要（無I/O） -> 回64碼hex字串。"""
    lf_bytes = raw_bytes.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return hashlib.sha256(lf_bytes).hexdigest()


def _extract_launcher_version_static(raw_bytes: bytes) -> Optional[SemVer4]:
    # Why: 透過純靜態 AST 解析頂層 __version__ 字串常數，嚴禁 import 宿主啟動器執行任意頂層代碼。
    """入腳本位元組 -> 經ast.parse讀取頂層__version__字串常數並轉為SemVer4 -> 回SemVer4或None。"""
    try:
        tree = ast.parse(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, SyntaxError, ValueError, RecursionError):
        return None
    raw_ver: Optional[str] = None
    for stmt in tree.body:
        if isinstance(stmt, ast.AnnAssign):
            if (
                isinstance(stmt.target, ast.Name)
                and stmt.target.id == "__version__"
                and isinstance(stmt.value, ast.Constant)
                and type(stmt.value.value) is str
            ):
                raw_ver = stmt.value.value
        elif isinstance(stmt, ast.Assign):
            if (
                any(isinstance(t, ast.Name) and t.id == "__version__" for t in stmt.targets)
                and isinstance(stmt.value, ast.Constant)
                and type(stmt.value.value) is str
            ):
                raw_ver = stmt.value.value
    if raw_ver is None:
        return None
    try:
        return SemVer4.parse(raw_ver)
    except ValueError:
        return None


def _decode_cached_candidates(raw_items: object) -> tuple[UpdateCandidate, ...]:
    """入快取JSON陣列 -> 逐筆驗證ModuleId、SemVer4與緊急度並略過損毀項（無I/O） -> 回UpdateCandidate元組。"""
    if not isinstance(raw_items, list):
        return ()
    decoded: list[UpdateCandidate] = []
    for item in raw_items:
        if not isinstance(item, Mapping):
            continue
        raw_mod = item.get("module_id")
        raw_cur = item.get("current_version")
        raw_lat = item.get("latest_version")
        raw_urg = item.get("max_urgency")
        raw_sums = item.get("summaries", [])
        if (
            type(raw_mod) is not str
            or type(raw_cur) is not str
            or type(raw_lat) is not str
            or type(raw_urg) is not str
            or not isinstance(raw_sums, list)
            or any(type(s) is not str for s in raw_sums)
        ):
            continue
        try:
            decoded.append(
                UpdateCandidate(
                    module_id=ModuleId(raw_mod),
                    current_version=SemVer4.parse(raw_cur),
                    latest_version=SemVer4.parse(raw_lat),
                    max_urgency=ReleaseUrgency(raw_urg),
                    summaries=tuple(raw_sums),
                )
            )
        except ValueError:
            continue
    return tuple(decoded)


def _encode_candidates_json(candidates: tuple[UpdateCandidate, ...]) -> list[JsonValue]:
    """入UpdateCandidate序列 -> 轉為可序列化純JSON字典串列（無I/O） -> 回list[JsonValue]。"""
    return [
        {
            "module_id": cand.module_id.value,
            "current_version": str(cand.current_version),
            "latest_version": str(cand.latest_version),
            "max_urgency": cand.max_urgency.value,
            "summaries": list(cand.summaries),
        }
        for cand in candidates
    ]


def _fetch_remote_or_local_yscb_bytes(
    host_dir: HostPath,
    self_update_url: str,
    timeout_sec: float,
) -> Optional[bytes]:
    """入host_dir、self_update_url與逾時 -> 經防SSRF HTTP或無連結本機路徑限額讀取腳本位元組 -> 回bytes或失敗回None。"""
    cleaned = self_update_url.strip()
    if not cleaned:
        return None
    lower = cleaned.lower()
    if lower.startswith(("http://", "https://")):
        chunks: list[bytes] = []
        total = 0
        try:
            parsed = urlparse(cleaned)
            _ = parsed.port
            if not parsed.hostname:
                return None
            req = urllib.request.Request(
                cleaned,
                headers={"User-Agent": "yscb-update-checker/2.0", "Connection": "close"},
            )
            opener = ins_build_safe_http_opener(cleaned, raise_security_error=False)
            eff_timeout = max(0.05, float(timeout_sec))
            with opener.open(req, timeout=eff_timeout) as resp:
                try:
                    cl_header = resp.headers.get("Content-Length") if resp.headers is not None else None
                    if isinstance(cl_header, str) and cl_header.strip().isdigit() and int(cl_header.strip()) > _MAX_SCRIPT_BYTES:
                        return None
                    stream_deadline = time.monotonic() + max(eff_timeout * 2.0, 4.0)
                    while True:
                        if time.monotonic() >= stream_deadline:
                            return None
                        chunk = resp.read1(65536) if isinstance(resp, io.BufferedIOBase) else resp.read(65536)
                        if not chunk:
                            break
                        if time.monotonic() >= stream_deadline:
                            return None
                        total += len(chunk)
                        if total > _MAX_SCRIPT_BYTES:
                            return None
                        chunks.append(chunk)
                finally:
                    resp.close()
            return b"".join(chunks)
        except URLError as exc:
            if isinstance(exc, HTTPError):
                try:
                    exc.close()
                except OSError:
                    pass
            return None
        except (HTTPException, TimeoutError, OSError, ValueError, YscbError):
            return None

    if lower.startswith("file://"):
        try:
            target_hp = ins_resolve_file_uri_to_host_path(cleaned)
        except YscbError:
            return None
    elif "://" in cleaned:
        return None
    else:
        if cleaned.startswith(("\\\\", "//")):
            return None
        try:
            raw_cand = cleaned if os.path.isabs(cleaned) else os.path.join(str(host_dir), cleaned)
            if has_symlink_raw_path(raw_cand):
                return None
            target_hp = host_dir.resolve_caller_relative(cleaned)
        except (ValueError, YscbError):
            return None

    try:
        return read_nofollow_regular_bytes(str(target_hp), max_bytes=_MAX_SCRIPT_BYTES)
    except OSError:
        return None


class UpdateChecker:
    """模組更新與宿主腳本漂移檢查器；綁無symlink雙根路徑、ConfigStore與ProviderClient。"""

    DEFAULT_INTERVAL_SEC: float = 12 * 3600.0
    DEFAULT_TIMEOUT_SEC: float = 2.0

    def __init__(
        self,
        *,
        host_dir: HostPath,
        yscb_root: HostPath,
        config_store: ConfigStore,
        provider: ProviderClient,
        self_update_url: str,
    ) -> None:
        """入host_dir、yscb_root、config_store與provider -> 驗無symlink路徑與元件型別並讀取自更新URL -> 回None或拋ValueError。"""
        if not isinstance(host_dir, HostPath):
            raise ValueError(f"UpdateChecker.host_dir must be HostPath, got {host_dir!r}")
        if not isinstance(yscb_root, HostPath):
            raise ValueError(f"UpdateChecker.yscb_root must be HostPath, got {yscb_root!r}")
        if not isinstance(config_store, ConfigStore):
            raise ValueError(f"UpdateChecker.config_store must be ConfigStore, got {config_store!r}")
        if not isinstance(provider, ProviderClient):
            raise ValueError(f"UpdateChecker.provider must be ProviderClient, got {provider!r}")
        require_pure_str(self_update_url, "UpdateChecker.self_update_url")
        assert_no_symlink_raw_path(str(host_dir))
        assert_no_symlink_raw_path(str(yscb_root))
        self._host_dir = host_dir
        self._yscb_root = yscb_root
        self._config_store = config_store
        self._provider = provider
        self._self_update_url = self_update_url.strip()
        self._state_path = resolve_contained_subpath(yscb_root, ".cache", "core", "update_check.json")

    def _write_state_doc(
        self,
        *,
        last_checked_at: float,
        checked_at_utc: str,
        candidates: tuple[UpdateCandidate, ...],
        yscb_host_drift: bool,
        local_launcher_sha256: str = "",
    ) -> None:
        """入檢查時間戳、候選元組與漂移旗標 -> 經atomic_write_json原子寫入狀態快取檔 -> 回None。"""
        payload: MutableJsonObject = {
            "last_checked_at": last_checked_at,
            "checked_at_utc": checked_at_utc,
            "yscb_host_drift": yscb_host_drift,
            "candidates": _encode_candidates_json(candidates),
        }
        if local_launcher_sha256:
            payload["local_launcher_sha256"] = local_launcher_sha256
        try:
            # Why: 以原子寫入更新檢查快取，防止並發 CLI 讀取到半寫入 JSON。
            atomic_write_json(self._state_path, payload)
        except (OSError, ValueError, YscbError):
            pass

    def _read_local_launcher_sha256(self) -> Optional[str]:
        """入self -> 無追蹤讀取本機yscb.py並計算LF-SHA256 -> 回hex或None。"""
        local_script_hp = try_resolve_contained_subpath(self._host_dir, "yscb.py")
        if local_script_hp is None:
            return None
        try:
            local_bytes = read_nofollow_regular_bytes(str(local_script_hp), max_bytes=_MAX_SCRIPT_BYTES)
        except OSError:
            return None
        if local_bytes is None:
            return None
        return _normalize_lf_sha256(local_bytes)

    @staticmethod
    def evaluate_module_candidate(
        module_id: ModuleId,
        current_version: SemVer4,
        index: RemoteModuleIndex,
        *,
        effective_core_version: Optional[SemVer4] = None,
    ) -> Optional[UpdateCandidate]:
        """入ModuleId、現版、遠端索引與選配有效core版號 -> 同Major鎖定並驗證core相容後彙整緊急度與摘要 -> 回UpdateCandidate或None。"""
        check_core = (
            module_id != _CORE_MODULE_ID
            and effective_core_version is not None
            and not effective_core_version.is_build
        )
        active_newer: list[SemVer4] = []
        for cand_v in index.versions:
            if cand_v.is_build or cand_v <= current_version or cand_v.major != current_version.major:
                continue
            rel_rec = index.releases.get(str(cand_v))
            if rel_rec is not None and (rel_rec.status != "active" or rel_rec.yanked):
                continue
            if check_core and effective_core_version is not None and rel_rec is not None:
                core_constraint = rel_rec.dependencies.get(_CORE_MODULE_ID)
                if core_constraint is not None and not ins_version_satisfies_constraint(
                    effective_core_version,
                    core_constraint,
                ):
                    continue
            if cand_v not in active_newer:
                active_newer.append(cand_v)
        for rel_rec in index.releases.values():
            cand_v = rel_rec.version
            if (
                cand_v.is_build
                or cand_v <= current_version
                or cand_v.major != current_version.major
                or rel_rec.status != "active"
                or rel_rec.yanked
                or cand_v in active_newer
            ):
                continue
            if check_core and effective_core_version is not None:
                core_constraint = rel_rec.dependencies.get(_CORE_MODULE_ID)
                if core_constraint is not None and not ins_version_satisfies_constraint(
                    effective_core_version,
                    core_constraint,
                ):
                    continue
            active_newer.append(cand_v)

        if not active_newer:
            return None
        latest_ver = max(active_newer)

        intermediate_vers: set[SemVer4] = set()
        for v in index.versions:
            if not v.is_build and current_version < v <= latest_ver:
                rec = index.releases.get(str(v))
                if rec is None or not rec.yanked:
                    intermediate_vers.add(v)
        for rec in index.releases.values():
            if not rec.version.is_build and not rec.yanked and current_version < rec.version <= latest_ver:
                intermediate_vers.add(rec.version)

        max_urg = ReleaseUrgency.OPTIONAL
        has_any_rec = False
        collected_summaries: list[str] = []
        for step_ver in sorted(intermediate_vers):
            rec = index.releases.get(str(step_ver))
            if rec is None:
                continue
            has_any_rec = True
            if _rank_for_urgency(rec.urgency) > _rank_for_urgency(max_urg):
                max_urg = rec.urgency
            clean_sum = rec.summary.strip()
            if clean_sum and clean_sum not in collected_summaries:
                collected_summaries.append(clean_sum)

        if not has_any_rec:
            max_urg = ReleaseUrgency.RECOMMENDED

        return UpdateCandidate(
            module_id=module_id,
            current_version=current_version,
            latest_version=latest_ver,
            max_urgency=max_urg,
            summaries=tuple(collected_summaries),
        )

    def _detect_host_script_drift(self) -> bool:
        """入self -> 優先以靜態解析__version__方向比對本機與遠端yscb.py，任一方缺版號時回退LF-SHA256比對 -> 回bool。"""
        if not self._self_update_url or ins_is_provider_offline(self._provider):
            return False
        local_script_hp = try_resolve_contained_subpath(self._host_dir, "yscb.py")
        if local_script_hp is None:
            return False
        try:
            local_bytes = read_nofollow_regular_bytes(str(local_script_hp), max_bytes=_MAX_SCRIPT_BYTES)
        except OSError:
            return False
        if local_bytes is None:
            return False
        remote_bytes = _fetch_remote_or_local_yscb_bytes(
            self._host_dir,
            self._self_update_url,
            self.DEFAULT_TIMEOUT_SEC,
        )
        if remote_bytes is None:
            return False
        local_ver = _extract_launcher_version_static(local_bytes)
        remote_ver = _extract_launcher_version_static(remote_bytes)
        if local_ver is not None and remote_ver is not None:
            return remote_ver > local_ver
        return _normalize_lf_sha256(local_bytes) != _normalize_lf_sha256(remote_bytes)

    def check_if_due(self, *, force: bool = False, offline: bool = False) -> UpdateCheckReport:
        """入force與offline純bool -> 離線或沙盒靜音無I/O回空報告，未到期讀快取，到期則拉索引驗漂移並更新快取 -> 回UpdateCheckReport或拋ValueError。"""
        require_pure_bool(force, "force")
        require_pure_bool(offline, "offline")
        if (
            offline
            or ins_is_provider_offline(self._provider)
            or is_public_env_truthy("YSCB_OFFLINE")
            or is_public_env_truthy("YSCB_NO_UPDATE_CHECK")
            or is_test_sandbox_active()
        ):
            return UpdateCheckReport()

        now_epoch = time.time()
        cached_doc = read_json_dict(self._state_path, max_bytes=MAX_JSON_FILE_BYTES)
        prev_epoch = 0.0
        prev_utc = ""
        prev_drift = False
        prev_launcher_sha = ""
        prev_cands: tuple[UpdateCandidate, ...] = ()
        if cached_doc is not None:
            raw_last = cached_doc.get("last_checked_at")
            if type(raw_last) in (int, float) and float(raw_last) > 0.0:
                prev_epoch = float(raw_last)
            raw_utc = cached_doc.get("checked_at_utc")
            if type(raw_utc) is str:
                prev_utc = raw_utc
            raw_drift = cached_doc.get("yscb_host_drift")
            if type(raw_drift) is bool:
                prev_drift = raw_drift
            raw_sha = cached_doc.get("local_launcher_sha256")
            if type(raw_sha) is str:
                prev_launcher_sha = raw_sha
            prev_cands = _decode_cached_candidates(cached_doc.get("candidates"))

        if not force and prev_epoch > 0.0 and 0.0 <= (now_epoch - prev_epoch) < self.DEFAULT_INTERVAL_SEC:
            eff_cands = prev_cands
            eff_drift = prev_drift
            eff_sha = prev_launcher_sha
            cache_dirty = False
            if eff_cands:
                try:
                    cur_host_cfg = self._config_store.load_host_config()
                except (OSError, ValueError, YscbError):
                    cur_host_cfg = None
                if cur_host_cfg is not None:
                    pruned: list[UpdateCandidate] = []
                    for cand in eff_cands:
                        inst = cur_host_cfg.installed_modules.get(cand.module_id)
                        if (
                            inst is not None
                            and not inst.version.is_build
                            and inst.version.major == cand.latest_version.major
                            and inst.version < cand.latest_version
                        ):
                            pruned.append(cand)
                    if len(pruned) != len(eff_cands):
                        eff_cands = tuple(pruned)
                        cache_dirty = True
            if eff_drift and prev_launcher_sha:
                cur_launcher_sha = self._read_local_launcher_sha256()
                if cur_launcher_sha is None or cur_launcher_sha != prev_launcher_sha:
                    eff_drift = False
                    eff_sha = cur_launcher_sha or ""
                    cache_dirty = True
            eff_utc = prev_utc or ins_utc_now_iso(prev_epoch)
            if cache_dirty:
                self._write_state_doc(
                    last_checked_at=prev_epoch,
                    checked_at_utc=eff_utc,
                    candidates=eff_cands,
                    yscb_host_drift=eff_drift,
                    local_launcher_sha256=eff_sha,
                )
            return UpdateCheckReport(
                candidates=eff_cands,
                yscb_host_drift=eff_drift,
                checked_at_utc=eff_utc,
                throttled=True,
            )

        now_utc = ins_utc_now_iso(now_epoch)
        self._write_state_doc(
            last_checked_at=now_epoch,
            checked_at_utc=now_utc,
            candidates=prev_cands,
            yscb_host_drift=prev_drift,
            local_launcher_sha256=prev_launcher_sha,
        )

        try:
            host_cfg = self._config_store.load_host_config()
        except (OSError, ValueError, YscbError):
            return UpdateCheckReport(checked_at_utc=now_utc, throttled=False)

        found_candidates: list[UpdateCandidate] = []
        core_inst = host_cfg.installed_modules.get(_CORE_MODULE_ID)
        effective_core: Optional[SemVer4] = (
            core_inst.version if (core_inst is not None and not core_inst.version.is_build) else None
        )
        ordered_mods = sorted(
            host_cfg.installed_modules.keys(),
            key=lambda m: (0 if m.value == "core" else 1, m.value),
        )
        for mod_id in ordered_mods:
            inst_rec = host_cfg.installed_modules[mod_id]
            if inst_rec.version.is_build:
                continue
            mod_prov = inst_rec.provider.strip() if inst_rec.provider.strip() else host_cfg.default_provider
            try:
                idx = self._provider.fetch_index(mod_id, provider=mod_prov if mod_prov else None, timeout_sec=self.DEFAULT_TIMEOUT_SEC)
            except (YscbError, OSError, ValueError):
                continue
            if mod_id == _CORE_MODULE_ID:
                cand = self.evaluate_module_candidate(mod_id, inst_rec.version, idx)
                if cand is not None:
                    found_candidates.append(cand)
                    if effective_core is None or cand.latest_version > effective_core:
                        effective_core = cand.latest_version
            else:
                cand = self.evaluate_module_candidate(
                    mod_id,
                    inst_rec.version,
                    idx,
                    effective_core_version=effective_core,
                )
                if cand is not None:
                    found_candidates.append(cand)

        host_drift = self._detect_host_script_drift()
        local_launcher_sha = (self._read_local_launcher_sha256() or "") if host_drift else ""
        final_cands = tuple(found_candidates)
        self._write_state_doc(
            last_checked_at=now_epoch,
            checked_at_utc=now_utc,
            candidates=final_cands,
            yscb_host_drift=host_drift,
            local_launcher_sha256=local_launcher_sha,
        )
        return UpdateCheckReport(
            candidates=final_cands,
            yscb_host_drift=host_drift,
            checked_at_utc=now_utc,
            throttled=False,
        )
