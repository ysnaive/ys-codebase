"""Pure-SDK downstream documentation governance checkers contributed to knowledge-db."""

from __future__ import annotations

from typing import Final, Optional

from core.surface.sdk import TaskContext
from yscb.knowledge_db.sdk import (
    DocCheckCategory,
    DocCheckHookRequest,
    DocCheckHookResult,
    DocIssueSeverity,
    DocValidationIssue,
)

_ACTIVE_STATUSES: Final[frozenset[str]] = frozenset({"active", "draft"})
_CODING_OVERVIEW_TYPE: Final[str] = "coding.overview"
_CODING_SPEC_TYPE: Final[str] = "coding.spec"
_MISSING_SPEC_RULE_ID: Final[str] = "coding.missing_spec"


def _normalize_rel_path(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.strip("/")


def _strip_docs_root(file_path: str, docs_root: str) -> Optional[str]:
    norm_fp = _normalize_rel_path(file_path)
    if not norm_fp:
        return None
    if not docs_root:
        return norm_fp
    prefix = f"{docs_root}/"
    if norm_fp.startswith(prefix):
        return norm_fp[len(prefix) :]
    return None


def _matches_path_prefixes(file_path: str, prefixes: tuple[str, ...]) -> bool:
    norm_prefixes = tuple(p for raw_p in prefixes if (p := _normalize_rel_path(raw_p)))
    if not norm_prefixes:
        return True
    norm_fp = _normalize_rel_path(file_path)
    return any(norm_fp == norm_p or norm_fp.startswith(f"{norm_p}/") for norm_p in norm_prefixes)


def _norm_posix_segments(raw: str) -> str:
    parts: list[str] = []
    for seg in raw.replace("\\", "/").split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if not parts:
                return ""
            parts.pop()
            continue
        parts.append(seg)
    return "/".join(parts)


def _resolve_related_doc_path(cat_dir: str, raw_entry: str) -> str:
    path_part, _, _ = raw_entry.partition("#")
    cleaned = path_part.strip().replace("\\", "/")
    if not cleaned:
        return ""
    if cleaned.startswith("project://"):
        return _norm_posix_segments(cleaned[len("project://") :])
    if cleaned.startswith("/") or "://" in cleaned:
        return ""
    joined = f"{cat_dir}/{cleaned}" if cat_dir else cleaned
    return _norm_posix_segments(joined)


def run_check_coding_docs(ctx: TaskContext, req: DocCheckHookRequest) -> DocCheckHookResult:
    """Enforce that every formal module coding.overview README has a companion coding.spec document."""
    _ = ctx
    docs_root = _normalize_rel_path(req.docs_root)
    active_spec_paths = frozenset(
        _normalize_rel_path(doc.file_path)
        for doc in req.managed_docs
        if doc.doc_type == _CODING_SPEC_TYPE and doc.status in _ACTIVE_STATUSES
    )
    severity = DocIssueSeverity.ERROR if req.strict else DocIssueSeverity.WARN
    issues: list[DocValidationIssue] = []

    for doc in req.managed_docs:
        if doc.doc_type != _CODING_OVERVIEW_TYPE or doc.status not in _ACTIVE_STATUSES:
            continue
        if not any(sp.strip() for sp in doc.source_paths):
            continue
        rel_under_root = _strip_docs_root(doc.file_path, docs_root)
        if rel_under_root is None or not rel_under_root.endswith("/README.md"):
            continue
        subpath = rel_under_root[: -len("/README.md")]
        if not subpath or subpath.split("/", 1)[0] == "_project":
            continue
        if not _matches_path_prefixes(doc.file_path, req.path_prefixes):
            continue

        norm_fp = _normalize_rel_path(doc.file_path)
        cat_dir = norm_fp.rsplit("/", 1)[0] if "/" in norm_fp else ""
        cat_prefix = f"{cat_dir}/" if cat_dir else ""
        has_companion = any(
            (sp.startswith(cat_prefix) if cat_prefix else True) and sp != norm_fp
            for sp in active_spec_paths
        )
        if not has_companion:
            for raw_rel in doc.related_docs:
                resolved = _resolve_related_doc_path(cat_dir, raw_rel)
                if resolved and resolved in active_spec_paths:
                    has_companion = True
                    break

        if not has_companion:
            issues.append(
                DocValidationIssue(
                    file_path=doc.file_path,
                    line=1,
                    category=DocCheckCategory.CUSTOM_RULE,
                    severity=severity,
                    message=(
                        f"正式模組入口文檔 '{doc.file_path}' (coding.overview) "
                        f"缺少伴生下游使用端規格書 (doc_type: coding.spec)。"
                    ),
                    fix_hint=(
                        f"請於 '{cat_dir}/' 下建立至少 1 份 status 為 active/draft 之 coding.spec 文檔"
                        f"（如 '{cat_dir}/spec.md'），或於 related_docs 連結既有 coding.spec 文檔。"
                    ),
                    rule_id=_MISSING_SPEC_RULE_ID,
                )
            )

    return DocCheckHookResult(issues=tuple(issues))
