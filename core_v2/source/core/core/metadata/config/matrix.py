"""職責：負責宿主與模組 2x2 組態離線讀寫、Schema 驗證、ReDoS 守門、機密遮罩、.tmpl 部署與指紋；不管 manifest、SnapshotVault 或 project://。
信任邊界：磁碟 JSON、config.schema.json、.tmpl 與環境變數屬不可信輸入，經 filesystem.fs 防 symlink、4MiB、$ref 預算與 ReDoS 驗證；HostPath、ModuleId 與 DataclassCodec 屬已驗邊界。
並發與 I/O：讀持 RLock(_guard) 搭雙重 stat 防髒快取；寫依序持 _guard 與 FileLock(config_store.lock)，原子落盤且 .config.local 採 0o700/0o600，零依賴 ScopedVfs。
"""

from __future__ import annotations

from contextlib import contextmanager

import collections.abc as cabc
import base64
import binascii
import dataclasses
from dataclasses import dataclass, replace
import decimal
import bisect
import hashlib
import json
import math
import os
import re
from pathlib import Path
import stat
import threading
import types
from types import MappingProxyType
from typing import Annotated, Callable, ClassVar, Final, Iterator, Mapping, Optional, Sequence, TypeAlias, TypeVar, Union, get_args, get_origin

from core.filesystem.fs import (
    IGNORED_FS_PREFIXES,
    MAX_JSON_FILE_BYTES,
    FileLock,
    atomic_write_bytes,
    atomic_write_json,
    ensure_private_dir,
    has_symlink_raw_path,
    hash_nofollow_regular_sha256,
    is_atomic_staging_filename,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    resolve_contained_subpath,
    walk_nonsymlink_dir_tree,
)
from core.foundation.codec import (
    SECRET_FIELD_METADATA_KEY,
    DataclassCodec,
    SchemaExporter,
    resolve_dataclass_init_hints,
)
from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary
from core.foundation.primitives import (
    EnvHash,
    EventId,
    HostPath,
    IS_WINDOWS,
    INT64_MAX,
    INT64_MIN,
    SnapshotGen,
    JsonObject,
    JsonValue,
    ModuleId,
    MutableJsonObject,
    SemanticUri,
    SpaceId,
    SpacePath,
    TaskId,
    VersionConstraint,
    SemVer4,
    require_pure_bool,
    require_pure_str,
    strict_parse_json_object,
    validate_relative_segment,
)
from core.foundation.profiler import is_sensitive_key, redact_sensitive_value
from core.metadata.config.manifest import cfg_assert_not_reserved_module_id
from core.metadata.config.infill import (
    DeepInfiller,
    cfg_clone_json_object,
    cfg_clone_json_value,
    cfg_deep_merge_json_objects,
)

TConfig = TypeVar("TConfig")

_CFG_HOST_FILENAME: Final[str] = "yscb.config.json"
_CFG_HOST_LOCAL_FILENAME: Final[str] = "yscb.config.local.json"
_CFG_PROJECT_DIRNAME: Final[str] = "config"
_CFG_LOCAL_DIRNAME: Final[str] = ".config.local"
_CFG_MODULES_DIRNAME: Final[str] = ".modules"
_CFG_MOD_PROJECT_FILENAME: Final[str] = "config.project.json"
_CFG_MOD_LOCAL_FILENAME: Final[str] = "config.local.json"
_CFG_MOD_SCHEMA_FILENAME: Final[str] = "config.schema.json"
_CFG_TMPL_SUFFIX: Final[str] = ".tmpl"
_CFG_HOST_LOCAL_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(
    {"yscb_root", "default_provider"}
)
_CFG_LOCAL_FILE_MODE: Final[int] = 0o600
_CFG_REDACTED_LITERAL: Final[str] = "[REDACTED]"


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


_CFG_MAX_SCHEMA_DEPTH: Final[int] = 32
_CFG_MAX_SCHEMA_VISITS: Final[int] = 4096
_CFG_MODULE_CACHE_MAX: Final[int] = 256
_CFG_CANONICAL_INT_KEY_RE: Final[re.Pattern[str]] = re.compile(r"^(?:0|-?[1-9][0-9]*)$")


def _cfg_validate_int_key(raw: str) -> int:
    """入 raw: str -> 驗正規十進位格式且於 int64 內 -> 回 int，違規拋 ValueError。"""
    if not raw or raw.strip() != raw or not _CFG_CANONICAL_INT_KEY_RE.fullmatch(raw):
        raise ValueError(f"Non-canonical integer mapping key: {raw!r}")
    val = int(raw, 10)
    if val < INT64_MIN or val > INT64_MAX:
        raise ValueError("Integer mapping key out of 64-bit signed range")
    return val


def _cfg_validate_snapshot_gen_str(raw: str) -> SnapshotGen:
    """入 raw: str -> 經 _cfg_validate_int_key 轉 SnapshotGen -> 負值或格式錯拋 ValueError。"""
    return SnapshotGen(_cfg_validate_int_key(raw))


_CFG_WIN_DEVICE_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^[\\/]{2}[.?][\\/]")


def _cfg_check_lexical_host_path_unc(raw_str: str, anchor: Optional[HostPath]) -> None:
    """入 raw_str, anchor -> Windows 下零系統呼叫攔截裝置命名空間與跨 Share 或未授權外部 UNC -> 違規拋 ValueError。"""
    if not IS_WINDOWS or type(raw_str) is not str:
        return
    if _CFG_WIN_DEVICE_PREFIX_RE.match(raw_str) is not None:
        if raw_str[:8].replace("/", "\\").lower() != "\\\\?\\unc\\":
            raise ValueError(f"Win32 device namespace forbidden in HostPath: {raw_str!r}")
        unc_body = raw_str[8:]
    elif len(raw_str) >= 2 and raw_str[0] in ("\\", "/") and raw_str[1] in ("\\", "/"):
        unc_body = raw_str.lstrip("\\/")
    else:
        return
    cand_parts = [p for p in re.split(r"[\\/]+", unc_body) if p]
    if len(cand_parts) < 2:
        raise ValueError(f"Incomplete Windows UNC path in HostPath: {raw_str!r}")
    cand_share = (cand_parts[0].lower(), cand_parts[1].lower())
    anchor_share: Optional[tuple[str, str]] = None
    if anchor is not None:
        anc_s = str(anchor)
        if len(anc_s) >= 2 and anc_s[0] in ("\\", "/") and anc_s[1] in ("\\", "/"):
            anc_body = anc_s[8:] if anc_s[:8].replace("/", "\\").lower() == "\\\\?\\unc\\" else anc_s.lstrip("\\/")
            anc_parts = [p for p in re.split(r"[\\/]+", anc_body) if p]
            if len(anc_parts) >= 2:
                anchor_share = (anc_parts[0].lower(), anc_parts[1].lower())
    if cand_share != anchor_share:
        raise ValueError(f"External or cross-share UNC path forbidden in HostPath: {raw_str!r}")


def _cfg_extract_generic_type_params(dc_cls: type[object]) -> tuple[object, ...]:
    """入泛型或一般 @dataclass 類別 -> 安全讀取 __parameters__ 型別參數序列 -> 回傳 tuple。"""
    try:
        raw_p = dc_cls.__parameters__
    except AttributeError:
        return ()
    return raw_p if isinstance(raw_p, tuple) else ()


def _cfg_substitute_hint_typevars(tp: object, tv_map: Mapping[object, object]) -> object:
    """入型別標註與 TypeVar 代換表 -> 遞迴展開參數化泛型欄位型別（零 I/O） -> 回傳具體化型別標註。"""
    if not tv_map:
        return tp
    if isinstance(tp, TypeVar):
        return tv_map.get(tp, tp)
    orig = get_origin(tp)
    args = get_args(tp)
    if orig is None or not args:
        return tp
    if orig is Annotated:
        sub_first = _cfg_substitute_hint_typevars(args[0], tv_map)
        return Annotated[(sub_first, *args[1:])] if sub_first != args[0] else tp
    new_args = tuple(_cfg_substitute_hint_typevars(a, tv_map) for a in args)
    if new_args == args:
        return tp
    if orig is Union or orig is types.UnionType:
        acc = new_args[0]
        for nxt in new_args[1:]:
            acc = Union[acc, nxt]
        return acc
    try:
        return orig[new_args]
    except TypeError:
        return tp


def _cfg_precheck_typed_host_paths(
    hint_tp: object,
    raw_val: object,
    anchor: Optional[HostPath],
    seen_containers: frozenset[int] = frozenset(),
    depth: int = 0,
    tv_map: Optional[Mapping[object, object]] = None,
) -> None:
    """入型別註記、原始 JSON 值與基準根 -> 支援自遞迴與泛型 @dataclass 遞迴攔截越界 UNC HostPath（零 I/O） -> 違規或超深拋 ValueError。"""
    if not IS_WINDOWS or hint_tp is None or raw_val is None:
        return
    if depth > 128:
        raise ValueError("Maximum nesting depth exceeded during HostPath precheck")
    eff_tv: Mapping[object, object] = tv_map if tv_map is not None else {}
    cur_tp = _cfg_substitute_hint_typevars(hint_tp, eff_tv) if eff_tv else hint_tp
    if isinstance(cur_tp, TypeVar):
        if cur_tp in eff_tv and eff_tv[cur_tp] is not cur_tp:
            _cfg_precheck_typed_host_paths(eff_tv[cur_tp], raw_val, anchor, seen_containers, depth, eff_tv)
            return
        if cur_tp.__constraints__:
            for c_tp in cur_tp.__constraints__:
                _cfg_precheck_typed_host_paths(c_tp, raw_val, anchor, seen_containers, depth, eff_tv)
            return
        if cur_tp.__bound__ is not None:
            _cfg_precheck_typed_host_paths(cur_tp.__bound__, raw_val, anchor, seen_containers, depth, eff_tv)
        return
    orig = get_origin(cur_tp)
    if orig is Annotated:
        args = get_args(cur_tp)
        if args:
            _cfg_precheck_typed_host_paths(args[0], raw_val, anchor, seen_containers, depth, eff_tv)
        return
    if cur_tp is HostPath:
        if type(raw_val) is str:
            _cfg_check_lexical_host_path_unc(raw_val, anchor)
        return
    if orig is Union or orig is types.UnionType:
        for arg in get_args(cur_tp):
            if arg is not type(None):
                _cfg_precheck_typed_host_paths(arg, raw_val, anchor, seen_containers, depth, eff_tv)
        return
    if isinstance(raw_val, (list, tuple, Mapping)):
        vid = id(raw_val)
        if vid in seen_containers:
            raise ValueError("Circular container reference detected during HostPath precheck")
        next_seen = seen_containers | {vid}
    else:
        next_seen = seen_containers
    if orig is tuple and isinstance(raw_val, (list, tuple)):
        t_args = get_args(cur_tp)
        if t_args and Ellipsis not in t_args:
            for sub_v, sub_tp in zip(raw_val, t_args):
                _cfg_precheck_typed_host_paths(sub_tp, sub_v, anchor, next_seen, depth + 1, eff_tv)
            return
        for sub_tp in t_args:
            if sub_tp is not Ellipsis:
                for sub_v in raw_val:
                    _cfg_precheck_typed_host_paths(sub_tp, sub_v, anchor, next_seen, depth + 1, eff_tv)
        return
    if orig in (list, Sequence, cabc.Sequence, set, frozenset) and isinstance(raw_val, (list, tuple)):
        for sub_tp in get_args(cur_tp):
            if sub_tp is not Ellipsis:
                for sub_v in raw_val:
                    _cfg_precheck_typed_host_paths(sub_tp, sub_v, anchor, next_seen, depth + 1, eff_tv)
        return
    if orig in (dict, Mapping, cabc.Mapping) and isinstance(raw_val, Mapping):
        m_args = get_args(cur_tp)
        if len(m_args) == 2:
            for mk, mv in raw_val.items():
                _cfg_precheck_typed_host_paths(m_args[0], mk, anchor, next_seen, depth + 1, eff_tv)
                _cfg_precheck_typed_host_paths(m_args[1], mv, anchor, next_seen, depth + 1, eff_tv)
        return
    target_tp = orig if isinstance(orig, type) else cur_tp
    if isinstance(target_tp, type) and dataclasses.is_dataclass(target_tp) and isinstance(raw_val, Mapping):
        try:
            hints = resolve_dataclass_init_hints(target_tp)
        except (YscbError, NameError, TypeError, ValueError):
            return
        child_tv_map: Mapping[object, object] = eff_tv
        if isinstance(orig, type):
            params = _cfg_extract_generic_type_params(orig)
            g_args = get_args(cur_tp)
            if params and g_args:
                merged_tv = dict(eff_tv)
                for p_var, a_val in zip(params, g_args):
                    merged_tv[p_var] = _cfg_substitute_hint_typevars(a_val, eff_tv)
                child_tv_map = merged_tv
        for fld in dataclasses.fields(target_tp):
            if fld.init and fld.name in raw_val and fld.name in hints:
                _cfg_precheck_typed_host_paths(
                    hints[fld.name],
                    raw_val[fld.name],
                    anchor,
                    next_seen,
                    depth + 1,
                    child_tv_map,
                )


_CFG_VO_VALIDATORS: Final[Mapping[str, Callable[[str], object]]] = MappingProxyType(
    {
        "ModuleId": ModuleId,
        "TaskId": TaskId,
        "EventId": EventId,
        "SemVer4": SemVer4.parse,
        "VersionConstraint": VersionConstraint.parse,
        "SemanticUri": SemanticUri.parse,
        "SpaceId": SpaceId.parse,
        "SpacePath": SpacePath,
        "EnvHash": EnvHash,
        "HostPath": HostPath,
        "SnapshotGen": _cfg_validate_snapshot_gen_str,
        "int_key": _cfg_validate_int_key,
        "SnapshotGen_key": _cfg_validate_snapshot_gen_str,
    }
)


# Why: 區分 Schema 損毀與值失配，防 not/anyOf/oneOf 吞沒循環 $ref 或危險正則錯誤。
class _CfgSchemaDefinitionError(YscbError):
    """Schema 損毀(循環 $ref、危險正則、超限)例外；禁被組合器吞沒。"""


