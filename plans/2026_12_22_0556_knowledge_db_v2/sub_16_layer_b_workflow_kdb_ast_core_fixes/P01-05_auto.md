# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_16_layer_b_workflow_kdb_ast_core_fixes  
> 建立日期：2026-12-23  
> 所屬主計畫：2026_12_22_0556_knowledge_db_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `kdb.sync-docs` 純無狀態 `D1`~`D4` 門禁＋本計畫受波及文檔提示 | `gate_sync_docs` 廢除 `last_docs_check_gen < ast_gen` 之 `WAITING_DOCS_SYNC` 阻斷：`error_count > 0` 回 `FAIL`，`error_count == 0` 直接 `PASS` 並刷新快取；若計畫目錄（`P01-05`/`P04`/`P02`）列有異動源碼路徑，於 `PASS` 摘要附註命中 `managed_docs.source_paths` 之託管文檔清單。 | P0 | [P00:DR-01] |
| **FR-02** | `kdb docs check` 需求驅動反查加速（`25s -> <3s`） | `_prewarm_docs_ast_caches` 先萃取全庫 `doc_refs` 實際引用之 `Type` 前綴集合與 `#Symbol` 錨點，透過本地 SQLite `symbols` 表定位實際定義該型別之最小檔案集合，僅向 AST 查詢必要檔案（不展開整個目錄 4 萬顆無關符號），且與既有 `D1`~`D4` 診斷結果 100% 位元等價。 | P0 | [P00:DR-01] |
| **FR-03** | `kind: "workflow"` 與 4 顆 `workflow-*` 模組薄定義 Skill＋`AGENTS.md` 防劫持 | `agents-workflow` 擴充 Skill `kind` 支援 `"workflow"`，新增 `workflow-research`（含 `WORKFLOW_RESEARCH_SPECIALIZATIONS` 插槽表）並強化 `AgentsStandards.md`（明禁計畫／規格／調研報告寫入 IDE 私有暫存目錄）；`agents-workflow-coding` 注入 `code.research` 並新增 `workflow-code-full`、`workflow-code-iterate`、`workflow-code-perf-loop`。 | P0 | [P00:DR-02] |
| **FR-04** | `ast` 唯讀追趕 `SERIALIZE` 隔離防並發互殺 | 新增內部 `ast.catch_up_sync`（`cli=None`, `lock="ast:db"`, `ConcurrencyMode.SERIALIZE`）供 `engine.py` inline catch-up 呼叫（遇外部 `TASK_PREEMPTED` 優雅降級讀現有快照不崩潰）；公開 `ast.sync` 續留 `PREEMPT`。 | P0 | [P00:DR-03] |
| **FR-05** | `core.status` `COLD_ONLY`、`Daemon` 三態文案、`context-init` 與 `P07` 強化 | `core.status` 改 `DispatchMode.COLD_ONLY` 並回報 `daemon_enabled`，渲染三態 `online` / `offline (on-demand CLI ready)` / `offline (disabled by config, cold CLI only)`；僅於 `context-init` 補註 `offline` 不阻斷 `ast`/`kdb`；`P07_walkthrough.tmpl.md` 與 `code_p07` 維持雙層對齊但強化實讀受波及 `docs/` 規則。 | P0 | [P00:DR-04] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 多計畫並行或寫入 `P07_walkthrough.md` 推升 `ast_gen` 後執行 `aw plan check` | `gate_sync_docs` 僅驗 `D1`~`D4` 實際錯誤數，`0 error` 絕不因世代變動卡死；若編輯 `docs/` 引入死鏈則立即 `FAIL`。 |
| **EC-02** | `managed_docs.source_paths` 含目錄（如 `src/YsLib.UITK/`）但該目錄內 95% 檔案無被引用型別 | 需求驅動反查只撈含被引用型別之檔案（保留 D2 路徑存在檢核），0 假陽性、0 漏報。 |
| **EC-03** | 兩條唯讀 `ast find` 同回合並發觸發 catch-up | 透過 `ast.catch_up_sync` (`SERIALIZE`) 序列化排隊，第 2 條進鎖直接 `noop` 秒回，零 `TASK_PREEMPTED`。 |
| **EC-04** | `daemon.enabled=False` 或 `daemon` 未啟動時執行 `yscb status` | `COLD_ONLY` 不觸發 `auto_spawn`，依組態精準顯示 `offline (on-demand CLI ready)` 或 `offline (disabled by config, cold CLI only)`。 |

