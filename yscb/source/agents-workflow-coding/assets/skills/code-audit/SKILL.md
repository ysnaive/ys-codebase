---
name: code-audit
description: Read-only 5-dimension source audit (D1-D5) and S1-S6 prescriptions written to R{NN}_code-audit.md. Trigger ONLY on explicit @{skill}("code-audit"); NEVER auto-trigger.
---

# Read-Only Legacy Code Audit Preset (`code-audit`)

Pure read-only code audit built on @{skill}("workflow-research") (`aw.research`). Produces `D1-D5` diagnostics, `S1-S6` prescriptions, and delivery-track recommendations in `R{NN}_code-audit.md` — **NEVER edits production or test code**. Approved findings chain into `aw.revision` / `code.full` / `aw.batch` or close via `aw.close`.

## @{num}() Trigger Boundaries & Guardrails

- **Explicit-Only (B-Strict)**: trigger ONLY on explicit @{skill}("code-audit"); NEVER auto-intercept routine work.
- **Orthogonal Skills**: @{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)@{skill}("test-audit") for legacy tests; @{if.end}()@{skill}("skill-audit") for skills; @{skill}("plan") for feature delivery.
- **Four Anti-Overengineering Guardrails** (`@{path}("aw.standard://CodeQualityStandards.md")`): (1) 100% behavioral and error-semantics equivalence; (2) no dogmatic patterns; (3) no nano-functions or quota-filling splits (`P0=0, P1=0` MUST recommend closing as-is); (4) downstream edits NEVER leave `D1-D5`, `S1-S6`, or ticket IDs in code.

## @{num}() Three-Step Audit Flow (`aw.research`)

```markdown
code-audit 3-step checklist:
- [ ] frame (§1): Lock scope (File/Module/Project), Mode A/B, and shard list@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false) + execution track@{if.end}(); launch aw.research@code-audit and write §1
- [ ] analyze (§2): Read diagnostic-matrix.md & exploration-and-delegation.md -> AST hotspot scan & D1-D5 / S1-S6 diagnosis -> dual-verify every D2 dead-code / high-risk split via ast.refs + grep and anti-overengineering falsification
- [ ] conclude (§3): Summarize P0/P1/P2 prescriptions and delivery tracks (aw.revision / code.full / aw.batch / aw.close, or @{skill}("todo") / @{skill}("roadmap")) in §3; park at WAITING_APPROVAL
```

1. **Pre-Flight (`aw.research-frame`)**: **MUST confirm with developer first**: (1) inclusive scope (`Project ⊃ Module ⊃ File`), (2) lifecycle mode (`Mode A` breaking cleanup vs. `Mode B` public-facade compat)@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false), and (3) execution track (inline vs. batched blind subagents)@{if.end}() — NEVER guess@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false) or dispatch early@{if.end}(). Launch `@{task}("agents-workflow.plan_new") <slug> -s aw.research@code-audit --model "<Model>"` (or `plan add aw.research@code-audit`) and populate `§1`.
2. **Analyze & Falsify (`aw.research-analyze`)**: **MUST read** [diagnostic-matrix.md](./references/diagnostic-matrix.md) and [exploration-and-delegation.md](./references/exploration-and-delegation.md). Use @{skill}("manual-ast") (`@{task}("ast.outline")` / `@{task}("ast.query_nodes")`)@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false) with sharded blind review (3–4 parallel/wave for large scopes)@{if.end}() to record `D1-D5` findings and `S1-S6` prescriptions in `§2`. Every `D2` deletion or high-risk `S3`/`S6` split MUST pass **`@{task}("ast.refs")` + `@{locale}("agent_tool.grep_search")` dual verification** across production and tests (ruling out POCOs, generics, polymorphism, `[InternalsVisibleTo]`, and reflection/config refs).
3. **Conclude (`aw.research-conclude`)**: consolidate `P0/P1/P2` and recommended tracks in `§3`, park at `[WAITING_APPROVAL]`, and End Turn. Approved downstream workflows load [refactoring-playbook.md](./references/refactoring-playbook.md)@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false) and @{skill}("standards-testing")@{if.end}() directly and attach a Before/After table — **do NOT re-run this audit**.

@{slot}("CODE_AUDIT_STANDARDS")

## Gotchas

- **NEVER scan before locking scope & `Mode A/B`**: `Mode B` protects public contracts ONLY; pure internal utilities with 0 external refs still collapse directly.
- **NEVER split cohesive state machines by LOC or invent filler findings**: when `P0=0, P1=0`, recommend closing as-is.
- **NEVER edit code during `code-audit`**: 100% read-only until sign-off chains a delivery workflow.
