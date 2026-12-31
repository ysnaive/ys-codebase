"""職責：系統模組內核協作協定、弱引用綁定登錄表與全量系統任務DTO。
信任：DTO於建構期校驗純字串與整數邊界，登錄表隔離活躍與已關閉內核。
並發與I/O：登錄表以RLock保護弱引用映射，零磁碟I/O。
"""

from __future__ import annotations

import math
import threading
import weakref
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Annotated, ClassVar, Final, Iterable, Mapping, Optional, Protocol, Sequence, runtime_checkable

from core.execution.runtime import (
    SelfMutationScope,
    TaskRouteSpec,
)
from core.filesystem.space import (
    GitignoreMaterializer,
    SpaceRegistry,
    SpaceScanner,
    SpaceSpec,
)
from core.filesystem.vfs import (
    KernelVfs,
    ReadonlyPolicy,
    ScopedVfs,
    UriMountTable,
)
from core.foundation import (
    CancellationToken,
    ErrorCode,
    HostPath,
    INT64_MAX,
    INT64_MIN,
    JsonObject,
    ModuleId,
    SpaceId,
    YscbError,
    require_pure_int,
    require_pure_str,
    safe_real_to_float,
)
from core.metadata.config import (
    ConfigStore,
    ModuleManifest,
    SnapshotVault,
)
from core.metadata.contributes import ContributesAggregator
import core.packaging.env as _env
import core.packaging.installer as _installer
from core.surface.sdk import (
    Arg,
    ExitCodeProvider,
    HumanRenderable,
    MigrationRequest,
    Option,
    TaskGroup,
)
from core.surface.bootstrap.system_render import format_system_result_text


SPACE_MUTATION_LOCK: Final[str] = "core:space_state"

MUTATION_SCOPE_BY_TASK: Final[Mapping[str, SelfMutationScope]] = MappingProxyType({
    "core.reload": SelfMutationScope.MUTATES_MODULES,
    "core.restore": SelfMutationScope.MUTATES_MODULES,
    "core.remove": SelfMutationScope.MUTATES_MODULES,
    "core.purge": SelfMutationScope.MUTATES_MODULES,
    "core.env.repair": SelfMutationScope.MUTATES_MODULES,
    "core.env.gc": SelfMutationScope.MUTATES_MODULES,
    "core.install": SelfMutationScope.MUTATES_CORE,
    "core.update": SelfMutationScope.MUTATES_CORE,
    "core.rollback": SelfMutationScope.MUTATES_CORE,
})
INTERNAL_TRIGGER_TASKS: Final[frozenset[str]] = frozenset(
    {"core.watcher", "core.config.on_changed"}
)
KERNEL_ONLY_LOCK_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "yscb",
        "module",
        "module.mirror",
        "snapshot",
        "yscb.venv",
    }
)


