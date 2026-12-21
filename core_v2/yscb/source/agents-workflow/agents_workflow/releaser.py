"""Three-tier materializer, release_manifest.json SHA-256 ledger, dynamic spaces, and Soft-Unmerge."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
import re
from typing import Final, Optional

from core.surface.sdk import (
    ExitCodeProvider,
    HumanRenderable,
    SemanticUri,
    SpaceId,
    SpaceSpec,
    TaskContext,
    YscbError,
)
from core.surface.sdk.advanced import JsonValue
from yscb.agents_workflow.sdk import AwConfig

from .compiler import CompiledFileArtifact, CompiledWorkspaceBundle, compile_workspace_bundle

MANIFEST_URI: Final[SemanticUri] = SemanticUri("storage.local", "agents-workflow/release_manifest.json")
_MANIFEST_SCHEMA_VERSION: Final[int] = 1


@dataclass(frozen=True, slots=True)
class ReleaseReport(HumanRenderable, ExitCodeProvider):
    """Structured report of a 3-tier materialization pass."""

    ok: bool
    dry_run: bool
    active_targets: tuple[str, ...]
    written: tuple[str, ...]
    unchanged: tuple[str, ...]
    removed: tuple[str, ...]
    soft_unmerged: tuple[str, ...]
    warnings: tuple[str, ...]
    errors: tuple[str, ...]

    def exit_code(self) -> int:
        return 0 if self.ok else 1

    def render_text(self) -> str:
        prefix = "[Dry-Run] " if self.dry_run else ""
        if not self.ok:
            lines = [f"{prefix}Release blocked ({len(self.errors)} error(s)):"]
            lines.extend(f"  - [ERROR] {e}" for e in self.errors)
            return "\n".join(lines)
        lines = [
            f"{prefix}Release completed (targets={', '.join(self.active_targets) or '(none)'}): "
            f"written={len(self.written)}, unchanged={len(self.unchanged)}, "
            f"removed={len(self.removed)}, unmerged={len(self.soft_unmerged)}, warnings={len(self.warnings)}"
        ]
        for w in self.warnings:
            lines.append(f"  - [WARN] {w}")
        return "\n".join(lines)


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _marker_begin(marker: str) -> str:
    return f"<!-- === {marker} BEGIN === -->"


def _marker_end(marker: str) -> str:
    return f"<!-- === {marker} END === -->"


def _inject_managed_block(existing: Optional[str], block_body: str, marker: str) -> str:
    b_tag = _marker_begin(marker)
    e_tag = _marker_end(marker)
    clean_body = block_body.strip("\n")
    managed = f"{b_tag}\n{clean_body}\n{e_tag}"
    if existing is None or not existing.strip():
        return f"{managed}\n"
    pat = re.compile(rf"{re.escape(b_tag)}.*?{re.escape(e_tag)}", re.DOTALL)
    if pat.search(existing) is not None:
        return pat.sub(lambda _m: managed, existing, count=1)
    base = existing.rstrip("\n")
    return f"{managed}\n\n{base}\n" if base else f"{managed}\n"


def _is_managed_block_intact(existing: str, expected_body: str, marker: str) -> bool:
    """Verify both begin/end markers exist in order and the managed body matches expected_body."""
    b_tag = _marker_begin(marker)
    e_tag = _marker_end(marker)
    b_idx = existing.find(b_tag)
    if b_idx < 0:
        return False
    e_idx = existing.find(e_tag, b_idx + len(b_tag))
    if e_idx < 0:
        return False
    expected_managed = f"{b_tag}\n{expected_body.strip(chr(10))}\n{e_tag}"
    return existing[b_idx : e_idx + len(e_tag)] == expected_managed


def _soft_unmerge_managed_block(existing: str, marker: str) -> Optional[str]:
    """Strip managed block; return remaining trimmed text or None if nothing handwritten remains."""
    b_tag = _marker_begin(marker)
    e_tag = _marker_end(marker)
    pat = re.compile(rf"[ \t]*{re.escape(b_tag)}.*?{re.escape(e_tag)}[ \t]*\r?\n?", re.DOTALL)
    if pat.search(existing) is None:
        return existing
    stripped = pat.sub("", existing, count=1).strip()
    return f"{stripped}\n" if stripped else None


def _load_manifest(ctx: TaskContext) -> dict[str, dict[str, JsonValue]]:
    if not ctx.vfs.exists(MANIFEST_URI):
        return {}
    try:
        raw = json.loads(ctx.vfs.read_text(MANIFEST_URI))
    except (ValueError, YscbError):
        return {}
    if not isinstance(raw, Mapping):
        return {}
    files_obj = raw.get("files")
    if not isinstance(files_obj, Mapping):
        return {}
    out: dict[str, dict[str, JsonValue]] = {}
    for k, v in files_obj.items():
        if isinstance(v, Mapping):
            out[str(k)] = dict(v)
    return out


def _sync_dynamic_spaces(
    ctx: TaskContext,
    bundle: CompiledWorkspaceBundle,
    aw_cfg: AwConfig,
) -> None:
    """Register dynamic agents-workflow/readonly and per-managed-skill-subdir agents-workflow/gitignore."""
    ro_entries: list[str] = ["storage.local://agents-workflow/published", str(aw_cfg.paths.archived)]
    ro_includes: list[str] = [
        "storage.local://agents-workflow/published/**",
        f"{str(aw_cfg.paths.archived).rstrip('/')}/**",
    ]
    gi_includes: list[str] = []
    for rel_dir in bundle.managed_skill_dir_rels:
        clean_rel = rel_dir.strip("/")
        if not clean_rel:
            continue
        ro_entries.append(f"project://{clean_rel}")
        ro_includes.append(f"project://{clean_rel}/**")
        gi_includes.append(f"/{clean_rel}/")
    for art in bundle.artifacts:
        if art.kind != "entry_copy":
            continue
        uri_str = str(art.output_uri)
        ro_entries.append(uri_str)
        ro_includes.append(uri_str)
        if art.output_uri.scheme == "project":
            clean_rel = art.output_uri.rel_path.strip("/")
            if clean_rel:
                gi_includes.append(f"/{clean_rel}")

    ro_spec = SpaceSpec(
        space_id=SpaceId("agents-workflow", "readonly"),
        entries=tuple(SemanticUri.parse(u) for u in sorted(set(ro_entries))),
        include=tuple(sorted(set(ro_includes))),
        watch=False,
    )
    ctx.spaces.set_dynamic("readonly", ro_spec)

    if gi_includes:
        gi_spec = SpaceSpec(
            space_id=SpaceId("agents-workflow", "gitignore"),
            entries=(SemanticUri.parse("project://"),),
            include=tuple(sorted(set(gi_includes))),
            watch=False,
        )
        ctx.spaces.set_dynamic("gitignore", gi_spec)
    else:
        ctx.spaces.clear_dynamic("gitignore")


def _prune_empty_parent_dirs(ctx: TaskContext, removed_uri: SemanticUri) -> None:
    cur = removed_uri.parent
    for _ in range(8):
        clean_rel = cur.rel_path.strip("/")
        if (
            not clean_rel
            or cur.name == "published"
            or clean_rel in ("published", "agents-workflow", "agents-workflow/published")
        ):
            break
        if not ctx.vfs.exists(cur):
            break
        has_children = any(True for _ in ctx.vfs.iter_entries(cur, recursive=False))
        if has_children:
            break
        try:
            ctx.vfs.delete_through_readonly(cur, recursive=False)
        except (OSError, YscbError):
            break
        cur = cur.parent


def materialize_workspace_bundle(
    ctx: TaskContext,
    *,
    force: bool = False,
    dry_run: bool = False,
) -> ReleaseReport:
    """Compile and incrementally materialize Tier 1, Tier 2, and Tier 3 workflow artifacts."""
    aw_cfg = ctx.load_config(AwConfig)
    bundle = compile_workspace_bundle(ctx)
    errors = tuple(dict.fromkeys(d.message for d in bundle.diagnostics if d.severity == "ERROR"))
    warnings = tuple(dict.fromkeys(d.message for d in bundle.diagnostics if d.severity == "WARN"))
    if errors:
        return ReleaseReport(
            ok=False,
            dry_run=dry_run,
            active_targets=bundle.active_targets,
            written=(),
            unchanged=(),
            removed=(),
            soft_unmerged=(),
            warnings=warnings,
            errors=errors,
        )

    prev_manifest = _load_manifest(ctx)
    next_manifest: dict[str, dict[str, JsonValue]] = {}
    desired_by_uri: dict[str, CompiledFileArtifact] = {str(a.output_uri): a for a in bundle.artifacts}

    written: list[str] = []
    unchanged: list[str] = []
    removed: list[str] = []
    soft_unmerged: list[str] = []

    if not dry_run:
        _sync_dynamic_spaces(ctx, bundle, aw_cfg)

    for uri_str, prev_entry in sorted(prev_manifest.items()):
        if uri_str in desired_by_uri:
            continue
        prev_kind = str(prev_entry.get("kind", ""))
        prev_marker = str(prev_entry.get("marker", "YSCB_AGENTS"))
        target_u = SemanticUri.parse(uri_str)
        if prev_kind == "entry_inject":
            if ctx.vfs.exists(target_u):
                cur_txt = ctx.vfs.read_text(target_u)
                remaining = _soft_unmerge_managed_block(cur_txt, prev_marker)
                if not dry_run:
                    if remaining is None:
                        ctx.vfs.delete_through_readonly(target_u, recursive=False)
                    else:
                        ctx.vfs.write_text(target_u, remaining)
                soft_unmerged.append(uri_str)
        else:
            if ctx.vfs.exists(target_u):
                if not dry_run:
                    ctx.vfs.delete_through_readonly(target_u, recursive=False)
                    _prune_empty_parent_dirs(ctx, target_u)
                removed.append(uri_str)

    for uri_str, art in sorted(desired_by_uri.items()):
        digest = _sha256_hex(art.content_bytes)
        prev_entry = prev_manifest.get(uri_str)
        prev_sha = str(prev_entry.get("sha256", "")) if prev_entry is not None else ""
        exists_now = ctx.vfs.exists(art.output_uri)

        is_unchanged = (not force) and exists_now and (prev_sha == digest)
        if is_unchanged and art.kind == "entry_inject":
            eff_marker = art.marker or "YSCB_AGENTS"
            is_unchanged = _is_managed_block_intact(
                ctx.vfs.read_text(art.output_uri),
                art.content_bytes.decode("utf-8"),
                eff_marker,
            )

        if is_unchanged:
            unchanged.append(uri_str)
        else:
            if not dry_run:
                if art.kind == "entry_inject":
                    cur_txt = ctx.vfs.read_text(art.output_uri) if exists_now else None
                    merged = _inject_managed_block(cur_txt, art.content_bytes.decode("utf-8"), art.marker or "YSCB_AGENTS")
                    ctx.vfs.write_text(art.output_uri, merged)
                elif art.kind in ("skill_script", "skill_asset"):
                    ctx.vfs.write_bytes_through_readonly(
                        art.output_uri, art.content_bytes, executable=(True if art.executable else None)
                    )
                else:
                    ctx.vfs.write_text_through_readonly(art.output_uri, art.content_bytes.decode("utf-8"))
            written.append(uri_str)

        next_manifest[uri_str] = {
            "sha256": digest,
            "tier": art.tier,
            "kind": art.kind,
            "marker": art.marker,
        }

    if not dry_run:
        payload: dict[str, JsonValue] = {
            "schema_version": _MANIFEST_SCHEMA_VERSION,
            "active_targets": list(bundle.active_targets),
            "files": next_manifest,
        }
        ctx.vfs.write_json(MANIFEST_URI, payload)

    return ReleaseReport(
        ok=True,
        dry_run=dry_run,
        active_targets=bundle.active_targets,
        written=tuple(written),
        unchanged=tuple(unchanged),
        removed=tuple(removed),
        soft_unmerged=tuple(soft_unmerged),
        warnings=warnings,
        errors=(),
    )


def cleanup_on_self_uninstall(ctx: TaskContext) -> None:
    """Soft-unmerge Tier 1 entries and remove Tier 2/3 artifacts when agents-workflow is uninstalled."""
    prev_manifest = _load_manifest(ctx)
    for uri_str, prev_entry in sorted(prev_manifest.items()):
        target_u = SemanticUri.parse(uri_str)
        if not ctx.vfs.exists(target_u):
            continue
        prev_kind = str(prev_entry.get("kind", ""))
        prev_marker = str(prev_entry.get("marker", "YSCB_AGENTS"))
        if prev_kind == "entry_inject":
            remaining = _soft_unmerge_managed_block(ctx.vfs.read_text(target_u), prev_marker)
            if remaining is None:
                ctx.vfs.delete_through_readonly(target_u, recursive=False)
            else:
                ctx.vfs.write_text(target_u, remaining)
        else:
            ctx.vfs.delete_through_readonly(target_u, recursive=False)
            _prune_empty_parent_dirs(ctx, target_u)
    if ctx.vfs.exists(MANIFEST_URI):
        ctx.vfs.delete_through_readonly(MANIFEST_URI, recursive=False)
