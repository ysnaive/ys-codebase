# Batch Blueprint

> **Created**: [YYYY-MM-DD]  
> **Plan Ledger**: [plan.md](./plan.md)  

> **Batch Discipline**: After sign-off, **FIRST run `@{task}("agents-workflow.plan_check")` to advance the frontier to `aw.batch-review`**, then insert sub-plans via `@{task}("agents-workflow.plan_insert") aw.sub-plan@<s1> ...`. Each sub-plan selects its own workflow and MUST pass 100% of its deliverables, gates, and verification; only intermediate manual stops are waived, converging at `aw.batch-review`.

---

## 1. Batch Goal & Scope

- **Batch Goal & Acceptance Criteria**: [TBD: overall batch objective and cross-sub-plan acceptance criteria]
- **Reuse Discovery**: [TBD: existing solutions, standards, or shared foundations confirmed for reuse]
- **Out-of-Scope**: [TBD: explicitly excluded items and scope red lines]

---

## 2. Sub-Plans & Dependency Topology

| Order | Sub-Plan Slug | Planned Workflow | Deliverable Summary | Prerequisites |
| :---: | :--- | :--- | :--- | :--- |
| 01 | [TBD: sub_slug] | [TBD: workflow ID] | [TBD: deliverables and verification focus] | [TBD: None or prerequisite slug] |

---

## 3. Batch Waiver & Triage Policy

- **Intermediate Stop Waiver**: Approving this blueprint waives per-stop manual sign-offs across intermediate `aw.sub-plan` runs during cruising (internal deliverables, gates, and real verification remain mandatory), converging at `aw.batch-review`.
- **Blocking Red Lines**: [TBD: conditions affecting downstream contracts, dependency order, or global correctness; halt immediately for triage]
- **Non-Blocking Deferral**: [TBD: localized issues not affecting downstream sub-plans; log to parent `deferred_issues.md` (`DI-XX`) and continue cruising]

---

## 4. Blueprint Approval

> **No Self-Approval**: Present §1–§3 to the developer first; check `[x]` ONLY after explicit approval.

- [ ] Confirm sub-plan breakdown, dependency topology, intermediate-stop waiver, and blocking/non-blocking triage policy
