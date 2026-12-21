"""Pure zero-I/O byte-offset in-place patcher for Markdown macro compilation and ledger rewrites.

Rejects out-of-bounds spans, inverted spans, overlapping ranges, and duplicate zero-width
insertions at identical offsets so multi-edit compilation can never silently corrupt text.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ByteEdit:
    """Single UTF-8 byte-range replacement applied to a source buffer."""

    start_byte: int
    end_byte: int
    replacement: bytes

    def __post_init__(self) -> None:
        if type(self.start_byte) is not int or type(self.end_byte) is not int:
            raise TypeError("ByteEdit offsets must be exact int values.")
        if self.start_byte < 0 or self.end_byte < self.start_byte:
            raise ValueError(
                f"Invalid ByteEdit range [{self.start_byte}, {self.end_byte}): start must be >= 0 and <= end."
            )
        if not isinstance(self.replacement, bytes):
            raise TypeError("ByteEdit.replacement must be bytes.")


def apply_byte_edits(source: bytes, edits: Sequence[ByteEdit]) -> bytes:
    """Apply a batch of non-overlapping byte edits to source and return the new bytes buffer."""
    if not isinstance(source, bytes):
        raise TypeError("source must be bytes.")
    if not edits:
        return source

    src_len = len(source)
    ordered = sorted(edits, key=lambda e: (e.start_byte, e.end_byte))
    prev: ByteEdit | None = None
    for cur in ordered:
        if cur.end_byte > src_len:
            raise ValueError(
                f"ByteEdit end_byte {cur.end_byte} exceeds source length {src_len}."
            )
        if prev is not None:
            if cur.start_byte < prev.end_byte:
                raise ValueError(
                    f"Overlapping ByteEdits detected: [{prev.start_byte}, {prev.end_byte}) "
                    f"and [{cur.start_byte}, {cur.end_byte})."
                )
            if cur.start_byte == prev.start_byte and cur.end_byte == cur.start_byte and prev.end_byte == prev.start_byte:
                raise ValueError(
                    f"Duplicate zero-width ByteEdit insertion at offset {cur.start_byte}."
                )
        prev = cur

    chunks: list[bytes] = []
    cursor = 0
    for edit in ordered:
        if edit.start_byte > cursor:
            chunks.append(source[cursor : edit.start_byte])
        chunks.append(edit.replacement)
        cursor = edit.end_byte
    if cursor < src_len:
        chunks.append(source[cursor:])
    return b"".join(chunks)
