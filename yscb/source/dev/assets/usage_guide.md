### `dev` — Module Scaffolding, Compliance, Sandbox Testing & Release

- **Scaffold & Audit**:
  - `@{task}("dev.create") <name> [--desc "..."]` — Scaffold Core 2.0 module in `module.source://<name>/`.
  - `@{task}("dev.check") [<module> | --all] [--strict] [--static-only]` — Audit Manifest v2, SDK imports, host isolation, Contributes schemas, and contracts.
- **Build, Test & Hot-Deploy**:
  - `@{task}("dev.build") [<module> | --all] [--release] [--no-check] [--no-clean]` — Compile contracts in memory into deterministic `<ver>.build.zip` (deploy via `@{task}("core.install") <module>@build --force`) or clean `<ver>.zip` under `module.release://` (`--release`, zero state mutation).
  - `@{task}("dev.test") [<module> | --all] [-k <expr>] [--e2e|--stress|--perf|--manual|--full|--all-scopes] [--no-build] [--no-check]` — Run isolated sandbox tests (default `Logical + Contract`, `-W error::ResourceWarning`).
- **Manifest, Changesets & Release**:
  - `@{task}("dev.manifest.show")` / `@{task}("dev.manifest.set")` / `@{task}("dev.manifest.dep")` / `@{task}("dev.manifest.pip")`, `@{task}("dev.change.add")` / `@{task}("dev.change.list")`, `@{task}("dev.release_check")` (`[GATED]`: `@{task}("dev.bump")`, `@{task}("dev.change.clear")`, `@{task}("dev.index_patch")`; `--dry-run` is pre-approved).
