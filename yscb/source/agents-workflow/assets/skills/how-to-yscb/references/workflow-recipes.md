# YSCB 2.0 Workflow Philosophy & Practical Recipes (`workflow-recipes`)

Loaded on demand by @{skill}("how-to-yscb") for **Angle A (First 5 Minutes)**, **Angle B (Workflow Selection)**, or **Angle D (Advanced Combos)**.

---

## @{num}() Core Philosophy & First 5 Minutes (Angle A)

- **Three Pillars**:
  1. **Files as SSOT**: Specs and `plan.md` ledgers live in `@{path}("aw.plans://")`@{if.begin}(module="knowledge-db") and system knowledge-base docs live in `@{path}("kdb.docs://")`@{if.end}() for zero cross-session amnesia.
  2. **Chat Throttling**: Daily work reports compact status cards so context stays on reasoning and delivery.
  3. **Zero Speculation & Root-Cause Discipline**: Clarify boundaries first, diagnose root causes on errors, and advance the `Plan x Step x Workflow` frontier via `@{task}("agents-workflow.plan_check")` gates.
- **First 5 Minutes**:
  1. **First-time setup / new machine**: Run @{skill}("how-to-config-yscb") to align role boundaries, personal `release_targets`, and module configs.
  2. **Every new session**: Start with @{skill}("context-init") to load core standards, CLI gates, and active plan outlines.

---

## @{num}() `Plan x Step x Workflow` Selection Matrix (Angle B)

| Task Intent & Scale | Mechanism / Node | Trigger / Command | Artifact & Rhythm |
| :--- | :--- | :--- | :--- |
| **Order short-term tasks (zero footprint)** | **Task Queue (`queue`)** | @{skill}("queue") | `@{task}("agents-workflow.queue_list")` etc.; auto-deletes `QUEUE.md` when empty |
| **Log micro tech debt / quick ideas** | **TODO Backlog (`todo`)** | @{skill}("todo") | Blind append to `TODO.md` (`TODO-XX`); promote via `todo promote` (`aw.todo@TODO-XX` -> `aw.todo#TODO-XX`) |
| **Long-term cross-domain vision** | **Roadmap Reserve (`roadmap`)** | @{skill}("roadmap") | `{topic}.md` in `@{path}("aw.roadmap://")`, physically moved on promote |
| **Requirement alignment / blocker triage** | **Discussion (`aw.discuss`)** | @{skill}("discuss") / @{skill}("plan") | `discuss_*.md` locking Decision Records (`DR-01..NN`) and exclusions |
| **Well-scoped single-step edit / experiment** | **Fast Revision (`aw.revision`)** | @{skill}("plan") / `@{task}("agents-workflow.plan_new") <slug> -s aw.revision` | Logs edits & verification in `revision_log.md`; passes in one step |
| **Deep research, analysis, or multi-axis audit** | **3-Step Research (`aw.research`)** | @{skill}("workflow-research") / `@{task}("agents-workflow.plan_new") <slug> -s aw.research@<topic>` | Zero production edits; 3-section free-body `R{NN}_{topic}.md` (`frame -> analyze -> conclude`) |
| **Multi-stage effort decomposition** | **2-Level Sub-Plan (`aw.sub-plan`)** | @{skill}("plan") (`aw.sub-plan@<slug>` -> `aw.sub-plan@<slug>#<NN>`) | Parent `plan.md` tracks `sub_<NN>_<slug>/plan.md` children to `CLOSED` |
| **3–10+ sub-plan autonomous batch** | **Batch Workflow (`aw.batch`)** | @{skill}("workflow-batch") / `@{task}("agents-workflow.plan_new") <slug> -s aw.batch` | Blueprint/waiver in `aw.batch-plan` -> dynamic `aw.sub-plan`s -> `aw.batch-review` |
| **Full domain delivery & closure** | **Domain Workflow + `aw.close`** | @{skill}("plan") -> @{skill}("auto") -> `aw.close` | Chains domain steps to `IDLE`, then appends `aw.close` -> `CLOSED` |

> Run `@{task}("agents-workflow.workflow_list")` and `@{task}("agents-workflow.workflow_show", detail="usage")` to inspect all registered workflows and woven `Wire`s.

---

## @{num}() Advanced Combos & Extensions (Angle D)

1. **Plan-to-Cruise (`@{skill}("plan")` -> `@{skill}("auto")`)**: Align in `aw.discuss`, then invoke @{skill}("auto") to cruise gated by `@{task}("agents-workflow.plan_check")`, auto-stopping at blockers or `[WAITING_APPROVAL]`.
2. **Cross-Session Handoff (`@{skill}("pause")` -> `@{skill}("continue")`)**: Freeze context into `handoff.md` (`PAUSED`); open a new session and run @{skill}("continue") to burn-after-reading and resume.
3. **Blocker Triage & Blind Audit (`@{skill}("discuss")` & `@{skill}("blind-subagent")`)**: Trigger @{skill}("discuss") Mode B on Two-Strike or boundary changes; use @{skill}("blind-subagent") for cold-eye review or Devil's Advocate checks.
4. **Multi-Host Sync & Custom Skills (`@{skill}("skill-creator")` / `@{skill}("skill-audit")`)**: Manage targets via `@{task}("agents-workflow.target_add")` / `target_remove` / `target_set` + `@{task}("agents-workflow.release_cmd")`; author extensions via @{skill}("skill-creator") and audit via @{skill}("skill-audit").
5. **Parallel Sessions & Side-Branch Plans**: Agents assume a single active session by default and move workspace `active_plan` freely (including into `sub_XX` children, ignoring `PAUSED`/`IDLE` plans). When running multiple parallel sessions on the same repo or opening a side-branch plan without disturbing your current focus, explicitly inform the agent so it uses `--no-active` and `-p <plan_rel>` without calling `plan set-active`.
