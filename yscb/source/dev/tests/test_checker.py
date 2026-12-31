"""Dev 2.0 universal static & contract checker (`dev check`) self-hosted tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence

from core.surface.sdk import ErrorCode, ProgressEvent

from dev.testing import (
    TestRequirement,
    WorkspaceTestFixture,
    assert_outcome_error,
    assert_outcome_ok,
    requires,
)
from yscb.dev.sdk import (
    DEV_CHECK_REF,
    CheckModuleInput,
    ModuleCheckReport,
)


def _write_lines(path: Path, lines: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _rule_ids(rep: ModuleCheckReport) -> set[str]:
    return {item.rule_id for item in rep.issues}


class TestDevChecker(WorkspaceTestFixture):
    """Verify all 47 universal `dev check` rules, config overrides, and edge cases."""

    def test_input_validation_and_missing_module(self) -> None:
        with self.client() as cli:
            assert_outcome_error(
                self,
                cli.call(DEV_CHECK_REF, CheckModuleInput(name="x", all=True)),
                ErrorCode.CODEC_VALIDATION_FAILED,
            )
            assert_outcome_error(
                self,
                cli.call(DEV_CHECK_REF, CheckModuleInput()),
                ErrorCode.CODEC_VALIDATION_FAILED,
            )
            assert_outcome_error(
                self,
                cli.call(DEV_CHECK_REF, CheckModuleInput(name="Bad Name!")),
                ErrorCode.CODEC_VALIDATION_FAILED,
            )
            assert_outcome_error(
                self,
                cli.call(DEV_CHECK_REF, CheckModuleInput(name="no_such_mod")),
                ErrorCode.BUSINESS_FAILURE,
            )

    def test_universal_rules_manifest_import_quality_isolation(self) -> None:
        src_root = self.sandbox.yscb_root / "source"
        self.create_mock_source_module("peer_mod")

        bad_mf = src_root / "bad_mf"
        bad_mf.mkdir(parents=True, exist_ok=True)
        (bad_mf / "manifest.json").write_text(
            json.dumps(
                {"schema_version": 1, "id": "wrong_id", "version": "1.0", "entry": "missing.py", "extra_key": True}
            ),
            encoding="utf-8",
        )
        _write_lines(bad_mf / "scripts" / "hook.dev.py", ("x = 1",))
        (bad_mf / "tasks.index.json").write_text("{}\n", encoding="utf-8")

        imp_bad = self.create_mock_source_module(
            "imp_bad",
            manifest_extra={"dependencies": {"core": ">=2.0.0.0", "dep_ok": ">=1.0.0.0"}},
        )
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

        tier1_ok = self.create_mock_source_module(
            "tier1_ok",
            manifest_extra={"pip_dependencies": {"some-third-party": ">=1.0"}},
        )
        _write_lines(
            tier1_ok / "ext_use.py",
            ("from __future__ import annotations", "import some_third_party", "VAL = some_third_party"),
        )

        qual_bad = self.create_mock_source_module("qual_bad")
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

        with self.client() as cli:
            mf_rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="bad_mf", static_only=True))).reports[0]
            self.assertTrue({"MANIFEST_INVALID", "LEGACY_HOOK_FILE", "STALE_CONTRACT_ARTIFACT"}.issubset(_rule_ids(mf_rep)))

            imp_rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="imp_bad", static_only=True))).reports[0]
            expected_imp = {
                "FORBIDDEN_PICKLE_IMPORT",
                "FORBIDDEN_CORE_IMPORT",
                "CROSS_MODULE_SOURCE_IMPORT",
                "UNDECLARED_THIRD_PARTY_IMPORT",
                "INVALID_YSCB_SDK_IMPORT",
            }
            self.assertTrue(expected_imp.issubset(_rule_ids(imp_rep)))
            self.assertFalse(any("yscb.dep_ok.sdk" in it.message for it in imp_rep.issues))

            t1_rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="tier1_ok", static_only=True))).reports[0]
            self.assertTrue(t1_rep.ok)

            q_rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="qual_bad", static_only=True))).reports[0]
            expected_qd = {
                "SYNTAX_ERROR", "SYMTABLE_UNDEFINED", "SYMTABLE_UNUSED_LOCAL", "UNUSED_OR_DUPLICATE_IMPORT",
                "DUPLICATE_DEF", "MUTABLE_DEFAULT_ARG", "FORBIDDEN_ANY", "FORBIDDEN_TYPE_IGNORE",
                "FORBIDDEN_ASSERT", "FORBIDDEN_PRINT", "FORBIDDEN_PROCESS_CACHE", "FORBIDDEN_DYNAMIC_REFLECTION",
                "FORBIDDEN_IMPLICIT_CWD", "FORBIDDEN_SYS_PATH_MUTATION", "FORBIDDEN_OS_ENVIRON",
                "FORBIDDEN_RAW_OPEN", "FORBIDDEN_OS_PATH", "FORBIDDEN_HOST_PATHLIB",
                "FORBIDDEN_SUBPROCESS", "FORBIDDEN_THREADING_LOCK",
            }
            self.assertTrue(expected_qd.issubset(_rule_ids(q_rep)))
            self.assertFalse(any(it.file_path == "tests/test_ok.py" for it in q_rep.issues))
            self.assertTrue(any(it.file_path == "tests/test_syntax.py" and it.rule_id == "SYNTAX_ERROR" for it in q_rep.issues))

    def test_file_placement_docs_and_test_base_class_rules(self) -> None:
        mod = self.create_mock_source_module("layout_bad")
        (mod / "config.project.json").write_text("{}\n", encoding="utf-8")
        (mod / "config.extra.json.tmpl").write_text("{}\n", encoding="utf-8")
        (mod / "configurable").mkdir(parents=True, exist_ok=True)
        (mod / "configurable" / "notes.txt").write_text("bad\n", encoding="utf-8")
        (mod / "configurable" / "config.project.json.tmpl").write_text("{broken-json", encoding="utf-8")
        (mod / "scratch.tmp").write_text("tmp", encoding="utf-8")
        (mod / "backup.bak").write_text("bak", encoding="utf-8")
        (mod / "docs").mkdir(parents=True, exist_ok=True)
        (mod / "docs" / "guide.md").write_text("See project://source/layout_bad/README.md\n", encoding="utf-8")
        _write_lines(
            mod / "tests" / "test_bad_bases.py",
            (
                "import unittest",
                "import unittest as ut",
                "from unittest import TestCase as RawTC",
                "from dev.testing import LogicalTestFixture",
                "",
                "class BadDirect(unittest.TestCase): pass",
                "class BadAlias(ut.TestCase): pass",
                "class BadFrom(RawTC): pass",
                "class GoodFixture(LogicalTestFixture): pass",
            ),
        )

        mod_clean = self.create_mock_source_module("layout_ok")
        (mod_clean / "configurable").mkdir(parents=True, exist_ok=True)
        (mod_clean / "configurable" / "config.project.json.tmpl").write_text("{}\n", encoding="utf-8")
        (mod_clean / "configurable" / "_format.json").write_text("{}\n", encoding="utf-8")
        (mod_clean / "docs").mkdir(parents=True, exist_ok=True)
        (mod_clean / "docs" / "guide.md").write_text("Use module://layout_ok/docs/guide.md\n", encoding="utf-8")
        (mod_clean / ".yscbignore").write_text("*.tmp\n", encoding="utf-8")
        (mod_clean / "ignored.tmp").write_text("ignored", encoding="utf-8")
        _write_lines(
            mod_clean / "tests" / "test_good.py",
            (
                "from dev.testing import LogicalTestFixture",
                "class CustomMid(LogicalTestFixture): pass",
                "class ChildTest(CustomMid): pass",
            ),
        )

        with self.client() as cli:
            bad_rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="layout_bad", static_only=True))).reports[0]
            self.assertFalse(bad_rep.ok)
            self.assertEqual(
                {
                    "SCATTERED_CONFIG_FILE",
                    "INVALID_CONFIGURABLE_FILE",
                    "LEFTOVER_TEMP_FILE",
                    "TEST_BASE_CLASS_VIOLATION",
                    "DOCS_PATH_POLLUTION",
                },
                _rule_ids(bad_rep),
            )
            tb_hits = [it for it in bad_rep.issues if it.rule_id == "TEST_BASE_CLASS_VIOLATION"]
            self.assertEqual(len(tb_hits), 3, f"Expected 3 direct unittest.TestCase violations: {tb_hits}")

            ok_rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="layout_ok", static_only=True))).reports[0]
            self.assertTrue(ok_rep.ok, f"Clean layout must pass: {ok_rep}")

    def test_self_sdk_import_allowed_in_both_forms(self) -> None:
        mod = self.create_mock_source_module("my-self-mod")
        _write_lines(mod / "sdk.py", ("from __future__ import annotations", "TOKEN: str = 'ok'"))
        _write_lines(
            mod / "use_self_sdk.py",
            (
                "from __future__ import annotations",
                "from yscb.my_self_mod import sdk as self_sdk",
                "from yscb.my_self_mod.sdk import TOKEN",
                "RESULT = (self_sdk, TOKEN)",
            ),
        )
        with self.client() as cli:
            rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="my-self-mod", static_only=True))).reports[0]
            self.assertTrue(rep.ok, f"Self SDK imports must pass: {rep}")

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_config_overrides_severities_contracts_and_validation(self) -> None:
        io_mod = self.create_mock_source_module("io_mod")
        _write_lines(io_mod / "allowed_io.py", ("from __future__ import annotations", "def r1() -> object:", "    return open('a')"))
        _write_lines(io_mod / "other" / "allowed_io.py", ("from __future__ import annotations", "def r2() -> object:", "    return open('b')"))
        _write_lines(io_mod / "sub" / "ok.py", ("from __future__ import annotations", "def r3() -> object:", "    return open('c')"))
        _write_lines(io_mod / "sub" / "deep" / "x.py", ("from __future__ import annotations", "def r4() -> object:", "    return open('d')"))

        no_cls = self.create_mock_source_module(
            "no_mod_cls",
            entry_source="from __future__ import annotations\nVALUE: int = 1\n",
        )
        _ = no_cls

        with self.client() as cli:
            st_ok = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="no_mod_cls", static_only=True)))
            self.assertEqual(st_ok.exit_code(), 0)
            full_fail = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="no_mod_cls")))
            self.assertEqual(full_fail.exit_code(), 1)
            self.assertIn("CONTRACT_COMPILE_FAILED", _rule_ids(full_fail.reports[0]))
            self.assertIn("contract=fail", full_fail.render_text())

        self.set_module_config(
            "dev",
            {
                "check": {
                    "rule_overrides": {"io_mod": {"FORBIDDEN_RAW_OPEN": ["allowed_io.py", "sub/*.py"]}},
                    "rule_severities": {"FORBIDDEN_RAW_OPEN": "WARN"},
                }
            },
        )
        with self.client() as cli:
            warn_out = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="io_mod", static_only=True)))
            self.assertEqual(warn_out.exit_code(), 0)
            self.assertEqual(warn_out.reports[0].fail_count, 0)
            self.assertEqual({it.file_path for it in warn_out.reports[0].issues}, {"other/allowed_io.py", "sub/deep/x.py"})
            strict_out = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="io_mod", static_only=True, strict=True)))
            self.assertEqual(strict_out.exit_code(), 1)

        self.set_module_config("dev", {"check": {"rule_severities": {"FORBIDDEN_RAW_OPEN": "OFF"}}})
        with self.client() as cli:
            off_out = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="io_mod", static_only=True)))
            self.assertEqual(off_out.reports[0].issues, ())

        for bad_cfg in (
            {"check": {"rule_overrides": {"io_mod": {"UNKNOWN_RULE": ["a.py"]}}}},
            {"check": {"rule_overrides": {"io_mod": {"FORBIDDEN_RAW_OPEN": ["../escape.py"]}}}},
            {"check": {"rule_severities": {"FORBIDDEN_RAW_OPEN": "CRITICAL"}}},
            {"check": {"rule_overrides": {"locks": {"FORBIDDEN_RAW_OPEN": ["a.py"]}}}},
        ):
            self.set_module_config("dev", bad_cfg)
            with self.client() as cli:
                assert_outcome_error(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="io_mod", static_only=True)), ErrorCode.CONFIG_INVALID)

    def test_manifest_edge_cases_builtins_reflection_and_partial_all(self) -> None:
        good_adv = self.create_mock_source_module(
            "good_adv",
            manifest_extra={"pip_dependencies": {"requests[socks]": ">= 2.0", "pkg_star": "*", "pkg_eq": "==*"}},
        )
        _write_lines(
            good_adv / "clean_helpers.py",
            (
                "from __future__ import annotations",
                "import urllib",
                "import urllib.parse",
                "import urllib.request",
                "class Runner:",
                "    def eval(self) -> str:",
                "        _ = urllib",
                "        return urllib.parse.quote('a')",
                "    def exec(self) -> object:",
                "        return urllib.request",
                "def run_all(r: Runner) -> tuple[str, object]:",
                "    return (r.eval(), r.exec())",
            ),
        )
        omitted = self.create_mock_source_module("omitted_defaults")
        (omitted / "manifest.json").write_text(
            json.dumps({"id": "omitted_defaults", "version": "0.1.0.0", "description": "Defaults"}),
            encoding="utf-8",
        )
        bad_entry = self.create_mock_source_module("bad_entry_mod")
        (bad_entry / "manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": 2, "id": "bad_entry_mod", "version": "0.1.0.0",
                    "description": "Bad entry", "entry": "bad:entry.py",
                    "pip_dependencies": {"pkg\n": ">=1.0"}, "venv_group": "grp\t",
                }
            ),
            encoding="utf-8",
        )
        (bad_entry / "non_utf8.py").write_bytes(b"\xff\xfe\x00\x80")
        dyn_bad = self.create_mock_source_module("dyn_bad")
        _write_lines(
            dyn_bad / "bypass.py",
            (
                "from __future__ import annotations",
                "import builtins",
                "def leak(obj: object) -> tuple[object, object, object]:",
                "    return (builtins.__import__('json'), builtins.vars(obj), builtins.dir(obj))",
            ),
        )
        corrupt_mf = self.create_mock_source_module("corrupt_mf")
        (corrupt_mf / "manifest.json").write_text("{not-json", encoding="utf-8")
        strict_mf = self.create_mock_source_module("strict_mf")
        (strict_mf / "manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": 2, "id": "strict_mf", "version": "0.1.0.0",
                    "description": "   ", "entry": "module_entry.py", "dependencies": {},
                    "optional": {"dep_x": ">=1.0.0.0"}, "pip_dependencies": {"pkg": "foo.whl"},
                    "onboarding": [""], "release": {"type": "patch", "release_type": "minor", "urgency": "bogus"},
                }
            ),
            encoding="utf-8",
        )

        with self.client() as cli:
            self.assertTrue(assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="good_adv", static_only=True))).all_ok)
            self.assertTrue(assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="omitted_defaults", static_only=True))).all_ok)
            be_rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="bad_entry_mod", static_only=True))).reports[0]
            self.assertTrue({"MANIFEST_INVALID", "SYNTAX_ERROR"}.issubset(_rule_ids(be_rep)))
            be_msgs = " | ".join(it.message for it in be_rep.issues)
            for needle in ("entry", "pip_dependencies", "venv_group", "UTF-8"):
                self.assertIn(needle, be_msgs)
            corrupt_rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="corrupt_mf", static_only=True))).reports[0]
            self.assertIn("MANIFEST_INVALID", _rule_ids(corrupt_rep))
            dyn_rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="dyn_bad", static_only=True))).reports[0]
            self.assertEqual(len([it for it in dyn_rep.issues if it.rule_id == "FORBIDDEN_DYNAMIC_REFLECTION"]), 3)
            smf_rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="strict_mf", static_only=True))).reports[0]
            smf_msgs = " | ".join(it.message for it in smf_rep.issues)
            for needle in ("description", "optional", "pip_dependencies", "onboarding", "release_type", "urgency"):
                self.assertIn(needle, smf_msgs)
            chk_all = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(all=True, static_only=True)))
            self.assertEqual(chk_all.exit_code(), 1)

    def test_implicit_cwd_precision_aliases_and_domain_objects(self) -> None:
        domain_ok = self.create_mock_source_module("cwd_domain_ok")
        _write_lines(
            domain_ok / "domain_calls.py",
            (
                "from __future__ import annotations",
                "class Workspace:",
                "    def cwd(self) -> str:",
                "        return 'workspace://@'",
                "class Uri:",
                "    def abspath(self) -> str:",
                "        return 'workspace://@/a.txt'",
                "def run_domain(ws: Workspace, uri: Uri) -> tuple[str, str]:",
                "    return (ws.cwd(), uri.abspath())",
            ),
        )

        aliases_bad = self.create_mock_source_module("cwd_aliases_bad")
        _write_lines(
            aliases_bad / "case_os_path_alias.py",
            (
                "from __future__ import annotations",
                "import os.path as op",
                "def f() -> str:",
                "    return op.abspath('.')",
            ),
        )
        _write_lines(
            aliases_bad / "case_from_os_path_alias.py",
            (
                "from __future__ import annotations",
                "from os import path as p",
                "def f() -> str:",
                "    return p.abspath('.')",
            ),
        )
        _write_lines(
            aliases_bad / "case_posixpath.py",
            (
                "from __future__ import annotations",
                "import posixpath",
                "def f() -> str:",
                "    return posixpath.abspath('.')",
            ),
        )
        _write_lines(
            aliases_bad / "case_ntpath_alias.py",
            (
                "from __future__ import annotations",
                "import ntpath as np",
                "def f() -> str:",
                "    return np.abspath('.')",
            ),
        )
        _write_lines(
            aliases_bad / "case_os_alias.py",
            (
                "from __future__ import annotations",
                "import os as operating_sys",
                "def f() -> str:",
                "    return operating_sys.path.abspath('.')",
            ),
        )
        _write_lines(
            aliases_bad / "case_pathlib_cls_and_inst.py",
            (
                "from __future__ import annotations",
                "from pathlib import Path as P",
                "def f() -> tuple[object, object]:",
                "    return (P.cwd(), P('.').cwd())",
            ),
        )
        _write_lines(
            aliases_bad / "case_pathlib_mod_attr.py",
            (
                "from __future__ import annotations",
                "import pathlib",
                "import pathlib as pl",
                "def f() -> tuple[object, object, object]:",
                "    return (pathlib.PosixPath('.').cwd(), pl.Path.cwd(), pl.WindowsPath('.').cwd())",
            ),
        )

        with self.client() as cli:
            ok_rep = assert_outcome_ok(
                self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="cwd_domain_ok", static_only=True))
            ).reports[0]
            self.assertTrue(ok_rep.ok, f"Domain .cwd()/.abspath() must not trigger false positives: {ok_rep}")
            self.assertNotIn("FORBIDDEN_IMPLICIT_CWD", _rule_ids(ok_rep))

            bad_rep = assert_outcome_ok(
                self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="cwd_aliases_bad", static_only=True))
            ).reports[0]
            cwd_counts: dict[str, int] = {}
            for item in bad_rep.issues:
                if item.rule_id == "FORBIDDEN_IMPLICIT_CWD":
                    cwd_counts[item.file_path] = cwd_counts.get(item.file_path, 0) + 1
            self.assertEqual(
                cwd_counts,
                {
                    "case_os_path_alias.py": 1,
                    "case_from_os_path_alias.py": 1,
                    "case_posixpath.py": 1,
                    "case_ntpath_alias.py": 1,
                    "case_os_alias.py": 1,
                    "case_pathlib_cls_and_inst.py": 2,
                    "case_pathlib_mod_attr.py": 3,
                },
            )

    def test_contributes_locales_and_extended_docs_pollution(self) -> None:
        host_schema_p = self.sandbox.yscb_root / ".modules" / "mock_host" / "contributes" / "_schema.json"
        host_schema_p.parent.mkdir(parents=True, exist_ok=True)
        host_schema_p.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "target_module": "mock_host",
                    "points_schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "items": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "required": ["name", "count"],
                                    "properties": {
                                        "name": {"type": "string"},
                                        "count": {"type": "integer"},
                                        "enabled": {"type": "boolean"},
                                    },
                                },
                            }
                        },
                    },
                }
            ),
            encoding="utf-8",
        )

        bad = self.create_mock_source_module("ctb_bad")
        (bad / "contributes").mkdir(parents=True, exist_ok=True)
        (bad / "contributes" / "broken.json").write_text("{not-json", encoding="utf-8")
        (bad / "contributes" / "list_root.json").write_text("[]\n", encoding="utf-8")
        (bad / "contributes" / "mock_host.json").write_text(
            json.dumps(
                {
                    "undeclared_pt": 1,
                    "items": [{"name": 123, "enabled": "yes", "extra": True}],
                }
            ),
            encoding="utf-8",
        )
        (bad / "locales").mkdir(parents=True, exist_ok=True)
        (bad / "locales" / "en.json").write_text("[]\n", encoding="utf-8")
        (bad / "README.md").write_text("See yscb://source/ctb_bad/README.md\n", encoding="utf-8")
        (bad / "assets").mkdir(parents=True, exist_ok=True)
        (bad / "assets" / "guide.md").write_text("Path core_v2/yscb/source/ctb_bad\n", encoding="utf-8")

        good = self.create_mock_source_module("ctb_ok")
        (good / "contributes").mkdir(parents=True, exist_ok=True)
        (good / "contributes" / "mock_host.json").write_text(
            json.dumps({"items": [{"name": "ok", "count": 2, "enabled": True}]}),
            encoding="utf-8",
        )
        (good / "contributes" / "uninstalled_host.json").write_text(json.dumps({"anything": 1}), encoding="utf-8")
        (good / "locales").mkdir(parents=True, exist_ok=True)
        (good / "locales" / "en.json").write_text(json.dumps({"hello": "world"}), encoding="utf-8")
        (good / "README.md").write_text("Use module://ctb_ok/README.md\n", encoding="utf-8")
        (good / "assets").mkdir(parents=True, exist_ok=True)
        (good / "assets" / "guide.md").write_text("Use module://ctb_ok/assets/guide.md\n", encoding="utf-8")

        with self.client() as cli:
            bad_rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="ctb_bad", static_only=True))).reports[0]
            self.assertFalse(bad_rep.ok)
            self.assertTrue(
                {
                    "CONTRIBUTES_JSON_INVALID",
                    "CONTRIBUTES_SCHEMA_VIOLATION",
                    "LOCALE_JSON_INVALID",
                    "DOCS_PATH_POLLUTION",
                }.issubset(_rule_ids(bad_rep))
            )
            doc_files = {it.file_path for it in bad_rep.issues if it.rule_id == "DOCS_PATH_POLLUTION"}
            self.assertEqual(doc_files, {"README.md", "assets/guide.md"})
            ok_rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="ctb_ok", static_only=True))).reports[0]
            self.assertTrue(ok_rep.ok, f"Clean contributes/locales/docs must pass: {ok_rep}")

    def test_daemon_safety_sdk_purity_tier1_and_custom_sibling_pkg(self) -> None:
        ast_sib = self.create_mock_source_module("mod_ast_sib")
        _write_lines(ast_sib / "ast_engine" / "__init__.py", ("TOKEN = 1",))

        bad_mod = self.create_mock_source_module(
            "daemon_bad",
            manifest_extra={"pip_dependencies": {"tree-sitter-c-sharp": ">=0.23.0"}},
        )
        _write_lines(bad_mod / "own_internal" / "__init__.py", ("X = 1",))
        _write_lines(
            bad_mod / "sdk.py",
            (
                "from __future__ import annotations",
                "from .own_internal import X",
                "import own_internal",
                "VAL = (X, own_internal)",
            ),
        )
        _write_lines(
            bad_mod / "bad_daemon.py",
            (
                "from __future__ import annotations",
                "import concurrent.futures",
                "import importlib",
                "import multiprocessing",
                "import os",
                "import signal",
                "import sys",
                "import threading",
                "import ast_engine",
                "import tree_sitter_c_sharp",
                "import undeclared_third_party_abc",
                "STATE = 0",
                "def bad_fn() -> object:",
                "    global STATE",
                "    STATE = 1",
                "    _ = (threading.Thread, threading.Timer, multiprocessing, concurrent.futures)",
                "    _ = (sys.exit, os._exit, sys.stdin, signal.signal, os.system, os.popen, os.rename, importlib.reload)",
                "    _ = (ast_engine, tree_sitter_c_sharp, undeclared_third_party_abc)",
                "    sys.stdout.write('x')",
                "    _ = input('prompt')",
                "    try:",
                "        return STATE",
                "    except:",
                "        return 0",
            ),
        )

        with self.client() as cli:
            rep = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="daemon_bad", static_only=True))).reports[0]
            self.assertFalse(rep.ok)
            rules = _rule_ids(rep)
            self.assertTrue(
                {
                    "FORBIDDEN_UNMANAGED_THREAD",
                    "FORBIDDEN_DAEMON_KILLER",
                    "FORBIDDEN_GLOBAL_STMT",
                    "SDK_PURITY_VIOLATION",
                    "CROSS_MODULE_SOURCE_IMPORT",
                    "UNDECLARED_THIRD_PARTY_IMPORT",
                }.issubset(rules),
                f"Missing expected rules in {rules}",
            )
            undeclared_msgs = [it.message for it in rep.issues if it.rule_id == "UNDECLARED_THIRD_PARTY_IMPORT"]
            self.assertTrue(any("undeclared_third_party_abc" in m for m in undeclared_msgs))
            self.assertFalse(any("tree_sitter_c_sharp" in m for m in undeclared_msgs))
            cross_msgs = [it.message for it in rep.issues if it.rule_id == "CROSS_MODULE_SOURCE_IMPORT"]
            self.assertTrue(any("ast_engine" in m for m in cross_msgs))

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_check_validators_contributes_extension_point(self) -> None:
        val_entry = (
            "from __future__ import annotations\n"
            "from core.surface.sdk import Module, SecurityTier, TaskContext, task\n"
            "from yscb.dev.sdk import CheckFinding, CheckValidatorInput, CheckValidatorOutput\n"
            "class ExtValModule(Module):\n"
            '    id = "ext_val"\n'
            '    description = "Custom dev check validator"\n'
            '    @task(cli=("validate",), name="ext_val.validate", summary="Validate", security=SecurityTier.SAFE)\n'
            "    def validate(self, req: CheckValidatorInput, ctx: TaskContext) -> CheckValidatorOutput:\n"
            "        _ = ctx\n"
            '        if req.tasks_index is None or "tasks" not in req.tasks_index:\n'
            '            return CheckValidatorOutput(findings=(CheckFinding("MISSING_TASKS_INDEX", "CONTRACT", "Expected precompiled tasks_index", 1, "contributes/custom_target.json"),))\n'
            '        if req.module_id == "val_fail_mod":\n'
            '            return CheckValidatorOutput(findings=(CheckFinding("CUSTOM_EXT_RULE", "CONTRACT", "Custom violation", 1, "contributes/custom_target.json"),))\n'
            '        if req.module_id == "val_warn_mod":\n'
            '            return CheckValidatorOutput(findings=(CheckFinding("CUSTOM_EXT_WARN", "CONTRACT", "Custom warning", 1, "contributes/custom_target.json", severity="WARN"),))\n'
            "        return CheckValidatorOutput()\n"
        )
        val_mod = self.create_mock_source_module(
            "ext_val",
            entry_source=val_entry,
            manifest_extra={"dependencies": {"core": ">=2.0.0.0", "dev": ">=2.0.0.0"}},
        )
        (val_mod / "contributes").mkdir(parents=True, exist_ok=True)
        (val_mod / "contributes" / "dev.json").write_text(
            json.dumps(
                {
                    "check_validators": [
                        {"task_id": "ext_val.validate", "trigger_contributes_targets": ["custom_target"]}
                    ]
                }
            ),
            encoding="utf-8",
        )
        bld = self.run_cli(["dev", "build", "ext_val"])
        self.assertEqual(bld.returncode, 0, bld.stderr)
        inst = self.run_cli(["install", "ext_val@build", "--force"])
        self.assertEqual(inst.returncode, 0, inst.stderr)

        fail_mod = self.create_mock_source_module("val_fail_mod")
        (fail_mod / "contributes").mkdir(parents=True, exist_ok=True)
        (fail_mod / "contributes" / "custom_target.json").write_text("{}\n", encoding="utf-8")
        warn_mod = self.create_mock_source_module("val_warn_mod")
        (warn_mod / "contributes").mkdir(parents=True, exist_ok=True)
        (warn_mod / "contributes" / "custom_target.json").write_text("{}\n", encoding="utf-8")
        skip_mod = self.create_mock_source_module("val_skip_mod")
        _ = skip_mod

        with self.client() as cli:
            rep_fail = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="val_fail_mod"))).reports[0]
            self.assertFalse(rep_fail.ok)
            self.assertIn("CUSTOM_EXT_RULE", _rule_ids(rep_fail))
            rep_warn = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="val_warn_mod"))).reports[0]
            self.assertTrue(rep_warn.ok)
            self.assertEqual(rep_warn.warn_count, 1)
            self.assertEqual(rep_warn.fail_count, 0)
            rep_warn_strict = assert_outcome_ok(
                self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="val_warn_mod", strict=True))
            ).reports[0]
            self.assertFalse(rep_warn_strict.ok)
            rep_skip = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="val_skip_mod"))).reports[0]
            self.assertTrue(rep_skip.ok)

    def test_pruned_walk_and_cached_packages_distributions(self) -> None:
        from dataclasses import dataclass
        import importlib.metadata
        from unittest.mock import patch

        from core.surface.sdk import SemanticUri
        from dev.checker import (
            _BUILTIN_SCAN_EXCLUDES,
            _PKG_DISTS_CACHE,
            _get_cached_packages_distributions,
            _walk_source_files_pruned,
        )

        # 1) Verify _walk_source_files_pruned never descends into ignored directories
        visited_dirs: list[str] = []

        @dataclass(frozen=True)
        class _FakeStat:
            exists: bool
            is_dir: bool

        tree: dict[str, tuple[tuple[str, bool], ...]] = {
            "demo": (
                ("demo/module_entry.py", False),
                ("demo/__pycache__", True),
                ("demo/.git", True),
                ("demo/.changes", True),
                ("demo/node_modules", True),
                ("demo/pkg", True),
            ),
            "demo/pkg": (
                ("demo/pkg/mod.py", False),
                ("demo/pkg/.pytest_cache", True),
            ),
            "demo/__pycache__": (("demo/__pycache__/bad.pyc", False),),
            "demo/.git": (("demo/.git/HEAD", False),),
            "demo/.changes": (("demo/.changes/note.py", False),),
            "demo/node_modules": (("demo/node_modules/evil.py", False),),
            "demo/pkg/.pytest_cache": (("demo/pkg/.pytest_cache/x.py", False),),
        }
        dir_set = {k for k in tree} | {"demo/__pycache__", "demo/.git", "demo/.changes", "demo/node_modules", "demo/pkg/.pytest_cache"}

        class _FakeVfs:
            def iter_entries(self, uri: SemanticUri | str, *, recursive: bool = False) -> tuple[SemanticUri, ...]:
                if recursive:
                    raise AssertionError("Pruned walk must not call recursive=True")
                rel = uri.rel_path if isinstance(uri, SemanticUri) else SemanticUri.parse(uri).rel_path
                visited_dirs.append(rel)
                return tuple(SemanticUri("module.source", child_rel) for child_rel, _is_d in tree.get(rel, ()))

            def stat(self, uri: SemanticUri) -> _FakeStat:
                return _FakeStat(exists=True, is_dir=(uri.rel_path in dir_set))

        class _FakeCtx:
            vfs = _FakeVfs()

        found = _walk_source_files_pruned(_FakeCtx(), "module.source://demo", "demo", _BUILTIN_SCAN_EXCLUDES)  # type: ignore[arg-type]
        self.assertEqual([rel for rel, _u in found], ["module_entry.py", "pkg/mod.py"])
        self.assertEqual(visited_dirs, ["demo", "demo/pkg"])

        # 2) Verify _get_cached_packages_distributions caches per mtime signature and resolves Tier-1 site-packages
        _PKG_DISTS_CACHE.clear()
        try:
            with patch.object(
                importlib.metadata,
                "packages_distributions",
                return_value={"fake_pkg": ["Fake-Dist"]},
            ) as mocked_pd:
                d1 = _get_cached_packages_distributions()
                d2 = _get_cached_packages_distributions()
                self.assertEqual(mocked_pd.call_count, 1)
                self.assertEqual(d1, d2)
                self.assertEqual(d1["fake_pkg"], ("Fake-Dist",))

            extra_sp = self.temp_dir / "tier1_site_packages"
            dist_info = extra_sp / "sample_ext_pkg-1.0.0.dist-info"
            dist_info.mkdir(parents=True)
            (dist_info / "METADATA").write_text("Metadata-Version: 2.1\nName: Sample-Ext-Pkg\nVersion: 1.0.0\n", encoding="utf-8")
            (dist_info / "top_level.txt").write_text("sample_ext_imp\n", encoding="utf-8")

            merged = _get_cached_packages_distributions(extra_paths=(str(extra_sp),))
            self.assertIn("sample_ext_imp", merged)
            self.assertIn("Sample-Ext-Pkg", merged["sample_ext_imp"])

            # Installing another distribution updates site-packages mtime and invalidates cache
            import os

            dist_info2 = extra_sp / "second_pkg-2.0.0.dist-info"
            dist_info2.mkdir(parents=True)
            (dist_info2 / "METADATA").write_text("Metadata-Version: 2.1\nName: Second-Pkg\nVersion: 2.0.0\n", encoding="utf-8")
            (dist_info2 / "top_level.txt").write_text("second_imp\n", encoding="utf-8")
            cur_st = os.stat(extra_sp)
            os.utime(extra_sp, ns=(cur_st.st_atime_ns, cur_st.st_mtime_ns + 5_000_000_000))

            merged2 = _get_cached_packages_distributions(extra_paths=(str(extra_sp),))
            self.assertIn("second_imp", merged2)
            self.assertIn("Second-Pkg", merged2["second_imp"])
        finally:
            _PKG_DISTS_CACHE.clear()

    def test_compiled_exclude_patterns_and_pip_key_parsing(self) -> None:
        """Verify trailing-slash dir pruning, OS-independent case sensitivity, and malformed bracket resilience."""
        from dev.discovery import compile_exclude_patterns, parse_pip_key_and_extras

        compiled = compile_exclude_patterns(("tests/", "foo/bar/", "foo/*/baz/", "*.egg-info/", "BuildDir/"))
        self.assertTrue(compiled.matches("tests/"))
        self.assertTrue(compiled.matches("pkg/tests/"))
        self.assertTrue(compiled.matches("tests/test_a.py"))
        self.assertFalse(compiled.matches("tests"))
        self.assertTrue(compiled.matches("pkg.egg-info/"))
        self.assertTrue(compiled.matches("pkg.egg-info/PKG-INFO"))
        self.assertFalse(compiled.matches("pkg.egg-info"))
        self.assertTrue(compiled.matches("foo/bar/"))
        self.assertTrue(compiled.matches("foo/bar/x.py"))
        self.assertFalse(compiled.matches("foo/bar"))
        self.assertTrue(compiled.matches("foo/x/baz/"))
        self.assertTrue(compiled.matches("foo/x/baz/y.py"))
        self.assertFalse(compiled.matches("foo/x/baz"))
        # Case sensitivity must stay POSIX-consistent across all platforms
        self.assertTrue(compiled.matches("BuildDir/out.txt"))
        self.assertFalse(compiled.matches("builddir/out.txt"))

        # Malformed brackets in parse_pip_key_and_extras must never crash with unpacking ValueError
        self.assertEqual(parse_pip_key_and_extras("uvicorn[standard,http]"), ("uvicorn", frozenset({"standard", "http"})))
        self.assertEqual(parse_pip_key_and_extras("broken]"), ("broken]", frozenset()))
        self.assertEqual(parse_pip_key_and_extras("broken[extra"), ("broken[extra", frozenset()))

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_dev_check_emits_structured_progress(self) -> None:
        self.create_mock_source_module("prog_chk_a")
        self.create_mock_source_module("prog_chk_b")
        with self.client() as cli:
            check_events: list[ProgressEvent] = []
            check_out = assert_outcome_ok(
                self,
                cli.call(
                    DEV_CHECK_REF,
                    CheckModuleInput(all=True, static_only=True),
                    on_progress=check_events.append,
                ),
            )
            self.assertTrue(check_out.all_ok)
            self.assertEqual(
                {rep.module_id for rep in check_out.reports},
                {"prog_chk_a", "prog_chk_b", "workspace-launcher"},
            )
            check_evs = [ev for ev in check_events if ev.phase == "check"]
            self.assertGreaterEqual(len(check_evs), 4)
            self.assertTrue(all(0 <= ev.completed <= ev.total == 3 for ev in check_evs))
            self.assertEqual(check_evs[-1].completed, 3)


    def test_py311_fstring_backslash_rule(self) -> None:
        from dev.checker import KNOWN_RULE_IDS

        self.assertTrue(
            {
                "PY311_FSTRING_BACKSLASH",
                "MODULE_README_MISSING",
                "DOCS_INTERNAL_TAG_POLLUTION",
                "LAUNCHER_STATIC_VIOLATION",
                "INVALID_ONBOARDING_COMMAND",
            }.issubset(KNOWN_RULE_IDS)
        )
        self.assertEqual(len(KNOWN_RULE_IDS), 47)

        bad_mod = self.create_mock_source_module("fstr_bad")
        _write_lines(
            bad_mod / "bad_fstr.py",
            (
                "from __future__ import annotations",
                "def render(items: list[str]) -> tuple[str, str]:",
                r'    s1 = f"中文前綴{' + "'\\n'" + r'.join(items)}"',
                "    s2 = f'{(",
                r'        "\t".join(items)',
                "    )}'",
                "    return (s1, s2)",
            ),
        )
        _write_lines(
            bad_mod / "tests" / "test_fstr.py",
            (
                "from __future__ import annotations",
                "def helper(xs: list[str]) -> str:",
                r'    return f"{' + "'\\n'" + r'.join(xs)}"',
            ),
        )

        good_mod = self.create_mock_source_module("fstr_ok")
        _write_lines(
            good_mod / "ok_fstr.py",
            (
                "from __future__ import annotations",
                "def render(items: list[str]) -> str:",
                r'    sep = "\n"',
                r'    return f"中文{sep.join(items)}\n"',
            ),
        )

        with self.client() as cli:
            bad_rep = assert_outcome_ok(
                self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="fstr_bad", static_only=True))
            ).reports[0]
            self.assertFalse(bad_rep.ok)
            fstr_hits = [it for it in bad_rep.issues if it.rule_id == "PY311_FSTRING_BACKSLASH"]
            self.assertEqual(len(fstr_hits), 3, f"Expected 3 PY311_FSTRING_BACKSLASH hits: {fstr_hits}")
            self.assertEqual({it.file_path for it in fstr_hits}, {"bad_fstr.py", "tests/test_fstr.py"})

            ok_rep = assert_outcome_ok(
                self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="fstr_ok", static_only=True))
            ).reports[0]
            self.assertTrue(ok_rep.ok, f"Clean f-strings must pass: {ok_rep}")

        # Directly verify the Python 3.11 syntax-fallback f-string scanner matches AST behavior
        from dev.ast_rules import _scan_py311_fstring_backslashes_text

        bad_src = (bad_mod / "bad_fstr.py").read_text(encoding="utf-8")
        ok_src = (good_mod / "ok_fstr.py").read_text(encoding="utf-8")
        self.assertEqual(len(_scan_py311_fstring_backslashes_text(bad_src)), 2)
        self.assertEqual(_scan_py311_fstring_backslashes_text(ok_src), [])

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_readme_missing_internal_tags_and_expanded_docs_pollution(self) -> None:
        missing_mod = self.create_mock_source_module("no_readme_mod")
        (missing_mod / "README.md").unlink()

        empty_mod = self.create_mock_source_module("empty_readme_mod")
        (empty_mod / "README.md").write_text("   \n\t\n", encoding="utf-8")

        tag_bad = self.create_mock_source_module("doc_tag_bad")
        (tag_bad / "README.md").write_text(
            "# `doc_tag_bad`\n\nSee ys_codebase/source/doc_tag_bad and FR-01, EC-02, [DN-AST-01].\n",
            encoding="utf-8",
        )
        (tag_bad / "assets").mkdir(parents=True, exist_ok=True)
        (tag_bad / "assets" / "usage_guide.md").write_text(
            "Ref _meta/sub_module_design/core.md plus NFR-03 and DR-04.\n",
            encoding="utf-8",
        )
        (tag_bad / "assets" / "config_guide.md").write_text(
            "Tracked by REV-05 and DN-02.\n",
            encoding="utf-8",
        )

        tag_ok = self.create_mock_source_module("doc_tag_ok")
        (tag_ok / "README.md").write_text(
            "# `doc_tag_ok`\n\nDownstream guide. Never leak literal DN-XX or DR-XX tickets.\n",
            encoding="utf-8",
        )
        (tag_ok / "docs").mkdir(parents=True, exist_ok=True)
        (tag_ok / "docs" / "DESIGN_NOTES.md").write_text(
            "# Design Notes\n\n## DN-01 and [DN-AST-01] are allowed in internal docs/.\n",
            encoding="utf-8",
        )
        (tag_ok / "assets" / "templates").mkdir(parents=True, exist_ok=True)
        (tag_ok / "assets" / "templates" / "spec.md").write_text("Template example FR-01.\n", encoding="utf-8")

        with self.client() as cli:
            miss_rep = assert_outcome_ok(
                self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="no_readme_mod", static_only=True))
            ).reports[0]
            self.assertFalse(miss_rep.ok)
            self.assertEqual(_rule_ids(miss_rep), {"MODULE_README_MISSING"})

            emp_rep = assert_outcome_ok(
                self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="empty_readme_mod", static_only=True))
            ).reports[0]
            self.assertFalse(emp_rep.ok)
            self.assertEqual(_rule_ids(emp_rep), {"MODULE_README_MISSING"})

            bad_rep = assert_outcome_ok(
                self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="doc_tag_bad", static_only=True))
            ).reports[0]
            self.assertFalse(bad_rep.ok)
            self.assertEqual(_rule_ids(bad_rep), {"DOCS_PATH_POLLUTION", "DOCS_INTERNAL_TAG_POLLUTION"})
            path_files = {it.file_path for it in bad_rep.issues if it.rule_id == "DOCS_PATH_POLLUTION"}
            self.assertEqual(path_files, {"README.md", "assets/usage_guide.md"})
            tag_files = {it.file_path for it in bad_rep.issues if it.rule_id == "DOCS_INTERNAL_TAG_POLLUTION"}
            self.assertEqual(tag_files, {"README.md", "assets/usage_guide.md", "assets/config_guide.md"})

            ok_rep = assert_outcome_ok(
                self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="doc_tag_ok", static_only=True))
            ).reports[0]
            self.assertTrue(ok_rep.ok, f"Clean docs and internal docs/ DN-XX must pass: {ok_rep}")

        self.set_module_config(
            "dev",
            {"check": {"rule_overrides": {"no_readme_mod": {"MODULE_README_MISSING": ["README.md"]}}}},
        )
        with self.client() as cli:
            ov_rep = assert_outcome_ok(
                self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="no_readme_mod", static_only=True))
            ).reports[0]
            self.assertTrue(ov_rep.ok, f"MODULE_README_MISSING must be overridable via config://dev: {ov_rep}")


    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_workspace_static_launcher_guard(self) -> None:
        self.create_mock_source_module("wk_mod")
        boot_script = self.sandbox.project_dir / "scripts" / "bootstrap_cabin.py"
        _write_lines(
            boot_script,
            (
                "from __future__ import annotations",
                "def ok_msg(items: list[str]) -> str:",
                r'    sep = "\n"',
                '    return f"{sep.join(items)}"',
            ),
        )

        with self.client() as cli:
            clean_all = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(all=True, static_only=True)))
            self.assertTrue(clean_all.all_ok, f"Real yscb.py + clean bootstrap_cabin.py must pass: {clean_all.render_text()}")
            launcher_reps = [r for r in clean_all.reports if r.module_id == "workspace-launcher"]
            self.assertEqual(len(launcher_reps), 1)
            self.assertEqual(launcher_reps[0].files_scanned, 2)
            self.assertEqual(launcher_reps[0].fail_count, 0)

        launcher_path = self.sandbox.host_dir / "yscb.py"
        _write_lines(
            launcher_path,
            (
                "from __future__ import annotations",
                "import os",
                "from typing import TYPE_CHECKING",
                "if TYPE_CHECKING:",
                "    import pathlib",
                'if os.name == "nt":',
                "    import msvcrt",
                "import third_party_leak",
                "BAD_GLOBAL = []",
                "_unused_priv = 42",
                "if True:",
                "    import json",
                "class _Helper:",
                "    BAD_CLS_ATTR = {}",
                "    def _unused_method(self) -> int:",
                "        return 1",
                "def _delegate_to_microkernel() -> object:",
                "    from core.surface.cli import main",
                "    return (main, third_party_leak, json, _Helper, BAD_GLOBAL, os)",
                "def main() -> object:",
                "    return _delegate_to_microkernel()",
            ),
        )
        _write_lines(
            boot_script,
            (
                "from __future__ import annotations",
                "def broken_py311(xs: list[str]) -> str:",
                '    return f"{"\\t".join(xs)}"',
            ),
        )

        with self.client() as cli:
            bad_all = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(all=True, static_only=True)))
            self.assertFalse(bad_all.all_ok)
            l_rep = next(r for r in bad_all.reports if r.module_id == "workspace-launcher")
            self.assertFalse(l_rep.ok)
            self.assertEqual(_rule_ids(l_rep), {"LAUNCHER_STATIC_VIOLATION", "PY311_FSTRING_BACKSLASH"})
            fstr_files = {it.file_path for it in l_rep.issues if it.rule_id == "PY311_FSTRING_BACKSLASH"}
            self.assertEqual(fstr_files, {"scripts/bootstrap_cabin.py"})
            l_msgs = " | ".join(it.message for it in l_rep.issues if it.rule_id == "LAUNCHER_STATIC_VIOLATION")
            for expected_fragment in (
                "third_party_leak",
                "Mutable module-level global",
                "Mutable class-level attribute",
                "Non-top-level import",
                "_unused_priv",
                "_Helper._unused_method",
            ):
                self.assertIn(expected_fragment, l_msgs)
            self.assertNotIn("core.surface.cli", l_msgs)
            self.assertNotIn("msvcrt", l_msgs)
            self.assertNotIn("pathlib", l_msgs)

            # Verify PY311_FSTRING_BACKSLASH directly on yscb.py across Python 3.11 and 3.12+
            _write_lines(
                launcher_path,
                (
                    "from __future__ import annotations",
                    "def _bad_fstr(xs: list[str]) -> str:",
                    '    return f"{"\\n".join(xs)}"',
                ),
            )
            bad_fstr_all = assert_outcome_ok(
                self, cli.call(DEV_CHECK_REF, CheckModuleInput(all=True, static_only=True))
            )
            l_fstr_rep = next(r for r in bad_fstr_all.reports if r.module_id == "workspace-launcher")
            self.assertEqual(
                {it.file_path for it in l_fstr_rep.issues if it.rule_id == "PY311_FSTRING_BACKSLASH"},
                {"yscb.py", "scripts/bootstrap_cabin.py"},
            )

    def test_schema_content_sig_handles_frozen_mappingproxy(self) -> None:
        from types import MappingProxyType
        from dev.checker import _schema_content_sig

        plain = {
            "properties": {
                "oauth_scopes": {"type": "array", "items": {"type": "string"}, "enum": ["a", "b"]},
            }
        }
        frozen = MappingProxyType(
            {
                "properties": MappingProxyType(
                    {
                        "oauth_scopes": MappingProxyType(
                            {"type": "array", "items": MappingProxyType({"type": "string"}), "enum": ("a", "b")}
                        )
                    }
                )
            }
        )
        sig_plain = _schema_content_sig(plain, "t_plain", {})
        sig_frozen = _schema_content_sig(frozen, "t_frozen", {})
        self.assertTrue(len(sig_plain) == 32)
        self.assertEqual(sig_plain, sig_frozen)
        self.assertEqual(_schema_content_sig(None, "t_none", {}), "")

    def test_invalid_onboarding_command_rule(self) -> None:
        from dev.checker import _validate_onboarding_commands

        tasks_idx = {
            "module_id": "gcp-support",
            "module_aliases": ["gcp"],
            "tasks": [
                {"command_path": ["auth", "status"], "aliases": ["st"]},
                {"command_path": ["auth", "login"], "aliases": []},
            ],
        }
        good = _validate_onboarding_commands(
            "gcp-support",
            (
                "yscb gcp auth status",
                "python yscb.py gcp-support auth st --json",
                "yscb gcp auth login --no-browser",
                "yscb other-mod setup",
            ),
            tasks_idx,
        )
        self.assertEqual(good, ())
        bad = _validate_onboarding_commands(
            "gcp-support",
            ("yscb gcp-support status", "yscb gcp unknown <arg>"),
            tasks_idx,
        )
        self.assertEqual(len(bad), 2)
        self.assertTrue(all(f.rule_id == "INVALID_ONBOARDING_COMMAND" for f in bad))

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_warm_check_cache_invalidation_and_physical_walk_hygiene(self) -> None:
        """Verify physical scandir walk skips staging/symlinks and warm caches invalidate on edit/delete/VFS-rotate/rule-change."""
        import os
        import time

        from dev.checker import DevCheckWarmCache

        # 1) Direct unit check for DevCheckWarmCache ScopedVfs strong-identity reset
        wc = DevCheckWarmCache()
        stat_memo: dict[tuple[str, str], tuple[int, int, int, str]] = {}
        vfs_a, vfs_b = object(), object()
        wc.bind_vfs(vfs_a, stat_memo)
        stat_memo[("/a", "x.py")] = (1, 2, 3, "sig")
        wc.manifest_memo[("/a", "m")] = (1, 2, 3, "module_entry.py", frozenset(), True, frozenset(), None, ())
        wc.ignore_memo["/a"] = (1, 2, 3, ("*.log",))
        wc.schema_memo["core"] = (1, 2, 3, None, "")
        wc.bind_vfs(vfs_a, stat_memo)
        self.assertEqual(len(wc.manifest_memo), 1)
        self.assertEqual(len(stat_memo), 1)
        wc.bind_vfs(vfs_b, stat_memo)
        self.assertEqual(len(wc.manifest_memo), 0)
        self.assertEqual(len(wc.ignore_memo), 0)
        self.assertEqual(len(wc.schema_memo), 0)
        self.assertEqual(len(stat_memo), 0)

        # 2) End-to-end warm daemon check: backdate files > 5s to populate warm stat/manifest/ignore memos
        mod_dir = self.create_mock_source_module("warm_inv")
        (mod_dir / "helper.py").write_text("from __future__ import annotations\ndef ok() -> int:\n    return 1\n", encoding="utf-8")
        (mod_dir / ".yscbignore").write_text("ignored_dir/\n", encoding="utf-8")
        (mod_dir / "ignored_dir").mkdir(parents=True, exist_ok=True)
        (mod_dir / "ignored_dir" / "bad.py").write_text("def f():\n    print('ignored')\n", encoding="utf-8")
        # Atomic staging file must be skipped identically to PhysicalDirectoryProvider.iter_entries
        (mod_dir / "helper.py.tmp_12345_abcdef012345").write_text("def broken(:\n", encoding="utf-8")

        old_ns = time.time_ns() - 10_000_000_000
        for p in (mod_dir / "manifest.json", mod_dir / "README.md", mod_dir / "module_entry.py", mod_dir / "helper.py", mod_dir / ".yscbignore"):
            os.utime(p, ns=(old_ns, old_ns))

        with self.client() as cli:
            rep1 = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="warm_inv", static_only=True))).reports[0]
            self.assertTrue(rep1.ok, f"Clean module must pass on cold check: {rep1}")
            rep2 = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="warm_inv", static_only=True))).reports[0]
            self.assertTrue(rep2.ok, f"Clean module must pass on warm check: {rep2}")
            self.assertEqual(rep1.files_scanned, rep2.files_scanned)

            # Edit .py file -> immediately caught (racy-clean bypass + mtime change)
            (mod_dir / "helper.py").write_text("from __future__ import annotations\ndef ok() -> int:\n    print('x')\n    return 1\n", encoding="utf-8")
            rep_edit = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="warm_inv", static_only=True))).reports[0]
            self.assertFalse(rep_edit.ok)
            self.assertIn("FORBIDDEN_PRINT", _rule_ids(rep_edit))

            # Restore clean helper.py and edit .yscbignore to remove ignored_dir/ -> ignored_dir/bad.py now checked!
            (mod_dir / "helper.py").write_text("from __future__ import annotations\ndef ok() -> int:\n    return 1\n", encoding="utf-8")
            (mod_dir / ".yscbignore").write_text("# empty\n", encoding="utf-8")
            rep_ig = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="warm_inv", static_only=True))).reports[0]
            self.assertFalse(rep_ig.ok)
            self.assertIn("FORBIDDEN_PRINT", _rule_ids(rep_ig))
            (mod_dir / ".yscbignore").unlink()
            (mod_dir / "ignored_dir" / "bad.py").unlink()

            # Delete module_entry.py WITHOUT touching manifest.json -> cached manifest MUST still detect missing entry!
            (mod_dir / "module_entry.py").unlink()
            rep_del = assert_outcome_ok(self, cli.call(DEV_CHECK_REF, CheckModuleInput(name="warm_inv", static_only=True))).reports[0]
            self.assertFalse(rep_del.ok)
            self.assertIn("MANIFEST_INVALID", _rule_ids(rep_del))

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_scandir_fast_path_skips_non_regular_files(self) -> None:
        """Verify physical scandir fast paths skip FIFOs and other non-regular nodes without blocking or false errors."""
        import os
        import stat as stat_mod
        from unittest.mock import patch

        from dev.checker import _collect_root_entries, _walk_source_files_pruned_with_stat

        mod_dir = self.create_mock_source_module("fifo_mod")
        pkg_dir = mod_dir / "pkg"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "real_mod.py").write_text("from __future__ import annotations\ndef val() -> int:\n    return 1\n", encoding="utf-8")

        class _NoopVfs:
            def try_get_physical_path(self, _uri: object) -> object:
                return None

        class _MinimalCtx:
            vfs = _NoopVfs()

        # 1) Real POSIX FIFOs (root .py, root .yscbignore, nested .py) must be skipped end-to-end without blocking
        if hasattr(os, "mkfifo"):
            root_fifo = mod_dir / "root_pipe.py"
            ignore_fifo = mod_dir / ".yscbignore"
            nested_fifo = pkg_dir / "nested_pipe.py"
            os.mkfifo(root_fifo)
            os.mkfifo(ignore_fifo)
            os.mkfifo(nested_fifo)
            try:
                root_entries = _collect_root_entries(
                    _MinimalCtx(),  # type: ignore[arg-type]
                    "module.source://fifo_mod",
                    phys_root_path=str(mod_dir),
                )
                root_names = {u.name for u, _st in root_entries}
                self.assertNotIn("root_pipe.py", root_names)
                self.assertNotIn(".yscbignore", root_names)
                self.assertIn("manifest.json", root_names)

                walked = _walk_source_files_pruned_with_stat(
                    _MinimalCtx(),  # type: ignore[arg-type]
                    "module.source://fifo_mod",
                    "fifo_mod",
                    (),
                    phys_root_path=str(mod_dir),
                )
                walked_rels = {rel for rel, _u, _st in walked}
                self.assertNotIn("root_pipe.py", walked_rels)
                self.assertNotIn(".yscbignore", walked_rels)
                self.assertNotIn("pkg/nested_pipe.py", walked_rels)
                self.assertIn("pkg/real_mod.py", walked_rels)

                with self.client() as cli:
                    rep = assert_outcome_ok(
                        self,
                        cli.call(DEV_CHECK_REF, CheckModuleInput(name="fifo_mod", static_only=True)),
                    ).reports[0]
                    self.assertTrue(rep.ok, f"Non-regular FIFO nodes must be skipped cleanly: {rep}")
                    self.assertEqual(rep.files_scanned, 2)
            finally:
                for p in (root_fifo, ignore_fifo, nested_fifo):
                    if p.exists():
                        p.unlink()

        # 2) Cross-platform synthetic FIFO/socket DirEntry coverage (always runs on Windows and POSIX)
        real_scandir = os.scandir

        class _SyntheticNonRegEntry:
            def __init__(self, name: str, path: str, mode: int) -> None:
                self.name = name
                self.path = path
                self._mode = mode

            def is_symlink(self) -> bool:
                return False

            def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
                return os.stat_result((self._mode, 999, 1, 1, 0, 0, 0, 1, 1, 1))

        class _ScandirWrapper:
            def __init__(self, target: str) -> None:
                self._inner = real_scandir(target)
                self._target = target

            def __enter__(self) -> list[object]:
                items: list[object] = list(self._inner.__enter__())
                if self._target == str(mod_dir):
                    items.append(_SyntheticNonRegEntry("synth_fifo.py", f"{self._target}{os.sep}synth_fifo.py", stat_mod.S_IFIFO | 0o644))
                    items.append(_SyntheticNonRegEntry("synth_sock.py", f"{self._target}{os.sep}synth_sock.py", stat_mod.S_IFSOCK | 0o644))
                return items

            def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
                return bool(self._inner.__exit__(exc_type, exc, tb))

        with patch("os.scandir", side_effect=lambda p: _ScandirWrapper(str(p))):
            synth_roots = _collect_root_entries(
                _MinimalCtx(),  # type: ignore[arg-type]
                "module.source://fifo_mod",
                phys_root_path=str(mod_dir),
            )
            synth_root_names = {u.name for u, _st in synth_roots}
            self.assertNotIn("synth_fifo.py", synth_root_names)
            self.assertNotIn("synth_sock.py", synth_root_names)
            self.assertIn("manifest.json", synth_root_names)

            synth_walked = _walk_source_files_pruned_with_stat(
                _MinimalCtx(),  # type: ignore[arg-type]
                "module.source://fifo_mod",
                "fifo_mod",
                (),
                phys_root_path=str(mod_dir),
            )
            synth_rels = {rel for rel, _u, _st in synth_walked}
            self.assertNotIn("synth_fifo.py", synth_rels)
            self.assertNotIn("synth_sock.py", synth_rels)
            self.assertIn("pkg/real_mod.py", synth_rels)

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_win32_zero_ino_stat_memo_alignment_and_invalidation(self) -> None:
        """Verify Win32 DirEntry.stat().st_ino==0 backfills real lstat ino on miss, hits warm without lstat, and aligns with lstat."""
        import os
        import stat as stat_mod
        import time
        from unittest.mock import patch

        from core.surface.sdk import SemanticUri
        from core.surface.sdk.advanced import VfsStat
        from dev.checker import (
            DevCheckWarmCache,
            _stat_sig_matches,
            _store_stat_memo_entry,
            _validate_manifest_v2,
            check_single_module,
        )
        from yscb.dev.sdk import CheckConfig

        # 1) Direct stat-signature & zero-inode fail-closed invariants
        st_real = VfsStat(exists=True, is_dir=False, is_readonly=False, size_bytes=42, mtime_ns=1000, ino=777)
        st_zero = VfsStat(exists=True, is_dir=False, is_readonly=False, size_bytes=42, mtime_ns=1000, ino=0)
        st_other = VfsStat(exists=True, is_dir=False, is_readonly=False, size_bytes=42, mtime_ns=1000, ino=888)
        self.assertTrue(_stat_sig_matches(1000, 42, 777, st_real))
        self.assertTrue(_stat_sig_matches(1000, 42, 777, st_zero))
        self.assertFalse(_stat_sig_matches(1000, 42, 777, st_other))
        self.assertFalse(_stat_sig_matches(1000, 42, 0, st_zero))
        self.assertFalse(_stat_sig_matches(1000, 42, 0, st_real))

        # Fail-closed when both DirEntry.stat() and os.lstat() yield st_ino == 0
        memo_fc: dict[tuple[str, str], tuple[int, int, int, str]] = {("/fake", "a.py"): (1000, 42, 777, "old")}
        zero_lstat = os.stat_result((stat_mod.S_IFREG | 0o644, 0, 1, 1, 0, 0, 42, 2, 2, 2), {"st_mtime_ns": 2000})
        with patch("os.lstat", return_value=zero_lstat):
            _store_stat_memo_entry(memo_fc, ("/fake", "a.py"), VfsStat(True, False, False, 42, 2000, 0), "new")
        self.assertNotIn(("/fake", "a.py"), memo_fc)

        # 2) End-to-end check_single_module with Win32-simulated scandir (st_ino == 0) vs real os.lstat (st_ino > 0)
        mod_dir = self.create_mock_source_module("win32_ino")
        helper_src = "from __future__ import annotations\ndef ok() -> int:\n    return 1  # pad000000\n"
        helper_py = mod_dir / "helper.py"
        helper_py.write_text(helper_src, encoding="utf-8")
        ignore_f = mod_dir / ".yscbignore"
        ignore_f.write_text("*.tmp_ignored\n", encoding="utf-8")

        old_ns = (time.time_ns() // 1_000_000_000 - 10) * 1_000_000_000
        for p in (mod_dir / "manifest.json", mod_dir / "README.md", mod_dir / "module_entry.py", helper_py, ignore_f):
            os.utime(p, ns=(old_ns, old_ns))

        real_scandir = os.scandir
        real_lstat = os.lstat
        read_log: list[str] = []
        lstat_log: list[str] = []

        class _ZeroInoStat:
            def __init__(self, inner: os.stat_result) -> None:
                self._inner = inner
                self.st_ino = 0

            def __getattr__(self, name: str) -> object:
                return getattr(self._inner, name)

        class _ZeroInoEntry:
            def __init__(self, inner: os.DirEntry[str]) -> None:
                self._inner = inner
                self.name = inner.name
                self.path = inner.path

            def is_symlink(self) -> bool:
                return self._inner.is_symlink()

            def stat(self, *, follow_symlinks: bool = True) -> object:
                return _ZeroInoStat(self._inner.stat(follow_symlinks=follow_symlinks))

        class _Win32Scandir:
            def __init__(self, target: str) -> None:
                self._inner = real_scandir(target)

            def __enter__(self) -> list[_ZeroInoEntry]:
                return [_ZeroInoEntry(e) for e in self._inner.__enter__()]

            def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
                return bool(self._inner.__exit__(exc_type, exc, tb))

        def _spy_lstat(path: object, *args: object, **kwargs: object) -> os.stat_result:
            lstat_log.append(str(path))
            return real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

        class _LocalPhysVfs:
            def _to_path(self, uri: SemanticUri | str) -> Path:
                rel = uri.rel_path if isinstance(uri, SemanticUri) else SemanticUri.parse(uri).rel_path
                sub = rel[len("win32_ino/") :] if rel.startswith("win32_ino/") else ""
                return mod_dir / sub if sub else mod_dir

            def try_get_physical_path(self, uri: SemanticUri | str) -> object:
                u_str = str(uri)
                return str(mod_dir) if u_str == "module.source://win32_ino" else None

            def stat(self, uri: SemanticUri | str) -> VfsStat:
                p = self._to_path(uri)
                if not p.exists():
                    return VfsStat(False, False, False, 0, 0, 0)
                st = real_lstat(p)
                is_d = stat_mod.S_ISDIR(st.st_mode)
                return VfsStat(True, is_d, False, 0 if is_d else int(st.st_size), int(st.st_mtime_ns), int(st.st_ino))

            def read_bytes(self, uri: SemanticUri | str) -> bytes:
                p = self._to_path(uri)
                read_log.append(p.relative_to(mod_dir).as_posix())
                return p.read_bytes()

            def read_text(self, uri: SemanticUri | str) -> str:
                return self.read_bytes(uri).decode("utf-8")

        class _LocalCtx:
            vfs = _LocalPhysVfs()

        ctx = _LocalCtx()
        audit_cache: dict[tuple[object, ...], tuple[object, ...]] = {}
        stat_memo: dict[tuple[str, str], tuple[int, int, int, str]] = {}
        warm_cache = DevCheckWarmCache()
        phys_key = str(mod_dir)

        # Cold run under Win32 scandir (st_ino == 0): must backfill real non-zero lstat ino into memos
        with patch("os.scandir", side_effect=lambda p: _Win32Scandir(str(p))):
            rep1 = check_single_module(
                ctx,  # type: ignore[arg-type]
                "win32_ino",
                static_only=True,
                check_config=CheckConfig(),
                py_audit_cache=audit_cache,  # type: ignore[arg-type]
                py_stat_memo=stat_memo,
                warm_cache=warm_cache,
            )
        self.assertTrue(rep1.ok, f"Cold Win32 scandir check must pass: {rep1}")
        helper_real_ino = int(real_lstat(helper_py).st_ino)
        mf_real_ino = int(real_lstat(mod_dir / "manifest.json").st_ino)
        ig_real_ino = int(real_lstat(ignore_f).st_ino)
        self.assertGreater(helper_real_ino, 0)
        self.assertEqual(stat_memo[(phys_key, "helper.py")][2], helper_real_ino)
        self.assertEqual(warm_cache.manifest_memo[(phys_key, "win32_ino")][2], mf_real_ino)
        self.assertEqual(warm_cache.ignore_memo[phys_key][2], ig_real_ino)

        # Warm run under Win32 scandir (st_ino == 0): zero file reads AND zero per-file os.lstat on warm hit
        read_log.clear()
        lstat_log.clear()
        with (
            patch("os.scandir", side_effect=lambda p: _Win32Scandir(str(p))),
            patch("os.lstat", side_effect=_spy_lstat),
        ):
            rep2 = check_single_module(
                ctx,  # type: ignore[arg-type]
                "win32_ino",
                static_only=True,
                check_config=CheckConfig(),
                py_audit_cache=audit_cache,  # type: ignore[arg-type]
                py_stat_memo=stat_memo,
                warm_cache=warm_cache,
            )
        self.assertTrue(rep2.ok)
        self.assertEqual(read_log, [], f"Warm Win32 scandir must hit stat memo without re-reading: {read_log}")
        self.assertNotIn(str(helper_py), lstat_log, "Warm hit must not issue per-file os.lstat")
        self.assertNotIn(str(mod_dir / "manifest.json"), lstat_log, "Warm manifest hit must not issue os.lstat")

        # Cross-path alignment: lstat-backed _validate_manifest_v2 (no pre_mf_st) hits memo populated by Win32 scandir
        read_log.clear()
        _mf_info, mf_findings = _validate_manifest_v2(
            ctx,  # type: ignore[arg-type]
            "win32_ino",
            "module.source://win32_ino",
            phys_root_key=phys_key,
            now_ns=time.time_ns(),
            warm_cache=warm_cache,
        )
        self.assertEqual(mf_findings, [])
        self.assertEqual(read_log, [], "os.lstat fallback path must align with Win32 scandir warm cache")

        # Cross-path alignment: real non-zero ino run hits memo populated by Win32 scandir
        read_log.clear()
        rep3 = check_single_module(
            ctx,  # type: ignore[arg-type]
            "win32_ino",
            static_only=True,
            check_config=CheckConfig(),
            py_audit_cache=audit_cache,  # type: ignore[arg-type]
            py_stat_memo=stat_memo,
            warm_cache=warm_cache,
        )
        self.assertTrue(rep3.ok)
        self.assertEqual(read_log, [], "Non-zero ino path must hit memo populated by Win32 scandir")

        # Reverse alignment: memo populated by non-zero ino path is hit by Win32 scandir (st_ino == 0)
        stat_memo.clear()
        warm_cache.manifest_memo.clear()
        warm_cache.ignore_memo.clear()
        check_single_module(
            ctx,  # type: ignore[arg-type]
            "win32_ino",
            static_only=True,
            check_config=CheckConfig(),
            py_audit_cache=audit_cache,  # type: ignore[arg-type]
            py_stat_memo=stat_memo,
            warm_cache=warm_cache,
        )
        read_log.clear()
        with patch("os.scandir", side_effect=lambda p: _Win32Scandir(str(p))):
            rep4 = check_single_module(
                ctx,  # type: ignore[arg-type]
                "win32_ino",
                static_only=True,
                check_config=CheckConfig(),
                py_audit_cache=audit_cache,  # type: ignore[arg-type]
                py_stat_memo=stat_memo,
                warm_cache=warm_cache,
            )
        self.assertTrue(rep4.ok)
        self.assertEqual(read_log, [], "Win32 scandir must hit memo populated by non-zero ino path")

        # Inode replacement with identical (mtime_ns, size_bytes): non-zero ino check MUST detect replacement
        bad_src = "from __future__ import annotations\ndef ok() -> int:\n    print(1)\n    return 1\n"
        self.assertEqual(len(bad_src.encode("utf-8")), len(helper_src.encode("utf-8")))
        alt_tmp = mod_dir / "_swap_src.tmp"
        alt_tmp.write_text(bad_src, encoding="utf-8")
        os.utime(alt_tmp, ns=(old_ns, old_ns))
        os.replace(alt_tmp, helper_py)
        self.assertNotEqual(int(real_lstat(helper_py).st_ino), helper_real_ino)
        rep_swap = check_single_module(
            ctx,  # type: ignore[arg-type]
            "win32_ino",
            static_only=True,
            check_config=CheckConfig(),
            py_audit_cache=audit_cache,  # type: ignore[arg-type]
            py_stat_memo=stat_memo,
            warm_cache=warm_cache,
        )
        self.assertFalse(rep_swap.ok)
        self.assertIn("FORBIDDEN_PRINT", _rule_ids(rep_swap))

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_warm_schema_memo_hit_edit_and_delete_invalidation(self) -> None:
        """Verify warm_cache.schema_memo serves zero-read warm hits and invalidates on schema edit or deletion."""
        import os
        import stat as stat_mod
        import time

        from core.surface.sdk import SemanticUri
        from core.surface.sdk.advanced import VfsStat
        from dev.checker import DevCheckWarmCache, check_single_module
        from yscb.dev.sdk import CheckConfig

        mod_dir = self.create_mock_source_module("schema_warm")
        ctb_file = mod_dir / "contributes" / "host_mod.json"
        ctb_file.parent.mkdir(parents=True, exist_ok=True)
        ctb_file.write_text(json.dumps({"rules": ["alpha"]}, indent=2) + "\n", encoding="utf-8")

        host_schema_file = mod_dir.parent.parent / "_fake_host_mod" / "contributes" / "_schema.json"
        host_schema_file.parent.mkdir(parents=True, exist_ok=True)
        schema_str = {
            "points_schema": {
                "type": "object",
                "properties": {"rules": {"type": "array", "items": {"type": "string"}}},
            }
        }
        host_schema_file.write_text(json.dumps(schema_str, indent=2) + "\n", encoding="utf-8")

        old_ns = time.time_ns() - 10_000_000_000
        for p in (mod_dir / "manifest.json", mod_dir / "README.md", mod_dir / "module_entry.py", ctb_file, host_schema_file):
            os.utime(p, ns=(old_ns, old_ns))

        read_log: list[str] = []
        real_lstat = os.lstat

        class _SchemaSpyVfs:
            def _to_path(self, uri: SemanticUri | str) -> tuple[str, Path]:
                parsed = uri if isinstance(uri, SemanticUri) else SemanticUri.parse(uri)
                if parsed.scheme == "module" and parsed.rel_path == "host_mod/contributes/_schema.json":
                    return ("module://host_mod/contributes/_schema.json", host_schema_file)
                rel = parsed.rel_path
                sub = rel[len("schema_warm/") :] if rel.startswith("schema_warm/") else ""
                return (sub or ".", mod_dir / sub if sub else mod_dir)

            def try_get_physical_path(self, uri: SemanticUri | str) -> object:
                return str(mod_dir) if str(uri) == "module.source://schema_warm" else None

            def stat(self, uri: SemanticUri | str) -> VfsStat:
                _label, p = self._to_path(uri)
                if not p.exists():
                    return VfsStat(False, False, False, 0, 0, 0)
                st = real_lstat(p)
                is_d = stat_mod.S_ISDIR(st.st_mode)
                return VfsStat(True, is_d, False, 0 if is_d else int(st.st_size), int(st.st_mtime_ns), int(st.st_ino))

            def read_bytes(self, uri: SemanticUri | str) -> bytes:
                label, p = self._to_path(uri)
                read_log.append(label)
                return p.read_bytes()

            def read_text(self, uri: SemanticUri | str) -> str:
                return self.read_bytes(uri).decode("utf-8")

        class _LocalCtx:
            vfs = _SchemaSpyVfs()

        ctx = _LocalCtx()
        audit_cache: dict[tuple[object, ...], tuple[object, ...]] = {}
        stat_memo: dict[tuple[str, str], tuple[int, int, int, str]] = {}
        warm_cache = DevCheckWarmCache()

        # 1) Cold run populates schema_memo and contributes audit cache
        rep_cold = check_single_module(
            ctx,  # type: ignore[arg-type]
            "schema_warm",
            static_only=True,
            check_config=CheckConfig(),
            py_audit_cache=audit_cache,  # type: ignore[arg-type]
            py_stat_memo=stat_memo,
            warm_cache=warm_cache,
        )
        self.assertTrue(rep_cold.ok, f"Cold schema check must pass: {rep_cold}")
        self.assertIn("host_mod", warm_cache.schema_memo)
        orig_schema_sig = warm_cache.schema_memo["host_mod"][4]
        self.assertTrue(orig_schema_sig)
        self.assertIn("module://host_mod/contributes/_schema.json", read_log)
        self.assertIn("contributes/host_mod.json", read_log)

        # 2) Warm run hits schema_memo and contributes cache with zero reads
        read_log.clear()
        rep_warm = check_single_module(
            ctx,  # type: ignore[arg-type]
            "schema_warm",
            static_only=True,
            check_config=CheckConfig(),
            py_audit_cache=audit_cache,  # type: ignore[arg-type]
            py_stat_memo=stat_memo,
            warm_cache=warm_cache,
        )
        self.assertTrue(rep_warm.ok)
        self.assertEqual(read_log, [], f"Warm schema_memo + contributes hit must perform zero reads: {read_log}")

        # 3) Edit host _schema.json (without touching contributes/host_mod.json) -> immediate violation
        schema_int = {
            "points_schema": {
                "type": "object",
                "properties": {"rules": {"type": "array", "items": {"type": "integer"}}},
            }
        }
        host_schema_file.write_text(json.dumps(schema_int, indent=2) + "\n", encoding="utf-8")
        rep_edit_now = check_single_module(
            ctx,  # type: ignore[arg-type]
            "schema_warm",
            static_only=True,
            check_config=CheckConfig(),
            py_audit_cache=audit_cache,  # type: ignore[arg-type]
            py_stat_memo=stat_memo,
            warm_cache=warm_cache,
        )
        self.assertFalse(rep_edit_now.ok)
        self.assertIn("CONTRIBUTES_SCHEMA_VIOLATION", _rule_ids(rep_edit_now))

        # Backdate edited schema so schema_memo refreshes to the new signature and caches the violation
        edited_ns = old_ns + 2_000_000_000
        os.utime(host_schema_file, ns=(edited_ns, edited_ns))
        rep_edit_aged = check_single_module(
            ctx,  # type: ignore[arg-type]
            "schema_warm",
            static_only=True,
            check_config=CheckConfig(),
            py_audit_cache=audit_cache,  # type: ignore[arg-type]
            py_stat_memo=stat_memo,
            warm_cache=warm_cache,
        )
        self.assertFalse(rep_edit_aged.ok)
        self.assertIn("CONTRIBUTES_SCHEMA_VIOLATION", _rule_ids(rep_edit_aged))
        self.assertNotEqual(warm_cache.schema_memo["host_mod"][4], orig_schema_sig)

        read_log.clear()
        rep_edit_warm = check_single_module(
            ctx,  # type: ignore[arg-type]
            "schema_warm",
            static_only=True,
            check_config=CheckConfig(),
            py_audit_cache=audit_cache,  # type: ignore[arg-type]
            py_stat_memo=stat_memo,
            warm_cache=warm_cache,
        )
        self.assertFalse(rep_edit_warm.ok)
        self.assertIn("CONTRIBUTES_SCHEMA_VIOLATION", _rule_ids(rep_edit_warm))
        self.assertEqual(read_log, [], f"Updated schema violation must serve from warm cache without reads: {read_log}")

        # 4) Delete host _schema.json -> schema_memo entry evicted and stale violation invalidated
        host_schema_file.unlink()
        rep_deleted = check_single_module(
            ctx,  # type: ignore[arg-type]
            "schema_warm",
            static_only=True,
            check_config=CheckConfig(),
            py_audit_cache=audit_cache,  # type: ignore[arg-type]
            py_stat_memo=stat_memo,
            warm_cache=warm_cache,
        )
        self.assertNotIn("host_mod", warm_cache.schema_memo)
        self.assertTrue(rep_deleted.ok, f"Deleting host schema must invalidate cached violation: {rep_deleted}")

    @requires(TestRequirement.WORKSPACE | TestRequirement.ISOLATED_SANDBOX)
    def test_warm_non_py_asset_cache_hit_and_invalidation(self) -> None:
        """Verify non-.py assets (README, configurable, docs, assets, locales) hit warm cache with zero reads and invalidate on edit."""
        import os
        import stat as stat_mod
        import time

        from core.surface.sdk import SemanticUri
        from core.surface.sdk.advanced import VfsStat
        from dev.checker import DevCheckWarmCache, check_single_module
        from yscb.dev.sdk import CheckConfig

        mod_dir = self.create_mock_source_module("non_py_warm")
        cfg_file = mod_dir / "configurable" / "config.project.json.tmpl"
        doc_file = mod_dir / "docs" / "guide.md"
        asset_doc = mod_dir / "assets" / "usage_guide.md"
        loc_file = mod_dir / "locales" / "en.json"
        readme_file = mod_dir / "README.md"
        for f in (cfg_file, doc_file, asset_doc, loc_file):
            f.parent.mkdir(parents=True, exist_ok=True)
        cfg_file.write_text('{"enabled": true}\n', encoding="utf-8")
        doc_file.write_text("# Guide\nClean reference documentation.\n", encoding="utf-8")
        asset_doc.write_text("# Usage\nClean usage guide.\n", encoding="utf-8")
        loc_file.write_text('{"greeting": "hello"}\n', encoding="utf-8")
        readme_clean = "# non_py_warm\nClean module overview.\n"
        readme_file.write_text(readme_clean, encoding="utf-8")

        old_ns = time.time_ns() - 10_000_000_000
        for p in (mod_dir / "manifest.json", mod_dir / "module_entry.py", readme_file, cfg_file, doc_file, asset_doc, loc_file):
            os.utime(p, ns=(old_ns, old_ns))

        read_log: list[str] = []
        real_lstat = os.lstat

        class _AssetSpyVfs:
            def _to_path(self, uri: SemanticUri | str) -> Path:
                rel = uri.rel_path if isinstance(uri, SemanticUri) else SemanticUri.parse(uri).rel_path
                sub = rel[len("non_py_warm/") :] if rel.startswith("non_py_warm/") else ""
                return mod_dir / sub if sub else mod_dir

            def try_get_physical_path(self, uri: SemanticUri | str) -> object:
                return str(mod_dir) if str(uri) == "module.source://non_py_warm" else None

            def stat(self, uri: SemanticUri | str) -> VfsStat:
                p = self._to_path(uri)
                if not p.exists():
                    return VfsStat(False, False, False, 0, 0, 0)
                st = real_lstat(p)
                is_d = stat_mod.S_ISDIR(st.st_mode)
                return VfsStat(True, is_d, False, 0 if is_d else int(st.st_size), int(st.st_mtime_ns), int(st.st_ino))

            def read_bytes(self, uri: SemanticUri | str) -> bytes:
                p = self._to_path(uri)
                read_log.append(p.relative_to(mod_dir).as_posix())
                return p.read_bytes()

            def read_text(self, uri: SemanticUri | str) -> str:
                return self.read_bytes(uri).decode("utf-8")

        class _LocalCtx:
            vfs = _AssetSpyVfs()

        ctx = _LocalCtx()
        audit_cache: dict[tuple[object, ...], tuple[object, ...]] = {}
        stat_memo: dict[tuple[str, str], tuple[int, int, int, str]] = {}
        warm_cache = DevCheckWarmCache()
        phys_key = str(mod_dir)

        def _run_check() -> ModuleCheckReport:
            return check_single_module(
                ctx,  # type: ignore[arg-type]
                "non_py_warm",
                static_only=True,
                check_config=CheckConfig(),
                py_audit_cache=audit_cache,  # type: ignore[arg-type]
                py_stat_memo=stat_memo,
                warm_cache=warm_cache,
            )

        # 1) Cold run: populates stat_memo for all non-.py assets and reads README.md only once
        rep_cold = _run_check()
        self.assertTrue(rep_cold.ok, f"Cold non-.py asset check must pass: {rep_cold}")
        self.assertEqual(read_log.count("README.md"), 1, f"README.md must be read once on cold run: {read_log}")
        for rel in ("README.md", "configurable/config.project.json.tmpl", "docs/guide.md", "assets/usage_guide.md", "locales/en.json"):
            self.assertIn((phys_key, rel), stat_memo)

        # 2) Warm run: zero reads across all non-.py and .py assets
        read_log.clear()
        rep_warm = _run_check()
        self.assertTrue(rep_warm.ok)
        self.assertEqual(read_log, [], f"Warm non-.py check must perform zero reads: {read_log}")

        # 3) Mutate README.md -> empty check + docs pollution both invalidate immediately
        readme_file.write_text("   \n", encoding="utf-8")
        rep_rm_empty = _run_check()
        self.assertFalse(rep_rm_empty.ok)
        self.assertIn("MODULE_README_MISSING", _rule_ids(rep_rm_empty))

        readme_file.write_text("# non_py_warm\nSee project://source/dev/x.py\n", encoding="utf-8")
        rep_rm_poll = _run_check()
        self.assertFalse(rep_rm_poll.ok)
        self.assertIn("DOCS_PATH_POLLUTION", _rule_ids(rep_rm_poll))
        readme_file.write_text(readme_clean, encoding="utf-8")

        # 4) Mutate configurable/, docs/, assets/, locales/ -> each invalidates immediately
        cfg_file.write_text("{broken json\n", encoding="utf-8")
        rep_cfg = _run_check()
        self.assertFalse(rep_cfg.ok)
        self.assertIn("INVALID_CONFIGURABLE_FILE", _rule_ids(rep_cfg))
        cfg_file.write_text('{"enabled": true}\n', encoding="utf-8")

        doc_file.write_text("# Guide\nSee yscb://source/dev/\n", encoding="utf-8")
        rep_doc = _run_check()
        self.assertFalse(rep_doc.ok)
        self.assertIn("DOCS_PATH_POLLUTION", _rule_ids(rep_doc))
        doc_file.write_text("# Guide\nClean reference documentation.\n", encoding="utf-8")

        asset_doc.write_text("# Usage\nRefers to FR-01 internal tag.\n", encoding="utf-8")
        rep_asset = _run_check()
        self.assertFalse(rep_asset.ok)
        self.assertIn("DOCS_INTERNAL_TAG_POLLUTION", _rule_ids(rep_asset))
        asset_doc.write_text("# Usage\nClean usage guide.\n", encoding="utf-8")

        loc_file.write_text('["not-an-object"]\n', encoding="utf-8")
        rep_loc = _run_check()
        self.assertFalse(rep_loc.ok)
        self.assertIn("LOCALE_JSON_INVALID", _rule_ids(rep_loc))
        loc_file.write_text('{"greeting": "hello"}\n', encoding="utf-8")

        self.assertTrue(_run_check().ok, "Restored clean non-.py assets must pass")
