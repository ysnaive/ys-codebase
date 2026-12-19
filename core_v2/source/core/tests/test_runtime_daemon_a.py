"""Runtime and daemon E2E suite (part A)."""

from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
from typing import ClassVar

from dev.testing import LogicalTestFixture, e2e_test, test_timeout
from _harness import assert_zero_live_stage_orphans, force_reap_tmp_root_orphans
from _paths import create_isolated_venvs
from _runtime_daemon_suite import _verify_coalesce_and_reentrancy, _verify_coord_edge_cases, _verify_step5_quiesce_draining_no_deadlock, _verify_step5_cycle_and_cross_proc_reentrancy, _verify_global_quiesce_and_controls, _verify_core_diff_handoff_and_diagnostics, _verify_ttl_periodic_and_worker_pool_stop, _verify_daemon_shell_and_controls, _verify_watcher_poll_interval_and_env_lease_di, _verify_observability_logs_and_single_owner, _verify_tier1_profiler_merge_mem_and_fail_open, _verify_daemon_flight_logs_ring_summary_and_core_sig_cache, _verify_loader_autodiscovery


class TestRuntimeDaemonPartA(LogicalTestFixture):
    """Core 2.0 runtime & daemon integration tests (part A)."""

    _venv_root: ClassVar[Path]
    _venv_py: ClassVar[Path]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._venv_root = Path(tempfile.mkdtemp(prefix="yscb_rd_venv_"))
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
            force_reap_tmp_root_orphans(self.temp_dir)
            assert_zero_live_stage_orphans(self.temp_dir)
        finally:
            super().tearDown()

    @e2e_test
    @test_timeout(180_000)
    def test_coalesce_and_reentrancy(self) -> None:
        _verify_coalesce_and_reentrancy(self.temp_dir)

    @e2e_test
    @test_timeout(180_000)
    def test_coord_edge_cases(self) -> None:
        _verify_coord_edge_cases(self.temp_dir)

    @e2e_test
    @test_timeout(180_000)
    def test_step5_quiesce_draining_no_deadlock(self) -> None:
        _verify_step5_quiesce_draining_no_deadlock(self.temp_dir)

    @e2e_test
    @test_timeout(180_000)
    def test_step5_cycle_and_cross_proc_reentrancy(self) -> None:
        _verify_step5_cycle_and_cross_proc_reentrancy(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_global_quiesce_and_controls(self) -> None:
        _verify_global_quiesce_and_controls(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_core_diff_handoff_and_diagnostics(self) -> None:
        _verify_core_diff_handoff_and_diagnostics(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_ttl_periodic_and_worker_pool_stop(self) -> None:
        _verify_ttl_periodic_and_worker_pool_stop(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_daemon_shell_and_controls(self) -> None:
        _verify_daemon_shell_and_controls(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_watcher_poll_interval_and_env_lease_di(self) -> None:
        _verify_watcher_poll_interval_and_env_lease_di(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_observability_logs_and_single_owner(self) -> None:
        _verify_observability_logs_and_single_owner(self.temp_dir)

    @e2e_test
    @test_timeout(180_000)
    def test_tier1_profiler_merge_mem_and_fail_open(self) -> None:
        _verify_tier1_profiler_merge_mem_and_fail_open(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_daemon_flight_logs_ring_summary_and_core_sig_cache(self) -> None:
        _verify_daemon_flight_logs_ring_summary_and_core_sig_cache(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_loader_autodiscovery(self) -> None:
        _verify_loader_autodiscovery(self.temp_dir)
