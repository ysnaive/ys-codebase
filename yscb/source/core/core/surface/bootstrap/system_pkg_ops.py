"""職責：套件交易編排閉環、線上Daemon靜默喚醒、DaemonTaskGroup與PackageTaskGroup。
信任：嚴格校驗套件規格、CLI來源路徑與控制面變異權限。
並發與I/O：遵守installer->tx_orchestrator->package_engine單向鎖序配靜默喚醒。
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Final, Mapping, Optional, Sequence

import core.execution.daemon as _daemon
from core.execution.rpc import (
    FrameKind,
    probe_daemon_endpoint,
    query_daemon_control,
    read_daemon_endpoint_file,
)
from core.execution.runtime import (
    CORE_MODULE_ID,
    DispatchMode,
    Empty,
    MODULE_INSTALLED_EVENT,
    MODULE_REMOVING_EVENT,
    ModuleLifecycleEventPayload,
    SecurityTier,
    SelfMutationScope,
    TaskContext,
    TaskOutcome,
    TaskRef,
    WORKSPACE_RELOADED_EVENT,
    is_active_cross_workspace_call,
    resolve_active_call_tree_id,
    resolve_active_caller_module,
    run_parallel_with_inherited_tls,
)
from core.filesystem.fs import (
    MAX_JSON_FILE_BYTES,
    assert_no_symlink_raw_path,
    is_symlink_or_reparse,
    read_json_dict,
    read_nofollow_regular_bytes,
    silent_unlink_contained,
    try_resolve_contained_subpath,
)
from core.foundation import (
    CancellationToken,
    DataclassCodec,
    ErrorCode,
    HealthCheckInput,
    HealthCheckResult,
    HostPath,
    IS_WINDOWS,
    JsonObject,
    JsonValue,
    ModuleId,
    MutableJsonObject,
    ProgressEvent,
    SemVer4,
    SemanticUri,
    TaskId,
    YscbError,
    build_isolated_python_env,
    is_process_alive,
    require_pure_str,
    safe_exception_summary,
    strict_parse_json_object,
)
from core.metadata.config import parse_manifest_dict
from core.metadata.contributes import discover_installed_manifests_map
import core.packaging.env as _env
import core.packaging.installer as _installer
from core.surface.cli import CLI_DEFAULT_PROVIDER_URL, WorkspaceTasksIndexCache
from core.surface.sdk import (
    MigrationRequest,
    TaskGroup,
    task,
)
from core.surface.bootstrap.provider_adapter import (
    load_daemon_connection_config,
)
from core.surface.bootstrap.system_contracts import (
    SystemKernelPort,
    resolve_bound_kernel,
    SystemResultView,
    DoctorInput,
    DaemonStartInput,
    DaemonStopInput,
    DaemonReloadInput,
    PackageListInput,
    PackageInstallInput,
    PackageUpdateInput,
    PackageRestoreInput,
    PackageRemoveInput,
    PackagePurgeInput,
    PackageRollbackInput,
)
from core.surface.bootstrap.system_access import (
    build_validated_raw_cli_local_path,
    verify_control_plane_mutation_access,
)


def _parse_package_spec_str(raw: str, provider: Optional[str]) -> _installer.PackageRequest:
    """入規格->析版本build->回Request/拋錯"""
    clean = require_pure_str(raw, "package spec", non_empty=True).strip()
    is_build = False
    if "@" in clean:
        mod_part, ver_part = clean.split("@", 1)
        mid = ModuleId(mod_part.strip())
        v_clean = ver_part.strip()
        if not v_clean:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Missing version constraint after '@' in package spec: {raw!r}",
            )
        v_low = v_clean.lower()
        if v_low == "build":
            is_build = True
            ver_spec: Optional[str] = None
        else:
            if v_low.endswith(".build"):
                is_build = True
            ver_spec = f"=={v_clean}" if v_clean[0].isdigit() else v_clean
    else:
        mid = ModuleId(clean)
        ver_spec = None
    return _installer.PackageRequest(module_id=mid, version_spec=ver_spec, is_build=is_build, provider_override=provider)


def _normalize_cli_provider_override(
    kernel: SystemKernelPort,
    raw_provider: Optional[str],
    caller_cwd: HostPath,
) -> Optional[str]:
    """入k,來源->驗無symlink->回str/拋錯"""
    if raw_provider is None:
        return None
    clean = require_pure_str(raw_provider, "provider").strip()
    if not clean or "://" in clean:
        return clean if clean else None
    raw_abs = build_validated_raw_cli_local_path(clean, caller_cwd)
    assert_no_symlink_raw_path(raw_abs)
    resolved_hp = HostPath(raw_abs)
    cand = Path(clean)
    if cand.is_absolute() or caller_cwd == kernel.host_dir:
        return clean
    try:
        rel_inside = resolved_hp.path.relative_to(kernel.host_dir.path).as_posix()
        return f"./{rel_inside}" if rel_inside != "." else "./"
    except ValueError:
        return str(resolved_hp)


def _decorator_is_on_migrate(dec: ast.expr) -> bool:
    """入AST節點->判on_migrate->回bool"""
    target = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(target, ast.Name):
        return target.id == "on_migrate"
    if isinstance(target, ast.Attribute):
        return target.attr == "on_migrate"
    return False


def _module_declares_on_migrate(kernel: SystemKernelPort, module_id: ModuleId) -> bool:
    """入k,ModuleId->查索引掃AST->回bool"""
    target_tid = TaskId(f"{module_id.value}.yscb_on_migrate")
    yscb_root = kernel.yscb_root
    mod_dir = try_resolve_contained_subpath(yscb_root, ".modules", module_id.value)
    if mod_dir is None or not os.path.isdir(str(mod_dir)) or is_symlink_or_reparse(str(mod_dir)):
        return any(s.task_id == target_tid for s in kernel.list_route_specs())

    idx_hp = try_resolve_contained_subpath(mod_dir, "tasks.index.json")
    if idx_hp is not None and not is_symlink_or_reparse(str(idx_hp)):
        try:
            raw = read_nofollow_regular_bytes(str(idx_hp), max_bytes=MAX_JSON_FILE_BYTES)
        except OSError:
            raw = None
        if raw is not None:
            try:
                doc = strict_parse_json_object(raw.decode("utf-8"))
                tasks = doc.get("tasks")
                if doc.get("schema_version") == 2 and isinstance(tasks, list):
                    target_tid_str = target_tid.value
                    return any(isinstance(t, Mapping) and t.get("task_id") == target_tid_str for t in tasks)
            except (UnicodeDecodeError, ValueError, YscbError):
                pass

    entry_rel = "module_entry.py"
    mf_hp = try_resolve_contained_subpath(mod_dir, "manifest.json")
    if mf_hp is not None and not is_symlink_or_reparse(str(mf_hp)):
        try:
            raw_mf = read_nofollow_regular_bytes(str(mf_hp), max_bytes=MAX_JSON_FILE_BYTES)
        except OSError:
            raw_mf = None
        if raw_mf is not None:
            try:
                mf_doc = strict_parse_json_object(raw_mf.decode("utf-8"))
                mf = parse_manifest_dict(mf_doc)
                entry_rel = mf.entry
            except (UnicodeDecodeError, ValueError, YscbError):
                entry_rel = "module_entry.py"

    cand_files: list[Path] = []
    seen_py_paths: set[str] = set()
    entry_parts = tuple(p for p in entry_rel.replace("\\", "/").split("/") if p)
    entry_hp = try_resolve_contained_subpath(mod_dir, *entry_parts) if entry_parts else None
    if entry_hp is not None and not is_symlink_or_reparse(str(entry_hp)):
        cand_files.append(entry_hp.path)
        seen_py_paths.add(entry_hp.comparison_key)

    dir_stack: list[Path] = [mod_dir.path]
    while dir_stack:
        cur_d = dir_stack.pop()
        if is_symlink_or_reparse(str(cur_d)):
            continue
        try:
            with os.scandir(str(cur_d)) as it_d:
                entries = sorted(it_d, key=lambda e: e.name)
        except OSError:
            continue
        for ent in entries:
            if ent.name.startswith(".") or ent.name == "__pycache__" or ent.is_symlink() or is_symlink_or_reparse(ent.path):
                continue
            try:
                if ent.is_dir(follow_symlinks=False):
                    dir_stack.append(Path(ent.path))
                elif ent.is_file(follow_symlinks=False) and ent.name.endswith(".py"):
                    ent_hp = HostPath(ent.path)
                    if ent_hp.comparison_key not in seen_py_paths:
                        seen_py_paths.add(ent_hp.comparison_key)
                        cand_files.append(ent_hp.path)
            except (OSError, ValueError):
                continue

    for py_p in cand_files:
        if is_symlink_or_reparse(str(py_p)):
            continue
        try:
            raw_py = read_nofollow_regular_bytes(str(py_p), max_bytes=4 * MAX_JSON_FILE_BYTES)
        except OSError:
            continue
        if raw_py is None:
            continue
        try:
            tree = ast.parse(raw_py.decode("utf-8"), filename=str(py_p))
        except (UnicodeDecodeError, SyntaxError, ValueError, RecursionError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if any(_decorator_is_on_migrate(d) for d in node.decorator_list):
                    return True
    return False


_CORE_SELF_MIGRATE_SNIPPET: Final[str] = (
    "import json, os, sys\n"
    "_proto_fd = os.dup(1)\n"
    "os.set_inheritable(_proto_fd, False)\n"
    "os.dup2(2, 1)\n"
    "_proto_out = os.fdopen(_proto_fd, 'w', encoding='utf-8', closefd=True)\n"
    "try:\n"
    "    _core_dir, _host_dir, _yscb_root, _old_v, _new_v, _ctree = sys.argv[1:7]\n"
    "    sys.path[:] = [_core_dir, *(p for p in sys.path if p not in ('', _core_dir))]\n"
    "    try:\n"
    "        from core.execution.runtime import CORE_MODULE_ID\n"
    "        from core.foundation import HostPath, SemVer4, YscbError, guard_standard_streams\n"
    "        from core.surface.bootstrap import WorkspaceKernelFactory\n"
    "        from core.surface.sdk import MigrationRequest\n"
    "        with guard_standard_streams():\n"
    "            _k = WorkspaceKernelFactory.create(HostPath(_host_dir), HostPath(_yscb_root), force_cold=True)\n"
    "            try:\n"
    "                _k.invoke_internal_migration(\n"
    "                    CORE_MODULE_ID,\n"
    "                    MigrationRequest(old_version=SemVer4.parse(_old_v), new_version=SemVer4.parse(_new_v)),\n"
    "                    _ctree or None,\n"
    "                )\n"
    "                _k.rebuild_tasks_index_cache()\n"
    "            finally:\n"
    "                _k.close()\n"
    "        _payload = json.dumps({'ok': True}, ensure_ascii=False)\n"
    "    except YscbError as _yexc:\n"
    "        _payload = json.dumps({'ok': False, 'code': _yexc.detail.code.value, 'message': _yexc.detail.message, 'remediation': _yexc.detail.remediation}, ensure_ascii=False)\n"
    "    except Exception as _exc:\n"
    "        _payload = json.dumps({'ok': False, 'code': 'business_failure', 'message': f'{type(_exc).__name__}: {_exc}', 'remediation': None}, ensure_ascii=False)\n"
    "    _proto_out.write(_payload)\n"
    "    _proto_out.flush()\n"
    "finally:\n"
    "    _proto_out.close()\n"
)


def _invoke_core_self_migration_subprocess(
    kernel: SystemKernelPort,
    mig_req: MigrationRequest,
    call_tree_id: Optional[str],
    *,
    cancel_token: Optional[CancellationToken] = None,
) -> None:
    """入k,遷移請求->以新版.modules/core獨立子行程執行core自遷移->回None/拋錯"""
    if cancel_token is not None and cancel_token.is_cancelled:
        raise YscbError(ErrorCode.TASK_CANCELLED, cancel_token.reason or "Core migration cancelled.")
    core_dir = try_resolve_contained_subpath(kernel.yscb_root, ".modules", CORE_MODULE_ID.value)
    if core_dir is None or not os.path.isdir(str(core_dir)) or is_symlink_or_reparse(str(core_dir)):
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            "Cannot run core self-migration: newly deployed '.modules/core' directory is missing or unsafe.",
        )
    sub_env = build_isolated_python_env()
    sub_env["PYTHONPATH"] = str(core_dir)
    sub_env["PYTHONDONTWRITEBYTECODE"] = "1"
    sub_env["PYTHONUTF8"] = "1"
    sub_env["PYTHONIOENCODING"] = "utf-8"
    win_flags = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0
    try:
        cp = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-B",
                "-c",
                _CORE_SELF_MIGRATE_SNIPPET,
                str(core_dir),
                str(kernel.host_dir),
                str(kernel.yscb_root),
                str(mig_req.old_version),
                str(mig_req.new_version),
                call_tree_id or "",
            ],
            cwd=str(kernel.host_dir),
            env=sub_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120.0,
            check=False,
            creationflags=win_flags,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Core self-migration subprocess failed: {safe_exception_summary(exc)}",
        ) from exc
    raw_out = cp.stdout.strip()
    if not raw_out:
        err_txt = cp.stderr.strip() or f"subprocess exited with code {cp.returncode}"
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Core self-migration subprocess produced no response: {err_txt}",
        )
    try:
        doc = strict_parse_json_object(raw_out)
    except ValueError as exc:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Core self-migration subprocess returned invalid JSON: {safe_exception_summary(exc)}",
        ) from exc
    if doc.get("ok") is True:
        return
    raw_code = str(doc.get("code") or ErrorCode.BUSINESS_FAILURE.value)
    try:
        err_code = ErrorCode(raw_code)
    except ValueError:
        err_code = ErrorCode.BUSINESS_FAILURE
    raw_msg = str(doc.get("message") or cp.stderr.strip() or "Core self-migration failed.")
    raw_rem = doc.get("remediation")
    rem_str = raw_rem if isinstance(raw_rem, str) and raw_rem else None
    raise YscbError(err_code, raw_msg, remediation=rem_str, source_task="core.yscb_on_migrate")


def _capture_core_install_fingerprint(kernel: SystemKernelPort) -> str:
    """入k->雜湊core版本清單->回SHA256"""
    h = hashlib.sha256()
    try:
        kernel.config_store.reload()
        host_cfg = kernel.config_store.load_host_config()
        core_rec = host_cfg.installed_modules.get(CORE_MODULE_ID)
        if core_rec is not None:
            h.update(f"{core_rec.version}:{core_rec.installed_at}|".encode("utf-8"))
    except (OSError, ValueError, YscbError):
        h.update(b"no-cfg|")

    core_dir = try_resolve_contained_subpath(kernel.yscb_root, ".modules", CORE_MODULE_ID.value)
    if core_dir is not None and os.path.isdir(str(core_dir)) and not is_symlink_or_reparse(str(core_dir)):
        mf_hp = try_resolve_contained_subpath(core_dir, "manifest.json")
        if mf_hp is not None and not is_symlink_or_reparse(str(mf_hp)):
            try:
                raw_mf = read_nofollow_regular_bytes(str(mf_hp), max_bytes=MAX_JSON_FILE_BYTES)
            except OSError:
                raw_mf = None
            if raw_mf is not None:
                try:
                    mf_norm = dict(strict_parse_json_object(raw_mf.decode("utf-8")))
                    if mf_norm.get("schema_version") == 2:
                        mf_norm.pop("schema_version", None)
                    if mf_norm.get("dependencies") == {}:
                        mf_norm.pop("dependencies", None)
                    mf_canon = json.dumps(mf_norm, sort_keys=True, separators=(",", ":")).encode("utf-8")
                    h.update(hashlib.sha256(mf_canon).digest())
                except (UnicodeDecodeError, ValueError):
                    h.update(hashlib.sha256(raw_mf).digest())
    return h.hexdigest()


def _invalidate_env_verify_stamp(cache_dir: HostPath) -> None:
    """入cache_dir->套件或環境交易後清除懶驗證印記促使下次校驗重簽->回None"""
    silent_unlink_contained(cache_dir, "core", "env_verify_stamp.json")


def quiesce_online_daemon(kernel: SystemKernelPort) -> tuple[bool, Optional[int]]:
    """入k->發QUIESCE排空->回元組/拋錯"""
    ep = probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root)
    if ep is None:
        return (False, None)
    payload = DataclassCodec.encode_object(_daemon.DaemonQuiesceControl(lease_sec=300.0, drain_timeout_sec=5.0))
    reply = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_QUIESCE, payload, timeout_ms=8000)
    if reply is not None and reply.get("ok") is True:
        raw_ep = reply.get("epoch")
        ep_int = raw_ep if isinstance(raw_ep, int) and not isinstance(raw_ep, bool) else None
        return (True, ep_int)

    time.sleep(0.05)
    ep_after = probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root)
    if ep_after is None or not is_process_alive(ep_after.pid):
        return (False, None)
    reason = str(reply.get("error") or reply.get("message") or "drain timeout") if isinstance(reply, Mapping) else "control timeout"
    raise YscbError(
        ErrorCode.DAEMON_UNAVAILABLE,
        f"Online workspace daemon (pid={ep_after.pid}) failed to enter quiesced state ({reason}); aborting package mutation.",
        remediation="Wait for in-flight tasks to finish or stop the daemon with 'python yscb.py daemon stop --force' before retrying.",
    )


def resume_or_shutdown_online_daemon(
    kernel: SystemKernelPort,
    quiesced: bool,
    quiesce_epoch: Optional[int],
    *,
    core_mutated: bool,
) -> None:
    """入k,靜默態->發STOP/RESUME->回None"""
    if probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root) is None:
        return
    if core_mutated:
        stop_payload = DataclassCodec.encode_object(_daemon.DaemonStopControl(force=False))
        reply_stop = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_STOP, stop_payload, timeout_ms=15000)
        if reply_stop is None or reply_stop.get("ok") is not True:
            if probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root) is not None:
                kernel.schedule_post_close_daemon_sync(
                    quiesced=quiesced,
                    quiesce_epoch=quiesce_epoch,
                    core_restart=True,
                )
        return
    if quiesced:
        res_payload = DataclassCodec.encode_object(_daemon.DaemonResumeControl(expected_epoch=quiesce_epoch))
        reply = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_RESUME, res_payload, timeout_ms=5000)
        if reply is None or reply.get("state") == "quiesced":
            kernel.schedule_post_close_daemon_sync(quiesced=True, quiesce_epoch=quiesce_epoch)
        elif reply.get("reloaded") is False and not reply.get("restart_required"):
            reload_payload = DataclassCodec.encode_object(_daemon.DaemonReloadControl(modules=()))
            rel_rep = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_RELOAD, reload_payload, timeout_ms=5000)
            if rel_rep is None or rel_rep.get("deferred") is True:
                kernel.schedule_post_close_daemon_sync(quiesced=False, quiesce_epoch=None)
    else:
        reload_payload = DataclassCodec.encode_object(_daemon.DaemonReloadControl(modules=()))
        reply = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_RELOAD, reload_payload, timeout_ms=5000)
        if reply is None or reply.get("deferred") is True:
            kernel.schedule_post_close_daemon_sync(quiesced=False, quiesce_epoch=None)


def _execute_package_transaction(
    kernel: SystemKernelPort,
    ctx: TaskContext,
    operation_fn: Callable[[], _installer.DeploymentReport],
    *,
    removing_modules: Sequence[ModuleId] = (),
    pre_removing_resolver: Optional[Callable[[], Sequence[ModuleId]]] = None,
    force_remove: bool = False,
    force_core_mutated: bool = False,
) -> _installer.DeploymentReport:
    """入k,ctx,閉包->持交易鎖編排->回Report"""
    with kernel.installer_transaction_lock(ctx.cancel_token):
        return _execute_package_transaction_locked(
            kernel,
            ctx,
            operation_fn,
            removing_modules=removing_modules,
            pre_removing_resolver=pre_removing_resolver,
            force_remove=force_remove,
            force_core_mutated=force_core_mutated,
        )


def _execute_package_transaction_locked(
    kernel: SystemKernelPort,
    ctx: TaskContext,
    operation_fn: Callable[[], _installer.DeploymentReport],
    *,
    removing_modules: Sequence[ModuleId] = (),
    pre_removing_resolver: Optional[Callable[[], Sequence[ModuleId]]] = None,
    force_remove: bool = False,
    force_core_mutated: bool = False,
) -> _installer.DeploymentReport:
    # Why: 持交易鎖先令線上 Daemon 靜默排空並於 finally 喚醒，防物化撕裂。
    """入持鎖k,閉包->靜默部署或回滾->回Report"""
    ctx.report_progress(ProgressEvent(phase="quiesce", completed=0, total=0, message="Quiescing online daemon..."))
    quiesced, q_epoch = quiesce_online_daemon(kernel)
    before_core_fp = _capture_core_install_fingerprint(kernel)
    core_mutated = False
    try:
        validated_removing: tuple[ModuleId, ...] = ()
        if removing_modules:
            validated_removing = kernel.package_engine.validate_remove_targets(removing_modules, force=force_remove)
        elif pre_removing_resolver is not None:
            resolved_pre = pre_removing_resolver()
            validated_removing = tuple(dict.fromkeys(m for m in resolved_pre if m != CORE_MODULE_ID))
        if validated_removing:
            ctx.emit_imm(
                MODULE_REMOVING_EVENT,
                ModuleLifecycleEventPayload(modules=tuple(m.value for m in validated_removing)),
                strict=False,
            )
            kernel.evict_local_modules_before_remove(validated_removing)

        with kernel.package_engine.migration_rollback_scope() as rollback_tx:
            for rm_target in validated_removing:
                rollback_tx.snapshot_module_storage_local(rm_target)
            ctx.report_progress(
                ProgressEvent(phase="solve", completed=0, total=0, message="Solving dependencies and staging packages...")
            )
            try:
                with kernel.package_engine.env_progress_scope(
                    lambda grp, cur, tot: ctx.report_progress(
                        ProgressEvent(
                            phase="venv",
                            completed=cur,
                            total=tot,
                            message=f"Preparing Tier 1 virtual environment '{grp}' ({cur}/{tot})...",
                        )
                    )
                ):
                    report = operation_fn()
            except BaseException:
                if validated_removing:
                    kernel.reload_workspace_metadata()
                raise

            ctx.report_progress(
                ProgressEvent(
                    phase="apply",
                    completed=0,
                    total=0,
                    message="Applying package transaction and syncing environment...",
                )
            )
            cur_mig_label = "post-deploy sync"
            try:
                after_core_fp = _capture_core_install_fingerprint(kernel)
                core_mutated = (
                    force_core_mutated
                    or (before_core_fp != after_core_fp)
                    or any(t.module_id == CORE_MODULE_ID for t in report.transitions)
                )

                kernel.ensure_installed_tasks_indices(tuple(report.installed.keys()))
                kernel.reload_workspace_metadata()
                if not core_mutated:
                    kernel.rebuild_tasks_index_cache()
                else:
                    core_idx_hp = try_resolve_contained_subpath(
                        kernel.yscb_root, ".modules", CORE_MODULE_ID.value, "tasks.index.json"
                    )
                    if core_idx_hp is not None and os.path.isfile(str(core_idx_hp)) and not is_symlink_or_reparse(str(core_idx_hp)):
                        _ = WorkspaceTasksIndexCache(kernel.yscb_root, host_dir=kernel.host_dir).load_all(
                            force_rebuild=True
                        )

                active_ctree = resolve_active_call_tree_id()
                mig_targets = [
                    trans
                    for trans in report.transitions
                    if trans.is_upgrade
                    and trans.old_version is not None
                    and trans.new_version is not None
                    and _module_declares_on_migrate(kernel, trans.module_id)
                ]
                total_migs = len(mig_targets)
                for mig_idx, trans in enumerate(mig_targets, 1):
                    cur_mig_label = f"'{trans.module_id}' ({trans.old_version} -> {trans.new_version})"
                    ctx.report_progress(
                        ProgressEvent(
                            phase="migrate",
                            completed=mig_idx,
                            total=total_migs,
                            message=f"Running migration for {trans.module_id}",
                        )
                    )
                    rollback_tx.snapshot_module_storage_local(trans.module_id)
                    mig_req = MigrationRequest(old_version=trans.old_version, new_version=trans.new_version)
                    if trans.module_id == CORE_MODULE_ID:
                        _invoke_core_self_migration_subprocess(
                            kernel,
                            mig_req,
                            active_ctree,
                            cancel_token=ctx.cancel_token,
                        )
                    else:
                        kernel.invoke_internal_migration(
                            trans.module_id,
                            mig_req,
                            active_ctree,
                            cancel_token=ctx.cancel_token,
                        )
            except BaseException as mig_exc:
                try:
                    rollback_tx.restore()
                finally:
                    try:
                        rb_core_fp = _capture_core_install_fingerprint(kernel)
                        core_mutated = before_core_fp != rb_core_fp
                    except Exception:
                        core_mutated = True
                    try:
                        _invalidate_env_verify_stamp(kernel.cache_dir)
                    except Exception:
                        pass
                    try:
                        kernel.ensure_installed_tasks_indices(tuple(kernel.discover_installed_manifests().keys()))
                    except Exception:
                        pass
                    try:
                        kernel.reload_workspace_metadata()
                    except Exception:
                        pass
                    try:
                        kernel.rebuild_tasks_index_cache()
                    except Exception:
                        pass
                    try:
                        _ = kernel.sync_gitignore_and_readonly()
                    except Exception:
                        pass
                if isinstance(mig_exc, YscbError) or not isinstance(mig_exc, Exception):
                    raise
                raise YscbError(
                    ErrorCode.BUSINESS_FAILURE,
                    f"Migration failed for {cur_mig_label}; rolled back transaction state: {mig_exc}",
                ) from mig_exc

        for rm_mod in dict.fromkeys((*validated_removing, *report.removed)):
            _ = kernel.clear_dynamic_spaces(rm_mod, sync=False)
        _ = kernel.sync_gitignore_and_readonly()
        active_specs = kernel.collect_active_env_specs()
        _ = kernel.env_gc.collect(active_specs, force_all=False)
        _invalidate_env_verify_stamp(kernel.cache_dir)

        extra_removed = tuple(str(m) for m in report.removed if m not in validated_removing and m != CORE_MODULE_ID)
        if extra_removed:
            ctx.emit(MODULE_REMOVING_EVENT, ModuleLifecycleEventPayload(modules=extra_removed))
        touched = tuple(str(m) for m in report.installed.keys())
        if touched:
            ctx.emit(MODULE_INSTALLED_EVENT, ModuleLifecycleEventPayload(modules=touched))
        ctx.emit(WORKSPACE_RELOADED_EVENT, Empty())
        return report
    finally:
        ctx.report_progress(ProgressEvent(phase="resume", completed=0, total=0, message="Resuming online daemon..."))
        resume_or_shutdown_online_daemon(
            kernel,
            quiesced,
            q_epoch,
            core_mutated=core_mutated,
        )


class DaemonTaskGroup(TaskGroup):
    """Daemon啟停重載無狀態群組"""

    @task(
        cli=("daemon", "status"),
        name="core.daemon.status",
        summary="Query live workspace daemon status without extending Idle TTL",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.SAFE,
    )
    def daemon_status(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->查STATUS遮敏->回View/拋錯"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        reaping_paused, reaped_count = _daemon.inspect_spawn_probe(kernel.cache_dir)
        reply = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_STATUS, {}, timeout_ms=2000)
        if reply is None:
            return SystemResultView(
                "Daemon is offline.",
                {
                    "online": False,
                    "spawn_reaping_paused": reaping_paused,
                    "spawn_reaped_count": reaped_count,
                },
            )
        if reply.get("ok") is not True:
            err_msg = str(reply.get("message") or reply.get("error") or "CONTROL_STATUS rejected")
            raise YscbError(
                ErrorCode.DAEMON_UNAVAILABLE,
                f"Daemon status query failed: {err_msg}",
                remediation="Retry 'python yscb.py daemon status' or restart the daemon with 'python yscb.py daemon stop --force && python yscb.py daemon start'.",
            )
        caller_mod = resolve_active_caller_module()
        if is_active_cross_workspace_call() or (caller_mod is not None and caller_mod != CORE_MODULE_ID):
            hidden_keys = (
                "pid",
                "port",
                "boot_id",
                "active_tier1_workers",
                "profiler_summary",
                "endpoint",
                "pipe_name",
                "socket_path",
            )
            redacted_status: MutableJsonObject = {
                k: ([] if k == "recent_background_errors" else v)
                for k, v in reply.items()
                if k not in hidden_keys
            }
            inner_status = redacted_status.get("status")
            if isinstance(inner_status, Mapping):
                redacted_inner: MutableJsonObject = {
                    k: ([] if k == "recent_background_errors" else v)
                    for k, v in inner_status.items()
                    if k not in hidden_keys
                }
                redacted_status["status"] = redacted_inner
            return SystemResultView(
                "Daemon is online.",
                {
                    "online": True,
                    "status": redacted_status,
                    "spawn_reaping_paused": reaping_paused,
                    "spawn_reaped_count": reaped_count,
                },
            )
        return SystemResultView(
            "Daemon is online.",
            {
                "online": True,
                "status": reply,
                "spawn_reaping_paused": reaping_paused,
                "spawn_reaped_count": reaped_count,
            },
        )

    @task(
        cli=("daemon", "start"),
        name="core.daemon.start",
        summary="Start the per-workspace warm daemon supervisor",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def daemon_start(self, req: DaemonStartInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權啟Daemon->回View"""
        verify_control_plane_mutation_access("start workspace daemon")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        eff_detach = req.detach or (not req.console and not req.supervisor)
        info = kernel.spawn_or_run_daemon(
            console=req.console,
            detach=eff_detach,
            supervisor=req.supervisor,
            ttl_override_sec=req.ttl_sec,
        )
        if (
            info.get("mode") == "background"
            and info.get("online") is not True
            and info.get("already_running") is not True
            and info.get("sandbox_restricted") is not True
        ):
            return SystemResultView("Daemon failed to start within startup window.", info, code=1)
        return SystemResultView("Daemon start processed.", info)

    @task(
        cli=("daemon", "stop"),
        name="core.daemon.stop",
        summary="Stop the active workspace daemon and report teardown diagnostics",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def daemon_stop(self, req: DaemonStopInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->發STOP輪詢->回View/拋錯"""
        verify_control_plane_mutation_access("stop workspace daemon")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        ep_before = probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root)
        payload = DataclassCodec.encode_object(_daemon.DaemonStopControl(force=req.force))
        stop_timeout_ms = 5000 if req.force else 15000
        reply = query_daemon_control(
            kernel.cache_dir,
            kernel.yscb_root,
            FrameKind.CONTROL_STOP,
            payload,
            timeout_ms=stop_timeout_ms,
        )
        if reply is None:
            if ep_before is not None:
                wait_dl = time.monotonic() + 0.25
                while time.monotonic() < wait_dl:
                    ep_chk = read_daemon_endpoint_file(kernel.cache_dir, kernel.yscb_root)
                    if ep_chk is None or ep_chk.boot_id != ep_before.boot_id or not is_process_alive(ep_chk.pid):
                        break
                    time.sleep(0.02)
            ep_after = probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root)
            ep_file = read_daemon_endpoint_file(kernel.cache_dir, kernel.yscb_root) if ep_before is not None else None
            still_draining = ep_after is not None or (
                ep_before is not None
                and ep_file is not None
                and ep_file.boot_id == ep_before.boot_id
                and is_process_alive(ep_file.pid)
            )
            if still_draining:
                live_pid = (
                    ep_after.pid
                    if ep_after is not None
                    else (ep_file.pid if ep_file is not None else (ep_before.pid if ep_before is not None else 0))
                )
                raise YscbError(
                    ErrorCode.DAEMON_UNAVAILABLE,
                    f"Workspace daemon (pid={live_pid}) did not finish stopping within {stop_timeout_ms}ms; retry with --force.",
                    remediation="Run 'python yscb.py daemon stop --force' to forcefully terminate the daemon.",
                )
            if ep_before is not None:
                return SystemResultView(
                    "Daemon stop acknowledged.",
                    {"stopped": True, "reply": {"ok": True, "teardown_diagnostics": []}},
                )
            return SystemResultView("Daemon was already stopped.", {"stopped": False})
        if reply.get("ok") is not True:
            err_msg = str(reply.get("message") or reply.get("error") or "CONTROL_STOP rejected")
            raise YscbError(
                ErrorCode.DAEMON_UNAVAILABLE,
                f"Daemon stop failed: {err_msg}",
                remediation="Run 'python yscb.py daemon stop --force' to forcefully stop the daemon.",
            )
        return SystemResultView("Daemon stop acknowledged.", {"stopped": True, "reply": reply})

    @task(
        cli=("daemon", "reload"),
        name="core.daemon.reload",
        summary="Trigger warm reload of installed modules or safe stop on core change",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def daemon_reload(self, req: DaemonReloadInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->發RELOAD->回View/拋錯"""
        verify_control_plane_mutation_access("reload workspace daemon")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        mods = tuple(ModuleId(m) for m in req.modules)
        payload = DataclassCodec.encode_object(_daemon.DaemonReloadControl(modules=mods))
        reply = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_RELOAD, payload, timeout_ms=5000)
        if reply is None:
            return SystemResultView(
                "Daemon is offline; nothing to reload.",
                {"reloaded": False, "deferred": False, "restart_required": False},
            )
        if reply.get("ok") is not True:
            err_msg = str(reply.get("message") or reply.get("error") or "CONTROL_RELOAD rejected")
            raise YscbError(ErrorCode.DAEMON_UNAVAILABLE, f"Daemon reload failed: {err_msg}")
        reloaded = reply.get("reloaded") is True
        deferred = reply.get("deferred") is True
        restart_required = reply.get("restart_required") is True
        if restart_required:
            summary = "Daemon stopping for core restart (next call will auto-spawn)."
        elif deferred:
            summary = "Daemon reload deferred."
        else:
            summary = "Daemon reload completed."
        return SystemResultView(
            summary,
            {"reloaded": reloaded, "deferred": deferred, "restart_required": restart_required, "reply": reply},
        )


class PackageTaskGroup(TaskGroup):
    """套件交易安裝清除回滾無狀態群組"""

    @task(
        cli="list",
        name="list",
        summary="List installed workspace modules, versions, tiers, and environment status",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def list_modules(self, req: PackageListInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->列模組（跨倉遮本機源）->回View"""
        cross_ws = is_active_cross_workspace_call()
        if cross_ws and req.remote:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Cross-workspace caller is not permitted to trigger remote provider probes via 'core.list'.",
            )
        mask_local_prov = cross_ws
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        host_cfg = kernel.config_store.load_host_config()
        manifests = kernel.discover_installed_manifests()
        group_specs = _env.ImmutableVenvPool.resolve_group_specs(tuple(manifests.values()))
        rows: list[JsonValue] = []
        prov_url = host_cfg.default_provider.strip() or CLI_DEFAULT_PROVIDER_URL
        prov_client = _installer.ProviderClient(yscb_root=kernel.yscb_root, default_provider=prov_url, host_dir=kernel.host_dir) if req.remote else None
        core_rec = host_cfg.installed_modules.get(CORE_MODULE_ID)
        effective_core: Optional[SemVer4] = (
            core_rec.version if (core_rec is not None and not core_rec.version.is_build) else None
        )

        for mod_id in sorted(host_cfg.installed_modules.keys(), key=lambda m: (0 if m == CORE_MODULE_ID else 1, m.value)):
            rec = host_cfg.installed_modules[mod_id]
            mf = manifests.get(mod_id)
            tier = (1 if mf.is_tier1 else 0) if mf is not None else 0
            venv_ready: Optional[bool] = None
            mod_env_spec = group_specs.get(mod_id)
            if mod_env_spec is not None:
                venv_ready = kernel.env_probe.check_quick(mod_env_spec).quick_ok
            shown_prov: Optional[str] = rec.provider
            if mask_local_prov and shown_prov and not shown_prov.strip().lower().startswith(("http://", "https://")):
                shown_prov = None
            entry_doc: MutableJsonObject = {
                "module_id": mod_id.value,
                "version": str(rec.version),
                "tier": tier,
                "venv_ready": venv_ready,
                "provider": shown_prov,
            }
            if prov_client is not None:
                try:
                    r_idx = prov_client.fetch_index(mod_id, provider=rec.provider or None)
                    seen_rem: set[SemVer4] = set()
                    filtered_rem: list[SemVer4] = []
                    for rv in r_idx.versions:
                        if rv.is_build or rv in seen_rem:
                            continue
                        rel_r = r_idx.releases.get(str(rv))
                        if rel_r is not None and rel_r.yanked:
                            continue
                        seen_rem.add(rv)
                        filtered_rem.append(rv)
                    filtered_rem.sort(reverse=True)
                    entry_doc["remote_versions"] = [str(v) for v in filtered_rem]
                    if not rec.version.is_build:
                        cand = _installer.UpdateChecker.evaluate_module_candidate(
                            mod_id,
                            rec.version,
                            r_idx,
                            effective_core_version=(None if mod_id == CORE_MODULE_ID else effective_core),
                        )
                        if cand is not None:
                            if mod_id == CORE_MODULE_ID and (
                                effective_core is None or cand.latest_version > effective_core
                            ):
                                effective_core = cand.latest_version
                            entry_doc["update_candidate"] = str(cand.latest_version)
                            entry_doc["update_urgency"] = cand.max_urgency.value
                        higher_majors: list[SemVer4] = []
                        for rv in r_idx.versions:
                            if rv.is_build or rv.major <= rec.version.major:
                                continue
                            rel_m = r_idx.releases.get(str(rv))
                            if rel_m is not None and (rel_m.status != "active" or rel_m.yanked):
                                continue
                            if rv not in higher_majors:
                                higher_majors.append(rv)
                        for rel_m in r_idx.releases.values():
                            rv = rel_m.version
                            if (
                                not rv.is_build
                                and rv.major > rec.version.major
                                and rel_m.status == "active"
                                and not rel_m.yanked
                                and rv not in higher_majors
                            ):
                                higher_majors.append(rv)
                        if higher_majors:
                            entry_doc["major_available"] = str(max(higher_majors))
                except (OSError, ValueError, YscbError):
                    entry_doc["remote_versions"] = []
            rows.append(entry_doc)
        return SystemResultView(f"Installed modules ({len(rows)}):", {"modules": rows})

    @task(
        cli="status",
        name="status",
        summary="Inspect overall workspace, daemon, module, and virtual environment health",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.SAFE,
    )
    def workspace_status(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->彙整工作區健康脫敏->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        host_cfg = kernel.config_store.load_host_config()
        conn_cfg = load_daemon_connection_config(kernel.config_store)
        ep = probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root)
        envs = kernel.env_pool.list_envs()
        spaces = kernel.space_registry.list_spaces()
        cross_ws = is_active_cross_workspace_call()
        expose_physical = not cross_ws
        try:
            recent_snaps = kernel.snapshot_vault.list_snapshots()[:3]
        except (OSError, ValueError, YscbError):
            recent_snaps = ()
        snapshots_out: list[JsonValue] = [
            {
                "snapshot_id": s.snapshot_id,
                "created_at_utc": s.created_at_utc,
                "tag": s.tag,
            }
            for s in recent_snaps
        ]
        drift_out: list[JsonValue] = list(kernel.config_store.detect_installed_module_drift())
        reaping_paused, reaped_count = _daemon.inspect_spawn_probe(kernel.cache_dir)
        broken_venvs: list[JsonValue] = []
        healthy_venv_mods = 0
        try:
            active_env_specs = _env.ImmutableVenvPool.resolve_group_specs(
                tuple(kernel.discover_installed_manifests().values())
            )
            for mod_id in sorted(active_env_specs.keys(), key=lambda m: m.value):
                if kernel.env_probe.check_quick(active_env_specs[mod_id]).quick_ok:
                    healthy_venv_mods += 1
                else:
                    broken_venvs.append(mod_id.value)
        except (OSError, ValueError, YscbError):
            pass
        degraded_mods: list[JsonValue] = []
        bg_error_count = 0
        if ep is not None:
            d_reply = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_STATUS, {}, timeout_ms=500)
            if isinstance(d_reply, Mapping) and d_reply.get("ok") is True:
                raw_inner = d_reply.get("status")
                d_st = raw_inner if isinstance(raw_inner, Mapping) else d_reply
                raw_deg = d_st.get("degraded_modules")
                if isinstance(raw_deg, list):
                    degraded_mods = [str(m) for m in raw_deg if type(m) is str and m]
                raw_bg = d_st.get("background_error_count")
                if type(raw_bg) is int and raw_bg > 0:
                    bg_error_count = raw_bg
        return SystemResultView(
            "Workspace status:",
            {
                "host_dir": str(kernel.host_dir) if expose_physical else None,
                "yscb_root": str(kernel.yscb_root) if expose_physical else None,
                "daemon_online": ep is not None,
                "daemon_enabled": bool(conn_cfg.enabled),
                "spawn_reaping_paused": reaping_paused,
                "spawn_reaped_count": reaped_count,
                "installed_module_count": len(host_cfg.installed_modules),
                "registered_space_count": len(spaces),
                "venv_count": len(envs),
                "venv_healthy_modules": healthy_venv_mods,
                "broken_venvs": broken_venvs,
                "degraded_modules": degraded_mods,
                "background_error_count": bg_error_count,
                "snapshots": snapshots_out,
                "module_drift": drift_out,
            },
        )

    @task(
        cli="doctor",
        name="doctor",
        summary="Run two-phase workspace and module health diagnostics with actionable fixes",
        usage_pros=("單一指令彙整核心靜態體檢與所有已安裝模組之 health_checks 唯讀探針",),
        usage_cons=("預設純本地零網路；加 --remote 才會執行遠端更新與遠端探針",),
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def doctor(self, req: DoctorInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->攔截跨倉呼叫並執行兩階段靜態體檢與受控模組health_checks探針聚合->回SystemResultView"""
        if is_active_cross_workspace_call():
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Cross-workspace caller is not permitted to invoke 'doctor'.",
            )
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        sev_rank: dict[str, int] = {"ok": 0, "warn": 1, "action_required": 2, "error": 3}
        overall = "ok"
        fixes: list[str] = []
        seen_fixes: set[str] = set()
        core_checks: list[JsonValue] = []

        def _bump(sev: str) -> None:
            nonlocal overall
            if sev_rank.get(sev, 0) > sev_rank.get(overall, 0):
                overall = sev

        def _add_fix(cmd: Optional[str]) -> None:
            if type(cmd) is str and cmd.strip() and cmd.strip() not in seen_fixes:
                seen_fixes.add(cmd.strip())
                fixes.append(cmd.strip())

        def _add_core(code: str, sev: str, msg: str, fix: Optional[str] = None) -> None:
            _bump(sev)
            _add_fix(fix)
            core_checks.append({"code": code, "severity": sev, "message": msg, "remediation_cmd": fix})

        # Phase 1: Zero-Worker Static Checks
        drifted_unhealthy: set[str] = set()
        for d_item in kernel.config_store.detect_installed_module_drift():
            mid_s = str(d_item.get("module_id", ""))
            kind_s = str(d_item.get("kind", ""))
            if kind_s in ("missing", "version_mismatch"):
                drifted_unhealthy.add(mid_s)
                _add_core(f"DRIFT_{mid_s.upper()}", "error", f"Module '{mid_s}' drift ({kind_s}).", "python yscb.py restore")
            elif kind_s:
                _add_core(f"DRIFT_{mid_s.upper()}", "warn", f"Module '{mid_s}' ({kind_s}).", "python yscb.py restore")

        broken_venvs: set[str] = set()
        tier1_module_ids: set[str] = set()
        try:
            installed_manifests = kernel.discover_installed_manifests()
            active_specs = _env.ImmutableVenvPool.resolve_group_specs(tuple(installed_manifests.values()))
            tier1_module_ids = {m.value for m in active_specs.keys()}
            for mod_id in sorted(active_specs.keys(), key=lambda m: m.value):
                rep = kernel.env_probe.check_quick(active_specs[mod_id])
                if not rep.quick_ok:
                    broken_venvs.add(mod_id.value)
                    _add_core(
                        f"VENV_{mod_id.value.upper()}",
                        "error",
                        f"Tier 1 venv for '{mod_id.value}' is not ready: {'; '.join(rep.issues[:2])}",
                        f"python yscb.py env repair {mod_id.value}",
                    )
        except (OSError, ValueError, YscbError) as exc:
            _add_core("VENV_PROBE", "error", f"Tier 1 env inspection failed: {safe_exception_summary(exc)}", "python yscb.py env check")

        try:
            _ = ctx.vfs.stat(SemanticUri.parse("project://"))
        except YscbError as exc:
            if exc.detail.code == ErrorCode.URI_UNDEFINED:
                _add_core("URI_PROJECT_ROOT", "action_required", "project:// is undefined.", 'python yscb.py config set core project_root "./"')
            else:
                _add_core("URI_PROJECT_ROOT", "error", exc.detail.message, "python yscb.py uri check")

        core_agg = kernel.contributes_aggregator.aggregate(CORE_MODULE_ID, strict=False)
        for iss in core_agg.warnings:
            iss_sev = "error" if str(iss.severity).lower() == "error" else "warn"
            _add_core("CONTRIBUTES_CORE", iss_sev, f"{iss.source_label}: {iss.message}", "python yscb.py contributes check")

        reaping_paused, reaped_n = _daemon.inspect_spawn_probe(kernel.cache_dir)
        if reaping_paused:
            _add_core(
                "DAEMON_SPAWN_PAUSED",
                "warn",
                f"Background daemon auto-spawn paused (sandbox reaped {reaped_n}x).",
                "python yscb.py daemon start",
            )
        degraded_mods: set[str] = set()
        ep = probe_daemon_endpoint(kernel.cache_dir, kernel.yscb_root)
        if ep is not None:
            d_reply = query_daemon_control(kernel.cache_dir, kernel.yscb_root, FrameKind.CONTROL_STATUS, {}, timeout_ms=500)
            if isinstance(d_reply, Mapping) and d_reply.get("ok") is True:
                inner = d_reply.get("status")
                d_st = inner if isinstance(inner, Mapping) else d_reply
                raw_deg = d_st.get("degraded_modules")
                if isinstance(raw_deg, list):
                    for dm in raw_deg:
                        if type(dm) is str and dm:
                            degraded_mods.add(dm)
                            _add_core(f"DEGRADED_{dm.upper()}", "error", f"Daemon module '{dm}' is degraded.", "python yscb.py daemon reload")
                raw_bg = d_st.get("background_error_count", 0)
                if type(raw_bg) is int and raw_bg > 0:
                    _add_core("DAEMON_BG_ERRORS", "warn", f"Daemon recorded {raw_bg} background error(s).", "python yscb.py daemon status")

        upd_cache_hp = try_resolve_contained_subpath(kernel.cache_dir, "core", "update_check.json")
        if upd_cache_hp is not None and not is_symlink_or_reparse(str(upd_cache_hp)):
            upd_doc = read_json_dict(upd_cache_hp)
            if isinstance(upd_doc, Mapping) and upd_doc.get("yscb_host_drift") is True:
                _add_core("HOST_LAUNCHER_DRIFT", "warn", "Cached check indicates yscb.py launcher drift.", "python yscb.py self-update")

        # Phase 2: Controlled Module Health Probes (zero domain bias, bounded parallel execution with deterministic ordering)
        module_checks: list[JsonValue] = []
        raw_hc_buckets = core_agg.raw_merged.get("health_checks")
        if isinstance(raw_hc_buckets, Mapping):
            route_meta: dict[str, tuple[SecurityTier, bool, SelfMutationScope]] = {
                r.task_id.value: (r.security_tier, r.interactive_tty, r.mutation_scope)
                for r in kernel.list_route_specs()
            }
            for idx_mod in WorkspaceTasksIndexCache(kernel.yscb_root, host_dir=kernel.host_dir).load_all():
                for t_ent in idx_mod.tasks:
                    route_meta.setdefault(t_ent.task_id.value, (t_ent.security_tier, t_ent.interactive_tty, t_ent.mutation_scope))

            slot_entries: list[Optional[tuple[str, Optional[str], JsonObject]]] = []
            runnable_probes: list[
                tuple[int, str, str, str, TaskRef[HealthCheckInput, HealthCheckResult], HealthCheckInput, bool]
            ] = []

            for donor_id in sorted(raw_hc_buckets.keys()):
                bucket = raw_hc_buckets[donor_id]
                if type(donor_id) is not str or not isinstance(bucket, Mapping):
                    continue
                for check_key in sorted(bucket.keys()):
                    entry = bucket[check_key]
                    if not isinstance(entry, Mapping) or entry.get("enabled", True) is False:
                        continue
                    tid_str = str(entry.get("task_id", "")).strip()
                    lbl = str(entry.get("label") or check_key)
                    if donor_id in broken_venvs or donor_id in degraded_mods or donor_id in drifted_unhealthy:
                        slot_entries.append((
                            "warn",
                            None,
                            {
                                "module": donor_id, "check": check_key, "label": lbl, "status": "warn",
                                "summary": "Skipped probe (module or environment unhealthy in Phase 1).",
                                "skipped": True, "items": [],
                            },
                        ))
                        continue
                    try:
                        parsed_tid = TaskId(tid_str)
                    except ValueError:
                        slot_entries.append((
                            "error",
                            None,
                            {
                                "module": donor_id, "check": check_key, "label": lbl, "status": "error",
                                "summary": f"Rejected invalid health_checks task_id: {tid_str!r}", "items": [],
                            },
                        ))
                        continue
                    meta_tup = route_meta.get(parsed_tid.value)
                    if (
                        parsed_tid.module_id.value != donor_id
                        or meta_tup is None
                        or meta_tup[0] != SecurityTier.SAFE
                        or meta_tup[1] is not False
                        or meta_tup[2] != SelfMutationScope.NONE
                    ):
                        slot_entries.append((
                            "error",
                            None,
                            {
                                "module": donor_id, "check": check_key, "label": lbl, "status": "error",
                                "summary": f"Rejected unsafe or cross-module health probe '{parsed_tid.value}'.", "items": [],
                            },
                        ))
                        continue
                    probe_in = HealthCheckInput(remote=bool(req.remote and entry.get("supports_remote") is True))
                    probe_ref: TaskRef[HealthCheckInput, HealthCheckResult] = TaskRef(parsed_tid, HealthCheckInput, HealthCheckResult)
                    slot_idx = len(slot_entries)
                    slot_entries.append(None)
                    runnable_probes.append((
                        slot_idx,
                        donor_id,
                        check_key,
                        lbl,
                        probe_ref,
                        probe_in,
                        donor_id in tier1_module_ids,
                    ))

            def _invoke_probe(
                p_ref: TaskRef[HealthCheckInput, HealthCheckResult], p_in: HealthCheckInput
            ) -> tuple[Optional[TaskOutcome[HealthCheckResult]], Optional[str]]:
                try:
                    return (ctx.call(p_ref, p_in), None)
                except (YscbError, OSError, ValueError) as exc:
                    return (None, safe_exception_summary(exc))

            _ProbeRow = tuple[int, str, str, str, Optional[TaskOutcome[HealthCheckResult]], Optional[str]]

            def _run_probe_meta(
                probe_meta: tuple[
                    int, str, str, str, TaskRef[HealthCheckInput, HealthCheckResult], HealthCheckInput, bool
                ],
            ) -> _ProbeRow:
                s_idx, d_id, c_key, lbl, p_ref, p_in, _is_t1 = probe_meta
                p_out, exc_summary = _invoke_probe(p_ref, p_in)
                return (s_idx, d_id, c_key, lbl, p_out, exc_summary)

            # Overlap external Tier-1 subprocess probes (no GIL contention) with a single serial Tier-0 batch
            # so Tier-0 Python imports/SQLite probes avoid GIL & importlib lock thrashing.
            tier1_probes = [item for item in runnable_probes if item[6]]
            tier0_probes = [item for item in runnable_probes if not item[6]]
            probe_outcome_by_slot: dict[
                int,
                tuple[str, str, str, Optional[TaskOutcome[HealthCheckResult]], Optional[str]],
            ] = {}

            if tier1_probes and (tier0_probes or len(tier1_probes) >= 2):
                parallel_batches: list[tuple[str, Callable[[], list[_ProbeRow]]]] = [
                    (
                        item[4].task_id.value,
                        (lambda m=item: [_run_probe_meta(m)]),
                    )
                    for item in tier1_probes
                ]
                if tier0_probes:
                    parallel_batches.append(
                        ("tier0_probes", lambda: [_run_probe_meta(m) for m in tier0_probes])
                    )
                for rows in run_parallel_with_inherited_tls(
                    parallel_batches,
                    max_workers=min(len(parallel_batches), 4),
                    thread_name_prefix="yscb-doctor",
                    profile_group="DoctorProbes",
                ):
                    for s_idx, d_id, c_key, lbl, p_out, exc_summary in rows:
                        probe_outcome_by_slot[s_idx] = (d_id, c_key, lbl, p_out, exc_summary)
            else:
                for probe_meta in runnable_probes:
                    s_idx, d_id, c_key, lbl, p_out, exc_summary = _run_probe_meta(probe_meta)
                    probe_outcome_by_slot[s_idx] = (d_id, c_key, lbl, p_out, exc_summary)

            for s_idx, static_item in enumerate(slot_entries):
                if static_item is not None:
                    st_sev, st_fix, st_rec = static_item
                    _bump(st_sev)
                    _add_fix(st_fix)
                    module_checks.append(st_rec)
                    continue
                donor_id, check_key, lbl, p_out, exc_summary = probe_outcome_by_slot[s_idx]
                if exc_summary is not None:
                    _bump("error")
                    module_checks.append({
                        "module": donor_id, "check": check_key, "label": lbl, "status": "error",
                        "summary": f"Probe raised error: {exc_summary}", "items": [],
                    })
                    continue
                if p_out is None or not p_out.ok or p_out.value is None:
                    e_msg = p_out.error.message if (p_out is not None and p_out.error is not None) else "Probe failed."
                    e_fix = p_out.error.remediation if (p_out is not None and p_out.error is not None) else None
                    _bump("error")
                    _add_fix(e_fix)
                    module_checks.append({
                        "module": donor_id, "check": check_key, "label": lbl, "status": "error",
                        "summary": e_msg, "items": [],
                    })
                    continue
                hc_res = p_out.value
                _bump(hc_res.status)
                enc_items: list[JsonValue] = []
                for it in hc_res.items:
                    _bump(it.severity)
                    _add_fix(it.remediation_cmd)
                    enc_items.append({
                        "code": it.code, "severity": it.severity, "message": it.message,
                        "remediation_cmd": it.remediation_cmd,
                    })
                module_checks.append({
                    "module": donor_id, "check": check_key, "label": lbl, "status": hc_res.status,
                    "summary": hc_res.summary, "items": enc_items,
                })

        exit_rc = 1 if (overall == "error" or (req.strict and overall != "ok")) else 0
        return SystemResultView(
            "Workspace doctor report:",
            {
                "host_dir": str(kernel.host_dir),
                "yscb_root": str(kernel.yscb_root),
                "overall_status": overall,
                "remote": req.remote,
                "strict": req.strict,
                "core_checks": core_checks,
                "module_checks": module_checks,
                "recommended_fixes": fixes,
            },
            code=exit_rc,
        )

    @task(
        cli="reload",
        name="reload",
        summary="Rematerialize installed modules from local mirror and synchronize workspace state",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def reload_workspace(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->持鎖自鏡像重物化->回View"""
        verify_control_plane_mutation_access("reload workspace modules")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.reload_from_mirror(offline=True),
        )
        return SystemResultView("Workspace reloaded from mirror.", DataclassCodec.encode_object(report))

    @task(
        cli="install",
        name="install",
        summary="Install or upgrade module(s) transactionally with dependency solving and migration",
        usage_pros=("交易式安裝模組並自動建置獨立 Tier 1 虛擬環境與靜態索引",),
        usage_cons=("需通過兩段式授權或人類終端互動確認",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.GATED,
    )
    def install_packages(self, req: PackageInstallInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖交易安裝遷移->回View"""
        verify_control_plane_mutation_access("install packages")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        norm_prov = _normalize_cli_provider_override(kernel, req.provider, ctx.caller_cwd)
        pkg_reqs = tuple(_parse_package_spec_str(s, norm_prov) for s in req.specs)
        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.install(
                pkg_reqs,
                force=req.force,
                ignore_sha256=req.ignore_sha256,
                offline=req.offline,
                cancel_token=ctx.cancel_token,
            ),
        )
        return SystemResultView("Package installation completed.", DataclassCodec.encode_object(report))

    @task(
        cli="update",
        name="update",
        summary="Upgrade installed module(s) within major version bounds with core-first ordering",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.GATED,
    )
    def update_packages(self, req: PackageUpdateInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖同主版升級->回View"""
        verify_control_plane_mutation_access("update packages")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        target_mods = tuple(ModuleId(m) for m in req.modules)
        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.update(
                target_mods,
                provider=_normalize_cli_provider_override(kernel, req.provider, ctx.caller_cwd),
                ignore_sha256=req.ignore_sha256,
                offline=req.offline,
                cancel_token=ctx.cancel_token,
            ),
        )
        return SystemResultView("Package update completed.", DataclassCodec.encode_object(report))

    @task(
        cli="restore",
        name="restore",
        summary="Restore all modules declared in yscb.config.json including pruned same-triplet fallback",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.GATED,
    )
    def restore_packages(self, req: PackageRestoreInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->推算多餘並還原->回View"""
        verify_control_plane_mutation_access("restore packages")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)

        def _resolve_restore_pruned() -> Sequence[ModuleId]:
            try:
                kernel.config_store.reload()
                desired_restore = set(kernel.config_store.load_host_config().installed_modules.keys())
            except YscbError:
                raise
            except (OSError, ValueError) as exc:
                raise YscbError(
                    ErrorCode.CONFIG_INVALID,
                    f"Cannot load host configuration before restore: {safe_exception_summary(exc)}",
                ) from exc
            cur_disk_mods = set(discover_installed_manifests_map(kernel.yscb_root).keys())
            return tuple(sorted(cur_disk_mods - desired_restore - {CORE_MODULE_ID}, key=lambda m: m.value))

        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.restore(
                provider=_normalize_cli_provider_override(kernel, req.provider, ctx.caller_cwd),
                force=req.force,
                ignore_sha256=req.ignore_sha256,
                offline=req.offline,
                cancel_token=ctx.cancel_token,
            ),
            pre_removing_resolver=_resolve_restore_pruned,
            force_core_mutated=req.force,
        )
        return SystemResultView("Workspace modules restored.", DataclassCodec.encode_object(report))

    @task(
        cli="remove",
        name="remove",
        aliases=("rm",),
        summary="Uninstall module(s) while preserving config and storage",
        usage_pros=("移除不再使用之擴充模組",),
        usage_cons=("若欲連同設定與資料永久清除，請改由人類終端執行 critical 指令 yscb purge",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.GATED,
    )
    def remove_packages(self, req: PackageRemoveInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖卸載留資料->回View"""
        verify_control_plane_mutation_access("remove packages")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        mods = tuple(ModuleId(m) for m in req.modules)
        p_level = _installer.PurgeLevel.CLEAN if req.clean else _installer.PurgeLevel.NONE
        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.remove(mods, purge_level=p_level, force=req.force),
            removing_modules=mods,
            force_remove=req.force,
        )
        return SystemResultView("Module removal completed.", DataclassCodec.encode_object(report))

    @task(
        cli="purge",
        name="purge",
        summary="Uninstall module(s) and permanently erase all five config/cache/storage data spaces",
        usage_pros=("徹底清除廢棄模組及其全部本地與共享資料空間",),
        usage_cons=("屬不可逆高危操作，僅允許人類互動終端親自輸入確認詞執行",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CRITICAL,
    )
    def purge_packages(self, req: PackagePurgeInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖卸載清5空間->回View"""
        verify_control_plane_mutation_access("purge packages")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        mods = tuple(ModuleId(m) for m in req.modules)
        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.remove(mods, purge_level=_installer.PurgeLevel.PURGE, force=req.force),
            removing_modules=mods,
            force_remove=req.force,
        )
        return SystemResultView("Module purge completed.", DataclassCodec.encode_object(report))

    @task(
        cli="rollback",
        name="rollback",
        summary="Restore SnapshotVault configuration and rematerialize modules from local mirror",
        usage_pros=("於升級異常時離線秒級還原工作區組態與模組版本",),
        usage_cons=("屬全域狀態回溯高危指令，僅限人類互動終端確認執行",),
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CRITICAL,
    )
    def rollback_workspace(self, req: PackageRollbackInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->比對快照交易還原->回View"""
        verify_control_plane_mutation_access("rollback workspace")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)

        def _resolve_rollback_removed() -> Sequence[ModuleId]:
            try:
                snaps = kernel.snapshot_vault.list_snapshots()
                target_sid = req.snapshot_id if req.snapshot_id is not None else (snaps[0].snapshot_id if snaps else None)
                if target_sid is None:
                    return ()
                snap_cfg_hp = try_resolve_contained_subpath(kernel.yscb_root, ".snapshots", target_sid, "payload", "host", "yscb.config.json")
                if snap_cfg_hp is None or is_symlink_or_reparse(str(snap_cfg_hp)):
                    return ()
                raw_sc = read_nofollow_regular_bytes(str(snap_cfg_hp), max_bytes=MAX_JSON_FILE_BYTES)
                if raw_sc is None:
                    return ()
                sc_doc = strict_parse_json_object(raw_sc.decode("utf-8"))
                raw_im = sc_doc.get("installed_modules")
                if not isinstance(raw_im, Mapping):
                    return ()
                desired_rb = {ModuleId(str(k)) for k in raw_im.keys() if type(k) is str}
                cur_all = set(discover_installed_manifests_map(kernel.yscb_root).keys()) | set(
                    kernel.config_store.load_host_config().installed_modules.keys()
                )
                return tuple(sorted(cur_all - desired_rb - {CORE_MODULE_ID}, key=lambda m: m.value))
            except (OSError, UnicodeDecodeError, ValueError, YscbError):
                return ()

        report = _execute_package_transaction(
            kernel,
            ctx,
            lambda: kernel.package_engine.rollback(req.snapshot_id),
            pre_removing_resolver=_resolve_rollback_removed,
        )
        return SystemResultView("Workspace rollback completed.", DataclassCodec.encode_object(report))
