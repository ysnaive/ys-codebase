"""職責:YscbClient、探索與venv核驗
信任:磁碟/env不可信,基本symlink與限額常規檔讀取
並發:守_disk_sync_lock->_lifecycle_cond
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
from typing import Callable, ClassVar, Final, Mapping, Optional, Sequence, TypeAlias, TypeVar, cast, overload
import uuid
import weakref

from core.execution.event import normalize_payload_filter
from core.execution.rpc import DaemonConnectionConfig, PersistentRpcSession
from core.execution.runtime import (
    BoundTask,
    CallPropagationContext,
    CORE_MODULE_ID,
    CallerSurface,
    CliBindingSpec,
    ClientRoutingPolicy,
    ConcurrencyMode,
    ConfigViewPort,
    DEFAULT_CACHE_DIRNAME,
    DispatchMode,
    DispatcherHostOptions,
    Empty,
    InvokeRequest,
    MODULES_DIRNAME,
    ModuleDescriptor,
    ModuleProviderPort,
    ModuleRuntimeServices,
    PeriodicScheduleSpec,
    RuntimeDispatcher,
    SecurityTier,
    SelfMutationScope,
    SubscriptionRouteSpec,
    TaskContext,
    TaskExposure,
    TaskOutcome,
    TaskRef,
    TaskRouteSpec,
    YscbModule,
    build_default_module_services,
    build_workspace_module_services_factory,
    resolve_active_call_tree_id,
    resolve_vfs_access_policy,
)
from core.foundation import (
    CancellationToken,
    DataclassCodec,
    EnvHash,
    ErrorCode,
    ErrorDetail,
    EventId,
    FlightLogConfig,
    FlightLogRouter,
    HostPath,
    IS_WINDOWS,
    JsonObject,
    JsonPrimitive,
    JsonValue,
    ModuleId,
    ProgressEvent,
    SemVer4,
    SemanticUri,
    SnapshotGen,
    SpaceId,
    SpacePath,
    TaskId,
    VersionConstraint,
    YscbError,
    clone_strict_json_object,
    is_allowed_posix_root_symlink,
    is_public_env_truthy,
    read_flight_log_env,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    strict_parse_json_object,
    validate_relative_segment,
)
from core.metadata.config import ConfigStore, ModuleManifest
from core.metadata.contributes import (
    AggregatedContributes,
    ContributesAggregator,
    ExtensionPointSpec,
    core_builtin_extension_points,
    discover_installed_manifests_map,
)
from core.surface.sdk.declarative import InMemoryModule, Module, lookup_compiled_module_contracts

TIn = TypeVar("TIn")
TOut = TypeVar("TOut")


@dataclasses.dataclass(frozen=True, slots=True)
class SdkCoreSessionHandle:
    """SDK內核會話句柄;slots攜帶core_module與DI回呼"""

    core_module: YscbModule
    close: Callable[[], None]
    bind_modules: Optional[Callable[[Sequence[YscbModule]], None]] = None
    bind_dispatcher: Optional[Callable[[Callable[[object], None]], None]] = None
    flush_post_call: Optional[Callable[[], None]] = None


SdkCoreSessionFactory: TypeAlias = Callable[
    [HostPath, HostPath],
    Optional[SdkCoreSessionHandle],
]
SdkChildDispatcherFactory: TypeAlias = Callable[
    [Optional[HostPath], HostPath],
    Optional[tuple[Callable[[HostPath], object], Callable[[], None]]],
]


class _SdkBootstrapRegistry:
    """SDK啟動器控制反轉註冊表;ClassVar鎖護雙工廠"""

    _LOCK: ClassVar[threading.Lock] = threading.Lock()
    _CORE_SESSION_FACTORY: ClassVar[Optional[SdkCoreSessionFactory]] = None
    _CHILD_DISPATCHER_FACTORY: ClassVar[Optional[SdkChildDispatcherFactory]] = None

    @classmethod
    def register_core_session_factory(cls, factory: Optional[SdkCoreSessionFactory]) -> None:
        """入factory->驗可呼叫加鎖寫入->無|拋錯"""
        if factory is not None and not callable(factory):
            raise TypeError("SdkCoreSessionFactory must be callable or None")
        with cls._LOCK:
            cls._CORE_SESSION_FACTORY = factory

    @classmethod
    def resolve_core_session_factory(cls) -> Optional[SdkCoreSessionFactory]:
        """入()->加鎖讀會話工廠->回工廠|None"""
        with cls._LOCK:
            return cls._CORE_SESSION_FACTORY

    @classmethod
    def register_child_dispatcher_factory(cls, factory: Optional[SdkChildDispatcherFactory]) -> None:
        """入factory->驗可呼叫加鎖寫入->無|拋錯"""
        if factory is not None and not callable(factory):
            raise TypeError("SdkChildDispatcherFactory must be callable or None")
        with cls._LOCK:
            cls._CHILD_DISPATCHER_FACTORY = factory

    @classmethod
    def resolve_child_dispatcher_factory(cls) -> Optional[SdkChildDispatcherFactory]:
        """入()->加鎖讀子派發器工廠->回工廠|None"""
        with cls._LOCK:
            return cls._CHILD_DISPATCHER_FACTORY


def register_sdk_core_session_factory(factory: Optional[SdkCoreSessionFactory]) -> None:
    """入factory->註冊SDK內核會話工廠->無|拋錯"""
    _SdkBootstrapRegistry.register_core_session_factory(factory)


def register_sdk_child_dispatcher_factory(factory: Optional[SdkChildDispatcherFactory]) -> None:
    """入factory->註冊SDK子派發器工廠->無|拋錯"""
    _SdkBootstrapRegistry.register_child_dispatcher_factory(factory)

_MAX_INDEX_FILE_BYTES: Final[int] = 8 * 1024 * 1024
_MAX_ENV_META_BYTES: Final[int] = 65536
_PEP503_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[-_.]+")
_PEP503_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
_PEP440_CLAUSE_OP_SPACE_RE: Final[re.Pattern[str]] = re.compile(r"^(===|~=|==|!=|<=|>=|<|>)\s+")
_PEP440_CLAUSE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:===|~=|==|!=|<=|>=|<|>)[0-9A-Za-z][0-9A-Za-z.*+!_-]*$"
)
_ENV_GROUP_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_-]+$")
_NON_READONLY_SPACE_GRANT_SCHEMES: Final[frozenset[str]] = frozenset({"storage", "config"})


def _is_symlink_or_reparse_path(path: Path) -> bool:
    """入p->驗基本symlink/reparse->回bool"""
    try:
        if os.path.islink(path):
            return True
        if IS_WINDOWS:
            st = os.lstat(path)
            return bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return False
    except OSError:
        return False


def _has_forbidden_symlink_in_path(path: Path) -> bool:
    """入p->掃祖先禁連結（豁免POSIX根別名）->回bool"""
    parts = path.parts
    if not parts:
        return True
    cur = Path(parts[0])
    for seg in parts[1:]:
        cur = cur / seg
        if _is_symlink_or_reparse_path(cur) and not is_allowed_posix_root_symlink(cur):
            return True
    return False


def _read_nofollow_bounded_bytes(target_file: Path, max_bytes: int) -> Optional[bytes]:
    """入p/max->驗無連結與常規檔後限額讀->回bytes|None"""
    if _has_forbidden_symlink_in_path(target_file) or _is_symlink_or_reparse_path(target_file):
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


def _parse_indexed_route_specs(idx_file: Path, mod_id: ModuleId) -> tuple[TaskRouteSpec, ...]:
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


def _normalize_pep503_name(raw_token: str) -> str:
    """入s->PEP503正規化->回str|拋錯"""
    require_pure_str(raw_token, "pip package", non_empty=True)
    collapsed = _PEP503_SEP_RE.sub("-", raw_token.strip()).lower()
    if _PEP503_NAME_RE.fullmatch(collapsed) is None:
        raise ValueError(f"Invalid pip package token: {raw_token!r}")
    return collapsed


def _parse_pip_pkg_and_extras(raw_key: str) -> tuple[str, frozenset[str]]:
    """入key->拆名與extras->回tuple|拋錯"""
    require_pure_str(raw_key, "pip package key", non_empty=True)
    cleaned = raw_key.strip()
    if "[" not in cleaned and "]" not in cleaned:
        return (_normalize_pep503_name(cleaned), frozenset())
    if not cleaned.endswith("]") or cleaned.count("[") != 1 or cleaned.count("]") != 1:
        raise ValueError(f"Malformed extras in pip package name: {raw_key!r}")
    base_part, extras_part = cleaned[:-1].split("[", 1)
    norm_base = _normalize_pep503_name(base_part)
    raw_extras = [e.strip() for e in extras_part.split(",")]
    if not raw_extras or any(not e for e in raw_extras):
        raise ValueError(f"Empty extra in pip package name: {raw_key!r}")
    return (norm_base, frozenset(_normalize_pep503_name(e) for e in raw_extras))


def _parse_pip_clauses(raw_constraint: str) -> tuple[str, ...]:
    """入s->PEP440驗排->回tuple|拋錯"""
    require_pure_str(raw_constraint, "pip constraint")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_constraint):
        raise ValueError("Control characters forbidden in pip constraint")
    trimmed = raw_constraint.strip()
    if not trimmed or trimmed == "*":
        return ()
    parts = [seg.strip() for seg in trimmed.split(",")]
    if not parts or any(not seg for seg in parts):
        raise ValueError("Malformed pip constraint clause")
    out: set[str] = set()
    for seg in parts:
        compact = _PEP440_CLAUSE_OP_SPACE_RE.sub(r"\1", seg)
        if compact in ("*", "==*"):
            continue
        if _PEP440_CLAUSE_RE.fullmatch(compact) is None:
            raise ValueError(f"Invalid PEP 440 clause: {seg!r}")
        out.add(compact)
    return tuple(sorted(out))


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
    if _is_symlink_or_reparse_path(venv_root) or not venv_root.is_dir():
        return _build_unready_tier1_sentinel(workspace_root, unready_tok)
    env_dir = venv_root / expected.dirname
    if _is_symlink_or_reparse_path(env_dir) or not env_dir.is_dir():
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
    if _is_symlink_or_reparse_path(bin_sub) or not bin_sub.is_dir():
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
                norm_base, pkg_extras = _parse_pip_pkg_and_extras(raw_pkg)
                pkg_bucket.setdefault(norm_base, set()).update(_parse_pip_clauses(raw_ver))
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


def _discover_initialized_host_context(
    workspace_root: HostPath,
) -> tuple[Optional[HostPath], Optional[ConfigStore]]:
    """入root->向上尋組態->回tuple"""
    ws_path = workspace_root.path
    if _has_forbidden_symlink_in_path(ws_path) or _is_symlink_or_reparse_path(ws_path):
        return (None, None)
    cur_anc = ws_path
    for _depth in range(64):
        if _has_forbidden_symlink_in_path(cur_anc) or _is_symlink_or_reparse_path(cur_anc):
            break
        cfg_file = cur_anc / "yscb.config.json"
        if cfg_file.is_file() and not _is_symlink_or_reparse_path(cfg_file):
            try:
                anc_hp = HostPath(cur_anc)
                probe_store = ConfigStore(host_dir=anc_hp, yscb_root=workspace_root)
                host_cfg = probe_store.load_host_config()
                root_cand = Path(host_cfg.yscb_root.strip())
                if (root_cand.drive or root_cand.anchor) and not root_cand.is_absolute():
                    raise ValueError("Half-qualified yscb_root")
                raw_root_cand = root_cand if root_cand.is_absolute() else (cur_anc / root_cand)
                if _has_forbidden_symlink_in_path(raw_root_cand) or _is_symlink_or_reparse_path(raw_root_cand):
                    raise ValueError("Symlinked yscb_root")
                if HostPath(raw_root_cand) == workspace_root:
                    return (anc_hp, probe_store)
            except (OSError, ValueError, YscbError):
                pass
        if cur_anc.parent == cur_anc:
            break
        cur_anc = cur_anc.parent
    return (None, None)


def _extract_sdk_registered_mids_strict(host_hp: HostPath, expected_ws: HostPath) -> Optional[frozenset[ModuleId]]:
    """入host/root->核根取模組集->回frozenset|None"""
    cfg_p = host_hp.path / "yscb.config.json"
    if _is_symlink_or_reparse_path(cfg_p) or not cfg_p.is_file():
        return None
    raw_b = _read_nofollow_bounded_bytes(cfg_p, _MAX_INDEX_FILE_BYTES)
    if raw_b is None:
        return frozenset({CORE_MODULE_ID})
    try:
        doc = strict_parse_json_object(raw_b.decode("utf-8"))
        lcfg_p = host_hp.path / "yscb.config.local.json"
        ldoc: Optional[Mapping[str, object]] = None
        if os.path.lexists(lcfg_p):
            if _is_symlink_or_reparse_path(lcfg_p):
                return frozenset({CORE_MODULE_ID})
            lraw_b = _read_nofollow_bounded_bytes(lcfg_p, _MAX_INDEX_FILE_BYTES)
            if lraw_b is None:
                return frozenset({CORE_MODULE_ID})
            ldoc = strict_parse_json_object(lraw_b.decode("utf-8"))
        raw_yr = (
            ldoc.get("yscb_root")
            if (ldoc is not None and "yscb_root" in ldoc and ldoc.get("yscb_root") is not None)
            else doc.get("yscb_root", ".yscb")
        )
        if type(raw_yr) is not str or not raw_yr.strip():
            return frozenset({CORE_MODULE_ID})
        root_cand = Path(raw_yr.strip())
        if (root_cand.drive or root_cand.anchor) and not root_cand.is_absolute():
            return frozenset({CORE_MODULE_ID})
        raw_root_cand = root_cand if root_cand.is_absolute() else (host_hp.path / root_cand)
        if _has_forbidden_symlink_in_path(raw_root_cand) or _is_symlink_or_reparse_path(raw_root_cand):
            return frozenset({CORE_MODULE_ID})
        if HostPath(raw_root_cand) != expected_ws:
            return None
        raw_im = doc.get("installed_modules")
        if not isinstance(raw_im, Mapping):
            return frozenset({CORE_MODULE_ID})
        mids: set[ModuleId] = {CORE_MODULE_ID}
        for k, v in raw_im.items():
            if type(k) is str and isinstance(v, Mapping):
                try:
                    mids.add(ModuleId(k))
                except ValueError:
                    pass
        return frozenset(mids)
    except (OSError, UnicodeDecodeError, ValueError, YscbError):
        return frozenset({CORE_MODULE_ID})


class _SdkWorkspaceModuleProvider(ModuleProviderPort):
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
        if _has_forbidden_symlink_in_path(ws_path) or _is_symlink_or_reparse_path(ws_path):
            return ()
        mods_root = ws_path / MODULES_DIRNAME
        if _is_symlink_or_reparse_path(mods_root) or not mods_root.is_dir():
            return ()
        raw_manifests = discover_installed_manifests_map(self._workspace_root)
        disc_host, _unused_store = _discover_initialized_host_context(self._workspace_root)
        has_explicit_or_std_cfg = False
        for chk_dir in (
            *( [self._host_dir.path] if self._host_dir is not None else [] ),
            self._workspace_root.path,
            *( [self._workspace_root.path.parent] if self._workspace_root.path.name == ".yscb" else [] ),
        ):
            cand_cfg = chk_dir / "yscb.config.json"
            if cand_cfg.is_file() and not _is_symlink_or_reparse_path(cand_cfg):
                has_explicit_or_std_cfg = True
                if disc_host is None:
                    try:
                        disc_host = HostPath(chk_dir)
                    except (OSError, ValueError, YscbError):
                        disc_host = None
                break
        allowed_mids: Optional[frozenset[ModuleId]] = None
        if disc_host is not None:
            extracted = _extract_sdk_registered_mids_strict(disc_host, self._workspace_root)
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
            if _is_symlink_or_reparse_path(mod_dir_cand) or not mod_dir_cand.is_dir():
                continue
            mod_dir = HostPath(mod_dir_cand)
            declared = _parse_indexed_route_specs(mod_dir.path / "tasks.index.json", mod_id)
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


def _coerce_yscb_modules(modules: Sequence[Module | InMemoryModule]) -> tuple[YscbModule, ...]:
    """入mods->轉YscbModule->回tuple|拋錯"""
    if isinstance(modules, (str, bytes, bytearray, memoryview)) or not isinstance(modules, Sequence):
        raise TypeError(f"modules must be a Sequence of Module or InMemoryModule, got {type(modules).__name__}")
    converted: list[YscbModule] = []
    for item in modules:
        if isinstance(item, (Module, InMemoryModule)):
            converted.append(item.to_yscb_module())
        else:
            raise TypeError(f"Expected Module or InMemoryModule instance, got {type(item).__name__}")
    return tuple(converted)


_CLIENT_SCALAR_VO_TYPES: tuple[type[object], ...] = (
    ModuleId,
    TaskId,
    EventId,
    HostPath,
    SemVer4,
    VersionConstraint,
    SemanticUri,
    SpaceId,
    SpacePath,
    SnapshotGen,
    EnvHash,
)


class _UnboundCoreRouteStubTask(BoundTask):
    """core佔位任務;存路由規格"""
    def __init__(self, spec: TaskRouteSpec) -> None:
        """入spec->綁唯讀規格->無"""
        self._spec = spec

    @property
    def task_id(self) -> TaskId:
        """入()->回TaskId"""
        return self._spec.task_id

    @property
    def route_spec(self) -> TaskRouteSpec:
        """入()->回TaskRouteSpec"""
        return self._spec

    @property
    def interactive_tty(self) -> bool:
        """入()->回TTY bool"""
        return self._spec.interactive_tty

    def map_subscription_batch(
        self,
        event_id: EventId,
        raw_payloads: Sequence[JsonObject],
    ) -> tuple[bool, JsonObject]:
        """入id/batch->直通->回True與{}"""
        _ = (self, event_id, raw_payloads)
        return (True, {})

    def execute_encoded(self, raw_input: JsonObject, ctx: TaskContext) -> JsonValue:
        """入in/ctx->冷執行攔截->拋YscbError"""
        _ = (raw_input, ctx)
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            "Cold execution of built-in 'core.*' tasks requires importing 'core.surface.bootstrap' first.",
            remediation="Import 'core.surface.bootstrap' before instantiating YscbClient, or start the workspace daemon.",
            source_task=str(self._spec.task_id),
        )


@dataclasses.dataclass(slots=True)
class _CachedPeerChildEntry:
    """子池快取項;slots存派發器與指紋"""
    dispatcher: RuntimeDispatcher
    peer_ctx: _LazySdkWorkspaceContext
    closers: list[Callable[[], None]]
    mods_token: str
    cfg_token: str
    core_bound: bool = False


class _FallbackSdkChildDispatcherPool:
    """子派發池;RLock護_children/_retired"""
    def __init__(self, workspace_root: HostPath, use_rpc: bool) -> None:
        """入root/rpc->建RLock與池->無"""
        self._parent_root = workspace_root
        self._use_rpc = use_rpc
        self._lock = threading.RLock()
        self._closed = False
        self._children: dict[str, _CachedPeerChildEntry] = {}
        self._retired: list[_CachedPeerChildEntry] = []

    def resolve_child(self, peer_ws: HostPath) -> RuntimeDispatcher:
        """入ws->依指紋複用或建->回派發器|拋錯"""
        disc_host, disc_store = _discover_initialized_host_context(peer_ws)
        if disc_host is None or disc_store is None:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Target peer workspace '{peer_ws}' is not an initialized YSCB workspace.",
            )
        cur_mods_tok, cur_cfg_tok = _compute_sdk_disk_tokens(peer_ws, disc_host)
        key = peer_ws.comparison_key
        with self._lock:
            if self._closed:
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "SDK child workspace dispatcher pool is closed.")
            existing = self._children.get(key)
            if existing is not None:
                if existing.mods_token == cur_mods_tok and (
                    existing.core_bound or _SdkBootstrapRegistry.resolve_core_session_factory() is None
                ):
                    if existing.cfg_token != cur_cfg_tok:
                        existing.peer_ctx.reload()
                        existing.dispatcher.reload_config_and_contributes(emit_event=False)
                        existing.cfg_token = cur_cfg_tok
                    return existing.dispatcher
                self._retired.append(existing)
                del self._children[key]

            peer_ctx = _LazySdkWorkspaceContext(peer_ws)
            peer_host = peer_ctx.host_dir or disc_host
            peer_cache = peer_ws.join(DEFAULT_CACHE_DIRNAME)
            closers: list[Callable[[], None]] = []
            in_mem: list[YscbModule] = []
            core_sess_factory = _SdkBootstrapRegistry.resolve_core_session_factory()
            core_bound = False
            core_handle: Optional[SdkCoreSessionHandle] = None
            if core_sess_factory is not None:
                built_core = core_sess_factory(peer_host, peer_ws)
                if built_core is not None:
                    if isinstance(built_core, SdkCoreSessionHandle) and isinstance(built_core.core_module, YscbModule):
                        core_handle = built_core
                        in_mem.append(built_core.core_module)
                        closers.append(built_core.close)
                        core_bound = True
                    else:
                        raise TypeError("SdkCoreSessionFactory must return an SdkCoreSessionHandle or None")
            if not core_bound:
                stub_routes = _load_disk_core_route_specs(peer_ws)
                if stub_routes:
                    in_mem.append(_UnboundCoreRouteStubModule(stub_routes))
            conn_cfg = DaemonConnectionConfig(
                enabled=self._use_rpc,
                auto_spawn=False,
                strict_hot_dispatch=False,
            )
            opts = DispatcherHostOptions(
                in_memory_modules=tuple(in_mem),
                config_view=peer_ctx,
                connection_config=conn_cfg,
                child_dispatcher_factory=self.resolve_child,
                peer_cache_dir_resolver=lambda p: p.join(DEFAULT_CACHE_DIRNAME),
                owns_child_dispatchers=False,
                is_managed_child=True,
                module_services_factory=peer_ctx.resolve_module_services,
                worker_host_dir=peer_host,
                on_post_call_sync=(core_handle.flush_post_call if core_handle is not None else None),
            )
            try:
                disp = RuntimeDispatcher(
                    workspace_root=peer_ws,
                    cache_dir=peer_cache,
                    module_provider=_SdkWorkspaceModuleProvider(peer_ws, frozenset(), host_dir=peer_host),
                    options=opts,
                )
            except BaseException:
                for fn in reversed(closers):
                    try:
                        fn()
                    except (OSError, YscbError, RuntimeError):
                        pass
                raise
            if core_handle is not None and core_handle.bind_dispatcher is not None:
                disp_ref = weakref.ref(disp)

                def _bind_peer_child(peer_disp: object) -> None:
                    owner_disp = disp_ref()
                    if owner_disp is not None:
                        owner_disp.bind_peer_dispatcher(peer_disp)

                core_handle.bind_dispatcher(_bind_peer_child)
            entry = _CachedPeerChildEntry(
                dispatcher=disp,
                peer_ctx=peer_ctx,
                closers=closers,
                mods_token=cur_mods_tok,
                cfg_token=cur_cfg_tok,
                core_bound=core_bound,
            )
            self._children[key] = entry
            return disp

    def close(self) -> None:
        """入()->鎖關子池->無"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            items = [*self._children.values(), *self._retired]
            self._children.clear()
            self._retired.clear()
        errors: list[str] = []
        for entry in items:
            try:
                errs = entry.dispatcher.shutdown()
                errors.extend(err.message for err in errs)
            except (OSError, YscbError, RuntimeError) as exc:
                errors.append(str(exc))
            for fn in reversed(entry.closers):
                try:
                    fn()
                except (OSError, YscbError, RuntimeError) as exc:
                    errors.append(str(exc))
        if errors:
            raise YscbError(ErrorCode.TEARDOWN_ERROR, f"SDK child dispatcher pool close failed: {'; '.join(errors)}")


