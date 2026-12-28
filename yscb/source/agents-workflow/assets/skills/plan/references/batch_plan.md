# Batch Sub-Plan Blueprint & Waiver Contract (`aw.batch-plan`)

Defines decomposition, dynamic sub-plan insertion, and dual-track triage for `aw.batch`'s start anchor `aw.batch-plan`. Ledger operations follow @{skill}("plan").

## @{num}() Carrier & Checklist

- **Carrier**: `batch_blueprint.md`, scaffolded from `@{path}("aw.template://batch_blueprint.tmpl.md")`.

```markdown
aw.batch-plan checklist:
- [ ] 1. Align batch goal, reuse discovery, and out-of-scope boundaries in §1
- [ ] 2. Decompose into 3–10+ balanced sub-plans with dependencies and planned workflows in §2
- [ ] 3. Specify intermediate-stop waiver scope and blocking/non-blocking red lines in §3
- [ ] 4. Keep §4 `- [ ]` unchecked, run `@{task}("agents-workflow.plan_check")` to hold at `[WAITING_APPROVAL]`, present §4 card, and End Turn
```

## @{num}() Post-Approval Insertion & @{skill}("auto") Cruising

After explicit approval to check `batch_blueprint.md` §4 `- [x]`:

1. Run `@{task}("agents-workflow.plan_check")` to pass `aw.batch-plan` and advance frontier to `aw.batch-review`.
2. Insert sub-plans ahead of `aw.batch-review` in §2 order:
   `@{task}("agents-workflow.plan_insert") aw.sub-plan@<s1> aw.sub-plan@<s2> ... --model "<Model>"`
3. Cruise sub-plans sequentially via @{skill}("auto"):
   - **Sub-Plan Entry**: At `aw.sub-plan`, the engine JIT-creates empty `IDLE` `sub_<NN>_<slug>/plan.md` (**NEVER run `plan new --parent`**) without changing `active_plan`. Enter via `@{task}("agents-workflow.plan_set_active") <parent>/sub_<NN>_<slug>` (or `-p`), run `@{task}("agents-workflow.plan_add") <workflow> --auto`, complete full verification and `aw.close` until `CLOSED`, then return to parent and run `@{task}("agents-workflow.plan_check")`.
   - **Max Depth 2**: NEVER add `aw.sub-plan` inside a child sub-plan.
   - **Zero Quality Compromise**: Waiving intermediate manual stops NEVER waives internal deliverables, static checks, or real verification.

## @{num}() Blocking vs. Non-Blocking Dual-Track Triage

On any anomaly, Two-Strike failure, or scope conflict during cruising, classify first:

- **Track A — Blocking**: Impacts downstream sub-plan contracts, dependency order, build baseline, or global correctness -> **halt immediately** and escalate to @{skill}("discuss").
- **Track B — Non-Blocking**: Verified not to impact downstream sub-plans (localized defect or standalone leftover) -> log in **parent** `deferred_issues.md` (template `@{path}("aw.template://deferred_issues.tmpl.md")`) with monotonic `DI-01`, `DI-02`... (source sub-plan, symptoms, non-blocking rationale, recommended disposition); skip and continue cruising for unified `aw.batch-review` disposition.

## @{num}() Blueprint Approval Card (Mandatory End Turn)

```markdown
### [BATCH-PLAN] aw.batch-plan Blueprint Awaiting Approval
- **Artifacts**: `batch_blueprint.md`, `plan.md`
- **Sub-Plans**: [N sub-plans: s1 -> s2 -> ..., key dependencies]
- **Triage Policy**: Blocking halts to discuss; non-blocking logs to `deferred_issues.md` for batch review
- **Confirmation Needed**: Approve blueprint and intermediate waiver? Upon approval I will check off, insert sub-plans, and begin cruising.
```
