"""職責：YscbModule 表面元資料旁路弱引用註冊表；不涉 manifest.json 靜態解析或磁碟 I/O。
信任：呼叫端傳入之別名、描述、根預設任務與群組摘要經純型別與控制字元驗證後凍結儲存。
並發與 I/O：零 I/O；以單一 Lock 保護 WeakKeyDictionary，隨模組物件 GC 自動釋放。
"""

from __future__ import annotations

import threading
from types import MappingProxyType
from typing import ClassVar, Final, Mapping
from weakref import WeakKeyDictionary

from core.foundation.errors import ErrorCode, YscbError
from core.foundation.primitives import (
    TaskId,
    require_pure_str,
    require_typed_tuple,
)

_EMPTY_GROUP_SUMMARIES: Final[Mapping[str, str]] = MappingProxyType({})


def _has_control_chars(text: str) -> bool:
    """入 text: str -> 掃描是否含 <0x20 或 0x7F 控制字元（無鎖無 I/O） -> 命中回 True，否則回 False。"""
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def _validate_pure_str(val: object, label: str) -> str:
    """入 val, label -> 驗純 str（無 I/O） -> 回 str 或拋 CONFIG_INVALID。"""
    try:
        return require_pure_str(val, label, non_empty=False)
    except ValueError as exc:
        raise YscbError(ErrorCode.CONFIG_INVALID, str(exc)) from exc


def _cfg_freeze_group_summaries(raw: object) -> Mapping[str, str]:
    """入 raw -> 驗 Mapping[非空 str, str] 並正規化凍結（無 I/O） -> 回 MappingProxyType 或拋錯。"""
    if not isinstance(raw, Mapping):
        raise ValueError(f"module group_summaries must be a Mapping, got {type(raw).__name__}")
    clean_gs: dict[str, str] = {}
    for k, v in raw.items():
        raw_k = require_pure_str(k, "module group_summaries key", non_empty=True)
        if _has_control_chars(raw_k):
            raise ValueError(f"module group_summaries key must not contain control characters: {raw_k!r}")
        segs = tuple(raw_k.split())
        if not segs:
            raise ValueError("module group_summaries key cannot be blank whitespace")
        clean_k = " ".join(segs)
        clean_v = _validate_pure_str(v, f"module group_summaries[{clean_k!r}]")
        clean_gs[clean_k] = clean_v
    return MappingProxyType(clean_gs)


# Why: Lock+WeakKeyDictionary 旁路掛載元資料，守住禁跨類別存取 _private 且不阻 GC。
class _CompiledModuleSurfaceRegistry:
    """YscbModule 表面元資料旁路表；類別 _LOCK 護 WeakKeyDictionary，隨 GC 釋放。"""

    _LOCK: ClassVar[threading.Lock] = threading.Lock()
    _META: ClassVar[
        WeakKeyDictionary[object, tuple[tuple[str, ...], str, frozenset[TaskId], Mapping[str, str]]]
    ] = WeakKeyDictionary()

    @classmethod
    def register(
        cls,
        yscb_module: object,
        aliases: tuple[str, ...],
        description: str,
        root_default_tasks: frozenset[TaskId] = frozenset(),
        group_summaries: Mapping[str, str] = MappingProxyType({}),
    ) -> None:
        """入 yscb_module, aliases, desc, roots, group_summaries -> 驗型別持 _LOCK 寫 WeakKeyDictionary -> 非法拋錯。"""
        clean_aliases = require_typed_tuple(aliases, str, "module aliases")
        clean_desc = _validate_pure_str(description, "module description")
        clean_roots = frozenset(t for t in root_default_tasks if isinstance(t, TaskId))
        frozen_gs = _cfg_freeze_group_summaries(group_summaries)
        with cls._LOCK:
            cls._META[yscb_module] = (clean_aliases, clean_desc, clean_roots, frozen_gs)

    @classmethod
    def lookup(cls, yscb_module: object) -> tuple[tuple[str, ...], str]:
        """入 yscb_module -> 持 _LOCK 查 WeakKeyDictionary（無 I/O） -> 回 (aliases, desc)，缺省 ((), '')。"""
        with cls._LOCK:
            found = cls._META.get(yscb_module)
        return (found[0], found[1]) if found is not None else ((), "")

    @classmethod
    def lookup_root_defaults(cls, yscb_module: object) -> frozenset[TaskId]:
        """入 yscb_module -> 持 _LOCK 查根預設任務（無 I/O） -> 回 frozenset[TaskId]，未註冊回空集合。"""
        with cls._LOCK:
            found = cls._META.get(yscb_module)
        return found[2] if found is not None else frozenset()

    @classmethod
    def lookup_group_summaries(cls, yscb_module: object) -> Mapping[str, str]:
        """入 yscb_module -> 持 _LOCK 查群組摘要映射（無 I/O） -> 回唯讀 Mapping[str, str]。"""
        with cls._LOCK:
            found = cls._META.get(yscb_module)
        return found[3] if found is not None else _EMPTY_GROUP_SUMMARIES


def register_compiled_module_surface_meta(
    yscb_module: object,
    *,
    aliases: tuple[str, ...] = (),
    description: str = "",
    root_default_tasks: frozenset[TaskId] = frozenset(),
    group_summaries: Mapping[str, str] = MappingProxyType({}),
) -> None:
    """入 yscb_module 與表面參數 -> 委派 register 加鎖弱引用綁定（無 I/O） -> 回 None，非法拋錯。"""
    _CompiledModuleSurfaceRegistry.register(
        yscb_module,
        aliases,
        description,
        root_default_tasks,
        group_summaries,
    )


def lookup_compiled_module_surface_meta(yscb_module: object) -> tuple[tuple[str, ...], str]:
    """入 yscb_module -> 委派 lookup 加鎖讀別名與描述（無 I/O） -> 回 (aliases, desc) 或空值。"""
    return _CompiledModuleSurfaceRegistry.lookup(yscb_module)


def lookup_compiled_module_root_default_tasks(yscb_module: object) -> frozenset[TaskId]:
    """入 yscb_module -> 委派 lookup_root_defaults 加鎖讀 cli=() 任務（無 I/O） -> 回 frozenset[TaskId]。"""
    return _CompiledModuleSurfaceRegistry.lookup_root_defaults(yscb_module)


def lookup_compiled_module_group_summaries(yscb_module: object) -> Mapping[str, str]:
    """入 yscb_module -> 委派 lookup_group_summaries 加鎖讀群組摘要（無 I/O） -> 回唯讀 Mapping[str, str]。"""
    return _CompiledModuleSurfaceRegistry.lookup_group_summaries(yscb_module)
