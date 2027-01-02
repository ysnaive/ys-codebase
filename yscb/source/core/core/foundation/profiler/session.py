"""無全域單例之階層式執行剖析樹、快照編解碼、瀑布式文字表與 `tracemalloc` 所有權守衛。

職責邊界：
- 負責：`Profiler`、`NullProfiler`、`ProfilerSession`、`ProfilerNodeSnapshot`、`MemoryTrackingGuard`、`decode_profiler_snapshot`、`render_profiler_tree` 及內部快照編碼原語。
- 不負責：常駐記憶體探測（歸屬 `rss.py`）、機密脫敏（歸屬 `redaction.py`）與 3+1 飛行日誌路由（歸屬 `flight_log.py`）。
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass, field
import inspect
import math
import os
import threading
import time
import tracemalloc
from typing import ClassVar, Final, Mapping, Optional, Protocol, Sequence, cast

from core.foundation.json_strict import MutableJsonObject
from core.foundation.primitives import (
    INT64_MAX,
    require_pure_bool,
    require_pure_int,
    require_pure_str,
    require_typed_tuple,
    safe_real_to_float,
)

_MAX_CALLERS_PER_NODE: Final[int] = 16
_MAX_SNAPSHOT_DECODE_CALLERS: Final[int] = 64


@dataclass(frozen=True, slots=True)
class ProfilerNodeSnapshot:
    """階層式效能剖析樹之不可變單節點快照值物件。Post-init Invariants：`name` 為非空純 `str`、`calls` 為非負 int64 純 `int`、`self_ms`/`total_ms` 為有限非負 `float`、`alloc_kb` 為有限 `float`，`callers` 與 `children` 為凍結 `tuple`。"""

    name: str
    self_ms: float
    total_ms: float
    calls: int
    alloc_kb: float = 0.0
    callers: tuple[str, ...] = ()
    children: tuple[ProfilerNodeSnapshot, ...] = ()

    def __post_init__(self) -> None:
        """輸入前提：由 `dataclass` 建構後自動觸發。核心轉換：校驗所有欄位型別、非負與有限浮點約束，並將 `callers` 與 `children` 正規化為不可變 `tuple` 寫回。回傳保證與拋錯條件：通過回傳 `None`；欄位違規時拋出 `ValueError`。"""
        require_pure_str(self.name, "ProfilerNodeSnapshot.name", non_empty=True)
        self_val = safe_real_to_float(self.self_ms, label="ProfilerNodeSnapshot.self_ms")
        total_val = safe_real_to_float(self.total_ms, label="ProfilerNodeSnapshot.total_ms")
        alloc_val = safe_real_to_float(self.alloc_kb, label="ProfilerNodeSnapshot.alloc_kb")
        if not math.isfinite(self_val) or self_val < 0.0:
            raise ValueError(f"ProfilerNodeSnapshot.self_ms must be finite and >= 0, got {self.self_ms!r}")
        if not math.isfinite(total_val) or total_val < 0.0:
            raise ValueError(f"ProfilerNodeSnapshot.total_ms must be finite and >= 0, got {self.total_ms!r}")
        if not math.isfinite(alloc_val):
            raise ValueError(f"ProfilerNodeSnapshot.alloc_kb must be finite, got {self.alloc_kb!r}")
        require_pure_int(self.calls, "ProfilerNodeSnapshot.calls", min_val=0, max_val=INT64_MAX)
        clean_callers = require_typed_tuple(self.callers, str, "ProfilerNodeSnapshot.callers")
        clean_children = require_typed_tuple(self.children, ProfilerNodeSnapshot, "ProfilerNodeSnapshot.children")
        object.__setattr__(self, "self_ms", self_val)
        object.__setattr__(self, "total_ms", total_val)
        object.__setattr__(self, "alloc_kb", alloc_val)
        object.__setattr__(self, "callers", clean_callers)
        object.__setattr__(self, "children", clean_children)


def _encode_profiler_snapshot(snap: ProfilerNodeSnapshot) -> MutableJsonObject:
    """輸入前提：`snap` 為合法 `ProfilerNodeSnapshot`。核心轉換：遞迴將節點與子樹轉換為標準 JSON 相容之 `MutableJsonObject`。回傳保證與拋錯條件：回傳新字典，不拋出例外。"""
    return {
        "name": snap.name,
        "self_ms": snap.self_ms,
        "total_ms": snap.total_ms,
        "calls": snap.calls,
        "alloc_kb": snap.alloc_kb,
        "callers": list(snap.callers),
        "children": [_encode_profiler_snapshot(ch) for ch in snap.children],
    }


def _check_existing_snapshot_bounds(
    node: ProfilerNodeSnapshot,
    *,
    depth: int,
    max_depth: int,
    max_nodes: int,
    counter: list[int],
) -> bool:
    """輸入前提：`node` 為既有快照，`depth`、`max_depth`、`max_nodes` 與單元素計數器 `counter` 為邊界參數。核心轉換：遞迴走訪並累計節點數，檢查是否超過深度或總節點上限。回傳保證與拋錯條件：合規回傳 `True`，超限短路回傳 `False`。"""
    if depth > max_depth:
        return False
    counter[0] += 1
    if counter[0] > max_nodes:
        return False
    for ch in node.children:
        if not _check_existing_snapshot_bounds(
            ch, depth=depth + 1, max_depth=max_depth, max_nodes=max_nodes, counter=counter
        ):
            return False
    return True


def _decode_snapshot_node(
    raw: object,
    *,
    depth: int,
    max_depth: int,
    max_nodes: int,
    counter: list[int],
) -> Optional[ProfilerNodeSnapshot]:
    """輸入前提：`raw` 為不可信物件，附帶深度、節點上限與計數器。核心轉換：驗證深度、節點數與 `callers <= 64` 上限，遞迴解碼子節點並建構 `ProfilerNodeSnapshot`。回傳保證與拋錯條件：成功回傳快照，任何格式或越界錯誤皆 fail-open 回傳 `None`。"""
    if depth > max_depth or not isinstance(raw, Mapping):
        return None
    counter[0] += 1
    if counter[0] > max_nodes:
        return None
    raw_callers = raw.get("callers", ())
    raw_children = raw.get("children", ())
    if not isinstance(raw_callers, (list, tuple)) or len(raw_callers) > _MAX_SNAPSHOT_DECODE_CALLERS:
        return None
    if not isinstance(raw_children, (list, tuple)):
        return None
    decoded_children: list[ProfilerNodeSnapshot] = []
    for ch_raw in raw_children:
        ch_snap = _decode_snapshot_node(
            ch_raw, depth=depth + 1, max_depth=max_depth, max_nodes=max_nodes, counter=counter
        )
        if ch_snap is None:
            return None
        decoded_children.append(ch_snap)
    try:
        return ProfilerNodeSnapshot(
            name=cast(str, raw.get("name")),
            self_ms=cast(float, raw.get("self_ms")),
            total_ms=cast(float, raw.get("total_ms")),
            calls=cast(int, raw.get("calls")),
            alloc_kb=cast(float, raw.get("alloc_kb", 0.0)),
            callers=cast(tuple[str, ...], raw_callers),
            children=tuple(decoded_children),
        )
    except (ValueError, TypeError):
        return None


def decode_profiler_snapshot(
    raw: object,
    *,
    max_depth: int = 32,
    max_nodes: int = 512,
) -> Optional[ProfilerNodeSnapshot]:
    """輸入前提：`raw` 為 `None`、`ProfilerNodeSnapshot` 或不可信 `Mapping`；`max_depth` 與 `max_nodes` 為合法範圍純 `int`。核心轉換：驗證上限參數後對既有快照查驗邊界或委派 `_decode_snapshot_node` 受限解碼。回傳保證與拋錯條件：回傳合法快照或 fail-open 回傳 `None`；上限參數本身非法時拋出 `ValueError`。"""
    require_pure_int(max_depth, "decode_profiler_snapshot.max_depth", min_val=1, max_val=256)
    require_pure_int(max_nodes, "decode_profiler_snapshot.max_nodes", min_val=1, max_val=100000)
    if raw is None:
        return None
    counter = [0]
    if isinstance(raw, ProfilerNodeSnapshot):
        return (
            raw
            if _check_existing_snapshot_bounds(
                raw, depth=1, max_depth=max_depth, max_nodes=max_nodes, counter=counter
            )
            else None
        )
    return _decode_snapshot_node(raw, depth=1, max_depth=max_depth, max_nodes=max_nodes, counter=counter)


@dataclass(frozen=True, slots=True)
class _TreeRow:
    """樹狀瀑布表渲染過程使用之私有單行預格式化字串值物件。Post-init Invariants：7 個欄位皆為已格式化 `str` 且實例凍結。"""

    label: str
    pct_str: str
    total_str: str
    self_str: str
    calls_str: str
    alloc_str: str
    callers_str: str


def _collect_tree_rows(
    node: ProfilerNodeSnapshot,
    *,
    prefix: str,
    connector: str,
    parent_total_ms: Optional[float],
    include_mem: bool,
    include_callers: bool,
    rows: list[_TreeRow],
) -> None:
    """輸入前提：`node` 為合法快照，搭配縮排前綴、父耗時與顯示旗標收集至 `rows`。核心轉換：計算佔父耗時百分比（防除以零），建立 `_TreeRow` 並遞迴展開子節點連接線。回傳保證與拋錯條件：原地擴充 `rows` 並回傳 `None`，不拋出例外。"""
    if parent_total_ms is None:
        pct = 100.0 if node.total_ms > 0.0 else 0.0
    elif parent_total_ms > 0.0:
        pct = (node.total_ms / parent_total_ms) * 100.0
    else:
        pct = 0.0
    rows.append(
        _TreeRow(
            label=f"{prefix}{connector}{node.name}",
            pct_str=f"{pct:5.1f}%",
            total_str=f"{node.total_ms:8.2f}",
            self_str=f"{node.self_ms:8.2f}",
            calls_str=f"{node.calls:5d}",
            alloc_str=f"{node.alloc_kb:+9.1f}" if include_mem else "",
            callers_str=", ".join(node.callers) if include_callers else "",
        )
    )
    child_count = len(node.children)
    for idx, ch in enumerate(node.children):
        is_last = idx == child_count - 1
        next_prefix = prefix + ("" if not connector else ("   " if connector == "\\- " else "|  "))
        next_conn = "\\- " if is_last else "|- "
        _collect_tree_rows(
            ch,
            prefix=next_prefix,
            connector=next_conn,
            parent_total_ms=node.total_ms,
            include_mem=include_mem,
            include_callers=include_callers,
            rows=rows,
        )


def render_profiler_tree(
    root: ProfilerNodeSnapshot,
    *,
    include_mem: bool = False,
    include_callers: bool = True,
) -> str:
    """輸入前提：`root` 為 `ProfilerNodeSnapshot`，`include_mem` 與 `include_callers` 為純 `bool`。核心轉換：展開樹狀列、計算對齊欄寬並組裝多行 ASCII 瀑布表。回傳保證與拋錯條件：回傳格式化表格 `str`；參數型別錯誤時拋出 `ValueError`。"""
    if not isinstance(root, ProfilerNodeSnapshot):
        raise ValueError(f"render_profiler_tree requires ProfilerNodeSnapshot, got {root!r}")
    require_pure_bool(include_mem, "render_profiler_tree.include_mem")
    require_pure_bool(include_callers, "render_profiler_tree.include_callers")
    rows: list[_TreeRow] = []
    _collect_tree_rows(
        root,
        prefix="",
        connector="",
        parent_total_ms=None,
        include_mem=include_mem,
        include_callers=include_callers,
        rows=rows,
    )
    scope_width = max(len("Scope"), *(len(row.label) for row in rows))
    header_parts = [
        f"{'Scope':<{scope_width}}",
        f"{'%Parent':>7}",
        f"{'Total ms':>8}",
        f"{'Self ms':>8}",
        f"{'Calls':>5}",
    ]
    if include_mem:
        header_parts.append(f"{'Alloc KB':>9}")
    if include_callers:
        header_parts.append("Callers")
    header = "  ".join(header_parts)
    lines = [header, "-" * max(len(header), scope_width + 38)]
    for row in rows:
        cols = [
            f"{row.label:<{scope_width}}",
            f"{row.pct_str:>7}",
            row.total_str,
            row.self_str,
            row.calls_str,
        ]
        if include_mem:
            cols.append(row.alloc_str)
        if include_callers and row.callers_str:
            cols.append(row.callers_str)
        lines.append("  ".join(cols).rstrip())
    return "\n".join(lines)


class Profiler(Protocol):
    """階層式執行計時、跨階段子樹合併與記憶體歸因之 `Protocol` 介面協定。Post-init Invariants：所有實作體皆支援多執行緒安全進出 `with` 區塊。"""

    def scope(
        self,
        path: Optional[str] = None,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """輸入前提：`path`、`name`、`caller` 為選填純 `str`。核心轉換：協定簽章宣告，建立絕對或當前路徑下之計時上下文管理器。回傳保證與拋錯條件：回傳 `AbstractContextManager[None]`；非純 `str` 時實作體拋出 `ValueError`。"""
        ...

    def scope_relative(
        self,
        path: str,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """輸入前提：`path` 為必填非空相對路徑純 `str`，`name`、`caller` 為選填純 `str`。核心轉換：協定簽章宣告，強制掛載於當前執行緒活躍節點下。回傳保證與拋錯條件：回傳 `AbstractContextManager[None]`；路徑為空或型別錯誤時拋出 `ValueError`。"""
        ...

    def merge_subtree(
        self,
        subtree: ProfilerNodeSnapshot,
        *,
        mount_path: Optional[str] = None,
    ) -> None:
        """輸入前提：`subtree` 為 `ProfilerNodeSnapshot`，`mount_path` 為選填純 `str`。核心轉換：協定簽章宣告，合併外部子樹並扣除父層重複計時。回傳保證與拋錯條件：回傳 `None`；參數型別錯誤時拋出 `ValueError`。"""
        ...

    def snapshot(self) -> ProfilerNodeSnapshot:
        """輸入前提：無參數。核心轉換：協定簽章宣告，擷取當前累積剖析樹之不可變快照。回傳保證與拋錯條件：回傳 `ProfilerNodeSnapshot`，不拋出例外。"""
        ...

    def current_span_path(self) -> str:
        """輸入前提：無參數。核心轉換：協定簽章宣告，查詢當前執行緒活躍剖析路徑。回傳保證與拋錯條件：回傳 `'/'` 串接路徑或 `''`，不拋出例外。"""
        ...


class _NullScopeGuard(AbstractContextManager[None]):
    """供 `NullProfiler` 使用之零開銷無狀態空操作上下文管理器。Post-init Invariants：`__slots__ = ()` 不持有任何鎖或參照，進出區塊零副作用。"""

    __slots__ = ()
    _INSTANCE: ClassVar[Optional["_NullScopeGuard"]] = None

    def __new__(cls) -> "_NullScopeGuard":
        inst = cls._INSTANCE
        if inst is None:
            inst = super().__new__(cls)
            cls._INSTANCE = inst
        return inst

    def __enter__(self) -> None:
        """輸入前提：`with` 進入時自動呼叫。核心轉換：空操作。回傳保證與拋錯條件：固定回傳 `None`，不拋出例外。"""
        return None

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        """輸入前提：`with` 離開時自動傳入例外三元組。核心轉換：空操作。回傳保證與拋錯條件：回傳 `None`（不吞除業務例外），不拋出例外。"""
        _ = (exc_type, exc_val, exc_tb)


class NullProfiler:
    """當效能剖析未啟用時注入之零開銷空操作 `Profiler` 實作體（Null Object Pattern）。Post-init Invariants：不配置任何節點樹、鎖或執行緒局部狀態，所有計時範疇進出皆為常數時間空操作。"""

    __slots__ = ()
    _INSTANCE: ClassVar[Optional["NullProfiler"]] = None

    def __new__(cls) -> "NullProfiler":
        if cls is NullProfiler:
            inst = cls._INSTANCE
            if inst is None:
                inst = super().__new__(cls)
                cls._INSTANCE = inst
            return inst
        return super().__new__(cls)

    def scope(
        self,
        path: Optional[str] = None,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """輸入前提：接受與 `Profiler.scope` 相同之選填路徑與呼叫端參數。核心轉換：忽略參數並直接回傳無狀態 `_NullScopeGuard()`。回傳保證與拋錯條件：回傳空操作上下文管理器，不拋出例外。"""
        _ = (path, name, caller)
        return _NullScopeGuard()

    def scope_relative(
        self,
        path: str,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """輸入前提：接受與 `Profiler.scope_relative` 相同之參數。核心轉換：忽略參數並回傳 `_NullScopeGuard()`。回傳保證與拋錯條件：回傳空操作上下文管理器，不拋出例外。"""
        _ = (path, name, caller)
        return _NullScopeGuard()

    def merge_subtree(
        self,
        subtree: ProfilerNodeSnapshot,
        *,
        mount_path: Optional[str] = None,
    ) -> None:
        """輸入前提：接受外部子樹快照與選填掛載路徑。核心轉換：空操作直接丟棄，不累積任何計時。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        _ = (subtree, mount_path)

    def snapshot(self) -> ProfilerNodeSnapshot:
        """輸入前提：無參數。核心轉換：建構並回傳零耗時、零呼叫次數之空白 `'Root'` `ProfilerNodeSnapshot`。回傳保證與拋錯條件：回傳合法空白根快照，不拋出例外。"""
        return ProfilerNodeSnapshot(name="Root", self_ms=0.0, total_ms=0.0, calls=0)

    def current_span_path(self) -> str:
        """輸入前提：無參數。核心轉換：固定回傳空路徑字串 `''`。回傳保證與拋錯條件：回傳 `''`，不拋出例外。"""
        return ""


