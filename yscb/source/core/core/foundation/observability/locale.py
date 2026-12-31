"""純記憶體多語系與跨模組專有名詞查表引擎。

職責邊界：
- 負責：`MAX_LOCALE_INTERPOLATION_DEPTH`、`LocaleCatalog` 與顯式語系回退鏈正規化。
- 不負責：磁碟語系檔 I/O（歸屬 `metadata.contributes`）。

並發不變量：
- `LocaleCatalog` 建構完成後三層字典以 `MappingProxyType` 全面凍結，執行期查表無鎖且確定性一致。
"""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Final, Mapping, Optional, Sequence

from core.foundation.errors import sanitize_utf8_text
from core.foundation.primitives import ModuleId, require_pure_str, require_typed_tuple

MAX_LOCALE_INTERPOLATION_DEPTH: Final[int] = 5
_LOCALE_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"\{\{|\}\}|\{([a-zA-Z0-9_.:-]+)\}")


def _normalize_explicit_locale_chain(chain: Sequence[str], *, label: str) -> tuple[str, ...]:
    """輸入前提：`chain` 為純 `str` 序列。核心轉換：去除首尾空白、過濾空字串並保留首次出現順序去重。回傳保證與拋錯條件：回傳去重後之 `tuple[str, ...]`；含非純 `str` 元素時拋出 `ValueError`。"""
    raw_tup = require_typed_tuple(chain, str, label)
    seen: set[str] = set()
    ordered: list[str] = []
    for item in raw_tup:
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            ordered.append(cleaned)
    return tuple(ordered)


