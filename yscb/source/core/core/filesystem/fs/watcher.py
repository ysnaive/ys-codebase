"""職責邊界：提供純標準庫實作之跨平台目錄輪詢監看器 PollingDirectoryWatcher，支援多根無連結 scandir 快照比對、去抖動批次合併（含最大延遲上限防飢餓）、VFS 自我寫入回音抑制（Echo Suppression）與指定子路徑主動重掃（resync_paths）；不依賴原生 OS 檔案事件擴充套件。
信任等級：建構與 resync_paths 要求已驗證之 HostPath 序列與純型別時間／目錄集參數；監看器本身不內建任何預設目錄忽略名單或生態系預處理規則，所有業務／產物目錄剪枝責任一律歸屬於呼叫端或 Space 宣告者（透過 ignored_dir_names 與 dir_pruner 顯式注入）；本類別僅強制過濾符號連結／重解析點與原子寫入暫存檔（.tmp_*）。
並發與跨平台 I/O 不變量：嚴格遵守 _callback_lock -> _scan_lock -> _state_lock 單向鎖順序，外部 on_changed 與 is_suppressed 回呼一律於 _state_lock 外執行防死鎖；補償 Win32 DirEntry.stat() 回傳 st_ino == 0 之平台差異，且回呼拋錯時自動將批次重排回待派發佇列保證變更不漏報。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
import stat
import threading
import time
from typing import Callable, Mapping, Optional, Sequence

from core.filesystem.fs.atomic import (
    IGNORED_FS_PREFIXES,
    has_symlink_raw_path,
    is_atomic_staging_filename,
    is_contained_nonsymlink_path,
    is_symlink_or_reparse,
    walk_nonsymlink_dir_tree,
)
from core.foundation.observability import clamp_positive_sec
from core.foundation.primitives import MAX_SAFE_WAIT_SEC, clamp_wait_sec
from core.foundation.primitives import IS_WINDOWS, HostPath, require_typed_frozenset, require_typed_tuple

EchoSuppressionHook = Callable[[HostPath, int, int, int], bool]


@dataclass(frozen=True, slots=True)
class _FileStatStamp:
    """封裝常規檔變更偵測指紋（mtime_ns、size、ino）之不可變輕量結構（已刪除檔案以 (-1, -1, -1) 表示）。Post-init Invariants：三個欄位皆為純整數，支援 O(1) 雜湊與相等比對。"""
    mtime_ns: int
    size: int
    ino: int


def _record_regular_watch_entry(
    entry: os.DirEntry[str],
    out_state: dict[HostPath, _FileStatStamp],
    prev_snap: Mapping[HostPath, _FileStatStamp],
    prev_by_raw: Mapping[str, tuple[HostPath, _FileStatStamp]],
) -> None:
    """接收 scandir 項目 entry、輸出狀態表與前一輪快照索引，過濾符號連結、Reparse Point、原子暫存檔與子目錄後擷取常規檔 stat 指紋（若 Win32 DirEntry.stat 回傳 ino==0 則複用未變更舊指紋或退回 os.lstat 補齊）寫入 out_state；I/O 異常靜默略過。"""
    if entry.is_symlink() or (IS_WINDOWS and is_symlink_or_reparse(entry.path)) or is_atomic_staging_filename(entry.name):
        return
    try:
        if not entry.is_dir(follow_symlinks=False):
            st = entry.stat(follow_symlinks=False)
            if stat.S_ISREG(st.st_mode):
                cached = prev_by_raw.get(entry.path)
                hp = cached[0] if cached is not None else HostPath(entry.path)
                ino = st.st_ino
                # Why: Win32 DirEntry.stat() 常回傳 st_ino == 0，僅於指紋變動或無快取時退回 os.lstat 補齊真實 FileIndex，兼顧效能與替換偵測。
                if ino == 0:
                    prev = cached[1] if cached is not None else prev_snap.get(hp)
                    if prev is not None and prev.mtime_ns == st.st_mtime_ns and prev.size == st.st_size and prev.ino != 0:
                        ino = prev.ino
                    else:
                        ino = os.lstat(entry.path).st_ino
                out_state[hp] = _FileStatStamp(st.st_mtime_ns, st.st_size, ino)
    except (OSError, ValueError):
        return


def _normalize_prefix_pair(hp: HostPath) -> tuple[str, str]:
    """接收 HostPath hp，去除尾隨路徑分隔符後產生 (精確比較鍵, 附帶系統分隔符前綴鍵) 二元組（零 I/O），供後續路徑邊界前綴匹配避免同名鄰接目錄誤判。"""
    base = hp.comparison_key.rstrip("/\\")
    return (base, f"{base}{os.sep}")


def _is_under_any_prefix(hp: HostPath, prefixes: tuple[tuple[str, str], ...]) -> bool:
    """接收候選 HostPath hp 與預先正規化之前綴配對序列 prefixes，以平台比較鍵判斷 hp 是否等於任一基準路徑或位於其子路徑之下（零 I/O）；回傳 bool。"""
    norm_cand = hp.comparison_key.rstrip("/\\")
    return any(norm_cand == exact or norm_cand.startswith(with_sep) for exact, with_sep in prefixes)


def _replace_host_path_set_entries(target: set[HostPath], incoming: set[HostPath] | frozenset[HostPath]) -> None:
    """接收目標集合 target 與新批次 incoming，先 discard 再 add 以在大小寫不敏感比較鍵相等時強制覆寫最新顯示字面路徑。"""
    for item in incoming:
        target.discard(item)
        target.add(item)


def _diff_stat_snapshots(
    prev_map: dict[HostPath, _FileStatStamp],
    new_map: dict[HostPath, _FileStatStamp],
) -> list[tuple[HostPath, _FileStatStamp]]:
    """接收前後兩輪 HostPath 對 _FileStatStamp 快照映射，找出新增、指紋異動或純大小寫更名之檔案並為已消失路徑附加 (-1, -1, -1) 刪除印記；回傳待過濾之變更候選列表。"""
    # Why: Windows 下 HostPath 以小寫 comparison_key 判等，純大小寫更名需額外比對 str(hp) 原始字面值方能檢出。
    prev_by_hp: dict[HostPath, tuple[str, _FileStatStamp]] = {
        old_hp: (str(old_hp), old_sig) for old_hp, old_sig in prev_map.items()
    }
    cands = [
        (hp, sig)
        for hp, sig in new_map.items()
        if (prev_ent := prev_by_hp.get(hp)) is None or prev_ent[1] != sig or prev_ent[0] != str(hp)
    ]
    removed_stamp = _FileStatStamp(-1, -1, -1)
    cands.extend((old_hp, removed_stamp) for old_hp in set(prev_map.keys()) - set(new_map.keys()))
    return cands


def _stat_watchable_file(
    hp: HostPath,
    roots: Sequence[HostPath],
    ignored_dir_names: frozenset[str],
) -> Optional[_FileStatStamp]:
    """接收單一檔案 HostPath hp、監看根序列與忽略目錄集合，排除原子暫存檔並確認 hp 無連結收納於任一監看根且未落入忽略目錄後執行 os.lstat；若為常規檔回傳 _FileStatStamp，否則回傳 None。"""
    if is_atomic_staging_filename(hp.path.name) or not any(
        is_contained_nonsymlink_path(
            root,
            hp,
            allow_equal=True,
            is_dir=False,
            ignored_dir_prefixes=IGNORED_FS_PREFIXES,
            ignored_dir_names=ignored_dir_names,
        )
        for root in roots
    ):
        return None
    try:
        st = os.lstat(str(hp))
    except OSError:
        return None
    return _FileStatStamp(st.st_mtime_ns, st.st_size, st.st_ino) if stat.S_ISREG(st.st_mode) else None


def _scan_resync_candidates(
    under_roots: Sequence[HostPath],
    roots: Sequence[HostPath],
    root_prefixes: tuple[tuple[str, str], ...],
    prev_snap: Mapping[HostPath, _FileStatStamp],
    ignored_dir_names: frozenset[str],
    dir_pruner: Optional[Callable[[str], bool]] = None,
) -> dict[HostPath, _FileStatStamp]:
    """接收待重掃目標路徑序列、監看根與前一輪快照，針對落於監看範圍內之常規檔或非連結子目錄（含覆蓋子監看根之反查）執行局部無連結掃描，回傳收納於監看根下之最新局部指紋字典。"""
    raw_partial: dict[HostPath, _FileStatStamp] = {}
    prev_by_raw: Optional[dict[str, tuple[HostPath, _FileStatStamp]]] = None
    for hp in under_roots:
        if not _is_under_any_prefix(hp, root_prefixes):
            continue
        raw_r = str(hp)
        try:
            mode = os.lstat(raw_r).st_mode
        except OSError:
            continue
        if stat.S_ISREG(mode):
            fresh_hp = HostPath(raw_r)
            stamp = _stat_watchable_file(fresh_hp, roots, ignored_dir_names)
            if stamp is not None:
                raw_partial[fresh_hp] = stamp
        elif stat.S_ISDIR(mode) and not is_symlink_or_reparse(raw_r) and not has_symlink_raw_path(raw_r):
            if prev_by_raw is None:
                prev_by_raw = {str(k): (k, v) for k, v in prev_snap.items()}
            hp_pfx = (_normalize_prefix_pair(hp),)
            hp_watchable = any(
                is_contained_nonsymlink_path(
                    root,
                    hp,
                    allow_equal=True,
                    is_dir=True,
                    ignored_dir_prefixes=IGNORED_FS_PREFIXES,
                    ignored_dir_names=ignored_dir_names,
                )
                for root in roots
            )
            walk_targets: list[str] = [raw_r] if hp_watchable else []
            for sub_root in roots:
                if sub_root != hp and _is_under_any_prefix(sub_root, hp_pfx):
                    sub_raw = str(sub_root)
                    try:
                        sub_mode = os.lstat(sub_raw).st_mode
                    except OSError:
                        continue
                    if stat.S_ISDIR(sub_mode) and not is_symlink_or_reparse(sub_raw):
                        if sub_raw not in walk_targets:
                            walk_targets.append(sub_raw)
                    elif stat.S_ISREG(sub_mode):
                        fresh_sub = HostPath(sub_raw)
                        sub_stamp = _stat_watchable_file(fresh_sub, roots, ignored_dir_names)
                        if sub_stamp is not None:
                            raw_partial[fresh_sub] = sub_stamp
            for wt_raw in walk_targets:
                if dir_pruner is not None:
                    try:
                        if dir_pruner(wt_raw):
                            continue
                    except (Exception, SystemExit, GeneratorExit):
                        pass
                for _cur_dir, entries in walk_nonsymlink_dir_tree(
                    wt_raw,
                    ignored_dir_prefixes=IGNORED_FS_PREFIXES,
                    ignored_dir_names=ignored_dir_names,
                    dir_pruner=dir_pruner,
                ):
                    for entry in entries:
                        _record_regular_watch_entry(entry, raw_partial, prev_snap, prev_by_raw)
    return {k: v for k, v in raw_partial.items() if _is_under_any_prefix(k, root_prefixes)}


class PollingDirectoryWatcher:
    """以背景輪詢執行緒與獨立派發執行緒組裝之去抖動目錄監看器。Post-init Invariants：鎖序固定為 _callback_lock -> _scan_lock -> _state_lock；每輪 start() 綁定獨立世代 Event，stop() 後確保背景執行緒收斂退出。"""

    def __init__(
        self,
        roots: Sequence[HostPath],
        on_changed: Callable[[frozenset[HostPath]], None],
        *,
        debounce_sec: float = 0.2,
        poll_interval_sec: float = 0.05,
        is_suppressed: Optional[EchoSuppressionHook] = None,
        ignored_dir_names: frozenset[str] = frozenset(),
        dir_pruner: Optional[Callable[[str], bool]] = None,
    ) -> None:
        """接收監看根 HostPath 序列、on_changed 回呼、去抖動與輪詢秒數、可選回音抑制鉤子、忽略目錄名集合（預設空集合，不內建任何目錄預處理；過濾責任歸屬呼叫端或 Space 宣告者）與目錄剪枝鉤子，驗證純型別並正規化安全秒數下限後初始化三把互斥鎖與空快照狀態（建構期零磁碟 I/O）；參數違規拋 TypeError/ValueError。"""
        safe_deb = clamp_wait_sec(debounce_sec, allow_inf=False, allow_none=False, label="debounce_sec")
        safe_poll = clamp_positive_sec(poll_interval_sec, min_sec=0.02, allow_inf=False, label="poll_interval_sec")
        if dir_pruner is not None and not callable(dir_pruner):
            raise ValueError("dir_pruner must be callable or None.")
        self._roots = require_typed_tuple(roots, HostPath, "roots")
        self._on_changed = on_changed
        self._debounce_sec = 0.0 if safe_deb == 0.0 else max(0.02, safe_deb)
        self._poll_interval_sec = safe_poll
        self._is_suppressed = is_suppressed
        self._ignored_dir_names = require_typed_frozenset(ignored_dir_names, str, "ignored_dir_names")
        self._dir_pruner = dir_pruner
        self._state_lock = threading.Lock()
        self._scan_lock = threading.Lock()
        self._callback_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._dispatch_wake = threading.Event()
        self._pending_paths: set[HostPath] = set()
        self._last_change_ts: Optional[float] = None
        self._first_change_ts: Optional[float] = None
        self._dispatch_pending: set[HostPath] = set()
        self._poll_thread: Optional[threading.Thread] = None
        self._dispatch_thread: Optional[threading.Thread] = None
        self._snapshot: dict[HostPath, _FileStatStamp] = {}

    @property
    def tracked_paths(self) -> frozenset[HostPath]:
        """於 _state_lock 保護下複製並回傳當前快照已追蹤之所有常規檔 HostPath 不可變集合（frozenset），不暴露內部可變字典。"""
        with self._state_lock:
            return frozenset(self._snapshot.keys())

    def start(self) -> None:
        """若監看器尚未啟動，先等待前代殘留停機執行緒退出並於 _scan_lock 下建立初始基準快照，再於 _state_lock 下重置世代 Event 與待派發佇列並啟動輪詢與派發兩條背景 daemon 執行緒（啟動失敗自動設旗標回收並重拋例外）；已執行中則冪等返回。"""
        with self._state_lock:
            stale_pt = self._poll_thread
            stale_dt = self._dispatch_thread
            if not self._stop_event.is_set() and (
                (stale_pt is not None and stale_pt.is_alive())
                or (stale_dt is not None and stale_dt.is_alive())
            ):
                return
        join_tmo = min(MAX_SAFE_WAIT_SEC, max(2.0, self._poll_interval_sec * 2.0))
        if stale_pt is not None and stale_pt.is_alive() and stale_pt is not threading.current_thread():
            stale_pt.join(timeout=join_tmo)
        if stale_dt is not None and stale_dt.is_alive() and stale_dt is not threading.current_thread():
            stale_dt.join(timeout=join_tmo)
        with self._scan_lock:
            initial_snap = self._scan_all({})
        with self._state_lock:
            if not self._stop_event.is_set() and (
                (self._poll_thread is not None and self._poll_thread.is_alive())
                or (self._dispatch_thread is not None and self._dispatch_thread.is_alive())
            ):
                return
            gen_stop = threading.Event()
            gen_wake = threading.Event()
            self._stop_event = gen_stop
            self._dispatch_wake = gen_wake
            self._pending_paths.clear()
            self._last_change_ts = None
            self._first_change_ts = None
            self._dispatch_pending.clear()
            self._snapshot = initial_snap
            pt = threading.Thread(target=self._run_loop, args=(gen_stop, gen_wake), name="yscb-fs-watcher", daemon=True)
            dt = threading.Thread(
                target=self._dispatch_loop,
                args=(gen_stop, gen_wake),
                name="yscb-fs-watcher-dispatch",
                daemon=True,
            )
            try:
                pt.start()
                dt.start()
            except BaseException:
                gen_stop.set()
                gen_wake.set()
                if pt.is_alive():
                    pt.join(timeout=1.0)
                self._poll_thread = None
                self._dispatch_thread = None
                raise
            self._poll_thread = pt
            self._dispatch_thread = dt

    def stop(self) -> None:
        """設定當前世代停止與喚醒旗標以中斷輪詢與派發等待，於鎖外依安全時限 join 兩條背景執行緒（避開執行緒自我 join）後清除執行緒引用，支援重複冪等呼叫。"""
        with self._state_lock:
            gen_stop = self._stop_event
            gen_wake = self._dispatch_wake
            gen_stop.set()
            gen_wake.set()
            pt = self._poll_thread
            dt = self._dispatch_thread
        join_tmo = min(MAX_SAFE_WAIT_SEC, max(2.0, self._poll_interval_sec * 2.0))
        if pt is not None and pt.is_alive() and pt is not threading.current_thread():
            pt.join(timeout=join_tmo)
        if dt is not None and dt.is_alive() and dt is not threading.current_thread():
            dt.join(timeout=join_tmo)
        with self._state_lock:
            if self._poll_thread is pt and (pt is None or not pt.is_alive()):
                self._poll_thread = None
            if self._dispatch_thread is dt and (dt is None or not dt.is_alive()):
                self._dispatch_thread = None

    def _scan_all(self, prev_snap: Mapping[HostPath, _FileStatStamp]) -> dict[HostPath, _FileStatStamp]:
        """接收前一輪快照映射 prev_snap，逐一檢查 self._roots 中非符號連結之常規檔與目錄樹並以 walk_nonsymlink_dir_tree 收集所有可監看常規檔指紋；回傳嚴格落於監看根前綴下之新快照字典。"""
        root_prefixes = tuple(_normalize_prefix_pair(r) for r in self._roots)
        if not root_prefixes:
            return {}
        state: dict[HostPath, _FileStatStamp] = {}
        prev_by_raw: Optional[dict[str, tuple[HostPath, _FileStatStamp]]] = None
        for root in self._roots:
            raw_root = str(root)
            if is_symlink_or_reparse(raw_root):
                continue
            try:
                mode = os.lstat(raw_root).st_mode
            except OSError:
                continue
            if stat.S_ISREG(mode):
                fresh_root = HostPath(raw_root)
                stamp = _stat_watchable_file(fresh_root, self._roots, self._ignored_dir_names)
                if stamp is not None:
                    state[fresh_root] = stamp
            elif stat.S_ISDIR(mode):
                if prev_by_raw is None:
                    prev_by_raw = {str(k): (k, v) for k, v in prev_snap.items()}
                for _cur_dir, entries in walk_nonsymlink_dir_tree(
                    raw_root,
                    ignored_dir_prefixes=IGNORED_FS_PREFIXES,
                    ignored_dir_names=self._ignored_dir_names,
                    dir_pruner=self._dir_pruner,
                ):
                    for entry in entries:
                        _record_regular_watch_entry(entry, state, prev_snap, prev_by_raw)
        return state

    def resync_paths(self, under_roots: Sequence[HostPath]) -> frozenset[HostPath]:
        """接收待強制同步之 HostPath 序列 under_roots，將目標裁切收斂至有效監看根範圍後，於 _callback_lock 保護下（若由派發執行緒重入則直接沿用）執行局部重掃、更新基準快照並排空對應待派發項目，回傳本次吸收之未抑制變更路徑 frozenset。"""
        raw_targets = require_typed_tuple(under_roots, HostPath, "under_roots")
        root_prefixes = tuple(_normalize_prefix_pair(r) for r in self._roots)
        if not raw_targets or not root_prefixes:
            return frozenset()
        clamped: list[HostPath] = []
        for cand in raw_targets:
            if _is_under_any_prefix(cand, root_prefixes):
                if cand not in clamped:
                    clamped.append(cand)
            else:
                cand_pfx = (_normalize_prefix_pair(cand),)
                for w_root in self._roots:
                    if _is_under_any_prefix(w_root, cand_pfx) and w_root not in clamped:
                        clamped.append(w_root)
        if not clamped:
            return frozenset()
        eff_targets = tuple(clamped)
        prefixes = tuple(_normalize_prefix_pair(r) for r in eff_targets)
        # Why: _callback_lock 採用可重入 RLock，即使 on_changed 回呼內先執行 stop() 再呼叫 resync_paths 亦不會發生同執行緒自死鎖。
        with self._callback_lock:
            return self._apply_resync_under_callback_lock(eff_targets, prefixes, root_prefixes)

    def _apply_resync_under_callback_lock(
        self,
        under_roots: Sequence[HostPath],
        prefixes: tuple[tuple[str, str], ...],
        root_prefixes: tuple[tuple[str, str], ...],
    ) -> frozenset[HostPath]:
        """於持有 _callback_lock 前提下取得 _scan_lock 掃描局部路徑，比對舊快照並過濾回音抑制項後，在 _state_lock 下原子替換局部快照並抽離已排隊之同範圍變更路徑；合併回傳已排隊與新檢出之變更 frozenset。"""
        with self._scan_lock:
            with self._state_lock:
                prev_snap = dict(self._snapshot)
            partial = _scan_resync_candidates(
                under_roots,
                self._roots,
                root_prefixes,
                prev_snap,
                self._ignored_dir_names,
                dir_pruner=self._dir_pruner,
            )
            with self._state_lock:
                prev_under = {k: v for k, v in self._snapshot.items() if _is_under_any_prefix(k, prefixes)}
            unsuppressed = self._filter_unsuppressed_unlocked(_diff_stat_snapshots(prev_under, partial))
            with self._state_lock:
                flushed = {p for p in self._pending_paths if _is_under_any_prefix(p, prefixes)} | {
                    p for p in self._dispatch_pending if _is_under_any_prefix(p, prefixes)
                }
                kept_snap = {k: v for k, v in self._snapshot.items() if not _is_under_any_prefix(k, prefixes)}
                kept_snap.update(partial)
                self._snapshot = kept_snap
                self._pending_paths = {p for p in self._pending_paths if not _is_under_any_prefix(p, prefixes)}
                self._dispatch_pending = {p for p in self._dispatch_pending if not _is_under_any_prefix(p, prefixes)}
                if not self._pending_paths:
                    self._last_change_ts = None
                    self._first_change_ts = None
            merged_resync: set[HostPath] = set(flushed)
            _replace_host_path_set_entries(merged_resync, unsuppressed)
            return frozenset(merged_resync)

    def _check_suppressed_safely(self, hp: HostPath, st: _FileStatStamp) -> bool:
        """接收變更路徑 hp 與指紋 st，於鎖外呼叫選填之 self._is_suppressed 回音抑制鉤子並攔截所有執行期例外；確定抑制回傳 True，未設定鉤子或鉤子拋錯時保守回傳 False（寧可多報不可漏報）。"""
        if self._is_suppressed is None:
            return False
        try:
            return bool(self._is_suppressed(hp, st.mtime_ns, st.size, st.ino))
        except (Exception, SystemExit, GeneratorExit):
            return False

    def _filter_unsuppressed_unlocked(
        self,
        raw_cands: list[tuple[HostPath, _FileStatStamp]],
    ) -> set[HostPath]:
        """於未持有 _state_lock 狀態下走訪原始變更候選清單 raw_cands，逐一呼叫 _check_suppressed_safely 剔除 VFS 自身寫入產生之回音項目，回傳需通知外部之 HostPath 集合。"""
        if self._is_suppressed is None or not raw_cands:
            return {hp for hp, _st in raw_cands}
        return {hp for hp, st in raw_cands if not self._check_suppressed_safely(hp, st)}

    def _commit_poll_diff_locked(
        self,
        new_snap: dict[HostPath, _FileStatStamp],
        diff_paths: set[HostPath],
        now: float,
        max_defer_sec: float,
        stop_evt: threading.Event,
    ) -> bool:
        """於持有 _state_lock 前提下確認當前世代未停止後提交新快照與新增變更集，並在去抖動靜止期屆滿或累積延遲達 max_defer_sec 防飢餓上限時將 _pending_paths 轉移至 _dispatch_pending；若需喚醒派發執行緒則回傳 True。"""
        if stop_evt.is_set():
            return False
        self._snapshot = new_snap
        if diff_paths:
            _replace_host_path_set_entries(self._pending_paths, diff_paths)
            self._last_change_ts = now
            if self._first_change_ts is None:
                self._first_change_ts = now
        if (
            self._pending_paths
            and self._last_change_ts is not None
            and self._first_change_ts is not None
            # Why: 持續高頻寫入下以 max_defer_sec 強制截斷去抖動視窗，防止變更通知遭無限期推遲飢餓。
            and ((now - self._last_change_ts) >= self._debounce_sec or (now - self._first_change_ts) >= max_defer_sec)
        ):
            _replace_host_path_set_entries(self._dispatch_pending, self._pending_paths)
            self._pending_paths.clear()
            self._last_change_ts = None
            self._first_change_ts = None
            return True
        return False

    def _poll_once(self, max_defer_sec: float, stop_evt: threading.Event) -> bool:
        """於 _scan_lock 保護下完成單輪快照掃描、新舊快照差異計算、鎖外回音抑制過濾與 _state_lock 下之世代感知狀態提交；回傳本輪是否產出可派發批次之 bool。"""
        with self._scan_lock:
            with self._state_lock:
                if stop_evt.is_set():
                    return False
                prev_snap = dict(self._snapshot)
            new_snap = self._scan_all(prev_snap)
            with self._state_lock:
                if stop_evt.is_set():
                    return False
                raw_cands = _diff_stat_snapshots(self._snapshot, new_snap)
            diff_paths = self._filter_unsuppressed_unlocked(raw_cands)
            now = time.monotonic()
            with self._state_lock:
                return self._commit_poll_diff_locked(new_snap, diff_paths, now, max_defer_sec, stop_evt)

    def _next_poll_wait_sec(self, max_defer_sec: float) -> float:
        """空閒時依 _poll_interval_sec 輪詢；已有待去抖動變更時縮短等待至剩餘去抖動視窗，避免長輪詢間隔拖慢通知。"""
        with self._state_lock:
            if not self._pending_paths or self._last_change_ts is None or self._first_change_ts is None:
                return self._poll_interval_sec
            now = time.monotonic()
            rem = min(self._debounce_sec - (now - self._last_change_ts), max_defer_sec - (now - self._first_change_ts))
            return min(self._poll_interval_sec, max(0.01, rem))

    def _run_loop(self, stop_evt: threading.Event, wake_evt: threading.Event) -> None:
        """背景輪詢執行緒主迴圈：空閒依 _poll_interval_sec、待派發時依剩餘去抖動期等待 stop_evt，每輪呼叫 _poll_once（吞除單輪非預期例外維持監看存活），一旦達到派發門檻即觸發 wake_evt 喚醒派發執行緒。"""
        max_defer_sec = max(self._debounce_sec * 6.0, 2.0)
        while not stop_evt.wait(self._next_poll_wait_sec(max_defer_sec)):
            try:
                should_wake = self._poll_once(max_defer_sec, stop_evt)
            except (Exception, SystemExit, GeneratorExit):
                continue
            if should_wake:
                wake_evt.set()

    def _dispatch_loop(self, stop_evt: threading.Event, wake_evt: threading.Event) -> None:
        """背景派發執行緒主迴圈：阻塞等待 wake_evt 訊號後清除事件，並持續呼叫 _dispatch_single_batch 排空所有待派發變更批次直至佇列清空或收到 stop_evt。"""
        while not stop_evt.is_set():
            wake_evt.wait()
            wake_evt.clear()
            while not stop_evt.is_set() and self._dispatch_single_batch(stop_evt):
                pass

    def _requeue_failed_batch(self, batch: frozenset[HostPath], stop_evt: threading.Event) -> None:
        """於外部 on_changed 回呼拋出例外時，在未收到 stop_evt 前提下將失敗批次路徑重新併回 _pending_paths 並更新變更時間戳，確保下一輪去抖動後重試派發不遺失變更事件。"""
        now = time.monotonic()
        with self._state_lock:
            if stop_evt.is_set():
                return
            _replace_host_path_set_entries(self._pending_paths, batch)
            self._last_change_ts = now
            if self._first_change_ts is None:
                self._first_change_ts = now

    def _dispatch_single_batch(self, stop_evt: threading.Event) -> bool:
        """於可重入 _callback_lock 串行保護下，先在 _state_lock 內摘取 _dispatch_pending 批次再釋放 _state_lock 呼叫 self._on_changed(batch)；正常完成回傳 True，佇列為空、已停止或回呼失敗重排時回傳 False。"""
        with self._callback_lock:
            with self._state_lock:
                if stop_evt.is_set() or not self._dispatch_pending:
                    return False
                batch = frozenset(self._dispatch_pending)
                self._dispatch_pending.clear()
            try:
                self._on_changed(batch)
            except (Exception, SystemExit, GeneratorExit):
                self._requeue_failed_batch(batch, stop_evt)
                return False
        return True
