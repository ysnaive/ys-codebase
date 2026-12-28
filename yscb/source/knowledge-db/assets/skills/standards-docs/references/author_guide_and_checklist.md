# Knowledge-Base Generic Author Guide & Checklist

Domain-agnostic authoring rules for `@{path}("kdb.docs://")`: relative links, diagram precedence, YAML frontmatter, alerts, and the 5-point self-checklist (see @{skill}("standards-docs") §4 for domain `doc_type` taxonomies and layouts).

---

## @{num}() Authoring Standards

### @{num}() Relative Hyperlinks Only
- Use standard POSIX paths relative to the current file for all links and `related_docs` (e.g., `[Overview](./OVERVIEW.md)`, `[Related](../other/guide.md)`).
- **Never hardcode host absolute paths** (`/workspace/...`, `C:\...`, `file:///`).

### @{num}() Diagram Precedence & Mermaid
`Markdown Table > Vertical Mermaid (TD / TB) > Horizontal Mermaid (LR) > Plain-Text ASCII Art`
- Never emit Mermaid in terminal output. In `.md` docs, prefer vertical Mermaid (`flowchart TD`, `sequenceDiagram`, `stateDiagram-v2`) and double-quote node labels containing special characters (e.g. parentheses).

### @{num}() Generic YAML Frontmatter
```yaml
---
doc_type: "<domain.type or custom open tag>"
status: "draft | active | deprecated | archived"
source_paths:                # Optional: covered first-party asset paths (omit if none)
  - "<first-party asset path>"
related_docs:                # Optional: relative paths to related docs (optional #anchor)
  - "./RELATED.md"
last_updated: "YYYY-MM-DD"
---
```
> `doc_type` is required and non-empty. Prefer values registered in `contributes.knowledge-db.doc_types` (see @{skill}("standards-docs") §4); unregistered tags load verbatim.

### @{num}() Alert Severity Matrix
| Level | Use When |
| :--- | :--- |
| `[!CAUTION]` | Severe bugs, data corruption, irreversible side effects, or security risks |
| `[!WARNING]` | Misuse patterns harming stability, compatibility, or consistency |
| `[!NOTE]` | Non-obvious design background (Why) |
| `[!TIP]` | Recommended best practices and operational tips |

---

## @{num}() 5-Point Self-Checklist

- [ ] **1. Current-State SSOT**: Objective current facts and contracts only — no debates, ticket IDs, or unlanded future-tense claims.
- [ ] **2. Taxonomy & Placement**: Correct `doc_type`, audience perspective, and path per @{skill}("standards-docs") §4.
- [ ] **3. Valid Relative Links**: All body links and `related_docs` are valid relative paths with zero broken anchors or host absolute paths.
- [ ] **4. Concise & High-Signal**: Use tables, rule matrices, and concise diagrams; avoid pasting large raw code blocks.
- [ ] **5. Clean Static Checks**: Updated `source_paths`, `related_docs`, and `last_updated`, and ran `@{task}("knowledge-db.docs_check")` with 0 errors across `D1`–`D4` and downstream `checkers`.
