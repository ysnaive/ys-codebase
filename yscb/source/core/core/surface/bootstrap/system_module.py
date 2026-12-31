"""職責：實作CoreSystemModule系統模組根與特權元資料轉接器；統轄六大TaskGroup與SpaceClient後端。
信任：跨倉與模組呼叫經存取控制、呼叫者所有權與控制面隔離校驗。
並發與I/O：動態空間與掃描任務持單點鎖互斥，組裝期綁定弱引用內核。
"""

from __future__ import annotations

import weakref
from dataclasses import replace
from types import MappingProxyType
from typing import Callable, Optional, Sequence

from core.execution.runtime import (
    BoundTask,
    CONFIG_CHANGED_EVENT,
    CORE_MODULE_ID,
    ConfigChangedEventPayload,
    DispatchMode,
    EncodedStepOutput,
    SPACE_REGISTRY_CHANGED_EVENT,
    SPACE_UPDATED_EVENT,
    SecurityTier,
    SpaceUpdatedEventPayload,
    TaskContext,
    TaskExposure,
    TaskMetadata,
    TaskRouteSpec,
    YscbModule,
    is_active_cross_workspace_call,
    resolve_active_caller_module,
)
from core.filesystem.fs import (
    has_symlink_raw_path,
    is_symlink_or_reparse,
)
from core.filesystem.space import (
    SpaceDiffBatch,
    SpaceFileEntry,
    SpaceSpec,
    SpaceStatusSnapshot,
)
from core.foundation import (
    ErrorCode,
    HostPath,
    JsonObject,
    JsonValue,
    ModuleId,
    SemanticUri,
    SpaceId,
    YscbError,
    require_pure_str,
)
from core.metadata.config import register_compiled_module_surface_meta
from core.surface.sdk import (
    Module,
    task,
)
from core.surface.bootstrap.system_contracts import (
    SPACE_MUTATION_LOCK,
    MUTATION_SCOPE_BY_TASK,
    INTERNAL_TRIGGER_TASKS,
    SystemKernelPort,
    resolve_bound_kernel,
    SetDynamicSpaceInput,
    ClearDynamicSpaceInput,
    SpaceScanInput,
    SpaceScanBatchInput,
    SpaceResetCursorInput,
    CompileContractsInput,
    CompileContractsOutput,
    TasksListInput,
    SpaceListInput,
    SpaceStatusInput,
    SpaceStatusBatchInput,
    SpaceFilesInput,
    SpaceFilesBatchInput,
    SpaceDiffInput,
    SpaceDiffBatchInput,
    SpaceResolveUriInput,
    SpaceResolveUrisInput,
    SpaceMatchSpacesInput,
    WatcherTriggerInput,
    ConfigChangedTriggerInput,
)
from core.surface.bootstrap.system_access import (
    verify_control_plane_mutation_access,
    reject_cross_workspace_mutation,
    resolve_isolated_match_target,
    verify_uri_inspection_access,
    is_space_file_visible_to_caller,
    filter_caller_space_entries,
    filter_caller_diff_batch,
    is_space_spec_visible_to_caller,
    require_visible_space_spec,
    verify_space_cursor_read_access,
    filter_visible_space_specs_for_caller,
    resolve_visible_space_status,
    verify_space_cursor_owner_access,
)
from core.surface.bootstrap.system_pkg_ops import (
    DaemonTaskGroup,
    PackageTaskGroup,
)
from core.surface.bootstrap.system_groups import (
    run_space_scan_batches,
    run_space_scan_batch_list,
    ConfigContributesTaskGroup,
    VfsReadonlyTaskGroup,
    SpaceGitignoreTaskGroup,
    EnvTaskGroup,
)


