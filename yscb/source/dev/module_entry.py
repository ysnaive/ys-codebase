"""YS-Codebase 2.0 developer toolchain module entry (pure SDK facade)."""

from __future__ import annotations

from types import MappingProxyType

from core.surface.sdk import (
    DispatchMode,
    HealthCheckInput,
    HealthCheckItem,
    HealthCheckResult,
    Module,
    SecurityTier,
    TaskContext,
    TaskGroup,
    YscbError,
    task,
)

from yscb.dev.sdk import (
    DEV_EXTENSION_POINTS,
    BuildModuleInput,
    BuildModuleOutput,
    ChangeAddInput,
    ChangeAddOutput,
    ChangeClearInput,
    ChangeClearOutput,
    ChangeListInput,
    ChangeListOutput,
    CheckFinding,
    CheckModuleInput,
    CheckModuleOutput,
    CreateModuleInput,
    CreateModuleOutput,
    DevConfig,
    IndexPatchInput,
    IndexPatchOutput,
    ManifestDepInput,
    ManifestPipInput,
    ManifestSetInput,
    ManifestShowInput,
    ManifestShowOutput,
    ManifestUpdateOutput,
    ReleaseCheckInput,
    ReleaseCheckOutput,
    ReleaseModuleInput,
    ReleaseModuleOutput,
    TestModuleInput,
    TestModuleOutput,
)


