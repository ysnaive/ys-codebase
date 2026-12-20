# Core 2.0 Wave-2 演進增補架構規格書（`storage.local` 跨模組唯讀、`core.foundation.dag` 偏序原語與共用模組別名 Prefix-Trie 路由）

> **文件定位**：`Core 2.0` 進入 Wave-2（`agents-workflow` 三模組家族、`ast 2.0`、`knowledge-db 2.0`）前之微內核契約增補修訂規格（SSOT Addendum）
> **修訂版號**：`v1.0`
> **基準版本**：`Core 2.0` Wave-2 Preflight Baseline（`2026-12-19`，Scheme B 14 標準協議 + `53 / 38` 雙層零交集 SDK 門面）
> **涵蓋功能域**：`Domain 1 (core.foundation)`、`Domain 2 (core.filesystem.vfs)`、`Domain 6 (core.surface.cli, core.surface.sdk)`
> **狀態**：`Confirmed Addendum Spec — Ready for Implementation & Living-Spec Atomic Sync`

## 1. 修訂背景與三大增補決策總覽

在展開 `agents-workflow 2.0` 三模組家族（`agents-workflow`、`agents-workflow-coding`、`agents-workflow-session-audit`）與 `ast 2.0` 細部設計時，浮現出三項屬於 `Core 2.0` 微內核層級的正交基礎設施收斂需求：

1. **`ScopedVfs` 之 `storage.local://` 跨模組唯讀開放（`REV-01`）**：`agents-workflow` 編譯後將規範與模板發布於自身 `storage.local://@/published/{standards,templates}` 並透過 `contributes/core.json` 暴露 `standard://` 與 `template://` 語意協議。若維持 `storage.local://` 跨模組讀取封鎖，下游模組將被迫透過多餘的代理 `@task` RPC 搬運純靜態文本。將跨模組讀隔離收斂為僅保護含機密憑證的 `config.local://`，可讓 `storage.local://` 與 `storage://`、`cache://` 統一對齊「**自身可讀寫、跨模組唯讀**」的一致模型。
2. **`core.foundation.dag` 確定性偏序有向無環圖原語（`REV-02`）**：借鏡兄弟倉 `yslib.net` 廣泛驗證之 `ApplicationContext`（Kahn + 字典序平手決勝 + 逆序釋放）與 `PosetGraph` 五公理（`after`/`before` 無侵入夾層插入、`sealed` 終端保護、傳遞閉包查詢、三色 DFS 精確最小閉環路徑還原），將散落於內核 4 處（`ContributesAggregator`、`DependencySolver`、`SpaceRegistry`、`UriMountTable`）及下游模組（Plan DAG、擴充管線夾層、架構邊界守門）的重複拓樸邏輯統一收斂為零 I/O 純標準庫原語。
3. **共用模組別名 Prefix-Trie 虛擬聚合路由與惰性碰撞攔截（`REV-03`）**：允許同一能力家族的多個獨立模組（如 `agents-workflow`、`agents-workflow-coding`、`agents-workflow-session-audit`）共同宣告模組別名 `"aw"`，使開發者與 AI Agent 可統一以 `yscb aw <cmd>` 直覺呼叫；安裝與註冊期零報錯，無歧義子命令直通目標模組正式 `TaskId`，僅於 CLI 實際呼叫命中跨模組同名碰撞節點時惰性截斷並提示改用模組全名。

| 修訂編號 | 修訂主題 | 核心異動套件 | 公開 SDK / CLI 契約影響 | 嚴格保持不變之安全與架構不變量 |
| :--- | :--- | :--- | :--- | :--- |
| **`REV-01`** | `storage.local://` 跨模組唯讀對齊 | `core.filesystem.vfs` (`scoped.py`) | 無公開簽名新增；外部模組可唯讀讀取他模組 `storage.local://<other>/...` 及指向該處之 `uri_schemes` 別名 | `config.local://`（`0o600` 機密）維持讀寫雙禁；`storage.local://` 跨模組寫入維持 `ACCESS_DENIED`；嚴禁模組註冊指向他模組 `storage.local` 之別名協議 |
| **`REV-02`** | `core.foundation.dag` 偏序拓樸原語 | `core.foundation` (`dag.py`), `core.surface.sdk` | `core.foundation` 與 `core.surface.sdk` 同步匯出 `DagNodeSpec`、`CompiledDag`、`DagCycleError`、`compile_dag`（主 SDK 由 53 擴為 57 符號，與 `sdk.advanced` 38 符號維持零交集） | 100% 純記憶體、零 I/O、零鎖、零 `Any`、零執行器（Runner / ThreadPool）耦合；維持六大功能域單向匯入白名單 |
| **`REV-03`** | 共用模組別名 Prefix-Trie 路由 | `core.surface.cli` (`parser.py`, `help_renderer.py`) | `CliCommandNode` 擴充選配欄位 `shared_modules` 與 `ambiguous_owners`；`tasks.index.json` 維持 `schema_version = 2` 零變更 | `core` 保留命令與已安裝模組正式 `ModuleId` 絕對優先（防劫持）；`TaskId`、SDK RPC、`ConfigStore`、`ScopedVfs`、審批 Token 與 `FlightLog` 100% 綁定正式 `ModuleId` |

## 2. 修訂一（`REV-01`）：`ScopedVfs` `storage.local://` 跨模組唯讀開放

### 2.1 Scheme B 模組隔離協議讀寫矩陣校準

