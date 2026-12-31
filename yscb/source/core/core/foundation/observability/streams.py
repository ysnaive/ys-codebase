"""執行緒局部標準輸出攔截代理與互動式 TTY 輔助原語。

職責邊界：
- 負責：`_ThreadLocalStdoutProxy`、`guard_standard_streams`、`tty_write_stdout`、`tty_read_stdin_line`、`tty_read_stdin_secret`。
- 不負責：取消權杖、日誌輪替與多語系查表。

並發不變量：
- `_StdoutProxyState` 以全進程唯一 `RLock` 保護全域 `sys.stdout` 掛載／卸載與 `total_active_guards` 計數；各執行緒透過 `threading.local` 獨立維持捕捉緩衝堆疊。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import getpass
import io
import sys
import threading
from typing import BinaryIO, ClassVar, Iterable, Iterator, Optional, TextIO

from core.foundation.primitives import require_pure_bool, require_pure_str


class _CaptureBufferStackLocal(threading.local):
    """繼承自 `threading.local` 之執行緒局部標準輸出捕捉緩衝堆疊容器。Post-init Invariants：每執行緒獨立持有 `stack: list[Optional[io.StringIO]]`，互不干擾。"""

    def __init__(self) -> None:
        """輸入前提：由 `threading.local` 於各執行緒首次存取時觸發。核心轉換：初始化空串列 `self.stack = []`。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        super().__init__()
        self.stack: list[Optional[io.StringIO]] = []


def _unwrap_proxy_chain(stream: Optional[TextIO]) -> Optional[TextIO]:
    """輸入前提：`stream` 為任意 `Optional[TextIO]`。核心轉換：迴圈追蹤 `fallback_stream` 剝除所有 `_ThreadLocalStdoutProxy` 外殼。回傳保證與拋錯條件：回傳最底層原始串流，不拋出例外。"""
    cur = stream
    while isinstance(cur, _ThreadLocalStdoutProxy):
        cur = cur.fallback_stream
    return cur


@dataclass(slots=True)
class _StdoutProxyState:
    """全進程唯一之標準輸出代理協調狀態容器。Post-init Invariants：`install_lock` 為 `RLock`，所有對 `total_active_guards` 及全域 `sys.stdout` 掛載／卸載之修改皆受 `install_lock` 序列化保護。"""

    _INSTANCE: ClassVar[Optional[_StdoutProxyState]] = None
    _INIT_LOCK: ClassVar[threading.Lock] = threading.Lock()

    install_lock: threading.RLock
    capture_local: _CaptureBufferStackLocal
    total_active_guards: int = 0

    @classmethod
    def instance(cls) -> _StdoutProxyState:
        """輸入前提：無參數類別方法。核心轉換：以無鎖快篩搭配 `_INIT_LOCK` 雙重檢查鎖初始化全進程唯一 `_StdoutProxyState`。回傳保證與拋錯條件：回傳單例實例，不拋出例外。"""
        inst = cls._INSTANCE
        if inst is not None:
            return inst
        with cls._INIT_LOCK:
            if cls._INSTANCE is None:
                cls._INSTANCE = cls(threading.RLock(), _CaptureBufferStackLocal(), 0)
            return cls._INSTANCE


