"""Gate 0 strict allowlist DAG, symtable, type-hint, Living-Spec parity, and multi-file self-audit."""

from __future__ import annotations

import ast
import builtins
import dataclasses
from dataclasses import dataclass, field
from enum import Enum, Flag
import inspect
import io
import json
import os
import shutil
import tempfile
from pathlib import Path
import pkgutil
import re
import subprocess
import symtable
import sys
import threading
import tokenize
import types
import typing
from typing import Final, Mapping, Optional, Sequence
import warnings

import core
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
from tests import CORE_SRC_ROOT, CORE_V2_ROOT, TESTS_ROOT
import yscb as launcher_mod
import tests._harness as _test_harness_mod
import tests.test_foundation_fs as _t_foundation_fs
import tests.test_metadata_packaging as _t_metadata_packaging
import tests.test_rc_e2e as _t_rc_e2e
import tests.test_runtime_daemon as _t_runtime_daemon
import tests.test_surface_cli_e2e as _t_surface_cli_e2e
import tests.test_surface_sdk as _t_surface_sdk
import tests.test_unplug as _t_unplug
import tests.test_vfs_storage_space as _t_vfs_storage_space
from tests._harness import EMBEDDED_MODULE_TEMPLATES, check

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
        "IPv4Address",
        "IPv4Network",
        "IPv6Network",
        "_SsrfSpecialNetworks",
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


def _collect_descendant_free_names(table: symtable.SymbolTable) -> set[str]:
    names: set[str] = set()
    for ch in table.get_children():
        for s in ch.get_symbols():
            if s.is_free() or s.is_referenced():
                names.add(s.get_name())
        names.update(_collect_descendant_free_names(ch))
    return names


def _collect_comprehension_loads_by_lineno(src: str) -> dict[int, set[str]]:
    out: dict[int, set[str]] = {}
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        loads: set[str] = set()
        stack: list[ast.AST] = list(node.body)
        while stack:
            cur = stack.pop()
            if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            if isinstance(cur, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                for sub in ast.walk(cur):
                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load):
                        loads.add(sub.id)
                continue
            stack.extend(ast.iter_child_nodes(cur))
        if loads:
            out.setdefault(node.lineno, set()).update(loads)
    return out


def _verify_symtable_clean(src: str, rel_name: str) -> None:
    builtin_names = {k for k, _ in inspect.getmembers_static(builtins)} | {
        "__annotations__",
        "__file__",
        "__name__",
        "__package__",
        "__doc__",
        "__spec__",
        "__path__",
        "__cached__",
        "__builtins__",
        "__class__",
    }
    st = symtable.symtable(src, rel_name, "exec")
    comp_loads = _collect_comprehension_loads_by_lineno(src)

    def _walk(table: symtable.SymbolTable, enclosing: set[str]) -> None:
        defined = {
            s.get_name()
            for s in table.get_symbols()
            if s.is_assigned() or s.is_imported() or s.is_parameter() or s.is_namespace()
        }
        visible = enclosing | defined
        child_enc = enclosing if table.get_type() == "class" else visible
        desc_used = (
            (_collect_descendant_free_names(table) | comp_loads.get(table.get_lineno(), set()))
            if table.get_type() == "function"
            else set()
        )
        for sym in table.get_symbols():
            name = sym.get_name()
            if sym.is_referenced() and not (
                sym.is_assigned() or sym.is_imported() or sym.is_parameter() or sym.is_namespace()
            ):
                check(name in visible or name in builtin_names, lambda: f"Undefined symbol '{name}' in {rel_name}")
            if (
                table.get_type() == "function"
                and sym.is_local()
                and sym.is_assigned()
                and not (sym.is_parameter() or sym.is_imported() or sym.is_namespace() or sym.is_referenced())
                and not name.startswith("_")
            ):
                check(name in desc_used, lambda: f"Unused local variable '{name}' in {rel_name}:{table.get_name()}")
        for child in table.get_children():
            _walk(child, child_enc)

    _walk(st, set())


def _resolve_except_expr_obj(
    expr: ast.expr,
    ns: Mapping[str, object],
    bi_ns: Mapping[str, object],
) -> object:
    if isinstance(expr, ast.Name):
        return ns.get(expr.id, bi_ns.get(expr.id))
    if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
        base = ns.get(expr.value.id, bi_ns.get(expr.value.id))
        if isinstance(base, types.ModuleType):
            return dict(inspect.getmembers(base)).get(expr.attr)
    return None


def _assert_valid_except_handlers(tree: ast.AST, mod_name: str, label: str) -> None:
    canon_mod = mod_name[:-9] if mod_name.endswith(".__init__") else mod_name
    mod_obj = sys.modules[canon_mod]
    ns = dict(inspect.getmembers(mod_obj))
    bi_ns = dict(inspect.getmembers(builtins))
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler) or node.type is None:
            continue
        items = list(node.type.elts) if isinstance(node.type, ast.Tuple) else [node.type]
        for item in items:
            resolved = _resolve_except_expr_obj(item, ns, bi_ns)
            check(
                isinstance(resolved, type) and issubclass(resolved, BaseException),
                lambda: f"Non-BaseException in except handler at {label}:{node.lineno}: {ast.unparse(item)}",
            )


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


def _audit_single_kernel_ast(
    py_f: Path,
    rel_posix: str,
    rel_mod: str,
    forbidden_by_prefix: Sequence[tuple[str, tuple[str, ...]]],
) -> None:
    noise_re = re.compile(
        r"\b(?:FR-\d+|EC-\d+|DR-\d+|P[0-3](?:-\d+)?|D[1-5]|S[1-6]|RC-\d+|N-\d+|"
        r"R[1-9]\d*|AUD-\d+|TASK-\d+|OPT-\d+|TODO|FIXME|HACK|XXX)\b|#\s*Step\s+\d+"
    )
    src = py_f.read_text(encoding="utf-8")
    m_noise = noise_re.search(src)
    check(m_noise is None, lambda: f"Forbidden audit/ticket tag '{m_noise.group(0)}' in {rel_posix}")
    check(("# type" + ": ignore") not in src, lambda: f"Forbidden type-ignore comment in {rel_posix}")
    _verify_symtable_clean(src, rel_posix)
    tree = ast.parse(src, filename=rel_posix)
    _assert_no_unused_top_imports(tree, rel_posix)
    _assert_no_unused_private_module_symbols(tree, rel_posix)
    _assert_no_duplicate_defs(tree, rel_posix)
    _assert_valid_except_handlers(tree, rel_mod, rel_posix)
    _assert_no_stateless_private_methods(tree, rel_posix)
    _assert_no_cross_collaborator_private_calls(tree, rel_posix)

    _audit_scoped_globals_classes_and_imports(tree.body, rel_posix, scope_kind="top", cls_owner=None)

    os_aliases = {
        "os",
        *(
            al.asname or "os"
            for imp_node in ast.walk(tree)
            if isinstance(imp_node, ast.Import)
            for al in imp_node.names
            if al.name == "os"
        ),
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "Any":
            raise AssertionError(f"Type erasure 'Any' forbidden in {rel_posix}:{node.lineno}")
        if isinstance(node, ast.Attribute) and node.attr in {"Any", "getattr", "setattr", "hasattr", "delattr", "__getattribute__", "__delattr__", "eval", "exec"}:
            raise AssertionError(f"Forbidden attribute '{node.attr}' in {rel_posix}:{node.lineno}")
        if isinstance(node, ast.Attribute) and node.attr == "__setattr__":
            _assert_allowed_object_setattr(tree, rel_posix, node)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            check(node.func.id != "print", lambda: f"Bare print() forbidden in {rel_posix}:{node.lineno}")
            check(node.func.id not in {"getattr", "setattr", "hasattr", "delattr", "__import__", "vars", "dir", "eval", "exec"}, lambda: f"Dynamic {node.func.id} forbidden in {rel_posix}:{node.lineno}")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            check(
                not (
                    isinstance(node.func.value, ast.Name)
                    and node.func.value.id in os_aliases
                    and node.func.attr in {"getcwd", "getcwdb", "chdir", "fchdir"}
                ),
                lambda: f"os.{node.func.attr}() forbidden in {rel_posix}:{node.lineno}",
            )
            check(node.func.attr not in {"abspath", "cwd"}, lambda: f"Implicit cwd call .{node.func.attr}() forbidden in {rel_posix}:{node.lineno}")
        if isinstance(node, ast.Attribute) and node.attr in {"__dict__", "import_module"}:
            _assert_allowed_kernel_reflection(tree, rel_posix, node)
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in os_aliases
            and node.attr in {"environ", "getenv", "putenv", "unsetenv"}
        ):
            check(
                rel_posix in _ALLOWED_KERNEL_ENVIRON_FILES,
                lambda: f"Unauthorized os.{node.attr} access in kernel {rel_posix}:{node.lineno}",
            )
        if isinstance(node, ast.ImportFrom):
            if node.module == "os":
                for imp_al in node.names:
                    check(
                        imp_al.name not in {"getcwd", "getcwdb", "chdir", "fchdir"},
                        lambda nm=imp_al.name, ln=node.lineno: f"Forbidden os.{nm} import in kernel {rel_posix}:{ln}",
                    )
                    check(
                        imp_al.name not in {"environ", "getenv", "putenv", "unsetenv"}
                        or rel_posix in _ALLOWED_KERNEL_ENVIRON_FILES,
                        lambda nm=imp_al.name, ln=node.lineno: f"Unauthorized os.{nm} import in kernel {rel_posix}:{ln}",
                    )
            elif node.module in {"os.path", "posixpath", "ntpath"}:
                for imp_al in node.names:
                    check(
                        imp_al.name != "abspath",
                        lambda ln=node.lineno: f"Forbidden abspath import in kernel {rel_posix}:{ln}",
                    )
            elif node.module == "importlib":
                for imp_al in node.names:
                    check(
                        imp_al.name != "import_module" or rel_posix == "core/execution/runtime/module_slot.py",
                        lambda ln=node.lineno: f"Forbidden importlib.import_module import in kernel {rel_posix}:{ln}",
                    )
            elif node.module == "builtins":
                for imp_al in node.names:
                    check(
                        imp_al.name not in {"getattr", "setattr", "hasattr", "delattr", "__import__", "vars", "dir", "eval", "exec", "print"},
                        lambda nm=imp_al.name, ln=node.lineno: f"Forbidden builtins.{nm} import in kernel {rel_posix}:{ln}",
                    )
            elif node.module == "functools":
                for imp_al in node.names:
                    check(
                        imp_al.name not in {"lru_cache", "cache"},
                        lambda nm=imp_al.name, ln=node.lineno: f"Forbidden functools.{nm} cache import in kernel {rel_posix}:{ln}",
                    )
        if isinstance(node, ast.Assert):
            raise AssertionError(f"Bare assert forbidden in kernel {rel_posix}:{node.lineno}")
        if isinstance(node, ast.Lambda) and isinstance(node.body, ast.Tuple) and len(node.body.elts) >= 3:
            raise AssertionError(f"Wide 3+ tuple lambda forbidden in {rel_posix}:{node.lineno}")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                dec_target = dec.func if isinstance(dec, ast.Call) else dec
                dec_name = (
                    dec_target.id
                    if isinstance(dec_target, ast.Name)
                    else (dec_target.attr if isinstance(dec_target, ast.Attribute) else "")
                )
                check(
                    dec_name not in {"lru_cache", "cache"},
                    lambda dn=dec_name, ln=node.lineno: f"Process-global @{dn} cache forbidden in {rel_posix}:{ln}",
                )
            _assert_no_local_imports(node, rel_posix)
            _assert_no_wide_tuple_params(node, rel_posix)
            _assert_no_mutable_default_args(node, rel_posix)
            _assert_no_unused_function_params(node, rel_posix)
        _check_dag_imports(node, rel_mod, forbidden_by_prefix)


