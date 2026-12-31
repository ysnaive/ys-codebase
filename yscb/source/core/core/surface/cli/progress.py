"""職責：雙模CLI進度串流渲染器（HUMAN_TTY單行覆寫與非TTY低頻Latest-Wins心跳）。
信任：下游進度負載經型別與換行淨化，串流寫入異常靜默隔離不中斷主任務。
並發與I/O：以單一_lock與_stop_event保護背景計時執行緒，close確保收斂與清行。
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import threading
import time
from typing import Final, Optional, Sequence

from core.foundation import JsonObject, JsonValue
from core.surface.cli.caller_mode import CallerMode, CliOutputStream

_SPINNER_FRAMES: Final[tuple[str, ...]] = ("|", "/", "-", "\\")
_BAR_WIDTH: Final[int] = 12
_MIN_WIDTH: Final[int] = 40
_MAX_WIDTH: Final[int] = 160
_DEFAULT_WIDTH: Final[int] = 100
_MAX_BREADCRUMB_HOPS: Final[int] = 3


@dataclass(frozen=True, slots=True)
class _ProgressSnapshot:
    """不可變最新進度快照"""

    breadcrumb: str
    phase: str
    completed: int
    total: int
    message: str


def stream_is_tty(stream: CliOutputStream) -> bool:
    """入輸出串流 -> 安全探測是否為TTY並攔截關閉或無屬性例外 -> 回bool。"""
    try:
        return bool(stream.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _clean_single_line(raw: str) -> str:
    """入字串 -> 將換行與定位字元折疊為單一空白並修剪首尾 -> 回單行字串。"""
    if not raw:
        return ""
    return " ".join(raw.replace("\r", " ").replace("\n", " ").replace("\t", " ").split())


def _format_breadcrumb(root_task_id: str, task_path: Sequence[str]) -> str:
    """入根任務ID與任務路徑序列 -> 去除相鄰重複並折疊至最多三層麵包屑 -> 回str。"""
    hops: list[str] = []
    for raw_hop in task_path:
        clean_hop = _clean_single_line(raw_hop)
        if clean_hop and (not hops or hops[-1] != clean_hop):
            hops.append(clean_hop)
    if not hops:
        clean_root = _clean_single_line(root_task_id)
        return clean_root or "task"
    if len(hops) <= _MAX_BREADCRUMB_HOPS:
        return " > ".join(hops)
    return "... > " + " > ".join(hops[-_MAX_BREADCRUMB_HOPS:])


def _normalize_progress_payload(root_task_id: str, payload: JsonObject) -> _ProgressSnapshot:
    """入根任務ID與原始進度字典 -> 安全提取並淨化麵包屑、階段、計數與訊息 -> 回_ProgressSnapshot。"""
    raw_phase = payload.get("phase")
    phase = _clean_single_line(raw_phase) if type(raw_phase) is str else ""
    raw_comp = payload.get("completed")
    completed = raw_comp if type(raw_comp) is int else 0
    raw_tot = payload.get("total")
    total = raw_tot if type(raw_tot) is int else 0
    raw_msg = payload.get("message")
    message = _clean_single_line(raw_msg) if type(raw_msg) is str else ""

    raw_path: JsonValue = payload.get("task_path")
    hops: list[str] = []
    if isinstance(raw_path, list):
        for elem in raw_path:
            if type(elem) is str and elem.strip():
                hops.append(elem)
    if not hops:
        raw_tid = payload.get("task_id")
        if type(raw_tid) is str and raw_tid.strip():
            if root_task_id and raw_tid.strip() != root_task_id:
                hops = [root_task_id, raw_tid.strip()]
            else:
                hops = [raw_tid.strip()]
    breadcrumb = _format_breadcrumb(root_task_id, hops)
    return _ProgressSnapshot(
        breadcrumb=breadcrumb,
        phase=phase,
        completed=completed,
        total=total,
        message=message,
    )


def _format_elapsed(elapsed_sec: float, *, subsecond: bool = False) -> str:
    """入已耗時秒數 -> TTY即時模式固定一位小數、非TTY大於等於10秒取整數秒 -> 回秒數字串。"""
    secs = max(0.0, elapsed_sec)
    if subsecond or secs < 10.0:
        return f"{secs:.1f}s"
    return f"{int(secs)}s"


def _format_ascii_bar(completed: int, total: int) -> str:
    """入已完成與總數 -> 產出純ASCII 12格確定性進度條 -> 回str。"""
    clamped = max(0, min(completed, total))
    filled = max(0, min(_BAR_WIDTH, (clamped * _BAR_WIDTH) // total))
    return "[" + ("#" * filled) + ("-" * (_BAR_WIDTH - filled)) + "]"


def _resolve_render_width(max_width: Optional[int]) -> int:
    """入選配最大寬度 -> 探測終端欄寬減1並箝位於[40, 160] -> 回int。"""
    if max_width is not None:
        return max(_MIN_WIDTH, min(_MAX_WIDTH, max_width))
    try:
        cols = os.get_terminal_size().columns
    except (AttributeError, OSError, ValueError):
        cols = _DEFAULT_WIDTH
    if cols <= 0:
        cols = _DEFAULT_WIDTH
    return max(_MIN_WIDTH, min(_MAX_WIDTH, cols - 1))


def _truncate_single_line(text: str, width: int) -> str:
    """入單行字串與寬度 -> 超寬時截斷並附省略號避免折行 -> 回str。"""
    if len(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    return text[: width - 3] + "..."


def _format_tty_line(
    badge: str,
    root_task_id: str,
    snap: Optional[_ProgressSnapshot],
    elapsed_sec: float,
    width: int,
) -> str:
    """入狀態標記、根任務、快照、耗時與寬度 -> 格式化單行純ASCII TTY進度文字 -> 回str。"""
    elapsed_str = _format_elapsed(elapsed_sec, subsecond=True)
    if snap is None:
        raw = f"[{badge}] {root_task_id} ({elapsed_str}) running..."
        return _truncate_single_line(raw, width)
    crumb = snap.breadcrumb or root_task_id
    phase_seg = f" [{snap.phase}]" if snap.phase else ""
    msg_seg = f" {snap.message}" if snap.message else ""
    if snap.total > 0:
        clamped = max(0, min(snap.completed, snap.total))
        bar = _format_ascii_bar(clamped, snap.total)
        raw = f"[{badge}] {crumb}{phase_seg} {bar} {clamped}/{snap.total} ({elapsed_str}){msg_seg}"
    else:
        raw = f"[{badge}] {crumb}{phase_seg} ({elapsed_str}){msg_seg}"
    return _truncate_single_line(raw, width)


def _format_non_tty_line(
    root_task_id: str,
    snap: Optional[_ProgressSnapshot],
    elapsed_sec: float,
) -> str:
    """入根任務、快照與耗時 -> 格式化非TTY純文字單行心跳（零\\r、零ANSI） -> 回帶換行字串。"""
    elapsed_str = _format_elapsed(elapsed_sec)
    if snap is None:
        return f"[progress] {root_task_id} running... ({elapsed_str})\n"
    crumb = snap.breadcrumb or root_task_id
    parts: list[str] = ["[progress]", crumb]
    if snap.phase:
        parts.append(f"[{snap.phase}]")
    if snap.total > 0:
        clamped = max(0, min(snap.completed, snap.total))
        parts.append(f"({clamped}/{snap.total})")
    if snap.message:
        parts.append(snap.message)
    parts.append(f"({elapsed_str})")
    return " ".join(parts) + "\n"


def _safe_write_progress(stream: CliOutputStream, text: str) -> None:
    """入輸出串流與文字 -> 安全寫入並沖刷，吞除關閉流與管線錯誤以保護主任務 -> 回None。"""
    if not text:
        return
    try:
        stream.write(text)
        stream.flush()
    except (OSError, ValueError):
        return


class CliProgressRenderer:
    """雙模CLI進度渲染器；以_lock與_stop_event保護Latest-Wins槽位與背景計時執行緒。"""

    def __init__(
        self,
        stream: CliOutputStream,
        *,
        root_task_id: str,
        caller_mode: CallerMode,
        is_tty: bool,
        enabled: bool = True,
        persist_final_line: bool = True,
        tty_delay_sec: float = 0.4,
        tty_min_interval_sec: float = 0.125,
        tty_heartbeat_sec: float = 0.125,
        non_tty_interval_sec: float = 10.0,
        max_width: Optional[int] = None,
    ) -> None:
        """入stderr串流、根任務ID、呼叫模式與節流參數 -> 初始化雙模渲染器狀態（尚未啟動執行緒） -> 回None。"""
        self._stream = stream
        self._root_task_id = _clean_single_line(root_task_id) or "task"
        self._is_tty_mode = caller_mode == CallerMode.HUMAN_TTY and bool(is_tty)
        self._enabled = bool(enabled)
        self._persist_final_line = bool(persist_final_line)
        self._tty_delay_sec = max(0.0, float(tty_delay_sec))
        self._tty_min_interval_sec = max(0.005, float(tty_min_interval_sec))
        self._tty_heartbeat_sec = max(0.01, float(tty_heartbeat_sec))
        self._non_tty_interval_sec = max(0.01, float(non_tty_interval_sec))
        self._max_width = max_width
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._start_mono: float = time.monotonic()
        self._last_render_mono: float = 0.0
        self._last_tty_len: int = 0
        self._spinner_idx: int = 0
        self._ever_drawn: bool = False
        self._dirty: bool = False
        self._closed: bool = False
        self._latest: Optional[_ProgressSnapshot] = None

    def start(self) -> None:
        """入self -> 若啟用且未啟動則於鎖內記錄起點並啟動背景daemon計時執行緒 -> 回None。"""
        if not self._enabled:
            return
        with self._lock:
            if self._closed or self._thread is not None:
                return
            self._start_mono = time.monotonic()
            self._stop_event.clear()
            worker = threading.Thread(
                target=self._timer_loop,
                name="yscb-cli-progress",
                daemon=True,
            )
            self._thread = worker
            worker.start()

    def on_progress(self, payload: JsonObject) -> None:
        """入進度包絡字典 -> 更新Latest-Wins快照，TTY模式逾延遲與節流窗時於鎖外即時覆寫單行 -> 回None。"""
        if not self._enabled:
            return
        snap = _normalize_progress_payload(self._root_task_id, payload)
        out_text = ""
        with self._lock:
            if self._closed:
                return
            self._latest = snap
            self._dirty = True
            if self._is_tty_mode:
                now = time.monotonic()
                if (now - self._start_mono) >= self._tty_delay_sec and (
                    not self._ever_drawn or (now - self._last_render_mono) >= self._tty_min_interval_sec
                ):
                    out_text = self._prepare_tty_draw_locked(now)
        if out_text:
            _safe_write_progress(self._stream, out_text)

    def close(self, *, ok: Optional[bool] = None) -> None:
        """入選配ok -> 冪等停止並join背景執行緒，TTY模式若曾繪製則於鎖外定格最終進度行或清行 -> 回None。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            worker = self._thread
            self._thread = None
        self._stop_event.set()
        if worker is not None:
            worker.join(timeout=1.0)
        final_text = ""
        with self._lock:
            if self._is_tty_mode and self._ever_drawn:
                if self._persist_final_line:
                    badge = "FAIL" if ok is False else "OK"
                    width = _resolve_render_width(self._max_width)
                    line = _format_tty_line(badge, self._root_task_id, self._latest, time.monotonic() - self._start_mono, width)
                    pad = " " * max(0, self._last_tty_len - len(line))
                    final_text = f"\r{line}{pad}\n"
                else:
                    final_text = "\r" + (" " * self._last_tty_len) + "\r"
                self._last_tty_len = 0
                self._ever_drawn = False
        if final_text:
            _safe_write_progress(self._stream, final_text)

    def __enter__(self) -> CliProgressRenderer:
        """入self -> 啟動進度渲染器 -> 回self。"""
        self.start()
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        """入例外三元組 -> 關閉並依異常狀態定格或清理渲染器 -> 回None。"""
        _ = (exc_val, exc_tb)
        self.close(ok=(exc_type is None))

    def _prepare_tty_draw_locked(self, now: float) -> str:
        """入單調時間now（持_lock） -> 組裝\\r單行覆寫字串並更新狀態，交由鎖外執行串流寫入 -> 回str。"""
        spinner = _SPINNER_FRAMES[self._spinner_idx]
        width = _resolve_render_width(self._max_width)
        line = _format_tty_line(spinner, self._root_task_id, self._latest, now - self._start_mono, width)
        pad = " " * max(0, self._last_tty_len - len(line))
        self._last_tty_len = len(line)
        self._ever_drawn = True
        self._dirty = False
        self._last_render_mono = now
        self._spinner_idx = (self._spinner_idx + 1) % len(_SPINNER_FRAMES)
        return f"\r{line}{pad}"

    def _timer_loop(self) -> None:
        """入self -> 依TTY或非TTY模式分派對應背景心跳迴圈 -> 回None。"""
        if self._is_tty_mode:
            self._run_tty_timer()
        else:
            self._run_non_tty_timer()

    def _run_tty_timer(self) -> None:
        """入self -> 先度過防閃爍延遲，再定期驅動TTY靜默心跳或補畫節流快照（鎖外寫入串流） -> 回None。"""
        if self._tty_delay_sec > 0.0 and self._stop_event.wait(timeout=self._tty_delay_sec):
            return
        while not self._stop_event.is_set():
            out_text = ""
            with self._lock:
                if self._closed:
                    return
                now = time.monotonic()
                due_heartbeat = (not self._ever_drawn) or ((now - self._last_render_mono) >= self._tty_heartbeat_sec)
                due_dirty = self._dirty and ((now - self._last_render_mono) >= self._tty_min_interval_sec)
                if due_heartbeat or due_dirty:
                    out_text = self._prepare_tty_draw_locked(now)
                    now = self._last_render_mono
                if self._dirty:
                    wait_sec = max(0.005, (self._last_render_mono + self._tty_min_interval_sec) - now)
                else:
                    wait_sec = max(0.01, (self._last_render_mono + self._tty_heartbeat_sec) - now)
            if out_text:
                _safe_write_progress(self._stream, out_text)
            if self._stop_event.wait(timeout=wait_sec):
                return

    def _run_non_tty_timer(self) -> None:
        """入self -> 依固定低頻間隔於鎖外寫出單行Latest-Wins或靜默純文字心跳 -> 回None。"""
        while not self._stop_event.wait(timeout=self._non_tty_interval_sec):
            with self._lock:
                if self._closed:
                    return
                elapsed = time.monotonic() - self._start_mono
                line = _format_non_tty_line(self._root_task_id, self._latest, elapsed)
            _safe_write_progress(self._stream, line)
