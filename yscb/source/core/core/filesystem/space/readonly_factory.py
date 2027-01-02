"""無狀態唯讀空間匹配器工廠與自動更新編譯包快取。

職責邊界：
- 負責：以同行程記憶體快照優先、跨行程唯讀 SQLite 回退方式載入動態空間，建構自動重整之 `readonly` 編譯包並提供一般唯讀保護與擁有者排他判定工廠。
- 不負責：四層編譯實作（歸屬 `compiler.py`）、磁碟走訪匹配（歸屬 `walker.py`）與活躍註冊表弱引用管理（由 `registry.py` 注入查詢回呼）。
"""

from __future__ import annotations

from contextlib import closing
import os
import sqlite3
import threading
from typing import Callable, Mapping, Optional, Sequence

from core.filesystem.fs import has_symlink_raw_path, is_symlink_or_reparse
from core.filesystem.space.compiler import (
    _SpcCompiledSpace,
    _SpcRegistrySnapshot,
    spc_compile_all_spaces,
    spc_extract_space_dep_closure,
    spc_target_norm_for_fast_prefix,
    spc_target_under_any_prefix,
)
from core.filesystem.space.control_plane import spc_is_control_plane_reserved_path
from core.filesystem.space.persistence import _parse_dynamic_spec_rows
from core.filesystem.space.rules import SpaceSpec
from core.filesystem.space.walker import _matches_space_fast_recursive
from core.filesystem.storage import stg_open_readonly_connection
from core.filesystem.vfs import KernelVfs
from core.foundation.errors import YscbError
from core.foundation.primitives import HostPath, SpaceId


def _load_stateless_dynamic_specs(
    dynamic_db_path: Optional[HostPath],
    *,
    peek_in_proc_fn: Optional[Callable[[HostPath], Optional[tuple[SpaceSpec, ...]]]] = None,
) -> tuple[SpaceSpec, ...]:
    """接收可選 dynamic_db_path -> 優先透過回呼讀取同行程活躍 SpaceRegistry 快照（避開 POSIX fcntl 同行程關檔釋鎖與 WAL -shm 破壞），跨行程始經 storage/database 唯讀輔助載入 dynamic_spaces -> 回傳有效 SpaceSpec tuple。"""
    if dynamic_db_path is None:
        return ()
    if peek_in_proc_fn is not None:
        in_proc = peek_in_proc_fn(dynamic_db_path)
        if in_proc is not None:
            return in_proc
    raw_db = str(dynamic_db_path)
    if not os.path.isfile(raw_db) or is_symlink_or_reparse(raw_db) or has_symlink_raw_path(raw_db):
        return ()
    rows: list[tuple[object, object, object]] = []
    try:
        with closing(stg_open_readonly_connection(dynamic_db_path, raw_db, busy_timeout_ms=5000)) as conn:
            with closing(conn.execute("SELECT owner, name, spec_json FROM dynamic_spaces")) as cur:
                rows = [(r[0], r[1], r[2]) for r in cur.fetchall()]
    except (OSError, sqlite3.Error, YscbError):
        rows = []
    return _parse_dynamic_spec_rows(rows, skip_invalid=True)


def _build_stateless_ro_bundles(
    vfs: KernelVfs,
    static_specs: Sequence[SpaceSpec],
    dynamic_db_path: Optional[HostPath],
    *,
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
    peek_in_proc_fn: Optional[Callable[[HostPath], Optional[tuple[SpaceSpec, ...]]]] = None,
) -> tuple[tuple[_SpcCompiledSpace, _SpcRegistrySnapshot], ...]:
    """接收 KernelVfs、靜態規格與可選庫路徑 -> 載入動態規格優先全量編譯取 readonly 空間，失敗則逐一抽閉包降級重編譯 -> 回傳編譯空間與快照 tuple。"""
    dyn_specs = _load_stateless_dynamic_specs(dynamic_db_path, peek_in_proc_fn=peek_in_proc_fn)
    try:
        full_snap = spc_compile_all_spaces(
            vfs,
            static_specs,
            dyn_specs,
            (),
            authorized_readonly_schemes=authorized_readonly_schemes,
        )
        return tuple(
            (full_snap.compiled_by_id[sp.space_id], full_snap)
            for sp in full_snap.ordered_specs
            if sp.space_id.owner != "" and sp.space_id.name == "readonly"
        )
    except YscbError:
        pass
    ro_ids: list[SpaceId] = []
    for sp in (*static_specs, *dyn_specs):
        if sp.space_id.owner != "" and sp.space_id.name == "readonly" and sp.space_id not in ro_ids:
            ro_ids.append(sp.space_id)
    bundles: list[tuple[_SpcCompiledSpace, _SpcRegistrySnapshot]] = []
    # Why: 旁支動態空間損毀致全量編譯失敗時，退回按模組抽 readonly 最小閉包獨立編譯，確保核心唯讀防線不失效。
    for ro_id in ro_ids:
        closure = spc_extract_space_dep_closure(ro_id, static_specs, dyn_specs)
        if closure is None:
            continue
        try:
            sub_snap = spc_compile_all_spaces(
                vfs,
                closure[0],
                closure[1],
                (),
                authorized_readonly_schemes=authorized_readonly_schemes,
            )
        except YscbError:
            continue
        comp = sub_snap.compiled_by_id.get(ro_id)
        if comp is not None:
            bundles.append((comp, sub_snap))
    return tuple(bundles)


