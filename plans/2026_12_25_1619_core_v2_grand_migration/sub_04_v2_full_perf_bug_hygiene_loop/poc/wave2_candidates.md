# Wave 2 Merged Candidate Dossier (For Independent Blind False-Positive Review)

## A. Performance Candidates (W2-P1–W2-P7, W2-B1; note W2-P7 == W2-BUG-01)
- **W2-P1 [Exit A]** `ast` `hashing.py:134-201` + `treesitter_driver.py:745` + `grammar_registry.py:216-245`:
  - Replace full Python CST leaf walk in `build_cst_token_stream` with cached C-level Tree-sitter ignore query (`*comment*` + leading `(expression_statement (string))` docstrings) + ignored-interval streaming hash (`TreeCursor` fallback when `ts_lang is None`). Est. -1.85–2.0s (-22%) on `04_ast_cold_index`.
- **W2-P2 [Exit A]** `knowledge-db` `checker.py:218-280,1134-1208` + `coordinator.py:72-75`:
  - Keep Phase-1 type `SymbolNode`s directly; batch-resolve `(file::fqn.member)` via existing `AST_RESOLVE_REF` instead of dumping 6,149 symbols via `ast.query_nodes`; run `_batch_traverse_ancestors` ONLY on unresolved misses; reuse `sync_out.value.ast_generation` to skip redundant `AST_STATUS_REF`. Est. -50–60% on `09_kdb_docs_check_warm` + -20MB alloc.
- **W2-P3 [Exit A]** `core` `foundation/codec.py:1258-1420,1590-1830`:
  - Cache pre-resolved per-dataclass field descriptors inside existing `_CodecMetadataCache`, guard `cur == JsonValue` with identity/tag, O(1) `type(val) in union_dc_types` dispatch on Union encode, defer `path` string concatenation to error paths. Est. 2.5–4× faster `DataclassCodec`.
- **W2-P4 [Exit A]** `ast` `grammar_registry.py:383-388`, `treesitter_driver.py:645-680,727-741`, `models.py:90-115`, `sync_engine.py:213,522-536`, `store.py:630-800`:
  - Zero-copy `run_query_matches`; skip `parts` construction when `include_parts=False`; slice first 420B for `@call.site` snippet & hoist `ts.Node`; branchless bounds check in `make_span_from_points`; eliminate triple UTF-8 encode/decode in `_parse_dirty_files`; `bulk_insert_fresh_files_and_symbols` (3 batched `executemany`) on full rebuild. Est. -700–1,000ms on `04_ast_cold_index`.
- **W2-P5 [Exit A]** `agents-workflow` `dev_validator.py:91-115,253-385`, `compiler.py:884-960`, `module_entry.py:154-184` + `dev/checker.py:1451-1508`:
  - Bounded content-addressed compile cache (`self._compile_bundle_cache`, max 8, cleared on config/reload) skipping 4/5 redundant full compiles in `dev check --all`; wire `py_audit_cache`/`py_audit_disk_cache` into `check_workspace_launcher`. Est. -550–630ms (-26–30%) on `03_dev_check_all_cold`.
- **W2-P6 [Exit A]** `core` `system_module.py:424-436`, `space/registry.py:2949-2995`, `system_access.py:345-384`:
  - Reuse `SpaceScanner` SQLite hash cache (with 20ms racy-clean guard & `config_hash` check) in `list_space_files`; hoist `try_resolve_contained_subpath(yscb_root, "config")` outside loop in `filter_caller_space_entries`. Est. -85–100ms on `06_ast_grep_multi_warm` + ~-100ms on `04_ast_cold_index`.
- **W2-P7 (= W2-BUG-01) [Exit A]** `core` `bootstrap/contract_compiler.py:349-375`: Fix nonexistent `system_models.py` -> `system_pkg_ops.py` (+ `system_render.py`, `cli/index_compiler.py`).
- **W2-B1 [Exit B]** Allow PEP 562 on `core/foundation/__init__.py` (defer `proc`/`profiler` imports, ~-55–65ms every CLI call; requires changing `test_core_architecture.py` -> defer to `deferred_audit.md`).

