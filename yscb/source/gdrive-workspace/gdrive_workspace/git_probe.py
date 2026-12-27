"""L1 read-only Git branch probe, NUL-batched ignore routing, and large-file VCS guard."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional, Sequence

from core.surface.sdk import ErrorCode, ProcessResult, SemanticUri, TaskContext, YscbError

from sdk import LargeFileWarning

from .classifier import normalize_nfc, normalize_rel_path
from .config import (
    GIT_BATCH_MAX_PATHS,
    GIT_BATCH_MAX_STDIN_BYTES,
    GIT_LEGACY_ARGV_MAX_CHARS,
    GIT_MAX_OUTPUT_BYTES,
    GdriveWorkspaceConfig,
)


@dataclass(frozen=True, slots=True)
class GitBranchState:
    """Result of read-only .git/HEAD inspection."""

    has_git: bool
    active_branch: str
    detached_head: bool


def probe_git_branch(ctx: TaskContext, cfg: GdriveWorkspaceConfig) -> GitBranchState:
    """Read-only probe of project://.git/HEAD following branch_mode and default_branch rules."""
    base_branch = normalize_nfc(cfg.default_branch)
    if cfg.branch_mode == "flat-main":
        return GitBranchState(has_git=False, active_branch=base_branch, detached_head=False)
    git_st = ctx.vfs.stat("project://.git")
    if not git_st.exists:
        return GitBranchState(has_git=False, active_branch=base_branch, detached_head=False)

    head_uri = "project://.git/HEAD"
    if not git_st.is_dir:
        # Git worktree or submodule pointer file: 'gitdir: <path>'
        raw_ptr = ctx.vfs.read_text("project://.git").strip()
        if not raw_ptr.lower().startswith("gitdir:"):
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                "Invalid project://.git file. Set branch_mode='flat-main' if not using a standard Git repo.",
            )
        target = raw_ptr.split(":", 1)[1].strip().replace("\\", "/")
        if target.startswith("/") or (len(target) >= 2 and target[1] == ":") or ".." in target.split("/"):
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                "External Git worktree/submodule gitdir is outside project://. Set branch_mode='flat-main' to sync.",
            )
        norm_dir = normalize_rel_path(target)
        head_uri = f"project://{norm_dir}/HEAD"

    if not ctx.vfs.exists(head_uri):
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Unable to read Git HEAD at {head_uri}.")
    head_text = ctx.vfs.read_text(head_uri).strip()
    if head_text.startswith("ref:"):
        ref_target = head_text.split(":", 1)[1].strip()
        prefix = "refs/heads/"
        if ref_target.startswith(prefix):
            branch_name = normalize_nfc(ref_target[len(prefix) :].strip())
            if branch_name:
                return GitBranchState(has_git=True, active_branch=branch_name, detached_head=False)
    return GitBranchState(has_git=True, active_branch="HEAD", detached_head=True)


def iter_nul_path_batches(paths: Sequence[str]) -> list[tuple[list[str], bytes]]:
    """Slice paths into batches bounded by GIT_BATCH_MAX_PATHS and GIT_BATCH_MAX_STDIN_BYTES."""
    batches: list[tuple[list[str], bytes]] = []
    cur_paths: list[str] = []
    cur_chunks: list[bytes] = []
    cur_bytes = 0
    for p in paths:
        norm = normalize_rel_path(p)
        if not norm:
            continue
        encoded = norm.encode("utf-8") + b"\x00"
        if cur_paths and (len(cur_paths) >= GIT_BATCH_MAX_PATHS or cur_bytes + len(encoded) > GIT_BATCH_MAX_STDIN_BYTES):
            batches.append((cur_paths, b"".join(cur_chunks)))
            cur_paths = []
            cur_chunks = []
            cur_bytes = 0
        cur_paths.append(norm)
        cur_chunks.append(encoded)
        cur_bytes += len(encoded)
    if cur_paths:
        batches.append((cur_paths, b"".join(cur_chunks)))
    return batches


