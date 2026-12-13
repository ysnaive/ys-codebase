"""Dev 2.0 不可變強型別輸入／輸出 DTO 與 Core 契約編譯 TaskRef。

職責邊界：僅定義純資料結構與人類呈現／退出碼格式化，零 I/O 與零內部核心依賴。
"""

from __future__ import annotations

from dataclasses import dataclass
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
