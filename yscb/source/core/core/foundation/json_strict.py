"""嚴格 int64、UTF-8、有限浮點與巢狀深度上限之 JSON 型別別名、驗證、解析與深拷貝原語。

職責邊界：
- 負責：`JsonPrimitive` / `JsonValue` / `JsonObject` / `MutableJsonObject` 型別別名、深度常數、重複鍵攔截與無別名深拷貝解析。
- 不負責：dataclass 雙向編解碼與 JSON Schema 匯出（歸屬 `codec.py`）。
"""

from __future__ import annotations

from enum import Enum
import json
import math
import sys
from typing import (
    Final,
    ForwardRef,
    Mapping,
    Sequence,
    TYPE_CHECKING,
    TypeAlias,
    get_args,
)

from core.foundation.primitives import (
    INT64_MAX,
    INT64_MIN,
    require_pure_int,
    require_pure_str,
)

if sys.version_info >= (3, 12):
    from typing import TypeAliasType

# Python 3.12+ 使用 PEP 695 TypeAliasType 作為不可展開葉節點，避免 Python 3.14 PEP 649 get_type_hints 在消費端模組作用域求值內嵌 ForwardRef("JsonValue")
if TYPE_CHECKING:
    JsonPrimitive: TypeAlias = None | bool | int | float | str
    JsonValue: TypeAlias = JsonPrimitive | Sequence["JsonValue"] | Mapping[str, "JsonValue"]
    JsonObject: TypeAlias = Mapping[str, JsonValue]
    MutableJsonObject: TypeAlias = dict[str, JsonValue]
else:
    JsonPrimitive: TypeAlias = None | bool | int | float | str
    if sys.version_info >= (3, 12):
        JsonValue = TypeAliasType(
            "JsonValue",
            JsonPrimitive | Sequence["JsonValue"] | Mapping[str, "JsonValue"],
        )
    else:
        JsonValue: TypeAlias = JsonPrimitive | Sequence["JsonValue"] | Mapping[str, "JsonValue"]
        for _json_branch in get_args(JsonValue):
            for _json_arg in get_args(_json_branch):
                if isinstance(_json_arg, ForwardRef):
                    object.__setattr__(_json_arg, "__forward_module__", __name__)
    JsonObject: TypeAlias = Mapping[str, JsonValue]
    MutableJsonObject: TypeAlias = dict[str, JsonValue]

MAX_USER_JSON_DEPTH: Final[int] = 128
MAX_ENVELOPE_JSON_DEPTH: Final[int] = MAX_USER_JSON_DEPTH + 6
MAX_PARSE_JSON_DEPTH: Final[int] = MAX_ENVELOPE_JSON_DEPTH + 2


def _parse_bounded_json_int(token: str) -> int:
    """輸入前提：`token` 為 `json.loads` 傳入之整數字元序列。核心轉換／檢查：先以 20 位數上限防禦超大整數轉換 DoS，再轉為 `int` 並驗證落於 `[INT64_MIN, INT64_MAX]`。回傳保證與拋錯條件：回傳有號 64 位元 `int`；溢位時拋出 `ValueError`。"""
    digits = token[1:] if token[:1] in ("+", "-") else token
    if len(digits) > 20:
        raise ValueError("JSON integer out of int64 range.")
    val = int(token)
    if not (INT64_MIN <= val <= INT64_MAX):
        raise ValueError("JSON integer out of int64 range.")
    return val


