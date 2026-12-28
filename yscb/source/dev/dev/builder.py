"""Dev 2.0 確定性契約建置引擎（純 ScopedVfs + zipfile + core.compile_contracts）。

職責邊界：委派 core.compile_contracts 驗證清單並編譯三份靜態契約，記憶體組裝跨平台確定性
.build.zip（ZipInfo.create_system = 3），零源碼樹污染與失敗前不破壞既有 .build/ 產物。
"""

from __future__ import annotations

import hashlib
import io
import json
from typing import Final, Mapping, Optional
import zipfile

from core.surface.sdk import ErrorCode, ProgressEvent, TaskContext, YscbError
from core.surface.sdk.advanced import JsonValue, ModuleId

from ._prof import prof_scope

from .checker import (
    _LazyPyAuditDiskCache,
    _walk_source_files_pruned,
    check_single_module,
    validate_check_config,
)
from .discovery import discover_source_modules, parse_ignore_patterns
from .models import (
    CORE_COMPILE_CONTRACTS_REF,
    BuildModuleInput,
    BuildModuleOutput,
    BuiltModuleRecord,
    CheckConfig,
    CheckFinding,
    CompileContractsReply,
    CompileContractsRequest,
    DevConfig,
)

_DETERMINISTIC_ZIP_DATE: Final[tuple[int, int, int, int, int, int]] = (2020, 1, 1, 0, 0, 0)
_BUILTIN_BUILD_EXCLUDES: Final[tuple[str, ...]] = (
    "__pycache__",
    "*.pyc",
    "*.pyo",
    ".git",
    ".DS_Store",
    ".pytest_cache",
    "*.egg-info",
    ".yscbignore",
    ".changes",
)
_RELEASE_EXTRA_EXCLUDES: Final[tuple[str, ...]] = ("tests/",)
MAX_RELEASE_PACKAGE_BYTES: Final[int] = 20 * 1024 * 1024
_GENERATED_CONTRACT_PATHS: Final[frozenset[str]] = frozenset(
    {
        "tasks.index.json",
        "config.schema.json",
        "contributes/_schema.json",
    }
)