### 1.3 非功能需求 (Non-Functional Requirements)

- **NFR-01**：`yslib.net` 172 份真實文檔 `kdb docs check` 耗時由 `25s` 降至 `< 3s`（且 `0 errors / 45 warns` 與原結果 100% 一致）。
- **NFR-02**：`dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、`aw compile` 0 warnings（`skills=25`）、全 5 模組 ext4 測試全綠。

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `dev check --strict` 禁止 `getattr`/`hasattr` 動態反射與未用匯入；`core` `TestCoreArchitecture` 禁止跨協作者私有存取；`gate_sync_docs` 不可依賴全域 `last_docs_check_gen == acked_gen` 跳過檢核，以防非 AST 刪檔漏報。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
B-01: aw plan check -> kdb.gate_sync_docs (stateless D1-D4 + per-plan affected docs hint) + demand-driven SQLite type lookup -> minimal AST RPCs
B-02: <skills> -> workflow-{research,code-full,code-iterate,code-perf-loop} -> WORKFLOW_RESEARCH_SPECIALIZATIONS slot -> plan engine
B-03: ast find/callers/traverse -> ast.catch_up_sync (SERIALIZE, ast:db) -> graceful TASK_PREEMPTED fallback
B-04: yscb status (COLD_ONLY) -> load_daemon_connection_config -> 3-state Daemon display + context-init
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/core/core/surface/bootstrap/{system_pkg_ops,system_render}.py` + `tests/` | Modify | `core.status` 改 `COLD_ONLY`、帶出 `daemon_enabled`、三態渲染與測試對齊 |
| `core_v2/yscb/source/ast/{module_entry.py,ast_engine/{models,engine}.py}` + `tests/` | Modify | 新增內部 `ast.catch_up_sync` (`SERIALIZE`)、查詢追趕改呼叫並補並發測試 |
| `core_v2/yscb/source/knowledge-db/{module_entry.py,knowledge_db/{governance/checker,store/repository}.py}` + `tests/` + `core_v2/_meta/sub_module_design/knowledge-db/` | Modify | 無狀態 `gate_sync_docs` + 本計畫受波及 `docs/` 提示 + 需求驅動 `docs check` 加速與活規格同步 |
| `core_v2/yscb/source/agents-workflow/` + `core_v2/yscb/source/agents-workflow-coding/` | New / Modify | `kind="workflow"` 支援、4 顆 `workflow-*` Skill、`WORKFLOW_RESEARCH_SPECIALIZATIONS` 插槽、`AgentsStandards.md` / `context-init` / `P07` 強化與測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `kdb.sync-docs` 全面無狀態化（每次直接執行需求驅動 `D1`~`D4` 檢核），零全域水位線阻斷與跨計畫競態。
- **[P02:DR-02]** 採方式 A 模組薄定義 4 顆 `kind="workflow"` Skill，由 `workflow-research` 暴露 `WORKFLOW_RESEARCH_SPECIALIZATIONS` 插槽承接 `code.research`。
- **[P02:DR-03]** 唯讀查詢追趕改走內部 `ast.catch_up_sync`（`SERIALIZE`），公開 `ast.sync` 續留 `PREEMPT`。
- **[P02:DR-04]** `core.status` 改 `COLD_ONLY` 並貫穿 `load_daemon_connection_config`；`P07` 維持 v2 雙層對齊契約。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

