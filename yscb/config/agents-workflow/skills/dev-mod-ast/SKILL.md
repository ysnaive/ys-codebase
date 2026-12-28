---
name: dev-mod-ast
description: AST 2.0 guardrails (config/mode switches, cross-module coupling, Tier 1 venv_group/zero-shadowing, L0/L1 WAL locks/caches, events, .scm/selectors, scanned_spaces). Trigger when: before editing or debugging yscb/source/ast/ (source, .scm, contributes/, *_guide.md, tests/).
---

# `ast 2.0` Module Development Guardrails (`dev-mod-ast`)

Verify all six invariant dimensions below before modifying `yscb/source/ast/`.

## @{num}() Config, Modes, and Dispatch Switches

- **`AstConfig` 5-Key Limits**: `default_spaces=()` (NEVER hardcode spaces); `auto_sync_max_dirty_files=5` (`1..5` auto catch-up, `>5` stale direct read; same threshold for config drift); `max_batch_size=256` (exceeding raises `CODEC_VALIDATION_FAILED`); `max_traverse_depth=16`; `max_traverse_nodes=2000`.
- **Mode Routing**: `outline -m` MUST collect cross-file `partial` siblings unfiltered before `-v/-b/-k`; `slice <path>::<fqn>` is pure L0, bare selectors resolve via L1 `resolve`; `find` excludes `file` and non-code domains by default (`--include-markup` includes), and non-empty `query` MUST NEVER push `LIMIT/OFFSET` to SQL bypassing `rank_and_collapse_find_nodes`; `traverse --status-filter unresolved` uses its SQL fast path.

## @{num}() Cross-Module Coupling & Co-Evolution

- **Single Type Identity**: `ast_engine/models.py` MUST re-export from `yscb.ast.sdk`; NEVER duplicate dataclasses (breaks cross-layer `isinstance`).
- **Downstream Contracts**:
  - `knowledge-db` depends on `AST_INDEX_UPDATED_EVENT`, `SyncOutput.scanned_spaces`, `QueryNodesInput.names`/`since_gen`, and `AST_QUERY_REGIONS_REF`.
  - `agents-workflow` (`ast_adapter.py`) depends on the 9 built-in `language="markdown"` `SyntaxRegion` kinds (`frontmatter`/`fenced_code_block`/`table_row`/`code_span`/`link_destination`/`html_block`/`html_tag`/`list_item`/`task_checkbox`); its disk cache fingerprint covers only `manifest.json` and `contributes/ast.json`.
- **Doc & Schema Sync**: CLI/flag changes MUST sync `assets/usage_guide.md` (`@{literal.begin}()@{task}("...")@{literal.end}()`), `assets/config_guide.md`, `README.md`, `docs/ast/{spec,reference}.md`, and `manual-ast` in `agents-workflow-coding`; `store.py` migrations MUST sync `_V4_SECONDARY_INDEX_NAMES` / `_V4_SECONDARY_INDEX_CREATE_SQL`.

## @{num}() Isolation & Dependency Boundaries

- **Zero Shadowing & Space Intrusion**: `yscb/source/ast/` root MUST NOT have `__init__.py` or an `ast/` subdir (prevents stdlib `import ast` hijacking); `contributes/core.json` may register ONLY read-only `health_checks` (NEVER `spaces`, `uri_schemes`, or `gated_allow_rules`).
- **Tier 1 `venv_group: "ast"` & Purity Gates**: `manifest.json` pins Tree-sitter `>=0.23.0` + 7 Grammar wheels; forbid `networkx`/`pickle`; `sdk.py` forbids `typing.Any`/`print(`/`getattr(`; `ast_engine/` forbids hardcoded `if language == ...` / `elif lang == ...` (enforced by `TestAstConstitutionalAudit` and `dev check ast --strict`).
- **Zero Startup Native Load**: `on_init` and `GrammarRegistry.probe_grammars` MUST probe ONLY via `importlib.util.find_spec`; NEVER load `.so`/`.dll` at import time.

## @{num}() Locks, Caches, Events, and Platform Limits

