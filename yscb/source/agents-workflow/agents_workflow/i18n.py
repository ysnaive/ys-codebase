"""BCP-47 locale fallback resolution, interaction language directives, and template URI probing."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final, Optional

from core.surface.sdk import SemanticUri, TaskContext
from core.surface.sdk.advanced import JsonValue
from yscb.agents_workflow.sdk import AwConfig

_DIRECTIVE_EXACT_MAP: Final[dict[str, str]] = {
    "zh-TW": "Traditional Chinese (繁體中文; do not mix Simplified Chinese)",
    "zh-Hant": "Traditional Chinese (繁體中文; do not mix Simplified Chinese)",
    "zh-Hant-TW": "Traditional Chinese (繁體中文; do not mix Simplified Chinese)",
    "zh-HK": "Traditional Chinese (繁體中文; do not mix Simplified Chinese)",
    "zh-Hant-HK": "Traditional Chinese (繁體中文; do not mix Simplified Chinese)",
    "zh-MO": "Traditional Chinese (繁體中文; do not mix Simplified Chinese)",
    "zh-Hant-MO": "Traditional Chinese (繁體中文; do not mix Simplified Chinese)",
    "zh-CN": "Simplified Chinese (简体中文)",
    "zh-Hans": "Simplified Chinese (简体中文)",
    "zh-Hans-CN": "Simplified Chinese (简体中文)",
    "zh-SG": "Simplified Chinese (简体中文)",
    "zh-Hans-SG": "Simplified Chinese (简体中文)",
    "zh": "Chinese (中文)",
    "en": "English",
    "ja": "Japanese (日本語)",
    "ko": "Korean (한국어)",
    "fr": "French (Français)",
    "de": "German (Deutsch)",
    "es": "Spanish (Español)",
    "pt-BR": "Brazilian Portuguese (Português do Brasil)",
    "pt": "Portuguese (Português)",
}


def decompose_bcp47_tag(raw_tag: str) -> tuple[str, ...]:
    """Normalize a BCP-47 locale tag and expand progressive parent subtags (excluding C/POSIX)."""
    base = raw_tag.strip().split("@", 1)[0].split(".", 1)[0].strip()
    if not base or base.lower() in ("c", "posix"):
        return ()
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


def expand_bcp47_chain(tags: Sequence[str]) -> tuple[str, ...]:
    """Expand BCP-47 fallback prefixes for a sequence of tags, deduped and always ending with 'en'."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in tags:
        for seg in raw.split(","):
            for expanded in decompose_bcp47_tag(seg):
                if expanded not in seen:
                    seen.add(expanded)
                    out.append(expanded)
    if "en" not in seen:
        out.append("en")
    return tuple(out)


def extract_core_locale_tags(core_eff: Mapping[str, JsonValue]) -> tuple[str, ...]:
    """Extract raw locale tag strings from core's effective configuration."""
    raw_loc = core_eff.get("locale")
    if type(raw_loc) is str and raw_loc.strip():
        return tuple(seg.strip() for seg in raw_loc.split(",") if seg.strip())
    if isinstance(raw_loc, (list, tuple)):
        return tuple(str(x).strip() for x in raw_loc if type(x) is str and x.strip())
    return ()


def resolve_effective_locale_chain(
    ctx: TaskContext,
    aw_cfg: AwConfig,
    *,
    core_eff: Optional[Mapping[str, JsonValue]] = None,
) -> tuple[str, ...]:
    """Resolve effective BCP-47 fallback chain from aw_cfg.language or live core.locale when 'auto'."""
    raw_lang = (aw_cfg.language or "").strip()
    if raw_lang and raw_lang.lower() != "auto":
        return expand_bcp47_chain((raw_lang,))
    eff_map = core_eff
    if eff_map is None:
        from .builtins_macros import inspect_module_config_live

        eff_map, _sc = inspect_module_config_live(ctx, "core")
    core_tags = extract_core_locale_tags(eff_map)
    return expand_bcp47_chain(core_tags)


def format_language_directive(primary_tag: str) -> str:
    """Format an unambiguous English agent interaction language directive for a BCP-47 tag."""
    decomposed = decompose_bcp47_tag(primary_tag)
    if not decomposed:
        return "English"
    for cand in decomposed:
        hit = _DIRECTIVE_EXACT_MAP.get(cand)
        if hit is not None:
            return hit
    return f"the language matching BCP-47 locale '{decomposed[0]}'"


def _is_locale_dir_segment(seg: str, *, under_templates_dir: bool) -> bool:
    if seg == "{lang}":
        return True
    if not seg or "_" in seg:
        return False
    parts = seg.split("-")
    primary = parts[0]
    if not primary.isalpha() or not primary.islower():
        return False
    if len(primary) != 2 and not (len(primary) == 3 and under_templates_dir):
        return False
    for sub in parts[1:]:
        if not sub or not sub.isalnum():
            return False
        if (
            (len(sub) == 2 and sub.isalpha())
            or (len(sub) == 3 and sub.isdigit())
            or (len(sub) == 4 and sub.isalpha())
            or (5 <= len(sub) <= 8)
        ):
            continue
        return False
    return True


def template_candidate_uris(
    declared_source: SemanticUri,
    locale_chain: Sequence[str],
) -> tuple[SemanticUri, ...]:
    """Build prioritized template probe URIs across BCP-47 chain, 'en' fallback, and flat path."""
    parts = [p for p in declared_source.rel_path.split("/") if p]
    if not parts:
        return (declared_source,)
    filename = parts[-1]
    is_lang_sub = len(parts) >= 2 and _is_locale_dir_segment(
        parts[-2],
        under_templates_dir=(len(parts) >= 3 and parts[-3] == "templates"),
    )
    base_parts = parts[:-2] if is_lang_sub else parts[:-1]
    base_uri = SemanticUri(declared_source.scheme, "/".join(base_parts))

    chain = expand_bcp47_chain(locale_chain)
    cands: list[SemanticUri] = []
    seen: set[str] = set()

    def _add(uri: SemanticUri) -> None:
        key = str(uri)
        if key not in seen:
            seen.add(key)
            cands.append(uri)

    for tag in chain:
        _add(base_uri.join(tag, filename))
    _add(base_uri.join("en", filename))
    if not (len(parts) >= 2 and parts[-2] == "{lang}"):
        _add(declared_source)
    _add(base_uri.join(filename))
    return tuple(cands)
