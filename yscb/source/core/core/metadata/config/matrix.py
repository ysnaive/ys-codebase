"""職責：負責宿主與模組 2x2 組態離線讀寫、Schema 驗證、機密遮罩、.tmpl 部署與指紋；不管 manifest、SnapshotVault 或 project://。
信任邊界：磁碟 JSON、config.schema.json、.tmpl 與環境變數屬不可信輸入，經 filesystem.fs 防 symlink、4MiB 與 $ref 預算驗證；HostPath、ModuleId 與 DataclassCodec 屬已驗邊界。
並發與 I/O：讀持 RLock(_guard) 搭雙重 stat 防髒快取；寫依序持 _guard 與 FileLock(config_store.lock)，原子落盤且 config.local 採 0o700/0o600，零依賴 ScopedVfs。
"""

from __future__ import annotations

from contextlib import contextmanager

import dataclasses
from dataclasses import dataclass
import hashlib
import json
import os
import stat
import threading
import time
from types import MappingProxyType
from typing import Final, Iterator, Mapping, Optional, TypeVar

from core.filesystem.fs import (
    IGNORED_FS_PREFIXES,
    MAX_JSON_FILE_BYTES,
    FileLock,
    atomic_write_bytes,
    atomic_write_json,
    ensure_private_dir,
    has_symlink_raw_path,
    is_atomic_staging_filename,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    resolve_contained_subpath,
    try_resolve_contained_subpath,
)
from core.foundation.codec import DataclassCodec, resolve_dataclass_init_hints
from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary
from core.foundation.json_strict import (
    JsonObject,
    JsonValue,
    MutableJsonObject,
    strict_parse_json_object,
)
from core.foundation.primitives import (
    IS_WINDOWS,
    HostPath,
    ModuleId,
    SemVer4,
    require_pure_bool,
    require_pure_str,
)
from core.metadata.config.infill import (
    cfg_clone_json_object,
    cfg_clone_json_value,
    cfg_deep_merge_json_objects,
    infill_json_object,
)
from core.metadata.config.manifest import CFG_RESERVED_NON_MODULE_IDS, cfg_assert_not_reserved_module_id
from core.metadata.config.schema_validator import (
    _cfg_extract_literal_schema_props_from_doc,
    cfg_extract_schema_defaults_and_literals,
    _cfg_validate_json_schema_node,
    extract_json_schema_defaults,
)
from core.metadata.config.secrets import (
    cfg_build_secret_context,
    _cfg_redact_merged_node,
    _cfg_strip_local_secrets,
)
from core.metadata.config.templates import (
    _CFG_TMPL_SUFFIX,
    cfg_collect_dir_fingerprints,
    cfg_collect_staging_templates,
    _cfg_hash_single_config_file,
)

TConfig = TypeVar("TConfig")

_CFG_HOST_FILENAME: Final[str] = "yscb.config.json"
_CFG_HOST_LOCAL_FILENAME: Final[str] = "yscb.config.local.json"
_CFG_PROJECT_DIRNAME: Final[str] = "config"
_CFG_LOCAL_DIRNAME: Final[str] = "config.local"
_CFG_MODULES_DIRNAME: Final[str] = ".modules"
_CFG_MOD_PROJECT_FILENAME: Final[str] = "config.project.json"
_CFG_MOD_LOCAL_FILENAME: Final[str] = "config.local.json"
_CFG_MOD_SCHEMA_FILENAME: Final[str] = "config.schema.json"
_CFG_HOST_LOCAL_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(
    {"yscb_root", "default_provider"}
)
_CFG_LOCAL_FILE_MODE: Final[int] = 0o600
_CFG_MODULE_CACHE_MAX: Final[int] = 256


@dataclass(frozen=True, slots=True)
class _CfgStatSignature:
    """無跟隨 stat 簽章(frozen/slots)；symlink 以 -1 阻斷快取。"""
    exists: bool
    mtime_ns: int = 0
    size: int = 0
    ino: int = 0
    is_symlink: bool = False


@dataclass(frozen=True, slots=True)
class _CfgModuleCacheEntry:
    """模組快取槽(frozen/slots)，僅於 _guard 內存取簽章與 dict。"""
    proj_sig: _CfgStatSignature
    local_sig: _CfgStatSignature
    schema_sig: _CfgStatSignature
    merged: MutableJsonObject


def _cfg_stat_signature(target: HostPath) -> _CfgStatSignature:
    """入 target: HostPath -> 無跟隨 stat 標記 symlink -> 回 _CfgStatSignature，缺檔不拋錯。"""
    raw = str(target)
    if has_symlink_raw_path(raw) or is_symlink_or_reparse(raw):
        return _CfgStatSignature(exists=True, mtime_ns=-1, size=-1, ino=-1, is_symlink=True)
    try:
        st = os.stat(raw, follow_symlinks=False)
    except OSError:
        return _CfgStatSignature(exists=False)
    if not stat.S_ISREG(st.st_mode):
        return _CfgStatSignature(exists=True, mtime_ns=-1, size=-1, ino=-1)
    return _CfgStatSignature(
        exists=True,
        mtime_ns=st.st_mtime_ns,
        size=st.st_size,
        ino=st.st_ino,
    )


def _cfg_require_host_path(val: object, label: str) -> HostPath:
    """入 val, label -> 驗 HostPath 且無 symlink -> 回 HostPath，違規拋 YscbError。"""
    if not isinstance(val, HostPath):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"{label} must be HostPath, got {val!r}")
    if has_symlink_raw_path(str(val)):
        raise YscbError(ErrorCode.SECURITY_GATED, f"Refusing symlink {label}: {val}")
    return val


def _cfg_require_module_id(val: object) -> ModuleId:
    """入 val -> 驗為非保留 ModuleId 實例 -> 回 ModuleId，違規拋 YscbError。"""
    if not isinstance(val, ModuleId):
        raise YscbError(ErrorCode.CONFIG_INVALID, f"module_id must be ModuleId, got {val!r}")
    cfg_assert_not_reserved_module_id(val, "module_id")
    return val


def _cfg_validate_key_segments(key: object) -> tuple[str, ...]:
    """入 key -> 驗無空白邊界純 str 與點號段 -> 回 tuple[str, ...]，違規拋 YscbError。"""
    try:
        clean_key = require_pure_str(key, "config key", non_empty=True)
    except ValueError as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
    if clean_key != clean_key.strip():
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Invalid configuration key with leading or trailing whitespace: {clean_key!r}",
        )
    if "." not in clean_key:
        return (clean_key,)
    parts = tuple(clean_key.split("."))
    if any(not p or p != p.strip() for p in parts):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Invalid dotted configuration key with empty or padded segment: {clean_key!r}",
        )
    return parts


