"""CLI TaskGroups for plan, roadmap, todo, queue, and workflow inspection."""

from __future__ import annotations

from core.surface.sdk import (
    DispatchMode,
    SecurityTier,
    TaskContext,
    TaskGroup,
    task,
)

from ._cli_dtos import (
    PlanArchiveInput,
    PlanArchiveOutput,
    PlanCheckOutput,
    PlanCurrentOutput,
    PlanMutateStepsInput,
    PlanMutationOutput,
    PlanNewInput,
    PlanOverrideInput,
    PlanResumeOutput,
    PlanSearchInput,
    PlanSearchOutput,
    PlanSelectorInput,
    PlanSetActiveInput,
    PlanStatusOutput,
    QueueAddInput,
    QueueItemInput,
    QueueRemoveInput,
    QueueStateOutput,
    RoadmapListOutput,
    RoadmapPromoteInput,
    RoadmapPromoteOutput,
    TodoAddInput,
    TodoAddOutput,
    TodoListInput,
    TodoListOutput,
    TodoPromoteInput,
    TodoPromoteOutput,
    WorkflowInspectOutput,
    WorkflowShowInput,
)


class PlanTaskGroup(TaskGroup):
    """Manage Axiom-0 plan directories, DAG ledgers, gates, overrides, and archival."""

    @task(cli=("plan", "status"), summary="List active plans, sub-plans, and current frontier", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def plan_status(self, ctx: TaskContext) -> PlanStatusOutput:
        from .plan_engine import run_plan_status

        return run_plan_status(ctx)

    @task(cli=("plan", "current"), summary="Show local active plan focus or 'none'", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def plan_current(self, ctx: TaskContext) -> PlanCurrentOutput:
        from .plan_engine import run_plan_current

        return run_plan_current(ctx)

    @task(cli=("plan", "set-active"), summary="Set or clear local active plan focus", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def plan_set_active(self, req: PlanSetActiveInput, ctx: TaskContext) -> PlanMutationOutput:
        from .plan_engine import run_plan_set_active

        return run_plan_set_active(ctx, req)

    @task(cli=("plan", "new"), summary="Create a new top-level plan or sub_XX child plan", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def plan_new(self, req: PlanNewInput, ctx: TaskContext) -> PlanMutationOutput:
        from .plan_engine import run_plan_new

        return run_plan_new(ctx, req)

    @task(cli=("plan", "add"), summary="Append flattened workflow step(s) to plan ledger tail", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def plan_add(self, req: PlanMutateStepsInput, ctx: TaskContext) -> PlanMutationOutput:
        from .plan_engine import run_plan_add

        return run_plan_add(ctx, req)

    @task(cli=("plan", "insert"), summary="Insert flattened workflow step(s) ahead of active frontier", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def plan_insert(self, req: PlanMutateStepsInput, ctx: TaskContext) -> PlanMutationOutput:
        from .plan_engine import run_plan_insert

        return run_plan_insert(ctx, req)

    @task(cli=("plan", "check"), aliases=("verify",), summary="Re-verify passed steps and greedily advance frontier gates", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def plan_check(self, req: PlanSelectorInput, ctx: TaskContext) -> PlanCheckOutput:
        from .plan_engine import run_plan_check

        return run_plan_check(ctx, req)

    @task(cli=("plan", "override"), summary="Gated override to --skip [-] or --truncate trailing steps", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.GATED)
    def plan_override(self, req: PlanOverrideInput, ctx: TaskContext) -> PlanMutationOutput:
        from .plan_engine import run_plan_override

        return run_plan_override(ctx, req)

    @task(cli=("plan", "resume"), summary="Consume paused on_resume step or print CST recovery capsule", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def plan_resume(self, req: PlanSelectorInput, ctx: TaskContext) -> PlanResumeOutput:
        from .plan_engine import run_plan_resume

        return run_plan_resume(ctx, req)

    @task(cli=("plan", "archive"), summary="Verify and archive a completed top-level plan into workflow.archived://", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.CONDITIONAL)
    def plan_archive(self, req: PlanArchiveInput, ctx: TaskContext) -> PlanArchiveOutput:
        from .plan_engine import run_plan_archive

        return run_plan_archive(ctx, req)

    @task(cli=("plan", "search"), summary="Search active and archived plans by keyword", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def plan_search(self, req: PlanSearchInput, ctx: TaskContext) -> PlanSearchOutput:
        from .plan_engine import run_plan_search

        return run_plan_search(ctx, req)


class RoadmapTaskGroup(TaskGroup):
    """Manage long-term roadmap proposals under workflow.roadmap://."""

    @task(cli=("roadmap", "list"), summary="List roadmap proposal files", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def roadmap_list(self, ctx: TaskContext) -> RoadmapListOutput:
        from .backlog import run_roadmap_list

        return run_roadmap_list(ctx)

    @task(cli=("roadmap", "promote"), summary="Promote a roadmap proposal into an active plan", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def roadmap_promote(self, req: RoadmapPromoteInput, ctx: TaskContext) -> RoadmapPromoteOutput:
        from .backlog import run_roadmap_promote

        return run_roadmap_promote(ctx, req)


class TodoTaskGroup(TaskGroup):
    """Manage lightweight TODO-XX items in workflow.roadmap://TODO.md."""

    @task(cli=("todo", "add"), summary="Append a monotonically numbered TODO-XX entry", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def todo_add(self, req: TodoAddInput, ctx: TaskContext) -> TodoAddOutput:
        from .backlog import run_todo_add

        return run_todo_add(ctx, req)

    @task(cli=("todo", "list"), summary="List open or all TODO-XX entries", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def todo_list(self, req: TodoListInput, ctx: TaskContext) -> TodoListOutput:
        from .backlog import run_todo_list

        return run_todo_list(ctx, req)

    @task(cli=("todo", "promote"), summary="Promote TODO-XX item(s) into a new or active plan", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def todo_promote(self, req: TodoPromoteInput, ctx: TaskContext) -> TodoPromoteOutput:
        from .backlog import run_todo_promote

        return run_todo_promote(ctx, req)


class QueueTaskGroup(TaskGroup):
    """Optional zero-footprint task queue backed by workflow.roadmap://QUEUE.md."""

    @task(cli=("queue", "list"), summary="List queued tasks without creating QUEUE.md", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def queue_list(self, ctx: TaskContext) -> QueueStateOutput:
        from .backlog import run_queue_list

        return run_queue_list(ctx)

    @task(cli=("queue", "add"), summary="Append a task to the queue tail", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def queue_add(self, req: QueueAddInput, ctx: TaskContext) -> QueueStateOutput:
        from .backlog import run_queue_add

        return run_queue_add(ctx, req)

    @task(cli=("queue", "insert"), summary="Insert a task at a 1-based queue position", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def queue_insert(self, req: QueueItemInput, ctx: TaskContext) -> QueueStateOutput:
        from .backlog import run_queue_insert

        return run_queue_insert(ctx, req)

    @task(cli=("queue", "pop"), summary="Pop the head task and delete QUEUE.md when empty", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def queue_pop(self, ctx: TaskContext) -> QueueStateOutput:
        from .backlog import run_queue_pop

        return run_queue_pop(ctx)

    @task(cli=("queue", "remove"), summary="Remove a task by 1-based index and delete QUEUE.md when empty", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def queue_remove(self, req: QueueRemoveInput, ctx: TaskContext) -> QueueStateOutput:
        from .backlog import run_queue_remove

        return run_queue_remove(ctx, req)


class WorkflowTaskGroup(TaskGroup):
    """Inspect registered workflow steps, workflows, and wiring rules."""

    @task(cli=("workflow", "list"), summary="List registered workflows, steps, and wires", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def workflow_list(self, ctx: TaskContext) -> WorkflowInspectOutput:
        from .plan_engine import run_workflow_list

        return run_workflow_list(ctx)

    @task(cli=("workflow", "show"), summary="Flatten and preview a workflow step or workflow DAG", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
    def workflow_show(self, req: WorkflowShowInput, ctx: TaskContext) -> WorkflowInspectOutput:
        from .plan_engine import run_workflow_show

        return run_workflow_show(ctx, req)
