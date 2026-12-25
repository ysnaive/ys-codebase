"""Repository-level meta audits for YS-Codebase 2.0 (zero root tests/ coupling).

- Living-spec 1:1 parity (`--living-specs`): TEMPORARY bridge until 2.0 docs promotion (`sub_02`).
- Launcher pure-stdlib audit (`--launcher`): LONG-TERM guard for `yscb.py` (to be internalized into `dev check`).
"""

from __future__ import annotations

import ast
import dataclasses
from dataclasses import dataclass, field
from enum import Enum, Flag
import inspect
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import types
import typing
from typing import Final, Mapping, Optional, Sequence

META_ROOT: Final[Path] = Path(__file__).resolve().parent
CORE_V2_ROOT: Final[Path] = META_ROOT.parent
CORE_SRC_ROOT: Final[Path] = CORE_V2_ROOT / "yscb" / "source" / "core"
for _sys_e in (str(CORE_V2_ROOT), str(CORE_SRC_ROOT)):
    if _sys_e not in sys.path:
        sys.path.insert(0, _sys_e)
import core.execution.daemon as daemon_pkg
import core.execution.event as event_pkg
import core.execution.lifecycle as lifecycle_pkg
import core.execution.rpc as rpc_pkg
import core.execution.runtime as runtime_pkg
import core.filesystem.fs as fs_pkg
import core.filesystem.space as space_pkg
import core.filesystem.storage as storage_pkg
import core.filesystem.vfs as vfs_pkg
import core.foundation as foundation_pkg
import core.metadata.config as config_pkg
import core.metadata.contributes as contributes_pkg
import core.packaging.env as env_pkg
import core.packaging.installer as installer_pkg
import core.surface.bootstrap as bootstrap_pkg
import core.surface.cli as cli_pkg
import core.surface.sdk as sdk_pkg
import core.surface.sdk.advanced as sdk_adv_pkg
import yscb as launcher_mod
def check(cond: object, msg: object = '') -> None:
    if not cond:
        detail = msg() if callable(msg) else msg
        raise AssertionError(str(detail) if detail else 'Verification check failed')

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
_IMMUTABLE_CLASS_EXTRA_CALLS: Final[frozenset[str]] = frozenset({"field", "auto", "DaemonConnectionConfig"})
_PRIVATE_CLASSVAR_SYNC_CALLS: Final[frozenset[str]] = frozenset({"Lock", "RLock", "WeakKeyDictionary", "WeakSet"})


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
                if isinstance(sub, (ast.FunctionDef, ast.ClassDef)) and sub.name.startswith("_"):
                    defs[sub.name] = sub.lineno
                elif isinstance(sub, ast.Assign):
                    for t in sub.targets:
                        if isinstance(t, ast.Name) and t.id.startswith("_"):
                            defs[t.id] = sub.lineno
                elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name) and sub.target.id.startswith("_"):
                    defs[sub.target.id] = sub.lineno
    loads = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    attr_loads = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load)} | loads
    for nm, ln in defs.items():
        check(nm in loads, lambda: f"Unused private module symbol '{nm}' in {label}:{ln}")
    for stmt in ast.walk(tree):
        if isinstance(stmt, ast.ClassDef):
            for ch in stmt.body:
                if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)) and ch.name.startswith("_") and not ch.name.startswith("__"):
                    check(ch.name in attr_loads, lambda: f"Unused private class method '{stmt.name}.{ch.name}' in {label}:{ch.lineno}")


_BOOT_DELEGATE_FNS: Final[frozenset[str]] = frozenset(
    {"_delegate_to_microkernel", "_lazy_open_kernel_session", "_lazy_builtin_indices"}
)


_PLATFORM_CONDITIONAL_STDLIB_IMPORTS: Final[frozenset[str]] = frozenset(
    {"ctypes", "msvcrt", "fcntl", "resource", "winreg", "termios"}
)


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
            if scope_kind == "top" or scope_kind == "type_checking":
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
            _audit_scoped_globals_classes_and_imports(
                stmt.body,
                label,
                scope_kind="class",
                cls_owner=stmt,
            )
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


def _audit_launcher_stdlib_and_globals(launcher_path: Path) -> None:
    check(launcher_mod.__file__ is not None and Path(launcher_mod.__file__).resolve() == launcher_path.resolve(), "Launcher module resolution mismatch")
    src = launcher_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=launcher_path.name)
    _assert_no_unused_private_module_symbols(tree, launcher_path.name)
    _audit_scoped_globals_classes_and_imports(tree.body, launcher_path.name, scope_kind="top", cls_owner=None)
    allowed_stdlib = set(sys.stdlib_module_names) | {"__future__"}
    allowed_delegate_mods = {"core.foundation", "core.surface.cli", "core.surface.bootstrap"}

    def _visit_imports(node: ast.AST, in_delegate_fn: bool) -> None:
        now_in_delegate = in_delegate_fn or (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _BOOT_DELEGATE_FNS
        )
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_pkg = alias.name.split(".", 1)[0]
                check(
                    top_pkg in allowed_stdlib,
                    lambda m=alias.name, ln=node.lineno: f"Non-stdlib import '{m}' forbidden in {launcher_path.name}:{ln}",
                )
        elif isinstance(node, ast.ImportFrom):
            mod_str = node.module or ""
            top_pkg = mod_str.split(".", 1)[0]
            if now_in_delegate and mod_str in allowed_delegate_mods:
                pass
            else:
                check(
                    node.level == 0 and top_pkg in allowed_stdlib,
                    lambda m=mod_str, ln=node.lineno: f"Non-stdlib from-import '{m}' forbidden in {launcher_path.name}:{ln}",
                )
        for ch in ast.iter_child_nodes(node):
            _visit_imports(ch, now_in_delegate)

    _visit_imports(tree, False)
    _verify_module_runtime_type_hints("yscb")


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


def _collect_nested_runtime_classes(container: object, mod_name: str, prefix: str, out: dict[str, type[object]]) -> None:
    for attr_k, attr_v in inspect.getmembers_static(container):
        if attr_k.startswith("__"):
            continue
        if inspect.isclass(attr_v) and attr_v.__module__ == mod_name:
            qual = f"{prefix}.{attr_k}" if prefix else attr_k
            if qual not in out:
                out[qual] = attr_v
                _collect_nested_runtime_classes(attr_v, mod_name, qual, out)


def _collect_nested_ast_classes(stmts: Sequence[ast.stmt], prefix: str, out: dict[str, ast.ClassDef]) -> None:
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


def _assert_module_class_self_attrs(mod: object, mod_name: str) -> None:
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
                    if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name) and sub.value.id == "self" and isinstance(sub.ctx, ast.Store)
                )
        for sub in _iter_class_nodes_without_nested_classes(node):
            if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name) and sub.value.id == "self" and isinstance(sub.ctx, ast.Load):
                check(sub.attr in defined, lambda: f"Undefined self.{sub.attr} in {mod_name}.{qual_name}:{sub.lineno}")
            if (
                isinstance(sub, ast.Call)
                and isinstance(sub.func, ast.Attribute)
                and isinstance(sub.func.value, ast.Name)
                and sub.func.value.id == "self"
            ):
                _assert_self_method_call_arity(cls_map[qual_name], sub, f"{mod_name}.{qual_name}")


def _assert_self_method_call_arity(cls_obj: type[object], call_node: ast.Call, label: str) -> None:
    check(isinstance(call_node.func, ast.Attribute))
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
        raise AssertionError(f"Arity/kw mismatch calling self.{m_name} in {label}:{call_node.lineno}: {exc}") from exc


