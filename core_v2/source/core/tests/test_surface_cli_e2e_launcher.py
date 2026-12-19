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
