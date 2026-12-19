"""Surface CLI synthesized schemas, migration rollback, quiesce, and bg-error E2E suite."""

from __future__ import annotations

from dev.testing import LogicalTestFixture, e2e_test, test_timeout
from _cli_e2e_suite import _verify_synthesized_schemas_migrate_env_rollback_and_cli_edges, _verify_corrupt_host_config_restore_no_removing_event, _verify_expired_quiesce_followup_control_reload, _verify_sdk_cross_module_tasks_index_compilation, _verify_daemon_status_recent_bg_errors_visibility_and_masking


class TestSurfaceCliE2ELifecycle(LogicalTestFixture):
    """Synthesized schemas, quiesce reload, SDK index compilation, and daemon bg errors."""

    @e2e_test
    @test_timeout(240_000)
    def test_synthesized_schemas_migrate_env_rollback_and_cli_edges(self) -> None:
        _verify_synthesized_schemas_migrate_env_rollback_and_cli_edges(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_corrupt_host_config_restore_no_removing_event(self) -> None:
        _verify_corrupt_host_config_restore_no_removing_event(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_expired_quiesce_followup_control_reload(self) -> None:
        _verify_expired_quiesce_followup_control_reload(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_sdk_cross_module_tasks_index_compilation(self) -> None:
        _verify_sdk_cross_module_tasks_index_compilation(self.temp_dir)

    @e2e_test
    @test_timeout(240_000)
    def test_daemon_status_recent_bg_errors_visibility_and_masking(self) -> None:
        _verify_daemon_status_recent_bg_errors_visibility_and_masking(self.temp_dir)
