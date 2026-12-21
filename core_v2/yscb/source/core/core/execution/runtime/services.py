"""職責邊界：組裝對稱ModuleRuntimeServices與局部追蹤上下文；不管排程與鎖協調。
信任等級：磁碟樹、語系、URI與日誌屬不可信含敏輸入，拒連結護保留徑並遮機密。
並發不變量：單例與快取各持鎖，表面簽章剔二十毫秒內變動並拒連結與重解析點。
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import time
import stat
import inspect
import os
import threading
import types
from typing import Callable, ClassVar, Final, Iterator, Mapping, Optional, Sequence
import weakref

from core.execution.runtime.contracts import CORE_MODULE_ID, ConfigViewPort, ModuleRuntimeServices
from core.filesystem.fs import (
    has_symlink_raw_path,
    is_symlink_or_reparse,
    try_resolve_contained_subpath,
)
from core.filesystem.space import HashPolicy, SpaceRegistry, SpaceSpec
from core.filesystem.vfs import (
    AccessPolicy,
    MemoryVfsProvider,
    MountRule,
    PhysicalDirectoryProvider,
    ReadonlyPolicy,
    ScopedVfs,
    UriMountTable,
    VfsCapabilities,
    VfsHub,
    VfsProvider,
    build_standard_mount_rules,
)
from core.foundation import (
    DailyEventRecord,
    DataclassCodec,
    ErrorCode,
    FlightLogRouter,
    HostPath,
    JsonObject,
    MutableJsonObject,
    LocaleCatalog,
    LogLevel,
    LogRecord,
    LogRotator,
    ModuleId,
    NullProfiler,
    Profiler,
    ProfilerNodeSnapshot,
    SemanticUri,
    StructuredLogger,
    YscbError,
    clone_strict_json_object,
    read_public_env_value,
    redact_sensitive_value,
    require_pure_str,
)
from core.metadata.config import ConfigStore
from core.metadata.contributes import (
    AggregatedContributes,
    ContributesAggregator,
    ProvenanceGraph,
    ResolvedProjectRoot,
    core_builtin_extension_points,
    discover_installed_manifests_map,
    extract_parsed_space_contributions,
    extract_validated_uri_schemes,
    hash_workspace_surface_trees,
    is_control_plane_reserved_path,
    is_permitted_contributed_mount_root,
    parse_locale_chain_tokens,
    resolve_workspace_project_root,
    scan_workspace_locale_dictionaries,
)

HOST_DIALECT_ENV_KEY: Final[str] = "_YSCB_HOST_DIALECT"
_DEFAULT_VFS_EXTRA_WRITABLE_SCHEMES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("dev", ("module.source", "module.build")),
)
_DEFAULT_VFS_READONLY_TUNNEL_MODULES: Final[frozenset[str]] = frozenset({"dev"})
_GRANTABLE_VFS_SCHEMES: Final[frozenset[str]] = frozenset(
    {"module.source", "module.build", "config", "storage"}
)
_NON_READONLY_SPACE_GRANT_SCHEMES: Final[frozenset[str]] = frozenset({"storage", "config"})
_VFS_ACCESS_CONFIG_KEYS: Final[frozenset[str]] = frozenset(
    {"extra_writable_schemes", "readonly_tunnel_modules"}
)


def resolve_vfs_access_policy(config_view: ConfigViewPort) -> AccessPolicy:
    """輸入 ConfigViewPort -> 讀取 config://core 之 vfs_access（缺席回退可覆寫 dev 預設）並由 AccessPolicy 守門 -> 回傳 AccessPolicy，違規拋 CONFIG_INVALID。"""
    raw_vfs = config_view.get_module_value(CORE_MODULE_ID, "vfs_access", None)
    default_extra: dict[ModuleId, frozenset[str]] = {
        ModuleId(mod_s): frozenset(schemes)
        for mod_s, schemes in _DEFAULT_VFS_EXTRA_WRITABLE_SCHEMES
    }
    default_tunnel: frozenset[ModuleId] = frozenset(
        ModuleId(mod_s) for mod_s in _DEFAULT_VFS_READONLY_TUNNEL_MODULES
    )
    if raw_vfs is None:
        return AccessPolicy(
            extra_writable_schemes=default_extra,
            readonly_tunnel_modules=default_tunnel,
        )
    if not isinstance(raw_vfs, Mapping):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            "config://core 'vfs_access' must be a JSON object.",
            remediation="Set 'vfs_access' in config/core/config.project.json to an object with optional 'extra_writable_schemes' and 'readonly_tunnel_modules' keys.",
        )
    unknown_keys = sorted(str(k) for k in raw_vfs if not isinstance(k, str) or k not in _VFS_ACCESS_CONFIG_KEYS)
    if unknown_keys:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Unknown keys in config://core 'vfs_access': {unknown_keys}",
            remediation="Allowed keys under 'vfs_access' are 'extra_writable_schemes' and 'readonly_tunnel_modules'.",
        )
    extra_map: dict[ModuleId, frozenset[str]] = default_extra
    if "extra_writable_schemes" in raw_vfs:
        raw_extra = raw_vfs["extra_writable_schemes"]
        if not isinstance(raw_extra, Mapping):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                "config://core 'vfs_access.extra_writable_schemes' must be a JSON object mapping module IDs to scheme lists.",
            )
        parsed_extra: dict[ModuleId, frozenset[str]] = {}
        for raw_mod, raw_schemes in raw_extra.items():
            if type(raw_mod) is not str:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Module ID key in 'vfs_access.extra_writable_schemes' must be a string, got {raw_mod!r}.",
                )
            try:
                mid = ModuleId(raw_mod)
            except ValueError as exc:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Invalid module ID '{raw_mod}' in 'vfs_access.extra_writable_schemes': {exc}",
                ) from exc
            if mid == CORE_MODULE_ID:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    "Cannot override 'core' in 'vfs_access.extra_writable_schemes'; kernel privileges are fixed.",
                )
            if isinstance(raw_schemes, (str, bytes)) or not isinstance(raw_schemes, Sequence):
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Schemes for module '{mid.value}' in 'vfs_access.extra_writable_schemes' must be a list of strings.",
                )
            scheme_tokens: list[str] = []
            for raw_tok in raw_schemes:
                if type(raw_tok) is not str or not raw_tok.strip():
                    raise YscbError(
                        ErrorCode.CONFIG_INVALID,
                        f"Invalid scheme token {raw_tok!r} for module '{mid.value}' in 'vfs_access.extra_writable_schemes'.",
                    )
                clean_tok = raw_tok.strip()
                if clean_tok not in _GRANTABLE_VFS_SCHEMES:
                    raise YscbError(
                        ErrorCode.CONFIG_INVALID,
                        f"Scheme '{clean_tok}' for module '{mid.value}' is not grantable in 'vfs_access.extra_writable_schemes'.",
                        remediation=f"Allowed grantable schemes are: {sorted(_GRANTABLE_VFS_SCHEMES)}.",
                    )
                scheme_tokens.append(clean_tok)
            parsed_extra[mid] = frozenset(scheme_tokens)
        extra_map = parsed_extra
    tunnel_set: frozenset[ModuleId] = default_tunnel
    if "readonly_tunnel_modules" in raw_vfs:
        raw_tunnel = raw_vfs["readonly_tunnel_modules"]
        if isinstance(raw_tunnel, (str, bytes)) or not isinstance(raw_tunnel, Sequence):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                "config://core 'vfs_access.readonly_tunnel_modules' must be a list of module ID strings.",
            )
        parsed_tunnel: list[ModuleId] = []
        for raw_mod in raw_tunnel:
            if type(raw_mod) is not str:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Entry in 'vfs_access.readonly_tunnel_modules' must be a string, got {raw_mod!r}.",
                )
            try:
                t_mid = ModuleId(raw_mod)
            except ValueError as exc:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Invalid module ID '{raw_mod}' in 'vfs_access.readonly_tunnel_modules': {exc}",
                ) from exc
            if t_mid == CORE_MODULE_ID:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    "Cannot override 'core' in 'vfs_access.readonly_tunnel_modules'; kernel privileges are fixed.",
                )
            parsed_tunnel.append(t_mid)
        tunnel_set = frozenset(parsed_tunnel)
    try:
        return AccessPolicy(
            extra_writable_schemes=extra_map,
            readonly_tunnel_modules=tunnel_set,
        )
    except (ValueError, TypeError) as exc:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Invalid config://core 'vfs_access' policy: {exc}",
            remediation="Only grantable schemes ('module.source', 'module.build', 'config', 'storage') may be configured in 'vfs_access.extra_writable_schemes'.",
        ) from exc
