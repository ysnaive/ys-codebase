"""邏輯檔案空間註冊表門面與不可變唯讀檢視器。
職責邊界：維護 `SpaceRegistry` 實例生命週期、動態空間交易更新與 `SpcCapturedRegistryView`；SQLite 持久化歸屬 `persistence.py`，四層編譯歸屬 `compiler.py`，目錄剪枝與匹配歸屬 `walker.py`，無狀態唯讀工廠歸屬 `readonly_factory.py`。
信任邊界：公開入口視字串與動態規則為不可信輸入並強制正規化與邊界審計；內部輔助假設 foundation 值物件已驗證。
並發與鎖序：RLock 保護不可變 `_SpcRegistrySnapshot` 原子切換；寫入遵循 `self._lock -> ModuleDatabase.write_transaction`。
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Callable, ClassVar, Iterator, Mapping, Optional, Sequence
import weakref

from core.filesystem.space.compiler import (
    SpcRawFileRecord,
    SpcScanFileEntry,
    _SpcCompiledSpace,
    _SpcRegistrySnapshot,
    _check_space_uri_owner_boundary,
    spc_compile_all_spaces,
    _freeze_auth_readonly_schemes,
    spc_target_norm_for_fast_prefix,
    spc_target_under_any_prefix,
)
from core.filesystem.space.hasher import spc_compute_file_hash
from core.filesystem.space.persistence import (
    SPC_ITER_RACY_CLEAN_WINDOW_NS,
    spc_load_cached_space_hashes,
    spc_load_dynamic_specs_from_db,
    _parse_dynamic_spec_rows,
    spc_purge_evicted_space_scan_state_tx,
    spc_ensure_space_tables,
)
from core.filesystem.space.readonly_factory import (
    spc_build_stateless_readonly_matcher,
    spc_build_stateless_readonly_owner_matcher,
)
from core.filesystem.space.rules import (
    SpaceFileEntry,
    SpaceMatchExplain,
    SpaceSpec,
    SpcRuleItem,
    spc_extract_embedded_rule_uri,
    spc_normalize_space_id,
    spc_sort_owner_keys,
)
from core.filesystem.space.walker import (
    spc_collect_watched_closure,
    spc_evaluate_space_file_set,
    _evaluate_space_file_set_scan,
    _explain_space_match_recursive,
    spc_is_dir_pruned_for_space,
    _probe_target_lstat_kind,
    _resolve_candidates_in_space,
)
from core.filesystem.storage import ModuleDatabase
from core.filesystem.vfs import KernelVfs
from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.observability import CancellationToken
from core.foundation.primitives import (
    HostPath,
    ModuleId,
    SemanticUri,
    SpaceId,
    SpacePath,
    compile_posix_glob_matcher,
    require_pure_str,
)


def _peek_registry_open_dynamic_specs(
    registry: SpaceRegistry,
    target_key: str,
) -> Optional[tuple[SpaceSpec, ...]]:
    """若傳入 SpaceRegistry 對應 target_key 且底層 DB 未關閉，於實例鎖下回傳記憶體動態空間快照。"""
    if not registry._db.is_closed and registry._db.physical_path.comparison_key == target_key:
        with registry._lock:
            return registry._snap.dynamic_specs
    return None


class _ActiveSpaceRegistries:
    """同行程活躍 SpaceRegistry 弱引用追蹤器，避免同行程重複開關 WAL SQLite 破壞 POSIX fcntl 鎖。"""

    _lock: ClassVar[threading.Lock] = threading.Lock()
    _instances: ClassVar[weakref.WeakSet[SpaceRegistry]] = weakref.WeakSet()

    @classmethod
    def register(cls, reg: SpaceRegistry) -> None:
        """註冊同行程存活之 SpaceRegistry 弱引用。"""
        with cls._lock:
            cls._instances.add(reg)

    @classmethod
    def peek_dynamic_specs(cls, db_hp: HostPath) -> Optional[tuple[SpaceSpec, ...]]:
        """查詢同行程內對應 db_hp 且未關閉之 SpaceRegistry 記憶體動態空間快照。"""
        target_key = db_hp.comparison_key
        with cls._lock:
            candidates = tuple(cls._instances)
        for reg in candidates:
            specs = _peek_registry_open_dynamic_specs(reg, target_key)
            if specs is not None:
                return specs
        return None


class SpaceRegistry:
    """邏輯檔案空間註冊表，整合四層 SpaceSpec 提供查詢、剪枝列舉與無狀態唯讀匹配。Post-init Invariants：_lock 保護不可變 _snap 切換，無常駐控制代碼。"""

    def __init__(
        self,
        vfs: KernelVfs,
        db: ModuleDatabase,
        *,
        static_specs: Sequence[SpaceSpec] = (),
        authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
    ) -> None:
        """接收 KernelVfs、ModuleDatabase 與 static_specs -> 驗型別、冪等建表並載入動態規格完成首次編譯與弱引用註冊 -> 型別或規格錯拋 ValueError/YscbError。"""
        if not isinstance(vfs, KernelVfs):
            raise ValueError(f"SpaceRegistry requires KernelVfs, got {vfs!r}")
        spc_ensure_space_tables(db)
        self._vfs: KernelVfs = vfs
        self._db: ModuleDatabase = db
        self._static_specs: tuple[SpaceSpec, ...] = tuple(static_specs)
        self._overlay_specs: tuple[SpaceSpec, ...] = ()
        self._authorized_readonly_schemes: Mapping[str, frozenset[str]] = _freeze_auth_readonly_schemes(
            authorized_readonly_schemes
        )
        self._lock = threading.RLock()
        self._snap: _SpcRegistrySnapshot = spc_compile_all_spaces(
            self._vfs,
            self._static_specs,
            spc_load_dynamic_specs_from_db(self._db),
            self._overlay_specs,
            authorized_readonly_schemes=self._authorized_readonly_schemes,
        )
        _ActiveSpaceRegistries.register(self)

    def _init_overlay_instance(
        self,
        vfs: KernelVfs,
        db: ModuleDatabase,
        static_specs: tuple[SpaceSpec, ...],
        dynamic_specs: tuple[SpaceSpec, ...],
        overlay_specs: tuple[SpaceSpec, ...],
        authorized_readonly_schemes: Mapping[str, frozenset[str]],
    ) -> None:
        """接收 VFS、DB 與三層規格 tuple -> 供 with_overlay 配獨立 RLock 並免查庫編譯覆疊快照與更新弱引用表 -> 無回傳，失敗拋 YscbError。"""
        self._vfs = vfs
        self._db = db
        self._static_specs = static_specs
        self._overlay_specs = overlay_specs
        self._authorized_readonly_schemes = authorized_readonly_schemes
        self._lock = threading.RLock()
        self._snap = spc_compile_all_spaces(
            vfs,
            static_specs,
            dynamic_specs,
            overlay_specs,
            authorized_readonly_schemes=authorized_readonly_schemes,
        )

    def _lookup_compiled(self, space_id: SpaceId | str) -> tuple[_SpcRegistrySnapshot, _SpcCompiledSpace]:
        """接收 SpaceId 或 str -> 正規化後於 self._lock 下 O(1) 取 _SpcRegistrySnapshot 並查編譯空間，無 I/O -> 回傳配對，未註冊拋 SPACE_NOT_FOUND。"""
        norm_id = spc_normalize_space_id(space_id)
        with self._lock:
            snap = self._snap
        if norm_id is None or norm_id not in snap.compiled_by_id:
            raise YscbError(
                ErrorCode.SPACE_NOT_FOUND,
                f"Logical file space '{space_id}' is not registered.",
                remediation="Inspect registered spaces via SpaceRegistry.list_spaces().",
            )
        return (snap, snap.compiled_by_id[norm_id])

    def reload(self, static_specs: Optional[Sequence[SpaceSpec]] = None) -> None:
        """接收可選 static_specs -> 於 self._lock 內重讀 DB 動態規格並全量重編譯，成功始原子替換 _static_specs 與 _snap -> 失敗拋 YscbError 且原快照不變。"""
        with self._lock:
            eff_static = tuple(static_specs) if static_specs is not None else self._static_specs
            dyn_specs = spc_load_dynamic_specs_from_db(self._db)
            compiled_snap = spc_compile_all_spaces(
                self._vfs,
                eff_static,
                dyn_specs,
                self._overlay_specs,
                authorized_readonly_schemes=self._authorized_readonly_schemes,
            )
            self._static_specs = eff_static
            self._snap = compiled_snap

    def with_overlay(self, extra_specs: Sequence[SpaceSpec]) -> SpaceRegistry:
        """接收 extra_specs -> 於 self._lock 下取規格參照，鎖外以 __new__ 建立並編譯隔離衍生 SpaceRegistry，不寫 DB -> 回傳新實例，非法或成環拋錯。"""
        extra_tuple = tuple(extra_specs)
        with self._lock:
            base_static = self._static_specs
            base_dyn = self._snap.dynamic_specs
            combined_overlay = (*self._overlay_specs, *extra_tuple)
            auth_ro = self._authorized_readonly_schemes
        clone = SpaceRegistry.__new__(SpaceRegistry)
        clone._init_overlay_instance(self._vfs, self._db, base_static, base_dyn, combined_overlay, auth_ro)
        return clone

    # Why: 依 self._lock -> write_transaction 鎖序先完成全量預編譯驗證，通過始落盤並切換 _snap，確保壞規格零殘留。
    def set_dynamic_space(self, owner: ModuleId, name: str, spec: SpaceSpec) -> bool:
        """接收 ModuleId、name 與 SpaceSpec -> 鎖外驗邊界後依 self._lock -> write_transaction 預編譯，通過始 UPSERT 並換 _snap -> 回傳變更 bool，越界或非法拋錯。"""
        if not isinstance(owner, ModuleId):
            raise ValueError(f"owner must be ModuleId, got {owner!r}")
        require_pure_str(name, "name")
        clean_name = name.strip()
        try:
            expected_id = SpaceId(owner.value, clean_name)
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
        if not isinstance(spec, SpaceSpec) or spec.space_id != expected_id:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"spec.space_id must match '{expected_id}', got {spec!r}",
            )
        is_ro = clean_name == "readonly"
        owner_auth = self._authorized_readonly_schemes.get(owner.value, frozenset()) if is_ro else frozenset()
        for entry_uri in spec.entries:
            if owner.value not in ("core", "project") and entry_uri.scheme == "yscb.host":
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Module '{owner}' cannot reference 'yscb.host://' in dynamic space.")
            violation = _check_space_uri_owner_boundary(
                entry_uri, owner.value, is_readonly_space=is_ro, vfs=self._vfs, authorized_schemes=owner_auth
            )
            if violation is not None:
                raise YscbError(ErrorCode.ACCESS_DENIED, violation)
        for raw_rule in (*spec.include, *spec.exclude):
            try:
                rule_uri = spc_extract_embedded_rule_uri(raw_rule)
            except ValueError as exc:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid embedded URI in space rule {raw_rule!r}: {exc}") from exc
            if rule_uri is not None:
                rule_violation = _check_space_uri_owner_boundary(
                    rule_uri, owner.value, is_readonly_space=is_ro, vfs=self._vfs, authorized_schemes=owner_auth
                )
                if rule_violation is not None:
                    raise YscbError(ErrorCode.ACCESS_DENIED, rule_violation)

        encoded_dict = DataclassCodec.encode(spec)
        spec_json = json.dumps(encoded_dict, sort_keys=True, ensure_ascii=False)

        with self._lock:
            with self._db.write_transaction() as tx:
                existing_row = tx.query_one(
                    "SELECT spec_json FROM dynamic_spaces WHERE owner = ? AND name = ?",
                    (owner.value, clean_name),
                )
                if existing_row is not None and require_pure_str(existing_row[0], "spec_json") == spec_json:
                    return False

                all_rows = tx.query_all("SELECT owner, name, spec_json FROM dynamic_spaces")
                cur_dyn = [s for s in _parse_dynamic_spec_rows(all_rows) if s.space_id != expected_id]
                cur_dyn.append(spec)
                owner_rank = {ow: idx for idx, ow in enumerate(spc_sort_owner_keys(tuple({s.space_id.owner for s in cur_dyn})))}
                cur_dyn_sorted = sorted(cur_dyn, key=lambda s: (owner_rank[s.space_id.owner], s.space_id.name))
                preview_snap = spc_compile_all_spaces(
                    self._vfs,
                    self._static_specs,
                    tuple(cur_dyn_sorted),
                    self._overlay_specs,
                    authorized_readonly_schemes=self._authorized_readonly_schemes,
                )

                now_ns = time.time_ns()
                tx.execute(
                    """
                    INSERT INTO dynamic_spaces (owner, name, spec_json, updated_at_ns)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(owner, name) DO UPDATE SET
                        spec_json = excluded.spec_json,
                        updated_at_ns = excluded.updated_at_ns
                    """,
                    (owner.value, clean_name, spec_json, now_ns),
                )
            self._snap = preview_snap
            return True

    def remove_dynamic_space(self, owner: ModuleId, name: str) -> bool:
        """接收 ModuleId 與 name -> 於 self._lock -> write_transaction 預編譯移除後快照、刪紀錄並清逐出狀態表後換 _snap -> 回傳刪除 bool，斷裂拋 YscbError 回滾。"""
        if not isinstance(owner, ModuleId):
            raise ValueError(f"owner must be ModuleId, got {owner!r}")
        require_pure_str(name, "name")
        clean_name = name.strip()
        if not clean_name:
            return False
        target_id = SpaceId(owner.value, clean_name)
        with self._lock:
            with self._db.write_transaction() as tx:
                row = tx.query_one(
                    "SELECT 1 FROM dynamic_spaces WHERE owner = ? AND name = ?",
                    (owner.value, clean_name),
                )
                if row is None:
                    return False
                all_rows = tx.query_all("SELECT owner, name, spec_json FROM dynamic_spaces")
                remaining_dyn = tuple(s for s in _parse_dynamic_spec_rows(all_rows) if s.space_id != target_id)
                preview_snap = spc_compile_all_spaces(
                    self._vfs,
                    self._static_specs,
                    remaining_dyn,
                    self._overlay_specs,
                    authorized_readonly_schemes=self._authorized_readonly_schemes,
                )
                removed = tx.execute(
                    "DELETE FROM dynamic_spaces WHERE owner = ? AND name = ?",
                    (owner.value, clean_name),
                )
                if removed > 0:
                    evicted = [
                        sid
                        for sid in (*self._snap.compiled_by_id.keys(), target_id)
                        if sid not in preview_snap.compiled_by_id
                    ]
                    if evicted:
                        spc_purge_evicted_space_scan_state_tx(tx, evicted)
            if removed > 0:
                self._snap = preview_snap
                return True
            return False

    def clear_dynamic_spaces(self, owner: ModuleId) -> int:
        """接收 owner ModuleId -> 於 self._lock -> write_transaction 預編譯清空快照、刪庫並清逐出狀態表後換 _snap -> 回傳刪除數 int，非法或斷裂拋錯。"""
        if not isinstance(owner, ModuleId):
            raise ValueError(f"owner must be ModuleId, got {owner!r}")
        with self._lock:
            with self._db.write_transaction() as tx:
                cnt_row = tx.query_one(
                    "SELECT COUNT(*) FROM dynamic_spaces WHERE owner = ?",
                    (owner.value,),
                )
                if cnt_row is None or int(cnt_row[0] or 0) == 0:
                    return 0
                all_rows = tx.query_all("SELECT owner, name, spec_json FROM dynamic_spaces")
                remaining_dyn = tuple(s for s in _parse_dynamic_spec_rows(all_rows) if s.space_id.owner != owner.value)
                preview_snap = spc_compile_all_spaces(
                    self._vfs,
                    self._static_specs,
                    remaining_dyn,
                    self._overlay_specs,
                    authorized_readonly_schemes=self._authorized_readonly_schemes,
                )
                deleted = tx.execute("DELETE FROM dynamic_spaces WHERE owner = ?", (owner.value,))
                if deleted > 0:
                    evicted_all = [
                        sid
                        for sid in self._snap.compiled_by_id.keys()
                        if sid not in preview_snap.compiled_by_id
                    ]
                    if evicted_all:
                        spc_purge_evicted_space_scan_state_tx(tx, evicted_all)
            if deleted > 0:
                self._snap = preview_snap
            return deleted

    def list_spaces(self, *, owner: Optional[str] = None) -> tuple[SpaceSpec, ...]:
        """接收可選 owner 字串 -> 於 self._lock 下讀取有序 SpaceSpec tuple，指定 owner 時驗純字串後過濾，無 I/O -> 回傳 tuple，非純字串拋 ValueError。"""
        with self._lock:
            specs = self._snap.ordered_specs
        if owner is None:
            return specs
        require_pure_str(owner, "owner")
        return tuple(s for s in specs if s.space_id.owner == owner)

    def get_space(self, space_id: SpaceId | str) -> SpaceSpec:
        """接收 SpaceId 或 str -> 經 _lookup_compiled 於 O(1) 鎖下讀取當前快照對應規格，無 OS I/O -> 回傳 SpaceSpec，未註冊拋 SPACE_NOT_FOUND。"""
        _snap, comp = self._lookup_compiled(space_id)
        return comp.spec

    def config_hash(self, space_id: SpaceId | str) -> str:
        """接收 SpaceId 或 str -> 經 _lookup_compiled 取同一快照預先計算之 Blake2b 組態雜湊，無磁碟 I/O -> 回傳 hex 字串，未註冊拋 SPACE_NOT_FOUND。"""
        snap, comp = self._lookup_compiled(space_id)
        return snap.config_hashes[comp.spec.space_id]

    def match_path(self, space_id: SpaceId | str, target: HostPath | SemanticUri) -> SpaceMatchExplain:
        """接收空間識別與 HostPath/SemanticUri -> 取快照並經 VFS 解析 URI（安全攔截轉 symlink_rejected），鎖外探測目錄與診斷 -> 回傳 SpaceMatchExplain，未註冊或型別錯拋錯。"""
        snap, comp = self._lookup_compiled(space_id)
        sid = comp.spec.space_id
        if isinstance(target, SemanticUri):
            bound = self._vfs.bind_uri(target) if target.uses_module_placeholder else target
            try:
                resolved_hp = self._vfs.try_get_physical_path(bound)
            except YscbError as exc:
                if exc.detail.code in (ErrorCode.ACCESS_DENIED, ErrorCode.SECURITY_GATED):
                    return SpaceMatchExplain(space_id=sid, matched=False, reason="symlink_rejected")
                raise
            if resolved_hp is None:
                return SpaceMatchExplain(space_id=sid, matched=False, reason="unphysical_uri")
            target_hp = resolved_hp
        elif isinstance(target, HostPath):
            target_hp = target
        else:
            raise ValueError(f"target must be HostPath or SemanticUri, got {target!r}")

        is_sym, is_d, is_nonreg = _probe_target_lstat_kind(target_hp)
        if is_sym:
            return SpaceMatchExplain(space_id=sid, matched=False, reason="symlink_rejected")
        if is_nonreg:
            return SpaceMatchExplain(space_id=sid, matched=False, reason="non_regular_file")
        pos_prefixes = snap.pos_entry_prefixes.get(sid, ())
        target_norm = spc_target_norm_for_fast_prefix(target_hp)
        if not spc_target_under_any_prefix(target_norm, pos_prefixes):
            if is_d and pos_prefixes:
                t_pfx = "/" if target_norm == "/" else f"{target_norm}/"
                if any(pfx.norm_exact.startswith(t_pfx) for pfx in pos_prefixes):
                    return SpaceMatchExplain(space_id=sid, matched=False, reason="ancestor_of_entry")
            return SpaceMatchExplain(space_id=sid, matched=False, reason="outside_entries")
        return _explain_space_match_recursive(
            comp,
            snap.compiled_by_id,
            target_hp,
            snap.proj_root,
            snap.control_roots,
            is_dir=is_d,
            prechecked_lstat=True,
        )

    def _iter_matched_file_records(
        self,
        space_id: SpaceId | str,
        *,
        pattern: Optional[str] = None,
    ) -> tuple[_SpcCompiledSpace, str, list[SpcRawFileRecord]]:
        """入空間識別與選配 glob->鎖外掃描、排序並過濾檔案紀錄->回(_SpcCompiledSpace, config_hash, 紀錄清單)"""
        snap, comp = self._lookup_compiled(space_id)
        cfg_hash = snap.config_hashes.get(comp.spec.space_id, "")
        pat_matcher: Optional[Callable[[str], bool]] = None
        name_only_matcher: Optional[Callable[[str], bool]] = None
        if pattern is not None:
            require_pure_str(pattern, "pattern")
            stripped_p = pattern.replace("\\", "/").strip("/")
            if stripped_p:
                pat_matcher = compile_posix_glob_matcher(stripped_p)
                if "/" not in stripped_p:
                    name_only_matcher = pat_matcher

        file_recs = spc_evaluate_space_file_set(comp.spec.space_id, snap.compiled_by_id, snap.fast_roots, {})
        ordered_recs = sorted(file_recs, key=lambda rec: str(rec.rel_path))
        if pat_matcher is None:
            return (comp, cfg_hash, ordered_recs)
        matched_recs = [
            rec
            for rec in ordered_recs
            if pat_matcher(str(rec.rel_path))
            or (name_only_matcher is not None and name_only_matcher(rec.abs_path.path.name))
        ]
        return (comp, cfg_hash, matched_recs)

    def iter_files(
        self,
        space_id: SpaceId | str,
        *,
        pattern: Optional[str] = None,
        include_hashes: bool = True,
    ) -> Iterator[SpaceFileEntry]:
        """接收空間識別與可選 glob pattern -> 取快照後鎖外剪枝掃描排序，於惰性生成器優先複用 SQLite 雜湊快取（含 racy-clean 防護；include_hashes=False 時跳過雜湊計算填空白）並略過消失檔 -> 回傳迭代器，未註冊或壞樣式拋錯。"""
        if type(include_hashes) is not bool:
            raise ValueError(f"SpaceRegistry.iter_files include_hashes must be bool, got {include_hashes!r}")
        comp, cfg_hash, matched_recs = self._iter_matched_file_records(space_id, pattern=pattern)
        if not include_hashes:
            def _gen_no_hash() -> Iterator[SpaceFileEntry]:
                for rec in matched_recs:
                    yield SpaceFileEntry(
                        rel_path=rec.rel_path,
                        abs_path=rec.abs_path,
                        size_bytes=rec.size_bytes,
                        mtime_ns=rec.mtime_ns,
                        content_hash="",
                    )

            return _gen_no_hash()

        updated_at_ns, cached_hashes = (
            spc_load_cached_space_hashes(self._db, str(comp.spec.space_id), cfg_hash)
            if cfg_hash
            else (0, {})
        )
        now_ns = time.time_ns()
        racy_now_floor = now_ns - SPC_ITER_RACY_CLEAN_WINDOW_NS
        racy_prev_floor = updated_at_ns - SPC_ITER_RACY_CLEAN_WINDOW_NS if updated_at_ns > 0 else 0

        def _gen() -> Iterator[SpaceFileEntry]:
            for rec in matched_recs:
                rel_s = str(rec.rel_path)
                c_hash: Optional[str] = None
                prev = cached_hashes.get(rel_s)
                if (
                    prev is not None
                    and prev.abs_path == str(rec.abs_path)
                    and prev.size_bytes == rec.size_bytes
                    and prev.mtime_ns == rec.mtime_ns
                    and rec.mtime_ns <= racy_now_floor
                    and (updated_at_ns <= 0 or rec.mtime_ns < racy_prev_floor)
                ):
                    c_hash = prev.content_hash
                if c_hash is None:
                    try:
                        c_hash = spc_compute_file_hash(
                            rec.abs_path,
                            size_bytes=rec.size_bytes,
                            mtime_ns=rec.mtime_ns,
                            policy=comp.spec.hash_policy,
                            trusted_parent_verified=True,
                        )
                    except OSError:
                        continue
                    if c_hash is None:
                        continue
                yield SpaceFileEntry(
                    rel_path=rec.rel_path,
                    abs_path=rec.abs_path,
                    size_bytes=rec.size_bytes,
                    mtime_ns=rec.mtime_ns,
                    content_hash=c_hash,
                )

        return _gen()

    def resolve_file_path(self, space_id: SpaceId | str, rel_path: SpacePath | str) -> HostPath:
        """接收空間識別與 SpacePath/str -> 正規化後於同一快照反推候選路徑並於鎖外做 lstat 常規檔驗證 -> 回傳首個 HostPath，未註冊、壞路徑或無匹配拋錯。"""
        snap, comp = self._lookup_compiled(space_id)
        sp = rel_path if isinstance(rel_path, SpacePath) else SpacePath.parse(rel_path)
        for resolved_hp in _resolve_candidates_in_space(comp.spec.space_id, sp, snap):
            return resolved_hp
        raise YscbError(
            ErrorCode.SPACE_NOT_FOUND,
            f"Relative path '{sp}' does not resolve to an active file in space '{comp.spec.space_id}'.",
        )

    def collect_watch_roots(self) -> tuple[HostPath, ...]:
        """無參數 -> 自快照收集 watch 空間及 pos_compose 閉包入口，鎖外探測檔案並剔除已被上層涵蓋（無忽略中段）之子根 -> 回傳排序最簡 HostPath tuple。"""
        with self._lock:
            snap = self._snap
        watched_closure = spc_collect_watched_closure(snap)

        raw_roots: list[HostPath] = []
        for sid in watched_closure:
            comp = snap.compiled_by_id[sid]
            for res_ent in comp.resolved_entries:
                hp = res_ent.host_path
                if hp is not None and hp not in raw_roots:
                    raw_roots.append(hp)

        ordered = sorted(raw_roots, key=lambda p: (len(p.path.parts), p.comparison_key))
        minimal: list[HostPath] = []
        dir_prefixes: list[str] = []
        for cand in ordered:
            norm_key = cand.comparison_key.rstrip("/\\")
            covered = any(norm_key == pfx or norm_key.startswith(f"{pfx}{os.sep}") for pfx in dir_prefixes)
            if covered:
                continue
            minimal.append(cand)
            try:
                is_reg_file = cand.path.is_file()
            except OSError:
                is_reg_file = False
            if not is_reg_file:
                dir_prefixes.append(norm_key)
        return tuple(sorted(minimal, key=lambda p: p.comparison_key))

    def is_watch_dir_pruned(self, raw_dir: str) -> bool:
        """接收目錄路徑字串 -> 依 core 控制面內部根目錄與各被監看空間之 exclude 規則判定是否剪枝（非任一入口之祖先時回傳 True），否則回傳 False。"""
        try:
            dir_hp = HostPath(raw_dir)
        except (OSError, ValueError):
            return False
        with self._lock:
            snap = self._snap
        watched_closure = spc_collect_watched_closure(snap)
        if not watched_closure:
            return False
        dir_key = dir_hp.comparison_key.rstrip("/\\")
        dir_sep = f"{dir_key}{os.sep}"
        yscb_root = snap.control_roots.yscb_root
        matched_internal_key: Optional[str] = None
        if yscb_root is not None:
            yr_key = yscb_root.comparison_key.rstrip("/\\")
            for sub in (".modules", ".cache", ".venv", ".snapshots", ".mirror", ".temp", "config.local", "storage.local", ".build"):
                sub_key = f"{yr_key}{os.sep}{os.path.normcase(sub)}"
                if dir_key == sub_key or dir_key.startswith(f"{sub_key}{os.sep}"):
                    matched_internal_key = sub_key
                    break
        covered_any = False
        for sid in watched_closure:
            comp = snap.compiled_by_id[sid]
            valid_pairs: list[tuple[SemanticUri, HostPath]] = []
            for res_ent in comp.resolved_entries:
                ent_hp = res_ent.host_path
                if ent_hp is None:
                    continue
                ent_key = ent_hp.comparison_key.rstrip("/\\")
                if ent_key.startswith(dir_sep):
                    return False
                if dir_key == ent_key or dir_key.startswith(f"{ent_key}{os.sep}"):
                    valid_pairs.append((res_ent.uri, ent_hp))
            if not valid_pairs:
                continue
            covered_any = True
            valid_pairs.sort(key=lambda pair: len(pair[1].path.parts), reverse=True)
            best_hp = valid_pairs[0][1]
            best_key = best_hp.comparison_key.rstrip("/\\")
            blocked_by_internal = matched_internal_key is not None and not (
                best_key == matched_internal_key or best_key.startswith(f"{matched_internal_key}{os.sep}")
            )
            if not blocked_by_internal and not spc_is_dir_pruned_for_space(comp, dir_hp, best_hp, snap.proj_root):
                return False
        return covered_any or (matched_internal_key is not None)

    @staticmethod
    def build_stateless_readonly_matcher(
        vfs: KernelVfs,
        *,
        static_specs: Sequence[SpaceSpec] = (),
        dynamic_db_path: Optional[HostPath] = None,
        reserved_filter: Optional[Callable[[HostPath, str], bool]] = None,
        authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
    ) -> Callable[[HostPath], bool]:
        """接收 KernelVfs、靜態規格、可選庫路徑與過濾器 -> 驗純型別後編譯 readonly 空間包，回傳隨動態庫變更自動刷新之閉包；型別不符拋 ValueError。"""
        return spc_build_stateless_readonly_matcher(
            vfs,
            static_specs=static_specs,
            dynamic_db_path=dynamic_db_path,
            reserved_filter=reserved_filter,
            authorized_readonly_schemes=authorized_readonly_schemes,
            peek_in_proc_fn=_ActiveSpaceRegistries.peek_dynamic_specs,
        )

    @staticmethod
    def build_stateless_readonly_owner_matcher(
        vfs: KernelVfs,
        *,
        static_specs: Sequence[SpaceSpec] = (),
        dynamic_db_path: Optional[HostPath] = None,
        reserved_filter: Optional[Callable[[HostPath, str], bool]] = None,
        authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
    ) -> Callable[[HostPath, str], bool]:
        """接收 KernelVfs、靜態規格、可選庫路徑與過濾器 -> 建構含擁有者豁免判定之無狀態唯讀閉包；型別不符拋 ValueError。"""
        return spc_build_stateless_readonly_owner_matcher(
            vfs,
            static_specs=static_specs,
            dynamic_db_path=dynamic_db_path,
            reserved_filter=reserved_filter,
            authorized_readonly_schemes=authorized_readonly_schemes,
            peek_in_proc_fn=_ActiveSpaceRegistries.peek_dynamic_specs,
        )


class SpcCapturedRegistryView:
    """綁定單一 _SpcRegistrySnapshot 之無鎖唯讀檢視器，供 SpaceScanner 免受並發變更撕裂。Post-init Invariants：持不可變快照參照，無鎖無開啟資源。"""

    def __init__(self, snap: _SpcRegistrySnapshot) -> None:
        """接收已編譯不可變 _SpcRegistrySnapshot -> 純記憶體綁定至內部唯讀屬性供跨方法共享同一時間點空間拓樸，無鎖無 I/O -> 無回傳且不拋錯。"""
        self._snap = snap

    def list_spaces(self) -> tuple[SpaceSpec, ...]:
        """無輸入參數 -> 直接讀取綁定快照內已依 owner 優先序與名稱排妥之全部 SpaceSpec，純記憶體無鎖無 I/O -> 回傳不可變 SpaceSpec tuple 且不拋錯。"""
        return self._snap.ordered_specs

    def get_space(self, space_id: SpaceId | str) -> SpaceSpec:
        """接收 SpaceId 或 str -> 正規化識別碼後於綁定之不可變快照映射檢索規格，無鎖無 I/O -> 回傳 SpaceSpec，無效或未註冊拋 SPACE_NOT_FOUND。"""
        norm_id = spc_normalize_space_id(space_id)
        if norm_id is None or norm_id not in self._snap.compiled_by_id:
            raise YscbError(
                ErrorCode.SPACE_NOT_FOUND,
                f"Logical file space '{space_id}' is not registered.",
                remediation="Inspect registered spaces via SpaceRegistry.list_spaces().",
            )
        return self._snap.compiled_by_id[norm_id].spec

    def config_hash(self, space_id: SpaceId | str) -> str:
        """接收 SpaceId 或 str -> 經 get_space 驗證空間存在於綁定快照後回傳預先計算之 Blake2b 雜湊，無鎖無 I/O -> 回傳 hex 字串，未註冊拋 SPACE_NOT_FOUND。"""
        spec = self.get_space(space_id)
        return self._snap.config_hashes[spec.space_id]

    def match_path(self, space_id: SpaceId | str, target_hp: HostPath) -> SpaceMatchExplain:
        """接收空間識別與 HostPath -> 於綁定快照驗空間存在後，無鎖執行 is_dir/lstat 探測與遞迴規則診斷 -> 回傳 SpaceMatchExplain，未註冊拋 SPACE_NOT_FOUND。"""
        spec = self.get_space(space_id)
        comp = self._snap.compiled_by_id[spec.space_id]
        try:
            is_d = target_hp.path.is_dir()
        except OSError:
            is_d = False
        return _explain_space_match_recursive(
            comp,
            self._snap.compiled_by_id,
            target_hp,
            self._snap.proj_root,
            self._snap.control_roots,
            is_dir=is_d,
        )

    def collect_positive_closure(self, root_sid: SpaceId) -> tuple[SpaceId, ...]:
        """接收快照內既有 root_sid -> 純記憶體以堆疊前序展開自身與遞迴 pos_compose 正向依賴並保序去重，無鎖無 I/O -> 回傳 SpaceId tuple，缺鍵拋 KeyError。"""
        visited: list[SpaceId] = []
        stack: list[SpaceId] = [root_sid]
        while stack:
            cur = stack.pop()
            if cur in visited:
                continue
            visited.append(cur)
            cur_comp = self._snap.compiled_by_id[cur]
            stack.extend(reversed(cur_comp.pos_compose))
        return tuple(visited)

    def project_root(self) -> Optional[HostPath]:
        """回傳綁定快照的專案根路徑（無鎖無 I/O）。"""
        return self._snap.proj_root

    def resolved_entry_pairs(self, space_id: SpaceId) -> tuple[tuple[SemanticUri, HostPath], ...]:
        """回傳綁定快照內指定空間已解析實體入口 (SemanticUri, HostPath) 元組（無鎖無 I/O）。"""
        comp = self._snap.compiled_by_id[space_id]
        return tuple((re_ent.uri, re_ent.host_path) for re_ent in comp.resolved_entries if re_ent.host_path is not None)

    def extract_gitignore_rules(self) -> dict[str, tuple[tuple[SpcRuleItem, ...], tuple[SpcRuleItem, ...]]]:
        """無參數 -> 純記憶體遍歷綁定快照內具名 <owner>/gitignore 空間，將 entries 作用域補入未帶 URI 之生效規則，無 I/O -> 回傳 owner 規則組字典。"""
        out: dict[str, tuple[tuple[SpcRuleItem, ...], tuple[SpcRuleItem, ...]]] = {}
        for sid, comp in self._snap.compiled_by_id.items():
            if sid.owner != "" and sid.name == "gitignore":
                ent_scope = comp.spec.entries
                if ent_scope:
                    inc_scoped = tuple(
                        SpcRuleItem(r.raw_pattern, r.source_space, r.entry_uris or ent_scope)
                        for r in comp.effective_include
                    )
                    exc_scoped = tuple(
                        SpcRuleItem(r.raw_pattern, r.source_space, r.entry_uris or ent_scope)
                        for r in comp.effective_exclude
                    )
                    out[sid.owner] = (inc_scoped, exc_scoped)
                else:
                    out[sid.owner] = (comp.effective_include, comp.effective_exclude)
        return out


def spc_capture_registry_view(registry: SpaceRegistry) -> SpcCapturedRegistryView:
    """接收已初始化 SpaceRegistry -> 於實例鎖保護下取最新不可變快照並封裝唯讀檢視，無 I/O -> 回傳 SpcCapturedRegistryView。"""
    with registry._lock:
        snap = registry._snap
    return SpcCapturedRegistryView(snap)


def spc_iter_scan_files(
    view: SpcCapturedRegistryView,
    space_id: SpaceId,
    *,
    cancel_token: Optional[CancellationToken] = None,
) -> tuple[SpcScanFileEntry, ...]:
    """供 SpaceScanner 使用之輕量無鎖掃描入口，免為未異動檔案重複配置 SpacePath/HostPath -> 回傳未強制排序之 SpcScanFileEntry tuple。"""
    _ = view.get_space(space_id)
    snap = view._snap
    return _evaluate_space_file_set_scan(
        space_id,
        snap.compiled_by_id,
        snap.fast_roots,
        {},
        cancel_token=cancel_token,
    )
