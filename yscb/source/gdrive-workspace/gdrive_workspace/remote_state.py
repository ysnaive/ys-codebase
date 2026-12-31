"""L2 .yscb_workspace_state.json monotonic {s,q} merge, post-write verify, best-effort revision rescue, and GC."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import time
from typing import Literal, Mapping, Optional, Sequence

from core.surface.sdk import ErrorCode, TaskContext, YscbError

from ._prof import prof_scope
from .classifier import encode_branch_slug, normalize_nfc, normalize_rel_path
from .config import (
    MAX_JSON_FILE_BYTES,
    MAX_NULL_TOMBSTONES,
    REMOTE_STATE_FILENAME,
    STATE_VERIFY_SETTLE_SEC,
    STATE_WRITE_RETRY_MAX,
)
from .drive_client import DriveClient, DriveEntry
from .quarantine import make_batch_stamp, quarantine_or_delete_remote_entry


@dataclass(frozen=True, slots=True)
class SeqEntry:
    """Monotonic {s, q} record used in both pushed and tombstones maps."""

    s: Optional[str]
    q: int

    def order_key(self) -> tuple[int, int, str]:
        return (self.q, 1 if self.s is not None else 0, self.s or "")


@dataclass(slots=True)
class RemoteWorkspaceState:
    """In-memory representation of .yscb_workspace_state.json (v=1)."""

    v: int
    next_seq: int
    branches: dict[str, str]
    pushed: dict[str, dict[str, SeqEntry]]
    tombstones: dict[str, dict[str, SeqEntry]]

    @classmethod
    def empty(cls) -> RemoteWorkspaceState:
        return cls(v=1, next_seq=1, branches={}, pushed={}, tombstones={})

    def max_existing_q(self) -> int:
        best = 0
        for tbl in (self.pushed, self.tombstones):
            for by_path in tbl.values():
                for entry in by_path.values():
                    if entry.q > best:
                        best = entry.q
        return best

    def get_pushed(self, branch: str, rel_path: str) -> Optional[SeqEntry]:
        return self.pushed.get(branch, {}).get(rel_path)

    def get_tombstone(self, branch: str, rel_path: str) -> Optional[SeqEntry]:
        return self.tombstones.get(branch, {}).get(rel_path)

    def to_json_bytes(self) -> bytes:
        doc = {
            "v": 1,
            "next_seq": max(self.next_seq, self.max_existing_q() + 1),
            "branches": dict(sorted(self.branches.items())),
            "pushed": {
                b: {p: {"s": e.s, "q": e.q} for p, e in sorted(by_p.items())}
                for b, by_p in sorted(self.pushed.items())
                if by_p
            },
            "tombstones": {
                b: {p: {"s": e.s, "q": e.q} for p, e in sorted(by_p.items())}
                for b, by_p in sorted(self.tombstones.items())
                if by_p
            },
        }
        raw = (json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        if len(raw) > MAX_JSON_FILE_BYTES:
            raise YscbError(ErrorCode.PAYLOAD_TOO_LARGE, f"{REMOTE_STATE_FILENAME} exceeded 4 MiB safety cap.")
        return raw


def parse_workspace_state(raw_bytes: bytes) -> RemoteWorkspaceState:
    """Parse .yscb_workspace_state.json bytes safely; return empty state for empty/missing payload."""
    if not raw_bytes.strip():
        return RemoteWorkspaceState.empty()
    if len(raw_bytes) > MAX_JSON_FILE_BYTES:
        raise YscbError(ErrorCode.PAYLOAD_TOO_LARGE, f"{REMOTE_STATE_FILENAME} exceeded 4 MiB safety cap.")
    try:
        obj = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise YscbError(ErrorCode.STORAGE_CORRUPT, f"Corrupt {REMOTE_STATE_FILENAME}: {exc}") from exc
    if not isinstance(obj, Mapping):
        raise YscbError(ErrorCode.STORAGE_CORRUPT, f"{REMOTE_STATE_FILENAME} root must be an object.")

    st = RemoteWorkspaceState.empty()
    raw_next = obj.get("next_seq", 1)
    st.next_seq = int(raw_next) if isinstance(raw_next, int) and not isinstance(raw_next, bool) and raw_next >= 1 else 1
    raw_branches = obj.get("branches")
    if isinstance(raw_branches, Mapping):
        for k, v in raw_branches.items():
            if isinstance(k, str) and isinstance(v, str):
                st.branches[k] = normalize_nfc(v)

    for field_name, target in (("pushed", st.pushed), ("tombstones", st.tombstones)):
        raw_tbl = obj.get(field_name)
        if not isinstance(raw_tbl, Mapping):
            continue
        for b_name, by_p in raw_tbl.items():
            if not isinstance(b_name, str) or not isinstance(by_p, Mapping):
                continue
            b_norm = normalize_nfc(b_name)
            b_map: dict[str, SeqEntry] = {}
            for p_name, val in by_p.items():
                if not isinstance(p_name, str) or not isinstance(val, Mapping):
                    continue
                q_raw = val.get("q")
                s_raw = val.get("s")
                if isinstance(q_raw, bool) or not isinstance(q_raw, int) or q_raw < 0:
                    continue
                if s_raw is not None and not isinstance(s_raw, str):
                    continue
                b_map[normalize_rel_path(p_name)] = SeqEntry(s=s_raw, q=q_raw)
            if b_map:
                target[b_norm] = b_map
    return st


def merge_workspace_states(base: RemoteWorkspaceState, other: RemoteWorkspaceState) -> RemoteWorkspaceState:
    """Deterministic total-order monotonic merge of two RemoteWorkspaceState objects."""
    merged = RemoteWorkspaceState(
        v=1,
        next_seq=max(base.next_seq, other.next_seq),
        branches={**base.branches, **other.branches},
        pushed={},
        tombstones={},
    )
    for src_a, src_b, dst in (
        (base.pushed, other.pushed, merged.pushed),
        (base.tombstones, other.tombstones, merged.tombstones),
    ):
        all_branches = set(src_a.keys()) | set(src_b.keys())
        for b in all_branches:
            ma = src_a.get(b, {})
            mb = src_b.get(b, {})
            out_b: dict[str, SeqEntry] = {}
            for p in set(ma.keys()) | set(mb.keys()):
                ea = ma.get(p)
                eb = mb.get(p)
                if ea is None:
                    if eb is not None:
                        out_b[p] = eb
                elif eb is None:
                    out_b[p] = ea
                else:
                    out_b[p] = ea if ea.order_key() >= eb.order_key() else eb
            if out_b:
                dst[b] = out_b
    merged.next_seq = max(merged.next_seq, merged.max_existing_q() + 1)
    return merged


@dataclass(frozen=True, slots=True)
class StateMutation:
    """Single pushed or tombstone entry mutation awaiting monotonic commit."""

    kind: Literal["pushed", "tombstone"]
    branch: str
    rel_path: str
    sha256: Optional[str]


_REMOTE_STATE_CACHE_URI = "storage.local://@/cache/remote_state.cache"


def _read_cached_state_bytes(ctx: TaskContext, file_id: str, expected_sha256: str) -> Optional[bytes]:
    """Read raw canonical .yscb_workspace_state.json bytes from local cache iff (file_id, sha256) match exactly."""
    if not file_id or not expected_sha256:
        return None
    try:
        if not ctx.vfs.exists(_REMOTE_STATE_CACHE_URI):
            return None
        blob = ctx.vfs.read_bytes(_REMOTE_STATE_CACHE_URI)
    except YscbError:
        return None
    sep = blob.find(b"\n")
    if sep <= 0:
        return None
    expected_hdr = f"{file_id} {expected_sha256}".encode("ascii")
    if blob[:sep] != expected_hdr:
        return None
    body = blob[sep + 1 :]
    if hashlib.sha256(body).hexdigest() != expected_sha256:
        return None
    return body


def _write_cached_state_bytes(ctx: TaskContext, file_id: str, sha256: str, raw_bytes: bytes) -> None:
    """Persist verified raw canonical .yscb_workspace_state.json bytes keyed by (file_id, sha256)."""
    if not file_id or not sha256:
        return
    try:
        hdr = f"{file_id} {sha256}\n".encode("ascii")
        ctx.vfs.write_bytes(_REMOTE_STATE_CACHE_URI, hdr + raw_bytes)
    except YscbError:
        return


def load_canonical_remote_state_with_dups(
    ctx: TaskContext,
    drive: DriveClient,
    root_folder_id: str,
    *,
    prelisted_entries: Optional[Sequence[DriveEntry]] = None,
    allow_cache_write: bool = False,
) -> tuple[Optional[DriveEntry], RemoteWorkspaceState, tuple[DriveEntry, ...]]:
    """Read .yscb_workspace_state.json with (file_id, sha256) raw-bytes cache; merge duplicates in memory."""
    found = (
        list(prelisted_entries)
        if prelisted_entries is not None
        else drive.list_children(ctx, root_folder_id, name=REMOTE_STATE_FILENAME)
    )
    if not found:
        return None, RemoteWorkspaceState.empty(), ()
    canonical = found[0]
    raw_bytes: Optional[bytes] = None
    if canonical.sha256 is not None:
        raw_bytes = _read_cached_state_bytes(ctx, canonical.file_id, canonical.sha256)
    if raw_bytes is None:
        raw_bytes = drive.download_small_bytes(ctx, canonical.file_id)
        if (
            allow_cache_write
            and canonical.sha256 is not None
            and hashlib.sha256(raw_bytes).hexdigest() == canonical.sha256
        ):
            _write_cached_state_bytes(ctx, canonical.file_id, canonical.sha256, raw_bytes)
    state = parse_workspace_state(raw_bytes)
    dup_entries = tuple(found[1:])
    for dup in dup_entries:
        try:
            dup_state = parse_workspace_state(drive.download_small_bytes(ctx, dup.file_id))
            state = merge_workspace_states(state, dup_state)
        except YscbError as exc:
            if exc.detail.code == ErrorCode.STORAGE_CORRUPT:
                ctx.logger.warning(f"[gdrive-workspace] Ignoring corrupt duplicate state file {dup.file_id}: {exc.detail.message}")
                continue
            raise
    return canonical, state, dup_entries


def is_remote_state_prune_noop(
    remote_state: RemoteWorkspaceState,
    *,
    canonical: Optional[DriveEntry],
    active_branch: str,
    default_branch: str,
    prune_live_slugs: Optional[frozenset[str]],
) -> bool:
    """In-memory precheck returning True iff a prune-only commit would be byte-identical to canonical."""
    if canonical is None or canonical.sha256 is None:
        return False
    base_branch = normalize_nfc(default_branch)
    sim_branches = dict(remote_state.branches)
    if active_branch != base_branch:
        sim_branches[encode_branch_slug(active_branch)] = active_branch
    sim_state = RemoteWorkspaceState(
        v=remote_state.v,
        next_seq=max(remote_state.next_seq, remote_state.max_existing_q() + 1),
        branches=sim_branches,
        pushed=remote_state.pushed,
        tombstones=remote_state.tombstones,
    )
    if prune_live_slugs is not None:
        sim_state = prune_workspace_state(
            sim_state,
            live_branch_slugs=prune_live_slugs,
            active_branch=active_branch,
            default_branch=base_branch,
        )
    sim_sha = hashlib.sha256(sim_state.to_json_bytes()).hexdigest()
    return sim_sha == canonical.sha256


def prune_workspace_state(
    state: RemoteWorkspaceState,
    *,
    live_branch_slugs: frozenset[str],
    active_branch: str = "main",
    default_branch: str = "main",
    max_null_tombstones: int = MAX_NULL_TOMBSTONES,
) -> RemoteWorkspaceState:
    """Prune dead branch keys while preserving default_branch, active_branch, live slugs, and active tombstones."""
    base_branch = normalize_nfc(default_branch)
    live_branches: set[str] = {base_branch, active_branch}
    for b_name, by_p in state.tombstones.items():
        if any(e.s is not None for e in by_p.values()):
            live_branches.add(b_name)
    kept_branch_map: dict[str, str] = {}
    for slug, b_name in state.branches.items():
        if slug in live_branch_slugs or b_name in live_branches:
            kept_branch_map[slug] = b_name
            live_branches.add(b_name)

    pruned_pushed = {b: dict(by_p) for b, by_p in state.pushed.items() if b in live_branches}
    pruned_tombs = {b: dict(by_p) for b, by_p in state.tombstones.items() if b in live_branches}

    null_items: list[tuple[int, str, str, str]] = []
    for kind, tbl in (("pushed", pruned_pushed), ("tombstone", pruned_tombs)):
        for b, by_p in tbl.items():
            for p, entry in by_p.items():
                if entry.s is None:
                    null_items.append((entry.q, kind, b, p))
    if len(null_items) > max_null_tombstones:
        null_items.sort(key=lambda it: it[0])
        to_drop = len(null_items) - max_null_tombstones
        for _q, kind, b, p in null_items[:to_drop]:
            tbl = pruned_pushed if kind == "pushed" else pruned_tombs
            tbl.get(b, {}).pop(p, None)

    return RemoteWorkspaceState(
        v=1,
        next_seq=max(state.next_seq, state.max_existing_q() + 1),
        branches=kept_branch_map,
        pushed={b: m for b, m in pruned_pushed.items() if m},
        tombstones={b: m for b, m in pruned_tombs.items() if m},
    )


def _best_effort_rescue_revisions(
    ctx: TaskContext,
    drive: DriveClient,
    file_id: str,
    *,
    base_rev: Optional[str],
    my_rev: Optional[str],
    current: RemoteWorkspaceState,
) -> RemoteWorkspaceState:
    """Best-effort paginated revisions.list rescue; silently ignores 403/404 per Drive API behavior."""
    if not base_rev or not my_rev or base_rev == my_rev:
        return current
    try:
        revs = drive.list_revisions(ctx, file_id)
    except YscbError:
        return current
    rev_ids = [r[0] for r in revs]
    if base_rev not in rev_ids or my_rev not in rev_ids:
        return current
    i_start = rev_ids.index(base_rev)
    i_end = rev_ids.index(my_rev)
    if i_end <= i_start + 1:
        return current
    merged = current
    for mid_id in rev_ids[i_start + 1 : i_end]:
        try:
            raw = drive.download_revision_bytes(ctx, file_id, mid_id)
            merged = merge_workspace_states(merged, parse_workspace_state(raw))
        except YscbError:
            continue
    return merged


def _all_mutations_survived(
    state: RemoteWorkspaceState,
    mutations: Sequence[StateMutation],
    assigned: Mapping[tuple[str, str, str], int],
) -> bool:
    """Return True iff every local mutation is still present in state with its exact value at >= assigned sequence."""
    for mut in mutations:
        tbl = state.pushed if mut.kind == "pushed" else state.tombstones
        cur_entry = tbl.get(mut.branch, {}).get(mut.rel_path)
        want_q = assigned[(mut.kind, mut.branch, mut.rel_path)]
        if cur_entry is None or cur_entry.q < want_q or cur_entry.s != mut.sha256:
            return False
    return True


def commit_state_mutations_with_verify(
    ctx: TaskContext,
    drive: DriveClient,
    *,
    root_folder_id: str,
    mutations: list[StateMutation],
    active_branch: str,
    default_branch: str = "main",
    prune_live_slugs: Optional[frozenset[str]] = None,
    settle_sec: float = STATE_VERIFY_SETTLE_SEC,
    max_retries: int = STATE_WRITE_RETRY_MAX,
) -> tuple[RemoteWorkspaceState, dict[tuple[str, str, str], int]]:
    """3-phase no-If-Match monotonic merge, PATCH, best-effort revision rescue, and authoritative post-write verify."""
    base_branch = normalize_nfc(default_branch)
    for _attempt in range(max_retries):
        with prof_scope(ctx, "Load"):
            canonical, remote_state, dup_entries = load_canonical_remote_state_with_dups(
                ctx, drive, root_folder_id, allow_cache_write=True
            )
        if not mutations and prune_live_slugs is None and not dup_entries:
            return remote_state, {}
        base_rev = canonical.head_revision_id if canonical is not None else None
        next_q = max(remote_state.next_seq, remote_state.max_existing_q() + 1)
        assigned: dict[tuple[str, str, str], int] = {}

        if active_branch != base_branch:
            remote_state.branches[encode_branch_slug(active_branch)] = active_branch

        for mut in mutations:
            tbl = remote_state.pushed if mut.kind == "pushed" else remote_state.tombstones
            tbl.setdefault(mut.branch, {})[mut.rel_path] = SeqEntry(s=mut.sha256, q=next_q)
            assigned[(mut.kind, mut.branch, mut.rel_path)] = next_q
            next_q += 1
        remote_state.next_seq = next_q

        if prune_live_slugs is not None:
            remote_state = prune_workspace_state(
                remote_state,
                live_branch_slugs=prune_live_slugs,
                active_branch=active_branch,
                default_branch=base_branch,
            )

        payload_bytes = remote_state.to_json_bytes()
        expected_sha = hashlib.sha256(payload_bytes).hexdigest()
        # No-op short-circuit: skip upload + revisions + settle sleep when canonical state is already byte-identical
        if (
            not mutations
            and not dup_entries
            and canonical is not None
            and canonical.sha256 is not None
            and canonical.sha256 == expected_sha
        ):
            return remote_state, assigned

        with prof_scope(ctx, "Upload"):
            written = drive.upload_raw_bytes(
                ctx,
                payload=payload_bytes,
                parent_id=root_folder_id,
                name=REMOTE_STATE_FILENAME,
                existing_file_id=canonical.file_id if canonical is not None else None,
            )
        with prof_scope(ctx, "Rescue"):
            rescued = _best_effort_rescue_revisions(
                ctx, drive, written.file_id, base_rev=base_rev, my_rev=written.head_revision_id, current=remote_state
            )
        if rescued is not remote_state:
            rescued_bytes = rescued.to_json_bytes()
            local_dropped = bool(mutations) and not _all_mutations_survived(rescued, mutations, assigned)
            if rescued_bytes != payload_bytes:
                with prof_scope(ctx, "Upload"):
                    written = drive.upload_raw_bytes(
                        ctx,
                        payload=rescued_bytes,
                        parent_id=root_folder_id,
                        name=REMOTE_STATE_FILENAME,
                        existing_file_id=written.file_id,
                    )
                if not local_dropped:
                    payload_bytes = rescued_bytes
                    expected_sha = hashlib.sha256(payload_bytes).hexdigest()
            if local_dropped:
                # A concurrent writer collided on next_seq and won the merge tie; retry cleanly with updated next_seq.
                continue

        if settle_sec > 0.0:
            with prof_scope(ctx, "Settle"):
                time.sleep(settle_sec)
        with prof_scope(ctx, "Verify"):
            verified = drive.get_file(
                ctx,
                written.file_id,
                fields="id,name,mimeType,headRevisionId,sha256Checksum,parents,trashed,createdTime,modifiedTime,driveId,capabilities(canTrash)",
            )
        # Authoritative parent & liveness assertion (guards against writing into a quarantined duplicate)
        if verified.trashed or root_folder_id not in verified.parents:
            continue
        if verified.sha256 == expected_sha:
            _write_cached_state_bytes(ctx, written.file_id, expected_sha, payload_bytes)
            if dup_entries:
                dup_stamp = make_batch_stamp("state_dup")
                for dup in dup_entries:
                    quarantine_or_delete_remote_entry(
                        ctx,
                        drive,
                        root_folder_id=root_folder_id,
                        entry=dup,
                        rel_path=f"_state_dup_{dup.file_id}.json",
                        batch_stamp=dup_stamp,
                        delete=False,
                    )
            return rescued, assigned

        # Another writer overwrote concurrently; re-read and check whether all our keys survived with exact values
        with prof_scope(ctx, "Verify"):
            latest_raw = drive.download_small_bytes(ctx, written.file_id)
        latest = parse_workspace_state(latest_raw)
        if verified.sha256 is not None and hashlib.sha256(latest_raw).hexdigest() == verified.sha256:
            _write_cached_state_bytes(ctx, written.file_id, verified.sha256, latest_raw)
        all_present = bool(mutations) and not dup_entries
        for mut in mutations:
            tbl = latest.pushed if mut.kind == "pushed" else latest.tombstones
            cur_entry = tbl.get(mut.branch, {}).get(mut.rel_path)
            want_q = assigned[(mut.kind, mut.branch, mut.rel_path)]
            if cur_entry is None or cur_entry.q < want_q or (cur_entry.q == want_q and cur_entry.s != mut.sha256):
                all_present = False
                break
        if all_present:
            return latest, assigned

    raise YscbError(
        ErrorCode.BUSINESS_FAILURE,
        f"Concurrent {REMOTE_STATE_FILENAME} write contention exceeded retry budget; pending markers retained for next sync.",
    )
