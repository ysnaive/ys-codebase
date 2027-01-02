"""Lightweight unit-test helpers with zero core.execution or _boot imports."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING, Callable, Iterator, Mapping, Optional, Sequence

from core.foundation import ErrorCode, HostPath, JsonValue, YscbError

if TYPE_CHECKING:
    from core.filesystem.vfs import (
        AccessPolicy,
        MemoryVfsProvider,
        MountRule,
        PhysicalDirectoryProvider,
        VfsHub,
    )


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


def jint(mapping: Optional[Mapping[str, JsonValue]], key: str, default: int = 0, *, strict: bool = False) -> int:
    if mapping is None:
        if strict:
            raise AssertionError(f"Expected JSON mapping for int key {key!r}, got None")
        return default
    if key not in mapping:
        if strict:
            raise AssertionError(f"Missing required int key {key!r} in JSON mapping")
        return default
    val = mapping.get(key, default)
    if isinstance(val, int) and not isinstance(val, bool):
        return val
    if strict:
        raise AssertionError(f"Expected pure int for key {key!r}, got {type(val).__name__}: {val!r}")
    return default


def jfloat(mapping: Optional[Mapping[str, JsonValue]], key: str, default: float = 0.0, *, strict: bool = False) -> float:
    if mapping is None:
        if strict:
            raise AssertionError(f"Expected JSON mapping for float key {key!r}, got None")
        return default
    if key not in mapping:
        if strict:
            raise AssertionError(f"Missing required float key {key!r} in JSON mapping")
        return default
    val = mapping.get(key, default)
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val)
    if strict:
        raise AssertionError(f"Expected numeric value for key {key!r}, got {type(val).__name__}: {val!r}")
    return default


def jlist(mapping: Optional[Mapping[str, JsonValue]], key: str, *, strict: bool = False) -> list[JsonValue]:
    if mapping is None:
        if strict:
            raise AssertionError(f"Expected JSON mapping for list key {key!r}, got None")
        return []
    if key not in mapping:
        if strict:
            raise AssertionError(f"Missing required list key {key!r} in JSON mapping")
        return []
    val = mapping.get(key)
    if isinstance(val, list):
        return val
    if strict:
        raise AssertionError(f"Expected list for key {key!r}, got {type(val).__name__}: {val!r}")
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


@dataclass(frozen=True, slots=True)
class VfsTestFixture:
    hub: VfsHub
    host_dir: HostPath
    yscb_root: HostPath
    project_root: Optional[HostPath]


def provision_vfs_hub(
    base_dir: Path,
    *,
    with_project: bool = True,
    extra_rules: tuple[MountRule, ...] = (),
    providers: Optional[dict[str, MemoryVfsProvider | PhysicalDirectoryProvider]] = None,
    access_policy: Optional[AccessPolicy] = None,
) -> VfsTestFixture:
    from core.filesystem.vfs import (
        ReadonlyPolicy,
        UriMountTable,
        VfsEchoGuard,
        VfsHub,
        build_standard_mount_rules,
    )

    host_p = base_dir / "host"
    yscb_p = host_p / ".yscb"
    proj_p = host_p / "project"
    host_p.mkdir(parents=True, exist_ok=True)
    yscb_p.mkdir(parents=True, exist_ok=True)
    proj_hp: Optional[HostPath] = None
    if with_project:
        proj_p.mkdir(parents=True, exist_ok=True)
        proj_hp = HostPath(proj_p)
    host_hp = HostPath(host_p)
    yscb_hp = HostPath(yscb_p)
    rules = build_standard_mount_rules(
        host_hp,
        yscb_hp,
        project_root=proj_hp,
        extra_rules=extra_rules,
    )
    mount_table = UriMountTable(rules, providers=providers)
    hub = VfsHub(
        mount_table,
        readonly_policy=ReadonlyPolicy(),
        echo_guard=VfsEchoGuard(ttl_sec=10.0, max_entries=512),
        access_policy=access_policy,
    )
    return VfsTestFixture(hub=hub, host_dir=host_hp, yscb_root=yscb_hp, project_root=proj_hp)


__all__ = (
    "VfsTestFixture",
    "assert_raises_val_error",
    "check",
    "expect_yscb_code",
    "init_minimal_workspace",
    "jfloat",
    "jint",
    "jlist",
    "log",
    "provision_vfs_hub",
    "run_subprocess_utf8",
    "scoped_timer",
    "subprocess_creationflags",
    "unlink_dir_symlink",
    "wait_file_marker",
    "wait_until",
)


def build_pure_wheel(wheel_dir: Path, dist_name: str, pkg_import_name: str, version: str, marker_val: int) -> Path:
    import base64
    import hashlib
    import zipfile

    wheel_dir.mkdir(parents=True, exist_ok=True)
    whl_name = f"{pkg_import_name}-{version}-py3-none-any.whl"
    whl_path = wheel_dir / whl_name
    init_bytes = f"MARKER_VALUE = {marker_val}\nVERSION = {version!r}\n".encode("utf-8")
    meta_bytes = f"Metadata-Version: 2.1\nName: {dist_name}\nVersion: {version}\n".encode("utf-8")
    wheel_meta = b"Wheel-Version: 1.0\nGenerator: yscb-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    rec_lines: list[str] = []
    entries = (
        (f"{pkg_import_name}/__init__.py", init_bytes),
        (f"{pkg_import_name}-{version}.dist-info/METADATA", meta_bytes),
        (f"{pkg_import_name}-{version}.dist-info/WHEEL", wheel_meta),
    )
    for arc_name, payload in entries:
        b64_hash = base64.urlsafe_b64encode(hashlib.sha256(payload).digest()).rstrip(b"=").decode("ascii")
        rec_lines.append(f"{arc_name},sha256={b64_hash},{len(payload)}")
    rec_arc = f"{pkg_import_name}-{version}.dist-info/RECORD"
    rec_lines.append(f"{rec_arc},,")
    rec_bytes = ("\n".join(rec_lines) + "\n").encode("utf-8")
    with zipfile.ZipFile(whl_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arc_name, payload in entries:
            zf.writestr(arc_name, payload)
        zf.writestr(rec_arc, rec_bytes)
    return whl_path
