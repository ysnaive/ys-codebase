---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb.py"
  - "yscb.config.json"
  - "yscb/source/core/manifest.json"
  - "yscb/source/dev/manifest.json"
  - "yscb/source/ast/manifest.json"
  - "yscb/source/knowledge-db/manifest.json"
  - "yscb/source/agents-workflow/manifest.json"
  - "yscb/source/agents-workflow-coding/manifest.json"
  - "yscb/source/vscode-support/manifest.json"
  - "yscb/source/gcp-support/manifest.json"
  - "yscb/source/gdrive-workspace/manifest.json"
related_docs:
  - "../README.md"
  - "./ARCHITECTURE.md"
  - "./CLI_SPECIFICATION.md"
  - "./GUIDE.md"
last_updated: "2026-12-28"
---

# YS-Codebase 2.0 生態系總覽 (`OVERVIEW`)

## 1. 2.0 生態系定位

**YS-Codebase 2.0 (`ys-codebase`)** 是一套以 **Python 3.11+** 打造的跨平台模組化 CLI 基座與 AI Agent 研發工具鏈生態系，核心設計哲學為 **控制反轉（IoC）、萬物皆 `Task` 與單點派發收斂**：

- **超薄純標準庫啟動器（`yscb.py`）**：僅於 `core` 尚未存在時提供最小自舉能力，其餘全部命令零匯入業務源碼並交由 `core.surface.cli` 路由。
- **六大正交功能域微內核（`core` 2.0）**：以 100% Python 標準庫內建語意 VFS、SQLite WAL 邏輯空間、2×2 組態矩陣、強型別 `Contributes`、不可變雜湊 `.venv` 池、單點派發中樞與每工作區常駐 Daemon；原先分散於獨立常駐進程與空間子系統之基礎能力已完整內化於 `core`。
- **純淨下游沙盒**：業務模組僅能透過 `core.surface.sdk`（及 `core.surface.sdk.advanced`）與宣告式 `Contributes` 協作，達成「零自管鎖、零裸路徑、零自建常駐執行緒、零執行期動態 `pip`」。

---

## 2. 九大第一方模組與單向依賴 DAG

```mermaid
flowchart TD
    CORE["core (Tier 0, stdlib microkernel)"]
    DEV["dev (Tier 0, toolchain)"]
    AST["ast (Tier 1, tree-sitter venv)"]
    KDB["knowledge-db (Tier 0, doc governance & lexicon)"]
    AW["agents-workflow (Tier 0, workflow microkernel)"]
    AWC["agents-workflow-coding (Tier 0, coding pack)"]
    VS["vscode-support (Tier 0, VS Code projection & Route A ext)"]
    GCP["gcp-support (Tier 0, OAuth 2.0 & GCP transport)"]
    GDWS["gdrive-workspace (Tier 0, Drive collaborative workspace)"]

    DEV --> CORE
    AST --> CORE
    KDB --> CORE
    KDB --> AST
    KDB -. optional .-> AW
    AW --> CORE
    AW --> AST
    AW -. optional .-> DEV
    AW -. optional .-> VS
    AWC --> CORE
    AWC --> AST
    AWC --> AW
    AWC --> KDB
    VS --> CORE
    VS -. optional .-> DEV
    VS -. optional .-> AW
    VS -. optional .-> KDB
    GCP --> CORE
    GCP -. optional .-> AW
    GCP -. optional .-> KDB
    GDWS --> CORE
    GDWS --> GCP
    GDWS -. optional .-> AW
    GDWS -. optional .-> KDB
    GDWS -. optional .-> VS
```

