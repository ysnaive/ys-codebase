# YS-Codebase `ast` 2.0 Module

Read-only polyglot syntax tree, L0 structural region extractor, cross-space literal scanner, and deterministic SQLite WAL symbol/relation graph engine (Tier 1, `venv_group: "ast"`, `dependencies: core >=2.0.0.0`).

## Architecture Overview

- **Zero-Shadowing Package Layout**: No root `__init__.py` and no `ast/` subdirectory, so Python stdlib `import ast` is never shadowed. Engine internals live under `ast_engine/`, public SDK contracts live at `sdk.py` (`yscb.ast.sdk`), and entry point lives at `module_entry.py`.
- **L0 Stateless Primitives (`lock=None`, zero DB required)**:
  - `ast.grep`: Concurrent multi-literal exact search across all registered spaces (code, tests, and docs) with adaptive 4,000-char output folding.
  - `ast.parse_files` & `ast.query_regions`: Batch CST/symbol extraction and dual-layer block + inline Tree-sitter `.regions.scm` queries.
  - `ast.outline` & `ast.slice_parts`: Zero-lock hierarchical symbol outlines (`-m` folds cross-file `partial` members) and 8 lossless slice slots (`outer`, `signature`, `doc`, `body`, `skeleton`, `name`, `parameters`, `return_type`) preserving true 1-based line numbers.
- **L1 Deterministic Symbol Graph (`storage.local://ast/index.db`, SQLite WAL)**:
  - Explicit opt-in spaces (`default_spaces: []`), M:N `file_spaces` tracking, and two-phase incremental sync (`body_only` fast path vs. `contract_relink` diff-only writeback).
  - 4-Pass deterministic linker: Pass 1 partial & header/impl folding, Pass 2 import & barrel expansion, Pass 3 cycle-safe left-first BFS MRO type hierarchy & field types, Pass 4 4-tier scope waterfall & `arg_count` overload disambiguation.
  - Cycle-safe hop-by-hop BFS graph traversal with targeted polymorphic override expansion.
- **10 Built-in Languages** (self-contributed via `contributes/ast.json`): `python`, `csharp`, `cpp`, `c`, `typescript`, `javascript`, `markdown` (Tree-sitter + inline regions + `ast.refine_markdown`), `html`, `css`, and `spice`.

## 13 CLI Subcommands

| Layer | Subcommand | Security | Description |
| :--- | :--- | :--- | :--- |
| L0 | `ast grep <patterns...> [-g <pat>] [-f <path>] [--ftype <ext>] [-s <space>] [-i]` | `[SAFE]` | Batch exact literal search across all registered spaces. |
| L0 | `ast outline <files...> [-v <vis>] [-k <kinds>] [-m]` | `[SAFE]` | Zero-lock hierarchical symbol outline with real line numbers. |
| L0 | `ast slice <targets...> [-p <slot>] [--raw]` | `[SAFE]` | Lossless symbol slicing (`<path>::<fqn>` runs pure L0). |
| L1 | `ast find [query] [-f] [-s] [-l] [-k] [-v] [--min-lines N] [--orphans-only]` | `[SAFE]` | Relevance-ranked symbol search with parent-container folding (expand members via `.`/`::` or member `-k` kinds). |
| L1 | `ast refs <seeds...> [--sync]` | `[SAFE]` | Fixed 1-hop incoming code & doc reference audit (including explicit imports and type references). |
| L1 | `ast callers <seeds...> [--depth N] [--include-refs] [--sync]` | `[SAFE]` | Upstream callers of one or more symbols (preserves recursive self-calls). |
| L1 | `ast callees <seeds...> [--depth N] [--expand-overrides] [--sync]` | `[SAFE]` | Downstream callees with abstract/interface override expansion. |
| L1 | `ast impact <seeds...> [--depth N] [--include-refs] [--sync]` | `[SAFE]` | Multi-hop upstream blast radius (`CALLS`, `INHERITS`, `IMPLEMENTS`). |
| L1 | `ast hierarchy <seeds...> [-d both\|in\|out] [--depth N] [--sync]` | `[SAFE]` | Type inheritance, interface implementations, and partial/header-impl folding. |
| L1 | `ast traverse <seeds...> [--depth N] [--status-filter ...]` | `[SAFE]` | Custom directed symbol graph traversal (including `unresolved` edge audit). |
| L1 | `ast status` | `[SAFE]` | O(1) lock-free generation, dirty counts, space watermarks, and loaded grammars. |
| L1 | `ast sync [--rebuild]` | `[CONDITIONAL]` | Two-phase incremental symbol graph sync or full `--rebuild`. |
| L1 | `ast clean [-s <spaces>]` | `[CONDITIONAL]` | `COLD_ONLY` safe purge of `storage.local://ast/index.db` and space cursors. |