_ALLOWED_KERNEL_ENVIRON_FILES: Final[frozenset[str]] = frozenset(
    {
        "core/foundation/proc.py",
        "core/execution/runtime/worker_entry.py",
        "core/execution/runtime/worker_pool.py",
        "core/surface/cli/caller_mode.py",
        "core/surface/cli/entrypoint.py",
    }
)

_ALLOWED_KERNEL_REFLECTION_FUNCS: Final[dict[str, frozenset[str]]] = {
    "core/foundation/codec.py": frozenset(
        {
            "_populate_module_and_outer_classes",
            "_populate_qualname_and_closure_ns",
            "_populate_single_mro_base",
            "_resolve_single_class_hints",
            "_needs_localns_for_forward_ref",
            "_resolve_forward_ref",
        }
    ),
    "core/execution/runtime/module_slot.py": frozenset(
        {"_make_scoped_builtins", "exec_module", "_ensure_finder", "_ensure_scoped_finder_and_import_guards", "_deactivate_finder_if_empty_locked", "load_module_artifact", "_is_verified_core_frame", "_is_internal_core_thread_spawner", "_is_stdlib_import_machinery_frame"}
    ),
}


def _assert_allowed_kernel_reflection(tree: ast.AST, rel_posix: str, attr_node: ast.Attribute) -> None:
    allowed_fns = _ALLOWED_KERNEL_REFLECTION_FUNCS.get(rel_posix, frozenset())
    check(allowed_fns, lambda: f"Reflection {attr_node.attr} forbidden in {rel_posix}:{attr_node.lineno}")
    if attr_node.attr == "import_module":
        check(rel_posix == "core/execution/runtime/module_slot.py", lambda: f"import_module forbidden in {rel_posix}:{attr_node.lineno}")
    enclosing = [
        fn.name
        for fn in ast.walk(tree)
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
        and fn.lineno <= attr_node.lineno <= (fn.end_lineno or fn.lineno)
        and any(sub is attr_node for sub in ast.walk(fn))
    ]
    check(any(nm in allowed_fns for nm in enclosing), lambda: f"Reflection {attr_node.attr} outside allowlisted functions in {rel_posix}:{attr_node.lineno}")


_ALLOWED_FROZEN_INIT_FNS: Final[frozenset[str]] = frozenset(
    {"__post_init__", "__init__", "_frame_from_trusted_wire", "to_outcome", "_mint_scoped_vfs", "_mint_kernel_vfs"}
)


def _assert_allowed_object_setattr(tree: ast.AST, rel_posix: str, attr_node: ast.Attribute) -> None:
    check(
        isinstance(attr_node.value, ast.Name) and attr_node.value.id == "object",
        lambda: f"Non-object __setattr__ forbidden in {rel_posix}:{attr_node.lineno}",
    )
    enclosing = [
        fn.name
        for fn in ast.walk(tree)
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
        and fn.lineno <= attr_node.lineno <= (fn.end_lineno or fn.lineno)
        and any(sub is attr_node for sub in ast.walk(fn))
    ]
    if not enclosing:
        check(
            rel_posix == "core/foundation/primitives.py",
            lambda: f"Module-level object.__setattr__ forbidden in {rel_posix}:{attr_node.lineno}",
        )
        return
    check(
        any(nm in _ALLOWED_FROZEN_INIT_FNS for nm in enclosing),
        lambda: f"object.__setattr__ outside frozen init allowlist in {rel_posix}:{attr_node.lineno}",
    )


def _assert_no_mutable_default_args(fn_node: ast.FunctionDef | ast.AsyncFunctionDef, label: str) -> None:
    all_defaults: list[Optional[ast.expr]] = [*fn_node.args.defaults, *fn_node.args.kw_defaults]
    for dflt in all_defaults:
        if dflt is None:
            continue
        if isinstance(dflt, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
            raise AssertionError(f"Mutable literal default argument forbidden on {fn_node.name} in {label}:{fn_node.lineno}")
        if isinstance(dflt, ast.Call) and isinstance(dflt.func, ast.Name) and dflt.func.id in {"list", "dict", "set", "bytearray"}:
            raise AssertionError(f"Mutable constructor default argument forbidden on {fn_node.name} in {label}:{fn_node.lineno}")


def _is_wide_tuple_subscript(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Name)
        and node.value.id in {"tuple", "Tuple"}
        and isinstance(node.slice, ast.Tuple)
        and len(node.slice.elts) >= 3
    )


_TUPLE_RETURN_COMPAT_NAMES: Final[frozenset[str]] = frozenset(
    {"tuple", "Tuple", "Sequence", "Iterable", "object", "JsonValue", "JsonArray", "ScopedHop"}
)


def _iter_direct_fn_returns(stmts: Sequence[ast.stmt]) -> list[ast.Return]:
    found: list[ast.Return] = []
    for st in stmts:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(st, ast.Return):
            found.append(st)
        for ch in ast.iter_child_nodes(st):
            if isinstance(ch, ast.stmt):
                found.extend(_iter_direct_fn_returns((ch,)))
    return found


def _assert_no_wide_tuple_params(fn_node: ast.FunctionDef | ast.AsyncFunctionDef, label: str) -> None:
    if fn_node.name.startswith("_"):
        if (
            fn_node.returns is not None
            and isinstance(fn_node.returns, ast.Subscript)
            and isinstance(fn_node.returns.value, ast.Name)
            and fn_node.returns.value.id in {"tuple", "Tuple"}
            and isinstance(fn_node.returns.slice, ast.Tuple)
            and len(fn_node.returns.slice.elts) >= 4
        ):
            raise AssertionError(f"Wide 4+-tuple return annotation forbidden in private {label}:{fn_node.name}")
        return
    for arg in (*fn_node.args.posonlyargs, *fn_node.args.args, *fn_node.args.kwonlyargs):
        if arg.annotation is not None and any(_is_wide_tuple_subscript(s) for s in ast.walk(arg.annotation)):
            raise AssertionError(f"Anonymous 3+-tuple parameter '{arg.arg}' forbidden in {label}:{fn_node.name}")
    if fn_node.returns is not None and any(_is_wide_tuple_subscript(s) for s in ast.walk(fn_node.returns)):
        raise AssertionError(f"Anonymous 3+-tuple return annotation forbidden in {label}:{fn_node.name}")
    allows_tuple = fn_node.returns is None or any(
        isinstance(n, ast.Name) and n.id in _TUPLE_RETURN_COMPAT_NAMES for n in ast.walk(fn_node.returns)
    )
    is_homog_seq = isinstance(fn_node.returns, ast.Subscript) and (
        (isinstance(fn_node.returns.value, ast.Name) and fn_node.returns.value.id == "Sequence")
        or (
            isinstance(fn_node.returns.value, ast.Name)
            and fn_node.returns.value.id in {"tuple", "Tuple"}
            and isinstance(fn_node.returns.slice, ast.Tuple)
            and len(fn_node.returns.slice.elts) == 2
            and isinstance(fn_node.returns.slice.elts[1], ast.Constant)
            and fn_node.returns.slice.elts[1].value is Ellipsis
        )
    )
    for ret in _iter_direct_fn_returns(fn_node.body):
        if isinstance(ret.value, ast.Tuple):
            if not is_homog_seq and not any(isinstance(e, ast.Starred) for e in ret.value.elts) and len(ret.value.elts) >= 3:
                raise AssertionError(f"Anonymous 3+-tuple return literal forbidden in {label}:{fn_node.name}:{ret.lineno}")
            if not allows_tuple:
                raise AssertionError(f"Tuple return literal mismatches annotation in {label}:{fn_node.name}:{ret.lineno}")


