"""L0 configuration and Contributes 2.0 extension point contracts for knowledge-db 2.0."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Annotated, Final, Optional

from core.surface.sdk import (
    ContribField,
    ExtensionPointSpec,
    MergeStrategy,
    SemanticUri,
)
from core.surface.sdk.advanced import TaskId


@dataclass(frozen=True, slots=True)
class KdbPathsConfig:
    """Workspace documentation path mapping configuration (bound to kdb.docs://)."""

    docs: SemanticUri = SemanticUri.parse("project://docs")


@dataclass(frozen=True, slots=True)
class DocCheckerSpec:
    """Declarative downstream @task document validator registered via contributes.knowledge-db.checkers."""

    task: Optional[TaskId] = None
    enabled: bool = True
    description: str = ""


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
            "Registered domain doc_type taxonomy (open-tag model: knowledge-db ships [] by default; "
            "unregistered non-empty doc_type values are accepted as tags)."
        ),
    ),
    ExtensionPointSpec(
        name="checkers",
        payload_type=Mapping[str, DocCheckerSpec],
        merge_strategy=MergeStrategy.MERGE,
        description=(
            "Downstream @task document governance checkers (DocCheckHookRequest -> DocCheckHookResult) "
            "executed during 'kdb docs check' and 'kdb.sync-docs'."
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class KnowledgeDBConfig:
    """Strongly-typed runtime configuration contract for config://knowledge-db."""

    max_rendered_issues: int = 25
    paths: KdbPathsConfig = field(default_factory=KdbPathsConfig)


__all__: Final[tuple[str, ...]] = (
    "DocCheckerSpec",
    "KDB_EXTENSION_POINTS",
    "KdbPathsConfig",
    "KnowledgeDBConfig",
    "LexiconContribSpec",
)