在 `Core 2.0` Scheme B 14 組標準語意協議中，4 組與模組命名空間（首段 `<module_id>/` 或 `@/`）綁定的協議於修訂後形成完全正交的「機密 vs. 非機密」對稱分層：

| 協議 Token | 物理映射路徑 | 版控追蹤 (`GIT_TRACKED`) | 自身 `@/` 讀寫權 | 跨模組讀取權 (`ScopedVfs`) | 跨模組寫入權 (`ScopedVfs`) | 設計定位與典型資產 |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| `config.local://` | `yscb://config.local/` | `N` | 讀 / 寫 | **禁止 (`ACCESS_DENIED`)** | **禁止 (`ACCESS_DENIED`)** | 本機機密憑證、API Token（POSIX `0o600`/`0o700`、Win32 Owner-Only DACL） |
| `storage.local://` | `yscb://storage.local/` | `N` | 讀 / 寫 | **允許（唯讀）** | **禁止 (`ACCESS_DENIED`)** | 模組本機 SQLite WAL 狀態庫（`ModuleDatabase`）、本機編譯發布靜態資產（如 `published/standards`） |
| `cache://` | `yscb://.cache/` | `N` | 讀 / 寫 | **允許（唯讀）** | **禁止 (`ACCESS_DENIED`)** | 可隨時清除重建之快取與 `3+1` 飛行日誌（如 `cache://logs/perf/*.jsonl`） |
| `storage://` | `yscb://storage/` | `Y` | 讀 / 寫 | **允許（唯讀）** | 預設禁止（僅 `AccessPolicy` 顯式授權非 `core` 區可寫） | 隨專案 Git 追蹤之模組結構化持久化資料 |

### 2.2 `core/filesystem/vfs/scoped.py` 精確變更規格

1. **收斂 `_MODULE_READ_ISOLATED_SCHEMES` 常數**：
   ```python
   _MODULE_ISOLATED_SCHEMES: Final[frozenset[str]] = frozenset(
       {
           "config.local",
           "cache",
           "storage.local",
       }
   )
   _MODULE_READ_ISOLATED_SCHEMES: Final[frozenset[str]] = frozenset(
       {
           "config.local",
       }
   )
   ```
2. **移除不再需要的 `allow_storage_local_root` 內部特判參數**：
   - 原實作因 `storage.local` 處於 `_MODULE_READ_ISOLATED_SCHEMES` 內，為讓 `core.filesystem.storage`（`ModuleDatabase`）能呼叫 `ScopedVfs.try_get_physical_path(SemanticUri("storage.local", ""))` 探測根目錄，在 `_is_foreign_read_isolated_uri`、`_check_scheme_read_error` 與 `_assert_scheme_read_allowed` 中引入了 `allow_storage_local_root: bool` 特例分支。
   - 將 `"storage.local"` 移出 `_MODULE_READ_ISOLATED_SCHEMES` 後，`storage.local://` 根與子路徑對所有模組之讀取探測天然放行，可直接刪除 `allow_storage_local_root` 關鍵字參數與特例判斷，讓 `_is_foreign_read_isolated_uri` 專注攔截 `yscb://.temp`（及 `.staging_*` / `.tmp_*`）與非自身之 `config.local://<other>/...`（含空 `rel_path` 之 `config.local://` 根目錄列舉）。

### 2.3 嚴格維持不變之四大安全防線

1. **跨模組寫入與授權硬阻斷不變**：
   - `_freeze_extra_writable_schemes` 依舊以 `_MODULE_ISOLATED_SCHEMES` 為準，禁止將 `"storage.local"` 授予任何非 `core` 模組之 `AccessPolicy.extra_writable_schemes`。
   - `_check_scheme_write_error` 依舊強制檢驗 `sch in ("config.local", "storage.local", "cache")` 時 `first_seg == cfg.module_id.value`，任何跨模組寫入、刪除、建目錄或搬移（含透過覆蓋掛載路徑穿透）一律拋出 `YscbError(ErrorCode.ACCESS_DENIED)`。
   - 透過模組貢獻之別名協議（如 `standard://` $\to$ `storage.local://agents-workflow/published/standards`）執行任何他模組寫入時，依 `ScopedVfs` 跨模組寫入擁有者邊界先驗規則，統一拋出 `YscbError(ErrorCode.ACCESS_DENIED)`（維持 `CoreUriSchemeContribution` 精簡契約，不額外引入別名層唯讀旗標）。
2. **`ContributesAggregator` 自訂協議擁有者邊界不變**：
   - `core/metadata/contributes/aggregator.py` 中之 `ctb_check_contributed_target_uri` 與 `ctb_check_space_uri_boundary` **維持原狀**：模組 `M` 貢獻 `uri_schemes` 或 `spaces` 時，若目標指向 `storage.local://`，其首段仍必須等於 `M` 自身（或使用 `@/` 自動綁定至 `M`）。這保證只有資產擁有者（如 `agents-workflow`）有權將自身 `storage.local://@/published/...` 暴露為全域語意協議，杜絕第三方模組搶註指向他模組內部 `storage.local` 子路徑的別名。
3. **宿主控制面遮蔽與快照排除不變**：
   - `_YSCB_ROOT_RESERVED_FIRST_SEGS` 維持包含 `"storage.local"`，確保 `project://` 與 `yscb://` 共址時一般專案空間掃描不會誤將 `yscb://storage.local/` 當作普通專案目錄；`SnapshotVault` 亦維持排除 `config.local/`、`storage.local/` 與 `.cache/`。
