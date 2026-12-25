"""Five-step idempotent skill_prefix / skill_postfix normalizer and collision guard."""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Final, Literal

_KEBAB_AFFIX_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_KEBAB_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def normalize_affix_token(raw: str, *, kind: Literal["prefix", "postfix"]) -> str:
    """Validate kebab-case affix and normalize to single trailing/leading hyphen (or empty string)."""
    if type(raw) is not str:
        raise ValueError(f"skill_{kind} must be a string.")
    stripped = raw.strip()
    if not stripped:
        return ""
    core = stripped.rstrip("-") if kind == "prefix" else stripped.lstrip("-")
    if not core or _KEBAB_AFFIX_RE.fullmatch(core) is None:
        raise ValueError(
            f"Invalid skill_{kind} {raw!r}: must be lowercase kebab-case ([a-z0-9-])."
        )
    return f"{core}-" if kind == "prefix" else f"-{core}"


def apply_skill_affix(skill_id: str, *, apply_affix: bool, norm_prefix: str, norm_postfix: str) -> str:
    """Compute idempotent effective skill name without duplicating existing prefix/postfix tokens."""
    if _KEBAB_ID_RE.fullmatch(skill_id) is None:
        raise ValueError(f"Invalid skill_id {skill_id!r}: must be lowercase kebab-case.")
    if not apply_affix:
        return skill_id
    eff = skill_id
    if norm_prefix and not eff.startswith(norm_prefix):
        eff = f"{norm_prefix}{eff}"
    if norm_postfix and not eff.endswith(norm_postfix):
        eff = f"{eff}{norm_postfix}"
    return eff


def resolve_effective_skill_names(
    skill_flags: Mapping[str, bool],
    prefix: str = "",
    postfix: str = "",
) -> dict[str, str]:
    """Run 5-step affix normalization across active skills and reject any 2-to-1 effective-name collision."""
    norm_prefix = normalize_affix_token(prefix, kind="prefix")
    norm_postfix = normalize_affix_token(postfix, kind="postfix")
    resolved: dict[str, str] = {}
    reverse: dict[str, str] = {}
    for skill_id in sorted(skill_flags.keys()):
        eff_name = apply_skill_affix(
            skill_id,
            apply_affix=bool(skill_flags[skill_id]),
            norm_prefix=norm_prefix,
            norm_postfix=norm_postfix,
        )
        prior = reverse.get(eff_name)
        if prior is not None and prior != skill_id:
            raise ValueError(
                f"Skill affix collision: '{prior}' and '{skill_id}' both resolve to effective name '{eff_name}'."
            )
        reverse[eff_name] = skill_id
        resolved[skill_id] = eff_name
    return resolved
