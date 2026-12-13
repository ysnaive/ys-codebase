"""Dev 2.0 不可變強型別輸入／輸出 DTO 與 Core 契約編譯 TaskRef。

職責邊界：僅定義純資料結構與人類呈現／退出碼格式化，零 I/O 與零內部核心依賴。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Annotated, Final, Mapping, Optional

from core.surface.sdk import Arg, Option, TaskRef
from core.surface.sdk.advanced import JsonValue


@dataclass(frozen=True, slots=True)
class CompileContractsRequest:
    """呼叫 core.compile_contracts 系統任務之強型別請求 DTO。"""

    module_id: str
    source_uri: str = ""


@dataclass(frozen=True, slots=True)
class CompileContractsReply:
    """接收 core.compile_contracts 系統任務之強型別回應 DTO。"""

    module_id: str
    version: str
    tier: int
    tasks_index: Mapping[str, JsonValue]
    config_schema: Optional[Mapping[str, JsonValue]] = None
    contributes_schema: Optional[Mapping[str, JsonValue]] = None
    compiled_with: str = "core_subprocess"


CORE_COMPILE_CONTRACTS_REF: Final[TaskRef[CompileContractsRequest, CompileContractsReply]] = TaskRef(
    task_id="core.compile_contracts",
    input_type=CompileContractsRequest,
    output_type=CompileContractsReply,
)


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


@dataclass(frozen=True, slots=True)
class CheckConfig:
    """dev check 宣告式規則組態（支援任意模組檔案級豁免與規則嚴重度覆寫）。"""

    rule_overrides: Mapping[str, Mapping[str, tuple[str, ...]]] = field(default_factory=dict)
    rule_severities: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DevConfig:
    """dev 模組強型別組態（對應 config://dev 與 config.schema.json）。"""

    check: CheckConfig = field(default_factory=CheckConfig)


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
                loc = f" ({issue.file_path}:{issue.line})" if issue.file_path and issue.line > 0 else (
                    f" ({issue.file_path})" if issue.file_path else ""
                )
                lines.append(f"  - [{issue.severity}] [{issue.category}/{issue.rule_id}]{loc} {issue.message}")
        return "\n".join(lines)