class _ThreadLocalStdoutProxy(io.TextIOBase):
    """相容 `io.TextIOBase` 之執行緒局部標準輸出代理串流，僅攔截已進入 `guard_standard_streams` 之任務執行緒寫入，其餘執行緒直通底層原始串流。Post-init Invariants：`_fallback` 恆指向非代理之最底層原始串流（或 `None`）。"""

    def __init__(self, fallback: Optional[TextIO]) -> None:
        """輸入前提：`fallback` 為剝除代理外殼後之原始 `Optional[TextIO]`。核心轉換：保存底層串流與預設 `'utf-8'` 回退編碼名稱。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        super().__init__()
        self._fallback: Optional[TextIO] = fallback
        self._fallback_encoding = (
            fallback.encoding if (fallback is not None and isinstance(fallback.encoding, str)) else "utf-8"
        )

    @property
    def fallback_stream(self) -> Optional[TextIO]:
        """輸入前提：唯讀屬性。核心轉換：回傳封裝之底層原始 `Optional[TextIO]`。回傳保證與拋錯條件：永不拋錯。"""
        return self._fallback

    def _fallback_detached(self) -> Optional[TextIO]:
        """輸入前提：內部輔助呼叫。核心轉換／鎖狀態：當全域活躍守衛數歸零且 `sys.stdout` 仍掛載代理時，於 `install_lock` 下自動將 `sys.stdout` 還原為原始串流，並回傳 `self._fallback`。回傳保證與拋錯條件：回傳 `Optional[TextIO]`，不拋出例外。"""
        st = _StdoutProxyState.instance()
        if st.total_active_guards == 0 and isinstance(sys.stdout, _ThreadLocalStdoutProxy):
            with st.install_lock:
                if st.total_active_guards == 0 and isinstance(sys.stdout, _ThreadLocalStdoutProxy):
                    sys.stdout = _unwrap_proxy_chain(sys.stdout)
        return self._fallback

    def _target(self) -> Optional[TextIO | io.StringIO]:
        """輸入前提：內部路由查詢。核心轉換：檢查當前執行緒局部捕捉堆疊頂端是否有 `StringIO` 緩衝；若有則路由至該緩衝，否則回退至底層原始串流。回傳保證與拋錯條件：回傳目標文字串流或 `None`，不拋出例外。"""
        fb = self._fallback_detached()
        st = _StdoutProxyState.instance()
        if st.total_active_guards == 0:
            return fb
        cap = st.capture_local.stack[-1] if st.capture_local.stack else None
        return cap if cap is not None else fb

    def readable(self) -> bool:
        """輸入前提：無參數。核心轉換：標準輸出代理固定不可讀取。回傳保證與拋錯條件：固定回傳 `False`。"""
        return False

    def seekable(self) -> bool:
        """輸入前提：無參數。核心轉換：標準輸出代理固定不可隨機尋址。回傳保證與拋錯條件：固定回傳 `False`。"""
        return False

    def writable(self) -> bool:
        """輸入前提：無參數。核心轉換：宣告串流支援寫入。回傳保證與拋錯條件：固定回傳 `True`。"""
        return True

    @property
    def closed(self) -> bool:
        """輸入前提：唯讀屬性。核心轉換：查詢當前路由目標串流之 `closed` 狀態（目標為 `None` 時回傳 `False`）。回傳保證與拋錯條件：回傳純 `bool`，不拋出例外。"""
        target = self._target()
        return bool(target.closed) if target is not None else False

    @property
    def errors(self) -> Optional[str]:
        """輸入前提：唯讀屬性。核心轉換：回傳底層串流之編碼錯誤策略，底層為空時回退 `'strict'`。回傳保證與拋錯條件：回傳 `Optional[str]`，不拋出例外。"""
        fb = self._fallback_detached()
        return fb.errors if fb is not None else "strict"

    def write(self, s: str) -> int:
        """輸入前提：`s` 預期為 `str`。核心轉換：路由目標存在時直接委派 `target.write(s)`；若底層串流為 `None`（如無主控台之背景服務），驗證 `isinstance(s, str)` 後靜默吞沒並回傳字元長度。回傳保證與拋錯條件：回傳寫入字元數 `int`；無目標且 `s` 非 `str` 時拋出 `TypeError`。"""
        target = self._target()
        if target is not None:
            return target.write(s)
        if not isinstance(s, str):
            raise TypeError(f"write() argument must be str, not {type(s).__name__}")
        return len(s)

    def writelines(self, lines: Iterable[str]) -> None:
        """輸入前提：`lines` 為字串可迭代物件。核心轉換：目標存在時委派 `target.writelines`，否則逐行呼叫 `self.write`。回傳保證與拋錯條件：回傳 `None`；含非 `str` 元素時拋出 `TypeError`。"""
        target = self._target()
        if target is not None:
            target.writelines(lines)
            return
        for line in lines:
            self.write(line)

    def flush(self) -> None:
        """輸入前提：無參數。核心轉換：若當前路由目標非 `None` 則呼叫其 `flush()`。回傳保證與拋錯條件：回傳 `None`。"""
        target = self._target()
        if target is not None:
            target.flush()

    def _passthrough_or_captured(self) -> tuple[Optional[TextIO], Optional[io.StringIO]]:
        """輸入前提：內部輔助呼叫。核心轉換：取得底層原始串流並單次查詢 `_StdoutProxyState.instance()` 當前執行緒頂層捕捉緩衝。回傳保證與拋錯條件：回傳 `(fallback_stream, active_capture_buf)` 二元組，不拋出例外。"""
        fb = self._fallback_detached()
        st = _StdoutProxyState.instance()
        cap = st.capture_local.stack[-1] if (st.total_active_guards > 0 and st.capture_local.stack) else None
        return (fb, cap)

    def isatty(self) -> bool:
        """輸入前提：無參數。核心轉換：若當前執行緒正處於記憶體緩衝捕捉中則固定回傳 `False`，否則查詢底層原始串流之 `isatty()`。回傳保證與拋錯條件：回傳純 `bool`。"""
        fb, cap = self._passthrough_or_captured()
        return bool(fb.isatty()) if (cap is None and fb is not None) else False

    def fileno(self) -> int:
        """輸入前提：無參數。核心轉換：當處於記憶體捕捉態或底層為 `None` 時拒絕暴露作業系統 fd，防止呼叫端繞過執行緒捕捉直接寫入 fd 1。回傳保證與拋錯條件：直通態回傳底層 `int` fd；捕捉態或無底層時拋出 `io.UnsupportedOperation`。"""
        fb, cap = self._passthrough_or_captured()
        if cap is not None or fb is None:
            raise io.UnsupportedOperation("Captured task stdout does not expose raw OS fileno")
        return fb.fileno()

    @property
    def buffer(self) -> BinaryIO:
        """輸入前提：唯讀屬性。核心轉換：當處於記憶體捕捉態或底層為 `None` 時拒絕暴露二進位 `buffer`，防止繞過文字攔截。回傳保證與拋錯條件：直通態回傳底層 `BinaryIO`；捕捉態或無底層時拋出 `io.UnsupportedOperation`。"""
        fb, cap = self._passthrough_or_captured()
        if cap is not None or fb is None:
            raise io.UnsupportedOperation("Captured task stdout does not expose binary buffer")
        return fb.buffer

    @property
    def encoding(self) -> str:
        """輸入前提：唯讀屬性。核心轉換：觸發閒置自動卸載檢查後回傳快取之底層編碼名稱（預設 `'utf-8'`）。回傳保證與拋錯條件：回傳 `str`，不拋出例外。"""
        _ = self._fallback_detached()
        return self._fallback_encoding

    @classmethod
    def enter_guard(cls, frame_buf: Optional[io.StringIO]) -> Optional[_ThreadLocalStdoutProxy]:
        """輸入前提：`frame_buf` 為 `StringIO`（攔截態）或 `None`（互動式 TTY 直通層）。核心轉換／鎖狀態：於 `install_lock` 下按需掛載代理至 `sys.stdout`、遞增 `total_active_guards` 並將 `frame_buf` 推入當前執行緒堆疊（若非代理且直通則免掛載直接回傳 `None`）。回傳保證與拋錯條件：回傳生效中之代理實例或 `None`。"""
        st = _StdoutProxyState.instance()
        with st.install_lock:
            cur = sys.stdout
            if frame_buf is None and not isinstance(cur, _ThreadLocalStdoutProxy):
                return None
            if isinstance(cur, _ThreadLocalStdoutProxy) and st.total_active_guards > 0:
                proxy = cur
            else:
                proxy = cls(_unwrap_proxy_chain(cur))
                sys.stdout = proxy
            st.total_active_guards += 1
            st.capture_local.stack.append(frame_buf)
            return proxy

    @staticmethod
    def leave_guard() -> None:
        """輸入前提：與成功掛載之 `enter_guard` 成對呼叫。核心轉換／鎖狀態：於 `install_lock` 下彈出當前執行緒堆疊頂端並遞減活躍計數，當計數歸零時自動將 `sys.stdout` 還原為原始串流。回傳保證與拋錯條件：回傳 `None`，不拋出例外。"""
        st = _StdoutProxyState.instance()
        with st.install_lock:
            if st.capture_local.stack:
                st.capture_local.stack.pop()
            st.total_active_guards = max(0, st.total_active_guards - 1)
            if st.total_active_guards == 0 and isinstance(sys.stdout, _ThreadLocalStdoutProxy):
                sys.stdout = _unwrap_proxy_chain(sys.stdout)


@contextmanager
def guard_standard_streams(*, allow_interactive_tty: bool = False) -> Iterator[io.StringIO]:
    """輸入前提：`allow_interactive_tty` 為純 `bool`（`True` 時允許當前巢狀層直通終端機）。核心轉換：建立執行緒局部 `StringIO` 緩衝並掛載標準輸出守衛，於 `finally` 確保退棧與還原 `sys.stdout`。回傳保證與拋錯條件：產生當前層之 `io.StringIO` 緩衝；旗標非純 `bool` 時拋出 `ValueError`。"""
    require_pure_bool(allow_interactive_tty, "allow_interactive_tty")
    captured = io.StringIO()
    proxy = _ThreadLocalStdoutProxy.enter_guard(None if allow_interactive_tty else captured)
    try:
        yield captured
    finally:
        if proxy is not None:
            _ThreadLocalStdoutProxy.leave_guard()


def tty_write_stdout(text: str) -> None:
    """向標準輸出寫入互動提示文字並立即 flush（呼叫端須先通過 interactive_tty=True 守門）。"""
    clean = require_pure_str(text, "text")
    sys.stdout.write(clean)
    sys.stdout.flush()


def tty_read_stdin_line(prompt: str = "") -> str:
    """輸出可選 prompt 並自標準輸入讀取單行字串（去除尾端換行，EOF 回空字串）。"""
    clean_prompt = require_pure_str(prompt, "prompt")
    if clean_prompt:
        sys.stdout.write(clean_prompt)
        sys.stdout.flush()
    raw = sys.stdin.readline()
    if not raw:
        return ""
    return raw.rstrip("\r\n")


def tty_read_stdin_secret(prompt: str = "") -> str:
    """不回顯讀取單行機密字串（真實 TTY 走 getpass.getpass，非 TTY 測試管線安全回退 readline）。"""
    clean_prompt = require_pure_str(prompt, "prompt")
    is_tty = False
    try:
        is_tty = bool(sys.stdin.isatty())
    except Exception:
        is_tty = False
    if is_tty:
        return getpass.getpass(clean_prompt)
    if clean_prompt:
        sys.stdout.write(clean_prompt)
        sys.stdout.flush()
    raw = sys.stdin.readline()
    if not raw:
        return ""
    return raw.rstrip("\r\n")
