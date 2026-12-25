"""Core 2.0 SpaceId normalization and opt-in doc space resolution (zero default spaces)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Optional

from core.surface.sdk import SpaceId, SpaceSpec, TaskContext


@dataclass(frozen=True, slots=True)
class ResolvedDocSpace:
    """Validated opt-in doc space matched against Core 2.0 SpaceClient."""

    space_id: str
    description: str


def normalize_space_key(raw_key: str) -> str:
    """Normalize a space key to a valid Core 2.0 SpaceId string ('docs' -> '/docs')."""
    cleaned = raw_key.strip()
    if not cleaned:
        return ""
    if "/" not in cleaned:
        cleaned = f"/{cleaned}"
    return str(SpaceId.parse(cleaned))


def _index_live_spaces(live_specs: Sequence[SpaceSpec]) -> tuple[dict[str, SpaceSpec], dict[str, list[SpaceSpec]]]:
    by_full: dict[str, SpaceSpec] = {}
    by_name: dict[str, list[SpaceSpec]] = {}
    for spec in live_specs:
        full_key = str(spec.space_id)
        by_full[full_key] = spec
        union_key = f"/{spec.space_id.name}"
        by_name.setdefault(union_key, []).append(spec)
    return (by_full, by_name)


def resolve_effective_spaces(
    ctx: TaskContext,
    raw_spaces: Sequence[str],
    *,
    single_space: Optional[str] = None,
) -> tuple[ResolvedDocSpace, ...]:
    """Intersect contributed doc spaces with live registered spaces (unregistered silently skipped)."""
    live_specs = ctx.spaces.list_spaces()
    by_full, by_union = _index_live_spaces(live_specs)

    target_norm: Optional[str] = None
    if single_space:
        try:
            target_norm = normalize_space_key(single_space)
        except ValueError:
            return ()

    resolved: dict[str, ResolvedDocSpace] = {}
    for raw_key in raw_spaces:
        try:
            norm_key = normalize_space_key(raw_key)
        except ValueError:
            continue
        if not norm_key:
            continue

        matched_spec: Optional[SpaceSpec] = by_full.get(norm_key)
        canonical_id = norm_key
        desc = ""
        if matched_spec is not None:
            canonical_id = str(matched_spec.space_id)
            desc = matched_spec.description
        elif norm_key in by_union:
            canonical_id = norm_key
            descs = [sp.description for sp in by_union[norm_key] if sp.description]
            desc = descs[0] if descs else ""
        else:
            continue

        if target_norm is not None:
            cand_union = f"/{SpaceId.parse(canonical_id).name}"
            if canonical_id != target_norm and cand_union != target_norm:
                continue

        if canonical_id not in resolved:
            resolved[canonical_id] = ResolvedDocSpace(space_id=canonical_id, description=desc)

    return tuple(sorted(resolved.values(), key=lambda r: r.space_id))