def run_git_nul_batched(
    ctx: TaskContext,
    argv: Sequence[str],
    paths: Sequence[str],
    *,
    strict: bool,
    allowed_returncodes: frozenset[int] = frozenset({0, 1}),
) -> list[bytes]:
    """Run git command across bounded NUL-delimited stdin batches with strict truncation/timeout guard."""
    outputs: list[bytes] = []
    for _batch_paths, stdin_bytes in iter_nul_path_batches(paths):
        try:
            res: ProcessResult = ctx.run_process(
                argv,
                cwd=SemanticUri.parse("project://"),
                input=stdin_bytes,
                max_output_bytes=GIT_MAX_OUTPUT_BYTES,
            )
        except YscbError:
            if strict:
                raise
            return []
        if res.timed_out or res.truncated:
            if strict:
                raise YscbError(
                    ErrorCode.BUSINESS_FAILURE,
                    f"Git command {' '.join(argv)} timed out or truncated output.",
                )
            return []
        if res.returncode not in allowed_returncodes:
            if strict:
                raise YscbError(
                    ErrorCode.BUSINESS_FAILURE,
                    f"Git command {' '.join(argv)} failed (rc={res.returncode}): {res.stderr.strip()}",
                )
            return []
        outputs.append(res.stdout_bytes)
    return outputs


def find_gitignored_paths(
    ctx: TaskContext,
    paths: Sequence[str],
    *,
    strict: bool = True,
) -> frozenset[str]:
    """Return subset of paths ignored by .gitignore via batched NUL-delimited git check-ignore."""
    if not paths:
        return frozenset()
    chunks = run_git_nul_batched(ctx, ("git", "check-ignore", "-z", "--stdin"), paths, strict=strict)
    ignored: set[str] = set()
    for raw in chunks:
        for part in raw.split(b"\x00"):
            if part:
                ignored.add(normalize_rel_path(part.decode("utf-8", errors="replace")))
    return frozenset(ignored)


def resolve_branch_keys(
    ctx: TaskContext,
    branch_state: GitBranchState,
    eligible_paths: Sequence[str],
    *,
    default_branch: str = "main",
) -> tuple[dict[str, str], frozenset[str]]:
    """Model B+ routing: map each eligible path to default_branch (if gitignored or on base) or active_branch.

    Returns (path_to_branch_key, gitignored_set). Zero git subprocesses when on default_branch or no .git.
    """
    base_branch = normalize_nfc(default_branch)
    if not branch_state.has_git or branch_state.active_branch == base_branch:
        return ({normalize_rel_path(p): base_branch for p in eligible_paths if normalize_rel_path(p)}, frozenset())
    ignored = find_gitignored_paths(ctx, eligible_paths, strict=True)
    mapping: dict[str, str] = {}
    for p in eligible_paths:
        norm = normalize_rel_path(p)
        if not norm:
            continue
        mapping[norm] = base_branch if norm in ignored else branch_state.active_branch
    return mapping, ignored


