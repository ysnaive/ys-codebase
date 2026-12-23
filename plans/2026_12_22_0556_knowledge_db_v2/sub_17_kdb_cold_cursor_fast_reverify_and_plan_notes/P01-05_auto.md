# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_17_kdb_cold_cursor_fast_reverify_and_plan_notes  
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
| **FR-01** | `kdb` 冷游標去重與增量承接 | 非 `full_rebuild` 且 `batch.from_gen == 0`、`sp_wm_val > 0`、`acked_ast_gen > 0` 時，`batch.added` 僅將不在 `repo.list_indexed_files_by_space()[sp_id]` 的新檔加入 `dirty_files`，並將已不在 `batch.added` 的舊檔納入 `deleted_files`；零異動時亦推進 `space_gen` 水位並呼叫 `ack_cursor` | P0 | [P00:DR-02] |
| **FR-02** | `gate_sync_docs` 非 `/plans` 空間簽章快通 | `kdb` 維護 `WM_LAST_DOCS_CHECK_SIG`（`config_hash` + 非純 `/plans` 空間世代簽章），`run_docs_check` 0-error 時寫入、非純 `/plans` 或託管文檔異動時歸零；`gate_sync_docs` 於 `self_step.state == "passed"` 重驗時掃描非純 `/plans` 空間，若簽章匹配且 `last_docs_check_gen > 0` 即 `<15ms` 快通，免重跑 `sync_workspace` 與全量 `docs check` | P0 | [P00:DR-02] |
| **FR-03** | `PlanCheckOutput` 透出動態過關摘要 | `PlanCheckOutput` 新增 `passed_notes: tuple[str, ...] = ()`；`_run_plan_check_scoped` 凡過關步階之 `eff_sum` 與 `spec.title` 不同即附入 `passed_notes` 並由 `render_text()` 渲染 `Note [<step>]: <summary>`，涵蓋 `ADVANCE`/`PAUSED`/`IDLE`/`CLOSED`/`UNKNOWN_STEP` 全部返回路徑 | P0 | [P00:DR-02] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 冷游標期間既有檔被修改或刪除 | `ast.sync` + `ast.query_nodes(..., since_gen=acked_ast_gen)` 承接修改檔；`already_in_space - batch_added_rels` 承接刪除檔；多空間共存檔仍由 `still_live_deleted` 保護 |
| **EC-02** | `code.p07` 期間 Agent 編輯 `docs/`（含修補或誤破連結） | `/docs` 屬非純 `/plans` 空間，世代推進致簽章不匹配，強制觸發增量同步與真實 `run_docs_check`（破損連結立即 `FAIL`） |
| **EC-03** | 專案實際於 `/plans` 放置託管文檔 | `repo.list_managed_doc_spaces()` 含 `/plans` 時不視為純 `/plans` 空間，保留完整重檢 |
| **EC-04** | 一般步階 `eff_sum == spec.title` | 不重複印出 `Note [...]`，保持終端極簡零雜訊 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 效能與相容性 | 冷游標無異動 `sync_workspace` 0 次 `ast.parse_files` 呼叫；`kdb.sync-docs` 防篡改純 `/plans` 異動快通無 `run_docs_check` 呼叫；零破壞現有 SDK/CLI 契約 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `apply_stage1_delta` 在 `deltas` 僅含純 `/plans` 未託管檔案時不可清空 `WM_LAST_DOCS_CHECK_SIG`，否則寫入 `P07_walkthrough.md` 後若中間發生 `kdb search` 會意外破壞快通簽章。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
Bug A: spaces.diff(from_gen=0, to_gen>0) -> repo.list_indexed_files_by_space() 去重 + 刪檔偵測 + ast.query_nodes(since_gen) -> 增量同步 & ack_cursor
Bug B: gate_sync_docs(state=passed) -> _scan_non_plan_space_sig(cfg_hash + space_gen:merkle_root) == WM_LAST_DOCS_CHECK_SIG -> <15ms 快通；任一非純 /plans 異動 -> 增量實檢
Bug C: _run_plan_check_scoped -> eff_sum != spec.title -> PlanCheckOutput.passed_notes -> render_text() 輸出 Note: [<step>] <summary>
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/knowledge-db/knowledge_db/store/schema.py` | Modify | 新增 `WM_LAST_DOCS_CHECK_SIG` 水位鍵常數 |
| `core_v2/yscb/source/knowledge-db/knowledge_db/store/repository.py` | Modify | 新增 `list_indexed_files_by_space()`、`list_managed_doc_spaces()`、`stamp_docs_check_sig()`；調整 `apply_stage1_delta` 僅於非純 `/plans` 或託管文檔異動時歸零 `docs_check` 水位 |
| `core_v2/yscb/source/knowledge-db/knowledge_db/sync/coordinator.py` | Modify | 實作冷游標（`from_gen == 0`）比對 `list_indexed_files_by_space()` 去重、刪檔補偵測與零異動 `ack_cursor` |
| `core_v2/yscb/source/knowledge-db/module_entry.py` | Modify | `gate_sync_docs` 實作非純 `/plans` 空間世代簽章計算、0-error 簽章落庫與 `state == "passed"` 防篡改快通 |
| `core_v2/yscb/source/agents-workflow/agents_workflow/plan_engine.py` | Modify | `PlanCheckOutput` 新增 `passed_notes` 並於 `render_text()` 透出 `Note [<step>]: <summary>` |
| `core_v2/yscb/source/knowledge-db/tests/test_sync_and_retrieval.py` | Modify | 新增冷游標去重/修改/刪除/零異動 ack 單元測試 |
| `core_v2/yscb/source/knowledge-db/tests/test_governance_and_e2e.py` | Modify | 新增 `gate_sync_docs` 防篡改純 `/plans` 快通與 `docs/` 異動實檢測試 |
| `core_v2/yscb/source/agents-workflow/tests/test_plan_engine.py` | Modify | 新增 `PlanCheckOutput.passed_notes` 動態摘要透出與靜態標題抑制測試 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 以 `WM_LAST_DOCS_CHECK_SIG`（`config_hash` + 非純 `/plans` 空間世代）取代只看全域 `ast_gen` 的判定，消除 `/plans` 寫檔對已通過 `kdb.sync-docs` 的無效重驗。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
KdbRepository.list_indexed_files_by_space() -> dict[str, frozenset[str]]
KdbRepository.list_managed_doc_spaces() -> frozenset[str]
KdbRepository.stamp_docs_check_gen(ast_generation: int, *, spaces_sig: Optional[str] = None) -> None
PlanCheckOutput.passed_notes: tuple[str, ...] = ()
```

