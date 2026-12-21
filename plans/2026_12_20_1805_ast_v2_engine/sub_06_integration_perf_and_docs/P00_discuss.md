# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：全場景端到端驗收、外部平權擴充、效能基準與模組文檔收口 (`sub_06_integration_perf_and_docs`)  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：完成 `ast 2.0` 全場景 `S01`～`S08` 端到端 CLI/SDK 驗收、外部語言與 `aw-markdown` 平權擴充驗證、Daemon 熱派發與 `body_only` 效能基準、`contributes/agents-workflow.json`、`README.md` 與艙內整合驗證，推進至 `P06` 後交由開發者於 Windows 原生 NTFS 統一執行人工 UX 驗收。
- **核心目標**：交付 `tests/test_e2e_scenarios_and_extensions.py`、`assets/usage_guide.md`、`contributes/agents-workflow.json` 與 `README.md`，通過全量 `dev check` / `dev test --all-scopes` 與 `verify_repo_meta.py`。
- **既有組件復用與查重 (Reuse Discovery)**：復用 `dev.testing.WorkspaceTestFixture`、`@e2e_test`、`YscbClient` 與 `aw_packaging_mechanism.md` 標準 `HOW_TO_YSCB_MODULES` 插槽契約。
- **邊界排除 (Explicitly Excluded)**：不修改 1.x 主線；不執行 `git push`、`plan archive` 或 `dev release`；本輪止步於 `sub_06 P06` 待 Windows 實機驗收。
- **架構影響範圍**：`core_v2/yscb/source/ast/{README.md,assets/usage_guide.md,contributes/agents-workflow.json,tests/test_e2e_scenarios_and_extensions.py}`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** `ast/contributes/agents-workflow.json` 依 `aw_packaging_mechanism.md` Role C 規範，向 `HOW_TO_YSCB_MODULES` 貢獻 `module://ast/assets/usage_guide.md`，確保未來 `agents-workflow 2.0` 落地即自動納編。
- **[P00:DR-02]** `test_e2e_scenarios_and_extensions.py` 同時驗證外部模組 `parser_task`、`post_parse_tasks`（含 `query_regions` 零觸發鐵律）與 `aw-markdown` 無副檔名方言，實證零語言特例平權。
- **[P00:DR-03]** 執行完 `P06` 自動化全量回歸並產出 `P06_test_plan.md`（狀態 `Passed`，含 Windows 原生 NTFS 驗收指令與 `UX-01`～`UX-03` `Pending`）後停止等待開發者實機驗收，不提前標註 `P07` / `Completed`。

---

## 3. 開放議題與確認紀錄

- 開發者將於 Windows 原生 NTFS 實機執行 `P06_test_plan.md` 所列之 `UX-01`～`UX-03` 驗收指令後，再裁決結案 `sub_06 P07` 與傘計畫收尾。
