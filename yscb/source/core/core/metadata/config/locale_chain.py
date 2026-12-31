"""職責邊界：依環境變數、core.locale 或宿主 OS 語系展開去重 BCP-47 語系鏈；零 ConfigStore/infill/manifest/FileLock 依賴。
信任等級：原始環境變數與 core.locale 屬外部不可信輸入，經純字串切分與 BCP-47 語法白名單過濾。
並發與 I/O：無鎖、零磁碟 I/O，僅讀取宿主語系環境或呼叫傳入組態檢視之唯讀介面。
"""

from __future__ import annotations

import locale
from types import MappingProxyType
from typing import Final, Mapping, Optional, Protocol, Sequence

import core.foundation as _fnd
from core.foundation import JsonValue, ModuleId, YscbError

_LOC_CORE_ID: Final[ModuleId] = ModuleId("core")

_WIN_CRT_LANG_MAP: Final[Mapping[str, str]] = MappingProxyType(
    {
        "arabic": "ar",
        "chinese": "zh",
        "chinese (simplified)": "zh",
        "chinese (traditional)": "zh",
        "czech": "cs",
        "danish": "da",
        "dutch": "nl",
        "english": "en",
        "finnish": "fi",
        "french": "fr",
        "german": "de",
        "hebrew": "he",
        "hindi": "hi",
        "indonesian": "id",
        "italian": "it",
        "japanese": "ja",
        "korean": "ko",
        "norwegian": "nb",
        "polish": "pl",
        "portuguese": "pt",
        "russian": "ru",
        "spanish": "es",
        "swedish": "sv",
        "thai": "th",
        "turkish": "tr",
        "ukrainian": "uk",
        "vietnamese": "vi",
    }
)

_WIN_CRT_REGION_MAP: Final[Mapping[str, str]] = MappingProxyType(
    {
        "australia": "AU",
        "austria": "AT",
        "belgium": "BE",
        "brazil": "BR",
        "canada": "CA",
        "china": "CN",
        "czech republic": "CZ",
        "czechia": "CZ",
        "denmark": "DK",
        "finland": "FI",
        "france": "FR",
        "germany": "DE",
        "hong kong": "HK",
        "hong kong s.a.r.": "HK",
        "india": "IN",
        "indonesia": "ID",
        "israel": "IL",
        "italy": "IT",
        "japan": "JP",
        "korea": "KR",
        "macao": "MO",
        "macao s.a.r.": "MO",
        "mexico": "MX",
        "netherlands": "NL",
        "norway": "NO",
        "people's republic of china": "CN",
        "poland": "PL",
        "portugal": "PT",
        "prc": "CN",
        "russia": "RU",
        "singapore": "SG",
        "spain": "ES",
        "sweden": "SE",
        "switzerland": "CH",
        "taiwan": "TW",
        "thailand": "TH",
        "turkey": "TR",
        "ukraine": "UA",
        "united kingdom": "GB",
        "united states": "US",
        "vietnam": "VN",
    }
)


class _LocaleConfigViewPort(Protocol):
    """提供唯讀組態查值之結構化協定，相容 ConfigStore 與輕量 core_doc 視圖。"""

    def get_module_value(
        self,
        module_id: ModuleId,
        key: str,
        default: JsonValue = None,
    ) -> JsonValue:
        """入 module_id, key, default -> 回傳組態值或預設值。"""
        ...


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


def _cfg_normalize_windows_crt_locale(base: str) -> str:
    """入剝離編碼後之原始語系字串 -> 正規化 Windows CRT 全名語系（如 English_United States、Chinese (Traditional)_Taiwan）為 BCP-47 標籤 -> 回字串。"""
    quick_parts = [p for p in base.replace("_", "-").split("-") if p]
    if quick_parts and all(p.isalnum() for p in quick_parts) and len(quick_parts[0]) <= 3:
        return base
    lang_raw, _, region_raw = base.partition("_")
    lang_key = lang_raw.strip().lower()
    region_key = region_raw.strip().lower()
    lang_code = _WIN_CRT_LANG_MAP.get(lang_key)
    if lang_code is not None:
        if region_key:
            region_code = _WIN_CRT_REGION_MAP.get(region_key)
            if region_code is not None:
                return f"{lang_code}-{region_code}"
        if lang_key == "chinese (traditional)":
            return "zh-TW"
        if lang_key == "chinese (simplified)":
            return "zh-CN"
        return lang_code
    norm = locale.normalize(base).split("@", 1)[0].split(".", 1)[0].strip()
    if norm and norm.lower() not in ("c", "posix"):
        norm_parts = [p for p in norm.replace("_", "-").split("-") if p]
        if norm_parts and all(p.isalnum() for p in norm_parts) and len(norm_parts[0]) <= 3:
            return norm
    return base