def _capture_caller_site(skip_frames: int = 3) -> Optional[str]:
    """輸入前提：`skip_frames` 為向上跳過之呼叫堆疊層數（預設 `3` 以跳過剖析器內部包裝層）。核心轉換：透過 `inspect.currentframe()` 擷取呼叫端 `'檔名:行號'`，並於 `finally` 顯式 `del frame` 破除堆疊訊框循環參照。回傳保證與拋錯條件：回傳簡短來源座標 `str` 或 `None`，不拋出例外。"""
    frame = inspect.currentframe()
    try:
        for _ in range(skip_frames):
            if frame is None:
                return None
            frame = frame.f_back
        if frame is None:
            return None
        filename = frame.f_code.co_filename
        lineno = frame.f_lineno
        base = os.path.basename(filename) if filename else "<unknown>"
        return f"{base}:{lineno}"
    finally:
        del frame


@dataclass(slots=True)
class _ProfilerNode:
    """剖析會話內部可變累積樹節點（記錄自身奈秒耗時、呼叫數、自身淨配置位元組、呼叫端列表與子節點字典）。Post-init Invariants：所有對實例欄位與 `children` 之讀寫皆受所屬 `_ProfilerState._lock` (`RLock`) 保護。"""

    name: str
    full_path: str
    self_ns: int = 0
    calls: int = 0
    self_alloc_bytes: int = 0
    callers: list[str] = field(default_factory=list)
    children: dict[str, _ProfilerNode] = field(default_factory=dict)


