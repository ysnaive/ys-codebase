# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Wave 1 (L0 `foundation` 7 檔) 四層繁中意圖標註與過度防禦精簡評估 (sub_01)  
> 建立日期：2026-12-04  
> 所屬主計畫：2026_12_04_1640_core_v2_agent_first_annotation_and_simplification_umbrella  
> 狀態：Completed  
> 模型：Unknown  

> 依據 P00：[P00_discuss.md](./P00_discuss.md)  
> 模板版本：v1.0  

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `foundation` 7 檔 100% 四層繁中無歧義標註 | 完整覆蓋模組頂層、類別與非 `@overload` 函式／方法（精簡後共 512 個符號）之繁中契約標註與防坑 `# Why:` 註解，零觸發 `Gate 0` 禁用詞彙。 | P0 | [P00:DR-01] |
| **FR-02** | `FND-01`～`FND-14` 內部冗餘防禦與死狀態精簡 | 快取 `VersionConstraint._clauses`、收斂 `SemanticUri.join` 與 `_validate_typed_elem`、移除 `codec` 值物件二次重驗與 `SchemaExporter` 整樹重複深拷貝、合併 `LogRotator` 重複祖先 `lstat` 掃描、移除 `_ScopeGuard._relative` 與 `FlightLogRouter._daemon_path` 死欄位並去重 `proc` 管道／訊號／工具鏈脫敏邏輯。 | P0 | [P00:DR-02] |
| **FR-03** | `FND-C01` 保留與 `FND-C02` 公開秒數校驗 API 整併 | 保留 `extract_toolchain_env` 公開門面供 `dev` 使用；將 6 個重疊秒數函式整併為 `clamp_wait_sec`（含 `allow_inf`／`allow_none` `@overload`）、`clamp_positive_sec` 與 `ms_to_safe_sec` 3 個正交原語，拔除 `validate_min_sec`、`validate_non_negative_sec`、`require_non_negative_sec`，並同步更新跨領域呼叫端與 `foundation.md`、`packaging/env.md`。 | P0 | [P00:DR-02] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `require_typed_frozenset` 傳入 `set` 或 `frozenset` 等非 `Sequence` 之 `Iterable` | 抽取共用元素校驗器 `_validate_typed_elem`，使 `require_typed_tuple` 驗 `Sequence`、`require_typed_frozenset` 驗一般 `Iterable` 且免除中繼 `tuple` 配置。 |
| **EC-02** | `DaemonWatcherConfig(poll_interval_sec=float('inf'))` 嚴格拒絕無窮大 | 為 `clamp_positive_sec` 與 `clamp_wait_sec` 增設 `allow_inf: bool = True` 參數，嚴格有限呼叫端傳入 `allow_inf=False` 即對 `+/-inf` 拋出 `ValueError`。 |

### 1.3 非功能需求 (Non-Functional Requirements)

- **NFR-01**：100% 通過雙模（`-B` 與 `-O -B`）全量測試套件，嚴守 `0 ResourceWarning` 與 1:1 Living Spec AST 對齊。

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- 遵守 `Gate 0` `_assert_no_unused_private_module_symbols`、`_assert_no_stateless_private_methods` 與 `_assert_no_cross_collaborator_private_calls` 靜態約束，私有快取欄位 `_clauses` 標註 `field(default=(), init=False, repr=False, compare=False)`。

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

