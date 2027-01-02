"""職責:定義離線安裝器凍結 DTO 與 index.json / manifest.json 序列化編解碼器。
信任:JSON 索引與清單屬外部不可信輸入，嚴驗白名單與純型別；Zip 安全檢驗歸屬 zip_guard.py。
不變量:所有 DTO 皆為 frozen 唯讀值物件且零可變全域狀態。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import datetime
from enum import Enum
import os
import re
import time
from types import MappingProxyType
from typing import Final, Mapping, Optional, TypeVar

from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    read_nofollow_regular_bytes,
)
from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary
from core.foundation.json_strict import JsonObject, MutableJsonObject, strict_parse_json_object
from core.foundation.primitives import (
    HostPath,
    ModuleId,
    SemVer4,
    VersionConstraint,
    require_pure_bool,
    require_pure_str,
    require_typed_tuple,
)
from core.metadata.config import (
    CORE_MODULE_ID,
    ModuleManifest,
    ReleaseUrgency,
    parse_manifest_dict,
    parse_raw_dependencies_dict,
)
from core.packaging.env import EnvSpec

INS_RESERVED_NON_MODULE_IDS: Final[frozenset[str]] = frozenset(
    {"locks", "wheels", "daemon", "logs", "project", "config.local", "storage.local"}
)
INS_NON_FALLBACK_ERROR_CODES: Final[frozenset[ErrorCode]] = frozenset(
    {
        ErrorCode.PACKAGE_INTEGRITY_ERROR,
        ErrorCode.SECURITY_GATED,
        ErrorCode.CONFIG_INVALID,
        ErrorCode.TASK_CANCELLED,
        ErrorCode.TASK_PREEMPTED,
    }
)
_UNSET_DEPS_SENTINEL: Final[Mapping[ModuleId, VersionConstraint]] = MappingProxyType({})
INS_SHA256_HEX_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$")


def ins_core_first_key(mod_id: ModuleId) -> tuple[int, str]:
    """入 ModuleId -> 將 core 置優先序 0、其餘置 1 配字典序（無 I/O） -> 回決定性排序鍵。"""
    return (0 if mod_id == CORE_MODULE_ID else 1, mod_id.value)


def ins_collect_index_versions(
    index: RemoteModuleIndex,
    *,
    active_only: bool = False,
    allow_yanked: bool = False,
) -> list[SemVer4]:
    """入遠端索引與篩選條件 -> 合併去重 index.versions 與 index.releases 非 build 發行版 -> 回 SemVer4 清單。"""
    seen: set[SemVer4] = set()
    out: list[SemVer4] = []
    for cand_v in index.versions:
        if cand_v.is_build or cand_v in seen:
            continue
        rel_rec = index.releases.get(str(cand_v))
        if rel_rec is not None:
            if active_only and rel_rec.status != "active":
                continue
            if rel_rec.yanked and not allow_yanked:
                continue
        seen.add(cand_v)
        out.append(cand_v)
    for rel_rec in index.releases.values():
        cand_v = rel_rec.version
        if cand_v.is_build or cand_v in seen:
            continue
        if active_only and rel_rec.status != "active":
            continue
        if rel_rec.yanked and not allow_yanked:
            continue
        seen.add(cand_v)
        out.append(cand_v)
    return out


def _unset_deps_factory() -> Mapping[ModuleId, VersionConstraint]:
    """入無->回空哨兵->區分未覆寫"""
    return _UNSET_DEPS_SENTINEL


class PurgeLevel(Enum):
    """清理等級列舉(NONE/CLEAN/PURGE)"""

    NONE = "none"
    CLEAN = "clean"
    PURGE = "purge"


_TMapVal = TypeVar("_TMapVal")


def _freeze_typed_module_map(
    raw: Mapping[ModuleId, _TMapVal],
    val_type: type[_TMapVal],
    *,
    label: str,
) -> Mapping[ModuleId, _TMapVal]:
    """入映射與目標值型別 -> 驗ModuleId鍵與指定值型別並封裝MappingProxyType（無I/O） -> 回唯讀映射或拋ValueError。"""
    if not isinstance(raw, Mapping):
        raise ValueError(f"{label} must be a Mapping[ModuleId, {val_type.__name__}], got {raw!r}")
    out: dict[ModuleId, _TMapVal] = {}
    for mod_id, val in raw.items():
        if not isinstance(mod_id, ModuleId):
            raise ValueError(f"{label} key must be ModuleId, got {mod_id!r}")
        if not isinstance(val, val_type):
            raise ValueError(f"{label}[{mod_id}] must be {val_type.__name__}, got {val!r}")
        out[mod_id] = val
    return MappingProxyType(out)


def _freeze_onboarding_map(
    raw: Mapping[ModuleId, tuple[str, ...]],
    *,
    label: str,
) -> Mapping[ModuleId, tuple[str, ...]]:
    """入map->驗id對str組->回唯讀表"""
    if not isinstance(raw, Mapping):
        raise ValueError(f"{label} must be a Mapping[ModuleId, tuple[str, ...]], got {raw!r}")
    out: dict[ModuleId, tuple[str, ...]] = {}
    for mod_id, hints in raw.items():
        if not isinstance(mod_id, ModuleId):
            raise ValueError(f"{label} key must be ModuleId, got {mod_id!r}")
        out[mod_id] = require_typed_tuple(hints, str, f"{label}[{mod_id}]")
    return MappingProxyType(out)


@dataclass(frozen=True, slots=True)
class IndexReleaseRecord:
    """發行DTO;正規化hex凍結deps"""

    version: SemVer4
    sha256: str
    status: str = "active"
    dependencies: Mapping[ModuleId, VersionConstraint] = field(default_factory=_unset_deps_factory)
    urgency: ReleaseUrgency = ReleaseUrgency.RECOMMENDED
    summary: str = ""
    yanked: bool = False

    def __post_init__(self) -> None:
        """入self->驗ver/hex凍結->拋錯"""
        if not isinstance(self.version, SemVer4):
            raise ValueError(f"IndexReleaseRecord.version must be SemVer4, got {self.version!r}")
        require_pure_str(self.sha256, "IndexReleaseRecord.sha256")
        clean_sha = self.sha256.strip().lower()
        if clean_sha and INS_SHA256_HEX_RE.fullmatch(clean_sha) is None:
            raise ValueError(f"IndexReleaseRecord.sha256 must be empty or 64-char hex, got {self.sha256!r}")
        object.__setattr__(self, "sha256", clean_sha)
        require_pure_str(self.status, "IndexReleaseRecord.status", non_empty=True)
        if self.status not in ("active", "pruned"):
            raise ValueError(f"IndexReleaseRecord.status must be 'active' or 'pruned', got {self.status!r}")
        if self.dependencies is not _UNSET_DEPS_SENTINEL:
            object.__setattr__(
                self,
                "dependencies",
                _freeze_typed_module_map(self.dependencies, VersionConstraint, label="IndexReleaseRecord.dependencies"),
            )
        if not isinstance(self.urgency, ReleaseUrgency):
            raise ValueError(f"IndexReleaseRecord.urgency must be ReleaseUrgency, got {self.urgency!r}")
        require_pure_str(self.summary, "IndexReleaseRecord.summary")
        require_pure_bool(self.yanked, "IndexReleaseRecord.yanked")


def ins_has_dependencies_override(rec: Optional[IndexReleaseRecord]) -> bool:
    """入rec->驗非哨兵->回bool"""
    return rec is not None and rec.dependencies is not _UNSET_DEPS_SENTINEL


@dataclass(frozen=True, slots=True)
class RemoteModuleIndex:
    """遠端idx DTO;凍結版號與發行表"""

    module_id: ModuleId
    versions: tuple[SemVer4, ...]
    releases: Mapping[str, IndexReleaseRecord]

    def __post_init__(self) -> None:
        """入self->驗鍵值防重->拋錯"""
        if not isinstance(self.module_id, ModuleId):
            raise ValueError(f"RemoteModuleIndex.module_id must be ModuleId, got {self.module_id!r}")
        object.__setattr__(
            self,
            "versions",
            require_typed_tuple(self.versions, SemVer4, "RemoteModuleIndex.versions"),
        )
        if not isinstance(self.releases, Mapping):
            raise ValueError("RemoteModuleIndex.releases must be a Mapping[str, IndexReleaseRecord].")
        frozen_rel: dict[str, IndexReleaseRecord] = {}
        for ver_key, rec in self.releases.items():
            require_pure_str(ver_key, "RemoteModuleIndex.releases key", non_empty=True)
            if not isinstance(rec, IndexReleaseRecord):
                raise ValueError(
                    f"RemoteModuleIndex.releases[{ver_key!r}] must be IndexReleaseRecord, got {rec!r}"
                )
            parsed_key = SemVer4.parse(ver_key)
            if parsed_key != rec.version:
                raise ValueError(
                    f"RemoteModuleIndex.releases key {ver_key!r} mismatches record version {rec.version!r}"
                )
            canon_key = str(rec.version)
            if canon_key in frozen_rel:
                raise ValueError(
                    f"Duplicate canonical SemVer4 release key {canon_key!r} in RemoteModuleIndex.releases"
                )
            frozen_rel[canon_key] = rec
        object.__setattr__(self, "releases", MappingProxyType(frozen_rel))


@dataclass(frozen=True, slots=True)
class PackageRequest:
    """請求DTO;凍結id/spec/來源"""

    module_id: ModuleId
    version_spec: Optional[str] = None
    is_build: bool = False
    provider_override: Optional[str] = None

    def __post_init__(self) -> None:
        """入self->驗id/bool/str->拋錯"""
        if not isinstance(self.module_id, ModuleId):
            raise ValueError(f"PackageRequest.module_id must be ModuleId, got {self.module_id!r}")
        if self.version_spec is not None:
            require_pure_str(self.version_spec, "PackageRequest.version_spec")
        require_pure_bool(self.is_build, "PackageRequest.is_build")
        if self.provider_override is not None:
            require_pure_str(self.provider_override, "PackageRequest.provider_override")


@dataclass(frozen=True, slots=True)
class UpgradeTransition:
    """升降級DTO;供上層派發遷移"""

    module_id: ModuleId
    old_version: Optional[SemVer4]
    new_version: SemVer4
    is_upgrade: bool

    def __post_init__(self) -> None:
        """入self->驗id/ver/bool->拋錯"""
        if not isinstance(self.module_id, ModuleId):
            raise ValueError(f"UpgradeTransition.module_id must be ModuleId, got {self.module_id!r}")
        if self.old_version is not None and not isinstance(self.old_version, SemVer4):
            raise ValueError(
                f"UpgradeTransition.old_version must be SemVer4 or None, got {self.old_version!r}"
            )
        if not isinstance(self.new_version, SemVer4):
            raise ValueError(f"UpgradeTransition.new_version must be SemVer4, got {self.new_version!r}")
        require_pure_bool(self.is_upgrade, "UpgradeTransition.is_upgrade")


@dataclass(frozen=True, slots=True)
class DeploymentReport:
    """部署報告DTO;全欄位凍結唯讀"""

    installed: Mapping[ModuleId, SemVer4]
    removed: tuple[ModuleId, ...]
    transitions: tuple[UpgradeTransition, ...]
    env_specs: Mapping[ModuleId, EnvSpec]
    snapshot_id: Optional[str] = None
    reconciled_dependencies: tuple[ModuleId, ...] = ()
    onboarding_hints: Mapping[ModuleId, tuple[str, ...]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """入self->凍結map與tuple->拋錯"""
        object.__setattr__(
            self,
            "installed",
            _freeze_typed_module_map(self.installed, SemVer4, label="DeploymentReport.installed"),
        )
        object.__setattr__(
            self,
            "removed",
            require_typed_tuple(self.removed, ModuleId, "DeploymentReport.removed"),
        )
        object.__setattr__(
            self,
            "transitions",
            require_typed_tuple(self.transitions, UpgradeTransition, "DeploymentReport.transitions"),
        )
        object.__setattr__(
            self,
            "env_specs",
            _freeze_typed_module_map(self.env_specs, EnvSpec, label="DeploymentReport.env_specs"),
        )
        if self.snapshot_id is not None:
            require_pure_str(self.snapshot_id, "DeploymentReport.snapshot_id", non_empty=True)
        object.__setattr__(
            self,
            "reconciled_dependencies",
            require_typed_tuple(
                self.reconciled_dependencies,
                ModuleId,
                "DeploymentReport.reconciled_dependencies",
            ),
        )
        object.__setattr__(
            self,
            "onboarding_hints",
            _freeze_onboarding_map(self.onboarding_hints, label="DeploymentReport.onboarding_hints"),
        )


@dataclass(frozen=True, slots=True)
class UpdateCandidate:
    """更新DTO;凍結ver/緊急度/摘要"""

    module_id: ModuleId
    current_version: SemVer4
    latest_version: SemVer4
    max_urgency: ReleaseUrgency
    summaries: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """入self->驗ver與緊急度->拋錯"""
        if not isinstance(self.module_id, ModuleId):
            raise ValueError(f"UpdateCandidate.module_id must be ModuleId, got {self.module_id!r}")
        if not isinstance(self.current_version, SemVer4):
            raise ValueError(f"UpdateCandidate.current_version must be SemVer4, got {self.current_version!r}")
        if not isinstance(self.latest_version, SemVer4):
            raise ValueError(f"UpdateCandidate.latest_version must be SemVer4, got {self.latest_version!r}")
        if not isinstance(self.max_urgency, ReleaseUrgency):
            raise ValueError(
                f"UpdateCandidate.max_urgency must be ReleaseUrgency, got {self.max_urgency!r}"
            )
        object.__setattr__(
            self,
            "summaries",
            require_typed_tuple(self.summaries, str, "UpdateCandidate.summaries"),
        )


@dataclass(frozen=True, slots=True)
class UpdateCheckReport:
    """檢查報告DTO;凍結候選/漂移"""

    candidates: tuple[UpdateCandidate, ...] = ()
    yscb_host_drift: bool = False
    checked_at_utc: str = ""
    throttled: bool = False

    def __post_init__(self) -> None:
        """入self->驗候選與旗標->拋錯"""
        object.__setattr__(
            self,
            "candidates",
            require_typed_tuple(self.candidates, UpdateCandidate, "UpdateCheckReport.candidates"),
        )
        require_pure_bool(self.yscb_host_drift, "UpdateCheckReport.yscb_host_drift")
        require_pure_str(self.checked_at_utc, "UpdateCheckReport.checked_at_utc")
        require_pure_bool(self.throttled, "UpdateCheckReport.throttled")


def ins_utc_now_iso(epoch_sec: Optional[float] = None) -> str:
    """入ts->轉UTC->回ISO字串"""
    ts = time.time() if epoch_sec is None else epoch_sec
    return datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ins_is_build_spec(version_spec: Optional[str]) -> bool:
    """入spec->判build->回bool"""
    if version_spec is None:
        return False
    cleaned = version_spec.strip()
    if not cleaned:
        return False
    if cleaned in ("build", "@build", "==build", "=build") or cleaned.endswith(".build"):
        return True
    try:
        return SemVer4.parse(cleaned.lstrip("=")).is_build
    except ValueError:
        return False


def ins_is_build_request(req: PackageRequest) -> bool:
    """入req->驗build->回bool"""
    return req.is_build or ins_is_build_spec(req.version_spec)


def ins_assert_not_reserved_module_id(
    mod_id: ModuleId,
    *,
    code: ErrorCode = ErrorCode.CONFIG_INVALID,
    label: str = "module_id",
) -> None:
    """入id->拒保留名->拋錯"""
    if mod_id.value in INS_RESERVED_NON_MODULE_IDS:
        raise YscbError(
            code,
            f"{label} cannot use reserved system identifier {mod_id.value!r}.",
        )


def _parse_release_urgency(raw_urgency: object, raw_type: object, *, context_label: str) -> ReleaseUrgency:
    """入欄位->轉緊急度->拋錯"""
    if raw_urgency is not None and type(raw_urgency) is not str:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Invalid urgency field in {context_label}: expected string.",
        )
    if raw_type is not None and type(raw_type) is not str:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Invalid release type field in {context_label}: expected string.",
        )
    urg_str = (raw_urgency or "").strip().lower() if isinstance(raw_urgency, str) else ""
    type_str = (raw_type or "").strip().lower() if isinstance(raw_type, str) else ""
    if urg_str == "critical" or type_str == "hotfix":
        return ReleaseUrgency.CRITICAL
    if urg_str == "optional":
        return ReleaseUrgency.OPTIONAL
    if urg_str in ("", "recommended"):
        return ReleaseUrgency.RECOMMENDED
    raise YscbError(
        ErrorCode.PACKAGE_INTEGRITY_ERROR,
        f"Unsupported release urgency {raw_urgency!r} in {context_label}.",
    )


def ins_parse_remote_index(raw_doc: JsonObject, expected_module_id: ModuleId) -> RemoteModuleIndex:
    """入dict/id->嚴驗欄位->回idx"""
    ins_assert_not_reserved_module_id(
        expected_module_id,
        code=ErrorCode.PACKAGE_INTEGRITY_ERROR,
        label="index.json module_id",
    )
    if not isinstance(raw_doc, Mapping):
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Invalid index.json for '{expected_module_id}': expected JSON object.",
        )
    for id_field in ("module_id", "name"):
        if id_field in raw_doc:
            raw_id = raw_doc[id_field]
            if type(raw_id) is not str:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Invalid {id_field} in index.json for '{expected_module_id}'.",
                )
            try:
                parsed_id = ModuleId(raw_id)
            except ValueError as exc:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Malformed {id_field} in index.json for '{expected_module_id}': {exc}",
                ) from exc
            if parsed_id != expected_module_id:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Index module mismatch: expected '{expected_module_id}', got '{parsed_id}'.",
                )

    raw_versions = raw_doc.get("versions", ())
    if not isinstance(raw_versions, (list, tuple)):
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Invalid 'versions' list in index.json for '{expected_module_id}'.",
        )
    parsed_versions: list[SemVer4] = []
    for item in raw_versions:
        if type(item) is not str:
            raise YscbError(
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
                f"Non-string version entry in index.json for '{expected_module_id}'.",
            )
        try:
            parsed_versions.append(SemVer4.parse(item))
        except ValueError as exc:
            raise YscbError(
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
                f"Invalid SemVer4 '{item}' in index.json for '{expected_module_id}': {exc}",
            ) from exc

    raw_releases = raw_doc.get("releases", {})
    if not isinstance(raw_releases, Mapping):
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Invalid 'releases' map in index.json for '{expected_module_id}'.",
        )
    releases_map: dict[str, IndexReleaseRecord] = {}
    for ver_key, entry in raw_releases.items():
        if type(ver_key) is not str or not isinstance(entry, Mapping):
            raise YscbError(
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
                f"Invalid release record for '{expected_module_id}' at key {ver_key!r}.",
            )
        label = f"index.json[{expected_module_id}@{ver_key}]"
        try:
            rec_ver = SemVer4.parse(ver_key)
        except ValueError as exc:
            raise YscbError(
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
                f"Invalid release version key {ver_key!r} in {label}: {exc}",
            ) from exc
        if "version" in entry and entry["version"] is not None:
            raw_inner_ver = entry["version"]
            if type(raw_inner_ver) is not str:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Invalid inner version field in {label}: expected string.",
                )
            try:
                inner_ver = SemVer4.parse(raw_inner_ver)
            except ValueError as exc:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Invalid inner version {raw_inner_ver!r} in {label}: {exc}",
                ) from exc
            if inner_ver != rec_ver:
                raise YscbError(
                    ErrorCode.PACKAGE_INTEGRITY_ERROR,
                    f"Release key {ver_key!r} mismatches inner version {raw_inner_ver!r} in {label}.",
                )
        canon_key = str(rec_ver)
        if canon_key in releases_map:
            raise YscbError(
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
                f"Duplicate canonical release version {canon_key!r} in index.json for '{expected_module_id}'.",
            )
        raw_sha = entry.get("sha256", "")
        if type(raw_sha) is not str:
            raise YscbError(ErrorCode.PACKAGE_INTEGRITY_ERROR, f"Invalid sha256 in {label}.")
        clean_sha = raw_sha.strip().lower()
        if clean_sha and INS_SHA256_HEX_RE.fullmatch(clean_sha) is None:
            raise YscbError(
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
                f"Malformed sha256 digest {raw_sha!r} in {label}.",
            )
        raw_status = entry.get("status", "active")
        if type(raw_status) is not str or raw_status not in ("active", "pruned"):
            raise YscbError(
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
                f"Invalid release status {raw_status!r} in {label}.",
            )
        deps_arg: Mapping[ModuleId, VersionConstraint] = (
            parse_raw_dependencies_dict(entry["dependencies"], label=label, error_code=ErrorCode.PACKAGE_INTEGRITY_ERROR)
            if "dependencies" in entry
            else _UNSET_DEPS_SENTINEL
        )
        urgency = _parse_release_urgency(
            entry.get("urgency"),
            entry.get("type"),
            context_label=label,
        )
        raw_summary = entry.get("summary", "")
        if type(raw_summary) is not str:
            raise YscbError(ErrorCode.PACKAGE_INTEGRITY_ERROR, f"Invalid summary in {label}.")
        raw_yanked = entry.get("yanked", False)
        if type(raw_yanked) is not bool:
            raise YscbError(ErrorCode.PACKAGE_INTEGRITY_ERROR, f"Invalid yanked flag in {label}.")
        releases_map[canon_key] = IndexReleaseRecord(
            version=rec_ver,
            sha256=clean_sha,
            status=raw_status,
            dependencies=deps_arg,
            urgency=urgency,
            summary=raw_summary,
            yanked=raw_yanked,
        )

    return RemoteModuleIndex(
        module_id=expected_module_id,
        versions=tuple(parsed_versions),
        releases=releases_map,
    )


def ins_encode_remote_index(index: RemoteModuleIndex) -> MutableJsonObject:
    """入idx->序列化保覆寫->回dict"""
    releases_out: MutableJsonObject = {}
    for ver_key, rec in index.releases.items():
        rel_entry: MutableJsonObject = {
            "sha256": rec.sha256,
            "status": rec.status,
            "urgency": rec.urgency.value,
            "summary": rec.summary,
            "yanked": rec.yanked,
        }
        if ins_has_dependencies_override(rec):
            rel_entry["dependencies"] = {
                mod_id.value: constraint.raw for mod_id, constraint in rec.dependencies.items()
            }
        # Why: 保未覆寫哨兵與空依賴差異
        releases_out[ver_key] = rel_entry
    return {
        "module_id": index.module_id.value,
        "versions": [str(ver) for ver in index.versions],
        "releases": releases_out,
    }


def ins_parse_manifest_dict(
    raw_doc: JsonObject,
    *,
    expected_module_id: Optional[ModuleId] = None,
) -> ModuleManifest:
    """入dict->解mf轉錯碼->回mf"""
    label = f"manifest.json({expected_module_id})" if expected_module_id is not None else "manifest.json"
    try:
        return parse_manifest_dict(raw_doc, expected_id=expected_module_id)
    except YscbError as exc:
        if exc.detail.code == ErrorCode.PACKAGE_INTEGRITY_ERROR:
            raise
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Invalid {label}: {exc.detail.message}",
        ) from exc


def ins_override_manifest_dependencies(
    manifest: ModuleManifest,
    dependencies: Mapping[ModuleId, VersionConstraint],
) -> ModuleManifest:
    """入mf/deps->換依賴->回新mf"""
    return ModuleManifest(
        id=manifest.id,
        version=manifest.version,
        description=manifest.description,
        schema_version=manifest.schema_version,
        entry=manifest.entry,
        dependencies=dict(dependencies),
        optional=manifest.optional,
        pip_dependencies=manifest.pip_dependencies,
        venv_group=manifest.venv_group,
        eager_warmup=manifest.eager_warmup,
        onboarding=manifest.onboarding,
        release=manifest.release,
    )


def ins_rewrite_manifest_dependencies_json(
    raw_doc: JsonObject,
    dependencies: Mapping[ModuleId, VersionConstraint],
) -> MutableJsonObject:
    """入dict/deps->設schema=2->回dict"""
    updated: MutableJsonObject = dict(raw_doc)
    updated["schema_version"] = 2
    updated["dependencies"] = {
        mod_id.value: constraint.raw for mod_id, constraint in dependencies.items()
    }
    return updated


def ins_read_manifest_file(
    manifest_path: HostPath,
    *,
    expected_module_id: Optional[ModuleId] = None,
) -> Optional[ModuleManifest]:
    """入path->拒連結讀mf->回mf|None"""
    try:
        raw_bytes = read_nofollow_regular_bytes(str(manifest_path), max_bytes=MAX_JSON_FILE_BYTES)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Failed reading manifest.json at '{manifest_path}': {safe_exception_summary(exc)}",
        ) from exc
    if raw_bytes is None:
        if os.path.lexists(str(manifest_path)):
            raise YscbError(
                ErrorCode.PACKAGE_INTEGRITY_ERROR,
                f"Refusing symlink, non-regular, or oversized manifest.json at '{manifest_path}'.",
            )
        return None
    try:
        doc = strict_parse_json_object(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise YscbError(
            ErrorCode.PACKAGE_INTEGRITY_ERROR,
            f"Malformed manifest.json at '{manifest_path}': {safe_exception_summary(exc)}",
        ) from exc
    return ins_parse_manifest_dict(doc, expected_module_id=expected_module_id)