def _cfg_deref_json_schema_with_key(
    schema: JsonObject,
    defs: JsonObject,
    depth: int = 0,
    pinned_out: Optional[list[object]] = None,
) -> tuple[JsonObject, object]:
    """入 schema, defs -> 深<=32 解 $ref 併 allOf -> 回 (節點, key) 或拋結構例外。"""
    cur = schema
    seen_refs: set[str] = set()
    sibling_layers: list[str] = []
    base_target: JsonObject = schema
    hops = 0
    while type(cur.get("$ref")) is str:
        if depth + hops > _CFG_MAX_SCHEMA_DEPTH or hops >= 24:
            raise _CfgSchemaDefinitionError(
                ErrorCode.CONFIG_INVALID,
                "Configuration schema exceeded maximum $ref resolution depth.",
            )
        ref_str = str(cur["$ref"])
        ref_name: Optional[str] = None
        if ref_str.startswith("#/$defs/"):
            ref_name = ref_str[len("#/$defs/") :]
        elif ref_str.startswith("#/definitions/"):
            ref_name = ref_str[len("#/definitions/") :]
        if ref_name is None or not isinstance(defs.get(ref_name), Mapping):
            raise _CfgSchemaDefinitionError(
                ErrorCode.CONFIG_INVALID,
                f"Unresolved $ref {ref_str!r} in configuration schema.",
            )
        if ref_name in seen_refs:
            raise _CfgSchemaDefinitionError(
                ErrorCode.CONFIG_INVALID,
                f"Cyclic $ref {ref_str!r} detected in configuration schema.",
            )
        seen_refs.add(ref_name)
        target = defs[ref_name]
        if not isinstance(target, Mapping):
            raise _CfgSchemaDefinitionError(
                ErrorCode.CONFIG_INVALID,
                f"Invalid non-object $ref target {ref_str!r} in configuration schema.",
            )
        base_target = target
        if pinned_out is not None:
            pinned_out.append(target)
        siblings = {k: v for k, v in cur.items() if k != "$ref"}
        functional_sibs = {k: v for k, v in siblings.items() if k not in ("description", "title")}
        if functional_sibs:
            sibling_layers.append(_cfg_json_canonical_item_key(functional_sibs))
        if siblings:
            merged_ref: MutableJsonObject = dict(target)
            existing_all = merged_ref.get("allOf")
            all_list = list(existing_all) if isinstance(existing_all, list) else []
            all_list.append(siblings)
            merged_ref["allOf"] = all_list
            cur = merged_ref
        else:
            cur = target
        hops += 1
    if pinned_out is not None:
        pinned_out.append(base_target)
    key_obj: object = (id(base_target), tuple(sibling_layers)) if sibling_layers else id(base_target)
    return (cur, key_obj)


def _cfg_extract_json_schema_defaults_bounded(
    schema: JsonObject,
    defs: JsonObject,
    depth: int,
    active_keys: frozenset[object],
    budget: list[int],
    memo: Optional[dict[object, MutableJsonObject]] = None,
    pinned: Optional[list[object]] = None,
) -> MutableJsonObject:
    """入 schema, defs 與預算<=4096 -> 解 $ref 深拷貝 default -> 回 dict(超限回 {})。"""
    if depth > 16 or budget[0] > _CFG_MAX_SCHEMA_VISITS:
        return {}
    eff_memo: dict[object, MutableJsonObject] = memo if memo is not None else {}
    eff_pinned: list[object] = pinned if pinned is not None else []
    try:
        resolved, sc_key = _cfg_deref_json_schema_with_key(schema, defs, depth, eff_pinned)
    except YscbError:
        return {}
    eff_pinned.append(resolved)
    if sc_key in active_keys:
        return {}
    if sc_key in eff_memo:
        return cfg_clone_json_object(eff_memo[sc_key], label="config schema default")
    budget[0] += 1
    if budget[0] > _CFG_MAX_SCHEMA_VISITS:
        return {}
    next_active = active_keys | {sc_key}
    out: MutableJsonObject = {}
    top_def = resolved.get("default")
    if isinstance(top_def, Mapping):
        out = cfg_clone_json_object(top_def, label="config schema default")
    raw_parent_req = resolved.get("required")
    parent_req = {r for r in raw_parent_req if type(r) is str} if isinstance(raw_parent_req, list) else set()
    props = resolved.get("properties")
    if isinstance(props, Mapping):
        for prop_key, prop_sc in props.items():
            if type(prop_key) is not str or not isinstance(prop_sc, Mapping):
                continue
            if "default" in prop_sc:
                out[prop_key] = cfg_clone_json_value(prop_sc["default"], label=f"schema default {prop_key}")
                continue
            try:
                res_prop, _ = _cfg_deref_json_schema_with_key(prop_sc, defs, depth + 1, eff_pinned)
            except YscbError:
                continue
            if "default" in res_prop:
                out[prop_key] = cfg_clone_json_value(res_prop["default"], label=f"schema default {prop_key}")
            elif (
                (res_prop.get("type") == "object" or isinstance(res_prop.get("properties"), Mapping))
                and prop_key not in out
                and prop_key not in parent_req
            ):
                sub_defs = _cfg_extract_json_schema_defaults_bounded(
                    prop_sc,
                    defs,
                    depth + 1,
                    next_active,
                    budget,
                    eff_memo,
                    eff_pinned,
                )
                req_list = res_prop.get("required", ())
                has_unfilled_req = isinstance(req_list, list) and any(
                    type(r) is str and r not in sub_defs for r in req_list
                )
                if sub_defs and not has_unfilled_req:
                    out[prop_key] = sub_defs
    if budget[0] <= _CFG_MAX_SCHEMA_VISITS and depth <= 16:
        eff_memo[sc_key] = cfg_clone_json_object(out, label="config schema default")
    return out


_RxIntvSet: TypeAlias = tuple[tuple[int, int], ...]
_RX_MAX_SYM: Final[int] = 0x10FFFF
_RX_ALL_SYMS: Final[_RxIntvSet] = ((0, _RX_MAX_SYM),)
_RX_ASCII_DIGIT: Final[_RxIntvSet] = ((48, 57),)
_RX_ASCII_WORD: Final[_RxIntvSet] = ((48, 57), (65, 90), (95, 95), (97, 122))
_RX_ASCII_SPACE: Final[_RxIntvSet] = ((9, 13), (32, 32))
_RX_UNICODE_DIGIT_SPAN_RE: Final[re.Pattern[str]] = re.compile(r"\d+")
_RX_UNICODE_WORD_SPAN_RE: Final[re.Pattern[str]] = re.compile(r"\w+")
_RX_UNICODE_SPACE_SPAN_RE: Final[re.Pattern[str]] = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class _RxUnicodeCategories:
    """Unicode \\d/\\w/\\s 閉區間不可變容器(frozen/slots)，唯讀共享。"""
    digit: _RxIntvSet
    word: _RxIntvSet
    space: _RxIntvSet


class _RxUnicodeCategoryTable:
    """Unicode 分類單例；以 _LOCK 雙重檢查護 _TABLES 單次建構。"""
    _LOCK: ClassVar[threading.Lock] = threading.Lock()
    _TABLES: ClassVar[Optional[_RxUnicodeCategories]] = None

    @classmethod
    def ensure_tables(cls) -> _RxUnicodeCategories:
        """無參 classmethod -> 持 _LOCK 建非代理區 \\d/\\w/\\s 表 -> 快取回 _RxUnicodeCategories。"""
        cached = cls._TABLES
        if cached is not None:
            return cached
        with cls._LOCK:
            if cls._TABLES is not None:
                return cls._TABLES
            low_s = "".join(chr(cp) for cp in range(0xD800))
            high_s = "".join(chr(cp) for cp in range(0xE000, 0x110000))
            uni_d = _rx_merge_intervals(
                [(m.start(), m.end() - 1) for m in _RX_UNICODE_DIGIT_SPAN_RE.finditer(low_s)]
                + [(0xE000 + m.start(), 0xE000 + m.end() - 1) for m in _RX_UNICODE_DIGIT_SPAN_RE.finditer(high_s)]
            )
            uni_w = _rx_merge_intervals(
                [(m.start(), m.end() - 1) for m in _RX_UNICODE_WORD_SPAN_RE.finditer(low_s)]
                + [(0xE000 + m.start(), 0xE000 + m.end() - 1) for m in _RX_UNICODE_WORD_SPAN_RE.finditer(high_s)]
            )
            uni_s = _rx_merge_intervals(
                [(m.start(), m.end() - 1) for m in _RX_UNICODE_SPACE_SPAN_RE.finditer(low_s)]
                + [(0xE000 + m.start(), 0xE000 + m.end() - 1) for m in _RX_UNICODE_SPACE_SPAN_RE.finditer(high_s)]
            )
            built = _RxUnicodeCategories(digit=uni_d, word=uni_w, space=uni_s)
            cls._TABLES = built
            return built


def _rx_merge_intervals(raw: Sequence[tuple[int, int]]) -> _RxIntvSet:
    """入 (lo, hi) 序列 -> 裁至 [0, 0x10FFFF] 排序合併交疊項 -> 回正規化 _RxIntvSet。"""
    filtered = sorted((max(0, lo), min(_RX_MAX_SYM, hi)) for lo, hi in raw if lo <= hi)
    if not filtered:
        return ()
    merged: list[tuple[int, int]] = [filtered[0]]
    for lo, hi in filtered[1:]:
        prev_lo, prev_hi = merged[-1]
        if lo <= prev_hi + 1:
            merged[-1] = (prev_lo, max(prev_hi, hi))
        else:
            merged.append((lo, hi))
    return tuple(merged)


def _rx_union(a: _RxIntvSet, b: _RxIntvSet) -> _RxIntvSet:
    """入 a, b: _RxIntvSet -> 空集短路，否則串接呼叫 _rx_merge_intervals -> 回聯集 _RxIntvSet。"""
    if not a:
        return b
    if not b:
        return a
    return _rx_merge_intervals((*a, *b))


def _rx_complement(a: _RxIntvSet) -> _RxIntvSet:
    """入有序 _RxIntvSet -> 線性算 [0, 0x10FFFF] 補集 -> 回補集 _RxIntvSet(空集回全域)。"""
    if not a:
        return _RX_ALL_SYMS
    out: list[tuple[int, int]] = []
    cur = 0
    for lo, hi in a:
        if cur < lo:
            out.append((cur, lo - 1))
        cur = hi + 1
    if cur <= _RX_MAX_SYM:
        out.append((cur, _RX_MAX_SYM))
    return tuple(out)


def _rx_intersects(a: _RxIntvSet, b: _RxIntvSet) -> bool:
    """入 a, b: _RxIntvSet -> 雙指標線性檢查區間交疊 -> 共享字碼回 True，否則回 False。"""
    i = 0
    j = 0
    na = len(a)
    nb = len(b)
    while i < na and j < nb:
        lo_a, hi_a = a[i]
        lo_b, hi_b = b[j]
        if max(lo_a, lo_b) <= min(hi_a, hi_b):
            return True
        if hi_a < hi_b:
            i += 1
        else:
            j += 1
    return False


class _RxUnicodeCaseIndex:
    """Unicode 大小寫等價單例；以 _LOCK 護字碼與 MappingProxyType。"""
    _LOCK: ClassVar[threading.Lock] = threading.Lock()
    _CASED_CPS: ClassVar[Optional[tuple[int, ...]]] = None
    _EQUIV_MAP: ClassVar[Optional[Mapping[int, tuple[int, ...]]]] = None

    @classmethod
    def ensure_table(cls) -> tuple[tuple[int, ...], Mapping[int, tuple[int, ...]]]:
        """無參 classmethod -> 持 _LOCK 建 Unicode 大小寫等價類並凍結 -> 回 (cps, eq_map)。"""
        cps = cls._CASED_CPS
        eq_map = cls._EQUIV_MAP
        if cps is not None and eq_map is not None:
            return (cps, eq_map)
        with cls._LOCK:
            if cls._CASED_CPS is not None and cls._EQUIV_MAP is not None:
                return (cls._CASED_CPS, cls._EQUIV_MAP)
            buckets_by_key: dict[str, list[int]] = {}
            for cp in range(0x110000):
                if 0xD800 <= cp <= 0xDFFF:
                    continue
                ch = chr(cp)
                cf = ch.casefold()
                lo = ch.lower()
                up = ch.upper()
                if cf == ch and lo == ch and up == ch:
                    continue
                buckets_by_key.setdefault(cf, []).append(cp)
                if len(lo) == 1 and lo != cf:
                    buckets_by_key.setdefault(lo.casefold(), []).append(cp)
                if len(up) == 1 and up.casefold() != cf:
                    buckets_by_key.setdefault(up.casefold(), []).append(cp)
            adj: dict[int, set[int]] = {}
            for members in buckets_by_key.values():
                if len(members) < 2:
                    for single_cp in members:
                        ch_s = chr(single_cp)
                        cands = {single_cp}
                        for c_v in (ch_s.lower(), ch_s.upper(), ch_s.title(), ch_s.casefold()):
                            if len(c_v) == 1:
                                cands.add(ord(c_v))
                        if len(cands) > 1:
                            for x_cp in cands:
                                adj.setdefault(x_cp, set()).update(cands)
                    continue
                uniq = set(members)
                for m_cp in uniq:
                    adj.setdefault(m_cp, set()).update(uniq)
            built_map: dict[int, tuple[int, ...]] = {}
            for root_cp in sorted(adj):
                if root_cp in built_map:
                    continue
                comp: set[int] = set()
                stack = [root_cp]
                while stack:
                    cur = stack.pop()
                    if cur in comp:
                        continue
                    comp.add(cur)
                    stack.extend(adj.get(cur, ()))
                tup = tuple(sorted(comp))
                if len(tup) > 1:
                    for member_cp in tup:
                        built_map[member_cp] = tup
            sorted_cps = tuple(sorted(built_map))
            frozen_map = MappingProxyType(built_map)
            cls._CASED_CPS = sorted_cps
            cls._EQUIV_MAP = frozen_map
            return (sorted_cps, frozen_map)


