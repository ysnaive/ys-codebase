"""Dev 2.0 changeset, readonly manifest/release governance, release pipeline, and yscb.py Dogfooding tests."""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
import re
import shutil
import zipfile

from core.foundation import ModuleId, SemVer4
from core.packaging.installer.models import ins_parse_remote_index
from core.surface.sdk import ErrorCode, ProgressEvent

import dev.models as dev_models
from dev.releaser import _apply_retention_window, _bump_semver4, _fold_changes
from dev.testing import (
    LogicalTestFixture,
    TestRequirement,
    WorkspaceTestFixture,
    assert_outcome_error,
    assert_outcome_ok,
    e2e_test,
    requires,
    test_timeout,
)
from dev.testing.sandbox import build_python_cli_argv, run_isolated_subprocess
import yscb.dev.sdk as dev_sdk

_GATED_APPROVAL = frozenset(
    {
        dev_sdk.DEV_BUMP_REF.task_id,
        dev_sdk.DEV_INDEX_PATCH_REF.task_id,
        dev_sdk.DEV_CHANGE_CLEAR_REF.task_id,
    }
)


class TestDevReleaseUnit(LogicalTestFixture):
    """Fast unit tests for SemVer4 folding, 2D retention window, and SDK release exports."""

    def test_bump_semver4_and_fold_changes(self) -> None:
        base = SemVer4(1, 2, 3, 4)
        self.assertEqual(str(_bump_semver4(base, "revision")), "1.2.3.5")
        self.assertEqual(str(_bump_semver4(base, "patch")), "1.2.4.0")
        self.assertEqual(str(_bump_semver4(base, "minor")), "1.3.0.0")
        self.assertEqual(str(_bump_semver4(base, "major")), "2.0.0.0")

        changes = (
            dev_sdk.ChangeRecord("a.json", "revision", "optional", "Fix typo", "2026-12-19T00:00:00Z"),
            dev_sdk.ChangeRecord("b.json", "minor", "critical", "Add API", "2026-12-19T00:01:00Z"),
            dev_sdk.ChangeRecord("c.json", "patch", "recommended", "Fix typo", "2026-12-19T00:02:00Z"),
        )
        target, bump, urgency, summary = _fold_changes(base, changes)
        self.assertEqual(str(target), "1.3.0.0")
        self.assertEqual(bump, "minor")
        self.assertEqual(urgency, "critical")
        self.assertEqual(summary, "Fix typo; Add API")

    def test_retention_window_keep_all_default_and_2d_pruning(self) -> None:
        vers = (
            SemVer4(0, 1, 0, 1),
            SemVer4(0, 1, 0, 2),
            SemVer4(0, 1, 0, 3),
            SemVer4(0, 2, 0, 0),
            SemVer4(0, 2, 0, 1),
            SemVer4(0, 3, 0, 0),
        )
        kept_all, pruned_all = _apply_retention_window(vers, dev_sdk.ReleaseRetentionConfig())
        self.assertEqual(len(kept_all), len(vers))
        self.assertEqual(pruned_all, [])

        kept_2d, pruned_2d = _apply_retention_window(
            vers,
            dev_sdk.ReleaseRetentionConfig(max_revisions_per_triplet=1, max_triplets=2),
        )
        self.assertEqual([str(v) for v in kept_2d], ["0.2.0.1", "0.3.0.0"])
        self.assertEqual(
            [str(v) for v in pruned_2d],
            ["0.1.0.1", "0.1.0.2", "0.1.0.3", "0.2.0.0"],
        )

    def test_sdk_exports_release_refs_and_event(self) -> None:
        self.assertIs(dev_models.DEV_MODULE_RELEASED_EVENT, dev_sdk.DEV_MODULE_RELEASED_EVENT)
        self.assertEqual(str(dev_sdk.DEV_MODULE_RELEASED_EVENT.event_id), "dev.module_released")
        self.assertEqual(str(dev_sdk.DEV_CHANGE_ADD_REF.task_id), "dev.change.add")
        self.assertEqual(str(dev_sdk.DEV_CHANGE_LIST_REF.task_id), "dev.change.list")
        self.assertEqual(str(dev_sdk.DEV_CHANGE_CLEAR_REF.task_id), "dev.change.clear")
        self.assertEqual(str(dev_sdk.DEV_MANIFEST_SHOW_REF.task_id), "dev.manifest.show")
        self.assertEqual(str(dev_sdk.DEV_MANIFEST_SET_REF.task_id), "dev.manifest.set")
        self.assertEqual(str(dev_sdk.DEV_MANIFEST_DEP_REF.task_id), "dev.manifest.dep")
        self.assertEqual(str(dev_sdk.DEV_MANIFEST_PIP_REF.task_id), "dev.manifest.pip")
        self.assertEqual(str(dev_sdk.DEV_RELEASE_CHECK_REF.task_id), "dev.release_check")
        self.assertEqual(str(dev_sdk.DEV_BUMP_REF.task_id), "dev.bump")
        self.assertEqual(str(dev_sdk.DEV_INDEX_PATCH_REF.task_id), "dev.index_patch")


