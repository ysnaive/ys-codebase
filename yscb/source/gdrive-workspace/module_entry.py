"""L4 declarative module entrypoint for gdrive-workspace 2.0 (5 CLI commands, event & periodic watchers)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
import time
from typing import Annotated, Final, Optional, Sequence

from core.surface.sdk import (
    CORE_CONFIG_SET_REF,
    SPACE_UPDATED_EVENT,
    Arg,
    ConcurrencyMode,
    ConfigSetInput,
    DispatchMode,
    Empty,
    ErrorCode,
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
from gdrive_workspace.reconciler import compute_status, load_cached_remote_folders, run_reconcile
from gdrive_workspace.remote_guide import ensure_remote_repo_scaffold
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
    """CLI input for 'yscb gdrive-workspace watch [on|off]'."""

    mode: Annotated[Optional[str], Arg(summary="Optional mode: 'on' or 'off'")] = None


@dataclass(frozen=True, slots=True)
class WatchOutput(HumanRenderable):
    """Structured output for 'yscb gdrive-workspace watch'."""

    watch_enabled: bool
    last_full_sync_ms: int
    changes_page_token_set: bool

    def render_text(self) -> str:
        return (
            f"[gdrive-workspace watch] enabled={self.watch_enabled} "
            f"last_full_sync_ms={self.last_full_sync_ms} cursor_ready={self.changes_page_token_set}"
        )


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

    def render_text(self) -> str:
        tag = " (REBOUND)" if self.rebound else ""
        return (
            f"[gdrive-workspace init{tag}] Bound root_folder_id={self.root_folder_id} "
            f"drive_id={self.drive_id or '(my-drive)'} "
            f"repo={self.repo_dir}({self.repo_folder_id}) "
            f"base={self.default_branch}({self.main_folder_id}) "
            f"quarantine={self.quarantine_folder_id}"
        )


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


class GdriveWorkspaceModule(Module):
    """Declarative Core 2.0 module for gdrive-workspace 2.0."""

    id = "gdrive-workspace"
    description = "Low-friction Google Drive collaborative workspace with Model B+ large-file routing, monotonic fast-forward reconciliation, and symmetric quarantine"
    config_type = GdriveWorkspaceConfig

    def __init__(self, *, transport: Optional[GcpTransport] = None) -> None:
        self._transport = transport if transport is not None else GcpTransport()
        self._db: Optional[ModuleDatabase] = None
        self._ancestry: Optional[AncestryNoiseFilter] = None
        self._seen_large_warnings: set[tuple[str, int]] = set()
        self._watch_auth_paused = False

    def on_init(self, env: ModuleEnv) -> None:
        self._db = env.open_database("state.db", migrations=STATE_DB_MIGRATIONS)

    def _get_db(self, ctx: TaskContext) -> ModuleDatabase:
        if self._db is not None:
            return self._db
        return open_state_db(ctx.vfs, STATE_DB_URI)

    def _make_drive(self, drive_id: str = "") -> DriveClient:
        return DriveClient(self._transport, drive_id=drive_id)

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
        cfg = ctx.load_config(GdriveWorkspaceConfig)
        owned_db = self._db is None
        db = self._get_db(ctx)
        try:
            wm = read_watermarks_snapshot(db)
            drive = self._make_drive(wm.drive_id)
            out, managed_folders = run_reconcile(ctx, db, drive, cfg, sync_req, initial_wm=wm)
            if self._ancestry is not None and managed_folders:
                self._ancestry.seed_managed_folders(managed_folders)
            self._watch_auth_paused = False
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
        cfg = ctx.load_config(GdriveWorkspaceConfig)
        owned_db = self._db is None
        db = self._get_db(ctx)
        try:
            wm = read_watermarks_snapshot(db)
            drive = self._make_drive(wm.drive_id) if req.remote else None
            return compute_status(ctx, db, cfg, req, drive=drive, initial_wm=wm)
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
        if req.mode is not None:
            m = req.mode.strip().lower()
            if m not in ("on", "off"):
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Invalid watch mode {req.mode!r}; use 'on' or 'off'.")
            _unwrap_core_config_set(ctx, key="watch_enabled", value="true" if m == "on" else "false", local=True)
            enabled = m == "on"
            if enabled:
                self._watch_auth_paused = False
        else:
            enabled = ctx.load_config(GdriveWorkspaceConfig).watch_enabled
        owned_db = self._db is None
        db = self._get_db(ctx)
        try:
            wm = read_watermarks_snapshot(db)
            return WatchOutput(
                watch_enabled=enabled,
                last_full_sync_ms=wm.last_full_sync_ms,
                changes_page_token_set=bool(wm.changes_page_token),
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

                if needs_rebind:
                    rebind_watermarks(
                        db,
                        new_root_folder_id=folder_id,
                        new_drive_id=meta.drive_id,
                        new_repo_folder_id=repo_id,
                        new_base_folder_id=main_id,
                    )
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

            _unwrap_core_config_set(ctx, key="root_folder_id", value=folder_id, local=req.local)
            self._watch_auth_paused = False
            return InitOutput(
                root_folder_id=folder_id,
                drive_id=meta.drive_id,
                repo_folder_id=repo_id,
                main_folder_id=main_id,
                quarantine_folder_id=quarantine_id,
                repo_dir=cfg.repo_dir,
                default_branch=cfg.default_branch,
                rebound=rebound,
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
                        cutoff_epoch = now_sec - max(0, req.days) * 86400.0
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
        cfg = ctx.load_config(GdriveWorkspaceConfig)
        if not cfg.watch_enabled or not cfg.root_folder_id.strip() or self._watch_auth_paused:
            return
        if ctx.has_foreground_waiters():
            return
        try:
            out = self._run_sync_internal(SyncInput(), ctx)
            for w in out.large_git_file_warnings:
                key = (w.rel_path, w.size_bytes)
                if key not in self._seen_large_warnings:
                    self._seen_large_warnings.add(key)
                    ctx.logger.warning(f"[gdrive-workspace] Large file outside .gitignore ({w.git_state}): {w.rel_path}")
        except YscbError as exc:
            if exc.detail.code == ErrorCode.ACCESS_DENIED:
                self._watch_auth_paused = True
                ctx.logger.warning("gdrive-workspace background watch paused due to ACCESS_DENIED; re-login with 'yscb gcp auth login'.")
            else:
                ctx.logger.warning(f"[gdrive-workspace] Background space-sync error ({exc.detail.code.value}): {exc.detail.message}")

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
        if not cfg.watch_enabled or not cfg.root_folder_id.strip() or self._watch_auth_paused:
            return
        if ctx.has_foreground_waiters():
            return
        owned_db = self._db is None
        db = self._get_db(ctx)
        try:
            wm = read_watermarks_snapshot(db)
            watch_root_id = wm.repo_folder_id or cfg.root_folder_id.strip()
            if self._ancestry is None or self._ancestry.root_folder_id != watch_root_id:
                self._ancestry = AncestryNoiseFilter(watch_root_id)
                if wm.repo_folder_id and wm.base_folder_id and watch_root_id == wm.repo_folder_id:
                    cached_folders = load_cached_remote_folders(
                        ctx,
                        root_folder_id=cfg.root_folder_id.strip(),
                        repo_folder_id=wm.repo_folder_id,
                        base_folder_id=wm.base_folder_id,
                    )
                    self._ancestry.seed_managed_folders([wm.base_folder_id, *cached_folders.values()])
            drive = self._make_drive(wm.drive_id)
            tracked_ids = load_tracked_remote_file_ids(db)
            poll = poll_drive_changes(
                ctx,
                drive,
                page_token=wm.changes_page_token,
                ancestry=self._ancestry,
                root_folder_id=cfg.root_folder_id.strip(),
                tracked_file_ids=tracked_ids,
            )
            if poll.needs_sync:
                self._run_sync_internal(SyncInput(), ctx)
            elif poll.new_page_token and poll.new_page_token != wm.changes_page_token:
                update_sync_watermarks(db, changes_page_token=poll.new_page_token)
        except YscbError as exc:
            if exc.detail.code == ErrorCode.ACCESS_DENIED:
                self._watch_auth_paused = True
                ctx.logger.warning("gdrive-workspace periodic watch paused due to ACCESS_DENIED; re-login with 'yscb gcp auth login'.")
            else:
                ctx.logger.warning(f"[gdrive-workspace] Periodic Drive poll error ({exc.detail.code.value}): {exc.detail.message}")
        finally:
            if owned_db:
                db.close()