def _verify_module_runtime_type_hints(mod_name: str) -> None:
    mod = sys.modules[mod_name]
    _walk_runtime_type_hints(mod, mod_name, set())
    _assert_module_class_self_attrs(mod, mod_name)
    src_file = inspect.getsourcefile(mod) if inspect.ismodule(mod) else None
    if src_file is None:
        return
    tree = ast.parse(Path(src_file).read_text(encoding="utf-8"), filename=mod_name)
    ns_classes = {k: v for k, v in inspect.getmembers_static(mod) if inspect.isclass(v)}
    for sub in ast.walk(tree):
        if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name) and isinstance(sub.ctx, ast.Load):
            target_cls = ns_classes.get(sub.value.id)
            if target_cls is None:
                continue
            valid = {k for base_c in target_cls.__mro__ for k, _ in inspect.getmembers_static(base_c)}
            check(sub.attr in valid, lambda: f"Undefined {sub.value.id}.{sub.attr} in {mod_name}:{sub.lineno}")


def _is_overload_decorated(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        (isinstance(d, ast.Name) and d.id == "overload") or (isinstance(d, ast.Attribute) and d.attr == "overload")
        for d in fn_node.decorator_list
    )


def _is_property_decorated(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(isinstance(d, ast.Name) and d.id == "property" for d in fn_node.decorator_list)


def _method_decorator_tags(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    tags: set[str] = set()
    for dec in fn_node.decorator_list:
        nm = dec.id if isinstance(dec, ast.Name) else (dec.attr if isinstance(dec, ast.Attribute) else "")
        if nm in {"property", "staticmethod", "classmethod", "contextmanager", "abstractmethod"}:
            tags.add(nm)
    return tags


def _strip_ann_quotes(expr: ast.expr) -> ast.expr:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        try:
            return _strip_ann_quotes(ast.parse(expr.value, mode="eval").body)
        except SyntaxError:
            return expr
    if isinstance(expr, ast.Subscript):
        if isinstance(expr.value, ast.Name) and expr.value.id == "Literal":
            return expr
        return ast.Subscript(value=_strip_ann_quotes(expr.value), slice=_strip_ann_quotes(expr.slice), ctx=expr.ctx)
    if isinstance(expr, ast.Tuple):
        return ast.Tuple(elts=[_strip_ann_quotes(e) for e in expr.elts], ctx=expr.ctx)
    if isinstance(expr, ast.List):
        return ast.List(elts=[_strip_ann_quotes(e) for e in expr.elts], ctx=expr.ctx)
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
        return ast.BinOp(left=_strip_ann_quotes(expr.left), op=expr.op, right=_strip_ann_quotes(expr.right))
    if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name) and expr.value.id in {"typing", "cabc"}:
        return ast.Name(id=expr.attr, ctx=ast.Load())
    return expr


def _norm_ann_ast(node: Optional[ast.expr], alias_map: Optional[Mapping[str, str]] = None) -> str:
    eff_map: Mapping[str, str] = alias_map if alias_map is not None else {}
    if node is None:
        return "<missing>"
    cleaned = _strip_ann_quotes(node)
    if (
        isinstance(cleaned, ast.Subscript)
        and isinstance(cleaned.value, ast.Name)
        and cleaned.value.id == "Optional"
    ):
        inner = _norm_ann_ast(cleaned.slice, eff_map)
        return f"Optional[{inner}]"
    if isinstance(cleaned, ast.BinOp) and isinstance(cleaned.op, ast.BitOr):
        left_s = _norm_ann_ast(cleaned.left, eff_map)
        right_s = _norm_ann_ast(cleaned.right, eff_map)
        if right_s == "None":
            return f"Optional[{left_s}]"
    txt = ast.unparse(cleaned)
    for k, v in eff_map.items():
        if txt == k:
            return v
    return txt


def _norm_dflt_ast(node: Optional[ast.expr]) -> Optional[str]:
    if node is None:
        return None
    if isinstance(node, ast.Constant) and node.value is Ellipsis:
        return "<has_default>"
    return ast.unparse(node)


@dataclass(frozen=True, slots=True)
class _AstParamSig:
    name: str
    kind: str
    ann: str
    default: Optional[str]


def _ast_full_param_sig(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    drop_self: bool,
    alias_map: Optional[Mapping[str, str]] = None,
) -> list[_AstParamSig]:
    posonly = [(a, "posonly") for a in fn_node.args.posonlyargs]
    reg_pos = [(a, "pos") for a in fn_node.args.args]
    combined = [*posonly, *reg_pos]
    pad = len(combined) - len(fn_node.args.defaults)
    pos_dflts: list[Optional[ast.expr]] = [None] * pad + list(fn_node.args.defaults)
    out: list[_AstParamSig] = []
    for idx, ((arg, kind), dflt) in enumerate(zip(combined, pos_dflts)):
        if drop_self and idx == 0 and arg.arg in {"self", "cls"}:
            continue
        out.append(_AstParamSig(arg.arg, kind, _norm_ann_ast(arg.annotation, alias_map), _norm_dflt_ast(dflt)))
    if fn_node.args.vararg is not None:
        va = fn_node.args.vararg
        out.append(_AstParamSig(va.arg, "vararg", _norm_ann_ast(va.annotation, alias_map), None))
    for kw_arg, kw_dflt in zip(fn_node.args.kwonlyargs, fn_node.args.kw_defaults):
        out.append(_AstParamSig(kw_arg.arg, "kw", _norm_ann_ast(kw_arg.annotation, alias_map), _norm_dflt_ast(kw_dflt)))
    if fn_node.args.kwarg is not None:
        ka = fn_node.args.kwarg
        out.append(_AstParamSig(ka.arg, "kwarg", _norm_ann_ast(ka.annotation, alias_map), None))
    return out


def _resolve_ast_expr_value(node: ast.expr, ns: Mapping[str, object]) -> object:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Tuple):
        return tuple(_resolve_ast_expr_value(e, ns) for e in node.elts)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub) and isinstance(node.operand, ast.Constant):
        val = node.operand.value
        check(isinstance(val, (int, float)))
        return -val
    if isinstance(node, ast.Name):
        if node.id == "frozenset":
            return frozenset
        check(node.id in ns, lambda: f"Unresolved default symbol {node.id!r}")
        return ns[node.id]
    if isinstance(node, ast.Attribute):
        base = _resolve_ast_expr_value(node.value, ns)
        return dict(inspect.getmembers_static(base))[node.attr]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        left = _resolve_ast_expr_value(node.left, ns)
        right = _resolve_ast_expr_value(node.right, ns)
        check(isinstance(left, Flag) and isinstance(right, Flag))
        return left | right
    if isinstance(node, ast.Call) and not node.args and not node.keywords:
        fn = _resolve_ast_expr_value(node.func, ns)
        check(callable(fn))
        return fn()
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "MappingProxyType"
        and len(node.args) == 1
        and isinstance(node.args[0], ast.Dict)
        and not node.args[0].keys
    ):
        return types.MappingProxyType({})
    raise AssertionError(f"Unsupported spec default AST expression: {ast.unparse(node)}")


def _assert_default_matches_runtime(
    label: str,
    dflt_node: Optional[ast.expr],
    rt_default: object,
    ns: Mapping[str, object],
) -> None:
    if dflt_node is None:
        check(rt_default is inspect.Parameter.empty, lambda: f"Unexpected runtime default on {label}: {rt_default!r}")
        return
    check(rt_default is not inspect.Parameter.empty, lambda: f"Missing runtime default on {label}")
    if isinstance(dflt_node, ast.Constant) and dflt_node.value is Ellipsis:
        return
    exp_val = _resolve_ast_expr_value(dflt_node, ns)
    check(type(exp_val) is type(rt_default) and exp_val == rt_default, lambda: f"Default value drift on {label}: spec={exp_val!r} vs runtime={rt_default!r}")


