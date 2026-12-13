"""Targeted verification suite for Core 2.0 unified capability bridge and Dev 2.0 Stage 1."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

from core.execution.runtime import (
    ClientRoutingPolicy,
    InvokeRequest,
    ModuleDescriptor,
    ProtectedModuleLoader,
    TaskOutcome,
    resolve_vfs_access_policy,
)
from core.foundation import ErrorCode, HostPath, JsonObject, JsonValue, ModuleId, TaskId, YscbError
from core.metadata.config import ConfigStore
from core.metadata.contributes import ContributesSchemaBundle
from core.surface.bootstrap import WorkspaceKernel, WorkspaceKernelFactory
from tests import CORE_SRC_ROOT, CORE_V2_ROOT
from tests._harness import check

DEV_SRC_ROOT: Path = CORE_V2_ROOT / "source" / "dev"

_CONTRACTS_FIXTURE_ENTRY: str = (
    "from __future__ import annotations\n"
    "from dataclasses import dataclass\n"
    "from typing import Annotated\n"
    "from core.surface.sdk import ContribField, ExtensionPointSpec, MergeStrategy, Module, SecurityTier, TaskContext, task\n"
    "\n"
    "@dataclass(frozen=True, slots=True)\n"
    "class SampleConfig:\n"
    "    retries: int = 3\n"
    "\n"
    "@dataclass(frozen=True, slots=True)\n"
    "class HookContribution:\n"
    "    tags: Annotated[tuple[str, ...], ContribField(merge=MergeStrategy.EXTEND)] = ()\n"
    "\n"
    "class ContractsDemoModule(Module):\n"
    '    id = "contracts_demo"\n'
    '    description = "Demo module with config_type and extension_points"\n'
    "    config_type = SampleConfig\n"
    "    extension_points = (\n"
    "        ExtensionPointSpec(\n"
    '            name="hooks",\n'
    "            payload_type=HookContribution,\n"
    '            description="Demo hook point",\n'
    "        ),\n"
    "    )\n"
    "\n"
    '    @task(cli=("ping",), summary="Ping demo", security=SecurityTier.SAFE)\n'
    "    def ping(self, ctx: TaskContext) -> str:\n"
    "        _ = ctx\n"
    '        return "pong"\n'
)

_TIER1_LAZY_ENTRY: str = (
    "from __future__ import annotations\n"
    "from core.surface.sdk import Module, SecurityTier, TaskContext, task\n"
    "\n"
    "class Tier1LazyModule(Module):\n"
    '    id = "tier1_lazy"\n'
    '    description = "Tier 1 lazy import module"\n'
    "\n"
    '    @task(cli=("info",), summary="Show info", security=SecurityTier.SAFE)\n'
    "    def info(self, ctx: TaskContext) -> str:\n"
    "        _ = ctx\n"
    '        return "lazy-ok"\n'
)

_TIER1_EAGER_ENTRY: str = (
    "from __future__ import annotations\n"
    "import nonexistent_pkg_xyz_999\n"
    "from core.surface.sdk import Module\n"
    "\n"
    "class Tier1EagerModule(Module):\n"
    '    id = "tier1_eager"\n'
)


def _init_minimal_workspace(tmp_root: Path) -> tuple[HostPath, HostPath]:
    host_dir = tmp_root / "ws"
    yscb_root = host_dir / "ys_codebase"
    (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
    (yscb_root / ".modules" / "core").mkdir(parents=True, exist_ok=True)
    shutil.copy2(CORE_SRC_ROOT / "manifest.json", yscb_root / ".modules" / "core" / "manifest.json")
    host_cfg = {
        "yscb_root": "ys_codebase",
        "default_provider": str(yscb_root),
        "installed_modules": {
            "core": {
                "version": "2.0.0.0",
                "installed_at": "2026-12-13T00:00:00Z",
                "provider": str(yscb_root),
            },
        },
    }
    (host_dir / "yscb.config.json").write_text(json.dumps(host_cfg, indent=2), encoding="utf-8")
    (yscb_root / "config" / "core" / "config.project.json").write_text(
        json.dumps({"project_root": "./"}, indent=2),
        encoding="utf-8",
    )
    return (HostPath(str(host_dir)), HostPath(str(yscb_root)))


def _write_json(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _invoke_cold(
    kernel: WorkspaceKernel,
    yscb_hp: HostPath,
    caller_cwd: HostPath,
    task_id: str,
    raw_input: JsonObject,
    *,
    approval_scope: frozenset[TaskId] = frozenset(),
    include_presentation: bool = False,
) -> TaskOutcome[JsonValue]:
    return kernel.dispatcher.invoke(
        InvokeRequest(
            task_id=TaskId(task_id),
            raw_input=raw_input,
            workspace_root=yscb_hp,
            caller_cwd=caller_cwd,
            routing_policy=ClientRoutingPolicy.FORCE_COLD,
            approval_scope=approval_scope,
            include_presentation=include_presentation,
        )
    )


def _expect_yscb_error(fn_call: object, expected_code: ErrorCode) -> YscbError:
    if not callable(fn_call):
        raise AssertionError("fn_call must be callable")
    try:
        fn_call()
    except YscbError as exc:
        check(exc.detail.code == expected_code, f"Expected {expected_code}, got {exc.detail.code}: {exc.detail.message}")
        return exc
    raise AssertionError(f"Expected YscbError({expected_code}), but no error was raised")


def test_vfs_access_policy_config_driven() -> None:
    with tempfile.TemporaryDirectory(prefix="yscb_dev_s1_acl_") as td:
        host_hp, yscb_hp = _init_minimal_workspace(Path(td))
        store = ConfigStore(host_dir=host_hp, yscb_root=yscb_hp)
        default_pol = resolve_vfs_access_policy(store)
        check(
            default_pol.extra_writable_schemes.get(ModuleId("dev"))
            == frozenset({"module.source", "module.build", "module.release"}),
            "Default vfs_access must grant dev write access",
        )
        check(ModuleId("dev") in default_pol.readonly_tunnel_modules, "Default vfs_access must include dev tunnel")

        core_cfg_path = yscb_hp.path / "config" / "core" / "config.project.json"
        _write_json(
            core_cfg_path,
            {
                "project_root": "./",
                "vfs_access": {
                    "extra_writable_schemes": {"custom_tool": ["module.source", "module.build"]},
                    "readonly_tunnel_modules": ["custom_tool"],
                },
            },
        )
        store.reload()
        custom_pol = resolve_vfs_access_policy(store)
        check(ModuleId("dev") not in custom_pol.extra_writable_schemes, "Explicit override must revoke dev")
        check(
            custom_pol.extra_writable_schemes.get(ModuleId("custom_tool"))
            == frozenset({"module.source", "module.build"}),
            "Explicit override must grant custom_tool",
        )
        check(
            custom_pol.readonly_tunnel_modules == frozenset({ModuleId("custom_tool")}),
            "Explicit override must grant custom_tool readonly tunnel",
        )

        with closing(WorkspaceKernelFactory.create(host_dir=host_hp, yscb_root=yscb_hp, force_cold=True)) as kernel:
            dev_vfs = kernel.scoped_vfs_for_module(ModuleId("dev"))
            custom_vfs = kernel.scoped_vfs_for_module(ModuleId("custom_tool"))
            _expect_yscb_error(
                lambda: dev_vfs.write_text("module.source://blocked/test.txt", "no"),
                ErrorCode.ACCESS_DENIED,
            )
            custom_vfs.write_text("module.source://allowed/ok.txt", "yes")
            check(custom_vfs.read_text("module.source://allowed/ok.txt") == "yes", "custom_tool must write module.source://")

        for bad_vfs_cfg in (
            {"extra_writable_schemes": {"custom_tool": ["module"]}},
            {"extra_writable_schemes": {"custom_tool": ["yscb.venv"]}},
            {"extra_writable_schemes": {"custom_tool": ["module.sorce"]}},
            {"extra_writable_schemes": {"custom_tool": ["project"]}},
            {"extra_writable_schemes": {"core": ["module.source"]}},
            {"readonly_tunnel_modules": ["core"]},
            {"unknown_key": True},
        ):
            _write_json(core_cfg_path, {"project_root": "./", "vfs_access": bad_vfs_cfg})
            store.reload()
            _expect_yscb_error(lambda: resolve_vfs_access_policy(store), ErrorCode.CONFIG_INVALID)


def test_compile_contracts_core_schemas_and_tier1() -> None:
    with tempfile.TemporaryDirectory(prefix="yscb_dev_s1_cmp_") as td:
        host_hp, yscb_hp = _init_minimal_workspace(Path(td))
        src_root = yscb_hp.path / "source"
        (src_root / "core" / "core").mkdir(parents=True, exist_ok=True)
        shutil.copy2(CORE_SRC_ROOT / "manifest.json", src_root / "core" / "manifest.json")
        (src_root / "core" / "core" / "__init__.py").write_text('"""Core package entry stub."""\n', encoding="utf-8")

        demo_dir = src_root / "contracts_demo"
        demo_dir.mkdir(parents=True, exist_ok=True)
        _write_json(
            demo_dir / "manifest.json",
            {
                "schema_version": 2,
                "id": "contracts_demo",
                "version": "1.2.3.4",
                "description": "Demo contracts",
                "entry": "module_entry.py",
                "dependencies": {"core": ">=2.0.0.0"},
                "optional": {},
                "pip_dependencies": {},
            },
        )
        (demo_dir / "module_entry.py").write_text(_CONTRACTS_FIXTURE_ENTRY, encoding="utf-8")

        lazy_dir = src_root / "tier1_lazy"
        lazy_dir.mkdir(parents=True, exist_ok=True)
        _write_json(
            lazy_dir / "manifest.json",
            {
                "schema_version": 2,
                "id": "tier1_lazy",
                "version": "1.0.0.0",
                "description": "Tier 1 lazy",
                "entry": "module_entry.py",
                "dependencies": {"core": ">=2.0.0.0"},
                "optional": {},
                "pip_dependencies": {"nonexistent-pkg-xyz": ">=1.0.0"},
            },
        )
        (lazy_dir / "module_entry.py").write_text(_TIER1_LAZY_ENTRY, encoding="utf-8")

        eager_dir = src_root / "tier1_eager"
        eager_dir.mkdir(parents=True, exist_ok=True)
        _write_json(
            eager_dir / "manifest.json",
            {
                "schema_version": 2,
                "id": "tier1_eager",
                "version": "1.0.0.0",
                "description": "Tier 1 eager",
                "entry": "module_entry.py",
                "dependencies": {"core": ">=2.0.0.0"},
                "optional": {},
                "pip_dependencies": {"nonexistent-pkg-xyz": ">=1.0.0"},
            },
        )
        (eager_dir / "module_entry.py").write_text(_TIER1_EAGER_ENTRY, encoding="utf-8")

        installed_demo = yscb_hp.path / ".modules" / "contracts_demo"
        shutil.copytree(demo_dir, installed_demo)
        host_cfg_path = host_hp.path / "yscb.config.json"
        host_cfg = json.loads(host_cfg_path.read_text(encoding="utf-8"))
        host_cfg["installed_modules"]["contracts_demo"] = {
            "version": "1.2.3.4",
            "installed_at": "2026-12-13T00:00:00Z",
            "provider": str(yscb_hp),
        }
        _write_json(host_cfg_path, host_cfg)

        with closing(WorkspaceKernelFactory.create(host_dir=host_hp, yscb_root=yscb_hp, force_cold=True)) as kernel:
            kernel.ensure_installed_tasks_indices((ModuleId("contracts_demo"),))
            probed_schema_path = installed_demo / "contributes" / "_schema.json"
            check(probed_schema_path.is_file(), "Fallback probe must materialize contributes/_schema.json")
            probed_bundle = ContributesSchemaBundle.from_json(
                json.loads(probed_schema_path.read_text(encoding="utf-8"))
            )
            check(probed_bundle.target_module == ModuleId("contracts_demo"), "Probed _schema.json must round-trip")

            core_out = kernel.compile_module_source_contracts(ModuleId("core"), HostPath(str(src_root / "core")))
            check(core_out.compiled_with == "core_builtin", "core must compile via core_builtin")
            check(core_out.contributes_schema is not None, "core must emit builtin contributes_schema")
            core_bundle = ContributesSchemaBundle.from_json(core_out.contributes_schema or {})
            check(core_bundle.target_module == ModuleId("core"), "core contributes_schema must round-trip")

            demo_out = kernel.compile_module_source_contracts(ModuleId("contracts_demo"), HostPath(str(demo_dir)))
            check(demo_out.version == "1.2.3.4" and demo_out.tier == 0, "contracts_demo version/tier mismatch")
            check(demo_out.config_schema is not None, "contracts_demo must emit config_schema")
            check(demo_out.contributes_schema is not None, "contracts_demo must emit contributes_schema")
            demo_bundle = ContributesSchemaBundle.from_json(demo_out.contributes_schema or {})
            check(demo_bundle.target_module == ModuleId("contracts_demo"), "compiled contributes_schema must round-trip")

            lazy_out = kernel.compile_module_source_contracts(ModuleId("tier1_lazy"), HostPath(str(lazy_dir)))
            check(lazy_out.tier == 1 and lazy_out.compiled_with == "core_subprocess", "Tier 1 lazy must compile without .venv")
            check(not (yscb_hp.path / ".venv").exists(), "Tier 1 compile must never implicitly build .venv")

            err = _expect_yscb_error(
                lambda: kernel.compile_module_source_contracts(ModuleId("tier1_eager"), HostPath(str(eager_dir))),
                ErrorCode.ENV_BUILD_FAILED,
            )
            check(bool(err.detail.remediation), "Tier 1 missing .venv error must include remediation")


def test_dev_create_build_and_install_dogfood() -> None:
    with tempfile.TemporaryDirectory(prefix="yscb_dev_s1_e2e_") as td:
        tmp_root = Path(td)
        host_hp, yscb_hp = _init_minimal_workspace(tmp_root / "author")
        src_root = yscb_hp.path / "source"
        shutil.copytree(DEV_SRC_ROOT, src_root / "dev")
        (src_root / "core" / "core").mkdir(parents=True, exist_ok=True)
        shutil.copy2(CORE_SRC_ROOT / "manifest.json", src_root / "core" / "manifest.json")
        (src_root / "core" / "core" / "__init__.py").write_text('"""Core package entry stub."""\n', encoding="utf-8")

        loader = ProtectedModuleLoader(yscb_hp, modules_root=HostPath(str(src_root)))
        dev_art = loader.load_module_artifact(
            ModuleDescriptor(
                module_id=ModuleId("dev"),
                module_dir=HostPath(str(src_root / "dev")),
                entry_file="module_entry.py",
            )
        )
        try:
            with closing(
                WorkspaceKernelFactory.create(
                    host_dir=host_hp,
                    yscb_root=yscb_hp,
                    force_cold=True,
                    extra_modules=(dev_art.instance,),
                )
            ) as kernel:
                c_out = _invoke_cold(kernel, yscb_hp, host_hp, "dev.create", {"name": "alpha_mod", "desc": "Alpha demo"})
                check(c_out.ok, f"dev.create alpha_mod failed: {c_out.error}")
                alpha_dir = src_root / "alpha_mod"
                check((alpha_dir / "manifest.json").is_file(), "alpha_mod manifest.json missing")
                check((alpha_dir / "module_entry.py").is_file(), "alpha_mod module_entry.py missing")
                check((alpha_dir / "tests" / "__init__.py").is_file(), "alpha_mod tests/__init__.py missing")

                for bad_name, expected_ec in (
                    ("alpha_mod", ErrorCode.BUSINESS_FAILURE),
                    ("core", ErrorCode.BUSINESS_FAILURE),
                    ("Bad Name!", ErrorCode.CODEC_VALIDATION_FAILED),
                ):
                    bad_out = _invoke_cold(kernel, yscb_hp, host_hp, "dev.create", {"name": bad_name})
                    check(
                        not bad_out.ok and bad_out.error is not None and bad_out.error.code == expected_ec,
                        f"dev.create({bad_name}) expected {expected_ec}, got {bad_out.error}",
                    )

                first_build = _invoke_cold(kernel, yscb_hp, host_hp, "dev.build", {"name": "dev"})
                check(first_build.ok and isinstance(first_build.value, dict), f"dev.build dev failed: {first_build.error}")
                first_results = first_build.value["results"] if isinstance(first_build.value, dict) else []
                check(
                    isinstance(first_results, list) and len(first_results) == 1 and isinstance(first_results[0], dict),
                    "Expected 1 build record",
                )
                first_sha = (
                    str(first_results[0]["sha256"])
                    if isinstance(first_results, list) and isinstance(first_results[0], dict)
                    else ""
                )
                dev_zip = yscb_hp.path / ".build" / "dev" / "2.0.0.0.build.zip"
                check(dev_zip.is_file(), "dev build zip missing")
                check(not (src_root / "dev" / "tasks.index.json").exists(), "dev build must not pollute source/")
                with zipfile.ZipFile(dev_zip, "r") as zf:
                    infos = zf.infolist()
                    names = {zi.filename for zi in infos}
                    check("tasks.index.json" in names, "tasks.index.json missing in dev build zip")
                    check(".yscbignore" not in names, ".yscbignore must be excluded from build zip")
                    check(all(zi.create_system == 3 for zi in infos), "All ZipInfo.create_system must be 3")
                    check(all(zi.date_time == (2020, 1, 1, 0, 0, 0) for zi in infos), "Fixed ZipInfo timestamp required")

                second_build = _invoke_cold(kernel, yscb_hp, host_hp, "dev.build", {"name": "dev"})
                check(second_build.ok and isinstance(second_build.value, dict), "Second dev.build dev failed")
                second_results = second_build.value["results"] if isinstance(second_build.value, dict) else []
                second_sha = (
                    str(second_results[0]["sha256"])
                    if isinstance(second_results, list) and isinstance(second_results[0], dict)
                    else ""
                )
                check(second_sha == first_sha, "Deterministic zip SHA-256 mismatch")

                stale_marker = yscb_hp.path / ".build" / "alpha_mod" / "stale.zip"
                stale_marker.parent.mkdir(parents=True, exist_ok=True)
                stale_marker.write_bytes(b"stale")
                b_alpha_nc = _invoke_cold(kernel, yscb_hp, host_hp, "dev.build", {"name": "alpha_mod", "no_clean": True})
                check(b_alpha_nc.ok and stale_marker.is_file(), "--no-clean must keep stale files")
                b_alpha = _invoke_cold(kernel, yscb_hp, host_hp, "dev.build", {"name": "alpha_mod"})
                check(b_alpha.ok and not stale_marker.exists(), "Default build must clean stale files")
                alpha_zip = yscb_hp.path / ".build" / "alpha_mod" / "0.1.0.0.build.zip"
                with zipfile.ZipFile(alpha_zip, "r") as zf:
                    anames = set(zf.namelist())
                    check("tests/__init__.py" in anames, "dev build must preserve tests/ in @build.zip")
                    check("tasks.index.json" in anames, "alpha_mod zip must include tasks.index.json")

                b_core = _invoke_cold(kernel, yscb_hp, host_hp, "dev.build", {"name": "core"})
                check(b_core.ok, f"dev.build core failed: {b_core.error}")
                core_zip = yscb_hp.path / ".build" / "core" / "2.0.0.0.build.zip"
                with zipfile.ZipFile(core_zip, "r") as zf:
                    cnames = set(zf.namelist())
                    check("tasks.index.json" in cnames and "contributes/_schema.json" in cnames, "core zip contracts missing")
                    ContributesSchemaBundle.from_json(json.loads(zf.read("contributes/_schema.json").decode("utf-8")))

                broken_dir = src_root / "broken_mod"
                broken_dir.mkdir(parents=True, exist_ok=True)
                (broken_dir / "manifest.json").write_text("{not-json", encoding="utf-8")
                broken_prev = yscb_hp.path / ".build" / "broken_mod" / "prev.build.zip"
                broken_prev.parent.mkdir(parents=True, exist_ok=True)
                broken_prev.write_bytes(b"keep-me")
                b_all = _invoke_cold(kernel, yscb_hp, host_hp, "dev.build", {"all": True}, include_presentation=True)
                check(b_all.ok and b_all.exit_code == 1, f"dev.build --all partial fail must exit 1: {b_all}")
                check(broken_prev.is_file(), "Failed build must never wipe previous .build/<mod>/")
        finally:
            loader.cleanup_package(dev_art.package_key)

        dog_host, dog_yscb = _init_minimal_workspace(tmp_root / "dogfood")
        (dog_yscb.path / ".build" / "dev").mkdir(parents=True, exist_ok=True)
        shutil.copy2(dev_zip, dog_yscb.path / ".build" / "dev" / "2.0.0.0.build.zip")
        (dog_yscb.path / ".build" / "alpha_mod").mkdir(parents=True, exist_ok=True)
        shutil.copy2(alpha_zip, dog_yscb.path / ".build" / "alpha_mod" / "0.1.0.0.build.zip")

        with closing(WorkspaceKernelFactory.create(host_dir=dog_host, yscb_root=dog_yscb, force_cold=True)) as kernel:
            inst_out = _invoke_cold(
                kernel,
                dog_yscb,
                dog_host,
                "core.install",
                {"specs": ["dev@build", "alpha_mod@build"]},
                approval_scope=frozenset({TaskId("core.install")}),
            )
            check(inst_out.ok, f"core.install dev@build alpha_mod@build failed: {inst_out.error}")
            check((dog_yscb.path / ".modules" / "dev" / "tasks.index.json").is_file(), "Installed dev tasks.index.json missing")
            check(not (dog_yscb.path / ".modules" / "dev" / "configurable").exists(), "Installed dev configurable/ must be stripped")

        with closing(WorkspaceKernelFactory.create(host_dir=dog_host, yscb_root=dog_yscb, force_cold=True)) as kernel:
            st_out = _invoke_cold(kernel, dog_yscb, dog_host, "alpha_mod.status", {})
            check(st_out.ok and isinstance(st_out.value, dict) and st_out.value.get("ok") is True, f"alpha_mod.status failed: {st_out}")
            beta_out = _invoke_cold(kernel, dog_yscb, dog_host, "dev.create", {"name": "beta_mod"})
            check(beta_out.ok and (dog_yscb.path / "source" / "beta_mod" / "module_entry.py").is_file(), f"Installed dev.create failed: {beta_out}")


def run_suite() -> None:
    test_vfs_access_policy_config_driven()
    test_compile_contracts_core_schemas_and_tier1()
    test_dev_create_build_and_install_dogfood()


if __name__ == "__main__":
    run_suite()
    sys.stdout.write("[PASS] test_dev_build_create (all Stage 1 dev bridge/create/build/dogfood checks passed)\n")
    sys.exit(0)
