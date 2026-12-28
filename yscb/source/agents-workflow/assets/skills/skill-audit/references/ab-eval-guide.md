# A/B Benchmark & Trigger Evaluation Guide (`ab-eval-guide`)

## Contents

- [1. Overview](#1-overview)
- [2. Step 1: Trigger Eval Suite (trigger_evals.json)](#2-step-1-trigger-eval-suite-trigger_evalsjson)
- [3. Step 2: 60/40 Split and Anti-Overfitting Loop](#3-step-2-6040-split-and-anti-overfitting-loop)
- [4. Step 3: Functional A/B Assertions (evals.json)](#4-step-3-functional-ab-assertions-evalsjson)
- [5. Step 4: Side-by-Side Execution (old_skill vs. with_skill)](#5-step-4-side-by-side-execution-old_skill-vs-with_skill)
- [6. Step 5: Benchmark Report (benchmark.json)](#6-step-5-benchmark-report-benchmarkjson)

Use this guide at the close of refactoring when the developer opts into **A/B benchmark verification** in the `skill-audit` report card.

---

## @{num}() Overview

Prove quantitatively that `with_skill` improves over `old_skill` with **zero regression** on two axes:
1. **Trigger Accuracy**: Fires on positive intents (explicit commands & natural requests) while rejecting keyword-overlapping neighbor prompts (near-misses).
2. **Quality & Economy**: Higher assertion pass rate, 100% macro/link preservation, and fewer tokens.

---

## @{num}() Step 1: Trigger Eval Suite (trigger_evals.json)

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

## @{num}() Step 2: 60/40 Split and Anti-Overfitting Loop

1. **60/40 Split**: Tag 60% `"split": "train"` (tuning) and 40% `"split": "validation"` (held-out blind set).
2. **Trigger Rate Thresholds**: Positives (`should_trigger: true`) pass at `>= 0.67`; negatives (`should_trigger: false`) pass at `<= 0.33`.
3. **Anti-Overfitting**: Adjust abstract intent boundaries from `train` failures only—NEVER paste literal test phrases into `description`.

---

## @{num}() Step 3: Functional A/B Assertions (evals.json)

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

## @{num}() Step 4: Side-by-Side Execution (old_skill vs. with_skill)

1. Run static checks and task simulations on `old_skill` vs. `with_skill` via isolated subagents or an eval runner.
2. Record `pass_rate`, line count, estimated `tokens`, and `macro_and_link_preservation_rate` per case.

---

## @{num}() Step 5: Benchmark Report (benchmark.json)

Write `evals/benchmark.json` enforcing two hard gates:
- **Macro, slot, and guardrail preservation = 100%** (zero regression).
- **`validation` trigger accuracy and assertion pass rate stay flat or improve**.
