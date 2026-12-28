@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)
# Performance Loop Final Regression & Review (`code.perf-review`)

```markdown
code.perf-review checklist:
- [ ] 1. Remove any YSCB_TEMP_LOOP_GOAL block from host entry files (e.g., AGENTS.md) and confirm zero residue
- [ ] 2. Run final full regression on the isolated branch (per standards-testing) and audit test invariance
- [ ] 3. Write perf_summary.md from perf_summary.tmpl.md (§1 regression & cleanup, §2 gains & KEEP commits, §3 Exit B disposition)
- [ ] 4. Leave §4 unchecked - [ ] -> run @{task}("agents-workflow.plan_check") to park at WAITING_APPROVAL -> output card & End Turn
```

## @{num}() Anchor Cleanup, Final Regression & Invariance Audit

Collect all 4 evidence items via `@{locale}("agent_tool.run_command")` into `perf_summary.md` (`@{path}("aw.template://perf_summary.tmpl.md")`):
1. **Zero Temp Anchor Residue**: remove `<!-- === YSCB_TEMP_LOOP_GOAL BEGIN/END === -->` from all host entry files (`AGENTS.md`/`CLAUDE.md`/`GEMINI.md`) and verify `git diff <base>..HEAD -- AGENTS.md` is clean (`gate_perf_review` hard-blocks `TEMP_GOAL_RESIDUAL`).
2. **100% Green Final Regression**: run the full regression suite across all relevant tracks (NOT a narrow subset) and log exact commands and pass/fail counts; any failure blocks acceptance.
3. **Test Invariance Audit** (`git diff --name-only <base>..HEAD`):
   - **`tests-readonly` (default)**: prove 0 edits under `tests/` and 0 Public API breaks.
   - **`tests-strengthen-only` (authorized multi-axis)**: ONLY new tests or tightened assertions allowed; run a negative assertion-diff scan proving **0 existing valid assertions relaxed or deleted** and 0 Public API breaks.
4. **Branch & Diff Inventory**: record isolated branch name, `git diff --stat <base>..HEAD`, and every KEEP commit; confirm clean working tree with zero scratch files or dead code.

## @{num}() Cumulative Gains & Exit B Disposition

- **Cumulative Gains (`§2`)**: summarize rounds/waves, KEEP/REVERT counts, Step 0 vs. final median (with `item_count`), new zero-overhead profiling spans, and 1 line per KEEP commit (report 0 KEEP honestly).
- **Exit B Disposition (`§3`)**: list all `deferred_audit.md` items with follow-up options (`code.full` / `code.iterate` / `aw.revision` / backlog / defer), or explicitly write `"No deferred audit items"` / `"無待審計項目"`.
- **Zero Unauthorized Branch Ops**: NEVER merge, rebase, or delete the isolated branch without explicit developer instruction.

## @{num}() `gate_perf_review` & `§4` Binary Sign-Off

- Hard-blocks (`FAIL`) on residual `YSCB_TEMP_LOOP_GOAL` (`TEMP_GOAL_RESIDUAL`), empty/failing `§1` (`Pending`/`Failed`/`Error`), or empty `§2`.
- Unchecked `§4` parks at `WAITING_APPROVAL`. After developer confirmation, check exactly ONE verdict (NEVER both or unilaterally):
  - `[ACCEPTED]` (`[驗收通過]`) -> `PASS` (completes `code.perf-loop`).
  - `[REWORK REQUIRED]` (`[退回重修]`) -> `FAIL` (return for fixes).

@{slot}("CODE_PERF_LOOP_GUIDES")

## @{num}() Exit Card (Mandatory End Turn)

```markdown
### 🏁 code.perf-review Ready (Awaiting Sign-Off)
- **Artifact**: `plans/{plan_name}/perf_summary.md` (Ledger: `plan.md`; §4 awaiting sign-off)
- **Regression & Cleanup**: `[pass count]` (invariance verified; temp anchor removed; branch: `[branch]`)
- **Cumulative Gains**: `[N]` rounds/waves (KEEP `[K]` / REVERT `[R]`), metric `[Before -> After]`
- **Exit B Items**: `[M]` item(s) (`deferred_audit.md` & §3 proposals)
- **Next Action**: Select `[ACCEPTED]` (`[驗收通過]`) or `[REWORK REQUIRED]` (`[退回重修]`), and advise on Exit B & branch disposition?
```
@{if.end}()