class _CustomizedBoundTask(BoundTask):
    """特權元資料BoundTask唯讀轉接器"""

    def __init__(
        self,
        inner: BoundTask,
        metadata: TaskMetadata[object, object],
    ) -> None:
        """入任務,元資料->快取路由->建構"""
        self._inner = inner
        self._meta = metadata
        self._route = metadata.to_route_spec()

    @property
    def task_id(self):
        """入self->讀任務ID->回TaskId"""
        return self._meta.task_id

    @property
    def route_spec(self) -> TaskRouteSpec:
        """入self->讀路由->回TaskRouteSpec"""
        return self._route

    @property
    def interactive_tty(self) -> bool:
        """入self->讀TTY旗標->回bool"""
        return self._meta.interactive_tty

    @property
    def metadata(self) -> TaskMetadata[object, object]:
        """入self->讀元資料->回TaskMetadata"""
        return self._meta

    def map_subscription_batch(self, event_id, raw_payloads):
        """入事件,負載->映射批次->回序列"""
        return self._inner.map_subscription_batch(event_id, raw_payloads)

    def execute_encoded(self, raw_input: JsonObject, ctx: TaskContext) -> JsonValue:
        """入輸入,ctx->委派執行->回JsonValue"""
        return self._inner.execute_encoded(raw_input, ctx)

    def execute_encoded_with_presentation(
        self,
        raw_input: JsonObject,
        ctx: TaskContext,
        *,
        include_presentation: bool = False,
        expected_typed_output: Optional[type[object]] = None,
        typed_output_sink: Optional[list[object]] = None,
    ) -> EncodedStepOutput:
        """入輸入,旗標->執行附排版->回StepOutput"""
        return self._inner.execute_encoded_with_presentation(
            raw_input,
            ctx,
            include_presentation=include_presentation,
            expected_typed_output=expected_typed_output,
            typed_output_sink=typed_output_sink,
        )


class _CustomizedYscbModule(YscbModule):
    """特權任務YscbModule唯讀轉接器"""

    def __init__(self, inner: YscbModule, tasks: tuple[BoundTask, ...]) -> None:
        """入模組,任務集->綁唯讀->建構"""
        self._inner = inner
        self._tasks = tasks

    @property
    def module_id(self) -> ModuleId:
        """入self->讀模組ID->回ModuleId"""
        return self._inner.module_id

    def tasks(self) -> Sequence[BoundTask]:
        """入self->回特權任務->回序列"""
        return self._tasks

    def on_init(self, workspace_root: HostPath) -> Optional[Callable[[], None]]:
        """入HostPath->取初始化鉤子->回Callable"""
        return self._inner.on_init(workspace_root)

    def on_start(self, workspace_root: HostPath) -> Optional[Callable[[], None]]:
        """入HostPath->取啟動鉤子->回Callable"""
        return self._inner.on_start(workspace_root)


