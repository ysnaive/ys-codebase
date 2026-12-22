# 需求討論說明書 (Semantic Requirements Discovery)

> 功能名稱：sub_08_wave_a_core_and_ast_perf  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Confirmed  
> 模型：Unknown  

> 計畫類型：Performance  
> 模板版本：v1.2  

---

## 1. 使用者原始需求與意圖 (User Intent)

- **原始陳述**：依據 `sub_07` 調研報告（`R01_v1_v2_performance_pitfall_audit.md`）出口 ① 三波實作決議，本子計畫執行 **Wave A（`core` + `ast` 2.0 大倉效能攻堅）**，全數消除 `CORE-P0-1..5`、`CORE-P1-1..2`、`CORE-P2-1/5` 與 `AST-P0-1..3`、`AST-P1-1..8` 及高 ROI `AST-P2` 瓶頸，並補齊大型 C# 風格合成語料效能回歸門禁。
- **核心目標**：
  1. **`core` 乘數層優化**：熱 RPC `$O(1)$` worker 查表（修補 `worker_pool.py:1879` 漏傳 `sdk_catalog` 與免每次 RPC SHA-256）、消除 RPC 層重複遞迴驗證與深拷貝、`PollingDirectoryWatcher` 補齊 `.NET`/`Unity`/IDE 忽略目錄＋`SpaceRegistry` 剪枝＋POSIX `entry.is_symlink()`＋非同步開機基準、`ModuleDatabase` 恢復 `cached_statements=128`／32MB `cache_size`／`schema_version` 虛擬表快取／DDL-only 檢查／移除讀取端逐欄 UTF-8 重編碼、`SpaceHasher` `trusted_parent_verified` 免重複祖先 `lstat`、`SpaceScanner` 零異動復用 Merkle 與 `_patch_paths_locked` 先濾交集、`iter_raw_files` 純 stat 列檔。
  2. **`ast` 連結器／解析／倉儲優化**：Pass 4 Tier 4 `syms_by_dot_suffix`/`syms_by_cpp_suffix` $O(1)$ 查表、Pass 2 `file_suffix_map` + `_resolve_module_file` 記憶化、單檔 `call_cache` + 過濾非空 wildcard + `_enclosing_type_id` 快取、移除 Pass 3 無用 `compile_dag` 並改寫 `_expand_polymorphic_overrides` 為局部 BFS、記憶化 `deque` MRO + `(parent_id, name)` 查表、外提 `import tree_sitter` + 單遍 CST 葉串流 `bisect` 語意雜湊、`load_body_only_context` 與 `traverse_edges` 分塊 `IN (<=500)` 除 999 參數崩潰懸崖、補齊 `idx_folded_file`/`idx_sym_file_byte` 與冷建略過重複雜湊、`traverse --status-filter unresolved` SQL 下推、連結器 `cancel_token` 輪詢，以及關鍵 P2（`status()` 輕量計數、`_find_enclosing_symbol_id`/Markdown `bisect`、多目標 `slice_parts` 合併讀檔、`max_file_bytes`、實例 `threading.local()`）。
- **既有組件復用與查重 (Reuse Discovery)**：完全於既有 `core_v2/yscb/source/{core,ast}/` 內部原地優化與補強既有子系統測試檔，0 新模組、0 公開 API 破壞。
- **邊界排除 (Explicitly Excluded)**：不觸碰 1.x 主線、`.vscode/settings.json`、`knowledge-db`（歸 `sub_09`）與 `agents-workflow`/`dev`（歸 `sub_10`）；保持 `dev check --strict` 與 `test_core_architecture.py` 100% 過關。
- **架構影響範圍**：`core_v2/yscb/source/core/**`、`core_v2/yscb/source/ast/**`（含各自既有 `tests/`）。

---

## 2. 核心討論與決策紀錄 (Discussion & Decisions)

- **[P00:DR-01]** 所有修復嚴守「100% 語意與排序等價」原則（不弱化任何安全防線、不放寬既有測試斷言、不違反 `Honest-but-Buggy` 威脅模型與 `test_core_architecture.py` 內部 DAG／私有存取紅線）。
- **[P00:DR-02]** 母傘批次授權自 `sub_08` 連續 `/auto` 推進至 `sub_10 P06` 統一 Windows 驗收守門；`sub_08` 須於本機跑通 `dev check --strict`、`core` 全量回歸與 `ast` 邏輯/連結器/大倉基準回歸。

---

## 3. 開放議題與確認紀錄

- 開發者已於本輪核准 `sub_08~sub_10` 連續 `/auto /goal` 推進至 `sub_10 P06`。