_RESERVED_NON_MODULE_IDS: Final[frozenset[str]] = frozenset({"locks", "wheels", "daemon", "project", "logs"})
_MEM_RW_CAPS: Final[VfsCapabilities] = (
    VfsCapabilities.READABLE | VfsCapabilities.WRITABLE | VfsCapabilities.ENUMERABLE
)
_MEM_RO_CAPS: Final[VfsCapabilities] = VfsCapabilities.READABLE | VfsCapabilities.ENUMERABLE
_LOCAL_STORAGE_CAPS: Final[VfsCapabilities] = (
    VfsCapabilities.READABLE
    | VfsCapabilities.WRITABLE
    | VfsCapabilities.PERSISTENT
    | VfsCapabilities.ENUMERABLE
    | VfsCapabilities.PHYSICAL_PATH
)


@dataclass(frozen=True, slots=True)
class BoundLocaleDialect:
    """locale_getter 方言值物件。Post-init Invariants：frozen/slots 不可變且無鎖。"""

    dialect: Optional[str]
    is_daemon_host: bool = False
    inherit_host_env_locale: bool = True
    raw_env_locale_override: Optional[str] = None


@dataclass(frozen=True, slots=True)
class ColdWorkspaceDialectState:
    """冷態方言快照。Post-init Invariants：frozen 不可變，無內核時 dialect 為 None。"""

    has_active_kernel: bool
    dialect: Optional[str] = None


@dataclass(frozen=True, slots=True)
class _ColdRootDialectEntry:
    """冷態棧節點項。Post-init Invariants：frozen 不可變，受 _LOCK 保護。"""

    token: int
    getter_ref: weakref.ReferenceType[object]
    dialect: Optional[str]


# Why: GC 可能在持鎖更新弱引用時同執行緒回呼 _purge_dead_token，須用 RLock 防死結。
class _LocaleGetterDialectRegistry:
    """方言與冷態棧弱引用表。Post-init Invariants：RLock 保護支援 GC 重入。"""

    _LOCK: ClassVar[threading.RLock] = threading.RLock()
    _NEXT_TOKEN: ClassVar[int] = 0
    _BY_GETTER: ClassVar[weakref.WeakKeyDictionary[object, BoundLocaleDialect]] = weakref.WeakKeyDictionary()
    _GETTER_ROOT_KEY: ClassVar[weakref.WeakKeyDictionary[object, tuple[str, int]]] = weakref.WeakKeyDictionary()
    _COLD_STACK_INSTANCE: ClassVar[Optional[dict[str, list[_ColdRootDialectEntry]]]] = None
    _OWNER_TO_GETTER: ClassVar[weakref.WeakKeyDictionary[object, weakref.ReferenceType[object]]] = (
        weakref.WeakKeyDictionary()
    )

    @classmethod
    def _cold_stacks_locked(cls) -> dict[str, list[_ColdRootDialectEntry]]:
        """已持 _LOCK -> 惰性建立並取冷態棧 dict（無I/O） -> 回傳非空 dict 不拋錯。"""
        if cls._COLD_STACK_INSTANCE is None:
            cls._COLD_STACK_INSTANCE = {}
        return cls._COLD_STACK_INSTANCE

    @classmethod
    def _purge_token_locked(cls, rk: str, token: int) -> None:
        """已持 _LOCK、rk 與 token -> 刪目標與死引用，空棧刪鍵（無 I/O） -> 不拋錯。"""
        stack = cls._cold_stacks_locked().get(rk)
        if stack is None:
            return
        next_stack = [item for item in stack if item.token != token and item.getter_ref() is not None]
        if next_stack:
            cls._cold_stacks_locked()[rk] = next_stack
        else:
            cls._cold_stacks_locked().pop(rk, None)

    @classmethod
    def _purge_dead_token(cls, rk: str, token: int) -> None:
        """GC 回呼傳 rk 與 token -> 取可重入 _LOCK 清死節點（無I/O） -> 重入安全不拋錯。"""
        with cls._LOCK:
            cls._purge_token_locked(rk, token)

    @classmethod
    def _remove_cold_locked(cls, getter: object) -> None:
        """已持 _LOCK 與 getter -> 彈 _GETTER_ROOT_KEY 並清冷態項（無I/O） -> 無副作用返回。"""
        prev = cls._GETTER_ROOT_KEY.pop(getter, None)
        if prev is None:
            return
        rk, tok = prev
        cls._purge_token_locked(rk, tok)

    @classmethod
    def bind(
        cls,
        getter: object,
        yscb_root: HostPath,
        dialect: Optional[str],
        *,
        is_daemon_host: bool = False,
        register_cold_root: bool = True,
        inherit_host_env_locale: bool = True,
        raw_env_locale_override: Optional[str] = None,
    ) -> None:
        """getter、yscb_root 與方言 -> 持 _LOCK 寫表並視條件壓冷態棧（無I/O） -> 不可弱引用拋 TypeError。"""
        clean_dial = dialect.strip() if isinstance(dialect, str) and dialect.strip() else None
        eff_dial = None if is_daemon_host else clean_dial
        clean_ovr = raw_env_locale_override.strip() if isinstance(raw_env_locale_override, str) else None
        with cls._LOCK:
            cls._remove_cold_locked(getter)
            cls._BY_GETTER[getter] = BoundLocaleDialect(
                dialect=eff_dial,
                is_daemon_host=bool(is_daemon_host),
                inherit_host_env_locale=(False if is_daemon_host else bool(inherit_host_env_locale)),
                raw_env_locale_override=clean_ovr,
            )
            if not is_daemon_host and register_cold_root:
                rk = yscb_root.comparison_key
                cls._NEXT_TOKEN += 1
                tok = cls._NEXT_TOKEN
                ref = weakref.ref(
                    getter,
                    lambda _dead, _rk=rk, _tok=tok: cls._purge_dead_token(_rk, _tok),
                )
                cls._GETTER_ROOT_KEY[getter] = (rk, tok)
                live_prev = [item for item in cls._cold_stacks_locked().get(rk, ()) if item.getter_ref() is not None]
                live_prev.append(_ColdRootDialectEntry(token=tok, getter_ref=ref, dialect=eff_dial))
                cls._cold_stacks_locked()[rk] = live_prev

    @classmethod
    def unbind(cls, getter: object) -> None:
        """getter -> 持 _LOCK 刪冷態項與 _BY_GETTER（無I/O） -> 攔 TypeError 保證冪等。"""
        try:
            with cls._LOCK:
                cls._remove_cold_locked(getter)
                cls._BY_GETTER.pop(getter, None)
        except TypeError:
            pass

    @classmethod
    def lookup(cls, getter: object) -> Optional[BoundLocaleDialect]:
        """getter -> 持 _LOCK 查 _BY_GETTER（無I/O） -> 回傳 BoundLocaleDialect 或 None（攔 TypeError）。"""
        try:
            with cls._LOCK:
                return cls._BY_GETTER.get(getter)
        except TypeError:
            return None

    @classmethod
    def bind_owner(cls, owner: object, getter: object) -> None:
        """owner 與 getter -> 持 _LOCK 寫 _OWNER_TO_GETTER 弱引用（無I/O） -> 攔 TypeError 略過。"""
        try:
            with cls._LOCK:
                cls._OWNER_TO_GETTER[owner] = weakref.ref(getter)
        except TypeError:
            pass

    @classmethod
    def unbind_owner(cls, owner: object) -> None:
        """owner -> 持 _LOCK 刪 _OWNER_TO_GETTER 關聯（無I/O） -> 攔 TypeError 保證冪等不拋錯。"""
        try:
            with cls._LOCK:
                cls._OWNER_TO_GETTER.pop(owner, None)
        except TypeError:
            pass

    @classmethod
    def lookup_owner(cls, owner: object) -> Optional[BoundLocaleDialect]:
        """owner -> 持 _LOCK 解參考 getter（死鍵順清）查表（無I/O） -> 回傳 BoundLocaleDialect 或 None。"""
        try:
            with cls._LOCK:
                g_ref = cls._OWNER_TO_GETTER.get(owner)
                if g_ref is None:
                    return None
                getter = g_ref()
                if getter is None:
                    cls._OWNER_TO_GETTER.pop(owner, None)
                    return None
                bound = cls._BY_GETTER.get(getter)
                if bound is not None:
                    return bound
                return BoundLocaleDialect(
                    dialect=None,
                    is_daemon_host=False,
                    inherit_host_env_locale=False,
                    raw_env_locale_override=None,
                )
        except TypeError:
            return None

    @classmethod
    def lookup_cold_root_state(cls, yscb_root: HostPath) -> ColdWorkspaceDialectState:
        """yscb_root -> 持 _LOCK 讀冷態棧並清死引用（無I/O） -> 回傳頂端 ColdWorkspaceDialectState。"""
        rk = yscb_root.comparison_key
        with cls._LOCK:
            stack = cls._cold_stacks_locked().get(rk)
            if not stack:
                return ColdWorkspaceDialectState(has_active_kernel=False, dialect=None)
            live = [item for item in stack if item.getter_ref() is not None]
            if not live:
                cls._cold_stacks_locked().pop(rk, None)
                return ColdWorkspaceDialectState(has_active_kernel=False, dialect=None)
            if len(live) != len(stack):
                cls._cold_stacks_locked()[rk] = live
            return ColdWorkspaceDialectState(has_active_kernel=True, dialect=live[-1].dialect)

    @classmethod
    def lookup_cold_root(cls, yscb_root: HostPath) -> Optional[str]:
        """yscb_root -> 委派 lookup_cold_root_state 持 _LOCK 查頂端（無I/O） -> 回傳方言 str 或 None。"""
        return cls.lookup_cold_root_state(yscb_root).dialect