class _UnboundCoreRouteStubModule(YscbModule):
    """core佔位模組;存唯讀任務tuple"""
    def __init__(self, specs: Sequence[TaskRouteSpec]) -> None:
        """入specs->建任務tuple->無"""
        self._bound = tuple(_UnboundCoreRouteStubTask(s) for s in specs)

    @property
    def module_id(self) -> ModuleId:
        """入()->回CORE_MODULE_ID"""
        return CORE_MODULE_ID

    def tasks(self) -> Sequence[BoundTask]:
        """入()->回任務Sequence"""
        return self._bound


def _load_disk_core_route_specs(workspace_root: HostPath) -> tuple[TaskRouteSpec, ...]:
    """入root->讀core索引->回tuple"""
    ws_path = workspace_root.path
    if _has_forbidden_symlink_in_path(ws_path) or not ws_path.is_dir():
        return ()
    core_idx = ws_path / MODULES_DIRNAME / CORE_MODULE_ID.value / "tasks.index.json"
    return _parse_indexed_route_specs(core_idx, CORE_MODULE_ID)


def _encode_call_input(req: object) -> JsonObject:
    """入req->編DTO/dict拒VO->回dict|拋錯"""
    if req is None:
        return {}
    if isinstance(req, Mapping):
        return clone_strict_json_object(req)
    if isinstance(req, _CLIENT_SCALAR_VO_TYPES):
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"YscbClient.call req must encode as a JSON object (None, Mapping, or request @dataclass DTO), got scalar value object {type(req).__name__}",
        )
    if dataclasses.is_dataclass(req) and not isinstance(req, type):
        return DataclassCodec.encode_object(req)
    raise YscbError(
        ErrorCode.CODEC_VALIDATION_FAILED,
        f"YscbClient.call req must be None, Mapping, or dataclass instance, got {type(req).__name__}",
    )