def _rx_casefold_intervals(intvs: _RxIntvSet, *, ascii_only: bool = False) -> _RxIntvSet:
    """入 intvs, ascii_only -> 展開 ASCII 或二分查表合併等價字碼 -> 回封閉 _RxIntvSet。"""
    if not intvs:
        return ()
    raw: list[tuple[int, int]] = list(intvs)
    if ascii_only:
        for lo, hi in intvs:
            ov_up_lo = max(lo, 0x41)
            ov_up_hi = min(hi, 0x5A)
            if ov_up_lo <= ov_up_hi:
                raw.append((ov_up_lo + 32, ov_up_hi + 32))
            ov_lo_lo = max(lo, 0x61)
            ov_lo_hi = min(hi, 0x7A)
            if ov_lo_lo <= ov_lo_hi:
                raw.append((ov_lo_lo - 32, ov_lo_hi - 32))
        return _rx_merge_intervals(raw)
    cased_cps, eq_map = _RxUnicodeCaseIndex.ensure_table()
    for lo, hi in intvs:
        if lo > 0x10FFFF:
            continue
        clamp_hi = min(hi, 0x10FFFF)
        start_i = bisect.bisect_left(cased_cps, lo)
        end_i = bisect.bisect_right(cased_cps, clamp_hi)
        for idx in range(start_i, end_i):
            for v_cp in eq_map[cased_cps[idx]]:
                raw.append((v_cp, v_cp))
    return _rx_merge_intervals(raw)


class _RxUnsafeError(Exception):
    """_RxAnalyzer 偵測 ReDoS、禁用語法或正則異常之內部例外。"""
    pass


@dataclass(frozen=True, slots=True)
class _RxFlags:
    """正則 ignore_case/dotall/ascii_only/multiline 不可變旗標(frozen/slots)。"""
    ignore_case: bool = False
    dotall: bool = False
    ascii_only: bool = False
    multiline: bool = False


@dataclass(frozen=True, slots=True)
class _RxBraceBounds:
    """{m,n} 量詞 min_rep/max_rep/next_idx 不可變結構(frozen/slots)。"""
    min_rep: int
    max_rep: Optional[int]
    next_idx: int


@dataclass(frozen=True, slots=True)
class _RxNode:
    """正則子樹可空性、字元集與歧義步數不可變節點(frozen/slots)。"""
    nullable: bool
    first_set: _RxIntvSet
    all_chars_set: _RxIntvSet
    tail_var_set: _RxIntvSet
    has_var_quant: bool
    has_any_quant: bool
    has_alt: bool
    has_lookaround: bool = False
    alt_branches: tuple[_RxNode, ...] = ()
    seq_items: tuple[_RxNode, ...] = ()
    ambig_tail_set: _RxIntvSet = ()
    ambig_chain_steps: int = 0
    has_unbounded_quant: bool = False
    can_scan_and_fail: bool = False
    anchored_start: bool = False
    is_start_anchor: bool = False
    is_fallible_assertion: bool = False


def _rx_parse_brace_bounds(pattern: str, brace_idx: int) -> Optional[_RxBraceBounds]:
    """入 pattern, brace_idx -> 解析 ASCII {m,n} 驗 max>=min -> 回 _RxBraceBounds 或 None。"""
    n = len(pattern)
    if brace_idx >= n or pattern[brace_idx] != "{":
        return None
    end_q = pattern.find("}", brace_idx + 1)
    if end_q == -1:
        return None
    spec = pattern[brace_idx + 1 : end_q]
    if not spec or spec == ",":
        return None
    if "," not in spec:
        if not spec.isascii() or not spec.isdigit():
            return None
        exact = int(spec)
        return _RxBraceBounds(exact, exact, end_q + 1)
    low_s, high_s = spec.split(",", 1)
    if (low_s and (not low_s.isascii() or not low_s.isdigit())) or (high_s and (not high_s.isascii() or not high_s.isdigit())):
        return None
    low_v = int(low_s) if low_s else 0
    high_v = int(high_s) if high_s else None
    if high_v is not None and high_v < low_v:
        return None
    return _RxBraceBounds(low_v, high_v, end_q + 1)


def _rx_apply_flag_str(cur: _RxFlags, add_s: str, sub_s: str) -> _RxFlags:
    """入 cur: _RxFlags, add_s, sub_s -> 套用 i/s/a/u/m 拒 x/L -> 回 _RxFlags 或拋 _RxUnsafeError。"""
    if "x" in add_s or "L" in add_s:
        raise _RxUnsafeError("Unsupported verbose or locale flag")
    ic = cur.ignore_case
    da = cur.dotall
    ao = cur.ascii_only
    ml = cur.multiline
    for ch in add_s:
        if ch == "i":
            ic = True
        elif ch == "s":
            da = True
        elif ch == "a":
            ao = True
        elif ch == "u":
            ao = False
        elif ch == "m":
            ml = True
    for ch in sub_s:
        if ch == "i":
            ic = False
        elif ch == "s":
            da = False
        elif ch == "m":
            ml = False
    return _RxFlags(ignore_case=ic, dotall=da, ascii_only=ao, multiline=ml)


def _rx_make_char_node(intvs: _RxIntvSet) -> _RxNode:
    """入 intvs: _RxIntvSet -> 建不可空單字元節點 -> 回 first_set=all_chars_set 之 _RxNode。"""
    return _RxNode(
        nullable=False,
        first_set=intvs,
        all_chars_set=intvs,
        tail_var_set=(),
        has_var_quant=False,
        has_any_quant=False,
        has_alt=False,
    )


def _rx_make_empty_node(
    *,
    has_lookaround: bool = False,
    anchored_start: bool = False,
    is_start_anchor: bool = False,
    is_fallible_assertion: bool = False,
) -> _RxNode:
    """入環視、起點錨定與可失敗斷言旗標 -> 建可空且空字元集之錨點節點 -> 回不可變 _RxNode。"""
    return _RxNode(
        nullable=True,
        first_set=(),
        all_chars_set=(),
        tail_var_set=(),
        has_var_quant=False,
        has_any_quant=False,
        has_alt=False,
        has_lookaround=has_lookaround,
        anchored_start=anchored_start,
        is_start_anchor=is_start_anchor,
        is_fallible_assertion=is_fallible_assertion or has_lookaround,
    )


# Why: 靜態攔截可空重複群組、無定界巢狀量詞與重疊分支前綴，防惡意 Schema 正則引發 ReDoS。
def _rx_validate_repeated_unit(inner: _RxNode) -> None:
    """入 inner: _RxNode -> 驗不可空、無環視、定界與分支互斥 -> 回 None 或拋 _RxUnsafeError。"""
    if inner.has_lookaround:
        raise _RxUnsafeError("Lookaround inside repeated group")
    if inner.nullable:
        raise _RxUnsafeError("Nullable repeated group")
    if inner.has_alt and inner.has_var_quant:
        raise _RxUnsafeError("Repeated group mixes alternation and variable quantifier")
    if inner.has_var_quant:
        if _rx_intersects(inner.tail_var_set, inner.first_set):
            raise _RxUnsafeError("Repeated group tail overlaps own first set")
        items = inner.seq_items
        if len(items) < 2:
            raise _RxUnsafeError("Nested quantifier without delimiter")
        lead = items[0]
        lead_ok = False
        if not lead.nullable and not lead.has_any_quant and not lead.has_alt and lead.first_set:
            rest_chars: _RxIntvSet = ()
            for sub_it in items[1:]:
                rest_chars = _rx_union(rest_chars, sub_it.all_chars_set)
            if not _rx_intersects(lead.first_set, rest_chars):
                lead_ok = True
        trail = items[-1]
        trail_ok = False
        if not trail.nullable and not trail.has_any_quant and not trail.has_alt and trail.all_chars_set:
            prec_chars: _RxIntvSet = ()
            for sub_it in items[:-1]:
                prec_chars = _rx_union(prec_chars, sub_it.all_chars_set)
            if not _rx_intersects(trail.all_chars_set, prec_chars):
                trail_ok = True
        if not (lead_ok or trail_ok):
            raise _RxUnsafeError("Repeated quantified group lacks disjoint delimiter")
    if inner.has_alt:
        branches = inner.alt_branches
        if len(branches) < 2:
            raise _RxUnsafeError("Nested alternation inside repeated wrapper")
        seen_first: _RxIntvSet = ()
        for br in branches:
            if br.nullable or br.has_alt or br.has_var_quant or not br.first_set:
                raise _RxUnsafeError("Non-deterministic branch inside repeated alternation")
            if _rx_intersects(seen_first, br.first_set):
                raise _RxUnsafeError("Overlapping branch prefixes inside repeated alternation")
            seen_first = _rx_union(seen_first, br.first_set)


def _rx_apply_quantifier(atom: _RxNode, min_r: int, max_r: Optional[int]) -> _RxNode:
    """入 atom, min_r, max_r -> 驗重複安全、拒量化環視並算尾集 -> 回 _RxNode 或拋 _RxUnsafeError。"""
    is_multi = max_r is None or max_r > 1
    if is_multi:
        _rx_validate_repeated_unit(atom)
    if max_r == 0:
        return _rx_make_empty_node()
    is_var = max_r is None or min_r != max_r
    nullable = min_r == 0 or atom.nullable
    tail_v = atom.all_chars_set if is_var else atom.tail_var_set
    ambig_t = atom.all_chars_set if is_var else atom.ambig_tail_set
    if atom.has_lookaround and (min_r != 1 or max_r != 1):
        raise _RxUnsafeError("Quantified lookaround group")
    return _RxNode(
        nullable=nullable,
        first_set=atom.first_set,
        all_chars_set=atom.all_chars_set,
        tail_var_set=tail_v,
        has_var_quant=is_var or atom.has_var_quant,
        has_any_quant=True,
        has_alt=atom.has_alt,
        has_lookaround=atom.has_lookaround,
        ambig_tail_set=ambig_t,
        ambig_chain_steps=atom.ambig_chain_steps,
        has_unbounded_quant=(max_r is None) or atom.has_unbounded_quant,
        can_scan_and_fail=atom.can_scan_and_fail,
        anchored_start=(min_r >= 1 and atom.anchored_start),
        is_start_anchor=(min_r >= 1 and atom.is_start_anchor),
        is_fallible_assertion=(min_r >= 1 and atom.is_fallible_assertion),
    )


