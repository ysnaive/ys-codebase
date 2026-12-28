---
name: eval-ab-benchmark
description: 'Explicit @{skill}("eval-ab-benchmark") ONLY (NEVER auto-trigger): clean-room YSCB A/B benchmark.'
---

# Clean-Room YSCB Skills & Workflow A/B Benchmark (`eval-ab-benchmark`)

Standardized clean-room evaluation protocol for comparing YSCB skill/workflow revisions against native (`v0`) or historical (`v1`/`v2`) baselines using isolated sandboxes, closed-book simulated maintainer interaction, deterministic test grading, and transcript telemetry.

## 1. Trigger & Non-Negotiable Integrity Red Lines

> [!CAUTION]
> **STEP 0 HARD ABORT GATE — CLEAN-ROOM HOST SESSION ONLY**:
> **NEVER** launch evaluated subagents from a conversation whose active workspace contains `AGENTS.md`, `CLAUDE.md`, or `.agents/skills/` (such as `ys-codebase` itself). Hosts automatically inject the parent workspace's `<user_rules>` and `<skills>` into every child subagent, **permanently contaminating the run and making the entire benchmark (tokens, time, and even control baselines) scientifically worthless**.
> If the current session is rooted in a workspace with `AGENTS.md` / `.agents/skills/`, **HALT before Step 2**: you may ONLY prepare/reset the external sandbox and output a ready-to-paste orchestrator prompt for the developer to launch in a **fresh conversation opened directly inside the `AGENTS.md`-free sandbox root**.

- **Strict Explicit Trigger (`B-Strict`)**: Run ONLY on explicit @{skill}("eval-ab-benchmark") invocation; NEVER auto-trigger.
- **Zero Leakage**: NEVER read, summarize, or hint `gold.patch`, `test.patch`, `task.json`, or hidden test suites to any evaluated worker (and NEVER read them yourself while roleplaying Track 2 Q&A).
- **Zero Worker Tampering**: NEVER edit any evaluated worker's source files, tests, `plans/`, or `AGENTS.md` during or after a run.
- **Zero Contamination**: Each variant/slot MUST run in its own disjoint subdirectory under the `AGENTS.md`-free external sandbox root, with sibling and harness directories strictly off-limits.

## 2. 4-Phase Benchmark Checklist

Read the matching single-level reference before each phase:

```markdown
eval-ab-benchmark checklist:
- [ ] 0. Host Session Pre-Flight Check: confirm current workspace has NO AGENTS.md / CLAUDE.md / .agents/skills/ — if present, HARD ABORT subagent launch (prepare sandbox + hand off launch brief only)
- [ ] 1. Provision & Sync Sandbox: verify clean git/DB baseline and sync target YSCB runtime + compiled skills (see references/sandbox-and-harness-spec.md)
- [ ] 2. Build Prompts & Run Evaluated Workers (Clean-Room Session ONLY): generate faithful IDE-equivalent system prompts (respecting disable-model-invocation), run parallel isolated slots per Track 1 or Track 2 closed-book protocol (see references/orchestrator-protocol.md)
- [ ] 3. Grade & Extract Telemetry: apply hidden test patches deterministically, parse full transcripts for turns/tokens/tool-calls/skills, and verify 0 contamination (CLEAN)
- [ ] 4. Report & Cross-Compare: write objective data-first FINAL_REPORT.md + paired comparison against historical baselines without cherry-picking
```

## 3. On-Demand References

- **Sandbox Provisioning, Prompt Fidelity, Grading & Telemetry**: [sandbox-and-harness-spec.md](./references/sandbox-and-harness-spec.md)
- **Track 1 / Track 2 Orchestration, Closed-Book Oracle & Reporting**: [orchestrator-protocol.md](./references/orchestrator-protocol.md)

## Common Gotchas

- **Leaking `disable-model-invocation: true` skills into `<skills>`**: Real hosts omit `dmi=true` skills from passive `<skills>` discovery and surface them only on explicit slash commands — mirror this faithfully in the prompt builder or B-Strict trigger results are invalid.
- **Residual SQLite `-wal`/`-shm` files across batch resets**: Always stop daemons and run `PRAGMA wal_checkpoint(TRUNCATE)` + delete `-wal`/`-shm` when saving/restoring DB baselines to prevent cross-host `virtiofs` `SIGBUS`.
- **Conflating single-run variance with true gain**: Large multi-subsystem benchmarks exhibit 25–45% token noise across runs; report exact raw metrics, paired ratios, and failure modes objectively instead of declaring victory from one noisy delta.
