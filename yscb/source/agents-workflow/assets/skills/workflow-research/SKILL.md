---
name: workflow-research
description: "Run 3-step structured research and empirical analysis into a 3-section free-body report (R{NN}_{topic}.md). Trigger when: conducting technical/design research, architecture dissection, feasibility evaluation, or writing a research report."
---

# Domain-Agnostic 3-Step Research Workflow (`aw.research`)

Entry card for cross-domain research (design, architecture, mechanism dissection, feasibility, or multi-axis audits); container decisions and ledger rules follow @{skill}("plan").

## @{num}() 3-Step Section Mapping

`aw.research@<topic>` maps 1:1 onto 3 free-body sections in `R{NN}_{topic}.md`:

1. **`aw.research-frame` (`§1` Problem Framing)**: Lock thesis, constraints, evaluation dimensions, and (for multi-axis audits) shard plan; clarify ambiguities first, then write `§1`.
2. **`aw.research-analyze` (`§2` Empirical Analysis & Falsification)**: Survey priors & existing assets -> run deep empirical analysis in free-form layout (zero artificial filler options) -> reverse-falsify false positives and applicability bounds -> write `§2`. Insert `@{task}("agents-workflow.plan_insert") aw.discuss@<topic>` if major divergence needs alignment.
3. **`aw.research-conclude` (`§3` Conclusion Convergence)**: Fill `§3` (keep `- [ ]`), run `@{task}("agents-workflow.plan_check")` to hold at `[WAITING_APPROVAL]`, and present the conclusion card awaiting next steps.

## @{num}() Red Lines & Launch

1. **Zero Production Mutation**: NEVER edit production files or persistent configs during research (keep throwaway prototypes under plan `poc/`). Controlled workspace experiments require approval + `plan insert aw.revision@<exp>`.
2. **Workspace SSOT Only**: Persist reports to `@{path}("aw.plans://")/<plan>/R{NN}_{topic}.md`—NEVER to private IDE temp dirs.
3. **Launch**: Pick container per @{skill}("plan"), run `@{task}("agents-workflow.plan_new") <slug> -s aw.research@<topic> --model "<Model>"` (or `plan add aw.research@<topic>`), and read `@{path}("skill://plan/references/research.md")` (incl. injected domain guides).

## Common Gotchas

- **NEVER skip broad prior survey or reverse falsification**: Check existing assets first and verify false positives before finalizing `§2`/`§3`.
- **NEVER pad filler options or dump reports in chat / private IDE temp dirs**: `§2` is free-form and lives on disk at `@{path}("aw.plans://")/<plan>/R{NN}_{topic}.md`.
