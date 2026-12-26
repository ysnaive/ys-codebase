# YS-Codebase `knowledge-db` 2.0 Module (`kdb`)

Pure-stdlib Tier 0 header-driven Markdown documentation governance and bidirectional domain lexicon engine (`dependencies: core >=2.0.0.0, ast >=2.0.0.0`; optional `agents-workflow >=2.0.0.0`).

> [!NOTE]
> `knowledge-db` 2.0 has zero third-party `pip` dependencies. All local state under `storage.local://knowledge-db/` (`index.db`) is a disposable cache that rebuilds losslessly from version-controlled Markdown files and `storage://knowledge-db/lexicon.json`.

## Core Capabilities

- **Managed / Unmanaged Dual-Table Inventory (`kdb docs list`)**: Classifies Markdown files across explicit opt-in document spaces into `managed_docs` (top YAML Frontmatter with signature keys `doc_type`/`source_paths`/`related_docs` plus `status`/`last_updated`) and `unmanaged_docs`, with automatic directory folding when results exceed 30 files.
- **Deterministic `D1`–`D4` Static Governance + Custom Checkers (`kdb docs check`)**:
  - `D1`: Frontmatter schema compliance (open-tag `doc_type`: any non-empty `doc_type` is accepted as a tag).
  - `D2`: Existence of declared `source_paths` and `related_docs` targets.
  - `D3`: Relative Markdown links and GitHub-Flavored Markdown `#anchor` target resolution.
  - `D4`: Scoped backtick member drift check (`` `Type.Member` ``) verified against the `ast` symbol graph (reported as `WARN` by default; promoted to `ERROR` with `--strict`).
  - `CUSTOM_RULE`: Extensible downstream `@task` checkers declared via `contributes.knowledge-db.checkers`.
- **Bidirectional Domain Lexicon (`kdb means` / `kdb lexicon`)**: Merges read-only contributed base entries with Git-tracked `storage://knowledge-db/lexicon.json`, supporting definitions, bidirectional `synonyms`, directional `aliases`, and associative `related` terms. Batch lookups via `kdb means <terms...>` always return exit code `0` (including unknown terms) so chained commands do not abort.
- **Workflow Gate (`kdb.sync-docs`)**: When `agents-workflow` is installed, automatically wires `kdb.sync-docs` (`knowledge-db.gate_sync_docs`) after `code.p06` and before `code.p07` to surface impacted managed docs and enforce zero `D1`–`D4` errors before closeout.

## CLI Reference

| Command | Security | Description |
| :--- | :--- | :--- |
| `kdb docs list [path_prefix...] [--scope=all\|managed\|unmanaged] [--space=<id>] [--status=<st>] [--full]` | `[SAFE]` | List managed and unmanaged Markdown inventory across registered doc spaces. |
| `kdb docs check [path_prefix...] [--strict]` | `[SAFE]` | Run deterministic `D1`–`D4` validation and stamp `last_docs_check_gen` on clean full-workspace runs. |
| `kdb means <terms...> [--exact]` | `[SAFE]` | Batch-lookup one or more domain terms, synonyms, aliases, and related terms (exit `0` on misses). |
| `kdb lexicon list` | `[SAFE]` | List merged contributed base and Git-tracked project lexicon entries. |
| `kdb lexicon add <term> -d "<def>" [--synonyms "..."] [--aliases "..."] [--related "..."]` | `[CONDITIONAL]` | Add a new domain term to `storage://knowledge-db/lexicon.json` (rejects internal design-note / decision-record IDs). |
| `kdb lexicon set <term> [-d "..."] [--synonyms "..."] [--aliases "..."] [--related "..."]` | `[CONDITIONAL]` | Create or update a project lexicon entry. |
| `kdb lexicon remove <term>` | `[CONDITIONAL]` | Remove a project-defined term from `storage://knowledge-db/lexicon.json`. |
| `kdb status` | `[SAFE]` | Lock-free O(1) snapshot of doc space watermarks, counts, and lexicon statistics. |
| `kdb clean [space \| --all]` | `[CONDITIONAL]` | `COLD_ONLY` safe purge of `index.db` or a single doc space. |

## Quickstart

```bash
python3 yscb.py kdb status
python3 yscb.py kdb docs list --scope=managed
python3 yscb.py kdb docs check --strict
python3 yscb.py kdb means ManagedDoc DocSpaces
python3 yscb.py kdb lexicon add "MyTerm" -d "Concise domain definition" --synonyms "AliasA,AliasB"
```

## Configuration & Extension Points

- **Runtime Config (`config://knowledge-db/config.project.json`)**:
  - `paths.docs` (default `project://docs`): Workspace documentation root bound to `kdb.docs://` and the `/docs` space.
  - `max_rendered_issues` (default `25`): Maximum validation issues expanded per `kdb docs check` run before folding remaining diagnostics.
- **Contributes (`contributes/knowledge-db.json` or `config://knowledge-db/contribute.json`)**:
  - `spaces`: Explicit opt-in `core.space` IDs scanned for Markdown docs (`knowledge-db` registers `/docs`; `agents-workflow` adds `/plans`).
  - `doc_types`: Registered domain `doc_type` taxonomy (open-tag model: `knowledge-db` ships `[]` by default; unregistered non-empty `doc_type` values are accepted as tags).
  - `checkers`: Declarative downstream `@task` document checkers (`DocCheckHookRequest -> DocCheckHookResult`, `MergeStrategy.MERGE`, project override via `enabled: false`) invoked during `kdb docs check` and `kdb.sync-docs`.
  - `lexicon`: Read-only base domain terminology entries (`definition`, `synonyms`, `aliases`, `related`).
- **Public SDK (`yscb.knowledge_db.sdk`)**: Exposes `KDB_MEANS_REF`, `KDB_DOCS_LIST_REF`, `KDB_DOCS_CHECK_REF`, `KDB_STATUS_REF`, `DocCheckHookRequest`, `DocCheckHookResult`, and `DocCheckCategory.CUSTOM_RULE`.

## Further Reading

- Quick usage card: [assets/usage_guide.md](assets/usage_guide.md)
- Configuration guide: [assets/config_guide.md](assets/config_guide.md)
- Agent skill manual: [assets/skills/manual-kdb/SKILL.md](assets/skills/manual-kdb/SKILL.md)
