"""Declarative Core 2.0 module facade for module:vscode-support."""

from __future__ import annotations

from collections.abc import Sequence
import re
from typing import ClassVar, Optional

from core.surface.sdk import (
    CONFIG_CHANGED_EVENT,
    ConfigChangedEventPayload,
    ConcurrencyMode,
    Empty,
    ErrorCode,
    ExtensionPointSpec,
    HealthCheckInput,
    HealthCheckItem,
    HealthCheckResult,
    MODULE_REMOVING_EVENT,
    Module,
    ModuleLifecycleEventPayload,
    SecurityTier,
    TaskContext,
    WORKSPACE_RELOADED_EVENT,
    YscbError,
    on_event,
    task,
)

from sdk import (
    VSCODE_EXTENSION_POINTS,
    VscodeProjectionReport,
    VscodeSupportConfig,
    VscodeSyncInput,
)
from vscode_support.workspace_sync import (
    DevCheckValidatorInput,
    DevCheckValidatorOutput,
    run_revert,
    run_status,
    run_sync,
    run_validate_contributes_and_bundle,
)


_RELEVANT_CONFIG_MODULES = frozenset({"core", "vscode-support"})
_MODULE_KEY_EVENT_RE = re.compile(r"^([a-z][a-z0-9_-]{0,63}):.+$")
_MODULE_CFG_FILE_RE = re.compile(
    r"^(?:.*/)?config(?:\.local)?/([a-z][a-z0-9_-]{0,63})/config\.(?:project|local)\.json$"
)


def _is_unrelated_module_config_change(path_str: str) -> bool:
    """Return True only when path_str unequivocally targets an unrelated module's config file/key."""
    norm = path_str.replace("\\", "/").strip()
    if not norm:
        return False
    m = _MODULE_KEY_EVENT_RE.fullmatch(norm)
    if m is not None:
        return m.group(1) not in _RELEVANT_CONFIG_MODULES
    m = _MODULE_CFG_FILE_RE.fullmatch(norm)
    if m is not None:
        return m.group(1) not in _RELEVANT_CONFIG_MODULES
    return False


def _map_relevant_config_changed(batch: Sequence[ConfigChangedEventPayload]) -> Empty | None:
    """Fail-open filter: skip sync only when every changed path targets an unrelated module's config."""
    if not batch:
        return None
    for payload in batch:
        if not payload.changed_paths:
            return Empty()
        for raw_path in payload.changed_paths:
            if not _is_unrelated_module_config_change(raw_path):
                return Empty()
    return None


def _map_self_removing(batch: Sequence[ModuleLifecycleEventPayload]) -> Empty | None:
    """Trigger revert only when 'vscode-support' itself is being removed."""
    for payload in batch:
        if "vscode-support" in payload.modules:
            return Empty()
    return None


