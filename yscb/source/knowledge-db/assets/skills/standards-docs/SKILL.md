---
name: standards-docs
description: "Author, review, and govern repository docs/ knowledge-base files: current-state SSOT, open-tag YAML frontmatter, and D1-D4 static checks. Trigger when: reading, writing, or reviewing system docs."
---

# Knowledge-Base Governance & Authoring Standards (`standards-docs`)

Defines **domain-agnostic** SSOT principles, the open-tag YAML frontmatter contract, and static governance for `@{path}("kdb.docs://")`. Domain-specific `doc_types`, layouts, and companion rules are injected in §4.

---

## @{num}() Current-State SSOT vs. Process Records

| Carrier | Location | Lifecycle | Content |
| :--- | :--- | :--- | :--- |
| **Knowledge Base** | `@{path}("kdb.docs://")` | Evolves continuously with first-party assets | Current facts, contracts, and guides (SSOT; statically checked by `knowledge-db`) |
| **Process Ledger** | @{if.begin}(module="agents-workflow")`@{path}("aw.plans://")` / `@{path}("aw.archived://")`@{if.else}()Project process record directory@{if.end}() | Frozen read-only after archival | Exploration, decision debates, and execution logs |

> [!IMPORTANT]
> **Record only objective current facts and boundaries — never process debates, temporary ticket IDs, or chronological revision logs.**

---

## @{num}() Open-Tag Frontmatter & Static Checks (`knowledge-db`)

1. **Managed Classification**: Top YAML frontmatter containing `doc_type`, `source_paths`, or `related_docs` classifies the `.md` file into `managed_docs`; all others are `unmanaged_docs` (0 errors).
2. **Open-Tag `doc_type`**: `knowledge-db` predefines no domain `doc_type` (`doc_types: []`); `doc_type` must be a non-empty string. Downstream modules or `config://knowledge-db/contribute.json` register standard taxonomies; unregistered values load verbatim without `D1` errors.
3. **Validation Pipeline**: After editing managed docs, run `@{task}("knowledge-db.docs_check")` to verify `D1`–`D4` (header, `source_paths`, `related_docs`/links & anchors, AST symbols) plus registered downstream `checkers` (see @{skill}("manual-kdb")).

---

## @{num}() Read vs. Write SOP

- **Read / Search**: List docs via `@{task}("knowledge-db.docs_list") --scope=managed`; check unfamiliar terms via `@{task}("knowledge-db.means")`.
- **Author / Edit / Closeout Review**:
  - **[!] Mandatory Pre-Read**: Read [author_guide_and_checklist.md](./references/author_guide_and_checklist.md) before writing to follow relative-link rules, diagram precedence, frontmatter format, and the authoring checklist.

---

## @{num}() Domain Documentation Extensions

@{slot}("STANDARDS_DOCS_DOMAIN_GUIDES")
