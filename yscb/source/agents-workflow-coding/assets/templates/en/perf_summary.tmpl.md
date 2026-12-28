# Performance Loop Summary & Final Acceptance

> **Date**: [YYYY-MM-DD]  
> **Plan Ledger**: [plan.md](./plan.md)  

> **Gate Contract**: `@{task}("agents-workflow.plan_check")` requires (1) 0 residual `YSCB_TEMP_LOOP_GOAL` anchors in host entry files, (2) complete §1 full regression with 0 unresolved Pending/Failed markers, (3) §2 cumulative gains & KEEP commits, and (4) exactly one developer-confirmed §4 verdict (`[ACCEPTED]` or `[REWORK REQUIRED]`).

---

## 1. Final Regression Verification

- **Temp Anchor Cleanup**: [TBD: confirm 0 `YSCB_TEMP_LOOP_GOAL` residue in host entry files, or not enabled]
- **Full Regression Command & Results**: [TBD: exact command & pass/fail counts]
- **Test Invariance Audit**: [TBD: `git diff --name-only <base>..HEAD` proving 0 `tests/` edits (or assertion-diff proof of 0 relaxed/deleted valid assertions under `tests-strengthen-only`)]
- **Isolated Branch & Diff**: [TBD: branch name, base SHA, `git diff --stat <base>..HEAD`]

---

## 2. Cumulative Quantitative Results

- **Iteration Stats**: [TBD: rounds/waves, KEEP, REVERT, rejected false positives, Exit B count]
- **Metric Comparison**: [TBD: Step 0 vs. final median (+ `item_count`), speedup, new zero-overhead profiling spans]
- **Retained KEEP Commits**: [TBD: SHA + 1-line summary per KEEP commit; or "0 KEEP"]

---

## 3. Deferred Audit (Exit B) Disposition

- **Items & Proposals**: [TBD: summarize every `DA-XX` in `deferred_audit.md` with follow-up options; or "No deferred audit items"]

---

## 4. Developer Acceptance Sign-Off

> **NEVER Self-Sign-Off**: Check exactly one verdict ONLY after explicit developer confirmation.

- [ ] `[ACCEPTED]`: Regression green, invariants intact, temp anchors removed, gains accepted (does NOT authorize branch merge or `aw.close`).
- [ ] `[REWORK REQUIRED]`: Rejected; return to complete evidence or fix gaps.
