"""Surface CLI observability profiler, spaces, greenfield migrate, and dx E2E suite."""

from __future__ import annotations

from pathlib import Path
import tempfile

from dev.testing import LogicalTestFixture, e2e_test, test_timeout
from _cli_e2e_suite import run_cli_obs_and_greenfield_group


class TestSurfaceCliE2EObs(LogicalTestFixture):
    """Observability profiler, ctx.spaces, greenfield migrate/secret, and dx E2E checks."""

    @e2e_test
    @test_timeout(240_000)
    def test_cli_obs_and_greenfield_group(self) -> None:
        with tempfile.TemporaryDirectory(prefix="yo_") as _td:
            run_cli_obs_and_greenfield_group(Path(_td))