def _check_strict_json_scalar(val: object, *, label: str) -> JsonPrimitive:
    """輸入前提：`val` 為待驗純量物件，`label` 為錯誤前綴。核心轉換／檢查：明確拒絕未編碼 `Enum` 與 `int`/`float`/`str` 自訂子類別，驗證 `None`、純 `bool`、int64 純 `int`、有限純 `float` 與合法 UTF-8 純 `str`。回傳保證與拋錯條件：回傳合法 `JsonPrimitive`；子類別或數值越界拋出 `ValueError`，不支援型別拋出 `TypeError`。"""
    t = type(val)
    if t is str:
        if not val.isascii():
            val.encode("utf-8")
        return val
    if t is int:
        if val < INT64_MIN or val > INT64_MAX:
            raise ValueError(f"{label} integer out of int64 range: {val!r}")
        return val
    if val is None or t is bool:
        return val
    if t is float:
        if not math.isfinite(val):
            raise ValueError(f"{label} float must be finite: {val!r}")
        return val
    if isinstance(val, Enum):
        raise ValueError(f"{label} forbids unencoded Enum {t.__name__}")
    if isinstance(val, (int, float, str)):
        raise ValueError(f"{label} forbids custom scalar subclass {t.__name__}")
    raise TypeError(f"{label} contains unsupported JSON type {t.__name__}")


def validate_json_primitive(val: object, label: str = "payload") -> JsonPrimitive:
    """輸入前提：`val` 為待驗 JSON 純量物件。核心轉換：呼叫 `_check_strict_json_scalar` 並將 `TypeError` 統一轉譯為 `ValueError`。回傳保證與拋錯條件：回傳合法 `JsonPrimitive`；任何非合法純量皆拋出 `ValueError`。"""
    try:
        return _check_strict_json_scalar(val, label=label)
    except TypeError as exc:
        raise ValueError(f"{label} contains unsupported JSON type {type(val).__name__}") from exc


def _validate_wire_json_node(cur: object, depth: int, max_depth: int, label: str) -> None:
    """無配置驗證線路 JSON 節點：優先精確內建型別快分派，避開熱路徑 ABC isinstance 與空字典配置。"""
    if depth > max_depth:
        raise ValueError(f"{label} exceeded maximum JSON nesting depth ({max_depth}).")
    t = type(cur)
    if t is str:
        if not cur.isascii():
            cur.encode("utf-8")
        return
    if t is int:
        if cur < INT64_MIN or cur > INT64_MAX:
            raise ValueError(f"{label} integer out of int64 range: {cur!r}")
        return
    if cur is None or t is bool:
        return
    if t is float:
        if not math.isfinite(cur):
            raise ValueError(f"{label} float must be finite: {cur!r}")
        return
    if t is dict:
        next_d = depth + 1
        for k, v in cur.items():
            if type(k) is not str:
                raise TypeError(f"{label} mapping key must be exact str, got {type(k).__name__}")
            if not k.isascii():
                k.encode("utf-8")
            _validate_wire_json_node(v, next_d, max_depth, label)
        return
    if t is list or t is tuple:
        next_d = depth + 1
        for item in cur:
            _validate_wire_json_node(item, next_d, max_depth, label)
        return
    if isinstance(cur, Mapping):
        next_d = depth + 1
        for k, v in cur.items():
            if type(k) is not str:
                raise TypeError(f"{label} mapping key must be exact str, got {type(k).__name__}")
            if not k.isascii():
                k.encode("utf-8")
            _validate_wire_json_node(v, next_d, max_depth, label)
        return
    if isinstance(cur, (list, tuple)):
        next_d = depth + 1
        for item in cur:
            _validate_wire_json_node(item, next_d, max_depth, label)
        return
    _check_strict_json_scalar(cur, label=label)