class SystemKernelPort(Protocol):
    """內核協作Protocol，解耦WorkspaceKernel"""

    @property
    def is_closed(self) -> bool:
        """入self->讀關閉態->回bool"""
        ...

    @property
    def is_closing(self) -> bool:
        """入self->讀關閉中態->回bool"""
        ...

    @property
    def is_managed_child(self) -> bool:
        """入self->讀子分派態->回bool"""
        ...

    @property
    def host_dir(self) -> HostPath:
        """入self->讀宿主目錄->回HostPath"""
        ...

    @property
    def yscb_root(self) -> HostPath:
        """入self->讀控制面根->回HostPath"""
        ...

    @property
    def cache_dir(self) -> HostPath:
        """入self->讀快取目錄->回HostPath"""
        ...

    @property
    def config_store(self) -> ConfigStore:
        """入self->取組態庫->回ConfigStore"""
        ...

    @property
    def snapshot_vault(self) -> SnapshotVault:
        """入self->取快照庫->回SnapshotVault"""
        ...

    @property
    def contributes_aggregator(self) -> ContributesAggregator:
        """入self->取擴充聚合->回Aggregator"""
        ...

    @property
    def mount_table(self) -> UriMountTable:
        """入self->取掛載表->回UriMountTable"""
        ...

    @property
    def readonly_policy(self) -> ReadonlyPolicy:
        """入self->取唯讀策略->回ReadonlyPolicy"""
        ...

    @property
    def kernel_vfs(self) -> KernelVfs:
        """入self->取內核VFS->回KernelVfs"""
        ...

    def scoped_vfs_for_module(self, module_id: Optional[ModuleId]) -> ScopedVfs:
        """入ModuleId->建隔離VFS->回ScopedVfs"""
        ...

    @property
    def space_registry(self) -> SpaceRegistry:
        """入self->取空間表->回SpaceRegistry"""
        ...

    @property
    def space_scanner(self) -> SpaceScanner:
        """入self->取掃描器->回SpaceScanner"""
        ...

    @property
    def gitignore_materializer(self) -> GitignoreMaterializer:
        """入self->取忽略物化->回Materializer"""
        ...

    @property
    def env_pool(self) -> _env.ImmutableVenvPool:
        """入self->取環境池->回ImmutableVenvPool"""
        ...

    @property
    def env_probe(self) -> _env.EnvHealthProbe:
        """入self->取環境探針->回EnvHealthProbe"""
        ...

    @property
    def env_gc(self) -> _env.EnvGarbageCollector:
        """入self->取環境回收->回EnvGarbageCollector"""
        ...

    @property
    def package_engine(self) -> _installer.OfflinePackageEngine:
        """入self->取套件引擎->回OfflinePackageEngine"""
        ...

    def list_route_specs(self) -> Sequence[TaskRouteSpec]:
        """入self->列路由->回TaskRouteSpec序列"""
        ...

    def ensure_installed_tasks_indices(self, module_ids: Optional[Iterable[ModuleId]] = None) -> None:
        """入模組集->補索引檔->回None"""
        ...

    def resolve_module_config_type(self, module_id: ModuleId) -> Optional[type[object]]:
        """入ModuleId->查組態型別->回type"""
        ...

    def compile_module_source_contracts(
        self,
        module_id: ModuleId,
        source_dir: HostPath,
    ) -> CompileContractsOutput:
        """入模組ID與源碼路徑->校驗清單並隔離編譯契約->回CompileContractsOutput"""
        ...

    def invoke_internal_migration(
        self,
        module_id: ModuleId,
        mig_req: MigrationRequest,
        call_tree_id: Optional[str],
        *,
        cancel_token: Optional[CancellationToken] = None,
    ) -> None:
        """入模組,請求->跑遷移->回None/拋錯"""
        ...

    def installer_transaction_lock(self, cancel_token: Optional[CancellationToken] = None) -> AbstractContextManager[None]:
        """入權杖->取交易鎖->回管理器"""
        ...

    def space_sync_guard(self) -> AbstractContextManager[None]:
        """入self->取同步鎖->回管理器"""
        ...

    def has_running_daemon(self) -> bool:
        """入self->探Daemon->回bool"""
        ...

    def is_daemon_quiesced(self) -> bool:
        """入self->查靜默態->回bool"""
        ...

    def refresh_dynamic_spaces_only(self) -> tuple[str, ...]:
        """入self->刷動態空間->回str元組"""
        ...

    def reload_config_only(self, changed_paths: Sequence[str] = ()) -> bool:
        """入路徑->重載組態空間->回bool"""
        ...

    def evict_local_modules_before_remove(self, modules: Sequence[ModuleId]) -> None:
        """入模組集->逐本機容器->回None"""
        ...

    def reload_workspace_metadata(self) -> None:
        """入self->重載元資料->回None"""
        ...

    def schedule_post_close_daemon_sync(self, *, quiesced: bool, quiesce_epoch: Optional[int], core_restart: bool = False) -> None:
        """入參數->排程補發IPC->回None"""
        ...

    def flush_pending_daemon_sync(self) -> None:
        """入self->沖刷待發IPC->回None"""
        ...

    def rebuild_tasks_index_cache(self) -> None:
        """入self->重建索引快取->回None"""
        ...

    def set_dynamic_space(self, owner: ModuleId, name: str, spec: SpaceSpec) -> bool:
        """入owner,name,spec->寫空間->回bool"""
        ...

    def clear_dynamic_spaces(self, owner: ModuleId, name: Optional[str] = None, *, sync: bool = True) -> int:
        """入owner,name->清空間->回int"""
        ...

    def is_reserved_control_plane_path(
        self,
        hp: HostPath,
        *,
        owner: Optional[str] = None,
        allow_any_module_storage: bool = False,
    ) -> bool:
        """入HostPath,owner->判控制面->回bool"""
        ...

    def sync_gitignore_and_readonly(self) -> JsonObject:
        """入self->同步忽略唯讀->回JsonObject"""
        ...

    def collect_active_env_specs(self) -> tuple[_env.EnvSpec, ...]:
        """入self->收活躍環境->回EnvSpec元組"""
        ...

    def discover_installed_manifests(self) -> Mapping[ModuleId, ModuleManifest]:
        """入self->掃清單->回Manifest映射"""
        ...

    def spawn_or_run_daemon(
        self,
        *,
        console: bool,
        detach: bool,
        supervisor: bool = False,
        ttl_override_sec: Optional[float] = None,
    ) -> JsonObject:
        """入旗標->啟動Daemon->回JsonObject"""
        ...


