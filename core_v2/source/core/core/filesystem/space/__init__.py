"""職責：匯出 space 公開 DTO 與三大引擎，不執行 I/O 或編譯。
信任：公開門面，內部 Spc*/spc_* 不入 __all__。
並發：宣告式匯入，無鎖無可變狀態。
I/O：載入零系統呼叫，平台差異委派子模組與值物件。
"""

from core.filesystem.space.gitignore import GitignoreMaterializer
from core.filesystem.space.registry import SpaceRegistry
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
)
