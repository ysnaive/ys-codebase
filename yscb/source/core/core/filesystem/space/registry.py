"""邏輯檔案空間四層兩階段編譯器、動態空間持久化與目錄剪枝探索註冊表。
負責合併 builtin/static/dynamic/overlay SpaceSpec、展開 presets/compose DAG 與剪枝掃描；不負責快照提交或檔案讀寫。
信任邊界：公開入口視字串與動態規則為不可信輸入並強制正規化與邊界審計；內部輔助假設 foundation 值物件已驗證。
並發與鎖序：RLock 保護不可變 _SpcRegistrySnapshot 原子切換；寫入遵循 self._lock -> ModuleDatabase.write_transaction。
跨平台 I/O 不變量：stat/scandir 與雜湊均於鎖外執行，拒 symlink/reparse，Windows 下以 normcase 對齊 SpacePath。
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import sqlite3
import hashlib
import json
import os
from pathlib import Path
import stat
import threading
import time
from types import MappingProxyType
from typing import Callable, ClassVar, Final, Iterator, Mapping, Optional, Sequence
import weakref

from core.filesystem.fs import IGNORED_FS_PREFIXES, has_symlink_raw_path, is_atomic_staging_filename, is_symlink_or_reparse
from core.filesystem.space.hasher import SPC_BLAKE2B_DIGEST_SIZE, spc_compute_file_hash
from core.filesystem.space.rules import (
    HashPolicy,
    SpaceFileEntry,
    SpaceMatchExplain,
    SpaceSpec,
    SpcCandidateCoords,
    SpcCompiledRuleSet,
    SpcControlPlaneRoots,
    SpcRuleItem,
    spc_build_candidate_coords,
    spc_check_space_uri_owner_boundary,
    spc_compute_rel_str,
    spc_extract_embedded_rule_uri,
    spc_is_control_plane_reserved_path,
    spc_is_foreign_yscb_subtree,
    spc_normalize_space_id,
    spc_sort_owner_keys,
)
from core.filesystem.storage import ModuleDatabase, WriteTransaction
from core.filesystem.vfs import KernelVfs
from core.foundation.codec import DataclassCodec
from core.foundation.dag import DagCycleError, DagNodeSpec, compile_dag
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.observability import CancellationToken
from core.foundation.primitives import (
    IS_WINDOWS,
    HostPath,
    ModuleId,
    SemanticUri,
    SpaceId,
    SpacePath,
    compile_posix_glob_matcher,
    is_valid_relative_segment,
    make_trusted_host_path,
    make_trusted_space_path,
    require_pure_str,
    strict_parse_json_object,
)

_SPACE_REQUIRED_TABLES: Final[frozenset[str]] = frozenset(
    {
        "dynamic_spaces",
        "space_snapshots",
        "space_files",
        "space_change_log",
        "consumer_cursors",
    }
)

_SPACE_DDL_STATEMENTS: Final[tuple[str, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS dynamic_spaces (
        owner TEXT NOT NULL,
        name TEXT NOT NULL,
        spec_json TEXT NOT NULL,
        updated_at_ns INTEGER NOT NULL,
        PRIMARY KEY (owner, name)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS space_snapshots (
        target_key TEXT PRIMARY KEY,
        generation INTEGER NOT NULL,
        config_hash TEXT NOT NULL,
        merkle_root TEXT NOT NULL,
        file_count INTEGER NOT NULL,
        updated_at_ns INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS space_files (
        target_key TEXT NOT NULL,
        rel_path TEXT NOT NULL,
        abs_path TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        mtime_ns INTEGER NOT NULL,
        content_hash TEXT NOT NULL,
        updated_gen INTEGER NOT NULL,
        PRIMARY KEY (target_key, rel_path)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_space_files_abs
    ON space_files (target_key, abs_path)
    """,
    """
    CREATE TABLE IF NOT EXISTS space_change_log (
        target_key TEXT NOT NULL,
        gen INTEGER NOT NULL,
        rel_path TEXT NOT NULL,
        op TEXT NOT NULL CHECK (op IN ('A', 'M', 'D')),
        PRIMARY KEY (target_key, gen, rel_path)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS consumer_cursors (
        consumer_id TEXT NOT NULL,
        target_key TEXT NOT NULL,
        acked_gen INTEGER NOT NULL,
        config_hash TEXT NOT NULL,
        merkle_root TEXT NOT NULL,
        updated_at_ns INTEGER NOT NULL,
        PRIMARY KEY (consumer_id, target_key)
    )
    """,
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
class _SpcWalkEntry:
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


def spc_ensure_space_tables(db: ModuleDatabase) -> None:
    """接收 ModuleDatabase -> 先以唯讀快照快速驗證五張空間表，缺失時始進寫交易冪等補建並 checkpoint -> 無回傳；db 型別錯拋 ValueError，SQL 異常上拋。"""
    if not isinstance(db, ModuleDatabase):
        raise ValueError(f"Expected ModuleDatabase, got {db!r}")
    with db.read_snapshot() as snap:
        snap_rows = snap.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN "
            "('dynamic_spaces', 'space_snapshots', 'space_files', 'space_change_log', 'consumer_cursors')"
        )
        if _SPACE_REQUIRED_TABLES <= {require_pure_str(r[0], "table_name") for r in snap_rows}:
            return
    created = False
    with db.write_transaction() as tx:
        rows = tx.query_all(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN "
            "('dynamic_spaces', 'space_snapshots', 'space_files', 'space_change_log', 'consumer_cursors')"
        )
        existing = {require_pure_str(r[0], "table_name") for r in rows}
        if not (_SPACE_REQUIRED_TABLES <= existing):
            for ddl in _SPACE_DDL_STATEMENTS:
                tx.execute(ddl)
            created = True
    if created:
        try:
            db.checkpoint(truncate=True)
        except YscbError:
            pass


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
    if combined_inc and any(tok in _WILDCARD_INC_TOKENS for tok in combined_inc):
        final_include: tuple[str, ...] = ("*",)
    else:
        final_include = tuple(combined_inc)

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


