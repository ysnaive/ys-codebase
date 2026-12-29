"""Shared static AST and runtime type-hint audit helpers for Core architecture and launcher tests."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
import typing
from typing import Final, Optional, Sequence

from _harness import check

_IMMUTABLE_GLOBAL_CALLS: Final[frozenset[str]] = frozenset(
    {
        "WinDLL",
        "POINTER",
        "frozenset",
        "tuple",
        "TypeVar",
        "TypeAliasType",
        "NewType",
        "compile",
        "ModuleId",
        "TaskId",
        "TaskRef",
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
_PLATFORM_CONDITIONAL_STDLIB_IMPORTS: Final[frozenset[str]] = frozenset(
    {"ctypes", "msvcrt", "fcntl", "resource", "winreg", "termios", "typing", "annotationlib"}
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
    return any(tok in unparsed for tok in ("IS_WINDOWS", "os.name", "sys.platform", "sys.version_info", "O_NOFOLLOW"))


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
    mod: object,
    mod_name: str,
    tree: Optional[ast.Module] = None,
) -> None:
    if tree is None:
        src_file = inspect.getsourcefile(mod) if inspect.ismodule(mod) else None
        if src_file is None:
            return
        tree = ast.parse(Path(src_file).read_text(encoding="utf-8"), filename=mod_name)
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
