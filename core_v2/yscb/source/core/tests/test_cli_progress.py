"""Unit and integration tests for CLI progress streaming, envelope enrichment, and core long-task progress."""

from __future__ import annotations

from dataclasses import dataclass
import io
import json
from pathlib import Path
import time
from typing import Optional

from core.execution.runtime import (
    CallPropagationContext,
    CallerSurface,
    ClientRoutingPolicy,
    DispatchMode,
    DispatcherHostOptions,
    InvokeRequest,
    ModuleDescriptor,
    ModuleProviderPort,
    RuntimeDispatcher,
    TaskContext,
)
from core.foundation import HostPath, JsonObject, ModuleId, ProgressEvent, TaskId
from core.surface.bootstrap import SystemResultView, WorkspaceKernelFactory
from core.surface.bootstrap.system_render import format_system_result_text
from core.surface.cli import CallerMode
from core.surface.cli.progress import CliProgressRenderer, stream_is_tty
from core.surface.sdk import Module, task
from core.surface.sdk.advanced import YscbClient
from dev.testing import LogicalTestFixture
from _harness import check


class _FakeStream:
    """In-memory CliOutputStream with configurable isatty and optional write failure."""

    def __init__(self, *, is_tty: bool = False, fail_exc: Optional[BaseException] = None) -> None:
        self._is_tty = is_tty
        self._fail_exc = fail_exc
        self._buf = io.StringIO()

    def isatty(self) -> bool:
        return self._is_tty

    def write(self, s: str) -> int:
        if self._fail_exc is not None:
            raise self._fail_exc
        return self._buf.write(s)

    def flush(self) -> None:
        if self._fail_exc is not None:
            raise self._fail_exc
        self._buf.flush()

    def getvalue(self) -> str:
        return self._buf.getvalue()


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


