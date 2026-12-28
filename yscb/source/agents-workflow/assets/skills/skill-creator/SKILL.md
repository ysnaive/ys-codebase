---
name: skill-creator
description: Author Layer-1 skills, slot snippets, or workflow nodes (steps/workflows/wires), then compile and release. Trigger ONLY on explicit @{skill}("skill-creator") or an explicit request to create a skill or workflow extension.
---

# Skill Authoring & Workflow Extension Guide (`skill-creator`)

Guides authoring new skills, slot snippets, or module workflow nodes (`steps`/`workflows`/`wires`) in `config://agents-workflow/` or `contributes/agents-workflow.json` per `@{path}("aw.standard://SkillDesignStandards.md")` and `@{path}("aw.standard://YscbSkillDesignToolStandards.md")`.

> **Boundaries**: Auditing existing skills -> @{skill}("skill-audit") | Base config setup -> @{skill}("how-to-config-yscb") | Routine planning -> @{skill}("plan").

---

## @{num}() 4-Step Authoring Checklist

```markdown
skill-creator checklist:
- [ ] 1. Triage into Track 1 (Pure Slot Snippet) / Track 2 (Native-Tool Interception Skill) / Track 3 (6-Family Skill or module workflow nodes)
- [ ] 2. Run CLI discovery probes, read extension-guide.md, output the Blueprint Confirmation Card, and End Turn
- [ ] 3. Author Layer-1 flat-path or module assets (kind/trigger, dual-track description, 2.0 macros)
- [ ] 4. Apply minimal contribute.json updates, pass compile/strict checks, release, and output completion card
```

### Step 1: 3-Track Triage

| Track | When to Pick | Layer-1 Output (`config://agents-workflow/`) | Registration |
| :--- | :--- | :--- | :--- |
| **Track 1: Pure Slot Snippet** | Brief rules (`≤ 15` lines) extending an existing stage/skill | `snippets/<name>.md` (0 routing-table bloat) | `inserts` into target slot |
| **Track 2: Native-Tool Interception** | **Strictly rare** pre-action guards overriding native tools or failing on deviation | `skills/<name>/SKILL.md` + `snippets/<name>_routing.md` | `skills` (`kind`/`trigger`) + `AGENTS_SKILL_ROUTING` table row |
| **Track 3: 6-Family Skill** | `command`/`protocol`, `workflow` (`workflow-*`), `standard` (`standards-*`), `manual` (`manual-*`), `how` (`how-to-*`), `specialist`/`meta`; optional module `steps`/`workflows`/`wires` | `skills/<name>/SKILL.md` (+ 1-level `references/`) | `skills` (`kind`, `trigger`: `explicit`/`passive`/`hybrid`); **NOT** in `AGENTS_SKILL_ROUTING` |

> [!TIP]
> Prefer **Track 1** when a few reminders suffice. Route routine `standard`/`manual` skills via **Track 3** (`description` + step `Guide:`); NEVER bloat `AGENTS_SKILL_ROUTING`.

### Step 2: Probe & Blueprint Gate (Mandatory End Turn)

1. Run `[SAFE]` probes (`@{locale}("agent_tool.run_command")`): `@{task}("agents-workflow.list_cmd") slots`, `@{task}("agents-workflow.list_cmd") macros`, `@{task}("agents-workflow.target_list")`, `@{task}("agents-workflow.workflow_list")`.
2. Read [extension-guide.md](./references/extension-guide.md) for the 15 base slots, `kind`/`trigger` contract, and JSON templates (macro syntax lives in `@{path}("aw.standard://YscbSkillDesignToolStandards.md")` §2).
3. Present this card and **End Turn** (write/release ONLY after approval):

```markdown
### Project Extension Blueprint Confirmation Card
- **Track, Family & Layer**: [Track 1/2/3; `kind` / `trigger`; project config:// or module contributes/]
- **Planned Files**: [Layer-1 flat paths]
- **Target Slots / Workflows**: [Slot names & format (prose vs. table row) / None]
- **Config Diff**: Minimal update to `contribute.json` (`[skills / inserts / steps / workflows / wires]`)
- **Confirmation Needed**: Approve generating these assets and syncing via `@{task}("agents-workflow.release_cmd")` after checks pass?
```

### Step 3: Author Layer-1 Assets

- **Evidence-Backed & Focused**: Author ONLY from verified project contracts, deterministic CLI interfaces, or real traps (NEVER fabricate generic LLM advice; focus on 2–3 tight responsibilities; offload mechanical checks to tools/CLI gates).
- **Flat Path**: Place project assets in `config://agents-workflow/{skills,snippets}/` (**NEVER** nest `assets/`); put 1-level manuals in `./references/<topic>.md` with conditional read triggers (`## Contents` TOC if `> 100` lines).
- **Frontmatter, Trigger Lock & Budget**: Follow `agentskills.io` core fields and Dual-Track `description` budgets (`Track A <= 300`, `B-Assist <= 180` with `trigger: "hybrid"`, `B-Strict <= 100` with `trigger: "explicit"` for automatic host `disable-model-invocation: true` projection). Keep `SKILL.md` concise (`≤ 120` lines recommended, `500` hard cap), pass Tier-1 Counterfactual Ablation, and keep bottom `## Common Gotchas` when warranted.
- **Portable Macros**: Use `./references/<file>.md` for siblings; use `@{literal.begin}()@{path}(...)@{literal.end}()`, `@{literal.begin}()@{locale}(...)@{literal.end}()`, and `@{literal.begin}()@{skill}(...)@{literal.end}()` cross-space; wrap ALL illustrative macros in `@{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}()`.

### Step 4: Register, Verify & Release

1. Update `contribute.json` (or module `contributes/agents-workflow.json`) minimally per [extension-guide.md](./references/extension-guide.md) §3.
2. Run `@{task}("agents-workflow.compile_cmd")`@{if.begin}(module="dev") (plus `@{task}("dev.check") <mod> --strict` for modules)@{if.end}() until **0 Error / 0 Warning (0 orphan refs)**.
3. Run `@{task}("agents-workflow.release_cmd")` and output a compact completion card.

@{slot}("SKILL_CREATOR_STANDARDS")

## Common Gotchas

- **NEVER edit Layer-2 materialized directories directly**: Always edit Layer-1 and compile/release.
- **NEVER inject prose or blank lines into `AGENTS_SKILL_ROUTING`**: Must be strict single-line two-column `| ... |` GFM rows for rare native-tool overrides only.
- **NEVER leave raw unescaped macro examples outside `@{literal.begin}()@{literal.begin}()...@{literal.end}()@{literal.end}()`**: Unescaped examples evaluate as live macros and break compilation.
