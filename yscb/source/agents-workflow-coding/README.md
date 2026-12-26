# YS-Codebase `agents-workflow-coding` 2.0 Module

Pure-stdlib Tier 0 software engineering workflow capability pack extending `agents-workflow` and `knowledge-db` (`dependencies: agents-workflow >=2.0.0.0, ast >=2.0.0.0, core >=2.0.0.0, knowledge-db >=2.0.0.0`).

This module exposes no top-level CLI commands of its own. Instead, it contributes software engineering workflows, 11 pure-SDK plan gate tasks (invoked automatically by `yscb aw plan check`), 7 skills, 13 templates, `CodeQualityStandards.md`, 7 canonical `coding.*` documentation types + `check_coding_docs` checker (`contributes/knowledge-db.json`), and slot injections into `agents-workflow`.

## Workflows Included

| Workflow ID | Step Chain | Purpose |
| :--- | :--- | :--- |
| `code.full` | `code.p01` -> `code.p02` -> `code.p03` -> `code.p04` -> `code.p05` -> `code.p06` -> `code.p07` | End-to-end software delivery: requirements spec, architecture & test draft, interface/exception contracts, implementation plan, task execution, automated test & binary sign-off, and walkthrough + 2-tier docs closeout. Supports consolidated `PXX-YY_auto.md` fast-path during `/auto` cruising. |
| `code.iterate` | `code.iterate-dev` -> `code.p06` -> `code.p07` | Explicitly authorized high-frequency short-cycle iteration (`revision_log.md`) bypassing upfront specs while converging through verification and documentation closeout. |
| `code.perf-loop` | `code.perf-preflight` -> `code.perf-run` -> `code.perf-review` | Invariant-preserving, evidence-driven performance optimization loop (`perf_charter.md`, `experiment_log.md`, `deferred_audit.md`, `perf_summary.md`). Automatically hidden when `testing: "off"`. |

## 7 Included Agent Skills

Compiled and materialized to your active host targets via `yscb aw release`:

| Skill ID | Kind | Trigger | Purpose |
| :--- | :--- | :--- | :--- |
| `manual-ast` | `manual` | `passive` | AST 2.0 exploration funnel (`grep`, `find`, `outline`, `slice`, `refs`, `impact`) and selector syntax. |
| `standards-testing` | `standard` | `passive` | Automated test matrix planning, authoring standards, and regression quality gates *(pruned when `testing: "off"`)*. |
| `code-audit` | `specialist` | `explicit` | Read-only 5-dimension source code audit and lossless refactoring prescriptions. |
| `test-audit` | `specialist` | `explicit` | Read-only test suite smell and subsystem mapping audit *(pruned when `testing: "off"`)*. |
| `workflow-code-full` | `workflow` | `hybrid` | Guided launcher for `code.full`. |
| `workflow-code-iterate` | `workflow` | `hybrid` | Guided launcher for `code.iterate`. |
| `workflow-code-perf-loop` | `workflow` | `hybrid` | Guided launcher for `code.perf-loop`. |

In addition, `agents-workflow-coding` mounts coding-specific reference guides into `agents-workflow` (`plan`, `auto`) and `knowledge-db` (`standards-docs`).

## Configuration (`config://agents-workflow-coding`)

Configured via `AwCodingConfig` (`yscb.agents_workflow_coding.sdk`):

| Key | Allowed Values | Default | Scope & Behavior |
| :--- | :--- | :--- | :--- |
| `testing` | `"on"` \| `"off"` | `"on"` | Team setting (`config.project.json`). Set `"off"` for repos without automated test suites to prune test-only skills/workflows and switch `code.p06` to manual verification mode. |
| `subagents` | `"auto"` \| `"manual"` \| `"off"` | `"auto"` | Controls subagent delegation behavior across coding workflows. Developers may override locally via `python3 yscb.py config set agents-workflow-coding subagents manual --local`. |

## How It Extends `agents-workflow`

- **Pure-SDK Plan Gates & Doc Checker (`module_entry.py`)**: Registers 11 `[SAFE]` gate tasks (`gate_p01`–`gate_p07`, `gate_iterate_dev`, `gate_perf_preflight`, `gate_perf_run`, `gate_perf_review`) bound to each step in `contributes/agents-workflow.json`, plus `check_coding_docs` (`lock=None`) contributed to `knowledge-db.checkers` alongside the 7 canonical `coding.*` `doc_types` (`coding.overview`, `coding.architecture`, `coding.spec`, `coding.design`, `coding.reference`, `coding.guide`, `coding.adr`).
- **Custom Project Slots (`tokens`)**: Declares host-project extension slots (`CODE_P01_GUIDES`–`CODE_P07_GUIDES`, `CODE_ITERATE_GUIDES`, `CODE_PERF_LOOP_GUIDES`, `MANUAL_AST_TOOLS`, `MANUAL_AST_GUIDES`, `STANDARDS_TESTING_GUIDES`, `CODE_AUDIT_STANDARDS`, `TEST_AUDIT_STANDARDS`) that projects can populate in `config://agents-workflow/contribute.json`.
- **Activation**: After installing `agents-workflow-coding`, run:

```bash
python3 yscb.py aw compile
python3 yscb.py aw release
python3 yscb.py aw workflow list
```
