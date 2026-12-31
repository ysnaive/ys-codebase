"""Two-phase workflow documentation sync gate (kdb.sync-docs) and plan candidate discovery."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import re
from typing import Final

from core.surface.sdk import TaskContext, YscbError

from .._prof import prof_scope
from ..config import KnowledgeDBConfig
from ..entry_dtos import AwPlanGateIssue, AwPlanGateRequest, AwPlanGateResult
from ..store.repository import KdbRepository
from ..store.schema import WM_LAST_DOCS_CHECK_GEN, WM_LAST_DOCS_CHECK_SIG
from ..sync.coordinator import sync_docs_workspace
from ..sync.spaces import resolve_effective_spaces
from .checker import run_docs_check
from .frontmatter import make_doc_classifier
from .hooks import (
    build_stored_non_plan_docs_sig,
    extract_contributed_checkers,
    extract_contributed_doc_types,
    extract_contributed_spaces,
    run_enabled_checkers_and_merge,
    scan_non_plan_space_sig,
)
from .probe_cache import DocsCheckCacheEntry, revalidate_docs_check_cache_entry

_PLAN_DOC_CANDIDATES: Final[tuple[str, ...]] = (
    "P01-05_auto.md",
    "P04_implementation_plan.md",
    "P02_architecture_plan.md",
    "P05_task_plan.md",
    "P06_test_plan.md",
    "revision_log.md",
)
_PLAN_AUTO_MD_RE: Final[re.Pattern[str]] = re.compile(r"^P\d{2}-\d{2}_auto\.md$")
_PLAN_PATH_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_./:-])(?:\./|project://)?([A-Za-z0-9_][A-Za-z0-9_.-]*(?:[/\\][A-Za-z0-9_.-]+)+)(?:[/\\]|#[^\s`\"')>,]*)?"
)
_UNMANAGED_STOP_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "py", "md", "ts", "js", "cs", "json", "toml", "yaml", "yml", "src", "lib",
        "test", "tests", "init", "main", "utils", "common", "core", "base", "index",
        "plans", "docs",
    }
)
_UNMANAGED_TOK_RE: Final[re.Pattern[str]] = re.compile(r"[a-z0-9]+")


def _normalize_rel_candidate(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    if cleaned.startswith("project://"):
        cleaned = cleaned[len("project://") :]
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.strip("/").rstrip(".")


def _list_plan_spec_filenames(ctx: TaskContext, base_uri: str) -> tuple[str, ...]:
    names: list[str] = list(_PLAN_DOC_CANDIDATES)
    seen = set(names)
    try:
        for ent in ctx.vfs.iter_entries(base_uri, recursive=False):
            try:
                st = ctx.vfs.stat(ent)
            except (YscbError, OSError):
                continue
            if not st.exists or st.is_dir:
                continue
            fname = ent.name
            if fname and fname not in seen and _PLAN_AUTO_MD_RE.match(fname):
                seen.add(fname)
                names.append(fname)
    except (YscbError, OSError):
        pass
    return tuple(names)


def collect_plan_mentioned_paths(ctx: TaskContext, req: AwPlanGateRequest) -> frozenset[str]:
    """Collect normalized project paths referenced in plan spec files under req.plan_dir."""
    plan_dir_raw = str(req.plan_dir).strip().replace("\\", "/").rstrip("/")
    if not plan_dir_raw:
        return frozenset()
    base_uri = plan_dir_raw if "://" in plan_dir_raw else f"project://{plan_dir_raw.lstrip('/')}"
    mentioned: set[str] = set()
    for fname in _list_plan_spec_filenames(ctx, base_uri):
        file_uri = f"{base_uri}/{fname}"
        try:
            if not ctx.vfs.exists(file_uri):
                continue
            text = ctx.vfs.read_bytes(file_uri).decode("utf-8", errors="replace")
        except (YscbError, OSError):
            continue
        for m in _PLAN_PATH_RE.finditer(text):
            norm = _normalize_rel_candidate(m.group(1))
            if norm:
                mentioned.add(norm)
    return frozenset(mentioned)


def find_plan_affected_managed_docs(
    ctx: TaskContext,
    req: AwPlanGateRequest,
    repo: KdbRepository,
) -> tuple[str, ...]:
    """Read plan specs under req.plan_dir and match mentioned project paths to managed_docs.source_paths."""
    mentioned = collect_plan_mentioned_paths(ctx, req)
    if not mentioned:
        return ()

    managed_rows, _ = repo.load_managed_doc_rows()
    affected: list[str] = []
    for doc in managed_rows:
        if doc.status in ("deprecated", "archived"):
            continue
        try:
            raw_sps = json.loads(doc.source_paths_json or "[]")
        except json.JSONDecodeError:
            continue
        if not isinstance(raw_sps, list):
            continue
        matched = False
        for raw_sp in raw_sps:
            if not isinstance(raw_sp, str):
                continue
            path_part, _, _ = raw_sp.partition("#")
            sp_norm = _normalize_rel_candidate(path_part)
            if not sp_norm:
                continue
            sp_pref = f"{sp_norm}/"
            for mp in mentioned:
                if mp == sp_norm or mp.startswith(sp_pref) or sp_norm.startswith(f"{mp}/"):
                    matched = True
                    break
            if matched:
                break
        if matched:
            affected.append(doc.file_path)
    return tuple(affected)


def find_relevant_unmanaged_docs(
    repo: KdbRepository,
    mentioned_paths: frozenset[str],
    *,
    max_candidates: int = 6,
) -> tuple[int, tuple[str, ...]]:
    """Return (total_non_plan_unmanaged_docs, top_keyword_matched_doc_paths)."""
    _managed, unmanaged = repo.list_docs(scope="unmanaged")
    pool = [
        u
        for u in unmanaged
        if not u.file_path.startswith("plans/") and u.file_path not in ("AGENTS.md", "CLAUDE.md")
    ]
    if not pool:
        return (0, ())
    query_tokens: set[str] = set()
    for mp in mentioned_paths:
        if mp.startswith("plans/"):
            continue
        for tok in _UNMANAGED_TOK_RE.findall(mp.lower()):
            if len(tok) >= 3 and tok not in _UNMANAGED_STOP_TOKENS:
                query_tokens.add(tok)
    if not query_tokens:
        return (len(pool), ())
    scored: list[tuple[int, str]] = []
    for u in pool:
        hay = f"{u.file_path} {u.title}".lower()
        hay_toks = set(_UNMANAGED_TOK_RE.findall(hay))
        overlap = len(query_tokens & hay_toks)
        if overlap > 0:
            scored.append((overlap, u.file_path))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return (len(pool), tuple(fp for _sc, fp in scored[:max_candidates]))


def _format_affected_docs_hint(affected: Sequence[str], *, cap: int = 6) -> str:
    if not affected:
        return ""
    shown = ", ".join(affected[:cap])
    ellipsis = ", ..." if len(affected) > cap else ""
    return f"; 受波及託管文檔候選({len(affected)}): {shown}{ellipsis}"


def _build_pending_checkpoint_result(
    ctx: TaskContext,
    req: AwPlanGateRequest,
    repo: KdbRepository,
    affected_docs: tuple[str, ...],
) -> AwPlanGateResult:
    affected_hint = _format_affected_docs_hint(affected_docs)
    if affected_docs:
        shown = ", ".join(affected_docs[:12])
        extra = f" (+{len(affected_docs) - 12} more)" if len(affected_docs) > 12 else ""
        brief_msg = f"受波及託管文檔候選({len(affected_docs)}): {shown}{extra}"
        brief_fix = (
            "請依 standards-docs 逐篇實讀並同步更新上述受波及託管文檔（含正文、欄位表、source_paths、last_updated）"
            "與領域詞典；完成後執行 'yscb aw plan check' 檢核連結與錨點有效性並推進至下一步。"
        )
    else:
        mentioned_paths = collect_plan_mentioned_paths(ctx, req)
        unmanaged_total, unmanaged_top = find_relevant_unmanaged_docs(repo, mentioned_paths)
        if unmanaged_total > 0 and unmanaged_top:
            brief_msg = (
                f"未偵測到直接受波及之既有託管文檔；倉庫另有 {unmanaged_total} 篇未託管文檔"
                f"（高相關候選：{', '.join(unmanaged_top)}）。"
            )
            brief_fix = (
                "請核對上述既有專案文檔是否須隨本次異動同步更新，並確認是否需補錄領域詞典（lexicon）；"
                "確認無須更新或更新完成後，執行 'yscb aw plan check' 檢核連結有效性並推進至下一步。"
            )
        elif unmanaged_total > 0:
            brief_msg = f"未偵測到直接受波及之既有託管文檔；倉庫另有 {unmanaged_total} 篇未託管文檔。"
            brief_fix = (
                "可用 'yscb kdb docs list --scope=unmanaged' 盤點既有專案文檔是否須同步更新，並確認領域詞典（lexicon）；"
                "確認完成後執行 'yscb aw plan check' 推進至下一步。"
            )
        else:
            brief_msg = "未偵測到直接受波及之既有託管文檔。"
            brief_fix = (
                "請確認本次異動是否需新增託管文檔或補錄領域詞典（lexicon）；"
                "確認無須更新或更新完成後，執行 'yscb aw plan check' 檢核全倉連結有效性並推進至下一步。"
            )
    return AwPlanGateResult(
        status="NOT_STARTED",
        summary=f"等待對齊受波及託管文檔與領域詞典{affected_hint}",
        issues=(
            AwPlanGateIssue(
                file="docs/",
                category="DOCS_SYNC_CHECKPOINT",
                message=brief_msg,
                fix_hint=brief_fix,
                severity="INFO",
            ),
        ),
    )


def execute_gate_sync_docs(
    req: AwPlanGateRequest,
    ctx: TaskContext,
    repo: KdbRepository,
    docs_check_cache: Mapping[tuple[object, ...], DocsCheckCacheEntry],
) -> AwPlanGateResult:
    """Run 2-phase kdb.sync-docs gate with non-plans signature fast-pass on already-passed steps."""
    self_step = next((s for s in req.ledger_steps if s.instance_id == req.instance_id), None)
    is_passed_reverify = req.prior_state == "passed" or (self_step is not None and self_step.state == "passed")
    cfg = ctx.load_config(KnowledgeDBConfig)
    agg = ctx.load_contributes()
    raw_spaces = extract_contributed_spaces(ctx, agg)
    doc_types = extract_contributed_doc_types(ctx, agg)
    checkers = extract_contributed_checkers(ctx, agg)
    effective_spaces = resolve_effective_spaces(ctx, raw_spaces)
    docs_root = cfg.paths.docs.rel_path.strip("/") if cfg.paths.docs.scheme == "project" else ""

    if is_passed_reverify:
        wms = repo.read_watermarks()
        prev_gen = int(wms.get(WM_LAST_DOCS_CHECK_GEN, "0") or 0)
        prev_sig = wms.get(WM_LAST_DOCS_CHECK_SIG, "")
        if prev_gen > 0 and prev_sig:
            with prof_scope(ctx, "Kdb/GateReverifyScan"):
                live_sig = scan_non_plan_space_sig(ctx, repo, effective_spaces, doc_types, checkers, docs_root=docs_root)
            if live_sig == prev_sig:
                fast_summary = (
                    (self_step.summary if self_step is not None else "")
                    or f"已通過託管文檔連結與錨點有效性檢核 (gen={prev_gen})"
                )
                return AwPlanGateResult(status="PASS", summary=fast_summary)

    sync_res = sync_docs_workspace(
        ctx,
        repo,
        raw_spaces=raw_spaces,
        doc_classifier=make_doc_classifier(),
        scan_spaces=True,
        sync_ast=not (not is_passed_reverify and req.prior_state == "pending"),
        pre_resolved_spaces=effective_spaces,
    )
    with prof_scope(ctx, "Kdb/GateMatchPlanDocs"):
        affected_docs = find_plan_affected_managed_docs(ctx, req, repo)

    if not is_passed_reverify and req.prior_state == "pending":
        return _build_pending_checkpoint_result(ctx, req, repo, affected_docs)

    cached_entry = docs_check_cache.get(((), False, cfg.max_rendered_issues))
    cache_hit = False
    if cached_entry is not None and ctx.vfs is not None:
        kdb_db_gen = repo.read_committed_gen()
        space_ids = tuple(sp.space_id for sp in effective_spaces)
        space_merkles = tuple(sorted(sync_res.space_merkles.items()))
        with prof_scope(ctx, "Kdb/DocsCheckCacheProbe"):
            cache_hit = revalidate_docs_check_cache_entry(
                ctx.vfs,
                cached_entry,
                ast_gen=sync_res.acked_ast_generation,
                kdb_db_gen=kdb_db_gen,
                ast_sync_ok=sync_res.ast_sync_ok,
                ast_relink_mode=sync_res.ast_relink_mode,
                ast_total_symbols=sync_res.ast_total_symbols,
                ast_total_edges=sync_res.ast_total_edges,
                space_ids=space_ids,
                space_merkles=space_merkles,
            )
    if cached_entry is not None and cache_hit:
        report = cached_entry.report
    else:
        report = run_docs_check(
            ctx,
            repo,
            path_prefixes=(),
            strict=False,
            stamp_watermark=False,
            max_rendered_issues=cfg.max_rendered_issues,
        )
    report = run_enabled_checkers_and_merge(
        ctx,
        repo,
        cfg,
        report,
        checkers=checkers,
        doc_types=doc_types,
        path_prefixes=(),
        strict=False,
    )
    cap = cfg.max_rendered_issues if cfg.max_rendered_issues > 0 else 25
    ast_warn_issue = (
        AwPlanGateIssue(
            file="docs/",
            category="AST_SYNC_WARNING",
            message=sync_res.ast_sync_warning,
            fix_hint="請執行 'python yscb.py ast sync' 同步符號圖譜後重跑 'python yscb.py aw plan check'。",
            severity="WARN",
        )
        if sync_res.ast_sync_warning
        else None
    )
    if report.error_count > 0:
        repo.stamp_docs_check_gen(0)
        err_items = sorted(
            (iss for iss in report.issues if iss.severity.value == "error"),
            key=lambda i: (i.file_path, i.line),
        )
        rendered_issues = [
            AwPlanGateIssue(
                file=iss.file_path,
                line=iss.line,
                category=f"{iss.category.value}:{iss.rule_id}" if iss.rule_id else iss.category.value,
                message=iss.message,
                fix_hint=iss.fix_hint or "請修正文檔標頭、source_paths 或相對連結後執行 'yscb aw plan check'。",
            )
            for iss in err_items[:cap]
        ]
        omitted_cnt = len(err_items) - len(rendered_issues)
        if omitted_cnt > 0:
            rendered_issues.append(
                AwPlanGateIssue(
                    file="docs/",
                    category="DOCS_CHECK_FOLDED",
                    message=f"... 另有 {omitted_cnt} 項錯誤已摺疊（全倉共 {report.error_count} 項錯誤）",
                    fix_hint="請執行 'yscb kdb docs check [path_prefix...]' 分目錄檢視完整明細。",
                )
            )
        if ast_warn_issue is not None:
            rendered_issues.append(ast_warn_issue)
        return AwPlanGateResult(
            status="FAIL",
            summary=f"檢出 {report.error_count} 項託管文檔連結或錨點錯誤",
            issues=tuple(rendered_issues),
        )

    if sync_res.ast_sync_ok:
        repo.stamp_docs_check_gen(
            report.ast_generation,
            spaces_sig=build_stored_non_plan_docs_sig(
                ctx,
                repo,
                effective_spaces,
                doc_types,
                checkers,
                docs_root=docs_root,
                pre_merkles=sync_res.space_merkles,
            ),
        )
    base_summary = (
        f"已通過 {report.checked_managed_count} 篇託管文檔連結與錨點有效性檢核 (gen={report.ast_generation})"
    )
    warn_issues: list[AwPlanGateIssue] = []
    if report.warn_count > 0:
        warn_items = sorted(
            (iss for iss in report.issues if iss.severity.value == "warn"),
            key=lambda i: (i.file_path, i.line),
        )
        preview_items = [f"{iss.rule_id or iss.category.value} @ {iss.file_path}" for iss in warn_items[:5]]
        extra_note = f" (+{len(warn_items) - 5} more)" if len(warn_items) > 5 else ""
        base_summary = f"{base_summary}；另有 {report.warn_count} 項 WARN ({', '.join(preview_items)}{extra_note})"
        warn_issues.extend(
            AwPlanGateIssue(
                file=iss.file_path,
                line=iss.line,
                category=f"{iss.category.value}:{iss.rule_id}" if iss.rule_id else iss.category.value,
                message=iss.message,
                fix_hint=iss.fix_hint or "請執行 'yscb kdb docs check' 檢視 WARN 明細。",
                severity="WARN",
            )
            for iss in warn_items[:cap]
        )
    if ast_warn_issue is not None:
        base_summary = f"{base_summary}；[WARN] {sync_res.ast_sync_warning}"
        warn_issues.append(ast_warn_issue)
    return AwPlanGateResult(status="PASS", summary=base_summary, issues=tuple(warn_issues))