def _assert_fn_ast_and_runtime_parity(
    label: str,
    spec_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    impl_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    rt_member: object,
    ctx_maps: tuple[Mapping[str, object], Mapping[str, str]],
    *,
    is_method: bool,
) -> None:
    ns, alias_map = ctx_maps
    if _is_property_decorated(spec_fn):
        check(isinstance(rt_member, property) and _is_property_decorated(impl_fn), lambda: f"{label} @property drift")
        check(_norm_ann_ast(spec_fn.returns, alias_map) == _norm_ann_ast(impl_fn.returns, alias_map), lambda: f"Property return type drift on {label}: {ast.unparse(spec_fn.returns or ast.Constant(None))} vs {ast.unparse(impl_fn.returns or ast.Constant(None))}")
        return
    is_static = isinstance(rt_member, staticmethod)
    drop_s = is_method and not is_static
    s_sig = _ast_full_param_sig(spec_fn, drop_self=drop_s, alias_map=alias_map)
    i_sig = _ast_full_param_sig(impl_fn, drop_self=drop_s, alias_map=alias_map)
    check(len(s_sig) == len(i_sig), lambda: f"Param count drift on {label}: {s_sig} vs {i_sig}")
    for sp_p, im_p in zip(s_sig, i_sig):
        check((sp_p.name, sp_p.kind) == (im_p.name, im_p.kind) and sp_p.ann == im_p.ann, lambda: f"Param type/kind drift on {label}: spec={sp_p} vs impl={im_p}")
        if sp_p.default != "<has_default>":
            check(sp_p.default == im_p.default, lambda: f"Param AST default drift on {label}.{sp_p.name}: spec={sp_p.default} vs impl={im_p.default}")
    s_ret = _norm_ann_ast(spec_fn.returns, alias_map)
    i_ret = _norm_ann_ast(impl_fn.returns, alias_map)
    check(s_ret == i_ret, lambda: f"Return type drift on {label}: spec={s_ret} vs impl={i_ret}")
    raw_fn = rt_member.__func__ if isinstance(rt_member, (staticmethod, classmethod)) else rt_member
    check(callable(raw_fn))
    rt_params = list(inspect.signature(raw_fn).parameters.values())
    if drop_s and rt_params and rt_params[0].name in {"self", "cls"}:
        rt_params = rt_params[1:]
    spec_dflts = _collect_spec_param_dflt_nodes(spec_fn, drop_self=drop_s)
    for (p_name, d_node), r_p in zip(spec_dflts, rt_params):
        _assert_default_matches_runtime(f"{label}.{p_name}", d_node, r_p.default, ns)


def _collect_spec_param_dflt_nodes(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    drop_self: bool,
) -> list[tuple[str, Optional[ast.expr]]]:
    comb = [*fn_node.args.posonlyargs, *fn_node.args.args]
    pos_d: list[Optional[ast.expr]] = [None] * (len(comb) - len(fn_node.args.defaults)) + list(fn_node.args.defaults)
    out: list[tuple[str, Optional[ast.expr]]] = []
    for idx, (a, d) in enumerate(zip(comb, pos_d)):
        if drop_self and idx == 0 and a.arg in {"self", "cls"}:
            continue
        out.append((a.arg, d))
    if fn_node.args.vararg is not None:
        out.append((fn_node.args.vararg.arg, None))
    for ka, kd in zip(fn_node.args.kwonlyargs, fn_node.args.kw_defaults):
        out.append((ka.arg, kd))
    if fn_node.args.kwarg is not None:
        out.append((fn_node.args.kwarg.arg, None))
    return out


@dataclass(slots=True)
class _ParsedModuleAstIndex:
    classes: dict[str, ast.ClassDef] = field(default_factory=dict)
    functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = field(default_factory=dict)
    overloads: dict[str, list[ast.FunctionDef | ast.AsyncFunctionDef]] = field(default_factory=dict)
    cls_methods: dict[str, dict[str, ast.FunctionDef | ast.AsyncFunctionDef]] = field(default_factory=dict)
    cls_overloads: dict[str, dict[str, list[ast.FunctionDef | ast.AsyncFunctionDef]]] = field(default_factory=dict)
    aliases: dict[str, str] = field(default_factory=dict)
    exported_syms: set[str] = field(default_factory=set)
    value_exprs: dict[str, ast.expr] = field(default_factory=dict)
    typevars: dict[str, list[ast.Call]] = field(default_factory=dict)
    imported_core_syms: set[str] = field(default_factory=set)
    imported_core_from_pairs: list[tuple[str, str]] = field(default_factory=list)
    explicit_all: Optional[tuple[str, ...]] = None


def _parse_explicit_all_tuple(value_node: ast.expr) -> tuple[str, ...]:
    raw_all = ast.literal_eval(value_node)
    check(isinstance(raw_all, tuple) and all(isinstance(item, str) for item in raw_all))
    return tuple(str(item) for item in raw_all)


def _is_public_or_spec_dunder(name: str) -> bool:
    if not name.startswith("_"):
        return True
    return name.startswith("__") and name.endswith("__") and name != "__post_init__"


def _index_single_class_ast(stmt: ast.ClassDef, idx: _ParsedModuleAstIndex) -> None:
    idx.exported_syms.add(stmt.name)
    idx.classes[stmt.name] = stmt
    m_map = idx.cls_methods.setdefault(stmt.name, {})
    ov_map = idx.cls_overloads.setdefault(stmt.name, {})
    for ch in stmt.body:
        if not isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if _is_overload_decorated(ch):
            ov_map.setdefault(ch.name, []).append(ch)
        elif _is_public_or_spec_dunder(ch.name):
            m_map[ch.name] = ch


def _index_single_assign_ast(stmt: ast.Assign, idx: _ParsedModuleAstIndex, ignored: frozenset[str]) -> None:
    if len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) and stmt.targets[0].id == "__all__":
        idx.explicit_all = _parse_explicit_all_tuple(stmt.value)
        return
    if isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, ast.Name) and stmt.value.func.id == "TypeVar":
        for t in stmt.targets:
            if isinstance(t, ast.Name):
                idx.typevars.setdefault(t.id, []).append(stmt.value)
        return
    is_type_expr = isinstance(stmt.value, (ast.Name, ast.Subscript, ast.BinOp))
    for t in stmt.targets:
        if isinstance(t, ast.Name) and t.id not in ignored:
            idx.exported_syms.add(t.id)
            idx.value_exprs[t.id] = stmt.value
            if is_type_expr:
                idx.aliases[t.id] = _norm_ann_ast(stmt.value)


def _index_single_func_ast(
    stmt: ast.FunctionDef | ast.AsyncFunctionDef,
    idx: _ParsedModuleAstIndex,
    *,
    reject_collisions: bool,
) -> None:
    idx.exported_syms.add(stmt.name)
    if _is_overload_decorated(stmt):
        idx.overloads.setdefault(stmt.name, []).append(stmt)
        return
    if reject_collisions and not stmt.name.startswith("_"):
        check(stmt.name not in idx.functions, lambda: f"Duplicate kernel public function '{stmt.name}'")
    idx.functions[stmt.name] = stmt


