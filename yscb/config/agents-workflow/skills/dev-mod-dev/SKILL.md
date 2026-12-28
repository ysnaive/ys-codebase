---
name: dev-mod-dev
description: Dev 2.0 toolchain guardrails (manifest.json /readonly, zero-residue contracts, Fail-Closed gated_allow_rules, dev.testing ResourceWarning/virtiofs, audit cache, SDK identity). Trigger when: before editing or debugging yscb/source/dev/ (source, dev/testing/, contributes/, assets/, templates).
---

# `dev` 2.0 Module Maintenance Guardrails (`dev-mod-dev`)

Verify all six invariant dimensions below before modifying `yscb/source/dev/`; see @{skill}("manual-yscb-dev") for the general module dev workflow.

## @{num}() Config, Modes, and CLI Switch Traps

- **`check.rule_overrides["dev"]` Full-Replacement Risk**: Setting `rule_overrides["dev"]` in `config://dev/config.project.json` replaces all of `sdk.py`'s `_default_check_rule_overrides()`; it MUST keep all 6 bridge rules (incl. `FORBIDDEN_UNMANAGED_THREAD` for `dev/tester.py` and `dev/testing/requirements.py`), or `dev check dev` fails immediately.
- **`dev check` Switches**: `--static-only` skips `core.compile_contracts` and external `check_validators`; `--strict` promotes `WARN` to non-zero exit; `--all` enables the `workspace-launcher` gate (`yscb.host://yscb.py` and `project://scripts/bootstrap_cabin.py`).
- **`dev test` Tracks**: Default runs `Logical + Contract`; lone `--e2e`/`--stress`/`--perf`/`--manual` runs ONLY that track; `--full` = `Logical+Contract+E2E+Stress`; `--all-scopes` adds `Performance` (excl. `Manual`). `executed == 0` fails unless `--allow-empty`; `--perf` enforces 0-skip; omitting `--network` injects `YSCB_OFFLINE=1`.
- **`dev release` Modes**: `--dry-run` writes nothing (pre-allowed via `gated_allow_rules`); `--sync-launcher` tunnels writes to `module.release://yscb.py` and `.sha256` ONLY when not `--dry-run` and all releases succeed.

## @{num}() Co-Evolution & Hidden Coupling

- **SDK Single Class Identity**: Define all public DTOs, `DevConfig`, `TaskRef`, `DEV_EXTENSION_POINTS`, and `DEV_MODULE_RELEASED_EVENT` solely in `sdk.py` and re-export in `dev/models.py` from `yscb.dev.sdk`; NEVER duplicate dataclasses (splits `_yscb_v2_sdk_*` identity).
- **Three-Way Bridge File List Sync**: When changing exempted files in `dev/testing/` or `dev/tester.py`, sync `sdk.py` (`_default_check_rule_overrides`), `configurable/config.project.json.tmpl`, and monorepo `yscb/config/dev/config.project.json`.
- **Two-Tier Doc Sync**: Sync `docs/dev/{spec,reference,toolchain}.md`, bundled `README.md`, and `assets/*_guide.md` when CLI flags, the 47 rules (incl. `INVALID_ONBOARDING_COMMAND`), or `DevConfig` change (`DOCS_PATH_POLLUTION` and `DOCS_INTERNAL_TAG_POLLUTION` forbid internal tags or source paths in downstream docs).

## @{num}() Isolation & Optional Dependency Gates

- **Tier 0 Stdlib-Only + Pure SDK**: Import ONLY Python 3.11+ stdlib and `core.surface.sdk(.advanced)` (no internal `core.*`, third-party packages, `git` subprocesses, or `pickle`); `sdk.py` forbids relative imports and internal deps (`SDK_PURITY_VIOLATION`).
- **Zero Module-Name Special-Casing**: `checker.py` and `ast_rules.py` MUST NOT branch on `mod_id == "core"` or `"dev"`; launcher auditing uses pure `ScopedVfs` probing.
- **`manual-yscb-dev` Optional Skill Guard**: Keep the conditional guard around `standards-docs` in `yscb/source/dev/assets/skills/manual-yscb-dev/SKILL.md`:
  `@{literal.begin}()@{if.begin}(has_skill="standards-docs") (see @{skill}("standards-docs"))@{if.end}()@{literal.end}()`
  so `aw compile` stays zero-error without `knowledge-db` / `standards-docs`.

## @{num}() Locks, Caches, Events, and Platform Constraints