class _SystemKernelRegistry:
    """內核LIFO弱引用表；RLock保護惰性建構"""

    _LOCK: ClassVar[threading.RLock] = threading.RLock()
    _STACKS_INSTANCE: ClassVar[Optional[dict[str, list[weakref.ReferenceType[SystemKernelPort]]]]] = None

    @classmethod
    def _stacks_locked(cls) -> dict[str, list[weakref.ReferenceType[SystemKernelPort]]]:
        """入持鎖態->惰性建表->回dict"""
        if cls._STACKS_INSTANCE is None:
            cls._STACKS_INSTANCE = {}
        return cls._STACKS_INSTANCE

    @classmethod
    def bind(cls, yscb_root: HostPath, kernel: SystemKernelPort) -> None:
        """入root,k->持鎖壓弱引用->回None"""
        key = yscb_root.comparison_key
        # Why: 以 _STACKS_INSTANCE=None 於 RLock 下惰性建表，避免類別定義期直接初始化可變容器。
        with cls._LOCK:
            cur = cls._stacks_locked().get(key, [])
            alive = [ref for ref in cur if (obj := ref()) is not None and not obj.is_closed and obj is not kernel]
            alive.append(weakref.ref(kernel))
            cls._stacks_locked()[key] = alive

    @classmethod
    def unbind(cls, yscb_root: HostPath, kernel: SystemKernelPort) -> None:
        """入root,k->持鎖刪弱引用->回None"""
        key = yscb_root.comparison_key
        with cls._LOCK:
            cur = cls._stacks_locked().get(key)
            if cur is None:
                return
            alive = [ref for ref in cur if (obj := ref()) is not None and not obj.is_closed and obj is not kernel]
            if alive:
                cls._stacks_locked()[key] = alive
            else:
                cls._stacks_locked().pop(key, None)

    @classmethod
    def lookup(cls, yscb_root: HostPath) -> Optional[SystemKernelPort]:
        """入root->持鎖取活躍內核->回Port"""
        key = yscb_root.comparison_key
        with cls._LOCK:
            cur = cls._stacks_locked().get(key)
            if cur is None:
                return None
            alive: list[weakref.ReferenceType[SystemKernelPort]] = []
            resolved: Optional[SystemKernelPort] = None
            for ref in cur:
                obj = ref()
                if obj is not None and not obj.is_closed:
                    alive.append(ref)
                    if not obj.is_closing and not obj.is_managed_child:
                        resolved = obj
            if alive:
                cls._stacks_locked()[key] = alive
            else:
                cls._stacks_locked().pop(key, None)
            return resolved

    @classmethod
    def require(cls, yscb_root: HostPath) -> SystemKernelPort:
        """入root->查活躍內核->回Port/拋錯"""
        found = cls.lookup(yscb_root)
        if found is not None:
            return found
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"No active WorkspaceKernel bound for '{yscb_root}'.",
        )


@runtime_checkable
class KernelOwnerModule(Protocol):
    """持有可選內核弱引用之系統模組協定"""

    @property
    def kernel(self) -> Optional[SystemKernelPort]:
        """入self->讀綁定內核->回選配Port"""
        ...


def resolve_bound_kernel(owner: TaskGroup | KernelOwnerModule, yscb_root: HostPath) -> SystemKernelPort:
    """入owner,root->取內核->回Port/拋錯"""
    mod = owner.parent_module if isinstance(owner, TaskGroup) else owner
    if isinstance(mod, KernelOwnerModule):
        bound_obj = mod.kernel
        if bound_obj is not None:
            if bound_obj.is_closed:
                raise YscbError(
                    ErrorCode.DAEMON_UNAVAILABLE,
                    f"WorkspaceKernel bound for '{yscb_root}' is already closed.",
                )
            if bound_obj.yscb_root == yscb_root:
                return bound_obj
    return _SystemKernelRegistry.require(yscb_root)


