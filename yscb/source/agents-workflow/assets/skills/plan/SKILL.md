---
name: plan
description: "Orchestrate Plan x Step x Workflow containers, plans/ directories, and the single-frontier plan.md ledger. Trigger when: creating/continuing a plan, adjusting steps, advancing gates, or running yscb aw plan."
---

# Plan Orchestration & Execution Hub (`plan`)

Governs plan containers, `plan.md` single-frontier advancement, and status-card delivery.

## @{num}() Core Model & Container Decisions

- **Model**: `Plan` (dir under `@{path}("aw.plans://")` + `plan.md`; states `ACTIVE`/`PAUSED`/`IDLE`/`CLOSED`; `aw.sub-plan@<slug>` normalizes to `aw.sub-plan@<slug>#<NN>`, max depth 2—at frontier the engine JIT-creates an empty `IDLE` child ledger without switching `active_plan`; enter via `plan set-active <parent>/sub_<NN>_<slug>` or `-p`, then `plan add`) x `Step` (single `[/]` frontier) x `Workflow` (step chain) x `Wire` (cross-module injection). Pass the platform-declared model for the current turn to `--model` (`Unknown` if undeclared).

```markdown
plan container checklist:
- [ ] 1. Run `@{task}("agents-workflow.plan_status")` to inspect unarchived plans and active focus
- [ ] 2. Choose: continue in place (incl. IDLE, roadmap.md, or aw.todo@TODO-XX) vs. new container vs. pure-chat clarification
- [ ] 3. Before sign-off, clarify in chat or mount an exploration step (`aw.discuss@init` / research) without pre-mounting delivery workflows; once signed off, mount delivery directly (NEVER pre-mount `aw.close`)
- [ ] 4. After passing `plan check`, output a 5–10 line status card and End Turn (except during explicit @{skill}("auto"))
```

- **Continue vs. New**: Continue same-topic unarchived plans via `plan set-active` + `plan add/insert`; run `plan new` only for genuinely new topics. Persist discussions to `discuss_<topic>.md` inside the plan dir—NEVER to private IDE temp dirs.
- **Active Focus & Parallel Sessions (Opt-In)**: Assume a single active session by default—freely switch `active_plan` via `plan set-active` (including into/out of `sub_XX` children), regardless of parked `PAUSED`/`IDLE` plans. ONLY when the developer explicitly declares a parallel session or requests a side-branch plan without moving focus: create with `--no-active`, NEVER call `plan set-active`, and pass `-p <plan_rel>` on every `plan` command. Subagents MUST NOT mutate `plan.md` directly—main agent consolidates and runs gates.

@{slot}("PLAN_PREFLIGHT_CHECKS")

## @{num}() Core CLI & On-Demand References

- **Init & Schedule**: `@{task}("agents-workflow.plan_status")` | `@{task}("agents-workflow.plan_new", detail="usage")` | `@{task}("agents-workflow.plan_add", detail="usage")` | `@{task}("agents-workflow.plan_insert", detail="usage")`
- **Advance & Resume**: `@{task}("agents-workflow.plan_check", detail="usage")` (anti-tamper verification + advancement) | `@{task}("agents-workflow.plan_resume", detail="usage")`
- **`--auto` Flag**: Pass on `plan new/add/insert/check` ONLY when @{skill}("auto") is explicitly authorized; NEVER pass unprompted.
- **Authorized Close Chain**: After explicit final-closure approval, chain `plan check && plan add aw.close && plan check` on one line to reach `CLOSED`; otherwise stop at `IDLE`.
- **Catalog & Advanced CLI**: Read [workflow-catalog.md](./references/workflow-catalog.md) (or run `@{task}("agents-workflow.workflow_list")`) for all registered workflows, `search`, `archive`, and `[GATED]` `override`.
- **JIT `Guide:` / `Skills:`**: Read CLI-reported `Guide:` and `Skills:` before editing any frontier file. Initialize ONLY from CLI scaffolding or published templates—NEVER copy old `@{path}("aw.archived://")` files as templates (consult `Recent closed` summaries only for business continuity).
- **Step Manuals**: [discuss.md](./references/discuss.md) | [revision.md](./references/revision.md) | [handoff.md](./references/handoff.md) | [research.md](./references/research.md) | [batch_plan.md](./references/batch_plan.md) | [batch_review.md](./references/batch_review.md).
@{slot}("PLAN_SELECTION_HINTS")

## Common Gotchas

- **NEVER hand-edit `plan.md` checkboxes or break passed artifacts**: `plan check` enforces `ANTI_TAMPER` and rolls back the frontier on tampering (legitimate upstream backfills must stay gate-compliant).
- **NEVER run `plan override` without same-turn approval or `plan archive` unprompted** (`override` is `[GATED]` requiring `--approve=<token>` + `-m`; `archive` is `[CONDITIONAL]` requiring explicit request). **NEVER treat `IDLE` as closed and duplicate via `plan new`**.
