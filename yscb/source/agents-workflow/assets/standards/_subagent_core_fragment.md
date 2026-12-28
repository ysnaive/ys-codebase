## @{num}() [!] Main-Agent Inline vs. Orthogonal Delegation Boundary

To avoid subagent cold-start overhead, NEVER dispatch subagents indiscriminately or by hardcoded file/line counts. Decide solely on **whether the task spans multiple independent scopes with orthogonal responsibilities**:

| Scope & Orthogonality | Default Executor | Decision Basis |
| :--- | :--- | :--- |
| **1. Single Axis / Clear Local Fix** | **Main Agent Inline** | Localized fix (known root cause) or single topic, document, or cohesive module on one responsibility axis—zero cold-start overhead. |
| **2. New Target / Cross-Scope Orthogonality** | **Delegate to Subagent(s)** | Creates a **new topic/component (not a local fix)**, spans **disjoint independent sub-scopes** (parallel research, multi-doc authoring/review, orthogonal edits, high-noise exploration), or is **explicitly requested**. |
| **3. No Subagent Support (Auto-Degrade)** | **Main Agent Inline** | When the host lacks subagent tools or config disables delegation, degrade unconditionally to segmented inline execution. |

---

## @{num}() Physical Guardrails & Delegation Contract (4 Guardrails)

Both informed and blind dispatches MUST obey:

1. **Parallel Cap (3–4 Subagents / Turn)**: Split `> 4` parallel sub-tasks across multiple turns (`≤ 4/turn`) to avoid oversized tool-call truncation.
2. **`Pointer-Only` Dispatch**: Send only task goal, scope boundary, target path pointers, and standard links—**NEVER paste long prose, full files, or raw source dumps** into dispatch prompts.
3. **Least Privilege & Shared-Resource Mutex**:
   - **Read-Only Subagents** (exploration/research/review): Enforce `Single-Writer`—**NEVER create, edit, or delete files** or run stateful global processes.
   - **Write-Enabled Subagents** (partitioned authoring/edits): Edit ONLY explicitly authorized, strictly disjoint files/dirs. **NEVER run global builds, full-repo checks, or shared env mutations** during parallel work; main agent runs unified verification afterward.
4. **Single-Layer Star Topology & Two-Strike Breaker**:
   - **No Recursive Delegation**: Strictly `Main Agent -> Subagent`; subagents MUST NOT spawn sub-subagents.
   - **Two-Strike Halt**: Halt immediately and report exact coordinates after **2 consecutive failures** on the same blocker or when out-of-scope edits are required.

---

## @{num}() Dispatch Template, Dual-Mode Return & Verification Discipline

Every subagent starts at `0 Context`; send a structured dispatch packet and throttle returns:

### @{num}() Main Agent -> Subagent Dispatch Template

```markdown
[Task Objective & Role]
- Role: [e.g., Topic Research Agent / Partition Author Agent]
- Core Task: [1–2 sentences defining problem or deliverable]

[Pointer-Only Scope & Coordinates]
- Target Paths: [owned dirs / files / search keywords]
- Reference Standards: [paths to specs, standards, or manuals to read on demand]

[Boundaries & Guardrails]
- Permissions: [Read-only (Single-Writer; NEVER edit files or run global commands) | Authorized write: `<scoped files/dirs>`; NEVER touch out-of-scope files or run global builds/checks]
- Circuit Breaker: Halt and report coordinates after 2 consecutive failures on the same blocker or if out-of-scope edits are needed.

[Return Contract]
- Mode: [Mode I: read-only; return 150–400 token structured summary (1. Core conclusions, 2. Exact coordinates `path:lines/section`, 3. Impact & next steps) | Mode II: write directly to `<target path>`, return < 50 token receipt only (plus `[Cross-Boundary Handoff]` if coupled external edits are needed)]
```

### @{num}() Dual-Mode Return & Cross-Boundary Handoff

1. **`Mode I` — Condensed Summary (non-writing research/analysis/review)**: Write zero files; return **150–400 tokens**: (1) **Core findings**, (2) **Exact coordinates** (`file:start-end`, section, or symbol), (3) **Impact & recommendations**. **NEVER dump files, raw excerpts, or verbose logs**.
2. **`Mode II` — Authorized Direct Write + Receipt (parallel docs/edits)**: Write directly to the assigned target path to prevent compression loss; return ONLY a **< 50 token receipt** (path, status, 1-sentence summary).
3. **Cross-Boundary Handoff (`[Cross-Boundary Handoff]`)**: Never cross write boundaries for coupled external updates; append to receipt:
   `[Cross-Boundary Handoff] Change (old -> new) | External affected coordinates (path:line/section)`
   Main agent consolidates handoffs, applies batch updates, and runs unified verification.

### @{num}() Non-Blind-Trust Verification Discipline

- Treat subagent claims, coordinates, and conclusions as **unverified intelligence**—NEVER relay or lock them into contracts unchecked.
- Spot-check key lines, assertions, and anomalies firsthand before locking decisions, accepting destructive changes, or reporting to the developer.
