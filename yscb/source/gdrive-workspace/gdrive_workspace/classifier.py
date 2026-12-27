"""L1 NFC normalization, symmetric eligibility mask, branch slug encoding, and cross-platform path guards."""

from __future__ import annotations

import fnmatch
import hashlib
from pathlib import PurePosixPath
import re
import unicodedata
from typing import Final, Literal, Optional, Sequence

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
    if (
        rel_path
        and rel_path.isascii()
        and "\\" not in rel_path
        and "//" not in rel_path
        and rel_path[0] != "/"
        and rel_path[-1] != "/"
        and rel_path != "."
        and not rel_path.startswith("./")
        and not rel_path.endswith("/.")
        and "/./" not in rel_path
    ):
        return rel_path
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


def _compile_glob_group(patterns: tuple[str, ...]) -> tuple[
    tuple[str, ...],
    frozenset[str],
    frozenset[str],
    tuple[str, ...],
    Optional[re.Pattern[str]],
]:
    """Precompile a glob pattern tuple into slashed prefixes, segment set, exact literals, suffixes, and combined regex."""
    dir_prefixes: list[str] = []
    any_segments: set[str] = set()
    exact_literals: set[str] = set()
    suffixes: list[str] = []
    regex_parts: list[str] = []

    for raw_pat in patterns:
        pat = normalize_nfc(raw_pat.replace("\\", "/")).strip("/")
        if not pat:
            continue
        has_wild = any(ch in pat for ch in ("*", "?", "["))
        if not has_wild:
            exact_literals.add(pat)
            continue
        if pat.endswith("/**") and not any(ch in pat[:-3] for ch in ("*", "?", "[")):
            pfx = pat[:-3]
            exact_literals.add(pfx)
            dir_prefixes.append(f"{pfx}/")
            continue
        if pat.startswith("**/") and pat.endswith("/**"):
            seg = pat[3:-3]
            if seg and "/" not in seg and not any(ch in seg for ch in ("*", "?", "[")):
                any_segments.add(seg)
                continue
        tail = pat[3:] if pat.startswith("**/") else pat
        if tail.startswith("*") and len(tail) > 1 and not any(ch in tail[1:] for ch in ("*", "?", "[", "/")):
            suffixes.append(tail[1:])
            continue
        # General wildcard glob fallback (handles patterns containing wildcards inside prefix/subpath)
        regex_parts.append(fnmatch.translate(pat))
        if pat.endswith("/**"):
            regex_parts.append(fnmatch.translate(pat[:-3]))
        if pat.startswith("**/"):
            sub = pat[3:]
            regex_parts.append(fnmatch.translate(sub))
            if sub.endswith("/**"):
                regex_parts.append(fnmatch.translate(sub[:-3]))

    combined = re.compile("|".join(f"(?:{p})" for p in regex_parts)) if regex_parts else None
    return tuple(dir_prefixes), frozenset(any_segments), frozenset(exact_literals), tuple(suffixes), combined


def _matches_compiled(
    norm: str,
    compiled: tuple[tuple[str, ...], frozenset[str], frozenset[str], tuple[str, ...], Optional[re.Pattern[str]]],
) -> bool:
    dir_prefixes, any_segments, exact_literals, suffixes, combined = compiled
    if exact_literals and norm in exact_literals:
        return True
    if dir_prefixes and norm.startswith(dir_prefixes):
        return True
    if suffixes and norm.endswith(suffixes):
        return True
    if any_segments:
        if "/" in norm:
            for seg in norm.split("/"):
                if seg in any_segments:
                    return True
        elif norm in any_segments:
            return True
    if combined is not None and combined.match(norm) is not None:
        return True
    return False


_COMPILED_HARD_SECURITY: Final = _compile_glob_group(HARD_SECURITY_EXCLUDES)
_COMPILED_DEFAULT_BUILD: Final = _compile_glob_group(DEFAULT_BUILD_EXCLUDES)
_EMPTY_COMPILED_RULES: Final = ((), frozenset(), frozenset(), (), None)


class CompiledEligibilityClassifier:
    """Per-operation compiled eligibility matcher (zero process-global mutable cache)."""

    __slots__ = ("_has_include", "_has_exclude", "_comp_inc", "_comp_exc")

    def __init__(self, cfg: GdriveWorkspaceConfig) -> None:
        self._has_include = bool(cfg.include)
        self._has_exclude = bool(cfg.exclude)
        self._comp_inc = _compile_glob_group(cfg.include) if self._has_include else _EMPTY_COMPILED_RULES
        self._comp_exc = _compile_glob_group(cfg.exclude) if self._has_exclude else _EMPTY_COMPILED_RULES

    def classify(
        self,
        rel_path: str,
        *,
        already_normalized: bool = False,
    ) -> Literal["eligible", "hard_security", "soft_excluded"]:
        norm = rel_path if already_normalized else normalize_rel_path(rel_path)
        if not norm:
            return "hard_security"
        if _matches_compiled(norm, _COMPILED_HARD_SECURITY):
            return "hard_security"
        if self._has_include and _matches_compiled(norm, self._comp_inc):
            return "eligible"
        if _matches_compiled(norm, _COMPILED_DEFAULT_BUILD):
            return "soft_excluded"
        if self._has_exclude and _matches_compiled(norm, self._comp_exc):
            return "soft_excluded"
        return "eligible"


def classify_eligibility(
    rel_path: str,
    cfg: GdriveWorkspaceConfig,
    *,
    already_normalized: bool = False,
) -> Literal["eligible", "hard_security", "soft_excluded"]:
    """Symmetric eligibility classification applied identically to local L and remote R."""
    return CompiledEligibilityClassifier(cfg).classify(rel_path, already_normalized=already_normalized)


def is_illegal_remote_entry_name(name: str) -> bool:
    """Return True if a single Google Drive entry name contains path separators, dot traversal, or control chars."""
    if not name or name in (".", ".."):
        return True
    for ch in name:
        code = ord(ch)
        if ch in ("/", "\\") or code < 0x20 or code == 0x7F:
            return True
    return False


def is_illegal_posix_rel_path(rel_path: str) -> bool:
    """Cross-platform path safety check rejecting empty paths, '..' segments, backslashes, and control chars."""
    if not rel_path or "\\" in rel_path:
        return True
    for seg in rel_path.split("/"):
        if not seg or seg in (".", ".."):
            return True
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in seg):
            return True
    return False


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
        if any(ch in _WINDOWS_ILLEGAL_CHARS or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in seg):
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
