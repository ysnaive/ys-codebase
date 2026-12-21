"""Dev 2.0 隔離測試 Worker 上下文守門、二層沙盒值物件與子行程執行輔助器。

職責邊界：僅於 `dev test` 派發之隔離 Worker 子行程執行；負責強制驗證 Worker 上下文
（禁止裸跑繞過 Core 守門）、封裝層級 1 `SandboxEnv` 與層級 2 `CleanRoomEnv`，
以及在測試內執行受控 CLI / 啟動器子行程（自動注入 YSCB_TEST_SANDBOX=1）。
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Final, Mapping, Optional, Sequence

from core.surface.sdk import HostPath

WORKER_CONTEXT_ENV_KEY: Final[str] = "YSCB_DEV_TEST_WORKER_CONTEXT_FILE"
_STRIP_SUBPROCESS_ENV_PREFIXES: Final[tuple[str, ...]] = ("PYTHON", "PIP_", "_YSCB_")
_STRIP_SUBPROCESS_ENV_KEYS: Final[frozenset[str]] = frozenset(
    {"VIRTUAL_ENV", "__PYVENV_LAUNCHER__", WORKER_CONTEXT_ENV_KEY}
)


class SandboxSecurityError(RuntimeError):
    """未經 `dev test` 派發上下文啟動測試基類或沙盒邊界遭破壞時拋出。"""


@dataclass(frozen=True, slots=True)
class WorkerContext:
    """由 `dev test` 主行程透過唯讀 JSON 檔案交握至隔離 Worker 之執行上下文。"""

    token: str
    target_module: str
    run_id: str
    temp_root: Path
    template_dir: Optional[Path]
    worker_sandbox_dir: Optional[Path]
    clean_room_root: Path
    launcher_script: Optional[Path]
    built_archives: Mapping[str, Path]
    keep_sandbox: bool
    network_enabled: bool
    dev_root: Path
    host_python: str = ""
    tier1_env_ready: bool = False


@dataclass(frozen=True, slots=True)
class SandboxEnv:
    """層級 1 工作台沙盒結構化路徑集合（零 `os.getcwd()` 依賴）。"""

    root_dir: Path
    host_dir: Path
    yscb_root: Path
    project_dir: Path
    provider_dir: Path

    @property
    def host_path(self) -> HostPath:
        """回傳沙盒宿主根目錄之不可變 `HostPath`。"""
        return HostPath(str(self.host_dir))

    @property
    def yscb_root_host_path(self) -> HostPath:
        """回傳沙盒 `.yscb` 根目錄之不可變 `HostPath`。"""
        return HostPath(str(self.yscb_root))

    @property
    def project_host_path(self) -> HostPath:
        """回傳沙盒專案工作目錄之不可變 `HostPath`。"""
        return HostPath(str(self.project_dir))


@dataclass(frozen=True, slots=True)
class CleanRoomEnv:
    """層級 2 空白目錄 E2E 部署沙盒結構化路徑集合。"""

    root_dir: Path
    launcher_script: Optional[Path]
    built_archives: Mapping[str, Path]

    @property
    def root_host_path(self) -> HostPath:
        """回傳空白部署目錄之不可變 `HostPath`。"""
        return HostPath(str(self.root_dir))


@dataclass(frozen=True, slots=True)
class CliRunResult:
    """測試內執行子行程 CLI 指令後回傳之結構化結果。"""

    returncode: int
    stdout: str
    stderr: str
    duration_ms: float
    timed_out: bool
    argv: tuple[str, ...]


def build_sandbox_env(sandbox_root: Path) -> SandboxEnv:
    """依據標準沙盒根目錄建立 `SandboxEnv` 值物件。"""
    host_dir = sandbox_root / "host"
    return SandboxEnv(
        root_dir=sandbox_root,
        host_dir=host_dir,
        yscb_root=host_dir / ".yscb",
        project_dir=sandbox_root / "project",
        provider_dir=sandbox_root / "provider",
    )


def clone_sandbox_dir(src_root: Path, dst_root: Path) -> SandboxEnv:
    """自模板沙盒建立完整獨立複本（供 `ISOLATED_SANDBOX` 單測使用）。"""
    if dst_root.exists():
        shutil.rmtree(dst_root)
    shutil.copytree(src_root, dst_root, symlinks=False)
    return build_sandbox_env(dst_root)


def require_worker_context() -> WorkerContext:
    """強制驗證並載入 `dev test` 派發之 `WorkerContext`；未透過 `dev test` 執行即拋 `SandboxSecurityError`。"""
    ctx_file_raw = os.environ.get(WORKER_CONTEXT_ENV_KEY, "").strip()
    if not ctx_file_raw:
        raise SandboxSecurityError(
            "Direct test execution outside 'yscb dev test' is forbidden. "
            "Run tests via 'yscb dev test <module>' to enforce Core dispatch and sandbox isolation."
        )
    ctx_path = Path(ctx_file_raw)
    if not ctx_path.is_file():
        raise SandboxSecurityError(f"Invalid dev test worker context file: '{ctx_path}'.")
    try:
        raw_obj = json.loads(ctx_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SandboxSecurityError(f"Failed to parse dev test worker context: {exc}") from exc
    if not isinstance(raw_obj, dict):
        raise SandboxSecurityError("Dev test worker context payload must be a JSON object.")
    token = raw_obj.get("token")
    target_mod = raw_obj.get("target_module")
    run_id = raw_obj.get("run_id")
    temp_root_s = raw_obj.get("temp_root")
    clean_room_s = raw_obj.get("clean_room_root")
    dev_root_s = raw_obj.get("dev_root")
    if not all(isinstance(v, str) and v.strip() for v in (token, target_mod, run_id, temp_root_s, clean_room_s, dev_root_s)):
        raise SandboxSecurityError("Dev test worker context is missing mandatory fields.")
    tpl_raw = raw_obj.get("template_dir")
    ws_raw = raw_obj.get("worker_sandbox_dir")
    launcher_raw = raw_obj.get("launcher_script")
    raw_archives = raw_obj.get("built_archives")
    archives: dict[str, Path] = {}
    if isinstance(raw_archives, dict):
        for k, v in raw_archives.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                archives[k] = Path(v)
    raw_host_py = raw_obj.get("host_python")
    host_py_str = raw_host_py.strip() if isinstance(raw_host_py, str) else ""
    return WorkerContext(
        token=str(token),
        target_module=str(target_mod),
        run_id=str(run_id),
        temp_root=Path(str(temp_root_s)),
        template_dir=Path(tpl_raw) if isinstance(tpl_raw, str) and tpl_raw.strip() else None,
        worker_sandbox_dir=Path(ws_raw) if isinstance(ws_raw, str) and ws_raw.strip() else None,
        clean_room_root=Path(str(clean_room_s)),
        launcher_script=Path(launcher_raw) if isinstance(launcher_raw, str) and launcher_raw.strip() else None,
        built_archives=archives,
        keep_sandbox=bool(raw_obj.get("keep_sandbox", False)),
        network_enabled=bool(raw_obj.get("network_enabled", False)),
        dev_root=Path(str(dev_root_s)),
        host_python=host_py_str,
        tier1_env_ready=bool(raw_obj.get("tier1_env_ready", False)),
    )


def build_clean_subprocess_env(
    *,
    network_enabled: bool = False,
    extra_env: Optional[Mapping[str, str]] = None,
) -> dict[str, str]:
    """建構測試子行程專用隔離環境變數（強制注入 YSCB_TEST_SANDBOX=1；離線軌道注入 YSCB_OFFLINE=1）。"""
    out: dict[str, str] = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if ku in _STRIP_SUBPROCESS_ENV_KEYS or ku.startswith(_STRIP_SUBPROCESS_ENV_PREFIXES):
            continue
        if ku.startswith("YSCB_"):
            continue
        out[k] = v
    out["PYTHONUTF8"] = "1"
    out["PYTHONDONTWRITEBYTECODE"] = "1"
    out["PYTHONNOUSERSITE"] = "1"
    out["YSCB_TEST_SANDBOX"] = "1"
    if not network_enabled:
        out["YSCB_OFFLINE"] = "1"
    if extra_env is not None:
        for ek, ev in extra_env.items():
            out[str(ek)] = str(ev)
    return out


def run_isolated_subprocess(
    argv: Sequence[str],
    *,
    cwd: Path,
    timeout_sec: float = 60.0,
    network_enabled: bool = False,
    extra_env: Optional[Mapping[str, str]] = None,
) -> CliRunResult:
    """於測試 Worker 內執行受控子行程並回傳結構化 `CliRunResult`（零 `os.getcwd()` 依賴）。"""
    cmd = tuple(str(seg) for seg in argv)
    env = build_clean_subprocess_env(network_enabled=network_enabled, extra_env=extra_env)
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            timeout=timeout_sec if timeout_sec > 0.0 else None,
            check=False,
        )
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return CliRunResult(
            returncode=int(proc.returncode),
            stdout=proc.stdout.decode("utf-8", errors="replace"),
            stderr=proc.stderr.decode("utf-8", errors="replace"),
            duration_ms=duration_ms,
            timed_out=False,
            argv=cmd,
        )
    except subprocess.TimeoutExpired as exc:
        duration_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        raw_out = exc.stdout if isinstance(exc.stdout, bytes) else (
            exc.stdout.encode("utf-8", errors="replace") if isinstance(exc.stdout, str) else b""
        )
        raw_err = exc.stderr if isinstance(exc.stderr, bytes) else (
            exc.stderr.encode("utf-8", errors="replace") if isinstance(exc.stderr, str) else b""
        )
        return CliRunResult(
            returncode=-1,
            stdout=raw_out.decode("utf-8", errors="replace"),
            stderr=raw_err.decode("utf-8", errors="replace"),
            duration_ms=duration_ms,
            timed_out=True,
            argv=cmd,
        )


def build_python_cli_argv(
    script_path: Path,
    args: Sequence[str],
    *,
    python_exe: Optional[str] = None,
) -> tuple[str, ...]:
    """組裝標準 UTF-8 無位元碼快取之 `yscb.py` 子行程命令列參數（可指定宿主純 stdlib Python）。"""
    exe = python_exe.strip() if isinstance(python_exe, str) and python_exe.strip() else sys.executable
    return (
        exe,
        "-X",
        "utf8",
        "-B",
        "-W",
        "error::ResourceWarning",
        str(script_path),
        *(str(a) for a in args),
    )
