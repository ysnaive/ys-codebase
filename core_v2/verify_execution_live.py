"""Modular real-machine verification runner for Core 2.0 domains, SDK facade, and live E2E scenarios."""

from __future__ import annotations

import argparse
import gc
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from typing import Final, Optional, Protocol, Sequence
import warnings

warnings.simplefilter("error", ResourceWarning)

_CORE_V2_ROOT: Final[Path] = Path(__file__).resolve().parent
_CORE_SRC_ROOT: Final[Path] = _CORE_V2_ROOT / "source" / "core"
for _entry in (str(_CORE_V2_ROOT), str(_CORE_SRC_ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from tests._boot import cli_oneshot_main, daemon_process_main
from tests._harness import (
    assert_zero_live_stage_orphans,
    check,
    force_reap_tmp_root_orphans,
    log,
)
from tests.test_foundation_fs import run_foundation_fs_suite
from tests.test_gate0 import verify_gate0_ast_architecture
from tests.test_metadata_packaging import run_metadata_packaging_suite
from tests.test_rc_e2e import RC_SUITE_MAP, run_all_rc_e2e
from tests.test_runtime_daemon import run_runtime_daemon_suite
from tests.test_surface_cli_e2e import run_surface_cli_e2e_suite
from tests.test_surface_sdk import run_surface_sdk_suite
from tests.test_unplug import run_unplug_suite
from tests.test_vfs_storage_space import run_vfs_storage_space_suite

_ALL_ORDER: Final[tuple[str, ...]] = (
    "gate0",
    "foundation_fs",
    "vfs_storage_space",
    "metadata_packaging",
    "surface_sdk",
    "surface_cli_e2e",
    "unplug",
    "runtime_daemon",
    "rc_e2e",
)
_VENV_REQUIRED: Final[frozenset[str]] = frozenset({"runtime_daemon", "rc_e2e", *RC_SUITE_MAP.keys()})
_VALID_SUITES: Final[frozenset[str]] = frozenset({"all", *_ALL_ORDER, *RC_SUITE_MAP.keys()})


class _UnraisableArgsProto(Protocol):
    exc_type: type[BaseException]
    exc_value: Optional[BaseException]
    exc_traceback: object
    err_msg: Optional[str]
    object: object


class _UnraisableResourceWarningTrap:
    """Capture unraisable ResourceWarning exceptions raised inside __del__ finalizers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: list[str] = []
        self._prev_hook = sys.unraisablehook

    def __enter__(self) -> _UnraisableResourceWarningTrap:
        self._prev_hook = sys.unraisablehook
        sys.unraisablehook = self._on_unraisable
        return self

    def __exit__(self, _exc_type: object, _exc: object, _tb: object) -> None:
        sys.unraisablehook = self._prev_hook

    def _on_unraisable(self, args: _UnraisableArgsProto) -> None:
        exc_val = args.exc_value
        is_rw = isinstance(exc_val, ResourceWarning) or (
            isinstance(args.exc_type, type) and issubclass(args.exc_type, ResourceWarning)
        )
        if is_rw:
            try:
                formatted = f"{args.err_msg}: {exc_val!r} (object={args.object!r})"
            except Exception:
                formatted = f"{args.err_msg}: {type(exc_val).__name__}"
            with self._lock:
                self._records.append(formatted)
        self._prev_hook(args)

    def flush_and_assert_clean(self, stage_label: str) -> None:
        gc.collect()
        gc.collect()
        with self._lock:
            leaked = list(self._records)
            self._records.clear()
        check(
            not leaked,
            f"Unraisable ResourceWarning detected during '{stage_label}': {leaked}",
        )


def _parse_suite_selection(raw_suites: Sequence[str]) -> tuple[str, ...]:
    tokens: list[str] = []
    for item in raw_suites:
        for part in item.split(","):
            tok = part.strip().lower()
            if tok:
                tokens.append(tok)
    if not tokens or "all" in tokens:
        return _ALL_ORDER
    ordered: list[str] = []
    for tok in tokens:
        if tok not in _VALID_SUITES:
            raise ValueError(f"Unknown verification suite {tok!r}; expected one of {sorted(_VALID_SUITES)}")
        if tok not in ordered:
            ordered.append(tok)
    return tuple(ordered)


def _create_isolated_venvs(tmp_root: Path) -> Path:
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
    check(venv_py.is_file() and ded_venv_py.is_file())
    return venv_py


def _run_selected_suites(selected: Sequence[str]) -> None:
    started = time.monotonic()
    with _UnraisableResourceWarningTrap() as rw_trap:
        if "gate0" in selected:
            t0 = time.monotonic()
            log("[Gate 0] Verifying explicit allowlist DAG, Living-Spec 1:1 parity, zero Any/print/getattr & multi-file self-audit...")
            verify_gate0_ast_architecture(include_runner=True)
            rw_trap.flush_and_assert_clean("gate0")
            log(f"  -> PASS: Gate 0 verified ({time.monotonic() - t0:.2f}s).")
        live_suites = tuple(s for s in selected if s != "gate0")
        if not live_suites:
            log(f"\nSELECTED VERIFICATIONS PASSED ({', '.join(selected)}, {time.monotonic() - started:.2f}s, 0 ResourceWarning)!")
            return
        needs_venv = any(s in _VENV_REQUIRED for s in live_suites)
        with tempfile.TemporaryDirectory(prefix="yscb_v2_live_") as tmp_dir_str:
            tmp_root = Path(tmp_dir_str)
            venv_py = _create_isolated_venvs(tmp_root) if needs_venv else Path(sys.executable)
            try:
                for suite_name in live_suites:
                    t_s = time.monotonic()
                    if suite_name == "foundation_fs":
                        run_foundation_fs_suite(tmp_root)
                    elif suite_name == "vfs_storage_space":
                        run_vfs_storage_space_suite(tmp_root)
                    elif suite_name == "metadata_packaging":
                        run_metadata_packaging_suite(tmp_root)
                    elif suite_name == "surface_sdk":
                        run_surface_sdk_suite(tmp_root)
                    elif suite_name == "surface_cli_e2e":
                        run_surface_cli_e2e_suite(tmp_root)
                    elif suite_name == "unplug":
                        run_unplug_suite(tmp_root)
                    elif suite_name == "runtime_daemon":
                        run_runtime_daemon_suite(tmp_root, venv_py)
                    elif suite_name == "rc_e2e":
                        run_all_rc_e2e(tmp_root, venv_py)
                    else:
                        RC_SUITE_MAP[suite_name](tmp_root, venv_py)
                    rw_trap.flush_and_assert_clean(suite_name)
                    assert_zero_live_stage_orphans(tmp_root)
                    log(f"  -> PASS: suite '{suite_name}' completed ({time.monotonic() - t_s:.2f}s).")
            finally:
                force_reap_tmp_root_orphans(tmp_root)
        rw_trap.flush_and_assert_clean("final")
    log(f"\nALL SELECTED LIVE VERIFICATIONS PASSED ({', '.join(selected)}, {time.monotonic() - started:.2f}s, 0 ResourceWarning)!")


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Core 2.0 modular live verification runner")
    parser.add_argument(
        "--suite",
        action="append",
        default=[],
        help="Suite(s) to execute: all, gate0, foundation_fs, vfs_storage_space, metadata_packaging, surface_sdk, surface_cli_e2e, unplug, runtime_daemon, rc_e2e, rc01..rc08",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    if args and args[0] == "--daemon-entry":
        return daemon_process_main(args[1], args[2], args[3])
    if args and args[0] == "--cli-oneshot":
        return cli_oneshot_main(args[1], args[2], args[3], args[4], args[5], args[6])
    parsed = _build_arg_parser().parse_args(args)
    selected = _parse_suite_selection(parsed.suite)
    _run_selected_suites(selected)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
