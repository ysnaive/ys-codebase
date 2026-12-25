"""Runtime and daemon E2E suite (part B)."""

from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
from typing import ClassVar

from dev.testing import LogicalTestFixture, e2e_test, test_timeout
from _harness import assert_zero_live_stage_orphans, force_reap_tmp_root_orphans
from _paths import create_isolated_venvs
from _runtime_daemon_suite import _verify_run_process_contracts, _verify_skip_module_init_gate_and_cold_migration, _verify_cross_ws_gated_and_surface_racy_clean, _verify_reentry_private_import_quiesce_and_waiters, _verify_scoped_builtins_lifecycle_reentry_and_coalesce_lineage, _verify_proxy_credential_scrubbing_and_worker_thread_import_guard, _verify_env_allowlist_frozen_import_guard_and_quiesce_cfg_resume, _verify_quiesce_dynamic_routes_coalesce_cascade_and_late_modules_watch, _verify_boot_file_cleanup_and_tier0_slot_aba, _verify_module_public_sdk_dag_and_reload, _verify_venv_group_case_insensitive_contract, _verify_periodic_persistence_long_ttl_and_bg_errors, _verify_background_only_event_subscriptions, _verify_watcher_yield_spawn_probe_and_worker_memory_monitor, _verify_daemon_live_execution_inspection


class TestRuntimeDaemonPartB(LogicalTestFixture):
    """Core 2.0 runtime & daemon integration tests (part B)."""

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
    def test_run_process_contracts(self) -> None:
        _verify_run_process_contracts(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_skip_module_init_gate_and_cold_migration(self) -> None:
        _verify_skip_module_init_gate_and_cold_migration(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_cross_ws_gated_and_surface_racy_clean(self) -> None:
        _verify_cross_ws_gated_and_surface_racy_clean(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_reentry_private_import_quiesce_and_waiters(self) -> None:
        _verify_reentry_private_import_quiesce_and_waiters(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_scoped_builtins_lifecycle_reentry_and_coalesce_lineage(self) -> None:
        _verify_scoped_builtins_lifecycle_reentry_and_coalesce_lineage(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_proxy_credential_scrubbing_and_worker_thread_import_guard(self) -> None:
        _verify_proxy_credential_scrubbing_and_worker_thread_import_guard(self.temp_dir)

    @e2e_test
    @test_timeout(180_000)
    def test_env_allowlist_frozen_import_guard_and_quiesce_cfg_resume(self) -> None:
        _verify_env_allowlist_frozen_import_guard_and_quiesce_cfg_resume(self.temp_dir)

    @e2e_test
    @test_timeout(180_000)
    def test_quiesce_dynamic_routes_coalesce_cascade_and_late_modules_watch(self) -> None:
        _verify_quiesce_dynamic_routes_coalesce_cascade_and_late_modules_watch(self.temp_dir)

    @e2e_test
    @test_timeout(180_000)
    def test_boot_file_cleanup_and_tier0_slot_aba(self) -> None:
        _verify_boot_file_cleanup_and_tier0_slot_aba(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_module_public_sdk_dag_and_reload(self) -> None:
        _verify_module_public_sdk_dag_and_reload(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_venv_group_case_insensitive_contract(self) -> None:
        _verify_venv_group_case_insensitive_contract(self.temp_dir)

    @e2e_test
    @test_timeout(180_000)
    def test_periodic_persistence_long_ttl_and_bg_errors(self) -> None:
        _verify_periodic_persistence_long_ttl_and_bg_errors(self.temp_dir)

    @e2e_test
    @test_timeout(180_000)
    def test_background_only_event_subscriptions(self) -> None:
        _verify_background_only_event_subscriptions(self.temp_dir)

    @e2e_test
    @test_timeout(180_000)
    def test_watcher_yield_spawn_probe_and_worker_memory_monitor(self) -> None:
        _verify_watcher_yield_spawn_probe_and_worker_memory_monitor(self.temp_dir, self._venv_py)

    @e2e_test
    @test_timeout(180_000)
    def test_daemon_live_execution_inspection(self) -> None:
        _verify_daemon_live_execution_inspection(self.temp_dir)
