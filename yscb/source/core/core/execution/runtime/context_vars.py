"""職責邊界：提供執行期執行緒局部追蹤與活躍服務棧，零VFS或空間重依賴。
信任等級：執行期內部上下文工具，不直接承接外部輸入或執行I/O。
並發不變量：以雙檢鎖惰性單例持有threading.local，各上下文管理器以try/finally配對彈出。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
import threading
from typing import Callable, ClassVar, Iterator, Mapping, Optional

import core.execution.runtime as _rt
import core.foundation as _fnd
from core.foundation import HostPath, ModuleId


def _default_null_profiler() -> _fnd.Profiler:
    """無參->按需載入NullProfiler->回Profiler"""
    return _fnd.NullProfiler()


@dataclass(frozen=True, slots=True)
class InvocationCorrelationContext:
    """追蹤關聯，凍結slots載trace_id與Profiler。"""

    trace_id: str = ""
    task_id: str = ""
    exec_mode: str = ""
    daemon_boot_id: str = ""
    profiler: _fnd.Profiler = field(default_factory=_default_null_profiler)
    flight_log_router: Optional[_fnd.FlightLogRouter] = None


@dataclass(frozen=True, slots=True)
class _ActiveServicesEntry:
    """局部服務項，凍結slots載倉根與載入器。"""

    workspace_root: HostPath
    module_id: ModuleId
    loader: Callable[[], _rt.ModuleRuntimeServices]


class _ActiveServicesTls(threading.local):
    """執行緒局部儲存子類，隔離五組狀態棧。"""

    def __init__(self) -> None:
        """無參->初化父類建五空棧->建構"""
        super().__init__()
        self.stack: list[_ActiveServicesEntry] = []
        self.invocations: list[tuple[Optional[ModuleId], Optional[str]]] = []
        self.step_env_locales: list[Optional[str]] = []
        self.correlations: list[InvocationCorrelationContext] = []
        self.cross_workspace_flags: list[bool] = []


# Why: 以惰性雙檢鎖單例封裝 threading.local，避免模組匯入期建立類別級可變全域狀態。
class _ActiveServicesHolder:
    """局部儲存持有者；以 _LOCK 雙檢鎖惰性初始化執行緒局部容器。"""

    _TLS: ClassVar[Optional[_ActiveServicesTls]] = None
    _LOCK: ClassVar[threading.Lock] = threading.Lock()

    @classmethod
    def _tls(cls) -> _ActiveServicesTls:
        """無參->雙檢鎖惰性建實例->回局部實例"""
        if cls._TLS is None:
            with cls._LOCK:
                if cls._TLS is None:
                    cls._TLS = _ActiveServicesTls()
        return cls._TLS

    @classmethod
    def invocations(cls) -> list[tuple[Optional[ModuleId], Optional[str]]]:
        """無參->取呼叫模組與樹碼棧->回list"""
        return cls._tls().invocations

    @classmethod
    def stack(cls) -> list[_ActiveServicesEntry]:
        """無參->取活躍服務棧->回list"""
        return cls._tls().stack

    @classmethod
    def step_env_locales(cls) -> list[Optional[str]]:
        """無參->取語系覆寫棧->回list"""
        return cls._tls().step_env_locales

    @classmethod
    def correlations(cls) -> list[InvocationCorrelationContext]:
        """無參->取追蹤關聯棧->回list"""
        return cls._tls().correlations

    @classmethod
    def cross_workspace_flags(cls) -> list[bool]:
        """無參->取跨工作區呼叫旗標棧->回list"""
        return cls._tls().cross_workspace_flags


@contextmanager
def active_module_services_scope(services: _rt.ModuleRuntimeServices) -> Iterator[None]:
    """入ModuleRuntimeServices -> 壓入當前執行緒活躍服務棧並於finally彈出（無I/O） -> 產出上下文範圍。"""
    _ActiveServicesHolder.stack().append(
        _ActiveServicesEntry(services.workspace_root, services.module_id, lambda: services)
    )
    try:
        yield
    finally:
        _ActiveServicesHolder.stack().pop()


@contextmanager
def active_lazy_module_services_scope(
    workspace_root: HostPath,
    module_id: ModuleId,
    loader: Callable[[], _rt.ModuleRuntimeServices],
) -> Iterator[None]:
    """入倉根、ModuleId與惰性loader -> 壓入按需載入服務項至TLS棧並於finally彈出 -> 產出上下文範圍。"""
    _ActiveServicesHolder.stack().append(_ActiveServicesEntry(workspace_root, module_id, loader))
    try:
        yield
    finally:
        _ActiveServicesHolder.stack().pop()


@contextmanager
def active_step_caller_env_scope(caller_env: Mapping[str, str]) -> Iterator[None]:
    """入caller_env映射 -> 萃取淨化YSCB_LOCALE壓入TLS覆寫棧並於finally彈出 -> 產出上下文範圍。"""
    raw_loc = caller_env.get("YSCB_LOCALE")
    clean_loc = raw_loc.strip() if type(raw_loc) is str and raw_loc.strip() else None
    _ActiveServicesHolder.step_env_locales().append(clean_loc)
    try:
        yield
    finally:
        _ActiveServicesHolder.step_env_locales().pop()


def resolve_active_step_env_locale() -> Optional[str]:
    """無參 -> 讀取當前執行緒單步caller_env語系覆寫棧頂（無I/O） -> 回語系字串或None。"""
    stack = _ActiveServicesHolder.step_env_locales()
    return stack[-1] if stack else None


@contextmanager
def active_step_invocation_scope(
    caller_module: Optional[ModuleId],
    call_tree_id: Optional[str],
) -> Iterator[None]:
    """入父caller_module與call_tree_id -> 壓入TLS呼叫來源棧並於finally彈出 -> 產出上下文範圍。"""
    _ActiveServicesHolder.invocations().append((caller_module, call_tree_id))
    try:
        yield
    finally:
        _ActiveServicesHolder.invocations().pop()


def resolve_active_caller_module() -> Optional[ModuleId]:
    """無參 -> 讀取當前執行緒巢狀呼叫之直接父層ModuleId -> 回ModuleId或None。"""
    inv = _ActiveServicesHolder.invocations()
    return inv[-1][0] if inv else None


def resolve_active_call_tree_id() -> Optional[str]:
    """無參 -> 讀取當前執行緒活躍步驟綁定之call_tree_id -> 回str或None。"""
    inv = _ActiveServicesHolder.invocations()
    return inv[-1][1] if inv else None


@contextmanager
def active_invocation_correlation_scope(ctx: InvocationCorrelationContext) -> Iterator[None]:
    """入InvocationCorrelationContext -> 壓入追蹤ID、Profiler與日誌路由至TLS棧並於finally彈出 -> 產出上下文範圍。"""
    _ActiveServicesHolder.correlations().append(ctx)
    try:
        yield
    finally:
        _ActiveServicesHolder.correlations().pop()


def resolve_active_correlation() -> Optional[InvocationCorrelationContext]:
    """無參 -> 讀取當前執行緒最內層活躍追蹤關聯上下文（無I/O） -> 回InvocationCorrelationContext或None。"""
    stack = _ActiveServicesHolder.correlations()
    return stack[-1] if stack else None


def resolve_active_profiler() -> _fnd.Profiler:
    """無參 -> 回傳當前執行緒活躍追蹤關聯之Profiler，棧空時回退NullProfiler -> 回Profiler。"""
    corr = resolve_active_correlation()
    return corr.profiler if corr is not None else _fnd.NullProfiler()


@contextmanager
def active_cross_workspace_call_scope(is_cross_workspace: bool) -> Iterator[None]:
    """is_cross_workspace 旗標 -> 壓入當前執行緒 TLS 棧並於 finally 彈出（無I/O） -> 保證巢狀例外安全。"""
    stack = _ActiveServicesHolder.cross_workspace_flags()
    stack.append(bool(is_cross_workspace))
    try:
        yield
    finally:
        stack.pop()


def is_active_cross_workspace_call() -> bool:
    """無參數 -> 讀當前執行緒 TLS 棧頂（無I/O） -> 棧頂為真回傳 True，空棧或為假回傳 False。"""
    stack = _ActiveServicesHolder.cross_workspace_flags()
    return bool(stack[-1]) if stack else False


@dataclass(frozen=True, slots=True)
class RuntimeTlsSnapshot:
    """執行緒局部五組狀態棧之不可變快照，供受控平行工作執行緒安全承繼。"""

    invocations: tuple[tuple[Optional[ModuleId], Optional[str]], ...]
    services: tuple[_ActiveServicesEntry, ...]
    step_env_locales: tuple[Optional[str], ...]
    correlations: tuple[InvocationCorrelationContext, ...]
    cross_workspace_flags: tuple[bool, ...]


def capture_runtime_tls_snapshot() -> RuntimeTlsSnapshot:
    """無參 -> 擷取當前執行緒五組執行期 TLS 狀態棧不可變快照（無I/O） -> 回 RuntimeTlsSnapshot。"""
    return RuntimeTlsSnapshot(
        invocations=tuple(_ActiveServicesHolder.invocations()),
        services=tuple(_ActiveServicesHolder.stack()),
        step_env_locales=tuple(_ActiveServicesHolder.step_env_locales()),
        correlations=tuple(_ActiveServicesHolder.correlations()),
        cross_workspace_flags=tuple(_ActiveServicesHolder.cross_workspace_flags()),
    )


@contextmanager
def inherited_runtime_tls_scope(
    snapshot: RuntimeTlsSnapshot,
    *,
    profiler_override: Optional[_fnd.Profiler] = None,
) -> Iterator[None]:
    """入快照與可選 Profiler 覆寫 -> 壓入工作執行緒 TLS 並於 finally 精確還原 -> 產出上下文範圍。"""
    inv_stack = _ActiveServicesHolder.invocations()
    svc_stack = _ActiveServicesHolder.stack()
    loc_stack = _ActiveServicesHolder.step_env_locales()
    cor_stack = _ActiveServicesHolder.correlations()
    xws_stack = _ActiveServicesHolder.cross_workspace_flags()
    base_lens = (len(inv_stack), len(svc_stack), len(loc_stack), len(cor_stack), len(xws_stack))
    inv_stack.extend(snapshot.invocations)
    svc_stack.extend(snapshot.services)
    loc_stack.extend(snapshot.step_env_locales)
    if profiler_override is not None and snapshot.correlations:
        cor_stack.extend(snapshot.correlations[:-1])
        cor_stack.append(replace(snapshot.correlations[-1], profiler=profiler_override))
    elif profiler_override is not None:
        cor_stack.append(InvocationCorrelationContext(profiler=profiler_override))
    else:
        cor_stack.extend(snapshot.correlations)
    xws_stack.extend(snapshot.cross_workspace_flags)
    try:
        yield
    finally:
        del inv_stack[base_lens[0] :]
        del svc_stack[base_lens[1] :]
        del loc_stack[base_lens[2] :]
        del cor_stack[base_lens[3] :]
        del xws_stack[base_lens[4] :]


__all__: tuple[str, ...] = (
    "InvocationCorrelationContext",
    "RuntimeTlsSnapshot",
    "_ActiveServicesHolder",
    "active_cross_workspace_call_scope",
    "active_invocation_correlation_scope",
    "active_lazy_module_services_scope",
    "active_module_services_scope",
    "active_step_caller_env_scope",
    "active_step_invocation_scope",
    "capture_runtime_tls_snapshot",
    "inherited_runtime_tls_scope",
    "is_active_cross_workspace_call",
    "resolve_active_call_tree_id",
    "resolve_active_caller_module",
    "resolve_active_correlation",
    "resolve_active_profiler",
    "resolve_active_step_env_locale",
)
