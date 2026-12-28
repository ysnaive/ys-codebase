@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)---
name: workflow-code-perf-loop
description: "Run invariant performance optimization loop (code.perf-loop: pre-flight charter, experiments, regression review) under plans/. Trigger for measurable perf tuning, profiling spans, or multi-axis audits under invariant semantics and Public APIs."
---

# Invariant Performance Loop Card (`code.perf-loop`)

Entry card for `code.perf-loop` (`code.perf-preflight` -> `code.perf-run` -> `code.perf-review`); container rules follow @{skill}("plan").

## Applicability & Guardrails

- **Use for**: evidence-driven single-hotspot tuning or @{if.begin}(config="agents-workflow-coding:subagents", value="auto")**multi-wave loops** (`wave-subagent`: 1–3 parallel blind scout subagents -> independent blind Devil's Advocate falsification -> main-agent landing; see `@{path}("aw.standard://BlindSubagentStandards.md")`)@{if.elif}(config="agents-workflow-coding:subagents", value="manual")**multi-wave loops** (`wave-inline` default; delegate scouting/adversarial review to blind subagents ONLY on explicit request or @{skill}("blind-subagent"))@{if.else}()**multi-wave main-context loops** (`wave-inline`: sequential multi-axis scouting -> inline falsification -> landing)@{if.end}() under **invariant external behavior**, **invariant Public APIs**, and **zero relaxed valid test assertions**.
- **Excludes**: semantic changes, breaking Public API refactors, or relaxing test assertions -> use `code.full`.
- **Stage Gates**: (1) `code.perf-preflight` verifies green tests, reproducible measurement, and clean Git branch with real commands and locks charter strategies in `perf_charter.md` before `[LAUNCH AUTHORIZED]` (`[授權啟動]`); (2) `code.perf-run` routes compliant speedups and zero-overhead profiling spans to **Exit A** (`experiment_log.md`: `KEEP`/`REVERT`) and semantic/API/test-touching candidates to **Exit B** (`deferred_audit.md`, zero edits) — if charter-authorized, long loops on isolated branches may place a `<=15`-line `YSCB_TEMP_LOOP_GOAL` block after the managed block in `AGENTS.md`; (3) `code.perf-review` runs full regression + test-invariance audit in `perf_summary.md`, **MUST remove `YSCB_TEMP_LOOP_GOAL`** (`gate_perf_review` hard-blocks residue), and awaits `[ACCEPTED]` (`[驗收通過]`).

## Launch & Progression

1. Launch: `@{task}("agents-workflow.plan_new") <slug> -s code.perf-loop --model "<Model>"` (or `@{task}("agents-workflow.plan_add") code.perf-loop --model "<Model>"`).
2. Read frontier `Guide:` in order (`@{path}("skill://plan/references/code_perf_preflight.md")` -> `@{path}("skill://plan/references/code_perf_run.md")` -> `@{path}("skill://plan/references/code_perf_review.md")`); verify transitions with `@{task}("agents-workflow.plan_check")`.

## Common Gotchas

- **NEVER start before all 3 pre-flight checks pass and charter strategies lock**: fails `PREFLIGHT_READINESS`.
- **NEVER audit a tool exclusively through itself**: for `ast`/`kdb`/indexing work, lock `no-ast-kdb` or hybrid raw spot-checks; NEVER edit `tests/` without charter authorization or leave `YSCB_TEMP_LOOP_GOAL` before review.
@{if.end}()
