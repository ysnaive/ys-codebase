---
doc_type: "coding.overview"
status: "active"
source_paths:
  - "yscb.py"
  - "yscb.config.json"
  - "yscb/config/core/config.project.json"
  - "yscb/config/core/contribute.json"
  - "yscb/config/knowledge-db/contribute.json"
  - "yscb/config/agents-workflow/contribute.json"
related_docs:
  - "./_project/OVERVIEW.md"
  - "./_project/ARCHITECTURE.md"
  - "./_project/CLI_SPECIFICATION.md"
  - "./_project/GUIDE.md"
  - "./core/README.md"
  - "./dev/README.md"
  - "./ast/README.md"
  - "./knowledge-db/README.md"
  - "./agents-workflow/README.md"
  - "./vscode-support/README.md"
  - "./gcp-support/README.md"
  - "./gdrive-workspace/README.md"
last_updated: "2026-12-27"
---

# YS-Codebase 2.0 系統知識庫 (`docs/`)

本目錄為 **YS-Codebase 2.0 (`ys-codebase`)** 生態系母倉之**現況單一真理（SSOT）內部架構與模組知識庫**，由 `knowledge-db` 2.0 透過 `kdb.docs://`（空間 `/docs`）納管，並受 `D1`–`D4`＋`agents-workflow-coding.check_coding_docs` 靜態檢核守護。

> [!IMPORTANT]
> 本知識庫僅記載當前客觀系統事實、外部行為契約與架構不變量；任務推進帳本與歷史決策脈絡留存於 `aw.plans://` 與唯讀歸檔 `aw.archived://`；下游使用者入門手冊維護於根目錄 `README.md` 及各模組隨包 `README.md` 與 `assets/*_guide.md`。

---

## 1. 專案全域文檔 (`_project/`)

| `doc_type` | 文檔 | 定位與涵蓋主題 |
| :--- | :--- | :--- |
| `coding.overview` | [生態系總覽 (`OVERVIEW.md`)](./_project/OVERVIEW.md) | 2.0 生態系定位、6 大核心模組依賴 DAG、工作區 `./yscb/` 拓撲與 `kdb.docs://` / `aw.plans://` SSOT 邊界 |
| `coding.architecture` | [系統架構與跨領域不變量 (`ARCHITECTURE.md`)](./_project/ARCHITECTURE.md) | 6 域單向依賴、三層邏輯空間與 Scheme B VFS、2×2 組態、`Contributes` 2.0、Warm/Cold 派發、4×3 權限守門與 `Honest-but-Buggy` 基準 |
| `coding.reference` | [全域 CLI 介面規格 (`CLI_SPECIFICATION.md`)](./_project/CLI_SPECIFICATION.md) | 頂層命令拓撲、全域旗標、`--json` `TaskOutcome` 封包、標準退出碼矩陣與 `CallerMode` 環境變數契約 |
| `coding.guide` | [母倉研發與維運操作指南 (`GUIDE.md`)](./_project/GUIDE.md) | Day-0 冷自舉、Track A `@build` 熱部署、多宿主工作流編譯發布、`kdb` 治理閉環與常見排錯處置 |

---

## 2. 核心模組 7 類文檔全景矩陣

全倉系統知識庫依 7 類 `coding.*` 讀者視角拆分（`agents-workflow` 與 `agents-workflow-coding` 同歸 `docs/agents-workflow/`）：