def _thaw_json(val: JsonValue) -> object:
    """將 DataclassCodec 解碼後之唯讀 MappingProxyType / tuple 遞迴轉回標準 JSON 可序列化容器。"""
    if isinstance(val, Mapping):
        return {str(k): _thaw_json(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_thaw_json(item) for item in val]
    return val


def _encode_deterministic_json(obj: Mapping[str, JsonValue]) -> bytes:
    """以排序鍵與穩定 LF 縮排輸出 UTF-8 JSON 位元組。"""
    return (json.dumps(_thaw_json(obj), indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def package_module_zip_bytes(
    ctx: TaskContext,
    mod_id: str,
    *,
    for_release: bool,
    run_check: bool,
    sibling_modules: frozenset[str],
    check_config: Optional[CheckConfig],
    report_sub_stages: bool = False,
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]] = None,
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]] = None,
    lazy_disk_cache: Optional[_LazyPyAuditDiskCache] = None,
) -> tuple[bytes, CompileContractsReply, str, tuple[str, ...], int]:
    """編譯模組三契約並於記憶體組裝確定性 Zip（for_release=True 時排除 tests/ 並強制 ≤ 20 MiB）。"""
    src_root = f"module.source://{mod_id}"
    if not ctx.vfs.exists(src_root) or not ctx.vfs.stat(src_root).is_dir:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Module source directory not found: {src_root}",
        )
    if run_check:
        if report_sub_stages:
            ctx.report_progress(
                ProgressEvent(phase="check", completed=0, total=3, message=f"{mod_id}: running pre-build check")
            )
        with prof_scope(ctx, "Dev/BuildPreCheck"):
            report = check_single_module(
                ctx,
                mod_id,
                static_only=True,
                strict=False,
                sibling_modules=sibling_modules,
                check_config=check_config,
                py_audit_cache=py_audit_cache,
                py_stat_memo=py_stat_memo,
                lazy_disk_cache=lazy_disk_cache,
            )
        if not report.ok:
            first_msg = report.issues[0].message if report.issues else "static compliance check failed"
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Pre-build static check failed for '{mod_id}' ({report.fail_count} fail(s)): {first_msg}",
                remediation=f"Run 'yscb dev check {mod_id}' for full diagnostics or pass --no-check to bypass.",
            )
    if report_sub_stages:
        ctx.report_progress(
            ProgressEvent(phase="contracts", completed=1, total=3, message=f"{mod_id}: compiling contracts")
        )
    with prof_scope(ctx, "Dev/BuildCompileContracts"):
        outcome = ctx.call(
            CORE_COMPILE_CONTRACTS_REF,
            CompileContractsRequest(module_id=mod_id, source_uri=src_root),
        )
    if not outcome.ok or outcome.value is None:
        err = outcome.error
        if err is not None:
            raise YscbError(err.code, err.message, remediation=err.remediation)
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Failed to compile contracts for module '{mod_id}'.")
    compiled = outcome.value

    if report_sub_stages:
        ctx.report_progress(
            ProgressEvent(phase="pack", completed=2, total=3, message=f"{mod_id}: packaging archive")
        )

    with prof_scope(ctx, "Dev/BuildPackZip"):
        ignore_patterns: list[str] = list(_BUILTIN_BUILD_EXCLUDES)
        if for_release:
            ignore_patterns.extend(_RELEASE_EXTRA_EXCLUDES)
        ignore_uri = f"{src_root}/.yscbignore"
        if ctx.vfs.exists(ignore_uri) and not ctx.vfs.stat(ignore_uri).is_dir:
            ignore_patterns.extend(parse_ignore_patterns(ctx.vfs.read_text(ignore_uri)))

        archive_files: dict[str, bytes] = {}
        for rel_posix, entry_uri in _walk_source_files_pruned(ctx, src_root, mod_id, ignore_patterns):
            if rel_posix in _GENERATED_CONTRACT_PATHS:
                continue
            archive_files[rel_posix] = ctx.vfs.read_bytes(entry_uri)

        emitted_contracts: list[str] = ["tasks.index.json"]
        archive_files["tasks.index.json"] = _encode_deterministic_json(compiled.tasks_index)
        if compiled.config_schema is not None:
            archive_files["config.schema.json"] = _encode_deterministic_json(compiled.config_schema)
            emitted_contracts.append("config.schema.json")
        if compiled.contributes_schema is not None:
            archive_files["contributes/_schema.json"] = _encode_deterministic_json(compiled.contributes_schema)
            emitted_contracts.append("contributes/_schema.json")

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arcname in sorted(archive_files.keys()):
                zinfo = zipfile.ZipInfo(filename=arcname, date_time=_DETERMINISTIC_ZIP_DATE)
                zinfo.compress_type = zipfile.ZIP_DEFLATED
                zinfo.create_system = 3
                zinfo.external_attr = 0o644 << 16
                zf.writestr(zinfo, archive_files[arcname])
        zip_bytes = buf.getvalue()
        if for_release and len(zip_bytes) > MAX_RELEASE_PACKAGE_BYTES:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Release package for '{mod_id}' exceeds {MAX_RELEASE_PACKAGE_BYTES} bytes limit ({len(zip_bytes)} bytes).",
            )
        digest = hashlib.sha256(zip_bytes).hexdigest()
    return (zip_bytes, compiled, digest, tuple(emitted_contracts), len(archive_files))


def _build_single_module(
    ctx: TaskContext,
    mod_id: str,
    *,
    clean: bool,
    release: bool = False,
    run_check: bool,
    sibling_modules: frozenset[str],
    check_config: Optional[CheckConfig],
    report_sub_stages: bool = False,
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]] = None,
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]] = None,
    lazy_disk_cache: Optional[_LazyPyAuditDiskCache] = None,
) -> BuiltModuleRecord:
    """建置單一源碼模組為開發包（module.build://）或無副作用正式包（module.release://）；失敗不清除既有產物。"""
    zip_bytes, compiled, digest, emitted_contracts, file_count = package_module_zip_bytes(
        ctx,
        mod_id,
        for_release=release,
        run_check=run_check,
        sibling_modules=sibling_modules,
        check_config=check_config,
        report_sub_stages=report_sub_stages,
        py_audit_cache=py_audit_cache,
        py_stat_memo=py_stat_memo,
        lazy_disk_cache=lazy_disk_cache,
    )

    if release:
        # --release writes deterministic clean zip to module.release:// without touching index.json or old zips.
        release_dir_uri = f"module.release://{mod_id}"
        archive_uri = f"{release_dir_uri}/{compiled.version}.zip"
        ctx.vfs.mkdir(release_dir_uri, parents=True)
        ctx.vfs.write_bytes_through_readonly(archive_uri, zip_bytes)
    else:
        build_dir_uri = f"module.build://{mod_id}"
        archive_uri = f"{build_dir_uri}/{compiled.version}.build.zip"
        ctx.vfs.mkdir(build_dir_uri, parents=True)
        if clean:
            for old_uri in list(ctx.vfs.iter_entries(build_dir_uri, recursive=False)):
                if str(old_uri) != archive_uri:
                    ctx.vfs.delete(old_uri, recursive=True)
        ctx.vfs.write_bytes(archive_uri, zip_bytes)

    return BuiltModuleRecord(
        module_id=compiled.module_id,
        ok=True,
        version=compiled.version,
        tier=compiled.tier,
        archive_uri=archive_uri,
        sha256=digest,
        file_count=file_count,
        compiled_with=compiled.compiled_with,
        contracts=emitted_contracts,
    )


