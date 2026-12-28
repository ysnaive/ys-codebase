@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)
# Invariant Performance Loop Experiment Contract (`code.perf-run`)

```markdown
code.perf-run checklist:
- [ ] 1. Create isolated branch from approved perf_charter.md base; initialize experiment_log.md & deferred_audit.md (+ YSCB_TEMP_LOOP_GOAL anchor if authorized)
- [ ] 2. Run Step 0 baseline measurement (with item_count throughput) & hotspot ranking; record in experiment_log.md §0
- [ ] 3. Cruise per charter mode (5-beat Wave or single-loop): stop check -> scout & falsify -> Exit A/B triage -> edit, regress & measure -> KEEP (1 commit) or REVERT (preserve insights)
- [ ] 4. On stop trigger, write §3 stop reason & closure declaration -> run @{task}("agents-workflow.plan_check") -> code.perf-review
```

## @{num}() Dual Carriers, Temp Goal Anchor & Step 0 Baseline

- **Mandatory Pair**: `experiment_log.md` (`@{path}("aw.template://perf_experiment_log.tmpl.md")`) + `deferred_audit.md` (`@{path}("aw.template://perf_deferred_audit.tmpl.md")`; even when empty, MUST exist with `"No deferred audit items"` / `"無待審計項目"`).
- **Isolated Branch & Temp Anchor**: NEVER experiment on main branch. If charter enables temp goal anchor, append a `<=15`-line block **after** `<!-- === YSCB_AGENTS END === -->` in the host entry file (EOF if unmanaged; **NEVER edit inside managed block**):
  ```markdown
  <!-- === YSCB_TEMP_LOOP_GOAL BEGIN === -->
  ## [TEMP] Active Performance Loop Goal Anchor (MUST REMOVE in code.perf-review)
  - **Plan & Branch**: `plans/<plan>/` | isolated branch `<branch>`
  - **Locked Strategy**: Explore=`<strategy>` | Tools=`<retrieval_mode>` | Axes=`<axes>` | Arch=`<execution_mode>`
  - **Guardrails & Stop**: <constraints e.g. no-ast-kdb, test policy, per-wave regression scope>; Stop=<checked criteria>
  <!-- === YSCB_TEMP_LOOP_GOAL END === -->
  ```
- **Step 0 Baseline**: run charter benchmark (multi-run median + `item_count` such as `indexed_files`/`checked_docs` for index/scan workloads) and hotspot profile; log in `experiment_log.md` `§0`.

## @{num}() Dual-Mode Loop Execution Discipline

Enforce `@{path}("aw.standard://CodeQualityStandards.md")` and @{skill}("standards-testing") throughout; strictly obey charter tooling mode (`ast-kdb-fast` -> @{skill}("manual-ast"); `no-ast-kdb` -> **NEVER invoke `ast`/`kdb`**, use directory listing & raw file reads ONLY).

### @{num}() Multi-Wave 5-Beat Protocol (@{if.begin}(config="agents-workflow-coding:subagents", value="auto")`wave-subagent` — Recommended for Medium/Long Runs@{if.elif}(config="agents-workflow-coding:subagents", value="manual")`wave-inline` Default / On-Demand `wave-subagent`@{if.else}()`wave-inline` — Main-Context Mode@{if.end}())

