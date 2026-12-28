---
name: dev-mod-aw-coding
description: agents-workflow-coding guardrails (tri-state subagents/dual-state testing macros, pure SDK, lock=None no-posixpath check_coding_docs, PXX-YY_auto, YSCB_TEMP_LOOP_GOAL). Trigger when: before editing or debugging yscb/source/agents-workflow-coding/ (gates, checkers, assets/, contributes/).
---

# `agents-workflow-coding` Module Development Guardrails (`dev-mod-aw-coding`)

Verify all six invariant dimensions below before modifying `yscb/source/agents-workflow-coding/`.
KB: [coding_pack_spec.md](@{path}("kdb.docs://agents-workflow/coding_pack_spec.md")) | [coding_pack.md](@{path}("kdb.docs://agents-workflow/coding_pack.md")) | [reference.md](@{path}("kdb.docs://agents-workflow/reference.md")) | [DESIGN_NOTES.md](@{path}("kdb.docs://agents-workflow/DESIGN_NOTES.md"))

## @{num}() Dual Config Switches & Four-Host Red Lines (Highest Priority)

- **Tri-State `subagents` (`"auto"` / `"manual"` / `"off"`)**: In any asset mentioning subagents or blind review (`code_auto_fastpath.md`, `workflow-code-perf-loop`, `code_perf_*`, `code-audit`, `test-audit`, `exploration-and-delegation.md`, `PLAN_SELECTION_HINTS`), NEVER assume subagents are on; branch all three states:
  ```markdown
  @{literal.begin}()@{if.begin}(config="agents-workflow-coding:subagents", value="auto")...auto-delegation...
  @{if.elif}(config="agents-workflow-coding:subagents", value="manual")...lead inline + on-demand delegation...
  @{if.else}()...lead-context inline...
  @{if.end}()@{literal.end}()
  ```
  *(Use @{literal.begin}()@{if.begin}(config="agents-workflow-coding:subagents", value="off", expect=false)...@{if.end}()@{literal.end}() for delegation-only sections/files; NEVER prune always-on `blind-subagent`.)*
- **Dual-State `testing` (`"on"` / `"off"`)**: Across `standards-testing`, `test-audit`, `workflow-code-perf-loop`, `code.p04`/`code.p06`, `aw.revision`, `code.perf-loop`, `PLAN_SELECTION_HINTS`, and `HOW_TO_YSCB_MODULES`, keep @{literal.begin}()@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)...@{if.end}()@{literal.end}() pruning and `gates.py` degradation:
  - `testing="off"` skips ONLY `P01 <-> P06` traceability, `FT/ET/RT`, and `P06 §2` logs — NEVER waives `P06 §3` developer sign-off.
  - `gate_perf_preflight` MUST fail with `FAIL [TESTING_DISABLED]` when `testing="off"`.
  - `kdb.sync-docs` and `check_coding_docs` MUST stay 100% enabled when `testing="off"`.
- **Zero Cross-Host Hardcoding**: Express tools, skills, paths, and commands via @{literal.begin}()@{locale}(...) / @{skill}(...) / @{path}(...) / @{task}(...)@{literal.end}(); wrap illustrative macros in @{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}().

## @{num}() Template Regex Coupling & Doc Sync

- **Templates ↔ `gates.py`**: Before editing `assets/templates/*.tmpl.md` H2 headings, checkboxes, or markers, check `gates.py` regexes: `P01` active `FR`/`EC`/`NFR`; `P05` `Major`/`Critical` + `已回寫`; `P06` `FT`/`ET`/`RT` + `§2` results + `§3` `[測試通過]`/`[跳過/免測]`; `iterate_revision_log` `### [REV-XX]` + `§2`; `perf_charter` `§1`/`§3`/`§4` `[授權啟動]`/`[自檢未過／中止]`; `perf_experiment_log` `§0`/`§1`/`§3`; `perf_summary` `§1`/`§2`/`§4` `[驗收通過]`/`[退回重修]`.
- **`PXX-YY_auto.tmpl.md` H2 Lock**: `gates._verify_phase_carrier` slices phases via `AW_VERIFY_MARKDOWN_REF` with `section_heading_prefix=f"{phase_num}."`; NEVER break `## 1.`–`## 5.` numbering.
- **Doc Sync**: Sync `coding_pack_spec.md`, `coding_pack.md`, `reference.md`, `DESIGN_NOTES.md`, and bundled `README.md` when gate verdicts, slots, skills, or config change.

