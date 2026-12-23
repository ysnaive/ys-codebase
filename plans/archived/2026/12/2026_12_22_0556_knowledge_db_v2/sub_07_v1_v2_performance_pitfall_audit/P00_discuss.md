# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_07_v1_v2_performance_pitfall_audit  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Research  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：於 `sub_06 REV-01` 預熱 2,709 檔 / 38,476 符號真實 C# 倉庫（`yslib.net`）時，意外攔截 v2 `ast` `linker.py` $O(E \times S)$ 效能爆炸（v1 因具倒排後綴索引而無此退化）。開發者指示暫停 `sub_06`，獨立開立 `sub_07` 全面剖析 v1 曾踩過的效能坑與演算法教訓（跨源碼註解、`docs/` 與 `plans/archived/`），逐一核對 v2 全棧（`core` / `ast` / `knowledge-db` / `agents-workflow` / `dev`），避免 v2 重踩 v1 舊坑或遺漏新架構規模瓶頸。
- **核心目標**：
  1. 系統性挖掘 v1 歷史效能教訓（`ast`、`knowledge-db`、`core`、`server`、`agents-workflow`、`dev`），建立「v1 歷史坑點 → v1 解法 → v2 現況（`FIXED_OR_UPGRADED` / `REGRESSED` / `NEW_V2_RISK`）」對照總表。
  2. 針對 3,000+ 檔 / 40,000+ 符號 / 200+ 文檔真實大倉尺度，逐行盤點 v2 全棧演算法複雜度、SQLite 索引與事務、IPC 序列化與大封包、檔案監控與掃描、以及跨模組 RPC N+1 風險。
  3. 產出分級（P0 / P1 / P2）之無損修復處方與 `sub_06` 復工前必修門檻清單，落檔於 `R01_v1_v2_performance_pitfall_audit.md`。
- **既有組件復用與查重 (Reuse Discovery)**：本計畫屬純唯讀調研審計，直接檢索母倉既有 v1/v2 源碼、`docs/` 與 `plans/archived/`，不新建或修改任何生產源碼。
- **邊界排除 (Explicitly Excluded)**：
  - 調研定案並獲開發者裁決出口前，**嚴禁塗改任何生產源碼與測試碼**（包含 `ast` `linker.py`）。
  - 嚴禁觸碰 1.x 主線與 `.vscode/settings.json`。
- **架構影響範圍**：全棧唯讀審計（`ys_codebase/source/**`、`plans/archived/**`、`docs/**` vs `core_v2/yscb/source/{core,dev,ast,agents-workflow,agents-workflow-coding,knowledge-db}/**`）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** 採三路獨立平行唯讀調研子代理分域深挖：① `ast` 2.0 效能與複雜度審計、② `knowledge-db` 2.0 檢索／嵌入／同步／治理規模審計、③ `core` + `agents-workflow` + `dev`（含 v1 `server` 遺產）I/O／IPC／WAL／監控審計，彙整至單一 `R01_v1_v2_performance_pitfall_audit.md`。
- **[P00:DR-02]** 審計尺度鎖定真實大倉基準（3,000+ 檔、40,000+ 符號、300,000+ 邊、200+ 託管文檔、Windows NTFS + Linux FUSE 雙環境），區分「大倉阻塞 P0」、「顯著拖慢 P1」與「長尾優化 P2」。

---

## 3. 開放議題與確認紀錄

- 已由開發者確認開立 `sub_07` 執行全棧 v1→v2 效能坑點深度調研，完成 `R01` 後呈遞三出口裁決卡。
