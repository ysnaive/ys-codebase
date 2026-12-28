---
name: workflow-code-iterate
description: Explicitly authorized high-frequency iteration workflow (code.iterate: multi-round revision_log.md -> P06 -> P07) under plans/. Trigger ONLY when the developer explicitly authorizes skipping upfront P01-P05 specs.
---

# Authorized High-Frequency Iteration Card (`code.iterate`)

Entry card for `code.iterate` (`code.iterate-dev` -> `code.p06` -> `code.p07` + woven gates); container rules follow @{skill}("plan").

## Explicit Authorization Gate

- **Trigger ONLY on explicit developer authorization** for multi-round rapid iteration (waives upfront `code.p01`–`p05` specs and `aw.revision`'s 100-LOC cap).
- **NEVER self-downgrade** from `code.full` to `code.iterate` without explicit developer authorization.

## Core Rules

1. **Per-Round `[REV-XX]` Log**: append `### [REV-XX]` to `revision_log.md` `§1` (modified files, summary, real verification — zero empty fields); keep `§2` unchecked `- [ ]` (`[WAITING_APPROVAL]`) across rounds.
2. **Quality & Verification**: enforce `@{path}("aw.standard://CodeQualityStandards.md")`@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false) and @{skill}("standards-testing") with real regressions every round@{if.else}() with build/static checks and manual verification every round@{if.end}(); NEVER leave `REV-XX` tags in code.
3. **Acceptance Closure**: check `§2` `- [x]` ONLY after developer confirms wrap-up -> `code.p06`@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false) enforces 100% active `REV-XX` test traceability@{if.else}() enforces build/manual evidence + `§3` sign-off@{if.end}() -> `code.p07` closes two-tier docs.

## Launch & Progression

1. Launch (max 1 `code.iterate` per plan): `@{task}("agents-workflow.plan_new") <slug> -s code.iterate --model "<Model>"` (or `@{task}("agents-workflow.plan_add") code.iterate --model "<Model>"`).
2. Read `@{path}("skill://plan/references/code_iterate_dev.md")` before editing; run `@{task}("agents-workflow.plan_check")` after each round and End Turn with a concise summary.

## Gotchas

- **NEVER check `revision_log.md` `§2` unilaterally**: premature checking locks `code.iterate-dev`.
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- **NEVER drop any `REV-XX` from `P06` traceability**: `gate_p06` enforces 100% coverage of active iterate-owned `REV-XX` IDs.
@{if.end}()
