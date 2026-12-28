### `knowledge-db` (`kdb`) — Managed Doc Governance & Domain Lexicon

- **Doc Inventory & Checks**: `@{task}("knowledge-db.docs_list") [path_prefix...] [--scope=managed|unmanaged] [--full]`, `@{task}("knowledge-db.docs_check") [path_prefix...] [--strict]` (validates `D1`–`D4` + downstream `checkers`; see @{skill}("standards-docs"), @{skill}("manual-kdb")).
- **Lexicon**: `@{task}("knowledge-db.means") <term...>` (missing terms exit `0`), `@{task}("knowledge-db.lexicon_list")`, `@{task}("knowledge-db.lexicon_add")`, `@{task}("knowledge-db.lexicon_set")`.
- **Status / Reset**: `@{task}("knowledge-db.status")` (`@{task}("knowledge-db.clean")` is `[CONDITIONAL]` `COLD_ONLY` DB reset).
