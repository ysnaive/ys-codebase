# YS-Codebase `ast` 2.0 Module

Read-only polyglot code search, structural outlining, lossless symbol slicing, and deterministic symbol-graph analysis for YS-Codebase 2.0 workspaces (`venv_group: "ast"`, requires `core >=2.0.0.0`).

## What `ast` Provides

- **Zero-Lock Exploration (no index build required)**:
  - `yscb ast grep`: Multi-literal exact text search across all registered spaces (code, tests, and docs) with automatic binary skipping and 4,000-char adaptive folding.
  - `yscb ast outline`: Hierarchical symbol outlines with real 1-based line numbers, doc summaries, and cross-file `partial` merging (`-m`).
  - `yscb ast slice`: Lossless extraction of 8 symbol parts (`outer`, `signature`, `doc`, `body`, `skeleton`, `name`, `parameters`, `return_type`), with true 1-based line numbers preserved in `skeleton` mode.
- **Deterministic Symbol Graph (L1 SQLite WAL at `storage.local://ast/index.db`)**:
  - `yscb ast find`: Relevance-ranked symbol lookup with parent-container folding, line-count filtering (`--min-lines`), and zero-incoming-edge dead-code auditing (`--orphans-only`).
  - `yscb ast callers` / `callees` / `impact` / `hierarchy` / `refs` / `traverse`: Multi-hop call graphs, polymorphic override expansion, inheritance trees, pre-deletion reference audits (including explicit imports and field `type_expr` references), and unresolved-call checks.
  - Automatic catch-up sync for small edits (`<= auto_sync_max_dirty_files`, default `5`) and zero-wait reads with explicit `[INDEX NOT BUILT]` (when unbuilt) or `[STALE SNAPSHOT]` (when outdated) banners, plus a read-only `ast.health_check` probe for `yscb doctor`.
- **10 Built-in Formats**: Python, C#, C++, C, TypeScript (`.ts`/`.tsx`), JavaScript, Markdown (block + inline regions + link/backtick references), HTML, CSS/SCSS/Sass/Less, and SPICE netlists.

## Quick Start

```bash
# 1. Inspect registered spaces, index generation, and available grammars
yscb ast status

# 2. Search multiple exact literals across all registered spaces
yscb ast grep "MyConfigKey" "MyErrorCode" --ftype py,md

# 3. Inspect a file outline and slice a single method or class skeleton
yscb ast outline src/service.py -v non-private
yscb ast slice "src/service.py::MyService" -p skeleton

# 4. Audit callers, impact radius, and all references before refactoring
yscb ast find "MyService" -k class,method
yscb ast refs "MyService.handle"
yscb ast impact "MyService.handle" --depth 3
```

## 13 CLI Subcommands

