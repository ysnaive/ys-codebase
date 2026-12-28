---
name: queue
description: Manage the zero-footprint task queue (QUEUE.md: list/add/insert/pop/remove; auto-deletes when empty). Trigger ONLY on explicit @{skill}("queue") or an explicit request to manage the queue.
---

# Zero-Footprint Optional Task Queue (`queue`)

Manages the execution-order queue at `@{path}("aw.roadmap://")/QUEUE.md` via CLI, deleting the file automatically when emptied.

> **Boundaries**: @{skill}("queue") = transient execution order (zero footprint) | @{skill}("todo") = persistent `TODO-XX` tech-debt ledger | @{skill}("roadmap") = long-term abstract proposals (`{topic}.md`).

## @{num}() CLI Quick Reference (Strict 1-Based Indexing)

| Action | Command |
| :--- | :--- |
| List queue | `@{task}("agents-workflow.queue_list")` *(NEVER creates `QUEUE.md` when empty)* |
| Append item | `@{task}("agents-workflow.queue_add", detail="usage")` |
| Insert at position | `@{task}("agents-workflow.queue_insert", detail="usage")` *(default `--index 1`)* |
| Pop head (`1`) | `@{task}("agents-workflow.queue_pop")` *(deletes `QUEUE.md` when emptied)* |
| Remove position | `@{task}("agents-workflow.queue_remove", detail="usage")` *(deletes `QUEUE.md` when emptied)* |

## @{num}() Operational Rules

- **CLI-Only**: NEVER manually create, edit, or delete `QUEUE.md`.
- **Quote Hygiene**: Inside double-quoted item text, **NEVER embed `"` or backticks `` ` ``**—use `'...'` or `[...]`.

## Common Gotchas

- **NEVER pass 0-based indices to `insert --index` or `remove`**: Indexing starts at `1`; `0` errors.
- **NEVER store tracked tech debt in `queue`**: Use @{skill}("todo") when durable IDs and closure checks are needed, since `pop` discards items.
- **NEVER create an empty `QUEUE.md` manually**: Let `add`/`insert` create it on demand and `pop`/`remove` delete it when empty.
