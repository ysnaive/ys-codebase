# YS-Codebase `knowledge-db` 2.0 Module (`kdb`)

Pure-stdlib Tier 0 header-driven Markdown documentation governance and bidirectional domain lexicon engine (`dependencies: core >=2.0.0.0, ast >=2.0.0.0`; optional `agents-workflow >=2.0.0.0`).

> [!NOTE]
> `knowledge-db` 2.0 has zero third-party `pip` dependencies. All local state under `storage.local://knowledge-db/` (`index.db`) is a disposable cache that rebuilds losslessly from version-controlled Markdown files, configuration, and `storage://knowledge-db/lexicon.json`.

## Core Capabilities

- **Native Docs Root & Domain-Agnostic Governance (`kdb.docs://`, `/docs`, `standards-docs`)**: Owns the `kdb.docs://` URI scheme (bound to `paths.docs`, default `project://docs`), registers the `/docs` space, and ships the domain-agnostic `standards-docs` skill with the `STANDARDS_DOCS_DOMAIN_GUIDES` extension slot.
- **Managed / Unmanaged Dual-Table Inventory (`kdb docs list`)**: Classifies Markdown files across explicit opt-in document spaces into `managed_docs` (leading YAML Frontmatter containing any signature key: `doc_type`, `source_paths`, or `related_docs`) and `unmanaged_docs` (zero errors), with automatic directory folding when a table exceeds 30 files.
- **Deterministic `D1`–`D4` Static Governance + Custom Checkers (`kdb docs check`)**:
  - `D1` (`D1_HEADER_SCHEMA`): Frontmatter schema compliance (`doc_type` open-tag: any non-empty string is accepted; `status` in `draft|active|deprecated|archived`; array types; `YYYY-MM-DD` `last_updated`).
  - `D2` (`D2_SOURCE_PATH_MISSING`): Existence and workspace-relative safety of declared `source_paths`.
  - `D3` (`D3_BROKEN_LINK_OR_ANCHOR`): Workspace-relative resolution of `related_docs`, Markdown links/images, and GitHub-Flavored Markdown `#anchor` heading slugs.
  - `D4` (`D4_BROKEN_SYMBOL_ANCHOR` & `D4_STALE_MEMBER_REF`): AST verification of `#Symbol` anchors (`ERROR`) and scoped backtick `` `Type.Member` `` references against bound `source_paths` types and their 8-level inheritance chain (`WARN` by default; promoted to `ERROR` with `--strict`).
  - `CUSTOM_RULE`: Extensible downstream `@task` checkers declared via `contributes.knowledge-db.checkers` (Fail-Closed: misconfigured or failing enabled checkers emit `checker_error:<id>` `ERROR`).
- **Bidirectional Domain Lexicon (`kdb means` / `kdb lexicon`)**: Merges read-only contributed base entries with Git-tracked `storage://knowledge-db/lexicon.json`, supporting definitions, bidirectional `synonyms`, directional `aliases`, and associative `related` terms. Batch lookups via `kdb means <terms...>` always return exit code `0` (even on misses) so chained commands (`&&`) never abort.
- **2-Phase Workflow Gate (`kdb.sync-docs`)**: When `agents-workflow` is installed, wires `kdb.sync-docs` (`knowledge-db.gate_sync_docs`) after `code.p06` and before `code.p07` (`code.full` and `code.iterate`) to first pause with impacted managed/unmanaged doc candidates, then verify zero `D1`–`D4` and `checkers` errors while surfacing any `WARN` summary on pass.

## CLI Reference

