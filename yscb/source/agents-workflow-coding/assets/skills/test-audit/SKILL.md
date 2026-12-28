@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)---
name: test-audit
description: 'Explicit @{skill}("test-audit") ONLY (NEVER auto-trigger): read-only test suite audit.'
---

# Read-Only Legacy Test Suite Audit Preset (`test-audit`)

Pure read-only test audit built on @{skill}("workflow-research") (`aw.research`), aligned with @{skill}("standards-testing"). Produces a `T-01`–`T-06` smell inventory and 1:1 subsystem consolidation/deletion map in `R{NN}_test-audit.md` — **NEVER edits or deletes test files**. Approved plans chain into `aw.revision` / `code.full` / `aw.batch`.

## @{num}() Trigger Boundaries

- **Explicit-Only (B-Strict)**: trigger ONLY on explicit @{skill}("test-audit"); NEVER auto-trigger during feature work or `code.p06`.
- **Orthogonal Skills**: @{skill}("code-audit") for production code; @{skill}("skill-audit") for skills; @{skill}("standards-testing") for daily testing and `code.p06`.

## @{num}() Three-Step Audit Flow (`aw.research`)

**MUST read** [test-smells-rubric.md](./references/test-smells-rubric.md) before scanning.

- [ ] **1. Frame (`aw.research-frame`, `§1`)**: if unspecified, confirm target `tests/` scope and shards@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false) plus review track (inline vs. batched read-only blind review via @{skill}("blind-subagent"))@{if.end}() with the developer first. Launch `@{task}("agents-workflow.plan_new") <slug> -s aw.research@test-audit --model "<Model>"` (or `@{task}("agents-workflow.plan_add") aw.research@test-audit --model "<Model>"`) and populate `§1`.
- [ ] **2. Analyze & Reverse-Verify (`aw.research-analyze`, `§2`)**: verify live production symbols via @{skill}("manual-ast") (`@{task}("ast.outline")` / `@{task}("ast.refs")`), classify every test file against `T-01`–`T-06`, write the 1:1 consolidation map (`Existing File -> Target test_<subsystem>.* -> Smell ID -> Consolidate / Method-Merge / Delete`) in `§2`, and confirm no proposed `T-03` deletion drops unique edge/negative coverage (`T-06`).
- [ ] **3. Conclude (`aw.research-conclude`, `§3`)**: summarize the health report, 1:1 map, and recommended delivery track (`aw.revision` / `code.full` / `aw.batch`) in `§3`, park at `[WAITING_APPROVAL]`, and End Turn. Approved downstream execution loads [test-smells-rubric.md](./references/test-smells-rubric.md) and @{skill}("standards-testing") directly — **do NOT re-run this audit**.

@{slot}("TEST_AUDIT_STANDARDS")

## Common Gotchas

- **NEVER edit or delete tests during `test-audit`**: 100% read-only until sign-off chains a delivery workflow.
- **NEVER map file moves alone**: explicitly flag `T-01` hollow assertions and method-level fixture duplication.
- **NEVER recommend deleting `T-03` files without checking `T-06`**: confirm canonical subsystem tests already cover any valid negative cases inside them.
@{if.end}()
