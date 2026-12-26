"""職責:--approve權杖庫與4x3守門
信任:token/JSON強制SHA-256綁定
並發:FileLock護0o600即焚
"""

from __future__ import annotations

from dataclasses import dataclass
import hmac
import io
import re
import secrets
import sys
import time
from typing import Final, Mapping, Optional, Sequence

from core.execution.runtime import LOCKS_SUBDIR, SecurityTier
import core.filesystem.fs as _fs
from core.foundation import (
    DataclassCodec,
    ErrorCode,
    HostPath,
    IS_WINDOWS,
    JsonObject,
    MutableJsonObject,
    TaskId,
    YscbError,
    clamp_positive_sec,
    require_pure_bool,
    require_pure_str,
    require_typed_frozenset,
    require_typed_tuple,
    safe_real_to_float,
)
from core.surface.cli.caller_mode import CallerMode, CliInputStream, CliOutputStream

if not IS_WINDOWS:
    import termios

    _TERMIOS_ERROR: Final[type[Exception]] = termios.error
else:
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _TERMIOS_ERROR = OSError
    _APPROVAL_K32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _WIN_FLUSH_CONSOLE_INPUT_BUFFER = _APPROVAL_K32.FlushConsoleInputBuffer
    _WIN_FLUSH_CONSOLE_INPUT_BUFFER.argtypes = (wintypes.HANDLE,)
    _WIN_FLUSH_CONSOLE_INPUT_BUFFER.restype = wintypes.BOOL

_PENDING_APPROVALS_FILENAME: Final[str] = "pending_approvals.json"
_APPROVAL_LOCK_FILENAME: Final[str] = "pending_approvals.lock"
_DEFAULT_APPROVAL_TTL_SEC: Final[float] = 300.0


@dataclass(frozen=True, slots=True)
class PendingApprovalRecord:
    """權杖DTO;驗hex、64碼雜湊與正效期"""

    token: str
    task_id: TaskId
    args_hash: str
    expires_at_epoch: float
    summary: str = ""

    def __post_init__(self) -> None:
        """入()->驗hex/id/雜湊/效期->無|拋錯"""
        tok = require_pure_str(self.token, "PendingApprovalRecord.token", non_empty=True)
        if len(tok) < 6 or len(tok) > 32 or not all(ch in "0123456789abcdef" for ch in tok):
            raise ValueError(f"Invalid approval token hex format: {self.token!r}")
        if not isinstance(self.task_id, TaskId):
            raise ValueError(f"PendingApprovalRecord.task_id must be TaskId, got {self.task_id!r}")
        ah = require_pure_str(self.args_hash, "PendingApprovalRecord.args_hash", non_empty=True)
        if len(ah) != 64:
            raise ValueError(f"PendingApprovalRecord.args_hash must be 64-char SHA-256 hex, got {ah!r}")
        exp = safe_real_to_float(self.expires_at_epoch, label="expires_at_epoch")
        if exp <= 0.0:
            raise ValueError("PendingApprovalRecord.expires_at_epoch must be > 0")
        object.__setattr__(self, "expires_at_epoch", exp)
        require_pure_str(self.summary, "PendingApprovalRecord.summary")

    def to_json_dict(self) -> JsonObject:
        """入()->轉JSON映射->回dict"""
        return {
            "token": self.token,
            "task_id": self.task_id.value,
            "args_hash": self.args_hash,
            "expires_at_epoch": self.expires_at_epoch,
            "summary": self.summary,
        }

    @classmethod
    def try_from_json(cls, doc: object) -> Optional[PendingApprovalRecord]:
        """入doc->解析損毀回None->回紀錄|None"""
        if not isinstance(doc, Mapping):
            return None
        try:
            raw_tok = require_pure_str(doc.get("token"), "token", non_empty=True)
            raw_tid = TaskId(require_pure_str(doc.get("task_id"), "task_id", non_empty=True))
            raw_ah = require_pure_str(doc.get("args_hash"), "args_hash", non_empty=True)
            raw_exp = safe_real_to_float(doc.get("expires_at_epoch"), label="expires_at_epoch")
            raw_sum = require_pure_str(doc.get("summary", ""), "summary")
            return cls(
                token=raw_tok,
                task_id=raw_tid,
                args_hash=raw_ah,
                expires_at_epoch=raw_exp,
                summary=raw_sum,
            )
        except (TypeError, ValueError):
            return None


