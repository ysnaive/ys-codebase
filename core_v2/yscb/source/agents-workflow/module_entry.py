"""agents-workflow 2.0 Tier 0 microkernel module entrypoint."""

from __future__ import annotations

from core.surface.sdk import (
    DispatchMode,
    Module,
    ModuleEnv,
    SecurityTier,
    TaskContext,
    task,
)
from yscb.agents_workflow.sdk import (
    AW_ALL_EXTENSION_POINTS,
    AwConfig,
    VerifyMarkdownInput,
    VerifyMarkdownOutput,
)

from agents_workflow.markdown_verifier import verify_markdown_document


class AgentsWorkflowModule(Module):
    """Domain-agnostic AI Agent workflow microkernel (alias: aw)."""

    id = "agents-workflow"
    aliases = ("aw",)
    description = "Domain-agnostic AI Agent workflow microkernel (compiler, publisher, and Plan DAG engine)."
    config_type = AwConfig
    extension_points = AW_ALL_EXTENSION_POINTS

    def on_init(self, env: ModuleEnv) -> None:
        """Perform lightweight zero-IPC module initialization."""
        _ = env

    @task(
        name="verify_markdown",
        summary="Verify Markdown artifact structure, placeholders, and per-section checkboxes via AST.",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def verify_markdown(self, req: VerifyMarkdownInput, ctx: TaskContext) -> VerifyMarkdownOutput:
        """SDK_ONLY Markdown CST structural verification service."""
        return verify_markdown_document(ctx, req)
