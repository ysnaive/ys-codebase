"""職責邊界：統籌SERIALIZE同進程重入與PREEMPT搶佔協調；不管路由與進程池。
信任等級：規格由內部傳入；單檔FileLock防跨進程同時持有同一resource_key。
並發不變量：守_map_lock->桶鎖->FileLock序，退鎖回呼，延後釋鎖護Windows。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
import threading
import time
from typing import Callable, Final, Generic, Iterator, Optional, Sequence, TypeVar

from core.execution.runtime.cli_contracts import DEFAULT_CACHE_DIRNAME, LOCKS_SUBDIR, ConcurrencyMode, ExecutionPriority
from core.execution.runtime.context_vars import resolve_active_profiler
from core.filesystem.fs import FileLock, resolve_contained_subpath
from core.foundation.errors import ErrorCode, YscbError
from core.foundation.observability import CancellationToken, ms_to_safe_sec
from core.foundation.json_strict import JsonObject, JsonValue
from core.foundation.primitives import (
    HostPath,
    TaskId,
    invoke_observer_safely,
    require_non_none,
)

TResult = TypeVar("TResult")
_MAX_LOCK_WAITERS_SNAPSHOT: Final[int] = 32


class PriorityHandle:
    """優先級柄；_lock護升FOREGROUND與監聽表。"""

    def __init__(self, initial: ExecutionPriority) -> None:
        """入initial->建_lock與監聽表->建構"""
        self._lock, self._priority = threading.Lock(), initial
        self._listeners: list[Callable[[ExecutionPriority], None]] = []

    @property
    def current(self) -> ExecutionPriority:
        """無參->鎖內讀優先級->回優先級"""
        with self._lock:
            return self._priority

    def __call__(self) -> ExecutionPriority:
        """無參->取current->回優先級"""
        return self.current

    def elevate_to_foreground(self) -> bool:
        """無參->鎖內升前景退鎖通知->回bool"""
        with self._lock:
            if self._priority == ExecutionPriority.FOREGROUND:
                return False
            self._priority = ExecutionPriority.FOREGROUND
            listeners = list(self._listeners)
        for listener in listeners:
            invoke_observer_safely(lambda fn=listener: fn(ExecutionPriority.FOREGROUND))
        return True

    def register_listener(self, cb: Callable[[ExecutionPriority], None]) -> Callable[[], None]:
        """入cb->前景即呼否則鎖內掛載->回解綁"""
        with self._lock:
            already_fg = self._priority == ExecutionPriority.FOREGROUND
            if not already_fg:
                self._listeners.append(cb)
        if already_fg:
            invoke_observer_safely(lambda: cb(ExecutionPriority.FOREGROUND))
            return lambda: None

        def _unregister() -> None:
            with self._lock:
                if cb in self._listeners:
                    self._listeners.remove(cb)

        return _unregister


class SharedCancelGroup:
    """共享取消組；_lock護活躍表，全退取消host_token。"""

    def __init__(self) -> None:
        """無參->建host_token與活躍表->建構"""
        self.host_token = CancellationToken()
        self._lock, self._closed, self._next_id = threading.Lock(), False, 0
        self._active_ids: set[int] = set()
        self._unregs: dict[int, Callable[[], None]] = {}

    def add_participants(self, caller_tokens: Sequence[CancellationToken]) -> tuple[Optional[Callable[[], None]], ...]:
        """入權杖組->配號綁回呼->回解綁元組"""
        if not caller_tokens:
            return ()
        pids: list[int] = []
        with self._lock:
            if self._closed or self.host_token.is_cancelled:
                return tuple(None for _ in caller_tokens)
            for _tok in caller_tokens:
                pid = self._next_id
                self._next_id += 1
                self._active_ids.add(pid)
                pids.append(pid)
        return tuple(self._bind_participant_callback(pid, tok) for pid, tok in zip(pids, caller_tokens))

    def try_add_participant(self, caller_token: CancellationToken) -> Optional[Callable[[], None]]:
        """入權杖->委派批次掛載->回解綁或None"""
        return self.add_participants((caller_token,))[0]

    def _bind_participant_callback(self, pid: int, caller_token: CancellationToken) -> Callable[[], None]:
        """入pid與權杖->綁連動全退關組->回解綁"""
        def _finish(should_cancel: bool, preempted: bool, reason: str) -> None:
            if should_cancel:
                self.host_token.cancel(preempted=preempted, reason=reason)
                self.close_all()

        def _on_cancelled(preempted: bool, reason: str) -> None:
            with self._lock:
                self._active_ids.discard(pid)
                should_c = not self._active_ids and not self._closed
                if should_c:
                    self._closed = True
            _finish(should_c, preempted, reason)

        unreg = caller_token.register_callback(_on_cancelled)
        with self._lock:
            should_unreg = self._closed or pid not in self._active_ids
            if not should_unreg:
                self._unregs[pid] = unreg
        if should_unreg:
            unreg()

        def _detach() -> None:
            with self._lock:
                u = self._unregs.pop(pid, None)
                self._active_ids.discard(pid)
                should_c = not self._active_ids and not self._closed
                if should_c:
                    self._closed = True
            if u is not None:
                u()
            _finish(should_c, False, "all shared participants detached")

        return _detach

    @property
    def active_count(self) -> int:
        """無參->鎖內計活躍數->回int"""
        with self._lock:
            return len(self._active_ids)

    def close_all(self) -> None:
        """無參->鎖內關閉清表退鎖解綁->回None"""
        with self._lock:
            self._closed = True
            unregs = list(self._unregs.values())
            self._unregs.clear()
            self._active_ids.clear()
        for u in unregs:
            u()


@dataclass(frozen=True, slots=True)
class HolderIdentity:
    """重入棧身分值物件，凍結slots供前綴比對。"""

    turn_id: str
    tree_id: str
    stack: tuple[tuple[HostPath, TaskId], ...] = ()


def wait_on_event_with_cancel(ev: threading.Event, cancel_token: CancellationToken, timeout_sec: Optional[float]) -> None:
    """入Event與權杖->分片等驗取消->完或拋逾時"""
    deadline = (time.monotonic() + timeout_sec) if timeout_sec is not None else None
    while not ev.is_set():
        cancel_token.raise_if_cancelled()
        rem = 0.02
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise YscbError(ErrorCode.TASK_TIMEOUT, "Timed out waiting in ResourceCoordinator.")
            rem = min(rem, left)
        ev.wait(timeout=rem)
    cancel_token.raise_if_cancelled()


@dataclass(frozen=True, slots=True)
class CoordinatedExecution(Generic[TResult]):
    """協調結果，凍結slots載執行產出。"""

    outcome: Optional[TResult] = None


@dataclass(frozen=True, slots=True)
class ResourceAcquireSpec:
    """獲取規格，凍結slots載模式、棧與期限。"""

    resource_key: Optional[str]
    mode: ConcurrencyMode
    priority: ExecutionPriority
    turn_id: str
    call_stack: tuple[tuple[HostPath, TaskId], ...]
    cancel_token: CancellationToken
    timeout_ms: Optional[int] = None
    external_priority_handle: Optional[PriorityHandle] = None
    call_tree_id: str = ""
    in_event_chain: bool = False


@dataclass(slots=True)
class _ActiveHolder:
    """活躍持有者，slots受桶鎖護。"""

    turn_id: str
    call_stack: tuple[tuple[HostPath, TaskId], ...]
    mode: ConcurrencyMode
    priority_handle: PriorityHandle
    cancel_token: CancellationToken
    call_tree_id: str = ""
    deadline: Optional[float] = None
    os_lock_live: bool = False
    acquired_at: float = field(default_factory=time.monotonic)
    self_exit_guard: Optional[threading.Event] = None
    lingering_guards: list[threading.Event] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _ReentrantGrant:
    """重入憑證，凍結slots載持有者與守門。"""

    holder: _ActiveHolder
    step_guard: threading.Event


@dataclass(slots=True)
class _QueuedWaiter:
    """排隊節點，slots受鎖護序號與搶佔態。"""

    seq: int
    holder: _ActiveHolder
    wake_event: threading.Event = field(default_factory=threading.Event)
    enqueued_at: float = field(default_factory=time.monotonic)
    aborted_preempt: bool = False


@dataclass(slots=True)
class _BucketAdmission:
    """准入暫存，slots記持有者與排隊節點。"""

    detach_fn: Optional[Callable[[], None]] = None
    holder: Optional[_ActiveHolder] = None
    waiter: Optional[_QueuedWaiter] = None


class _ResourceBucket:
    """資源協調桶；Condition護持有者、鏈與佇列。"""

    def __init__(self) -> None:
        """無參->建Condition與空佇列->建構"""
        self.cond = threading.Condition()
        self.active: Optional[_ActiveHolder] = None
        self.serial_stack_chain: list[HolderIdentity] = []
        self.waiters: list[_QueuedWaiter] = []
        self.seq_counter = 0


def _has_lingering_guards(holder: _ActiveHolder) -> bool:
    """入持有者->驗退出守門是否未完->回bool"""
    return (holder.self_exit_guard is not None and not holder.self_exit_guard.is_set()) or any(not g.is_set() for g in holder.lingering_guards)


def _spec_matches_ident(
    call_tree_id: str, turn_id: str, call_stack: tuple[tuple[HostPath, TaskId], ...], ident: HolderIdentity,
) -> bool:
    """入樹碼與棧->驗同樹嚴格後代棧->回bool"""
    same_tree = (bool(call_tree_id) and ident.tree_id == call_tree_id) or (bool(ident.turn_id) and ident.turn_id == turn_id)
    return same_tree and bool(ident.stack) and len(call_stack) > len(ident.stack) and call_stack[: len(ident.stack)] == ident.stack


def _drain_holder_lingering_guards(bucket: _ResourceBucket, holder: _ActiveHolder, *, max_wait_sec: float = 30.0) -> None:
    """入桶與持有者->限時等守門標釋鎖->回None"""
    deadline = time.monotonic() + max_wait_sec
    while True:
        with bucket.cond:
            pending = [g for g in holder.lingering_guards if not g.is_set()]
            holder.lingering_guards = pending
            if holder.self_exit_guard is not None and holder.self_exit_guard.is_set():
                holder.self_exit_guard = None
            next_g = pending[0] if pending else holder.self_exit_guard
            timed_out = next_g is not None and time.monotonic() >= deadline
            if next_g is None or timed_out:
                holder.os_lock_live = False
        if next_g is None or timed_out:
            return
        next_g.wait(timeout=max(0.01, min(0.25, deadline - time.monotonic())))


def _defer_lingering_release(
    bucket: _ResourceBucket, holder: _ActiveHolder, thread_name: str,
    cleanup_fn: Callable[[], None], on_done: Callable[[], None],
) -> None:
    """入桶、持有者與清理->背景排空釋鎖->回None"""
    def _worker() -> None:
        try:
            _drain_holder_lingering_guards(bucket, holder)
        finally:
            try:
                cleanup_fn()
            finally:
                on_done()

    try:
        threading.Thread(target=_worker, name=thread_name, daemon=True).start()
    except BaseException:
        _worker()
        raise


@contextmanager
def _serial_execution_turn(
    bucket: _ResourceBucket, turn_id: str, tree_id: str, call_stack: tuple[tuple[HostPath, TaskId], ...],
    matches_top_fn: Optional[Callable[[HolderIdentity], bool]], cancel_token: CancellationToken,
    timeout_sec: Optional[float], resource_key: Optional[str], *, reset_root: bool = False,
) -> Iterator[None]:
    """入桶與身分->協調同進程LIFO執行權->退出喚醒"""
    deadline = (time.monotonic() + timeout_sec) if timeout_sec is not None else None
    my_ident = HolderIdentity(turn_id=turn_id, tree_id=tree_id or turn_id, stack=call_stack)

    def _wake(_p: bool, _r: str) -> None:
        with bucket.cond:
            bucket.cond.notify_all()

    unreg = cancel_token.register_callback(_wake)
    entered = False
    try:
        with bucket.cond:
            while not reset_root and bucket.serial_stack_chain and (matches_top_fn is None or not matches_top_fn(bucket.serial_stack_chain[-1])):
                cancel_token.raise_if_cancelled()
                rem = 0.02 if deadline is None else min(0.02, deadline - time.monotonic())
                if rem <= 0.0:
                    raise YscbError(ErrorCode.TASK_TIMEOUT, f"Timed out waiting on serialized reentrant turn for '{resource_key}'.")
                bucket.cond.wait(timeout=rem)
            cancel_token.raise_if_cancelled()
            if reset_root:
                bucket.serial_stack_chain[:] = [my_ident]
            else:
                bucket.serial_stack_chain.append(my_ident)
            entered = True
        yield
    finally:
        unreg()
        if entered:
            with bucket.cond:
                if bucket.serial_stack_chain and bucket.serial_stack_chain[-1] is my_ident:
                    bucket.serial_stack_chain.pop()
                elif my_ident in bucket.serial_stack_chain:
                    bucket.serial_stack_chain.remove(my_ident)
                bucket.cond.notify_all()


def _check_same_stack_reentrancy(bucket: _ResourceBucket, spec: ResourceAcquireSpec) -> Optional[_ReentrantGrant]:
    """入桶與規格->允雙SERIALIZE重入->回憑證或拋錯"""
    conflict = False
    with bucket.cond:
        cand = bucket.active
        if cand is not None and _spec_matches_ident(
            spec.call_tree_id, spec.turn_id, spec.call_stack, HolderIdentity(cand.turn_id, cand.call_tree_id, cand.call_stack)
        ):
            if cand.mode == ConcurrencyMode.SERIALIZE and spec.mode == ConcurrencyMode.SERIALIZE:
                if cand.os_lock_live:
                    step_guard = threading.Event()
                    cand.lingering_guards.append(step_guard)
                    return _ReentrantGrant(cand, step_guard)
            else:
                conflict = True
    if not conflict:
        return None
    src_tid = str(spec.call_stack[-1][1]) if spec.call_stack else None
    raise YscbError(ErrorCode.ILLEGAL_LOCK_REENTRANCY, f"Cannot re-enter resource_key '{spec.resource_key}' with {spec.mode.value} on same CallStack.", source_task=src_tid)


def _run_reentrant_step(
    bucket: _ResourceBucket, holder: _ActiveHolder, spec: ResourceAcquireSpec, prio: PriorityHandle,
    timeout_sec: Optional[float], leader_fn: Callable[[PriorityHandle, CancellationToken], TResult],
    extract_release_guard: Optional[Callable[[TResult], Optional[threading.Event]]],
    *, step_guard: threading.Event,
) -> CoordinatedExecution[TResult]:
    """入桶、持有者與函式->升前景序列跑->回結果"""
    guard_ev: Optional[threading.Event] = None
    try:
        if prio.current == ExecutionPriority.FOREGROUND:
            holder.priority_handle.elevate_to_foreground()
        with _serial_execution_turn(
            bucket, spec.turn_id, spec.call_tree_id, spec.call_stack,
            lambda top: _spec_matches_ident(spec.call_tree_id, spec.turn_id, spec.call_stack, top),
            spec.cancel_token, timeout_sec, spec.resource_key,
        ):
            res = leader_fn(holder.priority_handle, spec.cancel_token)
        guard_ev = extract_release_guard(res) if extract_release_guard is not None else None
        return CoordinatedExecution(res)
    finally:
        step_guard.set()
        if guard_ev is not None and not guard_ev.is_set():
            with bucket.cond:
                holder.lingering_guards.append(guard_ev)


def _can_preempt_holder(incoming_prio: ExecutionPriority, target: _ActiveHolder) -> bool:
    """入優先級與目標->排SERIALIZE與背景搶前景->回bool"""
    if target.mode == ConcurrencyMode.SERIALIZE:
        return False
    return not (incoming_prio == ExecutionPriority.BACKGROUND and target.priority_handle.current == ExecutionPriority.FOREGROUND)


def _admit_or_enqueue_in_bucket(bucket: _ResourceBucket, spec: ResourceAcquireSpec, own_prio: PriorityHandle) -> _BucketAdmission:
    """入桶、規格與優先級->鎖內決策搶佔入列->回准入"""
    adm = _BucketAdmission()
    elevate_targets: list[PriorityHandle] = []
    tokens_to_cancel: list[tuple[CancellationToken, str]] = []
    dl = (time.monotonic() + ms_to_safe_sec(spec.timeout_ms)) if spec.timeout_ms is not None else None
    with bucket.cond:
        spec.cancel_token.raise_if_cancelled()
        if spec.mode == ConcurrencyMode.PREEMPT:
            rkey = str(spec.resource_key)
            if bucket.active is not None and _can_preempt_holder(own_prio.current, bucket.active):
                tokens_to_cancel.append((bucket.active.cancel_token, f"Preempted on '{rkey}'"))
            for w in list(bucket.waiters):
                if w.holder.mode == ConcurrencyMode.PREEMPT and _can_preempt_holder(own_prio.current, w.holder):
                    w.aborted_preempt = True
                    tokens_to_cancel.append((w.holder.cancel_token, f"Superseded in queue on '{rkey}'"))
                    bucket.waiters.remove(w)
            if tokens_to_cancel:
                bucket.cond.notify_all()
        new_holder = _ActiveHolder(
            turn_id=spec.turn_id, call_stack=spec.call_stack, mode=spec.mode,
            priority_handle=own_prio, cancel_token=spec.cancel_token,
            call_tree_id=spec.call_tree_id, deadline=dl,
        )
        if bucket.active is None and not bucket.waiters:
            adm.holder = bucket.active = new_holder
        else:
            if own_prio.current == ExecutionPriority.FOREGROUND and bucket.active is not None:
                elevate_targets.append(bucket.active.priority_handle)
            bucket.seq_counter += 1
            adm.waiter = _QueuedWaiter(seq=bucket.seq_counter, holder=new_holder)
            bucket.waiters.append(adm.waiter)
            bucket.waiters.sort(key=lambda w: (0 if w.holder.priority_handle.current == ExecutionPriority.FOREGROUND else 1, w.seq))
    for ph in elevate_targets:
        ph.elevate_to_foreground()
    if elevate_targets:
        with bucket.cond:
            if bucket.waiters:
                bucket.waiters.sort(key=lambda w: (0 if w.holder.priority_handle.current == ExecutionPriority.FOREGROUND else 1, w.seq))
    if adm.waiter is not None and own_prio.current != ExecutionPriority.FOREGROUND:
        q_waiter = adm.waiter

        def _on_queued_waiter_elevated(new_prio: ExecutionPriority) -> None:
            if new_prio != ExecutionPriority.FOREGROUND:
                return
            q_waiter.holder.priority_handle.elevate_to_foreground()
            act_ph: Optional[PriorityHandle] = None
            with bucket.cond:
                if q_waiter in bucket.waiters:
                    bucket.waiters.sort(key=lambda w: (0 if w.holder.priority_handle.current == ExecutionPriority.FOREGROUND else 1, w.seq))
                    if bucket.active is not None:
                        act_ph = bucket.active.priority_handle
            if act_ph is not None:
                act_ph.elevate_to_foreground()

        adm.detach_fn = own_prio.register_listener(_on_queued_waiter_elevated)
    # Why: 退桶鎖後才派搶佔取消，防取消鏈重入死鎖。
    for tok, reason_msg in tokens_to_cancel:
        tok.cancel(preempted=True, reason=reason_msg)
    return adm


def _release_and_promote_next_locked(bucket: _ResourceBucket, holder: _ActiveHolder) -> None:
    """入桶與持有者->清持有者喚醒下位->回None"""
    with bucket.cond:
        if bucket.active is holder:
            bucket.active = None
            while bucket.waiters:
                nxt = bucket.waiters.pop(0)
                if not nxt.aborted_preempt:
                    nxt.holder.acquired_at = time.monotonic()
                    bucket.active = nxt.holder
                    nxt.wake_event.set()
                    break
        bucket.cond.notify_all()


def _release_holder_if_active(
    bucket: _ResourceBucket, holder: Optional[_ActiveHolder], lock_file: Optional[FileLock],
) -> None:
    """入桶、持有者與鎖->延後或即釋鎖晉升->回None"""
    if holder is None:
        return
    with bucket.cond:
        has_ling = _has_lingering_guards(holder)
        if not has_ling:
            holder.os_lock_live = False
    if has_ling:
        _defer_lingering_release(
            bucket, holder, "yscb-lock-lingering",
            lambda: lock_file.release() if lock_file is not None else None,
            lambda: _release_and_promote_next_locked(bucket, holder),
        )
        return
    try:
        if lock_file is not None:
            lock_file.release()
    finally:
        _release_and_promote_next_locked(bucket, holder)


def _acquire_os_lock(
    locks_dir: Optional[HostPath], spec: ResourceAcquireSpec, bucket: _ResourceBucket,
    holder: _ActiveHolder, deadline: Optional[float],
) -> Optional[FileLock]:
    """入locks_dir與規格->取單檔獨占鎖->回FileLock或None"""
    if locks_dir is None or not spec.resource_key:
        with bucket.cond:
            holder.os_lock_live = True
        return None
    eff_cancel = holder.cancel_token
    stem = f"res_{hashlib.sha256(spec.resource_key.encode('utf-8')).hexdigest()[:24]}"
    lock_file = FileLock(resolve_contained_subpath(locks_dir, f"{stem}.lock"), allow_transitions=False)
    with resolve_active_profiler().scope_relative("Runtime/LockWait"):
        rem = (deadline - time.monotonic()) if deadline is not None else None
        if rem is not None and rem <= 0.0:
            eff_cancel.raise_if_cancelled()
            raise YscbError(ErrorCode.TASK_TIMEOUT, f"Timed out waiting for file lock: {lock_file.lock_path}")
        lock_file.acquire(shared=False, blocking=True, timeout_sec=rem, cancel_token=eff_cancel)
    with bucket.cond:
        holder.os_lock_live = True
    return lock_file


def _await_queued_promotion(
    bucket: _ResourceBucket, waiter: _QueuedWaiter, cancel_token: CancellationToken,
    deadline: Optional[float], resource_key: Optional[str],
) -> None:
    """入桶、節點與期限->等晉升異常退列->完或拋錯"""
    try:
        rem = max(0.0, deadline - time.monotonic()) if deadline is not None else None
        with resolve_active_profiler().scope_relative("Runtime/LockWait"):
            wait_on_event_with_cancel(waiter.wake_event, cancel_token, rem)
    except BaseException:
        with bucket.cond:
            is_active = bucket.active is waiter.holder
            if waiter in bucket.waiters:
                bucket.waiters.remove(waiter)
            bucket.cond.notify_all()
        if is_active:
            _release_and_promote_next_locked(bucket, waiter.holder)
        raise
    if waiter.aborted_preempt:
        raise YscbError(ErrorCode.TASK_PREEMPTED, f"Preempted in queue on '{resource_key}'.")


def _run_bucket_holder_execution(
    bucket: _ResourceBucket, spec: ResourceAcquireSpec, adm: _BucketAdmission, locks_dir: Optional[HostPath],
    timeout_sec: Optional[float], leader_fn: Callable[[PriorityHandle, CancellationToken], TResult],
    extract_release_guard: Optional[Callable[[TResult], Optional[threading.Event]]],
) -> CoordinatedExecution[TResult]:
    """入桶、准入與函式->取單檔鎖並序列執行->回結果"""
    holder = require_non_none(adm.holder if adm.holder is not None else (adm.waiter.holder if adm.waiter is not None else None))
    lock_file: Optional[FileLock] = None
    own_deadline = holder.deadline if holder.deadline is not None else ((time.monotonic() + timeout_sec) if timeout_sec is not None else None)
    try:
        if adm.waiter is not None:
            _await_queued_promotion(bucket, adm.waiter, holder.cancel_token, own_deadline, spec.resource_key)
        lock_file = _acquire_os_lock(locks_dir, spec, bucket, holder, own_deadline)
        with _serial_execution_turn(
            bucket, holder.turn_id, holder.call_tree_id, holder.call_stack, None,
            holder.cancel_token, timeout_sec, spec.resource_key, reset_root=True,
        ):
            res = leader_fn(holder.priority_handle, holder.cancel_token)
        guard_ev = extract_release_guard(res) if extract_release_guard is not None else None
        if guard_ev is not None and not guard_ev.is_set():
            with bucket.cond:
                holder.self_exit_guard = guard_ev
    finally:
        if adm.detach_fn is not None:
            adm.detach_fn()
        _release_holder_if_active(bucket, holder, lock_file)
    return CoordinatedExecution(res)


class ResourceCoordinator:
    """資源協調器；_map_lock護桶表，執行三並發模式。"""

    def __init__(
        self, *, cache_dir: Optional[HostPath] = None, workspace_root: Optional[HostPath] = None,
        resolve_cache_dir: Optional[Callable[[HostPath], Optional[HostPath]]] = None, is_daemon_host: bool = False,
    ) -> None:
        """入快取、倉根與旗標->建_map_lock與桶表->建構"""
        self._cache_dir, self._workspace_root, self._resolve_cache_dir, self._is_daemon_host = (
            cache_dir, workspace_root, resolve_cache_dir, is_daemon_host
        )
        self._map_lock = threading.Lock()
        self._buckets: dict[tuple[str, str], _ResourceBucket] = {}

    @property
    def is_daemon_host(self) -> bool:
        """無參->取常駐旗標->回bool"""
        return self._is_daemon_host

    def _target_workspace(self, call_stack: tuple[tuple[HostPath, TaskId], ...]) -> Optional[HostPath]:
        """入棧->回固定倉根或棧頂倉->回路徑或None"""
        if self._workspace_root is not None:
            return self._workspace_root
        return call_stack[-1][0] if call_stack else None

    def _effective_locks_dir(self, call_stack: tuple[tuple[HostPath, TaskId], ...]) -> Optional[HostPath]:
        """入棧->算目標倉locks路徑->回路徑或None"""
        base_cache: Optional[HostPath] = None
        target_ws = self._target_workspace(call_stack)
        if target_ws is not None:
            if self._workspace_root is not None and target_ws == self._workspace_root and self._cache_dir is not None:
                base_cache = self._cache_dir
            elif self._resolve_cache_dir is not None:
                base_cache = self._resolve_cache_dir(target_ws)
            if base_cache is None:
                base_cache = resolve_contained_subpath(target_ws, DEFAULT_CACHE_DIRNAME)
        elif self._cache_dir is not None:
            base_cache = self._cache_dir
        return resolve_contained_subpath(base_cache, LOCKS_SUBDIR) if base_cache is not None else None

    def _get_bucket(self, resource_key: str, call_stack: tuple[tuple[HostPath, TaskId], ...] = ()) -> _ResourceBucket:
        """入鍵與棧->持_map_lock取建桶->回資源桶"""
        target_ws = self._target_workspace(call_stack)
        ws_key = target_ws.comparison_key if target_ws is not None else ""
        bkey = (ws_key, resource_key)
        with self._map_lock:
            bucket = self._buckets.get(bkey)
            if bucket is None:
                bucket = _ResourceBucket()
                self._buckets[bkey] = bucket
            return bucket

    def snapshot_active_locks(self) -> tuple[JsonObject, ...]:
        """無參->依_map_lock->桶鎖序複製活躍鎖與等待者純值快照->回排序元組"""
        with self._map_lock:
            bucket_items = sorted(self._buckets.items(), key=lambda kv: (kv[0][1], kv[0][0]))
        now = time.monotonic()
        snapshots: list[JsonObject] = []
        for (_ws_key, rkey), bucket in bucket_items:
            with bucket.cond:
                active = bucket.active
                if active is None and not bucket.waiters:
                    continue
                fg_count = 0
                bg_count = 0
                waiters_out: list[JsonValue] = []
                for w in bucket.waiters:
                    if w.aborted_preempt:
                        continue
                    w_prio = w.holder.priority_handle.current
                    if w_prio == ExecutionPriority.FOREGROUND:
                        fg_count += 1
                    else:
                        bg_count += 1
                    if len(waiters_out) < _MAX_LOCK_WAITERS_SNAPSHOT:
                        waiters_out.append(
                            {
                                "turn_id": w.holder.turn_id,
                                "trace_id": w.holder.call_tree_id or w.holder.turn_id,
                                "task_id": str(w.holder.call_stack[-1][1]) if w.holder.call_stack else "",
                                "priority": w_prio.value,
                                "mode": w.holder.mode.value,
                                "waited_ms": max(0, int((now - w.enqueued_at) * 1000.0)),
                            }
                        )
                if active is None and fg_count == 0 and bg_count == 0:
                    continue
                snapshots.append(
                    {
                        "resource_key": rkey,
                        "mode": active.mode.value if active is not None else "",
                        "holder_turn_id": active.turn_id if active is not None else "",
                        "holder_trace_id": (active.call_tree_id or active.turn_id) if active is not None else "",
                        "holder_task_id": str(active.call_stack[-1][1]) if (active is not None and active.call_stack) else "",
                        "holder_priority": active.priority_handle.current.value if active is not None else "",
                        "held_ms": max(0, int((now - active.acquired_at) * 1000.0)) if active is not None else 0,
                        "reentry_depth": len(bucket.serial_stack_chain),
                        "foreground_waiters": fg_count,
                        "background_waiters": bg_count,
                        "waiters": waiters_out,
                    }
                )
        return tuple(snapshots)

    def execute(
        self, spec: ResourceAcquireSpec,
        leader_fn: Callable[[PriorityHandle, CancellationToken], TResult],
        *, extract_release_guard: Optional[Callable[[TResult], Optional[threading.Event]]] = None,
    ) -> CoordinatedExecution[TResult]:
        """入規格與函式->分流無鎖、重入與排隊->回結果"""
        own_prio = spec.external_priority_handle or PriorityHandle(spec.priority)
        timeout_sec = ms_to_safe_sec(spec.timeout_ms) if spec.timeout_ms is not None else None
        if not spec.resource_key:
            return CoordinatedExecution(leader_fn(own_prio, spec.cancel_token))
        bucket = self._get_bucket(spec.resource_key, spec.call_stack)
        locks_dir = self._effective_locks_dir(spec.call_stack)
        reent = _check_same_stack_reentrancy(bucket, spec)
        if reent is not None:
            return _run_reentrant_step(
                bucket, reent.holder, spec, own_prio, timeout_sec, leader_fn, extract_release_guard, step_guard=reent.step_guard,
            )
        adm = _admit_or_enqueue_in_bucket(bucket, spec, own_prio)
        return _run_bucket_holder_execution(bucket, spec, adm, locks_dir, timeout_sec, leader_fn, extract_release_guard)