class _ConnectContext:
    """RPC之TLS容器;以ClassVar雙檢鎖惰性初始化，避免類別定義期建立可變狀態。"""

    _STATE: ClassVar[Optional[threading.local]] = None
    _INIT_LOCK: ClassVar[threading.Lock] = threading.Lock()

    @classmethod
    def _ensure_local(cls) -> threading.local:
        """入()->雙檢鎖建TLS->回local"""
        if cls._STATE is None:
            with cls._INIT_LOCK:
                if cls._STATE is None:
                    cls._STATE = threading.local()
        return cls._STATE

    @classmethod
    def begin_connect(cls) -> bool:
        """入()->設use_rpc=True->回bool"""
        tls = cls._ensure_local()
        try:
            prev = bool(tls.use_rpc)
        except AttributeError:
            prev = False
        tls.use_rpc = True
        return prev

    @classmethod
    def end_connect(cls, prev: bool) -> None:
        """入prev->還原use_rpc->無"""
        cls._ensure_local().use_rpc = prev

    @classmethod
    def is_connect_active(cls) -> bool:
        """入()->讀use_rpc->回bool"""
        tls = cls._ensure_local()
        try:
            return bool(tls.use_rpc)
        except AttributeError:
            return False


_COLD_CORE_CONFIG_SPACE_TASKS: Final[frozenset[str]] = frozenset(
    {
        "core.config.set",
        "core.config.unset",
        "core.config.reload",
        "core.config.on_changed",
        "core.space.set_dynamic",
        "core.space.clear_dynamic",
    }
)


