# YSCB 2.0 Skill & Workflow Extension Contract (`extension-guide`)

Loaded on demand by @{skill}("skill-creator") for `kind`/`trigger` contracts, the 15 base Stage-1 slots, and incremental project/module JSON templates (standards live in `@{path}("aw.standard://SkillDesignStandards.md")` and `@{path}("aw.standard://YscbSkillDesignToolStandards.md")`).

## Contents

- [1. Six Families and kind/trigger Contract](#1-six-families-and-kindtrigger-contract)
- [2. Core 15 Base Stage-1 Slot Map](#2-core-15-base-stage-1-slot-map)
- [3. Project 3-Track and Module Workflow JSON Templates](#3-project-3-track-and-module-workflow-json-templates)

---

## @{num}() Six Families and kind/trigger Contract

- **Layer-1 Paths**: Project extensions live at `config://agents-workflow/{skills,snippets}/` (flat—NEVER nest `assets/`); module assets live at `assets/{skills,standards,templates,references}/` (host paths resolved via `@{task}("agents-workflow.target_list")`).
- **`kind`**: `command` / `protocol` (unprefixed), `workflow` (`workflow-*`), `standard` (`standards-*`), `manual` (`manual-*`), `how` (`how-to-*`), `specialist` / `meta`.
- **`trigger`**: `explicit` (explicit command only), `passive` (ambient or `Guide:`-driven), `hybrid` (explicit command and natural intent).
- **`AGENTS_SKILL_ROUTING`**: Reserved ONLY for rare native-tool override / fail-on-deviation guards; load routine `standard`/`manual` skills via `description` and step `Guide:`.

---

## @{num}() Core 15 Base Stage-1 Slot Map

Run `@{task}("agents-workflow.list_cmd") slots` for live slots including installed modules. `agents-workflow` provides **15 base slots** (`AGENTS_SKILL_ROUTING` is **`[Table Row]`**—strict single-line two-column GFM rows):

| Category | Token Name | Host File | Format | Purpose |
| :--- | :--- | :--- | :---: | :--- |
| **Global** | `PROJECT_ROLE_AND_BOUNDARIES` | `AgentsStandards.md` §0 | Prose | Role, first-party scope & black boxes |
| **Global** | `AGENTS_SKILL_ROUTING` | `AgentsStandards.md` §2 | **`[Table Row]` (2 cols)** | Rare native-tool override rows |
| **Global** | `AGENTS_STANDARDS` | `AgentsStandards.md` end | Prose | Extra project engineering standards |
| **Init/CLI** | `WORKFLOW_CONTEXTINIT` | `context-init/SKILL.md` | Prose | Extra warm-start outline checks |
| **Init/CLI** | `AGENTS_CLI_GUIDE` | `manual-yscb-cli/SKILL.md` | Prose | Module CLI guardrails & tiers |
| **Init/CLI** | `HOW_TO_YSCB_MODULES` | `how-to-yscb/SKILL.md` | Prose | Installed module quick-ref cards |
| **Init/CLI** | `HOW_TO_CONFIG_MODULES` | `how-to-config-yscb/SKILL.md` | Prose | Module config diagnostic checks |
| **Planning** | `PLAN_PREFLIGHT_CHECKS` | `plan/SKILL.md` §1 | Prose | Pre-flight checks before plan new/add |
| **Planning** | `PLAN_SELECTION_HINTS` | `plan/SKILL.md` §2 | Prose | Domain workflow hints (full catalog in `plan/references/workflow-catalog.md`) |
| **Planning** | `WORKFLOW_DISCUSS_GUIDES` | `plan/references/discuss.md` | Prose | Domain `aw.discuss` probes |
| **Planning** | `WORKFLOW_REVISION_GUIDES` | `plan/references/revision.md` | Prose | Domain `aw.revision` guardrails |
| **Planning** | `AUTO_DOMAIN_RULES` | `auto/SKILL.md` §4 | Prose | Domain cruising gates & breakers |
| **Planning** | `RESEARCH_DOMAIN_GUIDES` | `plan/references/research.md` | Prose | Domain research evidence & falsification hints |
| **Meta** | `SKILL_CREATOR_STANDARDS` | `skill-creator/SKILL.md` | Prose | Extra skill authoring criteria |
| **Meta** | `SKILL_AUDIT_STANDARDS` | `skill-audit/SKILL.md` | Prose | Extra skill audit criteria |
@{if.begin}(module="knowledge-db")
> Note: `STANDARDS_DOCS_DOMAIN_GUIDES` is contributed by `knowledge-db` alongside `standards-docs`.@{if.end}()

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
