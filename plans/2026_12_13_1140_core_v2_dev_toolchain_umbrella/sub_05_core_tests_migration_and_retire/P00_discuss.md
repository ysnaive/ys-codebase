# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Core 2.0 測試套件全面拆細遷入 `core/tests/`、修復 `TODO-38` 與除役 `core_v2/tests/` (`sub_05_core_tests_migration_and_retire`)  
> 建立日期：2026-12-19  
> 所屬主計畫：`2026_12_13_1140_core_v2_dev_toolchain_umbrella`  
> 狀態：Confirmed  
> 模型：Gemini Helium (XHigh)  

> 計畫類型：Refactor  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：開立 `sub_05`（`core` 既有測試移植至 `core_v2/source/core/tests/` 並除役 `core_v2/tests/` 與 `verify_execution_live.py`）並直接 `/auto`；全面拆細成 `test_*` 方法、維持 `-B` 單模、淘汰過渡期 `audit_self_test_ast` 與 `dev check` 重疊規則、暫留極簡 `core_v2/verify_repo_meta.py`、依賴沙盒複製略過 `tests/`、先修掉 `TODO-38`（`LogRotator` Windows 並發競態）、採單一 `sub_05`。
- **核心目標**：
  1. 修復 `TODO-38`（`core_v2/source/core/core/foundation/observability.py` `LogRotator` Windows 跨進程並發輪替競態）。
  2. 更新 `dev/sandbox_provisioner.py` 於複製**依賴模組**時略過 `tests/` 子目錄（避免 `core/tests/` 39K 行拖慢全生態系下游模組 `dev test`）。
  3. 將 `core_v2/tests/` 下全部 `core` 測試與 Core 專屬契約拆細為 `dev.testing` 基類之細粒度 `test_*` 方法，依子系統 1:1 歸戶遷入 `core_v2/source/core/tests/`，通過 `dev test core`（含 `--all-scopes`）。
  4. 淘汰 `audit_self_test_ast()` 與 `dev check core` 重疊規則；將跨出 `source/core/` 的兩段檢查（`sub_module_design/` 活規格 1:1 對齊與 `yscb.py` pure-stdlib 檢查）精簡抽出為 `core_v2/verify_repo_meta.py`；正式除役 `core_v2/tests/` 與 `core_v2/verify_execution_live.py`。
- **既有組件復用與查重 (Reuse Discovery)**：全面復用 `sub_03`/`sub_04` 已完成之 `dev.testing`（`LogicalTestFixture`/`WorkspaceTestFixture`/`CleanRoomTestFixture`、三軸裝飾器、斷言庫）與 `dev test 2.0` 執行引擎，以及既有 `core_v2/tests/{_boot,_harness}.py` 共享輔助。
- **邊界排除 (Explicitly Excluded)**：
  - 不實作 `dev test --optimize`（維持 `-B` 單模）。
  - 不調整 `core` 正式功能 API 或 `core.surface.sdk`（53+38 符號不變）；除 `TODO-38` 最小修復外不更動 `core` 業務邏輯。
  - 不修改 1.x 主線（`ys_codebase/source/**`、`docs/**`）。
  - 不處理 `sub_06` 範圍（`dev bump-*` / `release*` 與 `dev.md` 升格 Active Living Spec）。
- **架構影響範圍**：`core_v2/source/core/tests/`（新建）、`core_v2/source/core/core/foundation/observability.py`（`TODO-38`）、`core_v2/source/dev/dev/sandbox_provisioner.py`、`core_v2/verify_repo_meta.py`（新建）、`core_v2/tests/`（除役）與 `core_v2/verify_execution_live.py`（除役）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** **全面拆細為 `test_*` 方法**：所有 9 支舊套件（函式制 `_verify_*` / `run_*`）皆拆細為具名 `dev.testing` 測試類別與獨立 `test_*` 方法（嚴禁直繼 `unittest.TestCase`），完整保留原有正負斷言且零邏輯遺失。
- **[P00:DR-02]** **維持 `-B` 單模**：本計畫不新增 `dev test --optimize` 旗標，延後視需要另議。
- **[P00:DR-03]** **過渡期與長期資產三分流**：① 淘汰 `audit_self_test_ast()` 與 `dev check core` 已涵蓋之 AST 重疊規則；② 拆細遷入 `core_v2/source/core/tests/`：`foundation_fs`、`vfs_storage_space`、`metadata_packaging`、`surface_sdk`、`surface_cli_e2e`、`runtime_daemon`、`unplug`、`rc_e2e` 與 Core 專屬契約（內部 DAG 白名單、執行期 `type_hints`/arity、零 `SyntaxWarning`、`ctypes.argtypes`、`contribute` 同步規則）；③ 暫留極簡 `core_v2/verify_repo_meta.py` 承接 `sub_module_design/` 活規格 1:1 對齊（註記於 2.0 落地 / `sub_06` 後退場）與 `yscb.py` pure-stdlib 檢查（長期保留）。
- **[P00:DR-04]** **依賴沙盒複製略過 `tests/`**：`sandbox_provisioner.py` `copy_vfs_tree` 支援 `skip_tests: bool = False`，僅在複製依賴模組（`module://<dep>`）時設為 `True`，避免 `core/tests/` 放大所有下游模組沙盒複製耗時。
- **[P00:DR-05]** **前置修復 `TODO-38`**：於跑測 `dev test core` 前先修復 `LogRotator` Windows 跨進程並發輪替競態（遵守 `Honest-but-Buggy` 基線，以輕量標準庫跨進程原子寫入/互斥或安全重試根治，禁放寬測試斷言）。
- **[P00:DR-06]** **單一 `sub_05` 完成遷移與除役**：一次性完成遷移、驗證、`core_v2/tests/` 與 `core_v2/verify_execution_live.py` 除役。

---

## 3. 開放議題與確認紀錄

- 開發者已於 2026-12-19 逐項拍板上述 6 項決策並指示直接 `/auto` 推進。