def _index_ast_statements(
    stmts: Sequence[ast.stmt],
    idx: _ParsedModuleAstIndex,
    *,
    ignored: frozenset[str] = frozenset(),
    reject_collisions: bool = False,
    own_pkg_prefix: str = "",
) -> None:
    for stmt in stmts:
        if isinstance(stmt, ast.ClassDef):
            check(not reject_collisions or stmt.name not in idx.classes, lambda: f"Duplicate kernel class '{stmt.name}'")
            _index_single_class_ast(stmt, idx)
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _index_single_func_ast(stmt, idx, reject_collisions=reject_collisions)
        elif isinstance(stmt, ast.ImportFrom) and stmt.module and stmt.module.startswith("core."):
            if own_pkg_prefix and (stmt.module == own_pkg_prefix or stmt.module.startswith(f"{own_pkg_prefix}.")):
                raise AssertionError(
                    f"Living spec for '{own_pkg_prefix}' cannot import from own package/submodule '{stmt.module}'"
                )
            for al in stmt.names:
                if al.name != "*":
                    idx.imported_core_syms.add(al.asname or al.name)
                    idx.imported_core_from_pairs.append((stmt.module, al.name))
        elif isinstance(stmt, ast.Assign):
            _index_single_assign_ast(stmt, idx, ignored)
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id not in ignored:
            if stmt.target.id == "__all__":
                if stmt.value is not None:
                    idx.explicit_all = _parse_explicit_all_tuple(stmt.value)
                continue
            idx.exported_syms.add(stmt.target.id)
            if stmt.value is not None:
                idx.value_exprs[stmt.target.id] = stmt.value


def _build_kernel_ast_index() -> _ParsedModuleAstIndex:
    idx = _ParsedModuleAstIndex()
    py_all = sorted((CORE_SRC_ROOT / "core").rglob("*.py"))
    for py_f in py_all:
        if py_f.name != "__init__.py":
            tree = ast.parse(py_f.read_text(encoding="utf-8"), filename=py_f.name)
            _index_ast_statements(tree.body, idx, reject_collisions=True)
    for py_f in py_all:
        if py_f.name == "__init__.py":
            tree = ast.parse(py_f.read_text(encoding="utf-8"), filename=py_f.name)
            _index_ast_statements(tree.body, idx)
    return idx


_MD_OPEN_FENCE_RE: Final[re.Pattern[str]] = re.compile(r"^[ ]{0,3}(`{3,})(.*)$")
_BARE_PY_DECL_RE: Final[re.Pattern[str]] = re.compile(r"^(?:async\s+def|def|class)\s+[A-Za-z_]")


def _extract_spec_python_blocks(md_txt: str, fname: str) -> tuple[Optional[str], list[str]]:
    fence_len: Optional[int] = None
    in_py_block = False
    cur_lines: list[str] = []
    py_blocks: list[str] = []
    for lineno, raw_line in enumerate(md_txt.splitlines(), 1):
        if fence_len is None:
            m_open = _MD_OPEN_FENCE_RE.match(raw_line)
            if m_open is not None and "`" not in m_open.group(2):
                info = m_open.group(2).strip()
                if info.startswith("python") and info != "python":
                    return (f"Malformed python fence info string in {fname}:{lineno}: {raw_line.strip()!r}", [])
                fence_len = len(m_open.group(1))
                in_py_block = info == "python"
                cur_lines = []
                continue
            if _BARE_PY_DECL_RE.match(raw_line) is not None:
                return (f"Unfenced top-level Python declaration in {fname}:{lineno}: {raw_line.strip()!r}", [])
        else:
            stripped = raw_line.lstrip(" ")
            lead_spaces = len(raw_line) - len(stripped)
            trimmed = stripped.rstrip()
            if lead_spaces <= 3 and len(trimmed) >= fence_len and set(trimmed) == {"`"}:
                if in_py_block:
                    py_blocks.append("\n".join(cur_lines) + "\n")
                fence_len = None
                in_py_block = False
                cur_lines = []
            elif in_py_block:
                cur_lines.append(raw_line)
    if fence_len is not None:
        return (f"Unclosed markdown code fence in {fname}", [])
    return (None, py_blocks)


def _find_spec_fence_violation(md_txt: str, fname: str) -> Optional[str]:
    err, _ = _extract_spec_python_blocks(md_txt, fname)
    return err


def _build_spec_ast_index(md_path: Path, *, own_pkg_prefix: str = "") -> _ParsedModuleAstIndex:
    md_txt = md_path.read_text(encoding="utf-8")
    err, blocks = _extract_spec_python_blocks(md_txt, md_path.name)
    check(err is None, lambda: str(err))
    check(blocks, lambda: f"No python contract block found in {md_path.name}")
    ignored = frozenset({"TIn", "TOut", "TOut_co", "TPayload", "TReq", "TReqContra"})
    idx = _ParsedModuleAstIndex()
    for blk in blocks:
        _index_ast_statements(
            ast.parse(blk, filename=md_path.name).body,
            idx,
            ignored=ignored,
            own_pkg_prefix=own_pkg_prefix,
        )
    return idx


def _lookup_mro_static_member(cls_obj: type[object], attr: str) -> object:
    for base in cls_obj.__mro__:
        for k, v in inspect.getmembers_static(base):
            if k == attr:
                return v
    raise AssertionError(f"Missing {cls_obj.__name__}.{attr}")


def _lookup_mro_method_ast(
    cls_obj: type[object],
    attr: str,
    kernel_idx: _ParsedModuleAstIndex,
) -> ast.FunctionDef | ast.AsyncFunctionDef:
    for base in cls_obj.__mro__:
        m_ast = kernel_idx.cls_methods.get(base.__name__, {}).get(attr)
        if m_ast is not None:
            return m_ast
    raise AssertionError(f"Missing kernel AST for {cls_obj.__name__}.{attr}")


def _dc_field_default_tag(val_node: Optional[ast.expr]) -> Optional[str]:
    if val_node is None:
        return None
    return _norm_dflt_ast(_strip_ann_quotes(val_node))


@dataclass(frozen=True, slots=True)
class _DcFieldSig:
    name: str
    ann: str
    default_tag: Optional[str]


def _extract_dc_field_sigs(
    cls_node: ast.ClassDef,
    alias_map: Mapping[str, str],
) -> list[_DcFieldSig]:
    out: list[_DcFieldSig] = []
    for ch in cls_node.body:
        if isinstance(ch, ast.AnnAssign) and isinstance(ch.target, ast.Name) and not ch.target.id.startswith("_"):
            out.append(_DcFieldSig(ch.target.id, _norm_ann_ast(ch.annotation, alias_map), _dc_field_default_tag(ch.value)))
    return out


def _assert_dc_fields_parity(
    label: str,
    spec_cls: ast.ClassDef,
    impl_cls: ast.ClassDef,
    alias_map: Mapping[str, str],
    *,
    is_dc: bool = False,
) -> None:
    s_dc = _extract_dc_field_sigs(spec_cls, alias_map)
    i_dc = _extract_dc_field_sigs(impl_cls, alias_map)
    if not s_dc and not i_dc:
        return
    kind_lbl = "Dataclass" if is_dc else "Class"
    check(len(s_dc) == len(i_dc), lambda: f"{kind_lbl} field count drift on {label}: {s_dc} vs {i_dc}")
    for sf, imf in zip(s_dc, i_dc):
        check((sf.name, sf.ann) == (imf.name, imf.ann), lambda: f"Dataclass field type drift on {label}.{sf.name}: spec={sf.ann} vs impl={imf.ann}")
        if sf.default_tag not in {"<has_default>", "<field_factory>"} and imf.default_tag != "<field_factory>":
            check(sf.default_tag == imf.default_tag, lambda: f"Dataclass default drift on {label}.{sf.name}: spec={sf.default_tag} vs impl={imf.default_tag}")
        else:
            check((sf.default_tag is not None) == (imf.default_tag is not None), lambda: f"Dataclass default presence drift on {label}.{sf.name}")