- **錯誤與例外契約 (Error & Exception Contracts)**：維持既有 `YscbError` 與 CLI exit code 契約 100% 不變。
- **階段決策紀錄**：`[P03:DR-01]` 維持 `AwPlanGateResult` 與所有既定 CLI exit code 100% 相容。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-03 與 EC-01 ~ EC-04 全數覆蓋。
- [x] **邊界防護**：補齊 Pre-UX 盲審 P1（未掃描 `to_gen=0` 防誤清空與 `merkle_root` 防重置撞版）與 P2（單次寫交易合流）。
- [x] **依賴純淨**：零跨模組新依賴，100% 遵守零觸碰 1.x 主線紅線。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **微觀註解** | `knowledge-db` / `agents-workflow` 源碼 | Modify | 同步更新新增倉儲方法與簽章輔助函式 Docstrings |
| **1.x 知識庫** | `docs/` / `CHANGELOG.md` | N/A | 嚴守零觸碰 1.x 主線紅線 |

- **決策定稿**：**[P04:DR-01]** 一次修改 2 模組源碼與 3 測試檔，經 Linux ext4 全棧驗證＋盲審＋Windows 原生驗收後結案。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 Bug A（`knowledge-db` `repository.py` + `coordinator.py` 冷游標去重、未掃描空間 `to_gen=0` 防清空與零異動 `ack_cursor`）
- [x] **TASK-02**：實作 Bug B（`knowledge-db` `schema.py` + `repository.py` + `module_entry.py` 非純 `/plans` `(space_gen, merkle_root)` 簽章與 `gate_sync_docs` 防篡改快通）
- [x] **TASK-03**：實作 Bug C（`agents-workflow` `plan_engine.py` `PlanCheckOutput.passed_notes` 動態摘要透出）
- [x] **TASK-04**：補齊 `knowledge-db` 與 `agents-workflow` 單元／E2E 回歸測試並通過全棧 ext4 驗證與 Pre-UX 盲審

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-01/02 | P1 盲審強化 | Pre-UX 盲審指出未掃描空間 `to_gen=0` 可能誤觸冷游標清空、以及 `state.db` 重置撞 `gen=1` 須納入 `merkle_root` 防假快通 | 已補齊 `to_gen > 0` 守門、`merkle_root` 雙因子簽章與單次寫交易合流並補測通過 |
