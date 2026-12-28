@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)
# Performance Loop Pre-Flight & Strategy Charter (`code.perf-preflight`)

```markdown
code.perf-preflight checklist:
- [ ] 1. Run real commands to verify all 3 §1 readiness checks (test safety net, reproducible measurement, clean Git isolation)
- [ ] 2. Author perf_charter.md from perf_charter.tmpl.md; lock §2 3-axis strategies, test policy, and temp goal anchor with developer
- [ ] 3. Lock §3 stop conditions (>= 1 checked) and KEEP/REVERT thresholds; leave §4 unchecked - [ ]
- [ ] 4. Run @{task}("agents-workflow.plan_check") -> confirm WAITING_APPROVAL -> output card & End Turn
```

## @{num}() Three Pre-Flight Readiness Hard Gates

**NEVER skip real command verification** — collect concrete evidence via `@{locale}("agent_tool.run_command")`, @{skill}("manual-ast"), and @{skill}("standards-testing") into `perf_charter.md` (`@{path}("aw.template://perf_charter.tmpl.md")`):
1. **Automated Test Safety Net**: run target module regressions and record exact command, case count, and 100% pass rate. **NEVER launch without regression protection**.
2. **Reproducible Profiling & Benchmarking**: lock build config, warm-up, and multi-run median methodology (include `item_count` throughput for index/scan workloads). Subjective feel or single-run jitter FAILS.
3. **Clean Git Isolation**: confirm `git status --short` is clean and lock the isolated experiment branch name so any round can `REVERT` cleanly.

## @{num}() Strategy Matrix, Invariants & Temporary Anchoring

Lock all options below with the developer in `perf_charter.md` `§2`:

| Axis | Options | Selection Rule |
| :--- | :--- | :--- |
| **Exploration** | `profiling-hotspot` \| `module-deep-audit` \| `repo-wave-audit` | Profiler hotspots for specific latency/throughput targets; module audit for one core subsystem; repo waves for pre-release sweeps or long runs (`/goal`). |
| **Tooling Mode** *(Anti-Self-Loop)* | `ast-kdb-fast` (default) \| **`no-ast-kdb`** (disable `ast`/`kdb`; raw reads only) \| `hybrid-cross-check` (fast + @{if.begin}(config="agents-workflow-coding:subagents", value="off")raw spot-checks@{if.else}()1 raw spot-check track@{if.end}()) | **Prevent self-referential blind spots**: when auditing `ast`/`kdb`/indexing foundations (or unindexed patterns), prefer `no-ast-kdb` or `hybrid-cross-check`@{if.begin}(config="agents-workflow-coding:subagents", value="off") and enforce raw-read discipline@{if.else}() and encode the prohibition in scouting prompts@{if.end}(). |
| **Audit Axes & Test Policy** | **Performance** (mandatory) + optional: **Profiling instrumentation**, **Bug fixes**, **Code cleanliness**<br>Tests: `tests-readonly` (default) \| `tests-strengthen-only` (explicitly authorized: add tests / tighten assertions ONLY; **NEVER relax or delete existing valid assertions**) | **Profiling instrumentation** adds zero-overhead-when-disabled spans ONLY for measured high-cost black-box phases (NEVER instrument hot inner loops); piggybacked on Perf axis. |
| **Architecture** | `single-loop` \| @{if.begin}(config="agents-workflow-coding:subagents", value="auto")**`wave-subagent`** (5-beat Wave: profile -> 1–3 parallel blind scout subagents -> independent blind Devil's Advocate -> landing -> telemetry; `@{path}("aw.standard://BlindSubagentStandards.md")`)@{if.elif}(config="agents-workflow-coding:subagents", value="manual")**`wave-inline`** / on-demand **`wave-subagent`** (defaults to main-agent sequential inline; delegate scouting/adversarial review ONLY on explicit request or @{skill}("blind-subagent"))@{if.else}()**`wave-inline`** (main-context 5-beat Wave: profile -> sequential multi-axis scouting -> inline falsification checklist -> landing -> telemetry)@{if.end}() | `single-loop` for quick focused tuning; multi-wave for medium/long runs or multi-axis audits. |

- **Dual-Exit Invariants**: external behavior, Public APIs, and valid test assertions stay invariant. Compliant speedups & zero-overhead profiling spans take **Exit A**; candidates touching semantics, APIs, or requiring relaxed tests go straight to `deferred_audit.md` (**Exit B**, zero code edits).
- **Temp Goal Anchor (Optional; recommended for >= 2h / multi-Wave / `/goal`)**: authorizes a `<=15`-line `<!-- === YSCB_TEMP_LOOP_GOAL BEGIN/END === -->` block **after** `<!-- === YSCB_AGENTS END === -->` in host entry files on the isolated branch (NEVER edit inside managed block); MUST be removed in `code.perf-review`.
- **Stop Conditions (`§3` >= 1 checked)**: time cap, round cap, consecutive-convergence cap, or target metric.
- **`gate_perf_preflight`**: rejects (`FAIL`) if `< 3` readiness checks pass (even if launch is checked), `§3` has 0 stop conditions, `[PREFLIGHT FAILED/ABORTED]` (`[自檢未過／中止]`) is checked, or both boxes are checked; unchecked `§4` parks at `WAITING_APPROVAL`; ONLY developer-authorized `[LAUNCH AUTHORIZED]` (`[授權啟動]`) advances.

@{slot}("CODE_PERF_LOOP_GUIDES")

## @{num}() Exit Card (Mandatory End Turn)

```markdown
### 🚦 code.perf-preflight Charter Ready (Awaiting Sign-Off)
- **Artifact**: `plans/{plan_name}/perf_charter.md` (Ledger: `plan.md`; §4 awaiting sign-off)
- **Readiness**: Tests `[PASS/FAIL]` / Measurement `[PASS/FAIL]` / Clean Git `[PASS/FAIL]`
- **Charter**: Explore=`[profiling-hotspot|module-deep-audit|repo-wave-audit]` | Tools=`[ast-kdb-fast|no-ast-kdb|hybrid]` | Axes=`[Perf/Profiling/Bugs/Cleanliness]` | Arch=`[@{if.begin}(config="agents-workflow-coding:subagents", value="auto")wave-subagent|single-loop@{if.elif}(config="agents-workflow-coding:subagents", value="manual")wave-inline|wave-subagent|single-loop@{if.else}()wave-inline|single-loop@{if.end}()]` | Temp Anchor=`[On/Off]` | Stop=`[Checked]`
- **Next Action**: Authorize `[LAUNCH AUTHORIZED]` (`[授權啟動]`) to start `code.perf-run`, or select `[PREFLIGHT FAILED/ABORTED]` (`[自檢未過／中止]`)?
```
@{if.end}()
