"""Live RC E2E verification suite (part A)."""

from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
from typing import ClassVar

from dev.testing import LogicalTestFixture, e2e_test, test_timeout
from _harness import assert_zero_live_stage_orphans, force_reap_tmp_root_orphans
from _paths import create_isolated_venvs
from _rc_e2e_suite import verify_rc01_cold_storm_and_sandbox, run_rc02_and_rc03_paired, verify_rc04_multiplex_cancel_and_ttl


class TestRcE2EPartA(LogicalTestFixture):
    """Core 2.0 end-to-end RC stages (part A)."""

    _venv_root: ClassVar[Path]
    _venv_py: ClassVar[Path]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._venv_root = Path(tempfile.mkdtemp(prefix="yscb_rc_venv_"))
        cls._venv_py = create_isolated_venvs(cls._venv_root)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            force_reap_tmp_root_orphans(cls._venv_root)
        finally:
            shutil.rmtree(cls._venv_root, ignore_errors=True)
            super().tearDownClass()

    def tearDown(self) -> None:
        try:
            assert_zero_live_stage_orphans(self.temp_dir)
        finally:
            force_reap_tmp_root_orphans(self.temp_dir)
            super().tearDown()

    @e2e_test
    @test_timeout(240_000)
    def test_rc01_cold_storm_and_sandbox(self) -> None:
        verify_rc01_cold_storm_and_sandbox(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(240_000)
    def test_rc02_and_rc03_paired(self) -> None:
        run_rc02_and_rc03_paired(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(240_000)
    def test_rc04_multiplex_cancel_and_ttl(self) -> None:
        verify_rc04_multiplex_cancel_and_ttl(self.temp_dir, self._venv_py)
