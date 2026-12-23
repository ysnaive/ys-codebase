"""L2 SQLite WAL 6-table repository models and float16/float32 BLOB codecs for knowledge-db 2.0."""

from __future__ import annotations

from array import array
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import struct
import sys
from typing import Final, Literal

Stage2Phase = Literal["idle", "embedding", "yielded_to_foreground", "degraded_offline"]


@dataclass(frozen=True, slots=True)
class StoredSymbolRow:
    """Single symbol row persisted in `symbols` table."""

    symbol_id: str
    file_path: str
    name: str
    fqn: str
    kind: str
    language: str
    start_line: int
    end_line: int
    signature: str
    members_text: str
    docstring: str
    len_name: int
    len_sig: int
    len_members: int
    len_doc: int
    text_hash: str


@dataclass(frozen=True, slots=True)
class PostingEntry:
    """Inverted posting row for one (term, symbol_id) pair across 4 independent fields."""

    term: str
    symbol_id: str
    f_name: int = 0
    f_sig: int = 0
    f_members: int = 0
    f_doc: int = 0


@dataclass(frozen=True, slots=True)
class StoredVectorRow:
    """Embedded float16/float32 vector row persisted in `symbol_vectors` table."""

    symbol_id: str
    file_path: str
    fqn: str
    name: str
    kind: str
    text_hash: str
    model_name: str
    dim: int
    vector_blob: bytes


@dataclass(frozen=True, slots=True)
class ManagedDocRow:
    """Row stored in `managed_docs` for a header-governed Markdown file."""

    file_path: str
    doc_type: str
    status: str
    source_paths_json: str
    related_docs_json: str
    last_updated: str
    header_issues_json: str
    doc_refs_json: str
    content_hash: str


@dataclass(frozen=True, slots=True)
class UnmanagedDocRow:
    """Row stored in `unmanaged_docs` for a non-governed Markdown file."""

    file_path: str
    title: str
    frontmatter_kind: Literal["none", "other"]
    content_hash: str


@dataclass(frozen=True, slots=True)
class CorpusSummarySnapshot:
    """O(1) lock-free corpus summary read from SQLite WAL snapshot."""

    total_symbols: int
    total_postings_terms: int
    managed_doc_count: int
    unmanaged_doc_count: int
    embedded_symbols: int
    embedding_dim: int
    watermarks: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class MissingVectorInput:
    """Lightweight symbol projection for Stage 2 ONNX embedding (excludes members_text & full docstring)."""

    symbol_id: str
    file_path: str
    fqn: str
    name: str
    kind: str
    signature: str
    docstring_head: str
    text_hash: str


@dataclass(frozen=True, slots=True)
class VectorMatrixCorpusRow:
    """Lightweight vector + filter metadata row used to build the cached float32 matrix."""

    symbol_id: str
    file_path: str
    language: str
    kind: str
    file_ext: str
    dim: int
    vector_blob: bytes


@dataclass(frozen=True, slots=True)
class FileStage1Delta:
    """Per-file Stage 1 lexical, doc-table, and space-membership payload."""

    file_path: str
    spaces: tuple[str, ...]
    symbols: tuple[StoredSymbolRow, ...]
    postings: tuple[PostingEntry, ...]
    managed_doc: ManagedDocRow | None = None
    unmanaged_doc: UnmanagedDocRow | None = None


def encode_float16_blob(values: Sequence[float]) -> bytes:
    """Encode a float sequence into canonical little-endian IEEE 754 float16 bytes without requiring numpy."""
    if not values:
        return b""
    return struct.pack(f"<{len(values)}e", *(float(v) for v in values))


def decode_float16_blob(blob: bytes) -> tuple[float, ...]:
    """Decode canonical little-endian IEEE 754 float16 bytes back into a Python float tuple."""
    if not blob:
        return ()
    return struct.unpack(f"<{len(blob) // 2}e", blob)


def encode_float32_blob(values: Sequence[float]) -> bytes:
    """Encode a float sequence into canonical little-endian float32 bytes without requiring numpy."""
    arr = array("f", values)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def decode_float32_blob(blob: bytes) -> tuple[float, ...]:
    """Decode canonical little-endian float32 bytes back into a Python float tuple."""
    arr = array("f")
    arr.frombytes(blob)
    if sys.byteorder != "little":
        arr.byteswap()
    return tuple(arr)


def decode_vector_blob(blob: bytes, dim: int) -> tuple[float, ...]:
    """Decode a vector BLOB supporting both float16 (dim*2 bytes) and legacy float32 (dim*4 bytes)."""
    if dim <= 0:
        return ()
    blen = len(blob)
    if blen == dim * 2:
        return decode_float16_blob(blob)
    if blen == dim * 4:
        return decode_float32_blob(blob)
    return ()


__all__: Final[tuple[str, ...]] = (
    "CorpusSummarySnapshot",
    "FileStage1Delta",
    "ManagedDocRow",
    "MissingVectorInput",
    "PostingEntry",
    "Stage2Phase",
    "StoredSymbolRow",
    "StoredVectorRow",
    "UnmanagedDocRow",
    "VectorMatrixCorpusRow",
    "decode_float16_blob",
    "decode_float32_blob",
    "decode_vector_blob",
    "encode_float16_blob",
    "encode_float32_blob",
)
