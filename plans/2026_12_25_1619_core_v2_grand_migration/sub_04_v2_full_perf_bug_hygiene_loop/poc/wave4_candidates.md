# Wave 4 Blind Audit Candidates (Merged for False-Positive & Architecture Review)

> **Baseline**: `perf/sub04-v2-full-audit@c4f64fac` (`poc/wave3_after.json`, 258/258 Logical PASS)
> **Deferred (Exit B, do not re-propose)**: `DA-01`..`DA-09` (`deferred_audit.md`)

---

## A. Performance Candidates (5)

1. **`W4-P1`** — `yscb/source/agents-workflow/agents_workflow/compiler.py:1076-1120` (`_verify_donor_source_matches_module_deps`)
   - `eval_macro_task` reads `module://<mod>/tasks.index.json` during baseline compile and records it in `module_text_reads` / `module_exists_probes`. `_verify_donor_source_matches_module_deps` maps it to `module.source://<mod>/tasks.index.json`, which never exists in source (forbidden by `STALE_CONTRACT_ARTIFACT`), causing 4/5 modules to fall back to full uncached compile!
   - Fix: When `donor_overlay.donor_tasks_index is not None` and `rel_path == f"{d_mod}/tasks.index.json"`, skip physical file comparison (already verified by `_is_donor_metadata_equivalent` against `donor_tasks_index`).
   - Est. impact: `03_dev_check_all_cold` -300~350ms (-15~18%).

2. **`W4-P2`** — `yscb/source/core/core/surface/bootstrap/system_access.py:517-545` (`filter_caller_diff_batch`)
   - Batch threshold `> 500` causes 393-file cold index to fall into per-file `resolve_file_path` loop; L534 calls `is_space_file_visible_to_caller` without pre-cached `cfg_root` (repeating `try_resolve_contained_subpath(yscb_root, "config")` 393×).
   - Fix: Lower batch threshold to `> 32` (`iter_raw_files`) and hoist `cfg_root` resolution with `cfg_root_resolved=True`.
   - Est. impact: `core.space.diff` -75~85%, `04_ast_cold_index` -120~180ms.

3. **`W4-P3`** — `yscb/source/ast/ast_engine/store.py:419-434` & `yscb/source/ast/ast_engine/linker.py:884-930`
   - `graph_to_link_record` spends 151.9ms copying 76,493 `RelationEdge` objects into `LinkRawEdge`; `_expand_resolved_edges` keys `call_cache` by `raw_e.source_id` instead of `enc_type` (which `_resolve_single_edge` actually uses), inflating calls 46,743 → 30,951 (-33.8%).
   - Fix: Allow `LinkFileRecord` to hold `outgoing_edges: tuple[RelationEdge, ...]` directly (SQL path keeps `raw_edges`); key `call_cache` by `(enc_type, kind, target_expr, arg_count)` and fast-path simple identifier expressions in `_resolve_single_edge`.
   - Est. impact: `04_ast_cold_index` -220~300ms (-3~4%).

4. **`W4-P4`** — `yscb/source/ast/ast_engine/grep_service.py:85-93` (`execute_space_grep`)
   - Calls `ctx.resolve_uri(str(entry.abs_path))` per file (393×, 35.8ms real / 118ms profile).
   - Fix: Cache `parent_dir -> SemanticUri` locally and construct `dir_uri.join(fname)` (fallback to single-file `resolve_uri` on failure); `ctx.vfs.read_bytes` still enforces `O_NOFOLLOW` and access checks.
   - Est. impact: `06_ast_grep_multi_warm` -30ms (-4.8%).

5. **`W4-P5`** — `yscb/source/ast/ast_engine/sync_engine.py:400,422-490` (`sync_index`)
   - Discards `ctx.spaces.scan(sp_id)` `SpaceDiffBatch.to_gen`, always issues `diff` + `ack_cursor` (6 RPCs on noop) and unconditionally queries `SELECT file_path FROM file_spaces` up front.
   - Fix: Inspect `isinstance(scan_res, SpaceDiffBatch)` to skip `diff`/`ack_cursor` when `to_gen > 0` matches `space_gen:{sp_id}` watermark; skip `ack_cursor` when `from_gen == to_gen`; defer `file_spaces` query to `from_gen == 0` branch.
   - Est. impact: `ast.catch_up_sync` noop -25~35% (-20~30ms).

---

## B. Bug & Test Assertion Candidates (4)