def _init_min_ws(ws_dir: Path) -> tuple[HostPath, HostPath]:
    host_dir = ws_dir / "host"
    yscb_root = host_dir / ".yscb"
    (yscb_root / ".modules" / "core").mkdir(parents=True, exist_ok=True)
    (yscb_root / ".cache").mkdir(parents=True, exist_ok=True)
    (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
    (host_dir / "sample.py").write_text("x = 1\n", encoding="utf-8")
    (host_dir / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".yscb",
                "default_provider": str(ws_dir / "provider"),
                "installed_modules": {
                    "core": {
                        "version": "2.0.0.0",
                        "provider": str(ws_dir / "provider"),
                        "installed_at": "2026-12-22T00:00:00Z",
                    }
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (yscb_root / ".modules" / "core" / "manifest.json").write_text(
        json.dumps({"id": "core", "version": "2.0.0.0", "description": "Core"}),
        encoding="utf-8",
    )
    (yscb_root / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": "./"}, indent=2),
        encoding="utf-8",
    )
    return (HostPath(host_dir), HostPath(yscb_root))


class TestCliProgressRenderer(LogicalTestFixture):
    """Unit tests for CliProgressRenderer dual-mode rendering and thread safety."""

    def test_human_tty_anti_flicker_delay_produces_empty_stream(self) -> None:
        stream = _FakeStream(is_tty=True)
        check(stream_is_tty(stream) is True)
        renderer = CliProgressRenderer(
            stream,
            root_task_id="core.install",
            caller_mode=CallerMode.HUMAN_TTY,
            is_tty=True,
            tty_delay_sec=0.35,
            tty_min_interval_sec=0.02,
            tty_heartbeat_sec=0.1,
        )
        renderer.start()
        renderer.on_progress(
            {
                "phase": "solve",
                "completed": 1,
                "total": 4,
                "message": "fast-op",
                "task_id": "core.install",
                "task_path": ["core.install"],
            }
        )
        renderer.close()
        check(stream.getvalue() == "", lambda: f"Expected empty output below delay, got {stream.getvalue()!r}")

    def test_human_tty_single_line_overwrite_breadcrumb_bar_and_clear_on_close(self) -> None:
        stream = _FakeStream(is_tty=True)
        renderer = CliProgressRenderer(
            stream,
            root_task_id="dev.test",
            caller_mode=CallerMode.HUMAN_TTY,
            is_tty=True,
            tty_delay_sec=0.02,
            tty_min_interval_sec=0.01,
            tty_heartbeat_sec=0.2,
            max_width=120,
        )
        try:
            renderer.start()
            time.sleep(0.05)
            renderer.on_progress(
                {
                    "phase": "parse",
                    "completed": 5,
                    "total": 10,
                    "message": "parsing module sources",
                    "task_id": "ast.sync",
                    "task_path": ["dev.test", "ast.sync"],
                }
            )
            time.sleep(0.02)
            renderer.on_progress(
                {
                    "phase": "deep",
                    "completed": 10,
                    "total": 10,
                    "message": "done",
                    "task_id": "d.four",
                    "task_path": ["a.one", "b.two", "c.three", "d.four"],
                }
            )
        finally:
            renderer.close(ok=True)

        raw = stream.getvalue()
        check(raw.count("\n") == 1 and raw.endswith("\n"), lambda: f"HUMAN_TTY persist mode must emit exactly one trailing newline: {raw!r}")
        check("\r" in raw, "HUMAN_TTY must use \\r single-line overwrite")
        check("dev.test > ast.sync" in raw, lambda: f"Missing 2-hop breadcrumb: {raw!r}")
        check("[parse]" in raw and "[######------] 5/10" in raw, lambda: f"Missing deterministic bar: {raw!r}")
        check("... > b.two > c.three > d.four" in raw, lambda: f"Missing 4-hop folded breadcrumb: {raw!r}")
        final_line = raw.rsplit("\r", 1)[-1].rstrip("\n")
        check(final_line.startswith("[OK] "), lambda: f"Expected final persisted [OK] badge: {final_line!r}")

        clear_stream = _FakeStream(is_tty=True)
        with CliProgressRenderer(
            clear_stream,
            root_task_id="dev.test",
            caller_mode=CallerMode.HUMAN_TTY,
            is_tty=True,
            persist_final_line=False,
            tty_delay_sec=0.01,
            tty_heartbeat_sec=0.02,
        ):
            time.sleep(0.05)
        clear_raw = clear_stream.getvalue()
        check("\n" not in clear_raw and clear_raw.endswith("\r") and clear_raw.rstrip("\r").endswith(" "), lambda: f"persist_final_line=False must clear line: {clear_raw!r}")

        err_stream = _FakeStream(is_tty=True)
        caught = False
        try:
            with CliProgressRenderer(
                err_stream,
                root_task_id="dev.test",
                caller_mode=CallerMode.HUMAN_TTY,
                is_tty=True,
                tty_delay_sec=0.01,
                tty_heartbeat_sec=0.02,
            ):
                time.sleep(0.05)
                raise RuntimeError("boom")
        except RuntimeError:
            caught = True
        check(caught)
        err_raw = err_stream.getvalue()
        err_final = err_raw.rsplit("\r", 1)[-1].rstrip("\n")
        check(err_raw.endswith("\n") and err_final.startswith("[FAIL] ") and "running..." in err_raw, lambda: f"Exception path must persist [FAIL] line: {err_raw!r}")

    def test_human_tty_silent_heartbeat_and_width_truncation(self) -> None:
        stream = _FakeStream(is_tty=True)
        with CliProgressRenderer(
            stream,
            root_task_id="core.install",
            caller_mode=CallerMode.HUMAN_TTY,
            is_tty=True,
            tty_delay_sec=0.01,
            tty_min_interval_sec=0.01,
            tty_heartbeat_sec=0.025,
            max_width=40,
        ) as renderer:
            time.sleep(0.06)
            renderer.on_progress(
                {
                    "phase": "apply",
                    "completed": 0,
                    "total": 0,
                    "message": "x" * 120,
                    "task_id": "core.install",
                    "task_path": ["core.install"],
                }
            )
            time.sleep(0.03)
        raw = stream.getvalue()
        check("running..." in raw, lambda: f"Expected silent heartbeat: {raw!r}")
        check("..." in raw, lambda: f"Expected truncation ellipsis: {raw!r}")
        segments = [seg for seg in raw.split("\r") if seg.strip()]
        check(all(len(seg.rstrip()) <= 40 for seg in segments), lambda: f"Segment exceeded max_width 40: {segments!r}")

    def test_non_tty_modes_latest_wins_zero_cr_and_zero_spam(self) -> None:
        for mode, is_tty_flag in (
            (CallerMode.AGENT, True),
            (CallerMode.NON_TTY, False),
            (CallerMode.CI_PIPELINE, False),
            (CallerMode.HUMAN_TTY, False),
        ):
            stream = _FakeStream(is_tty=is_tty_flag)
            renderer = CliProgressRenderer(
                stream,
                root_task_id="dev.test",
                caller_mode=mode,
                is_tty=is_tty_flag,
                non_tty_interval_sec=0.06,
            )
            renderer.start()
            try:
                for i in range(1, 51):
                    renderer.on_progress(
                        {
                            "phase": "run",
                            "completed": i,
                            "total": 50,
                            "message": f"unit-{i}",
                            "task_id": "ast.sync",
                            "task_path": ["dev.test", "ast.sync"],
                        }
                    )
                check(stream.getvalue() == "", lambda m=mode: f"Mode {m} spammed immediately before interval!")
                time.sleep(0.09)
            finally:
                renderer.close()

            out = stream.getvalue()
            check("\r" not in out and "\x1b" not in out, lambda m=mode, o=out: f"Control chars leaked in {m}: {o!r}")
            lines = [ln for ln in out.splitlines() if ln.strip()]
            check(len(lines) >= 1, lambda m=mode, o=out: f"Expected heartbeat line in {m}, got {o!r}")
            first = lines[0]
            check(
                first.startswith("[progress] dev.test > ast.sync [run] (50/50) unit-50 (") and first.endswith("s)"),
                lambda m=mode, ln=first: f"Unexpected Latest-Wins line in {m}: {ln!r}",
            )
            check("unit-1" not in out, lambda m=mode, o=out: f"Old intermediate event leaked in {m}: {o!r}")

    def test_non_tty_short_task_silent_fallback_and_disabled(self) -> None:
        short_stream = _FakeStream(is_tty=False)
        with CliProgressRenderer(
            short_stream,
            root_task_id="core.status",
            caller_mode=CallerMode.AGENT,
            is_tty=False,
            non_tty_interval_sec=5.0,
        ) as renderer:
            for idx in range(10):
                renderer.on_progress({"phase": "check", "completed": idx, "total": 10, "message": "fast"})
        check(short_stream.getvalue() == "", lambda: f"Short non-TTY task must emit 0 lines: {short_stream.getvalue()!r}")

        silent_stream = _FakeStream(is_tty=False)
        with CliProgressRenderer(
            silent_stream,
            root_task_id="core.install",
            caller_mode=CallerMode.AGENT,
            is_tty=False,
            non_tty_interval_sec=0.04,
        ):
            time.sleep(0.08)
        s_out = silent_stream.getvalue()
        check("\r" not in s_out and "[progress] core.install running... (" in s_out and s_out.endswith("\n"))

        disabled_stream = _FakeStream(is_tty=True)
        with CliProgressRenderer(
            disabled_stream,
            root_task_id="alpha.repl",
            caller_mode=CallerMode.HUMAN_TTY,
            is_tty=True,
            enabled=False,
            tty_delay_sec=0.0,
            tty_heartbeat_sec=0.02,
        ) as dis_r:
            dis_r.on_progress({"phase": "repl", "completed": 1, "total": 1, "message": "ignored"})
            time.sleep(0.05)
        check(disabled_stream.getvalue() == "", "Disabled renderer (interactive_tty) must emit nothing")

    def test_broken_stream_never_raises(self) -> None:
        for mode, tty_flag, exc in (
            (CallerMode.HUMAN_TTY, True, BrokenPipeError("pipe closed")),
            (CallerMode.AGENT, False, OSError("disk error")),
            (CallerMode.NON_TTY, False, ValueError("I/O operation on closed file")),
        ):
            bad_stream = _FakeStream(is_tty=tty_flag, fail_exc=exc)
            with CliProgressRenderer(
                bad_stream,
                root_task_id="core.install",
                caller_mode=mode,
                is_tty=tty_flag,
                tty_delay_sec=0.01,
                tty_min_interval_sec=0.01,
                tty_heartbeat_sec=0.02,
                non_tty_interval_sec=0.02,
            ) as renderer:
                time.sleep(0.05)
                renderer.on_progress({"phase": "apply", "completed": 1, "total": 2, "message": "ok"})
                time.sleep(0.04)


class TestProgressEnvelopeAndCoreTasks(LogicalTestFixture):
    """Integration tests for runtime envelope enrichment, SDK compatibility, and core task progress."""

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
        host_hp, root_hp = _init_min_ws(self.temp_dir / "core_ws")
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
        host_hp, root_hp = _init_min_ws(ws_dir)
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