def bind_system_kernel(yscb_root: HostPath, kernel: SystemKernelPort) -> None:
    """入root,k->綁定系統內核->回None/拋錯"""
    _SystemKernelRegistry.bind(yscb_root, kernel)


def unbind_system_kernel(yscb_root: HostPath, kernel: SystemKernelPort) -> None:
    """入root,k->解綁系統內核->回None/拋錯"""
    _SystemKernelRegistry.unbind(yscb_root, kernel)


def lookup_active_system_kernel(yscb_root: HostPath) -> Optional[SystemKernelPort]:
    """入root->查詢系統內核->回Port/拋錯"""
    return _SystemKernelRegistry.lookup(yscb_root)


@dataclass(frozen=True, slots=True)
class SystemResultView(HumanRenderable, ExitCodeProvider):
    """任務結果與退出碼唯讀DTO"""

    summary: str
    data: JsonObject = field(default_factory=dict)
    code: int = 0

    def __post_init__(self) -> None:
        """入欄位->驗str與int->凍結/拋錯"""
        require_pure_str(self.summary, "SystemResultView.summary")
        require_pure_int(self.code, "SystemResultView.code", min_val=INT64_MIN, max_val=INT64_MAX)

    def render_text(self) -> str:
        """入self->依指令資料結構渲染人類可讀文字->回str"""
        return format_system_result_text(self.summary, self.data)

    def exit_code(self) -> int:
        """入self->讀退出碼->回int"""
        return self.code


@dataclass(frozen=True, slots=True)
class SetDynamicSpaceInput:
    """寫動態空間唯讀DTO"""

    owner: ModuleId
    name: str
    spec: SpaceSpec


@dataclass(frozen=True, slots=True)
class ClearDynamicSpaceInput:
    """清動態空間唯讀DTO"""

    owner: ModuleId
    name: Optional[str] = None


@dataclass(frozen=True, slots=True)
class SpaceScanInput:
    """SDK掃空間唯讀DTO"""

    space_id: Optional[str] = None
    force: bool = False


@dataclass(frozen=True, slots=True)
class SpaceResetCursorInput:
    """重置游標DTO；驗SpaceId"""

    space_id: str
    consumer: str

    def __post_init__(self) -> None:
        """入欄位->驗SpaceId->凍結/拋錯"""
        clean_sid = require_pure_str(self.space_id, "SpaceResetCursorInput.space_id", non_empty=True).strip()
        clean_cid = require_pure_str(self.consumer, "SpaceResetCursorInput.consumer", non_empty=True).strip()
        if not clean_sid or not clean_cid:
            raise ValueError("SpaceResetCursorInput space_id and consumer must be non-empty.")
        _ = SpaceId.parse(clean_sid)
        object.__setattr__(self, "space_id", clean_sid)
        object.__setattr__(self, "consumer", clean_cid)


@dataclass(frozen=True, slots=True)
class SpaceAckCursorInput:
    """CAS游標DTO；驗單調世代"""

    space: str
    consumer: str
    from_gen: int
    to_gen: int
    config_hash: str
    merkle_root: str

    def __post_init__(self) -> None:
        """入六欄->驗SpaceId世代->凍結/拋錯"""
        clean_space = require_pure_str(self.space, "SpaceAckCursorInput.space", non_empty=True).strip()
        if not clean_space:
            raise ValueError("SpaceAckCursorInput.space cannot be blank whitespace")
        _ = SpaceId.parse(clean_space)
        clean_consumer = require_pure_str(self.consumer, "SpaceAckCursorInput.consumer", non_empty=True).strip()
        if not clean_consumer:
            raise ValueError("SpaceAckCursorInput.consumer cannot be blank whitespace")
        fg = require_pure_int(self.from_gen, "SpaceAckCursorInput.from_gen", min_val=0)
        tg = require_pure_int(self.to_gen, "SpaceAckCursorInput.to_gen", min_val=0)
        if fg > tg:
            raise ValueError(f"SpaceAckCursorInput.from_gen ({fg}) cannot exceed to_gen ({tg})")
        cfg_h = require_pure_str(self.config_hash, "SpaceAckCursorInput.config_hash")
        merkle = require_pure_str(self.merkle_root, "SpaceAckCursorInput.merkle_root")
        object.__setattr__(self, "space", clean_space)
        object.__setattr__(self, "consumer", clean_consumer)
        object.__setattr__(self, "config_hash", cfg_h)
        object.__setattr__(self, "merkle_root", merkle)


