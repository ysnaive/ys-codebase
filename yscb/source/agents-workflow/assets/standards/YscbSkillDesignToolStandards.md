# YSCB 2.0 Two-Layer Skill Architecture, Macro Compiler & Verification Standards

@{ignore.begin}()
Maintainer Note: Protect all macro syntax teaching examples inside literal spans so they render verbatim while maintainer notes strip cleanly at compile time.
@{ignore.end}()

Defines `agents-workflow` 2.0 two-layer materialization boundaries, dual-track path references, 2-stage macro syntax (including `@{literal.begin}()@{lang}()@{literal.end}()` and `@{literal.begin}()@{num}()@{literal.end}()`), `locales/definition.json` dialect keys, and 3-step verification gates.

---

## @{num}() [!] Two-Layer Boundaries & Flat Layer-1 Path Rule

YSCB separates **Layer 1 Declarative Source (SSOT)** from **Layer 2 Materialized Host Projection (Read-Only)**:

1. **Layer 1 (Only Writable SSOT)**:
   - **Project Customizations (`config://agents-workflow/`)**:
     - Skills: `config://agents-workflow/skills/<skill-name>/SKILL.md` (+ single-level `references/<file>.md`)
     - Snippets: `config://agents-workflow/snippets/<snippet-name>.md`
     - Registry: `config://agents-workflow/contribute.json`
     - **Flat-Path Red Line**: **NEVER nest an `assets/` folder** under `config://agents-workflow/`.
   - **Module Built-In Assets (Module Dev Only)**: `assets/{skills,standards,templates,references}/` and `contributes/agents-workflow.json`. Bilingual templates live under `assets/templates/{en,zh-TW}/*.tmpl.md` (declared pointing to `en/` or `{lang}/`; compiler probes the BCP-47 fallback chain automatically, falling back to `en/`).
2. **Layer 2 (Read-Only Compiler Output — NEVER Edit Directly)**:
   - Projected by `@{task}("agents-workflow.release_cmd")` to active `targets` (`antigravity`, `claude`, `opencode`, `codex`): `.agents/skills/`, `.claude/skills/`, `.opencode/skills/`, root `AGENTS.md`/`CLAUDE.md` managed blocks, and `storage.local/agents-workflow/published/`. Manual edits are overwritten on the next release.

---

## @{num}() Dual-Track Paths & 2-Stage Macro Syntax

### @{num}() Dual-Track Path Reference Table

| Reference Scope | Mandatory Syntax | Why |
| :--- | :--- | :--- |
| **1. Same-skill sibling files**<br>*(e.g., `SKILL.md` -> `references/guide.md`)* | **Standard relative path**: `[Guide](./references/guide.md)` | The skill folder projects intact to `<skills_dir>/<skill>/`; zero compile overhead across all hosts. |
| **2. Cross-skill, central standards, templates, or project paths** | **Stage 2 macros**: `@{literal.begin}()@{path}("...")@{literal.end}()` or `@{literal.begin}()@{skill}("...")@{literal.end}()` | Hosts differ in `skills_dir` depth and trigger prefixes; Stage 2 resolves portable POSIX paths and host prefixes dynamically. |

### @{num}() Unified Macro Syntax & Two-Stage Directives

Syntax: `@{literal.begin}()@{fn}(args...)@{literal.end}()` (call) or `@{literal.begin}()@{fn.begin}(...) ... @{fn.end}()@{literal.end}()` (span); literal `str`, `int`, and `bool` args only:

- **Stage 1 (Static Assembly)**:
  - `@{literal.begin}()@{ignore.begin}() ... @{ignore.end}()@{literal.end}()`: Strips maintainer notes with zero token leakage.
  - `@{literal.begin}()@{slot}("TOKEN_NAME")@{literal.end}()`: Expands named-slot `inserts` (`below`, `above`, `replace`).
  - `@{literal.begin}()@{include}("module://.../fragment.md")@{literal.end}()`: Static fragment inlining with cycle detection.
- **Stage 2 (Conditional Compilation, Multi-Host & Semantic Resolution)**:
  - `@{literal.begin}()@{literal.begin}() ... @{literal.end}()@{literal.end}()`: Renders raw macro examples verbatim with nested depth tracking.
  - `@{literal.begin}()@{if.begin}(target="claude") ... @{if.elif}(...) ... @{if.else}() ... @{if.end}()@{literal.end}()`: Conditional compilation by `target`, `module`, `has_skill`, or `config="mod:key"` (`value` / `expect`).
  - `@{literal.begin}()@{path}("aw.standard://AgentsStandards.md")@{literal.end}()`: Resolves any VFS URI or verified `skill://<id>/...` to a portable POSIX relative path.
  - `@{literal.begin}()@{locale}("agent_tool.view_file")@{literal.end}()`: Expands host-specific tool dialect names (`antigravity`/`claude`/`opencode`/`codex`).
  - `@{literal.begin}()@{lang}("directive")@{literal.end}()`: Resolves effective BCP-47 locale chain (from `core.locale` when `aw.language="auto"`, e.g. `zh-TW -> zh -> en`). Modes: `"tag"` (default, e.g. `zh-TW`), `"directive"` (unambiguous English rule, e.g. `Traditional Chinese (繁體中文; do not mix Simplified Chinese)`), `"chain"` (`zh-TW, zh, en`).
  - `@{literal.begin}()@{num}()@{literal.end}()`: Post-pruning compile-time auto-numbering (per target, gap-free) evaluated after Stage 1 `slot`/`include` and Stage 2 `@{literal.begin}()@{if}@{literal.end}()`. On Markdown headings (`## @{literal.begin}()@{num}()@{literal.end}() Title`, `### @{literal.begin}()@{num}()@{literal.end}() Sub`), auto-senses `#` depth, emits `1.` / `1.1` (no extra trailing dot), and resets child counters on parent increment. Optional `group="<name>"` and `style` (`arabic`, `alpha`, `ALPHA`, `roman`, `ROMAN`, `greek`, `GREEK`, `circled`). No `\label`/`\ref`—use Markdown links.
  - `@{literal.begin}()@{skill}("discuss")@{literal.end}()`: Resolves host trigger syntax and affixes (`/discuss`, `@discuss`, `$discuss`; `raw=true` emits bare affixed name).
  - `@{literal.begin}()@{task}("agents-workflow.plan_check", detail="usage")@{literal.end}()`: Reads `tasks.index.json` and `AwConfig.cli_prefix` (default `"auto"`). Plain-text `detail="cmd|usage|brief|full"` (no auto-backticks) with compile-time dead-link checks (invalid task, `sdk_only`, or unguarded uninstalled module fails compile; keep `SKILL.md` to `cmd`/`usage`/`brief`, reserve `full` for `references/`).
  - `@{literal.begin}()@{aw.workflows_catalog}()@{literal.end}()`: Generates a dynamic Markdown catalog of registered `workflows` (with `wires`) and standalone `steps`.

