"""agents-workflow-coding 2.0 Tier 0 software engineering capability pack entrypoint."""

from __future__ import annotations

from core.surface.sdk import DispatchMode, Module, ModuleEnv, SecurityTier, TaskContext, task
from yscb.agents_workflow.sdk import PlanGateRequest, PlanGateResult
from yscb.agents_workflow_coding.sdk import AwCodingConfig

from agents_workflow_coding.gates import (
    run_gate_iterate_dev,
    run_gate_p01,
    run_gate_p02,
    run_gate_p03,
    run_gate_p04,
    run_gate_p05,
    run_gate_p06,
    run_gate_p07,
    run_gate_perf_preflight,
    run_gate_perf_review,
    run_gate_perf_run,
    run_gate_r_impact,
    run_gate_r_verify_api,
)


class AgentsWorkflowCodingModule(Module):
    """Software engineering workflow capability pack (no top-level CLI; provides 13 pure-SDK gates)."""

    id = "agents-workflow-coding"
    description = "Software engineering workflow capability pack (code.full, code.research, code.iterate, code.perf-loop, and 13 pure-SDK gates)."
    config_type = AwCodingConfig

    def on_init(self, env: ModuleEnv) -> None:
        """Zero-IPC lightweight module initialization."""
        _ = env

    @task(name="gate_p01", summary="Verify P01 requirements spec and active FR/EC/NFR IDs", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def gate_p01(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_gate_p01(ctx, req)

    @task(name="gate_p02", summary="Verify P02 architecture plan and split-mode companion P06 draft", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def gate_p02(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_gate_p02(ctx, req)

    @task(name="gate_p03", summary="Verify P03 interface & exception contract specification", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def gate_p03(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_gate_p03(ctx, req)

    @task(name="gate_p04", summary="Verify P04 implementation plan and left-shifted traceability", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def gate_p04(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_gate_p04(ctx, req)

    @task(name="gate_p05", summary="Verify P05 implementation tasks and explicit BACKPROP sync", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def gate_p05(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_gate_p05(ctx, req)

    @task(name="gate_p06", summary="Verify P06 test matrix, §2 execution log, traceability, and §3 binary UX sign-off", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def gate_p06(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_gate_p06(ctx, req)

    @task(name="gate_p07", summary="Verify P07 walkthrough and 2-tier documentation alignment", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def gate_p07(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_gate_p07(ctx, req)

    @task(name="gate_r_verify_api", summary="Verify code.research §2 internal/external API & baseline verification", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def gate_r_verify_api(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_gate_r_verify_api(ctx, req)

    @task(name="gate_r_impact", summary="Verify code.research §4 architecture compatibility & caller impact assessment", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def gate_r_impact(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_gate_r_impact(ctx, req)

    @task(name="gate_iterate_dev", summary="Verify code.iterate-dev revision_log.md short-cycle iterations and §2 handoff gate", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def gate_iterate_dev(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_gate_iterate_dev(ctx, req)

    @task(name="gate_perf_preflight", summary="Verify code.perf-preflight perf_charter.md 3 readiness checks, stop conditions, and §4 launch sign-off", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def gate_perf_preflight(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_gate_perf_preflight(ctx, req)

    @task(name="gate_perf_run", summary="Verify code.perf-run dual carriers (experiment_log.md & deferred_audit.md) and §3 stop declaration", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def gate_perf_run(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_gate_perf_run(ctx, req)

    @task(name="gate_perf_review", summary="Verify code.perf-review perf_summary.md final regression evidence, gains summary, and §4 acceptance sign-off", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def gate_perf_review(self, req: PlanGateRequest, ctx: TaskContext) -> PlanGateResult:
        return run_gate_perf_review(ctx, req)
