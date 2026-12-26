"""Pure-string POSIX path math and Zero-Touch ScopedVfs I/O utilities for vscode-support 2.0."""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import json
import time
from typing import Final, Optional

from core.surface.sdk import ErrorCode, ScopedVfs, SemanticUri, YscbError
from core.surface.sdk.advanced import JsonValue

_WINDOWS_RETRY_DELAYS_SEC: Final[tuple[float, ...]] = (0.05, 0.10, 0.15)


def norm_host_posix(raw_path: str) -> str:
    """Normalize a host filesystem path string into canonical forward-slash POSIX form."""
    s = raw_path.replace("\\", "/")
    drive = ""
    if len(s) >= 2 and s[1] == ":" and s[0].isalpha():
        drive = s[:2].upper()
        s = s[2:]
    is_abs = s.startswith("/")
    parts: list[str] = []
    for seg in s.split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if parts and parts[-1] != "..":
                parts.pop()
            elif not is_abs:
                parts.append("..")
        else:
            parts.append(seg)
    body = "/".join(parts)
    if drive:
        return f"{drive}/{body}" if is_abs else f"{drive}{body}"
    if is_abs:
        return f"/{body}"
    return body or "."


def rel_posix_path(base_abs: str, target_abs: str) -> Optional[str]:
    """Compute relative POSIX path from base_abs to target_abs using pure string ops."""
    b_norm = norm_host_posix(base_abs)
    t_norm = norm_host_posix(target_abs)
    b_drive = b_norm[:2] if (len(b_norm) >= 2 and b_norm[1] == ":") else ""
    t_drive = t_norm[:2] if (len(t_norm) >= 2 and t_norm[1] == ":") else ""
    if b_drive != t_drive:
        return None
    b_rest = b_norm[len(b_drive) :].lstrip("/")
    t_rest = t_norm[len(t_drive) :].lstrip("/")
    b_parts = [p for p in b_rest.split("/") if p]
    t_parts = [p for p in t_rest.split("/") if p]
    if b_drive:
        b_cmp = [p.lower() for p in b_parts]
        t_cmp = [p.lower() for p in t_parts]
    else:
        b_cmp = b_parts
        t_cmp = t_parts
    common = 0
    limit = min(len(b_cmp), len(t_cmp))
    while common < limit and b_cmp[common] == t_cmp[common]:
        common += 1
    up = [".."] * (len(b_parts) - common)
    down = t_parts[common:]
    joined = "/".join([*up, *down])
    return joined or "."


def to_dot_rel_posix(rel_path: str) -> str:
    """Format a relative POSIX path for VS Code settings (prefixing './' when inside workspace)."""
    norm = norm_host_posix(rel_path)
    if norm == ".":
        return "."
    if norm.startswith("../") or norm == ".." or norm.startswith("./") or norm.startswith("/"):
        return norm
    if len(norm) >= 2 and norm[1] == ":":
        return norm
    return f"./{norm}"


def encode_deterministic_json(obj: JsonValue | Mapping[str, object]) -> bytes:
    """Serialize JSON deterministically with sort_keys=True, 2-space indent, and LF newline."""
    text = json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    return text.encode("utf-8")


def sha256_hex(data: bytes) -> str:
    """Return lowercase hex SHA-256 digest of data."""
    return hashlib.sha256(data).hexdigest()


def zero_touch_write_bytes(
    vfs: ScopedVfs,
    uri: SemanticUri,
    data: bytes,
    *,
    dry_run: bool = False,
    retry_permission: bool = False,
    exists_hint: Optional[bool] = None,
) -> bool:
    """Write bytes only when content differs; return True if write occurred (or would occur in dry_run)."""
    exists = vfs.exists(uri) if exists_hint is None else exists_hint
    if exists:
        try:
            if vfs.read_bytes(uri) == data:
                return False
        except (OSError, YscbError):
            pass
    if dry_run:
        return True
    attempts = len(_WINDOWS_RETRY_DELAYS_SEC) + 1 if retry_permission else 1
    for idx in range(attempts):
        try:
            vfs.write_bytes(uri, data)
            return True
        except PermissionError:
            if idx + 1 >= attempts:
                raise
            time.sleep(_WINDOWS_RETRY_DELAYS_SEC[idx])
        except YscbError as exc:
            if retry_permission and idx + 1 < attempts and exc.detail.code == ErrorCode.IO_ERROR and "Permission" in str(exc):
                time.sleep(_WINDOWS_RETRY_DELAYS_SEC[idx])
                continue
            raise
    return True


def list_files_recursive(vfs: ScopedVfs, root_uri: SemanticUri) -> list[str]:
    """Return sorted relative POSIX file paths under root_uri using ScopedVfs only."""
    if not vfs.exists(root_uri):
        return []
    bound_root = vfs.bind_uri(root_uri)
    root_prefix = f"{bound_root.rel_path.rstrip('/')}/" if bound_root.rel_path else ""
    out: list[str] = []
    try:
        for entry_uri in vfs.iter_entries(bound_root, recursive=True):
            try:
                if vfs.stat(entry_uri).is_dir:
                    continue
            except (OSError, YscbError):
                continue
            rel = entry_uri.rel_path
            if root_prefix and rel.startswith(root_prefix):
                rel = rel[len(root_prefix) :]
            if rel:
                out.append(rel)
    except (OSError, YscbError):
        return []
    out.sort()
    return out
