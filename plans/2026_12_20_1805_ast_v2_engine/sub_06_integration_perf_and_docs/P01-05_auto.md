# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：全場景端到端驗收、外部平權擴充、效能基準與模組文檔收口 (`sub_06_integration_perf_and_docs`)  
> 建立日期：2026-12-21  
> 所屬主計畫：2026_12_20_1805_ast_v2_engine  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 外部語言與方言平權擴充實證 | 驗證零 `if language ==` 內核憲法、外部模組注入 `parser_task`、`post_parse_tasks`（`decl_sig_hash` 更新且 `query_regions` 零觸發）與 `aw-markdown`（`extensions=()`）顯式方言。 | P0 | [P00:DR-02] |
| **FR-02** | 全場景 CLI 12 子命令 E2E、Daemon 併發與效能基準 | 透過真實子行程 `yscb.py` 驗證 12 支子命令、`--json` 純度、歧義退出碼 `1`、`ast.bg_sync` `background_only=True` 契約與 40 檔工作區 `body_only` 單檔快路徑增量同步。 | P0 | [P00:DR-02] |
| **FR-03** | 模組文檔與 `agents-workflow` 插槽交付 | 建立 `ast/README.md`、`ast/assets/usage_guide.md` 與 `ast/contributes/agents-workflow.json`，通過 `dev check`、`dev test --all-scopes` 與 `verify_repo_meta.py`。 | P0 | [P00:DR-01], [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 外部模組註冊 `post_parse_tasks` 後呼叫 `ast.query_regions` | `query_regions` 跳過符號樹建構與所有 `post_parse_tasks`，呼叫次數嚴格為 `0`。 |
| **EC-02** | 終端執行 `yscb ast find --json` 與歧義 `yscb ast callers close` | `--json` stdout 為純合法 JSON 零雜訊；歧義選擇器回傳非零退出碼 `1`。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 全量回歸與資源安全 | `dev check dev`、`dev check ast`、`dev test dev --all-scopes`、`dev test ast --all-scopes` 與 `verify_repo_meta.py` 全綠，全程 `0 ResourceWarning`。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `contributes/agents-workflow.json` 在 `agents-workflow` 尚未落地於 `core_v2` 前由 Core 2.0 Contributes 聚合器安全保留，不應觸發 `dev check` 警告。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
External Donor Module / CLI subprocess / Daemon hot path
  -> ast 2.0 (L0 + L1 + 12 CLI subcommands)
  -> Full automated verification (Unit + Integration + E2E + Perf) -> P06 Checkpoint for Windows UX
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/ast/README.md` | New | `ast 2.0` Tier-2 模組架構、SDK、CLI 與擴充手冊 |
| `core_v2/yscb/source/ast/assets/usage_guide.md` | New | 供 `agents-workflow` `HOW_TO_YSCB_MODULES` 插槽匯入之精簡速查卡 |
| `core_v2/yscb/source/ast/contributes/agents-workflow.json` | New | 宣告式註冊 `HOW_TO_YSCB_MODULES` 插槽插入項 |
| `core_v2/yscb/source/ast/tests/test_e2e_scenarios_and_extensions.py` | New | 憲法自審、外部平權擴充、CLI 12 子命令 E2E、Daemon 訂閱契約與 `body_only` 效能基準 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `body_only` 效能測試於 `/tmp` 40 檔工作區實測並驗證 `relink_mode == "body_only"`、`parsed_files == 1`、`rewritten_edge_files <= 1` 與低延遲表現，並於 `P06_test_plan.md` 提供 Windows NTFS 實機複測指令。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

- 無新增公開 Python API（嚴格鎖定 `yscb.ast.sdk` 10 支 `TaskRef` 與 `AST_EXTENSION_POINTS` 雙扁平擴充點）。
- 新增宣告式貢獻：`contributes/agents-workflow.json` -> `inserts[token="HOW_TO_YSCB_MODULES", mode="below", uri="module://ast/assets/usage_guide.md"]`。
- **錯誤與例外契約 (Error & Exception Contracts)**：沿用既有 `ExitCodeProvider` 與 `YscbError` 契約。
- **階段決策紀錄**：`[P03:DR-01]` CLI E2E 透過真實子行程驗證 `yscb.py` 入口之 stdout/stderr 分離與退出碼傳遞。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-03 完整覆蓋 `ast.md §6` 全部 5 項防退化門禁。
- [x] **邊界防護**：EC-01 ~ EC-02 驗證 `query_regions` 零觸發 `post_parse_tasks` 與 `--json` 純淨度。
- [x] **依賴純淨**：無新增第三方套件，零觸碰 1.x 主線與 `.vscode/settings.json`。
- **靈魂拷問與防護解法**：若外部模組尚未安裝 `agents-workflow`，`dev check` 與 `dev build` 仍需 0 FAIL / 0 WARN 通過；實作後將以 `dev test ast --all-scopes` 實證。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **中觀 (Meso)** | `core_v2/yscb/source/ast/README.md` | New | 模組定位、10 支 SDK 原語、12 支 CLI 指令與 `contributes/ast.json` 擴充範例 |
| **中觀 (Meso)** | `core_v2/yscb/source/ast/assets/usage_guide.md` | New | Agent 讀碼與靜態影響面分析速查卡 |

- **決策定稿**：**[P04:DR-01]** 確認 `sub_06` 規格定稿，進入實作並推進至 `P06` 驗收守門。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：撰寫 `ast/README.md`、`ast/assets/usage_guide.md` 與 `ast/contributes/agents-workflow.json`
- [x] **TASK-02**：撰寫 `tests/test_e2e_scenarios_and_extensions.py`（憲法自審、外部平權擴充、CLI 12 子命令 E2E、Daemon 訂閱契約與 `body_only` 效能基準）
- [x] **TASK-03**：執行全量回歸（`dev test dev --all-scopes`、`dev test ast --all-scopes`、`verify_repo_meta.py`）並完成 `P06_test_plan.md` 待 Windows UX 驗收

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-02 | Minor | CLI E2E 檢出 `custom_parsers.py:refine_markdown_items` 原僅提取含 `.`/`_` 之反引號識別符而遺漏 PascalCase 類別名（如 `` `DiskStore` ``）；已順手補齊 CamelCase 判定 | 已修正並通過全量 25/25 測試 |
