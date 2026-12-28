---
name: discuss
description: "Run pre-plan clarification and in-plan blocker triage (Two-Strike / Scope Creep / Breaking Change) with 5-Whys and scope protection. Trigger when: clarifying requirements, hitting 2 consecutive failures, or touching unauthorized scope/contracts."
---

# Requirement Clarification & Blocker Triage Protocol (`discuss`)

Governs **Mode A (pure-chat pre-plan clarification)** and **Mode B (blocker circuit breaker & triage)**. For persisted in-plan `discuss_<topic>.md` contracts and 5-axis probes, see `@{path}("skill://plan/references/discuss.md")` and @{skill}("plan").

## @{num}() Dual-Mode Routing

| Mode | Trigger | Opening Action |
| :--- | :--- | :--- |
| **Mode A: Pure-Chat Clarification**<br>*(Pre-plan alignment)* | New requirement, broad goal, unclear boundary, or explicit pre-plan discussion | **Do NOT create an empty `plans/` dir yet**. Clarify in chat via zero speculation, one-topic-per-turn, dependency order, and 5-axis probes; hand off to @{skill}("plan") on sign-off (persist via `plan new <slug> -s aw.discuss` / `plan add aw.discuss` only if complex) |
| **Mode B: Blocker Circuit Breaker**<br>*(Root-cause triage)* | **Two-Strike** (2 consecutive failures), **Scope Creep** (unauthorized boundary), or **Breaking Change** (contract conflict) | **Halt immediately**. If a plan is active, run `@{task}("agents-workflow.plan_insert") aw.discuss@<topic> --model "<Model>"`, run near-to-far triage + 5-Whys + blind exploration (if needed) + 3 scope exits, and present §4 card |

> **Exclusion**: A clear, first-time single-line typo with an obvious fix does not need Mode B.

## @{num}() Mode A: Pure-Chat Clarification & Exit Handoff

1. **One-Topic-Per-Turn & 5-Axis Probes**:
   - Enforce the One-Topic-Per-Turn and dependency-order discipline from `AGENTS.md` (wait for confirmation before advancing). Raise ONLY genuine ambiguities or risks (open follow-ups, options, or trade-offs—no rigid boilerplate). Check the 5 anti-oversight probes in `@{path}("skill://plan/references/discuss.md")` §2 and always lock **explicit exclusions (`Out-of-Scope`)**.
2. **Hard Stop & Post-Approval Handoff**:
   - NEVER edit workspace business files before explicit approval; **End Turn** immediately after your question.
   - **To Formal Delivery**: On sign-off, **load @{skill}("plan") to create the plan and record Decision Records (`DR-01..NN`) BEFORE editing files** (inside `aw.discuss`, check `[x]`, run `plan check`, then `plan add <workflow>`).
   - **Mid-Session @{skill}("auto") Handoff**: If sign-off authorizes @{skill}("auto"), **NEVER shortcut to edits**—read @{skill}("auto") (incl. §4 domain manual) and @{skill}("plan"), and pass `--auto` on `plan new/add/check`.

## @{num}() Mode B: Blocker Triage (Near-to-Far, 5-Whys & 3 Scope Exits)

- **Priority (rule out local causes before blaming black boxes)**: `1. First-party target (logic/state/boundaries)` -> `2. Caller args, config, ordering` -> `3. External black box / downstream dep (report with repro; NEVER patch privately)`.

```markdown
discuss Mode B checklist:
- [ ] 1. Halt immediately; if a plan is active, run `@{task}("agents-workflow.plan_insert") aw.discuss@<topic> --model "<Model>"` to log symptoms and 5-Whys
- [ ] 2. If spanning multiple subsystems or anchored, dispatch read-only blind exploration per `@{path}("aw.standard://BlindSubagentStandards.md")` (degrade to zero-assumption narrow inline inspection if subagents are unavailable)
- [ ] 3. Prepare 2–3 options (incl. 3 scope exits), output §4 triage card, and End Turn
- [ ] 4. After sign-off, record DRs in `discuss_<topic>.md`, backfill affected upstream artifacts, and run `@{task}("agents-workflow.plan_check", detail="usage")`
```

- **Three Scope Exits**: (1) Expand current plan for standard fix, (2) Spin off a separate plan or `aw.sub-plan@<slug>`, or (3) With explicit consent, defer to @{skill}("todo") or @{skill}("roadmap").

## @{num}() Mode B Triage Card (Mandatory End Turn)

```markdown
### [!] discuss Blocker Triage & Scope Decision (Mode B)
- **Trigger**: [Scope Creep / Two-Strike / Breaking Change]
- **Symptoms & 5-Whys Root Cause**: [error facts & root cause]
- **Candidate Options & Exclusions**:
  1. **Option A (Recommended)**: [summary] (Impact: [Low/Med/High], Trade-off: [summary])
  2. **Option B**: [summary] (Impact: [Low/Med/High], Trade-off: [summary])
- **Decision Needed**: Choose a fix option or one of the 3 scope exits; upon confirmation I will record the DR, backfill upstream artifacts, and resume.
```

## Common Gotchas

- **NEVER batch unrelated questions in one turn**: Resolve strictly ONE topic per turn so edge cases are not missed.
- **NEVER skip @{skill}("plan") / @{skill}("auto") after chat approval**: Mid-session @{skill}("auto") requires reading @{skill}("auto") and initializing with `--auto` before edits.
- **NEVER skip upstream backfill**: When Mode B changes prior specs, update affected upstream artifacts before `plan check`.