def _resolve_import_from_base(node: ast.ImportFrom, rel_mod: str) -> str:
    pkg_parts = rel_mod.split(".")[:-1]
    if node.level > 0:
        keep = len(pkg_parts) - (node.level - 1)
        if keep <= 0:
            raise AssertionError(f"Relative import beyond package root in {rel_mod}: level={node.level}")
        base = ".".join(pkg_parts[:keep])
        if node.module:
            return f"{base}.{node.module}"
        return base
    return node.module or ""


def _assert_rpc_readonly_fs_import(node: ast.AST, bound_targets: Sequence[str], rel_mod: str) -> None:
    if isinstance(node, ast.Import):
        for imp in bound_targets:
            if imp == "core" or imp.startswith("core.filesystem"):
                raise AssertionError(f"Forbidden bare filesystem/core import in {rel_mod}: {imp}")
        return
    for imp in bound_targets:
        if imp.startswith("core.filesystem") and imp != "core.filesystem.fs.read_json_dict":
            raise AssertionError(f"Non-readonly filesystem import in {rel_mod}: {imp}")


_ALLOWED_CORE_IMPORTS_BY_PREFIX: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("core.__init__", ()),
    ("core.filesystem.__init__", ()),
    ("core.metadata.__init__", ()),
    ("core.packaging.__init__", ()),
    ("core.execution.__init__", ()),
    ("core.surface.__init__", ()),
    ("core.foundation.__init__", ("core.foundation",)),
    ("core.foundation.primitives", ("core.foundation.primitives",)),
    ("core.foundation.errors", ("core.foundation.errors", "core.foundation.primitives")),
    ("core.foundation.codec", ("core.foundation.codec", "core.foundation.primitives", "core.foundation.errors")),
    ("core.foundation.observability", ("core.foundation.observability", "core.foundation.primitives", "core.foundation.errors")),
    (
        "core.foundation.profiler",
        (
            "core.foundation.profiler",
            "core.foundation.observability",
            "core.foundation.primitives",
            "core.foundation.errors",
        ),
    ),
    ("core.foundation.proc", ("core.foundation.proc", "core.foundation.primitives", "core.foundation.errors")),
    (
        "core.filesystem.fs",
        (
            "core.filesystem.fs",
            "core.foundation.primitives",
            "core.foundation.errors",
            "core.foundation.observability",
            "core.foundation.proc",
        ),
    ),
    (
        "core.filesystem.vfs",
        (
            "core.filesystem.vfs",
            "core.filesystem.fs",
            "core.foundation.primitives",
            "core.foundation.errors",
            "core.foundation.codec",
        ),
    ),
    (
        "core.filesystem.storage",
        (
            "core.filesystem.storage",
            "core.filesystem.vfs",
            "core.filesystem.fs",
            "core.foundation.primitives",
            "core.foundation.errors",
            "core.foundation.observability",
            "core.foundation.profiler",
        ),
    ),
    (
        "core.filesystem.space",
        (
            "core.filesystem.space",
            "core.filesystem.storage",
            "core.filesystem.vfs",
            "core.filesystem.fs",
            "core.foundation.primitives",
            "core.foundation.errors",
            "core.foundation.codec",
            "core.foundation.observability",
            "core.foundation.profiler",
        ),
    ),
    (
        "core.metadata.config",
        (
            "core.metadata.config",
            "core.filesystem.fs",
            "core.foundation",
        ),
    ),
    (
        "core.metadata.contributes",
        (
            "core.metadata.contributes",
            "core.metadata.config",
            "core.filesystem.fs",
            "core.foundation",
        ),
    ),
    (
        "core.packaging.env",
        (
            "core.packaging.env",
            "core.metadata.config",
            "core.filesystem.vfs",
            "core.filesystem.fs",
            "core.foundation",
        ),
    ),
    (
        "core.packaging.installer",
        (
            "core.packaging.installer",
            "core.packaging.env",
            "core.metadata.contributes",
            "core.metadata.config",
            "core.filesystem.vfs",
            "core.filesystem.fs",
            "core.foundation",
        ),
    ),
    (
        "core.execution.event",
        (
            "core.execution.event",
            "core.foundation.primitives",
            "core.foundation.errors",
            "core.foundation.codec",
        ),
    ),
    (
        "core.execution.lifecycle",
        (
            "core.execution.lifecycle",
            "core.execution.event",
            "core.foundation.primitives",
            "core.foundation.errors",
            "core.foundation.observability",
        ),
    ),
    (
        "core.execution.rpc",
        (
            "core.execution.rpc",
            "core.filesystem.fs.read_json_dict",
            "core.foundation.primitives",
            "core.foundation.errors",
            "core.foundation.observability",
            "core.foundation.proc",
        ),
    ),
    (
        "core.execution.runtime",
        (
            "core.execution.runtime",
            "core.execution.event",
            "core.execution.lifecycle",
            "core.execution.rpc",
            "core.filesystem.fs",
            "core.filesystem.vfs",
            "core.filesystem.space",
            "core.metadata.config",
            "core.metadata.contributes",
            "core.foundation",
        ),
    ),
    (
        "core.execution.daemon",
        (
            "core.execution.daemon",
            "core.execution.runtime",
            "core.execution.lifecycle",
            "core.execution.rpc",
            "core.filesystem.fs",
            "core.foundation",
        ),
    ),
    (
        "core.surface.sdk",
        (
            "core.surface.sdk",
            "core.execution.runtime",
            "core.execution.rpc",
            "core.execution.event",
            "core.execution.lifecycle",
            "core.filesystem.vfs",
            "core.filesystem.storage",
            "core.filesystem.space",
            "core.metadata.config",
            "core.metadata.contributes",
            "core.foundation",
        ),
    ),
    (
        "core.surface.cli",
        (
            "core.surface.cli",
            "core.surface.sdk",
            "core.execution.runtime",
            "core.execution.rpc",
            "core.execution.event",
            "core.execution.lifecycle",
            "core.packaging.installer",
            "core.metadata.config",
            "core.filesystem.fs",
            "core.filesystem.vfs",
            "core.foundation",
        ),
    ),
    (
        "core.surface.bootstrap",
        (
            "core.surface.bootstrap",
            "core.surface.cli",
            "core.surface.sdk",
            "core.execution.daemon",
            "core.execution.runtime",
            "core.execution.rpc",
            "core.execution.lifecycle",
            "core.execution.event",
            "core.packaging.installer",
            "core.packaging.env",
            "core.metadata.contributes",
            "core.metadata.config",
            "core.filesystem.space",
            "core.filesystem.storage",
            "core.filesystem.vfs",
            "core.filesystem.fs",
            "core.foundation",
        ),
    ),
)


def _lookup_allowed_core_prefixes(rel_mod: str) -> Optional[tuple[str, ...]]:
    for mod_pfx, allowed in _ALLOWED_CORE_IMPORTS_BY_PREFIX:
        if rel_mod == mod_pfx or rel_mod.startswith(f"{mod_pfx}."):
            return allowed
    return None


def _check_dag_imports(
    node: ast.AST,
    rel_mod: str,
    forbidden_by_prefix: Sequence[tuple[str, tuple[str, ...]]],
) -> None:
    bound_targets: list[str] = []
    all_targets: list[str] = []
    base = ""
    if isinstance(node, ast.Import):
        bound_targets = [alias.name for alias in node.names]
        all_targets = list(bound_targets)
    elif isinstance(node, ast.ImportFrom):
        base = _resolve_import_from_base(node, rel_mod)
        bound_targets = [f"{base}.{a.name}" if base else a.name for a in node.names]
        all_targets = [base, *bound_targets] if base else list(bound_targets)
    if not all_targets:
        return
    if rel_mod.startswith("core.execution.rpc"):
        _assert_rpc_readonly_fs_import(node, bound_targets, rel_mod)
    applicable_bad = [bad for mod_p, bads in forbidden_by_prefix if rel_mod.startswith(mod_p) for bad in bads]
    if rel_mod == "core.surface.sdk" or (
        rel_mod.startswith("core.surface.sdk.") and not rel_mod.startswith("core.surface.sdk.advanced")
    ):
        applicable_bad.append("core.surface.sdk.advanced")
    for imp in all_targets:
        if any(imp.startswith(bad) for bad in applicable_bad):
            raise AssertionError(f"Illegal reverse import in {rel_mod}: {imp}")
    allowed_core_prefixes = _lookup_allowed_core_prefixes(rel_mod)
    if allowed_core_prefixes is None:
        raise AssertionError(f"Module '{rel_mod}' missing from explicit DAG allowlist")
    for b_imp in bound_targets:
        if b_imp == "core" or b_imp.startswith("core."):
            if not any(b_imp == pfx or b_imp.startswith(f"{pfx}.") for pfx in allowed_core_prefixes):
                raise AssertionError(f"Import '{b_imp}' not in explicit DAG allowlist for {rel_mod}")
    if (
        isinstance(node, ast.ImportFrom)
        and (base == "core.foundation" or "core.foundation" in bound_targets)
        and any(bad.startswith("core.foundation.") for bad in applicable_bad)
    ):
        raise AssertionError(f"Illegal barrel import from core.foundation in {rel_mod}")
    for b_imp in bound_targets:
        if any(bad == b_imp or bad.startswith(f"{b_imp}.") for bad in applicable_bad):
            raise AssertionError(f"Illegal parent-package umbrella import in {rel_mod}: {b_imp}")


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


