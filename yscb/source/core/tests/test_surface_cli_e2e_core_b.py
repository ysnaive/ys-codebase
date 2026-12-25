"""Surface CLI & yscb.py launcher E2E suite (bootstrapper security & regressions - part B)."""

from __future__ import annotations

from dev.testing import LogicalTestFixture, e2e_test, test_timeout
from _cli_e2e_suite import (
    _verify_gated_allow_rules_and_canonical_cli,
    _verify_hot_sdk_sync_and_boundary_hardening,
    _verify_surface_convergence_regressions,
    _verify_uri_scheme_provenance_and_bootstrap_edges,
    _verify_yscb_bootstrapper_security_and_mirror_fallback,
)


class TestSurfaceCliE2ECoreB(LogicalTestFixture):
    """Bootstrapper security, mirror fallback, hot SDK sync, and convergence E2E checks."""

    @e2e_test
    @test_timeout(240_000)
    def test_yscb_bootstrapper_security_and_mirror_fallback(self) -> None:
        _verify_yscb_bootstrapper_security_and_mirror_fallback(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_hot_sdk_sync_and_boundary_hardening(self) -> None:
        _verify_hot_sdk_sync_and_boundary_hardening(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_uri_scheme_provenance_and_bootstrap_edges(self) -> None:
        _verify_uri_scheme_provenance_and_bootstrap_edges(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_surface_convergence_regressions(self) -> None:
        _verify_surface_convergence_regressions(self.temp_dir)

    @e2e_test
    @test_timeout(120_000)
    def test_gated_allow_rules_and_canonical_cli(self) -> None:
        _verify_gated_allow_rules_and_canonical_cli(self.temp_dir)
