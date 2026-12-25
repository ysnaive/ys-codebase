"""Core 2.0 launcher (`yscb.py`) static AST, runtime type-hint, and Python 3.11 compatibility audits."""

from __future__ import annotations

import ast
import contextlib
import importlib.util
import inspect
from pathlib import Path
import sys
import types
import typing
from typing import Final, Iterator, Optional, Sequence

from dev.testing import LogicalTestFixture

from _harness import check
from _paths import LAUNCHER_2_0_PATH

_IMMUTABLE_GLOBAL_CALLS: Final[frozenset[str]] = frozenset(
    {
        "WinDLL",
        "POINTER",
        "frozenset",
        "tuple",
        "TypeVar",
        "NewType",
        "compile",
        "ModuleId",
        "TaskId",
        "EventId",
        "EventMetadata",
        "min",
        "max",
        "float",
        "int",
        "str",
        "bool",
        "bytes",
        "MappingProxyType",
        "CDLL",
        "CFUNCTYPE",
        "WINFUNCTYPE",
        "Struct",
        "_resolve_msg_dontwait",
        "isfile",
    }
)
_IMMUTABLE_CLASS_EXTRA_CALLS: Final[frozenset[str]] = frozenset(
    {"field", "auto", "DaemonConnectionConfig"}
)
_PRIVATE_CLASSVAR_SYNC_CALLS: Final[frozenset[str]] = frozenset(
    {"Lock", "RLock", "WeakKeyDictionary", "WeakSet"}
)
_BOOT_DELEGATE_FNS: Final[frozenset[str]] = frozenset(
    {"_delegate_to_microkernel", "_lazy_open_kernel_session", "_lazy_builtin_indices"}
)
_ALLOWED_DELEGATE_MODULES: Final[frozenset[str]] = frozenset(
    {"core.foundation", "core.surface.cli", "core.surface.bootstrap"}
)
_PLATFORM_CONDITIONAL_STDLIB_IMPORTS: Final[frozenset[str]] = frozenset(
    {"ctypes", "msvcrt", "fcntl", "resource", "winreg", "termios"}
)


def _is_mutable_global_expr(expr: Optional[ast.expr]) -> bool:
    if expr is None:
        return False
    if isinstance(expr, (ast.Dict, ast.List, ast.Set, ast.DictComp, ast.ListComp, ast.SetComp)):
        return True
    if isinstance(expr, ast.BoolOp):
        return any(_is_mutable_global_expr(v) for v in expr.values)
    if isinstance(expr, ast.BinOp):
        return _is_mutable_global_expr(expr.left) or _is_mutable_global_expr(expr.right)
    if isinstance(expr, ast.IfExp):
        return _is_mutable_global_expr(expr.body) or _is_mutable_global_expr(expr.orelse)
    if isinstance(expr, ast.NamedExpr):
        return _is_mutable_global_expr(expr.value)
    if isinstance(expr, ast.Call):
        fn = expr.func
        callee = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
        return callee not in _IMMUTABLE_GLOBAL_CALLS
    return False


def _has_classvar_annotation(stmt: ast.stmt) -> bool:
    if not isinstance(stmt, ast.AnnAssign):
        return False
    return any(isinstance(n, ast.Name) and n.id == "ClassVar" for n in ast.walk(stmt.annotation))


def _is_mutable_class_attr_expr(cls_node: ast.ClassDef, ch: ast.Assign | ast.AnnAssign) -> bool:
    expr = ch.value
    if not _is_mutable_global_expr(expr):
        return False
    if isinstance(expr, ast.Call):
        fn = expr.func
        callee = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
        if callee in _IMMUTABLE_CLASS_EXTRA_CALLS:
            return False
        if cls_node.name.startswith("_") and _has_classvar_annotation(ch) and callee in _PRIVATE_CLASSVAR_SYNC_CALLS:
            return False
    return True


def _is_type_checking_guard(test_expr: ast.expr) -> bool:
    return (isinstance(test_expr, ast.Name) and test_expr.id == "TYPE_CHECKING") or (
        isinstance(test_expr, ast.Attribute) and test_expr.attr == "TYPE_CHECKING"
    )


def _is_platform_guard_expr(test_expr: ast.expr) -> bool:
    unparsed = ast.unparse(test_expr)
    return any(tok in unparsed for tok in ("IS_WINDOWS", "os.name", "sys.platform", "O_NOFOLLOW"))


def _iter_control_flow_child_blocks(stmt: ast.stmt) -> list[list[ast.stmt]]:
    if isinstance(stmt, (ast.If, ast.For, ast.AsyncFor, ast.While)):
        return [stmt.body, stmt.orelse]
    if isinstance(stmt, (ast.With, ast.AsyncWith)):
        return [stmt.body]
    if isinstance(stmt, (ast.Try, ast.TryStar)):
        return [stmt.body, *[h.body for h in stmt.handlers], stmt.orelse, stmt.finalbody]
    if isinstance(stmt, ast.Match):
        return [c.body for c in stmt.cases]
    return []


