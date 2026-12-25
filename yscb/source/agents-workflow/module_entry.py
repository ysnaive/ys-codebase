"""agents-workflow 2.0 Tier 0 microkernel module entrypoint."""

from __future__ import annotations

from core.surface.sdk import (
    CONFIG_CHANGED_EVENT,
    ConcurrencyMode,
    DispatchMode,
    Empty,
    MODULE_REMOVING_EVENT,
    Module,
    ModuleEnv,
    SecurityTier,
    TaskContext,
    TaskGroup,
    WORKSPACE_RELOADED_EVENT,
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

from agents_workflow._vfs_cache import ModuleVfsCache, begin_module_vfs_cache_scope
from agents_workflow.ast_adapter import RegionCacheState, begin_region_cache_scope
from agents_workflow.compiler import CompileBundleCache, begin_compile_cache_scope
from agents_workflow.builtins_macros import (
    eval_macro_if,
    eval_macro_ignore,
    eval_macro_include,
    eval_macro_literal,
    eval_macro_locale,
    eval_macro_path,
    eval_macro_skill,
    eval_macro_slot,
    eval_macro_task,
    eval_macro_workflows_catalog,
)
from agents_workflow.builtins_plan_hooks import (
    run_check_batch_plan,
    run_check_batch_review,
    run_check_close,
    run_check_discuss,
    run_check_handoff,
    run_check_outputs,
    run_check_research_analyze,
    run_check_research_conclude,
    run_check_research_frame,
    run_check_revision,
    run_check_sub_plan,
    run_check_todo,
    run_prepare_batch_plan,
    run_prepare_close,
    run_prepare_discuss,
    run_prepare_handoff,
    run_prepare_research,
    run_prepare_revision,
    run_prepare_sub_plan,
    run_prepare_todo,
    run_resume_handoff,
    run_scaffold_outputs,
)
from agents_workflow.dev_validator import (
    DevCheckValidatorInput,
    DevCheckValidatorOutput,
    validate_module_aw_contributes,
)
from agents_workflow.markdown_verifier import verify_markdown_document
from agents_workflow.packaging_cli import (
    RELEASE_LOCK,
    AwListInput,
    AwListOutput,
    CompileCliInput,
    CompileCliOutput,
    ReleaseCliInput,
    TargetListOutput,
    TargetMutateInput,
    build_standalone_macro_context,
    run_aw_list,
    run_compile_cli,
    run_target_list,
    run_target_mutate,
)
from agents_workflow.plan_groups import (
    PlanTaskGroup,
    QueueTaskGroup,
    RoadmapTaskGroup,
    TodoTaskGroup,
    WorkflowTaskGroup,
)
from agents_workflow.releaser import (
    ReleaseReport,
    cleanup_on_self_uninstall,
    materialize_workspace_bundle,
)


class TargetTaskGroup(TaskGroup):
    """Manage active multi-host projection targets."""

    @task(cli=("target", "list"), summary="List registered and active projection targets", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def target_list(self, ctx: TaskContext) -> TargetListOutput:
        return run_target_list(ctx)

    @task(cli=("target", "add"), summary="Enable projection target(s) and materialize delta", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.CONDITIONAL, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def target_add(self, req: TargetMutateInput, ctx: TaskContext) -> ReleaseReport:
        return run_target_mutate(ctx, req, action="add")

    @task(cli=("target", "remove"), summary="Disable projection target(s) with soft-unmerge", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.CONDITIONAL, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def target_remove(self, req: TargetMutateInput, ctx: TaskContext) -> ReleaseReport:
        return run_target_mutate(ctx, req, action="remove")

    @task(cli=("target", "set"), summary="Replace active projection target list and materialize", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.CONDITIONAL, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def target_set(self, req: TargetMutateInput, ctx: TaskContext) -> ReleaseReport:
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
        self._region_cache: RegionCacheState = RegionCacheState()
        self._module_vfs_cache: ModuleVfsCache = ModuleVfsCache()
        self._compile_cache: CompileBundleCache = CompileBundleCache()

    def on_init(self, env: ModuleEnv) -> None:
        """Perform lightweight zero-IPC module initialization."""
        _ = env

    @task(cli=("compile",), summary="Dry-run compile all workflow assets and run 9 static gates", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def compile_cmd(self, req: CompileCliInput, ctx: TaskContext) -> CompileCliOutput:
        with (
            begin_module_vfs_cache_scope(ctx, self._module_vfs_cache),
            begin_region_cache_scope(self._region_cache),
            begin_compile_cache_scope(self._compile_cache),
        ):
            return run_compile_cli(ctx, req)

    @task(cli=("release",), summary="Materialize 3-tier workflow assets with manifest diff & readonly lock", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def release_cmd(self, req: ReleaseCliInput, ctx: TaskContext) -> ReleaseReport:
        with (
            begin_module_vfs_cache_scope(ctx, self._module_vfs_cache),
            begin_region_cache_scope(self._region_cache),
            begin_compile_cache_scope(self._compile_cache),
        ):
            return materialize_workspace_bundle(ctx, force=req.force, dry_run=req.dry_run)

    @task(cli=("list",), summary="Inspect aggregated skills, standards, templates, slots, macros, or targets", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def list_cmd(self, req: AwListInput, ctx: TaskContext) -> AwListOutput:
        return run_aw_list(ctx, req)

    @task(name="verify_markdown", summary="Verify Markdown artifact structure, placeholders, and per-section checkboxes via AST.", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def verify_markdown(self, req: VerifyMarkdownInput, ctx: TaskContext) -> VerifyMarkdownOutput:
        with begin_region_cache_scope(self._region_cache):
            return verify_markdown_document(ctx, req)

    @task(name="validate_module_contributes", summary="External dev check validator for contributes/agents-workflow.json.", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def validate_module_contributes(self, req: DevCheckValidatorInput, ctx: TaskContext) -> DevCheckValidatorOutput:
        with (
            begin_module_vfs_cache_scope(ctx, self._module_vfs_cache),
            begin_region_cache_scope(self._region_cache),
            begin_compile_cache_scope(self._compile_cache),
        ):
            return validate_module_aw_contributes(ctx, req)

    @task(name="macro_ignore", summary="Stage 1 ignore span macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_ignore(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        _ = ctx
        return eval_macro_ignore(req)

    @task(name="macro_slot", summary="Stage 1 slot macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_slot(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        return eval_macro_slot(build_standalone_macro_context(ctx), req)

    @task(name="macro_include", summary="Stage 1 include macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_include(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        return eval_macro_include(build_standalone_macro_context(ctx), req)

    @task(name="macro_literal", summary="Stage 2 literal span macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_literal(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        _ = ctx
        return eval_macro_literal(req)

    @task(name="macro_if", summary="Stage 2 conditional if span macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_if(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        return eval_macro_if(build_standalone_macro_context(ctx), req)

    @task(name="macro_path", summary="Stage 2 VFS & skill path macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_path(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        return eval_macro_path(build_standalone_macro_context(ctx), req)

    @task(name="macro_locale", summary="Stage 2 Core LocaleCatalog macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_locale(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        return eval_macro_locale(build_standalone_macro_context(ctx), req)

    @task(name="macro_skill", summary="Stage 2 skill trigger & affix macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_skill(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        return eval_macro_skill(build_standalone_macro_context(ctx), req)

    @task(name="macro_task", summary="Stage 2 CLI task syntax & static link verification macro", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_task(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        return eval_macro_task(build_standalone_macro_context(ctx), req)

    @task(name="macro_workflows_catalog", summary="Stage 2 dynamic catalog macro for workflows and standalone steps", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def macro_workflows_catalog(self, req: MacroEvalRequest, ctx: TaskContext) -> MacroEvalResult:
        return eval_macro_workflows_catalog(ctx, req)

    @task(name="scaffold_outputs", summary="Generic prepare hook scaffolding static outputs", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def scaffold_outputs(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        return run_scaffold_outputs(ctx, req)

    @task(name="check_outputs", summary="Generic gate hook verifying static outputs", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_outputs(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_check_outputs(ctx, req)

    @task(name="prepare_discuss", summary="Prepare hook for aw.discuss", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_discuss(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        return run_prepare_discuss(ctx, req)

    @task(name="check_discuss", summary="Gate hook for aw.discuss", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_discuss(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_check_discuss(ctx, req)

    @task(name="prepare_revision", summary="Prepare hook for aw.revision", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_revision(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        return run_prepare_revision(ctx, req)

    @task(name="check_revision", summary="Gate hook for aw.revision", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_revision(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_check_revision(ctx, req)

    @task(name="prepare_handoff", summary="Prepare hook for aw.handoff", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_handoff(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        return run_prepare_handoff(ctx, req)

    @task(name="check_handoff", summary="Gate hook for aw.handoff", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_handoff(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_check_handoff(ctx, req)

    @task(name="resume_handoff", summary="on_resume burn-after-reading hook for aw.handoff", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def resume_handoff(self, req: PlanResumeRequest, ctx: TaskContext) -> PlanResumeResult:
        return run_resume_handoff(ctx, req)

    @task(name="prepare_todo", summary="Prepare hook for aw.todo", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_todo(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        return run_prepare_todo(ctx, req)

    @task(name="check_todo", summary="Gate hook for aw.todo", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_todo(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_check_todo(ctx, req)

    @task(name="prepare_sub_plan", summary="Prepare hook for aw.sub-plan", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_sub_plan(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        return run_prepare_sub_plan(ctx, req)

    @task(name="check_sub_plan", summary="Gate hook for aw.sub-plan", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_sub_plan(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_check_sub_plan(ctx, req)

    @task(name="prepare_close", summary="Prepare hook for aw.close", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_close(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        return run_prepare_close(ctx, req)

    @task(name="check_close", summary="Gate hook for aw.close", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_close(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_check_close(ctx, req)

    @task(name="prepare_research", summary="Prepare hook for aw.research-frame", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_research(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        return run_prepare_research(ctx, req)

    @task(name="check_research_frame", summary="Gate hook for aw.research-frame", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_research_frame(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_check_research_frame(ctx, req)

    @task(name="check_research_analyze", summary="Gate hook for aw.research-analyze", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_research_analyze(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_check_research_analyze(ctx, req)

    @task(name="check_research_conclude", summary="Gate hook for aw.research-conclude", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_research_conclude(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_check_research_conclude(ctx, req)

    @task(name="prepare_batch_plan", summary="Prepare hook for aw.batch-plan", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def prepare_batch_plan(self, req: PlanPrepareRequest, ctx: TaskContext) -> PlanPrepareResult:
        return run_prepare_batch_plan(ctx, req)

    @task(name="check_batch_plan", summary="Gate hook for aw.batch-plan", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_batch_plan(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_check_batch_plan(ctx, req)

    @task(name="check_batch_review", summary="Gate hook for aw.batch-review", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def check_batch_review(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_check_batch_review(ctx, req)

    @on_event(CONFIG_CHANGED_EVENT)
    @task(name="on_config_changed", summary="Re-materialize workflow assets after config change", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def on_config_changed(self, ctx: TaskContext) -> None:
        self._region_cache.clear()
        self._module_vfs_cache.clear()
        self._compile_cache.clear()
        with (
            begin_module_vfs_cache_scope(ctx, self._module_vfs_cache),
            begin_region_cache_scope(self._region_cache),
            begin_compile_cache_scope(self._compile_cache),
        ):
            materialize_workspace_bundle(ctx, force=False, dry_run=False)

    @on_event(WORKSPACE_RELOADED_EVENT)
    @task(name="on_workspace_reloaded", summary="Re-materialize workflow assets after workspace reload", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def on_workspace_reloaded(self, ctx: TaskContext) -> None:
        self._region_cache.clear()
        self._module_vfs_cache.clear()
        self._compile_cache.clear()
        with (
            begin_module_vfs_cache_scope(ctx, self._module_vfs_cache),
            begin_region_cache_scope(self._region_cache),
            begin_compile_cache_scope(self._compile_cache),
        ):
            materialize_workspace_bundle(ctx, force=False, dry_run=False)

    @on_event(
        MODULE_REMOVING_EVENT,
        mapper=lambda batch: Empty() if any("agents-workflow" in p.modules for p in batch) else None,
    )
    @task(name="on_module_removing", summary="Clean up materialized workflow assets on self-uninstall", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def on_module_removing(self, req: Empty, ctx: TaskContext) -> None:
        _ = req
        self._region_cache.clear()
        self._module_vfs_cache.clear()
        self._compile_cache.clear()
        cleanup_on_self_uninstall(ctx)
