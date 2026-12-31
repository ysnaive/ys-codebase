"""Shared orphan-aware and lazy isolated-venv E2E test fixture bases."""

from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
from typing import ClassVar, Optional

from dev.testing import LogicalTestFixture
from _e2e_harness import assert_zero_live_stage_orphans, force_reap_tmp_root_orphans
from _paths import create_isolated_venvs


class _OrphanAwareE2EFixture(LogicalTestFixture):
    """Base E2E fixture asserting zero live stage orphans FIRST, then reaping in finally."""

    def setUp(self) -> None:
        super().setUp()
        self._extra_orphan_roots: list[Path] = []

    def make_short_temp_dir(self, prefix: str = "yscb_") -> Path:
        """Create a short-path temp dir (for Unix socket path limits) tracked for orphan checks."""
        short_dir = Path(tempfile.mkdtemp(prefix=prefix))
        self._extra_orphan_roots.append(short_dir)
        return short_dir

    def tearDown(self) -> None:
        roots = [self.temp_dir, *self._extra_orphan_roots]
        try:
            for root in roots:
                assert_zero_live_stage_orphans(root)
        finally:
            try:
                for root in roots:
                    force_reap_tmp_root_orphans(root)
            finally:
                for extra_dir in self._extra_orphan_roots:
                    shutil.rmtree(extra_dir, ignore_errors=True)
                self._extra_orphan_roots.clear()
                super().tearDown()


class _IsolatedVenvE2EFixture(_OrphanAwareE2EFixture):
    """Orphan-aware E2E fixture with lazy per-class isolated offline venv creation."""

    _venv_prefix: ClassVar[str] = "yscb_e2e_venv_"
    _venv_root: ClassVar[Optional[Path]] = None
    _venv_py_cached: ClassVar[Optional[Path]] = None

    @classmethod
    def _ensure_venv_py(cls) -> Path:
        if "_venv_py_cached" not in cls.__dict__ or cls._venv_py_cached is None:
            cls._venv_root = Path(tempfile.mkdtemp(prefix=cls._venv_prefix))
            cls._venv_py_cached = create_isolated_venvs(cls._venv_root)
        return cls._venv_py_cached

    @property
    def _venv_py(self) -> Path:
        return type(self)._ensure_venv_py()

    @classmethod
    def tearDownClass(cls) -> None:
        venv_root = cls.__dict__.get("_venv_root")
        try:
            if isinstance(venv_root, Path):
                force_reap_tmp_root_orphans(venv_root)
        finally:
            if isinstance(venv_root, Path):
                shutil.rmtree(venv_root, ignore_errors=True)
            cls._venv_root = None
            cls._venv_py_cached = None
            super().tearDownClass()
