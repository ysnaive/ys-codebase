# 交付成果總結與雙層文檔驗收報告 (Walkthrough)

> **建立日期**：2027-01-02  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 變更概述 (Executive Summary)

- **核心交付**：完整落地 `R01`（`core.metadata` 全數項目）與 `R03`（`core.packaging`、根啟動器 `yscb.py`、`scripts/{bootstrap_cabin,ci_release_pipeline}.py` 及 5 支測試套件之全部 `F-01`～`F-18` 項目，不含隸屬 `sub_05` 之 `dev/tests/test_release.py`）：
  1. **`core.metadata` 收斂與強化**：修正 `ConfigStore._config_write_lock` 死分支與逾時契約；刪除 `aggregator.py` 模組級 `__getattr__` 相容殼並於 `test_core_architecture.py` 加裝永久靜態防線；抽離 `config/surface_registry.py`；補齊 `ModuleConfigLayersSnapshot`、`CoreHealthCheckContribution` 與 `extract_validated_health_checks` 門面匯出並接線 `doctor`；統一 JSON Schema 基礎校驗原語、PEP 503/440 解析器、64 層無連結宿主探測與跨平台 `is_control_plane_reserved_path`，並完成多處超長函式階段分解。
  2. **`core.packaging` 正交拆檔與 Mode A 無殼收斂**：自 `installer/models.py` 抽離 443L `installer/zip_guard.py`；移除 `DependencySolver` 無狀態類別殼（改直接匯出純函式 `resolve_install_plan`、`reconcile_installed_dependencies`）、`ImmutableVenvPool.{compute_env_spec,resolve_group_specs}` 靜態殼、三層 `*_robust_rmtree` 轉發殼與單呼叫端內部殼，並同步更新全倉生產與測試呼叫端；聚合 HTTP 限額串流器、無連結備份樹複製（保留 `storage.local` 分歧）、就地同步清理與環境鎖堆疊，修正三處 `O(N^2)` 排序鍵並外提 Win32 錯誤常數。
  3. **根啟動器與維護腳本修復**：`yscb.py` 補齊 `HTTPError`／重導向 `fp` 句柄關閉與 URL `userinfo` 攔截、移除 65 項上層業務旗標硬編碼（`_BOOT_VALUE_PREFIX_FLAGS`）、壓平快速說明與 `_handle_init` 階段並預驗 `--sha256`；`scripts/bootstrap_cabin.py` 以 `succeeded` + `try...finally` 確保任一非零退出必原子回滾 `yscb.config.json`；`scripts/ci_release_pipeline.py` 對齊預發行版號與 `~=`/`^=`/`2.0.*` 約束、改用有界隔離 HTTP 請求與原子 JSON 寫入並刪除死碼。
  4. **測試套件 1:1 歸位與 Windows `MAX_PATH` 修復**：自 `test_packaging_installer.py` 剝離約 2,058L 越界 `metadata.{config,contributes}` 與 `packaging.env` 案例歸還各權威測試檔，清除 `test_surface_cli_e2e_launcher.py` 88 個分拆殘留死匯入，縮短深層沙盒路徑徹底消除 Windows 260 字元路徑上限失敗，並補齊全部 `T-06` 負向與根腳本單元測試。
- **關鍵設計取捨**：嚴守 `yscb.py` 單檔純標準庫（`_try_render_fast_help` 維持內嵌於 `_delegate_to_microkernel` 以符合 `workspace-launcher` 靜態隔離守門）、`OfflinePackageEngine`、`AtomicPackageDeployer` 就地同步探針與 `ImmutableVenvPool` 三層鎖序禁拆紅線；將共用 `build_pure_wheel` 移至 `_unit_helpers.py` 徹底消除跨測試檔私有匯入。
- **驗證成果摘要**：全倉 `dev check --all --strict` 10/10 綠燈、`dev test core -j 2` 167/167 全數通過（`failed=0, errors=0`）、`test_surface_cli_e2e_launcher --all-scopes` 2/2 通過、`test_packaging_installer --all-scopes` 17/17 通過、`core@build` 熱部署與 `ast sync` 完成、`kdb docs check` 48 份託管文檔 0 錯誤 0 警告；`UX-01` 依母計畫 `batch_blueprint.md §3` 豁免跳過。

### 重構前後量化對比表 (Before / After Quantitative Comparison)

