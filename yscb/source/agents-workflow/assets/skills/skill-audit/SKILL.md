---
name: skill-audit
description: 'Explicit @{skill}("skill-audit") ONLY (NEVER auto-trigger): 5-dimension skill & AGENTS.md audit.'
---

# Multi-Axis AI Agent Skill & `AGENTS.md` Audit Preset (`skill-audit`)

Pure read-only 5-dimension audit of skills (`SKILL.md`, `references/`, `assets/`, `scripts/`) and project entry files (`AGENTS.md`) against `@{path}("aw.standard://SkillDesignStandards.md")` and [audit-rubric.md](./references/audit-rubric.md). **Audits and grades only**; after sign-off, refactor single skills via `aw.revision` or multi-skill suites via `aw.batch` using [refactoring-patterns.md](./references/refactoring-patterns.md) and [ab-eval-guide.md](./references/ab-eval-guide.md).

## @{num}() Trigger & Dual-Track Modes

- **Strict Explicit Trigger (`B-Strict`)**: Start ONLY on explicit @{skill}("skill-audit"); NEVER auto-trigger (new skills -> @{skill}("skill-creator")).
- **Dual-Track Routing** (confirm scope & trust scope — 1st-party vs. external — if unspecified):
  - **Track A (Single-Skill Fast Audit — No `plans/`)**: Audit 5 dimensions + Tier-1 counterfactual ablation, falsify false positives, output the graded report card in chat, and End Turn.
  - **Track B (Multi-Skill / Repo-Wide — `aw.research`)**: For 2+ skills or repo-wide audits, launch `@{task}("agents-workflow.plan_new") <slug> -s aw.research@skill-audit --model "<Model>"` (or `plan add aw.research@skill-audit`) per @{skill}("workflow-research"), include `AGENTS.md` + total always-on budget + sibling consolidation checks, and write `R{NN}_skill-audit.md`.

## @{num}() 5-Dimension Audit & Falsification Flow

**Mandatory Pre-Read**: `@{path}("aw.standard://SkillDesignStandards.md")` and [audit-rubric.md](./references/audit-rubric.md).

```markdown
skill-audit checklist:
- [ ] frame (§1): Confirm target skill(s), track (Track A fast audit vs. Track B aw.research@skill-audit), and trust scope (1st-party vs. external)
- [ ] analyze (§2): Measure always-on budget (`AGENTS.md` + `description`s) -> audit (1) Metadata/triggers & `agentskills.io` schema, (2) Context economy, Deterministic-First, Anti-Over-Exploration & progressive disclosure, (3) Freedom & portability, (4) Guardrails & Tier-1 ablation, (5) Full-package trust-tiered security -> falsify so gates, macros (@{literal.begin}()@{slot}/@{path}/@{locale}/@{skill}/@{task}/@{lang}/@{num}@{literal.end}()), and links stay intact without overfitting
- [ ] conclude (§3): Output the Critical / Warning / Suggestion report card and End Turn
```

### Graded Audit Report Card (Mandatory End Turn)

```markdown
## Skill Graded Audit Report: [skill-name / N repo skills + AGENTS.md]
- **Scope & Always-On Budget**: [1st-party / External (Risk Tier) | Line count, description chars, Track B total always-on bytes | Pass / Refactor Recommended / Critical Risk Found]
- **Core Bottleneck**: [1–2 sentence summary]
### 1. Critical (YAML/schema breakage, trigger/hard-lock failure, orphan/dead links, broken macros, security/DDIPE risk)
### 2. Warning (always-on/body bloat, prompt duplicating deterministic tools, over-exploration pre-reads, missing evidence/ablation cuts, overlap/merge candidates, hardcoded tools)
### 3. Suggestion (freedom calibration, checklists, >100L TOC, technical Why, bottom Gotchas)
- **Next Steps**: [Direct tweak / `aw.revision` (single) or `aw.batch` (multi); use `refactoring-patterns.md` & `ab-eval-guide.md` (Tier-1 ablation mandatory, Tier-2 A/B optional); verify via `@{task}("agents-workflow.compile_cmd")`@{if.begin}(module="dev") -> `@{task}("dev.check") <mod> --strict` (modules)@{if.end}() -> `@{task}("agents-workflow.release_cmd")`]
- **Confirmation Needed**: Which items to adopt, verification depth (Tier-1 ablation only vs. Tier-2 A/B eval), and execution track?
```

@{slot}("SKILL_AUDIT_STANDARDS")

## Common Gotchas

- **NEVER edit audited skills before report sign-off**: Strictly read-only until confirmed.
- **NEVER stuff failure prompt phrases into `description` (overfitting), treat `allowed-tools` as a security sandbox, or strip valid macros / `## Common Gotchas`**: Distill abstract intent boundaries, rely on real Layer 2/3 enforcement, and keep bottom Gotchas intact.
