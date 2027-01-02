"""邏輯檔案空間之控制面保留根、保護子樹單一事實源與慢速／快速雙路徑保留區判定。

職責邊界：
- 負責：統一維護 `HOST_CONTROL_FILENAMES` 衍生之控制面保留清單、保護子樹清單（自動推導單段／雙段快篩集合）、`SpcControlPlaneRoots`、`SpcFastControlRoots`、URI 擁有者邊界審計，以及慢速／快速保留路徑判定。
- 不負責：Glob 規則集編譯（歸屬 `rules.py`）、四層規格合併編譯（歸屬 `compiler.py`）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
from types import MappingProxyType
from typing import Final, Mapping, Optional

from core.filesystem.space.rules import SPC_WILDCARD_CHARS, spc_compute_rel_str
from core.foundation.primitives import (
    HOST_CONTROL_FILENAMES,
    IS_WINDOWS,
    HostPath,
    ModuleId,
    SemanticUri,
)

SPC_KERNEL_ONLY_SCHEMES: Final[frozenset[str]] = frozenset(
    {"yscb", "module", "module.mirror", "snapshot", "yscb.venv"}
)
SPC_PRIVATE_MODULE_SCHEMES: Final[frozenset[str]] = frozenset(
    {"config.local", "cache", "storage.local"}
)
SPC_HOST_ROOT_CONTROL_FILENAMES: Final[frozenset[str]] = HOST_CONTROL_FILENAMES | frozenset({".yscbignore"})
SPC_YSCB_PROTECTED_SUBTREES: Final[tuple[str, ...]] = (
    ".modules",
    ".build",
    ".mirror",
    ".snapshots",
    ".temp",
    ".venv",
    "config/core",
    "config.local/core",
    "storage/core",
    "storage.local/core",
    ".cache/core",
    ".cache/locks",
    ".cache/daemon",
    ".cache/wheels",
    "source/core",
    ".yscbignore",
    "yscb.config.json",
    "yscb.config.local.json",
)
SPC_YSCB_PROTECTED_FIRST: Final[frozenset[str]] = frozenset(
    p for p in SPC_YSCB_PROTECTED_SUBTREES if "/" not in p
)
SPC_YSCB_PROTECTED_TWO_SEG: Final[frozenset[str]] = frozenset(
    p for p in SPC_YSCB_PROTECTED_SUBTREES if "/" in p
)
SPC_WATCH_INTERNAL_YSCB_SUBDIRS: Final[tuple[str, ...]] = (
    ".modules",
    ".cache",
    ".venv",
    ".snapshots",
    ".mirror",
    ".temp",
    "config.local",
    "storage.local",
    ".build",
)
SPC_COLOCATED_GITIGNORE_RESERVED_DIRS: Final[frozenset[str]] = frozenset(
    {
        ".modules",
        ".build",
        ".mirror",
        ".snapshots",
        ".temp",
        ".cache",
        "config.local",
        "storage.local",
        ".venv",
        "config",
        "storage",
    }
)
_EMPTY_AUTH_SCHEMES: Final[Mapping[str, frozenset[str]]] = MappingProxyType({})


def _empty_auth_schemes_map() -> Mapping[str, frozenset[str]]:
    return _EMPTY_AUTH_SCHEMES


@dataclass(frozen=True, slots=True)
class SpcControlPlaneRoots:
    """控制面物理根值物件。保存可選 yscb_root/host_dir/proj_root 與唯讀授權表供邊界檢查參照。"""

    yscb_root: Optional[HostPath] = None
    host_dir: Optional[HostPath] = None
    proj_root: Optional[HostPath] = None
    authorized_readonly_schemes: Mapping[str, frozenset[str]] = field(default_factory=_empty_auth_schemes_map)


@dataclass(frozen=True, slots=True)
class SpcPathPrefix:
    """已正規化 POSIX 根路徑前綴快取，供 O(1) 比較與相對路徑切割。"""

    exact: str
    prefix: str
    prefix_len: int
    norm_exact: str
    norm_prefix: str
    depth: int


@dataclass(frozen=True, slots=True)
class SpcFastControlRoots:
    """由 SpcControlPlaneRoots 預計算之控制面字串前綴表。"""

    yscb: Optional[SpcPathPrefix]
    host: Optional[SpcPathPrefix]
    proj: Optional[SpcPathPrefix]
    proj_under_yscb: bool
    authorized_readonly_schemes: Mapping[str, frozenset[str]]


def spc_make_path_prefix(hp: HostPath) -> SpcPathPrefix:
    """將 HostPath 轉為預計算 SpcPathPrefix 供熱路徑零 Path.relative_to() 運算，無 I/O。"""
    raw = hp.path.as_posix()
    exact = raw
    prefix = raw if raw.endswith("/") else f"{raw}/"
    norm_exact = os.path.normcase(exact).replace("\\", "/") if IS_WINDOWS else exact
    norm_prefix = os.path.normcase(prefix).replace("\\", "/") if IS_WINDOWS else prefix
    return SpcPathPrefix(
        exact=exact,
        prefix=prefix,
        prefix_len=len(prefix),
        norm_exact=norm_exact,
        norm_prefix=norm_prefix,
        depth=len(hp.path.parts),
    )


def spc_rel_posix_from_prefix(target_posix: str, target_norm: str, base: SpcPathPrefix) -> Optional[str]:
    """純字串前綴計算相對 POSIX 路徑；相等回傳 ''，非子路徑回傳 None（等價 spc_compute_rel_str）。"""
    if IS_WINDOWS:
        if target_norm == base.norm_exact:
            return ""
        if target_norm.startswith(base.norm_prefix):
            if len(base.norm_prefix) == base.prefix_len and len(target_norm) == len(target_posix):
                return target_posix[base.prefix_len :].rstrip("/")
            return spc_compute_rel_str(Path(target_posix), Path(base.exact))
        return None
    if target_posix == base.exact:
        return ""
    if target_posix.startswith(base.prefix):
        return target_posix[base.prefix_len :].rstrip("/")
    return None


def spc_build_fast_control_roots(control_roots: SpcControlPlaneRoots) -> SpcFastControlRoots:
    """由 SpcControlPlaneRoots 預計算 SpcFastControlRoots 前綴表。"""
    yscb_pfx = spc_make_path_prefix(control_roots.yscb_root) if control_roots.yscb_root is not None else None
    host_pfx = spc_make_path_prefix(control_roots.host_dir) if control_roots.host_dir is not None else None
    proj_pfx = spc_make_path_prefix(control_roots.proj_root) if control_roots.proj_root is not None else None
    proj_under_yscb = bool(
        yscb_pfx is not None
        and proj_pfx is not None
        and spc_rel_posix_from_prefix(proj_pfx.exact, proj_pfx.norm_exact, yscb_pfx) is not None
    )
    return SpcFastControlRoots(
        yscb=yscb_pfx,
        host=host_pfx,
        proj=proj_pfx,
        proj_under_yscb=proj_under_yscb,
        authorized_readonly_schemes=control_roots.authorized_readonly_schemes,
    )


def spc_check_space_uri_owner_boundary(
    uri: SemanticUri,
    owner: str,
    *,
    is_readonly_space: bool = False,
    authorized_schemes: frozenset[str] = frozenset(),
) -> Optional[str]:
    """'core' 放行，餘攔截核心 scheme、'@/' 誤用、他模組私有區與未授權唯讀鎖定；合法回傳 None，違規回傳原因 str。"""
    if owner == "core":
        return None
    scheme = uri.scheme
    if scheme in SPC_KERNEL_ONLY_SCHEMES:
        return f"Non-core space owner '{owner or 'project'}' cannot reference kernel-reserved scheme '{scheme}://'."
    if is_readonly_space and owner not in ("", "project") and scheme in authorized_schemes:
        return None
    if is_readonly_space and scheme in ("config", "yscb.host"):
        return f"Non-core readonly space '{owner}/readonly' cannot lock '{scheme}://'."
    bound = uri
    if uri.uses_module_placeholder:
        if not owner or owner == "project":
            return f"Space owner '{owner or 'project'}' cannot use '@/' module placeholder in '{uri}'."
        try:
            bound = uri.bind_module(ModuleId(owner))
        except ValueError as exc:
            return str(exc)
    first_seg = bound.rel_path.split("/", 1)[0] if bound.rel_path else ""
    if owner in ("", "project") and scheme in ("config.local", "storage.local"):
        return f"Non-core space owner '{owner or 'project'}' cannot reference module-private scheme '{scheme}://'."
    if is_readonly_space:
        if owner in ("", "project") and scheme in (*SPC_PRIVATE_MODULE_SCHEMES, "storage", "module.source", "module.build"):
            return f"Non-core readonly space '{owner or 'project'}/readonly' cannot lock '{scheme}://'."
        if owner not in ("", "project") and scheme in ("storage", "module.source", "module.build") and first_seg != owner:
            return f"Module readonly space '{owner}/readonly' cannot lock foreign '{scheme}://' URI '{uri}'."
    if owner and owner != "project":
        if scheme in SPC_PRIVATE_MODULE_SCHEMES and first_seg != owner:
            return f"Module space owner '{owner}' cannot reference foreign module-isolated URI '{uri}'."
        if scheme == "config" and first_seg != owner:
            return f"Module space owner '{owner}' cannot reference foreign config URI '{uri}'."
    return None


def spc_extract_embedded_rule_uri(raw_pattern: str) -> Optional[SemanticUri]:
    """剝空白／註解／'!'，擷取 '://' 後萬用字元前靜態基底交 SemanticUri.parse；回傳 SemanticUri 或 None，非法拋 ValueError。"""
    cleaned = raw_pattern.strip()
    if not cleaned or cleaned.startswith("#"):
        return None
    if cleaned.startswith("!"):
        cleaned = cleaned[1:].strip()
    if "://" not in cleaned:
        return None
    scheme_part, rest_part = cleaned.split("://", 1)
    scheme_clean = scheme_part.strip()
    rest_clean = rest_part.strip().lstrip("/\\").replace("\\", "/").rstrip("/")
    wildcard_idx = -1
    for idx, ch in enumerate(rest_clean):
        if ch in SPC_WILDCARD_CHARS:
            wildcard_idx = idx
            break
    if wildcard_idx == -1:
        base_rel = rest_clean
    else:
        static_prefix = rest_clean[:wildcard_idx]
        base_rel = static_prefix.rsplit("/", 1)[0] if "/" in static_prefix else ""
    raw_uri_str = f"{scheme_clean}://{base_rel}" if base_rel else f"{scheme_clean}://"
    return SemanticUri.parse(raw_uri_str)


def spc_is_foreign_yscb_subtree(
    rel_yscb: str,
    owner: str,
    *,
    is_readonly_space: bool,
    authorized_schemes: frozenset[str] = frozenset(),
) -> bool:
    """判定非 'core' 於 rel_yscb 是否觸及他模組私有區或唯讀禁鎖子樹；越界回傳 True。"""
    if owner == "core":
        return False
    parts = [p for p in rel_yscb.split("/") if p]
    if not parts:
        return True
    area = parts[0].lower()
    sub_owner = parts[1] if len(parts) >= 2 else ""
    if area in ("config.local", "storage.local"):
        if owner in ("", "project") or not sub_owner or sub_owner != owner:
            return True
    elif area == ".cache":
        if is_readonly_space and owner in ("", "project"):
            return True
        if owner not in ("", "project") and (not sub_owner or sub_owner != owner):
            return True
    elif area == "config":
        if is_readonly_space:
            return True
        if owner not in ("", "project") and (not sub_owner or sub_owner != owner):
            return True
    elif area == "storage":
        if is_readonly_space and (owner in ("", "project") or not sub_owner or sub_owner != owner):
            return True
    elif area == "source":
        if is_readonly_space and ("module.source" not in authorized_schemes) and (
            owner in ("", "project") or not sub_owner or sub_owner != owner
        ):
            return True
    return False


def spc_is_control_plane_reserved_path(
    cand_hp: HostPath,
    roots: SpcControlPlaneRoots,
    *,
    entry_hp: Optional[HostPath] = None,
    owner: Optional[str] = None,
    is_readonly_space: bool = False,
    allow_source_core_read: bool = False,
) -> bool:
    """檢查 cand_hp 是否落於受保護 yscb 子樹、暫存項、他模組區、控制檔、proj_root/.gitignore 或 .git。"""
    cand_p = cand_hp.path
    owner_auth: frozenset[str] = (
        roots.authorized_readonly_schemes.get(owner, frozenset())
        if (is_readonly_space and owner and owner not in ("core", "project"))
        else frozenset()
    )
    if roots.yscb_root is not None:
        rel_yscb = spc_compute_rel_str(cand_p, roots.yscb_root.path)
        if rel_yscb is not None:
            is_flat_or_sub_proj = (
                roots.proj_root is not None
                and spc_compute_rel_str(roots.proj_root.path, roots.yscb_root.path) is not None
                and spc_compute_rel_str(cand_p, roots.proj_root.path) is not None
            )
            if not is_flat_or_sub_proj and (
                entry_hp is None or spc_compute_rel_str(entry_hp.path, roots.yscb_root.path) is None
            ):
                return True
            norm_rel = rel_yscb.lower()
            norm_first = norm_rel.split("/", 1)[0]
            allow_source_core = (is_readonly_space and ("module.source" in owner_auth)) or (
                allow_source_core_read and not is_readonly_space
            )
            if norm_first.startswith((".staging_", ".tmp_")) or any(
                (not (allow_source_core and pfx == "source/core"))
                and (norm_rel == pfx or norm_rel.startswith(f"{pfx}/"))
                for pfx in SPC_YSCB_PROTECTED_SUBTREES
            ):
                return True
            if norm_rel == "":
                if not is_flat_or_sub_proj:
                    return True
            elif owner is not None and spc_is_foreign_yscb_subtree(
                rel_yscb,
                owner,
                is_readonly_space=is_readonly_space,
                authorized_schemes=owner_auth,
            ):
                return True
    if roots.host_dir is not None and cand_p.parent == roots.host_dir.path:
        if os.path.normcase(cand_p.name) in SPC_HOST_ROOT_CONTROL_FILENAMES:
            return True
    if roots.proj_root is not None and cand_p.parent == roots.proj_root.path:
        if os.path.normcase(cand_p.name) == ".gitignore":
            return True
    for base_hp in (roots.proj_root, roots.host_dir):
        if base_hp is None:
            continue
        rel = spc_compute_rel_str(cand_p, base_hp.path)
        if rel and any(os.path.normcase(seg) == ".git" for seg in rel.split("/") if seg):
            return True
    return False


def spc_fast_is_control_plane_reserved(
    cand_posix: str,
    cand_norm: str,
    cand_name: str,
    roots: SpcFastControlRoots,
    *,
    entry_under_yscb: bool,
    owner: Optional[str],
    is_readonly_space: bool,
    allow_source_core_read: bool = False,
) -> bool:
    """以預計算字串前綴判定候選路徑是否屬控制面保留區（等價 spc_is_control_plane_reserved_path），無 I/O。"""
    if roots.yscb is not None:
        rel_yscb = spc_rel_posix_from_prefix(cand_posix, cand_norm, roots.yscb)
        if rel_yscb is not None:
            is_flat_or_sub_proj = bool(
                roots.proj_under_yscb
                and roots.proj is not None
                and spc_rel_posix_from_prefix(cand_posix, cand_norm, roots.proj) is not None
            )
            if not is_flat_or_sub_proj and not entry_under_yscb:
                return True
            owner_auth: frozenset[str] = (
                roots.authorized_readonly_schemes.get(owner, frozenset())
                if (is_readonly_space and owner and owner not in ("core", "project"))
                else frozenset()
            )
            norm_rel = rel_yscb.lower()
            slash_idx = norm_rel.find("/")
            norm_first = norm_rel if slash_idx == -1 else norm_rel[:slash_idx]
            if norm_first.startswith((".staging_", ".tmp_")) or norm_first in SPC_YSCB_PROTECTED_FIRST:
                return True
            if slash_idx != -1:
                rest_rel = norm_rel[slash_idx + 1 :]
                slash2 = rest_rel.find("/")
                norm_second = rest_rel if slash2 == -1 else rest_rel[:slash2]
                two_seg = f"{norm_first}/{norm_second}"
                if two_seg in SPC_YSCB_PROTECTED_TWO_SEG:
                    allow_sc = (is_readonly_space and ("module.source" in owner_auth)) or (
                        allow_source_core_read and not is_readonly_space
                    )
                    if not (allow_sc and two_seg == "source/core"):
                        return True
            if norm_rel == "":
                if not is_flat_or_sub_proj:
                    return True
            elif owner is not None and spc_is_foreign_yscb_subtree(
                rel_yscb,
                owner,
                is_readonly_space=is_readonly_space,
                authorized_schemes=owner_auth,
            ):
                return True
    name_nc = os.path.normcase(cand_name) if IS_WINDOWS else cand_name
    if roots.host is not None:
        rel_host = spc_rel_posix_from_prefix(cand_posix, cand_norm, roots.host)
        if rel_host:
            if "/" not in rel_host and name_nc in SPC_HOST_ROOT_CONTROL_FILENAMES:
                return True
            host_chk = rel_host.lower() if IS_WINDOWS else rel_host
            if ".git" in host_chk and any(seg == ".git" for seg in host_chk.split("/") if seg):
                return True
    if roots.proj is not None:
        rel_proj = spc_rel_posix_from_prefix(cand_posix, cand_norm, roots.proj)
        if rel_proj:
            if "/" not in rel_proj and name_nc == ".gitignore":
                return True
            if roots.proj != roots.host:
                proj_chk = rel_proj.lower() if IS_WINDOWS else rel_proj
                if ".git" in proj_chk and any(seg == ".git" for seg in proj_chk.split("/") if seg):
                    return True
    return False
