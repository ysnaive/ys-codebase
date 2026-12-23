# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：`ast.bg_sync` 無鎖過濾／序列化抗活鎖與 `/auto` `testing-sop` 強制前置守門  
> 建立日期：2026-12-22  
> 所屬主計畫：2026_12_21_0950_agents_workflow_v2  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `ast.bg_sync` 無鎖空間過濾與序列化抗活鎖 | `ast.bg_sync` 改採 `lock=None, concurrency=ConcurrencyMode.PARALLEL, dispatch_mode=DispatchMode.DAEMON_ONLY`，先無鎖計算 `tracked` 與 `relevant` 空間，若非受追蹤空間（如 `agents-workflow/plans`）立即回傳 `noop` 不觸碰 `ast:db`；僅受追蹤空間始委派予內部任務 `ast.bg_sync_exec`（`cli=None, lock="ast:db", concurrency=ConcurrencyMode.SERIALIZE, skip_scan=True`），零使用原始 `threading.Lock`，由 Core 協調器原生序列化防止背景自相搶占活鎖，並於前景 `ast.sync` 到達時自動優先級提升共享進度。 | P0 | [P00:DR-03] |
| **FR-02** | `/auto` 進入測試前強制讀取 `testing-sop` | 於 `agents-workflow-coding` 之 `code_auto_fastpath.md` 頂層檢核表與實作期明文強制「修改 `tests/` 或執行任何測試指令前必須先讀取 `@{skill}("testing-sop")`（嚴禁猜測測試指令或以空跑 0 測試代替真實回歸）」；於 `agents-workflow` 之 `auto/SKILL.md` 步驟 3 補齊領域無關版測試規範前置檢核提醒。 | P0 | [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `project/source` 冷索引進行中，無關空間（`agents-workflow/plans`、`agents-workflow/docs`）頻繁寫檔觸發 `core.space_updated` | `ast.bg_sync` (`lock=None`) 過濾 `relevant == ()` 直接回 `noop`，**0 次取得 `ast:db`**、**0 次打斷進行中的 `ast.bg_sync_exec`**。 |
| **EC-02** | `project/source` 連續改檔每 10s 觸發 `core.space_updated` | Core 協調器依 `ast.bg_sync_exec` 之 `ConcurrencyMode.SERIALIZE` 排隊序列化執行，絕不自相搶占；首輪冷索引完畢提交後，後續已排隊事件僅補跑微秒／毫秒級增量 diff 並快速 `noop` 排空，徹底消除活鎖。 |
| **EC-03** | 前景 `ast.sync` 到達或 Daemon 停機取消正在執行的 `ast.bg_sync_exec` | 前景 `ast.sync` 透過 Core 協調器 `elevate_to_foreground()` 提升進行中 `ast.bg_sync_exec` 優先級並直接共享已完成進度（零浪費解析工作）；Daemon 停機取消透過 `cancel_token` 每檔合作退出，`ast.bg_sync` 收到 `TASK_CANCELLED` / `TASK_PREEMPTED` 平順轉 `noop`、非取消類真實錯誤（如 `DAEMON_UNAVAILABLE`）原樣拋出。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 合規與全量回歸 | `dev check --all --strict` 5/5 (0 fails / 0 warns)；`aw compile` 0 warnings；`verify_repo_meta.py` 2/2 PASS；`ast`、`agents-workflow`、`agents-workflow-coding` 新增測試與回歸全綠；零觸碰 1.x 主線與 `core` 內核。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`**：`ast.bg_sync` 仍必須保留 `@on_event(SPACE_UPDATED_EVENT, mapper=_fold_space_updates, background_only=True)`，以滿足既有契約測試 `test_e2e_scenarios_and_extensions.py` 與 Daemon 事件路由規範；同步更新 `core_v2/_meta/sub_module_design/ast/ast.md` §`_bg_sync` 保持活規格 1:1 對齊。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
core.watcher ─▶ core.space_updated ─▶ ast.bg_sync (lock=None, PARALLEL)
                                          ├─ irrelevant space (e.g. plans) ─▶ return noop (0 lock touch!)
                                          └─ tracked space                 ─▶ ctx.call(ast.bg_sync_exec)
                                                                                 └─ ast.bg_sync_exec (lock="ast:db", SERIALIZE)
                                                                                      └─ sync_index(..., skip_scan=True)
Foreground ast.sync (PREEMPT) ──▶ elevates ast.bg_sync_exec to FOREGROUND (reuses cold-index work, 0 wasted parse!)
Daemon shutdown               ──▶ cancels ctx.cancel_token cooperatively per file/batch
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/yscb/source/ast/module_entry.py` | Modify | `ast.bg_sync` 改無鎖空間過濾（`lock=None, PARALLEL`），新增內部 `ast.bg_sync_exec`（`lock="ast:db", SERIALIZE, skip_scan=True`） |
| `core_v2/yscb/source/ast/tests/test_l1_store_and_linker.py` | Modify | 新增測試驗證無關空間零觸鎖、混合空間過濾、正確 `TaskRef` 委派、取消轉 `noop` 與非取消錯誤透傳 |
| `core_v2/yscb/source/ast/tests/test_e2e_scenarios_and_extensions.py` | Modify | 驗證編譯後 `tasks.index.json` 中 `ast.bg_sync`（`resource_key=None, parallel`）與 `ast.bg_sync_exec`（`ast:db, serialize`）契約 |
| `core_v2/_meta/sub_module_design/ast/ast.md` | Modify | 同步活規格說明 `ast.sync` 與 `ast.bg_sync` / `ast.bg_sync_exec` 兩段式無鎖過濾與序列化抗活鎖契約 |
| `core_v2/yscb/source/agents-workflow/assets/skills/auto/SKILL.md` | Modify | 步驟 3 補齊領域無關之測試規範前置檢核與禁空跑 0 測試紅線 |
| `core_v2/yscb/source/agents-workflow-coding/assets/references/auto/code_auto_fastpath.md` | Modify | 頂層檢核表與實作期強制「修改 `tests/` 或執行測試指令前必讀 `@{skill}("testing-sop")`」 |
| `core_v2/yscb/source/agents-workflow-coding/tests/test_aw_coding_gates_and_e2e.py` | Modify | 驗證物化 `code_auto_fastpath.md` 含 `testing-sop` 強制前置測試守門 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** 零改動 `core` 排程內核且嚴守模組層零原生 `threading.Lock` 憲法，透過 `ast.bg_sync`（`lock=None, PARALLEL` 無鎖空間過濾）委派 `ast.bg_sync_exec`（`lock="ast:db", SERIALIZE`）達成「跨空間零觸鎖」、「同空間零活鎖」與「前景 `ast.sync` 優先級提升共享進度」。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
_AST_BG_SYNC_EXEC_REF: Final[TaskRef[SyncInput, SyncOutput]] = TaskRef(
    TaskId("ast.bg_sync_exec"), SyncInput, SyncOutput
)

# AstModule internal tasks (cli=None, DAEMON_ONLY):
# - ast.bg_sync      : lock=None, concurrency=ConcurrencyMode.PARALLEL, @on_event(SPACE_UPDATED_EVENT, background_only=True)
# - ast.bg_sync_exec : lock="ast:db", concurrency=ConcurrencyMode.SERIALIZE
```

- **錯誤與例外契約 (Error & Exception Contracts)**：`ast.bg_sync` 呼叫 `ctx.call(_AST_BG_SYNC_EXEC_REF, ...)` 若回傳 `ErrorCode.TASK_PREEMPTED` / `ErrorCode.TASK_CANCELLED` 則平順回傳 `_noop_sync_output()`；其餘真實系統錯誤（如 `ErrorCode.DAEMON_UNAVAILABLE`）原樣拋出 `YscbError` 供 Daemon 重試或回報。
- **階段決策紀錄**：`[P03:DR-01]` 既有公開 `yscb.ast.sdk` 10 支 `TaskRef` 與 12 個 CLI 子命令零異動。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-02 皆已於架構與介面完整對齊
- [x] **邊界防護**：EC-01 ~ EC-03 皆有明確鎖生命週期與錯誤復位保證
- [x] **依賴純淨**：零跨模組新依賴、零 `core` 內核修改
- **靈魂拷問與防護解法**：若一次 `core.space_updated` 批次同時混含無關空間（如 `agents-workflow/plans`）與受追蹤空間（如 `project/source`）怎麼辦？解法：`_bg_sync` 逐一比對 `tracked_set`（含 `/name` 聯集映射），僅保留命中的 `relevant_list` 傳給 `ast.bg_sync_exec`；當 `req.spaces` 非空且 `relevant_list` 為空時無鎖直接返回 `noop`；當 `req.spaces` 為空時自動展開為全部 `tracked` 空間。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **模組手冊** | `core_v2/yscb/source/agents-workflow{,-coding}/assets/**` | Modify | 同步 `/auto` 測試前強制讀 `testing-sop` 規則 |
| **專題手冊** | `core_v2/_meta/sub_module_design/ast/ast.md` | Modify | 同步 `ast.bg_sync` / `ast.bg_sync_exec` 兩段式無鎖過濾與序列化抗活鎖契約 |
| **設計決策** | `N/A`（1.x `docs/` 零觸碰） | N/A | 嚴守 1.x 主線零觸碰邊界 |
| **微觀註解** | `core_v2/yscb/source/ast/module_entry.py` | Modify | 補齊 `_bg_sync` / `_bg_sync_exec` 動機與並發不變量 Docstrings |
| **發布日誌** | `N/A` | N/A | 依計畫 `changelog.md` 留痕 |

- **決策定稿**：**[P04:DR-01]** 兩項修復邊界精實，零觸碰 1.x 主線與 `core` 內核。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：實作 `ast` `module_entry.py` 之 `ast.bg_sync`（`lock=None, PARALLEL`）無鎖過濾與 `ast.bg_sync_exec`（`lock="ast:db", SERIALIZE, skip_scan=True`），並同步 `ast.md` 活規格
- [x] **TASK-02**：強化 `auto/SKILL.md` 與 `code_auto_fastpath.md` 測試前強制讀取 `testing-sop` 守門
- [x] **TASK-03**：於 `ast` 與 `agents-workflow-coding` 補齊自動化單元／整合測試驗證全數需求與邊界

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| TASK-01 | Minor | `dev check ast --strict` 攔截 `ISOLATION/FORBIDDEN_THREADING_LOCK`（模組層嚴禁原生 `threading.Lock`）；改採 100% Core 原生協調：`ast.bg_sync` (`lock=None, PARALLEL`) 無鎖過濾後委派 `ast.bg_sync_exec` (`lock="ast:db", SERIALIZE`)，更精簡且無自搶占活鎖，並由 Core 優先級提升讓前景 `ast.sync` 零浪費共享進度。已回寫 §1/§2/§3 與 `ast.md`。 | 已回寫並通過 `dev check --all --strict` |
