# 成果展示與結案報告 (Walkthrough)

> 功能名稱：sub_20_research_3step_testing_taxonomy_and_toggle  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：
  1. **`aw.research` 3 步實質產物收斂**：移除無獨立產物區隔的 `scout`/`dive`/`verify` 軟停靠步階，收斂為 1:1 對應 `RXX` 三節自由正文之 `aw.research-frame`（`§1`）→ `aw.research-analyze`（`§2`，涵蓋廣域盤點→深度剖析→反向反詰心法與領域插槽）→ `aw.research-conclude`（`§3` + `WAITING_APPROVAL`），同時保留 `PlanGateRequest.prior_state` 供 `kdb.sync-docs` 使用。
  2. **`P02` 五類任務測試策略歸類與測試提示詞精準修正**：於 `standards-testing/SKILL.md` 建立 5 類 MECE 任務測試歸類表與 3 步正向補測流程；`P02` / `PXX-YY_auto` 模板新增 1 行必填「測試策略歸類」；移除 `P06_test_plan.tmpl.md` 機檢捷徑劇透並區分 `FT/ET`（新/改測試方法）與 `RT`（子系統回歸）；`code_auto_fastpath.md` 拆分「3. 源碼實作」與「4. 補寫新測試與子系統回歸」並禁止批次 A 預讀 `P06` 模板。
  3. **`AwCodingConfig.testing`（`"on"` / `"off"`）開關與編譯期／執行期閉環**：新增 `AwCodingConfig.testing` 組態；當設為 `"off"` 時，透過編譯期 `@{if.begin}` + `live_skills` 固定點自動裁剪 `standards-testing`、`test-audit`、`workflow-code-perf-loop` 及 `code_perf_*.md`（4 宿主 0 Error / 0 Warning），`plan_engine` 動態過濾已裁剪技能，`run_gate_p06` 切換為人工／UX 驗收模式，`run_gate_perf_preflight` 以 `TESTING_DISABLED` 攔截；同步修復 `releaser.py` 退休 `entry_inject` 檔被納入 readonly 導致 `target remove` 寫回被拒之邊界缺陷。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/agents-workflow/contributes/agents-workflow.json` | Modify | `aw.research` 收斂為 3 步（`frame -> analyze -> conclude`） |
| `core_v2/yscb/source/agents-workflow/module_entry.py` | Modify | 改註冊 `check_research_analyze`，移除 `scout`/`dive`/`verify` 任務 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/builtins_plan_hooks.py` | Modify | 實作 `run_check_research_analyze`（驗 `§2`），移除舊軟停靠輔助 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/plan_engine.py` | Modify | 對齊 3 步檔案對應並新增 `_filter_live_skill_hints` 過濾編譯裁剪技能 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/releaser.py` | Modify | 排除退休 `entry_inject` 檔進入 `extra_ro_uris`，修復 `target remove` 軟卸載 |
| `core_v2/yscb/source/agents-workflow/assets/**` | Modify | 更新 `RXX`、`workflow-research`、`plan/references/research.md`、`skill-audit`、`workflow-recipes.md` |
| `core_v2/yscb/source/agents-workflow-coding/sdk.py` | Modify | `AwCodingConfig` 新增 `testing: Literal["on", "off"] = "on"` |
| `core_v2/yscb/source/agents-workflow-coding/agents_workflow_coding/gates.py` | Modify | 依 `_is_testing_enabled(ctx)` 分流 `run_gate_p04`/`run_gate_p06`/`run_gate_perf_preflight` |
| `core_v2/yscb/source/agents-workflow-coding/contributes/agents-workflow.json` | Modify | 全量 `testing="off"` `@{if.begin}`/`@{if.else}` 守門與 `how-to-config` 自動探勘指引 |
| `core_v2/yscb/source/agents-workflow-coding/assets/**` | Modify | 5 類測試歸類表、3 步正向補測、`P02`/`P06`/`PXX-YY_auto`/`code_auto_fastpath` 修正與 3 技能 + 3 參考條件裁剪 |
| `core_v2/yscb/source/knowledge-db/contributes/agents-workflow.json` | Modify | `RESEARCH_DOMAIN_GUIDES` 對齊 `aw.research-analyze` |
| `core_v2/yscb/source/agents-workflow/tests/**` & `agents-workflow-coding/tests/**` | Modify | 更新 3 步測試並新增 4 宿主 `testing="off"` 編譯裁剪與門禁 E2E 測試 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：孤立 ext4 全量驗證 **100% PASS**（0 fail / 0 ResourceWarning）：`dev check --all --strict` 6/6 PASS、`verify_repo_meta.py` 2/2 PASS、`aw compile` 91 artifacts / 27 skills / 0 warnings、`agents-workflow` 35/35 PASS、`agents-workflow-coding` 9/9 PASS、`knowledge-db` 28/28 PASS。
- **實機 UX / 人工驗證**：`[跳過/免測]`（開發者確認免測結案，直接進 `sub_06` Round 5 實測）。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 免更（1.x 主線零觸碰紅線） | `core_v2/` 艙內演進待總遷移再統一入主線日誌 |
| **中觀 (Meso)** | `docs/<Category>/README.md` | 免更（1.x 主線零觸碰紅線） | 艙內活規格經 `verify_repo_meta.py` 1:1 驗證 0 漂移 |
| **中觀 (Meso)** | `core_v2/yscb/source/agents-workflow*/assets/**` | 已完成 | 技能、模板與參考手冊與 3 步研究流、`testing` 開關 100% 同步 |
| **中觀 (Meso)** | `docs/<Category>/DESIGN_NOTES.md` | 免更 | 無須新增反直覺設計妥協 |
| **微觀 (Micro)** | `sdk.py` / `gates.py` / `builtins_plan_hooks.py` / `plan_engine.py` | 已完成 | Public API、欄位與函式註解與契約對齊 |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack。
- [x] **測試完整覆蓋**：所有單元測試與整合測試 100% 通過，無跳過或被破壞之斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
feat(agents-workflow): converge aw.research to 3 steps, add P02 testing taxonomy and testing on/off toggle (sub_20)
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：實機執行 `python yscb.py agents-workflow plan verify sub_20_research_3step_testing_taxonomy_and_toggle` 驗證 100% Passed。
