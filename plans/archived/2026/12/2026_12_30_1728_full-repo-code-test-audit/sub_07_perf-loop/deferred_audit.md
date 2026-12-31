# 延後審計清單 (Deferred Audit — Exit B)

> **建立日期**：2026-12-30  
> **計畫帳本**：[plan.md](./plan.md)  

---

## 1. 待審計總覽表 (Deferred Audit Summary)

| 編號 | 類別 | 目標模組 / 符號 | 實測熱點摘要 | 觸及不變性原因 | 預估效益 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **DA-01** | API 擴展 | `core.surface.sdk` (`core.space.{files,scan,diff}` 批次 RPC) | `B4 kdb_docs_check` 6 次序列 callback（~17.1ms 純 IPC）與 `B3a ast_grep_warm` 3 次序列 `core.space.files`（~9.4ms 純 IPC） | 需新增公開 Core 批次 TaskRef／SDK 契約 | `B4` `-15~20ms`、`B3a` `-8~12ms` |
| **DA-02** | 語意／併發契約 | `core/execution/runtime/module_loader.py` & `surface/bootstrap/system_pkg_ops.py` (`doctor` 冷載入 6 模組＋Tier-1 `ast` 啟動 592ms) | `B7 doctor_cold` 冷載入 6 模組 256.4ms 序列執行 + `WorkerSpawn cold_ast` 304.3ms | 並行載入模組或跳過無需之冷 worker 啟動須調整核心生命週期併發與 `doctor` 探針執行語意 | `B7` `-150~250ms` |

---

## 2. 詳細條目 (Detailed Entries)

### DA-01：多空間批次 `core.space.{files,scan,diff}` RPC 契約
- **目標模組 / 符號**：`yscb/source/core/core/surface/bootstrap/system_groups.py`、`yscb/source/ast/ast_engine/grep_service.py`、`yscb/source/knowledge-db/knowledge_db/sync/coordinator.py`
- **實測瓶頸證據**：Step 0 與 R05 `--profile` 顯示 `kdb_docs_check` 的 `Kdb.SyncAst` 執行 3× `core.space.scan` + 3× `core.space.diff`（30.44ms 總計中有 ~17.1ms 為純 IPC 往返），`ast_grep` 執行 3× `core.space.files`（~9.4ms 純 IPC）。
- **為何觸及不變性（Exit B 依據）**：需新增公開 Core 批次 RPC TaskRef 與輸入輸出 DTO（變更 Public SDK 表面）。
- **建議後續處置**：列入下一輪 `code.full` 或 `/roadmap` 擴充 Core 批次空間查詢介面。

### DA-02：`doctor --cold` 模組並行載入與 Tier-1 Worker 延遲啟動
- **目標模組 / 符號**：`yscb/source/core/core/surface/bootstrap/system_pkg_ops.py`、`yscb/source/core/core/execution/runtime/module_loader.py`
- **實測瓶頸證據**：`B7 doctor_cold` 在 R02/R04 優化後降至 1352ms，其中序列 `LoadModule`（6 模組 256.4ms）＋冷啟動 Tier-1 `ast` 子進程（304.3ms）佔總耗時 41.5%。
- **為何觸及不變性（Exit B 依據）**：變更模組載入順序與並行初始化保證涉及核心隔離與錯誤語意契約。
- **建議後續處置**：列入 `/roadmap` 評估冷啟動並行載入模型。
