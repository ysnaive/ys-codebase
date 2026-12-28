# Skill Refactoring Patterns & Macro Optimization (`refactoring-patterns`)

## Contents

- [1. Rewrite Dual-Track description (A1, B-Strict, B-Assist)](#1-rewrite-dual-track-description-a1-b-strict-b-assist)
- [2. Fix YAML Reserved Chars, Core Schema & Protect Macros](#2-fix-yaml-reserved-chars-core-schema--protect-macros)
- [3. Deterministic-First, Non-Obvious & Ablation Pruning](#3-deterministic-first-non-obvious--ablation-pruning)
- [4. Anti-Over-Exploration & Single-Level Progressive Disclosure](#4-anti-over-exploration--single-level-progressive-disclosure)
- [5. Replace Hardcoded Host Tools via locale and Fallback](#5-replace-hardcoded-host-tools-via-locale-and-fallback)
- [6. Calibrate Freedom and Explain the Why](#6-calibrate-freedom-and-explain-the-why)
- [7. Add Checklists and Plan-Verify-Execute Gates](#7-add-checklists-and-plan-verify-execute-gates)
- [8. Keep Common Gotchas at the Bottom of SKILL.md](#8-keep-common-gotchas-at-the-bottom-of-skillmd)
- [9. Slot Decoupling and Conditional Compilation](#9-slot-decoupling-and-conditional-compilation)

Apply these lossless patterns during downstream refactoring (`aw.revision` or `aw.batch`) after `skill-audit` sign-off (macro examples below use `literal` spans):

---

## @{num}() Rewrite Dual-Track description (A1, B-Strict, B-Assist)

**Before (missing I/O, bloated `B-Strict` keywords inviting misfires)**:
```yaml
description: Comprehensive documentation and release handbook covering dependency DAGs, packaging, archive layout, and version promotion rules.
```

**After**:
```yaml
# Track A (A1 positive boundary; <= 300 chars, target <= 250; trigger: "passive"; never names other skills)
description: "Author, organize, and audit system knowledge-base docs (docs/ overviews, topic manuals, DESIGN_NOTES). Trigger when: updating docs/ knowledge-base files or running doc-alignment checks."

# Track B-Strict (<= 100 chars menu label + explicit lock; pair with trigger: "explicit")
description: "Explicit /release-modules ONLY (NEVER auto-trigger): changeset & official module release."

# Track B-Assist (<= 180 chars; pair with trigger: "hybrid" so hosts do NOT hard-lock)
description: "Dispatch blind subagents for assumption-free exploration or cold-eye review. Trigger ONLY on explicit invocation or an explicit blind-subagent request."
```

---

## @{num}() Fix YAML Reserved Chars, Core Schema & Protect Macros

Use only `agentskills.io` core fields (`name`, `description`, `license`, `compatibility`, `metadata`, `allowed-tools`) in cross-host source; let target compilation inject `disable-model-invocation: true` for supporting hosts. Quote values starting with reserved YAML chars (`[`, `{`, `*`, `!`, `@`) OR containing inner `: ` / trailing `:` (use single quotes `'...'` around double-quoted macros):

```yaml
name: example-skill
description: "Explicit /example-skill ONLY (NEVER auto-trigger): gated maintenance utility."
compatibility: Requires python3 >= 3.11
```

---

## @{num}() Deterministic-First, Non-Obvious & Ablation Pruning

- **Offload to Tools**: Replace 20-line prose style/schema rules already checked by linters or CLI gates with a 1-line trigger (`Run dev check <mod> --strict before building`).
- **Delete Directory Snapshots & Generic Tutorials**: Strip repo trees and standard language/git basics; keep only non-obvious invariants backed by real contracts or failure modes.
- **Deduplicate Central Standards**: Replace copied rules with `@{literal.begin}()@{path}("aw.standard://AgentsStandards.md")@{literal.end}()` or `@{literal.begin}()@{skill}("plan")@{literal.end}()`.

---

## @{num}() Anti-Over-Exploration & Single-Level Progressive Disclosure

Replace unconditional bulk pre-reads with conditional triggers and narrow-read funnels; move `> 15`-line tables/templates to `./references/<topic>.md` (`## Contents` TOC if `> 100` lines):

**Before**: `Before starting, read all files in references/ and scan the entire repository.`
**After**: `Read [author_guide_and_checklist.md](./references/author_guide_and_checklist.md) ONLY when authoring or auditing docs/. For broad scans, use index/outline first (isolate in a read-only subagent if enabled; otherwise narrow-read sequentially and persist summaries).`

---

## @{num}() Replace Hardcoded Host Tools via locale and Fallback

**Before**: `Use view_file to inspect files and the Bash tool to query CLI status.`
**After**:
```markdown
- **Default**: Run `@{literal.begin}()@{task}("agents-workflow.plan_status")@{literal.end}()` via `@{literal.begin}()@{locale}("agent_tool.run_command")@{literal.end}()`.
- **Fallback**: In read-only sandboxes, inspect outlines via `@{literal.begin}()@{locale}("agent_tool.view_file")@{literal.end}()`.
```

---

## @{num}() Calibrate Freedom and Explain the Why

Replace unmotivated all-caps walls with a crisp rule + 1-sentence technical Why:
```markdown
1. **Single-Line Commands**: NEVER embed unescaped `\n` in terminal commands—it triggers secondary PTY prompts and hangs.
2. **Confirm Before Writing**: Present the proposal card and End Turn first so unapproved edits never overwrite workspace configs.
```

---

## @{num}() Add Checklists and Plan-Verify-Execute Gates

Add a `- [ ]` checklist for 3+ dependent steps and pair writes/releases with confirmation + static compile gates:
```markdown
- [ ] 1. Read-only discovery and diagnosis
- [ ] 2. Present proposal card and End Turn awaiting approval
- [ ] 3. Apply edits and verify via `@{literal.begin}()@{task}("agents-workflow.compile_cmd")@{literal.end}()` -> `@{literal.begin}()@{task}("agents-workflow.release_cmd")@{literal.end}()`
```

---

## @{num}() Keep Common Gotchas at the Bottom of SKILL.md

Retain 2–5 high-signal gotchas at the bottom of `SKILL.md` for recency salience against Constraint Drift (ban + why + right action); never offload to external files.

---

## @{num}() Slot Decoupling and Conditional Compilation

1. **Slot Decoupling**: Extract domain rules into `@{literal.begin}()@{slot}("DOMAIN_TOKEN")@{literal.end}()` injected by domain modules via `inserts`.
2. **Conditional Compilation**: Wrap optional module, host, or config branches (including subagent-dependent rules) so inactive paths compile out cleanly:

```markdown
@{literal.begin}()@{if.begin}(has_skill="standards-docs")
- Follow @{skill}("standards-docs") before editing system knowledge-base docs.
@{if.end}()@{literal.end}()
```
