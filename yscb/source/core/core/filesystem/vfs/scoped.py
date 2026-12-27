"""工作區 VFS 沙盒與門面層（VfsHub、AccessPolicy、ScopedVfs、KernelVfs）。
職責：負責 `@/` 綁定、跨模組讀寫隔離、控制面遮蔽、唯讀穿透與 VfsEchoGuard 登記；原子寫入與掛載解析委派 provider 與 mount。
信任等級：`resolve_caller_uri`、`import_tree_dereferencing_symlinks`、`read_json` 與寫入入口視輸入不可信；內部信賴 HostPath、ModuleId、SemanticUri 不變量。
並發與鎖順序：門面無狀態，鎖委派 UriMountTable、ReadonlyPolicy、VfsEchoGuard，僅 `authorized_write_tunnel` 於單檔寫入時局部解鎖重鎖。
跨平台不變量：拒 `..` 摺疊前 Symlink 與 Reparse Point、擋未掛載 UNC 與 `:` 串流，統一 LF 與刪除回滾。
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import ExitStack
from dataclasses import dataclass, field
import errno
import json
import os
from pathlib import Path, PureWindowsPath
import stat
from types import MappingProxyType
from typing import BinaryIO, Callable, Final, Iterator, Mapping, Optional, Sequence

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
    VfsPosixFastReadRoute,
    vfs_has_strict_submount_under,
    vfs_inspect_mount_route,
    vfs_inspect_mount_route_verified,
    vfs_inspect_posix_fast_read_route,
    vfs_iter_covering_mount_pairs_verified,
    vfs_iter_covering_mount_pairs_verified_str,
    vfs_iter_covering_mounts_verified,
    vfs_list_physical_mount_roots,
    vfs_physical_mount_root_lens,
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
from core.filesystem.vfs.readonly import ReadonlyPolicy, vfs_relocate_readonly_entry
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.primitives import (
    IS_WINDOWS,
    MAX_USER_JSON_DEPTH,
    HostPath,
    JsonObject,
    JsonValue,
    ModuleId,
    MutableJsonObject,
    SemanticUri,
    clone_strict_json_object,
    compile_posix_glob_matcher,
    is_allowed_posix_root_symlink,
    make_trusted_host_path,
    normalize_posix_root_alias,
    safe_realpath,
    validate_relative_segment,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    require_typed_frozenset,
    validate_wire_json_object,
)

_KERNEL_MODULE_ID: Final[ModuleId] = ModuleId("core")
_MAX_SUBTREE_ECHO_FILES: Final[int] = 2048

_KERNEL_ONLY_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "yscb",
        "yscb.host",
        "module",
        "module.mirror",
        "snapshot",
        "yscb.venv",
    }
)
_EXTRA_GRANTABLE_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "module.source",
        "module.build",
        "config",
    }
)
_MODULE_ISOLATED_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "config.local",
        "cache",
        "storage.local",
    }
)
_MODULE_READ_ISOLATED_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "config.local",
    }
)
_KERNEL_READ_DENIED_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "yscb",
        "yscb.venv",
        "snapshot",
        "module.mirror",
    }
)
_KERNEL_SUBTREE_READ_DENIED_SCHEMES: Final[frozenset[str]] = frozenset(
    {
        "yscb.venv",
        "snapshot",
        "module.mirror",
    }
)
_HOST_SECRET_FILENAMES: Final[frozenset[str]] = frozenset(
    {
        "yscb.config.local.json",
    }
)
_HOST_CONTROL_FILENAMES: Final[frozenset[str]] = frozenset(
    {
        "yscb.config.json",
        "yscb.config.local.json",
        "yscb.py",
        ".gitignore",
    }
)


def _freeze_extra_writable_schemes(
    raw: Mapping[ModuleId, frozenset[str]],
) -> Mapping[ModuleId, frozenset[str]]:
    """接收 `Mapping[ModuleId, frozenset[str]]` → 驗型別並禁非 `core` 持核心/隔離 scheme（無鎖/I/O）→ 回傳 `MappingProxyType`，違規拋 `ValueError`。"""
    if not isinstance(raw, Mapping):
        raise ValueError("AccessPolicy.extra_writable_schemes must be a Mapping[ModuleId, frozenset[str]].")
    frozen_map: dict[ModuleId, frozenset[str]] = {}
    for mod_id, schemes in raw.items():
        if not isinstance(mod_id, ModuleId):
            raise ValueError(f"AccessPolicy.extra_writable_schemes keys must be ModuleId, got {mod_id!r}")
        clean_set = require_typed_frozenset(schemes, str, f"AccessPolicy.extra_writable_schemes[{mod_id}]")
        for s_tok in clean_set:
            require_pure_str(s_tok, "AccessPolicy scheme", non_empty=True)
            if mod_id.value != "core" and (s_tok in _KERNEL_ONLY_SCHEMES or s_tok in _MODULE_ISOLATED_SCHEMES):
                raise ValueError(
                    f"AccessPolicy cannot grant kernel/module-isolated scheme '{s_tok}' to module '{mod_id}'."
                )
        frozen_map[mod_id] = clean_set
    return MappingProxyType(frozen_map)


def _reject_duplicate_pairs(pairs: list[tuple[str, JsonValue]]) -> MutableJsonObject:
    """接收 `json.loads` 之 `(key, val)` 串列 → 純記憶體建字典並攔截重複鍵（無鎖/I/O）→ 回傳 `MutableJsonObject`，重複鍵拋 `ValueError`。"""
    out: MutableJsonObject = {}
    for key, val in pairs:
        if key in out:
            raise ValueError(f"Duplicate JSON object key rejected: {key!r}")
        out[key] = val
    return out


def _reject_nonfinite_json_constant(token: str) -> None:
    """接收 `json.loads` 非有限數 token（`NaN`/`Infinity`）→ 純記憶體攔截（無鎖/I/O）→ 永不回傳，必拋 `ValueError` 強制有限 JSON。"""
    raise ValueError(f"Non-finite JSON constant rejected: {token}")


def _strict_parse_any_json_value(raw_text: str) -> JsonValue:
    """接收 `raw_text: str` → 驗純字串、禁重複鍵與非有限數解析 JSON 並驗深度上限（無 I/O）→ 回傳 `JsonValue`，違規拋 `ValueError`。"""
    require_pure_str(raw_text, "raw_text")
    try:
        decoded: JsonValue = json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_pairs,
            parse_constant=_reject_nonfinite_json_constant,
        )
        validate_wire_json_object({"v": decoded}, max_depth=MAX_USER_JSON_DEPTH + 1, label="JSON")
    except RecursionError as exc:
        raise ValueError("JSON nesting depth limit exceeded.") from exc
    except TypeError as exc:
        raise ValueError(str(exc)) from exc
    return decoded


@dataclass(frozen=True, slots=True)
class AccessPolicy:
    """模組可寫白名單與唯讀穿透不可變策略，無鎖共享。Post-init Invariants：`extra_writable_schemes` 凍結且非 `core` 不含核心/隔離 scheme，`readonly_tunnel_modules` 為 `frozenset[ModuleId]`，無 I/O 資源。"""

    extra_writable_schemes: Mapping[ModuleId, frozenset[str]] = field(default_factory=dict)
    readonly_tunnel_modules: frozenset[ModuleId] = frozenset()

    def __post_init__(self) -> None:
        """於 `AccessPolicy` 建構時執行 → 呼叫 `_freeze_extra_writable_schemes` 凍結白名單與穿透集合（無鎖/I/O）→ 回傳 `None`，違規拋 `ValueError`。"""
        object.__setattr__(
            self,
            "extra_writable_schemes",
            _freeze_extra_writable_schemes(self.extra_writable_schemes),
        )
        object.__setattr__(
            self,
            "readonly_tunnel_modules",
            require_typed_frozenset(
                self.readonly_tunnel_modules,
                ModuleId,
                "AccessPolicy.readonly_tunnel_modules",
            ),
        )


@dataclass(frozen=True, slots=True)
class _VfsScopeConfig:
    """封裝掛載表、唯讀策略、回音守衛、存取策略、`module_id` 與 `is_kernel` 不可變組態。Post-init Invariants：欄位唯讀無控制代碼，鎖委派共享元件。"""
    mount_table: UriMountTable
    readonly_policy: ReadonlyPolicy
    echo_guard: VfsEchoGuard
    access_policy: AccessPolicy
    module_id: ModuleId
    is_kernel: bool


def _check_single_uri_scheme_policy(
    cfg: _VfsScopeConfig,
    candidate_uri: SemanticUri,
    granted_schemes: frozenset[str],
    *,
    allow_bound_grant: bool,
    bound_scheme: str,
) -> Optional[ErrorCode]:
    """接收 `_VfsScopeConfig`、URI 與授權集 → 查掛載表（含鎖，無 I/O）驗核心 scheme、補償授權、`core` 保護與 `module_id` 隔離 → 過關回傳 `None`，越權回傳 `ACCESS_DENIED`。"""
    sch = candidate_uri.scheme
    if sch in _KERNEL_ONLY_SCHEMES:
        return ErrorCode.ACCESS_DENIED
    bound_rule = next((r for r in cfg.mount_table.list_rules() if r.scheme == bound_scheme), None)
    is_kernel_authored_bound = bound_rule is not None and (
        bound_rule.provider_module is None or bound_rule.provider_module == _KERNEL_MODULE_ID
    )
    bound_compensated = allow_bound_grant and (bound_scheme in granted_schemes) and is_kernel_authored_bound
    if sch in _EXTRA_GRANTABLE_SCHEMES and sch not in granted_schemes and not bound_compensated:
        return ErrorCode.ACCESS_DENIED
    first_seg = candidate_uri.rel_path.split("/", 1)[0] if candidate_uri.rel_path else ""
    if sch in ("config.local", "storage.local", "cache"):
        if first_seg != cfg.module_id.value:
            return ErrorCode.ACCESS_DENIED
    elif sch == "storage":
        if cfg.module_id != _KERNEL_MODULE_ID and first_seg.lower() == _KERNEL_MODULE_ID.value:
            return ErrorCode.ACCESS_DENIED
        if "storage" not in granted_schemes and not bound_compensated:
            if first_seg != cfg.module_id.value:
                return ErrorCode.ACCESS_DENIED
    elif sch == "config":
        if cfg.module_id != _KERNEL_MODULE_ID and first_seg.lower() == _KERNEL_MODULE_ID.value:
            return ErrorCode.ACCESS_DENIED
    return None


def _has_git_control_segment(rel_path: str) -> bool:
    """接收相對 POSIX `rel_path: str` → 依 `/` 切分並忽略大小寫比對 `.git` 區段（無鎖/I/O）→ 命中回傳 `True` 否則 `False`，不拋錯。"""
    if "." not in rel_path:
        return False
    low = rel_path.lower()
    if ".git" not in low:
        return False
    return any(seg == ".git" for seg in low.split("/") if seg)


def _is_host_control_rel(rel_path: str) -> bool:
    """接收 `yscb.host` 相對路徑 → 忽略大小寫驗 `.git` 或首段 `_HOST_CONTROL_FILENAMES`（無鎖/I/O）→ 命中回傳 `True` 否則 `False`。"""
    if not rel_path:
        return False
    if _has_git_control_segment(rel_path):
        return True
    return rel_path.split("/", 1)[0].lower() in _HOST_CONTROL_FILENAMES


def _is_host_control_uri(host_uri: SemanticUri) -> bool:
    """接收 `yscb.host` 之 `SemanticUri` → 委派 `_is_host_control_rel` 檢查控制面（無鎖/I/O）→ 命中回傳 `True` 否則 `False`。"""
    return _is_host_control_rel(host_uri.rel_path)


_YSCB_ROOT_RESERVED_FIRST_SEGS: Final[frozenset[str]] = frozenset(
    {
        ".modules",
        ".build",
        ".snapshots",
        ".temp",
        ".venv",
        ".mirror",
        ".cache",
        "config",
        "config.local",
        "storage",
        "storage.local",
        "yscb.config.json",
        "yscb.config.local.json",
        ".yscbignore",
    }
)


def _is_yscb_root_control_rel(rel_path: str) -> bool:
    """接收 `yscb` 相對路徑 → 忽略大小寫驗 `.git`、`source/core`、保留首段或暫存前綴（無鎖/I/O）→ 命中回傳 `True` 否則 `False`。"""
    if not rel_path:
        return False
    if _has_git_control_segment(rel_path):
        return True
    low = rel_path.lower()
    if low == "source/core" or low.startswith("source/core/"):
        return True
    first_seg = low.split("/", 1)[0]
    return first_seg in _YSCB_ROOT_RESERVED_FIRST_SEGS or first_seg.startswith((".staging_", ".tmp_"))


def _is_project_control_uri(proj_uri: SemanticUri) -> bool:
    """接收 `project` 之 `SemanticUri` → 忽略大小寫驗 `.git` 區段或根層 `.gitignore`（無鎖/I/O）→ 屬控制面回傳 `True` 否則 `False`。"""
    if not proj_uri.rel_path:
        return False
    if _has_git_control_segment(proj_uri.rel_path):
        return True
    return "/" not in proj_uri.rel_path and proj_uri.rel_path.lower() == ".gitignore"


# Why: project:// 與 yscb.host:// 或 yscb:// 共址時須豁免非控制面外層掛載，防一般專案檔遭核心掛載誤擋。
def _compute_effective_covering_schemes_pairs(
    covering: Sequence[tuple[str, str]],
    root_len_by_scheme: Mapping[str, int],
) -> tuple[frozenset[str], bool, bool]:
    """接收涵蓋 `(scheme, rel_path)` 與根長表 → `project` 共址非控制面時豁免 `yscb.host`/`yscb` 算最深 scheme（無 I/O）→ 回傳最深集與雙豁免旗標。"""
    has_project = False
    host_rel: Optional[str] = None
    yscb_rel: Optional[str] = None
    for m_sch, m_rel in covering:
        if m_sch == "project":
            has_project = True
        elif m_sch == "yscb.host":
            host_rel = m_rel
        elif m_sch == "yscb":
            yscb_rel = m_rel
    exempt_host = (
        has_project
        and host_rel is not None
        and not _is_host_control_rel(host_rel)
    )
    exempt_yscb = (
        has_project
        and yscb_rel is not None
        and root_len_by_scheme.get("yscb", -1) <= root_len_by_scheme.get("project", -1)
        and not _is_yscb_root_control_rel(yscb_rel)
    )
    max_len = -1
    deepest: list[str] = []
    for m_sch, _m_rel in covering:
        if (m_sch == "yscb.host" and exempt_host) or (m_sch == "yscb" and exempt_yscb):
            continue
        cur_len = root_len_by_scheme.get(m_sch, 0)
        if cur_len > max_len:
            max_len = cur_len
            deepest = [m_sch]
        elif cur_len == max_len:
            deepest.append(m_sch)
    if not deepest:
        max_len = -1
        for m_sch, _m_rel in covering:
            cur_len = root_len_by_scheme.get(m_sch, 0)
            if cur_len > max_len:
                max_len = cur_len
                deepest = [m_sch]
            elif cur_len == max_len:
                deepest.append(m_sch)
    return (frozenset(deepest), exempt_host, exempt_yscb)


def _compute_effective_covering_schemes(
    covering: tuple[tuple[str, SemanticUri], ...],
    root_len_by_scheme: Mapping[str, int],
) -> tuple[frozenset[str], bool, bool]:
    """接收涵蓋 `(scheme, SemanticUri)` 與根長表 → 委派 `_compute_effective_covering_schemes_pairs`（無 I/O）→ 回傳最深集與雙豁免旗標。"""
    return _compute_effective_covering_schemes_pairs(
        tuple((m_sch, m_uri.rel_path) for m_sch, m_uri in covering),
        root_len_by_scheme,
    )


def _is_foreign_read_isolated_pair(
    cfg: _VfsScopeConfig,
    scheme: str,
    rel_path: str,
) -> bool:
    """接收 `_VfsScopeConfig` 與 `(scheme, rel_path)` → 檢查是否命中 `yscb` 暫存區、`yscb.host` 機密檔或他模組/根 `config.local`（無 I/O）→ 隔離回傳 `True` 否則 `False`。"""
    if scheme == "yscb":
        if not rel_path:
            return False
        y_first = rel_path.split("/", 1)[0].casefold()
        return y_first == ".temp" or y_first.startswith((".staging_", ".tmp_"))
    if scheme == "yscb.host":
        if not rel_path:
            return False
        return rel_path.split("/", 1)[0].casefold() in _HOST_SECRET_FILENAMES
    if scheme not in _MODULE_READ_ISOLATED_SCHEMES:
        return False
    if not rel_path:
        return True
    first_seg = rel_path.split("/", 1)[0]
    return first_seg != cfg.module_id.value


def _is_foreign_read_isolated_uri(
    cfg: _VfsScopeConfig,
    candidate_uri: SemanticUri,
) -> bool:
    """接收 `_VfsScopeConfig` 與 URI → 委派 `_is_foreign_read_isolated_pair`（無 I/O）→ 隔離回傳 `True` 否則 `False`。"""
    return _is_foreign_read_isolated_pair(cfg, candidate_uri.scheme, candidate_uri.rel_path)


_YSCB_ONLY_SCHEMES: Final[frozenset[str]] = frozenset({"yscb"})


def _check_scheme_read_error_pairs(
    cfg: _VfsScopeConfig,
    covering_pairs: tuple[tuple[str, str], ...],
) -> Optional[ErrorCode]:
    """接收 `_VfsScopeConfig` 與覆蓋掛載對 -> 執行兩層讀黑名單判定 -> 允許回 None，越權回 ACCESS_DENIED。"""
    if covering_pairs:
        for m_scheme, m_rel in covering_pairs:
            if _is_foreign_read_isolated_pair(cfg, m_scheme, m_rel):
                return ErrorCode.ACCESS_DENIED
        root_len_by_scheme = vfs_physical_mount_root_lens(cfg.mount_table)
        deepest_schs, _exempt_host, _exempt_yscb = _compute_effective_covering_schemes_pairs(
            covering_pairs,
            root_len_by_scheme,
        )
        if (deepest_schs & _KERNEL_SUBTREE_READ_DENIED_SCHEMES) or (
            deepest_schs == _YSCB_ONLY_SCHEMES
        ):
            return ErrorCode.ACCESS_DENIED
    return None


def _check_scheme_read_error(
    cfg: _VfsScopeConfig,
    bound: SemanticUri,
    route: VfsMountRouteInfo,
) -> Optional[ErrorCode]:
    """接收 `_VfsScopeConfig`、URI 與路由 → 核心放行，模組以兩層判定檢查直接入口與涵蓋掛載之讀黑名單（含鎖，無 I/O）→ 允許回傳 `None`，越權回傳 `ACCESS_DENIED`。"""
    if cfg.is_kernel:
        return None
    if bound.scheme in _KERNEL_READ_DENIED_SCHEMES or _is_foreign_read_isolated_pair(cfg, bound.scheme, bound.rel_path):
        return ErrorCode.ACCESS_DENIED
    term_uri = route.terminal_uri
    if term_uri is not bound and (
        term_uri.scheme in _KERNEL_READ_DENIED_SCHEMES
        or _is_foreign_read_isolated_pair(cfg, term_uri.scheme, term_uri.rel_path)
    ):
        return ErrorCode.ACCESS_DENIED
    if route.unmasked_host_path is not None:
        covering_pairs: tuple[tuple[str, str], ...] = (
            vfs_iter_covering_mount_pairs_verified(cfg.mount_table, route.unmasked_host_path)
            if isinstance(route.terminal_provider, PhysicalDirectoryProvider)
            else tuple((m_s, m_u.rel_path) for m_s, m_u in cfg.mount_table.iter_covering_mounts(route.unmasked_host_path))
        )
        return _check_scheme_read_error_pairs(cfg, covering_pairs)
    return None


def _assert_scheme_read_allowed_posix_fast(
    cfg: _VfsScopeConfig,
    bound: SemanticUri,
    route: VfsPosixFastReadRoute,
) -> None:
    """接收 POSIX 唯讀快路徑路由 -> 免建 HostPath 驗完整兩層讀取隔離 -> 遭拒拋 ACCESS_DENIED。"""
    if cfg.is_kernel:
        return
    term_uri = route.terminal_uri
    if (
        bound.scheme in _KERNEL_READ_DENIED_SCHEMES
        or _is_foreign_read_isolated_pair(cfg, bound.scheme, bound.rel_path)
        or (
            term_uri is not bound
            and (
                term_uri.scheme in _KERNEL_READ_DENIED_SCHEMES
                or _is_foreign_read_isolated_pair(cfg, term_uri.scheme, term_uri.rel_path)
            )
        )
    ):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Module '{cfg.module_id}' is not permitted to read '{bound}'.",
        )
    covering_pairs = vfs_iter_covering_mount_pairs_verified_str(
        cfg.mount_table, route.raw_path.rstrip("/")
    )
    err_code = _check_scheme_read_error_pairs(cfg, covering_pairs)
    if err_code is not None:
        raise YscbError(
            err_code,
            f"Module '{cfg.module_id}' is not permitted to read '{bound}'.",
        )


def _assert_scheme_read_allowed(
    cfg: _VfsScopeConfig,
    bound: SemanticUri,
    route: VfsMountRouteInfo,
) -> None:
    """接收 `_VfsScopeConfig`、URI 與路由 → 呼叫 `_check_scheme_read_error` 驗讀取隔離（無 I/O）→ 通過回傳 `None`，遭拒拋 `YscbError(ACCESS_DENIED)`。"""
    err_code = _check_scheme_read_error(cfg, bound, route)
    if err_code is not None:
        raise YscbError(
            err_code,
            f"Module '{cfg.module_id}' is not permitted to read '{bound}'.",
        )


def _is_uniform_readable_physical_subtree(
    cfg: _VfsScopeConfig,
    route: VfsMountRouteInfo,
) -> bool:
    """接收已通過讀取授權之目錄路由 → 驗證無嚴格子掛載且覆蓋掛載於全子樹皆維持可讀（零 I/O）→ 可免逐項過濾回傳 `True`。"""
    dir_hp = route.unmasked_host_path
    if dir_hp is None or not isinstance(route.terminal_provider, PhysicalDirectoryProvider):
        return False
    if vfs_has_strict_submount_under(cfg.mount_table, dir_hp):
        return False
    covering_pairs = vfs_iter_covering_mount_pairs_verified(cfg.mount_table, dir_hp)
    if not covering_pairs:
        return True
    has_yscb = False
    for m_scheme, m_rel in covering_pairs:
        if m_scheme in _KERNEL_SUBTREE_READ_DENIED_SCHEMES:
            return False
        if m_scheme in ("yscb", "yscb.host") and not m_rel:
            return False
        if m_scheme == "yscb":
            has_yscb = True
    if not has_yscb:
        return True
    root_len_by_scheme = vfs_physical_mount_root_lens(cfg.mount_table)
    yscb_len = root_len_by_scheme.get("yscb", 0)
    return any(
        m_scheme not in ("yscb", "yscb.host") and root_len_by_scheme.get(m_scheme, 0) >= yscb_len
        for m_scheme, _ in covering_pairs
    )


def _filter_readable_entries(
    cfg: _VfsScopeConfig,
    raw_entries: Iterator[SemanticUri],
) -> Iterator[SemanticUri]:
    """接收 `_VfsScopeConfig` 與 `Iterator[SemanticUri]` → 惰性查路由過濾讀取隔離違規項（取掛載表鎖）→ `yield` 可讀 `SemanticUri`，異常拋 `YscbError`。"""
    for entry_uri in raw_entries:
        entry_route = vfs_inspect_mount_route(cfg.mount_table, entry_uri)
        if _check_scheme_read_error(cfg, entry_uri, entry_route) is None:
            yield entry_uri


def _check_scheme_write_error(
    cfg: _VfsScopeConfig,
    bound: SemanticUri,
    route: VfsMountRouteInfo,
) -> Optional[ErrorCode]:
    """接收 `_VfsScopeConfig`、URI 與路由 → 查掛載表與 provider 驗寫入權與控制面遮蔽 → 可寫回傳 `None`，違規回傳 `ACCESS_DENIED` 或 `READONLY_VIOLATION`。"""
    if cfg.is_kernel:
        if route.unmasked_host_path is not None:
            return None
        if (
            VfsCapabilities.WRITABLE in route.provider.base_capabilities
            or VfsCapabilities.WRITABLE in route.terminal_provider.base_capabilities
        ):
            return None
        return ErrorCode.READONLY_VIOLATION

    granted_schemes = cfg.access_policy.extra_writable_schemes.get(cfg.module_id, frozenset())
    for candidate_uri in (bound, route.terminal_uri):
        err = _check_single_uri_scheme_policy(
            cfg,
            candidate_uri,
            granted_schemes,
            allow_bound_grant=True,
            bound_scheme=bound.scheme,
        )
        if err is not None:
            return err

    if route.unmasked_host_path is not None:
        covering = (
            vfs_iter_covering_mounts_verified(cfg.mount_table, route.unmasked_host_path)
            if isinstance(route.terminal_provider, PhysicalDirectoryProvider)
            else cfg.mount_table.iter_covering_mounts(route.unmasked_host_path)
        )
        if covering:
            root_len_by_scheme = vfs_physical_mount_root_lens(cfg.mount_table)
            co_deepest_schemes, exempt_host, exempt_yscb = _compute_effective_covering_schemes(
                covering, root_len_by_scheme
            )
            for m_scheme, m_uri in covering:
                if _is_covering_mount_control_blocked(
                    m_scheme,
                    m_uri,
                    covering,
                    co_deepest_schemes,
                    exempt_host=exempt_host,
                    exempt_yscb=exempt_yscb,
                    root_len_by_scheme=root_len_by_scheme,
                ):
                    return ErrorCode.ACCESS_DENIED
                if m_scheme in ("yscb.host", "yscb"):
                    continue
                allow_grant = m_scheme in (bound.scheme, route.terminal_uri.scheme)
                cov_err = _check_single_uri_scheme_policy(
                    cfg,
                    m_uri,
                    granted_schemes,
                    allow_bound_grant=allow_grant,
                    bound_scheme=bound.scheme,
                )
                if cov_err is not None:
                    return cov_err
                m_caps = cfg.mount_table.get_provider(m_scheme).get_capabilities(m_uri)
                if VfsCapabilities.WRITABLE not in m_caps:
                    return ErrorCode.READONLY_VIOLATION

    if VfsCapabilities.WRITABLE not in route.provider.get_capabilities(bound):
        return ErrorCode.READONLY_VIOLATION
    return None


def _is_covering_mount_control_blocked(
    m_scheme: str,
    m_uri: SemanticUri,
    covering: tuple[tuple[str, SemanticUri], ...],
    co_deepest_schemes: frozenset[str],
    *,
    exempt_host: bool,
    exempt_yscb: bool,
    root_len_by_scheme: dict[str, int],
) -> bool:
    """接收單一涵蓋掛載 `(m_scheme, m_uri)` 與共深豁免上下文（零 I/O）→ 統一判定是否命中 `project`/`yscb.host`/`yscb` 控制面遮蔽 → 受阻擋回傳 `True`。"""
    if m_scheme == "project":
        return _is_project_control_uri(m_uri)
    if m_scheme == "yscb.host":
        return _is_host_control_uri(m_uri) or ((not exempt_host) and (m_scheme in co_deepest_schemes))
    if m_scheme == "yscb":
        if _has_git_control_segment(m_uri.rel_path):
            return True
        if _is_yscb_root_control_rel(m_uri.rel_path) and ("project" in co_deepest_schemes):
            max_other_len = max(
                (root_len_by_scheme.get(s, 0) for s, _ in covering if s not in ("project", "yscb.host")),
                default=0,
            )
            if root_len_by_scheme.get("yscb", 0) >= max_other_len:
                return True
        return (not exempt_yscb) and (m_scheme in co_deepest_schemes)
    return False


def _is_covering_control_host_path(
    cfg: _VfsScopeConfig,
    target_hp: HostPath,
    root_len_by_scheme: dict[str, int],
) -> bool:
    """接收 `_VfsScopeConfig`、`HostPath` 與根長表 → 查涵蓋掛載（含鎖，無 I/O）並委派 `_is_covering_mount_control_blocked` → 非核心命中回傳 `True` 否則 `False`。"""
    if cfg.is_kernel:
        return False
    covering = cfg.mount_table.iter_covering_mounts(target_hp)
    if not covering:
        return False
    co_deepest_schemes, exempt_host, exempt_yscb = _compute_effective_covering_schemes(
        covering, root_len_by_scheme
    )
    return any(
        _is_covering_mount_control_blocked(
            m_scheme,
            m_uri,
            covering,
            co_deepest_schemes,
            exempt_host=exempt_host,
            exempt_yscb=exempt_yscb,
            root_len_by_scheme=root_len_by_scheme,
        )
        for m_scheme, m_uri in covering
    )


def _assert_no_covering_control_in_subtree(
    cfg: _VfsScopeConfig,
    root_hp: HostPath,
    bound_label: SemanticUri,
    op_label: str,
) -> None:
    """接收 `_VfsScopeConfig`、`HostPath` 與標籤 → 非核心時 `os.walk(followlinks=False)` 擋 `.git` 與控制面子項 → 安全回傳 `None`，命中拋 `YscbError`。"""
    if cfg.is_kernel or not os.path.isdir(str(root_hp)):
        return
    root_len_by_scheme = {
        m_sch: len(m_root.comparison_key.rstrip("/\\"))
        for m_sch, m_root in vfs_list_physical_mount_roots(cfg.mount_table)
    }
    cov_schemes = {m_sch for m_sch, _ in cfg.mount_table.iter_covering_mounts(root_hp)}
    checks_git = bool(cov_schemes & {"project", "yscb.host", "yscb"})
    for cur_dir, sub_dirs, sub_files in os.walk(str(root_hp), followlinks=False):
        for entry_nm in (*sub_dirs, *sub_files):
            if checks_git and entry_nm.lower() == ".git":
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{cfg.module_id}' cannot {op_label} '.git' control metadata under '{bound_label}'.",
                )
            sub_raw = os.path.join(cur_dir, entry_nm)
            try:
                sub_hp = HostPath(sub_raw)
            except ValueError:
                continue
            if _is_covering_control_host_path(cfg, sub_hp, root_len_by_scheme):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{cfg.module_id}' cannot {op_label} protected control path '{entry_nm}' under '{bound_label}'.",
                )


def _assert_no_protected_submount_descendant(
    cfg: _VfsScopeConfig,
    target_hp: HostPath,
    op_label: str,
    *,
    forbid_any_mount_root: bool = True,
) -> None:
    """接收 `_VfsScopeConfig`、`HostPath` 與禁令旗標 → 比對實體掛載根前綴防父目錄操作波及子掛載 → 安全回傳 `None`，違規拋 `YscbError(ACCESS_DENIED)`。"""
    if cfg.is_kernel:
        return
    t_key = target_hp.comparison_key.rstrip("/\\")
    t_prefix = f"{t_key}{os.sep}"
    for m_scheme, m_root_hp in vfs_list_physical_mount_roots(cfg.mount_table):
        m_key = m_root_hp.comparison_key.rstrip("/\\")
        if m_key == t_key or m_key.startswith(t_prefix):
            if forbid_any_mount_root:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{cfg.module_id}' cannot {op_label} '{target_hp}' spanning mount root '{m_scheme}://'.",
                )
            m_root_uri = SemanticUri(m_scheme, "")
            m_route = vfs_inspect_mount_route(cfg.mount_table, m_root_uri)
            if _check_scheme_write_error(cfg, m_root_uri, m_route) is not None:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{cfg.module_id}' cannot {op_label} '{target_hp}' spanning protected mount '{m_scheme}://'.",
                )


def _has_tunnel_privilege(
    cfg: _VfsScopeConfig,
    *,
    force_tunnel: bool,
    owner_tunnel: bool = False,
    backing_hp: Optional[HostPath] = None,
) -> bool:
    """接收 `_VfsScopeConfig`、穿透旗標與選填 `HostPath` → 驗核心身分、穿透白名單或 `can_owner_tunnel`（含鎖，無 I/O）→ 具權回傳 `True` 否則 `False`。"""
    if force_tunnel or cfg.is_kernel or (cfg.module_id in cfg.access_policy.readonly_tunnel_modules):
        return True
    if owner_tunnel and backing_hp is not None:
        return cfg.readonly_policy.can_owner_tunnel(backing_hp, cfg.module_id.value)
    return False


def _is_raw_entry_os_readonly(raw_path: str) -> bool:
    """接收原始實體路徑字串 → 以 `os.lstat` 檢查 OS 唯讀位元 → 唯讀回傳 `True`，否則或失敗回傳 `False`。"""
    try:
        st_raw = os.lstat(raw_path)
    except OSError:
        return False
    return (
        bool(st_raw.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY) or ((st_raw.st_mode & stat.S_IWRITE) == 0)
        if IS_WINDOWS
        else ((st_raw.st_mode & stat.S_IWUSR) == 0)
    )


def _assert_subtree_not_readonly_protected(
    readonly_policy: ReadonlyPolicy,
    dir_hp: HostPath,
    *,
    owner_for_tunnel: Optional[str] = None,
) -> None:
    """接收 `ReadonlyPolicy`、`HostPath` 與選填擁有者 → 走訪非 Symlink 子樹做 `lstat` 與唯讀檢查（允擁有者穿透）→ 安全回傳 `None`，違規拋 `YscbError`。"""
    raw_dir = str(dir_hp)
    if not os.path.isdir(raw_dir):
        return
    for cur_dir, entries in walk_nonsymlink_dir_tree(raw_dir, ignored_dir_prefixes=()):
        for ent in entries:
            if ent.is_symlink():
                continue
            raw_child = os.path.join(cur_dir, ent.name)
            try:
                is_subdir = ent.is_dir(follow_symlinks=False)
            except OSError:
                is_subdir = False
            try:
                child_hp = HostPath(raw_child)
            except ValueError:
                if _is_raw_entry_os_readonly(raw_child):
                    kind = "directory" if is_subdir else "file"
                    raise YscbError(
                        ErrorCode.READONLY_VIOLATION,
                        f"Cannot delete directory '{dir_hp}' containing readonly-protected {kind} {raw_child!r}.",
                    ) from None
                continue
            if is_subdir:
                continue
            if readonly_policy.is_protected(child_hp) or readonly_policy.is_os_readonly(child_hp):
                if owner_for_tunnel is not None and readonly_policy.can_owner_tunnel(child_hp, owner_for_tunnel):
                    continue
                raise YscbError(
                    ErrorCode.READONLY_VIOLATION,
                    f"Cannot delete directory '{dir_hp}' containing readonly-protected file '{child_hp}'.",
                )


def _collect_subtree_regular_files(dir_hp: HostPath, *, limit: int) -> list[tuple[HostPath, str]]:
    """接收目錄 `HostPath` 與 `limit` → 拒 Symlink 根後走訪子樹略過暫存檔收集一般檔（`scandir`/`lstat`）→ 回傳至多 `limit` 筆 `(HostPath, rel_sub)`。"""
    raw_dir = str(dir_hp)
    if not os.path.isdir(raw_dir) or has_symlink_raw_path(raw_dir):
        return []
    out: list[tuple[HostPath, str]] = []
    for cur_dir, entries in walk_nonsymlink_dir_tree(raw_dir, ignored_dir_prefixes=(".tmp_", ".staging_")):
        for ent in entries:
            if len(out) >= limit:
                return out
            if is_atomic_staging_filename(ent.name) or ent.is_symlink() or ent.is_dir(follow_symlinks=False):
                continue
            try:
                f_st = ent.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISREG(f_st.st_mode):
                continue
            child_raw = os.path.join(cur_dir, ent.name)
            try:
                rel_sub = os.path.relpath(child_raw, raw_dir)
                out.append((HostPath(child_raw), rel_sub))
            except ValueError:
                continue
    return out


def _compile_posix_glob_pattern(pattern: str) -> Callable[[str], bool]:
    """接收相對 POSIX `pattern: str` → 拒 `/` 前綴、`\\`、控制字元與 `.`/`..` 後編譯比對器（無 I/O）→ 回傳 `Callable[[str], bool]`，違規拋 `ValueError`。"""
    require_pure_str(pattern, "pattern", non_empty=True)
    if (
        pattern.startswith("/")
        or "\\" in pattern
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in pattern)
    ):
        raise ValueError(f"Invalid VFS glob pattern: {pattern!r}")
    raw_segs = pattern.split("/")
    if any(seg in ("", ".", "..") for seg in raw_segs):
        raise ValueError(f"VFS glob pattern must contain clean relative POSIX segments: {pattern!r}")
    return compile_posix_glob_matcher(
        pattern,
        allow_dir_prefix=False,
        preserve_leading_slash=False,
        require_trailing_descendant=(raw_segs[-1] == "**"),
    )


# Why: normpath 會先消去 `symlink/..` 致漏檢；須於摺疊前逐段驗 lstat/reparse（僅豁免 POSIX 根別名）。
def _assert_no_uncollapsed_raw_symlink(raw_joined: str, raw_label: str) -> None:
    """接收未摺疊路徑 `raw_joined` → 逐段執行 `is_symlink_or_reparse`（豁免 POSIX 根別名）防 `symlink/..` 逃逸 → 安全回傳 `None`，命中拋 `YscbError`。"""
    cand = Path(normalize_posix_root_alias(raw_joined))
    acc: Optional[Path] = None
    for part in cand.parts:
        if part == "..":
            if acc is not None and not is_allowed_posix_root_symlink(acc) and (
                is_symlink_or_reparse(str(acc)) or has_symlink_raw_path(str(acc))
            ):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink traversal in path: '{raw_label}'.")
            acc = acc.parent if acc is not None else Path("..")
            continue
        acc = Path(part) if acc is None else (acc / part)
        if is_symlink_or_reparse(str(acc)) and not is_allowed_posix_root_symlink(acc):
            raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink path: '{raw_label}'.")


def _select_deepest_allowed_mounts(
    cfg: _VfsScopeConfig,
    target_hp: HostPath,
    raw_label: str,
    *,
    caller_verified_no_symlink: bool = False,
) -> tuple[tuple[str, SemanticUri], ...]:
    """接收 `_VfsScopeConfig`、`HostPath` 與標籤 → 查涵蓋掛載（含鎖），核心排共址 `yscb.host`、模組擋讀取隔離與四純內核掛載 → 回傳最深 `(scheme, SemanticUri)`，越權拋 `YscbError`。"""
    covering = (
        vfs_iter_covering_mounts_verified(cfg.mount_table, target_hp)
        if caller_verified_no_symlink
        else cfg.mount_table.iter_covering_mounts(target_hp)
    )
    if not covering:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Path '{raw_label}' is outside all mounted workspace VFS roots.",
        )
    root_len_by_scheme = vfs_physical_mount_root_lens(cfg.mount_table)
    if cfg.is_kernel:
        max_root_len = max((root_len_by_scheme.get(m_sch, 0) for m_sch, _ in covering), default=0)
        deepest_k = tuple((m_sch, m_uri) for m_sch, m_uri in covering if root_len_by_scheme.get(m_sch, 0) == max_root_len)
        deepest_k_schs = frozenset(m_sch for m_sch, _ in deepest_k)
        has_coloc_k = ("project" in deepest_k_schs) and ("yscb.host" in deepest_k_schs)
        return tuple((m_sch, m_uri) for m_sch, m_uri in deepest_k if not (m_sch == "yscb.host" and has_coloc_k))

    for _m_sch, m_uri in covering:
        if _is_foreign_read_isolated_uri(cfg, m_uri):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Module '{cfg.module_id}' cannot resolve protected path '{raw_label}'.",
            )
    deepest_schemes, exempt_host, exempt_yscb = _compute_effective_covering_schemes(covering, root_len_by_scheme)
    if (deepest_schemes & _KERNEL_SUBTREE_READ_DENIED_SCHEMES) or (
        deepest_schemes == frozenset({"yscb"})
    ):
        blocked_sch = sorted(deepest_schemes & _KERNEL_READ_DENIED_SCHEMES)[0]
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Module '{cfg.module_id}' cannot resolve path '{raw_label}' inside protected mount '{blocked_sch}://'.",
        )
    eff_candidates = tuple(
        (m_sch, m_uri)
        for m_sch, m_uri in covering
        if not (m_sch == "yscb.host" and exempt_host)
        and not (m_sch == "yscb" and exempt_yscb)
        and m_sch in deepest_schemes
        and m_sch not in _KERNEL_READ_DENIED_SCHEMES
    )
    return eff_candidates


def _validate_move_walk_child(
    cfg: _VfsScopeConfig,
    *,
    cur_root: str,
    dst_hp: HostPath,
    rel_prefix: str,
    child_name: str,
    kind_label: str,
    bound_src: SemanticUri,
    bound_dst: SemanticUri,
    move_root_lens: tuple[int, ...],
) -> tuple[HostPath, HostPath]:
    """驗證目錄搬移子項之來源與目的控制路徑安全並回傳 (cand_src, cand_dst)；違規拋 YscbError。"""
    rel_sub = f"{rel_prefix}{child_name}"
    try:
        cand_src = HostPath(os.path.join(cur_root, child_name))
    except ValueError as exc:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Invalid source {kind_label} segment '{child_name}' during move from '{bound_src}': {exc}",
        ) from exc
    if _is_covering_control_host_path(cfg, cand_src, move_root_lens):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Module '{cfg.module_id}' cannot move protected control path '{child_name}' under '{bound_src}'.",
        )
    try:
        cand_dst = HostPath(os.path.join(str(dst_hp), *rel_sub.split("/")))
    except ValueError as exc:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Invalid {kind_label} segment '{rel_sub}' during move to '{bound_dst}': {exc}",
        ) from exc
    if _is_covering_control_host_path(cfg, cand_dst, move_root_lens):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Module '{cfg.module_id}' cannot move {kind_label} '{rel_sub}' onto protected control path under '{bound_dst}'.",
        )
    return (cand_src, cand_dst)


def _finalize_move_relocation(
    cfg: _VfsScopeConfig,
    *,
    is_dir: bool,
    src_hp: Optional[HostPath],
    dst_hp: Optional[HostPath],
    single_src_prot: bool,
    single_src_ro: bool,
    relocated_ro_children: Sequence[tuple[HostPath, HostPath, bool, bool, bool]],
) -> None:
    """搬移成功後同步套用單檔與目錄子項之 ReadonlyPolicy 保護狀態遷移；無回傳。"""
    if not is_dir and src_hp is not None and dst_hp is not None:
        vfs_relocate_readonly_entry(
            cfg.readonly_policy,
            src_hp,
            dst_hp,
            src_protected=single_src_prot,
            dst_protected=cfg.readonly_policy.is_protected(dst_hp),
            was_src_os_ro=single_src_ro,
        )
    for s_ch, d_ch, s_pr, d_pr, s_ro in relocated_ro_children:
        vfs_relocate_readonly_entry(
            cfg.readonly_policy,
            s_ch,
            d_ch,
            src_protected=s_pr,
            dst_protected=d_pr,
            was_src_os_ro=s_ro,
        )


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
        if backing_hp is not None and not _has_tunnel_privilege(cfg, force_tunnel=False):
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
        _assert_scheme_read_allowed(cfg, bound, route)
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
                _assert_scheme_read_allowed_posix_fast(cfg, bound, fast_route)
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
        _assert_scheme_read_allowed(cfg, bound, route)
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
                _assert_scheme_read_allowed_posix_fast(cfg, bound, fast_route)
                return vfs_read_bytes_posix_fast_path(
                    fast_route.provider,
                    fast_route.terminal_provider,
                    fast_route.terminal_uri,
                    fast_route.raw_path,
                )
        route = vfs_inspect_mount_route(cfg.mount_table, bound)
        _assert_scheme_read_allowed(cfg, bound, route)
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
        return _strict_parse_any_json_value(raw_bytes.decode("utf-8"))

    def open_read(self, uri: SemanticUri | str) -> BinaryIO:
        """接收檔案 `SemanticUri | str` → 驗讀取隔離後經 `provider.open_read` 開啟唯讀串流 → 回傳呼叫端負責關閉之 `BinaryIO`，異常拋 OS 例外或 `YscbError`。"""
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        route = vfs_inspect_mount_route(cfg.mount_table, bound)
        _assert_scheme_read_allowed(cfg, bound, route)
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
                if not _has_tunnel_privilege(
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
        """接收非根 URI、`bytes`、穿透旗標與可選 `executable`/`owner_only` → 驗權後按需進 `authorized_write_tunnel` 解鎖、原子替換並記 `VfsEchoGuard` → 回傳 `None`，違規拋 `ValueError`/`YscbError`。"""
        if not isinstance(data, bytes):
            raise ValueError(f"write_bytes requires plain bytes, got {type(data).__name__}")
        if executable is not None:
            require_pure_bool(executable, "executable")
        require_pure_bool(owner_only, "owner_only")
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        route, needs_tunnel = self._prepare_mutation(
            bound,
            force_tunnel=force_tunnel,
            owner_tunnel=owner_tunnel,
        )
        if not bound.rel_path:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Operation requires a non-root file URI: '{bound}'.")
        provider = route.provider
        backing_hp = route.unmasked_host_path

        def _on_before_replace(mtime_ns: int, size: int, ino: int) -> None:
            if backing_hp is not None:
                cfg.echo_guard.record_write(backing_hp, mtime_ns, size, ino)

        def _perform_write() -> None:
            if cfg.is_kernel:
                vfs_kernel_write_bytes_atomic(
                    route.terminal_provider,
                    route.terminal_uri,
                    data,
                    before_replace=_on_before_replace,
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
                    before_replace=_on_before_replace,
                    executable=executable,
                    owner_only=owner_only,
                )
            else:
                provider.write_bytes_atomic(bound, data, before_replace=_on_before_replace)

        if needs_tunnel and backing_hp is not None:
            with cfg.readonly_policy.authorized_write_tunnel(backing_hp):
                _perform_write()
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
        else:
            _perform_write()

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
        """接收非根 URI、`chunks: Iterable[bytes]` 與可選 `executable`/`owner_only` → 驗權後串流寫入暫存檔並原子替換、記 `VfsEchoGuard` → 回傳總寫入位元組數。"""
        if executable is not None:
            require_pure_bool(executable, "executable")
        require_pure_bool(owner_only, "owner_only")
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        route, needs_tunnel = self._prepare_mutation(
            bound,
            force_tunnel=force_tunnel,
            owner_tunnel=owner_tunnel,
        )
        if not bound.rel_path:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Operation requires a non-root file URI: '{bound}'.")
        provider = route.provider
        backing_hp = route.unmasked_host_path

        def _on_before_replace(mtime_ns: int, size: int, ino: int) -> None:
            if backing_hp is not None:
                cfg.echo_guard.record_write(backing_hp, mtime_ns, size, ino)

        def _perform_stream() -> int:
            if cfg.is_kernel:
                return vfs_kernel_write_stream_atomic(
                    route.terminal_provider,
                    route.terminal_uri,
                    chunks,
                    before_replace=_on_before_replace,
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
                    before_replace=_on_before_replace,
                    executable=executable,
                    owner_only=owner_only,
                )
            return provider.write_stream_atomic(bound, chunks, before_replace=_on_before_replace)

        if needs_tunnel and backing_hp is not None:
            with cfg.readonly_policy.authorized_write_tunnel(backing_hp):
                written = _perform_stream()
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
            return written
        return _perform_stream()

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
        has_global_tunnel = _has_tunnel_privilege(cfg, force_tunnel=False)
        if backing_hp is not None:
            _assert_no_protected_submount_descendant(cfg, backing_hp, "delete")
        if backing_hp is not None and recursive:
            _assert_no_covering_control_in_subtree(cfg, backing_hp, bound, "recursively delete")
            if not has_global_tunnel:
                _assert_subtree_not_readonly_protected(
                    cfg.readonly_policy,
                    backing_hp,
                    owner_for_tunnel=(cfg.module_id.value if owner_tunnel else None),
                )
        subtree_files: list[tuple[HostPath, str]] = (
            _collect_subtree_regular_files(backing_hp, limit=_MAX_SUBTREE_ECHO_FILES)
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
                elif backing_hp is not None and recursive and (owner_tunnel or has_global_tunnel) and os.path.isdir(str(backing_hp)):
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
                if cfg.is_kernel:
                    deleted = vfs_kernel_delete(route.terminal_provider, route.terminal_uri, recursive=recursive)
                else:
                    deleted = provider.delete(bound, recursive=recursive)
        # Why: 遞迴穿透刪除失敗時須確認非 Symlink 後逆序還原檔案與目錄唯讀位元，防殘留半解鎖子樹。
        except BaseException as exc:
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
        if src_hp is not None:
            _assert_no_protected_submount_descendant(cfg, src_hp, "move")
            if not _has_tunnel_privilege(cfg, force_tunnel=False):
                _assert_subtree_not_readonly_protected(cfg.readonly_policy, src_hp)
        has_move_tunnel = _has_tunnel_privilege(cfg, force_tunnel=False)
        if dst_hp is not None:
            _assert_no_protected_submount_descendant(cfg, dst_hp, "overwrite via move")
            if not has_move_tunnel and os.path.lexists(str(dst_hp)):
                _assert_subtree_not_readonly_protected(cfg.readonly_policy, dst_hp)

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

        relocated_ro_children: list[tuple[HostPath, HostPath, bool, bool, bool]] = []
        moved_children: list[tuple[HostPath, str]] = []
        echo_limit = _MAX_SUBTREE_ECHO_FILES // 2
        single_src_ro = (
            (not src_st.is_dir)
            and src_hp is not None
            and dst_hp is not None
            and cfg.readonly_policy.is_os_readonly(src_hp)
        )
        single_src_prot = (
            (not src_st.is_dir)
            and src_hp is not None
            and cfg.readonly_policy.is_protected(src_hp)
        )
        if src_st.is_dir and src_hp is not None and dst_hp is not None:
            if os.path.isdir(str(dst_hp)):
                _assert_no_covering_control_in_subtree(cfg, dst_hp, bound_dst, "overwrite via move")
            move_root_lens = {
                m_sch: len(m_root.comparison_key.rstrip("/\\"))
                for m_sch, m_root in vfs_list_physical_mount_roots(cfg.mount_table)
            }
            src_cov_schemes = {
                m_sch for m_sch, _ in cfg.mount_table.iter_covering_mounts(src_hp)
            } | {bound_src.scheme, src_route.terminal_uri.scheme}
            dst_cov_schemes = {
                m_sch for m_sch, _ in cfg.mount_table.iter_covering_mounts(dst_hp)
            } | {bound_dst.scheme, dst_route.terminal_uri.scheme}
            checks_git_ctrl = (not cfg.is_kernel) and bool((src_cov_schemes | dst_cov_schemes) & {"project", "yscb.host", "yscb"})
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
                    _validate_move_walk_child(
                        cfg,
                        cur_root=cur_root,
                        dst_hp=dst_hp,
                        rel_prefix=rel_prefix,
                        child_name=dn,
                        kind_label="directory",
                        bound_src=bound_src,
                        bound_dst=bound_dst,
                        move_root_lens=move_root_lens,
                    )
                for fn in filenames:
                    rel_sub = f"{rel_prefix}{fn}"
                    cand_src_child, cand_dst_child = _validate_move_walk_child(
                        cfg,
                        cur_root=cur_root,
                        dst_hp=dst_hp,
                        rel_prefix=rel_prefix,
                        child_name=fn,
                        kind_label="file",
                        bound_src=bound_src,
                        bound_dst=bound_dst,
                        move_root_lens=move_root_lens,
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
                            (cand_src_child, cand_dst_child, src_child_prot, dst_child_prot, src_child_ro)
                        )
                    if (
                        len(moved_children) < echo_limit
                        and not is_atomic_staging_filename(fn)
                        and not any(seg.startswith((".tmp_", ".staging_")) for seg in rel_sub.split("/")[:-1])
                    ):
                        moved_children.append((cand_src_child, os.path.normpath(rel_sub)))
        elif src_st.is_dir and src_hp is not None:
            moved_children = _collect_subtree_regular_files(src_hp, limit=echo_limit)

        if term_src.scheme == term_dst.scheme:
            s_rel = term_src.rel_path
            d_rel = term_dst.rel_path
            if (not s_rel) or (not d_rel) or d_rel.startswith(f"{s_rel}/") or s_rel.startswith(f"{d_rel}/"):
                raise ValueError(f"Cannot move overlapping ancestor/descendant URIs: '{bound_src}' -> '{bound_dst}'")
            term_prov = src_route.terminal_provider
            if cfg.is_kernel or VfsCapabilities.WRITABLE in term_prov.base_capabilities:
                try:
                    with ExitStack() as stack:
                        if src_tunnel and src_hp is not None and os.path.isfile(str(src_hp)):
                            stack.enter_context(cfg.readonly_policy.authorized_write_tunnel(src_hp))
                        if dst_tunnel and dst_hp is not None:
                            stack.enter_context(cfg.readonly_policy.authorized_write_tunnel(dst_hp))
                        if cfg.is_kernel:
                            vfs_kernel_move(term_prov, term_src, term_dst)
                        else:
                            term_prov.move(term_src, term_dst)
                    _finalize_move_relocation(
                        cfg,
                        is_dir=src_st.is_dir,
                        src_hp=src_hp,
                        dst_hp=dst_hp,
                        single_src_prot=single_src_prot,
                        single_src_ro=single_src_ro,
                        relocated_ro_children=relocated_ro_children,
                    )
                    self._record_move_echo(src_hp, dst_hp, moved_children)
                    return
                except OSError as exc:
                    if exc.errno != errno.EXDEV:
                        raise

        # Why: 跨 Scheme 移入 config.local:// 必須經由 _cross_provider_move 原子重寫以強制套用 0o700/0o600 與 Win32 擁有者專屬 DACL，禁止直接 os.replace 帶入外部寬鬆權限。
        if src_hp is not None and dst_hp is not None and term_dst.scheme != "config.local":
            raw_src = str(src_hp)
            raw_dst = str(dst_hp)
            if has_symlink_raw_path(raw_src) or has_symlink_raw_path(raw_dst):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Refusing move traversing symlink: '{bound_src}' -> '{bound_dst}'",
                )
            os.makedirs(str(dst_hp.path.parent), exist_ok=True)
            if has_symlink_raw_path(raw_dst):
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Refusing move destination traversing symlink: {raw_dst}")
            try:
                with ExitStack() as stack:
                    if src_tunnel and os.path.isfile(raw_src):
                        stack.enter_context(cfg.readonly_policy.authorized_write_tunnel(src_hp))
                    if dst_tunnel:
                        stack.enter_context(cfg.readonly_policy.authorized_write_tunnel(dst_hp))
                    vfs_prepare_move_collision(raw_src, raw_dst, err_dst=str(bound_dst))
                    vfs_replace_entry_with_retry(raw_src, raw_dst)
                _finalize_move_relocation(
                    cfg,
                    is_dir=src_st.is_dir,
                    src_hp=src_hp,
                    dst_hp=dst_hp,
                    single_src_prot=single_src_prot,
                    single_src_ro=single_src_ro,
                    relocated_ro_children=relocated_ro_children,
                )
                self._record_move_echo(src_hp, dst_hp, moved_children)
                return
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    raise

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
        has_move_tunnel = _has_tunnel_privilege(cfg, force_tunnel=False)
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
        _assert_scheme_read_allowed(cfg, bound, route)
        raw_entries = route.provider.iter_entries(bound, recursive=recursive)
        if cfg.is_kernel or _is_uniform_readable_physical_subtree(cfg, route):
            return raw_entries
        return _filter_readable_entries(cfg, raw_entries)

    def try_get_physical_path(self, uri: SemanticUri | str) -> Optional[HostPath]:
        """接收 `SemanticUri | str` → 驗讀取隔離後查實體路徑（無寫入）→ 實體回傳 `HostPath`、虛擬 `None`，越權拋 `YscbError`。"""
        cfg = self._cfg()
        bound = self.bind_uri(uri)
        route = vfs_inspect_mount_route(cfg.mount_table, bound)
        _assert_scheme_read_allowed(cfg, bound, route)
        if route.unmasked_host_path is not None and VfsCapabilities.PHYSICAL_PATH in route.provider.base_capabilities:
            return route.unmasked_host_path
        return route.provider.try_get_physical_path(bound)

    def glob(self, uri_dir: SemanticUri | str, pattern: str) -> tuple[SemanticUri, ...]:
        """接收 `uri_dir` 與相對 `pattern` → 編譯萬用字元並驗讀取權（缺檔回傳 `()`），遞迴篩一般檔排序 → 回傳 `tuple[SemanticUri, ...]`，違規拋 `ValueError`/`YscbError`。"""
        glob_matches = _compile_posix_glob_pattern(pattern)
        cfg = self._cfg()
        bound_dir = self.bind_uri(uri_dir)
        route = vfs_inspect_mount_route(cfg.mount_table, bound_dir)
        _assert_scheme_read_allowed(cfg, bound_dir, route)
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
            _assert_scheme_read_allowed(cfg, bound, route)
            if route.unmasked_host_path is not None:
                raw_backing = str(route.unmasked_host_path)
                if has_symlink_raw_path(raw_backing) or is_symlink_or_reparse(raw_backing):
                    raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink path behind URI '{bound}'.")
                _ = _select_deepest_allowed_mounts(cfg, route.unmasked_host_path, clean)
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
            _assert_no_uncollapsed_raw_symlink(raw_joined, clean)
        if has_symlink_raw_path(norm_raw) or is_symlink_or_reparse(norm_raw):
            raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink path: '{clean}'.")
        target_hp = HostPath(norm_raw)
        candidates = _select_deepest_allowed_mounts(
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
        _assert_scheme_read_allowed(cfg, chosen_uri, chosen_route)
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

        src_hp = HostPath(raw_root)
        if not cfg.is_kernel:
            covering = cfg.mount_table.iter_covering_mounts(src_hp)
            for _m_sch, m_uri in covering:
                if _is_foreign_read_isolated_uri(cfg, m_uri):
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
                        m_sch == "yscb.host" and _is_host_control_uri(m_uri)
                    ):
                        raise YscbError(ErrorCode.ACCESS_DENIED, f"Module '{cfg.module_id}' cannot import control-plane path '{src_dir}'.")
            for m_sch, m_root in vfs_list_physical_mount_roots(cfg.mount_table):
                if m_sch in (_MODULE_READ_ISOLATED_SCHEMES | _KERNEL_ONLY_SCHEMES):
                    norm_m = os.path.normcase(safe_realpath(str(m_root)))
                    try:
                        anc_overlap = os.path.commonpath([norm_root, norm_m]) == norm_root and norm_root != norm_m
                    except ValueError:
                        anc_overlap = False
                    if anc_overlap:
                        raise YscbError(ErrorCode.ACCESS_DENIED, f"Import source '{src_dir}' overlaps protected mount '{m_sch}://'.")

        if dst_route.unmasked_host_path is not None:
            norm_dst = os.path.normcase(safe_realpath(str(dst_route.unmasked_host_path)))
            try:
                common_sd = os.path.commonpath([norm_root, norm_dst])
            except ValueError:
                common_sd = ""
            if common_sd in (norm_root, norm_dst):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Import source '{src_dir}' and destination '{bound_dst}' must not overlap.")

        def _is_within_root(cand_raw: str) -> bool:
            norm_c = os.path.normcase(os.path.normpath(cand_raw))
            try:
                return os.path.commonpath([norm_root, norm_c]) == norm_root
            except ValueError:
                return False

        def _resolve_contained_path(entry_raw: str) -> tuple[str, os.stat_result]:
            if os.path.islink(entry_raw):
                try:
                    link_raw = os.readlink(entry_raw)
                except OSError as exc:
                    raise YscbError(ErrorCode.SECURITY_GATED, f"Unreadable symlink '{entry_raw}': {exc}") from exc
                if os.path.isabs(link_raw) or link_raw.startswith(("/", "\\")) or (len(link_raw) >= 2 and link_raw[1] == ":"):
                    raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing absolute symlink inside '{src_dir}': '{entry_raw}' -> '{link_raw}'")
            try:
                resolved = safe_realpath(entry_raw)
            except OSError as exc:
                raise YscbError(ErrorCode.SECURITY_GATED, f"Broken or unreadable entry during tree import: '{entry_raw}' ({exc})") from exc
            if not _is_within_root(resolved):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing path escaping import root '{src_dir}': '{entry_raw}'")
            try:
                st_final = os.lstat(resolved)
            except OSError as exc:
                raise YscbError(ErrorCode.SECURITY_GATED, f"Broken or unreadable entry during tree import: '{entry_raw}' ({exc})") from exc
            return (resolved, st_final)

        planned_dirs: list[SemanticUri] = []
        planned_files: list[tuple[SemanticUri, str]] = []

        def _stage_contained(cur_phys_dir: str, rel_parts: tuple[str, ...], active_dirs: frozenset[tuple[int, int]]) -> None:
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
                resolved_ent, t_st = _resolve_contained_path(ent.path)
                next_parts = (*rel_parts, ent.name)
                rel_uri_str = "/".join(next_parts)
                target_child = bound_dst.join(rel_uri_str) if bound_dst.rel_path else SemanticUri(bound_dst.scheme, rel_uri_str)
                if stat.S_ISDIR(t_st.st_mode):
                    dir_sig = (int(t_st.st_dev), int(t_st.st_ino))
                    if dir_sig in active_dirs:
                        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing cyclic directory symlink inside '{src_dir}': '{ent.path}'")
                    planned_dirs.append(target_child)
                    _stage_contained(resolved_ent, next_parts, active_dirs | {dir_sig})
                elif stat.S_ISREG(t_st.st_mode):
                    planned_files.append((target_child, resolved_ent))
                else:
                    raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing non-regular special file during tree import: '{ent.path}'")

        root_st = os.lstat(raw_root)
        _stage_contained(raw_root, (), frozenset({(int(root_st.st_dev), int(root_st.st_ino))}))

        cfg = self._cfg()
        dst_root_route, _ = self._prepare_mutation(bound_dst, force_tunnel=False)
        dst_root_hp = dst_root_route.unmasked_host_path
        if dst_root_hp is not None:
            _assert_no_protected_submount_descendant(cfg, dst_root_hp, "import tree into", forbid_any_mount_root=False)
            if os.path.lexists(str(dst_root_hp)) and not os.path.isdir(str(dst_root_hp)):
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Import destination '{bound_dst}' collides with an existing non-directory.")
        for d_uri in planned_dirs:
            d_route, _ = self._prepare_mutation(d_uri, force_tunnel=False)
            d_hp = d_route.unmasked_host_path
            if d_hp is not None:
                _assert_no_protected_submount_descendant(cfg, d_hp, "import directory into", forbid_any_mount_root=False)
                if os.path.lexists(str(d_hp)) and not os.path.isdir(str(d_hp)):
                    raise YscbError(ErrorCode.ACCESS_DENIED, f"Import directory '{d_uri}' collides with an existing non-directory.")
        for f_uri, _res_ent in planned_files:
            f_route, _ = self._prepare_mutation(f_uri, force_tunnel=False)
            f_hp = f_route.unmasked_host_path
            if f_hp is not None:
                _assert_no_protected_submount_descendant(cfg, f_hp, "import file over")
                if os.path.isdir(str(f_hp)) and not os.path.islink(str(f_hp)):
                    raise YscbError(ErrorCode.ACCESS_DENIED, f"Import file '{f_uri}' collides with an existing directory.")

        self.mkdir(bound_dst, parents=True)
        for d_uri in planned_dirs:
            self.mkdir(d_uri, parents=True)
        for f_uri, resolved_ent in planned_files:
            data = read_nofollow_regular_bytes(resolved_ent)
            if data is None:
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Unreadable regular file during tree import: '{resolved_ent}'")
            self.write_bytes(f_uri, data)
        return len(planned_files)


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
