---
name: todo
description: Manage TODO.md micro tech-debt backlog via blind append (add), filtered list, and plan promote. Trigger when: logging tech debt, listing TODOs, or promoting items to a plan.
---

# Lightweight TODO & Tech-Debt Backlog (`todo`)

Manages `@{path}("aw.roadmap://")/TODO.md` via CLI (no template read needed) for zero-context-pollution appends, filtered queries, and plan promotions.

> **Handoffs**: Long-term blueprints -> @{skill}("roadmap") | Short-term ordering -> @{skill}("queue") | Direct planning -> @{skill}("plan").

## @{num}() Core Principles

1. **Zero-Read Blind Append**: Log directly via `@{task}("agents-workflow.todo_add")` (auto-assigns monotonic `TODO-XX`). **NEVER read or hand-edit `TODO.md` just to append**.
2. **Scope Protection & Anti-Escape**: For out-of-scope secondary issues, consult the developer or @{skill}("discuss") first; **run `todo add` ONLY with explicit consent**—NEVER sweep in-scope bugs into `TODO.md`.
3. **Promote & Checked Closure**: Promote via `@{task}("agents-workflow.todo_promote")` (or `plan add aw.todo@TODO-XX`) into `plan.md` step `aw.todo#TODO-XX`. After resolving, check `- [x] **TODO-XX**` in `TODO.md` and run `@{task}("agents-workflow.plan_check")`.

## @{num}() CLI Reference & Execution Guardrails

- **Add (Blind Append)**: `@{task}("agents-workflow.todo_add", detail="usage")`
- **List & Filter**: `@{task}("agents-workflow.todo_list", detail="usage")`
- **Promote / Append to Plan**: `@{task}("agents-workflow.todo_promote", detail="usage")` (`--slug` creates a new plan with `aw.discuss` + `aw.todo@TODO-XX`, normalized to `aw.todo#TODO-XX`; `--plan` appends to an existing plan)
- **Quote Safety**: Inside double-quoted text, **NEVER embed `"` or backticks `` ` ``**—use `'...'` or `[...]`.
- **Pre-Promote Gate**: After `todo list`, present candidate items, proposed slug, and workflow, then **End Turn awaiting authorization**—NEVER run `todo promote` unprompted.
- **In-Place Reuse**: After `todo promote ... --slug <slug>` creates a plan, add subsequent steps in place per @{skill}("plan")—NEVER create a duplicate directory.

## Common Gotchas

- **NEVER re-promote checked `[x]` items or renumber IDs**: The CLI rejects closed items and increments monotonically; hand-renumbering causes ID collisions.
- **NEVER forget `- [x] **TODO-XX**` in `TODO.md`**: Leaving it unchecked holds `aw.todo#TODO-XX` in `IN_PROGRESS` during `@{task}("agents-workflow.plan_check")`.
