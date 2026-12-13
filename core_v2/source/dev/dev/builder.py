"""Dev 2.0 確定性契約建置引擎（純 ScopedVfs + zipfile + core.compile_contracts）。

職責邊界：委派 core.compile_contracts 驗證清單並編譯三份靜態契約，記憶體組裝跨平台確定性
.build.zip（ZipInfo.create_system = 3），零源碼樹污染與失敗前不破壞既有 .build/ 產物。
"""

from __future__ import annotations

import fnmatch
import hashlib
import io
import json
from pathlib import PurePosixPath
from typing import Final, Mapping, Sequence
import zipfile

from core.surface.sdk import ErrorCode, TaskContext, YscbError
from core.surface.sdk.advanced import JsonValue, ModuleId

from .models import (
    CORE_COMPILE_CONTRACTS_REF,
    BuildModuleInput,
    BuildModuleOutput,
    BuiltModuleRecord,
    CompileContractsRequest,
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
)
_GENERATED_CONTRACT_PATHS: Final[frozenset[str]] = frozenset(
    {
        "tasks.index.json",
        "config.schema.json",
        "contributes/_schema.json",
    }
)


def _parse_ignore_patterns(raw_text: str) -> tuple[str, ...]:
    """解析 .yscbignore 規則（@build 建置期保留 tests/ 目錄）。"""
    patterns: list[str] = []
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line in ("tests", "tests/"):
            continue
        patterns.append(line)
    return tuple(patterns)


def _is_excluded_rel_path(rel_posix: str, patterns: Sequence[str]) -> bool:
    """檢查相對 POSIX 路徑是否命中任一排除樣式（支援目錄段與副檔名通配）。"""
    pure = PurePosixPath(rel_posix)
    parts = pure.parts
    for pat in patterns:
        dir_only = pat.endswith("/")
        clean = pat.rstrip("/").lstrip("/")
        if not clean:
            continue
        if "/" in clean:
            if dir_only:
                if rel_posix == clean or rel_posix.startswith(clean + "/"):
                    return True
            elif fnmatch.fnmatch(rel_posix, clean):
                return True
        else:
            check_parts = parts[:-1] if dir_only else parts
            if any(fnmatch.fnmatch(seg, clean) for seg in check_parts):
                return True
    return False


def _discover_source_modules(ctx: TaskContext) -> tuple[str, ...]:
    """掃描 module.source:// 下所有含 manifest.json 之子目錄，依模組 ID 字典序回傳。"""
    if not ctx.vfs.exists("module.source://"):
        return ()
    found: list[str] = []
    for entry_uri in ctx.vfs.iter_entries("module.source://", recursive=False):
        st = ctx.vfs.stat(entry_uri)
        if not st.exists or not st.is_dir:
            continue
        mod_name = entry_uri.name
        if not mod_name:
            continue
        if ctx.vfs.exists(f"module.source://{mod_name}/manifest.json"):
            found.append(mod_name)
    return tuple(sorted(found))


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


def _build_single_module(ctx: TaskContext, mod_id: str, *, clean: bool) -> BuiltModuleRecord:
    """建置單一源碼模組為 module.build://<mod>/<ver>.build.zip（失敗時不清除既有產物）。"""
    src_root = f"module.source://{mod_id}"
    if not ctx.vfs.exists(src_root) or not ctx.vfs.stat(src_root).is_dir:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Module source directory not found: {src_root}",
        )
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

    ignore_patterns: list[str] = list(_BUILTIN_BUILD_EXCLUDES)
    ignore_uri = f"{src_root}/.yscbignore"
    if ctx.vfs.exists(ignore_uri) and not ctx.vfs.stat(ignore_uri).is_dir:
        ignore_patterns.extend(_parse_ignore_patterns(ctx.vfs.read_text(ignore_uri)))

    archive_files: dict[str, bytes] = {}
    prefix = f"{mod_id}/"
    for entry_uri in ctx.vfs.iter_entries(src_root, recursive=True):
        st = ctx.vfs.stat(entry_uri)
        if not st.exists or st.is_dir:
            continue
        rel_full = entry_uri.rel_path
        if not rel_full.startswith(prefix):
            continue
        rel_posix = rel_full[len(prefix) :]
        if not rel_posix or rel_posix in _GENERATED_CONTRACT_PATHS:
            continue
        if _is_excluded_rel_path(rel_posix, ignore_patterns):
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
    digest = hashlib.sha256(zip_bytes).hexdigest()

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
        file_count=len(archive_files),
        compiled_with=compiled.compiled_with,
        contracts=tuple(emitted_contracts),
    )


def build_modules(ctx: TaskContext, req: BuildModuleInput) -> BuildModuleOutput:
    """入 TaskContext 與 BuildModuleInput -> 單一或全量建置源碼模組 -> 回 BuildModuleOutput。"""
    clean_name = req.name.strip() if isinstance(req.name, str) else ""
    if bool(clean_name) == bool(req.all):
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            "Specify either a module name or --all, but not both.",
            remediation="Run 'yscb dev build <module>' or 'yscb dev build --all'.",
        )
    if req.all:
        targets = _discover_source_modules(ctx)
        if not targets:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                "No buildable modules (containing manifest.json) found under module.source://.",
            )
        records: list[BuiltModuleRecord] = []
        for mod_id in targets:
            try:
                records.append(_build_single_module(ctx, mod_id, clean=not req.no_clean))
            except YscbError as exc:
                records.append(BuiltModuleRecord(module_id=mod_id, ok=False, error=exc.detail.message))
        return BuildModuleOutput(results=tuple(records))

    try:
        mid = ModuleId(clean_name)
    except ValueError as exc:
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"Invalid module name '{clean_name}': {exc}",
        ) from exc
    rec = _build_single_module(ctx, mid.value, clean=not req.no_clean)
    return BuildModuleOutput(results=(rec,))
