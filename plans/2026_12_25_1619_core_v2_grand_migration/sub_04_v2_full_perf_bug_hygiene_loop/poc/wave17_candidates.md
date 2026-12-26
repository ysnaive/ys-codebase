# Wave 17 盲眼審計候選彙整（待假陽性與架構反方審批）

> **基線**：`poc/wave16_after.json`（`sha=5f089fde`，286/286 Logical PASS）  
> **效能維度**：`AUDIT_CONVERGED: 0 FINDINGS`（全 10 項場景 Exit A 已收斂）  
> **候選總數**：4 項（BUG 1 項 P1、潔淨度 3 項；效能 0 項）

---

## 1. BUG 維度候選（1 項）

### W17-BUG-01 [P1]：`ast clean -s <union_space>` 與 `ast sync -s <union_space> --rebuild` 造成 owned space 水位／游標／統計快取永久脫鉤
- **座標**：
  - `yscb/source/ast/ast_engine/engine.py:1399-1429`（`AstService.clean`）
  - `yscb/source/ast/ast_engine/store.py:842-860`（`AstStore.clean_space` 調用 `build_space_key_match`）
  - `yscb/source/ast/ast_engine/sync_engine.py:238-241, 798-805`（`collect_status_stats`、`run_sync`）
  - `yscb/source/core/core/filesystem/space/scanner.py:1239-1243`（`SpaceScanner.reset_cursor` 精確比對 `target_key = ?`）
- **現象與反例**：
  - 納管空間含 owned space `project/module_source`。執行 `ast clean -s module_source`（正規化為 `"/module_source"`）時，`clean_space` 經 `build_space_key_match` 清空 `project/module_source` 之 `file_spaces`/`files`/`symbols`/`edges`，但 `engine.py:1419-1428` 僅對 `"/module_source"` 重設 `space_gen:/module_source=0` 與 `ctx.spaces.reset_cursor("/module_source")`，未同步歸零 `space_gen:project/module_source` 與 `consumer_cursors(target_key='project/module_source')`，導致後續 `ast status` 誤報 `stale=False, files=0, symbols=0` 且 `ast sync` 靜默 `noop`。
  - 同源問題：`ast sync -s /module_source --rebuild` 刪除 `project/module_source` 後以 `space_key="/module_source"` 回寫，導致 `collect_status_stats` 對非 `/` 開頭 owned space 顯示 `files=0, symbols=0`。
- **擬議修補方向**：確認規格與實際設計邊界（union space vs owned space）後，於 `clean_space` 清除前取出實際受命中之 `space_key`（含 watermark 鍵）一併重設水位與游標，並核實 `sync -s /union --rebuild` 是否應對齊或展開對應 owned space。

---

## 2. 程式碼潔淨度維度候選（3 項）

### W17-H-01：`ConfigStore.detect_installed_module_drift` 與 `entrypoint._detect_module_drift_fast` 約 65L 重複
- **座標**：`yscb/source/core/core/metadata/config/matrix.py:2291-2394` ↔ `yscb/source/core/core/surface/cli/entrypoint.py:1158-1220`
- **提案**：抽入輕量無重型依賴之 `core/metadata/config/installed_probe.py`（經 PEP 562 `core.metadata.config` 門面匯出）供兩處共用，同時檢核冷啟動匯入與 `test_core_architecture.py` DAG／門面規則是否允許。

### W17-H-02：`lazy_sessions.py` 與 `fast_session.py` 兩處 `try_fast_hot_invoke` 約 40~50L 重複
- **座標**：`yscb/source/core/core/surface/bootstrap/lazy_sessions.py:1082-1172` ↔ `yscb/source/core/core/surface/cli/fast_session.py:489-559`
- **提案**：抽共用熱直連守門＋`validate_wire_json_object` 錯誤包裝輔助於 `fast_session.py` 並由 `core.surface.cli` 門面匯出（或核驗是否觸及公開 `__all__` / 門面規則與局部語意差異）。

### W17-H-03：`dev/testing/worker.py:265-268` 私有薄轉發 `_case_matches_filter`
- **座標**：`yscb/source/dev/dev/testing/worker.py:265-268`（僅由 `yscb/source/dev/tests/test_testing_kit.py:398,403,410` 測試直接呼叫）
- **提案**：判定是否因移除須更動既有測試斷言而屬 Exit B（比照 `DA-10` 登記 `deferred_audit.md`）。
