"""YS-Codebase 2.0 `dev` 模組公開純契約 SDK 門面 (`from yscb.dev.sdk import ...`)。

職責邊界：僅依賴 Python 3.11+ 標準庫與 `core.surface.sdk`，作為 `dev` 全數公開
Input/Output DTO、強型別組態與跨模組 `TaskRef` 之唯一真理來源（SSOT），零私有實作與 I/O。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Annotated, Final, Mapping, Optional

from core.surface.sdk import Arg, Option, TaskRef


@dataclass(frozen=True, slots=True)
class CreateModuleInput:
    """dev create 指令輸入 DTO。"""

    name: Annotated[str, Arg(summary="New module ID under module.source:// (e.g. my_tool)")]
    desc: Annotated[str, Option(summary="Short description for manifest.json and Module")] = ""


@dataclass(frozen=True, slots=True)
class CreateModuleOutput:
    """dev create 指令輸出 DTO。"""

    module_id: str
    version: str
    source_uri: str
    created_files: tuple[str, ...]

    def render_text(self) -> str:
        """渲染人類可讀建立結果摘要。"""
        lines = [
            f"[OK] Created module '{self.module_id}' ({self.version}) at {self.source_uri}",
        ]
        for rel in self.created_files:
            lines.append(f"  + {rel}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class BuildModuleInput:
    """dev build 指令輸入 DTO。"""

    name: Annotated[Optional[str], Arg(summary="Target module ID under module.source://")] = None
    all: Annotated[bool, Option(short="a", summary="Build all modules under module.source://")] = False
    no_clean: Annotated[bool, Option(summary="Keep previous files in module.build://<mod>/")] = False
    no_check: Annotated[bool, Option(summary="Skip pre-build static compliance check")] = False


@dataclass(frozen=True, slots=True)
class BuiltModuleRecord:
    """單一模組建置結果明細 DTO。"""

    module_id: str
    ok: bool
    version: str = ""
    tier: int = 0
    archive_uri: str = ""
    sha256: str = ""
    file_count: int = 0
    compiled_with: str = ""
    contracts: tuple[str, ...] = ()
    error: str = ""


@dataclass(frozen=True, slots=True)
class BuildModuleOutput:
    """dev build 指令輸出 DTO（支援部分失敗非零退出碼）。"""

    results: tuple[BuiltModuleRecord, ...]

    @property
    def all_ok(self) -> bool:
        """全部目標模組建置成功時回傳 True。"""
        return bool(self.results) and all(item.ok for item in self.results)

    def exit_code(self) -> int:
        """全部成功回傳 0，任一模組失敗回傳 1。"""
        return 0 if self.all_ok else 1

    def render_text(self) -> str:
        """渲染人類可讀建置結果摘要表。"""
        lines: list[str] = []
        for item in self.results:
            if item.ok:
                contracts_txt = ",".join(item.contracts) if item.contracts else "none"
                lines.append(
                    f"[OK] {item.module_id}@{item.version}.build (Tier {item.tier}, {item.file_count} files, "
                    f"contracts=[{contracts_txt}], sha256={item.sha256[:12]}...) -> {item.archive_uri}"
                )
            else:
                lines.append(f"[FAIL] {item.module_id}: {item.error}")
        return "\n".join(lines)


class CheckSeverity(Enum):
    """dev check 規則嚴重度等級。"""

    FAIL = "FAIL"
    WARN = "WARN"
    OFF = "OFF"


def _default_check_rule_overrides() -> dict[str, dict[str, tuple[str, ...]]]:
    """dev 模組預設宣告式靜態例外（僅涵蓋隔離子行程 dev/testing/*.py，可於 config://dev 完全覆寫）。"""
    return {
        "dev": {
            "FORBIDDEN_HOST_PATHLIB": (
                "dev/testing/requirements.py",
                "dev/testing/sandbox.py",
                "dev/testing/fixtures.py",
                "dev/testing/contract.py",
                "dev/testing/worker.py",
            ),
            "FORBIDDEN_OS_ENVIRON": ("dev/testing/sandbox.py",),
            "FORBIDDEN_SUBPROCESS": ("dev/testing/sandbox.py",),
            "FORBIDDEN_DYNAMIC_REFLECTION": ("dev/testing/fixtures.py",),
            "FORBIDDEN_SYS_PATH_MUTATION": ("dev/testing/worker.py",),
        }
    }


@dataclass(frozen=True, slots=True)
class CheckConfig:
    """dev check 宣告式規則組態（支援任意模組檔案級豁免與規則嚴重度覆寫）。"""

    rule_overrides: Mapping[str, Mapping[str, tuple[str, ...]]] = field(default_factory=_default_check_rule_overrides)
    rule_severities: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TestConfig:
    """dev test 執行與沙盒保留組態（對應 config://dev 之 test 區段）。"""

    max_kept_sandboxes: int = 3
    default_timeout_sec: float = 300.0
    default_jobs: int = 0


@dataclass(frozen=True, slots=True)
class DevConfig:
    """dev 模組強型別組態（對應 config://dev 與 config.schema.json）。"""

    check: CheckConfig = field(default_factory=CheckConfig)
    test: TestConfig = field(default_factory=TestConfig)


@dataclass(frozen=True, slots=True)
class CheckModuleInput:
    """dev check 指令輸入 DTO。"""

    name: Annotated[Optional[str], Arg(summary="Target module ID under module.source://")] = None
    all: Annotated[bool, Option(short="a", summary="Check all modules under module.source://")] = False
    static_only: Annotated[bool, Option(summary="Skip core.compile_contracts subprocess check")] = False
    strict: Annotated[bool, Option(summary="Treat WARN issues as FAIL (non-zero exit code)")] = False


@dataclass(frozen=True, slots=True)
class CheckIssue:
    """單筆靜態或契約檢查違規明細 DTO。"""

    rule_id: str
    category: str
    severity: str
    message: str
    file_path: str = ""
    line: int = 0


@dataclass(frozen=True, slots=True)
class ModuleCheckReport:
    """單一模組之合規檢查報告 DTO。"""

    module_id: str
    ok: bool
    files_scanned: int = 0
    contract_checked: bool = False
    fail_count: int = 0
    warn_count: int = 0
    issues: tuple[CheckIssue, ...] = ()


@dataclass(frozen=True, slots=True)
class CheckModuleOutput:
    """dev check 指令輸出 DTO（實作 HumanRenderable 與 ExitCodeProvider）。"""

    reports: tuple[ModuleCheckReport, ...]
    strict: bool = False

    @property
    def all_ok(self) -> bool:
        """全部目標模組通過檢查時回傳 True。"""
        return bool(self.reports) and all(rep.ok for rep in self.reports)

    def exit_code(self) -> int:
        """全部通過回傳 0，任一模組未通過回傳 1。"""
        return 0 if self.all_ok else 1

    def render_text(self) -> str:
        """渲染人類可讀檢查摘要與明細。"""
        lines: list[str] = []
        for rep in self.reports:
            status = "PASS" if rep.ok else "FAIL"
            has_contract_err = any(item.rule_id == "CONTRACT_COMPILE_FAILED" for item in rep.issues)
            contract_tag = (
                "contract=fail"
                if has_contract_err
                else ("contract=ok" if rep.contract_checked else "contract=skipped")
            )
            lines.append(
                f"[{status}] {rep.module_id} (files={rep.files_scanned}, {contract_tag}, "
                f"fails={rep.fail_count}, warns={rep.warn_count})"
            )
            for issue in rep.issues:
                loc = (
                    f" ({issue.file_path}:{issue.line})"
                    if issue.file_path and issue.line > 0
                    else (f" ({issue.file_path})" if issue.file_path else "")
                )
                lines.append(f"  - [{issue.severity}] [{issue.category}/{issue.rule_id}]{loc} {issue.message}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class TestModuleInput:
    """dev test 指令輸入 DTO（支援 YsLib 三軸軌道防火牆、篩選與平行／串行調度）。"""

    name: Annotated[Optional[str], Arg(summary="Target module ID under module.source://")] = None
    all: Annotated[bool, Option(short="a", summary="Test all modules under module.source://")] = False
    e2e: Annotated[bool, Option(summary="Include E2E track")] = False
    stress: Annotated[bool, Option(summary="Include Stress track (serial)")] = False
    perf: Annotated[bool, Option(summary="Include Performance track (serial, 0-skip enforced)")] = False
    manual: Annotated[bool, Option(summary="Include Manual track (serial, explicit opt-in)")] = False
    full: Annotated[bool, Option(summary="Run Logical+Contract+E2E+Stress tracks")] = False
    all_scopes: Annotated[bool, Option(summary="Run Logical+Contract+E2E+Stress+Performance tracks")] = False
    network: Annotated[bool, Option(summary="Allow network-requiring tests (omit YSCB_OFFLINE=1)")] = False
    filter: Annotated[Optional[str], Option(short="k", summary="Substring filter on <file>::<Class>.<method>")] = None
    list_only: Annotated[bool, Option(long_name="list", summary="List matched tests and metadata without executing")] = False
    no_contract: Annotated[bool, Option(summary="Skip Auto-Contract 2.0 tests")] = False
    no_build: Annotated[bool, Option(summary="Reuse latest module.build://<mod>/*.build.zip without rebuilding")] = False
    no_check: Annotated[bool, Option(summary="Skip pre-build static check when building target module")] = False
    jobs: Annotated[int, Option(short="j", summary="Max parallel workers (0=auto, 1=serial)")] = 0
    sequential: Annotated[bool, Option(summary="Force sequential execution (equivalent to -j 1)")] = False
    timeout: Annotated[Optional[float], Option(summary="Per-worker hard timeout in seconds (0 disables)")] = None
    keep_sandbox: Annotated[bool, Option(summary="Retain sandboxes even when all tests pass")] = False
    max_failures: Annotated[int, Option(summary="Max failure tracebacks expanded in terminal summary")] = 10
    verbose: Annotated[bool, Option(short="v", summary="Print per-case execution timings")] = False
    allow_empty: Annotated[bool, Option(summary="Allow zero executed test cases without failing")] = False


@dataclass(frozen=True, slots=True)
class TestCaseRecord:
    """單筆測試個案之結構化回報 DTO。"""

    node_id: str
    kind: str
    status: str
    duration_ms: float = 0.0
    phase: str = "parallel"
    requirements: tuple[str, ...] = ()
    message: str = ""
    traceback: str = ""


@dataclass(frozen=True, slots=True)
class ModuleTestReport:
    """單一模組執行測試後之彙總報告 DTO。"""

    module_id: str
    ok: bool
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    listed: int = 0
    duration_ms: float = 0.0
    log_uri: str = ""
    kept_sandboxes: tuple[str, ...] = ()
    error: str = ""
    cases: tuple[TestCaseRecord, ...] = ()


@dataclass(frozen=True, slots=True)
class TestModuleOutput:
    """dev test 指令輸出 DTO（實作 HumanRenderable 與 ExitCodeProvider）。"""

    reports: tuple[ModuleTestReport, ...]
    list_only: bool = False
    verbose: bool = False
    max_failures: int = 10

    @property
    def all_ok(self) -> bool:
        """全部目標模組測試通過時回傳 True。"""
        return bool(self.reports) and all(rep.ok for rep in self.reports)

    def exit_code(self) -> int:
        """全部通過回傳 0，任一模組失敗回傳 1。"""
        return 0 if self.all_ok else 1

    def render_text(self) -> str:
        """渲染極簡節流終端摘要（完整日誌另存 cache://dev/test-logs/）。"""
        lines: list[str] = []
        shown_failures = 0
        fail_cap = max(0, self.max_failures)
        for rep in self.reports:
            if self.list_only:
                lines.append(f"[LIST] {rep.module_id} (matched={rep.listed})")
                for case in rep.cases:
                    req_txt = ",".join(case.requirements) if case.requirements else "NONE"
                    lines.append(f"  - [{case.kind}/{case.phase}] {case.node_id} (reqs={req_txt})")
                if rep.error:
                    lines.append(f"  [ERROR] {rep.error}")
                continue
            tag = "PASS" if rep.ok else "FAIL"
            lines.append(
                f"[{tag}] {rep.module_id} (passed={rep.passed}, failed={rep.failed}, "
                f"errors={rep.errors}, skipped={rep.skipped}, {rep.duration_ms:.1f}ms)"
            )
            if rep.error:
                lines.append(f"  ! {rep.error}")
            if self.verbose:
                for case in rep.cases:
                    lines.append(f"  [{case.status.upper()}] {case.node_id} ({case.duration_ms:.1f}ms)")
            for case in rep.cases:
                if case.status not in ("failed", "error"):
                    continue
                if shown_failures < fail_cap:
                    shown_failures += 1
                    lines.append(f"  x [{case.status.upper()}] {case.node_id}: {case.message}")
                    if case.traceback:
                        tb_lines = [ln for ln in case.traceback.strip().splitlines()[-8:]]
                        for ln in tb_lines:
                            lines.append(f"      {ln}")
            if rep.log_uri:
                lines.append(f"  log: {rep.log_uri}")
            for sb_uri in rep.kept_sandboxes:
                lines.append(f"  sandbox: {sb_uri}")
        total_bad = sum(rep.failed + rep.errors for rep in self.reports)
        if not self.list_only and total_bad > shown_failures:
            lines.append(f"... ({total_bad - shown_failures} additional failure(s) omitted; see full log file)")
        return "\n".join(lines)


DEV_CREATE_REF: Final[TaskRef[CreateModuleInput, CreateModuleOutput]] = TaskRef(
    task_id="dev.create",
    input_type=CreateModuleInput,
    output_type=CreateModuleOutput,
)
DEV_CHECK_REF: Final[TaskRef[CheckModuleInput, CheckModuleOutput]] = TaskRef(
    task_id="dev.check",
    input_type=CheckModuleInput,
    output_type=CheckModuleOutput,
)
DEV_BUILD_REF: Final[TaskRef[BuildModuleInput, BuildModuleOutput]] = TaskRef(
    task_id="dev.build",
    input_type=BuildModuleInput,
    output_type=BuildModuleOutput,
)
DEV_TEST_REF: Final[TaskRef[TestModuleInput, TestModuleOutput]] = TaskRef(
    task_id="dev.test",
    input_type=TestModuleInput,
    output_type=TestModuleOutput,
)

__all__: tuple[str, ...] = (
    "BuildModuleInput",
    "BuildModuleOutput",
    "BuiltModuleRecord",
    "CheckConfig",
    "CheckIssue",
    "CheckModuleInput",
    "CheckModuleOutput",
    "CheckSeverity",
    "CreateModuleInput",
    "CreateModuleOutput",
    "DEV_BUILD_REF",
    "DEV_CHECK_REF",
    "DEV_CREATE_REF",
    "DEV_TEST_REF",
    "DevConfig",
    "ModuleCheckReport",
    "ModuleTestReport",
    "TestCaseRecord",
    "TestConfig",
    "TestModuleInput",
    "TestModuleOutput",
)
