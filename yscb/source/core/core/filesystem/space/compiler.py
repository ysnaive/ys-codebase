"""邏輯檔案空間四層兩階段編譯器、前綴預計算、唯讀閉包審計與 Blake2b 組態雜湊器。

職責邊界：
- 負責：四層 `SpaceSpec` 合併與無主空間合成、`presets`/`compose` DAG 無環驗證、非 `core` `readonly` 閉包審計、控制面快速前綴表與 Blake2b `config_hash` 計算。
- 不負責：SQLite 持久化（歸屬 `persistence.py`）、磁碟走訪匹配（歸屬 `walker.py`）與註冊表狀態管理（歸屬 `registry.py`）。
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
from types import MappingProxyType
from typing import Callable, Final, Mapping, Optional, Sequence

from core.filesystem.space.hasher import SPC_BLAKE2B_DIGEST_SIZE
from core.filesystem.space.rules import (
    HashPolicy,
    SpaceSpec,
    SpcCompiledRuleSet,
    SpcControlPlaneRoots,
    SpcRuleItem,
    spc_check_space_uri_owner_boundary,
    spc_compute_rel_str,
    spc_extract_embedded_rule_uri,
    spc_is_foreign_yscb_subtree,
    spc_normalize_space_id,
    spc_sort_owner_keys,
)
from core.filesystem.vfs import KernelVfs
from core.foundation.dag import DagCycleError, DagNodeSpec, compile_dag
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.primitives import (
    IS_WINDOWS,
    HostPath,
    ModuleId,
    SemanticUri,
    SpaceId,
    SpacePath,
)

_BUILTIN_GITIGNORE_INCLUDE: Final[tuple[str, ...]] = (
    "yscb://.modules/",
    "yscb://.build/",
    "yscb://.mirror/",
    "yscb://.snapshots/",
    "yscb://.temp/",
    "yscb://.cache/",
    "yscb://config.local/",
    "yscb://storage.local/",
    "yscb://.venv/",
    "*.local.json",
    "__pycache__/",
    "*.pyc",
    "*.bak",
)

_BUILTIN_WORKSPACE_EXCLUDE: Final[tuple[str, ...]] = (
    "yscb://.modules/**",
    "yscb://.build/**",
    "yscb://.mirror/**",
    "yscb://.snapshots/**",
    "yscb://.temp/**",
    "yscb://.cache/**",
    "yscb://config.local/**",
    "yscb://storage.local/**",
    "yscb://.venv/**",
    ".git",
    ".svn",
    ".hg",
    ".DS_Store",
    "Thumbs.db",
    "__pycache__",
    "*.pyc",
    "*.pyo",
    "*.pyd",
    ".venv",
    "venv",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
)

_WILDCARD_INC_TOKENS: Final[frozenset[str]] = frozenset({"*", "**", "**/*"})

_FAST_HOST_ROOT_CONTROL_FILENAMES: Final[frozenset[str]] = frozenset(
    {"yscb.config.json", "yscb.config.local.json", "yscb.py", ".gitignore", ".yscbignore"}
)
_FAST_YSCB_PROTECTED_FIRST: Final[frozenset[str]] = frozenset(
    {
        ".modules",
        ".build",
        ".mirror",
        ".snapshots",
        ".temp",
        ".venv",
        ".yscbignore",
        "yscb.config.json",
        "yscb.config.local.json",
    }
)
_FAST_YSCB_PROTECTED_TWO_SEG: Final[frozenset[str]] = frozenset(
    {
        "config/core",
        "config.local/core",
        "storage/core",
        "storage.local/core",
        ".cache/core",
        ".cache/locks",
        ".cache/daemon",
        ".cache/wheels",
        "source/core",
    }
)
_COVERING_ISOLATION_SCHEMES: Final[frozenset[str]] = frozenset(
    {"config.local", "storage.local", "cache", "config", "storage", "module", "module.build", "module.source"}
)


@dataclass(frozen=True, slots=True)
class _SpcPathPrefix:
    """預計算 POSIX 絕對路徑前綴與正規化鍵，避免掃描熱路徑反覆呼叫 Path.relative_to()。Post-init Invariants：frozen 唯讀無 I/O。"""

    exact: str
    prefix: str
    prefix_len: int
    norm_exact: str
    norm_prefix: str
    depth: int


@dataclass(frozen=True, slots=True)
class _SpcFastControlRoots:
    """預計算控制面根路徑前綴表，供熱路徑零 Path.relative_to() 保留區判定。Post-init Invariants：frozen 唯讀無 I/O。"""

    yscb: Optional[_SpcPathPrefix]
    host: Optional[_SpcPathPrefix]
    proj: Optional[_SpcPathPrefix]
    proj_under_yscb: bool
    authorized_readonly_schemes: Mapping[str, frozenset[str]]


@dataclass(frozen=True, slots=True)
class SpcWalkEntry:
    """單次走訪入口之預計算不可變結構，供高速深度挑選與座標建構。Post-init Invariants：frozen 唯讀無 I/O。"""

    uri: SemanticUri
    host_path: HostPath
    prefix: _SpcPathPrefix
    name: str
    under_yscb: bool


@dataclass(frozen=True, slots=True)
class _SpcResolvedEntry:
    """編譯期入口綁定紀錄，封裝 SemanticUri、HostPath 與預計算前綴（越界或未掛載為 None）。Post-init Invariants：frozen 無鎖無開啟資源。"""

    uri: SemanticUri
    host_path: Optional[HostPath]
    prefix: Optional[_SpcPathPrefix] = None
    under_yscb: bool = False


@dataclass(frozen=True, slots=True)
class _SpcCompiledSpace:
    """單一 SpaceId 編譯產物，含生效 include/exclude、反向 presets 與正負 compose。Post-init Invariants：frozen 無 I/O 控制代碼。"""

    spec: SpaceSpec
    resolved_entries: tuple[_SpcResolvedEntry, ...]
    effective_include: tuple[SpcRuleItem, ...]
    effective_exclude: tuple[SpcRuleItem, ...]
    has_explicit_include: bool
    compiled_include: SpcCompiledRuleSet
    compiled_exclude: SpcCompiledRuleSet
    negated_presets: tuple[_SpcCompiledSpace, ...]
    pos_compose: tuple[SpaceId, ...]
    neg_compose: tuple[SpaceId, ...]


@dataclass(frozen=True, slots=True)
class SpcRawFileRecord:
    """未雜湊實體常規檔案探索紀錄，供 SpaceScanner 共享。Post-init Invariants：frozen 不可變，abs_path 非連結且 size_bytes/mtime_ns >= 0。"""

    rel_path: SpacePath
    abs_path: HostPath
    size_bytes: int
    mtime_ns: int


@dataclass(frozen=True, slots=True)
class SpcScanFileEntry:
    """SpaceScanner 專用輕量掃描紀錄（純字串路徑），避免對未變動檔重複配置 HostPath/SpacePath。Post-init Invariants：frozen 唯讀，路徑皆經驗證。"""

    rel_path: str
    abs_path: str
    size_bytes: int
    mtime_ns: int


@dataclass(frozen=True, slots=True)
class _SpcRegistrySnapshot:
    """SpaceRegistry 不可變全景快照，含拓樸規格、編譯映射、Blake2b 雜湊、控制根與預計算前綴。Post-init Invariants：由 _lock 保護切換，唯讀免釋放。"""

    ordered_specs: tuple[SpaceSpec, ...]
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace]
    config_hashes: Mapping[SpaceId, str]
    proj_root: Optional[HostPath]
    control_roots: SpcControlPlaneRoots
    dynamic_specs: tuple[SpaceSpec, ...]
    fast_roots: _SpcFastControlRoots
    pos_entry_prefixes: Mapping[SpaceId, tuple[_SpcPathPrefix, ...]]


def _build_builtin_specs() -> tuple[SpaceSpec, ...]:
    """無參數 -> 純記憶體建構 core/gitignore(watch=False) 與 core/workspace(watch=False) 基底規格，無鎖無 I/O -> 回傳雙元素 SpaceSpec tuple。"""
    project_root_uri = SemanticUri("project", "")
    return (
        SpaceSpec(
            space_id=SpaceId("core", "gitignore"),
            entries=(project_root_uri,),
            include=_BUILTIN_GITIGNORE_INCLUDE,
            exclude=(),
            watch=False,
            hash_policy=HashPolicy.ADAPTIVE,
            description="Built-in Git ignore space materialized into project://.gitignore.",
        ),
        SpaceSpec(
            space_id=SpaceId("core", "workspace"),
            entries=(project_root_uri,),
            include=("*",),
            exclude=_BUILTIN_WORKSPACE_EXCLUDE,
            watch=False,
            hash_policy=HashPolicy.ADAPTIVE,
            description="Built-in project workspace boundary space.",
        ),
    )


def _merge_two_specs_pass1(base: SpaceSpec, incoming: SpaceSpec) -> SpaceSpec:
    """接收同 SpaceId 基底與覆疊 SpaceSpec -> 記憶體保序去重合併清單、萬用字元收斂 ('*',) 並強制 gitignore/readonly watch=False -> 回傳新 SpaceSpec。"""
    merged_entries: list[SemanticUri] = list(base.entries)
    for ent in incoming.entries:
        if ent not in merged_entries:
            merged_entries.append(ent)
    merged_exclude: list[str] = list(base.exclude)
    for exc in incoming.exclude:
        if exc not in merged_exclude:
            merged_exclude.append(exc)
    merged_presets: list[str] = list(base.presets)
    for pre in incoming.presets:
        if pre not in merged_presets:
            merged_presets.append(pre)
    merged_compose: list[str] = list(base.compose)
    for comp in incoming.compose:
        if comp not in merged_compose:
            merged_compose.append(comp)
    combined_inc: list[str] = []
    for inc in (*base.include, *incoming.include):
        if inc not in combined_inc:
            combined_inc.append(inc)
    final_include: tuple[str, ...] = (
        ("*",) if (combined_inc and any(tok in _WILDCARD_INC_TOKENS for tok in combined_inc)) else tuple(combined_inc)
    )
    eff_desc = incoming.description if incoming.description else base.description
    eff_watch = False if base.space_id.name in ("gitignore", "readonly") else incoming.watch
    return SpaceSpec(
        space_id=base.space_id,
        entries=tuple(merged_entries),
        include=final_include,
        exclude=tuple(merged_exclude),
        presets=tuple(merged_presets),
        compose=tuple(merged_compose),
        watch=eff_watch,
        hash_policy=incoming.hash_policy,
        description=eff_desc,
    )


def _freeze_auth_readonly_schemes(
    raw: Optional[Mapping[str, frozenset[str]]],
) -> Mapping[str, frozenset[str]]:
    """將可選唯讀授權表正規化為唯讀 MappingProxyType。"""
    if not raw:
        return MappingProxyType({})
    return MappingProxyType({str(k): frozenset(v) for k, v in raw.items()})


def _bind_space_uri_for_owner(uri: SemanticUri, owner: str) -> tuple[Optional[SemanticUri], Optional[str]]:
    """接收 SemanticUri 與空間 owner（零 I/O）-> 若含 '@/' 佔位符則驗證非空非 project 並綁定 ModuleId(owner) -> 回傳 (bound_uri, err_msg)。"""
    if not uri.uses_module_placeholder:
        return (uri, None)
    if not owner or owner == "project":
        return (None, f"Space owner '{owner or 'project'}' cannot use '@/' module placeholder in '{uri}'.")
    try:
        return (uri.bind_module(ModuleId(owner)), None)
    except ValueError as exc:
        return (None, str(exc))


def _audit_and_bind_space_uri(
    uri: SemanticUri,
    owner: str,
    *,
    is_readonly_space: bool,
    vfs: Optional[KernelVfs] = None,
    authorized_schemes: frozenset[str] = frozenset(),
) -> tuple[Optional[str], Optional[SemanticUri], Optional[HostPath]]:
    """接收 SemanticUri、owner 與可選 KernelVfs -> 單次完成靜態邊界檢查、'@/' 綁定與終端／覆蓋掛載隔離區審計 -> 回傳 (err_msg, bound_uri, resolved_hp)。"""
    direct = spc_check_space_uri_owner_boundary(
        uri, owner, is_readonly_space=is_readonly_space, authorized_schemes=authorized_schemes
    )
    if direct is not None:
        return (direct, None, None)
    bound, bind_err = _bind_space_uri_for_owner(uri, owner)
    if bind_err is not None or bound is None:
        return (bind_err, None, None)
    if owner == "core" or vfs is None:
        return (None, bound, None)
    mt = vfs.mount_table
    try:
        term_uri = vfs.resolve_terminal_uri(bound)
    except YscbError:
        return (None, bound, None)
    term_err = spc_check_space_uri_owner_boundary(
        term_uri, owner, is_readonly_space=is_readonly_space, authorized_schemes=authorized_schemes
    )
    if term_err is not None:
        return (term_err, None, None)
    try:
        hp = vfs.try_get_physical_path(bound)
    except YscbError:
        hp = None
    if hp is not None:
        for cov_scheme, cov_uri in mt.iter_covering_mounts(hp):
            if cov_scheme in _COVERING_ISOLATION_SCHEMES:
                cov_err = spc_check_space_uri_owner_boundary(
                    cov_uri, owner, is_readonly_space=is_readonly_space, authorized_schemes=authorized_schemes
                )
                if cov_err is not None:
                    return (cov_err, None, None)
    return (None, bound, hp)


def _check_space_uri_owner_boundary(
    uri: SemanticUri,
    owner: str,
    *,
    is_readonly_space: bool,
    vfs: Optional[KernelVfs] = None,
    authorized_schemes: frozenset[str] = frozenset(),
) -> Optional[str]:
    """接收 SemanticUri、owner 與可選 KernelVfs -> 委派 _audit_and_bind_space_uri 執行跨模組邊界與覆蓋掛載審計 -> 合法回傳 None，越界回傳錯誤字串。"""
    err, _bound, _hp = _audit_and_bind_space_uri(
        uri, owner, is_readonly_space=is_readonly_space, vfs=vfs, authorized_schemes=authorized_schemes
    )
    return err


def _resolve_uri_safe(
    vfs: KernelVfs,
    uri: SemanticUri,
    owner: str,
    *,
    is_readonly_space: bool = False,
    authorized_schemes: frozenset[str] = frozenset(),
    cache: Optional[dict[tuple[str, str, bool, frozenset[str]], Optional[HostPath]]] = None,
) -> Optional[HostPath]:
    """接收 KernelVfs、SemanticUri 與 owner -> 經 _audit_and_bind_space_uri 單次綁定與審計（可選複用單次編譯快取）-> 回傳 HostPath 或 None。"""
    cache_key: Optional[tuple[str, str, bool, frozenset[str]]] = None
    if cache is not None:
        cache_key = (str(uri), owner, is_readonly_space, authorized_schemes)
        if cache_key in cache:
            return cache[cache_key]
    err, bound, audited_hp = _audit_and_bind_space_uri(
        uri, owner, is_readonly_space=is_readonly_space, vfs=vfs, authorized_schemes=authorized_schemes
    )
    if err is not None or bound is None:
        res: Optional[HostPath] = None
    elif audited_hp is not None:
        res = audited_hp
    else:
        try:
            res = vfs.mount_table.resolve_physical(bound)
        except YscbError:
            res = None
    if cache is not None and cache_key is not None:
        cache[cache_key] = res
    return res


def _make_path_prefix(hp: HostPath) -> _SpcPathPrefix:
    """將 HostPath 轉為預計算 _SpcPathPrefix 供熱路徑零 Path.relative_to() 運算，無 I/O -> 回傳 _SpcPathPrefix。"""
    raw = hp.path.as_posix()
    exact = raw
    prefix = raw if raw.endswith("/") else f"{raw}/"
    norm_exact = os.path.normcase(exact).replace("\\", "/") if IS_WINDOWS else exact
    norm_prefix = os.path.normcase(prefix).replace("\\", "/") if IS_WINDOWS else prefix
    return _SpcPathPrefix(
        exact=exact,
        prefix=prefix,
        prefix_len=len(prefix),
        norm_exact=norm_exact,
        norm_prefix=norm_prefix,
        depth=len(hp.path.parts),
    )


def _rel_posix_from_prefix(target_posix: str, target_norm: str, base: _SpcPathPrefix) -> Optional[str]:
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


def _build_fast_control_roots(control_roots: SpcControlPlaneRoots) -> _SpcFastControlRoots:
    """由 SpcControlPlaneRoots 預計算 _SpcFastControlRoots 前綴表，無 I/O -> 回傳 _SpcFastControlRoots。"""
    yscb_pfx = _make_path_prefix(control_roots.yscb_root) if control_roots.yscb_root is not None else None
    host_pfx = _make_path_prefix(control_roots.host_dir) if control_roots.host_dir is not None else None
    proj_pfx = _make_path_prefix(control_roots.proj_root) if control_roots.proj_root is not None else None
    proj_under_yscb = bool(
        yscb_pfx is not None
        and proj_pfx is not None
        and _rel_posix_from_prefix(proj_pfx.exact, proj_pfx.norm_exact, yscb_pfx) is not None
    )
    return _SpcFastControlRoots(
        yscb=yscb_pfx,
        host=host_pfx,
        proj=proj_pfx,
        proj_under_yscb=proj_under_yscb,
        authorized_readonly_schemes=control_roots.authorized_readonly_schemes,
    )


def spc_fast_is_control_plane_reserved(
    cand_posix: str,
    cand_norm: str,
    cand_name: str,
    roots: _SpcFastControlRoots,
    *,
    entry_under_yscb: bool,
    owner: Optional[str],
    is_readonly_space: bool,
    allow_source_core_read: bool = False,
) -> bool:
    """以預計算字串前綴判定候選路徑是否屬控制面保留區（等價 spc_is_control_plane_reserved_path），無 I/O -> 回傳 bool。"""
    if roots.yscb is not None:
        rel_yscb = _rel_posix_from_prefix(cand_posix, cand_norm, roots.yscb)
        if rel_yscb is not None:
            is_flat_or_sub_proj = bool(
                roots.proj_under_yscb
                and roots.proj is not None
                and _rel_posix_from_prefix(cand_posix, cand_norm, roots.proj) is not None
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
            if norm_first.startswith((".staging_", ".tmp_")) or norm_first in _FAST_YSCB_PROTECTED_FIRST:
                return True
            if slash_idx != -1:
                rest_rel = norm_rel[slash_idx + 1 :]
                slash2 = rest_rel.find("/")
                norm_second = rest_rel if slash2 == -1 else rest_rel[:slash2]
                two_seg = f"{norm_first}/{norm_second}"
                if two_seg in _FAST_YSCB_PROTECTED_TWO_SEG:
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
        rel_host = _rel_posix_from_prefix(cand_posix, cand_norm, roots.host)
        if rel_host:
            if "/" not in rel_host and name_nc in _FAST_HOST_ROOT_CONTROL_FILENAMES:
                return True
            host_chk = rel_host.lower() if IS_WINDOWS else rel_host
            if ".git" in host_chk and any(seg == ".git" for seg in host_chk.split("/") if seg):
                return True
    if roots.proj is not None:
        rel_proj = _rel_posix_from_prefix(cand_posix, cand_norm, roots.proj)
        if rel_proj:
            if "/" not in rel_proj and name_nc == ".gitignore":
                return True
            if roots.proj != roots.host:
                proj_chk = rel_proj.lower() if IS_WINDOWS else rel_proj
                if ".git" in proj_chk and any(seg == ".git" for seg in proj_chk.split("/") if seg):
                    return True
    return False


def _build_pos_entry_prefixes_map(
    ordered_ids: Sequence[SpaceId],
    compiled_map: Mapping[SpaceId, _SpcCompiledSpace],
) -> dict[SpaceId, tuple[_SpcPathPrefix, ...]]:
    """為每個空間預計算自身與遞迴 pos_compose 閉包之去重實體入口前綴，供 match_path 與 readonly 快速剪枝。"""
    out: dict[SpaceId, tuple[_SpcPathPrefix, ...]] = {}
    for root_sid in ordered_ids:
        seen_sids: set[SpaceId] = set()
        seen_norms: set[str] = set()
        pfxs: list[_SpcPathPrefix] = []
        stack: list[SpaceId] = [root_sid]
        while stack:
            cur_id = stack.pop()
            if cur_id in seen_sids:
                continue
            seen_sids.add(cur_id)
            cur_comp = compiled_map[cur_id]
            for res_ent in cur_comp.resolved_entries:
                ent_pfx = res_ent.prefix
                if ent_pfx is not None and ent_pfx.norm_exact not in seen_norms:
                    seen_norms.add(ent_pfx.norm_exact)
                    pfxs.append(ent_pfx)
            stack.extend(cur_comp.pos_compose)
        out[root_sid] = tuple(pfxs)
    return out


def spc_target_norm_for_fast_prefix(target_hp: HostPath) -> str:
    """取得供 _SpcPathPrefix 比對用之正規化 POSIX 路徑字串（POSIX 直接複用 comparison_key 零配置）。"""
    if IS_WINDOWS:
        return os.path.normcase(target_hp.path.as_posix()).replace("\\", "/")
    return target_hp.comparison_key


def spc_target_under_any_prefix(target_norm: str, prefixes: tuple[_SpcPathPrefix, ...]) -> bool:
    """純記憶體前綴檢查 target_norm 是否落於任一空間正向入口子樹內（零 I/O）。"""
    for pfx in prefixes:
        if target_norm == pfx.norm_exact or target_norm.startswith(pfx.norm_prefix):
            return True
    return False


def _resolve_rule_uri_hash_token(
    vfs: Optional[KernelVfs],
    raw_pattern: str,
    owner: str,
    *,
    is_readonly_space: bool,
    authorized_schemes: frozenset[str] = frozenset(),
    uri_cache: Optional[dict[tuple[str, str, bool, frozenset[str]], Optional[HostPath]]] = None,
) -> Optional[str]:
    """接收可選 KernelVfs、規則字串與 owner -> 抽內嵌 URI 經 _resolve_uri_safe 轉 comparison_key 或 unresolved，無寫入 -> 回傳字串或 None。"""
    if vfs is None:
        return None
    try:
        emb_u = spc_extract_embedded_rule_uri(raw_pattern)
    except ValueError:
        return None
    if emb_u is None:
        return None
    resolved_hp = _resolve_uri_safe(
        vfs,
        emb_u,
        owner,
        is_readonly_space=is_readonly_space,
        authorized_schemes=authorized_schemes,
        cache=uri_cache,
    )
    return resolved_hp.comparison_key if resolved_hp is not None else f"unresolved:{emb_u}"


def _compute_single_config_hash(
    root_id: SpaceId,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    vfs: Optional[KernelVfs] = None,
    *,
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
    uri_cache: Optional[dict[tuple[str, str, bool, frozenset[str]], Optional[HostPath]]] = None,
    dep_payload_cache: Optional[dict[SpaceId, bytes]] = None,
) -> str:
    """接收 root_id、編譯映射與可選 KernelVfs -> DFS 收集 compose/negated_presets 閉包並排序計算 Blake2b，無磁碟 I/O -> 回傳 hex，缺鍵拋 KeyError。"""
    auth_map = authorized_readonly_schemes or {}
    visited: set[SpaceId] = set()
    stack: list[SpaceId] = [root_id]
    while stack:
        cur_id = stack.pop()
        if cur_id in visited:
            continue
        visited.add(cur_id)
        comp = compiled_by_id[cur_id]
        stack.extend(comp.pos_compose)
        stack.extend(comp.neg_compose)
        for neg_p in comp.negated_presets:
            stack.append(neg_p.spec.space_id)

    hasher = hashlib.blake2b(digest_size=SPC_BLAKE2B_DIGEST_SIZE)
    for dep_id in sorted(visited, key=str):
        cached_b = dep_payload_cache.get(dep_id) if dep_payload_cache is not None else None
        if cached_b is not None:
            hasher.update(cached_b)
            continue
        comp = compiled_by_id[dep_id]
        dep_is_ro = dep_id.name == "readonly"
        dep_auth = auth_map.get(dep_id.owner, frozenset()) if dep_is_ro else frozenset()
        payload = {
            "space_id": str(dep_id),
            "entries": [
                [str(re_item.uri), re_item.host_path.comparison_key if re_item.host_path is not None else None]
                for re_item in comp.resolved_entries
            ],
            "effective_include": [
                [
                    r.raw_pattern,
                    str(r.source_space),
                    _resolve_rule_uri_hash_token(
                        vfs,
                        r.raw_pattern,
                        dep_id.owner,
                        is_readonly_space=dep_is_ro,
                        authorized_schemes=dep_auth,
                        uri_cache=uri_cache,
                    ),
                ]
                for r in comp.effective_include
            ],
            "effective_exclude": [
                [
                    r.raw_pattern,
                    str(r.source_space),
                    _resolve_rule_uri_hash_token(
                        vfs,
                        r.raw_pattern,
                        dep_id.owner,
                        is_readonly_space=dep_is_ro,
                        authorized_schemes=dep_auth,
                        uri_cache=uri_cache,
                    ),
                ]
                for r in comp.effective_exclude
            ],
            "negated_presets": [str(np.spec.space_id) for np in comp.negated_presets],
            "pos_compose": [str(cid) for cid in comp.pos_compose],
            "neg_compose": [str(cid) for cid in comp.neg_compose],
            "hash_policy": comp.spec.hash_policy.value,
            "watch": comp.spec.watch,
        }
        encoded = json.dumps(payload, sort_keys=True).encode("utf-8")
        if dep_payload_cache is not None:
            dep_payload_cache[dep_id] = encoded
        hasher.update(encoded)
    return hasher.hexdigest()


def spc_extract_space_dep_closure(
    root_sid: SpaceId,
    static_specs: Sequence[SpaceSpec],
    dyn_specs: Sequence[SpaceSpec],
) -> Optional[tuple[tuple[SpaceSpec, ...], tuple[SpaceSpec, ...]]]:
    """接收 root_sid 與靜動態規格 -> 純記憶體模擬 Pass1 合併並追蹤 presets/compose（含無主空間）最小閉包，無 I/O -> 回傳 (sub_static, sub_dyn) 或 None。"""
    merged: dict[SpaceId, SpaceSpec] = {}
    for layer_sp in (*_build_builtin_specs(), *static_specs, *dyn_specs):
        if not isinstance(layer_sp, SpaceSpec):
            continue
        existing = merged.get(layer_sp.space_id)
        merged[layer_sp.space_id] = (
            _merge_two_specs_pass1(existing, layer_sp) if existing is not None else layer_sp
        )
    if root_sid not in merged:
        return None
    needed: set[SpaceId] = set()
    stack: list[SpaceId] = [root_sid]
    while stack:
        cur_id = stack.pop()
        if cur_id in needed:
            continue
        cur_sp = merged.get(cur_id)
        if cur_sp is None:
            return None
        needed.add(cur_id)
        for raw_ref in (*cur_sp.presets, *cur_sp.compose):
            body = raw_ref[1:].strip() if raw_ref.startswith("!") else raw_ref
            parsed_ref = spc_normalize_space_id(body)
            if parsed_ref is None:
                return None
            if parsed_ref.owner == "":
                matched_any = False
                for cand_id in merged:
                    if (cand_id.owner != "" and cand_id.name == parsed_ref.name) or cand_id == parsed_ref:
                        matched_any = True
                        stack.append(cand_id)
                if not matched_any and parsed_ref.name != "readonly":
                    return None
            else:
                if parsed_ref not in merged:
                    return None
                stack.append(parsed_ref)
    sub_static = tuple(sp for sp in static_specs if sp.space_id in needed)
    sub_dyn = tuple(sp for sp in dyn_specs if sp.space_id in needed)
    return (sub_static, sub_dyn)


def spc_compile_all_spaces(
    vfs: KernelVfs,
    static_specs: Sequence[SpaceSpec],
    dynamic_specs: Sequence[SpaceSpec],
    overlay_specs: Sequence[SpaceSpec],
    *,
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
) -> _SpcRegistrySnapshot:
    """接收 KernelVfs 與三層規格 -> 執行 Pass1 合併與無主合成、Pass2 DAG 無環編譯、readonly 越界審計與雜湊 -> 回傳快照，非法或成環拋 ValueError/YscbError。"""
    frozen_auth = _freeze_auth_readonly_schemes(authorized_readonly_schemes)
    merged_by_id: dict[SpaceId, SpaceSpec] = {}
    # Why: Pass 1 先依四層優先序同名疊加並合成無主空間（workspace/readonly），確保 Pass 2 展開跨層 presets/compose 前向引用時目標已就緒。
    for layer_spec in (*_build_builtin_specs(), *static_specs, *dynamic_specs, *overlay_specs):
        if not isinstance(layer_spec, SpaceSpec):
            raise ValueError(f"Expected SpaceSpec, got {layer_spec!r}")
        existing = merged_by_id.get(layer_spec.space_id)
        merged_by_id[layer_spec.space_id] = (
            layer_spec if existing is None else _merge_two_specs_pass1(existing, layer_spec)
        )

    owners_by_name: dict[str, list[str]] = {}
    all_names: set[str] = {"readonly"}
    present_owners = spc_sort_owner_keys([sid.owner for sid in merged_by_id if sid.owner != ""])
    for owner in present_owners:
        owner_names = sorted(sid.name for sid in merged_by_id if sid.owner == owner)
        for name in owner_names:
            all_names.add(name)
            owners_by_name.setdefault(name, []).append(owner)
    for sid in list(merged_by_id.keys()):
        if sid.owner == "":
            all_names.add(sid.name)

    for short_name in sorted(all_names):
        synth_id = SpaceId("", short_name)
        member_owners = owners_by_name.get(short_name, [])
        compose_members = tuple(f"{o}/{short_name}" for o in member_owners)
        default_watch = False if short_name in ("gitignore", "readonly") else True
        any_watch = (
            any(merged_by_id[SpaceId(o, short_name)].watch for o in member_owners)
            if member_owners
            else default_watch
        )
        member_policies = {merged_by_id[SpaceId(o, short_name)].hash_policy for o in member_owners}
        synth_policy = next(iter(member_policies)) if len(member_policies) == 1 else HashPolicy.ADAPTIVE
        synth_base = SpaceSpec(
            space_id=synth_id,
            entries=(),
            include=(),
            exclude=(),
            presets=(),
            compose=compose_members,
            watch=any_watch,
            hash_policy=synth_policy,
            description=f"Synthesized union space for '{short_name}'.",
        )
        explicit_synth = merged_by_id.get(synth_id)
        merged_by_id[synth_id] = (
            _merge_two_specs_pass1(synth_base, explicit_synth) if explicit_synth is not None else synth_base
        )

    proj_root = _resolve_uri_safe(vfs, SemanticUri("project", ""), "")
    control_roots = SpcControlPlaneRoots(
        yscb_root=_resolve_uri_safe(vfs, SemanticUri("yscb", ""), "core"),
        host_dir=_resolve_uri_safe(vfs, SemanticUri("yscb.host", ""), "core"),
        proj_root=proj_root,
        authorized_readonly_schemes=frozen_auth,
    )
    fast_roots = _build_fast_control_roots(control_roots)

    compiled_map: dict[SpaceId, _SpcCompiledSpace] = {}

    def _resolve_preset_targets(ref_body: str) -> tuple[SpaceId, ...]:
        parsed = spc_normalize_space_id(ref_body)
        if parsed is None:
            raise YscbError(ErrorCode.SPACE_NOT_FOUND, f"Invalid or unknown preset reference '{ref_body}'.")
        if parsed.owner == "":
            member_ids = [SpaceId(o, parsed.name) for o in owners_by_name.get(parsed.name, [])]
            explicit_synth_spec = merged_by_id.get(parsed)
            if explicit_synth_spec is not None and (
                explicit_synth_spec.include or explicit_synth_spec.exclude or explicit_synth_spec.presets
            ):
                member_ids.append(parsed)
            if member_ids:
                return tuple(member_ids)
            if parsed in merged_by_id:
                return (parsed,)
            raise YscbError(ErrorCode.SPACE_NOT_FOUND, f"Referenced preset space '{ref_body}' does not exist.")
        if parsed not in merged_by_id:
            raise YscbError(ErrorCode.SPACE_NOT_FOUND, f"Referenced preset space '{ref_body}' does not exist.")
        return (parsed,)

    ordered_ids: list[SpaceId] = []
    for owner in present_owners:
        for name in sorted(s.name for s in merged_by_id if s.owner == owner):
            ordered_ids.append(SpaceId(owner, name))
    for synth_name in sorted(s.name for s in merged_by_id if s.owner == ""):
        ordered_ids.append(SpaceId("", synth_name))

    # Why: presets 屬規則層繼承（含 !preset 豁免），先解析目標確認 SPACE_NOT_FOUND，再委派 compile_dag 檢環並依無環拓撲序展開規則。
    resolved_presets_by_id: dict[SpaceId, tuple[tuple[bool, tuple[SpaceId, ...]], ...]] = {}
    preset_dag_nodes: list[DagNodeSpec[SpaceId]] = []
    for sid in ordered_ids:
        spec = merged_by_id[sid]
        parsed_entries: list[tuple[bool, tuple[SpaceId, ...]]] = []
        after_targets: list[SpaceId] = []
        for raw_pre in spec.presets:
            is_neg = raw_pre.startswith("!")
            ref_body = raw_pre[1:].strip() if is_neg else raw_pre
            targets = _resolve_preset_targets(ref_body)
            parsed_entries.append((is_neg, targets))
            after_targets.extend(targets)
        resolved_presets_by_id[sid] = tuple(parsed_entries)
        preset_dag_nodes.append(DagNodeSpec(id=sid, after=tuple(after_targets)))

    try:
        preset_dag = compile_dag(preset_dag_nodes, key_fn=str, missing_target="error", on_cycle="error")
    except DagCycleError as exc:
        chain = " -> ".join(str(x) for x in exc.cycle)
        raise YscbError(
            ErrorCode.SPACE_CYCLE,
            f"Circular preset reference detected in logical spaces: {chain}",
            remediation="Break the cyclic 'presets' reference chain across SpaceSpec definitions.",
        ) from exc

    uri_resolve_cache: dict[tuple[str, str, bool, frozenset[str]], Optional[HostPath]] = {}

    def _compile_space_ordered(sid: SpaceId) -> _SpcCompiledSpace:
        spec = merged_by_id[sid]

        preset_non_wild_inc: list[SpcRuleItem] = []
        preset_wild_inc: Optional[SpcRuleItem] = None
        eff_exc: list[SpcRuleItem] = []
        neg_presets: list[_SpcCompiledSpace] = []

        for is_neg, targets in resolved_presets_by_id[sid]:
            for t_id in targets:
                t_comp = compiled_map[t_id]
                if is_neg:
                    if all(existing.spec.space_id != t_comp.spec.space_id for existing in neg_presets):
                        neg_presets.append(t_comp)
                else:
                    if t_comp.has_explicit_include:
                        for inc_it in t_comp.effective_include:
                            orig_src = inc_it.source_space
                            if inc_it.raw_pattern in _WILDCARD_INC_TOKENS:
                                if preset_wild_inc is None:
                                    preset_wild_inc = SpcRuleItem("*", orig_src)
                            else:
                                cand_it = SpcRuleItem(inc_it.raw_pattern, orig_src)
                                if cand_it not in preset_non_wild_inc:
                                    preset_non_wild_inc.append(cand_it)
                    for exc_it in t_comp.effective_exclude:
                        cand_ex = SpcRuleItem(exc_it.raw_pattern, exc_it.source_space)
                        if cand_ex not in eff_exc:
                            eff_exc.append(cand_ex)
                    for child_neg in t_comp.negated_presets:
                        if all(existing.spec.space_id != child_neg.spec.space_id for existing in neg_presets):
                            neg_presets.append(child_neg)

        own_has_wild = any(p in _WILDCARD_INC_TOKENS for p in spec.include)
        has_explicit_inc = bool(spec.include) or bool(preset_non_wild_inc) or (preset_wild_inc is not None)
        eff_inc: list[SpcRuleItem] = []

        if own_has_wild:
            eff_inc = [SpcRuleItem("*", sid)]
        else:
            eff_inc.extend(preset_non_wild_inc)
            for own_pat in spec.include:
                cand_own = SpcRuleItem(own_pat, sid)
                if cand_own not in eff_inc:
                    eff_inc.append(cand_own)
            if not eff_inc and preset_wild_inc is not None:
                eff_inc.append(preset_wild_inc)
            if not eff_inc and sid.name != "gitignore":
                eff_inc.append(SpcRuleItem("*", sid))

        for own_exc in spec.exclude:
            cand_exc = SpcRuleItem(own_exc, sid)
            if cand_exc not in eff_exc:
                eff_exc.append(cand_exc)

        pos_comp: list[SpaceId] = []
        neg_comp: list[SpaceId] = []
        for raw_comp in spec.compose:
            is_neg_c = raw_comp.startswith("!")
            comp_body = raw_comp[1:].strip() if is_neg_c else raw_comp
            comp_id = spc_normalize_space_id(comp_body)
            if comp_id is None or comp_id not in merged_by_id:
                raise YscbError(
                    ErrorCode.SPACE_NOT_FOUND,
                    f"Referenced compose space '{comp_body}' in '{sid}' does not exist.",
                )
            bucket = neg_comp if is_neg_c else pos_comp
            if comp_id not in bucket:
                bucket.append(comp_id)

        is_ro_space = sid.name == "readonly"
        sp_auth = frozen_auth.get(sid.owner, frozenset()) if is_ro_space else frozenset()
        resolved_ent_list: list[_SpcResolvedEntry] = []
        for ent_u in spec.entries:
            ent_hp = _resolve_uri_safe(
                vfs, ent_u, sid.owner, is_readonly_space=is_ro_space, authorized_schemes=sp_auth, cache=uri_resolve_cache
            )
            if ent_hp is not None:
                ent_pfx = _make_path_prefix(ent_hp)
                ent_under_yscb = bool(
                    fast_roots.yscb is not None
                    and _rel_posix_from_prefix(ent_pfx.exact, ent_pfx.norm_exact, fast_roots.yscb) is not None
                )
            else:
                ent_pfx = None
                ent_under_yscb = False
            resolved_ent_list.append(
                _SpcResolvedEntry(uri=ent_u, host_path=ent_hp, prefix=ent_pfx, under_yscb=ent_under_yscb)
            )
        resolved_ents = tuple(resolved_ent_list)
        space_uri_resolver: Callable[[SemanticUri, str], Optional[HostPath]] = (
            lambda u, o, _ro=is_ro_space, _a=sp_auth: _resolve_uri_safe(
                vfs, u, o, is_readonly_space=_ro, authorized_schemes=_a, cache=uri_resolve_cache
            )
        )
        comp_inc_set = SpcCompiledRuleSet(eff_inc, owner=sid.owner, uri_resolver=space_uri_resolver)
        comp_exc_set = SpcCompiledRuleSet(eff_exc, owner=sid.owner, uri_resolver=space_uri_resolver)
        built = _SpcCompiledSpace(
            spec=spec,
            resolved_entries=resolved_ents,
            effective_include=tuple(eff_inc),
            effective_exclude=tuple(eff_exc),
            has_explicit_include=has_explicit_inc,
            compiled_include=comp_inc_set,
            compiled_exclude=comp_exc_set,
            negated_presets=tuple(neg_presets),
            pos_compose=tuple(pos_comp),
            neg_compose=tuple(neg_comp),
        )
        compiled_map[sid] = built
        return built

    for sid in preset_dag.order:
        _compile_space_ordered(sid)

    compose_dag_nodes = tuple(
        DagNodeSpec(
            id=sid,
            after=(*compiled_map[sid].pos_compose, *compiled_map[sid].neg_compose),
        )
        for sid in ordered_ids
    )
    try:
        compile_dag(compose_dag_nodes, key_fn=str, missing_target="error", on_cycle="error")
    except DagCycleError as exc:
        chain = " -> ".join(str(x) for x in exc.cycle)
        raise YscbError(
            ErrorCode.SPACE_CYCLE,
            f"Circular compose reference detected in logical spaces: {chain}",
            remediation="Break the cyclic 'compose' reference chain across SpaceSpec definitions.",
        ) from exc

    # Why: 非 core 模組 readonly 空間驅動 VFS 寫入攔截，須於編譯期遞迴審計 pos_compose 閉包與規則內嵌 URI，防組合他方空間越權鎖檔。
    def _audit_readonly_compose_closure(ro_sid: SpaceId) -> None:
        ro_owner = ro_sid.owner
        ro_auth = frozen_auth.get(ro_owner, frozenset())
        visited_ro: set[SpaceId] = set()
        stack_ro: list[SpaceId] = [ro_sid]
        while stack_ro:
            cur_id = stack_ro.pop()
            if cur_id in visited_ro:
                continue
            visited_ro.add(cur_id)
            if cur_id != ro_sid and cur_id.owner != ro_owner:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Non-core readonly space '{ro_sid}' cannot compose foreign or core space '{cur_id}'.",
                )
            cur_comp = compiled_map[cur_id]
            for ent_u in cur_comp.spec.entries:
                v_msg = _check_space_uri_owner_boundary(
                    ent_u, ro_owner, is_readonly_space=True, vfs=vfs, authorized_schemes=ro_auth
                )
                if v_msg is not None:
                    raise YscbError(ErrorCode.ACCESS_DENIED, v_msg)
            for r_it in (*cur_comp.effective_include, *cur_comp.effective_exclude):
                try:
                    emb_u = spc_extract_embedded_rule_uri(r_it.raw_pattern)
                except ValueError as exc:
                    raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid embedded URI in '{cur_id}': {exc}") from exc
                if emb_u is not None:
                    rv_msg = _check_space_uri_owner_boundary(
                        emb_u, ro_owner, is_readonly_space=True, vfs=vfs, authorized_schemes=ro_auth
                    )
                    if rv_msg is not None:
                        raise YscbError(ErrorCode.ACCESS_DENIED, rv_msg)
            for child_c in cur_comp.pos_compose:
                stack_ro.append(child_c)

    for sid in ordered_ids:
        if sid.name == "readonly" and sid.owner not in ("", "core"):
            _audit_readonly_compose_closure(sid)

    cfg_hashes: dict[SpaceId, str] = {}
    dep_payload_cache: dict[SpaceId, bytes] = {}
    for sid in ordered_ids:
        cfg_hashes[sid] = _compute_single_config_hash(
            sid,
            compiled_map,
            vfs,
            authorized_readonly_schemes=frozen_auth,
            uri_cache=uri_resolve_cache,
            dep_payload_cache=dep_payload_cache,
        )

    pos_entry_prefixes = _build_pos_entry_prefixes_map(ordered_ids, compiled_map)
    return _SpcRegistrySnapshot(
        ordered_specs=tuple(compiled_map[sid].spec for sid in ordered_ids),
        compiled_by_id=compiled_map,
        config_hashes=cfg_hashes,
        proj_root=proj_root,
        control_roots=control_roots,
        dynamic_specs=tuple(dynamic_specs),
        fast_roots=fast_roots,
        pos_entry_prefixes=pos_entry_prefixes,
    )
