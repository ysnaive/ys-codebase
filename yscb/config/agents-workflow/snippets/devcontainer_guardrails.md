### Dev Container / IDE Terminal Guardrails

When running `yscb` CLI commands in a Dev Container or IDE terminal:

1. **Synchronous Wait Headroom**: Pass a generous sync wait timeout (e.g., `10s`) to `@{locale}("agent_tool.run_command")` so cold handshakes or test-sandbox setup are not backgrounded early.
2. **Linux `virtiofs` Concurrency**: Pass `-j 2` to full `@{task}("dev.test")` suites on Windows-mounted `/workspace` (`virtiofs`) to curb stat/WAL contention; run native symlink tests on Windows NTFS or container `tmpfs`.
