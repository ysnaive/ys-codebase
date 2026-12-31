"""Contributes extraction, downstream checkers dispatch, and docs-check policy signatures."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
import hashlib
import json
from typing import Optional

from core.surface.sdk import ErrorCode, TaskContext, TaskRef, YscbError
from yscb.knowledge_db.sdk import (
    DocCheckCategory,
    DocCheckHookRequest,
    DocCheckHookResult,
    DocIssueSeverity,
    DocsCheckOutput,
    DocValidationIssue,
)

from ..config import DocCheckerSpec, KnowledgeDBConfig, LexiconContribSpec
from ..store.repository import KdbRepository
from ..store.schema import is_plans_space_id, space_gen_watermark_key
from ..sync.spaces import ResolvedDocSpace


def extract_contributed_spaces(ctx: TaskContext, agg: Optional[object] = None) -> tuple[str, ...]:
    """Decode contributed doc space IDs from Contributes 2.0 aggregate."""
    view = agg if agg is not None else ctx.load_contributes()
    if not view.has_point("spaces"):
        return ()
    raw = view.decode_point("spaces", tuple[str, ...])
    return tuple(x.strip() for x in raw if isinstance(x, str) and x.strip())


def extract_contributed_doc_types(ctx: TaskContext, agg: Optional[object] = None) -> tuple[str, ...]:
    """Decode registered domain doc_type tags from Contributes 2.0 aggregate."""
    view = agg if agg is not None else ctx.load_contributes()
    if not view.has_point("doc_types"):
        return ()
    raw = view.decode_point("doc_types", tuple[str, ...])
    return tuple(dict.fromkeys(x.strip() for x in raw if isinstance(x, str) and x.strip()))


def extract_contributed_checkers(ctx: TaskContext, agg: Optional[object] = None) -> dict[str, DocCheckerSpec]:
    """Decode registered downstream document checker specs from Contributes 2.0 aggregate."""
    view = agg if agg is not None else ctx.load_contributes()
    if not view.has_point("checkers"):
        return {}
    return dict(view.decode_point("checkers", dict[str, DocCheckerSpec]))


def extract_contributed_lexicon(ctx: TaskContext, agg: Optional[object] = None) -> dict[str, LexiconContribSpec]:
    """Decode read-only contributed base lexicon entries from Contributes 2.0 aggregate."""
    view = agg if agg is not None else ctx.load_contributes()
    if not view.has_point("lexicon"):
        return {}
    return dict(view.decode_point("lexicon", dict[str, LexiconContribSpec]))


def compute_docs_check_policy_hash(
    effective_spaces: Sequence[ResolvedDocSpace],
    doc_types: Sequence[str],
    checkers: Mapping[str, DocCheckerSpec],
    docs_root: str = "",
) -> str:
    """Compute deterministic fingerprint covering spaces, docs_root, registered doc_types, and enabled checkers."""
    payload = {
        "spaces": [sp.space_id for sp in effective_spaces],
        "docs_root": docs_root,
        "doc_types": sorted({d.strip() for d in doc_types if d.strip()}),
        "checkers": [
            (cid, spec.task.value if spec.task is not None else "", True)
            for cid, spec in sorted(checkers.items())
            if spec.enabled
        ],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.blake2b(raw, digest_size=8).hexdigest()


def run_enabled_checkers_and_merge(
    ctx: TaskContext,
    repo: KdbRepository,
    cfg: KnowledgeDBConfig,
    base_report: DocsCheckOutput,
    *,
    checkers: Mapping[str, DocCheckerSpec],
    doc_types: Sequence[str],
    path_prefixes: tuple[str, ...],
    strict: bool,
) -> DocsCheckOutput:
    """Dispatch enabled contributes.knowledge-db.checkers hooks over full corpus and merge issues."""
    enabled_items = [(cid, spec) for cid, spec in sorted(checkers.items()) if spec.enabled]
    if not enabled_items:
        return base_report

    all_managed, all_unmanaged = repo.list_docs(scope="all", path_prefixes=())
    docs_root = cfg.paths.docs.rel_path.strip("/") if cfg.paths.docs.scheme == "project" else ""
    hook_req = DocCheckHookRequest(
        managed_docs=all_managed,
        unmanaged_docs=all_unmanaged,
        path_prefixes=path_prefixes,
        strict=strict,
        registered_doc_types=tuple(doc_types),
        docs_root=docs_root,
    )
    extra_issues: list[DocValidationIssue] = []
    for checker_id, spec in enabled_items:
        if spec.task is None:
            extra_issues.append(
                DocValidationIssue(
                    file_path=docs_root or ".",
                    line=1,
                    category=DocCheckCategory.CUSTOM_RULE,
                    severity=DocIssueSeverity.ERROR,
                    message=f"啟用中的文檔檢測器 '{checker_id}' 缺少必要欄位 'task'。",
                    fix_hint=(
                        f"請於 contributes/knowledge-db.json 或 config://knowledge-db/contribute.json "
                        f"為 checkers.{checker_id} 補齊有效 task，或設 enabled=false 停用。"
                    ),
                    rule_id=f"checker_error:{checker_id}",
                )
            )
            continue
        task_ref: TaskRef[DocCheckHookRequest, DocCheckHookResult] = TaskRef(
            spec.task.value, DocCheckHookRequest, DocCheckHookResult
        )
        try:
            outcome = ctx.call(task_ref, hook_req)
        except YscbError as exc:
            err_msg = exc.detail.message or str(exc)
            extra_issues.append(_make_checker_error_issue(docs_root, checker_id, spec.task.value, err_msg))
            continue
        if not outcome.ok or outcome.value is None:
            err_msg = outcome.error.message if outcome.error is not None else "unknown error"
            extra_issues.append(_make_checker_error_issue(docs_root, checker_id, spec.task.value, err_msg))
            continue
        for iss in outcome.value.issues:
            if strict and iss.severity == DocIssueSeverity.WARN:
                iss = replace(iss, severity=DocIssueSeverity.ERROR)
            extra_issues.append(iss)

    if not extra_issues:
        return base_report
    merged_issues = (*base_report.issues, *extra_issues)
    err_cnt = sum(1 for i in merged_issues if i.severity == DocIssueSeverity.ERROR)
    warn_cnt = sum(1 for i in merged_issues if i.severity == DocIssueSeverity.WARN)
    return replace(
        base_report,
        issues=merged_issues,
        error_count=err_cnt,
        warn_count=warn_cnt,
    )


def _make_checker_error_issue(
    docs_root: str,
    checker_id: str,
    task_name: str,
    err_msg: str,
) -> DocValidationIssue:
    return DocValidationIssue(
        file_path=docs_root or ".",
        line=1,
        category=DocCheckCategory.CUSTOM_RULE,
        severity=DocIssueSeverity.ERROR,
        message=f"文檔檢測器 '{checker_id}' ({task_name}) 執行失敗：{err_msg}",
        fix_hint=(
            f"請確認檢測器 '{task_name}' 已安裝且符合 DocCheckHookRequest -> DocCheckHookResult 契約，"
            f"或於 config://knowledge-db/contribute.json 將 checkers.{checker_id}.enabled 設為 false。"
        ),
        rule_id=f"checker_error:{checker_id}",
    )


def build_stored_non_plan_docs_sig(
    ctx: TaskContext,
    repo: KdbRepository,
    effective_spaces: Sequence[ResolvedDocSpace],
    doc_types: Sequence[str],
    checkers: Mapping[str, DocCheckerSpec],
    *,
    docs_root: str = "",
    pre_merkles: Optional[Mapping[str, str]] = None,
) -> str:
    """Build deterministic policy + non-pure-plans (space_gen, merkle_root) signature."""
    managed_doc_spaces = repo.list_managed_doc_spaces()
    cfg_hash = compute_docs_check_policy_hash(effective_spaces, doc_types, checkers, docs_root=docs_root)
    wms = repo.read_watermarks()
    active_spaces = [
        sp
        for sp in effective_spaces
        if not (is_plans_space_id(sp.space_id) and sp.space_id not in managed_doc_spaces)
    ]
    need_status = [
        sp.space_id for sp in active_spaces if pre_merkles is None or sp.space_id not in pre_merkles
    ]
    status_by_sid: dict[str, object] = {}
    non_fatal = (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED)
    if len(need_status) >= 2:
        try:
            status_by_sid = dict(zip(need_status, ctx.spaces.status_many(need_status)))
        except YscbError as exc:
            if exc.detail.code not in non_fatal:
                raise
    if need_status and not status_by_sid:
        for sid in need_status:
            try:
                status_by_sid[sid] = ctx.spaces.status(sid)
            except YscbError as exc:
                if exc.detail.code not in non_fatal:
                    raise
    parts: list[str] = []
    for sp in active_spaces:
        s_gen = int(wms.get(space_gen_watermark_key(sp.space_id), "0") or 0)
        if pre_merkles is not None and sp.space_id in pre_merkles:
            merkle = pre_merkles[sp.space_id]
        else:
            st = status_by_sid.get(sp.space_id)
            merkle = str(st.merkle_root or "") if st is not None else ""
        parts.append(f"{sp.space_id}={s_gen}:{merkle}")
    return f"{cfg_hash}|{';'.join(sorted(parts))}"


def scan_non_plan_space_sig(
    ctx: TaskContext,
    repo: KdbRepository,
    effective_spaces: Sequence[ResolvedDocSpace],
    doc_types: Sequence[str],
    checkers: Mapping[str, DocCheckerSpec],
    *,
    docs_root: str = "",
) -> str:
    """Scan non-pure-plans effective spaces and return deterministic policy + live (gen, merkle) signature."""
    managed_doc_spaces = repo.list_managed_doc_spaces()
    cfg_hash = compute_docs_check_policy_hash(effective_spaces, doc_types, checkers, docs_root=docs_root)
    active_spaces = [
        sp
        for sp in effective_spaces
        if not (is_plans_space_id(sp.space_id) and sp.space_id not in managed_doc_spaces)
    ]
    non_fatal = (ErrorCode.SPACE_NOT_FOUND, ErrorCode.ACCESS_DENIED)
    exact_batches: dict[str, object] = {}
    need_status: list[str] = []
    if len(active_spaces) >= 2:
        active_sids = [sp.space_id for sp in active_spaces]
        try:
            batched = ctx.spaces.scan_many(active_sids)
            if len(batched) == len(active_sids):
                for sid, batch in zip(active_sids, batched):
                    if str(batch.space_id) == sid:
                        exact_batches[sid] = batch
                    else:
                        need_status.append(sid)
            else:
                need_status.extend(active_sids)
        except YscbError as exc:
            if exc.detail.code not in non_fatal:
                raise
            active_sids = []
        if active_sids:
            status_by_sid: dict[str, object] = {}
            if len(need_status) >= 2:
                try:
                    status_by_sid = dict(zip(need_status, ctx.spaces.status_many(need_status)))
                except YscbError as exc:
                    if exc.detail.code not in non_fatal:
                        raise
            if need_status and not status_by_sid:
                for sid in need_status:
                    try:
                        status_by_sid[sid] = ctx.spaces.status(sid)
                    except YscbError as exc:
                        if exc.detail.code not in non_fatal:
                            raise
            parts: list[str] = []
            for sp in active_spaces:
                b = exact_batches.get(sp.space_id)
                if b is not None:
                    s_gen, merkle = int(b.to_gen.value), str(b.merkle_root or "")
                else:
                    st = status_by_sid.get(sp.space_id)
                    s_gen = int(st.generation.value) if st is not None else 0
                    merkle = str(st.merkle_root or "") if st is not None else ""
                parts.append(f"{sp.space_id}={s_gen}:{merkle}")
            return f"{cfg_hash}|{';'.join(sorted(parts))}"

    parts = []
    for sp in active_spaces:
        s_gen = 0
        merkle = ""
        try:
            scan_batches = ctx.spaces.scan(sp.space_id)
            if len(scan_batches) == 1 and str(scan_batches[0].space_id) == sp.space_id:
                s_gen = int(scan_batches[0].to_gen.value)
                merkle = str(scan_batches[0].merkle_root or "")
            else:
                st = ctx.spaces.status(sp.space_id)
                s_gen = int(st.generation.value)
                merkle = str(st.merkle_root or "")
        except YscbError as exc:
            if exc.detail.code not in non_fatal:
                raise
        parts.append(f"{sp.space_id}={s_gen}:{merkle}")
    return f"{cfg_hash}|{';'.join(sorted(parts))}"
