---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb/source/core/core/__init__.py"
  - "yscb/source/core/manifest.json"
  - "yscb.py"
related_docs:
  - "../_project/OVERVIEW.md"
  - "./foundation.md"
  - "./filesystem.md"
  - "./metadata.md"
  - "./packaging.md"
  - "./execution.md"
  - "./surface.md"
  - "./DESIGN_NOTES.md"
last_updated: "2026-12-26"
---

# `core` 微內核架構總覽

`core`（v2.0）為 YS-Codebase 2.0 生態系之受管微內核，搭配根目錄純標準庫啟動器 `yscb.py`，統籌跨平台基礎原語、語意檔案系統、組態與擴充點治理、離線套件與虛擬環境部署、統一 `Task` 派發／常駐守護程序，以及零匯入 CLI／零反射 SDK 對外門面。全域專案背景見 [專案總覽](../_project/OVERVIEW.md)。

> [!IMPORTANT]
> 修改 `core` 或 `yscb.py` 內部機制前，請優先閱讀 [設計備忘與防坑邊界](./DESIGN_NOTES.md)，避免破壞跨平台（Windows／Linux `virtiofs`）、Fail-Closed 安全守門或鎖序不變量。

---

## 1. 六大單向無環功能域拓撲

`core` 內部嚴格區分為六大單向依賴功能域，下層域零反向匯入上層域；跨領域協作遵循「**消費端定義 Port、組裝根負責轉接**」原則，僅於 `core.surface.bootstrap` 集中組裝。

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

---

## 2. 子系統專題導覽地圖

| 領域層級 | 對應源碼路徑 | 專題手冊 | 核心職責摘要 |
| :--- | :--- | :--- | :--- |
| **Domain 1** | `yscb/source/core/core/foundation/` | [foundation.md](./foundation.md) | 強型別值物件（`HostPath`、`SemanticUri`、`TaskId`、`SemVer4`）、嚴格 JSON Codec、錯誤碼、可取消子進程樹、日誌／語系與階層式效能剖析 |
| **Domain 2** | `yscb/source/core/core/filesystem/` | [filesystem.md](./filesystem.md) | 原子寫入與跨進程 `FileLock`、Scheme B 語意掛載與 `ScopedVfs`、SQLite WAL `ModuleDatabase`／`BlobVault`、邏輯檔案空間與增量游標 |
| **Domain 3** | `yscb/source/core/core/metadata/` | [metadata.md](./metadata.md) | 2×2 離線組態矩陣（`ConfigStore`）、快照備份（`SnapshotVault`）、Contributes 2.0 擴充點聚合與溯源圖（`ContributesAggregator`） |
| **Domain 4** | `yscb/source/core/core/packaging/` | [packaging.md](./packaging.md) | 內容定址不可變 Tier 1 `.venv` 池（`ImmutableVenvPool`）、依賴求解、SHA-256 離線部署引擎與更新節流檢查 |
| **Domain 5** | `yscb/source/core/core/execution/` | [execution.md](./execution.md) | 雙緩衝事件佇列與因果環路偵測、冷／熱／常駐生命週期狀態機、64 MiB 全雙工 RPC、統一 `RuntimeDispatcher` 與每專案 `WorkspaceDaemon` |
| **Domain 6** | `yscb/source/core/core/surface/` 與 `yscb.py` | [surface.md](./surface.md) | 兩層零反射 SDK 門面、零匯入靜態索引 CLI、5 層 `CallerMode` × 4×3 安全守門、`WorkspaceKernelFactory` 組裝根與純標準庫啟動器 |
| **防坑不變量** | 跨 `core` 全域與 `yscb.py` | [DESIGN_NOTES.md](./DESIGN_NOTES.md) | `DN-01`～`DN-10` 反直覺妥協、`virtiofs` SQLite WAL 防 SIGBUS、Fail-Closed 安全邊界與 `Honest-but-Buggy` 基準 |

---

## 3. 核心設計公理速查

1. **萬物皆 `Task`**：CLI、SDK、跨模組呼叫、事件訂閱、定時排程與升級遷移一律透過強型別 `TaskMetadata` 交由 `RuntimeDispatcher` 單點派發與並發協調。
2. **Tier 0 / Tier 1 執行隔離**：無第三方依賴模組於 Tier 0 共用直譯器執行（透過標準 `sys.meta_path` 與 `yscb.<mod>.sdk` 直接依賴 DAG 隔離）；具 `pip_dependencies` 之模組於 Tier 1 獨立 `.venv` 子進程執行，並以全雙工迴路 RPC 同構通訊。
3. **零匯入靜態 CLI 與 4×3 安全守門**：`--help`、參數驗證與拼寫建議僅讀 `tasks.index.json`（零載入業務模組）；高危操作依 `CallerMode`（`HUMAN_TTY` / `AGENT` / `NON_TTY` / `CI_PIPELINE`）與 `SecurityTier`（`SAFE` / `CONDITIONAL` / `GATED` / `CRITICAL`）強制守門。
4. **`Honest-but-Buggy` 威脅基準**：聚焦防善意模組缺陷與 AI 誤操作（入口型別校驗、防路徑穿越／Zip Slip、原子寫入、SHA-256、單次 `--approve=<token>` 與 `CRITICAL` 人類終端硬阻斷），不引入不可維護之直譯器黑魔法。
