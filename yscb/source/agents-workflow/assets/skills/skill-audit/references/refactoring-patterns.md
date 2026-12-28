# Skill Refactoring Patterns & Macro Optimization (`refactoring-patterns`)

## Contents

- [1. Rewrite Dual-Track description (A1, B-Strict, B-Assist)](#1-rewrite-dual-track-description-a1-b-strict-b-assist)
- [2. Fix YAML Reserved Chars and Protect Macros](#2-fix-yaml-reserved-chars-and-protect-macros)
- [3. Strip Common Knowledge and Cross-Skill Duplication](#3-strip-common-knowledge-and-cross-skill-duplication)
- [4. Single-Level Progressive Disclosure with Load Conditions](#4-single-level-progressive-disclosure-with-load-conditions)
- [5. Replace Hardcoded Host Tools via locale and Fallback](#5-replace-hardcoded-host-tools-via-locale-and-fallback)
- [6. Calibrate Freedom and Explain the Why](#6-calibrate-freedom-and-explain-the-why)
- [7. Add Checklists and Plan-Verify-Execute Gates](#7-add-checklists-and-plan-verify-execute-gates)
- [8. Keep Common Gotchas at the Bottom of SKILL.md](#8-keep-common-gotchas-at-the-bottom-of-skillmd)
- [9. Slot Decoupling and Conditional Compilation](#9-slot-decoupling-and-conditional-compilation)

Apply these lossless patterns during downstream refactoring (`aw.revision` or `aw.batch`) after `skill-audit` sign-off (macro examples below use `literal` spans):

---

## @{num}() Rewrite Dual-Track description (A1, B-Strict, B-Assist)

**Before (missing I/O, opaque spec ref, fuzzy boundary)**:
```yaml
description: Documentation and plan handbook. Follow project rules to handle docs and resume progress.
```

**After**:
```yaml
# Track A (A1 positive boundary; never names other skills)
description: Author, organize, and audit system knowledge-base docs (docs/ overviews, topic manuals, DESIGN_NOTES). Trigger when: updating docs/ knowledge-base files or running doc-alignment checks.

# Track B-Strict (explicit-only lock)
description: Run read-only 5-dimension static audits on existing skills. Trigger ONLY on explicit invocation; NEVER auto-trigger.

# Track B-Assist (explicit command or unambiguous request)
description: Dispatch blind subagents for assumption-free exploration, cold-eye review, and adversarial verification. Trigger ONLY on explicit invocation or an explicit blind-subagent request.
```

---

## @{num}() Fix YAML Reserved Chars and Protect Macros

**Before (unquoted `[` breaks YAML)**:
```yaml
name: example-skill
description: [!] Gated authorization skill, never auto-trigger!
```

**After (valid quoted YAML; illustrative macros in body wrapped in `literal`)**:
```yaml
name: example-skill
description: "Gated authorization skill (Example). Trigger ONLY on explicit invocation; NEVER auto-trigger."
```

---

## @{num}() Strip Common Knowledge and Cross-Skill Duplication

- Drop generic language/tool tutorials; keep only project conventions and hard invariants.
- Replace copied standards prose with single-point links: `@{literal.begin}()@{path}("aw.standard://AgentsStandards.md")@{literal.end}()` or `@{literal.begin}()@{skill}("plan")@{literal.end}()`.

---

## @{num}() Single-Level Progressive Disclosure with Load Conditions

Move `> 15`-line tables, templates, or matrices to `./references/<topic>.md` (`## Contents` TOC if `> 100` lines) with an explicit load condition:

**Before**: `This skill includes references/guide.md for reference.`
**After**: `Before authoring or auditing knowledge-base docs, read [author_guide_and_checklist.md](./references/author_guide_and_checklist.md).`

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

Retain 2–3 high-signal gotchas at the bottom of `SKILL.md` (1–2 sentences: ban + why + right action); never offload to external files.

---

## @{num}() Slot Decoupling and Conditional Compilation

1. **Slot Decoupling**: Extract domain rules into `@{literal.begin}()@{slot}("DOMAIN_TOKEN")@{literal.end}()` injected by domain modules via `inserts`.
2. **Conditional Compilation**: Wrap optional module, host, or config branches so inactive paths compile out cleanly:

```markdown
@{literal.begin}()@{if.begin}(has_skill="standards-docs")
- Follow @{skill}("standards-docs") before editing system knowledge-base docs.
@{if.end}()@{literal.end}()
```