- **Two-Layer Audit Cache**: In-memory `_py_audit_cache` (cap `2048`) + `cache://dev/py_audit_cache.json`, keyed by `_compute_py_audit_engine_fp()` (`KNOWN_RULE_IDS` count + `_PY_AUDIT_ENGINE_URIS`: `ast_rules.py`, `checker.py`, `discovery.py`); append any newly split rule file to that list.
- **`-W error::ResourceWarning` & `virtiofs` `-j 2`**: `dev/tester.py` spawns workers with `-X utf8 -B -W error::ResourceWarning` plus `_UnitTestResult` (`sys.unraisablehook` + `gc.collect()`) and `LogicalTestFixture.tearDown()` leak capture — NEVER remove. Pass `-j 2` on Linux `virtiofs` (default cap 8 amplifies stat/WAL timeouts); timeout precedence: method `@test_timeout` > `@stress_test` > class > defaults `30,000ms`/`60,000ms` (hard cap `300s`).
- **Deterministic Zip & Safe Sandbox Cleanup**: `dev/builder.py` MUST pin `ZipInfo.create_system = 3`, `(2020, 1, 1, 0, 0, 0)`, and `0o644 << 16` (identical Windows/Linux SHA-256); clean sandbox `.venv/` ONLY via `delete_sandbox_tree()` → `safe_rmtree_sandbox()`, NEVER `shutil.rmtree` (prevents symlink/NTFS junction traversal).
- **Release Commit Point & Retention**: Emit `DEV_MODULE_RELEASED_EVENT` (`ordered=True`) and clean `.changes/` ONLY after `committed = True` (`manifest.json` + `<ver>.zip` + `index.json` persisted); `ReleaseRetentionConfig` MUST count `yanked: true` versions first before pruning.

## @{num}() Silent API & Security Invariants

- **`manifest.json` `/readonly` Lock**: `contributes/core.json` locks `module.source://*/manifest.json` and `module.release://**`; edit non-version fields ONLY via `@{task}("dev.manifest.set")` / `@{task}("dev.manifest.dep")` / `@{task}("dev.manifest.pip")`, NEVER hand-edit `version`.
- **Zero-Tombstone Contracts**: `tasks.index.json`, `config.schema.json`, and `contributes/_schema.json` compile in memory only; NEVER leave them in `module.source://<mod>/` (`STALE_CONTRACT_ARTIFACT`).
- **Fail-Closed `gated_allow_rules` Regexes**: In `contributes/core.json`, NEVER widen `dev.install_local_build` (`^install(?: [a-z0-9_-]+@build)+(?: --force)?(?: --offline)?$`) or `dev.release_dry_run` (`^dev release(?: [a-z0-9_-]+)?(?: --all)?(?: --all-scopes)? --dry-run(?: --sync-launcher)?(?: --with-tests)?$`) to wildcards (protects `--provider`/`--ignore-sha256` and live release gates).
- **Worker SDK & Anti-Bare-Unittest**: Append `_SandboxSdkMetaFinder` at the tail of `sys.meta_path` (never preempt `ProtectedModuleLoader`); `LogicalTestFixture.setUp()` enforces `YSCB_DEV_TEST_WORKER_CONTEXT_FILE`.

## @{num}() Build, Test, and Release Order

- **Track A Loop**: `dev check dev --strict` → `dev test dev -j 2` (auto-syncs `@build`, no prior `dev build` needed; `--no-build` reuses existing bundle) → `dev build dev && install dev@build --force` (no re-test needed after install).
- **Contributed Assets**: After editing `yscb/source/dev/assets/` or `contributes/`, run `dev build dev && install dev@build --force` BEFORE `aw compile` / `aw release`.
- **Track B `[GATED]`**: Live `dev release` (non-`--dry-run`), `dev change clear`, and `dev index-patch` are Default-Deny `[GATED]`; NEVER run without explicit same-turn approval.

## @{num}() Knowledge Base (`docs/dev/`)

[README.md](@{path}("kdb.docs://dev/README.md")) | [spec.md](@{path}("kdb.docs://dev/spec.md")) | [toolchain.md](@{path}("kdb.docs://dev/toolchain.md")) | [reference.md](@{path}("kdb.docs://dev/reference.md")) | [DESIGN_NOTES.md](@{path}("kdb.docs://dev/DESIGN_NOTES.md"))

## Common Gotchas

- **`--dry-run` flag order**: `dev.release_dry_run` enforces strict order (`[--all] [--all-scopes] --dry-run [--sync-launcher] [--with-tests]`); swapping flags drops back to `[GATED]`.
- **`pathlib.Path` / `os.environ` outside `dev/testing/`**: `dev check` has no module special-casing; keep host I/O strictly inside the exempted `dev/testing/*.py` bridge and use `ScopedVfs` / `TaskContext` elsewhere.
