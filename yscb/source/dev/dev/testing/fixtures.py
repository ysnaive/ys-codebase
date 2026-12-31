"""Dev 2.0 三層測試基類（`LogicalTestFixture` / `WorkspaceTestFixture` / `CleanRoomTestFixture`）。

職責邊界：
- 全三層基類於 `setUp()` 一律強制驗證 `dev test` Worker 派發上下文（禁止裸跑繞過 Core 守門）。
- 自動執行三軸元資料解析、`TestRequirementGate`、分層超時驗證、`gc.collect()` 資源檢核
  與基於 `unittest.TestResult` 之自動沙盒清理／失敗現場保留（徹底淘汰 `mark_passed()`）。
"""

from __future__ import annotations

import functools
import gc
import importlib
import itertools
import json
from pathlib import Path
import sys
import tempfile
import time
from typing import Callable, ClassVar, Mapping, Optional, Sequence, TypeVar
import unittest
import zipfile
import zlib

from core.surface.sdk import ErrorCode, Module, TaskOutcome, YscbError
from core.surface.sdk.advanced import ErrorDetail, InMemoryModule, JsonValue, YscbClient

from .assertions import (
    assert_cli_fail,
    assert_cli_ok,
    assert_dataclass_equal,
    assert_outcome_error,
    assert_outcome_ok,
    assert_yscb_error,
)
from .requirements import (
    DEFAULT_TEST_TIMEOUT_MS,
    ParametrizeSpec,
    TestMetadata,
    TestRequirement,
    TestRequirementGate,
    copy_test_declarations,
    e2e_test,
    get_parametrize_specs,
    requires,
    resolve_test_metadata,
)
from .sandbox import (
    CleanRoomEnv,
    CliRunResult,
    SandboxEnv,
    SandboxSecurityError,
    WorkerContext,
    build_python_cli_argv,
    build_sandbox_env,
    clone_sandbox_dir,
    require_worker_context,
    run_isolated_subprocess,
    safe_rmtree_sandbox,
)

_T = TypeVar("_T")


def _case_dir_tag(cls_name: str, method_name: str) -> str:
    """以精簡 8 碼 CRC32 雜湊生成沙盒暫存目錄標籤，避免 Windows MAX_PATH (260) 溢位。"""
    return f"{zlib.crc32(f'{cls_name}_{method_name}'.encode('utf-8')) & 0xFFFFFFFF:08x}"


def _make_parametrized_wrapper(
    orig_fn: Callable[..., object],
    bound_kwargs: Mapping[str, object],
    new_name: str,
) -> Callable[..., object]:
    def _wrapped(self: object) -> object:
        return orig_fn(self, **bound_kwargs)

    functools.update_wrapper(_wrapped, orig_fn)
    _wrapped.__name__ = new_name
    _wrapped.__qualname__ = new_name
    copy_test_declarations(orig_fn, _wrapped)
    return _wrapped


def _expand_parametrized_methods(cls: type[object]) -> None:
    """於類別建立完成後展開全部 `@parametrize` 方法，確保外層三軸裝飾器順序無關。"""
    to_expand: list[tuple[str, Callable[..., object], tuple[ParametrizeSpec, ...]]] = []
    for attr_name in tuple(cls.__dict__.keys()):
        raw_obj = cls.__dict__[attr_name]
        if not callable(raw_obj):
            continue
        specs = get_parametrize_specs(raw_obj)
        if specs:
            to_expand.append((attr_name, raw_obj, specs))
    for base_name, orig_fn, specs in to_expand:
        delattr(cls, base_name)
        value_lists = [list(zip(spec.ids, spec.argvalues)) for spec in specs]
        arg_groups = [spec.argnames for spec in specs]
        used_names: dict[str, int] = {}
        for combo in itertools.product(*value_lists):
            id_parts: list[str] = []
            kwargs: dict[str, object] = {}
            for names, (case_id, row_vals) in zip(arg_groups, combo):
                id_parts.append(case_id)
                for arg_k, arg_v in zip(names, row_vals):
                    kwargs[arg_k] = arg_v
            joined_id = "-".join(id_parts)
            cand_name = f"{base_name}[{joined_id}]"
            dup_count = used_names.get(cand_name, 0)
            used_names[cand_name] = dup_count + 1
            if dup_count > 0:
                cand_name = f"{base_name}[{joined_id}#{dup_count}]"
            wrapper = _make_parametrized_wrapper(orig_fn, kwargs, cand_name)
            setattr(cls, cand_name, wrapper)


