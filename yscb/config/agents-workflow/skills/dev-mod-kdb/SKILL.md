---
name: dev-mod-kdb
description: knowledge-db guardrails (stdlib-only, optional agents-workflow fallback, D1-D4 probe cache, checkers lock=None, dual watermarks, standards-docs purity, deploy order). Trigger when: before editing or debugging yscb/source/knowledge-db/ (source, contributes/, assets/, tests/).
---

# `knowledge-db` Module Development Guardrails (`dev-mod-kdb`)

Verify all six invariant dimensions below before modifying `yscb/source/knowledge-db/` (follow @{skill}("manual-yscb-dev") for the local dev loop).
KB: [README.md](@{path}("kdb.docs://knowledge-db/README.md")) | [spec.md](@{path}("kdb.docs://knowledge-db/spec.md")) | [governance.md](@{path}("kdb.docs://knowledge-db/governance.md")) | [reference.md](@{path}("kdb.docs://knowledge-db/reference.md")) | [DESIGN_NOTES.md](@{path}("kdb.docs://knowledge-db/DESIGN_NOTES.md"))

## @{num}() Config, Modes, and Dispatch Switches (`config.py`, `sdk.py`, `module_entry.py`)

- **`paths.docs` & `docs_root`**: `kdb.docs://` binds `KnowledgeDBConfig.paths` (default `project://docs`); `docs_root` is `rel_path.strip("/")` ONLY when `scheme == "project"` (else `""`) and MUST pass to both `DocCheckHookRequest.docs_root` and `_compute_docs_check_policy_hash`.
- **`--strict` Dual Promotion**: `docs check --strict` MUST promote both `D4_STALE_MEMBER_REF` and downstream `CUSTOM_RULE` `WARN` findings to `ERROR`; `gate_sync_docs` always runs `strict=False` (`ERROR` -> `FAIL`; `0 ERROR` + `WARN` -> `PASS`, forwarding top 5 previews in `summary` with `severity="WARN"` on `issues`).
- **`max_rendered_issues` & Collapsing**: Default `25` issues + `4,500`-char budget applies at render time only (keyed in `_docs_check_cache`) — NEVER short-circuit checking; `docs list` collapses by dir above 30 docs ONLY without `path_prefixes` or `--full`, pinning `has_header_error=True` on top; `--status` MUST skip `unmanaged_docs`.
- **`DispatchMode` & Locks**: `clean` is `COLD_ONLY` + `CONDITIONAL` + `PREEMPT` (`kdb:db`); `bg_sync`/`bg_sync_exec` are `DAEMON_ONLY`; `status`/`means`/`lexicon_list` are lock-free `PARALLEL`.

## @{num}() Hidden Coupling & Two-Tier Co-Evolution

- **Constitutional `contributes/*.json` (`TestKdbConstitutionalAudit`)**: `contributes/knowledge-db.json` MUST keep `spaces: ["/docs"]`, `doc_types: []`, no `space_weights`, and base `lexicon` without `ScopedVfs`; `contributes/agents-workflow.json` `inserts` MUST NOT hardcode `yscb kdb `, `@{literal.begin}()@{task}("knowledge-db.search")@{literal.end}()`, or `@{literal.begin}()@{skill}("knowledge-db")@{literal.end}()`.
- **Macro & Reference Coupling**: `@{literal.begin}()@{task}(...)@{literal.end}()` in `assets/*_guide.md` and `assets/skills/**` MUST use exact underscore IDs (`knowledge-db.lexicon_add`, `knowledge-db.lexicon_set`); `kdb.sync-docs` `refs.docs` binds `skill://manual-kdb/references/doc-governance-guide.md`.
- **Plan Scanning Coupling**: `gate_sync_docs` scans `req.plan_dir` via `_PLAN_DOC_CANDIDATES` and `_PLAN_AUTO_MD_RE` (`^P\d{2}-\d{2}_auto\.md$`) to derive impacted `source_paths`; re-check if plan file naming changes.
- **Two-Tier Doc Sync**: Sync `docs/knowledge-db/{spec,reference,governance,DESIGN_NOTES}.md` and `yscb/source/knowledge-db/{README.md,assets/*_guide.md}` when CLI, config, extension points, or SDK change.

## @{num}() Stdlib-Only Isolation & Optional Dependencies

- **Tier 0 Stdlib-Only**: Keep `pip_dependencies: {}` and no `venv_group` in `manifest.json`; NEVER add BM25/ONNX/vectors or duplicate the `symbols` table (Schema v4 stores only `file_spaces`, `managed_docs`, `unmanaged_docs`).
- **Forbidden Symbols**: `knowledge_db/**/*.py`, `module_entry.py`, and `sdk.py` MUST NOT contain `SPACE_UPDATED_EVENT`, `pickle`, `os.environ`, `pathlib.Path`, `threading.Lock`, or `# type: ignore`; allowed SDK deps are strictly `core.surface.sdk` and `yscb.ast.sdk`.
- **Optional `agents-workflow`**: Confine all `yscb.agents_workflow.sdk` imports inside `knowledge_db/entry_dtos.py`'s `try/except ImportError` Fallback DTOs (`test_optional_agents_workflow_fallback_loadable`); NEVER bare-import elsewhere.
- **`standards-docs` Purity**: This module owns `kdb.docs://`, `/docs`, `standards-docs`, and `STANDARDS_DOCS_DOMAIN_GUIDES` — NEVER embed `coding.*` here; guard optional modules in `assets/skills/` with `@{literal.begin}()@{if.begin}(module="agents-workflow-coding")...@{if.end}()@{literal.end}()` and `@{literal.begin}()@{if.begin}(module="agents-workflow")...@{if.else}()...@{if.end}()@{literal.end}()`.

