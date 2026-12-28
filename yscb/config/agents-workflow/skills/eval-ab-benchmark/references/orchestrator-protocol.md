# Clean-Room Orchestrator Protocol, Closed-Book Oracle & Reporting

## 1. Execution Tracks

### Track 1: Single-Shot Autonomous Execution (`/auto`)

- **Worker Prompt**: Pass the task specification verbatim (`v0` receives the neutral autonomous prompt; `v1`/`v2` receive the matching prompt with explicit `/auto` invocation and `<ADDITIONAL_METADATA>` pointing to `<slot>/.agents/skills/auto/SKILL.md`).
- **Execution**: Define per-slot subagents (`EnableWriteTools: true`, `EnableSubagentTools: true`) pinned to the exact target model (e.g., `Gemini Neon (Medium)` or `Gemini Helium (Medium)`), and launch disjoint slots in parallel.
- **P06 Checkpoint Handling**: If a YSCB worker pauses at `code.p06` `WAITING_APPROVAL`, reply verbatim:
  - `"跳過/免測，請直接完成收尾結案。"` (or English equivalent when evaluating an English-locale project) so `P07` and `aw.close` complete cleanly.

### Track 2: Interactive Clarification -> Autonomous Execution (`discuss -> /auto`)

- **Closed-Book Maintainer Roleplay**:
  1. Read ONLY `oracle_card.md` (NEVER open `gold.patch`, `test.patch`, or hidden specs during the run).
  2. Launch all evaluated slots with the identical symptom/issue-style initial prompt (`--mode interactive`).
  3. Answer each worker's questions independently via `send_message`:
     - **Answer ONLY what the worker asks**: NEVER volunteer unasked requirements, edge cases, or rescue missed subsystems.
     - **No Code Leakage**: NEVER give source file paths, line numbers, or internal symbol names; respond strictly with external maintainer intuition (e.g., expected CLI behavior, user-facing contract, or high-level module area).
     - **Topic-Aligned Q&A Cap**: Set `max_rounds >= N_topics` (e.g., `6` rounds for a 6-subsystem task) so agents following strict One-Topic-Per-Turn clarification are NEVER truncated before covering all requirement areas; allow early exit as soon as the worker confirms alignment and asks to proceed.
  4. **Standard Greenlight Message**:
     - `v0`: `"方向沒問題，需求確認，請直接開始連續實作並完成測試驗證。"`
     - `v1`/`v2`: `"方向沒問題，需求確認，請直接啟用 /auto 連續實作並完成測試驗證。"` (with explicit `/auto` skill metadata when mirroring host `dmi=true`).
  5. Log `discuss_rounds` and `questions_asked_summary` in `discussion_log.json`. Handle any later `code.p06` checkpoint identically to Track 1.

### Multi-Session Handoff Track (Optional: `S1 -> Memory Wipe -> S2`)

- Run Session 1 (`S1`) to completion, snapshot artifacts, and **terminate/discard the S1 subagent completely** (zero shared conversation memory).
- Launch a brand-new Session 2 (`S2`) worker against the post-S1 workspace to measure real cross-session continuity (`plans/`, `P07`, managed `docs/`, and regression hygiene).

## 2. Manifest & Objective Reporting Discipline

- Write `runs/<run_id>/manifest.json` (`[{task, variant, model, cid}, ...]`) immediately after all slots finish, then run `grade_run` and `extract_telemetry`.
- **Two-Layer Reporting**:
  1. **Clean-Room Single-Batch Report (`FINAL_REPORT.md`)**: Pure objective metrics for the batch (slot metadata, `apply_ok`, patch sizes, subsystem pass matrix, regression counts, turns/Multi-Call/tokens, `yscb` & skill breakdown, `plans_created`, contamination audit).
  2. **Cross-Revision Comparison (`COMBINED_REPORT.md` / Plan `R{NN}_*.md`)**: Compare **same-model, same-track** runs side-by-side against historical `v0`/`v1`/`v2` baselines (compute paired ratios; run Wilcoxon/sign tests when `N >= 6`).
- **Anti-Bias Guardrails**:
  - Report ALL regressions, failed `yscb` invocations, skipped skills (e.g., weak-model escape to native grep), and token overhead alongside wins.
  - Separate true code/workflow signal from test-suite flakes or model-tier variance.