def _walk_strict_json(
    cur: object,
    depth: int,
    max_depth: int,
    label: str,
    *,
    clone: bool,
) -> JsonValue:
    """輸入前提：`cur` 為待走訪 JSON 結構，`depth`/`max_depth` 控制巢狀深度，`clone` 指定是否同步建構深拷貝。核心轉換／檢查：遞迴驗證深度上限、`Mapping` 鍵必為合法 UTF-8 純 `str`、序列僅限 `list`/`tuple` 且葉節點符合 `_check_strict_json_scalar`；`clone=True` 時回傳全新 `dict`/`list` 樹。回傳保證與拋錯條件：回傳深拷貝樹或 `None`；超深、非法型別或數值越界拋出 `ValueError` / `TypeError`。"""
    if not clone:
        _validate_wire_json_node(cur, depth, max_depth, label)
        return None
    if depth > max_depth:
        raise ValueError(f"{label} exceeded maximum JSON nesting depth ({max_depth}).")
    t = type(cur)
    if t is str:
        if not cur.isascii():
            cur.encode("utf-8")
        return cur
    if t is int:
        if cur < INT64_MIN or cur > INT64_MAX:
            raise ValueError(f"{label} integer out of int64 range: {cur!r}")
        return cur
    if cur is None or t is bool:
        return cur
    if t is float:
        if not math.isfinite(cur):
            raise ValueError(f"{label} float must be finite: {cur!r}")
        return cur
    if t is dict or isinstance(cur, Mapping):
        next_d = depth + 1
        out_map: MutableJsonObject = {}
        for k, v in cur.items():
            if type(k) is not str:
                raise TypeError(f"{label} mapping key must be exact str, got {type(k).__name__}")
            if not k.isascii():
                k.encode("utf-8")
            out_map[k] = _walk_strict_json(v, next_d, max_depth, label, clone=True)
        return out_map
    if t is list or t is tuple or isinstance(cur, (list, tuple)):
        next_d = depth + 1
        return [_walk_strict_json(item, next_d, max_depth, label, clone=True) for item in cur]
    return _check_strict_json_scalar(cur, label=label)


def _parse_strict_json_float(token: str) -> float:
    """json.loads parse_float 回呼：拒絕溢位為非有限值之浮點數。"""
    val = float(token)
    if not math.isfinite(val):
        raise ValueError(f"Overflowing non-finite JSON float rejected: {token}")
    return val


def reject_nonfinite_json_constant(token: str) -> None:
    """json.loads parse_constant 回呼：拒絕 NaN / Infinity / -Infinity。"""
    raise ValueError(f"Non-finite JSON constant rejected: {token}")


def _validate_parsed_json_depth_only(cur: object, depth: int, max_depth: int, label: str) -> None:
    """僅檢查已由 json.loads 完成純量驗證且無 \\u 轉義之樹巢狀深度。"""
    if depth > max_depth:
        raise ValueError(f"{label} exceeded maximum JSON nesting depth ({max_depth}).")
    t = type(cur)
    if t is dict:
        next_d = depth + 1
        for v in cur.values():
            vt = type(v)
            if vt is dict or vt is list:
                _validate_parsed_json_depth_only(v, next_d, max_depth, label)
            elif next_d > max_depth:
                raise ValueError(f"{label} exceeded maximum JSON nesting depth ({max_depth}).")
    elif t is list:
        next_d = depth + 1
        for item in cur:
            it = type(item)
            if it is dict or it is list:
                _validate_parsed_json_depth_only(item, next_d, max_depth, label)
            elif next_d > max_depth:
                raise ValueError(f"{label} exceeded maximum JSON nesting depth ({max_depth}).")


def validate_wire_json_object(
    payload: object,
    *,
    max_depth: int = MAX_ENVELOPE_JSON_DEPTH,
    label: str = "payload",
) -> None:
    """輸入前提：`payload` 預期為頂層 JSON 物件 `Mapping`，`max_depth` 預設為 `MAX_ENVELOPE_JSON_DEPTH`。核心轉換／檢查：不配置複本（`clone=False`）直接走訪驗證整棵樹符合嚴格線路 JSON 規範，並將 `RecursionError` 轉為 `ValueError`。回傳保證與拋錯條件：通過回傳 `None`；頂層或鍵型別錯誤拋出 `TypeError`，深度／數值／UTF-8 違規拋出 `ValueError`。"""
    if not isinstance(payload, Mapping):
        raise TypeError(f"{label} must be a JSON object Mapping, got {type(payload).__name__}")
    try:
        _walk_strict_json(payload, 0, max_depth, label, clone=False)
    except RecursionError as exc:
        raise ValueError(f"{label} exceeded maximum JSON recursion depth.") from exc


