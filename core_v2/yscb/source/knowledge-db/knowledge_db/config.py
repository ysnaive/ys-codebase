"""L0 configuration and Contributes 2.0 extension point contracts for knowledge-db 2.0."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import os
from typing import Annotated, Final, Literal

from core.surface.sdk import (
    ContribField,
    ExtensionPointSpec,
    MergeStrategy,
)

DEFAULT_EMBEDDING_MODEL: Final[str] = "BAAI/bge-small-zh-v1.5"


@dataclass(frozen=True, slots=True)
class LexiconContribSpec:
    """Single domain term entry contributed declaratively by a module or project contribute.json."""

    definition: str = ""
    synonyms: Annotated[
        tuple[str, ...],
        ContribField(
            merge=MergeStrategy.EXTEND,
            description="Bidirectional equivalent terms (query weight 0.6)",
        ),
    ] = ()
    aliases: Annotated[
        tuple[str, ...],
        ContribField(
            merge=MergeStrategy.EXTEND,
            description="Directional alias expansions when this term is queried (weight 0.6)",
        ),
    ] = ()
    related: Annotated[
        tuple[str, ...],
        ContribField(
            merge=MergeStrategy.EXTEND,
            description="Associative neighbor terms (query weight 0.25)",
        ),
    ] = ()


KDB_EXTENSION_POINTS: Final[tuple[ExtensionPointSpec[object], ...]] = (
    ExtensionPointSpec(
        name="space_weights",
        payload_type=Mapping[str, float],
        merge_strategy=MergeStrategy.MERGE,
        description="Explicit opt-in core.space IDs mapped to positive retrieval score multipliers (> 0.0).",
    ),
    ExtensionPointSpec(
        name="lexicon",
        payload_type=Mapping[str, LexiconContribSpec],
        merge_strategy=MergeStrategy.MERGE,
        description=(
            "Read-only base domain terminology definitions, bidirectional synonyms (0.6), "
            "directional aliases (0.6), and related terms (0.25)."
        ),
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

    enable_vector_search: bool = True
    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    jit_vector_timeout_ms: int = 3000
    vector_batch_size: int = 32
    max_threads: int | Literal["auto"] = "auto"

    def resolve_thread_budget(self) -> int:
        """Resolve effective ONNX thread budget ('auto' or <= 0 -> max(1, min(4, cpu_count // 2)))."""
        cpu_total = os.cpu_count() or 1
        auto_budget = max(1, min(4, cpu_total // 2))
        if isinstance(self.max_threads, str) or self.max_threads <= 0:
            return auto_budget
        return max(1, min(self.max_threads, cpu_total))


__all__: Final[tuple[str, ...]] = (
    "DEFAULT_EMBEDDING_MODEL",
    "KDB_EXTENSION_POINTS",
    "KnowledgeDBConfig",
    "LexiconContribSpec",
)
