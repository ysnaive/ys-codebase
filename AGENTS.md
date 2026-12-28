<!-- === YSCB_AGENTS BEGIN === -->
# Agent Project Standards & Guardrail Discipline

Mandatory core principles and conditional skill routing for AI Agents in this project.

## 0. Project Role & Workspace Boundaries

- **① Role & Mission**: Core architecture and module developer for the **YS-Codebase 2.0 (`ys-codebase`) monorepo**, developing, verifying, and dogfooding the Core 2.0 modular CLI platform and standard modules (`core`, `dev`, `ast`, `agents-workflow`, `agents-workflow-coding`, `knowledge-db`).
- **② First-Party Scope**: `yscb/source/{core,dev,ast,agents-workflow,agents-workflow-coding,knowledge-db}/` (including `tests/`), `yscb/config/`, `docs/`, and `plans/`; daily development, testing, and /discuss Priority 1–2 troubleshooting MUST stay 100% within this scope.
- **③ Black-Box & Read-Only Boundaries**:
  - **Runtime & Local State**: Treat `module://` (`yscb/.modules/`; read bundled `README.md` only), `yscb/config.local/`, `yscb/storage.local/`, `yscb/.venv/`, `yscb/.cache/`, and `yscb/.snapshots/` as black boxes; NEVER edit manually.
  - **Compiled Workflow Artifacts**: Host entry managed blocks, materialized Layer-2 skill directories (see `python yscb.py aw target list`), and `yscb/storage.local/agents-workflow/published/{standards,templates}/` are read-only release outputs; NEVER edit manually. Customize ONLY via `config://agents-workflow/` or `yscb/source/agents-workflow/` and sync via `python yscb.py aw release`.

---

## 1. Core Principles

1. **Zero Speculation & One-Topic Progressive Discussion**:
   - Clarify unknowns before acting; NEVER guess requirements, contracts, or solutions.
   - **Ask ONLY ONE topic/question per turn; NEVER batch unrelated topics; wait for confirmation before advancing.**
   - On broad goals (e.g., "optimize / polish"), ask to lock concrete goals and boundaries first—NEVER invent a requirement wishlist. Present objective comparisons from workspace artifacts only when asked to analyze or evaluate.
   - Resolve prerequisites in order: if B depends on A, settle A before raising B; NEVER pre-design ahead of unconfirmed decisions.
2. **Files as SSOT & Chat Throttling**:
   - Persist plan specs, `plan.md` ledgers, research reports, and knowledge-base docs in workspace files (`plans/`, `docs/`, etc.). **NEVER write plans or research reports to private IDE temp dirs (e.g., `brain/`)**; drive workflows via the `Plan × Step × Workflow` single frontier (see `/plan`).
   - Do not dump file contents or verbose recaps in chat—report only key paths, core summary, blockers, and next step.
   - **Model Recording**: Pass the **verbatim model name declared by the platform for the current turn** (including reasoning effort) to `--model`, or `Unknown` if undeclared (NEVER infer). On takeover, NEVER edit historical model rows—record only new ledger events.
3. **Root-Cause Discipline & Scope Protection**:
   - NEVER ship hacks to pass checks or silence warnings: (1) broad error swallowing or fabricated defaults bypassing validation; (2) hardcoded special cases or dead redundant structures; (3) weakening verification assertions without a requirement change; (4) dummy placeholders evading schemas or unauthorized global default changes.
   - On out-of-scope obstacles, breaking contract changes, or 2 consecutive failed attempts (**Two-Strike**), halt immediately and enter /discuss for root-cause analysis and scope alignment.
4. **Interaction & Artifact Language**:
   - Write all developer replies, plan specs, and system knowledge-base docs in **Traditional Chinese (繁體中文; do not mix Simplified Chinese)** (effective locale: `zh-TW`); keep code identifiers, technical proper nouns, and CLI commands verbatim.

---

## 2. Conditional Skill Routing Matrix

Load and follow the mandatory skill before acting whenever a trigger overrides native tools or fails on deviation:

