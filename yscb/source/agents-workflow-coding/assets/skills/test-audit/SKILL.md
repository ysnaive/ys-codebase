@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)---
name: test-audit
description: Read-only 6-smell test suite audit (T-01..T-06) and 1:1 subsystem consolidation mapping in R{NN}_test-audit.md. Trigger ONLY on explicit @{skill}("test-audit"); NEVER auto-trigger.
---

# Read-Only Legacy Test Suite Audit Preset (`test-audit`)

Pure read-only test audit built on @{skill}("workflow-research") (`aw.research`), aligned with @{skill}("standards-testing"). Produces a `T-01`–`T-06` smell inventory and 1:1 subsystem consolidation/deletion map in `R{NN}_test-audit.md` — **NEVER edits or deletes test files**. Approved plans chain into `aw.revision` / `code.full` / `aw.batch`.

## @{num}() Trigger Boundaries & Pre-Flight

- **Explicit-Only (B-Strict)**: trigger ONLY on explicit @{skill}("test-audit"); NEVER auto-trigger during feature work or `code.p06`.
- **Orthogonal Skills**: @{skill}("code-audit") for production code; @{skill}("skill-audit") for skills; @{skill}("standards-testing") for daily testing and `code.p06`.
- **Pre-Flight**: if unspecified, lock target `tests/` scope@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false) and review track (inline vs. batched read-only blind review via @{skill}("blind-subagent"))@{if.end}() with the developer first, then launch `@{task}("agents-workflow.plan_new") <slug> -s aw.research@test-audit --model "<Model>"` (or `plan add aw.research@test-audit`).

## @{num}() Three-Step Audit Flow (`aw.research`)

**MUST read** [references/test-smells-rubric.md](./references/test-smells-rubric.md) before scanning.

```markdown
test-audit 3-step checklist:
- [ ] frame (§1): Confirm tests/ scope and shards@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false) + review track@{if.end}(); launch aw.research@test-audit and write §1
- [ ] analyze (§2): Inventory test files -> map 1:1 consolidation against T-01..T-06 using manual-ast -> verify no proposed T-03 deletion drops unique negative coverage (T-06)
- [ ] conclude (§3): Summarize health report, 1:1 map, and delivery track in §3; park at WAITING_APPROVAL
```

1. **Analyze & Reverse-Verify (`aw.research-analyze`)**: verify live production symbols via @{skill}("manual-ast") (`@{task}("ast.outline")` / `@{task}("ast.refs")`), classify every file against `T-01`–`T-06`, write the map (`Existing File -> Target test_<subsystem>.* -> Smell ID -> Consolidate / Method-Merge / Delete`) in `§2`, and confirm no `T-03` deletion loses unique edge/negative coverage (`T-06`).
2. **Conclude (`aw.research-conclude`)**: recommend execution track in `§3` (`aw.revision` / `code.full` / `aw.batch`; downstream execution loads `test-smells-rubric.md` and @{skill}("standards-testing") without re-running this audit), park at `[WAITING_APPROVAL]`, and End Turn.

@{slot}("TEST_AUDIT_STANDARDS")

## Gotchas

- **NEVER edit or delete tests during `test-audit`**: 100% read-only until sign-off chains a delivery workflow.
- **NEVER map file moves alone**: explicitly flag `T-01` hollow assertions and method-level fixture duplication.
- **NEVER recommend deleting `T-03` files without checking `T-06`**: confirm canonical subsystem tests already cover any valid negative cases inside them.
@{if.end}()
