# Contributes 2.0 & Pure `agents-workflow` Skill Packs

Core 2.0 Host/Donor Contributes architecture, ecosystem host points, and complete blueprint for pure `agents-workflow` Skill Contribution Packs.

## Contents

- [1. Contributes 2.0 Host and Donor](#1-contributes-20-host-and-donor)
- [2. Built-In Ecosystem Host Points](#2-built-in-ecosystem-host-points)
- [3. Pure agents-workflow Skill Contribution Packs](#3-pure-agents-workflow-skill-contribution-packs)

---

## @{num}() Contributes 2.0 Host and Donor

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

## @{num}() Pure agents-workflow Skill Contribution Packs

Ship domain skills, standards, workflows, and bilingual templates as a lightweight **Pure Skill Pack** module (e.g., `yslib-skills`) with minimal Python.

### @{num}() Skill Pack Delta Layout

Scaffold the base module via `@{task}("dev.create") <pack_id>`, then add only the skill-pack delta:
- `contributes/agents-workflow.json` — registers `skills`, `inserts`, `standards`, `templates`, and `workflows`.
- `assets/skills/<skill-id>/SKILL.md` (+ optional 1-level `references/*.md`, auto-discovered and MUST be linked).
- `assets/snippets/*.md` — optional slot insert fragments.
- `assets/templates/{en,<lang>}/*.tmpl.md` — required `en/` fallback plus optional BCP-47 locales.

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

### @{num}() Compile-Time Macros

See `@{path}("aw.standard://YscbSkillDesignToolStandards.md")` for the complete Stage-1 and Stage-2 compile-time macro catalog (`@{literal.begin}()@{slot}, @{include}, @{ignore}, @{num}, @{lang}, @{task}, @{skill}, @{path}, @{locale}, @{if}@{literal.end}()`). Wrap illustrative macro syntax in `@{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}()` to preserve it across both compile stages.

### @{num}() Skill Pack Verification Loop
1. `@{task}("dev.check") <pack_id> --strict` — Runs `agents-workflow` dry-run validator (catches dead `@{literal.begin}()@{task}/@{skill}/@{path}@{literal.end}()`, bad frontmatter, cycles, `AW_ORPHAN_REFERENCE`).
2. `@{task}("dev.test") <pack_id>` — Runs Auto-Contract 2.0 and pack tests in sandbox.
3. `@{task}("dev.build") <pack_id> && @{task}("core.install") <pack_id>@build --force` — Materializes pack into `module://<pack_id>/`.
4. `@{task}("agents-workflow.compile_cmd")` and `@{task}("agents-workflow.release_cmd")` — Compiles and projects to active host targets.
