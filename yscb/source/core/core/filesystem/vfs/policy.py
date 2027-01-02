"""VFS 存取策略、Scheme 隔離矩陣與控制面保護純裁決引擎。

職責邊界：
- 負責：`AccessPolicy`、`_VfsScopeConfig`、讀寫隔離黑名單、覆蓋掛載最深裁決、子樹控制面／唯讀防護與搬移子項驗證。
- 不負責：檔案系統讀寫門面與外部樹匯入（歸屬 `scoped.py`）、掛載路由表建構（歸屬 `mount.py`）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import stat
from types import MappingProxyType
from typing import Callable, Final, Iterator, Mapping, Optional, Sequence

from core.filesystem.fs import (
    has_symlink_raw_path,
    is_atomic_staging_filename,
    is_symlink_or_reparse,
    walk_nonsymlink_dir_tree,
)
from core.filesystem.vfs.capabilities import VfsCapabilities
from core.filesystem.vfs.echo import VfsEchoGuard
from core.filesystem.vfs.mount import (
    UriMountTable,
    VfsMountRouteInfo,
    VfsPosixFastReadRoute,
    vfs_has_strict_submount_under,
    vfs_inspect_mount_route,
    vfs_iter_covering_mount_pairs_verified,
    vfs_iter_covering_mount_pairs_verified_str,
    vfs_iter_covering_mounts_verified,
    vfs_list_physical_mount_roots,
    vfs_physical_mount_root_lens,
)
from core.filesystem.vfs.provider import PhysicalDirectoryProvider
from core.filesystem.vfs.readonly import ReadonlyPolicy, vfs_relocate_readonly_entry
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.glob_matcher import compile_posix_glob_matcher
from core.foundation.primitives import (
    HOST_CONTROL_FILENAMES,
    IS_WINDOWS,
    HostPath,
    ModuleId,
    SemanticUri,
    is_allowed_posix_root_symlink,
    normalize_posix_root_alias,
    require_pure_str,
    require_typed_frozenset,
)

_KERNEL_MODULE_ID: Final[ModuleId] = ModuleId("core")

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
_MODULE_READ_ISOLATED_SCHEMES: Final[frozenset[str]] = frozenset({"config.local"})
_KERNEL_READ_DENIED_SCHEMES: Final[frozenset[str]] = frozenset(
    {"yscb", "yscb.venv", "snapshot", "module.mirror"}
)
_KERNEL_SUBTREE_READ_DENIED_SCHEMES: Final[frozenset[str]] = frozenset(
    {"yscb.venv", "snapshot", "module.mirror"}
)
_HOST_SECRET_FILENAMES: Final[frozenset[str]] = frozenset({"yscb.config.local.json"})
_YSCB_ONLY_SCHEMES: Final[frozenset[str]] = frozenset({"yscb"})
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


def _freeze_extra_writable_schemes(
    raw: Mapping[ModuleId, frozenset[str]],
) -> Mapping[ModuleId, frozenset[str]]:
    """驗型別並禁非 `core` 持核心/隔離 scheme，回傳凍結 `MappingProxyType`。"""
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


@dataclass(frozen=True, slots=True)
class AccessPolicy:
    """模組可寫白名單與唯讀穿透不可變策略，無鎖共享。"""

    extra_writable_schemes: Mapping[ModuleId, frozenset[str]] = field(default_factory=dict)
    readonly_tunnel_modules: frozenset[ModuleId] = frozenset()

    def __post_init__(self) -> None:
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
    """封裝掛載表、唯讀策略、回音守衛、存取策略、`module_id` 與 `is_kernel` 不可變組態。"""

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
    """驗單一候選 URI 之核心 scheme、補償授權、`core` 保護與 `module_id` 隔離。"""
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
        if "storage" not in granted_schemes and not bound_compensated and first_seg != cfg.module_id.value:
            return ErrorCode.ACCESS_DENIED
    elif sch == "config":
        if cfg.module_id != _KERNEL_MODULE_ID and first_seg.lower() == _KERNEL_MODULE_ID.value:
            return ErrorCode.ACCESS_DENIED
    return None


def _has_git_control_segment(rel_path: str) -> bool:
    """依 `/` 切分並忽略大小寫比對 `.git` 區段。"""
    if "." not in rel_path:
        return False
    low = rel_path.lower()
    if ".git" not in low:
        return False
    return any(seg == ".git" for seg in low.split("/") if seg)


def _is_host_control_rel(rel_path: str) -> bool:
    """檢查 `yscb.host` 相對路徑是否命中 `.git` 或 `HOST_CONTROL_FILENAMES`。"""
    if not rel_path:
        return False
    if _has_git_control_segment(rel_path):
        return True
    return rel_path.split("/", 1)[0].lower() in HOST_CONTROL_FILENAMES


def _is_yscb_root_control_rel(rel_path: str) -> bool:
    """檢查 `yscb` 相對路徑是否命中 `.git`、`source/core`、保留首段或暫存前綴。"""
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
    """檢查 `project` URI 是否命中 `.git` 區段或根層 `.gitignore`。"""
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
    """計算 `project` 共址豁免後之最深涵蓋 scheme 集合與雙豁免旗標。"""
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
    exempt_host = has_project and host_rel is not None and not _is_host_control_rel(host_rel)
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
    return _compute_effective_covering_schemes_pairs(
        tuple((m_sch, m_uri.rel_path) for m_sch, m_uri in covering),
        root_len_by_scheme,
    )


def _is_foreign_read_isolated_pair(
    cfg: _VfsScopeConfig,
    scheme: str,
    rel_path: str,
) -> bool:
    """檢查 `(scheme, rel_path)` 是否命中 `yscb` 暫存區、`yscb.host` 機密檔或他模組/根 `config.local`。"""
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
    return rel_path.split("/", 1)[0] != cfg.module_id.value


def _check_scheme_read_error_pairs(
    cfg: _VfsScopeConfig,
    covering_pairs: tuple[tuple[str, str], ...],
) -> Optional[ErrorCode]:
    """對覆蓋掛載對執行兩層讀黑名單判定。"""
    if covering_pairs:
        for m_scheme, m_rel in covering_pairs:
            if _is_foreign_read_isolated_pair(cfg, m_scheme, m_rel):
                return ErrorCode.ACCESS_DENIED
        root_len_by_scheme = vfs_physical_mount_root_lens(cfg.mount_table)
        deepest_schs, _exempt_host, _exempt_yscb = _compute_effective_covering_schemes_pairs(
            covering_pairs,
            root_len_by_scheme,
        )
        if (deepest_schs & _KERNEL_SUBTREE_READ_DENIED_SCHEMES) or (deepest_schs == _YSCB_ONLY_SCHEMES):
            return ErrorCode.ACCESS_DENIED
    return None


def _check_scheme_read_error(
    cfg: _VfsScopeConfig,
    bound: SemanticUri,
    route: VfsMountRouteInfo,
) -> Optional[ErrorCode]:
    """核心放行，模組以兩層判定檢查直接入口與涵蓋掛載之讀黑名單。"""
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


def vfs_assert_scheme_read_allowed_posix_fast(
    cfg: _VfsScopeConfig,
    bound: SemanticUri,
    route: VfsPosixFastReadRoute,
) -> None:
    """POSIX 唯讀快路徑兩層讀取隔離檢查；遭拒拋 ACCESS_DENIED。"""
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
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Module '{cfg.module_id}' is not permitted to read '{bound}'.")
    covering_pairs = vfs_iter_covering_mount_pairs_verified_str(cfg.mount_table, route.raw_path.rstrip("/"))
    err_code = _check_scheme_read_error_pairs(cfg, covering_pairs)
    if err_code is not None:
        raise YscbError(err_code, f"Module '{cfg.module_id}' is not permitted to read '{bound}'.")


def vfs_assert_scheme_read_allowed(
    cfg: _VfsScopeConfig,
    bound: SemanticUri,
    route: VfsMountRouteInfo,
) -> None:
    err_code = _check_scheme_read_error(cfg, bound, route)
    if err_code is not None:
        raise YscbError(err_code, f"Module '{cfg.module_id}' is not permitted to read '{bound}'.")


def vfs_is_uniform_readable_physical_subtree(cfg: _VfsScopeConfig, route: VfsMountRouteInfo) -> bool:
    """驗證無嚴格子掛載且覆蓋掛載於全子樹皆維持可讀，供列舉免逐項過濾。"""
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


def vfs_filter_readable_entries(cfg: _VfsScopeConfig, raw_entries: Iterator[SemanticUri]) -> Iterator[SemanticUri]:
    for entry_uri in raw_entries:
        entry_route = vfs_inspect_mount_route(cfg.mount_table, entry_uri)
        if _check_scheme_read_error(cfg, entry_uri, entry_route) is None:
            yield entry_uri


def _is_covering_mount_control_blocked(
    m_scheme: str,
    m_uri: SemanticUri,
    covering: tuple[tuple[str, SemanticUri], ...],
    co_deepest_schemes: frozenset[str],
    *,
    exempt_host: bool,
    exempt_yscb: bool,
    root_len_by_scheme: Mapping[str, int],
) -> bool:
    """判定單一涵蓋掛載 `(m_scheme, m_uri)` 是否命中 `project`/`yscb.host`/`yscb` 控制面遮蔽。"""
    if m_scheme == "project":
        return _is_project_control_uri(m_uri)
    if m_scheme == "yscb.host":
        return _is_host_control_rel(m_uri.rel_path) or ((not exempt_host) and (m_scheme in co_deepest_schemes))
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


def _check_scheme_write_error(
    cfg: _VfsScopeConfig,
    bound: SemanticUri,
    route: VfsMountRouteInfo,
) -> Optional[ErrorCode]:
    """審核寫入權限與覆蓋掛載控制面遮蔽；可寫回傳 `None`，違規回傳錯誤碼。"""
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
            cfg, candidate_uri, granted_schemes, allow_bound_grant=True, bound_scheme=bound.scheme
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
                    cfg, m_uri, granted_schemes, allow_bound_grant=allow_grant, bound_scheme=bound.scheme
                )
                if cov_err is not None:
                    return cov_err
                m_caps = cfg.mount_table.get_provider(m_scheme).get_capabilities(m_uri)
                if VfsCapabilities.WRITABLE not in m_caps:
                    return ErrorCode.READONLY_VIOLATION
    if VfsCapabilities.WRITABLE not in route.provider.get_capabilities(bound):
        return ErrorCode.READONLY_VIOLATION
    return None


def _is_covering_control_host_path(
    cfg: _VfsScopeConfig,
    target_hp: HostPath,
    root_len_by_scheme: Mapping[str, int],
) -> bool:
    """查覆蓋掛載並委派 `_is_covering_mount_control_blocked` 判定非核心控制面遮蔽。"""
    if cfg.is_kernel:
        return False
    covering = cfg.mount_table.iter_covering_mounts(target_hp)
    if not covering:
        return False
    co_deepest_schemes, exempt_host, exempt_yscb = _compute_effective_covering_schemes(covering, root_len_by_scheme)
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


def vfs_assert_no_covering_control_in_subtree(
    cfg: _VfsScopeConfig,
    root_hp: HostPath,
    bound_label: SemanticUri,
    op_label: str,
) -> None:
    """非核心時 `os.walk(followlinks=False)` 攔截 `.git` 與覆蓋控制面子項。"""
    if cfg.is_kernel or not os.path.isdir(str(root_hp)):
        return
    root_len_by_scheme = vfs_physical_mount_root_lens(cfg.mount_table)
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


def vfs_assert_no_protected_submount_descendant(
    cfg: _VfsScopeConfig,
    target_hp: HostPath,
    op_label: str,
    *,
    forbid_any_mount_root: bool = True,
) -> None:
    """比對實體掛載根前綴防父目錄操作波及子掛載。"""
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


def vfs_has_tunnel_privilege(
    cfg: _VfsScopeConfig,
    *,
    force_tunnel: bool,
    owner_tunnel: bool = False,
    backing_hp: Optional[HostPath] = None,
) -> bool:
    """驗核心身分、穿透白名單或 `can_owner_tunnel`。"""
    if force_tunnel or cfg.is_kernel or (cfg.module_id in cfg.access_policy.readonly_tunnel_modules):
        return True
    if owner_tunnel and backing_hp is not None:
        return cfg.readonly_policy.can_owner_tunnel(backing_hp, cfg.module_id.value)
    return False


def _is_raw_entry_os_readonly(raw_path: str) -> bool:
    """對非 UTF-8 原始實體路徑以 `os.lstat` 檢查 OS 唯讀位元。"""
    try:
        st_raw = os.lstat(raw_path)
    except OSError:
        return False
    return (
        bool(st_raw.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY) or ((st_raw.st_mode & stat.S_IWRITE) == 0)
        if IS_WINDOWS
        else ((st_raw.st_mode & stat.S_IWUSR) == 0)
    )


def vfs_assert_subtree_not_readonly_protected(
    readonly_policy: ReadonlyPolicy,
    dir_hp: HostPath,
    *,
    owner_for_tunnel: Optional[str] = None,
) -> None:
    """走訪非 Symlink 子樹做 `lstat` 與唯讀保護檢查（允擁有者穿透）。"""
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


def vfs_collect_subtree_regular_files(dir_hp: HostPath, *, limit: int) -> list[tuple[HostPath, str]]:
    """走訪非 Symlink 子樹略過暫存檔收集常規檔，最多回傳 `limit` 筆。"""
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


def vfs_compile_posix_glob_pattern(pattern: str) -> Callable[[str], bool]:
    """驗證相對 POSIX Glob 樣式並編譯比對器。"""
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
def vfs_assert_no_uncollapsed_raw_symlink(raw_joined: str, raw_label: str) -> None:
    """逐段檢查未摺疊路徑是否存在符號連結或重解析點，防 `symlink/..` 逃逸。"""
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


def vfs_select_deepest_allowed_mounts(
    cfg: _VfsScopeConfig,
    target_hp: HostPath,
    raw_label: str,
    *,
    caller_verified_no_symlink: bool = False,
) -> tuple[tuple[str, SemanticUri], ...]:
    """依最深掛載優先裁決允許解析之 `(scheme, SemanticUri)` 候選元組。"""
    covering = (
        vfs_iter_covering_mounts_verified(cfg.mount_table, target_hp)
        if caller_verified_no_symlink
        else cfg.mount_table.iter_covering_mounts(target_hp)
    )
    if not covering:
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Path '{raw_label}' is outside all mounted workspace VFS roots.")
    root_len_by_scheme = vfs_physical_mount_root_lens(cfg.mount_table)
    if cfg.is_kernel:
        max_root_len = max((root_len_by_scheme.get(m_sch, 0) for m_sch, _ in covering), default=0)
        deepest_k = tuple((m_sch, m_uri) for m_sch, m_uri in covering if root_len_by_scheme.get(m_sch, 0) == max_root_len)
        deepest_k_schs = frozenset(m_sch for m_sch, _ in deepest_k)
        has_coloc_k = ("project" in deepest_k_schs) and ("yscb.host" in deepest_k_schs)
        return tuple((m_sch, m_uri) for m_sch, m_uri in deepest_k if not (m_sch == "yscb.host" and has_coloc_k))

    for _m_sch, m_uri in covering:
        if _is_foreign_read_isolated_pair(cfg, m_uri.scheme, m_uri.rel_path):
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Module '{cfg.module_id}' cannot resolve protected path '{raw_label}'.")
    deepest_schemes, exempt_host, exempt_yscb = _compute_effective_covering_schemes(covering, root_len_by_scheme)
    if (deepest_schemes & _KERNEL_SUBTREE_READ_DENIED_SCHEMES) or (deepest_schemes == _YSCB_ONLY_SCHEMES):
        blocked_sch = sorted(deepest_schemes & _KERNEL_READ_DENIED_SCHEMES)[0]
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Module '{cfg.module_id}' cannot resolve path '{raw_label}' inside protected mount '{blocked_sch}://'.",
        )
    return tuple(
        (m_sch, m_uri)
        for m_sch, m_uri in covering
        if not (m_sch == "yscb.host" and exempt_host)
        and not (m_sch == "yscb" and exempt_yscb)
        and m_sch in deepest_schemes
        and m_sch not in _KERNEL_READ_DENIED_SCHEMES
    )


@dataclass(frozen=True, slots=True)
class _MoveWalkContext:
    """目錄搬移子樹掃描共用不可變上下文，消除 9 參數散裝傳遞。"""

    cfg: _VfsScopeConfig
    dst_hp: HostPath
    bound_src: SemanticUri
    bound_dst: SemanticUri
    move_root_lens: Mapping[str, int]


def vfs_validate_move_walk_child(
    ctx: _MoveWalkContext,
    *,
    cur_root: str,
    rel_prefix: str,
    child_name: str,
    kind_label: str,
) -> tuple[HostPath, HostPath]:
    """驗證目錄搬移子項之來源與目的控制路徑安全並回傳 `(cand_src, cand_dst)`。"""
    rel_sub = f"{rel_prefix}{child_name}"
    try:
        cand_src = HostPath(os.path.join(cur_root, child_name))
    except ValueError as exc:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Invalid source {kind_label} segment '{child_name}' during move from '{ctx.bound_src}': {exc}",
        ) from exc
    if _is_covering_control_host_path(ctx.cfg, cand_src, ctx.move_root_lens):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Module '{ctx.cfg.module_id}' cannot move protected control path '{child_name}' under '{ctx.bound_src}'.",
        )
    try:
        cand_dst = HostPath(os.path.join(str(ctx.dst_hp), *rel_sub.split("/")))
    except ValueError as exc:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Invalid {kind_label} segment '{rel_sub}' during move to '{ctx.bound_dst}': {exc}",
        ) from exc
    if _is_covering_control_host_path(ctx.cfg, cand_dst, ctx.move_root_lens):
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            f"Module '{ctx.cfg.module_id}' cannot move {kind_label} '{rel_sub}' onto protected control path under '{ctx.bound_dst}'.",
        )
    return (cand_src, cand_dst)


@dataclass(frozen=True, slots=True)
class VfsRelocatedRoChild:
    """搬移目錄子項唯讀狀態遷移紀錄（取代匿名 5-tuple 參數）。"""

    src: HostPath
    dst: HostPath
    src_protected: bool
    dst_protected: bool
    was_src_os_ro: bool


def vfs_finalize_move_relocation(
    cfg: _VfsScopeConfig,
    *,
    is_dir: bool,
    src_hp: Optional[HostPath],
    dst_hp: Optional[HostPath],
    single_src_prot: bool,
    single_src_ro: bool,
    relocated_ro_children: Sequence[VfsRelocatedRoChild],
) -> None:
    """搬移成功後同步套用單檔與目錄子項之 ReadonlyPolicy 保護狀態遷移。"""
    if not is_dir and src_hp is not None and dst_hp is not None:
        vfs_relocate_readonly_entry(
            cfg.readonly_policy,
            src_hp,
            dst_hp,
            src_protected=single_src_prot,
            dst_protected=cfg.readonly_policy.is_protected(dst_hp),
            was_src_os_ro=single_src_ro,
        )
    for item in relocated_ro_children:
        vfs_relocate_readonly_entry(
            cfg.readonly_policy,
            item.src,
            item.dst,
            src_protected=item.src_protected,
            dst_protected=item.dst_protected,
            was_src_os_ro=item.was_src_os_ro,
        )