| Layer | Subcommand | Security | Purpose |
| :--- | :--- | :--- | :--- |
| Scan | `ast grep <patterns...> [-g <pat>] [-f <path>] [--ftype <ext>] [-s <space>] [-i] [--limit N]` | `[SAFE]` | Batch exact literal search across registered spaces (non-regex). |
| L0 | `ast outline <files...> [-v <vis>] [-b <bind>] [-k <cats>] [-m] [--no-doc]` | `[SAFE]` | Zero-lock hierarchical symbol outline; `-m` folds cross-file `partial` members. |
| L0 | `ast slice <targets...> [-p <slot>] [--raw]` | `[SAFE]` | Lossless 8-slot symbol slicing (`<path>::<fqn>` runs pure L0). |
| L1 | `ast find [query] [-f] [-s] [-l] [-k] [--names] [-v] [--min-lines N] [--orphans-only] [--sync]` | `[SAFE]` | Relevance-ranked symbol search with parent-container folding. |
| L1 | `ast callers <seeds...> [--depth 1] [--include-refs] [-s] [--sync] [--limit 50]` | `[SAFE]` | Upstream callers of one or more symbols (retains recursive self-calls). |
| L1 | `ast callees <seeds...> [--depth 1] [--no-expand-overrides] [-s] [--sync] [--limit 50]` | `[SAFE]` | Downstream callees (expands abstract/interface overrides by default). |
| L1 | `ast impact <seeds...> [--depth 3] [--include-refs] [-s] [--sync] [--limit 50]` | `[SAFE]` | Multi-hop upstream blast radius (`CALLS`, `INHERITS`, `IMPLEMENTS`). |
| L1 | `ast hierarchy <seeds...> [-d both\|in\|out] [--depth 4] [-s] [--sync] [--limit 50]` | `[SAFE]` | Inheritance, interface implementations, and `partial`/header-impl folding. |
| L1 | `ast refs <seeds...> [-s] [--sync] [--limit 50]` | `[SAFE]` | Fixed 1-hop incoming code, import, `type_expr`, and doc reference audit. |
| L1 | `ast traverse <seeds...> [-d] [-k] [--depth 1] [--status-filter ...] [-s] [--sync]` | `[SAFE]` | Custom directed graph traversal (use `--status-filter unresolved` for broken calls). |
| L1 | `ast status [-s]` | `[SAFE]` | O(1) lock-free generation, dirty counts, space watermarks, and grammars. |
| L1 | `ast sync [-s] [--rebuild]` | `[CONDITIONAL]` | Incremental symbol graph sync or full `--rebuild`. |
| L1 | `ast clean [-s]` | `[CONDITIONAL]` | `COLD_ONLY` purge of `storage.local://ast/index.db` or selected spaces. |

## Spaces & Configuration

- **Project Spaces (`config://ast/contribute.json`)**: `ast` hardcodes zero project spaces (`default_spaces: []`). Declare your project's source/test spaces in `config://ast/contribute.json`, e.g. `{"spaces": ["project/src"]}`.
- **Auto-Contributed Ecosystem Spaces**: Installed ecosystem modules automatically register their own spaces via `contributes/ast.json` (for example, `knowledge-db` registers `/docs` and `agents-workflow` registers `/plans`), so `ast grep`, `ast refs`, and `ast find --include-markup` cover them automatically.
- **Runtime Tuning (`config://ast/config.project.json`)**:

| Key | Default | Description |
| :--- | :--- | :--- |
| `default_spaces` | `[]` | Fallback space IDs used only when no spaces are contributed. |
| `auto_sync_max_dirty_files` | `5` | Max dirty files transparently synced ahead of L1 queries. |
| `max_batch_size` | `256` | Maximum files accepted per `ast.parse_files` / `ast.query_regions` batch. |
| `max_traverse_depth` | `16` | Maximum BFS hop depth cap for graph traversals. |
| `max_traverse_nodes` | `2000` | Maximum reached nodes cap per traversal call. |

## Public SDK (`yscb.ast.sdk`) & Extension Points

- **12 Read-Only `TaskRef`s**: `AST_PARSE_FILES_REF`, `AST_QUERY_REGIONS_REF`, `AST_OUTLINE_REF`, `AST_SLICE_PARTS_REF`, `AST_GREP_REF`, `AST_STATUS_REF`, `AST_SYNC_REF`, `AST_CATCH_UP_SYNC_REF`, `AST_CLEAN_REF`, `AST_RESOLVE_REF`, `AST_QUERY_NODES_REF`, and `AST_TRAVERSE_EDGES_REF`.
- **Domain Event**: `AST_INDEX_UPDATED_EVENT` (`"ast.index_updated"`), emitted only when `ast_generation` advances or after `ast.clean` (never on `noop`).
- **Extending Languages (`contributes/ast.json`)**: Contribute `spaces` (`EXTEND`) or `languages` (`MERGE`) using a Tree-sitter grammar (declare `venv_group: "ast"` in `manifest.json` + `.scm` / `.regions.scm`), a batch `parser_task` (`CustomParseInput -> ParseFilesOutput`), or additive `post_parse_tasks` (`PostParseRefineInput -> ParseFilesOutput`).

## Further Reading

- Quick usage card: [assets/usage_guide.md](assets/usage_guide.md)
- Configuration guide: [assets/config_guide.md](assets/config_guide.md)
