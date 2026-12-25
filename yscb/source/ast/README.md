# YS-Codebase `ast` 2.0 Module

Pure read-only polyglot syntax tree, L0 structural region extractor, and deterministic SQLite WAL symbol/relation graph engine (Tier 1, `venv_group: "ast"`).

## Architecture Overview

- **Zero-shadowing layout (`[DN-AST-01]`)**: No root `__init__.py` and no `ast/` subdirectory so Python stdlib `import ast` is never shadowed. Internal engine code lives under `ast_engine/`, public SDK contract lives at `sdk.py` (`yscb.ast.sdk`), and entry point lives at `module_entry.py`.
- **Two-Layer Design**:
  - **L0 Stateless Primitives (`lock=None`, zero DB required)**: `ast.parse_files`, `ast.query_regions` (dual-layer block + inline Tree-sitter `.regions.scm` skipping symbol trees and `post_parse_tasks`), `ast.outline`, and `ast.slice_parts` (8 lossless slots with true 1-based line-number jumps in `skeleton` mode).
  - **L1 Deterministic Graph (`storage.local://ast/index.db`, SQLite WAL with M:N `file_spaces` & `ast_meta`, opt-in downstream spaces `default_spaces=()`)**: 4-Pass deterministic linker (Pass 1 partial/header-impl folding, Pass 2 import & 8-round barrel expansion, Pass 3 `core.surface.sdk.compile_dag` type DAG & field types, Pass 4 4-tier scope waterfall & `arg_count` overload disambiguation) and two-phase mathematically equivalent incremental sync (zero-full-DB-read `body_only` fast path vs. `contract_relink` diff-only writeback).
- **Zero Language Special-Casing**: All 10 built-in languages (`python`, `javascript`, `typescript`, `csharp`, `c`, `cpp`, `markdown`, `html`, `css`, `spice`) are self-injected via `contributes/ast.json` using the exact same Contributes 2.0 contract open to external modules.

## 10 Public SDK TaskRefs (`yscb.ast.sdk`)

| Layer | TaskRef | TaskId | Description |
| :--- | :--- | :--- | :--- |
| L0 | `AST_PARSE_FILES_REF` | `ast.parse_files` | Batch parse VFS files or `inline_content` into `FileSymbolGraph` |
| L0 | `AST_QUERY_REGIONS_REF` | `ast.query_regions` | Fast unnamed CST `SyntaxRegion` extraction (`parent_index` ordered) |
| L0 | `AST_OUTLINE_REF` | `ast.outline` | Zero-lock hierarchical outline (`-m` folds cross-file `partial` members) |
| L0 | `AST_SLICE_PARTS_REF` | `ast.slice_parts` | Lossless symbol slicing (`outer`, `signature`, `doc`, `body`, `skeleton`, etc.) |
| L1 | `AST_STATUS_REF` | `ast.status` | O(1) lock-free generation, dirty counts, and grammar availability snapshot |
| L1 | `AST_SYNC_REF` | `ast.sync` | Two-phase incremental relink or `--rebuild` under `ast:db` (`PREEMPT`) |
| L1 | `AST_CLEAN_REF` | `ast.clean` | `COLD_ONLY` + `CONDITIONAL` purge of `index.db` and space cursors |
| L1 | `AST_RESOLVE_REF` | `ast.resolve` | Deterministic selector disambiguation (`RESOLVED`/`OVERLOAD_GROUP`/`AMBIGUOUS`/`NOT_FOUND`) |
| L1 | `AST_QUERY_NODES_REF` | `ast.query_nodes` | Orthogonal symbol query (`--min-lines`, `--orphans-only`, `--include-markup`, `--since-gen`) |
| L1 | `AST_TRAVERSE_EDGES_REF` | `ast.traverse_edges` | Cycle-safe SQLite `WITH RECURSIVE` traversal + polymorphic override expansion |

Domain event: `AST_INDEX_UPDATED_EVENT` (`ast.index_updated`, emitted only when `ast_generation` advances or after `clean`; silent on `noop`).

## 12 CLI Subcommands

- **L0**: `outline`, `slice`
- **L1 Direct**: `find` (`ast.query_nodes`), `traverse` (`ast.traverse_edges`), `status`, `sync`, `clean`
- **L1 Semantic Facades**: `callers`, `callees`, `impact`, `hierarchy`, `refs`

## Extending `ast` via `contributes/ast.json`

External modules may contribute to flat extension points `spaces` (`list[str]`) and `languages` (`dict[str, LanguageSpec]`):

- **Tree-sitter grammar**: Set `venv_group: "ast"` in `manifest.json`, declare `grammar`, `query_files`, and/or `region_query_files` (with optional `inline: InlineGrammarSpec`).
- **Non-Tree-sitter parser**: Set `parser_task: "<module>.<task>"` accepting `CustomParseInput` and returning `ParseFilesOutput`.
- **Semantic overlay refiner**: Append `<module>.<task>` to `post_parse_tasks` on any language (accepts `PostParseRefineInput`, returns `ParseFilesOutput`; never invoked by `ast.query_regions`).
- **Explicit dialect**: Set `extensions: []` (e.g. `aw-markdown`) and invoke with explicit `FileParseItem(language="...")`.
