"""Declarative JSON Schema projector for .vscode/schemas/ and settings json.schemas."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
from typing import Optional

from core.surface.sdk import SemanticUri, TaskContext, YscbError
from core.surface.sdk.advanced import AggregatedContributes, JsonValue

from sdk import JsonSchemaBindingSpec, validate_contrib_identifier
from vscode_support._paths import (
    encode_deterministic_json,
    list_files_recursive,
    norm_host_posix,
    zero_touch_write_bytes,
)


@dataclass(frozen=True, slots=True)
class SchemaProjectionResult:
    """Outcome of projecting module config/contributes and custom JSON Schemas."""

    projected_count: int
    json_schemas: tuple[dict[str, JsonValue], ...]
    changed: bool
    warnings: tuple[str, ...]


def _yscb_match_prefix(yscb_rel: str) -> str:
    norm = norm_host_posix(yscb_rel)
    if norm == ".":
        return ""
    return f"{norm.rstrip('/')}/"


def _prune_orphan_schemas(
    ctx: TaskContext,
    existing_rel_files: frozenset[str],
    desired_rel_files: frozenset[str],
    *,
    dry_run: bool,
) -> bool:
    """Remove stale schema files under project://.vscode/schemas/ not in desired_rel_files."""
    changed = False
    for existing in sorted(existing_rel_files - desired_rel_files):
        changed = True
        if not dry_run:
            ctx.vfs.delete(SemanticUri("project", f".vscode/schemas/{existing}"))
    if not dry_run:
        for sub in ("config", "contributes", "custom"):
            sub_prefix = f"{sub}/"
            if not any(f.startswith(sub_prefix) for f in desired_rel_files):
                sub_u = SemanticUri("project", f".vscode/schemas/{sub}")
                if ctx.vfs.exists(sub_u):
                    ctx.vfs.delete(sub_u, recursive=True)
    return changed


def project_workspace_schemas(
    ctx: TaskContext,
    *,
    yscb_rel: str,
    dry_run: bool = False,
    agg: Optional[AggregatedContributes] = None,
) -> SchemaProjectionResult:
    """Consume core.schema.inspect and json_schemas contributes to materialize .vscode/schemas/."""
    warnings: list[str] = []
    desired_files: dict[str, bytes] = {}
    bindings: list[dict[str, JsonValue]] = []
    prefix = _yscb_match_prefix(yscb_rel)

    inspect_res = ctx.call("core.schema.inspect", {})
    with ctx.profiler.scope_relative("Vscode/SchemaProjector/EncodeCoreSchemas"):
        if inspect_res.ok and isinstance(inspect_res.value, Mapping):
            data = inspect_res.value.get("data")
            mods_map = data.get("modules") if isinstance(data, Mapping) else None
            if isinstance(mods_map, Mapping):
                for mod_id in sorted(k for k in mods_map.keys() if isinstance(k, str)):
                    entry = mods_map[mod_id]
                    if not isinstance(entry, Mapping):
                        continue
                    cfg_sc = entry.get("config_schema")
                    if isinstance(cfg_sc, Mapping):
                        rel_file = f"config/{mod_id}.schema.json"
                        desired_files[rel_file] = encode_deterministic_json(cfg_sc)
                        bindings.append(
                            {
                                "fileMatch": [
                                    f"{prefix}config/{mod_id}/config.project.json",
                                    f"{prefix}config.local/{mod_id}/config.local.json",
                                ],
                                "url": f"./.vscode/schemas/{rel_file}",
                            }
                        )
                    ctb_sc = entry.get("contributes_schema")
                    if isinstance(ctb_sc, Mapping):
                        rel_file = f"contributes/{mod_id}.schema.json"
                        desired_files[rel_file] = encode_deterministic_json(ctb_sc)
                        bindings.append(
                            {
                                "fileMatch": [
                                    f"**/source/*/contributes/{mod_id}.json",
                                    f"**/.modules/*/contributes/{mod_id}.json",
                                    f"{prefix}config/{mod_id}/contribute.json",
                                ],
                                "url": f"./.vscode/schemas/{rel_file}",
                            }
                        )
        else:
            warnings.append("core.schema.inspect unavailable; skipping core module schema projection.")

    with ctx.profiler.scope_relative("Vscode/SchemaProjector/LoadCustomSchemas"):
        eff_agg = agg if agg is not None else ctx.load_contributes()
        contrib_schemas = (
            eff_agg.decode_point("json_schemas", dict[str, JsonSchemaBindingSpec])
            if eff_agg.has_point("json_schemas")
            else {}
        )
        if isinstance(contrib_schemas, Mapping):
            for schema_id in sorted(contrib_schemas.keys()):
                spec = contrib_schemas[schema_id]
                if not isinstance(spec, JsonSchemaBindingSpec):
                    continue
                try:
                    validate_contrib_identifier(schema_id, label="json_schemas key")
                except ValueError as exc:
                    warnings.append(str(exc))
                    continue
                try:
                    raw_bytes = ctx.vfs.read_bytes(spec.schema_uri)
                    parsed = json.loads(raw_bytes.decode("utf-8"))
                    if not isinstance(parsed, dict):
                        warnings.append(f"Schema '{schema_id}' at {spec.schema_uri} is not a JSON object; skipped.")
                        continue
                except (OSError, UnicodeDecodeError, ValueError, YscbError) as exc:
                    warnings.append(f"Failed to load schema '{schema_id}' from {spec.schema_uri}: {exc}")
                    continue
                rel_file = f"custom/{schema_id}.schema.json"
                desired_files[rel_file] = encode_deterministic_json(parsed)
                bindings.append(
                    {
                        "fileMatch": list(spec.file_match),
                        "url": f"./.vscode/schemas/{rel_file}",
                    }
                )

    with ctx.profiler.scope_relative("Vscode/SchemaProjector/SyncSchemaFiles"):
        schemas_root = SemanticUri("project", ".vscode/schemas")
        existing_schemas = frozenset(list_files_recursive(ctx.vfs, schemas_root))
        changed = False
        for rel_file in sorted(desired_files.keys()):
            dst_u = SemanticUri("project", f".vscode/schemas/{rel_file}")
            if zero_touch_write_bytes(
                ctx.vfs,
                dst_u,
                desired_files[rel_file],
                dry_run=dry_run,
                exists_hint=(rel_file in existing_schemas),
            ):
                changed = True
        if _prune_orphan_schemas(ctx, existing_schemas, frozenset(desired_files.keys()), dry_run=dry_run):
            changed = True
        bindings.sort(key=lambda b: str(b.get("url", "")))
    return SchemaProjectionResult(
        projected_count=len(desired_files),
        json_schemas=tuple(bindings),
        changed=changed,
        warnings=tuple(warnings),
    )


def remove_workspace_schemas(ctx: TaskContext) -> bool:
    """Delete project://.vscode/schemas/ completely during revert."""
    schemas_root = SemanticUri("project", ".vscode/schemas")
    if not ctx.vfs.exists(schemas_root):
        return False
    ctx.vfs.delete(schemas_root, recursive=True)
    return True
