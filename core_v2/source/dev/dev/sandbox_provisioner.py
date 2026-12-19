"""Dev 2.0 測試沙盒模板配給與滾動清理引擎（100% 純 ScopedVfs、零宿主直讀與零規則豁免）。

職責邊界：於 `cache://dev/sandboxes/<run_id>/` 建立單模組閉包模板工作台（`core` + 遞迴
`dependencies` + 宿主已安裝 `optional` + 受測 `@build.zip` 解包）、為需要層級 1 沙盒之
Worker 複製複本，以及依測試結果執行通過即刪、失敗滾動保留（預設 3 份）與 `--all` 全綠清空。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import io
import json
from pathlib import PurePosixPath
from typing import Final, Mapping, Optional, Sequence
import zipfile

from core.surface.sdk import ErrorCode, HostPath, TaskContext, YscbError
from core.surface.sdk.advanced import JsonValue

SANDBOX_BASE_URI: Final[str] = "cache://dev/sandboxes"
_COPY_SKIP_SEGMENTS: Final[frozenset[str]] = frozenset({"__pycache__", ".git", ".pytest_cache"})
_COPY_SKIP_SUFFIXES: Final[tuple[str, ...]] = (".pyc", ".pyo")


@dataclass(frozen=True, slots=True)
class TemplateProvisionResult:
    """單一受測模組完成模板沙盒建置後之不可變路徑描述。"""

    module_id: str
    run_id: str
    run_root_uri: str
    template_uri: str
    template_host_path: HostPath
    modules_host_path: HostPath
    archive_uri: str
    archive_host_path: HostPath
    launcher_host_path: Optional[HostPath]


def _should_skip_copy_rel(rel_posix: str) -> bool:
    parts = PurePosixPath(rel_posix).parts
    if any(seg in _COPY_SKIP_SEGMENTS for seg in parts):
        return True
    return rel_posix.endswith(_COPY_SKIP_SUFFIXES)


def copy_vfs_tree(
    ctx: TaskContext,
    src_dir_uri: str,
    dst_dir_uri: str,
    *,
    skip_top_dirs: frozenset[str] = frozenset(),
) -> int:
    """透過純 `ScopedVfs` 遞迴複製目錄樹（略過 `__pycache__`/`.pyc`/`.git` 與選填 `skip_top_dirs`），回傳複製檔數。"""
    src_bound = ctx.vfs.bind_uri(src_dir_uri)
    src_prefix = f"{src_bound.rel_path}/" if src_bound.rel_path else ""
    ctx.vfs.mkdir(dst_dir_uri, parents=True)
    created_dirs: set[str] = {dst_dir_uri}
    copied = 0
    for entry_uri in ctx.vfs.iter_entries(src_bound, recursive=True):
        rel_full = entry_uri.rel_path
        if src_prefix:
            if not rel_full.startswith(src_prefix):
                continue
            rel_sub = rel_full[len(src_prefix) :]
        else:
            rel_sub = rel_full
        if not rel_sub or _should_skip_copy_rel(rel_sub):
            continue
        if skip_top_dirs and rel_sub.split("/", 1)[0] in skip_top_dirs:
            continue
        st = ctx.vfs.stat(entry_uri)
        if not st.exists:
            continue
        target_uri = f"{dst_dir_uri}/{rel_sub}"
        if st.is_dir:
            if target_uri not in created_dirs:
                ctx.vfs.mkdir(target_uri, parents=True)
                created_dirs.add(target_uri)
            continue
        parent_rel = str(PurePosixPath(rel_sub).parent)
        if parent_rel and parent_rel != ".":
            parent_uri = f"{dst_dir_uri}/{parent_rel}"
            if parent_uri not in created_dirs:
                ctx.vfs.mkdir(parent_uri, parents=True)
                created_dirs.add(parent_uri)
        ctx.vfs.write_bytes(target_uri, ctx.vfs.read_bytes(entry_uri))
        copied += 1
    return copied


def _validate_zip_rel_path(raw_name: str) -> Optional[str]:
    """嚴格校驗 Zip 條目相對 POSIX 路徑，阻擋 Zip Slip、絕對路徑與磁碟機前綴。"""
    norm = raw_name.replace("\\", "/")
    if norm.endswith("/"):
        return None
    if not norm or norm.startswith("/") or ":" in norm:
        raise YscbError(ErrorCode.SECURITY_GATED, f"Unsafe archive member path rejected: {raw_name!r}")
    pure = PurePosixPath(norm)
    if any(part in ("", ".", "..") for part in pure.parts):
        raise YscbError(ErrorCode.SECURITY_GATED, f"Path traversal archive member rejected: {raw_name!r}")
    return pure.as_posix()


def extract_zip_bytes_to_vfs(ctx: TaskContext, zip_bytes: bytes, dst_dir_uri: str) -> int:
    """安全解包記憶體 Zip 位元組至 `ScopedVfs` 目標目錄（含 Zip Slip 守門），回傳檔案數。"""
    ctx.vfs.mkdir(dst_dir_uri, parents=True)
    created_dirs: set[str] = {dst_dir_uri}
    extracted = 0
    with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
        for info in zf.infolist():
            rel_posix = _validate_zip_rel_path(info.filename)
            if rel_posix is None:
                continue
            parent_rel = str(PurePosixPath(rel_posix).parent)
            if parent_rel and parent_rel != ".":
                parent_uri = f"{dst_dir_uri}/{parent_rel}"
                if parent_uri not in created_dirs:
                    ctx.vfs.mkdir(parent_uri, parents=True)
                    created_dirs.add(parent_uri)
            ctx.vfs.write_bytes(f"{dst_dir_uri}/{rel_posix}", zf.read(info))
            extracted += 1
    return extracted


def _read_manifest_dict_from_zip(zip_bytes: bytes) -> dict[str, object]:
    with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
        try:
            raw_text = zf.read("manifest.json").decode("utf-8")
        except (KeyError, UnicodeDecodeError) as exc:
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Archive missing valid manifest.json: {exc}") from exc
    try:
        parsed = json.loads(raw_text)
    except ValueError as exc:
        raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Archive manifest.json is invalid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise YscbError(ErrorCode.BUSINESS_FAILURE, "Archive manifest.json root must be a JSON object.")
    return parsed


def _collect_dependency_closure(
    ctx: TaskContext,
    target_mod: str,
    target_manifest: Mapping[str, object],
) -> tuple[dict[str, str], list[str]]:
    """自宿主 `module://` 計算受測模組之最小依賴閉包（`core` + 遞迴 `dependencies` + 已裝 `optional`）。"""
    versions: dict[str, str] = {}
    to_copy: list[str] = []
    visited: set[str] = {target_mod}
    queue: list[tuple[str, bool]] = []

    if target_mod != "core":
        queue.append(("core", True))
    raw_deps = target_manifest.get("dependencies")
    if isinstance(raw_deps, Mapping):
        for dep_k in sorted(str(k) for k in raw_deps.keys()):
            queue.append((dep_k, True))
    raw_opts = target_manifest.get("optional")
    if isinstance(raw_opts, Mapping):
        for opt_k in sorted(str(k) for k in raw_opts.keys()):
            queue.append((opt_k, False))

    while queue:
        dep_id, is_required = queue.pop(0)
        if dep_id in visited:
            continue
        mf_uri = f"module://{dep_id}/manifest.json"
        if not ctx.vfs.exists(mf_uri):
            if is_required:
                raise YscbError(
                    ErrorCode.BUSINESS_FAILURE,
                    f"Required dependency '{dep_id}' for '{target_mod}' is not installed under module://{dep_id}.",
                    remediation=f"Install '{dep_id}' into the workspace before testing '{target_mod}'.",
                )
            continue
        visited.add(dep_id)
        try:
            dep_mf = json.loads(ctx.vfs.read_text(mf_uri))
        except (ValueError, YscbError) as exc:
            raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Invalid installed manifest for '{dep_id}': {exc}") from exc
        dep_ver = str(dep_mf.get("version", "0.0.0.0")) if isinstance(dep_mf, dict) else "0.0.0.0"
        versions[dep_id] = dep_ver
        to_copy.append(dep_id)
        if isinstance(dep_mf, dict):
            sub_deps = dep_mf.get("dependencies")
            if isinstance(sub_deps, Mapping):
                for sub_k in sorted(str(k) for k in sub_deps.keys()):
                    if sub_k not in visited:
                        queue.append((sub_k, True))
    return (versions, to_copy)


def find_latest_build_archive(ctx: TaskContext, mod_id: str) -> str:
    """掃描 `module.build://<mod>/` 取得既有最新 `.build.zip` URI（供 `--no-build` 模式使用）。"""
    build_dir = f"module.build://{mod_id}"
    if not ctx.vfs.exists(build_dir):
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"No pre-built archive found under '{build_dir}' for --no-build.",
            remediation=f"Run 'yscb dev build {mod_id}' first or omit --no-build.",
        )
    candidates: list[tuple[int, str]] = []
    for entry_uri in ctx.vfs.iter_entries(build_dir, recursive=False):
        st = ctx.vfs.stat(entry_uri)
        if not st.exists or st.is_dir:
            continue
        if entry_uri.name.endswith(".build.zip"):
            candidates.append((st.mtime_ns, str(entry_uri)))
    if not candidates:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"No '*.build.zip' archive found under '{build_dir}' for --no-build.",
            remediation=f"Run 'yscb dev build {mod_id}' first or omit --no-build.",
        )
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return candidates[0][1]


def provision_module_template(
    ctx: TaskContext,
    run_id: str,
    mod_id: str,
    archive_uri: str,
) -> TemplateProvisionResult:
    """於 `cache://dev/sandboxes/<run_id>/_template_<mod>/` 建置單模組閉包模板工作台。"""
    zip_bytes = ctx.vfs.read_bytes(archive_uri)
    target_manifest = _read_manifest_dict_from_zip(zip_bytes)
    target_version = str(target_manifest.get("version", "0.0.0.0"))
    dep_versions, dep_ids = _collect_dependency_closure(ctx, mod_id, target_manifest)

    run_root_uri = f"{SANDBOX_BASE_URI}/{run_id}"
    tpl_uri = f"{run_root_uri}/_template_{mod_id}"
    host_uri = f"{tpl_uri}/host"
    yscb_uri = f"{host_uri}/.yscb"
    mods_uri = f"{yscb_uri}/.modules"
    project_uri = f"{tpl_uri}/project"
    provider_uri = f"{tpl_uri}/provider"

    for dir_u in (
        project_uri,
        provider_uri,
        f"{yscb_uri}/config/core",
        f"{yscb_uri}/.build/{mod_id}",
        mods_uri,
    ):
        ctx.vfs.mkdir(dir_u, parents=True)

    for dep_id in dep_ids:
        copy_vfs_tree(ctx, f"module://{dep_id}", f"{mods_uri}/{dep_id}", skip_top_dirs=frozenset({"tests"}))

    extract_zip_bytes_to_vfs(ctx, zip_bytes, f"{mods_uri}/{mod_id}")

    archive_name = ctx.vfs.bind_uri(archive_uri).name
    ctx.vfs.write_bytes(f"{yscb_uri}/.build/{mod_id}/{archive_name}", zip_bytes)

    launcher_hp: Optional[HostPath] = None
    if ctx.vfs.exists("yscb.host://yscb.py") and not ctx.vfs.stat("yscb.host://yscb.py").is_dir:
        ctx.vfs.write_bytes(f"{host_uri}/yscb.py", ctx.vfs.read_bytes("yscb.host://yscb.py"))
        launcher_hp = ctx.vfs.try_get_physical_path("yscb.host://yscb.py")

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    installed_map: dict[str, JsonValue] = {}
    all_versions = dict(dep_versions)
    all_versions[mod_id] = target_version
    for mid_k in sorted(all_versions.keys()):
        installed_map[mid_k] = {
            "version": all_versions[mid_k],
            "installed_at": now_iso,
            "provider": "../provider",
        }
    host_cfg: dict[str, JsonValue] = {
        "yscb_root": ".yscb",
        "default_provider": "../provider",
        "installed_modules": installed_map,
    }
    ctx.vfs.write_json(f"{host_uri}/yscb.config.json", host_cfg)
    ctx.vfs.write_json(f"{yscb_uri}/config/core/config.project.json", {"project_root": "../project"})

    tpl_hp = ctx.vfs.try_get_physical_path(tpl_uri)
    mods_hp = ctx.vfs.try_get_physical_path(mods_uri)
    arch_hp = ctx.vfs.try_get_physical_path(archive_uri)
    if tpl_hp is None or mods_hp is None or arch_hp is None:
        raise YscbError(
            ErrorCode.ACCESS_DENIED,
            "Sandbox provisioning requires physical host mounts for cache://dev and module.build://.",
        )
    return TemplateProvisionResult(
        module_id=mod_id,
        run_id=run_id,
        run_root_uri=run_root_uri,
        template_uri=tpl_uri,
        template_host_path=tpl_hp,
        modules_host_path=mods_hp,
        archive_uri=archive_uri,
        archive_host_path=arch_hp,
        launcher_host_path=launcher_hp,
    )


def clone_template_for_worker(ctx: TaskContext, template_uri: str, worker_uri: str) -> HostPath:
    """從單模組模板複製獨立 Worker 工作台沙盒，回傳實體 `HostPath`。"""
    copy_vfs_tree(ctx, template_uri, worker_uri)
    worker_hp = ctx.vfs.try_get_physical_path(worker_uri)
    if worker_hp is None:
        raise YscbError(ErrorCode.ACCESS_DENIED, f"Cannot resolve physical path for worker sandbox '{worker_uri}'.")
    return worker_hp


def cleanup_single_run_sandbox(
    ctx: TaskContext,
    run_id: str,
    *,
    passed_worker_uris: Sequence[str],
    failed_worker_uris: Sequence[str],
    keep_all: bool,
) -> tuple[str, ...]:
    """清理單次執行之已通過沙盒與 `_template_*`/`_meta`，回傳該次保留之沙盒 URI 清單（不做全域修剪）。"""
    run_root_uri = f"{SANDBOX_BASE_URI}/{run_id}"
    if not keep_all:
        for passed_u in passed_worker_uris:
            if ctx.vfs.exists(passed_u):
                ctx.vfs.delete(passed_u, recursive=True)
        if ctx.vfs.exists(run_root_uri):
            for entry in list(ctx.vfs.iter_entries(run_root_uri, recursive=False)):
                if entry.name.startswith(("_template_", "_meta")):
                    ctx.vfs.delete(entry, recursive=True)

    if not failed_worker_uris and not keep_all:
        if ctx.vfs.exists(run_root_uri):
            ctx.vfs.delete(run_root_uri, recursive=True)
        return ()

    kept_list = list(failed_worker_uris)
    if keep_all:
        for pu in passed_worker_uris:
            if pu not in kept_list:
                kept_list.append(pu)
        if not kept_list and ctx.vfs.exists(run_root_uri):
            kept_list.append(run_root_uri)
    return tuple(kept_list)


def prune_sandbox_history(
    ctx: TaskContext,
    *,
    max_kept_sandboxes: int,
    flush_all_history: bool,
    keep_all: bool,
) -> None:
    """於全部目標模組完成個別清理後，執行一次性全域歷史沙盒清空或滾動修剪（`--keep-sandbox` 時略過修剪）。"""
    if keep_all or not ctx.vfs.exists(SANDBOX_BASE_URI):
        return
    if flush_all_history:
        for entry in list(ctx.vfs.iter_entries(SANDBOX_BASE_URI, recursive=False)):
            ctx.vfs.delete(entry, recursive=True)
        return
    limit = max(1, max_kept_sandboxes)
    run_dirs: list[tuple[str, str]] = []
    for entry in ctx.vfs.iter_entries(SANDBOX_BASE_URI, recursive=False):
        st = ctx.vfs.stat(entry)
        if st.exists and st.is_dir:
            run_dirs.append((entry.name, str(entry)))
    run_dirs.sort(key=lambda item: item[0], reverse=True)
    for _name, old_uri in run_dirs[limit:]:
        ctx.vfs.delete(old_uri, recursive=True)