4. **`import_tree_dereferencing_symlinks` 重疊防護不變**：
   - `yscb://` 屬於 `_KERNEL_ONLY_SCHEMES`，且 `config.local://` 屬於 `_MODULE_READ_ISOLATED_SCHEMES`，因此將包含 `yscb_root` 或他模組 `config.local` 之外部祖先目錄傳入 `import_tree_dereferencing_symlinks` 時，依舊被 `ErrorCode.ACCESS_DENIED` 阻斷。

## 3. 修訂二（`REV-02`）：`core.foundation.dag` 確定性偏序有向無環圖原語

### 3.1 設計原則與職責邊界

- **所屬位置**：新增 `core_v2/source/core/core/foundation/dag.py`，同域僅依賴 Python 3.11+ 標準庫（`collections.abc`、`dataclasses`、`heapq`、`typing`）與 `core.foundation.primitives`（`require_pure_bool`、`require_pure_str`、`require_typed_tuple`）。
- **純資料結構與拓樸編譯定位**：
  - 負責：雙向偏序邊（`after` 與 `before`）正規化、`sealed` 終端依賴守門、缺失目標策略（`"error"` / `"ignore"`）、Kahn's Algorithm + Min-Heap 決定性平手決勝排序、分層平行波次（`waves`）計算、三色 DFS 精確最小有向環路路徑還原，以及惰性／快取傳遞閉包查詢（`ancestors` / `descendants`）。
  - 不負責：不包含任何 callback 委派、執行緒池、`asyncio`、程序派發或 I/O 副作用（動態任務執行一律屬於 Domain 5 `execution` 或業務模組職責）。
- **零 `Any` 型別安全**：嚴格遵守 `Core 2.0` 全庫零 `typing.Any` 規範，節點識別碼以 `TDagKey = TypeVar("TDagKey", bound=Hashable)` 約束，自訂平手決勝鍵以遞迴聯集型別別名 `DagSortKey` 約束。

### 3.2 公開契約簽名（`core.foundation` 與 `core.surface.sdk` 1:1 對齊規格）

```python
from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Generic, Literal, Optional, TypeAlias, TypeVar

TDagKey = TypeVar("TDagKey", bound=Hashable)

DagSortKey: TypeAlias = int | str | tuple["DagSortKey", ...]
DagMissingTargetPolicy: TypeAlias = Literal["error", "ignore"]
DagCyclePolicy: TypeAlias = Literal["error", "append_remaining"]


@dataclass(frozen=True, slots=True)
class DagNodeSpec(Generic[TDagKey]):
    """單一偏序有向圖節點宣告（frozen/slots）。

    語意約定：
    - `after`: 當前節點 `id` 必須排在這些前置節點之後執行（有向邊：`dep -> id`）。
    - `before`: 當前節點 `id` 必須排在這些後續節點之前執行（有向邊：`id -> upper`，支援無侵入夾層插入 `A < C < B`）。
    - `sealed`: 若為 `True`，標示該節點為封閉終端葉節點，禁止任何其他節點將其列於 `after`，亦禁止自身宣告非空 `before`。
    """

    id: TDagKey
    after: tuple[TDagKey, ...] = ()
    before: tuple[TDagKey, ...] = ()
    sealed: bool = False


class DagCycleError(ValueError, Generic[TDagKey]):
    """當偏序有向圖存在自依賴或跨節點有向閉環且 `on_cycle='error'` 時拋出之結構化例外。

    不變量：
    - `self.cycle` 恆為長度 `>= 2` 且首尾相同（`cycle[0] == cycle[-1]`）之最小有向閉環節點序列，例如 `('A', 'B', 'D', 'A')` 代表 `A` 需先於 `B`、`B` 需先於 `D`、`D` 又需先於 `A`（或依賴鏈閉環）。
    """

    cycle: tuple[TDagKey, ...]

    def __init__(self, cycle: Sequence[TDagKey], message: Optional[str] = None) -> None:
        ...


@dataclass(frozen=True, slots=True)
class CompiledDag(Generic[TDagKey]):
    """完成拓樸求解與閉包索引之不可變有向圖產物（frozen/slots）。"""

    order: tuple[TDagKey, ...]
    waves: tuple[tuple[TDagKey, ...], ...]
    has_cycle: bool = False
    cycle: tuple[TDagKey, ...] = ()
    _rank_by_id: Mapping[TDagKey, int] = field(default_factory=dict, init=False, repr=False, compare=False)
    _direct_deps: Mapping[TDagKey, frozenset[TDagKey]] = field(default_factory=dict, init=False, repr=False, compare=False)
    _direct_dependents: Mapping[TDagKey, frozenset[TDagKey]] = field(default_factory=dict, init=False, repr=False, compare=False)
    _ancestors_by_id: Mapping[TDagKey, frozenset[TDagKey]] = field(default_factory=dict, init=False, repr=False, compare=False)
    _descendants_by_id: Mapping[TDagKey, frozenset[TDagKey]] = field(default_factory=dict, init=False, repr=False, compare=False)

    @property
    def reverse_order(self) -> tuple[TDagKey, ...]:
        """回傳 `order` 之確定性逆序元組（供資源釋放、卸載或回滾管線使用）。"""
        ...

    def rank(self, node_id: TDagKey) -> int:
        """回傳 `node_id` 於 `order` 中之 0-based 拓樸序索引；未知節點拋出 `KeyError`。"""
        ...

    def direct_dependencies(self, node_id: TDagKey) -> frozenset[TDagKey]:
        """回傳 `node_id` 直接前置依賴集合（即所有必須在 `node_id` 之前完成的鄰接節點）。"""
        ...

    def direct_dependents(self, node_id: TDagKey) -> frozenset[TDagKey]:
        """回傳直接依賴 `node_id` 之後繼節點集合（即所有必須在 `node_id` 之後執行的鄰接節點）。"""
        ...

    def ancestors(self, node_id: TDagKey) -> frozenset[TDagKey]:
        """回傳 `node_id` 之非自反傳遞前置依賴閉包（所有直接與間接前置節點）。"""
        ...

    def descendants(self, node_id: TDagKey) -> frozenset[TDagKey]:
        """回傳 `node_id` 之非自反傳遞後繼閉包（所有直接與間接下游節點）。"""
        ...


def compile_dag(
    nodes: Iterable[DagNodeSpec[TDagKey]],
    *,
    key_fn: Optional[Callable[[TDagKey], DagSortKey]] = None,
    missing_target: DagMissingTargetPolicy = "error",
    on_cycle: DagCyclePolicy = "error",
) -> CompiledDag[TDagKey]:
    """編譯偏序節點集合為唯一確定之 `CompiledDag`。"""
    ...
```