- `agents-workflow`: Skill `kind` 允許值新增 `"workflow"`（`command | protocol | manual | standard | specialist | how | meta | workflow`）。
- `ast`: 內部任務 `ast.catch_up_sync`（`cli=None, lock="ast:db", concurrency=ConcurrencyMode.SERIALIZE`），公開 CLI 簽名零破壞。
- `core`: `core.status` 改 `DispatchMode.COLD_ONLY`，JSON 輸出新增 `daemon_enabled: bool`（向下相容）。
- `knowledge-db`: `gate_sync_docs` 移除 `WAITING_DOCS_SYNC` 阻斷，0 error 直接 `PASS` 並附本計畫命中之 `docs/` 候選摘要。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求與邊界對齊**：FR-01~FR-05 與 EC-01~EC-04 完整覆蓋 `B-01`~`B-04`。
- [x] **並發與健全性**：Pre-UX 盲審已驗證無全域水位線漏報、無並發 `ast:db` 活鎖與無跨模組依賴違規。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

- **活規格同步**：更新 `kdb.md`/`kdb_scenarios.md`（S06 `gate_sync_docs` 與需求驅動 `docs check`）；嚴禁觸碰 1.x `docs/**` 與 `CHANGELOG.md`。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01 (`core`, B-04)**：`core.status` 改 `COLD_ONLY`、`load_daemon_connection_config` 貫穿 `factory`/`lazy_sessions`、`Daemon` 三態渲染與測試對齊（含點號 `daemon.enabled`）；`core` 89/89 PASS
- [x] **TASK-02 (`ast`, B-03)**：新增內部 `ast.catch_up_sync` (`SERIALIZE`)、更新 `engine.py` 查詢追趕與 `TASK_PREEMPTED` 降級、實機 Daemon 4 執行緒並發壓測通過；`ast` 40/40 PASS
- [x] **TASK-03 (`knowledge-db`, B-01)**：徹底廢除 `WAITING_DOCS_SYNC` 與盲審 P0 舊水位線跳過風險、實作無狀態 `gate_sync_docs` + 本計畫（含 `revision_log.md` / `P??-??_auto.md`）受波及文檔提示 + 需求驅動 `docs check`（AST 搬運減 94.6%）、同步活規格；`knowledge-db` 26/26 PASS
- [x] **TASK-04 (`agents-workflow` + `agents-workflow-coding`, B-02 + B-04)**：`kind="workflow"`、4 顆 `workflow-*` 薄卡 Skill、`WORKFLOW_RESEARCH_SPECIALIZATIONS` 插槽、`AgentsStandards.md` 禁寫 `brain/`、`context-init` 補註、`P07` 維持雙層對齊並強化實讀 `docs/`；`agents-workflow` 33/33、`agents-workflow-coding` 8/8 PASS
- [x] **TASK-05 (全棧驗證 + 盲審 + `yslib.net` `docs check` 實測)**：隔離 ext4 6 模組建置安裝、`dev check --all --strict` 6/6、`verify_repo_meta.py` 2/2、`aw compile` 0 warnings（`artifacts=84, skills=25`）、5 模組 196/196 PASS；Pre-UX 盲審 1 P0 + 3 P1 + 2 P2 清零；`yslib.net` 172 篇熱 `docs check` 由 `28.8s` 降至 `7.8s`（3.7× 提速，0 errors / 45 warns 100% 等價）

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-03 | Minor | Pre-UX 盲審（P0-1）指出若刪除未納管非 AST 檔（如 `.png`），沿用 `last_docs_check_gen == acked_gen` 快速跳過可能誤回 `PASS`，故移除 `gate_sync_docs` 跳過快取並於資料異動／失敗時歸零 `last_docs_check_gen`，兼顧 100% 健全性與加速後之低延遲。 | 已更新 `module_entry.py`、`repository.py`、`checker.py` |
| TASK-05 | Info | `yslib.net` 172 篇熱 `kdb docs check` 已自 `28.8s` 降至 `7.8s`（`ast.query_nodes` 由 `11.0s` 降至 `2.3s`、搬運符號減 `94.6%`）；剩餘 `~6s` 為 Tier-1 Worker 逐檔 VFS `exists`/`stat` IPC 往返，屬非阻塞次要熱點。 | 數據留檔於 `P06_test_plan.md` |