6. **`W4-BUG-01`** [P1] — `yscb/source/ast/ast_engine/linker.py:805-816` (`_resolve_single_edge`)
   - For `from a import Child; Child.foo()`, `b.target_file` branch runs BEFORE `b.target_ids` MRO member lookup (`_lookup_member_on_type`), causing `AMBIGUOUS` when `a.py` also defines `Other.foo` or silent wrong link to `a.py::Other.bar` instead of `Child` MRO `base.py::Base.bar`.
   - Fix: In `len(parts) >= 2`, prioritize `b.target_ids` member lookup before falling back to `b.target_file` module/namespace lookup.

7. **`W4-BUG-02`** [P1] — `yscb/source/ast/ast_engine/selector.py:251-269` (`_apply_ordinal_and_params`)
   - Applies `#ordinal` BEFORE `(param_types)` (opposite of `slicer.py:213-227` and `docs/ast/engine.md` §5): for `f(x: int)` followed by `f(x: str)`, `f(str)#1` wrongly returns `f(int)`.
   - Fix: Filter by `parsed.param_types` BEFORE applying `parsed.ordinal`.

8. **`W4-BUG-03`** [P2] — `yscb/source/dev/dev/discovery.py:124-185` (`CompiledExcludePatterns.matches`, `compile_exclude_patterns`) & `checker.py:331`
   - (1) `checker.py:331` passes `f"{rel_posix}/"` to prune `dir_only` rules like `"tests/"`, but `_split_posix_parts("tests/")` strips trailing `/` so `len(parts) == 1` skips `parts[:-1]` -> `matches("tests/")` returns `False`.
   - (2) Multi-segment `dir_only` globs like `foo/*/bar/` are placed in literal `dir_prefixes` instead of path globs -> `matches("foo/x/bar/a.py")` returns `False`.
   - Fix: Preserve `is_dir_path = rel_posix.endswith("/")` in `matches` to check all segments against dir-only rules; compile multi-segment `dir_only` patterns with glob metacharacters as path globs matching both `<pat>` and `<pat>/*`.

9. **`W4-BUG-04`** [P2] — `yscb/source/agents-workflow/agents_workflow/dev_validator.py:120-168` (`_validate_donor_workflow_contributes`)
   - Strips previously installed `wires` owned by `module_id` via `agg.provenance`, but does NOT strip previously installed `steps` or `workflows` owned by `module_id`. Renaming/deleting a step or workflow in source passes `dev check` by hitting stale installed definitions.
   - Fix: Strip `origin.final_owner == module_id` entries from `steps` and `workflows` before overlaying donor declarations.

---

## C. Code Hygiene Candidates (8)

10. **`W4-H-01`** — `yscb/source/core/tests/test_core_architecture.py` ↔ `test_launcher_audit.py` (~240-270L): Extract shared AST audit test helpers into `core/tests/_ast_audit_helpers.py`.
11. **`W4-H-02`** — `yscb/source/core/core/filesystem/vfs/scoped.py:1418-1468,1508-1573` (~40L): Extract private helpers inside `ScopedVfs.move` for control-path walk checks and post-move readonly/echo/`EXDEV` handling.
12. **`W4-H-03`** — `yscb/source/agents-workflow/agents_workflow/compiler.py:1414-1436,1468-1490` (~42L): Replace duplicated 21-field `BuiltinMacroContext(...)` construction for `s2_mctx`/`final_mctx` with `dataclasses.replace(s1_mctx, live_skills=live_skills)`.
13. **`W4-H-04`** — `yscb/source/core/core/filesystem/vfs/mount.py:989-1056` (~24L): Extract private `_vfs_inspect_mount_route_core(..., verified_hp=None)` shared by `vfs_inspect_mount_route` and `vfs_inspect_mount_route_verified`.
14. **`W4-H-05`** — `yscb/source/core/core/packaging/installer/{models.py:704-727,provider.py:862-885}` (~20L): Extract intra-package `ins_stat_verified_zip_file` in `models.py` (without expanding `installer.__all__`).
15. **`W4-H-06`** — `yscb.py:1582-1608,1872-1898` (~22L): Extract shared bootstrap CLI flag parser preamble between `_run_bootstrap_init` and `_run_bootstrap_self_update`.
16. **`W4-H-07`** — `yscb/source/ast/tests/{test_e2e_scenarios_and_extensions.py:265-285,test_l1_queries_and_cli.py:37-57}` (~18L): Share identical `_configure_*_ast_space` test helper.
17. **`W4-H-08`** — `yscb/source/core/core/surface/bootstrap/provider_adapter.py:236-238` (~4L): Inline and remove non-exported thin forwarder `extract_registered_mids_strict` (single caller L639).