| 模組 ID | 執行層級 | 必要依賴（選配依賴） | 核心定位與職責 |
| :--- | :--- | :--- | :--- |
| **`core`** | Tier 0（純標準庫） | 無 | 六大正交功能域微內核：提供 VFS、邏輯空間、2×2 組態、`Contributes`、套件與 `.venv` 管理、統一體檢（`doctor`）、單點 `RuntimeDispatcher`、常駐 `WorkspaceDaemon`、CLI 與雙層 SDK |
| **`dev`** | Tier 0（純標準庫） | `core` | 模組研發工具鏈：骨架生成、靜態與契約檢查（`dev check`）、確定性 `@build` 與 `--release` 打包、隔離測試沙盒（`dev test`）及變更集升版發布管線（`dev change` / `release-check` / `bump` / `index-patch`） |
| **`ast`** | Tier 1（`venv_group: ast`） | `core` | 多語言靜態語法樹與符號圖譜引擎：L0 Tree-sitter 結構大綱與無損切片、跨空間多字面值掃描（`grep`）與確定性 SQLite WAL L1 符號圖譜 |
| **`knowledge-db`** | Tier 0（純標準庫） | `core`、`ast`（選配 `agents-workflow`） | `kdb.docs://` 系統知識庫治理引擎：YAML Frontmatter 開放標籤雙表清冊、`D1`–`D4`＋下游 `checkers` 檢核、領域無關 `standards-docs` 與雙向領域詞典（`lexicon` / `means`） |
| **`agents-workflow`** | Tier 0（純標準庫） | `core`、`ast`（選配 `dev`、`vscode-support`） | 領域無關多代理工作流微內核：兩階段巨集編譯器、多宿主技能／入口發布器、Axiom-0 計畫 DAG 帳本引擎（`aw.*`）與佇列／待辦／路線圖工具 |
| **`agents-workflow-coding`** | Tier 0（純標準庫） | `core`、`ast`、`agents-workflow`、`knowledge-db` | 軟體工程工作流能力包：提供 `code.full`、`code.iterate`、`code.perf-loop`、純 SDK 門禁、7 類 `coding.*` 文檔分類與 `check_coding_docs`、研發標準與品質審計技能 |
| **`vscode-support`** | Tier 0（純標準庫） | `core`（選配 `dev`、`agents-workflow`、`knowledge-db`） | VS Code 官方工作區投影與 Route A 本地擴充底座：靜態同步 `.vscode/settings.json`、JSON Schemas、Pylance SDK 橋接與零執行期 npm 依賴之本地擴充（`ViewProtocol v1`） |
| **`gcp-support`** | Tier 0（純標準庫） | `core`（選配 `agents-workflow`、`knowledge-db`） | 通用 Google Cloud / Workspace 認證與傳輸底座：OAuth 2.0 User Loopback PKCE 憑證治理（`config.local://` 隔離）、增量 Scope 聯集聚合與呼叫端無狀態串流傳輸（`GcpTransport`） |
| **`gdrive-workspace`** | Tier 0（純標準庫） | `core`、`gcp-support`（選配 `agents-workflow`、`knowledge-db`、`vscode-support`） | Google Drive 協作工作區與異地備份：零預設顯式 Opt-in 空間（`/gdws_sync`）、Model B+ 非版控大檔路由、三向雜湊對帳、對稱安全隔離區與背景自動同步 |

> [!NOTE]
> 在九大第一方模組中，僅 **`ast`** 為含 `pip_dependencies`（`tree-sitter*`）之 Tier 1 模組，由 `core` 管理單一隔離虛擬環境；其餘八模組（含 `knowledge-db`、`vscode-support`、`gcp-support`、`gdrive-workspace`）皆為 100% Python 標準庫之 Tier 0 模組，無需額外虛擬環境即可直接運行。

---

## 3. 工作區 `./yscb/` 目錄拓撲

宿主倉庫根目錄包含 `yscb.py`、`yscb.config.json`（Git 追蹤之模組清冊；下游新專案 `init` 預設 `yscb_root: ".yscb"`、`default_provider: "https://dl.ysnaive.com/yscb"` 與自更新通道 `https://dl.ysnaive.com/yscb/yscb.py`，本母倉設定 `yscb_root: "./yscb"`、`default_provider: "./yscb/release"`）及選配本機覆寫 `yscb.config.local.json`（不入版控）；母倉核心工作區全部收斂於 `./yscb/`：

