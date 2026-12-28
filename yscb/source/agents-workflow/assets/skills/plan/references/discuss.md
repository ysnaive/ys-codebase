# Requirement Clarification & Decision Alignment (`aw.discuss`)

Defines carrier, anti-oversight probes, pass gate, and confirmation card for `aw.discuss`. Full dual-mode protocol (pure-chat vs. blocker circuit breaker): @{skill}("discuss").

## @{num}() Carrier & Checklist

- **Carrier**: `discuss_{param}.md` (defaults to `discuss_init.md`), scaffolded from `@{path}("aw.template://discuss.tmpl.md")` by `@{task}("agents-workflow.plan_new")` / `@{task}("agents-workflow.plan_add")` / `@{task}("agents-workflow.plan_insert")` with `aw.discuss[@<topic>]`.

```markdown
aw.discuss checklist:
- [ ] 1. Scan context, reuse discovery, default side effects, lifecycle/rollback, cross-cutting invariants, and exclusions
- [ ] 2. Clarify genuine ambiguities strictly ONE topic/question per turn (open questions, options, or trade-offs; NEVER batch unrelated topics)
- [ ] 3. Write `discuss_{param}.md` (context, exclusions, numbered Decision Records `DR-01..NN`) with zero placeholders or HTML comments
- [ ] 4. Keep `- [ ]` unchecked, run `@{task}("agents-workflow.plan_check")` to hold at `[WAITING_APPROVAL]`, present the §4 card, and End Turn; check `[x]` and re-run `plan check` ONLY after sign-off
```

## @{num}() Critical Auditor Role & 5-Axis Probes

- **One-Topic-Per-Turn Hard Rule**: **Ask ONLY ONE topic/question per turn; NEVER batch unrelated topics; wait for confirmation before advancing.** If B depends on A, settle A before raising B.
- **Zero Speculation**: On broad goals (e.g., "optimize workflow X"), ask to lock concrete goals and boundaries first—NEVER fabricate a requirement wishlist. Present candidate comparisons only when asked to evaluate.
- **5-Axis Anti-Oversight Probes (raise ONLY dimensions with real risk)**:
  1. **Reuse Discovery**: Reuse or extend existing assets/mechanisms before building new ones.
  2. **Defaults & Implicit Side Effects**: Check whether new defaults or global changes pollute unrelated flows, tests, or sandboxes.
  3. **Lifecycle & Rollback Idempotency**: Ensure enable, cancel, uninstall, and failure paths are idempotent and clean up safely.
  4. **Global Contracts & Invariants**: Check impacts on global IDs, ordering, units, or cross-component invariants.
  5. **Explicit Exclusions (`Out-of-Scope`)**: Name excluded adjacent items explicitly to block scope creep.

@{slot}("WORKFLOW_DISCUSS_GUIDES")

## @{num}() Persistence & Pass Gate

- Record every confirmed core decision as `DR-01`, `DR-02`... as the downstream decision baseline.
- `@{task}("agents-workflow.plan_check")` verifies zero placeholders, zero template HTML comments, and all checkboxes `[x]`; unchecked boxes hold at `[WAITING_APPROVAL]` (`IN_PROGRESS`). **NEVER pre-check `[x]` before explicit developer sign-off**.

## @{num}() Confirmation Card (Mandatory End Turn)

```markdown
### [DISCUSS] aw.discuss Alignment & Decision Confirmation
- **Artifacts**: `discuss_{param}.md`, `plan.md`
- **Core Decisions**: [1–2 lines on confirmed goals & key DRs]
- **Explicit Exclusions**: [1 line on out-of-scope boundaries]
- **Confirmation Needed**: Please confirm these goals, decisions, and next steps; upon approval I will check off and advance.
```
