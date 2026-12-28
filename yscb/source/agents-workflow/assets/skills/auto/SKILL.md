---
name: auto
description: Autonomously cruise steps and sub-plans of a confirmed plan until a stop gate or completion. Trigger ONLY on explicit @{skill}("auto"); NEVER auto-trigger.
---

# Autonomous Continuous Cruising Engine (`auto`)

Continuously advances decision-confirmed tasks along `plan.md` (and authorized `aw.sub-plan` entries) in one authorized turn until a machine stop gate or completion. Ledger/gate rules follow @{skill}("plan").

## @{num}() Entry Modes & `--auto` Discipline

- **Precondition**: Start ONLY on explicit @{skill}("auto") when requirements and exclusions are confirmed (if unclear, align via @{skill}("discuss") and End Turn first; to resume only, use @{skill}("continue")).
- **`--auto` & Parallel Focus**: Pass `--auto` on **every** `plan new/add/insert/check` while cruising; NEVER pass without authorization. Assume a single active session by default (freely switch `active_plan` into/out of `sub_XX` children); ONLY when explicitly cruising a parallel or side-branch plan alongside another session, create with `--no-active`, leave `active_plan` untouched, and pass `-p <plan_rel>` on every command.

| Entry State | First Action (ALL with `--auto`) | Cruising & Stop Boundary |
| :--- | :--- | :--- |
| **1. No active plan**<br>*(Clear request or chat just approved)* | `plan new <slug> -s <workflow> --auto --model "<Model>"` per @{skill}("plan") (mount delivery directly + record confirmed decisions) | Follow CLI `Output`/`Guide`/`Skills` and §4 domain manual until stop gate |
| **2. Held at upfront decision**<br>*(e.g., `aw.discuss` `[WAITING_APPROVAL]`)* | If approved, record DRs, check `[x]`, run `plan check --auto`, then `plan add <workflow> --auto` (NEVER start unapproved) | Cruise delivery workflow until stop gate |
| **3. Mid-delivery step** | Run `plan check --auto` to lock frontier & existing artifacts | Preserve passed artifacts; advance per `Guide:` and §4 |
| **4. Signed-off `aw.batch` blueprint** | Verify `batch_blueprint.md` passed, then enter `aw.sub-plan` sequentially with `--auto` | Apply §2 Rule 4 waiver; converge at `aw.batch-review` |
| **5. Single-step / research**<br>*(e.g., `aw.revision`, `aw.research`)* | Mount via `plan new`/`add` with `--auto` and execute per `Guide:` | `aw.research` stops at conclusion; NEVER pre-append `aw.close` unprompted |

## @{num}() Four Circuit Breakers & Zero Fake-Stop Rules

1. **Zero Speculation**: On ambiguous specs or undefined boundaries, halt and ask immediately.
2. **Two-Strike & Scope Creep (-> @{skill}("discuss"))**: After 2 consecutive failures on the same issue or touching unauthorized scope/contracts, switch to @{skill}("discuss") Mode B immediately.
3. **Zero Fake Stops & Human Sign-Off**: Stop and End Turn ONLY when `@{task}("agents-workflow.plan_check")` (with `--auto`) returns `[WAITING_APPROVAL]`/`[PAUSED]`/`IDLE`/`CLOSED`. NEVER invent pauses, run `@{task}("agents-workflow.plan_archive")` unprompted, or self-check approval boxes (EXCEPT intermediate sub-plans under a signed-off `aw.batch` blueprint per Rule 4, or explicit developer acceptance waiver, marked per §4 domain manual).
4. **Cross-`aw.sub-plan` Stop & `aw.batch` Exception**: Multi-sub-plan cruising hard-stops on any `[WAITING_APPROVAL]` by default. ONLY under signed-off `batch_blueprint.md` (`aw.batch`) may intermediate sub-plans waive manual stops (100% of deliverables, gates, and real verification remain mandatory); triage anomalies into Blocking (-> @{skill}("discuss")) vs. Non-Blocking (log `DI-XX` in `deferred_issues.md` and continue; see `@{path}("skill://plan/references/batch_plan.md")`).

## @{num}() Cruising Checklist

```markdown
auto cruising checklist:
- [ ] 1. Run `@{task}("agents-workflow.plan_status")`, execute §1 entry action (with `--auto`), and read §4 domain manual
- [ ] 2. At each frontier, read CLI (`--auto`) `Guide:`/`Skills:` (or §4 authorized merged fast track), write artifacts, and run real verification
- [ ] 3. At `aw.sub-plan`, NEVER run `plan new --parent` (JIT-created `IDLE` child without switching `active_plan`); switch via `plan set-active <parent>/sub_<NN>_<slug>` (or `-p`), run `plan add <workflow> --auto`, close child via `aw.close`, then return to parent to pass
- [ ] 4. Finish with `@{task}("agents-workflow.plan_check", detail="usage")` (`--auto`, `--model`), output §5 card, and End Turn
```

## @{num}() Domain Continuous Cruising Rules

@{slot}("AUTO_DOMAIN_RULES")

## @{num}() Stop Gate Card (Mandatory End Turn)

```markdown
### [AUTO] Continuous Cruising Reached Stop Gate
- **Active Plan**: `<plan_rel>` (`plan.md`)
- **Passed Steps**: [steps passed via `plan check --auto`]
- **Stop State**: [`[WAITING_APPROVAL]` / `[PAUSED]` / `IDLE` / `CLOSED` + frontier & artifacts]
- **Action Needed**: Confirm acceptance verdict (passed / waived / revisions per domain manual) and whether to close with `aw.close` (or stay `IDLE`).
```

## Common Gotchas

- **NEVER skip plan creation after mid-chat approval**: Even when chat converges and authorizes @{skill}("auto"), first create the `plans/` container per §1 State 1 (with `--auto`) before editing files.
- **NEVER skip incremental `plan check` between steps** (except merged fast tracks explicitly authorized in §4).
