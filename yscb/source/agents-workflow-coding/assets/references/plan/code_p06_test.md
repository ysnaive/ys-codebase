# Phase 06: Automated Testing & Acceptance Gate (`code.p06`)

```markdown
code.p06 checklist:
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- [ ] 1. Per standards-testing & CodeQualityStandards.md: complete new tests and run full regression on all affected subsystems (Gate 1)
- [ ] 2. Pass 4-point test hygiene check & incremental git diff lossless micro-convergence (Gate 2: zero fragments/vacuous assertions/tombstones/forwarding shells/ticket comments/residue)
- [ ] 3. Fill P06_test_plan.md §1 (100% traceability: DR-XX -> FR/EC/NFR -> ADR -> TASK-XX -> FT/ET/RT for code.full; REV-XX -> FT/ET/RT for code.iterate) and §2 (verbatim Passed log); run Pre-UX review
@{if.else}()- [ ] 1. Per CodeQualityStandards.md: pass build/static checks (0 errors) and incremental git diff micro-convergence (zero forwarding shells/ticket comments/dead code/residue)
- [ ] 2. Fill P06_test_plan.md §1 (build/manual checks) and §2 (evidence summary); run Pre-UX review
@{if.end}()
- [ ] 4. Leave §3 unchecked - [ ] -> run @{task}("agents-workflow.plan_check") to park at WAITING_APPROVAL -> output card & End Turn (aw.batch-pre-authorized intermediate sub-plans may check `[SKIPPED/WAIVED]` / `[跳過/免測]` after verification passes and continue)
```

## @{num}() Acceptance Gates & `gate_p06` Checks

- **Carrier**: `P06_test_plan.md` (`@{path}("aw.template://P06_test_plan.tmpl.md")`).
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- **Gate 1 (New Tests & Green Subsystems)**: run via `@{locale}("agent_tool.run_command")` both new category-matched tests (`FR/EC/NFR` or `REV-XX`) AND full regressions for every affected subsystem (100% Passed). On 2 consecutive identical failures or API breakage, **halt and invoke @{skill}("discuss")**.
- **Gate 2 (Hygiene & Diff Micro-Convergence)**: pass @{skill}("standards-testing")'s 4-point hygiene check and strip newly introduced `S2` 1-line shells, `S3` duplicated skeletons, `S4` deep nesting, and ticket comments from `git diff`. Do NOT pointlessly re-run identical suites solely after deploy/materialization sync.
- **`gate_p06` Four Hard Checks**:
  1. **Traceability**: `§1` MUST have >= 1 `FT/ET/RT-XX` ID covering 100% of active `P01` `FR/EC/NFR` IDs or active `code.iterate-dev` `REV-XX` IDs (`TRACEABILITY`).
  2. **Execution Log**: `§2` status column MUST have >= 1 `Passed`/`PASS` row and **0 unresolved `Pending`/`Failed`/`Fail`/`Error`** (`TEST_EXECUTION`). **MUST quote verbatim summary lines** (NEVER mentally sum counts or hide initial failures; explicitly disclose narrow re-test scope if only a subset ran post-edit).
  3. **Completion**: 0 unchecked boxes in `§1`/`§2` (`UNCHECKED_ITEM`).
  4. **Sign-Off**: unchecked `§3` `- [ ]` parks at `WAITING_APPROVAL`; checked `- [x]` **MUST carry `[PASSED]` / `[SKIPPED/WAIVED]` (or `[測試通過]` / `[跳過/免測]`) on the same line** (`UX_VERDICT`).
@{if.else}()- **Testing Disabled (`testing: off`)**: pass build/static checks and `git diff` micro-convergence; `gate_p06` waives `FT/ET/RT` and `§2 Passed` checks, enforcing `P06` structure and `§3` binary sign-off (`[PASSED]`/`[SKIPPED/WAIVED]` or `[測試通過]`/`[跳過/免測]`).
@{if.end}()

## @{num}() Pillar 3: Pre-UX Fresh-Eyes Static Review

Verify 3 hard-contract classes before requesting sign-off ((1) shallow hacks@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false) / `standards-testing` Six Invariants@{if.end}() / `CodeQualityStandards.md` red lines, (2) `P01`/`P03` or `REV-XX` gaps, (3) docstring & contract gaps; no subjective naming nitpicks; `REVIEW_STATUS: PASSED` when clean):
@{if.begin}(config="agents-workflow-coding:subagents", value="auto")
- **Routing**: prefer a **read-only blind review subagent** (`@{path}("aw.standard://BlindSubagentStandards.md")`, @{skill}("blind-subagent"); static `git status --short` / `git diff HEAD` ONLY — NEVER run tests inside reviewer) for new features/modules or cross-module changes; run inline for single-axis bug fixes.
@{if.elif}(config="agents-workflow-coding:subagents", value="manual")
- **Routing**: run inline by default; invoke @{skill}("blind-subagent") statically ONLY on explicit request or high-risk cross-module work (`@{path}("aw.standard://BlindSubagentStandards.md")`).
@{if.else}()
- **Inline Review**: inspect `git status --short` and `git diff HEAD` statically in the main window against all 3 hard-contract classes.
@{if.end}()

## @{num}() `§3` Binary Sign-Off & "Close First, Polish Later"

- **NEVER Self-Sign-Off**: default `§3` to `- [ ] Awaiting sign-off` / `- [ ] 待驗收` (**NEVER leave `[Pending]`**). On developer reply, check `- [x]` with **`[PASSED]`** (`[測試通過]`) or **`[SKIPPED/WAIVED]`** (`[跳過/免測]`) truthfully — **NEVER mislabel waived as `[PASSED]`**. Sign-off approves `code.p06` ONLY and NEVER authorizes version bumps or releases.
- **Cosmetic Follow-Up Routing**: once core logic is solid and feedback shifts to copy/layout/static tweaks, ask whether to finish `code.p07` first and append `@{task}("agents-workflow.plan_add") aw.revision` in `IDLE` (before `aw.close`).

@{slot}("CODE_P06_GUIDES")

## @{num}() Exit Checkpoint

```markdown
### 🧪 code.p06 Verification Ready (Awaiting Sign-Off)
- **Artifact**: `plans/{plan_name}/P06_test_plan.md` (Automated green / §3 awaiting sign-off; Ledger: `plan.md`)
- **Test Summary**: `[N]` unit/edge cases green, subsystem regression 100% Passed, Pre-UX review passed
- **Manual / UX Steps**: [Steps & expected outcome; or "None"]
- **Next Action**: Confirm verdict (`[PASSED]` / `[SKIPPED/WAIVED]` / rework) and whether to **append `aw.close` right after `code.p07`** (else remain `IDLE`)?
```
