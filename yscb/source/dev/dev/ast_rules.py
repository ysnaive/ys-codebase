"""Dev 2.0 通用無特例 Python AST / symtable / tokenize 靜態規則引擎（純記憶體、零 I/O）。

職責邊界：針對單一 Python 原始檔執行 IMPORT 類跨模組匯入邊界、QUALITY 類語法與型別反模式、
ISOLATION 類隱式狀態與宿主隔離，以及 STRUCTURE 類測試基類檢查，對所有模組一視同仁，不寫死任何模組名稱豁免。
"""

from __future__ import annotations

import ast
import builtins
from dataclasses import dataclass
import inspect
import re
import symtable
import sys
import tokenize
from typing import Final, Mapping, Optional, Sequence
import warnings

from .models import CheckFinding

_TYPE_IGNORE_RE: Final[re.Pattern[str]] = re.compile(r"#\s*type\s*:\s*ignore\b")
_FSTRING_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"(?i)(?<![\w])(?:r?f|fr)['\"]")
_FORBIDDEN_DYNAMIC_CALLS: Final[frozenset[str]] = frozenset(
    {"eval", "exec", "__import__", "getattr", "setattr", "hasattr", "delattr", "vars", "dir"}
)
_FORBIDDEN_DYNAMIC_ATTRS: Final[frozenset[str]] = frozenset(
    {"getattr", "setattr", "hasattr", "delattr", "__dict__"}
)
_FORBIDDEN_CWD_OS_FUNCS: Final[frozenset[str]] = frozenset({"getcwd", "getcwdb", "chdir", "fchdir"})
_FORBIDDEN_ENVIRON_OS_NAMES: Final[frozenset[str]] = frozenset({"environ", "getenv", "putenv", "unsetenv"})
_FORBIDDEN_OS_DAEMON_FUNCS: Final[frozenset[str]] = frozenset({"_exit", "system", "popen", "rename"})
_FORBIDDEN_HOST_PATH_CLASSES: Final[frozenset[str]] = frozenset({"Path", "PosixPath", "WindowsPath"})
_FORBIDDEN_THREAD_LOCKS: Final[frozenset[str]] = frozenset({"Lock", "RLock"})
_FORBIDDEN_THREAD_SPAWNERS: Final[frozenset[str]] = frozenset({"Thread", "Timer"})
_FORBIDDEN_CACHE_NAMES: Final[frozenset[str]] = frozenset({"lru_cache", "cache"})
_SYS_PATH_MUTATORS: Final[frozenset[str]] = frozenset({"append", "insert", "extend", "pop", "remove", "clear", "sort", "reverse"})
_COMP_SCOPE_NAMES: Final[frozenset[str]] = frozenset({"listcomp", "setcomp", "dictcomp", "genexpr"})
_MUTABLE_DEFAULT_CTORS: Final[frozenset[str]] = frozenset({"list", "dict", "set", "bytearray"})
_STDLIB_TOP_NAMES: Final[frozenset[str]] = frozenset(sys.stdlib_module_names) | frozenset(
    {"__future__", "annotationlib"}
)
_BUILTIN_SYMBOL_NAMES: Final[frozenset[str]] = frozenset(
    k for k, _ in inspect.getmembers_static(builtins)
) | frozenset(
    {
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
)


@dataclass(frozen=True, slots=True)
class SourceAuditContext:
    """單檔檢查所需之模組邊界上下文（無任何模組特判狀態）。"""

    module_id: str
    rel_posix: str
    declared_dep_pkgs: frozenset[str]
    is_tier0: bool
    own_top_names: frozenset[str]
    sibling_pkg_names: frozenset[str]
    declared_pip_pkgs: frozenset[str] = frozenset()


def may_contain_fstring_backslash(raw_text: str) -> bool:
    """快速字面預篩：檔案是否可能含帶反斜線之 f-string（零假陰性）。"""
    return "\\" in raw_text and "{" in raw_text and _FSTRING_PREFIX_RE.search(raw_text) is not None


def _collect_syntax_warnings(caught: Sequence[warnings.WarningMessage], findings: list[CheckFinding]) -> None:
    seen_warns: set[tuple[int, str]] = set()
    for rec in caught:
        if issubclass(rec.category, SyntaxWarning):
            msg_str = str(rec.message)
            key = (rec.lineno, msg_str)
            if key not in seen_warns:
                seen_warns.add(key)
                findings.append(
                    CheckFinding(
                        rule_id="SYNTAX_ERROR",
                        category="QUALITY",
                        message=f"SyntaxWarning: {msg_str}",
                        line=rec.lineno,
                    )
                )


def check_file_syntax_only(raw_text: str, rel_posix: str) -> list[CheckFinding]:
    """僅以純記憶體 compile 檢查語法錯誤與 SyntaxWarning（供無須 AST 之測試檔略過 ast.parse）。"""
    findings: list[CheckFinding] = []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", SyntaxWarning)
        try:
            compile(raw_text, rel_posix, "exec")
        except SyntaxError as exc:
            fstr_hits = _scan_py311_fstring_backslashes_text(raw_text)
            if fstr_hits:
                return fstr_hits
            findings.append(
                CheckFinding(
                    rule_id="SYNTAX_ERROR",
                    category="QUALITY",
                    message=f"SyntaxError: {exc.msg}",
                    line=exc.lineno or 0,
                )
            )
            return findings
    _collect_syntax_warnings(caught, findings)
    return findings


def check_file_syntax(raw_text: str, rel_posix: str) -> tuple[Optional[ast.Module], list[CheckFinding]]:
    """執行 ast.parse 與純記憶體 compile 檢查，攔截語法錯誤與 SyntaxWarning。"""
    findings: list[CheckFinding] = []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", SyntaxWarning)
        try:
            tree = ast.parse(raw_text, filename=rel_posix)
            compile(tree, rel_posix, "exec")
        except SyntaxError as exc:
            fstr_hits = _scan_py311_fstring_backslashes_text(raw_text)
            if fstr_hits:
                return (None, fstr_hits)
            findings.append(
                CheckFinding(
                    rule_id="SYNTAX_ERROR",
                    category="QUALITY",
                    message=f"SyntaxError: {exc.msg}",
                    line=exc.lineno or 0,
                )
            )
            return (None, findings)
    _collect_syntax_warnings(caught, findings)
    return (tree, findings)


def _check_type_ignore_comments(raw_text: str, findings: list[CheckFinding]) -> None:
    """透過 tokenize 僅掃描註解 token，攔截 # type: ignore 抑制註解。"""
    if _TYPE_IGNORE_RE.search(raw_text) is None:
        return
    lines = raw_text.encode("utf-8").splitlines(keepends=True)
    it = iter(lines)
    try:
        for tok in tokenize.tokenize(lambda: next(it, b"")):
            if tok.type == tokenize.COMMENT and _TYPE_IGNORE_RE.search(tok.string):
                findings.append(
                    CheckFinding(
                        rule_id="FORBIDDEN_TYPE_IGNORE",
                        category="QUALITY",
                        message="Static type-ignore suppression comment is forbidden.",
                        line=tok.start[0],
                    )
                )
    except tokenize.TokenError:
        return


def _collect_descendant_free_names(table: symtable.SymbolTable) -> set[str]:
    names: set[str] = set()
    for ch in table.get_children():
        for sym in ch.get_symbols():
            if sym.is_free() or sym.is_referenced():
                names.add(sym.get_name())
        names.update(_collect_descendant_free_names(ch))
    return names


def _collect_fn_comprehension_loads(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    loads: set[str] = set()
    stack: list[ast.AST] = list(fn_node.body)
    while stack:
        cur = stack.pop()
        ctype = type(cur)
        if ctype in (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda):
            continue
        if ctype in (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp):
            for sub in ast.walk(cur):
                if type(sub) is ast.Name and type(sub.ctx) is ast.Load:
                    loads.add(sub.id)
            continue
        stack.extend(ast.iter_child_nodes(cur))
    return loads


def _check_symtable(
    raw_text: str,
    tree: ast.Module,
    rel_posix: str,
    findings: list[CheckFinding],
    all_nodes: Optional[tuple[ast.AST, ...]] = None,
) -> None:
    """檢查未定義符號與函式內未使用局部變數（排除 _ 前綴與 comprehension 隱式 .0）。"""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            root_table = symtable.symtable(raw_text, rel_posix, "exec")
    except SyntaxError:
        return
    fn_by_lineno: Optional[dict[int, list[ast.FunctionDef | ast.AsyncFunctionDef]]] = None
    comp_loads_cache: dict[int, set[str]] = {}

    def _get_comp_loads_for_line(lineno: int) -> set[str]:
        nonlocal fn_by_lineno
        cached = comp_loads_cache.get(lineno)
        if cached is not None:
            return cached
        if fn_by_lineno is None:
            fn_by_lineno = {}
            nodes_iter = all_nodes if all_nodes is not None else ast.walk(tree)
            for nd in nodes_iter:
                if type(nd) in (ast.FunctionDef, ast.AsyncFunctionDef):
                    fn_by_lineno.setdefault(nd.lineno, []).append(nd)
        loads: set[str] = set()
        for fn_nd in fn_by_lineno.get(lineno, ()):
            loads.update(_collect_fn_comprehension_loads(fn_nd))
        comp_loads_cache[lineno] = loads
        return loads

    def _walk(table: symtable.SymbolTable, enclosing_chain: tuple[set[str], ...]) -> None:
        syms = table.get_symbols()
        defined: set[str] = set()
        table_type = table.get_type()
        fn_check_unused = table_type == "function" and table.get_name() not in _COMP_SCOPE_NAMES
        desc_used: Optional[set[str]] = None
        for sym in syms:
            name = sym.get_name()
            is_assigned = sym.is_assigned()
            is_imported = sym.is_imported()
            is_param = sym.is_parameter()
            is_ns = sym.is_namespace()
            if is_assigned or is_imported or is_param or is_ns:
                defined.add(name)
                if (
                    fn_check_unused
                    and is_assigned
                    and not (is_param or is_imported or is_ns)
                    and sym.is_local()
                    and not sym.is_referenced()
                    and not name.startswith("_")
                    and not name.startswith(".")
                ):
                    if desc_used is None:
                        desc_used = _collect_descendant_free_names(table) | _get_comp_loads_for_line(
                            table.get_lineno()
                        )
                    if name not in desc_used:
                        findings.append(
                            CheckFinding(
                                rule_id="SYMTABLE_UNUSED_LOCAL",
                                category="QUALITY",
                                message=f"Unused local variable '{name}' in '{table.get_name()}'.",
                                line=table.get_lineno(),
                            )
                        )
            elif sym.is_referenced():
                if name not in _BUILTIN_SYMBOL_NAMES and not any(name in sc for sc in enclosing_chain):
                    findings.append(
                        CheckFinding(
                            rule_id="SYMTABLE_UNDEFINED",
                            category="QUALITY",
                            message=f"Undefined symbol '{name}'.",
                            line=table.get_lineno(),
                        )
                    )
        child_enc = (
            enclosing_chain
            if table_type == "class"
            else ((*enclosing_chain, defined) if defined else enclosing_chain)
        )
        ann_child_enc = (*enclosing_chain, defined) if defined else enclosing_chain
        for child in table.get_children():
            _walk(child, ann_child_enc if (table_type == "class" and child.get_type() == "annotation") else child_enc)

    _walk(root_table, ())


def _extract_names_from_type_expr(expr: Optional[ast.AST], used: set[str]) -> None:
    if expr is None:
        return
    if isinstance(expr, ast.Constant):
        if isinstance(expr.value, str):
            val = expr.value
            if val.isidentifier():
                used.add(val)
                return
            if not val or "\n" in val or "://" in val:
                return
            try:
                parsed = ast.parse(val, mode="eval")
            except SyntaxError:
                return
            for inner in ast.walk(parsed):
                if isinstance(inner, ast.Name):
                    used.add(inner.id)
        return
    if isinstance(expr, ast.Name):
        return
    for sub in ast.walk(expr):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            val = sub.value
            if val.isidentifier():
                used.add(val)
                continue
            if not val or "\n" in val or "://" in val:
                continue
            try:
                parsed = ast.parse(val, mode="eval")
            except SyntaxError:
                continue
            for inner in ast.walk(parsed):
                if isinstance(inner, ast.Name):
                    used.add(inner.id)


def _collect_used_names(
    tree: ast.Module,
    all_nodes: Sequence[ast.AST],
    needed_names: Optional[Mapping[str, int]] = None,
) -> set[str]:
    used: set[str] = set()
    for node in all_nodes:
        if type(node) is ast.Name and type(node.ctx) is ast.Load:
            used.add(node.id)
    for stmt in tree.body:
        val_expr: Optional[ast.expr] = None
        if isinstance(stmt, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__all__" for t in stmt.targets):
            val_expr = stmt.value
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == "__all__":
            val_expr = stmt.value
        if isinstance(val_expr, (ast.Tuple, ast.List)):
            for elt in val_expr.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    used.add(elt.value)
    if needed_names is not None and all(nm in used for nm in needed_names):
        return used
    for node in all_nodes:
        nt = type(node)
        if nt is ast.AnnAssign:
            _extract_names_from_type_expr(node.annotation, used)
        elif nt is ast.FunctionDef or nt is ast.AsyncFunctionDef:
            _extract_names_from_type_expr(node.returns, used)
            for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                if arg.annotation is not None:
                    _extract_names_from_type_expr(arg.annotation, used)
            if node.args.vararg is not None and node.args.vararg.annotation is not None:
                _extract_names_from_type_expr(node.args.vararg.annotation, used)
            if node.args.kwarg is not None and node.args.kwarg.annotation is not None:
                _extract_names_from_type_expr(node.args.kwarg.annotation, used)
        elif nt is ast.Subscript:
            sl = node.slice
            st = type(sl)
            if st is ast.Constant:
                if type(sl.value) is str:
                    _extract_names_from_type_expr(sl, used)
            elif st in (ast.Tuple, ast.Subscript, ast.BinOp, ast.List):
                _extract_names_from_type_expr(sl, used)
    return used


def _check_top_imports_and_defs(
    tree: ast.Module,
    all_nodes: Sequence[ast.AST],
    rel_posix: str,
    findings: list[CheckFinding],
) -> None:
    """檢查重複或未使用之頂層匯入、同作用域重複函式定義與可變預設參數。"""
    seen_bound: dict[str, int] = {}
    seen_unaliased_imports: dict[str, set[str]] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for al in stmt.names:
                is_unaliased = al.asname is None
                nm = al.asname or al.name.split(".", 1)[0]
                if nm in seen_bound:
                    prev_names = seen_unaliased_imports.get(nm)
                    if is_unaliased and prev_names is not None and al.name not in prev_names:
                        prev_names.add(al.name)
                    else:
                        findings.append(
                            CheckFinding(
                                rule_id="UNUSED_OR_DUPLICATE_IMPORT",
                                category="QUALITY",
                                message=f"Duplicate top-level import '{al.name if is_unaliased else nm}'.",
                                line=stmt.lineno,
                            )
                        )
                else:
                    seen_bound[nm] = stmt.lineno
                    if is_unaliased:
                        seen_unaliased_imports[nm] = {al.name}
        elif isinstance(stmt, ast.ImportFrom) and stmt.module != "__future__":
            for al in stmt.names:
                if al.name == "*":
                    continue
                nm = al.asname or al.name
                if nm in seen_bound:
                    findings.append(
                        CheckFinding(
                            rule_id="UNUSED_OR_DUPLICATE_IMPORT",
                            category="QUALITY",
                            message=f"Duplicate top-level import '{nm}'.",
                            line=stmt.lineno,
                        )
                    )
                else:
                    seen_bound[nm] = stmt.lineno

    if not rel_posix.endswith("__init__.py") and seen_bound:
        used = _collect_used_names(tree, all_nodes, needed_names=seen_bound)
        for nm, lineno in seen_bound.items():
            if nm not in used:
                findings.append(
                    CheckFinding(
                        rule_id="UNUSED_OR_DUPLICATE_IMPORT",
                        category="QUALITY",
                        message=f"Unused top-level import '{nm}'.",
                        line=lineno,
                    )
                )

    for scope in all_nodes:
        if isinstance(scope, (ast.Module, ast.ClassDef)):
            seen_fns: set[str] = set()
            for ch in scope.body:
                if not isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                is_exempt = any(
                    (isinstance(d, ast.Name) and d.id == "overload")
                    or (isinstance(d, ast.Attribute) and d.attr in {"overload", "setter", "deleter"})
                    for d in ch.decorator_list
                )
                if is_exempt:
                    continue
                if ch.name in seen_fns:
                    findings.append(
                        CheckFinding(
                            rule_id="DUPLICATE_DEF",
                            category="QUALITY",
                            message=f"Duplicate function or method definition '{ch.name}'.",
                            line=ch.lineno,
                        )
                    )
                seen_fns.add(ch.name)
        if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dflt in (*scope.args.defaults, *scope.args.kw_defaults):
                if dflt is None:
                    continue
                is_mut_lit = isinstance(dflt, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp))
                is_mut_call = (
                    isinstance(dflt, ast.Call)
                    and isinstance(dflt.func, ast.Name)
                    and dflt.func.id in _MUTABLE_DEFAULT_CTORS
                )
                if is_mut_lit or is_mut_call:
                    findings.append(
                        CheckFinding(
                            rule_id="MUTABLE_DEFAULT_ARG",
                            category="QUALITY",
                            message=f"Mutable default argument on '{scope.name}'.",
                            line=scope.lineno,
                        )
                    )
                    break


def _is_sdk_file(rel_posix: str) -> bool:
    return rel_posix == "sdk.py" or rel_posix.startswith("sdk/")


def _check_sdk_import_purity(
    full_mod: str,
    imported_names: Sequence[str],
    lineno: int,
    ctx: SourceAuditContext,
    findings: list[CheckFinding],
) -> None:
    """驗證 sdk.py / sdk/*.py 僅允許匯入 stdlib、core.surface.sdk(.advanced) 與兄弟 yscb.<dep>.sdk。"""
    top = full_mod.split(".", 1)[0]
    if top in ctx.own_top_names:
        findings.append(
            CheckFinding(
                rule_id="SDK_PURITY_VIOLATION",
                category="IMPORT",
                message=f"SDK file cannot import own-package internal module '{full_mod}'.",
                line=lineno,
            )
        )
        return
    if top in _STDLIB_TOP_NAMES:
        return
    if top == "core":
        is_sdk_facade = full_mod in {"core.surface.sdk", "core.surface.sdk.advanced"} or (
            full_mod == "core.surface" and bool(imported_names) and all(nm == "sdk" for nm in imported_names)
        )
        if not is_sdk_facade:
            findings.append(
                CheckFinding(
                    rule_id="SDK_PURITY_VIOLATION",
                    category="IMPORT",
                    message=f"SDK file cannot import non-SDK core module '{full_mod}'.",
                    line=lineno,
                )
            )
        return
    if top == "yscb":
        own_mod_pkg = ctx.module_id.replace("-", "_")
        parts = full_mod.split(".")
        is_sibling_sdk = (
            len(parts) == 2 and bool(imported_names) and all(nm == "sdk" for nm in imported_names) and parts[1] != own_mod_pkg
        ) or (len(parts) >= 3 and parts[2] == "sdk" and parts[1] != own_mod_pkg)
        if not is_sibling_sdk:
            findings.append(
                CheckFinding(
                    rule_id="SDK_PURITY_VIOLATION",
                    category="IMPORT",
                    message=f"SDK file can only import sibling 'yscb.<dep>.sdk', got '{full_mod}'.",
                    line=lineno,
                )
            )
        return
    findings.append(
        CheckFinding(
            rule_id="SDK_PURITY_VIOLATION",
            category="IMPORT",
            message=f"SDK file cannot import '{full_mod}'; allow only stdlib, core.surface.sdk, or sibling yscb.<dep>.sdk.",
            line=lineno,
        )
    )


def _check_single_import_target(
    full_mod: str,
    imported_names: Sequence[str],
    lineno: int,
    ctx: SourceAuditContext,
    findings: list[CheckFinding],
) -> None:
    """檢驗單一絕對匯入目標之 IMPORT 類跨模組邊界規則（對所有模組一視同仁）。"""
    top = full_mod.split(".", 1)[0]
    if top in {"pickle", "_pickle"}:
        findings.append(
            CheckFinding(
                rule_id="FORBIDDEN_PICKLE_IMPORT",
                category="IMPORT",
                message=f"Forbidden pickle import '{full_mod}'.",
                line=lineno,
            )
        )
        return
    if top == "yscb":
        own_mod_pkg = ctx.module_id.replace("-", "_")
        parts = full_mod.split(".")
        if len(parts) == 2 and imported_names and all(nm == "sdk" for nm in imported_names):
            dep_pkg = parts[1]
            if dep_pkg != own_mod_pkg and dep_pkg not in ctx.declared_dep_pkgs:
                findings.append(
                    CheckFinding(
                        rule_id="INVALID_YSCB_SDK_IMPORT",
                        category="IMPORT",
                        message=f"Cross-module SDK import '{full_mod}.sdk' requires declaring '{dep_pkg}' in manifest dependencies/optional.",
                        line=lineno,
                    )
                )
            return
        if len(parts) < 3 or parts[2] != "sdk":
            findings.append(
                CheckFinding(
                    rule_id="INVALID_YSCB_SDK_IMPORT",
                    category="IMPORT",
                    message=f"Cross-module import '{full_mod}' must target 'yscb.<dep>.sdk'.",
                    line=lineno,
                )
            )
            return
        dep_pkg = parts[1]
        if dep_pkg != own_mod_pkg and dep_pkg not in ctx.declared_dep_pkgs:
            findings.append(
                CheckFinding(
                    rule_id="INVALID_YSCB_SDK_IMPORT",
                    category="IMPORT",
                    message=f"Cross-module SDK import '{full_mod}' requires declaring '{dep_pkg}' in manifest dependencies/optional.",
                    line=lineno,
                )
            )
        return
    if top in ctx.own_top_names:
        return
    if top == "core":
        is_sdk_facade = full_mod in {"core.surface.sdk", "core.surface.sdk.advanced"} or (
            full_mod == "core.surface" and bool(imported_names) and all(nm == "sdk" for nm in imported_names)
        )
        if not is_sdk_facade:
            findings.append(
                CheckFinding(
                    rule_id="FORBIDDEN_CORE_IMPORT",
                    category="IMPORT",
                    message=f"Internal core import '{full_mod}' is forbidden; use 'core.surface.sdk' or 'core.surface.sdk.advanced'.",
                    line=lineno,
                )
            )
        return
    if top in _STDLIB_TOP_NAMES:
        return
    if top in ctx.sibling_pkg_names:
        findings.append(
            CheckFinding(
                rule_id="CROSS_MODULE_SOURCE_IMPORT",
                category="IMPORT",
                message=f"Direct cross-module import '{full_mod}' is forbidden; use 'yscb.<dep>.sdk' or ctx.call().",
                line=lineno,
            )
        )
        return
    if ctx.is_tier0:
        findings.append(
            CheckFinding(
                rule_id="UNDECLARED_THIRD_PARTY_IMPORT",
                category="IMPORT",
                message=f"Tier 0 module cannot import undeclared third-party package '{full_mod}'.",
                line=lineno,
            )
        )
    elif top not in ctx.declared_pip_pkgs and top.lower() not in ctx.declared_pip_pkgs:
        findings.append(
            CheckFinding(
                rule_id="UNDECLARED_THIRD_PARTY_IMPORT",
                category="IMPORT",
                message=f"Tier 1 module cannot import undeclared third-party package '{full_mod}'; declare it in manifest.json pip_dependencies.",
                line=lineno,
            )
        )


def _is_sys_path_expr(expr: ast.AST, sys_aliases: set[str], sys_path_aliases: set[str]) -> bool:
    if isinstance(expr, ast.Name) and expr.id in sys_path_aliases:
        return True
    return (
        isinstance(expr, ast.Attribute)
        and isinstance(expr.value, ast.Name)
        and expr.value.id in sys_aliases
        and expr.attr == "path"
    )


def _is_sys_path_target(tgt: ast.AST, sys_aliases: set[str], sys_path_aliases: set[str]) -> bool:
    if _is_sys_path_expr(tgt, sys_aliases, sys_path_aliases):
        return True
    if isinstance(tgt, ast.Subscript) and _is_sys_path_expr(tgt.value, sys_aliases, sys_path_aliases):
        return True
    return False


def _is_os_path_expr(expr: ast.AST, os_aliases: set[str], os_path_aliases: set[str]) -> bool:
    if isinstance(expr, ast.Name) and expr.id in os_path_aliases:
        return True
    return (
        isinstance(expr, ast.Attribute)
        and expr.attr == "path"
        and isinstance(expr.value, ast.Name)
        and expr.value.id in os_aliases
    )


def _is_host_path_cls_expr(expr: ast.AST, pathlib_aliases: set[str], host_path_cls_aliases: set[str]) -> bool:
    if isinstance(expr, ast.Name) and expr.id in host_path_cls_aliases:
        return True
    return (
        isinstance(expr, ast.Attribute)
        and expr.attr in _FORBIDDEN_HOST_PATH_CLASSES
        and isinstance(expr.value, ast.Name)
        and expr.value.id in pathlib_aliases
    )


def _is_host_path_cwd_receiver(expr: ast.AST, pathlib_aliases: set[str], host_path_cls_aliases: set[str]) -> bool:
    if _is_host_path_cls_expr(expr, pathlib_aliases, host_path_cls_aliases):
        return True
    return isinstance(expr, ast.Call) and _is_host_path_cls_expr(expr.func, pathlib_aliases, host_path_cls_aliases)


_AUDIT_NODE_TYPES: Final[frozenset[type[ast.AST]]] = frozenset(
    {
        ast.Import,
        ast.ImportFrom,
        ast.Name,
        ast.Assert,
        ast.Attribute,
        ast.Call,
        ast.Assign,
        ast.AugAssign,
        ast.Delete,
        ast.ExceptHandler,
        ast.Global,
        ast.FunctionDef,
        ast.AsyncFunctionDef,
    }
)


_HAS_TYPE_PARAMS: Final[bool] = sys.version_info >= (3, 12)
_COLLECTED_NODE_TYPES: Final[frozenset[type[ast.AST]]] = _AUDIT_NODE_TYPES | frozenset(
    {ast.Module, ast.ClassDef, ast.AnnAssign, ast.Subscript, ast.FormattedValue}
)
_LEAF_AST_TYPES: Final[frozenset[type[ast.AST]]] = frozenset(
    {ast.Name, ast.Constant, ast.Import, ast.ImportFrom, ast.Pass, ast.Break, ast.Continue, ast.Global, ast.Nonlocal}
)


def _push_arguments_children(args: ast.arguments, stack: list[ast.AST]) -> None:
    for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
        if arg.annotation is not None:
            stack.append(arg.annotation)
    if args.vararg is not None and args.vararg.annotation is not None:
        stack.append(args.vararg.annotation)
    if args.kwarg is not None and args.kwarg.annotation is not None:
        stack.append(args.kwarg.annotation)
    stack.extend(args.defaults)
    for kd in args.kw_defaults:
        if kd is not None:
            stack.append(kd)


def _collect_audit_nodes_fast(tree: ast.Module) -> list[ast.AST]:
    """Iterative direct-attribute AST traversal collecting all audit-relevant nodes without iter_fields/getattr."""
    out: list[ast.AST] = []
    stack: list[ast.AST] = [tree]
    collected_types = _COLLECTED_NODE_TYPES
    leaf_types = _LEAF_AST_TYPES
    while stack:
        node = stack.pop()
        nt = type(node)
        if nt in collected_types:
            out.append(node)
        if nt in leaf_types:
            continue
        if nt is ast.Attribute:
            stack.append(node.value)
        elif nt is ast.Call:
            stack.append(node.func)
            stack.extend(node.args)
            for kw in node.keywords:
                stack.append(kw.value)
        elif nt is ast.Subscript:
            stack.append(node.value)
            stack.append(node.slice)
        elif nt is ast.Tuple or nt is ast.List or nt is ast.Set:
            stack.extend(node.elts)
        elif nt is ast.BinOp:
            stack.append(node.left)
            stack.append(node.right)
        elif nt is ast.Compare:
            stack.append(node.left)
            stack.extend(node.comparators)
        elif nt is ast.Assign:
            stack.extend(node.targets)
            stack.append(node.value)
        elif nt is ast.Expr or nt is ast.Starred or nt is ast.Await or nt is ast.YieldFrom:
            stack.append(node.value)
        elif nt is ast.Return or nt is ast.Yield:
            if node.value is not None:
                stack.append(node.value)
        elif nt is ast.UnaryOp:
            stack.append(node.operand)
        elif nt is ast.BoolOp or nt is ast.JoinedStr:
            stack.extend(node.values)
        elif nt is ast.FormattedValue:
            stack.append(node.value)
            if node.format_spec is not None:
                stack.append(node.format_spec)
        elif nt is ast.If or nt is ast.While:
            stack.append(node.test)
            stack.extend(node.body)
            stack.extend(node.orelse)
        elif nt is ast.IfExp:
            stack.append(node.test)
            stack.append(node.body)
            stack.append(node.orelse)
        elif nt is ast.Dict:
            for k in node.keys:
                if k is not None:
                    stack.append(k)
            stack.extend(node.values)
        elif nt is ast.AnnAssign:
            stack.append(node.target)
            stack.append(node.annotation)
            if node.value is not None:
                stack.append(node.value)
        elif nt is ast.AugAssign or nt is ast.NamedExpr:
            stack.append(node.target)
            stack.append(node.value)
        elif nt is ast.FunctionDef or nt is ast.AsyncFunctionDef:
            stack.extend(node.decorator_list)
            _push_arguments_children(node.args, stack)
            if node.returns is not None:
                stack.append(node.returns)
            stack.extend(node.body)
            if _HAS_TYPE_PARAMS and node.type_params:
                stack.extend(node.type_params)
        elif nt is ast.For or nt is ast.AsyncFor:
            stack.append(node.target)
            stack.append(node.iter)
            stack.extend(node.body)
            stack.extend(node.orelse)
        elif nt is ast.With or nt is ast.AsyncWith:
            for item in node.items:
                stack.append(item.context_expr)
                if item.optional_vars is not None:
                    stack.append(item.optional_vars)
            stack.extend(node.body)
        elif nt is ast.Try:
            stack.extend(node.body)
            stack.extend(node.handlers)
            stack.extend(node.orelse)
            stack.extend(node.finalbody)
        elif nt is ast.ExceptHandler:
            if node.type is not None:
                stack.append(node.type)
            stack.extend(node.body)
        elif nt is ast.ClassDef:
            stack.extend(node.decorator_list)
            stack.extend(node.bases)
            for kw in node.keywords:
                stack.append(kw.value)
            stack.extend(node.body)
            if _HAS_TYPE_PARAMS and node.type_params:
                stack.extend(node.type_params)
        elif nt is ast.Module:
            stack.extend(node.body)
        elif nt is ast.ListComp or nt is ast.SetComp or nt is ast.GeneratorExp:
            stack.append(node.elt)
            for g in node.generators:
                stack.append(g.target)
                stack.append(g.iter)
                stack.extend(g.ifs)
        elif nt is ast.DictComp:
            stack.append(node.key)
            stack.append(node.value)
            for g in node.generators:
                stack.append(g.target)
                stack.append(g.iter)
                stack.extend(g.ifs)
        elif nt is ast.Slice:
            if node.lower is not None:
                stack.append(node.lower)
            if node.upper is not None:
                stack.append(node.upper)
            if node.step is not None:
                stack.append(node.step)
        elif nt is ast.Lambda:
            _push_arguments_children(node.args, stack)
            stack.append(node.body)
        elif nt is ast.Raise:
            if node.exc is not None:
                stack.append(node.exc)
            if node.cause is not None:
                stack.append(node.cause)
        elif nt is ast.Assert:
            stack.append(node.test)
            if node.msg is not None:
                stack.append(node.msg)
        elif nt is ast.Delete:
            stack.extend(node.targets)
        else:
            stack.extend(ast.iter_child_nodes(node))
    return out


def audit_python_source(raw_text: str, tree: ast.Module, ctx: SourceAuditContext) -> list[CheckFinding]:
    """針對單一業務 Python 檔執行 B/C/D 類完整靜態規則檢查，回傳原始違規清單。"""
    findings: list[CheckFinding] = []
    _check_type_ignore_comments(raw_text, findings)
    all_nodes = _collect_audit_nodes_fast(tree)
    findings.extend(check_py311_fstring_compat(raw_text, tree, all_nodes=all_nodes))
    _check_symtable(raw_text, tree, ctx.rel_posix, findings, all_nodes=all_nodes)
    _check_top_imports_and_defs(tree, all_nodes, ctx.rel_posix, findings)

    os_aliases: set[str] = {"os"}
    os_path_aliases: set[str] = {"posixpath", "ntpath"}
    sys_aliases: set[str] = {"sys"}
    sys_path_aliases: set[str] = set()
    sys_stdout_aliases: set[str] = set()
    pathlib_aliases: set[str] = {"pathlib"}
    host_path_cls_aliases: set[str] = set()
    threading_aliases: set[str] = {"threading"}
    concurrent_aliases: set[str] = {"concurrent"}
    signal_aliases: set[str] = {"signal"}
    importlib_aliases: set[str] = {"importlib"}
    builtins_aliases: set[str] = {"builtins"}
    io_aliases: set[str] = {"io"}
    functools_aliases: set[str] = {"functools"}
    is_sdk = _is_sdk_file(ctx.rel_posix)

    audited_nodes: list[ast.AST] = []
    for node in all_nodes:
        ntype = type(node)
        if ntype not in _AUDIT_NODE_TYPES:
            continue
        audited_nodes.append(node)
        if ntype is ast.Import:
            for al in node.names:
                bound = al.asname or al.name.split(".", 1)[0]
                if al.name == "os":
                    os_aliases.add(bound)
                elif al.name == "os.path":
                    if al.asname is not None:
                        os_path_aliases.add(al.asname)
                    else:
                        os_aliases.add("os")
                elif al.name in {"posixpath", "ntpath"}:
                    os_path_aliases.add(al.asname or al.name)
                elif al.name == "sys":
                    sys_aliases.add(bound)
                elif al.name == "pathlib":
                    pathlib_aliases.add(bound)
                elif al.name == "threading":
                    threading_aliases.add(bound)
                elif al.name == "concurrent":
                    concurrent_aliases.add(bound)
                elif al.name == "signal":
                    signal_aliases.add(bound)
                elif al.name == "importlib":
                    importlib_aliases.add(bound)
                elif al.name == "builtins":
                    builtins_aliases.add(bound)
                elif al.name == "io":
                    io_aliases.add(bound)
                elif al.name == "functools":
                    functools_aliases.add(bound)
        elif ntype is ast.ImportFrom and node.level == 0:
            if node.module == "sys":
                for al in node.names:
                    if al.name == "path":
                        sys_path_aliases.add(al.asname or "path")
                    elif al.name == "stdout":
                        sys_stdout_aliases.add(al.asname or "stdout")
            elif node.module == "os":
                for al in node.names:
                    if al.name == "path":
                        os_path_aliases.add(al.asname or "path")
            elif node.module == "pathlib":
                for al in node.names:
                    if al.name in _FORBIDDEN_HOST_PATH_CLASSES:
                        host_path_cls_aliases.add(al.asname or al.name)
                    elif al.name == "*":
                        host_path_cls_aliases.update(_FORBIDDEN_HOST_PATH_CLASSES)

    builtins_or_io_aliases = builtins_aliases | io_aliases
    for node in audited_nodes:
        ntype = type(node)
        if ntype is ast.Name:
            if node.id == "Any":
                findings.append(CheckFinding("FORBIDDEN_ANY", "QUALITY", "Type erasure 'Any' is forbidden.", node.lineno))
            continue
        if ntype is ast.Import:
            for al in node.names:
                if is_sdk:
                    _check_sdk_import_purity(al.name, (), node.lineno, ctx, findings)
                _check_single_import_target(al.name, (), node.lineno, ctx, findings)
                if al.name in {"os.path", "posixpath", "ntpath"}:
                    findings.append(CheckFinding("FORBIDDEN_OS_PATH", "ISOLATION", f"Direct '{al.name}' import is forbidden; use ScopedVfs or PurePosixPath.", node.lineno))
                elif al.name == "subprocess" or al.name.startswith("subprocess."):
                    findings.append(CheckFinding("FORBIDDEN_SUBPROCESS", "ISOLATION", "Direct 'subprocess' import is forbidden; use ctx.run_process().", node.lineno))
                elif al.name == "multiprocessing" or al.name.startswith("multiprocessing."):
                    findings.append(CheckFinding("FORBIDDEN_UNMANAGED_THREAD", "ISOLATION", f"Direct '{al.name}' import is forbidden in business modules.", node.lineno))
                elif al.name == "concurrent.futures" or al.name.startswith("concurrent.futures."):
                    findings.append(CheckFinding("FORBIDDEN_UNMANAGED_THREAD", "ISOLATION", f"Direct '{al.name}' import is forbidden in business modules.", node.lineno))
        elif isinstance(node, ast.ImportFrom) and node.level > 0:
            if is_sdk:
                findings.append(CheckFinding("SDK_PURITY_VIOLATION", "IMPORT", "Relative import is forbidden in pure SDK facade.", node.lineno))
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imp_names = tuple(al.name for al in node.names)
            if is_sdk:
                _check_sdk_import_purity(node.module, imp_names, node.lineno, ctx, findings)
            _check_single_import_target(node.module, imp_names, node.lineno, ctx, findings)
            if node.module in {"os.path", "posixpath", "ntpath"}:
                findings.append(CheckFinding("FORBIDDEN_OS_PATH", "ISOLATION", f"Direct import from '{node.module}' is forbidden; use ScopedVfs or PurePosixPath.", node.lineno))
                if "abspath" in imp_names:
                    findings.append(CheckFinding("FORBIDDEN_IMPLICIT_CWD", "ISOLATION", "Importing 'abspath' relies on implicit process cwd.", node.lineno))
            elif node.module == "subprocess" or node.module.startswith("subprocess."):
                findings.append(CheckFinding("FORBIDDEN_SUBPROCESS", "ISOLATION", "Direct 'subprocess' import is forbidden; use ctx.run_process().", node.lineno))
            elif node.module == "multiprocessing" or node.module.startswith("multiprocessing."):
                findings.append(CheckFinding("FORBIDDEN_UNMANAGED_THREAD", "ISOLATION", f"Importing from '{node.module}' is forbidden in business modules.", node.lineno))
            elif node.module == "concurrent.futures" or node.module.startswith("concurrent.futures."):
                findings.append(CheckFinding("FORBIDDEN_UNMANAGED_THREAD", "ISOLATION", f"Importing from '{node.module}' is forbidden in business modules.", node.lineno))
            elif node.module == "concurrent" and "futures" in imp_names:
                findings.append(CheckFinding("FORBIDDEN_UNMANAGED_THREAD", "ISOLATION", "Importing 'concurrent.futures' is forbidden in business modules.", node.lineno))
            elif node.module == "os":
                for nm in imp_names:
                    if nm == "path":
                        findings.append(CheckFinding("FORBIDDEN_OS_PATH", "ISOLATION", "Importing 'os.path' is forbidden; use ScopedVfs or PurePosixPath.", node.lineno))
                    elif nm in _FORBIDDEN_CWD_OS_FUNCS:
                        findings.append(CheckFinding("FORBIDDEN_IMPLICIT_CWD", "ISOLATION", f"Importing 'os.{nm}' relies on or mutates process cwd.", node.lineno))
                    elif nm in _FORBIDDEN_ENVIRON_OS_NAMES:
                        findings.append(CheckFinding("FORBIDDEN_OS_ENVIRON", "ISOLATION", f"Direct 'os.{nm}' access is forbidden; use ctx.caller_env.", node.lineno))
                    elif nm in _FORBIDDEN_OS_DAEMON_FUNCS:
                        findings.append(CheckFinding("FORBIDDEN_DAEMON_KILLER", "ISOLATION", f"Importing 'os.{nm}' is forbidden in daemon-safe modules.", node.lineno))
            elif node.module == "sys":
                for nm in imp_names:
                    if nm in {"exit", "stdin"}:
                        findings.append(CheckFinding("FORBIDDEN_DAEMON_KILLER", "ISOLATION", f"Importing 'sys.{nm}' is forbidden in daemon-safe modules.", node.lineno))
            elif node.module == "signal":
                if "signal" in imp_names:
                    findings.append(CheckFinding("FORBIDDEN_DAEMON_KILLER", "ISOLATION", "Importing 'signal.signal' is forbidden in daemon-safe modules.", node.lineno))
            elif node.module == "importlib":
                if "reload" in imp_names:
                    findings.append(CheckFinding("FORBIDDEN_DAEMON_KILLER", "ISOLATION", "Importing 'importlib.reload' is forbidden in daemon-safe modules.", node.lineno))
            elif node.module == "pathlib":
                for nm in imp_names:
                    if nm in _FORBIDDEN_HOST_PATH_CLASSES:
                        findings.append(CheckFinding("FORBIDDEN_HOST_PATHLIB", "ISOLATION", f"Host filesystem class 'pathlib.{nm}' is forbidden; use ScopedVfs or PurePosixPath.", node.lineno))
            elif node.module == "threading":
                for nm in imp_names:
                    if nm in _FORBIDDEN_THREAD_LOCKS:
                        findings.append(CheckFinding("FORBIDDEN_THREADING_LOCK", "ISOLATION", f"Raw 'threading.{nm}' is forbidden in standard modules.", node.lineno))
                    elif nm in _FORBIDDEN_THREAD_SPAWNERS:
                        findings.append(CheckFinding("FORBIDDEN_UNMANAGED_THREAD", "ISOLATION", f"Unmanaged 'threading.{nm}' is forbidden in business modules.", node.lineno))
            elif node.module == "functools":
                for nm in imp_names:
                    if nm in _FORBIDDEN_CACHE_NAMES:
                        findings.append(CheckFinding("FORBIDDEN_PROCESS_CACHE", "QUALITY", f"Process-global 'functools.{nm}' is forbidden.", node.lineno))
            elif node.module in {"typing", "typing_extensions"}:
                if "Any" in imp_names:
                    findings.append(CheckFinding("FORBIDDEN_ANY", "QUALITY", "Importing 'Any' is forbidden.", node.lineno))
            elif node.module in {"builtins", "io"}:
                for nm in imp_names:
                    if nm == "open":
                        findings.append(CheckFinding("FORBIDDEN_RAW_OPEN", "ISOLATION", f"Importing '{node.module}.open' is forbidden; use ctx.vfs.", node.lineno))
                    elif node.module == "builtins" and nm == "print":
                        findings.append(CheckFinding("FORBIDDEN_PRINT", "QUALITY", "Importing 'builtins.print' is forbidden; use ctx.logger or render_text().", node.lineno))
                    elif node.module == "builtins" and nm == "input":
                        findings.append(CheckFinding("FORBIDDEN_DAEMON_KILLER", "ISOLATION", "Importing 'builtins.input' is forbidden in daemon-safe modules.", node.lineno))
                    elif node.module == "builtins" and nm in _FORBIDDEN_DYNAMIC_CALLS:
                        findings.append(CheckFinding("FORBIDDEN_DYNAMIC_REFLECTION", "QUALITY", f"Importing dynamic builtin '{nm}' is forbidden.", node.lineno))
        elif ntype is ast.Assert:
            findings.append(CheckFinding("FORBIDDEN_ASSERT", "QUALITY", "Bare 'assert' is stripped under -O; raise YscbError or ValueError.", node.lineno))
        elif ntype is ast.Attribute:
            if node.attr == "Any":
                findings.append(CheckFinding("FORBIDDEN_ANY", "QUALITY", "Type erasure '.Any' is forbidden.", node.lineno))
            elif node.attr in _FORBIDDEN_DYNAMIC_ATTRS:
                findings.append(CheckFinding("FORBIDDEN_DYNAMIC_REFLECTION", "QUALITY", f"Dynamic reflection attribute '.{node.attr}' is forbidden.", node.lineno))
            if isinstance(node.value, ast.Name):
                owner = node.value.id
                if owner in os_aliases and node.attr == "path":
                    findings.append(CheckFinding("FORBIDDEN_OS_PATH", "ISOLATION", "Direct 'os.path' access is forbidden; use ScopedVfs or PurePosixPath.", node.lineno))
                elif owner in os_aliases and node.attr in _FORBIDDEN_CWD_OS_FUNCS:
                    findings.append(CheckFinding("FORBIDDEN_IMPLICIT_CWD", "ISOLATION", f"Direct 'os.{node.attr}' is forbidden.", node.lineno))
                elif owner in os_aliases and node.attr in _FORBIDDEN_ENVIRON_OS_NAMES:
                    findings.append(CheckFinding("FORBIDDEN_OS_ENVIRON", "ISOLATION", f"Direct 'os.{node.attr}' is forbidden; use ctx.caller_env.", node.lineno))
                elif owner in os_aliases and node.attr in _FORBIDDEN_OS_DAEMON_FUNCS:
                    findings.append(CheckFinding("FORBIDDEN_DAEMON_KILLER", "ISOLATION", f"Direct 'os.{node.attr}' is forbidden in daemon-safe modules.", node.lineno))
                elif owner in sys_aliases and node.attr in {"exit", "stdin"}:
                    findings.append(CheckFinding("FORBIDDEN_DAEMON_KILLER", "ISOLATION", f"Direct 'sys.{node.attr}' is forbidden in daemon-safe modules.", node.lineno))
                elif owner in sys_stdout_aliases and node.attr == "write":
                    findings.append(CheckFinding("FORBIDDEN_DAEMON_KILLER", "ISOLATION", "Direct 'sys.stdout.write' is forbidden in daemon-safe modules.", node.lineno))
                elif owner in signal_aliases and node.attr == "signal":
                    findings.append(CheckFinding("FORBIDDEN_DAEMON_KILLER", "ISOLATION", "Direct 'signal.signal' is forbidden in daemon-safe modules.", node.lineno))
                elif owner in importlib_aliases and node.attr == "reload":
                    findings.append(CheckFinding("FORBIDDEN_DAEMON_KILLER", "ISOLATION", "Direct 'importlib.reload' is forbidden in daemon-safe modules.", node.lineno))
                elif owner in pathlib_aliases and node.attr in _FORBIDDEN_HOST_PATH_CLASSES:
                    findings.append(CheckFinding("FORBIDDEN_HOST_PATHLIB", "ISOLATION", f"Host class 'pathlib.{node.attr}' is forbidden; use ScopedVfs or PurePosixPath.", node.lineno))
                elif owner in threading_aliases and node.attr in _FORBIDDEN_THREAD_LOCKS:
                    findings.append(CheckFinding("FORBIDDEN_THREADING_LOCK", "ISOLATION", f"Raw 'threading.{node.attr}' is forbidden.", node.lineno))
                elif owner in threading_aliases and node.attr in _FORBIDDEN_THREAD_SPAWNERS:
                    findings.append(CheckFinding("FORBIDDEN_UNMANAGED_THREAD", "ISOLATION", f"Unmanaged 'threading.{node.attr}' is forbidden in business modules.", node.lineno))
                elif owner in concurrent_aliases and node.attr == "futures":
                    findings.append(CheckFinding("FORBIDDEN_UNMANAGED_THREAD", "ISOLATION", "Direct 'concurrent.futures' access is forbidden in business modules.", node.lineno))
                elif owner in functools_aliases and node.attr in _FORBIDDEN_CACHE_NAMES:
                    findings.append(CheckFinding("FORBIDDEN_PROCESS_CACHE", "QUALITY", f"Process-global 'functools.{node.attr}' is forbidden.", node.lineno))
                elif owner in builtins_or_io_aliases and node.attr == "open":
                    findings.append(CheckFinding("FORBIDDEN_RAW_OPEN", "ISOLATION", f"Direct '{owner}.open' is forbidden; use ctx.vfs.", node.lineno))
                elif owner in builtins_aliases and node.attr == "print":
                    findings.append(CheckFinding("FORBIDDEN_PRINT", "QUALITY", "Direct 'builtins.print' is forbidden; use ctx.logger or render_text().", node.lineno))
                elif owner in builtins_aliases and node.attr == "input":
                    findings.append(CheckFinding("FORBIDDEN_DAEMON_KILLER", "ISOLATION", "Direct 'builtins.input' is forbidden in daemon-safe modules.", node.lineno))
                elif owner in builtins_aliases and node.attr in _FORBIDDEN_DYNAMIC_CALLS:
                    findings.append(CheckFinding("FORBIDDEN_DYNAMIC_REFLECTION", "QUALITY", f"Dynamic builtin 'builtins.{node.attr}' is forbidden.", node.lineno))
            elif (
                isinstance(node.value, ast.Attribute)
                and node.attr == "write"
                and node.value.attr == "stdout"
                and isinstance(node.value.value, ast.Name)
                and node.value.value.id in sys_aliases
            ):
                findings.append(CheckFinding("FORBIDDEN_DAEMON_KILLER", "ISOLATION", "Direct 'sys.stdout.write' is forbidden in daemon-safe modules.", node.lineno))
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                fn_id = node.func.id
                if fn_id == "open":
                    findings.append(CheckFinding("FORBIDDEN_RAW_OPEN", "ISOLATION", "Bare 'open()' is forbidden; use ctx.vfs.", node.lineno))
                elif fn_id == "print":
                    findings.append(CheckFinding("FORBIDDEN_PRINT", "QUALITY", "Bare 'print()' is forbidden; use ctx.logger or render_text().", node.lineno))
                elif fn_id == "input":
                    findings.append(CheckFinding("FORBIDDEN_DAEMON_KILLER", "ISOLATION", "Bare 'input()' is forbidden in daemon-safe modules.", node.lineno))
                elif fn_id in _FORBIDDEN_DYNAMIC_CALLS:
                    findings.append(CheckFinding("FORBIDDEN_DYNAMIC_REFLECTION", "QUALITY", f"Dynamic call '{fn_id}()' is forbidden.", node.lineno))
            elif isinstance(node.func, ast.Attribute):
                if node.func.attr == "abspath" and _is_os_path_expr(node.func.value, os_aliases, os_path_aliases):
                    findings.append(CheckFinding("FORBIDDEN_IMPLICIT_CWD", "ISOLATION", "Implicit cwd call '.abspath()' is forbidden.", node.lineno))
                elif node.func.attr == "cwd" and _is_host_path_cwd_receiver(node.func.value, pathlib_aliases, host_path_cls_aliases):
                    findings.append(CheckFinding("FORBIDDEN_IMPLICIT_CWD", "ISOLATION", "Implicit cwd call '.cwd()' is forbidden.", node.lineno))
                if node.func.attr in _SYS_PATH_MUTATORS and _is_sys_path_expr(node.func.value, sys_aliases, sys_path_aliases):
                    findings.append(CheckFinding("FORBIDDEN_SYS_PATH_MUTATION", "ISOLATION", f"Mutating sys.path via '.{node.func.attr}()' is forbidden.", node.lineno))
        elif isinstance(node, ast.Assign):
            if any(_is_sys_path_target(t, sys_aliases, sys_path_aliases) for t in node.targets):
                findings.append(CheckFinding("FORBIDDEN_SYS_PATH_MUTATION", "ISOLATION", "Assigning to sys.path is forbidden.", node.lineno))
        elif isinstance(node, ast.AugAssign):
            if _is_sys_path_target(node.target, sys_aliases, sys_path_aliases):
                findings.append(CheckFinding("FORBIDDEN_SYS_PATH_MUTATION", "ISOLATION", "Mutating sys.path is forbidden.", node.lineno))
        elif isinstance(node, ast.Delete):
            if any(_is_sys_path_target(t, sys_aliases, sys_path_aliases) for t in node.targets):
                findings.append(CheckFinding("FORBIDDEN_SYS_PATH_MUTATION", "ISOLATION", "Deleting from sys.path is forbidden.", node.lineno))
        elif isinstance(node, ast.ExceptHandler):
            if node.type is None:
                findings.append(
                    CheckFinding(
                        "FORBIDDEN_DAEMON_KILLER",
                        "ISOLATION",
                        "Bare 'except:' catches BaseException/SystemExit and is forbidden; catch Exception or a specific subclass.",
                        node.lineno,
                    )
                )
        elif isinstance(node, ast.Global):
            findings.append(
                CheckFinding(
                    "FORBIDDEN_GLOBAL_STMT",
                    "ISOLATION",
                    "Module-global 'global' statement is forbidden in business modules.",
                    node.lineno,
                )
            )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                dec_target = dec.func if isinstance(dec, ast.Call) else dec
                dec_name = dec_target.id if isinstance(dec_target, ast.Name) else (dec_target.attr if isinstance(dec_target, ast.Attribute) else "")
                if dec_name in _FORBIDDEN_CACHE_NAMES:
                    findings.append(CheckFinding("FORBIDDEN_PROCESS_CACHE", "QUALITY", f"Process-global decorator '@{dec_name}' is forbidden.", node.lineno))

    return findings


def audit_test_base_classes(tree: ast.Module) -> list[CheckFinding]:
    """掃描 tests/**/test_*.py，攔截測試類別直接繼承 unittest.TestCase（須繼承 dev.testing 基類）。"""
    unittest_aliases: set[str] = set()
    unittest_case_aliases: set[str] = set()
    testcase_aliases: set[str] = set()
    class_nodes: list[ast.ClassDef] = []
    stmt_stack: list[ast.AST] = list(tree.body)
    while stmt_stack:
        node = stmt_stack.pop()
        ntype = type(node)
        if ntype is ast.ClassDef:
            class_nodes.append(node)
            stmt_stack.extend(node.body)
        elif ntype is ast.Import:
            for al in node.names:
                if al.name == "unittest":
                    unittest_aliases.add(al.asname or "unittest")
                elif al.name == "unittest.case":
                    if al.asname:
                        unittest_case_aliases.add(al.asname)
                    else:
                        unittest_aliases.add("unittest")
        elif ntype is ast.ImportFrom and node.level == 0:
            if node.module in {"unittest", "unittest.case"}:
                for al in node.names:
                    if al.name == "TestCase":
                        testcase_aliases.add(al.asname or "TestCase")
                    elif node.module == "unittest" and al.name == "case":
                        unittest_case_aliases.add(al.asname or "case")
        elif ntype in (ast.FunctionDef, ast.AsyncFunctionDef, ast.With, ast.AsyncWith, ast.ExceptHandler):
            stmt_stack.extend(node.body)
        elif ntype in (ast.If, ast.For, ast.AsyncFor, ast.While):
            stmt_stack.extend(node.body)
            stmt_stack.extend(node.orelse)
        elif ntype is ast.Try:
            stmt_stack.extend(node.body)
            stmt_stack.extend(node.handlers)
            stmt_stack.extend(node.orelse)
            stmt_stack.extend(node.finalbody)
        elif ntype is ast.Match:
            for case in node.cases:
                stmt_stack.extend(case.body)
        elif ntype is ast.TryStar:
            stmt_stack.extend(node.body)
            stmt_stack.extend(node.handlers)
            stmt_stack.extend(node.orelse)
            stmt_stack.extend(node.finalbody)

    if not (unittest_aliases or unittest_case_aliases or testcase_aliases) or not class_nodes:
        return []
    combined_unit_aliases = unittest_aliases | unittest_case_aliases
    findings: list[CheckFinding] = []
    for node in class_nodes:
        for base in node.bases:
            is_direct_unittest = False
            if isinstance(base, ast.Name) and base.id in testcase_aliases:
                is_direct_unittest = True
            elif isinstance(base, ast.Attribute) and base.attr == "TestCase":
                if isinstance(base.value, ast.Name) and base.value.id in combined_unit_aliases:
                    is_direct_unittest = True
                elif (
                    isinstance(base.value, ast.Attribute)
                    and base.value.attr == "case"
                    and isinstance(base.value.value, ast.Name)
                    and base.value.value.id in unittest_aliases
                ):
                    is_direct_unittest = True
            if is_direct_unittest:
                findings.append(
                    CheckFinding(
                        rule_id="TEST_BASE_CLASS_VIOLATION",
                        category="STRUCTURE",
                        message=(
                            f"Test class '{node.name}' directly inherits unittest.TestCase; "
                            "inherit LogicalTestFixture, WorkspaceTestFixture, or CleanRoomTestFixture instead."
                        ),
                        line=node.lineno,
                    )
                )
    return findings


def _extract_expr_byte_slice(raw_lines: Sequence[bytes], node: ast.expr) -> str:
    lineno = node.lineno
    end_lineno = node.end_lineno
    col = node.col_offset
    end_col = node.end_col_offset
    if end_lineno is None or end_col is None or lineno < 1 or end_lineno > len(raw_lines):
        return ""
    if lineno == end_lineno:
        return raw_lines[lineno - 1][col:end_col].decode("utf-8", errors="replace")
    parts = [raw_lines[lineno - 1][col:]]
    parts.extend(raw_lines[lineno : end_lineno - 1])
    parts.append(raw_lines[end_lineno - 1][:end_col])
    return b"".join(parts).decode("utf-8", errors="replace")


def _scan_py311_fstring_backslashes_text(raw_text: str) -> list[CheckFinding]:
    """Python 3.11 語法失敗回退掃描器：以純詞法狀態機辨識所有 f-string `{...}` 運算式內之反斜線（涵蓋 PEP 701 跨行運算式）。"""
    if not may_contain_fstring_backslash(raw_text):
        return []
    findings: list[CheckFinding] = []
    n = len(raw_text)
    i = 0
    line = 1

    def _advance_str_body(pos: int, q: str, cur_line: int, is_raw: bool) -> tuple[int, int]:
        ql = len(q)
        while pos < n:
            if raw_text.startswith(q, pos):
                return pos + ql, cur_line
            ch = raw_text[pos]
            if ch == "\\" and not is_raw and pos + 1 < n:
                if raw_text[pos + 1] == "\n":
                    cur_line += 1
                pos += 2
                continue
            if ch == "\n":
                cur_line += 1
            pos += 1
        return pos, cur_line

    while i < n:
        ch = raw_text[i]
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch == "#":
            nl = raw_text.find("\n", i)
            i = n if nl == -1 else nl
            continue
        if ch in ("'", '"') or (ch.isalpha() and i + 1 < n):
            j = i
            while j < n and raw_text[j] in "rRuUbBfF":
                j += 1
            prefix = raw_text[i:j]
            if j < n and raw_text[j] in ("'", '"') and (i == 0 or not (raw_text[i - 1].isalnum() or raw_text[i - 1] == "_")):
                q = raw_text[j : j + 3] if raw_text[j : j + 3] in ("'''", '"""') else raw_text[j]
                is_f = "f" in prefix.lower()
                is_r = "r" in prefix.lower()
                pos = j + len(q)
                if not is_f:
                    i, line = _advance_str_body(pos, q, line, is_r)
                    continue
                # Inside f-string body
                ql = len(q)
                while pos < n:
                    if raw_text.startswith(q, pos):
                        pos += ql
                        break
                    c = raw_text[pos]
                    if c == "\\" and not is_r and pos + 1 < n:
                        if raw_text[pos + 1] == "\n":
                            line += 1
                        pos += 2
                        continue
                    if c == "{" and pos + 1 < n and raw_text[pos + 1] == "{":
                        pos += 2
                        continue
                    if c == "}" and pos + 1 < n and raw_text[pos + 1] == "}":
                        pos += 2
                        continue
                    if c == "{":
                        expr_start_line = line
                        expr_start = pos + 1
                        pos += 1
                        depth = 1
                        while pos < n and depth > 0:
                            ec = raw_text[pos]
                            if ec == "\n":
                                line += 1
                                pos += 1
                                continue
                            if ec in ("'", '"'):
                                eq = raw_text[pos : pos + 3] if raw_text[pos : pos + 3] in ("'''", '"""') else ec
                                pos, line = _advance_str_body(pos + len(eq), eq, line, False)
                                continue
                            if ec == "{":
                                depth += 1
                            elif ec == "}":
                                depth -= 1
                                if depth == 0:
                                    expr_seg = raw_text[expr_start:pos]
                                    if "\\" in expr_seg:
                                        findings.append(
                                            CheckFinding(
                                                rule_id="PY311_FSTRING_BACKSLASH",
                                                category="QUALITY",
                                                message=f"Python 3.11 incompatibility: backslash inside f-string expression: {expr_seg!r}",
                                                line=expr_start_line,
                                            )
                                        )
                                    pos += 1
                                    break
                            pos += 1
                        continue
                    if c == "\n":
                        line += 1
                    pos += 1
                i = pos
                continue
        i += 1
    return findings


def check_py311_fstring_compat(
    raw_text: str,
    tree: ast.Module,
    *,
    all_nodes: Optional[Sequence[ast.AST]] = None,
) -> list[CheckFinding]:
    """純 AST 檢核 f-string 運算式內是否含反斜線（PEP 701 於 Python 3.11 會觸發 SyntaxError）。"""
    if not may_contain_fstring_backslash(raw_text):
        return []
    raw_lines: Optional[list[bytes]] = None
    nodes_iter = all_nodes if all_nodes is not None else _collect_audit_nodes_fast(tree)
    findings: list[CheckFinding] = []
    for node in nodes_iter:
        if type(node) is ast.FormattedValue:
            if raw_lines is None:
                raw_lines = raw_text.encode("utf-8").splitlines(keepends=True)
            seg = _extract_expr_byte_slice(raw_lines, node.value)
            if "\\" in seg:
                findings.append(
                    CheckFinding(
                        rule_id="PY311_FSTRING_BACKSLASH",
                        category="QUALITY",
                        message=f"Python 3.11 incompatibility: backslash inside f-string expression: {seg!r}",
                        line=node.lineno,
                    )
                )
    return findings


_LAUNCHER_BOOT_DELEGATE_FNS: Final[frozenset[str]] = frozenset(
    {"_delegate_to_microkernel", "_lazy_open_kernel_session", "_lazy_builtin_indices"}
)
_LAUNCHER_ALLOWED_DELEGATE_MODS: Final[frozenset[str]] = frozenset(
    {"core.foundation", "core.surface.cli", "core.surface.bootstrap"}
)
_LAUNCHER_PLATFORM_STDLIB_IMPORTS: Final[frozenset[str]] = frozenset(
    {"ctypes", "msvcrt", "fcntl", "resource", "winreg", "termios"}
)
_LAUNCHER_IMMUTABLE_GLOBAL_CALLS: Final[frozenset[str]] = frozenset(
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
_LAUNCHER_IMMUTABLE_CLASS_EXTRA_CALLS: Final[frozenset[str]] = frozenset(
    {"field", "auto", "DaemonConnectionConfig"}
)
_LAUNCHER_PRIVATE_CLASSVAR_SYNC_CALLS: Final[frozenset[str]] = frozenset(
    {"Lock", "RLock", "WeakKeyDictionary", "WeakSet"}
)


def _is_launcher_mutable_global_expr(expr: Optional[ast.expr]) -> bool:
    if expr is None:
        return False
    if isinstance(expr, (ast.Dict, ast.List, ast.Set, ast.DictComp, ast.ListComp, ast.SetComp)):
        return True
    if isinstance(expr, ast.BoolOp):
        return any(_is_launcher_mutable_global_expr(v) for v in expr.values)
    if isinstance(expr, ast.BinOp):
        return _is_launcher_mutable_global_expr(expr.left) or _is_launcher_mutable_global_expr(expr.right)
    if isinstance(expr, ast.IfExp):
        return _is_launcher_mutable_global_expr(expr.body) or _is_launcher_mutable_global_expr(expr.orelse)
    if isinstance(expr, ast.NamedExpr):
        return _is_launcher_mutable_global_expr(expr.value)
    if isinstance(expr, ast.Call):
        fn = expr.func
        callee = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
        return callee not in _LAUNCHER_IMMUTABLE_GLOBAL_CALLS
    return False


def _has_classvar_annotation(stmt: ast.stmt) -> bool:
    if not isinstance(stmt, ast.AnnAssign):
        return False
    return any(isinstance(n, ast.Name) and n.id == "ClassVar" for n in ast.walk(stmt.annotation))


def _is_launcher_mutable_class_attr_expr(cls_node: ast.ClassDef, ch: ast.Assign | ast.AnnAssign) -> bool:
    expr = ch.value
    if not _is_launcher_mutable_global_expr(expr):
        return False
    if isinstance(expr, ast.Call):
        fn = expr.func
        callee = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
        if callee in _LAUNCHER_IMMUTABLE_CLASS_EXTRA_CALLS:
            return False
        if cls_node.name.startswith("_") and _has_classvar_annotation(ch) and callee in _LAUNCHER_PRIVATE_CLASSVAR_SYNC_CALLS:
            return False
    return True


def _is_type_checking_guard(test_expr: ast.expr) -> bool:
    return (isinstance(test_expr, ast.Name) and test_expr.id == "TYPE_CHECKING") or (
        isinstance(test_expr, ast.Attribute) and test_expr.attr == "TYPE_CHECKING"
    )


def _is_platform_guard_expr(test_expr: ast.expr) -> bool:
    unparsed = ast.unparse(test_expr)
    return any(tok in unparsed for tok in ("IS_WINDOWS", "os.name", "sys.platform", "O_NOFOLLOW"))


def _iter_control_flow_blocks(stmt: ast.stmt) -> list[list[ast.stmt]]:
    if isinstance(stmt, (ast.If, ast.For, ast.AsyncFor, ast.While)):
        return [stmt.body, stmt.orelse]
    if isinstance(stmt, (ast.With, ast.AsyncWith)):
        return [stmt.body]
    if isinstance(stmt, (ast.Try, ast.TryStar)):
        return [stmt.body, *[h.body for h in stmt.handlers], stmt.orelse, stmt.finalbody]
    if isinstance(stmt, ast.Match):
        return [c.body for c in stmt.cases]
    return []


def _audit_launcher_scoped_globals_and_imports(
    stmts: Sequence[ast.stmt],
    *,
    scope_kind: str,
    cls_owner: Optional[ast.ClassDef],
    findings: list[CheckFinding],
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
                if mods and all(m in _LAUNCHER_PLATFORM_STDLIB_IMPORTS for m in mods):
                    continue
            findings.append(
                CheckFinding(
                    "LAUNCHER_STATIC_VIOLATION",
                    "ISOLATION",
                    f"Non-top-level import is forbidden in launcher ({scope_kind}).",
                    stmt.lineno,
                )
            )
            continue
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            if cls_owner is not None:
                if _is_launcher_mutable_class_attr_expr(cls_owner, stmt):
                    findings.append(
                        CheckFinding(
                            "LAUNCHER_STATIC_VIOLATION",
                            "ISOLATION",
                            f"Mutable class-level attribute is forbidden in launcher class '{cls_owner.name}'.",
                            stmt.lineno,
                        )
                    )
            elif _is_launcher_mutable_global_expr(stmt.value):
                findings.append(
                    CheckFinding(
                        "LAUNCHER_STATIC_VIOLATION",
                        "ISOLATION",
                        "Mutable module-level global is forbidden in launcher.",
                        stmt.lineno,
                    )
                )
            continue
        if isinstance(stmt, ast.ClassDef):
            _audit_launcher_scoped_globals_and_imports(
                stmt.body,
                scope_kind="class",
                cls_owner=stmt,
                findings=findings,
            )
            continue
        if isinstance(stmt, ast.If) and cls_owner is None and _is_type_checking_guard(stmt.test):
            _audit_launcher_scoped_globals_and_imports(stmt.body, scope_kind="type_checking", cls_owner=None, findings=findings)
            _audit_launcher_scoped_globals_and_imports(stmt.orelse, scope_kind=scope_kind, cls_owner=None, findings=findings)
            continue
        if isinstance(stmt, ast.If) and cls_owner is None and scope_kind in {"top", "platform_if"} and _is_platform_guard_expr(stmt.test):
            _audit_launcher_scoped_globals_and_imports(stmt.body, scope_kind="platform_if", cls_owner=None, findings=findings)
            _audit_launcher_scoped_globals_and_imports(stmt.orelse, scope_kind="platform_if", cls_owner=None, findings=findings)
            continue
        next_kind = "class" if cls_owner is not None else "branch"
        for sub_block in _iter_control_flow_blocks(stmt):
            if sub_block:
                _audit_launcher_scoped_globals_and_imports(sub_block, scope_kind=next_kind, cls_owner=cls_owner, findings=findings)


def _audit_launcher_unused_privates(tree: ast.Module, findings: list[CheckFinding]) -> None:
    defs: dict[str, int] = {}
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and stmt.name.startswith("_") and not stmt.name.startswith("__"):
            defs[stmt.name] = stmt.lineno
        elif isinstance(stmt, ast.Assign):
            for tgt in stmt.targets:
                if isinstance(tgt, ast.Name) and tgt.id.startswith("_") and not tgt.id.startswith("__"):
                    defs[tgt.id] = stmt.lineno
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id.startswith("_") and not stmt.target.id.startswith("__"):
            defs[stmt.target.id] = stmt.lineno
        elif isinstance(stmt, ast.If):
            for sub in stmt.body + stmt.orelse:
                if isinstance(sub, (ast.FunctionDef, ast.ClassDef)) and sub.name.startswith("_") and not sub.name.startswith("__"):
                    defs[sub.name] = sub.lineno
                elif isinstance(sub, ast.Assign):
                    for tgt in sub.targets:
                        if isinstance(tgt, ast.Name) and tgt.id.startswith("_") and not tgt.id.startswith("__"):
                            defs[tgt.id] = sub.lineno
                elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name) and sub.target.id.startswith("_") and not sub.target.id.startswith("__"):
                    defs[sub.target.id] = sub.lineno

    all_walked = tuple(ast.walk(tree))
    loads = {n.id for n in all_walked if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    attr_loads = {n.attr for n in all_walked if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load)} | loads
    for sym_name, ln in defs.items():
        if sym_name not in loads:
            findings.append(
                CheckFinding(
                    "LAUNCHER_STATIC_VIOLATION",
                    "ISOLATION",
                    f"Unused private module symbol '{sym_name}' in launcher.",
                    ln,
                )
            )
    for node in all_walked:
        if isinstance(node, ast.ClassDef):
            for ch in node.body:
                if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef)) and ch.name.startswith("_") and not ch.name.startswith("__"):
                    if ch.name not in attr_loads:
                        findings.append(
                            CheckFinding(
                                "LAUNCHER_STATIC_VIOLATION",
                                "ISOLATION",
                                f"Unused private class method '{node.name}.{ch.name}' in launcher.",
                                ch.lineno,
                            )
                        )


def _audit_launcher_stdlib_imports(tree: ast.Module, findings: list[CheckFinding]) -> None:
    def _visit(node: ast.AST, in_delegate_fn: bool) -> None:
        now_in_delegate = in_delegate_fn or (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _LAUNCHER_BOOT_DELEGATE_FNS
        )
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_pkg = alias.name.split(".", 1)[0]
                if top_pkg not in _STDLIB_TOP_NAMES:
                    findings.append(
                        CheckFinding(
                            "LAUNCHER_STATIC_VIOLATION",
                            "ISOLATION",
                            f"Non-stdlib import '{alias.name}' is forbidden in launcher.",
                            node.lineno,
                        )
                    )
        elif isinstance(node, ast.ImportFrom):
            mod_str = node.module or ""
            top_pkg = mod_str.split(".", 1)[0]
            if not (now_in_delegate and node.level == 0 and mod_str in _LAUNCHER_ALLOWED_DELEGATE_MODS):
                if node.level != 0 or top_pkg not in _STDLIB_TOP_NAMES:
                    findings.append(
                        CheckFinding(
                            "LAUNCHER_STATIC_VIOLATION",
                            "ISOLATION",
                            f"Non-stdlib from-import '{mod_str}' is forbidden in launcher.",
                            node.lineno,
                        )
                    )
        for ch in ast.iter_child_nodes(node):
            _visit(ch, now_in_delegate)

    _visit(tree, False)


def audit_launcher_source(raw_text: str, tree: ast.Module) -> list[CheckFinding]:
    """靜態檢核工作區根啟動器（yscb.py）之純標準庫匯入、不可變全域、頂層匯入、未使用私有符號與 Python 3.11 f-string 相容性。"""
    findings: list[CheckFinding] = []
    findings.extend(check_py311_fstring_compat(raw_text, tree))
    _audit_launcher_unused_privates(tree, findings)
    _audit_launcher_scoped_globals_and_imports(tree.body, scope_kind="top", cls_owner=None, findings=findings)
    _audit_launcher_stdlib_imports(tree, findings)
    return findings
