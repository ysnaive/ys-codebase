# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：Dev 2.0 Test 引擎與 TestFixture 工具集 (`sub_03_dev_test_v2_engine_and_fixtures`)  
> 建立日期：2026-12-13  
> 所屬主計畫：2026_12_13_1140_core_v2_dev_toolchain_umbrella  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：開發正式的 Test / TestFixture 工具集，規劃分三步驟推進：① 核心業務功能開發（含沙盒、E2E、蒐集 Case、平行運行等），排除所有實際測試；② `dev` 本身測試上行；③ `core` 測試移植並正式除役過渡測試檔案。對標 `YsLib.NET` 成熟測試宣告架構，謹慎控管日常跑測與邊界全量。
- **核心目標**：
  1. 在 `core_v2/source/dev/` 建立純 Python 3.11+ 標準庫 (`unittest`) 之 `dev.testing` TestFixture 工具集與 `dev test` 2.0 核心引擎，淘汰 1.x 的 `mark_passed()` 與 `scripts/hook.*.py`。
  2. 吸收 `YsLib.NET` 三軸正交宣告架構（種類/`Explicit` 軌道防火牆、環境能力聯集門禁 `TestRequirementGate`、順序無關分層超時）與反零執行假綠守門。
  3. 落地二層沙盒（層級 1 閉包模板工作台 + 層級 2 Clean-Room 空白 E2E）、Auto-Contract 2.0 與兩段式平行／串行 Worker 子行程執行器。
  4. 補齊 Core 2.0 最小統一橋接：將 `YSCB_TEST_SANDBOX` 正式納入 `PUBLIC_ENV_ALLOWLIST`（雙相容 `_YSCB_TEST_SANDBOX`），使純下游模組可零特例透過 `ctx.run_process` 標記測試子行程。
- **既有組件復用與查重 (Reuse Discovery)**：
  - 復用 `core_v2/source/dev/dev/discovery.py`（`discover_source_modules`）與 `builder.py`（`_build_single_module` 產出 `@build.zip`）。
  - 復用 `core_v2/source/dev/dev/models.py` 的 `DevConfig`（新增可選 `test: TestConfig`，完全向下相容既有 `check: CheckConfig`）。
  - 復用 Core 2.0 `TaskContext.run_process`（`ManagedProcessTree` 跨平台行程樹超時回收）、`ScopedVfs`、`YscbClient.local` 與 `PUBLIC_ENV_ALLOWLIST`。
- **邊界排除 (Explicitly Excluded)**：
  - **本子計畫（步驟 1）不撰寫或移植任何 `dev` 或 `core` 實際測試檔**（`dev` 測試上行歸 `sub_04`；`core` 測試移植與除役 `core_v2/tests/` 歸 `sub_05`），本階段以 `dev check`、`dev build` 與 Core `gate0` 驗證合規與契約可編譯性。
  - 不實作 Tier 1 共享唯讀 `.venv` 實體掛接（僅保留 `TestRequirement.VENV` 探針介面，待 Wave 2 移植 `ast` 時實戰落地）。
  - 不實作遠端 CI YAML 格式與 `dev release / bump-*`（歸 `sub_06`）；不修改 1.x 主線 (`ys_codebase/source/**`) 與 `docs/**`。
- **架構影響範圍**：
  - `core_v2/source/core/`（最小公開環境鍵修補：`primitives.py`、`proc.py`、`factory.py`、`entrypoint.py`、`update_checker.py`、`worker_entry.py`；同步 `core_v2/tests/test_gate0.py` 若涉及白名單斷言）。
  - `core_v2/source/dev/`（新增 `dev/testing/` 工具包、`dev/sandbox_provisioner.py`、`dev/tester.py`；更新 `dev/models.py`、`module_entry.py`、`configurable/config.project.json.tmpl`）。
  - `core_v2/sub_module_design/dev/dev.md`（同步 Stage 3 測試框架設計狀態）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01] 三步驟子計畫拆解與步驟 1 零測試檔邊界**：將 Test/TestFixture 演進拆為 `sub_03`（核心業務與工具集）、`sub_04`（`dev` 測試上行自舉）、`sub_05`（`core` 測試移植並除役過渡檔）。`sub_03` 排除所有實測撰寫與移植，僅透過靜態守門與契約編譯驗收。
