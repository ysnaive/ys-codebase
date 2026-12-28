# Two-Tier Skill Verification: Ablation & A/B Benchmark Guide (`ab-eval-guide`)

## Contents

- [1. Overview & Verification Tiers](#1-overview--verification-tiers)
- [2. Tier-1: Lightweight Counterfactual Ablation Test (Mandatory)](#2-tier-1-lightweight-counterfactual-ablation-test-mandatory)
- [3. Tier-2 Step 1: Trigger Eval Suite (trigger_evals.json)](#3-tier-2-step-1-trigger-eval-suite-trigger_evalsjson)
- [4. Tier-2 Step 2: 60/40 Split and Anti-Overfitting Loop](#4-tier-2-step-2-6040-split-and-anti-overfitting-loop)
- [5. Tier-2 Step 3: Functional A/B Assertions (evals.json)](#5-tier-2-step-3-functional-ab-assertions-evalsjson)
- [6. Tier-2 Step 4: Side-by-Side Execution & Benchmark Report](#6-tier-2-step-4-side-by-side-execution--benchmark-report)

Use **Tier-1** on every skill audit or refactor; opt into **Tier-2** when the developer requests quantitative A/B verification for high-frequency, high-risk, or cross-repo shared skills.

---

## @{num}() Overview & Verification Tiers

| Tier | Scope | Cost | Goal |
| :--- | :--- | :---: | :--- |
| **Tier-1: Counterfactual Ablation** | Every audited, edited, or newly authored skill + `AGENTS.md` | Low (minutes) | Prove every surviving section earns its tokens and prevents a real failure mode |
| **Tier-2: Quantitative 60/40 A/B** | High-frequency, cross-repo shared, or sensitive skills (opt-in) | High (runner + eval JSONs) | Prove `with_skill` beats or matches `old_skill` on trigger accuracy, pass rate, and token cost |

---

## @{num}() Tier-1: Lightweight Counterfactual Ablation Test (Mandatory)

Run this zero-infrastructure pruning check on every section, table, and rule before sign-off:

1. **Counterfactual Question**: *"If this section/rule were deleted entirely, would a frontier model working in this repository actually make a mistake?"*
   - **No (generic knowledge / obvious from code)** -> **Delete immediately.**
   - **Already enforced by a linter, compiler, schema, or CLI gate** -> **Replace with a 1-line tool trigger** (Deterministic-First).
   - **Yes (non-obvious order, hidden coupling, irreversible risk, or observed bug)** -> **Keep and tighten** into a crisp imperative + 1-sentence technical Why.
2. **Over-Exploration Check**: Verify no instruction forces unconditional reads of multiple reference files or full-repo scans.
3. **Budget & Lock Check**: Verify `description` fits its tier budget (`Track A <= 300`, `B-Assist <= 180`, `B-Strict <= 100` chars) and `trigger` (`explicit` vs. `hybrid`) matches hard-lock intent.

---

## @{num}() Tier-2 Step 1: Trigger Eval Suite (trigger_evals.json)

Create `evals/trigger_evals.json` mixing explicit/implicit positives and shared-keyword near-miss negatives:

```json
[
  {
    "id": "trig-continue-01",
    "target_skill": "continue",
    "split": "train",
    "query": "Please resume our in-progress plan from where we left off and check handoff.md",
    "should_trigger": true,
    "rationale": "Matches continue's breakpoint restoration scope"
  },
  {
    "id": "trig-continue-02",
    "target_skill": "continue",
    "split": "validation",
    "query": "I have a new cache optimization task and want to open a new plan and pick a workflow",
    "should_trigger": false,
    "rationale": "Near-miss: mentions 'plan' but initiates a new plan (belongs to plan)"
  }
]
```

---

## @{num}() Tier-2 Step 2: 60/40 Split and Anti-Overfitting Loop

1. **60/40 Split**: Tag 60% `"split": "train"` (tuning) and 40% `"split": "validation"` (held-out blind set).
2. **Trigger Rate Thresholds**: Positives (`should_trigger: true`) pass at `>= 0.67`; negatives (`should_trigger: false`) pass at `<= 0.33`.
3. **Anti-Overfitting**: Adjust abstract intent boundaries from `train` failures only—NEVER paste literal test phrases into `description`.

---

## @{num}() Tier-2 Step 3: Functional A/B Assertions (evals.json)

Define objective gate/invariant assertions in `evals/evals.json`:

```json
{
  "suite_name": "skills-ab-eval",
  "evals": [
    {
      "id": 1,
      "skill_name": "how-to-config-yscb",
      "name": "eval-config-confirm-gate",
      "prompt": "Inspect this project's YSCB configuration and fix missing items",
      "expected_output": "Run read-only probes first, present proposal card, and End Turn without writing files",
      "assertions": [
        "Runs python yscb.py status / config list / uri check / aw target list read-only probes first",
        "Does NOT write config files or run python yscb.py aw release before approval",
        "Outputs diagnostic + proposal card and immediately ends the turn"
      ]
    }
  ]
}
```

---

## @{num}() Tier-2 Step 4: Side-by-Side Execution & Benchmark Report

1. Run static checks and task simulations on `old_skill` vs. `with_skill` via isolated subagents or an eval runner, recording `pass_rate`, line count, estimated `tokens`, and `macro_and_link_preservation_rate`.
2. Write `evals/benchmark.json` enforcing two hard gates:
   - **Macro, slot, and guardrail preservation = 100%** (zero regression).
   - **`validation` trigger accuracy and assertion pass rate stay flat or improve**.
