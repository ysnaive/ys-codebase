---
name: skill-audit
description: Run read-only 5-dimension static and progressive-disclosure audits on existing skills. Trigger ONLY on explicit @{skill}("skill-audit"); NEVER auto-trigger.
---

# Multi-Axis AI Agent Skill Audit Preset (`skill-audit`)

Pure read-only 5-dimension audit of existing skills (`SKILL.md`, `references/`, `scripts/`) against `@{path}("aw.standard://SkillDesignStandards.md")` and [audit-rubric.md](./references/audit-rubric.md). **Audits and grades only**; after confirmation, refactor single skills directly or via `aw.revision`, and multi-skill suites via `aw.batch` using [refactoring-patterns.md](./references/refactoring-patterns.md) and [ab-eval-guide.md](./references/ab-eval-guide.md).

## @{num}() Trigger & Dual-Track Modes

- **Strict Explicit Trigger (`B-Strict`)**: Start ONLY on explicit @{skill}("skill-audit"); NEVER auto-trigger (new skills -> @{skill}("skill-creator")).
- **Dual-Track Routing** (confirm scope first if unspecified):
  - **Track A (Single-Skill Fast Audit — No `plans/`)**: Diagnose 5 dimensions, falsify false positives, output the graded report card in chat, and End Turn.
  - **Track B (Multi-Skill / Repo-Wide — `aw.research`)**: For 2+ skills, launch `@{task}("agents-workflow.plan_new") <slug> -s aw.research@skill-audit --model "<Model>"` (or `plan add aw.research@skill-audit`) per @{skill}("workflow-research") and write `R{NN}_skill-audit.md`.

## @{num}() 5-Dimension Audit & Falsification Flow

**Mandatory Pre-Read**: `@{path}("aw.standard://SkillDesignStandards.md")` and [audit-rubric.md](./references/audit-rubric.md).

```markdown
skill-audit checklist:
- [ ] frame (§1): Confirm target skill(s) and track (single-skill fast audit vs. aw.research@skill-audit)
- [ ] analyze (§2): Check line budgets & overlap -> audit (1) Metadata/triggers, (2) Context economy & progressive disclosure, (3) Freedom & cross-host macros, (4) Verification closure, (5) Security -> falsify so gates, macros (@{literal.begin}()@{slot}/@{path}/@{locale}/@{skill}@{literal.end}()), and relative links stay intact without overfitting
- [ ] conclude (§3): Output the Critical / Warning / Suggestion report card and End Turn
```

### Graded Audit Report Card (Mandatory End Turn)

```markdown
## Skill Graded Audit Report: [skill-name / N repo skills]
- **Line Count & Rating**: [X lines | Pass / Refactor Recommended / Critical Risk Found]
- **Core Bottleneck**: [1–2 sentence summary]
### 1. Critical (YAML breakage, trigger failure, orphan/dead links, macro misuse, security risk)
### 2. Warning (body bloat, hardcoded host tools, cross-skill duplication, missing verification loop)
### 3. Suggestion (freedom calibration, checklists, >100-line TOC, Gotchas)
- **Next Steps**: [Direct tweak / `aw.revision` (single) or `aw.batch` (multi); use `refactoring-patterns.md` & `ab-eval-guide.md`, verify via `@{task}("agents-workflow.compile_cmd")`@{if.begin}(module="dev") -> `@{task}("dev.check") <mod> --strict` (modules)@{if.end}() -> `@{task}("agents-workflow.release_cmd")`]
- **Confirmation Needed**: Which items to adopt, verification depth (static only vs. A/B eval via `ab-eval-guide.md`), and execution track?
```

@{slot}("SKILL_AUDIT_STANDARDS")

## Common Gotchas

- **NEVER edit audited skills before report sign-off**: Strictly read-only until confirmed.
- **NEVER stuff failure prompt phrases into `description` (overfitting) or delete existing macros / `## Common Gotchas`**: Distill general intent boundaries and keep Gotchas at the bottom of `SKILL.md`.