@dataclass(slots=True)
class _ActiveScopeFrame:
    """單一執行緒活躍 `with profiler.scope(...)` 區塊之執行期堆疊訊框，追蹤進入時刻、起始記憶體與子層已消耗之耗時／配置量以精確扣除計算 `self_ns`。Post-init Invariants：僅由所屬執行緒之 `_ThreadScopeLocal.stack` 讀寫，無跨執行緒競爭。"""

    node: _ProfilerNode
    start_ns: int
    nested_child_ns: int = 0
    start_alloc_bytes: Optional[int] = None
    nested_child_alloc_bytes: int = 0


class _ThreadScopeLocal(threading.local):
    """繼承自 `threading.local` 之執行緒局部活躍剖析堆疊容器。Post-init Invariants：每個執行緒獨立擁有 `self.stack: list[_ActiveScopeFrame]`，確保多執行緒並行計時互不串線。"""

    def __init__(self) -> None:
        """輸入前提：由 `threading.local` 於各執行緒首次存取時自動觸發。核心轉換：初始化空活躍訊框堆疊 `self.stack = []`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        super().__init__()
        self.stack: list[_ActiveScopeFrame] = []


@dataclass(frozen=True, slots=True)
class _SnapshotAccum:
    """將內部可變 `_ProfilerNode` 遞迴轉為不可變 `ProfilerNodeSnapshot` 時向上回傳累計總奈秒與總配置位元組之暫態輔助值物件。Post-init Invariants：實例凍結不可變。"""

    snap: ProfilerNodeSnapshot
    total_ns: int
    total_alloc_bytes: int


def _parse_scope_segments(path: Optional[str], name: Optional[str], *, require_path: bool) -> list[str]:
    """輸入前提：`path` 與 `name` 為選填純 `str`，`require_path` 控制是否強制 `path` 非空。核心轉換／檢查：校驗純 `str` 後按 `'/'` 切分去除首尾空白並過濾空段，最後追加非空 `name` 區段。回傳保證與拋錯條件：回傳乾淨區段 `list[str]`；型別不符或必填卻為空時拋出 `ValueError`。"""
    segs: list[str] = []
    if path is not None:
        require_pure_str(path, "profiler scope path", non_empty=require_path)
        for raw_seg in path.split("/"):
            cleaned = raw_seg.strip()
            if cleaned:
                segs.append(cleaned)
    if name is not None:
        clean_name = require_pure_str(name, "profiler scope name").strip()
        if clean_name:
            segs.append(clean_name)
    return segs


def _get_or_create_node(anchor: _ProfilerNode, segments: Sequence[str]) -> _ProfilerNode:
    """輸入前提：呼叫端已持有 `_ProfilerState._lock`，`anchor` 為起始節點，`segments` 為非空區段序列。核心轉換：沿 `segments` 逐層查找或原地建立子 `_ProfilerNode` 並維護 `'/'` 串接之 `full_path`。回傳保證與拋錯條件：回傳末端目標 `_ProfilerNode`，不拋出例外。"""
    cur = anchor
    for seg in segments:
        nxt = cur.children.get(seg)
        if nxt is None:
            child_path = f"{cur.full_path}/{seg}" if cur.full_path else seg
            nxt = _ProfilerNode(name=seg, full_path=child_path)
            cur.children[seg] = nxt
        cur = nxt
    return cur


def _record_node_caller(node: _ProfilerNode, caller_tag: str) -> None:
    """輸入前提：呼叫端已持有 `_ProfilerState._lock`。核心轉換：在呼叫端標籤非空、尚未記錄且未達單節點上限 `_MAX_CALLERS_PER_NODE`（16）時追加至 `node.callers`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
    if not caller_tag:
        return
    if caller_tag not in node.callers and len(node.callers) < _MAX_CALLERS_PER_NODE:
        node.callers.append(caller_tag)


