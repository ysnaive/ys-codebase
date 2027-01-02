"""工作區 VFS 沙盒與門面層（VfsHub、AccessPolicy、ScopedVfs、KernelVfs）。
職責：負責 `@/` 綁定、跨模組讀寫隔離、控制面遮蔽、唯讀穿透與 VfsEchoGuard 登記；原子寫入與掛載解析委派 provider 與 mount。
信任等級：`resolve_caller_uri`、`import_tree_dereferencing_symlinks`、`read_json` 與寫入入口視輸入不可信；內部信賴 HostPath、ModuleId、SemanticUri 不變量。
並發與鎖順序：門面無狀態，鎖委派 UriMountTable、ReadonlyPolicy、VfsEchoGuard，僅 `authorized_write_tunnel` 於單檔寫入時局部解鎖重鎖。
跨平台不變量：拒 `..` 摺疊前 Symlink 與 Reparse Point、擋未掛載 UNC 與 `:` 串流，統一 LF 與刪除回滾。
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import ExitStack
import errno
import json
import os
from pathlib import Path, PureWindowsPath
import stat
from typing import BinaryIO, Callable, Final, Iterator, Optional, Sequence, TypeVar

from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    has_symlink_raw_path,
    is_atomic_staging_filename,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    walk_nonsymlink_dir_tree,
)
from core.filesystem.vfs.capabilities import VfsCapabilities, VfsStat
from core.filesystem.vfs.echo import VfsEchoGuard
from core.filesystem.vfs.mount import (
    UriMountTable,
    VfsMountRouteInfo,
    vfs_inspect_mount_route,
    vfs_inspect_mount_route_verified,
    vfs_inspect_posix_fast_read_route,
    vfs_list_physical_mount_roots,
    vfs_physical_mount_root_lens,
)
from core.filesystem.vfs.policy import (
    AccessPolicy,
    VfsRelocatedRoChild,
    _KERNEL_MODULE_ID,
    _KERNEL_ONLY_SCHEMES,
    _KERNEL_READ_DENIED_SCHEMES,
    _MODULE_READ_ISOLATED_SCHEMES,
    _MoveWalkContext,
    _VfsScopeConfig,
    vfs_assert_no_covering_control_in_subtree,
    vfs_assert_no_protected_submount_descendant,
    vfs_assert_no_uncollapsed_raw_symlink,
    vfs_assert_scheme_read_allowed,
    vfs_assert_scheme_read_allowed_posix_fast,
    vfs_assert_subtree_not_readonly_protected,
    _check_scheme_read_error,
    _check_scheme_write_error,
    vfs_collect_subtree_regular_files,
    vfs_compile_posix_glob_pattern,
    _compute_effective_covering_schemes,
    vfs_filter_readable_entries,
    vfs_finalize_move_relocation,
    _has_git_control_segment,
    vfs_has_tunnel_privilege,
    _is_foreign_read_isolated_pair,
    _is_host_control_rel,
    _is_project_control_uri,
    vfs_is_uniform_readable_physical_subtree,
    vfs_select_deepest_allowed_mounts,
    vfs_validate_move_walk_child,
)
from core.filesystem.vfs.provider import (
    PhysicalDirectoryProvider,
    vfs_exists_resolved_physical,
    vfs_kernel_delete,
    vfs_kernel_mkdir,
    vfs_kernel_move,
    vfs_kernel_write_bytes_atomic,
    vfs_kernel_write_stream_atomic,
    vfs_prepare_move_collision,
    vfs_read_bytes_posix_fast_path,
    vfs_read_bytes_resolved_physical,
    vfs_replace_entry_with_retry,
    vfs_scoped_write_physical_bytes_atomic,
    vfs_scoped_write_physical_stream_atomic,
    vfs_stat_posix_fast_path,
    vfs_stat_resolved_physical,
)
from core.filesystem.vfs.readonly import ReadonlyPolicy
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.json_strict import (
    MAX_USER_JSON_DEPTH,
    JsonObject,
    JsonValue,
    clone_strict_json_object,
    strict_parse_json_value,
)
from core.foundation.primitives import (
    IS_WINDOWS,
    HostPath,
    ModuleId,
    SemanticUri,
    make_trusted_host_path,
    normalize_posix_root_alias,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    safe_realpath,
    validate_relative_segment,
)

_TScopedWrite = TypeVar("_TScopedWrite")
_MAX_SUBTREE_ECHO_FILES: Final[int] = 2048


def _unlock_delete_subtree_ro(
    cfg: _VfsScopeConfig,
    backing_hp: HostPath,
) -> tuple[list[HostPath], list[tuple[str, int]], list[tuple[str, int]]]:
    """遞迴刪除穿透期間暫時解鎖子樹內唯讀檔案與目錄並紀錄還原點。"""
    unlocked_files_rb: list[HostPath] = []
    unlocked_raw_files_rb: list[tuple[str, int]] = []
    unlocked_dirs_rb: list[tuple[str, int]] = []
    for cur_d, ents in walk_nonsymlink_dir_tree(str(backing_hp), ignored_dir_prefixes=()):
        if not IS_WINDOWS:
            try:
                d_mode = stat.S_IMODE(os.lstat(cur_d).st_mode)
                if (d_mode & (stat.S_IWUSR | stat.S_IXUSR)) != (stat.S_IWUSR | stat.S_IXUSR):
                    os.chmod(cur_d, d_mode | stat.S_IWUSR | stat.S_IXUSR)
                    unlocked_dirs_rb.append((cur_d, d_mode))
            except OSError:
                pass
        for ent in ents:
            if ent.is_symlink() or is_symlink_or_reparse(ent.path) or ent.is_dir(follow_symlinks=False):
                continue
            try:
                c_hp = HostPath(ent.path)
            except ValueError:
                if not IS_WINDOWS:
                    try:
                        f_mode = stat.S_IMODE(os.lstat(ent.path).st_mode)
                        if (f_mode & stat.S_IWUSR) == 0:
                            os.chmod(ent.path, f_mode | stat.S_IWUSR)
                            unlocked_raw_files_rb.append((ent.path, f_mode))
                    except OSError:
                        pass
                continue
            if cfg.readonly_policy.is_os_readonly(c_hp):
                cfg.readonly_policy.unlock_file(c_hp)
                unlocked_files_rb.append(c_hp)
    return (unlocked_files_rb, unlocked_raw_files_rb, unlocked_dirs_rb)


def _rollback_delete_unlocks(
    cfg: _VfsScopeConfig,
    unlocked_files_rb: Sequence[HostPath],
    unlocked_raw_files_rb: Sequence[tuple[str, int]],
    unlocked_dirs_rb: Sequence[tuple[str, int]],
) -> None:
    """刪除失敗時確認非 Symlink 後逆序還原已暫解之檔案與目錄唯讀位元。"""
    for raw_f, orig_fm in reversed(unlocked_raw_files_rb):
        if os.path.isfile(raw_f) and not is_symlink_or_reparse(raw_f):
            try:
                os.chmod(raw_f, orig_fm)
            except OSError:
                pass
    for c_hp in unlocked_files_rb:
        if os.path.isfile(str(c_hp)) and not is_symlink_or_reparse(str(c_hp)):
            try:
                cfg.readonly_policy.lock_file(c_hp)
            except (OSError, YscbError):
                pass
    for raw_d, orig_m in reversed(unlocked_dirs_rb):
        if os.path.isdir(raw_d) and not is_symlink_or_reparse(raw_d):
            try:
                os.chmod(raw_d, orig_m)
            except OSError:
                pass


def _stage_import_tree_entries(
    src_dir: HostPath,
    raw_root: str,
    norm_root: str,
    bound_dst: SemanticUri,
) -> tuple[list[SemanticUri], list[tuple[SemanticUri, str]]]:
    """掃描外部匯入來源目錄並於 40 跳內安全解參考相對 Symlink，產出目標目錄與檔案清單。"""
    def _resolve_contained(entry_raw: str) -> tuple[str, os.stat_result]:
        if os.path.islink(entry_raw):
            try:
                link_raw = os.readlink(entry_raw)
            except OSError as exc:
                raise YscbError(ErrorCode.SECURITY_GATED, f"Unreadable symlink '{entry_raw}': {exc}") from exc
            if os.path.isabs(link_raw) or link_raw.startswith(("/", "\\")) or (len(link_raw) >= 2 and link_raw[1] == ":"):
                raise YscbError(
                    ErrorCode.SECURITY_GATED,
                    f"Refusing absolute symlink inside '{src_dir}': '{entry_raw}' -> '{link_raw}'",
                )
        try:
            resolved = safe_realpath(entry_raw)
        except OSError as exc:
            raise YscbError(ErrorCode.SECURITY_GATED, f"Broken or unreadable entry during tree import: '{entry_raw}' ({exc})") from exc
        norm_c = os.path.normcase(os.path.normpath(resolved))
        try:
            within = os.path.commonpath([norm_root, norm_c]) == norm_root
        except ValueError:
            within = False
        if not within:
            raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing path escaping import root '{src_dir}': '{entry_raw}'")
        try:
            st_final = os.lstat(resolved)
        except OSError as exc:
            raise YscbError(ErrorCode.SECURITY_GATED, f"Broken or unreadable entry during tree import: '{entry_raw}' ({exc})") from exc
        return (resolved, st_final)

    planned_dirs: list[SemanticUri] = []
    planned_files: list[tuple[SemanticUri, str]] = []

    def _walk(cur_phys_dir: str, rel_parts: tuple[str, ...], active_dirs: frozenset[tuple[int, int]]) -> None:
        try:
            with os.scandir(cur_phys_dir) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Failed scanning '{cur_phys_dir}': {exc}") from exc
        for ent in entries:
            if is_atomic_staging_filename(ent.name):
                continue
            if ent.name == "@":
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing reserved root segment '@' during tree import: '{ent.path}'")
            validate_relative_segment(ent.name, label="imported tree segment")
            resolved_ent, t_st = _resolve_contained(ent.path)
            next_parts = (*rel_parts, ent.name)
            rel_uri_str = "/".join(next_parts)
            target_child = bound_dst.join(rel_uri_str) if bound_dst.rel_path else SemanticUri(bound_dst.scheme, rel_uri_str)
            if stat.S_ISDIR(t_st.st_mode):
                dir_sig = (int(t_st.st_dev), int(t_st.st_ino))
                if dir_sig in active_dirs:
                    raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing cyclic directory symlink inside '{src_dir}': '{ent.path}'")
                planned_dirs.append(target_child)
                _walk(resolved_ent, next_parts, active_dirs | {dir_sig})
            elif stat.S_ISREG(t_st.st_mode):
                planned_files.append((target_child, resolved_ent))
            else:
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing non-regular special file during tree import: '{ent.path}'")

    root_st = os.lstat(raw_root)
    _walk(raw_root, (), frozenset({(int(root_st.st_dev), int(root_st.st_ino))}))
    return (planned_dirs, planned_files)


def _scan_move_source_subtree(
    cfg: _VfsScopeConfig,
    *,
    bound_src: SemanticUri,
    bound_dst: SemanticUri,
    src_route: VfsMountRouteInfo,
    dst_route: VfsMountRouteInfo,
    src_hp: HostPath,
    dst_hp: HostPath,
    has_move_tunnel: bool,
    echo_limit: int,
) -> tuple[list[VfsRelocatedRoChild], list[tuple[HostPath, str]]]:
    """掃描待搬移目錄子樹，驗證無連結與控制面違規並收集需同步唯讀狀態與回音之子檔。"""
    if os.path.isdir(str(dst_hp)):
        vfs_assert_no_covering_control_in_subtree(cfg, dst_hp, bound_dst, "overwrite via move")
    walk_ctx = _MoveWalkContext(
        cfg=cfg,
        dst_hp=dst_hp,
        bound_src=bound_src,
        bound_dst=bound_dst,
        move_root_lens=vfs_physical_mount_root_lens(cfg.mount_table),
    )
    src_cov = {s for s, _ in cfg.mount_table.iter_covering_mounts(src_hp)} | {
        bound_src.scheme,
        src_route.terminal_uri.scheme,
    }
    dst_cov = {s for s, _ in cfg.mount_table.iter_covering_mounts(dst_hp)} | {
        bound_dst.scheme,
        dst_route.terminal_uri.scheme,
    }
    checks_git_ctrl = (not cfg.is_kernel) and bool((src_cov | dst_cov) & {"project", "yscb.host", "yscb"})
    relocated_ro_children: list[VfsRelocatedRoChild] = []
    moved_children: list[tuple[HostPath, str]] = []
    for cur_root, dirnames, filenames in os.walk(str(src_hp), followlinks=False):
        rel_dir = os.path.relpath(cur_root, str(src_hp)).replace("\\", "/")
        rel_prefix = "" if rel_dir == "." else f"{rel_dir}/"
        for sub_name in (*dirnames, *filenames):
            sub_full = os.path.join(cur_root, sub_name)
            if os.path.islink(sub_full) or is_symlink_or_reparse(sub_full):
                raise YscbError(
                    ErrorCode.SECURITY_GATED,
                    f"Refusing to move directory subtree containing symlink or reparse point under '{bound_src}'.",
                )
        if checks_git_ctrl and any(d.lower() == ".git" for d in (*dirnames, *filenames)):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Module '{cfg.module_id}' cannot move '.git' control metadata from '{bound_src}' to '{bound_dst}'.",
            )
        for dn in dirnames:
            vfs_validate_move_walk_child(
                walk_ctx, cur_root=cur_root, rel_prefix=rel_prefix, child_name=dn, kind_label="directory"
            )
        for fn in filenames:
            rel_sub = f"{rel_prefix}{fn}"
            cand_src_child, cand_dst_child = vfs_validate_move_walk_child(
                walk_ctx, cur_root=cur_root, rel_prefix=rel_prefix, child_name=fn, kind_label="file"
            )
            dst_child_prot = cfg.readonly_policy.is_protected(cand_dst_child)
            if dst_child_prot and not has_move_tunnel:
                raise YscbError(
                    ErrorCode.READONLY_VIOLATION,
                    f"Move destination child '{rel_sub}' under '{bound_dst}' is protected by ReadonlyPolicy.",
                )
            src_child_prot = cfg.readonly_policy.is_protected(cand_src_child)
            src_child_ro = cfg.readonly_policy.is_os_readonly(cand_src_child)
            if dst_child_prot or src_child_prot or src_child_ro:
                relocated_ro_children.append(
                    VfsRelocatedRoChild(cand_src_child, cand_dst_child, src_child_prot, dst_child_prot, src_child_ro)
                )
            if (
                len(moved_children) < echo_limit
                and not is_atomic_staging_filename(fn)
                and not any(seg.startswith((".tmp_", ".staging_")) for seg in rel_sub.split("/")[:-1])
            ):
                moved_children.append((cand_src_child, os.path.normpath(rel_sub)))
    return (relocated_ro_children, moved_children)


def _assert_import_source_isolation(
    cfg: _VfsScopeConfig,
    src_dir: HostPath,
    raw_root: str,
    norm_root: str,
) -> None:
    """非核心匯入前驗證來源目錄不觸及私密／核心／控制面掛載且不涵蓋受保護子掛載。"""
    if cfg.is_kernel:
        return
    src_hp = HostPath(raw_root)
    covering = cfg.mount_table.iter_covering_mounts(src_hp)
    for _m_sch, m_uri in covering:
        if _is_foreign_read_isolated_pair(cfg, m_uri.scheme, m_uri.rel_path):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Module '{cfg.module_id}' cannot import foreign private path '{src_dir}'.")
    if covering:
        phys_roots = {
            m_sch: len(safe_realpath(str(m_root)).rstrip("/\\"))
            for m_sch, m_root in vfs_list_physical_mount_roots(cfg.mount_table)
        }
        eff_deepest_schs, _ex_h, _ex_y = _compute_effective_covering_schemes(covering, phys_roots)
        if eff_deepest_schs & _KERNEL_ONLY_SCHEMES:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Module '{cfg.module_id}' cannot import kernel-reserved path '{src_dir}'.")
        for m_sch, m_uri in covering:
            if (m_sch == "project" and _is_project_control_uri(m_uri)) or (
                m_sch == "yscb.host" and _is_host_control_rel(m_uri.rel_path)
            ):
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Module '{cfg.module_id}' cannot import control-plane path '{src_dir}'.")
    for m_sch, m_root in vfs_list_physical_mount_roots(cfg.mount_table):
        if m_sch not in (_MODULE_READ_ISOLATED_SCHEMES | _KERNEL_ONLY_SCHEMES):
            continue
        norm_m = os.path.normcase(safe_realpath(str(m_root)))
        try:
            anc_overlap = os.path.commonpath([norm_root, norm_m]) == norm_root and norm_root != norm_m
        except ValueError:
            anc_overlap = False
        if anc_overlap:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Import source '{src_dir}' overlaps protected mount '{m_sch}://'.")


class ScopedVfs:
    """綁定 `ModuleId` 之沙盒門面，執行 `@/` 展開、讀寫隔離、控制面遮蔽與唯讀穿透。Post-init Invariants：僅由 `VfsHub` 鑄造並以 `__slots__` 持不可變 `_VfsScopeConfig`，無自身鎖或控制代碼。"""

    __slots__ = ("_scope_cfg",)

    def _cfg(self) -> _VfsScopeConfig:
        """要求實例經 `VfsHub` 鑄造 → 讀 `_scope_cfg` slot 並驗 `_VfsScopeConfig` 型別（無鎖/I/O）→ 回傳組態，直接呼叫 `ScopedVfs()` 拋 `RuntimeError`。"""
        try:
            cfg = self._scope_cfg
        except AttributeError as exc:
            raise RuntimeError("ScopedVfs must be created via VfsHub.for_module() or VfsHub.for_kernel().") from exc
        if not isinstance(cfg, _VfsScopeConfig):
            raise RuntimeError("ScopedVfs configuration is uninitialized.")
        return cfg

    @property
    def module_id(self) -> ModuleId:
        """唯讀屬性，要求已初始化 → 經 `_cfg()` 讀取綁定之 `ModuleId`（核心為 `ModuleId('core')`，無鎖/I/O）→ 回傳 `ModuleId`，未初始化拋 `RuntimeError`。"""
        return self._cfg().module_id

    def bind_uri(self, uri: SemanticUri | str) -> SemanticUri:
        """接收 `SemanticUri` 或純 `str`（拒子類別）→ 解析並以 `bind_module` 展開 `@`/`@/` 為 `module_id`（無鎖/I/O）→ 回傳 `SemanticUri`，違規拋 `ValueError`。"""
        cfg = self._cfg()
        if isinstance(uri, SemanticUri):
            parsed = uri
        elif type(uri) is str:
            parsed = SemanticUri.parse(uri)
        else:
            raise ValueError(f"ScopedVfs expected SemanticUri or str, got {uri!r}")
        return parsed.bind_module(cfg.module_id)

    def get_capabilities(self, uri: SemanticUri | str) -> VfsCapabilities:
        """接收 `SemanticUri | str` → 查 provider 能力並依讀取隔離、寫入權及唯讀/`lstat` 遮罩位元 → 回傳 `VfsCapabilities`，異常拋 `ValueError`/`YscbError`。"""
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        route = vfs_inspect_mount_route(cfg.mount_table, bound)
        caps = route.provider.get_capabilities(bound)
        if _check_scheme_read_error(cfg, bound, route) is not None:
            caps = caps & ~(
                VfsCapabilities.READABLE
                | VfsCapabilities.ENUMERABLE
                | VfsCapabilities.PHYSICAL_PATH
            )
        err_code = _check_scheme_write_error(cfg, bound, route)
        if err_code is not None:
            return caps & ~VfsCapabilities.WRITABLE
        if cfg.is_kernel:
            caps = caps | VfsCapabilities.WRITABLE
        backing_hp = route.unmasked_host_path
        if backing_hp is not None and not vfs_has_tunnel_privilege(cfg, force_tunnel=False):
            if cfg.readonly_policy.is_protected(backing_hp) or cfg.readonly_policy.is_os_readonly(backing_hp):
                caps = caps & ~VfsCapabilities.WRITABLE
        return caps

    def can_read(self, uri: SemanticUri | str) -> bool:
        """接收 `SemanticUri | str` → 委派 `get_capabilities(uri)` 驗路由與讀取隔離（含鎖與 OS 檢查）→ 回傳具 `READABLE` 之 `bool`，異常拋 `ValueError`/`YscbError`。"""
        return VfsCapabilities.READABLE in self.get_capabilities(uri)

    def can_write(self, uri: SemanticUri | str) -> bool:
        """接收 `SemanticUri | str` → 委派 `get_capabilities(uri)` 驗寫入權、控制面與唯讀（含鎖/`lstat`）→ 回傳具 `WRITABLE` 之 `bool`，異常拋 `ValueError`/`YscbError`。"""
        return VfsCapabilities.WRITABLE in self.get_capabilities(uri)

    def exists(self, uri: SemanticUri | str) -> bool:
        """接收 `SemanticUri | str` → 綁定 URI 驗讀取隔離後委派 `provider.exists` 做無 Symlink 探測 → 回傳 `bool`，越權或違規拋 `ValueError`/`YscbError`。"""
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        route = vfs_inspect_mount_route(cfg.mount_table, bound)
        vfs_assert_scheme_read_allowed(cfg, bound, route)
        if route.unmasked_host_path is not None:
            fast_res = vfs_exists_resolved_physical(route.terminal_provider, route.terminal_uri, route.unmasked_host_path)
            if fast_res is not None:
                return fast_res
        return route.provider.exists(bound)

    def stat(self, uri: SemanticUri | str) -> VfsStat:
        """接收 `SemanticUri | str` → 驗讀取隔離後經 `provider.stat` 做 `lstat`，合併 `ReadonlyPolicy` 至 `is_readonly` → 回傳 `VfsStat`，越權拋 `YscbError`。"""
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        if not IS_WINDOWS:
            fast_route = vfs_inspect_posix_fast_read_route(cfg.mount_table, bound)
            if fast_route is not None:
                vfs_assert_scheme_read_allowed_posix_fast(cfg, bound, fast_route)
                raw_st_fast = vfs_stat_posix_fast_path(
                    fast_route.provider,
                    fast_route.terminal_provider,
                    fast_route.terminal_uri,
                    fast_route.raw_path,
                )
                if not raw_st_fast.exists or raw_st_fast.is_readonly:
                    return raw_st_fast
                if not cfg.readonly_policy.is_protected(make_trusted_host_path(fast_route.raw_path)):
                    return raw_st_fast
                return VfsStat(
                    exists=raw_st_fast.exists,
                    is_dir=raw_st_fast.is_dir,
                    is_readonly=True,
                    size_bytes=raw_st_fast.size_bytes,
                    mtime_ns=raw_st_fast.mtime_ns,
                    ino=raw_st_fast.ino,
                )
        route = vfs_inspect_mount_route(cfg.mount_table, bound)
        vfs_assert_scheme_read_allowed(cfg, bound, route)
        backing_hp = route.unmasked_host_path
        raw_st: Optional[VfsStat] = (
            vfs_stat_resolved_physical(route.provider, route.terminal_provider, route.terminal_uri, backing_hp)
            if backing_hp is not None
            else None
        )
        if raw_st is None:
            raw_st = route.provider.stat(bound)
        if not raw_st.exists:
            return raw_st
        is_ro = raw_st.is_readonly or (
            backing_hp is not None and cfg.readonly_policy.is_protected(backing_hp)
        )
        return VfsStat(
            exists=raw_st.exists,
            is_dir=raw_st.is_dir,
            is_readonly=is_ro,
            size_bytes=raw_st.size_bytes,
            mtime_ns=raw_st.mtime_ns,
            ino=raw_st.ino,
        )

    def read_bytes(self, uri: SemanticUri | str) -> bytes:
        """接收檔案 `SemanticUri | str` → 驗讀取隔離後委派 `provider.read_bytes` 防 Symlink 讀檔 → 回傳 `bytes`，缺檔、目錄或越權拋 OS 例外或 `YscbError`。"""
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        if not IS_WINDOWS:
            fast_route = vfs_inspect_posix_fast_read_route(cfg.mount_table, bound)
            if fast_route is not None:
                vfs_assert_scheme_read_allowed_posix_fast(cfg, bound, fast_route)
                return vfs_read_bytes_posix_fast_path(
                    fast_route.provider,
                    fast_route.terminal_provider,
                    fast_route.terminal_uri,
                    fast_route.raw_path,
                )
        route = vfs_inspect_mount_route(cfg.mount_table, bound)
        vfs_assert_scheme_read_allowed(cfg, bound, route)
        if route.unmasked_host_path is not None:
            fast_data = vfs_read_bytes_resolved_physical(
                route.provider,
                route.terminal_provider,
                bound,
                route.terminal_uri,
                route.unmasked_host_path,
            )
            if fast_data is not None:
                return fast_data
        return route.provider.read_bytes(bound)

    def read_text(self, uri: SemanticUri | str, *, encoding: str = "utf-8") -> str:
        """接收 URI 與 `encoding: str` → 驗編碼後經 `read_bytes` 讀檔解碼（不改換行）→ 回傳 `str`，異常拋 `ValueError`、`UnicodeDecodeError` 或 `YscbError`。"""
        require_pure_str(encoding, "encoding", non_empty=True)
        return self.read_bytes(uri).decode(encoding)

    def read_json(self, uri: SemanticUri | str) -> JsonValue:
        """接收 JSON 檔 URI → 經 `read_bytes` 驗 `MAX_JSON_FILE_BYTES` 並禁重複鍵/非有限數解析 → 回傳 `JsonValue`，超限或越權拋 `YscbError`、語法錯拋 `ValueError`。"""
        raw_bytes = self.read_bytes(uri)
        if len(raw_bytes) > MAX_JSON_FILE_BYTES:
            raise YscbError(
                ErrorCode.PAYLOAD_TOO_LARGE,
                f"JSON file '{uri}' exceeds {MAX_JSON_FILE_BYTES} bytes limit.",
            )
        return strict_parse_json_value(raw_bytes.decode("utf-8"), max_depth=MAX_USER_JSON_DEPTH)

    def open_read(self, uri: SemanticUri | str) -> BinaryIO:
        """接收檔案 `SemanticUri | str` → 驗讀取隔離後經 `provider.open_read` 開啟唯讀串流 → 回傳呼叫端負責關閉之 `BinaryIO`，異常拋 OS 例外或 `YscbError`。"""
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        route = vfs_inspect_mount_route(cfg.mount_table, bound)
        vfs_assert_scheme_read_allowed(cfg, bound, route)
        return route.provider.open_read(bound)

    def _prepare_mutation(
        self,
        bound: SemanticUri,
        *,
        force_tunnel: bool,
        owner_tunnel: bool = False,
    ) -> tuple[VfsMountRouteInfo, bool]:
        """接收綁定 `SemanticUri` 與穿透旗標 → 解析路由、驗寫入權與唯讀穿透資格（不寫磁碟）→ 回傳 `(route, needs_tunnel)`，越權或唯讀違規拋 `YscbError`。"""
        cfg = self._cfg()
        route = vfs_inspect_mount_route(cfg.mount_table, bound)
        err_code = _check_scheme_write_error(cfg, bound, route)
        if err_code is not None:
            raise YscbError(
                err_code,
                f"Module '{cfg.module_id}' is not permitted to mutate '{bound}'.",
            )
        backing_hp = route.unmasked_host_path
        needs_tunnel = False
        if backing_hp is not None:
            is_prot = cfg.readonly_policy.is_protected(backing_hp) or cfg.readonly_policy.is_os_readonly(backing_hp)
            if is_prot:
                if not vfs_has_tunnel_privilege(
                    cfg,
                    force_tunnel=force_tunnel,
                    owner_tunnel=owner_tunnel,
                    backing_hp=backing_hp,
                ):
                    raise YscbError(
                        ErrorCode.READONLY_VIOLATION,
                        f"Write denied on readonly-protected path '{backing_hp}' ('{bound}').",
                    )
                needs_tunnel = True
            elif force_tunnel:
                needs_tunnel = True
        return (route, needs_tunnel)

    def _execute_mutation_write(
        self,
        uri: SemanticUri | str,
        *,
        force_tunnel: bool,
        owner_tunnel: bool,
        executable: Optional[bool],
        owner_only: bool,
        perform_fn: Callable[[_VfsScopeConfig, SemanticUri, VfsMountRouteInfo, Callable[[int, int, int], None]], _TScopedWrite],
    ) -> _TScopedWrite:
        """共用原子寫入協調外框：驗權、建立回音鉤子、按需啟用唯讀寫入通道並於重鎖後補記回音指紋。"""
        if executable is not None:
            require_pure_bool(executable, "executable")
        require_pure_bool(owner_only, "owner_only")
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        route, needs_tunnel = self._prepare_mutation(bound, force_tunnel=force_tunnel, owner_tunnel=owner_tunnel)
        if not bound.rel_path:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Operation requires a non-root file URI: '{bound}'.")
        backing_hp = route.unmasked_host_path

        def _on_before_replace(mtime_ns: int, size: int, ino: int) -> None:
            if backing_hp is not None:
                cfg.echo_guard.record_write(backing_hp, mtime_ns, size, ino)

        if needs_tunnel and backing_hp is not None:
            with cfg.readonly_policy.authorized_write_tunnel(backing_hp):
                res = perform_fn(cfg, bound, route, _on_before_replace)
            try:
                post_st = os.lstat(str(backing_hp))
                cfg.echo_guard.record_write(
                    backing_hp,
                    int(post_st.st_mtime_ns),
                    int(post_st.st_size),
                    int(post_st.st_ino),
                )
            except OSError:
                pass
            return res
        return perform_fn(cfg, bound, route, _on_before_replace)

    def _write_bytes_impl(
        self,
        uri: SemanticUri | str,
        data: bytes,
        *,
        force_tunnel: bool,
        owner_tunnel: bool = False,
        executable: Optional[bool] = None,
        owner_only: bool = False,
    ) -> None:
        """接收非根 URI、`bytes`、穿透旗標與可選 `executable`/`owner_only` → 委派 `_execute_mutation_write` 原子替換並記回音。"""
        if not isinstance(data, bytes):
            raise ValueError(f"write_bytes requires plain bytes, got {type(data).__name__}")

        def _perform(
            cfg: _VfsScopeConfig,
            bound: SemanticUri,
            route: VfsMountRouteInfo,
            on_before: Callable[[int, int, int], None],
        ) -> None:
            if cfg.is_kernel:
                vfs_kernel_write_bytes_atomic(
                    route.terminal_provider,
                    route.terminal_uri,
                    data,
                    before_replace=on_before,
                    executable=executable,
                    owner_only=owner_only,
                )
            elif (executable is not None or owner_only) and isinstance(
                route.terminal_provider, PhysicalDirectoryProvider
            ):
                vfs_scoped_write_physical_bytes_atomic(
                    route.terminal_provider,
                    route.terminal_uri,
                    data,
                    before_replace=on_before,
                    executable=executable,
                    owner_only=owner_only,
                )
            else:
                route.provider.write_bytes_atomic(bound, data, before_replace=on_before)

        self._execute_mutation_write(
            uri,
            force_tunnel=force_tunnel,
            owner_tunnel=owner_tunnel,
            executable=executable,
            owner_only=owner_only,
            perform_fn=_perform,
        )

    def _write_stream_impl(
        self,
        uri: SemanticUri | str,
        chunks: Iterable[bytes],
        *,
        force_tunnel: bool,
        owner_tunnel: bool = False,
        executable: Optional[bool] = None,
        owner_only: bool = False,
    ) -> int:
        """接收非根 URI、`chunks: Iterable[bytes]` 與可選 `executable`/`owner_only` → 委派 `_execute_mutation_write` 串流原子替換。"""
        def _perform(
            cfg: _VfsScopeConfig,
            bound: SemanticUri,
            route: VfsMountRouteInfo,
            on_before: Callable[[int, int, int], None],
        ) -> int:
            if cfg.is_kernel:
                return vfs_kernel_write_stream_atomic(
                    route.terminal_provider,
                    route.terminal_uri,
                    chunks,
                    before_replace=on_before,
                    executable=executable,
                    owner_only=owner_only,
                )
            if (executable is not None or owner_only) and isinstance(
                route.terminal_provider, PhysicalDirectoryProvider
            ):
                return vfs_scoped_write_physical_stream_atomic(
                    route.terminal_provider,
                    route.terminal_uri,
                    chunks,
                    before_replace=on_before,
                    executable=executable,
                    owner_only=owner_only,
                )
            return route.provider.write_stream_atomic(bound, chunks, before_replace=on_before)

        return self._execute_mutation_write(
            uri,
            force_tunnel=force_tunnel,
            owner_tunnel=owner_tunnel,
            executable=executable,
            owner_only=owner_only,
            perform_fn=_perform,
        )

    def write_bytes(
        self,
        uri: SemanticUri | str,
        data: bytes,
        *,
        executable: Optional[bool] = None,
        owner_only: bool = False,
    ) -> None:
        """接收非根 URI、`data: bytes` 與可選 `executable`/`owner_only` → 委派 `_write_bytes_impl(force_tunnel=False)` 原子寫入並記回音指紋 → 回傳 `None`，違規拋 `ValueError`/`YscbError`。"""
        self._write_bytes_impl(uri, data, force_tunnel=False, executable=executable, owner_only=owner_only)

    def write_stream(
        self,
        uri: SemanticUri | str,
        chunks: Iterable[bytes],
        *,
        executable: Optional[bool] = None,
        owner_only: bool = False,
    ) -> int:
        """接收非根 URI、`chunks: Iterable[bytes]` 與可選 `executable`/`owner_only` → 串流寫入同目錄暫存檔並原子替換（中斷零殘留），自動登記 `VfsEchoGuard` → 回傳實際寫入總位元組數。"""
        return self._write_stream_impl(uri, chunks, force_tunnel=False, executable=executable, owner_only=owner_only)

    def write_text(
        self,
        uri: SemanticUri | str,
        text: str,
        *,
        encoding: str = "utf-8",
        normalize_lf: bool = True,
        executable: Optional[bool] = None,
    ) -> None:
        """接收 URI、`text: str`、`encoding`、`normalize_lf` 與可選 `executable` → 經 `_encode_vfs_text` 驗純型別與 LF 編碼後委派 `write_bytes` 原子寫入 → 違規拋 `ValueError`/`YscbError`。"""
        self.write_bytes(
            uri,
            _encode_vfs_text(text, encoding=encoding, normalize_lf=normalize_lf),
            executable=executable,
        )

    def write_json(self, uri: SemanticUri | str, payload: JsonObject, *, indent: int = 2) -> None:
        """接收 URI、`JsonObject` 與 `indent`（`0..16`）→ 經 `_encode_vfs_json` 驗嚴格 JSON 與 UTF-8+LF 編碼後委派 `write_bytes` 寫入 → 違規拋 `ValueError`/`YscbError`。"""
        self.write_bytes(uri, _encode_vfs_json(payload, indent=indent, label="write_json"))

    def write_bytes_through_readonly(
        self,
        uri: SemanticUri | str,
        data: bytes,
        *,
        executable: Optional[bool] = None,
    ) -> None:
        """接收非根 URI、`data: bytes` 與可選 `executable` → 以 `owner_tunnel=True` 經 `_write_bytes_impl` 解鎖、原子覆寫並重鎖 → 回傳 `None`，無權拋 `ValueError`/`YscbError`。"""
        self._write_bytes_impl(uri, data, force_tunnel=False, owner_tunnel=True, executable=executable)

    def write_text_through_readonly(
        self,
        uri: SemanticUri | str,
        text: str,
        *,
        encoding: str = "utf-8",
        normalize_lf: bool = True,
        executable: Optional[bool] = None,
    ) -> None:
        """接收 URI、`text: str`、`encoding`、`normalize_lf` 與可選 `executable` → 經 `_encode_vfs_text` 編碼後動態分派 `self.write_bytes_through_readonly` 寫入 → 違規拋 `ValueError`/`YscbError`。"""
        self.write_bytes_through_readonly(
            uri,
            _encode_vfs_text(text, encoding=encoding, normalize_lf=normalize_lf),
            executable=executable,
        )

    def write_json_through_readonly(self, uri: SemanticUri | str, payload: JsonObject, *, indent: int = 2) -> None:
        """接收 URI、`JsonObject` 與 `indent` → 經 `_encode_vfs_json` 編碼後動態分派 `self.write_bytes_through_readonly` 穿透寫入 → 違規拋 `ValueError`/`YscbError`。"""
        self.write_bytes_through_readonly(uri, _encode_vfs_json(payload, indent=indent, label="write_json_through_readonly"))

    def mkdir(self, uri: SemanticUri | str, *, parents: bool = True) -> None:
        """接收目錄 URI 與 `parents: bool` → 審核寫入權後經 `provider.mkdir`（核心別名轉 `vfs_kernel_mkdir`）建目錄 → 回傳 `None`，異常拋 `YscbError`/`OSError`。"""
        require_pure_bool(parents, "parents")
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        route, _needs_tunnel = self._prepare_mutation(bound, force_tunnel=False)
        provider = route.provider
        if cfg.is_kernel and VfsCapabilities.WRITABLE not in provider.base_capabilities:
            term_prov = route.terminal_provider
            term_uri = route.terminal_uri
            if not parents and bound != term_uri:
                if not bound.rel_path and term_uri.rel_path:
                    vfs_kernel_mkdir(term_prov, term_uri, parents=True)
                    return
                if bound.rel_path and "/" not in bound.rel_path and term_uri.rel_path:
                    prefix_rel = term_uri.rel_path.rsplit("/", 1)[0] if "/" in term_uri.rel_path else ""
                    if prefix_rel:
                        vfs_kernel_mkdir(term_prov, SemanticUri(term_uri.scheme, prefix_rel), parents=True)
            vfs_kernel_mkdir(term_prov, term_uri, parents=parents)
            return
        provider.mkdir(bound, parents=parents)

    def _delete_impl(
        self,
        uri: SemanticUri | str,
        *,
        recursive: bool,
        owner_tunnel: bool,
    ) -> bool:
        """接收非根 URI、`recursive` 與 `owner_tunnel` → 驗子掛載/控制面/唯讀，穿透解鎖失敗逆序回滾並記 `-1` 墓碑 → 回傳刪除 `bool`，違規拋 `YscbError`。"""
        require_pure_bool(recursive, "recursive")
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        route, needs_tunnel = self._prepare_mutation(bound, force_tunnel=False, owner_tunnel=owner_tunnel)
        if not bound.rel_path:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Delete operation requires a non-root URI: '{bound}'.")
        provider = route.provider
        backing_hp = route.unmasked_host_path
        has_global_tunnel = vfs_has_tunnel_privilege(cfg, force_tunnel=False)
        if backing_hp is not None:
            vfs_assert_no_protected_submount_descendant(cfg, backing_hp, "delete")
        if backing_hp is not None and recursive:
            vfs_assert_no_covering_control_in_subtree(cfg, backing_hp, bound, "recursively delete")
            if not has_global_tunnel:
                vfs_assert_subtree_not_readonly_protected(
                    cfg.readonly_policy,
                    backing_hp,
                    owner_for_tunnel=(cfg.module_id.value if owner_tunnel else None),
                )
        subtree_files: list[tuple[HostPath, str]] = (
            vfs_collect_subtree_regular_files(backing_hp, limit=_MAX_SUBTREE_ECHO_FILES)
            if (backing_hp is not None and recursive)
            else []
        )
        unlocked_files_rb: list[HostPath] = []
        unlocked_raw_files_rb: list[tuple[str, int]] = []
        unlocked_dirs_rb: list[tuple[str, int]] = []
        try:
            with ExitStack() as stack:
                if backing_hp is not None and needs_tunnel and os.path.isfile(str(backing_hp)):
                    stack.enter_context(cfg.readonly_policy.authorized_write_tunnel(backing_hp))
                elif (
                    backing_hp is not None
                    and recursive
                    and (owner_tunnel or has_global_tunnel)
                    and os.path.isdir(str(backing_hp))
                ):
                    unlocked_files_rb, unlocked_raw_files_rb, unlocked_dirs_rb = _unlock_delete_subtree_ro(
                        cfg, backing_hp
                    )
                if cfg.is_kernel:
                    deleted = vfs_kernel_delete(route.terminal_provider, route.terminal_uri, recursive=recursive)
                else:
                    deleted = provider.delete(bound, recursive=recursive)
        # Why: 遞迴穿透刪除失敗時須確認非 Symlink 後逆序還原檔案與目錄唯讀位元，防殘留半解鎖子樹。
        except BaseException as exc:
            _rollback_delete_unlocks(cfg, unlocked_files_rb, unlocked_raw_files_rb, unlocked_dirs_rb)
            if isinstance(exc, PermissionError):
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Permission denied deleting '{bound}': {exc}") from exc
            raise
        if deleted and backing_hp is not None:
            cfg.echo_guard.record_write(backing_hp, -1, -1, -1)
            for child_hp, _rel_sub in subtree_files:
                cfg.echo_guard.record_write(child_hp, -1, -1, -1)
        return deleted

    def delete(self, uri: SemanticUri | str, *, recursive: bool = False) -> bool:
        """接收非根 URI 與 `recursive: bool` → 以 `owner_tunnel=False` 經 `_delete_impl` 擋控制面與唯讀項 → 已刪回傳 `True`、缺檔 `False`，違規拋 `OSError`/`YscbError`。"""
        return self._delete_impl(uri, recursive=recursive, owner_tunnel=False)

    def delete_through_readonly(self, uri: SemanticUri | str, *, recursive: bool = False) -> bool:
        """接收非根 URI 與 `recursive: bool` → 以 `owner_tunnel=True` 經 `_delete_impl` 解鎖刪除唯讀項 → 回傳是否刪除之 `bool`，無擁有權或越權拋 `YscbError`。"""
        return self._delete_impl(uri, recursive=recursive, owner_tunnel=True)

    def _try_atomic_move_with_tunnels(
        self,
        cfg: _VfsScopeConfig,
        *,
        is_dir: bool,
        src_hp: Optional[HostPath],
        dst_hp: Optional[HostPath],
        src_tunnel: bool,
        dst_tunnel: bool,
        single_src_prot: bool,
        single_src_ro: bool,
        relocated_ro_children: Sequence[VfsRelocatedRoChild],
        moved_children: Sequence[tuple[HostPath, str]],
        move_fn: Callable[[], None],
    ) -> bool:
        """於唯讀通道保護下執行單步原子搬移，成功時同步唯讀狀態與回音並回 True；遇 EXDEV 回 False。"""
        try:
            with ExitStack() as stack:
                if src_tunnel and src_hp is not None and os.path.isfile(str(src_hp)):
                    stack.enter_context(cfg.readonly_policy.authorized_write_tunnel(src_hp))
                if dst_tunnel and dst_hp is not None:
                    stack.enter_context(cfg.readonly_policy.authorized_write_tunnel(dst_hp))
                move_fn()
        except OSError as exc:
            if exc.errno == errno.EXDEV:
                return False
            raise
        vfs_finalize_move_relocation(
            cfg,
            is_dir=is_dir,
            src_hp=src_hp,
            dst_hp=dst_hp,
            single_src_prot=single_src_prot,
            single_src_ro=single_src_ro,
            relocated_ro_children=relocated_ro_children,
        )
        self._record_move_echo(src_hp, dst_hp, moved_children)
        return True

    def move(self, src: SemanticUri | str, dst: SemanticUri | str) -> None:
        """接收非根雙端 URI → 驗寫入/子掛載/控制面/Symlink/唯讀，原子搬移並遷唯讀與回音，`EXDEV` 轉跨掛載搬移 → 回傳 `None`，違規拋例外。"""
        cfg = self._cfg()
        bound_src = self.bind_uri(src)
        bound_dst = self.bind_uri(dst)
        src_route, src_tunnel = self._prepare_mutation(bound_src, force_tunnel=False)
        dst_route, dst_tunnel = self._prepare_mutation(bound_dst, force_tunnel=False)
        if not bound_src.rel_path or not bound_dst.rel_path:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Move operation requires non-root source and destination URIs: '{bound_src}' -> '{bound_dst}'.",
            )
        src_hp = src_route.unmasked_host_path
        dst_hp = dst_route.unmasked_host_path
        has_move_tunnel = vfs_has_tunnel_privilege(cfg, force_tunnel=False)
        if src_hp is not None:
            vfs_assert_no_protected_submount_descendant(cfg, src_hp, "move")
            if not has_move_tunnel:
                vfs_assert_subtree_not_readonly_protected(cfg.readonly_policy, src_hp)
        if dst_hp is not None:
            vfs_assert_no_protected_submount_descendant(cfg, dst_hp, "overwrite via move")
            if not has_move_tunnel and os.path.lexists(str(dst_hp)):
                vfs_assert_subtree_not_readonly_protected(cfg.readonly_policy, dst_hp)
        src_st = self.stat(bound_src)
        if not src_st.exists:
            raise FileNotFoundError(f"Source URI does not exist: '{bound_src}'")
        term_src = src_route.terminal_uri
        term_dst = dst_route.terminal_uri
        if term_src == term_dst or (
            src_hp is not None
            and dst_hp is not None
            and os.path.normpath(str(src_hp)) == os.path.normpath(str(dst_hp))
            and term_src.rel_path.rsplit("/", 1)[-1] == term_dst.rel_path.rsplit("/", 1)[-1]
        ):
            return
        if src_hp is not None and dst_hp is not None:
            norm_src = src_hp.comparison_key.rstrip("/\\")
            norm_dst = dst_hp.comparison_key.rstrip("/\\")
            if norm_dst.startswith(f"{norm_src}{os.sep}") or norm_src.startswith(f"{norm_dst}{os.sep}"):
                raise ValueError(f"Cannot move overlapping ancestor/descendant paths: '{bound_src}' -> '{bound_dst}'")
        relocated_ro_children: list[VfsRelocatedRoChild] = []
        moved_children: list[tuple[HostPath, str]] = []
        echo_limit = _MAX_SUBTREE_ECHO_FILES // 2
        single_src_ro = (
            (not src_st.is_dir) and src_hp is not None and dst_hp is not None and cfg.readonly_policy.is_os_readonly(src_hp)
        )
        single_src_prot = (not src_st.is_dir) and src_hp is not None and cfg.readonly_policy.is_protected(src_hp)
        if src_st.is_dir and src_hp is not None and dst_hp is not None:
            relocated_ro_children, moved_children = _scan_move_source_subtree(
                cfg,
                bound_src=bound_src,
                bound_dst=bound_dst,
                src_route=src_route,
                dst_route=dst_route,
                src_hp=src_hp,
                dst_hp=dst_hp,
                has_move_tunnel=has_move_tunnel,
                echo_limit=echo_limit,
            )
        elif src_st.is_dir and src_hp is not None:
            moved_children = vfs_collect_subtree_regular_files(src_hp, limit=echo_limit)
        if term_src.scheme == term_dst.scheme:
            s_rel, d_rel = term_src.rel_path, term_dst.rel_path
            if (not s_rel) or (not d_rel) or d_rel.startswith(f"{s_rel}/") or s_rel.startswith(f"{d_rel}/"):
                raise ValueError(f"Cannot move overlapping ancestor/descendant URIs: '{bound_src}' -> '{bound_dst}'")
            term_prov = src_route.terminal_provider
            if cfg.is_kernel or VfsCapabilities.WRITABLE in term_prov.base_capabilities:
                moved = self._try_atomic_move_with_tunnels(
                    cfg,
                    is_dir=src_st.is_dir,
                    src_hp=src_hp,
                    dst_hp=dst_hp,
                    src_tunnel=src_tunnel,
                    dst_tunnel=dst_tunnel,
                    single_src_prot=single_src_prot,
                    single_src_ro=single_src_ro,
                    relocated_ro_children=relocated_ro_children,
                    moved_children=moved_children,
                    move_fn=(lambda: vfs_kernel_move(term_prov, term_src, term_dst))
                    if cfg.is_kernel
                    else (lambda: term_prov.move(term_src, term_dst)),
                )
                if moved:
                    return
        # Why: 跨 Scheme 移入 config.local:// 必須經由 _cross_provider_move 原子重寫以強制套用 0o700/0o600 與 Win32 擁有者專屬 DACL，禁止直接 os.replace 帶入外部寬鬆權限。
        if src_hp is not None and dst_hp is not None and term_dst.scheme != "config.local":
            raw_src, raw_dst = str(src_hp), str(dst_hp)
            if has_symlink_raw_path(raw_src) or has_symlink_raw_path(raw_dst):
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing move traversing symlink: '{bound_src}' -> '{bound_dst}'")
            os.makedirs(str(dst_hp.path.parent), exist_ok=True)
            if has_symlink_raw_path(raw_dst):
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing move destination traversing symlink: {raw_dst}")
            def _direct_replace() -> None:
                vfs_prepare_move_collision(raw_src, raw_dst, err_dst=str(bound_dst))
                vfs_replace_entry_with_retry(raw_src, raw_dst)
            if self._try_atomic_move_with_tunnels(
                cfg,
                is_dir=src_st.is_dir,
                src_hp=src_hp,
                dst_hp=dst_hp,
                src_tunnel=src_tunnel,
                dst_tunnel=dst_tunnel,
                single_src_prot=single_src_prot,
                single_src_ro=single_src_ro,
                relocated_ro_children=relocated_ro_children,
                moved_children=moved_children,
                move_fn=_direct_replace,
            ):
                return
        self._cross_provider_move(bound_src, bound_dst)

    def _record_move_echo(
        self,
        src_hp: Optional[HostPath],
        dst_hp: Optional[HostPath],
        moved_children: Sequence[tuple[HostPath, str]],
    ) -> None:
        """接收選填雙端 `HostPath` 與子檔清單 → 來源寫 `VfsEchoGuard` `-1` 墓碑，目的 `lstat` 記 `(mtime_ns, size, ino)` → 回傳 `None`，缺檔略過 `OSError`。"""
        cfg = self._cfg()
        if src_hp is not None:
            cfg.echo_guard.record_write(src_hp, -1, -1, -1)
            for child_src_hp, _rel_sub in moved_children:
                cfg.echo_guard.record_write(child_src_hp, -1, -1, -1)
        if dst_hp is not None:
            try:
                st = os.lstat(str(dst_hp))
                cfg.echo_guard.record_write(dst_hp, int(st.st_mtime_ns), int(st.st_size), int(st.st_ino))
            except OSError:
                pass
            for _child_src_hp, rel_sub in moved_children:
                try:
                    child_dst_hp = HostPath(os.path.join(str(dst_hp), rel_sub))
                    cst = os.lstat(str(child_dst_hp))
                    cfg.echo_guard.record_write(
                        child_dst_hp,
                        int(cst.st_mtime_ns),
                        int(cst.st_size),
                        int(cst.st_ino),
                    )
                except (OSError, ValueError):
                    continue

    def _cross_provider_move(self, bound_src: SemanticUri, bound_dst: SemanticUri) -> None:
        """接收跨掛載雙端 URI → 驗空目錄及子樹 `.git`/寫入/唯讀防線，以 `mkdir`/`read_bytes`/`write_bytes` 複製後刪來源 → 回傳 `None`，違規拋 `OSError`/`YscbError`。"""
        src_st = self.stat(bound_src)
        if not src_st.exists:
            raise FileNotFoundError(f"Source URI does not exist: '{bound_src}'")
        dst_st = self.stat(bound_dst)
        if not src_st.is_dir:
            if dst_st.exists and dst_st.is_dir:
                raise IsADirectoryError(errno.EISDIR, "Destination is a directory", str(bound_dst))
            payload = self.read_bytes(bound_src)
            self.write_bytes(bound_dst, payload)
            self.delete(bound_src, recursive=False)
            return
        if dst_st.exists:
            if not dst_st.is_dir:
                raise NotADirectoryError(errno.ENOTDIR, "Destination is not a directory", str(bound_dst))
            if any(True for _ in self.iter_entries(bound_dst, recursive=False)):
                raise OSError(errno.ENOTEMPTY, "Destination directory is not empty", str(bound_dst))
        cfg = self._cfg()
        src_route_chk, _ = self._prepare_mutation(bound_src, force_tunnel=False)
        dst_route_chk, _ = self._prepare_mutation(bound_dst, force_tunnel=False)
        has_move_tunnel = vfs_has_tunnel_privilege(cfg, force_tunnel=False)
        src_root_hp = src_route_chk.unmasked_host_path
        dst_root_hp = dst_route_chk.unmasked_host_path
        checks_git_ctrl = False
        if not cfg.is_kernel:
            src_cov_schemes = (
                {m_sch for m_sch, _ in cfg.mount_table.iter_covering_mounts(src_root_hp)}
                if src_root_hp is not None
                else set()
            ) | {bound_src.scheme, src_route_chk.terminal_uri.scheme}
            dst_cov_schemes = (
                {m_sch for m_sch, _ in cfg.mount_table.iter_covering_mounts(dst_root_hp)}
                if dst_root_hp is not None
                else set()
            ) | {bound_dst.scheme, dst_route_chk.terminal_uri.scheme}
            checks_git_ctrl = bool((src_cov_schemes | dst_cov_schemes) & {"project", "yscb.host", "yscb"})
            if checks_git_ctrl and _has_git_control_segment(bound_dst.rel_path):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{cfg.module_id}' cannot move into '.git' control metadata '{bound_dst}'.",
                )
        base_len = len(bound_src.rel_path) + (1 if bound_src.rel_path else 0)
        planned: list[tuple[SemanticUri, SemanticUri, bool]] = []
        for child_uri in list(self.iter_entries(bound_src, recursive=True)):
            sub_rel = child_uri.rel_path[base_len:]
            if checks_git_ctrl and any(seg.lower() == ".git" for seg in sub_rel.split("/") if seg):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{cfg.module_id}' cannot move '.git' control metadata into '{bound_dst}'.",
                )
            target_child = bound_dst.join(sub_rel)
            child_dst_route, _ = self._prepare_mutation(target_child, force_tunnel=False)
            _ = self._prepare_mutation(child_uri, force_tunnel=False)
            child_dst_hp = child_dst_route.unmasked_host_path
            if child_dst_hp is not None and cfg.readonly_policy.is_protected(child_dst_hp) and not has_move_tunnel:
                raise YscbError(
                    ErrorCode.READONLY_VIOLATION,
                    f"Move destination child '{sub_rel}' under '{bound_dst}' is protected by ReadonlyPolicy.",
                )
            child_st = self.stat(child_uri)
            planned.append((child_uri, target_child, child_st.is_dir))
        self.mkdir(bound_dst, parents=True)
        for child_uri, target_child, is_dir_child in planned:
            if is_dir_child:
                self.mkdir(target_child, parents=True)
            else:
                self.write_bytes(target_child, self.read_bytes(child_uri))
        self.delete(bound_src, recursive=True)

    def iter_entries(self, uri: SemanticUri | str, *, recursive: bool = False) -> Iterator[SemanticUri]:
        """接收目錄 URI 與 `recursive: bool` → 驗讀取隔離後經 `provider.iter_entries` 惰性列舉並過濾 → 回傳 `Iterator[SemanticUri]`，違規拋例外。"""
        require_pure_bool(recursive, "recursive")
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        route = vfs_inspect_mount_route(cfg.mount_table, bound)
        vfs_assert_scheme_read_allowed(cfg, bound, route)
        raw_entries = route.provider.iter_entries(bound, recursive=recursive)
        if cfg.is_kernel or vfs_is_uniform_readable_physical_subtree(cfg, route):
            return raw_entries
        return vfs_filter_readable_entries(cfg, raw_entries)

    def try_get_physical_path(self, uri: SemanticUri | str) -> Optional[HostPath]:
        """接收 `SemanticUri | str` → 驗讀取隔離後查實體路徑（無寫入）→ 實體回傳 `HostPath`、虛擬 `None`，越權拋 `YscbError`。"""
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        route = vfs_inspect_mount_route(cfg.mount_table, bound)
        vfs_assert_scheme_read_allowed(cfg, bound, route)
        if route.unmasked_host_path is not None and VfsCapabilities.PHYSICAL_PATH in route.provider.base_capabilities:
            return route.unmasked_host_path
        return route.provider.try_get_physical_path(bound)

    def glob(self, uri_dir: SemanticUri | str, pattern: str) -> tuple[SemanticUri, ...]:
        """接收 `uri_dir` 與相對 `pattern` → 編譯萬用字元並驗讀取權（缺檔回傳 `()`），遞迴篩一般檔排序 → 回傳 `tuple[SemanticUri, ...]`，違規拋 `ValueError`/`YscbError`。"""
        glob_matches = vfs_compile_posix_glob_pattern(pattern)
        cfg = self._cfg()
        bound_dir = self.bind_uri(uri_dir)
        route = vfs_inspect_mount_route(cfg.mount_table, bound_dir)
        vfs_assert_scheme_read_allowed(cfg, bound_dir, route)
        dir_st = self.stat(bound_dir)
        if not dir_st.exists or not dir_st.is_dir:
            return ()
        base_prefix = f"{bound_dir.rel_path}/" if bound_dir.rel_path else ""
        matches: list[SemanticUri] = []
        for entry_uri in self.iter_entries(bound_dir, recursive=True):
            if base_prefix:
                if not entry_uri.rel_path.startswith(base_prefix):
                    continue
                rel_sub = entry_uri.rel_path[len(base_prefix) :]
            else:
                rel_sub = entry_uri.rel_path
            if not rel_sub or not glob_matches(rel_sub):
                continue
            ent_st = self.stat(entry_uri)
            if not ent_st.exists or ent_st.is_dir:
                continue
            matches.append(entry_uri)
        return tuple(sorted(matches, key=str))

    def resolve_caller_uri(self, raw_path: str, caller_cwd: HostPath) -> SemanticUri:
        """不可信入口，接收 `raw_path` 與 `caller_cwd` → 擋控制字元、UNC、`:` 與 Symlink，收斂至最深掛載 → 回傳 `SemanticUri`，違規拋 `ValueError`/`YscbError`。"""
        require_pure_str(raw_path, "raw_path", non_empty=True)
        if not isinstance(caller_cwd, HostPath):
            raise ValueError(f"resolve_caller_uri requires HostPath caller_cwd, got {caller_cwd!r}")
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_path) or not raw_path.strip():
            raise ValueError(f"Invalid caller path containing blank or control characters: {raw_path!r}")
        clean = raw_path.strip()
        cfg = self._cfg()
        if "://" in clean:
            bound = self.bind_uri(clean)
            if not cfg.is_kernel and bound.scheme in _KERNEL_READ_DENIED_SCHEMES:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{cfg.module_id}' is not permitted to resolve protected URI '{bound}'.",
                )
            try:
                route = vfs_inspect_mount_route(cfg.mount_table, bound)
            except YscbError as exc:
                cause = exc.__cause__
                if exc.detail.code == ErrorCode.SECURITY_GATED or (
                    isinstance(cause, YscbError) and cause.detail.code == ErrorCode.SECURITY_GATED
                ):
                    raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink path behind URI '{bound}'.") from exc
                if exc.detail.code == ErrorCode.URI_UNDEFINED:
                    rules_by_scheme = {r.scheme: r for r in cfg.mount_table.list_rules()}
                    cur_scheme = bound.scheme
                    visited_schemes: set[str] = set()
                    while cur_scheme not in visited_schemes:
                        visited_schemes.add(cur_scheme)
                        if not cfg.is_kernel and cur_scheme in _KERNEL_READ_DENIED_SCHEMES:
                            raise YscbError(
                                ErrorCode.ACCESS_DENIED,
                                f"Module '{cfg.module_id}' is not permitted to resolve protected URI '{bound}'.",
                            ) from exc
                        rule = rules_by_scheme.get(cur_scheme)
                        if rule is None or rule.target_uri is None:
                            break
                        cur_scheme = rule.target_uri.scheme
                    raise
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Mount scheme is unavailable for '{bound}': {exc.detail.message}") from exc
            if not cfg.is_kernel and (
                bound.scheme in _KERNEL_READ_DENIED_SCHEMES
                or route.terminal_uri.scheme in _KERNEL_READ_DENIED_SCHEMES
            ):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{cfg.module_id}' is not permitted to resolve protected URI '{bound}'.",
                )
            vfs_assert_scheme_read_allowed(cfg, bound, route)
            if route.unmasked_host_path is not None:
                raw_backing = str(route.unmasked_host_path)
                if has_symlink_raw_path(raw_backing) or is_symlink_or_reparse(raw_backing):
                    raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink path behind URI '{bound}'.")
                _ = vfs_select_deepest_allowed_mounts(cfg, route.unmasked_host_path, clean)
            return bound
        is_unc_input = (len(clean) >= 2 and clean[0] in ("\\", "/") and clean[1] in ("\\", "/")) or PureWindowsPath(clean).drive.startswith("\\\\")
        if IS_WINDOWS and is_unc_input:
            cand_share = PureWindowsPath(clean.replace("/", "\\")).drive.lower()
            allowed_shares = {
                PureWindowsPath(str(m_root).replace("/", "\\")).drive.lower()
                for _m_sch, m_root in vfs_list_physical_mount_roots(cfg.mount_table)
                if PureWindowsPath(str(m_root).replace("/", "\\")).drive.startswith("\\\\")
            }
            if not cand_share or cand_share not in allowed_shares:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"UNC network path '{clean}' is outside all mounted local workspace VFS roots.",
                )
        cand = Path(clean)
        if (cand.drive or cand.anchor) and not cand.is_absolute():
            raise ValueError(f"Half-qualified drive or root-relative path is forbidden: {raw_path!r}")
        segs_to_check = cand.parts[1:] if cand.is_absolute() else cand.parts
        if any(":" in seg for seg in segs_to_check):
            raise ValueError(f"Illegal drive or stream syntax in path: {raw_path!r}")
        raw_joined = str(cand) if cand.is_absolute() else os.path.join(str(caller_cwd), clean)
        norm_raw = os.path.normpath(normalize_posix_root_alias(raw_joined))
        if raw_joined != norm_raw:
            vfs_assert_no_uncollapsed_raw_symlink(raw_joined, clean)
        if has_symlink_raw_path(norm_raw) or is_symlink_or_reparse(norm_raw):
            raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink path: '{clean}'.")
        target_hp = HostPath(norm_raw)
        candidates = vfs_select_deepest_allowed_mounts(
            cfg, target_hp, clean, caller_verified_no_symlink=True
        )
        if not candidates:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"No accessible VFS mount covers path '{clean}'.")
        chosen_uri = next((m_uri for m_sch, m_uri in candidates if m_sch == "project"), candidates[0][1])
        chosen_route = vfs_inspect_mount_route_verified(cfg.mount_table, chosen_uri, target_hp)
        if not cfg.is_kernel and (
            chosen_uri.scheme in _KERNEL_READ_DENIED_SCHEMES
            or chosen_route.terminal_uri.scheme in _KERNEL_READ_DENIED_SCHEMES
        ):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Module '{cfg.module_id}' is not permitted to resolve protected URI '{chosen_uri}'.",
            )
        vfs_assert_scheme_read_allowed(cfg, chosen_uri, chosen_route)
        return chosen_uri

    def import_tree_dereferencing_symlinks(self, src_dir: HostPath, dst_uri: SemanticUri | str) -> int:
        """外部匯入入口，接收 `src_dir: HostPath` 與 `dst_uri` → 驗不重疊與隔離，40 跳內解參考相對 Symlink 並 `O_NOFOLLOW` 讀寫 → 回傳檔數 `int`，違規拋 `YscbError`。"""
        if not isinstance(src_dir, HostPath):
            raise ValueError(f"import_tree_dereferencing_symlinks requires HostPath src_dir, got {src_dir!r}")
        raw_input_src = str(src_dir)
        if not os.path.lexists(raw_input_src):
            raise FileNotFoundError(f"Source directory does not exist: '{src_dir}'")
        if is_symlink_or_reparse(raw_input_src) or has_symlink_raw_path(raw_input_src):
            raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink or reparse import root: '{src_dir}'")
        raw_root = safe_realpath(raw_input_src)
        if not os.path.isdir(raw_root):
            raise FileNotFoundError(f"Source directory does not exist: '{src_dir}'")
        norm_root = os.path.normcase(raw_root)

        cfg = self._cfg()
        bound_dst = self.bind_uri(dst_uri)
        dst_route = vfs_inspect_mount_route(cfg.mount_table, bound_dst)
        w_err = _check_scheme_write_error(cfg, bound_dst, dst_route)
        if w_err is not None:
            raise YscbError(w_err, f"Module '{cfg.module_id}' is not permitted to write '{bound_dst}'.")
        _assert_import_source_isolation(cfg, src_dir, raw_root, norm_root)
        if dst_route.unmasked_host_path is not None:
            norm_dst = os.path.normcase(safe_realpath(str(dst_route.unmasked_host_path)))
            try:
                common_sd = os.path.commonpath([norm_root, norm_dst])
            except ValueError:
                common_sd = ""
            if common_sd in (norm_root, norm_dst):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Import source '{src_dir}' and destination '{bound_dst}' must not overlap.")

        planned_dirs, planned_files = _stage_import_tree_entries(src_dir, raw_root, norm_root, bound_dst)
        self._validate_import_plan(cfg, bound_dst, planned_dirs, planned_files)
        self.mkdir(bound_dst, parents=True)
        for d_uri in planned_dirs:
            self.mkdir(d_uri, parents=True)
        for f_uri, resolved_ent in planned_files:
            data = read_nofollow_regular_bytes(resolved_ent)
            if data is None:
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Unreadable regular file during tree import: '{resolved_ent}'")
            self.write_bytes(f_uri, data)
        return len(planned_files)

    def _validate_import_plan(
        self,
        cfg: _VfsScopeConfig,
        bound_dst: SemanticUri,
        planned_dirs: Sequence[SemanticUri],
        planned_files: Sequence[tuple[SemanticUri, str]],
    ) -> None:
        """預檢匯入目標目錄與全部計畫路徑之權限、子掛載防護與檔案／目錄類型碰撞。"""
        for target_dir_uri, op_lbl in ((bound_dst, "import tree into"), *((d, "import directory into") for d in planned_dirs)):
            d_route, _ = self._prepare_mutation(target_dir_uri, force_tunnel=False)
            d_hp = d_route.unmasked_host_path
            if d_hp is not None:
                vfs_assert_no_protected_submount_descendant(cfg, d_hp, op_lbl, forbid_any_mount_root=False)
                if os.path.lexists(str(d_hp)) and not os.path.isdir(str(d_hp)):
                    raise YscbError(ErrorCode.ACCESS_DENIED, f"Import destination '{target_dir_uri}' collides with an existing non-directory.")
        for f_uri, _res_ent in planned_files:
            f_route, _ = self._prepare_mutation(f_uri, force_tunnel=False)
            f_hp = f_route.unmasked_host_path
            if f_hp is not None:
                vfs_assert_no_protected_submount_descendant(cfg, f_hp, "import file over")
                if os.path.isdir(str(f_hp)) and not os.path.islink(str(f_hp)):
                    raise YscbError(ErrorCode.ACCESS_DENIED, f"Import file '{f_uri}' collides with an existing directory.")


class KernelVfs(ScopedVfs):
    """繼承 `ScopedVfs` 之核心特權門面（`core`、`is_kernel=True`），存取核心 scheme 並強制穿透唯讀。Post-init Invariants：`__slots__ = ()` 無額外狀態，共享 `VfsHub` 鎖且無控制代碼。"""

    __slots__ = ()

    @property
    def mount_table(self) -> UriMountTable:
        """核心唯讀屬性，要求經 `VfsHub.for_kernel()` 鑄造 → 由 `_cfg()` 讀取共享 `UriMountTable`（無鎖/I/O）→ 回傳 `UriMountTable`，未初始化拋 `RuntimeError`。"""
        return self._cfg().mount_table

    def resolve_terminal_uri(self, uri: SemanticUri | str) -> SemanticUri:
        """接收 `SemanticUri | str` → 綁定 `core` 後經 `vfs_inspect_mount_route` 展開別名鏈（含鎖與路徑檢查）→ 回傳終端 `SemanticUri`，未定義或環路拋 `YscbError`。"""
        cfg = self._cfg()
        return vfs_inspect_mount_route(cfg.mount_table, self.bind_uri(uri)).terminal_uri

    def write_bytes_through_readonly(
        self,
        uri: SemanticUri | str,
        data: bytes,
        *,
        executable: Optional[bool] = None,
    ) -> None:
        """接收非根 URI、`data: bytes` 與可選 `executable` → 以 `force_tunnel=True` 經 `_write_bytes_impl` 強制解鎖、覆寫並重鎖唯讀檔 → 回傳 `None`，違規拋 `ValueError`/`YscbError`。"""
        self._write_bytes_impl(uri, data, force_tunnel=True, executable=executable)


def _encode_vfs_text(text: str, *, encoding: str, normalize_lf: bool) -> bytes:
    """接收 `text`、`encoding` 與 `normalize_lf`（零 I/O）→ 驗證純型別並依旗標正規化 LF 後編碼為 `bytes` → 違規拋 `TypeError`/`ValueError`/`LookupError`。"""
    require_pure_str(text, "text")
    require_pure_str(encoding, "encoding", non_empty=True)
    require_pure_bool(normalize_lf, "normalize_lf")
    out_text = text.replace("\r\n", "\n").replace("\r", "\n") if normalize_lf else text
    return out_text.encode(encoding)


def _encode_vfs_json(payload: JsonObject, *, indent: int, label: str) -> bytes:
    """接收 `JsonObject`、`indent`（`0..16`）與呼叫標籤（零 I/O）→ 驗證嚴格 JSON 物件並序列化為尾隨 LF 之 UTF-8 `bytes` → 超深或非法型別拋 `TypeError`/`ValueError`。"""
    safe_indent = require_pure_int(indent, "indent", min_val=0, max_val=16)
    normalized = clone_strict_json_object(payload, max_depth=MAX_USER_JSON_DEPTH, label=f"{label} payload")
    try:
        return (json.dumps(normalized, indent=safe_indent, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    except RecursionError as exc:
        raise ValueError(f"{label} payload exceeded maximum recursion depth.") from exc


def _mint_scoped_vfs(cfg: _VfsScopeConfig) -> ScopedVfs:
    """接收非核心 `_VfsScopeConfig` → 配置 `ScopedVfs` 並以 `object.__setattr__` 寫入 `_scope_cfg` slot（無鎖/I/O）防繞過 `VfsHub` → 回傳 `ScopedVfs`。"""
    inst = ScopedVfs()
    object.__setattr__(inst, "_scope_cfg", cfg)
    return inst


def _mint_kernel_vfs(cfg: _VfsScopeConfig) -> KernelVfs:
    """接收綁定 `core` 且 `is_kernel=True` 之 `_VfsScopeConfig` → 配置 `KernelVfs` 寫入 `_scope_cfg` slot（無鎖/I/O）→ 回傳 `KernelVfs`，不拋錯。"""
    inst = KernelVfs()
    object.__setattr__(inst, "_scope_cfg", cfg)
    return inst


class VfsHub:
    """工作區 VFS 協調根，持共享掛載表、唯讀策略、回音守衛與存取策略鑄造門面。Post-init Invariants：四項引用不可變且執行緒安全共享，無開啟控制代碼。"""

    def __init__(
        self,
        mount_table: UriMountTable,
        *,
        readonly_policy: Optional[ReadonlyPolicy] = None,
        echo_guard: Optional[VfsEchoGuard] = None,
        access_policy: Optional[AccessPolicy] = None,
    ) -> None:
        """接收必填 `UriMountTable` 與選填策略元件 → 嚴格驗執行期型別並補預設實例（無鎖/I/O）→ 完成 `VfsHub` 初始化，任一參數型別不符拋 `ValueError`。"""
        if not isinstance(mount_table, UriMountTable):
            raise ValueError(f"VfsHub requires UriMountTable, got {mount_table!r}")
        if readonly_policy is not None and not isinstance(readonly_policy, ReadonlyPolicy):
            raise ValueError(f"VfsHub readonly_policy must be ReadonlyPolicy or None, got {readonly_policy!r}")
        if echo_guard is not None and not isinstance(echo_guard, VfsEchoGuard):
            raise ValueError(f"VfsHub echo_guard must be VfsEchoGuard or None, got {echo_guard!r}")
        if access_policy is not None and not isinstance(access_policy, AccessPolicy):
            raise ValueError(f"VfsHub access_policy must be AccessPolicy or None, got {access_policy!r}")
        self._mount_table = mount_table
        self._readonly_policy = readonly_policy if readonly_policy is not None else ReadonlyPolicy()
        self._echo_guard = echo_guard if echo_guard is not None else VfsEchoGuard()
        self._access_policy = access_policy if access_policy is not None else AccessPolicy()

    @property
    def mount_table(self) -> UriMountTable:
        """唯讀屬性 → 純記憶體回傳建構時綁定之 `UriMountTable` 引用（無鎖/I/O）→ 保證與衍生 `ScopedVfs`/`KernelVfs` 共享同一掛載表，不拋錯。"""
        return self._mount_table

    @property
    def readonly_policy(self) -> ReadonlyPolicy:
        """唯讀屬性 → 純記憶體回傳共享 `ReadonlyPolicy` 引用（無鎖/I/O），管理唯讀保護與穿透擁有權 → 保證回傳執行緒安全之 `ReadonlyPolicy`，不拋錯。"""
        return self._readonly_policy

    @property
    def echo_guard(self) -> VfsEchoGuard:
        """唯讀屬性 → 純記憶體回傳共享 `VfsEchoGuard` 引用（無鎖/I/O），供監控端核對並抑制 VFS 自發回音 → 保證回傳合法 `VfsEchoGuard` 實例，不拋錯。"""
        return self._echo_guard

    def for_module(self, module_id: ModuleId) -> ScopedVfs:
        """接收 `module_id: ModuleId` → 驗型別後組裝 `is_kernel=False` 之 `_VfsScopeConfig`（無鎖/I/O）鑄造門面 → 回傳 `ScopedVfs`，非 `ModuleId` 拋 `ValueError`。"""
        if not isinstance(module_id, ModuleId):
            raise ValueError(f"VfsHub.for_module requires ModuleId, got {module_id!r}")
        return _mint_scoped_vfs(
            _VfsScopeConfig(
                mount_table=self._mount_table,
                readonly_policy=self._readonly_policy,
                echo_guard=self._echo_guard,
                access_policy=self._access_policy,
                module_id=module_id,
                is_kernel=False,
            )
        )

    def for_kernel(self) -> KernelVfs:
        """無額外參數 → 組裝綁定 `_KERNEL_MODULE_ID`（`core`）且 `is_kernel=True` 之 `_VfsScopeConfig`（無鎖/I/O）鑄造門面 → 回傳 `KernelVfs`，不拋錯。"""
        return _mint_kernel_vfs(
            _VfsScopeConfig(
                mount_table=self._mount_table,
                readonly_policy=self._readonly_policy,
                echo_guard=self._echo_guard,
                access_policy=self._access_policy,
                module_id=_KERNEL_MODULE_ID,
                is_kernel=True,
            )
        )