@dataclass(frozen=True, slots=True)
class _DcDecoratorFlags:
    frozen: bool = False
    slots: bool = False
    order: bool = False
    kw_only: bool = False
    weakref_slot: bool = False
    eq: bool = True
    unsafe_hash: bool = False
    match_args: bool = True


def _extract_spec_dc_flags(cls_ast: ast.ClassDef) -> _DcDecoratorFlags:
    for dec in cls_ast.decorator_list:
        is_dc_name = (isinstance(dec, ast.Name) and dec.id == "dataclass") or (
            isinstance(dec, ast.Attribute) and dec.attr == "dataclass"
        )
        if is_dc_name:
            return _DcDecoratorFlags()
        if isinstance(dec, ast.Call) and (
            (isinstance(dec.func, ast.Name) and dec.func.id == "dataclass")
            or (isinstance(dec.func, ast.Attribute) and dec.func.attr == "dataclass")
        ):
            kw = {
                k.arg: bool(ast.literal_eval(k.value))
                for k in dec.keywords
                if k.arg in {"frozen", "slots", "order", "kw_only", "weakref_slot", "eq", "unsafe_hash", "match_args"}
            }
            return _DcDecoratorFlags(
                frozen=kw.get("frozen", False),
                slots=kw.get("slots", False),
                order=kw.get("order", False),
                kw_only=kw.get("kw_only", False),
                weakref_slot=kw.get("weakref_slot", False),
                eq=kw.get("eq", True),
                unsafe_hash=kw.get("unsafe_hash", False),
                match_args=kw.get("match_args", True),
            )
    return _DcDecoratorFlags()


def _assert_dc_decorator_flags_parity(
    label: str,
    cls_obj: type[object],
    spec_cls: ast.ClassDef,
    impl_cls: ast.ClassDef,
) -> None:
    exp_flags = _extract_spec_dc_flags(spec_cls)
    impl_flags = _extract_spec_dc_flags(impl_cls)
    dc_params = dict(inspect.getmembers_static(cls_obj)).get("__dataclass_params__")
    rt_frozen = bool(dc_params is not None and dc_params.frozen is True)
    rt_order = bool(dc_params is not None and dc_params.order is True)
    init_flds = [f for f in dataclasses.fields(cls_obj) if f.init] if dataclasses.is_dataclass(cls_obj) else []
    rt_kw_only_ok = (not exp_flags.kw_only) or all(f.kw_only for f in init_flds)
    rt_slots = "__slots__" in dict(inspect.getmembers_static(cls_obj))
    check(
        exp_flags == impl_flags
        and rt_kw_only_ok
        and (rt_frozen, rt_slots, rt_order)
        == (exp_flags.frozen, exp_flags.slots, exp_flags.order),
        lambda: f"Dataclass flags drift on {label}: impl={impl_flags} vs spec={exp_flags}",
    )


def _assert_class_bases_and_abstract_parity(
    label: str,
    cls_obj: type[object],
    spec_cls: ast.ClassDef,
    impl_cls: ast.ClassDef,
) -> None:
    s_bases: list[str] = []
    for b in spec_cls.bases:
        nm = b.value.id if isinstance(b, ast.Subscript) and isinstance(b.value, ast.Name) else (b.id if isinstance(b, ast.Name) else "")
        if nm and nm != "Generic":
            s_bases.append(nm)
    rt_bases = [b.__name__ for b in cls_obj.__bases__ if b.__name__ not in {"object", "Generic"}]
    check(s_bases == rt_bases, lambda: f"Base class drift on {label}: spec={s_bases} vs impl={rt_bases}")
    s_abs = {
        ch.name
        for ch in spec_cls.body
        if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(
            (isinstance(d, ast.Name) and d.id == "abstractmethod")
            or (isinstance(d, ast.Attribute) and d.attr == "abstractmethod")
            for d in ch.decorator_list
        )
    }
    rt_abs = set(dict(inspect.getmembers_static(cls_obj)).get("__abstractmethods__", ()))
    check(s_abs == rt_abs, lambda: f"Abstract methods drift on {label}: spec={sorted(s_abs)} vs impl={sorted(rt_abs)}")
    if typing.Protocol in cls_obj.__bases__:
        s_rt_proto = any(
            (isinstance(d, ast.Name) and d.id == "runtime_checkable")
            or (isinstance(d, ast.Attribute) and d.attr == "runtime_checkable")
            for d in spec_cls.decorator_list
        )
        i_rt_proto = any(
            (isinstance(d, ast.Name) and d.id == "runtime_checkable")
            or (isinstance(d, ast.Attribute) and d.attr == "runtime_checkable")
            for d in impl_cls.decorator_list
        )
        check(
            s_rt_proto == i_rt_proto,
            lambda: f"@runtime_checkable drift on {label}: spec={s_rt_proto} vs impl={i_rt_proto}",
        )


@dataclass(frozen=True, slots=True)
class _TypeVarSig:
    name: str
    covariant: bool
    contravariant: bool
    bound_norm: Optional[str]
    constraints: tuple[str, ...]


def _extract_typevar_sig(tv_call: ast.Call, alias_map: Mapping[str, str]) -> _TypeVarSig:
    check(bool(tv_call.args), "TypeVar() requires name argument")
    tv_name = str(ast.literal_eval(tv_call.args[0]))
    constraints = tuple(_norm_ann_ast(c_arg, alias_map) for c_arg in tv_call.args[1:])
    cov = False
    contra = False
    bound_norm: Optional[str] = None
    for kw in tv_call.keywords:
        if kw.arg == "covariant":
            cov = bool(ast.literal_eval(kw.value))
        elif kw.arg == "contravariant":
            contra = bool(ast.literal_eval(kw.value))
        elif kw.arg == "bound":
            if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                bound_norm = _norm_ann_ast(ast.parse(kw.value.value, mode="eval").body, alias_map)
            else:
                bound_norm = _norm_ann_ast(kw.value, alias_map)
    return _TypeVarSig(tv_name, cov, contra, bound_norm, constraints)


def _iter_direct_pkg_py_files(pkg_dir: Path) -> list[Path]:
    files: list[Path] = []
    for py_f in sorted(pkg_dir.rglob("*.py")):
        rel_parts = py_f.relative_to(pkg_dir).parts
        if len(rel_parts) > 1 and any((pkg_dir.joinpath(*rel_parts[:k]) / "__init__.py").is_file() for k in range(1, len(rel_parts))):
            continue
        files.append(py_f)
    return files


def _collect_pkg_typevars(mod: object) -> dict[str, list[ast.Call]]:
    mod_file = inspect.getfile(mod)
    pkg_dir = Path(mod_file).parent
    found: dict[str, list[ast.Call]] = {}
    for py_f in _iter_direct_pkg_py_files(pkg_dir):
        sub_idx = _ParsedModuleAstIndex()
        tree = ast.parse(py_f.read_text(encoding="utf-8"), filename=py_f.name)
        _index_ast_statements(tree.body, sub_idx)
        for tv_sym, tv_calls in sub_idx.typevars.items():
            found.setdefault(tv_sym, []).extend(tv_calls)
    return found


def _collect_pkg_top_overloads(mod: object) -> dict[str, list[ast.FunctionDef | ast.AsyncFunctionDef]]:
    mod_file = inspect.getfile(mod)
    pkg_dir = Path(mod_file).parent
    found: dict[str, list[ast.FunctionDef | ast.AsyncFunctionDef]] = {}
    for py_f in _iter_direct_pkg_py_files(pkg_dir):
        sub_idx = _ParsedModuleAstIndex()
        tree = ast.parse(py_f.read_text(encoding="utf-8"), filename=py_f.name)
        _index_ast_statements(tree.body, sub_idx)
        for fn_sym, fn_ovs in sub_idx.overloads.items():
            found[fn_sym] = list(fn_ovs)
    return found