class LogicalTestFixture(unittest.TestCase):
    """層級 0 邏輯測試基類（零工作台沙盒拷貝；僅建輕量 `temp_dir` 並強制 `dev test` 派發守門）。"""

    default_timeout_ms: ClassVar[int] = DEFAULT_TEST_TIMEOUT_MS
    temp_dir: Path
    _worker_ctx: WorkerContext
    _resolved_meta: TestMetadata
    _resolved_timeout_ms: int
    _ephemeral_dirs: list[Path]

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        _expand_parametrized_methods(cls)

    def run(self, result: Optional[unittest.TestResult] = None) -> Optional[unittest.TestResult]:
        """攔截 `unittest.TestResult` 成敗裁決，通過自動刪除暫存目錄、失敗保留除錯現場。"""
        eff_result = result if result is not None else self.defaultTestResult()
        before_bad = len(eff_result.failures) + len(eff_result.errors) + len(eff_result.unexpectedSuccesses)
        self._ephemeral_dirs = []
        keep_all = False
        try:
            super().run(eff_result)
            if hasattr(self, "_worker_ctx"):
                keep_all = self._worker_ctx.keep_sandbox
        finally:
            after_bad = len(eff_result.failures) + len(eff_result.errors) + len(eff_result.unexpectedSuccesses)
            failed = after_bad > before_bad
            if not failed and not keep_all:
                for path_dir in self._ephemeral_dirs:
                    try:
                        safe_rmtree_sandbox(path_dir)
                    except OSError as exc:
                        sys.stderr.write(
                            f"[dev.testing] Warning: failed to remove ephemeral sandbox '{path_dir}': {exc}\n"
                        )
        return eff_result

    def setUp(self) -> None:
        """驗證 `dev test` 派發上下文、執行 `TestRequirementGate` 並建立單測輕量 `self.temp_dir`。"""
        super().setUp()
        self._worker_ctx = require_worker_context()
        self._resolved_meta = resolve_test_metadata(
            type(self),
            self._testMethodName,
            default_timeout_ms=self.default_timeout_ms,
        )
        self._resolved_timeout_ms = self._resolved_meta.timeout_ms
        self._worker_ctx.temp_root.mkdir(parents=True, exist_ok=True)
        status, reason = TestRequirementGate.evaluate(
            self._resolved_meta,
            network_enabled=self._worker_ctx.network_enabled,
            probe_dir=self._worker_ctx.temp_root,
            venv_ready=self._worker_ctx.tier1_env_ready,
        )
        if status == "FAIL":
            self.fail(reason)
        if status == "SKIP":
            self.skipTest(reason)
        case_tag = _case_dir_tag(type(self).__name__, self._testMethodName)
        self.temp_dir = Path(tempfile.mkdtemp(prefix=f"t_{case_tag}_", dir=str(self._worker_ctx.temp_root)))
        self._ephemeral_dirs.append(self.temp_dir)

    def _callTestMethod(self, method: Callable[[], object]) -> None:
        """執行測試方法並對 PASSED 測項檢核分層超時預算（超時轉為標準 FAIL）。"""
        t0 = time.perf_counter()
        method()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if self._resolved_timeout_ms > 0 and elapsed_ms > float(self._resolved_timeout_ms):
            self.fail(
                f"Test exceeded layered timeout budget: {elapsed_ms:.1f}ms > {self._resolved_timeout_ms}ms"
            )

    def tearDown(self) -> None:
        """觸發垃圾回收即時暴露未關閉控制代碼（搭配 `-W error::ResourceWarning`）。"""
        try:
            super().tearDown()
        finally:
            gc.collect()

    def assert_outcome_ok(self, outcome: TaskOutcome[_T], msg: str = "") -> _T:
        """斷言 `TaskOutcome` 成功並回傳強型別值。"""
        return assert_outcome_ok(self, outcome, msg=msg)

    def assert_outcome_error(
        self,
        outcome: TaskOutcome[object],
        expected_code: Optional[ErrorCode] = None,
        *,
        contains: Optional[str] = None,
        msg: str = "",
    ) -> ErrorDetail:
        """斷言 `TaskOutcome` 失敗並選配檢核錯誤碼與訊息。"""
        return assert_outcome_error(self, outcome, expected_code, contains=contains, msg=msg)

    def assert_yscb_error(
        self,
        fn: Callable[[], object],
        expected_code: Optional[ErrorCode] = None,
        *,
        contains: Optional[str] = None,
    ) -> YscbError:
        """斷言呼叫 `fn()` 拋出 `YscbError` 並選配檢核錯誤碼與訊息。"""
        return assert_yscb_error(self, fn, expected_code, contains=contains)

    def assert_cli_ok(
        self,
        result: CliRunResult,
        *,
        stdout_contains: Optional[str] = None,
        msg: str = "",
    ) -> CliRunResult:
        """斷言子行程 CLI 退出碼為 0 且未逾時。"""
        return assert_cli_ok(self, result, stdout_contains=stdout_contains, msg=msg)

    def assert_cli_fail(
        self,
        result: CliRunResult,
        *,
        expected_exit: Optional[int] = None,
        stderr_contains: Optional[str] = None,
        msg: str = "",
    ) -> CliRunResult:
        """斷言子行程 CLI 回傳非零退出碼。"""
        return assert_cli_fail(
            self,
            result,
            expected_exit=expected_exit,
            stderr_contains=stderr_contains,
            msg=msg,
        )

    def assert_dataclass_equal(
        self,
        actual: object,
        expected: object,
        *,
        ignore_fields: Sequence[str] = (),
        msg: str = "",
    ) -> None:
        """逐欄位比對同型 `@dataclass` 實例。"""
        assert_dataclass_equal(self, actual, expected, ignore_fields=ignore_fields, msg=msg)


