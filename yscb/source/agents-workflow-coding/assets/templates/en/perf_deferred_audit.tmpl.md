# Deferred Audit Ledger (Exit B)

> **Date**: [YYYY-MM-DD]  
> **Plan Ledger**: [plan.md](./plan.md)  

> **Exit B Rule**: NEVER edit code in-loop for candidates touching semantics, Public APIs, or requiring relaxed test assertions — log here immediately for `code.perf-review` ruling. If none, write `"No deferred audit items"`.

---

## 1. Deferred Audit Summary

| ID | Category | Target Module / Symbol | Measured Hotspot Summary | Invariant Touched | Estimated Impact |
| :--- | :--- | :--- | :--- | :--- | :--- |
| [TBD: DA-01 or "No deferred audit items"] | [TBD: Semantics / API / Test Policy / —] | [TBD: module & symbol] | [TBD: measured share & bottleneck] | [TBD: invariant] | [TBD: speedup / resource drop] |

---

## 2. Detailed Entries

> Write `"No deferred audit items"` if empty; otherwise expand each `DA-XX`:
>
> ```markdown
> ### DA-01: <title>
> - **Target Module / Symbol**: `path/to/file::symbol`
> - **Measured Evidence**: profiler stats & call frequency
> - **Invariance Rationale (Exit B)**: exact behavior / API / test contract touched
> - **Recommended Follow-Up**: `code.full` / `aw.revision` / `todo` / leave as-is
> ```

[TBD: expand `DA-01..NN`, or write "No deferred audit items"]
