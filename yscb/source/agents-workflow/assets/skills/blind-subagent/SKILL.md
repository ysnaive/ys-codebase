---
name: blind-subagent
description: Dispatch blind subagents for assumption-free exploration, cold-eye review, Devil's Advocate checks, or parallel audits. Trigger ONLY on explicit @{skill}("blind-subagent") or an explicit blind-subagent request.
---

# On-Demand Blind Subagent Dispatch & De-Anchoring (`blind-subagent`)

Eliminates confirmation bias and recency anchoring. Once triggered, act as **de-anchoring translator and verification aggregator** per `@{path}("aw.standard://BlindSubagentStandards.md")` (keep routine single-axis tasks inline).

## 3-Step De-Anchoring Checklist

```markdown
blind-subagent checklist:
- [ ] 1. Read `@{path}("aw.standard://BlindSubagentStandards.md")` via `@{locale}("agent_tool.view_file")`, then lock target scope and Prototype 1–4 (§5.1)
- [ ] 2. Strip main-window hypotheses/spoilers, build a neutral dispatch using §5.2 template, and launch read-only isolated subagent(s) (or Prototype 4 authorized report write; degrade to fresh zero-assumption inline audit if subagents are unavailable)
- [ ] 3. Verify findings firsthand across boundaries and output the convergence report below
```

- **Target Ambiguity Gate**: If the request already names the target, lock scope and prototype and proceed immediately; if invoked bare, ask briefly for scope and prototype before dispatching.
- **Zero-Spoiler Purification**: Pass ONLY objective paths, acceptance criteria, and black-box read bans—**NEVER leak main-agent guesses, preferred options, modified-file lists, or leading yes/no questions**.

## Convergence Report

```markdown
### Blind Subagent Convergence Report
- **Prototype & Scope**: [Prototype 1–4 + inspected path boundary]
- **Key Findings / Must Fix (or `[REJECTED]` Counter-Evidence)**: [exact coordinates + summary / `REVIEW_STATUS: PASSED`]
- **Optional Improvements / Nice to Have (or `[VERIFIED_SAFE]` Items)**: [bulleted summary / None]
- **Main-Agent Verification & Next Step**: [firsthand cross-boundary check & recommended action]
```

## Common Gotchas

- **NEVER improvise blind prompts before reading `BlindSubagentStandards.md`**: Load the standard first to enforce de-anchoring, black-box bans, and return contracts.
- **NEVER dispatch blindly on a bare invocation**: Anchor target scope first to avoid wasting subagent tokens.
- **NEVER apply destructive recommendations without firsthand verification**: Blind subagents lack session context; verify global invariants first.
