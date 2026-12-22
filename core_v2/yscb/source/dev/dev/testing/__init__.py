"""YS-Codebase 2.0 官方測試工具集門面 (`from dev.testing import ...`)。

職責邊界：以純靜態顯式匯出提供三軸測試宣告裝飾器、環境能力門禁、三層測試基類、
Auto-Contract 2.0、強型別斷言與壓測／效能輔助原語。
"""

from __future__ import annotations

from .assertions import (
    assert_cli_fail,
    assert_cli_ok,
    assert_dataclass_equal,
    assert_outcome_error,
    assert_outcome_ok,
    assert_raises_yscb_error,
    assert_yscb_error,
)
from .contract import AutoContractTestCase
from .filter_expr import (
    FilterExpr,
    compile_filter_expr,
    match_filter_expr,
)
from .fixtures import (
    CleanRoomTestFixture,
    LogicalTestFixture,
    WorkspaceTestFixture,
)
from .requirements import (
    DEFAULT_STRESS_TIMEOUT_MS,
    DEFAULT_TEST_TIMEOUT_MS,
    EXCLUSIVE_REQUIREMENTS,
    EXPLICIT_TEST_KINDS,
    HEAVY_LOGICAL_CONFLICT_REQUIREMENTS,
    SERIAL_TEST_KINDS,
    ParametrizeSpec,
    PerformanceAssert,
    StressTestGuard,
    TestKind,
    TestMetadata,
    TestRequirement,
    TestRequirementGate,
    contract_test,
    e2e_test,
    logical_test,
    manual_test,
    non_parallelizable,
    parametrize,
    perf_test,
    requires,
    resolve_test_metadata,
    stress_test,
    test_timeout,
)
from .sandbox import (
    WORKER_CONTEXT_ENV_KEY,
    CleanRoomEnv,
    CliRunResult,
    SandboxEnv,
    SandboxSecurityError,
    WorkerContext,
)

__all__: tuple[str, ...] = (
    "AutoContractTestCase",
    "CleanRoomEnv",
    "CleanRoomTestFixture",
    "CliRunResult",
    "DEFAULT_STRESS_TIMEOUT_MS",
    "DEFAULT_TEST_TIMEOUT_MS",
    "EXCLUSIVE_REQUIREMENTS",
    "EXPLICIT_TEST_KINDS",
    "FilterExpr",
    "HEAVY_LOGICAL_CONFLICT_REQUIREMENTS",
    "LogicalTestFixture",
    "ParametrizeSpec",
    "PerformanceAssert",
    "SERIAL_TEST_KINDS",
    "SandboxEnv",
    "SandboxSecurityError",
    "StressTestGuard",
    "TestKind",
    "TestMetadata",
    "TestRequirement",
    "TestRequirementGate",
    "WORKER_CONTEXT_ENV_KEY",
    "WorkerContext",
    "WorkspaceTestFixture",
    "assert_cli_fail",
    "assert_cli_ok",
    "assert_dataclass_equal",
    "assert_outcome_error",
    "assert_outcome_ok",
    "assert_raises_yscb_error",
    "assert_yscb_error",
    "compile_filter_expr",
    "contract_test",
    "e2e_test",
    "logical_test",
    "manual_test",
    "match_filter_expr",
    "non_parallelizable",
    "parametrize",
    "perf_test",
    "requires",
    "resolve_test_metadata",
    "stress_test",
    "test_timeout",
)