| 路徑 | 語意 URI Scheme | 版控與生命週期 | 職責說明 |
| :--- | :--- | :--- | :--- |
| `yscb/source/<mod>/` | `module.source://` | Git 追蹤（唯一源碼真理） | 母倉開發用模組原始碼、`manifest.json`、`contributes/` 與 `tests/` |
| `yscb/config/<mod>/` | `config://` | Git 追蹤（團隊共享） | 各模組專案級組態（`config.project.json`）與專案擴充宣告（`contribute.json`） |
| `yscb/config.local/<mod>/` | `config.local://` | 不入版控（本機持久化，`0o700`/`0o600`） | 本機環境覆寫與機密欄位（`config.local.json`），跨模組讀寫隔離 |
| `yscb/storage/<mod>/` | `storage://` | Git 追蹤（共享持久化） | 可入版控之模組共享資料（如 `storage://knowledge-db/lexicon.json`） |
| `yscb/storage.local/<mod>/` | `storage.local://` | 不入版控（本機持久化） | 模組專屬 SQLite WAL 資料庫（`ast/index.db`、`knowledge-db/index.db`）、Blob 倉與工作流編譯產物 |
| `yscb/.modules/<mod>/` | `module://` | 不入版控（唯讀運行態） | 經原子解包部署之已安裝模組運行產物；嚴禁手動修改 |
| `yscb/.build/` | `module.build://` | 不入版控（暫存） | `dev build` 本地打包之 `@build` 暫存產物 |
| `yscb/.cache/` | `cache://` | 不入版控（可重建快取） | Daemon 端點／鎖檔、單次審批權杖、飛行日誌、預編譯 `tasks.index.json` 與臨時快取 |
| `yscb/.venv/` | `yscb.venv://` | 不入版控（不可變雜湊池） | Tier 1 模組之 `<group>_<hash>` 隔離虛擬環境 |
| `yscb/.mirror/` | `module.mirror://` | 不入版控（本機鏡像） | 已下載套件快取，供離線 `reload` / `restore` 與 `rollback` 重建 |
| `yscb/.snapshots/` | `snapshot://` | 不入版控（唯讀快照） | `SnapshotVault` 自動留存之部署前組態與安裝快照（排除 `config.local`、`storage.local`、`.cache`） |
| `yscb/release/` | `module.release://` | 由 `dev` 託管（唯讀保護） | `dev` 模組貢獻之本地套件發布倉與 `index.json`（本母倉預設 `default_provider`） |

---

## 4. `kdb`（`docs/`）與 `plans/` 之 SSOT 邊界

| 載體系統 | 語意定位與納管空間 | 生命週期 | 適用內容 | 禁止混入 |
| :--- | :--- | :--- | :--- | :--- |
| **系統知識庫 (`docs/`)** | 現況唯一真理（SSOT），由 `kdb` 透過 `kdb.docs://`（`/docs` 空間）納管並執行 `D1`–`D4`＋下游 `checkers` 靜態檢核，依 7 類典範 `coding.*`（`overview`/`architecture`/`spec`/`design`/`reference`/`guide`/`adr`）分層維護 | 隨源碼與架構持續演進（Living Spec） | 全域定位、宏觀不變量、下游行為規格（`coding.spec`）、中觀設計、查表參考、操作指南與 `DESIGN_NOTES.md` 防坑邊界 | 歷史爭辯、修訂流水帳、未落地假設、大段原始碼貼文 |
| **領域詞典 (`kdb lexicon`)** | 雙源合併（模組 `contributes` + `storage://knowledge-db/lexicon.json`）雙向術語表 | 持續維護 | 專案專有名詞、縮寫、同義詞與關聯概念 | `DN-XX` 防坑編號、`DR-XX` 決策編號（引擎硬性拒收） |
| **計畫帳本 (`plans/`)** | 過程導向任務容器，由 `agents-workflow` 透過 `aw.plans://` / `aw.archived://` / `aw.roadmap://`（`/plans` 空間）與 Axiom-0 帳本驅動 | 執行期動態推進；歸檔至 `aw.archived://` 後**永久凍結唯讀** | 需求釐清、實作規格、測試紀錄、階段驗收與歷史決策脈絡 | 作為現行系統架構的唯一查詢入口 |
| **隨包使用者文檔** | `yscb/source/*/README.md`、`assets/*_guide.md`、倉庫根 `README.md` | 隨套件發布同步 | 下游安裝者面向之操作指南、組態說明與入門介紹 | 母倉內部設計備忘或未公開實作細節 |
| **里程碑報告 (`reports/`)** | 跨計畫關鍵節點之時間凍結敘事與實證總結（獨立於 `kdb` 託管之 `docs/`） | 撰寫完畢即封存，不隨後續源碼重寫 | 重大版本發版歷程、跨版本量化基準總評與交付 Checkpoint | 取代 `docs/` 作為現行系統規格查詢入口 |
