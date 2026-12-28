# Test Suite Six-Smell Rubric & Purification Playbook

`T-01`–`T-06` smell criteria and two-tier consolidation workflow for @{skill}("test-audit") and downstream purification (aligned with @{skill}("standards-testing"); verify live symbols via @{skill}("manual-ast")).

## @{num}() Six Test Smells Matrix (`T-01`–`T-06`)

| ID | Smell | Anti-Pattern Traits | Remediation Rule |
| :---: | :--- | :--- | :--- |
| **`T-01`** | **Vacuous / Lenient Assertions** | 1. Mocks the target under test.<br>2. Only asserts `assertIsNotNone(res)` or `assertIn(rc, (0, 1))`.<br>3. Wraps assertions in `if found:` so missing files silently pass. | Assert real side effects (returns, persisted files, state transitions) + negative invalid-input rejection. |
| **`T-02`** | **Fragmentation & Redundant Setup** | 1. Plan/ticket/date-named files (e.g., `test_fix_xxx.py`).<br>2. Duplicate sandbox setups across files, or dozens of single-assertion micro-tests for one API. | **1:1 file consolidation** into `test_<subsystem>.*` + **method-level cohesive merging** sharing fixtures; delete fragments. |
| **`T-03`** | **Tombstones & Dead Tests** | 1. Tombstones like `assertFalse(hasattr(cls, "old_api"))`.<br>2. Tests targeting deprecated/0-caller dead code. | Delete outright (after confirming no unique `T-06` coverage is lost) to maintain 1:1 mapping with live code. |
| **`T-04`** | **Reverse Coupling & Doc Grep** | 1. Lower-layer unit tests import or `patch` upper-layer optional modules.<br>2. Unit tests grep static Markdown docs instead of running real pipelines. | Decouple so lower-layer tests pass standalone; invoke real pipelines and assert on structured output. |
| **`T-05`** | **Workspace Pollution** | 1. Writes into real `config/` or workspace paths.<br>2. Missing sandbox isolation or cleanup skipped on assertion failure. | Isolate in sandbox/temp dir; clean up in `tearDown` / `try...finally` so `git status` stays 100% clean. |
| **`T-06`** | **Missing Negative Coverage** | 1. Happy-path only; omits invalid args, corrupt data, permission errors, timeouts.<br>2. Core Public APIs lack exception-type / error-code assertions. | Add `ET-XX` edge and negative error-interception cases for core Public APIs. |

## @{num}() Two-Tier Cohesive Purification Procedure

1. **File-Level 1:1 Map**: inventory all test files and write `Existing File -> Target test_<subsystem>.* -> Smell ID -> Keep / Merge / Delete` in `R{NN}_test-audit.md` for sign-off.
2. **Method-Level Merging**: merge fragmented single-assertion micro-tests targeting the same Public API into coherent end-to-end scenario methods (using `subTest` / labeled boundaries); deduplicate sandbox setup and assertion helpers.
3. **Zero-Residue Gate**: after deleting fragments, run full regressions via `@{locale}("agent_tool.run_command")` and verify `git status --short` is clean with equal or greater coverage.
