# YSCB 2.0 Skill & Workflow Extension Contract (`extension-guide`)

Loaded on demand by @{skill}("skill-creator") for `kind`/`trigger` contracts, Stage-1 slot formatting rules, and incremental project/module JSON templates (standards live in `@{path}("aw.standard://SkillDesignStandards.md")` and `@{path}("aw.standard://YscbSkillDesignToolStandards.md")`).

## Contents

- [1. Six Families and kind/trigger Contract](#1-six-families-and-kindtrigger-contract)
- [2. Live Stage-1 Slot Discovery & Format Rules](#2-live-stage-1-slot-discovery--format-rules)
- [3. Project 3-Track and Module Workflow JSON Templates](#3-project-3-track-and-module-workflow-json-templates)

---

## @{num}() Six Families and kind/trigger Contract

- **Layer-1 Paths**: Project extensions live at `config://agents-workflow/{skills,snippets}/` (flat—NEVER nest `assets/`); module assets live at `assets/{skills,standards,templates,references}/` (host paths resolved via `@{task}("agents-workflow.target_list")`).
- **`kind`**: `command` / `protocol` (unprefixed), `workflow` (`workflow-*`), `standard` (`standards-*`), `manual` (`manual-*`), `how` (`how-to-*`), `specialist` / `meta`.
- **`trigger`**: `explicit` (B-Strict hard-locked command only, `≤ 100` chars), `passive` (Track A ambient or dual-entry workflow, `≤ 300` chars, target `≤ 250`), `hybrid` (B-Assist explicit-request helper ONLY, `≤ 180` chars).
- **`AGENTS_SKILL_ROUTING`**: Reserved ONLY for rare native-tool override / fail-on-deviation guards; load routine `standard`/`manual` skills via `description` and step `Guide:`.

---

## @{num}() Live Stage-1 Slot Discovery & Format Rules

- **Authoritative Slot List**: Run `@{task}("agents-workflow.list_cmd") slots` to inspect all live Stage-1 slots (base and module-contributed) instead of relying on a static table.
- **Format Contract**: All prose slots accept standard Markdown blocks; **`AGENTS_SKILL_ROUTING` is `[Table Row]` ONLY** — every injected snippet MUST be strict single-line two-column GFM rows (``| **Trigger** | `@{literal.begin}()@{skill}("<id>")@{literal.end}()` |``) with zero blank lines, headings, or surrounding prose (the compiler joins parts with `\n`).

---

## @{num}() Project 3-Track and Module Workflow JSON Templates

### @{num}() Project Tier `config://agents-workflow/contribute.json`

- **Track 1 (Pure Slot Snippet)**: Add `snippets/p_custom.md` + `inserts`:

```json
{
  "inserts": [
    { "token": "AGENTS_STANDARDS", "mode": "below", "uri": "config://agents-workflow/snippets/p_custom.md" }
  ]
}
```

- **Track 2 (Native-Tool Interception)**: Create `skills/db-guard/SKILL.md` + single-line table row `snippets/db_guard_routing.md` (``| **Before running database migration tools** | `@{literal.begin}()@{skill}("db-guard")@{literal.end}()` |``):

```json
{
  "skills": {
    "db-guard": { "source": "config://agents-workflow/skills/db-guard", "kind": "manual", "trigger": "passive" }
  },
  "inserts": [
    { "token": "AGENTS_SKILL_ROUTING", "mode": "below", "uri": "config://agents-workflow/snippets/db_guard_routing.md" }
  ]
}
```

- **Track 3 (6-Family Skill + Optional References)**:

```json
{
  "skills": {
    "standards-shader-pipeline": {
      "source": "config://agents-workflow/skills/standards-shader-pipeline",
      "kind": "standard",
      "trigger": "passive",
      "references": {
        "pipeline.md": "config://agents-workflow/skills/standards-shader-pipeline/references/pipeline.md"
      }
    }
  }
}
```

### @{num}() Module Tier `contributes/agents-workflow.json` (`steps` / `workflows` / `wires`)

Use lowercase kebab-case keys without `@` or `#` (`@{literal.begin}()Workflow@{param}@{literal.end}()` broadcasts the param to child steps):

```json
{
  "steps": {
    "mymod.design": {
      "title": "Domain Design Spec",
      "summary": "Author and verify domain design specification",
      "param": "optional",
      "param_hint": "topic",
      "standalone": false,
      "refs": { "skills": ["standards-mymod"], "docs": ["skill://standards-mymod/references/design.md"] },
      "outputs": [{ "path": "design_{param}.md", "template": "aw.template://mymod_design.tmpl.md", "description": "Design doc" }],
      "prepare": "agents-workflow.scaffold_outputs",
      "gates": ["agents-workflow.check_outputs"]
    }
  },
  "workflows": {
    "mymod.full": {
      "title": "Full Domain Delivery Flow",
      "summary": "Standard workflow chaining discussion and domain design",
      "param": "optional",
      "param_hint": "topic",
      "chain": ["aw.discuss", "mymod.design"]
    }
  },
  "wires": [
    { "step": "mymod.audit", "after": ["mymod.design"], "scope": ["mymod.full"] }
  ]
}
```

> Finish with the 3-step verification and release gate in `@{path}("aw.standard://YscbSkillDesignToolStandards.md")` §3.
