# Phase 02: Architecture Design & Impact Inventory (`code.p02`)

```markdown
code.p02 checklist:
- [ ] 1. Map every P01 FR/EC/NFR to components, acyclic DAG boundaries, and ADRs@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false); declare "Test Strategy Category"@{if.end}()
- [ ] 2. For breaking/removed public signatures, inventory all workspace callers via manual-ast first
- [ ] 3. (Split mode) Initialize companion P06_test_plan.md draft from P06_test_plan.tmpl.md@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false) pre-mapping FT/ET/RT@{if.else}() pre-listing build/manual checks@{if.end}()
- [ ] 4. Run @{task}("agents-workflow.plan_check") -> output status card & End Turn
```

## @{num}() Carrier & Companion Contract

- **Split Mode**: write `P02_architecture_plan.md` (`@{path}("aw.template://P02_architecture_plan.tmpl.md")`) **AND initialize companion `P06_test_plan.md`** (`@{path}("aw.template://P06_test_plan.tmpl.md")`), @{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)pre-mapping `FR-XX -> FT-XX`, `EC-XX -> ET-XX`, and `RT-01` in `§1`@{if.else}()pre-listing build/static and manual `VR-01` checks in `§1`@{if.end}() (missing `P06_test_plan.md` fails `gate_p02` with `COMPANION`).
- **Auto Mode (@{skill}("auto"))**: write `P{XX}-{YY}_auto.md` `§2`; skip pre-creating `P06_test_plan.md` until `code.p06`.

## @{num}() Architecture & Mandatory Impact Inventory

- **Acyclic DAG**: enforce unidirectional layering; NEVER introduce circular deps or upward coupling from lower layers to optional upper modules.
- **Breaking-Signature Caller Inventory**: before listing impacted files for any public removal, rename, or signature change, **MUST run @{skill}("manual-ast") (`@{task}("ast.impact")`, `@{task}("ast.callers")`, `@{task}("ast.refs")`) + full-text search across production, tests, and examples** — NEVER list callers from memory.
- **ADRs (`ADR-XX` / `[P02:DR-XX]`)**: capture structural trade-offs, state-machine boundaries, and caching/consistency invariants.
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)- **Test Strategy Category (Mandatory, per @{skill}("standards-testing") `§2`)**: classify as `Existing Bug Fix` / `Existing Feature Extension` / `New Feature or Subsystem` / `Behavior-Preserving Refactor or Perf` / `Docs-Config-Prompt Only`, listing exact target test file paths (NEVER use wildcards like `tests/.../*`).
@{if.end}()

## @{num}() Diagram Priority & Mermaid Safety

- **Preference**: $\text{Markdown Table} \succ \text{Vertical Mermaid (TD / TB)} \succ \text{Horizontal Mermaid (LR)} \succ \text{Plain ASCII}$
- **Mermaid Quoting**: quote labels with parentheses/brackets (`id["Label (Info)"]`); NEVER use HTML tags.

@{slot}("CODE_P02_GUIDES")

## @{num}() Exit Checkpoint

After `@{task}("agents-workflow.plan_check")` passes, output ONLY this card and **End Turn**:

```markdown
### 🏗️ code.p02 Architecture Design Persisted
- **Artifacts**: `plans/{plan_name}/P02_architecture_plan.md`, `P06_test_plan.md` (draft; Ledger: `plan.md`)
- **Summary**: Component boundaries & DAG / Decisions `ADR-XX` / Pre-planned tests `[N]`
- **Next Action**: Confirm topology and impacted files — proceed to `code.p03` (API & Exception Contract)?
```
