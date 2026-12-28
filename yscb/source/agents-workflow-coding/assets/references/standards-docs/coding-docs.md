# Seven Canonical Software Doc Types & Two-Tier Alignment (`coding-docs`)

Attached to @{skill}("standards-docs"). Defines the **7 `coding.*` doc types** (`contributes/knowledge-db.json`), the **`coding.spec` companion gate**, and "Meso `@{path}("kdb.docs://")` + Micro Docstrings" alignment for `code.p04`, `kdb.sync-docs`, and `code.p07`.

---

## @{num}() Seven Canonical `coding.*` Document Types

Organize `@{path}("kdb.docs://")` by `<Category>` (domain/module/subsystem path), separating reader perspective into 7 types:

| `doc_type` | Purpose & Audience | Typical Carrier | Maintenance Trigger |
| :--- | :--- | :--- | :--- |
| **`coding.overview`** | Module overview, boundaries, reading map (newcomer / Agent) | `docs/README.md`<br>`docs/_project/OVERVIEW.md`<br>`docs/<Category>/README.md` | Boundary or sub-topic changes; formal modules require a companion `coding.spec`. |
| **`coding.architecture`** | Global static topology, layering, unidirectional DAG (architect) | `docs/_project/ARCHITECTURE.md` | Cross-module topology or dependency direction changes. |
| **`coding.spec`** | **Downstream consumer spec & external-behavior SSOT** (bug criteria) | `docs/<Category>/spec.md`<br>`docs/<Category>/*_spec.md` | Align before/with any public behavior or contract change. |
| **`coding.design`** | Internal design, cross-entity pipelines, state machines (maintainer) | `docs/<Category>/<topic>.md` | Complex control-flow or internal-invariant changes. |
| **`coding.reference`** | Exact CLI flags, Public APIs, schemas, error codes, config (lookup) | `docs/_project/CLI_SPECIFICATION.md`<br>`docs/<Category>/reference.md` | Any CLI flag, config field, or public schema change. |
| **`coding.guide`** | Setup, config, deployment, migration, troubleshooting (operator) | `docs/<Category>/*_guide.md`<br>`docs/_project/*_guide.md` | Onboarding, env setup, or migration workflow changes. |
| **`coding.adr`** | ADRs & pitfall notes (`DN-XX` + `[!CAUTION]`: counterintuitive trade-offs) | `docs/<Category>/DESIGN_NOTES.md` | **MUST pre-read** before editing complex modules; pitfalls & trade-offs ONLY (NEVER a changelog). |

### Formal Module `coding.spec` Companion Gate (`coding.missing_spec`)

- Any `<Category>/README.md` under `@{path}("kdb.docs://")` (excluding root `README.md` and `_project/`; nested `<Category>` supported) with `doc_type: "coding.overview"`, `status` in `active`/`draft`, and non-empty `source_paths` is a **formal module entrypoint**.
- Every formal module entrypoint **MUST** have >= 1 `active`/`draft` `coding.spec` in the same `<Category>/` subtree OR linked via `related_docs`.
- Enforced by `agents-workflow-coding.check_coding_docs` during `kdb docs check` and `kdb.sync-docs`: `WARN` (`CUSTOM_RULE:coding.missing_spec`) by default; `ERROR` under `--strict`.

---

## @{num}() Two-Tier Documentation Alignment

Process history stays in `@{path}("aw.plans://")` and `@{path}("aw.archived://")`; software docs align across two tiers:
1. **Meso (`@{path}("kdb.docs://")`)**: separate by the 7 `coding.*` types (NEVER cram `coding.spec`, `coding.design`, and `coding.adr` into one bloated doc). **NEVER paste large code dumps** — use contract tables, state matrices, or vertical Mermaid diagrams (`TD` / `sequenceDiagram`).
2. **Micro (Docstrings & Why-Driven Comments)**: every new/changed Public API MUST carry an accurate docstring (responsibility, params, returns, explicit exceptions). Document ONLY non-obvious invariants/trade-offs ("why"); **NEVER leave `FR-XX`, `EC-XX`, `DR-XX`, `REV-XX`, `D1-D5`, or `S1-S6` IDs in code or docstrings**.

---

## @{num}() Workflow Integration

- **`code.p04`**: declare impacted `coding.*` carriers and Public API docstrings in the two-tier impact table.
- **`kdb.sync-docs`**: run post-`code.p06` to validate managed docs, `D1`–`D4` anchors, and `coding.missing_spec`.
- **`code.p07`**: verify zero broken links, zero code dumps, and zero ticket comments against this table and `author_guide_and_checklist.md` before checking off `P07_walkthrough.md`.
