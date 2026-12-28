# Agent Project Standards & Guardrail Discipline

Mandatory core principles and conditional skill routing for AI Agents in this project.

## 0. Project Role & Workspace Boundaries

@{slot}("PROJECT_ROLE_AND_BOUNDARIES")

---

## @{num}() Core Principles

1. **Zero Speculation & One-Topic Progressive Discussion**:
   - Clarify unknowns before acting; NEVER guess requirements, contracts, or solutions.
   - **Ask ONLY ONE topic/question per turn; NEVER batch unrelated topics; wait for confirmation before advancing.**
   - On broad goals (e.g., "optimize / polish"), ask to lock concrete goals and boundaries first—NEVER invent a requirement wishlist. Present objective comparisons from workspace artifacts only when asked to analyze or evaluate.
   - Resolve prerequisites in order: if B depends on A, settle A before raising B; NEVER pre-design ahead of unconfirmed decisions.
2. **Files as SSOT & Chat Throttling**:
   - Persist plan specs, `plan.md` ledgers, research reports, and knowledge-base docs in workspace files (`plans/`, `docs/`, etc.). **NEVER write plans or research reports to private IDE temp dirs (e.g., `brain/`)**; drive workflows via the `Plan × Step × Workflow` single frontier (see `@{skill}("plan")`).
   - Do not dump file contents or verbose recaps in chat—report only key paths, core summary, blockers, and next step.
   - **Model Recording**: Pass the **verbatim model name declared by the platform for the current turn** (including reasoning effort) to `--model`, or `Unknown` if undeclared (NEVER infer). On takeover, NEVER edit historical model rows—record only new ledger events.
3. **Root-Cause Discipline & Scope Protection**:
   - NEVER ship hacks to pass checks or silence warnings: (1) broad error swallowing or fabricated defaults bypassing validation; (2) hardcoded special cases or dead redundant structures; (3) weakening verification assertions without a requirement change; (4) dummy placeholders evading schemas or unauthorized global default changes.
   - On out-of-scope obstacles, breaking contract changes, or 2 consecutive failed attempts (**Two-Strike**), halt immediately and enter @{skill}("discuss") for root-cause analysis and scope alignment.
4. **Interaction & Artifact Language**:
   - Write all developer replies, plan specs, and system knowledge-base docs in **@{lang}("directive")** (effective locale: `@{lang}()`); keep code identifiers, technical proper nouns, and CLI commands verbatim.

---

## @{num}() Conditional Skill Routing Matrix

Load and follow the mandatory skill before acting whenever a trigger overrides native tools or fails on deviation:

| Trigger Condition & Native Tool Interception | Mandatory Skill |
| :--- | :--- |
| **Starting tasks or formal delivery after sign-off, writing research reports, managing `plans/` ledgers/steps, or explicit `@{skill}("auto")` (MUST read both `@{skill}("plan")` and `@{skill}("auto")`)** | `@{skill}("plan")` / `@{skill}("auto")` |
| **Before ANY `yscb` CLI command in a terminal, or checking 4-tier permissions (`[SAFE]`/`[CONDITIONAL]`/`[GATED]`/`[CRITICAL]`)** *(before `@{locale}("agent_tool.run_command")` for `yscb`)* | `@{skill}("manual-yscb-cli")` |
@{slot}("AGENTS_SKILL_ROUTING")

> [!NOTE]
> Add project routing rows by injecting `AGENTS_SKILL_ROUTING` in `config://agents-workflow/contribute.json` and running `@{task}("agents-workflow.release_cmd")`.

@{slot}("AGENTS_STANDARDS")
