"""職責：匯出 space 公開 DTO 與三大引擎，不執行 I/O 或編譯。
信任：公開門面，內部 Spc*/spc_* 不入 __all__。
並發：PEP 562 按需匯入，無鎖無可變狀態。
I/O：載入零系統呼叫，平台差異委派子模組與值物件。
"""

from importlib import import_module
from operator import attrgetter
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.filesystem.space.gitignore import GitignoreMaterializer
    from core.filesystem.space.registry import (
        SpaceRegistry,
        build_stateless_readonly_matcher,
        build_stateless_readonly_owner_matcher,
    )
    from core.filesystem.space.rules import (
        ConsumerCursor,
        GitignoreSyncResult,
        HashPolicy,
        SpaceDiffBatch,
        SpaceFileEntry,
        SpaceMatchExplain,
        SpaceSpec,
        SpaceStatusSnapshot,
    )
    from core.filesystem.space.scanner import SpaceScanner

_LAZY_EXPORTS: MappingProxyType[str, str] = MappingProxyType(
    {
        "ConsumerCursor": "core.filesystem.space.rules",
        "GitignoreMaterializer": "core.filesystem.space.gitignore",
        "GitignoreSyncResult": "core.filesystem.space.rules",
        "HashPolicy": "core.filesystem.space.rules",
        "SpaceDiffBatch": "core.filesystem.space.rules",
        "SpaceFileEntry": "core.filesystem.space.rules",
        "SpaceMatchExplain": "core.filesystem.space.rules",
        "SpaceRegistry": "core.filesystem.space.registry",
        "SpaceScanner": "core.filesystem.space.scanner",
        "SpaceSpec": "core.filesystem.space.rules",
        "SpaceStatusSnapshot": "core.filesystem.space.rules",
        "build_stateless_readonly_matcher": "core.filesystem.space.registry",
        "build_stateless_readonly_owner_matcher": "core.filesystem.space.registry",
    }
)


def __getattr__(name: str) -> object:
    """入屬性名->依PEP 562按需載入space子模組並快取->回屬性值|拋AttributeError"""
    mod_name = _LAZY_EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    val: object = attrgetter(name)(import_module(mod_name))
    globals()[name] = val
    return val


__all__ = (
    "ConsumerCursor",
    "GitignoreMaterializer",
    "GitignoreSyncResult",
    "HashPolicy",
    "SpaceDiffBatch",
    "SpaceFileEntry",
    "SpaceMatchExplain",
    "SpaceRegistry",
    "SpaceScanner",
    "SpaceSpec",
    "SpaceStatusSnapshot",
    "build_stateless_readonly_matcher",
    "build_stateless_readonly_owner_matcher",
)
