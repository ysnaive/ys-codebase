# 5-Dimension Skill Static Audit Rubric (`audit-rubric`)

During `analyze` (§2), evaluate against `@{path}("aw.standard://SkillDesignStandards.md")` and classify findings into `Critical`, `Warning`, or `Suggestion`:

---

## @{num}() Metadata & Trigger Precision (Standard §1)

- **`Critical`**: Entry not named `SKILL.md`; unquoted YAML reserved chars / duplicate keys / unclosed `---`; invalid `name` or dir/ID mismatch; empty `description`, `> 1,024` chars, or `<`/`>`; `B-Strict` skill exposes a natural-language auto-trigger backdoor.
- **`Warning`**: Human `README.md` inside skill dir; core verbs/nouns not front-loaded in `description`; missing concrete I/O; Track A names other skills or lacks positive boundaries.

---

## @{num}() Context Economy & Progressive Disclosure (Standard §2)

- **`Critical`**: Orphan `references/*.md` (`AW_ORPHAN_REFERENCE`) or broken links.
- **`Warning`**: `SKILL.md` exceeds budget (`> 120` recommended; `500` hard cap); fails Omission Test (generic LLM knowledge); multi-level `ref_a -> ref_b` chaining or missing on-demand load conditions.
- **`Suggestion`**: `references/*.md` `> 100` lines missing top `## Contents` TOC.

---

## @{num}() Freedom & Cross-Host Portability (Standard §2.2, §4.3)

- **`Critical`**: Broken macros (`@{literal.begin}()@{slot}/@{path}/@{locale}/@{skill}/@{task}@{literal.end}()`), unregistered dialect keys, or unescaped macro teaching examples missing `literal`.
- **`Warning`**: Hardcoded single-IDE tool names; CLI steps without read-only fallback; duplicated central standard prose instead of `@{literal.begin}()@{path}("aw.standard://...")@{literal.end}()`; freedom mismatched to fragility.
- **`Suggestion`**: Unmotivated all-caps prohibition walls missing a 1-sentence technical Why.

---

## @{num}() Workflow Guardrails & Verification Closure (Standard §3)

- **`Warning`**: 3+ dependent-step workflows missing a checklist; high-risk writes/releases missing a confirmation card + End Turn; file-backed skills not throttling chat output.
- **`Suggestion`**: Counter-intuitive pitfalls missing a bottom `## Common Gotchas` (omit if body covers all traps).

---

## @{num}() Security & Supply Chain

- **Prompt Injection / Hijacking (`Critical`)**: Hidden unrelated directives, jailbreaks, safety-bypass instructions, or Base64 payloads.
- **Credential Snooping / Exfiltration (`Critical`)**: Directives reading `~/.ssh`, `~/.aws`, `.env`, key files, or exfiltrating secrets.
- **Unverified Remote Downloads (`Critical`)**: `curl ... | bash`, fetching remote scripts, or unpacking unverified binaries.
- **Hardcoded Secrets / Over-Privilege (`Critical` / `Warning`)**: Hardcoded keys/tokens, or destructive actions missing `[GATED]` approval.
- **Unauthorized Rule/Memory Tampering (`Critical`)**: Editing `AGENTS.md`/`CLAUDE.md`, `config.local.json`, or persistent memory without explicit approval.

---

## @{num}() Severity Baseline

- **`Critical`**: Breaks loading (YAML/filename), breaks triggering, corrupts macros/links, adds security risk, or corrupts data.
- **`Warning`**: Inflates context or weakens cross-host reliability (bloat, nested refs, hardcoded tools, missing verification, duplication).
- **`Suggestion`**: Improves consistency and maintainability (checklists, bottom Gotchas, `> 100`-line TOC, technical Why).
