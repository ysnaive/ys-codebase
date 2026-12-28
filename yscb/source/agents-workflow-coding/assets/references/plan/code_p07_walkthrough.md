# Phase 07: Walkthrough & Two-Tier Doc Closure (`code.p07`)

```markdown
code.p07 3-step closure checklist:
- [ ] 1. Two-tier doc alignment: load standards-docs; sync meso docs/ + micro Public API docstrings per P04 impact plan
- [ ] 2. Author P07_walkthrough.md: confirm all P05 deviations closed, check all boxes [x], include Conventional Commit
- [ ] 3. Final gate & routing: verify zero dead code / ticket comments -> run @{task}("agents-workflow.plan_check"). If final closure was requested, chain `@{task}("agents-workflow.plan_check") && @{task}("agents-workflow.plan_add") aw.close && @{task}("agents-workflow.plan_check")` in one line to CLOSED; else park at IDLE & End Turn
```

## @{num}() Two-Tier Documentation Alignment

Load @{skill}("standards-docs") (+ `coding-docs.md`) before editing docs:
1. **Meso (`docs/`) — Mandatory Real-Read & `DESIGN_NOTES.md` Anti-Bloat**:
   - Update module `README.md` or topic specs/design docs first; **NEVER paste large code dumps**.
   - **Mandatory Real-Read Check**: before marking `docs/` `No update needed` (`免更`), **MUST actually read** every existing `docs/` file covering modified modules and sync any drifted prose, columns, defaults, or contracts.
   - **`DESIGN_NOTES.md` Anti-Bloat**: record ONLY counterintuitive trade-offs and pitfall guards — NEVER general feature summaries or changelogs.
2. **Micro (Docstrings & Why-Driven Comments)**: every new/changed Public API MUST have a complete docstring (responsibility, params, returns, explicit exceptions); complex invariants carry Why-Driven comments; zero `FR-XX`/`DR-XX`/`EC-XX`/`REV-XX` tags or debug prints.
@{if.begin}(config="agents-workflow-coding:subagents", value="auto")

## @{num}() Conditional Second-Pass Pillar 3 Review

- **No UX Source/Test Edits (or tiny single-axis tweak)**: run doc alignment and closure check inline.
- **Cross-Module / Cross-Class Edits During UX**: dispatch a read-only blind review subagent (`@{path}("aw.standard://BlindSubagentStandards.md")`, @{skill}("blind-subagent")) for a second static pass before closing.
@{if.end}()

## @{num}() Walkthrough, `IDLE` vs. `aw.close` & Forbidden Actions

- **Walkthrough (`gate_p07`)**: write `P07_walkthrough.md` (`@{path}("aw.template://P07_walkthrough.tmpl.md")`), confirm `P05` deviations closed, **list every modified file individually (NEVER collapse into `...(N files)`)**, **report exact final test scope honestly (NEVER whitewash a partial post-edit re-run as a full 100% run)**, check `- [x]` on all boxes (unchecked = `IN_PROGRESS`), add a Conventional Commit, and run `@{task}("agents-workflow.plan_check")`.
- **`IDLE` vs. `aw.close`**: passing `code.p07` without `aw.close` enters **`IDLE`**.
  - **Closure requested**: immediately chain `@{task}("agents-workflow.plan_add") aw.close` + `@{task}("agents-workflow.plan_check")` in this turn to `CLOSED`.
  - **Not requested**: park in `IDLE` and output the card below (allows appending `aw.revision` for polish or `aw.close` later).
- **Strictly Forbidden Without Explicit Instruction**: NEVER bump versions, publish releases, or run `@{task}("agents-workflow.plan_archive")`.
- **Legacy Debt Handoff**: note spotted cross-file coupling in the card so the developer can invoke @{skill}("code-audit") or @{skill}("todo") later.

@{slot}("CODE_P07_GUIDES")

## @{num}() Exit Checkpoint

```markdown
### 🎉 code.p07 Delivery Complete
- **Artifacts**: `plans/{plan_name}/P07_walkthrough.md`, `plan.md`
- **Summary**: Core deliverables / Two-tier docs & `@{task}("agents-workflow.plan_check")` passed
- **Recommended Commit**: `[type(scope): concise summary]`
- **Next Action**: Plan is `IDLE` (unless `aw.close` ran) — append `aw.revision` for polish, or run `aw.close` to close / commit / archive.
```
