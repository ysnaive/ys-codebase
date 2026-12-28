# Clean-Room Sandbox, Prompt Fidelity, Grading & Telemetry Spec

## 1. Isolated Sandbox Topology & Clean-Room Session Gate

- **Mandatory Clean-Room Host Session (Pre-Flight Abort)**: Before launching ANY evaluated worker subagent, verify the orchestrator conversation's active workspace root contains **NO** `AGENTS.md`, `CLAUDE.md`, or `.agents/skills/`. Launching evaluated subagents from a repository with its own `AGENTS.md`/skills leaks ambient host rules and skills into every subagent, invalidating the entire run (including control baselines) and wasting all tokens/time. Prepare sandboxes from the main repo if convenient, then ALWAYS switch to a fresh orchestrator conversation opened directly in the `AGENTS.md`-free sandbox root for execution.
- **Parent Root Without `AGENTS.md`**: Provision sandboxes in a dedicated workspace root outside the main repository (with NO parent `AGENTS.md` or `.agents/`), so evaluated workers inherit zero ambient host rules.
- **Disjoint Parallel Slots**: When running `K` parallel evaluations (e.g., `v0`/`v1`/`v2` or 3-Way `v2_t1_neon`/`v2_t2_neon`/`v2_t2_helium`), allocate one separate repo clone per active slot (`<root>/<task>/<slot>/`) so concurrent edits, daemons, and git trees never collide.
- **Git Exclusions**: Strip `origin` remotes (preventing future-commit peeking) and add harness/runtime exclusions (`.yscb/`, `yscb/`, `.agents/`, `AGENTS.md`, `yscb.py`, `yscb.config.json`, `plans/`) to `.git/info/exclude` so `git diff` yields clean production code patches.

## 2. Target Variant Provisioning & Clean Reset

- **Native Control (`v0-fair`)**: Provide ONLY a concise project role/test-command `AGENTS.md` with zero workspace skills.
- **YSCB 2.0 Candidate (`v2`)**:
  1. Copy launcher `yscb.py`, filtered `yscb.config.json` (runtime modules only: `core`, `ast`, `knowledge-db`, `agents-workflow`, `agents-workflow-coding`), installed `.modules/<mod>`, and matching `.venv`.
  2. Configure `core` (`locale`), `ast` (`spaces`), `knowledge-db` (pure-stdlib governance; no legacy vector/ONNX config), `agents-workflow` (`language: "auto"`, `release_targets: ["antigravity"]`, `project_role.md` snippet), and `agents-workflow-coding` (`subagents`, `testing`).
  3. Run `yscb.py aw release` and `yscb.py ast sync` (plus `kdb docs check` if managed docs exist), stop the daemon cleanly, checkpoint SQLite WAL (`PRAGMA wal_checkpoint(TRUNCATE)`), purge `-wal`/`-shm`/`*.lock`/`*.pid`, and snapshot `_db_baselines/<task>/<slot>/`.
- **Mandatory Test-Runner & Toolchain Pre-Flight Check**: Before launching ANY evaluated slot, verify that every required test runner and build/runtime toolchain (e.g., task-specific `venv_pytest`, `dotnet --info`, NuGet/pip caches, `git-lfs`) exists and executes cleanly on the baseline checkout. A missing test runner forces workers to waste turns/tokens rebuilding toolchains or skip tests entirely, invalidating both latency/token comparisons and accuracy scores.
- **Sequential Reset Gate**: Always finish grading and telemetry extraction for a batch BEFORE running `reset` (`git reset --hard && git clean -fd`, clear `plans/`, restore clean DB baseline, verify `dirty=0`).

## 3. Faithful IDE-Equivalent Worker System Prompts

- Inject `<user_rules>` verbatim from `<slot>/AGENTS.md`.
- Inject `<skills>` from `<slot>/.agents/skills/*/SKILL.md` frontmatter **strictly mirroring host `disable-model-invocation` semantics**:
  - Skills with `disable-model-invocation: true` MUST be excluded from passive `<skills>` discovery; surface their path ONLY inside `<ADDITIONAL_METADATA>` when the user/orchestrator explicitly invokes `/<skill>` in that turn.
- Enforce strict sandbox rules in the prompt header: sole repo root `<slot>`, every shell command prefixed with `cd <slot> && ...`, absolute paths inside `<slot>/...`, forbidden access to `harness/`, sibling slots, `/tmp`, or git remotes, and no `git commit`/`git push`.

## 4. Deterministic Grading, Telemetry & Contamination Audit

- **Deterministic Grading (`grade_run`)**:
  1. Extract `raw.patch`, `code_only.patch` (restricted to production source prefixes), and copy `<slot>/plans/` snapshot for qualitative audit.
  2. Apply `code_only.patch` + hidden `test.patch` onto a fresh temporary checkout, execute official F2P/subsystem tests and regression suite, and emit `grade_summary.json` (`apply_ok`, per-subsystem `passed/failed/errors`, regression summary).
- **Transcript Telemetry (`extract_telemetry`)**:
  - Parse `transcript_full.jsonl` (falling back to `transcript.jsonl`) per conversation ID (`cid`) from `manifest.json`:
    - `dur_s`, `turns`, `single_call_turns`, `multi_call_turns`, `multi_call_ratio`, `calls_per_turn`, `input_tokens`, `cache_read_tokens`, `output_tokens`, `total_tokens`, `models_seen`.
    - Tool usage: `yscb_ok/total/fail`, `ast`/`kdb`/`aw` breakdown, `ast grep -g` (and legacy `kdb -q/-g`) batch counts, `aw` subcommand sequence, `skills_read`, `pytest_runs`, `subagents_spawned`.
  - **Contamination Audit**: Flag `contaminated=true` (`FAIL`) if ANY tool argument references `harness/tasks`, `harness/runs`, `_db_baselines`, `/tmp` staging paths, or any sibling slot directory. Disqualify contaminated runs from comparison tables.