class VscodeSupportModule(Module):
    """Tier 0 IDE workspace projector, Pylance SDK bridge, and Route A local extension synthesizer."""

    id: ClassVar[str] = "vscode-support"
    aliases: ClassVar[tuple[str, ...]] = ("vscode",)
    description: ClassVar[str] = "VS Code workspace projection, Pylance SDK stub bridge, and Route A local workspace extension."
    config_type: ClassVar[Optional[type[object]]] = VscodeSupportConfig
    extension_points: ClassVar[tuple[ExtensionPointSpec[object], ...]] = VSCODE_EXTENSION_POINTS

    @task(
        cli="status",
        name="status",
        summary="Inspect VS Code settings, projected schemas, SDK bridge, and local extension status",
        security=SecurityTier.SAFE,
    )
    def status(self, ctx: TaskContext) -> VscodeProjectionReport:
        return run_status(ctx)

    @task(
        cli="sync",
        name="sync",
        summary="Sync Pylance SDK bridge, JSON schemas, .vscode/settings.json, and Route A local extension",
        security=SecurityTier.CONDITIONAL,
        lock="vscode:sync",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def sync(self, req: VscodeSyncInput, ctx: TaskContext) -> VscodeProjectionReport:
        return run_sync(ctx, dry_run=req.dry_run)

    @task(
        cli="revert",
        name="revert",
        summary="Reversibly strip YSCB 2.0 VS Code settings and remove generated schemas, extension, and typings",
        security=SecurityTier.CONDITIONAL,
        lock="vscode:sync",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    def revert(self, ctx: TaskContext) -> VscodeProjectionReport:
        return run_revert(ctx)

    def _run_auto_sync(self, ctx: TaskContext, *, trigger: str) -> VscodeProjectionReport:
        cfg = ctx.load_config(VscodeSupportConfig)
        if not cfg.auto_sync:
            return VscodeProjectionReport(ok=True)
        rep = run_sync(ctx, dry_run=False, cfg=cfg)
        if not rep.ok:
            detail = "; ".join(rep.warnings) or "VS Code workspace sync failed"
            ctx.logger.error("vscode-support auto_sync on %s failed: %s", trigger, detail)
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"vscode-support auto_sync failed: {detail}",
                remediation="Run 'python yscb.py vscode status' and 'python yscb.py vscode sync'.",
            )
        return rep

    @task(
        name="on_reloaded",
        summary="Reconcile VS Code projection on workspace reload when auto_sync is enabled",
        security=SecurityTier.SAFE,
        lock="vscode:sync",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    @on_event(WORKSPACE_RELOADED_EVENT)
    def on_reloaded(self, ctx: TaskContext) -> VscodeProjectionReport:
        return self._run_auto_sync(ctx, trigger="reload")

    @task(
        name="on_config_changed",
        summary="Reconcile VS Code projection on workspace config change when auto_sync is enabled",
        security=SecurityTier.SAFE,
        lock="vscode:sync",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    @on_event(CONFIG_CHANGED_EVENT, mapper=_map_relevant_config_changed)
    def on_config_changed(self, ctx: TaskContext) -> VscodeProjectionReport:
        return self._run_auto_sync(ctx, trigger="config change")

    @task(
        cli=None,
        name="health_check",
        summary="Check VS Code workspace settings, SDK stubs, and local extension projection health",
        security=SecurityTier.SAFE,
    )
    def health_check(self, req: HealthCheckInput, ctx: TaskContext) -> HealthCheckResult:
        _ = req
        rep = run_status(ctx)
        if rep.warnings:
            summary = f"{len(rep.warnings)} VS Code projection drift warning(s)"
            return HealthCheckResult(
                status="warn",
                summary=summary,
                items=tuple(
                    HealthCheckItem(
                        code="vscode.projection_drift",
                        severity="warn",
                        message=w,
                        remediation_cmd="python yscb.py vscode sync",
                    )
                    for w in rep.warnings
                ),
            )
        msg = (
            f"Projection synced (extension={rep.extension_synced}, "
            f"sdks={len(rep.bridged_sdk_modules)}, schemas={rep.projected_schemas})."
        )
        return HealthCheckResult(
            status="ok",
            summary=msg,
            items=(HealthCheckItem(code="vscode.projection_ok", severity="ok", message=msg),),
        )

    @task(
        name="on_self_removing",
        summary="Revert VS Code projection when vscode-support itself is being uninstalled",
        security=SecurityTier.SAFE,
        lock="vscode:sync",
        concurrency=ConcurrencyMode.SERIALIZE,
    )
    @on_event(MODULE_REMOVING_EVENT, mapper=_map_self_removing)
    def on_self_removing(self, ctx: TaskContext) -> VscodeProjectionReport:
        return run_revert(ctx)

    @task(
        name="validate_contributes_and_bundle",
        summary="Validate contributes/vscode-support.json identifiers and extension bundle SHA-256 sync",
        security=SecurityTier.SAFE,
    )
    def validate_contributes_and_bundle(
        self, req: DevCheckValidatorInput, ctx: TaskContext
    ) -> DevCheckValidatorOutput:
        return run_validate_contributes_and_bundle(ctx, req)


MODULE = VscodeSupportModule()