def _assert_spec_constants_parity(
    fname: str,
    spec_idx: _ParsedModuleAstIndex,
    kernel_idx: _ParsedModuleAstIndex,
    ns_map: Mapping[str, object],
    *,
    pkg_mod: Optional[object] = None,
    alias_map: Optional[Mapping[str, str]] = None,
) -> None:
    eff_aliases: Mapping[str, str] = alias_map if alias_map is not None else {}
    for sym, s_expr in spec_idx.value_exprs.items():
        check(sym in ns_map, lambda: f"Missing constant/alias {fname}:{sym}")
        k_expr = kernel_idx.value_exprs.get(sym)
        check(k_expr is not None, lambda: f"Missing kernel assignment AST for {fname}:{sym}")
        check(_norm_ann_ast(s_expr) == _norm_ann_ast(k_expr), lambda: f"Constant/alias definition drift on {fname}:{sym}: spec={ast.unparse(s_expr)} vs impl={ast.unparse(k_expr)}")
    pkg_tvs = _collect_pkg_typevars(pkg_mod) if pkg_mod is not None else {}
    for tv_sym, s_tv_calls in spec_idx.typevars.items():
        check(bool(s_tv_calls), lambda: f"Empty TypeVar list on {fname}:{tv_sym}")
        s_sig = _extract_typevar_sig(s_tv_calls[-1], eff_aliases)
        for extra_s_tv in s_tv_calls[:-1]:
            check(
                _extract_typevar_sig(extra_s_tv, eff_aliases) == s_sig,
                lambda: f"Conflicting TypeVar definitions inside {fname}:{tv_sym}",
            )
        check(s_sig.name == tv_sym, lambda: f"TypeVar symbol/name mismatch on {fname}:{tv_sym}: {s_sig.name}")
        cand_calls = pkg_tvs.get(tv_sym, [])
        if not cand_calls and tv_sym in kernel_idx.typevars:
            cand_calls = list(kernel_idx.typevars[tv_sym])
        check(bool(cand_calls), lambda: f"Missing kernel TypeVar definition for {fname}:{tv_sym}")
        for k_tv_call in cand_calls:
            k_sig = _extract_typevar_sig(k_tv_call, eff_aliases)
            check(
                s_sig == k_sig,
                lambda: f"TypeVar parity drift on {fname}:{tv_sym}: spec={s_sig} vs impl={k_sig}",
            )
        if tv_sym in ns_map:
            rt_tv = ns_map[tv_sym]
            rt_members = dict(inspect.getmembers_static(rt_tv))
            check(
                (rt_members.get("__name__"), bool(rt_members.get("__covariant__")), bool(rt_members.get("__contravariant__")))
                == (s_sig.name, s_sig.covariant, s_sig.contravariant),
                lambda: f"Runtime TypeVar variance/name drift on {fname}:{tv_sym}",
            )


def _assert_class_full_parity(
    label: str,
    cls_obj: type[object],
    spec_cls: ast.ClassDef,
    impl_cls: ast.ClassDef,
    spec_indices: tuple[_ParsedModuleAstIndex, _ParsedModuleAstIndex],
    kernel_idx: _ParsedModuleAstIndex,
) -> None:
    spec_idx, all_specs_idx = spec_indices
    alias_map = {**kernel_idx.aliases, **all_specs_idx.aliases, **spec_idx.aliases}
    if typing.Protocol not in cls_obj.__mro__ and not issubclass(cls_obj, Enum):
        init_priv = [p for p in inspect.signature(cls_obj).parameters if p.startswith("_")]
        check(not init_priv, lambda: f"Spec class {label} leaks private __init__ params: {init_priv}")
        impl_has_init = "__init__" in kernel_idx.cls_methods.get(impl_cls.name, {})
        spec_has_init = "__init__" in spec_idx.cls_methods.get(spec_cls.name, {})
        check(impl_has_init == spec_has_init, lambda: f"__init__ parity drift on {label}: impl={impl_has_init} vs spec={spec_has_init}")
    _assert_class_bases_and_abstract_parity(label, cls_obj, spec_cls, impl_cls)
    if dataclasses.is_dataclass(cls_obj):
        _assert_dc_decorator_flags_parity(label, cls_obj, spec_cls, impl_cls)
    if not issubclass(cls_obj, Enum):
        _assert_dc_fields_parity(label, spec_cls, impl_cls, alias_map, is_dc=dataclasses.is_dataclass(cls_obj))
    if issubclass(cls_obj, Enum):
        s_enum = {
            ch.targets[0].id: ast.literal_eval(ch.value)
            for ch in spec_cls.body
            if isinstance(ch, ast.Assign) and len(ch.targets) == 1 and isinstance(ch.targets[0], ast.Name)
        }
        check(bool(s_enum) or not cls_obj.__members__, lambda: f"Empty Enum spec stub forbidden on {label}")
        check({nm: m.value for nm, m in cls_obj.__members__.items()} == s_enum, lambda: f"Enum drift on {label}")
    spec_own_m = set(spec_idx.cls_methods.get(spec_cls.name, {}).keys())
    impl_own_m = set(kernel_idx.cls_methods.get(impl_cls.name, {}).keys())
    check(impl_own_m == spec_own_m, lambda: f"Own method/dunder drift on {label}: impl={sorted(impl_own_m)} vs spec={sorted(spec_own_m)}")
    mro_spec_idx = _ParsedModuleAstIndex(
        cls_methods={**all_specs_idx.cls_methods, **spec_idx.cls_methods},
    )
    spec_pub_m = {
        mn
        for base_c in cls_obj.__mro__
        for mn in mro_spec_idx.cls_methods.get(base_c.__name__, {}).keys()
        if _is_public_or_spec_dunder(mn) and mn != "__init__"
    }
    impl_pub_m = {
        mn
        for base_c in cls_obj.__mro__
        for mn in kernel_idx.cls_methods.get(base_c.__name__, {}).keys()
        if _is_public_or_spec_dunder(mn) and mn != "__init__"
    }
    check(impl_pub_m == spec_pub_m, lambda: f"Public method surface drift on {label}: impl={sorted(impl_pub_m)} vs spec={sorted(spec_pub_m)}")
    for pub_m in spec_pub_m:
        s_m_ast = _lookup_mro_method_ast(cls_obj, pub_m, mro_spec_idx)
        i_m_ast = _lookup_mro_method_ast(cls_obj, pub_m, kernel_idx)
        check(
            _method_decorator_tags(s_m_ast) == _method_decorator_tags(i_m_ast),
            lambda: f"Method decorator drift on {label}.{pub_m}: spec={sorted(_method_decorator_tags(s_m_ast))} vs impl={sorted(_method_decorator_tags(i_m_ast))}",
        )
    s_cls_ov_map = {
        k: v for k, v in spec_idx.cls_overloads.get(spec_cls.name, {}).items() if not k.startswith("_")
    }
    i_cls_ov_map = {
        k: v for k, v in kernel_idx.cls_overloads.get(impl_cls.name, {}).items() if not k.startswith("_")
    }
    check(
        set(s_cls_ov_map.keys()) == set(i_cls_ov_map.keys()),
        lambda: f"Class overload method set drift on {label}: spec={sorted(s_cls_ov_map)} vs impl={sorted(i_cls_ov_map)}",
    )
    for m_name, s_ovs in s_cls_ov_map.items():
        i_ovs = i_cls_ov_map.get(m_name, [])
        check(len(s_ovs) == len(i_ovs), lambda: f"Overload count drift on {label}.{m_name}: {len(s_ovs)} vs {len(i_ovs)}")
        for ov_i, (s_ov, i_ov) in enumerate(zip(s_ovs, i_ovs)):
            s_ov_tags = _method_decorator_tags(s_ov)
            i_ov_tags = _method_decorator_tags(i_ov)
            check(s_ov_tags == i_ov_tags, lambda: f"Overload #{ov_i} decorator drift on {label}.{m_name}: {s_ov_tags} vs {i_ov_tags}")
            ov_drop_self = "staticmethod" not in s_ov_tags
            check(
                _ast_full_param_sig(s_ov, drop_self=ov_drop_self, alias_map=alias_map)
                == _ast_full_param_sig(i_ov, drop_self=ov_drop_self, alias_map=alias_map),
                lambda: f"Overload #{ov_i} param drift on {label}.{m_name}",
            )
            check(_norm_ann_ast(s_ov.returns, alias_map) == _norm_ann_ast(i_ov.returns, alias_map), lambda: f"Overload #{ov_i} return drift on {label}.{m_name}")


