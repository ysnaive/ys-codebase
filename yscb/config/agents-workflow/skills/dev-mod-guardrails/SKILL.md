---
name: dev-mod-guardrails
description: "Verify first-party module invariants, isolation boundaries, locking/cache rules, and build/deploy order before editing or debugging yscb/source/{core,dev,ast,agents-workflow,agents-workflow-coding,knowledge-db,vscode-support}/ or root yscb.py."
---

# First-Party Module Development Guardrails (`dev-mod-guardrails`)

Load the module-specific invariant reference below BEFORE modifying or debugging any first-party module under `yscb/source/` or root `yscb.py`.

> [!IMPORTANT]
> **Anti-Over-Exploration**: Read **ONLY** the single matching `./references/<mod>.md` for the module you are modifying. **NEVER** read all 7 references unless a cross-module contract change explicitly spans multiple modules.

## Module Reference Routing

| Target Path | Module Reference (Read ONLY Matching Row) |
| :--- | :--- |
| `yscb/source/core/` or root `yscb.py` | [core.md](./references/core.md) |
| `yscb/source/dev/` | [dev.md](./references/dev.md) |
| `yscb/source/ast/` | [ast.md](./references/ast.md) |
| `yscb/source/knowledge-db/` | [kdb.md](./references/kdb.md) |
| `yscb/source/agents-workflow/` | [aw.md](./references/aw.md) |
| `yscb/source/agents-workflow-coding/` | [aw-coding.md](./references/aw-coding.md) |
| `yscb/source/vscode-support/` | [vscode-support.md](./references/vscode-support.md) |

## Shared First-Party Module Guardrails

- **Track A / Track B Lifecycle**: Follow @{skill}("manual-yscb-dev") for 3-tier isolation, pure-SDK boundaries, Contributes 2.0, Track A `@build` hot-deploy, and Track B `[GATED]` release rules.
- **`manifest.json` `/readonly` & Zero-Residue Contracts**: `module.source://*/manifest.json` is `/readonly`-locked — edit non-version fields ONLY via `@{task}("dev.manifest.set")` / `@{task}("dev.manifest.dep")` / `@{task}("dev.manifest.pip")` and NEVER hand-edit `version`. NEVER leave generated `tasks.index.json`, `config.schema.json`, or `contributes/_schema.json` in source (`STALE_CONTRACT_ARTIFACT`).
- **Standard Verify & `@build` Hot-Deploy Loop**: Run `@{task}("dev.check") <mod> --strict` → `@{task}("dev.test") <mod> -j 2` (auto-syncs sandbox, `-j 2` on Linux `virtiofs`; no prior `dev build` needed) → `@{task}("dev.build") <mod> && @{task}("core.install") <mod>@build --force` (no re-test after install).
- **Skill / Contribution Projection Order**: `aw compile`/`release` reads installed `module://`, not source — always hot-deploy `@build` FIRST after editing `assets/` or `contributes/agents-workflow.json`, then run `@{task}("agents-workflow.compile_cmd")` and `@{task}("agents-workflow.release_cmd")`.
- **Atomic Shared-Contract Switch**: When changing shared `sdk.py` DTOs, URI schemes, or extension points, build and install `@build` together with affected downstream modules.
- **Two-Tier Doc Sync**: Keep package docs (`README.md`, `assets/{usage,config}_guide.md`) and maintainer KB docs (`docs/<mod>/`) in sync on CLI, config, SDK, or extension-point changes.
