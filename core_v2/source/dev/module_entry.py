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
from .dev.checker import check_modules
from .dev.models import (
    BuildModuleInput,
    BuildModuleOutput,
    CheckModuleInput,
    CheckModuleOutput,
    CreateModuleInput,
    CreateModuleOutput,
    DevConfig,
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


class CheckGroup(TaskGroup["DevModule"]):
    """通用無特例模組靜態憲法與契約合規檢查群組。"""

    @task(
        cli=("check",),
        summary="Run universal static compliance and contract checks on source module(s)",
        usage_pros=(
            "以統一無特例規則驗證 manifest v2、跨模組 SDK 匯入邊界、語法型別品質、宿主隔離與契約可編譯性",
            "支援透過 config://dev 宣告式覆寫 rule_overrides 與 rule_severities，以及 --static-only / --strict",
        ),
        usage_cons=("預設執行 core.compile_contracts 子行程驗證；未安裝 Tier 1 環境時可改用 --static-only",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def check(self, req: CheckModuleInput, ctx: TaskContext) -> CheckModuleOutput:
        """執行單一或全量源碼模組之通用靜態與契約合規檢查。"""
        return check_modules(ctx, req)


class BuildGroup(TaskGroup["DevModule"]):
    """模組契約編譯與確定性打包指令群組。"""

    @task(
        cli=("build",),
        summary="Run pre-build check, compile contracts, and build deterministic <ver>.build.zip archive(s)",
        usage_pros=(
            "預設於打包前預跑靜態合規檢查，並將 tasks.index.json / config.schema.json / contributes/_schema.json 編譯封裝至 .build/<mod>/",
            "產出跨平台位元一致之確定性 @build.zip 供本地安裝與測試使用",
        ),
        usage_cons=("預設清空目標 .build/<mod>/ 舊檔（--no-clean 保留）並執行預檢（--no-check 略過）；絕不修改源碼目錄或隱式執行 pip install",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
    )
    def build(self, req: BuildModuleInput, ctx: TaskContext) -> BuildModuleOutput:
        """預檢並編譯模組契約，輸出確定性 .build.zip 封包。"""
        return build_modules(ctx, req)


class DevModule(Module):
    """YS-Codebase 2.0 官方開發者工具鏈模組（Tier 0，純標準庫與純 SDK 邊界）。"""

    id = "dev"
    description = "YS-Codebase 2.0 developer toolchain module (scaffold, static governance, and contract build)"
    config_type = DevConfig
    groups = (ScaffoldGroup, CheckGroup, BuildGroup)
