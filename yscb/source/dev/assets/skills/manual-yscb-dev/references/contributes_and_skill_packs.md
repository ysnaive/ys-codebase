# Contributes 2.0 & Pure `agents-workflow` Skill Packs

Core 2.0 Host/Donor Contributes architecture, ecosystem host points, and complete blueprint for pure `agents-workflow` Skill Contribution Packs.

---

## @{num}() Contributes 2.0 (Host & Donor)

Python-declared typed extension points compile in memory at build time into `contributes/_schema.json`.

### @{num}() Host Side
- Declare `extension_points` on `Module` via `ExtensionPointSpec(name, payload_type, description="", merge_strategy=MergeStrategy.MERGE, strict_fields=True)` from `core.surface.sdk`.
- `MergeStrategy`: `MERGE` (recursive dict), `EXTEND` (ordered list append/dedupe), `REPLACE` (override), `UNIQUE` (forbid key collision), `BUCKET_BY_DONOR` (group by donor ID). Fine-tune fields with `Annotated[T, ContribField(merge=MergeStrategy.EXTEND, dedupe=True)]`.
- Read at runtime: `agg = ctx.load_contributes()` -> `agg.decode_point("point_name", MyType)`; check origin via `agg.provenance`.

```python
from dataclasses import dataclass
from core.surface.sdk import ExtensionPointSpec, MergeStrategy, Module

@dataclass(frozen=True, slots=True)
class RuleContrib:
    task_id: str
    enabled: bool = True

class MyHostModule(Module):
    id = "my_host"
    extension_points = (
        ExtensionPointSpec(
            name="rules",
            payload_type=tuple[RuleContrib, ...],
            merge_strategy=MergeStrategy.EXTEND,
            description="Custom validation tasks from donor modules.",
        ),
    )
```

### @{num}() Donor Side
- Author `module.source://<donor>/contributes/<target_host>.json` matching `<target_host>`'s `ModuleId`. Undeclared keys or bad types fail `CONTRIBUTES_SCHEMA_VIOLATION` in `@{task}("dev.check")`.
- Discover/validate via CLI (NEVER guess fields): `@{task}("core.contributes.list")`, `@{task}("core.contributes.inspect") <host_mod>`, `@{task}("core.contributes.check")`.

---

## @{num}() Built-In Ecosystem Host Points

| Target File | Host | Extension Points |
| :--- | :--- | :--- |
| `contributes/core.json` | `core` | `uri_schemes`, `spaces`, `gated_allow_rules`, `health_checks`, `locales` |
| `contributes/dev.json` | `dev` | `check_validators` (`CheckValidatorInput` with precompiled `tasks_index` -> `CheckValidatorOutput`) |
| `contributes/agents-workflow.json` | `agents-workflow` | `skills`, `standards`, `templates`, `tokens`, `inserts`, `macros`, `targets`, `steps`, `workflows`, `wires` |

---

## @{num}() Pure `agents-workflow` Skill Contribution Packs

Ship domain skills, standards, workflows, and bilingual templates as a lightweight **Pure Skill Pack** module (e.g., `yslib-skills`) with minimal Python.

### @{num}() Directory Layout

```text
module.source://<pack_id>/
├── manifest.json                         # schema_version: 2; deps: core + agents-workflow
├── README.md                             # Downstream pack guide
├── module_entry.py                       # Minimal pure-SDK Module (~15 lines)
├── configurable/config.project.json.tmpl # {}
├── contributes/agents-workflow.json      # skills, inserts, standards, templates, workflows
├── assets/
│   ├── skills/<skill-id>/
│   │   ├── SKILL.md                      # Frontmatter: name == <skill-id>, description
│   │   └── references/*.md               # 1-level refs (auto-discovered; MUST be linked)
│   ├── snippets/*.md                     # Slot insert fragments
│   └── templates/{en,zh-TW}/my_doc.tmpl.md # Required en/ fallback + optional BCP-47 locales
└── tests/__init__.py                     # Validated automatically by Auto-Contract 2.0
```

### @{num}() Minimal `manifest.json` & `module_entry.py`
Scaffold via `@{task}("dev.create") <pack_id>`, then add dependency via `@{task}("dev.manifest.dep") <pack_id> agents-workflow ">=2.0.0.0"`. Keep `module_entry.py` minimal (single `status` task or metadata-only `Module`; clear `onboarding` via `@{task}("dev.manifest.set")` if exposing no CLI task):

```python
from __future__ import annotations
from dataclasses import dataclass
from core.surface.sdk import Module, SecurityTier, TaskContext, task

@dataclass(frozen=True, slots=True)
class PackStatus:
    module_id: str
    def render_text(self) -> str:
        return f"[{self.module_id}] skill pack installed"

class YslibSkillsModule(Module):
    id = "yslib-skills"
    description = "Domain skills and templates for YsLib repositories"

    @task(cli=("status",), summary="Show skill pack status", security=SecurityTier.SAFE)
    def status(self, ctx: TaskContext) -> PackStatus:
        _ = ctx
        return PackStatus(module_id=self.id)
```

