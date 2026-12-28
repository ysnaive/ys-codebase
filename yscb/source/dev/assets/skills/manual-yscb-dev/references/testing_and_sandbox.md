# Testing & Isolated Sandbox Reference (`dev.testing` 2.0)

`dev.testing` 2.0 fixtures, 3-axis track firewall, `-k` filtering, closure-isolated sandboxes, and the `-W error::ResourceWarning` zero-leak gate.
@{if.begin}(has_skill="standards-testing")For test architecture and 1:1 subsystem mapping, also see @{skill}("standards-testing").@{if.end}()

---

## @{num}() Sandbox Pipeline & Anti-Bypass Guard

`@{task}("dev.test")` runs 4 stages inside `cache://dev/sandboxes/<run_id>/`:

1. **Provisioning**: Runs pre-check and packs `<mod>@build` (unless `--no-build` / `--no-check`), builds minimal closure (`core` + required `dependencies` + installed `optional`, stripping their `tests/`), unpacks `<mod>@build.zip`, and creates shadow `.venv/` for Tier 1 modules.
2. **Discovery**: Subprocess (60s cap) inspects `TestKind`, `TestRequirement`, and `-k` matches (`--list` exits here).
3. **Two-Phase Execution**:
   - **Parallel**: Bounded by `-j` / `test.default_jobs` (default `min(max(1, cpu_count), 8)`; `--sequential` = `-j 1`).
   - **Serial**: Runs `Stress`, `Performance`, `Manual`, `CLEAN_ROOM | VENV`, and `@non_parallelizable` units.
4. **Logs & Retention**: Writes `cache://dev/test-logs/<mod>_latest.log`. Deletes passing sandboxes immediately; retains up to `test.max_kept_sandboxes` failures (default `3`; pass `--keep-sandbox` to keep passes).

- **Anti-Bypass Guard**: Direct `unittest.TestCase` fails `TEST_BASE_CLASS_VIOLATION`; `LogicalTestFixture.setUp()` requires `YSCB_DEV_TEST_WORKER_CONTEXT_FILE` to block bare `python -m unittest`.

---

## @{num}() Fixture Hierarchy & Auto-Contract 2.0

Import from `dev.testing`:

| Base Class | Tier | Capabilities & Helpers |
| :--- | :--- | :--- |
| `LogicalTestFixture` | Tier 0 (no workspace copy) | `self.temp_dir` (cleaned on pass, kept on fail), `default_timeout_ms = 30_000`, typed assertion methods |
| `WorkspaceTestFixture` | Tier 1 (`@requires(WORKSPACE)`) | `self.sandbox` (`SandboxEnv`), `self.client(*extra_modules)` (auto `addCleanup(close)`), `self.run_cli(args)`, `self.set_module_config(mod, data, local=False)`, `self.create_mock_source_module(...)`, `self.create_mock_package(...)` |
| `CleanRoomTestFixture` | Tier 2 (`@e2e_test` + `CLEAN_ROOM \| SUBPROCESS`) | `self.clean_room` (`CleanRoomEnv`), `self.run_yscb(args)` (auto-injects `--host-dir`) |
| `AutoContractTestCase` | `@contract_test` + `WorkspaceTestFixture` | Auto-injected on default runs (unless `--no-contract`): verifies `manifest.json` v2, compiled contract JSONs, clean `YscbClient.local` load/close (0 `ResourceWarning`), and CLI `--help` |

### @{num}() Typed Assertions & Utilities
- **Outcome & Errors**: `assert_outcome_ok(case, outcome)` (unwraps value), `assert_outcome_error(case, outcome, expected_code=..., contains=...)`, `assert_yscb_error(case, fn, expected_code=...)`, `assert_raises_yscb_error(case, expected_code=...)`.
- **CLI & DTOs**: `assert_cli_ok(case, result, stdout_contains=...)`, `assert_cli_fail(case, result, expected_exit=..., stderr_contains=...)`, `assert_dataclass_equal(case, actual, expected, ignore_fields=())`.
- **Utilities**: `@parametrize(argnames, argvalues, ids=None)`, `StressTestGuard.run_concurrent(fn, workers=4, iterations=10)`, `PerformanceAssert.{measure_ms, assert_faster_than, assert_p95_under}`.

```python
from __future__ import annotations
from dev.testing import (
    LogicalTestFixture, TestRequirement, WorkspaceTestFixture,
    assert_cli_ok, requires,
)

class TestMyLogic(LogicalTestFixture):
    def test_pure_helper(self) -> None:
        self.assertEqual(1 + 1, 2)

class TestMyWorkspace(WorkspaceTestFixture):
    @requires(TestRequirement.ISOLATED_SANDBOX)
    def test_destructive_cli_flow(self) -> None:
        res = self.run_cli(["my_mod", "status"])
        assert_cli_ok(self, res, stdout_contains="ok=True")
```

---

## @{num}() 3-Axis Classification & Track Firewall

- **Tracks**: `@logical_test` (default), `@contract_test`, `@e2e_test(reason=...)`, `@stress_test(timeout_ms=60000, reason=...)`, `@perf_test(reason=...)`, `@manual_test(reason=...)`.
- **Capabilities (`@requires(...)`)**: `NONE`, `WORKSPACE`, `ISOLATED_SANDBOX` (exclusive clone), `CLEAN_ROOM`, `SUBPROCESS`, `VENV`, `NETWORK`, `SYMLINK`, `WINDOWS`, `POSIX`. (`Logical` declaring `CLEAN_ROOM`, `NETWORK`, or `VENV` fails immediately.)
- **Scheduling**: `@non_parallelizable(reason=...)` forces serial execution; `@test_timeout(timeout_ms)` sets soft timeout.

| CLI Flags | Tracks Run | Notes |
| :--- | :--- | :--- |
| *(default)* | `Logical + Contract` | Routine daily track (includes Auto-Contract 2.0) |
| `--e2e` / `--stress` / `--perf` / `--manual` | **ONLY** specified track(s) | Combinable; `--e2e` alone skips `Logical + Contract` |
| `--full` | `Logical + Contract + E2E + Stress` | CI acceptance (excludes `Performance` & `Manual`) |
| `--all-scopes` | `Logical + Contract + E2E + Stress + Performance` | Excludes `Manual`; reserve for targeted core-contract changes |

- **Filtering & Env**: `-k <expr>` supports boolean `not > and > or` with `()` over `<file>::<Class>.<method>`. Without `--network`, workers get `YSCB_OFFLINE=1`. On Linux `virtiofs`, pass `-j 2` on large suites to prevent WAL/stat contention.

---

## @{num}() Zero-Leak Gate, Timeouts & Anti-False-Green

- **`ResourceWarning` Gate**: Workers run with `-X utf8 -B -W error::ResourceWarning` plus post-test `gc.collect()` and `sys.unraisablehook`. Unclosed files, sockets, subprocesses, or SQLite handles turn passes into errors; always close `YscbClient`/DBs via `with` or `addCleanup(...)`.
- **Timeouts**:
  1. **Per-test soft**: method `@test_timeout` > method `@stress_test` > class `@test_timeout` > class `@stress_test` > `default_timeout_ms` (`30,000 ms`; stress `60,000 ms`). Exceeding converts pass to `FAIL`.
  2. **Per-worker hard**: `--timeout <sec>` > `test.default_timeout_sec` (default `300.0`s; `0` disables).
- **Anti-False-Green**:
  1. `passed + failed + errors == 0` fails unless `--allow-empty`.
  2. Any `skipped` test under `--perf` fails the module.