@dataclass(frozen=True, slots=True)
class CompileContractsInput:
    """SDK編譯模組靜態契約唯讀輸入DTO"""

    module_id: str
    source_uri: str = ""


@dataclass(frozen=True, slots=True)
class CompileContractsOutput:
    """SDK編譯模組靜態契約唯讀輸出DTO"""

    module_id: str
    version: str
    tier: int
    tasks_index: JsonObject
    config_schema: Optional[JsonObject] = None
    contributes_schema: Optional[JsonObject] = None
    compiled_with: str = "core_subprocess"


@dataclass(frozen=True, slots=True)
class TasksListInput:
    """SDK查詢工作區已註冊任務元資料唯讀輸入DTO"""

    module_id: Optional[str] = None


@dataclass(frozen=True, slots=True)
class SpaceListInput:
    """SDK列空間唯讀DTO"""

    owner: Optional[str] = None


@dataclass(frozen=True, slots=True)
class SpaceStatusInput:
    """SDK空間狀態唯讀DTO"""

    space_id: str


@dataclass(frozen=True, slots=True)
class SpaceStatusBatchInput:
    """SDK批次空間狀態唯讀DTO"""

    space_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SpaceFilesInput:
    """SDK空間檔案唯讀DTO"""

    space_id: str
    pattern: Optional[str] = None
    include_hashes: bool = True


@dataclass(frozen=True, slots=True)
class SpaceFilesBatchInput:
    """SDK批次空間檔案唯讀DTO"""

    space_ids: tuple[str, ...]
    pattern: Optional[str] = None
    include_hashes: bool = True


@dataclass(frozen=True, slots=True)
class SpaceDiffInput:
    """SDK空間差異唯讀DTO"""

    space_id: str
    consumer: str


@dataclass(frozen=True, slots=True)
class SpaceDiffBatchInput:
    """SDK批次空間差異唯讀DTO"""

    space_ids: tuple[str, ...]
    consumer: str


@dataclass(frozen=True, slots=True)
class SpaceScanBatchInput:
    """SDK批次空間掃描DTO"""

    space_ids: tuple[str, ...]
    force: bool = False


@dataclass(frozen=True, slots=True)
class SpaceResolveUriInput:
    """SDK轉URI 唯讀DTO"""

    space_id: str
    rel_path: str


@dataclass(frozen=True, slots=True)
class SpaceResolveUrisInput:
    """SDK批次轉URI 唯讀DTO"""

    space_id: str
    rel_paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SpaceMatchSpacesInput:
    """SDK配對空間唯讀DTO"""

    target: str


@dataclass(frozen=True, slots=True)
class DaemonStartInput:
    """daemon start 唯讀DTO"""
    console: Annotated[bool, Option(summary="Run daemon supervisor in foreground console mode", group="mode")] = False
    detach: Annotated[bool, Option(short="d", summary="Spawn detached background daemon", group="mode")] = False
    supervisor: Annotated[
        bool,
        Option(long_name="supervisor", summary="[Internal] Detached background daemon supervisor entry", group="mode"),
    ] = False
    ttl_sec: Annotated[
        Optional[float],
        Option(short="t", long_name="ttl", summary="Override daemon idle timeout in seconds"),
    ] = None

    def __post_init__(self) -> None:
        """入欄位->驗選配ttl_sec為有限實數->凍結/拋錯"""
        if self.ttl_sec is not None:
            f_val = safe_real_to_float(self.ttl_sec, label="DaemonStartInput.ttl_sec")
            if not math.isfinite(f_val):
                raise ValueError(f"DaemonStartInput.ttl_sec must be finite, got {self.ttl_sec!r}")
            object.__setattr__(self, "ttl_sec", f_val)


@dataclass(frozen=True, slots=True)
class DaemonStopInput:
    """daemon stop 唯讀DTO"""
    force: Annotated[bool, Option(short="f", summary="Force immediate shutdown without draining")] = False


@dataclass(frozen=True, slots=True)
class DaemonReloadInput:
    """daemon reload 唯讀DTO"""
    modules: Annotated[tuple[str, ...], Arg(name="module", summary="Optional module IDs to reload")] = ()


@dataclass(frozen=True, slots=True)
class PackageListInput:
    """list選項唯讀DTO"""
    remote: Annotated[bool, Option(summary="Also query remote provider index")] = False