def _assert_no_unused_private_module_symbols(tree: ast.Module, label: str) -> None:
    defs: dict[str, int] = {}
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and stmt.name.startswith("_") and not stmt.name.startswith("__"):
            defs[stmt.name] = stmt.lineno
        elif isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                if isinstance(t, ast.Name) and t.id.startswith("_") and not t.id.startswith("__"):
                    defs[t.id] = stmt.lineno
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id.startswith("_") and not stmt.target.id.startswith("__"):
            defs[stmt.target.id] = stmt.lineno
        elif isinstance(stmt, ast.If):
            for sub in stmt.body + stmt.orelse:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and sub.name.startswith("_") and not sub.name.startswith("__"):
                    defs[sub.name] = sub.lineno
                elif isinstance(sub, ast.Assign):
                    for t in sub.targets:
                        if isinstance(t, ast.Name) and t.id.startswith("_") and not t.id.startswith("__"):
                            defs[t.id] = sub.lineno
                elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name) and sub.target.id.startswith("_") and not sub.target.id.startswith("__"):
                    defs[sub.target.id] = sub.lineno
    loads = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    attr_loads = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load)} | loads
    for nm, ln in defs.items():
        check(nm in loads, lambda name=nm, line=ln: f"Unused private module symbol '{name}' in {label}:{line}")
    for stmt in ast.walk(tree):
        if isinstance(stmt, ast.ClassDef):
            for ch in stmt.body:
                if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)) and ch.name.startswith("_") and not ch.name.startswith("__"):
                    check(
                        ch.name in attr_loads,
                        lambda cls_n=stmt.name, fn_n=ch.name, line=ch.lineno: f"Unused private class method '{cls_n}.{fn_n}' in {label}:{line}",
                    )


def _audit_scoped_globals_classes_and_imports(
    stmts: Sequence[ast.stmt],
    label: str,
    *,
    scope_kind: str,
    cls_owner: Optional[ast.ClassDef],
) -> None:
    for stmt in stmts:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            if scope_kind in {"top", "type_checking"}:
                continue
            if scope_kind == "platform_if":
                mods = (
                    [al.name.split(".", 1)[0] for al in stmt.names]
                    if isinstance(stmt, ast.Import)
                    else ([stmt.module.split(".", 1)[0]] if stmt.module else [])
                )
                if mods and all(m in _PLATFORM_CONDITIONAL_STDLIB_IMPORTS for m in mods):
                    continue
            raise AssertionError(f"Non-top-level import forbidden in {label}:{stmt.lineno} ({scope_kind})")
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            if cls_owner is not None:
                if _is_mutable_class_attr_expr(cls_owner, stmt):
                    raise AssertionError(
                        f"Mutable class-level attribute forbidden in {label}:{cls_owner.name}:{stmt.lineno}"
                    )
            elif _is_mutable_global_expr(stmt.value):
                raise AssertionError(f"Mutable module-level global forbidden in {label}:{stmt.lineno}")
            continue
        if isinstance(stmt, ast.ClassDef):
            _audit_scoped_globals_classes_and_imports(stmt.body, label, scope_kind="class", cls_owner=stmt)
            continue
        if isinstance(stmt, ast.If) and cls_owner is None and _is_type_checking_guard(stmt.test):
            _audit_scoped_globals_classes_and_imports(stmt.body, label, scope_kind="type_checking", cls_owner=None)
            _audit_scoped_globals_classes_and_imports(stmt.orelse, label, scope_kind=scope_kind, cls_owner=None)
            continue
        if isinstance(stmt, ast.If) and cls_owner is None and scope_kind in {"top", "platform_if"} and _is_platform_guard_expr(stmt.test):
            _audit_scoped_globals_classes_and_imports(stmt.body, label, scope_kind="platform_if", cls_owner=None)
            _audit_scoped_globals_classes_and_imports(stmt.orelse, label, scope_kind="platform_if", cls_owner=None)
            continue
        next_kind = "class" if cls_owner is not None else "branch"
        for sub_block in _iter_control_flow_child_blocks(stmt):
            if sub_block:
                _audit_scoped_globals_classes_and_imports(sub_block, label, scope_kind=next_kind, cls_owner=cls_owner)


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


def _walk_runtime_type_hints(container: object, mod_name: str, seen: set[int]) -> None:
    oid = id(container)
    if oid in seen:
        return
    seen.add(oid)
    for attr_name, val in inspect.getmembers_static(container):
        if attr_name.startswith("__") and attr_name not in {"__init__", "__call__"}:
            continue
        if isinstance(val, property):
            if val.fget is not None and val.fget.__module__ == mod_name:
                typing.get_type_hints(val.fget, include_extras=True)
            continue
        if isinstance(val, (staticmethod, classmethod)):
            fn = val.__func__
            if fn.__module__ == mod_name:
                typing.get_type_hints(fn, include_extras=True)
            continue
        if inspect.isclass(val) and val.__module__ == mod_name:
            typing.get_type_hints(val, include_extras=True)
            _walk_runtime_type_hints(val, mod_name, seen)
        elif inspect.isfunction(val) and val.__module__ == mod_name:
            typing.get_type_hints(val, include_extras=True)