### @{num}() Registered `locales/definition.json` Dialect Keys & Anti-Patterns

Every `@{literal.begin}()@{locale}("...")@{literal.end}()` key MUST exist in `locales/definition.json`:

@{literal.begin}()
```markdown
# Registered Standard Dialect Keys (agents-workflow/locales/definition.json)
- @{locale}("agent_tool.view_file")         # Native tool to read/view files
- @{locale}("agent_tool.file_read_range")   # Native tool & params for line-range reads
- @{locale}("agent_tool.file_edit")         # Native tool to edit/write files
- @{locale}("agent_tool.grep_search")       # Native tool for text search
- @{locale}("agent_tool.run_command")       # Native tool to run terminal commands
- @{locale}("agent_tool.shell_bg_daemon")   # Native tool & params for background daemon launch
- @{locale}("agent_syntax.skill_trigger", name="discuss")  # Host skill trigger (prefer @{skill}("discuss"))

# Anti-Patterns (compile failures or broken links):
- Hardcoded cross-skill path: [plan](../plan/SKILL.md)
- Unescaped macro example without @{literal.begin}() ... @{literal.end}(): raw @{path}("foo://fake") fails compile
- Unregistered dialect key: @{locale}("agent_tool.unknown_tool")
- Legacy 1.x double-underscore placeholders or HTML directive comments: 2.0 requires unified @{fn}(...) macros
```
@{literal.end}()

---

## @{num}() `contribute.json` & 3-Step Verification Gate

1. **Frontmatter SSOT, Hard Trigger Lock & Table-Slot Discipline**:
   - Declare `source`, `kind` (`command`/`protocol`/`workflow`/`standard`/`manual`/`how`/`specialist`/`meta`), and `trigger` (`explicit`/`passive`/`hybrid`) in `contribute.json`; `SKILL.md` frontmatter `description` is the sole SSOT (do not duplicate in JSON).
   - **1:1 `trigger` Taxonomy & Host Hard Lock**: Map `trigger` strictly 1:1 to `SkillDesignStandards.md` tracks — `"passive"` = Track A ambient or dual-entry workflows (`≤ 300` chars, target `≤ 250`), `"hybrid"` = Track B-Assist explicit-request helpers ONLY (`≤ 180` chars; no host hard lock), `"explicit"` = Track B-Strict hard-locked commands (`≤ 100` chars). When every active target sharing a `skills_dir` sets `supports_disable_model_invocation: true` (e.g., `antigravity`, `claude`), the compiler automatically injects `disable-model-invocation: true` into materialized `SKILL.md` frontmatter (omitted conservatively on shared dirs containing targets with `false` such as `codex`).
   - **Strict Post-Stage-2 YAML & Description Gate**: Wrap `description` in quotes whenever starting with reserved YAML chars OR containing inner `: ` / trailing `:` (use single quotes `'...'` when containing double-quoted macros like `@{literal.begin}()@{skill}("...")@{literal.end}()`). Expanded `description` MUST NOT contain `<` or `>` and MUST stay `≤ 1,024` chars.
   - `inserts` targeting Markdown table slots (`AGENTS_SKILL_ROUTING`) **MUST be single-line two-column GFM rows** (``| **Trigger** | `@{literal.begin}()@{skill}("...")@{literal.end}()` |``) with zero blank lines or headings, reserved for native-tool overrides or fail-on-deviation guards.
2. **3-Step Static Verification Gate (0 Errors / 0 Warnings)**:
   Run in order after any Layer 1 edit:
   - **Step 1 (Dry Compile)**: `@{task}("agents-workflow.compile_cmd")` — verifies macros, schemas, locale keys, YAML frontmatter, `skill://` paths, `@{literal.begin}()@{task}@{literal.end}()` links, and orphan `references/*.md`. Fix all Errors/Warnings in Layer 1 before proceeding.
   - **Step 2 (Module Strict Check — module edits)**: `@{if.begin}(module="dev")@{task}("dev.check") <module> --strict@{if.else}()python yscb.py dev check <module> --strict@{if.end}()` — verifies acyclic `steps`/`workflows`/`wires` DAGs, enums, hooks, and zero-warning compile.
   - **Step 3 (Release)**: Run `@{task}("agents-workflow.release_cmd")` to project verified assets to active targets and `published/`.
