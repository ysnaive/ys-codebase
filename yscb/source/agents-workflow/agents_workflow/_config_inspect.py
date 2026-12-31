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


@dataclass(frozen=True, slots=True)
class _CoreConfigInspectReq:
    module: str


@dataclass(frozen=True, slots=True)
class _CoreSystemViewWire:
    summary: str
    data: Mapping[str, JsonValue] = field(default_factory=dict)
    code: int = 0


_CORE_CONFIG_INSPECT_REF: Final[TaskRef[_CoreConfigInspectReq, _CoreSystemViewWire]] = TaskRef(
    task_id=_CORE_CONFIG_INSPECT_TASK,
    input_type=_CoreConfigInspectReq,
    output_type=_CoreSystemViewWire,
)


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
