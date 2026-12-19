"""Surface CLI & yscb.py launcher E2E suite (parser & caller-mode security)."""

from __future__ import annotations

from dev.testing import LogicalTestFixture, e2e_test, test_timeout
from _cli_e2e_suite import (
    _verify_caller_mode_and_security_matrix,
    _verify_zero_import_help_and_parser,
)


class TestSurfaceCliE2ECoreA(LogicalTestFixture):
    """Core CLI parser and caller-mode security matrix E2E checks."""

    @e2e_test
    @test_timeout(240_000)
    def test_zero_import_help_and_parser(self) -> None:
        _verify_zero_import_help_and_parser(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_caller_mode_and_security_matrix(self) -> None:
        _verify_caller_mode_and_security_matrix(self.temp_dir)