def _assert_no_local_imports(fn_node: ast.FunctionDef | ast.AsyncFunctionDef, label: str) -> None:
    for sub in ast.walk(fn_node):
        if isinstance(sub, (ast.Import, ast.ImportFrom)):
            if (
                label == "yscb.py"
                and fn_node.name in _BOOT_DELEGATE_FNS
                and isinstance(sub, ast.ImportFrom)
                and sub.module is not None
                and sub.module.startswith("core.")
            ):
                continue
            raise AssertionError(f"Function-local import forbidden in {label}:{fn_node.name}:{sub.lineno}")


def _collect_ast_and_str_ann_loads(tree: ast.AST) -> set[str]:
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    for n in ast.walk(tree):
        if isinstance(n, ast.AnnAssign) and isinstance(n.annotation, ast.Constant) and isinstance(n.annotation.value, str):
            try:
                ann_t = ast.parse(n.annotation.value, mode="eval")
                used.update(sn.id for sn in ast.walk(ann_t) if isinstance(sn, ast.Name))
            except SyntaxError:
                pass
    return used


def _assert_all_ann_assign_symbols_resolve(tree: ast.AST, label: str) -> None:
    if not isinstance(tree, ast.Module):
        return
    known = {k for k, _ in inspect.getmembers_static(builtins)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            known.update(al.asname or al.name.split(".")[0] for al in node.names)
        elif isinstance(node, ast.ImportFrom):
            known.update(al.asname or al.name for al in node.names)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            known.add(node.name)
        elif isinstance(node, ast.arg):
            known.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            known.add(node.id)
    ann_nodes = [n for n in ast.walk(tree) if isinstance(n, ast.AnnAssign) and n.annotation is not None]
    for node in ann_nodes:
        for sub in ast.walk(node.annotation):
            if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load):
                check(
                    sub.id in known,
                    lambda s=sub.id, ln=node.lineno: f"Unimported annotation symbol {s!r} in {label}:{ln}",
                )


def _assert_no_unused_top_imports(tree: ast.AST, label: str) -> None:
    _assert_all_ann_assign_symbols_resolve(tree, label)
    if not isinstance(tree, ast.Module):
        return
    seen_bound: set[str] = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for al in stmt.names:
                nm = al.asname or al.name.split(".")[0]
                check(nm not in seen_bound, lambda: f"Duplicate top-level import '{nm}' in {label}:{stmt.lineno}")
                seen_bound.add(nm)
        elif isinstance(stmt, ast.ImportFrom) and stmt.module != "__future__":
            for al in stmt.names:
                nm = al.asname or al.name
                check(nm not in seen_bound, lambda: f"Duplicate top-level import '{nm}' in {label}:{stmt.lineno}")
                seen_bound.add(nm)
    if label.endswith("__init__.py"):
        return
    used = _collect_ast_and_str_ann_loads(tree)
    for nm in seen_bound:
        check(nm in used, lambda: f"Unused import '{nm}' in {label}")


def _assert_no_stateless_private_methods(tree: ast.AST, label: str) -> None:
    for cls_node in ast.walk(tree):
        if not isinstance(cls_node, ast.ClassDef):
            continue
        for ch in cls_node.body:
            if not isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not ch.name.startswith("_") or ch.name.startswith("__") or _is_stub_ellipsis_fn(ch):
                continue
            decs = {
                d.id if isinstance(d, ast.Name) else (d.attr if isinstance(d, ast.Attribute) else "")
                for d in ch.decorator_list
            }
            if decs & {"staticmethod", "abstractmethod", "overload"}:
                continue
            pos_args = [*ch.args.posonlyargs, *ch.args.args]
            expected_rcvr = "cls" if "classmethod" in decs else "self"
            if not pos_args or pos_args[0].arg != expected_rcvr:
                continue
            used = {
                sub.id
                for st in ch.body
                for sub in ast.walk(st)
                if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load)
            }
            check(expected_rcvr in used, lambda: f"Stateless private method '{cls_node.name}.{ch.name}' in {label}:{ch.lineno}")


def _assert_no_cross_collaborator_private_calls(tree: ast.AST, label: str) -> None:
    cls_privs: dict[str, set[str]] = {}
    for cnode in ast.walk(tree):
        if not isinstance(cnode, ast.ClassDef):
            continue
        own: set[str] = set()
        for ch in cnode.body:
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                own.add(ch.name)
            elif isinstance(ch, ast.Assign):
                for tgt in ch.targets:
                    if isinstance(tgt, ast.Name):
                        own.add(tgt.id)
            elif isinstance(ch, ast.AnnAssign) and isinstance(ch.target, ast.Name):
                own.add(ch.target.id)
        for sub in ast.walk(cnode):
            if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name) and sub.value.id in {"self", "cls"}:
                own.add(sub.attr)
        cls_privs[cnode.name] = own

    cls_stack: list[str] = []

    def _visit(node: ast.AST) -> None:
        if isinstance(node, ast.ClassDef):
            cls_stack.append(node.name)
            for ch in node.body:
                _visit(ch)
            cls_stack.pop()
            return
        if isinstance(node, ast.Attribute) and node.attr.startswith("_") and not node.attr.startswith("__"):
            val = node.value
            allowed = False
            if isinstance(val, ast.Name) and (val.id in {"self", "cls"} or val.id in cls_stack):
                allowed = True
            elif cls_stack and node.attr in cls_privs.get(cls_stack[-1], set()):
                allowed = True
            elif label.endswith("foundation/codec.py") and isinstance(val, ast.Name) and val.id == "typing" and node.attr == "_cleanups":
                allowed = True
            elif label.endswith("execution/runtime/module_slot.py") and isinstance(val, ast.Name) and val.id == "frozen_mod" and node.attr == "_gcd_import":
                allowed = True
            if not allowed:
                raise AssertionError(
                    f"Cross-collaborator private access '{ast.unparse(val)}.{node.attr}' forbidden in {label}:{node.lineno}"
                )
        for ch in ast.iter_child_nodes(node):
            _visit(ch)

    _visit(tree)


def _assert_no_duplicate_defs(tree: ast.AST, label: str) -> None:
    for scope in ast.walk(tree):
        if not isinstance(scope, (ast.Module, ast.ClassDef)):
            continue
        seen_names: set[str] = set()
        for ch in scope.body:
            if not isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            is_ov = any(
                (isinstance(d, ast.Name) and d.id == "overload")
                or (isinstance(d, ast.Attribute) and d.attr == "overload")
                for d in ch.decorator_list
            )
            if is_ov:
                continue
            check(ch.name not in seen_names, lambda: f"Duplicate function/method {ch.name} in {label}:{ch.lineno}")
            seen_names.add(ch.name)


def _is_stub_ellipsis_fn(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    if any(
        (isinstance(d, ast.Name) and d.id in {"overload", "abstractmethod"})
        or (isinstance(d, ast.Attribute) and d.attr in {"overload", "abstractmethod"})
        for d in node.decorator_list
    ):
        return True
    stmts = node.body
    if len(stmts) == 1 and isinstance(stmts[0], ast.Expr) and isinstance(stmts[0].value, ast.Constant):
        return stmts[0].value.value is Ellipsis
    if (
        len(stmts) == 2
        and isinstance(stmts[0], ast.Expr)
        and isinstance(stmts[0].value, ast.Constant)
        and isinstance(stmts[0].value.value, str)
        and isinstance(stmts[1], ast.Expr)
        and isinstance(stmts[1].value, ast.Constant)
    ):
        return stmts[1].value.value is Ellipsis
    return False


def _assert_no_unused_function_params(node: ast.FunctionDef | ast.AsyncFunctionDef, label: str) -> None:
    if _is_stub_ellipsis_fn(node):
        return
    if (label.startswith("embedded:") or label.startswith("inline_py_")) and node.name in {"run", "on_start", "on_init"}:
        return
    used = {
        sub.id
        for stmt in node.body
        for sub in ast.walk(stmt)
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load)
    }
    all_args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
    if node.args.vararg is not None:
        all_args.append(node.args.vararg)
    if node.args.kwarg is not None:
        all_args.append(node.args.kwarg)
    for idx, arg in enumerate(all_args):
        if (idx == 0 and arg.arg in {"self", "cls"}) or arg.arg.startswith("_"):
            continue
        if arg.arg not in used:
            raise AssertionError(f"Unused parameter '{arg.arg}' in {label}:{node.name} (line {node.lineno})")


_ROUND_SYM_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|_)(?:round\d+|rig_\d+|r[1-9]\d*(?!c\d))(?:_|[A-Z]|$)", re.IGNORECASE
)
_LOCAL_RIG_NUM_RE: Final[re.Pattern[str]] = re.compile(r"^_?rig_\d+$", re.IGNORECASE)


def _assert_zero_round_symbol_names(tree: ast.AST, label: str) -> None:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and _ROUND_SYM_RE.search(node.name):
            raise AssertionError(f"Round-numbered symbol '{node.name}' forbidden in {label}:{node.lineno}")
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            if _LOCAL_RIG_NUM_RE.match(node.id) or (len(node.id) >= 4 and _ROUND_SYM_RE.search(node.id)):
                raise AssertionError(f"Round/lineno-numbered variable '{node.id}' forbidden in {label}:{node.lineno}")