- L0 `core.foundation` 作為全內核唯一無外部依賴根節點，於邊界建構期完成值物件與秒數參數正規化，內部消費路徑直接信賴 Post-init Invariants，消除重複型別檢查與冗餘系統呼叫。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 異動類型 | 變更摘要 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/foundation/__init__.py` | Modify | 四層繁中標註並移除已整併之 3 個秒數輔助匯出 |
| `core_v2/source/core/core/foundation/primitives.py` | Modify | 四層繁中標註、`FND-01`/`02`/`03`/`14` 瘦身與 `clamp_wait_sec` `@overload` 整併 |
| `core_v2/source/core/core/foundation/errors.py` | Modify | 四層繁中無歧義標註 |
| `core_v2/source/core/core/foundation/codec.py` | Modify | 四層繁中標註與 `FND-04`/`05`/`06` 編碼及 Schema 匯出瘦身 |
| `core_v2/source/core/core/foundation/observability.py` | Modify | 四層繁中標註、`FND-07`/`08`/`09` 日誌祖先 `lstat` 去重與 `FND-C02` 整併 |
| `core_v2/source/core/core/foundation/profiler.py` | Modify | 四層繁中標註與 `FND-10`/`11`/`12` 死欄位及雙重校驗移除 |
| `core_v2/source/core/core/foundation/proc.py` | Modify | 四層繁中標註與 `FND-13`/`14` 管道、訊號與工具鏈環境去重 |
| `core_v2/source/core/core/filesystem/fs/lock.py` | Modify | 遷移至整併後之 `clamp_wait_sec` |
| `core_v2/source/core/core/filesystem/fs/watcher.py` | Modify | 遷移至整併後之 `clamp_wait_sec` 與 `clamp_positive_sec` |
| `core_v2/source/core/core/packaging/env/pool.py` | Modify | 遷移至 `clamp_wait_sec(..., allow_inf=False, allow_none=False)` |
| `core_v2/source/core/core/packaging/env/probe.py` | Modify | 遷移至 `clamp_wait_sec(..., allow_inf=False, allow_none=False)` |
| `core_v2/source/core/core/execution/runtime/module_slot.py` | Modify | 採用 `clamp_wait_sec(..., allow_none=False)` 免除 `require_non_none` 包裝 |
| `core_v2/source/core/core/execution/rpc/channel.py` | Modify | 遷移至 `clamp_wait_sec` 與 `clamp_positive_sec` |
| `core_v2/source/core/core/execution/daemon/service.py` | Modify | 遷移至 `clamp_wait_sec` 與 `clamp_positive_sec` |
| `core_v2/sub_module_design/foundation/foundation.md` | Modify | 對齊 `FND-C02` 整併後之秒數驗證公開簽章 |
| `core_v2/sub_module_design/packaging/env.md` | Modify | 更新 `core.foundation` 匯入清冊對齊 `clamp_wait_sec` |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[ADR-01] 秒數驗證三原語正交化**：保留定義於 `primitives.py` 之 `clamp_wait_sec`（處理非負／可選等待秒數，滿足 `proc.py` 單向依賴約束）、`observability.py` 之 `clamp_positive_sec`（處理嚴格正數區間與預設值回退）及 `ms_to_safe_sec`（整數毫秒轉秒），徹底消除 6 函式重疊心智負擔。

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
@overload
def clamp_wait_sec(timeout_sec: float, *, min_sec: float = 0.0, allow_inf: bool = True, allow_none: Literal[False], label: str = 'timeout_sec') -> float: ...

@overload
def clamp_wait_sec(timeout_sec: Optional[float], *, min_sec: float = 0.0, allow_inf: bool = True, allow_none: bool = True, label: str = 'timeout_sec') -> Optional[float]: ...

def clamp_positive_sec(val: object, *, min_sec: float = 0.0, max_sec: float = MAX_SAFE_WAIT_SEC, default_sec: Optional[float] = None, allow_inf: bool = True, label: str = 'seconds') -> float: ...
```

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：`FND-01`～`FND-14`、`FND-C01`（保留 `extract_toolchain_env`）與 `FND-C02`（公開秒數 API 整併）100% 落實
- [x] **邊界防護**：保留全部 5 大保命防線（`.venv` 頂層啟動器連結豁免、JSON surrogate 二次走訪、`O_NONBLOCK` 防 FIFO 掛死、`typing._cleanups` 與跨平台進程防偽收割）
- [x] **依賴純淨**：100% 通過 `test_gate0.py` DAG 與 Living Spec 對齊檢查

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

- 已同步更新 `core_v2/sub_module_design/foundation/foundation.md` 與 `core_v2/sub_module_design/packaging/env.md`。

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：完成 `core.foundation` 全 7 檔四層繁中無歧義標註（100% 符號覆蓋）
- [x] **TASK-02**：完成 `FND-01`～`FND-14` 內部防禦瘦身與 `FND-C02` 跨領域公開 API 整併及雙模回歸驗證

### 5.2 實作偏差紀錄表 (Implementation Deviations)

- 無偏差。`FND-03` 因 `require_typed_tuple` 限定 `Sequence` 而 `require_typed_frozenset` 接受一般 `Iterable`，抽離共用 `_validate_typed_elem` 達成單趟零中繼配置驗證。
