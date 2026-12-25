"""職責:熱池與冷宿主生命週期、指紋輪替、崩潰隔離與看門狗;不管路由。
信任:模組檔與回包不可信,剝劫持env並做無symlink啟動檔與交握。
並發:_state_cond管代次排空,中止標TAINTED,0o600啟動檔獨佔即刪。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import Enum
import hashlib
import json
import os
import signal
import socket
import sys
import threading
import time
from types import MappingProxyType
from typing import Callable, Final, Mapping, Optional, Sequence
import uuid

from core.execution.lifecycle import LifoResourceStack
from core.execution.rpc import FrameKind, InboundCallHandler, MultiplexedChannel, RemoteCallOutcome, accept_worker_handshake, bind_loopback_ephemeral
from pathlib import Path
from core.execution.runtime.contracts import (
    sanitize_caller_env,
    DEFAULT_CACHE_DIRNAME,
    WORKER_AUTH_ENV_KEY,
    EnvLeaseAcquireFn,
    EnvTouchUsedFn,
    ExecutionPriority,
    ModuleDescriptor,
    WorkerProcessSnapshot,
    WorkerRecycleRecord,
)
from core.execution.runtime.context_vars import (
    active_step_invocation_scope,
    resolve_active_call_tree_id,
    resolve_active_profiler,
)
from core.execution.runtime.services import (
    BoundLocaleDialect,
    HOST_DIALECT_ENV_KEY,
    lookup_cold_workspace_dialect_state,
    resolve_explicit_workspace_host_dialect,
)
from core.execution.runtime.coordinator import PriorityHandle, wait_on_event_with_cancel
from core.execution.runtime.wire import (
    ModuleSdkCatalogEntry,
    WorkerBootstrapConfig, WorkerCommandEnvelope, WorkerCommandKind, WorkerControlAction, WorkerElevateControl,
    WorkerModInitControl, WorkerStopAck, WorkerStopControl, WorkerUnloadReply, WorkerWarmupReply,
)
from core.filesystem.fs import (
    has_symlink_raw_path,
    hash_nofollow_regular_sha256,
    is_contained_nonsymlink_path,
    is_symlink_or_reparse,
    resolve_contained_subpath,
    walk_nonsymlink_dir_tree,
)
from core.foundation.codec import DataclassCodec
from core.foundation.errors import ErrorCode, ErrorDetail, TaskCancelledException, YscbError, safe_exception_summary
from core.foundation.observability import MAX_SAFE_WAIT_SEC, MAX_TIMEOUT_MS, CancellationToken, DeadlineGuard, ms_to_safe_sec
from core.foundation.primitives import PYTHON_LAUNCHER_HIJACK_ENV_KEYS, decrement_ref_count, HostPath, JsonObject, ModuleId, invoke_observer_safely, require_non_none
from core.foundation.proc import (
    HostMemorySnapshot,
    ManagedProcessTree,
    build_isolated_python_env,
    read_flight_log_env,
    read_host_memory_info,
    read_pid_rss_kb,
)
from core.foundation.profiler import decode_profiler_snapshot


class RetiringGroupBusyError(Exception):
    """退役忙碌例外;Post-init:禁持鎖等"""


@dataclass(frozen=True, slots=True)
class WorkerCallSpec:
    """呼叫Spec;Post-init:frozen"""

    group_descriptors: Sequence[ModuleDescriptor]
    command: WorkerCommandEnvelope
    on_progress: Optional[Callable[[JsonObject], None]] = None
    cancel_token: Optional[CancellationToken] = None
    priority_handle: Optional[PriorityHandle] = None
    timeout_ms: Optional[int] = None
    grace_ms: int = 400
    inherit_tty: bool = False
    turn_id: str = ""
    call_tree_id: str = ""
    forbid_retiring_wait: bool = False
    bypass_reload_gate: bool = False
    deadline_fn: Optional[Callable[[], Optional[float]]] = None


class _HandlePhase(Enum):
    """Handle相位;Post-init:五態單調"""
    HEALTHY = "healthy"
    TAINTED = "tainted"
    RELOAD_DRAINING = "reload_draining"
    RELOAD_CLOSING = "reload_closing"
    CLOSING = "closing"


class _ActiveWorkerHandle(InboundCallHandler):
    """子proc Handle;Post-init:雙鎖護終止"""

    def __init__(
        self, proc_tree: ManagedProcessTree, group_key: str, delegate: InboundCallHandler,
        on_module_init: Optional[Callable[[_ActiveWorkerHandle, ModuleId], None]] = None,
        *, venv_python: Optional[HostPath] = None, env_lease_release: Optional[Callable[[], None]] = None,
    ) -> None:
        """入p,k->init通道與鎖->回None"""
        self.proc_tree, self.group_key, self._delegate, self._on_module_init = proc_tree, group_key, delegate, on_module_init
        self.venv_python: Optional[HostPath] = venv_python
        self._env_lease_release: Optional[Callable[[], None]] = env_lease_release
        self._channel: Optional[MultiplexedChannel] = None
        self.boot_fingerprint: str = ""
        self.boot_meta_key: str = ""
        self.boot_epoch: int = 0
        self.bound_modules: frozenset[ModuleId] = frozenset()
        self.warmed_modules: set[ModuleId] = set()
        self._lifo_claimed_mods: set[ModuleId] = set()
        self._warmed_lifo_order: list[ModuleId] = []
        self._shutdown_diags: tuple[ErrorDetail, ...] = ()
        self._diags_consumed = False
        self._cond = threading.Condition()
        self._stop_lock = threading.Lock()
        self._stopped_event = threading.Event()
        self._healthy_in_flight = 0
        self._active_turns: dict[str, int] = {}
        self._active_call_trees: dict[str, int] = {}
        self._phase = _HandlePhase.HEALTHY

    @property
    def channel(self) -> MultiplexedChannel:
        """入()->取RPC通道->回Ch/拋Err"""
        return require_non_none(self._channel)

    def bind_channel(self, channel: MultiplexedChannel) -> None:
        """入ch->綁雙向通道->回None"""
        self._channel = channel

    def on_call(
        self, stream_id: int, payload: JsonObject, ack_accepted: Callable[[], bool],
        emit_progress: Callable[[JsonObject], None], peer_cancel_token: CancellationToken,
    ) -> tuple[bool, JsonObject]:
        """入p->轉逆向RPC->回tuple"""
        return self._delegate.on_call(stream_id, payload, ack_accepted, emit_progress, peer_cancel_token)

    def on_control(self, kind: FrameKind, payload: JsonObject) -> JsonObject:
        """入k,p->攔init或轉發->回dict"""
        if self._on_module_init is not None and kind == FrameKind.CONTROL_REQUEST and payload.get("action") == WorkerControlAction.MODULE_INITIALIZED.value:
            try:
                ctrl = DataclassCodec.decode(WorkerModInitControl, payload)
            except YscbError as exc:
                return {"ok": False, "error": exc.detail.code.value, "message": exc.detail.message}
            self._on_module_init(self, ctrl.module_id)
            return {"ok": True}
        return self._delegate.on_control(kind, payload)

    def record_or_claim_lifo_module(self, mod_id: ModuleId, *, is_committed: bool) -> bool:
        """入id->lock去重登LIFO->回bool"""
        with self._cond:
            if mod_id in self._lifo_claimed_mods:
                return False
            self._lifo_claimed_mods.add(mod_id)
            if not is_committed:
                self._warmed_lifo_order.append(mod_id)
                return False
            return True

    def drain_warmed_lifo_order(self) -> tuple[ModuleId, ...]:
        """入()->lock排mod序->回tuple"""
        with self._cond:
            out = tuple(self._warmed_lifo_order)
            self._warmed_lifo_order.clear()
            return out

    @property
    def stopped_event(self) -> threading.Event:
        """入()->取停止Event->回Event"""
        return self._stopped_event

    @property
    def is_stopped(self) -> bool:
        """入()->查停止或proc退->回bool"""
        return self._stopped_event.is_set() or not self.proc_tree.peek_alive()

    def _enter_closing_phase_locked(self) -> None:
        """入()->lock進關閉態->回None"""
        self._phase = _HandlePhase.RELOAD_CLOSING if self._phase in (_HandlePhase.RELOAD_DRAINING, _HandlePhase.RELOAD_CLOSING) else _HandlePhase.CLOSING
    @property
    def is_closing_for_reload(self) -> bool:
        """入()->lock查重載關->回bool"""
        with self._cond:
            return self._phase in (_HandlePhase.RELOAD_DRAINING, _HandlePhase.RELOAD_CLOSING)

    def mark_closing_for_reload(self) -> None:
        """入()->lock標重載排空->回None"""
        with self._cond:
            if self._phase in (_HandlePhase.HEALTHY, _HandlePhase.TAINTED):
                self._phase = _HandlePhase.RELOAD_DRAINING

    @property
    def is_alive(self) -> bool:
        """入()->驗HEALTHY且活->回bool"""
        with self._cond:
            if self._phase != _HandlePhase.HEALTHY:
                return False
        ch = self._channel
        return ch is not None and not self._stopped_event.is_set() and not ch.is_closed and self.proc_tree.peek_alive()

    def is_idle_healthy(self) -> bool:
        """入()->驗HEALTHY、零在途且通道進程存活->回bool"""
        ch = self._channel
        if ch is None or self._stopped_event.is_set() or ch.is_closed or not self.proc_tree.peek_alive():
            return False
        with self._cond:
            return self._phase == _HandlePhase.HEALTHY and self._healthy_in_flight == 0

    def try_detach_if_idle(self) -> bool:
        """入()->lock原子驗HEALTHY且零在途轉CLOSING防競態掉單->回bool"""
        with self._cond:
            if self._stopped_event.is_set() or self._phase != _HandlePhase.HEALTHY or self._healthy_in_flight != 0:
                return False
            self._phase = _HandlePhase.CLOSING
            self._cond.notify_all()
            return True

    def can_accept_reentrant_turn(self, turn_id: str, call_tree_id: str, *, allow_drain_bypass: bool = False) -> bool:
        """入t,tr->驗未關可重入->回bool"""
        ch = self._channel
        if ch is None or self._stopped_event.is_set() or ch.is_closed or not self.proc_tree.peek_alive():
            return False
        with self._cond:
            if self._phase in (_HandlePhase.RELOAD_CLOSING, _HandlePhase.CLOSING) or self._stopped_event.is_set():
                return False
            if allow_drain_bypass:
                return True
            return (bool(turn_id) and self._active_turns.get(turn_id, 0) > 0) or (bool(call_tree_id) and self._active_call_trees.get(call_tree_id, 0) > 0)

    def _dec_turn_locked(self, turn_id: str, call_tree_id: str) -> None:
        """入t,tr->lock減計數->回None"""
        decrement_ref_count(self._active_turns, turn_id)
        decrement_ref_count(self._active_call_trees, call_tree_id)

    def try_enter_call(
        self, turn_id: str, call_tree_id: str, *, allow_reentrant: bool = False, allow_drain_bypass: bool = False,
    ) -> bool:
        """入t,tr->lock驗重入增數->回bool"""
        ch = self._channel
        if ch is None or self._stopped_event.is_set() or ch.is_closed or not self.proc_tree.peek_alive():
            return False
        with self._cond:
            if self._stopped_event.is_set() or self._phase in (_HandlePhase.RELOAD_CLOSING, _HandlePhase.CLOSING):
                return False
            if self._phase in (_HandlePhase.TAINTED, _HandlePhase.RELOAD_DRAINING):
                if not allow_reentrant:
                    return False
                has_turn = (bool(turn_id) and self._active_turns.get(turn_id, 0) > 0) or (bool(call_tree_id) and self._active_call_trees.get(call_tree_id, 0) > 0)
                if not has_turn and not allow_drain_bypass:
                    return False
            self._healthy_in_flight += 1
            if turn_id:
                self._active_turns[turn_id] = self._active_turns.get(turn_id, 0) + 1
            if call_tree_id:
                self._active_call_trees[call_tree_id] = self._active_call_trees.get(call_tree_id, 0) + 1
            return True

    def mark_tainted_call(self, turn_id: str, call_tree_id: str) -> None:
        """入t,tr->lock標TAINTED->回None"""
        with self._cond:
            if self._phase == _HandlePhase.HEALTHY:
                self._phase = _HandlePhase.TAINTED
            self._healthy_in_flight = max(0, self._healthy_in_flight - 1)
            self._dec_turn_locked(turn_id, call_tree_id)
            self._cond.notify_all()

    def exit_healthy_call(self, turn_id: str, call_tree_id: str) -> None:
        """入t,tr->lock減數喚醒->回None"""
        with self._cond:
            self._healthy_in_flight = max(0, self._healthy_in_flight - 1)
            self._dec_turn_locked(turn_id, call_tree_id)
            self._cond.notify_all()

    def terminate_when_healthy_drained(self, *, max_wait_sec: float) -> None:
        """入s->標TAINTED排空強殺->回None"""
        kill_now = False
        with self._cond:
            if self._phase == _HandlePhase.HEALTHY:
                self._phase = _HandlePhase.TAINTED
            if self._healthy_in_flight <= 0:
                self._enter_closing_phase_locked()
                kill_now = True
        if kill_now:
            self.kill_immediately()
            return
        try:
            threading.Thread(
                target=self._drain_then_finish, args=(max(0.1, max_wait_sec), 0.0, True),
                name=f"yscb-drain-{self.group_key}", daemon=True,
            ).start()
        except BaseException:
            self.kill_immediately()
            raise

    def shutdown_when_healthy_drained(
        self, *, grace_sec: float, max_wait_sec: float, on_drained: Callable[[tuple[ErrorDetail, ...]], None],
    ) -> tuple[bool, tuple[ErrorDetail, ...]]:
        """入g,w->排空即或背景關->回tuple"""
        stop_now = False
        with self._cond:
            if self._phase in (_HandlePhase.HEALTHY, _HandlePhase.TAINTED):
                self._phase = _HandlePhase.RELOAD_DRAINING
            if self._healthy_in_flight <= 0:
                self._enter_closing_phase_locked()
                stop_now = True
        if stop_now:
            return (True, self.shutdown(grace_sec=grace_sec))
        try:
            threading.Thread(
                target=self._drain_then_finish, args=(max(0.1, max_wait_sec), grace_sec, False, on_drained),
                name=f"yscb-reload-drain-{self.group_key}", daemon=True,
            ).start()
        except BaseException as exc:
            diags = self.shutdown(grace_sec=grace_sec)
            if isinstance(exc, Exception):
                return (True, diags)
            raise
        return (False, ())

    def _drain_then_finish(
        self, max_wait_sec: float, grace_sec: float, force_kill: bool,
        on_drained: Optional[Callable[[tuple[ErrorDetail, ...]], None]] = None,
    ) -> None:
        """入w,g->等歸零關或殺->回None"""
        deadline = time.monotonic() + max_wait_sec
        with self._cond:
            while self._healthy_in_flight > 0 and time.monotonic() < deadline:
                self._cond.wait(timeout=min(0.05, max(0.005, deadline - time.monotonic())))
            self._enter_closing_phase_locked()
        diags = () if force_kill else self.shutdown(grace_sec=grace_sec)
        if force_kill:
            self.kill_immediately()
        if on_drained is not None:
            on_drained(diags)

    def consume_shutdown_diagnostics(self) -> tuple[ErrorDetail, ...]:
        """入()->lock單次取diags->回tuple"""
        with self._cond:
            if self._diags_consumed or not self._shutdown_diags:
                return ()
            self._diags_consumed = True
            return self._shutdown_diags
    def _release_env_lease_locked(self) -> None:
        """入()->lock釋env租約->回None"""
        rel = self._env_lease_release
        if rel is None:
            return
        self._env_lease_release = None
        invoke_observer_safely(rel)

    def shutdown(self, *, grace_sec: float = 1.0) -> tuple[ErrorDetail, ...]:
        """入g->lock發STOP殺樹->回tuple"""
        with self._cond:
            self._enter_closing_phase_locked()
        with self._stop_lock:
            if self._stopped_event.is_set():
                return self.consume_shutdown_diagnostics()
            try:
                self.proc_tree.snapshot_descendants()
                try:
                    if self._channel is not None and not self._channel.is_closed:
                        drain_ms = max(50, int(grace_sec * 1000))
                        rep = self._channel.send_control(
                            FrameKind.CONTROL_STOP, DataclassCodec.encode_object(WorkerStopControl(grace_ms=drain_ms)),
                            timeout_ms=min(MAX_TIMEOUT_MS, drain_ms + 1000),
                        )
                        fb_mod = sorted(str(m) for m in self.bound_modules)[0] if self.bound_modules else None
                        raw_diags = _decode_stop_diagnostics(rep)
                        self._shutdown_diags = tuple(d.with_fallback_task(fb_mod) if fb_mod is not None else d for d in raw_diags)
                finally:
                    if self._channel is not None and not self._channel.is_closed:
                        self._channel.close()
                    self.proc_tree.terminate_tree(grace_sec=grace_sec)
            finally:
                self._release_env_lease_locked()
                self._stopped_event.set()
        return self.consume_shutdown_diagnostics()

    def kill_immediately(self) -> None:
        """入()->lock強殺proc樹->回None"""
        with self._cond:
            self._enter_closing_phase_locked()
        with self._stop_lock:
            if self._stopped_event.is_set():
                return
            try:
                self.proc_tree.snapshot_descendants()
                if self._channel is not None:
                    self._channel.close()
                self.proc_tree.kill_tree_now()
            finally:
                self._release_env_lease_locked()
                self._stopped_event.set()


def _unload_module_on_handle(handle: _ActiveWorkerHandle, mod_id: ModuleId, *, timeout_sec: float) -> tuple[ErrorDetail, ...]:
    """入h,id->發UNLOAD取diags->回tuple"""
    if handle.is_stopped or handle.channel.is_closed:
        return ()
    out = handle.channel.call(
        DataclassCodec.encode_envelope(WorkerCommandEnvelope(action=WorkerCommandKind.UNLOAD_MODULES, modules=(mod_id,))),
        timeout_ms=max(200, int(timeout_sec * 1000)),
        trusted_payload=True,
    )
    if out.transport_lost:
        if out.was_accepted:
            return (ErrorDetail(ErrorCode.TEARDOWN_ERROR, f"Worker lost transport while unloading '{mod_id}'.", source_task=str(mod_id)),)
        return ()
    if out.error_code is not None:
        return (ErrorDetail(ErrorCode.TEARDOWN_ERROR, out.error_message or out.error_code.value, source_task=str(mod_id)),)
    if out.result_payload is None:
        return ()
    try:
        return DataclassCodec.decode_envelope(WorkerUnloadReply, out.result_payload).teardown_diagnostics
    except (YscbError, KeyError, TypeError, ValueError):
        return ()


def _decode_stop_diagnostics(reply: Optional[JsonObject]) -> tuple[ErrorDetail, ...]:
    """入r->解StopAck diags->回tuple"""
    if not isinstance(reply, dict):
        return ()
    try:
        return DataclassCodec.decode(WorkerStopAck, reply).teardown_diagnostics
    except (YscbError, KeyError, TypeError, ValueError):
        return ()


def _fingerprint_tier1_descriptor_files(desc: ModuleDescriptor) -> str:
    """入d->雜湊venv與源碼->回str"""
    h = hashlib.sha256()
    if desc.venv_python is not None:
        try:
            vp_st = os.lstat(desc.venv_python.path)
            h.update(f"vp:{vp_st.st_mtime_ns}:{vp_st.st_size}\n".encode("utf-8"))
        except OSError:
            pass
    root_s = str(desc.module_dir)
    if has_symlink_raw_path(root_s) or is_symlink_or_reparse(root_s):
        return h.hexdigest()
    file_hashes: list[tuple[str, str]] = []
    for _cur_dir, entries in walk_nonsymlink_dir_tree(root_s, ignored_dir_prefixes=(".", "__pycache__")):
        for ent in entries:
            if ent.name.startswith(".") or ent.name in ("__pycache__", ".git", ".venv") or ent.is_symlink() or is_symlink_or_reparse(ent.path):
                continue
            if not (ent.name == "manifest.json" or ent.name.endswith((".py", ".json", ".so", ".pyd", ".dll", ".dylib"))):
                continue
            try:
                if not ent.is_file(follow_symlinks=False):
                    continue
                digest = hash_nofollow_regular_sha256(ent.path)
                if not digest:
                    continue
                rel_name = os.path.relpath(ent.path, root_s).replace("\\", "/")
                file_hashes.append((rel_name, digest))
            except (OSError, ValueError, YscbError):
                continue
    for rel_name, digest in sorted(file_hashes):
        h.update(f"f:{rel_name}:{digest}\n".encode("utf-8"))
    return h.hexdigest()


def _fingerprint_module_sdk_files(mod_dir: HostPath) -> str:
    """入模組目錄->雜湊sdk.py與sdk/下無連結py檔->回str"""
    h = hashlib.sha256()
    root_s = str(mod_dir)
    if has_symlink_raw_path(root_s) or is_symlink_or_reparse(root_s):
        return h.hexdigest()
    file_hashes: list[tuple[str, str]] = []
    sdk_file = mod_dir.path / "sdk.py"
    if sdk_file.is_file() and is_contained_nonsymlink_path(mod_dir.path, sdk_file):
        try:
            digest = hash_nofollow_regular_sha256(str(sdk_file))
            if digest:
                file_hashes.append(("sdk.py", digest))
        except (OSError, ValueError, YscbError):
            pass
    sdk_dir = mod_dir.path / "sdk"
    if sdk_dir.is_dir() and is_contained_nonsymlink_path(mod_dir.path, sdk_dir, is_dir=True):
        for _cur_dir, entries in walk_nonsymlink_dir_tree(str(sdk_dir), ignored_dir_prefixes=(".", "__pycache__")):
            for ent in entries:
                if ent.name.startswith(".") or ent.name == "__pycache__" or ent.is_symlink() or is_symlink_or_reparse(ent.path):
                    continue
                if not ent.name.endswith(".py"):
                    continue
                try:
                    if not ent.is_file(follow_symlinks=False):
                        continue
                    digest = hash_nofollow_regular_sha256(ent.path)
                    if not digest:
                        continue
                    rel_name = os.path.relpath(ent.path, root_s).replace("\\", "/")
                    file_hashes.append((rel_name, digest))
                except (OSError, ValueError, YscbError):
                    continue
    for rel_name, digest in sorted(file_hashes):
        h.update(f"sdk:{rel_name}:{digest}\n".encode("utf-8"))
    return h.hexdigest()


def _collect_upstream_sdk_entries(
    descs: Sequence[ModuleDescriptor],
    sdk_catalog: Sequence[ModuleSdkCatalogEntry],
) -> list[ModuleSdkCatalogEntry]:
    """入ds與SDK目錄->BFS展開所有上游直接與遞移依賴條目->回排序list"""
    if not sdk_catalog:
        return []
    cat_by_id = {entry.module_id: entry for entry in sdk_catalog}
    visited: set[ModuleId] = set()
    queue: deque[ModuleId] = deque()
    for d in descs:
        for dep in d.direct_dependencies:
            if dep not in visited:
                visited.add(dep)
                queue.append(dep)
    out: list[ModuleSdkCatalogEntry] = []
    while queue:
        cur_id = queue.popleft()
        entry = cat_by_id.get(cur_id)
        if entry is None:
            continue
        out.append(entry)
        for sub_dep in entry.direct_dependencies:
            if sub_dep not in visited:
                visited.add(sub_dep)
                queue.append(sub_dep)
    return out


def _compute_group_meta_fingerprint(
    descs: Sequence[ModuleDescriptor],
    sdk_catalog: Sequence[ModuleSdkCatalogEntry] = (),
) -> str:
    """入ds與SDK目錄->純記憶體彙算群組與上游SDK元資料指紋(零磁碟I/O)->回str"""
    items = sorted(
        [
            str(d.module_id), d.module_dir.comparison_key, d.entry_file, d.venv_group or "",
            d.venv_python.comparison_key if d.venv_python is not None else "",
            d.eager_warmup, [DataclassCodec.encode_object(t) for t in d.declared_tasks],
            [str(dep) for dep in d.direct_dependencies],
        ]
        for d in descs
    )
    upstream_entries = _collect_upstream_sdk_entries(descs, sdk_catalog)
    if upstream_entries:
        upstream_items = sorted(
            [
                str(entry.module_id),
                entry.module_dir.comparison_key,
                [str(sub_dep) for sub_dep in entry.direct_dependencies],
            ]
            for entry in upstream_entries
        )
        return DataclassCodec.canonical_hash([items, upstream_items])
    return DataclassCodec.canonical_hash(items)


def _compute_group_desc_fingerprint(
    descs: Sequence[ModuleDescriptor],
    sdk_catalog: Sequence[ModuleSdkCatalogEntry] = (),
) -> str:
    """入ds與SDK目錄->排序彙算群組與上游SDK指紋->回str"""
    items = sorted(
        [
            str(d.module_id), d.module_dir.comparison_key, d.entry_file, d.venv_group or "",
            d.venv_python.comparison_key if d.venv_python is not None else "",
            d.eager_warmup, [DataclassCodec.encode_object(t) for t in d.declared_tasks],
            [str(dep) for dep in d.direct_dependencies],
            _fingerprint_tier1_descriptor_files(d),
        ]
        for d in descs
    )
    upstream_entries = _collect_upstream_sdk_entries(descs, sdk_catalog)
    if upstream_entries:
        upstream_items = sorted(
            [
                str(entry.module_id),
                entry.module_dir.comparison_key,
                [str(sub_dep) for sub_dep in entry.direct_dependencies],
                _fingerprint_module_sdk_files(entry.module_dir),
            ]
            for entry in upstream_entries
        )
        return DataclassCodec.canonical_hash([items, upstream_items])
    return DataclassCodec.canonical_hash(items)


def _accept_authenticated_worker_channel(
    listen_sock: socket.socket, proc_tree: ManagedProcessTree, handle: _ActiveWorkerHandle,
    group_key: str, auth_token: str, boot_id: str, workspace_root: HostPath, guard: DeadlineGuard,
) -> MultiplexedChannel:
    """入s,p->accept驗交握->回Ch/拋Err"""
    listen_sock.settimeout(0.05)
    boot_deadline = time.monotonic() + 8.0
    while time.monotonic() < boot_deadline:
        if guard.cancel_token is not None:
            guard.cancel_token.raise_if_cancelled()
        if guard.deadline is not None and time.monotonic() >= guard.deadline:
            raise YscbError(ErrorCode.TASK_TIMEOUT, f"Timed out waiting for Tier 1 worker {group_key!r} startup.")
        rc = proc_tree.poll()
        if rc is not None:
            raise YscbError(ErrorCode.WORKER_CRASHED, f"Tier 1 worker {group_key!r} exited during startup with code {rc}.")
        try:
            conn, _addr = listen_sock.accept()
        except socket.timeout:
            continue
        rem_cap = min(boot_deadline - time.monotonic(), (guard.deadline - time.monotonic()) if guard.deadline is not None else 0.5)
        conn.settimeout(max(0.05, min(0.5, rem_cap)))
        ch = accept_worker_handshake(
            conn, expected_auth_token=auth_token, boot_id=boot_id, handler=handle, expected_workspace_root=workspace_root,
        )
        if ch is not None:
            return ch
    raise YscbError(ErrorCode.WORKER_CRASHED, f"Tier 1 worker {group_key!r} timed out connecting.")


@dataclass(frozen=True, slots=True)
class _WorkerSpawnOpts:
    """衍生選項;Post-init:frozen"""
    group_key: str
    is_hot: bool = True
    inherit_tty: bool = False
    on_module_init: Optional[Callable[[_ActiveWorkerHandle, ModuleId], None]] = None
    host_dir: Optional[HostPath] = None
    bound_dialect: Optional[BoundLocaleDialect] = None
    env_lease_acquire: Optional[EnvLeaseAcquireFn] = None
    daemon_boot_id: str = ""
    flight_log_config: Optional[JsonObject] = None
    cache_dir: Optional[HostPath] = None
    sdk_catalog: tuple[ModuleSdkCatalogEntry, ...] = ()


_STRIPPED_WORKER_PYTHON_ENV_UPPER: frozenset[str] = frozenset(
    k.upper() for k in (*PYTHON_LAUNCHER_HIJACK_ENV_KEYS, "PYTHONHOME", "VIRTUAL_ENV", "PYTHONUSERBASE")
)
_FALSY_ENV_TOKENS: frozenset[str] = frozenset({"", "0", "false", "no", "off"})


_WORKER_ANTIGRAVITY_ENV_KEYS: frozenset[str] = frozenset({
    "ANTIGRAVITY_AGENT",
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_TRAJECTORY_ID",
    "ANTIGRAVITY_SESSION",
    "AGY_AGENT",
    "AGY_SESSION",
})
_WORKER_CLAUDE_ENV_KEYS: frozenset[str] = frozenset({
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_SSE_PORT",
})
_WORKER_CODEX_ENV_KEYS: frozenset[str] = frozenset({
    "CODEX_SANDBOX",
    "CODEX_THREAD_ID",
    "CODEX_CI",
})
_WORKER_GEMINI_ENV_KEYS: frozenset[str] = frozenset({"GEMINI_CLI"})
_WORKER_CURSOR_ENV_KEYS: frozenset[str] = frozenset({"CURSOR_AGENT"})
_WORKER_SUPPRESS_DIALECT_MODES: frozenset[str] = frozenset({"non_tty", "noninteractive"})
_WORKER_EXPLICIT_MODE_RANK: Final[Mapping[str, int]] = MappingProxyType({
    "agent": 5,
    "ai_agent": 5,
    "ci": 4,
    "ci_pipeline": 4,
    "__unknown__": 3,
    "non_tty": 2,
    "noninteractive": 2,
    "human": 1,
    "human_tty": 1,
})


def _resolve_worker_explicit_caller_mode(env_map: dict[str, str]) -> str:
    """入env->依嚴格度排名解析YSCB_CALLER_MODE（精確非空鍵優先鎖定）->回str"""
    exact_raw = env_map.get("YSCB_CALLER_MODE")
    if isinstance(exact_raw, str):
        exact_tok = exact_raw.strip().lower().replace("-", "_")
        if exact_tok:
            return exact_tok if exact_tok in _WORKER_EXPLICIT_MODE_RANK else "__unknown__"
    best_tok = ""
    best_rank = 0
    for k, v in env_map.items():
        if k.upper() == "YSCB_CALLER_MODE":
            raw_cand = v.strip().lower().replace("-", "_")
            if not raw_cand:
                continue
            cand = raw_cand if raw_cand in _WORKER_EXPLICIT_MODE_RANK else "__unknown__"
            rank = _WORKER_EXPLICIT_MODE_RANK.get(cand, 0)
            if rank > best_rank:
                best_rank = rank
                best_tok = cand
    return best_tok


def _infer_env_host_dialect(env_map: dict[str, str]) -> Optional[str]:
    """入env->推宿主方言->回str|None"""
    if _resolve_worker_explicit_caller_mode(env_map) in _WORKER_SUPPRESS_DIALECT_MODES:
        return None
    upper_keys = {
        k.upper(): v.strip()
        for k, v in env_map.items()
        if v.strip().lower() not in _FALSY_ENV_TOKENS
    }
    if any(k in upper_keys for k in _WORKER_ANTIGRAVITY_ENV_KEYS):
        return "nouns-antigravity"
    if any(k in upper_keys for k in _WORKER_CLAUDE_ENV_KEYS):
        return "nouns-claude"
    if any(k in upper_keys for k in _WORKER_CODEX_ENV_KEYS):
        return "nouns-codex"
    if any(k in upper_keys for k in _WORKER_GEMINI_ENV_KEYS):
        return "nouns-gemini"
    if any(k in upper_keys for k in _WORKER_CURSOR_ENV_KEYS):
        return "nouns-cursor"
    return None


def _strip_env_key_ci(env_map: dict[str, str], target_key: str) -> None:
    """入env,k->大小寫刪鍵->回None"""
    target_up = target_key.upper()
    for existing_k in [k for k in env_map if k.upper() == target_up]:
        env_map.pop(existing_k, None)


_DEFAULT_WORKER_THREAD_CAPS: Final[tuple[tuple[str, str], ...]] = (
    ("OMP_NUM_THREADS", "1"),
    ("OPENBLAS_NUM_THREADS", "1"),
    ("MKL_NUM_THREADS", "1"),
    ("NUMEXPR_NUM_THREADS", "1"),
    ("ORT_INTRA_OP_NUM_THREADS", "2"),
    ("ORT_INTER_OP_NUM_THREADS", "1"),
    ("RAYON_NUM_THREADS", "2"),
    ("TOKENIZERS_PARALLELISM", "false"),
)


def _apply_default_worker_thread_caps(env_map: dict[str, str]) -> None:
    """Apply conservative thread-pool defaults unless explicitly set by host/caller."""
    existing_up = {k.upper() for k in env_map}
    for cap_k, cap_v in _DEFAULT_WORKER_THREAD_CAPS:
        if cap_k not in existing_up:
            env_map[cap_k] = cap_v


def _build_worker_subproc_env(auth_token: str, workspace_root: HostPath, opts: _WorkerSpawnOpts) -> dict[str, str]:
    """入tok,o->建淨化env->回dict"""
    raw_host_env = dict(os.environ)
    env = build_isolated_python_env(include_toolchain_env=True)
    for pub_k, pub_v in sanitize_caller_env(raw_host_env).items():
        _strip_env_key_ci(env, pub_k)
        env[pub_k] = pub_v
    for fl_k, fl_v in read_flight_log_env().items():
        _strip_env_key_ci(env, fl_k)
        env[fl_k] = fl_v
    for reserved_k in (*_STRIPPED_WORKER_PYTHON_ENV_UPPER, "PYTHONPATH", WORKER_AUTH_ENV_KEY, HOST_DIALECT_ENV_KEY):
        _strip_env_key_ci(env, reserved_k)
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONPATH"] = str(HostPath(__file__).path.parents[3])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if sys.flags.optimize > 0:
        env["PYTHONOPTIMIZE"] = str(sys.flags.optimize)
    _apply_default_worker_thread_caps(env)
    env[WORKER_AUTH_ENV_KEY] = auth_token
    if opts.is_hot:
        return env
    bd = opts.bound_dialect
    if bd is not None:
        if not bd.is_daemon_host and bd.dialect is not None:
            env[HOST_DIALECT_ENV_KEY] = bd.dialect
        if bd.is_daemon_host or not bd.inherit_host_env_locale or bd.raw_env_locale_override is not None:
            _strip_env_key_ci(env, "YSCB_LOCALE")
            if bd.raw_env_locale_override:
                env["YSCB_LOCALE"] = bd.raw_env_locale_override
        return env
    explicit_dial = resolve_explicit_workspace_host_dialect(workspace_root)
    if explicit_dial is not None:
        env[HOST_DIALECT_ENV_KEY] = explicit_dial
        return env
    cold_state = lookup_cold_workspace_dialect_state(workspace_root)
    if cold_state.has_active_kernel:
        if cold_state.dialect is not None:
            env[HOST_DIALECT_ENV_KEY] = cold_state.dialect
        return env
    inferred_dialect = _infer_env_host_dialect(raw_host_env)
    if inferred_dialect is not None:
        env[HOST_DIALECT_ENV_KEY] = inferred_dialect
    return env


def _spawn_connected_worker(
    *, workspace_root: HostPath, descriptors: Sequence[ModuleDescriptor],
    master_callback_handler: InboundCallHandler, opts: _WorkerSpawnOpts, guard: DeadlineGuard,
) -> _ActiveWorkerHandle:
    """入ds->建0o600檔交握->回H/拋Err"""
    group_key = opts.group_key
    py_paths = {require_non_none(d.venv_python) for d in descriptors}
    if len(py_paths) != 1:
        raise YscbError(ErrorCode.MODULE_DEGRADED, f"Conflicting venv_python interpreters in Tier 1 group '{group_key}'.")
    venv_python = next(iter(py_paths))
    env_lease_release: Optional[Callable[[], None]] = None
    listen_sock: Optional[socket.socket] = None
    proc_tree: Optional[ManagedProcessTree] = None
    channel: Optional[MultiplexedChannel] = None
    handle: Optional[_ActiveWorkerHandle] = None
    boot_cfg_file: Optional[Path] = None
    try:
        with resolve_active_profiler().scope_relative("WorkerSpawn", group_key):
            if opts.env_lease_acquire is not None:
                env_lease_release = opts.env_lease_acquire(venv_python)
            listen_sock = bind_loopback_ephemeral(backlog=16)
            port = int(listen_sock.getsockname()[1])
            boot_id, auth_token = uuid.uuid4().hex, uuid.uuid4().hex
            mods = tuple(
                ModuleDescriptor(
                    module_id=d.module_id,
                    module_dir=d.module_dir,
                    entry_file=d.entry_file,
                    eager_warmup=d.eager_warmup,
                    declared_tasks=d.declared_tasks,
                    direct_dependencies=d.direct_dependencies,
                )
                for d in descriptors
            )
            cfg_arg = json.dumps(
                DataclassCodec.encode_object(
                    WorkerBootstrapConfig(
                        "127.0.0.1",
                        port,
                        boot_id,
                        workspace_root,
                        mods,
                        opts.is_hot,
                        opts.host_dir,
                        opts.daemon_boot_id,
                        opts.flight_log_config,
                        opts.cache_dir,
                        opts.sdk_catalog,
                    )
                ),
                separators=(",", ":"),
                ensure_ascii=False,
            )
            boot_dir_hp = (
                opts.cache_dir
                if opts.cache_dir is not None
                else resolve_contained_subpath(workspace_root, DEFAULT_CACHE_DIRNAME)
            )
            if has_symlink_raw_path(str(boot_dir_hp)) or is_symlink_or_reparse(str(boot_dir_hp)):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Worker bootstrap cache path contains symlink: {boot_dir_hp}")
            boot_dir_hp.path.mkdir(parents=True, exist_ok=True)
            if has_symlink_raw_path(str(boot_dir_hp)) or is_symlink_or_reparse(str(boot_dir_hp)):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Worker bootstrap cache path contains symlink: {boot_dir_hp}")
            if opts.cache_dir is None and not is_contained_nonsymlink_path(workspace_root.path, boot_dir_hp.path, is_dir=True):
                raise YscbError(ErrorCode.SECURITY_GATED, f"Worker bootstrap cache directory escaped workspace: {boot_dir_hp}")
            cand_boot_file = boot_dir_hp.path / f".wboot_{boot_id}.json"
            open_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | (os.O_BINARY if os.name == "nt" else os.O_NOFOLLOW)
            boot_fd: Optional[int] = os.open(str(cand_boot_file), open_flags, 0o600)
            boot_cfg_file = cand_boot_file
            try:
                bf = os.fdopen(boot_fd, "wb")
                boot_fd = None
                with bf:
                    bf.write(cfg_arg.encode("utf-8"))
            except BaseException:
                if boot_fd is not None:
                    try:
                        os.close(boot_fd)
                    except OSError:
                        pass
                raise
            boot_entry_code = "from core.execution.runtime.worker_entry import worker_main; raise SystemExit(worker_main())"
            argv = [str(venv_python), "-c", boot_entry_code, f"--boot-file={boot_cfg_file}"]
            try:
                proc_tree = ManagedProcessTree(
                    argv,
                    cwd=workspace_root,
                    env=_build_worker_subproc_env(auth_token, workspace_root, opts),
                    inherit_tty=opts.inherit_tty,
                    pipe_stdin=False,
                )
            except OSError as exc:
                venv_str = str(venv_python)
                if ".yscb_unready_tier1_" in venv_str:
                    first_mod = descriptors[0].module_id.value if descriptors else group_key
                    raise YscbError(
                        ErrorCode.WORKER_CRASHED,
                        f"Tier 1 virtual environment for '{group_key}' is not ready ({venv_python}). "
                        f"Run 'yscb env repair {first_mod}' to build or repair it.",
                        remediation=f"Run 'yscb env repair {first_mod}' to build or repair the Tier 1 virtual environment.",
                    ) from exc
                raise YscbError(
                    ErrorCode.WORKER_CRASHED,
                    f"Failed to spawn Tier 1 worker '{group_key}' ({venv_python}): {safe_exception_summary(exc)}",
                ) from exc
            handle = _ActiveWorkerHandle(
                proc_tree,
                group_key,
                master_callback_handler,
                opts.on_module_init,
                venv_python=venv_python,
                env_lease_release=env_lease_release,
            )
            env_lease_release = None
            channel = _accept_authenticated_worker_channel(listen_sock, proc_tree, handle, group_key, auth_token, boot_id, workspace_root, guard)
            handle.bind_channel(channel)
            handle.boot_fingerprint = _compute_group_desc_fingerprint(descriptors, opts.sdk_catalog)
            handle.boot_meta_key = _compute_group_meta_fingerprint(descriptors, opts.sdk_catalog)
            handle.bound_modules = frozenset(d.module_id for d in descriptors)
            return handle
    except BaseException:
        if handle is not None:
            handle.kill_immediately()
        else:
            if channel is not None:
                channel.close()
            if proc_tree is not None:
                proc_tree.kill_tree_now()
            if env_lease_release is not None:
                invoke_observer_safely(env_lease_release)
        raise
    finally:
        if boot_cfg_file is not None:
            try:
                boot_cfg_file.unlink(missing_ok=True)
            except OSError:
                pass
        if listen_sock is not None:
            try:
                listen_sock.close()
            except OSError:
                pass


def _annotate_transport_lost_outcome(handle: _ActiveWorkerHandle, outcome: RemoteCallOutcome) -> RemoteCallOutcome:
    """入Worker句柄與RemoteCallOutcome -> 若transport_lost且子進程已死則補上exit code與訊號名(如SIGBUS) -> 回強化後Outcome。"""
    if not outcome.transport_lost:
        return outcome
    rc = handle.proc_tree.poll()
    if rc is None:
        # Why: 子進程因 SIGBUS/SIGSEGV 崩潰關閉 socket 時，kernel 回收 exit status 可能晚數毫秒。
        for _ in range(5):
            time.sleep(0.01)
            rc = handle.proc_tree.poll()
            if rc is not None:
                break
    if rc is None:
        return outcome
    sig_label = ""
    if rc < 0:
        try:
            sig_label = f" / {signal.Signals(-rc).name}"
        except ValueError:
            sig_label = ""
    base_msg = (outcome.error_message or "Peer socket closed before CALL_RESULT.").rstrip(".")
    return RemoteCallOutcome(
        was_accepted=outcome.was_accepted,
        transport_lost=outcome.transport_lost,
        rejected_before_accept=outcome.rejected_before_accept,
        error_code=outcome.error_code,
        error_message=f"{base_msg} (worker exited with code {rc}{sig_label}).",
        result_payload=outcome.result_payload,
    )


def _execute_rpc_call_with_watchdog(
    handle: _ActiveWorkerHandle, wire_payload: JsonObject, spec: WorkerCallSpec,
    effective_timeout_ms: Optional[int], on_uncoop_abort: Callable[[], None],
) -> RemoteCallOutcome:
    """入h,spec->看門狗跑RPC->回Out"""
    ph, srid = spec.priority_handle, spec.command.step_run_id
    if ph is not None and srid and spec.command.priority != ExecutionPriority.FOREGROUND:
        def _push_elevate(_p: ExecutionPriority) -> None:
            if not handle.channel.is_closed:
                handle.channel.post_control(FrameKind.CONTROL_REQUEST, DataclassCodec.encode_object(WorkerElevateControl(action=WorkerControlAction.ELEVATE_STEP, step_run_id=srid)))
        unreg_prio = ph.register_listener(_push_elevate)
    else:
        unreg_prio = lambda: None
    dyn_fn = spec.deadline_fn
    if dyn_fn is None:
        try:
            outcome = handle.channel.call(
                wire_payload, on_progress=spec.on_progress, cancel_token=spec.cancel_token,
                timeout_ms=effective_timeout_ms, cancel_grace_ms=max(100, spec.grace_ms),
                trusted_payload=True,
            )
            if outcome.transport_lost:
                outcome = _annotate_transport_lost_outcome(handle, outcome)
            uncoop = spec.cancel_token is not None and spec.cancel_token.is_cancelled and outcome.result_payload is None
            if outcome.error_code == ErrorCode.TASK_TIMEOUT or outcome.transport_lost or uncoop:
                on_uncoop_abort()
            return outcome
        finally:
            unreg_prio()

    call_cancel, detach_call_cancel = CancellationToken.combine(
        *((spec.cancel_token,) if spec.cancel_token is not None else ())
    )
    call_done = threading.Event()
    dyn_timed_out = False

    def _dyn_watchdog() -> None:
        nonlocal dyn_timed_out
        while not call_done.is_set() and not call_cancel.is_cancelled:
            cur_dl = dyn_fn()
            if cur_dl is None:
                call_done.wait(timeout=0.05)
                continue
            rem = cur_dl - time.monotonic()
            if rem <= 0.0:
                re_dl = dyn_fn()
                if re_dl is not None and time.monotonic() >= re_dl:
                    dyn_timed_out = True
                    call_cancel.cancel(reason="Tier 1 dynamic deadline expired")
                    return
                continue
            call_done.wait(timeout=min(MAX_SAFE_WAIT_SEC, max(0.005, rem)))

    threading.Thread(target=_dyn_watchdog, name="yscb-t1-dyn-wd", daemon=True).start()
    try:
        outcome = handle.channel.call(
            wire_payload, on_progress=spec.on_progress, cancel_token=call_cancel,
            timeout_ms=None, cancel_grace_ms=max(100, spec.grace_ms),
            trusted_payload=True,
        )
        caller_cancelled = spec.cancel_token is not None and spec.cancel_token.is_cancelled
        if dyn_timed_out and not caller_cancelled and outcome.result_payload is None:
            on_uncoop_abort()
            return RemoteCallOutcome(
                was_accepted=outcome.was_accepted,
                error_code=ErrorCode.TASK_TIMEOUT,
                error_message="Tier 1 step timed out.",
            )
        if outcome.transport_lost:
            outcome = _annotate_transport_lost_outcome(handle, outcome)
        uncoop = caller_cancelled and outcome.result_payload is None
        if outcome.error_code == ErrorCode.TASK_TIMEOUT or outcome.transport_lost or uncoop:
            on_uncoop_abort()
        return outcome
    finally:
        call_done.set()
        detach_call_cancel()
        unreg_prio()


def _abort_warmup_if_caller_stopped(handle: _ActiveWorkerHandle, out: RemoteCallOutcome, guard: DeadlineGuard) -> None:
    """入h,g->取消逾時強殺->回None/拋Err"""
    if guard.cancel_token is not None and guard.cancel_token.is_cancelled:
        handle.kill_immediately()
        guard.cancel_token.raise_if_cancelled()
    if out.error_code in (ErrorCode.TASK_CANCELLED, ErrorCode.TASK_PREEMPTED):
        handle.kill_immediately()
        raise YscbError(out.error_code, out.error_message or "Tier 1 warmup cancelled.")
    if guard.deadline is not None and (time.monotonic() >= guard.deadline or out.error_code == ErrorCode.TASK_TIMEOUT):
        handle.kill_immediately()
        raise YscbError(ErrorCode.TASK_TIMEOUT, "Timed out during Tier 1 worker auto-warmup.")


@dataclass(slots=True)
class _GroupBootFlight:
    """單一Tier1群組並發啟動與預熱單飛協調槽；持done_event與取消權杖供同群組等待者合流。"""
    target_fp: str
    boot_tree_id: str = ""
    warming_handle: Optional[_ActiveWorkerHandle] = None
    cancel_token: CancellationToken = field(default_factory=CancellationToken)
    done_event: threading.Event = field(default_factory=threading.Event)
    error: Optional[BaseException] = None
    thread: Optional[threading.Thread] = None


def _filter_non_degraded_eager(
    descriptors: Sequence[ModuleDescriptor],
    is_degraded: Optional[Callable[[ModuleId], bool]],
    is_quiesced: Optional[Callable[[ModuleId], bool]],
) -> tuple[ModuleId, ...]:
    """入描述子序列與降級/靜默探針 -> 篩出未降級且未靜默之模組ID供啟動期預熱 -> 回ModuleId元組。"""
    return tuple(
        d.module_id for d in descriptors
        if d.eager_warmup and (is_degraded is None or not is_degraded(d.module_id)) and (is_quiesced is None or not is_quiesced(d.module_id))
    )


@dataclass(frozen=True, slots=True)
class PoolHostCallbacks:
    """宿主注入HotWorkerPool之預熱回報、崩潰降級、重載靜默查詢與環境租約回呼凍結束（frozen/slots）。"""

    on_warmup_reply: Optional[Callable[[Sequence[ModuleId], WorkerWarmupReply], None]] = None
    on_module_crashed: Optional[Callable[[ModuleId, ErrorDetail], None]] = None
    is_module_degraded: Optional[Callable[[ModuleId], bool]] = None
    is_module_quiesced: Optional[Callable[[ModuleId], bool]] = None
    is_group_reloading: Optional[Callable[[Sequence[ModuleDescriptor]], bool]] = None
    resolve_group_descriptors: Optional[Callable[[str, Sequence[ModuleDescriptor]], Sequence[ModuleDescriptor]]] = None
    on_teardown_diagnostics: Optional[Callable[[Sequence[ErrorDetail]], None]] = None
    env_lease_acquire: Optional[EnvLeaseAcquireFn] = None
    env_touch_used: Optional[EnvTouchUsedFn] = None
    resolve_sdk_catalog: Optional[Callable[[], tuple[ModuleSdkCatalogEntry, ...]]] = None


def _invoke_worker_handle_with_taint(
    handle: _ActiveWorkerHandle, wire_payload: JsonObject, spec: WorkerCallSpec,
    timeout_ms: Optional[int], on_detach: Callable[[], None], *, drain_wait_sec: float,
) -> tuple[RemoteCallOutcome, Optional[threading.Event]]:
    """入Worker句柄、負載與WorkerCallSpec -> 進場計數執行看門狗RPC，遇取消或逾時標記TAINTED排空淘汰 -> 回(結果, 停止事件)。"""
    tainted_lock, tainted_by_call = threading.Lock(), False

    def _on_abort() -> None:
        nonlocal tainted_by_call
        with tainted_lock:
            if tainted_by_call:
                return
            tainted_by_call = True
        on_detach()
        handle.mark_tainted_call(spec.turn_id, spec.call_tree_id)
        handle.terminate_when_healthy_drained(max_wait_sec=drain_wait_sec)

    try:
        prof = resolve_active_profiler()
        step_lbl = str(spec.command.task_id) if spec.command.task_id is not None else spec.command.action.value
        with prof.scope_relative("WorkerStep", step_lbl):
            out = _execute_rpc_call_with_watchdog(handle, wire_payload, spec, timeout_ms, _on_abort)
            if (
                spec.command.action == WorkerCommandKind.RUN_STEP
                and out.error_code is None
                and not out.transport_lost
                and out.result_payload is not None
            ):
                child_tree = decode_profiler_snapshot(out.result_payload.get("profiler_tree"))
                if child_tree is not None:
                    prof.merge_subtree(child_tree)
        with tainted_lock:
            was_tainted = tainted_by_call
        return (out, (None if handle.is_stopped else handle.stopped_event) if was_tainted else None)
    finally:
        with tainted_lock:
            already = tainted_by_call
        if not already:
            handle.exit_healthy_call(spec.turn_id, spec.call_tree_id)


_GROUP_WARMUP_TIMEOUT_MS: int = 15000
_WARMUP_CANCEL_GRACE_MS: int = 200


def _notify_handle_env_touched(touch_fn: Optional[EnvTouchUsedFn], handle: _ActiveWorkerHandle) -> None:
    """入選配時戳回呼與Worker句柄 -> 若具venv_python則以invoke_observer_safely安全刷環境時戳 -> 回None。"""
    if touch_fn is not None and handle.venv_python is not None:
        vp = handle.venv_python
        invoke_observer_safely(lambda: touch_fn(vp))


def tier1_group_key_for(desc: ModuleDescriptor) -> str:
    """入ModuleDescriptor -> 有共享venv_group回群組名，否則回'mod_<id>'獨立鍵（無I/O） -> 回群組鍵str。"""
    return desc.venv_group if desc.venv_group is not None else f"mod_{desc.module_id}"


@dataclass(frozen=True, slots=True)
class _WorkerMemoryTelemetry:
    """群組Worker記憶體健康遙測快照。"""

    rss_mb: float
    baseline_rss_mb: float
    peak_rss_mb: float
    recycle_count: int
    last_recycle_reason: Optional[str]


class _GroupMemoryHealthMonitor:
    """單一Tier1群組之常駐Worker三維度記憶體健康評估器；採中位數基線校準與60s冷卻防震盪。"""

    MIN_BASELINE_FLOOR_MB: Final[float] = 256.0
    CALIBRATION_SAMPLES: Final[int] = 3
    RATCHET_STEP_MB: Final[float] = 64.0
    RATCHET_WINDOWS_REQUIRED: Final[int] = 5
    RECYCLE_COOLDOWN_SEC: Final[float] = 60.0

    def __init__(self) -> None:
        """無參->初始化群組記憶體遙測與校準鎖->回None"""
        self._lock = threading.Lock()
        self._baseline_rss_mb: float = 0.0
        self._current_rss_mb: float = 0.0
        self._peak_rss_mb: float = 0.0
        self._consecutive_growth_windows: int = 0
        self._recycle_count: int = 0
        self._last_recycle_reason: Optional[str] = None
        self._last_recycle_time: Optional[float] = None
        self._calibration_samples: list[float] = []
        self._last_idle_sample_mb: float = 0.0

    @property
    def effective_baseline_mb(self) -> float:
        """無參->取含256MB下限之有效基線MB->回float"""
        with self._lock:
            return max(self._baseline_rss_mb, self.MIN_BASELINE_FLOOR_MB)

    def reset_for_new_worker(self, initial_rss_mb: float = 0.0) -> None:
        """入新Worker初始RSS(MB)->重置基線與棘輪計數並保留累積回收遙測->回None"""
        with self._lock:
            self._calibration_samples.clear()
            self._consecutive_growth_windows = 0
            self._last_idle_sample_mb = 0.0
            val = max(0.0, float(initial_rss_mb))
            self._current_rss_mb = val
            self._peak_rss_mb = val
            if val > 0.0:
                self._calibration_samples.append(val)
                self._baseline_rss_mb = max(val, self.MIN_BASELINE_FLOOR_MB)
                self._last_idle_sample_mb = val
            else:
                self._baseline_rss_mb = 0.0

    def record_sample(self, rss_mb: float, *, is_idle: bool = False) -> None:
        """入RSS(MB)與空閒旗標->更新即時/峰值RSS並於校準期計算中位數基線->回None"""
        if rss_mb <= 0.0:
            return
        val = float(rss_mb)
        with self._lock:
            self._current_rss_mb = val
            if val > self._peak_rss_mb:
                self._peak_rss_mb = val
            if is_idle and len(self._calibration_samples) < self.CALIBRATION_SAMPLES:
                if not self._calibration_samples or val <= self._baseline_rss_mb:
                    self._calibration_samples.append(val)
                    sorted_s = sorted(self._calibration_samples)
                    med = sorted_s[len(sorted_s) // 2]
                    self._baseline_rss_mb = max(med, self.MIN_BASELINE_FLOOR_MB)
                if self._last_idle_sample_mb <= 0.0:
                    self._last_idle_sample_mb = val

    def evaluate(
        self,
        current_rss_mb: float,
        host_mem: Optional[HostMemorySnapshot] = None,
        *,
        is_idle: bool = True,
        now_sec: Optional[float] = None,
        commit_recycle: bool = False,
    ) -> tuple[bool, str]:
        """入空閒RSS與宿主記憶體快照->依三維度準則判定是否回收(可選即時提交遙測)->回(bool, reason)"""
        if current_rss_mb <= 0.0:
            return (False, "")
        val = float(current_rss_mb)
        self.record_sample(val, is_idle=is_idle)
        if not is_idle:
            return (False, "")
        now = time.monotonic() if now_sec is None else float(now_sec)
        with self._lock:
            if self._last_recycle_time is not None and (now - self._last_recycle_time) < self.RECYCLE_COOLDOWN_SEC:
                return (False, "")
            if self._baseline_rss_mb <= 0.0:
                self._baseline_rss_mb = max(val, self.MIN_BASELINE_FLOOR_MB)
            base = max(self._baseline_rss_mb, self.MIN_BASELINE_FLOOR_MB)
            if self._last_idle_sample_mb > 0.0:
                if (val - self._last_idle_sample_mb) >= self.RATCHET_STEP_MB:
                    self._consecutive_growth_windows += 1
                    self._last_idle_sample_mb = val
                elif val < self._last_idle_sample_mb:
                    self._consecutive_growth_windows = 0
                    self._last_idle_sample_mb = val
            else:
                self._last_idle_sample_mb = val
            expansion = val / base if base > 0.0 else 1.0
            delta_mb = val - base
            avail_ratio = (
                host_mem.available_ratio
                if (host_mem is not None and host_mem.total_kb > 0)
                else 1.0
            )
            reason = ""
            if expansion >= 3.5 and delta_mb >= 512.0:
                reason = (
                    f"Severe working-set bloat: RSS={val:.1f}MB "
                    f"(baseline={base:.1f}MB, expansion={expansion:.2f}x, delta=+{delta_mb:.1f}MB)"
                )
            elif avail_ratio < 0.15 and expansion >= 2.2 and delta_mb >= 256.0:
                reason = (
                    f"Host memory pressure ({avail_ratio * 100.0:.1f}% free) with worker bloat: "
                    f"RSS={val:.1f}MB (baseline={base:.1f}MB, expansion={expansion:.2f}x)"
                )
            elif (
                self._consecutive_growth_windows >= self.RATCHET_WINDOWS_REQUIRED
                and expansion >= 2.5
                and delta_mb >= 384.0
            ):
                reason = (
                    f"Sustained monotonic RSS ratcheting ({self._consecutive_growth_windows} windows): "
                    f"RSS={val:.1f}MB (baseline={base:.1f}MB, expansion={expansion:.2f}x)"
                )
            if reason and commit_recycle:
                self._recycle_count += 1
                self._last_recycle_reason = reason
                self._last_recycle_time = now
                self._consecutive_growth_windows = 0
            return (bool(reason), reason)

    def record_recycle(self, reason: str, *, now_sec: Optional[float] = None) -> None:
        """入回收原因->確認空閒摘除後遞增計數、記冷卻時戳並歸零棘輪視窗->回None"""
        now = time.monotonic() if now_sec is None else float(now_sec)
        with self._lock:
            self._recycle_count += 1
            self._last_recycle_reason = reason
            self._last_recycle_time = now
            self._consecutive_growth_windows = 0

    def snapshot_telemetry(self, *, live_rss_mb: float = 0.0) -> _WorkerMemoryTelemetry:
        """入選配即時RSS->更新樣本並回傳記憶體健康遙測快照->回_WorkerMemoryTelemetry"""
        if live_rss_mb > 0.0:
            self.record_sample(live_rss_mb, is_idle=False)
        with self._lock:
            eff_base = max(self._baseline_rss_mb, self.MIN_BASELINE_FLOOR_MB) if self._baseline_rss_mb > 0.0 else 0.0
            return _WorkerMemoryTelemetry(
                rss_mb=round(self._current_rss_mb, 1),
                baseline_rss_mb=round(eff_base, 1),
                peak_rss_mb=round(self._peak_rss_mb, 1),
                recycle_count=self._recycle_count,
                last_recycle_reason=self._last_recycle_reason,
            )


class HotWorkerPool:
    """常駐Tier1子進程群組池；以_state_cond與每群組鎖統籌單飛啟動、指紋輪替、崩潰隔離重試與優雅退役。"""

    def __init__(
        self, workspace_root: HostPath, master_callback_handler: InboundCallHandler, *,
        host_callbacks: PoolHostCallbacks = PoolHostCallbacks(), lifo_stack: Optional[LifoResourceStack] = None,
        host_dir: Optional[HostPath] = None, daemon_boot_id: str = "", flight_log_config: Optional[JsonObject] = None,
        cache_dir: Optional[HostPath] = None,
    ) -> None:
        """入倉根、反向RPC處理器、宿主回呼與LIFO堆疊 -> 初始化條件變數、群組表與退役表 -> 回None。"""
        self._workspace_root, self._callback_handler, self._lifo_stack = workspace_root, master_callback_handler, lifo_stack
        self._host_dir = host_dir
        self._daemon_boot_id = daemon_boot_id
        self._flight_log_config = flight_log_config
        self._cache_dir = cache_dir
        self._on_warmup_reply, self._on_module_crashed = host_callbacks.on_warmup_reply, host_callbacks.on_module_crashed
        self._is_module_degraded, self._is_module_quiesced = host_callbacks.is_module_degraded, host_callbacks.is_module_quiesced
        self._is_group_reloading, self._resolve_group_descs = host_callbacks.is_group_reloading, host_callbacks.resolve_group_descriptors
        self._on_teardown_diags = host_callbacks.on_teardown_diagnostics
        self._env_lease_acquire, self._env_touch_used = host_callbacks.env_lease_acquire, host_callbacks.env_touch_used
        self._resolve_sdk_catalog = host_callbacks.resolve_sdk_catalog
        self._state_cond = threading.Condition()
        self._gate_seq, self._closed, self._shutdown_grace_sec = 0, False, 1.0
        self._group_epochs: dict[str, int] = {}
        self._boot_flights: dict[str, _GroupBootFlight] = {}
        self._workers: dict[str, _ActiveWorkerHandle] = {}
        self._retiring_workers: dict[str, list[_ActiveWorkerHandle]] = {}
        self._deferred_retire_warmups: dict[str, tuple[tuple[ModuleDescriptor, ...], Optional[frozenset[ModuleId]]]] = {}
        self._mem_monitors: dict[str, _GroupMemoryHealthMonitor] = {}

    def _current_sdk_catalog(self) -> tuple[ModuleSdkCatalogEntry, ...]:
        """入self -> 透過宿主回呼取得全工作區公開SDK目錄快照 -> 回ModuleSdkCatalogEntry元組。"""
        return self._resolve_sdk_catalog() if self._resolve_sdk_catalog is not None else ()

    def update_observability(
        self,
        *,
        daemon_boot_id: str = "",
        flight_log_config: Optional[JsonObject] = None,
    ) -> None:
        """入daemon_boot_id與飛行日誌組態 -> 持_state_cond更新後續新衍生Worker之觀測注入設定 -> 回None。"""
        with self._state_cond:
            if daemon_boot_id:
                self._daemon_boot_id = daemon_boot_id
            if flight_log_config is not None:
                self._flight_log_config = flight_log_config

    def _register_spawned_worker_lifo(self, group_key: str, spawned: _ActiveWorkerHandle) -> None:
        """入群組鍵與新Worker句柄 -> 向容器LIFO堆疊註冊群組停機與已預熱模組反向卸載關閉器 -> 回None。"""
        if self._lifo_stack is None:
            return
        tag = f"tier1_pool.{group_key}"
        self._lifo_stack.pop_tagged_by_prefixes(frozenset({tag}))
        self._lifo_stack.push_diagnostic_closeable(tag, lambda: self._lifo_shutdown_handle(group_key, spawned))
        for mid in spawned.drain_warmed_lifo_order():
            self._push_module_lifo_closer(group_key, spawned, mid)

    def _push_module_lifo_closer(self, group_key: str, handle: _ActiveWorkerHandle, mod_id: ModuleId) -> None:
        """入群組鍵、句柄與ModuleId -> 將單一Tier1模組UNLOAD關閉器壓入容器LIFO堆疊 -> 回None。"""
        if self._lifo_stack is not None:
            self._lifo_stack.push_diagnostic_closeable(
                f"tier1_pool.{group_key}.{mod_id}",
                lambda m=mod_id, h=handle: _unload_module_on_handle(h, m, timeout_sec=self._shutdown_grace_sec),
            )

    def _claim_and_push_hot_lifo(self, group_key: str, handle: _ActiveWorkerHandle, mod_id: ModuleId) -> None:
        """入群組鍵、句柄與ModuleId -> 持_state_cond去重認領已提交句柄模組並壓入LIFO卸載棧 -> 回None。"""
        with self._state_cond:
            if handle.record_or_claim_lifo_module(mod_id, is_committed=(self._workers.get(group_key) is handle)):
                self._push_module_lifo_closer(group_key, handle, mod_id)

    def warmup_group(self, group_descriptors: Sequence[ModuleDescriptor], only_modules: Optional[frozenset[ModuleId]] = None) -> None:
        """入群組描述子與選配模組白名單 -> 單飛啟動群組Worker並對指定模組發送WARMUP同步降級狀態 -> 回None或拋錯。"""
        if not group_descriptors or self._closed or (self._is_module_quiesced is not None and any(self._is_module_quiesced(d.module_id) for d in group_descriptors)):
            return
        targets = tuple(
            d.module_id for d in group_descriptors
            if d.eager_warmup and (only_modules is None or d.module_id in only_modules)
            and (self._is_module_quiesced is None or not self._is_module_quiesced(d.module_id))
        )
        if not targets:
            return
        gkey = tier1_group_key_for(group_descriptors[0])
        with self._state_cond:
            if any(not h.is_stopped for h in self._live_retiring_locked(gkey)):
                self._deferred_retire_warmups[gkey] = (tuple(group_descriptors), only_modules)
                return
            self._deferred_retire_warmups.pop(gkey, None)
        guard = DeadlineGuard.from_timeout_ms(_GROUP_WARMUP_TIMEOUT_MS, None)
        warm_tree = resolve_active_call_tree_id() or f"t1boot-{uuid.uuid4().hex}"
        spec = WorkerCallSpec(
            group_descriptors=group_descriptors,
            command=WorkerCommandEnvelope(action=WorkerCommandKind.WARMUP, modules=targets, trace_id=warm_tree),
            timeout_ms=_GROUP_WARMUP_TIMEOUT_MS,
            call_tree_id=warm_tree,
        )
        try:
            with active_step_invocation_scope(None, warm_tree):
                handle = self._ensure_worker(gkey, spec, guard=guard)
                pending = tuple(m for m in targets if m not in handle.warmed_modules and (self._is_module_degraded is None or not self._is_module_degraded(m)))
                if pending and not self._try_warmup_explicit_modules(handle, pending, guard, trace_id=warm_tree):
                    self._detach_worker_only(gkey, handle)
                    handle.terminate_when_healthy_drained(max_wait_sec=5.0)
                    self._ensure_worker(gkey, spec, guard=guard)
        except YscbError as exc:
            if exc.detail.code == ErrorCode.DAEMON_UNAVAILABLE or (self._is_module_quiesced is not None and any(self._is_module_quiesced(d.module_id) for d in group_descriptors)):
                return
            if self._on_module_crashed is not None:
                for mid in targets:
                    if self._is_module_degraded is None or not self._is_module_degraded(mid):
                        self._on_module_crashed(mid, ErrorDetail(ErrorCode.MODULE_DEGRADED, f"Tier 1 warmup failed for '{mid}': {exc.detail.message}"))

    def active_bound_modules(self) -> frozenset[ModuleId]:
        """入self -> 持_state_cond彙整所有活躍與退役排空中Worker綁定之ModuleId集合 -> 回frozenset[ModuleId]。"""
        with self._state_cond:
            mods: set[ModuleId] = set()
            for wh in self._workers.values():
                mods.update(wh.bound_modules)
            for rlist in self._retiring_workers.values():
                for rh in rlist:
                    mods.update(rh.bound_modules)
            return frozenset(mods)

    def stop_groups_for_modules(
        self, modules: frozenset[ModuleId], all_descriptors: Sequence[ModuleDescriptor],
        *, grace_ms: int = 1000, drain_in_flight: bool = False,
    ) -> tuple[ErrorDetail, ...]:
        """入目標模組集、全描述子與寬限毫秒 -> 遞增群組世代、摘除受影響Worker並執行排空停機或強殺 -> 回診斷元組。"""
        if isinstance(grace_ms, bool) or not isinstance(grace_ms, int) or grace_ms < 0:
            raise ValueError(f"grace_ms must be a non-negative int (not bool), got {grace_ms!r}")
        grace_s = ms_to_safe_sec(grace_ms, min_sec=0.1)
        target_groups = {tier1_group_key_for(d) for d in all_descriptors if d.module_id in modules and d.venv_python is not None}
        to_stop: list[tuple[str, _ActiveWorkerHandle]] = []
        existing_retiring: list[tuple[str, _ActiveWorkerHandle]] = []
        with self._state_cond:
            for g, wh in list(self._workers.items()):
                if bool(wh.bound_modules & modules):
                    target_groups.add(g)
            for g, rlist in list(self._retiring_workers.items()):
                if any(bool(rh.bound_modules & modules) for rh in rlist):
                    target_groups.add(g)
            boot_cancels: list[_GroupBootFlight] = []
            for g in target_groups:
                self._group_epochs[g] = self._group_epochs.get(g, 0) + 1
                fl = self._boot_flights.get(g)
                if fl is not None:
                    boot_cancels.append(fl)
                existing_retiring.extend((g, rh) for rh in self._live_retiring_locked(g))
                h = self._workers.pop(g, None)
                if h is not None:
                    self._retiring_workers.setdefault(g, []).append(h)
                    to_stop.append((g, h))
            if self._lifo_stack is not None and target_groups:
                self._lifo_stack.pop_tagged_by_prefixes(frozenset(f"tier1_pool.{g}" for g in target_groups))
            self._state_cond.notify_all()
        for fl in boot_cancels:
            fl.cancel_token.cancel(reason="Tier 1 group stopped.")
        join_sec = min(MAX_SAFE_WAIT_SEC, max(0.5, grace_s + 0.3))
        for fl in boot_cancels:
            if fl.thread is not None and fl.thread is not threading.current_thread() and fl.thread.is_alive():
                fl.thread.join(timeout=join_sec)
        if drain_in_flight:
            return self._retire_detached_handles(to_stop, grace_s)
        diags: list[ErrorDetail] = []
        with self._state_cond:
            for g in target_groups:
                self._deferred_retire_warmups.pop(g, None)
        for g, h in (*to_stop, *existing_retiring):
            diags.extend(h.shutdown(grace_sec=grace_s))
            with self._state_cond:
                self._live_retiring_locked(g)
        return tuple(diags)

    def _retire_detached_handles(self, pairs: Sequence[tuple[str, _ActiveWorkerHandle]], grace_sec: float) -> tuple[ErrorDetail, ...]:
        """入摘除之(群組鍵, 句柄)序列與寬限秒數 -> 逐一觸發健康排空後停機，未即停者納入_retiring_workers追蹤 -> 回診斷元組。"""
        diags: list[ErrorDetail] = []
        for g, h in pairs:
            stopped_now, sub_diags = h.shutdown_when_healthy_drained(
                grace_sec=grace_sec, max_wait_sec=min(MAX_SAFE_WAIT_SEC, max(30.0, grace_sec)),
                on_drained=lambda d, gk=g: self._on_retiring_handle_drained(gk, d),
            )
            if stopped_now:
                diags.extend(sub_diags)
                with self._state_cond:
                    self._live_retiring_locked(g)
        return tuple(diags)
    def _any_quiesced(self, descriptors: Sequence[ModuleDescriptor]) -> bool:
        """入描述子序列 -> 透過宿主回呼檢查任一模組是否處於靜默阻斷態 -> 回bool。"""
        return self._is_module_quiesced is not None and any(self._is_module_quiesced(d.module_id) for d in descriptors)

    def _on_retiring_handle_drained(self, group_key: str, diags: tuple[ErrorDetail, ...]) -> None:
        """入群組鍵與拆卸診斷 -> 回報非同步拆卸診斷並在有延遲重載預熱需求時觸發新群組預熱 -> 回None。"""
        if diags and self._on_teardown_diags is not None:
            self._on_teardown_diags(diags)
        deferred: Optional[tuple[tuple[ModuleDescriptor, ...], Optional[frozenset[ModuleId]]]] = None
        with self._state_cond:
            if not self._closed and not any(not h.is_stopped for h in self._live_retiring_locked(group_key)):
                deferred = self._deferred_retire_warmups.pop(group_key, None)
        if deferred is not None:
            fresh = self._resolve_group_descs(group_key, deferred[0]) if self._resolve_group_descs is not None else deferred[0]
            self.warmup_group(fresh, only_modules=deferred[1])

    def _lifo_shutdown_handle(self, group_key: str, handle: _ActiveWorkerHandle) -> tuple[ErrorDetail, ...]:
        """入群組鍵與句柄 -> 容器LIFO停機階段摘除句柄並執行寬限期優雅STOP -> 回診斷元組。"""
        with self._state_cond:
            if self._workers.get(group_key) is handle:
                self._workers.pop(group_key, None)
            grace_s = self._shutdown_grace_sec
        return handle.shutdown(grace_sec=grace_s)

    def active_worker_snapshots(self) -> tuple[WorkerProcessSnapshot, ...]:
        """入self -> 持_state_cond擷取各活躍群組PID、存活與記憶體健康遙測快照 -> 回WorkerProcessSnapshot元組。"""
        with self._state_cond:
            entries = tuple((k, h, self._mem_monitors.get(k)) for k, h in self._workers.items())
        snaps: list[WorkerProcessSnapshot] = []
        for k, h, mon in entries:
            alive = h.proc_tree.poll() is None and h.is_alive
            live_rss_mb = (read_pid_rss_kb(h.proc_tree.pid) / 1024.0) if alive else 0.0
            if mon is not None:
                telem = mon.snapshot_telemetry(live_rss_mb=live_rss_mb)
                rss_mb = telem.rss_mb
                base_mb = telem.baseline_rss_mb
                peak_mb = telem.peak_rss_mb
                rec_cnt = telem.recycle_count
                last_reason = telem.last_recycle_reason
            else:
                rss_mb = round(live_rss_mb, 1)
                base_mb = 0.0
                peak_mb = rss_mb
                rec_cnt = 0
                last_reason = None
            snaps.append(
                WorkerProcessSnapshot(
                    group=k,
                    pid=h.proc_tree.pid,
                    alive=alive,
                    rss_mb=rss_mb,
                    baseline_rss_mb=base_mb,
                    peak_rss_mb=peak_mb,
                    recycle_count=rec_cnt,
                    last_recycle_reason=last_reason,
                )
            )
        return tuple(snaps)

    def sweep_idle_worker_memory(
        self,
        host_mem: Optional[HostMemorySnapshot] = None,
    ) -> tuple[WorkerRecycleRecord, ...]:
        """入選配宿主記憶體快照 -> 鎖外採樣各活躍群組RSS並原子摘除膨脹之空閒Worker -> 回WorkerRecycleRecord元組。"""
        with self._state_cond:
            if self._closed or not self._workers:
                return ()
            entries = tuple(
                (k, h, self._mem_monitors.setdefault(k, _GroupMemoryHealthMonitor()))
                for k, h in self._workers.items()
            )
        eff_host_mem = host_mem
        host_mem_loaded = host_mem is not None
        detached: list[tuple[str, _ActiveWorkerHandle, _GroupMemoryHealthMonitor, int, float, str]] = []
        for gkey, handle, mon in entries:
            pid = handle.proc_tree.pid
            rss_kb = read_pid_rss_kb(pid)
            if rss_kb <= 0:
                continue
            rss_mb = rss_kb / 1024.0
            if not handle.is_idle_healthy():
                mon.record_sample(rss_mb, is_idle=False)
                continue
            if not host_mem_loaded:
                eff_host_mem = read_host_memory_info()
                host_mem_loaded = True
            should_recycle, reason = mon.evaluate(rss_mb, eff_host_mem, is_idle=True, commit_recycle=False)
            if not should_recycle:
                continue
            with self._state_cond:
                if self._closed or self._workers.get(gkey) is not handle:
                    continue
                if not handle.try_detach_if_idle():
                    continue
                self._workers.pop(gkey, None)
                self._group_epochs[gkey] = self._group_epochs.get(gkey, 0) + 1
                if self._lifo_stack is not None:
                    self._lifo_stack.pop_tagged_by_prefixes(frozenset({f"tier1_pool.{gkey}"}))
                self._state_cond.notify_all()
            detached.append((gkey, handle, mon, pid, rss_mb, reason))
        recycled: list[WorkerRecycleRecord] = []
        for gkey, handle, mon, pid, rss_mb, reason in detached:
            eff_base = mon.effective_baseline_mb
            mon.record_recycle(reason)
            diags = handle.shutdown(grace_sec=1.0)
            if diags and self._on_teardown_diags is not None:
                self._on_teardown_diags(diags)
            recycled.append(
                WorkerRecycleRecord(
                    group=gkey,
                    pid=pid,
                    rss_mb=round(rss_mb, 1),
                    baseline_rss_mb=round(eff_base, 1),
                    reason=reason,
                )
            )
        return tuple(recycled)

    def _find_reentrant_booting_worker(self, group_key: str, call_tree_id: str) -> Optional[_ActiveWorkerHandle]:
        """入群組鍵與call_tree_id -> 查找同呼叫樹正在預熱鉤子中發起反向重入之啟動中Worker句柄 -> 回句柄或None。"""
        if not call_tree_id:
            return None
        with self._state_cond:
            fl = self._boot_flights.get(group_key)
            wh = (
                fl.warming_handle
                if (fl is not None and not fl.done_event.is_set() and fl.boot_tree_id == call_tree_id)
                else None
            )
        return wh if (wh is not None and wh.is_alive) else None

    def _find_reentrant_retiring_worker(
        self, group_key: str, turn_id: str, call_tree_id: str, *, allow_drain_bypass: bool = False,
    ) -> Optional[_ActiveWorkerHandle]:
        """入群組鍵、turn_id與call_tree_id -> 查找允許同回合/同樹重入完成收尾之預熱中或退役中Worker句柄 -> 回句柄或None。"""
        booting = self._find_reentrant_booting_worker(group_key, call_tree_id)
        if booting is not None:
            return booting
        if not turn_id and not call_tree_id and not allow_drain_bypass:
            return None
        with self._state_cond:
            candidates = list(self._live_retiring_locked(group_key))
            cur_w = self._workers.get(group_key)
            if cur_w is not None and not cur_w.is_alive:
                candidates.append(cur_w)
        return next((c for c in candidates if c.can_accept_reentrant_turn(turn_id, call_tree_id, allow_drain_bypass=allow_drain_bypass)), None)

    def _commit_spawned_worker_or_abort(
        self,
        group_key: str,
        descriptors: Sequence[ModuleDescriptor],
        spawned: _ActiveWorkerHandle,
        start_epoch: int,
        flight: _GroupBootFlight,
    ) -> Optional[_ActiveWorkerHandle]:
        """入群組鍵、描述子、新句柄與起始世代 -> 核對未關閉、未靜默且世代未變後提交入池並註冊LIFO，否則強殺廢棄 -> 回句柄或None。"""
        quiesced_now = self._any_quiesced(descriptors)
        init_rss_mb = read_pid_rss_kb(spawned.proc_tree.pid) / 1024.0
        with self._state_cond:
            closed_or_q = self._closed or quiesced_now
            if (
                not closed_or_q
                and not flight.cancel_token.is_cancelled
                and self._boot_flights.get(group_key) is flight
                and self._group_epochs.get(group_key, 0) == start_epoch
                and group_key not in self._workers
            ):
                spawned.boot_epoch = start_epoch
                self._workers[group_key] = spawned
                self._register_spawned_worker_lifo(group_key, spawned)
                self._mem_monitors.setdefault(group_key, _GroupMemoryHealthMonitor()).reset_for_new_worker(init_rss_mb)
                return spawned
        spawned.kill_immediately()
        if closed_or_q:
            raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "Tier 1 worker group shut down or quiesced during startup.")
        return None

    def _try_spawn_under_group_lock(
        self, group_key: str, descriptors: Sequence[ModuleDescriptor], allow_during_reload: bool, guard: DeadlineGuard,
    ) -> Optional[_ActiveWorkerHandle]:
        """入群組鍵、描述子與DeadlineGuard -> 協調單飛_GroupBootFlight啟動預熱或輪替指紋變更之舊Worker -> 回就緒句柄或None。"""
        cur_sdk_cat = self._current_sdk_catalog()
        has_eager, target_fp = (
            (any(d.eager_warmup for d in descriptors) and not allow_during_reload),
            _compute_group_desc_fingerprint(descriptors, cur_sdk_cat),
        )
        target_meta = _compute_group_meta_fingerprint(descriptors, cur_sdk_cat)
        mismatched_live: Optional[_ActiveWorkerHandle] = None
        with self._state_cond:
            cur_h = self._workers.get(group_key)
            if cur_h is not None and cur_h.is_alive and cur_h.boot_fingerprint != target_fp:
                self._group_epochs[group_key] = self._group_epochs.get(group_key, 0) + 1
                self._workers.pop(group_key, None)
                cur_h.mark_closing_for_reload()
                self._retiring_workers.setdefault(group_key, []).append(cur_h)
                if self._lifo_stack is not None:
                    self._lifo_stack.pop_tagged_by_prefixes(frozenset({f"tier1_pool.{group_key}"}))
                self._state_cond.notify_all()
                mismatched_live = cur_h
        if mismatched_live is not None:
            mis_diags = self._retire_detached_handles(((group_key, mismatched_live),), 1.0)
            if mis_diags and self._on_teardown_diags is not None:
                self._on_teardown_diags(mis_diags)
        quiesced_now = self._any_quiesced(descriptors)
        reloading_now = self._is_group_reloading is not None and self._is_group_reloading(descriptors)
        ready_handle: Optional[_ActiveWorkerHandle] = None
        stale_handle: Optional[_ActiveWorkerHandle] = None
        superseded_flight: Optional[_GroupBootFlight] = None
        flight: Optional[_GroupBootFlight] = None
        retry_later, start_epoch, start_flight = False, 0, False
        with self._state_cond:
            if self._closed or quiesced_now:
                raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "Tier 1 worker group is shut down or quiesced.")
            if reloading_now and not allow_during_reload:
                retry_later = True
            else:
                existing = self._workers.get(group_key)
                if existing is not None and existing.is_alive and existing.boot_fingerprint == target_fp:
                    existing.boot_epoch = self._group_epochs.get(group_key, 0)
                    existing.boot_meta_key = target_meta
                    ready_handle = existing
                elif any(not h.is_stopped and (has_eager or h.is_closing_for_reload) for h in self._live_retiring_locked(group_key)):
                    retry_later = True
                else:
                    stale_handle = self._workers.pop(group_key, None) if existing is not None else None
                    flight = self._boot_flights.get(group_key)
                    if flight is not None and not flight.done_event.is_set() and flight.target_fp != target_fp:
                        superseded_flight, flight = flight, None
                    if stale_handle is not None or superseded_flight is not None:
                        self._group_epochs[group_key] = self._group_epochs.get(group_key, 0) + 1
                    start_epoch = self._group_epochs.get(group_key, 0)
                    if flight is None or flight.done_event.is_set():
                        b_tree = resolve_active_call_tree_id() or f"t1boot-{uuid.uuid4().hex}"
                        flight = _GroupBootFlight(target_fp=target_fp, boot_tree_id=b_tree)
                        self._boot_flights[group_key] = flight
                        start_flight = True
        if superseded_flight is not None:
            superseded_flight.cancel_token.cancel(reason="Tier 1 group fingerprint superseded.")
        if stale_handle is not None:
            stale_handle.kill_immediately()
        if ready_handle is not None or retry_later:
            return ready_handle
        flight = require_non_none(flight)
        if start_flight:
            th = threading.Thread(
                target=self._run_group_boot_flight, args=(group_key, tuple(descriptors), start_epoch, flight),
                name=f"yscb-t1-boot-{group_key}", daemon=True,
            )
            flight.thread = th
            try:
                th.start()
            except BaseException as exc:
                flight.thread = None
                flight.error = exc if isinstance(exc, Exception) else RuntimeError(safe_exception_summary(exc))
                flight.done_event.set()
                with self._state_cond:
                    if self._boot_flights.get(group_key) is flight:
                        self._boot_flights.pop(group_key, None)
                    self._state_cond.notify_all()
                raise
        rem_sec = (guard.deadline - time.monotonic()) if guard.deadline is not None else None
        if rem_sec is not None and rem_sec <= 0:
            raise YscbError(ErrorCode.TASK_TIMEOUT, "Timed out waiting for Tier 1 worker startup.")
        with resolve_active_profiler().scope_relative("WorkerSpawn", group_key):
            wait_on_event_with_cancel(flight.done_event, guard.cancel_token or CancellationToken(), rem_sec)
        if flight.error is not None:
            if isinstance(flight.error, (YscbError, TaskCancelledException)):
                raise flight.error
            raise YscbError(ErrorCode.WORKER_CRASHED, f"Tier 1 worker boot failed: {safe_exception_summary(flight.error)}")
        with self._state_cond:
            ready = self._workers.get(group_key)
            return ready if (ready is not None and ready.is_alive and ready.boot_fingerprint == target_fp) else None
    def _run_group_boot_flight(self, group_key: str, descriptors: tuple[ModuleDescriptor, ...], start_epoch: int, flight: _GroupBootFlight) -> None:
        """入群組鍵、描述子、起始世代與單飛槽 -> 執行子進程衍生預熱並設置done_event喚醒所有合流等待者 -> 回None。"""
        pool_guard = DeadlineGuard.from_timeout_ms(_GROUP_WARMUP_TIMEOUT_MS, flight.cancel_token)
        try:
            with active_step_invocation_scope(None, flight.boot_tree_id or None):
                spawned = self._spawn_and_warmup_worker(group_key, descriptors, pool_guard, flight=flight)
                _ = self._commit_spawned_worker_or_abort(group_key, descriptors, spawned, start_epoch, flight)
        except BaseException as exc:
            if not flight.cancel_token.is_cancelled:
                flight.error = exc
        finally:
            with self._state_cond:
                flight.warming_handle = None
                if self._boot_flights.get(group_key) is flight:
                    self._boot_flights.pop(group_key, None)
                self._state_cond.notify_all()
            flight.done_event.set()

    def _notify_env_touch_used(self, handle: _ActiveWorkerHandle) -> None:
        """入_ActiveWorkerHandle -> 委派_notify_handle_env_touched刷新對應Tier1虛擬環境時戳 -> 回None。"""
        _notify_handle_env_touched(self._env_touch_used, handle)

    def _bind_flight_warming_handle(
        self, flight: Optional[_GroupBootFlight], handle: Optional[_ActiveWorkerHandle],
    ) -> None:
        """入選配單飛槽與句柄 -> 持_state_cond綁定預熱中句柄供on_init/on_start反向RPC重入路由 -> 回None。"""
        if flight is not None:
            with self._state_cond:
                flight.warming_handle = handle

    def _spawn_and_warmup_worker(
        self,
        group_key: str,
        descriptors: Sequence[ModuleDescriptor],
        guard: DeadlineGuard,
        *,
        flight: Optional[_GroupBootFlight] = None,
    ) -> _ActiveWorkerHandle:
        """入群組鍵、描述子與DeadlineGuard -> 衍生交握Worker並批次預熱模組，若子進程崩潰則轉入逐模組隔離重試 -> 回就緒句柄。"""
        boot_tid = (flight.boot_tree_id if flight is not None else "") or (resolve_active_call_tree_id() or "")
        spawned = _spawn_connected_worker(
            workspace_root=self._workspace_root, descriptors=descriptors, master_callback_handler=self._callback_handler,
            opts=_WorkerSpawnOpts(
                group_key,
                on_module_init=lambda h, mid: self._claim_and_push_hot_lifo(group_key, h, mid),
                host_dir=self._host_dir,
                env_lease_acquire=self._env_lease_acquire,
                daemon_boot_id=self._daemon_boot_id,
                flight_log_config=self._flight_log_config,
                cache_dir=self._cache_dir,
                sdk_catalog=self._current_sdk_catalog(),
            ),
            guard=guard,
        )
        self._bind_flight_warming_handle(flight, spawned)
        try:
            eager_mods = _filter_non_degraded_eager(descriptors, self._is_module_degraded, self._is_module_quiesced)
            if self._try_warmup_explicit_modules(spawned, eager_mods, guard, trace_id=boot_tid):
                return spawned
        except BaseException:
            self._bind_flight_warming_handle(flight, None)
            spawned.kill_immediately()
            raise
        self._bind_flight_warming_handle(flight, None)
        spawned.kill_immediately()
        return self._isolate_crashed_eager_and_respawn(group_key, descriptors, guard, flight=flight)

    def _try_warmup_explicit_modules(
        self,
        handle: _ActiveWorkerHandle,
        eager_mods: tuple[ModuleId, ...],
        guard: DeadlineGuard,
        *,
        trace_id: str = "",
    ) -> bool:
        """入句柄、模組元組與DeadlineGuard -> 發送WARMUP命令並將回報結果同步宿主降級表 -> 子進程存活回True，崩潰回False。"""
        if not eager_mods:
            return True
        rem_ms = guard.remaining_ms(10000, expired_message="Timed out before Tier 1 auto-warmup.")
        warm_cmd = WorkerCommandEnvelope(action=WorkerCommandKind.WARMUP, modules=eager_mods, trace_id=trace_id)
        out = handle.channel.call(
            DataclassCodec.encode_envelope(warm_cmd),
            cancel_token=guard.cancel_token,
            timeout_ms=rem_ms,
            cancel_grace_ms=_WARMUP_CANCEL_GRACE_MS,
            trusted_payload=True,
        )
        _abort_warmup_if_caller_stopped(handle, out, guard)
        if out.transport_lost or out.error_code is not None or out.result_payload is None:
            return False
        try:
            rep = DataclassCodec.decode_envelope(WorkerWarmupReply, out.result_payload)
        except YscbError:
            return False
        for mid in eager_mods:
            if str(mid) not in rep.degraded:
                handle.warmed_modules.add(mid)
        if self._on_warmup_reply is not None:
            self._on_warmup_reply(eager_mods, rep)
        return True

    def _probe_single_eager_module(
        self, probe_h: _ActiveWorkerHandle, mod_id: ModuleId, guard: DeadlineGuard, *, trace_id: str = "",
    ) -> tuple[bool, bool]:
        """入探針句柄、單一ModuleId與DeadlineGuard -> 單獨預熱探測該模組是否導致Worker進程崩潰 -> 回(進程存活, 預熱成功)元組。"""
        w_cmd = WorkerCommandEnvelope(action=WorkerCommandKind.WARMUP, modules=(mod_id,), trace_id=trace_id)
        out = probe_h.channel.call(
            DataclassCodec.encode_envelope(w_cmd), cancel_token=guard.cancel_token,
            timeout_ms=guard.remaining_ms(5000, expired_message="Timed out during Tier 1 probe warmup."), cancel_grace_ms=_WARMUP_CANCEL_GRACE_MS,
            trusted_payload=True,
        )
        _abort_warmup_if_caller_stopped(probe_h, out, guard)
        if out.transport_lost or out.error_code is not None or out.result_payload is None:
            if self._on_module_crashed is not None:
                self._on_module_crashed(mod_id, ErrorDetail(ErrorCode.MODULE_DEGRADED, f"Module '{mod_id}' crashed during Tier 1 warmup."))
            return (False, False)
        try:
            rep = DataclassCodec.decode_envelope(WorkerWarmupReply, out.result_payload)
        except YscbError as exc:
            if self._on_module_crashed is not None:
                self._on_module_crashed(mod_id, exc.detail)
            return (False, False)
        mod_healthy = str(mod_id) not in rep.degraded
        if mod_healthy:
            probe_h.warmed_modules.add(mod_id)
        if self._on_warmup_reply is not None:
            self._on_warmup_reply((mod_id,), rep)
        return (True, mod_healthy)

    # Why: 共置群組預熱若因單一模組崩潰拖垮子進程，須逐一探測隔離毒丸模組為 WORKER_CRASHED 後重啟健康同儕。
    def _isolate_crashed_eager_and_respawn(
        self,
        group_key: str,
        descriptors: Sequence[ModuleDescriptor],
        guard: DeadlineGuard,
        *,
        flight: Optional[_GroupBootFlight] = None,
    ) -> _ActiveWorkerHandle:
        """入群組鍵、描述子與DeadlineGuard -> 逐一隔離引發崩潰之毒丸模組標記WORKER_CRASHED後重啟乾淨群組Worker -> 回就緒句柄或拋錯。"""
        probe_h: Optional[_ActiveWorkerHandle] = None
        healthy_mods: list[ModuleId] = []
        warmed_on_probe: set[ModuleId] = set()
        try:
            for mod_id in _filter_non_degraded_eager(descriptors, self._is_module_degraded, self._is_module_quiesced):
                if probe_h is None:
                    probe_h = _spawn_connected_worker(
                        workspace_root=self._workspace_root, descriptors=descriptors, master_callback_handler=self._callback_handler,
                        opts=_WorkerSpawnOpts(
                            group_key,
                            on_module_init=lambda h, mid: self._claim_and_push_hot_lifo(group_key, h, mid),
                            host_dir=self._host_dir,
                            env_lease_acquire=self._env_lease_acquire,
                            daemon_boot_id=self._daemon_boot_id,
                            flight_log_config=self._flight_log_config,
                            cache_dir=self._cache_dir,
                            sdk_catalog=self._current_sdk_catalog(),
                        ),
                        guard=guard,
                    )
                    self._bind_flight_warming_handle(flight, probe_h)
                boot_tid = (flight.boot_tree_id if flight is not None else "") or (resolve_active_call_tree_id() or "")
                alive, mod_ok = self._probe_single_eager_module(probe_h, mod_id, guard, trace_id=boot_tid)
                if not alive:
                    self._bind_flight_warming_handle(flight, None)
                    probe_h.kill_immediately()
                    probe_h = None
                    warmed_on_probe.clear()
                elif mod_ok:
                    healthy_mods.append(mod_id)
                    warmed_on_probe.add(mod_id)
            if probe_h is not None:
                boot_tid = (flight.boot_tree_id if flight is not None else "") or (resolve_active_call_tree_id() or "")
                missing = tuple(m for m in healthy_mods if m not in warmed_on_probe)
                if not missing or self._try_warmup_explicit_modules(probe_h, missing, guard, trace_id=boot_tid):
                    return probe_h
                self._bind_flight_warming_handle(flight, None)
                probe_h.kill_immediately()
                probe_h = None
        except BaseException:
            self._bind_flight_warming_handle(flight, None)
            if probe_h is not None:
                probe_h.kill_immediately()
            raise
        boot_tid = (flight.boot_tree_id if flight is not None else "") or (resolve_active_call_tree_id() or "")
        fresh = _spawn_connected_worker(
            workspace_root=self._workspace_root, descriptors=descriptors, master_callback_handler=self._callback_handler,
            opts=_WorkerSpawnOpts(
                group_key,
                on_module_init=lambda h, mid: self._claim_and_push_hot_lifo(group_key, h, mid),
                host_dir=self._host_dir,
                env_lease_acquire=self._env_lease_acquire,
                daemon_boot_id=self._daemon_boot_id,
                flight_log_config=self._flight_log_config,
                cache_dir=self._cache_dir,
                sdk_catalog=self._current_sdk_catalog(),
            ),
            guard=guard,
        )
        self._bind_flight_warming_handle(flight, fresh)
        try:
            eager_mods = _filter_non_degraded_eager(descriptors, self._is_module_degraded, self._is_module_quiesced)
            if not self._try_warmup_explicit_modules(fresh, eager_mods, guard, trace_id=boot_tid):
                self._bind_flight_warming_handle(flight, None)
                fresh.kill_immediately()
                raise YscbError(ErrorCode.WORKER_CRASHED, f"Respawned worker '{group_key}' failed auto-warmup.")
            return fresh
        except BaseException:
            self._bind_flight_warming_handle(flight, None)
            fresh.kill_immediately()
            raise

    def _wait_if_group_reloading(self, group_key: str, descriptors: Sequence[ModuleDescriptor], guard: DeadlineGuard) -> None:
        """入群組鍵、描述子與DeadlineGuard -> 當目標群組正處重載閘控時於_state_cond限時等待放行 -> 回None，逾時拋錯。"""
        while not self._closed:
            with self._state_cond:
                seen_seq = self._gate_seq
            if not (self._is_group_reloading is not None and self._is_group_reloading(descriptors)) or self._closed:
                return
            if guard.cancel_token is not None:
                guard.cancel_token.raise_if_cancelled()
            if guard.deadline is not None and time.monotonic() >= guard.deadline:
                raise YscbError(ErrorCode.TASK_TIMEOUT, f"Timed out waiting for group '{group_key}' reload.")
            with self._state_cond:
                if not self._closed and self._gate_seq == seen_seq:
                    self._state_cond.wait(timeout=0.02)
    def _ensure_worker(self, group_key: str, spec: WorkerCallSpec, *, guard: DeadlineGuard) -> _ActiveWorkerHandle:
        """入群組鍵、WorkerCallSpec與DeadlineGuard -> 優先匹配重入句柄，遇退役忙碌拋RetiringGroupBusyError否則確保就緒句柄 -> 回句柄。"""
        allow_during_reload = (spec.command.action == WorkerCommandKind.WARMUP) or spec.bypass_reload_gate
        while True:
            cur_descs = (
                self._resolve_group_descs(group_key, spec.group_descriptors)
                if (self._resolve_group_descs is not None and spec.command.action != WorkerCommandKind.WARMUP)
                else spec.group_descriptors
            )
            if cur_descs:
                group_key = tier1_group_key_for(cur_descs[0])
            if not allow_during_reload:
                self._wait_if_group_reloading(group_key, cur_descs, guard)
                cur_descs = (
                    self._resolve_group_descs(group_key, spec.group_descriptors)
                    if (self._resolve_group_descs is not None and spec.command.action != WorkerCommandKind.WARMUP)
                    else spec.group_descriptors
                )
                if cur_descs:
                    group_key = tier1_group_key_for(cur_descs[0])
            has_eager = any(d.eager_warmup for d in cur_descs) and not spec.bypass_reload_gate
            cur_meta_key = _compute_group_meta_fingerprint(cur_descs, self._current_sdk_catalog())
            quiesced_now = self._any_quiesced(cur_descs)
            with self._state_cond:
                if self._closed or quiesced_now:
                    raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, "Tier 1 worker group is shut down or quiesced.")
                fast = self._workers.get(group_key)
                cur_epoch = self._group_epochs.get(group_key, 0)
                if (
                    fast is not None
                    and fast.is_alive
                    and fast.boot_epoch == cur_epoch
                    and fast.boot_meta_key == cur_meta_key
                ):
                    return fast
                need_wait = any(not h.is_stopped and (h.is_closing_for_reload or (has_eager and not spec.bypass_reload_gate)) for h in self._live_retiring_locked(group_key))
                if spec.forbid_retiring_wait and need_wait:
                    raise RetiringGroupBusyError(group_key)
            if need_wait:
                self._await_retiring_group_stopped(group_key, cancel_token=guard.cancel_token, timeout_ms=guard.remaining_ms(spec.timeout_ms))
            spawned = self._try_spawn_under_group_lock(group_key, cur_descs, allow_during_reload, guard)
            if spawned is not None:
                return spawned
            if spec.forbid_retiring_wait:
                raise RetiringGroupBusyError(group_key)
            if guard.cancel_token is not None:
                guard.cancel_token.raise_if_cancelled()
            _ = guard.remaining_ms(spec.timeout_ms, expired_message="Timed out waiting for Tier 1 worker group.")
            with self._state_cond:
                if not self._closed:
                    self._state_cond.wait(timeout=0.01)

    def _live_retiring_locked(self, group_key: str) -> list[_ActiveWorkerHandle]:
        """入群組鍵（持_state_cond） -> 清理已停止項並回傳該群組仍在排空之退役句柄串列 -> 回list[_ActiveWorkerHandle]。"""
        cur = self._retiring_workers.get(group_key)
        if not cur:
            return []
        alive_ret = [h for h in cur if not h.is_stopped]
        if alive_ret:
            self._retiring_workers[group_key] = alive_ret
        else:
            self._retiring_workers.pop(group_key, None)
        return alive_ret

    def _await_retiring_group_stopped(self, group_key: str, *, cancel_token: Optional[CancellationToken], timeout_ms: Optional[int]) -> None:
        """入群組鍵、取消權杖與逾時毫秒 -> 鎖外等待該群組所有退役排空中Worker完全終止 -> 回None或拋逾時取消錯。"""
        with self._state_cond:
            retiring = list(self._live_retiring_locked(group_key))
        if not retiring:
            return
        tok = cancel_token or CancellationToken()
        deadline = time.monotonic() + (ms_to_safe_sec(timeout_ms) if timeout_ms is not None else 62.0)
        for rh in retiring:
            wait_on_event_with_cancel(rh.stopped_event, tok, max(0.01, deadline - time.monotonic()))
        with self._state_cond:
            self._live_retiring_locked(group_key)

    def _detach_worker_only(self, group_key: str, handle: _ActiveWorkerHandle) -> None:
        """入群組鍵與故障句柄 -> 持_state_cond將失聯或中毒句柄自活躍表移至退役表並喚醒等待者 -> 回None。"""
        with self._state_cond:
            if self._workers.get(group_key) is handle:
                self._workers.pop(group_key, None)
                if self._lifo_stack is not None:
                    self._lifo_stack.pop_tagged_by_prefixes(frozenset({f"tier1_pool.{group_key}"}))
            ret_list = self._live_retiring_locked(group_key)
            if not handle.is_stopped and handle not in ret_list:
                ret_list.append(handle)
                self._retiring_workers[group_key] = ret_list
            self._state_cond.notify_all()

    def notify_gate_changed(self) -> None:
        """入self -> 持_state_cond遞增閘門序號並喚醒所有等待重載或靜默解除之執行緒 -> 回None。"""
        with self._state_cond:
            self._gate_seq += 1
            self._state_cond.notify_all()

    def bump_groups_epoch(self, modules: frozenset[ModuleId], all_descriptors: Sequence[ModuleDescriptor]) -> None:
        """入模組集與全描述子 -> 持_state_cond遞增目標群組世代並取消在途啟動單飛以防舊版Worker復活入池 -> 回None。"""
        groups = {tier1_group_key_for(d) for d in all_descriptors if d.module_id in modules and d.venv_python is not None}
        if not groups:
            return
        flights_to_cancel: list[_GroupBootFlight] = []
        with self._state_cond:
            for g in groups:
                self._group_epochs[g] = self._group_epochs.get(g, 0) + 1
                fl = self._boot_flights.get(g)
                if fl is not None:
                    flights_to_cancel.append(fl)
            self._state_cond.notify_all()
        for fl in flights_to_cancel:
            fl.cancel_token.cancel(reason="Tier 1 group epoch bumped.")

    def call_worker_with_guard(self, spec: WorkerCallSpec) -> tuple[RemoteCallOutcome, Optional[threading.Event]]:
        """入WorkerCallSpec -> 確保群組Worker就緒並執行看門狗RPC，遇收單前閃斷自動重試一次 -> 回(結果, 停止事件)。"""
        try:
            gkey, guard, wire_payload = _prepare_worker_call(spec)
        except YscbError as exc:
            return (RemoteCallOutcome(was_accepted=False, error_code=exc.detail.code, error_message=exc.detail.message), None)
        transport_retries = 0
        for _guard_step in range(8):
            reentrant = self._find_reentrant_retiring_worker(gkey, spec.turn_id, spec.call_tree_id, allow_drain_bypass=spec.bypass_reload_gate)
            try:
                eff_guard = DeadlineGuard(cancel_token=spec.cancel_token, deadline=spec.deadline_fn()) if spec.deadline_fn is not None else guard
                handle = reentrant if reentrant is not None else self._ensure_worker(gkey, spec, guard=eff_guard)
                eff_call_guard = DeadlineGuard(cancel_token=spec.cancel_token, deadline=spec.deadline_fn()) if spec.deadline_fn is not None else guard
                rem_ms = eff_call_guard.remaining_ms(None if spec.deadline_fn is not None else spec.timeout_ms, expired_message="Timed out before Tier 1 worker call.")
            except TaskCancelledException as exc:
                return (RemoteCallOutcome(was_accepted=False, error_code=exc.detail.code, error_message=exc.detail.message), None)
            except YscbError as exc:
                is_lost = self._closed or exc.detail.code in (ErrorCode.DAEMON_UNAVAILABLE, ErrorCode.WORKER_CRASHED)
                return (RemoteCallOutcome(was_accepted=False, transport_lost=is_lost, error_code=exc.detail.code, error_message=exc.detail.message), None)
            if not handle.try_enter_call(spec.turn_id, spec.call_tree_id, allow_reentrant=(reentrant is not None), allow_drain_bypass=spec.bypass_reload_gate):
                continue
            self._notify_env_touch_used(handle)
            outcome, release_guard = _invoke_worker_handle_with_taint(handle, wire_payload, spec, rem_ms, lambda h=handle: self._detach_worker_only(gkey, h), drain_wait_sec=3.0)
            if outcome.error_code == ErrorCode.TASK_TIMEOUT:
                return (outcome, release_guard)
            if outcome.transport_lost:
                if reentrant is not None or (spec.cancel_token is not None and spec.cancel_token.is_cancelled) or outcome.was_accepted or transport_retries >= 1:
                    return (outcome, release_guard)
                transport_retries += 1
                continue
            return (outcome, release_guard)
        return (RemoteCallOutcome(was_accepted=False, transport_lost=True, error_code=ErrorCode.WORKER_CRASHED), None)
    def prepare_lifo_shutdown(self, *, grace_ms: int = 1000) -> tuple[ErrorDetail, ...]:
        """入寬限毫秒 -> 標記池關閉、取消在途啟動並排空所有退役Worker -> 回退役拆卸診斷元組。"""
        grace_s = ms_to_safe_sec(grace_ms, min_sec=0.1)
        retiring_handles: list[_ActiveWorkerHandle] = []
        active_boots: list[_GroupBootFlight] = []
        with self._state_cond:
            self._closed, self._shutdown_grace_sec = True, grace_s
            active_boots.extend(self._boot_flights.values())
            for retiring_list in self._retiring_workers.values():
                retiring_handles.extend(retiring_list)
            self._retiring_workers.clear()
            self._deferred_retire_warmups.clear()
            self._state_cond.notify_all()
        diags: list[ErrorDetail] = []
        try:
            for fl in active_boots:
                fl.cancel_token.cancel(reason="HotWorkerPool shutting down.")
            join_sec = min(MAX_SAFE_WAIT_SEC, max(0.5, grace_s + 0.3))
            for fl in active_boots:
                if fl.thread is not None and fl.thread is not threading.current_thread() and fl.thread.is_alive():
                    fl.thread.join(timeout=join_sec)
        finally:
            for rh in retiring_handles:
                diags.extend(rh.shutdown(grace_sec=grace_s))
        return tuple(diags)

    def collect_lifo_shutdown_diagnostics(self) -> tuple[ErrorDetail, ...]:
        """入self -> 清空殘留未經LIFO關閉之Worker句柄並彙整全部停機診斷 -> 回診斷元組。"""
        with self._state_cond:
            stragglers = list(self._workers.values())
            self._workers.clear()
            grace_s = self._shutdown_grace_sec
        diags: list[ErrorDetail] = []
        for sh in stragglers:
            diags.extend(sh.shutdown(grace_sec=grace_s))
        return tuple(diags)

    def has_reentrant_retiring_turn(self, group_key: str, turn_id: str, call_tree_id: str) -> bool:
        """入群組鍵、turn_id與call_tree_id -> 檢查該群組是否存在可受理此回合/呼叫樹重入之預熱或退役句柄 -> 回bool。"""
        if not group_key or (not turn_id and not call_tree_id):
            return False
        if self._find_reentrant_booting_worker(group_key, call_tree_id) is not None:
            return True
        with self._state_cond:
            ret_list = list(self._live_retiring_locked(group_key))
        return any(h.can_accept_reentrant_turn(turn_id, call_tree_id) for h in ret_list)

    def needs_retiring_drain_for_turn(
        self, group_descs: Sequence[ModuleDescriptor], turn_id: str, call_tree_id: str = "", bypass_reload: bool = False,
    ) -> bool:
        """入群組描述子、turn_id與call_tree_id -> 判定新呼叫取鎖前是否須先等待舊退役Worker排空釋鎖 -> 回bool。"""
        primary = group_descs[0]
        if primary.venv_python is None or bypass_reload:
            return False
        gkey = tier1_group_key_for(primary)
        if self._find_reentrant_retiring_worker(gkey, turn_id, call_tree_id) is not None:
            return False
        has_eager = any(d.eager_warmup for d in group_descs)
        with self._state_cond:
            fast = self._workers.get(gkey)
            if fast is not None and fast.is_alive:
                return False
            return any(not h.is_stopped and (has_eager or h.is_closing_for_reload) for h in self._live_retiring_locked(gkey))

    def await_group_ready_before_lock(
        self, group_descs: Sequence[ModuleDescriptor], *, turn_id: str, call_tree_id: str = "",
        bypass_reload: bool = False, cancel_token: CancellationToken, timeout_ms: Optional[int],
    ) -> None:
        """入群組描述子、turn_id與DeadlineGuard -> 於取協調鎖前等待非重入之退役Worker排空完畢 -> 回None或拋錯。"""
        primary = group_descs[0]
        if primary.venv_python is None or bypass_reload:
            return
        gkey = tier1_group_key_for(primary)
        if self._find_reentrant_retiring_worker(gkey, turn_id, call_tree_id) is not None:
            return
        if not any(d.eager_warmup for d in group_descs):
            with self._state_cond:
                need_wait = any(not h.is_stopped and h.is_closing_for_reload for h in self._live_retiring_locked(gkey))
            if not need_wait:
                return
        self._await_retiring_group_stopped(gkey, cancel_token=cancel_token, timeout_ms=timeout_ms)


def _prepare_worker_call(spec: WorkerCallSpec) -> tuple[str, DeadlineGuard, JsonObject]:
    """入WorkerCallSpec -> 驗主描述子具venv_python、算群組鍵並編碼WorkerCommandEnvelope -> 回(群組鍵, DeadlineGuard, 負載dict)。"""
    primary = spec.group_descriptors[0]
    _ = require_non_none(primary.venv_python)
    return (tier1_group_key_for(primary), DeadlineGuard.from_timeout_ms(spec.timeout_ms, spec.cancel_token), DataclassCodec.encode_envelope(spec.command))


def _acquire_lock_interruptible(lock: threading.Lock, guard: DeadlineGuard) -> None:
    """入Lock與DeadlineGuard -> 以20ms分片輪詢取鎖並即時響應取消與逾時 -> 成功回None，中斷拋錯。"""
    while not lock.acquire(timeout=0.02):
        if guard.cancel_token is not None:
            guard.cancel_token.raise_if_cancelled()
        if guard.deadline is not None and time.monotonic() >= guard.deadline:
            raise YscbError(ErrorCode.TASK_TIMEOUT, "Timed out waiting for Tier 1 worker group lock.")


def _push_cold_module_lifo(prefix: str, handle: _ActiveWorkerHandle, mod_id: ModuleId, lifo_stack: LifoResourceStack) -> None:
    """入標籤前綴、句柄、ModuleId與LIFO堆疊 -> 去重認領冷回合已初始化模組並壓入UNLOAD關閉器 -> 回None。"""
    if handle.record_or_claim_lifo_module(mod_id, is_committed=True):
        lifo_stack.push_diagnostic_closeable(f"{prefix}.{mod_id}", lambda m=mod_id, h=handle: _unload_module_on_handle(h, m, timeout_sec=0.4))
@dataclass(frozen=True, slots=True)
class _ColdGroupHandleEntry:
    """冷回合OneShotVenvHost內單一群組Worker句柄與LIFO標籤前綴之不可變紀錄（frozen/slots）。"""
    group_key: str
    handle: _ActiveWorkerHandle
    tag_prefix: str


# Why: 冷回合內同群組共用子進程避免連鎖事件重複冷啟動，但互動 TTY 任務獨立派生以隔離終端控制流。
class OneShotVenvHost:
    """冷執行Turn專用Tier1子進程宿主；同一Turn同群組共用單一子進程，互動TTY步驟則啟獨立短命子進程。"""

    def __init__(
        self,
        workspace_root: HostPath,
        master_callback_handler: InboundCallHandler,
        *,
        host_dir: Optional[HostPath] = None,
        dialect_resolver: Optional[Callable[[], Optional[BoundLocaleDialect]]] = None,
        on_teardown_diagnostics: Optional[Callable[[Sequence[ErrorDetail]], None]] = None,
        env_lease_acquire: Optional[EnvLeaseAcquireFn] = None,
        env_touch_used: Optional[EnvTouchUsedFn] = None,
        daemon_boot_id: str = "",
        flight_log_config: Optional[JsonObject] = None,
        cache_dir: Optional[HostPath] = None,
        sdk_catalog_resolver: Optional[Callable[[], tuple[ModuleSdkCatalogEntry, ...]]] = None,
    ) -> None:
        """入倉根、反向RPC處理器、host_dir與方言解析器 -> 初始化群組句柄表與鎖 -> 回None。"""
        self._workspace_root, self._callback_handler, self._host_dir = workspace_root, master_callback_handler, host_dir
        self._cache_dir = cache_dir
        self._sdk_catalog_resolver = sdk_catalog_resolver
        self._dialect_resolver = dialect_resolver
        self._on_teardown_diags = on_teardown_diagnostics
        self._env_lease_acquire = env_lease_acquire
        self._env_touch_used = env_touch_used
        self._daemon_boot_id = daemon_boot_id
        self._flight_log_config = flight_log_config
        self._lock = threading.Lock()
        self._group_locks: dict[str, threading.Lock] = {}
        self._handles: dict[str, _ColdGroupHandleEntry] = {}

    def _notify_env_touch_used(self, handle: _ActiveWorkerHandle) -> None:
        """入_ActiveWorkerHandle -> 委派_notify_handle_env_touched刷新冷執行Tier1環境時戳 -> 回None。"""
        _notify_handle_env_touched(self._env_touch_used, handle)

    def _current_sdk_catalog(self) -> tuple[ModuleSdkCatalogEntry, ...]:
        """入self -> 透過宿主回呼取得全工作區公開SDK目錄快照 -> 回ModuleSdkCatalogEntry元組。"""
        return self._sdk_catalog_resolver() if self._sdk_catalog_resolver is not None else ()

    def _current_bound_dialect(self) -> Optional[BoundLocaleDialect]:
        """入self -> 呼叫選配方言解析器取得當前工作區綁定之語系方言快照 -> 回BoundLocaleDialect或None。"""
        return self._dialect_resolver() if self._dialect_resolver is not None else None

    def _emit_async_diags(self, diags: Sequence[ErrorDetail]) -> None:
        """入拆卸診斷元組 -> 非空且具回呼時轉交會話診斷收集器記錄 -> 回None。"""
        if diags and self._on_teardown_diags is not None:
            self._on_teardown_diags(diags)

    def _retire_cold_handle(
        self,
        entry: _ColdGroupHandleEntry,
        lifo_stack: Optional[LifoResourceStack],
        *,
        grace_sec: float,
    ) -> tuple[ErrorDetail, ...]:
        """入冷句柄項目、選配LIFO堆疊與寬限秒數 -> 摘除舊LIFO關閉器並執行健康排空停機 -> 回診斷元組。"""
        if lifo_stack is not None:
            lifo_stack.pop_tagged_by_prefixes(frozenset({entry.tag_prefix}))
        _done_sync, diags = entry.handle.shutdown_when_healthy_drained(
            grace_sec=grace_sec,
            max_wait_sec=min(MAX_SAFE_WAIT_SEC, max(5.0, grace_sec)),
            on_drained=self._emit_async_diags,
        )
        return diags

    def sync_on_reload(
        self,
        unload_mods: frozenset[ModuleId],
        fresh_descriptors: Sequence[ModuleDescriptor],
        lifo_stack: LifoResourceStack,
        *,
        grace_sec: float = 0.4,
        evict_all: bool = False,
    ) -> tuple[ErrorDetail, ...]:
        """入卸載模組集、最新描述子與LIFO堆疊 -> 冷回合內發生模組安裝重載時淘汰受影響或指紋變更之冷Worker -> 回診斷元組。"""
        grouped: dict[str, list[ModuleDescriptor]] = {}
        for desc in fresh_descriptors:
            if desc.venv_python is not None:
                grouped.setdefault(tier1_group_key_for(desc), []).append(desc)
        cur_sdk_cat = self._current_sdk_catalog()
        fresh_fps = {gk: _compute_group_desc_fingerprint(ds, cur_sdk_cat) for gk, ds in grouped.items()}
        evicted: list[_ColdGroupHandleEntry] = []
        with self._lock:
            for hkey, entry in list(self._handles.items()):
                fresh_fp = fresh_fps.get(entry.group_key)
                if (
                    evict_all
                    or bool(entry.handle.bound_modules & unload_mods)
                    or fresh_fp is None
                    or entry.handle.boot_fingerprint != fresh_fp
                ):
                    self._handles.pop(hkey, None)
                    self._group_locks.pop(hkey, None)
                    evicted.append(entry)
        diags: list[ErrorDetail] = []
        for entry in evicted:
            diags.extend(self._retire_cold_handle(entry, lifo_stack, grace_sec=grace_sec))
        return tuple(diags)

    def close_all(
        self,
        *,
        grace_sec: float = 0.4,
        lifo_stack: Optional[LifoResourceStack] = None,
    ) -> tuple[ErrorDetail, ...]:
        """入寬限秒數與選配LIFO堆疊 -> 排空關閉本Turn全部殘留冷Worker句柄並清理LIFO項目 -> 回診斷元組。"""
        with self._lock:
            entries = list(self._handles.values())
            self._handles.clear()
            self._group_locks.clear()
        diags: list[ErrorDetail] = []
        for entry in entries:
            diags.extend(self._retire_cold_handle(entry, lifo_stack, grace_sec=grace_sec))
        return tuple(diags)

    def run_once_with_guard(
        self, spec: WorkerCallSpec, lifo_stack: LifoResourceStack,
    ) -> tuple[RemoteCallOutcome, Optional[threading.Event]]:
        """入WorkerCallSpec與LIFO堆疊 -> 互動TTY直走獨立短命子進程，一般步驟走Turn內群組複用 -> 回(結果, 停止事件)。"""
        return self._run_ephemeral_tty(spec, lifo_stack) if spec.inherit_tty else self._call_in_turn(spec, lifo_stack)

    def _call_in_turn(
        self, spec: WorkerCallSpec, lifo_stack: LifoResourceStack,
    ) -> tuple[RemoteCallOutcome, Optional[threading.Event]]:
        """入WorkerCallSpec與LIFO堆疊 -> 取得或衍生Turn內群組Worker執行RPC，未收單斷線重試一次 -> 回(結果, 停止事件)。"""
        try:
            gkey, guard, wire_payload = _prepare_worker_call(spec)
        except YscbError as exc:
            return (RemoteCallOutcome(was_accepted=False, error_code=exc.detail.code, error_message=exc.detail.message), None)
        hkey = f"{spec.turn_id}:{gkey}" if spec.turn_id else gkey
        for _attempt in range(4):
            try:
                handle = self._acquire_turn_handle(hkey, gkey, spec, lifo_stack, guard)
                rem_ms = guard.remaining_ms(spec.timeout_ms, expired_message="Timed out before cold Tier 1 call.")
            except TaskCancelledException as exc:
                return (RemoteCallOutcome(was_accepted=False, error_code=exc.detail.code, error_message=exc.detail.message), None)
            except YscbError as exc:
                is_lost = exc.detail.code == ErrorCode.WORKER_CRASHED
                return (RemoteCallOutcome(was_accepted=False, transport_lost=is_lost, error_code=exc.detail.code, error_message=exc.detail.message), None)
            if not handle.try_enter_call(spec.turn_id, spec.call_tree_id, allow_reentrant=True):
                continue
            self._notify_env_touch_used(handle)
            return _invoke_worker_handle_with_taint(
                handle, wire_payload, spec, rem_ms, lambda h=handle: self._detach_turn_handle(hkey, h), drain_wait_sec=10.0,
            )
        return (RemoteCallOutcome(was_accepted=False, transport_lost=True, error_code=ErrorCode.WORKER_CRASHED), None)

    def _detach_turn_handle(self, hkey: str, handle: _ActiveWorkerHandle) -> None:
        """入句柄鍵與故障句柄 -> 持_lock自冷回合句柄表移除失聯或中毒Worker -> 回None。"""
        with self._lock:
            cur = self._handles.get(hkey)
            if cur is not None and cur.handle is handle:
                self._handles.pop(hkey, None)

    def _acquire_turn_handle(
        self, hkey: str, gkey: str, spec: WorkerCallSpec, lifo_stack: LifoResourceStack, guard: DeadlineGuard,
    ) -> _ActiveWorkerHandle:
        """入句柄鍵、群組鍵、呼叫規格與LIFO堆疊 -> 持群組鎖複用同指紋冷Worker或衍生新進程並掛載LIFO關閉器 -> 回句柄。"""
        cur_sdk_cat = self._current_sdk_catalog()
        target_fp = _compute_group_desc_fingerprint(spec.group_descriptors, cur_sdk_cat)
        with self._lock:
            fast_entry = self._handles.get(hkey)
            if fast_entry is not None and fast_entry.handle.is_alive and fast_entry.handle.boot_fingerprint == target_fp:
                return fast_entry.handle
            glk = self._group_locks.setdefault(hkey, threading.Lock())
        _acquire_lock_interruptible(glk, guard)
        try:
            with self._lock:
                existing_entry = self._handles.get(hkey)
                if existing_entry is not None and existing_entry.handle.is_alive and existing_entry.handle.boot_fingerprint == target_fp:
                    return existing_entry.handle
                stale_entry = self._handles.pop(hkey, None)
            if stale_entry is not None:
                stale_diags = self._retire_cold_handle(stale_entry, lifo_stack, grace_sec=0.4)
                self._emit_async_diags(stale_diags)
            tag_prefix = f"cold_venv.{hkey}.{uuid.uuid4().hex[:6]}"
            bd = self._current_bound_dialect()
            spawned = _spawn_connected_worker(
                workspace_root=self._workspace_root, descriptors=spec.group_descriptors, master_callback_handler=self._callback_handler,
                opts=_WorkerSpawnOpts(
                    f"cold_{gkey}",
                    is_hot=False,
                    on_module_init=lambda h, mid: _push_cold_module_lifo(tag_prefix, h, mid, lifo_stack),
                    host_dir=self._host_dir,
                    bound_dialect=bd,
                    env_lease_acquire=self._env_lease_acquire,
                    daemon_boot_id=self._daemon_boot_id,
                    flight_log_config=self._flight_log_config,
                    cache_dir=self._cache_dir,
                    sdk_catalog=cur_sdk_cat,
                ),
                guard=guard,
            )
            try:
                with self._lock:
                    self._handles[hkey] = _ColdGroupHandleEntry(group_key=gkey, handle=spawned, tag_prefix=tag_prefix)
                lifo_stack.push_diagnostic_closeable(tag_prefix, lambda: self._close_turn_handle(hkey, spawned))
                return spawned
            except BaseException:
                spawned.kill_immediately()
                raise
        finally:
            glk.release()

    def _close_turn_handle(self, hkey: str, handle: _ActiveWorkerHandle) -> tuple[ErrorDetail, ...]:
        """入句柄鍵與句柄 -> Turn結束LIFO回呼時移除句柄並優雅發送STOP回收子進程 -> 回診斷元組。"""
        with self._lock:
            cur = self._handles.get(hkey)
            if cur is not None and cur.handle is handle:
                self._handles.pop(hkey, None)
            if hkey not in self._handles:
                self._group_locks.pop(hkey, None)
        return handle.shutdown(grace_sec=0.4)

    def _run_ephemeral_tty(
        self, spec: WorkerCallSpec, lifo_stack: LifoResourceStack,
    ) -> tuple[RemoteCallOutcome, Optional[threading.Event]]:
        """入WorkerCallSpec與LIFO堆疊 -> 衍生繼承標準流之一次性Tier1子進程執行互動任務並於結束即關 -> 回(結果, 停止事件)。"""
        try:
            gkey_base, guard, wire_payload = _prepare_worker_call(spec)
        except YscbError as exc:
            return (RemoteCallOutcome(was_accepted=False, error_code=exc.detail.code, error_message=exc.detail.message), None)
        eph_key = f"oneshot_{gkey_base}_{uuid.uuid4().hex[:6]}"
        tag_prefix = f"cold_tty.{eph_key}"
        try:
            bd = self._current_bound_dialect()
            handle = _spawn_connected_worker(
                workspace_root=self._workspace_root, descriptors=spec.group_descriptors, master_callback_handler=self._callback_handler,
                opts=_WorkerSpawnOpts(
                    eph_key,
                    is_hot=False,
                    inherit_tty=True,
                    on_module_init=lambda h, mid: _push_cold_module_lifo(tag_prefix, h, mid, lifo_stack),
                    host_dir=self._host_dir,
                    bound_dialect=bd,
                    env_lease_acquire=self._env_lease_acquire,
                    daemon_boot_id=self._daemon_boot_id,
                    flight_log_config=self._flight_log_config,
                    cache_dir=self._cache_dir,
                    sdk_catalog=self._current_sdk_catalog(),
                ),
                guard=guard,
            )
            try:
                with self._lock:
                    self._handles[eph_key] = _ColdGroupHandleEntry(
                        group_key=gkey_base,
                        handle=handle,
                        tag_prefix=tag_prefix,
                    )
                lifo_stack.push_diagnostic_closeable(tag_prefix, lambda: self._close_turn_handle(eph_key, handle))
                rem_ms = guard.remaining_ms(spec.timeout_ms, expired_message="Timed out before TTY Tier 1 call.")
            except BaseException:
                with self._lock:
                    self._handles.pop(eph_key, None)
                handle.kill_immediately()
                raise
        except TaskCancelledException as exc:
            return (RemoteCallOutcome(was_accepted=False, error_code=exc.detail.code, error_message=exc.detail.message), None)
        except YscbError as exc:
            is_lost = exc.detail.code == ErrorCode.WORKER_CRASHED
            return (RemoteCallOutcome(was_accepted=False, transport_lost=is_lost, error_code=exc.detail.code, error_message=exc.detail.message), None)
        if not handle.try_enter_call(spec.turn_id, spec.call_tree_id, allow_reentrant=True):
            return (RemoteCallOutcome(was_accepted=False, transport_lost=True, error_code=ErrorCode.WORKER_CRASHED), None)
        self._notify_env_touch_used(handle)
        return _invoke_worker_handle_with_taint(
            handle,
            wire_payload,
            spec,
            rem_ms,
            lambda h=handle: self._detach_turn_handle(eph_key, h),
            drain_wait_sec=10.0,
        )
