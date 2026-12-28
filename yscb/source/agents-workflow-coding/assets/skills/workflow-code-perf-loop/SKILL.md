@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)---
name: workflow-code-perf-loop
description: Invariant performance optimization loop (code.perf-loop: pre-flight charter, single/multi-wave experiments, final regression review) under plans/. Trigger for measurable perf tuning, profiling instrumentation, or multi-axis audits under invariant semantics and Public APIs.
---

# Invariant Performance Loop Card (`code.perf-loop`)

Entry card for `code.perf-loop` (`code.perf-preflight` -> `code.perf-run` -> `code.perf-review`); container rules follow @{skill}("plan").

## Applicability

- **Use for**: evidence-driven single-hotspot tuning or @{if.begin}(config="agents-workflow-coding:subagents", value="auto")**multi-wave loops** (1–3 parallel blind scout subagents -> independent blind Devil's Advocate falsification -> main-agent landing & telemetry; see `@{path}("aw.standard://BlindSubagentStandards.md")`)@{if.elif}(config="agents-workflow-coding:subagents", value="manual")**multi-wave loops** (`wave-inline` default; delegate scouting/adversarial review to blind subagents ONLY on explicit developer request or @{skill}("blind-subagent"))@{if.else}()**multi-wave main-context loops** (`wave-inline`: sequential multi-axis scouting -> inline falsification checklist -> landing & telemetry)@{if.end}() under **invariant external behavior**, **invariant Public APIs**, and **zero relaxed valid test assertions**.
- **Excludes**: semantic changes, breaking Public API refactors, or relaxing test assertions -> use `code.full`.

## Three-Stage Guardrails

1. **`code.perf-preflight`**: verify with real commands (1) 100% green regression net, (2) reproducible low-noise measurement, (3) clean Git isolated branch. Lock in `perf_charter.md`: exploration strategy (`profiling-hotspot` / `module-deep-audit` / `repo-wave-audit`), tooling mode (`ast-kdb-fast` / **`no-ast-kdb`** anti-self-loop / `hybrid-cross-check`), audit axes (Perf + optional Profiling instrumentation / Bugs / Cleanliness), and architecture (@{if.begin}(config="agents-workflow-coding:subagents", value="auto")`wave-subagent` / `single-loop`@{if.elif}(config="agents-workflow-coding:subagents", value="manual")`wave-inline` / on-demand `wave-subagent` / `single-loop`@{if.else}()`wave-inline` / `single-loop`@{if.end}()). Start ONLY after `[LAUNCH AUTHORIZED]` (`[授權啟動]`).
2. **`code.perf-run`**: compliant speedups and zero-overhead profiling spans take **Exit A** (`experiment_log.md`: `KEEP`/`REVERT`); contract/API/test-touching candidates take **Exit B** with zero edits (`deferred_audit.md`). Long loops on isolated branches may place an optional `<=15`-line `YSCB_TEMP_LOOP_GOAL` block after the managed block in `AGENTS.md`.
3. **`code.perf-review`**: record full regression, test-invariance audit, and Exit B disposition in `perf_summary.md`; **MUST remove `YSCB_TEMP_LOOP_GOAL`** (`gate_perf_review` hard-blocks residue); await `[ACCEPTED]` (`[驗收通過]`).

## Launch & Progression

1. Launch: `@{task}("agents-workflow.plan_new") <slug> -s code.perf-loop --model "<Model>"` (or `@{task}("agents-workflow.plan_add") code.perf-loop --model "<Model>"`).
2. Read frontier `Guide:` in order (`@{path}("skill://plan/references/code_perf_preflight.md")` -> `code_perf_run.md` -> `code_perf_review.md`); verify transitions with `@{task}("agents-workflow.plan_check")`.

## Gotchas

- **NEVER start before all 3 pre-flight checks pass and charter strategies lock**: fails `PREFLIGHT_READINESS`.
- **NEVER audit a tool exclusively through itself**: for `ast`/`kdb`/indexing work, lock `no-ast-kdb` or hybrid raw spot-checks; NEVER edit `tests/` without charter authorization or leave `YSCB_TEMP_LOOP_GOAL` before review.
@{if.end}()