def _get_facade_members(mod: object) -> dict[str, object]:
    ns_map = dict(inspect.getmembers_static(mod))
    all_tuple = ns_map.get("__all__")
    if "__getattr__" in ns_map and isinstance(all_tuple, tuple):
        for sym in all_tuple:
            if isinstance(sym, str) and sym not in ns_map:
                ns_map[sym] = getattr(mod, sym)
    return ns_map


def _build_spec_eval_ns(kernel_mods: Sequence[object]) -> dict[str, object]:
    merged: dict[str, object] = {
        "os": os,
        "sys": sys,
        "io": io,
        "threading": threading,
        "subprocess": subprocess,
        "Path": Path,
    }
    for mod in (
        foundation_pkg,
        fs_pkg,
        vfs_pkg,
        storage_pkg,
        space_pkg,
        config_pkg,
        contributes_pkg,
        env_pkg,
        installer_pkg,
        event_pkg,
        lifecycle_pkg,
        rpc_pkg,
        runtime_pkg,
        daemon_pkg,
        sdk_pkg,
        cli_pkg,
        bootstrap_pkg,
        *kernel_mods,
    ):
        merged.update(_get_facade_members(mod))
    return merged


_DRAFT_SPECS: Final[frozenset[str]] = frozenset({
    "agents-workflow/aw_coding.md",
    "agents-workflow/aw_module_partition.md",
    "agents-workflow/aw_packaging_mechanism.md",
    "agents-workflow/aw_packaging_scenarios.md",
    "agents-workflow/aw_plan_mechanism.md",
    "agents-workflow/aw_plan_scenarios.md",
    "ast/ast.md",
    "ast/ast_scenarios.md",
    "knowledge-db/kdb_scenarios.md",
})
_NON_CORE_ACTIVE_SPECS: Final[frozenset[str]] = frozenset({
    "dev/dev.md",
    "knowledge-db/kdb.md",
})


def _verify_spec_core_import_sources(
    fname: str,
    from_pairs: Sequence[tuple[str, str]],
    facade_all_by_mod: Mapping[str, frozenset[str]],
) -> None:
    for src_mod_name, raw_sym in from_pairs:
        src_mod = sys.modules.get(src_mod_name)
        check(
            src_mod is not None,
            lambda m=src_mod_name: f"Living spec {fname} imports from unknown module '{m}'",
        )
        src_members = _get_facade_members(src_mod)
        check(
            raw_sym in src_members,
            lambda s=raw_sym, m=src_mod_name: f"Living spec {fname} imports missing symbol '{s}' from '{m}'",
        )
        if src_mod_name in facade_all_by_mod:
            check(
                raw_sym in facade_all_by_mod[src_mod_name],
                lambda s=raw_sym, m=src_mod_name: f"Living spec {fname} imports '{s}' from '{m}', which is not in {m}.__all__",
            )