## @{num}() Locks, Probe Cache, Events, and Platform Limits

- **`checkers` `lock=None` Anti-Deadlock**: `docs_check` and `gate_sync_docs` hold `kdb:db` when calling downstream `checkers`; every checker `@task` MUST declare `lock=None`, read only `DocCheckHookRequest`, and NEVER call back into `kdb:db`-locked tasks.
- **Probe Cache vs. `checkers`**: `_docs_check_cache` (4-entry FIFO `DocsCheckCacheEntry`) caches ONLY pure `D1`–`D4` + VFS/AST probes (incl. 2s `_RACY_CLEAN_WINDOW_NS` hashing and `ast_relink_mode == "noop"`); run `_run_enabled_checkers_and_merge` AFTER cache lookup, and set `watermark_stamped` after merge.
- **Dual-Watermark Separation**: `WM_CONFIG_HASH` (`compute_config_hash`) covers ONLY `effective_spaces` (governs SQLite rebuilds); `WM_LAST_DOCS_CHECK_SIG` (`_compute_docs_check_policy_hash`) covers `spaces + docs_root + doc_types + enabled checkers` plus `(space_gen, merkle_root)` of non-pure-`plans` spaces (governs `gate_sync_docs` fast-pass; excludes `/plans` only when it has no `managed_docs`).
- **Unidirectional Events & Scan Dedup**: `bg_sync` (`lock=None`) subscribes ONLY to `AST_INDEX_UPDATED_EVENT` and dispatches `bg_sync_exec` (`lock="kdb:db"`, `scan_spaces=False, sync_ast=False`); `sync_docs_workspace` skips `ctx.spaces.scan` ONLY for exact `ast_scanned_spaces` hits; `clean_space` reclaims via `NOT EXISTS` ref-counting and clears `_docs_check_cache`.

## @{num}() Silent API & Security Invariants

- **`means` Zero Exit Code**: `MeansOutput` inherits ONLY `HumanRenderable` (NEVER `ExitCodeProvider`) so missing terms exit `0` and preserve `&&` pipelines; only 0 arguments raises `CODEC_VALIDATION_FAILED`.
- **`checkers` Fail-Closed**: If an enabled checker lacks `task`, raises, or returns non-`ok`, emit a synthetic `CUSTOM_RULE` `ERROR` (`rule_id="checker_error:<id>"`) — NEVER pass silently.
- **Lexicon & `D4` Boundaries**: `validate_lexicon_term_allowed` rejects whitespace and `DN-XX`/`DR-XX`; `lexicon_remove` protects read-only base entries; `deprecated`/`archived` check `D1` only; `D4` filters `_FILENAME_EXTS`, `#L10-L20`, and cross-dir duplicate same-name types; 64-seed `AST_TRAVERSE_EDGES_REF` degrades to single-seed on `truncated`.
- **Contracts**: `manifest.json` is `/readonly`-locked (NEVER hand-edit `version`); NEVER write `tasks.index.json`, `config.schema.json`, or `contributes/_schema.json` into source (`STALE_CONTRACT_ARTIFACT`).

## @{num}() Build, Test, and Release Order

1. **Verify**: `@{task}("dev.check") knowledge-db --strict` → `@{task}("dev.test") knowledge-db` (`-j 2` on Linux `virtiofs`; built-in sandbox sync, no prior `dev build` needed).
2. **Skill/Contribution Deploy**: After editing `assets/skills/`, `assets/*_guide.md`, or `contributes/agents-workflow.json`, run `@{task}("dev.build") knowledge-db && @{task}("core.install") knowledge-db@build --force` BEFORE `@{task}("agents-workflow.compile_cmd")` (0 Errors / 0 Warnings) and `@{task}("agents-workflow.release_cmd")`.
3. **Atomic Contract Switch**: When changing `sdk.py`, `kdb.docs://`, `DocCheckHookRequest`/`Result`, or `STANDARDS_DOCS_DOMAIN_GUIDES`, build/install `@build` together with `agents-workflow-coding` / `agents-workflow`.

## Common Gotchas

- **Putting `doc_types`/`checkers` into `WM_CONFIG_HASH`**: Forces needless `index.db` rebuilds on rule toggles; rules and `docs_root` belong solely in `WM_LAST_DOCS_CHECK_SIG`.
- **Collapsing `kdb.sync-docs` into one pass**: `docs check` 0 ERROR does not prove prose is current; initial `pending` MUST return `NOT_STARTED` requiring actual reads of candidate docs.
- **Unescaped macro examples**: Wrap every illustrative `@{literal.begin}()@{fn}(...)@{literal.end}()` in `@{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}()` or `aw compile` breaks.
