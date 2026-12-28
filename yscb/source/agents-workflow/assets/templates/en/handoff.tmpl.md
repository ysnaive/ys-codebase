# Handoff Snapshot

> **Frozen At**: [YYYY-MM-DD HH:MM]  
> **Current Frontier Step**: [TBD: current frontier step ID, e.g., aw.discuss@init]  
> **Plan Ledger**: [plan.md](./plan.md)  

> **Burn-After-Reading**: Stores transient cross-session context. `@{task}("agents-workflow.plan_resume")` reads and deletes this file automatically—never store long-term specs exclusively here.

---

## 1. Current Progress

- **Completed Artifacts & Passed Steps**: [TBD: completed files, specs, edits, or verified facts]
- **Resolved Boundaries**: [TBD: settled/ruled-out questions and decision summaries]

---

## 2. Pending Items & Key Context

- **Incomplete Items**: [TBD: target files, unfinished sections, and pending checks]
- **Gotchas & Blockers**: [TBD: traps hit, ordering constraints, uncommitted state, or verbal agreements]
- **Compressed Context & Coordinates**: [TBD: unpersisted confirmed details and exact `path:line/section` coordinates]

---

## 3. Immediate Next Actions

- **First Resume Action**: [TBD: exact first action and verification command to run after `@{task}("agents-workflow.plan_resume")`]
