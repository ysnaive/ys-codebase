# Coding Lean Context Fast-Path

Load when @{skill}("auto") cruises `code.full` (including sub-plan `code.full`). Generic launch rules, 4 circuit breakers, and arrival cards follow @{skill}("auto"); this guide defines software-specific merged carriers, two-batch authoring, and gates.

## @{num}() Merged Carrier (`P{XX}-{YY}_auto.md`) & Traceability

- **Range & Split-Brain Guard (`CONFLICT`)**: merge adjacent `code.p01`–`code.p05` phases into one `P{XX}-{YY}_auto.md` (`01 <= XX < YY <= 05`, e.g., `P01-05_auto.md`); preserve prior finalized split files. **NEVER co-locate a split `P0N_*.md` and a `P{XX}-{YY}_auto.md` covering the same phase** (`plan check` rejects with `[CONFLICT]`).
- **Traceability & Standalone `P06`**: locks **`DR-XX -> FR/EC/NFR -> ADR -> TASK-XX -> FT/ET/RT`** (`REV-XX -> FT/ET/RT` for `code.iterate`). `P06_test_plan.md` is ALWAYS standalone and parks at `WAITING_APPROVAL` by default (check `[SKIPPED/WAIVED]` / `[跳過/免測]` and continue to `code.p07` ONLY when pre-authorized by `aw.batch` or explicitly waived by the developer).

## @{num}() Two-Batch JIT Template Reading & Execution Discipline

```markdown
code.full (including sub-plan) lean cruising checklist:
- [ ] 1. Explore & gather core evidence: use @{skill}("manual-ast") (`ast grep` batch + `ast find` + `ast outline`)@{if.begin}(has_skill="manual-kdb") and @{skill}("manual-kdb") (lexicon & affected managed docs)@{if.end}() to lock all impacted files, non-call refs, core logic, and 1–2 representative test files before writing specs (`<=150L`: direct read; `>150L`: `ast outline` first, then 1 multi-target `ast slice` or `<=120L` read for read-only refs — NEVER bulk-read reference files; for confirmed edit targets, read the full `outline` `Lstart-Lend` in one turn)
- [ ] 2. Batch A: read ONLY PXX-YY_auto.tmpl.md (do NOT pre-read P06 or long standards) -> write P{XX}-{YY}_auto.md immediately (real paths, "Test Strategy Category" & exact test file paths in §2, Signature-Only §3, §5 [ ]) and run Pre-Code compliance check
- [ ] 3. Implement source: fulfill P01–P03 cleanly (zero dead code, unwired fields, swallowed errors, lowered API visibility, or ticket-ID comments)
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- [ ] 4. New tests & subsystem regression: read @{skill}("standards-testing") -> inspect representative tests per §2 category -> extend existing subsystem test files with edge/negative cases first (new file ONLY for a new standalone subsystem; NEVER substitute legacy regressions for new tests) -> run full affected subsystem regressions to 100% pass
@{if.else}()- [ ] 4. Build & static check (testing=off): run build/type/static checks to 0 errors and prepare manual verification items
@{if.end}()- [ ] 5. Batch B: run Pre-UX static review -> read P06_test_plan.tmpl.md -> check [x] in merged file (Major/Critical deviations back-propagated and marked Synced / 已回寫) -> write P06_test_plan.md -> run ONE `@{task}("agents-workflow.plan_check", detail="usage")` (`--auto --model`) -> output card & End Turn
```

1. **Gather Evidence First, Then Batch A (No `P06` Pre-Read)**:
   - Complete core code and non-call ref evidence before drafting specs (NEVER write specs from filenames alone). Read **ONLY** `@{path}("aw.template://PXX-YY_auto.tmpl.md")` and immediately write `P{XX}-{YY}_auto.md` (declaring "Test Strategy Category" and exact test file paths in `§2`), skipping `code_p01..05.md`.
   - **DRY & `§3` Signature-Only**: list modified files once in `§2`; put signatures and exception contracts ONLY in `§3` (NEVER paste bodies). Run Pre-Code check against `DR-XX`, exclusions, and quality red lines (no early `CodeQualityStandards.md` pre-read)@{if.begin}(config="agents-workflow-coding:subagents", value="auto") — prefer a read-only blind review subagent per `@{path}("aw.standard://BlindSubagentStandards.md")` for new features/modules or cross-module changes; run inline for single-axis fixes@{if.else}() via structured inline self-check@{if.end}().
2. **Implementation & Verification**:
   - NEVER fake progress with dead code, unwired fields, default-value warning suppression, or lowered public visibility@{if.begin}(config="agents-workflow-coding:subagents", value="auto") (delegate orthogonal cross-module edits per `@{path}("aw.standard://SubagentStandards.md")` when warranted)@{if.end}().
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)   - **New Tests First, Full Subsystem Regression Last**: **MUST read @{skill}("standards-testing")** before touching `tests/`. Add new unit/edge/anti-regression methods per `P02` category first, then run **full regression on affected subsystems** (NEVER substitute legacy regressions or a narrow filter).
@{if.else}()   - **Testing Disabled (`testing: off`)**: pass build/static checks with 0 errors and organize critical behaviors/edges into `P06` manual items.
@{if.end}()   - **Same-Session Template Reuse**: across consecutive `sub_XX` plans without Context Compaction, reuse loaded `PXX-YY_auto`, `P06`, and `P07` template structures. **After Context Compaction (or if unread this session), MUST read the `.tmpl.md` once before authoring `P06`/`P07`** to match exact H2 headings (`SECTION_STRUCTURE`).
3. **Batch B (Pre-UX Review, Final Artifacts & Single Gate Check)**:
   - Run Pre-UX static review (zero dead code, unwired features, API breaks, or ticket comments)@{if.begin}(config="agents-workflow-coding:subagents", value="auto") — prefer a read-only blind review subagent per `@{path}("aw.standard://BlindSubagentStandards.md")` for new features/modules or cross-module changes; inline for single-axis fixes@{if.else}() inline against `git status --short` and `git diff HEAD`@{if.end}().
   - Read `@{path}("aw.template://P06_test_plan.tmpl.md")`, check `[x]` in merged `§4`/`§5` (any `Major`/`Critical` deviation MUST be back-propagated and marked **`Synced`** / **`已回寫`**), and write `P06_test_plan.md` in one shot. Default `§3` to `- [ ] Awaiting sign-off` / `- [ ] 待驗收` (**NEVER leave `[Pending]`**); ONLY for `aw.batch`-pre-authorized intermediate sub-plans or developer-waived plans may you check `- [x]` with `[SKIPPED/WAIVED]` / `[跳過/免測]` (leaving 0 unchecked boxes in `§3`) and continue to `code.p07`.
   - Run ONE `@{task}("agents-workflow.plan_check", detail="usage")` (`--auto --model`). When parked at `[WAITING_APPROVAL]`, present the @{skill}("auto") §5 status card and End Turn.