def _verify_execution_living_specs_parity() -> None:
    check(_find_spec_fence_violation("```python\nx = 1\n", "sample.md") is not None, "Fence guard must catch unclosed fence")
    check(
        _find_spec_fence_violation("```python\nx = 1\n```\nclass Orphan:\n    pass\n", "sample.md") is not None,
        "Fence guard must catch unfenced top-level class declaration",
    )
    design_root = META_ROOT / "sub_module_design"
    root_orphans = sorted(p.name for p in design_root.glob("*.md"))
    check(not root_orphans, lambda: f"Orphan root spec files forbidden in sub_module_design/: {root_orphans}")
    kernel_idx = _build_kernel_ast_index()
    pairs: tuple[tuple[str, object], ...] = (
        ("foundation/foundation.md", foundation_pkg),
        ("filesystem/fs.md", fs_pkg),
        ("filesystem/vfs.md", vfs_pkg),
        ("filesystem/storage.md", storage_pkg),
        ("filesystem/space.md", space_pkg),
        ("metadata/config.md", config_pkg),
        ("metadata/contributes.md", contributes_pkg),
        ("packaging/env.md", env_pkg),
        ("packaging/installer.md", installer_pkg),
        ("execution/event.md", event_pkg),
        ("execution/lifecycle.md", lifecycle_pkg),
        ("execution/rpc.md", rpc_pkg),
        ("execution/runtime.md", runtime_pkg),
        ("execution/daemon.md", daemon_pkg),
        ("surface/sdk.md", sdk_pkg),
        ("surface/sdk_advanced.md", sdk_adv_pkg),
        ("surface/cli.md", cli_pkg),
        ("surface/composition_and_bootstrap.md", bootstrap_pkg),
    )
    actual_all_specs = {p.relative_to(design_root).as_posix() for p in design_root.rglob("*.md")}
    expected_all_specs = {rel_p for rel_p, _ in pairs}
    check(
        actual_all_specs == expected_all_specs | _DRAFT_SPECS | _NON_CORE_ACTIVE_SPECS,
        lambda: f"Orphan or missing living spec files: diff={sorted(actual_all_specs ^ (expected_all_specs | _DRAFT_SPECS | _NON_CORE_ACTIVE_SPECS))}",
    )
    for draft_rel in _DRAFT_SPECS:
        draft_txt = (design_root / draft_rel).read_text(encoding="utf-8")
        check(
            "Draft" in draft_txt or "定案版" in draft_txt,
            lambda r=draft_rel: f"Draft spec {r} missing 'Draft' or '定案版' status marker",
        )
    for active_rel in _NON_CORE_ACTIVE_SPECS:
        active_txt = (design_root / active_rel).read_text(encoding="utf-8")
        check("Active Living Spec" in active_txt, lambda: f"Active spec {active_rel} missing 'Active Living Spec' marker")
        fence_err = _find_spec_fence_violation(active_txt, active_rel)
        check(fence_err is None, lambda err=fence_err: str(err))
    facade_all_by_mod = {
        str(dict(inspect.getmembers_static(m)).get("__name__", "")): frozenset(
            dict(inspect.getmembers_static(m)).get("__all__", ())
        )
        for _, m in pairs
    }
    stale_import_caught = False
    try:
        _verify_spec_core_import_sources(
            "synthetic_stale_spec.md",
            (("core.surface.sdk", "format_output"),),
            facade_all_by_mod,
        )
    except AssertionError:
        stale_import_caught = True
    check(stale_import_caught, "Spec import-source verifier must catch symbol outside facade __all__")
    eval_ns = _build_spec_eval_ns([m for _, m in pairs])
    spec_by_file = {fname: _build_spec_ast_index(design_root / fname, own_pkg_prefix=str(dict(inspect.getmembers_static(m)).get('__name__', ''))) for fname, m in pairs}
    all_specs_idx = _ParsedModuleAstIndex()
    for s_idx in spec_by_file.values():
        all_specs_idx.aliases.update(s_idx.aliases)
        for c_nm, c_ms in s_idx.cls_methods.items():
            all_specs_idx.cls_methods.setdefault(c_nm, {}).update(c_ms)
    for fname, mod in pairs:
        active_txt = (design_root / fname).read_text(encoding="utf-8")
        check("Active" in active_txt, lambda: f"Active living spec {fname} missing 'Active' status marker")
        spec_idx = spec_by_file[fname]
        _verify_spec_core_import_sources(fname, spec_idx.imported_core_from_pairs, facade_all_by_mod)
        alias_map = {**kernel_idx.aliases, **all_specs_idx.aliases, **spec_idx.aliases}
        ns_map = _get_facade_members(mod)
        all_tuple = ns_map.get("__all__")
        check(isinstance(all_tuple, tuple))
        if spec_idx.explicit_all is not None:
            check(spec_idx.explicit_all == all_tuple, lambda: f"Spec __all__ drift in {fname}: {spec_idx.explicit_all} vs {all_tuple}")
            reexported = set(spec_idx.explicit_all) - spec_idx.exported_syms
            check(
                spec_idx.exported_syms <= set(spec_idx.explicit_all),
                lambda: f"Extra definitions in {fname}: {sorted(spec_idx.exported_syms - set(spec_idx.explicit_all))}",
            )
            check(
                reexported <= spec_idx.imported_core_syms,
                lambda: f"Missing core import in {fname}: {sorted(reexported - spec_idx.imported_core_syms)}",
            )
            check(
                all(sym in ns_map for sym in reexported),
                lambda: f"Unresolved re-exports in {fname}: {sorted(s for s in reexported if s not in ns_map)}",
            )
        else:
            check(spec_idx.exported_syms == set(all_tuple), lambda: f"Spec drift in {fname}: diff={sorted(spec_idx.exported_syms ^ set(all_tuple))}")
        _assert_spec_constants_parity(fname, spec_idx, kernel_idx, ns_map, pkg_mod=mod, alias_map=alias_map)
        pub_fn_names = set(spec_idx.functions.keys())
        pkg_top_ovs = _collect_pkg_top_overloads(mod)
        s_top_ov_map = {k: v for k, v in spec_idx.overloads.items() if k in pub_fn_names}
        i_top_ov_map = {
            k: pkg_top_ovs.get(k, kernel_idx.overloads.get(k, []))
            for k in pub_fn_names
            if k in pkg_top_ovs or k in kernel_idx.overloads
        }
        check(
            set(s_top_ov_map.keys()) == set(i_top_ov_map.keys()),
            lambda: f"Top-level overload set drift in {fname}: spec={sorted(s_top_ov_map)} vs impl={sorted(i_top_ov_map)}",
        )
        for ov_fn_name, s_fn_ovs in s_top_ov_map.items():
            i_fn_ovs = i_top_ov_map.get(ov_fn_name, [])
            check(len(s_fn_ovs) == len(i_fn_ovs), lambda: f"Top-level overload count drift on {fname}:{ov_fn_name}")
            for ov_idx, (s_fov, i_fov) in enumerate(zip(s_fn_ovs, i_fn_ovs)):
                check(
                    _ast_full_param_sig(s_fov, drop_self=False, alias_map=alias_map)
                    == _ast_full_param_sig(i_fov, drop_self=False, alias_map=alias_map),
                    lambda: f"Top-level overload #{ov_idx} param drift on {fname}:{ov_fn_name}",
                )
                check(
                    _norm_ann_ast(s_fov.returns, alias_map) == _norm_ann_ast(i_fov.returns, alias_map),
                    lambda: f"Top-level overload #{ov_idx} return drift on {fname}:{ov_fn_name}",
                )
        for fn_name, s_fn in spec_idx.functions.items():
            _assert_fn_ast_and_runtime_parity(
                f"{fname}:{fn_name}", s_fn, kernel_idx.functions[fn_name], ns_map[fn_name], (eval_ns, alias_map), is_method=False
            )
        for cname, m_dict in spec_idx.cls_methods.items():
            cls_obj = ns_map[cname]
            if not isinstance(cls_obj, type):
                continue
            impl_cls = kernel_idx.classes[cls_obj.__name__]
            _assert_class_full_parity(f"{fname}:{cname}", cls_obj, spec_idx.classes[cname], impl_cls, (spec_idx, all_specs_idx), kernel_idx)
            for m_name, s_m in m_dict.items():
                rt_m = _lookup_mro_static_member(cls_obj, m_name)
                i_m = _lookup_mro_method_ast(cls_obj, m_name, kernel_idx)
                _assert_fn_ast_and_runtime_parity(
                    f"{fname}:{cname}.{m_name}", s_m, i_m, rt_m, (eval_ns, alias_map), is_method=True
                )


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


def _audit_py311_fstring_compat() -> None:
    targets: list[Path] = [CORE_V2_ROOT / "yscb.py"]
    cabin_boot = META_ROOT / "bootstrap_cabin.py"
    if cabin_boot.is_file():
        targets.append(cabin_boot)
    source_root = CORE_V2_ROOT / "yscb" / "source"
    if source_root.is_dir():
        for mod_dir in sorted(
            p for p in source_root.iterdir()
            if p.is_dir() and not p.name.startswith(".") and p.name != "__pycache__"
        ):
            targets.extend(sorted(mod_dir.rglob("*.py")))
    for py_path in targets:
        raw_bytes = py_path.read_bytes()
        src = raw_bytes.decode("utf-8")
        raw_lines = raw_bytes.splitlines(keepends=True)
        tree = ast.parse(src, filename=str(py_path))
        rel = py_path.relative_to(CORE_V2_ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.FormattedValue):
                seg = _extract_ast_node_slice(raw_lines, node.value)
                check(
                    "\\" not in seg,
                    lambda r=rel, ln=node.lineno, s=seg: (
                        f"Python 3.11 incompatibility: backslash inside f-string expression at {r}:{ln}: {s!r}"
                    ),
                )


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run repo-level meta audits decoupled from module tests/.

    Note:
    - `--living-specs`: TEMPORARY bridge verifying _meta/sub_module_design/ 1:1 parity until 2.0 docs promotion.
    - `--launcher`: LONG-TERM audit verifying yscb.py stays pure stdlib with clean globals.
    """
    import argparse

    parser = argparse.ArgumentParser(description="YS-Codebase 2.0 repository meta audits")
    parser.add_argument("--living-specs", action="store_true", help="Verify sub_module_design/ 1:1 living-spec parity")
    parser.add_argument("--launcher", action="store_true", help="Verify yscb.py pure stdlib & globals")
    ns = parser.parse_args(list(argv) if argv is not None else None)
    run_specs = bool(ns.living_specs) or (not ns.living_specs and not ns.launcher)
    run_launcher = bool(ns.launcher) or (not ns.living_specs and not ns.launcher)
    if run_launcher:
        _audit_launcher_stdlib_and_globals(CORE_V2_ROOT / "yscb.py")
        _audit_py311_fstring_compat()
        print("[PASS] launcher pure-stdlib, globals & Python 3.11 f-string compatibility audit")
    if run_specs:
        _verify_execution_living_specs_parity()
        print("[PASS] living-spec 1:1 parity audit (temporary until 2.0 docs promotion)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
