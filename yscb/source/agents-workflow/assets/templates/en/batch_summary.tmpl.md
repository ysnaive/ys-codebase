# Batch Summary

> **Created**: [YYYY-MM-DD]  
> **Plan Ledger**: [plan.md](./plan.md)  

> **Gate Criteria**: `@{task}("agents-workflow.plan_check")` verifies: (1) `plan.md` has `>= 1` completed `aw.sub-plan`; (2) if parent `deferred_issues.md` is non-empty, §2 dispositions every `DI-XX` ID; (3) §4 is checked `- [x]` after developer sign-off.

---

## 1. Sub-Plan Deliverables Summary

| Sub-Plan | Workflow Used | Final State | Deliverables & Verification Evidence |
| :--- | :--- | :---: | :--- |
| [TBD: sub_01_slug] | [TBD: workflow ID] | [TBD: CLOSED / SKIPPED (authorized override only)] | [TBD: core deliverables and passed verification summary] |

---

## 2. Deferred Issues Disposition

- **Deferred Issues Summary**: [TBD: disposition every `DI-XX` from `deferred_issues.md` with impact and recommendation (follow-up fix / log TODO / roadmap / keep as-is); state "No deferred issues" if none]

---

## 3. Overall Summary & Follow-Up

- **Goal Attainment & Cross-Sub-Plan Verification**: [TBD: attainment against `batch_blueprint.md`, global integration verification results, and follow-ups]

---

## 4. Batch Acceptance Sign-Off

> **No Self-Approval**: Present §1–§3 to the developer first; check `[x]` ONLY after explicit approval.

- [ ] Confirm all sub-plan deliverables and deferred-issue dispositions to complete batch acceptance
