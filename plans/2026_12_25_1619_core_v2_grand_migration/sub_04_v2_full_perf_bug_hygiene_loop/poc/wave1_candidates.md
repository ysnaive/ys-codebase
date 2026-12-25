# Wave 1 Merged Candidate Dossier (For Independent Blind False-Positive Review)

## A. Performance Candidates (P1–P10, DA-01)
- **P1 [Exit A]** CLI Fast-Path 63-module import storm (`Launcher` 440-502ms):
  - Move `_ACTIVE_CALL_TREE_ID`/`_ACTIVE_CALLER_MODULE` out of `core/execution/runtime/services.py` into `core/execution/runtime/context_vars.py` (re-export via `runtime/__init__.py`).
  - Convert `core/foundation/__init__.py` to PEP 562 lazy `__getattr__` (+ `__dir__`), updating `_ALLOWED_PEP562_FACADE_INITS` in `test_core_architecture.py:415` if needed.
  - Defer cold imports in `core/surface/cli/entrypoint.py` (`contributes`, `approval`, `help_renderer`, `progress`, `sdk`) and `core/surface/cli/index.py` (`event`, `sdk` inside `compile_tasks_index`).
- **P2 [Exit A]** Eliminate N+1 `core.space.resolve_uri` IPCs (252× in `ast.grep`, 210× in `ast.catch_up_sync`):
  - `ast/ast_engine/grep_service.py:86` & `sync_engine.py:400,421,426`: use local `ctx.resolve_uri(str(entry.abs_path))` (fallback `ctx.spaces.resolve_uri` on `YscbError`).
- **P3 [Exit A]** `core.compile_contracts` (`core/surface/bootstrap/contract_compiler.py:665-785`):
  - Compile non-`core` Tier 0 modules in-process (`ProtectedModuleLoader` + `guard_standard_streams` + `cleanup_package`) instead of spawning Python subprocess (~700ms each); persist bounded LRU `_contracts_compile_cache` to `cache://core/contracts_compile_cache.json`.
- **P4 [Exit A]** `aw.validate_module_contributes` (`agents-workflow/agents_workflow/{dev_validator,compiler,ast_adapter}.py`):
  - Persist bounded Markdown region cache `(sha256, kinds)` to `cache://agents-workflow/md_region_cache.json` (avoiding 16× `ast.query_regions` + `cold_ast` spawn on `--cold`); donor-scoped dry-run compilation.
- **P5 [Exit A]** `kdb docs check` (`knowledge-db/knowledge_db/governance/checker.py:258,1134`, `module_entry.py:490-507`):
  - Fix `checker.py:1134` (`if use_type_filter and not ref_names:` -> `if not ref_names:`); 2-phase narrowed `ast.query_nodes` (type kinds first, then full symbols for matched files only); `trust_indexed_paths=True` after `sync_docs_workspace(scan_spaces=True)`.
- **P6 [Exit A]** Cold Kernel Boot (`contract_compiler.py:319-344`, `factory.py:398,440,463-465`):
  - Avoid unconditional `compile_tasks_index(CoreSystemModule)` in `persist_core_disk_index_if_present` when `tasks.index.json` is fresh; reuse `manifests_map` across init; lazy-compute `_applied_tier0_code_fp`/`_last_notified_cfg_fp` when `force_cold and not is_daemon_host`.
- **P7 [Exit A]** `dev.check` (`dev/dev/{checker,ast_rules}.py`):
  - Persist `py_audit_cache` to `cache://dev/py_audit_cache.json` (keyed by existing `cache_key` + rule-engine hash); share single `all_nodes = tuple(ast.walk(tree))` between `check_py311_fstring_compat` and `audit_python_source`.
- **P8 [Exit A]** Core VFS duplicate `realpath`/`lstat` (`fs/atomic.py:71-95`, `vfs/provider.py:261-280`):
  - Skip redundant `is_symlink_or_reparse(raw_root)` when `real_root_raw == raw_root`; internal `verified_ancestors: bool = False` on `read_nofollow_regular_bytes` for `vfs_read_bytes_resolved_physical`.
- **P9 [Exit A]** `ast.catch_up_sync` `WriteTx` (`ast_engine/{sync_engine,store}.py`):
  - Move `run_full_4pass_link` outside `db.write_transaction()` on `full_rebuild and not req.spaces`; bulk `executemany` on empty-table rebuild skipping 420 empty `SELECT`s; drop `sort_keys=True` in `encode_detail_json`.