### @{num}() Registering `contributes/agents-workflow.json`

```json
{
  "skills": {
    "yslib-guide": {
      "source": "module://yslib-skills/assets/skills/yslib-guide",
      "kind": "manual",
      "trigger": "passive",
      "apply_affix": true,
      "references": {
        "api_patterns.md": "module://yslib-skills/assets/skills/yslib-guide/references/api_patterns.md"
      }
    }
  },
  "inserts": [
    {
      "token": "AGENTS_SKILL_ROUTING",
      "mode": "below",
      "const": "| Editing YsLib domain code | @{literal.begin}()@{skill}(\"yslib-guide\")@{literal.end}() |"
    },
    {
      "token": "AGENTS_STANDARDS",
      "mode": "below",
      "uri": "module://yslib-skills/assets/snippets/yslib_rules.md"
    }
  ],
  "templates": {
    "yslib_spec": {
      "source": "module://yslib-skills/assets/templates/{lang}/yslib_spec.tmpl.md",
      "description": "Localized YsLib spec template with BCP-47 fallback to en"
    }
  }
}
```

- **Skill Fields**: `kind` (`command|protocol|standard|manual|how|specialist|meta|workflow`), `trigger` (`explicit|passive|hybrid`), `apply_affix` (default `true`).
- **Auto-Discovery & Orphan Rule**: Compiler auto-discovers 1-level `references/*.md` under `source` (explicit `references`/`scripts`/`assets` maps support cross-module mounts or overrides). **Link every reference file from `SKILL.md`** (e.g., `./references/api_patterns.md`), or compilation warns `AW_ORPHAN_REFERENCE`.
- **Slot `inserts`**: Target host `tokens` (`AGENTS_SKILL_ROUTING`, `AGENTS_STANDARDS`, `HOW_TO_YSCB_MODULES`, `HOW_TO_CONFIG_MODULES`, `WORKFLOW_DISCUSS_GUIDES`, `PLAN_SELECTION_HINTS`) with `mode` (`above|replace|below`) and exclusive `uri` or `const`.
- **BCP-47 Template Fallback**: Use `{lang}` (or `en/...`) under `assets/templates/`. Compiler resolves `aw.language` (inherits `core.locale` on `"auto"`) progressively (`zh-TW -> zh -> en -> flat`). Always ship `en/`.
- **Workflows**: Declare `steps` (`<ns>.<kebab-name>`, optional `prepare`/`gates`/`on_resume`), `workflows` (`chain`), and `wires` (`step`, `after`, `before`, `scope`). Legacy `actions`/`composites` fail `AW_WORKFLOW_INVALID`.

### @{num}() Compile-Time Macro Catalog

Wrap literal macro examples in `@{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}()` to preserve them across both compile stages:

@{literal.begin}()
| Macro | Stage | Purpose & Syntax |
| :--- | :---: | :--- |
| `@{slot}("TOKEN")` | 1 | Expands `inserts` in `above -> replace -> below` order |
| `@{include}("module://...")` | 1 | Inlines a VFS Markdown fragment |
| `@{ignore.begin}()...@{ignore.end}()` | 1 | Strips maintainer-only comments |
| `@{num}()` / `@{num}("grp", "style")` | 2 | Post-pruning auto-numbering (`#` headings or named groups: `arabic`, `alpha`, `ALPHA`, `roman`, `ROMAN`, `greek`, `GREEK`, `circled`) |
| `@{lang}("tag"\|"directive"\|"chain")` | 2 | Emits effective BCP-47 tag, agent language directive, or fallback chain |
| `@{task}("<mod>.<task>", detail=...)` | 2 | Renders verified CLI syntax (`cmd`/`usage`/`brief`/`full`) from `tasks.index.json` |
| `@{skill}("<skill-id>")` | 2 | Resolves affixed skill name/trigger (guard optional skills with `@{if}`) |
| `@{path}("skill://..."\|"aw.template://...")` | 2 | Resolves verified POSIX relative path for skills, standards, templates, or VFS URIs |
| `@{locale}("<key>")` | 2 | Resolves host dialect vocabulary from `locales/definition.json` |
| `@{if.begin}(...)...@{if.elif}(...)...@{if.else}()...@{if.end}()` | 2 | Conditional pruning by `target`, `module`, `has_skill`, or `config="<mod>:<dotted.key>"` (`value`, `expect`) |
@{literal.end}()

### @{num}() Skill Pack Verification Loop
1. `@{task}("dev.check") <pack_id> --strict` — Runs `agents-workflow` dry-run validator (catches dead `@{literal.begin}()@{task}/@{skill}/@{path}@{literal.end}()`, bad frontmatter, cycles, `AW_ORPHAN_REFERENCE`).
2. `@{task}("dev.test") <pack_id>` — Runs Auto-Contract 2.0 and pack tests in sandbox.
3. `@{task}("dev.build") <pack_id> && @{task}("core.install") <pack_id>@build --force` — Materializes pack into `module://<pack_id>/`.
4. `@{task}("agents-workflow.compile_cmd")` and `@{task}("agents-workflow.release_cmd")` — Compiles and projects to active host targets.
