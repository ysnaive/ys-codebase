#!/usr/bin/env python3
"""Reproducible /tmp tmpfs benchmark & profiling suite for YS-Codebase 2.0 (sub_04).

Builds an isolated mirror of the current workspace under /tmp (avoiding virtiofs I/O noise
and never mutating repo .modules/), seeds + builds all 6 modules from yscb/source/,
and measures Warmup + N-run median/IQR latency plus --profile/--profile-mem snapshots.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import time
from typing import Final, Sequence
import zipfile

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[4]
MODULES: Final[tuple[str, ...]] = (
    "core",
    "dev",
    "ast",
    "knowledge-db",
    "agents-workflow",
    "agents-workflow-coding",
)
SKIP_SEED_DIRS: Final[frozenset[str]] = frozenset({"tests", "configurable", ".changes", "__pycache__"})
SKIP_SEED_FILES: Final[frozenset[str]] = frozenset({".yscbignore"})


def _run(cmd: Sequence[str], cwd: Path, *, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        list(cmd),
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"Command failed (rc={proc.returncode}): {' '.join(cmd)}\n"
            f"STDOUT:\n{proc.stdout[-1200:]}\nSTDERR:\n{proc.stderr[-1200:]}"
        )
    return proc


def _copy_tree_filtered(src: Path, dst: Path) -> None:
    def _ignore(_d: str, names: list[str]) -> set[str]:
        return {n for n in names if n == "__pycache__" or n.endswith(".pyc")}

    shutil.copytree(src, dst, ignore=_ignore, dirs_exist_ok=True)


def _seed_raw_module(src_dir: Path, dst_dir: Path) -> None:
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    for ent in sorted(src_dir.iterdir(), key=lambda p: p.name):
        if ent.name in SKIP_SEED_DIRS or ent.name in SKIP_SEED_FILES:
            continue
        target = dst_dir / ent.name
        if ent.is_dir():
            _copy_tree_filtered(ent, target)
        elif ent.is_file():
            shutil.copy2(ent, target)


def _extract_zip(zip_path: Path, dst_dir: Path) -> None:
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(dst_dir)


def prepare_mirror_workspace(mirror_root: Path) -> None:
    """Assemble clean /tmp mirror workspace and compile/unpack all 6 modules from yscb/source/."""
    if mirror_root.exists():
        _run([sys.executable, "-O", "-B", "yscb.py", "daemon", "stop", "--cold"], mirror_root, check=False)
        shutil.rmtree(mirror_root)
    mirror_root.mkdir(parents=True, exist_ok=True)

    for rel_file in ("yscb.py", "yscb.config.json", ".gitignore", "AGENTS.md", "README.md"):
        src_f = REPO_ROOT / rel_file
        if src_f.is_file():
            shutil.copy2(src_f, mirror_root / rel_file)

    for rel_dir in ("docs", "scripts", "yscb/config", "yscb/source", "yscb/storage", "plans/roadmap"):
        src_d = REPO_ROOT / rel_dir
        if src_d.is_dir():
            _copy_tree_filtered(src_d, mirror_root / rel_dir)

    # Copy host yscb/.venv into tmpfs (never symlink, as Core VFS/Env guards reject symlinks).
    host_venv = REPO_ROOT / "yscb" / ".venv"
    dst_venv = mirror_root / "yscb" / ".venv"
    if host_venv.is_dir():
        _copy_tree_filtered(host_venv, dst_venv)

    mods_root = mirror_root / "yscb" / ".modules"
    mods_root.mkdir(parents=True, exist_ok=True)
    for mod in ("core", "dev"):
        _seed_raw_module(mirror_root / "yscb" / "source" / mod, mods_root / mod)

    _run([sys.executable, "-O", "-B", "yscb.py", "status", "--cold"], mirror_root)
    for mod in MODULES:
        _run([sys.executable, "-O", "-B", "yscb.py", "dev", "build", mod, "--no-check", "--cold"], mirror_root)
        mf = json.loads((mirror_root / "yscb" / "source" / mod / "manifest.json").read_text(encoding="utf-8"))
        build_zip = mirror_root / "yscb" / ".build" / mod / f"{mf['version']}.build.zip"
        _extract_zip(build_zip, mods_root / mod)

    # Warm AST/KDB indices once before timed benchmarks.
    _run([sys.executable, "-O", "-B", "yscb.py", "ast", "find", "AstService", "-s", "project/module_source", "--sync", "--cold"], mirror_root)
    _run([sys.executable, "-O", "-B", "yscb.py", "kdb", "docs", "check", "--strict", "--cold"], mirror_root)


def _iqr(samples: Sequence[float]) -> float:
    if len(samples) < 4:
        return round(max(samples) - min(samples), 2) if samples else 0.0
    qs = statistics.quantiles(samples, n=4)
    return round(qs[2] - qs[0], 2)


def _measure(
    mirror_root: Path,
    args: Sequence[str],
    *,
    runs: int,
    warmup: int = 1,
    pre_hook: Sequence[str] | None = None,
) -> dict[str, object]:
    base_cmd = [sys.executable, "-O", "-B", "yscb.py", *args]
    for _ in range(warmup):
        if pre_hook:
            _run([sys.executable, "-O", "-B", "yscb.py", *pre_hook], mirror_root)
        _run(base_cmd, mirror_root)

    times_ms: list[float] = []
    for _ in range(runs):
        if pre_hook:
            _run([sys.executable, "-O", "-B", "yscb.py", *pre_hook], mirror_root)
        t0 = time.perf_counter()
        _run(base_cmd, mirror_root)
        times_ms.append(round((time.perf_counter() - t0) * 1000.0, 2))

    # Capture 1 hierarchical --profile + --profile-mem snapshot (skip for --help).
    profile_excerpt = ""
    if "--help" not in args:
        if pre_hook:
            _run([sys.executable, "-O", "-B", "yscb.py", *pre_hook], mirror_root)
        prof = _run([sys.executable, "-O", "-B", "yscb.py", "--profile", "--profile-mem", *args], mirror_root)
        lines = [ln for ln in prof.stderr.splitlines() if ln.strip()]
        profile_excerpt = "\n".join(lines[:25])

    return {
        "cmd": "yscb.py " + " ".join(args),
        "runs": runs,
        "median_ms": round(statistics.median(times_ms), 2),
        "iqr_ms": _iqr(times_ms),
        "min_ms": min(times_ms),
        "max_ms": max(times_ms),
        "samples_ms": times_ms,
        "profile_excerpt": profile_excerpt,
    }


def run_suite(mirror_root: Path, *, runs: int, skip_prepare: bool) -> dict[str, object]:
    """Run all 10 full-repo workloads covering yscb.py + 6 core modules."""
    if not skip_prepare:
        prepare_mirror_workspace(mirror_root)

    git_sha = _run(["git", "rev-parse", "--short", "HEAD"], REPO_ROOT).stdout.strip()
    results: dict[str, dict[str, object]] = {}

    cold_cases: tuple[tuple[str, tuple[str, ...], tuple[str, ...] | None, int], ...] = (
        ("01_launcher_help_cold", ("--help",), None, runs),
        ("02_core_status_cold", ("status", "--cold"), None, runs),
        ("03_dev_check_all_cold", ("dev", "check", "--all", "--strict", "--cold"), None, max(3, runs)),
        ("04_ast_cold_index", ("ast", "find", "AstService", "-s", "project/module_source", "--sync", "--cold"), ("ast", "clean", "--cold"), max(3, min(runs, 3))),
    )
    warm_cases: tuple[tuple[str, tuple[str, ...], int], ...] = (
        ("05_daemon_warm_list", ("list",), runs),
        ("06_ast_grep_multi_warm", ("ast", "grep", "SecurityTier", "TaskOutcome", "CheckFinding", "-s", "project/module_source"), runs),
        ("07_ast_refs_warm", ("ast", "refs", "CheckFinding", "-s", "project/module_source"), runs),
        ("08_ast_impact_warm", ("ast", "impact", "AstStore", "-s", "project/module_source"), runs),
        ("09_kdb_docs_check_warm", ("kdb", "docs", "check", "--strict"), runs),
        ("10_aw_compile_warm", ("aw", "compile"), runs),
    )

    try:
        for name, args, pre_hook, n_runs in cold_cases:
            results[name] = _measure(mirror_root, args, runs=n_runs, warmup=1, pre_hook=pre_hook)

        # Start warm daemon once for all hot-dispatch benchmarks.
        _run([sys.executable, "-O", "-B", "yscb.py", "daemon", "start", "--cold"], mirror_root)
        for name, args, n_runs in warm_cases:
            results[name] = _measure(mirror_root, args, runs=n_runs, warmup=1)
    finally:
        _run([sys.executable, "-O", "-B", "yscb.py", "daemon", "stop", "--cold"], mirror_root, check=False)

    return {
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": git_sha,
        "python": sys.version.split()[0],
        "mirror_root": str(mirror_root),
        "workloads": results,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="YS-Codebase 2.0 /tmp tmpfs benchmark & profile suite")
    parser.add_argument("--runs", type=int, default=5, help="Measured iterations per workload (default: 5)")
    parser.add_argument("--mirror", type=Path, default=Path("/tmp/yscb_perf_bench_ws"), help="Mirror dir under /tmp")
    parser.add_argument("--skip-prepare", action="store_true", help="Reuse existing mirror workspace")
    parser.add_argument("--out", type=Path, default=None, help="Write JSON report to path")
    ns = parser.parse_args(list(argv) if argv is not None else None)

    report = run_suite(ns.mirror, runs=max(3, ns.runs), skip_prepare=bool(ns.skip_prepare))
    if ns.out is not None:
        ns.out.parent.mkdir(parents=True, exist_ok=True)
        ns.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"# Benchmark Report (sha={report['git_sha']}, py={report['python']}, mirror={report['mirror_root']})")
    print("| Workload | Median (ms) | IQR (ms) | Min..Max (ms) |")
    print("| :--- | ---: | ---: | :---: |")
    workloads = report["workloads"]
    assert isinstance(workloads, dict)
    for k, v in workloads.items():
        print(f"| `{k}` | {v['median_ms']:.2f} | {v['iqr_ms']:.2f} | {v['min_ms']:.2f}..{v['max_ms']:.2f} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