| Command | Security | Description |
| :--- | :--- | :--- |
| `kdb docs list [path_prefix...] [--scope=all\|managed\|unmanaged] [--space=<id>] [--status=<st>] [--full]` | `[SAFE]` | List managed and unmanaged Markdown inventory across registered doc spaces. |
| `kdb docs check [path_prefix...] [--strict]` | `[SAFE]` | Run deterministic `D1`–`D4` + enabled `checkers` validation and stamp watermarks on clean full-workspace runs (exit `1` on errors). |
| `kdb means <terms...> [--exact]` | `[SAFE]` | Batch-lookup domain terms, bidirectional synonyms, aliases, and substring-related terms (exit `0` on misses). |
| `kdb lexicon list [--source=contributes\|project\|merged] [-q <query>]` | `[SAFE]` | List merged contributed base and Git-tracked project lexicon entries. |
| `kdb lexicon add <term> [-d "<def>"] [--synonyms "..."] [--aliases "..."] [--related "..."]` | `[CONDITIONAL]` | Add a new domain term to `storage://knowledge-db/lexicon.json` (rejects duplicates and `DN-XX`/`DR-XX` IDs). |
| `kdb lexicon set <term> [-d "..."] [--synonyms "..."] [--aliases "..."] [--related "..."]` | `[CONDITIONAL]` | Create or partially update a project lexicon entry. |
| `kdb lexicon remove <term>` | `[CONDITIONAL]` | Remove a project-defined term from `storage://knowledge-db/lexicon.json` (read-only contributed terms are protected). |
| `kdb status [space] [-a\|--all]` | `[SAFE]` | Lock-free $O(1)$ snapshot of doc space watermarks, counts, unwatched-space warnings, and lexicon totals (also powers the read-only `yscb doctor` probe). |
| `kdb clean [space \| -a\|--all]` | `[CONDITIONAL]` | `COLD_ONLY` safe purge of `index.db` or a single doc space (with ref-counted row pruning). |

## Quickstart

```bash
python yscb.py kdb status
python yscb.py kdb docs list --scope=managed
python yscb.py kdb docs check --strict
python yscb.py kdb means ManagedDoc DocSpaces
python yscb.py kdb lexicon add "MyTerm" -d "Concise domain definition" --synonyms "AliasA,AliasB"
```

## Configuration & Extension Points

- **Runtime Config (`config://knowledge-db/config.project.json`)**:
  - `paths.docs` (default `project://docs`): Workspace documentation root bound to `kdb.docs://` and the `/docs` space.
  - `max_rendered_issues` (default `25`): Maximum validation issues expanded per `kdb docs check` run before folding remaining diagnostics (does not limit full validation or exit code).
- **Contributes (`contributes/knowledge-db.json` or `config://knowledge-db/contribute.json`)**:
  - `spaces` (`EXTEND`): Explicit opt-in `core.space` IDs scanned for Markdown docs (`knowledge-db` registers `["/docs"]`; `agents-workflow` adds `["/plans"]`).
  - `doc_types` (`EXTEND`): Registered domain `doc_type` taxonomy (open-tag model: `knowledge-db` ships `[]`; unregistered non-empty `doc_type` values are accepted as tags).
  - `checkers` (`MERGE`): Declarative downstream `@task` document checkers (`DocCheckHookRequest -> DocCheckHookResult`, project override via `enabled: false`). Downstream checker tasks MUST declare `lock=None` to avoid deadlocking on `kdb:db`.
  - `lexicon` (`MERGE`): Read-only base domain terminology entries (`definition`, `synonyms`, `aliases`, `related`).
- **Public SDK (`yscb.knowledge_db.sdk`)**: Exposes `KDB_MEANS_REF`, `KDB_DOCS_LIST_REF`, `KDB_DOCS_CHECK_REF`, `KDB_STATUS_REF`, `DocCheckHookRequest`, `DocCheckHookResult`, `DocValidationIssue`, and `DocCheckCategory.CUSTOM_RULE`.

## Further Reading

- Quick usage card: [assets/usage_guide.md](assets/usage_guide.md)
- Configuration guide: [assets/config_guide.md](assets/config_guide.md)
- Agent skill manuals: [assets/skills/manual-kdb/SKILL.md](assets/skills/manual-kdb/SKILL.md)｜[assets/skills/standards-docs/SKILL.md](assets/skills/standards-docs/SKILL.md)
