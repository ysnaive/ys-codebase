"""職責：定義內建擴充點、SDK 弱引用表、跨工作區 TLS 棧、保留路徑守門與清單／語系載入；不做拓撲聚合。
信任：HostPath/ConfigStore 已驗型別；manifest/語系 JSON 與候選路徑不可信，強制 O_NOFOLLOW 與限額檢查。
並發與 I/O：各註冊表以獨立 Lock 護弱引用且鎖內無 I/O；TLS 棧執行緒隔離；掃描皆唯讀。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import threading
from typing import Callable, ClassVar, Final, Iterator, Mapping, Optional, Sequence, TypeAlias
import weakref

from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    try_resolve_contained_subpath,
)
from core.foundation import (
    HostPath,
    LocaleCatalog,
    ModuleId,
    SemVer4,
    YscbError,
    strict_parse_json_object,
)
from core.metadata.config import ConfigStore, ModuleManifest, parse_locale_chain_tokens, parse_manifest_dict
from core.metadata.contributes.aggregator import ContributesAggregator
from core.metadata.contributes.spec import ExtensionPointSpec, MergeStrategy

_CORE_ID: Final[ModuleId] = ModuleId("core")
_MODULES_DIR: Final[str] = ".modules"

SdkCoreSessionFactory: TypeAlias = Callable[
    [HostPath, HostPath],
    Optional[tuple[object, Callable[[], None]]],
]
SdkChildDispatcherFactory: TypeAlias = Callable[
    [Optional[HostPath], HostPath],
    Optional[tuple[Callable[[HostPath], object], Callable[[], None]]],
]


# Why: 以 WeakKeyDictionary 解耦跨層回呼，避免反向匯入與碰 obj._private 且防洩漏。
class _SdkCoreSessionRegistry:
    """SDK 控制反轉註冊表。Post-init Invariants：受 _LOCK 保護且僅持弱引用。"""

    _LOCK: ClassVar[threading.Lock] = threading.Lock()
    _FACTORY: ClassVar[Optional[SdkCoreSessionFactory]] = None
    _CHILD_DISP_FACTORY: ClassVar[Optional[SdkChildDispatcherFactory]] = None
    _POST_CALL_HOOKS: ClassVar[weakref.WeakKeyDictionary[object, Callable[[], None]]] = weakref.WeakKeyDictionary()
    _DISPATCHER_BINDERS: ClassVar[weakref.WeakKeyDictionary[object, Callable[[object], None]]] = (
        weakref.WeakKeyDictionary()
    )
    _MODULES_BINDERS: ClassVar[weakref.WeakKeyDictionary[object, Callable[[Sequence[object]], None]]] = (
        weakref.WeakKeyDictionary()
    )
    _MODULE_CONTRACTS: ClassVar[
        weakref.WeakKeyDictionary[object, tuple[Optional[type[object]], tuple[ExtensionPointSpec[object], ...]]]
    ] = weakref.WeakKeyDictionary()

    @classmethod
    def register(cls, factory: Optional[SdkCoreSessionFactory]) -> None:
        """可選 SdkCoreSessionFactory -> 驗 callable 持 _LOCK 寫 _FACTORY（無I/O） -> 非可呼叫拋 TypeError。"""
        if factory is not None and not callable(factory):
            raise TypeError("SdkCoreSessionFactory must be callable or None")
        with cls._LOCK:
            cls._FACTORY = factory

    @classmethod
    def resolve(cls) -> Optional[SdkCoreSessionFactory]:
        """無參數 -> 持 _LOCK 讀 _FACTORY（無I/O） -> 回傳 SdkCoreSessionFactory 或 None 不拋錯。"""
        with cls._LOCK:
            return cls._FACTORY

    @classmethod
    def register_child_factory(cls, factory: Optional[SdkChildDispatcherFactory]) -> None:
        """可選 SdkChildDispatcherFactory -> 驗 callable 持 _LOCK 寫 _CHILD_DISP_FACTORY（無I/O） -> 違規拋 TypeError。"""
        if factory is not None and not callable(factory):
            raise TypeError("SdkChildDispatcherFactory must be callable or None")
        with cls._LOCK:
            cls._CHILD_DISP_FACTORY = factory

    @classmethod
    def resolve_child_factory(cls) -> Optional[SdkChildDispatcherFactory]:
        """無參數 -> 持 _LOCK 讀 _CHILD_DISP_FACTORY（無I/O） -> 回傳 SdkChildDispatcherFactory 或 None。"""
        with cls._LOCK:
            return cls._CHILD_DISP_FACTORY

    @classmethod
    def register_post_call_hook(cls, core_module: object, hook: Callable[[], None]) -> None:
        """core_module 與 hook -> 驗 callable 持 _LOCK 寫 _POST_CALL_HOOKS（無I/O） -> 違規拋 TypeError。"""
        if not callable(hook):
            raise TypeError("SDK core post-call hook must be callable")
        with cls._LOCK:
            cls._POST_CALL_HOOKS[core_module] = hook

    @classmethod
    def resolve_post_call_hook(cls, core_module: object) -> Optional[Callable[[], None]]:
        """core_module -> 持 _LOCK 查 _POST_CALL_HOOKS（無I/O） -> 回傳掛鉤或 None，不可弱引用拋 TypeError。"""
        with cls._LOCK:
            return cls._POST_CALL_HOOKS.get(core_module)

    @classmethod
    def register_dispatcher_binder(cls, core_module: object, binder: Callable[[object], None]) -> None:
        """core_module 與 binder -> 驗 callable 持 _LOCK 寫 _DISPATCHER_BINDERS（無I/O） -> 違規拋 TypeError。"""
        if not callable(binder):
            raise TypeError("SDK core dispatcher binder must be callable")
        with cls._LOCK:
            cls._DISPATCHER_BINDERS[core_module] = binder

    @classmethod
    def resolve_dispatcher_binder(cls, core_module: object) -> Optional[Callable[[object], None]]:
        """core_module -> 持 _LOCK 查 _DISPATCHER_BINDERS（無I/O） -> 回傳 binder 或 None，不可弱引用拋 TypeError。"""
        with cls._LOCK:
            return cls._DISPATCHER_BINDERS.get(core_module)

    @classmethod
    def register_modules_binder(cls, core_module: object, binder: Callable[[Sequence[object]], None]) -> None:
        """core_module 與 binder -> 驗 callable 持 _LOCK 寫 _MODULES_BINDERS（無I/O） -> 違規拋 TypeError。"""
        if not callable(binder):
            raise TypeError("SDK core modules binder must be callable")
        with cls._LOCK:
            cls._MODULES_BINDERS[core_module] = binder

    @classmethod
    def resolve_modules_binder(cls, core_module: object) -> Optional[Callable[[Sequence[object]], None]]:
        """core_module -> 持 _LOCK 查 _MODULES_BINDERS（無I/O） -> 回傳 binder 或 None，不可弱引用拋 TypeError。"""
        with cls._LOCK:
            return cls._MODULES_BINDERS.get(core_module)

    @classmethod
    def register_contracts(
        cls,
        yscb_module: object,
        config_type: Optional[type[object]],
        extension_points: Sequence[ExtensionPointSpec[object]],
    ) -> None:
        """yscb_module、config_type 與擴充點 -> 轉 tuple 持 _LOCK 寫 _MODULE_CONTRACTS（無I/O） -> 違規拋 TypeError。"""
        with cls._LOCK:
            cls._MODULE_CONTRACTS[yscb_module] = (config_type, tuple(extension_points))

    @classmethod
    def lookup_contracts(
        cls, yscb_module: object,
    ) -> tuple[Optional[type[object]], tuple[ExtensionPointSpec[object], ...]]:
        """yscb_module -> 持 _LOCK 查 _MODULE_CONTRACTS（無I/O） -> 回傳契約二元組，未命中回傳 (None, ())。"""
        with cls._LOCK:
            found = cls._MODULE_CONTRACTS.get(yscb_module)
        return found if found is not None else (None, ())


def register_sdk_core_session_factory(factory: Optional[SdkCoreSessionFactory]) -> None:
    """SdkCoreSessionFactory 或 None -> 委派 Registry.register 加鎖寫入（無I/O） -> 非可呼叫拋 TypeError。"""
    _SdkCoreSessionRegistry.register(factory)


def resolve_sdk_core_session_factory() -> Optional[SdkCoreSessionFactory]:
    """無參數 -> 委派 Registry.resolve 加鎖讀會話工廠（無I/O） -> 回傳已註冊工廠或 None 不拋錯。"""
    return _SdkCoreSessionRegistry.resolve()


def register_sdk_child_dispatcher_factory(factory: Optional[SdkChildDispatcherFactory]) -> None:
    """SdkChildDispatcherFactory 或 None -> 委派 register_child_factory 加鎖設定（無I/O） -> 違規拋 TypeError。"""
    _SdkCoreSessionRegistry.register_child_factory(factory)


def resolve_sdk_child_dispatcher_factory() -> Optional[SdkChildDispatcherFactory]:
    """無參數 -> 委派 resolve_child_factory 加鎖讀子派發器工廠（無I/O） -> 回傳工廠或 None 不拋錯。"""
    return _SdkCoreSessionRegistry.resolve_child_factory()


def register_sdk_core_post_call_hook(core_module: object, hook: Callable[[], None]) -> None:
    """CoreSystemModule 與 hook -> 委派 register_post_call_hook 加鎖綁定（無I/O） -> 違規拋 TypeError。"""
    _SdkCoreSessionRegistry.register_post_call_hook(core_module, hook)


def resolve_sdk_core_post_call_hook(core_module: object) -> Optional[Callable[[], None]]:
    """CoreSystemModule -> 委派 resolve_post_call_hook 加鎖查表（無I/O） -> 回傳同步掛鉤或 None。"""
    return _SdkCoreSessionRegistry.resolve_post_call_hook(core_module)


def register_sdk_core_dispatcher_binder(core_module: object, binder: Callable[[object], None]) -> None:
    """CoreSystemModule 與 binder -> 委派 register_dispatcher_binder 加鎖綁定（無I/O） -> 違規拋 TypeError。"""
    _SdkCoreSessionRegistry.register_dispatcher_binder(core_module, binder)


def resolve_sdk_core_dispatcher_binder(core_module: object) -> Optional[Callable[[object], None]]:
    """CoreSystemModule -> 委派 resolve_dispatcher_binder 加鎖查表（無I/O） -> 回傳派發器 binder 或 None。"""
    return _SdkCoreSessionRegistry.resolve_dispatcher_binder(core_module)


def register_sdk_core_modules_binder(core_module: object, binder: Callable[[Sequence[object]], None]) -> None:
    """CoreSystemModule 與 binder -> 委派 register_modules_binder 加鎖綁定（無I/O） -> 違規拋 TypeError。"""
    _SdkCoreSessionRegistry.register_modules_binder(core_module, binder)


def resolve_sdk_core_modules_binder(core_module: object) -> Optional[Callable[[Sequence[object]], None]]:
    """CoreSystemModule -> 委派 resolve_modules_binder 加鎖查表（無I/O） -> 回傳模組 binder 或 None。"""
    return _SdkCoreSessionRegistry.resolve_modules_binder(core_module)


def register_compiled_module_contracts(
    yscb_module: object,
    *,
    config_type: Optional[type[object]] = None,
    extension_points: Sequence[ExtensionPointSpec[object]] = (),
) -> None:
    """YscbModule、config_type 與擴充點 -> 委派 register_contracts 加鎖綁定（無I/O） -> 違規拋 TypeError。"""
    _SdkCoreSessionRegistry.register_contracts(yscb_module, config_type, extension_points)


def lookup_compiled_module_contracts(
    yscb_module: object,
) -> tuple[Optional[type[object]], tuple[ExtensionPointSpec[object], ...]]:
    """YscbModule -> 委派 lookup_contracts 加鎖查組態與擴充點（無I/O） -> 未註冊回傳 (None, ())。"""
    return _SdkCoreSessionRegistry.lookup_contracts(yscb_module)


class _ManagedChildDispatcherRegistry:
    """納管子派發器註冊表。Post-init Invariants：受 _LOCK 保護且僅持 WeakSet。"""

    _LOCK: ClassVar[threading.Lock] = threading.Lock()
    _INSTANCES: ClassVar[weakref.WeakSet[object]] = weakref.WeakSet()

    @classmethod
    def register(cls, dispatcher: object) -> None:
        """可弱引用子 dispatcher -> 持 _LOCK 加入 _INSTANCES 弱集合（無I/O） -> 不可弱引用拋 TypeError。"""
        with cls._LOCK:
            cls._INSTANCES.add(dispatcher)

    @classmethod
    def contains(cls, dispatcher: object) -> bool:
        """dispatcher -> 持 _LOCK 查是否於 _INSTANCES 弱集合（無I/O） -> 回傳 bool，不可弱引用拋 TypeError。"""
        with cls._LOCK:
            return dispatcher in cls._INSTANCES


def register_managed_child_dispatcher(dispatcher: object) -> None:
    """子 RuntimeDispatcher -> 委派 Registry.register 加鎖標記納管（無I/O） -> 不可弱引用拋 TypeError。"""
    _ManagedChildDispatcherRegistry.register(dispatcher)


def is_managed_child_dispatcher(dispatcher: object) -> bool:
    """dispatcher -> 委派 Registry.contains 加鎖查詢弱集合（無I/O） -> 回傳是否屬父內核納管 bool。"""
    return _ManagedChildDispatcherRegistry.contains(dispatcher)


class _CrossWorkspaceCallTls(threading.local):
    """跨工作區 TLS 容器。Post-init Invariants：各執行緒獨立 list[bool]，零共享。"""
    def __init__(self) -> None:
        """執行緒首次存取觸發 -> 初始化父類並建空 flags: list[bool]（無鎖無I/O） -> 保證空棧不拋錯。"""
        super().__init__()
        self.flags: list[bool] = []


# Why: 靜態守門禁止模組頂層直接呼叫自訂可變容器建構子，須以 Holder + _LOCK 惰性建立 TLS 實例。
class _CrossWorkspaceCallHolder:
    """_CrossWorkspaceCallTls 持有器。Post-init Invariants：_TLS 建立後恆非空。"""

    _TLS: ClassVar[Optional[_CrossWorkspaceCallTls]] = None
    _LOCK: ClassVar[threading.Lock] = threading.Lock()

    @classmethod
    def flags(cls) -> list[bool]:
        """無參數 -> 以 _LOCK 雙重檢查建立 _TLS 並取當前執行緒 flags（無I/O） -> 回傳 list[bool] 不拋錯。"""
        if cls._TLS is None:
            with cls._LOCK:
                if cls._TLS is None:
                    cls._TLS = _CrossWorkspaceCallTls()
        return cls._TLS.flags


@contextmanager
def active_cross_workspace_call_scope(is_cross_workspace: bool) -> Iterator[None]:
    """is_cross_workspace 旗標 -> 壓入當前執行緒 TLS 棧並於 finally 彈出（無I/O） -> 保證巢狀例外安全。"""
    stack = _CrossWorkspaceCallHolder.flags()
    stack.append(bool(is_cross_workspace))
    try:
        yield
    finally:
        stack.pop()


def is_active_cross_workspace_call() -> bool:
    """無參數 -> 讀當前執行緒 TLS 棧頂（無I/O） -> 棧頂為真回傳 True，空棧或為假回傳 False。"""
    stack = _CrossWorkspaceCallHolder.flags()
    return bool(stack[-1]) if stack else False


_PROTECTED_YSCB_SUBTREES: Final[tuple[str, ...]] = (
    ".modules",
    ".build",
    ".mirror",
    ".snapshots",
    ".temp",
    ".venv",
    "config/core",
    ".config.local/core",
    "storage/core",
    "storage/project",
    ".storage.local/core",
    ".storage.local/project",
    ".cache/core",
    ".cache/project",
    ".cache/locks",
    ".cache/wheels",
    ".cache/daemon",
    ".cache/logs",
    ".cache/tasks.index.json",
)
_RESERVED_STORAGE_SECOND_SEGS: Final[frozenset[str]] = frozenset(
    {"core", "locks", "wheels", "daemon", "logs", "project"}
)
_ISOLATED_YSCB_SUBTREES: Final[tuple[str, ...]] = (
    "config",
    ".config.local",
    "storage",
    ".storage.local",
    ".cache",
)
_HOST_CONTROL_FILENAMES: Final[frozenset[str]] = frozenset(
    {
        "yscb.config.json",
        "yscb.config.local.json",
        "yscb.py",
        ".gitignore",
    }
)


_PROTECTED_YSCB_SUBTREES_CF: Final[tuple[str, ...]] = tuple(s.casefold() for s in _PROTECTED_YSCB_SUBTREES)
_ISOLATED_YSCB_SUBTREES_CF: Final[tuple[str, ...]] = tuple(s.casefold() for s in _ISOLATED_YSCB_SUBTREES)
_HOST_CONTROL_FILENAMES_CF: Final[frozenset[str]] = frozenset(n.casefold() for n in _HOST_CONTROL_FILENAMES)


# Why: 全程 casefold 比對，防大小寫不敏感系統繞過 .git、config 或跨模組 storage 隔離。
def is_control_plane_reserved_path(
    hp: HostPath,
    *,
    yscb_root: HostPath,
    host_dir: HostPath,
    project_root: Optional[HostPath],
    project_root_disabled: bool = False,
    owner: Optional[str] = None,
    allow_any_module_storage: bool = False,
    authorized_schemes: frozenset[str] = frozenset(),
) -> bool:
    """HostPath、邊界與 owner -> 以 casefold 比對 .git、保護樹與跨模組區（無I/O） -> 觸禁區回傳 True。"""
    if owner == "core":
        return False
    p = hp.path
    yscb_p = yscb_root.path
    host_p = host_dir.path
    if p in yscb_p.parents or p in host_p.parents or p == host_p:
        return True
    eff_proj_p: Optional[Path] = (
        None
        if project_root_disabled
        else (project_root.path if project_root is not None else None)
    )
    if p == yscb_p or yscb_p in p.parents:
        rel_parts = () if p == yscb_p else p.relative_to(yscb_p).parts
        norm_segs = [seg.casefold() for seg in rel_parts if seg and seg != "."]
        if not norm_segs or any(seg == ".git" for seg in norm_segs):
            return True
        norm_rel = "/".join(norm_segs)
        for prot_norm in _PROTECTED_YSCB_SUBTREES_CF:
            if (
                norm_rel == prot_norm
                or norm_rel.startswith(f"{prot_norm}/")
                or prot_norm.startswith(f"{norm_rel}/")
            ):
                return True
        iso_norms = _ISOLATED_YSCB_SUBTREES_CF
        iso_hit = any(
            norm_rel == iso_n or norm_rel.startswith(f"{iso_n}/") or iso_n.startswith(f"{norm_rel}/")
            for iso_n in iso_norms
        )
        if iso_hit:
            top = norm_segs[0]
            if top in ("config", ".config.local"):
                return True
            if allow_any_module_storage:
                if not (
                    len(norm_segs) >= 3
                    and top in ("storage", ".storage.local", ".cache")
                ):
                    return True
                seg_mod = rel_parts[1] if len(rel_parts) >= 2 else ""
                if seg_mod.casefold() in _RESERVED_STORAGE_SECOND_SEGS:
                    return True
                try:
                    _ = ModuleId(seg_mod)
                except ValueError:
                    return True
            else:
                if owner is None or owner in ("", "project"):
                    return True
                owner_nc = owner.casefold()
                allowed_prefixes = (
                    f"storage/{owner_nc}",
                    f".storage.local/{owner_nc}",
                    f".cache/{owner_nc}",
                )
                if not any(norm_rel == pfx or norm_rel.startswith(f"{pfx}/") for pfx in allowed_prefixes):
                    return True
        else:
            top_seg = norm_segs[0]
            if top_seg in _HOST_CONTROL_FILENAMES_CF or top_seg.startswith((".staging_", ".tmp_")) or top_seg == ".yscbignore":
                return True
            overlaps_project = (
                eff_proj_p is not None
                and (yscb_p == eff_proj_p or yscb_p in eff_proj_p.parents)
                and (p == eff_proj_p or eff_proj_p in p.parents)
            )
            if top_seg == "source":
                is_own_source = (
                    owner is not None
                    and owner not in ("", "project")
                    and len(norm_segs) >= 2
                    and norm_segs[1] == owner.casefold()
                )
                if not (
                    overlaps_project
                    or allow_any_module_storage
                    or ("module.source" in authorized_schemes)
                    or is_own_source
                ):
                    return True
            elif yscb_p == host_p or owner is None:
                if not (overlaps_project or allow_any_module_storage):
                    return True
    elif host_p in p.parents and not allow_any_module_storage:
        if eff_proj_p is None or not (p == eff_proj_p or eff_proj_p in p.parents):
            return True

    if p.parent == host_p and p.name.casefold() in _HOST_CONTROL_FILENAMES_CF:
        return True
    if project_root is not None and p.parent == project_root.path and p.name.casefold() == ".gitignore":
        return True
    for base_dir in (host_p, project_root.path if project_root is not None else None):
        if base_dir is None:
            continue
        try:
            rel_parts_out = p.relative_to(base_dir).parts
        except ValueError:
            continue
        if any(seg.casefold() == ".git" for seg in rel_parts_out):
            return True
    return False



@dataclass(frozen=True, slots=True)
class CoreUriSchemeContribution:
    """uri_schemes 項目契約。Post-init Invariants：frozen/slots 不可變。"""

    token: Optional[str] = None
    target_uri: Optional[str] = None
    config_binding: Optional[str] = None
    provider_module: Optional[str] = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class CoreSpaceContribution:
    """spaces 項目契約。Post-init Invariants：frozen/slots 不可變。"""

    entries: tuple[str, ...] = ()
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    presets: tuple[str, ...] = ()
    compose: tuple[str, ...] = ()
    watch: Optional[bool] = None
    hash_policy: str = "adaptive"
    description: str = ""


def core_builtin_extension_points() -> tuple[ExtensionPointSpec[object], ...]:
    """無參數 -> 組裝 uri_schemes、spaces、locales 三項 ExtensionPointSpec（無I/O） -> 回傳元組。"""
    return (
        ExtensionPointSpec(
            name="uri_schemes",
            payload_type=dict[str, CoreUriSchemeContribution],
            description="Semantic VFS URI scheme declarations contributed to core.",
            merge_strategy=MergeStrategy.UNIQUE,
        ),
        ExtensionPointSpec(
            name="spaces",
            payload_type=dict[str, CoreSpaceContribution],
            description="Logical file space declarations contributed to core.",
            merge_strategy=MergeStrategy.BUCKET_BY_DONOR,
        ),
        ExtensionPointSpec(
            name="locales",
            payload_type=dict[str, str],
            description="Module locale dictionary file pointers contributed to core.",
            merge_strategy=MergeStrategy.BUCKET_BY_DONOR,
        ),
    )


def discover_installed_manifests_map(yscb_root: HostPath) -> dict[ModuleId, ModuleManifest]:
    """yscb_root -> O_NOFOLLOW 限額掃 .modules/*/manifest.json 並補 core（唯讀I/O） -> 回傳清單 dict。"""
    mods_hp = try_resolve_contained_subpath(yscb_root, _MODULES_DIR)
    found: dict[ModuleId, ModuleManifest] = {}
    if mods_hp is not None and os.path.isdir(str(mods_hp)) and not is_symlink_or_reparse(str(mods_hp)):
        try:
            with os.scandir(str(mods_hp)) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            entries = []
        for ent in entries:
            if ent.name.startswith(".") or ent.is_symlink() or is_symlink_or_reparse(ent.path):
                continue
            try:
                if not ent.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            mf_path = Path(ent.path) / "manifest.json"
            try:
                raw = read_nofollow_regular_bytes(str(mf_path), max_bytes=MAX_JSON_FILE_BYTES)
            except OSError:
                raw = None
            if raw is None:
                continue
            try:
                parsed = strict_parse_json_object(raw.decode("utf-8"))
                mf = parse_manifest_dict(parsed)
            except (UnicodeDecodeError, ValueError, YscbError):
                continue
            if mf.id.value == ent.name:
                found[mf.id] = mf
    if _CORE_ID not in found:
        found[_CORE_ID] = ModuleManifest(
            id=_CORE_ID,
            version=SemVer4.parse("2.0.0.0"),
            description="YS-Codebase Core Microkernel",
        )
    return found


def _read_string_kv_json(file_path: str) -> dict[str, str]:
    """JSON 路徑 -> read_nofollow_regular_bytes 限額讀非空純 str 鍵值（唯讀I/O） -> 異常回傳空 dict。"""
    try:
        raw = read_nofollow_regular_bytes(file_path, max_bytes=MAX_JSON_FILE_BYTES)
    except OSError:
        return {}
    if raw is None:
        return {}
    try:
        parsed = strict_parse_json_object(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    return {k: v for k, v in parsed.items() if type(k) is str and bool(k.strip()) and type(v) is str}


def scan_workspace_locale_dictionaries(
    yscb_root: HostPath,
    *,
    contributes_aggregator: Optional[ContributesAggregator] = None,
) -> dict[ModuleId, dict[str, dict[str, str]]]:
    """yscb_root 與聚合器 -> 讀 core.locales 語系檔並補掃 locales/*.json（唯讀I/O） -> 回傳三層 dict。"""
    dicts: dict[ModuleId, dict[str, dict[str, str]]] = {}
    mods_hp = try_resolve_contained_subpath(yscb_root, _MODULES_DIR)
    contributed_locales: Mapping[str, object] = {}
    if contributes_aggregator is not None:
        try:
            core_agg = contributes_aggregator.aggregate(_CORE_ID, strict=False)
            raw_loc_bucket = core_agg.raw_merged.get("locales")
            if isinstance(raw_loc_bucket, Mapping):
                contributed_locales = raw_loc_bucket
        except YscbError:
            contributed_locales = {}

    if mods_hp is not None and os.path.isdir(str(mods_hp)) and not is_symlink_or_reparse(str(mods_hp)):
        bound_locale_files: dict[ModuleId, set[str]] = {}
        for donor_key, ptr_map in sorted(contributed_locales.items()):
            if donor_key == "project" or type(donor_key) is not str or not isinstance(ptr_map, Mapping):
                continue
            try:
                donor_id = ModuleId(donor_key)
            except ValueError:
                continue
            donor_root = try_resolve_contained_subpath(mods_hp, donor_id.value)
            if donor_root is None or not os.path.isdir(str(donor_root)) or is_symlink_or_reparse(str(donor_root)):
                continue
            lang_map: dict[str, dict[str, str]] = {}
            donor_bound = bound_locale_files.setdefault(donor_id, set())
            for lang_id, rel_ptr in sorted(ptr_map.items()):
                if type(lang_id) is not str or not lang_id.strip() or type(rel_ptr) is not str:
                    continue
                rel_parts = tuple(p for p in rel_ptr.replace("\\", "/").split("/") if p)
                if not rel_parts:
                    continue
                target_hp = try_resolve_contained_subpath(donor_root, *rel_parts)
                if target_hp is None or is_symlink_or_reparse(str(target_hp)):
                    continue
                donor_bound.add(target_hp.comparison_key)
                if lang_id == "definition":
                    continue
                kv = _read_string_kv_json(str(target_hp))
                if kv:
                    lang_map[lang_id.strip()] = kv
            if lang_map:
                dicts[donor_id] = lang_map

        try:
            with os.scandir(str(mods_hp)) as it:
                mod_entries = sorted(it, key=lambda e: e.name)
        except OSError:
            mod_entries = []
        for ent in mod_entries:
            if ent.name.startswith(".") or ent.is_symlink() or is_symlink_or_reparse(ent.path):
                continue
            try:
                mod_id = ModuleId(ent.name)
            except ValueError:
                continue
            loc_dir = Path(ent.path) / "locales"
            if not loc_dir.is_dir() or is_symlink_or_reparse(str(loc_dir)):
                continue
            lang_map = dicts.setdefault(mod_id, {})
            try:
                with os.scandir(loc_dir) as lit:
                    loc_files = sorted(lit, key=lambda f: f.name)
            except OSError:
                loc_files = []
            for lf in loc_files:
                if not lf.name.endswith(".json") or lf.is_symlink() or is_symlink_or_reparse(lf.path):
                    continue
                stem = lf.name[:-5].strip()
                if not stem or stem == "definition" or stem in lang_map:
                    continue
                mod_bound = bound_locale_files.get(mod_id)
                if mod_bound:
                    try:
                        lf_key = HostPath(lf.path).comparison_key
                    except (OSError, ValueError):
                        continue
                    if lf_key in mod_bound:
                        continue
                kv = _read_string_kv_json(lf.path)
                if kv:
                    lang_map[stem] = kv
            if not lang_map:
                dicts.pop(mod_id, None)
    return dicts


def load_workspace_locale_catalog(
    yscb_root: HostPath,
    cfg_store: ConfigStore,
    *,
    contributes_aggregator: Optional[ContributesAggregator] = None,
    dialect: Optional[str] = None,
    raw_env_locale: Optional[str] = None,
) -> LocaleCatalog:
    """yscb_root、ConfigStore 與方言 -> 掃描模組語系並算回退鏈（唯讀I/O） -> 回傳建構之 LocaleCatalog。"""
    dicts = scan_workspace_locale_dictionaries(yscb_root, contributes_aggregator=contributes_aggregator)
    chain = parse_locale_chain_tokens(raw_env_locale, cfg_store, dialect=dialect)
    return LocaleCatalog(dicts, default_chain=chain)


__all__ = (
    "CoreSpaceContribution",
    "CoreUriSchemeContribution",
    "SdkChildDispatcherFactory",
    "SdkCoreSessionFactory",
    "active_cross_workspace_call_scope",
    "core_builtin_extension_points",
    "discover_installed_manifests_map",
    "is_active_cross_workspace_call",
    "is_control_plane_reserved_path",
    "is_managed_child_dispatcher",
    "load_workspace_locale_catalog",
    "lookup_compiled_module_contracts",
    "parse_locale_chain_tokens",
    "register_compiled_module_contracts",
    "register_managed_child_dispatcher",
    "register_sdk_child_dispatcher_factory",
    "register_sdk_core_dispatcher_binder",
    "register_sdk_core_modules_binder",
    "register_sdk_core_post_call_hook",
    "register_sdk_core_session_factory",
    "resolve_sdk_child_dispatcher_factory",
    "resolve_sdk_core_dispatcher_binder",
    "resolve_sdk_core_modules_binder",
    "resolve_sdk_core_post_call_hook",
    "resolve_sdk_core_session_factory",
    "scan_workspace_locale_dictionaries",
)
