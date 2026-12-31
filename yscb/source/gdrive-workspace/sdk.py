"""Public SDK facade for gdrive-workspace 2.0 (immutable DTOs and TaskRefs)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Optional

from core.surface.sdk import ErrorCode, ExitCodeProvider, HumanRenderable, Option, TaskRef, YscbError


@dataclass(frozen=True, slots=True)
class LargeFileWarning:
    """Advisory warning for oversized files not ignored by .gitignore (and not native Git LFS)."""

    rel_path: str
    size_bytes: int
    git_state: Literal["GIT_TRACKED", "UNTRACKED_UNIGNORED"]
    remediation: str


@dataclass(frozen=True, slots=True)
class ConflictItem:
    """Unresolved synchronization conflict requiring explicit user direction."""

    branch_key: str
    rel_path: str
    kind: Literal["CONTENT_CONFLICT", "REMOTE_DUPLICATE", "CASE_COLLISION", "ROUTE_SHADOW"]
    local_sha256: Optional[str]
    remote_sha256: Optional[str]
    remediation: str


@dataclass(frozen=True, slots=True)
class SyncInput:
    """Input contract for gdrive-workspace.sync."""

    paths: tuple[str, ...] = ()
    direction: Literal["both", "pull", "push"] = "both"
    prefer: Optional[Literal["local", "remote"]] = None
    delete: bool = False
    dry_run: bool = False
    yes: bool = False


@dataclass(frozen=True, slots=True)
class SyncOutput(HumanRenderable, ExitCodeProvider):
    """Structured result of gdrive-workspace.sync (exit_code=1 iff conflicts non-empty)."""

    active_branch: str
    direction: Literal["both", "pull", "push"]
    dry_run: bool
    pushed_count: int
    pulled_count: int
    quarantined_count: int
    deleted_count: int
    evaporated_count: int
    skipped_direction_count: int
    skipped_security_excluded: tuple[str, ...]
    skipped_illegal_path: tuple[str, ...]
    skipped_protected: tuple[str, ...]
    skipped_native_docs: tuple[str, ...]
    conflicts: tuple[ConflictItem, ...]
    large_git_file_warnings: tuple[LargeFileWarning, ...]
    notes: tuple[str, ...] = ()

    def exit_code(self) -> int:
        return 1 if self.conflicts else 0

    def render_text(self) -> str:
        mode_tag = " [DRY-RUN]" if self.dry_run else ""
        lines = [
            f"[gdrive-workspace sync{mode_tag}] branch={self.active_branch} direction={self.direction}",
            f"  pushed={self.pushed_count} pulled={self.pulled_count} quarantined={self.quarantined_count} "
            f"deleted={self.deleted_count} evaporated={self.evaporated_count} skipped_dir={self.skipped_direction_count}",
        ]
        for note in self.notes:
            lines.append(f"  [INFO] {note}")
        if self.conflicts:
            lines.append(f"  [CONFLICTS] ({len(self.conflicts)}):")
            for c in self.conflicts:
                lines.append(f"    - [{c.kind}] {c.branch_key}:{c.rel_path} -> {c.remediation}")
        if self.large_git_file_warnings:
            lines.append(f"  [WARN] Large files outside .gitignore ({len(self.large_git_file_warnings)}):")
            for w in self.large_git_file_warnings:
                mb = w.size_bytes / (1024 * 1024)
                lines.append(f"    - [{w.git_state}] {w.rel_path} ({mb:.1f} MiB) -> {w.remediation}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class StatusInput:
    """Input contract for gdrive-workspace.status."""

    remote: bool = False


@dataclass(frozen=True, slots=True)
class StatusOutput(HumanRenderable, ExitCodeProvider):
    """Read-only status summary for gdrive-workspace.status (always exit_code=0)."""

    root_folder_id: str
    drive_id: str
    watermark_initialized: bool
    active_branch: str
    detached_head: bool
    watch_enabled: bool
    last_full_sync_ms: int
    local_quarantine_files: int
    local_quarantine_bytes: int
    pending_push_count: int
    pending_pull_count: int
    skipped_security_excluded: tuple[str, ...]
    conflicts: tuple[ConflictItem, ...]
    large_git_file_warnings: tuple[LargeFileWarning, ...]
    watch_paused_reason: str = ""
    remote_checked: bool = False
    opted_in_files: int = -1

    def exit_code(self) -> int:
        return 0

    def render_text(self) -> str:
        watch_lbl = f"{self.watch_enabled} (PAUSED: {self.watch_paused_reason})" if self.watch_paused_reason else str(self.watch_enabled)
        pull_lbl = str(self.pending_pull_count) if self.remote_checked else "offline (pass --remote to check)"
        lines = [
            f"[gdrive-workspace status] root={self.root_folder_id or '(unset)'} branch={self.active_branch}"
            f"{' (DETACHED)' if self.detached_head else ''}",
            f"  watermark_initialized={self.watermark_initialized} watch={watch_lbl} "
            f"pending_push={self.pending_push_count} pending_pull={pull_lbl}",
            f"  local_quarantine={self.local_quarantine_files} file(s) ({self.local_quarantine_bytes} bytes)",
        ]
        if self.opted_in_files == 0:
            lines.append(
                "  [INFO] No local files are opted into /gdws_sync yet; declare a 'gdws_sync' space in "
                "config://core/contribute.json (or a module's contributes/core.json) to sync files."
            )
        if self.conflicts:
            lines.append(f"  [CONFLICTS] ({len(self.conflicts)}):")
            for c in self.conflicts:
                rem_part = f" -> {c.remediation}" if c.remediation else ""
                lines.append(f"    - [{c.kind}] {c.branch_key}:{c.rel_path}{rem_part}")
        if self.large_git_file_warnings:
            lines.append(f"  [WARN] Large files outside .gitignore ({len(self.large_git_file_warnings)}):")
            for w in self.large_git_file_warnings:
                lines.append(f"    - [{w.git_state}] {w.rel_path} -> {w.remediation}")
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class CleanInput:
    """Input contract for gdrive-workspace.clean."""

    days: Annotated[int, Option(summary="Remove quarantine batches older than N days")] = 30
    dry_run: Annotated[bool, Option(summary="Preview eligible clean counts without deleting anything")] = False

    def __post_init__(self) -> None:
        if isinstance(self.days, bool) or not isinstance(self.days, int) or self.days < 0:
            raise YscbError(ErrorCode.CONFIG_INVALID, f"CleanInput.days must be a non-negative integer, got {self.days!r}.")


@dataclass(frozen=True, slots=True)
class CleanOutput(HumanRenderable):
    """Structured result of gdrive-workspace.clean."""

    local_removed_count: int
    remote_removed_count: int
    expired_sessions_removed: int
    reclaimed_bytes: int
    dry_run: bool = False

    def render_text(self) -> str:
        mode_tag = " [DRY-RUN]" if self.dry_run else ""
        return (
            f"[gdrive-workspace clean{mode_tag}] local_removed={self.local_removed_count} remote_removed={self.remote_removed_count} "
            f"expired_sessions={self.expired_sessions_removed} reclaimed_bytes={self.reclaimed_bytes}"
        )


GDWS_SYNC_REF: Final[TaskRef[SyncInput, SyncOutput]] = TaskRef("gdrive-workspace.sync", SyncInput, SyncOutput)
GDWS_STATUS_REF: Final[TaskRef[StatusInput, StatusOutput]] = TaskRef("gdrive-workspace.status", StatusInput, StatusOutput)
GDWS_CLEAN_REF: Final[TaskRef[CleanInput, CleanOutput]] = TaskRef("gdrive-workspace.clean", CleanInput, CleanOutput)
