# 長期路線圖技術儲備提案 (Roadmap Proposal)

> **提案主題**：歷史分支 LTS 維護發布機制（Backport `revision+1` 與多分支發布管線）  
> **建立日期**：2026-12-28  
> **儲備狀態**：Backlog  
> **目標範疇**：`dev` 發布帳本單調性規則、`index.json` 可選標籤元資料、GitHub Actions 發布流水線（`release-pipeline.yml`）  
> **前置解鎖條件**：YS-Codebase 2.0 正式上架 `https://dl.ysnaive.com/yscb` 並出現跨大版（例如 `core 3.x` 與 `core 2.x` 並行維護）之實際下游需求  

> **路線圖流轉提示**：本檔存放於 `plans/roadmap/lts_maintenance_branch_release.md`；待前置條件成熟時，執行 `python yscb.py aw roadmap promote lts_maintenance_branch_release` 將提案晉升為正式開發計畫。

---

## 1. 願景與解決痛點 (Vision & Motivation)

- **核心痛點與動機**：當重要舊版模組（例如鎖定 `core >=2.0.0.0,<3.0.0.0` 的 `2.0.0.x`）仍被大量既有環境使用，而主線已推進至 `3.0.0.0`（不再相容舊版 `core`）時，現行發布機制強制全域版本號嚴格大於歷史最高版本，導致無法針對已封存之舊 `<major>.<minor>.<patch>` 分支發布安全或相容性修補。
- **長期願景與目標定位**：在不破壞 `SemVer4` 語法與舊版 `core` 解算器向後相容性的前提下，透過受保護維護分支（如 `lts/*`）沿用既有第 4 段 `revision` 遞增（例如 `2.0.0.1`、`2.0.0.2`）完成歷史線修補上架，讓停留在舊版 `core` 的終端用戶零改造即可取得 LTS 更新。
- **範疇與邊界約束**：
  - **涵蓋**：同 `<major>.<minor>.<patch>` 三元組內之 `revision` 遞增發布、`index.json` 選填 LTS 識別標籤（如 `channel: "lts"`）、CI 多分支差集偵測與雲端優先依賴驗證。
  - **不涵蓋**：不新增非數字字面第 4 段語法（如 `.LTS`），避免舊版 `core` 無法解析或二次修補違反 `.zip` 永久不可變契約。

---

## 2. 前置依賴與啟動成熟度條件 (Prerequisites & Readiness)

- **前置解鎖條件與觸發時機**：
  1. 2.0 正式發布流水線已完成「策略 II（雲端優先＋本輪待發覆蓋）」依賴裝載與 `index-only patch` 同步（已於 2.0.0.0 上線時具備基礎）。
  2. 實際出現至少一個需要長期支援舊版 `core` 契約的模組維護分支需求。
- **成熟度就緒判準**：
  - 明確盤點維護分支的 Git 保護規則與 `index.json` 合併同步流程（確保 `main` 與 `lts/*` 的發布帳本不互相覆蓋歷史條目）。

---

## 3. 初步方案輪廓與風險備忘 (Initial Sketch & Risks)

- **核心設計不變量 (Core Invariants)**：
  1. **舊版 `core` 零升級相容**：所有 LTS 發布版號必須維持合法純數字 `SemVer4`（`major.minor.patch.revision`），確保未升級 `core` 的既有工作區可直接解算並升級。
  2. **產物永久不可變**：每個 `revision` 對應唯一不可變 `.zip` 與 SHA-256；多次 LTS 修補依序遞增 `revision`（`.1` → `.2` → ...），嚴禁覆寫既有歸檔。
  3. **帳本只增不刪**：維護分支發布時僅合併新增自身 triplet 之版本紀錄，不得回退或刪除雲端已存在的新大版紀錄。
- **概念機制與階段演進構想**：
  - **階段 A（帳本規則細化）**：於 `dev` 發布預檢引入明確維護模式，將單調性檢查從全域最高版細化為「同 triplet 內 `revision` 嚴格遞增且該版號從未存在於帳本」，並支援 `index.json` 寫入選填 `channel` 標記。
  - **階段 B（CI 差集與多分支支援）**：擴充發布流水線支援受保護 `lts/*` 分支；偵測階段改以「本地相對於遠端新增之版本差集」識別待發布項目，發布上傳 `index.json` 前與雲端最新 `index.json` 做無損聯集合併（保留主線已上架之較高大版）。
  - **主要風險備忘**：若維護分支直接覆蓋整份 `index.json` 上雲，可能不小心把主線已發的 `3.0.0.0` 從 `index.json` 抹除——落地時必須強制「先讀雲端 `index.json` 聯集合併、確認無任何既有版本遺失」才允許上傳。
