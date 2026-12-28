---
name: dev-mod-aw
description: agents-workflow guardrails (zero domain bias/kdb hard dep, two-stage macros, 4-host projection, template-gate coupling, short-circuit fingerprints, ANTI_TAMPER). Trigger when: before editing or debugging yscb/source/agents-workflow/ (source, assets/, macros, plan engine, contributes/).
---

# `agents-workflow` Module Development Guardrails (`dev-mod-aw`)

Verify all six invariant dimensions below before modifying `yscb/source/agents-workflow/`.
KB: [spec.md](@{path}("kdb.docs://agents-workflow/spec.md")) | [compiler.md](@{path}("kdb.docs://agents-workflow/compiler.md")) | [plan_engine.md](@{path}("kdb.docs://agents-workflow/plan_engine.md")) | [reference.md](@{path}("kdb.docs://agents-workflow/reference.md")) | [DESIGN_NOTES.md](@{path}("kdb.docs://agents-workflow/DESIGN_NOTES.md"))

## @{num}() Config, Multi-Host Projection, and Switch Matrix

- **Four-Host Dialect Sync**: Register every new tool noun in `locales/definition.json` and all 4 `nouns-{antigravity,claude,opencode,codex}.json` files; `compiler._merge_target_values` MUST preserve plain ` | `, `table_row` escaped ` \| `, and `link_destination` first-target selection.
- **Affixes & Entry Switches**: `affix.py` MUST enforce lowercase kebab-case, idempotent anti-duplication, and error on 2-to-1 collisions; NEVER assume `enable_entry_projection=true` or `cli_prefix="python yscb.py"` (default `"auto"`).
- **`--auto` Passthrough**: `plan new|add|insert|check` MUST forward `auto` to `PlanPrepareRequest`/`PlanGateRequest` and keep `_filter_live_skill_hints` pruning.

## @{num}() Asset Co-Evolution, Macro Escaping, and Coupling Gates

- **Escape Illustrative Macros**: Wrap unexpanded macro examples in `assets/` with @{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}() or Stage 2 parses them live and errors.
- **`AGENTS_SKILL_ROUTING` Format**: Injected `InsertSpec` snippets MUST be strict single-line two-column `| ... |` rows with zero blank lines or headings (joined with `\n` by `_join_slot_parts`).
- **Two-Stage Frontmatter & Liveness Fixed Point**: NEVER strict-validate `SKILL.md` YAML before Stage 2 (breaks file-head @{literal.begin}()@{if.begin}(...)@{literal.end}()); NEVER expand `references/*.md` before `live_skills` (`_MAX_LIVENESS_PASSES=4`) converges (prevents orphan `WARN`).
- **Template & Hook Regex Coupling**: Before editing `assets/templates/*.tmpl.md` H2 numbering, checklists, or fields (`RXX_research_report`, `batch_blueprint`, `batch_summary`, `deferred_issues` `DI-XX`, `revision_log` `### [REV-NN]`, `discuss`, `handoff`), cross-check `builtins_plan_hooks.py` and `markdown_verifier.py`; sync `spec.md`, `reference.md`, and bundled `README.md` on public changes.

## @{num}() Isolation & Optional Dependency Red Lines

- **Zero Domain Bias / Zero `knowledge-db` Hard Dep**: MUST compile with 0 errors without `knowledge-db`; guard any `kdb.docs://` or `standards-docs` mention in `assets/` with @{literal.begin}()@{if.begin}(module="knowledge-db")...@{if.end}()@{literal.end}() or @{literal.begin}()@{if.begin}(has_skill="standards-docs")...@{if.end}()@{literal.end}().
- **Optional `dev` Mirror Isolation**: `dev_validator.py` MUST NOT top-level import `yscb.dev.*`; keep local mirror DTOs (`DevCheckFinding`/`DevCheckValidatorInput`/`DevCheckValidatorOutput`) and `DonorCompileOverlay`.
- **No Host Path / Env Escapes**: NEVER import `pathlib.Path`, `os.path`, `posixpath`, `ntpath`, or read `os.environ` (`dev check`); use `ctx.vfs` and `SemanticUri`.

## @{num}() Locks, Three-Layer Caches, Events, and Persistence

- **Short-Circuit Fingerprint & `/readonly` Tunnel**: Preserve `_RACILY_CLEAN_WINDOW_NS` (2s) and `entry_inject` SHA-256 backfill in `releaser.py`; route protected writes/deletes through `write_*_through_readonly` / `delete_through_readonly`.
- **`.gitignore` Precision & Soft Detach**: `_sync_dynamic_spaces` MUST list ONLY `/{skills_dir}/{eff_name}/` (NEVER the whole `skills_dir`); target disable/uninstall MUST use `entry_inject` soft detach to keep user content outside managed blocks.
- **Three-Layer Cache Invalidation**: Clear `ModuleVfsCache`, `RegionCacheState`, and `CompileBundleCache` (including `_validation_cache.py`) together on `CONFIG_CHANGED_EVENT`, `WORKSPACE_RELOADED_EVENT`, and `MODULE_REMOVING_EVENT`; release/target mutations hold `agents-workflow:release`.

## @{num}() Silent Contracts & Security Invariants

- **Unified `aw.*` Schemes**: Use ONLY `aw.standard://`, `aw.template://`, `aw.plans://`, `aw.archived://`, `aw.roadmap://`; mind `SemanticUri(scheme, rel_path)` vs `SemanticUri.parse(...)`.
- **`ANTI_TAMPER` & `plan override`**: `plan override` (`[GATED]`) supports ONLY `--skip` (`[-]`) and `--truncate` — NEVER add `--pass` (triggers `ANTI_TAMPER` oscillation on next `plan check`); `normalize_single_frontier` MUST keep `is_consumed_on_resume_step` immunity for burn-after-reading `aw.handoff`.
- **`archive` / `current` / `queue`**: `archive` (`[CONDITIONAL]`) rejects sub-plans and requires parent + all children `CLOSED` with terminal re-verification; `plan current` always returns `EXIT 0`; `queue` is zero-footprint (`list` never creates a file; emptying deletes `QUEUE.md`).

## @{num}() Build, Test, and Release Order

- **Hot-Deploy `@build` Before `aw compile/release`**: `aw compile`/`release` reads installed `module://agents-workflow/`, not source. Run in order: `@{task}("dev.check") agents-workflow --strict` → `@{task}("dev.test") agents-workflow -j 2` → `@{task}("dev.build") agents-workflow` → `@{task}("core.install") agents-workflow@build --force` → ONLY THEN `@{task}("agents-workflow.compile_cmd")` and `@{task}("agents-workflow.release_cmd")` (see @{skill}("manual-yscb-dev")).
- **Atomic Contract Switch**: When changing `sdk.py` DTOs, `aw.*` schemes, or extension points, build and switch `@build` together with `agents-workflow-coding` and `knowledge-db`.

## Common Gotchas

- **Unescaped macros or unguarded `kdb` refs in `assets/`**: Always wrap doc macros in `@{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}()` and guard `kdb` refs with `@{literal.begin}()@{if.begin}(module="knowledge-db")@{literal.end}()`.
- **No effect after `aw release`**: Releaser reads installed `module://` until `dev build` + `install agents-workflow@build --force` runs.
- **Breaking `aw.handoff` immunity or adding `--pass`**: Immediately triggers an `ANTI_TAMPER` rejection loop in `plan_ledger.py` / `plan_engine.py`.
