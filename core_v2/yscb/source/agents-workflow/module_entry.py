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
    VerifyMarkdownInput,
    VerifyMarkdownOutput,
)

from agents_workflow.builtins_macros import (
    eval_macro_if,
    eval_macro_ignore,
    eval_macro_include,
    eval_macro_literal,
    eval_macro_locale,
    eval_macro_path,
    eval_macro_skill,
    eval_macro_slot,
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
    run_release_cli,
    run_target_list,
    run_target_mutate,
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
    groups = (TargetTaskGroup,)
    group_summaries = {"target": "Manage multi-IDE/CLI projection targets"}

    def on_init(self, env: ModuleEnv) -> None:
        """Perform lightweight zero-IPC module initialization."""
        _ = env

    @task(cli=("compile",), summary="Dry-run compile all workflow assets and run 9 static gates", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def compile_cmd(self, req: CompileCliInput, ctx: TaskContext) -> CompileCliOutput:
        return run_compile_cli(ctx, req)

    @task(cli=("release",), summary="Materialize 3-tier workflow assets with manifest diff & readonly lock", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def release_cmd(self, req: ReleaseCliInput, ctx: TaskContext) -> ReleaseReport:
        return run_release_cli(ctx, req)

    @task(cli=("list",), summary="Inspect aggregated skills, standards, templates, slots, macros, or targets", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def list_cmd(self, req: AwListInput, ctx: TaskContext) -> AwListOutput:
        return run_aw_list(ctx, req)

    @task(name="verify_markdown", summary="Verify Markdown artifact structure, placeholders, and per-section checkboxes via AST.", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def verify_markdown(self, req: VerifyMarkdownInput, ctx: TaskContext) -> VerifyMarkdownOutput:
        return verify_markdown_document(ctx, req)

    @task(name="validate_module_contributes", summary="External dev check validator for contributes/agents-workflow.json.", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def validate_module_contributes(self, req: DevCheckValidatorInput, ctx: TaskContext) -> DevCheckValidatorOutput:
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

    @on_event(CONFIG_CHANGED_EVENT)
    @task(name="on_config_changed", summary="Re-materialize workflow assets after config change", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def on_config_changed(self, ctx: TaskContext) -> None:
        materialize_workspace_bundle(ctx, force=False, dry_run=False)

    @on_event(WORKSPACE_RELOADED_EVENT)
    @task(name="on_workspace_reloaded", summary="Re-materialize workflow assets after workspace reload", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def on_workspace_reloaded(self, ctx: TaskContext) -> None:
        materialize_workspace_bundle(ctx, force=False, dry_run=False)

    @on_event(
        MODULE_REMOVING_EVENT,
        mapper=lambda batch: Empty() if any("agents-workflow" in p.modules for p in batch) else None,
    )
    @task(name="on_module_removing", summary="Clean up materialized workflow assets on self-uninstall", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE, lock=RELEASE_LOCK, concurrency=ConcurrencyMode.SERIALIZE)
    def on_module_removing(self, req: Empty, ctx: TaskContext) -> None:
        _ = req
        cleanup_on_self_uninstall(ctx)
