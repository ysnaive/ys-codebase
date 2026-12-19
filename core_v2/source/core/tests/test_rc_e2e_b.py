"""Live RC E2E verification suite (part B)."""

from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
from typing import ClassVar

from dev.testing import LogicalTestFixture, e2e_test, test_timeout
from _harness import assert_zero_live_stage_orphans, force_reap_tmp_root_orphans
from _paths import create_isolated_venvs
from _rc_e2e_suite import verify_rc05_tty_periodic_and_worker_crashes, verify_rc06_quiesce_hot_reload_and_core_mutation, verify_rc07_child_sandbox_and_lifo_teardown, verify_rc08_cross_proc_locks_and_guards


class TestRcE2EPartB(LogicalTestFixture):
    """Core 2.0 end-to-end RC stages (part B)."""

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
    def test_rc05_tty_periodic_and_worker_crashes(self) -> None:
        verify_rc05_tty_periodic_and_worker_crashes(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(240_000)
    def test_rc06_quiesce_hot_reload_and_core_mutation(self) -> None:
        verify_rc06_quiesce_hot_reload_and_core_mutation(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(240_000)
    def test_rc07_child_sandbox_and_lifo_teardown(self) -> None:
        verify_rc07_child_sandbox_and_lifo_teardown(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(240_000)
    def test_rc08_cross_proc_locks_and_guards(self) -> None:
        verify_rc08_cross_proc_locks_and_guards(self.temp_dir, self._venv_py)
