---
name: roadmap
description: 'Manage long-term roadmap proposals (@{path}("aw.roadmap://")): maturity matching, authoring, and roadmap promote. Trigger when: authoring, reviewing, or promoting roadmap proposals.'
---

# Long-Term Roadmap Proposal Management (`roadmap`)

Manages long-term technical proposals in `@{path}("aw.roadmap://")` (`{topic}.md`, excluding `TODO.md` and `QUEUE.md`) with maturity matching, abstract authoring, and `Consume-on-Promote` physical promotion.

> **Handoffs**: Near-term backlog -> @{skill}("todo") | Execution order -> @{skill}("queue") | Direct planning -> @{skill}("plan") | Resume -> @{skill}("continue").

## @{num}() Core Principles

1. **Horizon Separation**: Route near-term file-bound tasks to @{skill}("todo"); reserve `@{path}("aw.roadmap://")` **exclusively for medium/long-term cross-module evolutions and high-level blueprints**.
2. **High-Level Abstraction & Zero Filler**: Author `{topic}.md` around vision, invariants, and unlock prerequisites (template `@{path}("aw.template://roadmap.tmpl.md")`). **NEVER embed volatile code details (line numbers, temp flags, private internals)** or pad filler options.
3. **CLI-First Scanning**: Run `@{task}("agents-workflow.roadmap_list")` first for topic/status/date summaries—NEVER blindly read every file in full.
4. **Physical Move (`Consume-on-Promote`)**: Promote ONLY via `@{task}("agents-workflow.roadmap_promote", detail="usage")`, which **physically moves** `{topic}.md` into the plan dir as `roadmap.md` to prevent zombie proposals.
5. **Recommend Only**: Present objective maturity matches and **End Turn**; **NEVER run `roadmap promote` without explicit developer approval**.

## @{num}() Execution Checklist

```markdown
roadmap checklist:
- [ ] 1. Run `@{task}("agents-workflow.roadmap_list")` (or draft a new abstract proposal from `@{path}("aw.template://roadmap.tmpl.md")` into `@{path}("aw.roadmap://")/{topic}.md`)
- [ ] 2. Run `@{task}("agents-workflow.plan_status")` to match prerequisites and select 1–2 mature candidates
- [ ] 3. Output the recommendation card below and End Turn awaiting approval
- [ ] 4. On approval, run `@{task}("agents-workflow.roadmap_promote", detail="usage")` and add subsequent steps in place per @{skill}("plan") (NEVER create a duplicate plan dir)
```

## @{num}() Recommendation Card (Mandatory End Turn)

```markdown
### [ROADMAP] Long-Term Roadmap Recommendation
- **Reserve Status**: Scanned `[N]` pending proposals
- **Recommended Candidate**: `{topic}.md` (status / maturity rationale)
- **Value & Timing**: [1–2 lines: benefit and why prerequisites are met]
- **Confirmation Needed**: Authorize `@{task}("agents-workflow.roadmap_promote") {topic}` to create a new plan, or attach to an existing plan?
```

## Common Gotchas

- **NEVER leave `{topic}.md` in the reserve with a manual status tag after promotion**: Always physically move it via `roadmap promote` so zombie proposals never drift.
- **NEVER embed volatile line numbers or private internals in proposals**: Keep `{topic}.md` focused on stable invariants and unlock prerequisites.