class _RxAnalyzer:
    """單次掃描遞迴下降正則分析器，以 _pos 判 ReDoS；單執行緒單次用。"""
    def __init__(self, pattern: str) -> None:
        """入 pattern: str -> 設 _pat、_n 與 _pos=0 且無 I/O -> 完成初始化並回 None。"""
        self._pat = pattern
        self._n = len(pattern)
        self._pos = 0

    @staticmethod
    def _category_set(esc_ch: str, flags: _RxFlags) -> _RxIntvSet:
        """入 esc_ch, flags: _RxFlags -> 查 ASCII/Unicode 表處理折疊補集 -> 回 _RxIntvSet。"""
        if flags.ascii_only:
            if esc_ch in ("d", "D"):
                return _rx_complement(_RX_ASCII_DIGIT) if esc_ch == "D" else _RX_ASCII_DIGIT
            if esc_ch in ("w", "W"):
                base_a = _rx_casefold_intervals(_RX_ASCII_WORD, ascii_only=True) if flags.ignore_case else _RX_ASCII_WORD
                return _rx_complement(base_a) if esc_ch == "W" else base_a
            return _rx_complement(_RX_ASCII_SPACE) if esc_ch == "S" else _RX_ASCII_SPACE
        cats = _RxUnicodeCategoryTable.ensure_tables()
        if esc_ch in ("d", "D"):
            return _rx_complement(cats.digit) if esc_ch == "D" else cats.digit
        if esc_ch in ("w", "W"):
            base_w = _rx_casefold_intervals(cats.word, ascii_only=False) if flags.ignore_case else cats.word
            return _rx_complement(base_w) if esc_ch == "W" else base_w
        return _rx_complement(cats.space) if esc_ch == "S" else cats.space

    def _read_escaped_codepoint(self, *, in_char_class: bool) -> Optional[int]:
        """於 '\\' 後依 in_char_class 推進 _pos -> 解析跳脫字碼 -> 回 int 或拋 _RxUnsafeError。"""
        if self._pos >= self._n:
            raise _RxUnsafeError("Trailing backslash")
        ch = self._pat[self._pos]
        self._pos += 1
        simple_map = {"t": 9, "n": 10, "v": 11, "f": 12, "r": 13, "a": 7}
        if ch in simple_map:
            return simple_map[ch]
        if ch == "b" and in_char_class:
            return 8
        if ch == "x" and self._pos + 2 <= self._n:
            hx = self._pat[self._pos : self._pos + 2]
            if all(c in "0123456789abcdefABCDEF" for c in hx):
                self._pos += 2
                return int(hx, 16)
        if ch == "u" and self._pos + 4 <= self._n:
            hx4 = self._pat[self._pos : self._pos + 4]
            if all(c in "0123456789abcdefABCDEF" for c in hx4):
                self._pos += 4
                return int(hx4, 16)
        if ch == "U" and self._pos + 8 <= self._n:
            hx8 = self._pat[self._pos : self._pos + 8]
            if all(c in "0123456789abcdefABCDEF" for c in hx8):
                cp8 = int(hx8, 16)
                if cp8 > 0x10FFFF:
                    raise _RxUnsafeError("Invalid code point")
                self._pos += 8
                return cp8
        if ch == "N":
            raise _RxUnsafeError("Named unicode escape fail-closed")
        if ch in "01234567":
            oct_digits = ch
            for _ in range(2):
                if self._pos < self._n and self._pat[self._pos] in "01234567":
                    oct_digits += self._pat[self._pos]
                    self._pos += 1
                else:
                    break
            if not in_char_class and ch != "0" and len(oct_digits) < 3:
                raise _RxUnsafeError("Backreference forbidden")
            return int(oct_digits, 8)
        if not in_char_class and ch in "89":
            raise _RxUnsafeError("Backreference forbidden")
        if ch.isascii() and ch.isalpha():
            raise _RxUnsafeError("Unsupported alpha escape")
        return ord(ch)

    def _parse_char_class(self, flags: _RxFlags) -> _RxIntvSet:
        """於 '[' 後入 flags 解析字元集 -> 合併區間處理折疊與 '^' -> 回 _RxIntvSet 或拋錯。"""
        negated = False
        if self._pos < self._n and self._pat[self._pos] == "^":
            negated = True
            self._pos += 1
        raw_intvs: list[tuple[int, int]] = []
        first_item = True
        while self._pos < self._n:
            ch = self._pat[self._pos]
            if ch == "]" and not first_item:
                self._pos += 1
                pos_set = _rx_merge_intervals(raw_intvs)
                if flags.ignore_case:
                    pos_set = _rx_casefold_intervals(pos_set, ascii_only=flags.ascii_only)
                return _rx_complement(pos_set) if negated else pos_set
            first_item = False
            start_cp: Optional[int] = None
            if ch == "\\":
                self._pos += 1
                if self._pos < self._n and self._pat[self._pos] in ("d", "D", "w", "W", "s", "S"):
                    cat_c = self._pat[self._pos]
                    self._pos += 1
                    raw_intvs.extend(self._category_set(cat_c, flags))
                    continue
                start_cp = self._read_escaped_codepoint(in_char_class=True)
            else:
                self._pos += 1
                start_cp = ord(ch)
            if start_cp is None:
                continue
            if self._pos + 1 < self._n and self._pat[self._pos] == "-" and self._pat[self._pos + 1] != "]":
                self._pos += 1
                if self._pat[self._pos] == "\\":
                    self._pos += 1
                    if self._pos < self._n and self._pat[self._pos] in ("d", "D", "w", "W", "s", "S"):
                        raise _RxUnsafeError("Category in character range")
                    end_cp = self._read_escaped_codepoint(in_char_class=True)
                else:
                    end_cp = ord(self._pat[self._pos])
                    self._pos += 1
                if end_cp is None or end_cp < start_cp:
                    raise _RxUnsafeError("Invalid range")
                raw_intvs.append((start_cp, end_cp))
            else:
                raw_intvs.append((start_cp, start_cp))
        raise _RxUnsafeError("Unclosed character class")

    def _parse_group(self, flags: _RxFlags) -> tuple[_RxNode, _RxFlags]:
        """於 '(' 後入 flags 解析群組 -> 處理非捕獲/命名/環視拒條件群組 -> 回 (_RxNode, _RxFlags) 或拋錯。"""
        if self._pos < self._n and self._pat[self._pos] == "?":
            self._pos += 1
            if self._pos >= self._n:
                raise _RxUnsafeError("Malformed group")
            nxt = self._pat[self._pos]
            if nxt == "#":
                end_c = self._pat.find(")", self._pos + 1)
                if end_c == -1:
                    raise _RxUnsafeError("Unclosed comment")
                self._pos = end_c + 1
                return (_rx_make_empty_node(), flags)
            if nxt == ":":
                self._pos += 1
                inner = self.parse_expr(flags, stop_at_paren=True)
                return (inner, flags)
            if nxt == ">":
                self._pos += 1
                inner_at = self.parse_expr(flags, stop_at_paren=True)
                return (inner_at, flags)
            if nxt == "P":
                self._pos += 1
                if self._pos < self._n and self._pat[self._pos] == "<":
                    end_nm = self._pat.find(">", self._pos + 1)
                    if end_nm == -1:
                        raise _RxUnsafeError("Malformed named group")
                    self._pos = end_nm + 1
                    inner_nm = self.parse_expr(flags, stop_at_paren=True)
                    return (inner_nm, flags)
                raise _RxUnsafeError("Named backreference forbidden")
            if nxt == "(":
                raise _RxUnsafeError("Conditional regex group forbidden")
            if nxt in ("=", "!"):
                self._pos += 1
                la = self.parse_expr(flags, stop_at_paren=True)
                if la.has_any_quant or la.has_alt or la.has_lookaround:
                    raise _RxUnsafeError("Quantified or nested lookaround forbidden")
                return (_rx_make_empty_node(has_lookaround=True), flags)
            if nxt == "<" and self._pos + 1 < self._n and self._pat[self._pos + 1] in ("=", "!"):
                self._pos += 2
                lb = self.parse_expr(flags, stop_at_paren=True)
                if lb.has_any_quant or lb.has_alt or lb.has_lookaround:
                    raise _RxUnsafeError("Quantified or nested lookbehind forbidden")
                return (_rx_make_empty_node(has_lookaround=True), flags)
            add_f = ""
            sub_f = ""
            in_sub = False
            while self._pos < self._n and self._pat[self._pos] not in (":", ")"):
                fc = self._pat[self._pos]
                self._pos += 1
                if fc == "-":
                    in_sub = True
                elif fc in "aiLmsux":
                    if in_sub:
                        sub_f += fc
                    else:
                        add_f += fc
                else:
                    raise _RxUnsafeError("Unknown inline flag")
            if self._pos >= self._n:
                raise _RxUnsafeError("Unclosed inline flag")
            sep_c = self._pat[self._pos]
            self._pos += 1
            scoped_flags = _rx_apply_flag_str(flags, add_f, sub_f)
            if sep_c == ")":
                if sub_f:
                    raise _RxUnsafeError("Invalid global inline flag negation")
                return (_rx_make_empty_node(), scoped_flags)
            inner_sc = self.parse_expr(scoped_flags, stop_at_paren=True)
            return (inner_sc, flags)
        inner_cap = self.parse_expr(flags, stop_at_paren=True)
        return (inner_cap, flags)

    def _parse_sequence(
        self,
        flags: _RxFlags,
        *,
        stop_at_paren: bool,
        implicit_unanchored_prefix: bool = False,
    ) -> tuple[_RxNode, _RxFlags]:
        """入 flags, stop_at_paren 與未錨定旗標 -> 解析串接項攔未錨定無界量詞與尾集交疊 -> 回 (_RxNode, _RxFlags) 或拋錯。"""
        items: list[_RxNode] = []
        cur_flags = flags
        while self._pos < self._n:
            ch = self._pat[self._pos]
            if ch == "|" or (stop_at_paren and ch == ")"):
                break
            if ch in ("*", "+", "?"):
                raise _RxUnsafeError("Dangling quantifier")
            if ch == "(":
                self._pos += 1
                atom, cur_flags = self._parse_group(cur_flags)
            elif ch == "[":
                self._pos += 1
                atom = _rx_make_char_node(self._parse_char_class(cur_flags))
            elif ch == ".":
                self._pos += 1
                dot_set = _RX_ALL_SYMS if cur_flags.dotall else _rx_complement(((10, 10),))
                atom = _rx_make_char_node(dot_set)
            elif ch == "^":
                self._pos += 1
                is_str_start = not cur_flags.multiline
                atom = _rx_make_empty_node(
                    anchored_start=is_str_start,
                    is_start_anchor=is_str_start,
                    is_fallible_assertion=True,
                )
            elif ch == "$":
                self._pos += 1
                atom = _rx_make_empty_node(is_fallible_assertion=True)
            elif ch == "\\":
                self._pos += 1
                if self._pos >= self._n:
                    raise _RxUnsafeError("Trailing escape")
                esc_c = self._pat[self._pos]
                if esc_c == "A":
                    self._pos += 1
                    atom = _rx_make_empty_node(
                        anchored_start=True,
                        is_start_anchor=True,
                        is_fallible_assertion=True,
                    )
                elif esc_c in ("Z", "b", "B"):
                    self._pos += 1
                    atom = _rx_make_empty_node(is_fallible_assertion=True)
                elif esc_c in ("d", "D", "w", "W", "s", "S"):
                    self._pos += 1
                    atom = _rx_make_char_node(self._category_set(esc_c, cur_flags))
                else:
                    cp_e = self._read_escaped_codepoint(in_char_class=False)
                    intv_e: _RxIntvSet = ((cp_e, cp_e),) if cp_e is not None else ()
                    if cur_flags.ignore_case and intv_e:
                        intv_e = _rx_casefold_intervals(intv_e, ascii_only=cur_flags.ascii_only)
                    atom = _rx_make_char_node(intv_e)
            else:
                self._pos += 1
                cp_lit = ord(ch)
                intv_l: _RxIntvSet = ((cp_lit, cp_lit),)
                if cur_flags.ignore_case:
                    intv_l = _rx_casefold_intervals(intv_l, ascii_only=cur_flags.ascii_only)
                atom = _rx_make_char_node(intv_l)

            if self._pos < self._n:
                q_ch = self._pat[self._pos]
                q_bounds: Optional[tuple[int, Optional[int]]] = None
                if q_ch == "*":
                    self._pos += 1
                    q_bounds = (0, None)
                elif q_ch == "+":
                    self._pos += 1
                    q_bounds = (1, None)
                elif q_ch == "?":
                    self._pos += 1
                    q_bounds = (0, 1)
                elif q_ch == "{":
                    parsed_b = _rx_parse_brace_bounds(self._pat, self._pos)
                    if parsed_b is not None:
                        self._pos = parsed_b.next_idx
                        q_bounds = (parsed_b.min_rep, parsed_b.max_rep)
                if q_bounds is not None:
                    if self._pos < self._n and self._pat[self._pos] in ("?", "+"):
                        self._pos += 1
                    if self._pos < self._n and self._pat[self._pos] in ("*", "+", "?", "{"):
                        if self._pat[self._pos] != "{" or _rx_parse_brace_bounds(self._pat, self._pos) is not None:
                            raise _RxUnsafeError("Chained quantifier")
                    atom = _rx_apply_quantifier(atom, q_bounds[0], q_bounds[1])
            items.append(atom)

        seq_anchored_start = False
        for raw_it in items:
            if raw_it.anchored_start or raw_it.is_start_anchor:
                seq_anchored_start = True
                break
            if raw_it.nullable and not raw_it.first_set and not raw_it.has_any_quant and not raw_it.has_alt:
                continue
            break

        seq_can_scan_and_fail = any(it.can_scan_and_fail for it in items)
        if not seq_can_scan_and_fail:
            suffix_fallible = False
            for rev_it in reversed(items):
                if rev_it.has_unbounded_quant and suffix_fallible:
                    seq_can_scan_and_fail = True
                    break
                if not rev_it.nullable or rev_it.is_fallible_assertion:
                    suffix_fallible = True

        has_la = any(it.has_lookaround for it in items)
        has_fallible_assert = any(it.is_fallible_assertion for it in items)
        non_empty_items = [
            it for it in items if not (it.nullable and not it.first_set and not it.has_any_quant and not it.has_alt)
        ]
        if not non_empty_items:
            return (
                _rx_make_empty_node(
                    has_lookaround=has_la,
                    anchored_start=seq_anchored_start,
                    is_fallible_assertion=has_fallible_assert,
                ),
                cur_flags,
            )

        # Why: re.search 未錨定匹配等價於隱式前綴 [\s\S]*，無界量詞後方若接續可失敗後綴或斷言將引發 O(N^2) 二次方掃描回溯。
        unanchored_prefix_active = implicit_unanchored_prefix and not seq_anchored_start
        if unanchored_prefix_active and seq_can_scan_and_fail:
            raise _RxUnsafeError("Unanchored unbounded quantifier with fallible suffix under search")

        if len(non_empty_items) == 1 and not unanchored_prefix_active:
            only_it = non_empty_items[0]
            if (
                (has_la and not only_it.has_lookaround)
                or (seq_anchored_start and not only_it.anchored_start)
                or (seq_can_scan_and_fail and not only_it.can_scan_and_fail)
                or (has_fallible_assert and not only_it.is_fallible_assertion)
            ):
                only_it = replace(
                    only_it,
                    has_lookaround=(has_la or only_it.has_lookaround),
                    can_scan_and_fail=(seq_can_scan_and_fail or only_it.can_scan_and_fail),
                    anchored_start=(seq_anchored_start or only_it.anchored_start),
                    is_fallible_assertion=(has_fallible_assert or only_it.is_fallible_assertion),
                )
            return (only_it, cur_flags)

        active_tail_var: _RxIntvSet = ()
        active_ambig_tail: _RxIntvSet = _RX_ALL_SYMS if unanchored_prefix_active else ()
        ambig_steps = 0
        seq_nullable = True
        seq_first: _RxIntvSet = ()
        seq_all: _RxIntvSet = ()
        seq_has_var = False
        seq_has_unbounded = False
        seq_has_any = False
        seq_has_alt = False

        for it in non_empty_items:
            if active_tail_var and it.has_var_quant and _rx_intersects(active_tail_var, it.first_set):
                raise _RxUnsafeError("Adjacent overlapping quantified subexpressions")
            ambig_steps += it.ambig_chain_steps
            if active_ambig_tail and it.ambig_tail_set and _rx_intersects(active_ambig_tail, it.first_set):
                ambig_steps += 1
            if ambig_steps >= 3:
                raise _RxUnsafeError("Chained overlapping ambiguous subexpressions")
            if seq_nullable:
                seq_first = _rx_union(seq_first, it.first_set)
            if not it.nullable:
                seq_nullable = False
            seq_all = _rx_union(seq_all, it.all_chars_set)
            seq_has_var = seq_has_var or it.has_var_quant
            seq_has_unbounded = seq_has_unbounded or it.has_unbounded_quant
            seq_has_any = seq_has_any or it.has_any_quant
            seq_has_alt = seq_has_alt or it.has_alt

            if it.nullable:
                active_tail_var = _rx_union(active_tail_var, it.tail_var_set)
            elif it.has_var_quant:
                active_tail_var = it.tail_var_set if it.tail_var_set else ()
            else:
                if active_tail_var and _rx_intersects(active_tail_var, it.all_chars_set):
                    active_tail_var = _rx_union(active_tail_var, it.tail_var_set)
                else:
                    active_tail_var = it.tail_var_set

            if it.nullable:
                active_ambig_tail = _rx_union(active_ambig_tail, it.ambig_tail_set)
            elif it.ambig_tail_set:
                active_ambig_tail = it.ambig_tail_set
            else:
                if active_ambig_tail and _rx_intersects(active_ambig_tail, it.all_chars_set):
                    active_ambig_tail = _rx_union(active_ambig_tail, it.ambig_tail_set)
                else:
                    active_ambig_tail = ()

        return (
            _RxNode(
                nullable=seq_nullable,
                first_set=seq_first,
                all_chars_set=seq_all,
                tail_var_set=active_tail_var,
                has_var_quant=seq_has_var,
                has_any_quant=seq_has_any,
                has_alt=seq_has_alt,
                has_lookaround=has_la,
                seq_items=tuple(non_empty_items),
                ambig_tail_set=active_ambig_tail,
                ambig_chain_steps=ambig_steps,
                has_unbounded_quant=seq_has_unbounded,
                can_scan_and_fail=seq_can_scan_and_fail,
                anchored_start=seq_anchored_start,
                is_fallible_assertion=has_fallible_assert,
            ),
            cur_flags,
        )

    def parse_expr(
        self,
        flags: _RxFlags,
        *,
        stop_at_paren: bool,
        implicit_unanchored_prefix: bool = False,
    ) -> _RxNode:
        """入 flags, stop_at_paren 與未錨定旗標 -> 解析 '|' 分支驗括號聯集首尾集 -> 回 _RxNode 或拋錯。"""
        branches: list[_RxNode] = []
        cur_flags = flags
        while True:
            seq_node, cur_flags = self._parse_sequence(
                cur_flags,
                stop_at_paren=stop_at_paren,
                implicit_unanchored_prefix=implicit_unanchored_prefix,
            )
            branches.append(seq_node)
            if self._pos < self._n and self._pat[self._pos] == "|":
                self._pos += 1
                continue
            break
        if stop_at_paren:
            if self._pos >= self._n or self._pat[self._pos] != ")":
                raise _RxUnsafeError("Unclosed group")
            self._pos += 1
        elif self._pos < self._n:
            raise _RxUnsafeError("Unexpected closing parenthesis")
        if len(branches) == 1:
            return branches[0]
        alt_null = any(b.nullable for b in branches)
        alt_first: _RxIntvSet = ()
        alt_all: _RxIntvSet = ()
        alt_tail: _RxIntvSet = ()
        alt_ambig_sub: _RxIntvSet = ()
        first_overlap = False
        for b in branches:
            if _rx_intersects(alt_first, b.first_set):
                first_overlap = True
            alt_first = _rx_union(alt_first, b.first_set)
            alt_all = _rx_union(alt_all, b.all_chars_set)
            alt_tail = _rx_union(alt_tail, b.tail_var_set)
            alt_ambig_sub = _rx_union(alt_ambig_sub, b.ambig_tail_set)
        is_optional_alt = alt_null and bool(alt_all)
        eff_tail_var = _rx_union(alt_tail, alt_all) if is_optional_alt else alt_tail
        eff_ambig_tail = alt_all if (first_overlap or is_optional_alt) else alt_ambig_sub
        max_branch_steps = max((b.ambig_chain_steps for b in branches), default=0)
        return _RxNode(
            nullable=alt_null,
            first_set=alt_first,
            all_chars_set=alt_all,
            tail_var_set=eff_tail_var,
            has_var_quant=is_optional_alt or any(b.has_var_quant for b in branches),
            has_any_quant=any(b.has_any_quant for b in branches),
            has_alt=True,
            has_lookaround=any(b.has_lookaround for b in branches),
            alt_branches=tuple(branches),
            ambig_tail_set=eff_ambig_tail,
            ambig_chain_steps=max_branch_steps,
            has_unbounded_quant=any(b.has_unbounded_quant for b in branches),
            can_scan_and_fail=any(b.can_scan_and_fail for b in branches),
            anchored_start=all(b.anchored_start for b in branches),
            is_fallible_assertion=any(b.is_fallible_assertion for b in branches),
        )


