"""Surface CLI & yscb.py launcher E2E suite (launcher lifecycle)."""

from __future__ import annotations

from dev.testing import LogicalTestFixture, e2e_test, test_timeout
from _cli_e2e_suite import _verify_yscb_e2e_lifecycle


class TestSurfaceCliE2ELauncher(LogicalTestFixture):
    """Core CLI launcher full lifecycle E2E checks."""

    @e2e_test
    @test_timeout(240_000)
    def test_yscb_e2e_lifecycle(self) -> None:
        _verify_yscb_e2e_lifecycle(self.temp_dir)

    def test_lazy_env_verify_stamp_and_auto_restore(self) -> None:
        import importlib.util
        import io
        import json
        import sys
        import time
        from pathlib import Path
        from unittest import mock

        repo_root = Path(__file__).resolve().parents[4]
        launcher_path = repo_root / "yscb.py"
        spec = importlib.util.spec_from_file_location("_test_yscb_lazy_mod", str(launcher_path))
        self.assertIsNotNone(spec)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        sys.modules["_test_yscb_lazy_mod"] = mod
        try:
            spec.loader.exec_module(mod)
            ws = self.temp_dir / "lazy_ws"
            yroot = ws / "yscb"
            (yroot / ".modules" / "core").mkdir(parents=True, exist_ok=True)
            (yroot / ".modules" / "alpha").mkdir(parents=True, exist_ok=True)
            (yroot / ".modules" / "core" / "manifest.json").write_text(
                json.dumps({"schema_version": 2, "id": "core", "version": "2.0.0.0", "description": "c", "entry": "m.py"}),
                encoding="utf-8",
            )
            (yroot / ".modules" / "alpha" / "manifest.json").write_text(
                json.dumps({"schema_version": 2, "id": "alpha", "version": "1.0.0.0", "description": "a", "entry": "m.py"}),
                encoding="utf-8",
            )
            host_cfg = {
                "yscb_root": "./yscb",
                "default_provider": "./yscb/release",
                "installed_modules": {
                    "core": {"version": "2.0.0.0", "installed_at": "2026-12-27T00:00:00Z", "provider": "./yscb/release"},
                    "alpha": {"version": "1.0.0.0", "installed_at": "2026-12-27T00:00:00Z", "provider": "./yscb/release"},
                },
            }
            (ws / "yscb.config.json").write_text(json.dumps(host_cfg), encoding="utf-8")

            # Clean first run writes stamp and does NOT invoke restore
            with mock.patch.object(mod, "_delegate_to_microkernel") as mock_del:
                rc = mod._maybe_lazy_verify_and_auto_restore(
                    ["alpha", "run"], ws, host_cfg, None, yroot, ws, launcher_path,
                    cli_offline=False, json_mode=False, boot_start_ns=0,
                )
                self.assertIsNone(rc)
                mock_del.assert_not_called()
            stamp_p = yroot / ".cache" / "core" / "env_verify_stamp.json"
            self.assertTrue(stamp_p.is_file())

            # Fast-path hit skips deep check even when manifest is mutated silently within TTL
            (yroot / ".modules" / "alpha" / "manifest.json").write_text(
                json.dumps({"schema_version": 2, "id": "alpha", "version": "0.9.0.0", "description": "a", "entry": "m.py"}),
                encoding="utf-8",
            )
            with mock.patch.object(mod, "_delegate_to_microkernel") as mock_del:
                rc = mod._maybe_lazy_verify_and_auto_restore(
                    ["alpha", "run"], ws, host_cfg, None, yroot, ws, launcher_path,
                    cli_offline=False, json_mode=False, boot_start_ns=0,
                )
                self.assertIsNone(rc)
                mock_del.assert_not_called()

            # Expire TTL -> deep verify detects version mismatch and delegates restore with stdout->stderr
            st_doc = json.loads(stamp_p.read_text(encoding="utf-8"))
            st_doc["verified_at"] = time.time() - 30000
            stamp_p.write_text(json.dumps(st_doc), encoding="utf-8")
            captured_calls: list[list[str]] = []

            def _fake_delegate(argv, *_a, **_kw):
                captured_calls.append(list(argv))
                sys.stdout.write("restore-progress\n")
                return 0

            fake_out, fake_err = io.StringIO(), io.StringIO()
            with mock.patch.object(mod, "_delegate_to_microkernel", side_effect=_fake_delegate), \
                 mock.patch.object(sys, "stdout", fake_out), \
                 mock.patch.object(sys, "stderr", fake_err):
                rc = mod._maybe_lazy_verify_and_auto_restore(
                    ["alpha", "run", "--json"], ws, host_cfg, None, yroot, ws, launcher_path,
                    cli_offline=True, json_mode=True, boot_start_ns=0,
                )
            self.assertIsNone(rc)
            self.assertEqual(captured_calls, [["restore", "--offline"]])
            self.assertEqual(fake_out.getvalue(), "")
            self.assertIn("Environment drift detected", fake_err.getvalue())
            self.assertIn("restore-progress", fake_err.getvalue())

            # Bypass command never triggers auto-restore even when stamp missing
            stamp_p.unlink()
            with mock.patch.object(mod, "_delegate_to_microkernel") as mock_del:
                rc_by = mod._maybe_lazy_verify_and_auto_restore(
                    ["doctor"], ws, host_cfg, None, yroot, ws, launcher_path,
                    cli_offline=False, json_mode=False, boot_start_ns=0,
                )
                self.assertIsNone(rc_by)
                mock_del.assert_not_called()

            # Corrupt core config Fail-Closed disables auto-restore
            (yroot / "config" / "core").mkdir(parents=True, exist_ok=True)
            (yroot / "config" / "core" / "config.project.json").write_text("{corrupt", encoding="utf-8")
            with mock.patch.object(mod, "_delegate_to_microkernel") as mock_del:
                rc_fc = mod._maybe_lazy_verify_and_auto_restore(
                    ["alpha", "run"], ws, host_cfg, None, yroot, ws, launcher_path,
                    cli_offline=False, json_mode=False, boot_start_ns=0,
                )
                self.assertIsNone(rc_fc)
                mock_del.assert_not_called()
        finally:
            sys.modules.pop("_test_yscb_lazy_mod", None)
