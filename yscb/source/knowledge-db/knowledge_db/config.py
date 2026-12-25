"""L0 configuration and Contributes 2.0 extension point contracts for knowledge-db 2.0."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Final

from core.surface.sdk import (
    ContribField,
    ExtensionPointSpec,
    MergeStrategy,
)


@dataclass(frozen=True, slots=True)
class LexiconContribSpec:
    """Single domain term entry contributed declaratively by a module or project contribute.json."""

    definition: str = ""
    synonyms: Annotated[
        tuple[str, ...],
        ContribField(
            merge=MergeStrategy.EXTEND,
            description="Bidirectional equivalent domain terms",
        ),
    ] = ()
    aliases: Annotated[
        tuple[str, ...],
        ContribField(
            merge=MergeStrategy.EXTEND,
            description="Directional alias terms pointing to this primary term",
        ),
    ] = ()
    related: Annotated[
        tuple[str, ...],
        ContribField(
            merge=MergeStrategy.EXTEND,
            description="Associative neighbor terms",
        ),
    ] = ()


KDB_EXTENSION_POINTS: Final[tuple[ExtensionPointSpec[object], ...]] = (
    ExtensionPointSpec(
        name="spaces",
        payload_type=tuple[str, ...],
        merge_strategy=MergeStrategy.EXTEND,
        description="Explicit opt-in core.space IDs scanned for managed and unmanaged Markdown documents.",
    ),
    ExtensionPointSpec(
        name="lexicon",
        payload_type=Mapping[str, LexiconContribSpec],
        merge_strategy=MergeStrategy.MERGE,
        description="Read-only base domain terminology definitions, synonyms, aliases, and related terms.",
    ),
    ExtensionPointSpec(
        name="doc_types",
        payload_type=tuple[str, ...],
        merge_strategy=MergeStrategy.EXTEND,
        description=(
            "Allowed managed Markdown header doc_type values "
            "(self-contributed defaults: readme, topic, design_notes, changelog, overview)."
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class KnowledgeDBConfig:
    """Strongly-typed runtime configuration contract for config://knowledge-db."""

    max_rendered_issues: int = 25


__all__: Final[tuple[str, ...]] = (
    "KDB_EXTENSION_POINTS",
    "KnowledgeDBConfig",
    "LexiconContribSpec",
)