_COVERING_ISOLATION_SCHEMES: Final[frozenset[str]] = frozenset(
    {"config.local", "storage.local", "cache", "config", "storage", "module", "module.build", "module.source"}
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


def _has_intervening_symlink(
    cand_path: Path,
    base_path: Path,
    *,
    rel_str: Optional[str] = None,
) -> bool:
    """接收候選與基準 Path -> 沿相對區段逐層執行無鎖 OS lstat 偵測 symlink/reparse -> 含連結或非子路徑回傳 True，純實體目錄回傳 False。"""
    base_str = str(base_path)
    if is_symlink_or_reparse(base_str):
        return True
    if not IS_WINDOWS and rel_str is not None:
        if not rel_str:
            return False
        cur_str = "" if base_str == "/" else base_str
        for seg in rel_str.split("/"):
            if not seg:
                continue
            cur_str = f"{cur_str}/{seg}"
            if is_symlink_or_reparse(cur_str):
                return True
        return False
    if cand_path == base_path:
        return False
    try:
        rel_parts = cand_path.relative_to(base_path).parts
    except ValueError:
        return True
    cur = base_path
    for seg in rel_parts:
        cur = cur / seg
        if is_symlink_or_reparse(str(cur)):
            return True
    return False


def _has_ignored_space_segments(
    cand_path: Path,
    base_path: Path,
    *,
    is_dir: bool,
    rel_str: Optional[str] = None,
) -> bool:
    """接收候選與基準 Path 及 is_dir -> 純記憶體拆解相對區段檢查 IGNORED_FS_PREFIXES 或末端暫存檔，無鎖無 I/O -> 命中回傳 True，否則 False。"""
    if rel_str is not None:
        if not rel_str:
            if not is_dir:
                name = cand_path.name
                return name.startswith(IGNORED_FS_PREFIXES) or is_atomic_staging_filename(name)
            return False
        rel_parts = tuple(s for s in rel_str.split("/") if s)
    else:
        try:
            rel_parts = cand_path.relative_to(base_path).parts
        except ValueError:
            return False
    if not rel_parts:
        if not is_dir:
            return cand_path.name.startswith(IGNORED_FS_PREFIXES) or is_atomic_staging_filename(cand_path.name)
        return False
    for seg in rel_parts:
        if seg.startswith(IGNORED_FS_PREFIXES):
            return True
    if not is_dir and is_atomic_staging_filename(rel_parts[-1]):
        return True
    return False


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
                return target_posix[base.prefix_len:].rstrip("/")
            return spc_compute_rel_str(Path(target_posix), Path(base.exact))
        return None
    if target_posix == base.exact:
        return ""
    if target_posix.startswith(base.prefix):
        return target_posix[base.prefix_len:].rstrip("/")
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


def _fast_is_control_plane_reserved(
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


def _compute_space_rel_path(
    file_abs: HostPath,
    entry_abs: HostPath,
    entry_uri: SemanticUri,
    proj_root: Optional[HostPath],
) -> Optional[SpacePath]:
    """接收檔案與入口 HostPath、入口 URI 與 proj_root -> 優先算專案根相對路徑，否則冠入口名或 scheme 前綴轉 SpacePath，無 I/O -> 回傳 SpacePath 或 None。"""
    if proj_root is not None:
        rel_proj = spc_compute_rel_str(file_abs.path, proj_root.path)
        if rel_proj:
            try:
                return SpacePath.parse(rel_proj)
            except ValueError:
                pass
    rel_ent = spc_compute_rel_str(file_abs.path, entry_abs.path)
    if rel_ent == "":
        try:
            return SpacePath.parse(file_abs.path.name)
        except ValueError:
            return None
    if rel_ent:
        prefix = entry_abs.path.name
        if not is_valid_relative_segment(prefix):
            prefix = entry_uri.scheme.replace(".", "_")
        cand_rel = f"{prefix}/{rel_ent}" if is_valid_relative_segment(prefix) else rel_ent
        try:
            return SpacePath.parse(cand_rel)
        except ValueError:
            return None
    return None


def _select_deepest_entry_pair(
    cand_path: Path,
    default_pair: tuple[SemanticUri, HostPath],
    all_pairs: Sequence[tuple[SemanticUri, HostPath]],
) -> tuple[SemanticUri, HostPath]:
    """接收候選 Path、預設配對與有效入口序列 -> 純記憶體依 HostPath 區段深度掃描涵蓋目標之入口，無鎖無 I/O -> 回傳最深 (SemanticUri, HostPath)。"""
    if len(all_pairs) <= 1:
        return default_pair
    best = default_pair
    best_depth = len(default_pair[1].path.parts)
    for cand_uri, cand_hp in all_pairs:
        cand_depth = len(cand_hp.path.parts)
        if cand_depth <= best_depth:
            continue
        if spc_compute_rel_str(cand_path, cand_hp.path) is not None:
            best = (cand_uri, cand_hp)
            best_depth = cand_depth
    return best


def _matches_preset_space_fast(preset_comp: _SpcCompiledSpace, coords: SpcCandidateCoords) -> bool:
    """接收編譯 preset 空間與座標 SpcCandidateCoords -> 純記憶體依 exclude、遞迴 negated_presets、include 快篩，無鎖無 I/O -> 回傳匹配 bool。"""
    if preset_comp.compiled_exclude.matches_fast(coords):
        return False
    if any(_matches_preset_space_fast(sub_neg, coords) for sub_neg in preset_comp.negated_presets):
        return False
    return preset_comp.compiled_include.matches_fast(coords)


def _find_preset_space_match(preset_comp: _SpcCompiledSpace, coords: SpcCandidateCoords) -> Optional[SpcRuleItem]:
    """接收編譯 preset 空間與座標 SpcCandidateCoords -> 純記憶體排除 exclude 與遞迴反向 preset 後找首條 include，無鎖無 I/O -> 回傳 SpcRuleItem 或 None。"""
    if preset_comp.compiled_exclude.find_match(coords) is not None:
        return None
    if any(_find_preset_space_match(sub_neg, coords) is not None for sub_neg in preset_comp.negated_presets):
        return None
    return preset_comp.compiled_include.find_match(coords)


def _preset_has_potential_descendant_exemption(
    preset_comp: _SpcCompiledSpace,
    dir_coords: SpcCandidateCoords,
) -> bool:
    """接收反向 preset 空間與目錄座標 dir_coords -> 純記憶體檢查其 exclude 或次層反向 preset include 可否豁免子孫，無 I/O -> 回傳 bool 防誤剪枝。"""
    if preset_comp.compiled_exclude.has_potential_descendant_match(dir_coords):
        return True
    for sub_neg in preset_comp.negated_presets:
        if (
            sub_neg.compiled_include.matches_fast(dir_coords)
            or sub_neg.compiled_include.has_potential_descendant_match(dir_coords)
        ):
            return True
    return False


def _fast_build_candidate_coords(
    cand_posix: str,
    cand_norm: str,
    cand_name: str,
    entry_pfx: _SpcPathPrefix,
    proj_pfx: Optional[_SpcPathPrefix],
    *,
    is_dir: bool,
) -> SpcCandidateCoords:
    """以預計算前綴建構 SpcCandidateCoords（等價 spc_build_candidate_coords，零 Path.relative_to()），無 I/O -> 回傳 SpcCandidateCoords。"""
    norm_abs = cand_norm.rstrip("/")
    proj_rel_raw = _rel_posix_from_prefix(cand_posix, cand_norm, proj_pfx) if proj_pfx is not None else None
    if proj_rel_raw is None:
        proj_rel: Optional[str] = None
    elif IS_WINDOWS:
        proj_rel = os.path.normcase(proj_rel_raw).replace("\\", "/")
    else:
        proj_rel = proj_rel_raw.replace("\\", "/")

    ent_rel_raw = _rel_posix_from_prefix(cand_posix, cand_norm, entry_pfx)
    norm_fname = os.path.normcase(cand_name) if IS_WINDOWS else cand_name
    if ent_rel_raw is None:
        ent_rel = ""
    elif ent_rel_raw == "" and not is_dir:
        ent_rel = norm_fname
    elif IS_WINDOWS:
        ent_rel = os.path.normcase(ent_rel_raw).replace("\\", "/")
    else:
        ent_rel = ent_rel_raw.replace("\\", "/")

    if ent_rel == proj_rel:
        if ent_rel:
            raw_parts = [s for s in ent_rel.split("/") if s]
            dir_segs = raw_parts if is_dir else raw_parts[:-1]
        else:
            dir_segs = []
    else:
        dir_segs = []
        for rel_src in (ent_rel, proj_rel):
            if not rel_src:
                continue
            raw_parts = [s for s in rel_src.split("/") if s]
            anc_parts = raw_parts if is_dir else raw_parts[:-1]
            for seg in anc_parts:
                if seg not in dir_segs:
                    dir_segs.append(seg)
    if is_dir:
        parts = tuple(dir_segs)
    else:
        parts = (*dir_segs, norm_fname) if norm_fname else tuple(dir_segs)

    is_proj_anc = False
    if is_dir and proj_pfx is not None and proj_rel_raw is None:
        dir_cmp_pfx = cand_norm if cand_norm.endswith("/") else f"{cand_norm}/"
        is_proj_anc = proj_pfx.norm_exact != cand_norm and proj_pfx.norm_exact.startswith(dir_cmp_pfx)
    return SpcCandidateCoords(
        norm_abs=norm_abs,
        project_rel=proj_rel,
        entry_rel=ent_rel,
        parts=parts,
        is_dir=is_dir,
        is_project_ancestor=is_proj_anc,
    )


def _compute_space_rel_path_fast(
    file_posix: str,
    file_norm: str,
    file_name: str,
    entry: _SpcWalkEntry,
    proj_pfx: Optional[_SpcPathPrefix],
) -> Optional[SpacePath]:
    """純字串前綴計算 SpacePath（等價 _compute_space_rel_path，零 Path.relative_to()），無 I/O -> 回傳 SpacePath 或 None。"""
    if proj_pfx is not None:
        rel_proj = _rel_posix_from_prefix(file_posix, file_norm, proj_pfx)
        if rel_proj:
            try:
                return SpacePath.parse(rel_proj)
            except ValueError:
                pass
    rel_ent = _rel_posix_from_prefix(file_posix, file_norm, entry.prefix)
    if rel_ent == "":
        try:
            return SpacePath.parse(file_name)
        except ValueError:
            return None
    if rel_ent:
        prefix = entry.name
        if not is_valid_relative_segment(prefix):
            prefix = entry.uri.scheme.replace(".", "_")
        cand_rel = f"{prefix}/{rel_ent}" if is_valid_relative_segment(prefix) else rel_ent
        try:
            return SpacePath.parse(cand_rel)
        except ValueError:
            return None
    return None


def _select_deepest_walk_entry(
    cand_posix: str,
    cand_norm: str,
    default_entry: _SpcWalkEntry,
    all_entries: Sequence[_SpcWalkEntry],
) -> _SpcWalkEntry:
    """純字串前綴挑選涵蓋候選路徑之最深 _SpcWalkEntry，無 I/O -> 回傳最深 _SpcWalkEntry。"""
    best = default_entry
    best_depth = default_entry.prefix.depth
    for cand in all_entries:
        if cand.prefix.depth <= best_depth:
            continue
        if _rel_posix_from_prefix(cand_posix, cand_norm, cand.prefix) is not None:
            best = cand
            best_depth = cand.prefix.depth
    return best


def _is_dir_pruned_coords(compiled: _SpcCompiledSpace, coords: SpcCandidateCoords) -> bool:
    """依已建構目錄座標判定是否命中 exclude 或無豁免 negated_presets，無 I/O -> 回傳剪枝 bool。"""
    if compiled.compiled_exclude.matches_fast(coords):
        return True
    for neg_preset in compiled.negated_presets:
        if _matches_preset_space_fast(neg_preset, coords) and not _preset_has_potential_descendant_exemption(
            neg_preset, coords
        ):
            return True
    return False


def _is_file_matched_coords(compiled: _SpcCompiledSpace, coords: SpcCandidateCoords) -> bool:
    """依已建構檔案座標判定自身規則 exclude -> negated_presets -> include，無 I/O -> 回傳匹配 bool。"""
    if compiled.compiled_exclude.matches_fast(coords):
        return False
    for neg_preset in compiled.negated_presets:
        if _matches_preset_space_fast(neg_preset, coords):
            return False
    return compiled.compiled_include.matches_fast(coords)


def _is_dir_pruned_for_space(
    compiled: _SpcCompiledSpace,
    dir_abs: HostPath,
    entry_abs: HostPath,
    proj_root: Optional[HostPath],
) -> bool:
    """接收編譯空間、目錄與入口 HostPath 及 proj_root -> 建構目錄座標判定是否命中 exclude 或無豁免 negated_presets，無 I/O -> 回傳剪枝 bool。"""
    coords = spc_build_candidate_coords(dir_abs, entry_abs, proj_root, is_dir=True)
    return _is_dir_pruned_coords(compiled, coords)


def _is_file_matched_in_own_space(
    compiled: _SpcCompiledSpace,
    file_abs: HostPath,
    entry_abs: HostPath,
    proj_root: Optional[HostPath],
) -> bool:
    """接收編譯空間、檔案與入口 HostPath 及 proj_root -> 純記憶體依 exclude -> negated_presets -> include 判定自身規則，無 I/O -> 回傳匹配 bool。"""
    coords = spc_build_candidate_coords(file_abs, entry_abs, proj_root, is_dir=False)
    return _is_file_matched_coords(compiled, coords)


def _explain_file_in_own_entry(
    compiled: _SpcCompiledSpace,
    target_abs: HostPath,
    entry_uri: SemanticUri,
    entry_abs: HostPath,
    proj_root: Optional[HostPath],
    *,
    is_dir: bool,
) -> SpaceMatchExplain:
    """接收編譯空間、目標與入口座標及 is_dir -> 純記憶體依 exclude、negated_presets、include 找首條決定規則，無 I/O -> 回傳 SpaceMatchExplain。"""
    coords = spc_build_candidate_coords(target_abs, entry_abs, proj_root, is_dir=is_dir)
    exc_hit = compiled.compiled_exclude.find_match(coords)
    if exc_hit is not None:
        return SpaceMatchExplain(
            space_id=compiled.spec.space_id,
            matched=False,
            matched_entry=entry_uri,
            matched_exclude=exc_hit.raw_pattern,
            source_space=exc_hit.source_space,
            reason="excluded",
        )
    for neg_preset in compiled.negated_presets:
        neg_inc_hit = _find_preset_space_match(neg_preset, coords)
        if neg_inc_hit is not None:
            return SpaceMatchExplain(
                space_id=compiled.spec.space_id,
                matched=False,
                matched_entry=entry_uri,
                matched_exclude=neg_inc_hit.raw_pattern,
                source_space=neg_preset.spec.space_id,
                reason="excluded_by_preset",
            )
    inc_hit = compiled.compiled_include.find_match(coords)
    if inc_hit is not None:
        return SpaceMatchExplain(
            space_id=compiled.spec.space_id,
            matched=True,
            matched_entry=entry_uri,
            matched_include=inc_hit.raw_pattern,
            source_space=inc_hit.source_space,
            reason="included",
        )
    return SpaceMatchExplain(
        space_id=compiled.spec.space_id,
        matched=False,
        matched_entry=entry_uri,
        reason="not_matching_include",
    )


def _compile_all_spaces(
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
        if existing is None:
            merged_by_id[layer_spec.space_id] = layer_spec
        else:
            merged_by_id[layer_spec.space_id] = _merge_two_specs_pass1(existing, layer_spec)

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
        preset_dag = compile_dag(
            preset_dag_nodes,
            key_fn=str,
            missing_target="error",
            on_cycle="error",
        )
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
                vfs,
                ent_u,
                sid.owner,
                is_readonly_space=is_ro_space,
                authorized_schemes=sp_auth,
                cache=uri_resolve_cache,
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
        compile_dag(
            compose_dag_nodes,
            key_fn=str,
            missing_target="error",
            on_cycle="error",
        )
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


def _target_norm_for_fast_prefix(target_hp: HostPath) -> str:
    """取得供 _SpcPathPrefix 比對用之正規化 POSIX 路徑字串（POSIX 直接複用 comparison_key 零配置）。"""
    if IS_WINDOWS:
        return os.path.normcase(target_hp.path.as_posix()).replace("\\", "/")
    return target_hp.comparison_key


def _target_under_any_prefix(target_norm: str, prefixes: tuple[_SpcPathPrefix, ...]) -> bool:
    """純記憶體前綴檢查 target_norm 是否落於任一空間正向入口子樹內（零 I/O）。"""
    for pfx in prefixes:
        if target_norm == pfx.norm_exact or target_norm.startswith(pfx.norm_prefix):
            return True
    return False


def _probe_target_lstat_kind(target_hp: HostPath) -> tuple[bool, bool, bool]:
    """以單次 os.lstat 同時判定 (is_symlink_or_reparse, is_dir, is_non_regular_file)。"""
    try:
        st = os.lstat(str(target_hp))
    except OSError:
        return (False, False, False)
    if stat.S_ISLNK(st.st_mode) or (IS_WINDOWS and bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)):
        return (True, False, False)
    is_d = stat.S_ISDIR(st.st_mode)
    is_nonreg = (not is_d) and (not stat.S_ISREG(st.st_mode))
    return (False, is_d, is_nonreg)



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


def _parse_dynamic_spec_rows(rows: Sequence[Sequence[object]], *, skip_invalid: bool = False) -> tuple[SpaceSpec, ...]:
    """接收 dynamic_spaces 資料列與容錯旗標 skip_invalid -> 驗純字串、解 JSON 並以 DataclassCodec 解碼排序 -> 回傳有序 SpaceSpec tuple。"""
    by_owner_name: dict[tuple[str, str], SpaceSpec] = {}
    owners: set[str] = set()
    for row in rows:
        try:
            owner_str = require_pure_str(row[0], "dynamic_spaces.owner")
            name_str = require_pure_str(row[1], "dynamic_spaces.name")
            raw_json = require_pure_str(row[2], "dynamic_spaces.spec_json")
            spec_obj = DataclassCodec.decode(SpaceSpec, strict_parse_json_object(raw_json))
        except (TypeError, ValueError, YscbError):
            if skip_invalid:
                continue
            raise
        owners.add(owner_str)
        by_owner_name[(owner_str, name_str)] = spec_obj
    ordered_specs: list[SpaceSpec] = []
    for owner_k in spc_sort_owner_keys(tuple(owners)):
        for nm in sorted(nm for ow, nm in by_owner_name if ow == owner_k):
            ordered_specs.append(by_owner_name[(owner_k, nm)])
    return tuple(ordered_specs)


def _load_dynamic_specs_from_db(db: ModuleDatabase) -> tuple[SpaceSpec, ...]:
    """接收 ModuleDatabase -> 開唯讀快照查 dynamic_spaces 全表並交 _parse_dynamic_spec_rows 解碼排序 -> 回傳 SpaceSpec tuple，壞資料拋錯。"""
    with db.read_snapshot() as snap:
        rows = snap.query_all("SELECT owner, name, spec_json FROM dynamic_spaces")
    return _parse_dynamic_spec_rows(rows)


def _verify_walked_ancestor_relation(
    walk_ent_hp: HostPath,
    walk_ent_pfx: _SpcPathPrefix,
    neg_ent_hp: HostPath,
    neg_ent_pfx: _SpcPathPrefix,
    anc_cache: dict[tuple[str, str], tuple[bool, bool]],
) -> tuple[bool, bool]:
    """驗證 neg_ent_hp 相對已走訪入口 walk_ent_hp 之無連結與無忽略段關係並快取，回傳 (no_symlink, no_ignored_seg)。"""
    if neg_ent_pfx.norm_exact == walk_ent_pfx.norm_exact:
        return (True, True)
    if _rel_posix_from_prefix(neg_ent_pfx.exact, neg_ent_pfx.norm_exact, walk_ent_pfx) is not None:
        return (True, True)
    key = (walk_ent_pfx.norm_exact, neg_ent_pfx.norm_exact)
    cached = anc_cache.get(key)
    if cached is not None:
        return cached
    if _has_intervening_symlink(walk_ent_hp.path, neg_ent_hp.path):
        res = (False, False)
    elif _has_ignored_space_segments(walk_ent_hp.path, neg_ent_hp.path, is_dir=True):
        res = (True, False)
    else:
        res = (True, True)
    anc_cache[key] = res
    return res


def _neg_space_covers_entire_dir(
    neg_comp: _SpcCompiledSpace,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    parent_owner: str,
    parent_excludes_git: bool,
    dir_posix: str,
    dir_norm: str,
    dir_name: str,
    fast_roots: _SpcFastControlRoots,
    walk_ent: _SpcWalkEntry,
    anc_cache: dict[tuple[str, str], tuple[bool, bool]],
    coords_cache: dict[_SpcPathPrefix, SpcCandidateCoords],
) -> bool:
    """保守判定 neg_comp 是否保證匹配 dir_posix 下全部後代常規檔（無子孫豁免且無控制面偏差），供目錄級剪枝使用 -> 回傳 bool。"""
    if neg_comp.neg_compose:
        return False
    neg_sid = neg_comp.spec.space_id
    cp_safe = True
    if neg_sid.owner != "core":
        dir_cmp_pfx = dir_norm if dir_norm.endswith("/") else f"{dir_norm}/"
        if fast_roots.proj is not None and (
            dir_norm == fast_roots.proj.norm_exact or fast_roots.proj.norm_exact.startswith(dir_cmp_pfx)
        ):
            cp_safe = False
        elif fast_roots.host is not None and (
            dir_norm == fast_roots.host.norm_exact or fast_roots.host.norm_exact.startswith(dir_cmp_pfx)
        ):
            cp_safe = False
        elif parent_owner == "core" and not parent_excludes_git:
            cp_safe = False
        elif fast_roots.yscb is not None:
            if (
                _rel_posix_from_prefix(dir_posix, dir_norm, fast_roots.yscb) is not None
                or fast_roots.yscb.norm_exact.startswith(dir_cmp_pfx)
            ):
                cp_safe = False

    if cp_safe:
        for res_ent in neg_comp.resolved_entries:
            ent_hp = res_ent.host_path
            ent_pfx = res_ent.prefix
            if ent_hp is None or ent_pfx is None:
                continue
            if _rel_posix_from_prefix(dir_posix, dir_norm, ent_pfx) is None:
                continue
            no_sym, no_ign = _verify_walked_ancestor_relation(
                walk_ent.host_path, walk_ent.prefix, ent_hp, ent_pfx, anc_cache
            )
            if not no_sym or not no_ign:
                continue
            dir_coords = coords_cache.get(ent_pfx)
            if dir_coords is None:
                dir_coords = _fast_build_candidate_coords(
                    dir_posix, dir_norm, dir_name, ent_pfx, fast_roots.proj, is_dir=True
                )
                coords_cache[ent_pfx] = dir_coords
            if neg_comp.compiled_exclude.matches_fast(dir_coords):
                continue
            if any(_matches_preset_space_fast(sub_neg, dir_coords) for sub_neg in neg_comp.negated_presets):
                continue
            if neg_comp.compiled_include.matches_fast(dir_coords) and not _preset_has_potential_descendant_exemption(
                neg_comp, dir_coords
            ):
                return True

    for pos_id in neg_comp.pos_compose:
        if neg_sid.owner not in ("", "core") and pos_id.owner != neg_sid.owner and not cp_safe:
            continue
        if _neg_space_covers_entire_dir(
            compiled_by_id[pos_id],
            compiled_by_id,
            parent_owner,
            parent_excludes_git,
            dir_posix,
            dir_norm,
            dir_name,
            fast_roots,
            walk_ent,
            anc_cache,
            coords_cache,
        ):
            return True
    return False


def _matches_space_fast_core(
    comp: _SpcCompiledSpace,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    target_posix: str,
    target_norm: str,
    target_name: str,
    fast_roots: _SpcFastControlRoots,
    *,
    is_dir: bool,
    target_abs: Optional[HostPath],
    walk_ent: Optional[_SpcWalkEntry],
    anc_cache: Optional[dict[tuple[str, str], tuple[bool, bool]]],
    coords_cache: Optional[dict[_SpcPathPrefix, SpcCandidateCoords]],
) -> bool:
    """統一高速遞迴空間匹配核心（支援已走訪零 lstat 路徑與單點遞迴路徑，無閉包配置）-> 回傳 bool。"""
    sid = comp.spec.space_id
    matched_pos = False
    cand_prefixes: list[_SpcPathPrefix] = []
    for res_ent in comp.resolved_entries:
        ent_hp = res_ent.host_path
        ent_pfx = res_ent.prefix
        if ent_hp is None or ent_pfx is None:
            continue
        if _rel_posix_from_prefix(target_posix, target_norm, ent_pfx) is None:
            continue
        if walk_ent is not None and anc_cache is not None:
            no_sym, no_ign = _verify_walked_ancestor_relation(
                walk_ent.host_path, walk_ent.prefix, ent_hp, ent_pfx, anc_cache
            )
            if not no_sym:
                return False
            if not no_ign:
                continue
        elif target_abs is not None:
            if _has_intervening_symlink(target_abs.path, ent_hp.path):
                return False
            if _has_ignored_space_segments(target_abs.path, ent_hp.path, is_dir=is_dir):
                continue
        if sid.owner != "core" and _fast_is_control_plane_reserved(
            target_posix,
            target_norm,
            target_name,
            fast_roots,
            entry_under_yscb=res_ent.under_yscb,
            owner=sid.owner,
            is_readonly_space=(sid.name == "readonly"),
            allow_source_core_read=(sid.name not in ("readonly", "gitignore") and res_ent.uri.scheme == "module.source"),
        ):
            continue
        cand_prefixes.append(ent_pfx)

    if len(cand_prefixes) > 1:
        cand_prefixes.sort(key=lambda pfx: pfx.depth, reverse=True)
    for ent_pfx in cand_prefixes:
        coords = coords_cache.get(ent_pfx) if coords_cache is not None else None
        if coords is None:
            coords = _fast_build_candidate_coords(
                target_posix, target_norm, target_name, ent_pfx, fast_roots.proj, is_dir=is_dir
            )
            if coords_cache is not None:
                coords_cache[ent_pfx] = coords
        if comp.compiled_exclude.matches_fast(coords):
            continue
        if any(_matches_preset_space_fast(neg_p, coords) for neg_p in comp.negated_presets):
            continue
        if comp.compiled_include.matches_fast(coords):
            matched_pos = True
            break

    if not matched_pos:
        enforce_owner_compose = sid.owner not in ("", "core")
        target_under_yscb = bool(
            enforce_owner_compose
            and not is_dir
            and fast_roots.yscb is not None
            and _rel_posix_from_prefix(target_posix, target_norm, fast_roots.yscb) is not None
        )
        for pos_id in comp.pos_compose:
            if (
                enforce_owner_compose
                and pos_id.owner != sid.owner
                and not is_dir
                and _fast_is_control_plane_reserved(
                    target_posix,
                    target_norm,
                    target_name,
                    fast_roots,
                    entry_under_yscb=target_under_yscb,
                    owner=sid.owner,
                    is_readonly_space=(sid.name == "readonly"),
                )
            ):
                continue
            if _matches_space_fast_core(
                compiled_by_id[pos_id],
                compiled_by_id,
                target_posix,
                target_norm,
                target_name,
                fast_roots,
                is_dir=is_dir,
                target_abs=target_abs,
                walk_ent=walk_ent,
                anc_cache=anc_cache,
                coords_cache=coords_cache,
            ):
                matched_pos = True
                break

    if not matched_pos:
        return False
    for neg_id in comp.neg_compose:
        if _matches_space_fast_core(
            compiled_by_id[neg_id],
            compiled_by_id,
            target_posix,
            target_norm,
            target_name,
            fast_roots,
            is_dir=is_dir,
            target_abs=target_abs,
            walk_ent=walk_ent,
            anc_cache=anc_cache,
            coords_cache=coords_cache,
        ):
            return False
    return True


def _matches_space_fast_walked(
    comp: _SpcCompiledSpace,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    target_posix: str,
    target_norm: str,
    target_name: str,
    fast_roots: _SpcFastControlRoots,
    walk_ent: _SpcWalkEntry,
    anc_cache: dict[tuple[str, str], tuple[bool, bool]],
    coords_cache: dict[_SpcPathPrefix, SpcCandidateCoords],
) -> bool:
    """針對已由 _walk_own_entries 驗證之常規非連結檔執行零 lstat 與零 Path.relative_to() 遞迴空間匹配 -> 回傳 bool。"""
    return _matches_space_fast_core(
        comp,
        compiled_by_id,
        target_posix,
        target_norm,
        target_name,
        fast_roots,
        is_dir=False,
        target_abs=None,
        walk_ent=walk_ent,
        anc_cache=anc_cache,
        coords_cache=coords_cache,
    )


def _compute_dir_cp_fast_safe(
    cur_posix: str,
    cur_norm: str,
    fast_roots: _SpcFastControlRoots,
    *,
    single_entry: bool = False,
) -> bool:
    """判定已通過控制面檢查之目錄是否可於子項以 d_name=='.git' 快篩；無 I/O -> 回傳 bool。"""
    cur_norm_slash = cur_norm if cur_norm.endswith("/") else f"{cur_norm}/"
    host_r = fast_roots.host
    if host_r is not None and (cur_norm == host_r.norm_exact or host_r.norm_exact.startswith(cur_norm_slash)):
        return False
    proj_r = fast_roots.proj
    if proj_r is not None and (cur_norm == proj_r.norm_exact or proj_r.norm_exact.startswith(cur_norm_slash)):
        return False
    yscb_r = fast_roots.yscb
    if yscb_r is not None:
        rel_yscb = _rel_posix_from_prefix(cur_posix, cur_norm, yscb_r)
        if rel_yscb is not None:
            if not single_entry or "/" not in rel_yscb:
                return False
            in_host_or_proj = (
                (host_r is not None and _rel_posix_from_prefix(cur_posix, cur_norm, host_r) is not None)
                or (proj_r is not None and _rel_posix_from_prefix(cur_posix, cur_norm, proj_r) is not None)
            )
            if not in_host_or_proj:
                return False
        elif yscb_r.norm_exact.startswith(cur_norm_slash):
            return False
    return True


def _compute_dir_rel_prefix(
    cur_posix: str,
    cur_norm: str,
    fast_roots: _SpcFastControlRoots,
) -> Optional[str]:
    """對已位於 proj_root 下且所有父區段合法之目錄預計算相對前綴（'' 或 'a/b/'），免逐檔重驗祖先段 -> 回傳 str 或 None。"""
    proj_r = fast_roots.proj
    if proj_r is None:
        return None
    rel_proj = _rel_posix_from_prefix(cur_posix, cur_norm, proj_r)
    if rel_proj is None:
        return None
    if rel_proj == "":
        return ""
    if "\\" in rel_proj:
        return None
    for seg in rel_proj.split("/"):
        if not is_valid_relative_segment(seg):
            return None
    return f"{rel_proj}/"


def _walk_own_entries(
    compiled: _SpcCompiledSpace,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    fast_roots: _SpcFastControlRoots,
    cancel_token: Optional[CancellationToken] = None,
) -> list[SpcScanFileEntry]:
    """接收編譯空間、編譯映射、預計算根前綴與可選 CancellationToken -> 鎖外以 lstat/scandir 探索入口、拒連結、隔保留區並執行自身與 neg_compose 剪枝 -> 回傳去重 SpcScanFileEntry 列表。"""
    owner = compiled.spec.space_id.owner
    is_ro = compiled.spec.space_id.name == "readonly"
    is_gi = compiled.spec.space_id.name == "gitignore"
    enforce_cp_carveout = owner != "core"
    valid_entries: list[_SpcWalkEntry] = []
    for res_ent in compiled.resolved_entries:
        if res_ent.host_path is not None and res_ent.prefix is not None:
            valid_entries.append(
                _SpcWalkEntry(
                    uri=res_ent.uri,
                    host_path=res_ent.host_path,
                    prefix=res_ent.prefix,
                    name=res_ent.host_path.path.name,
                    under_yscb=res_ent.under_yscb,
                )
            )
    if not valid_entries:
        return []

    single_entry = len(valid_entries) == 1
    neg_comps = tuple(compiled_by_id[nid] for nid in compiled.neg_compose)
    parent_excludes_git = bool(
        neg_comps
        and compiled.compiled_exclude.matches_fast(
            SpcCandidateCoords(norm_abs="", project_rel=".git", entry_rel=".git", parts=(".git",), is_dir=True)
        )
        and compiled.compiled_exclude.matches_fast(
            SpcCandidateCoords(
                norm_abs="",
                project_rel="__probe__/.git",
                entry_rel="__probe__/.git",
                parts=("__probe__", ".git"),
                is_dir=True,
            )
        )
    )
    anc_cache: dict[tuple[str, str], tuple[bool, bool]] = {}
    own_records: list[SpcScanFileEntry] = []
    seen_keys: set[str] = set()
    visited_dirs: set[str] = set()
    valid_segs: set[str] = set()
    exc_leaf = compiled.compiled_exclude.leaf_fast_view()
    inc_leaf = compiled.compiled_include.leaf_fast_view()
    use_leaf_fast = not compiled.negated_presets and exc_leaf.eligible and inc_leaf.eligible

    for ent in valid_entries:
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        ent_hp = ent.host_path
        raw_ent = str(ent_hp)
        if is_symlink_or_reparse(raw_ent):
            continue
        try:
            ent_st = os.lstat(raw_ent)
        except OSError:
            continue
        ent_posix = ent.prefix.exact
        ent_norm = ent.prefix.norm_exact

        if stat.S_ISREG(ent_st.st_mode):
            if is_atomic_staging_filename(ent.name):
                continue
            if enforce_cp_carveout and _fast_is_control_plane_reserved(
                ent_posix, ent_norm, ent.name, fast_roots,
                entry_under_yscb=ent.under_yscb, owner=owner, is_readonly_space=is_ro,
                allow_source_core_read=(not is_ro and not is_gi and ent.uri.scheme == "module.source"),
            ):
                continue
            best_ent = ent if single_entry else _select_deepest_walk_entry(ent_posix, ent_norm, ent, valid_entries)
            f_coords = _fast_build_candidate_coords(
                ent_posix, ent_norm, ent.name, best_ent.prefix, fast_roots.proj, is_dir=False
            )
            if not _is_file_matched_coords(compiled, f_coords):
                continue
            if neg_comps:
                f_cache: dict[_SpcPathPrefix, SpcCandidateCoords] = {best_ent.prefix: f_coords}
                if any(
                    _matches_space_fast_walked(
                        nc, compiled_by_id, ent_posix, ent_norm, ent.name, fast_roots, best_ent, anc_cache, f_cache
                    )
                    for nc in neg_comps
                ):
                    continue
            rel_sp = _compute_space_rel_path_fast(ent_posix, ent_norm, ent.name, best_ent, fast_roots.proj)
            ent_key = ent_hp.comparison_key
            if rel_sp is not None and ent_key not in seen_keys:
                seen_keys.add(ent_key)
                own_records.append(
                    SpcScanFileEntry(
                        rel_path=str(rel_sp), abs_path=raw_ent,
                        size_bytes=max(0, int(ent_st.st_size)), mtime_ns=max(0, int(ent_st.st_mtime_ns)),
                    )
                )
            continue

        if not stat.S_ISDIR(ent_st.st_mode):
            continue
        if enforce_cp_carveout and _fast_is_control_plane_reserved(
            ent_posix, ent_norm, ent.name, fast_roots,
            entry_under_yscb=ent.under_yscb, owner=owner, is_readonly_space=is_ro,
            allow_source_core_read=(not is_ro and not is_gi and ent.uri.scheme == "module.source"),
        ):
            continue
        root_dir_coords = _fast_build_candidate_coords(
            ent_posix, ent_norm, ent.name, ent.prefix, fast_roots.proj, is_dir=True
        )
        if _is_dir_pruned_coords(compiled, root_dir_coords):
            continue
        if neg_comps:
            r_cache: dict[_SpcPathPrefix, SpcCandidateCoords] = {ent.prefix: root_dir_coords}
            if any(
                _neg_space_covers_entire_dir(
                    nc, compiled_by_id, owner, parent_excludes_git,
                    ent_posix, ent_norm, ent.name, fast_roots, ent, anc_cache, r_cache,
                )
                for nc in neg_comps
            ):
                continue

        root_cp_fast_safe = (
            _compute_dir_cp_fast_safe(ent_posix, ent_norm, fast_roots, single_entry=single_entry)
            if enforce_cp_carveout
            else False
        )
        root_rel_pfx = _compute_dir_rel_prefix(ent_posix, ent_norm, fast_roots)
        root_inc_matched = (
            (inc_leaf.has_all or compiled.compiled_include.matches_fast(root_dir_coords))
            if use_leaf_fast
            else False
        )
        dir_stack: list[
            tuple[Optional[HostPath], str, str, _SpcWalkEntry, SpcCandidateCoords, bool, Optional[str], bool]
        ] = [
            (
                ent_hp if IS_WINDOWS else None,
                ent_posix,
                ent_norm,
                ent,
                root_dir_coords,
                root_cp_fast_safe,
                root_rel_pfx,
                root_inc_matched,
            )
        ]
        while dir_stack:
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            cur_dir_hp, cur_posix, cur_norm, cur_ent, cur_d_coords, cur_cp_safe, cur_rel_pfx, cur_inc_matched = dir_stack.pop()
            if cur_norm in visited_dirs:
                continue
            visited_dirs.add(cur_norm)
            try:
                with os.scandir(str(cur_dir_hp) if cur_dir_hp is not None else cur_posix) as scan_it:
                    dir_entries = list(scan_it) if single_entry else sorted(scan_it, key=lambda d: d.name)
            except OSError:
                continue

            cur_posix_slash = cur_posix if cur_posix.endswith("/") else f"{cur_posix}/"
            cur_norm_slash = cur_norm if cur_norm.endswith("/") else f"{cur_norm}/"
            cur_proj_rel = cur_d_coords.project_rel
            cur_ent_rel = cur_d_coords.entry_rel
            cur_dir_parts = cur_d_coords.parts
            next_dirs: list[
                tuple[Optional[HostPath], str, str, _SpcWalkEntry, SpcCandidateCoords, bool, Optional[str], bool]
            ] = []
            for d_ent in dir_entries:
                d_name = d_ent.name
                if (
                    d_name.startswith(IGNORED_FS_PREFIXES)
                    or is_atomic_staging_filename(d_name)
                    or d_ent.is_symlink()
                    or (IS_WINDOWS and is_symlink_or_reparse(d_ent.path))
                ):
                    continue
                try:
                    is_sub_dir = d_ent.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                child_posix = f"{cur_posix_slash}{d_name}"
                norm_fname = os.path.normcase(d_name) if IS_WINDOWS else d_name
                child_norm = f"{cur_norm_slash}{norm_fname}" if IS_WINDOWS else child_posix
                best_ent = (
                    cur_ent
                    if single_entry
                    else _select_deepest_walk_entry(child_posix, child_norm, cur_ent, valid_entries)
                )
                if enforce_cp_carveout:
                    if cur_cp_safe:
                        if norm_fname == ".git":
                            continue
                    elif _fast_is_control_plane_reserved(
                        child_posix, child_norm, d_name, fast_roots,
                        entry_under_yscb=best_ent.under_yscb, owner=owner, is_readonly_space=is_ro,
                        allow_source_core_read=(not is_ro and not is_gi and best_ent.uri.scheme == "module.source"),
                    ):
                        continue
                if is_sub_dir:
                    d_coords = _fast_build_candidate_coords(
                        child_posix, child_norm, d_name, best_ent.prefix, fast_roots.proj, is_dir=True
                    )
                    if _is_dir_pruned_coords(compiled, d_coords):
                        continue
                    if neg_comps:
                        d_cache: dict[_SpcPathPrefix, SpcCandidateCoords] = {best_ent.prefix: d_coords}
                        if any(
                            _neg_space_covers_entire_dir(
                                nc, compiled_by_id, owner, parent_excludes_git,
                                child_posix, child_norm, d_name, fast_roots, best_ent, anc_cache, d_cache,
                            )
                            for nc in neg_comps
                        ):
                            continue
                    if IS_WINDOWS and cur_dir_hp is not None:
                        try:
                            child_hp = cur_dir_hp.join(d_name)
                        except (OSError, ValueError):
                            continue
                        next_posix = child_hp.path.as_posix()
                        next_norm = os.path.normcase(next_posix).replace("\\", "/")
                        next_dir_hp: Optional[HostPath] = child_hp
                    else:
                        if d_name not in valid_segs:
                            if not is_valid_relative_segment(d_name):
                                continue
                            valid_segs.add(d_name)
                        next_posix = child_posix
                        next_norm = child_norm
                        next_dir_hp = None
                    next_cp_safe = (
                        True
                        if cur_cp_safe
                        else (
                            _compute_dir_cp_fast_safe(next_posix, next_norm, fast_roots, single_entry=single_entry)
                            if enforce_cp_carveout
                            else False
                        )
                    )
                    next_rel_pfx = (
                        f"{cur_rel_pfx}{d_name}/"
                        if (cur_rel_pfx is not None and not IS_WINDOWS)
                        else _compute_dir_rel_prefix(next_posix, next_norm, fast_roots)
                    )
                    next_inc_matched = (
                        (cur_inc_matched or compiled.compiled_include.matches_fast(d_coords))
                        if use_leaf_fast
                        else False
                    )
                    next_dirs.append(
                        (
                            next_dir_hp,
                            next_posix,
                            next_norm,
                            best_ent,
                            d_coords,
                            next_cp_safe,
                            next_rel_pfx,
                            next_inc_matched,
                        )
                    )
                else:
                    f_coords: Optional[SpcCandidateCoords] = None
                    if best_ent is cur_ent and use_leaf_fast:
                        if exc_leaf.has_all:
                            continue
                        if exc_leaf.exact_names and norm_fname in exc_leaf.exact_names:
                            continue
                        if exc_leaf.ext_suffixes and norm_fname.endswith(exc_leaf.ext_suffixes):
                            continue
                        if exc_leaf.uri_exact and child_norm in exc_leaf.uri_exact:
                            continue
                        f_proj_rel: Optional[str] = None
                        f_ent_rel: Optional[str] = None
                        if exc_leaf.rel_exact:
                            f_proj_rel = (
                                (f"{cur_proj_rel}/{norm_fname}" if cur_proj_rel else norm_fname)
                                if cur_proj_rel is not None
                                else None
                            )
                            f_ent_rel = f"{cur_ent_rel}/{norm_fname}" if cur_ent_rel else norm_fname
                            if (f_proj_rel and f_proj_rel in exc_leaf.rel_exact) or f_ent_rel in exc_leaf.rel_exact:
                                continue
                        if not cur_inc_matched:
                            inc_hit = (
                                (bool(inc_leaf.exact_names) and norm_fname in inc_leaf.exact_names)
                                or (bool(inc_leaf.ext_suffixes) and norm_fname.endswith(inc_leaf.ext_suffixes))
                                or (bool(inc_leaf.uri_exact) and child_norm in inc_leaf.uri_exact)
                            )
                            if not inc_hit and inc_leaf.rel_exact:
                                if f_ent_rel is None:
                                    f_proj_rel = (
                                        (f"{cur_proj_rel}/{norm_fname}" if cur_proj_rel else norm_fname)
                                        if cur_proj_rel is not None
                                        else None
                                    )
                                    f_ent_rel = f"{cur_ent_rel}/{norm_fname}" if cur_ent_rel else norm_fname
                                inc_hit = (
                                    (bool(f_proj_rel) and f_proj_rel in inc_leaf.rel_exact)
                                    or f_ent_rel in inc_leaf.rel_exact
                                )
                            if not inc_hit:
                                continue
                        if neg_comps:
                            if f_ent_rel is None:
                                f_proj_rel = (
                                    (f"{cur_proj_rel}/{norm_fname}" if cur_proj_rel else norm_fname)
                                    if cur_proj_rel is not None
                                    else None
                                )
                                f_ent_rel = f"{cur_ent_rel}/{norm_fname}" if cur_ent_rel else norm_fname
                            f_coords = SpcCandidateCoords(
                                norm_abs=child_norm,
                                project_rel=f_proj_rel,
                                entry_rel=f_ent_rel,
                                parts=(*cur_dir_parts, norm_fname),
                                is_dir=False,
                                is_project_ancestor=False,
                            )
                    else:
                        if best_ent is cur_ent:
                            f_proj_rel = (
                                (f"{cur_proj_rel}/{norm_fname}" if cur_proj_rel else norm_fname)
                                if cur_proj_rel is not None
                                else None
                            )
                            f_ent_rel = f"{cur_ent_rel}/{norm_fname}" if cur_ent_rel else norm_fname
                            f_coords = SpcCandidateCoords(
                                norm_abs=child_norm,
                                project_rel=f_proj_rel,
                                entry_rel=f_ent_rel,
                                parts=(*cur_dir_parts, norm_fname),
                                is_dir=False,
                                is_project_ancestor=False,
                            )
                        else:
                            f_coords = _fast_build_candidate_coords(
                                child_posix, child_norm, d_name, best_ent.prefix, fast_roots.proj, is_dir=False
                            )
                        if not _is_file_matched_coords(compiled, f_coords):
                            continue
                    if neg_comps and f_coords is not None:
                        f_cache = {best_ent.prefix: f_coords}
                        if any(
                            _matches_space_fast_walked(
                                nc, compiled_by_id, child_posix, child_norm, d_name,
                                fast_roots, best_ent, anc_cache, f_cache,
                            )
                            for nc in neg_comps
                        ):
                            continue
                    try:
                        f_st = d_ent.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if not stat.S_ISREG(f_st.st_mode):
                        continue
                    if cur_rel_pfx is not None:
                        if d_name not in valid_segs:
                            if not is_valid_relative_segment(d_name):
                                continue
                            valid_segs.add(d_name)
                        rel_s = f"{cur_rel_pfx}{d_name}"
                    else:
                        rel_sp = _compute_space_rel_path_fast(
                            child_posix, child_norm, d_name, best_ent, fast_roots.proj
                        )
                        if rel_sp is None:
                            continue
                        rel_s = str(rel_sp)
                    if IS_WINDOWS and cur_dir_hp is not None:
                        try:
                            child_hp = cur_dir_hp.join(d_name)
                        except (OSError, ValueError):
                            continue
                        abs_key = child_hp.comparison_key
                        abs_str = str(child_hp)
                    else:
                        abs_key = child_norm
                        abs_str = child_posix
                    if abs_key not in seen_keys:
                        seen_keys.add(abs_key)
                        own_records.append(
                            SpcScanFileEntry(
                                rel_path=rel_s, abs_path=abs_str,
                                size_bytes=max(0, int(f_st.st_size)), mtime_ns=max(0, int(f_st.st_mtime_ns)),
                            )
                        )
            dir_stack.extend(reversed(next_dirs))
    return own_records


def _evaluate_space_file_set_scan(
    sid: SpaceId,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    fast_roots: _SpcFastControlRoots,
    memo: dict[SpaceId, tuple[SpcScanFileEntry, ...]],
    cancel_token: Optional[CancellationToken] = None,
) -> tuple[SpcScanFileEntry, ...]:
    """接收 SpaceId、編譯映射、預計算根前綴與 memo -> 鎖外掃自身入口、遞迴聯集 pos_compose、扣 neg_compose 並依相對路徑去重快取 -> 回傳輕量 SpcScanFileEntry tuple。"""
    cached = memo.get(sid)
    if cached is not None:
        return cached
    comp = compiled_by_id[sid]
    own_candidates: list[SpcScanFileEntry] = _walk_own_entries(
        comp,
        compiled_by_id,
        fast_roots,
        cancel_token=cancel_token,
    )
    pos_candidates: list[SpcScanFileEntry] = []
    enforce_owner_compose = sid.owner not in ("", "core")
    is_ro_parent = sid.name == "readonly"
    for pos_id in comp.pos_compose:
        pos_recs = _evaluate_space_file_set_scan(
            pos_id, compiled_by_id, fast_roots, memo, cancel_token=cancel_token
        )
        if enforce_owner_compose and pos_id.owner != sid.owner:
            kept_pos: list[SpcScanFileEntry] = []
            for r in pos_recs:
                r_posix = r.abs_path.replace("\\", "/") if IS_WINDOWS else r.abs_path
                r_norm = os.path.normcase(r_posix).replace("\\", "/") if IS_WINDOWS else r_posix
                r_under_yscb = bool(
                    fast_roots.yscb is not None
                    and _rel_posix_from_prefix(r_posix, r_norm, fast_roots.yscb) is not None
                )
                r_name = r_posix.rsplit("/", 1)[-1]
                if not _fast_is_control_plane_reserved(
                    r_posix,
                    r_norm,
                    r_name,
                    fast_roots,
                    entry_under_yscb=r_under_yscb,
                    owner=sid.owner,
                    is_readonly_space=is_ro_parent,
                ):
                    kept_pos.append(r)
            pos_candidates.extend(kept_pos)
        else:
            pos_candidates.extend(pos_recs)

    if comp.neg_compose and pos_candidates:
        filtered_pos: list[SpcScanFileEntry] = []
        for rec in pos_candidates:
            rec_hp = HostPath(rec.abs_path)
            excluded = False
            for neg_id in comp.neg_compose:
                if _matches_space_fast_recursive(
                    compiled_by_id[neg_id],
                    compiled_by_id,
                    rec_hp,
                    fast_roots,
                    is_dir=False,
                ):
                    excluded = True
                    break
            if not excluded:
                filtered_pos.append(rec)
        pos_candidates = filtered_pos

    raw_candidates = own_candidates if not pos_candidates else [*own_candidates, *pos_candidates]

    deduped: list[SpcScanFileEntry] = []
    used_rels: set[str] = set()
    for rec in raw_candidates:
        rel_key = os.path.normcase(rec.rel_path) if IS_WINDOWS else rec.rel_path
        if rel_key in used_rels:
            continue
        used_rels.add(rel_key)
        deduped.append(rec)

    result = tuple(deduped)
    memo[sid] = result
    return result


def _evaluate_space_file_set(
    sid: SpaceId,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    fast_roots: _SpcFastControlRoots,
    memo: dict[SpaceId, tuple[SpcRawFileRecord, ...]],
    cancel_token: Optional[CancellationToken] = None,
) -> tuple[SpcRawFileRecord, ...]:
    """接收 SpaceId、編譯映射、預計算根前綴與 memo -> 委派輕量掃描並封裝為 SpacePath/HostPath 紀錄 -> 回傳 SpcRawFileRecord tuple。"""
    cached = memo.get(sid)
    if cached is not None:
        return cached
    scan_recs = _evaluate_space_file_set_scan(
        sid, compiled_by_id, fast_roots, {}, cancel_token=cancel_token
    )
    parent_hp_cache: dict[str, HostPath] = {}
    valid_segs: set[str] = set()
    out_recs: list[SpcRawFileRecord] = []
    for r in scan_recs:
        raw_abs = r.abs_path
        if not IS_WINDOWS and raw_abs.startswith("/") and not raw_abs.endswith("/"):
            abs_hp = make_trusted_host_path(raw_abs)
        else:
            parent_str, tail = os.path.split(raw_abs)
            if (
                parent_str
                and tail
                and tail not in (".", "..")
                and "\\" not in tail
                and "/" not in tail
                and not raw_abs.endswith(("/", "\\"))
            ):
                parent_hp = parent_hp_cache.get(parent_str)
                if parent_hp is None:
                    parent_hp = HostPath(parent_str)
                    parent_hp_cache[parent_str] = parent_hp
                abs_hp = parent_hp.join(tail)
            else:
                abs_hp = HostPath(raw_abs)
        raw_rel = r.rel_path
        if raw_rel and not raw_rel.startswith(("/", "\\")) and not raw_rel.endswith(("/", "\\")):
            norm_rel = raw_rel.replace("\\", "/") if "\\" in raw_rel else raw_rel
            segs = norm_rel.split("/")
            segs_ok = bool(segs)
            for seg in segs:
                if not seg:
                    segs_ok = False
                    break
                if seg not in valid_segs:
                    if not is_valid_relative_segment(seg):
                        segs_ok = False
                        break
                    valid_segs.add(seg)
            rel_sp = make_trusted_space_path(norm_rel) if segs_ok else SpacePath.parse(raw_rel)
        else:
            rel_sp = SpacePath.parse(raw_rel)
        out_recs.append(
            SpcRawFileRecord(
                rel_path=rel_sp,
                abs_path=abs_hp,
                size_bytes=r.size_bytes,
                mtime_ns=r.mtime_ns,
            )
        )
    result = tuple(out_recs)
    memo[sid] = result
    return result


def _matches_space_fast_recursive(
    comp: _SpcCompiledSpace,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    target_abs: HostPath,
    fast_roots: _SpcFastControlRoots,
    *,
    is_dir: bool,
    prechecked_lstat: bool = False,
) -> bool:
    """接收編譯空間、映射、目標 HostPath 與預計算根前綴 -> 鎖外以單次 lstat 拒連結與非常規檔，按深度驗自身規則後遞迴評估 pos/neg_compose -> 回傳匹配 bool。"""
    if not prechecked_lstat:
        is_sym, _is_d_probe, is_nonreg = _probe_target_lstat_kind(target_abs)
        if is_sym or (not is_dir and is_nonreg):
            return False

    target_posix = target_abs.path.as_posix() if IS_WINDOWS else target_abs.comparison_key
    target_norm = os.path.normcase(target_posix).replace("\\", "/") if IS_WINDOWS else target_posix
    target_name = target_abs.path.name
    return _matches_space_fast_core(
        comp,
        compiled_by_id,
        target_posix,
        target_norm,
        target_name,
        fast_roots,
        is_dir=is_dir,
        target_abs=target_abs,
        walk_ent=None,
        anc_cache=None,
        coords_cache=None,
    )


def _explain_space_match_recursive(
    comp: _SpcCompiledSpace,
    compiled_by_id: Mapping[SpaceId, _SpcCompiledSpace],
    target_abs: HostPath,
    proj_root: Optional[HostPath],
    control_roots: SpcControlPlaneRoots,
    *,
    is_dir: bool,
    prechecked_lstat: bool = False,
) -> SpaceMatchExplain:
    """接收編譯空間、映射與目標 HostPath -> 鎖外做 lstat、連結與保留區檢查，按深度彙整自身與遞迴 compose 診斷 -> 回傳 SpaceMatchExplain。"""
    sid = comp.spec.space_id
    if not prechecked_lstat:
        is_sym, _is_d_probe, is_nonreg = _probe_target_lstat_kind(target_abs)
        if is_sym:
            return SpaceMatchExplain(space_id=sid, matched=False, reason="symlink_rejected")
        if not is_dir and is_nonreg:
            return SpaceMatchExplain(space_id=sid, matched=False, reason="non_regular_file")

    cand_entries: list[tuple[SemanticUri, HostPath]] = []
    saw_ignored_segment = False
    saw_entry_descendant = False
    for res_ent in comp.resolved_entries:
        ent_hp = res_ent.host_path
        if ent_hp is None:
            continue
        rel_s = spc_compute_rel_str(target_abs.path, ent_hp.path)
        if rel_s is not None:
            if _has_intervening_symlink(target_abs.path, ent_hp.path, rel_str=rel_s):
                return SpaceMatchExplain(space_id=sid, matched=False, reason="symlink_rejected")
            if _has_ignored_space_segments(target_abs.path, ent_hp.path, is_dir=is_dir, rel_str=rel_s):
                saw_ignored_segment = True
                continue
            cand_entries.append((res_ent.uri, ent_hp))
        elif is_dir and bool(spc_compute_rel_str(ent_hp.path, target_abs.path)):
            saw_entry_descendant = True

    cand_entries.sort(key=lambda pair: len(pair[1].path.parts), reverse=True)
    best_failure: Optional[SpaceMatchExplain] = None
    pos_hit: Optional[SpaceMatchExplain] = None

    if cand_entries and sid.owner != "core":
        filtered_cands = [
            (u, h)
            for (u, h) in cand_entries
            if not spc_is_control_plane_reserved_path(
                target_abs,
                control_roots,
                entry_hp=h,
                owner=sid.owner,
                is_readonly_space=(sid.name == "readonly"),
                allow_source_core_read=(sid.name not in ("readonly", "gitignore") and u.scheme == "module.source"),
            )
        ]
        if len(filtered_cands) != len(cand_entries):
            saw_ignored_segment = True
        cand_entries = filtered_cands

    for ent_uri, ent_hp in cand_entries:
        own_exp = _explain_file_in_own_entry(comp, target_abs, ent_uri, ent_hp, proj_root, is_dir=is_dir)
        if own_exp.matched:
            pos_hit = own_exp
            break
        if own_exp.matched_exclude is not None or best_failure is None:
            best_failure = own_exp

    if pos_hit is None:
        enforce_owner_compose = sid.owner not in ("", "core")
        for pos_id in comp.pos_compose:
            if (
                enforce_owner_compose
                and pos_id.owner != sid.owner
                and not is_dir
                and spc_is_control_plane_reserved_path(
                    target_abs,
                    control_roots,
                    entry_hp=target_abs,
                    owner=sid.owner,
                    is_readonly_space=(sid.name == "readonly"),
                )
            ):
                saw_ignored_segment = True
                continue
            pos_exp = _explain_space_match_recursive(
                compiled_by_id[pos_id],
                compiled_by_id,
                target_abs,
                proj_root,
                control_roots,
                is_dir=is_dir,
                prechecked_lstat=True,
            )
            if pos_exp.matched:
                pos_hit = SpaceMatchExplain(
                    space_id=sid,
                    matched=True,
                    matched_entry=pos_exp.matched_entry,
                    matched_include=pos_exp.matched_include,
                    source_space=pos_exp.source_space if pos_exp.source_space is not None else pos_id,
                    reason="included",
                )
                break
            if best_failure is None and pos_exp.reason != "outside_entries":
                best_failure = SpaceMatchExplain(
                    space_id=sid,
                    matched=False,
                    matched_entry=pos_exp.matched_entry,
                    matched_exclude=pos_exp.matched_exclude,
                    source_space=pos_exp.source_space if pos_exp.source_space is not None else pos_id,
                    reason=pos_exp.reason,
                )

    if pos_hit is not None:
        for neg_id in comp.neg_compose:
            neg_exp = _explain_space_match_recursive(
                compiled_by_id[neg_id],
                compiled_by_id,
                target_abs,
                proj_root,
                control_roots,
                is_dir=is_dir,
                prechecked_lstat=True,
            )
            if neg_exp.matched:
                return SpaceMatchExplain(
                    space_id=sid,
                    matched=False,
                    matched_entry=pos_hit.matched_entry,
                    matched_exclude=f"!{neg_id}",
                    source_space=neg_id,
                    reason="excluded_by_compose",
                )
        return pos_hit

    if best_failure is not None:
        return best_failure
    if saw_ignored_segment:
        return SpaceMatchExplain(space_id=sid, matched=False, reason="excluded")
    if saw_entry_descendant:
        return SpaceMatchExplain(space_id=sid, matched=False, reason="ancestor_of_entry")
    return SpaceMatchExplain(space_id=sid, matched=False, reason="outside_entries")




def _load_stateless_dynamic_specs(dynamic_db_path: Optional[HostPath]) -> tuple[SpaceSpec, ...]:
    """接收可選 dynamic_db_path -> 優先讀取同行程活躍 SpaceRegistry 快照（避開 POSIX fcntl 同行程關檔釋鎖與 WAL -shm 破壞），跨行程始以獨立 SQLite 唯讀載入 dynamic_spaces -> 回傳有效 SpaceSpec tuple。"""
    if dynamic_db_path is None:
        return ()
    in_proc = _ActiveSpaceRegistries.peek_dynamic_specs(dynamic_db_path)
    if in_proc is not None:
        return in_proc
    raw_db = str(dynamic_db_path)
    if not os.path.isfile(raw_db) or is_symlink_or_reparse(raw_db) or has_symlink_raw_path(raw_db):
        return ()
    rows: list[tuple[object, object, object]] = []
    try:
        with closing(sqlite3.connect(raw_db, timeout=5.0)) as conn:
            cur = conn.execute("SELECT owner, name, spec_json FROM dynamic_spaces")
            rows = [(r[0], r[1], r[2]) for r in cur.fetchall()]
    except (OSError, sqlite3.Error):
        rows = []
    return _parse_dynamic_spec_rows(rows, skip_invalid=True)


def _purge_evicted_space_scan_state_tx(tx: WriteTransaction, evicted_sids: Sequence[SpaceId]) -> None:
    """接收 WriteTransaction 與逐出 SpaceId 序列 -> 交易內推進 gen_floor/pruned_gen 水位線並刪四張掃描表，有刪除則 bump generation -> 無回傳。"""
    bumped = False
    for ev_sid in sorted(set(evicted_sids), key=str):
        tk = str(ev_sid)
        snap_row = tx.query_one("SELECT generation FROM space_snapshots WHERE target_key = ?", (tk,))
        snap_gen = int(snap_row[0] or 0) if snap_row is not None and isinstance(snap_row[0], int) else 0
        raw_fl = tx.get_watermark(f"gen_floor:{tk}")
        cur_fl = int(raw_fl) if isinstance(raw_fl, str) and raw_fl.isdigit() else 0
        raw_pr = tx.get_watermark(f"pruned_gen:{tk}")
        cur_pr = int(raw_pr) if isinstance(raw_pr, str) and raw_pr.isdigit() else 0
        new_floor = max(cur_fl, cur_pr, snap_gen)
        if new_floor > 0:
            tx.set_watermark(f"gen_floor:{tk}", str(new_floor))
            tx.set_watermark(f"pruned_gen:{tk}", str(new_floor))
        del_cnt = tx.execute("DELETE FROM consumer_cursors WHERE target_key = ?", (tk,))
        del_cnt += tx.execute("DELETE FROM space_change_log WHERE target_key = ?", (tk,))
        del_cnt += tx.execute("DELETE FROM space_files WHERE target_key = ?", (tk,))
        del_cnt += tx.execute("DELETE FROM space_snapshots WHERE target_key = ?", (tk,))
        if del_cnt > 0:
            bumped = True
    if bumped:
        tx.mark_generation_bumped()


def _extract_space_dep_closure(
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


def _build_stateless_ro_bundles(
    vfs: KernelVfs,
    static_specs: Sequence[SpaceSpec],
    dynamic_db_path: Optional[HostPath],
    *,
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
) -> tuple[tuple[_SpcCompiledSpace, _SpcRegistrySnapshot], ...]:
    """接收 KernelVfs、靜態規格與可選庫路徑 -> 載入動態規格優先全量編譯取 readonly 空間，失敗則逐一抽閉包降級重編譯 -> 回傳編譯空間與快照 tuple。"""
    dyn_specs = _load_stateless_dynamic_specs(dynamic_db_path)
    try:
        full_snap = _compile_all_spaces(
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
        closure = _extract_space_dep_closure(ro_id, static_specs, dyn_specs)
        if closure is None:
            continue
        try:
            sub_snap = _compile_all_spaces(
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


@dataclass(frozen=True, slots=True)
class _CachedSpaceFileHash:
    """space_files 雜湊快取列（供 iter_files 跳過未變更檔案重複雜湊）。"""

    abs_path: str
    size_bytes: int
    mtime_ns: int
    content_hash: str


_ITER_RACY_CLEAN_WINDOW_NS: Final[int] = 20_000_000


def _load_cached_space_hashes(
    db: ModuleDatabase,
    target_key: str,
    expected_cfg_hash: str,
) -> tuple[int, dict[str, _CachedSpaceFileHash]]:
    """入db/target_key/config_hash->無鎖讀快照表雜湊快取（未建表回空）->回(updated_at_ns,快取表)"""
    try:
        with db.read_snapshot() as reader:
            snap_row = reader.query_one(
                "SELECT config_hash, updated_at_ns FROM space_snapshots WHERE target_key = ?",
                (target_key,),
            )
            if snap_row is None or str(snap_row[0]) != expected_cfg_hash:
                return (0, {})
            raw_updated = snap_row[1]
            updated_at_ns = raw_updated if type(raw_updated) is int else 0
            rows = reader.query_all(
                "SELECT rel_path, abs_path, size_bytes, mtime_ns, content_hash "
                "FROM space_files WHERE target_key = ?",
                (target_key,),
            )
    except YscbError:
        return (0, {})
    out: dict[str, _CachedSpaceFileHash] = {}
    for row in rows:
        rel_p, abs_p, sz, mt, ch = row
        if (
            type(rel_p) is str
            and type(abs_p) is str
            and type(ch) is str
            and type(sz) is int
            and type(mt) is int
            and ch
        ):
            out[rel_p] = _CachedSpaceFileHash(abs_p, sz, mt, ch)
    return (updated_at_ns, out)


def _collect_watched_closure(snap: _SpcRegistrySnapshot) -> set[SpaceId]:
    """入快照->收集具 watch 旗標空間與 pos_compose 遞移閉包->回 SpaceId 集合"""
    seed_stack: list[SpaceId] = [
        sid
        for sid, comp in snap.compiled_by_id.items()
        if sid.owner != "" and comp.spec.watch and sid.name not in ("gitignore", "readonly")
    ]
    watched_closure: set[SpaceId] = set()
    while seed_stack:
        cur_sid = seed_stack.pop()
        if cur_sid in watched_closure:
            continue
        watched_closure.add(cur_sid)
        cur_comp = snap.compiled_by_id.get(cur_sid)
        if cur_comp is not None:
            seed_stack.extend(cur_comp.pos_compose)
    return watched_closure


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
        self._snap: _SpcRegistrySnapshot = _compile_all_spaces(
            self._vfs,
            self._static_specs,
            _load_dynamic_specs_from_db(self._db),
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
        self._snap = _compile_all_spaces(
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
            dyn_specs = _load_dynamic_specs_from_db(self._db)
            compiled_snap = _compile_all_spaces(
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
                preview_snap = _compile_all_spaces(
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
                preview_snap = _compile_all_spaces(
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
                        _purge_evicted_space_scan_state_tx(tx, evicted)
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
                preview_snap = _compile_all_spaces(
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
                        _purge_evicted_space_scan_state_tx(tx, evicted_all)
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
        target_norm = _target_norm_for_fast_prefix(target_hp)
        if not _target_under_any_prefix(target_norm, pos_prefixes):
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

        file_recs = _evaluate_space_file_set(comp.spec.space_id, snap.compiled_by_id, snap.fast_roots, {})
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
            _load_cached_space_hashes(self._db, str(comp.spec.space_id), cfg_hash)
            if cfg_hash
            else (0, {})
        )
        now_ns = time.time_ns()
        racy_now_floor = now_ns - _ITER_RACY_CLEAN_WINDOW_NS
        racy_prev_floor = updated_at_ns - _ITER_RACY_CLEAN_WINDOW_NS if updated_at_ns > 0 else 0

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

    def iter_raw_files(self, space_id: SpaceId | str, *, pattern: Optional[str] = None) -> Iterator[SpaceFileEntry]:
        """接收空間識別與可選 glob pattern -> 鎖外剪枝掃描排序，不計算內容雜湊（content_hash=''）-> 回傳迭代器，未註冊或壞樣式拋錯。"""
        _, _, matched_recs = self._iter_matched_file_records(space_id, pattern=pattern)

        def _gen() -> Iterator[SpaceFileEntry]:
            for rec in matched_recs:
                yield SpaceFileEntry(
                    rel_path=rec.rel_path,
                    abs_path=rec.abs_path,
                    size_bytes=rec.size_bytes,
                    mtime_ns=rec.mtime_ns,
                    content_hash="",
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
        watched_closure = _collect_watched_closure(snap)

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
        watched_closure = _collect_watched_closure(snap)
        if not watched_closure:
            return False
        dir_key = dir_hp.comparison_key.rstrip("/\\")
        dir_sep = f"{dir_key}{os.sep}"
        # core 自身控制面內部運行目錄由精確 HostPath 保護（若某被監看空間顯式以之為入口或子入口則放行）
        yscb_root = snap.control_roots.yscb_root
        matched_internal_key: Optional[str] = None
        if yscb_root is not None:
            yr_key = yscb_root.comparison_key.rstrip("/\\")
            for sub in (".modules", ".cache", ".venv", ".snapshots", ".mirror", ".config.local", "config.local", ".storage.local", "storage.local", ".build"):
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
            if not blocked_by_internal and not _is_dir_pruned_for_space(comp, dir_hp, best_hp, snap.proj_root):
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
        _validate_stateless_ro_args(vfs, dynamic_db_path, reserved_filter, "build_stateless_readonly_matcher")
        get_bundles = _make_refreshable_ro_bundle_getter(
            vfs,
            static_specs,
            dynamic_db_path,
            authorized_readonly_schemes=authorized_readonly_schemes,
        )
        if dynamic_db_path is None and not get_bundles():
            return lambda _hp: False

        def _matches_ro(hp: HostPath) -> bool:
            return any(_matches_ro_bundle_entry(comp, b_snap, hp, reserved_filter) for comp, b_snap in get_bundles())

        return _matches_ro

    @staticmethod
    def build_stateless_readonly_owner_matcher(
        vfs: KernelVfs,
        *,
        static_specs: Sequence[SpaceSpec] = (),
        dynamic_db_path: Optional[HostPath] = None,
        reserved_filter: Optional[Callable[[HostPath, str], bool]] = None,
        authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
    ) -> Callable[[HostPath, str], bool]:
        """接收 KernelVfs、靜態規格、可選庫路徑與過濾器 -> 驗純型別後編譯判定路徑「唯一隸屬呼叫端模組 readonly 空間且無共享」之閉包（隨動態庫刷新）；型別不符拋 ValueError。"""
        _validate_stateless_ro_args(vfs, dynamic_db_path, reserved_filter, "build_stateless_readonly_owner_matcher")
        get_bundles = _make_refreshable_ro_bundle_getter(
            vfs,
            static_specs,
            dynamic_db_path,
            authorized_readonly_schemes=authorized_readonly_schemes,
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
                    if _matches_ro_bundle_entry(
                        comp, b_snap, hp, reserved_filter, propagate_errors=True
                    ):
                        if comp.spec.space_id.owner == caller_owner:
                            matched_caller = True
                        else:
                            return False
            except YscbError:
                # Why: Fail-Closed 極性——無論呼叫端或他方擁有者空間包發生 YscbError 一律拒授權，防誤開寫入穿透。
                return False
            return matched_caller

        return _matches_exclusive_owner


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


def _compute_ro_refresh_token(dynamic_db_path: HostPath) -> tuple[str, object]:
    """優先以同行程活躍 SpaceRegistry 記憶體動態規格為快取指紋，跨行程則回退 SQLite 檔案 stat 指紋。"""
    in_proc = _ActiveSpaceRegistries.peek_dynamic_specs(dynamic_db_path)
    if in_proc is not None:
        return ("mem", in_proc)
    return ("disk", _stat_dynamic_db_token(dynamic_db_path))


def _make_refreshable_ro_bundle_getter(
    vfs: KernelVfs,
    static_specs: Sequence[SpaceSpec],
    dynamic_db_path: Optional[HostPath],
    *,
    authorized_readonly_schemes: Optional[Mapping[str, frozenset[str]]] = None,
) -> Callable[[], tuple[tuple[_SpcCompiledSpace, _SpcRegistrySnapshot], ...]]:
    """建構惰性快取並隨同行程 SpaceRegistry 或 dynamic_db_path 變更自動重編之 readonly 空間包取得器。"""
    static_tuple = tuple(static_specs)
    if dynamic_db_path is None:
        initial_bundles = _build_stateless_ro_bundles(
            vfs,
            static_tuple,
            None,
            authorized_readonly_schemes=authorized_readonly_schemes,
        )
        return lambda: initial_bundles

    state_lock = threading.Lock()
    cached_token: list[Optional[tuple[str, object]]] = [None]
    cached_bundles: list[tuple[tuple[_SpcCompiledSpace, _SpcRegistrySnapshot], ...]] = [()]
    db_hp = dynamic_db_path

    def _get() -> tuple[tuple[_SpcCompiledSpace, _SpcRegistrySnapshot], ...]:
        cur_token = _compute_ro_refresh_token(db_hp)
        with state_lock:
            if cached_token[0] is not None and cur_token == cached_token[0]:
                return cached_bundles[0]
            rebuilt = _build_stateless_ro_bundles(
                vfs,
                static_tuple,
                db_hp,
                authorized_readonly_schemes=authorized_readonly_schemes,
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
    if not pos_prefixes or not _target_under_any_prefix(_target_norm_for_fast_prefix(hp), pos_prefixes):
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

def _space_path_matches_query(computed: Optional[SpacePath], query: SpacePath) -> bool:
    """接收計算可選 SpacePath 與查詢 SpacePath -> 純記憶體比對相等性（Windows 以 os.path.normcase 不分大小寫），無鎖無 I/O -> 回傳匹配 bool。"""
    if computed is None:
        return False
    if IS_WINDOWS:
        return os.path.normcase(str(computed)) == os.path.normcase(str(query))
    return computed == query


def _resolve_candidates_in_space(
    sid: SpaceId,
    sp: SpacePath,
    snap: _SpcRegistrySnapshot,
) -> list[HostPath]:
    """接收 SpaceId、SpacePath 與快照 -> 依專案根或前綴反推候選路徑，鎖外經 lstat、無連結與規則驗證後併 pos_compose 扣 neg_compose -> 回傳至多單一 HostPath 列表。"""
    comp = snap.compiled_by_id[sid]
    rel_str = str(sp)
    own_pairs = [(re_ent.uri, re_ent.host_path) for re_ent in comp.resolved_entries if re_ent.host_path is not None]

    own_cands: list[tuple[HostPath, SemanticUri, HostPath]] = []
    for ent_uri, base_hp in own_pairs:
        raw_b = str(base_hp)
        if is_symlink_or_reparse(raw_b):
            continue
        if base_hp.path.is_file():
            best_u, best_h = _select_deepest_entry_pair(base_hp.path, (ent_uri, base_hp), own_pairs)
            if _space_path_matches_query(_compute_space_rel_path(base_hp, best_h, best_u, snap.proj_root), sp):
                own_cands.append((base_hp, ent_uri, base_hp))
            continue
        if snap.proj_root is not None:
            under_proj = spc_compute_rel_str(base_hp.path, snap.proj_root.path) is not None
            anc_of_proj = (not under_proj) and bool(spc_compute_rel_str(snap.proj_root.path, base_hp.path))
            if under_proj or anc_of_proj:
                try:
                    proj_cand = snap.proj_root.join(rel_str)
                    if spc_compute_rel_str(proj_cand.path, base_hp.path) is not None:
                        own_cands.append((proj_cand, ent_uri, base_hp))
                except ValueError:
                    pass
                if under_proj:
                    continue
        ext_pfx = base_hp.path.name
        if not is_valid_relative_segment(ext_pfx):
            ext_pfx = ent_uri.scheme.replace(".", "_")
        if is_valid_relative_segment(ext_pfx):
            pfx_slash = f"{ext_pfx}/"
            matches_pfx = (
                os.path.normcase(rel_str).startswith(os.path.normcase(pfx_slash))
                if IS_WINDOWS
                else rel_str.startswith(pfx_slash)
            )
            if matches_pfx:
                tail = rel_str[len(pfx_slash) :]
                if tail:
                    try:
                        own_cands.append((base_hp.join(tail), ent_uri, base_hp))
                    except ValueError:
                        pass
        else:
            try:
                own_cands.append((base_hp.join(rel_str), ent_uri, base_hp))
            except ValueError:
                pass

    matched_hps: list[HostPath] = []
    seen_hps: set[HostPath] = set()
    for cand_hp, ent_uri, ent_hp in own_cands:
        if cand_hp in seen_hps or is_atomic_staging_filename(cand_hp.path.name):
            continue
        if sid.owner != "core" and spc_is_control_plane_reserved_path(
            cand_hp,
            snap.control_roots,
            entry_hp=ent_hp,
            owner=sid.owner,
            is_readonly_space=(sid.name == "readonly"),
            allow_source_core_read=(sid.name not in ("readonly", "gitignore") and ent_uri.scheme == "module.source"),
        ):
            continue
        raw_c = str(cand_hp)
        if is_symlink_or_reparse(raw_c):
            continue
        try:
            st = os.lstat(raw_c)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        if _has_intervening_symlink(cand_hp.path, ent_hp.path) or _has_ignored_space_segments(
            cand_hp.path, ent_hp.path, is_dir=False
        ):
            continue
        best_uri, best_hp = _select_deepest_entry_pair(cand_hp.path, (ent_uri, ent_hp), own_pairs)
        if not _space_path_matches_query(_compute_space_rel_path(cand_hp, best_hp, best_uri, snap.proj_root), sp):
            continue
        if _is_file_matched_in_own_space(comp, cand_hp, best_hp, snap.proj_root):
            seen_hps.add(cand_hp)
            matched_hps.append(cand_hp)

    enforce_owner_compose = sid.owner not in ("", "core")
    for pos_id in comp.pos_compose:
        for child_hp in _resolve_candidates_in_space(pos_id, sp, snap):
            if (
                enforce_owner_compose
                and pos_id.owner != sid.owner
                and spc_is_control_plane_reserved_path(
                    child_hp,
                    snap.control_roots,
                    entry_hp=child_hp,
                    owner=sid.owner,
                    is_readonly_space=(sid.name == "readonly"),
                )
            ):
                continue
            if child_hp not in seen_hps:
                seen_hps.add(child_hp)
                matched_hps.append(child_hp)

    if comp.neg_compose and matched_hps:
        survived: list[HostPath] = []
        for cand_hp in matched_hps:
            if any(
                _matches_space_fast_recursive(
                    snap.compiled_by_id[neg_id],
                    snap.compiled_by_id,
                    cand_hp,
                    snap.fast_roots,
                    is_dir=False,
                )
                for neg_id in comp.neg_compose
            ):
                continue
            survived.append(cand_hp)
        return survived[:1]
    return matched_hps[:1]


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

    def iter_raw_files(
        self,
        space_id: SpaceId,
        *,
        cancel_token: Optional[CancellationToken] = None,
    ) -> tuple[SpcRawFileRecord, ...]:
        """接收 SpaceId 與可選 CancellationToken -> 驗空間存在後於綁定快照無鎖執行 scandir/lstat 剪枝掃描（不算雜湊） -> 回傳有序 SpcRawFileRecord tuple，未註冊或取消拋錯。"""
        _ = self.get_space(space_id)
        recs = _evaluate_space_file_set(
            space_id,
            self._snap.compiled_by_id,
            self._snap.fast_roots,
            {},
            cancel_token=cancel_token,
        )
        return tuple(sorted(recs, key=lambda r: str(r.rel_path)))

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