def _run_ls_files_batched(ctx: TaskContext, paths: Sequence[str]) -> Optional[frozenset[str]]:
    """Return set of tracked paths using --pathspec-from-file=- (with legacy Git < 2.25 argv fallback)."""
    tracked: set[str] = set()
    batches = iter_nul_path_batches(paths)
    for batch_paths, stdin_bytes in batches:
        try:
            res = ctx.run_process(
                ("git", "ls-files", "-z", "--pathspec-from-file=-", "--pathspec-file-nul"),
                cwd=SemanticUri.parse("project://"),
                input=stdin_bytes,
                max_output_bytes=GIT_MAX_OUTPUT_BYTES,
            )
        except YscbError:
            return None
        if res.timed_out or res.truncated:
            return None
        if res.returncode == 0:
            for item in res.stdout_bytes.split(b"\x00"):
                if item:
                    tracked.add(normalize_rel_path(item.decode("utf-8", errors="replace")))
            continue
        # Legacy Git (< 2.25) fallback: bounded argv chunks <= 4096 chars
        if "pathspec-from-file" in res.stderr.lower() or res.returncode == 129:
            def _run_legacy_chunk(args: list[str]) -> bool:
                try:
                    sub = ctx.run_process(
                        ("git", "ls-files", "-z", "--", *args),
                        cwd=SemanticUri.parse("project://"),
                        max_output_bytes=GIT_MAX_OUTPUT_BYTES,
                    )
                except YscbError:
                    return False
                if sub.returncode != 0 or sub.timed_out or sub.truncated:
                    return False
                for item in sub.stdout_bytes.split(b"\x00"):
                    if item:
                        tracked.add(normalize_rel_path(item.decode("utf-8", errors="replace")))
                return True

            chunk: list[str] = []
            chars = 0
            for p in batch_paths:
                if chunk and chars + len(p) + 1 > GIT_LEGACY_ARGV_MAX_CHARS:
                    if not _run_legacy_chunk(chunk):
                        return None
                    chunk = []
                    chars = 0
                chunk.append(p)
                chars += len(p) + 1
            if chunk and not _run_legacy_chunk(chunk):
                return None
        else:
            return None
    return frozenset(tracked)


def _find_lfs_tracked_paths(ctx: TaskContext, paths: Sequence[str]) -> frozenset[str]:
    """Return subset of tracked paths configured with Git LFS filter (filter: lfs)."""
    chunks = run_git_nul_batched(ctx, ("git", "check-attr", "filter", "-z", "--stdin"), paths, strict=False)
    lfs: set[str] = set()
    for raw in chunks:
        parts = raw.split(b"\x00")
        idx = 0
        while idx + 2 < len(parts):
            p_raw, attr_raw, val_raw = parts[idx], parts[idx + 1], parts[idx + 2]
            idx += 3
            if attr_raw == b"filter" and val_raw == b"lfs":
                lfs.add(normalize_rel_path(p_raw.decode("utf-8", errors="replace")))
    return frozenset(lfs)


def detect_large_git_file_warnings(
    ctx: TaskContext,
    branch_state: GitBranchState,
    local_sizes: Mapping[str, int],
    *,
    warn_threshold_mb: int,
    default_branch: str = "main",
    precomputed_ignored: Optional[frozenset[str]] = None,
) -> tuple[LargeFileWarning, ...]:
    """Advisory two-state large-file VCS guard with zero-cost early exit and native Git LFS exemption."""
    if warn_threshold_mb <= 0 or not branch_state.has_git:
        return ()
    threshold_bytes = warn_threshold_mb * 1024 * 1024
    oversized = sorted(p for p, sz in local_sizes.items() if sz > threshold_bytes)
    if not oversized:
        return ()

    ignored = precomputed_ignored if precomputed_ignored is not None else find_gitignored_paths(ctx, oversized, strict=False)
    unignored = [p for p in oversized if p not in ignored]
    if not unignored:
        return ()

    tracked = _run_ls_files_batched(ctx, unignored)
    if tracked is None:
        return ()
    tracked_list = [p for p in unignored if p in tracked]
    lfs_set = _find_lfs_tracked_paths(ctx, tracked_list) if tracked_list else frozenset()

    warnings: list[LargeFileWarning] = []
    base_label = normalize_nfc(default_branch)
    for p in unignored:
        if p in tracked:
            if p in lfs_set:
                continue
            warnings.append(
                LargeFileWarning(
                    rel_path=p,
                    size_bytes=local_sizes[p],
                    git_state="GIT_TRACKED",
                    remediation=f'git rm --cached "{p}" && add "{p}" to .gitignore',
                )
            )
        else:
            warnings.append(
                LargeFileWarning(
                    rel_path=p,
                    size_bytes=local_sizes[p],
                    git_state="UNTRACKED_UNIGNORED",
                    remediation=f'Add "{p}" to .gitignore so gdrive-workspace routes it to shared {base_label}/ without bloating Git.',
                )
            )
    return tuple(warnings)