## 12 Public SDK `TaskRef`s (`yscb.ast.sdk`)

| Layer | `TaskRef` Constant | `TaskId` | Description |
| :--- | :--- | :--- | :--- |
| L0 | `AST_PARSE_FILES_REF` | `ast.parse_files` | Batch parse VFS files or `inline_content` into `FileSymbolGraph`. |
| L0 | `AST_QUERY_REGIONS_REF` | `ast.query_regions` | Fast unnamed CST `SyntaxRegion` extraction (`parent_index` ordered). |
| L0 | `AST_OUTLINE_REF` | `ast.outline` | Zero-lock hierarchical outline (`-m` folds cross-file `partial` members). |
| L0 | `AST_SLICE_PARTS_REF` | `ast.slice_parts` | Lossless symbol slicing across 8 structural slots. |
| L0 | `AST_GREP_REF` | `ast.grep` | Concurrent cross-space exact literal scan with adaptive folding. |
| L1 | `AST_STATUS_REF` | `ast.status` | O(1) lock-free generation, dirty counts, and grammar availability snapshot. |
| L1 | `AST_SYNC_REF` | `ast.sync` | Two-phase incremental relink or `--rebuild` under `ast:db` lock. |
| L1 | `AST_CATCH_UP_SYNC_REF` | `ast.catch_up_sync` | Bounded automatic catch-up sync invoked ahead of L1 queries. |
| L1 | `AST_CLEAN_REF` | `ast.clean` | `COLD_ONLY` + `CONDITIONAL` purge of `index.db` and space cursors. |
| L1 | `AST_RESOLVE_REF` | `ast.resolve` | Deterministic selector disambiguation (`RESOLVED`/`OVERLOAD_GROUP`/`AMBIGUOUS`/`NOT_FOUND`). |
| L1 | `AST_QUERY_NODES_REF` | `ast.query_nodes` | Orthogonal symbol query (`--min-lines`, `--orphans-only`, `--include-markup`, `--since-gen`). |
| L1 | `AST_TRAVERSE_EDGES_REF` | `ast.traverse_edges` | Cycle-safe hop-by-hop BFS traversal + targeted polymorphic override expansion. |

Domain event: `AST_INDEX_UPDATED_EVENT` (`ast.index_updated`, emitted when `ast_generation` advances or after `clean`).

## Configuration (`config://ast/config.project.json`)

| Key | Default | Description |
| :--- | :--- | :--- |
| `default_spaces` | `[]` | Opt-in fallback space IDs (zero hardcoding; declare spaces in `config://ast/contribute.json`). |
| `auto_sync_max_dirty_files` | `5` | Max dirty files auto-synced transparently on L1 queries before advising `ast sync`. |
| `max_batch_size` | `256` | Maximum items accepted per batch parse/slice/query call. |
| `max_traverse_depth` | `16` | Maximum BFS hop depth cap for graph traversals. |
| `max_traverse_nodes` | `2000` | Maximum reached nodes cap per traversal call. |

## Extending `ast` (`contributes/ast.json`)

External modules and project configs (`config://ast/contribute.json`) can contribute `spaces` (`list[str]`) and `languages` (`dict[str, LanguageSpec]`):
- **Tree-sitter grammar**: Set `venv_group: "ast"` in `manifest.json` and declare `grammar`, `query_files`, and/or `region_query_files` (with optional `inline`).
- **Custom parser**: Set `parser_task: "<module>.<task>"` (`CustomParseInput -> ParseFilesOutput`).
- **Semantic overlay**: Append `<module>.<task>` to `post_parse_tasks` (`PostParseRefineInput -> ParseFilesOutput`).

## Further Reading

- Quick usage card: [assets/usage_guide.md](assets/usage_guide.md)
- Configuration guide: [assets/config_guide.md](assets/config_guide.md)