@dataclass(frozen=True, slots=True)
class SecurityGateResult:
    """守門結果DTO;保TaskId集"""

    approval_scope: frozenset[TaskId] = frozenset()

    def __post_init__(self) -> None:
        """入()->驗frozenset->無|拋錯"""
        object.__setattr__(
            self,
            "approval_scope",
            require_typed_frozenset(self.approval_scope, TaskId, "SecurityGateResult.approval_scope"),
        )


def compute_approval_args_hash(task_id: TaskId, normalized_input: JsonObject) -> str:
    """入id/in->算SHA-256->回str"""
    if not isinstance(task_id, TaskId):
        raise TypeError(f"task_id must be TaskId, got {type(task_id).__name__}")
    envelope: JsonObject = {
        "normalized_input": normalized_input,
        "task_id": task_id.value,
    }
    return DataclassCodec.canonical_hash(envelope)


class ApprovalTokenStore:
    """單次權杖庫;綁路徑、FileLock與TTL"""

    def __init__(self, cache_dir: HostPath, *, ttl_sec: float = _DEFAULT_APPROVAL_TTL_SEC) -> None:
        """入dir/ttl->解析路徑->無"""
        if not isinstance(cache_dir, HostPath):
            raise TypeError(f"cache_dir must be HostPath, got {type(cache_dir).__name__}")
        self._ttl_sec = clamp_positive_sec(ttl_sec, min_sec=1.0, max_sec=86400.0, default_sec=_DEFAULT_APPROVAL_TTL_SEC)
        self._store_path = _fs.resolve_contained_subpath(cache_dir, "core", _PENDING_APPROVALS_FILENAME)
        self._lock_path = _fs.resolve_contained_subpath(cache_dir, LOCKS_SUBDIR, _APPROVAL_LOCK_FILENAME)

    def _load_active_locked(self, now_epoch: float) -> tuple[dict[str, PendingApprovalRecord], bool]:
        """入now/鎖->剔損毀過期->回dict與dirty"""
        raw_doc = _fs.read_json_dict(self._store_path)
        if raw_doc is None:
            return ({}, False)
        raw_tokens = raw_doc.get("tokens")
        if not isinstance(raw_tokens, Mapping):
            return ({}, True)
        active: dict[str, PendingApprovalRecord] = {}
        dirty = False
        for key, item in raw_tokens.items():
            rec = PendingApprovalRecord.try_from_json(item)
            if rec is None or rec.token != key or rec.expires_at_epoch <= now_epoch:
                dirty = True
                continue
            active[rec.token] = rec
        return (active, dirty)

    def _save_active_locked(self, active: Mapping[str, PendingApprovalRecord]) -> None:
        """入active/鎖->0o600寫JSON->無"""
        tokens_obj: MutableJsonObject = {
            tok: rec.to_json_dict() for tok, rec in sorted(active.items())
        }
        _fs.atomic_write_json(self._store_path, {"schema_version": 1, "tokens": tokens_obj}, file_mode=0o600)

    def issue_token(
        self,
        task_id: TaskId,
        normalized_input: JsonObject,
        *,
        summary: str = "",
        now_epoch: Optional[float] = None,
    ) -> PendingApprovalRecord:
        """入id/in->鎖簽發token->回紀錄"""
        eff_now = time.time() if now_epoch is None else safe_real_to_float(now_epoch, label="now_epoch")
        args_hash = compute_approval_args_hash(task_id, normalized_input)
        lock = _fs.FileLock(self._lock_path, allow_transitions=False)
        lock.acquire(timeout_sec=5.0)
        try:
            active, _ = self._load_active_locked(eff_now)
            tok = secrets.token_hex(4)
            while tok in active:
                tok = secrets.token_hex(4)
            rec = PendingApprovalRecord(
                token=tok,
                task_id=task_id,
                args_hash=args_hash,
                expires_at_epoch=eff_now + self._ttl_sec,
                summary=require_pure_str(summary, "summary"),
            )
            active[tok] = rec
            self._save_active_locked(active)
            return rec
        finally:
            lock.release()

    def consume_token(
        self,
        token: str,
        task_id: TaskId,
        normalized_input: JsonObject,
        *,
        now_epoch: Optional[float] = None,
    ) -> PendingApprovalRecord:
        """入tok/id/in->鎖驗雜湊焚毀->回紀錄|拋錯"""
        clean_tok = require_pure_str(token, "approve token", non_empty=True).strip().lower()
        eff_now = time.time() if now_epoch is None else safe_real_to_float(now_epoch, label="now_epoch")
        expected_hash = compute_approval_args_hash(task_id, normalized_input)
        lock = _fs.FileLock(self._lock_path, allow_transitions=False)
        lock.acquire(timeout_sec=5.0)
        try:
            raw_doc = _fs.read_json_dict(self._store_path)
            raw_map = raw_doc.get("tokens") if isinstance(raw_doc, Mapping) else None
            raw_entry = raw_map.get(clean_tok) if isinstance(raw_map, Mapping) else None
            matched_raw = PendingApprovalRecord.try_from_json(raw_entry)

            active, dirty = self._load_active_locked(eff_now)
            if matched_raw is not None and matched_raw.expires_at_epoch <= eff_now:
                if dirty:
                    self._save_active_locked(active)
                raise YscbError(
                    ErrorCode.SECURITY_GATED,
                    f"Approval token '{clean_tok}' for '{task_id}' has expired.",
                    remediation="Re-run the command without --approve to request a fresh single-use token.",
                    source_task=task_id.value,
                )

            rec = active.get(clean_tok)
            if rec is None:
                if dirty:
                    self._save_active_locked(active)
                raise YscbError(
                    ErrorCode.SECURITY_GATED,
                    f"Invalid or already consumed --approve token '{clean_tok}' for '{task_id}'.",
                    remediation="Request a fresh single-use authorization token and ask the developer for approval.",
                    source_task=task_id.value,
                )

            if rec.task_id != task_id or not hmac.compare_digest(rec.args_hash, expected_hash):
                # Why: 常數時間驗雜湊錯配即焚
                del active[clean_tok]
                self._save_active_locked(active)
                raise YscbError(
                    ErrorCode.SECURITY_GATED,
                    f"Approval token '{clean_tok}' does not match target task '{task_id}' or normalized arguments.",
                    remediation="Tokens are bound to exact (task_id, normalized_input); issue a new token for modified arguments.",
                    source_task=task_id.value,
                )

            del active[clean_tok]
            self._save_active_locked(active)
            return rec
        finally:
            lock.release()


