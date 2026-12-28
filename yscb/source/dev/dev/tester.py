"""Dev 2.0 四階段兩段式平行／串行測試調度引擎（純 SDK 邊界；僅對平行調度器宣告 FORBIDDEN_UNMANAGED_THREAD 豁免）。

職責邊界：
- Stage 1：自動呼叫 `dev build`（除非 `--no-build`）並透過 `sandbox_provisioner` 建置單模組閉包模板。
- Stage 2：派發隔離 Discovery 子行程解析三軸元資料與分派單元（`--list` 立即回傳）。
- Stage 3：Parallel Phase（`ThreadPoolExecutor` + `ctx.run_process`，條件複製模板沙盒）->
  Serial Phase（`Stress`/`Performance`/`Manual`/`@non_parallelizable`/獨佔能力）。
- Stage 4：完整日誌落檔至 `cache://dev/test-logs/<target>_latest.log`、滾動沙盒清理、
  反零執行假綠守門與 `--perf` 0-skip 守門。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
import sys
import time
from typing import Final, Mapping, Optional, Sequence
import uuid

from core.surface.sdk import ErrorCode, HostPath, ProgressEvent, TaskContext, YscbError
from core.surface.sdk.advanced import JsonValue, ModuleId

from ._prof import prof_scope

from .builder import _build_single_module
from .checker import _LazyPyAuditDiskCache, validate_check_config
from .discovery import discover_source_modules
from .models import (
    CheckConfig,
    CheckFinding,
    DevConfig,
    ModuleTestReport,
    TestCaseRecord,
    TestConfig,
    TestModuleInput,
    TestModuleOutput,
)
from .sandbox_provisioner import (
    SANDBOX_BASE_URI,
    TemplateProvisionResult,
    cleanup_single_run_sandbox,
    clone_template_for_worker,
    delete_sandbox_tree,
    find_latest_build_archive,
    provision_module_template,
    prune_sandbox_history,
)
from .testing.filter_expr import compile_filter_expr

TEST_LOGS_BASE_URI: Final[str] = "cache://dev/test-logs"
_WORKER_CONTEXT_ENV_KEY: Final[str] = "YSCB_DEV_TEST_WORKER_CONTEXT_FILE"
_DISABLED_TIMEOUT_SEC: Final[float] = 86400.0
_DISCOVERY_TIMEOUT_SEC: Final[float] = 60.0


@dataclass(frozen=True, slots=True)
class _PreparedUnit:
    index: int
    unit_id: str
    phase: str
    worker_sandbox_uri: Optional[str]
    unit_cfg_hp: HostPath
    unit_out_uri: str
    unit_out_hp: HostPath
    worker_ctx_hp: HostPath
    cwd_uri: str


@dataclass(frozen=True, slots=True)
class _UnitExecOutcome:
    prepared: _PreparedUnit
    ok: bool
    cases: tuple[TestCaseRecord, ...]
    log_blocks: tuple[str, ...]


def validate_test_config(cfg: TestConfig) -> TestConfig:
    """驗證 `config://dev` 之 `test` 組態區段，違規拋 `CONFIG_INVALID`。"""
    if isinstance(cfg.max_kept_sandboxes, bool) or cfg.max_kept_sandboxes < 1:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"dev.test.max_kept_sandboxes must be >= 1, got {cfg.max_kept_sandboxes!r}",
        )
    if (
        isinstance(cfg.default_timeout_sec, bool)
        or not math.isfinite(float(cfg.default_timeout_sec))
        or float(cfg.default_timeout_sec) < 0.0
    ):
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"dev.test.default_timeout_sec must be finite and >= 0, got {cfg.default_timeout_sec!r}",
        )
    if isinstance(cfg.default_jobs, bool) or cfg.default_jobs < 0:
        raise YscbError(
            ErrorCode.CONFIG_INVALID,
            f"dev.test.default_jobs must be >= 0, got {cfg.default_jobs!r}",
        )
    return cfg


def _resolve_selected_tracks(req: TestModuleInput) -> tuple[str, ...]:
    tracks: set[str] = set()
    if req.full:
        tracks.update(("Logical", "Contract", "E2E", "Stress"))
    if req.all_scopes:
        tracks.update(("Logical", "Contract", "E2E", "Stress", "Performance"))
    if req.e2e:
        tracks.add("E2E")
    if req.stress:
        tracks.add("Stress")
    if req.perf:
        tracks.add("Performance")
    if req.manual:
        tracks.add("Manual")
    if not tracks:
        tracks.update(("Logical", "Contract"))
    return tuple(sorted(tracks))


def _compute_effective_jobs(req: TestModuleInput, cfg: TestConfig) -> int:
    if req.sequential:
        return 1
    if req.jobs < 0:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"--jobs must be >= 0, got {req.jobs}")
    raw_jobs = req.jobs if req.jobs > 0 else cfg.default_jobs
    if raw_jobs > 0:
        return raw_jobs
    return min(max(1, os.cpu_count() or 4), 8)


def _compute_effective_timeout_sec(req: TestModuleInput, cfg: TestConfig) -> float:
    raw = float(cfg.default_timeout_sec) if req.timeout is None else float(req.timeout)
    if not math.isfinite(raw) or raw < 0.0:
        raise YscbError(ErrorCode.CODEC_VALIDATION_FAILED, f"--timeout must be finite and >= 0, got {req.timeout!r}")
    return _DISABLED_TIMEOUT_SEC if raw == 0.0 else raw


def _resolve_worker_paths(ctx: TaskContext) -> tuple[HostPath, HostPath]:
    """定位 `dev/testing/worker.py` 與 `dev` 根目錄實體路徑（優先已安裝 `module://dev`，退回 `module.source://dev`）。"""
    for base_uri in ("module://dev", "module.source://dev"):
        worker_uri = f"{base_uri}/dev/testing/worker.py"
        if ctx.vfs.exists(worker_uri):
            worker_hp = ctx.vfs.try_get_physical_path(worker_uri)
            root_hp = ctx.vfs.try_get_physical_path(base_uri)
            if worker_hp is not None and root_hp is not None:
                return (worker_hp, root_hp)
    raise YscbError(
        ErrorCode.BUSINESS_FAILURE,
        "Cannot locate dev/testing/worker.py under module://dev or module.source://dev.",
    )


def _build_worker_env(ctx_file_hp: Optional[HostPath], *, network_enabled: bool) -> dict[str, str]:
    # Why: Clear host workspace YSCB_LOCALE so isolated test sandboxes never inherit caller locale overrides.
    env: dict[str, str] = {"YSCB_TEST_SANDBOX": "1", "YSCB_LOCALE": ""}
    if not network_enabled:
        env["YSCB_OFFLINE"] = "1"
    if ctx_file_hp is not None:
        env[_WORKER_CONTEXT_ENV_KEY] = str(ctx_file_hp)
    return env


def _build_worker_argv(
    worker_hp: HostPath,
    mode_flag: str,
    cfg_hp: HostPath,
    out_hp: HostPath,
    *,
    python_exe: Optional[HostPath] = None,
) -> tuple[str, ...]:
    exe_str = str(python_exe) if python_exe is not None else sys.executable
    return (
        exe_str,
        "-X",
        "utf8",
        "-B",
        "-W",
        "error::ResourceWarning",
        str(worker_hp),
        mode_flag,
        "--config",
        str(cfg_hp),
        "--out",
        str(out_hp),
    )


def _new_run_id(mod_id: str) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{ts}_{mod_id}_{uuid.uuid4().hex[:8]}"


def _require_phys(ctx: TaskContext, uri: str) -> HostPath:
    hp = ctx.vfs.try_get_physical_path(uri)
    if hp is None:
        raise YscbError(ErrorCode.ACCESS_DENIED, f"URI '{uri}' does not resolve to a physical path.")
    return hp


def _parse_case_records(raw_cases: object) -> tuple[TestCaseRecord, ...]:
    if not isinstance(raw_cases, list):
        return ()
    out: list[TestCaseRecord] = []
    for item in raw_cases:
        if not isinstance(item, Mapping):
            continue
        raw_reqs = item.get("requirements")
        reqs = tuple(str(r) for r in raw_reqs) if isinstance(raw_reqs, list) else ()
        raw_dur = item.get("duration_ms", 0.0)
        dur = float(raw_dur) if isinstance(raw_dur, (int, float)) and not isinstance(raw_dur, bool) else 0.0
        out.append(
            TestCaseRecord(
                node_id=str(item.get("node_id", "")),
                kind=str(item.get("kind", "Logical")),
                status=str(item.get("status", "listed")),
                duration_ms=dur,
                phase=str(item.get("phase", "parallel")),
                requirements=reqs,
                message=str(item.get("message", "")),
                traceback=str(item.get("traceback", "")),
            )
        )
    return tuple(out)


def _execute_prepared_unit(
    ctx: TaskContext,
    worker_hp: HostPath,
    unit: _PreparedUnit,
    *,
    timeout_sec: float,
    network_enabled: bool,
    python_exe: Optional[HostPath] = None,
) -> _UnitExecOutcome:
    argv = _build_worker_argv(worker_hp, "--run-unit", unit.unit_cfg_hp, unit.unit_out_hp, python_exe=python_exe)
    env = _build_worker_env(unit.worker_ctx_hp, network_enabled=network_enabled)
    proc = ctx.run_process(argv, cwd=unit.cwd_uri, env=env, timeout_sec=timeout_sec)

    logs: list[str] = [f"=== UNIT {unit.unit_id} ({unit.phase}, rc={proc.returncode}, {proc.duration_ms:.1f}ms) ==="]
    if proc.stdout.strip():
        logs.append(f"[worker stdout]\n{proc.stdout.rstrip()}")
    if proc.stderr.strip():
        logs.append(f"[worker stderr]\n{proc.stderr.rstrip()}")

    if proc.timed_out:
        err = f"Worker unit '{unit.unit_id}' timed out after {timeout_sec:.1f}s (process tree terminated)."
        rec = TestCaseRecord(
            node_id=unit.unit_id,
            kind="Worker",
            status="error",
            duration_ms=proc.duration_ms,
            phase=unit.phase,
            message=err,
            traceback=proc.stderr.strip(),
        )
        return _UnitExecOutcome(prepared=unit, ok=False, cases=(rec,), log_blocks=tuple(logs))

    if not ctx.vfs.exists(unit.unit_out_uri):
        err = f"Worker unit '{unit.unit_id}' exited with rc={proc.returncode} without writing result JSON."
        rec = TestCaseRecord(
            node_id=unit.unit_id,
            kind="Worker",
            status="error",
            duration_ms=proc.duration_ms,
            phase=unit.phase,
            message=err,
            traceback=(proc.stderr.strip() or proc.stdout.strip()),
        )
        return _UnitExecOutcome(prepared=unit, ok=False, cases=(rec,), log_blocks=tuple(logs))

    try:
        raw_doc = json.loads(ctx.vfs.read_text(unit.unit_out_uri))
    except (ValueError, YscbError) as exc:
        err = f"Worker unit '{unit.unit_id}' produced unreadable result JSON: {exc}"
        rec = TestCaseRecord(
            node_id=unit.unit_id,
            kind="Worker",
            status="error",
            duration_ms=proc.duration_ms,
            phase=unit.phase,
            message=err,
        )
        return _UnitExecOutcome(prepared=unit, ok=False, cases=(rec,), log_blocks=tuple(logs))

    if not isinstance(raw_doc, dict):
        err = f"Worker unit '{unit.unit_id}' result root is not a JSON object."
        rec = TestCaseRecord(
            node_id=unit.unit_id,
            kind="Worker",
            status="error",
            duration_ms=proc.duration_ms,
            phase=unit.phase,
            message=err,
        )
        return _UnitExecOutcome(prepared=unit, ok=False, cases=(rec,), log_blocks=tuple(logs))

    unit_err = str(raw_doc.get("unit_error", "")).strip()
    if unit_err:
        tb_txt = str(raw_doc.get("unit_traceback", "")).strip()
        rec = TestCaseRecord(
            node_id=unit.unit_id,
            kind="Worker",
            status="error",
            duration_ms=proc.duration_ms,
            phase=unit.phase,
            message=unit_err,
            traceback=tb_txt,
        )
        logs.append(f"[unit_error] {unit_err}\n{tb_txt}")
        return _UnitExecOutcome(prepared=unit, ok=False, cases=(rec,), log_blocks=tuple(logs))

    cases = _parse_case_records(raw_doc.get("cases"))
    raw_cases_list = raw_doc.get("cases")
    if isinstance(raw_cases_list, list):
        for c_item in raw_cases_list:
            if not isinstance(c_item, Mapping):
                continue
            cid = str(c_item.get("node_id", ""))
            cst = str(c_item.get("status", ""))
            cmsg = str(c_item.get("message", ""))
            logs.append(f"  [{cst.upper()}] {cid} ({c_item.get('duration_ms', 0.0)}ms) {cmsg}".rstrip())
            c_out = str(c_item.get("stdout", "")).strip()
            c_err = str(c_item.get("stderr", "")).strip()
            c_tb = str(c_item.get("traceback", "")).strip()
            if c_out:
                logs.append(f"    stdout: {c_out}")
            if c_err:
                logs.append(f"    stderr: {c_err}")
            if c_tb:
                logs.append(f"    traceback:\n{c_tb}")

    unit_ok = (proc.returncode == 0) and bool(raw_doc.get("ok", False))
    final_cases = list(cases)
    if not unit_ok and (proc.returncode != 0 or not any(c.status in ("failed", "error") for c in final_cases)):
        err_msg = (
            f"Worker unit '{unit.unit_id}' exited with non-zero rc={proc.returncode} after writing results."
            if proc.returncode != 0
            else f"Worker unit '{unit.unit_id}' reported ok=False without failing case records."
        )
        tb_tail = proc.stderr.strip() or proc.stdout.strip()
        final_cases.append(
            TestCaseRecord(
                node_id=f"{unit.unit_id}::<worker>",
                kind="Worker",
                status="error",
                duration_ms=proc.duration_ms,
                phase=unit.phase,
                message=err_msg,
                traceback=tb_tail,
            )
        )
        logs.append(f"[worker_error] {err_msg}")
    return _UnitExecOutcome(prepared=unit, ok=unit_ok, cases=tuple(final_cases), log_blocks=tuple(logs))


def _prepare_execution_units(
    ctx: TaskContext,
    tpl: TemplateProvisionResult,
    dev_root_hp: HostPath,
    tests_dir_str: str,
    raw_units: Sequence[Mapping[str, object]],
    *,
    keep_sandbox: bool,
    network_enabled: bool,
    eff_jobs: int = 1,
) -> tuple[list[_PreparedUnit], list[_PreparedUnit]]:
    meta_uri = f"{tpl.run_root_uri}/_meta"
    temp_root_uri = f"{tpl.run_root_uri}/_tmp"
    clean_room_uri = f"{tpl.run_root_uri}/_clean_room"
    ctx.vfs.mkdir(meta_uri, parents=True)
    ctx.vfs.mkdir(temp_root_uri, parents=True)
    ctx.vfs.mkdir(clean_room_uri, parents=True)
    temp_root_hp = _require_phys(ctx, temp_root_uri)
    clean_room_hp = _require_phys(ctx, clean_room_uri)

    clone_targets: list[tuple[int, str]] = [
        (idx, f"{tpl.run_root_uri}/w{idx}_{tpl.module_id}")
        for idx, raw_u in enumerate(raw_units)
        if bool(raw_u.get("needs_workspace_sandbox", False))
    ]
    cloned_hps: dict[int, HostPath] = {}
    if clone_targets:
        if eff_jobs > 1 and len(clone_targets) > 1:
            with ThreadPoolExecutor(max_workers=min(eff_jobs, len(clone_targets))) as pool:
                fut_map = {
                    idx: pool.submit(
                        clone_template_for_worker,
                        ctx,
                        tpl.template_uri,
                        w_uri,
                        tier1_venv_specs=tpl.tier1_venv_specs,
                    )
                    for idx, w_uri in clone_targets
                }
                for idx, fut in fut_map.items():
                    cloned_hps[idx] = fut.result()
        else:
            for idx, w_uri in clone_targets:
                cloned_hps[idx] = clone_template_for_worker(
                    ctx,
                    tpl.template_uri,
                    w_uri,
                    tier1_venv_specs=tpl.tier1_venv_specs,
                )

    par_units: list[_PreparedUnit] = []
    ser_units: list[_PreparedUnit] = []
    for idx, raw_u in enumerate(raw_units):
        unit_id = str(raw_u.get("unit_id", f"unit_{idx}"))
        phase = str(raw_u.get("phase", "parallel"))
        needs_ws = bool(raw_u.get("needs_workspace_sandbox", False))

        worker_sb_uri: Optional[str] = None
        worker_sb_hp_str: Optional[str] = None
        mods_dir_str = str(tpl.modules_host_path)
        cwd_uri = temp_root_uri
        if needs_ws:
            worker_sb_uri = f"{tpl.run_root_uri}/w{idx}_{tpl.module_id}"
            ws_hp = cloned_hps[idx]
            worker_sb_hp_str = str(ws_hp)
            mods_dir_str = str(_require_phys(ctx, f"{worker_sb_uri}/host/.yscb/.modules"))
            cwd_uri = f"{worker_sb_uri}/project"

        ctx_uri = f"{meta_uri}/unit_{idx}_ctx.json"
        ctx_payload: dict[str, JsonValue] = {
            "token": uuid.uuid4().hex,
            "target_module": tpl.module_id,
            "run_id": tpl.run_id,
            "temp_root": str(temp_root_hp),
            "template_dir": str(tpl.template_host_path),
            "worker_sandbox_dir": worker_sb_hp_str,
            "clean_room_root": str(clean_room_hp),
            "launcher_script": str(tpl.launcher_host_path) if tpl.launcher_host_path is not None else None,
            "built_archives": {tpl.module_id: str(tpl.archive_host_path)},
            "keep_sandbox": keep_sandbox,
            "network_enabled": network_enabled,
            "dev_root": str(dev_root_hp),
            "host_python": sys.executable,
            "tier1_env_ready": bool(tpl.tier1_python_host_path is not None or tpl.tier1_venv_specs),
        }
        ctx.vfs.write_json(ctx_uri, ctx_payload)
        ctx_hp = _require_phys(ctx, ctx_uri)

        cfg_uri = f"{meta_uri}/unit_{idx}_cfg.json"
        out_uri = f"{meta_uri}/unit_{idx}_out.json"
        unit_cfg: dict[str, JsonValue] = {
            "dev_root": str(dev_root_hp),
            "target_module": tpl.module_id,
            "sandbox_modules_dir": mods_dir_str,
            "tests_dir": tests_dir_str,
            "file_path": str(raw_u.get("file_path", "")),
            "cases": raw_u.get("cases", []) if isinstance(raw_u.get("cases"), list) else [],  # JSON list from discovery
        }
        ctx.vfs.write_json(cfg_uri, unit_cfg)
        prep = _PreparedUnit(
            index=idx,
            unit_id=unit_id,
            phase=phase,
            worker_sandbox_uri=worker_sb_uri,
            unit_cfg_hp=_require_phys(ctx, cfg_uri),
            unit_out_uri=out_uri,
            unit_out_hp=_require_phys(ctx, out_uri),
            worker_ctx_hp=ctx_hp,
            cwd_uri=cwd_uri,
        )
        if phase == "serial":
            ser_units.append(prep)
        else:
            par_units.append(prep)
    return (par_units, ser_units)


def _run_single_module_tests(
    ctx: TaskContext,
    mod_id: str,
    req: TestModuleInput,
    *,
    worker_hp: HostPath,
    dev_root_hp: HostPath,
    sibling_modules: frozenset[str],
    check_cfg: Optional[CheckConfig],
    selected_tracks: tuple[str, ...],
    eff_jobs: int,
    eff_timeout_sec: float,
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]] = None,
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]] = None,
    lazy_disk_cache: Optional[_LazyPyAuditDiskCache] = None,
) -> tuple[ModuleTestReport, str, list[str], list[str]]:
    """執行單一模組完整四階段測試流程，回傳 `(report, run_id, passed_worker_uris, failed_worker_uris)`。"""
    t0 = time.monotonic()
    run_id = _new_run_id(mod_id)

    if req.no_build:
        archive_uri = find_latest_build_archive(ctx, mod_id)
    else:
        ctx.report_progress(
            ProgressEvent(phase="build", completed=0, total=0, message=f"{mod_id}: building archive")
        )
        built = _build_single_module(
            ctx,
            mod_id,
            clean=True,
            run_check=not req.no_check,
            sibling_modules=sibling_modules,
            check_config=check_cfg,
            py_audit_cache=py_audit_cache,
            py_stat_memo=py_stat_memo,
            lazy_disk_cache=lazy_disk_cache,
        )
        archive_uri = built.archive_uri
    run_root_uri = f"{SANDBOX_BASE_URI}/{run_id}"
    try:
        return _execute_module_stages(
            ctx,
            mod_id,
            run_id,
            archive_uri,
            req,
            t0=t0,
            worker_hp=worker_hp,
            dev_root_hp=dev_root_hp,
            selected_tracks=selected_tracks,
            eff_jobs=eff_jobs,
            eff_timeout_sec=eff_timeout_sec,
        )
    except BaseException:
        if not req.keep_sandbox:
            delete_sandbox_tree(ctx, run_root_uri)
        raise


def _run_discovery_stage(
    ctx: TaskContext,
    tpl: TemplateProvisionResult,
    req: TestModuleInput,
    *,
    worker_hp: HostPath,
    dev_root_hp: HostPath,
    selected_tracks: tuple[str, ...],
) -> tuple[str, Optional[dict[str, object]], str]:
    """於隔離子行程執行測試探索，回傳 `(tests_dir_str, disc_doc_or_none, error_msg)`。"""
    meta_uri = f"{tpl.run_root_uri}/_meta"
    ctx.vfs.mkdir(meta_uri, parents=True)
    tests_src_uri = f"module.source://{tpl.module_id}/tests"
    tests_dir_str = ""
    if ctx.vfs.exists(tests_src_uri) and ctx.vfs.stat(tests_src_uri).is_dir:
        tests_hp = ctx.vfs.try_get_physical_path(tests_src_uri)
        if tests_hp is not None:
            tests_dir_str = str(tests_hp)

    disc_cfg_uri = f"{meta_uri}/discover_cfg.json"
    disc_out_uri = f"{meta_uri}/discover_out.json"
    disc_cfg: dict[str, JsonValue] = {
        "dev_root": str(dev_root_hp),
        "target_module": tpl.module_id,
        "sandbox_modules_dir": str(tpl.modules_host_path),
        "tests_dir": tests_dir_str,
        "selected_tracks": list(selected_tracks),
        "filter_expr": req.filter,
        "include_contract": not req.no_contract,
    }
    ctx.vfs.write_json(disc_cfg_uri, disc_cfg)
    disc_proc = ctx.run_process(
        _build_worker_argv(
            worker_hp,
            "--discover",
            _require_phys(ctx, disc_cfg_uri),
            _require_phys(ctx, disc_out_uri),
            python_exe=tpl.tier1_python_host_path,
        ),
        cwd=f"{tpl.template_uri}/project",
        env=_build_worker_env(None, network_enabled=req.network),
        timeout_sec=_DISCOVERY_TIMEOUT_SEC,
    )
    if disc_proc.timed_out or disc_proc.returncode != 0 or not ctx.vfs.exists(disc_out_uri):
        err_msg = (
            f"Test discovery failed for '{tpl.module_id}' (rc={disc_proc.returncode}, timed_out={disc_proc.timed_out}): "
            f"{(disc_proc.stderr.strip() or disc_proc.stdout.strip())[:400]}"
        )
        return (tests_dir_str, None, err_msg)
    try:
        disc_doc = json.loads(ctx.vfs.read_text(disc_out_uri))
    except (ValueError, YscbError) as exc:
        return (tests_dir_str, None, f"Test discovery produced unreadable JSON for '{tpl.module_id}': {exc}")
    if not isinstance(disc_doc, dict):
        return (tests_dir_str, None, f"Test discovery JSON root is not an object for '{tpl.module_id}'.")
    return (tests_dir_str, disc_doc, "")


def _unit_label(unit_id: str) -> str:
    return unit_id.rsplit("::", 1)[0] if "::" in unit_id else unit_id


def _run_execution_phases(
    ctx: TaskContext,
    mod_id: str,
    worker_hp: HostPath,
    par_units: Sequence[_PreparedUnit],
    ser_units: Sequence[_PreparedUnit],
    *,
    eff_jobs: int,
    eff_timeout_sec: float,
    network_enabled: bool,
    python_exe: Optional[HostPath] = None,
) -> list[_UnitExecOutcome]:
    """依序執行 Parallel Phase 與 Serial Phase 測試單元並收集全部結構化結果。"""
    total_units = len(par_units) + len(ser_units)
    completed_units = 0
    passed_cases = 0
    failed_cases = 0

    def _report_unit_done(outcome: _UnitExecOutcome) -> None:
        nonlocal completed_units, passed_cases, failed_cases
        completed_units += 1
        passed_cases += sum(1 for c in outcome.cases if c.status == "passed")
        failed_cases += sum(1 for c in outcome.cases if c.status in ("failed", "error"))
        rel_label = _unit_label(outcome.prepared.unit_id)
        ctx.report_progress(
            ProgressEvent(
                phase="test",
                completed=completed_units,
                total=total_units,
                message=f"{mod_id}: {rel_label} (passed={passed_cases}, failed={failed_cases})",
            )
        )

    outcomes: list[_UnitExecOutcome] = []
    if par_units:
        with prof_scope(ctx, "Dev/TestParallelPhase"):
            ctx.report_progress(
                ProgressEvent(
                    phase="test",
                    completed=completed_units,
                    total=total_units,
                    message=f"{mod_id}: running {len(par_units)} parallel unit(s)",
                )
            )
            if eff_jobs <= 1 or len(par_units) <= 1:
                for pu in par_units:
                    res = _execute_prepared_unit(
                        ctx,
                        worker_hp,
                        pu,
                        timeout_sec=eff_timeout_sec,
                        network_enabled=network_enabled,
                        python_exe=python_exe,
                    )
                    outcomes.append(res)
                    _report_unit_done(res)
            else:
                par_by_idx: dict[int, _UnitExecOutcome] = {}
                with ThreadPoolExecutor(max_workers=min(eff_jobs, len(par_units))) as pool:
                    fut_to_idx = {
                        pool.submit(
                            _execute_prepared_unit,
                            ctx,
                            worker_hp,
                            pu,
                            timeout_sec=eff_timeout_sec,
                            network_enabled=network_enabled,
                            python_exe=python_exe,
                        ): pu.index
                        for pu in par_units
                    }
                    for fut in as_completed(fut_to_idx):
                        res = fut.result()
                        par_by_idx[fut_to_idx[fut]] = res
                        _report_unit_done(res)
                for pu in par_units:
                    outcomes.append(par_by_idx[pu.index])
    if ser_units:
        with prof_scope(ctx, "Dev/TestSerialPhase"):
            for su in ser_units:
                ctx.report_progress(
                    ProgressEvent(
                        phase="test",
                        completed=completed_units,
                        total=total_units,
                        message=f"{mod_id}: running {_unit_label(su.unit_id)} (passed={passed_cases}, failed={failed_cases})",
                    )
                )
                res = _execute_prepared_unit(
                    ctx,
                    worker_hp,
                    su,
                    timeout_sec=eff_timeout_sec,
                    network_enabled=network_enabled,
                    python_exe=python_exe,
                )
                outcomes.append(res)
                _report_unit_done(res)
    return outcomes


def _finalize_module_report(
    ctx: TaskContext,
    tpl: TemplateProvisionResult,
    req: TestModuleInput,
    disc_errors: object,
    outcomes: Sequence[_UnitExecOutcome],
    *,
    t0: float,
    selected_tracks: tuple[str, ...],
) -> tuple[ModuleTestReport, str, list[str], list[str]]:
    """彙總單模組結果、落檔完整執行日誌並執行反零執行假綠與 `--perf` 0-skip 守門。"""
    all_cases: list[TestCaseRecord] = []
    log_sections: list[str] = [
        f"YS-Codebase dev test log | module={tpl.module_id} | run_id={tpl.run_id} | tracks={','.join(selected_tracks)}",
    ]
    passed_w: list[str] = []
    failed_w: list[str] = []

    if isinstance(disc_errors, list):
        for de in disc_errors:
            if not isinstance(de, Mapping):
                continue
            d_file = str(de.get("file", "unknown"))
            d_err = str(de.get("error", "Discovery error"))
            d_tb = str(de.get("traceback", ""))
            all_cases.append(
                TestCaseRecord(node_id=f"{d_file}::<discovery>", kind="Discovery", status="error", message=d_err, traceback=d_tb)
            )
            log_sections.append(f"[DISCOVERY ERROR] {d_file}: {d_err}\n{d_tb}")

    for out in outcomes:
        all_cases.extend(out.cases)
        log_sections.extend(out.log_blocks)
        sb_u = out.prepared.worker_sandbox_uri
        if sb_u is not None:
            if out.ok:
                passed_w.append(sb_u)
            else:
                failed_w.append(sb_u)

    passed_n = sum(1 for c in all_cases if c.status == "passed")
    failed_n = sum(1 for c in all_cases if c.status == "failed")
    errors_n = sum(1 for c in all_cases if c.status == "error")
    skipped_n = sum(1 for c in all_cases if c.status == "skipped")
    executed_n = passed_n + failed_n + errors_n

    gate_error = ""
    if executed_n == 0 and not req.allow_empty:
        gate_error = (
            f"Zero test cases executed for '{tpl.module_id}' (tracks={','.join(selected_tracks)}, skipped={skipped_n}). "
            "Pass --allow-empty to permit empty runs."
        )
    elif req.perf and skipped_n > 0:
        gate_error = f"Performance track (--perf) forbids skipped tests for '{tpl.module_id}' (skipped={skipped_n})."

    mod_ok = (failed_n == 0) and (errors_n == 0) and all(o.ok for o in outcomes) and (not gate_error)
    if not mod_ok and not failed_w:
        failed_w.append(tpl.run_root_uri)

    ctx.vfs.mkdir(TEST_LOGS_BASE_URI, parents=True)
    log_uri = f"{TEST_LOGS_BASE_URI}/{tpl.module_id}_latest.log"
    if gate_error:
        log_sections.append(f"[GATE ERROR] {gate_error}")
    ctx.vfs.write_text(log_uri, "\n".join(log_sections) + "\n")

    dur_ms = round((time.monotonic() - t0) * 1000.0, 3)
    rep = ModuleTestReport(
        module_id=tpl.module_id,
        ok=mod_ok,
        passed=passed_n,
        failed=failed_n,
        errors=errors_n,
        skipped=skipped_n,
        duration_ms=dur_ms,
        log_uri=log_uri,
        error=gate_error,
        cases=tuple(all_cases),
    )
    return (rep, tpl.run_id, passed_w, failed_w)


def _execute_module_stages(
    ctx: TaskContext,
    mod_id: str,
    run_id: str,
    archive_uri: str,
    req: TestModuleInput,
    *,
    t0: float,
    worker_hp: HostPath,
    dev_root_hp: HostPath,
    selected_tracks: tuple[str, ...],
    eff_jobs: int,
    eff_timeout_sec: float,
) -> tuple[ModuleTestReport, str, list[str], list[str]]:
    ctx.report_progress(
        ProgressEvent(phase="sandbox", completed=0, total=0, message=f"{mod_id}: provisioning sandbox")
    )
    with prof_scope(ctx, "Dev/TestProvisionTemplate"):
        tpl = provision_module_template(ctx, run_id, mod_id, archive_uri)
    ctx.report_progress(
        ProgressEvent(phase="discover", completed=0, total=0, message=f"{mod_id}: discovering test cases")
    )
    with prof_scope(ctx, "Dev/TestDiscover"):
        tests_dir_str, disc_doc, disc_err = _run_discovery_stage(
            ctx,
            tpl,
            req,
            worker_hp=worker_hp,
            dev_root_hp=dev_root_hp,
            selected_tracks=selected_tracks,
        )
    if disc_doc is None:
        dur_ms = round((time.monotonic() - t0) * 1000.0, 3)
        rep = ModuleTestReport(module_id=mod_id, ok=False, errors=1, duration_ms=dur_ms, error=disc_err)
        return (rep, run_id, [], [tpl.run_root_uri])

    disc_errors = disc_doc.get("discovery_errors", [])
    listed_recs = _parse_case_records(disc_doc.get("listed_cases", []))
    if req.list_only:
        dur_ms = round((time.monotonic() - t0) * 1000.0, 3)
        first_err = ""
        if isinstance(disc_errors, list) and disc_errors:
            first_e = disc_errors[0]
            first_err = (
                f"Discovery error in {first_e.get('file', '?')}: {first_e.get('error', '')}"
                if isinstance(first_e, Mapping)
                else str(first_e)
            )
        rep = ModuleTestReport(
            module_id=mod_id,
            ok=(len(disc_errors) == 0),
            listed=len(listed_recs),
            duration_ms=dur_ms,
            error=first_err,
            cases=listed_recs,
        )
        return (rep, run_id, [], [])

    raw_units_obj = disc_doc.get("units", [])
    raw_units = [u for u in raw_units_obj if isinstance(u, Mapping)] if isinstance(raw_units_obj, list) else []
    with prof_scope(ctx, "Dev/TestPrepareUnits"):
        par_units, ser_units = _prepare_execution_units(
            ctx,
            tpl,
            dev_root_hp,
            tests_dir_str,
            raw_units,
            keep_sandbox=req.keep_sandbox,
            network_enabled=req.network,
            eff_jobs=eff_jobs,
        )
    outcomes = _run_execution_phases(
        ctx,
        mod_id,
        worker_hp,
        par_units,
        ser_units,
        eff_jobs=eff_jobs,
        eff_timeout_sec=eff_timeout_sec,
        network_enabled=req.network,
        python_exe=tpl.tier1_python_host_path,
    )
    total_units = len(par_units) + len(ser_units)
    ctx.report_progress(
        ProgressEvent(
            phase="finalize",
            completed=total_units,
            total=total_units,
            message=f"{mod_id}: writing test report",
        )
    )
    with prof_scope(ctx, "Dev/TestFinalizeReport"):
        return _finalize_module_report(
            ctx,
            tpl,
            req,
            disc_errors,
            outcomes,
            t0=t0,
            selected_tracks=selected_tracks,
        )


def run_tests(
    ctx: TaskContext,
    req: TestModuleInput,
    *,
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]] = None,
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]] = None,
) -> TestModuleOutput:
    """入 TaskContext 與 TestModuleInput -> 執行單一或全量模組測試 -> 回 TestModuleOutput。"""
    clean_name = req.name.strip() if isinstance(req.name, str) else ""
    if bool(clean_name) == bool(req.all):
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            "Specify either a module name or --all, but not both.",
            remediation="Run 'yscb dev test <module>' or 'yscb dev test --all'.",
        )
    try:
        compile_filter_expr(req.filter)
    except ValueError as exc:
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"Invalid -k filter expression {req.filter!r}: {exc}",
            remediation="Use terms with 'and', 'or', 'not', and parentheses, e.g. -k '(foo or bar) and not slow'.",
        ) from exc
    dev_cfg = ctx.load_config(DevConfig)
    check_cfg = dev_cfg.check
    if not req.no_build and not req.no_check:
        _ = validate_check_config(check_cfg)
    test_cfg = validate_test_config(dev_cfg.test)

    selected_tracks = _resolve_selected_tracks(req)
    eff_jobs = _compute_effective_jobs(req, test_cfg)
    eff_timeout_sec = _compute_effective_timeout_sec(req, test_cfg)
    worker_hp, dev_root_hp = _resolve_worker_paths(ctx)

    discovered = discover_source_modules(ctx)
    sibling_set = frozenset(discovered)
    if req.all:
        if not discovered:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                "No testable modules (containing manifest.json) found under module.source://.",
            )
        targets = discovered
    else:
        try:
            mid = ModuleId(clean_name)
        except ValueError as exc:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Invalid module name '{clean_name}': {exc}",
            ) from exc
        targets = (mid.value,)

    raw_results: list[tuple[ModuleTestReport, str, list[str], list[str]]] = []
    shared_lazy_disk = (
        _LazyPyAuditDiskCache()
        if (not req.no_build and not req.no_check and py_audit_cache is not None)
        else None
    )
    try:
        for mod_id in targets:
            try:
                raw_results.append(
                    _run_single_module_tests(
                        ctx,
                        mod_id,
                        req,
                        worker_hp=worker_hp,
                        dev_root_hp=dev_root_hp,
                        sibling_modules=sibling_set,
                        check_cfg=check_cfg,
                        selected_tracks=selected_tracks,
                        eff_jobs=eff_jobs,
                        eff_timeout_sec=eff_timeout_sec,
                        py_audit_cache=py_audit_cache,
                        py_stat_memo=py_stat_memo,
                        lazy_disk_cache=shared_lazy_disk,
                    )
                )
            except YscbError as exc:
                if not req.all:
                    raise
                raw_results.append(
                    (ModuleTestReport(module_id=mod_id, ok=False, errors=1, error=exc.detail.message), "", [], [])
                )
    finally:
        if shared_lazy_disk is not None:
            shared_lazy_disk.flush(ctx)

    all_passed = bool(raw_results) and all(item[0].ok for item in raw_results)
    flush_history = req.all and all_passed and (not req.list_only) and (not req.keep_sandbox)
    keep_eff = req.keep_sandbox and (not req.list_only)

    # 先逐模組清理通過沙盒與模板，再統一執行一次全域滾動修剪，避免未清之通過沙盒誤擠出本次失敗沙盒
    staged_kept: list[tuple[ModuleTestReport, tuple[str, ...]]] = []
    with prof_scope(ctx, "Dev/TestCleanupSandboxes"):
        for rep, run_id, passed_w, failed_w in raw_results:
            if not run_id:
                staged_kept.append((rep, ()))
                continue
            kept = cleanup_single_run_sandbox(
                ctx,
                run_id,
                passed_worker_uris=passed_w,
                failed_worker_uris=failed_w,
                keep_all=keep_eff,
            )
            staged_kept.append((rep, kept))

        prune_sandbox_history(
            ctx,
            max_kept_sandboxes=test_cfg.max_kept_sandboxes,
            flush_all_history=flush_history,
            keep_all=keep_eff,
        )

    final_reports: list[ModuleTestReport] = []
    for rep, kept in staged_kept:
        live_kept = tuple(u for u in kept if ctx.vfs.exists(u))
        final_reports.append(
            ModuleTestReport(
                module_id=rep.module_id,
                ok=rep.ok,
                passed=rep.passed,
                failed=rep.failed,
                errors=rep.errors,
                skipped=rep.skipped,
                listed=rep.listed,
                duration_ms=rep.duration_ms,
                log_uri=rep.log_uri,
                kept_sandboxes=live_kept,
                error=rep.error,
                cases=rep.cases,
            )
        )

    return TestModuleOutput(
        reports=tuple(final_reports),
        list_only=req.list_only,
        verbose=req.verbose,
        max_failures=req.max_failures,
    )
