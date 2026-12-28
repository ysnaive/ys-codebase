## @{num}() Monorepo Test Execution & Sandbox Guardrails

- **Two-Stage Testing & `--all-scopes` Red Line**:
  - **Targeted Iteration First**: During development, bug-fixing, or right after writing tests, run `@{task}("dev.test") <module> -k <pattern> --no-check` (add `--no-build` if only tests changed) for fast import/assertion verification before running module regression.
  - **Default Track Sign-Off (NEVER Blanket `--all-scopes`)**: For daily dev and `code.p06` regression, run default-track `@{task}("dev.test") <module> -j 2` (`Logical + Contract`, built-in `-W error::ResourceWarning`) plus `@{task}("dev.check") --all --strict`. Run `@{task}("dev.test") <module> --all-scopes -j 2` **ONLY** on an affected module when major cross-module changes alter its core logic or contracts — NEVER routinely across all or multiple modules.
  - **`virtiofs` / SQLite WAL**: Pass `-j 2` on Linux container `virtiofs` (`/workspace`) to curb stat/WAL contention; verify zero-skip symlink and Tier 1 final runs on native Windows NTFS or native Linux filesystems.
- **Test Ownership & Isolation**: Place tests in `yscb/source/<module>/tests/test_<subsystem>.py`, subclass `LogicalTestFixture` or `WorkspaceTestFixture` from `dev.testing`, and declare tracks/limits via `@requires(...)`, `@e2e_test`, and `@test_timeout(...)`.
