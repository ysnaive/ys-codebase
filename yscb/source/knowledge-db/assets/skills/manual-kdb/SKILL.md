---
name: manual-kdb
description: "knowledge-db 2.0 doc governance and domain lexicon: inventory docs (docs list), run D1-D4 frontmatter/link/symbol checks (docs check), and query/edit terms (means/lexicon). Trigger when listing docs, validating Markdown anchors, or maintaining domain terminology."
---

# Knowledge-Base Static Governance & Domain Lexicon (`manual-kdb`)

Manages **Markdown document inventory, `D1`–`D4` static checks, and the bidirectional domain lexicon** (see @{skill}("standards-docs") for doc layering@{if.begin}(has_skill="manual-ast"); use @{skill}("manual-ast") for cross-file keyword/symbol search@{if.end}()).

## @{num}() Intent Routing Matrix

| Intent | Command | Notes |
| :--- | :--- | :--- |
| **Doc Inventory** | `@{task}("knowledge-db.docs_list") [path_prefix...] [--scope=all\|managed\|unmanaged] [--space=<id>] [--full]` | Auto-collapses by dir above 30 docs; pass a prefix (e.g. `docs/ModuleA`) to expand one subtree |
| **`D1`–`D4` Check** | `@{task}("knowledge-db.docs_check") [path_prefix...] [--strict]` | Batch-checks prefixes for frontmatter, `source_paths`, relative links, and `` `Type.Member` `` liveness (no prefix = full repo, auto-collapsed) |
| **Lexicon Lookup / Edit** | `@{task}("knowledge-db.means") <term...> [--exact]` \| `@{task}("knowledge-db.lexicon_add") "<term>" -d "<definition>" [--synonyms "a,b"] [--aliases "c,d"] [--related "e,f"]` | `means` batch-queries and exits `0` on missing terms (`&&`-safe); update via `@{task}("knowledge-db.lexicon_set")`; reject `DN-XX`/`DR-XX` |
| **Status / Reset** | `@{task}("knowledge-db.status")` | `docs list/check` auto-sync incrementally; `@{task}("knowledge-db.clean")` is `[CONDITIONAL]` DB reset |

## @{num}() Governance & `kdb.sync-docs` Gate

- See [doc-governance-guide.md](./references/doc-governance-guide.md) for managed classification, `D1`–`D4` rules, and the two-stage `kdb.sync-docs` gate.