def _cfg_read_strict_json_file(
    root: HostPath,
    *parts: str,
    required: bool,
) -> Optional[MutableJsonObject]:
    """入 root, parts, required -> 防 symlink 讀<=4MiB 解析 JSON -> 回 dict/None 或拋錯。"""
    target = resolve_contained_subpath(root, *parts)
    raw_target = str(target)
    if not os.path.lexists(raw_target):
        if required:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Missing required configuration file: {target}",
            )
        return None
    try:
        raw_bytes = read_nofollow_regular_bytes(raw_target, max_bytes=MAX_JSON_FILE_BYTES)
    except OSError as exc:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Failed reading configuration file '{target}': {safe_exception_summary(exc)}",
        ) from exc
    if raw_bytes is None:
        if has_symlink_raw_path(raw_target) or is_symlink_or_reparse(raw_target):
            raise YscbError(
                ErrorCode.SECURITY_GATED,
                f"Refusing symlinked configuration file: {target}",
            )
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Configuration path is not a readable bounded regular file: {target}",
        )
    try:
        return strict_parse_json_object(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Malformed JSON object in '{target}': {safe_exception_summary(exc)}",
        ) from exc









def _cfg_validate_against_loaded_schema(
    schema_doc: Optional[JsonObject],
    candidate_doc: JsonObject,
    *,
    defaults_doc: Optional[JsonObject] = None,
) -> None:
    """入已載入之可選 schema_doc 與候選組態 -> 覆疊預設值後驗證 JSON Schema 契約 -> 違規拋 YscbError。"""
    if schema_doc is None:
        return
    raw_defs = schema_doc.get("$defs")
    if not isinstance(raw_defs, Mapping):
        raw_defs = schema_doc.get("definitions")
    defs_map: JsonObject = raw_defs if isinstance(raw_defs, Mapping) else {}
    eff_defaults = defaults_doc if defaults_doc is not None else extract_json_schema_defaults(schema_doc, defs_map)
    effective_doc = cfg_deep_merge_json_objects(eff_defaults, candidate_doc)
    _cfg_validate_json_schema_node(effective_doc, schema_doc, defs_map, "")



def _cfg_ensure_private_local_dirs(yscb_root: HostPath, mod_id: ModuleId) -> None:
    """入 yscb_root, mod_id -> 以 ensure_private_dir 建 config.local/<mod>(0o700) -> 違規拋 YscbError。"""
    local_root = resolve_contained_subpath(yscb_root, _CFG_LOCAL_DIRNAME)
    mod_local_dir = resolve_contained_subpath(local_root, mod_id.value)
    ensure_private_dir(local_root)
    ensure_private_dir(mod_local_dir)


def _cfg_write_json_checked(
    dest: HostPath,
    payload: JsonObject,
    *,
    file_mode: Optional[int] = None,
) -> None:
    """入 dest, payload, file_mode -> 經 atomic_write_json 落盤 -> 失敗拋 YscbError(CONFIG_INVALID)。"""
    try:
        atomic_write_json(dest, payload, file_mode=file_mode)
    except YscbError:
        raise
    except (OSError, ValueError) as exc:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Failed writing configuration file '{dest}': {safe_exception_summary(exc)}",
        ) from exc










def _cfg_write_bytes_checked(dest: HostPath, data: bytes) -> None:
    """入 dest: HostPath, data: bytes -> 經 atomic_write_bytes 落盤 -> 失敗拋 YscbError。"""
    try:
        atomic_write_bytes(dest, data)
    except YscbError:
        raise
    except (OSError, ValueError) as exc:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Failed writing configuration file '{dest}': {safe_exception_summary(exc)}",
        ) from exc


def _cfg_extract_dataclass_defaults(schema_cls: type[object]) -> MutableJsonObject:
    """入 @dataclass schema_cls -> 求值 default/factory 經 DataclassCodec 編碼 -> 回 dict 或拋 YscbError。"""
    if not isinstance(schema_cls, type) or not dataclasses.is_dataclass(schema_cls):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Expected @dataclass configuration type, got {schema_cls!r}",
        )
    try:
        hints = resolve_dataclass_init_hints(schema_cls)
    except YscbError as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, exc.detail.message) from exc
    except (NameError, TypeError, ValueError) as exc:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"Invalid type annotations on {schema_cls.__name__}: {safe_exception_summary(exc)}",
        ) from exc
    defaults_out: MutableJsonObject = {}
    for fld in dataclasses.fields(schema_cls):
        if not fld.init:
            continue
        if fld.default is not dataclasses.MISSING:
            sample = fld.default
        elif fld.default_factory is not dataclasses.MISSING:
            try:
                sample = fld.default_factory()
            except Exception as exc:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Default factory failed on {schema_cls.__name__}.{fld.name}: {safe_exception_summary(exc)}",
                ) from exc
        else:
            continue
        try:
            if fld.name in hints:
                defaults_out[fld.name] = DataclassCodec.encode_typed(hints[fld.name], sample)
            else:
                defaults_out[fld.name] = DataclassCodec.encode(sample)
        except YscbError as exc:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Invalid default value on {schema_cls.__name__}.{fld.name}: {exc.detail.message}",
            ) from exc
    return defaults_out


def _cfg_decode_with_schema(
    schema_cls: type[TConfig],
    merged_doc: JsonObject,
) -> TConfig:
    """入 schema_cls 與 merged_doc -> 覆疊預設值經 DataclassCodec 解碼 -> 回 TConfig 或拋錯。"""
    base_defaults = _cfg_extract_dataclass_defaults(schema_cls)
    effective_doc = cfg_deep_merge_json_objects(base_defaults, merged_doc)
    try:
        return DataclassCodec.decode(schema_cls, effective_doc)
    except YscbError as exc:
        if exc.detail.code == ErrorCode.CONFIG_INVALID:
            raise
        raise YscbError(ErrorCode.CONFIG_INVALID, exc.detail.message) from exc
    except (TypeError, ValueError) as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, safe_exception_summary(exc)) from exc