def _cfg_decompose_bcp47_tag(raw_tag: str) -> tuple[str, ...]:
    """入 raw_tag: str -> 剝離編碼與修飾子、正規化 Windows CRT 語系並依 BCP-47 展開父鏈（排除 C/POSIX）-> 回 tuple[str, ...]。"""
    base = raw_tag.strip().split("@", 1)[0].split(".", 1)[0].strip()
    if not base or base.lower() in ("c", "posix"):
        return ()
    base = _cfg_normalize_windows_crt_locale(base)
    raw_parts = [p for p in base.replace("_", "-").split("-") if p]
    if not raw_parts or any(not p.isalnum() for p in raw_parts):
        return ()
    norm_parts: list[str] = []
    for idx, seg in enumerate(raw_parts):
        if idx == 0:
            norm_parts.append(seg.lower())
        elif len(seg) == 2 and seg.isalpha():
            norm_parts.append(seg.upper())
        elif len(seg) == 4 and seg.isalpha():
            norm_parts.append(seg.title())
        else:
            norm_parts.append(seg)
    return tuple("-".join(norm_parts[:end_idx]) for end_idx in range(len(norm_parts), 0, -1))


def _cfg_detect_os_locale_tokens() -> Optional[tuple[str, ...]]:
    """無參偵測宿主 OS 語系（LC_ALL -> LC_MESSAGES -> LANG -> locale.getlocale）-> 回 BCP-47 展開鏈或 None。"""
    raw_os: Optional[str] = _fnd.read_host_locale_env()
    if raw_os is None:
        try:
            loc_code, _enc = locale.getlocale()
        except (ValueError, OSError, locale.Error):
            loc_code = None
        if isinstance(loc_code, str) and loc_code.strip():
            raw_os = loc_code.strip()
    if raw_os is None:
        return None
    decomposed = _cfg_decompose_bcp47_tag(raw_os)
    return decomposed if decomposed else None


def parse_locale_chain_tokens(
    raw_env_locale: Optional[str],
    cfg_store: _LocaleConfigViewPort,
    *,
    dialect: Optional[str] = None,
) -> tuple[str, ...]:
    """入 raw_env_locale, cfg_store, dialect -> 依環境、core.locale 或宿主 OS 語系展開補 en 去重 -> 回 tuple[str, ...]。"""
    raw_tokens: Optional[list[str]] = None
    if isinstance(raw_env_locale, str) and raw_env_locale.strip():
        raw_tokens = [seg.strip() for seg in raw_env_locale.split(",") if seg.strip()]
    else:
        try:
            raw_loc = cfg_store.get_module_value(_LOC_CORE_ID, "locale", default=None)
        except YscbError:
            raw_loc = None
        if type(raw_loc) is str and raw_loc.strip():
            raw_tokens = [s.strip() for s in raw_loc.split(",") if s.strip()]
        elif isinstance(raw_loc, list) and raw_loc and all(type(x) is str and bool(x.strip()) for x in raw_loc):
            raw_tokens = [str(x).strip() for x in raw_loc]
        else:
            os_tokens = _cfg_detect_os_locale_tokens()
            if os_tokens is not None:
                raw_tokens = list(os_tokens)
    base_chain = _cfg_dedupe_locale_chain((*raw_tokens, "en")) if raw_tokens is not None else ("zh", "en")
    if isinstance(dialect, str) and dialect.strip():
        return _cfg_dedupe_locale_chain((dialect.strip(), *base_chain))
    return base_chain
