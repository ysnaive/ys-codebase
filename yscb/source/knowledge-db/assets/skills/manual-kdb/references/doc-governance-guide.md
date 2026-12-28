# Managed Document Governance & `kdb.sync-docs` Sync Guide

## @{num}() Managed Classification, `D1`–`D4`, and Downstream `checkers`

- Any `.md` file with YAML frontmatter containing `doc_type`, `source_paths`, or `related_docs` enters `managed_docs` and is checked by `@{task}("knowledge-db.docs_check")` across **`D1`–`D4`** (header `doc_type`/`status` & schema, `source_paths`, `related_docs`/body links & anchors, AST symbol anchors) plus registered `contributes.knowledge-db.checkers`.
- **Open-Tag `doc_type`**: `knowledge-db` binds no domain `doc_type` (`doc_types: []`); any non-empty string is valid. Downstream modules or `config://knowledge-db/contribute.json` register standard taxonomies; unregistered values load verbatim as tags (0 ERROR / 0 WARN).
- `.md` files with only `name`/`description` (e.g. `SKILL.md`) or no frontmatter enter `unmanaged_docs` (searchable, 0 errors).
- `status: deprecated | archived` checks `D1` only, exempting `D2`–`D4` and downstream checkers.

## @{num}() Two-Stage `kdb.sync-docs` Gate@{if.begin}(module="agents-workflow-coding") (`code.full` / `code.iterate`: `code.p06` → `kdb.sync-docs` → `code.p07`)@{if.end}()

1. **1st `@{task}("agents-workflow.plan_check")` (Breakpoint)**: Returns `NOT_STARTED`, scans plan-referenced paths, and lists candidate affected managed docs (or relevant unmanaged candidates if 0 managed match). Read every candidate per @{skill}("standards-docs") and update stale prose, tables, `source_paths`, `related_docs`, and `last_updated`@{if.begin}(has_skill="manual-ast") (use @{skill}("manual-ast") to verify symbol anchors)@{if.end}().
2. **Lexicon Update**: Record new domain terms or abbreviations in `storage://knowledge-db/lexicon.json` via `@{task}("knowledge-db.lexicon_add")` or `@{task}("knowledge-db.lexicon_set")` (never `DN-XX`/`DR-XX`).
3. **2nd+ `@{task}("agents-workflow.plan_check")` (Static Validation)**: Runs repo-wide `D1`–`D4` and enabled downstream `checkers`. Any `ERROR` returns `FAIL`; `0 ERROR` returns `PASS` (forwarding `WARN` hints) and advances. Subsequent runs changing only `@{path}("aw.plans://")` with unchanged config/checkers fast-pass without re-stopping.