## B. Bug Candidates (W2-BUG-01–W2-BUG-08)
- **W2-BUG-01 (= W2-P7) [P1]** `contract_compiler.py:349-375`: Wave 1 `P6` skip-recompile path is 100% dead (`system_models.py` missing) and omits `system_pkg_ops.py` / `system_render.py` / `cli/index_compiler.py`.
- **W2-BUG-02 [P1]** `agents-workflow/ast_adapter.py:29-156`: Wave 1 `P4` `md_region_cache.json` lacks AST parser/query version fingerprint -> permanent stale cache after `ast` upgrade.
- **W2-BUG-03 [P1]** `core/tests/test_core_architecture.py:214-217,2243`: Order-dependent `KeyError` (`sys.modules[canon_mod]`) when run standalone + missing `core.execution.runtime.context_vars` in daemon DAG guard.
- **W2-BUG-04 [P1]** `knowledge-db/sync/coordinator.py:219-256`: Failed `ast.parse_files` silently commits empty `doc_refs_json` + `content_hash` + `space_gen` watermark, permanently blinding D3/D4.
- **W2-BUG-05 [P2]** `knowledge-db/governance/checker.py:265-298,1192-1195`: Wave 1 `P5` `_batch_query_file_type_map` lacks `batch_set` membership filter (leaks AST `LIKE` substring matches) & sets `use_type_filter=True` even on RPC failure.
- **W2-BUG-06 [P2]** `ast` `engine.py:194-196,271-275` & `selector.py:136`: Unchunked SQLite `IN (...)` queries violate `docs/ast/engine.md` §3.1 500-item chunking invariant.
- **W2-BUG-07 [P2]** `knowledge-db/governance/frontmatter.py:98-112`: Inline `# comment` on YAML sequence key (`source_paths: # note`) breaks list parsing and causes false D1 errors.
- **W2-BUG-08 [P2]** `agents-workflow-coding/gates.py:31,381-391,622-659,766-771,1036-1061` + Wave 1 test gaps: Naive 3-backtick fence toggling in `gates.py`; `_verify_perf_review_sec1` false-positively rejects passing notes containing `fail-closed`/`error`; missing unit/regression tests for Wave 1 bugfixes & caches.

## C. Code Hygiene Candidates (W2-H-01–W2-H-16)
- **W2-H-01** ~120L verbatim clone: `bootstrap/lazy_sessions.py:1144-1288` <-> `cli/fast_session.py:404-532` (ephemeral daemon RPC invoke).
- **W2-H-02** ~65L security clone: `contributes/workspace_builtins.py:124-224` <-> `226-322` (POSIX vs `Path` control-plane policy tree).
- **W2-H-03** ~85L dead code: unpopulated `_HostDialectRegistry` + 4 wrappers (`services.py:488-546`, `worker_pool.py:790`); `resolve_active_executing_module` (`context_vars.py:150`); `INSTALLER_LOCK_STEM` (`contracts.py:122`); `detect_caller_mode` (`caller_mode.py:319`, `cli/__init__.py`).
- **W2-H-04** ~65L clone: `provider_adapter.py:234-286,325-355` <-> `sdk/client.py:600-655` <-> `cli/index.py:739-840` (`installed_modules` discovery & ancestor scan).
- **W2-H-05** ~55L clone: `ast/store.py:845-910` <-> `1449-1490` (link-record SQL assembly & inlined `_row_to_link_symbol_header`).
- **W2-H-06** ~55L clone: `contract_compiler.py:390-462` <-> `534-598` (compile subprocess runner); `contract_compiler.py:242-270` <-> `lazy_sessions.py:1441-1462` (`_format_decoded_output`).
- **W2-H-07** 34L clone: `cli/parser.py:230-264` <-> `1159-1193` (global CLI flag parsing loop).
- **W2-H-08** 44L clone: `space/registry.py:2950-3029` (`iter_files` vs `iter_raw_files`) & `3044-3107` (`watched_closure` DFS).
- **W2-H-09** ~45L clones in `ast`: 3-way generic comma split (`sdk.py:463`, `selector.py:59`, `slicer.py:145`), 2-way line offsets (`custom_parsers.py:79`, `regions.py:52`), 2-way rel-path norm (`linker.py:317`, `store.py:484`).
- **W2-H-10** ~58L 4 intra-core clones: `manifest.py` `_cfg_freeze_dependencies`/`_cfg_freeze_optional_dependencies`; `env/pool.py:807` <-> `provider_adapter.py:134`; `fs/atomic.py:407` <-> `config/snapshot.py:118`; `profiler.py:621` <-> `runtime/wire.py:39`.
- **W2-H-11** ~56L 4 intra-module clones: `lifecycle/engine.py:329/376`; `aw/builtins_plan_hooks.py:1104/1165` (+ dup regexes); `dev/releaser.py:481/516`; `kdb/checker.py:178` <-> `kdb/repository.py:44`.
- **W2-H-12** 6 unused internal params: `ast/grep_service.py:47` (`registry`, `cfg`), `kdb/checker.py:570` (`strict`, `slug_cache`, `ancestor_cache`), `aw/_vfs_cache.py:67` (`ctx`).
- **W2-H-13** 13 write-only fields across `core`, `ast`, `dev`, `kdb`.
- **W2-H-14** 8 broad/redundant `except Exception:` catches (`kdb`, `codec.py:2152`, `proc.py:464`, `fs/lock.py:486`, `caller_mode.py:216`, `approval.py:288`).
- **W2-H-15** 6 single-caller 1-line internal pass-throughs (`manifest.py:536`, `models.py:393`, `factory.py:714`, `help_renderer.py:210`, `scoped.py:320`, `coordinator.py:61`).
- **W2-H-16** 6 unused imports in 4 test files.
