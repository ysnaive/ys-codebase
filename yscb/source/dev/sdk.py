"""YS-Codebase 2.0 `dev` 模組公開純契約 SDK 門面 (`from yscb.dev.sdk import ...`)。

職責邊界：僅依賴 Python 3.11+ 標準庫與 `core.surface.sdk`，作為 `dev` 全數公開
Input/Output DTO、強型別組態與跨模組 `TaskRef` 之唯一真理來源（SSOT），零私有實作與 I/O。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Annotated, Final, Mapping, Optional

from core.surface.sdk import (
    Arg,
    EventMetadata,
    ExtensionPointSpec,
    MergeStrategy,
    Option,
    TaskRef,
    define_event,
)
from core.surface.sdk.advanced import JsonValue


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
    """dev build 指令輸入 DTO（支援預設 @build 開發包與 --release 無副作用正式包重現）。"""

    name: Annotated[Optional[str], Arg(summary="Target module ID under module.source://")] = None
    all: Annotated[bool, Option(short="a", summary="Build all modules under module.source://")] = False
    release: Annotated[
        bool,
        Option(
            summary="Build deterministic release zip(s) to module.release://<mod>/<ver>.zip without mutating manifests or index.json"
        ),
    ] = False
    no_clean: Annotated[
        bool,
        Option(summary="Keep previous files in module.build://<mod>/ (ignored when --release is set)"),
    ] = False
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
                ver_label = item.version if item.archive_uri.startswith("module.release://") else f"{item.version}.build"
                lines.append(
                    f"[OK] {item.module_id}@{ver_label} (Tier {item.tier}, {item.file_count} files, "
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
    """dev 模組預設宣告式靜態例外（涵蓋隔離測試橋接 dev/testing/*.py 與平行調度器 dev/tester.py，可於 config://dev 完全覆寫）。"""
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
            "FORBIDDEN_UNMANAGED_THREAD": (
                "dev/tester.py",
                "dev/testing/requirements.py",
            ),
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
class ReleaseRetentionConfig:
    """dev bump 二維有界滑動視窗選配組態（預設 None 表示全版本保留不刪檔）。"""

    max_revisions_per_triplet: Optional[int] = None
    max_triplets: Optional[int] = None


@dataclass(frozen=True, slots=True)
class ReleaseConfig:
    """dev bump 發布行為組態（對應 config://dev 之 release 區段）。"""

    retention: ReleaseRetentionConfig = field(default_factory=ReleaseRetentionConfig)


@dataclass(frozen=True, slots=True)
class DevConfig:
    """dev 模組強型別組態（對應 config://dev 與 config.schema.json）。"""

    check: CheckConfig = field(default_factory=CheckConfig)
    test: TestConfig = field(default_factory=TestConfig)
    release: ReleaseConfig = field(default_factory=ReleaseConfig)


@dataclass(frozen=True, slots=True)
class CheckModuleInput:
    """dev check 指令輸入 DTO。"""

    name: Annotated[Optional[str], Arg(summary="Target module ID under module.source://")] = None
    all: Annotated[bool, Option(short="a", summary="Check all modules under module.source://")] = False
    static_only: Annotated[bool, Option(summary="Skip core.compile_contracts subprocess check")] = False
    strict: Annotated[bool, Option(summary="Treat WARN issues as FAIL (non-zero exit code)")] = False


@dataclass(frozen=True, slots=True)
class CheckFinding:
    """單檔靜態掃描或外部驗證器產出之原始違規紀錄 DTO。"""

    rule_id: str
    category: str
    message: str
    line: int = 0
    file_path: str = ""
    severity: str = "FAIL"


@dataclass(frozen=True, slots=True)
class CheckValidatorContribution:
    """外部模組透過 contributes/dev.json 註冊自訂 dev check 驗證器之契約 DTO。"""

    task_id: str
    trigger_contributes_targets: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CheckValidatorInput:
    """dev check 呼叫外部驗證器任務之強型別輸入 DTO。"""

    module_id: str
    source_root_uri: str
    contributes_targets: tuple[str, ...] = ()
    tasks_index: Optional[Mapping[str, JsonValue]] = None


@dataclass(frozen=True, slots=True)
class CheckValidatorOutput:
    """外部驗證器任務回傳予 dev check 之強型別輸出 DTO。"""

    findings: tuple[CheckFinding, ...] = ()


DEV_EXTENSION_POINTS: Final[tuple[ExtensionPointSpec[object], ...]] = (
    ExtensionPointSpec(
        name="check_validators",
        payload_type=tuple[CheckValidatorContribution, ...],
        merge_strategy=MergeStrategy.EXTEND,
        description="External task validators invoked during dev check when not running --static-only.",
    ),
)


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
    filter: Annotated[
        Optional[str],
        Option(short="k", summary="Filter on <file>::<Class>.<method> (supports pytest-style or/and/not/())"),
    ] = None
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


@dataclass(frozen=True, slots=True)
class ChangeRecord:
    """單筆開發期變更集碎片紀錄 DTO（對應 <mod>/.changes/*.json）。"""

    filename: str
    bump: str
    urgency: str
    summary: str
    created_at: str


@dataclass(frozen=True, slots=True)
class ChangeAddInput:
    """dev change add 指令輸入 DTO（四升版等級互斥必選其一）。"""

    name: Annotated[str, Arg(summary="Target module ID under module.source://")]
    summary: Annotated[str, Option(short="m", summary="Single-line change summary")] = ""
    major: Annotated[bool, Option(summary="Bump major version", group="bump_level")] = False
    minor: Annotated[bool, Option(summary="Bump minor version", group="bump_level")] = False
    patch: Annotated[bool, Option(summary="Bump patch version", group="bump_level")] = False
    revision: Annotated[bool, Option(summary="Bump revision version", group="bump_level")] = False
    urgency: Annotated[str, Option(summary="Release urgency: critical | recommended | optional")] = "recommended"


@dataclass(frozen=True, slots=True)
class ChangeAddOutput:
    """dev change add 指令輸出 DTO。"""

    module_id: str
    filename: str
    change_uri: str
    bump: str
    urgency: str
    summary: str
    created_at: str

    def render_text(self) -> str:
        """渲染人類可讀變更集新增摘要。"""
        return f"[OK] Added {self.bump}/{self.urgency} change for '{self.module_id}' -> {self.change_uri}: {self.summary}"


@dataclass(frozen=True, slots=True)
class ChangeListInput:
    """dev change list 指令輸入 DTO。"""

    name: Annotated[Optional[str], Arg(summary="Optional module ID (defaults to all modules with pending changes)")] = None


@dataclass(frozen=True, slots=True)
class ModuleChangesSummary:
    """單一模組待消費變更集與折疊版號預覽 DTO。"""

    module_id: str
    current_version: str
    target_version: str = ""
    bump: str = ""
    urgency: str = ""
    changes: tuple[ChangeRecord, ...] = ()


@dataclass(frozen=True, slots=True)
class ChangeListOutput:
    """dev change list 指令輸出 DTO。"""

    modules: tuple[ModuleChangesSummary, ...]

    def render_text(self) -> str:
        """渲染待消費變更集與目標版號預覽。"""
        if not self.modules:
            return "[OK] No pending changes found."
        lines: list[str] = []
        for mod in self.modules:
            if not mod.changes:
                lines.append(f"[{mod.module_id}] {mod.current_version} (0 pending changes)")
                continue
            lines.append(
                f"[{mod.module_id}] {mod.current_version} -> {mod.target_version} "
                f"(bump={mod.bump}, urgency={mod.urgency}, count={len(mod.changes)})"
            )
            for item in mod.changes:
                lines.append(f"  - {item.filename} [{item.bump}/{item.urgency}] {item.summary}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class ChangeClearInput:
    """dev change clear 指令輸入 DTO。"""

    name: Annotated[str, Arg(summary="Target module ID under module.source://")]


@dataclass(frozen=True, slots=True)
class ChangeClearOutput:
    """dev change clear 指令輸出 DTO。"""

    module_id: str
    cleared_count: int
    cleared_files: tuple[str, ...] = ()

    def render_text(self) -> str:
        """渲染清空變更集結果。"""
        return f"[OK] Cleared {self.cleared_count} pending change file(s) for '{self.module_id}'."


@dataclass(frozen=True, slots=True)
class ManifestShowInput:
    """dev manifest show 指令輸入 DTO。"""

    name: Annotated[str, Arg(summary="Target module ID under module.source://")]


@dataclass(frozen=True, slots=True)
class ManifestShowOutput:
    """dev manifest show 指令輸出 DTO。"""

    module_id: str
    version: str
    description: str
    entry: str
    venv_group: Optional[str] = None
    eager_warmup: bool = False
    dependencies: Mapping[str, str] = field(default_factory=dict)
    optional: Mapping[str, str] = field(default_factory=dict)
    pip_dependencies: Mapping[str, str] = field(default_factory=dict)
    onboarding: tuple[str, ...] = ()

    def render_text(self) -> str:
        """渲染人類可讀 manifest.json 摘要。"""
        lines = [
            f"[{self.module_id}@{self.version}] {self.description}",
            f"  entry={self.entry} eager_warmup={self.eager_warmup} venv_group={self.venv_group or '(default)'}",
            f"  dependencies={dict(self.dependencies)}",
            f"  optional={dict(self.optional)}",
            f"  pip_dependencies={dict(self.pip_dependencies)}",
        ]
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class ManifestSetInput:
    """dev manifest set 指令輸入 DTO（禁止直接改 version；經唯讀穿隧校驗並重鎖）。"""

    name: Annotated[str, Arg(summary="Target module ID under module.source://")]
    description: Annotated[Optional[str], Option(summary="Update manifest description")] = None
    entry: Annotated[Optional[str], Option(summary="Update manifest entry file path")] = None
    venv_group: Annotated[Optional[str], Option(summary="Set optional shared venv_group")] = None
    clear_venv_group: Annotated[bool, Option(summary="Remove venv_group from manifest.json")] = False
    eager_warmup: Annotated[Optional[bool], Option(summary="Set eager_warmup (--eager-warmup / --no-eager-warmup)")] = None
    onboarding: Annotated[Optional[tuple[str, ...]], Option(summary="Replace manifest.json onboarding command list (repeatable)")] = None


@dataclass(frozen=True, slots=True)
class ManifestDepInput:
    """dev manifest dep 指令輸入 DTO（新增／更新／移除模組依賴）。"""

    name: Annotated[str, Arg(summary="Target module ID under module.source://")]
    dep_module: Annotated[str, Arg(summary="Dependency module ID")]
    constraint: Annotated[Optional[str], Arg(summary="SemVer4 constraint (required unless --remove)")] = None
    optional: Annotated[bool, Option(summary="Edit 'optional' dependencies instead of 'dependencies'")] = False
    hint: Annotated[Optional[str], Option(summary="Optional hint when adding/updating an --optional dependency")] = None
    remove: Annotated[bool, Option(summary="Remove the dependency entry")] = False


@dataclass(frozen=True, slots=True)
class ManifestPipInput:
    """dev manifest pip 指令輸入 DTO（新增／更新／移除 pip 第三方依賴）。"""

    name: Annotated[str, Arg(summary="Target module ID under module.source://")]
    package: Annotated[str, Arg(summary="PEP 503 package name")]
    constraint: Annotated[Optional[str], Arg(summary="PEP 440 specifier (empty string allowed unless --remove)")] = None
    remove: Annotated[bool, Option(summary="Remove the pip dependency entry")] = False


@dataclass(frozen=True, slots=True)
class ManifestUpdateOutput:
    """dev manifest 寫入類指令輸出 DTO。"""

    module_id: str
    manifest_uri: str
    changed: bool
    updated_fields: tuple[str, ...] = ()

    def render_text(self) -> str:
        """渲染 manifest 穿隧更新結果。"""
        if not self.changed:
            return f"[OK] No manifest changes applied for '{self.module_id}' ({self.manifest_uri})."
        return f"[OK] Updated manifest for '{self.module_id}' ({', '.join(self.updated_fields)}) -> {self.manifest_uri}"


@dataclass(frozen=True, slots=True)
class ReleaseCheckInput:
    """dev release-check 指令輸入 DTO（預設純靜態快檢，選配 --with-tests 觸發測試）。"""

    name: Annotated[Optional[str], Arg(summary="Target module ID under module.source://")] = None
    all: Annotated[bool, Option(short="a", summary="Check all modules with pending changes")] = False
    with_tests: Annotated[bool, Option(summary="Also run dev test (daily track) during release-check")] = False
    all_scopes: Annotated[bool, Option(summary="When --with-tests is set, run all test scopes")] = False


@dataclass(frozen=True, slots=True)
class ModuleReleaseCheckReport:
    """單一模組發布預檢報告 DTO。"""

    module_id: str
    ok: bool
    current_version: str = ""
    target_version: str = ""
    bump: str = ""
    urgency: str = ""
    change_count: int = 0
    errors: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ReleaseCheckOutput:
    """dev release-check 指令輸出 DTO。"""

    reports: tuple[ModuleReleaseCheckReport, ...]

    @property
    def all_ok(self) -> bool:
        """全部目標模組預檢通過時回傳 True。"""
        return bool(self.reports) and all(rep.ok for rep in self.reports)

    def exit_code(self) -> int:
        """全部通過回傳 0，否則回傳 1。"""
        return 0 if self.all_ok else 1

    def render_text(self) -> str:
        """渲染發布預檢摘要。"""
        lines: list[str] = []
        for rep in self.reports:
            if rep.ok:
                lines.append(
                    f"[PASS] {rep.module_id}: {rep.current_version} -> {rep.target_version} "
                    f"(bump={rep.bump}, urgency={rep.urgency}, changes={rep.change_count})"
                )
            else:
                lines.append(f"[FAIL] {rep.module_id}")
                for err in rep.errors:
                    lines.append(f"  - {err}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class ReleaseModuleInput:
    """dev bump 指令輸入 DTO（折疊升版、寫入 module.release:// 並發射 DEV_MODULE_RELEASED_EVENT）。"""

    name: Annotated[Optional[str], Arg(summary="Target module ID under module.source://")] = None
    all: Annotated[bool, Option(short="a", summary="Bump and release all modules with pending changes in DAG order")] = False
    dry_run: Annotated[bool, Option(summary="Compute folded versions and run checks without mutating disk")] = False
    with_tests: Annotated[bool, Option(summary="Run dev test before bumping release")] = False
    all_scopes: Annotated[bool, Option(summary="When --with-tests is set, run all test scopes")] = False
    sync_launcher: Annotated[bool, Option(summary="Copy yscb.host://yscb.py to module.release://yscb.py")] = False


@dataclass(frozen=True, slots=True)
class ReleasedModuleRecord:
    """單一模組發布成果紀錄 DTO。"""

    module_id: str
    ok: bool
    old_version: str = ""
    new_version: str = ""
    zip_uri: str = ""
    index_uri: str = ""
    sha256: str = ""
    file_count: int = 0
    urgency: str = ""
    summary: str = ""
    pruned_versions: tuple[str, ...] = ()
    dry_run: bool = False
    error: str = ""


@dataclass(frozen=True, slots=True)
class ReleaseModuleOutput:
    """dev bump 指令輸出 DTO。"""

    results: tuple[ReleasedModuleRecord, ...]
    launcher_synced: bool = False
    launcher_uri: str = ""
    launcher_dry_run: bool = False

    @property
    def all_ok(self) -> bool:
        """全部目標模組發布成功（或單獨同步／演練同步啟動器成功）時回傳 True。"""
        if self.results:
            return all(item.ok for item in self.results)
        return self.launcher_synced or self.launcher_dry_run

    def exit_code(self) -> int:
        """全部成功回傳 0，否則回傳 1。"""
        return 0 if self.all_ok else 1

    def render_text(self) -> str:
        """渲染發布結果摘要。"""
        lines: list[str] = []
        for item in self.results:
            if item.ok:
                tag = "[DRY-RUN]" if item.dry_run else "[RELEASED]"
                pruned = f", pruned={len(item.pruned_versions)}" if item.pruned_versions else ""
                sha_p = f", sha256={item.sha256[:12]}..." if item.sha256 else ""
                lines.append(
                    f"{tag} {item.module_id}: {item.old_version} -> {item.new_version} "
                    f"({item.urgency}{sha_p}{pruned}) -> {item.zip_uri}"
                )
            else:
                lines.append(f"[FAIL] {item.module_id}: {item.error}")
        if self.launcher_synced and self.launcher_uri:
            lines.append(f"[OK] Synced launcher -> {self.launcher_uri}")
        elif self.launcher_dry_run and self.launcher_uri:
            lines.append(f"[DRY-RUN] Would sync launcher -> {self.launcher_uri}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class IndexPatchInput:
    """dev index-patch 指令輸入 DTO（事後穿隧修補 module.release://<mod>/index.json）。"""

    name: Annotated[str, Arg(summary="Target module ID")]
    ver: Annotated[str, Option(summary="Target released SemVer4 version to patch")]
    status: Annotated[Optional[str], Option(summary="Patch release status: active | pruned")] = None
    yanked: Annotated[Optional[bool], Option(summary="Mark version yanked (--yanked / --no-yanked)")] = None
    urgency: Annotated[Optional[str], Option(summary="Patch urgency: critical | recommended | optional")] = None
    summary: Annotated[Optional[str], Option(summary="Patch release summary")] = None
    dep: Annotated[tuple[str, ...], Option(summary="Repeatable dependency override 'mod=constraint' (or 'mod=' to remove)")] = ()


@dataclass(frozen=True, slots=True)
class IndexPatchOutput:
    """dev index-patch 指令輸出 DTO。"""

    module_id: str
    version: str
    index_uri: str
    status: str
    yanked: bool
    urgency: str
    summary: str
    dependencies: Mapping[str, str] = field(default_factory=dict)

    def render_text(self) -> str:
        """渲染 index-patch 結果摘要。"""
        return (
            f"[OK] Patched {self.module_id}@{self.version} "
            f"(status={self.status}, yanked={self.yanked}, urgency={self.urgency}) -> {self.index_uri}"
        )


@dataclass(frozen=True, slots=True)
class ModuleReleasedEventPayload:
    """dev.module_released 強型別領域事件載荷（供下游發布／版控訂閱者消費）。"""

    module_id: str
    old_version: str
    new_version: str
    zip_uri: str
    index_uri: str
    sha256: str
    urgency: str
    summary: str
    pruned_versions: tuple[str, ...] = ()


DEV_MODULE_RELEASED_EVENT: Final[EventMetadata[ModuleReleasedEventPayload]] = define_event(
    "dev.module_released",
    ModuleReleasedEventPayload,
    ordered=True,
    description="Emitted in topological order after dev release publishes a module archive and index.json.",
)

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
DEV_CHANGE_ADD_REF: Final[TaskRef[ChangeAddInput, ChangeAddOutput]] = TaskRef(
    task_id="dev.change.add",
    input_type=ChangeAddInput,
    output_type=ChangeAddOutput,
)
DEV_CHANGE_LIST_REF: Final[TaskRef[ChangeListInput, ChangeListOutput]] = TaskRef(
    task_id="dev.change.list",
    input_type=ChangeListInput,
    output_type=ChangeListOutput,
)
DEV_CHANGE_CLEAR_REF: Final[TaskRef[ChangeClearInput, ChangeClearOutput]] = TaskRef(
    task_id="dev.change.clear",
    input_type=ChangeClearInput,
    output_type=ChangeClearOutput,
)
DEV_MANIFEST_SHOW_REF: Final[TaskRef[ManifestShowInput, ManifestShowOutput]] = TaskRef(
    task_id="dev.manifest.show",
    input_type=ManifestShowInput,
    output_type=ManifestShowOutput,
)
DEV_MANIFEST_SET_REF: Final[TaskRef[ManifestSetInput, ManifestUpdateOutput]] = TaskRef(
    task_id="dev.manifest.set",
    input_type=ManifestSetInput,
    output_type=ManifestUpdateOutput,
)
DEV_MANIFEST_DEP_REF: Final[TaskRef[ManifestDepInput, ManifestUpdateOutput]] = TaskRef(
    task_id="dev.manifest.dep",
    input_type=ManifestDepInput,
    output_type=ManifestUpdateOutput,
)
DEV_MANIFEST_PIP_REF: Final[TaskRef[ManifestPipInput, ManifestUpdateOutput]] = TaskRef(
    task_id="dev.manifest.pip",
    input_type=ManifestPipInput,
    output_type=ManifestUpdateOutput,
)
DEV_RELEASE_CHECK_REF: Final[TaskRef[ReleaseCheckInput, ReleaseCheckOutput]] = TaskRef(
    task_id="dev.release_check",
    input_type=ReleaseCheckInput,
    output_type=ReleaseCheckOutput,
)
DEV_BUMP_REF: Final[TaskRef[ReleaseModuleInput, ReleaseModuleOutput]] = TaskRef(
    task_id="dev.bump",
    input_type=ReleaseModuleInput,
    output_type=ReleaseModuleOutput,
)
DEV_INDEX_PATCH_REF: Final[TaskRef[IndexPatchInput, IndexPatchOutput]] = TaskRef(
    task_id="dev.index_patch",
    input_type=IndexPatchInput,
    output_type=IndexPatchOutput,
)

__all__: tuple[str, ...] = (
    "BuildModuleInput",
    "BuildModuleOutput",
    "BuiltModuleRecord",
    "ChangeAddInput",
    "ChangeAddOutput",
    "ChangeClearInput",
    "ChangeClearOutput",
    "ChangeListInput",
    "ChangeListOutput",
    "ChangeRecord",
    "CheckConfig",
    "CheckFinding",
    "CheckIssue",
    "CheckModuleInput",
    "CheckModuleOutput",
    "CheckSeverity",
    "CheckValidatorContribution",
    "CheckValidatorInput",
    "CheckValidatorOutput",
    "CreateModuleInput",
    "CreateModuleOutput",
    "DEV_BUILD_REF",
    "DEV_BUMP_REF",
    "DEV_CHANGE_ADD_REF",
    "DEV_CHANGE_CLEAR_REF",
    "DEV_CHANGE_LIST_REF",
    "DEV_CHECK_REF",
    "DEV_CREATE_REF",
    "DEV_EXTENSION_POINTS",
    "DEV_INDEX_PATCH_REF",
    "DEV_MANIFEST_DEP_REF",
    "DEV_MANIFEST_PIP_REF",
    "DEV_MANIFEST_SET_REF",
    "DEV_MANIFEST_SHOW_REF",
    "DEV_MODULE_RELEASED_EVENT",
    "DEV_RELEASE_CHECK_REF",
    "DEV_TEST_REF",
    "DevConfig",
    "IndexPatchInput",
    "IndexPatchOutput",
    "ManifestDepInput",
    "ManifestPipInput",
    "ManifestSetInput",
    "ManifestShowInput",
    "ManifestShowOutput",
    "ManifestUpdateOutput",
    "ModuleChangesSummary",
    "ModuleCheckReport",
    "ModuleReleaseCheckReport",
    "ModuleReleasedEventPayload",
    "ModuleTestReport",
    "ReleaseCheckInput",
    "ReleaseCheckOutput",
    "ReleaseConfig",
    "ReleaseModuleInput",
    "ReleaseModuleOutput",
    "ReleaseRetentionConfig",
    "ReleasedModuleRecord",
    "TestCaseRecord",
    "TestConfig",
    "TestModuleInput",
    "TestModuleOutput",
)