### 3.3 演算法細節與邊界不變量

1. **輸入校驗與決定性平手決勝鍵（`effective_key`）**：
   - `nodes` 中每個元素必須為 `DagNodeSpec`，且 `node.id` 必須可雜湊（`isinstance(node.id, Hashable)`）且不可重複；發現重複 `node.id` 立即拋出 `ValueError(f"Duplicate DAG node id: {node.id!r}")`。
   - 若呼叫端提供 `key_fn`，對每個節點預先計算一次 `sort_key = key_fn(node.id)` 並驗證其滿足 `DagSortKey`（純 `int`［排除 `bool`］、純 `str` 或由其遞迴組成的 `tuple`）；未提供 `key_fn` 時，若全數節點 `id` 同為純 `str` 或同為純 `int` 則直接以 `node.id` 為排序鍵，否則以 `(str(node.id), first_seen_index)` 保底，且若兩個不同節點算出相同 `sort_key`，一律附加正規化次序防止 `heapq` 比較不可比較之 `TDagKey` 實例。
2. **`after` / `before` 統一有向邊歸約與 `sealed` 守門**：
   - 統一以「前置節點 $\to$ 後繼節點（`prereq -> dependent`）」建構執行先後圖：
     - `node` 宣告 `after=(dep,)` $\implies$ 前置為 `dep`、後繼為 `node.id`（即 `dep` 先於 `node.id`）。
     - `node` 宣告 `before=(upper,)` $\implies$ 前置為 `node.id`、後繼為 `upper`（即 `node.id` 先於 `upper`）。
   - **自依賴攔截**：若 `node.id in node.after` 或 `node.id in node.before`，立即視為長度 2 之自閉環 `(node.id, node.id)`，依 `on_cycle` 拋出 `DagCycleError((node.id, node.id))`（注意：與 `ContributesAggregator` 相容需求可於呼叫端過濾自引用或顯式攔截；`ContributesAggregator` 內部建構 `DagNodeSpec` 時維持現有忽略自引用語意 `dep_id != mid`）。
   - **未定義目標處理（`missing_target`）**：
     - `"error"`（預設）：若 `after` 或 `before` 引用不在 `nodes` 內的目標 ID，立即拋出 `ValueError`，精確指明來源節點、方向（`after` / `before`）與缺失目標 ID。
     - `"ignore"`：靜默略過不在 `nodes` 內的目標 ID（專供已安裝模組子集拓樸排序或選配模組軟依賴排序使用）。
   - **終端封閉守門（`sealed=True`）**：
     - 若節點 `S` 標記 `sealed=True` 且自身宣告非空的有效 `before` 目標，立即拋出 `ValueError(f"Sealed DAG node {S.id!r} cannot declare 'before' targets.")`。
     - 若任何其他節點 `X` 的 `after` 指向 `sealed=True` 的節點 `S`，立即拋出 `ValueError(f"DAG node {X.id!r} cannot depend on sealed terminal node {S.id!r}.")`。
3. **Kahn's Algorithm 最小堆積求解與分層平行波次（`waves`）計算**：
   - **線性序列 `order`**：將所有 `in_degree == 0` 節點推入 `ready_heap`（以預計算之唯一 `(sort_key, tie_idx)` 排序）；每次 `heappop` 最小節點 `u` 寫入 `order`，並遍歷 `u` 的直接後繼 `v`（按 `(sort_key, tie_idx)` 序）遞減 `in_degree[v]`，歸零者立即 `heappush`。這保證與 `ContributesAggregator` 現有最小堆積 Kahn 順序 **100% 位元級一致**。
   - **分層平行波次 `waves`**：每個無環節點 `u` 的波次深度定義為 `level[u] = 0`（無前置依賴時）或 `1 + max(level[p] for p in direct_deps[u])`；同屬 `level == k` 的所有節點按 `(sort_key, tie_idx)` 排成 `waves[k]: tuple[TDagKey, ...]`。同一 `wave` 內的節點彼此無任何直接或間接依賴，可直接由平行執行器（如平行盲審子代理或批次建置）安全併發派發。
