# 需求釐清與邊界討論 (Discussion & Decisions)

> 功能名稱：sub_04_aw_base_assets_and_e2e  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

`sub_01`～`sub_03` 已完成 `agents-workflow` (`aw 2.0`) 全套微內核引擎。本子計畫負責落地所有徹底去領域化之基座資產（5 份中央規範、7 份 `*.tmpl.md` 模板、18 顆通用技能及其參考檔、17 個擴充插槽與 4 宿主詞彙包對齊），並執行多宿主編譯物化與基座 Plan E2E 驗證。

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** 嚴格對齊 `aw_module_partition.md` 落地 5 規範、7 模板、18 技能與 17 插槽，100% 採用 2.0 `@{fn}(...)` 巨集語法，零 1.x 巨集殘留、零 `server` 舊命令、零全域 `project://CHANGELOG.md` 強制要求。
- **[P00:DR-02]** 校準 `aw.r02_evidence`、`aw.r03_analyze`、`aw.r04_challenge` 節點 ID 與 `aw_module_partition.md` / `aw_coding.md` 100% 一致，確保 `sub_05` `code.research` `wires` 零落差銜接。
- **[P00:DR-03]** 所有 `references/*.md` 皆須於所屬 `SKILL.md` 內具顯式相對連結，達成 4 宿主全量編譯 0 `ERROR` 與 0 孤兒 `WARN`。

## 3. 開放議題與確認紀錄

- [x] 已依母傘 `2026_12_21_0950_agents_workflow_v2` 核定規格與批次連續推進授權定案，無未決開放議題。