def _merge_node_recursive(target: _ProfilerNode, src: ProfilerNodeSnapshot) -> None:
    """輸入前提：呼叫端已持有 `_ProfilerState._lock`，`target` 為目標內部節點，`src` 為待合併之不可變快照。核心轉換：累加 `self_ns`、`calls`、扣除子節點後之自身淨記憶體增量與呼叫端標籤，並遞迴合併所有子節點。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
    target.self_ns += int(round(src.self_ms * 1_000_000.0))
    target.calls += src.calls
    child_alloc_kb = sum(ch.alloc_kb for ch in src.children)
    target.self_alloc_bytes += int(round((src.alloc_kb - child_alloc_kb) * 1024.0))
    for caller_tag in src.callers:
        _record_node_caller(target, caller_tag)
    for child_snap in src.children:
        child_node = _get_or_create_node(target, (child_snap.name,))
        _merge_node_recursive(child_node, child_snap)


def _build_snapshot_accum(node: _ProfilerNode) -> _SnapshotAccum:
    """輸入前提：呼叫端已持有 `_ProfilerState._lock`。核心轉換：後序遞迴將子樹轉為快照並依總耗時降冪排序，加總計算當前節點 `total_ms` 與 `alloc_kb` 後封裝為不可變 `ProfilerNodeSnapshot`。回傳保證與拋錯條件：回傳 `_SnapshotAccum`，不拋出例外。"""
    child_accums = [_build_snapshot_accum(ch) for ch in node.children.values()]
    child_accums.sort(key=lambda acc: (-acc.total_ns, acc.snap.name))
    total_ns = node.self_ns + sum(acc.total_ns for acc in child_accums)
    total_alloc = node.self_alloc_bytes + sum(acc.total_alloc_bytes for acc in child_accums)
    snap = ProfilerNodeSnapshot(
        name=node.name,
        self_ms=round(node.self_ns / 1_000_000.0, 4),
        total_ms=round(total_ns / 1_000_000.0, 4),
        calls=node.calls,
        alloc_kb=round(total_alloc / 1024.0, 4),
        callers=tuple(node.callers),
        children=tuple(acc.snap for acc in child_accums),
    )
    return _SnapshotAccum(snap=snap, total_ns=total_ns, total_alloc_bytes=total_alloc)


class _ScopeGuard(AbstractContextManager[None]):
    """綁定單次 `scope`／`scope_relative` 呼叫之具狀態計時上下文管理器，確保單次進入與冪等退出計帳。Post-init Invariants：`__exit__` 保證即使區塊內拋出業務例外仍完成計時結算且不吞沒例外。"""

    __slots__ = ("_state", "_segs", "_anchor_to_current", "_caller", "_frame", "_exited")

    def __init__(
        self,
        state: _ProfilerState,
        segs: list[str],
        *,
        anchor_to_current: bool,
        caller: Optional[str],
    ) -> None:
        """輸入前提：由 `_ProfilerState.enter_scope` 內部建構傳入已驗證之區段與錨定策略。核心轉換：保存目標狀態與區段參數，初始化 `_frame = None` 與 `_exited = False`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        self._state = state
        self._segs = segs
        self._anchor_to_current = anchor_to_current
        self._caller = caller
        self._frame: Optional[_ActiveScopeFrame] = None
        self._exited = False

    def __enter__(self) -> None:
        """輸入前提：由 `with` 進入區塊時呼叫。核心轉換：若尚未進入且未退出，委派 `_state.begin_scope` 壓入活躍計時訊框。回傳保證與拋錯條件：固定回傳 `None`，不拋出例外。"""
        if self._frame is None and not self._exited:
            self._frame = self._state.begin_scope(
                self._segs,
                anchor_to_current=self._anchor_to_current,
                caller=self._caller,
            )
        return None

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        """輸入前提：由 `with` 離開區塊時自動傳入例外三元組。核心轉換：標記 `_exited = True` 並呼叫 `_state.exit_scope` 彈出訊框結算耗時與記憶體增量。回傳保證與拋錯條件：回傳 `None`（原樣傳播區塊內例外），不拋出例外。"""
        _ = (exc_type, exc_val, exc_tb)
        if not self._exited:
            self._exited = True
            if self._frame is not None:
                self._state.exit_scope(self._frame)


