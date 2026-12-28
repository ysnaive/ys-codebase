@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)---
name: standards-testing
description: "Enforce automated testing invariants, 5-category test placement matrix, and P06 hygiene gate. Trigger before finalizing P06_test_plan.md, editing tests/, or running unit/integration/edge regressions."
---

# Automated Testing Invariants & Gate Standards (`standards-testing`)

Defines the Six Core Test Invariants, 5-category test placement matrix, and `code.p06` hygiene gate (`code.p06` transitions follow @{skill}("plan"); CLI rules follow @{skill}("manual-yscb-cli")).

## @{num}() Six Core Test Invariants

1. **1:1 Subsystem Ownership (`test_<subsystem>.*`)**: place new/updated cases in the matching existing `test_<subsystem>.*`. **NEVER create fragmented test files** named after a plan, bug ticket, or ad-hoc topic (e.g., `test_fix_xxx.py`) unless adding a new standalone subsystem.
2. **Real Side Effects & Positive/Negative Assertions**: **NEVER mock the target under test**, settle for `assertIsNotNone(res)` / `assertIn(rc, (0, 1))`, or wrap critical assertions in `if found:`. Every test MUST verify concrete input -> real logic -> observable side effects; core Public APIs MUST test both happy paths and negative rejection (exact exception type or non-zero error code).
3. **Real Pipeline Output Over Doc Grep**: invoke real logic, CLIs, compilers, or validators and assert on structured output. **NEVER grep static Markdown docs as a substitute for unit tests** (except dedicated doc-linter tests).
4. **Zero Tombstones & Obsolete Tests**: when refactoring or deleting an API, update or delete its legacy tests in sync. **NEVER leave tombstone tests** (e.g., `assertFalse(hasattr(cls, "old_api"))`) or tests targeting dead code.
5. **100% Sandbox Isolation & Zero Residue**: any test touching files, configs, registries, or env vars MUST run in an isolated sandbox/temp dir with cleanup in `tearDown` / `try...finally`, leaving `git status` 100% clean even on mid-test failure.
6. **Zero Reverse Cross-Layer Coupling**: lower-layer/core unit tests MUST pass standalone; **NEVER reverse-import, read, or `patch` upper-layer optional modules**.

## @{num}() Task Classification & 3-Step Placement Matrix

- **Daily 3-Step Chain**: (1) Read 1–2 existing representative test files in the target subsystem first (per `P02` or `code.p06` classification) to match fixtures, helpers, and assertion patterns -> (2) Add behavior/edge/negative tests per the matrix below (extend existing subsystem files first; do not invent redundant new files) -> (3) Run full regression on all affected subsystems to 100% Passed (**NEVER skip writing new tests by only running legacy regressions**).

| Task Category (`P02` / `code.p06`) | Test Placement & Supplement Rule |
| :--- | :--- |
| **Existing Bug Fix** | Reuse a failing existing test if one covers it; otherwise add 1 minimal regression-guard case to the existing subsystem test file. |
| **Existing Feature Extension** | Extend the existing subsystem test file (or create a subsystem-aligned file by scope) covering new behaviors and failure boundaries. |
| **New Feature / Subsystem** | **MUST** create the matching `test_<subsystem>.*` covering happy paths and critical negative boundaries. |
| **Behavior-Preserving Refactor / Perf** | Run full existing regression for equivalence, **AND add anti-regression cases to the existing subsystem file for any new internal invariants, caps, eviction, or resource-release boundaries** (waive new tests ONLY for pure moves/renames with zero logic change). |
| **Docs / Config / Prompt Assets Only** | Mark unit-test supplement waived; run structural check / compile / schema validation instead (NEVER fabricate fake tests violating Invariant 3). |

- **Legacy Suite Audit**: invoke @{skill}("test-audit") explicitly ONLY WHEN requested; NEVER auto-trigger during feature work.

## @{num}() P06 Test Hygiene Gate

Self-verify every box before marking `P06_test_plan.md` `§2` `Passed`:
- [ ] **Supplements match category**: `FT/ET` cite actual new/updated test methods; `RT` cites full subsystem regressions (do not dump all `FR/EC` onto one legacy regression).
- [ ] **Zero fragment files**: 1:1 mapping to `test_<subsystem>.*` (no `test_fix_*` or plan-named files).
- [ ] **Zero vacuous assertions**: real side effects and negative rejection verified; no filler `assertIsNotNone` or silent-pass `if found:`.
- [ ] **Zero tombstones or residue**: obsolete tests removed; `git status` clean post-run.

@{slot}("STANDARDS_TESTING_GUIDES")
@{if.end}()