def _audit_ast_tree_metrics(tree: ast.AST, label: str, *, allow_import_module: bool = False) -> None:
    _assert_no_unused_top_imports(tree, label)
    _assert_no_duplicate_defs(tree, label)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "Any":
            raise AssertionError(f"Any forbidden in {label}:{node.lineno}")
        if isinstance(node, ast.Attribute) and node.attr in {"Any", "getattr", "setattr", "hasattr", "delattr", "eval", "exec"}:
            raise AssertionError(f"Forbidden attribute '{node.attr}' in {label}:{node.lineno}")
        if isinstance(node, ast.Attribute):
            check(node.attr != "__dict__", lambda: f"Direct .__dict__ reflection forbidden in {label}:{node.lineno}")
            if not allow_import_module:
                check(node.attr != "import_module", lambda: f"Runtime import_module forbidden in {label}:{node.lineno}")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            check(node.func.id != "print", lambda: f"Bare print() forbidden in {label}:{node.lineno}")
            check(node.func.id not in {"getattr", "setattr", "hasattr", "delattr", "__import__", "vars", "dir", "eval", "exec"}, lambda: f"Dynamic {node.func.id} forbidden in {label}")
        if isinstance(node, ast.Assert):
            raise AssertionError(f"Bare assert forbidden under -O in {label}:{node.lineno}")
        if isinstance(node, ast.Lambda) and isinstance(node.body, ast.Tuple) and len(node.body.elts) >= 3:
            raise AssertionError(f"Wide 3+ tuple lambda forbidden in {label}:{node.lineno}")
        if isinstance(node, ast.Import):
            for al in node.names:
                check(al.name != "pickle", lambda: f"Forbidden pickle import in {label}:{node.lineno}")
        if isinstance(node, ast.ImportFrom):
            check(node.module != "pickle", lambda: f"Forbidden pickle import in {label}:{node.lineno}")
            if node.module == "functools":
                for imp_al in node.names:
                    check(
                        imp_al.name not in {"lru_cache", "cache"},
                        lambda nm=imp_al.name, ln=node.lineno: f"Forbidden functools.{nm} cache import in {label}:{ln}",
                    )
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                dec_target = dec.func if isinstance(dec, ast.Call) else dec
                dec_name = (
                    dec_target.id
                    if isinstance(dec_target, ast.Name)
                    else (dec_target.attr if isinstance(dec_target, ast.Attribute) else "")
                )
                check(
                    dec_name not in {"lru_cache", "cache"},
                    lambda dn=dec_name, ln=node.lineno: f"Process-global @{dn} cache forbidden in {label}:{ln}",
                )
            _assert_no_local_imports(node, label)
            _assert_no_wide_tuple_params(node, label)
            _assert_no_mutable_default_args(node, label)
            _assert_no_unused_function_params(node, label)


def _assert_zero_comment_noise_bytes(raw_bytes: bytes, label: str) -> None:
    comment_noise_re = re.compile(
        r"\b(?:FR-\d+|DR-\d+|EC-\d+|AUD-[A-Z0-9_-]+|P[0-3](?:-\d+)?|D[1-5]|S[1-6]|RC-\d+|N-\d+|"
        r"R[1-9]\d*(?:-[A-Z0-9]+)?|Issue-\d+|TODO|FIXME)\b|#\s*Step\s+\d+|#\s*Sub-path\s+\d+|\bProbe\s+[A-Z0-9]|^#\s*[-=]{3,}",
        re.IGNORECASE,
    )
    lines = raw_bytes.splitlines(keepends=True)
    it = iter(lines)
    for tok in tokenize.tokenize(lambda: next(it, b"")):
        if tok.type == tokenize.COMMENT:
            m = comment_noise_re.search(tok.string)
            check(m is None, lambda: f"Forbidden comment noise '{m.group(0)}' in {label}:{tok.start[0]}")


def _assert_zero_comment_noise(py_path: Path) -> None:
    _assert_zero_comment_noise_bytes(py_path.read_bytes(), py_path.name)


_ROUND_STR_NOISE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:blind[-_ ]?review|\bround[-_ ]?\d+\b|(?:_|-)r[1-9]\d*(?:$|[/_-]))",
    re.IGNORECASE,
)


def _assert_zero_round_string_literals(tree: ast.AST, label: str) -> None:
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            m = _ROUND_STR_NOISE_RE.search(node.value)
            check(m is None, lambda: f"Forbidden round/review string noise {m.group(0)!r} in {label}:{node.lineno}")


_PUBLIC_DOMAIN_ROOTS: Final[dict[str, object]] = {
    "core": core,
    "core.foundation": foundation_pkg,
    "core.filesystem.fs": fs_pkg,
    "core.filesystem.vfs": vfs_pkg,
    "core.filesystem.storage": storage_pkg,
    "core.filesystem.space": space_pkg,
    "core.metadata.config": config_pkg,
    "core.metadata.contributes": contributes_pkg,
    "core.packaging.env": env_pkg,
    "core.packaging.installer": installer_pkg,
    "core.execution.event": event_pkg,
    "core.execution.lifecycle": lifecycle_pkg,
    "core.execution.rpc": rpc_pkg,
    "core.execution.runtime": runtime_pkg,
    "core.execution.daemon": daemon_pkg,
    "core.surface.sdk": sdk_pkg,
    "core.surface.sdk.advanced": sdk_adv_pkg,
    "core.surface.cli": cli_pkg,
    "core.surface.bootstrap": bootstrap_pkg,
}


def _assert_zero_whitebox_private_access_in_tests(tree: ast.AST, label: str) -> None:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("core") and alias.name not in _PUBLIC_DOMAIN_ROOTS:
                    raise AssertionError(f"Internal submodule import '{alias.name}' forbidden in {label}:{node.lineno}")
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("core"):
            dom_mod = _PUBLIC_DOMAIN_ROOTS.get(node.module)
            if dom_mod is None:
                raise AssertionError(f"Internal submodule import 'from {node.module}' forbidden in {label}:{node.lineno}")
            pub_all = set(dict(inspect.getmembers_static(dom_mod)).get("__all__", ()))
            for alias in node.names:
                check(
                    not alias.name.startswith("_") and (node.module == "core" or alias.name in pub_all),
                    lambda nm=alias.name, md=node.module, ln=node.lineno: f"Unexported import '{md}.{nm}' forbidden in {label}:{ln}",
                )
        if isinstance(node, ast.Attribute) and node.attr.startswith("_") and not node.attr.startswith("__"):
            if isinstance(node.value, ast.Name) and node.value.id in {"self", "cls"}:
                continue
            raise AssertionError(f"Whitebox private attribute access '.{node.attr}' forbidden in {label}:{node.lineno}")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if (
                isinstance(node.func.value, ast.Attribute)
                and isinstance(node.func.value.value, ast.Name)
                and node.func.value.value.id == "os"
                and node.func.value.attr == "environ"
                and node.func.attr in {"pop", "setdefault", "update", "clear"}
            ):
                raise AssertionError(f"Global os.environ.{node.func.attr}() mutation forbidden in {label}:{node.lineno}")
            if isinstance(node.func.value, ast.Name) and node.func.value.id == "os" and node.func.attr in {"putenv", "unsetenv"}:
                raise AssertionError(f"Global os.{node.func.attr}() mutation forbidden in {label}:{node.lineno}")
        if isinstance(node, (ast.Assign, ast.Delete)):
            for tgt in node.targets:
                if (
                    isinstance(tgt, ast.Subscript)
                    and isinstance(tgt.value, ast.Attribute)
                    and isinstance(tgt.value.value, ast.Name)
                    and tgt.value.value.id == "os"
                    and tgt.value.attr == "environ"
                ):
                    raise AssertionError(f"Global os.environ[...] mutation forbidden in {label}:{node.lineno}")
    forbidden_toks = ("YSCB_" + "WORKER_AUTH_TOKEN", "_" + "yscb_v2_mod_", "_" + "ScopedModuleFinder")
    gate0_exempt_fns = {"verify_gate0_ast_architecture", "_assert_zero_whitebox_private_access_in_tests"}
    for top_stmt in tree.body if isinstance(tree, ast.Module) else ():
        is_exempt_fn = isinstance(top_stmt, ast.FunctionDef) and top_stmt.name in gate0_exempt_fns
        for fn_n in ast.walk(top_stmt):
            if isinstance(fn_n, ast.Constant) and isinstance(fn_n.value, str):
                for bad_tok in forbidden_toks:
                    check(bad_tok not in fn_n.value, lambda bt=bad_tok, ln=fn_n.lineno: f"Whitebox internal literal {bt!r} forbidden in {label}:{ln}")
                if not is_exempt_fn and fn_n.value == "core.execution.runtime.worker_entry":
                    raise AssertionError(f"Direct internal module CLI string forbidden in {label}:{fn_n.lineno}")


def _target_expr_writes_py(expr: ast.AST) -> bool:
    for sub in ast.walk(expr):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and sub.value.endswith(".py"):
            return True
    return False


def _placeholder_for_joined_interp(prev_chunk: str) -> str:
    if prev_chunk.endswith("."):
        return "X"
    if prev_chunk.endswith(("'", '"')):
        return "x"
    if prev_chunk.endswith(("=", "(", ",", " ", ":")):
        return "1"
    return "X"


def _extract_const_str_or_joined_lines(expr: Optional[ast.AST]) -> Optional[str]:
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    if isinstance(expr, (ast.Tuple, ast.List)) and expr.elts and all(
        isinstance(e, ast.Constant) and isinstance(e.value, str) for e in expr.elts
    ):
        return "\n".join(e.value for e in expr.elts if isinstance(e, ast.Constant) and isinstance(e.value, str))
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
        left_s = _extract_const_str_or_joined_lines(expr.left)
        right_s = _extract_const_str_or_joined_lines(expr.right)
        return (left_s + right_s) if (left_s is not None and right_s is not None) else None
    if isinstance(expr, ast.JoinedStr):
        parts: list[str] = []
        for val in expr.values:
            if isinstance(val, ast.Constant) and isinstance(val.value, str):
                parts.append(val.value)
            elif isinstance(val, ast.FormattedValue):
                parts.append(_placeholder_for_joined_interp(parts[-1] if parts else ""))
        return "".join(parts)
    return None


