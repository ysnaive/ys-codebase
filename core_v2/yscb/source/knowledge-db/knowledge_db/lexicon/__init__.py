"""L1 dual-source bidirectional domain lexicon primitives (Contributes + Git-tracked lexicon.json)."""

from __future__ import annotations

from typing import Final

from .engine import LexiconIndex, build_lexicon_index
from .store import (
    LEXICON_STORAGE_URI,
    ProjectLexiconRecord,
    load_project_lexicon,
    normalize_term_key,
    save_project_lexicon,
    validate_lexicon_term_allowed,
)

__all__: Final[tuple[str, ...]] = (
    "LEXICON_STORAGE_URI",
    "LexiconIndex",
    "ProjectLexiconRecord",
    "build_lexicon_index",
    "load_project_lexicon",
    "normalize_term_key",
    "save_project_lexicon",
    "validate_lexicon_term_allowed",
)
