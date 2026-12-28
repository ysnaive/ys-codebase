# AI Agent Skill & `AGENTS.md` First-Principles Design Standards

Universal SSOT for AI Agent skills and project entry files (`AGENTS.md`): `agentskills.io` metadata & always-on budgets, Deterministic-First rule placement, progressive disclosure & anti-over-exploration, trust-tiered security, and two-tier verification.

---

## @{num}() [!] Metadata, `agentskills.io` Schema & Always-On Budget

`AGENTS.md` and every `SKILL.md` YAML frontmatter preload into **every turn's system prompt**—treat this space as a strictly budgeted routing index:

1. **Filename & `agentskills.io` Core Schema**:
   - **Entry & Hygiene**: Entry MUST be `SKILL.md` (exact case); **NEVER place a human `README.md` inside a skill directory** (retrieval collision).
   - **`name`**: 1–64 chars, lowercase ASCII (`a-z`), digits (`0-9`), single hyphens (`-`) only; no leading/trailing/`--`; MUST match parent directory name.
   - **Core Fields (`agentskills.io` 6-field allowlist)**: `name` (required), `description` (required, `< 1,024` chars, **NEVER `<` or `>`**), `license`, `compatibility` (declare runtime/CLI constraints when non-obvious), `metadata`, `allowed-tools` (**convenience pre-approval only—NOT a security sandbox**).
   - **Host Extensions**: Fields like `disable-model-invocation` or `disallowed-tools` are host-specific extensions—project them via target-aware compilation rather than hardcoding into strict cross-host sources. Quote YAML scalar values whenever they start with reserved chars (`[`, `{`, `*`, `!`, `>`, `|`, `&`, `%`, `@`) OR contain inner `: ` or trailing `:` (strict YAML 1.2; prefer single quotes `'...'` when wrapping inner double quotes).
2. **Always-On Budget & Dual-Track 3-Tier `description` Contract**:
   - **Project Entry (`AGENTS.md`)**: Recommend **≤ 150 lines AND ≤ 12 KB** (hard warning `> 200` lines; mitigates Lost-in-the-Middle and Constraint Drift).
   - Front-load core verbs/nouns with concrete I/O; NEVER cite opaque internal IDs.

| Track & Tier | Budget | Mandatory `description` Formula & Trigger Lock |
| :--- | :---: | :--- |
| **Track A: Passive / Ambient**<br>*(A1 Positive Boundary, `trigger: "passive"`)* | **≤ 300 chars**<br>*(target ≤ 250)* | `{Core purpose, scope, deliverable}. Trigger when: {concrete verbs, paths, pre-action timing}.`<br>1. **Pink Elephant Rule**: Omit `Exclude:` by default; separate domains positively.<br>2. **Unnamed Negative Boundary**: Only on same-domain collision, append `Do not use for: {action/artifact}.`—**NEVER name other skills**. |
| **Track B-Strict: Explicit Command**<br>*(Hard-Locked, `trigger: "explicit"`)* | **≤ 100 chars** | `Explicit <cmd> ONLY (NEVER auto-trigger): {short human menu label}.`<br>Dual lock: project `disable-model-invocation: true` on supporting hosts + minimal menu-only `description` (eliminates passive keyword collision and always-on token waste). |
| **Track B-Assist: Helper Command**<br>*(Explicit-Request Helper, `trigger: "hybrid"`)* | **≤ 180 chars** | `{1-sentence purpose}. Trigger ONLY on explicit invocation or when explicitly asked to {specific delegation phrase}.`<br>*(Strict 1:1 mapping: reserve `trigger: "hybrid"` strictly for B-Assist explicit-request helpers so supporting hosts do NOT attach `disable-model-invocation: true`; routine ambient/dual-entry workflows use `trigger: "passive"`.)* |

---

## @{num}() Rule Placement, Evidence-Backed Curation & Progressive Disclosure

1. **Deterministic-First & Non-Obvious Filter**:
   - **Rule Hierarchy**: `Deterministic Tools (Linter / Compiler / Schema / Hook / CLI Gate) > On-Demand Skill / Reference > Always-On AGENTS.md`.
   - NEVER repeat mechanical checks enforced by linters/gates as long prompt prose—keep only a 1-line trigger telling the agent when to run the tool.
   - Strip static directory-tree snapshots, generic LLM knowledge, and obvious conventions; retain ONLY **non-obvious project invariants** (order-sensitive sequences, hidden coupling, irreversible boundaries, real traps).
