"""Tests for remote_state.py: monotonic {s,q} merge, revision rescue, next_seq races, and SHA raw-bytes cache."""

from __future__ import annotations

from core.surface.sdk import ErrorCode, YscbError
from dev.testing import WorkspaceTestFixture

from gdrive_workspace.config import REMOTE_STATE_FILENAME, GdriveWorkspaceConfig
from gdrive_workspace.remote_state import (
    RemoteWorkspaceState,
    SeqEntry,
    StateMutation,
    commit_state_mutations_with_verify,
    load_canonical_remote_state_with_dups,
    parse_workspace_state,
)

from tests._fake_drive import FakeDriveClient, FakeSyncTaskContext, make_sandbox_vfs


class TestRemoteState(WorkspaceTestFixture):
    """Covers concurrent state writes, revision rescue, duplicate merging, and local SHA caching."""

    def test_concurrent_state_no_if_match_403_revisions_and_no_zombie_tombstone(self) -> None:
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)
        drive = FakeDriveClient(root_id="root_folder_1")
        drive.fail_revisions_403 = True

        st1 = RemoteWorkspaceState(
            v=1, next_seq=5, branches={"feat__x--11111111": "feat/x"},
            pushed={"main": {"a.txt": SeqEntry("aaa", 3)}},
            tombstones={"feat/x": {"old.txt": SeqEntry("oldsha", 4)}},
        )
        st2 = RemoteWorkspaceState(
            v=1, next_seq=7, branches={},
            pushed={"main": {"b.txt": SeqEntry("bbb", 6)}},
            tombstones={"feat/x": {"old.txt": SeqEntry(None, 6)}},
        )
        f1 = drive.add_file("root_folder_1", REMOTE_STATE_FILENAME, st1.to_json_bytes(), created_time="2026-12-27T00:00:01Z")
        f2 = drive.add_file("root_folder_1", REMOTE_STATE_FILENAME, st2.to_json_bytes(), created_time="2026-12-27T00:00:02Z")

        def _peer_overwrite(d: FakeDriveClient) -> None:
            peer_st = RemoteWorkspaceState(
                v=1, next_seq=9, branches={},
                pushed={"main": {"peer.txt": SeqEntry("ppp", 8)}},
                tombstones={},
            )
            d.update_file_bytes(f1, peer_st.to_json_bytes())

        drive.on_before_state_upload = _peer_overwrite
        final_st, assigned = commit_state_mutations_with_verify(
            ctx, drive,
            root_folder_id="root_folder_1",
            mutations=[StateMutation("pushed", "main", "mine.txt", "mmm")],
            active_branch="main",
            settle_sec=0.0,
        )
        self.assertIn("root_folder_1", drive.nodes[f1].parents)
        self.assertNotIn("root_folder_1", drive.nodes[f2].parents)
        self.assertIn(("pushed", "main", "mine.txt"), assigned)
        self.assertEqual(final_st.get_pushed("main", "mine.txt").s, "mmm")
        self.assertEqual(final_st.get_pushed("main", "a.txt").s, "aaa")
        self.assertEqual(final_st.get_pushed("main", "b.txt").s, "bbb")
        self.assertIsNone(final_st.get_tombstone("feat/x", "old.txt").s)

    def test_concurrent_same_seq_rescue_does_not_drop_local_delete(self) -> None:
        """When revision rescue drops a local delete (s=None) on same next_seq tie, retry cleanly instead of faking success."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)
        drive = FakeDriveClient(root_id="root_folder_1")

        base_st = RemoteWorkspaceState(
            v=1, next_seq=5, branches={},
            pushed={"main": {"doc.txt": SeqEntry("orig_sha", 4)}},
            tombstones={},
        )
        f1 = drive.add_file("root_folder_1", REMOTE_STATE_FILENAME, base_st.to_json_bytes(), created_time="2026-12-27T00:00:01Z")

        def _peer_same_seq_race(d: FakeDriveClient) -> None:
            peer_st = RemoteWorkspaceState(
                v=1, next_seq=7, branches={},
                pushed={
                    "main": {
                        "doc.txt": SeqEntry("peer_sha", 5),
                        "other.txt": SeqEntry("other_sha", 6),
                    }
                },
                tombstones={},
            )
            d.update_file_bytes(f1, peer_st.to_json_bytes())

        # With max_retries=1, dropped local delete MUST fail rather than returning false success
        drive.on_before_state_upload = _peer_same_seq_race
        with self.assertRaises(YscbError) as err_ctx:
            commit_state_mutations_with_verify(
                ctx, drive,
                root_folder_id="root_folder_1",
                mutations=[StateMutation("pushed", "main", "doc.txt", None)],
                active_branch="main",
                settle_sec=0.0,
                max_retries=1,
            )
        self.assertEqual(err_ctx.exception.detail.code, ErrorCode.BUSINESS_FAILURE)

        # Reset and retry with default retry budget: preserves BOTH peer's other.txt AND local delete at higher seq
        drive.update_file_bytes(f1, base_st.to_json_bytes())
        drive.on_before_state_upload = _peer_same_seq_race
        final_st, assigned = commit_state_mutations_with_verify(
            ctx, drive,
            root_folder_id="root_folder_1",
            mutations=[StateMutation("pushed", "main", "doc.txt", None)],
            active_branch="main",
            settle_sec=0.0,
        )
        committed_q = assigned[("pushed", "main", "doc.txt")]
        self.assertGreater(committed_q, 6)
        self.assertEqual(final_st.get_pushed("main", "doc.txt"), SeqEntry(None, committed_q))
        self.assertEqual(final_st.get_pushed("main", "other.txt"), SeqEntry("other_sha", 6))
        persisted = parse_workspace_state(drive.nodes[f1].content)
        self.assertEqual(persisted.get_pushed("main", "doc.txt"), SeqEntry(None, committed_q))
        self.assertEqual(persisted.get_pushed("main", "other.txt"), SeqEntry("other_sha", 6))

    def test_state_sha_cache_and_dup_only_commit(self) -> None:
        """Verify raw-bytes SHA cache read/write isolation and dup-only state commit merging."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        cfg = GdriveWorkspaceConfig(root_folder_id="root_folder_1")
        ctx = FakeSyncTaskContext(vfs, cfg)
        drive = FakeDriveClient(root_id="root_folder_1")

        st_a = RemoteWorkspaceState.empty()
        st_a.pushed.setdefault("main", {})["a.txt"] = SeqEntry(s="sha_a", q=1)
        st_b = RemoteWorkspaceState.empty()
        st_b.pushed.setdefault("main", {})["b.txt"] = SeqEntry(s="sha_b", q=2)
        s1 = drive.add_file("root_folder_1", REMOTE_STATE_FILENAME, st_a.to_json_bytes(), created_time="2026-12-27T00:01:00Z")
        s2 = drive.add_file("root_folder_1", REMOTE_STATE_FILENAME, st_b.to_json_bytes(), created_time="2026-12-27T00:02:00Z")

        # 1. Dup-only commit merges and quarantines duplicate state files
        merged_st, _ = commit_state_mutations_with_verify(
            ctx, drive, root_folder_id="root_folder_1",
            mutations=[], active_branch="main", default_branch="main",
            prune_live_slugs=None, settle_sec=0.0,
        )
        self.assertEqual(merged_st.get_pushed("main", "a.txt").s, "sha_a")
        self.assertEqual(merged_st.get_pushed("main", "b.txt").s, "sha_b")
        self.assertIn("root_folder_1", drive.nodes[s1].parents)
        self.assertNotIn("root_folder_1", drive.nodes[s2].parents)

        # 2. Raw-bytes SHA cache: allow_cache_write=False never populates; allow_cache_write=True caches for 0-network hit
        cache_uri = "storage.local://@/cache/remote_state.cache"
        if vfs.exists(cache_uri):
            vfs.delete(cache_uri)
        entry = drive.nodes[s1].to_entry()
        drive.network_calls = 0
        load_canonical_remote_state_with_dups(ctx, drive, "root_folder_1", prelisted_entries=(entry,), allow_cache_write=False)
        self.assertFalse(vfs.exists(cache_uri))
        self.assertEqual(drive.network_calls, 1)

        drive.network_calls = 0
        load_canonical_remote_state_with_dups(ctx, drive, "root_folder_1", prelisted_entries=(entry,), allow_cache_write=True)
        self.assertTrue(vfs.exists(cache_uri))
        self.assertEqual(drive.network_calls, 1)

        drive.network_calls = 0
        load_canonical_remote_state_with_dups(ctx, drive, "root_folder_1", prelisted_entries=(entry,), allow_cache_write=False)
        self.assertEqual(drive.network_calls, 0)