def has_regex_redos_risk(pattern: str, *, unanchored_search: bool = False) -> bool:
    """入 pattern 與 unanchored_search -> 驗型別拒>512 並以 _RxAnalyzer 靜態檢測回溯風險 -> 危險 True、安全 False。"""
    require_pure_str(pattern, "pattern")
    require_pure_bool(unanchored_search, "unanchored_search")
    if len(pattern) > 512:
        return True
    try:
        re.compile(pattern)
    except re.error:
        return False
    try:
        analyzer = _RxAnalyzer(pattern)
        _ = analyzer.parse_expr(
            _RxFlags(),
            stop_at_paren=False,
            implicit_unanchored_prefix=unanchored_search,
        )
    except (RecursionError, _RxUnsafeError):
        return True
    return False


def extract_json_schema_defaults(schema: JsonObject, defs: JsonObject) -> MutableJsonObject:
    """入 schema, defs -> 非 Mapping 回 {}，否則有界提取 default -> 回深拷貝 MutableJsonObject。"""
    if not isinstance(schema, Mapping) or not isinstance(defs, Mapping):
        return {}
    return _cfg_extract_json_schema_defaults_bounded(schema, defs, 0, frozenset(), [0])


def _cfg_matches_single_json_type(val: JsonValue, expected_type: str) -> bool:
    """入 val, expected_type -> 以 type(val) 嚴格區分 bool 與 int/float -> 回匹配 bool。"""
    if expected_type == "null":
        return val is None
    if expected_type == "boolean":
        return type(val) is bool
    if expected_type == "integer":
        return type(val) is int
    if expected_type == "number":
        return type(val) in (int, float)
    if expected_type == "string":
        return type(val) is str
    if expected_type == "array":
        return isinstance(val, list)
    if expected_type == "object":
        return isinstance(val, Mapping)
    return True


def _cfg_normalize_json_numbers(item: JsonValue) -> JsonValue:
    """入 item: JsonValue -> 遞迴走訪 list/Mapping 將整數值 float 轉 int -> 回 JsonValue。"""
    if type(item) is float and math.isfinite(item) and item.is_integer():
        return int(item)
    if isinstance(item, list):
        return [_cfg_normalize_json_numbers(sub) for sub in item]
    if isinstance(item, Mapping):
        return {str(k): _cfg_normalize_json_numbers(v) for k, v in item.items()}
    return item


def _cfg_json_canonical_item_key(item: JsonValue) -> str:
    """入 item: JsonValue -> 正規化 float 後轉排序鍵禁 NaN JSON -> 回 str，含 NaN 拋 ValueError。"""
    return json.dumps(_cfg_normalize_json_numbers(item), sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


class _CfgUnproductiveCycleError(YscbError):
    """Schema 遞迴無進展循環例外，防組合器誤吞循環。"""


def _cfg_validate_json_schema_node(
    val: JsonValue,
    raw_schema: JsonObject | bool,
    defs: JsonObject,
    ptr: str,
    depth: int = 0,
    budget: Optional[list[int]] = None,
    memo: Optional[dict[tuple[object, int, str], Optional[str]]] = None,
    pinned_schemas: Optional[list[object]] = None,
    in_progress: Optional[set[tuple[object, int, str]]] = None,
    unc_anchor: Optional[HostPath] = None,
) -> None:
    """入 val, raw_schema 與預算 -> 解 $ref 攔深>32/節點>4096/循環快取 -> 違規拋 YscbError。"""
    loc = ptr or "/"
    if depth > _CFG_MAX_SCHEMA_DEPTH:
        raise _CfgSchemaDefinitionError(
            ErrorCode.CONFIG_INVALID,
            f"Config violation at '{loc}': schema or payload nesting exceeded maximum depth ({_CFG_MAX_SCHEMA_DEPTH}).",
        )
    if type(raw_schema) is bool:
        if raw_schema is False:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': schema forbids value (false).")
        return
    eff_budget = budget if budget is not None else [0]
    eff_memo: dict[tuple[object, int, str], Optional[str]] = memo if memo is not None else {}
    eff_pinned = pinned_schemas if pinned_schemas is not None else []
    eff_in_prog: set[tuple[object, int, str]] = in_progress if in_progress is not None else set()
    schema, schema_key = _cfg_deref_json_schema_with_key(raw_schema, defs, depth, eff_pinned)
    eff_pinned.append(schema)
    memo_key = (schema_key, id(val), ptr)
    if memo_key in eff_memo:
        cached_err = eff_memo[memo_key]
        if cached_err is None:
            return
        raise YscbError(ErrorCode.CONFIG_INVALID, cached_err)
    if memo_key in eff_in_prog:
        raise _CfgUnproductiveCycleError(
            ErrorCode.CONFIG_INVALID,
            f"Config violation at '{loc}': unproductive recursive schema cycle.",
        )
    eff_budget[0] += 1
    if eff_budget[0] > _CFG_MAX_SCHEMA_VISITS:
        raise _CfgSchemaDefinitionError(
            ErrorCode.CONFIG_INVALID,
            f"Config violation at '{loc}': schema validation exceeded maximum node budget ({_CFG_MAX_SCHEMA_VISITS}).",
        )
    eff_in_prog.add(memo_key)
    try:
        _cfg_validate_json_schema_node_body(
            val,
            schema,
            defs,
            ptr,
            loc,
            depth,
            eff_budget,
            eff_memo,
            eff_pinned,
            eff_in_prog,
            unc_anchor,
        )
    except (_CfgSchemaDefinitionError, _CfgUnproductiveCycleError):
        raise
    except YscbError as exc:
        eff_memo[memo_key] = exc.detail.message
        raise
    finally:
        eff_in_prog.discard(memo_key)
    eff_memo[memo_key] = None


def _cfg_validate_json_schema_node_body(
    val: JsonValue,
    schema: JsonObject,
    defs: JsonObject,
    ptr: str,
    loc: str,
    depth: int,
    eff_budget: list[int],
    eff_memo: dict[tuple[object, int, str], Optional[str]],
    eff_pinned: list[object],
    eff_in_prog: set[tuple[object, int, str]],
    unc_anchor: Optional[HostPath] = None,
) -> None:

    """入 schema, val -> 驗組合器、型別、Decimal、ReDoS 正則/base64/VO 與容器 -> 違規拋 YscbError。"""
    if "const" in schema:
        expected_c = schema["const"]
        if type(val) is not type(expected_c) or val != expected_c:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': expected const {expected_c!r}.")

    raw_enum = schema.get("enum")
    if isinstance(raw_enum, list):
        if not any(type(val) is type(ev) and val == ev for ev in raw_enum):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': value {val!r} not in enum {raw_enum!r}.")

    not_sc = schema.get("not")
    if isinstance(not_sc, Mapping) or type(not_sc) is bool:
        matched_not = False
        saw_not_cycle = False
        try:
            _cfg_validate_json_schema_node(val, not_sc, defs, ptr, depth + 1, eff_budget, eff_memo, eff_pinned, eff_in_prog, unc_anchor)
            matched_not = True
        except _CfgSchemaDefinitionError:
            raise
        except _CfgUnproductiveCycleError:
            saw_not_cycle = True
        except YscbError:
            pass
        if matched_not:
            if saw_not_cycle:
                raise _CfgUnproductiveCycleError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': value matched forbidden 'not' schema.")
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': value matched forbidden 'not' schema.")

    for comb_key in ("allOf",):
        comb_list = schema.get(comb_key)
        if isinstance(comb_list, list):
            for sub_sc in comb_list:
                if isinstance(sub_sc, Mapping) or type(sub_sc) is bool:
                    _cfg_validate_json_schema_node(val, sub_sc, defs, ptr, depth + 1, eff_budget, eff_memo, eff_pinned, eff_in_prog, unc_anchor)

    any_of = schema.get("anyOf")
    if isinstance(any_of, list):
        matched_any = False
        saw_any_cycle = False
        for branch in any_of:
            if branch is True:
                matched_any = True
                break
            if branch is False or not isinstance(branch, Mapping):
                continue
            try:
                _cfg_validate_json_schema_node(val, branch, defs, ptr, depth + 1, eff_budget, eff_memo, eff_pinned, eff_in_prog, unc_anchor)
                matched_any = True
                break
            except _CfgSchemaDefinitionError:
                raise
            except _CfgUnproductiveCycleError:
                saw_any_cycle = True
                continue
            except YscbError:
                continue
        if not matched_any:
            err_cls = _CfgUnproductiveCycleError if saw_any_cycle else YscbError
            raise err_cls(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': value {val!r} did not match anyOf schema.")

    one_of = schema.get("oneOf")
    if isinstance(one_of, list):
        match_cnt = 0
        saw_one_cycle = False
        for branch in one_of:
            if branch is True:
                match_cnt += 1
                continue
            if branch is False or not isinstance(branch, Mapping):
                continue
            try:
                _cfg_validate_json_schema_node(val, branch, defs, ptr, depth + 1, eff_budget, eff_memo, eff_pinned, eff_in_prog, unc_anchor)
                match_cnt += 1
            except _CfgSchemaDefinitionError:
                raise
            except _CfgUnproductiveCycleError:
                saw_one_cycle = True
                continue
            except YscbError:
                continue
        if match_cnt != 1:
            err_cls = _CfgUnproductiveCycleError if saw_one_cycle else YscbError
            raise err_cls(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': value {val!r} matched {match_cnt} oneOf branches (expected 1).")

    raw_type = schema.get("type")
    if type(raw_type) is str:
        if not _cfg_matches_single_json_type(val, raw_type):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': expected JSON type '{raw_type}', got {type(val).__name__}.")
    elif isinstance(raw_type, list) and raw_type:
        type_names = [t for t in raw_type if type(t) is str]
        if type_names and not any(_cfg_matches_single_json_type(val, t) for t in type_names):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': expected JSON type in {type_names!r}, got {type(val).__name__}.")

    if type(val) in (int, float):
        min_v = schema.get("minimum")
        max_v = schema.get("maximum")
        ex_min = schema.get("exclusiveMinimum")
        ex_max = schema.get("exclusiveMaximum")
        mult_of = schema.get("multipleOf")
        if type(min_v) in (int, float) and val < min_v:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} < minimum {min_v}.")
        if type(max_v) in (int, float) and val > max_v:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} > maximum {max_v}.")
        if type(ex_min) in (int, float) and val <= ex_min:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} <= exclusiveMinimum {ex_min}.")
        if type(ex_max) in (int, float) and val >= ex_max:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} >= exclusiveMaximum {ex_max}.")
        if type(mult_of) in (int, float) and math.isfinite(mult_of) and mult_of > 0:
            if type(val) is int and type(mult_of) is int:
                if val % mult_of != 0:
                    raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} is not a multipleOf {mult_of}.")
            else:
                if not math.isfinite(val):
                    raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} is not a multipleOf {mult_of}.")
                try:
                    with decimal.localcontext() as dctx:
                        dctx.prec = 64
                        d_val = decimal.Decimal(str(val))
                        d_mult = decimal.Decimal(str(mult_of))
                        rem = abs(d_val % d_mult)
                        tol = decimal.Decimal("1e-9") * d_mult
                        is_mult = rem <= tol or abs(rem - d_mult) <= tol
                except (ArithmeticError, ValueError) as exc:
                    raise YscbError(
                        ErrorCode.CONFIG_INVALID,
                        f"Config violation at '{loc}': {val} is not a multipleOf {mult_of}.",
                    ) from exc
                if not is_mult:
                    raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': {val} is not a multipleOf {mult_of}.")

    if type(val) is str:
        min_l = schema.get("minLength")
        max_l = schema.get("maxLength")
        if type(min_l) is int and len(val) < min_l:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': string shorter than minLength {min_l}.")
        if type(max_l) is int and len(val) > max_l:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': string longer than maxLength {max_l}.")
        raw_pat = schema.get("pattern")
        if type(raw_pat) is str:
            if has_regex_redos_risk(raw_pat, unanchored_search=True):
                raise _CfgSchemaDefinitionError(
                    ErrorCode.CONFIG_INVALID,
                    f"Unsafe or oversized regex pattern at '{loc}'.",
                )
            try:
                compiled_pat = re.compile(raw_pat)
            except re.error as exc:
                raise _CfgSchemaDefinitionError(ErrorCode.CONFIG_INVALID, f"Invalid regex pattern at '{loc}': {exc}") from exc
            if compiled_pat.search(val) is None:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': string {val!r} does not match pattern {raw_pat!r}.")
        if schema.get("contentEncoding") == "base64":
            if any(ch.isspace() for ch in val):
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': invalid base64 whitespace.")
            try:
                raw_b = base64.b64decode(val.encode("ascii"), validate=True)
            except (UnicodeEncodeError, binascii.Error, ValueError) as exc:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': invalid base64 string: {exc}") from exc
            if base64.b64encode(raw_b).decode("ascii") != val:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': non-canonical base64 padding.")
        vo_tag = schema.get("x-yscb-vo")
        if type(vo_tag) is str and vo_tag in _CFG_VO_VALIDATORS:
            try:
                if vo_tag == "HostPath":
                    _cfg_check_lexical_host_path_unc(val, unc_anchor)
                _CFG_VO_VALIDATORS[vo_tag](val)
            except (TypeError, ValueError) as exc:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': invalid {vo_tag} {val!r}: {exc}") from exc

    if isinstance(val, list):
        min_i = schema.get("minItems")
        max_i = schema.get("maxItems")
        if type(min_i) is int and len(val) < min_i:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': array has fewer than {min_i} items.")
        if type(max_i) is int and len(val) > max_i:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': array exceeds {max_i} items.")
        if schema.get("uniqueItems") is True:
            seen_u: set[str] = set()
            for item_u in val:
                uk = _cfg_json_canonical_item_key(item_u)
                if uk in seen_u:
                    raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': duplicate array item violates uniqueItems.")
                seen_u.add(uk)
        pfx_items = schema.get("prefixItems")
        if isinstance(pfx_items, list):
            if schema.get("items") is False and len(val) > len(pfx_items):
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': tuple array exceeds {len(pfx_items)} elements.")
            for idx, (sub_v, sub_s) in enumerate(zip(val, pfx_items)):
                if isinstance(sub_s, Mapping) or type(sub_s) is bool:
                    _cfg_validate_json_schema_node(sub_v, sub_s, defs, f"{ptr}/{idx}", depth + 1, eff_budget, eff_memo, eff_pinned, eff_in_prog, unc_anchor)
        items_sc = schema.get("items")
        if items_sc is False and not isinstance(pfx_items, list) and len(val) > 0:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': non-empty array rejected by items: false.")
        if isinstance(items_sc, Mapping):
            start_i = len(pfx_items) if isinstance(pfx_items, list) else 0
            for idx in range(start_i, len(val)):
                _cfg_validate_json_schema_node(val[idx], items_sc, defs, f"{ptr}/{idx}", depth + 1, eff_budget, eff_memo, eff_pinned, eff_in_prog, unc_anchor)

    if isinstance(val, Mapping):
        min_p = schema.get("minProperties")
        max_p = schema.get("maxProperties")
        if type(min_p) is int and len(val) < min_p:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': object has fewer than {min_p} properties.")
        if type(max_p) is int and len(val) > max_p:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': object exceeds {max_p} properties.")
        req_keys = schema.get("required")
        if isinstance(req_keys, list):
            for rk in req_keys:
                if type(rk) is str and rk not in val:
                    raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': missing required property {rk!r}.")
        prop_names_sc = schema.get("propertyNames")
        props = schema.get("properties")
        props_map = props if isinstance(props, Mapping) else {}
        pat_props = schema.get("patternProperties")
        pat_props_list: list[tuple[re.Pattern[str], JsonObject | bool]] = []
        if isinstance(pat_props, Mapping):
            for p_rx_raw, p_rx_sc in pat_props.items():
                if type(p_rx_raw) is str and (isinstance(p_rx_sc, Mapping) or type(p_rx_sc) is bool):
                    if has_regex_redos_risk(p_rx_raw, unanchored_search=True):
                        raise _CfgSchemaDefinitionError(
                            ErrorCode.CONFIG_INVALID,
                            f"Unsafe or oversized patternProperties regex at '{loc}'.",
                        )
                    try:
                        pat_props_list.append((re.compile(p_rx_raw), p_rx_sc))
                    except re.error as exc:
                        raise _CfgSchemaDefinitionError(
                            ErrorCode.CONFIG_INVALID,
                            f"Invalid patternProperties regex at '{loc}': {exc}",
                        ) from exc
        add_props = schema.get("additionalProperties", True)
        for k, v in val.items():
            child_ptr = f"{ptr}/{k}"
            if (isinstance(prop_names_sc, Mapping) or type(prop_names_sc) is bool) and type(k) is str:
                _cfg_validate_json_schema_node(k, prop_names_sc, defs, child_ptr, depth + 1, eff_budget, eff_memo, eff_pinned, eff_in_prog, unc_anchor)
            matched_prop_or_pat = False
            if k in props_map:
                matched_prop_or_pat = True
                p_sc = props_map[k]
                if isinstance(p_sc, Mapping) or type(p_sc) is bool:
                    _cfg_validate_json_schema_node(v, p_sc, defs, child_ptr, depth + 1, eff_budget, eff_memo, eff_pinned, eff_in_prog, unc_anchor)
            if type(k) is str and pat_props_list:
                for comp_rx, rx_sc in pat_props_list:
                    if comp_rx.search(k) is not None:
                        matched_prop_or_pat = True
                        _cfg_validate_json_schema_node(v, rx_sc, defs, child_ptr, depth + 1, eff_budget, eff_memo, eff_pinned, eff_in_prog, unc_anchor)
            if not matched_prop_or_pat:
                if add_props is False:
                    raise YscbError(ErrorCode.CONFIG_INVALID, f"Config violation at '{loc}': unknown configuration property {k!r}.")
                if isinstance(add_props, Mapping):
                    _cfg_validate_json_schema_node(v, add_props, defs, child_ptr, depth + 1, eff_budget, eff_memo, eff_pinned, eff_in_prog, unc_anchor)