def _stat_dynamic_db_token(
    dynamic_db_path: HostPath,
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """讀取動態空間 SQLite 主檔與 WAL 檔之 (mtime_ns, size, ino) 指紋供無狀態匹配器偵測變更。"""
    raw_db = str(dynamic_db_path)
    out: list[tuple[int, int, int]] = []
    for p in (raw_db, f"{raw_db}-wal"):
        try:
            st = os.lstat(p)
            out.append((int(st.st_mtime_ns), int(st.st_size), int(st.st_ino)))
        except OSError:
            out.append((-1, -1, -1))
    return (out[0], out[1])


def _compute_ro_refresh_token(
    dynamic_db_path: HostPath,
    *,
    peek_in_proc_fn: Optional[Callable[[HostPath], Optional[tuple[SpaceSpec, ...]]]] = None,
) -> tuple[str, object]:
    """優先以同行程活躍 SpaceRegistry 記憶體動態規格為快取指紋，跨行程則回退 SQLite 檔案 stat 指紋。"""
    if peek_in_proc_fn is not None:
        in_proc = peek_in_proc_fn(dynamic_db_path)
        if in_proc is not None:
            return ("mem", in_proc)
    return ("disk", _stat_dynamic_db_token(dynamic_db_path))


def _make_refreshable_ro_bundle_getter(
    vfs: KernelVfs,
    static_specs: Sequence[SpaceSpec],
    dynamic_db_path: Optional[HostPath],
    *,
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
    peek_in_proc_fn: Optional[Callable[[HostPath], Optional[tuple[SpaceSpec, ...]]]] = None,
) -> Callable[[], tuple[tuple[_SpcCompiledSpace, _SpcRegistrySnapshot], ...]]:
    """建構惰性快取並隨同行程 SpaceRegistry 或 dynamic_db_path 變更自動重編之 readonly 空間包取得器。"""
    static_tuple = tuple(static_specs)
    if dynamic_db_path is None:
        initial_bundles = _build_stateless_ro_bundles(
            vfs,
            static_tuple,
            None,
            authorized_readonly_schemes=authorized_readonly_schemes,
            peek_in_proc_fn=peek_in_proc_fn,
        )
        return lambda: initial_bundles

    state_lock = threading.Lock()
    cached_token: list[Optional[tuple[str, object]]] = [None]
    cached_bundles: list[tuple[tuple[_SpcCompiledSpace, _SpcRegistrySnapshot], ...]] = [()]
    db_hp = dynamic_db_path

    def _get() -> tuple[tuple[_SpcCompiledSpace, _SpcRegistrySnapshot], ...]:
        cur_token = _compute_ro_refresh_token(db_hp, peek_in_proc_fn=peek_in_proc_fn)
        with state_lock:
            if cached_token[0] is not None and cur_token == cached_token[0]:
                return cached_bundles[0]
            rebuilt = _build_stateless_ro_bundles(
                vfs,
                static_tuple,
                db_hp,
                authorized_readonly_schemes=authorized_readonly_schemes,
                peek_in_proc_fn=peek_in_proc_fn,
            )
            cached_token[0] = cur_token
            cached_bundles[0] = rebuilt
            return rebuilt

    return _get


def _validate_stateless_ro_args(
    vfs: KernelVfs,
    dynamic_db_path: Optional[HostPath],
    reserved_filter: Optional[Callable[[HostPath, str], bool]],
    fn_label: str,
) -> None:
    """統一校驗無狀態唯讀匹配器工廠之 vfs、dynamic_db_path 與 reserved_filter 型別（零 I/O）-> 違規拋 ValueError。"""
    if not isinstance(vfs, KernelVfs):
        raise ValueError(f"{fn_label} requires KernelVfs, got {vfs!r}")
    if dynamic_db_path is not None and not isinstance(dynamic_db_path, HostPath):
        raise ValueError(f"{fn_label} dynamic_db_path must be HostPath or None, got {dynamic_db_path!r}")
    if reserved_filter is not None and not callable(reserved_filter):
        raise ValueError(f"{fn_label} reserved_filter must be callable or None.")


def _matches_ro_bundle_entry(
    comp: _SpcCompiledSpace,
    b_snap: _SpcRegistrySnapshot,
    hp: HostPath,
    reserved_filter: Optional[Callable[[HostPath, str], bool]],
    *,
    propagate_errors: bool = False,
) -> bool:
    """檢查單一已編譯 readonly 空間包是否保護目標 HostPath（含前綴快篩、非 core 控制面保留區與 reserved_filter 排除；預設吞除 YscbError，propagate_errors=True 時向外傳遞供擁有者排他判定 Fail-Closed）-> 命中回傳 True。"""
    pos_prefixes = b_snap.pos_entry_prefixes.get(comp.spec.space_id, ())
    if not pos_prefixes or not spc_target_under_any_prefix(spc_target_norm_for_fast_prefix(hp), pos_prefixes):
        return False
    owner = comp.spec.space_id.owner
    if owner != "core":
        if spc_is_control_plane_reserved_path(
            hp, b_snap.control_roots, entry_hp=hp, owner=owner, is_readonly_space=True
        ):
            return False
        if reserved_filter is not None and reserved_filter(hp, owner):
            return False
    try:
        return _matches_space_fast_recursive(
            comp,
            b_snap.compiled_by_id,
            hp,
            b_snap.fast_roots,
            is_dir=False,
        )
    except YscbError:
        if propagate_errors:
            raise
        return False


def spc_build_stateless_readonly_matcher(
    vfs: KernelVfs,
    static_specs: Sequence[SpaceSpec] = (),
    dynamic_db_path: Optional[HostPath] = None,
    reserved_filter: Optional[Callable[[HostPath, str], bool]] = None,
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
    *,
    peek_in_proc_fn: Optional[Callable[[HostPath], Optional[tuple[SpaceSpec, ...]]]] = None,
) -> Callable[[HostPath], bool]:
    """建構無狀態唯讀保護路徑判定器（供 `SpaceRegistry.build_stateless_readonly_matcher` 委派）。"""
    _validate_stateless_ro_args(vfs, dynamic_db_path, reserved_filter, "build_stateless_readonly_matcher")
    get_bundles = _make_refreshable_ro_bundle_getter(
        vfs,
        static_specs,
        dynamic_db_path,
        authorized_readonly_schemes=authorized_readonly_schemes,
        peek_in_proc_fn=peek_in_proc_fn,
    )
    if dynamic_db_path is None and not get_bundles():
        return lambda _hp: False

    def _matches_ro(hp: HostPath) -> bool:
        return any(_matches_ro_bundle_entry(comp, b_snap, hp, reserved_filter) for comp, b_snap in get_bundles())

    return _matches_ro


def spc_build_stateless_readonly_owner_matcher(
    vfs: KernelVfs,
    static_specs: Sequence[SpaceSpec] = (),
    dynamic_db_path: Optional[HostPath] = None,
    reserved_filter: Optional[Callable[[HostPath, str], bool]] = None,
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
    *,
    peek_in_proc_fn: Optional[Callable[[HostPath], Optional[tuple[SpaceSpec, ...]]]] = None,
) -> Callable[[HostPath, str], bool]:
    """建構擁有者排他唯讀判定器（供 `SpaceRegistry.build_stateless_readonly_owner_matcher` 委派）。"""
    _validate_stateless_ro_args(vfs, dynamic_db_path, reserved_filter, "build_stateless_readonly_owner_matcher")
    get_bundles = _make_refreshable_ro_bundle_getter(
        vfs,
        static_specs,
        dynamic_db_path,
        authorized_readonly_schemes=authorized_readonly_schemes,
        peek_in_proc_fn=peek_in_proc_fn,
    )
    if dynamic_db_path is None and not get_bundles():
        return lambda _hp, _owner: False

    def _matches_exclusive_owner(hp: HostPath, caller_owner: str) -> bool:
        if not caller_owner or caller_owner == "core":
            return False
        if reserved_filter is not None and reserved_filter(hp, caller_owner):
            return False
        matched_caller = False
        try:
            for comp, b_snap in get_bundles():
                if _matches_ro_bundle_entry(comp, b_snap, hp, reserved_filter, propagate_errors=True):
                    if comp.spec.space_id.owner == caller_owner:
                        matched_caller = True
                    else:
                        return False
        except YscbError:
            # Why: Fail-Closed 極性——無論呼叫端或他方擁有者空間包發生 YscbError 一律拒授權，防誤開寫入穿透。
            return False
        return matched_caller

    return _matches_exclusive_owner
