# 軟體工程 7 類典範文檔與雙層文檔對齊規範 (`coding-docs`)

本指南掛載於 @{skill}("standards-docs")，定義軟體工程領域透過 `contributes/knowledge-db.json` 註冊之 **7 類典範 `coding.*` 文檔分類**、**正式模組 `coding.spec` 伴生守門**與「中觀 `@{path}("kdb.docs://")` + 微觀 Docstrings」雙層對齊標準，適用於架構查閱、`code.p04` 衝擊盤點、`kdb.sync-docs` 檢核及 `code.p07` 結案審查。

---

## 1. 軟體工程 7 類典範 `coding.*` 文檔類型

知識庫按 `<Category>`（業務領域、模組或子系統路徑，如 `core` 或 `Render/Layout`）組織，將「讀者視角與用途」顯式區分為 7 類：

| `doc_type` | 核心用途與讀者視角 | 典型載體 (Carrier) | 維護守門重點 |
| :--- | :--- | :--- | :--- |
| **`coding.overview`** | 專案／模組總覽、職責邊界與閱讀導航（新進人員與 Agent 入口） | `docs/README.md`<br>`docs/_project/OVERVIEW.md`<br>`docs/<Category>/README.md` | 變更模組邊界或新增子專題時更新；正式模組須伴生 `coding.spec` |
| **`coding.architecture`** | 系統全域靜態拓撲、分層規則與跨模組單向依賴邊界（架構師視角） | `docs/_project/ARCHITECTURE.md` | 變更跨模組拓撲或核心依賴方向時同步更新 |
| **`coding.spec`** | **下游使用端規格書與使用者故事 SSOT**（明確定義預期外部行為、契約邊界與非預期疏失判準） | `docs/<Category>/spec.md`<br>`docs/<Category>/*_spec.md` | 作為外部呈現功能與 BUG 判定的唯一真理；公開行為變更時必先／同步對齊 |
| **`coding.design`** | 中觀內部實作設計、跨實體協同、資料流管線與狀態機（維護者視角） | `docs/<Category>/<topic>.md` | 理解與維護複雜控制流與內部不變量時查閱或獨立建檔 |
| **`coding.reference`** | 精確查表規格：CLI 旗標、Public API、Schema、錯誤碼與組態矩陣（查表視角） | `docs/_project/CLI_SPECIFICATION.md`<br>`docs/<Category>/reference.md` | 異動 CLI 旗標、組態欄位或公開 Schema 時同步更新 |
| **`coding.guide`** | 人因操作指南：安裝、設定、部署、遷移與排錯操作流程（操作者視角） | `docs/<Category>/*_guide.md`<br>`docs/_project/*_guide.md` | 變更上手流程、環境配置或遷移手冊時更新 |
| **`coding.adr`** | 架構決策紀錄與防坑設計備忘（`DN-XX` + `[!CAUTION]`，記錄反直覺妥協與平台限制） | `docs/<Category>/DESIGN_NOTES.md` | 修改既有複雜模組前必讀；僅錄防坑與重大取捨，嚴禁淪為流水帳 |

### 正式模組 `coding.spec` 伴生規則 (`coding.missing_spec`)

- 凡位於 `@{path}("kdb.docs://")` 下之 `<Category>/README.md`（排除根目錄 `README.md` 與 `_project/` 子樹，支援多層 `<Category>`），若其 Frontmatter 為 `doc_type: "coding.overview"`、`status` 屬 `active` 或 `draft`，且宣告非空 `source_paths`，即視為**正式模組入口**。
- 每個正式模組入口**必須**於同 `<Category>/` 目錄子樹下存在至少 1 份 `active`/`draft` 之 `coding.spec` 文檔，或於 `related_docs` 連結既有 `coding.spec` 文檔。
- 本規則由 `agents-workflow-coding.check_coding_docs` 自動於 `kdb docs check` 與 `kdb.sync-docs` 執行：缺漏時預設發出 `WARN`（`CUSTOM_RULE:coding.missing_spec`），於 `--strict` 模式升級為 `ERROR`。

---

## 2. 軟體雙層文檔對齊規範 (Two-Tier Alignment)

軟體研發採用「中觀 `@{path}("kdb.docs://")` + 微觀 Docstrings」雙層對齊（過程脈絡留存於 `@{path}("aw.plans://")` 與 `@{path}("aw.archived://")`）：

1. **中觀層（系統知識庫 `@{path}("kdb.docs://")`）**：
   - 依 §1 七類典範分層撰寫，避免將下游使用規格（`coding.spec`）與內部實作剖析（`coding.design`）或防坑備忘（`coding.adr`）混寫於單一膨脹長文。
   - **嚴禁複製大段源碼實作**：實作細節以源碼為唯一真理，中觀文檔以契約表格、狀態轉移矩陣或垂直 Mermaid 圖（`TD` / `sequenceDiagram`）表達，避免源碼修改後文檔瞬間過期。
2. **微觀層（Public API Docstrings 與 Why-Driven 註解）**：
   - **公開介面契約**：所有新增或異動之 Public API（類別、函式、DTO、CLI Task）必須具備精準 Docstring，說明職責、參數約束、回傳保證與顯式例外。
   - **Why-Driven 動機註解**：僅針對非顯而易見的不變量、競態防禦或相容妥協撰寫「為何如此」註解；**嚴禁在生產源碼或 Docstring 留存 `FR-XX`、`EC-XX`、`DR-XX`、`REV-XX`、`D1~D5`、`S1~S6` 等工單或審計編號**。

---

## 3. 與軟體研發工作流對接 (`code.p04`、`kdb.sync-docs` & `code.p07`)

- **動刀前盤點（`code.p04`）**：於實作計畫雙層文檔衝擊表預先標明須新增／修改／免更之 `coding.*` 文檔載體與 Public API Docstrings 目標。
- **連結與規則檢核（`kdb.sync-docs`）**：通過 `code.p06` 後依 `kdb.sync-docs` 檢核受波及託管文檔、`D1`–`D4` 錨點與 `coding.missing_spec` 伴生規則。
- **結案驗收（`code.p07`）**：依上表 7 類規範、雙層載體與 `author_guide_and_checklist.md` 自檢清單逐項核對，確認零死鏈、零大段貼碼、零工單註解殘留，再勾選 `P07_walkthrough.md` 結案核對清單。
