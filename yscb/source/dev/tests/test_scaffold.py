"""Dev 2.0 scaffold (`dev create`) self-hosted tests."""

from __future__ import annotations

from core.surface.sdk import ErrorCode

from dev.testing import (
    TestRequirement,
    WorkspaceTestFixture,
    assert_outcome_error,
    assert_outcome_ok,
    parametrize,
    requires,
)
from yscb.dev.sdk import (
    DEV_CHECK_REF,
    DEV_CREATE_REF,
    CheckModuleInput,
    CreateModuleInput,
)


class TestDevScaffold(WorkspaceTestFixture):
    """Verify `dev create` scaffold layout, negative validation, and Core VFS ACL enforcement."""

    def test_create_scaffold_layout_and_passes_dev_check(self) -> None:
        with self.client() as cli:
            created = assert_outcome_ok(
                self,
                cli.call(DEV_CREATE_REF, CreateModuleInput(name="alpha_mod", desc="Alpha demo")),
            )
            self.assertEqual(created.module_id, "alpha_mod")
            self.assertEqual(created.version, "0.1.0.0")
            self.assertEqual(created.source_uri, "module.source://alpha_mod")

            alpha_dir = self.sandbox.yscb_root / "source" / "alpha_mod"
            for rel in (
                "manifest.json",
                "README.md",
                "module_entry.py",
                "configurable/config.project.json.tmpl",
                ".yscbignore",
                "tests/__init__.py",
            ):
                self.assertTrue((alpha_dir / rel).is_file(), f"Missing scaffold file: {rel}")

            checked = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="alpha_mod")))
            self.assertTrue(checked.all_ok, f"Fresh scaffold must pass dev check: {checked.render_text()}")
            self.assertEqual(checked.reports[0].fail_count, 0)
            self.assertEqual(checked.reports[0].warn_count, 0)

    @parametrize(
        "bad_name,expected_code",
        [
            ("core", ErrorCode.BUSINESS_FAILURE),
            ("locks", ErrorCode.BUSINESS_FAILURE),
            ("Bad Name!", ErrorCode.CODEC_VALIDATION_FAILED),
            ("../escape", ErrorCode.CODEC_VALIDATION_FAILED),
        ],
        ids=["reserved_core", "reserved_locks", "invalid_chars", "path_traversal"],
    )
    def test_create_rejects_reserved_and_invalid_names(
        self,
        bad_name: str,
        expected_code: ErrorCode,
    ) -> None:
        with self.client() as cli:
            outcome = cli.call(DEV_CREATE_REF, CreateModuleInput(name=bad_name))
            assert_outcome_error(self, outcome, expected_code)

    def test_create_rejects_existing_module_directory(self) -> None:
        with self.client() as cli:
            assert_outcome_ok(self, cli.call(DEV_CREATE_REF, CreateModuleInput(name="dup_mod")))
            dup_outcome = cli.call(DEV_CREATE_REF, CreateModuleInput(name="dup_mod"))
            assert_outcome_error(self, dup_outcome, ErrorCode.BUSINESS_FAILURE)

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_create_respects_core_vfs_access_revocation(self) -> None:
        self.set_module_config(
            "core",
            {
                "project_root": "./",
                "vfs_access": {
                    "extra_writable_schemes": {"custom_tool": ["module.source", "module.build"]},
                    "readonly_tunnel_modules": ["custom_tool"],
                },
            },
        )
        with self.client() as cli:
            blocked = cli.call(DEV_CREATE_REF, CreateModuleInput(name="blocked_mod"))
            assert_outcome_error(self, blocked, ErrorCode.ACCESS_DENIED)
            self.assertFalse((self.sandbox.yscb_root / "source" / "blocked_mod").exists())
