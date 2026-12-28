# 實作任務清單與偏差紀錄 (Implementation Tasks & Deviations)

> **建立日期**：2026-12-28  
> **計畫帳本**：[plan.md](./plan.md)  

> **實作與品質紅線**：嚴守 `CodeQualityStandards.md`（`D1~D5` 品質基準、嚴禁靜默吞錯與敷衍修補、嚴禁於生產註解或 Docstring 殘留 `FR-XX`/`EC-XX`/`DR-XX` 等工單編號）；每完成一項即刻勾選 `- [x]`。

---

## 1. 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `agents-workflow` Stage 2 嚴格 YAML 純量／`description` 硬閘門、單元測試、標準文件更新與 17 個 `agents-workflow` 技能修復及槽位下沉
- [x] **TASK-02**：完成 `agents-workflow-coding` 7 技能與參考檔之 `C-01`/`C-02`、方案 A 重標、B-Strict 壓縮、`code-audit` 契約與消融修復
- [x] **TASK-03**：完成 `dev`/`gdrive-workspace`/`knowledge-db`/`vscode-support`/`gcp-support` 生態技能與模組注入片段修復（含高風險確認卡與 TOC）
- [x] **TASK-04**：完成專案層 7 個 `dev-mod-*` 整併為 `dev-mod-guardrails` 樞紐＋7 參考檔、修復 `release-modules` 與 `snippets/`
- [x] **TASK-05**：執行 `@build` 熱部署、`aw compile && aw release`、全量回歸測試與 30 技能嚴格 YAML／預算／常駐載荷復測
- [x] **TASK-DOC**：同步更新 `frontmatter.py`／`compiler.py` Docstrings 與不變量註解（中觀 `docs/` 留待 `kdb.sync-docs` 對齊）

---

## 2. 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式與同步狀態 |
| :--- | :---: | :--- | :--- |
| - | Minor | 無偏差 | - |
