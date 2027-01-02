"""可組態 `.tmpl` 範本掃描與組態目錄內容指紋雜湊工具。

職責邊界：
- 負責：無符號連結收集模組暫存目錄下 `.tmpl` 範本（`_cfg_collect_staging_templates`）及計算組態單檔與目錄內容指紋（`_cfg_hash_single_config_file`、`_cfg_collect_dir_fingerprints`）。
- 不負責：組態矩陣 2x2 快取、寫入鎖與 Schema 驗證。
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Final, Optional

from core.filesystem.fs import (
    IGNORED_FS_PREFIXES,
    MAX_JSON_FILE_BYTES,
    has_symlink_raw_path,
    hash_nofollow_regular_sha256,
    is_atomic_staging_filename,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    walk_nonsymlink_dir_tree,
)
from core.foundation.errors import ErrorCode, YscbError, safe_exception_summary
from core.foundation.json_strict import strict_parse_json_object
from core.foundation.primitives import HostPath, validate_relative_segment

_CFG_TMPL_SUFFIX: Final[str] = ".tmpl"


def cfg_collect_staging_templates(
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
                        parsed, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
                    ).encode("utf-8")
                    return "json:" + hashlib.sha256(canonical).hexdigest()
                except (UnicodeDecodeError, ValueError):
                    return "raw:" + hashlib.sha256(raw_bytes).hexdigest()
        digest = hash_nofollow_regular_sha256(raw_path)
        return f"raw:{digest}" if digest else None
    except FileNotFoundError:
        return None


def cfg_collect_dir_fingerprints(root_dir: HostPath, area_tag: str) -> list[tuple[str, str]]:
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