def _cfg_validate_against_loaded_schema(
    schema_doc: Optional[JsonObject],
    candidate_doc: JsonObject,
    *,
    defaults_doc: Optional[JsonObject] = None,
    unc_anchor: Optional[HostPath] = None,
) -> None:
    """入已載入之可選 schema_doc、候選組態與基準根 -> 覆疊預設值後驗證 JSON Schema 契約 -> 違規拋 YscbError。"""
    if schema_doc is None:
        return
    raw_defs = schema_doc.get("$defs")
    if not isinstance(raw_defs, Mapping):
        raw_defs = schema_doc.get("definitions")
    defs_map: JsonObject = raw_defs if isinstance(raw_defs, Mapping) else {}
    eff_defaults = defaults_doc if defaults_doc is not None else extract_json_schema_defaults(schema_doc, defs_map)
    effective_doc = cfg_deep_merge_json_objects(eff_defaults, candidate_doc)
    _cfg_validate_json_schema_node(effective_doc, schema_doc, defs_map, "", unc_anchor=unc_anchor)



def _cfg_ensure_private_local_dirs(yscb_root: HostPath, mod_id: ModuleId) -> None:
    """入 yscb_root, mod_id -> 以 ensure_private_dir 建 .config.local/<mod>(0o700) -> 違規拋 YscbError。"""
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


_CfgSecretPathToken: TypeAlias = tuple[bool, str]
_CfgSecretPath: TypeAlias = tuple[_CfgSecretPathToken, ...]


def _cfg_walk_type_hint_secret_paths(
    hint_tp: object,
    prefix: _CfgSecretPath,
    out: set[_CfgSecretPath],
    ancestors: frozenset[type[object]],
    depth: int = 0,
) -> None:
    """入 hint_tp, prefix, ancestors -> 深<=24 展開 Union/容器與 dataclass -> 機密路徑寫入 out。"""
    if depth > 24 or hint_tp is None:
        return
    orig = get_origin(hint_tp)
    if orig is Annotated:
        args = get_args(hint_tp)
        if args:
            _cfg_walk_type_hint_secret_paths(args[0], prefix, out, ancestors, depth + 1)
        return
    if orig is Union or orig is types.UnionType:
        for arg in get_args(hint_tp):
            if arg is not type(None):
                _cfg_walk_type_hint_secret_paths(arg, prefix, out, ancestors, depth + 1)
        return
    if orig is tuple:
        t_args = get_args(hint_tp)
        if t_args and Ellipsis not in t_args:
            for idx_t, arg in enumerate(t_args):
                _cfg_walk_type_hint_secret_paths(arg, (*prefix, (True, f"idx:{idx_t}")), out, ancestors, depth + 1)
            return
        wild_t_prefix = (*prefix, (True, "idx:*"))
        for arg in t_args:
            if arg is not Ellipsis:
                _cfg_walk_type_hint_secret_paths(arg, wild_t_prefix, out, ancestors, depth + 1)
        return
    if orig in (list, Sequence, cabc.Sequence, set, frozenset):
        wild_prefix = (*prefix, (True, "idx:*"))
        for arg in get_args(hint_tp):
            if arg is not Ellipsis:
                _cfg_walk_type_hint_secret_paths(arg, wild_prefix, out, ancestors, depth + 1)
        return
    if orig in (dict, Mapping, cabc.Mapping):
        args = get_args(hint_tp)
        if len(args) == 2:
            _cfg_walk_type_hint_secret_paths(args[1], (*prefix, (True, "")), out, ancestors, depth + 1)
        return
    target_tp = orig if isinstance(orig, type) else hint_tp
    if isinstance(target_tp, type) and dataclasses.is_dataclass(target_tp):
        _cfg_collect_dataclass_secret_paths(target_tp, prefix, out, ancestors)


def _cfg_collect_dataclass_secret_paths(
    schema_cls: type[object],
    prefix: _CfgSecretPath,
    out: set[_CfgSecretPath],
    ancestors: frozenset[type[object]],
) -> None:
    """入 schema_cls, prefix, ancestors -> 掃 SECRET_FIELD_METADATA_KEY 與型別 -> 寫入 out。"""
    if not isinstance(schema_cls, type) or not dataclasses.is_dataclass(schema_cls) or schema_cls in ancestors:
        return
    next_ancestors = ancestors | {schema_cls}
    try:
        hints = resolve_dataclass_init_hints(schema_cls)
    except YscbError:
        hints = {}
    for fld in dataclasses.fields(schema_cls):
        fp = (*prefix, (False, fld.name))
        if fld.metadata.get(SECRET_FIELD_METADATA_KEY) is True:
            out.add(fp)
        hint_tp = hints.get(fld.name)
        if hint_tp is not None:
            _cfg_walk_type_hint_secret_paths(hint_tp, fp, out, next_ancestors, 0)