def bind_locale_getter_dialect(
    getter: object,
    yscb_root: HostPath,
    dialect: Optional[str],
    *,
    is_daemon_host: bool = False,
    register_cold_root: bool = True,
    inherit_host_env_locale: bool = True,
    raw_env_locale_override: Optional[str] = None,
) -> None:
    """locale_getter、yscb_root 與方言 -> 委派 Registry.bind 加鎖綁定（無I/O） -> 不可弱引用拋 TypeError。"""
    _LocaleGetterDialectRegistry.bind(
        getter,
        yscb_root,
        dialect,
        is_daemon_host=is_daemon_host,
        register_cold_root=register_cold_root,
        inherit_host_env_locale=inherit_host_env_locale,
        raw_env_locale_override=raw_env_locale_override,
    )


def unbind_locale_getter_dialect(getter: object) -> None:
    """locale_getter -> 委派 Registry.unbind 加鎖清方言與冷態棧（無I/O） -> 保證冪等不拋錯。"""
    _LocaleGetterDialectRegistry.unbind(getter)


def lookup_locale_getter_dialect(getter: object) -> Optional[BoundLocaleDialect]:
    """locale_getter -> 委派 Registry.lookup 加鎖查表（無I/O） -> 回傳 BoundLocaleDialect 或 None。"""
    return _LocaleGetterDialectRegistry.lookup(getter)


def bind_locale_getter_owner(owner: object, getter: object) -> None:
    """owner 與 locale_getter -> 委派 Registry.bind_owner 加鎖建弱引用（無I/O） -> 攔 TypeError 略過。"""
    _LocaleGetterDialectRegistry.bind_owner(owner, getter)


def unbind_locale_getter_owner(owner: object) -> None:
    """owner -> 委派 Registry.unbind_owner 加鎖刪弱引用（無I/O） -> 保證冪等靜默不拋錯。"""
    _LocaleGetterDialectRegistry.unbind_owner(owner)


def lookup_owner_locale_dialect(owner: object) -> Optional[BoundLocaleDialect]:
    """owner -> 委派 Registry.lookup_owner 加鎖查方言清死鍵（無I/O） -> 回傳 BoundLocaleDialect 或 None。"""
    return _LocaleGetterDialectRegistry.lookup_owner(owner)


def lookup_cold_workspace_dialect_state(yscb_root: HostPath) -> ColdWorkspaceDialectState:
    """yscb_root -> 委派 lookup_cold_root_state 加鎖取頂端（無I/O） -> 回傳 ColdWorkspaceDialectState。"""
    return _LocaleGetterDialectRegistry.lookup_cold_root_state(yscb_root)


def lookup_cold_workspace_dialect(yscb_root: HostPath) -> Optional[str]:
    """yscb_root -> 委派 lookup_cold_root 加鎖查冷態棧頂（無I/O） -> 回傳活躍方言 str 或 None。"""
    return _LocaleGetterDialectRegistry.lookup_cold_root(yscb_root)


class _HostDialectRegistry:
    """宿主方言註冊表；_LOCK護惰性單例字典。"""
    _LOCK: ClassVar[threading.RLock] = threading.RLock()
    _INSTANCE: ClassVar[Optional[_HostDialectRegistry]] = None

    def __init__(self) -> None:
        """無參->建空方言字典->建構"""
        self.dialects: dict[str, str] = {}

    @classmethod
    def _store(cls) -> _HostDialectRegistry:
        """無參->持鎖惰性建取單例->回註冊表"""
        if cls._INSTANCE is None:
            cls._INSTANCE = cls()
        return cls._INSTANCE

    @classmethod
    def bind(cls, yscb_root: HostPath, dialect: Optional[str]) -> None:
        """入倉根與方言->持_LOCK淨化寫或刪->回None"""
        key = yscb_root.comparison_key
        clean = dialect.strip() if isinstance(dialect, str) and dialect.strip() else None
        with cls._LOCK:
            dialects = cls._store().dialects
            if clean is None:
                dialects.pop(key, None)
            else:
                dialects[key] = clean

    @classmethod
    def unbind(cls, yscb_root: HostPath) -> None:
        """入倉根->持_LOCK刪方言->回None"""
        with cls._LOCK:
            cls._store().dialects.pop(yscb_root.comparison_key, None)

    @classmethod
    def resolve(cls, yscb_root: HostPath) -> Optional[str]:
        """入倉根->持_LOCK查顯式方言->回字串或None"""
        with cls._LOCK:
            return cls._store().dialects.get(yscb_root.comparison_key)


def register_workspace_host_dialect(yscb_root: HostPath, dialect: Optional[str]) -> None:
    """入倉根與方言->委派綁宿主方言->回None"""
    _HostDialectRegistry.bind(yscb_root, dialect)


def unregister_workspace_host_dialect(yscb_root: HostPath) -> None:
    """入倉根->委派清宿主方言->回None"""
    _HostDialectRegistry.unbind(yscb_root)


def resolve_explicit_workspace_host_dialect(yscb_root: HostPath) -> Optional[str]:
    """入倉根->查顯式宿主方言->回字串或None"""
    return _HostDialectRegistry.resolve(yscb_root)


def resolve_workspace_host_dialect(yscb_root: HostPath) -> Optional[str]:
    """入倉根->回顯式方言或冷偵測->回字串或None"""
    return _HostDialectRegistry.resolve(yscb_root) or lookup_cold_workspace_dialect(yscb_root)


@dataclass(frozen=True, slots=True)
class InvocationCorrelationContext:
    """追蹤關聯，凍結slots載trace_id與Profiler。"""

    trace_id: str = ""
    task_id: str = ""
    exec_mode: str = ""
    daemon_boot_id: str = ""
    profiler: Profiler = field(default_factory=NullProfiler)
    flight_log_router: Optional[FlightLogRouter] = None


@dataclass(frozen=True, slots=True)
class _ActiveServicesEntry:
    """局部服務項，凍結slots載倉根與載入器。"""
    workspace_root: HostPath
    module_id: ModuleId
    loader: Callable[[], ModuleRuntimeServices]


class _ActiveServicesTls(threading.local):
    """執行緒局部儲存子類，隔離四組狀態棧。"""
    def __init__(self) -> None:
        """無參->初化父類建四空棧->建構"""
        super().__init__()
        self.stack: list[_ActiveServicesEntry] = []
        self.invocations: list[tuple[Optional[ModuleId], Optional[str]]] = []
        self.step_env_locales: list[Optional[str]] = []
        self.correlations: list[InvocationCorrelationContext] = []
        self.cross_workspace_flags: list[bool] = []


