# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：訊號幀、執行緒鎖與子進程樹確定性生命週期手術 (sub_03)  
> 建立日期：2026-12-01  
> 所屬主計畫：2026_12_01_1238_core_v2_prefreeze_deep_audit_remediation_umbrella  
> 狀態：Completed  
> 模型：Gemini 3.1 Pro  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | 無鎖 OS 訊號喚醒與跨隔離環境 `_YSCB_TREE_ID` 繼承 (`S5`) | `SignalWakeupGuard` 於 OS 訊號處理器內零 `threading.Lock` 獲取，改由背景守望執行緒觸發 `CancellationToken.cancel()`；`ManagedProcessTree` 自動合併父進程 `_YSCB_TREE_ID` 並優化 Windows Process Group / 管道排空。 | P1 | [P00:DR-01] |
| **FR-02** | `module_slot.py` 非持鎖 Hook 載入與同進程跨模組匯入隔離 (`S5`+`S2`) | 以載入狀態條件變數取代跨 `on_init`/`on_start` 持有 `RLock` 消除跨執行緒自呼叫死鎖；`_ScopedModuleFinder` 驗證呼叫端模組歸屬；`skip_module_init=True` 豁免前置 `_degraded` 阻斷。 | P1 | [P00:DR-01] |
| **FR-03** | Tier 1 `stdin` 引導與有界關機生命週期及跨平台檔案邊界 (`S5`) | `worker_pool.py` 改經 `stdin` 傳遞 `WorkerBootstrapConfig` 消除 `WinError 206` 且於 `shutdown()` `finally` 兜底 `kill_tree_now()`；`lifecycle/engine.py` 豁免瞬態取消誤判 `_degraded` 並於 Tier 0+1 完成後發佈 `READY`；修補 `lock.py`、`watcher.py`、macOS `/var` 豁免與 Windows UNC 前置攔截。 | P1 | [P00:DR-01] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `SIGINT` 恰於主執行緒持有 `CancellationToken._lock` 指令期間抵達 | 訊號處理幀僅設定無鎖原子旗標/Event 喚醒輔助執行緒，徹底消除同執行緒非重入鎖死鎖。 |
| **EC-02** | 預熱期間遭遇 `CONTROL_QUIESCE` 或關機觸發 `TaskCancelledException` | 明確排除取消與關機瞬態錯誤碼寫入永久 `_degraded` 狀態表。 |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 零孤兒進程與零 FD 洩漏 | 異常中斷與壓力測試下確保 0 殘留 Worker 子進程與 `0 ResourceWarning`。 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!CAUTION]` Gate 0 靜態 AST 紀律**：核心與測試 `.py` 檔案嚴禁出現追蹤編號字面量、`Any`、`getattr`、函式內局部 `import`、裸 `assert` 與未對齊 Living Spec 之簽名變更。

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

嚴格遵循六大領域單向 Poset DAG（`foundation` -> `filesystem` -> `metadata` -> `packaging` -> `execution` -> `surface`），所有共用原語下沉至允許依賴之底層領域並同步更新對應 Living Spec。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core/foundation/{proc,primitives,profiler,observability}.py`, `core/filesystem/fs/{lock,watcher}.py`, `core/filesystem/vfs/{scoped,provider}.py`, `core/filesystem/storage/blob_vault.py`, `core/execution/lifecycle/engine.py`, `core/execution/runtime/{module_slot,worker_pool,worker_entry,turn_session,step_host}.py`, `core/execution/rpc/channel.py` | Modify | 落實本子計畫架構手術與邊界防禦修補 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01] 1:1 Living Spec 同步**：任何跨子套件公開輔助原語或生命週期協定擴充，均同輪更新 `core_v2/sub_module_design/` 並通過 `test_gate0.py` 雙向對位驗證。

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

維持 `core.surface.sdk`（53 符號）與 `core.surface.sdk.advanced`（38 符號）公開匯出集合 100% 不變；內部跨子套件原語透過各自領域 `__init__.__all__` 正規匯出。

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：所有功能需求均對齊根因手術處方
- [x] **邊界防護**：所有異常路徑具備確定性結構化錯誤碼或安全回退
- [x] **依賴純淨**：100% 通過 `test_gate0.py` 與 15 階段 `test_unplug.py`

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **子模組規格** | `core_v2/sub_module_design/**` | Modify | 維持實作與 Living Specs 1:1 對齊 |
| **交接與路線圖** | `core_v2/handoff.md`, `core_v2/ROADMAP.md`, `plans/roadmap/TODO.md` | Modify | 結案時同步更新完成狀態與技術債清償紀錄 |

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：完成核心源碼根因手術與 Living Spec 對齊
- [x] **TASK-02**：完成專項單元/整合回歸測試並通過 `verify_execution_live.py` 實機守門

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