def _cfg_collect_schema_secret_paths(
    node: Mapping[str, JsonValue],
    defs: JsonObject,
    prefix: _CfgSecretPath,
    out: set[_CfgSecretPath],
    depth: int = 0,
    seen_refs: frozenset[str] = frozenset(),
    budget: Optional[list[int]] = None,
    memo: Optional[set[tuple[int, _CfgSecretPath]]] = None,
) -> None:
    """入 node, defs -> 有界收集 writeOnly/x-yscb-secret(超限萬用遮罩) -> 寫入 out 回 None。"""
    eff_budget = budget if budget is not None else [0]
    eff_memo = memo if memo is not None else set()
    memo_k = (id(node), prefix)
    if memo_k in eff_memo:
        return
    eff_memo.add(memo_k)
    eff_budget[0] += 1
    if depth > _CFG_MAX_SCHEMA_DEPTH or eff_budget[0] > _CFG_MAX_SCHEMA_VISITS:
        out.add(prefix if prefix else ((True, ""),))
        return
    ref = node.get("$ref")
    if type(ref) is str and (ref.startswith("#/$defs/") or ref.startswith("#/definitions/")):
        ref_name = ref.split("/", 2)[-1]
        if ref_name not in seen_refs:
            ref_target = defs.get(ref_name)
            if isinstance(ref_target, Mapping):
                _cfg_collect_schema_secret_paths(
                    ref_target,
                    defs,
                    prefix,
                    out,
                    depth + 1,
                    seen_refs | {ref_name},
                    eff_budget,
                    eff_memo,
                )
    if (node.get("writeOnly") is True or node.get("x-yscb-secret") is True) and prefix:
        out.add(prefix)
    for combo_key in ("anyOf", "oneOf", "allOf"):
        branches = node.get(combo_key)
        if isinstance(branches, Sequence) and not isinstance(branches, (str, bytes)):
            for br in branches:
                if isinstance(br, Mapping):
                    _cfg_collect_schema_secret_paths(br, defs, prefix, out, depth + 1, seen_refs, eff_budget, eff_memo)
    props = node.get("properties")
    if isinstance(props, Mapping):
        for pk, pv in props.items():
            if type(pk) is str and isinstance(pv, Mapping):
                _cfg_collect_schema_secret_paths(pv, defs, (*prefix, (False, pk)), out, depth + 1, seen_refs, eff_budget, eff_memo)
    prefix_items = node.get("prefixItems")
    has_prefix_items = isinstance(prefix_items, Sequence) and not isinstance(prefix_items, (str, bytes))
    if has_prefix_items and isinstance(prefix_items, Sequence):
        for idx_p, p_item in enumerate(prefix_items):
            if isinstance(p_item, Mapping):
                _cfg_collect_schema_secret_paths(
                    p_item,
                    defs,
                    (*prefix, (True, f"idx:{idx_p}")),
                    out,
                    depth + 1,
                    seen_refs,
                    eff_budget,
                    eff_memo,
                )
    items_node = node.get("items")
    if isinstance(items_node, Mapping):
        items_tok = f"idx>={len(prefix_items)}" if (has_prefix_items and isinstance(prefix_items, Sequence)) else "idx:*"
        _cfg_collect_schema_secret_paths(items_node, defs, (*prefix, (True, items_tok)), out, depth + 1, seen_refs, eff_budget, eff_memo)
    pat_props = node.get("patternProperties")
    if isinstance(pat_props, Mapping):
        for pat_key, pat_sc in pat_props.items():
            if type(pat_key) is str and isinstance(pat_sc, Mapping):
                safe_tok = pat_key if (len(pat_key) <= 512 and not has_regex_redos_risk(pat_key, unanchored_search=True)) else ""
                _cfg_collect_schema_secret_paths(pat_sc, defs, (*prefix, (True, safe_tok)), out, depth + 1, seen_refs, eff_budget, eff_memo)
    add_props = node.get("additionalProperties")
    if isinstance(add_props, Mapping):
        _cfg_collect_schema_secret_paths(add_props, defs, (*prefix, (True, "")), out, depth + 1, seen_refs, eff_budget, eff_memo)


def _cfg_matches_secret_token(is_wild: bool, tok: str, seg: Optional[str | int]) -> bool:
    """入 is_wild, tok, seg -> 比對字面鍵、idx 規則或正則(re.error 回 True) -> 回匹配 bool。"""
    if not is_wild:
        return type(seg) is str and seg == tok
    if not tok:
        return type(seg) is str or seg is None
    if tok == "idx:*":
        return type(seg) is int or seg is None
    if tok.startswith("idx:"):
        return type(seg) is int and seg == int(tok[4:])
    if tok.startswith("idx>="):
        return type(seg) is int and seg >= int(tok[5:])
    if type(seg) is not str:
        return False
    try:
        return re.search(tok, seg) is not None
    except re.error:
        return True


def _cfg_matches_secret_path(
    secret_paths: frozenset[_CfgSecretPath],
    actual_path: tuple[Optional[str | int], ...],
) -> bool:
    """入 secret_paths, actual_path -> 比對非空等長路徑各段是否匹配 token -> 回匹配 bool。"""
    n = len(actual_path)
    if n == 0 or not secret_paths:
        return False
    for sp in secret_paths:
        if len(sp) != n:
            continue
        if all(_cfg_matches_secret_token(is_wild, tok, seg) for (is_wild, tok), seg in zip(sp, actual_path)):
            return True
    return False


def _cfg_mask_secret_leaf(val: JsonValue) -> JsonValue:
    """入 val: JsonValue -> 保留 None 與 ''，其餘替換為 '[REDACTED]' -> 回遮罩 JsonValue。"""
    if val is None:
        return None
    if type(val) is str and not val:
        return ""
    return _CFG_REDACTED_LITERAL


def _cfg_expand_active_schema_nodes(
    nodes: Sequence[tuple[Mapping[str, JsonValue], JsonObject]],
) -> tuple[tuple[Mapping[str, JsonValue], JsonObject], ...]:
    """入 (schema, defs) 序列 -> 4096 預算內 DFS 展開 $ref 與組合器 -> 回 tuple，超限拋 YscbError。"""
    expanded: list[tuple[Mapping[str, JsonValue], JsonObject]] = []
    visited_keys: set[tuple[int, int]] = set()
    visits = 0
    for start_node, defs in nodes:
        stack: list[tuple[Mapping[str, JsonValue], frozenset[str]]] = [(start_node, frozenset())]
        while stack:
            cur_n, seen_refs = stack.pop()
            v_key = (id(cur_n), id(defs))
            if v_key in visited_keys:
                continue
            visited_keys.add(v_key)
            visits += 1
            if visits > _CFG_MAX_SCHEMA_VISITS:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Configuration schema expansion exceeded maximum node budget ({_CFG_MAX_SCHEMA_VISITS}).",
                )
            expanded.append((cur_n, defs))
            ref = cur_n.get("$ref")
            if type(ref) is str and (ref.startswith("#/$defs/") or ref.startswith("#/definitions/")):
                ref_name = ref.split("/", 2)[-1]
                if ref_name not in seen_refs:
                    ref_target = defs.get(ref_name)
                    if isinstance(ref_target, Mapping):
                        stack.append((ref_target, seen_refs | {ref_name}))
            for combo_k in ("anyOf", "oneOf", "allOf"):
                branches = cur_n.get(combo_k)
                if isinstance(branches, Sequence) and not isinstance(branches, (str, bytes)):
                    for br in branches:
                        if isinstance(br, Mapping):
                            stack.append((br, seen_refs))
    return tuple(expanded)


def _cfg_advance_schema_for_prop(
    expanded_nodes: Sequence[tuple[Mapping[str, JsonValue], JsonObject]],
    prop_key: str,
) -> tuple[tuple[Mapping[str, JsonValue], JsonObject], ...]:
    """入展開 Schema 與 prop_key -> 取命中屬性/pattern/additional 展開 -> 回 tuple 或拋錯。"""
    next_nodes: list[tuple[Mapping[str, JsonValue], JsonObject]] = []
    for sc_node, defs in expanded_nodes:
        props = sc_node.get("properties")
        if isinstance(props, Mapping) and isinstance(props.get(prop_key), Mapping):
            child_p = props[prop_key]
            if isinstance(child_p, Mapping):
                next_nodes.append((child_p, defs))
        pat_props = sc_node.get("patternProperties")
        if isinstance(pat_props, Mapping):
            for pat_k, pat_sc in pat_props.items():
                if type(pat_k) is str and isinstance(pat_sc, Mapping):
                    if has_regex_redos_risk(pat_k, unanchored_search=True):
                        next_nodes.append((pat_sc, defs))
                        continue
                    try:
                        if re.search(pat_k, prop_key) is not None:
                            next_nodes.append((pat_sc, defs))
                    except re.error:
                        next_nodes.append((pat_sc, defs))
        add_props = sc_node.get("additionalProperties")
        if isinstance(add_props, Mapping):
            next_nodes.append((add_props, defs))
    return _cfg_expand_active_schema_nodes(next_nodes)


def _cfg_advance_schema_for_index(
    expanded_nodes: Sequence[tuple[Mapping[str, JsonValue], JsonObject]],
    idx: int,
) -> tuple[tuple[Mapping[str, JsonValue], JsonObject], ...]:
    """入展開 Schema 與 idx: int -> 取 prefixItems[idx] 或 items 展開 -> 回 tuple，超限拋 YscbError。"""
    next_nodes: list[tuple[Mapping[str, JsonValue], JsonObject]] = []
    for sc_node, defs in expanded_nodes:
        p_items = sc_node.get("prefixItems")
        if isinstance(p_items, Sequence) and not isinstance(p_items, (str, bytes)):
            if idx < len(p_items):
                pi = p_items[idx]
                if isinstance(pi, Mapping):
                    next_nodes.append((pi, defs))
                continue
        items_sc = sc_node.get("items")
        if isinstance(items_sc, Mapping):
            next_nodes.append((items_sc, defs))
    return _cfg_expand_active_schema_nodes(next_nodes)


def _cfg_is_dotted_key_secret_by_schema_or_path(
    raw_key: str,
    parent_path: tuple[Optional[str | int], ...],
    parent_schemas: tuple[tuple[Mapping[str, JsonValue], JsonObject], ...],
    secret_paths: frozenset[_CfgSecretPath],
) -> bool:
    """入 raw_key, parent_path, Schema -> 驗路徑或推進 Schema 查機密標記 -> 回 bool 或拋錯。"""
    segs = tuple(s for s in raw_key.split(".") if s)
    if len(segs) < 2:
        return False
    virtual_path = (*parent_path, *segs)
    if _cfg_matches_secret_path(secret_paths, virtual_path) or is_sensitive_key(segs[-1]):
        return True
    cur_sc = parent_schemas
    for seg in segs:
        if not cur_sc:
            break
        cur_sc = _cfg_advance_schema_for_prop(cur_sc, seg)
        if any(sc_n.get("writeOnly") is True or sc_n.get("x-yscb-secret") is True for sc_n, _defs in cur_sc):
            return True
    return False


# Why: 縱深遮罩——凡 config.local 覆寫、機密標記、點號私密鍵或敏感詞一律遮罩防憑證外洩。
def _cfg_redact_merged_node(
    val: JsonValue,
    has_local: bool,
    local_val: JsonValue,
    secret_paths: frozenset[_CfgSecretPath],
    path: tuple[Optional[str | int], ...],
    depth: int = 0,
    active_schemas: tuple[tuple[Mapping[str, JsonValue], JsonObject], ...] = (),
    literal_schema_props: frozenset[str] = frozenset(),
) -> JsonValue:
    """入 val, has_local 與機密集 -> 遞迴遮罩深>64、local 覆寫與敏感項 -> 回脫敏 JsonValue。"""
    if depth > 64:
        return _CFG_REDACTED_LITERAL
    is_sc_secret = bool(path) and any(
        sc_n.get("writeOnly") is True or sc_n.get("x-yscb-secret") is True
        for sc_n, _defs in active_schemas
    )
    if (
        is_sc_secret
        or _cfg_matches_secret_path(secret_paths, path)
        or (bool(path) and type(path[-1]) is str and is_sensitive_key(path[-1]))
    ):
        return _cfg_mask_secret_leaf(val)
    if isinstance(val, Mapping):
        if has_local and not isinstance(local_val, Mapping):
            return _CFG_REDACTED_LITERAL
        local_map = local_val if (has_local and isinstance(local_val, Mapping)) else None
        out_map: MutableJsonObject = {}
        for k, v in val.items():
            k_str = k if type(k) is str else str(k)
            child_has = local_map is not None and k_str in local_map
            child_local: JsonValue = local_map[k_str] if (local_map is not None and child_has) else None
            if (
                "." in k_str
                and not (depth == 0 and k_str in literal_schema_props)
                and _cfg_is_dotted_key_secret_by_schema_or_path(k_str, path, active_schemas, secret_paths)
            ):
                out_map[k_str] = _cfg_mask_secret_leaf(v)
                continue
            child_schemas = _cfg_advance_schema_for_prop(active_schemas, k_str) if active_schemas else ()
            out_map[k_str] = _cfg_redact_merged_node(
                v,
                child_has,
                child_local,
                secret_paths,
                (*path, k_str),
                depth + 1,
                child_schemas,
                literal_schema_props,
            )
        return out_map
    if isinstance(val, list):
        if has_local:
            return _cfg_mask_secret_leaf(val)
        return [
            _cfg_redact_merged_node(
                item,
                False,
                None,
                secret_paths,
                (*path, idx_item),
                depth + 1,
                _cfg_advance_schema_for_index(active_schemas, idx_item) if active_schemas else (),
                literal_schema_props,
            )
            for idx_item, item in enumerate(val)
        ]
    if has_local:
        return _cfg_mask_secret_leaf(val)
    return redact_sensitive_value(val)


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
    *,
    unc_anchor: Optional[HostPath] = None,
) -> TConfig:
    """入 schema_cls、merged_doc 與可選基準根 -> 預檢 UNC HostPath、覆疊預設值經 DataclassCodec 解碼 -> 回 TConfig 或拋錯。"""
    base_defaults = _cfg_extract_dataclass_defaults(schema_cls)
    effective_doc = cfg_deep_merge_json_objects(base_defaults, merged_doc)
    try:
        _cfg_precheck_typed_host_paths(schema_cls, effective_doc, unc_anchor)
        return DataclassCodec.decode(schema_cls, effective_doc)
    except YscbError as exc:
        if exc.detail.code == ErrorCode.CONFIG_INVALID:
            raise
        raise YscbError(ErrorCode.CONFIG_INVALID, exc.detail.message) from exc
    except (TypeError, ValueError) as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, safe_exception_summary(exc)) from exc


def _cfg_extract_literal_schema_props_from_doc(sc: Optional[JsonObject]) -> frozenset[str]:
    """入可選 sc -> 展開根 $ref/組合器取含 '.' 屬性名 -> 回 frozenset[str] 或拋錯。"""
    if not isinstance(sc, Mapping):
        return frozenset()
    raw_defs = sc.get("$defs")
    if not isinstance(raw_defs, Mapping):
        raw_defs = sc.get("definitions")
    defs_map: JsonObject = raw_defs if isinstance(raw_defs, Mapping) else {}
    found: set[str] = set()
    for node_sc, _d in _cfg_expand_active_schema_nodes(((sc, defs_map),)):
        props = node_sc.get("properties")
        if isinstance(props, Mapping):
            for k in props.keys():
                if type(k) is str and "." in k:
                    found.add(k)
    return frozenset(found)


def _cfg_read_literal_schema_props(yscb_root: HostPath, mod_id: ModuleId) -> frozenset[str]:
    """入 yscb_root, mod_id -> 讀可選 Schema 取含 '.' 根鍵，異常回空集 -> 回 frozenset[str]。"""
    try:
        sc = _cfg_read_strict_json_file(
            yscb_root, _CFG_MODULES_DIRNAME, mod_id.value, _CFG_MOD_SCHEMA_FILENAME, required=False
        )
    except YscbError:
        return frozenset()
    return _cfg_extract_literal_schema_props_from_doc(sc)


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