- **P10 [Exit A]** Post-CLI drift notice (`cli/entrypoint.py:1656-1678`) mtime-stamp fast-skip (`cache://core/drift_check.json`); `aw/compiler.py:129-140` `bisect_right` in `_classify_enclosing_region` + URI memoization in `ModuleVfsCache`.
- **DA-01 [Exit B]** Batch `SpaceClient.resolve_uris` / `QueryNodesInput` projection (Public SDK changes -> defer).

## B. Bug Candidates (BUG-01–BUG-11; note H-01 == BUG-04)
- **BUG-01** `project/module_source` silently drops `yscb/source/core/` (`space/rules.py:1005,1079-1086`, `space/registry.py:200,698-700`).
- **BUG-02** `aw plan new --parent` appends `aw.sub-plan` after `[ ] aw.close`/`aw.batch-review` (`plan_engine.py:854-863`).
- **BUG-03** `core.surface.sdk` lacks PEP 562 `__dir__()` & `test_surface_sdk.py:831` fails in clean isolation (`sdk/__init__.py:130-137`, `test_surface_sdk.py:811,831`).
- **BUG-04 (= H-01)** `kdb.sync-docs` `_list_plan_spec_filenames` (`knowledge-db/module_entry.py:755-764`) crashes on `ent.is_dir` (`SemanticUri`) and swallows `AttributeError`.
- **BUG-05** `markdown_verifier._extract_h2_sections` (`agents-workflow/agents_workflow/markdown_verifier.py:167-196`) drops any H2/H3 heading containing inline backticks.
- **BUG-06** `code.p06` gate (`agents-workflow-coding/agents_workflow_coding/gates.py:403,421-425`) accepts `"2 Failed"` in prose & falsely rejects `"0 failed"` in tables.
- **BUG-07** `ast.sync` `noop` path (`ast/ast_engine/sync_engine.py:446-470`) forgets to update `space_gen:<sp>` watermark, leaving `ast status` permanently `stale=True`.
- **BUG-08** `.lstrip("./")` corrupts dot-directory filters (`.agents/`) in `knowledge-db/knowledge_db/store/repository.py:29` and `ast/ast_engine/grep_service.py:22`.
- **BUG-09** `ast slice` overload matching splits generic commas naively (`ast/ast_engine/slicer.py:182-186`).
- **BUG-10** `kdb` GFM slug extractor (`knowledge-db/knowledge_db/governance/gfm.py:9,44-48`) breaks on 4-backtick / nested fenced code blocks.
- **BUG-11** `ast.refine_markdown` (`ast/ast_engine/parsers/custom_parsers.py:42,289-297`) ignores Markdown links with titles (`[text](./a.md "title")`) and mishandles closing fences.

## C. Code Hygiene Candidates (H-02–H-12)
- **H-02** 88L exact clone: `runtime/services.py:884-973` <-> `bootstrap/provider_adapter.py:195-284`.
- **H-03** 5-way duplicated PEP 503/440 pip parsing (3 in `core`: `manifest.py`, `env/spec.py`, `sdk/client.py`; 2 in `dev`: `checker.py`, `sandbox_provisioner.py`).
- **H-04** Write-only dead state/lock/method `nested_committed_events` / `drain_session_nested_events` in `runtime/turn_session.py:72,406,592-613`.
- **H-05** 37L exact security-boundary clone: `space/registry.py:623-659` <-> `space/rules.py:1012-1048`.
- **H-06** 9 unreferenced internal symbols (~63L) in `ast/ast_engine/{store,hashing,selector,parsers/custom_parsers,parsers/treesitter_driver}.py`.
- **H-07** 3 cross-subpackage clones in `core`: `space/rules.py` <-> `contributes/aggregator.py`; `cli/index.py` <-> `sdk/declarative.py`; `config/manifest.py` <-> `installer/models.py`.
- **H-08** 5 dead internal functions (~63L): `aw/ast_adapter.py:160-186`, `core/runtime/module_slot.py:2124-2148`, `core/runtime/gates.py:666-669`, `core/bootstrap/provider_adapter.py:307-309`, `dev/discovery.py:17,212-214`.
- **H-09** 5 intra-file symmetric clones: `system_groups.py`, `aw/_vfs_cache.py`, `dev/testing/worker.py`, `core/runtime/worker_pool.py`, `core/installer/engine.py`.
- **H-10** Broad `except Exception:` in `kdb/{sync/coordinator.py:205,governance/checker.py:447,478,module_entry.py:776}` & `core/packaging/env/gc.py:196`.
- **H-11** Redundant strict-JSON helpers (`vfs/scoped.py:160-185`) & duplicate regexes (`mount.py`/`provider.py`/`primitives.py`, `gates.py`, `affix.py`).
- **H-12** Thin pass-through wrappers (`worker_entry.py:546-550`, `packaging_cli.py:188-190` Exit A; `env/pool.py:495-503` Exit B).
