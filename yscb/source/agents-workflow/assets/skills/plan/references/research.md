# Domain-Agnostic 3-Step Research Guide (`aw.research`)

Defines the 3-section free-body carrier (`R{NN}_{topic}.md`, template `@{path}("aw.template://RXX_research_report.tmpl.md")`), 3-step section gates, sharded blind exploration, and zero-mutation discipline for `aw.research`. Scheduling follows @{skill}("plan").

## @{num}() Zero Production Mutation & Controlled Experiments

- **Zero Production Mutation**: NEVER modify production files or persistent configs during `aw.research`. Keep throwaway prototypes, benchmarks, or fixtures strictly inside the plan's `poc/` subdirectory.
- **Controlled Experiment Exception**: Any small experiment touching workspace files requires developer approval first and isolation in `@{task}("agents-workflow.plan_insert") aw.revision@<exp>`—never edit production files inside a research step.

## @{num}() 3-Step Section Execution

Steps map 1:1 to `§1`, `§2`, `§3` of `R{NN}_{topic}.md`. Interactive research may pause after `§1` or `§2`; single-turn complete research passes `frame` and `analyze` in one `@{task}("agents-workflow.plan_check")` and holds at `conclude` `[WAITING_APPROVAL]`:

1. **`aw.research-frame` (checks `§1 Background & Objectives`)**:
   - Define thesis, goals, constraints, and evaluation dimensions; clarify ambiguities with the developer (or `plan insert aw.discuss`).
   - **Multi-Axis Sharding**: For multi-module or large-scope audits, list explicit research axes / shard plan and criteria in `§1`.
2. **`aw.research-analyze` (checks `§2 Core Analysis & Evaluation`)**:
   - **1. Broad Prior Survey**: Survey existing design docs, prior art, and workspace assets first (using injected domain guides below) before diving deep.
   - **2. Deep Empirical Analysis (Free-Form, Zero Filler)**: Focus on high-value candidates. Structure `§2` freely for the topic (prior art, mechanism dissection, static audit & prescriptions, benchmarks, or genuine trade-offs)—**NEVER** pad filler options to fill a table.
   - **Sharded Blind Exploration**: For multi-module or large-asset shards needing de-anchored inspection, dispatch read-only blind subagents in waves (`≤ 3–4/wave`, condensed summary) per `@{path}("aw.standard://BlindSubagentStandards.md")` and @{skill}("blind-subagent"), then synthesize into `§2` (degrade sequentially if unavailable).
   - **3. Reverse Falsification & Dynamic Discuss**: Stress-test conclusions against constraints, false positives, and hidden assumptions. On major direction trade-offs, run `@{task}("agents-workflow.plan_insert") aw.discuss@<topic>` before `§3`.
3. **`aw.research-conclude` (checks `§3 Conclusion & Next Steps`)**:
   - Write `§3` keeping `- [ ]` unchecked, run `@{task}("agents-workflow.plan_check")` to pause at `[WAITING_APPROVAL]`, present the §3 card, and **End Turn**.

@{slot}("RESEARCH_DOMAIN_GUIDES")

## @{num}() Conclusion Card (Mandatory End Turn)

```markdown
### [RESEARCH] R{NN}_{topic} Research Complete
- **Artifacts**: `R{NN}_{topic}.md`, `plan.md`
- **Thesis**: [1-line core question]
- **Core Conclusion**: [1–2 lines: conclusion, evidence, applicability bounds]
- **Next Steps**: [chain workflow, follow-up discuss, log TODO/roadmap, or close via `aw.close`]
- **Confirmation Needed**: Please confirm conclusions and specify the next action.
```

## @{num}() Closure & Continuation

After sign-off, update `§3`, check `- [x]`, and run `@{task}("agents-workflow.plan_check")` to pass `aw.research-conclude`. Then chain `plan add <workflow>`, log to @{skill}("roadmap") / @{skill}("todo"), or close with `@{task}("agents-workflow.plan_add") aw.close`.
