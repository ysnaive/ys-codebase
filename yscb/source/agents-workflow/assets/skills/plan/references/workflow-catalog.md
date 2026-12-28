# Registered Workflow Catalog & Advanced Plan CLI (`workflow-catalog`)

Loaded on demand by @{skill}("plan") to inspect registered workflows/steps or run advanced / `[GATED]` plan commands (per-step rules live in the step manuals linked from @{skill}("plan")).

## @{num}() Registered Workflows & Standalone Steps

@{aw.workflows_catalog}()

## @{num}() Advanced & `[GATED]` Plan CLI

- **Introspection & Focus**: `@{task}("agents-workflow.plan_current")`, `@{task}("agents-workflow.plan_set_active", detail="usage")`, `@{task}("agents-workflow.workflow_list")`, `@{task}("agents-workflow.workflow_show", detail="usage")`
- **Search**: `@{task}("agents-workflow.plan_search", detail="usage")`
- **Override (`[GATED]`: same-turn approval + `--approve=<token>`) & Archive (`[CONDITIONAL]`)**:
  - `@{task}("agents-workflow.plan_override", detail="usage")` (`--skip` or `--truncate`, requires `-m`)
  - `@{task}("agents-workflow.plan_archive", detail="usage")` (archives `CLOSED` plans to `@{path}("aw.archived://")` on explicit request)
