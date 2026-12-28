# Phase 04: Implementation Plan & Doc Impact (`code.p04`)

```markdown
code.p04 checklist:
- [ ] 1. Author TASK-XX steps in P04_implementation_plan.md following the P03 Bottom-Up DAG
- [ ] 2. Complete the two-tier doc impact inventory (meso docs/ + micro Public API docstrings)
- [ ] 3. (Split mode) @{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)Finalize P06_test_plan.md §1 per standards-testing with 100% traceability@{if.else}()Complete P06_test_plan.md §1 build/manual checklist@{if.end}()
- [ ] 4. Pass Pre-Code Constitutional Gate -> check §3 [x] -> run @{task}("agents-workflow.plan_check") -> output card & End Turn
```

## @{num}() Carrier & Two-Tier Doc Impact

- **Carrier**: `P04_implementation_plan.md` (`@{path}("aw.template://P04_implementation_plan.tmpl.md")`) in split mode; `P{XX}-{YY}_auto.md` `§4` in continuous mode.
- **Two-Tier Doc Impact (@{skill}("standards-docs"))**:
  - **Meso (`docs/`)**: list impacted module `README.md`, topic specs/design docs, or `DESIGN_NOTES.md` (counterintuitive trade-offs ONLY); otherwise explicitly record `No update needed` with rationale.
  - **Micro (Docstrings)**: list all new/changed Public APIs needing docstrings and Why-Driven invariant comments.

## @{num}() Left-Shifted Traceability & Checklist Lock

@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- **Load @{skill}("standards-testing")**: before finalizing split-mode `P06_test_plan.md` `§1`, verify 1:1 `test_<subsystem>.*` ownership, positive side-effect + negative exception cases, and unbroken **`DR-XX -> FR/EC/NFR -> ADR -> TASK-XX -> FT/ET/RT`**.
- **Hard Gate (`gate_p04`)**:
  1. Split mode requires `P06_test_plan.md` (`COMPANION`) covering 100% of active `P01` `FR/EC/NFR` IDs (`TRACEABILITY`).
@{if.else}()- **Hard Gate (`gate_p04`)**:
  1. Split mode requires the `P06_test_plan.md` draft (`testing: off` waives automated ID traceability).
@{if.end}()
  2. Every `P04` (or merged `§4`) box MUST be checked `- [x]`; any unchecked box keeps `plan_check` at `IN_PROGRESS` — NEVER start `code.p05` early.

## @{num}() Pre-Code Constitutional Analyze Gate

Verify 3 criteria before checking `§3` (fix specs or trigger @{skill}("discuss") on conflict):
1. **Zero `DR-XX` & Exclusion Drift**: 100% of decisions mapped; zero unauthorized `Explicitly Excluded` scope.
2. **Reuse Check**: confirm no proposed class/function reinvents an existing utility.
3. **Quality Compliance**: design satisfies `@{path}("aw.standard://CodeQualityStandards.md")` and project standards.

@{if.begin}(config="agents-workflow-coding:subagents", value="auto")
- **Blind Review**: prefer a read-only blind review subagent (`@{path}("aw.standard://BlindSubagentStandards.md")`, @{skill}("blind-subagent")) for new features/modules or cross-module changes (`REVIEW_STATUS: PASSED`); run inline for single-axis fixes.
@{if.elif}(config="agents-workflow-coding:subagents", value="manual")
- **Inline Default**: run the 3-point check inline; invoke @{skill}("blind-subagent") ONLY on explicit request or high-risk cross-module designs (`@{path}("aw.standard://BlindSubagentStandards.md")`).
@{if.else}()
- **Inline Check**: complete the 3-point compliance check in the main window and check off `§3` before `code.p05`.
@{if.end}()

@{slot}("CODE_P04_GUIDES")

## @{num}() Exit Checkpoint

After `@{task}("agents-workflow.plan_check")` passes, output ONLY this card and **End Turn**:

```markdown
### 📐 code.p04 Implementation Plan Finalized
- **Artifacts**: `plans/{plan_name}/P04_implementation_plan.md`, `P06_test_plan.md` (Ledger: `plan.md`)
- **Summary**: Impacted files `[N]` / Two-tier doc items `[N]` / Pre-Code Constitutional Gate passed
- **Next Action**: Confirm steps and doc plan — authorize `code.p05` (Task Implementation)?
```