def _read_verified_tty_line(
    stdin_stream: Optional[CliInputStream],
    stderr_stream: Optional[CliOutputStream],
    prompt: str,
    *,
    task_id: TaskId,
) -> str:
    """入選配輸入流、錯誤輸出流、提示詞與TaskId -> 缺省回退sys.stdin/sys.stderr後驗真實TTY並於POSIX安全清空輸入佇列再印提示讀單行 -> 回修剪字串或拋SECURITY_GATED。"""
    eff_stdin: Optional[CliInputStream] = sys.stdin if stdin_stream is None else stdin_stream
    eff_stderr: Optional[CliOutputStream] = sys.stderr if stderr_stream is None else stderr_stream
    is_tty = False
    if eff_stdin is not None:
        try:
            is_tty = bool(eff_stdin.isatty())
        except (OSError, ValueError, AttributeError):
            is_tty = False
    if eff_stdin is None or not is_tty:
        raise YscbError(
            ErrorCode.SECURITY_GATED,
            f"Interactive human TTY input is required for '{task_id}'.",
            remediation="Execute this command directly in an interactive human terminal.",
            source_task=task_id.value,
        )
    if eff_stdin is sys.stdin or isinstance(eff_stdin, io.IOBase):
        if not IS_WINDOWS:
            try:
                if isinstance(eff_stdin, io.IOBase):
                    termios.tcflush(eff_stdin.fileno(), termios.TCIFLUSH)
            except (OSError, ValueError, AttributeError, io.UnsupportedOperation, _TERMIOS_ERROR):
                pass
        else:
            try:
                if isinstance(eff_stdin, io.IOBase):
                    _WIN_FLUSH_CONSOLE_INPUT_BUFFER(wintypes.HANDLE(msvcrt.get_osfhandle(eff_stdin.fileno())))
            except (OSError, ValueError, AttributeError, io.UnsupportedOperation):
                pass
    if eff_stderr is not None:
        try:
            eff_stderr.write(prompt)
            eff_stderr.flush()
        except OSError as exc:
            raise YscbError(
                ErrorCode.SECURITY_GATED,
                f"Interactive terminal output stream closed before confirming '{task_id}': {exc}",
                source_task=task_id.value,
            ) from exc
    try:
        return eff_stdin.readline().strip()
    except (OSError, EOFError) as exc:
        raise YscbError(
            ErrorCode.SECURITY_GATED,
            f"Interactive terminal input interrupted while confirming '{task_id}': {exc}",
            source_task=task_id.value,
        ) from exc


