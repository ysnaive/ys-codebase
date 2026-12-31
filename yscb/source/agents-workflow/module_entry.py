"""agents-workflow 2.0 Tier 0 microkernel module entrypoint."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from core.surface.sdk import (
    CONFIG_CHANGED_EVENT,
    ConcurrencyMode,
    DispatchMode,
    Empty,
    ErrorCode,
    HealthCheckInput,
    HealthCheckItem,
    HealthCheckResult,
    MODULE_REMOVING_EVENT,
    Module,
    ModuleEnv,
    SecurityTier,
    TaskContext,
    TaskGroup,
    WORKSPACE_RELOADED_EVENT,
    YscbError,
    on_event,
    task,
)
from yscb.agents_workflow.sdk import (
    AW_ALL_EXTENSION_POINTS,
    AwConfig,
    MacroEvalRequest,
    MacroEvalResult,
    PlanGateRequest,
    PlanGateResult,
    PlanPrepareRequest,
    PlanPrepareResult,
    PlanResumeRequest,
    PlanResumeResult,
    VerifyMarkdownInput,
    VerifyMarkdownOutput,
)

from agents_workflow._cli_dtos import (
    RELEASE_LOCK,
    AwListInput,
    AwListOutput,
    CompileCliInput,
    CompileCliOutput,
    DevCheckValidatorInput,
    DevCheckValidatorOutput,
    ReleaseCliInput,
    ReleaseReport,
    TargetListOutput,
    TargetMutateInput,
)
from agents_workflow.plan_groups import (
    PlanTaskGroup,
    QueueTaskGroup,
    RoadmapTaskGroup,
    TodoTaskGroup,
    WorkflowTaskGroup,
)
from agents_workflow.vscode_dtos import (
    ViewTreeResponse,
    WorkspaceDiagnosticsResponse,
)

if TYPE_CHECKING:
    from agents_workflow._vfs_cache import ModuleVfsCache
    from agents_workflow.ast_adapter import RegionCacheState
    from agents_workflow.compiler import CompileBundleCache


class TargetTaskGroup(TaskGroup["AgentsWorkflowModule"]):
    """Manage active multi-host projection targets."""

    @task(cli=("target", "list"), summary="List registered and active projection targets", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def target_list(self, ctx: TaskContext) -> TargetListOutput:
        from agents_workflow.packaging_cli import run_target_list

        return run_target_list(ctx)

    @task(cli=("target", "add"), summary="Enable projection target(s) and materialize delta", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.CONDITIONAL, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def target_add(self, req: TargetMutateInput, ctx: TaskContext) -> ReleaseReport:
        from agents_workflow.packaging_cli import run_target_mutate

        with self.module._compile_cache_scope(ctx):
            return run_target_mutate(ctx, req, action="add")

    @task(cli=("target", "remove"), summary="Disable projection target(s) with soft-unmerge", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.CONDITIONAL, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def target_remove(self, req: TargetMutateInput, ctx: TaskContext) -> ReleaseReport:
        from agents_workflow.packaging_cli import run_target_mutate

        with self.module._compile_cache_scope(ctx):
            return run_target_mutate(ctx, req, action="remove")

    @task(cli=("target", "set"), summary="Replace active projection target list and materialize", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.CONDITIONAL, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def target_set(self, req: TargetMutateInput, ctx: TaskContext) -> ReleaseReport:
        from agents_workflow.packaging_cli import run_target_mutate

        with self.module._compile_cache_scope(ctx):
            return run_target_mutate(ctx, req, action="set")


class AgentsWorkflowModule(Module):
    """Domain-agnostic AI Agent workflow microkernel (alias: aw)."""

    id = "agents-workflow"
    aliases = ("aw",)
    description = "Domain-agnostic AI Agent workflow microkernel (compiler, publisher, and Plan DAG engine)."
    config_type = AwConfig
    extension_points = AW_ALL_EXTENSION_POINTS
    groups = (
        TargetTaskGroup,
        PlanTaskGroup,
        RoadmapTaskGroup,
        TodoTaskGroup,
        QueueTaskGroup,
        WorkflowTaskGroup,
    )
    group_summaries = {
        "target": "Manage multi-IDE/CLI projection targets",
        "plan": "Manage Axiom-0 plans, DAG ledgers, gates, and archival",
        "roadmap": "Manage long-term roadmap proposals",
        "todo": "Manage lightweight TODO-XX backlog items",
        "queue": "Manage optional zero-footprint task queue",
        "workflow": "Inspect registered workflows, steps, and wires",
    }

    def __init__(self) -> None:
        self._region_slot: dict[str, RegionCacheState] = {}
        self._vfs_slot: dict[str, ModuleVfsCache] = {}
        self._compile_slot: dict[str, CompileBundleCache] = {}

    def _get_region_cache(self) -> RegionCacheState:
        cached = self._region_slot.get("k")
        if cached is None:
            from agents_workflow.ast_adapter import RegionCacheState

            cached = self._region_slot.setdefault("k", RegionCacheState())
        return cached

    def _get_module_vfs_cache(self) -> ModuleVfsCache:
        cached = self._vfs_slot.get("k")
        if cached is None:
            from agents_workflow._vfs_cache import ModuleVfsCache

            cached = self._vfs_slot.setdefault("k", ModuleVfsCache())
        return cached

    def _get_compile_cache(self) -> CompileBundleCache:
        cached = self._compile_slot.get("k")
        if cached is None:
            from agents_workflow.compiler import CompileBundleCache

            cached = self._compile_slot.setdefault("k", CompileBundleCache())
        return cached

    def _clear_caches(self) -> None:
        region = self._region_slot.get("k")
        if region is not None:
            region.clear()
        vfs = self._vfs_slot.get("k")
        if vfs is not None:
            vfs.clear()
        comp = self._compile_slot.get("k")
        if comp is not None:
            comp.clear()

    def on_init(self, env: ModuleEnv) -> None:
        """Perform lightweight zero-IPC module initialization."""
        _ = env

    @contextmanager
    def _compile_cache_scope(self, ctx: TaskContext) -> Iterator[None]:
        from agents_workflow._vfs_cache import begin_module_vfs_cache_scope
        from agents_workflow.ast_adapter import begin_region_cache_scope
        from agents_workflow.compiler import begin_compile_cache_scope

        with (
            begin_module_vfs_cache_scope(ctx, self._get_module_vfs_cache()),
            begin_region_cache_scope(self._get_region_cache()),
            begin_compile_cache_scope(self._get_compile_cache()),
        ):
            yield

    def _rematerialize_on_event(self, ctx: TaskContext) -> None:
        from agents_workflow.releaser import materialize_workspace_bundle

        self._clear_caches()
        cfg = ctx.load_config(AwConfig)
        if not cfg.auto_sync:
            return
        with self._compile_cache_scope(ctx):
            rep = materialize_workspace_bundle(ctx, force=False, dry_run=False)
        if not rep.ok:
            detail = "; ".join(rep.errors) or "workflow compilation or release failed"
            ctx.logger.error(f"agents-workflow auto_sync failed: {detail}")
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"agents-workflow auto_sync failed: {detail}",
                remediation="Run 'python yscb.py aw compile' to inspect errors, then 'python yscb.py aw release'.",
            )

    @task(
        cli=None,
        name="health_check",
        summary="Check workflow release freshness and last auto-sync health",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def health_check(self, req: HealthCheckInput, ctx: TaskContext) -> HealthCheckResult:
        from agents_workflow.releaser import check_release_freshness

        _ = req
        rep = check_release_freshness(ctx)
        if rep.status == "fresh":
            targets_lbl = ", ".join(rep.active_targets) or "none"
            msg = f"Materialized assets are up to date (targets: {targets_lbl})."
            return HealthCheckResult(
                status="ok",
                summary=msg,
                items=(HealthCheckItem(code="aw.release_fresh", severity="ok", message=msg),),
            )
        detail = "; ".join(rep.reasons) or rep.status
        if rep.status == "error_last_release":
            msg = f"Last workflow release failed: {detail}"
            return HealthCheckResult(
                status="error",
                summary=msg,
                items=(
                    HealthCheckItem(
                        code="aw.release_error",
                        severity="error",
                        message=msg,
                        remediation_cmd="python yscb.py aw compile",
                    ),
                ),
            )
        msg = f"Workflow assets need release ({rep.status}): {detail}"
        return HealthCheckResult(
            status="warn",
            summary=msg,
            items=(
                HealthCheckItem(
                    code=f"aw.release_{rep.status}",
                    severity="warn",
                    message=msg,
                    remediation_cmd="python yscb.py aw release",
                ),
            ),
        )

    @task(cli=("compile",), summary="Dry-run compile all workflow assets and run 9 static gates", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def compile_cmd(self, req: CompileCliInput, ctx: TaskContext) -> CompileCliOutput:
        from agents_workflow.packaging_cli import run_compile_cli

        with self._compile_cache_scope(ctx):
            return run_compile_cli(ctx, req)

    @task(cli=("release",), summary="Materialize 3-tier workflow assets with manifest diff & readonly lock", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def release_cmd(self, req: ReleaseCliInput, ctx: TaskContext) -> ReleaseReport:
        from agents_workflow.releaser import materialize_workspace_bundle

        with self._compile_cache_scope(ctx):
            return materialize_workspace_bundle(ctx, force=req.force, dry_run=req.dry_run)

    @task(cli=("list",), summary="Inspect aggregated skills, standards, templates, slots, macros, or targets", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def list_cmd(self, req: AwListInput, ctx: TaskContext) -> AwListOutput:
        from agents_workflow.packaging_cli import run_aw_list

        return run_aw_list(ctx, req)

    @task(name="verify_markdown", summary="Verify Markdown artifact structure, placeholders, and per-section checkboxes via AST.", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def verify_markdown(self, req: VerifyMarkdownInput, ctx: TaskContext) -> VerifyMarkdownOutput:
        from agents_workflow.ast_adapter import begin_region_cache_scope
        from agents_workflow.markdown_verifier import verify_markdown_document

        with begin_region_cache_scope(self._get_region_cache()):
            return verify_markdown_document(ctx, req)

    @task(name="validate_module_contributes", summary="External dev check validator for contributes/agents-workflow.json.", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def validate_module_contributes(self, req: DevCheckValidatorInput, ctx: TaskContext) -> DevCheckValidatorOutput:
        from agents_workflow.dev_validator import validate_module_aw_contributes

        with self._compile_cache_scope(ctx):
            return validate_module_aw_contributes(ctx, req)

    @task(name="macro_ignore", summary="Stage 1 ignore span macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_ignore(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        from agents_workflow.builtins_macros import eval_macro_ignore

        _ = ctx
        return eval_macro_ignore(req)

    @task(name="macro_slot", summary="Stage 1 slot macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_slot(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        from agents_workflow.builtins_macros import eval_macro_slot
        from agents_workflow.packaging_cli import build_standalone_macro_context

        return eval_macro_slot(build_standalone_macro_context(ctx), req)

    @task(name="macro_include", summary="Stage 1 include macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_include(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        from agents_workflow.builtins_macros import eval_macro_include
        from agents_workflow.packaging_cli import build_standalone_macro_context

        return eval_macro_include(build_standalone_macro_context(ctx), req)

    @task(name="macro_literal", summary="Stage 2 literal span macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_literal(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        from agents_workflow.builtins_macros import eval_macro_literal

        _ = ctx
        return eval_macro_literal(req)

    @task(name="macro_if", summary="Stage 2 conditional if span macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_if(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        from agents_workflow.builtins_macros import eval_macro_if
        from agents_workflow.packaging_cli import build_standalone_macro_context

        return eval_macro_if(build_standalone_macro_context(ctx), req)

    @task(name="macro_path", summary="Stage 2 VFS & skill path macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_path(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        from agents_workflow.builtins_macros import eval_macro_path
        from agents_workflow.packaging_cli import build_standalone_macro_context

        return eval_macro_path(build_standalone_macro_context(ctx), req)

    @task(name="macro_locale", summary="Stage 2 Core LocaleCatalog macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_locale(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        from agents_workflow.builtins_macros import eval_macro_locale
        from agents_workflow.packaging_cli import build_standalone_macro_context

        return eval_macro_locale(build_standalone_macro_context(ctx), req)

    @task(name="macro_lang", summary="Stage 2 effective locale tag and interaction language directive macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_lang(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        from agents_workflow.builtins_macros import eval_macro_lang
        from agents_workflow.packaging_cli import build_standalone_macro_context

        return eval_macro_lang(build_standalone_macro_context(ctx), req)

    @task(name="macro_num", summary="Stage 2 post-pruning compile-time auto-numbering macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_num(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        from agents_workflow.builtins_macros import eval_macro_num

        _ = ctx
        return eval_macro_num(req)

    @task(name="macro_skill", summary="Stage 2 skill trigger & affix macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_skill(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        from agents_workflow.builtins_macros import eval_macro_skill
        from agents_workflow.packaging_cli import build_standalone_macro_context

        return eval_macro_skill(build_standalone_macro_context(ctx), req)

    @task(name="macro_task", summary="Stage 2 CLI task syntax & static link verification macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_task(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        from agents_workflow.builtins_macros import eval_macro_task
        from agents_workflow.packaging_cli import build_standalone_macro_context

        return eval_macro_task(build_standalone_macro_context(ctx), req)

    @task(name="macro_workflows_catalog", summary="Stage 2 dynamic catalog macro for workflows and standalone steps", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_workflows_catalog(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        from agents_workflow.builtins_macros import eval_macro_workflows_catalog

        return eval_macro_workflows_catalog(ctx, req)

    @task(name="scaffold_outputs", summary="Generic prepare hook scaffolding static outputs", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def scaffold_outputs(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        from agents_workflow.builtins_plan_hooks import run_scaffold_outputs

        return run_scaffold_outputs(ctx, req)

    @task(name="check_outputs", summary="Generic gate hook verifying static outputs", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_outputs(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        from agents_workflow.builtins_plan_hooks import run_check_outputs

        return run_check_outputs(ctx, req)

    @task(name="prepare_discuss", summary="Prepare hook for aw.discuss", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_discuss(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        from agents_workflow.builtins_plan_hooks import run_prepare_discuss

        return run_prepare_discuss(ctx, req)

    @task(name="check_discuss", summary="Gate hook for aw.discuss", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_discuss(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        from agents_workflow.builtins_plan_hooks import run_check_discuss

        return run_check_discuss(ctx, req)

    @task(name="prepare_revision", summary="Prepare hook for aw.revision", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_revision(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        from agents_workflow.builtins_plan_hooks import run_prepare_revision

        return run_prepare_revision(ctx, req)

    @task(name="check_revision", summary="Gate hook for aw.revision", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_revision(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        from agents_workflow.builtins_plan_hooks import run_check_revision

        return run_check_revision(ctx, req)

    @task(name="prepare_handoff", summary="Prepare hook for aw.handoff", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_handoff(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        from agents_workflow.builtins_plan_hooks import run_prepare_handoff

        return run_prepare_handoff(ctx, req)

    @task(name="check_handoff", summary="Gate hook for aw.handoff", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_handoff(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        from agents_workflow.builtins_plan_hooks import run_check_handoff

        return run_check_handoff(ctx, req)

    @task(name="resume_handoff", summary="on_resume burn-after-reading hook for aw.handoff", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def resume_handoff(self, req: PlanResumeRequest, ctx: TaskContext) -> PlanResumeResult:
        from agents_workflow.builtins_plan_hooks import run_resume_handoff

        return run_resume_handoff(ctx, req)

    @task(name="prepare_todo", summary="Prepare hook for aw.todo", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_todo(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        from agents_workflow.builtins_plan_hooks import run_prepare_todo

        return run_prepare_todo(ctx, req)

    @task(name="check_todo", summary="Gate hook for aw.todo", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_todo(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        from agents_workflow.builtins_plan_hooks import run_check_todo

        return run_check_todo(ctx, req)

    @task(name="prepare_sub_plan", summary="Prepare hook for aw.sub-plan", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_sub_plan(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        from agents_workflow.builtins_plan_hooks import run_prepare_sub_plan

        return run_prepare_sub_plan(ctx, req)

    @task(name="check_sub_plan", summary="Gate hook for aw.sub-plan", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_sub_plan(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        from agents_workflow.builtins_plan_hooks import run_check_sub_plan

        return run_check_sub_plan(ctx, req)

    @task(name="prepare_close", summary="Prepare hook for aw.close", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_close(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        from agents_workflow.builtins_plan_hooks import run_prepare_close

        return run_prepare_close(ctx, req)

    @task(name="check_close", summary="Gate hook for aw.close", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_close(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        from agents_workflow.builtins_plan_hooks import run_check_close

        return run_check_close(ctx, req)

    @task(name="prepare_research", summary="Prepare hook for aw.research-frame", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_research(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        from agents_workflow.builtins_plan_hooks import run_prepare_research

        return run_prepare_research(ctx, req)

    @task(name="check_research_frame", summary="Gate hook for aw.research-frame", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_research_frame(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        from agents_workflow.builtins_plan_hooks import run_check_research_frame

        return run_check_research_frame(ctx, req)

    @task(name="check_research_analyze", summary="Gate hook for aw.research-analyze", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_research_analyze(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        from agents_workflow.builtins_plan_hooks import run_check_research_analyze

        return run_check_research_analyze(ctx, req)

    @task(name="check_research_conclude", summary="Gate hook for aw.research-conclude", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_research_conclude(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        from agents_workflow.builtins_plan_hooks import run_check_research_conclude

        return run_check_research_conclude(ctx, req)

    @task(name="prepare_batch_plan", summary="Prepare hook for aw.batch-plan", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_batch_plan(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        from agents_workflow.builtins_plan_hooks import run_prepare_batch_plan

        return run_prepare_batch_plan(ctx, req)

    @task(name="check_batch_plan", summary="Gate hook for aw.batch-plan", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_batch_plan(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        from agents_workflow.builtins_plan_hooks import run_check_batch_plan

        return run_check_batch_plan(ctx, req)

    @task(name="check_batch_review", summary="Gate hook for aw.batch-review", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_batch_review(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        from agents_workflow.builtins_plan_hooks import run_check_batch_review

        return run_check_batch_review(ctx, req)

    @task(
        cli=None,
        name="vscode_plans_view",
        summary="Build read-only Workflow & Plans TreeView payload for VS Code",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        interactive_tty=False,
    )
    def vscode_plans_view(self, ctx: TaskContext) -> ViewTreeResponse:
        from agents_workflow.vscode_providers import build_plans_view_response

        return build_plans_view_response(ctx)

    @task(
        cli=None,
        name="vscode_plan_diagnostics",
        summary="Evaluate active plan frontier gates read-only for VS Code Problems panel",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        interactive_tty=False,
    )
    def vscode_plan_diagnostics(self, ctx: TaskContext) -> WorkspaceDiagnosticsResponse:
        from agents_workflow.vscode_providers import build_plan_diagnostics_response

        return build_plan_diagnostics_response(ctx)

    @on_event(CONFIG_CHANGED_EVENT)
    @task(name="on_config_changed", summary="Re-materialize workflow assets after config change", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def on_config_changed(self, ctx: TaskContext) -> None:
        self._rematerialize_on_event(ctx)

    @on_event(WORKSPACE_RELOADED_EVENT)
    @task(name="on_workspace_reloaded", summary="Re-materialize workflow assets after workspace reload", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def on_workspace_reloaded(self, ctx: TaskContext) -> None:
        self._rematerialize_on_event(ctx)

    @on_event(
        MODULE_REMOVING_EVENT,
        mapper=lambda batch: Empty() if any("agents-workflow" in p.modules for p in batch) else None,
    )
    @task(name="on_module_removing", summary="Clean up materialized workflow assets on self-uninstall", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def on_module_removing(self, req: Empty, ctx: TaskContext) -> None:
        from agents_workflow.releaser import cleanup_on_self_uninstall

        _ = req
        self._clear_caches()
        cleanup_on_self_uninstall(ctx)
