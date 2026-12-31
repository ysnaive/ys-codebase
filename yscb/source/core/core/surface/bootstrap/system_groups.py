"""職責：組態擴充、VFS唯讀、空間忽略與虛擬環境四大系統TaskGroup實作。
信任：所有組態寫入、URI查詢、空間游標與環境操作皆經存取控制與Schema校驗。
並發與I/O：空間與組態寫入持單點鎖互斥，環境修復回收協調線上Daemon靜默。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Mapping, Optional, Sequence

from core.execution.runtime import (
    CONFIG_CHANGED_EVENT,
    CORE_MODULE_ID,
    ConfigChangedEventPayload,
    DispatchMode,
    Empty,
    SPACE_UPDATED_EVENT,
    SecurityTier,
    SpaceUpdatedEventPayload,
    TaskContext,
    WORKSPACE_RELOADED_EVENT,
    is_active_cross_workspace_call,
    resolve_active_caller_module,
)
from core.filesystem.fs import (
    has_symlink_raw_path,
    is_contained_nonsymlink_path,
    is_symlink_or_reparse,
    silent_unlink_contained,
    try_resolve_contained_subpath,
)
from core.filesystem.space import (
    SpaceDiffBatch,
    SpaceFileEntry,
    SpaceMatchExplain,
)
from core.filesystem.vfs import VfsCapabilities
from core.foundation import (
    DataclassCodec,
    ErrorCode,
    HostPath,
    JsonObject,
    JsonValue,
    ModuleId,
    MutableJsonObject,
    ProgressEvent,
    SemanticUri,
    SnapshotGen,
    SpaceId,
    SpacePath,
    YscbError,
    reject_nonfinite_json_constant,
    require_pure_str,
)
import core.packaging.env as _env
from core.surface.sdk import (
    ConfigSetInput,
    TaskGroup,
    task,
)
from core.surface.bootstrap.system_contracts import (
    SPACE_MUTATION_LOCK,
    SystemKernelPort,
    resolve_bound_kernel,
    SystemResultView,
    SpaceAckCursorInput,
    ConfigModuleOptInput,
    ConfigGetInput,
    ConfigInspectInput,
    ConfigUnsetInput,
    ContributesCheckInput,
    ContributesInspectInput,
    UriResolveInput,
    UriFromPathInput,
    FileLockPathOptInput,
    FileLockPathReqInput,
    FsSpacesInput,
    FsMatchInput,
    FsLsInput,
    FsHashInput,
    FsSpaceOptInput,
    FsDiffInput,
    FsScanInput,
    FsCleanInput,
    EnvCheckInput,
    EnvRepairInput,
    EnvGcInput,
)
from core.surface.bootstrap.system_access import (
    build_validated_raw_cli_local_path,
    resolve_cli_path_or_uri,
    resolve_isolated_match_target,
    verify_control_plane_mutation_access,
    reject_cross_workspace_mutation,
    verify_file_lock_target_access,
    mask_cross_ws_core_config,
    sanitize_isolated_path_error,
    verify_config_read_access,
    verify_config_write_access,
    PRIVATE_INTERNAL_URI_SCHEMES,
    SAME_WS_DENIED_URI_SCHEMES,
    verify_uri_inspection_access,
    filter_caller_space_entries,
    filter_caller_diff_batch,
    is_space_spec_visible_to_caller,
    require_visible_space_spec,
    verify_space_cursor_read_access,
    filter_visible_space_specs_for_caller,
    scrub_space_status_for_caller,
    resolve_visible_space_status,
    verify_fs_clean_access,
    verify_space_cursor_owner_access,
    resolve_module_config_schema,
    lookup_dotted_config_value,
)
from core.surface.bootstrap.system_pkg_ops import (
    quiesce_online_daemon,
    resume_or_shutdown_online_daemon,
)


def run_space_scan_batches(
    kernel: SystemKernelPort,
    ctx: TaskContext,
    *,
    space_id: Optional[str],
    force: bool,
) -> tuple[SpaceDiffBatch, ...]:
    """入k,ctx,參數->驗權掃描發事件->回元組"""
    caller_mod = resolve_active_caller_module()
    restricted_caller = caller_mod is not None and caller_mod != CORE_MODULE_ID
    changed_spaces: list[str] = []
    batches: list[SpaceDiffBatch] = []
    if space_id is not None:
        if restricted_caller:
            parsed_sid = SpaceId.parse(space_id)
            if parsed_sid.name in ("gitignore", "readonly"):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{caller_mod}' is not permitted to scan reserved space '{parsed_sid}'.",
                )
            _ = require_visible_space_spec(kernel, parsed_sid)
        ctx.report_progress(
            ProgressEvent(phase="scan", completed=0, total=1, message=f"Scanning space {space_id}...")
        )
        raw_batch = kernel.space_scanner.scan(space_id, force=force, cancel_token=ctx.cancel_token)
        batch = filter_caller_diff_batch(kernel, raw_batch)
        batches.append(batch)
        if batch.has_changes:
            changed_spaces.append(str(batch.space_id))
        ctx.report_progress(
            ProgressEvent(phase="scan", completed=1, total=1, message=f"Scanned space {batch.space_id}")
        )
    else:
        all_specs = kernel.space_registry.list_spaces()
        target_specs = [
            s_spec
            for s_spec in all_specs
            if s_spec.space_id.name not in ("gitignore", "readonly")
            and (
                not restricted_caller
                or is_space_spec_visible_to_caller(s_spec, all_specs=all_specs, kernel=kernel)
            )
        ]
        total_spaces = len(target_specs)
        if total_spaces > 0:
            ctx.report_progress(
                ProgressEvent(
                    phase="scan",
                    completed=0,
                    total=total_spaces,
                    message=f"Scanning {total_spaces} spaces...",
                )
            )
        for idx, s_spec in enumerate(target_specs, 1):
            raw_b = kernel.space_scanner.scan(s_spec.space_id, force=force, cancel_token=ctx.cancel_token)
            b = filter_caller_diff_batch(kernel, raw_b)
            batches.append(b)
            if b.has_changes:
                changed_spaces.append(str(b.space_id))
            ctx.report_progress(
                ProgressEvent(
                    phase="scan",
                    completed=idx,
                    total=total_spaces,
                    message=f"Scanned space {s_spec.space_id}",
                )
            )
    if changed_spaces:
        ctx.emit(SPACE_UPDATED_EVENT, SpaceUpdatedEventPayload(spaces=tuple(changed_spaces)))
    return tuple(batches)


def run_space_scan_batch_list(
    kernel: SystemKernelPort,
    ctx: TaskContext,
    *,
    space_ids: Sequence[str],
    force: bool,
) -> tuple[SpaceDiffBatch, ...]:
    """入k,ctx,多空間清單與force->逐項驗權掃描並彙總發事件->回保序SpaceDiffBatch元組"""
    if not space_ids:
        return ()
    caller_mod = resolve_active_caller_module()
    restricted_caller = caller_mod is not None and caller_mod != CORE_MODULE_ID
    validated_ids: list[SpaceId] = []
    for raw_sid in space_ids:
        parsed_sid = SpaceId.parse(raw_sid)
        if restricted_caller:
            if parsed_sid.name in ("gitignore", "readonly"):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Module '{caller_mod}' is not permitted to scan reserved space '{parsed_sid}'.",
                )
            _ = require_visible_space_spec(kernel, parsed_sid)
        validated_ids.append(parsed_sid)
    total_spaces = len(validated_ids)
    ctx.report_progress(
        ProgressEvent(phase="scan", completed=0, total=total_spaces, message=f"Scanning {total_spaces} spaces...")
    )
    changed_spaces: list[str] = []
    seen_changed: set[str] = set()
    batches: list[SpaceDiffBatch] = []
    for idx, parsed_sid in enumerate(validated_ids, 1):
        ctx.cancel_token.raise_if_cancelled()
        raw_batch = kernel.space_scanner.scan(parsed_sid, force=force, cancel_token=ctx.cancel_token)
        batch = filter_caller_diff_batch(kernel, raw_batch)
        batches.append(batch)
        if batch.has_changes:
            sp_key = str(batch.space_id)
            if sp_key not in seen_changed:
                seen_changed.add(sp_key)
                changed_spaces.append(sp_key)
        ctx.report_progress(
            ProgressEvent(phase="scan", completed=idx, total=total_spaces, message=f"Scanned space {batch.space_id}")
        )
    if changed_spaces:
        ctx.emit(SPACE_UPDATED_EVENT, SpaceUpdatedEventPayload(spaces=tuple(changed_spaces)))
    return tuple(batches)


class ConfigContributesTaskGroup(TaskGroup):
    """2x2組態與擴充群組，寫持鎖"""

    @task(
        cli=("config", "list"),
        name="core.config.list",
        summary="List merged 2x2 configuration values for one or all installed modules",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def config_list(self, req: ConfigModuleOptInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權遮罩列組態->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        if req.module is not None:
            mid = ModuleId(req.module)
            verify_config_read_access(mid)
            redacted = mask_cross_ws_core_config(
                mid,
                kernel.config_store.get_module_redacted_dict(
                    mid, schema_cls=kernel.resolve_module_config_type(mid),
                ),
            )
            return SystemResultView(f"Config for '{mid}':", {mid.value: redacted})
        verify_config_read_access(None)
        host_cfg = kernel.config_store.load_host_config()
        merged_all: MutableJsonObject = {}
        for mid in sorted(host_cfg.installed_modules.keys(), key=lambda m: m.value):
            merged_all[mid.value] = mask_cross_ws_core_config(
                mid,
                kernel.config_store.get_module_redacted_dict(
                    mid, schema_cls=kernel.resolve_module_config_type(mid),
                ),
            )
        return SystemResultView("Workspace module configurations:", merged_all)

    @task(
        cli=("config", "get"),
        name="core.config.get",
        summary="Read an effective dotted configuration key for a module",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def config_get(self, req: ConfigGetInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權讀點號鍵->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        mid = ModuleId(req.module)
        verify_config_read_access(mid)
        redacted = mask_cross_ws_core_config(
            mid,
            kernel.config_store.get_module_redacted_dict(
                mid, schema_cls=kernel.resolve_module_config_type(mid),
            ),
        )
        val = lookup_dotted_config_value(redacted, req.key)
        return SystemResultView(f"{mid}.{req.key} = {json.dumps(val, ensure_ascii=False)}", {"value": val})

    @task(
        cli=("config", "inspect"),
        name="core.config.inspect",
        summary="Inspect merged configuration and packaged JSON schema for a module",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def config_inspect(self, req: ConfigInspectInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->輸出組態與Schema（本機頂層或自查附雙層來源溯源）->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        mid = ModuleId(req.module)
        verify_config_read_access(mid)
        schema_cls = kernel.resolve_module_config_type(mid)
        merged = mask_cross_ws_core_config(
            mid,
            kernel.config_store.get_module_redacted_dict(mid, schema_cls=schema_cls),
        )
        schema_doc = resolve_module_config_schema(kernel, mid)
        payload: MutableJsonObject = {
            "module": mid.value,
            "effective": merged,
            "schema": schema_doc,
        }
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        if not cross_ws and (caller_mod is None or caller_mod in (CORE_MODULE_ID, mid)):
            layers = kernel.config_store.inspect_module_layers(mid, schema_cls=schema_cls)
            payload["project_layer"] = layers.project_layer
            payload["local_layer"] = layers.local_layer
            payload["configured_local_secrets"] = list(layers.configured_local_secrets)
        return SystemResultView(f"Configuration inspection for '{mid}':", payload)

    @task(
        cli=("schema", "inspect"),
        name="core.schema.inspect",
        summary="Inspect public configuration and extension-point JSON Schemas without exposing effective values",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def schema_inspect(self, req: ConfigModuleOptInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->彙整公開Schema->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        target = ModuleId(req.module) if req.module is not None else None
        ext_bundles = kernel.contributes_aggregator.list_extension_points(target)
        if target is not None:
            cfg_sc = resolve_module_config_schema(kernel, target)
            ctb_bundle = ext_bundles.get(target)
            ctb_sc = ctb_bundle.points_schema if ctb_bundle is not None else None
            entry_single: JsonObject = {"config_schema": cfg_sc, "contributes_schema": ctb_sc}
            return SystemResultView(
                f"Public schemas for '{target}':",
                {
                    "module": target.value,
                    "config_schema": cfg_sc,
                    "contributes_schema": ctb_sc,
                    "modules": {target.value: entry_single},
                },
            )
        known_mods: set[ModuleId] = {
            CORE_MODULE_ID,
            *ext_bundles.keys(),
            *kernel.discover_installed_manifests().keys(),
            *(rt.task_id.module_id for rt in kernel.list_route_specs()),
        }
        try:
            known_mods.update(kernel.config_store.load_host_config().installed_modules.keys())
        except (OSError, ValueError, YscbError):
            pass
        modules_out: MutableJsonObject = {}
        for m_item in sorted(known_mods, key=lambda m: m.value):
            c_sc = resolve_module_config_schema(kernel, m_item)
            b_item = ext_bundles.get(m_item)
            modules_out[m_item.value] = {
                "config_schema": c_sc,
                "contributes_schema": b_item.points_schema if b_item is not None else None,
            }
        return SystemResultView("Workspace public module schemas:", {"modules": modules_out})

    @task(
        cli=("config", "set"),
        name="core.config.set",
        summary="Validate and atomically set a module configuration key",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=SPACE_MUTATION_LOCK,
    )
    def config_set(self, req: ConfigSetInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖驗Schema寫入->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        mid = ModuleId(req.module)
        verify_config_write_access(mid, action="modify")
        try:
            parsed_val: JsonValue = json.loads(req.value, parse_constant=reject_nonfinite_json_constant)
        except ValueError:
            parsed_val = req.value
        schema_cls = kernel.resolve_module_config_type(mid)
        kernel.config_store.set_value(mid, req.key, parsed_val, local=req.local, schema_cls=schema_cls)
        kernel.reload_config_only((f"{mid.value}:{req.key}",))
        _ = kernel.sync_gitignore_and_readonly()
        ctx.emit(CONFIG_CHANGED_EVENT, ConfigChangedEventPayload(changed_paths=(f"{mid.value}:{req.key}",)))
        redacted = kernel.config_store.get_module_redacted_dict(mid, schema_cls=schema_cls)
        safe_val = lookup_dotted_config_value(redacted, req.key)
        return SystemResultView(f"Updated {mid}.{req.key}.", {"module": mid.value, "key": req.key, "value": safe_val, "local": req.local})

    @task(
        cli=("config", "unset"),
        name="core.config.unset",
        summary="Remove a configuration key from project or machine-local config layer",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=SPACE_MUTATION_LOCK,
    )
    def config_unset(self, req: ConfigUnsetInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖刪鍵發事件->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        mid = ModuleId(req.module)
        verify_config_write_access(mid, action="unset")
        removed = kernel.config_store.unset_value(mid, req.key, local=req.local)
        if removed:
            kernel.reload_config_only((f"{mid.value}:{req.key}",))
            _ = kernel.sync_gitignore_and_readonly()
            ctx.emit(CONFIG_CHANGED_EVENT, ConfigChangedEventPayload(changed_paths=(f"{mid.value}:{req.key}",)))
        return SystemResultView(
            f"Unset {mid}.{req.key} (removed={removed}).",
            {"module": mid.value, "key": req.key, "removed": removed},
        )

    @task(
        cli=("config", "reload"),
        name="core.config.reload",
        summary="Reload workspace configuration matrix, contributes, spaces, and locale catalog",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=SPACE_MUTATION_LOCK,
    )
    def config_reload(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->持鎖重載同步發事件->回View"""
        verify_config_write_access(None, action="reload")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        kernel.reload_config_only(())
        sync_res = kernel.sync_gitignore_and_readonly()
        ctx.emit(CONFIG_CHANGED_EVENT, ConfigChangedEventPayload())
        return SystemResultView("Configuration reloaded.", sync_res)

    @task(
        cli=("contributes", "list"),
        name="core.contributes.list",
        summary="List declared Contributes 2.0 extension points",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def contributes_list(self, req: ConfigModuleOptInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->列擴充點名->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        target = ModuleId(req.module) if req.module is not None else None
        bundles = kernel.contributes_aggregator.list_extension_points(target)
        out: MutableJsonObject = {}
        for mid, bundle in sorted(bundles.items(), key=lambda kv: kv[0].value):
            raw_props = bundle.points_schema.get("properties")
            pt_names = sorted(k for k in raw_props.keys() if type(k) is str) if isinstance(raw_props, Mapping) else []
            out[mid.value] = pt_names
        return SystemResultView("Extension points:", out)

    @task(
        cli=("contributes", "check"),
        name="core.contributes.check",
        summary="Validate all donor contributes payloads against target _schema.json contracts",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def contributes_check(self, req: ContributesCheckInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->限core驗擴充貢獻->回View"""
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        if cross_ws or (caller_mod is not None and caller_mod != CORE_MODULE_ID):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Caller is not permitted to run workspace-wide contributes validation.",
            )
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        reports = kernel.contributes_aggregator.validate_all(strict=req.strict)
        all_ok = all(r.ok for r in reports)
        encoded = [DataclassCodec.encode_object(r) for r in reports]
        return SystemResultView(
            f"Contributes validation ok={all_ok}.",
            {"ok": all_ok, "reports": encoded},
            code=0 if all_ok else 1,
        )

    @task(
        cli=("contributes", "inspect"),
        name="core.contributes.inspect",
        summary="Inspect merged Contributes 2.0 payload and optional ProvenanceGraph for a module",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def contributes_inspect(self, req: ContributesInspectInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權輸出聚合溯源->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        mid = ModuleId(req.module)
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        if cross_ws or (caller_mod is not None and caller_mod != CORE_MODULE_ID and mid != caller_mod):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Caller is not permitted to inspect contributes metadata for '{mid}'.",
            )
        agg = kernel.contributes_aggregator.aggregate(mid, strict=False)
        res: MutableJsonObject = {
            "target_module": mid.value,
            "merged": agg.raw_merged,
        }
        if req.provenance:
            res["provenance"] = agg.provenance.to_json()
        return SystemResultView(f"Aggregated contributes for '{mid}':", res)


class VfsReadonlyTaskGroup(TaskGroup):
    """URI與唯讀鎖群組，寫持鎖"""

    @task(
        cli=("uri", "list"),
        name="core.uri.list",
        summary="List all mounted Scheme B semantic URI protocols and capabilities",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def uri_list(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->列可見URI遮路徑->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        private_schemes = (
            (PRIVATE_INTERNAL_URI_SCHEMES | {"storage.local", "cache"})
            if cross_ws
            else SAME_WS_DENIED_URI_SCHEMES
        )
        enforce_filter = cross_ws or caller_mod != CORE_MODULE_ID
        rules: list[JsonValue] = []
        for r in kernel.mount_table.list_rules():
            if enforce_filter and r.scheme in private_schemes:
                continue
            prov_caps = kernel.mount_table.get_provider(r.scheme).base_capabilities
            expose_phys = VfsCapabilities.PHYSICAL_PATH in prov_caps and not cross_ws
            rules.append(
                {
                    "scheme": r.scheme,
                    "target_path": str(r.target_path) if (expose_phys and r.target_path is not None) else None,
                    "target_uri": str(r.target_uri) if r.target_uri is not None else None,
                    "description": r.description,
                }
            )
        return SystemResultView(f"Mounted URI schemes ({len(rules)}):", {"schemes": rules})

    @task(
        cli=("uri", "resolve"),
        name="core.uri.resolve",
        summary="Resolve a semantic URI to its canonical physical HostPath",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def uri_resolve(self, req: UriResolveInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權解析路徑->回View/拋錯"""
        if is_active_cross_workspace_call():
            raise YscbError(ErrorCode.ACCESS_DENIED, "Cross-workspace caller cannot resolve physical host paths.")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        uri = SemanticUri.parse(req.uri)
        caller_mod = resolve_active_caller_module()
        if uri.uses_module_placeholder:
            if caller_mod is None:
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Unbound module placeholder '@/' in URI: {uri}")
            uri = uri.bind_module(caller_mod)
        verify_uri_inspection_access(kernel, uri, None, action="resolve")
        eff_caps = kernel.mount_table.get_provider(uri.scheme).get_capabilities(uri)
        if VfsCapabilities.PHYSICAL_PATH not in eff_caps:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Scheme '{uri.scheme}://' does not expose physical host paths.",
            )
        resolved = kernel.mount_table.resolve_physical(uri)
        verify_uri_inspection_access(kernel, uri, resolved, action="resolve")
        return SystemResultView(str(resolved), {"uri": str(uri), "path": str(resolved)})

    @task(
        cli=("uri", "to-uri"),
        name="core.uri.to_uri",
        summary="Convert a physical filesystem path to its canonical SemanticUri",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def uri_from_path(self, req: UriFromPathInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->隔離VFS反查URI->回View/拋錯"""
        if is_active_cross_workspace_call():
            raise YscbError(ErrorCode.ACCESS_DENIED, "Cross-workspace caller cannot inspect physical host paths.")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        caller_mod = resolve_active_caller_module()
        if caller_mod is not None and caller_mod != CORE_MODULE_ID:
            clean_p = require_pure_str(req.path, "path", non_empty=True).strip()
            if "://" in clean_p:
                pre_u = SemanticUri.parse(clean_p)
                if pre_u.uses_module_placeholder:
                    pre_u = pre_u.bind_module(caller_mod)
                verify_uri_inspection_access(kernel, pre_u, None, action="inspect")
                clean_p = str(pre_u)
            caller_vfs = kernel.scoped_vfs_for_module(caller_mod)
            resolved_u = caller_vfs.resolve_caller_uri(clean_p, ctx.caller_cwd)
            verify_uri_inspection_access(kernel, resolved_u, None, action="inspect")
            hp_opt = caller_vfs.try_get_physical_path(resolved_u)
            verify_uri_inspection_access(kernel, resolved_u, hp_opt, action="inspect")
            shown_p = str(hp_opt) if hp_opt is not None else str(resolved_u)
            return SystemResultView(str(resolved_u), {"path": shown_p, "uri": str(resolved_u)})
        clean_cli = require_pure_str(req.path, "path", non_empty=True).strip()
        if "://" in clean_cli:
            cli_u = SemanticUri.parse(clean_cli)
            if cli_u.uses_module_placeholder:
                if caller_mod is None:
                    raise YscbError(ErrorCode.ACCESS_DENIED, f"Unbound module placeholder '@/' in URI: {cli_u}")
                cli_u = cli_u.bind_module(caller_mod)
            clean_cli = str(cli_u)
        hp = resolve_cli_path_or_uri(kernel, clean_cli, ctx.caller_cwd)
        uri = kernel.mount_table.to_uri(hp)
        verify_uri_inspection_access(kernel, uri, hp, action="inspect")
        uri_str = str(uri) if uri is not None else None
        return SystemResultView(uri_str or "Unmapped path", {"path": str(hp), "uri": uri_str})

    @task(
        cli=("uri", "check"),
        name="core.uri.check",
        summary="Verify health of all mounted standard and contributed URI schemes",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def uri_check(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->查掛載健康脫敏->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        private_schemes = (
            (PRIVATE_INTERNAL_URI_SCHEMES | {"storage.local", "cache"})
            if cross_ws
            else SAME_WS_DENIED_URI_SCHEMES
        )
        enforce_filter = cross_ws or caller_mod != CORE_MODULE_ID
        raw_entries = kernel.mount_table.check_health()
        all_ok = all(e.healthy for e in raw_entries if not (enforce_filter and e.scheme in private_schemes))
        out_entries: list[JsonValue] = []
        for e in raw_entries:
            if enforce_filter and e.scheme in private_schemes:
                continue
            prov_caps = kernel.mount_table.get_provider(e.scheme).base_capabilities
            can_expose_path = VfsCapabilities.PHYSICAL_PATH in prov_caps and not cross_ws
            encoded_e = dict(DataclassCodec.encode_object(e))
            if not can_expose_path:
                encoded_e["detail"] = "healthy" if e.healthy else f"Mount '{e.scheme}://' is unhealthy."
            out_entries.append(encoded_e)
        return SystemResultView(
            f"URI mount health ok={all_ok}.",
            {"healthy": all_ok, "entries": out_entries},
            code=0 if all_ok else 1,
        )

    @task(
        cli=("file-lock", "status"),
        name="core.file_lock.status",
        summary="Inspect VFS readonly protection and OS readonly attribute status",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def file_lock_status(self, req: FileLockPathOptInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權查唯讀鎖->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        st_caller = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        enforce_isolation = (st_caller is not None and st_caller != CORE_MODULE_ID) or cross_ws
        expose_physical = not cross_ws
        if req.path is not None:
            clean_st = require_pure_str(req.path, "path", non_empty=True).strip()
            if enforce_isolation and "://" not in clean_st:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    "Module and cross-workspace callers must pass a SemanticUri to 'core.file_lock.status'.",
                )
            if "://" in clean_st:
                pre_st_u = SemanticUri.parse(clean_st)
                if pre_st_u.uses_module_placeholder:
                    if st_caller is not None and not cross_ws:
                        pre_st_u = pre_st_u.bind_module(st_caller)
                    else:
                        raise YscbError(ErrorCode.ACCESS_DENIED, f"Unbound module placeholder '@/' in URI: {pre_st_u}")
                verify_uri_inspection_access(kernel, pre_st_u, None, action="inspect")
                clean_st = str(pre_st_u)
            try:
                hp = resolve_cli_path_or_uri(kernel, clean_st, ctx.caller_cwd)
            except YscbError as exc:
                raise sanitize_isolated_path_error(exc, clean_st, hide_phys=cross_ws) from exc
            mapped_uri = kernel.mount_table.to_uri(hp)
            if mapped_uri is None:
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    "Cannot inspect target: path is outside workspace managed mounts.",
                )
            if enforce_isolation:
                verify_file_lock_target_access(kernel, hp, action="inspect")
            prot = kernel.readonly_policy.is_protected(hp)
            os_ro = kernel.readonly_policy.is_os_readonly(hp)
            shown_path = str(hp) if expose_physical else str(mapped_uri)
            return SystemResultView(
                f"{shown_path}: protected={prot}, os_readonly={os_ro}",
                {"path": shown_path, "protected": prot, "os_readonly": os_ro},
            )
        ro_spaces = [
            s
            for s in kernel.space_registry.list_spaces()
            if s.space_id.name == "readonly" and s.space_id.owner != ""
        ]
        files: list[JsonValue] = []
        for sp_spec in ro_spaces:
            sp_owner = sp_spec.space_id.owner
            try:
                iter_entries = list(kernel.space_registry.iter_files(sp_spec.space_id))
            except YscbError:
                continue
            for fe in iter_entries:
                if sp_owner != "core" and kernel.is_reserved_control_plane_path(fe.abs_path, owner=sp_owner):
                    continue
                if enforce_isolation:
                    try:
                        verify_file_lock_target_access(kernel, fe.abs_path, action="inspect")
                    except YscbError:
                        continue
                if expose_physical:
                    out_path_str = str(fe.abs_path)
                else:
                    fe_uri = kernel.mount_table.to_uri(fe.abs_path)
                    if fe_uri is None:
                        continue
                    out_path_str = str(fe_uri)
                files.append(
                    {
                        "space": str(sp_spec.space_id),
                        "path": out_path_str,
                        "os_readonly": kernel.readonly_policy.is_os_readonly(fe.abs_path),
                    }
                )
        return SystemResultView(f"Readonly-protected files ({len(files)}):", {"files": files})

    @task(
        cli=("file-lock", "sync"),
        name="core.file_lock.sync",
        summary="Synchronize OS readonly attributes across all <owner>/readonly spaces",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=SPACE_MUTATION_LOCK,
    )
    def file_lock_sync(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->持鎖同步忽略唯讀->回View"""
        verify_control_plane_mutation_access("synchronize workspace file locks")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        res = kernel.sync_gitignore_and_readonly()
        return SystemResultView("Readonly file locks synchronized.", res)

    def _run_file_lock_op(self, req: FileLockPathReqInput, ctx: TaskContext, *, lock: bool) -> SystemResultView:
        """入req,ctx,lock->持雙鎖加減唯讀鎖->回View"""
        action = "lock" if lock else "unlock"
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        st_caller = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        enforce_isolation = (st_caller is not None and st_caller != CORE_MODULE_ID) or cross_ws
        expose_physical = not cross_ws
        clean_raw = require_pure_str(req.path, "path", non_empty=True).strip()
        if enforce_isolation and "://" not in clean_raw:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Module and cross-workspace callers must pass a SemanticUri to 'core.file_lock.{action}'.",
            )
        if cross_ws:
            raise YscbError(ErrorCode.ACCESS_DENIED, f"Cross-workspace caller is not permitted to {action} files.")
        eff_raw = clean_raw
        if "://" in clean_raw:
            parsed_u = SemanticUri.parse(clean_raw)
            if parsed_u.uses_module_placeholder:
                if st_caller is not None and not cross_ws:
                    parsed_u = parsed_u.bind_module(st_caller)
                else:
                    raise YscbError(ErrorCode.ACCESS_DENIED, f"Unbound module placeholder '@/' in URI: {parsed_u}")
            verify_uri_inspection_access(kernel, parsed_u, None, action=action)
            eff_raw = str(parsed_u)
        with kernel.space_sync_guard():
            try:
                hp = resolve_cli_path_or_uri(kernel, eff_raw, ctx.caller_cwd)
            except YscbError as exc:
                raise sanitize_isolated_path_error(exc, eff_raw, hide_phys=cross_ws) from exc
            mapped_uri = kernel.mount_table.to_uri(hp)
            verify_file_lock_target_access(kernel, hp, action=action)
            changed = kernel.readonly_policy.lock_file(hp) if lock else kernel.readonly_policy.unlock_file(hp)
        shown_path = str(hp) if expose_physical else str(mapped_uri or eff_raw)
        verb = "Locked" if lock else "Unlocked"
        key = "locked" if lock else "unlocked"
        return SystemResultView(f"{verb} {shown_path}: {changed}", {"path": shown_path, key: changed})

    @task(
        cli=("file-lock", "lock"),
        name="core.file_lock.lock",
        summary="Apply OS readonly lock to a specific file",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=SPACE_MUTATION_LOCK,
    )
    def file_lock_lock(self, req: FileLockPathReqInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持雙鎖加唯讀鎖->回View"""
        return self._run_file_lock_op(req, ctx, lock=True)

    @task(
        cli=("file-lock", "unlock"),
        name="core.file_lock.unlock",
        summary="Unlock OS readonly attribute on a managed file for emergency maintenance",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.GATED,
        lock=SPACE_MUTATION_LOCK,
    )
    def file_lock_unlock(self, req: FileLockPathReqInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持雙鎖解唯讀鎖->回View"""
        return self._run_file_lock_op(req, ctx, lock=False)


class SpaceGitignoreTaskGroup(TaskGroup):
    """空間WAL與gitignore群組，寫持鎖"""

    @task(
        cli=("fs", "spaces"),
        name="core.fs.spaces",
        summary="List compiled logical file spaces",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def fs_spaces(self, req: FsSpacesInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->篩選可見空間->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        all_specs = kernel.space_registry.list_spaces()
        target_specs = all_specs if req.owner is None else kernel.space_registry.list_spaces(owner=req.owner)
        specs = filter_visible_space_specs_for_caller(target_specs, all_specs=all_specs, kernel=kernel)
        return SystemResultView(
            f"Registered spaces ({len(specs)}):",
            {"spaces": [DataclassCodec.encode_object(s) for s in specs]},
        )

    @task(
        cli=("fs", "match"),
        name="core.fs.match",
        summary="Explain rule matching provenance for a path against a logical space",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def fs_match(self, req: FsMatchInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->防symlink釋規則->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        sp_id = require_visible_space_spec(kernel, req.space_id).space_id
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        enforce_isolation = (caller_mod is not None and caller_mod != CORE_MODULE_ID) or cross_ws
        if enforce_isolation:
            resolved_u, target_hp = resolve_isolated_match_target(
                kernel,
                req.target,
                ctx.caller_cwd,
                caller_mod,
                cross_ws,
                task_name="core.fs.match",
            )
            explain = kernel.space_registry.match_path(
                sp_id,
                target_hp if target_hp is not None else resolved_u,
            )
        elif "://" in req.target:
            cli_match_u = SemanticUri.parse(req.target.strip())
            if cli_match_u.uses_module_placeholder:
                if caller_mod is not None and not cross_ws:
                    cli_match_u = cli_match_u.bind_module(caller_mod)
                else:
                    raise YscbError(
                        ErrorCode.ACCESS_DENIED,
                        f"Unbound module placeholder '@/' in URI: {cli_match_u}",
                    )
            explain = kernel.space_registry.match_path(sp_id, cli_match_u)
        else:
            raw_abs = build_validated_raw_cli_local_path(req.target, ctx.caller_cwd)
            if has_symlink_raw_path(raw_abs) or is_symlink_or_reparse(raw_abs):
                if not any(s.space_id == sp_id for s in kernel.space_registry.list_spaces()):
                    raise YscbError(ErrorCode.SPACE_NOT_FOUND, f"Logical space '{sp_id}' is not registered.")
                explain = SpaceMatchExplain(
                    space_id=sp_id,
                    matched=False,
                    reason="symlink_rejected",
                )
            else:
                explain = kernel.space_registry.match_path(sp_id, HostPath(raw_abs))
        return SystemResultView(
            f"Match {explain.space_id}: matched={explain.matched} ({explain.reason})",
            DataclassCodec.encode_object(explain),
        )

    @task(
        cli=("fs", "ls"),
        name="core.fs.ls",
        summary="Enumerate matched files inside a logical space",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def fs_ls(self, req: FsLsInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->列可見檔遮路徑->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        _ = require_visible_space_spec(kernel, req.space_id)
        raw_entries = list(kernel.space_registry.iter_files(req.space_id, pattern=req.pattern))
        entries, cross_ws = filter_caller_space_entries(kernel, req.space_id, raw_entries)
        encoded_files: list[JsonValue] = []
        for entry in entries:
            enc = dict(DataclassCodec.encode_object(entry))
            if cross_ws:
                enc["abs_path"] = None
            encoded_files.append(enc)
        return SystemResultView(
            f"Files in '{req.space_id}' ({len(entries)}):",
            {"files": encoded_files},
        )

    @task(
        cli=("fs", "hash"),
        name="core.fs.hash",
        summary="Resolve and hash a single file inside a logical space",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def fs_hash(self, req: FsHashInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->先精準定位與驗權再僅對目標檔算雜湊->回View/拋錯"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        sp_spec = require_visible_space_spec(kernel, req.space_id)
        target_rel = SpacePath.parse(req.rel_path)
        try:
            resolved_hp = kernel.space_registry.resolve_file_path(sp_spec.space_id, target_rel)
        except YscbError as exc:
            if exc.detail.code == ErrorCode.SPACE_NOT_FOUND:
                raise YscbError(
                    ErrorCode.SPACE_NOT_FOUND,
                    f"File '{target_rel}' not found in space '{req.space_id}'.",
                ) from exc
            raise
        probe_visible, _ = filter_caller_space_entries(
            kernel,
            sp_spec.space_id,
            (SpaceFileEntry(rel_path=target_rel, abs_path=resolved_hp, size_bytes=0, mtime_ns=0, content_hash=""),),
        )
        if not probe_visible:
            raise YscbError(ErrorCode.SPACE_NOT_FOUND, f"File '{target_rel}' not found in space '{req.space_id}'.")
        exact_pat = "".join(f"[{ch}]" if ch in ("*", "?", "[") else ch for ch in str(target_rel))
        raw_entries = list(kernel.space_registry.iter_files(sp_spec.space_id, pattern=exact_pat))
        visible_entries, cross_ws = filter_caller_space_entries(kernel, sp_spec.space_id, raw_entries)
        for entry in visible_entries:
            if entry.rel_path == target_rel:
                enc_entry = dict(DataclassCodec.encode_object(entry))
                if cross_ws:
                    enc_entry["abs_path"] = None
                return SystemResultView(
                    f"{entry.rel_path}: {entry.content_hash}",
                    enc_entry,
                )
        raise YscbError(ErrorCode.SPACE_NOT_FOUND, f"File '{target_rel}' not found in space '{req.space_id}'.")

    @task(
        cli=("fs", "status"),
        name="core.fs.status",
        summary="Inspect SQLite WAL generation, Merkle root, and consumer cursors for space(s)",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def fs_status(self, req: FsSpaceOptInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->讀空間WAL快照->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        if req.space_id is not None:
            st = resolve_visible_space_status(kernel, req.space_id)
            return SystemResultView(f"Space '{st.space_id}' gen={st.generation}:", DataclassCodec.encode_object(st))
        all_specs = kernel.space_registry.list_spaces()
        visible_specs = filter_visible_space_specs_for_caller(all_specs, all_specs=all_specs, kernel=kernel)
        snaps = [
            DataclassCodec.encode_object(scrub_space_status_for_caller(kernel.space_scanner.status(s.space_id)))
            for s in visible_specs
        ]
        return SystemResultView(f"Space statuses ({len(snaps)}):", {"spaces": snaps})

    @task(
        cli=("fs", "diff"),
        name="core.fs.diff",
        summary="Read unacknowledged delta batch for a consumer cursor without advancing it",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def fs_diff(self, req: FsDiffInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->驗權回過濾差異->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        _ = require_visible_space_spec(kernel, req.space_id)
        verify_space_cursor_read_access(req.consumer)
        batch = filter_caller_diff_batch(kernel, kernel.space_scanner.diff(req.space_id, req.consumer))
        return SystemResultView(
            f"Diff for '{batch.space_id}' ({batch.from_gen} -> {batch.to_gen}):",
            DataclassCodec.encode_object(batch),
        )

    @task(
        cli=("fs", "scan"),
        name="core.fs.scan",
        summary="Run incremental two-stage SQLite WAL scan across one or all spaces",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=SPACE_MUTATION_LOCK,
    )
    def fs_scan(self, req: FsScanInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖增量掃描->回View"""
        reject_cross_workspace_mutation("scan workspace spaces")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        batches = run_space_scan_batches(kernel, ctx, space_id=req.space_id, force=req.force)
        changed_cnt = sum(1 for b in batches if b.has_changes)
        res_data: JsonObject = (
            DataclassCodec.encode_object(batches[0])
            if req.space_id is not None and len(batches) == 1
            else {"batches": [DataclassCodec.encode_object(b) for b in batches]}
        )
        return SystemResultView(f"Scan completed (changed={changed_cnt}).", res_data)

    @task(
        cli=("fs", "clean"),
        name="core.fs.clean",
        summary="Clear stored space snapshots or consumer cursors safely preserving monotonicity",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
        lock=SPACE_MUTATION_LOCK,
    )
    def fs_clean(self, req: FsCleanInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖清快照游標->回View"""
        verify_fs_clean_access(req)
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        removed = kernel.space_scanner.clean(req.space_id, consumer_id=req.consumer)
        return SystemResultView(f"Cleaned {removed} space state rows.", {"removed_rows": removed})

    @task(
        cli=("fs", "ack-cursor"),
        name="core.space.ack_cursor",
        summary="Acknowledge a consumer cursor generation for a logical space using CAS verification",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=SPACE_MUTATION_LOCK,
    )
    def fs_ack_cursor(self, req: SpaceAckCursorInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖CAS推游標->回View"""
        verify_space_cursor_owner_access(req.consumer, action="acknowledge")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        resolved_id = require_visible_space_spec(kernel, req.space).space_id
        batch = SpaceDiffBatch(
            space_id=resolved_id,
            from_gen=SnapshotGen(req.from_gen),
            to_gen=SnapshotGen(req.to_gen),
            config_hash=req.config_hash,
            merkle_root=req.merkle_root,
        )
        acked = kernel.space_scanner.ack_cursor(resolved_id, req.consumer, batch)
        return SystemResultView(
            f"Ack cursor '{req.consumer}' for '{resolved_id}' ({req.from_gen} -> {req.to_gen}): acked={acked}.",
            {
                "space": str(resolved_id),
                "consumer": req.consumer,
                "from_gen": req.from_gen,
                "to_gen": req.to_gen,
                "acked": acked,
            },
        )

    @task(
        cli=("gitignore", "status"),
        name="core.gitignore.status",
        summary="Preview managed #<owner> ignore rule groups for project://.gitignore",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def gitignore_status(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->預覽gitignore區塊->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        block_txt, groups = kernel.gitignore_materializer.render_managed_block()
        return SystemResultView(
            block_txt,
            {"groups": {k: list(v) for k, v in groups.items()}},
        )

    @task(
        cli=("gitignore", "sync"),
        name="core.gitignore.sync",
        summary="Synchronize the managed block inside project://.gitignore with Zero-Touch idempotency",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.CONDITIONAL,
        lock=SPACE_MUTATION_LOCK,
    )
    def gitignore_sync(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->持雙鎖同步gitignore->回View"""
        verify_control_plane_mutation_access("synchronize workspace .gitignore")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        with kernel.space_sync_guard():
            sync_res = kernel.gitignore_materializer.sync()
        return SystemResultView(
            f"Gitignore sync modified={sync_res.changed}.",
            DataclassCodec.encode_object(sync_res),
        )


class EnvTaskGroup(TaskGroup):
    """Tier1環境探測修復回收無狀態群組"""

    @task(
        cli=("env", "list"),
        name="core.env.list",
        summary="List content-addressed Tier 1 virtual environments in yscb.venv://",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def env_list(self, ctx: TaskContext) -> SystemResultView:
        """入ctx->列環境、實體套件目錄與語意URI（跨倉遮蔽）->回View"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        cross_ws = is_active_cross_workspace_call()
        expose_physical = not cross_ws
        expose_uris = not cross_ws
        manifests = kernel.discover_installed_manifests()
        group_specs = _env.ImmutableVenvPool.resolve_group_specs(tuple(manifests.values()))
        hash_to_mods: dict[str, list[str]] = {}
        dirname_to_mods: dict[str, list[str]] = {}
        for m_id, g_spec in sorted(group_specs.items(), key=lambda kv: kv[0].value):
            hash_to_mods.setdefault(g_spec.env_hash.value, []).append(m_id.value)
            dirname_to_mods.setdefault(g_spec.dirname, []).append(m_id.value)
        items: list[JsonValue] = []
        for env_dir, meta in kernel.env_pool.list_envs():
            bound_mods = list(
                hash_to_mods.get(meta.env_hash.value, ())
                if meta is not None
                else dirname_to_mods.get(env_dir.path.name, ())
            )
            env_dirname = env_dir.path.name
            sp_dirs: list[str] = []
            sp_uris: list[str] = []
            win_sp = try_resolve_contained_subpath(env_dir, "Lib", "site-packages")
            if win_sp is not None and not is_symlink_or_reparse(str(win_sp)) and os.path.isdir(str(win_sp)):
                if is_contained_nonsymlink_path(env_dir.path, win_sp.path, is_dir=True):
                    sp_dirs.append(str(win_sp))
                    sp_uris.append(str(SemanticUri("yscb.venv", f"{env_dirname}/Lib/site-packages")))
            for lib_sub in ("lib", "lib64"):
                lib_hp = try_resolve_contained_subpath(env_dir, lib_sub)
                if lib_hp is None or is_symlink_or_reparse(str(lib_hp)) or not os.path.isdir(str(lib_hp)):
                    continue
                try:
                    with os.scandir(str(lib_hp)) as it_py:
                        py_dirs = sorted(it_py, key=lambda e: e.name)
                except OSError:
                    continue
                for py_ent in py_dirs:
                    if not py_ent.name.startswith("python") or py_ent.is_symlink() or is_symlink_or_reparse(py_ent.path):
                        continue
                    sp_cand = Path(py_ent.path) / "site-packages"
                    if not is_symlink_or_reparse(str(sp_cand)) and os.path.isdir(str(sp_cand)):
                        if is_contained_nonsymlink_path(env_dir.path, sp_cand, is_dir=True):
                            sp_s = str(HostPath(sp_cand))
                            if sp_s not in sp_dirs:
                                sp_dirs.append(sp_s)
                            uri_s = str(SemanticUri("yscb.venv", f"{env_dirname}/{lib_sub}/{py_ent.name}/site-packages"))
                            if uri_s not in sp_uris:
                                sp_uris.append(uri_s)
            items.append(
                {
                    "env_dir": str(env_dir) if expose_physical else None,
                    "metadata": DataclassCodec.encode_object(meta) if meta is not None else None,
                    "active": bool(bound_mods),
                    "bound_modules": bound_mods,
                    "site_packages_dirs": sp_dirs if expose_physical else [],
                    "site_packages_uris": sp_uris if expose_uris else [],
                }
            )
        return SystemResultView(f"Virtual environments ({len(items)}):", {"environments": items})

    @task(
        cli=("env", "check"),
        name="core.env.check",
        summary="Run quick O(1) marker check or deep subprocess import probe on Tier 1 environments",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def env_check(self, req: EnvCheckInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->禁跨倉深檢跑探針->回View"""
        cross_ws = is_active_cross_workspace_call()
        if cross_ws and req.deep:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Cross-workspace caller is not permitted to run deep subprocess environment probes.",
            )
        expose_physical = not cross_ws
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        manifests = kernel.discover_installed_manifests()
        group_specs = _env.ImmutableVenvPool.resolve_group_specs(tuple(manifests.values()))
        if req.module is not None:
            target_mid = ModuleId(req.module)
            single_mf = manifests.get(target_mid)
            if single_mf is None:
                raise YscbError(ErrorCode.TASK_NOT_FOUND, f"Installed module '{target_mid}' not found.")
            targets = [single_mf] if target_mid in group_specs else []
        else:
            targets = [mf for mf in manifests.values() if mf.id in group_specs]
        reports: list[JsonValue] = []
        all_ok = True
        for mf in targets:
            spec = group_specs.get(mf.id)
            if spec is None:
                continue
            rep = (
                kernel.env_probe.check_deep(spec)
                if req.deep
                else kernel.env_probe.check_quick(spec)
            )
            ok = rep.quick_ok and (rep.deep_import_ok is not False)
            all_ok = all_ok and ok
            encoded_rep = dict(DataclassCodec.encode_object(rep))
            if not expose_physical:
                encoded_rep["env_dir"] = None
            reports.append({"module": mf.id.value, "report": encoded_rep})
        return SystemResultView(
            f"Environment check ok={all_ok}.",
            {"ok": all_ok, "reports": reports},
            code=0 if all_ok else 1,
        )

    @task(
        cli=("env", "repair"),
        name="core.env.repair",
        summary="Rebuild a corrupted Tier 1 virtual environment under hash lock",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def env_repair(self, req: EnvRepairInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖靜默重建環境->回View"""
        verify_control_plane_mutation_access("repair workspace virtual environments")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        mid = ModuleId(req.module)
        with kernel.installer_transaction_lock(ctx.cancel_token):
            manifests = kernel.discover_installed_manifests()
            group_specs = _env.ImmutableVenvPool.resolve_group_specs(tuple(manifests.values()))
            spec = group_specs.get(mid)
            if spec is None:
                raise YscbError(ErrorCode.CONFIG_INVALID, f"Module '{mid}' is not an installed Tier 1 module.")
            quiesced, q_epoch = quiesce_online_daemon(kernel)
            try:
                wheel_dir: Optional[HostPath] = None
                fallback_wheel_dir: Optional[HostPath] = None
                for w_parts in ((".cache", "wheels"), (".mirror", "wheels")):
                    w_cand = try_resolve_contained_subpath(kernel.yscb_root, *w_parts)
                    if w_cand is None or not os.path.isdir(str(w_cand)) or is_symlink_or_reparse(str(w_cand)):
                        continue
                    if fallback_wheel_dir is None:
                        fallback_wheel_dir = w_cand
                    try:
                        with os.scandir(str(w_cand)) as w_it:
                            has_whl = any(
                                ent.name.lower().endswith(".whl")
                                and not ent.is_symlink()
                                and ent.is_file(follow_symlinks=False)
                                and ent.stat(follow_symlinks=False).st_size > 0
                                for ent in w_it
                            )
                    except OSError:
                        has_whl = False
                    if has_whl:
                        wheel_dir = w_cand
                        break
                if wheel_dir is None:
                    wheel_dir = fallback_wheel_dir
                res = kernel.env_probe.repair(
                    spec,
                    offline=req.offline,
                    wheel_cache_dir=wheel_dir,
                    cancel_token=ctx.cancel_token,
                )
                affected_mods = tuple(
                    m_id for m_id, g_spec in group_specs.items() if g_spec.env_hash == spec.env_hash
                )
                kernel.ensure_installed_tasks_indices(affected_mods)
                kernel.reload_workspace_metadata()
                kernel.rebuild_tasks_index_cache()
                silent_unlink_contained(kernel.cache_dir, "core", "env_verify_stamp.json")
                ctx.emit(WORKSPACE_RELOADED_EVENT, Empty())
            finally:
                resume_or_shutdown_online_daemon(kernel, quiesced, q_epoch, core_mutated=False)
        return SystemResultView(f"Repaired environment for '{mid}'.", DataclassCodec.encode_object(res))

    @task(
        cli=("env", "gc"),
        name="core.env.gc",
        summary="Garbage-collect orphan staging dirs and expired inactive virtual environments",
        dispatch_mode=DispatchMode.COLD_ONLY,
        security=SecurityTier.CONDITIONAL,
    )
    def env_gc(self, req: EnvGcInput, ctx: TaskContext) -> SystemResultView:
        """入req,ctx->持鎖按需靜默回收->回View"""
        verify_control_plane_mutation_access("garbage-collect workspace virtual environments")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        with kernel.installer_transaction_lock(ctx.cancel_token):
            quiesced, q_epoch = quiesce_online_daemon(kernel) if req.all_inactive else (False, None)
            try:
                active_specs = kernel.collect_active_env_specs()
                gc_res = kernel.env_gc.collect(active_specs, force_all=req.all_inactive)
            finally:
                if quiesced:
                    resume_or_shutdown_online_daemon(kernel, quiesced, q_epoch, core_mutated=False)
        return SystemResultView("Environment GC completed.", DataclassCodec.encode_object(gc_res))
