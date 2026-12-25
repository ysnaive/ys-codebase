"""Surface CLI bootstrap, Tier 1 fd1 isolation, profiler, spaces, and migrate E2E suite."""

from __future__ import annotations

from pathlib import Path
import tempfile

from dev.testing import LogicalTestFixture, e2e_test, test_timeout
from _cli_e2e_suite import run_cli_bootstrap_and_obs_group


class TestSurfaceCliE2EBootstrap(LogicalTestFixture):
    """Bootstrap composition, Tier 1 presentation, profiler, spaces, and migrate E2E checks."""

    @e2e_test
    @test_timeout(280_000)
    def test_cli_bootstrap_and_obs_group(self) -> None:
        with tempfile.TemporaryDirectory(prefix="yb_") as _td:
            run_cli_bootstrap_and_obs_group(Path(_td))