def _cfg_expand_dotted_layer_keys(
    doc: Optional[JsonObject],
    *,
    literal_schema_props: frozenset[str] = frozenset(),
) -> MutableJsonObject:
    """入 doc 與字面鍵集 -> 深拷貝展開點號鍵為巢狀 dict(衝突保字面) -> 回 dict 或拋 YscbError。"""
    if not doc:
        return {}
    out: MutableJsonObject = {}
    dotted_items: list[tuple[str, tuple[str, ...], JsonValue]] = []
    for k, v in doc.items():
        if "." in k and k not in literal_schema_props:
            parts = tuple(k.split("."))
            if all(bool(p) for p in parts):
                dotted_items.append((k, parts, v))
                continue
        out[k] = cfg_clone_json_value(v, label="config layer value")
    for raw_k, parts, val in dotted_items:
        cur: MutableJsonObject = out
        conflict = False
        for seg in parts[:-1]:
            existing_seg = cur.get(seg)
            if existing_seg is None and seg not in cur:
                nxt: MutableJsonObject = {}
                cur[seg] = nxt
                cur = nxt
            elif isinstance(existing_seg, dict):
                cur = existing_seg
            else:
                conflict = True
                break
        if conflict:
            out[raw_k] = cfg_clone_json_value(val, label="config layer dotted fallback")
        else:
            leaf = parts[-1]
            cloned_leaf = cfg_clone_json_value(val, label="config layer dotted value")
            existing_leaf = cur.get(leaf)
            if isinstance(existing_leaf, dict) and isinstance(cloned_leaf, dict):
                cur[leaf] = cfg_deep_merge_json_objects(existing_leaf, cloned_leaf)
            else:
                cur[leaf] = cloned_leaf
    return out


def _cfg_apply_set_key(
    doc: MutableJsonObject,
    raw_key: str,
    parts: tuple[str, ...],
    cloned_val: JsonValue,
) -> None:
    """入 doc, raw_key, parts, cloned_val -> 寫字面鍵或建巢狀 dict 寫入 -> 非 dict 段拋 YscbError。"""
    if len(parts) == 1 or raw_key in doc:
        doc[raw_key] = cloned_val
        return
    cur: MutableJsonObject = doc
    for seg in parts[:-1]:
        if seg not in cur:
            nxt: MutableJsonObject = {}
            cur[seg] = nxt
            cur = nxt
            continue
        existing_sub = cur[seg]
        if not isinstance(existing_sub, dict):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Cannot set nested key {raw_key!r}: segment {seg!r} holds non-object value.",
            )
        cur = existing_sub
    cur[parts[-1]] = cloned_val


def _cfg_apply_unset_key(
    doc: MutableJsonObject,
    raw_key: str,
    parts: tuple[str, ...],
) -> bool:
    """入 doc, raw_key, parts -> 刪除目標鍵並向上修剪空 dict -> 有移除回 True，缺鍵回 False。"""
    if raw_key in doc:
        del doc[raw_key]
        return True
    if len(parts) == 1:
        return False
    trail: list[tuple[MutableJsonObject, str]] = []
    cur: MutableJsonObject = doc
    for seg in parts[:-1]:
        nxt = cur.get(seg)
        if not isinstance(nxt, dict):
            return False
        trail.append((cur, seg))
        cur = nxt
    leaf = parts[-1]
    if leaf not in cur:
        return False
    del cur[leaf]
    for parent_map, child_key in reversed(trail):
        child_obj = parent_map.get(child_key)
        if isinstance(child_obj, dict) and not child_obj:
            del parent_map[child_key]
        else:
            break
    return True



@dataclass(frozen=True, slots=True)
class InstalledModuleRecord:
    """已安裝模組 SemVer4、時間與來源不可變值物件(frozen/slots)。"""

    version: SemVer4
    installed_at: str
    provider: str

    def __post_init__(self) -> None:
        """初始化驗證 -> 驗 version 為 SemVer4 且 installed_at/provider 非空 str -> 違規拋 YscbError。"""
        if not isinstance(self.version, SemVer4):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"InstalledModuleRecord.version must be SemVer4, got {self.version!r}",
            )
        try:
            require_pure_str(self.installed_at, "InstalledModuleRecord.installed_at", non_empty=True)
            require_pure_str(self.provider, "InstalledModuleRecord.provider", non_empty=True)
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc


@dataclass(frozen=True, slots=True)
class HostConfig:
    """宿主與 local 合併不可變值物件(frozen/slots)，installed_modules 以 MappingProxyType 凍結。"""

    yscb_root: str
    default_provider: str
    installed_modules: Mapping[ModuleId, InstalledModuleRecord]

    def __post_init__(self) -> None:
        """初始化驗證 -> 驗非空 str、非保留 ModuleId 並以 MappingProxyType 凍結 -> 違規拋 YscbError。"""
        try:
            require_pure_str(self.yscb_root, "HostConfig.yscb_root", non_empty=True)
            require_pure_str(self.default_provider, "HostConfig.default_provider", non_empty=True)
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
        if not isinstance(self.installed_modules, Mapping):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"HostConfig.installed_modules must be Mapping, got {type(self.installed_modules).__name__}",
            )
        frozen_mods: dict[ModuleId, InstalledModuleRecord] = {}
        for mod_id, rec in self.installed_modules.items():
            if not isinstance(mod_id, ModuleId):
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"HostConfig.installed_modules keys must be ModuleId, got {mod_id!r}",
                )
            cfg_assert_not_reserved_module_id(mod_id, "HostConfig.installed_modules key")
            if not isinstance(rec, InstalledModuleRecord):
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"HostConfig.installed_modules[{mod_id}] must be InstalledModuleRecord, got {rec!r}",
                )
            frozen_mods[mod_id] = rec
        object.__setattr__(self, "installed_modules", MappingProxyType(frozen_mods))


@dataclass(frozen=True, slots=True)
class ModuleConfigLayersSnapshot:
    """模組雙層組態來源與已設定本機機密鍵名快照（無鎖、不可變外殼）。"""

    project_layer: MutableJsonObject
    local_layer: MutableJsonObject
    configured_local_secrets: tuple[str, ...]