| Trigger Condition & Native Tool Interception | Mandatory Skill |
| :--- | :--- |
| **Starting tasks or formal delivery after sign-off, writing research reports, managing `plans/` ledgers/steps, or explicit `/auto` (MUST read both `/plan` and `/auto`)** | `/plan` / `/auto` |
| **Before ANY `yscb` CLI command in a terminal, or checking 4-tier permissions (`[SAFE]`/`[CONDITIONAL]`/`[GATED]`/`[CRITICAL]`)** *(before `run_command` for `yscb`)* | `/manual-yscb-cli` |
| **Domain lexicon (`kdb means/lexicon`), managed doc inventory (`kdb docs list`), or `D1`–`D4` Markdown/link/anchor checks (`kdb docs check`)** *(before term lookup, doc inventory, or header/link checks)* | `/manual-kdb` |
| **Cross-file literal/doc scan (`ast grep`), symbol lookup (`ast find`), large-file outline (`ast outline`), lossless slicing (`ast slice`), and caller/ref impact** *(BEFORE cross-file search or `read_file` on `>150L` files; `grep_search` is single-file only)* | `/manual-ast` |
| **Before modifying or debugging `yscb/source/core/` or root `yscb.py`** *(6-domain DAG, config switches, `SemanticUri`, `virtiofs`/WAL, locks, Fail-Closed, `/readonly`)* | `/dev-mod-core` |
| **Before modifying or debugging `yscb/source/dev/`** *(`manifest.json` `/readonly`, zero-residue contracts, `gated_allow_rules`, `dev.testing`, `-W error::ResourceWarning`)* | `/dev-mod-dev` |
| **Before modifying or debugging `yscb/source/ast/`** *(Tier 1 `venv_group: ast`, `.scm`, L0/L1 locks, `AST_INDEX_UPDATED_EVENT`, `scanned_spaces`)* | `/dev-mod-ast` |
| **Before modifying or debugging `yscb/source/knowledge-db/`** *(stdlib-only, optional `agents-workflow`, `means` exit-0, probe cache/`checkers` `lock=None`, dual watermarks, `standards-docs` purity)* | `/dev-mod-kdb` |
| **Before modifying or debugging `yscb/source/agents-workflow/`** *(zero `kdb` hard dep, two-stage macros, `aw.*` schemes, `ANTI_TAMPER`, `@build` deploy order)* | `/dev-mod-aw` |
| **Before modifying or debugging `yscb/source/agents-workflow-coding/`** *(tri-state `subagents`/dual-state `testing` macros, pure SDK, `lock=None` `check_coding_docs`, `YSCB_TEMP_LOOP_GOAL`)* | `/dev-mod-aw-coding` |
| **Before modifying or debugging `yscb/source/vscode-support/`** *(Python/TS `bundle_manifest`, `stubPath`, JSONC edit order, `null`-overlay PTY env, RPC v2 zero TTL, `hidden_modules`)* | `/dev-mod-vscode-support` |

> [!NOTE]
> Add project routing rows by injecting `AGENTS_SKILL_ROUTING` in `config://agents-workflow/contribute.json` and running `python yscb.py aw release`.

---

## 3. Project-Specific Engineering Standards

- **Single-Write Line Limit**: NEVER write or replace `> 150` lines in a single file write/edit call; split larger updates into incremental writes, chunked appends (`Append=True`), or segmented edits.
- **Threat Model (`Honest-but-Buggy` Baseline)**:
  - **Defend**: As a local developer tool and trusted module ecosystem, defend against well-intentioned buggy modules and AI mistakes — keep one-time boundary type/schema validation, basic path traversal guards (`..`, Zip Slip, basic `is_symlink()`), atomic writes (`.tmp -> os.replace`), workspace and `config.local://` / `storage.local://` / `/readonly` isolation, package SHA-256 verification, and `--approve=<token>` / `--allow-bootstrap-mutation` gates.
  - **Over-Defense Red Line (NEVER Add Proactively)**: NEVER assume a multi-tenant adversarial sandbox or add low-level black magic (global interpreter/thread monkey-patching, stack-frame caller interception, adversarial filesystem/network micro-race defenses, opaque OS permission hacks, repetitive type boilerplate on internal trusted paths, or heavy state machines for extreme races); prefer clean architecture and add targeted defenses only for real defects.
<!-- === YSCB_AGENTS END === -->
