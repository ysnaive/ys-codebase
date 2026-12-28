---
name: workflow-batch
description: Run autonomous batch sub-plan workflow (blueprint/waiver sign-off, dynamic sub-plan cruising, unified acceptance & deferred-issue disposition). Trigger when: splitting an effort into 3-10+ sub-plans.
---

# Autonomous Batch Sub-Plan Workflow (`aw.batch`)

Entry card for `aw.batch` (`aw.batch-plan` -> dynamic `aw.sub-plan@...` -> `aw.batch-review`); container decisions and ledger rules follow @{skill}("plan").

- **Use When**: Splitting a large effort into **3–10+ sub-plans** with one upfront blueprint/waiver sign-off, @{skill}("auto") cruising, and unified final acceptance.
- **Do Not Use When**: A single `aw.revision` or direct domain workflow suffices without sub-plan splitting.

## @{num}() Core Red Lines

1. **Sign-Off, Pass, Then Insert**: Record sub-plans, dependencies, and triage policy in `batch_blueprint.md` and pause at `[WAITING_APPROVAL]`. After sign-off, **FIRST run `@{task}("agents-workflow.plan_check")` to advance frontier to `aw.batch-review`**, THEN run `@{task}("agents-workflow.plan_insert") aw.sub-plan@<s1> ...`.
2. **Waiver Without Quality Compromise**: Each sub-plan runs its own workflow and **MUST pass 100% of its deliverables, gates, and real verification**—only intermediate manual stops are waived. Max nesting depth is 2 (NEVER add `aw.sub-plan` inside a sub-plan).
3. **Dual-Track Triage**: **Blocking** anomalies halt immediately to @{skill}("discuss"); **Non-Blocking** anomalies log to parent `deferred_issues.md` (`DI-XX`) and defer to `aw.batch-review`.
4. **Unified Final Acceptance**: After all sub-plans close, consolidate deliverables and `DI-XX` dispositions in `batch_summary.md` and pause at `[WAITING_APPROVAL]`.

## @{num}() Launch & Progression

- New plan: `@{task}("agents-workflow.plan_new") <slug> -s aw.batch --model "<Model>"` | Existing plan: `@{task}("agents-workflow.plan_add") aw.batch --model "<Model>"`
- Read `Guide:` before each anchor (`@{path}("skill://plan/references/batch_plan.md")` -> blueprint sign-off & explicit @{skill}("auto") cruising -> `@{path}("skill://plan/references/batch_review.md")`), verifying every step via `@{task}("agents-workflow.plan_check")`.

## Common Gotchas

- **NEVER enter `aw.batch-review` without inserting sub-plans first**: The gate requires `>= 1` preceding `aw.sub-plan` in `plan.md`.
- **NEVER hide blocking failures in `deferred_issues.md`**: Any issue breaking downstream contracts or baselines is Blocking and must halt.
- **NEVER nest `aw.sub-plan` inside a child sub-plan**: Engine enforces max depth 2 (`parent -> sub_XX`).
