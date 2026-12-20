# 自動連續推進綜合規格與實作紀錄 (Consolidated Auto Plan & Task Log)

> 功能名稱：sub_01 `core.foundation.dag` 偏序原語、SDK 57 符號擴容與內核拓樸收斂
> 建立日期：2026-12-20
> 所屬主計畫：2026_12_20_1432_core_v2_wave2_foundation_upgrade
> 狀態：Completed
> 模型：Unknown

> 依據 P00：[P00_discuss.md](./P00_discuss.md)
> 模板版本：v1.0

---

## 1. 需求規格與邊界契約 (P01)

### 1.1 功能需求清單 (Functional Requirements)

| 需求編號 | 需求名稱 | 詳細規格與驗收條件 (Acceptance Criteria) | 優先級 | 對應 P00 語意 |
| :--- | :--- | :--- | :---: | :--- |
| **FR-01** | `core.foundation.dag` 偏序有向無環圖原語 | 新增 `core/foundation/dag.py`，提供 `TDagKey`、`DagSortKey`、`DagMissingTargetPolicy`、`DagCyclePolicy`、`DagNodeSpec`、`DagCycleError`、`CompiledDag`、`compile_dag`；支援雙向 `after`/`before` 夾層插入、`sealed` 終端守門、平行邊去重、Kahn + Min-Heap 決定性排序、分層平行波次 `waves`、三色 DFS 確定性最小閉環還原、以及 `reverse_order`/`rank`/`direct_dependencies`/`direct_dependents`/`ancestors`/`descendants` 查詢 | P0 | [P00:DR-01], [P00:DR-02] |
| **FR-02** | `core.foundation` 與 `core.surface.sdk` 公開匯出擴容 | `core.foundation.__all__` 匯出 7 個公開符號（`CompiledDag`、`DagCycleError`、`DagCyclePolicy`、`DagMissingTargetPolicy`、`DagNodeSpec`、`DagSortKey`、`compile_dag`）；`core.surface.sdk.__all__` 匯出 4 個符號（`CompiledDag`、`DagCycleError`、`DagNodeSpec`、`compile_dag`），主 SDK 由 53 擴為 57 符號並與 `sdk.advanced`（38 符號）維持零交集 | P0 | [P00:DR-03] |
| **FR-03** | 內核 3 處手寫拓樸/環路收斂 | 將 `aggregator.py`（`_ctb_sort_manifests_topologically`）、`solver.py`（`_topological_order_plan`）與 `registry.py`（presets/compose 環路偵測）收斂至 `compile_dag`，維持排序確定性、自引用過濾與既有錯誤碼契約（`SPACE_NOT_FOUND` / `SPACE_CYCLE`）；`mount.py` 維持原實作 | P0 | [P00:DR-02] |
| **FR-04** | Gate 0 白名單、活規格與測試原子同步 | 更新 `test_core_architecture.py`（DAG allowlist + `_ALLOWED_FROZEN_INIT_FNS`）、`test_surface_sdk.py`（53→57）、`sub_module_design/foundation/foundation.md`、`surface/sdk.md`、`surface/sdk_advanced.md`；補齊 `dag` 單元與邊界測試及 3 處收斂回歸測試 | P0 | [P00:DR-01], [P00:DR-03] |

### 1.2 邊界與異常情況 (Edge Cases & Failure Modes)

| 邊界編號 | 情境說明 | 預期防禦與處理行為 |
| :--- | :--- | :--- |
| **EC-01** | 重複 `node.id`、非 `DagNodeSpec` 元素、不可雜湊 `id` 或非法 `key_fn` 回傳值（含 `bool`） | 立即拋出 `ValueError` |
| **EC-02** | 自依賴（`id in after` 或 `id in before`）或跨節點有向閉環（`A -> D -> B -> A`） | `on_cycle="error"` 拋 `DagCycleError` 且 `cycle` 恆為長度 `>= 2`、首尾相同之確定性最小簡單有向閉環；`on_cycle="append_remaining"` 則回傳 `has_cycle=True`、`cycle=cycle_tuple` 並將剩餘節點排序附加尾端與尾端降級波次 |
| **EC-03** | `sealed=True` 終端節點宣告非空有效 `before`，或任一他節點 `after` 指向 `sealed=True` 節點 | 立即拋出明確 `ValueError` |
| **EC-04** | `after`/`before` 指向未定義節點（`missing_target="error"` vs `"ignore"`）或存在重複平行邊 | `"error"` 拋 `ValueError` 指明來源/方向/缺失目標；`"ignore"` 略過未知目標（注意：`sealed` 節點僅對有效 `before` 目標報錯）；平行邊於計算 `in_degree` 前去重，絕不誤判環路 |
| **EC-05** | `registry.py` 中 Space 引用不存在之 `presets` 或 `compose` 目標 | 先解析目標並拋出 `ErrorCode.SPACE_NOT_FOUND`，不可被 `compile_dag` 覆蓋為 `ValueError`；成環時捕獲 `DagCycleError` 轉譯為 `ErrorCode.SPACE_CYCLE` |
| **EC-06** | `CompiledDag` 查詢未知 `node_id`（`rank`/`direct_dependencies`/`direct_dependents`/`ancestors`/`descendants`）與空圖 `nodes=()` | 未知 `node_id` 一律拋 `KeyError`；空圖回傳 `order=()`, `waves=()`, `reverse_order=()`, `has_cycle=False`, `cycle=()` |

