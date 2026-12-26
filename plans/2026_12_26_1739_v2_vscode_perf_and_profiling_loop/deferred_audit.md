# 延後審計清單 (Deferred Audit — Exit B)

> **建立日期**：2026-12-26  
> **計畫帳本**：[plan.md](./plan.md)  

> **Exit B 分流紀律**：凡於 `code.perf-run` 剖析中發現之高收益優化機會，若其作法會觸及底層業務邏輯、語意契約、Public API 或既有測試斷言，**嚴禁於閉環內修改代碼**，須立即登記於本文件並轉往下一個合規熱點；留待 `code.perf-review` 統一由開發者裁決後續去向。

---

## 1. 待審計總覽表 (Deferred Audit Summary)

| 編號 | 類別 | 目標模組 / 符號 | 實測熱點摘要 | 觸及不變性原因 | 預估效益 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| EB-01 | Config / Space | `yscb/config/core/contribute.json` (`project/module_source`) | `extension_src/node_modules/**`（257 檔、`9.38 MB`）未排除，佔 `ast grep` 48.8% 位元組、63.7% AST 符號（28,545/44,839）、57.0% 邊與 ~170 MB DB 膨脹 | 改變 `project/module_source` 空間成員與 `ast grep`/`find`/`refs` 外部回傳集合 | `ast grep` 再降 `~45ms`（-50% 掃描量）、`ast/index.db` `246 MB -> ~80 MB` |
| EB-02 | SDK API | `core` (`ctx.spaces.list_files` / `SpaceFilesInput`) | `ast grep` 不讀取 `content_hash`，但 `core.space.files` 仍查 SQLite 雜湊快取並在髒檔重算雜湊 | 需於公開 Core SDK `SpaceFilesInput` 新增選配參數（如 `include_hashes: bool = True`） | 每次 `ast grep` 省 `5–15ms`（髒倉省幅更大） |
| EB-03 | SDK API | `dev/sdk.py` (`CheckValidatorInput`) + `agents-workflow` | `dev check --all` 已在 `CheckCompileContracts` 編譯完契約，`agents-workflow.validate_module_contributes` 又重呼 6 次 `core.compile_contracts`（`31.6ms`） | 需於公開 `CheckValidatorInput` 新增選配 `tasks_index` 欄位或批次驗證協議 | `dev check --all` 再降 `~32–60ms` |
| EB-04 | RPC / Architecture | `core` (`core/execution/rpc/channel.py` + `core/surface/cli/entrypoint.py`) | 熱態 `Bootstrap/Launcher` 仍耗 `50ms`（`channel.py` 2,450 行與 `approval`/`help_renderer`/`event.engine` 頂層預載）＋ `DaemonRPC` 短命單次呼叫仍起 6 條執行緒 | 需拆分 `ephemeral_client.py` / 擴充 `test_core_architecture.py` PEP 562 延遲匯入白名單或升級 RPC v3 管線化握手 | 全倉每條 CLI 指令再降 `~12–20ms` |
| EB-05 | Storage / Durability | `core` (`atomic_write_json` / `cache://`) | `contracts_compile_cache.json` 與 `py_audit_cache.json` 寫入時對可重建 `cache://` 執行 `os.fsync(fd)` + 目錄 `fsync`（`virtiofs` 耗 `~100–130ms`） | 改變 `atomic_write_json` 落盤持久性語意，須新增顯式 `fsync: bool = True` 契約開關 | 每次快取未命中落盤省 `~100–130ms` |
| EB-06 | Schema / Maintenance | `ast` (`store.py` v5 partial index) + `knowledge-db` (`index.db` `VACUUM`) | `ast` v4 測試硬斷言 15 條二級索引無法加 partial index；`knowledge-db/index.db` 含 21,173 freelist 頁（82.7 MB、99.4% 空頁） | 觸及 SQLite Schema 版本、`test_l1_store_and_linker.py:1357` 斷言或維護命令行為 | 縮減磁碟占用 ~82 MB 並加速冷態 `type_expr` 查詢 |
| EB-07 | Behavior / Contract | `agents-workflow` (`compiler.py:1572-1595`, `plan_engine.py` archive rollback) | 多宿主不同 `dialect` 共用單一 `live_skills` 集合可能漏報僅某目標存活技能的死鏈；`run_plan_archive` 刪除原目錄失敗後未回滾（但既有測試斷言刪除新目標） | 改動編譯器死鏈報錯矩陣與既有歸檔錯誤測試斷言（`test_plan_engine_and_backlog.py:378-413`） | 提升多宿主投影診斷精準度與歸檔原子性 |
| EB-08 | Semantics / Gate | `knowledge-db` (`module_entry.py:820-844` `gate_sync_docs`) | `is_passed_reverify` 快通簽章僅雜湊文檔空間 `(space_gen, merkle_root)`，未納入程式碼空間 `ast_generation`，純源碼重構後重跑已過門禁可能未重檢 D4 | 改變 `WM_LAST_DOCS_CHECK_SIG` 契約與 `kdb.sync-docs` 重驗觸發語意 | 強化純源碼異動後之已通過計畫門禁防漏檢能力 |
| EB-09 | Linker Semantics | `ast` (`linker.py:454-460, 876-881`) | Pass 2 Python 非 barrel 模組再匯出鏈與 Tier 2 `self.field.method()` 繼承／partial 欄位型別查詢未展開 | 改變 L1 符號圖譜 `edges` / `import_bindings` 連結拓撲與外部查詢輸出 | 提升跨檔再匯出與繼承欄位方法呼叫解析覆蓋率 |

