@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false)
# Software Engineering Exploration & Subagent Delegation Supplement

Materializes ONLY when `agents-workflow-coding:subagents != "off"` (auto-pruned when `"off"`, while @{skill}("blind-subagent") remains available for explicit invocation).

## @{num}() Config Modes & Trigger Thresholds

- **`subagents: "auto"`**: auto-dispatches subagents at `code.p04`, `code.p05`, `code.p06`, and conditional `code.p07` per thresholds below.
- **`subagents: "manual"`**: defaults to main-agent inline execution; invoke @{skill}("blind-subagent") or implementation subagents ONLY on explicit developer request or high-risk cross-module gates.
- **Orthogonal Scope Threshold (NEVER Hardcode LOC or File-Count Limits)**:
  - **Inline Default**: single-axis local bug fixes or edits within one module / class group run inline.
  - **Delegate When**: (1) brand-new features or standalone modules, (2) structural impact across multiple modules or orthogonal classes, or (3) complex cross-subsystem defects needing unbiased root-cause attribution.

## @{num}() Three Software Delegation Archetypes

Obey `@{path}("aw.standard://BlindSubagentStandards.md")` and `@{path}("aw.standard://SubagentStandards.md")` (max **3–4 parallel** per wave):

| Phase | Archetype | Permissions & Isolation | Return & Convergence |
| :--- | :--- | :--- | :--- |
| **`code.p04` / @{skill}("auto")** | **Pre-Code Constitutional Blind Review** | **Read-only + Zero Anchoring**: pass plan dir & standard paths ONLY (no main-window rationale); forbid edits & test runs. | Audit `DR-XX`/exclusions, reuse, and `CodeQualityStandards.md` red lines; return `REVIEW_STATUS: PASSED` when clean. |
| **`code.p05` / @{skill}("auto")** | **Orthogonal Informed Implementation** | **Exclusive File Ownership**: dispatch ONLY post-contract with disjoint files; forbid repo-wide test runs or lock races. | Implement assigned code + unit tests; report changed-symbol coords if cross-module symbols shift; main agent integrates & runs full regression. |
| **`code.p06` / Cond. `code.p07`** | **Pillar 3 Fresh-Eyes Blind Review** | **Read-only + No Test Execution**: pass plan dir ONLY (no narration); static check via read-only tools + `git status --short` / `git diff HEAD`. | Report ONLY 3 hard defect classes (hacks/test invariants/quality red lines, `P01`/`P03` gaps, docstring gaps); forbid subjective naming nitpicks; return `REVIEW_STATUS: PASSED` when clean. |

## @{num}() Anti-Anchoring & Throttled Convergence

1. **Zero Rationale Leaks**: NEVER pass leading claims ("I think the bug is X" / "I did Y because Z") to blind reviewers or debuggers.
2. **Compact Receipts**: report file paths, line coords, and bulleted hard defects ONLY — NEVER dump full files or raw logs.
3. **Main-Agent Ownership**: main agent ALWAYS owns cross-module integration, full regression, and `@{task}("agents-workflow.plan_check")`.
@{if.end}()