def clone_strict_json_object(
    payload: object,
    *,
    max_depth: int = MAX_USER_JSON_DEPTH,
    label: str = "payload",
) -> MutableJsonObject:
    """輸入前提：`payload` 預期為 JSON 物件 `Mapping`，`max_depth` 預設為 `MAX_USER_JSON_DEPTH`。核心轉換／檢查：以 `clone=True` 執行完整嚴格 JSON 驗證並產生無容器別名共享（將 `tuple` 正規化為 `list`）之全新可變字典。回傳保證與拋錯條件：回傳全新 `MutableJsonObject`；任何型別、深度或數值違規統一拋出 `ValueError`。"""
    if not isinstance(payload, Mapping):
        raise ValueError(f"{label} must be a JSON object Mapping, got {payload!r}")
    try:
        cloned = _walk_strict_json(payload, 0, max_depth, label, clone=True)
    except (TypeError, RecursionError) as exc:
        raise ValueError(f"{label} validation failed: {exc}") from exc
    if not isinstance(cloned, dict):
        raise ValueError(f"{label} must clone to dict.")
    return cloned


def _reject_duplicate_json_keys(pairs: list[tuple[str, JsonValue]]) -> MutableJsonObject:
    """輸入前提：`pairs` 為 `json.loads` `object_pairs_hook` 傳入之 `(key, value)` 序列。核心轉換／檢查：逐對寫入新字典，一旦發現同名鍵重複出現立即拒絕，防止權限或組態欄位遭重複鍵覆寫攻擊。回傳保證與拋錯條件：回傳無重複鍵之 `MutableJsonObject`；遇重複鍵拋出 `ValueError`。"""
    out: MutableJsonObject = {}
    for key, val in pairs:
        if key in out:
            raise ValueError(f"Duplicate JSON object key rejected: {key!r}")
        out[key] = val
    return out


def strict_parse_json_value(
    raw_text: str,
    *,
    max_depth: int = MAX_PARSE_JSON_DEPTH,
) -> JsonValue:
    """輸入前提：`raw_text` 為原始 JSON 文字純 `str`，`max_depth` 為正整數深度上限。核心轉換／檢查：驗證 `raw_text` 為合法 UTF-8 純字串後呼叫 `json.loads`（掛載重複鍵攔截、int64 範圍限制、有限浮點與 `NaN`/`Infinity` 常數拒絕），並驗證巢狀深度與孤立 surrogate。回傳保證與拋錯條件：回傳任意合法 `JsonValue`；語法、型別、深度或編碼違規一律拋出 `ValueError`。"""
    require_pure_str(raw_text, "raw_text")
    require_pure_int(max_depth, "strict_parse_json_value.max_depth", min_val=1)
    try:
        decoded: JsonValue = json.loads(
            raw_text,
            object_pairs_hook=_reject_duplicate_json_keys,
            parse_constant=reject_nonfinite_json_constant,
            parse_float=_parse_strict_json_float,
            parse_int=_parse_bounded_json_int,
        )
    except RecursionError as exc:
        raise ValueError("JSON nesting depth limit exceeded.") from exc
    if "\\u" not in raw_text:
        try:
            _validate_parsed_json_depth_only(decoded, 0, max_depth, "JSON")
        except RecursionError as exc:
            raise ValueError("JSON exceeded maximum JSON recursion depth.") from exc
    else:
        try:
            validate_wire_json_object({"v": decoded}, max_depth=max_depth + 1, label="JSON")
        except TypeError as exc:
            raise ValueError(str(exc)) from exc
    return decoded


def strict_parse_json_object(raw_text: str) -> MutableJsonObject:
    """輸入前提：`raw_text` 為原始 JSON 文字純 `str`。核心轉換／檢查：委派 `strict_parse_json_value` 解析並確認頂層為 `dict`。回傳保證與拋錯條件：回傳全新 `MutableJsonObject`；非頂層物件、語法、深度或編碼違規一律拋出 `ValueError`。"""
    decoded = strict_parse_json_value(raw_text, max_depth=MAX_PARSE_JSON_DEPTH)
    if not isinstance(decoded, dict):
        raise ValueError("Expected top-level JSON object.")
    return decoded
