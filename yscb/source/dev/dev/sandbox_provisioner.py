"""Dev 2.0 測試沙盒模板配給與滾動清理引擎（以 ScopedVfs 為主介面、本檔零靜態規則豁免，暫存沙盒快路徑委派 dev/testing/sandbox.py）。

職責邊界：於 `cache://dev/sandboxes/<run_id>/` 建立單模組閉包模板工作台（`core` + 遞迴
`dependencies` + 宿主已安裝 `optional` + 受測 `@build.zip` 解包）、為需要層級 1 沙盒之
Worker 複製複本，以及依測試結果執行通過即刪、失敗滾動保留（預設 3 份）與 `--all` 全綠清空。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import PurePosixPath
import platform
import re
import sys
from typing import Final, Mapping, Optional, Sequence
import zipfile

from core.surface.sdk import Empty, ErrorCode, HostPath, TaskContext, TaskRef, YscbError
from core.surface.sdk.advanced import JsonValue

from .testing.sandbox import (
    fast_copy_host_tree,
    fast_extract_zip_bytes,
    fast_materialize_shadow_venv,
    safe_rmtree_sandbox,
)

SANDBOX_BASE_URI: Final[str] = "cache://dev/sandboxes"
_COPY_SKIP_SEGMENTS: Final[frozenset[str]] = frozenset({"__pycache__", ".git", ".pytest_cache"})
_COPY_SKIP_SUFFIXES: Final[tuple[str, ...]] = (".pyc", ".pyo")
_PEP503_SEP_RE: Final[re.Pattern[str]] = re.compile(r"[-_.]+")
_PEP440_SPACE_RE: Final[re.Pattern[str]] = re.compile(r"^(===|~=|==|!=|<=|>=|<|>)\s+")
_ENV_GROUP_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_-]+$")
_IS_WIN: Final[bool] = sys.platform == "win32"


@dataclass(frozen=True, slots=True)
class _CoreEnvListReply:
    """`core.env.list` 回傳之精簡契約投影。"""

    summary: str = ""
    data: Mapping[str, JsonValue] = field(default_factory=dict)
    code: int = 0


_CORE_ENV_LIST_REF: Final[TaskRef[Empty, _CoreEnvListReply]] = TaskRef(
    "core.env.list", Empty, _CoreEnvListReply
)


@dataclass(frozen=True, slots=True)
class Tier1VenvMirrorSpec:
    """宿主已就緒 Tier 1 虛擬環境之唯讀映射規格（供測試沙盒建立輕量影子 venv）。"""

    env_dirname: str
    metadata: Mapping[str, JsonValue]
    host_site_packages_dirs: tuple[HostPath, ...]
    host_python_phys: HostPath
    is_target_group: bool = False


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
    tier1_python_host_path: Optional[HostPath] = None
    tier1_venv_specs: tuple[Tier1VenvMirrorSpec, ...] = ()


def _should_skip_copy_rel(rel_posix: str) -> bool:
    parts = PurePosixPath(rel_posix).parts
    if any(seg in _COPY_SKIP_SEGMENTS for seg in parts):
        return True
    return rel_posix.endswith(_COPY_SKIP_SUFFIXES)


def _is_ephemeral_sandbox_uri(uri: str) -> bool:
    return uri == SANDBOX_BASE_URI or uri.startswith(f"{SANDBOX_BASE_URI}/")


def delete_sandbox_tree(ctx: TaskContext, target_uri: str) -> None:
    """安全刪除暫存測試沙盒目錄（含影子 venv 符號連結僅解除連結本身，絕不觸碰宿主目標）。"""
    if _is_ephemeral_sandbox_uri(target_uri):
        target_hp = ctx.vfs.try_get_physical_path(target_uri)
        if target_hp is not None:
            safe_rmtree_sandbox(target_hp.path)
            return
    if ctx.vfs.exists(target_uri):
        ctx.vfs.delete(target_uri, recursive=True)


def copy_vfs_tree(
    ctx: TaskContext,
    src_dir_uri: str,
    dst_dir_uri: str,
    *,
    skip_top_dirs: frozenset[str] = frozenset(),
    skip_rel_prefixes: tuple[str, ...] = (),
) -> int:
    """透過高速宿主沙盒複寫或純 `ScopedVfs` 遞迴複製目錄樹（略過 `__pycache__`/`.pyc`/`.git`），回傳複製檔數。"""
    if _is_ephemeral_sandbox_uri(dst_dir_uri):
        src_hp = ctx.vfs.try_get_physical_path(src_dir_uri)
        dst_hp = ctx.vfs.try_get_physical_path(dst_dir_uri)
        if src_hp is not None and dst_hp is not None:
            try:
                return fast_copy_host_tree(
                    src_hp.path,
                    dst_hp.path,
                    skip_top_dirs=skip_top_dirs,
                    skip_rel_prefixes=skip_rel_prefixes,
                    skip_segments=_COPY_SKIP_SEGMENTS,
                    skip_suffixes=_COPY_SKIP_SUFFIXES,
                )
            except OSError:
                pass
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
        if skip_rel_prefixes and any(rel_sub == p or rel_sub.startswith(f"{p}/") for p in skip_rel_prefixes):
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


def extract_zip_bytes_to_vfs(
    ctx: TaskContext,
    zip_bytes: bytes,
    dst_dir_uri: str,
    *,
    config_dst_uri: Optional[str] = None,
) -> int:
    """安全解包記憶體 Zip 位元組至目標目錄（含 Zip Slip 守門與選配 `configurable/*.tmpl` 部署剝除），回傳檔案數。"""
    if _is_ephemeral_sandbox_uri(dst_dir_uri):
        dst_hp = ctx.vfs.try_get_physical_path(dst_dir_uri)
        cfg_hp = ctx.vfs.try_get_physical_path(config_dst_uri) if config_dst_uri is not None else None
        if dst_hp is not None and (config_dst_uri is None or cfg_hp is not None):
            try:
                return fast_extract_zip_bytes(
                    zip_bytes,
                    dst_hp.path,
                    config_dst_dir=cfg_hp.path if cfg_hp is not None else None,
                )
            except ValueError as exc:
                raise YscbError(ErrorCode.SECURITY_GATED, str(exc)) from exc
    ctx.vfs.mkdir(dst_dir_uri, parents=True)
    created_dirs: set[str] = {dst_dir_uri}
    created_cfg_dirs: set[str] = set()
    extracted = 0
    with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
        for info in zf.infolist():
            rel_posix = _validate_zip_rel_path(info.filename)
            if rel_posix is None:
                continue
            if config_dst_uri is not None and (rel_posix == "configurable" or rel_posix.startswith("configurable/")):
                sub_rel = rel_posix[len("configurable/") :] if rel_posix.startswith("configurable/") else ""
                if sub_rel.endswith(".tmpl") and len(sub_rel) > len(".tmpl"):
                    target_rel = sub_rel[: -len(".tmpl")]
                    if target_rel and not target_rel.endswith("/"):
                        target_uri = f"{config_dst_uri}/{target_rel}"
                        if not ctx.vfs.exists(target_uri):
                            cfg_parent_rel = str(PurePosixPath(target_rel).parent)
                            cfg_parent_uri = (
                                f"{config_dst_uri}/{cfg_parent_rel}"
                                if cfg_parent_rel and cfg_parent_rel != "."
                                else config_dst_uri
                            )
                            if cfg_parent_uri not in created_cfg_dirs:
                                ctx.vfs.mkdir(cfg_parent_uri, parents=True)
                                created_cfg_dirs.add(cfg_parent_uri)
                            ctx.vfs.write_bytes(target_uri, zf.read(info))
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
) -> tuple[dict[str, str], list[str], list[Mapping[str, object]]]:
    """自宿主 `module://` 計算受測模組之最小依賴閉包（`core` + 遞迴 `dependencies` + 已裝 `optional`）。"""
    versions: dict[str, str] = {}
    to_copy: list[str] = []
    dep_manifests: list[Mapping[str, object]] = []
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
            dep_manifests.append(dep_mf)
            sub_deps = dep_mf.get("dependencies")
            if isinstance(sub_deps, Mapping):
                for sub_k in sorted(str(k) for k in sub_deps.keys()):
                    if sub_k not in visited:
                        queue.append((sub_k, True))
    return (versions, to_copy, dep_manifests)


def _norm_pep503(raw: str) -> str:
    return _PEP503_SEP_RE.sub("-", raw.strip()).lower()


def _parse_pip_key(raw_key: str) -> tuple[str, frozenset[str]]:
    cleaned = raw_key.strip()
    if "[" not in cleaned and "]" not in cleaned:
        return (_norm_pep503(cleaned), frozenset())
    base_part, extras_part = cleaned[:-1].split("[", 1)
    extras = frozenset(_norm_pep503(e) for e in extras_part.split(",") if e.strip())
    return (_norm_pep503(base_part), extras)


def _parse_pip_clauses(raw_ver: str) -> tuple[str, ...]:
    trimmed = raw_ver.strip()
    if not trimmed or trimmed == "*":
        return ()
    out: set[str] = set()
    for seg in trimmed.split(","):
        compact = _PEP440_SPACE_RE.sub(r"\1", seg.strip())
        if compact and compact not in ("*", "==*"):
            out.add(compact)
    return tuple(sorted(out))


def compute_tier1_env_identities(
    manifests: Sequence[Mapping[str, object]],
) -> dict[str, tuple[str, str, list[str], tuple[str, ...]]]:
    """依模組清單集合計算各 Tier 1 群組之 `(env_dirname, digest16, canonical_specs, member_ids)`。"""
    py_tag = f"py{sys.version_info.major}{sys.version_info.minor}"
    machine_lower = platform.machine().lower()
    members_by_group: dict[str, list[str]] = {}
    clauses_by_group: dict[str, dict[str, set[str]]] = {}
    extras_by_group: dict[str, dict[str, set[str]]] = {}
    for mf in manifests:
        raw_pip = mf.get("pip_dependencies")
        if not isinstance(raw_pip, Mapping) or not raw_pip:
            continue
        mod_id = str(mf.get("id", "")).strip()
        if not mod_id:
            continue
        raw_grp = mf.get("venv_group")
        grp = raw_grp.strip() if isinstance(raw_grp, str) and raw_grp.strip() else f"mod_{mod_id}"
        if _ENV_GROUP_RE.fullmatch(grp) is None:
            continue
        members_by_group.setdefault(grp, []).append(mod_id)
        g_cls = clauses_by_group.setdefault(grp, {})
        g_ext = extras_by_group.setdefault(grp, {})
        for raw_pkg, raw_ver in raw_pip.items():
            if not isinstance(raw_pkg, str) or not isinstance(raw_ver, str):
                continue
            base_pkg, pkg_extras = _parse_pip_key(raw_pkg)
            g_cls.setdefault(base_pkg, set()).update(_parse_pip_clauses(raw_ver))
            g_ext.setdefault(base_pkg, set()).update(pkg_extras)
    result: dict[str, tuple[str, str, list[str], tuple[str, ...]]] = {}
    for grp, mids in sorted(members_by_group.items()):
        g_cls = clauses_by_group[grp]
        g_ext = extras_by_group[grp]
        specs = [
            f"{b}{('[' + ','.join(sorted(g_ext[b])) + ']') if g_ext.get(b) else ''}{','.join(sorted(g_cls[b]))}"
            for b in sorted(g_cls)
        ]
        payload = {"canonical_pip_specs": specs, "machine": machine_lower, "platform": sys.platform, "py_tag": py_tag}
        raw_json = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        digest16 = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()[:16]
        result[grp] = (f"{grp}_{py_tag}_{digest16}", digest16, specs, tuple(sorted(mids)))
    return result


_SHADOW_VENV_CREATE_SCRIPT: Final[str] = (
    "import os, sys, venv\n"
    "class _NoSymlinkEnvBuilder(venv.EnvBuilder):\n"
    "    def ensure_directories(self, env_dir):\n"
    "        if not self.symlinks and sys.platform != 'win32':\n"
    "            os.makedirs(os.path.join(os.fspath(env_dir), 'lib64'), exist_ok=True)\n"
    "        return super().ensure_directories(env_dir)\n"
    "dst = sys.argv[1]\n"
    "_NoSymlinkEnvBuilder(system_site_packages=False, clear=False, symlinks=False, upgrade=False, with_pip=False).create(dst)\n"
)


def _parse_valid_site_packages(sp_dirs_raw: object) -> tuple[HostPath, ...]:
    if not isinstance(sp_dirs_raw, (list, tuple)):
        return ()
    parsed: list[HostPath] = []
    seen: set[str] = set()
    for raw_sp in sp_dirs_raw:
        if not isinstance(raw_sp, str) or not raw_sp.strip():
            continue
        try:
            sp_hp = HostPath(raw_sp)
        except ValueError:
            continue
        sp_key = str(sp_hp)
        if sp_key not in seen:
            seen.add(sp_key)
            parsed.append(sp_hp)
    return tuple(parsed)


def discover_tier1_venv_specs(
    ctx: TaskContext,
    target_mod: str,
    closure_manifests: Sequence[Mapping[str, object]],
) -> tuple[Tier1VenvMirrorSpec, ...]:
    """透過授權內核任務 `core.env.list` 查找與閉包相符且已就緒之 Tier 1 虛擬環境規格；缺漏即拋明確錯誤。"""
    identities = compute_tier1_env_identities(closure_manifests)
    if not identities:
        return ()
    outcome = ctx.call(_CORE_ENV_LIST_REF, Empty())
    raw_envs = outcome.value.data.get("environments") if (outcome.ok and outcome.value is not None) else None
    env_items: list[Mapping[str, JsonValue]] = (
        [item for item in raw_envs if isinstance(item, Mapping)]
        if isinstance(raw_envs, (list, tuple))
        else []
    )

    current_py_tag = f"py{sys.version_info.major}{sys.version_info.minor}"
    current_platform_tag = f"{sys.platform}_{platform.machine().lower()}"
    py_exe_rel = "Scripts/python.exe" if _IS_WIN else "bin/python"
    found: list[Tier1VenvMirrorSpec] = []
    for grp, (dirname, digest16, specs, mids) in identities.items():
        matched_rec: Optional[Mapping[str, JsonValue]] = None
        matched_priority = -1
        for item in env_items:
            meta_raw = item.get("metadata")
            if not isinstance(meta_raw, Mapping):
                continue
            if (
                meta_raw.get("complete") is not True
                or meta_raw.get("group") != grp
                or meta_raw.get("py_tag") != current_py_tag
                or meta_raw.get("platform_tag") != current_platform_tag
            ):
                continue
            env_dir_raw = item.get("env_dir")
            if not isinstance(env_dir_raw, str) or not env_dir_raw:
                continue
            if not _parse_valid_site_packages(item.get("site_packages_dirs")):
                continue
            bound_raw = item.get("bound_modules")
            bound_mods = (
                {str(m) for m in bound_raw if isinstance(m, str)}
                if isinstance(bound_raw, (list, tuple))
                else set()
            )
            exact_hash = meta_raw.get("env_hash") == digest16
            member_bound = (target_mod in bound_mods and target_mod in mids) or any(m in bound_mods for m in mids)
            if not exact_hash and not member_bound:
                continue
            priority = 2 if exact_hash else (1 if (target_mod in bound_mods and target_mod in mids) else 0)
            if priority > matched_priority:
                matched_priority = priority
                matched_rec = item

        if matched_rec is None:
            rep_mod = target_mod if target_mod in mids else mids[0]
            raise YscbError(
                ErrorCode.ENV_BUILD_FAILED,
                f"Tier 1 environment for module '{rep_mod}' (group '{grp}') is not ready. "
                f"Run 'yscb env repair {rep_mod}' to build it.",
                remediation=f"Run 'yscb env repair {rep_mod}' to build it.",
            )

        env_dir_str = str(matched_rec["env_dir"])
        sp_hps = _parse_valid_site_packages(matched_rec.get("site_packages_dirs"))
        meta_raw_m = matched_rec["metadata"]
        if not isinstance(meta_raw_m, Mapping):
            continue
        try:
            py_hp = HostPath(f"{env_dir_str}/{py_exe_rel}")
        except ValueError as exc:
            rep_mod = target_mod if target_mod in mids else mids[0]
            raise YscbError(
                ErrorCode.ENV_BUILD_FAILED,
                f"Tier 1 environment for module '{rep_mod}' (group '{grp}') has invalid interpreter path: {exc}",
                remediation=f"Run 'yscb env repair {rep_mod}' to rebuild it.",
            ) from exc

        shadow_meta: dict[str, JsonValue] = dict(meta_raw_m)
        shadow_meta["env_hash"] = digest16
        shadow_meta["pip_specs"] = list(specs)
        found.append(
            Tier1VenvMirrorSpec(
                env_dirname=dirname,
                metadata=shadow_meta,
                host_site_packages_dirs=sp_hps,
                host_python_phys=py_hp,
                is_target_group=(target_mod in mids),
            )
        )
    return tuple(found)


def materialize_shadow_venvs(
    ctx: TaskContext,
    yscb_dir_uri: str,
    specs: Sequence[Tier1VenvMirrorSpec],
) -> None:
    """於沙盒 `.venv/` 建立輕量影子 venv（優先免子行程零拷貝投影，降級回 `_NoSymlinkEnvBuilder` + `.pth`）。"""
    if not specs:
        return
    venv_root_uri = f"{yscb_dir_uri}/.venv"
    ctx.vfs.mkdir(venv_root_uri, parents=True)
    venv_root_hp = ctx.vfs.try_get_physical_path(venv_root_uri)
    if venv_root_hp is None:
        return
    site_rel = "Lib/site-packages" if _IS_WIN else f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
    for spec in specs:
        dst_env_uri = f"{venv_root_uri}/{spec.env_dirname}"
        dst_env_path = venv_root_hp.path / spec.env_dirname
        try:
            fast_ok = fast_materialize_shadow_venv(
                dst_env_path,
                metadata=spec.metadata,
                host_site_packages_dirs=tuple(sp.path for sp in spec.host_site_packages_dirs),
                host_python_path=spec.host_python_phys.path,
            )
        except OSError:
            fast_ok = False
        if fast_ok:
            continue
        safe_rmtree_sandbox(dst_env_path)
        dst_env_arg = f"{venv_root_hp}/{spec.env_dirname}"
        proc = ctx.run_process(
            (sys.executable, "-c", _SHADOW_VENV_CREATE_SCRIPT, dst_env_arg),
            cwd=yscb_dir_uri,
            timeout_sec=60.0,
        )
        if proc.timed_out or proc.returncode != 0:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Failed to materialize shadow Tier 1 venv '{spec.env_dirname}' (rc={proc.returncode}): "
                f"{(proc.stderr.strip() or proc.stdout.strip())[:300]}",
            )
        ctx.vfs.write_json(f"{dst_env_uri}/.yscb_env_meta.json", dict(spec.metadata))
        pth_lines = "".join(
            f"import site; site.addsitedir({str(sp)!r})\n"
            for sp in spec.host_site_packages_dirs
        )
        ctx.vfs.write_text(f"{dst_env_uri}/{site_rel}/_yscb_host_venv.pth", pth_lines)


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
    dep_versions, dep_ids, dep_manifests = _collect_dependency_closure(ctx, mod_id, target_manifest)
    closure_manifests: list[Mapping[str, object]] = [target_manifest, *dep_manifests]
    tier1_specs = discover_tier1_venv_specs(ctx, mod_id, closure_manifests)
    tier1_py: Optional[HostPath] = None
    for sp in tier1_specs:
        if sp.is_target_group:
            tier1_py = sp.host_python_phys
            break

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

    extract_zip_bytes_to_vfs(ctx, zip_bytes, f"{mods_uri}/{mod_id}", config_dst_uri=f"{yscb_uri}/config/{mod_id}")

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
    if tier1_specs:
        materialize_shadow_venvs(ctx, yscb_uri, tier1_specs)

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
        tier1_python_host_path=tier1_py,
        tier1_venv_specs=tier1_specs,
    )


def clone_template_for_worker(
    ctx: TaskContext,
    template_uri: str,
    worker_uri: str,
    *,
    tier1_venv_specs: Sequence[Tier1VenvMirrorSpec] = (),
) -> HostPath:
    """從單模組模板複製獨立 Worker 工作台沙盒，回傳實體 `HostPath`。"""
    skip_prefixes = ("host/.yscb/.venv",) if tier1_venv_specs else ()
    copy_vfs_tree(ctx, template_uri, worker_uri, skip_rel_prefixes=skip_prefixes)
    if tier1_venv_specs:
        materialize_shadow_venvs(ctx, f"{worker_uri}/host/.yscb", tier1_venv_specs)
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
            delete_sandbox_tree(ctx, passed_u)
        if ctx.vfs.exists(run_root_uri):
            for entry in list(ctx.vfs.iter_entries(run_root_uri, recursive=False)):
                if entry.name.startswith(("_template_", "_meta")):
                    delete_sandbox_tree(ctx, str(entry))

    if not failed_worker_uris and not keep_all:
        delete_sandbox_tree(ctx, run_root_uri)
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
            delete_sandbox_tree(ctx, str(entry))
        return
    limit = max(1, max_kept_sandboxes)
    run_dirs: list[tuple[str, str]] = []
    for entry in ctx.vfs.iter_entries(SANDBOX_BASE_URI, recursive=False):
        st = ctx.vfs.stat(entry)
        if st.exists and st.is_dir:
            run_dirs.append((entry.name, str(entry)))
    run_dirs.sort(key=lambda item: item[0], reverse=True)
    for _name, old_uri in run_dirs[limit:]:
        delete_sandbox_tree(ctx, old_uri)
