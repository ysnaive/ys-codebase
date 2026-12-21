# 成果展示與結案報告 (Walkthrough)

> 功能名稱：sub_09_aw_task_macro_and_ux_polish  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **編譯期 `@{task}` 巨集與 `cli_prefix: "auto"` 自動入口解算**：於 `agents-workflow` 2.0 實作第 9 顆內建 Stage 2 巨集 `@{task}("<module.task_id>", detail="cmd|usage|brief|full", alias=True)`，單次編譯快取各已安裝模組之 `module://<mod>/tasks.index.json`（並透過 `DonorCompileOverlay.donor_tasks_index` 支援未安裝 donor 模組 `dev check` 驗證），零新增 `core` 內部依賴；依 `yscb.host://` 相對 `project://` POSIX `relpath` 自動推算可移植入口前綴（平坦 `python yscb.py`、巢狀 `python core_v2/yscb.py`、父層 `python ../yscb.py` 與跨磁碟安全回退），並提供 `AwConfig.cli_prefix` 顯式覆寫與編譯期靜態防斷鏈守門。
- **100% 資產遷移與盲眼審計清零**：結合唯讀審計子代理全面掃描 `agents-workflow` 與 `agents-workflow-coding` 全數 68 份資產與 `contributes/agents-workflow.json`，補齊全數 114 處 `core.*`/`agents-workflow.*`、3 處 `@{if.begin}(module="dev")` 守門之 `dev.*` 與 3 處 `const` 插槽注入遷移，使全部關鍵指令自動展開正確入口與 `--model` 參數，達成零漏遷。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/sdk.py` | Modify | `AwConfig` 新增 `cli_prefix: str = "auto"` |
| `core_v2/yscb/source/agents-workflow/agents_workflow/builtins_macros.py` | Modify | 新增 `tasks_index_cache` / `cli_prefix_cache` / `donor_tasks_index`、`_resolve_cli_prefix`、`_load_module_tasks_index` 與 `eval_macro_task`（4 檔渲染與靜態防斷鏈） |
| `core_v2/yscb/source/agents-workflow/agents_workflow/compiler.py` | Modify | `DonorCompileOverlay` 增 `donor_tasks_index`、`_dispatch_macro_batch` 與 `BuiltinMacroContext` 接入 `macro_task` |
| `core_v2/yscb/source/agents-workflow/agents_workflow/dev_validator.py` | Modify | 透傳 `core.compile_contracts` 之 `donor_tasks_index` 至乾編譯 |
| `core_v2/yscb/source/agents-workflow/module_entry.py` | Modify | 註冊 `@task(name="macro_task")` |
| `core_v2/yscb/source/agents-workflow/contributes/agents-workflow.json` | Modify | 宣告第 9 顆內建巨集 `macros.task` |
| `core_v2/yscb/source/agents-workflow/assets/{skills,standards,templates}/**` | Modify | 全量遷移硬編碼 CLI 至 `@{task}`（含 `dev.*` 條件編譯守門、9 巨集標準文檔與漸進腳手架提示） |
| `core_v2/yscb/source/agents-workflow-coding/assets/**` & `contributes/agents-workflow.json` | Modify | 全量遷移參考手冊、技能、模板與 `const` 插槽注入至 `@{task}` |
| `core_v2/yscb/source/agents-workflow/tests/test_foundation_and_markdown.py` | Modify | 新增 `test_macro_task_four_details_cli_prefix_and_static_guards`（4 檔、4 地形、5 類防斷鏈、donor 透傳） |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試與合約守門**：
  - 盲眼子代理全掃 68 份資產並複核殘留：0 處可執行硬編碼 CLI 漏遷
  - `dev check --all --strict`：**5/5 模組 PASS**（`agents-workflow`、`agents-workflow-coding`、`ast`、`core`、`dev` 皆 `fails=0, warns=0`）
  - `dev test agents-workflow --no-build --no-check -j 1 -k test_macro_task_four_details_cli_prefix_and_static_guards`：**1/1 PASS**（`0 ResourceWarning`）
  - `aw compile`：PASS（`targets=antigravity, artifacts=69, skills=21, warnings=0`）；`aw list macros`：9/9；`aw release`：PASS；`verify_repo_meta.py`：2/2 PASS；`Daemon: offline`
- **實機 UX / 人工驗證**：`UX-01` 依開發者授權標記為 `[跳過/免測]`。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 免更（零觸碰 1.x 主線邊界） | `core_v2/` 2.0 艙內開發不異動根目錄 1.x `CHANGELOG.md` |
| **中觀 (Meso)** | `docs/` | 免更（零觸碰 1.x 主線邊界） | 1.x `docs/` 維持凍結，待總遷移時統一晉升 |
| **中觀 (Meso)** | `core_v2/yscb/source/agents-workflow/assets/standards/YscbSkillDesignToolStandards.md` | 已同步 | 更新 9 巨集規格、`@{task}` 四檔用法與 `cli_prefix: "auto"` |
| **中觀 (Meso)** | `DESIGN_NOTES.md` | 免更 | 無反直覺設計妥協（純公開 `tasks.index.json` 資料契約讀取） |
| **微觀 (Micro)** | 源碼 Public API / 函式註解 | 已同步 | `sdk.py`、`builtins_macros.py`、`compiler.py`、`module_entry.py` Docstrings 完整對齊 |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack。
- [x] **測試完整覆蓋**：新增單元測試與 5 模組嚴格合約／編譯／發布守門 100% 通過。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(agents-workflow): add @{task} macro with auto cli_prefix and migrate all workflow assets (close sub_08 & sub_09)
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、盲眼審計、SOP 審查與驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify <plan_name>` 驗證 100% Passed。
