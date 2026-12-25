# YS-Codebase `agents-workflow` 2.0 Module (`aw`)

Pure-stdlib Tier 0 domain-agnostic AI Agent workflow microkernel providing a 2-stage stateless macro compiler, 3-tier multi-host publisher, and Axiom-0 Plan DAG engine (`dependencies: core >=2.0.0.0, ast >=2.0.0.0`; optional `dev >=2.0.0.0`).

## Architecture Overview

- **2-Stage Stateless Macro Compiler (`aw compile` / `aw release`)**:
  - **Stage 1 (Static Composition)**: Resolves `@{ignore}`, `@{slot}`, and `@{include}` across installed modules and `config://agents-workflow/contribute.json` in dependency topology order.
  - **Stage 2 (Semantic Rendering)**: Evaluates `@{literal}`, `@{if}`, `@{path}`, `@{locale}`, `@{skill}`, `@{task}`, `@{aw.workflows_catalog}`, and custom macros, runs 9 static integrity gates, and materializes 3 tiers: workspace singletons (`standard://`, `template://`), host-specific skill directories, and injected host entry files (`AGENTS.md` / `CLAUDE.md`) with manifest diffing and readonly protection.
- **4 Built-in Host Targets (`aw target`)**:

| Target ID | Dialect | Skills Directory | Entry File (`mode: inject`) |
| :--- | :--- | :--- | :--- |
| `antigravity` *(default)* | `nouns-antigravity` | `.agents/skills` | `AGENTS.md` |
| `claude` | `nouns-claude` | `.claude/skills` | `CLAUDE.md` |
| `opencode` | `nouns-opencode` | `.opencode/skills` | `AGENTS.md` |
| `codex` | `nouns-codex` | `.agents/skills` | `AGENTS.md` |

- **Axiom-0 Plan DAG Engine (`aw plan`)**: Every active plan stores its entire state in a Git-trackable `plan.md` single-frontier ledger under `workflow.plans://`. Gate verification (`aw plan check`) re-validates passed steps and greedily advances frontier gates. Built-in workflows include `aw.research` (3-step research report) and `aw.batch` (multi-sub-plan orchestration), alongside standalone steps (`aw.discuss`, `aw.revision`, `aw.handoff`, `aw.todo`, `aw.sub-plan`, `aw.close`).

## CLI Reference

| Command Group / Subcommand | Security | Description |
| :--- | :--- | :--- |
| `aw compile [--target <id>]` | `[SAFE]` | Dry-run compile all workflow assets and run 9 static validation gates. |
| `aw release [--dry-run] [-f/--force]` | `[SAFE]` | Materialize compiled standards, templates, skills, and host entry blocks. |
| `aw list [skills\|standards\|templates\|slots\|macros\|targets]` | `[SAFE]` | Inspect aggregated workflow assets and registries. |
| `aw target list` / `add` / `remove` / `set` | `[SAFE]` / `[CONDITIONAL]` | Inspect or update active IDE/CLI projection targets (`add`/`remove`/`set` materialize delta). |
| `aw workflow list` / `show <id>` | `[SAFE]` | List registered workflows/steps/wires or preview a flattened workflow DAG. |
| `aw plan new` / `add` / `insert` / `check` (`verify`) / `status` / `current` / `set-active` / `resume` / `search` | `[SAFE]` | Create, extend, verify, inspect, resume, and search Axiom-0 plan ledgers. |
| `aw plan archive <plan>` | `[CONDITIONAL]` | Verify completion and archive a top-level plan into `workflow.archived://`. |
| `aw plan override <plan> [--skip \| --truncate]` | `[GATED]` | Override ledger frontier by skipping (`[-]`) or truncating trailing steps. |
| `aw todo list` / `add` / `promote` | `[SAFE]` | Manage monotonically numbered `TODO-XX` backlog items. |
| `aw roadmap list` / `promote` | `[SAFE]` | List long-term roadmap proposals and promote them into active plans. |
| `aw queue list` / `add` / `insert` / `pop` / `remove` | `[SAFE]` | Manage optional zero-footprint `QUEUE.md` (auto-deleted when emptied). |

## Quickstart

```bash
python3 yscb.py aw target list
python3 yscb.py aw target add claude
python3 yscb.py aw compile
python3 yscb.py aw release
python3 yscb.py aw workflow list
python3 yscb.py aw plan status
```

## Configuration (`config://agents-workflow`)

Supports team defaults in `config.project.json` and per-developer overrides in `config.local.json`:

| Key | Default | Description |
| :--- | :--- | :--- |
| `release_targets` | `["antigravity"]` | Active host projection target IDs. |
| `language` | `"zh"` | Active locale for compiled standards and skills. |
| `skill_prefix` / `skill_postfix` | `""` / `""` | Optional naming affixes applied to projected skill IDs. |
| `enable_entry_projection` | `true` | Toggle managed block injection into host entry files (`AGENTS.md` / `CLAUDE.md`). |
| `cli_prefix` | `"auto"` | CLI invocation prefix resolved by `@{task}` macros (`"auto"` detects host launcher). |
| `paths.{plans,archived,roadmap,docs}` | `project://plans`, `.../archived`, `.../roadmap`, `project://docs` | Semantic URI bindings for `workflow.{plans,archived,roadmap,docs}://`. |

## Extension Points & Public SDK

- **Contributes (`contributes/agents-workflow.json` or `config://agents-workflow/contribute.json`)**:
  - **Packaging**: `skills`, `standards`, `templates`, `tokens`, `inserts`, `macros`, `targets`.
  - **Workflow DAG**: `steps`, `workflows`, `wires` (global `"*"` or workflow-scoped `after`/`before` wiring).
- **Public SDK (`yscb.agents_workflow.sdk`)**: Exposes `AW_VERIFY_MARKDOWN_REF`, plan hook DTOs (`PlanPrepareRequest`/`Result`, `PlanGateRequest`/`Result`, `PlanResumeRequest`/`Result`), macro DTOs (`MacroEvalRequest`/`Result`), and events `AW_STEP_PASSED_EVENT`, `AW_PLAN_COMPLETED_EVENT`, `AW_PLAN_ARCHIVED_EVENT`.
