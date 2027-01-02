"""職責:守護進程髒路徑累積器、core模組樹雜湊快照、離線同步指紋與空間監視根解析。
信任:全程禁符號連結走訪與無跟隨讀取,防範偽造或跨界路徑。
並發:DirtyPathsAccumulator以獨立Lock解耦監視回呼與Daemon主條件變數。
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from typing import Final, Optional, Sequence

from core.execution.daemon.contracts import DaemonWatcherConfig
from core.execution.runtime import CORE_MODULE_ID, MODULES_DIRNAME, ConfigViewPort
from core.filesystem.fs import (
    IGNORED_FS_PREFIXES,
    has_symlink_raw_path,
    is_atomic_staging_filename,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    try_resolve_contained_subpath,
    walk_nonsymlink_dir_tree,
)
from core.foundation.json_strict import strict_parse_json_object
from core.foundation.primitives import IS_WINDOWS, HostPath, ModuleId

_MAX_OFFLINE_FP_FILE_BYTES: Final[int] = 262144
_CORE_TREE_RACY_WINDOW_NS: Final[int] = 1_000_000_000


def extract_module_id_under(p: HostPath, mods_root: Optional[Path]) -> Optional[ModuleId]:
    """入path/root->取首層非隱藏目錄轉ID->回ModuleId|None"""
    if mods_root is None:
        return None
    try:
        rel = p.path.relative_to(mods_root)
    except ValueError:
        return None
    if not rel.parts or rel.parts[0].startswith("."):
        return None
    try:
        return ModuleId(rel.parts[0])
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class DirtyBatch:
    """單趟排空之全量旗標與四類髒路徑frozenset"""

    reload_all: bool = False
    reload_modules: frozenset[ModuleId] = frozenset()
    module_paths: frozenset[HostPath] = frozenset()
    config_paths: frozenset[HostPath] = frozenset()
    notify_config_paths: frozenset[HostPath] = frozenset()
    space_paths: frozenset[HostPath] = frozenset()

    @property
    def has_any(self) -> bool:
        """入self->判任一旗標或frozenset非空->回bool"""
        return bool(
            self.reload_all
            or self.reload_modules
            or self.module_paths
            or self.config_paths
            or self.notify_config_paths
            or self.space_paths
        )


class DirtyPathsAccumulator:
    """獨立Lock護髒路徑累積器,解耦監視與主鎖"""

    __slots__ = (
        "_lock",
        "_reload_all",
        "_reload_modules",
        "_module_paths",
        "_config_paths",
        "_notify_config_paths",
        "_space_paths",
    )

    def __init__(self) -> None:
        """入self->建Lock/全量旗標/四類set->回None"""
        self._lock, self._reload_all = threading.Lock(), False
        self._reload_modules: set[ModuleId] = set()
        self._module_paths: set[HostPath] = set()
        self._config_paths: set[HostPath] = set()
        self._notify_config_paths: set[HostPath] = set()
        self._space_paths: set[HostPath] = set()

    @property
    def has_pending(self) -> bool:
        """入self->加鎖判待處理重載或路徑->回bool"""
        with self._lock:
            return bool(
                self._reload_all
                or self._reload_modules
                or self._module_paths
                or self._config_paths
                or self._notify_config_paths
                or self._space_paths
            )

    def add_reload(self, modules: frozenset[ModuleId]) -> None:
        """入modules->加鎖併入或空集標全量->回None"""
        with self._lock:
            if modules:
                self._reload_modules.update(modules)
            else:
                self._reload_all = True

    def add_paths(self, kind: str, paths: frozenset[HostPath]) -> None:
        """入kind/paths->非空加鎖併入set->回None"""
        if not paths:
            return
        with self._lock:
            {
                "module": self._module_paths,
                "config": self._config_paths,
                "notify_config": self._notify_config_paths,
                "space": self._space_paths,
            }[kind].update(paths)

    def drain(self, *, modules_only: bool = False) -> DirtyBatch:
        """入modules_only->加鎖取快照清set->回DirtyBatch"""
        with self._lock:
            batch = DirtyBatch(
                reload_all=self._reload_all,
                reload_modules=frozenset(self._reload_modules),
                module_paths=frozenset(self._module_paths),
                config_paths=frozenset() if modules_only else frozenset(self._config_paths),
                notify_config_paths=frozenset() if modules_only else frozenset(self._notify_config_paths),
                space_paths=frozenset() if modules_only else frozenset(self._space_paths),
            )
            self._reload_all = False
            self._reload_modules.clear()
            self._module_paths.clear()
            if not modules_only:
                self._config_paths.clear()
                self._notify_config_paths.clear()
                self._space_paths.clear()
            return batch

    def drain_config_paths(self) -> frozenset[HostPath]:
        """入self->加鎖排空_config_paths->回frozenset"""
        with self._lock:
            cfg = frozenset(self._config_paths)
            self._config_paths.clear()
            return cfg

    def drain_notify_config_paths(self) -> frozenset[HostPath]:
        """入self->加鎖排空_notify_config_paths->回frozenset"""
        with self._lock:
            ncfg = frozenset(self._notify_config_paths)
            self._notify_config_paths.clear()
            return ncfg

    def clear_all_modules(self) -> None:
        """入self->加鎖清全量旗標與模組set->回None"""
        with self._lock:
            self._reload_all = False
            self._reload_modules.clear()
            self._module_paths.clear()

    def prune_modules(self, mods: frozenset[ModuleId], mods_root: Optional[Path]) -> None:
        """入mods/root->加鎖剔匹配模組與路徑->回None"""
        if not mods:
            return
        with self._lock:
            self._reload_modules.difference_update(mods)
            if mods_root is not None:
                self._module_paths = {p for p in self._module_paths if extract_module_id_under(p, mods_root) not in mods}

    def has_explicit_core_reload(self) -> bool:
        """入self->加鎖判_reload_modules含core->回bool"""
        with self._lock:
            return CORE_MODULE_ID in self._reload_modules


def _canonical_core_manifest_digest(raw: bytes) -> bytes:
    """入manifest原始bytes->正規化預設欄位算SHA-256防回滾誤報->回bytes"""
    try:
        doc = dict(strict_parse_json_object(raw.decode("utf-8")))
    except (UnicodeDecodeError, ValueError):
        return hashlib.sha256(raw).digest()
    if doc.get("schema_version") == 2:
        doc.pop("schema_version", None)
    if doc.get("dependencies") == {}:
        doc.pop("dependencies", None)
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")).digest()


@dataclass(frozen=True, slots=True)
class CoreFileStatEntry:
    """核心模組檔案雜湊快取條目"""

    size: int
    mtime_ns: int
    ctime_ns: int
    ino: int
    digest: bytes


def scan_core_module_tree(
    workspace_root: HostPath,
    *,
    stat_cache: Optional[dict[str, CoreFileStatEntry]] = None,
) -> dict[str, bytes]:
    """入root與可選stat快取->禁symlink走訪並重用未異動檔案之SHA-256純記憶體快照->回dict"""
    core_hp = try_resolve_contained_subpath(workspace_root, MODULES_DIRNAME, str(CORE_MODULE_ID))
    if core_hp is None or not os.path.isdir(str(core_hp)):
        if stat_cache is not None:
            stat_cache.clear()
        return {}
    core_root_str = str(core_hp)
    snap: dict[str, bytes] = {}
    next_cache: dict[str, CoreFileStatEntry] = {}
    now_ns = time.time_ns()
    for cur_dir, entries in walk_nonsymlink_dir_tree(core_root_str):
        for ent in sorted(entries, key=lambda e: e.name):
            if ent.name.startswith(IGNORED_FS_PREFIXES) or is_atomic_staging_filename(ent.name) or ent.name.endswith(".pyc"):
                continue
            try:
                if ent.is_symlink() or (IS_WINDOWS and is_symlink_or_reparse(ent.path)) or not ent.is_file(follow_symlinks=False):
                    continue
                st = ent.stat(follow_symlinks=False)
            except OSError:
                continue
            rel_key = os.path.relpath(os.path.join(cur_dir, ent.name), core_root_str).replace("\\", "/")
            if (
                stat_cache is not None
                and rel_key != "manifest.json"
                and (now_ns - st.st_mtime_ns) >= _CORE_TREE_RACY_WINDOW_NS
            ):
                cached = stat_cache.get(rel_key)
                if (
                    cached is not None
                    and cached.size == st.st_size
                    and cached.mtime_ns == st.st_mtime_ns
                    and cached.ctime_ns == st.st_ctime_ns
                    and cached.ino == st.st_ino
                ):
                    snap[rel_key] = cached.digest
                    next_cache[rel_key] = cached
                    continue
            try:
                raw = read_nofollow_regular_bytes(ent.path)
            except OSError:
                continue
            if raw is None:
                continue
            digest = _canonical_core_manifest_digest(raw) if rel_key == "manifest.json" else hashlib.sha256(raw).digest()
            snap[rel_key] = digest
            next_cache[rel_key] = CoreFileStatEntry(st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino, digest)
    if stat_cache is not None:
        stat_cache.clear()
        stat_cache.update(next_cache)
    return snap


def compute_offline_sync_fingerprint(
    workspace_root: HostPath,
    config_watch_roots: Sequence[HostPath],
) -> tuple[str, bool]:
    """入工作區根與組態監視根->雜湊組態檔與.modules/*/manifest.json供開機離線漂移比對->回(sha256 hex, has_any_files)"""
    h = hashlib.sha256()
    file_count = 0

    def _feed_file(label: str, path_str: str) -> None:
        nonlocal file_count
        if is_symlink_or_reparse(path_str):
            return
        try:
            st = os.lstat(path_str)
        except OSError:
            return
        file_count += 1
        h.update(f"F:{label}:{st.st_size}:".encode("utf-8"))
        if st.st_size <= _MAX_OFFLINE_FP_FILE_BYTES:
            try:
                raw = read_nofollow_regular_bytes(path_str, max_bytes=_MAX_OFFLINE_FP_FILE_BYTES)
            except OSError:
                raw = None
            if raw is not None:
                h.update(hashlib.sha256(raw).digest())
                return
        h.update(f"MT:{st.st_mtime_ns}".encode("utf-8"))

    for root in sorted(config_watch_roots, key=str):
        raw_root = str(root)
        if not os.path.lexists(raw_root) or is_symlink_or_reparse(raw_root):
            h.update(f"M:{raw_root}\n".encode("utf-8"))
            continue
        if os.path.isfile(raw_root):
            _feed_file(raw_root, raw_root)
        elif os.path.isdir(raw_root):
            collected: list[tuple[str, str]] = []
            for _dir_p, dir_ents in walk_nonsymlink_dir_tree(raw_root):
                for d_ent in dir_ents:
                    if d_ent.name.startswith(IGNORED_FS_PREFIXES) or is_atomic_staging_filename(d_ent.name):
                        continue
                    if d_ent.is_symlink() or not d_ent.is_file(follow_symlinks=False):
                        continue
                    rel_p = os.path.relpath(d_ent.path, raw_root).replace("\\", "/")
                    collected.append((rel_p, d_ent.path))
            for rel_p, full_p in sorted(collected, key=lambda pair: pair[0]):
                _feed_file(f"{raw_root}/{rel_p}", full_p)

    mod_root = try_resolve_contained_subpath(workspace_root, MODULES_DIRNAME)
    if mod_root is not None and os.path.isdir(str(mod_root)) and not is_symlink_or_reparse(str(mod_root)):
        try:
            with os.scandir(str(mod_root)) as it:
                ents = sorted(it, key=lambda e: e.name)
        except OSError:
            ents = []
        for ent in ents:
            if ent.name.startswith(".") or ent.is_symlink() or is_symlink_or_reparse(ent.path) or not ent.is_dir(follow_symlinks=False):
                continue
            mf_hp = try_resolve_contained_subpath(mod_root, ent.name, "manifest.json")
            if mf_hp is not None and os.path.isfile(str(mf_hp)):
                _feed_file(f"mod:{ent.name}/manifest.json", str(mf_hp))
    return (h.hexdigest(), file_count > 0)


def resolve_effective_space_watch_roots(
    config_view: Optional[ConfigViewPort],
    default_roots: tuple[HostPath, ...],
) -> tuple[HostPath, ...]:
    """入組態視圖與預設監視根->讀取動態空間監視根並過濾無連結存在的絕對目錄->回HostPath元組"""
    if config_view is not None:
        try:
            raw_roots = config_view.get_module_value(CORE_MODULE_ID, "_yscb_space_watch_roots", None)
        except (Exception, SystemExit, GeneratorExit):
            raw_roots = None
        if isinstance(raw_roots, (list, tuple)):
            resolved: list[HostPath] = []
            for item in raw_roots:
                if isinstance(item, HostPath):
                    resolved.append(item)
                elif type(item) is str:
                    clean = item.strip()
                    if not clean:
                        continue
                    cand = Path(clean)
                    if not cand.is_absolute() or ((cand.drive or cand.anchor) and not cand.is_absolute()):
                        continue
                    try:
                        if has_symlink_raw_path(clean) or is_symlink_or_reparse(clean):
                            continue
                        resolved.append(HostPath(clean))
                    except (OSError, RuntimeError, ValueError):
                        continue
            return tuple(resolved)
    return default_roots


def space_watcher_ignored_dirs(
    workspace_root: HostPath,
    watch_cfg: DaemonWatcherConfig,
    space_roots: Sequence[HostPath],
) -> frozenset[str]:
    """入工作區根、監視組態與空間根序列->回傳顯式忽略目錄集(未注入dir_pruner時補嵌套yscb_root)->回frozenset"""
    extra: set[str] = set(watch_cfg.space_ignored_dir_names)
    if watch_cfg.space_dir_pruner is None:
        ws_name = workspace_root.path.name
        if ws_name and any(
            workspace_root != r and r.path in workspace_root.path.parents
            for r in space_roots
        ):
            extra.add(ws_name)
    return frozenset(extra)
