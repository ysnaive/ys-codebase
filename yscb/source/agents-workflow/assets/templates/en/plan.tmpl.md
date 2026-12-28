# Plan Ledger

> **Plan Name**: `[TBD: plan_dir_name]`
> **Created**: [YYYY-MM-DD HH:MM]

> **Single-Frontier Ledger**: Plan lifecycle SSOT managed by `@{task}("agents-workflow.plan_new")` / `@{task}("agents-workflow.plan_add")` / `@{task}("agents-workflow.plan_insert")` / `@{task}("agents-workflow.plan_check")` / `@{task}("agents-workflow.plan_override")` / `@{task}("agents-workflow.plan_resume")` / `@{task}("agents-workflow.plan_archive")` (`[x]` passed, `[/]` frontier, `[ ]` pending, `[-]` skipped).
> **Model Recording**: Pass the platform-declared verbatim model name for the current turn to `--model` (or `Unknown` if undeclared). NEVER alter historical rows on takeover.

## 1. Timeline

- [/] `aw.discuss@init` — [discuss_init.md](./discuss_init.md)

## 2. Changelog

| Timestamp | Event | Model | Summary |
| :--- | :--- | :--- | :--- |
| [YYYY-MM-DD HH:MM] | PLAN_NEW | [Model] | Initialize plan ledger |