def _collect_nested_runtime_classes(
    container: object, mod_name: str, prefix: str, out: dict[str, type[object]]
) -> None:
    for attr_k, attr_v in inspect.getmembers_static(container):
        if attr_k.startswith("__"):
            continue
        if inspect.isclass(attr_v) and attr_v.__module__ == mod_name:
            qual = f"{prefix}.{attr_k}" if prefix else attr_k
            if qual not in out:
                out[qual] = attr_v
                _collect_nested_runtime_classes(attr_v, mod_name, qual, out)


def _collect_nested_ast_classes(
    stmts: Sequence[ast.stmt], prefix: str, out: dict[str, ast.ClassDef]
) -> None:
    for st in stmts:
        if isinstance(st, ast.ClassDef):
            qual = f"{prefix}.{st.name}" if prefix else st.name
            out[qual] = st
            _collect_nested_ast_classes(st.body, qual, out)


def _iter_class_nodes_without_nested_classes(cls_node: ast.ClassDef) -> list[ast.AST]:
    found: list[ast.AST] = []
    stack: list[ast.AST] = list(cls_node.body)
    while stack:
        cur = stack.pop()
        if isinstance(cur, ast.ClassDef):
            continue
        found.append(cur)
        stack.extend(ast.iter_child_nodes(cur))
    return found


def _assert_self_method_call_arity(cls_obj: type[object], call_node: ast.Call, label: str) -> None:
    check(isinstance(call_node.func, ast.Attribute))
    if not isinstance(call_node.func, ast.Attribute):
        return
    m_name = call_node.func.attr
    raw_member = dict(inspect.getmembers_static(cls_obj)).get(m_name)
    if raw_member is None:
        return
    if isinstance(raw_member, property):
        raise AssertionError(f"Property self.{m_name} called as method in {label}:{call_node.lineno}")
    target_fn = raw_member.__func__ if isinstance(raw_member, (staticmethod, classmethod)) else raw_member
    if not inspect.isfunction(target_fn):
        return
    if any(isinstance(a, ast.Starred) for a in call_node.args) or any(k.arg is None for k in call_node.keywords):
        return
    sig = inspect.signature(target_fn)
    params = list(sig.parameters.values())
    if not isinstance(raw_member, staticmethod) and params:
        params = params[1:]
    bound_sig = sig.replace(parameters=params)
    dummy_pos = [None] * len(call_node.args)
    dummy_kw = {k.arg: None for k in call_node.keywords if k.arg is not None}
    try:
        bound_sig.bind(*dummy_pos, **dummy_kw)
    except TypeError as exc:
        raise AssertionError(
            f"Arity/kw mismatch calling self.{m_name} in {label}:{call_node.lineno}: {exc}"
        ) from exc


def _assert_module_class_self_attrs(
    mod: types.ModuleType, mod_name: str, tree: ast.Module
) -> None:
    cls_map: dict[str, type[object]] = {}
    _collect_nested_runtime_classes(mod, mod_name, "", cls_map)
    ast_cls_map: dict[str, ast.ClassDef] = {}
    _collect_nested_ast_classes(tree.body, "", ast_cls_map)
    for qual_name, node in ast_cls_map.items():
        if qual_name not in cls_map:
            continue
        defined = {k for k, _ in inspect.getmembers_static(cls_map[qual_name])}
        for base_c in cls_map[qual_name].__mro__:
            defined.update(k for k, _ in inspect.getmembers_static(base_c))
            base_ast = ast_cls_map.get(base_c.__name__)
            if base_ast is None and base_c is not object:
                try:
                    ext_src_f = inspect.getsourcefile(base_c)
                    if ext_src_f is not None:
                        ext_tree = ast.parse(Path(ext_src_f).read_text(encoding="utf-8"), filename=ext_src_f)
                        base_ast = next(
                            (n for n in ext_tree.body if isinstance(n, ast.ClassDef) and n.name == base_c.__name__),
                            None,
                        )
                except (OSError, TypeError, SyntaxError):
                    base_ast = None
            if base_ast is not None:
                defined.update(
                    sub.attr
                    for sub in _iter_class_nodes_without_nested_classes(base_ast)
                    if isinstance(sub, ast.Attribute)
                    and isinstance(sub.value, ast.Name)
                    and sub.value.id == "self"
                    and isinstance(sub.ctx, ast.Store)
                )
        for sub in _iter_class_nodes_without_nested_classes(node):
            if (
                isinstance(sub, ast.Attribute)
                and isinstance(sub.value, ast.Name)
                and sub.value.id == "self"
                and isinstance(sub.ctx, ast.Load)
            ):
                check(
                    sub.attr in defined,
                    lambda attr=sub.attr, q=qual_name, ln=sub.lineno: f"Undefined self.{attr} in {mod_name}.{q}:{ln}",
                )
            if (
                isinstance(sub, ast.Call)
                and isinstance(sub.func, ast.Attribute)
                and isinstance(sub.func.value, ast.Name)
                and sub.func.value.id == "self"
            ):
                _assert_self_method_call_arity(cls_map[qual_name], sub, f"{mod_name}.{qual_name}")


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