4. **三色 DFS 精確最小有向環路還原（`DagCycleError`）**：
   - 當 `len(order) < total_nodes` 時，必存在至少一個有向環。
   - 對尚未進入 `order` 的剩餘子圖節點（按 `(sort_key, tie_idx)` 順序作為起始點與鄰居走訪順序），沿「依賴方向（`dependent -> prereq` 或正向執行邊 `prereq -> dependent` 皆可，統一沿**正向執行邊 `prereq -> dependent`** 走訪並輸出 `("A", "B", "D", "A")` 代表 `A -> B -> D -> A` 先後閉環）」執行三色 DFS（`0=UNVISITED`, `1=VISITING`, `2=VISITED`）：
     - 首次遇到 `state[nxt] == 1` 時，自 `path_stack` 擷取 `nxt` 首次出現位置至棧頂並補上尾端 `nxt`，得到**確定性最小簡單有向閉環 `cycle_tuple`**。
   - 若 `on_cycle == "error"`（預設）：立即拋出 `DagCycleError(cycle_tuple)`。
   - 若 `on_cycle == "append_remaining"`（供 `ContributesAggregator` 容錯模式使用）：不拋例外，將剩餘未造訪節點按 `(sort_key, tie_idx)` 排序後附加至 `order` 尾端、單獨組成尾端降級波次，並回傳 `CompiledDag(..., has_cycle=True, cycle=cycle_tuple)`。

### 3.4 內核既有重複實作收斂對照表

| 內核模組 | 現有手寫函式 | 改用 `core.foundation.dag` 後之收斂方式 |
| :--- | :--- | :--- |
| `core/metadata/contributes/aggregator.py` | `_ctb_sort_manifests_topologically` | 以 `compile_dag(..., key_fn=_ctb_topo_rank_key, missing_target="ignore", on_cycle="append_remaining")` 取代手寫 `heapq` 迴圈，輸出順序 100% 不變 |
| `core/packaging/installer/solver.py` | `_topological_order_plan` | 以 `compile_dag(..., key_fn=_module_priority_key, missing_target="ignore", on_cycle="append_remaining")` 取代手寫 DFS `_visit`，消除與 `aggregator.py` 在菱形分支下的拓樸序分歧 |
| `core/filesystem/space/registry.py` | `presets` / `compose` DFS 環路檢查 | 可直接委派 `compile_dag(..., on_cycle="error")` 捕捉 `DagCycleError` 並轉譯為 `YscbError(ErrorCode.SPACE_CYCLE, ...)` |
| `core/filesystem/vfs/mount.py` | `_resolve_alias_chain` 環路檢查 | 單鏈走訪同時具備能力遮罩 `&` 折疊，維持現有超輕量迴圈（零額外域間依賴） |

## 4. 修訂三（`REV-03`）：共用模組別名 Prefix-Trie 虛擬聚合路由與惰性碰撞攔截

### 4.1 隔離範圍與零執行期污染保證

模組別名（`Module.aliases` $\to$ `tasks.index.json` 之 `module_aliases`）在 `Core 2.0` 中**純屬 CLI 命令樹路由糖衣**，不參與任何內核執行期定址：
- `TaskId`（如 `agents-workflow-session-audit.session_trace`）、SDK `TaskRef` / `ctx.call()`、生成的強型別 SDK stub、`ConfigStore`（`<module>:<key>`）、`ScopedVfs`（`@/` 綁定）、`ApprovalTokenStore`（以真實 `task_entry.task_id` 計算 `args_hash`）以及 `FlightLogRouter`（紀錄真實 `task_id`），**100% 綁定模組正式 `ModuleId`**。
- `tasks.index.json` 格式維持 `TASKS_INDEX_SCHEMA_VERSION = 2` **零欄位變動**：各模組只需在自身 `Module` 子類宣告 `aliases = ("aw",)` 即可。

### 4.2 `CliCommandNode` 結構擴充契約（`core/surface/cli/parser.py`）

於 `CliCommandNode` 尾端新增兩個具備空元組預設值的欄位，100% 相容所有既有位置與關鍵字建構呼叫：

```python
@dataclass(slots=True)
class CliCommandNode:
    canonical_path: tuple[str, ...]
    summary: str = ""
    aliases: tuple[str, ...] = ()
    owner_module: Optional[ModuleId] = None
    default_task: Optional[IndexedTaskEntry] = None
    children: dict[str, CliCommandNode] = field(default_factory=dict)
    alias_to_child: dict[str, str] = field(default_factory=dict)
    shared_modules: tuple[ModuleId, ...] = ()
    ambiguous_owners: tuple[ModuleId, ...] = ()
```

欄位不變量：
- **一般單一模組節點**：`owner_module` 為該 `ModuleId`，`shared_modules == ()`，`ambiguous_owners == ()`。
- **共用別名虛擬聚合節點（及其下跨模組共用的中間群組節點）**：`owner_module` 為 `None`（若該子樹節點僅來自單一模組則保留該 `ModuleId`），`shared_modules` 按字典序保存參與該虛擬節點的 `ModuleId` 元組（長度 $\ge 2$）。
- **發生跨模組碰撞之節點**：`ambiguous_owners` 按字典序保存所有在此路徑發生衝突的 `ModuleId` 元組（長度 $\ge 2$），且 `default_task` 強制設為 `None` 以防誤執行任一方任務。

### 4.3 五大精確路由與碰撞規則（Rules R1 ~ R5）

