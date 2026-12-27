"""L1 NFC normalization, symmetric eligibility mask, branch slug encoding, and cross-platform path guards."""

from __future__ import annotations

import fnmatch
import hashlib
from pathlib import PurePosixPath
import re
import unicodedata
from typing import Final, Literal, Sequence

from .config import (
    DEFAULT_BUILD_EXCLUDES,
    HARD_SECURITY_EXCLUDES,
    REMOTE_RESERVED_REPO_NAMES,
    GdriveWorkspaceConfig,
)

_BRANCH_UNSAFE_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9._-]+")
_BASE_BRANCH_SAFE_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_WINDOWS_RESERVED_STEMS: Final[frozenset[str]] = frozenset(
    {
        "CON", "PRN", "AUX", "NUL",
        "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
        "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
    }
)
_WINDOWS_ILLEGAL_CHARS: Final[frozenset[str]] = frozenset('<>:"\\|?*')
_DRIVE_FOLDER_URL_RE: Final[re.Pattern[str]] = re.compile(r"/folders/([A-Za-z0-9_-]{8,})")
_DRIVE_ID_PARAM_RE: Final[re.Pattern[str]] = re.compile(r"[?&]id=([A-Za-z0-9_-]{8,})")
_PLAIN_DRIVE_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_-]{8,}$")


def normalize_nfc(text: str) -> str:
    """Normalize string to Unicode NFC form."""
    return unicodedata.normalize("NFC", text)


def normalize_rel_path(rel_path: str) -> str:
    """Normalize relative POSIX path to NFC without leading/trailing slashes."""
    raw = normalize_nfc(rel_path.replace("\\", "/")).strip("/")
    if not raw or raw == ".":
        return ""
    parts = [p for p in PurePosixPath(raw).parts if p not in ("", ".")]
    return "/".join(parts)


def encode_branch_slug(branch_name: str) -> str:
    """Collision-free human-readable branch directory slug: <clean[:48]>--<sha256[:8]>."""
    nfc_name = normalize_nfc(branch_name)
    digest = hashlib.sha256(nfc_name.encode("utf-8")).hexdigest()[:8]
    cleaned = _BRANCH_UNSAFE_RE.sub("__", nfc_name).strip("_.")[:48] or "branch"
    return f"{cleaned}--{digest}"


def encode_base_branch_dir(default_branch: str) -> str:
    """Human-readable folder name for default_branch under repo/; falls back to slug when unsafe."""
    nfc_name = normalize_nfc(default_branch.strip())
    if _BASE_BRANCH_SAFE_RE.match(nfc_name) and nfc_name not in REMOTE_RESERVED_REPO_NAMES:
        return nfc_name
    return encode_branch_slug(nfc_name)


def extract_folder_id(folder_id_or_url: str) -> str:
    """Extract Google Drive folder ID from raw ID or Drive web URL."""
    clean = folder_id_or_url.strip()
    m1 = _DRIVE_FOLDER_URL_RE.search(clean)
    if m1:
        return m1.group(1)
    m2 = _DRIVE_ID_PARAM_RE.search(clean)
    if m2:
        return m2.group(1)
    if _PLAIN_DRIVE_ID_RE.match(clean):
        return clean
    return ""


def _match_glob(rel_path: str, pattern: str) -> bool:
    pat = normalize_nfc(pattern.replace("\\", "/")).strip("/")
    if not pat:
        return False
    if fnmatch.fnmatchcase(rel_path, pat):
        return True
    if pat.endswith("/**"):
        prefix = pat[:-3]
        if rel_path == prefix or rel_path.startswith(prefix + "/"):
            return True
    if pat.startswith("**/"):
        sub = pat[3:]
        if fnmatch.fnmatchcase(rel_path, sub):
            return True
        if sub.endswith("/**"):
            seg = sub[:-3]
            if seg in rel_path.split("/"):
                return True
    return False


def classify_eligibility(
    rel_path: str,
    cfg: GdriveWorkspaceConfig,
) -> Literal["eligible", "hard_security", "soft_excluded"]:
    """Symmetric eligibility classification applied identically to local L and remote R."""
    norm = normalize_rel_path(rel_path)
    if not norm:
        return "hard_security"
    for pat in HARD_SECURITY_EXCLUDES:
        if _match_glob(norm, pat):
            return "hard_security"
    for pat in cfg.include:
        if _match_glob(norm, pat):
            return "eligible"
    for pat in DEFAULT_BUILD_EXCLUDES:
        if _match_glob(norm, pat):
            return "soft_excluded"
    for pat in cfg.exclude:
        if _match_glob(norm, pat):
            return "soft_excluded"
    return "eligible"


def is_sync_eligible(rel_path: str, cfg: GdriveWorkspaceConfig) -> bool:
    """Return True iff rel_path passes symmetric security and build/exclude masks."""
    return classify_eligibility(rel_path, cfg) == "eligible"


def is_illegal_windows_rel_path(rel_path: str) -> bool:
    """Return True if any path segment violates Windows reserved device names or illegal characters."""
    norm = normalize_rel_path(rel_path)
    if not norm:
        return True
    for seg in norm.split("/"):
        if seg in (".", ".."):
            return True
        if seg.endswith((" ", ".")):
            return True
        if any(ch in _WINDOWS_ILLEGAL_CHARS or ord(ch) < 0x20 for ch in seg):
            return True
        stem = seg.split(".", 1)[0].upper()
        if stem in _WINDOWS_RESERVED_STEMS:
            return True
    return False


def detect_case_collisions(
    branch_key: str,
    rel_paths: Sequence[str],
    *,
    case_sensitive_fs: bool,
) -> dict[str, tuple[str, ...]]:
    """Group distinct NFC paths that collide under casefolding on case-insensitive disks."""
    if case_sensitive_fs:
        return {}
    buckets: dict[str, set[str]] = {}
    for raw in rel_paths:
        norm = normalize_rel_path(raw)
        if not norm:
            continue
        key = f"{branch_key}:{norm.casefold()}"
        buckets.setdefault(key, set()).add(norm)
    return {k: tuple(sorted(v)) for k, v in buckets.items() if len(v) >= 2}
