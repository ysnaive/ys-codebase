"""Contributes 2.0 磁碟語系包（`locales`）圍欄載入與基準契約校驗器。

職責邊界：
- 負責：以無符號連結圍欄唯讀載入 `locales` 基準檔（`definition`）與各語系檔，驗證孤兒鍵建議及扣除零參數名詞後之 `{placeholder}` 一致性。
- 不負責：零 I/O 之 JSON Schema Draft 2020-12 擴充點驗證（歸屬 `validator.py`）。

並發與 I/O 不變量：
- 全模組無全域可變狀態且無鎖（Lock-Free）；僅執行無符號連結唯讀磁碟 I/O，絕不寫盤。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import os
import re
from typing import Final, Optional

from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    has_symlink_raw_path,
    is_symlink_or_reparse,
    read_nofollow_regular_bytes,
    resolve_contained_subpath,
)
from core.foundation.errors import YscbError, safe_exception_summary
from core.foundation.json_strict import JsonObject, MutableJsonObject, strict_parse_json_object
from core.foundation.primitives import HostPath, ModuleId, is_valid_relative_segment
from core.metadata.contributes.provenance import ctb_join_pointer
from core.metadata.contributes.validator import (
    ValidationIssue,
    ValidationSeverity,
    ctb_suggest_close_match,
)

_CTB_LOCALE_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"\{\{|\}\}|\{([a-zA-Z0-9_.:-]+)\}")


def _ctb_extract_locale_placeholders(template: str) -> frozenset[str]:
    """接收語系模板字串 template -> 正則掃描跳過 {{ 與 }} 跳脫並無鎖萃取所有合法 {placeholder} 名稱（零 I/O） -> 回傳去重之 frozenset[str]，絕不拋錯。"""
    if "{" not in template:
        return frozenset()
    tokens: set[str] = set()
    for match in _CTB_LOCALE_TOKEN_RE.finditer(template):
        whole = match.group(0)
        if whole in ("{{", "}}"):
            continue
        tok = match.group(1)
        if tok:
            tokens.add(tok)
    return frozenset(tokens)


def _ctb_is_cross_module_noun_ref(token: str) -> bool:
    """接收佔位符 token -> 檢查冒號分隔之非空模組與鍵名，並以 ModuleId 驗證前綴合法性（零鎖零 I/O） -> 合法跨模組名詞參照回傳 True，否則回傳 False 且不拋錯。"""
    if ":" not in token:
        return False
    mod_part, key_part = token.split(":", 1)
    if not mod_part or not key_part.strip():
        return False
    try:
        ModuleId(mod_part)
        return True
    except ValueError:
        return False


def _ctb_load_contained_locale_json(
    module_root: HostPath,
    rel_raw: object,
    json_pointer: str,
    source_label: str,
    issues: list[ValidationIssue],
) -> Optional[MutableJsonObject]:
    """接收根路徑、不可信相對路徑、指標與 issues -> 攔截越界與符號連結，經圍欄與 O_NOFOLLOW 唯讀解析 JSON 物件（無鎖 I/O） -> 成功回傳字典，違規記 ERROR 回傳 None。"""
    if type(rel_raw) is not str or not rel_raw.strip():
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message="Locale file pointer must be a non-empty relative path string.",
            )
        )
        return None
    rel_clean = rel_raw.strip()
    if rel_clean.startswith(("/", "\\")) or ":" in rel_clean or "\x00" in rel_clean:
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Absolute or invalid locale file path rejected: {rel_raw!r}.",
            )
        )
        return None
    raw_segs = [seg for seg in re.split(r"[\\/]+", rel_clean) if seg]
    if not raw_segs or any(not is_valid_relative_segment(seg) for seg in raw_segs):
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Path traversal or unsafe segment rejected in locale path: {rel_raw!r}.",
            )
        )
        return None
    try:
        resolved_hp = resolve_contained_subpath(module_root, *raw_segs)
    except (OSError, ValueError, YscbError) as exc:
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Symlink or path escape rejected for locale file {rel_raw!r}: {safe_exception_summary(exc)}",
            )
        )
        return None

    target_str = str(resolved_hp)
    if is_symlink_or_reparse(target_str):
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Refusing symlinked locale file: {rel_raw!r}.",
            )
        )
        return None
    if not os.path.lexists(target_str):
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Locale file not found: {rel_raw!r}.",
            )
        )
        return None

    try:
        raw_bytes = read_nofollow_regular_bytes(target_str, max_bytes=MAX_JSON_FILE_BYTES)
    except OSError:
        raw_bytes = None
    if raw_bytes is None:
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Refusing non-regular, symlinked, or oversized locale file: {rel_raw!r}.",
            )
        )
        return None
    try:
        return strict_parse_json_object(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=json_pointer,
                message=f"Invalid JSON object in locale file {rel_raw!r}: {safe_exception_summary(exc)}",
            )
        )
        return None


@dataclass(frozen=True, slots=True)
class _CtbDefKeyContract:
    """語系基準檔（definition）單一翻譯鍵契約載體，記錄佔位符集合與是否為顯式物件契約。採 frozen=True 不可變設計且 placeholders 為 frozenset[str]，僅於單次語系檢查內唯讀使用而無鎖需求。"""

    placeholders: frozenset[str]
    explicit_contract: bool


def _ctb_parse_definition_entries(
    def_obj: JsonObject,
    source_label: str,
    issues: list[ValidationIssue],
) -> dict[str, _CtbDefKeyContract]:
    """接收基準 JsonObject、標籤與 issues -> 解析字串簡寫或顯式契約（驗非空 description 與字串陣列 placeholders，零鎖零 I/O） -> 回傳契約字典，違規記 ERROR 不拋錯。"""
    contracts: dict[str, _CtbDefKeyContract] = {}
    for def_key, def_val in def_obj.items():
        if def_key == "$schema" and type(def_val) is str:
            continue
        key_ptr = ctb_join_pointer("/locales/definition", def_key)
        if type(def_val) is str:
            contracts[def_key] = _CtbDefKeyContract(
                placeholders=_ctb_extract_locale_placeholders(def_val),
                explicit_contract=False,
            )
            continue
        if isinstance(def_val, Mapping):
            has_desc = "description" in def_val
            has_phs = "placeholders" in def_val
            if not has_desc and not has_phs:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        source_label=source_label,
                        json_pointer=key_ptr,
                        message=(
                            f"Definition entry '{def_key}' must declare 'description' or 'placeholders'."
                        ),
                    )
                )
                continue
            if has_desc:
                raw_desc = def_val.get("description")
                if type(raw_desc) is not str or not raw_desc.strip():
                    issues.append(
                        ValidationIssue(
                            severity=ValidationSeverity.ERROR,
                            source_label=source_label,
                            json_pointer=ctb_join_pointer(key_ptr, "description"),
                            message=f"Definition entry '{def_key}' requires a non-empty string 'description'.",
                        )
                    )
            raw_phs = def_val.get("placeholders", [])
            if not isinstance(raw_phs, list) or any(type(p) is not str or not p.strip() for p in raw_phs):
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        source_label=source_label,
                        json_pointer=ctb_join_pointer(key_ptr, "placeholders"),
                        message=f"'placeholders' in definition entry '{def_key}' must be a list of non-empty strings.",
                    )
                )
                contracts[def_key] = _CtbDefKeyContract(placeholders=frozenset(), explicit_contract=True)
            else:
                contracts[def_key] = _CtbDefKeyContract(
                    placeholders=frozenset(p.strip() for p in raw_phs if type(p) is str),
                    explicit_contract=True,
                )
            continue
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer=key_ptr,
                message=(
                    f"Definition value for '{def_key}' must be a baseline string or definition object, "
                    f"got {type(def_val).__name__}."
                ),
            )
        )
    return contracts


def validate_locale_bundle(
    donor_module: ModuleId,
    module_root: HostPath,
    locale_pointers: Mapping[str, str],
) -> tuple[ValidationIssue, ...]:
    """接收 ModuleId、HostPath 與語系指標映射 -> 防符號連結唯讀載入基準與各語系檔，驗孤兒鍵建議及扣除零參數名詞之佔位符一致性（無鎖唯讀 I/O） -> 回傳診斷元組，參數型別錯拋 ValueError。"""
    if not isinstance(donor_module, ModuleId):
        raise ValueError(f"validate_locale_bundle donor_module must be ModuleId, got {donor_module!r}")
    if not isinstance(module_root, HostPath):
        raise ValueError(f"validate_locale_bundle module_root must be HostPath, got {module_root!r}")
    if not isinstance(locale_pointers, Mapping):
        raise ValueError("validate_locale_bundle locale_pointers must be a Mapping.")

    source_label = f"module:{donor_module.value}/locales"
    issues: list[ValidationIssue] = []

    root_str = str(module_root)
    if has_symlink_raw_path(root_str) or not os.path.isdir(root_str):
        return (
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer="/locales",
                message=f"Module root directory is missing or traverses a symlink: '{module_root}'.",
            ),
        )

    if "definition" not in locale_pointers:
        issues.append(
            ValidationIssue(
                severity=ValidationSeverity.ERROR,
                source_label=source_label,
                json_pointer="/locales/definition",
                message="Missing required 'definition' baseline locale file pointer.",
            )
        )
        for lang_key, lang_rel in locale_pointers.items():
            if type(lang_key) is str:
                _ctb_load_contained_locale_json(
                    module_root,
                    lang_rel,
                    ctb_join_pointer("/locales", lang_key),
                    source_label,
                    issues,
                )
        return tuple(issues)

    def_obj = _ctb_load_contained_locale_json(
        module_root,
        locale_pointers["definition"],
        "/locales/definition",
        source_label,
        issues,
    )
    if def_obj is None:
        for lang_key, lang_rel in locale_pointers.items():
            if lang_key != "definition" and type(lang_key) is str:
                _ctb_load_contained_locale_json(
                    module_root,
                    lang_rel,
                    ctb_join_pointer("/locales", lang_key),
                    source_label,
                    issues,
                )
        return tuple(issues)

    contracts = _ctb_parse_definition_entries(def_obj, source_label, issues)
    defined_keys = sorted(contracts.keys())
    # Why: 隱式字串基準允許各語系自由決定是否展開同模組零參數名詞或跨模組 {mod:key} 參照，比對佔位符前須先扣除以免誤報不一致。
    zero_arg_nouns = frozenset(k for k, spec in contracts.items() if not spec.placeholders)

    for raw_lang_id, raw_lang_rel in locale_pointers.items():
        if type(raw_lang_id) is not str or not raw_lang_id.strip():
            issues.append(
                ValidationIssue(
                    severity=ValidationSeverity.ERROR,
                    source_label=source_label,
                    json_pointer="/locales",
                    message=f"Locale language identifier must be a non-empty string, got {raw_lang_id!r}.",
                )
            )
            continue
        if raw_lang_id == "definition":
            continue
        lang_ptr = ctb_join_pointer("/locales", raw_lang_id)
        lang_obj = _ctb_load_contained_locale_json(
            module_root, raw_lang_rel, lang_ptr, source_label, issues
        )
        if lang_obj is None:
            continue

        for t_key, t_val in lang_obj.items():
            if t_key == "$schema" and type(t_val) is str:
                continue
            entry_ptr = ctb_join_pointer(lang_ptr, t_key)
            if t_key not in contracts:
                hint = ctb_suggest_close_match(t_key, defined_keys)
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        source_label=source_label,
                        json_pointer=entry_ptr,
                        message=f"Orphan locale key '{t_key}' in '{raw_lang_id}' is not defined in 'definition'.",
                        suggestion=hint,
                    )
                )
                continue
            if type(t_val) is not str:
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        source_label=source_label,
                        json_pointer=entry_ptr,
                        message=f"Locale entry '{t_key}' in '{raw_lang_id}' must be a string, got {type(t_val).__name__}.",
                    )
                )
                continue

            contract = contracts[t_key]
            actual_raw = _ctb_extract_locale_placeholders(t_val)
            expected_eff = (
                contract.placeholders
                if contract.explicit_contract
                else frozenset(
                    p
                    for p in contract.placeholders
                    if p not in zero_arg_nouns and not _ctb_is_cross_module_noun_ref(p)
                )
            )
            actual_eff = frozenset(
                p
                for p in actual_raw
                if p in expected_eff or (p not in zero_arg_nouns and not _ctb_is_cross_module_noun_ref(p))
            )
            missing = sorted(expected_eff - actual_eff)
            extra = sorted(actual_eff - expected_eff)
            if missing or extra:
                details: list[str] = []
                if missing:
                    details.append(f"missing {missing}")
                if extra:
                    details.append(f"undeclared {extra}")
                issues.append(
                    ValidationIssue(
                        severity=ValidationSeverity.ERROR,
                        source_label=source_label,
                        json_pointer=entry_ptr,
                        message=(
                            f"Placeholder mismatch for '{t_key}' in '{raw_lang_id}': {'; '.join(details)}."
                        ),
                    )
                )

    return tuple(issues)