class CoreSystemModule(Module):
    """Tier0系統模組；弱引用綁內核統轄六群組"""

    id = "core"
    description = "YS-Codebase Core Microkernel"
    group_summaries = MappingProxyType(
        {
            "config": "Manage workspace and machine-local module configurations",
            "contributes": "Inspect and validate Contributes 2.0 extension points and payloads",
            "daemon": "Manage the background workspace warm daemon",
            "env": "Inspect, repair, and garbage-collect Tier 1 virtual environments",
            "file-lock": "Manage VFS readonly protection and OS readonly file locks",
            "fs": "Inspect and scan compiled logical file spaces and SQLite WAL cursors",
            "gitignore": "Preview and synchronize managed project://.gitignore rule blocks",
            "schema": "Inspect public module configuration and extension-point JSON Schemas",
            "uri": "Inspect, resolve, and verify Scheme B semantic URI mounts",
        }
    )
    groups = (
        DaemonTaskGroup,
        PackageTaskGroup,
        ConfigContributesTaskGroup,
        VfsReadonlyTaskGroup,
        SpaceGitignoreTaskGroup,
        EnvTaskGroup,
    )

    def __init__(self, kernel: Optional[SystemKernelPort] = None) -> None:
        """入內核->建基底弱引用->建構"""
        super().__init__()
        self._kernel_ref: Optional[weakref.ReferenceType[SystemKernelPort]] = (
            weakref.ref(kernel) if kernel is not None else None
        )

    @property
    def kernel(self) -> Optional[SystemKernelPort]:
        """入self->解弱引用->回選配Port"""
        return self._kernel_ref() if self._kernel_ref is not None else None

    @task(
        name="core.space.set_dynamic",
        summary="Register or update a dynamic logical space owned by the calling module",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=SPACE_MUTATION_LOCK,
    )
    def set_dynamic_space(self, req: SetDynamicSpaceInput, ctx: TaskContext) -> bool:
        """入req,ctx->持鎖驗權寫空間->回bool"""
        reject_cross_workspace_mutation("modify dynamic spaces")
        caller_mod = resolve_active_caller_module()
        if caller_mod is None or (caller_mod != CORE_MODULE_ID and caller_mod != req.owner):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Caller '{caller_mod}' cannot modify dynamic spaces owned by '{req.owner}'.",
            )
        if req.owner == CORE_MODULE_ID and caller_mod != CORE_MODULE_ID:
            raise YscbError(ErrorCode.ACCESS_DENIED, "External callers cannot overwrite 'core' spaces.")
        expected_sid = SpaceId(req.owner.value, req.name)
        if req.spec.space_id != expected_sid:
            raise YscbError(
                ErrorCode.CONFIG_INVALID,
                f"Dynamic space_id '{req.spec.space_id}' must match '{expected_sid}'.",
            )
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        changed = kernel.set_dynamic_space(req.owner, req.name, req.spec)
        if changed:
            ctx.emit(SPACE_REGISTRY_CHANGED_EVENT, SpaceUpdatedEventPayload(spaces=(str(expected_sid),)))
        return changed

    @task(
        name="core.space.clear_dynamic",
        summary="Remove one or all dynamic logical spaces owned by the calling module",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=SPACE_MUTATION_LOCK,
    )
    def clear_dynamic_space(self, req: ClearDynamicSpaceInput, ctx: TaskContext) -> int:
        """入req,ctx->持鎖驗權清空間->回int"""
        reject_cross_workspace_mutation("clear dynamic spaces")
        caller_mod = resolve_active_caller_module()
        if caller_mod is None or (caller_mod != CORE_MODULE_ID and caller_mod != req.owner):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Caller '{caller_mod}' cannot clear dynamic spaces owned by '{req.owner}'.",
            )
        if req.owner == CORE_MODULE_ID and caller_mod != CORE_MODULE_ID:
            raise YscbError(ErrorCode.ACCESS_DENIED, "External callers cannot clear 'core' spaces.")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        before_specs = {str(s.space_id): s for s in kernel.space_registry.list_spaces(owner=req.owner.value)}
        removed = kernel.clear_dynamic_spaces(req.owner, req.name)
        if removed > 0:
            if req.name is not None:
                cleared_ids: tuple[str, ...] = (str(SpaceId(req.owner.value, req.name)),)
            else:
                after_specs = {str(s.space_id): s for s in kernel.space_registry.list_spaces(owner=req.owner.value)}
                diff_ids = sorted(sid for sid, old_sp in before_specs.items() if after_specs.get(sid) != old_sp)
                cleared_ids = tuple(diff_ids) if diff_ids else tuple(sorted(before_specs.keys()))
            ctx.emit(SPACE_REGISTRY_CHANGED_EVENT, SpaceUpdatedEventPayload(spaces=cleared_ids))
        return removed

    @task(
        name="core.compile_contracts",
        summary="Validate manifest.json and compile tasks.index.json, config.schema.json, and contributes/_schema.json for a module source directory",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def compile_contracts(self, req: CompileContractsInput, ctx: TaskContext) -> CompileContractsOutput:
        """入req,ctx->攔截跨倉呼叫並以隔離VFS定位源碼委派內核編譯契約->回CompileContractsOutput"""
        if is_active_cross_workspace_call():
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Cross-workspace caller is not permitted to invoke 'core.compile_contracts'.",
            )
        raw_mid = require_pure_str(req.module_id, "CompileContractsInput.module_id", non_empty=True).strip()
        try:
            mid = ModuleId(raw_mid)
        except ValueError as exc:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Invalid module_id '{raw_mid}': {exc}",
            ) from exc
        raw_uri = require_pure_str(req.source_uri, "CompileContractsInput.source_uri").strip()
        target_uri_str = raw_uri if raw_uri else f"module.source://{mid.value}"
        try:
            parsed_uri = SemanticUri.parse(target_uri_str)
        except ValueError as exc:
            raise YscbError(
                ErrorCode.CODEC_VALIDATION_FAILED,
                f"Invalid source_uri '{target_uri_str}': {exc}",
            ) from exc
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        caller_mod = resolve_active_caller_module()
        if parsed_uri.uses_module_placeholder:
            if caller_mod is None:
                raise YscbError(ErrorCode.ACCESS_DENIED, f"Unbound module placeholder '@/' in URI: {parsed_uri}")
            parsed_uri = parsed_uri.bind_module(caller_mod)
        caller_vfs = kernel.scoped_vfs_for_module(caller_mod)
        src_hp = caller_vfs.try_get_physical_path(parsed_uri)
        if src_hp is None:
            raise YscbError(
                ErrorCode.BUSINESS_FAILURE,
                f"Source URI '{parsed_uri}' does not resolve to an accessible physical directory.",
            )
        return kernel.compile_module_source_contracts(mid, src_hp)

    @task(
        name="core.tasks.list",
        summary="List registered workspace tasks metadata",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def tasks_list(self, req: TasksListInput, ctx: TaskContext) -> JsonObject:
        """入req,ctx->依可選模組過濾並排序列出已註冊任務元資料->回JsonObject"""
        filter_mod: Optional[ModuleId] = None
        if req.module_id is not None:
            try:
                raw_mid = require_pure_str(req.module_id, "TasksListInput.module_id", non_empty=True).strip()
                filter_mod = ModuleId(raw_mid)
            except ValueError as exc:
                raise YscbError(
                    ErrorCode.CODEC_VALIDATION_FAILED,
                    f"Invalid module_id '{req.module_id}': {exc}",
                ) from exc
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        items: list[JsonValue] = []
        for spec in sorted(kernel.list_route_specs(), key=lambda s: s.task_id.value):
            if filter_mod is not None and spec.task_id.module_id != filter_mod:
                continue
            cli_path_val: list[JsonValue] = list(spec.cli.command_path) if spec.cli is not None else []
            items.append(
                {
                    "task_id": spec.task_id.value,
                    "module_id": spec.task_id.module_id.value,
                    "cli_path": cli_path_val,
                    "exposure": spec.exposure.value,
                    "security": spec.security_tier.value,
                    "summary": spec.cli.summary if spec.cli is not None else "",
                }
            )
        return {
            "module_id": filter_mod.value if filter_mod is not None else None,
            "count": len(items),
            "tasks": items,
        }

    @task(
        name="core.space.list",
        summary="List compiled logical file spaces via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def list_spaces(self, req: SpaceListInput, ctx: TaskContext) -> tuple[SpaceSpec, ...]:
        """入req,ctx->過濾淨化->回SpaceSpec元組"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        all_specs = kernel.space_registry.list_spaces()
        target_specs = all_specs if req.owner is None else kernel.space_registry.list_spaces(owner=req.owner)
        return tuple(filter_visible_space_specs_for_caller(target_specs, all_specs=all_specs, kernel=kernel))

    @task(
        name="core.space.status",
        summary="Inspect SQLite WAL generation, Merkle root, and consumer cursors for a space via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def get_space_status(self, req: SpaceStatusInput, ctx: TaskContext) -> SpaceStatusSnapshot:
        """入req,ctx->驗可見回快照->回快照"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        return resolve_visible_space_status(kernel, req.space_id)

    @task(
        name="core.space.status_batch",
        summary="Inspect SQLite WAL generation, Merkle root, and consumer cursors for multiple spaces via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def get_space_status_batch(self, req: SpaceStatusBatchInput, ctx: TaskContext) -> tuple[SpaceStatusSnapshot, ...]:
        """入req,ctx->批次驗可見回保序快照元組->回元組"""
        if not req.space_ids:
            return ()
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        results: list[SpaceStatusSnapshot] = []
        for sid in req.space_ids:
            ctx.cancel_token.raise_if_cancelled()
            results.append(resolve_visible_space_status(kernel, sid))
        return tuple(results)

    @task(
        name="core.space.files",
        summary="Enumerate matched files inside a logical space via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def list_space_files(self, req: SpaceFilesInput, ctx: TaskContext) -> tuple[SpaceFileEntry, ...]:
        """入req,ctx->禁跨倉濾控制面->回元組"""
        if is_active_cross_workspace_call():
            raise YscbError(ErrorCode.ACCESS_DENIED, "Cross-workspace caller cannot enumerate physical SpaceFileEntry records.")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        _ = require_visible_space_spec(kernel, req.space_id)
        raw_entries = list(
            kernel.space_registry.iter_files(
                req.space_id,
                pattern=req.pattern,
                include_hashes=req.include_hashes,
            )
        )
        filtered, _cross = filter_caller_space_entries(kernel, req.space_id, raw_entries)
        return tuple(filtered)

    @task(
        name="core.space.files_batch",
        summary="Enumerate matched files across multiple logical spaces via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def list_space_files_batch(
        self, req: SpaceFilesBatchInput, ctx: TaskContext
    ) -> tuple[tuple[SpaceFileEntry, ...], ...]:
        """入req,ctx->禁跨倉逐空間驗權濾控制面->回保序巢狀元組"""
        if is_active_cross_workspace_call():
            raise YscbError(ErrorCode.ACCESS_DENIED, "Cross-workspace caller cannot enumerate physical SpaceFileEntry records.")
        if not req.space_ids:
            return ()
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        results: list[tuple[SpaceFileEntry, ...]] = []
        for sid in req.space_ids:
            ctx.cancel_token.raise_if_cancelled()
            _ = require_visible_space_spec(kernel, sid)
            raw_entries = list(
                kernel.space_registry.iter_files(
                    sid,
                    pattern=req.pattern,
                    include_hashes=req.include_hashes,
                )
            )
            filtered, _cross = filter_caller_space_entries(kernel, sid, raw_entries)
            results.append(tuple(filtered))
        return tuple(results)

    @task(
        name="core.space.diff",
        summary="Read unacknowledged delta batch for a consumer cursor via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def diff_space(self, req: SpaceDiffInput, ctx: TaskContext) -> SpaceDiffBatch:
        """入req,ctx->驗權回差異->回SpaceDiffBatch"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        _ = require_visible_space_spec(kernel, req.space_id)
        verify_space_cursor_read_access(req.consumer)
        return filter_caller_diff_batch(kernel, kernel.space_scanner.diff(req.space_id, req.consumer))

    @task(
        name="core.space.diff_batch",
        summary="Read unacknowledged delta batches for multiple spaces and one consumer cursor via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def diff_space_batch(self, req: SpaceDiffBatchInput, ctx: TaskContext) -> tuple[SpaceDiffBatch, ...]:
        """入req,ctx->驗權批次讀差異->回保序SpaceDiffBatch元組"""
        verify_space_cursor_read_access(req.consumer)
        if not req.space_ids:
            return ()
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        batches: list[SpaceDiffBatch] = []
        for sid in req.space_ids:
            ctx.cancel_token.raise_if_cancelled()
            _ = require_visible_space_spec(kernel, sid)
            batches.append(filter_caller_diff_batch(kernel, kernel.space_scanner.diff(sid, req.consumer)))
        return tuple(batches)

    @task(
        name="core.space.resolve_uri",
        summary="Resolve a space-relative SpacePath into a caller-validated SemanticUri via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def resolve_space_uri(self, req: SpaceResolveUriInput, ctx: TaskContext) -> SemanticUri:
        """入req,ctx->驗隔離轉URI->回SemanticUri"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        _ = require_visible_space_spec(kernel, req.space_id)
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        caller_vfs = kernel.scoped_vfs_for_module(None if cross_ws else caller_mod)
        resolved_hp = kernel.space_registry.resolve_file_path(req.space_id, req.rel_path)
        if not is_space_file_visible_to_caller(kernel, resolved_hp, caller_mod, cross_ws):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Caller is not permitted to resolve reserved path '{req.rel_path}' in space '{req.space_id}'.",
            )
        resolved_uri = caller_vfs.resolve_caller_uri(str(resolved_hp), ctx.caller_cwd)
        verify_uri_inspection_access(kernel, resolved_uri, resolved_hp, action="resolve")
        return resolved_uri

    @task(
        name="core.space.resolve_uris",
        summary="Batch-resolve space-relative SpacePaths into caller-validated SemanticUris via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def resolve_space_uris(self, req: SpaceResolveUrisInput, ctx: TaskContext) -> tuple[SemanticUri, ...]:
        """入req,ctx->驗隔離批次轉URI->回保序SemanticUri元組"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        _ = require_visible_space_spec(kernel, req.space_id)
        if not req.rel_paths:
            return ()
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        caller_vfs = kernel.scoped_vfs_for_module(None if cross_ws else caller_mod)
        resolved: list[SemanticUri] = []
        for rel_path in req.rel_paths:
            resolved_hp = kernel.space_registry.resolve_file_path(req.space_id, rel_path)
            if not is_space_file_visible_to_caller(kernel, resolved_hp, caller_mod, cross_ws):
                raise YscbError(
                    ErrorCode.ACCESS_DENIED,
                    f"Caller is not permitted to resolve reserved path '{rel_path}' in space '{req.space_id}'.",
                )
            resolved_uri = caller_vfs.resolve_caller_uri(str(resolved_hp), ctx.caller_cwd)
            verify_uri_inspection_access(kernel, resolved_uri, resolved_hp, action="resolve")
            resolved.append(resolved_uri)
        return tuple(resolved)

    @task(
        name="core.space.match_spaces",
        summary="List all compiled logical SpaceIds matching a caller-readable URI or path via SDK",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
    )
    def match_spaces(self, req: SpaceMatchSpacesInput, ctx: TaskContext) -> tuple[SpaceId, ...]:
        """入req,ctx->隔離VFS配對->回SpaceId元組"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        caller_mod = resolve_active_caller_module()
        cross_ws = is_active_cross_workspace_call()
        _uri, target_hp = resolve_isolated_match_target(
            kernel,
            req.target,
            ctx.caller_cwd,
            caller_mod,
            cross_ws,
            task_name="core.space.match_spaces",
        )
        if target_hp is None:
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                f"Cannot match logical spaces against virtual URI without physical path: '{req.target}'.",
            )
        if not is_space_file_visible_to_caller(kernel, target_hp, caller_mod, cross_ws):
            raise YscbError(
                ErrorCode.ACCESS_DENIED,
                "Caller is not permitted to match reserved control-plane path.",
            )
        matched: list[SpaceId] = []
        all_specs = kernel.space_registry.list_spaces()
        for spec in all_specs:
            if spec.space_id.owner == "" or not is_space_spec_visible_to_caller(spec, all_specs=all_specs, kernel=kernel):
                continue
            try:
                if kernel.space_registry.match_path(spec.space_id, target_hp).matched:
                    matched.append(spec.space_id)
            except YscbError as exc:
                if exc.detail.code == ErrorCode.SPACE_NOT_FOUND:
                    continue
                raise
        matched.sort(key=lambda sid: str(sid))
        return tuple(matched)

    @task(
        name="core.space.scan",
        summary="Run incremental two-stage SQLite WAL scan via SDK with single-point space mutex",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=SPACE_MUTATION_LOCK,
    )
    def scan_space(self, req: SpaceScanInput, ctx: TaskContext) -> tuple[SpaceDiffBatch, ...]:
        """入req,ctx->持鎖增量掃描->回批次元組"""
        reject_cross_workspace_mutation("scan workspace spaces")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        return run_space_scan_batches(kernel, ctx, space_id=req.space_id, force=req.force)

    @task(
        name="core.space.scan_batch",
        summary="Run incremental two-stage SQLite WAL scan across multiple spaces via SDK with single-point space mutex",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=SPACE_MUTATION_LOCK,
    )
    def scan_space_batch(self, req: SpaceScanBatchInput, ctx: TaskContext) -> tuple[SpaceDiffBatch, ...]:
        """入req,ctx->單鎖批次增量掃描->回保序批次元組"""
        reject_cross_workspace_mutation("scan workspace spaces")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        return run_space_scan_batch_list(kernel, ctx, space_ids=req.space_ids, force=req.force)

    @task(
        name="core.space.reset_cursor",
        summary="Reset an owned consumer cursor for a logical space via SDK without touching snapshots",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=SPACE_MUTATION_LOCK,
    )
    def reset_space_cursor(self, req: SpaceResetCursorInput, ctx: TaskContext) -> int:
        """入req,ctx->持鎖清游標->回int"""
        verify_space_cursor_owner_access(req.consumer, action="reset")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        resolved_id = require_visible_space_spec(kernel, req.space_id).space_id
        return kernel.space_scanner.clean(resolved_id, consumer_id=req.consumer)

    @task(
        name="watcher",
        summary="Internal daemon watcher callback patching SpaceScanner and emitting core.space_updated",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=SPACE_MUTATION_LOCK,
    )
    def on_watcher_dirty(self, req: WatcherTriggerInput, ctx: TaskContext) -> None:
        """入req,ctx->持鎖追平補髒路徑->回None"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        changed_ids: list[str] = []
        if req.startup_catchup:
            for spec in kernel.space_registry.list_spaces():
                if not spec.watch or spec.space_id.name in ("gitignore", "readonly"):
                    continue
                batch = kernel.space_scanner.scan(spec.space_id, force=False, cancel_token=ctx.cancel_token)
                if batch.has_changes:
                    changed_ids.append(str(batch.space_id))
        elif req.changed_paths:
            dirty_hps: set[HostPath] = set()
            saw_symlink_or_unresolvable = False
            for raw_p in req.changed_paths:
                if not raw_p:
                    continue
                try:
                    if is_symlink_or_reparse(raw_p) or has_symlink_raw_path(raw_p):
                        saw_symlink_or_unresolvable = True
                        continue
                except OSError:
                    saw_symlink_or_unresolvable = True
                    continue
                try:
                    dirty_hps.add(HostPath(raw_p))
                except (OSError, RuntimeError):
                    saw_symlink_or_unresolvable = True
                except (ValueError, YscbError):
                    continue
            seen_changed: set[str] = set()
            if dirty_hps:
                for batch in kernel.space_scanner.patch_paths(frozenset(dirty_hps), cancel_token=ctx.cancel_token):
                    if batch.has_changes:
                        sid_s = str(batch.space_id)
                        if sid_s not in seen_changed:
                            seen_changed.add(sid_s)
                            changed_ids.append(sid_s)
            if saw_symlink_or_unresolvable:
                for spec in kernel.space_registry.list_spaces():
                    if not spec.watch or spec.space_id.name in ("gitignore", "readonly"):
                        continue
                    batch = kernel.space_scanner.scan(spec.space_id, force=False, cancel_token=ctx.cancel_token)
                    if batch.has_changes:
                        sid_s = str(batch.space_id)
                        if sid_s not in seen_changed:
                            seen_changed.add(sid_s)
                            changed_ids.append(sid_s)
        if changed_ids:
            ctx.emit(SPACE_UPDATED_EVENT, SpaceUpdatedEventPayload(spaces=tuple(changed_ids)))

    @task(
        name="core.config.on_changed",
        summary="Internal daemon config watcher callback reloading metadata, spaces, readonly, and gitignore",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=SPACE_MUTATION_LOCK,
    )
    def on_config_changed(self, req: ConfigChangedTriggerInput, ctx: TaskContext) -> None:
        """入req,ctx->持鎖避靜默重載->回None"""
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        if kernel.is_daemon_quiesced():
            return
        if kernel.has_running_daemon():
            _ = kernel.sync_gitignore_and_readonly()
            return
        changed = kernel.reload_config_only(req.changed_paths)
        _ = kernel.sync_gitignore_and_readonly()
        if changed:
            ctx.emit(CONFIG_CHANGED_EVENT, ConfigChangedEventPayload(changed_paths=tuple(str(p) for p in req.changed_paths)))

    @task(
        name="core.space.on_dynamic_mutated",
        summary="Refresh online daemon dynamic space registry from SQLite without restarting modules or core",
        dispatch_mode=DispatchMode.HYBRID,
        security=SecurityTier.SAFE,
        lock=SPACE_MUTATION_LOCK,
    )
    def on_dynamic_space_mutated(self, ctx: TaskContext) -> tuple[str, ...]:
        """入ctx->持鎖刷動態空間->回str元組"""
        verify_control_plane_mutation_access("refresh dynamic spaces")
        kernel = resolve_bound_kernel(self, ctx.workspace_root)
        diff_spaces = kernel.refresh_dynamic_spaces_only()
        if diff_spaces:
            ctx.emit(SPACE_REGISTRY_CHANGED_EVENT, SpaceUpdatedEventPayload(spaces=diff_spaces))
        return diff_spaces

    def to_yscb_module(self) -> YscbModule:
        """入self->套特權轉接器->回YscbModule"""
        base_mod = super().to_yscb_module()
        customized: list[BoundTask] = []
        for bt in base_mod.tasks():
            tid_s = bt.task_id.value
            meta: TaskMetadata[object, object] = bt.metadata
            mut_scope = MUTATION_SCOPE_BY_TASK.get(tid_s)
            if mut_scope is not None:
                meta = replace(meta, mutation_scope=mut_scope)
            if tid_s in INTERNAL_TRIGGER_TASKS:
                meta = replace(meta, exposure=TaskExposure.INTERNAL_TRIGGER, cli=None)
            if meta is not bt.metadata:
                customized.append(_CustomizedBoundTask(bt, meta))
            else:
                customized.append(bt)
        wrapped = _CustomizedYscbModule(base_mod, tuple(customized))
        register_compiled_module_surface_meta(
            wrapped,
            aliases=tuple(type(self).aliases),
            description=type(self).description,
            group_summaries=type(self).group_summaries,
        )
        return wrapped