### 1.3 非功能需求 (Non-Functional Requirements)

| 需求編號 | 類別 | 指標與量化約束 |
| :--- | :--- | :--- |
| **NFR-01** | 純淨度與隔離 | `dag.py` 100% 純記憶體、零 I/O、零鎖、零 `typing.Any`、零 `assert`、零執行器耦合；僅依賴 Python 3.11+ 標準庫與 `core.foundation.primitives` |
| **NFR-02** | 靜態與活規格守門 | `test_core_architecture.py`、Python 3.11 f-string 無反斜線檢查、`verify_repo_meta.py` 核心活規格 1:1 對齊、`-O -B -W error::ResourceWarning` 皆 100% 通過 |
| **NFR-03** | 確定性 | 任意打亂輸入 `nodes` 順序，`compile_dag` 產出之 `order`、`waves`、`reverse_order` 與 `cycle` 100% 位元級一致 |

### 1.4 知識庫與踩坑紀錄查閱 (Known Gotchas & CAUTIONs)

- **`[!NOTE]`** `verify_repo_meta.py:1122-1124` 禁止 `@dataclass` 私有 `_` 欄位洩漏為 `__init__` 參數；`CompiledDag` 之 5 個內部索引映射必加 `init=False, repr=False, compare=False` 並由 `_mint_compiled_dag`（已登記於 `test_core_architecture.py` `_ALLOWED_FROZEN_INIT_FNS`）凍結寫入。
- **`[!NOTE]`** `test_core_architecture.py:309` 禁止生產註解出現工單或規格編號標籤（如 `FR-XX`/`REV-02`/`R1`）；`L948` 禁止殘留未引用 import；`L1018` 禁止模組函式呼叫他類私有方法。

---

## 2. 架構設計與異動檔案清單 (P02)

### 2.1 模組架構與核心資料流 (Architecture & Data Flow)

```text
Iterable[DagNodeSpec[TDagKey]]
  │
  ▼ (1) _validate_and_index_nodes (檢查型別/可雜湊/去重/排序鍵校驗)
  ▼ (2) _build_normalized_edges (after/before 轉 prereq->dependent、去重平行邊、
  │                              missing_target 處理、sealed 終端守門、自環攔截)
  ▼ (3) _solve_kahn_and_waves (Min-Heap Kahn 決定性排序 + 分層平行波次 waves)
  ▼ (4) _find_deterministic_cycle (若剩餘未造訪節點，三色 DFS 擷取確定性最小閉環)
  ▼ (5) _compute_transitive_closures + _mint_compiled_dag (MappingProxyType 凍結)
  ▼
CompiledDag[TDagKey]
  ├── Re-exported by: core.foundation.__all__ (7 syms) & core.surface.sdk.__all__ (53→57)
  └── Consumed by:    contributes/aggregator.py, installer/solver.py, space/registry.py
```

### 2.2 受影響與新建檔案清單 (Impacted & New Files Inventory)

