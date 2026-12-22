"""Core 2.0 SpaceId normalization and opt-in space_weights resolution (zero default spaces)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Optional

from core.surface.sdk import SpaceId, SpaceSpec, TaskContext


@dataclass(frozen=True, slots=True)
class ResolvedSpaceWeight:
    """Validated opt-in space matched against Core 2.0 SpaceClient."""

    space_id: str
    weight: float
    description: str


def normalize_space_key(raw_key: str) -> str:
    """Normalize a space weight key to a valid Core 2.0 SpaceId string.

    Bare names without '/' (e.g. 'docs') are normalized to synthetic union '/docs'
    so SpaceId.parse() and ctx.spaces.diff() accept them cleanly.
    """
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
    raw_weights: Mapping[str, float],
    *,
    single_space: Optional[str] = None,
) -> tuple[ResolvedSpaceWeight, ...]:
    """Intersect positive space_weights with live registered spaces (unregistered silently skipped)."""
    live_specs = ctx.spaces.list_spaces()
    by_full, by_union = _index_live_spaces(live_specs)

    target_norm: Optional[str] = None
    if single_space:
        try:
            target_norm = normalize_space_key(single_space)
        except ValueError:
            return ()

    resolved: dict[str, ResolvedSpaceWeight] = {}
    for raw_key, raw_w in sorted(raw_weights.items()):
        weight = float(raw_w)
        if weight <= 0.0:
            continue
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

        prev = resolved.get(canonical_id)
        if prev is None or weight > prev.weight:
            resolved[canonical_id] = ResolvedSpaceWeight(
                space_id=canonical_id,
                weight=weight,
                description=desc,
            )

    return tuple(sorted(resolved.values(), key=lambda r: (-r.weight, r.space_id)))


def space_weight_for_file(
    file_spaces: Sequence[str],
    effective_weights: Mapping[str, float],
) -> float:
    """Return max positive weight across all registered spaces containing a file."""
    best = 0.0
    for sp in file_spaces:
        w = effective_weights.get(sp, 0.0)
        if w > best:
            best = w
    return best if best > 0.0 else 1.0