def _feed_stat_token(update_fn: Callable[[bytes], object], tag: str, target: Path) -> None:
    """入fn/tag/p->stat入雜湊->無"""
    if _is_symlink_or_reparse_path(target):
        return
    try:
        st = os.lstat(target)
    except OSError:
        return
    if stat.S_ISREG(st.st_mode):
        update_fn(f"{tag}:{st.st_mtime_ns}:{st.st_size}\n".encode("utf-8"))


def _feed_json_tree_token(update_fn: Callable[[bytes], object], tag: str, root_dir: Path) -> None:
    """入fn/tag/dir->掃JSON入雜湊->無"""
    if _is_symlink_or_reparse_path(root_dir) or not root_dir.is_dir():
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
            if _is_symlink_or_reparse_path(ent_p):
                continue
            try:
                if ent.is_dir(follow_symlinks=False):
                    stack.append((f"{cur_tag}/{ent.name}", ent_p))
                elif ent.name.endswith(".json") and ent.is_file(follow_symlinks=False):
                    fst = ent.stat(follow_symlinks=False)
                    update_fn(f"{cur_tag}/{ent.name}:{fst.st_mtime_ns}:{fst.st_size}\n".encode("utf-8"))
            except OSError:
                continue


def _compute_sdk_disk_tokens(
    workspace_root: HostPath,
    bound_host_dir: Optional[HostPath],
) -> tuple[str, str]:
    """入root/host->算模組與組態指紋->回雙str"""
    ws_p = workspace_root.path
    if _has_forbidden_symlink_in_path(ws_p) or _is_symlink_or_reparse_path(ws_p):
        return ("", "")
    mods_h = hashlib.sha256()
    cfg_h = hashlib.sha256()
    cand_hosts: list[Path] = []
    if bound_host_dir is not None:
        cand_hosts.append(bound_host_dir.path)
    else:
        disc_host, _disc_store = _discover_initialized_host_context(workspace_root)
        if disc_host is not None:
            cand_hosts.append(disc_host.path)
        else:
            anc = ws_p
            for _ in range(64):
                if _has_forbidden_symlink_in_path(anc) or _is_symlink_or_reparse_path(anc):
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
    if not _is_symlink_or_reparse_path(mods_dir) and mods_dir.is_dir():
        try:
            with os.scandir(mods_dir) as it:
                mod_ents = sorted(it, key=lambda e: e.name)
        except OSError:
            mod_ents = []
        for me in mod_ents:
            if me.name.startswith(".") or me.is_symlink():
                continue
            mp = mods_dir / me.name
            if _is_symlink_or_reparse_path(mp):
                continue
            _feed_stat_token(mods_h.update, f"mf:{me.name}", mp / "manifest.json")
            _feed_stat_token(mods_h.update, f"ti:{me.name}", mp / "tasks.index.json")
            _feed_json_tree_token(cfg_h.update, f"contrib:{me.name}", mp / "contributes")
    venvs_dir = ws_p / ".venv"
    if not _is_symlink_or_reparse_path(venvs_dir) and venvs_dir.is_dir():
        try:
            with os.scandir(venvs_dir) as vit:
                venv_ents = sorted(vit, key=lambda e: e.name)
        except OSError:
            venv_ents = []
        for ve in venv_ents:
            if ve.name.startswith(".") or ve.is_symlink():
                continue
            vp = venvs_dir / ve.name
            if _is_symlink_or_reparse_path(vp):
                continue
            _feed_stat_token(mods_h.update, f"vm:{ve.name}", vp / ".yscb_env_meta.json")
            _feed_stat_token(mods_h.update, f"vc:{ve.name}", vp / "pyvenv.cfg")
    _feed_json_tree_token(cfg_h.update, "cfg", ws_p / "config")
    _feed_json_tree_token(cfg_h.update, "lcfg", ws_p / "config.local")
    sp_base = ws_p / "storage.local" / "core" / "space"
    if not _is_symlink_or_reparse_path(sp_base):
        for db_name in ("state.db", "state.db-wal", "state.db-shm"):
            _feed_stat_token(cfg_h.update, f"sp:{db_name}", sp_base / db_name)
    return (mods_h.hexdigest()[:24], cfg_h.hexdigest()[:24])


def _extract_sdk_live_extension_specs(
    user_modules: Sequence[YscbModule],
) -> dict[ModuleId, Sequence[ExtensionPointSpec[object]]]:
    """入mods->收擴充點->回dict"""
    specs: dict[ModuleId, Sequence[ExtensionPointSpec[object]]] = {
        CORE_MODULE_ID: core_builtin_extension_points(),
    }
    for mod in user_modules:
        _cfg_cls, eps = lookup_compiled_module_contracts(mod)
        if eps:
            specs[mod.module_id] = eps
    return specs


