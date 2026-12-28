# YS-Codebase `agents-workflow-coding` 2.0 Module

Pure-stdlib Tier 0 software engineering workflow capability pack extending `agents-workflow` and `knowledge-db` (`dependencies: agents-workflow >=2.0.0.0, ast >=2.0.0.0, core >=2.0.0.0, knowledge-db >=2.0.0.0`).

This module exposes no top-level CLI commands of its own. Instead, it contributes 3 software delivery workflows, 11 automated plan gate tasks (invoked by `yscb aw plan check`), 7 skills, 13 templates, `CodeQualityStandards.md`, 14 project extension slots, and 7 canonical `coding.*` documentation types + `check_coding_docs` checker (`contributes/knowledge-db.json`).

## Workflows Included

| Workflow ID | Step Chain | Purpose |
| :--- | :--- | :--- |
| `code.full` | `code.p01` -> `code.p02` -> `code.p03` -> `code.p04` -> `code.p05` -> `code.p06` -> `[kdb.sync-docs]` -> `code.p07` | End-to-end software delivery: requirements spec, architecture & test draft, interface/exception contracts, implementation plan, task execution, automated verification & developer sign-off, and walkthrough + 2-tier docs closeout. Supports consolidated `PXX-YY_auto.md` carriers during `/auto` cruising. |
| `code.iterate` | `code.iterate-dev` -> `code.p06` -> `[kdb.sync-docs]` -> `code.p07` | Explicitly authorized high-frequency short-cycle iteration (`revision_log.md`) bypassing upfront specs while converging through verification and documentation closeout. |
| `code.perf-loop` | `code.perf-preflight` -> `code.perf-run` -> `code.perf-review` | Invariant-preserving, evidence-driven performance optimization loop (`perf_charter.md`, `experiment_log.md`, `deferred_audit.md`, `perf_summary.md`). Automatically pruned and gate-blocked when `testing: "off"`. |

## 7 Included Agent Skills

Compiled and materialized to active host targets via `yscb aw release`:

| Skill ID | Kind | Trigger | Purpose |
| :--- | :--- | :--- | :--- |
| `manual-ast` | `manual` | `passive` | AST 2.0 exploration funnel (`grep`, `find`, `outline`, `slice`, `refs`, `impact`) and selector syntax. |
| `standards-testing` | `standard` | `passive` | Automated test matrix planning, authoring standards, and regression quality gates *(pruned when `testing: "off"`)*. |
| `code-audit` | `specialist` | `explicit` | Read-only 5-dimension source code audit and lossless refactoring prescriptions. |
| `test-audit` | `specialist` | `explicit` | Read-only test suite smell and subsystem mapping audit *(pruned when `testing: "off"`)*. |
| `workflow-code-full` | `workflow` | `passive` | Guided launcher for `code.full`. |
| `workflow-code-iterate` | `workflow` | `hybrid` | Guided launcher for `code.iterate`. |
| `workflow-code-perf-loop` | `workflow` | `passive` | Guided launcher for `code.perf-loop` *(pruned when `testing: "off"`)*. |

Also mounts coding-specific reference guides into `plan`, `auto`, and `standards-docs`.

## Configuration (`config://agents-workflow-coding`)

Configured via `AwCodingConfig` (`yscb.agents_workflow_coding.sdk`):

| Key | Allowed Values | Default | Observable Behavior |
| :--- | :--- | :--- | :--- |
| `subagents` | `"auto"` \| `"manual"` \| `"off"` | `"auto"` | Controls subagent delegation across coding workflows (`"auto"` enables proactive blind review & orthogonal delegation; `"manual"` defaults to inline execution with on-demand delegation; `"off"` prunes delegation guides and uses pure inline workflows). Developers may override locally: `python yscb.py config set agents-workflow-coding subagents manual --local`. |
| `testing` | `"on"` \| `"off"` | `"on"` | Team setting (`config.project.json`). Setting `"off"` prunes test-only skills/workflows (`standards-testing`, `test-audit`, `workflow-code-perf-loop`), switches `code.p06` to manual verification while keeping developer sign-off, blocks `code.perf-loop`, and keeps `kdb.sync-docs` / `check_coding_docs` active. |

## Documentation Governance & Project Customization

- **7 Canonical `coding.*` Types & Companion Spec Rule**: Registers `coding.overview`, `coding.architecture`, `coding.spec`, `coding.design`, `coding.reference`, `coding.guide`, `coding.adr` and `coding.spec_companion` (`check_coding_docs`) into `knowledge-db` so formal module `README.md` overviews require at least one companion `coding.spec` (`WARN` by default, `ERROR` under `kdb docs check --strict`).
- **14 Custom Project Slots (`tokens`)**: Populate `CODE_P01_GUIDES`–`CODE_P07_GUIDES`, `CODE_ITERATE_GUIDES`, `CODE_PERF_LOOP_GUIDES`, `MANUAL_AST_TOOLS`, `MANUAL_AST_GUIDES`, `STANDARDS_TESTING_GUIDES`, `CODE_AUDIT_STANDARDS`, or `TEST_AUDIT_STANDARDS` in `config://agents-workflow/contribute.json`.
- **Activation**:

```bash
python yscb.py aw compile
python yscb.py aw release
python yscb.py aw workflow list
```