| 指標維度 | 重構前 (Before) | 重構後 (After) | 變化幅度 / 成果 |
| :--- | :---: | :---: | :--- |
| 整體變更規模 (`git diff --shortstat`) | 基準線 | 52 檔，+4,524 / -5,620 行 | **淨減 1,096 行**（含新增 `T-06` 與根腳本測試） |
| `installer/models.py` 職責拆分 | 1,109 行（3 正交軸混雜） | `models.py` 616 行 + `zip_guard.py` 443 行 | `models.py` **-44.5%**，正交解耦 |
| `installer/solver.py`（無狀態殼移除） | 829 行（含 `DependencySolver`） | 702 行（純函式匯出） | **-15.3%**（-127 行） |
| `installer/engine.py` / `env/pool.py` | 1,837 行 / 1,048 行 | 1,683 行 / 909 行 | **-8.4%** / **-13.3%** |
| `yscb.py` 業務旗標耦合數 | 65 項上層業務旗標硬編碼 | **0 項**（純啟動器 6 旗標 + 通用規則） | 徹底消除跨模組失步風險 |
| `test_packaging_installer.py` 體積與純度 | 5,466 行（36% 跨子系統越界） | 3,408 行（100% 純 `installer` + `T-06`） | **-37.7%**（-2,058 行） |
| `test_surface_cli_e2e_launcher.py` 死匯入 | 88 個未使用死匯入（965 行） | **0 個**死匯入 + 4 項負向 E2E（864 行） | 淨減 101 行並補足負向覆蓋 |
| `scripts/*` 自動化測試覆蓋 | 0 個行為單元測試 | `bootstrap_cabin` + `ci_release_pipeline` 全路徑與負向測試 | 根維護腳本覆蓋從 0% 升級為自動化守門 |
| Windows `dev test core -j 2` 通過率 | 2 項 `MAX_PATH` 失敗 | **167 / 167（100%）** + E2E 19 / 19 | **failed=0, errors=0** |

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `yscb/source/core/core/foundation/{__init__,observability/__init__,observability/locale}.py` | Modify | 經門面公開 `LOCALE_TOKEN_RE` 供 `metadata.contributes.locale_validator` 複用，消除重複正則 |
| `yscb/source/core/core/metadata/config/surface_registry.py` | New | 抽離自 `manifest.py` 之弱引用旁路表面元資料註冊表 |
| `yscb/source/core/core/metadata/config/{__init__,installed_probe,manifest,matrix,schema_validator,secrets,snapshot}.py` | Modify | 修正 `_config_write_lock` 死分支、補 `ModuleConfigLayersSnapshot`、統一 PEP 503/440 與 64 層無連結探測、分解 Schema 驗證並聚合機密遮罩 |
| `yscb/source/core/core/metadata/contributes/{__init__,aggregator,core_policy,locale_validator,merger,surface_helpers,validator,workspace_builtins}.py` | Modify | 刪 `aggregator.__getattr__`、補 `CoreHealthCheckContribution` 與嚴格 `extract_validated_health_checks`、統一 `is_control_plane_reserved_path` 並完成階段分解 |
| `yscb/source/core/core/packaging/env/{__init__,gc,pool,spec}.py` | Modify | 刪靜態與 `rmtree` 空殼、公開唯讀屬性、聚合鎖／暫存清理骨架、分解 `EnvGarbageCollector.collect`、外提 Win32 錯誤碼 |
| `yscb/source/core/core/packaging/installer/zip_guard.py` | New | 抽離自 `models.py` 之 `O_NOFOLLOW` Inode 與 Zip 串流安全檢驗引擎 |
| `yscb/source/core/core/packaging/installer/{__init__,deployer,engine,models,provider,solver,tx_guard,update_checker}.py` | Modify | 刪 `DependencySolver` 與單行轉發殼、修正 URL 埠號 `CONFIG_INVALID`、聚合 HTTP 串流／備份樹／就地清理、分解多階段編排並消除 `O(N^2)` 排序 |
| `yscb/source/core/core/surface/bootstrap/{contract_compiler,system_groups,system_pkg_ops}.py` | Modify | 同步改呼 `env_resolve_manifest_specs` 並於 `doctor` 改消費強型別 `extract_validated_health_checks` |
| `yscb.py` | Modify | 關閉 `HTTPError`/重導向流與攔截 URL `userinfo`、移除 `_BOOT_VALUE_PREFIX_FLAGS` 上層耦合、分解 `_handle_init`/快速說明、預驗 `--sha256` 並外提 Win32 常數 |
| `scripts/{bootstrap_cabin,ci_release_pipeline}.py` | Modify | `bootstrap_cabin.py` 補齊非零退出原子回滾；`ci_release_pipeline.py` 對齊預發行與 PEP 440 約束、有界隔離 HTTP、刪死碼並改原子寫入 |
| `yscb/source/core/tests/{_unit_helpers,test_core_architecture,test_launcher_audit,test_metadata_config,test_metadata_contributes,test_packaging_env,test_packaging_installer,test_surface_bootstrap,test_surface_cli_e2e_bootstrap,test_surface_cli_e2e_launcher,test_surface_cli_e2e_obs,test_unplug}.py` | Modify | 1:1 測試歸位、Windows `MAX_PATH` 短路徑修復、清除死匯入與跨檔私有匯入、加裝 `__getattr__` 守門並補齊 `T-06` 負向與根腳本測試 |
| `docs/core/{metadata,packaging}.md` | Modify | 同步 `surface_registry.py`、`extract_validated_health_checks`、`zip_guard.py`、`env_resolve_manifest_specs` 與純函式求解器 |

---

## 3. 雙層文檔對齊與品質審查 (Two-Tier Doc Alignment & Quality Audit)

| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (`docs/` 模組／專題手冊)** | `docs/core/metadata.md`、`docs/core/packaging.md`（已實讀確認 `docs/core/README.md` 與 `docs/core/reference.md` 免更） | 已更新 | 架構圖、模組拆分檔案與公開契約已對齊最終實作，`kdb docs check` 48 檔 0 錯誤 0 警告 |
| **中觀 (`DESIGN_NOTES.md`)** | `docs/core/DESIGN_NOTES.md` | 免更 | 本次重構 100% 沿用既定防線（單檔啟動器、三層鎖序、就地同步降級），無新增反直覺架構妥協 |
| **微觀 (Docstrings)** | 所有異動之 `metadata/`、`packaging/`、`yscb.py` 與 `scripts/` 源碼檔 | 已更新 | 公開與跨檔輔助函式皆補齊精簡 Docstring 與 Why-Driven 註解，零工單或審計編號殘留 |

- [x] **代碼清理與品質守門**：零死代碼、零除錯輸出、零敷衍修補，且生產註解／Docstring 零 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號殘留。
- [x] **驗證與雙層文檔對齊**：自動化測試全量通過無放寬斷言，`docs/` 與公開介面 Docstrings 已對齊實作現況。

---

## 4. 推薦 Commit 訊息 (Conventional Commit Format)

```text
refactor(core): purify metadata, packaging, launcher, and root scripts in Mode A
```
