# 成果展示與結案報告 (Walkthrough)

> 功能名稱：sub_08_wave_a_core_and_ast_perf  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 模板版本：v1.4  

---

## 1. 變更概述 (Executive Summary)

- **核心功能落地**：完成 Wave A（`core` + `ast`）大倉效能瓶頸與基礎乘數優化：
  - **`core`**：`HotWorkerPool` O(1) 熱派發快路徑（一致 `sdk_catalog` 指紋 + `boot_epoch`）、`RPC`/`wire` 可信出站幀免重複深拷貝與 `isascii()` 守衛、`PollingDirectoryWatcher` 零硬編碼預設剪枝並改由 `SpaceRegistry.is_watch_dir_pruned` 統一處理空間排除與 `control_roots`、`ModuleDatabase` `cached_statements=128` + `cache_size=-32768` + `schema_version` 緩存 + DDL-only 稽核、`SpaceScanner` 0 異動 Merkle 復用與 `iter_raw_files` 0 雜湊走訪。
  - **`ast`**：`linker.py` 全面消除 $O(E \times S)$ / $O(I \times F \log F)$ 二次方掃描（後綴雜湊表、`_WildcardLookup`、記憶化模組解析與 `deque` MRO 展開、移除 Pass 3 死 `compile_dag`）、SQLite Schema v3 複合索引與全量 `IN (<=500)` 分塊查詢、單遍 `CstTokenStream` `bisect` 語意雜湊、多態 BFS 精準展開、unresolved SQL 下推與跳數分塊遍歷。

---

## 2. 變更檔案清單 (Changed Files Inventory)

| 檔案路徑 | 變更類型 | 變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/core/core/execution/runtime/{worker_pool,dispatcher,wire,worker_entry}.py` | Modify | 熱派發 O(1) 檢查與可信出站幀快路徑 |
| `core_v2/yscb/source/core/core/execution/{rpc/channel,daemon/service}.py` | Modify | 可信幀解碼、非阻塞 `daemon.json` 發布與源碼 stat 快取 |
| `core_v2/yscb/source/core/core/filesystem/fs/{__init__,atomic,watcher}.py` | Modify | 移除硬編碼忽略名單、新增 `dir_pruner` 與 POSIX `d_type` 剪枝 |
| `core_v2/yscb/source/core/core/filesystem/space/{hasher,registry,scanner}.py` | Modify | `is_watch_dir_pruned`、`iter_raw_files`、`trusted_parent_verified` 與 0 異動 Merkle 復用 |
| `core_v2/yscb/source/core/core/filesystem/storage/database.py` | Modify | `cached_statements=128` 隔離、`cache_size=-32768` 與 `schema_version` 快取 |
| `core_v2/yscb/source/core/core/{foundation/primitives,surface/bootstrap/space_sync}.py` | Modify | `isascii()` 守衛與 `iter_raw_files` 接入 |
| `core_v2/_meta/sub_module_design/{execution/{daemon,rpc},filesystem/{fs,space}}.md` | Modify | 同步 Core 2.0 活規格 1:1 簽名與無預設剪枝不變量 |
| `core_v2/yscb/source/ast/ast_engine/{linker,store,engine,sync_engine,hashing,grammar_registry,l0_service}.py` | Modify | O(1) 連結器索引、v3 索引遷移、500 分塊 `IN`、單遍雜湊與水位短路 |
| `core_v2/yscb/source/ast/ast_engine/parsers/{treesitter_driver,custom_parsers,ts_helpers}.py` | Modify | 外提 `tree_sitter` 匯入與 `bisect_right` 行號查找 |
| `core_v2/yscb/source/{core/tests/test_{foundation_fs,vfs_storage_space},ast/tests/test_l1_store_and_linker}.py` | Modify | 新增效能不變量、1,500 檔 C# 基準與 >1,250 ID 分塊回歸測試 |

---

## 3. 測試與品質驗證結果 (Verification & Quality Audit)

- **自動化測試通過率**：Windows 原生 NTFS + `-W error::ResourceWarning` 全綠：`core` `80/80 PASS`（`49.2s`，原 `70.0s`）、`ast --all-scopes` `36/36 PASS`（`69.7s`，原 `187.5s`，**2.7× 提速**）、1,500 檔 C# 合成連結基準 **`264.1ms`**；`dev check --all --strict` 6/6 與 `verify_repo_meta.py` 2/2 全綠。
- **實機 UX / 人工驗證**：`UX-01` 已由開發者於 Windows 宿主端全量實測驗收 `[測試通過]`；Pre-UX 盲審攔截之 `is_watch_dir_pruned` 迴圈變數與死欄位已原地修補並重驗通過。

---

## 4. SOP Review 三層文檔與品質審查 (Three-Tier Review)

### 4.1 三層文檔交付對齊表
| 維度 | 文件路徑 | 交付狀態 | 驗收重點 |
| :--- | :--- | :---: | :--- |
| **宏觀 (Macro)** | `CHANGELOG.md` | 免更（1.x 主線零觸碰紅線；2.0 變更記錄於計畫帳本） | 嚴守 1.x 主線零觸碰約束 |
| **中觀 (Meso)** | `core_v2/_meta/sub_module_design/{execution/{daemon,rpc},filesystem/{fs,space}}.md` | 已更新 | 通過 `verify_repo_meta.py` 1:1 活規格對齊稽核 |
| **中觀 (Meso)** | `docs/<Category>/[topic].md` | 免更（1.x `docs/` 暫不轉正） | 符合 2.0 開發階段文檔邊界 |
| **中觀 (Meso)** | `docs/<Category>/DESIGN_NOTES.md` | 免更 | 無新增 1.x 反直覺妥協 |
| **微觀 (Micro)** | `core` / `ast` 新增與修改函式 Docstring | 已更新 | 所有公開與核心內部方法均含精簡契約註解 |

### 4.2 品質與清理檢核
- [x] **代碼清理**：無死代碼、無除錯 print/log、無敷衍之 quick-and-dirty hack。
- [x] **測試完整覆蓋**：所有單元測試與整合測試 100% 通過，無跳過或被破壞之斷言。

---

## 5. 推薦 Commit 訊息 (Conventional Commit Format)

```text
perf(core_v2): optimize core/ast/kdb/aw/dev large-repo performance across waves A-C
```

---

## 6. 計畫結構合規檢核 (Plan Compliance Verification)

- [x] **完成狀態確認**：所有前置階段、代碼實作、SOP 審查與測試驗證均已落實完成，本檔其餘檢核項已勾選 `[x]` 且頂部標頭 `> 狀態：` 已設為 `Completed`。
- [x] **結構與註解檢核（最終守門）**：最後實機執行 `python yscb.py agents-workflow plan verify 2026_12_22_0556_knowledge_db_v2/sub_08_wave_a_core_and_ast_perf` 驗證 100% Passed（若檢出未通過項則原地修正重驗）。