class _ProfilerState:
    """`ProfilerSession` 內部狀態核心，負責協調執行緒局部活躍訊框堆疊與受 `RLock` 保護之共享剖析樹。Post-init Invariants：鎖內絕不執行 `inspect.currentframe()` 反射採樣，且剖析器自身探測開銷會自外層父訊框之 `self_ns` 中扣除。"""

    def __init__(self, root_name: str, *, track_memory: bool, capture_callers: bool) -> None:
        """輸入前提：`root_name` 為已去空白非空純 `str`，`track_memory` 與 `capture_callers` 為純 `bool`。核心轉換：建立根 `_ProfilerNode`、`RLock` 與執行緒局部堆疊 `_ThreadScopeLocal`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        self._root = _ProfilerNode(name=root_name, full_path="")
        self._lock = threading.RLock()
        self._local = _ThreadScopeLocal()
        self.track_memory = track_memory
        self._capture_callers = capture_callers

    def enter_scope(
        self,
        path: Optional[str],
        name: Optional[str],
        *,
        relative: bool,
        caller: Optional[str],
    ) -> _ScopeGuard:
        """輸入前提：`path`、`name`、`caller` 為選填純 `str`，`relative` 指定是否為強制相對路徑模式。核心轉換／檢查：驗證參數純型別並切分區段（`relative=True` 時強制區段非空，一般模式空區段回退 `'<scope>'`），建構回傳 `_ScopeGuard`。回傳保證與拋錯條件：回傳 `_ScopeGuard`；參數非法或相對路徑為空時拋出 `ValueError`。"""
        if caller is not None:
            require_pure_str(caller, "profiler scope caller")
        segs = _parse_scope_segments(path, name, require_path=relative)
        if not segs:
            if relative:
                raise ValueError("ProfilerSession.scope_relative requires a non-empty path or name.")
            segs = ["<scope>"]
        return _ScopeGuard(
            self,
            segs,
            anchor_to_current=bool(relative or path is None),
            caller=caller,
        )

    def begin_scope(
        self,
        segs: Sequence[str],
        *,
        anchor_to_current: bool,
        caller: Optional[str],
    ) -> _ActiveScopeFrame:
        """輸入前提：由 `_ScopeGuard.__enter__` 傳入非空 `segs`。核心轉換／鎖狀態：於 `_lock` 內取得或建立節點，鎖外執行首次自動呼叫端堆疊採樣與 `tracemalloc` 起始讀數，將剖析探針自身耗時記入父訊框 `nested_child_ns` 免污染父層 `self_ns`，最後推入新 `_ActiveScopeFrame`。回傳保證與拋錯條件：回傳活躍訊框，不拋出例外。"""
        probe_enter_ns = time.perf_counter_ns()
        stack = self._local.stack
        anchor = (stack[-1].node if stack else self._root) if anchor_to_current else self._root
        need_auto_caller = False
        with self._lock:
            node = _get_or_create_node(anchor, segs)
            if caller is not None:
                _record_node_caller(node, caller)
            elif self._capture_callers and len(node.callers) == 0:
                need_auto_caller = True
        # Why: inspect.currentframe 堆疊採樣開銷較高且涉及訊框物件，移至 RLock 鎖外執行以降低多執行緒鎖競爭
        if need_auto_caller:
            captured = _capture_caller_site(skip_frames=3)
            if captured is not None:
                with self._lock:
                    _record_node_caller(node, captured)
        start_alloc: Optional[int] = None
        if self.track_memory and tracemalloc.is_tracing():
            start_alloc = tracemalloc.get_traced_memory()[0]
        body_start_ns = time.perf_counter_ns()
        if stack:
            stack[-1].nested_child_ns += max(0, body_start_ns - probe_enter_ns)
        frame = _ActiveScopeFrame(node=node, start_ns=body_start_ns, start_alloc_bytes=start_alloc)
        stack.append(frame)
        return frame

    def exit_scope(self, frame: _ActiveScopeFrame) -> None:
        """輸入前提：`frame` 為先前由 `begin_scope` 推入之活躍訊框。核心轉換／鎖狀態：先擷取結束時刻與記憶體讀數並更新執行緒局部堆疊及父訊框子耗時累計，再短暫取得 `_lock` 將淨自身耗時 `self_delta_ns` 與淨記憶體增量累加回共享節點。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        end_ns = time.perf_counter_ns()
        end_alloc: Optional[int] = None
        if self.track_memory and frame.start_alloc_bytes is not None and tracemalloc.is_tracing():
            end_alloc = tracemalloc.get_traced_memory()[0]
        stack = self._local.stack
        if stack and stack[-1] is frame:
            stack.pop()
        elif frame in stack:
            stack.remove(frame)
        elapsed_ns = max(0, end_ns - frame.start_ns)
        self_delta_ns = max(0, elapsed_ns - frame.nested_child_ns)
        alloc_delta = (
            (end_alloc - frame.start_alloc_bytes)
            if (end_alloc is not None and frame.start_alloc_bytes is not None)
            else 0
        )
        self_alloc_delta = alloc_delta - frame.nested_child_alloc_bytes
        if stack:
            parent_frame = stack[-1]
            parent_frame.nested_child_ns += elapsed_ns
            parent_frame.nested_child_alloc_bytes += alloc_delta
        with self._lock:
            frame.node.calls += 1
            frame.node.self_ns += self_delta_ns
            frame.node.self_alloc_bytes += self_alloc_delta

    def merge_subtree(self, subtree: ProfilerNodeSnapshot, *, mount_path: Optional[str]) -> None:
        """輸入前提：`subtree` 必須為 `ProfilerNodeSnapshot`，`mount_path` 為選填純 `str`。核心轉換／鎖狀態：定位掛載節點（指定路徑、當前活躍節點或根節點）；若掛載點正處於活躍計時堆疊中則累加其 `nested_child_ns`，否則直接自掛載點已結算之 `self_ns` 扣除子樹總耗時以消除跨進程雙重計帳，最後遞迴合併子樹。回傳保證與拋錯條件：回傳 `None`；參數型別不符拋出 `ValueError`。"""
        if not isinstance(subtree, ProfilerNodeSnapshot):
            raise ValueError(f"merge_subtree requires ProfilerNodeSnapshot, got {subtree!r}")
        if mount_path is not None:
            require_pure_str(mount_path, "merge_subtree.mount_path")
        stack = self._local.stack
        child_total_ns = int(round(subtree.total_ms * 1_000_000.0))
        with self._lock:
            if mount_path is not None and mount_path.strip():
                segs = _parse_scope_segments(mount_path, None, require_path=False)
                mount_node = _get_or_create_node(self._root, segs)
            elif stack:
                mount_node = stack[-1].node
            else:
                mount_node = self._root
            merge_into_root_directly = (
                mount_node is self._root
                and mount_path is None
                and not stack
                and subtree.name == self._root.name
            )
            if merge_into_root_directly:
                _merge_node_recursive(self._root, subtree)
                return
            active_match: Optional[_ActiveScopeFrame] = None
            for idx in range(len(stack) - 1, -1, -1):
                if stack[idx].node is mount_node:
                    active_match = stack[idx]
                    break
            if active_match is not None:
                active_match.nested_child_ns += child_total_ns
            else:
                mount_node.self_ns = max(0, mount_node.self_ns - child_total_ns)
            target_child = _get_or_create_node(mount_node, (subtree.name,))
            _merge_node_recursive(target_child, subtree)

    def snapshot(self) -> ProfilerNodeSnapshot:
        """輸入前提：無參數。核心轉換／鎖狀態：於 `self._lock` 下呼叫 `_build_snapshot_accum` 產出整棵剖析樹之不可變快照複本。回傳保證與拋錯條件：回傳 `ProfilerNodeSnapshot`，不拋出例外。"""
        with self._lock:
            return _build_snapshot_accum(self._root).snap

    def current_span_path(self) -> str:
        """輸入前提：無參數。核心轉換：無鎖讀取當前執行緒局部堆疊頂端節點之 `full_path`。回傳保證與拋錯條件：回傳路徑 `str`（無活躍區段時為 `''`），不拋出例外。"""
        stack = self._local.stack
        return stack[-1].node.full_path if stack else ""