| 檔案路徑 | 類型 | 職責與變更說明 |
| :--- | :---: | :--- |
| `core_v2/source/core/core/foundation/dag.py` | New | 實作偏序 DAG 原語、Kahn Min-Heap、平行波次、三色 DFS 環路還原與 `_mint_compiled_dag` |
| `core_v2/source/core/core/foundation/__init__.py` | Modify | 匯出 7 個 DAG 公開符號至 `__all__`（`TDagKey` 不入 `__all__`） |
| `core_v2/source/core/core/surface/sdk/__init__.py` | Modify | Re-export `CompiledDag`、`DagCycleError`、`DagNodeSpec`、`compile_dag`（53→57 符號） |
| `core_v2/source/core/core/metadata/contributes/aggregator.py` | Modify | `_ctb_sort_manifests_topologically` 改委派 `compile_dag(..., missing_target="ignore", on_cycle="append_remaining")` |
| `core_v2/source/core/core/packaging/installer/solver.py` | Modify | `_topological_order_plan` 改委派 `compile_dag(..., missing_target="ignore", on_cycle="append_remaining")` |
| `core_v2/source/core/core/filesystem/space/registry.py` | Modify | `presets`/`compose` 先解析目標維持 `SPACE_NOT_FOUND`，環路檢查改委派 `compile_dag(..., on_cycle="error")` |
| `core_v2/source/core/tests/test_core_architecture.py` | Modify | 補齊 `core.foundation.dag` 白名單、`core.filesystem.space` 放行 `dag`、`_ALLOWED_FROZEN_INIT_FNS` 納入 `_mint_compiled_dag` |
| `core_v2/source/core/tests/test_surface_sdk.py` | Modify | 更新 `expected_primary` 與 `53 -> 57` 符號鎖與零交集驗證 |
| `core_v2/source/core/tests/test_foundation_fs.py` | Modify | 新增 `core.foundation.dag` 完整功能與邊界單元測試（雙向夾層、波次、環路、`sealed`、平行邊、亂序確定性） |
| `core_v2/source/core/tests/test_metadata_packaging.py` | Modify | 補充驗證 `aggregator`/`solver` 收斂後菱形分支與自引用/環路降級回歸行為 |
| `core_v2/source/core/tests/test_vfs_storage_space.py` | Modify | 補充驗證 `registry.py` 同時存在 `pos_compose`/`neg_compose` 平行邊、`SPACE_NOT_FOUND` 與 `SPACE_CYCLE` |
| `core_v2/sub_module_design/foundation/foundation.md` | Modify | 同步 `dag.py` 公開契約區塊、`TDagKey` TypeVar 與 7 符號定義 |
| `core_v2/sub_module_design/surface/sdk.md` | Modify | 同步 `from core.foundation import (...)`、`__all__` 與 57 符號計數 |
| `core_v2/sub_module_design/surface/sdk_advanced.md` | Modify | 同步說明內文「主門面 53 符號」計數更新為 57 |

### 2.3 架構決策記錄 (Architecture Decision Records)

- **[P02:DR-01]** `CompiledDag` 所有內部索引映射（`_rank_by_id`、`_direct_deps`、`_direct_dependents`、`_ancestors_by_id`、`_descendants_by_id`）皆宣告為 `init=False, repr=False, compare=False` 並由 `_mint_compiled_dag` 轉 `MappingProxyType` 凍結寫入；公開欄位僅保留 `order`、`waves`、`has_cycle`、`cycle`，確保 `foundation.md` 1:1 活規格簡潔且通過 `verify_repo_meta.py`。
- **[P02:DR-02]** 當 `on_cycle="append_remaining"` 遭遇環路時，無環前置節點照常依 `level` 填入 `waves`，剩餘成環節點按 `(sort_key, tie_idx)` 排序後附加於 `order` 尾端並集中為單一尾端降級波次；環路子圖之 `ancestors`/`descendants` 皆以迭代 BFS 計算（免遞迴爆棧且在有環圖上安全收斂，保持非自反閉包）。

---

## 3. 介面契約與 API 簽名 (P03)

### 3.1 介面契約與核心簽名 (Interface Inventory & Method Signatures)

```python
TDagKey = TypeVar("TDagKey", bound=Hashable)
DagSortKey: TypeAlias = int | str | tuple["DagSortKey", ...]
DagMissingTargetPolicy: TypeAlias = Literal["error", "ignore"]
DagCyclePolicy: TypeAlias = Literal["error", "append_remaining"]

@dataclass(frozen=True, slots=True)
class DagNodeSpec(Generic[TDagKey]):
    id: TDagKey
    after: tuple[TDagKey, ...] = ()
    before: tuple[TDagKey, ...] = ()
    sealed: bool = False

class DagCycleError(ValueError, Generic[TDagKey]):
    cycle: tuple[TDagKey, ...]
    def __init__(self, cycle: Sequence[TDagKey], message: Optional[str] = None) -> None: ...

@dataclass(frozen=True, slots=True)
class CompiledDag(Generic[TDagKey]):
    order: tuple[TDagKey, ...]
    waves: tuple[tuple[TDagKey, ...], ...]
    has_cycle: bool = False
    cycle: tuple[TDagKey, ...] = ()
    @property
    def reverse_order(self) -> tuple[TDagKey, ...]: ...
    def rank(self, node_id: TDagKey) -> int: ...
    def direct_dependencies(self, node_id: TDagKey) -> frozenset[TDagKey]: ...
    def direct_dependents(self, node_id: TDagKey) -> frozenset[TDagKey]: ...
    def ancestors(self, node_id: TDagKey) -> frozenset[TDagKey]: ...
    def descendants(self, node_id: TDagKey) -> frozenset[TDagKey]: ...

def compile_dag(
    nodes: Iterable[DagNodeSpec[TDagKey]],
    *,
    key_fn: Optional[Callable[[TDagKey], DagSortKey]] = None,
    missing_target: DagMissingTargetPolicy = "error",
    on_cycle: DagCyclePolicy = "error",
) -> CompiledDag[TDagKey]: ...
```

