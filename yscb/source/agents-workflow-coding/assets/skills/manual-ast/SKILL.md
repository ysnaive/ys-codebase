---
name: manual-ast
description: "Retrieve code/doc structure via AST 2.0: multi-literal scan (grep), symbol lookup (find), outline, lossless slicing, and call/ref/impact graphs. Trigger BEFORE cross-file search, reading large files (over 150L), or locating symbols and callers."
compatibility: "Requires installed YSCB ast module (Tier-1 ast venv) for managed spaces."
---

# Code Structure, Multi-Literal Scan & Symbol Graph (`manual-ast`)

Use `ast` 2.0 for cross-space batch retrieval, tiered structural reading, and deterministic reference analysis with exact line numbers.

## @{num}() Core Exploration Funnel

@{slot}("MANUAL_AST_TOOLS")

| Stage | Command | Rules & Usage |
| :--- | :--- | :--- |
| **1A: Multi-Literal Batch Scan** | `@{task}("ast.grep") "<t1>" "<t2>" [-g "<t3>"] [-f <file>] [--ftype <ext>] [-i]` | Single-RPC lock-free scan across all managed spaces (including `docs/`, auto-folded). **MUST pass `-g "<term>"` for dash-prefixed literals** (e.g., `-g "--all-scopes"`). |
| **1B: Symbol Lookup** | `@{task}("ast.query_nodes") "<query>" [-f <file>] [-s <space>] [-k <kind,...>] [-v <vis>]` | Ranked exact > prefix > substring; folds members into matched containers (use `.`/`::` or `-k method,field` to expand). |
| **1.5: Structural Outline (L0)** | `@{task}("ast.outline") <files...> [-v non-private] [-k methods\|fields\|properties\|types] [-m]` | Lists all symbols and real line ranges across multiple files in one lock-free call (8K lossless folding). Pass `-m` to merge when `[Partial Siblings]` appears. |
| **2: Tiered Precision Reading** | `@{task}("ast.slice_parts") "<p1>::<fqn1>" ["<p2>::<fqn2>" ...] [-p outer\|signature\|doc\|body\|skeleton]` | **`<=150L` files**: read directly in one shot (skip `outline`). **`>150L` files**: run `ast outline` first; for read-only reference/interface/test checks, use one multi-target `ast slice` or `<=120L` range read (**NEVER bulk-read unmodified reference files**); for confirmed edit targets, read the full `outline` `Lstart-Lend` range in one turn (NEVER nibble 50L/turn). |
| **3: Reference & Impact Guard** | `@{task}("ast.refs") "<sel>"` \| `@{task}("ast.callers") "<sel>"` \| `@{task}("ast.impact") "<sel>" [--depth 3]` | **MUST run before changing public APIs or deleting code** to inventory callers, explicit `import`s, and `type_expr` refs; pair with `@{task}("ast.grep")` for dynamic strings/reflection. |

## @{num}() Advanced Graph, Selectors & Index State

- **Advanced Graph**: `@{task}("ast.callees") "<sel>"` (downstream) \| `@{task}("ast.hierarchy") "<sel>" [-d both\|in\|out]` (inheritance) \| `@{task}("ast.traverse_edges") "<sel>" [--status-filter unresolved]` (edges) \| `@{task}("ast.query_nodes") --min-lines <N>` / `--orphans-only` (health).
- **Selectors**: `[kind ] [<path>::]<qualified_name>[(param_types)][#ordinal]`. `<path>::<fqn>` takes the lock-free L0 fast path; prepend `<path>::` on cross-file `[AMBIGUOUS]`.
- **Spaces & Index**: omit `-s` by default (spans all managed spaces); inspect via `@{task}("ast.status")`; append `--sync` or run `@{task}("ast.sync")` after large edits; `@{task}("ast.clean")` is `[CONDITIONAL]`.
- **Unmanaged Spaces**: for unindexed files outside managed spaces, fall back to read-only file listing and targeted single-file range reads.

@{slot}("MANUAL_AST_GUIDES")

## Common Gotchas

- **Dash-prefixed literals**: MUST pass `-g "<term>"` in `@{task}("ast.grep")` (e.g., `-g "--all-scopes"`); bare leading dashes are parsed as CLI flags.
- **No 50L nibbling on edit targets**: for confirmed `>150L` edit targets, read the full `outline` `Lstart-Lend` range in one turn instead of incremental 50L chunks.
- **Dynamic-string blind spot**: `@{task}("ast.refs")` / `@{task}("ast.callers")` only see static AST edges; always pair with `@{task}("ast.grep")` for reflection, config keys, and string-dispatched hooks.
