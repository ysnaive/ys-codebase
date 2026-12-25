"""Dev 2.0 隔離測試 Worker 子行程入口（Discovery 與 Unit 執行器）。

職責邊界：由 `dev/tester.py` 透過 `ctx.run_process` 啟動（強制 `-X utf8 -B -W error::ResourceWarning`）；
負責在隔離環境中設定 `sys.path` 指向最新 `@build` 產物、探索 `tests/test_*.py` 與 Auto-Contract 2.0、
依三軸規則過濾與分派 Parallel / Serial 執行單元，並以結構化 JSON 檔案回報逐項結果與 `sys.unraisablehook` 洩漏。
"""

from __future__ import annotations

import argparse
import gc
import importlib
import importlib.abc
from importlib.machinery import ModuleSpec
import importlib.util
import inspect
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import time
import traceback
from types import ModuleType, TracebackType
from typing import Callable, Mapping, Optional, Sequence, TextIO, TypeAlias
import unittest
import warnings

_MOD_PKG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _is_link_or_reparse(path: Path) -> bool:
    """檢查路徑是否為符號連結或 Windows 重解析點（含 NTFS Junction）。"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    if os.name == "nt":
        return bool(st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    return False


class _SandboxSdkMetaFinder(importlib.abc.MetaPathFinder):
    """只讀測試 Worker 專用 `yscb.<mod>.sdk` 虛擬命名空間映射器（掛載於 `sys.meta_path` 尾部）。"""

    def __init__(
        self,
        sandbox_modules_dir: Optional[str],
        dev_root: str,
        target_module: str,
        target_in_sandbox: bool,
    ) -> None:
        self._mods_dir_raw: Optional[Path] = Path(sandbox_modules_dir) if sandbox_modules_dir else None
        self._mods_dir: Optional[Path] = (
            self._mods_dir_raw.resolve()
            if (self._mods_dir_raw is not None and not _is_link_or_reparse(self._mods_dir_raw))
            else None
        )
        self._dev_root_raw: Optional[Path] = (
            None if (target_module == "dev" and target_in_sandbox) else (Path(dev_root) if dev_root else None)
        )

    def _find_module_dir(self, mod_pkg: str) -> Optional[Path]:
        if _MOD_PKG_RE.fullmatch(mod_pkg) is None:
            return None
        if self._mods_dir is not None and self._mods_dir.is_dir():
            for cand_name in (mod_pkg, mod_pkg.replace("_", "-")):
                cand = self._mods_dir / cand_name
                if cand.is_dir() and not _is_link_or_reparse(cand):
                    cand_real = cand.resolve()
                    if cand_real.is_relative_to(self._mods_dir):
                        return cand_real
            for entry in sorted(self._mods_dir.iterdir(), key=lambda p: p.name):
                if (
                    entry.is_dir()
                    and not _is_link_or_reparse(entry)
                    and entry.name.replace("-", "_") == mod_pkg
                ):
                    entry_real = entry.resolve()
                    if entry_real.is_relative_to(self._mods_dir):
                        return entry_real
        if (
            mod_pkg == "dev"
            and self._dev_root_raw is not None
            and self._dev_root_raw.is_dir()
            and not _is_link_or_reparse(self._dev_root_raw)
        ):
            return self._dev_root_raw.resolve()
        return None

    def _resolve_sdk_entry(self, mod_pkg: str) -> Optional[tuple[Path, bool]]:
        mod_dir = self._find_module_dir(mod_pkg)
        if mod_dir is None:
            return None
        mod_dir_real = mod_dir.resolve()
        sdk_dir = mod_dir / "sdk"
        sdk_init = sdk_dir / "__init__.py"
        if sdk_init.is_file() and not _is_link_or_reparse(sdk_dir) and not _is_link_or_reparse(sdk_init):
            init_real = sdk_init.resolve()
            if init_real.is_relative_to(mod_dir_real):
                return (init_real, True)
        sdk_file = mod_dir / "sdk.py"
        if sdk_file.is_file() and not _is_link_or_reparse(sdk_file):
            file_real = sdk_file.resolve()
            if file_real.is_relative_to(mod_dir_real):
                return (file_real, False)
        return None

    def find_spec(
        self,
        fullname: str,
        path: Optional[Sequence[str]] = None,
        target: Optional[ModuleType] = None,
    ) -> Optional[ModuleSpec]:
        _ = (path, target)
        if fullname == "yscb":
            spec = ModuleSpec("yscb", None, is_package=True)
            spec.submodule_search_locations = []
            return spec
        if not fullname.startswith("yscb."):
            return None
        parts = fullname.split(".")
        if len(parts) < 2 or not parts[1]:
            return None
        mod_pkg = parts[1]
        resolved = self._resolve_sdk_entry(mod_pkg)
        if resolved is None:
            return None
        entry_file, is_pkg = resolved
        if len(parts) == 2:
            spec = ModuleSpec(fullname, None, is_package=True)
            spec.submodule_search_locations = []
            return spec
        if parts[2] != "sdk":
            return None
        if len(parts) == 3:
            if is_pkg:
                return importlib.util.spec_from_file_location(
                    fullname,
                    str(entry_file),
                    submodule_search_locations=[str(entry_file.parent)],
                )
            return importlib.util.spec_from_file_location(fullname, str(entry_file))
        if not is_pkg:
            return None
        sub_parts = parts[3:]
        if any(not seg.isidentifier() for seg in sub_parts):
            return None
        sdk_dir = entry_file.parent.resolve()
        cur_base = sdk_dir
        for seg in sub_parts[:-1]:
            cur_base = cur_base / seg
            if not cur_base.is_dir() or _is_link_or_reparse(cur_base):
                return None
        sub_base = cur_base / sub_parts[-1]
        sub_init = sub_base / "__init__.py"
        if sub_init.is_file() and not _is_link_or_reparse(sub_base) and not _is_link_or_reparse(sub_init):
            init_real = sub_init.resolve()
            if init_real.is_relative_to(sdk_dir):
                return importlib.util.spec_from_file_location(
                    fullname,
                    str(init_real),
                    submodule_search_locations=[str(init_real.parent)],
                )
        sub_py = sub_base.with_suffix(".py")
        if sub_py.is_file() and not _is_link_or_reparse(sub_py):
            py_real = sub_py.resolve()
            if py_real.is_relative_to(sdk_dir):
                return importlib.util.spec_from_file_location(fullname, str(py_real))
        return None


def _install_sandbox_sdk_finder(
    *,
    sandbox_modules_dir: Optional[str],
    dev_root: str,
    target_module: str,
    target_in_sandbox: bool,
) -> None:
    """冪等於 `sys.meta_path` 尾部掛載只讀 SDK 映射器（絕不搶佔 `ProtectedModuleLoader` 置頂權）。"""
    sys.meta_path[:] = [f for f in sys.meta_path if not isinstance(f, _SandboxSdkMetaFinder)]
    sys.meta_path.append(
        _SandboxSdkMetaFinder(
            sandbox_modules_dir=sandbox_modules_dir,
            dev_root=dev_root,
            target_module=target_module,
            target_in_sandbox=target_in_sandbox,
        )
    )


def _bootstrap_worker_sys_path(
    *,
    sandbox_modules_dir: Optional[str],
    target_module: str,
    dev_root: str,
    tests_dir: Optional[str],
) -> None:
    """將沙盒最新 `@build` 目標模組、核心模組與必要工具包加入 `sys.path`（嚴禁回退掛載原始源碼根目錄）。"""
    script_dir = str(Path(__file__).resolve().parent)
    if sys.path and str(Path(sys.path[0]).resolve()) == script_dir:
        sys.path.pop(0)
    ordered: list[str] = []
    target_in_sandbox = False
    if sandbox_modules_dir:
        mods_p = Path(sandbox_modules_dir)
        target_p = mods_p / target_module
        core_p = mods_p / "core"
        if target_p.is_dir():
            ordered.append(str(target_p))
            target_in_sandbox = True
        if core_p.is_dir() and str(core_p) not in ordered:
            ordered.append(str(core_p))
    if not (target_module == "dev" and target_in_sandbox):
        dev_p = str(Path(dev_root))
        if dev_p not in ordered:
            ordered.append(dev_p)
    if tests_dir:
        tests_p = Path(tests_dir)
        if tests_p.is_dir() and str(tests_p) not in ordered:
            ordered.append(str(tests_p))
    for entry in reversed(ordered):
        if entry in sys.path:
            sys.path.remove(entry)
        sys.path.insert(0, entry)
    _install_sandbox_sdk_finder(
        sandbox_modules_dir=sandbox_modules_dir,
        dev_root=dev_root,
        target_module=target_module,
        target_in_sandbox=target_in_sandbox,
    )


def _load_test_module(file_path: Path, index: int) -> ModuleType:
    """以獨立模組名載入測試檔（避免撞名污染 `sys.modules`）。"""
    mod_name = f"_yscb_test_file_{index}_{file_path.stem}"
    spec = importlib.util.spec_from_file_location(mod_name, str(file_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot build import spec for test file '{file_path}'.")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _iter_test_classes(mod: ModuleType) -> list[type[unittest.TestCase]]:
    """依宣告序收集測試模組中具名之 `unittest.TestCase` 具體子類。"""
    found: list[type[unittest.TestCase]] = []
    for _name, obj in inspect.getmembers(mod, inspect.isclass):
        if obj.__module__ != mod.__name__:
            continue
        if not issubclass(obj, unittest.TestCase):
            continue
        if obj.__name__.startswith("_"):
            continue
        found.append(obj)
    found.sort(key=lambda c: c.__name__)
    return found


def _case_matches_filter(node_id: str, filter_expr: Optional[str]) -> bool:
    from dev.testing.filter_expr import match_filter_expr

    return match_filter_expr(node_id, filter_expr)


def _run_discover(cfg: Mapping[str, object]) -> dict[str, object]:
    """掃描受測模組 `tests/test_*.py` 與 Auto-Contract 2.0，輸出分組後之 Discovery JSON 計畫。"""
    from dev.testing.contract import AutoContractTestCase
    from dev.testing.filter_expr import compile_filter_expr
    from dev.testing.fixtures import LogicalTestFixture, WorkspaceTestFixture
    from dev.testing.requirements import (
        DEFAULT_TEST_TIMEOUT_MS,
        TestRequirement,
        resolve_test_metadata,
    )

    tests_dir_raw = str(cfg.get("tests_dir", "")).strip()
    selected_tracks_raw = cfg.get("selected_tracks")
    selected_tracks = {str(t) for t in selected_tracks_raw} if isinstance(selected_tracks_raw, list) else {"Logical", "Contract"}
    filter_expr = str(cfg.get("filter_expr")) if isinstance(cfg.get("filter_expr"), str) else None
    compiled_filter = compile_filter_expr(filter_expr)
    include_contract = bool(cfg.get("include_contract", True))

    units: list[dict[str, object]] = []
    discovery_errors: list[dict[str, str]] = []
    listed_cases: list[dict[str, object]] = []

    def _collect_from_classes(
        file_key: str,
        rel_label: str,
        classes: Sequence[type[unittest.TestCase]],
    ) -> None:
        par_cases: list[dict[str, object]] = []
        ser_cases: list[dict[str, object]] = []
        par_needs_ws = False
        ser_needs_ws = False
        for cls in classes:
            default_tmo = int(cls.default_timeout_ms) if issubclass(cls, LogicalTestFixture) else DEFAULT_TEST_TIMEOUT_MS
            is_ws_cls = issubclass(cls, WorkspaceTestFixture)
            method_names = sorted(
                nm for nm in inspect.getmembers(cls, predicate=callable)
                if nm[0].startswith("test_")
            )
            for meth_name, _meth_obj in method_names:
                meta = resolve_test_metadata(cls, meth_name, default_timeout_ms=default_tmo)
                if meta.kind.value not in selected_tracks:
                    continue
                node_id = f"{rel_label}::{cls.__name__}.{meth_name}"
                if compiled_filter is not None and not compiled_filter.matches(node_id):
                    continue
                phase = "serial" if meta.non_parallelizable else "parallel"
                needs_ws = is_ws_cls or (TestRequirement.WORKSPACE in meta.requirements)
                case_rec: dict[str, object] = {
                    "class_name": cls.__name__,
                    "method_name": meth_name,
                    "node_id": node_id,
                    "kind": meta.kind.value,
                    "phase": phase,
                    "requirements": list(meta.requirement_names),
                    "timeout_ms": meta.timeout_ms,
                }
                listed_cases.append(case_rec)
                if phase == "serial":
                    ser_cases.append(case_rec)
                    ser_needs_ws = ser_needs_ws or needs_ws
                else:
                    par_cases.append(case_rec)
                    par_needs_ws = par_needs_ws or needs_ws
        if par_cases:
            units.append(
                {
                    "unit_id": f"{rel_label}::parallel",
                    "file_path": file_key,
                    "rel_label": rel_label,
                    "phase": "parallel",
                    "needs_workspace_sandbox": par_needs_ws,
                    "cases": par_cases,
                }
            )
        if ser_cases:
            units.append(
                {
                    "unit_id": f"{rel_label}::serial",
                    "file_path": file_key,
                    "rel_label": rel_label,
                    "phase": "serial",
                    "needs_workspace_sandbox": ser_needs_ws,
                    "cases": ser_cases,
                }
            )

    if include_contract and "Contract" in selected_tracks:
        _collect_from_classes("__auto_contract__", "<auto-contract>", (AutoContractTestCase,))

    if tests_dir_raw:
        tests_p = Path(tests_dir_raw)
        if tests_p.is_dir():
            test_files = sorted(p for p in tests_p.rglob("test_*.py") if p.is_file())
            for idx, tf in enumerate(test_files):
                rel_lbl = tf.relative_to(tests_p).as_posix()
                try:
                    mod = _load_test_module(tf, idx)
                    classes = _iter_test_classes(mod)
                except BaseException as exc:
                    discovery_errors.append(
                        {
                            "file": rel_lbl,
                            "error": f"{type(exc).__name__}: {exc}",
                            "traceback": traceback.format_exc(),
                        }
                    )
                    continue
                _collect_from_classes(str(tf), rel_lbl, classes)

    return {
        "ok": len(discovery_errors) == 0,
        "units": units,
        "listed_cases": listed_cases,
        "discovery_errors": discovery_errors,
    }


_ExcInfo: TypeAlias = tuple[type[BaseException], BaseException, TracebackType] | tuple[None, None, None]


class _UnitTestResult(unittest.TestResult):
    """經由 `unittest.TestSuite` 執行並逐項收集狀態、標準輸出、subTest、類別/模組鉤子錯誤與 unraisable 洩漏之結果收集器。"""

    def __init__(self, meta_by_test_id: Mapping[int, Mapping[str, object]]) -> None:
        super().__init__()
        self._meta_by_test_id = meta_by_test_id
        self.records: list[dict[str, object]] = []
        self._active_test_id: Optional[int] = None
        self._active_status: str = "passed"
        self._active_message: str = ""
        self._active_tb: str = ""
        self._active_t0: float = 0.0
        self._active_stdout: Optional[io.StringIO] = None
        self._active_stderr: Optional[io.StringIO] = None
        self._orig_stdout: Optional[TextIO] = None
        self._orig_stderr: Optional[TextIO] = None
        self._orig_unraisable: Optional[Callable[[sys.UnraisableHookArgs], object]] = None
        self._unraisables: list[str] = []

    def _capture_unraisable(self, args: sys.UnraisableHookArgs) -> None:
        exc_t = args.exc_type.__name__ if args.exc_type is not None else "UnraisableError"
        self._unraisables.append(f"{exc_t}: {args.exc_value} ({args.err_msg or ''})")

    def startTest(self, test: unittest.TestCase) -> None:
        super().startTest(test)
        self._active_test_id = id(test)
        self._active_status = "passed"
        self._active_message = ""
        self._active_tb = ""
        self._unraisables = []
        self._active_stdout = io.StringIO()
        self._active_stderr = io.StringIO()
        self._orig_stdout = sys.stdout
        self._orig_stderr = sys.stderr
        self._orig_unraisable = sys.unraisablehook
        sys.stdout = self._active_stdout
        sys.stderr = self._active_stderr
        sys.unraisablehook = self._capture_unraisable
        self._active_t0 = time.perf_counter()

    def stopTest(self, test: unittest.TestCase) -> None:
        try:
            gc.collect()
        finally:
            if self._orig_stdout is not None:
                sys.stdout = self._orig_stdout  # restored exact TextIO
            if self._orig_stderr is not None:
                sys.stderr = self._orig_stderr
            if self._orig_unraisable is not None:
                sys.unraisablehook = self._orig_unraisable
            self._orig_stdout = None
            self._orig_stderr = None
            self._orig_unraisable = None
            super().stopTest(test)

        dur_ms = round((time.perf_counter() - self._active_t0) * 1000.0, 3)
        status = self._active_status
        msg = self._active_message
        tb_txt = self._active_tb
        if self._unraisables and status == "passed":
            status = "error"
            msg = f"Unraisable exception/resource leak during test: {self._unraisables[0]}"
            tb_txt = "\n".join(self._unraisables)
            self.errors.append((test, tb_txt))
        spec = self._meta_by_test_id.get(id(test), {})
        reqs_raw = spec.get("requirements")
        reqs_list = [str(r) for r in reqs_raw] if isinstance(reqs_raw, list) else []
        self.records.append(
            {
                "node_id": str(spec.get("node_id", test.id())),
                "kind": str(spec.get("kind", "Logical")),
                "phase": str(spec.get("phase", "parallel")),
                "requirements": reqs_list,
                "status": status,
                "duration_ms": dur_ms,
                "message": msg,
                "traceback": tb_txt,
                "stdout": (self._active_stdout.getvalue()[:16384] if self._active_stdout is not None else ""),
                "stderr": (self._active_stderr.getvalue()[:16384] if self._active_stderr is not None else ""),
            }
        )
        self._active_test_id = None

    def addFailure(self, test: unittest.TestCase, err: _ExcInfo) -> None:
        super().addFailure(test, err)
        tb_txt = self.failures[-1][1]
        msg = tb_txt.strip().splitlines()[-1] if tb_txt.strip() else "Assertion failed"
        if id(test) == self._active_test_id:
            self._active_status = "failed"
            self._active_tb = tb_txt
            self._active_message = msg
        else:
            self.records.append(
                {
                    "node_id": str(test.id()),
                    "kind": "Lifecycle",
                    "phase": "serial",
                    "requirements": [],
                    "status": "failed",
                    "duration_ms": 0.0,
                    "message": msg,
                    "traceback": tb_txt,
                    "stdout": "",
                    "stderr": "",
                }
            )

    def addError(self, test: unittest.TestCase, err: _ExcInfo) -> None:
        super().addError(test, err)
        tb_txt = self.errors[-1][1]
        msg = tb_txt.strip().splitlines()[-1] if tb_txt.strip() else "Unhandled error"
        if id(test) == self._active_test_id:
            self._active_status = "error"
            self._active_tb = tb_txt
            self._active_message = msg
        else:
            self.records.append(
                {
                    "node_id": str(test.id()),
                    "kind": "Lifecycle",
                    "phase": "serial",
                    "requirements": [],
                    "status": "error",
                    "duration_ms": 0.0,
                    "message": msg,
                    "traceback": tb_txt,
                    "stdout": "",
                    "stderr": "",
                }
            )

    def addSkip(self, test: unittest.TestCase, reason: str) -> None:
        super().addSkip(test, reason)
        if id(test) == self._active_test_id:
            self._active_status = "skipped"
            self._active_message = reason
        else:
            self.records.append(
                {
                    "node_id": str(test.id()),
                    "kind": "Lifecycle",
                    "phase": "serial",
                    "requirements": [],
                    "status": "skipped",
                    "duration_ms": 0.0,
                    "message": reason,
                    "traceback": "",
                    "stdout": "",
                    "stderr": "",
                }
            )

    def addUnexpectedSuccess(self, test: unittest.TestCase) -> None:
        super().addUnexpectedSuccess(test)
        if id(test) == self._active_test_id:
            self._active_status = "failed"
            self._active_message = "Unexpected success on @expectedFailure test"
            self._active_tb = self._active_message

    def addSubTest(
        self,
        test: unittest.TestCase,
        subtest: unittest.TestCase,
        err: Optional[_ExcInfo],
    ) -> None:
        super().addSubTest(test, subtest, err)
        if err is None or id(test) != self._active_test_id:
            return
        exc_type = err[0]
        is_failure = exc_type is not None and issubclass(exc_type, test.failureException)
        if is_failure:
            if self._active_status != "error":
                self._active_status = "failed"
            chunk = self.failures[-1][1] if self.failures else ""
        else:
            self._active_status = "error"
            chunk = self.errors[-1][1] if self.errors else ""
        sub_header = f"[subTest {subtest.id()}]\n{chunk}".strip()
        self._active_tb = f"{self._active_tb}\n\n{sub_header}".strip() if self._active_tb else sub_header
        if not self._active_message:
            lines = [ln for ln in chunk.strip().splitlines() if ln.strip()]
            self._active_message = lines[-1] if lines else f"SubTest failed: {subtest.id()}"


def _run_unit(cfg: Mapping[str, object]) -> dict[str, object]:
    """透過 `unittest.TestSuite` 執行單一測試單元（完整觸發 setUpModule/setUpClass/doClassCleanups 生命週期），回傳逐項結構化結果。"""
    from dev.testing.contract import AutoContractTestCase

    file_path_raw = str(cfg.get("file_path", "")).strip()
    raw_cases = cfg.get("cases")
    case_specs: list[Mapping[str, object]] = [
        item for item in raw_cases if isinstance(item, Mapping)
    ] if isinstance(raw_cases, list) else []

    class_map: dict[str, type[unittest.TestCase]] = {}
    if file_path_raw == "__auto_contract__":
        class_map[AutoContractTestCase.__name__] = AutoContractTestCase
    else:
        try:
            mod = _load_test_module(Path(file_path_raw), 0)
            for cls in _iter_test_classes(mod):
                class_map[cls.__name__] = cls
        except BaseException as exc:
            return {
                "ok": False,
                "unit_error": f"{type(exc).__name__}: {exc}",
                "unit_traceback": traceback.format_exc(),
                "cases": [],
            }

    results: list[dict[str, object]] = []
    suite = unittest.TestSuite()
    meta_by_test_id: dict[int, Mapping[str, object]] = {}
    for spec in case_specs:
        cls_name = str(spec.get("class_name", ""))
        meth_name = str(spec.get("method_name", ""))
        node_id = str(spec.get("node_id", f"{cls_name}.{meth_name}"))
        kind_str = str(spec.get("kind", "Logical"))
        phase_str = str(spec.get("phase", "parallel"))
        reqs_raw = spec.get("requirements")
        reqs_list = [str(r) for r in reqs_raw] if isinstance(reqs_raw, list) else []

        target_cls = class_map.get(cls_name)
        if target_cls is None:
            results.append(
                {
                    "node_id": node_id,
                    "kind": kind_str,
                    "phase": phase_str,
                    "requirements": reqs_list,
                    "status": "error",
                    "duration_ms": 0.0,
                    "message": f"Test class '{cls_name}' not found during execution.",
                    "traceback": "",
                    "stdout": "",
                    "stderr": "",
                }
            )
            continue
        case_obj = target_cls(meth_name)
        meta_by_test_id[id(case_obj)] = spec
        suite.addTest(case_obj)

    unit_res = _UnitTestResult(meta_by_test_id)
    suite.run(unit_res)
    results.extend(unit_res.records)

    all_ok = all(r["status"] in ("passed", "skipped") for r in results)
    return {
        "ok": all_ok,
        "unit_error": "",
        "unit_traceback": "",
        "cases": results,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Worker 子行程 CLI 主入口（`--discover` 或 `--run-unit`）。"""
    warnings.simplefilter("error", ResourceWarning)
    parser = argparse.ArgumentParser(prog="dev-test-worker")
    mode_grp = parser.add_mutually_exclusive_group(required=True)
    mode_grp.add_argument("--discover", action="store_true")
    mode_grp.add_argument("--run-unit", action="store_true")
    parser.add_argument("--config", required=True)
    parser.add_argument("--out", required=True)
    ns = parser.parse_args(list(argv) if argv is not None else None)

    cfg_path = Path(str(ns.config))
    out_path = Path(str(ns.out))
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    if not isinstance(cfg, dict):
        sys.stderr.write("Worker config must be a JSON object.\n")
        return 2

    _bootstrap_worker_sys_path(
        sandbox_modules_dir=str(cfg["sandbox_modules_dir"]) if cfg.get("sandbox_modules_dir") else None,
        target_module=str(cfg.get("target_module", "")),
        dev_root=str(cfg.get("dev_root", "")),
        tests_dir=str(cfg["tests_dir"]) if cfg.get("tests_dir") else None,
    )
    payload = _run_discover(cfg) if ns.discover else _run_unit(cfg)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