# Why: 以惰性雙檢鎖單例封裝 threading.local，嚴守 Gate 0 禁止類別級可變屬性實例化規範。
class _ActiveServicesHolder:
    """局部儲存持有者；_LOCK雙檢惰性建守規範。"""
    _TLS: ClassVar[Optional[_ActiveServicesTls]] = None
    _LOCK: ClassVar[threading.Lock] = threading.Lock()

    @classmethod
    def _tls(cls) -> _ActiveServicesTls:
        """無參->雙檢鎖惰性建實例->回局部實例"""
        if cls._TLS is None:
            with cls._LOCK:
                if cls._TLS is None:
                    cls._TLS = _ActiveServicesTls()
        return cls._TLS

    @classmethod
    def invocations(cls) -> list[tuple[Optional[ModuleId], Optional[str]]]:
        """無參->取呼叫模組與樹碼棧->回list"""
        return cls._tls().invocations

    @classmethod
    def stack(cls) -> list[_ActiveServicesEntry]:
        """無參->取活躍服務棧->回list"""
        return cls._tls().stack

    @classmethod
    def step_env_locales(cls) -> list[Optional[str]]:
        """無參->取語系覆寫棧->回list"""
        return cls._tls().step_env_locales

    @classmethod
    def correlations(cls) -> list[InvocationCorrelationContext]:
        """無參->取追蹤關聯棧->回list"""
        return cls._tls().correlations

    @classmethod
    def cross_workspace_flags(cls) -> list[bool]:
        """無參->取跨工作區呼叫旗標棧->回list"""
        return cls._tls().cross_workspace_flags


def _capture_proxy_caller() -> Optional[str]:
    """無參->回溯兩幀擷檔名行號釋幀->回字串或None"""
    cur = inspect.currentframe()
    frame: Optional[types.FrameType] = None
    try:
        if cur is not None and cur.f_back is not None:
            frame = cur.f_back.f_back
        if frame is None:
            return None
        filename = frame.f_code.co_filename
        base = os.path.basename(filename) if filename else "<unknown>"
        return f"{base}:{frame.f_lineno}"
    finally:
        del frame
        del cur