def _extract_critical_confirm_phrase(normalized_input: JsonObject) -> str:
    """入in->取模組名或CONFIRM->回str"""
    raw_mods = normalized_input.get("modules")
    if isinstance(raw_mods, list) and len(raw_mods) == 1 and type(raw_mods[0]) is str and raw_mods[0].strip():
        return raw_mods[0].strip()
    raw_mod = normalized_input.get("module")
    if type(raw_mod) is str and raw_mod.strip():
        return raw_mod.strip()
    return "CONFIRM"


def evaluate_security_gate(
    *,
    task_id: TaskId,
    security_tier: SecurityTier,
    caller_mode: CallerMode,
    normalized_input: JsonObject,
    summary: str,
    token_store: ApprovalTokenStore,
    approve_token: Optional[str] = None,
    allow_noninteractive_approve: bool = True,
    ci_approve_gated: bool = False,
    stdin_stream: Optional[CliInputStream] = None,
    stderr_stream: Optional[CliOutputStream] = None,
    canonical_command: Optional[str] = None,
    gated_allow_patterns: Sequence[str] = (),
) -> SecurityGateResult:
    """入等級/mode/庫/正規命令與白名單正則->跑4x3守門與條件直通->回結果|拋錯"""
    require_pure_bool(allow_noninteractive_approve, "allow_noninteractive_approve")
    require_pure_bool(ci_approve_gated, "ci_approve_gated")
    if canonical_command is not None:
        require_pure_str(canonical_command, "canonical_command")
    allow_pats = require_typed_tuple(gated_allow_patterns, str, "gated_allow_patterns")

    if security_tier in (SecurityTier.SAFE, SecurityTier.CONDITIONAL):
        if approve_token is not None:
            _ = token_store.consume_token(approve_token, task_id, normalized_input)
        return SecurityGateResult()

    # Why: CRITICAL限HUMAN_TTY
    if security_tier == SecurityTier.CRITICAL:
        if approve_token is not None:
            try:
                _ = token_store.consume_token(approve_token, task_id, normalized_input)
            except YscbError:
                pass
            raise YscbError(
                ErrorCode.SECURITY_GATED,
                f"[CRITICAL] Task '{task_id}' ({summary}) forbids '--approve' tokens and requires interactive human confirmation.",
                remediation="Run this CRITICAL command without '--approve' directly in an interactive human terminal.",
                source_task=task_id.value,
            )
        if caller_mode != CallerMode.HUMAN_TTY:
            raise YscbError(
                ErrorCode.SECURITY_GATED,
                (
                    f"[CRITICAL] Task '{task_id}' ({summary}) permanently mutates or deletes protected data "
                    f"and is hard-blocked in {caller_mode.value} mode."
                ),
                remediation="Ask the human developer to run this CRITICAL command directly in an interactive terminal.",
                source_task=task_id.value,
            )
        phrase = _extract_critical_confirm_phrase(normalized_input)
        answer = _read_verified_tty_line(
            stdin_stream,
            stderr_stream,
            (
                f"[CRITICAL WARNING] Task '{task_id}': {summary}\n"
                f"Type '{phrase}' to confirm permanent execution (Enter to cancel): "
            ),
            task_id=task_id,
        )
        if answer != phrase:
            raise YscbError(
                ErrorCode.SECURITY_GATED,
                f"CRITICAL confirmation aborted for '{task_id}' (expected '{phrase}').",
                source_task=task_id.value,
            )
        return SecurityGateResult(approval_scope=frozenset({task_id}))

    if approve_token is None and canonical_command:
        for pat in allow_pats:
            if not pat:
                continue
            try:
                if re.fullmatch(pat, canonical_command) is not None:
                    return SecurityGateResult(approval_scope=frozenset({task_id}))
            except re.error:
                continue

    if caller_mode == CallerMode.CI_PIPELINE and ci_approve_gated and approve_token is None:
        return SecurityGateResult(approval_scope=frozenset({task_id}))

    if caller_mode == CallerMode.CI_PIPELINE and approve_token is None and not ci_approve_gated:
        raise YscbError(
            ErrorCode.SECURITY_GATED,
            f"[GATED] Task '{task_id}' ({summary}) is blocked by default in CI_PIPELINE mode.",
            remediation="Set YSCB_CI_APPROVE_GATED=1 or security.ci_approve_gated=true when explicitly authorized.",
            source_task=task_id.value,
        )

    if caller_mode != CallerMode.HUMAN_TTY and not allow_noninteractive_approve:
        if approve_token is not None:
            try:
                _ = token_store.consume_token(approve_token, task_id, normalized_input)
            except YscbError:
                pass
        raise YscbError(
            ErrorCode.SECURITY_GATED,
            f"[GATED] Non-interactive --approve is disabled by policy for '{task_id}'.",
            remediation="Execute this GATED command directly from an interactive human terminal.",
            source_task=task_id.value,
        )

    if approve_token is not None:
        _ = token_store.consume_token(approve_token, task_id, normalized_input)
        return SecurityGateResult(approval_scope=frozenset({task_id}))

    if caller_mode == CallerMode.HUMAN_TTY:
        reply = _read_verified_tty_line(
            stdin_stream,
            stderr_stream,
            f"[GATED] Task '{task_id}': {summary}\nProceed? [y/N]: ",
            task_id=task_id,
        ).lower()
        if reply not in ("y", "yes"):
            raise YscbError(
                ErrorCode.SECURITY_GATED,
                f"User declined GATED confirmation for '{task_id}'.",
                source_task=task_id.value,
            )
        return SecurityGateResult(approval_scope=frozenset({task_id}))

    if caller_mode == CallerMode.CI_PIPELINE:
        if ci_approve_gated:
            return SecurityGateResult(approval_scope=frozenset({task_id}))
        raise YscbError(
            ErrorCode.SECURITY_GATED,
            f"[GATED] Task '{task_id}' ({summary}) is blocked by default in CI_PIPELINE mode.",
            remediation="Set YSCB_CI_APPROVE_GATED=1 or security.ci_approve_gated=true when explicitly authorized.",
            source_task=task_id.value,
        )

    issued = token_store.issue_token(task_id, normalized_input, summary=summary)
    canon_line = f"Command: {canonical_command}\n" if canonical_command else ""
    raise YscbError(
        ErrorCode.SECURITY_GATED,
        (
            f"[GATED] Task '{task_id}' requires explicit developer authorization.\n"
            f"Impact: {summary or task_id.value}\n"
            f"{canon_line}"
            f"Ask the developer for permission first, then re-run once with --approve={issued.token} "
            "(valid for 300s, single-use)."
        ),
        remediation=f"Obtain developer approval and re-execute with --approve={issued.token}",
        source_task=task_id.value,
    )