#### R1：核心保留命令與正式模組全名（`ModuleId`）絕對優先
1. `reserved_root_tokens`（啟動器自舉保留字 `{"init", "self-update"}` 加上 `core` 模組所有頂層命令名稱與別名）擁有最高優先權，任何外部模組之 `module_id` 或 `module_aliases` 皆不得覆蓋或混入。
2. 已安裝外部模組的**正式全名 `mod_idx.module_id.value`** 永遠獨佔 `root.children[mod_name]`：若模組 `alpha` 宣告 `aliases = ("beta",)`，而工作區同時安裝了正式模組 `beta`，則 `beta` 100% 歸屬正式模組 `beta`，且 `"beta"` 自 `alpha` 節點的顯示 `aliases` 中剔除（100% 保留現有防劫持契約）。

#### R2：單一模組別名直連 vs. 多模組共用別名虛擬節點建構
對所有非保留且不與任何已安裝正式 `module_id.value` 重名的頂層模組別名 `al`，先收集宣告該別名（且具備至少一個 `CLI_AND_SDK` 暴露任務）之模組清單 `holders: tuple[ModuleTasksIndex, ...]`（按模組字典序排列）：
1. **`len(holders) == 1`（單一模組獨享別名）**：維持現有輕量機制，寫入 `root.alias_to_child[al] = holders[0].module_id.value`，不額外複製子樹。
2. **`len(holders) >= 2`（多模組共用別名，如 `"aw"`）**：
   - 於 `root.children[al]` 建立虛擬聚合根節點：
     - `canonical_path = (al,)`
     - `summary = f"Shared alias '{al}' across modules: {', '.join(m.module_id.value for m in holders)}"`
     - `owner_module = None`
     - `shared_modules = tuple(m.module_id for m in holders)`
   - **保留正式模組別名顯示**：`_prune_inactive_node_aliases` 判定頂層正式模組節點 `mod_node.aliases` 時，除了檢查 `root.alias_to_child.get(al) == mod_name`，若 `al in root.children and mod_node.owner_module in root.children[al].shared_modules`，亦視為**有效活躍別名**予以保留，使 `yscb --help` 的 `MODULE COMMANDS:` 清單中各家族模組後方皆如實顯示 `(aw)`。
   - **頂層 `yscb --help` 不重複列出虛擬節點**：`HelpRenderer` 渲染 `is_root` 的 `MODULE COMMANDS:` 時，過濾掉 `child.owner_module is None and bool(child.shared_modules)` 之虛擬聚合節點，保持頂層模組清單乾淨不重影；但直接執行 `yscb aw --help` 時完整渲染該虛擬聚合節點。

#### R3：Prefix-Trie 多層子命令遞迴合併與碰撞標記矩陣
將 `holders` 內各模組的 `cli_tasks` 按 Prefix-Trie 逐段掛載合併至虛擬聚合根節點 `root.children[al]` 時，遵循以下精確合併真值表：

| 既有虛擬節點 `V` 狀態 | 新掛載模組 `M` 於同路徑之角色 | 合併結果與 `ambiguous_owners` 標記行為 |
| :--- | :--- | :--- |
| **純子命令群組**（`V.children` 非空、`V.default_task is None`、`V.ambiguous_owners == ()`） | **純子命令群組**（如兩模組皆有 `plan <subcmd>`） | **無衝突遞迴合併**：更新 `V.shared_modules` 納入 `M`，繼續向下合併各自的子命令（如 `aw plan init` 與 `aw plan verify-gate` 皆可無歧義直通！） |
| **純子命令群組**（無 `default_task`） | **無位置參數之群組預設任務**（`M` 在此路徑有 `default_task` 且 `args == ()`） | **允許共存**：`V.default_task` 設為 `M` 的任務（單獨呼叫群組路徑跑 `M`，呼叫具體子命令下鑽至對應模組）；若後續又有第三個模組也掛載 `default_task` 則轉為碰撞 |
| **純子命令群組**（`V.children` 非空） | **帶位置參數之葉任務**（`M` 在此路徑有 `default_task` 且 `len(args) > 0`） | **語意碰撞**：因 `yscb aw <grp> <tok>` 無法無歧義區分位置參數與子命令，將 `V.default_task = None` 並將雙方模組寫入 `V.ambiguous_owners`（但 `V.children` 下未撞名的明確子命令仍保留供 `--help` 檢視；見下方截斷規則） |
| **葉任務節點**（`V.default_task is not None` 或 `V.ambiguous_owners` 已非空） | **同名葉任務**（`M` 也在同一完整路徑宣告任務） | **同名葉碰撞**：`V.default_task = None`，將原 `owner` 與 `M` 合併排序寫入 `V.ambiguous_owners` |
| **子命令級別名碰撞**（同一虛擬父節點下，模組 `A` 與模組 `B` 的不同任務宣告了相同子命令 `alias` `k`，或 `A` 的子別名 `k` 撞到 `B` 的正式子命令名 `k`） | 同層 Token `k` 競爭 | **正式子命令名優先於他模組子別名**（與頂層規則對稱）；若兩者皆為跨模組子命令 `aliases` 且指向不同模組的任務，則於父節點 `children[k]` 建立僅含 `ambiguous_owners=(mod_a, mod_b)` 之碰撞哨兵節點（並自 `alias_to_child` 移除 `k`），使呼叫該歧義子別名時統一觸發歧義報錯而非靜默先搶先贏 |