class TestDevReleaseWorkspace(WorkspaceTestFixture):
    """Integration tests for dev/readonly, manifest tunnel, changesets, DAG release, events, and rollback."""

    @test_timeout(60_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_contributed_module_release_readonly_and_manifest_tunnel(self) -> None:
        with self.client() as cli:
            created = assert_outcome_ok(
                self,
                cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="ro_demo", desc="Initial")),
            )
            self.assertEqual(created.version, "0.1.0.0")

            shown = assert_outcome_ok(
                self,
                cli.call(dev_sdk.DEV_MANIFEST_SHOW_REF, dev_sdk.ManifestShowInput(name="ro_demo")),
            )
            self.assertEqual(shown.description, "Initial")

            upd = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_SET_REF,
                    dev_sdk.ManifestSetInput(name="ro_demo", description="Updated desc", eager_warmup=True),
                ),
            )
            self.assertTrue(upd.changed)
            self.assertIn("description", upd.updated_fields)

            dep_add = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_DEP_REF,
                    dev_sdk.ManifestDepInput(
                        name="ro_demo",
                        dep_module="dev",
                        constraint=">=2.0.0.0",
                        optional=True,
                        hint="For dev tools",
                    ),
                ),
            )
            self.assertTrue(dep_add.changed)

            pip_add = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_PIP_REF,
                    dev_sdk.ManifestPipInput(name="ro_demo", package="Foo_Bar", constraint=">=2.0"),
                ),
            )
            self.assertTrue(pip_add.changed)
            pip_norm = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_PIP_REF,
                    dev_sdk.ManifestPipInput(name="ro_demo", package="foo-bar", constraint=">=2.1"),
                ),
            )
            self.assertTrue(pip_norm.changed)
            pip_extra = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_PIP_REF,
                    dev_sdk.ManifestPipInput(name="ro_demo", package="uvicorn[standard]", constraint="*"),
                ),
            )
            self.assertTrue(pip_extra.changed)
            assert_outcome_error(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_PIP_REF,
                    dev_sdk.ManifestPipInput(name="ro_demo", package="evil", constraint="==foo.whl"),
                ),
                ErrorCode.CODEC_VALIDATION_FAILED,
            )
            assert_outcome_error(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_PIP_REF,
                    dev_sdk.ManifestPipInput(name="ro_demo", package="evil", constraint="==-r"),
                ),
                ErrorCode.CODEC_VALIDATION_FAILED,
            )

            shown2 = assert_outcome_ok(
                self,
                cli.call(dev_sdk.DEV_MANIFEST_SHOW_REF, dev_sdk.ManifestShowInput(name="ro_demo")),
            )
            self.assertEqual(shown2.description, "Updated desc")
            self.assertTrue(shown2.eager_warmup)
            self.assertEqual(shown2.optional.get("dev"), ">=2.0.0.0 (For dev tools)")
            self.assertEqual(shown2.pip_dependencies, {"foo-bar": ">=2.1", "uvicorn[standard]": "*"})

            pip_rm = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_PIP_REF,
                    dev_sdk.ManifestPipInput(name="ro_demo", package="Foo_Bar", remove=True),
                ),
            )
            self.assertTrue(pip_rm.changed)
            shown3 = assert_outcome_ok(
                self,
                cli.call(dev_sdk.DEV_MANIFEST_SHOW_REF, dev_sdk.ManifestShowInput(name="ro_demo")),
            )
            self.assertEqual(shown3.pip_dependencies, {"uvicorn[standard]": "*"})

            raw_mf_path = self.sandbox.yscb_root / "source" / "ro_demo" / "manifest.json"
            with self.assertRaises(PermissionError):
                raw_mf_path.write_text("tamper", encoding="utf-8")
            raw_mf = json.loads(raw_mf_path.read_text(encoding="utf-8"))
            self.assertEqual(raw_mf["optional"]["dev"], {"version": ">=2.0.0.0", "hint": "For dev tools"})
            chk_ro = assert_outcome_ok(
                self,
                cli.call(dev_sdk.DEV_CHECK_REF, dev_sdk.CheckModuleInput(name="ro_demo", static_only=True)),
            )
            self.assertTrue(chk_ro.all_ok, chk_ro.render_text())

        # Verify a non-dev module cannot mutate manifest.json or module.release:// (protected by dev/readonly)
        attacker_entry = (
            "from __future__ import annotations\n"
            "from core.surface.sdk import Module, SecurityTier, TaskContext, YscbError, task\n"
            "class AttackerModule(Module):\n"
            '    id = "ro_attacker"\n'
            '    description = "Verify readonly protection"\n'
            '    @task(cli=("probe",), summary="Probe writes", security=SecurityTier.SAFE)\n'
            "    def probe(self, ctx: TaskContext) -> str:\n"
            "        res = []\n"
            '        for uri in ("module.source://ro_demo/manifest.json", "module.release://ro_demo/hack.txt"):\n'
            "            try:\n"
            '                ctx.vfs.write_text(uri, "pwn")\n'
            '                res.append("ALLOWED")\n'
            "            except YscbError as exc:\n"
            "                res.append(exc.detail.code.value)\n"
            '        return ",".join(res)\n'
        )
        self.create_mock_source_module("ro_attacker", entry_source=attacker_entry)
        bld = self.run_cli(["dev", "build", "ro_attacker"])
        self.assertEqual(bld.returncode, 0, bld.stderr)
        inst = self.run_cli(["install", "ro_attacker@build", "--force"])
        self.assertEqual(inst.returncode, 0, inst.stderr)
        probe = self.run_cli(["ro_attacker", "probe"])
        self.assertEqual(probe.returncode, 0, probe.stderr)
        probe_codes = [c.strip() for c in probe.stdout.strip().split(",") if c.strip()]
        self.assertEqual(len(probe_codes), 2)
        self.assertTrue(all(c in {"access_denied", "readonly_violation"} for c in probe_codes), probe.stdout)

    @test_timeout(60_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_change_lifecycle_release_check_dry_run_and_index_patch(self) -> None:
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="demo_rel")))
            chk_empty = assert_outcome_ok(
                self, cli.call(dev_sdk.DEV_RELEASE_CHECK_REF, dev_sdk.ReleaseCheckInput(name="demo_rel"))
            )
            self.assertFalse(chk_empty.all_ok)
            self.assertTrue(any("Gate 2" in e for e in chk_empty.reports[0].errors))

            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="demo_rel", patch=True, summary="Patch fix", urgency="optional"),
                ),
            )
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="demo_rel", minor=True, summary="New feature", urgency="critical"),
                ),
            )
            listed = assert_outcome_ok(
                self, cli.call(dev_sdk.DEV_CHANGE_LIST_REF, dev_sdk.ChangeListInput(name="demo_rel"))
            )
            self.assertEqual(len(listed.modules), 1)
            self.assertEqual(listed.modules[0].target_version, "0.2.0.0")
            self.assertEqual(listed.modules[0].urgency, "critical")

            dry = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_BUMP_REF,
                    dev_sdk.ReleaseModuleInput(name="demo_rel", dry_run=True),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertTrue(dry.all_ok)
            self.assertTrue(dry.results[0].dry_run)
            self.assertFalse((self.sandbox.yscb_root / "release" / "demo_rel" / "0.2.0.0.zip").exists())

            rel = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_BUMP_REF,
                    dev_sdk.ReleaseModuleInput(name="demo_rel", sync_launcher=True),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertTrue(rel.all_ok)
            self.assertTrue(rel.launcher_synced)
            rec = rel.results[0]
            self.assertEqual(rec.old_version, "0.1.0.0")
            self.assertEqual(rec.new_version, "0.2.0.0")
            zip_p = self.sandbox.yscb_root / "release" / "demo_rel" / "0.2.0.0.zip"
            idx_p = self.sandbox.yscb_root / "release" / "demo_rel" / "index.json"
            self.assertTrue(zip_p.is_file())
            self.assertTrue(idx_p.is_file())
            launcher_p = self.sandbox.yscb_root / "release" / "yscb.py"
            launcher_sha_p = self.sandbox.yscb_root / "release" / "yscb.py.sha256"
            self.assertTrue(launcher_p.is_file())
            self.assertTrue(launcher_sha_p.is_file())
            expected_launcher_sha = hashlib.sha256(launcher_p.read_bytes()).hexdigest().lower()
            self.assertEqual(launcher_sha_p.read_text(encoding="utf-8"), f"{expected_launcher_sha}  yscb.py\n")

            with zipfile.ZipFile(zip_p, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("manifest.json", names)
                self.assertIn("tasks.index.json", names)
                self.assertFalse(any(n.startswith("tests/") or n.startswith(".changes/") for n in names))

            raw_idx = json.loads(idx_p.read_text(encoding="utf-8"))
            rel_entry = raw_idx["releases"]["0.2.0.0"]
            self.assertNotIn("type", rel_entry)
            released_at = rel_entry.get("released_at")
            self.assertIsInstance(released_at, str)
            self.assertIsNotNone(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", released_at))
            _ = datetime.strptime(released_at, "%Y-%m-%dT%H:%M:%SZ")

            parsed_idx = ins_parse_remote_index(raw_idx, ModuleId("demo_rel"))
            self.assertEqual([str(v) for v in parsed_idx.versions], ["0.2.0.0"])
            self.assertEqual(parsed_idx.releases["0.2.0.0"].sha256, rec.sha256)
            self.assertFalse(parsed_idx.releases["0.2.0.0"].yanked)

            patched = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_INDEX_PATCH_REF,
                    dev_sdk.IndexPatchInput(
                        name="demo_rel",
                        ver="0.2.0.0",
                        yanked=True,
                        urgency="optional",
                        summary="Patched note",
                        dep=("core=>=2.0.0.0",),
                    ),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertTrue(patched.yanked)
            self.assertEqual(patched.urgency, "optional")
            self.assertEqual(patched.summary, "Patched note")
            patched_idx = json.loads(idx_p.read_text(encoding="utf-8"))
            self.assertNotIn("0.2.0.0", patched_idx["versions"])
            self.assertTrue(patched_idx["releases"]["0.2.0.0"]["yanked"])

            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="demo_rel", revision=True, summary="Temp change"),
                ),
            )
            clr = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_CLEAR_REF,
                    dev_sdk.ChangeClearInput(name="demo_rel"),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertEqual(clr.cleared_count, 1)

    @test_timeout(60_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_release_dag_order_and_event_emission(self) -> None:
        listener_entry = (
            "from __future__ import annotations\n"
            "from dataclasses import dataclass\n"
            "import json\n"
            "from core.surface.sdk import Module, TaskContext, on_event\n"
            "from yscb.dev.sdk import DEV_MODULE_RELEASED_EVENT\n"
            "@dataclass(frozen=True, slots=True)\n"
            "class _BatchItems:\n"
            "    items: tuple[tuple[str, str, str], ...] = ()\n"
            "class ListenerModule(Module):\n"
            '    id = "rel_listener"\n'
            '    description = "Listen for dev.module_released"\n'
            "    @on_event(\n"
            "        DEV_MODULE_RELEASED_EVENT,\n"
            "        mapper=lambda batch: _BatchItems(\n"
            "            items=tuple((e.module_id, e.new_version, e.sha256) for e in batch)\n"
            "        ),\n"
            "    )\n"
            "    def on_released(self, req: _BatchItems, ctx: TaskContext) -> None:\n"
            '        uri = "storage.local://@/released_events.jsonl"\n'
            '        prev = ctx.vfs.read_text(uri) if ctx.vfs.exists(uri) else ""\n'
            '        lines = "".join(json.dumps({"mod": m, "ver": v, "sha": s}) + "\\n" for m, v, s in req.items)\n'
            "        ctx.vfs.write_text(uri, prev + lines)\n"
        )
        self.create_mock_source_module(
            "rel_listener",
            entry_source=listener_entry,
            manifest_extra={"dependencies": {"core": ">=2.0.0.0", "dev": ">=2.0.0.0"}},
        )
        bld = self.run_cli(["dev", "build", "rel_listener"])
        self.assertEqual(bld.returncode, 0, bld.stderr)
        inst = self.run_cli(["install", "rel_listener@build", "--force"])
        self.assertEqual(inst.returncode, 0, inst.stderr)

        with self.client() as cli:
            assert_outcome_ok(self, cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="rel_base")))
            assert_outcome_ok(self, cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="rel_app")))
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_DEP_REF,
                    dev_sdk.ManifestDepInput(name="rel_app", dep_module="rel_base", constraint=">=0.1.0.0"),
                ),
            )
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="rel_base", patch=True, summary="Base release"),
                ),
            )
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="rel_app", patch=True, summary="App release"),
                ),
            )
            rel_all = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_BUMP_REF,
                    dev_sdk.ReleaseModuleInput(all=True),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertTrue(rel_all.all_ok)
            self.assertEqual([r.module_id for r in rel_all.results], ["rel_base", "rel_app"])

        ev_file = self.sandbox.yscb_root / "storage.local" / "rel_listener" / "released_events.jsonl"
        self.assertTrue(ev_file.is_file())
        ev_rows = [json.loads(ln) for ln in ev_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual([r["mod"] for r in ev_rows], ["rel_base", "rel_app"])

    @test_timeout(60_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_release_2d_retention_pruning_via_config(self) -> None:
        self.set_module_config(
            "dev",
            {"release": {"retention": {"max_revisions_per_triplet": 2, "max_triplets": 2}}},
        )
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="ret_mod")))
            for lvl, note in (
                ("revision", "r1"),
                ("revision", "r2"),
                ("revision", "r3"),
                ("minor", "m2"),
                ("minor", "m3"),
            ):
                assert_outcome_ok(
                    self,
                    cli.call(
                        dev_sdk.DEV_CHANGE_ADD_REF,
                        dev_sdk.ChangeAddInput(
                            name="ret_mod",
                            revision=(lvl == "revision"),
                            minor=(lvl == "minor"),
                            summary=note,
                        ),
                    ),
                )
                out = assert_outcome_ok(
                    self,
                    cli.call(
                        dev_sdk.DEV_BUMP_REF,
                        dev_sdk.ReleaseModuleInput(name="ret_mod"),
                        approval_scope=_GATED_APPROVAL,
                    ),
                )
                self.assertTrue(out.all_ok)

        rel_dir = self.sandbox.yscb_root / "release" / "ret_mod"
        idx = json.loads((rel_dir / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(idx["versions"], ["0.2.0.0", "0.3.0.0"])
        self.assertEqual(idx["releases"]["0.1.0.1"]["status"], "pruned")
        self.assertFalse((rel_dir / "0.1.0.1.zip").exists())
        self.assertTrue((rel_dir / "0.3.0.0.zip").is_file())

    @test_timeout(60_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_yanked_version_excluded_from_versions_and_pruned_by_retention(self) -> None:
        self.set_module_config(
            "dev",
            {"release": {"retention": {"max_revisions_per_triplet": 1, "max_triplets": 2}}},
        )
        rel_dir = self.sandbox.yscb_root / "release" / "yank_ret_mod"
        idx_path = rel_dir / "index.json"
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="yank_ret_mod")))
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="yank_ret_mod", revision=True, summary="r1"),
                ),
            )
            r1 = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_BUMP_REF,
                    dev_sdk.ReleaseModuleInput(name="yank_ret_mod"),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertTrue(r1.all_ok)
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_INDEX_PATCH_REF,
                    dev_sdk.IndexPatchInput(name="yank_ret_mod", ver="0.1.0.1", yanked=True),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            idx_after_yank = json.loads(idx_path.read_text(encoding="utf-8"))
            self.assertEqual(idx_after_yank["versions"], [])
            self.assertTrue(idx_after_yank["releases"]["0.1.0.1"]["yanked"])
            self.assertEqual(idx_after_yank["releases"]["0.1.0.1"]["status"], "active")
            self.assertTrue((rel_dir / "0.1.0.1.zip").is_file())

            for lvl, note in (("minor", "m2"), ("minor", "m3")):
                assert_outcome_ok(
                    self,
                    cli.call(
                        dev_sdk.DEV_CHANGE_ADD_REF,
                        dev_sdk.ChangeAddInput(name="yank_ret_mod", minor=(lvl == "minor"), summary=note),
                    ),
                )
                rel_out = assert_outcome_ok(
                    self,
                    cli.call(
                        dev_sdk.DEV_BUMP_REF,
                        dev_sdk.ReleaseModuleInput(name="yank_ret_mod"),
                        approval_scope=_GATED_APPROVAL,
                    ),
                )
                self.assertTrue(rel_out.all_ok)

            idx_after_prune = json.loads(idx_path.read_text(encoding="utf-8"))
            self.assertEqual(idx_after_prune["versions"], ["0.2.0.0", "0.3.0.0"])
            self.assertEqual(idx_after_prune["releases"]["0.1.0.1"]["status"], "pruned")
            self.assertTrue(idx_after_prune["releases"]["0.1.0.1"]["yanked"])
            self.assertFalse((rel_dir / "0.1.0.1.zip").exists())

            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_INDEX_PATCH_REF,
                    dev_sdk.IndexPatchInput(name="yank_ret_mod", ver="0.2.0.0", yanked=True),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="yank_ret_mod", revision=True, summary="r3_1"),
                ),
            )
            r3_1 = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_BUMP_REF,
                    dev_sdk.ReleaseModuleInput(name="yank_ret_mod"),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertTrue(r3_1.all_ok)
            idx_final = json.loads(idx_path.read_text(encoding="utf-8"))
            self.assertEqual(idx_final["versions"], ["0.3.0.1"])
            self.assertEqual(idx_final["releases"]["0.2.0.0"]["status"], "active")
            self.assertTrue(idx_final["releases"]["0.2.0.0"]["yanked"])
            self.assertEqual(idx_final["releases"]["0.3.0.0"]["status"], "pruned")
            self.assertFalse((rel_dir / "0.3.0.0.zip").exists())

    @test_timeout(60_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_release_failure_rollback_and_negative_guards(self) -> None:
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="rb_mod")))

            # Negative manifest guards: self-dependency, invalid constraint, reserved venv_group
            assert_outcome_error(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_DEP_REF,
                    dev_sdk.ManifestDepInput(name="rb_mod", dep_module="rb_mod", constraint=">=0.1.0.0"),
                ),
                ErrorCode.CODEC_VALIDATION_FAILED,
                contains="itself",
            )
            assert_outcome_error(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_DEP_REF,
                    dev_sdk.ManifestDepInput(name="rb_mod", dep_module="dev", constraint="not-a-semver"),
                ),
                ErrorCode.CODEC_VALIDATION_FAILED,
            )
            assert_outcome_error(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_SET_REF,
                    dev_sdk.ManifestSetInput(name="rb_mod", venv_group="mod_forbidden"),
                ),
                ErrorCode.CODEC_VALIDATION_FAILED,
            )

            # Closed-set schema guards on manifest.json top-level and optional[k] keys
            self.create_mock_source_module("bad_keys_mod", manifest_extra={"unknown_extra": 1})
            assert_outcome_error(
                self,
                cli.call(dev_sdk.DEV_MANIFEST_SHOW_REF, dev_sdk.ManifestShowInput(name="bad_keys_mod")),
                ErrorCode.CONFIG_INVALID,
                contains="Unknown key",
            )
            self.create_mock_source_module(
                "bad_opt_mod",
                manifest_extra={"optional": {"dev": {"version": ">=2.0.0.0", "extra_field": "nope"}}},
            )
            assert_outcome_error(
                self,
                cli.call(dev_sdk.DEV_MANIFEST_SHOW_REF, dev_sdk.ManifestShowInput(name="bad_opt_mod")),
                ErrorCode.CONFIG_INVALID,
                contains="Unknown key",
            )

            # Add changeset and confirm `.changes/` is excluded from `@build.zip`
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="rb_mod", minor=True, summary="Planned minor"),
                ),
            )
            bld = assert_outcome_ok(
                self,
                cli.call(dev_sdk.DEV_BUILD_REF, dev_sdk.BuildModuleInput(name="rb_mod", no_check=True)),
            )
            self.assertTrue(bld.all_ok)
            bld_zip = self.sandbox.yscb_root / ".build" / "rb_mod" / "0.1.0.0.build.zip"
            with zipfile.ZipFile(bld_zip, "r") as zf:
                self.assertFalse(any(n.startswith(".changes/") for n in zf.namelist()))

            # Trigger real mid-release packaging failure (> 20 MiB cap) -> must rollback manifest.json & keep .changes/
            oversize_p = self.sandbox.yscb_root / "source" / "rb_mod" / "oversize.bin"
            oversize_p.write_bytes(os.urandom(21 * 1024 * 1024))
            try:
                failed = assert_outcome_ok(
                    self,
                    cli.call(
                        dev_sdk.DEV_BUMP_REF,
                        dev_sdk.ReleaseModuleInput(name="rb_mod"),
                        approval_scope=_GATED_APPROVAL,
                    ),
                )
                self.assertFalse(failed.all_ok)
                self.assertEqual(failed.exit_code(), 1)
                self.assertIn("exceeds", failed.results[0].error.lower())
            finally:
                oversize_p.unlink(missing_ok=True)

            shown_after = assert_outcome_ok(
                self, cli.call(dev_sdk.DEV_MANIFEST_SHOW_REF, dev_sdk.ManifestShowInput(name="rb_mod"))
            )
            self.assertEqual(shown_after.version, "0.1.0.0")
            pending_after = assert_outcome_ok(
                self, cli.call(dev_sdk.DEV_CHANGE_LIST_REF, dev_sdk.ChangeListInput(name="rb_mod"))
            )
            self.assertEqual(len(pending_after.modules[0].changes), 1)
            self.assertFalse((self.sandbox.yscb_root / "release" / "rb_mod" / "0.2.0.0.zip").exists())

            # Normal release succeeds (0.2.0.0); then verify strict monotonicity rejects pruned/higher existing ver
            rel_ok = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_BUMP_REF,
                    dev_sdk.ReleaseModuleInput(name="rb_mod"),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertTrue(rel_ok.all_ok)
            idx_path = self.sandbox.yscb_root / "release" / "rb_mod" / "index.json"
            with self.assertRaises(PermissionError):
                idx_path.write_text("tamper", encoding="utf-8")
            idx_doc = json.loads(idx_path.read_text(encoding="utf-8"))
            idx_doc["releases"]["0.3.0.0"] = {
                "version": "0.3.0.0",
                "status": "pruned",
                "sha256": "0" * 64,
                "dependencies": {"core": ">=2.0.0.0"},
                "urgency": "optional",
                "summary": "Historical pruned",
                "yanked": False,
            }
            os.chmod(idx_path, 0o644)
            try:
                idx_path.write_text(json.dumps(idx_doc, indent=2) + "\n", encoding="utf-8")
            finally:
                os.chmod(idx_path, 0o444)
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="rb_mod", minor=True, summary="Collides with pruned 0.3.0.0"),
                ),
            )
            mono_chk = assert_outcome_ok(
                self, cli.call(dev_sdk.DEV_RELEASE_CHECK_REF, dev_sdk.ReleaseCheckInput(name="rb_mod"))
            )
            self.assertFalse(mono_chk.all_ok)
            self.assertTrue(any("Gate 3" in e for e in mono_chk.reports[0].errors))

    @e2e_test(reason="Full yscb.py clean-room dogfooding release -> init -> install -> check/test + flight logs")
    @test_timeout(180_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX | TestRequirement.SUBPROCESS)
    def test_clean_room_yscb_dogfooding_and_flight_logs(self) -> None:
        # Stage real installed core & dev sources into sandbox source/ and configure core microkernel exemptions
        for mod_name in ("core", "dev"):
            dst = self.sandbox.yscb_root / "source" / mod_name
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(
                self.sandbox.yscb_root / ".modules" / mod_name,
                dst,
                ignore=shutil.ignore_patterns(
                    "__pycache__", "*.pyc", "tasks.index.json", "config.schema.json", "_schema.json"
                ),
            )
            if not (dst / "README.md").is_file():
                (dst / "README.md").write_text(
                    f"# `{mod_name}`\n\nStaged module {mod_name} for clean-room dogfooding.\n",
                    encoding="utf-8",
                )
        core_exemptions = [
            "FORBIDDEN_DAEMON_KILLER",
            "FORBIDDEN_DYNAMIC_REFLECTION",
            "FORBIDDEN_HOST_PATHLIB",
            "FORBIDDEN_OS_ENVIRON",
            "FORBIDDEN_OS_PATH",
            "FORBIDDEN_RAW_OPEN",
            "FORBIDDEN_SUBPROCESS",
            "FORBIDDEN_THREADING_LOCK",
            "FORBIDDEN_UNMANAGED_THREAD",
        ]
        self.set_module_config(
            "dev",
            {
                "check": {
                    "rule_overrides": {
                        "core": {rule_id: ["core/**"] for rule_id in core_exemptions},
                    }
                }
            },
        )
        with self.client() as cli:
            for mod_name in ("core", "dev"):
                assert_outcome_ok(
                    self,
                    cli.call(
                        dev_sdk.DEV_CHANGE_ADD_REF,
                        dev_sdk.ChangeAddInput(name=mod_name, revision=True, summary=f"Dogfood {mod_name}"),
                    ),
                )
            rel_out = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_BUMP_REF,
                    dev_sdk.ReleaseModuleInput(all=True, sync_launcher=True),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertTrue(rel_out.all_ok)
            self.assertEqual([r.module_id for r in rel_out.results], ["core", "dev"])

        release_dir = self.sandbox.yscb_root / "release"
        launcher_sha_p = release_dir / "yscb.py.sha256"
        self.assertTrue(launcher_sha_p.is_file())
        self.assertEqual(
            launcher_sha_p.read_text(encoding="utf-8"),
            f"{hashlib.sha256((release_dir / 'yscb.py').read_bytes()).hexdigest().lower()}  yscb.py\n",
        )
        dogfood_dir = self.temp_dir / "clean_dogfood"
        dogfood_dir.mkdir(parents=True, exist_ok=True)
        launcher = dogfood_dir / "yscb.py"
        shutil.copy2(release_dir / "yscb.py", launcher)
        live_env = {"YSCB_TEST_SANDBOX": "0", "_YSCB_FORCE_FLIGHT_LOGS": "1"}

        def _run_live(cli_args: list[str]) -> tuple[int, str, str]:
            res = run_isolated_subprocess(
                build_python_cli_argv(launcher, [f"--host-dir={dogfood_dir}", *cli_args]),
                cwd=dogfood_dir,
                timeout_sec=90.0,
                network_enabled=False,
                extra_env=live_env,
            )
            return res.returncode, res.stdout, res.stderr

        rc, out, err = _run_live(["init", f"--provider={release_dir}", "--yscb-root=ys_codebase"])
        self.assertEqual(rc, 0, f"init failed: {err}\n{out}")

        rc, out, err = _run_live(["install", "dev"])
        if rc == 4 and "--approve=" in err:
            tok = err.split("--approve=", 1)[1].split()[0].strip()
            rc, out, err = _run_live(["install", "dev", f"--approve={tok}"])
        self.assertEqual(rc, 0, f"install dev failed: {err}\n{out}")

        rc, out, err = _run_live(["dev", "create", "dog_mod"])
        self.assertEqual(rc, 0, f"dev create failed: {err}\n{out}")

        rc, out, err = _run_live(["--profile", "dev", "check", "dog_mod", "--static-only"])
        self.assertEqual(rc, 0, f"dev check --profile failed: {err}\n{out}")
        combined_prof = err + out
        self.assertIn("Scope", combined_prof)
        self.assertIn("%Parent", combined_prof)
        self.assertIn("Total ms", combined_prof)
        self.assertIn("dev.check", combined_prof)

        rc, out, err = _run_live(["dev", "test", "dog_mod", "--list"])
        self.assertEqual(rc, 0, f"dev test --list failed: {err}\n{out}")

        logs_root = dogfood_dir / "ys_codebase" / ".cache" / "logs"
        daily_files = sorted((logs_root / "daily").glob("*.jsonl"))
        perf_files = sorted((logs_root / "perf").glob("*.jsonl"))
        self.assertTrue(daily_files, f"Expected daily flight log under {logs_root / 'daily'}")
        self.assertTrue(perf_files, f"Expected perf flight log under {logs_root / 'perf'}")
        daily_rows = [json.loads(ln) for ln in daily_files[0].read_text(encoding="utf-8").splitlines() if ln.strip()]
        perf_rows = [json.loads(ln) for ln in perf_files[0].read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertTrue(any(r.get("task_id") == "dev.check" for r in daily_rows), f"Missing dev.check in {daily_rows}")
        self.assertTrue(any("profiler_tree" in r or "total_ms" in r for r in perf_rows), f"Bad perf rows: {perf_rows}")

    @test_timeout(60_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_release_upstream_skip_contract_check_standalone_sync_and_missing_zip(self) -> None:
        with self.client() as cli:
            # 1. Standalone --sync-launcher with 0 pending changes (both bare and --all)
            sync1 = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_BUMP_REF,
                    dev_sdk.ReleaseModuleInput(sync_launcher=True),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertTrue(sync1.all_ok)
            self.assertEqual(sync1.exit_code(), 0)
            self.assertTrue(sync1.launcher_synced)
            self.assertEqual(sync1.results, ())
            self.assertTrue((self.sandbox.yscb_root / "release" / "yscb.py").is_file())

            sync2 = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_BUMP_REF,
                    dev_sdk.ReleaseModuleInput(all=True, sync_launcher=True),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertTrue(sync2.all_ok)
            self.assertTrue(sync2.launcher_synced)

            # 2. release-check runs E-class contract compilation (static_only=False)
            self.create_mock_source_module(
                "broken_contract_mod",
                entry_source="from __future__ import annotations\nVALUE: int = 1\n",
            )
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="broken_contract_mod", patch=True, summary="Bad contract"),
                ),
            )
            rc_bad = assert_outcome_ok(
                self,
                cli.call(dev_sdk.DEV_RELEASE_CHECK_REF, dev_sdk.ReleaseCheckInput(name="broken_contract_mod")),
            )
            self.assertFalse(rc_bad.all_ok)
            self.assertTrue(any("Gate 1" in e for e in rc_bad.reports[0].errors))

            # 3. release --all skips downstream when upstream fails, while independent module succeeds
            assert_outcome_ok(self, cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="down_dep")))
            assert_outcome_ok(self, cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="indep_ok")))
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_DEP_REF,
                    dev_sdk.ManifestDepInput(
                        name="down_dep",
                        dep_module="broken_contract_mod",
                        constraint=">=0.1.0.0",
                    ),
                ),
            )
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="down_dep", patch=True, summary="Downstream change"),
                ),
            )
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="indep_ok", patch=True, summary="Independent change"),
                ),
            )
            rel_all = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_BUMP_REF,
                    dev_sdk.ReleaseModuleInput(all=True),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertFalse(rel_all.all_ok)
            by_mod = {r.module_id: r for r in rel_all.results}
            self.assertFalse(by_mod["broken_contract_mod"].ok)
            self.assertFalse(by_mod["down_dep"].ok)
            self.assertIn("broken_contract_mod", by_mod["down_dep"].error)
            self.assertIn("Skipped", by_mod["down_dep"].error)
            self.assertTrue(by_mod["indep_ok"].ok)

            # 4. index-patch --status active fails cleanly when archive zip is missing/pruned
            zip_indep = self.sandbox.yscb_root / "release" / "indep_ok" / "0.1.1.0.zip"
            self.assertTrue(zip_indep.is_file())
            os.chmod(zip_indep, 0o644)
            zip_indep.unlink()
            assert_outcome_error(
                self,
                cli.call(
                    dev_sdk.DEV_INDEX_PATCH_REF,
                    dev_sdk.IndexPatchInput(name="indep_ok", ver="0.1.1.0", status="active"),
                    approval_scope=_GATED_APPROVAL,
                ),
                ErrorCode.BUSINESS_FAILURE,
                contains="missing",
            )

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_manifest_set_entry_rejects_dot_and_empty_segments(self) -> None:
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="entry_chk")))
            for bad_entry in ("./module_entry.py", "pkg//entry.py", "pkg/./entry.py"):
                assert_outcome_error(
                    self,
                    cli.call(
                        dev_sdk.DEV_MANIFEST_SET_REF,
                        dev_sdk.ManifestSetInput(name="entry_chk", entry=bad_entry),
                    ),
                    ErrorCode.CODEC_VALIDATION_FAILED,
                )
            ok_out = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_SET_REF,
                    dev_sdk.ManifestSetInput(name="entry_chk", entry="module_entry.py"),
                ),
            )
            self.assertEqual(ok_out.module_id, "entry_chk")
            mf_doc = json.loads(
                (self.sandbox.yscb_root / "source" / "entry_chk" / "manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(mf_doc.get("entry"), "module_entry.py")

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_cli_bump_dry_run_allowlist_and_gated(self) -> None:
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="cli_bump_mod")))
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="cli_bump_mod", patch=True, summary="CLI bump gate check"),
                ),
            )

        # `dev bump ... --dry-run` is pre-approved via dev.bump_dry_run allowlist without --approve
        dry_ok = self.run_cli(["dev", "bump", "cli_bump_mod", "--dry-run"])
        self.assertEqual(dry_ok.returncode, 0, f"dev bump --dry-run failed: {dry_ok.stderr}\n{dry_ok.stdout}")
        self.assertIn("[DRY-RUN] cli_bump_mod: 0.1.0.0 -> 0.1.1.0", dry_ok.stdout)

        # Live `dev bump` without --approve must be blocked as [GATED] (exit code 4)
        live_blocked = self.run_cli(["dev", "bump", "cli_bump_mod"])
        self.assertEqual(live_blocked.returncode, 4, f"Expected GATED exit 4, got {live_blocked.returncode}: {live_blocked.stderr}")
        self.assertIn("--approve=", live_blocked.stderr)

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_bump_all_allows_mutual_optional_dependencies(self) -> None:
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="opt_a")))
            assert_outcome_ok(self, cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="opt_b")))
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_DEP_REF,
                    dev_sdk.ManifestDepInput(name="opt_a", dep_module="opt_b", constraint=">=0.1.0.0", optional=True, hint="mutual opt"),
                ),
            )
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_MANIFEST_DEP_REF,
                    dev_sdk.ManifestDepInput(name="opt_b", dep_module="opt_a", constraint=">=0.1.0.0", optional=True, hint="mutual opt"),
                ),
            )
            for mid in ("opt_a", "opt_b"):
                assert_outcome_ok(
                    self,
                    cli.call(dev_sdk.DEV_CHANGE_ADD_REF, dev_sdk.ChangeAddInput(name=mid, patch=True, summary=f"Bump {mid}")),
                )
            rel_out = assert_outcome_ok(
                self,
                cli.call(dev_sdk.DEV_BUMP_REF, dev_sdk.ReleaseModuleInput(all=True, dry_run=True), approval_scope=_GATED_APPROVAL),
            )
            self.assertTrue(rel_out.all_ok)
            self.assertEqual(sorted(r.module_id for r in rel_out.results), ["opt_a", "opt_b"])

    @test_timeout(120_000)
    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_dev_release_check_and_release_emit_stage_progress(self) -> None:
        self.create_mock_source_module("prog_rel_mod")
        with self.client() as cli:
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="prog_rel_mod", patch=True, summary="Add progress test release"),
                ),
            )
            rc_events: list[ProgressEvent] = []
            rc_out = assert_outcome_ok(
                self,
                cli.call(dev_sdk.DEV_RELEASE_CHECK_REF, dev_sdk.ReleaseCheckInput(name="prog_rel_mod"), on_progress=rc_events.append),
            )
            self.assertTrue(rc_out.all_ok)
            rc_phases = [ev.phase for ev in rc_events]
            self.assertIn("validate", rc_phases)
            self.assertIn("finalize", rc_phases)
            self.assertLess(rc_phases.index("validate"), rc_phases.index("finalize"))
            self.assertEqual((rc_events[-1].completed, rc_events[-1].total), (1, 1))

            rel_events: list[ProgressEvent] = []
            rel_out = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_BUMP_REF,
                    dev_sdk.ReleaseModuleInput(name="prog_rel_mod"),
                    approval_scope=_GATED_APPROVAL,
                    on_progress=rel_events.append,
                ),
            )
            self.assertTrue(rel_out.all_ok)
            rel_phases = [ev.phase for ev in rel_events]
            for expected in ("validate", "build", "write_index", "finalize"):
                self.assertIn(expected, rel_phases)
            self.assertLess(rel_phases.index("validate"), rel_phases.index("build"))
            self.assertLess(rel_phases.index("build"), rel_phases.index("write_index"))
            self.assertLess(rel_phases.index("write_index"), rel_phases.index("finalize"))
            self.assertTrue(all(0 <= ev.completed <= ev.total for ev in rel_events))
            self.assertEqual((rel_events[-1].completed, rel_events[-1].total), (1, 1))

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_bump_dry_run_sync_launcher_succeeds_without_writing(self) -> None:
        release_launcher = self.sandbox.yscb_root / "release" / "yscb.py"
        release_sha = self.sandbox.yscb_root / "release" / "yscb.py.sha256"
        self.assertFalse(release_launcher.exists())

        with self.client() as cli:
            dry_sync = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_BUMP_REF,
                    dev_sdk.ReleaseModuleInput(dry_run=True, sync_launcher=True),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertTrue(dry_sync.all_ok)
            self.assertEqual(dry_sync.exit_code(), 0)
            self.assertFalse(dry_sync.launcher_synced)
            self.assertTrue(dry_sync.launcher_dry_run)
            self.assertEqual(dry_sync.launcher_uri, "module.release://yscb.py")
            self.assertIn("[DRY-RUN] Would sync launcher -> module.release://yscb.py", dry_sync.render_text())
            self.assertFalse(release_launcher.exists())
            self.assertFalse(release_sha.exists())

        # CLI allowlist also authorizes `dev bump --dry-run --sync-launcher` with rc=0 and zero writes
        cli_res = self.run_cli(["dev", "bump", "--dry-run", "--sync-launcher"])
        self.assertEqual(cli_res.returncode, 0, f"CLI dry-run sync failed: {cli_res.stderr}\n{cli_res.stdout}")
        self.assertIn("[DRY-RUN] Would sync launcher -> module.release://yscb.py", cli_res.stdout)
        self.assertFalse(release_launcher.exists())

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_change_add_and_index_patch_reject_invalid_arguments(self) -> None:
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(dev_sdk.DEV_CREATE_REF, dev_sdk.CreateModuleInput(name="neg_rel_mod")))

            # dev change add negative cases: missing/conflicting bump flags, bad urgency, blank/control-char summary, missing mod
            assert_outcome_error(
                self,
                cli.call(dev_sdk.DEV_CHANGE_ADD_REF, dev_sdk.ChangeAddInput(name="neg_rel_mod", summary="No bump")),
                ErrorCode.CODEC_VALIDATION_FAILED,
            )
            assert_outcome_error(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="neg_rel_mod", patch=True, minor=True, summary="Two bumps"),
                ),
                ErrorCode.CODEC_VALIDATION_FAILED,
            )
            assert_outcome_error(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="neg_rel_mod", patch=True, urgency="urgent", summary="Bad urgency"),
                ),
                ErrorCode.CODEC_VALIDATION_FAILED,
            )
            assert_outcome_error(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="neg_rel_mod", patch=True, summary="   "),
                ),
                ErrorCode.CODEC_VALIDATION_FAILED,
            )
            assert_outcome_error(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="neg_rel_mod", patch=True, summary="bad\x00summary"),
                ),
                ErrorCode.CODEC_VALIDATION_FAILED,
            )
            assert_outcome_error(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="missing_mod_xyz", patch=True, summary="Missing"),
                ),
                ErrorCode.BUSINESS_FAILURE,
            )

            # Release once so index.json exists for index-patch negative boundary tests
            assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_CHANGE_ADD_REF,
                    dev_sdk.ChangeAddInput(name="neg_rel_mod", patch=True, summary="Initial release"),
                ),
            )
            bumped = assert_outcome_ok(
                self,
                cli.call(
                    dev_sdk.DEV_BUMP_REF,
                    dev_sdk.ReleaseModuleInput(name="neg_rel_mod"),
                    approval_scope=_GATED_APPROVAL,
                ),
            )
            self.assertTrue(bumped.all_ok)
            rel_ver = bumped.results[0].new_version

            # dev index-patch negative cases: invalid semver, missing version, bad status/urgency/summary/dep
            assert_outcome_error(
                self,
                cli.call(
                    dev_sdk.DEV_INDEX_PATCH_REF,
                    dev_sdk.IndexPatchInput(name="neg_rel_mod", ver="not-a-semver"),
                    approval_scope=_GATED_APPROVAL,
                ),
                ErrorCode.CONFIG_INVALID,
            )
            assert_outcome_error(
                self,
                cli.call(
                    dev_sdk.DEV_INDEX_PATCH_REF,
                    dev_sdk.IndexPatchInput(name="neg_rel_mod", ver="9.9.9.9", yanked=True),
                    approval_scope=_GATED_APPROVAL,
                ),
                ErrorCode.BUSINESS_FAILURE,
            )
            for bad_patch in (
                dev_sdk.IndexPatchInput(name="neg_rel_mod", ver=rel_ver, status="deleted"),
                dev_sdk.IndexPatchInput(name="neg_rel_mod", ver=rel_ver, urgency="urgent"),
                dev_sdk.IndexPatchInput(name="neg_rel_mod", ver=rel_ver, summary="bad\x07ctrl"),
                dev_sdk.IndexPatchInput(name="neg_rel_mod", ver=rel_ver, dep=("missing_equals",)),
                dev_sdk.IndexPatchInput(name="neg_rel_mod", ver=rel_ver, dep=("core=not_a_constraint",)),
            ):
                assert_outcome_error(
                    self,
                    cli.call(dev_sdk.DEV_INDEX_PATCH_REF, bad_patch, approval_scope=_GATED_APPROVAL),
                    ErrorCode.CODEC_VALIDATION_FAILED,
                )
