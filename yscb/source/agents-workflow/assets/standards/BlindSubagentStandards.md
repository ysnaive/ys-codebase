# Blind Subagent Review & Adversarial Verification Standards

Incorporates general subagent delegation and physical guardrails (§1–§3), adding blind cognitive isolation, de-anchoring translation, honest convergence, and Devil's Advocate verification in §4–§5.

---

@{include}("module://agents-workflow/assets/standards/_subagent_core_fragment.md")

---

## @{num}() [!] Blind Isolation Protocol & De-Anchoring Translation

To **eliminate confirmation bias and recency anchoring** (assumption-free exploration, cold-eye static review, cross-round zero-anchor checks, Devil's Advocate falsification), enforce these rules atop §1–§3:

### @{num}() Main-Agent 3-Point De-Anchoring Translator

Purify every blind dispatch prompt across three checks:
1. **Strip Hypotheses & Failed Attempts**: **NEVER** leak main-window guesses, prior failed fixes, or preferences.
2. **Zero-Spoiler `Pointer-Only` Coordinates**: For post-edit reviews or cross-round audits, **NEVER list or summarize changed files, additions, or diffs**—pass only the target scope and objective acceptance baseline.
3. **Convert Leading Yes/No Questions into Open Neutral Prompts**:
   - ❌ **FORBIDDEN**: "Can you confirm this broke because of X, and is this fix right?"
   - ✅ **MANDATORY**: "Given the observed phenomenon in `<target scope>` under `<conditions>` (objective inputs & behavior), independently trace primary sources and locate all potential root causes with evidence coordinates."

### @{num}() Black-Box Isolation & `Untracked (??)` File Rule

Restrict readable history by task type:
1. **Assumption-Free Exploration & Cross-Round Zero-Anchor Audit (Full Black-Box)**: Ban reading main-window discussions, logs, or prior-round reports; require **100% fresh inspection of first-hand workspace assets**.
2. **Baseline-Aligned Cold-Eye Static Audit (Baseline + Full Diff)**: Allow reading ONLY specified contracts/standards. In VCS workspaces, the subagent MUST run `git status --short` and `git diff HEAD` itself to inspect both modified files and newly created **`Untracked (??)` files** (read untracked files in full read-only; in non-VCS workspaces, traverse the target dir directly).

### @{num}() Honest Convergence & Severity Triage

Prevent "finding-by-force" nitpicking in every blind dispatch:
1. **Objective Defects Only**: Split findings strictly into **Blocking Defects (`Must Fix`)** (baseline violations, missing contracts, logic bugs, or hacks with exact coordinates) and **Optional Improvements (`Nice to Have`)**. **NEVER report subjective style tastes or cosmetic nitpicks**.
2. **Honest Zero-Defect Pass (`REVIEW_STATUS: PASSED`)**: When the target meets the baseline with zero substantive defects, **return `REVIEW_STATUS: PASSED` directly**—NEVER invent nitpicks to fill a table.

### @{num}() Devil's Advocate Adversarial Fact-Check Protocol

Before high-risk decisions or destructive changes (deleting dead assets, merging structures, large splits/reorgs, pruning candidates), run **Devil's Advocate** falsification:
1. **Hunt Counter-Evidence & Hidden Dependencies**: Use reference graphs and repo-wide search to find hidden cross-refs, implicit bindings, or edge-case failures; any single valid counter-evidence blocks the action.
2. **Boundary Invariants & Verdict Tags**: Compare edge semantics, state-sync rules, and thresholds across items; tag every item **`[VERIFIED_SAFE]`** or **`[REJECTED: <counter-evidence coordinates>]`**.

---

## @{num}() Four Blind Prototypes Matrix & Dedicated Dispatch Template

### @{num}() Four Blind Prototypes Quick-Reference

| Prototype | Applicable Scenarios | History Access | Return Mode & Convergence |
| :--- | :--- | :---: | :--- |
| **1. Assumption-Free Exploration & Triage** | Unknown reconnaissance, multi-topic research, breaking bias after repeated failures | **Ban prior logs & conclusions** | `Mode I` (150–400 tokens findings + coordinates) |
| **2. Baseline-Aligned Cold-Eye Static Review** | Pre-delivery gate, closing review, unbiased diff audit | **Baseline & contracts ONLY**<br>*(zero diff spoilers)* | `Mode I` (`Must Fix` / `Nice to Have`; `REVIEW_STATUS: PASSED` if clean) |
| **3. Devil's Advocate Fact-Check** | Falsifying deletions, merges, splits, or candidate elimination | **Proposed items ONLY** | `Mode I` (`[VERIFIED_SAFE]` or `[REJECTED: <coords>]` per item) |
| **4. Partitioned Parallel Blind Audit** | Parallel unbiased evaluations or cross-round convergence checks | **Ban prior reports**;<br>authorized target write path | `Mode II` (write target + `< 50` token receipt; zero-issue allowed) |

### @{num}() Main Agent -> Blind Subagent Dispatch Template

Use this template instead of §3.1 for all blind dispatches:

```markdown
[Blind Prototype & Neutral Prompt]
- Prototype: [1 Assumption-Free Exploration | 2 Cold-Eye Static Review | 3 Devil's Advocate | 4 Partitioned Parallel Blind Audit]
- Open Prompt: [Objective observations, audit target, or proposal ONLY; zero guesses, zero yes/no questions, zero diff spoilers]

[Pointer-Only Coordinates & Black-Box Isolation]
- Target Scope: [Target dir/file paths (in VCS workspaces, inspect `git status --short` & `git diff HEAD` yourself, including `Untracked (??)` files)]
- Acceptance Baseline: [Permitted contract/standard paths; for Prototype 1 write "None — inspect first-hand assets directly"]
- Black-Box Read Ban: [Explicitly forbidden discussion histories, logs, or prior-round report paths]

[Guardrails & Honest Convergence]
- Permissions: [Read-only (Single-Writer; NEVER edit files or run global builds/checks) | Prototype 4 authorized write: `<assigned report path>`]
- Convergence: Report ONLY objective violations (`Must Fix`) and optional ideas (`Nice to Have`) with coordinates; return `REVIEW_STATUS: PASSED` if zero defects; for Prototype 3, tag every item `[VERIFIED_SAFE]` or `[REJECTED: <counter-evidence coordinates>]`.

[Return Contract]
- Mode: [Mode I (150–400 token findings & coordinates) | Mode II (write assigned path + < 50 token receipt)]
```