def _cfg_collect_staging_templates(
    staging_dir: HostPath,
) -> tuple[tuple[str, bytes], ...]:
    """入 staging_dir: HostPath -> 拒 symlink、驗 .tmpl 讀<=4MiB -> 回排序 tuple 或拋 YscbError。"""
    raw_root = str(staging_dir)
    if has_symlink_raw_path(raw_root):
        raise YscbError(
            ErrorCode.SECURITY_GATED,
            f"Refusing symlinked staging configurable directory: {staging_dir}",
        )
    if not os.path.lexists(raw_root):
        return ()
    if not os.path.isdir(raw_root):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"staging_configurable_dir must be a directory: {staging_dir}",
        )
    collected: list[tuple[str, bytes]] = []
    stack: list[tuple[str, tuple[str, ...]]] = [(raw_root, ())]
    while stack:
        cur_dir, rel_prefix = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Failed scanning '{cur_dir}': {safe_exception_summary(exc)}",
            ) from exc
        sub_dirs: list[tuple[str, tuple[str, ...]]] = []
        for ent in entries:
            if ent.is_symlink() or is_symlink_or_reparse(ent.path):
                raise YscbError(
                    ErrorCode.SECURITY_GATED,
                    f"Refusing symlink inside configurable staging directory: {ent.path}",
                )
            try:
                validate_relative_segment(ent.name, label="configurable entry")
            except ValueError as exc:
                raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
            try:
                is_dir = ent.is_dir(follow_symlinks=False)
                is_reg = ent.is_file(follow_symlinks=False)
            except OSError as exc:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Failed stat on '{ent.path}': {safe_exception_summary(exc)}",
                ) from exc
            if is_dir:
                sub_dirs.append((ent.path, (*rel_prefix, ent.name)))
                continue
            if not is_reg:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Unsupported non-regular file in configurable directory: {ent.path}",
                )
            if not ent.name.endswith(_CFG_TMPL_SUFFIX):
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"All files in configurable/ must end with '.tmpl', got {ent.name!r}",
                )
            stripped_name = ent.name[: -len(_CFG_TMPL_SUFFIX)]
            try:
                validate_relative_segment(stripped_name, label="configurable target filename")
            except ValueError as exc:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Invalid target filename derived from template {ent.name!r}: {exc}",
                ) from exc
            try:
                file_bytes = read_nofollow_regular_bytes(ent.path, max_bytes=MAX_JSON_FILE_BYTES)
            except OSError as exc:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Failed reading configurable template '{ent.path}': {safe_exception_summary(exc)}",
                ) from exc
            if file_bytes is None:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Unreadable or oversized configurable template (> 4 MiB): {ent.path}",
                )
            rel_posix = "/".join((*rel_prefix, stripped_name))
            collected.append((rel_posix, file_bytes))
        stack.extend(reversed(sub_dirs))
    collected.sort(key=lambda item: item[0])
    return tuple(collected)


def _cfg_hash_single_config_file(raw_path: str) -> Optional[str]:
    """入 raw_path: str -> 防 symlink 與缺檔後，.json 算排序鍵 'json:...' 雜湊、其餘算 'raw:...' -> 回 str/None。"""
    if has_symlink_raw_path(raw_path) or not os.path.lexists(raw_path):
        return None
    try:
        if raw_path.lower().endswith(".json"):
            try:
                raw_bytes = read_nofollow_regular_bytes(raw_path, max_bytes=MAX_JSON_FILE_BYTES)
            except OSError:
                raw_bytes = None
            if raw_bytes is not None:
                try:
                    parsed = strict_parse_json_object(raw_bytes.decode("utf-8"))
                    canonical = json.dumps(
                        parsed,
                        sort_keys=True,
                        separators=(",", ":"),
                        ensure_ascii=True,
                        allow_nan=False,
                    ).encode("utf-8")
                    return "json:" + hashlib.sha256(canonical).hexdigest()
                except (UnicodeDecodeError, ValueError):
                    return "raw:" + hashlib.sha256(raw_bytes).hexdigest()
        digest = hash_nofollow_regular_sha256(raw_path)
        return f"raw:{digest}" if digest else None
    except FileNotFoundError:
        return None


def _cfg_collect_dir_fingerprints(root_dir: HostPath, area_tag: str) -> list[tuple[str, str]]:
    """入 root_dir, area_tag -> 非 symlink 走訪略暫存檔算常規檔雜湊 -> 回排序 (path, hash) list。"""
    raw_root = str(root_dir)
    if has_symlink_raw_path(raw_root) or not os.path.isdir(raw_root):
        return []
    records: list[tuple[str, str]] = []
    for cur_dir, entries in walk_nonsymlink_dir_tree(raw_root):
        rel_dir = os.path.relpath(cur_dir, raw_root)
        dir_parts = () if rel_dir in ("", ".") else tuple(Path(rel_dir).parts)
        for ent in entries:
            if (
                ent.name.startswith(IGNORED_FS_PREFIXES)
                or is_atomic_staging_filename(ent.name)
                or ent.is_symlink()
                or is_symlink_or_reparse(ent.path)
            ):
                continue
            try:
                if not ent.is_file(follow_symlinks=False):
                    continue
            except OSError:
                continue
            f_digest = _cfg_hash_single_config_file(ent.path)
            if f_digest is not None:
                rel_posix = "/".join((*dir_parts, ent.name))
                records.append((f"{area_tag}:{rel_posix}", f_digest))
    records.sort(key=lambda item: item[0])
    return records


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


class ConfigStore:
    """實作 ConfigViewPort 之 2x2 組態管理器，綁無 symlink 雙根；以 _guard 與 FileLock 護快取與落盤。"""

    def __init__(self, *, host_dir: HostPath, yscb_root: HostPath) -> None:
        """入 host_dir, yscb_root -> 驗無 symlink HostPath 設 _guard(RLock) 與快取 -> 違規拋 YscbError。"""
        self._host_dir = _cfg_require_host_path(host_dir, "ConfigStore.host_dir")
        self._yscb_root = _cfg_require_host_path(yscb_root, "ConfigStore.yscb_root")
        self._guard = threading.RLock()
        self._write_lock_depth: int = 0
        self._module_cache: dict[ModuleId, _CfgModuleCacheEntry] = {}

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
                self._write_lock_depth -= 1
                if f_lock is not None:
                    f_lock.release()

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
        ):
            return cached.merged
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
        lit_props = _cfg_read_literal_schema_props(self._yscb_root, mod_id)
        merged = cfg_deep_merge_json_objects(
            _cfg_expand_dotted_layer_keys(proj_doc, literal_schema_props=lit_props),
            _cfg_expand_dotted_layer_keys(local_doc, literal_schema_props=lit_props),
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
                _cfg_precheck_typed_host_paths(HostConfig, base_doc, self._host_dir)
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
                _cfg_precheck_typed_host_paths(HostConfig, effective, self._host_dir)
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
        return _cfg_decode_with_schema(config_cls, merged, unc_anchor=self._yscb_root)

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
            cand_proj = _cfg_expand_dotted_layer_keys(proj_doc, literal_schema_props=lit_props) if local else target_doc
            cand_local = target_doc if local else _cfg_expand_dotted_layer_keys(local_doc, literal_schema_props=lit_props)
            cand_merged = cfg_deep_merge_json_objects(cand_proj, cand_local)
            if schema_cls is not None:
                _cfg_decode_with_schema(schema_cls, cand_merged, unc_anchor=self._yscb_root)
                if not local:
                    _cfg_decode_with_schema(schema_cls, cand_proj, unc_anchor=self._yscb_root)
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
                    unc_anchor=self._yscb_root,
                )
                if not local:
                    _cfg_validate_against_loaded_schema(
                        disk_schema,
                        cand_proj,
                        defaults_doc=schema_defaults,
                        unc_anchor=self._yscb_root,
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
            cand_proj = _cfg_expand_dotted_layer_keys(other_doc, literal_schema_props=lit_props) if local else existing_doc
            cand_local = existing_doc if local else _cfg_expand_dotted_layer_keys(other_doc, literal_schema_props=lit_props)
            cand_merged = cfg_deep_merge_json_objects(cand_proj, cand_local)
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
                    unc_anchor=self._yscb_root,
                )
                if not local:
                    _cfg_validate_against_loaded_schema(
                        disk_schema,
                        cand_proj,
                        defaults_doc=schema_defaults,
                        unc_anchor=self._yscb_root,
                    )
            dest = resolve_contained_subpath(self._yscb_root, sub_dir, mod_id.value, fname)
            if local:
                _cfg_ensure_private_local_dirs(self._yscb_root, mod_id)
            _cfg_write_json_checked(dest, existing_doc, file_mode=_CFG_LOCAL_FILE_MODE if local else None)
            self._module_cache.pop(mod_id, None)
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
            proj_doc = _cfg_read_strict_json_file(
                self._yscb_root,
                _CFG_PROJECT_DIRNAME,
                mod_id.value,
                _CFG_MOD_PROJECT_FILENAME,
                required=False,
            ) or {}
            local_doc = _cfg_read_strict_json_file(
                self._yscb_root,
                _CFG_LOCAL_DIRNAME,
                mod_id.value,
                _CFG_MOD_LOCAL_FILENAME,
                required=False,
            ) or {}
            disk_schema = _cfg_read_strict_json_file(
                self._yscb_root,
                _CFG_MODULES_DIRNAME,
                mod_id.value,
                _CFG_MOD_SCHEMA_FILENAME,
                required=False,
            )
            lit_props = _cfg_extract_literal_schema_props_from_doc(disk_schema)
            proj_norm = _cfg_expand_dotted_layer_keys(proj_doc, literal_schema_props=lit_props)
            local_norm = _cfg_expand_dotted_layer_keys(local_doc, literal_schema_props=lit_props)
            merged = cfg_deep_merge_json_objects(proj_norm, local_norm)
            secret_paths: set[_CfgSecretPath] = set()
            root_schemas: list[tuple[Mapping[str, JsonValue], JsonObject]] = []
            if schema_cls is not None:
                _cfg_collect_dataclass_secret_paths(schema_cls, (), secret_paths, frozenset())
                try:
                    cls_sc = SchemaExporter.export(schema_cls)
                    cls_raw_defs = cls_sc.get("$defs")
                    cls_defs: JsonObject = cls_raw_defs if isinstance(cls_raw_defs, Mapping) else {}
                    root_schemas.append((cls_sc, cls_defs))
                except (ValueError, TypeError, YscbError):
                    pass
            if disk_schema is not None:
                raw_defs = disk_schema.get("$defs")
                if not isinstance(raw_defs, Mapping):
                    raw_defs = disk_schema.get("definitions")
                defs_map: JsonObject = raw_defs if isinstance(raw_defs, Mapping) else {}
                _cfg_collect_schema_secret_paths(disk_schema, defs_map, (), secret_paths, 0)
                root_schemas.append((disk_schema, defs_map))
            expanded_roots = _cfg_expand_active_schema_nodes(root_schemas)
            redacted = _cfg_redact_merged_node(
                merged, bool(local_norm), local_norm, frozenset(secret_paths), (), 0, expanded_roots, lit_props
            )
            return dict(redacted) if isinstance(redacted, Mapping) else {}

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
        staged_items = _cfg_collect_staging_templates(staging_dir)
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
            eff_proj_tmpl, _ = DeepInfiller.infill(file_proj_tmpl, arg_tmpl)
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
                    infilled_doc, _ = DeepInfiller.infill({}, eff_proj_tmpl)
                    _cfg_write_json_checked(proj_dest, infilled_doc)
                    written.append(_CFG_MOD_PROJECT_FILENAME)
                else:
                    infilled_doc, added_keys = DeepInfiller.infill(existing_proj, eff_proj_tmpl)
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

    def fingerprint(self) -> str:
        """無參算指紋 -> 持 _guard 集宿主檔與雙組態目錄雜湊二次 SHA-256 -> 回 64 字元 hex str。"""
        with self._guard:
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
                entries.extend(_cfg_collect_dir_fingerprints(area_root, area_tag))

            payload = json.dumps(
                entries,
                separators=(",", ":"),
                ensure_ascii=True,
                allow_nan=False,
            ).encode("utf-8")
            return hashlib.sha256(payload).hexdigest()

    def reload(self) -> None:
        """無參重載快取 -> 持 _guard 清空 _module_cache 迫使後續讀取重驗 stat -> 回傳 None。"""
        with self._guard:
            self._module_cache.clear()


_CFG_CORE_ID: Final[ModuleId] = ModuleId("core")


def _cfg_dedupe_locale_chain(items: Sequence[str]) -> tuple[str, ...]:
    """入 items: Sequence[str] -> strip 濾空保序去重 -> 回 tuple[str, ...]（全空回 ('zh', 'en')）。"""
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        clean = item.strip()
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return tuple(out) if out else ("zh", "en")


def parse_locale_chain_tokens(
    raw_env_locale: Optional[str],
    cfg_store: ConfigStore,
    *,
    dialect: Optional[str] = None,
) -> tuple[str, ...]:
    """入 raw_env_locale, cfg_store, dialect -> 解析環境或 core.locale 補 en 去重 -> 回 tuple[str, ...]。"""
    raw_tokens: Optional[list[str]] = None
    if isinstance(raw_env_locale, str) and raw_env_locale.strip():
        raw_tokens = [seg.strip() for seg in raw_env_locale.split(",") if seg.strip()]
    else:
        try:
            raw_loc = cfg_store.get_module_value(_CFG_CORE_ID, "locale", default=["zh", "en"])
        except YscbError:
            raw_loc = ["zh", "en"]
        if type(raw_loc) is str and raw_loc.strip():
            raw_tokens = [s.strip() for s in raw_loc.split(",") if s.strip()]
        elif isinstance(raw_loc, list) and raw_loc and all(type(x) is str and bool(x.strip()) for x in raw_loc):
            raw_tokens = [str(x).strip() for x in raw_loc]
    base_chain = _cfg_dedupe_locale_chain((*raw_tokens, "en")) if raw_tokens is not None else ("zh", "en")
    if isinstance(dialect, str) and dialect.strip():
        return _cfg_dedupe_locale_chain((dialect.strip(), *base_chain))
    return base_chain
