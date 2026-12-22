"""Git-tracked project lexicon persistence (storage://@/lexicon.json) and DN/DR guardrail."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import re
from typing import Final

from core.surface.sdk import ErrorCode, ScopedVfs, YscbError
from core.surface.sdk.advanced import JsonValue

LEXICON_STORAGE_URI: Final[str] = "storage://@/lexicon.json"
_FORBIDDEN_RECORD_ID_RE: Final[re.Pattern[str]] = re.compile(r"^(?:DN|DR)-\d+$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class ProjectLexiconRecord:
    """Single user-authored domain term stored in storage://knowledge-db/lexicon.json."""

    term: str
    definition: str = ""
    synonyms: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    related: tuple[str, ...] = ()


def normalize_term_key(raw: str) -> str:
    """Normalize a lexicon key for case-insensitive trimmed lookup."""
    return " ".join(raw.strip().split()).lower()


def validate_lexicon_term_allowed(term: str) -> str:
    """Validate term is non-empty and does not violate the DN-XX / DR-XX exclusion boundary."""
    cleaned = " ".join(term.strip().split())
    if not cleaned:
        raise YscbError(ErrorCode.BUSINESS_FAILURE, "詞條名稱不可為空白。")
    if _FORBIDDEN_RECORD_ID_RE.match(cleaned):
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"詞典拒絕收錄編號紀錄 '{cleaned}'：工程防坑妥協請直接寫入源碼 Docstring 或 "
            "DESIGN_NOTES.md；計畫局部決策請留存於計畫目錄。",
        )
    return cleaned


def _dedupe_str_tuple(raw: JsonValue) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    seen: set[str] = set()
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        cleaned = " ".join(item.strip().split())
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            out.append(cleaned)
    return tuple(out)


def load_project_lexicon(vfs: ScopedVfs) -> dict[str, ProjectLexiconRecord]:
    """Load Git-tracked project lexicon records keyed by normalized term key."""
    if not vfs.exists(LEXICON_STORAGE_URI):
        return {}
    raw = vfs.read_json(LEXICON_STORAGE_URI)
    if not isinstance(raw, dict):
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"Invalid lexicon JSON root at {LEXICON_STORAGE_URI}: expected object.",
        )
    entries_obj = raw.get("entries", raw)
    if not isinstance(entries_obj, dict):
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"Invalid lexicon 'entries' field at {LEXICON_STORAGE_URI}: expected object.",
        )
    records: dict[str, ProjectLexiconRecord] = {}
    for raw_term, val in entries_obj.items():
        if not isinstance(raw_term, str) or not isinstance(val, dict):
            continue
        cleaned = " ".join(raw_term.strip().split())
        if not cleaned:
            continue
        definition = val.get("definition", "")
        def_str = definition.strip() if isinstance(definition, str) else ""
        rec = ProjectLexiconRecord(
            term=cleaned,
            definition=def_str,
            synonyms=_dedupe_str_tuple(val.get("synonyms", [])),
            aliases=_dedupe_str_tuple(val.get("aliases", [])),
            related=_dedupe_str_tuple(val.get("related", [])),
        )
        records[normalize_term_key(cleaned)] = rec
    return records


def save_project_lexicon(vfs: ScopedVfs, records: Mapping[str, ProjectLexiconRecord]) -> None:
    """Persist project lexicon records in deterministic sorted key order to storage://@/lexicon.json."""
    sorted_items = sorted(records.values(), key=lambda r: (normalize_term_key(r.term), r.term))
    entries_payload: dict[str, JsonValue] = {}
    for rec in sorted_items:
        entries_payload[rec.term] = {
            "definition": rec.definition,
            "synonyms": list(rec.synonyms),
            "aliases": list(rec.aliases),
            "related": list(rec.related),
        }
    vfs.write_json(
        LEXICON_STORAGE_URI,
        {
            "schema_version": 1,
            "entries": entries_payload,
        },
        indent=2,
    )