@dataclass(frozen=True, slots=True)
class PackageInstallInput:
    """install規格唯讀DTO"""
    specs: Annotated[tuple[str, ...], Arg(name="spec", summary="Package spec(s) <module[@constraint]>")]
    provider: Annotated[Optional[str], Option(summary="Override package provider URL or path")] = None
    force: Annotated[bool, Option(short="f", summary="Force reinstall even if version matches")] = False
    offline: Annotated[bool, Option(summary="Install strictly from local mirror/cache")] = False
    ignore_sha256: Annotated[bool, Option(summary="Skip archive SHA-256 verification")] = False


@dataclass(frozen=True, slots=True)
class PackageUpdateInput:
    """update選項唯讀DTO"""
    modules: Annotated[tuple[str, ...], Arg(name="module", summary="Optional module ID(s) to update")] = ()
    provider: Annotated[Optional[str], Option(summary="Override package provider URL or path")] = None
    offline: Annotated[bool, Option(summary="Update strictly from local mirror")] = False
    ignore_sha256: Annotated[bool, Option(summary="Skip archive SHA-256 verification")] = False


@dataclass(frozen=True, slots=True)
class PackageRestoreInput:
    """restore選項唯讀DTO"""
    provider: Annotated[Optional[str], Option(summary="Override package provider URL or path")] = None
    force: Annotated[bool, Option(short="f", summary="Force rematerialization of all modules")] = False
    offline: Annotated[bool, Option(summary="Restore strictly from local mirror")] = False
    ignore_sha256: Annotated[bool, Option(summary="Skip archive SHA-256 verification")] = False


@dataclass(frozen=True, slots=True)
class PackageRemoveInput:
    """remove選項唯讀DTO"""
    modules: Annotated[tuple[str, ...], Arg(name="module", summary="Target module ID(s)")]
    clean: Annotated[bool, Option(summary="Also clear cache:// and storage.local://")] = False
    force: Annotated[bool, Option(short="f", summary="Force removal despite reverse dependencies")] = False


@dataclass(frozen=True, slots=True)
class PackagePurgeInput:
    """purge高危唯讀DTO"""
    modules: Annotated[tuple[str, ...], Arg(name="module", summary="Target module ID(s) to permanently purge")]
    force: Annotated[bool, Option(short="f", summary="Force purge despite reverse dependencies")] = False


@dataclass(frozen=True, slots=True)
class DoctorInput:
    """doctor統一健康檢查唯讀DTO"""
    remote: Annotated[bool, Option(summary="Include optional remote provider and module health checks")] = False
    strict: Annotated[bool, Option(summary="Return exit code 1 when any warning or action_required item is reported")] = False


@dataclass(frozen=True, slots=True)
class PackageRollbackInput:
    """rollback快照唯讀DTO"""
    snapshot_id: Annotated[Optional[str], Arg(name="snapshot-id", summary="Optional snapshot ID (defaults to latest)")] = None


@dataclass(frozen=True, slots=True)
class ConfigModuleOptInput:
    """選配模組查詢唯讀DTO"""
    module: Annotated[Optional[str], Arg(name="module", summary="Optional target module ID")] = None


@dataclass(frozen=True, slots=True)
class ConfigGetInput:
    """config get 唯讀DTO"""
    module: Annotated[str, Arg(name="module", summary="Target module ID")]
    key: Annotated[str, Arg(name="key", summary="Dotted configuration key")]


@dataclass(frozen=True, slots=True)
class ConfigInspectInput:
    """config inspect 唯讀DTO"""
    module: Annotated[str, Arg(name="module", summary="Target module ID")]


@dataclass(frozen=True, slots=True)
class ConfigUnsetInput:
    """config unset 唯讀DTO"""
    module: Annotated[str, Arg(name="module", summary="Target module ID")]
    key: Annotated[str, Arg(name="key", summary="Dotted configuration key")]
    local: Annotated[bool, Option(summary="Remove from machine-local config.local/ layer")] = False


@dataclass(frozen=True, slots=True)
class ContributesCheckInput:
    """contributes check 唯讀DTO"""
    strict: Annotated[bool, Option(summary="Treat validation issues as strict errors")] = True


@dataclass(frozen=True, slots=True)
class ContributesInspectInput:
    """contributes inspect 唯讀DTO"""
    module: Annotated[str, Arg(name="module", summary="Target module ID")]
    provenance: Annotated[bool, Option(summary="Include field-level ProvenanceGraph")] = False


