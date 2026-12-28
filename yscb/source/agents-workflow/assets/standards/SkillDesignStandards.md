# AI Agent Skill Structure, Dual-Track Trigger & Progressive Disclosure Standards

Universal standards for AI Agent skills: YAML frontmatter dual-track 3-tier `description` contracts, 4-element topology, progressive disclosure, conditional guardrails, 3-layer defense-in-depth, and cross-host portability.

---

## @{num}() [!] YAML Frontmatter & Dual-Track 3-Tier `description` Contract

`SKILL.md` YAML frontmatter preloads into every turn's system prompt as the **primary routing signal**:

1. **Filename & Metadata Hygiene**:
   - **Exact Filename**: Entry MUST be `SKILL.md` (NEVER `skill.md` or `SKILL.MD`); **NEVER place a human `README.md` inside a skill directory** (avoids retrieval collision).
   - **`name` Format**: 1–64 chars, lowercase ASCII (`a-z`), digits (`0-9`), and single hyphens (`-`) only; no leading/trailing or consecutive (`--`) hyphens; MUST match parent directory name.
   - **YAML Safety**: `description` MUST be `< 1,024` chars and **NEVER contain `<` or `>`** (breaks XML/HTML prompt envelopes). Quote values starting with YAML reserved chars (`[`, `{`, `*`, `!`, `>`, `|`, `&`, `%`, `@`). Allow ONLY `name`, `description`, and host-recognized optional fields.
2. **Front-Loaded Keywords, Self-Contained I/O & Dual-Track 3-Tier Contract**:
   - Front-load core verbs and domain nouns (guards against truncation) and state concrete inputs, actions, and deliverables—NEVER cite opaque internal specs.

| Track & Tier | When to Use | Mandatory `description` Formula & Anti-Hijack Rules |
| :--- | :--- | :--- |
| **Track A: Passive / Ambient**<br>*(A1 Positive Boundary)* | Natural-language intent, path patterns, or pre-tool interception (workflow SOPs, doc standards, CLI guards, search) | `{Core purpose, scope, deliverable}. Trigger when: {concrete verbs, paths, pre-action timing}.`<br>1. **Pink Elephant Rule**: Omit `Exclude:` by default; separate domains positively via specific verbs/paths.<br>2. **Unnamed Negative Boundary**: Only on same-domain collision, append `Do not use for: {action/artifact}.`—**NEVER name other skills**; defer handoffs to body. |
| **Track B-Strict: Heavy Explicit Command**<br>*(Strict Command-Locked)* | High token cost, batch edits, refactors, or release side effects—MUST NEVER auto-trigger | `{1-sentence purpose and deliverable}. Trigger ONLY on explicit slash/skill command invocation; NEVER auto-trigger.`<br>*(No "or when asked to..." backdoors.)* |
| **Track B-Assist: Session / Helper Command**<br>*(Assisted Command)* | Session control, resume, init, coaching, or config audit—explicit command OR unambiguous request | `{1-sentence purpose and deliverable}. Trigger ONLY on explicit invocation or when explicitly asked to {specific delegation verb phrase}.`<br>*(Concrete complete phrase, never a vague single word.)* |

---

## @{num}() 4-Element Topology & Progressive Disclosure

1. **4-Element Skill Topology**:
   - **`SKILL.md` (Required — Hub & Decision Tree)**: Hard cap **500 lines (recommended ≤ 120) and ≤ 5,000 tokens**. Pass the **Omission Test**: strip generic LLM knowledge; retain only project decision points, skeletons, and guardrails.
   - **`references/` (Optional — Single-Level On-Demand Docs)**: Long matrices, templates, or manuals. **Enforce 1-level direct links (`SKILL.md -> ./references/<topic>.md`)**—NEVER chain `ref_a.md -> ref_b.md`. Every `references/*.md` MUST be linked from `SKILL.md` (zero orphans) with an **explicit load condition**. Files `> 100` lines MUST include a top `## Contents` TOC.
   - **`scripts/` (Optional — Deterministic Offloading)**: Offload exact counting, regex/schema validation, or fixed transforms to **non-interactive CLI commands or `scripts/`** emitting concise output.
   - **`assets/` (Optional — Static Templates/Resources)**: Copy/fill skeletons and config templates, separate from `references/`.
2. **Degrees of Freedom & Explain the Why**:
   - Match freedom to fragility: **high freedom** (heuristics) for open exploration, **medium** (templates) for structured output, **low** (exact commands) for risky/order-sensitive steps.
   - Attach a 1-sentence technical **Why** to critical bans instead of unmotivated `MUST`/`NEVER` walls.

---

## @{num}() Conditional Guardrails, Dual-Mode Output & Bottom Gotchas

1. **Conditional Checklists & Confirmation Gate**:
   - Add a `- [ ]` checklist ONLY for **3+ dependent steps**; skip for single-step lookups or pure rule guards.
   - Show a confirmation card and End Turn ONLY before **high-risk writes, architectural branches, persistent asset overwrites, or irreversible actions**—do not stall read-only diagnostics or pre-authorized cruising.
2. **Dual-Mode Output Throttling**:
   - **File-Backed (`Artifact-in-File`)**: When deliverables live on disk (SSOT), **cap chat replies to a 5–10 line status card** (paths, summary, next step)—NEVER dump file contents.
   - **Chat-Native (`Artifact-in-Chat`)**: When the reply is the deliverable (coaching, lightweight audit), respond concisely and clearly without a mechanical line cap.
3. **Bottom `## Common Gotchas` (`## Gotchas`)**:
   - Place 2–5 counter-intuitive traps at the bottom of `SKILL.md` for recency attention (**NEVER offload to external files**); omit if the body already covers all traps.

---

## @{num}() 3-Layer Defense-in-Depth, Orthogonality & Portability

1. **3-Layer Defense-in-Depth**:
   - **Layer 1 (Prompt)**: Guard against prompt injection, forbid hardcoded secrets or reading sensitive paths (`~/.ssh`, `.env`), and require same-turn approval for `[GATED]` actions.
   - **Layer 2 (Host Permissions)**: Tighten host tool allowlists for read-only skills where supported.
   - **Layer 3 (CLI Gates)**: Pair high-risk mutations with deterministic CLI verification gates.
2. **Cross-Skill Orthogonality & Eval**: Audit neighboring `description`s for overlap and validate with Should-Trigger and Near-Miss Should-Not-Trigger samples (ensuring Track A stays in-domain and B-Strict never misfires). Centralize shared rules in one standard.
3. **Cross-Host Portability**: NEVER hardcode local absolute paths or single-host tools/prefixes; resolve via `@{literal.begin}()@{locale}(...)@{literal.end}()`, `@{literal.begin}()@{path}(...)@{literal.end}()`, and `@{literal.begin}()@{skill}(...)@{literal.end}()`.
