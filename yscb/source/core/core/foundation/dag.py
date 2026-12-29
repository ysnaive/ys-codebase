"""確定性偏序有向無環圖（DAG）編譯原語模組。

職責邊界：
- 負責：雙向偏序約束（`after`/`before`）正規化與平行邊去重、`sealed` 終端依賴守門、Kahn 最小堆積決定性排序、分層平行波次（`waves`）計算、三色 DFS 確定性最小有向閉環還原，以及非自反傳遞閉包查詢。
- 不負責：不包含任何檔案系統 I/O、執行緒鎖、執行器派發或回呼調度；僅依賴 Python 3.11+ 標準庫與 `core.foundation.primitives`。
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
import heapq
import sys
from types import MappingProxyType
from typing import Generic, Literal, Optional, TYPE_CHECKING, TypeAlias, TypeVar

from core.foundation.primitives import require_pure_bool

if sys.version_info >= (3, 12):
    from typing import TypeAliasType

TDagKey = TypeVar("TDagKey", bound=Hashable)

# Python 3.12+ 使用 TypeAliasType 避免跨模組 get_type_hints 解析遞迴前向參照失敗
if TYPE_CHECKING:
    DagSortKey: TypeAlias = int | str | tuple["DagSortKey", ...]
    _TaggedSortAtom: TypeAlias = tuple[int, int] | tuple[int, str] | tuple[int, tuple["_TaggedSortAtom", ...]]
else:
    if sys.version_info >= (3, 12):
        DagSortKey = TypeAliasType("DagSortKey", int | str | tuple["DagSortKey", ...])
        _TaggedSortAtom = TypeAliasType(
            "_TaggedSortAtom",
            tuple[int, int] | tuple[int, str] | tuple[int, tuple["_TaggedSortAtom", ...]],
        )
    else:
        DagSortKey: TypeAlias = int | str | tuple["DagSortKey", ...]
        _TaggedSortAtom: TypeAlias = tuple[int, int] | tuple[int, str] | tuple[int, tuple["_TaggedSortAtom", ...]]

DagMissingTargetPolicy: TypeAlias = Literal["error", "ignore"]
DagCyclePolicy: TypeAlias = Literal["error", "append_remaining"]

_HeapTieKey: TypeAlias = tuple[_TaggedSortAtom, str, str, int]


def _require_hashable_key(value: object, label: str) -> None:
    """輸入值與標籤 -> 驗證可雜湊（無鎖無 I/O） -> 通過回傳 None，不可雜湊拋 ValueError。"""
    try:
        hash(value)
    except TypeError as exc:
        raise ValueError(f"{label} must be hashable, got {type(value).__name__!r}") from exc


def _normalize_sort_key_atom(raw: object, label: str) -> _TaggedSortAtom:
    """輸入排序鍵值與標籤 -> 校驗純 int/str 或遞迴 tuple 並加型別標籤保全序 -> 回傳標籤化排序原子；非法型別拋 ValueError。"""
    if type(raw) is int:
        return (0, raw)
    if type(raw) is str:
        return (1, raw)
    if type(raw) is tuple:
        return (2, tuple(_normalize_sort_key_atom(item, label) for item in raw))
    raise ValueError(
        f"{label} must return int, str, or nested tuple of int/str (bool forbidden), got {type(raw).__name__!r}"
    )


@dataclass(frozen=True, slots=True)
class DagNodeSpec(Generic[TDagKey]):
    """單一偏序有向圖節點宣告（不可變值物件）。"""

    id: TDagKey
    after: tuple[TDagKey, ...] = ()
    before: tuple[TDagKey, ...] = ()
    sealed: bool = False

    def __post_init__(self) -> None:
        """建構期校驗節點識別符可雜湊、雙向約束元組與 sealed 純布林。"""
        _require_hashable_key(self.id, "DagNodeSpec.id")
        if not isinstance(self.after, tuple):
            raise ValueError(f"DagNodeSpec.after must be a tuple, got {type(self.after).__name__!r}")
        for dep in self.after:
            _require_hashable_key(dep, "DagNodeSpec.after item")
        if not isinstance(self.before, tuple):
            raise ValueError(f"DagNodeSpec.before must be a tuple, got {type(self.before).__name__!r}")
        for upper in self.before:
            _require_hashable_key(upper, "DagNodeSpec.before item")
        require_pure_bool(self.sealed, "DagNodeSpec.sealed")


class DagCycleError(ValueError, Generic[TDagKey]):
    """偏序有向圖存在自依賴或跨節點有向閉環時拋出之結構化例外。"""

    cycle: tuple[TDagKey, ...]

    def __init__(self, cycle: Sequence[TDagKey], message: Optional[str] = None) -> None:
        """輸入最小有向閉環序列與選配訊息 -> 校驗長度 >= 2 且首尾相同後初始化例外。"""
        if isinstance(cycle, (str, bytes)) or not isinstance(cycle, Sequence):
            raise ValueError(f"DagCycleError.cycle must be a non-string Sequence, got {type(cycle).__name__!r}")
        cycle_tuple = tuple(cycle)
        if len(cycle_tuple) < 2 or cycle_tuple[0] != cycle_tuple[-1]:
            raise ValueError("DagCycleError.cycle must have length >= 2 with cycle[0] == cycle[-1].")
        if message is not None and type(message) is not str:
            raise ValueError(f"DagCycleError.message must be str or None, got {type(message).__name__!r}")
        self.cycle = cycle_tuple
        err_msg = (
            message
            if message is not None
            else f"Cyclic DAG dependency detected: {' -> '.join(str(item) for item in cycle_tuple)}"
        )
        super().__init__(err_msg)


@dataclass(frozen=True, slots=True)
class CompiledDag(Generic[TDagKey]):
    """完成拓樸求解與閉包索引之不可變有向圖產物。"""

    order: tuple[TDagKey, ...]
    waves: tuple[tuple[TDagKey, ...], ...]
    has_cycle: bool = False
    cycle: tuple[TDagKey, ...] = ()
    _rank_by_id: Mapping[TDagKey, int] = field(init=False, repr=False, compare=False)
    _direct_deps: Mapping[TDagKey, frozenset[TDagKey]] = field(init=False, repr=False, compare=False)
    _direct_dependents: Mapping[TDagKey, frozenset[TDagKey]] = field(init=False, repr=False, compare=False)
    _ancestors_by_id: Mapping[TDagKey, frozenset[TDagKey]] = field(init=False, repr=False, compare=False)
    _descendants_by_id: Mapping[TDagKey, frozenset[TDagKey]] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """初始化空白唯讀內部索引映射，待建構工廠注入最終閉包表。"""
        empty_ranks: Mapping[TDagKey, int] = MappingProxyType({})
        empty_adj: Mapping[TDagKey, frozenset[TDagKey]] = MappingProxyType({})
        object.__setattr__(self, "_rank_by_id", empty_ranks)
        object.__setattr__(self, "_direct_deps", empty_adj)
        object.__setattr__(self, "_direct_dependents", empty_adj)
        object.__setattr__(self, "_ancestors_by_id", empty_adj)
        object.__setattr__(self, "_descendants_by_id", empty_adj)

    @property
    def reverse_order(self) -> tuple[TDagKey, ...]:
        """回傳 `order` 之確定性逆序元組，供資源卸載或回滾使用。"""
        return tuple(reversed(self.order))

    def rank(self, node_id: TDagKey) -> int:
        """回傳 `node_id` 於 `order` 中之 0-based 拓樸序索引；未知節點拋 KeyError。"""
        return self._rank_by_id[node_id]

    def direct_dependencies(self, node_id: TDagKey) -> frozenset[TDagKey]:
        """回傳 `node_id` 之直接前置依賴集合；未知節點拋 KeyError。"""
        return self._direct_deps[node_id]

    def direct_dependents(self, node_id: TDagKey) -> frozenset[TDagKey]:
        """回傳直接依賴 `node_id` 之後繼節點集合；未知節點拋 KeyError。"""
        return self._direct_dependents[node_id]

    def ancestors(self, node_id: TDagKey) -> frozenset[TDagKey]:
        """回傳 `node_id` 之非自反傳遞前置依賴閉包；未知節點拋 KeyError。"""
        return self._ancestors_by_id[node_id]

    def descendants(self, node_id: TDagKey) -> frozenset[TDagKey]:
        """回傳 `node_id` 之非自反傳遞後繼閉包；未知節點拋 KeyError。"""
        return self._descendants_by_id[node_id]


@dataclass(frozen=True, slots=True)
class _IndexedDagNodes(Generic[TDagKey]):
    """封裝已校驗節點清冊、ID 索引表與決定性全序堆鍵。"""

    specs: tuple[DagNodeSpec[TDagKey], ...]
    index_by_id: Mapping[TDagKey, int]
    heap_keys: tuple[_HeapTieKey, ...]


@dataclass(frozen=True, slots=True)
class _NormalizedDagGraph:
    """封裝去重後之有向鄰接表（前置/後繼）、自環集合與入度表。"""

    direct_deps: tuple[frozenset[int], ...]
    direct_dependents: tuple[frozenset[int], ...]
    self_loops: frozenset[int]
    in_degrees: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class _KahnResult:
    """封裝 Kahn 求解產出之無環拓樸序列與分層波次索引。"""

    ordered_indices: tuple[int, ...]
    wave_indices: tuple[tuple[int, ...], ...]


def _mint_compiled_dag(
    *,
    order: tuple[TDagKey, ...],
    waves: tuple[tuple[TDagKey, ...], ...],
    has_cycle: bool,
    cycle: tuple[TDagKey, ...],
    rank_by_id: Mapping[TDagKey, int],
    direct_deps: Mapping[TDagKey, frozenset[TDagKey]],
    direct_dependents: Mapping[TDagKey, frozenset[TDagKey]],
    ancestors_by_id: Mapping[TDagKey, frozenset[TDagKey]],
    descendants_by_id: Mapping[TDagKey, frozenset[TDagKey]],
) -> CompiledDag[TDagKey]:
    """內部工廠 -> 構造 CompiledDag 並以 MappingProxyType 凍結寫入私有閉包索引表 -> 回傳不可變實例。"""
    compiled = CompiledDag(order=order, waves=waves, has_cycle=has_cycle, cycle=cycle)
    object.__setattr__(compiled, "_rank_by_id", MappingProxyType(dict(rank_by_id)))
    object.__setattr__(compiled, "_direct_deps", MappingProxyType(dict(direct_deps)))
    object.__setattr__(compiled, "_direct_dependents", MappingProxyType(dict(direct_dependents)))
    object.__setattr__(compiled, "_ancestors_by_id", MappingProxyType(dict(ancestors_by_id)))
    object.__setattr__(compiled, "_descendants_by_id", MappingProxyType(dict(descendants_by_id)))
    return compiled


def _index_dag_nodes(
    nodes: Iterable[DagNodeSpec[TDagKey]],
    key_fn: Optional[Callable[[TDagKey], DagSortKey]],
) -> _IndexedDagNodes[TDagKey]:
    """輸入節點迭代器與排序鍵函式 -> 驗證型別/唯一性並計算全序堆鍵 -> 回傳 _IndexedDagNodes；違規拋 ValueError。"""
    if isinstance(nodes, (str, bytes)) or not isinstance(nodes, Iterable):
        raise ValueError(f"compile_dag nodes must be an Iterable[DagNodeSpec], got {type(nodes).__name__!r}")
    specs_list: list[DagNodeSpec[TDagKey]] = []
    index_by_id: dict[TDagKey, int] = {}
    for item in nodes:
        if not isinstance(item, DagNodeSpec):
            raise ValueError(f"compile_dag requires DagNodeSpec items, got {type(item).__name__!r}")
        if item.id in index_by_id:
            raise ValueError(f"Duplicate DAG node id: {item.id!r}")
        index_by_id[item.id] = len(specs_list)
        specs_list.append(item)

    all_pure_str = all(type(sp.id) is str for sp in specs_list)
    all_pure_int = all(type(sp.id) is int for sp in specs_list)
    heap_keys: list[_HeapTieKey] = []
    for seen_idx, sp in enumerate(specs_list):
        if key_fn is not None:
            atom = _normalize_sort_key_atom(key_fn(sp.id), "compile_dag key_fn")
        elif all_pure_str:
            atom = (1, str(sp.id))
        elif all_pure_int and isinstance(sp.id, int):
            atom = (0, sp.id)
        else:
            atom = (1, str(sp.id))
        heap_keys.append((atom, str(sp.id), repr(sp.id), seen_idx))
    return _IndexedDagNodes(specs=tuple(specs_list), index_by_id=index_by_id, heap_keys=tuple(heap_keys))


def _normalize_dag_graph(
    indexed: _IndexedDagNodes[TDagKey],
    missing_target: DagMissingTargetPolicy,
) -> _NormalizedDagGraph:
    """輸入已索引節點與缺失策略 -> 歸約雙向 after/before、去重平行邊並檢驗 sealed 守門 -> 回傳 _NormalizedDagGraph。"""
    n_nodes = len(indexed.specs)
    deps_sets: list[set[int]] = [set() for _ in range(n_nodes)]
    dependents_sets: list[set[int]] = [set() for _ in range(n_nodes)]
    self_loops: set[int] = set()

    for idx, sp in enumerate(indexed.specs):
        for dep_id in sp.after:
            dep_idx = indexed.index_by_id.get(dep_id)
            if dep_idx is None:
                if missing_target == "error":
                    raise ValueError(
                        f"DAG node {sp.id!r} references missing 'after' target {dep_id!r}."
                    )
                continue
            if dep_idx == idx:
                self_loops.add(idx)
                continue
            if indexed.specs[dep_idx].sealed:
                raise ValueError(
                    f"DAG node {sp.id!r} cannot depend on sealed terminal node {dep_id!r}."
                )
            deps_sets[idx].add(dep_idx)
            dependents_sets[dep_idx].add(idx)

        for upper_id in sp.before:
            upper_idx = indexed.index_by_id.get(upper_id)
            if upper_idx is None:
                if missing_target == "error":
                    raise ValueError(
                        f"DAG node {sp.id!r} references missing 'before' target {upper_id!r}."
                    )
                continue
            if sp.sealed:
                raise ValueError(f"Sealed DAG node {sp.id!r} cannot declare 'before' targets.")
            if upper_idx == idx:
                self_loops.add(idx)
                continue
            deps_sets[upper_idx].add(idx)
            dependents_sets[idx].add(upper_idx)

    in_degrees = tuple(
        len(deps_sets[i]) + (1 if i in self_loops else 0)
        for i in range(n_nodes)
    )
    return _NormalizedDagGraph(
        direct_deps=tuple(frozenset(s) for s in deps_sets),
        direct_dependents=tuple(frozenset(s) for s in dependents_sets),
        self_loops=frozenset(self_loops),
        in_degrees=in_degrees,
    )


def _solve_kahn(
    indexed: _IndexedDagNodes[TDagKey],
    graph: _NormalizedDagGraph,
) -> _KahnResult:
    """輸入節點索引與正規化圖 -> 以最小堆積執行 Kahn 排序並計算平行波次深度 -> 回傳 _KahnResult。"""
    n_nodes = len(indexed.specs)
    in_deg = list(graph.in_degrees)
    ready_heap: list[tuple[_HeapTieKey, int]] = [
        (indexed.heap_keys[i], i) for i in range(n_nodes) if in_deg[i] == 0
    ]
    heapq.heapify(ready_heap)

    ordered: list[int] = []
    levels: dict[int, int] = {}
    while ready_heap:
        _, cur = heapq.heappop(ready_heap)
        ordered.append(cur)
        deps = graph.direct_deps[cur]
        levels[cur] = 0 if not deps else (1 + max(levels[p] for p in deps))
        for nxt in sorted(graph.direct_dependents[cur], key=lambda idx: indexed.heap_keys[idx]):
            in_deg[nxt] -= 1
            if in_deg[nxt] == 0:
                heapq.heappush(ready_heap, (indexed.heap_keys[nxt], nxt))

    wave_buckets: dict[int, list[int]] = {}
    for idx in ordered:
        wave_buckets.setdefault(levels[idx], []).append(idx)
    wave_indices = tuple(
        tuple(sorted(wave_buckets[lvl], key=lambda i: indexed.heap_keys[i]))
        for lvl in sorted(wave_buckets.keys())
    )
    return _KahnResult(ordered_indices=tuple(ordered), wave_indices=wave_indices)


def _find_deterministic_cycle(
    indexed: _IndexedDagNodes[TDagKey],
    graph: _NormalizedDagGraph,
    remaining_sorted: tuple[int, ...],
) -> tuple[TDagKey, ...]:
    """輸入剩餘未排序節點子圖 -> 沿正向執行邊執行三色 DFS -> 回傳確定性最小簡單有向閉環序列。"""
    rem_set = set(remaining_sorted)
    state: dict[int, int] = {idx: 0 for idx in remaining_sorted}
    adj_by_node: dict[int, tuple[int, ...]] = {}
    for idx in remaining_sorted:
        neighbors = set(graph.direct_dependents[idx]) & rem_set
        if idx in graph.self_loops:
            neighbors.add(idx)
        adj_by_node[idx] = tuple(sorted(neighbors, key=lambda n_idx: indexed.heap_keys[n_idx]))

    path_stack: list[int] = []
    stack_pos: dict[int, int] = {}

    def _dfs(cur: int) -> Optional[tuple[int, ...]]:
        state[cur] = 1
        stack_pos[cur] = len(path_stack)
        path_stack.append(cur)
        for nxt in adj_by_node[cur]:
            nxt_state = state[nxt]
            if nxt_state == 1:
                start_pos = stack_pos[nxt]
                return (*path_stack[start_pos:], nxt)
            if nxt_state == 0:
                found = _dfs(nxt)
                if found is not None:
                    return found
        path_stack.pop()
        del stack_pos[cur]
        state[cur] = 2
        return None

    for start in remaining_sorted:
        if state[start] == 0:
            found_cycle = _dfs(start)
            if found_cycle is not None:
                return tuple(indexed.specs[i].id for i in found_cycle)
    fallback_id = indexed.specs[remaining_sorted[0]].id
    return (fallback_id, fallback_id)


def _compute_bfs_closure(
    start_idx: int,
    adjacency: tuple[frozenset[int], ...],
    specs: tuple[DagNodeSpec[TDagKey], ...],
) -> frozenset[TDagKey]:
    """輸入起點與鄰接表 -> 以迭代 BFS 展開非自反傳遞閉包（對有環圖安全收斂） -> 回傳 frozenset。"""
    visited: set[int] = set()
    queue: deque[int] = deque(adjacency[start_idx])
    while queue:
        cur = queue.popleft()
        if cur == start_idx or cur in visited:
            continue
        visited.add(cur)
        for nxt in adjacency[cur]:
            if nxt != start_idx and nxt not in visited:
                queue.append(nxt)
    return frozenset(specs[i].id for i in visited)


def compile_dag(
    nodes: Iterable[DagNodeSpec[TDagKey]],
    *,
    key_fn: Optional[Callable[[TDagKey], DagSortKey]] = None,
    missing_target: DagMissingTargetPolicy = "error",
    on_cycle: DagCyclePolicy = "error",
) -> CompiledDag[TDagKey]:
    """編譯偏序節點集合為唯一確定之不可變 `CompiledDag`（零 I/O、零鎖、純記憶體）。"""
    if key_fn is not None and not callable(key_fn):
        raise ValueError(f"compile_dag key_fn must be callable or None, got {type(key_fn).__name__!r}")
    if missing_target not in ("error", "ignore"):
        raise ValueError(f"Invalid missing_target policy: {missing_target!r}")
    if on_cycle not in ("error", "append_remaining"):
        raise ValueError(f"Invalid on_cycle policy: {on_cycle!r}")

    indexed = _index_dag_nodes(nodes, key_fn)
    graph = _normalize_dag_graph(indexed, missing_target)
    kahn = _solve_kahn(indexed, graph)

    final_indices = list(kahn.ordered_indices)
    final_waves = list(kahn.wave_indices)
    has_cycle = False
    cycle_ids: tuple[TDagKey, ...] = ()

    if len(final_indices) < len(indexed.specs):
        visited_set = set(final_indices)
        remaining_sorted = tuple(
            sorted(
                (i for i in range(len(indexed.specs)) if i not in visited_set),
                key=lambda idx: indexed.heap_keys[idx],
            )
        )
        cycle_ids = _find_deterministic_cycle(indexed, graph, remaining_sorted)
        if on_cycle == "error":
            raise DagCycleError(cycle_ids)
        has_cycle = True
        final_indices.extend(remaining_sorted)
        final_waves.append(remaining_sorted)

    order_ids = tuple(indexed.specs[i].id for i in final_indices)
    waves_ids = tuple(tuple(indexed.specs[i].id for i in wave) for wave in final_waves)
    rank_by_id = {node_id: pos for pos, node_id in enumerate(order_ids)}
    direct_deps_map = {
        indexed.specs[i].id: frozenset(indexed.specs[p].id for p in graph.direct_deps[i])
        for i in range(len(indexed.specs))
    }
    direct_dependents_map = {
        indexed.specs[i].id: frozenset(indexed.specs[c].id for c in graph.direct_dependents[i])
        for i in range(len(indexed.specs))
    }
    ancestors_map = {
        indexed.specs[i].id: _compute_bfs_closure(i, graph.direct_deps, indexed.specs)
        for i in range(len(indexed.specs))
    }
    descendants_map = {
        indexed.specs[i].id: _compute_bfs_closure(i, graph.direct_dependents, indexed.specs)
        for i in range(len(indexed.specs))
    }
    return _mint_compiled_dag(
        order=order_ids,
        waves=waves_ids,
        has_cycle=has_cycle,
        cycle=cycle_ids,
        rank_by_id=rank_by_id,
        direct_deps=direct_deps_map,
        direct_dependents=direct_dependents_map,
        ancestors_by_id=ancestors_map,
        descendants_by_id=descendants_map,
    )


__all__ = (
    "CompiledDag",
    "DagCycleError",
    "DagCyclePolicy",
    "DagMissingTargetPolicy",
    "DagNodeSpec",
    "DagSortKey",
    "compile_dag",
)
