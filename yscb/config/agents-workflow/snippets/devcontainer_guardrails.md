### Dev Container / IDE Terminal Guardrails

When running `yscb` CLI commands in a Dev Container or IDE terminal:

1. **Warm vs. Cold Dispatch**: `yscb.py` uses resident Daemon warm dispatch (`warm`, ~100ms for queries/checks) and auto-isolates maintenance/high-risk commands via cold dispatch (`--cold`).
2. **Synchronous Wait Headroom**: Pass generous `WaitMsBeforeAsync` (e.g., `10000`) to `@{locale}("agent_tool.run_command")` so cold handshakes or test-sandbox setup are not backgrounded early.
3. **Linux `virtiofs` Concurrency**: Pass `-j 2` to full `@{task}("dev.test")` suites on Windows-mounted `/workspace` (`virtiofs`) to curb stat/WAL contention; run native symlink tests on Windows NTFS or container `tmpfs`.
