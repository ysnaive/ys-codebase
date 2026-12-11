# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：Wave 5 (L4 `execution` 22 檔) 四層繁中意圖標註與確定性內部收斂 (sub_05)  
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
| **FR-01** | `core.execution` 全 22 檔 100% 四層繁中無歧義標註 | 完整覆蓋 `event`、`lifecycle`、`rpc`、`runtime`、`daemon` 全數模組頂層、類別與非 `@overload` 函式／方法之繁中契約標註與 `# Why:` 防坑註解。 | P0 | [P00:DR-01] |
| **FR-02** | `EXE-01`～`EXE-06` 確定性內部冗餘收斂 | 完成 `event/engine.py` 萬用跳點合併內聯、`lifecycle/engine.py` `ModuleId` 守衛去重、`runtime/contracts.py` 唯讀映射基底抽取、`runtime/services.py` 日誌器基底抽取、`runtime/worker_pool.py` 環境時戳通知去重與 `runtime/dispatcher.py` 任務名去重精簡。 | P0 | [P00:DR-02] |
| **FR-03** | `EXE-C01`～`EXE-C05` 公開門面與五大活規格 100% 保留 | 保留 `event.md`、`lifecycle.md`、`rpc.md`、`runtime.md`、`daemon.md` 與各 `__init__.py` 全部公開符號與類別方法對等性。 | P0 | [P00:DR-02] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | `Gate 0` `_assert_module_class_self_attrs` 對資料類別槽位之核驗 | `_FrozenMappingBase` 標註 `@dataclass(frozen=True, slots=True)` 宣告 `_data` 槽位，子類 `_FrozenJsonMapping` 與 `_FrozenEnvMapping` 維持獨立具體型別且零重複欄位衝突。 |
| **EC-02** | `Gate 0` `_assert_no_unused_function_params` 對抽象基底方法之核驗 | `_StructuredLoggerBase` 繼承 `ABC` 並對 `log` 標註 `@abstractmethod`，完全符合靜態參數使用率審計。 |

### 1.3 非功能需求 (Non-Functional Requirements)

- **零資源洩漏與死鎖免疫**：雙模 `gate0` 與 `runtime_daemon` 全量並發／搶佔／單飛／QUIESCE／交棒場景維持 `0 ResourceWarning`。

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- `daemon` 嚴禁直接匯入 `runtime` 子模組（僅能由 `core.execution.runtime` 門面匯入），故不跨 `daemon` 與 `runtime` 抽私有模組依賴。

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

- 五大子域構成微內核執行引擎：`event`（雙緩衝折疊與因果防環）-> `lifecycle`（Turn 排空、LIFO 資源棧與容器狀態機）+ `rpc`（全雙工奇偶流 Socket 與自癒會話）-> `runtime`（五階段派發、三模並發協調、Tier 0 匯入隔離與 Tier 1 進程池）-> `daemon`（監督迴圈、監視防抖、單飛拉起與核心升級交棒）。

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 變更類型 | 職責與變更摘要 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/execution/__init__.py` | Modify | 四層繁中模組契約標註 |
| `core_v2/source/core/core/execution/event/{__init__,engine}.py` | Modify | 四層繁中標註與 `EXE-01` 萬用跳點合併收斂 |
| `core_v2/source/core/core/execution/lifecycle/{__init__,engine}.py` | Modify | 四層繁中標註與 `EXE-02` `ModuleId` 守衛去重 |
| `core_v2/source/core/core/execution/rpc/{__init__,channel}.py` | Modify | 四層繁中標註與奇偶流／收單幀防重跑註解 |
| `core_v2/source/core/core/execution/runtime/__init__.py` | Modify | 四層繁中模組契約標註 |
| `core_v2/source/core/core/execution/runtime/contracts.py` | Modify | 四層繁中標註與 `EXE-03` `_FrozenMappingBase` 抽取 |
| `core_v2/source/core/core/execution/runtime/coordinator.py` | Modify | 四層繁中標註與延後釋鎖／退鎖取消註解 |
| `core_v2/source/core/core/execution/runtime/dispatcher.py` | Modify | 四層繁中標註與 `EXE-06` 派發任務名彙整精簡 |
| `core_v2/source/core/core/execution/runtime/gates.py` | Modify | 四層繁中標註與生命週期鎖／冷安裝鎖階層註解 |
| `core_v2/source/core/core/execution/runtime/module_slot.py` | Modify | 四層繁中標註與執行緒安全快照繼承／槽鎖分離註解 |
| `core_v2/source/core/core/execution/runtime/route_index.py` | Modify | 四層繁中標註與延遲建表／鎖外同步降級註解 |
| `core_v2/source/core/core/execution/runtime/services.py` | Modify | 四層繁中標註與 `EXE-04` `_StructuredLoggerBase` 抽取 |
| `core_v2/source/core/core/execution/runtime/step_host.py` | Modify | 四層繁中標註與 Tier 0 逾時脫鉤退出協調註解 |
| `core_v2/source/core/core/execution/runtime/turn_session.py` | Modify | 四層繁中標註與鎖外卸載／序號樂觀重試註解 |
| `core_v2/source/core/core/execution/runtime/wire.py` | Modify | 四層繁中標註與跨 IPC 剖析樹淨化註解 |
| `core_v2/source/core/core/execution/runtime/worker_entry.py` | Modify | 四層繁中標註與非特權守門啟用／啟動檔即刪註解 |
| `core_v2/source/core/core/execution/runtime/worker_pool.py` | Modify | 四層繁中標註與 `EXE-05` 環境時戳通知去重 |
| `core_v2/source/core/core/execution/daemon/{__init__,service}.py` | Modify | 四層繁中標註與空間監視鎖分離／非阻塞共享安裝鎖註解 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **ADR-01**：`_FrozenJsonMapping` 與 `_FrozenEnvMapping` 透過 `@dataclass(frozen=True, slots=True)` 繼承 `_FrozenMappingBase`，既消除 8 個重複 dunder 方法，又保持各自獨立型別供 `InvokeRequest` 區分環境映射與輸入 JSON 映射之 O(1) 重入短路。

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
# 公開 API 100% 維持不變；新增內部共用抽象與輔助簽名代表：
@dataclass(frozen=True, slots=True)
class _FrozenMappingBase(Mapping[str, TOut]): ...

class _StructuredLoggerBase(ABC):
    @abstractmethod
    def log(self, level: LogLevel, message: str, *, fields: Optional[JsonObject] = None) -> None: ...

def _notify_handle_env_touched(
    touch_fn: Optional[EnvTouchUsedFn], handle: _ActiveWorkerHandle
) -> None: ...
```

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- 已核驗所有整併之內部方法與函式於 `tests/` 零白箱耦合，且通過 `_verify_module_runtime_type_hints` 與 `_assert_module_class_self_attrs` 全數檢查。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

- `sub_module_design/execution/{event,lifecycle,rpc,runtime,daemon}.md` 公開介面零變動，無需修改活規格。

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **Task 1**: 完成 `execution` 全 22 檔 Step 1 四層繁中標註與 100% AST 等價驗收
- [x] **Task 2**: 實作 `EXE-01`～`EXE-06` 確定性內部收斂並保留五大子套件公開門面
- [x] **Task 3**: 執行雙模 `gate0` 與 `runtime_daemon` 全量並發實機驗證通過

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 偏離項目 | 原計畫設計 | 實際實作調整 | 偏離原因 |
| :--- | :--- | :--- | :--- |
| 無實質偏離 | 確定性內部收斂並保留公開門面 | 100% 按規範執行 | 嚴格對齊 `Gate 0` 槽位與抽象方法檢查規則。 |