def _collect_inline_py_snippets(self_tree: ast.AST) -> list[tuple[int, str]]:
    snippets: list[tuple[int, str]] = []
    for node in ast.walk(self_tree):
        val_expr = node.value if isinstance(node, (ast.Assign, ast.AnnAssign, ast.Return)) else None
        cand_txt = _extract_const_str_or_joined_lines(val_expr)
        if cand_txt is not None and "def create_module(" in cand_txt:
            snippets.append((node.lineno, cand_txt))
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "write_text"
            and bool(node.args)
        ):
            w_txt = _extract_const_str_or_joined_lines(node.args[0])
            if w_txt is not None and ("def create_module(" in w_txt or _target_expr_writes_py(node.func.value)):
                snippets.append((node.lineno, w_txt))
    return snippets


def _assert_ctypes_argtypes_sequences(tree: ast.AST, label: str) -> None:
    for node in ast.walk(tree):
        targets: list[ast.expr] = []
        val: Optional[ast.expr] = None
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
            val = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            val = node.value
        if val is None:
            continue
        if any(isinstance(t, ast.Attribute) and t.attr == "argtypes" for t in targets):
            is_seq_or_none = isinstance(val, (ast.Tuple, ast.List)) or (
                isinstance(val, ast.Constant) and val.value is None
            )
            check(
                is_seq_or_none,
                lambda ln=node.lineno: f"ctypes .argtypes must be Tuple/List/None in {label}:{ln}",
            )


def _audit_inline_module_entry_literals(self_tree: ast.AST) -> None:
    for idx, (lineno, txt) in enumerate(_collect_inline_py_snippets(self_tree), 1):
        lbl = f"inline_py_{idx}:L{lineno}"
        parsed = ast.parse(txt, filename=lbl)
        _assert_zero_comment_noise_bytes(txt.encode("utf-8"), lbl)
        _verify_symtable_clean(txt, lbl)
        _assert_zero_round_symbol_names(parsed, lbl)
        _audit_ast_tree_metrics(parsed, lbl, allow_import_module=True)
    snippet_sources = [*sorted((CORE_SRC_ROOT / "core").rglob("*.py")), CORE_V2_ROOT / "yscb.py"]
    for src_p in snippet_sources:
        src_tree = ast.parse(src_p.read_text(encoding="utf-8"), filename=src_p.name)
        _assert_ctypes_argtypes_sequences(src_tree, src_p.name)
        for stmt in src_tree.body:
            t_name = ""
            v_expr: Optional[ast.expr] = None
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                t_name, v_expr = stmt.targets[0].id, stmt.value
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                t_name, v_expr = stmt.target.id, stmt.value
            if t_name.endswith("_SNIPPET") and v_expr is not None:
                sn_txt = _extract_const_str_or_joined_lines(v_expr)
                check(sn_txt is not None, lambda n=t_name: f"Unparseable snippet constant {n}")
                if sn_txt is not None:
                    sn_lbl = f"{src_p.name}:{t_name}"
                    sn_ast = ast.parse(sn_txt, filename=sn_lbl)
                    _assert_zero_comment_noise_bytes(sn_txt.encode("utf-8"), sn_lbl)
                    _verify_symtable_clean(sn_txt, sn_lbl)
                    _assert_zero_round_symbol_names(sn_ast, sn_lbl)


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


def audit_self_test_ast(include_runner: bool = True) -> None:
    test_files = sorted(TESTS_ROOT.glob("*.py"))
    check(test_files, "No test files found under core_v2/tests/")
    runner_path = CORE_V2_ROOT / "verify_execution_live.py"
    launcher_path = CORE_V2_ROOT / "yscb.py"
    extra_paths: list[Path] = []
    if include_runner:
        check(runner_path.is_file(), f"Missing verification runner: {runner_path}")
        check(launcher_path.is_file(), f"Missing standalone launcher: {launcher_path}")
        extra_paths = [runner_path, launcher_path]
        _audit_launcher_stdlib_and_globals(launcher_path)
    py_paths = [*test_files, *extra_paths]
    for py_path in py_paths:
        src = py_path.read_text(encoding="utf-8")
        check(("# type" + ": ignore") not in src, f"Test suite must not suppress static type checks: {py_path.name}")
        _assert_zero_comment_noise(py_path)
        _verify_symtable_clean(src, py_path.name)
        tree = ast.parse(src, filename=py_path.name)
        _assert_zero_round_symbol_names(tree, py_path.name)
        _assert_zero_round_string_literals(tree, py_path.name)
        _assert_zero_whitebox_private_access_in_tests(tree, py_path.name)
        _audit_ast_tree_metrics(tree, py_path.name, allow_import_module=False)
        _audit_inline_module_entry_literals(tree)
    all_suite_mods = (
        _test_harness_mod,
        _t_foundation_fs,
        _t_metadata_packaging,
        _t_rc_e2e,
        _t_runtime_daemon,
        _t_surface_cli_e2e,
        _t_surface_sdk,
        _t_unplug,
        _t_vfs_storage_space,
        _verify_runner_mod,
        launcher_mod,
    )
    check(len(all_suite_mods) == 11, "Expected all suite modules loaded for runtime hint audit")
    for mod_p in py_paths:
        resolved_p = mod_p.resolve()
        if resolved_p == Path(__file__).resolve() and "tests.test_gate0" not in sys.modules:
            target_mod_name = "__main__"
        elif resolved_p.parent == TESTS_ROOT.resolve():
            target_mod_name = "tests" if resolved_p.name == "__init__.py" else f"tests.{resolved_p.stem}"
        elif resolved_p == runner_path.resolve():
            target_mod_name = "verify_execution_live"
        elif resolved_p == launcher_path.resolve():
            target_mod_name = "yscb"
        else:
            continue
        check(target_mod_name in sys.modules, lambda m=target_mod_name: f"Unloaded test module during Gate 0 audit: {m}")
        _assert_valid_except_handlers(
            ast.parse(resolved_p.read_text(encoding="utf-8"), filename=resolved_p.name),
            target_mod_name,
            resolved_p.name,
        )
        _verify_module_runtime_type_hints(target_mod_name)
    for tpl_name, tpl_src in EMBEDDED_MODULE_TEMPLATES:
        label = f"embedded:{tpl_name}"
        _verify_symtable_clean(tpl_src, label)
        tpl_tree = ast.parse(tpl_src, filename=label)
        _assert_zero_round_symbol_names(tpl_tree, label)
        _assert_zero_round_string_literals(tpl_tree, label)
        _assert_zero_whitebox_private_access_in_tests(tpl_tree, label)
        _audit_ast_tree_metrics(tpl_tree, label)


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
        merged.update(dict(inspect.getmembers_static(mod)))
    return merged