| 領域／模組（層級） | `coding.overview` | `coding.spec` | `coding.design` | `coding.reference` | `coding.guide` | `coding.adr` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`core`**（Tier 0） | [README](./core/README.md) | [spec](./core/spec.md) | [foundation](./core/foundation.md)<br>[filesystem](./core/filesystem.md)<br>[metadata](./core/metadata.md)<br>[packaging](./core/packaging.md)<br>[execution](./core/execution.md)<br>[surface](./core/surface.md) | [reference](./core/reference.md) | [guide](./core/guide.md) | [DESIGN_NOTES](./core/DESIGN_NOTES.md) |
| **`dev`**（Tier 0） | [README](./dev/README.md) | [spec](./dev/spec.md) | [toolchain](./dev/toolchain.md) | [reference](./dev/reference.md) | 見 [_project/GUIDE](./_project/GUIDE.md) | [DESIGN_NOTES](./dev/DESIGN_NOTES.md) |
| **`ast`**（Tier 1） | [README](./ast/README.md) | [spec](./ast/spec.md) | [engine](./ast/engine.md) | [reference](./ast/reference.md) | — | [DESIGN_NOTES](./ast/DESIGN_NOTES.md) |
| **`knowledge-db`**（Tier 0） | [README](./knowledge-db/README.md) | [spec](./knowledge-db/spec.md) | [governance](./knowledge-db/governance.md) | [reference](./knowledge-db/reference.md) | — | [DESIGN_NOTES](./knowledge-db/DESIGN_NOTES.md) |
| **`agents-workflow`** + **`agents-workflow-coding`**（Tier 0） | [README](./agents-workflow/README.md) | [spec](./agents-workflow/spec.md)<br>[coding_pack_spec](./agents-workflow/coding_pack_spec.md) | [compiler](./agents-workflow/compiler.md)<br>[plan_engine](./agents-workflow/plan_engine.md)<br>[coding_pack](./agents-workflow/coding_pack.md) | [reference](./agents-workflow/reference.md) | 見 [_project/GUIDE](./_project/GUIDE.md) | [DESIGN_NOTES](./agents-workflow/DESIGN_NOTES.md) |
| **`vscode-support`**（Tier 0） | [README](./vscode-support/README.md) | [spec](./vscode-support/spec.md) | [design](./vscode-support/design.md) | [reference](./vscode-support/reference.md) | — | [DESIGN_NOTES](./vscode-support/DESIGN_NOTES.md) |
| **`gcp-support`**（Tier 0） | [README](./gcp-support/README.md) | [spec](./gcp-support/spec.md) | — | — | — | — |
| **`gdrive-workspace`**（Tier 0） | [README](./gdrive-workspace/README.md) | [spec](./gdrive-workspace/spec.md) | — | — | — | — |

---

## 3. 7 類 `coding.*` 讀者視角導航

| `doc_type` | 讀者視角 | 何時查閱或維護 |
| :--- | :--- | :--- |
| **`coding.overview`** | 入口導覽 | 了解模組職責、依賴位置與子文檔地圖 |
| **`coding.architecture`** | 系統架構師 | 核對跨模組單向依賴、語意空間與安全不變量 |
| **`coding.spec`** | 下游使用者／驗收者 | 判定外部可觀測行為、預期契約與非預期 BUG 邊界 |
| **`coding.design`** | 模組維護者 | 理解內部資料結構、管線狀態機與跨實體協同機制 |
| **`coding.reference`** | 精確查表者 | 查詢 CLI 旗標、組態欄位、擴充點 Schema、錯誤碼與 SDK 簽名 |
| **`coding.guide`** | 操作／維運者 | 執行自舉、安裝部署、熱更新或故障排除標準步驟 |
| **`coding.adr`** | 改碼防坑審查者 | 修改既有模組前必讀 `DESIGN_NOTES.md`（`DN-XX` + `[!CAUTION]`） |

---

## 4. 知識庫治理與查閱速查

- **盤點託管清冊**：`python yscb.py kdb docs list --scope=managed --full --cold`
- **執行嚴格靜態檢核（`D1`–`D4` + `coding.missing_spec`）**：`python yscb.py kdb docs check --strict --cold`
- **查詢雙向領域詞典**：`python yscb.py kdb means <term...>`
- **母倉改碼前置攔截**：修改任一 `yscb/source/<mod>/` 或根目錄 `yscb.py` 前，依 `AGENTS.md` §2 路由載入 `dev-mod-guardrails` 樞紐並僅讀取對應 `./references/<mod>.md`，同時核對該模組 `spec.md` 與 `DESIGN_NOTES.md`。
