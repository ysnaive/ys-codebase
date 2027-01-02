"""Core 2.0 launcher (`yscb.py`) static AST, runtime type-hint, and Python 3.11 compatibility audits."""

from __future__ import annotations

import ast
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import importlib.util
import inspect
import json
from pathlib import Path
import sys
import threading
import types
from typing import Final, Iterator, Sequence
from unittest import mock
import warnings

from dev.testing import LogicalTestFixture

from _ast_audit_helpers import (
    _BOOT_DELEGATE_FNS,
    _assert_module_class_self_attrs,
    _assert_no_unused_private_module_symbols,
    _audit_scoped_globals_classes_and_imports,
    _walk_runtime_type_hints,
)
from _unit_helpers import check
from _paths import LAUNCHER_2_0_PATH

_ALLOWED_DELEGATE_MODULES: Final[frozenset[str]] = frozenset(
    {"core.foundation", "core.surface.cli", "core.surface.bootstrap"}
)


def _audit_pure_stdlib_imports(tree: ast.Module, label: str) -> None:
    allowed_stdlib = set(sys.stdlib_module_names) | {"__future__"}

    def _visit(node: ast.AST, in_delegate_fn: bool) -> None:
        now_in_delegate = in_delegate_fn or (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _BOOT_DELEGATE_FNS
        )
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_pkg = alias.name.split(".", 1)[0]
                check(
                    top_pkg in allowed_stdlib,
                    lambda m=alias.name, ln=node.lineno: f"Non-stdlib import '{m}' forbidden in {label}:{ln}",
                )
        elif isinstance(node, ast.ImportFrom):
            mod_str = node.module or ""
            top_pkg = mod_str.split(".", 1)[0]
            if not (now_in_delegate and node.level == 0 and mod_str in _ALLOWED_DELEGATE_MODULES):
                check(
                    node.level == 0 and top_pkg in allowed_stdlib,
                    lambda m=mod_str, ln=node.lineno: f"Non-stdlib from-import '{m}' forbidden in {label}:{ln}",
                )
        for ch in ast.iter_child_nodes(node):
            _visit(ch, now_in_delegate)

    _visit(tree, False)


def _verify_loaded_module_runtime_hints(
    mod: types.ModuleType, mod_name: str, src_path: Path
) -> None:
    _walk_runtime_type_hints(mod, mod_name, set())
    tree = ast.parse(src_path.read_text(encoding="utf-8"), filename=src_path.name)
    _assert_module_class_self_attrs(mod, mod_name, tree)
    ns_classes = {k: v for k, v in inspect.getmembers_static(mod) if inspect.isclass(v)}
    for sub in ast.walk(tree):
        if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name) and isinstance(sub.ctx, ast.Load):
            target_cls = ns_classes.get(sub.value.id)
            if target_cls is None:
                continue
            valid = {k for base_c in target_cls.__mro__ for k, _ in inspect.getmembers_static(base_c)}
            check(
                sub.attr in valid,
                lambda c=sub.value.id, a=sub.attr, ln=sub.lineno: f"Undefined {c}.{a} in {src_path.name}:{ln}",
            )


@contextlib.contextmanager
def _load_launcher_module(launcher_path: Path) -> Iterator[tuple[types.ModuleType, str]]:
    mod_name = "_yscb_launcher_runtime_audit"
    spec = importlib.util.spec_from_file_location(mod_name, str(launcher_path))
    if spec is None or spec.loader is None:
        raise AssertionError(f"Unable to build import spec for launcher: {launcher_path}")
    mod = importlib.util.module_from_spec(spec)
    prev = sys.modules.get(mod_name)
    sys.modules[mod_name] = mod
    try:
        spec.loader.exec_module(mod)
        yield (mod, mod_name)
    finally:
        if prev is None:
            sys.modules.pop(mod_name, None)
        else:
            sys.modules[mod_name] = prev


def _extract_ast_node_slice(raw_lines: Sequence[bytes], node: ast.AST) -> str:
    lineno = getattr(node, "lineno", None)
    end_lineno = getattr(node, "end_lineno", None)
    col = getattr(node, "col_offset", None)
    end_col = getattr(node, "end_col_offset", None)
    if lineno is None or end_lineno is None or col is None or end_col is None:
        return ""
    if lineno == end_lineno:
        return raw_lines[lineno - 1][col:end_col].decode("utf-8", errors="replace")
    parts = [raw_lines[lineno - 1][col:]]
    parts.extend(raw_lines[lineno : end_lineno - 1])
    parts.append(raw_lines[end_lineno - 1][:end_col])
    return b"".join(parts).decode("utf-8", errors="replace")