@requires(TestRequirement.WORKSPACE)
class WorkspaceTestFixture(LogicalTestFixture):
    """層級 1 閉包模板工作台沙盒基類（預設同檔共用 Worker 沙盒；`ISOLATED_SANDBOX` 單測複製專屬複本）。"""

    sandbox: SandboxEnv

    def setUp(self) -> None:
        """綁定 Worker 沙盒或於 `ISOLATED_SANDBOX` 模式下自模板建立單測專屬複本。"""
        super().setUp()
        if TestRequirement.ISOLATED_SANDBOX in self._resolved_meta.requirements:
            if self._worker_ctx.template_dir is None or not self._worker_ctx.template_dir.is_dir():
                raise SandboxSecurityError("ISOLATED_SANDBOX requires a valid template sandbox directory.")
            case_tag = _case_dir_tag(type(self).__name__, self._testMethodName)
            iso_root = Path(tempfile.mkdtemp(prefix=f"i_{case_tag}_", dir=str(self._worker_ctx.temp_root)))
            self.sandbox = clone_sandbox_dir(self._worker_ctx.template_dir, iso_root)
            self._ephemeral_dirs.append(iso_root)
        else:
            if self._worker_ctx.worker_sandbox_dir is None or not self._worker_ctx.worker_sandbox_dir.is_dir():
                raise SandboxSecurityError("WorkspaceTestFixture requires a provisioned worker sandbox directory.")
            self.sandbox = build_sandbox_env(self._worker_ctx.worker_sandbox_dir)

    def client(self, *extra_modules: Module | InMemoryModule) -> YscbClient:
        """開啟綁定當前沙盒之 `YscbClient.local`（按需延遲載入 `core.surface.bootstrap`）並自動註冊 `addCleanup(close)` 防資源洩漏。"""
        if "core.surface.bootstrap" not in sys.modules:
            importlib.import_module("core.surface.bootstrap")
        cli = YscbClient.local(self.sandbox.yscb_root_host_path, *extra_modules)
        self.addCleanup(cli.close)
        return cli

    def run_cli(
        self,
        args: Sequence[str],
        *,
        timeout_sec: float = 60.0,
        env: Optional[Mapping[str, str]] = None,
        cwd: Optional[Path] = None,
    ) -> CliRunResult:
        """於沙盒環境執行 `yscb.py --host-dir=<sandbox/host> ...` 子行程指令。"""
        yscb_script = self.sandbox.host_dir / "yscb.py"
        if not yscb_script.is_file():
            raise SandboxSecurityError(f"Sandbox launcher script missing: '{yscb_script}'.")
        eff_cwd = cwd if cwd is not None else self.sandbox.project_dir
        full_args = (f"--host-dir={self.sandbox.host_dir}", *(str(a) for a in args))
        return run_isolated_subprocess(
            build_python_cli_argv(
                yscb_script,
                full_args,
                python_exe=self._worker_ctx.host_python or sys.executable,
            ),
            cwd=eff_cwd,
            timeout_sec=timeout_sec,
            network_enabled=self._worker_ctx.network_enabled,
            extra_env=env,
        )

    def set_module_config(
        self,
        module_id: str,
        data: Mapping[str, JsonValue],
        *,
        local: bool = False,
    ) -> Path:
        """於沙盒寫入指定模組之專案或本機 JSON 組態檔。"""
        cfg_dir = (
            self.sandbox.yscb_root / "config.local" / module_id
            if local
            else self.sandbox.yscb_root / "config" / module_id
        )
        cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg_file = cfg_dir / ("config.local.json" if local else "config.project.json")
        cfg_file.write_text(json.dumps(dict(data), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return cfg_file

    def create_mock_source_module(
        self,
        module_id: str,
        *,
        version: str = "0.1.0.0",
        entry_source: Optional[str] = None,
        manifest_extra: Optional[Mapping[str, JsonValue]] = None,
    ) -> Path:
        """於沙盒 `.yscb/source/<module_id>/` 建立標準 Core 2.0 模擬源碼模組。"""
        mod_dir = self.sandbox.yscb_root / "source" / module_id
        mod_dir.mkdir(parents=True, exist_ok=True)
        manifest: dict[str, JsonValue] = {
            "schema_version": 2,
            "id": module_id,
            "version": version,
            "description": f"Mock source module {module_id}",
            "entry": "module_entry.py",
            "dependencies": {"core": ">=2.0.0.0"},
            "optional": {},
            "pip_dependencies": {},
        }
        if manifest_extra is not None:
            for k, v in manifest_extra.items():
                manifest[str(k)] = v
        (mod_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        default_entry = (
            "from __future__ import annotations\n"
            "from core.surface.sdk import Module, SecurityTier, TaskContext, task\n\n"
            "class MockModule(Module):\n"
            f'    id = "{module_id}"\n'
            f'    description = "Mock module {module_id}"\n\n'
            '    @task(cli=("ping",), summary="Ping mock module", security=SecurityTier.SAFE)\n'
            "    def ping(self, ctx: TaskContext) -> str:\n"
            "        _ = ctx\n"
            '        return "pong"\n'
        )
        (mod_dir / "module_entry.py").write_text(
            entry_source if entry_source is not None else default_entry,
            encoding="utf-8",
        )
        (mod_dir / "README.md").write_text(
            f"# `{module_id}`\n\nMock source module {module_id}.\n",
            encoding="utf-8",
        )
        return mod_dir

    def create_mock_package(
        self,
        module_id: str,
        *,
        version: str = "0.1.0.0",
        files: Optional[Mapping[str, str | bytes]] = None,
    ) -> Path:
        """於沙盒 `provider/<module_id>/<version>.zip` 產出可供安裝測試之模擬封包。"""
        pkg_dir = self.sandbox.provider_dir / module_id
        pkg_dir.mkdir(parents=True, exist_ok=True)
        zip_path = pkg_dir / f"{version}.zip"
        default_files: dict[str, bytes] = {
            "manifest.json": (
                json.dumps(
                    {
                        "schema_version": 2,
                        "id": module_id,
                        "version": version,
                        "description": f"Mock package {module_id}",
                        "entry": "module_entry.py",
                        "dependencies": {"core": ">=2.0.0.0"},
                        "optional": {},
                        "pip_dependencies": {},
                    },
                    indent=2,
                )
                + "\n"
            ).encode("utf-8"),
        }
        if files is not None:
            for rel_p, raw_content in files.items():
                default_files[rel_p] = raw_content.encode("utf-8") if isinstance(raw_content, str) else raw_content
        with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arc in sorted(default_files.keys()):
                zf.writestr(arc, default_files[arc])
        return zip_path


@e2e_test(reason="Clean-room end-to-end deployment test")
@requires(TestRequirement.CLEAN_ROOM | TestRequirement.SUBPROCESS)
class CleanRoomTestFixture(LogicalTestFixture):
    """層級 2 100% 空白目錄端對端部署測試基類（不拷貝宿主，由測試內自行執行部署與驗收）。"""

    clean_room: CleanRoomEnv

    def setUp(self) -> None:
        """建立全新空白目錄並注入唯讀啟動器與建置封包索引。"""
        super().setUp()
        self._worker_ctx.clean_room_root.mkdir(parents=True, exist_ok=True)
        case_tag = _case_dir_tag(type(self).__name__, self._testMethodName)
        cr_dir = Path(tempfile.mkdtemp(prefix=f"c_{case_tag}_", dir=str(self._worker_ctx.clean_room_root)))
        self._ephemeral_dirs.append(cr_dir)
        self.clean_room = CleanRoomEnv(
            root_dir=cr_dir,
            launcher_script=self._worker_ctx.launcher_script,
            built_archives=self._worker_ctx.built_archives,
        )

    def run_yscb(
        self,
        args: Sequence[str],
        *,
        cwd: Optional[Path] = None,
        timeout_sec: float = 120.0,
        env: Optional[Mapping[str, str]] = None,
    ) -> CliRunResult:
        """於空白目錄內執行 `yscb.py` 啟動器指令（未顯式提供 `--host-dir` 時強制注入 `--host-dir=<clean_room.root_dir>` 防宿主穿透）。"""
        if self.clean_room.launcher_script is None or not self.clean_room.launcher_script.is_file():
            raise SandboxSecurityError("CleanRoomTestFixture requires host yscb.py launcher_script.")
        eff_cwd = cwd if cwd is not None else self.clean_room.root_dir
        raw_args = tuple(str(a) for a in args)
        has_host_dir = any(a == "--host-dir" or a.startswith("--host-dir=") for a in raw_args)
        full_args = raw_args if has_host_dir else (f"--host-dir={self.clean_room.root_dir}", *raw_args)
        return run_isolated_subprocess(
            build_python_cli_argv(
                self.clean_room.launcher_script,
                full_args,
                python_exe=self._worker_ctx.host_python or sys.executable,
            ),
            cwd=eff_cwd,
            timeout_sec=timeout_sec,
            network_enabled=self._worker_ctx.network_enabled,
            extra_env=env,
        )
