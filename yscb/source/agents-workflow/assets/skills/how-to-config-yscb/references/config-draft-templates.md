# YSCB 2.0 Config Draft Templates & Two-Tier Split (`config-draft-templates`)

Loaded on demand by @{skill}("how-to-config-yscb") during Step 2 to draft first-party alignment and two-tier config fixes.

---

## @{num}() Two-Tier Config Write Boundaries & `.gitignore`

| Config Tier | Target | Typical Keys | Git Tracked |
| :--- | :--- | :--- | :---: |
| **Team-Shared Config** | `config://<module>/config.project.json` | `paths.{plans,archived,roadmap}`, `skill_prefix`, `skill_postfix`, team module params | Commit |
| **Project Workflow Extensions** | `config://agents-workflow/contribute.json` + `snippets/*.md` | `inserts` (`PROJECT_ROLE_AND_BOUNDARIES`, etc.), custom `skills` | Commit |
| **Personal Local Preferences** | `config.local/` (via `@{task}("agents-workflow.target_set")` / `@{task}("core.config.set") ... --local`; NEVER hand-edit) | `release_targets`, local ports & secrets | **NEVER Commit** |

> **Mandatory `.gitignore`**: `config.local/`, `storage.local/`, `*.local.json`.

---

## @{num}() Project Role & Boundaries Draft (`project_role.md`)

Path: `config://agents-workflow/snippets/project_role.md` (~80–120 tokens across 3 bullets):

```markdown
- **1. Role & Mission**: Core engineer/contributor for `[Project Name]`; primary mission: `[1-sentence mission]`.
- **2. First-Party Scope**: `[core source, test, and docs dirs]`; daily work, verification, and troubleshooting focus **100% here**.
- **3. External Toolkits & Black Boxes**:
  - **Runtime & Third-Party**: Treat `module://` (read bundled `README.md` only), `config.local/`, `storage.local/`, `.venv/`, `node_modules/`, and `vendor/` as stable black boxes; NEVER deep-read internals or edit directly.
  - **Layer-2 Read-Only Projection**: Host managed blocks and skill dirs reported by `@{task}("agents-workflow.target_list")` are compiler outputs—NEVER edit manually or hardcode personal host dirs in Git. Route changes via Layer-1 `config://agents-workflow/` and sync with `@{task}("agents-workflow.compile_cmd")` and `@{task}("agents-workflow.release_cmd")`.
```

---

## @{num}() Minimal `contribute.json` Incremental Template

Path: `config://agents-workflow/contribute.json` (preserve existing keys; merge `inserts` minimally):

```json
{
  "inserts": [
    {
      "token": "PROJECT_ROLE_AND_BOUNDARIES",
      "mode": "below",
      "uri": "config://agents-workflow/snippets/project_role.md"
    }
  ]
}
```

> When domain modules are installed, align their declared slots (`@{task}("agents-workflow.list_cmd") slots`) and first-party search spaces in the same draft pass.