class LocaleCatalog:
    """純記憶體多語系與跨模組專有名詞查表引擎，支援有界遞迴詞條插值與雙大括號轉義。Post-init Invariants：三層字典結構（模組 -> 語系 -> 鍵值）全面以 `MappingProxyType` 凍結且 `_sorted_modules` 按字典序固定，執行期查表無鎖且確定性一致。"""

    def __init__(
        self,
        dictionaries_by_module: Mapping[ModuleId, Mapping[str, Mapping[str, str]]],
        *,
        default_chain: Sequence[str] = ("zh",),
    ) -> None:
        """輸入前提：`dictionaries_by_module` 為 `ModuleId -> (lang_id -> (key -> template))` 巢狀 `Mapping`，`default_chain` 為預設語系回退序列。核心轉換／檢查：深層驗證所有 `ModuleId` 與非空純字串鍵值，轉為三層唯讀 `MappingProxyType` 並預排序模組清單。回傳保證與拋錯條件：回傳 `None`；任一層級型別或空鍵違規時拋出 `ValueError`。"""
        if not isinstance(dictionaries_by_module, Mapping):
            raise ValueError("LocaleCatalog.dictionaries_by_module must be a Mapping.")
        frozen_mods: dict[ModuleId, Mapping[str, Mapping[str, str]]] = {}
        for mod_id, lang_table in dictionaries_by_module.items():
            if not isinstance(mod_id, ModuleId):
                raise ValueError(f"LocaleCatalog module key must be ModuleId, got {mod_id!r}")
            if not isinstance(lang_table, Mapping):
                raise ValueError(f"LocaleCatalog language table for '{mod_id}' must be a Mapping.")
            frozen_langs: dict[str, Mapping[str, str]] = {}
            for lang_id, kv_map in lang_table.items():
                clean_lang = require_pure_str(lang_id, "LocaleCatalog lang_id", non_empty=True).strip()
                if not isinstance(kv_map, Mapping):
                    raise ValueError(f"LocaleCatalog entries for '{mod_id}:{clean_lang}' must be a Mapping.")
                frozen_kv: dict[str, str] = {}
                for k, v in kv_map.items():
                    clean_k = require_pure_str(k, "LocaleCatalog entry key", non_empty=True).strip()
                    clean_v = require_pure_str(v, "LocaleCatalog entry value")
                    frozen_kv[clean_k] = clean_v
                frozen_langs[clean_lang] = MappingProxyType(frozen_kv)
            frozen_mods[mod_id] = MappingProxyType(frozen_langs)
        self._dicts: Mapping[ModuleId, Mapping[str, Mapping[str, str]]] = MappingProxyType(frozen_mods)
        self._sorted_modules: tuple[ModuleId, ...] = tuple(sorted(frozen_mods.keys(), key=lambda m: m.value))
        self._default_chain: tuple[str, ...] = _normalize_explicit_locale_chain(
            default_chain, label="LocaleCatalog.default_chain"
        )

    def _candidate_modules(self, primary: Optional[ModuleId]) -> tuple[ModuleId, ...]:
        """輸入前提：`primary` 為選填之優先查詢 `ModuleId`。核心轉換：若 `primary` 存在於目錄中則置於首位、其餘模組按字母序排列，否則直接回傳預排序之 `_sorted_modules`。回傳保證與拋錯條件：回傳候選 `tuple[ModuleId, ...]`，不拋出例外。"""
        if primary is None or primary not in self._dicts:
            return self._sorted_modules
        return (primary, *(m for m in self._sorted_modules if m != primary))

    def _lookup_entry(
        self,
        raw_key: str,
        *,
        caller_module: Optional[ModuleId],
        active_chain: tuple[str, ...],
    ) -> Optional[tuple[ModuleId, str, str]]:
        """輸入前提：`raw_key` 為待查詞條鍵（支援 `'mod:key'` 顯式限定或無前綴鍵），`caller_module` 與 `active_chain` 指定優先模組與語系順序。核心轉換：顯式限定鍵僅查指定模組；無前綴鍵先查 `caller_module` 再按字母序查其餘模組，於每個模組內依 `active_chain` 順序回傳首個命中詞條。回傳保證與拋錯條件：命中回傳 `(resolved_mod, clean_key, template)`，未命中回傳 `None`；不拋出例外。"""
        stripped = raw_key.strip()
        if not stripped:
            return None
        if ":" in stripped:
            mod_str, sub_key = stripped.split(":", 1)
            mod_clean, key_clean = mod_str.strip(), sub_key.strip()
            if not mod_clean or not key_clean:
                return None
            try:
                explicit_mod = ModuleId(mod_clean)
            except ValueError:
                return None
            mod_table = self._dicts.get(explicit_mod)
            if mod_table is None:
                return None
            for lang_id in active_chain:
                lang_kv = mod_table.get(lang_id)
                if lang_kv is not None and key_clean in lang_kv:
                    return (explicit_mod, key_clean, lang_kv[key_clean])
            return None

        for cand_mod in self._candidate_modules(caller_module):
            mod_table = self._dicts[cand_mod]
            for lang_id in active_chain:
                lang_kv = mod_table.get(lang_id)
                if lang_kv is not None and stripped in lang_kv:
                    return (cand_mod, stripped, lang_kv[stripped])
        return None

    def _interpolate(
        self,
        template: str,
        *,
        current_mod: Optional[ModuleId],
        active_chain: tuple[str, ...],
        params: Optional[Mapping[str, object]],
        visited: frozenset[tuple[ModuleId, str]],
        depth: int,
    ) -> str:
        """輸入前提：`template` 為模板字串，搭配當前模組、語系鏈、動態參數 `params`、已拜訪集合 `visited` 與遞迴深度 `depth`。核心轉換：以單趟正則 `_LOCALE_TOKEN_RE.sub` 將 `{{`/`}}` 轉義為單括號，對 `{token}` 優先代入非空 `params[token]`（經 `sanitize_utf8_text` 消毒且不再二次展開以防模板注入），否則在深度 `< MAX_LOCALE_INTERPOLATION_DEPTH` 且未形成循環時遞迴展開跨詞條引用。回傳保證與拋錯條件：回傳展開後之合法 UTF-8 純 `str`，不拋出例外。"""
        if "{" not in template and "}" not in template:
            return template

        def _replace_tok(match: re.Match[str]) -> str:
            whole = match.group(0)
            if whole == "{{":
                return "{"
            if whole == "}}":
                return "}"
            token = match.group(1)
            if params is not None and token in params and params[token] is not None:
                return sanitize_utf8_text(str(params[token]))
            if depth >= MAX_LOCALE_INTERPOLATION_DEPTH:
                return whole
            hit = self._lookup_entry(token, caller_module=current_mod, active_chain=active_chain)
            if hit is None:
                return whole
            resolved_mod, resolved_key, sub_tpl = hit
            visit_tag = (resolved_mod, resolved_key)
            if visit_tag in visited:
                return whole
            return self._interpolate(
                sub_tpl,
                current_mod=resolved_mod,
                active_chain=active_chain,
                params=params,
                visited=visited | {visit_tag},
                depth=depth + 1,
            )

        return _LOCALE_TOKEN_RE.sub(_replace_tok, template)

    def translate(
        self,
        key: str,
        *,
        caller_module: Optional[ModuleId] = None,
        chain: Optional[Sequence[str]] = None,
        params: Optional[Mapping[str, object]] = None,
    ) -> str:
        """輸入前提：`key` 為純 `str`，`caller_module` 為選填 `ModuleId`，`chain` 為選填語系序列，`params` 為鍵皆為純 `str` 之選填參數映射。核心轉換：驗證參數型別、決定生效語系鏈，查詢詞條（未命中時以 `key` 本身作為回退模板）並執行受限安全插值。回傳保證與拋錯條件：回傳最終翻譯字串 `str`；參數型別違規時拋出 `ValueError`。"""
        require_pure_str(key, "LocaleCatalog.translate key")
        if caller_module is not None and not isinstance(caller_module, ModuleId):
            raise ValueError(f"LocaleCatalog.translate caller_module must be ModuleId or None, got {caller_module!r}")
        if params is not None:
            if not isinstance(params, Mapping):
                raise ValueError("LocaleCatalog.translate params must be a Mapping or None.")
            for pk in params:
                require_pure_str(pk, "LocaleCatalog.translate param key")
        active_chain = (
            _normalize_explicit_locale_chain(chain, label="LocaleCatalog.translate chain")
            if chain is not None
            else self._default_chain
        )
        hit = self._lookup_entry(key, caller_module=caller_module, active_chain=active_chain)
        if hit is None:
            return self._interpolate(
                key,
                current_mod=caller_module,
                active_chain=active_chain,
                params=params,
                visited=frozenset(),
                depth=0,
            )
        resolved_mod, resolved_key, raw_tpl = hit
        return self._interpolate(
            raw_tpl,
            current_mod=resolved_mod,
            active_chain=active_chain,
            params=params,
            visited=frozenset({(resolved_mod, resolved_key)}),
            depth=0,
        )