class ProfilerSession:
    """執行緒安全、無全域單例污染之階層式效能剖析會話實作體。Post-init Invariants：完整實作 `Profiler` 協定，支援多執行緒獨立計時堆疊、跨進程子樹扣除合併與可選 `tracemalloc` 記憶體歸因。"""

    def __init__(
        self,
        root_name: str = "Root",
        *,
        track_memory: bool = False,
        capture_callers: bool = True,
    ) -> None:
        """輸入前提：`root_name` 為非空純 `str`（預設 `'Root'`），`track_memory` 與 `capture_callers` 為純 `bool`。核心轉換／檢查：校驗參數型別後初始化內部 `_ProfilerState`。回傳保證與拋錯條件：回傳 `None`；參數型別或空根名違規時拋出 `ValueError`。"""
        clean_root = require_pure_str(root_name, "ProfilerSession.root_name", non_empty=True).strip()
        require_pure_bool(track_memory, "ProfilerSession.track_memory")
        require_pure_bool(capture_callers, "ProfilerSession.capture_callers")
        self._state = _ProfilerState(
            clean_root,
            track_memory=track_memory,
            capture_callers=capture_callers,
        )

    @property
    def track_memory(self) -> bool:
        """輸入前提：唯讀屬性。核心轉換：回傳本剖析會話是否啟用記憶體配置增量追蹤。回傳保證與拋錯條件：回傳純 `bool`，永不拋錯。"""
        return self._state.track_memory

    def scope(
        self,
        path: Optional[str] = None,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """輸入前提：`path`、`name`、`caller` 為選填純 `str`（`path=None` 時掛載於當前活躍節點下，給定 `path` 時自根節點展開）。核心轉換：委派 `_state.enter_scope(..., relative=False)`。回傳保證與拋錯條件：回傳計時上下文管理器；非純 `str` 拋出 `ValueError`。"""
        return self._state.enter_scope(path, name, relative=False, caller=caller)

    def scope_relative(
        self,
        path: str,
        name: Optional[str] = None,
        *,
        caller: Optional[str] = None,
    ) -> AbstractContextManager[None]:
        """輸入前提：`path` 為必填非空純 `str` 相對子路徑，`name`、`caller` 為選填純 `str`。核心轉換：委派 `_state.enter_scope(..., relative=True)` 強制掛載於當前執行緒活躍區段之下。回傳保證與拋錯條件：回傳計時上下文管理器；路徑為空或非純 `str` 拋出 `ValueError`。"""
        return self._state.enter_scope(path, name, relative=True, caller=caller)

    def merge_subtree(
        self,
        subtree: ProfilerNodeSnapshot,
        *,
        mount_path: Optional[str] = None,
    ) -> None:
        """輸入前提：`subtree` 為 `ProfilerNodeSnapshot`，`mount_path` 為選填掛載路徑純 `str`。核心轉換：委派 `_state.merge_subtree` 合併子樹並扣除父節點重複計時。回傳保證與拋錯條件：回傳 `None`；型別錯誤拋出 `ValueError`。"""
        self._state.merge_subtree(subtree, mount_path=mount_path)

    def snapshot(self) -> ProfilerNodeSnapshot:
        """輸入前提：無參數。核心轉換：委派 `_state.snapshot()` 擷取不可變剖析樹快照。回傳保證與拋錯條件：回傳 `ProfilerNodeSnapshot`，不拋出例外。"""
        return self._state.snapshot()

    def current_span_path(self) -> str:
        """輸入前提：無參數。核心轉換：查詢當前執行緒正在執行之最內層剖析路徑。回傳保證與拋錯條件：回傳 `'/'` 分隔路徑或 `''`，不拋出例外。"""
        return self._state.current_span_path()


class MemoryTrackingGuard:
    """實例級冪等之 `tracemalloc` 上下文管理器。Post-init Invariants：僅當 `enabled=True` 且進入時尚未啟動 `tracemalloc` 才由本實例啟動，離開時僅關閉本實例啟動之追蹤，絕不誤關外部既有追蹤。"""

    def __init__(self, enabled: bool) -> None:
        """輸入前提：`enabled` 必須為純 `bool`。核心轉換：校驗布林型別並初始化自有啟動旗標 `_started_by_self = False`。回傳保證與拋錯條件：回傳 `None`；非純 `bool` 拋出 `ValueError`。"""
        require_pure_bool(enabled, "MemoryTrackingGuard.enabled")
        self._enabled = enabled
        self._started_by_self = False

    def __enter__(self) -> MemoryTrackingGuard:
        """輸入前提：由 `with` 進入區塊時呼叫。核心轉換：若啟用且尚未由本實例啟動、且外部尚未啟動 `tracemalloc` 時啟動追蹤並標記 `_started_by_self = True`。回傳保證與拋錯條件：回傳 `self`，不拋出例外。"""
        if self._enabled and not self._started_by_self and not tracemalloc.is_tracing():
            tracemalloc.start()
            self._started_by_self = True
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        """輸入前提：由 `with` 離開區塊時呼叫。核心轉換：僅於本實例啟動追蹤時呼叫 `tracemalloc.stop()` 並重設旗標。回傳保證與拋錯條件：回傳 `None`（不吞沒業務例外），不拋出例外。"""
        _ = (exc_type, exc_val, exc_tb)
        if self._started_by_self:
            self._started_by_self = False
            if tracemalloc.is_tracing():
                tracemalloc.stop()
