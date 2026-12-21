#!/usr/bin/env python3
"""Idempotent Core 2.0 development cabin bootstrapper (100% Python 3.11+ stdlib).

Stages local `yscb/source/{core,dev}` into `yscb/.modules/`, compiles real
`.build.zip` artifacts via `core_v2/yscb.py --cold dev build`, and atomically
extracts them into `yscb/.modules/` without mutating `yscb.config.json`
timestamps when module versions are unchanged.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from typing import Final, Optional, Sequence
import zipfile

_SKIP_TOP_DIRS: Final[frozenset[str]] = frozenset({"tests", "configurable", ".changes"})
_SKIP_FILES: Final[frozenset[str]] = frozenset({".yscbignore"})
_DEFAULT_YSCB_ROOT_REL: Final[str] = "./yscb"
_DEFAULT_PROVIDER_REL: Final[str] = "./yscb/release"


@dataclass(frozen=True, slots=True)
class CabinPaths:
    """Resolved physical layout of the Core 2.0 development cabin."""

    cabin_root: Path
    meta_root: Path
    yscb_root: Path
    source_root: Path
    modules_root: Path
    config_root: Path
    host_config_path: Path
    launcher_path: Path


def resolve_cabin_paths(script_path: Path) -> CabinPaths:
    """Resolve cabin paths relative to `core_v2/_meta/bootstrap_cabin.py`."""
    meta_root = script_path.resolve().parent
    cabin_root = meta_root.parent
    yscb_root = cabin_root / "yscb"
    return CabinPaths(
        cabin_root=cabin_root,
        meta_root=meta_root,
        yscb_root=yscb_root,
        source_root=yscb_root / "source",
        modules_root=yscb_root / ".modules",
        config_root=yscb_root / "config",
        host_config_path=cabin_root / "yscb.config.json",
        launcher_path=cabin_root / "yscb.py",
    )


def _read_manifest_info(source_root: Path, mod_id: str) -> tuple[str, Optional[str]]:
    manifest_path = source_root / mod_id / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing module manifest: {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    version = data.get("version") if isinstance(data, dict) else None
    if not isinstance(version, str) or not version.strip():
        raise ValueError(f"Invalid version in {manifest_path}")
    pip_deps = data.get("pip_dependencies") if isinstance(data, dict) else None
    tier1_group: Optional[str] = None
    if isinstance(pip_deps, dict) and pip_deps:
        raw_grp = data.get("venv_group")
        tier1_group = raw_grp.strip() if isinstance(raw_grp, str) and raw_grp.strip() else f"mod_{mod_id}"
    return (version.strip(), tier1_group)


def _has_complete_tier1_venv(yscb_root: Path, group: str) -> bool:
    venv_root = yscb_root / ".venv"
    if not venv_root.is_dir():
        return False
    py_prefix = f"{group}_py{sys.version_info.major}{sys.version_info.minor}_"
    for cand in sorted(venv_root.iterdir(), key=lambda p: p.name):
        if not cand.is_dir() or not cand.name.startswith(py_prefix):
            continue
        meta_path = cand / ".yscb_env_meta.json"
        if not meta_path.is_file():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(meta, dict) and meta.get("complete") is True and meta.get("group") == group:
            return True
    return False


def _atomic_write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    raw = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    try:
        tmp_path.write_text(raw, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _ensure_core_project_config(paths: CabinPaths) -> None:
    dst = paths.config_root / "core" / "config.project.json"
    if dst.is_file():
        return
    tmpl = paths.source_root / "core" / "configurable" / "config.project.json.tmpl"
    if not tmpl.is_file():
        raise FileNotFoundError(f"Missing core config template: {tmpl}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(tmpl, dst)


def _ensure_host_config(
    paths: CabinPaths,
    versions: dict[str, str],
    *,
    rewrite_config: bool,
) -> None:
    existing: dict[str, object] = {}
    if paths.host_config_path.is_file():
        loaded = json.loads(paths.host_config_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            existing = loaded
    installed_raw = existing.get("installed_modules")
    installed_prev: dict[str, object] = installed_raw if isinstance(installed_raw, dict) else {}

    if not rewrite_config and existing.get("yscb_root") == _DEFAULT_YSCB_ROOT_REL:
        all_match = all(
            isinstance(installed_prev.get(mid), dict)
            and installed_prev[mid].get("version") == ver
            for mid, ver in versions.items()
        )
        if all_match:
            return

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    merged_installed: dict[str, object] = {}
    for mid, prev_rec in installed_prev.items():
        if isinstance(prev_rec, dict):
            merged_installed[mid] = dict(prev_rec)
    for mid, ver in versions.items():
        prev_rec = installed_prev.get(mid)
        if isinstance(prev_rec, dict) and prev_rec.get("version") == ver and not rewrite_config:
            merged_installed[mid] = dict(prev_rec)
        else:
            merged_installed[mid] = {
                "version": ver,
                "installed_at": now_iso,
                "provider": _DEFAULT_PROVIDER_REL,
            }

    payload: dict[str, object] = {
        "yscb_root": _DEFAULT_YSCB_ROOT_REL,
        "default_provider": str(existing.get("default_provider") or _DEFAULT_PROVIDER_REL),
        "installed_modules": merged_installed,
    }
    _atomic_write_json(paths.host_config_path, payload)


def _swap_dir_atomically(staging: Path, dst_dir: Path) -> None:
    backup = dst_dir.with_name(f".backup_{dst_dir.name}_{os.getpid()}")
    if backup.exists():
        shutil.rmtree(backup)
    moved_old = False
    try:
        if dst_dir.exists():
            os.replace(dst_dir, backup)
            moved_old = True
        os.replace(staging, dst_dir)
    except BaseException:
        if moved_old and backup.exists() and not dst_dir.exists():
            os.replace(backup, dst_dir)
        raise
    else:
        if moved_old and backup.exists():
            shutil.rmtree(backup)


def _seed_module_from_source(src_dir: Path, dst_dir: Path) -> None:
    dst_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = dst_dir.with_name(f".staging_{dst_dir.name}_{os.getpid()}")
    if staging.exists():
        shutil.rmtree(staging)

    def _ignore(cur_dir: str, names: list[str]) -> set[str]:
        ignored: set[str] = {n for n in names if n == "__pycache__" or n.endswith(".pyc")}
        if Path(cur_dir).resolve() == src_dir.resolve():
            ignored.update(n for n in names if n in _SKIP_TOP_DIRS or n in _SKIP_FILES)
        return ignored

    try:
        shutil.copytree(src_dir, staging, ignore=_ignore)
        _swap_dir_atomically(staging, dst_dir)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _extract_build_zip_atomically(zip_path: Path, dst_dir: Path) -> None:
    if not zip_path.is_file():
        raise FileNotFoundError(f"Missing build artifact: {zip_path}")
    dst_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = dst_dir.with_name(f".staging_{dst_dir.name}_{os.getpid()}")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=True)
    staging_root = staging.resolve()

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                raw_name = info.filename.replace("\\", "/")
                if not raw_name or raw_name.endswith("/"):
                    continue
                if raw_name.startswith("/") or ":" in raw_name.split("/", 1)[0]:
                    raise ValueError(f"Unsafe archive entry path: {info.filename!r}")
                parts = [p for p in raw_name.split("/") if p]
                if any(p in ("..", ".") for p in parts):
                    raise ValueError(f"Unsafe traversal archive entry: {info.filename!r}")
                if parts[0] in _SKIP_TOP_DIRS:
                    continue
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise ValueError(f"Refusing symlink archive entry: {info.filename!r}")
                target = (staging_root.joinpath(*parts)).resolve()
                if not target.is_relative_to(staging_root):
                    raise ValueError(f"Archive entry escapes staging root: {info.filename!r}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src_f, target.open("wb") as out_f:
                    shutil.copyfileobj(src_f, out_f)
        _swap_dir_atomically(staging, dst_dir)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def _run_cabin_cli(paths: CabinPaths, args: Sequence[str]) -> int:
    cmd = [sys.executable, "-B", "-W", "error::ResourceWarning", "-W", "error::SyntaxWarning", str(paths.launcher_path), *args]
    proc = subprocess.run(cmd, cwd=str(paths.cabin_root), stdin=subprocess.DEVNULL)
    return proc.returncode


def _stop_online_daemon(paths: CabinPaths) -> None:
    daemon_json = paths.yscb_root / ".cache" / "daemon" / "daemon.json"
    if daemon_json.is_file() and (paths.modules_root / "core").is_dir():
        _run_cabin_cli(paths, ("--cold", "daemon", "stop"))


def bootstrap_cabin(
    paths: CabinPaths,
    *,
    modules: tuple[str, ...] = ("core", "dev"),
    rewrite_config: bool = False,
    skip_build: bool = False,
    skip_env: bool = False,
) -> int:
    """Seed and build Core 2.0 cabin modules into `core_v2/yscb/.modules/`."""
    if not paths.launcher_path.is_file():
        raise FileNotFoundError(f"Missing Core 2.0 launcher: {paths.launcher_path}")
    manifest_info = {mod_id: _read_manifest_info(paths.source_root, mod_id) for mod_id in modules}
    versions = {mod_id: info[0] for mod_id, info in manifest_info.items()}

    _stop_online_daemon(paths)
    _ensure_core_project_config(paths)
    _ensure_host_config(paths, versions, rewrite_config=rewrite_config)

    for mod_id in modules:
        _seed_module_from_source(paths.source_root / mod_id, paths.modules_root / mod_id)

    if not skip_build:
        warm_rc = _run_cabin_cli(paths, ("--cold", "status"))
        if warm_rc != 0:
            return warm_rc
        for mod_id in modules:
            build_args = ("--cold", "dev", "build", mod_id, "--no-check") if mod_id == "core" else ("--cold", "dev", "build", mod_id)
            rc = _run_cabin_cli(paths, build_args)
            if rc != 0:
                return rc
        for mod_id in modules:
            zip_path = paths.yscb_root / ".build" / mod_id / f"{versions[mod_id]}.build.zip"
            _extract_build_zip_atomically(zip_path, paths.modules_root / mod_id)

    if not skip_env:
        repaired_groups: set[str] = set()
        for mod_id in modules:
            tier1_group = manifest_info[mod_id][1]
            if tier1_group is None or tier1_group in repaired_groups:
                continue
            if not _has_complete_tier1_venv(paths.yscb_root, tier1_group):
                rc = _run_cabin_cli(paths, ("--cold", "env", "repair", mod_id))
                if rc != 0:
                    return rc
            repaired_groups.add(tier1_group)

    return _run_cabin_cli(paths, ("--cold", "status"))


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Parse CLI options and bootstrap the Core 2.0 development cabin."""
    parser = argparse.ArgumentParser(description="Bootstrap Core 2.0 local development cabin.")
    parser.add_argument("--modules", nargs="+", default=["core", "dev"], help="Modules to stage/build (default: core dev)")
    parser.add_argument("--rewrite-config", action="store_true", help="Force rewriting core_v2/yscb.config.json timestamps")
    parser.add_argument("--skip-build", action="store_true", help="Only cold-seed from source without running dev build")
    parser.add_argument("--skip-env", action="store_true", help="Skip automatic Tier 1 virtual environment provisioning")
    ns = parser.parse_args(list(argv) if argv is not None else None)
    paths = resolve_cabin_paths(Path(__file__))
    return bootstrap_cabin(
        paths,
        modules=tuple(ns.modules),
        rewrite_config=bool(ns.rewrite_config),
        skip_build=bool(ns.skip_build),
        skip_env=bool(ns.skip_env),
    )


if __name__ == "__main__":
    raise SystemExit(main())