class ScaffoldGroup(TaskGroup["DevModule"]):
    """模組骨架建立指令群組。"""

    @task(
        cli=("create",),
        summary="Scaffold a new Core 2.0 module under module.source://<name>/",
        usage_pros=("快速建立符合 Core 2.0 規範之新模組骨架（manifest.json v2、module_entry.py、configurable 與 tests）",),
        usage_cons=("目標目錄已存在或使用保留模組名時將拒絕覆寫",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def create(self, req: CreateModuleInput, ctx: TaskContext) -> CreateModuleOutput:
        """於 module.source://<name>/ 建立標準 Core 2.0 模組骨架。"""
        from .dev.scaffold import create_module_scaffold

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
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.SAFE,
    )
    def check(self, req: CheckModuleInput, ctx: TaskContext) -> CheckModuleOutput:
        """執行單一或全量源碼模組之通用靜態與契約合規檢查。"""
        from .dev.checker import DevCheckWarmCache, check_modules

        self.module._sync_vfs_generation(ctx)
        warm_cache = self.module._check_warm_cache
        if not isinstance(warm_cache, DevCheckWarmCache):
            warm_cache = DevCheckWarmCache()
            self.module._check_warm_cache = warm_cache
        return check_modules(
            ctx,
            req,
            py_audit_cache=self.module._py_audit_cache,
            py_stat_memo=self.module._py_stat_memo,
            warm_cache=warm_cache,
        )


class BuildGroup(TaskGroup["DevModule"]):
    """模組契約編譯與確定性打包指令群組。"""

    @task(
        cli=("build",),
        summary="Run pre-build check, compile contracts, and build deterministic @build or --release archive(s)",
        usage_pros=(
            "預設編譯三契約並封裝至 module.build://<mod>/<ver>.build.zip 供本地安裝測試",
            "加掛 --release 時依當前 manifest.json 無副作用重現純淨發布包至 module.release://<mod>/<ver>.zip（絕不異動 manifest.json / index.json / .changes/）",
        ),
        usage_cons=("預設模式清空 .build/<mod>/ 舊檔（--no-clean 保留；--release 模式下永不清空目錄）；絕不修改源碼或隱式執行 pip install",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def build(self, req: BuildModuleInput, ctx: TaskContext) -> BuildModuleOutput:
        """預檢並編譯模組契約，輸出確定性 .build.zip 封包。"""
        from .dev.builder import build_modules

        self.module._sync_vfs_generation(ctx)
        return build_modules(
            ctx,
            req,
            py_audit_cache=self.module._py_audit_cache,
            py_stat_memo=self.module._py_stat_memo,
        )


class TestGroup(TaskGroup["DevModule"]):
    """二層隔離沙盒與三軸軌道測試執行指令群組。"""

    @task(
        cli=("test",),
        summary="Run isolated two-tier sandbox tests and Auto-Contract 2.0 on module(s)",
        usage_pros=(
            "預設自動打包 @build 並於閉包模板沙盒執行日常 Logical + Contract 平行測試（強制 -W error::ResourceWarning）",
            "支援 --e2e / --stress / --perf / --manual / --full / --all-scopes 軌道防火牆、-k 布林表達式篩選（or/and/not/()）、--list 與反零假綠守門",
        ),
        usage_cons=("預設執行前置 dev build 與靜態預檢（可改用 --no-build 或 --no-check）；失敗沙盒將滾動保留至 cache://dev/sandboxes/",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.SAFE,
    )
    def test(self, req: TestModuleInput, ctx: TaskContext) -> TestModuleOutput:
        """執行單一或全量源碼模組之隔離沙盒測試與 Auto-Contract 2.0 驗證。"""
        from .dev.tester import run_tests

        self.module._sync_vfs_generation(ctx)
        return run_tests(
            ctx,
            req,
            py_audit_cache=self.module._py_audit_cache,
            py_stat_memo=self.module._py_stat_memo,
        )


class ChangeGroup(TaskGroup["DevModule"]):
    """開發期宣告式變更集（.changes/*.json）管理指令群組。"""

    @task(
        cli=("change", "add"),
        name="dev.change.add",
        summary="Record a pending change fragment under module.source://<mod>/.changes/",
        usage_pros=("以獨立無衝突碎片檔登記升版幅度（--major/--minor/--patch/--revision）、緊急度與摘要，取代手動改版號",),
        usage_cons=("四個升版旗標互斥必選其一，--summary 不可為空",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def change_add(self, req: ChangeAddInput, ctx: TaskContext) -> ChangeAddOutput:
        """新增開發期變更集碎片。"""
        from .dev.releaser import add_change

        return add_change(ctx, req)

    @task(
        cli=("change", "list"),
        name="dev.change.list",
        summary="List pending changes and preview folded target version(s)",
        usage_pros=("預覽待消費變更集與 dev bump 將折疊計算之目標版號",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.SAFE,
    )
    def change_list(self, req: ChangeListInput, ctx: TaskContext) -> ChangeListOutput:
        """列出待消費變更集。"""
        from .dev.releaser import list_changes

        return list_changes(ctx, req)

    @task(
        cli=("change", "clear"),
        name="dev.change.clear",
        summary="Clear all pending change fragments for a source module",
        usage_cons=("會刪除指定模組 .changes/ 內所有未發布變更碎片",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.GATED,
    )
    def change_clear(self, req: ChangeClearInput, ctx: TaskContext) -> ChangeClearOutput:
        """清空指定模組變更集。"""
        from .dev.releaser import clear_changes

        return clear_changes(ctx, req)


class ManifestGroup(TaskGroup["DevModule"]):
    """受唯讀鎖保護之 manifest.json 結構化穿隧編輯群組。"""

    @task(
        cli=("manifest", "show"),
        name="dev.manifest.show",
        summary="Inspect module.source://<mod>/manifest.json fields",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.SAFE,
    )
    def manifest_show(self, req: ManifestShowInput, ctx: TaskContext) -> ManifestShowOutput:
        """檢視 manifest.json。"""
        from .dev.releaser import show_manifest

        return show_manifest(ctx, req)

    @task(
        cli=("manifest", "set"),
        name="dev.manifest.set",
        summary="Update non-version manifest.json fields through readonly tunnel",
        usage_cons=("嚴禁直接修改 version；版號晉升一律走 dev change add + dev bump",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def manifest_set(self, req: ManifestSetInput, ctx: TaskContext) -> ManifestUpdateOutput:
        """穿隧修改 manifest.json 一般欄位。"""
        from .dev.releaser import set_manifest

        return set_manifest(ctx, req)

    @task(
        cli=("manifest", "dep"),
        name="dev.manifest.dep",
        summary="Add, update, or remove a module dependency in manifest.json",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def manifest_dep(self, req: ManifestDepInput, ctx: TaskContext) -> ManifestUpdateOutput:
        """穿隧修改 manifest.json 模組依賴。"""
        from .dev.releaser import update_manifest_dep

        return update_manifest_dep(ctx, req)

    @task(
        cli=("manifest", "pip"),
        name="dev.manifest.pip",
        summary="Add, update, or remove a pip dependency in manifest.json",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def manifest_pip(self, req: ManifestPipInput, ctx: TaskContext) -> ManifestUpdateOutput:
        """穿隧修改 manifest.json pip 依賴。"""
        from .dev.releaser import update_manifest_pip

        return update_manifest_pip(ctx, req)


class ReleaseGroup(TaskGroup["DevModule"]):
    """純淨發布預檢、發布至 module.release:// 與事後帳本修補群組。"""

    @task(
        cli=("release-check",),
        name="dev.release_check",
        summary="Run static pre-flight checks, changeset validation, and version monotonicity gates",
        usage_pros=("預設執行靜態快檢（dev check + .changes/ + 版號單調性），選配 --with-tests 觸發測試",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.SAFE,
    )
    def release_check(self, req: ReleaseCheckInput, ctx: TaskContext) -> ReleaseCheckOutput:
        """執行發布預檢。"""
        from .dev.releaser import check_releases

        self.module._sync_vfs_generation(ctx)
        return check_releases(
            ctx,
            req,
            py_audit_cache=self.module._py_audit_cache,
            py_stat_memo=self.module._py_stat_memo,
        )

    @task(
        cli=("bump",),
        name="dev.bump",
        summary="Fold changesets, bump manifest version, write release zip & index.json, and emit dev.module_released",
        usage_pros=(
            "依依賴 DAG 順序單次折疊升版、更新 manifest.json 與 index.json、順手產出純淨 <ver>.zip 並發射 DEV_MODULE_RELEASED_EVENT",
            "預設全版本保留不刪檔（可於 config://dev 設定 release.retention 二維視窗），支援 --dry-run 與 --sync-launcher",
        ),
        usage_cons=("屬 [GATED] 授權指令；任一階段失敗自動原子回滾 manifest.json 並保留 .changes/",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.GATED,
    )
    def bump(self, req: ReleaseModuleInput, ctx: TaskContext) -> ReleaseModuleOutput:
        """執行宣告式升版組態更新與發布帳本寫入。"""
        from .dev.releaser import release_modules

        self.module._sync_vfs_generation(ctx)
        return release_modules(
            ctx,
            req,
            py_audit_cache=self.module._py_audit_cache,
            py_stat_memo=self.module._py_stat_memo,
        )

    @task(
        cli=("index-patch",),
        name="dev.index_patch",
        summary="Patch post-release metadata (status, yanked, urgency, summary, dependencies) in module.release://<mod>/index.json",
        usage_cons=("屬 [GATED] 授權指令；透過唯讀穿隧直接更新發布帳本並同步 versions 清單",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.GATED,
    )
    def index_patch(self, req: IndexPatchInput, ctx: TaskContext) -> IndexPatchOutput:
        """穿隧修補發布帳本。"""
        from .dev.releaser import patch_release_index

        return patch_release_index(ctx, req)


class DevModule(Module):
    """YS-Codebase 2.0 官方開發者工具鏈模組（Tier 0，純標準庫與純 SDK 邊界）。"""

    id = "dev"
    description = "YS-Codebase 2.0 developer toolchain module (scaffold, static governance, contract build, isolated test runner, and release pipeline)"
    config_type = DevConfig
    extension_points = DEV_EXTENSION_POINTS
    groups = (ScaffoldGroup, CheckGroup, BuildGroup, TestGroup, ChangeGroup, ManifestGroup, ReleaseGroup)
    group_summaries = MappingProxyType(
        {
            "change": "Declarative module changeset management (add, list, clear)",
            "manifest": "Inspect and update module manifest fields and dependencies (show, set, dep, pip)",
        }
    )

    def __init__(self) -> None:
        super().__init__()
        self._py_audit_cache: dict[tuple[object, ...], tuple[CheckFinding, ...]] = {}
        self._py_stat_memo: dict[tuple[str, str], tuple[int, int, int, str]] = {}
        self._check_warm_cache: object = None
        self._vfs_ref: object = None

    def _sync_vfs_generation(self, ctx: TaskContext) -> None:
        """以強參照追蹤 ScopedVfs 實例生命週期，遇輪換即清空所有 stat/熱檢查快取（零 ABA）。"""
        if self._vfs_ref is not ctx.vfs:
            self._vfs_ref = ctx.vfs
            self._py_stat_memo.clear()
            self._check_warm_cache = None

    @task(
        name="dev.health_check",
        summary="Read-only health probe checking module.source:// for stale auto-generated contract artifacts",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def health_check(self, req: HealthCheckInput, ctx: TaskContext) -> HealthCheckResult:
        """檢查 module.source:// 是否殘留編譯期自動生成之契約檔。"""
        _ = req
        try:
            root_st = ctx.vfs.stat("module.source://")
        except (YscbError, ValueError):
            return HealthCheckResult(status="ok", summary="module.source:// not configured in this workspace.")
        if not root_st.exists or not root_st.is_dir:
            return HealthCheckResult(status="ok", summary="module.source:// not present.")
        stale_hits: list[str] = []
        for mod_uri in ctx.vfs.iter_entries("module.source://", recursive=False):
            st = ctx.vfs.stat(mod_uri)
            if not st.exists or not st.is_dir:
                continue
            mod_name = mod_uri.rel_path.strip("/")
            if not mod_name or mod_name.startswith("."):
                continue
            for rel_c in ("tasks.index.json", "config.schema.json", "contributes/_schema.json"):
                c_st = ctx.vfs.stat(f"module.source://{mod_name}/{rel_c}")
                if c_st.exists:
                    stale_hits.append(f"{mod_name}/{rel_c}")
        if not stale_hits:
            return HealthCheckResult(status="ok", summary="No stale contract artifacts in module.source://.")
        items = tuple(
            HealthCheckItem(
                code="STALE_CONTRACT_ARTIFACT",
                severity="warn",
                message=f"Stale auto-generated contract file found in source: {hit}",
                remediation_cmd="python yscb.py dev check --all --strict",
            )
            for hit in sorted(stale_hits)
        )
        return HealthCheckResult(
            status="warn",
            summary=f"Found {len(stale_hits)} stale contract artifact(s) in module.source://.",
            items=items,
        )
