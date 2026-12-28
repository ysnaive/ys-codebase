---
name: workflow-code-full
description: "Run standard end-to-end software delivery (code.full: P01-P07 specs, implementation, test gate, 2-tier doc closure) under plans/. Trigger for new features, Public API changes, cross-module refactors, or formal delivery."
---

# Standard Software Delivery Card (`code.full`)

Entry card for `code.full` (`code.p01`–`code.p07` + woven gates); container rules follow @{skill}("plan").

## Applicability & Guardrails

- **Use for**: new features, Public API changes, cross-module dependencies, or medium/large refactors. (Single-step `<=100 LOC` with 0 API/dep changes -> `aw.revision`; massive cross-module work -> `aw.sub-plan`.)
- **Ambiguous Scope**: run `aw.discuss@init` first to lock `DR-XX`, then append `code.full` in place.
- **Baselines**: follow `@{path}("aw.standard://CodeQualityStandards.md")`, @{skill}("manual-ast")@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false), @{skill}("standards-testing")@{if.end}(), and @{skill}("standards-docs"); `code.p06` parks at `[WAITING_APPROVAL]` by default.

## Launch & Progression

1. Launch per @{skill}("plan"): `@{task}("agents-workflow.plan_new") <slug> -s code.full --model "<Model>"` (or `@{task}("agents-workflow.plan_add") code.full --model "<Model>"`).
2. **Step-by-Step**: read each frontier `Guide:` reported by `@{task}("agents-workflow.plan_check")` (`code_p01`–`code_p07`) before editing.
3. **Explicit @{skill}("auto")**: hand off directly to @{skill}("auto") + `@{path}("skill://auto/references/code_auto_fastpath.md")` to cruise straight to `code.p06` (skip individual phase guides).

## Common Gotchas

- **NEVER mix `P{XX}-{YY}_auto.md` with split `P0N_*.md` for the same phase**: triggers `[CONFLICT]`.
- **NEVER declare closure before `aw.close`**: passing `code.p07` enters `IDLE`; append `aw.close` after confirming no further edits to reach `CLOSED`.
