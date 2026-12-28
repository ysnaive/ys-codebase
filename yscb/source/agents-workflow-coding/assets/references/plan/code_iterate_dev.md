# Explicitly Authorized High-Frequency Iteration (`code.iterate-dev`)

```markdown
code.iterate-dev checklist:
- [ ] 1. Confirm explicit developer authorization -> scaffold revision_log.md from iterate_revision_log.tmpl.md & lock §0 scope
- [ ] 2. Append ### [REV-XX] in §1 every round (Modified Files, Change Summary, Verification Results — zero empty fields) + run@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false) real regressions@{if.else}() build/static & manual checks@{if.end}()
- [ ] 3. Keep §2 unchecked - [ ] across rounds (parks at WAITING_APPROVAL); report concisely & End Turn
- [ ] 4. Check §2 - [x] ONLY after developer confirms wrap-up -> run @{task}("agents-workflow.plan_check") -> code.p06 -> code.p07
```

## @{num}() Waivers & Non-Negotiable Baselines

- **Explicit Authorization Gate**: launch `code.iterate` ONLY when explicitly requested/authorized by the developer — **NEVER self-downgrade from `code.full`**.
- **Waived**: upfront `code.p01`–`p05` spec files, `aw.revision`'s `<=100 LOC` cap, and Public API freeze.
- **Non-Negotiable Baselines**:
  1. **Zero Speculation**: ask immediately on ambiguous goals, breaking boundaries, or trade-offs.
  2. **Zero Shallow Patches**: enforce `@{path}("aw.standard://CodeQualityStandards.md")` (zero swallowed errors, relaxed assertions, 1-line forwarding shells, or `REV-XX` comments in code).
  3. **Boundaries & Real Verification**: verify cross-module impact with @{skill}("manual-ast") inside `source/`@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false); follow @{skill}("standards-testing") to run boundary tests and full affected subsystem regressions every round@{if.else}(); run build/static checks and manual verification every round (`testing: off`)@{if.end}().

## @{num}() Multi-Round `[REV-01..NN]` Logging & `gate_iterate_dev`

- **Carrier**: `revision_log.md` (`@{path}("aw.template://iterate_revision_log.tmpl.md")`).
- **Format**: append ascending `### [REV-01]`, `### [REV-02]`, … under `§1` with non-empty bullets: **Modified Files** (exact paths), **Change Summary** (intent & substantive changes), and **Verification Results** (@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)exact test commands & pass counts@{if.else}()build/static or manual verification evidence@{if.end}()).
- **Hard Gate (`gate_iterate_dev`)**:
  1. `§1` MUST contain >= 1 iterate-owned `### [REV-XX]` with zero empty bullet fields (`SECTION_STRUCTURE` / `EMPTY_FIELD`).
  2. Unchecked `§2` `- [ ]` parks at `WAITING_APPROVAL` for unlimited rounds.
  3. Check `§2` `- [x]` ONLY after explicit developer wrap-up confirmation.

## @{num}() Handoff to `code.p06` -> `code.p07` -> `aw.close`

1. Checking `§2` `- [x]` + `@{task}("agents-workflow.plan_check")` advances to `code.p06`.
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)2. **`REV-XX -> FT/ET/RT` Traceability**: `gate_p06` enforces 100% coverage of all active iterate-owned `REV-XX` IDs in `P06_test_plan.md` `§1`, passing `§2` logs, and developer `§3` sign-off.
@{if.else}()2. **Manual Mode (`testing: off`)**: `gate_p06` enforces `P06_test_plan.md` build/manual evidence and developer `§3` sign-off.
@{if.end}()3. After `code.p06` + woven gates, `code.p07` aligns two-tier docs (@{skill}("standards-docs")) and enters `IDLE` until `aw.close` closes the plan.

@{slot}("CODE_ITERATE_GUIDES")

## @{num}() Round Exit Card (Mandatory End Turn)

```markdown
### ⚡ code.iterate-dev [REV-XX] Round Complete
- **Artifact**: `plans/{plan_name}/revision_log.md` (Ledger: `plan.md`; §2 unchecked)
- **Summary**: [Modified files & changes] / Verification: `[pass count]`
- **Next Action**: Continue to `[REV-NEXT]`, or authorize checking §2 to enter `code.p06` acceptance?
```
