"""Lightweight unit-test helpers with zero core.execution or _boot imports."""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Callable, Iterator, Mapping, Optional, Sequence

from core.foundation import ErrorCode, HostPath, JsonValue, YscbError


def subprocess_creationflags() -> int:
    """Return platform-appropriate subprocess creationflags (no console window on Windows)."""
    return subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def run_subprocess_utf8(
    cmd: Sequence[str],
    *,
    cwd: Optional[str | Path] = None,
    env: Optional[Mapping[str, str]] = None,
    timeout: float = 30.0,
    check_rc: bool = False,
    input_text: Optional[str] = None,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess with UTF-8 replacement decoding and Windows CREATE_NO_WINDOW."""
    kwargs: dict[str, object] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "check": check_rc,
        "creationflags": subprocess_creationflags(),
    }
    if cwd is not None:
        kwargs["cwd"] = str(cwd)
    if env is not None:
        kwargs["env"] = dict(env)
    if input_text is not None:
        kwargs["input"] = input_text
    else:
        kwargs["stdin"] = subprocess.DEVNULL
    return subprocess.run(list(cmd), **kwargs)  # type: ignore[arg-type,return-value]


@contextlib.contextmanager
def scoped_timer(delay_sec: float, fn: Callable[[], object]) -> Iterator[threading.Timer]:
    tm = threading.Timer(delay_sec, fn)
    tm.daemon = True
    tm.start()
    try:
        yield tm
    finally:
        tm.cancel()
        tm.join(timeout=1.0)


def check(cond: object, msg: object = "") -> None:
    if not cond:
        detail = msg() if callable(msg) else msg
        raise AssertionError(str(detail) if detail else "Verification check failed")


def log(msg: str) -> None:
    sys.stdout.write(msg + "\n")
    sys.stdout.flush()


def jint(mapping: Optional[Mapping[str, JsonValue]], key: str, default: int = 0) -> int:
    if mapping is None:
        return default
    val = mapping.get(key, default)
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    return default


def jfloat(mapping: Optional[Mapping[str, JsonValue]], key: str, default: float = 0.0) -> float:
    if mapping is None:
        return default
    val = mapping.get(key, default)
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    return default


def jlist(mapping: Optional[Mapping[str, JsonValue]], key: str) -> list[JsonValue]:
    if mapping is None:
        return []
    val = mapping.get(key)
    if isinstance(val, list):
        return val
    return []


def expect_yscb_code(fn: Callable[[], object], expected: ErrorCode) -> None:
    try:
        fn()
    except YscbError as exc:
        check(exc.detail.code == expected, lambda: f"Expected {expected}, got {exc.detail.code}")
        return
    raise AssertionError(f"Expected YscbError({expected}), but call succeeded")


def assert_raises_val_error(fn: Callable[[], object]) -> None:
    caught = False
    try:
        _ = fn()
    except ValueError:
        caught = True
    check(caught)


def wait_file_marker(marker: Path, timeout_sec: float = 2.0) -> None:
    dl = time.monotonic() + timeout_sec
    while time.monotonic() < dl:
        if marker.is_file():
            return
        time.sleep(0.01)
    raise AssertionError(f"Timed out waiting for marker {marker.name}")


def wait_until(pred: Callable[[], bool], timeout_sec: float = 4.0, step_sec: float = 0.015) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if pred():
            return
        time.sleep(step_sec)
    check(pred(), "Timed out waiting for asynchronous condition to converge.")


def unlink_dir_symlink(path: Path) -> None:
    if not os.path.lexists(str(path)):
        return
    if os.name == "nt":
        try:
            os.rmdir(str(path))
            return
        except OSError:
            pass
    path.unlink(missing_ok=True)


def init_minimal_workspace(
    ws_dir: Path,
    *,
    installed_at: str = "2026-11-22T00:00:00Z",
    write_sample_py: bool = False,
) -> tuple[HostPath, HostPath]:
    host_dir = ws_dir / "host"
    yscb_root = host_dir / ".yscb"
    (yscb_root / ".modules" / "core").mkdir(parents=True, exist_ok=True)
    (yscb_root / ".cache").mkdir(parents=True, exist_ok=True)
    (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
    if write_sample_py:
        (host_dir / "sample.py").write_text("x = 1\n", encoding="utf-8")
    host_cfg = {
        "yscb_root": ".yscb",
        "default_provider": str(ws_dir / "provider"),
        "installed_modules": {
            "core": {
                "version": "2.0.0.0",
                "provider": str(ws_dir / "provider"),
                "installed_at": installed_at,
            }
        },
    }
    (host_dir / "yscb.config.json").write_text(json.dumps(host_cfg, indent=2), encoding="utf-8")
    (yscb_root / ".modules" / "core" / "manifest.json").write_text(
        json.dumps({"id": "core", "version": "2.0.0.0", "description": "Core"}),
        encoding="utf-8",
    )
    (yscb_root / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": "./"}, indent=2),
        encoding="utf-8",
    )
    return (HostPath(host_dir), HostPath(yscb_root))


__all__ = (
    "assert_raises_val_error",
    "check",
    "expect_yscb_code",
    "init_minimal_workspace",
    "jfloat",
    "jint",
    "jlist",
    "log",
    "run_subprocess_utf8",
    "scoped_timer",
    "subprocess_creationflags",
    "unlink_dir_symlink",
    "wait_file_marker",
    "wait_until",
)