> **路徑前綴含帶位置參數葉任務之防護**：若虛擬節點 `V` 因「一方為帶位置參數 `args` 之葉任務、另一方為子命令群組」而已標記 `V.ambiguous_owners` 非空，當呼叫端輸入 `yscb aw <V> ...` 時，解析器在抵達 `V` 的當下即截斷報歧義（要求改用 `yscb <full-module-name> <V> ...`），徹底杜絕將位置參數誤當成另一模組的子命令執行！

#### R4：模組根預設任務（`cli=()`）於共用別名下之行為
當使用者單獨執行 `yscb aw`（未帶任何子命令）時，直接由 R3 掛載規則自然推導，零額外特例：
- **0 個模組定義 `cli=()`**：`root.children["aw"].default_task is None` 且 `ambiguous_owners == ()` $\implies$ 輸出 `yscb aw --help` 聚合說明頁。
- **恰 1 個模組定義 `cli=()`（且 `args == ()`）**：`root.children["aw"].default_task` 指向該唯一根任務 $\implies$ 無歧義執行該任務。
- **1 個模組定義帶位置參數 `cli=()`（`len(args) > 0`）且他模組有子命令，或 $\ge 2$ 個模組同時定義 `cli=()`**：`root.children["aw"].ambiguous_owners` 非空：
  - 若使用者**單獨呼叫 `yscb aw`**（無後續子命令 Token，或僅帶未知位置參數）：立即觸發歧義截斷報錯，列出衝突模組全名。
  - 若使用者**明確呼叫底下無碰撞子命令**（如 `yscb aw session-trace`），且根碰撞僅源於多個無位置參數 `cli=()` 競爭（而非帶 `args` 根任務與子命令名稱語意重疊）：解析器允許繼續下鑽至明確子命令 `session-trace` 直通執行！

#### R5：惰性 CLI 截斷診斷格式與 `HelpRenderer` 呈現規格
1. **惰性碰撞拋錯契約（`parser.py`）**：
   - 當 `resolve_cli_invocation_with_tree` 最終停駐之目標節點 `cur.ambiguous_owners` 非空（或在帶位置參數碰撞中間節點截斷）且**未請求 `--help`** 時，拋出結構化 `YscbError`：
     - `code`: `ErrorCode.CODEC_VALIDATION_FAILED`
     - `message`: `"Ambiguous command 'yscb aw <subpath>': matched multiple modules sharing alias 'aw' (agents-workflow, agents-workflow-coding)."`
     - `remediation`: `"Invoke with an explicit module name instead: 'yscb agents-workflow <subpath>' or 'yscb agents-workflow-coding <subpath>'."`
   - 當使用者對碰撞節點顯式附加 `--help`（如 `yscb aw doctor --help`）：若該碰撞節點無任何子命令（純葉碰撞），同樣拋出上述明確歧義指引（或於 `HelpRenderer` 列出衝突模組清單），確保 Agent 與人類立即獲知應改查哪兩個全名指令。
2. **`HelpRenderer` 聚合說明頁渲染（`help_renderer.py`）**：
   - 當 `node.shared_modules` 非空且 `len(node.canonical_path) == 1` 時：
     - `HUMAN_TTY` 橫幅標題渲染為：`YS-Codebase Shared Alias: <alias>`
     - 於摘要下方輸出：`Modules  : agents-workflow, agents-workflow-coding, agents-workflow-session-audit`
   - 於 `AVAILABLE SUBCOMMANDS:` / `SUBCOMMANDS:` 列表中：
     - 若子節點 `child.ambiguous_owners` 非空：右側摘要固定渲染為 `[AMBIGUOUS] Provided by multiple modules (mod_a, mod_b); use full module name`。
     - 若子節點屬於單一 `child.owner_module` 且父節點為跨模組虛擬節點（`bool(node.shared_modules)`）：於安全徽章後、摘要前或句尾附上輕量來源標記（如 `[SAFE] (agents-workflow-session-audit) Analyze FlightLog and session transcripts`），使開發者與 Agent 執行一次 `yscb aw -h` 即可完整掌握家族全貌與來源歸屬。

## 5. 受影響檔案、1:1 活規格原子同步清單與驗收測試矩陣

> **重要工程護欄（`verify_repo_meta.py` Living-Spec 1:1 AST 對齊守門）**：
> `core_v2/verify_repo_meta.py` 會嚴格驗證 `core_v2/sub_module_design/` 下 18 份 Core 活規格與 `core_v2/source/core/` 執行期 AST 之 1:1 對齊。因此進入實作階段時，**以下源碼變更與對應活規格更新必須於同一次變更中原子同步落地**，並以 `python -B -W error::ResourceWarning core_v2/verify_repo_meta.py` 與 `python yscb.py dev test core --all-scopes` 雙重驗收。

### 5.1 檔案級實作與活規格同步清單