## @{num}() Pure SDK Isolation & Dependency Red Lines

- **Zero Internal Imports**: `module_entry.py`, `gates.py`, and `doc_checkers.py` MUST NOT import `agents_workflow.*` or `knowledge_db.*`; allow ONLY `core.surface.sdk`, `yscb.agents_workflow.sdk`, `yscb.agents_workflow_coding.sdk`, and `yscb.knowledge_db.sdk`.
- **No Host Path / Env APIs**: NEVER import `posixpath`, `ntpath`, `os.path`, `pathlib.Path`, or `os.environ` (`dev check`); `doc_checkers.py` MUST keep pure-string `_norm_posix_segments`.
- **Manifest & Contributions**: `manifest.json` MUST require `knowledge-db >= 2.0.0.0`; `contributes/knowledge-db.json` is the sole registration point for the 7 `coding.*` doc types and `coding.spec_companion`.

## @{num}() Locks & Pure Read-Only Gates

- **`check_coding_docs` `lock=None`**: NEVER remove `lock=None` in `module_entry.py` (synchronous dispatch under `kdb docs check` self-deadlocks otherwise).
- **Read-Only Gates**: All 11 `gate_*` tasks are `[SAFE]` pure checks; NEVER mutate workspace or ledger files inside a gate.

## @{num}() Silent Contracts & Security Invariants

- **`P{XX}-{YY}_auto.md` Anti-Split-Brain**: `_resolve_phase_carrier` enforces `01 <= XX < YY <= 05` (invalid -> `FAIL [INVALID_CARRIER]`; overlapping split + merged -> `FAIL [CONFLICT]`); `P06` and `P07` NEVER merge.
- **`gate_perf_review` `YSCB_TEMP_LOOP_GOAL`**: Keep residual scans on `AGENTS.md`/`CLAUDE.md`/`GEMINI.md` (`FAIL [TEMP_GOAL_RESIDUAL]`) and `_PERF_ZERO_FAIL_RE` matching valid `0 failed` output.
- **`code.p06` Dual-Track & `check_coding_docs` Exclusions**: Without `code.p01` + with `code.iterate-dev`, reconcile against `REV-XX`; `check_coding_docs` MUST exclude root `README.md` and `_project/` (`WARN` default, `ERROR` under `--strict`).

## @{num}() Build, Test, and Release Order

- **Hot-Deploy `@build` Before `aw compile/release`**: Run in order: `@{task}("dev.check") agents-workflow-coding --strict` → `@{task}("dev.test") agents-workflow-coding -j 2` → `@{task}("dev.build") agents-workflow-coding` → `@{task}("core.install") agents-workflow-coding@build --force` → ONLY THEN `@{task}("agents-workflow.compile_cmd")` and `@{task}("agents-workflow.release_cmd")` (see @{skill}("manual-yscb-dev")).
- **Upstream First**: If modifying `agents-workflow` or `knowledge-db` SDK concurrently, build/install upstream `@build` before testing this module.

## Common Gotchas

- **Untested switch combos**: Verify `subagents` (`auto`/`manual`/`off`) and `testing="off"` in `test_aw_coding_gates_and_e2e.py` after editing `code_auto_fastpath.md` or `code_perf_*`.
- **`posixpath` or missing `lock=None` in `doc_checkers.py`**: Fails `dev check` isolation or deadlocks `kdb docs check`.
- **Unverified heading edits in `perf_summary.tmpl.md` / `PXX-YY_auto.tmpl.md`**: Silently breaks `AW_VERIFY_MARKDOWN_REF` `section_heading_prefix` or dual-sign-off regexes.