def build_modules(
    ctx: TaskContext,
    req: BuildModuleInput,
    *,
    py_audit_cache: Optional[dict[tuple[object, ...], tuple[CheckFinding, ...]]] = None,
    py_stat_memo: Optional[dict[tuple[str, str], tuple[int, int, int, str]]] = None,
) -> BuildModuleOutput:
    """入 TaskContext 與 BuildModuleInput -> 單一或全量建置源碼模組 -> 回 BuildModuleOutput。"""
    clean_name = req.name.strip() if isinstance(req.name, str) else ""
    if bool(clean_name) == bool(req.all):
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            "Specify either a module name or --all, but not both.",
            remediation="Run 'yscb dev build <module>' or 'yscb dev build --all'.",
        )
    run_check = not req.no_check
    check_cfg: Optional[CheckConfig] = None
    if run_check:
        check_cfg = ctx.load_config(DevConfig).check
        _ = validate_check_config(check_cfg)
    discovered = discover_source_modules(ctx)
    sibling_set = frozenset(discovered)

    if req.all:
        if not discovered:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                "No buildable modules (containing manifest.json) found under module.source://.",
            )
        total_mods = len(discovered)
        records: list[BuiltModuleRecord] = []
        shared_lazy_disk = _LazyPyAuditDiskCache() if (run_check and py_audit_cache is not None) else None
        try:
            for idx, mod_id in enumerate(discovered):
                ctx.report_progress(
                    ProgressEvent(phase="build", completed=idx, total=total_mods, message=f"building {mod_id}")
                )
                try:
                    records.append(
                        _build_single_module(
                            ctx,
                            mod_id,
                            clean=not req.no_clean,
                            release=req.release,
                            run_check=run_check,
                            sibling_modules=sibling_set,
                            check_config=check_cfg,
                            report_sub_stages=(total_mods == 1),
                            py_audit_cache=py_audit_cache,
                            py_stat_memo=py_stat_memo,
                            lazy_disk_cache=shared_lazy_disk,
                        )
                    )
                except YscbError as exc:
                    records.append(BuiltModuleRecord(module_id=mod_id, ok=False, error=exc.detail.message))
        finally:
            if shared_lazy_disk is not None:
                shared_lazy_disk.flush(ctx)
        ctx.report_progress(
            ProgressEvent(phase="build", completed=total_mods, total=total_mods, message=f"built {total_mods} module(s)")
        )
        return BuildModuleOutput(results=tuple(records))

    try:
        mid = ModuleId(clean_name)
    except ValueError as exc:
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"Invalid module name '{clean_name}': {exc}",
        ) from exc
    ctx.report_progress(ProgressEvent(phase="build", completed=0, total=1, message=f"building {mid.value}"))
    rec = _build_single_module(
        ctx,
        mid.value,
        clean=not req.no_clean,
        release=req.release,
        run_check=run_check,
        sibling_modules=sibling_set,
        check_config=check_cfg,
        report_sub_stages=True,
        py_audit_cache=py_audit_cache,
        py_stat_memo=py_stat_memo,
    )
    ctx.report_progress(ProgressEvent(phase="build", completed=1, total=1, message=f"built {mid.value}"))
    return BuildModuleOutput(results=(rec,))