_DRAFT_SPECS: Final[frozenset[str]] = frozenset({
    "dev/dev.md",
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
        src_members = dict(inspect.getmembers_static(src_mod))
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
    design_root = CORE_V2_ROOT / "sub_module_design"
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
        actual_all_specs == expected_all_specs | _DRAFT_SPECS,
        lambda: f"Orphan or missing living spec files: diff={sorted(actual_all_specs ^ (expected_all_specs | _DRAFT_SPECS))}",
    )
    for draft_rel in _DRAFT_SPECS:
        draft_txt = (design_root / draft_rel).read_text(encoding="utf-8")
        check("Draft" in draft_txt, lambda: f"Draft spec {draft_rel} missing 'Draft' status marker")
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
        ns_map = dict(inspect.getmembers_static(mod))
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


def _verify_dag_guard_rejects_violations(
    forbidden_by_prefix: Sequence[tuple[str, tuple[str, ...]]],
) -> None:
    cases = (
        ("core.execution.runtime.dispatcher", "from core.execution import daemon"),
        ("core.execution.runtime.dispatcher", "from .. import daemon"),
        ("core.execution.runtime.dispatcher", "from core.surface import sdk"),
        ("core.foundation.primitives", "from core.surface.sdk import Module"),
        ("core.surface.sdk.client", "from core.execution.daemon import WorkspaceDaemon"),
        ("core.surface.sdk.client", "from core.surface.sdk.advanced import YscbClient"),
        ("core.surface.sdk.declarative", "from .advanced import YscbClient"),
        ("core.surface.sdk.client", "from core.packaging.env import ImmutableVenvPool"),
        ("core.surface.sdk.declarative", "from core.filesystem.fs import FileLock"),
        ("core.execution.event.engine", "from core.filesystem.fs import FileLock"),
        ("core.execution.rpc.channel", "from core.foundation.codec import DataclassCodec"),
        ("core.execution.rpc.channel", "from core.filesystem.fs import FileLock"),
        ("core.execution.rpc.channel", "import core.filesystem.fs as fs"),
        ("core.execution.runtime.dispatcher", "import core.execution as ex"),
        ("core.execution.event.engine", "from core import execution"),
        ("core.execution.event.engine", "from core.foundation import CancellationToken"),
        ("core.execution.rpc.channel", "from core.foundation import DataclassCodec"),
        ("core.foundation.proc", "from core.foundation.observability import clamp_wait_sec"),
        ("core.foundation.observability", "from core.foundation.proc import is_process_alive"),
        ("core.foundation.profiler", "from core.filesystem.fs import FileLock"),
        ("core.filesystem.vfs.mount", "from core.filesystem.space import SpaceRegistry"),
        ("core.filesystem.storage.database", "from core.filesystem.space import SpaceScanner"),
        ("core.filesystem.fs.atomic", "from core.filesystem.vfs import ScopedVfs"),
        ("core.metadata.config.matrix", "from core.filesystem.vfs import ScopedVfs"),
        ("core.metadata.config.matrix", "from core.metadata.contributes import MergeStrategy"),
        ("core.metadata.contributes.aggregator", "from core.packaging.env import EnvSpec"),
        ("core.packaging.env.pool", "from core.packaging.installer import MirrorStore"),
        ("core.packaging.installer.engine", "from core.execution.runtime import TaskId"),
        ("core.execution.rpc.channel", "from ... import foundation"),
        ("core.execution.rpc.channel", "from .... import foundation"),
        ("core.filesystem.fs.atomic", "from ... import foundation"),
        ("core.unknown.mod", "from core.foundation.primitives import HostPath"),
    )
    for mod_name, bad_stmt in cases:
        stmt_node = ast.parse(bad_stmt).body[0]
        caught = False
        try:
            _check_dag_imports(stmt_node, mod_name, forbidden_by_prefix)
        except AssertionError:
            caught = True
        if not caught:
            raise AssertionError(f"DAG guard failed to catch '{bad_stmt}' in {mod_name}")


def _verify_cross_package_public_exports(py_files: Sequence[Path]) -> None:
    core_pkg = CORE_SRC_ROOT / "core"
    facade_pairs = (
        ("core.foundation", foundation_pkg.__all__),
        ("core.filesystem.fs", fs_pkg.__all__),
        ("core.filesystem.vfs", vfs_pkg.__all__),
        ("core.filesystem.storage", storage_pkg.__all__),
        ("core.filesystem.space", space_pkg.__all__),
        ("core.metadata.config", config_pkg.__all__),
        ("core.metadata.contributes", contributes_pkg.__all__),
        ("core.packaging.env", env_pkg.__all__),
        ("core.packaging.installer", installer_pkg.__all__),
        ("core.execution.event", event_pkg.__all__),
        ("core.execution.lifecycle", lifecycle_pkg.__all__),
        ("core.execution.rpc", rpc_pkg.__all__),
        ("core.execution.runtime", runtime_pkg.__all__),
        ("core.execution.daemon", daemon_pkg.__all__),
        ("core.surface.sdk.advanced", sdk_adv_pkg.__all__),
        ("core.surface.sdk", sdk_pkg.__all__),
        ("core.surface.cli", cli_pkg.__all__),
        ("core.surface.bootstrap", bootstrap_pkg.__all__),
    )
    facades = tuple(name for name, _ in facade_pairs)
    pub_all = {name: set(exports) for name, exports in facade_pairs}
    for py_f in py_files:
        rel_mod = "core." + ".".join(py_f.relative_to(core_pkg).with_suffix("").parts)
        own_fac = next((f for f in facades if rel_mod.startswith(f + ".")), "")
        tree = ast.parse(py_f.read_text(encoding="utf-8"), filename=str(py_f))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                resolved_base = _resolve_import_from_base(node, rel_mod)
                target_fac = next((f for f in facades if resolved_base == f or resolved_base.startswith(f + ".")), "")
                if target_fac and target_fac != own_fac and not own_fac.startswith(target_fac + "."):
                    for al in node.names:
                        child_mod = f"{resolved_base}.{al.name}"
                        if child_mod in pub_all:
                            continue
                        check(
                            al.name in pub_all[target_fac],
                            f"{rel_mod} imports {resolved_base}.{al.name} bypassing {target_fac}.__all__",
                        )
                elif resolved_base:
                    for al in node.names:
                        child_mod = f"{resolved_base}.{al.name}"
                        sub_fac = next((f for f in facades if child_mod == f or child_mod.startswith(f + ".")), "")
                        if sub_fac and sub_fac != own_fac and not own_fac.startswith(sub_fac + "."):
                            check(
                                child_mod == sub_fac,
                                f"{rel_mod} imports private submodule {child_mod} via parent package {resolved_base}",
                            )
            elif isinstance(node, ast.Import):
                for al in node.names:
                    target_fac = next((f for f in facades if al.name == f or al.name.startswith(f + ".")), "")
                    if target_fac and target_fac != own_fac and not own_fac.startswith(target_fac + "."):
                        check(
                            al.name == target_fac,
                            f"{rel_mod} imports private submodule {al.name} bypassing {target_fac}.__all__",
                        )


def _verify_ast_mutable_and_typevar_guards() -> None:
    for bad_snippet in (
        "X = None or {}\n",
        "if True:\n    HIDDEN = {}\n",
        "if True:\n    import pickle\n",
        "class Outer:\n    import subprocess\n",
        "class Outer:\n    class Inner:\n        BAD = []\n",
    ):
        parsed_bad = ast.parse(bad_snippet)
        caught_bad = False
        try:
            _audit_scoped_globals_classes_and_imports(parsed_bad.body, "synthetic.py", scope_kind="top", cls_owner=None)
        except AssertionError:
            caught_bad = True
        check(caught_bad, f"Gate 0 AST guard failed to catch violation: {bad_snippet!r}")

    spec_tv_idx = _ParsedModuleAstIndex()
    impl_tv_idx = _ParsedModuleAstIndex()
    _index_ast_statements(ast.parse("TMod = TypeVar('TMod', bound='object', covariant=True)\n").body, spec_tv_idx)
    _index_ast_statements(ast.parse("TMod = TypeVar('TMod')\n").body, impl_tv_idx)
    caught_tv = False
    try:
        _assert_spec_constants_parity("synthetic.md", spec_tv_idx, impl_tv_idx, {})
    except AssertionError:
        caught_tv = True
    check(caught_tv, "Gate 0 TypeVar parity guard failed to catch variance/bound drift")

    caught_cls_var = False
    try:
        _assert_dc_fields_parity(
            "synthetic:Cls",
            ast.parse("class Cls:\n    pass\n").body[0],
            ast.parse("class Cls:\n    id: str = ''\n").body[0],
            {},
            is_dc=False,
        )
    except AssertionError:
        caught_cls_var = True
    check(caught_cls_var, "Gate 0 ClassVar parity guard failed to catch missing public class annotations")

    caught_own_reexport = False
    try:
        _index_ast_statements(
            ast.parse("from core.surface.cli.parser import GlobalCliFlags\n").body,
            _ParsedModuleAstIndex(),
            own_pkg_prefix="core.surface.cli",
        )
    except AssertionError:
        caught_own_reexport = True
    check(caught_own_reexport, "Gate 0 own-submodule re-export guard failed to catch self-import")


def _verify_workspace_contribute_sync_guard() -> None:
    expected_subpkgs = (
        "foundation",
        "filesystem/fs",
        "filesystem/vfs",
        "filesystem/storage",
        "filesystem/space",
        "metadata/config",
        "metadata/contributes",
        "packaging/env",
        "packaging/installer",
        "execution/event",
        "execution/lifecycle",
        "execution/rpc",
        "execution/runtime",
        "execution/daemon",
        "surface/sdk",
        "surface/sdk/advanced",
        "surface/cli",
        "surface/bootstrap",
    )
    core_pkg = CORE_SRC_ROOT / "core"
    for subpkg in expected_subpkgs:
        init_file = core_pkg / subpkg / "__init__.py"
        check(init_file.is_file(), lambda sp=subpkg: f"Missing core subpackage __init__.py: {sp}")
    core_yscbignore = CORE_SRC_ROOT / ".yscbignore"
    check(core_yscbignore.is_file(), f"Missing standalone core .yscbignore at {core_yscbignore}")
    ignore_lines = [
        ln.strip()
        for ln in core_yscbignore.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    check("*.config.local.json" in ignore_lines, "core .yscbignore must exclude *.config.local.json")
    check(
        not any(ln.strip("/") == "env" for ln in ignore_lines),
        "Unanchored 'env' exclude forbidden in core .yscbignore",
    )
    decoded_space = foundation_pkg.DataclassCodec.decode(
        contributes_pkg.CoreSpaceContribution,
        {"entries": ["project://"], "exclude": ["project://env"]},
    )
    check(decoded_space.exclude == ("project://env",), "CoreSpaceContribution decode sanity check failed")
    fixture_contribute: dict[str, object] = {
        "spaces": {
            "workspace": {
                "description": "Isolated workspace exclude fixture with anchored top-level directories",
                "exclude": [
                    ".agents",
                    ".vscode",
                    ".idea",
                    "node_modules",
                    "project://build",
                    "project://dist",
                    "project://target",
                    "project://env",
                    "**/yscb.config.local.json",
                    "ys_codebase/release",
                    "ys_codebase/.build",
                    "ys_codebase/.cache",
                    "ys_codebase/.config.local",
                    "ys_codebase/.mirror",
                    "ys_codebase/.modules",
                    "ys_codebase/.snapshots",
                    "ys_codebase/.storage.local",
                    "ys_codebase/.temp",
                    "ys_codebase/.venv",
                ],
                "watch": True,
            },
            "gitignore": {
                "description": "Release artifacts and local config ignore rules",
                "entries": ["project://"],
                "include": [
                    "yscb.config.local.json",
                    "**/*.config.local.json",
                    "ys_codebase/release/**/*.zip",
                    "ys_codebase/release/yscb.py",
                    "ys_codebase/release/yscb.py.sha256",
                ],
                "watch": False,
            },
            "source": {
                "description": "Module source space",
                "entries": ["module.source://"],
                "presets": ["workspace", "!gitignore"],
                "exclude": ["tests"],
                "include": ["*.py"],
                "hash_policy": "adaptive",
                "watch": True,
            },
            "cloud": {
                "description": "Project mirror space",
                "entries": ["project://"],
                "presets": ["workspace", "!gitignore"],
                "exclude": ["*.zip"],
                "include": ["*"],
                "hash_policy": "adaptive",
                "watch": True,
            },
        }
    }
    with tempfile.TemporaryDirectory(prefix="yscb_gate0_ctb_") as tmp_s:
        tmp_proj = Path(tmp_s)
        tmp_ws = tmp_proj / "ys_codebase"
        mod_core_dst = tmp_ws / ".modules" / "core"
        mod_core_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(CORE_SRC_ROOT, mod_core_dst)
        proj_ctb_dst = tmp_ws / "config" / "core" / "contribute.json"
        proj_ctb_dst.parent.mkdir(parents=True, exist_ok=True)
        proj_ctb_dst.write_text(json.dumps(fixture_contribute, indent=2), encoding="utf-8")
        (tmp_ws / "config" / "core" / "config.project.json").write_text(
            json.dumps({"project_root": ".."}),
            encoding="utf-8",
        )
        nested_env_pkg = tmp_proj / "core_v2" / "source" / "core" / "core" / "packaging" / "env"
        nested_env_pkg.mkdir(parents=True, exist_ok=True)
        nested_env_init = nested_env_pkg / "__init__.py"
        nested_env_init.write_text('"""env subpackage"""\n', encoding="utf-8")
        top_env_dir = tmp_proj / "env"
        top_env_dir.mkdir(parents=True, exist_ok=True)
        top_env_file = top_env_dir / "scratch.py"
        top_env_file.write_text("x = 1\n", encoding="utf-8")

        ws_hp = foundation_pkg.HostPath(tmp_ws)
        raw_mf = json.loads((CORE_SRC_ROOT / "manifest.json").read_text(encoding="utf-8"))
        core_mf = config_pkg.ModuleManifest(
            id=foundation_pkg.ModuleId(str(raw_mf["id"])),
            version=foundation_pkg.SemVer4.parse(str(raw_mf["version"])),
            description=str(raw_mf.get("description", "core")),
        )
        agg = contributes_pkg.ContributesAggregator(
            yscb_root=ws_hp,
            manifests=(core_mf,),
            live_specs={foundation_pkg.ModuleId("core"): contributes_pkg.core_builtin_extension_points()},
        )
        reps = agg.validate_all(strict=True)
        bad_reps = [r for r in reps if not r.ok]
        check(not bad_reps, lambda: f"Isolated workspace contribute.json fixture failed strict validation: {bad_reps}")
        merged_core = agg.aggregate(foundation_pkg.ModuleId("core"), strict=True)
        parsed_spaces = contributes_pkg.extract_parsed_space_contributions(merged_core)
        space_ids = {str(sp.space_id) for sp in parsed_spaces}
        check("project/source" in space_ids, lambda: f"Expected project/source in parsed spaces, got {sorted(space_ids)}")
        check("project/cloud" in space_ids, lambda: f"Expected project/cloud in parsed spaces, got {sorted(space_ids)}")
        proj_hp = foundation_pkg.HostPath(tmp_proj)
        g0_specs = tuple(
            space_pkg.SpaceSpec(
                space_id=sp.space_id,
                description=sp.description,
                entries=sp.entries,
                presets=sp.presets,
                compose=sp.compose,
                include=sp.include,
                exclude=sp.exclude,
                hash_policy=space_pkg.HashPolicy(sp.hash_policy_name),
                watch=sp.watch,
            )
            for sp in parsed_spaces
        )
        g0_hub = vfs_pkg.VfsHub(
            vfs_pkg.UriMountTable(
                vfs_pkg.build_standard_mount_rules(
                    host_dir=proj_hp,
                    yscb_root=ws_hp,
                    project_root=proj_hp,
                )
            )
        )
        g0_kvfs = g0_hub.for_kernel()
        with storage_pkg.ModuleDatabase(g0_kvfs, "storage.local://core/space/state.db") as g0_db:
            g0_reg = space_pkg.SpaceRegistry(g0_kvfs, g0_db, static_specs=g0_specs)
            _, g0_groups = space_pkg.GitignoreMaterializer(g0_reg, g0_kvfs).render_managed_block()
            proj_gi_rules = set(g0_groups.get("project", ()))
            for exp_rel_rule in (
                "ys_codebase/release/**/*.zip",
                "ys_codebase/release/yscb.py",
                "ys_codebase/release/yscb.py.sha256",
            ):
                check(
                    exp_rel_rule in proj_gi_rules,
                    lambda r=exp_rel_rule: f"Expected {r!r} materialized in # [project] gitignore group, got {sorted(proj_gi_rules)}",
                )
            nested_explain = g0_reg.match_path("project/cloud", foundation_pkg.HostPath(nested_env_init))
            top_explain = g0_reg.match_path("project/cloud", foundation_pkg.HostPath(top_env_file))
            check(
                nested_explain.matched is True,
                lambda: f"Anchored project://env must NOT exclude nested packaging/env: {nested_explain}",
            )
            check(
                top_explain.matched is False,
                lambda: f"Anchored project://env MUST exclude top-level env/: {top_explain}",
            )
            cloud_rels = {str(entry.rel_path) for entry in g0_reg.iter_files("project/cloud")}
            check(
                "core_v2/source/core/core/packaging/env/__init__.py" in cloud_rels and "env/scratch.py" not in cloud_rels,
                lambda: f"Unexpected anchored env filtering in project/cloud iter_files: {sorted(cloud_rels)}",
            )


def _verify_zero_syntax_warnings(py_files: Sequence[Path]) -> None:
    targets: list[Path] = list(py_files)
    launcher_path = CORE_V2_ROOT / "yscb.py"
    check(launcher_path.is_file(), f"Missing Core 2.0 launcher for SyntaxWarning audit: {launcher_path}")
    targets.append(launcher_path)
    violations: list[str] = []
    for py_f in targets:
        src = py_f.read_text(encoding="utf-8")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", SyntaxWarning)
            compile(src, str(py_f), "exec")
        for rec in caught:
            if issubclass(rec.category, SyntaxWarning):
                violations.append(f"{py_f.name}:{rec.lineno}: {rec.message}")
    check(not violations, lambda: f"SyntaxWarning violations detected during compilation: {violations}")


def verify_gate0_ast_architecture(include_runner: bool = True) -> None:
    core_pkg = CORE_SRC_ROOT / "core"
    forbidden_by_prefix: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("core.foundation", ("core.filesystem", "core.metadata", "core.packaging", "core.execution", "core.surface")),
        ("core.filesystem", ("core.metadata", "core.packaging", "core.execution", "core.surface")),
        ("core.filesystem.fs", ("core.filesystem.vfs", "core.filesystem.storage", "core.filesystem.space")),
        ("core.filesystem.vfs", ("core.filesystem.storage", "core.filesystem.space")),
        ("core.filesystem.storage", ("core.filesystem.space",)),
        ("core.metadata", ("core.filesystem.vfs", "core.filesystem.storage", "core.filesystem.space", "core.packaging", "core.execution", "core.surface")),
        ("core.metadata.config", ("core.metadata.contributes",)),
        ("core.packaging", ("core.filesystem.storage", "core.filesystem.space", "core.execution", "core.surface")),
        ("core.packaging.env", ("core.metadata.contributes", "core.packaging.installer")),
        ("core.execution.event", ("core.filesystem", "core.foundation.observability", "core.foundation.proc", "core.execution.lifecycle", "core.execution.rpc", "core.execution.runtime", "core.execution.daemon", "core.surface")),
        ("core.execution.rpc", ("core.foundation.codec", "core.execution.event", "core.execution.lifecycle", "core.execution.runtime", "core.execution.daemon", "core.surface")),
        ("core.execution.lifecycle", ("core.execution.rpc", "core.execution.runtime", "core.execution.daemon", "core.surface")),
        ("core.execution.runtime", ("core.execution.daemon", "core.packaging", "core.surface")),
        ("core.execution.daemon", ("core.metadata", "core.packaging", "core.execution.event", "core.surface", "core.execution.runtime.contracts", "core.execution.runtime.coordinator", "core.execution.runtime.dispatcher", "core.execution.runtime.gates", "core.execution.runtime.module_slot", "core.execution.runtime.route_index", "core.execution.runtime.services", "core.execution.runtime.step_host", "core.execution.runtime.turn_session", "core.execution.runtime.wire", "core.execution.runtime.worker_entry", "core.execution.runtime.worker_pool")),
        ("core.surface.sdk", ("core.execution.daemon", "core.packaging", "core.filesystem.fs", "core.surface.cli", "core.surface.bootstrap")),
        ("core.surface.cli", ("core.execution.daemon", "core.surface.bootstrap")),
    )
    py_files = sorted(core_pkg.rglob("*.py"))
    check(len(py_files) >= 27)
    walked_mod_names = [mod_name for _, mod_name, _ in pkgutil.walk_packages(core.__path__, core.__name__ + ".")]
    for py_f in py_files:
        rel_posix = py_f.relative_to(CORE_SRC_ROOT).as_posix()
        rel_mod = "core." + ".".join(py_f.relative_to(core_pkg).with_suffix("").parts)
        _audit_single_kernel_ast(py_f, rel_posix, rel_mod, forbidden_by_prefix)

    for mod_name in walked_mod_names:
        _verify_module_runtime_type_hints(mod_name)
    _verify_cross_package_public_exports(py_files)
    _verify_dag_guard_rejects_violations(forbidden_by_prefix)
    _verify_execution_living_specs_parity()
    _verify_workspace_contribute_sync_guard()
    _verify_zero_syntax_warnings(py_files)
    _verify_ast_mutable_and_typevar_guards()
    audit_self_test_ast(include_runner=include_runner)


__all__ = (
    "audit_self_test_ast",
    "verify_gate0_ast_architecture",
)


import verify_execution_live as _verify_runner_mod


if __name__ == "__main__":
    verify_gate0_ast_architecture(include_runner=True)
