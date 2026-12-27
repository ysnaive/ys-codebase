"""Regular Package SDK stub bridge and Pylance stubPath/extraPaths builder."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import sys
import tomllib
from typing import Optional

from core.surface.sdk import ScopedVfs, SemanticUri, TaskContext, YscbError
from core.surface.sdk.advanced import JsonValue

from vscode_support._paths import (
    list_files_recursive,
    norm_host_posix,
    rel_posix_path,
    to_dot_rel_posix,
    zero_touch_write_bytes,
)
from vscode_support.jsonc import parse_jsonc_object


@dataclass(frozen=True, slots=True)
class StubBridgePlan:
    """Computed Pylance stub bridge state, paths, and conflict warnings."""

    bridged_modules: tuple[str, ...]
    stub_path: Optional[str]
    stub_path_conflict: bool
    extra_paths: tuple[str, ...]
    changed: bool
    warnings: tuple[str, ...]


def _discover_active_module_roots(ctx: TaskContext) -> dict[str, SemanticUri]:
    """Discover active module roots (module.source:// takes precedence over module://)."""
    roots: dict[str, SemanticUri] = {}
    for scheme in ("module.source", "module"):
        base = SemanticUri(scheme, "")
        if not ctx.vfs.exists(base):
            continue
        try:
            entries = tuple(ctx.vfs.iter_entries(base, recursive=False))
        except (OSError, YscbError):
            continue
        for ent_uri in entries:
            name = ent_uri.rel_path.rsplit("/", 1)[-1]
            if not name or name.startswith(".") or name == "__pycache__" or name in roots:
                continue
            try:
                if not ctx.vfs.stat(ent_uri).is_dir:
                    continue
            except (OSError, YscbError):
                continue
            if ctx.vfs.exists(SemanticUri(scheme, f"{name}/manifest.json")):
                roots[name] = ent_uri
    return dict(sorted(roots.items()))


def _zero_touch_empty_file(vfs: ScopedVfs, uri: SemanticUri, *, dry_run: bool) -> bool:
    """Zero-touch ensure a 0-byte marker file (such as __init__.py) via a single stat check."""
    try:
        st = vfs.stat(uri)
        if st.exists and not st.is_dir and st.size_bytes == 0:
            return False
    except (OSError, YscbError):
        pass
    if dry_run:
        return True
    vfs.write_bytes(uri, b"")
    return True


def _check_stub_path_conflicts(
    ctx: TaskContext,
    *,
    desired_stub_path: str,
    existing_settings: Mapping[str, JsonValue],
    prev_managed_stub_path: Optional[str],
) -> tuple[bool, list[str]]:
    """Detect conflicting external pyright/pyproject or non-managed settings.json stubPath entries."""
    warnings: list[str] = []
    stub_conflict = False
    ext_warn = _detect_external_pyright_stub_path(ctx, desired_stub_path)
    if ext_warn is not None:
        stub_conflict = True
        warnings.append(ext_warn)
    raw_existing_sp = existing_settings.get("python.analysis.stubPath")
    if isinstance(raw_existing_sp, str) and raw_existing_sp.strip():
        is_prev_managed = prev_managed_stub_path is not None and norm_host_posix(raw_existing_sp) == norm_host_posix(
            prev_managed_stub_path
        )
        if not is_prev_managed and norm_host_posix(raw_existing_sp) != norm_host_posix(desired_stub_path):
            stub_conflict = True
            warnings.append(
                f".vscode/settings.json sets custom python.analysis.stubPath={raw_existing_sp!r}; keeping user setting."
            )
    return (stub_conflict, warnings)


def _detect_external_pyright_stub_path(ctx: TaskContext, desired_stub_path: str) -> Optional[str]:
    """Check project://pyrightconfig.json and project://pyproject.toml for conflicting stubPath."""
    pr_uri = SemanticUri("project", "pyrightconfig.json")
    if ctx.vfs.exists(pr_uri):
        try:
            doc = parse_jsonc_object(ctx.vfs.read_bytes(pr_uri).decode("utf-8"))
            raw_sp = doc.get("stubPath")
            if isinstance(raw_sp, str) and raw_sp.strip() and norm_host_posix(raw_sp) != norm_host_posix(desired_stub_path):
                return f"pyrightconfig.json sets custom stubPath={raw_sp!r}; keeping user setting."
        except (OSError, UnicodeDecodeError, YscbError):
            pass
    pyproj_uri = SemanticUri("project", "pyproject.toml")
    if ctx.vfs.exists(pyproj_uri):
        try:
            doc_toml = tomllib.loads(ctx.vfs.read_bytes(pyproj_uri).decode("utf-8"))
            tool = doc_toml.get("tool")
            pyright = tool.get("pyright") if isinstance(tool, Mapping) else None
            raw_sp = pyright.get("stubPath") if isinstance(pyright, Mapping) else None
            if isinstance(raw_sp, str) and raw_sp.strip() and norm_host_posix(raw_sp) != norm_host_posix(desired_stub_path):
                return f"pyproject.toml [tool.pyright] sets custom stubPath={raw_sp!r}; keeping user setting."
        except (OSError, UnicodeDecodeError, ValueError, YscbError):
            pass
    return None


def _collect_tier1_site_packages(ctx: TaskContext, project_abs: str) -> list[str]:
    """Query core.env.check(deep=False) and resolve relative site-packages paths for enabled Tier 1 venvs."""
    res = ctx.call("core.env.check", {"deep": False})
    if not res.ok or not isinstance(res.value, Mapping):
        return []
    data = res.value.get("data")
    reports = data.get("reports") if isinstance(data, Mapping) else None
    if not isinstance(reports, list):
        return []
    py_ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
    is_win = sys.platform == "win32"
    seen: set[str] = set()
    paths: list[str] = []
    for item in reports:
        if not isinstance(item, Mapping):
            continue
        rep = item.get("report")
        if not isinstance(rep, Mapping) or rep.get("quick_ok") is not True:
            continue
        env_dir = rep.get("env_dir")
        if not isinstance(env_dir, str) or not env_dir:
            continue
        sp_abs = f"{norm_host_posix(env_dir)}/{'Lib/site-packages' if is_win else f'lib/{py_ver}/site-packages'}"
        rel = rel_posix_path(project_abs, sp_abs)
        if rel is None:
            continue
        entry = to_dot_rel_posix(rel)
        if entry not in seen:
            seen.add(entry)
            paths.append(entry)
    paths.sort()
    return paths


def _sync_single_module_sdk(
    ctx: TaskContext,
    mod_uri: SemanticUri,
    pkg_name: str,
    *,
    dry_run: bool,
) -> tuple[bool, bool]:
    """Mirror single-file sdk.py or sdk/ package into cache://@/typings/yscb/<pkg>/; return (bridged, changed)."""
    src_file = SemanticUri(mod_uri.scheme, f"{mod_uri.rel_path}/sdk.py")
    has_file = ctx.vfs.exists(src_file)
    has_pkg = False if has_file else ctx.vfs.exists(SemanticUri(mod_uri.scheme, f"{mod_uri.rel_path}/sdk/__init__.py"))
    if not has_file and not has_pkg:
        return (False, False)

    changed = False
    pkg_base = f"@/typings/yscb/{pkg_name}"
    if _zero_touch_empty_file(ctx.vfs, SemanticUri("cache", f"{pkg_base}/__init__.py"), dry_run=dry_run):
        changed = True

    dst_file = SemanticUri("cache", f"{pkg_base}/sdk.py")
    dst_dir = SemanticUri("cache", f"{pkg_base}/sdk")
    if has_file:
        if ctx.vfs.exists(dst_dir):
            changed = True
            if not dry_run:
                ctx.vfs.delete(dst_dir, recursive=True)
        if zero_touch_write_bytes(ctx.vfs, dst_file, ctx.vfs.read_bytes(src_file), dry_run=dry_run):
            changed = True
        return (True, changed)

    if ctx.vfs.exists(dst_file):
        changed = True
        if not dry_run:
            ctx.vfs.delete(dst_file)
    src_sdk_dir = SemanticUri(mod_uri.scheme, f"{mod_uri.rel_path}/sdk")
    desired_rels: set[str] = set()
    for rel_f in list_files_recursive(ctx.vfs, src_sdk_dir):
        if "__pycache__/" in f"{rel_f}/" or not rel_f.endswith(".py"):
            continue
        desired_rels.add(rel_f)
        src_u = SemanticUri(mod_uri.scheme, f"{mod_uri.rel_path}/sdk/{rel_f}")
        dst_u = SemanticUri("cache", f"{pkg_base}/sdk/{rel_f}")
        if zero_touch_write_bytes(ctx.vfs, dst_u, ctx.vfs.read_bytes(src_u), dry_run=dry_run):
            changed = True
    for existing_rel in list_files_recursive(ctx.vfs, dst_dir):
        if existing_rel not in desired_rels:
            changed = True
            if not dry_run:
                ctx.vfs.delete(SemanticUri("cache", f"{pkg_base}/sdk/{existing_rel}"))
    return (True, changed)


def inspect_pylance_stub_status(
    ctx: TaskContext,
    *,
    enabled: bool,
    yscb_rel: str,
    existing_settings: Mapping[str, JsonValue],
    prev_managed_stub_path: Optional[str],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Lightweight read-only status inspection returning (bridged_modules, warnings) without file diff or env check."""
    if not enabled:
        return ((), ())
    with ctx.profiler.scope_relative("Vscode/StubBridgeStatus/DiscoverRoots"):
        active_roots = _discover_active_module_roots(ctx)
        bridged_mods: list[str] = []
        for mod_id, mod_uri in active_roots.items():
            if ctx.vfs.exists(SemanticUri(mod_uri.scheme, f"{mod_uri.rel_path}/sdk.py")) or ctx.vfs.exists(
                SemanticUri(mod_uri.scheme, f"{mod_uri.rel_path}/sdk/__init__.py")
            ):
                bridged_mods.append(mod_id)
    yscb_prefix = "" if norm_host_posix(yscb_rel) == "." else f"{norm_host_posix(yscb_rel).rstrip('/')}/"
    desired_stub_path = to_dot_rel_posix(f"{yscb_prefix}.cache/vscode-support/typings")
    with ctx.profiler.scope_relative("Vscode/StubBridgeStatus/ConflictCheck"):
        _conflict, warnings = _check_stub_path_conflicts(
            ctx,
            desired_stub_path=desired_stub_path,
            existing_settings=existing_settings,
            prev_managed_stub_path=prev_managed_stub_path,
        )
    return (tuple(bridged_mods), tuple(warnings))


def sync_pylance_stub_bridge(
    ctx: TaskContext,
    *,
    enabled: bool,
    project_abs: str,
    yscb_rel: str,
    existing_settings: Mapping[str, JsonValue],
    prev_managed_stub_path: Optional[str],
    dry_run: bool = False,
) -> StubBridgePlan:
    """Sync Regular Package SDK stubs under cache://@/typings/yscb/ and compute stubPath/extraPaths."""
    typings_root = SemanticUri("cache", "@/typings")
    if not enabled:
        changed = ctx.vfs.exists(typings_root)
        if changed and not dry_run:
            ctx.vfs.delete(typings_root, recursive=True)
        return StubBridgePlan(
            bridged_modules=(),
            stub_path=None,
            stub_path_conflict=False,
            extra_paths=(),
            changed=changed,
            warnings=(),
        )

    changed = False
    with ctx.profiler.scope_relative("Vscode/StubBridge/DiscoverRoots"):
        active_roots = _discover_active_module_roots(ctx)

    with ctx.profiler.scope_relative("Vscode/StubBridge/MirrorSdks"):
        yscb_pkg_init = SemanticUri("cache", "@/typings/yscb/__init__.py")
        if _zero_touch_empty_file(ctx.vfs, yscb_pkg_init, dry_run=dry_run):
            changed = True

        bridged_mods: list[str] = []
        active_pkgs: set[str] = set()
        for mod_id, mod_uri in active_roots.items():
            pkg_name = mod_id.replace("-", "_")
            bridged, mod_changed = _sync_single_module_sdk(ctx, mod_uri, pkg_name, dry_run=dry_run)
            if mod_changed:
                changed = True
            if bridged:
                bridged_mods.append(mod_id)
                active_pkgs.add(pkg_name)

        typings_yscb_dir = SemanticUri("cache", "@/typings/yscb")
        if ctx.vfs.exists(typings_yscb_dir):
            try:
                existing_entries = tuple(ctx.vfs.iter_entries(typings_yscb_dir, recursive=False))
            except (OSError, YscbError):
                existing_entries = ()
            for ent_uri in existing_entries:
                name = ent_uri.rel_path.rsplit("/", 1)[-1]
                if not name or name in active_pkgs:
                    continue
                try:
                    if ctx.vfs.stat(ent_uri).is_dir:
                        changed = True
                        if not dry_run:
                            ctx.vfs.delete(ent_uri, recursive=True)
                except (OSError, YscbError):
                    continue

    yscb_prefix = "" if norm_host_posix(yscb_rel) == "." else f"{norm_host_posix(yscb_rel).rstrip('/')}/"
    desired_stub_path = to_dot_rel_posix(f"{yscb_prefix}.cache/vscode-support/typings")
    with ctx.profiler.scope_relative("Vscode/StubBridge/ConflictCheck"):
        stub_conflict, warnings = _check_stub_path_conflicts(
            ctx,
            desired_stub_path=desired_stub_path,
            existing_settings=existing_settings,
            prev_managed_stub_path=prev_managed_stub_path,
        )

    with ctx.profiler.scope_relative("Vscode/StubBridge/ExtraPaths"):
        extra_paths: list[str] = [desired_stub_path]
        for mod_id, mod_uri in active_roots.items():
            try:
                phys = ctx.vfs.try_get_physical_path(mod_uri)
            except (YscbError, ValueError):
                phys = None
            if phys is not None:
                rel = rel_posix_path(project_abs, str(phys))
                if rel is not None:
                    extra_paths.append(to_dot_rel_posix(rel))
        extra_paths.extend(_collect_tier1_site_packages(ctx, project_abs))

        dedup_extra: list[str] = []
        seen_extra: set[str] = set()
        for p in extra_paths:
            if p not in seen_extra:
                seen_extra.add(p)
                dedup_extra.append(p)

    return StubBridgePlan(
        bridged_modules=tuple(bridged_mods),
        stub_path=None if stub_conflict else desired_stub_path,
        stub_path_conflict=stub_conflict,
        extra_paths=tuple(dedup_extra),
        changed=changed,
        warnings=tuple(warnings),
    )


def remove_pylance_stub_bridge(ctx: TaskContext) -> bool:
    """Remove cache://@/typings/ completely during revert."""
    typings_root = SemanticUri("cache", "@/typings")
    if not ctx.vfs.exists(typings_root):
        return False
    ctx.vfs.delete(typings_root, recursive=True)
    return True
