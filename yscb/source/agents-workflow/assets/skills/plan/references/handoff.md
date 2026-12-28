# Context Freeze & Handoff Snapshot (`aw.handoff`)

Defines state freezing, the 5-element handoff contract, and burn-after-reading resumption for `aw.handoff`, paired with @{skill}("pause") and @{skill}("continue").

## @{num}() Carrier & Freeze Mechanism

- **Carrier**: `handoff.md` (template `@{path}("aw.template://handoff.tmpl.md")`), inserted ahead of the active frontier via `@{task}("agents-workflow.plan_insert") aw.handoff` with monotonic `#01`/`#02` keys (`aw.handoff#01`).
- **Parking in `PAUSED`**: After writing `handoff.md`, run `@{task}("agents-workflow.plan_check")`. AST verifies non-empty content with zero placeholders or HTML comments; because `aw.handoff` binds `on_resume`, passing parks the plan in `PAUSED` (without premature `[x]`) until consumed.

## @{num}() 5-Element High-Density Handoff Contract (`handoff.md`)

Enable 10-second zero-rediscovery resumption by covering all five elements objectively:

1. **Completed Progress**: Verified deliverables, sub-tasks, and disk state.
2. **Exact Breakpoint**: Exact step/file/sub-item stopped at, unfinished logic, or uncommitted state.
3. **Gotchas & Constraints**: Traps hit, environment limits, red lines, or disproven hypotheses.
4. **Compressed Context**: Unpersisted breakdowns, mapping tables, verbal agreements, and exact `file:line` coordinates—**NEVER vague summaries like "finished N analyses"**.
5. **Immediate Step 1**: Exact first file to read or command to run after resume—**NEVER "continue implementation"**.

## @{num}() Burn-After-Reading & Recovery Capsule (`@{task}("agents-workflow.plan_resume")`)

- **With `handoff.md`**: `@{task}("agents-workflow.plan_resume") [-p <plan>]` re-verifies `handoff.md`, prints it to stdout, **deletes `handoff.md`**, marks `aw.handoff` `[x]` (clearing its file binding for permanent `ANTI_TAMPER` immunity), and restores the interrupted frontier.
- **Without `handoff.md`**: Synthesizes a deterministic recovery capsule from `plan.md`, decision records, unchecked boxes, and recent audit events.

## @{num}() Red Lines

- NEVER rush unverified half-finished edits before freezing; record the clean state honestly.
- In read-only sandboxes without CLI access, read `handoff.md` manually and delete it once write access returns so it never blocks `aw.close`.