@{if.begin}(config="agents-workflow-coding:subagents", value="auto")Every Wave runs 5 beats enforcing read-only blind auditing and zero bias per `@{path}("aw.standard://BlindSubagentStandards.md")`:
@{if.elif}(config="agents-workflow-coding:subagents", value="manual")Every Wave runs 5 beats; **defaults to main-agent sequential inline** multi-axis scouting and self-falsification, delegating to 1–3 read-only blind scout subagents + an independent blind Devil's Advocate ONLY on explicit developer request or via @{skill}("blind-subagent") (`@{path}("aw.standard://BlindSubagentStandards.md")`):
@{if.else}()Every Wave runs 5 beats directly in the main window (`wave-inline`):
@{if.end}()
1. **Baseline & Stop Pre-Check**: check all `perf_charter.md` `§3` stop conditions; reuse the prior wave's post-wave telemetry as baseline (Wave 1 uses Step 0).
2. **Multi-Axis Scouting (1–3 Axes)**:
   - @{if.begin}(config="agents-workflow-coding:subagents", value="auto")Dispatch 1–3 parallel read-only blind scout subagents across enabled charter axes@{if.elif}(config="agents-workflow-coding:subagents", value="manual")Scan enabled charter axes sequentially inline (or dispatch 1–3 read-only blind scouts when requested)@{if.else}()Scan enabled charter axes sequentially in the main window@{if.end}(): (1) **Performance + Profiling instrumentation**, (2) **Bug fixes**, (3) **Code cleanliness** — always passing current baseline, existing Exit B items, and prior rejections to prevent duplicates.
   - **Strategy & Anti-Loop**: scope per `profiling-hotspot` / `module-deep-audit` / `repo-wave-audit`; under `no-ast-kdb` or `hybrid-cross-check` raw tracks, **forbid `ast`/`kdb`** and require directory listing + raw file reads.
   - **Converged-Axis Pruning**: skip any axis yielding **0 valid findings for 2 consecutive waves**.
3. **False-Positive Falsification**: @{if.begin}(config="agents-workflow-coding:subagents", value="auto")hand all wave candidates to an **independent blind Devil's Advocate subagent** before editing to verify real hotspot/defect evidence, check Exit B invariance boundaries, and catch hidden side effects (global GC disable, broken lock order, swallowed errors).@{if.elif}(config="agents-workflow-coding:subagents", value="manual")run inline adversarial self-review (or delegate to an independent blind Devil's Advocate when requested) before editing to verify real evidence, Exit B boundaries, and hidden side effects (global GC disable, broken lock order, swallowed errors).@{if.else}()challenge every candidate inline against 3 checks before editing: (1) backed by measured hotspot/spec evidence, (2) preserves semantics/API/assertions (else Exit B), (3) zero hidden side effects (global GC disable, broken lock order, swallowed errors, micro-over-optimization).@{if.end}()
4. **Dual-Exit Triage & Atomic Commits**:
   - Divert semantics/API/test-relaxation candidates straight to **Exit B** (`deferred_audit.md`, zero code edits). Land compliant **Exit A** items one by one with targeted regression: 1 atomic commit on `KEEP` if thresholds pass, else full `REVERT` while keeping failure insights in `experiment_log.md`.
   - **Profiling instrumentation**: add zero-overhead-when-disabled spans ONLY for measured high-cost black-box phases (NEVER hot inner loops); `KEEP` criterion = **"exposes observable sub-phases + zero non-profiling regression + 100% pass"** (type `Profiling`).
5. **Post-Wave Telemetry & Tiered Regression**: run post-wave multi-run median profiling (next wave's baseline) + affected Logical regressions. **Whenever a wave edits core foundations (launcher, Daemon, Watcher, IPC, locks, deployer), MUST run targeted E2E in that same wave**.

### @{num}() Lightweight Single-Hotspot Loop (`single-loop`)

1. Stop check -> lock single profiled hotspot hypothesis -> Exit A/B triage (zero edits for Exit B).
2. Compliant edit (Exit A / zero-overhead Profiling instrumentation) -> 100% regression -> multi-run median -> `KEEP` (1 atomic commit) or `REVERT` (log insights).
3. Compatible with @{skill}("auto"), host `/goal` loops, and @{skill}("pause") / @{skill}("continue").

## @{num}() `gate_perf_run` Dual-Carrier Rules

- Both `experiment_log.md` and `deferred_audit.md` MUST exist (`COMPANION`).
- `experiment_log.md` requires non-empty `§0`, >= 1 `KEEP`/`REVERT` verdict row in `§1` (or explicit all-Exit-B note), and a concrete non-placeholder `§3` stop declaration.
- Blank or `Pending`/`TBD`/in-progress `§3` returns `IN_PROGRESS`; once concrete stop reason is written, `@{task}("agents-workflow.plan_check")` advances to `code.perf-review`.

@{slot}("CODE_PERF_LOOP_GUIDES")
@{if.end}()
