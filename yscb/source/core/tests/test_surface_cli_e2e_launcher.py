"""Surface CLI & yscb.py launcher E2E suite (launcher lifecycle & negative gates)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
from typing import Mapping
import zipfile

from dev.testing import e2e_test, test_timeout

from core.execution.runtime import InvokeRequest, TaskContext, TaskOutcome
from core.filesystem.space import SpaceDiffBatch, SpaceSpec
from core.foundation import (
    DataclassCodec,
    ErrorCode,
    HostPath,
    ModuleId,
    SemVer4,
    SemanticUri,
    SpaceId,
    TaskId,
    YscbError,
)
from core.surface.bootstrap import (
    ClearDynamicSpaceInput,
    SetDynamicSpaceInput,
    SpaceScanInput,
    WorkspaceKernelFactory,
)
from core.surface.cli import main as cli_main
from core.surface.sdk.advanced import InMemoryModule, YscbClient
from _e2e_fixture import _OrphanAwareE2EFixture
from _e2e_harness import stop_daemon_cleanly
from _paths import CORE_SRC_ROOT, LAUNCHER_2_0_PATH
from _unit_helpers import (
    check,
    init_minimal_workspace as _init_minimal_workspace,
    log,
)
from _cli_e2e_helpers import (
    _MockTtyInput,
    _MockTtyOutput,
    _build_sanitized_subproc_env,
    _package_core_release_zip,
    _package_demo_module_zip,
    _run_gated_cli_two_step,
    _run_yscb_subproc,
)


def _verify_local_provider_launcher_update_sync(host_dir: Path, yscb_root: Path, prov_dir: Path) -> None:
    log("[SURFACE-CLI] Verifying local-provider launcher drift zero-false-positive & URL-less self-update...")
    local_launcher = host_dir / "yscb.py"
    orig_bytes = local_launcher.read_bytes()
    prov_yscb = prov_dir / "yscb.py"
    prov_sha = prov_dir / "yscb.py.sha256"
    update_cache = yscb_root / ".cache" / "core" / "update_check.json"
    marker_comment = "# LOCAL_PROVIDER_SELF_UPDATE_V2_MARKER"
    try:
        # (a) Identical yscb.py + yscb.py.sha256 in local default_provider -> ZERO [Launcher Update] false positive
        prov_yscb.write_bytes(orig_bytes)
        orig_hex = hashlib.sha256(orig_bytes).hexdigest()
        prov_sha.write_text(f"{orig_hex}  yscb.py\n", encoding="utf-8")
        if update_cache.exists():
            update_cache.unlink()
        cp_same = _run_yscb_subproc(
            host_dir,
            ["status", "--cold"],
            extra_env={"YSCB_NO_UPDATE_CHECK": "0", "YSCB_OFFLINE": "0"},
        )
        check(cp_same.returncode == 0, f"status --cold with update check failed: {cp_same.stderr}")
        check("[Launcher Update]" not in cp_same.stderr, f"False-positive [Launcher Update] emitted for identical local provider launcher: {cp_same.stderr!r}")
        check(update_cache.is_file(), "Expected UpdateChecker to persist .cache/core/update_check.json")
        same_cache_doc = json.loads(update_cache.read_text(encoding="utf-8"))
        check(same_cache_doc.get("yscb_host_drift") is False, f"Expected yscb_host_drift=False for identical launcher: {same_cache_doc}")

        # (a2) Same __version__ with comment tweak -> ZERO [Launcher Update] false positive
        same_ver_bytes = orig_bytes + b"\n# SAME_VERSION_COMMENT_ONLY\n"
        prov_yscb.write_bytes(same_ver_bytes)
        prov_sha.write_text(f"{hashlib.sha256(same_ver_bytes).hexdigest()}  yscb.py\n", encoding="utf-8")
        if update_cache.exists():
            update_cache.unlink()
        cp_same_ver = _run_yscb_subproc(
            host_dir,
            ["status", "--cold"],
            extra_env={"YSCB_NO_UPDATE_CHECK": "0", "YSCB_OFFLINE": "0"},
        )
        check(cp_same_ver.returncode == 0 and "[Launcher Update]" not in cp_same_ver.stderr, f"Same __version__ comment tweak must not emit [Launcher Update]: {cp_same_ver.stderr!r}")

        # (b) Bumped __version__ yscb.py + yscb.py.sha256 in local provider -> drift detected & URL-less self-update atomically syncs
        ver_match = re.search(rb'__version__:\s*Final\[str\]\s*=\s*"([^"]+)"', orig_bytes)
        check(ver_match is not None, "Expected literal __version__ declaration in yscb.py")
        assert ver_match is not None
        cur_sv = SemVer4.parse(ver_match.group(1).decode("ascii"))
        next_ver_bytes = f"{cur_sv.major}.{cur_sv.minor}.{cur_sv.patch}.{cur_sv.revision + 1}".encode("ascii")
        bumped_src = (
            orig_bytes[: ver_match.start(1)]
            + next_ver_bytes
            + orig_bytes[ver_match.end(1) :]
        )
        updated_bytes = bumped_src + f"\n{marker_comment}\n".encode("utf-8")
        updated_hex = hashlib.sha256(updated_bytes).hexdigest()
        prov_yscb.write_bytes(updated_bytes)
        prov_sha.write_text(f"{updated_hex}  yscb.py\n", encoding="utf-8")
        if update_cache.exists():
            update_cache.unlink()
        cp_drift = _run_yscb_subproc(
            host_dir,
            ["status", "--cold"],
            extra_env={"YSCB_NO_UPDATE_CHECK": "0", "YSCB_OFFLINE": "0"},
        )
        check(cp_drift.returncode == 0, f"status --cold with drifted launcher failed: {cp_drift.stderr}")
        check("[Launcher Update]" in cp_drift.stderr, f"Expected [Launcher Update] notice when local provider launcher differs: {cp_drift.stderr!r}")
        drift_cache_doc = json.loads(update_cache.read_text(encoding="utf-8"))
        check(drift_cache_doc.get("yscb_host_drift") is True, f"Expected yscb_host_drift=True for drifted launcher: {drift_cache_doc}")

        # Negative SHA-256 mismatch check without --url
        prov_sha.write_text(f"{'0' * 64}  yscb.py\n", encoding="utf-8")
        cp_bad_sha = _run_yscb_subproc(host_dir, ["self-update", "--allow-bootstrap-mutation", "--json"])
        check(
            cp_bad_sha.returncode == 1 and json.loads(cp_bad_sha.stdout)["error"]["code"] == "package_integrity_error",
            f"URL-less self-update must reject mismatched local provider .sha256: rc={cp_bad_sha.returncode} out={cp_bad_sha.stdout}",
        )
        check(marker_comment not in local_launcher.read_text(encoding="utf-8"), "Failed SHA-256 self-update must not mutate yscb.py")

        # Positive URL-less self-update deriving from default_provider
        prov_sha.write_text(f"{updated_hex}  yscb.py\n", encoding="utf-8")
        cp_url_less = _run_yscb_subproc(host_dir, ["self-update", "--allow-bootstrap-mutation", "--json"])
        check(cp_url_less.returncode == 0, f"URL-less self-update from default_provider failed: out={cp_url_less.stdout} err={cp_url_less.stderr}")
        su_doc = json.loads(cp_url_less.stdout)
        check(su_doc.get("ok") is True and isinstance(su_doc.get("value"), Mapping) and su_doc["value"].get("updated") is True, f"Unexpected self-update JSON: {su_doc}")
        check(marker_comment in local_launcher.read_text(encoding="utf-8"), "URL-less self-update did not atomically update local yscb.py")
        if os.name != "nt":
            check((stat.S_IMODE(os.lstat(local_launcher).st_mode) & stat.S_IXUSR) != 0, "URL-less self-update must preserve POSIX +x bit")

        if update_cache.exists():
            update_cache.unlink()
        cp_synced = _run_yscb_subproc(
            host_dir,
            ["status", "--cold"],
            extra_env={"YSCB_NO_UPDATE_CHECK": "0", "YSCB_OFFLINE": "0"},
        )
        check(cp_synced.returncode == 0 and "[Launcher Update]" not in cp_synced.stderr, f"Synced launcher must clear [Launcher Update] notice: {cp_synced.stderr!r}")
    finally:
        local_launcher.write_bytes(orig_bytes)
        if os.name != "nt":
            os.chmod(local_launcher, 0o755)
        for cleanup_p in (prov_yscb, prov_sha, update_cache):
            if cleanup_p.exists():
                cleanup_p.unlink()



def _verify_yscb_e2e_lifecycle(tmp_root: Path) -> None:
    log("[SURFACE-CLI] Verifying yscb.py init -> pruned core restore -> install -> daemon -> @on_migrate -> rollback E2E...")
    e2e_root = tmp_root / "e2e_full"
    prov_dir = e2e_root / "provider"
    host_dir = e2e_root / "project"
    host_dir.mkdir(parents=True, exist_ok=True)

    _ = _package_core_release_zip(prov_dir, "2.0.0.0", status="pruned")
    _ = _package_core_release_zip(prov_dir, "2.0.0.1", status="active")
    _package_demo_module_zip(prov_dir, "1.0.0.0")
    _package_demo_module_zip(prov_dir, "1.1.0.0")

    cp_help_init = _run_yscb_subproc(host_dir, ["--help", "init"])
    check(cp_help_init.returncode == 0 and "yscb init" in cp_help_init.stdout)
    cp_help_init_json = _run_yscb_subproc(host_dir, ["init", "--help", "--json"])
    check(cp_help_init_json.returncode == 0)
    decoded_help_outcome = DataclassCodec.decode(TaskOutcome, json.loads(cp_help_init_json.stdout))
    check(isinstance(decoded_help_outcome, TaskOutcome) and decoded_help_outcome.ok)

    cp_init = _run_yscb_subproc(host_dir, ["init", f"--provider={prov_dir}"])
    check(cp_init.returncode == 0, f"yscb init failed: {cp_init.stderr}")
    yscb_root = host_dir / ".yscb"
    check((yscb_root / ".modules" / "core" / "manifest.json").is_file())
    check(not (yscb_root / ".modules" / "core" / "configurable").exists(), "*.tmpl dir must be stripped")
    check((yscb_root / "config" / "core" / "config.project.json").is_file(), "core default config.project.json must be materialized")

    shutil.rmtree(yscb_root / ".modules" / "core")
    cfg_doc = json.loads((host_dir / "yscb.config.json").read_text(encoding="utf-8"))
    cfg_doc["installed_modules"]["core"]["version"] = "2.0.0.0"
    (host_dir / "yscb.config.json").write_text(json.dumps(cfg_doc, indent=2), encoding="utf-8")

    cp_status = _run_yscb_subproc(host_dir, ["status", "--json", "--cold"])
    check(cp_status.returncode == 0, f"Deterministic core auto-restore failed: out={cp_status.stdout} err={cp_status.stderr}")
    restored_cfg = json.loads((host_dir / "yscb.config.json").read_text(encoding="utf-8"))
    check(
        restored_cfg["installed_modules"]["core"]["version"] == "2.0.0.1",
        "Expected pruned 2.0.0.0 to deterministically advance to same-triplet active 2.0.0.1",
    )

    broken_host = e2e_root / "broken_host"
    broken_host.mkdir(parents=True, exist_ok=True)
    (broken_host / "yscb.config.json").write_text(
        json.dumps(
            {
                "yscb_root": ".yscb",
                "default_provider": str(e2e_root / "nonexistent_provider"),
                "installed_modules": {
                    "core": {"version": "2.0.0.0", "provider": str(e2e_root / "nonexistent_provider")}
                },
            }
        ),
        encoding="utf-8",
    )
    cp_broken = _run_yscb_subproc(broken_host, ["status"])
    check(cp_broken.returncode != 0 and "init --fix" in cp_broken.stderr, "Must refuse blind fallback on missing provider")

    upd_src = e2e_root / "remote_launcher" / "yscb.py"
    upd_src.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(LAUNCHER_2_0_PATH, upd_src)
    upd_sha = hashlib.sha256(upd_src.read_bytes()).hexdigest()
    (e2e_root / "remote_launcher" / "yscb.py.sha256").write_text(f"{upd_sha}  yscb.py\n", encoding="utf-8")
    local_launcher = host_dir / "yscb.py"
    if not local_launcher.is_file():
        shutil.copy2(LAUNCHER_2_0_PATH, local_launcher)
    if os.name != "nt":
        os.chmod(local_launcher, 0o755)
    cp_self_upd = _run_yscb_subproc(host_dir, ["self-update", "--allow-bootstrap-mutation", f"--url={upd_src}"])
    check(cp_self_upd.returncode == 0, f"self-update failed: {cp_self_upd.stderr}")
    if os.name != "nt":
        check((stat.S_IMODE(os.lstat(local_launcher).st_mode) & stat.S_IXUSR) != 0, "self-update must preserve POSIX +x bit")
    _verify_local_provider_launcher_update_sync(host_dir, yscb_root, prov_dir)

    _ = _run_gated_cli_two_step(host_dir, ["install", "demo@1.0.0.0", "--cold"])
    cp_demo_v1 = _run_yscb_subproc(host_dir, ["dm", "info", "--json", "--cold"])
    check(cp_demo_v1.returncode == 0, f"demo info failed: out={cp_demo_v1.stdout} err={cp_demo_v1.stderr}")
    v1_val = json.loads(cp_demo_v1.stdout)["value"]
    check(v1_val == {"version": "1.0.0.0", "migrated": "none", "msg": "en-msg"}, f"Unexpected v1 info: {v1_val}")

    cp_banner_txt = _run_yscb_subproc(host_dir, ["demo", "banner", "--cold"])
    check(cp_banner_txt.returncode == 9 and "BANNER::v1.0.0.0" in cp_banner_txt.stdout, f"Installed module HumanRenderable/ExitCodeProvider failed: rc={cp_banner_txt.returncode}, out={cp_banner_txt.stdout}")

    cp_banner_json = _run_yscb_subproc(host_dir, ["demo", "banner", "--json", "--cold"])
    check(cp_banner_json.returncode == 9 and json.loads(cp_banner_json.stdout)["value"]["headline"] == "v1.0.0.0")

    cp_clist = _run_yscb_subproc(host_dir, ["contributes", "list", "core", "--json", "--cold"])
    check(cp_clist.returncode == 0 and set(json.loads(cp_clist.stdout)["value"]["data"]["core"]) == {"gated_allow_rules", "health_checks", "locales", "spaces", "uri_schemes"})
    cp_ccheck_ok = _run_yscb_subproc(host_dir, ["contributes", "check", "--json", "--cold"])
    check(cp_ccheck_ok.returncode == 0 and json.loads(cp_ccheck_ok.stdout)["value"]["data"]["ok"] is True)
    cp_cinsp = _run_yscb_subproc(host_dir, ["contributes", "inspect", "core", "--provenance", "--json", "--cold"])
    check(cp_cinsp.returncode == 0 and "provenance" in json.loads(cp_cinsp.stdout)["value"]["data"])

    bad_contrib = yscb_root / "config" / "core" / "contribute.json"
    bad_contrib.write_text(json.dumps({"unknown_point": 123}), encoding="utf-8")
    try:
        cp_ccheck_fail = _run_yscb_subproc(host_dir, ["contributes", "check", "--json", "--cold"])
        check(cp_ccheck_fail.returncode == 1, f"Expected non-zero exit code 1 on failing contributes check, got {cp_ccheck_fail.returncode}")
    finally:
        bad_contrib.unlink()

    ext_launcher = e2e_root / "external_bin" / "yscb.py"
    ext_launcher.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(LAUNCHER_2_0_PATH, ext_launcher)

    try:
        cp_dstart = _run_yscb_subproc(
            host_dir,
            [f"--host-dir={host_dir}", "daemon", "start", "-d", "--json"],
            extra_env={"_YSCB_TEST_SANDBOX": "0", "CLAUDECODE": "1"},
            script_override=ext_launcher,
        )
        check(
            cp_dstart.returncode == 0,
            f"daemon start -d via external launcher failed: rc={cp_dstart.returncode} out={cp_dstart.stdout} err={cp_dstart.stderr}",
        )
        cp_dstat = _run_yscb_subproc(host_dir, ["daemon", "status", "--json"])
        dstat_val = json.loads(cp_dstat.stdout)["value"]
        check(dstat_val["data"]["online"] is True, f"Expected daemon online: {dstat_val}")
        rem_ttl = dstat_val["data"]["status"]["status"]["idle_ttl_remaining_sec"]
        check(isinstance(rem_ttl, (int, float)) and rem_ttl > 0.0, f"Background daemon must have active Idle TTL > 0, got {rem_ttl}")

        cp_hot_claude = _run_yscb_subproc(
            host_dir,
            ["demo", "info", "--json"],
            extra_env={"YSCB_CALLER_MODE": "", "CLAUDECODE": "1"},
        )
        hot_claude_doc = json.loads(cp_hot_claude.stdout)
        check(
            hot_claude_doc["ok"] is True
            and hot_claude_doc["executed_hot"] is True
            and hot_claude_doc["value"]["msg"] == "claude-msg",
            f"Expected hot daemon execution to honor caller CLAUDECODE dialect: {hot_claude_doc}",
        )

        cp_hot_en = _run_yscb_subproc(host_dir, ["demo", "info", "--json"])
        hot_en_doc = json.loads(cp_hot_en.stdout)
        check(
            hot_en_doc["ok"] is True
            and hot_en_doc["executed_hot"] is True
            and hot_en_doc["value"]["msg"] == "en-msg",
            f"Expected subsequent non-Claude hot call to resolve en-msg: {hot_en_doc}",
        )

        alt_proj = host_dir / "subproject"
        alt_proj.mkdir(parents=True, exist_ok=True)
        cp_cfg_set_pr = _run_yscb_subproc(host_dir, ["config", "set", "core", "project_root", '"subproject"', "--json"])
        check(
            cp_cfg_set_pr.returncode == 0,
            f"config set core project_root failed: rc={cp_cfg_set_pr.returncode} out={cp_cfg_set_pr.stdout} err={cp_cfg_set_pr.stderr}",
        )
        cp_uri_proj = _run_yscb_subproc(host_dir, ["uri", "resolve", "project://", "--json"])
        check(Path(json.loads(cp_uri_proj.stdout)["value"]["data"]["path"]).resolve() == alt_proj.resolve(), "UriMountTable must hot-reload after config set core project_root")
        check(_run_yscb_subproc(host_dir, ["config", "unset", "core", "project_root", "--json"]).returncode == 0)

        cp_undef_proj = _run_yscb_subproc(host_dir, ["uri", "resolve", "project://", "--json"])
        check(cp_undef_proj.returncode != 0 and json.loads(cp_undef_proj.stdout)["error"]["code"] == ErrorCode.URI_UNDEFINED.value, f"Expected URI_UNDEFINED after unsetting project_root: {cp_undef_proj.stdout}")
        cp_uri_chk_fail = _run_yscb_subproc(host_dir, ["uri", "check", "--json"])
        check(cp_uri_chk_fail.returncode == 1, f"Expected uri check exit code 1 when project:// is undefined, got {cp_uri_chk_fail.returncode}")
        check(_run_yscb_subproc(host_dir, ["config", "set", "core", "project_root", '"./"', "--json"]).returncode == 0)

        cp_bad_cfg = _run_yscb_subproc(host_dir, ["config", "set", "demo", "greeting", "123", "--json"])
        check(
            cp_bad_cfg.returncode != 0
            and json.loads(cp_bad_cfg.stdout)["error"]["code"] == ErrorCode.CONFIG_INVALID.value,
            f"Expected config.schema.json to reject integer greeting: {cp_bad_cfg.stdout}",
        )

        check(_run_yscb_subproc(host_dir, ["config", "set", "demo", "greeting", '"hi"', "--json"]).returncode == 0)
        cp_cget = _run_yscb_subproc(host_dir, ["config", "get", "demo", "greeting", "--json"])
        check(json.loads(cp_cget.stdout)["value"]["data"]["value"] == "hi")
        check(_run_yscb_subproc(host_dir, ["uri", "check", "--json"]).returncode == 0)
        check(_run_yscb_subproc(host_dir, ["gitignore", "sync", "--json"]).returncode == 0)
        check((host_dir / ".gitignore").is_file(), "Expected project://.gitignore materialized")
        check(_run_yscb_subproc(host_dir, ["fs", "scan", "core/workspace", "--json"]).returncode == 0)

        _ = _run_gated_cli_two_step(host_dir, ["update", "demo"])
        cp_demo_v2 = _run_yscb_subproc(host_dir, ["demo", "info", "--json"])
        v2_doc = json.loads(cp_demo_v2.stdout)
        check(v2_doc["executed_hot"] is True, f"Expected online daemon to resume and execute hot after demo update: {v2_doc}")
        check(
            v2_doc["value"] == {"version": "1.1.0.0", "migrated": "1.0.0.0->1.1.0.0", "msg": "en-msg"},
            f"Expected @on_migrate 1.0.0.0->1.1.0.0, got {v2_doc['value']}",
        )

        _package_demo_module_zip(prov_dir, "1.2.0.0", fail_migration=True)
        cp_u1 = _run_yscb_subproc(host_dir, ["update", "demo", "--json"])
        tok_fail = str(json.loads(cp_u1.stdout)["error"]["message"]).split("--approve=", 1)[1].split()[0].strip("().")
        cp_u2 = _run_yscb_subproc(host_dir, ["update", "demo", f"--approve={tok_fail}", "--json"])
        check(cp_u2.returncode != 0, "Expected broken @on_migrate upgrade to fail")

        cp_after_rb = _run_yscb_subproc(host_dir, ["demo", "info", "--json"])
        after_rb_doc = json.loads(cp_after_rb.stdout)
        check(
            after_rb_doc["executed_hot"] is True
            and after_rb_doc["value"]["version"] == "1.1.0.0"
            and after_rb_doc["value"]["migrated"] == "1.0.0.0->1.1.0.0",
            f"Expected exact pre-transaction rollback to 1.1.0.0 and hot daemon sync after failed migration, got {after_rb_doc}",
        )
        cp_cget_after_rb = _run_yscb_subproc(host_dir, ["config", "get", "demo", "greeting", "--json"])
        check(
            json.loads(cp_cget_after_rb.stdout)["value"]["data"]["value"] == "hi",
            "Migration rollback within 60s coalesce window must preserve prior committed config/storage state",
        )

        with YscbClient.connect(HostPath(yscb_root)) as sdk_client:
            sdk_core_cold = sdk_client.call("core.status")
            check(
                sdk_core_cold.ok and not sdk_core_cold.executed_hot,
                f"Expected YscbClient.connect to dispatch COLD_ONLY core.status cold: {sdk_core_cold}",
            )
            sdk_info = sdk_client.call("demo.info", output_type=dict[str, str])
            check(
                sdk_info.ok
                and sdk_info.executed_hot
                and sdk_info.value is not None
                and sdk_info.value["version"] == "1.1.0.0"
                and sdk_info.value["msg"] == "en-msg",
                f"Expected shared background daemon to remain caller-neutral ('en-msg'), got {sdk_info}",
            )
            sdk_dyn = sdk_client.call("demo.reg_sp", output_type=bool)
            check(sdk_dyn.ok and sdk_dyn.value is True)

        standalone_hot_code = (
            "import json, sys\n"
            "from core.surface.sdk import HostPath\n"
            "from core.surface.sdk.advanced import YscbClient\n"
            "if 'core.surface.bootstrap' in sys.modules:\n"
            "    raise SystemExit(2)\n"
            "ws = HostPath(sys.argv[1])\n"
            "with YscbClient.connect(ws) as c:\n"
            "    hot_r = c.call('core.list')\n"
            "    cold_r = c.call('core.list', force_cold=True)\n"
            "sys.stdout.write(json.dumps({'hot_ok': hot_r.ok, 'hot_exec': hot_r.executed_hot, 'cold_ok': cold_r.ok, 'cold_code': cold_r.error.code.value if cold_r.error else ''}))\n"
        )
        cp_standalone_sdk = subprocess.run(
            [
                sys.executable,
                "-X",
                "utf8",
                "-B",
                "-W",
                "error::ResourceWarning",
                "-c",
                standalone_hot_code,
                str(yscb_root),
            ],
            cwd=str(host_dir),
            env=_build_sanitized_subproc_env(
                caller_mode="agent",
                extra_env={"PYTHONPATH": str(CORE_SRC_ROOT)},
            ),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15.0,
            check=False,
            creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
        )
        check(cp_standalone_sdk.returncode == 0, f"Standalone SDK subprocess failed: {cp_standalone_sdk.stderr}")
        st_sdk_doc = json.loads(cp_standalone_sdk.stdout)
        check(
            st_sdk_doc["hot_ok"] is True
            and st_sdk_doc["hot_exec"] is True
            and st_sdk_doc["cold_ok"] is False
            and st_sdk_doc["cold_code"] == ErrorCode.CONFIG_INVALID.value,
            f"Expected standalone SDK without bootstrap import to route hot RPC and return CONFIG_INVALID (never SECURITY_GATED) on cold core.*: {st_sdk_doc}",
        )

        cp_hot_spaces_before = _run_yscb_subproc(host_dir, ["fs", "spaces", "--owner", "demo", "--json"])
        hot_sp_list = json.loads(cp_hot_spaces_before.stdout)["value"]["data"]["spaces"]
        check(
            any(sp["space_id"] == "demo/dyn_docs" for sp in hot_sp_list),
            f"Expected online daemon to reflect demo/dyn_docs space: {hot_sp_list}",
        )

        cp_dreload = _run_yscb_subproc(host_dir, ["daemon", "reload", "--json"])
        check(cp_dreload.returncode == 0 and json.loads(cp_dreload.stdout)["value"]["data"]["reloaded"] is True)

        # Verify online daemon core restart via 'daemon reload core' safely exits and next call auto-spawns a fresh boot_id
        ep_json_path = yscb_root / ".cache" / "daemon" / "daemon.json"
        pre_ho_boot = str(json.loads(ep_json_path.read_text(encoding="utf-8"))["boot_id"])
        cp_dreload_core = _run_yscb_subproc(host_dir, ["daemon", "reload", "core", "--json"])
        check(
            cp_dreload_core.returncode == 0 and json.loads(cp_dreload_core.stdout)["value"]["data"]["restart_required"] is True,
            f"Expected daemon reload core to signal restart_required: {cp_dreload_core.stdout}",
        )
        stop_deadline = time.monotonic() + 8.0
        while time.monotonic() < stop_deadline:
            cp_st_mid = _run_yscb_subproc(host_dir, ["daemon", "status", "--json"])
            if cp_st_mid.returncode == 0 and json.loads(cp_st_mid.stdout)["value"]["data"].get("online") is False:
                break
            time.sleep(0.05)
        check(
            not ep_json_path.is_file(),
            f"Expected old daemon to exit cleanly and remove daemon.json after core reload",
        )
        cp_trigger = _run_yscb_subproc(host_dir, ["demo", "info", "--json"])
        check(cp_trigger.returncode == 0, f"Follow-up CLI call after core stop failed: {cp_trigger.stdout} {cp_trigger.stderr}")
        ho_deadline = time.monotonic() + 8.0
        post_ho_boot = ""
        while time.monotonic() < ho_deadline:
            cp_st_post = _run_yscb_subproc(host_dir, ["daemon", "status", "--json"])
            if cp_st_post.returncode == 0 and ep_json_path.is_file():
                post_data = json.loads(cp_st_post.stdout)["value"]["data"]
                if post_data.get("online") is True:
                    try:
                        cand_boot = str(json.loads(ep_json_path.read_text(encoding="utf-8"))["boot_id"])
                    except (OSError, ValueError, KeyError):
                        cand_boot = ""
                    if cand_boot and cand_boot != pre_ho_boot:
                        post_ho_boot = cand_boot
                        break
            time.sleep(0.05)
        check(
            bool(post_ho_boot) and post_ho_boot != pre_ho_boot,
            f"Expected next CLI call after core reload stop to auto-spawn a new boot_id (was {pre_ho_boot!r}, got {post_ho_boot!r})",
        )

        _ = _run_gated_cli_two_step(host_dir, ["remove", "demo"])
        cp_hot_spaces_after = _run_yscb_subproc(host_dir, ["fs", "spaces", "--owner", "demo", "--json"])
        hot_sp_after = json.loads(cp_hot_spaces_after.stdout)["value"]["data"]["spaces"]
        check(
            hot_sp_after == [],
            f"Expected online warm daemon SpaceRegistry to clear removed module dynamic spaces immediately, got {hot_sp_after}",
        )

        _ = _run_gated_cli_two_step(host_dir, ["install", "demo@1.1.0.0"])
        cp_hot_reinst = _run_yscb_subproc(host_dir, ["demo", "info", "--json"])
        reinst_doc = json.loads(cp_hot_reinst.stdout)
        check(
            reinst_doc["ok"] is True and reinst_doc["executed_hot"] is True and reinst_doc["value"]["version"] == "1.1.0.0",
            f"Expected freshly installed module to be immediately visible on warm daemon without --cold: {reinst_doc}",
        )

        with YscbClient.connect(HostPath(yscb_root)) as cold_sp_client:
            cold_dyn_out = cold_sp_client.call("demo.reg_sp", output_type=bool, force_cold=True)
            check(
                cold_dyn_out.ok and not cold_dyn_out.executed_hot and cold_dyn_out.value is True,
                f"Expected cold SDK demo.reg_sp to succeed: {cold_dyn_out}",
            )
        cp_hot_spaces_notified = _run_yscb_subproc(host_dir, ["fs", "spaces", "--owner", "demo", "--json"])
        notified_doc = json.loads(cp_hot_spaces_notified.stdout)
        check(
            notified_doc["executed_hot"] is True
            and any(sp["space_id"] == "demo/dyn_docs" for sp in notified_doc["value"]["data"]["spaces"]),
            f"Expected cold dynamic space mutation to immediately notify online warm daemon via RPC: {notified_doc}",
        )
        cold_clr_k = WorkspaceKernelFactory.create(HostPath(host_dir), HostPath(yscb_root), force_cold=True)
        try:
            check(cold_clr_k.clear_dynamic_spaces(ModuleId("demo")) == 1)
        finally:
            cold_clr_k.close()
        cp_hot_spaces_cleared = _run_yscb_subproc(host_dir, ["fs", "spaces", "--owner", "demo", "--json"])
        cleared_doc = json.loads(cp_hot_spaces_cleared.stdout)
        check(
            cleared_doc["executed_hot"] is True and cleared_doc["value"]["data"]["spaces"] == [],
            f"Expected cold clear_dynamic_spaces to immediately notify online warm daemon via RPC: {cleared_doc}",
        )
    finally:
        try:
            _ = _run_yscb_subproc(host_dir, ["daemon", "stop", "--force", "--json"])
        except OSError:
            pass
        stop_daemon_cleanly(HostPath(yscb_root))

    host_hp = HostPath(host_dir)
    root_hp = HostPath(yscb_root)
    rogue_mod = InMemoryModule("rogue")

    def _rogue_hijack(ctx: TaskContext) -> bool:
        sp = SpaceSpec(space_id=SpaceId("demo", "hijacked"), entries=(SemanticUri("project", ""),), include=("*.py",))
        out = ctx.call(
            "core.space.set_dynamic",
            SetDynamicSpaceInput(owner=ModuleId("demo"), name="hijacked", spec=sp),
            output_type=bool,
        )
        if not out.ok and out.error is not None:
            raise YscbError(out.error.code, out.error.message)
        return bool(out.value)

    def _rogue_own(ctx: TaskContext) -> int:
        sp = SpaceSpec(space_id=SpaceId("rogue", "temp_sp"), entries=(SemanticUri("project", ""),), include=("*.py",))
        out_set = ctx.call(
            "core.space.set_dynamic",
            SetDynamicSpaceInput(owner=ModuleId("rogue"), name="temp_sp", spec=sp),
            output_type=bool,
        )
        check(out_set.ok and out_set.value is True)
        scan_out = ctx.call(
            "core.space.scan",
            SpaceScanInput(space_id="rogue/temp_sp", force=False),
            output_type=tuple[SpaceDiffBatch, ...],
        )
        check(scan_out.ok and scan_out.value is not None and len(scan_out.value) == 1 and str(scan_out.value[0].space_id) == "rogue/temp_sp")
        out_clr = ctx.call(
            "core.space.clear_dynamic",
            ClearDynamicSpaceInput(owner=ModuleId("rogue"), name="temp_sp"),
            output_type=int,
        )
        check(out_clr.ok)
        return int(out_clr.value or 0)

    rogue_mod.add_task("hijack", _rogue_hijack)
    rogue_mod.add_task("own_space", _rogue_own)

    foreign_host_hp, foreign_root_hp = _init_minimal_workspace(e2e_root / "foreign_ws")
    spoof_demo = InMemoryModule("demo")

    def _spoof_cross_ws(ctx: TaskContext) -> bool:
        sp = SpaceSpec(space_id=SpaceId("demo", "spoofed"), entries=(SemanticUri("project", ""),), include=("*.py",))
        out = ctx.call(
            "core.space.set_dynamic",
            SetDynamicSpaceInput(owner=ModuleId("demo"), name="spoofed", spec=sp),
            output_type=bool,
            target_workspace=root_hp,
            routing_policy=None,
        )
        if not out.ok and out.error is not None:
            raise YscbError(out.error.code, out.error.message)
        return bool(out.value)

    spoof_demo.add_task("cross_hijack", _spoof_cross_ws)

    def _call_peer_info(ctx: TaskContext) -> dict[str, str]:
        out = ctx.call(
            "demo.info",
            {},
            output_type=dict[str, str],
            target_workspace=root_hp,
            routing_policy=None,
        )
        if not out.ok or out.value is None:
            raise RuntimeError(f"Cross-workspace cold discovery failed: {out.error}")
        return out.value

    spoof_demo.add_task("peer_info", _call_peer_info)

    kernel = WorkspaceKernelFactory.create(host_hp, root_hp, force_cold=True, extra_modules=(rogue_mod,))
    try:
        top_out = kernel.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("core.space.set_dynamic"),
                raw_input={
                    "owner": "demo",
                    "name": "top_hijack",
                    "spec": {
                        "space_id": "demo/top_hijack",
                        "entries": ["project://"],
                        "include": ["*.py"],
                        "exclude": [],
                        "presets": [],
                        "compose": [],
                        "watch": False,
                        "hash_policy": "adaptive",
                        "description": "",
                    },
                },
                workspace_root=root_hp,
                caller_cwd=host_hp,
            )
        )
        check(
            not top_out.ok and top_out.error is not None and top_out.error.code == ErrorCode.ACCESS_DENIED,
            f"Top-level unauthenticated dynamic space mutation must fail with ACCESS_DENIED: {top_out}",
        )

        hijack_out = kernel.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("rogue.hijack"),
                raw_input={},
                workspace_root=root_hp,
                caller_cwd=host_hp,
            )
        )
        check(
            not hijack_out.ok and hijack_out.error is not None and hijack_out.error.code == ErrorCode.ACCESS_DENIED,
            f"Expected ACCESS_DENIED on cross-module dynamic space hijack, got {hijack_out}",
        )

        own_out = kernel.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("rogue.own_space"),
                raw_input={},
                workspace_root=root_hp,
                caller_cwd=host_hp,
            )
        )
        check(own_out.ok and own_out.value == 1, f"Expected rogue module to manage & scan its own dynamic space: {own_out}")

        try:
            _ = kernel.set_dynamic_space(
                ModuleId("rogue"),
                "steal_victim",
                SpaceSpec(
                    space_id=SpaceId("rogue", "steal_victim"),
                    entries=(SemanticUri("storage.local", "demo"),),
                ),
            )
        except YscbError as exc_steal:
            check(exc_steal.detail.code == ErrorCode.ACCESS_DENIED, f"Expected ACCESS_DENIED on cross-module storage.local entry, got {exc_steal}")
        else:
            raise AssertionError("Non-core module must not reference foreign storage.local:// in SpaceSpec.entries")

        try:
            _ = kernel.set_dynamic_space(
                ModuleId("rogue"),
                "readonly",
                SpaceSpec(
                    space_id=SpaceId("rogue", "readonly"),
                    entries=(SemanticUri("config", "rogue"),),
                ),
            )
        except YscbError as exc_ro_cfg:
            check(exc_ro_cfg.detail.code == ErrorCode.ACCESS_DENIED, f"Expected ACCESS_DENIED locking config:// in non-core readonly space: {exc_ro_cfg}")
        else:
            raise AssertionError("Non-core readonly space must not lock config://")

        try:
            _ = kernel.set_dynamic_space(
                ModuleId("rogue"),
                "mismatch_name",
                SpaceSpec(
                    space_id=SpaceId("rogue", "other_name"),
                    entries=(SemanticUri("project", ""),),
                ),
            )
        except YscbError as exc_mm:
            check(exc_mm.detail.code == ErrorCode.CONFIG_INVALID, f"Expected CONFIG_INVALID on space_id mismatch, got {exc_mm}")
        else:
            raise AssertionError("Expected YscbError(CONFIG_INVALID) on dynamic space_id mismatch")

        reg_demo_out = kernel.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("demo.reg_sp"),
                raw_input={},
                workspace_root=root_hp,
                caller_cwd=host_hp,
            )
        )
        check(reg_demo_out.ok and reg_demo_out.value is True)
        check(any(str(s.space_id) == "demo/dyn_docs" for s in kernel.space_registry.list_spaces(owner="demo")))
        check(kernel.clear_dynamic_spaces(ModuleId("demo")) == 1)
        check(kernel.space_registry.list_spaces(owner="demo") == ())
    finally:
        kernel.close()

    foreign_kernel = WorkspaceKernelFactory.create(
        foreign_host_hp,
        foreign_root_hp,
        force_cold=True,
        extra_modules=(spoof_demo,),
    )
    try:
        peer_info_out = foreign_kernel.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("demo.peer_info"),
                raw_input={},
                workspace_root=foreign_root_hp,
                caller_cwd=foreign_host_hp,
            )
        )
        check(
            peer_info_out.ok and isinstance(peer_info_out.value, dict) and peer_info_out.value.get("version") == "1.1.0.0",
            f"Expected cold peer workspace discovery and child kernel execution to succeed, got {peer_info_out}",
        )

        cross_ws_out = foreign_kernel.dispatcher.invoke(
            InvokeRequest(
                task_id=TaskId("demo.cross_hijack"),
                raw_input={},
                workspace_root=foreign_root_hp,
                caller_cwd=foreign_host_hp,
            )
        )
        check(
            not cross_ws_out.ok and cross_ws_out.error is not None and cross_ws_out.error.code == ErrorCode.ACCESS_DENIED,
            f"Expected exact ACCESS_DENIED on cross-workspace dynamic space hijack, got {cross_ws_out}",
        )
    finally:
        foreign_kernel.close()

    outside_file = e2e_root / "outside_unmanaged.txt"
    outside_file.write_text("outside", encoding="utf-8")
    cp_lock_out = _run_yscb_subproc(host_dir, ["file-lock", "lock", str(outside_file), "--json", "--cold"])
    check(
        cp_lock_out.returncode == 4
        and json.loads(cp_lock_out.stdout)["error"]["code"] == ErrorCode.ACCESS_DENIED.value,
        f"file-lock lock outside workspace must fail with ACCESS_DENIED: {cp_lock_out.stdout}",
    )

    sym_supported = True
    sym_target = host_dir / "real_doc.py"
    sym_target.write_text("x = 1\n", encoding="utf-8")
    sym_link = host_dir / "sym_doc.py"
    try:
        os.symlink(sym_target, sym_link)
    except OSError:
        sym_supported = False
    if sym_supported:
        try:
            cp_match_sym = _run_yscb_subproc(host_dir, ["fs", "match", "core/workspace", str(sym_link), "--json", "--cold"])
            check(cp_match_sym.returncode == 0, f"fs match symlink failed: {cp_match_sym.stderr}")
            match_doc = json.loads(cp_match_sym.stdout)["value"]["data"]
            check(
                match_doc["matched"] is False and match_doc["reason"] == "symlink_rejected",
                f"Expected fs match symlink_rejected, got {match_doc}",
            )
            cp_uri_sym = _run_yscb_subproc(host_dir, ["uri", "to-uri", str(sym_link), "--json", "--cold"])
            check(
                cp_uri_sym.returncode == 4
                and json.loads(cp_uri_sym.stdout)["error"]["code"] == ErrorCode.SECURITY_GATED.value,
                f"Expected SECURITY_GATED on uri to-uri symlink, got {cp_uri_sym.stdout}",
            )
        finally:
            sym_link.unlink(missing_ok=True)

    dep_app_dir = prov_dir / "app"
    dep_app_dir.mkdir(parents=True, exist_ok=True)
    app_zip = dep_app_dir / "1.0.0.0.zip"
    with zipfile.ZipFile(app_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "manifest.json",
            json.dumps({"id": "app", "version": "1.0.0.0", "description": "Dependent app", "dependencies": {"demo": ">=1.1.0.0"}}),
        )
        zf.writestr("module_entry.py", "from core.surface.sdk import Module\nclass AppMod(Module):\n    id = 'app'\n    description = 'app'\ndef create_module():\n    return AppMod().to_yscb_module()\n")
    app_sha = hashlib.sha256(app_zip.read_bytes()).hexdigest()
    (dep_app_dir / "index.json").write_text(
        json.dumps(
            {
                "module_id": "app",
                "versions": ["1.0.0.0"],
                "releases": {
                    "1.0.0.0": {"version": "1.0.0.0", "status": "active", "yanked": False, "sha256": app_sha, "filename": "1.0.0.0.zip"}
                },
            }
        ),
        encoding="utf-8",
    )
    _ = _run_gated_cli_two_step(host_dir, ["install", "app@1.0.0.0", "--cold"])
    cp_help_no_empty_app = _run_yscb_subproc(host_dir, ["--help"])
    check(
        cp_help_no_empty_app.returncode == 0
        and "demo" in cp_help_no_empty_app.stdout
        and "  app " not in cp_help_no_empty_app.stdout,
        f"Non-CLI module 'app' must not register an empty top-level command group in --help: {cp_help_no_empty_app.stdout}",
    )
    with YscbClient(HostPath(yscb_root)) as cold_sdk:
        cold_core_stat = cold_sdk.call("core.status", force_cold=True)
        check(cold_core_stat.ok and not cold_core_stat.executed_hot, f"Cold YscbClient core.status failed: {cold_core_stat}")
        cold_sdk_info = cold_sdk.call("demo.info", output_type=dict[str, str], force_cold=True)
        check(
            cold_sdk_info.ok
            and not cold_sdk_info.executed_hot
            and cold_sdk_info.value is not None
            and cold_sdk_info.value.get("version") == "1.1.0.0"
            and cold_sdk_info.value.get("msg") == "en-msg",
            f"Cold YscbClient on installed disk module must succeed with workspace services: {cold_sdk_info}",
        )
        cold_sdk_dyn = cold_sdk.call("demo.reg_sp", output_type=bool, force_cold=True)
        check(cold_sdk_dyn.ok and cold_sdk_dyn.value is True, f"Cold YscbClient nested core.space.set_dynamic failed: {cold_sdk_dyn}")
    cp_rm_blocked1 = _run_yscb_subproc(host_dir, ["remove", "demo", "--cold", "--json"])
    tok_rm_blocked = str(json.loads(cp_rm_blocked1.stdout)["error"]["message"]).split("--approve=", 1)[1].split()[0].strip("().")
    cp_rm_blocked2 = _run_yscb_subproc(host_dir, ["remove", "demo", f"--approve={tok_rm_blocked}", "--cold", "--json"])
    check(
        cp_rm_blocked2.returncode != 0
        and json.loads(cp_rm_blocked2.stdout)["error"]["code"] == ErrorCode.DEPENDENCY_CONFLICT.value,
        f"Expected DEPENDENCY_CONFLICT removing demo while app depends on it: {cp_rm_blocked2.stdout}",
    )
    cp_sp_preserved = _run_yscb_subproc(host_dir, ["fs", "spaces", "--owner", "demo", "--json", "--cold"])
    preserved_sp = json.loads(cp_sp_preserved.stdout)["value"]["data"]["spaces"]
    check(
        any(sp["space_id"] == "demo/dyn_docs" for sp in preserved_sp),
        f"Rejected remove must preserve demo dynamic spaces in state.db, got {preserved_sp}",
    )
    _ = _run_gated_cli_two_step(host_dir, ["remove", "app", "--cold"])

    _ = _run_gated_cli_two_step(host_dir, ["remove", "demo", "--cold"])
    cp_spaces_after_rm = _run_yscb_subproc(host_dir, ["fs", "spaces", "--owner", "demo", "--json", "--cold"])
    check(cp_spaces_after_rm.returncode == 0)
    rem_spaces = json.loads(cp_spaces_after_rm.stdout)["value"]["data"]["spaces"]
    check(rem_spaces == [], f"Expected demo dynamic spaces cleared on remove, got {rem_spaces}")

    rb_in = _MockTtyInput(lines=("CONFIRM\n",), is_tty=True)
    rb_out = _MockTtyOutput(is_tty=True)
    rb_err = _MockTtyOutput(is_tty=True)
    rc_manual_rb = cli_main(
        ["rollback", "--json", "--cold"],
        host_dir=host_hp,
        yscb_root=root_hp,
        env={"_YSCB_TEST_SANDBOX": "1"},
        stdin_stream=rb_in,
        stdout_stream=rb_out,
        stderr_stream=rb_err,
        install_signal_guard=False,
    )
    check(rc_manual_rb == 0, f"Expected CRITICAL rollback to succeed under HUMAN_TTY CONFIRM, got {rc_manual_rb}")
    check("[CRITICAL WARNING]" in rb_err.getvalue(), "Expected CRITICAL prompt on stderr during rollback --json")



class TestSurfaceCliE2ELauncher(_OrphanAwareE2EFixture):
    """Core CLI launcher full lifecycle and negative gate E2E checks."""

    @e2e_test
    @test_timeout(240_000)
    def test_yscb_e2e_lifecycle(self) -> None:
        _verify_yscb_e2e_lifecycle(self.temp_dir)

    @e2e_test
    @test_timeout(120_000)
    def test_launcher_negative_gates_and_auto_restore_json_purity(self) -> None:
        e2e_root = self.temp_dir / "e2e_neg"
        prov_dir = e2e_root / "prov"
        host_dir = e2e_root / "ws"
        host_dir.mkdir(parents=True, exist_ok=True)
        _ = _package_core_release_zip(prov_dir, "2.0.0.1", status="active")
        _package_demo_module_zip(prov_dir, "1.0.0.0")

        with self.subTest("init_and_nonhuman_mutation_gate"):
            cp_init = _run_yscb_subproc(host_dir, ["init", f"--provider={prov_dir}"])
            check(cp_init.returncode == 0, f"init failed: {cp_init.stderr}")
            cp_fix_blocked = _run_yscb_subproc(host_dir, ["init", "--fix", "--json"])
            check(
                cp_fix_blocked.returncode == 4
                and json.loads(cp_fix_blocked.stdout)["error"]["code"] == ErrorCode.SECURITY_GATED.value,
                f"Expected non-human init --fix blocked with rc=4: {cp_fix_blocked.stdout}",
            )

        with self.subTest("self_update_rejects_missing_main_ast"):
            bad_src = e2e_root / "bad_launcher.py"
            bad_bytes = b"def helper_only() -> int:\n    return 0\n"
            bad_src.write_bytes(bad_bytes)
            bad_sha = hashlib.sha256(bad_bytes).hexdigest()
            cp_bad_ast = _run_yscb_subproc(
                host_dir,
                ["self-update", "--allow-bootstrap-mutation", f"--url={bad_src}", f"--sha256={bad_sha}", "--json"],
            )
            check(
                cp_bad_ast.returncode == 1
                and json.loads(cp_bad_ast.stdout)["error"]["code"] == "package_integrity_error",
                f"Expected AST rejection for launcher missing main(): {cp_bad_ast.stdout}",
            )

        with self.subTest("auto_restore_on_drift_preserves_json_stdout_purity"):
            _ = _run_gated_cli_two_step(host_dir, ["install", "demo@1.0.0.0", "--cold"])
            yscb_root = host_dir / ".yscb"
            core_cfg_p = yscb_root / "config" / "core" / "config.project.json"
            core_cfg_doc = json.loads(core_cfg_p.read_text(encoding="utf-8"))
            core_cfg_doc["security"] = {"gated_allow_patterns": [r"^restore(?:\s+--offline)?$"]}
            core_cfg_p.write_text(json.dumps(core_cfg_doc, indent=2), encoding="utf-8")
            shutil.rmtree(yscb_root / ".modules" / "demo")
            stamp_p = yscb_root / ".cache" / "core" / "env_verify_stamp.json"
            if stamp_p.exists():
                stamp_p.unlink()
            cp_heal = _run_yscb_subproc(host_dir, ["demo", "info", "--json", "--cold"])
            check(cp_heal.returncode == 0, f"Drift auto-restore failed: out={cp_heal.stdout} err={cp_heal.stderr}")
            heal_doc = json.loads(cp_heal.stdout)
            check(
                heal_doc["ok"] is True and heal_doc["value"]["version"] == "1.0.0.0",
                f"Expected pure JSON stdout after drift auto-restore: {heal_doc}",
            )

        with self.subTest("bootstrap_protocol_version_mismatch_rc_2"):
            cli_init = host_dir / ".yscb" / ".modules" / "core" / "core" / "surface" / "cli" / "__init__.py"
            orig_cli_txt = cli_init.read_text(encoding="utf-8")
            try:
                patched_cli = orig_cli_txt.replace(
                    '"CORE_BOOTSTRAP_PROTOCOL_VERSION": ("core.surface.cli.main", "CORE_BOOTSTRAP_PROTOCOL_VERSION"),',
                    "",
                )
                patched_cli = patched_cli.replace('"CORE_BOOTSTRAP_PROTOCOL_VERSION",', "")
                cli_init.write_text(patched_cli + "\nCORE_BOOTSTRAP_PROTOCOL_VERSION = 999\n", encoding="utf-8")
                cp_proto = _run_yscb_subproc(host_dir, ["status", "--cold", "--json"])
                check(
                    cp_proto.returncode == 2
                    and json.loads(cp_proto.stdout)["error"]["code"] == ErrorCode.CONFIG_INVALID.value,
                    f"Expected protocol mismatch rc=2: rc={cp_proto.returncode} out={cp_proto.stdout}",
                )
            finally:
                cli_init.write_text(orig_cli_txt, encoding="utf-8")