def _assert_py311_fstring_compat(raw_bytes: bytes, label: str) -> None:
    src = raw_bytes.decode("utf-8")
    raw_lines = raw_bytes.splitlines(keepends=True)
    tree = ast.parse(src, filename=label)
    for node in ast.walk(tree):
        if isinstance(node, ast.FormattedValue):
            seg = _extract_ast_node_slice(raw_lines, node.value)
            check(
                "\\" not in seg,
                lambda r=label, ln=node.lineno, s=seg: (
                    f"Python 3.11 incompatibility: backslash inside f-string expression at {r}:{ln}: {s!r}"
                ),
            )


class TestLauncherAudit(LogicalTestFixture):
    """Permanent Core 2.0 guards for `yscb.py` and `scripts/bootstrap_cabin.py`."""

    def _resolve_launcher_path(self) -> Path:
        if LAUNCHER_2_0_PATH.is_file():
            return LAUNCHER_2_0_PATH
        worker_launcher = self._worker_ctx.launcher_script
        if worker_launcher is not None and worker_launcher.is_file():
            return worker_launcher
        raise AssertionError(
            f"Missing Core 2.0 launcher yscb.py (checked {LAUNCHER_2_0_PATH} and {worker_launcher})"
        )

    def _parse_launcher(self) -> tuple[Path, ast.Module]:
        launcher_path = self._resolve_launcher_path()
        src = launcher_path.read_text(encoding="utf-8")
        return (launcher_path, ast.parse(src, filename=launcher_path.name))

    def test_launcher_pure_stdlib_imports(self) -> None:
        launcher_path, tree = self._parse_launcher()
        _audit_pure_stdlib_imports(tree, launcher_path.name)

    def test_launcher_globals_and_top_level_import_discipline(self) -> None:
        launcher_path, tree = self._parse_launcher()
        _audit_scoped_globals_classes_and_imports(
            tree.body, launcher_path.name, scope_kind="top", cls_owner=None
        )

    def test_launcher_no_unused_private_symbols(self) -> None:
        launcher_path, tree = self._parse_launcher()
        _assert_no_unused_private_module_symbols(tree, launcher_path.name)

    def test_launcher_runtime_type_hints_and_self_attrs(self) -> None:
        launcher_path = self._resolve_launcher_path()
        with _load_launcher_module(launcher_path) as (mod, mod_name):
            check(
                mod.__file__ is not None and Path(mod.__file__).resolve() == launcher_path.resolve(),
                "Launcher module resolution mismatch",
            )
            _verify_loaded_module_runtime_hints(mod, mod_name, launcher_path)

    def test_launcher_and_bootstrap_py311_fstring_compat(self) -> None:
        launcher_path = self._resolve_launcher_path()
        targets: list[Path] = [launcher_path]
        for script_rel in ("bootstrap_cabin.py", "ci_release_pipeline.py"):
            cand = launcher_path.parent / "scripts" / script_rel
            if cand.is_file():
                targets.append(cand)
        for py_path in targets:
            _assert_py311_fstring_compat(py_path.read_bytes(), py_path.name)
            if py_path != launcher_path:
                _audit_pure_stdlib_imports(
                    ast.parse(py_path.read_text(encoding="utf-8"), filename=py_path.name),
                    py_path.name,
                )

    def test_launcher_and_core_default_urls_sync(self) -> None:
        from core.surface.cli import (
            CLI_DEFAULT_PROVIDER_URL,
            CLI_DEFAULT_SELF_UPDATE_URL,
            CORE_BOOTSTRAP_PROTOCOL_VERSION,
        )
        from core.surface.cli.parser import _GLOBAL_RESERVED_FLAGS

        launcher_path = self._resolve_launcher_path()
        with _load_launcher_module(launcher_path) as (mod, _mod_name):
            self.assertEqual(mod.DEFAULT_PROVIDER_URL, "https://dl.ysnaive.com/yscb")
            self.assertEqual(mod.DEFAULT_SELF_UPDATE_URL, "https://dl.ysnaive.com/yscb/yscb.py")
            self.assertEqual(mod.DEFAULT_PROVIDER_URL, CLI_DEFAULT_PROVIDER_URL)
            self.assertEqual(mod.DEFAULT_SELF_UPDATE_URL, CLI_DEFAULT_SELF_UPDATE_URL)
            self.assertNotEqual(mod.DEFAULT_PROVIDER_URL, mod.DEFAULT_SELF_UPDATE_URL)
            self.assertEqual(mod.BOOTSTRAP_PROTOCOL_VERSION, CORE_BOOTSTRAP_PROTOCOL_VERSION)
            self.assertEqual(mod._GLOBAL_LAUNCHER_FLAGS | {"--approve", "--host-dir"}, _GLOBAL_RESERVED_FLAGS)

    def test_launcher_audit_guards_reject_violations(self) -> None:
        with self.assertRaises(AssertionError):
            _audit_pure_stdlib_imports(ast.parse("import third_party_pkg\n"), "bad_stdlib.py")
        with self.assertRaises(AssertionError):
            _audit_pure_stdlib_imports(
                ast.parse("def _delegate_to_microkernel():\n    from core.packaging import env\n"),
                "bad_delegate.py",
            )
        with self.assertRaises(AssertionError):
            _audit_scoped_globals_classes_and_imports(
                ast.parse("_CACHE = []\n").body, "bad_global.py", scope_kind="top", cls_owner=None
            )
        with self.assertRaises(AssertionError):
            _audit_scoped_globals_classes_and_imports(
                ast.parse("class Box:\n    ITEMS = {}\n").body, "bad_cls.py", scope_kind="top", cls_owner=None
            )
        with self.assertRaises(AssertionError):
            _audit_scoped_globals_classes_and_imports(
                ast.parse("if True:\n    import json\n").body, "bad_imp.py", scope_kind="top", cls_owner=None
            )
        with self.assertRaises(AssertionError):
            _assert_no_unused_private_module_symbols(ast.parse("def _dead() -> None:\n    pass\n"), "bad_priv.py")
        with self.assertRaises(AssertionError):
            _assert_no_unused_private_module_symbols(
                ast.parse("class C:\n    def _dead_m(self) -> None:\n        pass\n"), "bad_priv_m.py"
            )
        bad_fstr = 'x = f"{\\"a\\"}"\n'.encode("utf-8")
        with self.assertRaises((AssertionError, SyntaxError)):
            _assert_py311_fstring_compat(bad_fstr, "bad_fstr.py")

    def test_launcher_http_security_socket_close_and_flag_decoupling(self) -> None:
        launcher_path = self._resolve_launcher_path()
        with _load_launcher_module(launcher_path) as (mod, _mod_name):
            for bad_url in (
                "https://user:pass@example.com/yscb/core/index.json",
                "http://user@127.0.0.1:8000/index.json",
                "http://example.com/yscb/core/index.json",
                "https://example.com/bad\r\nheader",
            ):
                with self.assertRaises(mod._BootstrapSecurityError):
                    mod._validate_http_url(bad_url)

            # Verify HTTPError stream is closed cleanly without ResourceWarning
            class _Err404Handler(BaseHTTPRequestHandler):
                def do_GET(self) -> None:  # noqa: N802
                    self.send_response(404)
                    self.send_header("Content-Length", "9")
                    self.end_headers()
                    self.wfile.write(b"not found")

                def log_message(self, format: str, *args: object) -> None:
                    _ = (format, args)

            srv = HTTPServer(("127.0.0.1", 0), _Err404Handler)
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                url_404 = f"http://127.0.0.1:{srv.server_port}/missing.json"
                with warnings.catch_warnings(record=True) as caught:
                    warnings.simplefilter("always", ResourceWarning)
                    with self.assertRaises(mod._BootstrapTransportError) as ctx_err:
                        mod._fetch_bytes_from_source(url_404, self.temp_dir, 4096)
                    self.assertEqual(ctx_err.exception.http_status, 404)
                    check(not [w for w in caught if issubclass(w.category, ResourceWarning)], f"Socket leaked: {caught}")
            finally:
                srv.shutdown()
                srv.server_close()
                th.join(timeout=5.0)

            # Verify generic --host-dir extraction without business-flag hardcoding
            hd1, rest1 = mod._extract_host_dir_flag(["dev", "check", "--unknown-flag", "--host-dir", "/tmp/ws"])
            self.assertEqual(hd1, "/tmp/ws")
            self.assertEqual(rest1, ["dev", "check", "--unknown-flag"])
            hd2, rest2 = mod._extract_host_dir_flag(["ast", "grep", "--pattern", "--host-dir=lit", "--host-dir", "/tmp/ws"])
            self.assertEqual(hd2, "/tmp/ws")
            self.assertEqual(rest2, ["ast", "grep", "--pattern", "--host-dir=lit"])

            # Verify self-update rejects malformed --sha256 before network I/O
            rc_bad_sha = mod._handle_self_update(
                ["--sha256=not_hex", "--allow-bootstrap-mutation"],
                self.temp_dir,
                self.temp_dir,
                launcher_path,
                json_mode=False,
            )
            self.assertEqual(rc_bad_sha, 2)

    @contextlib.contextmanager
    def _load_root_script(self, script_rel: str, mod_name: str) -> Iterator[types.ModuleType]:
        script_path = self._resolve_launcher_path().parent / "scripts" / script_rel
        check(script_path.is_file(), f"Missing root script: {script_path}")
        spec = importlib.util.spec_from_file_location(mod_name, str(script_path))
        if spec is None or spec.loader is None:
            raise AssertionError(f"Unable to build import spec for {script_path}")
        mod = importlib.util.module_from_spec(spec)
        prev = sys.modules.get(mod_name)
        sys.modules[mod_name] = mod
        try:
            spec.loader.exec_module(mod)
            yield mod
        finally:
            if prev is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = prev

    def test_bootstrap_cabin_rolls_back_host_config_on_early_nonzero_rc(self) -> None:
        with self._load_root_script("bootstrap_cabin.py", "_yscb_test_bootstrap_cabin") as boot_mod:
            ws = self.temp_dir / "boot_rb"
            for mid in ("core", "dev"):
                src = ws / "yscb" / "source" / mid
                (src / "configurable").mkdir(parents=True, exist_ok=True)
                (src / "manifest.json").write_text(
                    json.dumps({"id": mid, "version": "2.0.0.0", "description": mid}),
                    encoding="utf-8",
                )
                if mid == "core":
                    (src / "configurable" / "config.project.json.tmpl").write_text(
                        json.dumps({"project_root": "./"}), encoding="utf-8"
                    )
            launcher = ws / "yscb.py"
            launcher.write_text("# stub\n", encoding="utf-8")
            script_stub = ws / "scripts" / "bootstrap_cabin.py"
            script_stub.parent.mkdir(parents=True, exist_ok=True)
            paths = boot_mod.resolve_cabin_paths(script_stub)

            # Case 1: Existing yscb.config.json with extra modules must be atomically restored on non-zero rc
            orig_doc = {
                "yscb_root": "./yscb",
                "default_provider": "./yscb/release",
                "installed_modules": {
                    "core": {"version": "2.0.0.0", "installed_at": "2026-01-01T00:00:00Z", "provider": "./yscb/release"},
                    "ast": {"version": "2.0.0.0", "installed_at": "2026-01-01T00:00:00Z", "provider": "./yscb/release"},
                },
            }
            orig_bytes = (json.dumps(orig_doc, indent=2) + "\n").encode("utf-8")
            paths.host_config_path.write_bytes(orig_bytes)

            with mock.patch.object(boot_mod, "_run_cabin_cli", return_value=7):
                rc = boot_mod.bootstrap_cabin(paths, force_reseed=True)
            self.assertEqual(rc, 7)
            self.assertEqual(paths.host_config_path.read_bytes(), orig_bytes)

            # Case 2: Fresh checkout (no prior yscb.config.json) cleans partial config on failure
            paths.host_config_path.unlink()
            with mock.patch.object(boot_mod, "_run_cabin_cli", return_value=3):
                rc_fresh = boot_mod.bootstrap_cabin(paths, force_reseed=True)
            self.assertEqual(rc_fresh, 3)
            self.assertFalse(paths.host_config_path.exists())

    def test_ci_release_pipeline_semver_constraints_detect_and_cascade_hold(self) -> None:
        with self._load_root_script("ci_release_pipeline.py", "_yscb_test_ci_pipeline") as ci_mod:
            sv_alpha = ci_mod.SemVer4.parse("2.0.0.0-alpha.1")
            sv_rc = ci_mod.SemVer4.parse("2.0.0.0-rc.1")
            sv_rel = ci_mod.SemVer4.parse("2.0.0.0")
            sv_rev1 = ci_mod.SemVer4.parse("2.0.0.1")
            check(sv_alpha < sv_rc < sv_rel < sv_rev1, "Prerelease ordering mismatch")
            self.assertEqual(str(sv_rc), "2.0.0-rc.1")
            self.assertTrue(ci_mod.version_satisfies(ci_mod.SemVer4.parse("2.3.0.0"), "~=2.0.0.0"))
            self.assertFalse(ci_mod.version_satisfies(ci_mod.SemVer4.parse("3.0.0.0"), "~=2.0.0.0"))
            self.assertTrue(ci_mod.version_satisfies(ci_mod.SemVer4.parse("2.1.0.0"), "^=2.0.0.0"))
            self.assertTrue(ci_mod.version_satisfies(ci_mod.SemVer4.parse("2.0.4.0"), "2.0.*"))
            self.assertFalse(ci_mod.version_satisfies(sv_rc, "2.0.*"))
            self.assertTrue(ci_mod.version_satisfies(ci_mod.SemVer4.parse("2.2.0.0"), ">=2.0.0.0,!=2.1.*,<3.0.0.0"))
            self.assertFalse(ci_mod.version_satisfies(ci_mod.SemVer4.parse("2.1.5.0"), ">=2.0.0.0,!=2.1.*,<3.0.0.0"))

            # Verify URL validation & atomic write
            for bad_u in ("http://example.com/a", "https://u:p@example.com/a"):
                with self.assertRaises(ValueError):
                    ci_mod._validate_remote_url(bad_u)
            out_json = self.temp_dir / "ci_out.json"
            ci_mod._atomic_write_json(out_json, {"ok": True})
            self.assertEqual(json.loads(out_json.read_text(encoding="utf-8")), {"ok": True})
            self.assertEqual([p.name for p in self.temp_dir.glob("*.tmp")], [])

            # Verify detect_releases immutable field guard + plan_publish cascade hold
            repo = self.temp_dir / "ci_repo"
            repo.mkdir(parents=True, exist_ok=True)
            (repo / "yscb.py").write_text('__version__: Final[str] = "2.0.0.0"\n', encoding="utf-8")
            sha_a = hashlib.sha256(b"a").hexdigest()
            sha_b = hashlib.sha256(b"b").hexdigest()
            sha_bad = hashlib.sha256(b"tampered").hexdigest()
            for mid, ver, deps, sha in (
                ("alpha", "2.0.1.0", {}, sha_a),
                ("beta", "2.0.0.0", {"alpha": "~=2.0.1.0"}, sha_b),
            ):
                (repo / "yscb" / "source" / mid).mkdir(parents=True, exist_ok=True)
                (repo / "yscb" / "source" / mid / "manifest.json").write_text(
                    json.dumps({"id": mid, "version": ver, "dependencies": deps}), encoding="utf-8"
                )
                (repo / "yscb" / "release" / mid).mkdir(parents=True, exist_ok=True)
                (repo / "yscb" / "release" / mid / "index.json").write_text(
                    json.dumps({
                        "module_id": mid,
                        "versions": [ver],
                        "releases": {
                            ver: {"version": ver, "sha256": sha, "released_at": "2026-01-01T00:00:00Z", "status": "active", "yanked": False, "dependencies": deps}
                        },
                    }),
                    encoding="utf-8",
                )

            det_ok = ci_mod.detect_releases(repo, remote_fetcher=lambda _u: None)
            self.assertEqual(det_ok["detect_errors"], {})
            self.assertIn("alpha", det_ok["pending_modules"])
            self.assertIn("beta", det_ok["pending_modules"])

            plan = ci_mod.plan_publish(
                repo,
                det_ok,
                {"alpha": {"ok": False, "error": "unit fail"}, "beta": {"ok": True}},
            )
            self.assertIn("alpha", plan["failed_modules"])
            self.assertIn("beta", plan["held_modules"])
            self.assertEqual(plan["publish_modules"], [])

            # Immutable sha256 mutation must be caught by detect_releases
            remote_tampered = json.dumps({
                "module_id": "alpha",
                "versions": ["2.0.1.0"],
                "releases": {
                    "2.0.1.0": {"version": "2.0.1.0", "sha256": sha_bad, "released_at": "2026-01-01T00:00:00Z", "status": "active", "yanked": False, "dependencies": {}}
                },
            }).encode("utf-8")
            det_bad = ci_mod.detect_releases(
                repo,
                remote_fetcher=lambda u: remote_tampered if u.endswith("/alpha/index.json") else None,
            )
            self.assertIn("alpha", det_bad["detect_errors"])
            self.assertIn("Immutable field 'sha256'", det_bad["detect_errors"]["alpha"])