- **[P00:DR-02] 沿用 1.x 匯入風格 (`from dev.testing import ...`)**：下游測試檔統一透過 `from dev.testing import ...` 取得三軸裝飾器、三層基類與斷言／壓測工具，兼顧 IDE 靜態補全與 1.x 測試遷移零心智摩擦。
- **[P00:DR-03] 對標 `YsLib.NET` 三軸正交宣告架構與日常/邊界防火牆**：
  - 軸 1（種類與 `Explicit`）：`Logical` + `Contract` 為日常預設平行軌道；`@e2e_test`、`@stress_test`、`@perf_test`、`@manual_test` 均標記 `Explicit=True` 預設排除，且 `Stress` / `Performance` / `Manual` 自動鎖串行。
  - 軸 2（環境能力門禁）：`@requires(TestRequirement.*)` 沿類別 MRO 與方法覆寫鏈取聯集 (`|=`)；`TestRequirementGate` 對純 `Logical` 宣告重型環境需求觸發架構衝突 FAIL，對環境缺能力（離線/無 Symlink 權限/非目標 OS）觸發優雅 SKIP；獨佔能力自動鎖串行且與裝飾器順序無關。
  - 軸 3（分層超時優先級鏈）：方法 `@test_timeout` > 方法 `@stress_test` > 類別 `@test_timeout` > 類別 `@stress_test` > 基類 `default_timeout_ms`（30,000ms），`@test_timeout(0)` 可停用超時且不受外層覆寫。
- **[P00:DR-04] 三層測試基類與強制 `dev test` 派發守門**：提供 `LogicalTestFixture`（無工作台沙盒、僅輕量 `temp_dir`）、`WorkspaceTestFixture`（層級 1 閉包模板 + `@build.zip` 工作台沙盒）、`CleanRoomTestFixture`（層級 2 100% 空白目錄 E2E）。三層基類皆一律強制要求由 `dev test` Worker 派發上下文啟動，禁止裸跑繞過 Core 守門。
- **[P00:DR-05] Core 2.0 統一公開 `YSCB_TEST_SANDBOX`（零特例修補）**：將 `YSCB_TEST_SANDBOX` 納入 `PUBLIC_ENV_ALLOWLIST` 並於 Core 各讀取點雙相容舊鍵 `_YSCB_TEST_SANDBOX`；`_YSCB_*` 私有鍵於 `ctx.run_process` 維持 100% 封鎖零破口。非 `--network` 軌道預設對 Worker 注入 `YSCB_TEST_SANDBOX=1` 與 `YSCB_OFFLINE=1`。
- **[P00:DR-06] 檔案級兩段平行/串行 Worker 協定與輸出節流**：每受測模組建 1 份 `_template_<mod>/`（閉包為 `core` + `dependencies` + 宿主已安裝之 `optional` + 受測 `@build.zip`）；先跑輕量 Discovery 子行程解析三軸元資料，再分 Parallel Phase（`ThreadPoolExecutor` + `ctx.run_process`，僅含 `WorkspaceTestFixture`/Auto-Contract 之檔才複製模板）與 Serial Phase（`Stress`/`Performance`/`@non_parallelizable`）；Worker 全程啟用 `-X utf8 -B -W error::ResourceWarning` + `sys.unraisablehook` + 結構化 JSON 回報；完整日誌寫入 `cache://dev/test-logs/<target>_latest.log`，終端極簡摘要；歷史失敗沙盒滾動保留 3 份、`--all` 全綠清空；啟用反零執行假綠守門（與 `--perf` 0-skip 守門）。
- **[P00:DR-07] 統一無特例靜態合規與 `config://dev` 宣告豁免**：主行程調度代碼零規則豁免；`dev/testing/` 子行程測試工具集絕不在 `checker.py` 硬編碼特例，改於 `config://dev` `check.rule_overrides` 精準宣告檔案級豁免（與 `core` 遵循同一治理機制）。

---

## 3. 開放議題與確認紀錄

- 所有核心架構議題（三步驟切分、匯入路徑、YsLib 三軸對標與日常/全量軌道、三層基類強制守門、Core `YSCB_TEST_SANDBOX` 橋接、Worker 平行協定與 `dev/testing/` 豁免機制）均已於討論中 100% 確認定案，無開放阻塞項。
