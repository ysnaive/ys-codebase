# YS-Codebase `agents-workflow` 2.0 Module (`aw`)

Pure-stdlib Tier 0 domain-agnostic AI Agent workflow microkernel providing a 2-stage stateless macro compiler, 3-tier multi-host publisher, Axiom-0 Plan DAG engine, optional VS Code read-only `Workflow & Plans` view + active-frontier Problems diagnostics, and backlog schedulers (`dependencies: core >=2.0.0.0, ast >=2.0.0.0`; optional `dev >=2.0.0.0, vscode-support >=2.0.0.0`; zero dependency on `knowledge-db`).

## Core Capabilities

- **2-Stage Stateless Macro Compiler & 3-Tier Publisher (`aw compile` / `aw release`)**:
  - **Stage 1 (Static Composition)**: Resolves `@{ignore}`, `@{slot}` (15 domain-agnostic base slots), and `@{include}` across installed modules and `config://agents-workflow/contribute.json`.
  - **Stage 2 (Semantic Rendering)**: Evaluates `@{literal}`, `@{if}`, `@{path}`, `@{locale}`, `@{lang}`, `@{skill}`, `@{task}`, `@{aw.workflows_catalog}`, post-pruning `@{num}`, and custom macros with static integrity gates, then materializes Tier 3 singletons (`aw.standard://`, `aw.template://` with `{lang}` BCP-47 fallback), Tier 2 host skills (17 built-in skills), and Tier 1 injected host entries (`AGENTS.md` / `CLAUDE.md`) with manifest diffing, soft-unmerge, and readonly protection.
- **4 Built-in Host Targets (`aw target`)**:

| Target ID | Dialect | Skills Directory | Entry File (`mode: inject`) | Trigger |
| :--- | :--- | :--- | :--- | :---: |
| `antigravity` *(default)* | `nouns-antigravity` | `.agents/skills` | `AGENTS.md` | `/{name}` |
| `claude` | `nouns-claude` | `.claude/skills` | `CLAUDE.md` | `/{name}` |
| `opencode` | `nouns-opencode` | `.opencode/skills` | `AGENTS.md` | `@{name}` |
| `codex` | `nouns-codex` | `.agents/skills` | `AGENTS.md` | `${name}` |

- **Axiom-0 Plan DAG Engine (`aw plan`)**: Every active plan stores its state in a Git-trackable single-frontier `plan.md` under `aw.plans://`. `aw plan check` re-verifies previously passed steps before greedily advancing frontier gates. Includes 2 workflows (`aw.research`, `aw.batch`), 6 standalone steps (`aw.discuss`, `aw.revision`, `aw.handoff`, `aw.todo`, `aw.sub-plan`, `aw.close`), `--auto` mode guidance switching, and backlog tools (`roadmap`, `todo`, zero-footprint `queue`).

## CLI Reference (`python yscb.py aw ...`)

| Command | Security | Description |
| :--- | :---: | :--- |
| `aw compile [--target <id>]` | `[SAFE]` | Pure-memory dry-run compilation and static validation gates. |
| `aw release [--dry-run] [-f/--force]` | `[SAFE]` | Materialize compiled standards, templates, skills, and host entry blocks. |
| `aw list [skills\|standards\|templates\|slots\|macros\|targets]` | `[SAFE]` | Inspect aggregated workflow assets and registries. |
| `aw target list` / `add\|remove\|set [--project]` | `[SAFE]` / `[CONDITIONAL]` | Inspect or update active host targets (`add`/`remove`/`set` write `config.local.json` by default and materialize deltas). |
| `aw workflow list` / `show <node>` | `[SAFE]` | List registered workflows/steps/wires or preview a flattened DAG. |
| `aw plan status\|current\|set-active\|new\|add\|insert\|check\|resume\|search` | `[SAFE]` | Inspect, create, extend, verify (`check`/`verify`), resume, and search plans. |
| `aw plan archive [plan]` | `[CONDITIONAL]` | Verify full completion (including all `sub_XX`) and archive into `aw.archived://`. |
| `aw plan override (--skip\|--truncate) -m "<reason>"` | `[GATED]` | Skip a step (`[-]`) or truncate trailing pending steps with audit reason. |
| `aw roadmap list\|promote`, `aw todo add\|list\|promote`, `aw queue list\|add\|insert\|pop\|remove` | `[SAFE]` | Manage long-term proposals, monotonic `TODO-XX` items, and zero-footprint `QUEUE.md`. |

## Quickstart

```bash
python yscb.py aw target list
python yscb.py aw target add claude
python yscb.py aw compile
python yscb.py aw release
python yscb.py aw workflow list
python yscb.py aw plan status
```

## Configuration (`config://agents-workflow`)

Supports shared defaults in `config.project.json` and developer overrides in `config.local.json`:

| Key | Default | Description |
| :--- | :--- | :--- |
| `release_targets` | `["antigravity"]` | Active host projection target IDs. |
| `auto_sync` | `true` | Auto re-materialize on workspace reload/config change (failures persist diagnostics and raise). |
| `language` | `"auto"` | Active locale tag or `"auto"` (inherits `core.locale` with BCP-47 fallback ending in `"en"`). |
| `skill_prefix` / `skill_postfix` | `""` / `""` | Optional kebab-case affixes applied to `apply_affix: true` skills. |
| `enable_entry_projection` | `true` | Toggle managed block injection into host entry files (`AGENTS.md` / `CLAUDE.md`). |
| `cli_prefix` | `"auto"` | CLI invocation prefix resolved by `@{task}` macros (`"auto"` detects host launcher). |
| `paths.{plans,archived,roadmap}` | `project://plans`, `.../archived`, `.../roadmap` | Semantic URI bindings for `aw.plans://`, `aw.archived://`, `aw.roadmap://`. |

## Extension Points & Public SDK

- **Contributes (`contributes/agents-workflow.json` or `config://agents-workflow/contribute.json`)**:
  - **Packaging (7)**: `skills`, `standards`, `templates`, `tokens`, `inserts`, `macros`, `targets`.
  - **Workflow DAG (3)**: `steps`, `workflows`, `wires` (global `"*"` or workflow-scoped `after`/`before` wiring).
- **Public SDK (`yscb.agents_workflow.sdk`)**: Exposes `AwConfig`, `AW_VERIFY_MARKDOWN_REF`, macro & plan hook DTOs (`MacroEvalRequest`/`Result`, `PlanPrepareRequest`/`Result`, `PlanGateRequest`/`Result`, `PlanResumeRequest`/`Result`), lifecycle events (`AW_STEP_PASSED_EVENT`, `AW_PLAN_COMPLETED_EVENT`, `AW_PLAN_ARCHIVED_EVENT`), and `extract_active_requirement_ids`.
