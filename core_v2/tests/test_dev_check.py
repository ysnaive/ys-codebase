"""Targeted verification suite for Dev 2.0 universal static checker (dev check 2.0)."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Mapping, Optional, Sequence
import zipfile

from core.execution.runtime import (
    ClientRoutingPolicy,
    InvokeRequest,
    ModuleDescriptor,
    ProtectedModuleLoader,
    TaskOutcome,
)
from core.foundation import ErrorCode, HostPath, JsonObject, JsonValue, ModuleId, TaskId
from core.surface.bootstrap import WorkspaceKernel, WorkspaceKernelFactory
from tests import CORE_SRC_ROOT, CORE_V2_ROOT
from tests._harness import check

DEV_SRC_ROOT: Path = CORE_V2_ROOT / "source" / "dev"


def _init_workspace(tmp_root: Path) -> tuple[HostPath, HostPath]:
    host_dir = tmp_root / "ws"
    yscb_root = host_dir / "ys_codebase"
    (yscb_root / "config" / "core").mkdir(parents=True, exist_ok=True)
    (yscb_root / "config" / "dev").mkdir(parents=True, exist_ok=True)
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


def _write_lines(path: Path, lines: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _invoke_dev(
    kernel: WorkspaceKernel,
    yscb_hp: HostPath,
    caller_cwd: HostPath,
    task_id: str,
    raw_input: JsonObject,
    *,
    include_presentation: bool = True,
) -> TaskOutcome[JsonValue]:
    return kernel.dispatcher.invoke(
        InvokeRequest(
            task_id=TaskId(task_id),
            raw_input=raw_input,
            workspace_root=yscb_hp,
            caller_cwd=caller_cwd,
            routing_policy=ClientRoutingPolicy.FORCE_COLD,
            include_presentation=include_presentation,
        )
    )


def _extract_report(outcome: TaskOutcome[JsonValue], idx: int = 0) -> Mapping[str, JsonValue]:
    check(outcome.ok and isinstance(outcome.value, dict), f"Expected ok dict outcome, got {outcome}")
    reports = outcome.value["reports"] if isinstance(outcome.value, dict) else []
    check(isinstance(reports, list) and len(reports) > idx and isinstance(reports[idx], dict), f"Missing report[{idx}]: {outcome.value}")
    return reports[idx] if isinstance(reports, list) and isinstance(reports[idx], dict) else {}


def _extract_rule_ids(report: Mapping[str, JsonValue]) -> set[str]:
    raw_issues = report.get("issues", [])
    out: set[str] = set()
    if isinstance(raw_issues, list):
        for item in raw_issues:
            if isinstance(item, dict) and isinstance(item.get("rule_id"), str):
                out.add(str(item["rule_id"]))
    return out


def _seed_clean_module(
    src_root: Path,
    mod_id: str,
    *,
    deps: Optional[dict[str, str]] = None,
    pip_deps: Optional[dict[str, str]] = None,
) -> Path:
    mod_dir = src_root / mod_id
    mod_dir.mkdir(parents=True, exist_ok=True)
    _write_json(
        mod_dir / "manifest.json",
        {
            "schema_version": 2,
            "id": mod_id,
            "version": "0.1.0.0",
            "description": f"Sample module {mod_id}",
            "entry": "module_entry.py",
            "dependencies": deps if deps is not None else {"core": ">=2.0.0.0"},
            "optional": {},
            "pip_dependencies": pip_deps if pip_deps is not None else {},
        },
    )
    _write_lines(
        mod_dir / "module_entry.py",
        (
            "from __future__ import annotations",
            "from core.surface.sdk import Module, SecurityTier, TaskContext, task",
            "",
            "class SampleModule(Module):",
            f'    id = "{mod_id}"',
            '    description = "Clean sample"',
            "",
            '    @task(cli=("ping",), summary="Ping", security=SecurityTier.SAFE)',
            "    def ping(self, ctx: TaskContext) -> str:",
            "        _ = ctx",
            '        return "ok"',
        ),
    )
    return mod_dir


def test_dev_self_check_and_scaffold_pass() -> None:
    with tempfile.TemporaryDirectory(prefix="yscb_dev_s2_self_") as td:
        host_hp, yscb_hp = _init_workspace(Path(td))
        src_root = yscb_hp.path / "source"
        shutil.copytree(DEV_SRC_ROOT, src_root / "dev")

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
                self_out = _invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "dev"})
                self_rep = _extract_report(self_out)
                check(self_out.exit_code == 0 and self_rep.get("ok") is True, f"dev check dev must pass: {self_rep}")
                check(self_rep.get("contract_checked") is True, "Default dev check must verify contracts")
                check(self_rep.get("fail_count") == 0 and self_rep.get("warn_count") == 0, f"Unexpected issues on dev: {self_rep}")

                create_out = _invoke_dev(kernel, yscb_hp, host_hp, "dev.create", {"name": "fresh_mod"})
                check(create_out.ok, f"dev.create fresh_mod failed: {create_out.error}")
                fresh_out = _invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "fresh_mod"})
                fresh_rep = _extract_report(fresh_out)
                check(fresh_out.exit_code == 0 and fresh_rep.get("ok") is True, f"Fresh scaffold must pass dev check: {fresh_rep}")

                build_out = _invoke_dev(kernel, yscb_hp, host_hp, "dev.build", {"name": "dev"})
                check(build_out.ok and build_out.exit_code == 0, f"dev build dev failed: {build_out}")
                dev_zip = yscb_hp.path / ".build" / "dev" / "2.0.0.0.build.zip"
                with zipfile.ZipFile(dev_zip, "r") as zf:
                    names = set(zf.namelist())
                    check("config.schema.json" in names, "dev build must compile DevConfig config.schema.json")
                    check("tasks.index.json" in names, "dev build must include tasks.index.json")

                both_err = _invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "dev", "all": True})
                check(not both_err.ok and both_err.error is not None and both_err.error.code == ErrorCode.CODEC_VALIDATION_FAILED, "Mutually exclusive name/--all must fail")
                none_err = _invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {})
                check(not none_err.ok and none_err.error is not None and none_err.error.code == ErrorCode.CODEC_VALIDATION_FAILED, "Missing name and --all must fail")
                bad_id_err = _invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "Bad Name!"})
                check(not bad_id_err.ok and bad_id_err.error is not None and bad_id_err.error.code == ErrorCode.CODEC_VALIDATION_FAILED, "Invalid ModuleId must fail")
                missing_err = _invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "no_such_mod"})
                check(not missing_err.ok and missing_err.error is not None and missing_err.error.code == ErrorCode.BUSINESS_FAILURE, "Missing module directory must fail")
        finally:
            loader.cleanup_package(dev_art.package_key)


def test_universal_rules_manifest_import_quality_isolation() -> None:
    with tempfile.TemporaryDirectory(prefix="yscb_dev_s2_rules_") as td:
        host_hp, yscb_hp = _init_workspace(Path(td))
        src_root = yscb_hp.path / "source"
        shutil.copytree(DEV_SRC_ROOT, src_root / "dev")
        _seed_clean_module(src_root, "peer_mod")

        bad_mf = src_root / "bad_mf"
        bad_mf.mkdir(parents=True, exist_ok=True)
        _write_json(
            bad_mf / "manifest.json",
            {
                "schema_version": 1,
                "id": "wrong_id",
                "version": "1.0",
                "entry": "missing.py",
                "extra_key": True,
            },
        )
        _write_lines(bad_mf / "scripts" / "hook.dev.py", ("x = 1",))
        _write_json(bad_mf / "tasks.index.json", {})

        imp_bad = _seed_clean_module(src_root, "imp_bad", deps={"core": ">=2.0.0.0", "dep_ok": ">=1.0.0.0"})
        _write_lines(
            imp_bad / "bad_imports.py",
            (
                "from __future__ import annotations",
                "import pickle",
                "import core.foundation",
                "import peer_mod",
                "import unknown_third_party_xyz",
                "from yscb.dep_ok.sdk import helper",
                "from yscb.dep_ok.internal import secret",
                "from yscb.undeclared_dep.sdk import missing_dep",
                "USED = (pickle, core, peer_mod, unknown_third_party_xyz, helper, secret, missing_dep)",
            ),
        )

        tier1_ok = _seed_clean_module(src_root, "tier1_ok", pip_deps={"some-third-party": ">=1.0"})
        _write_lines(
            tier1_ok / "ext_use.py",
            (
                "from __future__ import annotations",
                "import some_third_party",
                "VAL = some_third_party",
            ),
        )

        qual_bad = _seed_clean_module(src_root, "qual_bad")
        _write_lines(
            qual_bad / "quality_cases.py",
            (
                "from __future__ import annotations",
                "from functools import lru_cache",
                "import json",
                "from pathlib import Path, PurePosixPath",
                "import os",
                "import subprocess",
                "import sys",
                "import threading",
                "from typing import Any",
                "type_ign_val = 1  # type" + ": ignore",
                "",
                "@lru_cache(maxsize=4)",
                "def dup_fn(items: list[str] = []) -> Any:",
                "    unused_var = 1",
                "    assert items is not None",
                "    print(unknown_sym_xyz)",
                "    _ = eval('1')",
                "    _ = os.getcwd()",
                "    _ = os.path.join('a', 'b')",
                "    _ = os.environ.get('_YSCB_HOST_DIR')",
                "    _ = open('x.txt')",
                "    _ = Path('x.txt')",
                "    _ = PurePosixPath('a/b')",
                "    _ = subprocess.PIPE",
                "    _ = threading.Lock()",
                "    sys.path.append('/tmp')",
                "    return items",
                "",
                "def dup_fn() -> int:",
                "    return 0",
            ),
        )
        _write_lines(qual_bad / "warn_esc.py", ("BAD_ESC = '\\d'",))
        _write_lines(qual_bad / "tests" / "test_ok.py", ("from pathlib import Path", "assert Path('.') is not None", "_ = open"))
        _write_lines(qual_bad / "tests" / "test_syntax.py", ("def broken(:",))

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
                mf_rep = _extract_report(_invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "bad_mf", "static_only": True}))
                mf_rules = _extract_rule_ids(mf_rep)
                check({"MANIFEST_INVALID", "LEGACY_HOOK_FILE", "STALE_CONTRACT_ARTIFACT"}.issubset(mf_rules), f"Missing A-class rules: {mf_rules}")

                imp_rep = _extract_report(_invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "imp_bad", "static_only": True}))
                imp_rules = _extract_rule_ids(imp_rep)
                expected_imp = {
                    "FORBIDDEN_PICKLE_IMPORT",
                    "FORBIDDEN_CORE_IMPORT",
                    "CROSS_MODULE_SOURCE_IMPORT",
                    "UNDECLARED_THIRD_PARTY_IMPORT",
                    "INVALID_YSCB_SDK_IMPORT",
                }
                check(expected_imp.issubset(imp_rules), f"Missing B-class rules: {expected_imp - imp_rules}")
                imp_issues = imp_rep.get("issues", [])
                dep_ok_sdk_msgs = [
                    it for it in (imp_issues if isinstance(imp_issues, list) else [])
                    if isinstance(it, dict) and "yscb.dep_ok.sdk" in str(it.get("message", ""))
                ]
                check(not dep_ok_sdk_msgs, f"Declared yscb.dep_ok.sdk must not be flagged: {dep_ok_sdk_msgs}")

                t1_rep = _extract_report(_invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "tier1_ok", "static_only": True}))
                check(t1_rep.get("ok") is True, f"Tier 1 declared pip module should pass static check: {t1_rep}")

                q_rep = _extract_report(_invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "qual_bad", "static_only": True}))
                q_rules = _extract_rule_ids(q_rep)
                expected_qd = {
                    "SYNTAX_ERROR",
                    "SYMTABLE_UNDEFINED",
                    "SYMTABLE_UNUSED_LOCAL",
                    "UNUSED_OR_DUPLICATE_IMPORT",
                    "DUPLICATE_DEF",
                    "MUTABLE_DEFAULT_ARG",
                    "FORBIDDEN_ANY",
                    "FORBIDDEN_TYPE_IGNORE",
                    "FORBIDDEN_ASSERT",
                    "FORBIDDEN_PRINT",
                    "FORBIDDEN_PROCESS_CACHE",
                    "FORBIDDEN_DYNAMIC_REFLECTION",
                    "FORBIDDEN_IMPLICIT_CWD",
                    "FORBIDDEN_SYS_PATH_MUTATION",
                    "FORBIDDEN_OS_ENVIRON",
                    "FORBIDDEN_RAW_OPEN",
                    "FORBIDDEN_OS_PATH",
                    "FORBIDDEN_HOST_PATHLIB",
                    "FORBIDDEN_SUBPROCESS",
                    "FORBIDDEN_THREADING_LOCK",
                }
                check(expected_qd.issubset(q_rules), f"Missing C/D rules: {expected_qd - q_rules}")
                raw_issues = q_rep.get("issues", [])
                test_ok_issues = [
                    it for it in (raw_issues if isinstance(raw_issues, list) else [])
                    if isinstance(it, dict) and it.get("file_path") == "tests/test_ok.py"
                ]
                check(not test_ok_issues, f"tests/test_ok.py must be exempt from B/C/D rules: {test_ok_issues}")
                test_syn_issues = [
                    it for it in (raw_issues if isinstance(raw_issues, list) else [])
                    if isinstance(it, dict) and it.get("file_path") == "tests/test_syntax.py" and it.get("rule_id") == "SYNTAX_ERROR"
                ]
                check(bool(test_syn_issues), "tests/test_syntax.py must still catch SYNTAX_ERROR")
        finally:
            loader.cleanup_package(dev_art.package_key)


def test_config_overrides_contracts_and_build_precheck() -> None:
    with tempfile.TemporaryDirectory(prefix="yscb_dev_s2_cfg_") as td:
        host_hp, yscb_hp = _init_workspace(Path(td))
        src_root = yscb_hp.path / "source"
        shutil.copytree(DEV_SRC_ROOT, src_root / "dev")

        io_mod = _seed_clean_module(src_root, "io_mod")
        _write_lines(io_mod / "allowed_io.py", ("from __future__ import annotations", "def read_one() -> object:", "    return open('a.txt')"))
        _write_lines(io_mod / "blocked_io.py", ("from __future__ import annotations", "def read_two() -> object:", "    return open('b.txt')"))

        no_mod_cls = _seed_clean_module(src_root, "no_mod_cls")
        _write_lines(no_mod_cls / "module_entry.py", ("from __future__ import annotations", "VALUE: int = 1"))

        dev_cfg_path = yscb_hp.path / "config" / "dev" / "config.project.json"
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
                static_ok = _invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "no_mod_cls", "static_only": True})
                check(static_ok.exit_code == 0, f"--static-only should pass no_mod_cls: {static_ok}")
                full_fail = _invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "no_mod_cls"})
                check(full_fail.exit_code == 1 and "CONTRACT_COMPILE_FAILED" in _extract_rule_ids(_extract_report(full_fail)), f"Full check must catch contract compile error: {full_fail}")
                rendered_txt = full_fail.rendered_text or ""
                check("contract=fail" in rendered_txt and "contract=ok" not in rendered_txt, f"Failed contract render_text mismatch: {rendered_txt}")

                prev_zip = yscb_hp.path / ".build" / "io_mod" / "prev.build.zip"
                prev_zip.parent.mkdir(parents=True, exist_ok=True)
                prev_zip.write_bytes(b"keep-prev")
                b_fail = _invoke_dev(kernel, yscb_hp, host_hp, "dev.build", {"name": "io_mod"})
                check(not b_fail.ok and b_fail.error is not None and b_fail.error.code == ErrorCode.BUSINESS_FAILURE, f"dev build must block failing module: {b_fail}")
                check(prev_zip.is_file(), "Pre-build check failure must preserve existing .build/<mod>/")

                b_bypass = _invoke_dev(kernel, yscb_hp, host_hp, "dev.build", {"name": "io_mod", "no_check": True})
                check(b_bypass.ok and b_bypass.exit_code == 0, f"dev build --no-check must bypass pre-check: {b_bypass}")

            _write_json(
                dev_cfg_path,
                {
                    "check": {
                        "rule_overrides": {"io_mod": {"FORBIDDEN_RAW_OPEN": ["allowed_io.py"]}},
                        "rule_severities": {"FORBIDDEN_RAW_OPEN": "WARN"},
                    }
                },
            )
            with closing(
                WorkspaceKernelFactory.create(
                    host_dir=host_hp,
                    yscb_root=yscb_hp,
                    force_cold=True,
                    extra_modules=(dev_art.instance,),
                )
            ) as kernel:
                warn_out = _invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "io_mod", "static_only": True})
                warn_rep = _extract_report(warn_out)
                check(warn_out.exit_code == 0 and warn_rep.get("warn_count") == 1 and warn_rep.get("fail_count") == 0, f"Expected 1 WARN on blocked_io.py only: {warn_rep}")
                strict_out = _invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "io_mod", "static_only": True, "strict": True})
                check(strict_out.exit_code == 1, "WARN must fail under --strict")

            _write_json(dev_cfg_path, {"check": {"rule_severities": {"FORBIDDEN_RAW_OPEN": "OFF"}}})
            with closing(
                WorkspaceKernelFactory.create(
                    host_dir=host_hp,
                    yscb_root=yscb_hp,
                    force_cold=True,
                    extra_modules=(dev_art.instance,),
                )
            ) as kernel:
                off_out = _invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "io_mod", "static_only": True})
                check(off_out.exit_code == 0 and _extract_report(off_out).get("issues") == [], f"OFF severity must silence rule: {off_out}")

            for bad_cfg in (
                {"check": {"rule_overrides": {"io_mod": {"UNKNOWN_RULE": ["a.py"]}}}},
                {"check": {"rule_overrides": {"io_mod": {"FORBIDDEN_RAW_OPEN": ["../escape.py"]}}}},
                {"check": {"rule_severities": {"FORBIDDEN_RAW_OPEN": "CRITICAL"}}},
                {"check": {"rule_overrides": {"locks": {"FORBIDDEN_RAW_OPEN": ["a.py"]}}}},
            ):
                _write_json(dev_cfg_path, bad_cfg)
                with closing(
                    WorkspaceKernelFactory.create(
                        host_dir=host_hp,
                        yscb_root=yscb_hp,
                        force_cold=True,
                        extra_modules=(dev_art.instance,),
                    )
                ) as kernel:
                    bad_out = _invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "io_mod", "static_only": True})
                    check(not bad_out.ok and bad_out.error is not None and bad_out.error.code == ErrorCode.CONFIG_INVALID, f"Expected CONFIG_INVALID for {bad_cfg}, got {bad_out}")
        finally:
            loader.cleanup_package(dev_art.package_key)


def test_glob_manifest_ast_parity_and_partial_all() -> None:
    with tempfile.TemporaryDirectory(prefix="yscb_dev_s2_edge_") as td:
        host_hp, yscb_hp = _init_workspace(Path(td))
        src_root = yscb_hp.path / "source"
        shutil.copytree(DEV_SRC_ROOT, src_root / "dev")

        good_adv = _seed_clean_module(
            src_root,
            "good_adv",
            pip_deps={"requests[socks]": ">= 2.0", "pkg_star": "*", "pkg_eq": "==*"},
        )
        _write_lines(
            good_adv / "clean_helpers.py",
            (
                "from __future__ import annotations",
                "import urllib",
                "import urllib.parse",
                "import urllib.request",
                "",
                "class Runner:",
                "    def eval(self) -> str:",
                "        _ = urllib",
                "        return urllib.parse.quote('a')",
                "",
                "    def exec(self) -> object:",
                "        return urllib.request",
                "",
                "def run_all(r: Runner) -> tuple[str, object]:",
                "    return (r.eval(), r.exec())",
            ),
        )

        omitted_defaults = _seed_clean_module(src_root, "omitted_defaults")
        _write_json(
            omitted_defaults / "manifest.json",
            {
                "id": "omitted_defaults",
                "version": "0.1.0.0",
                "description": "Omits optional schema_version and entry defaults",
            },
        )

        bad_entry_dir = _seed_clean_module(src_root, "bad_entry_mod")
        _write_json(
            bad_entry_dir / "manifest.json",
            {
                "schema_version": 2,
                "id": "bad_entry_mod",
                "version": "0.1.0.0",
                "description": "Invalid entry segment and non-UTF8 py",
                "entry": "bad:entry.py",
                "pip_dependencies": {"pkg\n": ">=1.0"},
                "venv_group": "grp\t",
            },
        )
        (bad_entry_dir / "non_utf8.py").write_bytes(b"\xff\xfe\x00\x80")

        dyn_bad = _seed_clean_module(src_root, "dyn_bad")
        _write_lines(
            dyn_bad / "bypass.py",
            (
                "from __future__ import annotations",
                "import builtins",
                "def leak(obj: object) -> tuple[object, object, object]:",
                "    return (builtins.__import__('json'), builtins.vars(obj), builtins.dir(obj))",
            ),
        )

        corrupt_dir = src_root / "corrupt_mf"
        corrupt_dir.mkdir(parents=True, exist_ok=True)
        (corrupt_dir / "manifest.json").write_text("{broken-json", encoding="utf-8")

        strict_mf = _seed_clean_module(src_root, "strict_mf")
        _write_json(
            strict_mf / "manifest.json",
            {
                "schema_version": 2,
                "id": "strict_mf",
                "version": "0.1.0.0",
                "description": "   ",
                "entry": "module_entry.py",
                "dependencies": {},
                "optional": {"dep_x": ">=1.0.0.0"},
                "pip_dependencies": {"pkg": "foo.whl"},
                "onboarding": [""],
                "release": {"type": "patch", "release_type": "minor", "urgency": "bogus"},
            },
        )

        nested_io = _seed_clean_module(src_root, "nested_io")
        _write_lines(nested_io / "allowed_io.py", ("from __future__ import annotations", "def f() -> object:", "    return open('a')"))
        _write_lines(nested_io / "other" / "allowed_io.py", ("from __future__ import annotations", "def f2() -> object:", "    return open('a2')"))
        _write_lines(nested_io / "sub" / "allowed_io.py", ("from __future__ import annotations", "def g() -> object:", "    return open('b')"))
        _write_lines(nested_io / "sub" / "deep" / "x.py", ("from __future__ import annotations", "def h() -> object:", "    return open('c')"))
        _write_json(
            yscb_hp.path / "config" / "dev" / "config.project.json",
            {
                "check": {
                    "rule_overrides": {
                        "nested_io": {"FORBIDDEN_RAW_OPEN": ["allowed_io.py", "sub/*.py"]},
                    }
                }
            },
        )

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
                adv_rep = _extract_report(_invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "good_adv", "static_only": True}))
                check(adv_rep.get("ok") is True, f"Valid extras/dotted imports/domain .eval()/.exec() must pass: {adv_rep}")

                om_rep = _extract_report(_invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "omitted_defaults", "static_only": True}))
                check(om_rep.get("ok") is True, f"Manifest omitting default schema_version/entry must pass: {om_rep}")

                be_rep = _extract_report(_invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "bad_entry_mod", "static_only": True}))
                be_rules = _extract_rule_ids(be_rep)
                check({"MANIFEST_INVALID", "SYNTAX_ERROR"}.issubset(be_rules), f"Bad entry/control chars and non-UTF8 must report issues without crashing: {be_rep}")
                be_msgs = " | ".join(
                    str(it.get("message", ""))
                    for it in (be_rep.get("issues", []) if isinstance(be_rep.get("issues"), list) else [])
                    if isinstance(it, dict)
                )
                for needle in ("entry", "pip_dependencies", "venv_group", "UTF-8"):
                    check(needle in be_msgs, f"bad_entry_mod missing expected diagnostic {needle!r}: {be_msgs}")

                dyn_rep = _extract_report(_invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "dyn_bad", "static_only": True}))
                dyn_issues = dyn_rep.get("issues", [])
                dyn_hits = [it for it in (dyn_issues if isinstance(dyn_issues, list) else []) if isinstance(it, dict) and it.get("rule_id") == "FORBIDDEN_DYNAMIC_REFLECTION"]
                check(len(dyn_hits) == 3, f"builtins.__import__/vars/dir must all trigger FORBIDDEN_DYNAMIC_REFLECTION: {dyn_hits}")

                corrupt_rep = _extract_report(_invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "corrupt_mf", "static_only": True}))
                check("MANIFEST_INVALID" in _extract_rule_ids(corrupt_rep), f"Corrupt JSON manifest must report MANIFEST_INVALID: {corrupt_rep}")

                smf_rep = _extract_report(_invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "strict_mf", "static_only": True}))
                smf_issues = smf_rep.get("issues", [])
                smf_msgs = " | ".join(str(it.get("message", "")) for it in (smf_issues if isinstance(smf_issues, list) else []) if isinstance(it, dict))
                for needle in ("description", "optional", "pip_dependencies", "onboarding", "release_type", "urgency"):
                    check(needle in smf_msgs, f"strict_mf missing expected validation for {needle!r}: {smf_msgs}")

                nio_rep = _extract_report(_invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"name": "nested_io", "static_only": True}))
                nio_files = {
                    str(it.get("file_path"))
                    for it in (nio_rep.get("issues", []) if isinstance(nio_rep.get("issues"), list) else [])
                    if isinstance(it, dict)
                }
                check(
                    nio_files == {"other/allowed_io.py", "sub/deep/x.py"},
                    f"Glob must not leak across directories: {nio_files}",
                )

                chk_all = _invoke_dev(kernel, yscb_hp, host_hp, "dev.check", {"all": True, "static_only": True})
                check(chk_all.ok and chk_all.exit_code == 1, f"dev check --all partial fail must exit 1: {chk_all}")
                bld_all = _invoke_dev(kernel, yscb_hp, host_hp, "dev.build", {"all": True})
                check(bld_all.ok and bld_all.exit_code == 1, f"dev build --all partial fail must exit 1: {bld_all}")
                check((yscb_hp.path / ".build" / "good_adv" / "0.1.0.0.build.zip").is_file(), "Clean module must still build during --all partial failure")
        finally:
            loader.cleanup_package(dev_art.package_key)


def run_suite() -> None:
    test_dev_self_check_and_scaffold_pass()
    test_universal_rules_manifest_import_quality_isolation()
    test_config_overrides_contracts_and_build_precheck()
    test_glob_manifest_ast_parity_and_partial_all()


if __name__ == "__main__":
    run_suite()
    sys.stdout.write("[PASS] test_dev_check (all Stage 2 dev check 2.0 universal rules/config/pre-build tests passed)\n")
    sys.exit(0)
