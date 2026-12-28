# Knowledge-Base Generic Author Guide & Checklist

Domain-agnostic authoring rules for `@{path}("kdb.docs://")`: relative links, diagram precedence, YAML frontmatter, and the authoring self-checklist (see @{skill}("standards-docs") §4 for domain `doc_type` taxonomies and layouts).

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

---

## @{num}() Authoring Self-Checklist

Apply alongside @{skill}("standards-docs") SSOT rules and `@{task}("knowledge-db.docs_check")`:

- [ ] **Taxonomy & Placement**: Correct `doc_type`, audience perspective, and path per @{skill}("standards-docs") §4.
- [ ] **Valid Relative Links**: All body links and `related_docs` are valid POSIX relative paths with zero broken anchors or host absolute paths.
- [ ] **Concise & High-Signal**: Prefer tables, rule matrices, and concise diagrams over large raw code blocks; update `source_paths`, `related_docs`, and `last_updated`.
