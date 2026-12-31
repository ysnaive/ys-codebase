"""Core 2.0 launcher (`yscb.py`) static AST, runtime type-hint, and Python 3.11 compatibility audits."""

from __future__ import annotations

import ast
import contextlib
import importlib.util
import inspect
from pathlib import Path
import sys
import types
from typing import Final, Iterator, Sequence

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
        cabin_boot = launcher_path.parent / "scripts" / "bootstrap_cabin.py"
        if cabin_boot.is_file():
            targets.append(cabin_boot)
        for py_path in targets:
            _assert_py311_fstring_compat(py_path.read_bytes(), py_path.name)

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