class _LazySdkWorkspaceContext(ConfigViewPort):
    """延遲組態橋接;RLock護ConfigStore/聚合器"""

    def __init__(
        self,
        workspace_root: HostPath,
        *,
        live_specs: Optional[Mapping[ModuleId, Sequence[ExtensionPointSpec[object]]]] = None,
    ) -> None:
        """入root/specs->建RLock試綁->無"""
        self._workspace_root = workspace_root
        self._live_specs: dict[ModuleId, Sequence[ExtensionPointSpec[object]]] = (
            dict(live_specs) if live_specs is not None else {CORE_MODULE_ID: core_builtin_extension_points()}
        )
        self._lock = threading.RLock()
        self._host_dir: Optional[HostPath] = None
        self._config_store: Optional[ConfigStore] = None
        self._contributes: Optional[ContributesAggregator] = None
        self._svc_factory: Optional[Callable[[ModuleId], ModuleRuntimeServices]] = None
        _ = self._ensure_bound_locked()

    def _discover_filtered_manifests_locked(self) -> tuple[ModuleManifest, ...]:
        """入()/鎖->濾白名單清單->回tuple"""
        raw_mfs = discover_installed_manifests_map(self._workspace_root)
        user_mids = frozenset(self._live_specs.keys()) | {CORE_MODULE_ID}
        if self._host_dir is not None:
            extracted = _extract_sdk_registered_mids_strict(self._host_dir, self._workspace_root)
            allowed = (extracted if extracted is not None else frozenset({CORE_MODULE_ID})) | user_mids
            return tuple(mf for mid, mf in raw_mfs.items() if mid in allowed)
        for chk_dir in (
            self._workspace_root.path,
            *( [self._workspace_root.path.parent] if self._workspace_root.path.name == ".yscb" else [] ),
        ):
            cand_cfg = chk_dir / "yscb.config.json"
            if cand_cfg.is_file() and not _is_symlink_or_reparse_path(cand_cfg):
                return tuple(mf for mid, mf in raw_mfs.items() if mid in user_mids)
        return tuple(raw_mfs.values())

    def _build_contributes_aggregator_locked(self) -> ContributesAggregator:
        """入()/鎖->建聚合器->回聚合器"""
        manifests = self._discover_filtered_manifests_locked()
        auth_ro: dict[str, frozenset[str]] = {}
        if self._config_store is not None:
            acc_pol = resolve_vfs_access_policy(self._config_store)
            for mid, schs in acc_pol.extra_writable_schemes.items():
                filtered = schs - _NON_READONLY_SPACE_GRANT_SCHEMES
                if filtered:
                    auth_ro[mid.value] = filtered
        return ContributesAggregator(
            yscb_root=self._workspace_root,
            manifests=manifests,
            live_specs=self._live_specs,
            authorized_readonly_schemes=auth_ro,
        )

    def _ensure_bound_locked(self) -> Optional[ConfigStore]:
        """入()/鎖->惰性綁store->回store|None"""
        if self._host_dir is not None and not (self._host_dir.path / "yscb.config.json").is_file():
            self._host_dir = None
            self._config_store = None
            self._contributes = None
            self._svc_factory = None
        if self._config_store is None:
            disc_host, disc_cfg = _discover_initialized_host_context(self._workspace_root)
            if disc_host is not None and disc_cfg is not None:
                self._host_dir = disc_host
                self._config_store = disc_cfg
                agg = self._build_contributes_aggregator_locked()
                self._contributes = agg
                self._svc_factory = build_workspace_module_services_factory(
                    disc_host,
                    self._workspace_root,
                    config_store=disc_cfg,
                    contributes_aggregator=agg,
                )
        return self._config_store

    @property
    def host_dir(self) -> Optional[HostPath]:
        """入()->鎖同步->回HostPath|None"""
        with self._lock:
            _ = self._ensure_bound_locked()
            return self._host_dir

    def get_module_value(self, module_id: ModuleId, dotted_key: str, default: JsonValue = None) -> JsonValue:
        """入id/k/dflt->鎖查值->回JsonValue"""
        with self._lock:
            cfg = self._ensure_bound_locked()
        return default if cfg is None else cfg.get_module_value(module_id, dotted_key, default=default)

    def fingerprint(self) -> str:
        """入()->鎖取指紋->回str"""
        with self._lock:
            cfg = self._ensure_bound_locked()
        return "" if cfg is None else cfg.fingerprint()

    def reload(self) -> None:
        """入()->鎖重載store/聚合器->無"""
        with self._lock:
            cfg = self._ensure_bound_locked()
            if cfg is not None and self._host_dir is not None:
                cfg.reload()
                agg = self._build_contributes_aggregator_locked()
                self._contributes = agg
                self._svc_factory = build_workspace_module_services_factory(
                    self._host_dir,
                    self._workspace_root,
                    config_store=cfg,
                    contributes_aggregator=agg,
                )
            else:
                self._contributes = None

    def resolve_module_services(self, module_id: ModuleId) -> ModuleRuntimeServices:
        """入id->取綁定或預設服務->回服務"""
        with self._lock:
            _ = self._ensure_bound_locked()
            fac = self._svc_factory
        if fac is not None:
            return fac(module_id)
        base_svcs = build_default_module_services(self._workspace_root, module_id)
        ws_root = self._workspace_root
        live_specs = self._live_specs

        def _load_uninit_contrib() -> AggregatedContributes:
            with self._lock:
                manifests = self._discover_filtered_manifests_locked()
            agg = ContributesAggregator(
                yscb_root=ws_root,
                manifests=manifests,
                live_specs=live_specs,
            )
            return agg.aggregate(module_id)

        return dataclasses.replace(base_svcs, contributes_loader=_load_uninit_contrib)


_TRUTHY_SDK_ENV_VALUES: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
_PROGRESS_EVENT_KEYS: Final[frozenset[str]] = frozenset({"phase", "completed", "total", "message"})


def _build_sdk_flight_log_config(config_view: ConfigViewPort) -> FlightLogConfig:
    """入view->解碼observability->回組態"""
    try:
        raw_obs = config_view.get_module_value(CORE_MODULE_ID, "observability", None)
    except (OSError, ValueError, YscbError):
        return FlightLogConfig()
    if isinstance(raw_obs, Mapping):
        try:
            return DataclassCodec.decode(FlightLogConfig, raw_obs)
        except (ValueError, TypeError, KeyError, YscbError):
            return FlightLogConfig()
    return FlightLogConfig()


@dataclasses.dataclass(frozen=True, slots=True)
class _DispatcherBundle:
    """派發束DTO;存dispatcher/closers"""
    dispatcher: RuntimeDispatcher
    closers: list[Callable[[], None]]
    post_syncs: list[Callable[[], None]]
    core_bound: bool
    child_factory_bound: bool
    stub_routes: tuple[TaskRouteSpec, ...]


