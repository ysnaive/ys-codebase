"""Shared path constants and isolated venv factory for Core 2.0 tests."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from typing import Final

def resolve_host_root(core_src_root: Path) -> Path:
    """Resolve the nearest ancestor directory hosting `yscb.py` (supports 2- and 3-level layouts)."""
    for ancestor in core_src_root.parents:
        if (ancestor / "yscb.py").is_file():
            return ancestor
    if len(core_src_root.parents) > 2:
        return core_src_root.parents[2]
    return core_src_root.parents[-1]


TESTS_ROOT: Final[Path] = Path(__file__).resolve().parent
CORE_SRC_ROOT: Final[Path] = TESTS_ROOT.parent
CORE_V2_ROOT: Final[Path] = resolve_host_root(CORE_SRC_ROOT)
LAUNCHER_2_0_PATH: Final[Path] = CORE_V2_ROOT / "yscb.py"


def create_isolated_venvs(tmp_root: Path) -> Path:
    """Create shared and dedicated offline venvs under tmp_root; return shared python path."""
    venv_dir = tmp_root / "shared_venv"
    ded_venv_dir = tmp_root / "dedicated_gdrive_venv"
    win_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    for target_dir in (venv_dir, ded_venv_dir):
        subprocess.run(
            [sys.executable, "-m", "venv", "--without-pip", str(target_dir)],
            check=True,
            timeout=30,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=win_flags,
        )
    rel_bin = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    venv_py = venv_dir / rel_bin
    ded_venv_py = ded_venv_dir / rel_bin
    if not (venv_py.is_file() and ded_venv_py.is_file()):
        raise RuntimeError("Isolated test venv creation failed")
    return venv_py