---

## 2. 詳細條目 (Detailed Entries)

### EB-01：`project/module_source` 缺少 `node_modules` 排除規則（最高優先推薦）
- **實測證據**：Wave 3A 實機量測顯示 `yscb/source/vscode-support/extension_src/node_modules/**`（含 `typescript.js`、`_tsc.js`、`lib.dom.d.ts` 等 257 檔、`9.38 MB`）全數落入 `project/module_source`，佔據 `ast grep` 總讀取位元組 **48.8%**、AST 符號表 **63.7%**（`28,545 / 44,839`）、邊表 **57.0%**（`129,837 / 227,825`）與約 `170 MB` 之 `ast/index.db` 體積。
- **建議去向**：閉環結束後於 `yscb/config/core/contribute.json` 的 `module_source.exclude` 補入 `"node_modules"`（或 `"**/node_modules/**"`）並重跑 `python yscb.py ast sync --rebuild`。

### EB-02：`core.space.files` 支援選配 `include_hashes: bool = True`
- **實測證據**：`ast.grep` 僅消費 `rel_path`、`abs_path`、`size_bytes`，從不讀取 `content_hash`，但 `core.space.files` 仍查 SQLite 雜湊並對未命中檔重算 blake2b。
- **建議去向**：可於後續 `code.full` 為 `SpaceFilesInput` 與 `SpaceRegistry.iter_files` 新增向下相容之 `include_hashes: bool = True`（或開放 `iter_raw_files` 至 SDK）。

### EB-03：`dev` `CheckValidatorInput` 透傳預編譯 `tasks_index` 與批次外部驗證
- **實測證據**：`dev check --all` 於 `R15` 後，外部驗證器仍重呼 6 次 `core.compile_contracts`（`31.6ms`）與 6 次 `core.config.inspect`（`7.8ms`）＋ `CompileCacheAndState`（`13.2ms`）。
- **建議去向**：於 `dev/sdk.py` 擴充選配 `tasks_index` 欄位或新增批次驗證介面，使單次 `dev check --all` 僅驗證基底快取一次。

### EB-04：`core` 熱路徑模組拆分與單執行緒短命 RPC 客戶端
- **實測證據**：`R14B` 後 `Bootstrap/Launcher` 仍耗 `49.9ms`（主要為 `channel.py` 2,450 行、`entrypoint.py` 1,974 行、`event.engine`、`approval.py`）；單次短命 CLI RPC 仍建立 `PersistentRpcSession` 雙執行緒並在關閉時 `join`。
- **建議去向**：於獨立架構重構計畫拆分 `ephemeral_client.py` 並依架構測試白名單啟用 `core.execution.rpc` PEP 562 延遲載入。

### EB-05：可重建 `cache://` 檔案選配免 `os.fsync` 原子落盤
- **實測證據**：`virtiofs` 上單次 `atomic_write_json`（資料 `fsync`＋父目錄 `fsync`）耗時 `~100–130ms`，對可隨時重建之編譯／稽核快取屬過度持久性成本。
- **建議去向**：評估於 `core.filesystem.fs.atomic` 新增顯式 `fsync: bool = True` 旗標，僅限 `cache://` 呼叫端傳入 `fsync=False`。

### EB-06：`ast` Schema v5 索引與 `knowledge-db` SQLite `auto_vacuum`
- **實測證據**：`knowledge-db/index.db` 實測存在 `21,173 / 21,293` 空閒頁（`82.7 MB`，99.4% 為 freelist）；`ast` `test_l1_store_and_linker.py:1357` 鎖死 15 條索引。
- **建議去向**：於後續維護計畫評估 `PRAGMA auto_vacuum = INCREMENTAL` / `kdb clean` 回收機制，以及視需求於 Schema v5 補建部分索引。

### EB-07：`agents-workflow` 按目標分組計算 `live_skills` 與歸檔回滾語意
- **實測證據**：Wave 4 審計發現 `compiler.py:1572-1595` 以全域 `live_skills` 判定技能存活（多目標不同 `dialect` 時可能漏報單目標死鏈）；另 `run_plan_archive` 在 `delete(top_u)` 失敗時既有測試顯式鎖定清理 `dst_u`。
- **建議去向**：若需嚴格逐目標驗證或調整歸檔失敗回滾策略，單獨於 `code.full` 修訂對應規格與測試契約。

### EB-08：`knowledge-db` `gate_sync_docs` 已通過重驗納入程式碼空間世代
- **實測證據**：Wave 4 審計指出 `gate_sync_docs` 在 `is_passed_reverify` 快通分支（`module_entry.py:820-844`）僅比對非 `plans` 文檔空間水位，未納入 AST 世代，故純程式碼修改不觸發已通過 `kdb.sync-docs` 之 D4 重驗。
- **建議去向**：評估是否將 `ast_generation` 或程式碼空間水位納入 `WM_LAST_DOCS_CHECK_SIG`（並相應調整效能與測試契約）。

### EB-09：`ast` Linker Pass 2 非 Barrel 再匯出與 Tier 2 繼承／Partial 欄位派發
- **實測證據**：Wave 4 審計確認 `linker.py:454-460` 僅沿 `is_barrel` 模組展開再匯出，且 `linker.py:876-881` 查詢 `self.field.method()` 僅查 `hierarchy.field_types.get((enc_type, field))` 未沿繼承鏈與 `partial_peers` 遞迴。
- **建議去向**：納入 `ast` Linker 語意增強計畫統一設計與驗證測試矩陣。
