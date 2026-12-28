# Performance Loop Charter

> **Date**: [YYYY-MM-DD]  
> **Plan Ledger**: [plan.md](./plan.md)  

> **Gate Contract**: `@{task}("agents-workflow.plan_check")` requires (1) all 3 §1 checks verified & checked `- [x]`, (2) >= 1 §3 stop condition checked `- [x]`, and (3) exactly one developer-confirmed §4 verdict (`[LAUNCH AUTHORIZED]` or `[PREFLIGHT FAILED/ABORTED]`).

---

## 1. Pre-Flight Readiness Audit

- [ ] **Automated Test Safety Net**: [TBD: regression command, case count / 100% pass rate, coverage evidence]
- [ ] **Reproducible Profiling & Benchmarking**: [TBD: benchmark command, build config, multi-run median method, `item_count` tracking]
- [ ] **Clean Git Isolation**: [TBD: base branch, clean `git status --short` proof, target isolated branch name]

---

## 2. Scope, Strategy & Invariant Boundaries

- **In-Scope**: [TBD: target modules, paths, symbols, target metrics]
- **Out-of-Scope**: [TBD: forbidden modules, external deps, excluded areas]
- **Exploration Strategy**: [TBD: `profiling-hotspot` / `module-deep-audit` / `repo-wave-audit`]
- **Tooling Mode (Anti-Self-Loop)**: [TBD: `ast-kdb-fast` / `no-ast-kdb` (disable `ast`/`kdb`; raw-read only) / `hybrid-cross-check`]
- **Audit Dimensions**: [TBD: mandatory `Performance`; optional `Profiling instrumentation` / `Bug fixes` / `Code cleanliness`]
- **Execution Architecture**: [TBD: @{if.begin}(config="agents-workflow-coding:subagents", value="auto")`wave-subagent` (5-beat Wave: profile -> 1–3 blind scout subagents -> blind Devil's Advocate -> landing -> telemetry) / `single-loop`@{if.elif}(config="agents-workflow-coding:subagents", value="manual")`wave-inline` (default main-agent sequential inline) / on-demand `wave-subagent` (explicit request or `blind-subagent`) / `single-loop`@{if.else}()`wave-inline` (main-context 5-beat Wave: profile -> sequential scouting -> inline falsification -> landing -> telemetry) / `single-loop`@{if.end}()]
- **Test Policy**: [TBD: `tests-readonly` (default; `tests/` untouched) / `tests-strengthen-only` (authorized multi-axis: add tests or tighten assertions ONLY; NEVER relax/delete valid assertions)]
- **Temp Goal Anchor (Optional)**: [TBD: Enabled (`YSCB_TEMP_LOOP_GOAL` after `YSCB_AGENTS END` on isolated branch; MUST remove in `code.perf-review`) / Disabled]
- **Invariants & Dual Exits**: invariant external behavior, Public APIs, and valid test assertions. **Exit A** = compliant internal speedups, authorized fixes, or zero-overhead profiling spans; **Exit B** = zero code edits, log immediately in `deferred_audit.md`.

---

## 3. Stop Conditions & KEEP/REVERT Thresholds

> Check >= 1 stop condition; hitting any checked condition closes the loop.

- [ ] **Time Cap**: [TBD: e.g., 60 min; or "Disabled"]
- [ ] **Round Cap**: [TBD: e.g., 10 rounds; or "Disabled"]
- [ ] **Consecutive Convergence Stop**: [TBD: N consecutive REVERT/empty rounds or waves (axes with 2 empty waves prune early); or "Disabled"]
- [ ] **Target Metric Stop**: [TBD: e.g., P50 <= 12ms; or "Disabled"]

- **KEEP / REVERT Thresholds**: [TBD: speedup floor, profiling threshold ("exposes black-box + zero non-profiling regression"), 100% pass requirement, complexity cap]
- **Build & Profiler Params (Optional)**: [TBD: flags, warm-up, sample counts; or "None"]

---

## 4. Developer Launch Sign-Off

> **NEVER Self-Sign-Off**: Check exactly one verdict ONLY after explicit developer confirmation.

- [ ] `[LAUNCH AUTHORIZED]`: §1 checks pass and §2–§3 charter confirmed; authorize isolated branch & `code.perf-run`.
- [ ] `[PREFLIGHT FAILED/ABORTED]`: Pre-flight failed or aborted; do NOT launch `code.perf-run`.
