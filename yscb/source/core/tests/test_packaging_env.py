"""Unit and E2E tests for core.packaging.env (ImmutableVenvPool, EnvProbe, EnvGarbageCollector, leases)."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tarfile
import threading
import time
from typing import Optional
from unittest import mock
import zipfile

from dev.testing import LogicalTestFixture, TestRequirement, e2e_test, requires, test_timeout

from core.filesystem.fs import FileLock
from core.foundation import (
    CancellationToken,
    EnvHash,
    ErrorCode,
    HostPath,
    IS_WINDOWS,
    ModuleId,
    SemVer4,
    TaskCancelledException,
    YscbError,
)
from core.metadata.config import ModuleManifest
from core.packaging.env import (
    EnvBuildResult,
    EnvGarbageCollector,
    EnvGcPolicy,
    EnvHealthProbe,
    EnvSpec,
    ImmutableVenvPool,
    acquire_env_lease_for_python,
    acquire_env_shared_lease,
    touch_env_last_used,
)
from _unit_helpers import assert_raises_val_error, check, expect_yscb_code, unlink_dir_symlink


def _build_pure_wheel(wheel_dir: Path, dist_name: str, pkg_import_name: str, version: str, marker_val: int) -> Path:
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


def _build_sdist_tar_gz(wheel_dir: Path, dist_name: str, version: str) -> Path:
    wheel_dir.mkdir(parents=True, exist_ok=True)
    tar_path = wheel_dir / f"{dist_name}-{version}.tar.gz"
    setup_src = (
        "from setuptools import setup\n"
        f"setup(name={dist_name!r}, version={version!r}, py_modules=['sdist_mod'])\n"
    ).encode("utf-8")
    pkg_info = f"Metadata-Version: 2.1\nName: {dist_name}\nVersion: {version}\n".encode("utf-8")
    mod_src = b"SDIST_ONLY = True\n"
    with tarfile.open(tar_path, "w:gz") as tf:
        for rel_name, raw_data in (
            ("setup.py", setup_src),
            ("PKG-INFO", pkg_info),
            ("sdist_mod.py", mod_src),
        ):
            ti = tarfile.TarInfo(name=f"{dist_name}-{version}/{rel_name}")
            ti.size = len(raw_data)
            tf.addfile(ti, io.BytesIO(raw_data))
    return tar_path




def _verify_packaging_env_pool_probe_and_gc(suite_root: Path) -> None:
    env_ws = suite_root / "env_suite"
    yscb_hp = HostPath(env_ws / ".yscb")
    cache_hp = HostPath(env_ws / ".yscb" / ".cache")
    wheels_hp = HostPath(env_ws / "wheels")
    yscb_hp.path.mkdir(parents=True, exist_ok=True)
    cache_hp.path.mkdir(parents=True, exist_ok=True)

    _build_pure_wheel(wheels_hp.path, "alpha-wheel-lib", "alpha_wheel_lib", "1.2.0", 120)
    _build_pure_wheel(wheels_hp.path, "alpha-wheel-lib", "alpha_wheel_lib", "1.3.0", 130)

    pool = ImmutableVenvPool(yscb_root=yscb_hp, cache_dir=cache_hp)
    spec_a = ImmutableVenvPool.compute_env_spec("code_intel", {"Alpha_Wheel.Lib": ">=1.0.0"})
    spec_b = ImmutableVenvPool.compute_env_spec("code_intel", {"alpha-wheel-lib": ">=1.0.0"})
    check(spec_a == spec_b and spec_a.env_hash == spec_b.env_hash, "PEP 503 normalization hash mismatch")
    assert_raises_val_error(lambda: ImmutableVenvPool.compute_env_spec("empty_grp", {}))
    assert_raises_val_error(lambda: ImmutableVenvPool.compute_env_spec(".hidden_grp", {"alpha-wheel-lib": ">=1.0.0"}))
    for bad_direct_spec in (
        "https://evil.example/pkg-1.0-py3-none-any.whl",
        "pkg@https://evil.example/pkg.whl",
        "./local_pkg.tar.gz",
        "bad/pkg>=1.0.0",
    ):
        assert_raises_val_error(
            lambda s=bad_direct_spec: EnvSpec(
                group="direct_guard",
                py_tag=spec_a.py_tag,
                platform_tag=spec_a.platform_tag,
                pip_specs=(s,),
                env_hash=spec_a.env_hash,
            )
        )
    mf_mod_prefix = ModuleManifest(
        id=ModuleId("mod_ast"),
        version=SemVer4.parse("2.0.0"),
        description="mod prefix default fallback",
        pip_dependencies={"alpha-wheel-lib": ">=1.2.0"},
    )
    mf_plain_ast = ModuleManifest(
        id=ModuleId("ast"),
        version=SemVer4.parse("2.0.0"),
        description="plain ast default fallback",
        pip_dependencies={"alpha-wheel-lib": ">=1.2.0"},
    )
    mf_shared_ast_grp = ModuleManifest(
        id=ModuleId("helper"),
        version=SemVer4.parse("2.0.0"),
        description="explicit shared group named ast",
        pip_dependencies={"beta-wheel-lib": "==2.0.0"},
        venv_group="ast",
    )
    mod_prefix_specs = ImmutableVenvPool.resolve_group_specs((mf_mod_prefix, mf_plain_ast, mf_shared_ast_grp))
    check(
        mod_prefix_specs[ModuleId("mod_ast")].group == "mod_mod_ast"
        and mod_prefix_specs[ModuleId("ast")].group == "mod_ast"
        and mod_prefix_specs[ModuleId("helper")].group == "ast"
        and mod_prefix_specs[ModuleId("ast")].pip_specs == ("alpha-wheel-lib>=1.2.0",)
        and mod_prefix_specs[ModuleId("helper")].pip_specs == ("beta-wheel-lib==2.0.0",),
        f"Expected injective mod_<id> isolation between single modules and explicit venv_group: {mod_prefix_specs}",
    )

    mf_zero = ModuleManifest(id=ModuleId("dev"), version=SemVer4.parse("2.0.0"), description="tier0")
    mf_one = ModuleManifest(
        id=ModuleId("ast"),
        version=SemVer4.parse("2.0.0"),
        description="tier1 a",
        pip_dependencies={"alpha-wheel-lib": ">=1.2.0"},
        venv_group="code_intel",
    )
    mf_two = ModuleManifest(
        id=ModuleId("kdb"),
        version=SemVer4.parse("2.0.0"),
        description="tier1 b",
        pip_dependencies={"Alpha.Wheel_Lib": "<1.3.0"},
        venv_group="code_intel",
    )
    group_map = ImmutableVenvPool.resolve_group_specs((mf_zero, mf_one, mf_two))
    check(ModuleId("dev") not in group_map, "Tier 0 module must not resolve an EnvSpec")
    colocated_spec = group_map[ModuleId("ast")]
    check(
        group_map[ModuleId("kdb")] == colocated_spec
        and colocated_spec.pip_specs == ("alpha-wheel-lib<1.3.0,>=1.2.0",),
        f"Co-located venv_group conjunction failed: {colocated_spec}",
    )

    pre_cancel = CancellationToken()
    pre_cancel.cancel(reason="abort_venv")
    caught_cancel = False
    try:
        _ = pool.ensure_env(colocated_spec, offline=True, wheel_cache_dir=wheels_hp, cancel_token=pre_cancel)
    except TaskCancelledException:
        caught_cancel = True
    check(caught_cancel and not pool.is_env_ready(colocated_spec), "Cancelled ensure_env must not leave ready env")

    missing_spec = ImmutableVenvPool.compute_env_spec("missing_pkg", {"nonexistent-wheel-xyz": "==9.9.9"})
    expect_yscb_code(
        lambda: pool.ensure_env(missing_spec, offline=True, wheel_cache_dir=wheels_hp),
        ErrorCode.ENV_BUILD_FAILED,
    )

    build_v1 = pool.ensure_env(colocated_spec, offline=True, wheel_cache_dir=wheels_hp)
    check(isinstance(build_v1, EnvBuildResult) and (not build_v1.reused) and pool.is_env_ready(colocated_spec))
    build_v1_reuse = pool.ensure_env(colocated_spec, offline=True, wheel_cache_dir=wheels_hp)
    check(build_v1_reuse.reused and build_v1_reuse.env_dir == build_v1.env_dir)

    probe = EnvHealthProbe(pool)
    quick_ok: EnvHealthReport = probe.check_quick(colocated_spec)
    check(quick_ok.quick_ok and not quick_ok.issues, f"Healthy env failed check_quick: {quick_ok}")
    deep_ok = probe.check_deep(colocated_spec, import_modules=("alpha_wheel_lib",))
    check(deep_ok.quick_ok and deep_ok.deep_import_ok is True, f"Healthy env failed check_deep: {deep_ok}")

    meta_file = build_v1.env_dir.path / ".yscb_env_meta.json"
    meta_doc = json.loads(meta_file.read_text(encoding="utf-8"))
    orig_plat = meta_doc["platform_tag"]
    meta_doc["platform_tag"] = "mismatched_platform_arch"
    meta_file.write_text(json.dumps(meta_doc), encoding="utf-8")
    check(
        not pool.is_env_ready(colocated_spec) and not probe.check_quick(colocated_spec).quick_ok,
        "Mismatched platform_tag in .yscb_env_meta.json must fail quick probe",
    )
    meta_doc["platform_tag"] = orig_plat
    meta_doc["complete"] = False
    meta_file.write_text(json.dumps(meta_doc), encoding="utf-8")
    check(not pool.is_env_ready(colocated_spec) and not probe.check_quick(colocated_spec).quick_ok)

    repaired = probe.repair(colocated_spec, offline=True, wheel_cache_dir=wheels_hp)
    check((not repaired.reused) and pool.is_env_ready(colocated_spec), "EnvHealthProbe.repair failed to rebuild env")

    upgraded_spec = ImmutableVenvPool.compute_env_spec("code_intel", {"alpha-wheel-lib": ">=1.3.0"})
    build_v2 = pool.ensure_env(upgraded_spec, offline=True, wheel_cache_dir=wheels_hp)
    check(build_v2.env_dir != build_v1.env_dir and pool.is_env_ready(upgraded_spec))

    dead_staging = yscb_hp.path / ".venv" / f".staging_{upgraded_spec.dirname}_999999_1"
    dead_staging.mkdir(parents=True, exist_ok=True)
    (dead_staging / "partial.txt").write_text("dead", encoding="utf-8")
    orphan_gc_dir = yscb_hp.path / ".venv" / f".staging_gc_orphan_1_{upgraded_spec.dirname}"
    orphan_gc_dir.mkdir(parents=True, exist_ok=True)
    (orphan_gc_dir / "leftover.txt").write_text("orphan", encoding="utf-8")

    gc_keep = EnvGarbageCollector(pool, policy=EnvGcPolicy(grace_days=7.0, keep_inactive_per_group=1))
    gc_res_1: EnvGcResult = gc_keep.collect((upgraded_spec,), force_all=False)
    check(
        HostPath(dead_staging) in gc_res_1.cleaned_staging_dirs
        and HostPath(orphan_gc_dir) in gc_res_1.cleaned_staging_dirs
        and not dead_staging.exists()
        and not orphan_gc_dir.exists(),
        f"Dead-PID .staging_* or .staging_gc_orphan_* directory was not cleaned: {gc_res_1}",
    )
    check(
        build_v1.env_dir in gc_res_1.retained_rollback_dirs and build_v1.env_dir.path.is_dir(),
        f"Recent rollback environment must be retained within 7-day grace window: {gc_res_1}",
    )

    live_staging = yscb_hp.path / ".venv" / f".staging_{upgraded_spec.dirname}_{os.getpid()}_77"
    live_staging.mkdir(parents=True, exist_ok=True)
    (live_staging / "active_build.txt").write_text("building", encoding="utf-8")
    try:
        gc_live_pid = gc_keep.collect((upgraded_spec,), force_all=False)
        check(
            live_staging.is_dir() and HostPath(live_staging) not in gc_live_pid.cleaned_staging_dirs,
            "EnvGarbageCollector must never delete .staging_* owned by a live PID",
        )
    finally:
        shutil.rmtree(live_staging, ignore_errors=True)

    contended_lock = FileLock(
        cache_hp.join("locks", f"env_{colocated_spec.env_hash.short(16)}.lock"),
        allow_transitions=False,
    )
    contended_lock.acquire(shared=False, blocking=False)
    try:
        gc_locked = gc_keep.collect((upgraded_spec,), force_all=True)
        check(
            build_v1.env_dir in gc_locked.skipped_locked_dirs and build_v1.env_dir.path.is_dir(),
            f"Locked environment must be placed in skipped_locked_dirs without failing GC: {gc_locked}",
        )
    finally:
        contended_lock.release()

    future_touch_meta = build_v1.env_dir.path / ".yscb_env_meta.json"
    future_doc = json.loads(future_touch_meta.read_text(encoding="utf-8"))
    future_doc["last_used_epoch_sec"] = time.time() + 120.0
    future_touch_meta.write_text(json.dumps(future_doc), encoding="utf-8")
    gc_fresh_touch = gc_keep.collect((upgraded_spec,), force_all=True)
    check(
        build_v1.env_dir.path.is_dir() and build_v1.env_dir not in gc_fresh_touch.removed_dirs,
        f"Environment touched concurrently after GC scan start must not be deleted even under force_all: {gc_fresh_touch}",
    )

    nometa_spec = ImmutableVenvPool.compute_env_spec("nometa_grp", {"alpha-wheel-lib": "==1.2.0"})
    nometa_dir = pool.get_env_dir(nometa_spec)
    nometa_dir.path.mkdir(parents=True, exist_ok=True)
    (nometa_dir.path / "marker.txt").write_text("inflight", encoding="utf-8")
    nometa_lock = FileLock(
        cache_hp.join("locks", f"env_{nometa_spec.env_hash.short(16)}.lock"),
        allow_transitions=False,
    )
    nometa_lock.acquire(shared=False, blocking=False)
    try:
        gc_nometa = gc_keep.collect((upgraded_spec,), force_all=False)
        check(
            nometa_dir in gc_nometa.skipped_locked_dirs and nometa_dir.path.is_dir(),
            f"Locked env missing .yscb_env_meta.json must still respect hash lock: {gc_nometa}",
        )
    finally:
        nometa_lock.release()
        shutil.rmtree(nometa_dir.path, ignore_errors=True)

    v1_meta_file = build_v1.env_dir.path / ".yscb_env_meta.json"
    v1_meta_doc = json.loads(v1_meta_file.read_text(encoding="utf-8"))
    v1_meta_doc["last_used_epoch_sec"] = time.time() - (9.0 * 86400.0)
    v1_meta_file.write_text(json.dumps(v1_meta_doc), encoding="utf-8")
    gc_expired = gc_keep.collect((upgraded_spec,), force_all=False)
    check(
        build_v1.env_dir in gc_expired.removed_dirs
        and not build_v1.env_dir.path.exists()
        and build_v2.env_dir.path.is_dir(),
        f"Expired (>7d) inactive environment must be evicted automatically: {gc_expired}",
    )

    _build_sdist_tar_gz(wheels_hp.path, "sdist-only-pkg", "1.0.0")
    sdist_spec = ImmutableVenvPool.compute_env_spec("sdist_grp", {"sdist-only-pkg": "==1.0.0"})
    expect_yscb_code(
        lambda: pool.ensure_env(sdist_spec, offline=True, wheel_cache_dir=wheels_hp),
        ErrorCode.ENV_BUILD_FAILED,
    )

    for idx_w in range(6):
        _build_pure_wheel(wheels_hp.path, f"cancel-pkg-{idx_w}", f"cancel_pkg_{idx_w}", "1.0.0", idx_w)
    mid_cancel_spec = ImmutableVenvPool.compute_env_spec(
        "mid_cancel_grp",
        {f"cancel-pkg-{idx_w}": "==1.0.0" for idx_w in range(6)},
    )
    mid_token = CancellationToken()
    mid_errors: list[BaseException] = []

    import core.packaging.env.pool as _env_pool_mod

    orig_create_staging = _env_pool_mod._create_stdlib_staging_venv

    def _cancel_after_staging(staging_dir: HostPath, *, can_symlink: bool) -> None:
        orig_create_staging(staging_dir, can_symlink=can_symlink)
        mid_token.cancel(reason="mid_flight_abort")

    with mock.patch.object(_env_pool_mod, "_create_stdlib_staging_venv", side_effect=_cancel_after_staging):
        try:
            _ = pool.ensure_env(
                mid_cancel_spec,
                offline=True,
                wheel_cache_dir=wheels_hp,
                cancel_token=mid_token,
            )
        except BaseException as exc:
            mid_errors.append(exc)
    check(
        len(mid_errors) == 1
        and isinstance(mid_errors[0], TaskCancelledException)
        and not pool.is_env_ready(mid_cancel_spec),
        f"Mid-flight cancel must deterministically raise TaskCancelledException and leave no ready env: {mid_errors}",
    )
    check(
        not list((yscb_hp.path / ".venv").glob(".staging_mid_cancel_grp*")),
        "Mid-flight cancelled ensure_env must clean up all .staging_* directories",
    )

    conc_spec = ImmutableVenvPool.compute_env_spec("conc_grp", {"alpha-wheel-lib": "==1.3.0"})
    barrier = threading.Barrier(4)
    conc_results: list[EnvBuildResult] = []
    conc_errs: list[BaseException] = []
    conc_lock = threading.Lock()

    def _conc_worker() -> None:
        try:
            barrier.wait(timeout=5.0)
            res = pool.ensure_env(conc_spec, offline=True, wheel_cache_dir=wheels_hp)
            with conc_lock:
                conc_results.append(res)
        except BaseException as exc:
            with conc_lock:
                conc_errs.append(exc)

    conc_threads = [threading.Thread(target=_conc_worker, daemon=True) for _ in range(4)]
    for t in conc_threads:
        t.start()
    for t in conc_threads:
        t.join(timeout=30.0)
    check(all(not t.is_alive() for t in conc_threads), "Concurrent ensure_env threads did not finish cleanly")
    check(
        not conc_errs
        and len(conc_results) == 4
        and len({r.env_dir for r in conc_results}) == 1
        and sum(1 for r in conc_results if r.reused) >= 3,
        f"Concurrent ensure_env FileLock double-check reuse failed: results={conc_results}, errs={conc_errs}",
    )




class TestPackagingEnv(LogicalTestFixture):
    """Unit and E2E tests for core.packaging.env."""

    @e2e_test
    @test_timeout(120_000)
    def test_packaging_env_pool_probe_and_gc(self) -> None:
        _verify_packaging_env_pool_probe_and_gc(self.temp_dir)

    def test_pool_evict_corrupt_dir_checks_error_detail_code(self) -> None:
        ws = self.temp_dir / "pool_evict_detail_code_ws"
        yscb_root = ws / ".yscb"
        cache_dir = yscb_root / ".cache"
        (cache_dir / "locks").mkdir(parents=True, exist_ok=True)
        pool = ImmutableVenvPool(yscb_root=HostPath(yscb_root), cache_dir=HostPath(cache_dir))
        spec = ImmutableVenvPool.resolve_group_specs(
            (
                ModuleManifest(
                    id=ModuleId("alpha"),
                    version=SemVer4.parse("1.0.0"),
                    description="alpha",
                    pip_dependencies={"alpha": "==1.0.0"},
                ),
            )
        )[ModuleId("alpha")]
        corrupt_dir = pool.venv_root.join(spec.dirname)
        corrupt_dir.path.mkdir(parents=True, exist_ok=True)

        with mock.patch("core.packaging.env.pool.FileLock.acquire", side_effect=YscbError(ErrorCode.TASK_TIMEOUT, "busy")):
            expect_yscb_code(
                lambda: pool._evict_corrupt_target_dir(pool.venv_root, corrupt_dir, spec, dir_lock_held=False),
                ErrorCode.ENV_BUILD_FAILED,
            )
        check(corrupt_dir.path.is_dir(), "Locked corrupt env dir must not be deleted when lock acquisition times out")

        with mock.patch("core.packaging.env.pool.FileLock.acquire", side_effect=YscbError(ErrorCode.ACCESS_DENIED, "denied")):
            expect_yscb_code(
                lambda: pool._evict_corrupt_target_dir(pool.venv_root, corrupt_dir, spec, dir_lock_held=False),
                ErrorCode.ACCESS_DENIED,
            )

    @requires(TestRequirement.SYMLINK)
    def test_env_gc_and_site_packages_symlink_guards(self) -> None:
        ws = self.temp_dir / "env_sym_guard_ws"
        yscb_root = HostPath(ws / ".yscb")
        cache_dir = HostPath(yscb_root.path / ".cache")
        env_pool = ImmutableVenvPool(yscb_root=yscb_root, cache_dir=cache_dir)

        ext_dir = ws / "ext_protected_dir"
        ext_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(ext_dir, stat.S_IREAD | stat.S_IXUSR)
        try:
            ext_dir_mode = stat.S_IMODE(os.lstat(ext_dir).st_mode)
            stale_stage = yscb_root.path / ".venv" / ".staging_dead_999999_1"
            stale_stage.mkdir(parents=True, exist_ok=True)
            os.symlink(ext_dir, stale_stage / "linked_dir")
            _ = EnvGarbageCollector(env_pool).collect(())
            check(
                stat.S_IMODE(os.lstat(ext_dir).st_mode) == ext_dir_mode,
                "EnvGarbageCollector must never chmod external directory through symlink",
            )
        finally:
            os.chmod(ext_dir, stat.S_IWRITE | stat.S_IREAD | stat.S_IXUSR)

        sp_spec = ImmutableVenvPool.compute_env_spec("sp_guard", {"demo-lib": ">=1.0.0"})
        sp_env_dir = env_pool.get_env_dir(sp_spec)
        sp_env_dir.path.mkdir(parents=True, exist_ok=True)
        ext_sp_target = ws / "outside_site_packages"
        ext_sp_target.mkdir(parents=True, exist_ok=True)
        sym_lib = sp_env_dir.path / "lib"
        os.symlink(ext_sp_target, sym_lib, target_is_directory=True)
        try:
            expect_yscb_code(
                lambda: env_pool.get_site_packages_dirs(sp_spec),
                ErrorCode.SECURITY_GATED,
            )
        finally:
            unlink_dir_symlink(sym_lib)
