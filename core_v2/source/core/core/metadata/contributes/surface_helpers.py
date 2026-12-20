"""職責：管方言弱綁定、探測 host_dir、雜湊 JSON 樹與預驗 uri_schemes/spaces；不建 ScopedVfs/SpaceRegistry。
信任：HostPath 已正規化；磁碟樹、ConfigStore 值與 raw_merged 不可信，須驗 symlink 與 ProvenanceGraph。
並發與 I/O：方言註冊表以 RLock 護弱引用支援 GC 重入且鎖內無 I/O；探測雜湊皆唯讀。
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import threading
from typing import Callable, ClassVar, Final, Mapping, Optional
import weakref

from core.filesystem.fs import (
    has_symlink_raw_path,
    is_symlink_or_reparse,
    try_resolve_contained_subpath,
)
from core.foundation import (
    HostPath,
    ModuleId,
    SemanticUri,
    SpaceId,
    YscbError,
)
from core.metadata.config import ConfigStore
from core.metadata.contributes.aggregator import (
    CTB_RESERVED_BUILTIN_URI_SCHEMES,
    AggregatedContributes,
    CtbSpaceClosureNode,
    ctb_audit_readonly_closure_nodes,
    ctb_check_contributed_target_uri,
    ctb_check_space_uri_boundary,
    ctb_extract_embedded_space_rule_uri,
)
from core.metadata.contributes.provenance import ctb_join_pointer
from core.metadata.contributes.workspace_builtins import is_control_plane_reserved_path

_CORE_ID: Final[ModuleId] = ModuleId("core")
_MODULES_DIR: Final[str] = ".modules"
_VALID_SPACE_HASH_POLICIES: Final[frozenset[str]] = frozenset({"stat_only", "adaptive", "full_hash"})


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

    # Why: 靜態守門禁止類別層級直接賦值可變 dict 字面量，須以 None 搭配持鎖惰性初始化。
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


def _try_resolve_nonsymlink_host_path(base_dir: Path, raw_text: str) -> Optional[HostPath]:
    """base_dir 與候選字串 -> 攔截空值、NUL、UNC、半限定路徑與 symlink 正規化為 HostPath（唯讀I/O） -> 合法回傳 HostPath，否則 None。"""
    trimmed = raw_text.strip()
    if not trimmed or "\x00" in trimmed or trimmed.startswith(("\\\\", "//")):
        return None
    cand = Path(trimmed)
    if (cand.drive or cand.anchor) and not cand.is_absolute():
        return None
    raw_target = str(cand) if cand.is_absolute() else str(base_dir / cand)
    if has_symlink_raw_path(raw_target) or is_symlink_or_reparse(raw_target):
        return None
    try:
        return HostPath(raw_target)
    except ValueError:
        return None


def _lookup_dotted_in_raw_doc(doc_node: Mapping[str, object], dotted: str) -> object:
    """doc_node 與點號鍵 -> 優先查字面鍵，否則遞迴切分查巢狀映射（無I/O） -> 命中回傳值，未命中回傳 None。"""
    if dotted in doc_node:
        return doc_node[dotted]
    segs = dotted.split(".")
    for split_i in range(1, len(segs)):
        head = ".".join(segs[:split_i])
        tail = ".".join(segs[split_i:])
        if head in doc_node and isinstance(doc_node[head], Mapping):
            found = _lookup_dotted_in_raw_doc(doc_node[head], tail)
            if found is not None:
                return found
    return None


def probe_workspace_host_dir(target_ws: HostPath) -> Optional[HostPath]:
    """target_ws -> 拒 symlink 與半限定路徑，向上 64 層讀 yscb.config.json（唯讀I/O） -> 回傳吻合 HostPath 或 None。"""
    raw_target = str(target_ws)
    if has_symlink_raw_path(raw_target) or is_symlink_or_reparse(raw_target) or not os.path.isdir(raw_target):
        return None
    cur_anc = target_ws.path
    for _depth in range(64):
        raw_anc = str(cur_anc)
        if has_symlink_raw_path(raw_anc) or is_symlink_or_reparse(raw_anc):
            break
        cfg_file = cur_anc / "yscb.config.json"
        if cfg_file.is_file() and not is_symlink_or_reparse(str(cfg_file)):
            try:
                anc_hp = HostPath(cur_anc)
                probe_store = ConfigStore(host_dir=anc_hp, yscb_root=target_ws)
                host_cfg = probe_store.load_host_config()
                resolved_cand = _try_resolve_nonsymlink_host_path(cur_anc, host_cfg.yscb_root)
                if resolved_cand is not None and resolved_cand == target_ws:
                    return anc_hp
            except (OSError, ValueError, YscbError):
                pass
        if cur_anc.parent == cur_anc:
            break
        cur_anc = cur_anc.parent
    return None


def hash_json_dir_shallow(update_fn: Callable[[bytes], None], tag: str, dir_path: str) -> None:
    """update_fn、tag 與 dir_path -> 排序掃非 symlink .json 餵 mtime_ns/size（唯讀I/O） -> OSError 略過。"""
    try:
        with os.scandir(dir_path) as it_entries:
            entries = sorted(it_entries, key=lambda e: e.name)
        for ent in entries:
            if ent.is_symlink() or is_symlink_or_reparse(ent.path):
                continue
            if ent.is_file(follow_symlinks=False) and ent.name.endswith(".json"):
                st_f = os.stat(ent.path, follow_symlinks=False)
                update_fn(f"{tag}:{ent.name}:{st_f.st_mtime_ns}:{st_f.st_size}\n".encode("utf-8", errors="surrogateescape"))
    except OSError:
        pass


def _hash_module_json_tree_bounded(
    update_fn: Callable[[bytes], None],
    mod_name: str,
    mod_dir_path: str,
    *,
    include_tasks_index: bool,
) -> None:
    """update_fn、mod_name 與目錄 -> 深度<6 走訪非 symlink .json 餵雜湊（唯讀I/O） -> OSError 容錯。"""
    stack: list[tuple[str, str, int]] = [("", mod_dir_path, 0)]
    while stack:
        rel_pfx, cur_dir, depth = stack.pop()
        try:
            with os.scandir(cur_dir) as it_d:
                entries = sorted(it_d, key=lambda e: e.name, reverse=True)
        except OSError:
            continue
        for ent in entries:
            if ent.name.startswith(".") or ent.name == "__pycache__" or ent.is_symlink() or is_symlink_or_reparse(ent.path):
                continue
            rel_posix = f"{rel_pfx}/{ent.name}" if rel_pfx else ent.name
            try:
                if ent.is_dir(follow_symlinks=False):
                    if depth < 6:
                        stack.append((rel_posix, ent.path, depth + 1))
                elif ent.name.endswith(".json") and ent.is_file(follow_symlinks=False):
                    if not include_tasks_index and rel_posix == "tasks.index.json":
                        continue
                    st_j = os.stat(ent.path, follow_symlinks=False)
                    update_fn(
                        f"mjson:{mod_name}/{rel_posix}:{st_j.st_mtime_ns}:{st_j.st_size}\n".encode(
                            "utf-8",
                            errors="surrogateescape",
                        )
                    )
            except OSError:
                continue


def hash_workspace_surface_trees(
    update_fn: Callable[[bytes], None],
    yscb_root: HostPath,
    *,
    include_space_db: bool = False,
    include_tasks_index: bool = False,
) -> None:
    """update_fn、yscb_root 與旗標 -> 雜湊 config/config.local/state.db/.modules JSON（唯讀I/O） -> 異常略過。"""
    for cfg_tree_name in ("config", "config.local"):
        cfg_root = try_resolve_contained_subpath(yscb_root, cfg_tree_name)
        if cfg_root is None or is_symlink_or_reparse(str(cfg_root)) or not os.path.isdir(str(cfg_root)):
            continue
        hash_json_dir_shallow(update_fn, f"{cfg_tree_name}/root", str(cfg_root))
        try:
            with os.scandir(str(cfg_root)) as it_cfg:
                cfg_dirs = sorted(it_cfg, key=lambda e: e.name)
            for mod_ent in cfg_dirs:
                if mod_ent.is_symlink() or is_symlink_or_reparse(mod_ent.path) or not mod_ent.is_dir(follow_symlinks=False):
                    continue
                hash_json_dir_shallow(update_fn, f"{cfg_tree_name}/{mod_ent.name}", mod_ent.path)
        except OSError:
            pass
    if include_space_db:
        sp_db_dir = try_resolve_contained_subpath(yscb_root, "storage.local", "core", "space")
        if sp_db_dir is not None and not is_symlink_or_reparse(str(sp_db_dir)) and os.path.isdir(str(sp_db_dir)):
            for db_fname in ("state.db", "state.db-wal"):
                db_fp_p = os.path.join(str(sp_db_dir), db_fname)
                try:
                    if not is_symlink_or_reparse(db_fp_p) and os.path.isfile(db_fp_p):
                        st_db = os.stat(db_fp_p, follow_symlinks=False)
                        update_fn(
                            f"spdb:{db_fname}:{st_db.st_mtime_ns}:{st_db.st_size}\n".encode(
                                "utf-8",
                                errors="surrogateescape",
                            )
                        )
                except OSError:
                    pass
    mods_hp = try_resolve_contained_subpath(yscb_root, _MODULES_DIR)
    if mods_hp is not None and not is_symlink_or_reparse(str(mods_hp)) and os.path.isdir(str(mods_hp)):
        try:
            with os.scandir(str(mods_hp)) as it_mods:
                mod_entries = sorted(it_mods, key=lambda e: e.name)
        except OSError:
            mod_entries = []
        for me in mod_entries:
            if me.name.startswith(".") or me.is_symlink() or is_symlink_or_reparse(me.path):
                continue
            try:
                if not me.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            update_fn(f"mod:{me.name}\n".encode("utf-8", errors="surrogateescape"))
            _hash_module_json_tree_bounded(
                update_fn,
                me.name,
                me.path,
                include_tasks_index=include_tasks_index,
            )


@dataclass(frozen=True, slots=True)
class ResolvedProjectRoot:
    """project_root 解析值物件。Post-init Invariants：frozen 不可變，disabled 時路徑為 None。"""

    project_root: Optional[HostPath]
    disabled: bool


def resolve_workspace_project_root(host_dir: HostPath, cfg_store: ConfigStore) -> ResolvedProjectRoot:
    """host_dir 與 ConfigStore -> 讀 project_root 判 !undefined 並攔 symlink（唯讀I/O） -> 回傳 ResolvedProjectRoot。"""
    try:
        raw_proj = cfg_store.get_module_value(_CORE_ID, "project_root", default=None)
    except YscbError:
        return ResolvedProjectRoot(None, False)
    if type(raw_proj) is not str:
        return ResolvedProjectRoot(None, False)
    rel_txt = raw_proj.strip()
    if not rel_txt or rel_txt.lower() == "!undefined":
        return ResolvedProjectRoot(None, True)
    return ResolvedProjectRoot(_try_resolve_nonsymlink_host_path(host_dir.path, rel_txt), False)


@dataclass(frozen=True, slots=True)
class ValidatedUriSchemeSpec:
    """經驗證 uri_schemes 規格。Post-init Invariants：frozen 不可變，target_path/target_uri 互斥。"""

    scheme: str
    owner: str
    target_path: Optional[HostPath]
    target_uri: Optional[SemanticUri]
    provider_module: Optional[ModuleId]
    config_binding: Optional[str]
    description: str


# Why: 專案外第三方 config_binding 須核對 get_module_local_dict，防版控組態越界掛載。
def extract_validated_uri_schemes(
    host_dir: HostPath,
    cfg_store: ConfigStore,
    core_agg: AggregatedContributes,
) -> tuple[ValidatedUriSchemeSpec, ...]:
    """host_dir、cfg_store 與 core_agg -> 驗溯源、綁 @，config_binding 支援 SemanticUri 與受限實體路徑（唯讀I/O） -> 回傳 tuple。"""
    raw_schemes = core_agg.raw_merged.get("uri_schemes")
    if not isinstance(raw_schemes, Mapping):
        return ()
    proj_info: Optional[ResolvedProjectRoot] = None
    validated: list[ValidatedUriSchemeSpec] = []
    for scheme_name, spec_raw in sorted((k, v) for k, v in raw_schemes.items() if type(k) is str):
        if not isinstance(spec_raw, Mapping):
            continue
        tok_raw = spec_raw.get("token")
        if tok_raw is not None and (type(tok_raw) is not str or tok_raw != scheme_name):
            continue
        scheme_ptr = ctb_join_pointer("/uri_schemes", scheme_name)
        prov_entry = core_agg.provenance.origin_for(scheme_ptr)
        if prov_entry is None:
            continue

        desc = spec_raw.get("description") if type(spec_raw.get("description")) is str else ""
        t_uri_s = spec_raw.get("target_uri")
        cfg_bind = spec_raw.get("config_binding")
        if t_uri_s is not None and cfg_bind is not None:
            continue
        route_prov = (
            core_agg.provenance.origin_for(f"{scheme_ptr}/target_uri")
            if t_uri_s is not None
            else (
                core_agg.provenance.origin_for(f"{scheme_ptr}/config_binding")
                if cfg_bind is not None
                else None
            )
        )
        owner = route_prov.final_owner if route_prov is not None else prov_entry.final_owner
        prov_s = spec_raw.get("provider_module")
        prov_mod: Optional[ModuleId] = None
        if prov_s is not None:
            if type(prov_s) is not str:
                continue
            try:
                prov_mod = ModuleId(prov_s)
            except ValueError:
                continue

        if owner != "core" and scheme_name in CTB_RESERVED_BUILTIN_URI_SCHEMES:
            continue

        if owner not in ("core", "project"):
            try:
                donor_mod = ModuleId(owner)
            except ValueError:
                continue
            if prov_mod is not None and prov_mod != donor_mod:
                continue
            prov_mod = donor_mod
            if cfg_bind is not None:
                if type(cfg_bind) is not str or "." not in cfg_bind or cfg_bind.split(".", 1)[0] != owner:
                    continue
        elif owner == "project":
            if prov_mod is not None:
                continue
            if cfg_bind is not None:
                continue

        target_uri: Optional[SemanticUri] = None
        target_path: Optional[HostPath] = None
        if t_uri_s is not None:
            if type(t_uri_s) is not str or not t_uri_s.strip():
                continue
            try:
                target_uri = SemanticUri.parse(t_uri_s.strip())
            except ValueError:
                continue
            if owner != "core":
                if ctb_check_contributed_target_uri(target_uri, owner) is not None:
                    continue
                if owner != "project" and target_uri.uses_module_placeholder:
                    target_uri = target_uri.bind_module(ModuleId(owner))
        elif cfg_bind is not None:
            if type(cfg_bind) is not str or "." not in cfg_bind:
                continue
            mod_part, key_part = cfg_bind.split(".", 1)
            try:
                bound_mod_id = ModuleId(mod_part)
                bound_val = cfg_store.get_module_value(bound_mod_id, key_part, default=None)
            except (ValueError, YscbError):
                bound_mod_id = None
                bound_val = None
            if (
                bound_mod_id is not None
                and type(bound_val) is str
                and bound_val.strip()
                and bound_val.strip().lower() != "!undefined"
            ):
                if "://" in bound_val:
                    try:
                        cand_uri = SemanticUri.parse(bound_val.strip())
                    except ValueError:
                        continue
                    if owner != "core":
                        if ctb_check_contributed_target_uri(cand_uri, owner) is not None:
                            continue
                        if owner != "project" and cand_uri.uses_module_placeholder:
                            cand_uri = cand_uri.bind_module(ModuleId(owner))
                    elif cand_uri.uses_module_placeholder:
                        cand_uri = cand_uri.bind_module(bound_mod_id)
                    target_uri = cand_uri
                else:
                    in_local_cfg = False
                    if owner != "core":
                        try:
                            local_only_doc = cfg_store.get_module_local_dict(bound_mod_id)
                        except YscbError:
                            local_only_doc = {}
                        in_local_cfg = _lookup_dotted_in_raw_doc(local_only_doc, key_part) == bound_val
                        if not in_local_cfg:
                            if proj_info is None:
                                proj_info = resolve_workspace_project_root(host_dir, cfg_store)
                            if proj_info.project_root is None or proj_info.disabled:
                                continue
                    cand_hp = _try_resolve_nonsymlink_host_path(host_dir.path, bound_val)
                    if cand_hp is None:
                        continue
                    if owner != "core" and not in_local_cfg:
                        if proj_info is None:
                            proj_info = resolve_workspace_project_root(host_dir, cfg_store)
                        in_explicit_proj = (
                            proj_info.project_root is not None
                            and not proj_info.disabled
                            and (cand_hp == proj_info.project_root or proj_info.project_root.path in cand_hp.path.parents)
                        )
                        if not in_explicit_proj:
                            continue
                    target_path = cand_hp

        validated.append(
            ValidatedUriSchemeSpec(
                scheme=scheme_name,
                owner=owner,
                target_path=target_path,
                target_uri=target_uri,
                provider_module=prov_mod,
                config_binding=cfg_bind if type(cfg_bind) is str else None,
                description=desc,
            )
        )
    return tuple(validated)


def is_permitted_contributed_mount_root(
    resolved_hp: Optional[HostPath],
    *,
    owner: str,
    host_dir: HostPath,
    yscb_root: HostPath,
    proj_info: ResolvedProjectRoot,
) -> bool:
    """resolved_hp、owner 與邊界 -> 委派 is_control_plane_reserved_path 攔截祖先、跨模組區與保留路徑（無I/O） -> core/None 放行，餘回傳 bool。"""
    if owner == "core" or resolved_hp is None:
        return True
    return not is_control_plane_reserved_path(
        resolved_hp,
        yscb_root=yscb_root,
        host_dir=host_dir,
        project_root=proj_info.project_root,
        project_root_disabled=proj_info.disabled,
        owner=owner,
    )


@dataclass(frozen=True, slots=True)
class ParsedSpaceContribution:
    """經驗證 spaces 規格。Post-init Invariants：frozen 不可變，entries 皆 SemanticUri。"""

    space_id: SpaceId
    entries: tuple[SemanticUri, ...]
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    presets: tuple[str, ...]
    compose: tuple[str, ...]
    watch: bool
    hash_policy_name: str
    description: str


def _require_str_seq(raw_seq: object) -> Optional[tuple[str, ...]]:
    """raw_seq -> 驗為 list/tuple 且元素 type 皆 str（無I/O） -> 合規回傳 tuple[str, ...]，否則 None。"""
    if not isinstance(raw_seq, (list, tuple)):
        return None
    if not all(type(x) is str for x in raw_seq):
        return None
    return tuple(raw_seq)


def extract_parsed_space_contributions(
    core_agg: AggregatedContributes,
    *,
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
) -> tuple[ParsedSpaceContribution, ...]:
    """core_agg -> 走訪分桶 spaces，驗 SpaceId 並依溯源與唯讀授權擋 project 改 core/readonly 或禁區 URI（無I/O） -> 回傳 tuple。"""
    auth_map: Mapping[str, frozenset[str]] = authorized_readonly_schemes or {}
    raw_bucket = core_agg.raw_merged.get("spaces")
    if not isinstance(raw_bucket, Mapping):
        return ()
    parsed: list[ParsedSpaceContribution] = []
    sorted_donors = sorted((k, v) for k, v in raw_bucket.items() if type(k) is str)
    for donor_key, donor_spaces in sorted_donors:
        clean_donor = donor_key.strip()
        if not clean_donor or not isinstance(donor_spaces, Mapping):
            continue
        sorted_spaces = sorted((k, v) for k, v in donor_spaces.items() if type(k) is str)
        for sp_name, sp_raw in sorted_spaces:
            if not isinstance(sp_raw, Mapping):
                continue
            try:
                sid = SpaceId.parse(sp_name) if "/" in sp_name else SpaceId(clean_donor, sp_name)
                if sid.owner != clean_donor:
                    continue
                sp_ptr = ctb_join_pointer(ctb_join_pointer("/spaces", donor_key), sp_name)
                sp_contribs = core_agg.provenance.contributors_for(sp_ptr)
                if clean_donor == "core" and "project" in sp_contribs:
                    continue
                if clean_donor != "project" and sid.name == "readonly" and "project" in sp_contribs:
                    continue
                entries_s = _require_str_seq(sp_raw.get("entries", []))
                inc_s = _require_str_seq(sp_raw.get("include", []))
                exc_s = _require_str_seq(sp_raw.get("exclude", []))
                pre_s = _require_str_seq(sp_raw.get("presets", []))
                comp_s = _require_str_seq(sp_raw.get("compose", []))
                if (
                    entries_s is None
                    or inc_s is None
                    or exc_s is None
                    or pre_s is None
                    or comp_s is None
                ):
                    continue
                raw_hp = sp_raw.get("hash_policy", "adaptive")
                if raw_hp is None:
                    eff_hp_name = "adaptive"
                elif type(raw_hp) is str:
                    hp_low = raw_hp.strip().lower()
                    eff_hp_name = hp_low if hp_low in _VALID_SPACE_HASH_POLICIES else "adaptive"
                else:
                    continue
                raw_desc = sp_raw.get("description", "")
                if raw_desc is None:
                    desc_s = ""
                elif type(raw_desc) is str:
                    desc_s = raw_desc
                else:
                    continue
                raw_watch = sp_raw.get("watch")
                if raw_watch is None:
                    eff_watch = False if sid.name in ("gitignore", "readonly") else True
                elif type(raw_watch) is bool:
                    eff_watch = raw_watch
                else:
                    continue
                parsed_entry_uris = tuple(SemanticUri.parse(u) for u in entries_s)
                is_ro_space = sid.name == "readonly"
                ent_ptr = ctb_join_pointer(sp_ptr, "entries")
                list_contribs = core_agg.provenance.contributors_for(ent_ptr)
                bad_space_uri = False
                for idx_u, u in enumerate(parsed_entry_uris):
                    item_contribs = core_agg.provenance.contributors_for(f"{ent_ptr}/{idx_u}")
                    u_from_proj = (
                        clean_donor == "project"
                        or ("project" in item_contribs)
                        or (not item_contribs and "project" in list_contribs)
                    )
                    eff_u_owner = "project" if u_from_proj else sid.owner
                    u_auth = auth_map.get(eff_u_owner, frozenset()) if is_ro_space else frozenset()
                    if (
                        ctb_check_space_uri_boundary(
                            u, eff_u_owner, is_readonly_space=is_ro_space, authorized_schemes=u_auth
                        )
                        is not None
                    ):
                        bad_space_uri = True
                        break
                if not bad_space_uri:
                    for r_field, r_seq in (("include", inc_s), ("exclude", exc_s)):
                        r_ptr = ctb_join_pointer(sp_ptr, r_field)
                        r_list_contribs = core_agg.provenance.contributors_for(r_ptr)
                        for idx_r, r_str in enumerate(r_seq):
                            if "://" not in r_str:
                                continue
                            emb_u = ctb_extract_embedded_space_rule_uri(r_str)
                            if emb_u is None:
                                continue
                            r_item_contribs = core_agg.provenance.contributors_for(f"{r_ptr}/{idx_r}")
                            r_from_proj = (
                                clean_donor == "project"
                                or ("project" in r_item_contribs)
                                or (not r_item_contribs and "project" in r_list_contribs)
                            )
                            eff_r_owner = "project" if r_from_proj else sid.owner
                            r_auth = auth_map.get(eff_r_owner, frozenset()) if is_ro_space else frozenset()
                            if (
                                ctb_check_space_uri_boundary(
                                    emb_u, eff_r_owner, is_readonly_space=is_ro_space, authorized_schemes=r_auth
                                )
                                is not None
                            ):
                                bad_space_uri = True
                                break
                        if bad_space_uri:
                            break
                if bad_space_uri:
                    continue
                parsed.append(
                    ParsedSpaceContribution(
                        space_id=sid,
                        entries=parsed_entry_uris,
                        include=inc_s,
                        exclude=exc_s,
                        presets=pre_s,
                        compose=comp_s,
                        watch=eff_watch,
                        hash_policy_name=eff_hp_name,
                        description=desc_s,
                    )
                )
            except (ValueError, YscbError):
                continue
    nodes_by_owner: dict[str, dict[str, CtbSpaceClosureNode]] = {}
    for item in parsed:
        nodes_by_owner.setdefault(item.space_id.owner, {})[item.space_id.name] = CtbSpaceClosureNode(
            entries=item.entries,
            include=item.include,
            exclude=item.exclude,
            presets=item.presets,
            compose=item.compose,
        )
    invalid_ro_owners: set[str] = set()
    for cand_owner, owner_nodes in nodes_by_owner.items():
        if cand_owner != "core" and "readonly" in owner_nodes:
            cand_auth = auth_map.get(cand_owner, frozenset())
            if ctb_audit_readonly_closure_nodes(cand_owner, owner_nodes, authorized_schemes=cand_auth) is not None:
                invalid_ro_owners.add(cand_owner)
    if invalid_ro_owners:
        parsed = [
            item
            for item in parsed
            if not (item.space_id.name == "readonly" and item.space_id.owner in invalid_ro_owners)
        ]
    return tuple(parsed)


__all__ = (
    "BoundLocaleDialect",
    "ColdWorkspaceDialectState",
    "ParsedSpaceContribution",
    "ResolvedProjectRoot",
    "ValidatedUriSchemeSpec",
    "bind_locale_getter_dialect",
    "bind_locale_getter_owner",
    "extract_parsed_space_contributions",
    "extract_validated_uri_schemes",
    "hash_json_dir_shallow",
    "hash_workspace_surface_trees",
    "is_permitted_contributed_mount_root",
    "lookup_cold_workspace_dialect",
    "lookup_cold_workspace_dialect_state",
    "lookup_locale_getter_dialect",
    "lookup_owner_locale_dialect",
    "probe_workspace_host_dir",
    "resolve_workspace_project_root",
    "unbind_locale_getter_dialect",
    "unbind_locale_getter_owner",
)
