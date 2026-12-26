"""Shared isolated-venv E2E test fixture base for RC and runtime/daemon suites."""

from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
from typing import ClassVar

from dev.testing import LogicalTestFixture
from _harness import assert_zero_live_stage_orphans, force_reap_tmp_root_orphans
from _paths import create_isolated_venvs


class _IsolatedVenvE2EFixture(LogicalTestFixture):
    """Base fixture managing per-class isolated venv and per-test orphan process reaping."""

    _venv_prefix: ClassVar[str] = "yscb_e2e_venv_"
    _reap_before_assert_orphans: ClassVar[bool] = False
    _venv_root: ClassVar[Path]
    _venv_py: ClassVar[Path]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._venv_root = Path(tempfile.mkdtemp(prefix=cls._venv_prefix))
        cls._venv_py = create_isolated_venvs(cls._venv_root)

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            force_reap_tmp_root_orphans(cls._venv_root)
        finally:
            shutil.rmtree(cls._venv_root, ignore_errors=True)
            super().tearDownClass()

    def tearDown(self) -> None:
        if self._reap_before_assert_orphans:
            try:
                force_reap_tmp_root_orphans(self.temp_dir)
                assert_zero_live_stage_orphans(self.temp_dir)
            finally:
                super().tearDown()
        else:
            try:
                assert_zero_live_stage_orphans(self.temp_dir)
            finally:
                force_reap_tmp_root_orphans(self.temp_dir)
                super().tearDown()
