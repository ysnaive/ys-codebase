"""職責：manifest.json 2.0 模型、PEP 503/440 驗證與表面註冊；不涉讀檔或安裝。
信任：parse_manifest_dict 強制 12 鍵白名單與路徑/旗標攔截。
並發與 I/O：零 I/O；模型凍結，_CompiledModuleSurfaceRegistry 以 Lock 護 WeakKeyDictionary。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re
import threading
from types import MappingProxyType
from typing import ClassVar, Final, Mapping, Optional
from weakref import WeakKeyDictionary

from core.foundation.errors import ErrorCode, YscbError
from core.foundation.primitives import (
    ModuleId,
    TaskId,
    SemVer4,
    VersionConstraint,
    is_valid_relative_segment,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    require_typed_tuple,
    validate_relative_segment,
)

CFG_RESERVED_NON_MODULE_IDS: Final[frozenset[str]] = frozenset(
    {"locks", "wheels", "daemon", "logs", "project", "config.local", "storage.local"}
)
_CFG_MANIFEST_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(
    {
        "schema_version",
        "id",
        "version",
        "description",
        "entry",
        "dependencies",
        "optional",
        "pip_dependencies",
        "venv_group",
        "eager_warmup",
        "onboarding",
        "release",
    }
)
_CFG_RELEASE_META_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(
    {"type", "release_type", "urgency", "summary"}
)
_CFG_OPTIONAL_SPEC_ALLOWED_KEYS: Final[frozenset[str]] = frozenset({"version", "hint"})
_CFG_VENV_GROUP_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_-]+$")
_CFG_PEP503_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[-_.]+")
_CFG_PEP503_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
_CFG_PEP440_CLAUSE_OP_SPACE_RE: Final[re.Pattern[str]] = re.compile(r"^(===|~=|==|!=|<=|>=|<|>)\s+")
_CFG_PEP440_CLAUSE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:===|~=|==|!=|<=|>=|<|>)[0-9A-Za-z][0-9A-Za-z.*+!_-]*$"
)


def cfg_assert_not_reserved_module_id(mod_id: ModuleId, label: str) -> None:
    """入 mod_id, label -> 驗非 CFG_RESERVED_NON_MODULE_IDS(無I/O) -> 回 None，撞名拋 CONFIG_INVALID。"""
    if mod_id.value in CFG_RESERVED_NON_MODULE_IDS:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"{label} cannot use reserved system identifier {mod_id.value!r}",
        )


def _cfg_has_control_chars(text: str) -> bool:
    """入 text: str -> 掃描是否含 <0x20 或 0x7F 控制字元(無鎖無I/O) -> 命中回 True，否則回 False。"""
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def _cfg_validate_pure_str(
    val: object,
    label: str,
    *,
    non_empty: bool = False,
    forbid_control: bool = False,
) -> str:
    """入 val, label, 旗標 -> require_pure_str 驗純 str 並禁空/控制字元(無I/O) -> 回 str 或拋 CONFIG_INVALID。"""
    try:
        checked = require_pure_str(val, label, non_empty=non_empty)
    except ValueError as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
    if forbid_control and _cfg_has_control_chars(checked):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"{label} must not contain control characters: {checked!r}",
        )
    return checked


def _cfg_validate_entry_rel_path(raw_entry: object) -> str:
    """入 raw_entry -> 禁控制字元/斜線異常並驗相對段(無I/O) -> 回 POSIX str 或拋 CONFIG_INVALID。"""
    entry = _cfg_validate_pure_str(
        raw_entry,
        "ModuleManifest.entry",
        non_empty=True,
        forbid_control=True,
    )
    if "\\" in entry or entry.startswith("/") or entry.endswith("/"):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"ModuleManifest.entry must be a normalized POSIX relative path, got {entry!r}",
        )
    segments = entry.split("/")
    if not segments or any(not seg for seg in segments):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"ModuleManifest.entry contains empty path segment: {entry!r}",
        )
    for seg in segments:
        try:
            validate_relative_segment(seg, label="ModuleManifest.entry segment")
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
    return "/".join(segments)


def _cfg_validate_venv_group(raw_group: Optional[str]) -> Optional[str]:
    """入 raw_group -> 修剪驗單段識別字且禁 mod_ 前綴(無I/O) -> 回 str|None 或拋 CONFIG_INVALID。"""
    if raw_group is None:
        return None
    group = _cfg_validate_pure_str(
        raw_group,
        "ModuleManifest.venv_group",
        non_empty=True,
        forbid_control=True,
    ).strip()
    if (
        not is_valid_relative_segment(group)
        or _CFG_VENV_GROUP_RE.fullmatch(group) is None
        # Why: mod_<id> 保留給單模組獨立槽位，不分大小寫禁共享群組撞名（防 Windows/macOS 衝突）。
        or group.lower().startswith("mod_")
    ):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Invalid ModuleManifest.venv_group (must be safe identifier not starting with 'mod_' case-insensitively): {raw_group!r}",
        )
    return group


def _cfg_freeze_dependencies(
    raw: object,
) -> Mapping[ModuleId, VersionConstraint]:
    """入 raw -> 驗 Mapping[非保留ModuleId, VersionConstraint]（無I/O） -> 回 MappingProxyType 或拋錯。"""
    if not isinstance(raw, Mapping):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"ModuleManifest.dependencies must be a Mapping, got {type(raw).__name__}",
        )
    out: dict[ModuleId, VersionConstraint] = {}
    for mod_id, constraint in raw.items():
        if not isinstance(mod_id, ModuleId):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"ModuleManifest.dependencies keys must be ModuleId, got {mod_id!r}",
            )
        cfg_assert_not_reserved_module_id(mod_id, "ModuleManifest.dependencies key")
        if not isinstance(constraint, VersionConstraint):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"ModuleManifest.dependencies[{mod_id}] must be VersionConstraint, got {constraint!r}",
            )
        out[mod_id] = constraint
    return MappingProxyType(out)


def _cfg_freeze_optional_dependencies(
    raw: object,
) -> Mapping[ModuleId, OptionalDependencySpec]:
    """入 raw -> 驗 Mapping[非保留ModuleId, OptionalDependencySpec](無I/O) -> 回唯讀映射或拋 CONFIG_INVALID。"""
    if not isinstance(raw, Mapping):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"ModuleManifest.optional must be a Mapping, got {type(raw).__name__}",
        )
    out: dict[ModuleId, OptionalDependencySpec] = {}
    for mod_id, spec in raw.items():
        if not isinstance(mod_id, ModuleId):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"ModuleManifest.optional keys must be ModuleId, got {mod_id!r}",
            )
        cfg_assert_not_reserved_module_id(mod_id, "ModuleManifest.optional key")
        if not isinstance(spec, OptionalDependencySpec):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"ModuleManifest.optional[{mod_id}] must be OptionalDependencySpec, got {spec!r}",
            )
        out[mod_id] = spec
    return MappingProxyType(out)


def normalize_pep503_token(raw_token: str, *, label: str = "pip package name") -> str:
    """入 raw_token, label -> 轉小寫摺疊 [-_.]+ 為 - 並驗 PEP 503(無I/O) -> 回 str 或拋 ValueError。"""
    require_pure_str(raw_token, label, non_empty=True)
    collapsed = _CFG_PEP503_SEP_RE.sub("-", raw_token.strip()).lower()
    if not collapsed or _CFG_PEP503_NAME_RE.fullmatch(collapsed) is None:
        raise ValueError(f"Invalid {label}: {raw_token!r}")
    return collapsed


def parse_pip_package_and_extras(raw_key: str) -> tuple[str, frozenset[str]]:
    """入 raw_key -> 拆解並以 PEP 503 正規化套件名與 extras(無I/O) -> 回 (base, extras) 或拋 ValueError。"""
    require_pure_str(raw_key, "pip package name", non_empty=True)
    cleaned = raw_key.strip()
    if "[" not in cleaned and "]" not in cleaned:
        return (normalize_pep503_token(cleaned, label="pip package name"), frozenset())
    if not cleaned.endswith("]") or cleaned.count("[") != 1 or cleaned.count("]") != 1:
        raise ValueError(f"Malformed extras in pip package name: {raw_key!r}")
    base_part, extras_part = cleaned[:-1].split("[", 1)
    norm_base = normalize_pep503_token(base_part, label="pip package name")
    raw_extras = [item.strip() for item in extras_part.split(",")]
    if not raw_extras or any(not item for item in raw_extras):
        raise ValueError(f"Empty extra identifier in pip package name: {raw_key!r}")
    norm_extras = frozenset(normalize_pep503_token(item, label="pip package extra") for item in raw_extras)
    return (norm_base, norm_extras)


def parse_pip_constraint_clauses(raw_constraint: str) -> tuple[str, ...]:
    """入 raw_constraint -> 禁控制字元並正規化排序 PEP 440 約束子句(無I/O) -> 回 tuple[str, ...] 或拋 ValueError。"""
    require_pure_str(raw_constraint, "pip version constraint")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_constraint):
        raise ValueError(f"Control characters forbidden in pip version constraint: {raw_constraint!r}")
    trimmed = raw_constraint.strip()
    if not trimmed or trimmed == "*":
        return ()
    parts = [seg.strip() for seg in trimmed.split(",")]
    if not parts or any(not seg for seg in parts):
        raise ValueError(f"Malformed comma clause in pip version constraint: {raw_constraint!r}")
    normalized: set[str] = set()
    for seg in parts:
        compact = _CFG_PEP440_CLAUSE_OP_SPACE_RE.sub(r"\1", seg)
        if compact in ("*", "==*"):
            continue
        if _CFG_PEP440_CLAUSE_RE.fullmatch(compact) is None:
            raise ValueError(f"Invalid PEP 440 version specifier clause {seg!r} in {raw_constraint!r}")
        normalized.add(compact)
    return tuple(sorted(normalized))


def _cfg_normalize_pep503_token(raw_token: str, *, label: str) -> str:
    """入 raw_token, label -> 轉小寫摺疊 [-_.]+ 為 - 並驗 PEP 503(無I/O) -> 回 str 或拋 CONFIG_INVALID。"""
    try:
        return normalize_pep503_token(raw_token, label=label)
    except ValueError as exc:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Invalid {label} in ModuleManifest.pip_dependencies: {raw_token!r}",
        ) from exc


def _cfg_normalize_pip_package_key(clean_pkg: str, raw_pkg: object) -> str:
    """入 clean_pkg, raw_pkg -> 正規化名與排序 extras（無I/O） -> 回 PEP 503 鍵或拋錯。"""
    if "[" not in clean_pkg and "]" not in clean_pkg:
        return _cfg_normalize_pep503_token(clean_pkg, label="pip package name")
    if not clean_pkg.endswith("]") or clean_pkg.count("[") != 1 or clean_pkg.count("]") != 1:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Malformed extras in ModuleManifest.pip_dependencies key: {raw_pkg!r}",
        )
    base_part, extras_part = clean_pkg[:-1].split("[", 1)
    canon_base = _cfg_normalize_pep503_token(base_part, label="pip package name")
    raw_extras = [item.strip() for item in extras_part.split(",")]
    if not raw_extras or any(not item for item in raw_extras):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Empty extra identifier in ModuleManifest.pip_dependencies key: {raw_pkg!r}",
        )
    norm_extras: list[str] = []
    seen_extras: set[str] = set()
    for extra_item in raw_extras:
        canon_extra = _cfg_normalize_pep503_token(extra_item, label="pip package extra")
        if canon_extra in seen_extras:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Duplicate extra '{canon_extra}' in ModuleManifest.pip_dependencies key: {raw_pkg!r}",
            )
        seen_extras.add(canon_extra)
        norm_extras.append(canon_extra)
    norm_extras.sort()
    return f"{canon_base}[{','.join(norm_extras)}]" 


_CFG_ARCHIVE_SPEC_SUFFIXES: Final[tuple[str, ...]] = (
    ".whl",
    ".zip",
    ".tar.gz",
    ".tgz",
    ".tar.bz2",
    ".tar.xz",
    ".tar",
)


# Why: 禁 - 旗標與歸檔後綴，防由版本字串注入 pip 參數。
def _cfg_validate_pip_version_spec(clean_spec: str, clean_pkg: str, raw_spec: object) -> None:
    """入 clean_spec, clean_pkg -> 禁 - 旗標與歸檔後綴並驗 PEP 440(無I/O) -> 回 None 或拋 CONFIG_INVALID。"""
    if clean_spec.startswith("-"):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Option flag syntax forbidden in ModuleManifest.pip_dependencies[{clean_pkg!r}]: {raw_spec!r}",
        )
    if not clean_spec or clean_spec == "*":
        return
    parts = [seg.strip() for seg in clean_spec.split(",")]
    if not parts or any(not seg for seg in parts):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Malformed comma clause in ModuleManifest.pip_dependencies[{clean_pkg!r}]: {raw_spec!r}",
        )
    for seg in parts:
        if seg.lower().endswith(_CFG_ARCHIVE_SPEC_SUFFIXES):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Archive filename syntax forbidden in ModuleManifest.pip_dependencies[{clean_pkg!r}]: {raw_spec!r}",
            )
        compact = _CFG_PEP440_CLAUSE_OP_SPACE_RE.sub(r"\1", seg)
        if compact in ("*", "==*"):
            continue
        if _CFG_PEP440_CLAUSE_RE.fullmatch(compact) is None:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Invalid PEP 440 version specifier {seg!r} in ModuleManifest.pip_dependencies[{clean_pkg!r}]: {raw_spec!r}",
            )


def _cfg_freeze_pip_dependencies(raw: object) -> Mapping[str, str]:
    """入 raw -> 正規化 PEP 503 鍵防碰撞並驗 PEP 440(無I/O) -> 回 MappingProxyType 或拋 CONFIG_INVALID。"""
    if not isinstance(raw, Mapping):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"ModuleManifest.pip_dependencies must be a Mapping, got {type(raw).__name__}",
        )
    out: dict[str, str] = {}
    seen_canonical: dict[str, str] = {}
    for pkg_name, ver_spec in raw.items():
        clean_pkg = _cfg_validate_pure_str(
            pkg_name,
            "ModuleManifest.pip_dependencies key",
            non_empty=True,
            forbid_control=True,
        ).strip()
        canon_pkg = _cfg_normalize_pip_package_key(clean_pkg, pkg_name)
        if canon_pkg in seen_canonical:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Duplicate normalized PEP 503 package key {pkg_name!r} (collides with {seen_canonical[canon_pkg]!r}) in ModuleManifest.pip_dependencies",
            )
        seen_canonical[canon_pkg] = str(pkg_name)
        clean_spec = _cfg_validate_pure_str(
            ver_spec,
            f"ModuleManifest.pip_dependencies[{canon_pkg!r}]",
            non_empty=False,
            forbid_control=True,
        ).strip()
        _cfg_validate_pip_version_spec(clean_spec, canon_pkg, ver_spec)
        out[canon_pkg] = clean_spec
    return MappingProxyType(out)


class ReleaseUrgency(Enum):
    """發布緊急度封閉列舉(optional/recommended/critical)，實例不可變。"""

    OPTIONAL = "optional"
    RECOMMENDED = "recommended"
    CRITICAL = "critical"


@dataclass(frozen=True, slots=True)
class OptionalDependencySpec:
    """選配依賴凍結值物件(frozen/slots)；保證 version 為 VersionConstraint 且 hint 為純 str。"""

    version: VersionConstraint
    hint: str = ""

    def __post_init__(self) -> None:
        """入 version, hint -> 驗 VersionConstraint 實例與純 str(無I/O) -> 回 None 或拋 CONFIG_INVALID。"""
        if not isinstance(self.version, VersionConstraint):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"OptionalDependencySpec.version must be VersionConstraint, got {self.version!r}",
            )
        _cfg_validate_pure_str(self.hint, "OptionalDependencySpec.hint")


@dataclass(frozen=True, slots=True)
class ReleaseMeta:
    """發布附註凍結值物件(frozen/slots)；保證 release_type 非空無控制字元且 urgency 為列舉。"""

    release_type: str = "patch"
    urgency: ReleaseUrgency = ReleaseUrgency.RECOMMENDED
    summary: str = ""

    def __post_init__(self) -> None:
        """入三欄位 -> 驗型別並寫回修剪後 release_type(無I/O) -> 回 None 或拋 CONFIG_INVALID。"""
        clean_type = _cfg_validate_pure_str(
            self.release_type,
            "ReleaseMeta.release_type",
            non_empty=True,
            forbid_control=True,
        ).strip()
        if not isinstance(self.urgency, ReleaseUrgency):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"ReleaseMeta.urgency must be ReleaseUrgency, got {self.urgency!r}",
            )
        _cfg_validate_pure_str(self.summary, "ReleaseMeta.summary")
        object.__setattr__(self, "release_type", clean_type)


@dataclass(frozen=True, slots=True)
class ModuleManifest:
    """manifest.json 2.0 凍結模型(frozen/slots)；保證 schema_version==2、id 非保留字且依賴唯讀。"""

    id: ModuleId
    version: SemVer4
    description: str
    schema_version: int = 2
    entry: str = "module_entry.py"
    dependencies: Mapping[ModuleId, VersionConstraint] = field(default_factory=dict)
    optional: Mapping[ModuleId, OptionalDependencySpec] = field(default_factory=dict)
    pip_dependencies: Mapping[str, str] = field(default_factory=dict)
    venv_group: Optional[str] = None
    eager_warmup: bool = False
    onboarding: tuple[str, ...] = ()
    release: Optional[ReleaseMeta] = None

    def __post_init__(self) -> None:
        """入 12 欄位 -> 驗型別、schema_version==2 並凍結依賴(無I/O) -> 違規拋 CONFIG_INVALID。"""
        if not isinstance(self.id, ModuleId):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"ModuleManifest.id must be ModuleId, got {self.id!r}",
            )
        cfg_assert_not_reserved_module_id(self.id, "ModuleManifest.id")
        if not isinstance(self.version, SemVer4):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"ModuleManifest.version must be SemVer4, got {self.version!r}",
            )
        _cfg_validate_pure_str(self.description, "ModuleManifest.description", non_empty=True)
        try:
            ver_num = require_pure_int(self.schema_version, "ModuleManifest.schema_version")
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
        if ver_num != 2:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"ModuleManifest.schema_version must be 2, got {ver_num!r}",
            )
        clean_entry = _cfg_validate_entry_rel_path(self.entry)
        frozen_deps = _cfg_freeze_dependencies(self.dependencies)
        frozen_opt = _cfg_freeze_optional_dependencies(self.optional)
        frozen_pip = _cfg_freeze_pip_dependencies(self.pip_dependencies)
        clean_group = _cfg_validate_venv_group(self.venv_group)
        try:
            require_pure_bool(self.eager_warmup, "ModuleManifest.eager_warmup")
            onboarding_tup = require_typed_tuple(self.onboarding, str, "ModuleManifest.onboarding")
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
        for cmd in onboarding_tup:
            _cfg_validate_pure_str(
                cmd,
                "ModuleManifest.onboarding item",
                non_empty=True,
                forbid_control=True,
            )
        if self.release is not None and not isinstance(self.release, ReleaseMeta):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"ModuleManifest.release must be ReleaseMeta or None, got {self.release!r}",
            )
        object.__setattr__(self, "entry", clean_entry)
        object.__setattr__(self, "dependencies", frozen_deps)
        object.__setattr__(self, "optional", frozen_opt)
        object.__setattr__(self, "pip_dependencies", frozen_pip)
        object.__setattr__(self, "venv_group", clean_group)
        object.__setattr__(self, "onboarding", onboarding_tup)

    @property
    def is_tier1(self) -> bool:
        """入 ModuleManifest -> 檢查唯讀 pip_dependencies 非空(無鎖無I/O) -> Tier 1 回 True，否則回 False。"""
        return bool(self.pip_dependencies)


def _cfg_validate_mapping_keys(
    raw: Mapping[object, object],
    allowed: frozenset[str],
    *,
    label: str,
) -> None:
    """入 raw, allowed, label -> 驗鍵全為純 str 且無未知鍵(無I/O) -> 回 None 或拋 CONFIG_INVALID。"""
    non_str = [repr(k) for k in raw.keys() if type(k) is not str]
    if non_str:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Non-string keys {non_str} in {label}.")
    unknown = sorted(str(k) for k in raw.keys() if k not in allowed)
    if unknown:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Unknown keys {unknown} in {label}.")


def parse_raw_dependencies_dict(
    raw_deps: object,
    *,
    label: str,
    error_code: ErrorCode = ErrorCode.CONFIG_INVALID,
) -> dict[ModuleId, VersionConstraint]:
    """入 raw_deps, label, error_code -> 驗純 str 映射並解析 ModuleId/VersionConstraint(無I/O) -> 回 dict 或拋錯。"""
    if not isinstance(raw_deps, Mapping):
        raise YscbError(error_code, f"Invalid dependencies object in {label}: expected JSON object.")
    parsed: dict[ModuleId, VersionConstraint] = {}
    for raw_k, raw_v in raw_deps.items():
        if type(raw_k) is not str or type(raw_v) is not str:
            raise YscbError(error_code, f"Invalid dependency entry in {label}: expected string key/value.")
        try:
            mod_k = ModuleId(raw_k)
            ver_c = VersionConstraint.parse(raw_v)
        except ValueError as exc:
            raise YscbError(
                error_code,
                f"Invalid dependency specification '{raw_k}: {raw_v}' in {label}: {exc}",
            ) from exc
        if mod_k.value in CFG_RESERVED_NON_MODULE_IDS:
            raise YscbError(
                error_code,
                f"Dependency key in {label} uses reserved identifier '{mod_k.value}'.",
            )
        parsed[mod_k] = ver_c
    return parsed


def _cfg_parse_raw_dependencies(raw_deps: object, *, label: str) -> dict[ModuleId, VersionConstraint]:
    """入 raw_deps, label -> 驗純 str 映射並解析 ModuleId/VersionConstraint(無I/O) -> 回 dict 或拋錯。"""
    return parse_raw_dependencies_dict(raw_deps, label=label, error_code=ErrorCode.CONFIG_INVALID)


def _cfg_parse_raw_optional_specs(raw_opt: object, *, label: str) -> dict[ModuleId, OptionalDependencySpec]:
    """入 raw_opt, label -> 驗白名單並解析 ModuleId/OptionalDependencySpec(無I/O) -> 回 dict 或拋錯。"""
    if not isinstance(raw_opt, Mapping):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid 'optional' field in {label}: expected JSON object.")
    out: dict[ModuleId, OptionalDependencySpec] = {}
    for raw_k, raw_spec in raw_opt.items():
        if type(raw_k) is not str or not isinstance(raw_spec, Mapping):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid optional dependency entry for {raw_k!r} in {label}.")
        _cfg_validate_mapping_keys(raw_spec, _CFG_OPTIONAL_SPEC_ALLOWED_KEYS, label=f"optional dependency '{raw_k}' of {label}")
        raw_ver = raw_spec.get("version")
        raw_hint = raw_spec.get("hint", "")
        if type(raw_ver) is not str or type(raw_hint) is not str:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid optional dependency fields for '{raw_k}' in {label}.")
        try:
            mod_k = ModuleId(raw_k)
            ver_c = VersionConstraint.parse(raw_ver)
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid optional dependency '{raw_k}' in {label}: {exc}") from exc
        cfg_assert_not_reserved_module_id(mod_k, f"Optional dependency key in {label}")
        out[mod_k] = OptionalDependencySpec(version=ver_c, hint=raw_hint)
    return out


def _cfg_parse_raw_pip_dependencies(raw_pip: object, *, label: str) -> dict[str, str]:
    """入 raw_pip, label -> 驗純 str 映射並攔截重複鍵與 - 旗標(無I/O) -> 回 dict 或拋 CONFIG_INVALID。"""
    if not isinstance(raw_pip, Mapping):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid 'pip_dependencies' in {label}: expected JSON object.")
    out: dict[str, str] = {}
    for pkg_k, spec_v in raw_pip.items():
        if type(pkg_k) is not str or not pkg_k.strip() or type(spec_v) is not str:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid pip_dependencies entry {pkg_k!r} in {label}.")
        clean_pkg = pkg_k.strip()
        if clean_pkg in out:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Duplicate pip_dependencies key {pkg_k!r} in {label}.")
        out[clean_pkg] = spec_v.strip()
    return out


def _cfg_parse_raw_release_meta(raw_rel: object, *, label: str) -> Optional[ReleaseMeta]:
    """入 raw_rel, label -> 驗白名單、禁 type/release_type 並存並轉 ReleaseMeta(無I/O) -> 回實例/None 或拋錯。"""
    if raw_rel is None:
        return None
    if not isinstance(raw_rel, Mapping):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid 'release' metadata in {label}: expected object or null.")
    _cfg_validate_mapping_keys(raw_rel, _CFG_RELEASE_META_ALLOWED_KEYS, label=f"'release' of {label}")
    has_type = "type" in raw_rel
    has_rel_type = "release_type" in raw_rel
    if has_type and has_rel_type:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Manifest 'release' in {label} must not specify both 'type' and 'release_type'.",
        )
    raw_t = raw_rel["type"] if has_type else raw_rel.get("release_type", "patch")
    if type(raw_t) is not str or not raw_t.strip():
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid release type in {label}.")
    raw_u = raw_rel.get("urgency", "recommended")
    if type(raw_u) is not str:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid release urgency in {label}.")
    try:
        urgency = ReleaseUrgency(raw_u.strip().lower())
    except ValueError as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Unsupported release urgency {raw_u!r} in {label}.") from exc
    raw_sum = raw_rel.get("summary", "")
    if type(raw_sum) is not str:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid release summary in {label}.")
    return ReleaseMeta(release_type=raw_t.strip(), urgency=urgency, summary=raw_sum)


_EMPTY_GROUP_SUMMARIES: Final[Mapping[str, str]] = MappingProxyType({})


def _cfg_freeze_group_summaries(raw: object) -> Mapping[str, str]:
    """入 raw -> 驗 Mapping[非空str, str] 並正規化凍結(無I/O) -> 回 MappingProxyType 或拋錯。"""
    if not isinstance(raw, Mapping):
        raise ValueError(f"module group_summaries must be a Mapping, got {type(raw).__name__}")
    clean_gs: dict[str, str] = {}
    for k, v in raw.items():
        raw_k = require_pure_str(k, "module group_summaries key", non_empty=True)
        if _cfg_has_control_chars(raw_k):
            raise ValueError(f"module group_summaries key must not contain control characters: {raw_k!r}")
        segs = tuple(raw_k.split())
        if not segs:
            raise ValueError("module group_summaries key cannot be blank whitespace")
        clean_k = " ".join(segs)
        clean_v = _cfg_validate_pure_str(v, f"module group_summaries[{clean_k!r}]")
        clean_gs[clean_k] = clean_v
    return MappingProxyType(clean_gs)


# Why: Lock+WeakKeyDictionary 旁路掛載元資料，守住禁跨類別存取 _private 且不阻 GC。
class _CompiledModuleSurfaceRegistry:
    """YscbModule 表面元資料旁路表；類別 _LOCK 護 WeakKeyDictionary，隨 GC 釋放。"""
    _LOCK: ClassVar[threading.Lock] = threading.Lock()
    _META: ClassVar[
        WeakKeyDictionary[object, tuple[tuple[str, ...], str, frozenset[TaskId], Mapping[str, str]]]
    ] = WeakKeyDictionary()

    @classmethod
    def register(
        cls,
        yscb_module: object,
        aliases: tuple[str, ...],
        description: str,
        root_default_tasks: frozenset[TaskId] = frozenset(),
        group_summaries: Mapping[str, str] = MappingProxyType({}),
    ) -> None:
        """入 yscb_module, aliases, desc, roots, group_summaries -> 驗型別持 _LOCK 寫 WeakKeyDictionary(無I/O) -> 非法拋錯。"""
        clean_aliases = require_typed_tuple(aliases, str, "module aliases")
        clean_desc = _cfg_validate_pure_str(description, "module description")
        clean_roots = frozenset(t for t in root_default_tasks if isinstance(t, TaskId))
        frozen_gs = _cfg_freeze_group_summaries(group_summaries)
        with cls._LOCK:
            cls._META[yscb_module] = (clean_aliases, clean_desc, clean_roots, frozen_gs)

    @classmethod
    def lookup(cls, yscb_module: object) -> tuple[tuple[str, ...], str]:
        """入 yscb_module -> 持 _LOCK 查 WeakKeyDictionary(無I/O) -> 回 (aliases, desc)，缺省 ((), '')。"""
        with cls._LOCK:
            found = cls._META.get(yscb_module)
        return (found[0], found[1]) if found is not None else ((), "")

    @classmethod
    def lookup_root_defaults(cls, yscb_module: object) -> frozenset[TaskId]:
        """入 yscb_module -> 持 _LOCK 查根預設任務(無I/O) -> 回 frozenset[TaskId]，未註冊回空集合。"""
        with cls._LOCK:
            found = cls._META.get(yscb_module)
        return found[2] if found is not None else frozenset()

    @classmethod
    def lookup_group_summaries(cls, yscb_module: object) -> Mapping[str, str]:
        """入 yscb_module -> 持 _LOCK 查群組摘要映射(無I/O) -> 回唯讀 Mapping[str, str]。"""
        with cls._LOCK:
            found = cls._META.get(yscb_module)
        return found[3] if found is not None else _EMPTY_GROUP_SUMMARIES


def register_compiled_module_surface_meta(
    yscb_module: object,
    *,
    aliases: tuple[str, ...] = (),
    description: str = "",
    root_default_tasks: frozenset[TaskId] = frozenset(),
    group_summaries: Mapping[str, str] = MappingProxyType({}),
) -> None:
    """入 yscb_module 與表面參數 -> 委派 register 加鎖弱引用綁定(無I/O) -> 回 None，非法拋錯。"""
    _CompiledModuleSurfaceRegistry.register(
        yscb_module,
        aliases,
        description,
        root_default_tasks,
        group_summaries,
    )


def lookup_compiled_module_surface_meta(yscb_module: object) -> tuple[tuple[str, ...], str]:
    """入 yscb_module -> 委派 lookup 加鎖讀別名與描述(無I/O) -> 回 (aliases, desc) 或空值。"""
    return _CompiledModuleSurfaceRegistry.lookup(yscb_module)


def lookup_compiled_module_root_default_tasks(yscb_module: object) -> frozenset[TaskId]:
    """入 yscb_module -> 委派 lookup_root_defaults 加鎖讀 cli=() 任務(無I/O) -> 回 frozenset[TaskId]。"""
    return _CompiledModuleSurfaceRegistry.lookup_root_defaults(yscb_module)


def lookup_compiled_module_group_summaries(yscb_module: object) -> Mapping[str, str]:
    """入 yscb_module -> 委派 lookup_group_summaries 加鎖讀群組摘要(無I/O) -> 回唯讀 Mapping[str, str]。"""
    return _CompiledModuleSurfaceRegistry.lookup_group_summaries(yscb_module)


def parse_manifest_dict(
    raw: Mapping[str, object],
    *,
    expected_id: Optional[ModuleId] = None,
) -> ModuleManifest:
    """入 raw, expected_id -> 驗 12 鍵白名單與 schema_version==2 建構 ModuleManifest(無I/O) -> 違規拋錯。"""
    if expected_id is not None and not isinstance(expected_id, ModuleId):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"expected_id must be ModuleId or None, got {expected_id!r}")
    label = f"manifest.json({expected_id})" if expected_id is not None else "manifest.json"
    if not isinstance(raw, Mapping):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid {label}: expected JSON object.")
    _cfg_validate_mapping_keys(raw, _CFG_MANIFEST_ALLOWED_KEYS, label=label)
    raw_sv = raw.get("schema_version", 2)
    if type(raw_sv) is not int or raw_sv != 2:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Unsupported schema_version {raw_sv!r} in {label} (expected 2).",
        )
    raw_id = raw.get("id")
    raw_ver = raw.get("version")
    raw_desc = raw.get("description")
    if (
        type(raw_id) is not str
        or type(raw_ver) is not str
        or type(raw_desc) is not str
        or not raw_desc.strip()
    ):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Missing or invalid required fields (id, version, description) in {label}.",
        )
    try:
        mod_id = ModuleId(raw_id)
        ver = SemVer4.parse(raw_ver)
    except ValueError as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid id or version in {label}: {exc}") from exc
    if expected_id is not None and mod_id != expected_id:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Manifest id '{mod_id}' does not match expected module '{expected_id}'.",
        )
    raw_entry = raw.get("entry", "module_entry.py")
    if type(raw_entry) is not str or not raw_entry.strip():
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid 'entry' in {label}.")
    deps = _cfg_parse_raw_dependencies(raw.get("dependencies", {}), label=label)
    opt_specs = _cfg_parse_raw_optional_specs(raw.get("optional", {}), label=label)
    pip_deps = _cfg_parse_raw_pip_dependencies(raw.get("pip_dependencies", {}), label=label)
    raw_group = raw.get("venv_group")
    if raw_group is not None and type(raw_group) is not str:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid 'venv_group' {raw_group!r} in {label}.")
    raw_warmup = raw.get("eager_warmup", False)
    if type(raw_warmup) is not bool:
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid 'eager_warmup' in {label}.")
    raw_onboard = raw.get("onboarding", ())
    if not isinstance(raw_onboard, (list, tuple)) or any(type(x) is not str for x in raw_onboard):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid 'onboarding' list in {label}.")
    rel_meta = _cfg_parse_raw_release_meta(raw.get("release"), label=label)
    return ModuleManifest(
        id=mod_id,
        version=ver,
        description=raw_desc,
        schema_version=2,
        entry=raw_entry.strip(),
        dependencies=deps,
        optional=opt_specs,
        pip_dependencies=pip_deps,
        venv_group=raw_group,
        eager_warmup=raw_warmup,
        onboarding=tuple(raw_onboard),
        release=rel_meta,
    )
