# 需求討論與共識紀錄 (Discuss)

> 功能名稱：sub_07_aw_assets_content_hydration  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 模板版本：v1.3  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：於 v1 vs v2 三軸對照審計確認軸 B（6 規範 + 16 模板）與軸 C（21 顆技能與參考手冊）僅留 8%～33% 骨架後，立項 `sub_07` 完整回填 v1 實戰血肉，確保 2.0 行為紀律與操作深度無退化。
- **核心目標**：以 2.0 漸進式揭露（精簡 `SKILL.md <= 120L` + 紮實 `references/`）、嚴格領域解耦（`agents-workflow` 零軟體偏見 + `agents-workflow-coding` 跨模組掛載）與零 1.x 雜質標準，補齊全部 6 份規範、16 份模板（含 `umbrella_overview.tmpl.md`）與 21 顆技能／參考手冊，通過 5 模組 `dev check --all --strict` 0 錯 0 警告與 4 宿主全量測試。
- **邊界排除**：不更動 1.x 主線、`.vscode/settings.json` 及使用者工作區內未納入本計畫之 `core_v2/_meta/sub_module_design/knowledge-db/`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **DR-01**：附掛為 `agents_workflow_v2` 傘計畫之 `sub_07`，嚴守 2.0 漸進式揭露與 0 孤兒參考檔紅線。
- **DR-02**：恢復 `CodeQualityStandards.md` 正典 v1 `D1~D5` / `S1~S6` 分類編號，恢復 `AgentsStandards.md` 模型紀錄鐵律與 4 大反模式，補回 `umbrella_overview.tmpl.md` 及 `code-optimizer`/`skill-optimizer`/`test-optimizer`/`auto` 完整參考手冊。
- **DR-03**：本子計畫完工後停於 `P06` 呈交開發者於 Windows 原生 NTFS 環境執行 `sub_06` + `sub_07` 統一總驗收。

---

## 3. 開放議題與確認紀錄

- [x] 已獲開發者核准 `sub_07` 範疇與 Windows 統一總驗收節奏。
