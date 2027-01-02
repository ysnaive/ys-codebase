"""Unit and integration tests for core.surface.bootstrap (WorkspaceKernel, system tasks, progress, access/readonly policies)."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from typing import Mapping, Optional
from unittest import mock

from dev.testing import LogicalTestFixture

from core.execution.event import CausalLineage, EventOrdering, EventSubscriptionSpec
from core.execution.runtime import (
    CallPropagationContext,
    CallerSurface,
    ClientRoutingPolicy,
    DeferredBackgroundSubscriberBatch,
    DispatchMode,
    DispatcherHostOptions,
    InvokeRequest,
    ModuleDescriptor,
    ModuleProviderPort,
    RuntimeDispatcher,
    SecurityTier,
    SubscriptionRouteSpec,
    TaskContext,
    TaskExposure,
    TaskOutcome,
)
from core.filesystem.space import (
    SpaceDiffBatch,
    SpaceRegistry,
    SpaceSpec,
    build_stateless_readonly_matcher,
    build_stateless_readonly_owner_matcher,
)
from core.filesystem.storage import ModuleDatabase
from core.filesystem.vfs import (
    AccessPolicy,
    KernelVfs,
    MountRule,
    ReadonlyPolicy,
    UriMountTable,
    VfsCapabilities,
    VfsHub,
    build_standard_mount_rules,
)
from core.foundation import (
    ErrorCode,
    EventId,
    HostPath,
    IS_WINDOWS,
    JsonObject,
    ModuleId,
    ProgressEvent,
    SemVer4,
    SemanticUri,
    SpaceId,
    SpacePath,
    TaskId,
    YscbError,
)
from core.metadata.config import ConfigStore, ModuleManifest
from core.metadata.contributes import ContributesAggregator, core_builtin_extension_points
from core.surface.bootstrap import (
    ClearDynamicSpaceInput,
    CoreSystemModule,
    DaemonStartInput,
    SetDynamicSpaceInput,
    SpaceAckCursorInput,
    SpaceScanInput,
    SystemResultView,
    WorkspaceKernelFactory,
)
from core.surface.bootstrap.system_pkg_ops import _invoke_core_self_migration_subprocess
from core.surface.bootstrap.system_render import format_system_result_text
from core.surface.cli import (
    CORE_BOOTSTRAP_PROTOCOL_VERSION,
    CallerMode,
    CliSubscriptionSpec,
    HelpRenderer,
    TASKS_INDEX_SCHEMA_VERSION,
    build_cli_command_tree,
    compile_tasks_index,
    extract_global_flags,
    resolve_cli_invocation,
)
from core.surface.sdk import (
    Arg,
    Empty,
    MigrationRequest,
    Module,
    Option,
    TaskGroup,
    define_event,
    on_event,
    on_migrate,
    task,
)
import core.surface.sdk.advanced as sdk_adv
from core.surface.sdk.advanced import InMemoryModule, YscbClient
from _paths import CORE_SRC_ROOT, LAUNCHER_2_0_PATH
from _unit_helpers import (
    assert_raises_val_error,
    check,
    expect_yscb_code,
    init_minimal_workspace,
    provision_vfs_hub as _provision_vfs_hub,
)


class _EmptyProvider(ModuleProviderPort):
    def list_modules(self) -> tuple[ModuleDescriptor, ...]:
        return ()

    def get_module(self, module_id: ModuleId) -> Optional[ModuleDescriptor]:
        _ = module_id
        return None


@dataclass(frozen=True, slots=True)
class _NestedProgressOut:
    ok_tag: str


class _NestedProgressModule(Module):
    id = "progmod"
    description = "Test module emitting root and nested progress events"

    @task(name="parent", summary="Emit parent progress then call child")
    def parent(self, ctx: TaskContext) -> _NestedProgressOut:
        ctx.report_progress(ProgressEvent(phase="prepare", completed=1, total=2, message="parent-start"))
        child_out = ctx.call("progmod.child", output_type=_NestedProgressOut)
        check(child_out.ok and child_out.value is not None)
        ctx.report_progress(ProgressEvent(phase="finish", completed=2, total=2, message="parent-done"))
        return _NestedProgressOut(ok_tag=f"parent->{child_out.value.ok_tag}")

    @task(name="child", summary="Emit nested child progress")
    def child(self, ctx: TaskContext) -> _NestedProgressOut:
        ctx.report_progress(ProgressEvent(phase="subwork", completed=3, total=5, message="child-tick"))
        return _NestedProgressOut(ok_tag="child-ok")




def _verify_business_module_host_surface_reentry_guard(tmp_root: Path) -> None:
    ws = HostPath(tmp_root / "sdk_reentry_guard_ws")
    ws.path.mkdir(parents=True, exist_ok=True)
    _ = ws

    # Verify >64 extract_global_flags calls do not evict raw argv from WeakKeyDictionary
    builtin_idx = WorkspaceKernelFactory.builtin_cli_indices()
    held_flags = [extract_global_flags(["fs", "ls", "--pattern", "--json", "core/workspace"]) for _ in range(80)]
    first_resolved = resolve_cli_invocation(held_flags[0], builtin_idx)
    check(
        first_resolved.normalized_input.get("pattern") == "--json",
        f"GlobalCliFlags WeakKeyDictionary lost raw argv after >64 allocations: {first_resolved}",
    )

    # Verify @task and InMemoryModule.add_task reject async coroutine handlers eagerly at declaration time
    async_dec_caught = False
    try:
        async def _bad_async_task(_self: object, _ctx: TaskContext) -> str:
            return "nope"

        _ = task(_bad_async_task)
    except ValueError:
        async_dec_caught = True
    check(async_dec_caught, "@task failed to reject async coroutine function at decoration time")

    async_inmem_caught = False
    try:
        async def _bad_inmem_async(_ctx: TaskContext) -> str:
            return "nope"

        im_async = InMemoryModule("bad_async_mod")
        _ = im_async.add_task("go", _bad_inmem_async)
    except ValueError:
        async_inmem_caught = True
    check(async_inmem_caught, "InMemoryModule.add_task failed to reject async handler at registration time")

    # Verify YscbClient.local supports cross-workspace ctx.call(..., target_workspace=...) cleanly
    xws_caller = tmp_root / "sdk_xws_caller"
    xws_target = tmp_root / "sdk_xws_target"
    (xws_caller / ".yscb" / ".modules" / "core").mkdir(parents=True, exist_ok=True)
    (xws_target / ".yscb" / ".modules" / "core").mkdir(parents=True, exist_ok=True)
    (xws_caller / ".yscb" / ".modules" / "core" / "manifest.json").write_text(
        json.dumps({"id": "core", "version": "2.0.0.0", "description": "Core"}),
        encoding="utf-8",
    )
    (xws_target / ".yscb" / ".modules" / "core" / "manifest.json").write_text(
        json.dumps({"id": "core", "version": "2.0.0.0", "description": "Core"}),
        encoding="utf-8",
    )
    (xws_caller / "yscb.config.json").write_text(json.dumps({"yscb_root": ".yscb", "default_provider": "https://example.invalid/pkgs", "installed_modules": {}}), encoding="utf-8")
    (xws_target / "yscb.config.json").write_text(json.dumps({"yscb_root": ".yscb", "default_provider": "https://example.invalid/pkgs", "installed_modules": {}}), encoding="utf-8")

    class _CrossWsBridgeMod(Module):
        id = "xwsbridge"

        @task
        def ping_remote(self, ctx: TaskContext) -> str:
            _ = self
            remote_out = ctx.call(
                "core.space.list",
                {},
                target_workspace=HostPath(xws_target / ".yscb"),
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
            if not remote_out.ok:
                return f"err:{remote_out.error.code.value if remote_out.error else 'unknown'}"
            return "remote_ok"

    uninit_peer_dir = tmp_root / "sdk_uninit_peer_dir"
    uninit_peer_dir.mkdir(parents=True, exist_ok=True)

    class _UninitPeerCallerMod(Module):
        id = "uninitbridge"

        @task
        def probe_uninit(self, ctx: TaskContext) -> str:
            _ = self
            res_u = ctx.call(
                "core.status",
                {},
                target_workspace=HostPath(uninit_peer_dir),
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
            )
            return res_u.error.code.value if res_u.error is not None else "unexpected_ok"

    with sdk_adv.YscbClient.local(HostPath(xws_caller / ".yscb"), _CrossWsBridgeMod(), _UninitPeerCallerMod()) as xws_cli:
        xws_res = xws_cli.call("xwsbridge.ping_remote", force_cold=True)
        check(
            xws_res.ok and xws_res.value == "remote_ok",
            f"YscbClient.local cross-workspace ctx.call failed: {xws_res}",
        )
        uninit_res = xws_cli.call("uninitbridge.probe_uninit", force_cold=True)
        check(
            uninit_res.ok
            and uninit_res.value == ErrorCode.ACCESS_DENIED.value
            and not (uninit_peer_dir / ".cache").exists(),
            f"Cross-workspace SDK call to uninitialized dir must fail with ACCESS_DENIED without creating .cache: {uninit_res}",
        )

    imm_flags = extract_global_flags(["fs", "ls", "--pattern", "--json", "core/workspace"])
    hash_before = hash(imm_flags)
    _ = resolve_cli_invocation(imm_flags, WorkspaceKernelFactory.builtin_cli_indices())
    check(hash(imm_flags) == hash_before, "GlobalCliFlags hash must remain immutable across resolve_cli_invocation")

    # Verify YscbClient co-located Tier-1 group merges PEP 503 base + extras and shares deterministic unready group sentinel
    t1_grp_ws = tmp_root / "sdk_t1_colocated_ws"
    t1_grp_yscb = t1_grp_ws / ".yscb"
    (t1_grp_yscb / ".modules" / "grp_a").mkdir(parents=True, exist_ok=True)
    (t1_grp_yscb / ".modules" / "grp_b").mkdir(parents=True, exist_ok=True)
    (t1_grp_ws / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".yscb",
                "default_provider": "https://example.invalid",
                "installed_modules": {
                    "grp_a": {"version": "1.0.0.0", "installed_at": "2026-12-03T00:00:00Z", "provider": "local"},
                    "grp_b": {"version": "1.0.0.0", "installed_at": "2026-12-03T00:00:00Z", "provider": "local"},
                },
            }
        ),
        encoding="utf-8",
    )
    (t1_grp_yscb / ".modules" / "grp_a" / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "id": "grp_a",
                "version": "1.0.0.0",
                "description": "a",
                "venv_group": "shared_sdk_grp",
                "pip_dependencies": {"demo_pkg": ">=1.0"},
            }
        ),
        encoding="utf-8",
    )
    (t1_grp_yscb / ".modules" / "grp_b" / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "id": "grp_b",
                "version": "1.0.0.0",
                "description": "b",
                "venv_group": "shared_sdk_grp",
                "pip_dependencies": {"demo-pkg[cli,http]": "<2.0"},
            }
        ),
        encoding="utf-8",
    )
    for g_mod in ("grp_a", "grp_b"):
        (t1_grp_yscb / ".modules" / g_mod / "module_entry.py").write_text(
            f"from core.surface.sdk import Module\nclass M(Module):\n    id = {g_mod!r}\n",
            encoding="utf-8",
        )
    # Opening YscbClient and WorkspaceKernel with unbuilt shared venv_group must succeed without conflicting venv_python
    with sdk_adv.YscbClient.local(HostPath(t1_grp_yscb)) as t1_unready_cli:
        st_unready = t1_unready_cli.call("core.status", force_cold=True)
        check(st_unready.ok, f"Co-located unbuilt Tier-1 group failed core.status in YscbClient: {st_unready}")

    # Verify static '-y'/'--yes' reservation, @on_migrate signature enforcement, and core.contributes.check caller isolation
    for bad_yes_kw in ({"short": "-y"}, {"long_name": "yes"}):
        caught_yes = False
        try:
            _ = Option(**bad_yes_kw)
        except (YscbError, ValueError):
            caught_yes = True
        check(caught_yes, f"Static reserved confirmation flag {bad_yes_kw} was not rejected by Option")

    caught_rev_mig = False
    try:
        class _BadRevMigrateMod(Module):
            id = "badrevmig"

            @on_migrate
            def handle_mig(self, ctx: TaskContext, req: MigrationRequest) -> None:
                _ = (self, ctx, req)
        _ = _BadRevMigrateMod().to_yscb_module()
    except (YscbError, TypeError, ValueError):
        caught_rev_mig = True
    check(caught_rev_mig, "Reversed @on_migrate(self, ctx, req) signature must be rejected")

    class _SnooperMod(Module):
        id = "snooper"

        @task(name="probe_check")
        def probe_check(self, ctx: TaskContext) -> str:
            out = ctx.call("core.contributes.check", {"strict": True})
            return out.error.code.value if not out.ok and out.error is not None else "allowed"

    with sdk_adv.YscbClient.local(HostPath(t1_grp_yscb), _SnooperMod()) as snoop_cli:
        top_chk = snoop_cli.call("core.contributes.check", {"strict": False}, force_cold=True)
        mod_chk = snoop_cli.call("snooper.probe_check", {}, output_type=str, force_cold=True)
        check(
            top_chk.ok and mod_chk.ok and mod_chk.value == ErrorCode.ACCESS_DENIED.value,
            f"Expected top-level contributes.check allowed and sibling module denied: top={top_chk}, mod={mod_chk}",
        )

    # Verify @on_event(background_only=...) contract propagation, CLI index/client JSON round-trip, and negative bool validation
    bg_ev_meta = define_event("bgdemo.changed", Empty)

    class _BgSubMod(Module):
        id = "bgdemo"

        @on_event(bg_ev_meta, background_only=True)
        def on_bg_changed(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

        @on_event(bg_ev_meta)
        def on_sync_changed(self, ctx: TaskContext) -> None:
            _ = (self, ctx)

    bg_ymod = _BgSubMod().to_yscb_module()
    bg_routes = {t.task_id.value: t.route_spec for t in bg_ymod.tasks()}
    check(
        bg_routes["bgdemo.on_bg_changed"].subscriptions[0].background_only is True
        and bg_routes["bgdemo.on_sync_changed"].subscriptions[0].background_only is False,
        f"background_only not preserved in TaskRouteSpec: {bg_routes}",
    )
    compiled_idx = compile_tasks_index(_BgSubMod)
    idx_doc = compiled_idx.to_json_dict()
    reloaded_idx = type(compiled_idx).from_json_dict(idx_doc)
    reloaded_routes = {t.task_id.value: t.to_route_spec() for t in reloaded_idx.tasks}
    check(
        reloaded_routes["bgdemo.on_bg_changed"].subscriptions[0].background_only is True
        and reloaded_routes["bgdemo.on_sync_changed"].subscriptions[0].background_only is False,
        f"CliSubscriptionSpec round-trip failed: {reloaded_routes}",
    )
    # Legacy JSON without background_only key defaults to False; explicit background_only=True survives YscbClient disk index loading
    legacy_cli_sub = CliSubscriptionSpec.from_json_dict({"event_id": "bgdemo.changed", "payload_filter": None})
    check(legacy_cli_sub.background_only is False, f"Legacy CliSubscriptionSpec default mismatch: {legacy_cli_sub}")
    idx_ws = tmp_root / "bg_idx_client_ws"
    idx_yscb = idx_ws / ".yscb"
    (idx_yscb / ".modules" / "bgdisk").mkdir(parents=True, exist_ok=True)
    (idx_yscb / "config" / "core").mkdir(parents=True, exist_ok=True)
    (idx_ws / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "default_provider": "", "installed_modules": {"bgdisk": {"version": "1.0.0.0"}}}),
        encoding="utf-8",
    )
    (idx_yscb / ".modules" / "bgdisk" / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "bgdisk", "version": "1.0.0.0", "description": "bgdisk"}),
        encoding="utf-8",
    )
    (idx_yscb / ".modules" / "bgdisk" / "module_entry.py").write_text(
        "from core.surface.sdk import Empty, Module, TaskContext, define_event, on_event, task\n"
        "EV = define_event('bgdisk.ev', Empty)\n"
        "class M(Module):\n"
        "    id = 'bgdisk'\n"
        "    @task(name='fire')\n"
        "    def fire(self, ctx: TaskContext) -> str:\n"
        "        ctx.emit(EV, Empty())\n"
        "        return 'ok'\n"
        "    @on_event(EV, background_only=True)\n"
        "    def on_bg(self, ctx: TaskContext) -> None:\n"
        "        _ = (self, ctx)\n",
        encoding="utf-8",
    )
    (idx_yscb / ".modules" / "bgdisk" / "tasks.index.json").write_text(
        json.dumps(
            {
                "schema_version": 2,
                "module_id": "bgdisk",
                "tasks": [
                    {"task_id": "bgdisk.fire", "command_path": ["fire"], "exposure": "sdk_only", "security_tier": "safe", "dispatch_mode": "hybrid"},
                    {
                        "task_id": "bgdisk.on_bg",
                        "command_path": [],
                        "exposure": "internal_trigger",
                        "security_tier": "safe",
                        "dispatch_mode": "hybrid",
                        "subscriptions": [{"event_id": "bgdisk.ev", "payload_filter": None, "background_only": True}],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    with sdk_adv.YscbClient.local(HostPath(idx_yscb)) as bgdisk_cli:
        bgdisk_out = bgdisk_cli.call("bgdisk.fire", {}, output_type=str, force_cold=True)
        check(
            bgdisk_out.ok
            and bgdisk_out.value == "ok"
            and any(d.code == ErrorCode.DAEMON_UNAVAILABLE and d.source_task == "bgdisk.on_bg" for d in bgdisk_out.event_diagnostics),
            f"YscbClient disk tasks.index.json background_only=True not honored in cold mode: {bgdisk_out}",
        )
    for bad_bg in (1, 0, "true", None):
        for fn_label, fn_call in (
            ("on_event", lambda b=bad_bg: on_event(bg_ev_meta, background_only=b)),
            ("EventSubscriptionSpec", lambda b=bad_bg: EventSubscriptionSpec(bg_ev_meta, lambda batch: Empty(), background_only=b)),
            ("SubscriptionRouteSpec", lambda b=bad_bg: SubscriptionRouteSpec(bg_ev_meta.event_id, background_only=b)),
            ("CliSubscriptionSpec", lambda b=bad_bg: CliSubscriptionSpec(bg_ev_meta.event_id, background_only=b)),
            ("CliSubscriptionSpec.from_json_dict", lambda b=bad_bg: CliSubscriptionSpec.from_json_dict({"event_id": "bgdemo.changed", "background_only": b})),
        ):
            raised_bad = False
            try:
                fn_call()
            except ValueError:
                raised_bad = True
            check(raised_bad, f"{fn_label} accepted non-pure bool background_only={bad_bg!r}")

    # Verify DeferredBackgroundSubscriberBatch folding and negative validation
    lin_a = CausalLineage().advance(bg_ev_meta.event_id, workspace_scope="ws1")
    lin_b = CausalLineage().advance(EventId("bgdemo.other"), workspace_scope="ws1")
    b1 = DeferredBackgroundSubscriberBatch(TaskId("bgdemo.on_bg_changed"), bg_ev_meta.event_id, EventOrdering.UNORDERED, ({"n": 1},), lin_a)
    b2 = DeferredBackgroundSubscriberBatch(TaskId("bgdemo.on_bg_changed"), bg_ev_meta.event_id, EventOrdering.UNORDERED, ({"n": 2},), lin_b)
    merged_b = b1.merge_with(b2)
    check(
        b1.is_unordered is True
        and len(merged_b.payloads) == 2
        and merged_b.payloads[0]["n"] == 1
        and merged_b.payloads[1]["n"] == 2
        and bg_ev_meta.event_id in merged_b.lineage.chain
        and EventId("bgdemo.other") in merged_b.lineage.chain,
        f"DeferredBackgroundSubscriberBatch.merge_with mismatch: {merged_b}",
    )
    b_ord = DeferredBackgroundSubscriberBatch(TaskId("bgdemo.on_bg_changed"), bg_ev_meta.event_id, EventOrdering.ORDERED, ({"n": 3},), lin_a)
    b_other = DeferredBackgroundSubscriberBatch(TaskId("bgdemo.other_task"), bg_ev_meta.event_id, EventOrdering.UNORDERED, ({"n": 4},), lin_a)
    for bad_op_label, bad_op in (
        ("ordered_merge", lambda: b_ord.merge_with(b1)),
        ("target_mismatch", lambda: b1.merge_with(b_other)),
        ("empty_payloads", lambda: DeferredBackgroundSubscriberBatch(TaskId("bgdemo.on_bg_changed"), bg_ev_meta.event_id, EventOrdering.UNORDERED, (), lin_a)),
    ):
        caught_batch = False
        try:
            bad_op()
        except ValueError:
            caught_batch = True
        check(caught_batch, f"DeferredBackgroundSubscriberBatch failed to reject {bad_op_label}")




def _verify_space_scan_and_diff_deleted_space_path(tmp_root: Path) -> None:
    ws_host = tmp_root / "del_space_ws"
    ws_yscb = ws_host / "yscb"
    ws_yscb.mkdir(parents=True, exist_ok=True)
    (ws_yscb / "config").mkdir(parents=True, exist_ok=True)
    storage_dir = ws_yscb / "storage" / "delprobe"
    storage_dir.mkdir(parents=True, exist_ok=True)
    (storage_dir / "keep.py").write_text("x = 1\n", encoding="utf-8")
    (storage_dir / "gone.py").write_text("y = 2\n", encoding="utf-8")

    class _DelProbeMod(Module):
        id: ClassVar[str] = "delprobe"

        @task(name="setup")
        def setup(self, ctx: TaskContext) -> tuple[str, ...]:
            spec = SpaceSpec(
                space_id=SpaceId.parse("delprobe/src"),
                entries=(SemanticUri.parse("storage://delprobe"),),
                include=("*",),
                exclude=(),
                compose=(),
                watch=False,
            )
            ctx.spaces.set_dynamic("src", spec)
            batches = ctx.spaces.scan("delprobe/src", force=True)
            check(len(batches) == 1)
            diff = ctx.spaces.diff("delprobe/src", consumer="delprobe")
            ctx.spaces.ack_cursor(diff, consumer="delprobe")
            return tuple(sorted(p.rel_path for p in diff.added))

        @task(name="after_delete")
        def after_delete(self, ctx: TaskContext) -> tuple[tuple[str, ...], tuple[str, ...]]:
            batches = ctx.spaces.scan("delprobe/src", force=True)
            check(len(batches) == 1)
            diff = ctx.spaces.diff("delprobe/src", consumer="delprobe")
            ctx.spaces.ack_cursor(diff, consumer="delprobe")
            return (
                tuple(sorted(p.rel_path for p in batches[0].deleted)),
                tuple(sorted(p.rel_path for p in diff.deleted)),
            )

    with sdk_adv.YscbClient.local(HostPath(ws_yscb), _DelProbeMod()) as cli:
        r0 = cli.call("delprobe.setup", {}, output_type=tuple[str, ...], force_cold=True)
        check(r0.ok and len(r0.value or ()) == 2, f"Unexpected initial setup: {r0}")
        gone_rel = next(p for p in (r0.value or ()) if p.endswith("gone.py"))
        (storage_dir / "gone.py").unlink()
        r1 = cli.call("delprobe.after_delete", {}, output_type=tuple[tuple[str, ...], tuple[str, ...]], force_cold=True)
        check(r1.ok and r1.value == ((gone_rel,), (gone_rel,)), f"Expected deleted SpacePath in scan & diff: {r1}")


def _verify_a3_a4_union_config_visibility_and_scan(tmp_root: Path) -> None:
    ws_host = tmp_root / "a3_a4_ws"
    ws_yscb = ws_host / ".yscb"
    peer_host = tmp_root / "a3_a4_peer"
    peer_yscb = peer_host / ".yscb"
    for p in (
        ws_host / "src",
        ws_yscb / "config" / "core",
        ws_yscb / "config" / "mod_a",
        ws_yscb / "config" / "mod_b",
        ws_yscb / "config.local" / "mod_a",
        ws_yscb / "config.local" / "mod_c",
        ws_yscb / ".modules" / "mod_a" / "contributes",
        ws_yscb / ".modules" / "mod_b" / "contributes",
        ws_yscb / ".modules" / "mod_c" / "contributes",
        peer_yscb / "config" / "core",
    ):
        p.mkdir(parents=True, exist_ok=True)
    (ws_host / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (ws_yscb / "config" / "core" / "config.project.json").write_text('{"project_root": "./"}', encoding="utf-8")
    (ws_yscb / "config" / "mod_a" / "rules.json").write_text('{"ok": true}\n', encoding="utf-8")
    (ws_yscb / "config" / "mod_b" / "rules_b.json").write_text('{"ok": true}\n', encoding="utf-8")
    (ws_yscb / "config.local" / "mod_a" / "secret.json").write_text('{"secret": "shh"}\n', encoding="utf-8")
    (ws_yscb / "config.local" / "mod_c" / "secret_c.json").write_text('{"secret": "shh"}\n', encoding="utf-8")
    (peer_yscb / "config" / "core" / "config.project.json").write_text('{"project_root": "./"}', encoding="utf-8")
    (ws_host / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".yscb",
                "installed_modules": {
                    m: {"version": "1.0.0.0", "provider": "local", "installed_at": "2026-12-21T00:00:00Z"}
                    for m in ("mod_a", "mod_b", "mod_c")
                },
            }
        ),
        encoding="utf-8",
    )
    (peer_host / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "installed_modules": {}}),
        encoding="utf-8",
    )
    for m_name, spaces_doc in (
        (
            "mod_a",
            {
                "source": {"entries": ["project://src"], "include": ["*.py"]},
                "cfg_pub": {"entries": ["config://mod_a"], "include": ["*.json"]},
                "cfg_priv": {"entries": ["config.local://mod_a"], "include": ["*.json"]},
            },
        ),
        ("mod_b", {"source": {"entries": ["config://mod_b"], "include": ["*.json"]}}),
        ("mod_c", {"secret_mix": {"entries": ["config.local://mod_c"], "include": ["*.json"]}}),
    ):
        m_dir = ws_yscb / ".modules" / m_name
        (m_dir / "manifest.json").write_text(
            json.dumps({"schema_version": 2, "id": m_name, "version": "1.0.0.0", "description": m_name}),
            encoding="utf-8",
        )
        (m_dir / "module_entry.py").write_text("pass\n", encoding="utf-8")
        (m_dir / "contributes" / "core.json").write_text(json.dumps({"spaces": spaces_doc}), encoding="utf-8")

    inspector = InMemoryModule("inspector")

    def _inspect_same_ws(ctx: TaskContext) -> dict[str, object]:
        sp_list = ctx.call("core.space.list", {})
        list_ids = [
            str(s["space_id"]) if isinstance(s, Mapping) else str(s)
            for s in (sp_list.value if sp_list.ok and isinstance(sp_list.value, list) else [])
        ]
        f_union = ctx.call("core.space.files", {"space_id": "/source"})
        f_cfg_pub = ctx.call("core.space.files", {"space_id": "mod_a/cfg_pub"})
        from core.foundation.codec import DataclassCodec as _DC
        from core.filesystem.space import SpaceFileEntry as _SFE

        codec_enc_hits = 0
        orig_enc = _DC.encode_typed

        def _spy_enc(tp: object, val: object) -> object:
            nonlocal codec_enc_hits
            if tp == tuple[_SFE, ...]:
                codec_enc_hits += 1
            return orig_enc(tp, val)

        with mock.patch.object(_DC, "encode_typed", staticmethod(_spy_enc)):
            f_typed = ctx.spaces.list_files("/source")
        f_typed_ok = (
            isinstance(f_typed, tuple)
            and len(f_typed) == 2
            and all(type(e) is _SFE for e in f_typed)
            and all(bool(e.content_hash) for e in f_typed)
            and codec_enc_hits == 0
        )
        f_no_hash = ctx.spaces.list_files("/source", include_hashes=False)
        f_no_hash_ok = (
            isinstance(f_no_hash, tuple)
            and len(f_no_hash) == 2
            and [e.rel_path for e in f_no_hash] == [e.rel_path for e in f_typed]
            and all(e.content_hash == "" for e in f_no_hash)
        )
        bad_hash_flag_err = False
        try:
            ctx.spaces.list_files("/source", include_hashes=1)  # type: ignore[arg-type]
        except ValueError:
            bad_hash_flag_err = True
        empty_batch_uris = ctx.spaces.resolve_uris("/source", ())
        rels_for_batch = [e.rel_path for e in f_typed]
        batch_uris = ctx.spaces.resolve_uris("/source", rels_for_batch)
        single_uris = tuple(ctx.spaces.resolve_uri("/source", rp) for rp in rels_for_batch)
        bad_batch_str_err = False
        try:
            ctx.spaces.resolve_uris("/source", "mod_a/a.py")  # type: ignore[arg-type]
        except ValueError:
            bad_batch_str_err = True
        denied_batch_code = "ok"
        try:
            ctx.spaces.resolve_uris("mod_a/cfg_priv", ["secret.json"])
        except YscbError as exc:
            denied_batch_code = exc.detail.code.value
        resolve_uris_ok = (
            empty_batch_uris == ()
            and batch_uris == single_uris
            and len(batch_uris) == 2
            and bad_batch_str_err
            and denied_batch_code == "access_denied"
        )
        batch_sids = ("mod_a/source", "mod_a/cfg_pub", "/source")
        batch_enc_hits = 0

        def _spy_batch_enc(tp: object, val: object) -> object:
            nonlocal batch_enc_hits
            if tp == tuple[tuple[_SFE, ...], ...]:
                batch_enc_hits += 1
            return orig_enc(tp, val)

        with mock.patch.object(_DC, "encode_typed", staticmethod(_spy_batch_enc)):
            b_files = ctx.spaces.list_files_many(batch_sids, include_hashes=False)
        b_files_empty = ctx.spaces.list_files_many(())
        b_status_empty = ctx.spaces.status_many(())
        b_diff_empty = ctx.spaces.diff_many(())
        b_scan_empty = ctx.spaces.scan_many(())
        b_scans = ctx.spaces.scan_many(batch_sids, force=True)
        b_statuses = ctx.spaces.status_many(batch_sids)
        b_diffs = ctx.spaces.diff_many(batch_sids)
        single_statuses = tuple(ctx.spaces.status(sid) for sid in batch_sids)
        single_diffs = tuple(ctx.spaces.diff(sid) for sid in batch_sids)
        bad_many_err = False
        try:
            ctx.spaces.status_many("/source")  # type: ignore[arg-type]
        except ValueError:
            bad_many_err = True
        denied_batch_codes: list[str] = []
        for fn in (
            lambda: ctx.spaces.status_many(("mod_a/source", "mod_a/cfg_priv")),
            lambda: ctx.spaces.list_files_many(("mod_a/source", "/readonly")),
            lambda: ctx.spaces.diff_many(("mod_a/source", "mod_a/cfg_priv")),
            lambda: ctx.spaces.scan_many(("mod_a/source", "core/readonly")),
        ):
            try:
                fn()
                denied_batch_codes.append("ok")
            except YscbError as exc:
                denied_batch_codes.append(exc.detail.code.value)
        batch_rpc_ok = (
            b_files_empty == ()
            and b_status_empty == ()
            and b_diff_empty == ()
            and b_scan_empty == ()
            and len(b_files) == 3
            and [len(x) for x in b_files] == [1, 1, 2]
            and all(all(type(e) is _SFE and e.content_hash == "" for e in grp) for grp in b_files)
            and batch_enc_hits == 0
            and len(b_scans) == 3
            and [str(b.space_id) for b in b_scans] == list(batch_sids)
            and b_statuses == single_statuses
            and b_diffs == single_diffs
            and bad_many_err
            and denied_batch_codes == ["access_denied"] * 4
        )
        denied_files = [
            r.error.code.value if (not r.ok and r.error is not None) else "ok"
            for r in (
                ctx.call("core.space.files", {"space_id": sid})
                for sid in ("mod_a/cfg_priv", "/cfg_priv", "/secret_mix", "/readonly", "/gitignore")
            )
        ]
        sc_foreign = ctx.call("core.space.scan", {"space_id": "mod_a/source", "force": True})
        sc_cfg_pub = ctx.call("core.space.scan", {"space_id": "mod_a/cfg_pub", "force": True})
        sc_union = ctx.call("core.space.scan", {"space_id": "/source", "force": True})
        sc_all = ctx.call("core.space.scan", {"force": False})
        sc_all_ids = [
            str(b["space_id"]) if isinstance(b, Mapping) else str(b)
            for b in (sc_all.value if sc_all.ok and isinstance(sc_all.value, list) else [])
        ]
        denied_scans = [
            r.error.code.value if (not r.ok and r.error is not None) else "ok"
            for r in (
                ctx.call("core.space.scan", {"space_id": sid, "force": True})
                for sid in ("core/readonly", "/readonly", "core/gitignore", "/gitignore", "mod_a/cfg_priv", "/secret_mix")
            )
        ]
        return {
            "list_ids": list_ids,
            "f_union_ok": f_union.ok and isinstance(f_union.value, list) and len(f_union.value) == 2,
            "f_typed_ok": f_typed_ok,
            "f_no_hash_ok": f_no_hash_ok and bad_hash_flag_err,
            "resolve_uris_ok": resolve_uris_ok,
            "batch_rpc_ok": batch_rpc_ok,
            "f_cfg_pub_ok": f_cfg_pub.ok and isinstance(f_cfg_pub.value, list) and len(f_cfg_pub.value) == 1,
            "denied_files": denied_files,
            "sc_foreign_ok": sc_foreign.ok,
            "sc_cfg_pub_ok": sc_cfg_pub.ok,
            "sc_union_ok": sc_union.ok,
            "sc_all_ids": sc_all_ids,
            "denied_scans": denied_scans,
        }

    inspector.add_task("check_a3_a4", _inspect_same_ws)

    def _inspect_hot_scan_fast(ctx: TaskContext) -> dict[str, object]:
        r_hot = ctx.call("core.space.scan", {"space_id": "mod_a/source", "force": False})
        raw = r_hot.value if r_hot.ok else None
        if isinstance(raw, (list, tuple)) and len(raw) == 1:
            raw = raw[0]
        if isinstance(raw, Mapping):
            added = [str(p) for p in raw.get("added", [])]
            modified = [str(p) for p in raw.get("modified", [])]
            deleted = [str(p) for p in raw.get("deleted", [])]
        elif raw is not None and hasattr(raw, "modified"):
            added = [str(p) for p in getattr(raw, "added", ())]
            modified = [str(p) for p in getattr(raw, "modified", ())]
            deleted = [str(p) for p in getattr(raw, "deleted", ())]
        else:
            added, modified, deleted = [], [], []
        return {"ok": r_hot.ok, "added": added, "modified": modified, "deleted": deleted}

    inspector.add_task("check_hot_scan_fast", _inspect_hot_scan_fast)

    peer_mod = InMemoryModule("peer_probe")

    def _inspect_cross_ws(ctx: TaskContext) -> dict[str, object]:
        x_list = ctx.call("core.space.list", {}, target_workspace=HostPath(ws_yscb), routing_policy=None)
        x_ids = [
            str(s["space_id"]) if isinstance(s, Mapping) else str(s)
            for s in (x_list.value if x_list.ok and isinstance(x_list.value, list) else [])
        ]
        x_scan = ctx.call("core.space.scan", {"space_id": "/source"}, target_workspace=HostPath(ws_yscb), routing_policy=None)
        x_cfg = ctx.call("core.space.files", {"space_id": "mod_a/cfg_pub"}, target_workspace=HostPath(ws_yscb), routing_policy=None)
        x_scan_batch = ctx.call("core.space.scan_batch", {"space_ids": ["/source"]}, target_workspace=HostPath(ws_yscb), routing_policy=None)
        x_files_batch = ctx.call("core.space.files_batch", {"space_ids": ["mod_a/cfg_pub"]}, target_workspace=HostPath(ws_yscb), routing_policy=None)
        return {
            "x_ids": x_ids,
            "x_scan_code": x_scan.error.code.value if (not x_scan.ok and x_scan.error is not None) else "ok",
            "x_cfg_code": x_cfg.error.code.value if (not x_cfg.ok and x_cfg.error is not None) else "ok",
            "x_scan_batch_code": x_scan_batch.error.code.value if (not x_scan_batch.ok and x_scan_batch.error is not None) else "ok",
            "x_files_batch_code": x_files_batch.error.code.value if (not x_files_batch.ok and x_files_batch.error is not None) else "ok",
        }

    peer_mod.add_task("check_xws", _inspect_cross_ws)

    k_main = WorkspaceKernelFactory.create(HostPath(ws_host), HostPath(ws_yscb), force_cold=True, extra_modules=(inspector,))
    k_peer = WorkspaceKernelFactory.create(HostPath(peer_host), HostPath(peer_yscb), force_cold=True, extra_modules=(peer_mod,))
    try:
        res = k_main.dispatcher.invoke(InvokeRequest(TaskId("inspector.check_a3_a4"), {}, HostPath(ws_yscb), HostPath(ws_host)))
        check(res.ok and isinstance(res.value, Mapping), f"inspector.check_a3_a4 failed: {res}")
        rv = res.value if isinstance(res.value, Mapping) else {}
        l_ids = set(rv.get("list_ids", []))
        sc_ids = set(rv.get("sc_all_ids", []))
        check(
            {"/source", "mod_a/source", "mod_b/source", "mod_a/cfg_pub"} <= l_ids
            and not ({"mod_a/cfg_priv", "/cfg_priv", "/secret_mix", "/readonly", "/gitignore"} & l_ids),
            f"A3 union/config:// space list visibility mismatch: {sorted(l_ids)}",
        )
        check(
            rv.get("f_union_ok") is True
            and rv.get("f_typed_ok") is True
            and rv.get("f_no_hash_ok") is True
            and rv.get("resolve_uris_ok") is True
            and rv.get("batch_rpc_ok") is True
            and rv.get("f_cfg_pub_ok") is True
            and rv.get("denied_files") == ["access_denied"] * 5,
            f"A3 space files visibility mismatch: {rv}",
        )
        check(
            rv.get("sc_foreign_ok") is True
            and rv.get("sc_cfg_pub_ok") is True
            and rv.get("sc_union_ok") is True
            and {"/source", "mod_a/source", "mod_a/cfg_pub"} <= sc_ids
            and not ({"mod_a/cfg_priv", "/secret_mix", "/readonly", "/gitignore"} & sc_ids)
            and rv.get("denied_scans") == ["access_denied"] * 6,
            f"A4 space.scan visibility mismatch: {rv}",
        )
        xres = k_peer.dispatcher.invoke(InvokeRequest(TaskId("peer_probe.check_xws"), {}, HostPath(peer_yscb), HostPath(peer_host)))
        check(xres.ok and isinstance(xres.value, Mapping), f"peer_probe.check_xws failed: {xres}")
        xv = xres.value if isinstance(xres.value, Mapping) else {}
        x_ids_set = set(xv.get("x_ids", []))
        check(
            not ({"/source", "mod_a/cfg_pub", "mod_a/source"} & x_ids_set)
            and xv.get("x_scan_code") == "access_denied"
            and xv.get("x_cfg_code") == "access_denied"
            and xv.get("x_scan_batch_code") == "access_denied"
            and xv.get("x_files_batch_code") == "access_denied",
            f"Cross-workspace A3/A4 isolation broken: {xv}",
        )

        # Hot scan (0 changes) and small delta (1 modified file) must NOT call SpaceRegistry.iter_files
        time.sleep(0.03)
        with mock.patch.object(k_main.space_registry, "iter_files", side_effect=AssertionError("unexpected iter_files in filter_caller_diff_batch")):
            r_hot0 = k_main.dispatcher.invoke(
                InvokeRequest(TaskId("inspector.check_hot_scan_fast"), {}, HostPath(ws_yscb), HostPath(ws_host))
            )
            check(
                r_hot0.ok and isinstance(r_hot0.value, Mapping) and r_hot0.value.get("ok") is True and r_hot0.value.get("modified") == [],
                f"0-change hot scan via filter_caller_diff_batch failed: {r_hot0}",
            )
            (ws_host / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
            time.sleep(0.03)
            r_hot1 = k_main.dispatcher.invoke(
                InvokeRequest(TaskId("inspector.check_hot_scan_fast"), {}, HostPath(ws_yscb), HostPath(ws_host))
            )
            check(
                r_hot1.ok and isinstance(r_hot1.value, Mapping) and r_hot1.value.get("ok") is True and r_hot1.value.get("modified") == ["src/app.py"],
                f"1-file hot scan via filter_caller_diff_batch failed: {r_hot1}",
            )
    finally:
        k_peer.close()
        k_main.close()


def _verify_c1_core_compile_contracts_from_disk_source(tmp_root: Path) -> None:
    ws_host = tmp_root / "c1_core_ws"
    ws_yscb = ws_host / ".yscb"
    (ws_yscb / "config" / "core").mkdir(parents=True, exist_ok=True)
    (ws_host / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "installed_modules": {}}),
        encoding="utf-8",
    )
    (ws_yscb / "config" / "core" / "config.project.json").write_text('{"project_root": "./"}', encoding="utf-8")

    # 1. Disk source/core/ with custom CoreSystemModule compiled via isolated subprocess
    disk_core = ws_yscb / "source" / "core"
    for rel in (
        "core/execution/runtime",
        "core/foundation",
        "core/metadata/contributes",
        "core/surface/bootstrap",
        "core/surface/cli",
        "core/surface/sdk/advanced",
    ):
        (disk_core / rel).mkdir(parents=True, exist_ok=True)
    (disk_core / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "core", "version": "2.9.0.0", "description": "Disk Core"}),
        encoding="utf-8",
    )
    (disk_core / "core" / "__init__.py").write_text("", encoding="utf-8")
    (disk_core / "core" / "execution" / "__init__.py").write_text("", encoding="utf-8")
    (disk_core / "core" / "execution" / "runtime" / "__init__.py").write_text(
        'CORE_MODULE_ID = "core"\n', encoding="utf-8"
    )
    (disk_core / "core" / "foundation" / "__init__.py").write_text(
        "from contextlib import nullcontext\n"
        "class SchemaExporter:\n    @staticmethod\n    def export(cls, title=''): return {'title': title}\n"
        "def guard_standard_streams(): return nullcontext()\n",
        encoding="utf-8",
    )
    (disk_core / "core" / "metadata" / "__init__.py").write_text("", encoding="utf-8")
    (disk_core / "core" / "metadata" / "contributes" / "__init__.py").write_text(
        "class _Bundle:\n"
        "    def to_json(self): return {'schema_version': 2, 'target_module': 'core', 'points_schema': {'type': 'object', 'properties': {'disk_only_ep': {'type': 'string'}}}}\n"
        "def core_builtin_extension_points(): return ('disk_only_ep',)\n"
        "def compile_extension_points(mid, eps): return _Bundle()\n",
        encoding="utf-8",
    )
    (disk_core / "core" / "surface" / "__init__.py").write_text("", encoding="utf-8")
    (disk_core / "core" / "surface" / "bootstrap" / "__init__.py").write_text(
        "class CoreSystemModule: pass\n", encoding="utf-8"
    )
    (disk_core / "core" / "surface" / "sdk" / "__init__.py").write_text("", encoding="utf-8")
    (disk_core / "core" / "surface" / "sdk" / "advanced" / "__init__.py").write_text(
        "def lookup_compiled_module_contracts(mod): return (None, ())\n", encoding="utf-8"
    )
    (disk_core / "core" / "surface" / "cli" / "__init__.py").write_text(
        "from dataclasses import dataclass\n"
        "@dataclass(frozen=True)\nclass _Idx:\n    description: str = 'Disk Core'\n"
        "    def to_json_dict(self): return {'schema_version': 2, 'module_id': 'core', 'module_aliases': [], 'description': self.description, 'group_summaries': {}, 'tasks': [{'task_id': 'core.disk_only_probe', 'command_path': ['disk-probe'], 'aliases': [], 'summary': 'from disk', 'usage_pros': [], 'usage_cons': [], 'exposure': 'cli_and_sdk', 'security_tier': 'safe', 'dispatch_mode': 'hybrid', 'interactive_tty': False, 'args': [], 'options': [], 'subscriptions': [], 'periodic': None}]}\n"
        "def compile_tasks_index(mod): return _Idx()\n",
        encoding="utf-8",
    )

    # 2. Stub source/core_stub/ lacking core/surface/bootstrap/ falls back to core_builtin
    stub_core = ws_yscb / "source" / "core_stub"
    (stub_core / "core").mkdir(parents=True, exist_ok=True)
    (stub_core / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "core", "version": "2.0.0.0", "description": "Stub Core"}),
        encoding="utf-8",
    )
    (stub_core / "core" / "__init__.py").write_text("", encoding="utf-8")

    kern = WorkspaceKernelFactory.create(HostPath(ws_host), HostPath(ws_yscb), force_cold=True)
    try:
        out_disk = kern.compile_module_source_contracts(ModuleId("core"), HostPath(disk_core))
        check(
            out_disk.compiled_with == "core_subprocess"
            and out_disk.version == "2.9.0.0"
            and any(
                isinstance(t, Mapping) and t.get("task_id") == "core.disk_only_probe"
                for t in out_disk.tasks_index.get("tasks", [])
            )
            and isinstance(out_disk.contributes_schema, Mapping)
            and "disk_only_ep" in out_disk.contributes_schema.get("points_schema", {}).get("properties", {}),
            f"C1-Core must compile source/core/ from disk via subprocess: {out_disk}",
        )
        out_stub = kern.compile_module_source_contracts(ModuleId("core"), HostPath(stub_core))
        check(out_stub.compiled_with == "core_builtin", f"Expected stub fallback core_builtin: {out_stub}")
        out_real = kern.compile_module_source_contracts(ModuleId("core"), HostPath(CORE_SRC_ROOT))
        daemon_start_tasks = [
            t
            for t in out_real.tasks_index.get("tasks", [])
            if isinstance(t, Mapping) and t.get("task_id") == "core.daemon.start"
        ]
        check(
            out_real.compiled_with == "core_subprocess"
            and len(daemon_start_tasks) == 1
            and any(
                isinstance(o, Mapping) and o.get("long_name") == "ttl" and o.get("short") == "t"
                for o in daemon_start_tasks[0].get("options", [])
            ),
            f"Real CORE_SRC_ROOT compile_contracts missing core_subprocess or daemon --ttl: {out_real.compiled_with}",
        )
    finally:
        kern.close()


def _verify_p1_daemon_ttl_protocol_check_and_core_self_migrate(tmp_root: Path) -> None:
    # 1. DaemonStartInput --ttl / -t option parsing, validation, and [Internal] --supervisor help
    check(CORE_BOOTSTRAP_PROTOCOL_VERSION == 2, f"Expected CORE_BOOTSTRAP_PROTOCOL_VERSION==2, got {CORE_BOOTSTRAP_PROTOCOL_VERSION}")
    core_idx = compile_tasks_index(CoreSystemModule)
    res_long = resolve_cli_invocation(extract_global_flags(("daemon", "start", "--console", "--ttl", "42.5")), (core_idx,))
    check(
        res_long.task_entry is not None
        and res_long.task_entry.task_id == TaskId("core.daemon.start")
        and res_long.normalized_input.get("ttl_sec") == 42.5
        and res_long.normalized_input.get("console") is True,
        f"Unexpected daemon start --ttl parse: {res_long}",
    )
    res_short = resolve_cli_invocation(extract_global_flags(("daemon", "start", "-d", "-t", "15")), (core_idx,))
    check(
        res_short.normalized_input.get("ttl_sec") == 15.0 and res_short.normalized_input.get("detach") is True,
        f"Unexpected daemon start -t parse: {res_short}",
    )
    assert_raises_val_error(lambda: DaemonStartInput(ttl_sec=float("nan")))
    check(DaemonStartInput(ttl_sec=0.0).ttl_sec == 0.0, "DaemonStartInput must accept 0.0 (disable TTL)")
    cmd_tree = build_cli_command_tree((core_idx,))
    help_txt = HelpRenderer(CallerMode.HUMAN_TTY).render_node(cmd_tree.children["daemon"].children["start"])
    check(
        "-t, --ttl" in help_txt and "[Internal]" in help_txt,
        f"Expected -t/--ttl and [Internal] supervisor marker in daemon start help:\n{help_txt}",
    )

    # 2. BOOTSTRAP_PROTOCOL_VERSION mismatch detection in core_v2/yscb.py (stderr + --json -> exit 2)
    proto_ws = tmp_root / "proto_mismatch_ws"
    proto_core = proto_ws / ".yscb" / ".modules" / "core"
    for rel in ("core/foundation", "core/surface/cli", "core/surface/bootstrap"):
        (proto_core / rel).mkdir(parents=True, exist_ok=True)
    (proto_ws / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".yscb",
                "default_provider": str(tmp_root),
                "installed_modules": {
                    "core": {"version": "2.0.0.0", "provider": str(tmp_root), "installed_at": "2026-12-21T00:00:00Z"}
                },
            }
        ),
        encoding="utf-8",
    )
    (proto_core / "manifest.json").write_text(
        json.dumps({"schema_version": 2, "id": "core", "version": "2.0.0.0", "description": "mismatch core"}),
        encoding="utf-8",
    )
    (proto_core / "core" / "__init__.py").write_text("", encoding="utf-8")
    (proto_core / "core" / "foundation" / "__init__.py").write_text(
        "class HostPath:\n    def __init__(self, p): self.p = str(p)\n", encoding="utf-8"
    )
    (proto_core / "core" / "surface" / "__init__.py").write_text("", encoding="utf-8")
    (proto_core / "core" / "surface" / "bootstrap" / "__init__.py").write_text("", encoding="utf-8")
    (proto_core / "core" / "surface" / "cli" / "__init__.py").write_text(
        "CORE_BOOTSTRAP_PROTOCOL_VERSION = 999\n"
        "def register_cli_kernel_factory(*a, **kw): pass\n"
        "def main(*a, **kw): return 0\n",
        encoding="utf-8",
    )
    sub_env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "_YSCB_HOST_DIR")}
    sub_env["YSCB_OFFLINE"] = "1"
    cp_human = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(LAUNCHER_2_0_PATH), f"--host-dir={proto_ws}", "status"],
        env=sub_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15.0,
        check=False,
    )
    check(
        cp_human.returncode == 2
        and "Bootstrap protocol version mismatch" in cp_human.stderr
        and "999" in cp_human.stderr
        and "Remediation:" in cp_human.stderr,
        f"Expected exit 2 + clear stderr mismatch message: rc={cp_human.returncode} out={cp_human.stdout!r} err={cp_human.stderr!r}",
    )
    cp_json = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(LAUNCHER_2_0_PATH), f"--host-dir={proto_ws}", "status", "--json"],
        env=sub_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15.0,
        check=False,
    )
    jdoc = json.loads(cp_json.stdout) if cp_json.stdout.strip() else {}
    check(
        cp_json.returncode == 2
        and jdoc.get("ok") is False
        and isinstance(jdoc.get("error"), Mapping)
        and jdoc["error"].get("code") == "config_invalid"
        and "mismatch" in str(jdoc["error"].get("message", "")).lower()
        and bool(jdoc["error"].get("remediation")),
        f"Expected exit 2 + JSON error envelope: rc={cp_json.returncode} out={cp_json.stdout!r} err={cp_json.stderr!r}",
    )

    # 3. Core self-migration runs in a fresh isolated child Python subprocess with newly deployed .modules/core
    mig_ws = tmp_root / "core_self_mig_ws"
    mig_yscb = mig_ws / ".yscb"
    mig_core = mig_yscb / ".modules" / "core"
    marker_file = mig_ws / "core_mig_marker.txt"
    for rel in ("core/execution/runtime", "core/foundation", "core/surface/bootstrap", "core/surface/sdk"):
        (mig_core / rel).mkdir(parents=True, exist_ok=True)
    (mig_yscb / "config" / "core").mkdir(parents=True, exist_ok=True)
    (mig_yscb / "config" / "core" / "config.project.json").write_text('{"project_root": "./"}', encoding="utf-8")
    (mig_ws / "yscb.config.json").write_text(json.dumps({"yscb_root": ".yscb", "installed_modules": {}}), encoding="utf-8")
    (mig_core / "core" / "__init__.py").write_text("", encoding="utf-8")
    (mig_core / "core" / "execution" / "__init__.py").write_text("", encoding="utf-8")
    (mig_core / "core" / "execution" / "runtime" / "__init__.py").write_text('CORE_MODULE_ID = "core"\n', encoding="utf-8")
    (mig_core / "core" / "foundation" / "__init__.py").write_text(
        "from contextlib import nullcontext\n"
        "class HostPath:\n    def __init__(self, p): self.p = str(p)\n"
        "class SemVer4:\n"
        "    def __init__(self, s): self.s = s\n"
        "    @classmethod\n    def parse(cls, s): return cls(s)\n"
        "    def __str__(self): return self.s\n"
        "class YscbError(Exception): pass\n"
        "def guard_standard_streams(): return nullcontext()\n",
        encoding="utf-8",
    )
    (mig_core / "core" / "surface" / "__init__.py").write_text("", encoding="utf-8")
    (mig_core / "core" / "surface" / "sdk" / "__init__.py").write_text(
        "class MigrationRequest:\n"
        "    def __init__(self, *, old_version, new_version): self.old_version, self.new_version = old_version, new_version\n",
        encoding="utf-8",
    )
    (mig_core / "core" / "surface" / "bootstrap" / "__init__.py").write_text(
        "import os\nfrom pathlib import Path\n"
        f"_MARKER = Path({str(marker_file)!r})\n"
        "class _StubK:\n"
        "    def invoke_internal_migration(self, mid, req, ctree):\n"
        "        _MARKER.write_text(f'{mid}:{req.old_version}->{req.new_version}:{os.getpid()}:{ctree}', encoding='utf-8')\n"
        "    def rebuild_tasks_index_cache(self): pass\n"
        "    def close(self): pass\n"
        "class WorkspaceKernelFactory:\n"
        "    @staticmethod\n    def create(h, r, *, force_cold=True): return _StubK()\n",
        encoding="utf-8",
    )
    k_mig = WorkspaceKernelFactory.create(HostPath(mig_ws), HostPath(mig_yscb), force_cold=True)
    try:
        _invoke_core_self_migration_subprocess(
            k_mig,
            MigrationRequest(old_version=SemVer4.parse("2.0.0.0"), new_version=SemVer4.parse("2.1.0.0")),
            "ctree-mig-1",
        )
    finally:
        k_mig.close()
    check(marker_file.is_file(), "Expected fresh core self-migration subprocess to write marker file")
    m_parts = marker_file.read_text(encoding="utf-8").split(":")
    check(
        len(m_parts) == 4
        and m_parts[0] == "core"
        and m_parts[1] == "2.0.0.0->2.1.0.0"
        and int(m_parts[2]) != os.getpid()
        and m_parts[3] == "ctree-mig-1",
        f"Unexpected core self-migration subprocess marker: {m_parts}",
    )


from dev.testing import LogicalTestFixture




def _verify_r1b_authorized_readonly_and_contributed_yscb_subpath(fx_root: Path) -> None:
    from core.metadata.contributes.aggregator import ctb_check_contributed_target_uri

    check(
        ctb_check_contributed_target_uri(SemanticUri.parse("yscb://release"), "dev") is None,
        "yscb://release must be permitted",
    )
    check(
        ctb_check_contributed_target_uri(SemanticUri.parse("yscb://custom_bucket/nested"), "dev") is None,
        "non-reserved yscb://<subdir> must be permitted",
    )
    for forbidden_uri in (
        "yscb://",
        "yscb://.modules",
        "yscb://config.local",
        "yscb://storage.local",
        "yscb://.venv",
        "yscb://.cache",
        "yscb://.snapshots",
        "yscb://.mirror",
        "yscb://.build",
        "yscb://config",
        "yscb://storage",
        "yscb://source",
        "yscb://yscb.config.json",
        "yscb://.yscbignore",
        "yscb://custom/.git",
        "yscb://custom/sub/.git/config",
    ):
        check(
            ctb_check_contributed_target_uri(SemanticUri.parse(forbidden_uri), "dev") is not None,
            f"Reserved or root URI must remain forbidden: {forbidden_uri}",
        )
    check(
        ctb_check_contributed_target_uri(SemanticUri.parse("yscb://@/foo"), "project") is not None,
        "Project URI scheme must not allow yscb://@/ placeholder",
    )
    check(
        ctb_check_contributed_target_uri(SemanticUri.parse("yscb://@/sub"), "source") is not None,
        "Module whose ID matches a reserved yscb top segment must be blocked after binding @/",
    )

    ws_dir = fx_root / "r1b_ws"
    rel_dir = ws_dir / "host" / ".yscb" / "release"
    rel_dir.mkdir(parents=True, exist_ok=True)
    rel_rule = MountRule(
        scheme="module.release",
        target_path=HostPath(rel_dir),
        capabilities=(
            VfsCapabilities.READABLE
            | VfsCapabilities.WRITABLE
            | VfsCapabilities.PERSISTENT
            | VfsCapabilities.ENUMERABLE
            | VfsCapabilities.PHYSICAL_PATH
        ),
        provider_module=ModuleId("dev"),
    )
    fx = _provision_vfs_hub(
        ws_dir,
        extra_rules=(rel_rule,),
        access_policy=AccessPolicy(
            extra_writable_schemes={ModuleId("dev"): frozenset({"module.source", "module.build"})}
        ),
    )
    kvfs = fx.hub.for_kernel()
    demo_mf = fx.yscb_root.path / "source" / "demo" / "manifest.json"
    core_mf = fx.yscb_root.path / "source" / "core" / "manifest.json"
    rel_idx = rel_dir / "demo" / "index.json"
    for p in (demo_mf, core_mf, rel_idx):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}\n", encoding="utf-8")

    dev_ro_spec = SpaceSpec(
        space_id=SpaceId("dev", "readonly"),
        entries=(SemanticUri.parse("module.source://"), SemanticUri.parse("module.release://")),
        include=("module.source://*/manifest.json", "module.release://**"),
    )
    rogue_ro_spec = SpaceSpec(
        space_id=SpaceId("rogue", "readonly"),
        entries=(SemanticUri.parse("module.source://"),),
        include=("module.source://*/manifest.json",),
    )
    auth_map = {"dev": frozenset({"module.source", "module.build"})}
    matcher = build_stateless_readonly_matcher(
        kvfs,
        static_specs=(dev_ro_spec, rogue_ro_spec),
        authorized_readonly_schemes=auth_map,
    )
    owner_matcher = build_stateless_readonly_owner_matcher(
        kvfs,
        static_specs=(dev_ro_spec, rogue_ro_spec),
        authorized_readonly_schemes=auth_map,
    )
    check(matcher(HostPath(demo_mf)), "Authorized dev/readonly must protect module.source://demo/manifest.json")
    check(matcher(HostPath(core_mf)), "Authorized dev/readonly must protect module.source://core/manifest.json")
    check(matcher(HostPath(rel_idx)), "Authorized dev/readonly must protect module.release://demo/index.json")
    check(owner_matcher(HostPath(demo_mf), "dev"), "Authorized dev must own tunnel over demo/manifest.json")
    check(not owner_matcher(HostPath(demo_mf), "rogue"), "Unauthorized rogue must not own tunnel over demo/manifest.json")

    rogue_only_matcher = build_stateless_readonly_matcher(
        kvfs,
        static_specs=(rogue_ro_spec,),
        authorized_readonly_schemes={},
    )
    check(not rogue_only_matcher(HostPath(demo_mf)), "Unauthorized rogue/readonly must not lock module.source://")




def _verify_storage_grant_core_protection_and_readonly_filter(fx_root: Path) -> None:
    from functools import partial
    import json
    from core.execution.runtime import build_workspace_module_services_factory, resolve_vfs_access_policy
    from core.metadata.config import ConfigStore
    from core.metadata.contributes import ContributesAggregator
    from core.surface.bootstrap.factory import WorkspaceKernel
    from core.surface.sdk.client import _LazySdkWorkspaceContext

    ws = fx_root / "storage_grant_ws"
    host_p = ws / "host"
    yscb_p = host_p / ".yscb"
    proj_p = host_p / "project"
    for d_rel in ("config/core", "config/victim", "storage/core", "storage/victim", "storage/worker"):
        (yscb_p / d_rel).mkdir(parents=True, exist_ok=True)
    proj_p.mkdir(parents=True, exist_ok=True)

    rw_caps = (
        VfsCapabilities.READABLE
        | VfsCapabilities.WRITABLE
        | VfsCapabilities.PERSISTENT
        | VfsCapabilities.ENUMERABLE
        | VfsCapabilities.PHYSICAL_PATH
    )
    extra_rules = (
        MountRule(scheme="cfg.alias", target_uri=SemanticUri.parse("config://"), capabilities=rw_caps),
        MountRule(scheme="sto.alias", target_uri=SemanticUri.parse("storage://"), capabilities=rw_caps),
        MountRule(scheme="cfg.phys", target_path=HostPath(yscb_p / "config"), capabilities=rw_caps),
        MountRule(scheme="sto.phys", target_path=HostPath(yscb_p / "storage"), capabilities=rw_caps),
    )
    pol = AccessPolicy(
        extra_writable_schemes={
            ModuleId("grantmod"): frozenset({"storage", "config"}),
            ModuleId("combo"): frozenset({"storage", "config", "module.source"}),
        }
    )
    rules = build_standard_mount_rules(HostPath(host_p), HostPath(yscb_p), project_root=HostPath(proj_p), extra_rules=extra_rules)
    hub = VfsHub(UriMountTable(rules), access_policy=pol)

    worker_vfs = hub.for_module(ModuleId("worker"))
    worker_vfs.write_text("storage://@/self.txt", "mine")
    check(worker_vfs.read_text("storage://worker/self.txt") == "mine", "Un-granted module must write own storage://@/")
    for denied_uri in ("storage://victim/hijack.txt", "storage://core/hijack.txt", "config://victim/x.json", "config://core/x.json"):
        expect_yscb_code(partial(worker_vfs.write_text, denied_uri, "bad"), ErrorCode.ACCESS_DENIED)

    grant_vfs = hub.for_module(ModuleId("grantmod"))
    grant_vfs.write_text("storage://victim/shared.txt", "shared")
    grant_vfs.write_text("storage://@/own.txt", "own")
    grant_vfs.write_text("config://victim/config.project.json", "{}")
    check(grant_vfs.read_text("storage://victim/shared.txt") == "shared", "Granted module must write storage://victim/")
    check(grant_vfs.read_text("config://victim/config.project.json") == "{}", "Granted module must write config://victim/")

    for core_denied in (
        "storage://core/hijack.txt",
        "storage://CORE/hijack.txt",
        "config://core/config.project.json",
        "config://CORE/config.project.json",
        "sto.alias://core/hijack.txt",
        "cfg.alias://core/config.project.json",
        "sto.phys://core/hijack.txt",
        "cfg.phys://core/config.project.json",
    ):
        expect_yscb_code(partial(grant_vfs.write_text, core_denied, "bad"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: grant_vfs.mkdir("storage://core"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: grant_vfs.mkdir("config://core"), ErrorCode.ACCESS_DENIED)

    kvfs = hub.for_kernel()
    kvfs.write_text("storage://core/kernel_ok.txt", "ok")
    kvfs.write_text("config://core/kernel_ok.json", "{}")

    (host_p / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".yscb",
                "default_provider": "file://local",
                "installed_modules": {},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    core_cfg_path = yscb_p / "config" / "core" / "config.project.json"
    core_cfg_path.write_text(
        json.dumps(
            {
                "project_root": "project",
                "vfs_access": {
                    "extra_writable_schemes": {
                        "grantmod": ["storage", "config"],
                        "combo": ["storage", "config", "module.source"],
                    }
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    cfg_store = ConfigStore(host_dir=HostPath(host_p), yscb_root=HostPath(yscb_p))
    resolved_pol = resolve_vfs_access_policy(cfg_store)
    check(
        resolved_pol.extra_writable_schemes.get(ModuleId("grantmod")) == frozenset({"storage", "config"}),
        "resolve_vfs_access_policy must allow granting 'storage' and 'config'",
    )

    fac = build_workspace_module_services_factory(HostPath(host_p), HostPath(yscb_p))
    svc_grant = fac(ModuleId("grantmod"))
    svc_grant.vfs.write_text("storage://victim/from_svc.txt", "ok")
    expect_yscb_code(lambda: svc_grant.vfs.write_text("storage://core/from_svc.txt", "bad"), ErrorCode.ACCESS_DENIED)
    expect_yscb_code(lambda: svc_grant.vfs.write_text("config://core/from_svc.json", "{}"), ErrorCode.ACCESS_DENIED)
    svc_defaults = getattr(svc_grant.contributes_loader, "__defaults__", ()) or ()
    svc_agg = next((obj for obj in svc_defaults if isinstance(obj, ContributesAggregator)), None)
    check(svc_agg is not None, "Expected ContributesAggregator bound in services factory")
    if svc_agg is not None:
        check("grantmod" not in svc_agg._authorized_readonly_schemes, "services must exclude storage/config-only module")
        check(
            svc_agg._authorized_readonly_schemes.get("combo") == frozenset({"module.source"}),
            f"services must filter storage/config from authorized_readonly_schemes: {svc_agg._authorized_readonly_schemes}",
        )

    kernel = WorkspaceKernel(
        host_dir=HostPath(host_p),
        yscb_root=HostPath(yscb_p),
        is_daemon_host=False,
        force_cold=True,
        extra_modules=(),
        yscb_script_path=None,
        allow_auto_spawn=False,
    )
    try:
        check("grantmod" not in kernel._authorized_readonly_schemes, "WorkspaceKernel must exclude storage/config-only module")
        check(
            kernel._authorized_readonly_schemes.get("combo") == frozenset({"module.source"}),
            f"WorkspaceKernel must filter storage/config: {kernel._authorized_readonly_schemes}",
        )
        check(
            "grantmod" not in kernel._contributes._authorized_readonly_schemes
            and kernel._contributes._authorized_readonly_schemes.get("combo") == frozenset({"module.source"}),
            "WorkspaceKernel contributes aggregator must filter storage/config",
        )
    finally:
        kernel.close()

    sdk_ctx = _LazySdkWorkspaceContext(HostPath(yscb_p))
    check(sdk_ctx._contributes is not None, "Expected SDK context contributes aggregator")
    if sdk_ctx._contributes is not None:
        sdk_ro = sdk_ctx._contributes._authorized_readonly_schemes
        check("grantmod" not in sdk_ro, "SDK client must exclude storage/config-only module")
        check(sdk_ro.get("combo") == frozenset({"module.source"}), f"SDK client must filter storage/config: {sdk_ro}")

    for bad_scheme in ("config.local", "storage.local", "cache"):
        core_cfg_path.write_text(
            json.dumps({"vfs_access": {"extra_writable_schemes": {"rogue": [bad_scheme]}}}, indent=2),
            encoding="utf-8",
        )
        cfg_store.reload()
        expect_yscb_code(lambda: resolve_vfs_access_policy(cfg_store), ErrorCode.CONFIG_INVALID)

from dev.testing import LogicalTestFixture




def _verify_vfs_access_policy_config_driven(base_root: Path) -> None:
    import json
    from core.execution.runtime import resolve_vfs_access_policy
    from core.metadata.config import ConfigStore
    from core.surface.bootstrap import WorkspaceKernelFactory

    ws = base_root / "vfs_access_cfg_driven"
    host_p = ws / "host"
    yscb_p = host_p / ".yscb"
    (yscb_p / "config" / "core").mkdir(parents=True, exist_ok=True)
    (yscb_p / "source").mkdir(parents=True, exist_ok=True)
    (yscb_p / ".build").mkdir(parents=True, exist_ok=True)
    (host_p / "yscb.config.json").write_text(
        json.dumps({"yscb_root": ".yscb", "default_provider": "file://local", "installed_modules": {}}, indent=2),
        encoding="utf-8",
    )
    core_cfg_p = yscb_p / "config" / "core" / "config.project.json"
    core_cfg_p.write_text(
        json.dumps(
            {
                "project_root": "./",
                "vfs_access": {
                    "extra_writable_schemes": {"dev": ["module.source", "module.build"]},
                    "readonly_tunnel_modules": ["dev"],
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    store = ConfigStore(host_dir=HostPath(host_p), yscb_root=HostPath(yscb_p))
    default_pol = resolve_vfs_access_policy(store)
    check(
        default_pol.extra_writable_schemes.get(ModuleId("dev")) == frozenset({"module.source", "module.build"}),
        f"Expected default dev writable schemes, got {default_pol.extra_writable_schemes}",
    )
    check(ModuleId("dev") in default_pol.readonly_tunnel_modules, "Expected dev in default readonly_tunnel_modules")

    core_cfg_p.write_text(
        json.dumps(
            {
                "project_root": "./",
                "vfs_access": {
                    "extra_writable_schemes": {"custom_tool": ["module.source", "module.build"]},
                    "readonly_tunnel_modules": ["custom_tool"],
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    store.reload()
    custom_pol = resolve_vfs_access_policy(store)
    check(ModuleId("dev") not in custom_pol.extra_writable_schemes, "Custom vfs_access must override dev default")
    check(
        custom_pol.extra_writable_schemes.get(ModuleId("custom_tool")) == frozenset({"module.source", "module.build"})
        and custom_pol.readonly_tunnel_modules == frozenset({ModuleId("custom_tool")}),
        f"Unexpected custom vfs_access policy: {custom_pol}",
    )

    kernel = WorkspaceKernelFactory.create(
        host_dir=HostPath(host_p),
        yscb_root=HostPath(yscb_p),
        force_cold=True,
    )
    try:
        dev_vfs = kernel.scoped_vfs_for_module(ModuleId("dev"))
        custom_vfs = kernel.scoped_vfs_for_module(ModuleId("custom_tool"))
        expect_yscb_code(
            lambda: dev_vfs.write_text("module.source://blocked/test.txt", "no"),
            ErrorCode.ACCESS_DENIED,
        )
        custom_vfs.write_text("module.source://allowed/ok.txt", "yes")
        check(custom_vfs.read_text("module.source://allowed/ok.txt") == "yes", "custom_tool must write module.source")
    finally:
        kernel.close()

    for bad_vfs_cfg in (
        {"extra_writable_schemes": {"custom_tool": ["module"]}},
        {"extra_writable_schemes": {"custom_tool": ["yscb.venv"]}},
        {"extra_writable_schemes": {"custom_tool": ["module.sorce"]}},
        {"extra_writable_schemes": {"custom_tool": ["project"]}},
        {"extra_writable_schemes": {"core": ["module.source"]}},
        {"readonly_tunnel_modules": ["core"]},
        {"unknown_key": True},
    ):
        core_cfg_p.write_text(json.dumps({"project_root": "./", "vfs_access": bad_vfs_cfg}, indent=2), encoding="utf-8")
        store.reload()
        expect_yscb_code(lambda: resolve_vfs_access_policy(store), ErrorCode.CONFIG_INVALID)


class TestSurfaceBootstrap(LogicalTestFixture):
    """Unit and integration tests for core.surface.bootstrap."""

    def test_business_module_host_surface_reentry_guard(self) -> None:
        _verify_business_module_host_surface_reentry_guard(self.temp_dir)

    def test_space_scan_and_diff_deleted_space_path(self) -> None:
        _verify_space_scan_and_diff_deleted_space_path(self.temp_dir)

    def test_union_config_visibility_and_scan(self) -> None:
        _verify_a3_a4_union_config_visibility_and_scan(self.temp_dir)

    def test_core_compile_contracts_from_disk_source(self) -> None:
        _verify_c1_core_compile_contracts_from_disk_source(self.temp_dir)

    def test_daemon_ttl_protocol_check_and_core_self_migrate(self) -> None:
        _verify_p1_daemon_ttl_protocol_check_and_core_self_migrate(self.temp_dir)

    def test_authorized_readonly_and_contributed_yscb_subpath(self) -> None:
        _verify_r1b_authorized_readonly_and_contributed_yscb_subpath(self.temp_dir)

    def test_storage_grant_core_protection_and_readonly_filter(self) -> None:
        _verify_storage_grant_core_protection_and_readonly_filter(self.temp_dir)

    def test_vfs_access_policy_config_driven(self) -> None:
        _verify_vfs_access_policy_config_driven(self.temp_dir)

    def test_corrupt_security_layer_fail_closed_and_space_sync_none_rpc(self) -> None:
        """Verify corrupt JSON layer flags fail-closed; None RPC reply in space_sync returns bool cleanly."""
        from unittest import mock
        from core.surface.cli.security_policy import read_optional_core_layer_doc as _read_optional_core_layer_doc
        from core.surface.bootstrap import space_sync

        ws = self.temp_dir / "w11_bug_ws"
        yscb_root = ws / "yscb"
        (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
        (yscb_root / ".cache").mkdir(parents=True, exist_ok=True)
        root_hp = HostPath(yscb_root)
        host_hp = HostPath(ws)
        cache_hp = HostPath(yscb_root / ".cache")

        # missing file -> (False, None); corrupt JSON / non-object JSON -> (True, None)
        check(_read_optional_core_layer_doc(root_hp, "config", "core", "missing.json") == (False, None))
        (yscb_root / "config" / "core" / "contribute.json").write_text("{broken json", encoding="utf-8")
        check(_read_optional_core_layer_doc(root_hp, "config", "core", "contribute.json") == (True, None))
        (ws / "yscb.config.json").write_text("[1, 2, 3]", encoding="utf-8")
        check(_read_optional_core_layer_doc(host_hp, "yscb.config.json") == (True, None))
        (ws / "yscb.config.json").write_text('{"yscb_root": "./yscb"}', encoding="utf-8")
        ok_err, ok_doc = _read_optional_core_layer_doc(host_hp, "yscb.config.json")
        check(ok_err is False and isinstance(ok_doc, Mapping) and ok_doc.get("yscb_root") == "./yscb")

        # call_ephemeral_daemon_rpc returning None must not raise AttributeError
        with (
            mock.patch.object(space_sync, "probe_daemon_endpoint", side_effect=[object(), None]),
            mock.patch.object(space_sync, "call_ephemeral_daemon_rpc", return_value=None),
        ):
            check(space_sync.notify_dynamic_space_mutation(cache_hp, host_hp, root_hp) is False)
        with (
            mock.patch.object(space_sync, "probe_daemon_endpoint", side_effect=[object(), object()]),
            mock.patch.object(space_sync, "call_ephemeral_daemon_rpc", return_value=None),
        ):
            check(space_sync.notify_dynamic_space_mutation(cache_hp, host_hp, root_hp) is True)


    def test_config_inspect_dual_layer_provenance_and_isolation(self) -> None:
        from dataclasses import dataclass as _dc
        from core.surface.sdk import secret_field as _sf

        @_dc(frozen=True, slots=True)
        class _ProbeCfg:
            public_opt: str = "def-pub"
            api_key: str = _sf(default="def-sec")

        ws = self.temp_dir / "ws_cfg_inspect_layers"
        yscb_root = ws / ".yscb"
        (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
        (yscb_root / "config" / "probe").mkdir(parents=True, exist_ok=True)
        (yscb_root / "config.local" / "probe").mkdir(parents=True, exist_ok=True)
        (ws / "yscb.config.json").write_text(json.dumps({"yscb_root": ".yscb", "installed_modules": {}}), encoding="utf-8")
        (yscb_root / "config" / "core" / "config.project.json").write_text(json.dumps({"project_root": "."}), encoding="utf-8")
        (yscb_root / "config" / "probe" / "config.project.json").write_text(
            json.dumps({"public_opt": "proj-val", "api_key": "proj-sec-111"}), encoding="utf-8"
        )
        (yscb_root / "config.local" / "probe" / "config.local.json").write_text(
            json.dumps({"public_opt": "local-val", "api_key": "local-sec-999"}), encoding="utf-8"
        )

        class _ProbeMod(Module):
            id = "probe"
            config_type = _ProbeCfg

        probe_mod = _ProbeMod()
        def _peek(ctx: TaskContext) -> object:
            return ctx.call("core.config.inspect", {"module": "probe"}).value

        reader_mod = InMemoryModule("reader")
        reader_mod.add_task("peek", _peek)
        kern = WorkspaceKernelFactory.create(HostPath(ws), HostPath(yscb_root), force_cold=True, extra_modules=(probe_mod, reader_mod))
        try:
            # Top-level caller receives dual-layer provenance with local secrets stripped
            top = kern.dispatcher.invoke(InvokeRequest(TaskId("core.config.inspect"), {"module": "probe"}, HostPath(yscb_root), HostPath(ws)))
            check(top.ok and isinstance(top.value, dict), f"Top-level config.inspect failed: {top}")
            data = top.value["data"]
            check(
                data["project_layer"] == {"public_opt": "proj-val", "api_key": "[REDACTED]"}
                and data["local_layer"] == {"public_opt": "local-val"}
                and data["configured_local_secrets"] == ["api_key"]
                and "local-sec-999" not in json.dumps(data)
                and "proj-sec-111" not in json.dumps(data),
                f"Unexpected dual-layer provenance: {data}",
            )
            # Other module calling config.inspect must NOT receive project_layer/local_layer/configured_local_secrets
            other = kern.dispatcher.invoke(InvokeRequest(TaskId("reader.peek"), {}, HostPath(yscb_root), HostPath(ws)))
            check(other.ok and isinstance(other.value, dict), f"Reader config.inspect failed: {other}")
            odata = other.value["data"]
            check(
                "local_layer" not in odata
                and "configured_local_secrets" not in odata
                and "project_layer" not in odata,
                f"Cross-module config.inspect leaked layers: {odata}",
            )
        finally:
            kern.close()

    def test_core_config_set_ref_and_controlled_tty_io(self) -> None:
        from dataclasses import dataclass as _dc
        import io as _io
        from unittest.mock import patch as _patch
        from core.surface.sdk import (
            CORE_CONFIG_SET_REF as _SET_REF,
            ConfigSetInput as _SetIn,
            ConfigSetOutput as _SetOut,
            DispatchMode as _DM,
        )
        from core.surface.sdk.advanced import JsonObject as _JsonObj

        check(_JsonObj is not None)

        @_dc(frozen=True, slots=True)
        class _SelfCfg:
            flag: bool = False
            label: str = "init"

        class _TtyAndCfgMod(Module):
            id = "ttycfg"
            config_type = _SelfCfg

            @task(name="set_self")
            def set_self(self, ctx: TaskContext) -> _SetOut:
                res = ctx.call(
                    _SET_REF,
                    _SetIn(module="ttycfg", key="flag", value="true", local=True),
                )
                if not res.ok:
                    if res.error is not None:
                        res.error.raise_as_exception()
                    raise YscbError(ErrorCode.BUSINESS_FAILURE, "Unexpected empty error")
                if not isinstance(res.value, _SetOut):
                    raise YscbError(ErrorCode.BUSINESS_FAILURE, f"Expected ConfigSetOutput, got {type(res.value)}")
                return res.value

            @task(name="non_tty_denied")
            def non_tty_denied(self, ctx: TaskContext) -> str:
                ctx.tty_write("should-fail")
                return "unreachable"

            @task(cli="tty-ok", name="tty_ok", dispatch_mode=_DM.COLD_ONLY, interactive_tty=True)
            def tty_ok(self, ctx: TaskContext) -> str:
                ctx.tty_write("hello:")
                line = ctx.tty_read_line("L>")
                sec = ctx.tty_read_secret("S>")
                return f"{line}|{sec}"

        ws = self.temp_dir / "ws_tty_cfg"
        yscb_root = ws / ".yscb"
        (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
        (ws / "yscb.config.json").write_text(json.dumps({"yscb_root": ".yscb", "installed_modules": {}}), encoding="utf-8")
        (yscb_root / "config" / "core" / "config.project.json").write_text(json.dumps({"project_root": "."}), encoding="utf-8")

        kern = WorkspaceKernelFactory.create(HostPath(ws), HostPath(yscb_root), force_cold=True, extra_modules=(_TtyAndCfgMod(),))
        try:
            # 1. CORE_CONFIG_SET_REF roundtrip + typed decode
            out_cfg = kern.dispatcher.invoke(InvokeRequest(TaskId("ttycfg.set_self"), {}, HostPath(yscb_root), HostPath(ws)))
            check(out_cfg.ok and isinstance(out_cfg.value, dict), f"CORE_CONFIG_SET_REF call failed: {out_cfg}")
            check(out_cfg.value.get("data", {}).get("value") is True, f"Unexpected config set payload: {out_cfg.value}")
            # 2. Non-interactive task calling tty_* must fail-closed with TTY_REQUIRED
            out_deny = kern.dispatcher.invoke(InvokeRequest(TaskId("ttycfg.non_tty_denied"), {}, HostPath(yscb_root), HostPath(ws)))
            check(not out_deny.ok and out_deny.error is not None and out_deny.error.code == ErrorCode.TTY_REQUIRED, f"Expected TTY_REQUIRED, got: {out_deny}")
            # 3. interactive_tty=True task can read/write through ctx.tty_*
            fake_in = _io.StringIO("line-val\nsecret-val\n")
            fake_out = _io.StringIO()
            with _patch("sys.stdin", fake_in), _patch("sys.stdout", fake_out):
                out_tty = kern.dispatcher.invoke(InvokeRequest(TaskId("ttycfg.tty_ok"), {}, HostPath(yscb_root), HostPath(ws)))
            check(out_tty.ok and out_tty.value == "line-val|secret-val", f"Unexpected tty_ok result: {out_tty}")
            check(fake_out.getvalue() == "hello:L>S>", f"Unexpected tty stdout: {fake_out.getvalue()!r}")
        finally:
            kern.close()

    def test_cross_workspace_compile_contracts_doctor_and_diff_deleted_visibility(self) -> None:
        main_host = self.temp_dir / "xws_main_host"
        main_yscb = main_host / "yscb"
        peer_host = self.temp_dir / "xws_peer_host"
        peer_yscb = peer_host / "yscb"
        for host_p, yscb_p in ((main_host, main_yscb), (peer_host, peer_yscb)):
            (yscb_p / "config" / "core").mkdir(parents=True, exist_ok=True)
            (host_p / "yscb.config.json").write_text(
                json.dumps({"yscb_root": "./yscb", "installed_modules": {}}),
                encoding="utf-8",
            )
            (yscb_p / "config" / "core" / "config.project.json").write_text(
                json.dumps({"project_root": "./"}),
                encoding="utf-8",
            )
        (main_host / "src").mkdir(parents=True, exist_ok=True)
        tracked_file = main_host / "src" / "removed.py"
        tracked_file.write_text("val = 1\n", encoding="utf-8")
        (main_yscb / "config.local" / "core").mkdir(parents=True, exist_ok=True)
        (main_yscb / "config.local" / "core" / "secret.json").write_text('{"k":"v"}\n', encoding="utf-8")

        target_ws_hp = HostPath(main_yscb)
        del_batches: list[object] = []

        class _MainDiffHelperMod(Module):
            id = "mainhelper"

            @task(name="filter_del")
            def filter_del(self, ctx: TaskContext) -> dict[str, object]:
                from core.surface.bootstrap.system_access import filter_caller_diff_batch
                from core.filesystem.space import SpaceDiffBatch
                from core.foundation import SpacePath

                _ = ctx
                real_batch = del_batches[0]
                assert isinstance(real_batch, SpaceDiffBatch)
                filtered_real = filter_caller_diff_batch(k_main, real_batch)
                # Negative check: a deleted path under yscb/config.local inside project:// must still be filtered out
                mixed_batch = SpaceDiffBatch(
                    space_id=SpaceId("project", "root_all"),
                    from_gen=real_batch.from_gen,
                    to_gen=real_batch.to_gen,
                    config_hash=real_batch.config_hash,
                    merkle_root=real_batch.merkle_root,
                    added=(),
                    modified=(),
                    deleted=(SpacePath("src/removed.py"), SpacePath("yscb/config.local/core/secret.json")),
                )
                filtered_mixed = filter_caller_diff_batch(k_main, mixed_batch)
                return {
                    "real_deleted": [str(p) for p in filtered_real.deleted],
                    "mixed_deleted": [str(p) for p in filtered_mixed.deleted],
                }

        class _PeerProbeMod(Module):
            id = "peerprobe"

            @task(name="probe_cross_ws")
            def probe_cross_ws(self, ctx: TaskContext) -> dict[str, object]:
                cc_out = ctx.call(
                    "core.compile_contracts",
                    {"module_id": "core", "source_uri": "module.source://core"},
                    target_workspace=target_ws_hp,
                )
                doc_out = ctx.call(
                    "core.doctor",
                    {},
                    target_workspace=target_ws_hp,
                )
                diff_out = ctx.call(
                    "mainhelper.filter_del",
                    {},
                    target_workspace=target_ws_hp,
                )
                return {
                    "cc_code": cc_out.error.code.value if cc_out.error else "ok",
                    "doc_code": doc_out.error.code.value if doc_out.error else "ok",
                    "diff_ok": diff_out.ok,
                    "diff_val": diff_out.value if diff_out.ok else None,
                }

        k_main = WorkspaceKernelFactory.create(
            HostPath(main_host),
            target_ws_hp,
            force_cold=True,
            extra_modules=(_MainDiffHelperMod(),),
        )
        k_peer = WorkspaceKernelFactory.create(
            HostPath(peer_host),
            HostPath(peer_yscb),
            force_cold=True,
            extra_modules=(_PeerProbeMod(),),
        )
        try:
            k_main.set_dynamic_space(
                ModuleId("project"),
                "tracked",
                SpaceSpec(
                    space_id=SpaceId("project", "tracked"),
                    entries=(SemanticUri("project", "src"),),
                    include=("*.py",),
                ),
            )
            k_main.set_dynamic_space(
                ModuleId("project"),
                "root_all",
                SpaceSpec(
                    space_id=SpaceId("project", "root_all"),
                    entries=(SemanticUri("project", ""),),
                    include=("**",),
                ),
            )
            init_scan = k_main.space_scanner.scan("project/tracked")
            check(
                init_scan.has_changes and "src/removed.py" in {str(p) for p in init_scan.added},
                f"Initial scan failed to track src/removed.py: {init_scan}",
            )
            tracked_file.unlink()
            del_scan = k_main.space_scanner.scan("project/tracked")
            check(
                "src/removed.py" in {str(p) for p in del_scan.deleted},
                f"Second scan did not record src/removed.py deletion: {del_scan}",
            )
            del_batches.append(del_scan)

            same_doc = k_main.dispatcher.invoke(
                InvokeRequest(TaskId("core.doctor"), {}, target_ws_hp, HostPath(main_host))
            )
            check(same_doc.ok, f"Same-workspace doctor must succeed: {same_doc}")

            peer_res = k_peer.dispatcher.invoke(
                InvokeRequest(TaskId("peerprobe.probe_cross_ws"), {}, HostPath(peer_yscb), HostPath(peer_host))
            )
            check(peer_res.ok and isinstance(peer_res.value, Mapping), f"peerprobe failed: {peer_res}")
            pv = peer_res.value if isinstance(peer_res.value, Mapping) else {}
            check(
                pv.get("cc_code") == ErrorCode.ACCESS_DENIED.value,
                f"Cross-workspace core.compile_contracts must fail with ACCESS_DENIED: {pv}",
            )
            check(
                pv.get("doc_code") == ErrorCode.ACCESS_DENIED.value,
                f"Cross-workspace doctor must fail with ACCESS_DENIED: {pv}",
            )
            diff_val = pv.get("diff_val")
            check(
                pv.get("diff_ok") is True
                and isinstance(diff_val, Mapping)
                and diff_val.get("real_deleted") == ["src/removed.py"]
                and diff_val.get("mixed_deleted") == ["src/removed.py"],
                f"Cross-workspace diff batch.deleted must preserve project file and mask reserved path: {pv}",
            )
        finally:
            k_peer.close()
            k_main.close()

    def test_runtime_envelope_enrichment_and_sdk_clean_decode(self) -> None:
        ws_root = HostPath(self.temp_dir / "ws")
        ws_root.path.mkdir(parents=True, exist_ok=True)
        cache_dir = HostPath(ws_root.path / ".cache")
        cache_dir.path.mkdir(parents=True, exist_ok=True)
        mod = _NestedProgressModule()

        raw_events: list[JsonObject] = []
        disp = RuntimeDispatcher(
            workspace_root=ws_root,
            cache_dir=cache_dir,
            module_provider=_EmptyProvider(),
            options=DispatcherHostOptions(in_memory_modules=(mod.to_yscb_module(),)),
        )
        try:
            req = InvokeRequest(
                task_id=TaskId("progmod.parent"),
                raw_input={},
                workspace_root=ws_root,
                caller_cwd=ws_root,
                caller_env={},
                caller_surface=CallerSurface.SDK,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
                propagation=CallPropagationContext(call_tree_id="prog-tree-1"),
            )
            out = disp.invoke(req, on_progress=raw_events.append)
            check(out.ok, lambda: f"Expected ok outcome, got {out}")
        finally:
            disp.shutdown()

        check(len(raw_events) == 3, lambda: f"Expected 3 raw progress events, got {raw_events}")
        check(
            raw_events[0].get("task_id") == "progmod.parent"
            and raw_events[0].get("task_path") == ["progmod.parent"],
            lambda: f"Unexpected root envelope: {raw_events[0]}",
        )
        check(
            raw_events[1].get("task_id") == "progmod.child"
            and raw_events[1].get("task_path") == ["progmod.parent", "progmod.child"]
            and raw_events[1].get("phase") == "subwork"
            and raw_events[1].get("completed") == 3
            and raw_events[1].get("total") == 5,
            lambda: f"Unexpected nested child envelope: {raw_events[1]}",
        )
        check(
            raw_events[2].get("task_id") == "progmod.parent"
            and raw_events[2].get("task_path") == ["progmod.parent"],
            lambda: f"Unexpected post-child parent envelope: {raw_events[2]}",
        )

        sdk_events: list[ProgressEvent] = []
        with YscbClient.local(ws_root, _NestedProgressModule()) as client:
            sdk_out = client.call(
                "progmod.parent",
                output_type=_NestedProgressOut,
                on_progress=sdk_events.append,
            )
            check(sdk_out.ok and sdk_out.value == _NestedProgressOut(ok_tag="parent->child-ok"))
        check(
            sdk_events
            == [
                ProgressEvent(phase="prepare", completed=1, total=2, message="parent-start"),
                ProgressEvent(phase="subwork", completed=3, total=5, message="child-tick"),
                ProgressEvent(phase="finish", completed=2, total=2, message="parent-done"),
            ],
            lambda: f"SDK on_progress failed or dropped events: {sdk_events}",
        )

    def test_core_space_scan_and_reload_emit_structured_progress(self) -> None:
        host_hp, root_hp = init_minimal_workspace(
            self.temp_dir / "core_ws",
            installed_at="2026-12-22T00:00:00Z",
            write_sample_py=True,
        )
        kernel = WorkspaceKernelFactory.create(host_hp, root_hp, force_cold=True)
        try:
            scan_events: list[JsonObject] = []
            scan_req = InvokeRequest(
                task_id=TaskId("core.space.scan"),
                raw_input={"force": True},
                workspace_root=root_hp,
                caller_cwd=host_hp,
                caller_env={},
                caller_surface=CallerSurface.SDK,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
                allow_conditional=True,
                propagation=CallPropagationContext(call_tree_id="scan-prog-1"),
            )
            scan_out = kernel.dispatcher.invoke(scan_req, on_progress=scan_events.append)
            check(scan_out.ok, lambda: f"core.space.scan failed: {scan_out}")
            check(
                any(
                    ev.get("phase") == "scan"
                    and ev.get("task_id") == "core.space.scan"
                    and ev.get("task_path") == ["core.space.scan"]
                    for ev in scan_events
                ),
                lambda: f"Expected scan progress events with envelope, got {scan_events}",
            )

            reload_events: list[JsonObject] = []
            reload_req = InvokeRequest(
                task_id=TaskId("core.reload"),
                raw_input={},
                workspace_root=root_hp,
                caller_cwd=host_hp,
                caller_env={},
                caller_surface=CallerSurface.CLI,
                routing_policy=ClientRoutingPolicy.FORCE_COLD,
                allow_conditional=True,
                propagation=CallPropagationContext(call_tree_id="reload-prog-1"),
            )
            _ = kernel.dispatcher.invoke(reload_req, on_progress=reload_events.append)
            phases = [str(ev.get("phase", "")) for ev in reload_events]
            check(
                "quiesce" in phases and "solve" in phases and "resume" in phases,
                lambda: f"Expected quiesce/solve/resume progress phases on package transaction, got {reload_events}",
            )
        finally:
            kernel.close()

    def test_core_status_cold_only_and_three_state_daemon_render(self) -> None:
        # 1. Pure three-state renderer verification (including backward-compatible missing daemon_enabled)
        txt_online = format_system_result_text(
            "Workspace status:",
            {"daemon_online": True, "daemon_enabled": True, "installed_module_count": 1},
        )
        txt_online_cfg_false = format_system_result_text(
            "Workspace status:",
            {"daemon_online": True, "daemon_enabled": False, "installed_module_count": 1},
        )
        txt_off_ready = format_system_result_text(
            "Workspace status:",
            {"daemon_online": False, "daemon_enabled": True, "installed_module_count": 1},
        )
        txt_off_legacy = format_system_result_text(
            "Workspace status:",
            {"daemon_online": False, "installed_module_count": 1},
        )
        txt_off_disabled = format_system_result_text(
            "Workspace status:",
            {"daemon_online": False, "daemon_enabled": False, "installed_module_count": 1},
        )
        check("  Daemon   : online" in txt_online.splitlines(), lambda: f"Unexpected online render: {txt_online!r}")
        check(
            "  Daemon   : online" in txt_online_cfg_false.splitlines(),
            lambda: f"Online daemon must render online regardless of daemon_enabled: {txt_online_cfg_false!r}",
        )
        check(
            "  Daemon   : offline (on-demand CLI ready)" in txt_off_ready.splitlines(),
            lambda: f"Unexpected offline ready render: {txt_off_ready!r}",
        )
        check(
            "  Daemon   : offline (on-demand CLI ready)" in txt_off_legacy.splitlines(),
            lambda: f"Missing daemon_enabled must default to on-demand CLI ready: {txt_off_legacy!r}",
        )
        check(
            "  Daemon   : offline (disabled by config, cold CLI only)" in txt_off_disabled.splitlines(),
            lambda: f"Unexpected offline disabled render: {txt_off_disabled!r}",
        )

        # 2. Route spec COLD_ONLY + live workspace_status payload & render under default/disabled/local-override config
        ws_dir = self.temp_dir / "status_cold_ws"
        host_hp, root_hp = init_minimal_workspace(
            ws_dir,
            installed_at="2026-12-22T00:00:00Z",
            write_sample_py=True,
        )
        cfg_proj = root_hp.path / "config" / "core" / "config.project.json"
        cfg_local = root_hp.path / "config.local" / "core" / "config.local.json"
        cfg_proj.parent.mkdir(parents=True, exist_ok=True)
        cfg_local.parent.mkdir(parents=True, exist_ok=True)

        def _invoke_status() -> tuple[bool, bool, JsonObject, str]:
            k = WorkspaceKernelFactory.create(host_hp, root_hp, force_cold=False)
            try:
                specs = {sp.task_id: sp for sp in k.list_route_specs()}
                st_spec = specs.get(TaskId("core.status"))
                check(
                    st_spec is not None and st_spec.dispatch_mode == DispatchMode.COLD_ONLY,
                    lambda: f"core.status must be DispatchMode.COLD_ONLY, got {st_spec!r}",
                )
                req = InvokeRequest(
                    task_id=TaskId("core.status"),
                    raw_input={},
                    workspace_root=root_hp,
                    caller_cwd=host_hp,
                    caller_env={},
                    caller_surface=CallerSurface.CLI,
                    routing_policy=ClientRoutingPolicy.AUTO_SPAWN,
                    include_presentation=True,
                )
                out = k.dispatcher.invoke(req, output_type=SystemResultView)
                check(out.ok and out.value is not None, lambda: f"core.status failed: {out}")
                return (out.ok, out.executed_hot, out.value.data, out.rendered_text or out.value.render_human())
            finally:
                k.close()

        ok_def, hot_def, data_def, ren_def = _invoke_status()
        check(
            ok_def
            and not hot_def
            and data_def.get("daemon_online") is False
            and data_def.get("daemon_enabled") is True
            and "  Daemon   : offline (on-demand CLI ready)" in ren_def.splitlines(),
            lambda: f"Default core.status mismatch: hot={hot_def} data={data_def} ren={ren_def!r}",
        )

        cfg_proj.write_text(json.dumps({"daemon": {"enabled": False}}, indent=2), encoding="utf-8")
        ok_dis, hot_dis, data_dis, ren_dis = _invoke_status()
        check(
            ok_dis
            and not hot_dis
            and data_dis.get("daemon_online") is False
            and data_dis.get("daemon_enabled") is False
            and "  Daemon   : offline (disabled by config, cold CLI only)" in ren_dis.splitlines(),
            lambda: f"Disabled-daemon core.status mismatch: hot={hot_dis} data={data_dis} ren={ren_dis!r}",
        )

        cfg_local.write_text(json.dumps({"daemon": {"enabled": True}}, indent=2), encoding="utf-8")
        ok_ovr, hot_ovr, data_ovr, ren_ovr = _invoke_status()
        check(
            ok_ovr
            and not hot_ovr
            and data_ovr.get("daemon_online") is False
            and data_ovr.get("daemon_enabled") is True
            and "  Daemon   : offline (on-demand CLI ready)" in ren_ovr.splitlines(),
            lambda: f"Local-override core.status mismatch: hot={hot_ovr} data={data_ovr} ren={ren_ovr!r}",
        )

        # Dotted daemon.enabled + auto_spawn override must propagate through ConfigStore -> factory & status
        cfg_local.unlink()
        cfg_proj.write_text(json.dumps({"daemon.enabled": False, "daemon.auto_spawn": False}, indent=2), encoding="utf-8")
        ok_dot, hot_dot, data_dot, ren_dot = _invoke_status()
        check(
            ok_dot
            and not hot_dot
            and data_dot.get("daemon_enabled") is False
            and "  Daemon   : offline (disabled by config, cold CLI only)" in ren_dot.splitlines(),
            lambda: f"Dotted daemon.enabled mismatch: data={data_dot} ren={ren_dot!r}",
        )

    def test_health_checks_extension_and_doctor_two_phase(self) -> None:
        from core.foundation import HealthCheckInput, HealthCheckItem, HealthCheckResult, HostPath, ModuleId, SemVer4
        from core.metadata.contributes import ContributesAggregator, core_builtin_extension_points
        from core.metadata.config import ModuleManifest
        from core.surface.bootstrap.system_render import format_system_result_text
        from core.surface.sdk import (
            HealthCheckInput as SdkHcIn,
            HealthCheckItem as SdkHcItem,
            HealthCheckResult as SdkHcOut,
        )
        import core.surface.sdk as sdk_main
        import core.surface.sdk.advanced as sdk_adv
        import json

        # SDK disjointness & pure Domain 1 identity
        self.assertIs(HealthCheckInput, SdkHcIn)
        self.assertIs(HealthCheckItem, SdkHcItem)
        self.assertIs(HealthCheckResult, SdkHcOut)
        self.assertEqual(set(sdk_main.__all__) & set(sdk_adv.__all__), set())

        # Validation of HealthCheck* DTOs
        item = HealthCheckItem(code="STALE", severity="warn", message="index stale", remediation_cmd="python yscb.py ast sync")
        res = HealthCheckResult(status="warn", summary="1 warning", items=(item,))
        self.assertEqual(res.items[0].remediation_cmd, "python yscb.py ast sync")
        with self.assertRaises(ValueError):
            HealthCheckItem(code="BAD", severity="fatal", message="nope")

        # 5th builtin extension point validates donor ownership & timeout bounds
        ws_dir = self.temp_dir / "hc_ws"
        yscb_dir = ws_dir / "yscb"
        mod_a = yscb_dir / ".modules" / "alpha"
        (mod_a / "contributes").mkdir(parents=True, exist_ok=True)
        (mod_a / "contributes" / "core.json").write_text(
            json.dumps(
                {
                    "health_checks": {
                        "good": {"task_id": "alpha.hc", "label": "Alpha Health", "supports_remote": False, "timeout_sec": 3.0},
                        "cross_mod": {"task_id": "beta.hc", "label": "Illegal Cross"},
                        "bad_timeout": {"task_id": "alpha.hc2", "timeout_sec": 999.0},
                    }
                }
            ),
            encoding="utf-8",
        )
        mf_core = ModuleManifest(id=ModuleId("core"), version=SemVer4.parse("2.0.0.0"), description="c", entry="m.py")
        mf_alpha = ModuleManifest(id=ModuleId("alpha"), version=SemVer4.parse("1.0.0.0"), description="a", entry="m.py")
        agg = ContributesAggregator(
            yscb_root=HostPath(yscb_dir),
            manifests=(mf_core, mf_alpha),
            live_specs={ModuleId("core"): core_builtin_extension_points()},
        )
        core_agg = agg.aggregate(ModuleId("core"), strict=False)
        hc_bucket = core_agg.raw_merged["health_checks"]["alpha"]
        self.assertIn("good", hc_bucket)
        self.assertNotIn("cross_mod", hc_bucket)
        self.assertNotIn("bad_timeout", hc_bucket)
        self.assertTrue(any("must belong to donor module" in iss.message for iss in core_agg.warnings))
        self.assertTrue(any("timeout_sec" in iss.message for iss in core_agg.warnings))

        # Doctor renderer output
        rendered = format_system_result_text(
            "Workspace doctor report:",
            {
                "overall_status": "warn",
                "core_checks": [{"code": "DAEMON_SPAWN_PAUSED", "severity": "warn", "message": "paused"}],
                "module_checks": [
                    {
                        "module": "alpha",
                        "check": "good",
                        "label": "Alpha Health",
                        "status": "warn",
                        "summary": "needs sync",
                        "items": [{"code": "STALE", "severity": "warn", "message": "stale"}],
                    }
                ],
                "recommended_fixes": ["python yscb.py daemon start", "python yscb.py alpha sync"],
            },
        )
        self.assertIn("[WARN]", rendered)
        self.assertIn("Alpha Health", rendered)
        self.assertIn("$ python yscb.py alpha sync", rendered)

    def test_run_process_normal_exit_drains_full_output_without_truncation(self) -> None:
        import json
        import sys
        from core.execution.runtime import InvokeRequest
        from core.foundation import HostPath, TaskId
        from core.surface.bootstrap import WorkspaceKernelFactory
        from core.surface.sdk import Module, TaskContext, task
        from _unit_helpers import check

        ws = self.temp_dir / "run_proc_drain_ws"
        yscb_root = ws / ".yscb"
        (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
        (ws / "yscb.config.json").write_text(
            json.dumps({"yscb_root": ".yscb", "installed_modules": {}}),
            encoding="utf-8",
        )
        (yscb_root / "config" / "core" / "config.project.json").write_text(
            json.dumps({"project_root": "./"}),
            encoding="utf-8",
        )
        expected_lines = 4000

        class _ProcDrainMod(Module):
            id = "procdrain"

            @task(name="burst")
            def burst(self, ctx: TaskContext) -> dict[str, object]:
                script = (
                    f"import sys\n"
                    f"for i in range({expected_lines}):\n"
                    f"    sys.stdout.write(f'OUT-{{i:04d}}\\n')\n"
                    f"    sys.stderr.write(f'ERR-{{i:04d}}\\n')\n"
                    f"sys.stdout.flush()\n"
                    f"sys.stderr.flush()\n"
                )
                res = ctx.run_process(
                    (sys.executable, "-c", script),
                    timeout_sec=15.0,
                    max_output_bytes=512 * 1024,
                )
                return {
                    "rc": res.returncode,
                    "truncated": res.truncated,
                    "out_lines": len(res.stdout.splitlines()),
                    "err_lines": len(res.stderr.splitlines()),
                    "out_tail": res.stdout.splitlines()[-1] if res.stdout else "",
                    "err_tail": res.stderr.splitlines()[-1] if res.stderr else "",
                }

        kern = WorkspaceKernelFactory.create(
            HostPath(ws),
            HostPath(yscb_root),
            force_cold=True,
            extra_modules=(_ProcDrainMod(),),
        )
        try:
            out = kern.dispatcher.invoke(
                InvokeRequest(TaskId("procdrain.burst"), {}, HostPath(yscb_root), HostPath(ws))
            )
        finally:
            kern.close()
        check(out.ok and isinstance(out.value, dict), f"procdrain.burst failed: {out}")
        data = out.value
        check(
            data["rc"] == 0
            and data["truncated"] is False
            and data["out_lines"] == expected_lines
            and data["err_lines"] == expected_lines
            and data["out_tail"] == f"OUT-{expected_lines - 1:04d}"
            and data["err_tail"] == f"ERR-{expected_lines - 1:04d}",
            f"Normal-exit run_process output was truncated or incomplete: {data}",
        )

    def test_contract_compiler_bounded_cache_locked_and_unlocked_equivalence(self) -> None:
        from core.surface.bootstrap.contract_compiler import (
            ContractsCompileRuntimeCache,
            _CONTRACTS_CACHE_MAX_ENTRIES,
            _SIBLING_MANIFEST_CACHE_MAX_ENTRIES,
            _build_compile_sdk_catalog,
            _contracts_disk_cache_path,
            _lookup_contracts_cache,
            _put_bounded_cache_entry,
            _read_contracts_disk_entries,
            _store_contracts_cache,
        )
        from core.surface.bootstrap.system_contracts import CompileContractsOutput

        class _TrackedLock:
            def __init__(self) -> None:
                self._inner = threading.Lock()
                self.enters = 0
                self.exits = 0

            def __enter__(self) -> bool:
                self.enters += 1
                return self._inner.__enter__()

            def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
                self.exits += 1
                self._inner.__exit__(exc_type, exc, tb)

        # 1. _put_bounded_cache_entry: eviction order & update-in-place parity across lock modes
        tracked_lock = _TrackedLock()
        put_results: dict[str, list[tuple[str, int]]] = {}
        for label, lock_obj in (
            ("none", None),
            ("lock", threading.Lock()),
            ("rlock", threading.RLock()),
            ("tracked", tracked_lock),
        ):
            buf: dict[str, int] = {}
            _put_bounded_cache_entry(buf, "k0", 0, 3, lock_obj)
            _put_bounded_cache_entry(buf, "k1", 1, 3, lock_obj)
            _put_bounded_cache_entry(buf, "k2", 2, 3, lock_obj)
            _put_bounded_cache_entry(buf, "k0", 10, 3, lock_obj)
            self.assertEqual(list(buf.items()), [("k0", 10), ("k1", 1), ("k2", 2)])
            _put_bounded_cache_entry(buf, "k3", 3, 3, lock_obj)
            _put_bounded_cache_entry(buf, "k4", 4, 3, lock_obj)
            put_results[label] = list(buf.items())
        expected_put = [("k2", 2), ("k3", 3), ("k4", 4)]
        self.assertEqual(put_results["none"], expected_put)
        self.assertEqual(put_results["lock"], expected_put)
        self.assertEqual(put_results["rlock"], expected_put)
        self.assertEqual(put_results["tracked"], expected_put)
        self.assertEqual(tracked_lock.enters, 6)
        self.assertEqual(tracked_lock.exits, 6)

        # 2. _store_contracts_cache / _lookup_contracts_cache / _read_contracts_disk_entries parity
        total_entries = _CONTRACTS_CACHE_MAX_ENTRIES + 2
        mode_snapshots: dict[str, dict[str, object]] = {}
        for label, lock_obj in (("none", None), ("lock", threading.Lock())):
            yscb_root = HostPath(self.temp_dir / f"cc_cache_{label}" / ".yscb")
            yscb_root.path.mkdir(parents=True, exist_ok=True)
            rt_cache = ContractsCompileRuntimeCache()
            for idx in range(total_entries):
                key = (f"mod_{idx:02d}", f"/src/mod_{idx:02d}")
                fp = f"fp_{idx:02d}"
                out = CompileContractsOutput(
                    module_id=key[0],
                    version="1.0.0.0",
                    tier=0,
                    tasks_index={"schema_version": 2, "module_id": key[0], "tasks": []},
                    config_schema=None,
                    contributes_schema=None,
                    compiled_with="core_subprocess",
                )
                _store_contracts_cache(yscb_root, key, fp, out, lock_obj, runtime_cache=rt_cache)

            self.assertEqual(len(rt_cache.compiled), _CONTRACTS_CACHE_MAX_ENTRIES)
            mem_keys = list(rt_cache.compiled.keys())
            self.assertNotIn(("mod_00", "/src/mod_00"), rt_cache.compiled)
            self.assertNotIn(("mod_01", "/src/mod_01"), rt_cache.compiled)

            # Evicted key misses both memory and disk; surviving key hits memory
            miss_evicted = _lookup_contracts_cache(
                yscb_root, ("mod_00", "/src/mod_00"), "fp_00", lock_obj, runtime_cache=rt_cache
            )
            self.assertIsNone(miss_evicted)
            surv_key = ("mod_02", "/src/mod_02")
            mem_hit = _lookup_contracts_cache(
                yscb_root, surv_key, "fp_02", lock_obj, runtime_cache=rt_cache
            )
            self.assertIsNotNone(mem_hit)
            assert mem_hit is not None
            self.assertEqual(mem_hit.module_id, "mod_02")

            # Fingerprint mismatch misses
            self.assertIsNone(
                _lookup_contracts_cache(
                    yscb_root, surv_key, "wrong_fp", lock_obj, runtime_cache=rt_cache
                )
            )

            # Clear memory cache -> disk hit backfills memory
            rt_cache.compiled.clear()
            disk_hit = _lookup_contracts_cache(
                yscb_root, surv_key, "fp_02", lock_obj, runtime_cache=rt_cache
            )
            self.assertIsNotNone(disk_hit)
            assert disk_hit is not None
            self.assertEqual(disk_hit.module_id, mem_hit.module_id)
            self.assertEqual(disk_hit.version, mem_hit.version)
            self.assertEqual(disk_hit.tier, mem_hit.tier)
            self.assertEqual(disk_hit.compiled_with, mem_hit.compiled_with)
            self.assertEqual(disk_hit.tasks_index.get("module_id"), "mod_02")
            self.assertIn(surv_key, rt_cache.compiled)

            # Deleting disk cache file invalidates disk_snapshot in both lock modes
            cache_hp = _contracts_disk_cache_path(yscb_root)
            self.assertIsNotNone(cache_hp)
            assert cache_hp is not None
            cache_hp.path.unlink()
            self.assertEqual(
                _read_contracts_disk_entries(cache_hp, runtime_cache=rt_cache, cache_lock=lock_obj),
                {},
            )
            self.assertIsNone(rt_cache.disk_snapshot)
            mode_snapshots[label] = {"mem_keys": mem_keys, "disk_hit": disk_hit}
        self.assertEqual(mode_snapshots["none"], mode_snapshots["lock"])

        # 3. _build_compile_sdk_catalog: sibling & installed cache hit + bounded eviction parity
        ws_host = self.temp_dir / "cc_catalog_ws"
        ws_yscb = ws_host / ".yscb"
        src_root = ws_yscb / "source"
        sib_total = _SIBLING_MANIFEST_CACHE_MAX_ENTRIES + 2
        for idx in range(sib_total):
            sib_dir = src_root / f"sib_{idx:03d}"
            sib_dir.mkdir(parents=True, exist_ok=True)
            (sib_dir / "manifest.json").write_text(
                json.dumps(
                    {
                        "schema_version": 2,
                        "id": f"sib_{idx:03d}",
                        "version": "1.0.0.0",
                        "description": f"sibling {idx:03d}",
                        "entry": "main.py",
                    }
                ),
                encoding="utf-8",
            )
        bad_dir = src_root / "broken_sib"
        bad_dir.mkdir(parents=True, exist_ok=True)
        (bad_dir / "manifest.json").write_text("{not-json", encoding="utf-8")
        target_dir = src_root / "target_mod"
        target_dir.mkdir(parents=True, exist_ok=True)
        target_mf = ModuleManifest(
            schema_version=2,
            id=ModuleId("target_mod"),
            version=SemVer4(1, 0, 0, 0),
            description="target module",
            entry="main.py",
        )
        cat_results: dict[str, dict[str, object]] = {}
        for label, lock_obj in (("none", None), ("lock", threading.Lock())):
            rt_cache = ContractsCompileRuntimeCache()
            discover_calls = 0

            def _discover() -> dict[ModuleId, ModuleManifest]:
                nonlocal discover_calls
                discover_calls += 1
                return {}

            entries_1, mfs_1 = _build_compile_sdk_catalog(
                HostPath(ws_yscb),
                _discover,
                target_mf,
                HostPath(target_dir),
                host_dir=HostPath(ws_host),
                runtime_cache=rt_cache,
                cache_lock=lock_obj,
            )
            entries_2, mfs_2 = _build_compile_sdk_catalog(
                HostPath(ws_yscb),
                _discover,
                target_mf,
                HostPath(target_dir),
                host_dir=HostPath(ws_host),
                runtime_cache=rt_cache,
                cache_lock=lock_obj,
            )
            self.assertEqual(discover_calls, 1)
            self.assertEqual(entries_1, entries_2)
            self.assertEqual(mfs_1, mfs_2)
            self.assertEqual(len(rt_cache.sibling_manifests), _SIBLING_MANIFEST_CACHE_MAX_ENTRIES)
            self.assertIn(ModuleId("target_mod"), mfs_1)
            self.assertEqual(len(entries_1), sib_total + 1)
            cat_results[label] = {
                "entry_ids": [e.module_id.value for e in entries_1],
                "sib_cache_keys": list(rt_cache.sibling_manifests.keys()),
            }
        self.assertEqual(cat_results["none"], cat_results["lock"])

    def test_doctor_parallel_probes_deterministic_order_and_tls_propagation(self) -> None:
        import json
        import threading
        import time
        from core.execution.runtime import (
            DispatchMode,
            InvocationCorrelationContext,
            InvokeRequest,
            SecurityTier,
            active_invocation_correlation_scope,
            resolve_active_call_tree_id,
            resolve_active_caller_module,
            resolve_active_profiler,
            run_parallel_with_inherited_tls,
        )
        from core.execution.runtime.context_vars import active_step_invocation_scope
        from core.foundation import HealthCheckInput, HealthCheckItem, HealthCheckResult, HostPath, ModuleId, TaskId
        from core.foundation.profiler import ProfilerSession
        from core.surface.bootstrap import WorkspaceKernelFactory

        # 1. Direct TLS inheritance + genuine parallel overlap (Barrier) + child ProfilerSession subtree merge
        tls_barrier = threading.Barrier(2, timeout=5.0)
        prof = ProfilerSession("DoctorTestRoot")
        with (
            active_step_invocation_scope(ModuleId("core"), "tree-parallel-1"),
            active_invocation_correlation_scope(InvocationCorrelationContext(trace_id="tr-1", profiler=prof)),
            prof.scope_relative("OuterDoctor"),
        ):
            def _tls_worker(tag: str) -> tuple[Optional[str], Optional[str], bool]:
                tls_barrier.wait()
                p = resolve_active_profiler()
                with p.scope_relative("Work", tag):
                    time.sleep(0.025)
                mod = resolve_active_caller_module()
                return (mod.value if mod is not None else None, resolve_active_call_tree_id(), isinstance(p, ProfilerSession))

            tls_res = run_parallel_with_inherited_tls(
                [("p1", lambda: _tls_worker("a")), ("p2", lambda: _tls_worker("b"))],
                max_workers=2,
                thread_name_prefix="yscb-test-tls",
                profile_group="DoctorProbes",
            )
        self.assertEqual(tls_res, [("core", "tree-parallel-1", True), ("core", "tree-parallel-1", True)])
        snap = prof.snapshot()
        outer_nodes = [c for c in snap.children if c.name == "OuterDoctor"]
        self.assertEqual(len(outer_nodes), 1)
        probe_groups = [c for c in outer_nodes[0].children if c.name == "DoctorProbes"]
        self.assertEqual(len(probe_groups), 1)
        self.assertEqual({c.name for c in probe_groups[0].children}, {"p1", "p2"})
        # OuterDoctor must deduct DoctorProbes wall-clock time instead of double-counting parallel wait in self_ms
        self.assertLess(outer_nodes[0].self_ms, probe_groups[0].total_ms)

        # 2. End-to-end doctor: Tier-1 probe overlaps concurrently with Tier-0 batch via Barrier while keeping deterministic sorted order
        ws_host = self.temp_dir / "doc_par_ws"
        ws_yscb = ws_host / ".yscb"
        ws_yscb.mkdir(parents=True, exist_ok=True)
        (ws_host / "yscb.config.json").write_text(json.dumps({"schema_version": 2, "installed_modules": {}}), encoding="utf-8")
        (ws_yscb / "config" / "core").mkdir(parents=True, exist_ok=True)
        (ws_yscb / "config" / "core" / "config.project.json").write_text(json.dumps({"project_root": "./"}), encoding="utf-8")

        for mod_name, check_key, label in (("alpha", "chk_a", "Alpha Check"), ("beta", "chk_b", "Beta Check")):
            m_dir = ws_yscb / ".modules" / mod_name
            (m_dir / "contributes").mkdir(parents=True, exist_ok=True)
            (m_dir / "manifest.json").write_text(
                json.dumps({"schema_version": 2, "id": mod_name, "version": "1.0.0.0", "description": mod_name, "entry": "m.py"}),
                encoding="utf-8",
            )
            (m_dir / "contributes" / "core.json").write_text(
                json.dumps({"health_checks": {check_key: {"task_id": f"{mod_name}.hc", "label": label}}}),
                encoding="utf-8",
            )

        barrier = threading.Barrier(2, timeout=5.0)

        class _AlphaMod(Module):
            id = "alpha"

            @task(name="hc", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
            def hc(self, _req: HealthCheckInput, _ctx: TaskContext) -> HealthCheckResult:
                barrier.wait()
                time.sleep(0.03)
                return HealthCheckResult(
                    status="warn",
                    summary="alpha warn",
                    items=(HealthCheckItem(code="A1", severity="warn", message="alpha msg", remediation_cmd="fix-alpha"),),
                )

        class _BetaMod(Module):
            id = "beta"

            @task(name="hc", dispatch_mode=DispatchMode.HYBRID, security=SecurityTier.SAFE)
            def hc(self, _req: HealthCheckInput, _ctx: TaskContext) -> HealthCheckResult:
                barrier.wait()
                return HealthCheckResult(
                    status="ok",
                    summary="beta ok",
                    items=(HealthCheckItem(code="B1", severity="ok", message="beta msg", remediation_cmd="fix-beta"),),
                )

        alpha_mod = _AlphaMod()
        beta_mod = _BetaMod()

        from types import SimpleNamespace
        from core.packaging.env import ImmutableVenvPool

        kernel = WorkspaceKernelFactory.create(HostPath(ws_host), HostPath(ws_yscb), force_cold=True, extra_modules=(alpha_mod, beta_mod))
        try:
            with (
                mock.patch.object(ImmutableVenvPool, "resolve_group_specs", return_value={ModuleId("beta"): object()}),
                mock.patch.object(kernel.env_probe, "check_quick", return_value=SimpleNamespace(quick_ok=True, issues=())),
            ):
                out = kernel.dispatcher.invoke(InvokeRequest(TaskId("core.doctor"), {"remote": False, "strict": False}, HostPath(ws_yscb), HostPath(ws_host)))
            self.assertTrue(out.ok, f"doctor failed: {out}")
            payload = out.value["data"] if isinstance(out.value, Mapping) and "data" in out.value else out.value
            self.assertIsInstance(payload, Mapping)
            checks = payload["module_checks"]
            self.assertEqual([c["module"] for c in checks], ["alpha", "beta"])
            self.assertEqual(payload["overall_status"], "warn")
            self.assertEqual(payload["recommended_fixes"], ["fix-alpha", "fix-beta"])
        finally:
            kernel.close()


