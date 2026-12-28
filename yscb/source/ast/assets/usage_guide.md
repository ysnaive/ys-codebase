### `ast` — Syntax Tree, Multi-Literal Scanner & Symbol Graph Engine

- **Lockless Retrieval (L0 — instant, zero index lock)**:
  - `@{task}("ast.grep") <pattern...> [-g <pat>] [-f <path>] [--ftype <ext>] [-s <space>] [-i] [--limit N]` — Single-pass multi-literal (non-regex) scan across all registered spaces (code, tests, `/docs`, `/plans`), with 4,000-char adaptive folding and binary skipping.
  - `@{task}("ast.outline") <files...> [-v non-private] [-b static|non-static] [-k methods|fields|properties|types] [-m] [--no-doc]` — Hierarchical outlines with exact lines (`-k` comma-separated; `-m` merges cross-file `partial` members; 3-tier lossless compression > 8,000 chars).
  - `@{task}("ast.slice_parts") <file>::<fqn> [-p outer|signature|doc|body|skeleton|name|parameters|return_type] [--raw]` — Lossless symbol slicing (`<file>::<fqn>` is pure L0; `-p skeleton` folds bodies keeping true 1-based line numbers).
- **Repo-Wide Symbol Graph (L1 SQLite WAL)**:
  - `@{task}("ast.query_nodes") [query] [-f] [-s] [-l] [-k <kind[,kind...]>] [--names] [-v] [--min-lines N] [--orphans-only] [--include-markup] [--sync]` — Ranked symbol lookup with parent collapsing, oversized-method inspection, and dead-code auditing.
  - `@{task}("ast.callers")` / `@{task}("ast.callees")` / `@{task}("ast.impact")` / `@{task}("ast.hierarchy")` / `@{task}("ast.traverse_edges")` `<seeds...> [--depth N] [--sync]` — Reverse callers, forward callees (expands concrete overrides by default; disable via `--no-expand-overrides`), multi-hop impact, inheritance, and custom traversal (`--status-filter unresolved` for broken links); `@{task}("ast.refs") <seeds...> [--sync]` — 1-hop cross-space references (imports, `type_expr`, docs).
  - `@{task}("ast.status")` / `@{task}("ast.sync") [--rebuild]` — Inspect watermarks/grammars or run incremental sync/rebuild; `@{task}("ast.clean")` is `[CONDITIONAL]` `COLD_ONLY` DB reset.
