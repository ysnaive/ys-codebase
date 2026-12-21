---
name: documentation
description: 撰寫與審校專案系統知識庫文檔（docs/）與公開介面說明。觸發情境：查閱或更新 docs/ 文檔、補充公開介面註解或執行結案文檔對齊審查前。
---

# 知識庫文檔治理準則 (Documentation)

## 1. 過程凍結與現況 SSOT 分離

- **`plans/` 屬過程歷史**：封存後即凍結唯讀，用於追溯決策脈絡。
- **`docs/` 屬現況真理 (SSOT)**：僅記述當前系統真實架構、邊界契約與踩坑備忘，不記錄流水帳式變更史。
- 詳細撰寫規範與結案清單請見：[author_guide_and_checklist.md](./references/author_guide_and_checklist.md)。

## 2. 領域文檔規範擴充

@{slot}("DOCUMENTATION_DOMAIN_GUIDES")