@dataclass(frozen=True, slots=True)
class UriResolveInput:
    """uri resolve 唯讀DTO"""
    uri: Annotated[str, Arg(name="uri", summary="Semantic URI to resolve")]


@dataclass(frozen=True, slots=True)
class UriFromPathInput:
    """uri to-uri 唯讀DTO"""
    path: Annotated[str, Arg(name="path", summary="Physical path to convert to SemanticUri")]


@dataclass(frozen=True, slots=True)
class FileLockPathOptInput:
    """file-lock選配唯讀DTO"""
    path: Annotated[Optional[str], Arg(name="path", summary="Optional target file path or URI")] = None


@dataclass(frozen=True, slots=True)
class FileLockPathReqInput:
    """file-lock必填唯讀DTO"""
    path: Annotated[str, Arg(name="path", summary="Target file path or URI")]


@dataclass(frozen=True, slots=True)
class FsSpacesInput:
    """fs spaces 唯讀DTO"""
    owner: Annotated[Optional[str], Option(summary="Filter spaces by owner module ID")] = None


@dataclass(frozen=True, slots=True)
class FsMatchInput:
    """fs match 唯讀DTO"""
    space_id: Annotated[str, Arg(name="space-id", summary="Target space (<owner>/<name>)")]
    target: Annotated[str, Arg(name="target", summary="Target physical path or URI")]


@dataclass(frozen=True, slots=True)
class FsLsInput:
    """fs ls 唯讀DTO"""
    space_id: Annotated[str, Arg(name="space-id", summary="Target space (<owner>/<name>)")]
    pattern: Annotated[Optional[str], Option(summary="Optional glob filter pattern")] = None


@dataclass(frozen=True, slots=True)
class FsHashInput:
    """fs hash 唯讀DTO"""
    space_id: Annotated[str, Arg(name="space-id", summary="Target space (<owner>/<name>)")]
    rel_path: Annotated[str, Arg(name="rel-path", summary="Relative path inside space")]


@dataclass(frozen=True, slots=True)
class FsSpaceOptInput:
    """fs status 唯讀DTO"""
    space_id: Annotated[Optional[str], Arg(name="space-id", summary="Optional space (<owner>/<name>)")] = None


@dataclass(frozen=True, slots=True)
class FsDiffInput:
    """fs diff 唯讀DTO"""
    space_id: Annotated[str, Arg(name="space-id", summary="Target space (<owner>/<name>)")]
    consumer: Annotated[str, Option(summary="Consumer cursor identifier")] = "cli"


@dataclass(frozen=True, slots=True)
class FsScanInput:
    """fs scan 唯讀DTO"""
    space_id: Annotated[Optional[str], Arg(name="space-id", summary="Optional space (<owner>/<name>)")] = None
    force: Annotated[bool, Option(short="f", summary="Force full content re-hash")] = False


@dataclass(frozen=True, slots=True)
class FsCleanInput:
    """fs clean 唯讀DTO"""
    space_id: Annotated[Optional[str], Arg(name="space-id", summary="Optional space (<owner>/<name>)")] = None
    consumer: Annotated[Optional[str], Option(summary="Optional consumer cursor to clear")] = None


@dataclass(frozen=True, slots=True)
class EnvCheckInput:
    """env check 唯讀DTO"""
    module: Annotated[Optional[str], Arg(name="module", summary="Optional module ID to check")] = None
    deep: Annotated[bool, Option(summary="Run subprocess deep import probe")] = False


@dataclass(frozen=True, slots=True)
class EnvRepairInput:
    """env repair 唯讀DTO"""
    module: Annotated[str, Arg(name="module", summary="Target Tier 1 module ID to repair")]
    offline: Annotated[bool, Option(summary="Repair using cached wheels only")] = False


@dataclass(frozen=True, slots=True)
class EnvGcInput:
    """env gc 唯讀DTO"""
    all_inactive: Annotated[bool, Option(long_name="all", summary="Purge all inactive environments ignoring grace window")] = False


@dataclass(frozen=True, slots=True)
class WatcherTriggerInput:
    """髒路徑觸發唯讀DTO"""
    changed_paths: tuple[str, ...] = ()
    startup_catchup: bool = False


@dataclass(frozen=True, slots=True)
class ConfigChangedTriggerInput:
    """組態變更觸發唯讀DTO"""
    changed_paths: tuple[str, ...] = ()
