"""職責：JSON 深拷貝、遞迴覆疊與缺鍵補齊(DeepInfiller)；不涉讀寫或遮罩。
信任：視輸入未隔離，經 clone_strict_json_object 驗純度與深度。
並發與 I/O：純記憶體無狀態、零鎖、零 I/O，輸出去別名。
"""

from __future__ import annotations

from typing import Mapping

from core.foundation.errors import ErrorCode, YscbError
from core.foundation.primitives import (
    MAX_USER_JSON_DEPTH,
    JsonObject,
    JsonValue,
    MutableJsonObject,
    clone_strict_json_object,
)


def cfg_clone_json_object(payload: object, *, label: str = "config object") -> MutableJsonObject:
    """入 payload, label -> clone_strict_json_object 深拷貝(無I/O) -> 回新 dict 或拋 CONFIG_INVALID。"""
    try:
        return clone_strict_json_object(payload, max_depth=MAX_USER_JSON_DEPTH, label=label)
    except (TypeError, ValueError) as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc


def cfg_clone_json_value(value: JsonValue, *, label: str = "config value") -> JsonValue:
    """入 value, label -> 純量快速回傳或容器嚴格深拷貝去別名(無I/O) -> 回獨立 JsonValue 或拋 CONFIG_INVALID。"""
    if value is None or type(value) in (bool, int):
        return value
    try:
        wrapped = clone_strict_json_object({"value": value}, max_depth=MAX_USER_JSON_DEPTH + 1, label=label)
    except (TypeError, ValueError) as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc
    return wrapped["value"]


def _cfg_merge_cloned_dicts(
    base: MutableJsonObject,
    override: Mapping[str, JsonValue],
) -> MutableJsonObject:
    """入已深拷貝之 base 與 override -> 遞迴合併雙邊 dict、覆寫純量/list(無I/O) -> 回新 dict。"""
    merged: MutableJsonObject = dict(base)
    for key, over_val in override.items():
        cur_val = merged.get(key)
        if key in merged and isinstance(cur_val, dict) and isinstance(over_val, Mapping):
            # Why: 僅雙邊 dict 遞迴合併，list 與純量由覆寫層整筆取代。
            merged[key] = _cfg_merge_cloned_dicts(cur_val, over_val)
        else:
            merged[key] = over_val
    return merged


def cfg_deep_merge_json_objects(base: JsonObject, override: JsonObject) -> MutableJsonObject:
    """入 base, override -> 深拷貝雙輸入後併 dict、覆寫純量/list(無I/O) -> 回新 dict 或拋 CONFIG_INVALID。"""
    clean_base = cfg_clone_json_object(base, label="base config")
    clean_override = cfg_clone_json_object(override, label="override config")
    return _cfg_merge_cloned_dicts(clean_base, clean_override)


def _cfg_infill_missing_into(
    target: MutableJsonObject,
    template: MutableJsonObject,
    prefix: str,
    added_keys: list[str],
) -> None:
    """入已深拷貝之 target 與 template -> 就地遞迴補缺鍵且留原值(無I/O) -> 回 None。"""
    for key, tmpl_val in template.items():
        key_path = f"{prefix}.{key}" if prefix else key
        # Why: 升級補齊僅填缺失鍵，既有使用者值 100% 保留。
        if key not in target:
            target[key] = tmpl_val
            added_keys.append(key_path)
            continue
        existing_val = target[key]
        if isinstance(existing_val, dict) and isinstance(tmpl_val, dict):
            _cfg_infill_missing_into(existing_val, tmpl_val, key_path, added_keys)


class DeepInfiller:
    """無狀態組態預設鍵補齊器，升級時補缺鍵並保留原值；無實例狀態或鎖。"""

    @staticmethod
    def infill(
        existing: JsonObject,
        template: JsonObject,
    ) -> tuple[MutableJsonObject, tuple[str, ...]]:
        """入 existing, template -> 深拷貝後補缺鍵且留原值(無I/O) -> 回 (新dict, 新增鍵tuple) 或拋 CONFIG_INVALID。"""
        out = cfg_clone_json_object(existing, label="DeepInfiller.infill existing")
        clean_tmpl = cfg_clone_json_object(template, label="DeepInfiller.infill template")
        added_keys: list[str] = []
        _cfg_infill_missing_into(out, clean_tmpl, "", added_keys)
        return (out, tuple(added_keys))