class YscbClient:
    """SDK客戶端;雙鎖護熱重綁、租約與關閉"""

    def __init__(
        self,
        workspace_root: HostPath,
        *,
        modules: Sequence[Module | InMemoryModule] = (),
    ) -> None:
        """入root/mods->建RPC與束->無|拋錯"""
        if not isinstance(workspace_root, HostPath):
            raise TypeError(f"workspace_root must be HostPath, got {type(workspace_root).__name__}")
        user_modules = _coerce_yscb_modules(modules)
        self._user_modules: tuple[YscbModule, ...] = user_modules
        self._has_user_core_module = any(m.module_id == CORE_MODULE_ID for m in user_modules)
        self._workspace_root = workspace_root
        self._owned_closers: list[Callable[[], None]] = []
        self._post_call_syncs: list[Callable[[], None]] = []
        self._core_session_bound: bool = False
        self._bound_core_stub_routes: tuple[TaskRouteSpec, ...] = ()
        cache_dir = workspace_root.join(DEFAULT_CACHE_DIRNAME)
        self._cache_dir = cache_dir
        use_rpc = _ConnectContext.is_connect_active()
        self._use_rpc = use_rpc
        self._rpc_session: Optional[PersistentRpcSession] = (
            PersistentRpcSession(cache_dir=cache_dir, workspace_root=workspace_root) if use_rpc else None
        )
        self._lazy_ws_ctx = _LazySdkWorkspaceContext(workspace_root, live_specs=_extract_sdk_live_extension_specs(user_modules))
        disc_host = self._lazy_ws_ctx.host_dir
        self._bound_host_dir: Optional[HostPath] = disc_host
        try:
            bundle = self._create_dispatcher_bundle(disc_host)
        except BaseException:
            if self._rpc_session is not None:
                self._rpc_session.close()
            raise
        self._dispatcher = bundle.dispatcher
        self._owned_closers = bundle.closers
        self._post_call_syncs = bundle.post_syncs
        self._core_session_bound = bundle.core_bound
        self._child_factory_bound = bundle.child_factory_bound
        self._bound_core_stub_routes = bundle.stub_routes
        self._late_core_bundle: Optional[_DispatcherBundle] = None
        self._retired_bundles: list[_DispatcherBundle] = []
        self._lifecycle_cond = threading.Condition()
        self._closing = False
        self._closed = False
        self._in_flight_calls = 0
        self._active_call_threads: dict[int, int] = {}
        self._active_call_trees: dict[str, int] = {}
        self._disk_sync_lock = threading.RLock()
        self._last_mods_token, self._last_cfg_token = _compute_sdk_disk_tokens(
            workspace_root,
            disc_host,
        )

    def _create_dispatcher_bundle(
        self,
        disc_host: Optional[HostPath],
    ) -> _DispatcherBundle:
        """入host->組core/日誌/子池/派發器->回束"""
        closers: list[Callable[[], None]] = []
        post_syncs: list[Callable[[], None]] = []
        all_in_mem: list[YscbModule] = list(self._user_modules)
        core_bound = False
        child_factory_bound = False
        stub_routes: tuple[TaskRouteSpec, ...] = ()
        core_handle: Optional[SdkCoreSessionHandle] = None
        try:
            if not any(m.module_id == CORE_MODULE_ID for m in all_in_mem):
                core_sess_factory = _SdkBootstrapRegistry.resolve_core_session_factory()
                if core_sess_factory is not None:
                    built_core = core_sess_factory(disc_host or self._workspace_root, self._workspace_root)
                    if built_core is not None:
                        if not isinstance(built_core, SdkCoreSessionHandle) or not isinstance(
                            built_core.core_module, YscbModule
                        ):
                            raise TypeError("SdkCoreSessionFactory must return an SdkCoreSessionHandle or None")
                        core_handle = built_core
                        all_in_mem.insert(0, built_core.core_module)
                        closers.append(built_core.close)
                        if built_core.flush_post_call is not None:
                            post_syncs.append(built_core.flush_post_call)
                        if built_core.bind_modules is not None and self._user_modules:
                            built_core.bind_modules(self._user_modules)
                        core_bound = True
                if not core_bound:
                    stub_routes = _load_disk_core_route_specs(self._workspace_root)
                    if stub_routes:
                        all_in_mem.insert(0, _UnboundCoreRouteStubModule(stub_routes))

            yscb_modules = tuple(all_in_mem)
            flight_router: Optional[FlightLogRouter] = None
            if (
                disc_host is not None
                and not _has_forbidden_symlink_in_path(self._cache_dir.path)
                and not _is_symlink_or_reparse_path(self._cache_dir.path)
            ):
                flight_router = FlightLogRouter(
                    self._cache_dir.join("logs"),
                    config=_build_sdk_flight_log_config(self._lazy_ws_ctx),
                    env=read_flight_log_env(),
                )
                closers.append(flight_router.close)
            child_disp_fn: Optional[Callable[[HostPath], RuntimeDispatcher]] = None
            child_pool_factory = _SdkBootstrapRegistry.resolve_child_dispatcher_factory()
            if child_pool_factory is not None:
                built_child_pool = child_pool_factory(disc_host, self._workspace_root)
                if built_child_pool is not None:
                    raw_child_fn, child_closer = built_child_pool
                    closers.append(child_closer)
                    child_disp_fn = cast(Callable[[HostPath], RuntimeDispatcher], raw_child_fn)
                    child_factory_bound = True
            if child_disp_fn is None:
                fb_pool = _FallbackSdkChildDispatcherPool(self._workspace_root, self._use_rpc)
                closers.append(fb_pool.close)
                child_disp_fn = fb_pool.resolve_child
            conn_cfg = DaemonConnectionConfig(
                enabled=self._use_rpc,
                auto_spawn=False,
                strict_hot_dispatch=False,
            )
            options = DispatcherHostOptions(
                config_view=self._lazy_ws_ctx,
                connection_config=conn_cfg,
                persistent_rpc_session=self._rpc_session,
                child_dispatcher_factory=child_disp_fn,
                peer_cache_dir_resolver=(
                    (lambda peer_ws: peer_ws.join(DEFAULT_CACHE_DIRNAME)) if child_disp_fn is not None else None
                ),
                owns_child_dispatchers=False,
                in_memory_modules=yscb_modules,
                module_services_factory=self._lazy_ws_ctx.resolve_module_services,
                worker_host_dir=disc_host,
                flight_log_router=flight_router,
                on_post_call_sync=(core_handle.flush_post_call if core_handle is not None else None),
            )
            in_mem_ids = frozenset(m.module_id for m in yscb_modules)
            disp = RuntimeDispatcher(
                workspace_root=self._workspace_root,
                cache_dir=self._cache_dir,
                module_provider=_SdkWorkspaceModuleProvider(self._workspace_root, in_mem_ids, host_dir=disc_host),
                options=options,
            )
            if core_handle is not None and core_handle.bind_dispatcher is not None:
                disp_ref = weakref.ref(disp)

                def _bind_peer_disp(peer_disp: object) -> None:
                    owner_disp = disp_ref()
                    if owner_disp is not None:
                        owner_disp.bind_peer_dispatcher(peer_disp)

                core_handle.bind_dispatcher(_bind_peer_disp)
            return _DispatcherBundle(disp, closers, post_syncs, core_bound, child_factory_bound, stub_routes)
        except BaseException:
            for closer in reversed(closers):
                try:
                    closer()
                except (OSError, YscbError, RuntimeError):
                    pass
            raise

    def _rebind_dispatcher_host_locked(self, new_host: Optional[HostPath]) -> None:
        """入host/鎖->換新束關舊束->無"""
        bundle = self._create_dispatcher_bundle(new_host)
        old_disp = self._dispatcher
        old_closers = list(self._owned_closers)
        extra_retired: list[_DispatcherBundle] = list(self._retired_bundles)
        self._retired_bundles.clear()
        if self._late_core_bundle is not None:
            extra_retired.append(self._late_core_bundle)
            self._late_core_bundle = None
        self._dispatcher = bundle.dispatcher
        self._owned_closers = bundle.closers
        self._post_call_syncs = bundle.post_syncs
        self._core_session_bound = bundle.core_bound
        self._child_factory_bound = bundle.child_factory_bound
        self._bound_core_stub_routes = bundle.stub_routes
        self._bound_host_dir = new_host
        try:
            old_disp.shutdown()
        finally:
            for closer in reversed(old_closers):
                try:
                    closer()
                except (OSError, YscbError, RuntimeError):
                    pass
            for rb in extra_retired:
                try:
                    rb.dispatcher.shutdown()
                except (OSError, YscbError, RuntimeError):
                    pass
                for rc in reversed(rb.closers):
                    try:
                        rc()
                    except (OSError, YscbError, RuntimeError):
                        pass

    @classmethod
    def local(
        cls,
        workspace_root: HostPath,
        *modules: Module | InMemoryModule,
    ) -> YscbClient:
        """入root/mods->建本地Client->回YscbClient"""
        return cls(workspace_root, modules=modules)

    @classmethod
    def connect(cls, workspace_root: HostPath) -> YscbClient:
        """入root->啟RPC建Client->回YscbClient"""
        prev = _ConnectContext.begin_connect()
        try:
            return cls(workspace_root)
        finally:
            _ConnectContext.end_connect(prev)

    @overload
    def call(
        self,
        task_id: TaskRef[Empty, TOut],
        req: Optional[Empty] = None,
        *,
        cwd: Optional[HostPath] = None,
        env: Optional[Mapping[str, str]] = None,
        force_cold: bool = False,
        cancel_token: Optional[CancellationToken] = None,
        approval_scope: frozenset[TaskId] = frozenset(),
        on_progress: Optional[Callable[[ProgressEvent], None]] = None,
    ) -> TaskOutcome[TOut]: ...

    @overload
    def call(
        self,
        task_id: TaskRef[TIn, TOut],
        req: TIn,
        *,
        cwd: Optional[HostPath] = None,
        env: Optional[Mapping[str, str]] = None,
        force_cold: bool = False,
        cancel_token: Optional[CancellationToken] = None,
        approval_scope: frozenset[TaskId] = frozenset(),
        on_progress: Optional[Callable[[ProgressEvent], None]] = None,
    ) -> TaskOutcome[TOut]: ...

    @overload
    def call(
        self,
        task_id: TaskId | str,
        req: object = None,
        *,
        output_type: type[TOut],
        cwd: Optional[HostPath] = None,
        env: Optional[Mapping[str, str]] = None,
        force_cold: bool = False,
        cancel_token: Optional[CancellationToken] = None,
        approval_scope: frozenset[TaskId] = frozenset(),
        on_progress: Optional[Callable[[ProgressEvent], None]] = None,
    ) -> TaskOutcome[TOut]: ...

    @overload
    def call(
        self,
        task_id: TaskId | str,
        req: object = None,
        *,
        output_type: None = None,
        cwd: Optional[HostPath] = None,
        env: Optional[Mapping[str, str]] = None,
        force_cold: bool = False,
        cancel_token: Optional[CancellationToken] = None,
        approval_scope: frozenset[TaskId] = frozenset(),
        on_progress: Optional[Callable[[ProgressEvent], None]] = None,
    ) -> TaskOutcome[JsonValue]: ...

    def call(
        self,
        task_id: TaskRef[TIn, TOut] | TaskId | str,
        req: object = None,
        *,
        output_type: Optional[type[TOut]] = None,
        cwd: Optional[HostPath] = None,
        env: Optional[Mapping[str, str]] = None,
        force_cold: bool = False,
        cancel_token: Optional[CancellationToken] = None,
        approval_scope: frozenset[TaskId] = frozenset(),
        on_progress: Optional[Callable[[ProgressEvent], None]] = None,
    ) -> TaskOutcome[TOut] | TaskOutcome[JsonValue]:
        """入id/req->持租約派發->回TaskOutcome|拋錯"""
        ident = threading.get_ident()
        call_tree_id = resolve_active_call_tree_id() or f"sdk-{uuid.uuid4().hex}"
        with self._lifecycle_cond:
            if self._closed or self._closing:
                raise YscbError(ErrorCode.TEARDOWN_ERROR, "YscbClient is already closed")
            self._in_flight_calls += 1
            self._active_call_threads[ident] = self._active_call_threads.get(ident, 0) + 1
            self._active_call_trees[call_tree_id] = self._active_call_trees.get(call_tree_id, 0) + 1
        try:
            return self._execute_call_under_lease(
                task_id,
                req,
                call_tree_id=call_tree_id,
                output_type=output_type,
                cwd=cwd,
                env=env,
                force_cold=force_cold,
                cancel_token=cancel_token,
                approval_scope=approval_scope,
                on_progress=on_progress,
            )
        finally:
            with self._lifecycle_cond:
                rem = self._active_call_threads.get(ident, 1) - 1
                if rem <= 0:
                    self._active_call_threads.pop(ident, None)
                else:
                    self._active_call_threads[ident] = rem
                rem_ct = self._active_call_trees.get(call_tree_id, 1) - 1
                if rem_ct <= 0:
                    self._active_call_trees.pop(call_tree_id, None)
                else:
                    self._active_call_trees[call_tree_id] = rem_ct
                self._in_flight_calls -= 1
                if self._in_flight_calls <= 0:
                    self._lifecycle_cond.notify_all()

    def _execute_call_under_lease(
        self,
        task_id: TaskRef[TIn, TOut] | TaskId | str,
        req: object,
        *,
        call_tree_id: str,
        output_type: Optional[type[TOut]],
        cwd: Optional[HostPath],
        env: Optional[Mapping[str, str]],
        force_cold: bool,
        cancel_token: Optional[CancellationToken],
        approval_scope: frozenset[TaskId],
        on_progress: Optional[Callable[[ProgressEvent], None]],
    ) -> TaskOutcome[TOut] | TaskOutcome[JsonValue]:
        """入req/租約->同步磁碟並invoke->回TaskOutcome"""
        eff_output_type: Optional[type[object]] = output_type
        if isinstance(task_id, TaskRef):
            tid = task_id.task_id
            if output_type is not None and output_type != task_id.output_type:
                return TaskOutcome(
                    ok=False,
                    error=ErrorDetail(
                        ErrorCode.CODEC_VALIDATION_FAILED,
                        f"Conflicting output_type {output_type!r} for TaskRef '{tid}' expecting {task_id.output_type!r}.",
                        source_task=str(tid),
                    ),
                )
            eff_output_type = task_id.output_type
            if req is None:
                if task_id.input_type is Empty:
                    encoded_input: JsonObject = {}
                else:
                    return TaskOutcome(
                        ok=False,
                        error=ErrorDetail(
                            ErrorCode.CODEC_VALIDATION_FAILED,
                            f"TaskRef '{tid}' requires input of type {task_id.input_type!r}.",
                            source_task=str(tid),
                        ),
                    )
            else:
                try:
                    encoded_input = DataclassCodec.encode_object(req, expected_type=task_id.input_type)
                except YscbError as exc:
                    return TaskOutcome(ok=False, error=exc.detail.with_fallback_task(str(tid)))
        else:
            tid = task_id if isinstance(task_id, TaskId) else TaskId(require_pure_str(task_id, "task_id", non_empty=True))
            encoded_input = _encode_call_input(req)
        if cwd is not None and not isinstance(cwd, HostPath):
            raise TypeError(f"cwd must be HostPath or None, got {type(cwd).__name__}")
        if env is not None and not isinstance(env, Mapping):
            raise TypeError(f"env must be Mapping[str, str] or None, got {type(env).__name__}")
        clean_env: dict[str, str] = (
            {
                require_pure_str(k, "env key", non_empty=True): require_pure_str(v, "env value")
                for k, v in env.items()
            }
            if env is not None
            else {}
        )
        if isinstance(approval_scope, (str, bytes, bytearray, memoryview)) or not isinstance(
            approval_scope, (set, frozenset, Sequence)
        ):
            raise TypeError("approval_scope must be a frozenset of TaskId")
        policy = (
            ClientRoutingPolicy.FORCE_COLD
            if require_pure_bool(force_cold, "force_cold")
            else ClientRoutingPolicy.AUTO_NO_SPAWN
        )
        scope = frozenset(
            item if isinstance(item, TaskId) else TaskId(require_pure_str(item, "approval_scope item", non_empty=True))
            for item in approval_scope
        )
        progress_cb: Optional[Callable[[JsonObject], None]] = None
        if on_progress is not None:
            if not callable(on_progress):
                raise TypeError("on_progress must be callable or None")

            def _forward_progress(payload: JsonObject) -> None:
                filtered: dict[str, JsonValue] = {
                    k: v for k, v in payload.items() if k in _PROGRESS_EVENT_KEYS
                }
                decoded = DataclassCodec.decode(ProgressEvent, filtered)
                if isinstance(decoded, ProgressEvent):
                    on_progress(decoded)

            progress_cb = _forward_progress
        raw_env_pm: Optional[str] = None
        for ek, ev in clean_env.items():
            if ek.upper() == "YSCB_PROFILE_MEM":
                raw_env_pm = ev
        eff_profile_mem = (
            raw_env_pm.strip().lower() in _TRUTHY_SDK_ENV_VALUES
            if raw_env_pm is not None
            else is_public_env_truthy("YSCB_PROFILE_MEM")
        )
        request = InvokeRequest(
            task_id=tid,
            raw_input=encoded_input,
            workspace_root=self._workspace_root,
            caller_cwd=cwd or self._workspace_root,
            caller_env=clean_env,
            caller_surface=CallerSurface.SDK,
            routing_policy=policy,
            approval_scope=scope,
            propagation=CallPropagationContext(call_tree_id=call_tree_id, profile_mem=eff_profile_mem),
            profile_mem=eff_profile_mem,
        )
        self._sync_local_state_from_disk(allow_module_unload=(self._current_in_flight_count() <= 1))
        active_disp = self._dispatcher
        active_syncs = self._post_call_syncs
        late_core_ready = (
            not self._core_session_bound
            and not self._has_user_core_module
            and _SdkBootstrapRegistry.resolve_core_session_factory() is not None
        )
        late_child_ready = (
            not self._child_factory_bound
            and _SdkBootstrapRegistry.resolve_child_dispatcher_factory() is not None
        )
        if late_core_ready or late_child_ready:
            with self._disk_sync_lock:
                still_needs_late = (
                    (not self._core_session_bound and not self._has_user_core_module)
                    or not self._child_factory_bound
                )
                if still_needs_late:
                    if self._late_core_bundle is None:
                        self._late_core_bundle = self._create_dispatcher_bundle(self._lazy_ws_ctx.host_dir)
                    active_disp = self._late_core_bundle.dispatcher
                    active_syncs = self._late_core_bundle.post_syncs
                else:
                    active_disp = self._dispatcher
                    active_syncs = self._post_call_syncs
        try:
            outcome = cast(
                TaskOutcome[TOut] | TaskOutcome[JsonValue],
                active_disp.invoke(
                    request,
                    output_type=eff_output_type,
                    cancel_token=cancel_token,
                    on_progress=progress_cb,
                ),
            )
        finally:
            for sync_fn in active_syncs:
                try:
                    sync_fn()
                except (OSError, YscbError, RuntimeError):
                    pass
        matched_route = (
            next((s for s in active_disp.list_route_specs() if s.task_id == tid), None)
            if (outcome.ok and tid.module_id == CORE_MODULE_ID)
            else None
        )
        explicit_mods = bool(matched_route is not None and matched_route.mutation_scope != SelfMutationScope.NONE)
        explicit_cfg = bool(outcome.ok and tid.value in _COLD_CORE_CONFIG_SPACE_TASKS)
        self._sync_local_state_from_disk(
            force_mods=explicit_mods,
            force_cfg=explicit_cfg,
            allow_module_unload=True,
        )
        return outcome

    def _current_in_flight_count(self) -> int:
        """入()->鎖讀在途數->回int"""
        with self._lifecycle_cond:
            return self._in_flight_calls

    def _sync_local_state_from_disk(
        self,
        *,
        force_mods: bool = False,
        force_cfg: bool = False,
        allow_module_unload: bool = True,
    ) -> None:
        """入flags->鎖依指紋重載重綁->無"""
        with self._disk_sync_lock:
            if force_mods:
                self._last_mods_token = ""
            if force_cfg:
                self._last_cfg_token = ""
            cur_host = self._lazy_ws_ctx.host_dir
            cur_mods, cur_cfg = _compute_sdk_disk_tokens(self._workspace_root, cur_host)
            host_changed = cur_host != self._bound_host_dir
            can_unload = allow_module_unload and (self._current_in_flight_count() <= 1)
            late_factory_ready = (
                (
                    not self._has_user_core_module
                    and not self._core_session_bound
                    and _SdkBootstrapRegistry.resolve_core_session_factory() is not None
                )
                or (
                    not self._child_factory_bound
                    and _SdkBootstrapRegistry.resolve_child_dispatcher_factory() is not None
                )
            )
            mods_dirty = host_changed or late_factory_ready or (cur_mods != self._last_mods_token)
            cfg_dirty = host_changed or (cur_cfg != self._last_cfg_token)
            if not mods_dirty and not cfg_dirty:
                return
            if host_changed and can_unload:
                self._lazy_ws_ctx.reload()
                self._rebind_dispatcher_host_locked(cur_host)
                refreshed_mods, refreshed_cfg = _compute_sdk_disk_tokens(
                    self._workspace_root,
                    self._lazy_ws_ctx.host_dir,
                )
                self._last_mods_token = refreshed_mods
                self._last_cfg_token = refreshed_cfg
                return
            if mods_dirty and can_unload:
                self._lazy_ws_ctx.reload()
                latest_host = self._lazy_ws_ctx.host_dir
                core_stub_stale = late_factory_ready or (
                    not self._has_user_core_module
                    and not self._core_session_bound
                    and _load_disk_core_route_specs(self._workspace_root) != self._bound_core_stub_routes
                )
                if latest_host != self._bound_host_dir or core_stub_stale:
                    self._rebind_dispatcher_host_locked(latest_host)
                else:
                    _ = self._dispatcher.reload_config_and_contributes(emit_event=False)
                    self._dispatcher.reload_affected_modules(frozenset())
                refreshed_mods, refreshed_cfg = _compute_sdk_disk_tokens(
                    self._workspace_root,
                    self._lazy_ws_ctx.host_dir,
                )
                self._last_mods_token = refreshed_mods
                self._last_cfg_token = refreshed_cfg
            elif mods_dirty or cfg_dirty:
                self._lazy_ws_ctx.reload()
                _ = self._dispatcher.reload_config_and_contributes(emit_event=False)
                _, refreshed_cfg = _compute_sdk_disk_tokens(
                    self._workspace_root,
                    self._lazy_ws_ctx.host_dir,
                )
                self._last_cfg_token = refreshed_cfg

    def close(self) -> None:
        """入()->拒重入等歸零LIFO關->無|拋錯"""
        ident = threading.get_ident()
        active_ct = resolve_active_call_tree_id()
        with self._lifecycle_cond:
            if ident in self._active_call_threads or (
                active_ct is not None and active_ct in self._active_call_trees
            ):
                raise YscbError(
                    ErrorCode.ILLEGAL_LOCK_REENTRANCY,
                    "Cannot close YscbClient reentrantly from an active call on the same thread.",
                )
            if self._closed:
                return
            if self._closing:
                while not self._closed:
                    self._lifecycle_cond.wait()
                return
            self._closing = True
            # Why: 拒重入等歸零防死鎖
            while self._in_flight_calls > 0:
                self._lifecycle_cond.wait()
            owned_closers = list(self._owned_closers)
            self._owned_closers.clear()
        errors: list[str] = []
        try:
            try:
                errs = self._dispatcher.shutdown()
                errors.extend(err.message for err in errs)
            except Exception as exc:
                errors.append(str(exc))
            extra_bundles: list[_DispatcherBundle] = list(self._retired_bundles)
            self._retired_bundles.clear()
            if self._late_core_bundle is not None:
                extra_bundles.append(self._late_core_bundle)
                self._late_core_bundle = None
            for eb in extra_bundles:
                try:
                    eb_errs = eb.dispatcher.shutdown()
                    errors.extend(err.message for err in eb_errs)
                except Exception as exc:
                    errors.append(str(exc))
                for ec in reversed(eb.closers):
                    try:
                        ec()
                    except Exception as exc:
                        errors.append(str(exc))
            for closer in reversed(owned_closers):
                try:
                    closer()
                except Exception as exc:
                    errors.append(str(exc))
            if self._rpc_session is not None:
                try:
                    self._rpc_session.close()
                except Exception as exc:
                    errors.append(str(exc))
        finally:
            with self._lifecycle_cond:
                self._closed = True
                self._lifecycle_cond.notify_all()
        if errors:
            raise YscbError(ErrorCode.TEARDOWN_ERROR, f"YscbClient close failed: {'; '.join(errors)}")

    def __enter__(self) -> YscbClient:
        """入()->進with->回YscbClient"""
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        """入exc->調close->無"""
        _ = (exc_type, exc_val, exc_tb)
        self.close()
