"""YS-Codebase 2.0 developer toolchain module entry (pure SDK facade)."""

from __future__ import annotations

from core.surface.sdk import (
    DispatchMode,
    Module,
    SecurityTier,
    TaskContext,
    TaskGroup,
    task,
)

from .dev.builder import build_modules
from .dev.models import (
    BuildModuleInput,
    BuildModuleOutput,
    CreateModuleInput,
    CreateModuleOutput,
)
from .dev.scaffold import create_module_scaffold


class ScaffoldGroup(TaskGroup["DevModule"]):
    """模組骨架建立指令群組。"""

    @task(
        cli=("create",),
        summary="Scaffold a new Core 2.0 module under module.source://<name>/",
        usage_pros=("快速建立符合 Core 2.0 規範之新模組骨架（manifest.json v2、module_entry.py、configurable 與 tests）",),
        usage_cons=("目標目錄已存在或使用保留模組名時將拒絕覆寫",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
    )
    def create(self, req: CreateModuleInput, ctx: TaskContext) -> CreateModuleOutput:
        """於 module.source://<name>/ 建立標準 Core 2.0 模組骨架。"""
        return create_module_scaffold(ctx, req)


class BuildGroup(TaskGroup["DevModule"]):
    """模組契約編譯與確定性打包指令群組。"""

    @task(
        cli=("build",),
        summary="Compile module contracts and build deterministic <ver>.build.zip archive(s)",
        usage_pros=(
            "驗證 manifest.json 並將 tasks.index.json / config.schema.json / contributes/_schema.json 編譯封裝至 .build/<mod>/",
            "產出跨平台位元一致之確定性 @build.zip 供本地安裝與測試使用",
        ),
        usage_cons=("預設清空目標 .build/<mod>/ 舊檔（可用 --no-clean 保留）；絕不修改源碼目錄或隱式執行 pip install",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
    )
    def build(self, req: BuildModuleInput, ctx: TaskContext) -> BuildModuleOutput:
        """編譯模組契約並輸出確定性 .build.zip 封包。"""
        return build_modules(ctx, req)


class DevModule(Module):
    """YS-Codebase 2.0 官方開發者工具鏈模組（Tier 0，純標準庫與純 SDK 邊界）。"""

    id = "dev"
    description = "YS-Codebase 2.0 developer toolchain module (scaffold, contract build, and static governance)"
    groups = (ScaffoldGroup, BuildGroup)
