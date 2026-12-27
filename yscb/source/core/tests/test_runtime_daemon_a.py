"""Runtime and daemon E2E suite (part A)."""

from __future__ import annotations

from dev.testing import e2e_test, test_timeout
from _e2e_fixture import _IsolatedVenvE2EFixture
from _runtime_daemon_suite import _verify_coalesce_and_reentrancy, _verify_coord_edge_cases, _verify_step5_quiesce_draining_no_deadlock, _verify_step5_cycle_and_cross_proc_reentrancy, _verify_global_quiesce_and_controls, _verify_core_diff_handoff_and_diagnostics, _verify_ttl_periodic_and_worker_pool_stop, _verify_daemon_shell_and_controls, _verify_watcher_poll_interval_and_env_lease_di, _verify_observability_logs_and_single_owner, _verify_tier1_profiler_merge_mem_and_fail_open, _verify_daemon_flight_logs_ring_summary_and_core_sig_cache, _verify_loader_autodiscovery


class TestRuntimeDaemonPartA(_IsolatedVenvE2EFixture):
    """Core 2.0 runtime & daemon integration tests (part A)."""

    _venv_prefix = "yscb_rd_venv_"
    _reap_before_assert_orphans = True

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

    def test_inspect_spawn_probe_readonly_and_offline_boot_catchup(self) -> None:
        import json
        from core.execution.daemon import REAP_THRESHOLD, WorkspaceDaemon, DaemonWatcherConfig, inspect_spawn_probe, record_spawn
        from core.execution.daemon.spawn_probe import is_reaping_env
        from core.foundation import HostPath

        cache_dir = self.temp_dir / "probe_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_hp = HostPath(cache_dir)
        self.assertEqual(inspect_spawn_probe(cache_hp), (False, 0))
        record_spawn(cache_hp, 999999)
        # inspect_spawn_probe must be pure read-only (must not consume/increment dead PID)
        self.assertEqual(inspect_spawn_probe(cache_hp), (False, 0))
        for _ in range(REAP_THRESHOLD):
            record_spawn(cache_hp, 999999)
            _ = is_reaping_env(cache_hp, daemon_active=False)
        paused, cnt = inspect_spawn_probe(cache_hp)
        self.assertTrue(paused)
        self.assertGreaterEqual(cnt, REAP_THRESHOLD)

        # Offline sync fingerprint boot catchup: first boot True -> steady False -> offline edit True
        ws_root = self.temp_dir / "fp_ws"
        cfg_dir = ws_root / "config" / "demo"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg_file = cfg_dir / "config.project.json"
        cfg_file.write_text(json.dumps({"k": 1}), encoding="utf-8")
        fp_cache = ws_root / ".cache"
        fp_cache.mkdir(parents=True, exist_ok=True)
        wcfg = DaemonWatcherConfig(
            config_watch_roots=(HostPath(ws_root / "config"),),
            enable_offline_boot_catchup=True,
        )
        dummy = object.__new__(WorkspaceDaemon)
        dummy._workspace_root = HostPath(ws_root)
        dummy._cache_dir = HostPath(fp_cache)
        dummy._watch_cfg = wcfg
        self.assertTrue(dummy._check_and_update_offline_sync_fp())
        self.assertFalse(dummy._check_and_update_offline_sync_fp())
        cfg_file.write_text(json.dumps({"k": 2}), encoding="utf-8")
        self.assertTrue(dummy._check_and_update_offline_sync_fp())
        self.assertFalse(dummy._check_and_update_offline_sync_fp())