class ConfigStore:
    """實作 ConfigViewPort 之 2x2 組態管理器，綁無 symlink 雙根；以 _guard 與 FileLock 護快取與落盤。"""

    def __init__(self, *, host_dir: HostPath, yscb_root: HostPath) -> None:
        """入 host_dir, yscb_root -> 驗無 symlink HostPath 設 _guard(RLock) 與快取 -> 違規拋 YscbError。"""
        self._host_dir = _cfg_require_host_path(host_dir, "ConfigStore.host_dir")
        self._yscb_root = _cfg_require_host_path(yscb_root, "ConfigStore.yscb_root")
        self._guard = threading.RLock()
        self._write_lock_depth: int = 0
        self._module_cache: dict[ModuleId, _CfgModuleCacheEntry] = {}
        self._cached_fp_sig: Optional[bytes] = None
        self._cached_fp_val: Optional[str] = None

    @contextmanager
    def _config_write_lock(self, *, ensure_root: bool = False) -> Iterator[None]:
        """寫鎖 contextmanager -> 持 _guard 並取 config_store.lock(15s) -> 逾時拋 ILLEGAL_LOCK_REENTRANCY。"""
        with self._guard:
            f_lock: Optional[FileLock] = None
            if self._write_lock_depth == 0 and (ensure_root or os.path.isdir(str(self._yscb_root))):
                locks_dir = resolve_contained_subpath(self._yscb_root, ".cache", "locks")
                os.makedirs(str(locks_dir), exist_ok=True)
                lock_hp = resolve_contained_subpath(locks_dir, "config_store.lock")
                cand_lock = FileLock(lock_hp, allow_transitions=False)
                if not cand_lock.acquire(shared=False, blocking=True, timeout_sec=15.0):
                    raise YscbError(ErrorCode.ILLEGAL_LOCK_REENTRANCY, "Timed out acquiring ConfigStore write lock.")
                f_lock = cand_lock
            self._write_lock_depth += 1
            try:
                yield
            finally:
                self._cached_fp_sig = None
                self._cached_fp_val = None
                self._write_lock_depth -= 1
                if f_lock is not None:
                    f_lock.release()

    def _read_and_merge_module_layers(
        self,
        mod_id: ModuleId,
        *,
        tolerate_invalid_schema: bool,
    ) -> tuple[MutableJsonObject, Optional[JsonObject], frozenset[str]]:
        """入 mod_id 與 schema 容錯旗標 -> 讀三層組態與磁碟 Schema 並深度合併 -> 回 (merged, disk_schema, lit_props)。"""
        proj_doc = _cfg_read_strict_json_file(
            self._yscb_root,
            _CFG_PROJECT_DIRNAME,
            mod_id.value,
            _CFG_MOD_PROJECT_FILENAME,
            required=False,
        )
        local_doc = _cfg_read_strict_json_file(
            self._yscb_root,
            _CFG_LOCAL_DIRNAME,
            mod_id.value,
            _CFG_MOD_LOCAL_FILENAME,
            required=False,
        )
        if tolerate_invalid_schema:
            try:
                disk_schema = _cfg_read_strict_json_file(
                    self._yscb_root,
                    _CFG_MODULES_DIRNAME,
                    mod_id.value,
                    _CFG_MOD_SCHEMA_FILENAME,
                    required=False,
                )
            except YscbError:
                disk_schema = None
        else:
            disk_schema = _cfg_read_strict_json_file(
                self._yscb_root,
                _CFG_MODULES_DIRNAME,
                mod_id.value,
                _CFG_MOD_SCHEMA_FILENAME,
                required=False,
            )
        schema_defaults, lit_props = cfg_extract_schema_defaults_and_literals(disk_schema)
        proj_norm = _cfg_expand_dotted_layer_keys(proj_doc, literal_schema_props=lit_props)
        local_norm = _cfg_expand_dotted_layer_keys(local_doc, literal_schema_props=lit_props)
        merged = cfg_deep_merge_json_objects(
            cfg_deep_merge_json_objects(schema_defaults, proj_norm),
            local_norm,
        )
        return (merged, disk_schema, lit_props)

    def _get_module_merged_readonly_locked(self, mod_id: ModuleId) -> JsonObject:
        """須持 _guard -> 三檔 stat 命中則回快取，否則讀檔合併並於 stat 一致時快取 -> 回 JsonObject 或拋錯。"""
        proj_path = resolve_contained_subpath(
            self._yscb_root,
            _CFG_PROJECT_DIRNAME,
            mod_id.value,
            _CFG_MOD_PROJECT_FILENAME,
        )
        local_path = resolve_contained_subpath(
            self._yscb_root,
            _CFG_LOCAL_DIRNAME,
            mod_id.value,
            _CFG_MOD_LOCAL_FILENAME,
        )
        schema_path = resolve_contained_subpath(
            self._yscb_root,
            _CFG_MODULES_DIRNAME,
            mod_id.value,
            _CFG_MOD_SCHEMA_FILENAME,
        )
        racy_floor_ns = time.time_ns() - 2_000_000_000
        proj_sig = _cfg_stat_signature(proj_path)
        local_sig = _cfg_stat_signature(local_path)
        schema_sig = _cfg_stat_signature(schema_path)
        cached = self._module_cache.get(mod_id)
        if (
            cached is not None
            and cached.proj_sig == proj_sig
            and cached.local_sig == local_sig
            and cached.schema_sig == schema_sig
            and proj_sig.mtime_ns >= 0
            and local_sig.mtime_ns >= 0
            and schema_sig.mtime_ns >= 0
            and (not proj_sig.exists or proj_sig.mtime_ns < racy_floor_ns)
            and (not local_sig.exists or local_sig.mtime_ns < racy_floor_ns)
            and (not schema_sig.exists or schema_sig.mtime_ns < racy_floor_ns)
        ):
            return cached.merged
        merged, _disk_schema, _lit_props = self._read_and_merge_module_layers(
            mod_id,
            tolerate_invalid_schema=True,
        )
        post_proj_sig = _cfg_stat_signature(proj_path)
        post_local_sig = _cfg_stat_signature(local_path)
        post_schema_sig = _cfg_stat_signature(schema_path)
        if (
            proj_sig == post_proj_sig
            and local_sig == post_local_sig
            and schema_sig == post_schema_sig
            and post_proj_sig.mtime_ns >= 0
            and post_local_sig.mtime_ns >= 0
            and post_schema_sig.mtime_ns >= 0
            and (not post_proj_sig.exists or post_proj_sig.mtime_ns < racy_floor_ns)
            and (not post_local_sig.exists or post_local_sig.mtime_ns < racy_floor_ns)
            and (not post_schema_sig.exists or post_schema_sig.mtime_ns < racy_floor_ns)
        ):
            if mod_id not in self._module_cache and len(self._module_cache) >= _CFG_MODULE_CACHE_MAX:
                oldest_key = next(iter(self._module_cache))
                self._module_cache.pop(oldest_key, None)
            self._module_cache[mod_id] = _CfgModuleCacheEntry(
                proj_sig=post_proj_sig,
                local_sig=post_local_sig,
                schema_sig=post_schema_sig,
                merged=merged,
            )
        else:
            self._module_cache.pop(mod_id, None)
        return merged

    def load_host_config(self) -> HostConfig:
        """持 _guard 讀必填宿主檔與白名單 local 檔 -> 合併經 DataclassCodec 解碼 -> 回 HostConfig 或拋錯。"""
        with self._guard:
            base_doc = _cfg_read_strict_json_file(
                self._host_dir,
                _CFG_HOST_FILENAME,
                required=True,
            )
            if base_doc is None:
                raise YscbError(ErrorCode.CONFIG_INVALID, "Missing yscb.config.json")
            try:
                base_cfg = DataclassCodec.decode(HostConfig, base_doc)
            except YscbError as exc:
                if exc.detail.code == ErrorCode.CONFIG_INVALID:
                    raise
                raise YscbError(ErrorCode.CONFIG_INVALID, exc.detail.message) from exc
            except ValueError as exc:
                raise YscbError(ErrorCode.CONFIG_INVALID, safe_exception_summary(exc)) from exc
            local_doc = _cfg_read_strict_json_file(
                self._host_dir,
                _CFG_HOST_LOCAL_FILENAME,
                required=False,
            )
            if local_doc is None:
                return base_cfg
            unknown_local = sorted(set(local_doc.keys()) - _CFG_HOST_LOCAL_ALLOWED_KEYS)
            if unknown_local:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Unknown keys in {_CFG_HOST_LOCAL_FILENAME}: {unknown_local}",
                )
            effective = cfg_deep_merge_json_objects(base_doc, local_doc)
            try:
                return DataclassCodec.decode(HostConfig, effective)
            except YscbError as exc:
                if exc.detail.code == ErrorCode.CONFIG_INVALID:
                    raise
                raise YscbError(ErrorCode.CONFIG_INVALID, exc.detail.message) from exc
            except ValueError as exc:
                raise YscbError(ErrorCode.CONFIG_INVALID, safe_exception_summary(exc)) from exc

    def save_host_config(self, config: HostConfig) -> None:
        """入 HostConfig -> 編碼持寫鎖保留 local 同值基底純量、原子落盤清快取 -> 違規拋 YscbError。"""
        if not isinstance(config, HostConfig):
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"save_host_config requires HostConfig, got {config!r}",
            )
        try:
            encoded = DataclassCodec.encode_object(config, expected_type=HostConfig)
        except YscbError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, exc.detail.message) from exc
        with self._config_write_lock():
            base_doc = _cfg_read_strict_json_file(
                self._host_dir,
                _CFG_HOST_FILENAME,
                required=False,
            )
            local_doc = _cfg_read_strict_json_file(
                self._host_dir,
                _CFG_HOST_LOCAL_FILENAME,
                required=False,
            )
            out_doc: MutableJsonObject = dict(base_doc) if base_doc is not None else {}
            out_doc["installed_modules"] = encoded["installed_modules"]
            for scalar_key in ("yscb_root", "default_provider"):
                if (
                    base_doc is not None
                    and local_doc is not None
                    and scalar_key in local_doc
                    and scalar_key in base_doc
                    and encoded.get(scalar_key) == local_doc.get(scalar_key)
                ):
                    out_doc[scalar_key] = base_doc[scalar_key]
                else:
                    out_doc[scalar_key] = encoded[scalar_key]
            dest = resolve_contained_subpath(self._host_dir, _CFG_HOST_FILENAME)
            _cfg_write_json_checked(dest, out_doc)
            self._module_cache.clear()

    def get_module_dict(self, module_id: ModuleId) -> MutableJsonObject:
        """入 module_id -> 驗 ModuleId 持 _guard 取合併組態深拷貝 -> 回 MutableJsonObject 或拋錯。"""
        mod_id = _cfg_require_module_id(module_id)
        with self._guard:
            merged = self._get_module_merged_readonly_locked(mod_id)
            return cfg_clone_json_object(merged, label="module config")

    def get_module_value(
        self,
        module_id: ModuleId,
        key: str,
        default: JsonValue = None,
    ) -> JsonValue:
        """入 module_id, key, default -> 持 _guard 查巢狀或字面鍵 -> 回深拷貝值或 default，違規拋錯。"""
        mod_id = _cfg_require_module_id(module_id)
        parts = _cfg_validate_key_segments(key)
        clean_default = cfg_clone_json_value(default, label="default config value")
        with self._guard:
            merged = self._get_module_merged_readonly_locked(mod_id)
            if len(parts) > 1:
                cur_n: JsonValue = merged
                found_nested = True
                for seg in parts:
                    if isinstance(cur_n, Mapping) and seg in cur_n:
                        cur_n = cur_n[seg]
                    else:
                        found_nested = False
                        break
                if found_nested:
                    return cfg_clone_json_value(cur_n, label="module config value")
            if key in merged:
                return cfg_clone_json_value(merged[key], label="module config value")
            return clean_default

    def load_typed(self, module_id: ModuleId, config_cls: type[TConfig]) -> TConfig:
        """入 module_id, config_cls -> 合併組態覆疊預設值解碼 -> 回 TConfig 或拋 YscbError。"""
        mod_id = _cfg_require_module_id(module_id)
        merged = self.get_module_dict(mod_id)
        return _cfg_decode_with_schema(config_cls, merged)

    def _validate_and_persist_layer_locked(
        self,
        mod_id: ModuleId,
        *,
        local: bool,
        target_doc: MutableJsonObject,
        other_doc: JsonObject,
        lit_props: frozenset[str],
        disk_schema: Optional[JsonObject],
        schema_cls: Optional[type[object]] = None,
    ) -> None:
        """鎖內合併目標層與對側層、驗證 schema_cls/disk_schema、安全落盤並清快取 -> 無回傳或拋錯。"""
        other_expanded = _cfg_expand_dotted_layer_keys(other_doc, literal_schema_props=lit_props)
        cand_proj = other_expanded if local else target_doc
        cand_local = target_doc if local else other_expanded
        cand_merged = cfg_deep_merge_json_objects(cand_proj, cand_local)
        if schema_cls is not None:
            _cfg_decode_with_schema(schema_cls, cand_merged)
            if not local:
                _cfg_decode_with_schema(schema_cls, cand_proj)
        if disk_schema is not None:
            raw_defs = disk_schema.get("$defs")
            if not isinstance(raw_defs, Mapping):
                raw_defs = disk_schema.get("definitions")
            defs_map: JsonObject = raw_defs if isinstance(raw_defs, Mapping) else {}
            schema_defaults = extract_json_schema_defaults(disk_schema, defs_map)
            _cfg_validate_against_loaded_schema(
                disk_schema,
                cand_merged,
                defaults_doc=schema_defaults,
            )
            if not local:
                _cfg_validate_against_loaded_schema(
                    disk_schema,
                    cand_proj,
                    defaults_doc=schema_defaults,
                )
        dest = resolve_contained_subpath(
            self._yscb_root,
            _CFG_LOCAL_DIRNAME if local else _CFG_PROJECT_DIRNAME,
            mod_id.value,
            _CFG_MOD_LOCAL_FILENAME if local else _CFG_MOD_PROJECT_FILENAME,
        )
        if local:
            _cfg_ensure_private_local_dirs(self._yscb_root, mod_id)
        _cfg_write_json_checked(dest, target_doc, file_mode=_CFG_LOCAL_FILE_MODE if local else None)
        self._module_cache.pop(mod_id, None)

    def set_value(
        self,
        module_id: ModuleId,
        key: str,
        value: JsonValue,
        *,
        local: bool = False,
        schema_cls: Optional[type[object]] = None,
    ) -> None:
        """入 module_id, key, value, local, schema_cls -> 持寫鎖更新驗 Schema 落盤(0o600) -> 違規拋錯。"""
        mod_id = _cfg_require_module_id(module_id)
        parts = _cfg_validate_key_segments(key)
        try:
            require_pure_bool(local, "ConfigStore.set_value local")
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
        cloned_val = cfg_clone_json_value(value, label=f"ConfigStore.set_value[{key!r}]")
        with self._config_write_lock(ensure_root=True):
            proj_doc = (
                _cfg_read_strict_json_file(
                    self._yscb_root,
                    _CFG_PROJECT_DIRNAME,
                    mod_id.value,
                    _CFG_MOD_PROJECT_FILENAME,
                    required=False,
                )
                or {}
            )
            local_doc = (
                _cfg_read_strict_json_file(
                    self._yscb_root,
                    _CFG_LOCAL_DIRNAME,
                    mod_id.value,
                    _CFG_MOD_LOCAL_FILENAME,
                    required=False,
                )
                or {}
            )
            disk_schema = _cfg_read_strict_json_file(
                self._yscb_root,
                _CFG_MODULES_DIRNAME,
                mod_id.value,
                _CFG_MOD_SCHEMA_FILENAME,
                required=False,
            )
            try:
                lit_props = _cfg_extract_literal_schema_props_from_doc(disk_schema)
            except YscbError:
                lit_props = frozenset()
            clean_key = key.strip()
            eff_parts = (clean_key,) if clean_key in lit_props else parts
            target_doc = _cfg_expand_dotted_layer_keys(
                local_doc if local else proj_doc,
                literal_schema_props=lit_props,
            )
            _cfg_apply_set_key(target_doc, clean_key, eff_parts, cloned_val)
            self._validate_and_persist_layer_locked(
                mod_id,
                local=local,
                target_doc=target_doc,
                other_doc=proj_doc if local else local_doc,
                lit_props=lit_props,
                disk_schema=disk_schema,
                schema_cls=schema_cls,
            )

    def unset_value(
        self,
        module_id: ModuleId,
        key: str,
        *,
        local: bool = False,
    ) -> bool:
        """入 module_id, key, local -> 持寫鎖刪鍵剪空 dict、驗 Schema 落盤清快取 -> 回 bool 或拋錯。"""
        mod_id = _cfg_require_module_id(module_id)
        parts = _cfg_validate_key_segments(key)
        try:
            require_pure_bool(local, "ConfigStore.unset_value local")
        except ValueError as exc:
            raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
        with self._config_write_lock(ensure_root=True):
            sub_dir = _CFG_LOCAL_DIRNAME if local else _CFG_PROJECT_DIRNAME
            fname = _CFG_MOD_LOCAL_FILENAME if local else _CFG_MOD_PROJECT_FILENAME
            existing_doc = _cfg_read_strict_json_file(
                self._yscb_root,
                sub_dir,
                mod_id.value,
                fname,
                required=False,
            )
            if existing_doc is None:
                return False
            disk_schema = _cfg_read_strict_json_file(
                self._yscb_root,
                _CFG_MODULES_DIRNAME,
                mod_id.value,
                _CFG_MOD_SCHEMA_FILENAME,
                required=False,
            )
            try:
                lit_props = _cfg_extract_literal_schema_props_from_doc(disk_schema)
            except YscbError:
                lit_props = frozenset()
            clean_key = key.strip()
            eff_parts = (clean_key,) if clean_key in lit_props else parts
            existing_doc = _cfg_expand_dotted_layer_keys(existing_doc, literal_schema_props=lit_props)
            removed = _cfg_apply_unset_key(existing_doc, clean_key, eff_parts)
            if not removed:
                return False
            other_doc = (
                _cfg_read_strict_json_file(
                    self._yscb_root,
                    _CFG_PROJECT_DIRNAME if local else _CFG_LOCAL_DIRNAME,
                    mod_id.value,
                    _CFG_MOD_PROJECT_FILENAME if local else _CFG_MOD_LOCAL_FILENAME,
                    required=False,
                )
                or {}
            )
            self._validate_and_persist_layer_locked(
                mod_id,
                local=local,
                target_doc=existing_doc,
                other_doc=other_doc,
                lit_props=lit_props,
                disk_schema=disk_schema,
            )
            return True

    def get_module_local_dict(self, module_id: ModuleId) -> MutableJsonObject:
        """入 module_id -> 驗 ModuleId 持 _guard 讀 config.local.json 深拷貝 -> 回 dict 或拋錯。"""
        mod_id = _cfg_require_module_id(module_id)
        with self._guard:
            local_doc = _cfg_read_strict_json_file(
                self._yscb_root,
                _CFG_LOCAL_DIRNAME,
                mod_id.value,
                _CFG_MOD_LOCAL_FILENAME,
                required=False,
            )
            return cfg_clone_json_object(local_doc or {}, label="module local config")

    def get_module_redacted_dict(
        self,
        module_id: ModuleId,
        *,
        schema_cls: Optional[type[object]] = None,
    ) -> MutableJsonObject:
        """入 module_id, schema_cls -> 持 _guard 合併遮罩 local 覆寫與機密項 -> 回 dict 或拋 YscbError。"""
        mod_id = _cfg_require_module_id(module_id)
        with self._guard:
            merged, disk_schema, lit_props = self._read_and_merge_module_layers(
                mod_id,
                tolerate_invalid_schema=False,
            )
            secret_paths, expanded_roots = cfg_build_secret_context(schema_cls, disk_schema)
            redacted = _cfg_redact_merged_node(
                merged, secret_paths, (), 0, expanded_roots, lit_props
            )
            return dict(redacted) if isinstance(redacted, Mapping) else {}

    def inspect_module_layers(
        self,
        module_id: ModuleId,
        *,
        schema_cls: Optional[type[object]] = None,
    ) -> ModuleConfigLayersSnapshot:
        """入 module_id, schema_cls -> 持 _guard 分層萃取脫敏 project 層、無機密 local 層與已設定機密鍵名 -> 回快照。"""
        mod_id = _cfg_require_module_id(module_id)
        with self._guard:
            proj_doc = _cfg_read_strict_json_file(
                self._yscb_root,
                _CFG_PROJECT_DIRNAME,
                mod_id.value,
                _CFG_MOD_PROJECT_FILENAME,
                required=False,
            )
            local_doc = _cfg_read_strict_json_file(
                self._yscb_root,
                _CFG_LOCAL_DIRNAME,
                mod_id.value,
                _CFG_MOD_LOCAL_FILENAME,
                required=False,
            )
            disk_schema = _cfg_read_strict_json_file(
                self._yscb_root,
                _CFG_MODULES_DIRNAME,
                mod_id.value,
                _CFG_MOD_SCHEMA_FILENAME,
                required=False,
            )
            _defaults, lit_props = cfg_extract_schema_defaults_and_literals(disk_schema)
            proj_norm = _cfg_expand_dotted_layer_keys(proj_doc, literal_schema_props=lit_props)
            local_norm = _cfg_expand_dotted_layer_keys(local_doc, literal_schema_props=lit_props)
            secret_paths, expanded_roots = cfg_build_secret_context(schema_cls, disk_schema)
            proj_redacted = _cfg_redact_merged_node(
                proj_norm, secret_paths, (), 0, expanded_roots, lit_props
            )
            configured_secrets: set[str] = set()
            keep_local, local_cleaned = _cfg_strip_local_secrets(
                local_norm, secret_paths, (), configured_secrets, 0, expanded_roots, lit_props
            )
            proj_out = dict(proj_redacted) if isinstance(proj_redacted, Mapping) else {}
            local_out = dict(local_cleaned) if (keep_local and isinstance(local_cleaned, Mapping)) else {}
            return ModuleConfigLayersSnapshot(
                project_layer=proj_out,
                local_layer=local_out,
                configured_local_secrets=tuple(sorted(configured_secrets)),
            )

    def deploy_configurable(
        self,
        module_id: ModuleId,
        staging_configurable_dir: HostPath,
        *,
        default_config_template: Optional[JsonObject] = None,
    ) -> tuple[str, ...]:
        """入 module_id, staging_dir, 模板 -> 驗 .tmpl 持寫鎖補齊主檔與缺檔 -> 回 tuple 或拋 YscbError。"""
        mod_id = _cfg_require_module_id(module_id)
        staging_dir = _cfg_require_host_path(
            staging_configurable_dir,
            "ConfigStore.deploy_configurable staging_configurable_dir",
        )
        arg_tmpl = (
            cfg_clone_json_object(default_config_template, label="default_config_template")
            if default_config_template is not None
            else None
        )
        staged_items = cfg_collect_staging_templates(staging_dir)
        file_proj_tmpl: Optional[MutableJsonObject] = None
        other_templates: list[tuple[str, bytes]] = []
        for rel_posix, raw_bytes in staged_items:
            if rel_posix == _CFG_MOD_PROJECT_FILENAME:
                try:
                    file_proj_tmpl = strict_parse_json_object(raw_bytes.decode("utf-8"))
                except (UnicodeDecodeError, ValueError) as exc:
                    raise YscbError(
                        ErrorCode.CONFIG_INVALID,
                        f"Malformed JSON in '{_CFG_MOD_PROJECT_FILENAME}{_CFG_TMPL_SUFFIX}': {safe_exception_summary(exc)}",
                    ) from exc
            else:
                other_templates.append((rel_posix, raw_bytes))

        eff_proj_tmpl: Optional[MutableJsonObject] = None
        if file_proj_tmpl is not None and arg_tmpl is not None:
            eff_proj_tmpl, _ = infill_json_object(file_proj_tmpl, arg_tmpl)
        elif file_proj_tmpl is not None:
            eff_proj_tmpl = file_proj_tmpl
        elif arg_tmpl is not None:
            eff_proj_tmpl = arg_tmpl

        written: list[str] = []
        with self._config_write_lock(ensure_root=True):
            mod_cfg_dir = resolve_contained_subpath(
                self._yscb_root,
                _CFG_PROJECT_DIRNAME,
                mod_id.value,
            )
            if eff_proj_tmpl is not None:
                proj_dest = resolve_contained_subpath(mod_cfg_dir, _CFG_MOD_PROJECT_FILENAME)
                existing_proj = _cfg_read_strict_json_file(
                    mod_cfg_dir,
                    _CFG_MOD_PROJECT_FILENAME,
                    required=False,
                )
                if existing_proj is None:
                    infilled_doc, _ = infill_json_object({}, eff_proj_tmpl)
                    _cfg_write_json_checked(proj_dest, infilled_doc)
                    written.append(_CFG_MOD_PROJECT_FILENAME)
                else:
                    infilled_doc, added_keys = infill_json_object(existing_proj, eff_proj_tmpl)
                    if added_keys:
                        _cfg_write_json_checked(proj_dest, infilled_doc)
                        written.append(_CFG_MOD_PROJECT_FILENAME)

            for rel_posix, raw_bytes in other_templates:
                rel_segs = tuple(rel_posix.split("/"))
                dest_path = resolve_contained_subpath(mod_cfg_dir, *rel_segs)
                if os.path.lexists(str(dest_path)):
                    continue
                _cfg_write_bytes_checked(dest_path, raw_bytes)
                written.append(rel_posix)

            self._module_cache.pop(mod_id, None)
        return tuple(written)

    def _compute_fp_stat_sig_locked(self) -> Optional[bytes]:
        """須持 _guard -> 以輕量 stat 簽章快速驗證 host/config/config.local 無變動且非 20ms 競態與非 symlink -> 回 16B 或 None。"""
        racy_floor_ns = time.time_ns() - 20_000_000
        sig_h = hashlib.blake2b(digest_size=16)
        host_str = str(self._host_dir)
        for host_fname in (_CFG_HOST_FILENAME, _CFG_HOST_LOCAL_FILENAME):
            fp_cand = os.path.join(host_str, host_fname)
            try:
                fst = os.lstat(fp_cand)
            except OSError:
                continue
            if stat.S_ISLNK(fst.st_mode) or (IS_WINDOWS and is_symlink_or_reparse(fp_cand)):
                return None
            if fst.st_mtime_ns >= racy_floor_ns:
                return None
            sig_h.update(f"h/{host_fname}:{fst.st_mtime_ns}:{fst.st_size}:{fst.st_ino}:{fst.st_mode}\n".encode("utf-8"))
        root_str = str(self._yscb_root)
        for area_tag, dir_name in (
            ("config", _CFG_PROJECT_DIRNAME),
            ("config.local", _CFG_LOCAL_DIRNAME),
        ):
            area_str = os.path.join(root_str, dir_name)
            try:
                ast_st = os.lstat(area_str)
            except OSError:
                continue
            if stat.S_ISLNK(ast_st.st_mode) or (IS_WINDOWS and is_symlink_or_reparse(area_str)):
                return None
            if not stat.S_ISDIR(ast_st.st_mode) or ast_st.st_mtime_ns >= racy_floor_ns:
                return None
            sig_h.update(f"d/{area_tag}:{ast_st.st_mtime_ns}:{ast_st.st_size}:{ast_st.st_ino}:{ast_st.st_mode}\n".encode("utf-8"))
            stack: list[tuple[str, str]] = [(area_tag, area_str)]
            while stack:
                c_rel, c_dir = stack.pop()
                try:
                    with os.scandir(c_dir) as it_c:
                        children = sorted(it_c, key=lambda e: e.name)
                except OSError:
                    continue
                for ch in children:
                    ch_name = ch.name
                    if ch_name.startswith(IGNORED_FS_PREFIXES) or is_atomic_staging_filename(ch_name):
                        continue
                    try:
                        if ch.is_symlink() or (IS_WINDOWS and is_symlink_or_reparse(ch.path)):
                            return None
                        cst = ch.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if cst.st_mtime_ns >= racy_floor_ns:
                        return None
                    ch_rel = f"{c_rel}/{ch_name}"
                    sig_h.update(f"{ch_rel}:{cst.st_mtime_ns}:{cst.st_size}:{cst.st_ino}:{cst.st_mode}\n".encode("utf-8"))
                    if stat.S_ISDIR(cst.st_mode):
                        stack.append((ch_rel, ch.path))
        return sig_h.digest()

    def fingerprint(self) -> str:
        """無參算指紋 -> 持 _guard 先驗 stat 快取，未命中則集宿主檔與雙組態目錄雜湊二次 SHA-256 -> 回 64 字元 hex str。"""
        with self._guard:
            stat_sig = self._compute_fp_stat_sig_locked()
            if stat_sig is not None and self._cached_fp_sig == stat_sig and self._cached_fp_val is not None:
                return self._cached_fp_val
            entries: list[tuple[str, str]] = []
            for host_fname in (_CFG_HOST_FILENAME, _CFG_HOST_LOCAL_FILENAME):
                try:
                    host_p = resolve_contained_subpath(self._host_dir, host_fname)
                except YscbError:
                    continue
                h_dig = _cfg_hash_single_config_file(str(host_p))
                if h_dig is not None:
                    entries.append((f"host:{host_fname}", h_dig))

            for area_tag, dir_name in (
                ("config", _CFG_PROJECT_DIRNAME),
                ("config.local", _CFG_LOCAL_DIRNAME),
            ):
                try:
                    area_root = resolve_contained_subpath(self._yscb_root, dir_name)
                except YscbError:
                    continue
                entries.extend(cfg_collect_dir_fingerprints(area_root, area_tag))

            payload = json.dumps(
                entries,
                separators=(",", ":"),
                ensure_ascii=True,
                allow_nan=False,
            ).encode("utf-8")
            digest = hashlib.sha256(payload).hexdigest()
            if stat_sig is not None:
                self._cached_fp_sig = stat_sig
                self._cached_fp_val = digest
            else:
                self._cached_fp_sig = None
                self._cached_fp_val = None
            return digest

    def detect_installed_module_drift(self) -> tuple[MutableJsonObject, ...]:
        """無參唯讀偵測模組漂移 -> 持 _guard 比對 yscb.config.json 與 .modules/<mod>/manifest.json -> 回排序漂移項目元組。"""
        with self._guard:
            try:
                host_cfg = self.load_host_config()
            except (OSError, ValueError, YscbError):
                return ()

            disk_versions: dict[ModuleId, Optional[SemVer4]] = {}
            disk_has_manifest: set[ModuleId] = set()
            modules_dir = try_resolve_contained_subpath(self._yscb_root, _CFG_MODULES_DIRNAME)
            if (
                modules_dir is not None
                and os.path.isdir(str(modules_dir))
                and not is_symlink_or_reparse(str(modules_dir))
            ):
                try:
                    with os.scandir(str(modules_dir)) as it:
                        entries = list(it)
                except OSError:
                    entries = []
                for ent in entries:
                    if (
                        ent.name.startswith(".")
                        or ent.name.startswith(IGNORED_FS_PREFIXES)
                        or is_atomic_staging_filename(ent.name)
                        or ent.name in CFG_RESERVED_NON_MODULE_IDS
                        or ent.is_symlink()
                        or is_symlink_or_reparse(ent.path)
                        or not ent.is_dir(follow_symlinks=False)
                    ):
                        continue
                    try:
                        mod_id = ModuleId(ent.name)
                    except ValueError:
                        continue
                    mf_hp = try_resolve_contained_subpath(modules_dir, mod_id.value, "manifest.json")
                    if mf_hp is None or not os.path.lexists(str(mf_hp)):
                        continue
                    disk_has_manifest.add(mod_id)
                    try:
                        mf_doc = _cfg_read_strict_json_file(
                            modules_dir,
                            mod_id.value,
                            "manifest.json",
                            required=False,
                        )
                    except YscbError:
                        mf_doc = None
                    parsed_ver: Optional[SemVer4] = None
                    if mf_doc is not None and type(mf_doc.get("version")) is str:
                        try:
                            parsed_ver = SemVer4.parse(str(mf_doc["version"]))
                        except ValueError:
                            parsed_ver = None
                    disk_versions[mod_id] = parsed_ver

            drifts: list[tuple[tuple[int, str], MutableJsonObject]] = []
            for mod_id, inst_rec in host_cfg.installed_modules.items():
                sort_key = (0 if mod_id == _CFG_CORE_ID else 1, mod_id.value)
                if mod_id not in disk_has_manifest or disk_versions.get(mod_id) is None:
                    drifts.append(
                        (
                            sort_key,
                            {
                                "module_id": mod_id.value,
                                "kind": "missing",
                                "expected_version": str(inst_rec.version),
                                "disk_version": None,
                            },
                        )
                    )
                    continue
                disk_ver = disk_versions[mod_id]
                if disk_ver is None:
                    continue
                version_matches = (
                    (disk_ver.triple() == inst_rec.version.triple())
                    if inst_rec.version.is_build
                    else (disk_ver == inst_rec.version)
                )
                if not version_matches:
                    drifts.append(
                        (
                            sort_key,
                            {
                                "module_id": mod_id.value,
                                "kind": "version_mismatch",
                                "expected_version": str(inst_rec.version),
                                "disk_version": str(disk_ver),
                            },
                        )
                    )

            for mod_id in disk_has_manifest:
                if mod_id not in host_cfg.installed_modules and mod_id != _CFG_CORE_ID:
                    disk_ver = disk_versions.get(mod_id)
                    drifts.append(
                        (
                            (1, mod_id.value),
                            {
                                "module_id": mod_id.value,
                                "kind": "untracked_on_disk",
                                "expected_version": None,
                                "disk_version": str(disk_ver) if disk_ver is not None else None,
                            },
                        )
                    )

            drifts.sort(key=lambda pair: pair[0])
            return tuple(item for _k, item in drifts)

    def reload(self) -> None:
        """無參重載快取 -> 持 _guard 清空 _module_cache 與指紋快取迫使後續讀取重驗 stat -> 回傳 None。"""
        with self._guard:
            self._module_cache.clear()
            self._cached_fp_sig = None
            self._cached_fp_val = None


_CFG_CORE_ID: Final[ModuleId] = ModuleId("core")