- **錯誤與例外契約 (Error & Exception Contracts)**：重複節點 ID、非法型別/不可雜湊 ID、非法 `key_fn` 回傳、`sealed` 違規、缺失目標（`missing_target="error"`）與非法策略字面量一律拋 `ValueError`；自環或有向閉環於 `on_cycle="error"` 時拋 `DagCycleError`（`ValueError` 子類）；`CompiledDag` 查詢未知 `node_id` 拋 `KeyError`。
- **階段決策紀錄**：`[P03:DR-01]` `DagNodeSpec.__post_init__` 驗證 `after`/`before` 為 `tuple`、`sealed` 為純 `bool`、`id` 可雜湊；`DagCycleError.__init__` 驗證 `cycle` 為長度 `>= 2` 且 `cycle[0] == cycle[-1]` 之 `tuple`。

---

## 4. 定稿審查與文檔衝擊規劃 (P04)

### 4.1 交叉驗證與靈魂拷問 (Cross-Validation & Resilience Review)

- [x] **需求對齊**：FR-01 ~ FR-04 完整映射至 `dag.py`、雙門面匯出、3 處內核收斂與 Gate 0/活規格同步
- [x] **邊界防護**：EC-01 ~ EC-06 全數具明確攔截（重複邊去重、自環、有環閉包安全收斂、`SPACE_NOT_FOUND` 先行）
- [x] **依賴純淨**：`core.foundation.dag` 僅依賴 stdlib + `core.foundation.primitives`，維持單向六大功能域 DAG
- **靈魂拷問與防護解法**：
  1. *若兩不同節點由 `key_fn` 算出相同 `sort_key`，`heapq` 會否比較不可比較的 `TDagKey`？* 解法：堆項目統一採 `(sort_key, canonical_tie_str, first_seen_idx, node_idx)`，以全序整數 `node_idx` 保底，零 `TypeError`。
  2. *`registry.py` 中 `presets` 與 `compose` 同時存在且含平行邊會否破壞原有 `ordered_specs` 順序或報錯碼？* 解法：沿用既有 `_resolve_preset_targets` 先驗 `SPACE_NOT_FOUND`，`dag.py` 建圖去重平行邊，且捕獲 `DagCycleError` 轉譯為 `ErrorCode.SPACE_CYCLE`。

### 4.2 知識庫文檔衝擊與交付規劃 (Documentation Impact Plan)

| 維度 | 文件路徑 | 變更類型 | 交付內容與重點 |
| :--- | :--- | :---: | :--- |
| **活規格（Foundation）** | `core_v2/sub_module_design/foundation/foundation.md` | Modify | 新增 `dag.py` 公開契約區塊、`TDagKey` 與 7 符號 |
| **活規格（SDK）** | `core_v2/sub_module_design/surface/sdk.md` / `sdk_advanced.md` | Modify | 更新 57 符號 `__all__` 與計數說明 |
| **1.x 知識庫 (`docs/`)** | `docs/**` | N/A | 依波次邊界規範，1.x 主線知識庫零觸碰 |
| **微觀註解** | `dag.py` / 門面模組 Docstrings | Modify | 完整中文精簡契約註解，零工單編號 |
| **發布日誌** | `CHANGELOG.md` | N/A | 留待傘計畫整體結案時統一收錄 |

- **決策定稿**：**[P04:DR-01]** 鎖定 `sub_01` 全部實作與驗收清單，進入 Pre-Code Analyze Gate 後依序落地。

---

## 5. 實作任務清單與偏差紀錄 (P05)

### 5.1 實作任務清單 (Task Breakdown)

- [x] **TASK-01**：新增 `core_v2/source/core/core/foundation/dag.py` 並同步匯出至 `core/foundation/__init__.py` 與 `core/surface/sdk/__init__.py`
- [x] **TASK-02**：將 `aggregator.py`、`solver.py`、`registry.py` 三處手寫拓樸/環路邏輯收斂至 `compile_dag`
- [x] **TASK-03**：同步 `test_core_architecture.py` 白名單、`test_surface_sdk.py` 57 符號鎖及 `foundation.md` / `sdk.md` / `sdk_advanced.md` 活規格
- [x] **TASK-04**：於 `test_foundation_fs.py`、`test_metadata_packaging.py`、`test_vfs_storage_space.py` 補齊單元、邊界與收斂回歸測試並執行靶向與回歸驗證

### 5.2 實作偏差紀錄表 (Implementation Deviations)

| 任務編號 | 偏差等級 | 偏離描述與決策理由 | 處置方式 / 記錄 |
| :--- | :---: | :--- | :--- |
| - | - | 無偏差 | - |
