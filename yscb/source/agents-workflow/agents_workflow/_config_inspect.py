"""Lightweight live module config inspection and canonical SHA-256 config fingerprinting."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import hashlib
import json
from typing import Final, Optional

from core.surface.sdk import TaskContext, TaskRef
from core.surface.sdk.advanced import JsonValue, TaskId

_CORE_CONFIG_INSPECT_TASK: Final[TaskId] = TaskId("core.config.inspect")
_CORE_COMPILE_CONTRACTS_TASK: Final[TaskId] = TaskId("core.compile_contracts")


@dataclass(frozen=True, slots=True)
class _CoreConfigInspectReq:
    module: str


@dataclass(frozen=True, slots=True)
class _CoreSystemViewWire:
    summary: str
    data: Mapping[str, JsonValue] = field(default_factory=dict)
    code: int = 0


@dataclass(frozen=True, slots=True)
class _CoreCompileContractsReq:
    module_id: str
    source_uri: str = ""


@dataclass(frozen=True, slots=True)
class _CoreCompileContractsResp:
    module_id: str
    version: str
    tier: int
    tasks_index: Mapping[str, JsonValue]
    config_schema: Optional[Mapping[str, JsonValue]] = None
    contributes_schema: Optional[Mapping[str, JsonValue]] = None
    compiled_with: str = "core_subprocess"


_CORE_CONFIG_INSPECT_REF: Final[TaskRef[_CoreConfigInspectReq, _CoreSystemViewWire]] = TaskRef(
    task_id=_CORE_CONFIG_INSPECT_TASK,
    input_type=_CoreConfigInspectReq,
    output_type=_CoreSystemViewWire,
)
_CORE_COMPILE_CONTRACTS_REF: Final[TaskRef[_CoreCompileContractsReq, _CoreCompileContractsResp]] = TaskRef(
    task_id=_CORE_COMPILE_CONTRACTS_TASK,
    input_type=_CoreCompileContractsReq,
    output_type=_CoreCompileContractsResp,
)


def _extract_schema_defaults(
    node: Mapping[str, JsonValue],
    defs: Mapping[str, JsonValue],
    *,
    depth: int = 0,
) -> dict[str, JsonValue]:
    """Recursively materialize schema default values from a compiled JSON Schema object."""
    if depth > 12:
        return {}
    cur: Mapping[str, JsonValue] = node
    for _ in range(12):
        ref = cur.get("$ref")
        if type(ref) is not str or not ref.startswith("#/$defs/"):
            break
        target = defs.get(ref[len("#/$defs/") :])
        if not isinstance(target, Mapping):
            break
        cur = target
    props = cur.get("properties")
    if not isinstance(props, Mapping):
        return {}
    out: dict[str, JsonValue] = {}
    for key, raw_child in props.items():
        if not isinstance(key, str) or not isinstance(raw_child, Mapping):
            continue
        if "default" in raw_child:
            out[key] = raw_child["default"]
            continue
        nested = _extract_schema_defaults(raw_child, defs, depth=depth + 1)
        if nested:
            out[key] = nested
    return out


def _deep_merge_config_maps(
    base: Mapping[str, JsonValue],
    overlay: Mapping[str, JsonValue],
) -> dict[str, JsonValue]:
    merged: dict[str, JsonValue] = dict(base)
    for k, v in overlay.items():
        prev = merged.get(k)
        if isinstance(prev, Mapping) and isinstance(v, Mapping):
            merged[k] = _deep_merge_config_maps(prev, v)
        else:
            merged[k] = v
    return merged


def inspect_donor_source_config(
    ctx: TaskContext,
    mod_id: str,
    source_root_uri: str,
    *,
    existing_effective: Optional[Mapping[str, JsonValue]] = None,
) -> tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]:
    """Compile config_schema directly from an uninstalled donor's module.source:// root and merge defaults."""
    eff_fallback: Mapping[str, JsonValue] = existing_effective if existing_effective is not None else {}
    cc_out = ctx.call(
        _CORE_COMPILE_CONTRACTS_REF,
        _CoreCompileContractsReq(module_id=mod_id, source_uri=source_root_uri),
    )
    if not cc_out.ok or cc_out.value is None or not isinstance(cc_out.value.config_schema, Mapping):
        return (eff_fallback, None)
    sc_map = cc_out.value.config_schema
    raw_defs = sc_map.get("$defs")
    defs: Mapping[str, JsonValue] = raw_defs if isinstance(raw_defs, Mapping) else {}
    defaults = _extract_schema_defaults(sc_map, defs)
    merged_eff = _deep_merge_config_maps(defaults, eff_fallback) if eff_fallback else defaults
    return (merged_eff, sc_map)


def inspect_module_config_live(
    ctx: TaskContext, mod_id: str
) -> tuple[Mapping[str, JsonValue], Optional[Mapping[str, JsonValue]]]:
    """Fetch live (effective_config, schema) for a module via core.config.inspect."""
    outcome = ctx.call(_CORE_CONFIG_INSPECT_REF, _CoreConfigInspectReq(module=mod_id))
    if not outcome.ok or outcome.value is None:
        return ({}, None)
    data = outcome.value.data
    raw_eff = data.get("effective")
    raw_sc = data.get("schema")
    eff_map: Mapping[str, JsonValue] = raw_eff if isinstance(raw_eff, Mapping) else {}
    sc_map: Optional[Mapping[str, JsonValue]] = raw_sc if isinstance(raw_sc, Mapping) else None
    return (eff_map, sc_map)


def _canonical_json(val: object) -> str:
    """Serialize nested Mapping/list/tuple JSON trees canonically (treating mappingproxy==dict, tuple==list)."""
    return json.dumps(
        val,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=lambda o: dict(o) if isinstance(o, Mapping) else repr(o),
    )


def compute_config_fingerprint(
    eff: Mapping[str, JsonValue],
    sc: Optional[Mapping[str, JsonValue]],
) -> str:
    """Compute a deterministic SHA-256 fingerprint for a module's live effective config and schema."""
    return hashlib.sha256(_canonical_json((eff, sc)).encode("utf-8")).hexdigest()