class _ActiveBoundProfiler:
    """無狀態Profiler代理，空slots轉發實例。"""

    __slots__ = ()

    def scope(
        self,
        path: Optional[str] = None,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """入選配路徑、名稱與caller -> 解析當前執行緒Profiler並補齊呼叫端位置開啟絕對量測區間 -> 回ContextManager。"""
        target = resolve_active_profiler()
        if isinstance(target, NullProfiler):
            return target.scope(path, name, caller=caller)
        eff_caller = caller if caller is not None else _capture_proxy_caller()
        return target.scope(path, name, caller=eff_caller)

    def scope_relative(
        self,
        path: str,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """入相對路徑、名稱與caller -> 解析當前執行緒Profiler並補齊呼叫端位置開啟相對量測區間 -> 回ContextManager。"""
        target = resolve_active_profiler()
        if isinstance(target, NullProfiler):
            return target.scope_relative(path, name, caller=caller)
        eff_caller = caller if caller is not None else _capture_proxy_caller()
        return target.scope_relative(path, name, caller=eff_caller)

    def merge_subtree(
        self,
        subtree: ProfilerNodeSnapshot,
        *,
        mount_path: Optional[str] = None,
    ) -> None:
        """入子樹快照與選配掛載路徑 -> 轉發合併至當前執行緒活躍Profiler -> 回None。"""
        resolve_active_profiler().merge_subtree(subtree, mount_path=mount_path)

    def snapshot(self) -> ProfilerNodeSnapshot:
        """入self -> 擷取當前執行緒活躍Profiler之完整剖析樹快照 -> 回ProfilerNodeSnapshot。"""
        return resolve_active_profiler().snapshot()

    def current_span_path(self) -> str:
        """入self -> 查詢當前執行緒活躍Profiler所在區間路徑字串 -> 回str。"""
        return resolve_active_profiler().current_span_path()


def unwrap_active_profiler(profiler: Profiler) -> Profiler:
    """入Profiler實例 -> 若為_ActiveBoundProfiler代理則解包為當前執行緒實體Profiler，否則原樣回傳 -> 回Profiler。"""
    if isinstance(profiler, _ActiveBoundProfiler):
        return resolve_active_profiler()
    return profiler


class _StructuredLoggerBase(ABC):
    """提供StructuredLogger共用名稱/參數校驗與四級便捷轉發方法之內部基類。"""

    __slots__ = ("_name",)

    def __init__(self, name: str) -> None:
        """入非空logger名稱 -> 驗純str保存名稱（零I/O） -> 回None或拋ValueError。"""
        self._name = require_pure_str(name, "logger name", non_empty=True)

    @staticmethod
    def _validate_log_inputs(level: LogLevel, message: str, fields: Optional[JsonObject]) -> MutableJsonObject:
        """入等級、訊息與選配欄位 -> 驗證LogLevel、純str與嚴格JSON欄位深拷貝（零I/O） -> 回乾淨dict或拋錯。"""
        if not isinstance(level, LogLevel):
            raise ValueError(f"StructuredLogger.log level must be LogLevel, got {level!r}")
        require_pure_str(message, "StructuredLogger.log message")
        return clone_strict_json_object(fields, label="StructuredLogger.log fields") if fields is not None else {}

    @abstractmethod
    def log(self, level: LogLevel, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """入LogLevel、訊息與選配fields -> 由子類別實作驗證或落盤 -> 回None或拋錯。"""
        raise NotImplementedError

    def debug(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """入訊息與選配fields -> 委派self.log記錄DEBUG等級日誌 -> 回None或拋錯。"""
        self.log(LogLevel.DEBUG, message, fields=fields)

    def info(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """入訊息與選配fields -> 委派self.log記錄INFO等級日誌 -> 回None或拋錯。"""
        self.log(LogLevel.INFO, message, fields=fields)

    def warning(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """入訊息與選配fields -> 委派self.log記錄WARNING等級日誌 -> 回None或拋錯。"""
        self.log(LogLevel.WARNING, message, fields=fields)

    def error(self, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """入訊息與選配fields -> 委派self.log記錄ERROR等級日誌 -> 回None或拋錯。"""
        self.log(LogLevel.ERROR, message, fields=fields)


class _NullStructuredLogger(_StructuredLoggerBase):
    """無副作用記憶體驗證日誌器；僅校驗LogLevel、純字串訊息與JSON欄位而不落盤。"""

    __slots__ = ()

    def log(self, level: LogLevel, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """入LogLevel、訊息與選配fields -> 驗型別與純JSON結構後直接丟棄（零I/O） -> 回None或拋ValueError。"""
        _ = self._validate_log_inputs(level, message, fields)


class _RotatorStructuredLogger(_StructuredLoggerBase):
    """綁定LogRotator之工作區結構化JSONL日誌器；自動遮罩機密欄位並注入trace_id與task_id。"""

    __slots__ = ("_rotator",)

    def __init__(self, name: str, log_path: HostPath) -> None:
        """入非空名稱與log_path -> 驗純str並建立限額輪替LogRotator -> 回None或拋錯。"""
        super().__init__(name)
        self._rotator = LogRotator(log_path, max_bytes=524288, max_history_files=3)

    def log(self, level: LogLevel, message: str, *, fields: Optional[JsonObject] = None) -> None:
        """入LogLevel、訊息與選配fields -> 遮罩機密、合併TLS追蹤上下文並經LogRotator寫入JSONL -> 回None或拋錯。"""
        clean_fields = self._validate_log_inputs(level, message, fields)
        redacted_fields_raw = redact_sensitive_value(clean_fields)
        redacted_fields: JsonObject = redacted_fields_raw if isinstance(redacted_fields_raw, Mapping) else {}
        redacted_msg_raw = redact_sensitive_value(message)
        redacted_msg = redacted_msg_raw if isinstance(redacted_msg_raw, str) else message
        now_dt = datetime.now(timezone.utc)
        ts_utc = now_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        epoch_ms = int(now_dt.timestamp() * 1000)
        corr = resolve_active_correlation()
        active_prof = corr.profiler if corr is not None else NullProfiler()
        trace_id = (corr.trace_id if corr is not None else "") or (resolve_active_call_tree_id() or "")
        span_id = active_prof.current_span_path()
        task_id = corr.task_id if corr is not None else ""
        exec_mode = corr.exec_mode if corr is not None else ""
        daemon_boot_id = corr.daemon_boot_id if corr is not None else ""
        pid = os.getpid()
        rec = LogRecord(
            ts_utc=ts_utc,
            level=level,
            logger_name=self._name,
            message=redacted_msg,
            fields=redacted_fields,
            trace_id=trace_id,
            span_id=span_id,
            task_id=task_id,
            exec_mode=exec_mode,
            daemon_boot_id=daemon_boot_id,
            pid=pid,
        )
        self._rotator.append_jsonl(DataclassCodec.encode_object(rec))
        if level in (LogLevel.WARNING, LogLevel.ERROR) and corr is not None:
            router = corr.flight_log_router
            if router is not None and router.enabled:
                router.record_daily(
                    DailyEventRecord(
                        ts_utc=ts_utc,
                        epoch_ms=epoch_ms,
                        kind="ALERT",
                        trace_id=trace_id,
                        daemon_boot_id=daemon_boot_id,
                        pid=pid,
                        exec_mode=exec_mode,
                        module=self._name,
                        task_id=task_id,
                        level=level,
                        message=redacted_msg,
                        fields=redacted_fields,
                    )
                )




def _can_mount_physical_storage_local(workspace_root: HostPath) -> bool:
    """入workspace_root -> 檢查路徑無symlink且父目錄存在以決定預設服務可否掛載實體storage_local -> 回bool。"""
    raw_ws = str(workspace_root)
    if has_symlink_raw_path(raw_ws) or is_symlink_or_reparse(raw_ws):
        return False
    return workspace_root.path.is_dir() or workspace_root.path.parent.is_dir()


def _build_default_scoped_vfs(workspace_root: HostPath, module_id: ModuleId) -> ScopedVfs:
    """入workspace_root與ModuleId -> 組裝純記憶體預設掛載表（安全時掛實體storage_local）並回傳隔離ScopedVfs -> 回ScopedVfs。"""
    providers: dict[str, VfsProvider] = {
        "project": MemoryVfsProvider("project", base_capabilities=_MEM_RW_CAPS),
        "config": MemoryVfsProvider("config", base_capabilities=_MEM_RO_CAPS),
        "config.local": MemoryVfsProvider("config.local", base_capabilities=_MEM_RW_CAPS),
        "cache": MemoryVfsProvider("cache", base_capabilities=_MEM_RW_CAPS),
        "storage": MemoryVfsProvider("storage", base_capabilities=_MEM_RW_CAPS),
        "temp": MemoryVfsProvider("temp", base_capabilities=_MEM_RW_CAPS),
    }
    if _can_mount_physical_storage_local(workspace_root):
        storage_local_hp = try_resolve_contained_subpath(workspace_root, "storage.local")
        if storage_local_hp is not None:
            providers["storage.local"] = PhysicalDirectoryProvider(
                "storage.local",
                storage_local_hp,
                base_capabilities=_LOCAL_STORAGE_CAPS,
            )
        else:
            providers["storage.local"] = MemoryVfsProvider("storage.local", base_capabilities=_MEM_RW_CAPS)
    else:
        providers["storage.local"] = MemoryVfsProvider("storage.local", base_capabilities=_MEM_RW_CAPS)
    table = UriMountTable((), providers=providers)
    return VfsHub(table).for_module(module_id)


def _safe_config_module_id(module_id: ModuleId) -> ModuleId:
    """入ModuleId -> 若命中組態保留字則加'mod-'前綴避開保留區（無I/O） -> 回安全ModuleId。"""
    if module_id.value in _RESERVED_NON_MODULE_IDS:
        return ModuleId(f"mod-{module_id.value}")
    return module_id


def build_default_module_services(workspace_root: HostPath, module_id: ModuleId) -> ModuleRuntimeServices:
    """入workspace_root與ModuleId -> 驗型別並組裝無磁碟污染之預設ModuleRuntimeServices供測試與記憶體模組使用 -> 回服務束。"""
    if not isinstance(workspace_root, HostPath):
        raise TypeError(f"workspace_root must be HostPath, got {type(workspace_root).__name__}")
    if not isinstance(module_id, ModuleId):
        raise TypeError(f"module_id must be ModuleId, got {type(module_id).__name__}")
    scoped_vfs = _build_default_scoped_vfs(workspace_root, module_id)
    logger: StructuredLogger = _NullStructuredLogger(module_id.value)
    locale = LocaleCatalog({})
    cfg_store = ConfigStore(host_dir=workspace_root, yscb_root=workspace_root)
    cfg_lock = threading.RLock()
    eff_cfg_mod = _safe_config_module_id(module_id)
    empty_contrib = AggregatedContributes(
        target_module=module_id,
        raw_merged={},
        provenance=ProvenanceGraph({}),
    )

    def _load_cfg(config_cls: type[object]) -> object:
        with cfg_lock:
            cfg_store.reload()
            return cfg_store.load_typed(eff_cfg_mod, config_cls)

    def _load_contrib() -> AggregatedContributes:
        return empty_contrib

    return ModuleRuntimeServices(
        module_id=module_id,
        workspace_root=workspace_root,
        vfs=scoped_vfs,
        logger=logger,
        locale=locale,
        config_loader=_load_cfg,
        contributes_loader=_load_contrib,
        profiler=_ActiveBoundProfiler(),
    )


def _extract_contributed_mount_rules(
    host_dir: HostPath,
    yscb_root: HostPath,
    proj_info: ResolvedProjectRoot,
    cfg_store: ConfigStore,
    core_agg: AggregatedContributes,
) -> tuple[MountRule, ...]:
    """入雙根、專案根資訊、ConfigStore與core聚合結果 -> 轉換驗證通過之uri_schemes為額外MountRule元組 -> 回MountRule元組。"""
    rules: list[MountRule] = []
    caps = (
        VfsCapabilities.READABLE
        | VfsCapabilities.WRITABLE
        | VfsCapabilities.PERSISTENT
        | VfsCapabilities.ENUMERABLE
        | VfsCapabilities.PHYSICAL_PATH
        | VfsCapabilities.GIT_TRACKED
    )
    for item in extract_validated_uri_schemes(host_dir, cfg_store, core_agg):
        eff_target_path = item.target_path
        eff_target_uri = item.target_uri
        if eff_target_path is None and eff_target_uri is not None and eff_target_uri.scheme == "yscb":
            if not eff_target_uri.rel_path:
                continue
            mat_hp = try_resolve_contained_subpath(yscb_root, *eff_target_uri.rel_path.split("/"))
            if mat_hp is None:
                continue
            eff_target_path = mat_hp
            eff_target_uri = None
        try:
            cand_rule = MountRule(
                scheme=item.scheme,
                target_path=eff_target_path,
                target_uri=eff_target_uri,
                capabilities=caps,
                provider_module=item.provider_module,
                config_binding=item.config_binding,
                description=item.description,
            )
            probe_table = UriMountTable(
                build_standard_mount_rules(
                    host_dir,
                    yscb_root,
                    project_root=proj_info.project_root,
                    extra_rules=(*rules, cand_rule),
                )
            )
        except (ValueError, YscbError):
            continue
        resolved_hp: Optional[HostPath] = None
        try:
            resolved_hp = probe_table.resolve_physical(SemanticUri(item.scheme, ""))
        except YscbError as exc:
            if exc.detail.code != ErrorCode.URI_UNDEFINED:
                continue
            resolved_hp = None
        if not is_permitted_contributed_mount_root(
            resolved_hp,
            owner=item.owner,
            host_dir=host_dir,
            yscb_root=yscb_root,
            proj_info=proj_info,
        ):
            continue
        rules.append(cand_rule)
    return tuple(rules)


def _extract_contributed_space_specs(
    core_agg: AggregatedContributes,
    *,
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
) -> tuple[SpaceSpec, ...]:
    """入core聚合結果 -> 將經驗證之spaces擴充貢獻轉換為SpaceSpec元組（無I/O） -> 回SpaceSpec元組。"""
    return tuple(
        SpaceSpec(
            space_id=item.space_id,
            entries=item.entries,
            include=item.include,
            exclude=item.exclude,
            presets=item.presets,
            compose=item.compose,
            watch=item.watch,
            hash_policy=HashPolicy(item.hash_policy_name),
            description=item.description,
        )
        for item in extract_parsed_space_contributions(
            core_agg,
            authorized_readonly_schemes=authorized_readonly_schemes,
        )
    )


def _create_workspace_services_factory_impl(
    host_dir: HostPath,
    yscb_root: HostPath,
    *,
    config_store: Optional[ConfigStore] = None,
    contributes_aggregator: Optional[ContributesAggregator] = None,
    vfs_hub: Optional[VfsHub] = None,
    locale_getter: Optional[Callable[[], LocaleCatalog]] = None,
    dialect: Optional[str] = None,
    is_hot_container: bool = False,
) -> Callable[[ModuleId], ModuleRuntimeServices]:
    """入雙根與可選組態/聚合/VFS元件 -> 建立以RLock與表面簽章快取按模組產出對稱ModuleRuntimeServices之閉包工廠 -> 回工廠函式。"""
    if not isinstance(host_dir, HostPath) or not isinstance(yscb_root, HostPath):
        raise TypeError("host_dir and yscb_root must be HostPath instances")
    @dataclass(frozen=True, slots=True)
    class _CachedSurfaceHubAgg:
        base_fp: str
        agg: ContributesAggregator
        hub: VfsHub

    # Why: 工廠內部以 RLock 搭配磁碟表面簽章快取 VFS 與語系目錄，避免每次單步重複掃盤。
    lock = threading.RLock()
    cache: dict[tuple[ModuleId, str], ModuleRuntimeServices] = {}
    loggers_by_module: dict[tuple[ModuleId, str], StructuredLogger] = {}
    active_base_fp: list[str] = [""]
    cached_hub_agg: list[_CachedSurfaceHubAgg] = []
    cached_locale_dicts: list[tuple[str, dict[ModuleId, dict[str, dict[str, str]]]]] = []
    pinned_inj_refs: list[object] = []
    owns_config_store = config_store is None
    eff_cfg = config_store if config_store is not None else ConfigStore(host_dir=host_dir, yscb_root=yscb_root)

    cached_surface_stat: list[tuple[bytes, str]] = []

    def _stat_surface_sig() -> Optional[bytes]:
        now_ns = time.time_ns()
        racy_floor_ns = now_ns - 20_000_000
        sig_h = hashlib.blake2b(digest_size=16)
        for sub_rel in (".modules", "config", "config.local"):
            raw_top = os.path.join(str(yscb_root), sub_rel)
            if is_symlink_or_reparse(raw_top):
                return None
            sub_hp = try_resolve_contained_subpath(yscb_root, sub_rel)
            if sub_hp is None or is_symlink_or_reparse(str(sub_hp)):
                continue
            try:
                top_st = os.lstat(str(sub_hp))
            except OSError:
                continue
            if not stat.S_ISDIR(top_st.st_mode):
                return None
            if top_st.st_mtime_ns >= racy_floor_ns:
                return None
            sig_h.update(f"{sub_rel}:{top_st.st_mtime_ns}:{top_st.st_size}:{top_st.st_ino}:{top_st.st_mode}\n".encode("utf-8"))
            is_mods_tree = sub_rel == ".modules"
            stack = [(sub_rel, str(sub_hp))]
            while stack:
                c_rel, c_dir = stack.pop()
                try:
                    with os.scandir(c_dir) as it_c:
                        children = sorted(it_c, key=lambda e: e.name)
                except OSError:
                    continue
                for ch in children:
                    if ch.name.startswith("__pycache__") or (is_mods_tree and ch.name.startswith(".")):
                        continue
                    if ch.is_symlink() or is_symlink_or_reparse(ch.path):
                        return None
                    try:
                        cst = ch.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    is_ch_dir = stat.S_ISDIR(cst.st_mode)
                    if is_mods_tree and not is_ch_dir and not ch.name.lower().endswith(".json"):
                        continue
                    if cst.st_mtime_ns >= racy_floor_ns:
                        return None
                    ch_rel = f"{c_rel}/{ch.name}"
                    sig_h.update(f"{ch_rel}:{cst.st_mtime_ns}:{cst.st_size}:{cst.st_ino}:{cst.st_mode}\n".encode("utf-8"))
                    if is_ch_dir:
                        stack.append((ch_rel, ch.path))
        sp_dir = try_resolve_contained_subpath(yscb_root, "storage.local", "core", "space")
        if sp_dir is not None and not is_symlink_or_reparse(str(sp_dir)):
            try:
                sp_st = os.lstat(str(sp_dir))
                sp_is_dir = stat.S_ISDIR(sp_st.st_mode)
            except OSError:
                sp_is_dir = False
            if sp_is_dir:
                for db_name, hdr_len in (("state.db", 100), ("state.db-wal", 32), ("state.db-shm", 136)):
                    db_p = sp_dir.path / db_name
                    if is_symlink_or_reparse(str(db_p)):
                        return None
                    try:
                        dst = db_p.lstat()
                        if dst.st_mtime_ns >= racy_floor_ns:
                            return None
                        sig_h.update(f"sp/{db_name}:{dst.st_mtime_ns}:{dst.st_size}:{dst.st_ino}:{dst.st_mode}\n".encode("utf-8"))
                        if stat.S_ISREG(dst.st_mode):
                            with db_p.open("rb") as dbf:
                                sig_h.update(dbf.read(hdr_len))
                    except OSError:
                        continue
        for base_label, base_hp in (("ws", yscb_root), ("host", host_dir)):
            for fn in ("yscb.config.json", "yscb.config.local.json"):
                fp_cand = base_hp.path / fn
                if is_symlink_or_reparse(str(fp_cand)):
                    return None
                try:
                    fst = fp_cand.lstat()
                    if fst.st_mtime_ns >= racy_floor_ns:
                        return None
                    sig_h.update(f"{base_label}/{fn}:{fst.st_mtime_ns}:{fst.st_size}:{fst.st_ino}:{fst.st_mode}\n".encode("utf-8"))
                except OSError:
                    continue
        return sig_h.digest()

    def _compute_modules_surface_fingerprint() -> tuple[str, Optional[bytes]]:
        cur_sig = _stat_surface_sig()
        if cur_sig is not None and cached_surface_stat and cached_surface_stat[0][0] == cur_sig:
            return (cached_surface_stat[0][1], cur_sig)
        h = hashlib.sha256()
        hash_workspace_surface_trees(
            h.update,
            yscb_root,
            include_space_db=True,
            include_tasks_index=False,
        )
        raw_digest = h.hexdigest()[:24]
        if cur_sig is None:
            cached_surface_stat.clear()
            return (raw_digest, None)
        mixed = f"{raw_digest}:{cur_sig.hex()[:16]}"
        cached_surface_stat[:] = [(cur_sig, mixed)]
        return (mixed, cur_sig)

    @dataclass(frozen=True, slots=True)
    class _ResolvedWorkspaceBundle:
        hub: VfsHub
        agg: ContributesAggregator
        loc: LocaleCatalog

    def _resolve_hub_and_agg(
        cfg_fp: str,
        eff_raw_env_loc: Optional[str],
        eff_dialect: Optional[str],
        pre_loc: Optional[LocaleCatalog] = None,
        *,
        cacheable: bool = True,
    ) -> _ResolvedWorkspaceBundle:
        if cacheable and contributes_aggregator is None and vfs_hub is None and cached_hub_agg and cached_hub_agg[0].base_fp == cfg_fp:
            agg = cached_hub_agg[0].agg
            hub = cached_hub_agg[0].hub
        else:
            acc_policy = resolve_vfs_access_policy(eff_cfg)
            auth_ro_schemes: dict[str, frozenset[str]] = {}
            for mid, schs in acc_policy.extra_writable_schemes.items():
                filtered = schs - _NON_READONLY_SPACE_GRANT_SCHEMES
                if filtered:
                    auth_ro_schemes[mid.value] = filtered
            if contributes_aggregator is not None:
                agg = contributes_aggregator
            else:
                manifests_map = discover_installed_manifests_map(yscb_root)
                agg = ContributesAggregator(
                    yscb_root=yscb_root,
                    manifests=tuple(manifests_map.values()),
                    live_specs={CORE_MODULE_ID: core_builtin_extension_points()},
                    authorized_readonly_schemes=auth_ro_schemes,
                )
            if vfs_hub is not None:
                hub = vfs_hub
            else:
                try:
                    core_agg = agg.aggregate(CORE_MODULE_ID, strict=False)
                except YscbError:
                    core_agg = AggregatedContributes(
                        target_module=CORE_MODULE_ID,
                        raw_merged={},
                        provenance=ProvenanceGraph({}),
                    )
                proj_info = resolve_workspace_project_root(host_dir, eff_cfg)
                extra_rules = _extract_contributed_mount_rules(host_dir, yscb_root, proj_info, eff_cfg, core_agg)
                std_rules = build_standard_mount_rules(
                    host_dir,
                    yscb_root,
                    project_root=proj_info.project_root,
                    extra_rules=extra_rules,
                )
                ro_policy = ReadonlyPolicy()
                mount_tbl = UriMountTable(std_rules)
                probe_hub = VfsHub(mount_tbl, readonly_policy=ro_policy, access_policy=acc_policy)
                dyn_db_hp = try_resolve_contained_subpath(yscb_root, "storage.local", "core", "space", "state.db")
                static_sp = _extract_contributed_space_specs(
                    core_agg,
                    authorized_readonly_schemes=auth_ro_schemes,
                )

                def _reserved_for_owner(cand_hp: HostPath, owner_s: str) -> bool:
                    return is_control_plane_reserved_path(
                        cand_hp,
                        yscb_root=yscb_root,
                        host_dir=host_dir,
                        project_root=proj_info.project_root,
                        project_root_disabled=proj_info.disabled,
                        owner=owner_s,
                        authorized_schemes=auth_ro_schemes.get(owner_s, frozenset()),
                    )

                ro_policy.update_matcher(
                    SpaceRegistry.build_stateless_readonly_matcher(
                        probe_hub.for_kernel(),
                        static_specs=static_sp,
                        dynamic_db_path=dyn_db_hp,
                        reserved_filter=_reserved_for_owner,
                        authorized_readonly_schemes=auth_ro_schemes,
                    ),
                    owner_matcher=SpaceRegistry.build_stateless_readonly_owner_matcher(
                        probe_hub.for_kernel(),
                        static_specs=static_sp,
                        dynamic_db_path=dyn_db_hp,
                        reserved_filter=_reserved_for_owner,
                        authorized_readonly_schemes=auth_ro_schemes,
                    ),
                )
                hub = probe_hub
            if cacheable and contributes_aggregator is None and vfs_hub is None:
                cached_hub_agg[:] = [_CachedSurfaceHubAgg(base_fp=cfg_fp, agg=agg, hub=hub)]

        if pre_loc is not None:
            loc = pre_loc
        elif locale_getter is not None and resolve_active_step_env_locale() is None:
            loc = locale_getter()
        else:
            if cacheable and cached_locale_dicts and cached_locale_dicts[0][0] == cfg_fp:
                loc_dicts = cached_locale_dicts[0][1]
            else:
                loc_dicts = scan_workspace_locale_dictionaries(yscb_root, contributes_aggregator=agg)
                if cacheable:
                    cached_locale_dicts[:] = [(cfg_fp, loc_dicts)]
            chain = parse_locale_chain_tokens(eff_raw_env_loc, eff_cfg, dialect=eff_dialect)
            loc = LocaleCatalog(loc_dicts, default_chain=chain)
        return _ResolvedWorkspaceBundle(hub=hub, agg=agg, loc=loc)

    def _for_module(module_id: ModuleId) -> ModuleRuntimeServices:
        if not isinstance(module_id, ModuleId):
            raise TypeError(f"module_id must be ModuleId, got {type(module_id).__name__}")
        step_loc = resolve_active_step_env_locale()
        eff_raw_env_loc = (
            step_loc
            if step_loc is not None
            else (None if (is_hot_container or locale_getter is not None) else read_public_env_value("YSCB_LOCALE"))
        )
        step_has_dialect = bool(
            step_loc is not None
            and any(tok.strip().lower().startswith("nouns-") for tok in step_loc.split(",") if tok.strip())
        )
        bound_dial = lookup_locale_getter_dialect(locale_getter) if locale_getter is not None else None
        if step_has_dialect or is_hot_container or (bound_dial is not None and bound_dial.is_daemon_host):
            eff_dial: Optional[str] = None
        elif bound_dial is not None:
            eff_dial = bound_dial.dialect
        elif locale_getter is not None:
            eff_dial = None
        else:
            eff_dial = resolve_workspace_host_dialect(yscb_root) or dialect
        injected_mode = (
            not owns_config_store
            and contributes_aggregator is not None
            and vfs_hub is not None
            and locale_getter is not None
        )
        with lock:
            direct_loc: Optional[LocaleCatalog] = None
            is_racy = False
            if injected_mode and locale_getter is not None and contributes_aggregator is not None:
                cur_loc = locale_getter()
                base_fp = f"inj:{id(contributes_aggregator)}@{contributes_aggregator.revision}:{id(vfs_hub)}:{id(cur_loc)}:{eff_cfg.fingerprint()}"
                if step_loc is None:
                    fp = f"{base_fp}:default"
                    direct_loc = cur_loc
                else:
                    fp = f"{base_fp}:step:{eff_dial or ''}:{eff_raw_env_loc or ''}"
            else:
                prev_sig = cached_surface_stat[0][0] if cached_surface_stat else None
                mods_fp, cur_cached_sig = _compute_modules_surface_fingerprint()
                is_racy = cur_cached_sig is None
                if prev_sig is None or cur_cached_sig is None or cur_cached_sig != prev_sig:
                    eff_cfg.reload()
                cfg_fp = eff_cfg.fingerprint()
                base_fp = f"{cfg_fp}:{mods_fp}"
                fp = f"{base_fp}:{eff_dial or ''}:{eff_raw_env_loc or ''}"
            if is_racy:
                cache.clear()
                cached_hub_agg.clear()
                cached_locale_dicts.clear()
                active_base_fp[0] = ""
                pinned_inj_refs.clear()
            else:
                if active_base_fp[0] != base_fp:
                    cache.clear()
                    if len(loggers_by_module) > 32:
                        installed_mids = set(discover_installed_manifests_map(yscb_root).keys())
                        for lk_pair in [k for k in loggers_by_module if k[0] not in installed_mids and k[0] != module_id]:
                            loggers_by_module.pop(lk_pair, None)
                    active_base_fp[0] = base_fp
                    if injected_mode and locale_getter is not None:
                        pinned_inj_refs[:] = [contributes_aggregator, vfs_hub, locale_getter()]
                    else:
                        pinned_inj_refs.clear()
                cached = cache.get((module_id, fp))
                if cached is not None:
                    return cached
            bundle = _resolve_hub_and_agg(
                base_fp, eff_raw_env_loc, eff_dial, pre_loc=direct_loc, cacheable=(not is_racy),
            )
            hub, agg, loc = bundle.hub, bundle.agg, bundle.loc
            scoped_vfs = hub.for_module(module_id)
            logs_hp = try_resolve_contained_subpath(yscb_root, ".cache", "logs", "modules", f"{module_id.value}.jsonl")
            if logs_hp is not None:
                log_key = (module_id, logs_hp.comparison_key)
                existing_logger = loggers_by_module.get(log_key)
                if existing_logger is None:
                    existing_logger = _RotatorStructuredLogger(module_id.value, logs_hp)
                    loggers_by_module[log_key] = existing_logger
                logger: StructuredLogger = existing_logger
            else:
                logger = _NullStructuredLogger(module_id.value)
            eff_cfg_mod = _safe_config_module_id(module_id)

            def _load_cfg(config_cls: type[object], _m: ModuleId = eff_cfg_mod) -> object:
                with lock:
                    eff_cfg.reload()
                    return eff_cfg.load_typed(_m, config_cls)

            def _load_contrib(_m: ModuleId = module_id, _agg: ContributesAggregator = agg) -> AggregatedContributes:
                return _agg.aggregate(_m)

            svc = ModuleRuntimeServices(
                module_id=module_id,
                workspace_root=yscb_root,
                vfs=scoped_vfs,
                logger=logger,
                locale=loc,
                config_loader=_load_cfg,
                contributes_loader=_load_contrib,
                profiler=_ActiveBoundProfiler(),
            )
            if not is_racy:
                if len(cache) >= 64:
                    cache.pop(next(iter(cache)), None)
                cache[(module_id, fp)] = svc
            return svc

    return _for_module


def build_workspace_module_services_factory(
    host_dir: HostPath,
    yscb_root: HostPath,
    *,
    config_store: Optional[ConfigStore] = None,
    contributes_aggregator: Optional[ContributesAggregator] = None,
    vfs_hub: Optional[VfsHub] = None,
    locale_getter: Optional[Callable[[], LocaleCatalog]] = None,
) -> Callable[[ModuleId], ModuleRuntimeServices]:
    """入雙根與宿主內核共享元件 -> 委派建立宿主端模組執行期服務工廠並綁定語系方言擁有者 -> 回工廠函式。"""
    fac = _create_workspace_services_factory_impl(
        host_dir,
        yscb_root,
        config_store=config_store,
        contributes_aggregator=contributes_aggregator,
        vfs_hub=vfs_hub,
        locale_getter=locale_getter,
    )
    if locale_getter is not None:
        bind_locale_getter_owner(fac, locale_getter)
    return fac


def build_worker_module_services_factory(
    host_dir: HostPath,
    yscb_root: HostPath,
    *,
    dialect: Optional[str] = None,
    is_hot_container: bool = False,
) -> Callable[[ModuleId], ModuleRuntimeServices]:
    """入雙根、方言與常駐容器旗標 -> 建立Tier1子進程對稱模組執行期服務工廠 -> 回工廠函式。"""
    return _create_workspace_services_factory_impl(
        host_dir,
        yscb_root,
        dialect=(None if is_hot_container else dialect),
        is_hot_container=is_hot_container,
    )


@contextmanager
def active_module_services_scope(services: ModuleRuntimeServices) -> Iterator[None]:
    """入ModuleRuntimeServices -> 壓入當前執行緒活躍服務棧並於finally彈出（無I/O） -> 產出上下文範圍。"""
    _ActiveServicesHolder.stack().append(
        _ActiveServicesEntry(services.workspace_root, services.module_id, lambda: services)
    )
    try:
        yield
    finally:
        _ActiveServicesHolder.stack().pop()


@contextmanager
def active_lazy_module_services_scope(
    workspace_root: HostPath,
    module_id: ModuleId,
    loader: Callable[[], ModuleRuntimeServices],
) -> Iterator[None]:
    """入倉根、ModuleId與惰性loader -> 壓入按需載入服務項至TLS棧並於finally彈出 -> 產出上下文範圍。"""
    _ActiveServicesHolder.stack().append(_ActiveServicesEntry(workspace_root, module_id, loader))
    try:
        yield
    finally:
        _ActiveServicesHolder.stack().pop()


def resolve_active_module_services(workspace_root: HostPath, module_id: ModuleId) -> ModuleRuntimeServices:
    """入倉根與ModuleId -> 逆序查找當前執行緒匹配之活躍服務，未命中則回退隔離預設服務 -> 回ModuleRuntimeServices。"""
    active_stack = _ActiveServicesHolder.stack()
    for entry in reversed(active_stack):
        if entry.module_id == module_id and entry.workspace_root == workspace_root:
            return entry.loader()
    if module_id.value == "standalone":
        for entry in reversed(active_stack):
            if entry.workspace_root == workspace_root:
                return entry.loader()
    return build_default_module_services(workspace_root, module_id)


@contextmanager
def active_step_caller_env_scope(caller_env: Mapping[str, str]) -> Iterator[None]:
    """入caller_env映射 -> 萃取淨化YSCB_LOCALE壓入TLS覆寫棧並於finally彈出 -> 產出上下文範圍。"""
    raw_loc = caller_env.get("YSCB_LOCALE")
    clean_loc = raw_loc.strip() if type(raw_loc) is str and raw_loc.strip() else None
    _ActiveServicesHolder.step_env_locales().append(clean_loc)
    try:
        yield
    finally:
        _ActiveServicesHolder.step_env_locales().pop()


def resolve_active_step_env_locale() -> Optional[str]:
    """無參 -> 讀取當前執行緒單步caller_env語系覆寫棧頂（無I/O） -> 回語系字串或None。"""
    stack = _ActiveServicesHolder.step_env_locales()
    return stack[-1] if stack else None


@contextmanager
def active_step_invocation_scope(
    caller_module: Optional[ModuleId],
    call_tree_id: Optional[str],
) -> Iterator[None]:
    """入父caller_module與call_tree_id -> 壓入TLS呼叫來源棧並於finally彈出 -> 產出上下文範圍。"""
    _ActiveServicesHolder.invocations().append((caller_module, call_tree_id))
    try:
        yield
    finally:
        _ActiveServicesHolder.invocations().pop()


def resolve_active_executing_module() -> Optional[ModuleId]:
    """無參 -> 讀取當前執行緒最內層執行中步驟或生命週期鉤子之ModuleId -> 回ModuleId或None。"""
    active_stack = _ActiveServicesHolder.stack()
    return active_stack[-1].module_id if active_stack else None


def resolve_active_caller_module() -> Optional[ModuleId]:
    """無參 -> 讀取當前執行緒巢狀呼叫之直接父層ModuleId -> 回ModuleId或None。"""
    inv = _ActiveServicesHolder.invocations()
    return inv[-1][0] if inv else None


def resolve_active_call_tree_id() -> Optional[str]:
    """無參 -> 讀取當前執行緒活躍步驟綁定之call_tree_id -> 回str或None。"""
    inv = _ActiveServicesHolder.invocations()
    return inv[-1][1] if inv else None


@contextmanager
def active_invocation_correlation_scope(ctx: InvocationCorrelationContext) -> Iterator[None]:
    """入InvocationCorrelationContext -> 壓入追蹤ID、Profiler與日誌路由至TLS棧並於finally彈出 -> 產出上下文範圍。"""
    _ActiveServicesHolder.correlations().append(ctx)
    try:
        yield
    finally:
        _ActiveServicesHolder.correlations().pop()


def resolve_active_correlation() -> Optional[InvocationCorrelationContext]:
    """無參 -> 讀取當前執行緒最內層活躍追蹤關聯上下文（無I/O） -> 回InvocationCorrelationContext或None。"""
    stack = _ActiveServicesHolder.correlations()
    return stack[-1] if stack else None


def resolve_active_profiler() -> Profiler:
    """無參 -> 回傳當前執行緒活躍追蹤關聯之Profiler，棧空時回退NullProfiler -> 回Profiler。"""
    corr = resolve_active_correlation()
    return corr.profiler if corr is not None else NullProfiler()


@contextmanager
def active_cross_workspace_call_scope(is_cross_workspace: bool) -> Iterator[None]:
    """is_cross_workspace 旗標 -> 壓入當前執行緒 TLS 棧並於 finally 彈出（無I/O） -> 保證巢狀例外安全。"""
    stack = _ActiveServicesHolder.cross_workspace_flags()
    stack.append(bool(is_cross_workspace))
    try:
        yield
    finally:
        stack.pop()


def is_active_cross_workspace_call() -> bool:
    """無參數 -> 讀當前執行緒 TLS 棧頂（無I/O） -> 棧頂為真回傳 True，空棧或為假回傳 False。"""
    stack = _ActiveServicesHolder.cross_workspace_flags()
    return bool(stack[-1]) if stack else False


__all__: tuple[str, ...] = (
    "BoundLocaleDialect",
    "ColdWorkspaceDialectState",
    "HOST_DIALECT_ENV_KEY",
    "InvocationCorrelationContext",
    "active_cross_workspace_call_scope",
    "active_invocation_correlation_scope",
    "active_lazy_module_services_scope",
    "active_module_services_scope",
    "active_step_caller_env_scope",
    "active_step_invocation_scope",
    "bind_locale_getter_dialect",
    "bind_locale_getter_owner",
    "build_default_module_services",
    "build_worker_module_services_factory",
    "build_workspace_module_services_factory",
    "is_active_cross_workspace_call",
    "lookup_cold_workspace_dialect",
    "lookup_cold_workspace_dialect_state",
    "lookup_locale_getter_dialect",
    "lookup_owner_locale_dialect",
    "register_workspace_host_dialect",
    "resolve_active_call_tree_id",
    "resolve_active_caller_module",
    "resolve_active_executing_module",
    "resolve_active_correlation",
    "resolve_active_module_services",
    "resolve_active_profiler",
    "resolve_active_step_env_locale",
    "resolve_explicit_workspace_host_dialect",
    "resolve_workspace_host_dialect",
    "unbind_locale_getter_dialect",
    "unbind_locale_getter_owner",
    "unregister_workspace_host_dialect",
    "unwrap_active_profiler",
)
