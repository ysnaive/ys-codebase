# Phase 05: Task Implementation & Deviations (`code.p05`)

```markdown
code.p05 checklist:
- [ ] 1. Populate TASK-XX checklist in P05_task.md (or P{XX}-{YY}_auto.md §5) per P04 topology
- [ ] 2. Implement source & docstrings@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false) + unit tests per CodeQualityStandards.md & standards-testing@{if.else}() per CodeQualityStandards.md@{if.end}(); check [x] per task
- [ ] 3. Log deviations honestly: back-propagate Major to specs & mark "Synced" (已回寫); halt & escalate Critical to discuss
- [ ] 4. Check all TASK [x] -> run @{task}("agents-workflow.plan_check") -> output status card & End Turn
```

## @{num}() Carrier, Isolation & Quality Discipline

- **Carrier**: `P05_task.md` (`@{path}("aw.template://P05_task.tmpl.md")`) in split mode; `P{XX}-{YY}_auto.md` `§5` in continuous mode. Unchecked `- [ ]` tasks keep `gate_p05` at `IN_PROGRESS`.
- **First-Party SSOT**: edit ONLY inside `source/`; NEVER patch installed runtimes, third-party black boxes, or compiled outputs.
- **Coding & Testing Rules**:
  1. Enforce `@{path}("aw.standard://CodeQualityStandards.md")` (`S1` stages, `S2` stateless extraction with **zero 1-line forwarding shells**, `S3` 20% divergence preservation, `S4` guard clauses).
  2. Write complete Public API docstrings and Why-Driven comments; **NEVER leave `FR-XX`, `EC-XX`, `DR-XX`, `REV-XX`, `D1`, or `S1` IDs in code or docstrings**.
@{if.begin}(config="agents-workflow-coding:testing", value="off", expect=false)  3. Follow @{skill}("standards-testing") before touching `tests/`: 1:1 subsystem ownership per `P02` category, real side-effect assertions, zero sandbox residue via `tearDown`/`try...finally`.
@{if.else}()  3. Testing disabled (`testing: off`): pass project build/static checks with 0 errors.
@{if.end}()
@{if.begin}(config="agents-workflow-coding:subagents", value="auto")
- **Orthogonal Delegation**: handle single-axis bug fixes inline; delegate to informed implementation subagents (`@{path}("aw.standard://SubagentStandards.md")`) ONLY for new features/modules or disjoint multi-module work; main agent owns integration & full regression.
@{if.end}()

## @{num}() Deviation Tiers & Back-Propagation Gate (`BACKPROP`)

| Severity | Trigger | Mandatory Action & Gate Rule |
| :---: | :--- | :--- |
| **`Critical`** | Scope violation, architecture reversal, or global compat break | **Halt immediately**; run `@{task}("agents-workflow.plan_insert") aw.discuss@<topic>` to re-align, update specs, and mark **`Synced`** (`已回寫`). |
| **`Major`** | Local Public API signature, intra-module dep, or exception contract shift | **Pause for developer confirmation**; back-propagate to `P02`/`P03` (or merged `§2`/`§3`) and mark **`Synced`** (`已回寫`). |
| **`Minor`** | Internal naming or non-interface algorithm detail tweak | Fix directly and log honestly in the deviations table. |

> [!IMPORTANT]
> **`BACKPROP` Hard Gate**: `gate_p05` rejects (`FAIL`) any `Major`/`Critical` row lacking explicit **`Synced`** / **`Back-propagated`** (or **`已回寫`**).

@{slot}("CODE_P05_GUIDES")

## @{num}() Exit Checkpoint

After all `TASK-XX` are `[x]`, static checks pass, and `@{task}("agents-workflow.plan_check")` advances, output ONLY this card and **End Turn**:

```markdown
### 🛠️ code.p05 Task Implementation Complete
- **Artifact**: `plans/{plan_name}/P05_task.md` (Ledger: `plan.md`)
- **Summary**: Completed `[N]` tasks / Deviations `[None / Minor N / Major Synced]`
- **Next Action**: Implementation complete — proceed to `code.p06` (Automated Testing & Acceptance Gate)?
```
