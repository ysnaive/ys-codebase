# Wave 5 Blind Audit Candidates (Merged for False-Positive & Architecture Review)

> **Baseline**: `perf/sub04-v2-full-audit@7e086cc4` (`poc/wave4_after.json`, 261/261 Logical PASS)
> **Deferred (Exit B, do not re-propose)**: `DA-01`..`DA-09` (`deferred_audit.md`)

---

## A. Performance Candidates (0 — Converged!)

- **Wave 5 Blind Performance Auditor verdict**: `AUDIT_CONVERGED: 0 FINDINGS` (verified via non-profiler A/B microbenchmarks across all 10 workloads; all remaining Exit A micro-tweaks are `<1%`; all remaining major wins are already logged under `DA-04/07/08/09`).

---

## B. Bug & Test Assertion Candidates (3)

1. **`W5-BUG-01`** [P1] — `yscb/source/ast/ast_engine/store.py:1277` (`AstStore.load_body_only_context`)
   - Regression from `W4-P3`: `graph_to_link_record()` now populates `outgoing_edges=graph.outgoing_edges` and leaves `raw_edges=()`. `linker.py:937` handles both, but `store.py:1277` still iterates ONLY `for e in rec.raw_edges:`, skipping all edges on newly parsed dirty files in `body_only` and `use_non_code_fast` incremental sync!
   - Also check whether ANY other site in `ast/` still iterates `rec.raw_edges` without checking `rec.outgoing_edges`!
   - Fix: Iterate `rec.outgoing_edges or rec.raw_edges` at `store.py:1277` (and any other `raw_edges` reader) + add incremental vs full-rebuild parity test for edited/new Markdown with external links and `body_only` Tier-4 calls.

2. **`W5-BUG-02`** [P2] — `yscb/source/agents-workflow/agents_workflow/plan_engine.py:120` (`_resolve_model_label`)
   - `docs/core/foundation.md:83` and `core/execution/runtime/contracts.py:115,349,370` allowlist `YSCB_AGENT_MODEL` in `PUBLIC_ENV_ALLOWLIST` and strip `YSCB_MODEL`. `_resolve_model_label` reads `ctx.caller_env.get("YSCB_MODEL", "")`, so omitting `--model` ignores `YSCB_AGENT_MODEL` and falls back to `"Unknown"`.
   - Fix: Read `YSCB_AGENT_MODEL` (check if any test sets `YSCB_MODEL` directly on a mock `caller_env` — decide whether to read `YSCB_AGENT_MODEL` only or `YSCB_AGENT_MODEL` with fallback or check docs/tests!).

3. **`W5-BUG-03`** [P2] — `yscb/source/agents-workflow/agents_workflow/builtins_macros.py:678` (`eval_macro_path`)
   - During `dev check`, `DonorCompileOverlay` sets `mctx.donor_uri_remap`. `eval_macro_include` remaps `module://<donor>/...` and `module://@/...` to `module.source://<donor>/...`, but `eval_macro_path` calls `vfs_exists_cached(mctx.ctx, parsed_u)` on the unremapped URI, falsely reporting `Dead asset URI` for uninstalled donor modules or newly added source assets.
   - Fix: Remap `check_u` via `mctx.donor_uri_remap` before `vfs_exists_cached` (and check whether `_uri_to_posix_phys` should still resolve runtime `module://<donor>/...` or `check_u` when module is uninstalled!).

---

## C. Code Hygiene Candidates (2)

4. **`W5-H-01`** — `yscb/source/ast/ast_engine/slicer.py:164-185` ↔ `selector.py:59-80` ↔ `sdk.py:460-484`
   - 3 copies of balanced bracket-depth comma splitting (~69 lines total). `slicer.py:25` already imports `split_top_level_params` from `selector.py`.
   - Fix: Deduplicate `_split_top_level_commas` in `slicer.py` (and optionally `selector.py` reusing `sdk._split_selector_params` if clean & allowed by `dev check` import rules).

5. **`W5-H-02`** [Candidate Exit B] — `yscb/source/agents-workflow/agents_workflow/_byte_patch.py:1-68`
   - 0 production callers; only imported by isolated unit test `test_foundation_and_markdown.py:21,41-61` and listed in `docs/agents-workflow/compiler.md:13`.
   - Proposed disposition: Defer to Exit B (`DA-10`) because removing it requires deleting an existing test (`Test Assertion Invariance`).
