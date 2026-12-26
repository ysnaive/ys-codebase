"""Live RC E2E verification suite (part A)."""

from __future__ import annotations

from dev.testing import e2e_test, test_timeout
from _e2e_fixture import _IsolatedVenvE2EFixture
from _rc_e2e_suite import verify_rc01_cold_storm_and_sandbox, run_rc02_and_rc03_paired, verify_rc04_multiplex_cancel_and_ttl


class TestRcE2EPartA(_IsolatedVenvE2EFixture):
    """Core 2.0 end-to-end RC stages (part A)."""

    _venv_prefix = "yscb_rc_venv_"
    _reap_before_assert_orphans = False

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
