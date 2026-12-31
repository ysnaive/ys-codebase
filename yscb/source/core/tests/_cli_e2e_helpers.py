"""Shared CLI E2E helpers (isolated launcher loader, mock TTY streams, zip packagers, subprocess runners)."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from types import ModuleType
from typing import Optional
import zipfile

from core.surface.bootstrap import CoreSystemModule
from core.surface.cli import compile_tasks_index
from _paths import CORE_SRC_ROOT, LAUNCHER_2_0_PATH
from _unit_helpers import check, subprocess_creationflags

_LAUNCHER_MOD_CACHE: list[ModuleType] = []


def load_launcher_module() -> ModuleType:
    """Load yscb.py under an isolated private module name without mutating sys.modules['yscb']."""
    if _LAUNCHER_MOD_CACHE:
        return _LAUNCHER_MOD_CACHE[0]
    mod_name = "_yscb_launcher_e2e_isolated"
    spec = importlib.util.spec_from_file_location(mod_name, str(LAUNCHER_2_0_PATH), submodule_search_locations=[])
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load Core 2.0 launcher from {LAUNCHER_2_0_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.modules.pop(mod_name, None)
    _LAUNCHER_MOD_CACHE.append(mod)
    return mod


class _MockTtyInput:
    """Simulated TTY input stream asserting readline() is never invoked in non-human modes."""

    def __init__(self, lines: tuple[str, ...] = (), *, is_tty: bool = True, forbid_read: bool = False) -> None:
        self._lines = list(lines)
        self._is_tty = is_tty
        self._forbid_read = forbid_read
        self.read_calls = 0

    def isatty(self) -> bool:
        return self._is_tty

    def readline(self) -> str:
        self.read_calls += 1
        if self._forbid_read:
            raise AssertionError("Interactive readline() must never be called in AGENT/NON_TTY/CI mode!")
        return self._lines.pop(0) if self._lines else ""



class _MockTtyOutput:
    """In-memory output stream with configurable isatty()."""

    def __init__(self, *, is_tty: bool = True) -> None:
        self._buf = io.StringIO()
        self._is_tty = is_tty

    def isatty(self) -> bool:
        return self._is_tty

    def write(self, s: str) -> int:
        return self._buf.write(s)

    def flush(self) -> None:
        self._buf.flush()

    def getvalue(self) -> str:
        return self._buf.getvalue()



def _package_core_release_zip(provider_root: Path, version: str, *, status: str = "active") -> str:
    core_prov_dir = provider_root / "core"
    core_prov_dir.mkdir(parents=True, exist_ok=True)
    archive_name = f"{version}.zip"
    zip_path = core_prov_dir / archive_name
    core_idx_dict = compile_tasks_index(CoreSystemModule).to_json_dict()
    mf_dict = {
        "id": "core",
        "version": version,
        "description": "YS-Codebase Core Microkernel",
    }

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(mf_dict, indent=2))
        zf.writestr("tasks.index.json", json.dumps(core_idx_dict, indent=2))
        zf.writestr(
            "configurable/config.project.json.tmpl",
            json.dumps({"project_root": "./", "locale": ["zh", "en"], "idle_timeout_sec": 300.0}, indent=2),
        )
        src_core_pkg = CORE_SRC_ROOT / "core"
        for py_f in sorted(src_core_pkg.rglob("*.py")):
            if "__pycache__" in py_f.parts:
                continue
            rel = py_f.relative_to(CORE_SRC_ROOT).as_posix()
            zf.write(py_f, rel)

    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    (core_prov_dir / f"{archive_name}.sha256").write_text(f"{sha}  {archive_name}\n", encoding="utf-8")

    idx_path = core_prov_dir / "index.json"
    existing_idx = json.loads(idx_path.read_text(encoding="utf-8")) if idx_path.is_file() else {"module_id": "core", "versions": [], "releases": {}}
    if version not in existing_idx["versions"]:
        existing_idx["versions"].append(version)
    existing_idx["releases"][version] = {
        "version": version,
        "status": status,
        "urgency": "recommended",
        "yanked": False,
        "sha256": sha,
        "filename": archive_name,
        "summary": f"Core release {version}",
    }
    idx_path.write_text(json.dumps(existing_idx, indent=2), encoding="utf-8")
    return sha



def _package_demo_module_zip(
    provider_root: Path,
    version: str,
    *,
    fail_migration: bool = False,
) -> None:
    mod_prov_dir = provider_root / "demo"
    mod_prov_dir.mkdir(parents=True, exist_ok=True)
    archive_name = f"{version}.zip"
    zip_path = mod_prov_dir / archive_name

    mf_dict = {
        "id": "demo",
        "version": version,
        "description": f"Demo business module v{version}",
        "dependencies": {"core": ">=2.0.0"},
    }
    cfg_schema = {
        "type": "object",
        "properties": {
            "greeting": {"type": "string", "default": "hello"},
        },
        "additionalProperties": False,
    }
    core_contrib = {
        "locales": {
            "definition": "locales/definition.json",
            "en": "locales/en.json",
            "nouns-claude": "locales/nouns-claude.json",
        }
    }
    tasks_idx = {
        "schema_version": 2,
        "module_id": "demo",
        "module_aliases": ["dm"],
        "description": f"Demo business module v{version}",
        "tasks": [
            {
                "task_id": "demo.info",
                "command_path": ["info"],
                "aliases": [],
                "summary": "Inspect demo state",
                "usage_pros": [],
                "usage_cons": [],
                "exposure": "cli_and_sdk",
                "security_tier": "safe",
                "dispatch_mode": "hybrid",
                "interactive_tty": False,
                "args": [],
                "options": [],
                "subscriptions": [],
                "periodic": None,
                "custom_render": False,
                "custom_exit_code": False,
            },
            {
                "task_id": "demo.banner",
                "command_path": ["banner"],
                "aliases": [],
                "summary": "Render custom banner",
                "usage_pros": [],
                "usage_cons": [],
                "exposure": "cli_and_sdk",
                "security_tier": "safe",
                "dispatch_mode": "hybrid",
                "interactive_tty": False,
                "args": [],
                "options": [],
                "subscriptions": [],
                "periodic": None,
                "custom_render": True,
                "custom_exit_code": True,
            },
            {
                "task_id": "demo.reg_sp",
                "command_path": [],
                "aliases": [],
                "summary": "Register dynamic space",
                "usage_pros": [],
                "usage_cons": [],
                "exposure": "sdk_only",
                "security_tier": "safe",
                "dispatch_mode": "hybrid",
                "interactive_tty": False,
                "args": [],
                "options": [],
                "subscriptions": [],
                "periodic": None,
            },
            {
                "task_id": "demo.yscb_on_migrate",
                "command_path": [],
                "aliases": [],
                "summary": "",
                "usage_pros": [],
                "usage_cons": [],
                "exposure": "internal_trigger",
                "security_tier": "safe",
                "dispatch_mode": "hybrid",
                "interactive_tty": False,
                "args": [],
                "options": [],
                "subscriptions": [],
                "periodic": None,
            },
        ],
    }

    fail_flag_lit = "1" if fail_migration else "0"
    base_tpl = (
        "from dataclasses import dataclass\n"
        "from core.surface.sdk import ExitCodeProvider, HumanRenderable, MigrationRequest, Module, SemanticUri, SpaceId, SpaceSpec, TaskContext, on_migrate, task\n"
        "from core.surface.sdk.advanced import ModuleId\n\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class DemoBannerOut(HumanRenderable, ExitCodeProvider):\n"
        "    headline: str\n"
        "    status_code: int\n"
        "    def render_text(self) -> str:\n"
        "        return f'BANNER::{self.headline}'\n"
        "    def exit_code(self) -> int:\n"
        "        return self.status_code\n\n"
        "class DemoModule(Module):\n"
        "    id = 'demo'\n"
        "    aliases = ('dm',)\n"
        "    description = 'Demo module __VER__'\n\n"
        "    @task(cli='info', name='info', summary='Inspect demo state')\n"
        "    def info(self, ctx: TaskContext) -> dict[str, str]:\n"
        "        _ = self\n"
        "        uri = SemanticUri('storage.local', '@/mig.json')\n"
        "        mig = 'none'\n"
        "        if ctx.vfs.exists(uri):\n"
        "            doc = ctx.vfs.read_json(uri)\n"
        "            if isinstance(doc, dict):\n"
        "                mig = str(doc.get('from')) + '->' + str(doc.get('to'))\n"
        "        greet = ctx.locale.translate('demo.msg', caller_module=ModuleId('demo'))\n"
        "        return {'version': '__VER__', 'migrated': mig, 'msg': greet}\n\n"
        "    @task(cli='banner', name='banner', summary='Render custom banner')\n"
        "    def banner(self, ctx: TaskContext) -> DemoBannerOut:\n"
        "        _ = (self, ctx)\n"
        "        return DemoBannerOut(headline='v__VER__', status_code=9)\n\n"
        "    @task(name='reg_sp', summary='Register dynamic space')\n"
        "    def reg_sp(self, ctx: TaskContext) -> bool:\n"
        "        _ = self\n"
        "        sp = SpaceSpec(space_id=SpaceId('demo', 'dyn_docs'), entries=(SemanticUri('project', ''),), include=('*.py',))\n"
        "        out = ctx.call('core.space.set_dynamic', {'owner': 'demo', 'name': 'dyn_docs', 'spec': sp}, output_type=bool)\n"
        "        return bool(out.ok and out.value is True)\n\n"
        "    @on_migrate()\n"
        "    def handle_migrate(self, req: MigrationRequest, ctx: TaskContext) -> None:\n"
        "        _ = self\n"
        "        if '__FAIL__' == '1':\n"
        "            raise RuntimeError('SIMULATED_MIGRATION_CRASH')\n"
        "        uri = SemanticUri('storage.local', '@/mig.json')\n"
        "        ctx.vfs.write_json(uri, {'from': str(req.old_version), 'to': str(req.new_version)})\n\n"
        "def create_module():\n"
        "    return DemoModule().to_yscb_module()\n"
    )
    entry_code = base_tpl.replace("__VER__", version).replace("__FAIL__", fail_flag_lit)

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(mf_dict, indent=2))
        zf.writestr("config.schema.json", json.dumps(cfg_schema, indent=2))
        zf.writestr("contributes/core.json", json.dumps(core_contrib, indent=2))
        zf.writestr("locales/definition.json", json.dumps({"demo.msg": "baseline-en"}))
        zf.writestr("locales/en.json", json.dumps({"demo.msg": "en-msg"}))
        zf.writestr("locales/nouns-claude.json", json.dumps({"demo.msg": "claude-msg"}))
        zf.writestr("tasks.index.json", json.dumps(tasks_idx, indent=2))
        zf.writestr("module_entry.py", entry_code)
        zf.writestr("configurable/config.project.json.tmpl", json.dumps({"greeting": "hello"}, indent=2))

    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    idx_path = mod_prov_dir / "index.json"
    existing_idx = (
        json.loads(idx_path.read_text(encoding="utf-8"))
        if idx_path.is_file()
        else {"module_id": "demo", "versions": [], "releases": {}}
    )
    if version not in existing_idx["versions"]:
        existing_idx["versions"].append(version)
    existing_idx["releases"][version] = {
        "version": version,
        "status": "active",
        "urgency": "recommended",
        "yanked": False,
        "sha256": sha,
        "filename": archive_name,
        "summary": f"Demo release {version}",
    }
    idx_path.write_text(json.dumps(existing_idx, indent=2), encoding="utf-8")



def _build_sanitized_subproc_env(
    *,
    caller_mode: Optional[str] = "agent",
    extra_env: Optional[dict[str, str]] = None,
) -> dict[str, str]:
    env = dict(os.environ)
    ci_exact_keys = frozenset(
        {
            "CI",
            "GITHUB_ACTIONS",
            "GITLAB_CI",
            "TF_BUILD",
            "BUILDKITE",
            "CIRCLECI",
            "TRAVIS",
            "JENKINS_URL",
            "BITBUCKET_BUILD_NUMBER",
        }
    )
    for k in list(env.keys()):
        up_k = k.upper()
        if up_k in ci_exact_keys or up_k.startswith(
            (
                "ANTIGRAVITY_",
                "AGY_",
                "CLAUDECODE",
                "CLAUDE_CODE_",
                "CODEX_",
                "GEMINI_CLI",
                "CURSOR_",
                "WINDSURF_",
                "AIDER_",
                "OPENCODE",
                "YSCB_",
                "_YSCB_",
            )
        ):
            env.pop(k, None)
    env["YSCB_OFFLINE"] = "0"
    env["YSCB_NO_UPDATE_CHECK"] = "1"
    if caller_mode is not None:
        env["YSCB_CALLER_MODE"] = caller_mode
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if extra_env is not None:
        env.update(extra_env)
    return env



def _terminate_and_close_subproc(proc: subprocess.Popen[str]) -> None:
    try:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)
    except (OSError, subprocess.SubprocessError):
        pass
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass



def _readline_subproc_with_timeout(proc: subprocess.Popen[str], timeout_sec: float = 15.0) -> str:
    if proc.stdout is None:
        return ""
    out_box: list[str] = []
    err_box: list[BaseException] = []

    def _reader() -> None:
        try:
            if proc.stdout is not None:
                out_box.append(proc.stdout.readline())
        except BaseException as exc:
            err_box.append(exc)

    thr = threading.Thread(target=_reader, daemon=True)
    thr.start()
    thr.join(timeout=timeout_sec)
    if thr.is_alive():
        proc.kill()
        proc.wait(timeout=5.0)
        raise AssertionError(f"Timed out after {timeout_sec}s waiting for foreground daemon ready line")
    if err_box:
        raise err_box[0]
    return out_box[0] if out_box else ""



def _run_yscb_subproc(
    host_dir: Path,
    args: list[str],
    *,
    extra_env: Optional[dict[str, str]] = None,
    stdin_text: str = "",
    script_override: Optional[Path] = None,
) -> subprocess.CompletedProcess[str]:
    script_src = LAUNCHER_2_0_PATH
    if script_override is not None:
        exec_script = script_override
    else:
        local_script = host_dir / "yscb.py"
        if not local_script.is_file():
            shutil.copy2(script_src, local_script)
        exec_script = local_script

    env = _build_sanitized_subproc_env(caller_mode="agent", extra_env=extra_env)
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-B", "-W", "error::ResourceWarning", str(exec_script), *args],
        cwd=str(host_dir),
        env=env,
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
        check=False,
        creationflags=subprocess_creationflags(),
    )



def _run_gated_cli_two_step(host_dir: Path, cmd_args: list[str]) -> dict[str, object]:
    cp1 = _run_yscb_subproc(host_dir, [*cmd_args, "--json"])
    check(cp1.returncode == 4, f"Expected GATED exit 4 on step 1 for {cmd_args}, got {cp1.returncode}: {cp1.stderr}")
    doc1 = json.loads(cp1.stdout)
    msg = str(doc1["error"]["message"])
    tok = msg.split("--approve=", 1)[1].split()[0].strip("().")
    cp2 = _run_yscb_subproc(host_dir, [*cmd_args, f"--approve={tok}", "--json"])
    check(cp2.returncode == 0, f"Expected exit 0 on step 2 for {cmd_args}, got {cp2.returncode}: {cp2.stdout} / {cp2.stderr}")
    out_doc = json.loads(cp2.stdout)
    check(isinstance(out_doc, dict) and out_doc.get("ok") is True)
    return out_doc



def _run_gated_cli_two_step_expect_fail(
    host_dir: Path,
    cmd_args: list[str],
    *,
    expected_rc: int,
    expected_code: str,
) -> dict[str, object]:
    cp1 = _run_yscb_subproc(host_dir, [*cmd_args, "--json"])
    check(cp1.returncode == 4, f"Expected GATED exit 4 on step 1 for {cmd_args}, got {cp1.returncode}: {cp1.stderr}")
    doc1 = json.loads(cp1.stdout)
    msg = str(doc1["error"]["message"])
    tok = msg.split("--approve=", 1)[1].split()[0].strip("().")
    cp2 = _run_yscb_subproc(host_dir, [*cmd_args, f"--approve={tok}", "--json"])
    check(
        cp2.returncode == expected_rc,
        f"Expected exit {expected_rc} on step 2 for {cmd_args}, got {cp2.returncode}: {cp2.stdout} / {cp2.stderr}",
    )
    out_doc = json.loads(cp2.stdout)
    check(isinstance(out_doc, dict) and out_doc.get("ok") is False and out_doc["error"]["code"] == expected_code)
    return out_doc



def _pkg_simple_module_zip(
    prov_dir: Path,
    mod_id: str,
    version: str,
    entry_code: str,
    *,
    config_schema: Optional[dict[str, object]] = None,
    pip_dependencies: Optional[dict[str, str]] = None,
    venv_group: Optional[str] = None,
) -> None:
    mod_dir = prov_dir / mod_id
    mod_dir.mkdir(parents=True, exist_ok=True)
    zip_path = mod_dir / f"{version}.zip"
    mf_doc: dict[str, object] = {
        "schema_version": 2,
        "id": mod_id,
        "version": version,
        "description": f"Test module {mod_id} {version}",
        "entry": "module_entry.py",
        "dependencies": {},
        "pip_dependencies": pip_dependencies or {},
        "eager_warmup": False,
        "onboarding": [],
    }
    if venv_group is not None:
        mf_doc["venv_group"] = venv_group
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(mf_doc, indent=2))
        zf.writestr("module_entry.py", entry_code)
        if config_schema is not None:
            zf.writestr("config.schema.json", json.dumps(config_schema, indent=2))
    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    idx_path = mod_dir / "index.json"
    idx_doc = (
        json.loads(idx_path.read_text(encoding="utf-8"))
        if idx_path.is_file()
        else {"module_id": mod_id, "versions": [], "releases": {}}
    )
    if version not in idx_doc["versions"]:
        idx_doc["versions"].append(version)
    idx_doc["releases"][version] = {
        "version": version,
        "status": "active",
        "urgency": "recommended",
        "yanked": False,
        "sha256": sha,
        "filename": f"{version}.zip",
        "dependencies": {},
    }
    idx_path.write_text(json.dumps(idx_doc, indent=2), encoding="utf-8")

