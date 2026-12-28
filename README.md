# YS-Codebase 2.0 (`ys-codebase`)

> 面向 AI Agent 協同開發的 **Python 3.11+** 模組化 CLI 微內核與生態系工具鏈：以 100% Python 標準庫打造超薄啟動器（`yscb.py`）與六域微內核（`core`），將檔案隔離、邏輯空間、組態擴充、套件與 `.venv` 隔離、常駐熱派發與四級安全守門統一收斂於核心，讓下游模組專注於純粹的領域能力。

> [!IMPORTANT]
> ### AI Agent Onboarding 指引
> 導入或維護專案時，請先參閱下方 **[4. 5 分鐘快速上手與 AI Agent 導入](#4-5-分鐘快速上手與-ai-agent-導入)**；執行工作流目標設定或組態寫入前，先向開發者確認目錄路徑與目標平台（`antigravity` / `claude` / `opencode` / `codex`）。就緒後可透過 **`/how-to-config-yscb`**（組態診斷與空間對齊）與 **`/how-to-yscb`**（工作流與工具導覽）快速掌握最佳實踐。

---

## 1. 系統架構全景 (Architecture Overview)

YS-Codebase 2.0 採「控制反轉（IoC）、萬物皆 `Task`、單點派發收斂」架構，由純標準庫啟動器 `yscb.py`、六大正交功能域微內核 `core`（內建常駐 Daemon 與 SQLite WAL 邏輯空間）與八個第一方生態模組組成：

```mermaid
graph TD
    Host["超薄啟動器 yscb.py (純 Python 3.11+ 標準庫)"]

    subgraph Core ["core (Tier 0 — 六大正交功能域微內核)"]
        D12["foundation + filesystem (Scheme B VFS / SQLite WAL Space)"]
        D34["metadata (2x2 Config / Contributes 2.0) + packaging (不可變 .venv 池)"]
        D56["execution (RuntimeDispatcher / Warm Daemon) + surface (CLI / SDK)"]
    end

    subgraph Ecosystem ["2.0 第一方生態模組"]
        Dev["dev (Tier 0 — 靜態守門 / 沙盒測試 / 發布)"]
        AST["ast (Tier 1 — Tree-sitter L0 切片 / L1 符號圖譜)"]
        KDB["knowledge-db (Tier 0 — Frontmatter 文檔治理 / 詞典)"]
        AW["agents-workflow (Tier 0 — 巨集編譯 / 4 宿主發布 / Plan DAG)"]
        AWC["agents-workflow-coding (Tier 0 — 軟體研發工作流與門禁包)"]
        VS["vscode-support (Tier 0 — VS Code 工作區投影 / Route A 本地擴充)"]
        GCP["gcp-support (Tier 0 — Google OAuth 2.0 憑證與串流傳輸)"]
        GDWS["gdrive-workspace (Tier 0 — Google Drive 協作工作區 / Model B+)"]
    end

    Host --> Core
    Dev --> Core
    AST --> Core
    KDB --> Core
    KDB --> AST
    AW --> Core
    AW --> AST
    AWC --> Core
    AWC --> AST
    AWC --> AW
    AWC --> KDB
    VS --> Core
    GCP --> Core
    GDWS --> Core
    GDWS --> GCP
```

---

## 2. 第一方模組清冊 (Ecosystem Modules)

在九大第一方模組中，僅 **`ast`** 為含第三方依賴（`tree-sitter*`）之 **Tier 1** 模組，由 `core` 管理獨立雜湊 `.venv`；其餘八模組（含 `knowledge-db`、`vscode-support`、`gcp-support`、`gdrive-workspace`）皆為 100% Python 標準庫之 **Tier 0** 模組，無需虛擬環境即可直接運行。

| 模組 ID | 層級 | 必要依賴 | 核心定位與能力 | 隨包手冊（安裝後） | 內部架構知識庫 |
| :--- | :---: | :--- | :--- | :--- | :--- |
| **`core`** | Tier 0 | 無 | 六域微內核：Scheme B 語意 VFS、三層 SQLite WAL 邏輯空間、2×2 組態矩陣、`Contributes` 2.0、不可變 `.venv` 池、單點派發、每工作區常駐 Daemon、統一體檢（`doctor`）、零匯入 CLI 與雙層 SDK | `module://core/README.md` | [docs/core/README.md](./docs/core/README.md) |
| **`dev`** | Tier 0 | `core` | 模組研發工具鏈：腳手架生成（`create`）、靜態與契約檢查（`check`）、隔離兩層沙盒測試（`test`）、確定性打包（`build` / `build --release`）與變更集升版發布（`change` / `release-check` / `bump` / `index-patch`） | `module://dev/README.md` | [docs/dev/README.md](./docs/dev/README.md) |
| **`ast`** | Tier 1 | `core` | 10 語言 Tree-sitter 引擎：L0 零鎖大綱（`outline`）與無損切片（`slice`）、跨空間多字面值掃描（`grep`）、確定性 SQLite WAL L1 符號圖譜與拓撲追蹤（`find` / `refs` / `callers` / `callees` / `impact` / `hierarchy` / `traverse`） | `module://ast/README.md` | [docs/ast/README.md](./docs/ast/README.md) |
| **`knowledge-db`** | Tier 0 | `core`、`ast` | 純標準庫 `kdb.docs://` 文檔治理與詞典引擎：開放標籤託管／未託管雙表清冊（`docs list`）、`D1`–`D4`＋下游 `checkers` 靜態檢核（`docs check`）、領域無關 `standards-docs`、雙向領域詞典（`means` / `lexicon`）與 `kdb.sync-docs` 門禁 | `module://knowledge-db/README.md` | [docs/knowledge-db/README.md](./docs/knowledge-db/README.md) |
| **`agents-workflow`** | Tier 0 | `core`、`ast` | 領域無關多代理工作流微內核：統一 `aw.*` 語意空間、兩階段巨集編譯器（`compile` / `release`）、4 宿主投影（`antigravity`、`claude`、`opencode`、`codex`）、Axiom-0 計畫 DAG 帳本（`plan`）與 `todo` / `roadmap` / `queue` | `module://agents-workflow/README.md` | [docs/agents-workflow/README.md](./docs/agents-workflow/README.md) |
| **`agents-workflow-coding`** | Tier 0 | `core`、`ast`、`agents-workflow`、`knowledge-db` | 軟體工程工作流能力包：提供 `code.full`、`code.iterate`、`code.perf-loop`、純 SDK 門禁、7 類 `coding.*` 文檔分類與 `check_coding_docs` 伴生檢核，以及品質審計技能（`manual-ast`、`standards-testing`、`code-audit`、`test-audit`） | `module://agents-workflow-coding/README.md` | [docs/agents-workflow/README.md](./docs/agents-workflow/README.md) |
| **`vscode-support`** | Tier 0 | `core` | VS Code 工作區投影與 Route A 本地擴充底座：同步 `.vscode/settings.json`、JSON Schemas、Pylance SDK 型別橋接（`typings/yscb/`）與零執行期 npm 依賴之本地擴充（`ViewProtocol v1`） | `module://vscode-support/README.md` | [docs/vscode-support/README.md](./docs/vscode-support/README.md) |
| **`gcp-support`** | Tier 0 | `core` | 通用 Google Cloud / Workspace 認證與傳輸底座：OAuth 2.0 User Loopback PKCE 憑證治理（`config.local://` 隔離）、增量 Scope 聯集聚合與呼叫端無狀態串流傳輸（`GcpTransport`） | `module://gcp-support/README.md` | [docs/gcp-support/README.md](./docs/gcp-support/README.md) |
| **`gdrive-workspace`** | Tier 0 | `core`、`gcp-support` | Google Drive 協作工作區與異地備份：零預設顯式 Opt-in 空間（`/gdws_sync`）、Model B+ 非版控大檔路由、三向雜湊對帳（`sync`）、對稱安全隔離區與背景自動同步（`watch`） | `module://gdrive-workspace/README.md` | [docs/gdrive-workspace/README.md](./docs/gdrive-workspace/README.md) |

> [!NOTE]
> 隨時可透過 `python yscb.py uri resolve module://<mod>/README.md`（或查看 `assets/usage_guide.md`、`assets/config_guide.md`）取得任一已安裝模組隨包手冊的實體路徑。

---

## 3. 工作區目錄拓撲 (`./yscb/`)

宿主專案根目錄放置單檔入口 `yscb.py` 與 Git 追蹤錨點 `yscb.config.json`（選配本機覆寫 `yscb.config.local.json` 不入版控）；所有引擎狀態與組態收斂於 `./yscb/`（由 `yscb_root` 指定）：

| 路徑 | 語意 URI | 版控屬性 | 用途說明 |
| :--- | :--- | :---: | :--- |
| `yscb/config/<mod>/` | `config://` | Git 追蹤 | 團隊共享模組組態（`config.project.json`）與專案擴充宣告（`contribute.json`） |
| `yscb/config.local/<mod>/` | `config.local://` | 不入版控 | 本機個人覆寫與機密欄位（`config.local.json`，POSIX `0o700`/`0o600` 且跨模組隔離） |
| `yscb/storage/<mod>/` | `storage://` | Git 追蹤 | 可入版控之模組持久化資料（如 `storage://knowledge-db/lexicon.json` 領域詞典） |
| `yscb/storage.local/<mod>/` | `storage.local://` | 不入版控 | 模組專屬 SQLite WAL 資料庫（`ast/index.db`、`knowledge-db/index.db`）與工作流編譯產物 |
| `yscb/source/<mod>/` | `module.source://` | Git 追蹤 | 模組研發原始碼（母倉或自建擴充模組工作區） |
| `yscb/.modules/` | `module://` | 不入版控 | 原子部署之已安裝模組運行空間（唯讀黑盒，嚴禁手動修改） |
| `yscb/.venv/` | `yscb.venv://` | 不入版控 | Tier 1 模組之不可變雜湊隔離虛擬環境池（`<group>_<hash>`） |
| `yscb/.cache/` | `cache://` | 不入版控 | 常駐 Daemon 端點、預編譯 `tasks.index.json`、飛行日誌與可重建暫存快取 |
| `yscb/.build/`、`.mirror/`、`.snapshots/` | `module.build://` 等 | 不入版控 | `@build` 打包暫存、離線套件鏡像與部署前組態快照（`SnapshotVault`） |

> 模組貢獻之語意空間涵蓋知識庫 `kdb.docs://`（預設 `project://docs`）、工作流 `aw.plans://` / `aw.archived://` / `aw.roadmap://` / `aw.standard://` / `aw.template://`，以及本地發布倉 `module.release://`；完整清單可透過 `python yscb.py uri list` 檢視。

---

## 4. 5 分鐘快速上手與 AI Agent 導入

**環境需求**：**Python 3.11+**（核心零第三方套件依賴，跨 Windows / Linux / macOS）。

### 4.1 下游專案初始化與還原

單檔啟動器 `yscb.py` 預設遠端套件來源為 `https://dl.ysnaive.com/yscb`，自更新通道為 `https://dl.ysnaive.com/yscb/yscb.py`（新專案預設 `yscb_root` 為 `.yscb`，可透過 `--yscb-root=./yscb` 自訂；本母倉使用 `./yscb`）：

```bash
# 1. 下載單檔啟動器並初始化新專案（自 https://dl.ysnaive.com/yscb 拉取 core 並建立 .yscb/ 與 yscb.config.json）
curl -fsSL https://dl.ysnaive.com/yscb/yscb.py -o yscb.py
python3 yscb.py init

# 2. Clone 既有專案後一鍵還原 yscb.config.json 宣告之所有模組（常規還原已由 core.restore_default 規則放行，或於首次指令透過懶核驗自動補齊）
python3 yscb.py restore

# 3. 單一指令統一診斷核心與全體已安裝下游模組健康狀態（純本地零網路，附修復指令）
python3 yscb.py doctor
python3 yscb.py status
python3 yscb.py uri check

# 4. 更新單檔啟動器 yscb.py（自 https://dl.ysnaive.com/yscb/yscb.py 下載並自動驗證 SHA-256 與語法）
python3 yscb.py self-update
```

### 4.2 本生態系母倉 Day-0 開發自舉

全新 Clone 本倉庫（`yscb/.modules/` 尚未存在）時，先冷種子最小自舉對（`core` + `dev`），再以標準 `@build` 流程熱部署其他開發中模組：

```bash
# Day-0 冷種子 core + dev（已自舉時自動略過並以狀態碼 0 退出）
python3 scripts/bootstrap_cabin.py

# 日常本機打包與熱部署（命中 dev 貢獻之 gated_allow_rules，無需額外 --approve）
python3 yscb.py dev build <module>
python3 yscb.py install <module>@build --force
```

### 4.3 AI Agent 工作流目標設定與發布 (`agents-workflow`)

```bash
# 查看已註冊與啟用中的宿主投影目標（支援 antigravity / claude / opencode / codex）
python3 yscb.py aw target list

# 設定目標宿主並編譯發布入口規則、標準手冊與技能目錄
python3 yscb.py aw target set antigravity
python3 yscb.py aw compile
python3 yscb.py aw release
```

> [!TIP]
> 發布完成後，直接在 AI Agent 對話中呼叫 **`/how-to-config-yscb`** 盤點組態與空間映射，或呼叫 **`/how-to-yscb`** 依已安裝模組展開互動式工作流導覽。

---

## 5. 核心 CLI 速查與四級安全模型

預設走每工作區常駐 **Warm Daemon** 熱派發（`HYBRID`，首次按需自動背景拉起）；附加 `--cold` 可強制單次隔離冷啟動，附加 `--json` 可輸出嚴格單一 JSON `TaskOutcome`。

### 5.1 核心與生態模組常用指令速查

| 領域 | 常用指令 | 說明 |
| :--- | :--- | :--- |
| **`core` 工作區與套件** | `python3 yscb.py doctor` / `status` / `list`<br>`python3 yscb.py install <mod>` / `update` / `remove <mod>`<br>`python3 yscb.py daemon start\|stop\|status\|reload`<br>`python3 yscb.py config inspect <mod>` / `fs status` / `uri list` | 執行統一體檢、檢視狀態、管理模組生命週期、操作常駐 Daemon、檢視脫敏組態、邏輯空間與語意 URI |
| **`ast` 程式碼檢索** | `python3 yscb.py ast grep "<詞1>" "<詞2>"`<br>`python3 yscb.py ast find "<symbol>"` / `outline <file...>`<br>`python3 yscb.py ast slice "<file>::<fqn>" -p body\|skeleton`<br>`python3 yscb.py ast refs\|callers\|callees\|impact "<sel>"` | 跨空間多字面值掃描、符號檢索、零鎖大綱與無損切片、跨檔引用與影響面追蹤（`ast clean` 為 `[CONDITIONAL]` + `COLD_ONLY`） |
| **`knowledge-db` 文檔與詞典** | `python3 yscb.py kdb docs list [prefix]`<br>`python3 yscb.py kdb docs check [prefix] --strict`<br>`python3 yscb.py kdb means <term...>`<br>`python3 yscb.py kdb lexicon add "<term>" -d "<定義>"` | 盤點託管／未託管文檔清冊、執行 `D1`–`D4` 靜態連結與符號錨點檢核、查詢與維護雙向領域詞典（`kdb clean` 為 `[CONDITIONAL]` + `COLD_ONLY`） |
| **`agents-workflow` 工作流** | `python3 yscb.py aw compile` / `aw release`<br>`python3 yscb.py aw plan status\|new\|add\|check\|resume`<br>`python3 yscb.py aw todo` / `aw roadmap` / `aw queue` | 編譯發布多宿主規則與技能、推進 Axiom-0 單一前沿計畫帳本與門禁（含 `agents-workflow-coding` 之 `code.full` / `code.iterate` / `code.perf-loop`） |
| **`dev` 模組研發** | `python3 yscb.py dev create <name>` / `dev check <mod> --strict`<br>`python3 yscb.py dev test <mod>`<br>`python3 yscb.py dev build <mod> [--release]` / `dev bump --dry-run` | 骨架生成、靜態紅線檢核、兩層隔離沙盒測試、本地 `@build` 或無副作用 `--release` 確定性打包與變更集升版發布管線 |
| **`vscode-support` IDE 投影** | `python3 yscb.py vscode status` / `vscode sync` / `vscode revert` | 檢視、同步或可逆還原 `.vscode/settings.json`、JSON Schemas、Pylance SDK 橋接與 Route A 本地擴充 |
| **`gcp-support` 雲端憑證** | `python3 yscb.py gcp auth status\|login\|logout` | 管理本機隔離之 Google OAuth 2.0 User 憑證與增量 Scope 聚合 |
| **`gdrive-workspace` 雲端協作** | `python3 yscb.py gdrive-workspace init\|status\|sync\|watch\|clean` | 綁定 Drive 根目錄、三向雜湊對帳同步、背景監控與安全隔離區清理 |

### 5.2 四級安全守門與 `gated_allow_rules`

| 安全等級 | 行為與守門規則 | 典型指令 |
| :--- | :--- | :--- |
| **`[SAFE]`** | 唯讀查詢、狀態檢視與靜態檢核，直接放行 | `doctor`、`status`、`list`、`ast outline/grep`、`kdb docs check`、`aw compile`、`dev check` |
| **`[CONDITIONAL]`** | 具可逆副作用之組態、建置、清庫與歸檔操作，滿足前置條件即可執行 | `config set`、`aw target set`、`aw plan archive`、`ast clean`、`kdb clean`、`dev build [--release]` |
| **`[GATED]`** | **預設拒絕**：人類互動終端提示 `[y/N]`；非互動／Agent 模式簽發 300 秒單次 `--approve=<token>`（綁定參數雜湊，焚毀即失效）；命中 `gated_allow_rules`（如 `core.restore_default` 常規 `restore`、`dev.install_local_build` 本地 `install <mod>@build`、`dev.bump_dry_run` `dev bump --dry-run`）或 `security.gated_allow_patterns` 時自動降級直通 | `install`、`update`、`remove`、`restore`、`aw plan override`、`dev bump` |
| **`[CRITICAL]`** | **僅限人類互動終端**：嚴禁 `--approve=<token>` 與白名單降級，非 TTY／Agent／CI 一律硬性阻斷，須於真實終端輸入確認詞組 | `purge`、`rollback` |

---

## 6. 知識庫、變更日誌與歷史封存

- **系統知識庫（SSOT 內部架構手冊）**：
  - [知識庫總入口 (`docs/README.md`)](./docs/README.md)
  - [2.0 生態系總覽 (`docs/_project/OVERVIEW.md`)](./docs/_project/OVERVIEW.md)
  - [宏觀系統架構與跨領域不變量 (`docs/_project/ARCHITECTURE.md`)](./docs/_project/ARCHITECTURE.md)
  - [全域 CLI 介面規格 (`docs/_project/CLI_SPECIFICATION.md`)](./docs/_project/CLI_SPECIFICATION.md)
  - [母倉研發與維運操作指南 (`docs/_project/GUIDE.md`)](./docs/_project/GUIDE.md)
- **版本演進**：[CHANGELOG.md](./CHANGELOG.md)
- **1.x 歷史封存**：YS-Codebase 1.x 完整終版源碼、文檔與變更日誌永久保存於 `legacy/1.x` 分支。
