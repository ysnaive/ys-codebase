---
name: workflow-code-iterate
description: "Run multi-round rapid iteration (code.iterate: revision_log.md to P06 to P07) under plans/. Trigger ONLY when explicitly authorized to skip upfront P01-P05 specs."
---

# Authorized High-Frequency Iteration Card (`code.iterate`)

Entry card for `code.iterate` (`code.iterate-dev` -> `code.p06` -> `code.p07` + woven gates); container rules follow @{skill}("plan").

## Applicability & Guardrails

- **Explicit Authorization Gate**: trigger ONLY when explicitly authorized by the developer to waive upfront `code.p01`–`p05` specs and `aw.revision`'s 100-LOC cap — **NEVER self-downgrade** from `code.full`.
- **Baselines & Closure**: enforce `@{path}("aw.standard://CodeQualityStandards.md")`@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false) and @{skill}("standards-testing") with real regressions every round@{if.else}() with build/static checks and manual verification every round@{if.end}() (zero `REV-XX` tags in code). Log each round under `revision_log.md` `§1`, keep `§2` unchecked across rounds, and check `§2` `- [x]` ONLY after developer confirms wrap-up to advance to `code.p06` -> `code.p07`.

## Launch & Progression

1. Launch (max 1 `code.iterate` per plan): `@{task}("agents-workflow.plan_new") <slug> -s code.iterate --model "<Model>"` (or `@{task}("agents-workflow.plan_add") code.iterate --model "<Model>"`).
2. Read `@{path}("skill://plan/references/code_iterate_dev.md")` before editing; run `@{task}("agents-workflow.plan_check")` after each round and End Turn with a concise summary.

## Common Gotchas

- **NEVER check `revision_log.md` `§2` unilaterally**: premature checking locks `code.iterate-dev`.
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- **NEVER drop any `REV-XX` from `P06` traceability**: `gate_p06` enforces 100% coverage of active iterate-owned `REV-XX` IDs.
@{if.end}()
