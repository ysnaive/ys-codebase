# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：L1 確定性查詢、多跳圖譜遍歷、併發追平與 12 支 CLI 門面 (`sub_05_l1_query_traverse_and_cli_surface`)  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Feature  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依傘計畫 `sub_05` 實作 `ast 2.0` 確定性選擇器消歧、L1 查詢與多跳圖譜遍歷、三態無鎖重入追平、`ast.bg_sync` 背景訂閱、`ast.clean` 與 12 支 CLI 子命令門面。
- **核心目標**：交付 `selector.py`、`engine.py` 與 `module_entry.py` 完整 12 子命令，通過 `S02 -m`、`S05`、`S07`、`S08` 與 `ast.clean` 自動化驗證。
- **既有組件復用與查重 (Reuse Discovery)**：復用 `core.surface.sdk.compile_dag` 執行多型覆寫展開、`store.py` `decode_detail_json` / `read_partial_siblings` 與 `sync_engine.py` `_read_space_dirty_counts`。
- **邊界排除 (Explicitly Excluded)**：不修改 1.x 主線；不擴張 `yscb.ast.sdk` 10 支正交 `TaskRef`；全場景壓測與文檔歸 `sub_06`。
- **架構影響範圍**：`core_v2/yscb/source/ast/{ast_engine/selector.py,ast_engine/engine.py,module_entry.py,tests/test_l1_queries_and_cli.py}`。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** 5 支語意便利子命令（`callers`/`callees`/`impact`/`hierarchy`/`refs`）僅於 `module_entry.py` 定義最簡 CLI Input DTO 並委派 `AstService.traverse_edges`，不擴張 `yscb.ast.sdk` `TaskRef`。
- **[P00:DR-02]** L1 查詢任務一律 `lock=None`，透過 `SpaceClient.diff` 執行三態追平（`0` / `1..5` 呼叫 `AST_SYNC_REF` / `>5` 秒回陳舊快照），根除 `ILLEGAL_LOCK_REENTRANCY`。
- **[P00:DR-03]** `ast.clean` 宣告 `COLD_ONLY` + `SecurityTier.GATED` + `lock="ast:db"`，先關閉 `ModuleDatabase` 句柄再刪除 `index.db*` 與重設空間游標。

---

## 3. 開放議題與確認紀錄

- 依使用者長任務特別授權，本子計畫自動化全測於 `/tmp` 通過即結案提交，人工 Windows NTFS 驗收統一於 `sub_06 P06` 進行。