- **Four-Tier Write Locking**: L0/L1 queries, `grep`, and `ast.bg_sync` (`DAEMON_ONLY`/`PARALLEL`) MUST use `lock=None` (no re-entrant deadlock); `ast.sync` and `ast.clean` hold `ast:db` `PREEMPT`; `ast.catch_up_sync` and `ast.bg_sync_exec` hold `ast:db` `SERIALIZE` (read catch-up MUST NOT call `ast.sync`).
- **Anti-Loop & File-Lock**: `ast.bg_sync_exec` MUST keep `skip_scan=True` (no `SPACE_UPDATED_EVENT` loop); `ast.clean` MUST stay `COLD_ONLY` and call `self._store.close()` first (Windows WAL `-wal`/`-shm` locks).
- **Caches & SQLite Limits**: `compute_ast_config_hash` hashes `.scm` URIs only (in-place `.scm` edits need `ast sync --rebuild`); `L0Service._region_cache` is 512-entry FIFO; `ast_meta.ast_stats_cache` updates incrementally on `body_only`; all `IN (...)` queries MUST use `iter_chunks` (`SQLITE_IN_CHUNK_SIZE=500`, SQLite 999-param cap); use `-j 2` on Linux `virtiofs`.

## @{num}() Silent API, `.scm`, and Selector Invariants

- **Events & `scanned_spaces`**: `AST_INDEX_UPDATED_EVENT` fires ONLY when `ast_generation` advances or after `clean` (NEVER on `noop`); `SyncOutput.scanned_spaces` MUST include ONLY normalized exact space keys where `ctx.spaces.scan` succeeded this run (NEVER `skip_scan=True` or failed spaces), so `knowledge-db` skips redundant scans safely.
- **`.scm` & L0 Boundaries**: Symbols use `@definition.<kind>`, `@symbol.*`, `@call.site`+`@call.target`, `@import.stmt`/`@export.stmt`; regions use `@region.<kind>`, `@attr.<key>`, `@span.<key>`, `#set! attr.<key>`; inline layer covers only `inline`/`pipe_table_cell` with byte pre-filter (`` ` ``/`<`/`](`). `query_regions` strictly skips symbol trees and `post_parse_tasks`; recompute sealed `decl_sig_hash` after `post_parse_tasks`; pass coordinates through `make_span_from_points` to trim trailing newlines; NEVER persist `parts` to SQLite.
- **Selectors & Queries**: `parse_selector` splits `file_prefix` ONLY when left of `::` contains `/`/`\`/`://`/`.` (preserves C++ `::`); Tier 0–3 maps same-container -> `OVERLOAD_GROUP`, single `folded_groups` -> `RESOLVED`, `>=2` cross-container -> `AMBIGUOUS` (`exit_code=1`). `refs` augments at query time from `import_bindings` + `type_expr` (not materialized in `edges`); `clean -s` deletes orphan files ONLY when M:N `file_spaces` hits 0.

## @{num}() Build/Test Loop & Knowledge Base

- **Loop**: `python yscb.py dev check ast --strict` → `python yscb.py dev test ast -j 2` (+ `knowledge-db` & `agents-workflow` on shared contracts) → `python yscb.py dev build ast` → `python yscb.py install ast@build --force` → `aw compile`/`aw release`. NEVER hand-edit `manifest.json` `version` or leave generated contracts in source (`STALE_CONTRACT_ARTIFACT`).
- **KB**: [README.md](@{path}("kdb.docs://ast/README.md")) | [spec.md](@{path}("kdb.docs://ast/spec.md")) | [engine.md](@{path}("kdb.docs://ast/engine.md")) | [reference.md](@{path}("kdb.docs://ast/reference.md")) | [DESIGN_NOTES.md](@{path}("kdb.docs://ast/DESIGN_NOTES.md"))

## Common Gotchas

- **Stale L1 after `.scm` edits**: `compute_ast_config_hash` hashes URIs, not file contents; run `ast sync --rebuild` or `ast clean`.
- **SQL `LIMIT` on `ast find` with `query`**: Bypasses `rank_and_collapse_find_nodes`, letting child methods drown out class definitions.
- **Unscanned spaces in `scanned_spaces`**: Including `skip_scan=True` or failed spaces causes `knowledge-db` to skip `ctx.spaces.scan` and miss doc edits.
