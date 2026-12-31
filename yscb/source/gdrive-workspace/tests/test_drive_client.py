"""Tests for drive_client.py: Shared Drive params, batching, pagination, staging cleanup, and error handling."""

from __future__ import annotations

from types import SimpleNamespace

from core.surface.sdk import ErrorCode, YscbError
from dev.testing import WorkspaceTestFixture

from gdrive_workspace.config import GdriveWorkspaceConfig
from gdrive_workspace.drive_client import DriveClient

from tests._fake_drive import FakeSyncTaskContext, make_sandbox_vfs


class TestDriveClient(WorkspaceTestFixture):
    """Covers DriveClient REST/streaming requests, batching, pagination, and error paths."""

    def test_shared_drive_changes_omits_corpora_and_batch_chunks_or_queries(self) -> None:
        recorded_reqs: list[object] = []

        class _StubTransport:
            def request_json(self, _ctx: object, req: object) -> object:
                recorded_reqs.append(req)
                if req.url.endswith("/changes"):
                    return SimpleNamespace(body={"changes": [], "newStartPageToken": "tok_2"})
                return SimpleNamespace(
                    body={
                        "files": [
                            {
                                "id": "f_shared",
                                "name": "multi.txt",
                                "mimeType": "text/plain",
                                "parents": ["p_00", "p_01"],
                                "createdTime": "2026-12-27T00:00:00Z",
                            }
                        ]
                    }
                )

        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        ctx = FakeSyncTaskContext(vfs, GdriveWorkspaceConfig(root_folder_id="root_folder_1"))
        dc = DriveClient(_StubTransport(), drive_id="0A_shared_drive", write_rate_limit_rps=0.0)

        changes, nxt = dc.list_changes(ctx, "tok_1")
        self.assertEqual((changes, nxt), ([], "tok_2"))
        self.assertNotIn("corpora", recorded_reqs[-1].params)
        self.assertEqual(recorded_reqs[-1].params.get("driveId"), "0A_shared_drive")

        recorded_reqs.clear()
        grouped = dc.list_children_batch(ctx, [f"p_{i:02d}" for i in range(30)], max_batch_ids=25)
        self.assertEqual(len(recorded_reqs), 2)
        self.assertEqual(len(grouped["p_00"]), 1)
        self.assertEqual(len(grouped["p_01"]), 1)
        self.assertEqual(dc.list_children_batch(ctx, []), {})

    def test_pagination_move_trash_and_malformed_payload_error_paths(self) -> None:
        """Verify nextPageToken pagination, move/trash params, staging cleanup on error, and non-mapping rejection."""
        vfs = make_sandbox_vfs(self.sandbox, "gdrive-workspace")
        ctx = FakeSyncTaskContext(vfs, GdriveWorkspaceConfig(root_folder_id="root_folder_1"))
        vfs.write_bytes("project://sample.bin", b"PAYLOAD")

        # 1. Non-mapping response bodies raise BUSINESS_FAILURE across REST/upload methods
        class _BadBodyTransport:
            def request_json(self, _ctx: object, _req: object) -> object:
                return SimpleNamespace(body="not-a-mapping")

            def upload_stream(self, _ctx: object, **_kwargs: object) -> object:
                return SimpleNamespace(body=["not", "a", "mapping"])

            def download_to_vfs(self, _ctx: object, **_kwargs: object) -> str:
                raise YscbError(ErrorCode.TRANSPORT_LOST, "simulated download drop")

        bad_dc = DriveClient(_BadBodyTransport(), write_rate_limit_rps=0.0)
        for call_fn in (
            lambda: bad_dc.get_file(ctx, "f1"),
            lambda: bad_dc.list_children(ctx, "p1"),
            lambda: bad_dc.list_children_batch(ctx, ["p1", "p2"]),
            lambda: bad_dc.upload_file(ctx, src_uri="project://sample.bin", parent_id="p1", name="sample.bin"),
            lambda: bad_dc.upload_raw_bytes(ctx, payload=b"{}", parent_id="p1", name="s.json"),
            lambda: bad_dc.list_revisions(ctx, "f1"),
            lambda: bad_dc.get_start_page_token(ctx),
            lambda: bad_dc.list_changes(ctx, "tok_1"),
        ):
            with self.assertRaises(YscbError) as err:
                call_fn()
            self.assertEqual(err.exception.detail.code, ErrorCode.BUSINESS_FAILURE)

        # Verify upload_raw_bytes & download_small_bytes leave zero staging temp residue after errors
        with self.assertRaises(YscbError) as dl_err:
            bad_dc.download_small_bytes(ctx, "f1")
        self.assertEqual(dl_err.exception.detail.code, ErrorCode.TRANSPORT_LOST)
        staging_left = (
            list(vfs.iter_entries("storage.local://@/staging", recursive=True))
            if vfs.exists("storage.local://@/staging")
            else []
        )
        self.assertEqual(staging_left, [])

        # 2. Pagination across nextPageToken for list_children, list_revisions, list_changes + ensure_folder missing id
        req_log: list[object] = []

        class _PagedTransport:
            def request_json(self, _ctx: object, req: object) -> object:
                req_log.append(req)
                if req.method == "POST":
                    return SimpleNamespace(body={})  # missing id -> BUSINESS_FAILURE
                if req.method == "PATCH":
                    return SimpleNamespace(body={"id": "f1"})
                if req.url.endswith("/revisions"):
                    if req.params.get("pageToken") == "r2":
                        return SimpleNamespace(body={"revisions": [{"id": "rev2", "md5Checksum": "m2"}]})
                    return SimpleNamespace(body={"nextPageToken": "r2", "revisions": [{"id": "rev1", "md5Checksum": "m1"}]})
                if req.url.endswith("/changes"):
                    if req.params.get("pageToken") == "c2":
                        return SimpleNamespace(body={"changes": [{"fileId": "f2"}], "newStartPageToken": "c3"})
                    return SimpleNamespace(body={"changes": [{"fileId": "f1"}], "nextPageToken": "c2"})
                if req.params.get("pageToken") == "p2":
                    return SimpleNamespace(body={"files": [{"id": "id_2", "name": "b.txt", "mimeType": "text/plain", "parents": ["root"]}]})
                if "name = 'empty_folder'" in req.params.get("q", ""):
                    return SimpleNamespace(body={"files": []})
                return SimpleNamespace(
                    body={
                        "nextPageToken": "p2",
                        "files": [{"id": "id_1", "name": "a.txt", "mimeType": "text/plain", "parents": ["root"]}],
                    }
                )

        paged_dc = DriveClient(_PagedTransport(), write_rate_limit_rps=0.0)
        self.assertEqual([e.file_id for e in paged_dc.list_children(ctx, "root")], ["id_1", "id_2"])
        self.assertEqual(paged_dc.list_revisions(ctx, "f1"), [("rev1", "m1"), ("rev2", "m2")])
        chs, tok = paged_dc.list_changes(ctx, "c1")
        self.assertEqual(([c["fileId"] for c in chs], tok), (["f1", "f2"], "c3"))

        with self.assertRaises(YscbError) as ef_err:
            paged_dc.ensure_folder(ctx, "root", "empty_folder")
        self.assertEqual(ef_err.exception.detail.code, ErrorCode.BUSINESS_FAILURE)

        req_log.clear()
        paged_dc.move_entry(ctx, "f1", old_parents=("old_p", "new_p"), new_parent_id="new_p")
        self.assertEqual(req_log[-1].params.get("addParents"), "new_p")
        self.assertEqual(req_log[-1].params.get("removeParents"), "old_p")
        paged_dc.trash_file(ctx, "f1")
        self.assertEqual(req_log[-1].body, {"trashed": True})