| 變更群組 | 目標檔案路徑（相對於 `core_v2/`） | 變更性質 | 關鍵實作與對齊要點 |
| :--- | :--- | :---: | :--- |
| **`REV-01` VFS** | `source/core/core/filesystem/vfs/scoped.py` | Modify | `_MODULE_READ_ISOLATED_SCHEMES` 改為 `frozenset({"config.local"})`；清理 `allow_storage_local_root` 內部特判參數 |
| **`REV-01` 活規格** | `sub_module_design/filesystem/vfs.md` | Modify | 更新 §2 表格註記與 §4.5 跨模組讀取隔離敘述（僅 `config.local://` 強制跨模組讀隔離；`storage.local://` 對齊跨模組唯讀、寫入隔離） |
| **`REV-02` DAG** | `source/core/core/foundation/dag.py` | **New** | 實作 `TDagKey`、`DagSortKey`、`DagMissingTargetPolicy`、`DagCyclePolicy`、`DagNodeSpec`、`DagCycleError`、`CompiledDag`、`compile_dag` |
| **`REV-02` 門面** | `source/core/core/foundation/__init__.py` | Modify | 匯出 `CompiledDag`、`DagCycleError`、`DagCyclePolicy`、`DagMissingTargetPolicy`、`DagNodeSpec`、`DagSortKey`、`compile_dag` |
| **`REV-02` SDK** | `source/core/core/surface/sdk/__init__.py` | Modify | Re-export `CompiledDag`、`DagCycleError`、`DagNodeSpec`、`compile_dag`（主 SDK 門面由 53 擴為 57 符號，確認與 `sdk.advanced` 零交集） |
| **`REV-02` 收斂** | `source/core/core/metadata/contributes/aggregator.py`<br>`source/core/core/packaging/installer/solver.py`<br>`source/core/core/filesystem/space/registry.py` | Modify | 將內部手寫 Kahn / DFS 拓樸與環路偵測統一委派至 `core.foundation.dag.compile_dag` |
| **`REV-02` 活規格** | `sub_module_design/foundation/foundation.md`<br>`sub_module_design/surface/sdk.md` | Modify | 同步新增 `dag.py` 公開契約區塊與 `__all__` 清單，更新 `sdk.md` 57 符號計數 |
| **`REV-03` CLI** | `source/core/core/surface/cli/parser.py`<br>`source/core/core/surface/cli/help_renderer.py` | Modify | `CliCommandNode` 新增 `shared_modules` 與 `ambiguous_owners`；實作共用別名虛擬節點 Prefix-Trie 合併、惰性碰撞拋錯與聚合 `--help` 渲染 |
| **`REV-03` 活規格** | `sub_module_design/surface/cli.md` | Modify | 同步更新 `CliCommandNode` 欄位簽名與共用模組別名路由規範章節 |

### 5.2 必測驗收案例矩陣（Verification Gate）

1. **`REV-01`（`test_vfs_storage_space.py`）**：
   - **正向跨模組唯讀**：模組 `A` 寫入 `storage.local://@/published/std.md`，並貢獻 `standard://` $\to$ `storage.local://@/published`；模組 `B` 透過 `ScopedVfs("B")` 呼叫 `read_text("standard://std.md")`、`read_text("storage.local://a/published/std.md")`、`exists(...)`、`stat(...)`、`iter_entries(...)`、`glob(...)` 與 `try_get_physical_path(...)` 皆成功。
   - **負向跨模組寫入與機密隔離**：模組 `B` 呼叫 `write_text("storage.local://a/hack.md", ...)`、`delete("storage.local://a/published/std.md")` 或寫入 `standard://std.md` 必拋 `ErrorCode.ACCESS_DENIED`；模組 `B` 讀取或列舉 `config.local://a/...` 必拋 `ErrorCode.ACCESS_DENIED`。
2. **`REV-02`（`test_foundation_fs.py` & `test_metadata_packaging.py`）**：
   - **雙向夾層插入與波次確定性**：給定 `A`、`B(after=("A",), sealed=True)`、`C(after=("A",), before=("B",))`，以任意打亂的節點輸入順序呼叫 `compile_dag`，驗證 `order == ("A", "C", "B")`、`waves == (("A",), ("C",), ("B",))`、`reverse_order == ("B", "C", "A")`、`ancestors("B") == frozenset({"A", "C"})`、`descendants("A") == frozenset({"C", "B"})`。
   - **錯誤與環路邊界**：驗證 `A -> D -> B -> A` 拋出 `DagCycleError` 且 `err.cycle == ("A", "D", "B", "A")`；自依賴拋 `DagCycleError(("A", "A"))`；依賴 `sealed=True` 節點或 `sealed=True` 節點宣告 `before` 拋 `ValueError`；`missing_target="error"` vs `"ignore"` 行為精確符合規格。
3. **`REV-03`（`test_surface_cli_e2e.py`）**：
   - **三模組家族共用別名直通**：模擬 `agents-workflow`、`agents-workflow-coding`、`agents-workflow-session-audit` 同時宣告 `module_aliases=("aw",)`，驗證 `yscb aw plan list`、`yscb aw plan verify-gate`（跨模組共用第一層 `plan` 群組！）與 `yscb aw session-trace` 均零錯誤直通各自正式 `TaskId`。
   - **惰性碰撞攔截**：兩模組同時暴露 `doctor` 子命令（或碰撞子命令 `aliases`）時，驗證無碰撞指令照常執行，唯獨呼叫 `yscb aw doctor` 時拋出 `ErrorCode.CODEC_VALIDATION_FAILED` 且 `remediation` 完整包含兩個正式模組全名呼叫範例。
   - **防劫持不退化**：當正式模組 `beta` 存在時，他模組宣告 `module_aliases=("beta",)` 依舊由正式模組 `beta` 100% 獨佔，絕不觸發虛擬節點合併或歧義阻斷。
   - **`HelpRenderer` 雙模檢驗**：驗證 `yscb --help` 不出現重複 `aw` 頂層列、三個模組後方均保留 `(aw)` 標記，且 `yscb aw -h` 於 `HUMAN_TTY` 與 `AGENT` 緊湊模式下均正確渲染來源模組與 `[AMBIGUOUS]` 標記。
