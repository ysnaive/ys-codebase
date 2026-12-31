---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb/source/core/core/__init__.py"
  - "yscb/source/core/manifest.json"
  - "yscb.py"
related_docs:
  - "../_project/OVERVIEW.md"
  - "../_project/ARCHITECTURE.md"
  - "./spec.md"
  - "./reference.md"
  - "./guide.md"
  - "./DESIGN_NOTES.md"
  - "./foundation.md"
  - "./filesystem.md"
  - "./metadata.md"
  - "./packaging.md"
  - "./execution.md"
  - "./surface.md"
last_updated: "2026-12-30"
---

# `core` 微內核總覽

`core`（v2.0）為 YS-Codebase 2.0 生態系之零外部依賴微內核，搭配根目錄純標準庫啟動器 `yscb.py`，統一承載跨平台基礎原語、語意檔案系統與 SQLite WAL 儲存、2×2 組態與 Contributes 2.0 擴充治理、離線套件與 Tier 1 `.venv` 池、統一 `Task` 派發／每專案常駐守護程序，以及零匯入 CLI／兩層零反射 SDK 門面。全域脈絡與系統拓撲見 [專案總覽](../_project/OVERVIEW.md) 與 [系統架構](../_project/ARCHITECTURE.md)。

> [!IMPORTANT]
> 修改 `core` 或 `yscb.py` 源碼前，必先查閱 [防坑設計備忘](./DESIGN_NOTES.md)（`DN-01`～`DN-11`），確保不破壞六域單向 DAG、跨平台 `virtiofs` 相容性、Fail-Closed 安全守門與鎖序不變量。

---

## 1. 文檔視角導覽（7 類典範分層）

| 讀者視角 | `doc_type` | 文檔入口 | 核心涵蓋範圍 |
| :--- | :--- | :--- | :--- |
| **使用端契約** | `coding.spec` | [spec.md](./spec.md) | 下游 CLI／Agent／CI 與模組開發者可見行為 SSOT、預期行為與缺陷判準 |
| **精確查表** | `coding.reference` | [reference.md](./reference.md) | 啟動器與內建 CLI 清冊、全域旗標／退出碼、2×2 組態鍵、環境白名單、14 協議矩陣、33 錯誤碼與兩層 SDK 匯出表 |
| **操作排錯** | `coding.guide` | [guide.md](./guide.md) | 工作區初始化與自舉修復、日常維運、安全白名單配置、升級回滾與故障排錯手冊 |
| **防坑決策** | `coding.adr` | [DESIGN_NOTES.md](./DESIGN_NOTES.md) | `DN-01`～`DN-11` 反直覺設計取捨、`virtiofs` 防護、Fail-Closed 與 `Honest-but-Buggy` 紅線 |
| **內部設計** | `coding.design` | 下表六大領域手冊 | 各功能域之內部資料流、狀態機、演算法、鎖序與 Port 邊界 |

---

## 2. 六大單向無環功能域拓撲

`core` 內部嚴格區分為六大單向依賴功能域，下層域零反向匯入上層域；跨領域協作採「**消費端定義 Port、組裝根負責轉接**」，僅於 `core.surface.bootstrap` 集中組裝。

```mermaid
flowchart TD
    L["yscb.py (純標準庫啟動器)"] --> D6
    D6["Domain 6: surface<br/>SDK / CLI / Bootstrap 組裝根"] --> D5["Domain 5: execution<br/>Event / Lifecycle / RPC / Runtime / Daemon"]
    D6 --> D4["Domain 4: packaging<br/>ImmutableVenvPool / OfflinePackageEngine"]
    D6 --> D3["Domain 3: metadata<br/>ConfigStore / ContributesAggregator"]
    D6 --> D2["Domain 2: filesystem<br/>FS / VFS / Storage WAL / Space"]
    D5 --> D3
    D5 --> D2
    D4 --> D3
    D4 --> D2
    D3 --> D2
    D2 --> D1["Domain 1: foundation<br/>Primitives / Codec / Errors / Proc / Profiler"]
    D3 --> D1
    D4 --> D1
    D5 --> D1
    D6 --> D1
```

| 領域層級 | 對應源碼路徑 | 設計手冊 | 內部機制摘要 |
| :--- | :--- | :--- | :--- |
| **Domain 1** | `yscb/source/core/core/foundation/` | [foundation.md](./foundation.md) | 強型別值物件、嚴格 JSON Codec、錯誤階層、確定性 DAG、協作取消、日誌輪替、階層剖析與進程樹監管 |
| **Domain 2** | `yscb/source/core/core/filesystem/` | [filesystem.md](./filesystem.md) | 原子寫入與升降級 `FileLock`、能力遮罩 `ScopedVfs`、SQLite WAL MVCC 與 `BlobVault`、邏輯空間代數與增量游標 |
| **Domain 3** | `yscb/source/core/core/metadata/` | [metadata.md](./metadata.md) | `manifest.json` 2.0 解析、2×2 組態合併與 `infill_json_object`、`SnapshotVault`、Contributes 2.0 聚合與 `ProvenanceGraph` |
| **Domain 4** | `yscb/source/core/core/packaging/` | [packaging.md](./packaging.md) | 內容定址不可變 `.venv` 池、依賴回溯求解、SHA-256 離線部署、鎖重試與就地同步降級及更新節流 |
| **Domain 5** | `yscb/source/core/core/execution/` | [execution.md](./execution.md) | 雙緩衝事件佇列與因果環偵測、冷／熱／常駐生命週期、64 MiB 全雙工 RPC、統一派發與每專案 `WorkspaceDaemon` |
| **Domain 6** | `yscb/source/core/core/surface/` 與 `yscb.py` | [surface.md](./surface.md) | 宣告式零反射 SDK 編譯、靜態索引 CLI 路由、安全閘門管線、`WorkspaceKernelFactory` 與純標準庫啟動器 |

---

## 3. 核心設計公理

1. **萬物皆 `Task`**：CLI、SDK、跨模組呼叫、事件訂閱、定時排程與升級遷移一律經強型別 `TaskMetadata` 由 `RuntimeDispatcher` 單點協調派發。
2. **Tier 0 / Tier 1 執行隔離**：無第三方依賴模組運行於共用 Tier 0 直譯器（經 `sys.meta_path` 與 `yscb.<mod>.sdk` 直接依賴 DAG 隔離）；宣告 `pip_dependencies` 之模組運行於內容定址獨立 `.venv` 子進程並經迴路 RPC 同構通訊。
3. **零匯入靜態 CLI 與 4×3 安全守門**：`--help`、參數校驗與拼寫建議僅讀 `tasks.index.json`（零載入業務模組）；高危操作依 `CallerMode` × `SecurityTier` 強制分級守門。
4. **`Honest-but-Buggy` 威脅基準**：聚焦防善意模組缺陷與 AI 誤操作，保持精簡可維護之安全邊界，禁止引入不可維護的直譯器全域黑魔法。
