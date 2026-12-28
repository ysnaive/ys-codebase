"""Dev 2.0 universal static & contract checker (`dev check`) self-hosted tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence

from core.surface.sdk import ErrorCode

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
    """Verify all 34 universal `dev check` rules, config overrides, and edge cases."""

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
        if inst.returncode == 4 and "--approve=" in inst.stderr:
            tok = inst.stderr.split("--approve=", 1)[1].split()[0].strip()
            inst = self.run_cli(["install", "ext_val@build", "--force", f"--approve={tok}"])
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

        # 2) Verify _get_cached_packages_distributions caches per (sys.executable, sys.path)
        _PKG_DISTS_CACHE.clear()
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
        _PKG_DISTS_CACHE.clear()

    def test_manual_yscb_dev_skill_declaration_and_asset_invariants(self) -> None:
        dev_root = Path(__file__).resolve().parent.parent
        contrib_aw = json.loads((dev_root / "contributes" / "agents-workflow.json").read_text(encoding="utf-8"))
        skill_decl = contrib_aw.get("skills", {}).get("manual-yscb-dev", {})
        self.assertEqual(skill_decl.get("source"), "module://dev/assets/skills/manual-yscb-dev")
        self.assertEqual(skill_decl.get("kind"), "manual")
        self.assertEqual(skill_decl.get("trigger"), "passive")

        skill_md_path = dev_root / "assets" / "skills" / "manual-yscb-dev" / "SKILL.md"
        self.assertTrue(skill_md_path.is_file(), f"Missing {skill_md_path}")
        skill_text = skill_md_path.read_text(encoding="utf-8")
        self.assertIn("name: manual-yscb-dev", skill_text)
        self.assertNotIn("yscb dev ", skill_text)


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
