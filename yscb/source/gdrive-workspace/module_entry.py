"""L4 declarative module entrypoint for gdrive-workspace 2.0 (5 CLI commands, event & periodic watchers)."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import re
import time
from typing import Annotated, Final, Optional, Protocol, Sequence, runtime_checkable

from core.surface.sdk import (
    CONFIG_CHANGED_EVENT,
    CORE_CONFIG_SET_REF,
    SPACE_UPDATED_EVENT,
    Arg,
    ConcurrencyMode,
    ConfigSetInput,
    DispatchMode,
    Empty,
    ErrorCode,
    HealthCheckInput,
    HealthCheckItem,
    HealthCheckResult,
    HumanRenderable,
    Module,
    ModuleDatabase,
    ModuleEnv,
    Option,
    SecurityTier,
    SpaceUpdatedEventPayload,
    TaskContext,
    YscbError,
    on_event,
    periodic,
    task,
)
from yscb.gcp_support.sdk import GcpTransport

from gdrive_workspace._prof import prof_scope
from gdrive_workspace.classifier import extract_folder_id
from gdrive_workspace.config import (
    DRIVE_FOLDER_MIME,
    REMOTE_QUARANTINE_DIR,
    STATE_DB_URI,
    SYNC_SPACE_ID,
    SYNC_SPACE_NAME,
    UPLOAD_SESSION_EXPIRY_DAYS,
    WATCH_INTERVAL_SEC,
    GdriveWorkspaceConfig,
)
from gdrive_workspace.drive_client import DriveClient
from gdrive_workspace.quarantine import clean_local_quarantine
from gdrive_workspace.reconciler import run_reconcile
from gdrive_workspace.remote_guide import ensure_remote_repo_scaffold
from gdrive_workspace.scanner import load_cached_remote_folders
from gdrive_workspace.status_projector import compute_status_with_details
from gdrive_workspace.state_store import (
    STATE_DB_MIGRATIONS,
    clean_expired_upload_sessions,
    enforce_rebind_fence,
    initialize_watermarks,
    load_tracked_remote_file_ids,
    open_state_db,
    read_watermarks_snapshot,
    rebind_watermarks,
    update_sync_watermarks,
)
from gdrive_workspace.watcher import AncestryNoiseFilter, poll_drive_changes
from gdrive_workspace.vscode_dtos import (
    StatusBarBadgeResponse,
    ViewTreeResponse,
    WorkspaceDiagnosticsResponse,
)
from gdrive_workspace.vscode_providers import (
    build_diagnostics_response,
    build_status_bar_response,
    build_workspace_view_response,
    persist_last_sync_conflicts,
    refresh_vscode_snapshots,
)
from sdk import (
    CleanInput,
    CleanOutput,
    StatusInput,
    StatusOutput,
    SyncInput,
    SyncOutput,
)


@dataclass(frozen=True, slots=True)
class SyncCliInput:
    """CLI input for 'yscb gdrive-workspace sync'."""

    paths: Annotated[tuple[str, ...], Arg(summary="Optional relative paths to sync")] = ()
    pull: Annotated[bool, Option(summary="Read-only remote pull (never modifies Google Drive)")] = False
    push: Annotated[bool, Option(summary="Read-only local push (never modifies local workspace)")] = False
    prefer: Annotated[Optional[str], Option(summary="Conflict winner: 'local' or 'remote'")] = None
    delete: Annotated[bool, Option(summary="Directly delete instead of moving to quarantine")] = False
    dry_run: Annotated[bool, Option(summary="Preview sync plan without mutating local or remote state")] = False
    confirm_large: Annotated[bool, Option(summary="Confirm large upload (>500 files or >500 MiB)")] = False


@dataclass(frozen=True, slots=True)
class WatchCliInput:
    """CLI input for 'yscb gdrive-workspace watch [on|off|toggle]'."""

    mode: Annotated[Optional[str], Arg(summary="Optional mode: 'on', 'off', or 'toggle'")] = None


@dataclass(frozen=True, slots=True)
class WatchOutput(HumanRenderable):
    """Structured output for 'yscb gdrive-workspace watch'."""

    watch_enabled: bool
    last_full_sync_ms: int
    changes_page_token_set: bool
    watch_paused_reason: str = ""
    warnings: tuple[str, ...] = ()

    def render_text(self) -> str:
        paused_part = f" paused_reason={self.watch_paused_reason!r}" if self.watch_paused_reason else ""
        lines = [
            f"[gdrive-workspace watch] enabled={self.watch_enabled}{paused_part} "
            f"last_full_sync_ms={self.last_full_sync_ms} cursor_ready={self.changes_page_token_set}"
        ]
        for w in self.warnings:
            lines.append(f"  [WARN] {w}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class InitCliInput:
    """CLI input for 'yscb gdrive-workspace init <folder_id_or_url>'."""

    folder: Annotated[str, Arg(summary="Google Drive root folder ID or URL")]
    local: Annotated[bool, Option(summary="Write root_folder_id to machine-local config.local.json")] = False
    rebind: Annotated[bool, Option(summary="Safely reset baselines/sessions when switching to a different Drive folder")] = False


@dataclass(frozen=True, slots=True)
class InitOutput(HumanRenderable):
    """Structured output for 'yscb gdrive-workspace init'."""

    root_folder_id: str
    drive_id: str
    repo_folder_id: str
    main_folder_id: str
    quarantine_folder_id: str
    repo_dir: str
    default_branch: str
    rebound: bool
    notes: tuple[str, ...] = ()

    def render_text(self) -> str:
        tag = " (REBOUND)" if self.rebound else ""
        lines = [
            f"[gdrive-workspace init{tag}] Bound root_folder_id={self.root_folder_id} "
            f"drive_id={self.drive_id or '(my-drive)'} "
            f"repo={self.repo_dir}({self.repo_folder_id}) "
            f"base={self.default_branch}({self.main_folder_id}) "
            f"quarantine={self.quarantine_folder_id}"
        ]
        for note in self.notes:
            lines.append(f"  [INFO] {note}")
        return "\n".join(lines)


_BATCH_STAMP_RE: Final[re.Pattern[str]] = re.compile(r"^(\d{8}_\d{6})(?:_|$)")


def _is_remote_trash_entry_expired(entry_name: str, modified_time: str, created_time: str, *, days: int, cutoff_epoch: float, cutoff_stamp: str) -> bool:
    """Safely determine whether a .trash/ entry is older than the retention window without naive string comparison."""
    if days <= 0:
        return True
    m = _BATCH_STAMP_RE.match(entry_name)
    if m is not None:
        return m.group(1) <= cutoff_stamp
    raw_ts = modified_time or created_time
    if not raw_ts:
        return False
    try:
        iso = raw_ts[:-1] + "+00:00" if raw_ts.endswith("Z") else raw_ts
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp() <= cutoff_epoch
    except ValueError:
        return False


def _map_sync_space_updated(payloads: Sequence[SpaceUpdatedEventPayload]) -> Optional[Empty]:
    """Wake background sync when the /gdws_sync union space or any <owner>/gdws_sync member changes."""
    suffix = f"/{SYNC_SPACE_NAME}"
    for payload in payloads:
        for sid in payload.spaces:
            sid_s = str(sid)
            if sid_s == SYNC_SPACE_ID or sid_s.endswith(suffix):
                return Empty()
    return None


def _unwrap_core_config_set(ctx: TaskContext, *, key: str, value: str, local: bool) -> None:
    out = ctx.call(
        CORE_CONFIG_SET_REF,
        ConfigSetInput(module="gdrive-workspace", key=key, value=value, local=local),
    )
    if not out.ok:
        if out.error is not None:
            out.error.raise_as_exception()
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Failed to update gdrive-workspace.{key}.")


def _probe_gcp_auth_readiness(ctx: TaskContext) -> tuple[bool, int, str]:
    """Pure local read-only probe of gcp-support.auth.status (zero network calls)."""
    try:
        out = ctx.call("gcp-support.auth.status", {})
    except YscbError:
        return (False, 0, "gcp-support.auth.status unavailable")
    if not out.ok or not isinstance(out.value, Mapping):
        return (False, 0, "gcp-support credentials not ready")
    val = out.value
    client_ok = bool(val.get("client_configured"))
    creds_ok = bool(val.get("credentials_present"))
    missing = val.get("missing_scopes")
    has_missing = isinstance(missing, (list, tuple)) and len(missing) > 0
    exp_raw = val.get("expires_at_ms")
    expires_at_ms = int(exp_raw) if isinstance(exp_raw, int) else 0
    if client_ok and creds_ok and not has_missing:
        return (True, expires_at_ms, "")
    if not client_ok:
        return (False, expires_at_ms, "GCP OAuth client_secret.json not configured")
    if not creds_ok:
        return (False, expires_at_ms, "GCP OAuth credentials missing")
    return (False, expires_at_ms, "GCP OAuth credentials missing required scopes")


_MAX_SEEN_LARGE_WARNINGS: Final[int] = 512


@dataclass(frozen=True, slots=True)
class _WatchAuthPauseState:
    """Immutable watch auth-pause state swapped atomically via a single reference."""

    paused: bool = False
    reason: str = ""
    ready: bool = False
    expires_ms: int = 0


_UNPAUSED_WATCH_STATE: Final[_WatchAuthPauseState] = _WatchAuthPauseState()


class _BoundedWarningCache:
    """Bounded FIFO deduplication cache backed by dict + deque."""

    __slots__ = ("_max_entries", "_seen", "_order")

    def __init__(self, max_entries: int = _MAX_SEEN_LARGE_WARNINGS) -> None:
        self._max_entries = max(1, max_entries)
        self._seen: dict[tuple[str, int], None] = {}
        self._order: deque[tuple[str, int]] = deque()

    def record_if_new(self, key: tuple[str, int]) -> bool:
        if key in self._seen:
            return False
        while len(self._order) >= self._max_entries:
            oldest = self._order.popleft()
            self._seen.pop(oldest, None)
        self._seen[key] = None
        self._order.append(key)
        return True

    def __len__(self) -> int:
        return len(self._seen)

    def __contains__(self, key: object) -> bool:
        return key in self._seen


@runtime_checkable
class _ResultWithData(Protocol):
    """Structural protocol for SystemResultView-like objects exposing a data mapping."""

    @property
    def data(self) -> Mapping[str, object]: ...


def _extract_daemon_online(payload: object) -> Optional[bool]:
    """Unpack online flag from core.daemon.status SystemResultView or dict payload."""
    data: object = None
    if isinstance(payload, Mapping):
        nested = payload.get("data")
        data = nested if isinstance(nested, Mapping) else payload
    elif isinstance(payload, _ResultWithData):
        data = payload.data
    if isinstance(data, Mapping):
        return bool(data.get("online"))
    return None


class GdriveWorkspaceModule(Module):
    """Declarative Core 2.0 module for gdrive-workspace 2.0."""

    id = "gdrive-workspace"
    description = "Low-friction Google Drive collaborative workspace with Model B+ large-file routing, monotonic fast-forward reconciliation, and symmetric quarantine"
    config_type = GdriveWorkspaceConfig

    def __init__(self, *, transport: Optional[GcpTransport] = None) -> None:
        self._custom_transport: Optional[GcpTransport] = transport
        self._db: Optional[ModuleDatabase] = None
        self._ancestry: Optional[AncestryNoiseFilter] = None
        self._seen_large_warnings = _BoundedWarningCache()
        self._watch_auth_state: _WatchAuthPauseState = _UNPAUSED_WATCH_STATE

    @property
    def _watch_auth_paused(self) -> bool:
        return self._watch_auth_state.paused

    @property
    def _watch_paused_reason(self) -> str:
        return self._watch_auth_state.reason

    def _pause_watch_on_auth(self, ctx: TaskContext, reason: str) -> None:
        ready, exp_ms, _ = _probe_gcp_auth_readiness(ctx)
        next_state = _WatchAuthPauseState(paused=True, reason=reason, ready=ready, expires_ms=exp_ms)
        self._watch_auth_state = next_state
        refresh_vscode_snapshots(ctx, watch_paused_reason=next_state.reason, db=self._db)

    def _clear_watch_auth_pause(self) -> None:
        self._watch_auth_state = _UNPAUSED_WATCH_STATE

    def _maybe_resume_watch_auth(self, ctx: TaskContext) -> bool:
        cur = self._watch_auth_state
        if not cur.paused:
            return True
        ready, exp_ms, _ = _probe_gcp_auth_readiness(ctx)
        if ready and ((not cur.ready) or (exp_ms != cur.expires_ms)):
            self._watch_auth_state = _UNPAUSED_WATCH_STATE
            refresh_vscode_snapshots(ctx, watch_paused_reason="", db=self._db)
            ctx.logger.info("gdrive-workspace background watch resumed after GCP credential refresh.")
            return True
        return False

    def on_init(self, env: ModuleEnv) -> None:
        self._db = env.open_database("state.db", migrations=STATE_DB_MIGRATIONS)

    def _get_db(self, ctx: TaskContext) -> ModuleDatabase:
        if self._db is not None:
            return self._db
        return open_state_db(ctx.vfs, STATE_DB_URI)

    def _make_drive(self, drive_id: str = "") -> DriveClient:
        # Allocate a fresh per-operation GcpTransport when no custom transport is injected
        # so _cached_grant is reused within one task without leaking stale credentials across tasks.
        transport = self._custom_transport if self._custom_transport is not None else GcpTransport()
        return DriveClient(transport, drive_id=drive_id)

    @task(
        cli="sync",
        name="gdrive-workspace.sync_cli",
        summary="Three-way hash reconciliation between local workspace and Google Drive",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.HYBRID,
        lock="gdws:sync",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def sync_cli(self, req: SyncCliInput, ctx: TaskContext) -> SyncOutput:
        """CLI entrypoint for 'yscb gdrive-workspace sync'."""
        if req.pull and req.push:
            raise YscbError(ErrorCode.CONFIG_INVALID, "Cannot specify both --pull and --push.")
        direction = "pull" if req.pull else ("push" if req.push else "both")
        prefer: Optional[str] = req.prefer.strip().lower() if isinstance(req.prefer, str) and req.prefer.strip() else None
        if prefer is not None and prefer not in ("local", "remote"):
            raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid --prefer value: {req.prefer!r} (expected 'local' or 'remote').")
        sync_req = SyncInput(
            paths=req.paths,
            direction=direction,
            prefer="local" if prefer == "local" else ("remote" if prefer == "remote" else None),
            delete=req.delete,
            dry_run=req.dry_run,
            yes=req.confirm_large,
        )
        return self._run_sync_internal(sync_req, ctx)

    @task(
        cli=None,
        name="gdrive-workspace.sync",
        summary="Programmatic SDK entrypoint for three-way hash reconciliation (SyncInput -> SyncOutput)",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.HYBRID,
        lock="gdws:sync",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def sync_sdk(self, req: SyncInput, ctx: TaskContext) -> SyncOutput:
        """Typed SDK entrypoint aligned with GDWS_SYNC_REF."""
        return self._run_sync_internal(req, ctx)

    def _run_sync_internal(self, sync_req: SyncInput, ctx: TaskContext) -> SyncOutput:
        with prof_scope(ctx, "Gdws/Sync"):
            cfg = ctx.load_config(GdriveWorkspaceConfig)
            owned_db = self._db is None
            db = self._get_db(ctx)
            try:
                with prof_scope(ctx, "Gdws/Sync/WatermarksRead"):
                    wm = read_watermarks_snapshot(db)
                drive = self._make_drive(wm.drive_id)
                out, managed_folders = run_reconcile(ctx, db, drive, cfg, sync_req, initial_wm=wm)
                anc = self._ancestry
                if anc is not None and managed_folders:
                    anc.seed_managed_folders(managed_folders)
                self._clear_watch_auth_pause()
                if not sync_req.dry_run:
                    with prof_scope(ctx, "Gdws/PersistConflicts"):
                        persist_last_sync_conflicts(
                            ctx, cfg.root_folder_id.strip(), out.conflicts, target_paths=sync_req.paths
                        )
                    refresh_vscode_snapshots(ctx, watch_paused_reason=self._watch_auth_state.reason, db=db)
                return out
            finally:
                if owned_db:
                    db.close()

    @task(
        cli="status",
        name="gdrive-workspace.status",
        summary="Lock-free read-only workspace sync status (offline by default; pass --remote for live preview)",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
    )
    def status(self, req: StatusInput, ctx: TaskContext) -> StatusOutput:
        """Read-only MVCC status snapshot (zero DB writes, zero network unless --remote)."""
        with prof_scope(ctx, "Gdws/StatusRoot"):
            cfg = ctx.load_config(GdriveWorkspaceConfig)
            owned_db = self._db is None
            db = self._get_db(ctx)
            try:
                with prof_scope(ctx, "Gdws/Status/WatermarksRead"):
                    wm = read_watermarks_snapshot(db)
                drive = self._make_drive(wm.drive_id) if req.remote else None
                st_out, _ = compute_status_with_details(ctx, db, cfg, req, drive=drive, initial_wm=wm)
                paused_reason = self._watch_auth_state.reason
                if paused_reason:
                    st_out = replace(st_out, watch_paused_reason=paused_reason)
                return st_out
            finally:
                if owned_db:
                    db.close()

    @task(
        cli="watch",
        name="gdrive-workspace.watch",
        summary="Inspect or toggle local background automatic sync (on|off)",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.HYBRID,
    )
    def watch(self, req: WatchCliInput, ctx: TaskContext) -> WatchOutput:
        """Toggle watch_enabled in config.local.json via CORE_CONFIG_SET_REF or display status."""
        warnings: list[str] = []
        if req.mode is not None:
            m = req.mode.strip().lower()
            if m == "toggle":
                m = "off" if ctx.load_config(GdriveWorkspaceConfig).watch_enabled else "on"
            if m not in ("on", "off"):
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid watch mode {req.mode!r}; use 'on', 'off', or 'toggle'.")
            _unwrap_core_config_set(ctx, key="watch_enabled", value="true" if m == "on" else "false", local=True)
            enabled = m == "on"
            if enabled:
                self._clear_watch_auth_pause()
                cfg_now = ctx.load_config(GdriveWorkspaceConfig)
                if not cfg_now.root_folder_id.strip():
                    warnings.append(
                        "root_folder_id is not bound yet; run 'python yscb.py gdrive-workspace init <folder_id_or_url>'."
                    )
                auth_ok, _, auth_reason = _probe_gcp_auth_readiness(ctx)
                if not auth_ok:
                    warnings.append(f"{auth_reason}; run 'python yscb.py gcp auth login'.")
                try:
                    d_out = ctx.call("core.daemon.status", {})
                    if d_out.ok and _extract_daemon_online(d_out.value) is False:
                        warnings.append(
                            "YSCB Daemon is offline; start it with 'python yscb.py daemon start' for background watch."
                        )
                except YscbError:
                    pass
        else:
            enabled = ctx.load_config(GdriveWorkspaceConfig).watch_enabled
        owned_db = self._db is None
        db = self._get_db(ctx)
        try:
            wm = read_watermarks_snapshot(db)
            paused_reason = self._watch_auth_state.reason
            if req.mode is not None:
                refresh_vscode_snapshots(ctx, watch_paused_reason=paused_reason, db=db)
            return WatchOutput(
                watch_enabled=enabled,
                last_full_sync_ms=wm.last_full_sync_ms,
                changes_page_token_set=bool(wm.changes_page_token),
                watch_paused_reason=paused_reason,
                warnings=tuple(warnings),
            )
        finally:
            if owned_db:
                db.close()

    @task(
        cli="init",
        name="gdrive-workspace.init",
        summary="Bind a Google Drive root folder ID/URL (pass --rebind to switch folders safely)",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.HYBRID,
        lock="gdws:sync",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def init(self, req: InitCliInput, ctx: TaskContext) -> InitOutput:
        """Verify local rebind fence & Drive root folder access, ensure repo/<default_branch> + .trash + README, and persist watermarks."""
        with prof_scope(ctx, "Gdws/Init"):
            cfg = ctx.load_config(GdriveWorkspaceConfig)
            folder_id = extract_folder_id(req.folder)
            if not folder_id:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid Google Drive folder ID or URL: {req.folder!r}")

            owned_db = self._db is None
            db = self._get_db(ctx)
            rebound = False
            try:
                # Check local rebind/orphaned-baseline fence BEFORE mutating remote Drive
                wm = read_watermarks_snapshot(db)
                needs_rebind = False
                if wm.root_folder_id and wm.root_folder_id != folder_id:
                    if not req.rebind:
                        raise YscbError(
                            ErrorCode.BUSINESS_FAILURE,
                            f"Workspace is already bound to '{wm.root_folder_id}'. "
                            f"Pass '--rebind' to safely reset baselines and switch to '{folder_id}'.",
                        )
                    needs_rebind = True
                elif not wm.root_folder_id and wm.baseline_count > 0:
                    if not req.rebind:
                        raise YscbError(
                            ErrorCode.BUSINESS_FAILURE,
                            "Existing baselines found with empty watermark; pass '--rebind' to reset safely.",
                        )
                    needs_rebind = True

                drive = self._make_drive()
                meta = drive.get_file(ctx, folder_id)
                if meta.trashed or meta.mime_type != DRIVE_FOLDER_MIME:
                    raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Drive target '{folder_id}' is trashed or not a folder.")
                drive.set_drive_id(meta.drive_id)
                repo_id, main_id, quarantine_id = ensure_remote_repo_scaffold(
                    ctx, drive, root_folder_id=folder_id, cfg=cfg
                )

                # Persist config BEFORE mutating state.db so config write failures never wipe baselines into split-lock state
                _unwrap_core_config_set(ctx, key="root_folder_id", value=folder_id, local=req.local)

                if needs_rebind:
                    rebind_watermarks(
                        db,
                        new_root_folder_id=folder_id,
                        new_drive_id=meta.drive_id,
                        new_repo_folder_id=repo_id,
                        new_base_folder_id=main_id,
                    )
                    self._seen_large_warnings = _BoundedWarningCache()
                    self._ancestry = None
                    rebound = True
                elif not wm.root_folder_id:
                    initialize_watermarks(
                        db,
                        root_folder_id=folder_id,
                        drive_id=meta.drive_id,
                        repo_folder_id=repo_id,
                        base_folder_id=main_id,
                    )
                elif wm.repo_folder_id != repo_id or wm.base_folder_id != main_id:
                    update_sync_watermarks(db, repo_folder_id=repo_id, base_folder_id=main_id)
            finally:
                if owned_db:
                    db.close()

            self._clear_watch_auth_pause()
            persist_last_sync_conflicts(ctx, folder_id, ())
            refresh_vscode_snapshots(ctx, watch_paused_reason="", db=self._db)
            init_notes: list[str] = []
            try:
                if not ctx.spaces.list_files(SYNC_SPACE_ID):
                    init_notes.append(
                        "No files are opted into /gdws_sync yet; declare a 'gdws_sync' space in "
                        "config://core/contribute.json (or a module's contributes/core.json) before running sync."
                    )
            except YscbError:
                pass
            return InitOutput(
                root_folder_id=folder_id,
                drive_id=meta.drive_id,
                repo_folder_id=repo_id,
                main_folder_id=main_id,
                quarantine_folder_id=quarantine_id,
                repo_dir=cfg.repo_dir,
                default_branch=cfg.default_branch,
                rebound=rebound,
                notes=tuple(init_notes),
            )

    @task(
        cli="clean",
        name="gdrive-workspace.clean",
        summary="Clean aged local/remote quarantine batches and expired resumable upload sessions",
        security=SecurityTier.CONDITIONAL,
        dispatch_mode=DispatchMode.HYBRID,
        lock="gdws:sync",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def clean(self, req: CleanInput, ctx: TaskContext) -> CleanOutput:
        """Remove (or preview when req.dry_run=True) quarantine entries older than req.days and expired upload sessions."""
        with prof_scope(ctx, "Gdws/Clean"):
            cfg = ctx.load_config(GdriveWorkspaceConfig)
            root_id = cfg.root_folder_id.strip()
            owned_db = self._db is None
            db = self._get_db(ctx)
            remote_removed = 0
            try:
                wm = read_watermarks_snapshot(db)
                wm_init = enforce_rebind_fence(cfg.root_folder_id, wm) if root_id else False
                local_removed, reclaimed = clean_local_quarantine(ctx, older_than_days=req.days, dry_run=req.dry_run)
                now_sec = time.time()
                cutoff_ms = int((now_sec - UPLOAD_SESSION_EXPIRY_DAYS * 86400.0) * 1000)
                expired_sessions = clean_expired_upload_sessions(db, cutoff_ms=cutoff_ms, dry_run=req.dry_run)
                if root_id:
                    drive = self._make_drive(wm.drive_id)
                    if not wm_init:
                        drive.set_drive_id(drive.get_file(ctx, root_id).drive_id)
                    q_dirs = drive.list_children(
                        ctx, root_id, name=REMOTE_QUARANTINE_DIR, mime_type=DRIVE_FOLDER_MIME
                    )
                    if q_dirs:
                        cutoff_epoch = max(0.0, now_sec - req.days * 86400.0)
                        cutoff_stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime(cutoff_epoch))
                        for batch in drive.list_children(ctx, q_dirs[0].file_id):
                            if _is_remote_trash_entry_expired(
                                batch.name,
                                batch.modified_time,
                                batch.created_time,
                                days=req.days,
                                cutoff_epoch=cutoff_epoch,
                                cutoff_stamp=cutoff_stamp,
                            ):
                                if batch.can_trash:
                                    if not req.dry_run:
                                        drive.trash_file(ctx, batch.file_id)
                                    remote_removed += 1
            finally:
                if owned_db:
                    db.close()
            if not req.dry_run:
                refresh_vscode_snapshots(ctx, watch_paused_reason=self._watch_auth_state.reason, db=self._db)
            return CleanOutput(
                local_removed_count=local_removed,
                remote_removed_count=remote_removed,
                expired_sessions_removed=expired_sessions,
                reclaimed_bytes=reclaimed,
                dry_run=req.dry_run,
            )

    @task(
        cli=None,
        name="gdrive-workspace.on_local_space_updated",
        summary="Internal serialized background sync on /gdws_sync local change",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.DAEMON_ONLY,
        lock="gdws:sync",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    @on_event(SPACE_UPDATED_EVENT, mapper=_map_sync_space_updated, background_only=True)
    def on_local_space_updated(self, ctx: TaskContext) -> None:
        """Background sync triggered on local non-echo workspace edits when watch_enabled=True."""
        with prof_scope(ctx, "Gdws/Watcher/LocalEvent"):
            cfg = ctx.load_config(GdriveWorkspaceConfig)
            if not cfg.watch_enabled or not cfg.root_folder_id.strip() or self._watch_auth_state.paused:
                return
            if ctx.has_foreground_waiters():
                return
            try:
                out = self._run_sync_internal(SyncInput(), ctx)
                seen_cache = self._seen_large_warnings
                for w in out.large_git_file_warnings:
                    if seen_cache.record_if_new((w.rel_path, w.size_bytes)):
                        ctx.logger.warning(f"[gdrive-workspace] Large file outside .gitignore ({w.git_state}): {w.rel_path}")
            except YscbError as exc:
                if exc.detail.code == ErrorCode.ACCESS_DENIED:
                    self._pause_watch_on_auth(ctx, "GCP OAuth ACCESS_DENIED; run 'python yscb.py gcp auth login'")
                    ctx.logger.warning("gdrive-workspace background watch paused due to ACCESS_DENIED; re-login with 'yscb gcp auth login'.")
                else:
                    ctx.logger.warning(f"[gdrive-workspace] Background space-sync error ({exc.detail.code.value}): {exc.detail.message}")

    @task(
        cli=None,
        name="gdrive-workspace.on_config_changed",
        summary="Auto-resume paused background watch when GCP credentials are refreshed",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.DAEMON_ONLY,
    )
    @on_event(CONFIG_CHANGED_EVENT, background_only=True)
    def on_config_changed(self, ctx: TaskContext) -> None:
        """Clear _watch_auth_paused when credentials refresh triggers CONFIG_CHANGED_EVENT."""
        self._maybe_resume_watch_auth(ctx)

    @task(
        cli=None,
        name="gdrive-workspace.health_check",
        summary="Check Google Drive workspace binding, opt-in files, watch state, and conflicts",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
    )
    def health_check(self, req: HealthCheckInput, ctx: TaskContext) -> HealthCheckResult:
        """Pure local health probe by default (optional remote check when req.remote=True)."""
        cfg = ctx.load_config(GdriveWorkspaceConfig)
        if not cfg.root_folder_id.strip():
            msg = "Google Drive root_folder_id is not bound yet."
            return HealthCheckResult(
                status="action_required",
                summary=msg,
                items=(
                    HealthCheckItem(
                        code="gdws.not_bound",
                        severity="action_required",
                        message=msg,
                        remediation_cmd="python yscb.py gdrive-workspace init <folder_id_or_url>",
                    ),
                ),
            )
        st = self.status(StatusInput(remote=req.remote), ctx)
        items: list[HealthCheckItem] = []
        if st.watch_paused_reason:
            items.append(
                HealthCheckItem(
                    code="gdws.watch_auth_paused",
                    severity="action_required",
                    message=f"Background watch paused: {st.watch_paused_reason}",
                    remediation_cmd="python yscb.py gcp auth login",
                )
            )
        if st.conflicts:
            items.append(
                HealthCheckItem(
                    code="gdws.conflicts",
                    severity="warn",
                    message=f"{len(st.conflicts)} unresolved Google Drive sync conflict(s).",
                    remediation_cmd="python yscb.py gdrive-workspace status",
                )
            )
        if st.opted_in_files == 0:
            items.append(
                HealthCheckItem(
                    code="gdws.no_optin_files",
                    severity="warn",
                    message="No local files are opted into /gdws_sync yet.",
                    remediation_cmd="python yscb.py gdrive-workspace status",
                )
            )
        if items:
            worst = "action_required" if any(i.severity == "action_required" for i in items) else "warn"
            return HealthCheckResult(
                status=worst,
                summary=f"{len(items)} Google Drive workspace health item(s)",
                items=tuple(items),
            )
        msg = f"Bound to {st.root_folder_id} (branch={st.active_branch}, opted_in={st.opted_in_files}, pending_push={st.pending_push_count})."
        return HealthCheckResult(
            status="ok",
            summary=msg,
            items=(HealthCheckItem(code="gdws.ok", severity="ok", message=msg),),
        )

    @task(
        cli=None,
        name="gdrive-workspace.vscode_view",
        summary="Read-only VS Code TreeView payload for Google Drive Workspace",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
    )
    def vscode_view(self, ctx: TaskContext) -> ViewTreeResponse:
        """Return strictly read-only Google Drive Workspace sidebar tree (zero network, zero DB creation)."""
        return build_workspace_view_response(ctx, watch_paused_reason=self._watch_auth_state.reason, db=self._db)

    @task(
        cli=None,
        name="gdrive-workspace.vscode_status_bar",
        summary="Read-only conditional VS Code status bar alert badge for Google Drive Workspace",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
    )
    def vscode_status_bar(self, ctx: TaskContext) -> StatusBarBadgeResponse:
        """Return conditional status bar alert badge (visible only on conflicts or paused watch)."""
        return build_status_bar_response(ctx, watch_paused_reason=self._watch_auth_state.reason)

    @task(
        cli=None,
        name="gdrive-workspace.vscode_diagnostics",
        summary="Read-only VS Code Problems diagnostics for unresolved Google Drive sync conflicts",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.HYBRID,
    )
    def vscode_diagnostics(self, ctx: TaskContext) -> WorkspaceDiagnosticsResponse:
        """Project unresolved sync conflicts as Problems errors (zero Large File warnings)."""
        return build_diagnostics_response(ctx)

    @task(
        cli=None,
        name="gdrive-workspace.poll_remote_periodic",
        summary="Internal serialized periodic Drive changes.list poller",
        security=SecurityTier.SAFE,
        dispatch_mode=DispatchMode.DAEMON_ONLY,
        lock="gdws:sync",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    @periodic(interval_sec=WATCH_INTERVAL_SEC, enabled_config_key="watch_enabled")
    def poll_remote_periodic(self, ctx: TaskContext) -> None:
        """Periodic Drive changes.list polling with dynamic ancestry_cache invalidation."""
        cfg = ctx.load_config(GdriveWorkspaceConfig)
        if not cfg.watch_enabled or not cfg.root_folder_id.strip():
            return
        if self._watch_auth_state.paused and not self._maybe_resume_watch_auth(ctx):
            return
        if ctx.has_foreground_waiters():
            return
        owned_db = self._db is None
        db = self._get_db(ctx)
        try:
            with prof_scope(ctx, "Gdws/Watcher/Periodic"):
                with prof_scope(ctx, "Gdws/Watcher/Periodic/WatermarksRead"):
                    wm = read_watermarks_snapshot(db)
                enforce_rebind_fence(cfg.root_folder_id, wm)
                watch_root_id = wm.repo_folder_id or cfg.root_folder_id.strip()
                anc = self._ancestry
                if anc is None or anc.root_folder_id != watch_root_id:
                    new_anc = AncestryNoiseFilter(watch_root_id)
                    if wm.repo_folder_id and wm.base_folder_id and watch_root_id == wm.repo_folder_id:
                        with prof_scope(ctx, "Gdws/Watcher/Periodic/SeedFolders"):
                            cached_folders = load_cached_remote_folders(
                                ctx,
                                root_folder_id=cfg.root_folder_id.strip(),
                                repo_folder_id=wm.repo_folder_id,
                                base_folder_id=wm.base_folder_id,
                            )
                            new_anc.seed_managed_folders([wm.base_folder_id, *cached_folders.values()])
                    self._ancestry = new_anc
                    anc = new_anc
                drive = self._make_drive(wm.drive_id)
                with prof_scope(ctx, "Gdws/Watcher/Periodic/TrackedIdsLoad"):
                    tracked_ids = load_tracked_remote_file_ids(db)
                poll = poll_drive_changes(
                    ctx,
                    drive,
                    page_token=wm.changes_page_token,
                    ancestry=anc,
                    root_folder_id=cfg.root_folder_id.strip(),
                    tracked_file_ids=tracked_ids,
                )
            if poll.needs_sync:
                self._run_sync_internal(SyncInput(), ctx)
            elif poll.new_page_token and poll.new_page_token != wm.changes_page_token:
                update_sync_watermarks(db, changes_page_token=poll.new_page_token)
        except YscbError as exc:
            if exc.detail.code == ErrorCode.ACCESS_DENIED:
                self._pause_watch_on_auth(ctx, "GCP OAuth ACCESS_DENIED; run 'python yscb.py gcp auth login'")
                ctx.logger.warning("gdrive-workspace periodic watch paused due to ACCESS_DENIED; re-login with 'yscb gcp auth login'.")
            else:
                ctx.logger.warning(f"[gdrive-workspace] Periodic Drive poll error ({exc.detail.code.value}): {exc.detail.message}")
        finally:
            if owned_db:
                db.close()
