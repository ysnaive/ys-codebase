# Performance Experiment Log

> **Date**: [YYYY-MM-DD]  
> **Plan Ledger**: [plan.md](./plan.md)  

> **Loop Rule**: Land ONLY items passing real profiling and @{if.begin}(config="agents-workflow-coding:subagents", value="off")inline falsification@{if.else}()false-positive falsification@{if.end}(). 1 atomic commit on `KEEP`; full rollback on `REVERT` (keep insights here); zero edits for Exit B (`deferred_audit.md`). Leave §3 pending until stop triggers.

---

## 0. Step 0 Baseline & Hotspot Inventory

- **Isolated Branch & Base Commit**: [TBD: branch name, base SHA, temp goal anchor status]
- **Measurement Config**: [TBD: benchmark command, build flags, warm-up, multi-run median + `item_count`]
- **Step 0 Baseline & Top Hotspots**: [TBD: baseline metrics, workload counts, profiler hotspot ranking]

---

## 1. Iteration Summary Table

| Round | UTC Time | Type | Target Module / Symbol | Hypothesis | Metric (Before -> After) | Regression | Verdict | Commit |
| :--- | :---: | :---: | :--- | :--- | :--- | :---: | :---: | :---: |
| R01 | [TBD: HH:MM] | [TBD: Exit A / Profiling / BUG / Hygiene] | [TBD: module & symbol] | [TBD: hypothesis] | [TBD: median Before -> After] | [TBD: Passed (N/N)] | [TBD: KEEP or REVERT] | [TBD: sha or —] |

---

## 2. Per-Round / Per-Wave Detailed Notes

> Append per round/wave:
>
> ```markdown
> ### R01 / Wave 1: <title>
> - **Profile Evidence, Falsification & Changes**: hotspot evidence (@{if.begin}(config="agents-workflow-coding:subagents", value="off")inline falsification filter@{if.else}()adversarial falsification filter@{if.end}()) & compliant scope
> - **Measurements (Median + `item_count`)**: Before / After & delta
> - **Regression**: exact subsystem test command & pass count (+ targeted E2E for core foundations)
> - **Verdict Rationale**: KEEP (commit SHA) or REVERT (reason & insight)
> ```

[TBD: append per-round/wave evidence, falsification, measurements, and verdict rationale]

---

## 3. Stop Reason & Loop Closure

[TBD: triggered stop condition, total rounds/waves, KEEP/REVERT counts, and handoff to code.perf-review]
