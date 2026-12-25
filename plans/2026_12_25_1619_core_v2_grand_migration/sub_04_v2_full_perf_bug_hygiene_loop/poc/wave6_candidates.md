# Wave 6 Blind Audit Candidates (Merged for False-Positive & Architecture Review)

> **Baseline**: `perf/sub04-v2-full-audit@7545dcfe` (`poc/wave5_after.json`, 263/263 Logical PASS)
> **Deferred (Exit B, do not re-propose)**: `DA-01`..`DA-10` (`deferred_audit.md`)

---

## A. Performance Candidates (0 — 2nd Consecutive Converged Wave!)

- **Wave 6 Blind Performance Auditor verdict**: `AUDIT_CONVERGED: 0 FINDINGS` (2nd consecutive wave with 0 Exit A performance bottlenecks; all remaining major speedups are cleanly tracked in `DA-04/07/08/09`).

---

## B. Bug & Test Assertion Candidates (4)

1. **`W6-BUG-01`** [P1] — `yscb/source/ast/ast_engine/linker.py:824-848` (`_resolve_single_edge`)
   - Wave 4 (`f884c89b`) regression: for named type imports with 3+ segments (e.g. `from a import Outer; Outer.Inner.build()` or `Cfg.field.run()`), L832 looks up ONLY `parts[1]` (`Outer.Inner`) and returns immediately, discarding `parts[2:]` and mislinking to the intermediate class/field instead of `Outer.Inner.build`!
   - Fix: Step through `parts[1:]` (resolving nested `_TYPE_KINDS` via `_lookup_member_on_type` and typed fields via `hierarchy.field_types`), returning only when the final segment resolves!

2. **`W6-BUG-02`** [P1] — `yscb/source/agents-workflow/agents_workflow/releaser.py:153-154,338-417,617-629`
   - `releaser.py:153-154` calls `_collect_vfs_files_safe(ctx, "config.local://")` which ALWAYS raises `ACCESS_DENIED` on non-core `agents-workflow` (read-isolated scheme), so `source_files` never tracks cross-module `config.local://` overrides (e.g. `yscb config set agents-workflow-coding testing off --local`, referenced by 56 `@{if.begin}(config="agents-workflow-coding:testing", ...)` macros!). Re-running `yscb aw release` falsely short-circuits as No-Op (`written=()`), leaving stale materialized skills/docs on disk!
   - Fix: Expose inspected module `config_snapshots` from `compile_workspace_bundle` (or `CompiledWorkspaceBundle`) and persist a canonical `config_fingerprint` (list of inspected `mod_id`s + hash of `(effective, schema)`) in `release_manifest.json`, revalidating via `inspect_module_config_live` inside `_try_short_circuit_release`!

3. **`W6-BUG-03`** [P2] — `yscb/source/agents-workflow/agents_workflow/dev_validator.py:139-145,177-182`
   - When multiple modules extend the same workflow `base.shared` via `MergeStrategy.EXTEND`:
     - If `origin.contributors == ("base", "demo", "extra")` (`final_owner == "extra"`), `prev_wf.chain` already contains `demo`'s steps, and L179 appends `*chain` again -> duplicate step false positive!
     - If `origin.contributors == ("base", "demo")` (`final_owner == "demo"`), L182 overwrites `prev_wf.chain` with `chain` alone, dropping `base`'s steps!
   - Fix: Check how `workflows` contributes from installed modules (`module://<other>/contributes/agents-workflow.json`) or `agg` provenance can reconstruct the base chain excluding `module_id`'s old contribution without duplicating or dropping upstream chains.

4. **`W6-BUG-04`** [P2] — `yscb/source/agents-workflow/agents_workflow/builtins_macros.py:303-312` (`eval_macro_include`)
   - Unlike `eval_macro_path` (fixed in `W5-BUG-03`), `eval_macro_include` unconditionally remaps `module://@/...` to `d_root` even when `it.source_uri` does not belong to `d_root`.
   - Fix: Guard `module://@/` remap in `eval_macro_include` with the same `it.source_uri` ownership check as `eval_macro_path` (and extract a tiny shared helper `_is_uri_under_root(uri, root)`!).

---

## C. Code Hygiene Candidates (3)

5. **`W6-H-01`** — `yscb/source/ast/ast_engine/hashing.py:143-177` ↔ `store.py:229-263` (~35L)
   - Identical 4-branch `SymbolDetail` -> dict serializer duplicated between `_detail_contract_dict` and `encode_detail_json`.
   - Fix: Extract `detail_to_dict()` in `ast_engine/models.py` (or `hashing.py`), shared by both.

6. **`W6-H-02`** — `yscb/source/ast/ast_engine/store.py:707-789` ↔ `store.py:897-967` (~70L)
   - Duplicated 22-column `__file__` row and recursive `_collect()` 22-column `symbols` row builder in `bulk_insert_fresh_files_and_symbols` vs `upsert_file_and_symbols`.
   - Fix: Extract module-private `_append_file_symbol_rows(...)` in `store.py`.

7. **`W6-H-03`** — 5 unused test imports across 4 test files (`core/tests/test_core_architecture.py:20` `typing`, `core/tests/test_launcher_audit.py:12-13` `typing`/`Optional`, `dev/tests/test_testing_kit.py:19` `SandboxSecurityError`, `ast/tests/test_l1_queries_and_cli.py:6` `Path`).
