"""Live RC E2E verification suite (part B)."""

from __future__ import annotations

from dev.testing import e2e_test, test_timeout
from _e2e_fixture import _IsolatedVenvE2EFixture
from _rc_e2e_suite import verify_rc05_tty_periodic_and_worker_crashes, verify_rc06_quiesce_hot_reload_and_core_mutation, verify_rc07_child_sandbox_and_lifo_teardown, verify_rc08_cross_proc_locks_and_guards


class TestRcE2EPartB(_IsolatedVenvE2EFixture):
    """Core 2.0 end-to-end RC stages (part B)."""

    _venv_prefix = "yscb_rc_venv_"
    _reap_before_assert_orphans = False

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