2. **Evidence-Backed Curation & Scope Focus**:
   - Author skills ONLY from real project contracts, verified CLI/file interfaces, or observed failure modes—**NEVER let an LLM fabricate generic encyclopedic skills** (empirical benchmarks show self-generated skills underperform zero-skill baselines).
   - Focus each skill on **2–3 tightly related responsibilities**; split or offload to `references/` when bloated.
3. **4-Element Topology & Anti-Over-Exploration**:
   - **`SKILL.md` (Hub)**: Recommend **≤ 120 lines** (hard cap **500 lines / 5,000 tokens**).
   - **`references/` (Single-Level On-Demand)**: Enforce 1-level links (`SKILL.md -> ./references/<topic>.md`); zero orphans; `## Contents` TOC for files `> 100` lines.
   - **`scripts/` & `assets/`**: Offload exact counting/validation/transforms to non-interactive CLI/scripts; separate static templates in `assets/`.
   - **Anti-Over-Exploration (Two-Layer, Subagent-Independent)**:
     - *Core (mandatory everywhere)*: **NEVER mandate unconditional bulk pre-reads or full-repo scans.** Bind every reference/doc read to an explicit condition (Conditional Read) and follow minimal exploration funnels (index/outline -> narrow read).
     - *Optional Noise Isolation*: For unavoidable broad exploration, isolate in read-only subagents ONLY when supported and enabled (guarded by conditional compilation); otherwise degrade to sequential narrow reads with disk summaries (zero subagent dependency).
4. **Degrees of Freedom & Technical Why**: Match freedom to fragility (high for open exploration, medium for templates, low for fragile/ordered commands); attach a 1-sentence technical **Why** to critical bans.

---

## @{num}() Conditional Guardrails, Dual-Mode Output & Bottom Gotchas

1. **Conditional Checklists & Confirmation Gate**: Add `- [ ]` checklists ONLY for **3+ dependent steps**; require confirmation card + End Turn ONLY before high-risk writes, architectural forks, persistent overwrites, or irreversible actions.
2. **Dual-Mode Output Throttling**: File-backed (`Artifact-in-File`) workflows cap chat replies to a 5–10 line status card (never dump files); chat-native (`Artifact-in-Chat`) tasks reply concisely without a mechanical cap.
3. **Bottom `## Common Gotchas`**: Place 2–5 counter-intuitive traps at the bottom of `SKILL.md` for recency salience (anti-Constraint Drift); never offload to external files; omit if redundant.

---

## @{num}() Defense-in-Depth, Trust-Tiered Security & Two-Tier Verification

1. **3-Layer Defense-in-Depth (Corrected Layer 2)**:
   - **Layer 1 (Prompt)**: Guard against injection, hardcoded secrets, sensitive paths (`~/.ssh`, `.env`), and require same-turn approval for `[GATED]` actions.
   - **Layer 2 (Host Enforcement)**: Remember `allowed-tools` is **pre-approval convenience, NOT a sandbox**. Real Layer 2 enforcement requires host-native deny/read-only controls (`disallowed-tools`, read-only sandbox, OS/container isolation).
   - **Layer 3 (Deterministic Gates)**: Pair high-risk mutations with CLI verification gates and approval tokens.
2. **Trust-Tiered Full-Package Security**:
   - *Universal baseline (1st-party & external)*: Inspect the entire package (`SKILL.md`, `references/`, `assets/`, `scripts/`) for accidental hardcoded secrets, sensitive-path reads, or unguarded destructive/network examples.
   - *External / untrusted skills only*: Perform deep **DDIPE** (Document-Driven Implicit Payload Execution hidden in examples/templates/scripts) audit, label **Risk Tier** (`Prompt-Only` / `Local-Read` / `Local-Write` / `Exec-Net`), and flag unguarded **Lethal Trifecta** (private data + local exec + external egress).
3. **Two-Tier Verification & Portability**:
   - **Tier-1 Counterfactual Ablation (Always)**: For every section/rule ask *"If deleted, would a frontier model actually fail here?"* If not (or already enforced by a tool), cut it.
   - **Tier-2 Quantitative A/B Eval (Optional)**: Use 60/40 Should-Trigger / Near-Miss suites for high-frequency or cross-repo shared skills.
   - **Cross-Host Portability**: Never hardcode host-specific absolute paths or single-IDE tools; resolve via `@{literal.begin}()@{locale}(...)@{literal.end}()`, `@{literal.begin}()@{path}(...)@{literal.end}()`, and `@{literal.begin}()@{skill}(...)@{literal.end}()`.
