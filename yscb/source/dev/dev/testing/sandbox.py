"""Dev 2.0 隔離測試 Worker 上下文守門、二層沙盒值物件與子行程執行輔助器。

職責邊界：僅於 `dev test` 派發之隔離 Worker 子行程執行；負責強制驗證 Worker 上下文
（禁止裸跑繞過 Core 守門）、封裝層級 1 `SandboxEnv` 與層級 2 `CleanRoomEnv`，
以及在測試內執行受控 CLI / 啟動器子行程（自動注入 YSCB_TEST_SANDBOX=1）。
"""

from __future__ import annotations

from dataclasses import dataclass
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import sysconfig
import time
from typing import Final, Mapping, Optional, Sequence
import zipfile

from core.surface.sdk import HostPath
from core.surface.sdk.advanced import JsonValue, is_stat_symlink_or_reparse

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


def _is_symlink_or_reparse_path(path: Path) -> bool:
    """不跟隨連結檢查路徑是否為符號連結或 Windows 重解析點（含 Junction）。"""
    try:
        st = os.lstat(str(path))
    except OSError:
        return False
    return is_stat_symlink_or_reparse(st)


def _unlink_reparse_safe(raw_path: str) -> None:
    """安全解除單一符號連結或 Windows 目錄 Junction，絕不遞迴進入連結目標。"""
    try:
        os.unlink(raw_path)
    except FileNotFoundError:
        return
    except OSError:
        try:
            os.rmdir(raw_path)
        except FileNotFoundError:
            return


def safe_rmtree_sandbox(target_dir: Path) -> None:
    """後序迭代刪除沙盒目錄；遇符號連結或 Junction 僅解除連結本身，絕不觸碰宿主目標。"""
    raw_root = str(target_dir)
    try:
        root_st = os.lstat(raw_root)
    except FileNotFoundError:
        return
    if _is_symlink_or_reparse_path(target_dir) or not stat.S_ISDIR(root_st.st_mode):
        _unlink_reparse_safe(raw_root)
        return

    stack: list[tuple[str, bool]] = [(raw_root, False)]
    while stack:
        cur_dir, visited = stack.pop()
        if visited:
            try:
                os.rmdir(cur_dir)
            except FileNotFoundError:
                pass
            except PermissionError:
                try:
                    os.chmod(cur_dir, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
                    os.rmdir(cur_dir)
                except FileNotFoundError:
                    pass
            continue
        try:
            st_cur = os.lstat(cur_dir)
            if not (st_cur.st_mode & stat.S_IWRITE):
                os.chmod(cur_dir, stat.S_IMODE(st_cur.st_mode) | stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        except OSError:
            pass
        stack.append((cur_dir, True))
        try:
            with os.scandir(cur_dir) as entries_it:
                entries = list(entries_it)
        except FileNotFoundError:
            stack.pop()
            continue
        for ent in entries:
            ent_path = ent.path
            try:
                is_sym = ent.is_symlink() or _is_symlink_or_reparse_path(Path(ent_path))
                is_sub_dir = False if is_sym else ent.is_dir(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if is_sym:
                _unlink_reparse_safe(ent_path)
            elif is_sub_dir:
                stack.append((ent_path, False))
            else:
                try:
                    os.unlink(ent_path)
                except FileNotFoundError:
                    pass
                except PermissionError:
                    try:
                        os.chmod(ent_path, stat.S_IWRITE | stat.S_IREAD)
                        os.unlink(ent_path)
                    except FileNotFoundError:
                        pass


def clone_sandbox_dir(src_root: Path, dst_root: Path) -> SandboxEnv:
    """自模板沙盒建立完整獨立複本（供 `ISOLATED_SANDBOX` 單測使用，保留影子供享連結）。"""
    safe_rmtree_sandbox(dst_root)
    shutil.copytree(src_root, dst_root, symlinks=True)
    return build_sandbox_env(dst_root)


def fast_copy_host_tree(
    src_dir: Path,
    dst_dir: Path,
    *,
    skip_top_dirs: frozenset[str] = frozenset(),
    skip_rel_prefixes: tuple[str, ...] = (),
    skip_segments: frozenset[str] = frozenset({"__pycache__", ".git", ".pytest_cache"}),
    skip_suffixes: tuple[str, ...] = (".pyc", ".pyo"),
) -> int:
    """於暫存測試沙盒執行免雙 fsync 之高速目錄樹複製（剪枝排除段、跳過符號連結、維持目錄邊界）。"""
    if _is_symlink_or_reparse_path(src_dir) or _is_symlink_or_reparse_path(dst_dir):
        raise ValueError(f"Refusing symlink/reparse root in fast_copy_host_tree: {src_dir} -> {dst_dir}")
    dst_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    stack: list[tuple[Path, Path, str]] = [(src_dir, dst_dir, "")]
    while stack:
        cur_src, cur_dst, rel_prefix = stack.pop()
        cur_dst.mkdir(parents=True, exist_ok=True)
        with os.scandir(str(cur_src)) as entries_it:
            for ent in entries_it:
                name = ent.name
                if name in skip_segments:
                    continue
                if skip_top_dirs and not rel_prefix and name in skip_top_dirs:
                    continue
                rel_posix = f"{rel_prefix}/{name}" if rel_prefix else name
                if skip_rel_prefixes and any(rel_posix == p or rel_posix.startswith(f"{p}/") for p in skip_rel_prefixes):
                    continue
                ent_p = Path(ent.path)
                if ent.is_symlink() or _is_symlink_or_reparse_path(ent_p):
                    continue
                if ent.is_dir(follow_symlinks=False):
                    stack.append((ent_p, cur_dst / name, rel_posix))
                    continue
                if name.endswith(skip_suffixes):
                    continue
                shutil.copyfile(ent.path, str(cur_dst / name))
                copied += 1
    return copied


def fast_extract_zip_bytes(
    zip_bytes: bytes,
    dst_dir: Path,
    *,
    config_dst_dir: Optional[Path] = None,
) -> int:
    """免雙 fsync 解包 Zip 位元組至測試沙盒目錄（含嚴格 Zip Slip 守門與 configurable/*.tmpl 剝除）。"""
    if _is_symlink_or_reparse_path(dst_dir):
        raise ValueError(f"Refusing symlink/reparse destination in fast_extract_zip_bytes: {dst_dir}")
    dst_dir.mkdir(parents=True, exist_ok=True)
    created_dirs: set[Path] = {dst_dir}
    created_cfg_dirs: set[Path] = set()
    extracted = 0
    with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
        for info in zf.infolist():
            norm = info.filename.replace("\\", "/")
            if norm.endswith("/"):
                continue
            if not norm or norm.startswith("/") or ":" in norm:
                raise ValueError(f"Unsafe archive member path rejected: {info.filename!r}")
            pure = PurePosixPath(norm)
            if any(part in ("", ".", "..") for part in pure.parts):
                raise ValueError(f"Path traversal archive member rejected: {info.filename!r}")
            rel_posix = pure.as_posix()
            if config_dst_dir is not None and (rel_posix == "configurable" or rel_posix.startswith("configurable/")):
                sub_rel = rel_posix[len("configurable/") :] if rel_posix.startswith("configurable/") else ""
                if sub_rel.endswith(".tmpl") and len(sub_rel) > len(".tmpl"):
                    target_rel = sub_rel[: -len(".tmpl")]
                    if target_rel and not target_rel.endswith("/"):
                        cfg_target = config_dst_dir.joinpath(*PurePosixPath(target_rel).parts)
                        if not cfg_target.exists():
                            cfg_parent = cfg_target.parent
                            if cfg_parent not in created_cfg_dirs:
                                cfg_parent.mkdir(parents=True, exist_ok=True)
                                created_cfg_dirs.add(cfg_parent)
                            cfg_target.write_bytes(zf.read(info))
                continue
            out_path = dst_dir.joinpath(*pure.parts)
            out_parent = out_path.parent
            if out_parent not in created_dirs:
                out_parent.mkdir(parents=True, exist_ok=True)
                created_dirs.add(out_parent)
            out_path.write_bytes(zf.read(info))
            extracted += 1
    return extracted


def fast_materialize_shadow_venv(
    dst_env_dir: Path,
    *,
    metadata: Mapping[str, JsonValue],
    host_site_packages_dirs: Sequence[Path],
    host_python_path: Path,
) -> bool:
    """建立免子行程輕量影子 Tier 1 venv（POSIX 零拷貝 symlink 直譯器，失敗自動降級複製），不通過則回 False 走完整 EnvBuilder。"""
    is_win = sys.platform == "win32"
    bin_dir = dst_env_dir / ("Scripts" if is_win else "bin")
    if is_win:
        site_dir = dst_env_dir / "Lib" / "site-packages"
    else:
        purelib = sysconfig.get_path(
            "purelib",
            scheme="venv",
            vars={"base": str(dst_env_dir), "platbase": str(dst_env_dir)},
        )
        site_dir = (
            Path(purelib)
            if purelib
            else dst_env_dir / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
        )
    bin_dir.mkdir(parents=True, exist_ok=True)
    site_dir.mkdir(parents=True, exist_ok=True)

    if is_win:
        host_scripts = host_python_path.parent
        host_cfg = host_scripts.parent / "pyvenv.cfg"
        if not host_cfg.is_file() or not host_python_path.is_file():
            return False
        shutil.copy2(str(host_cfg), str(dst_env_dir / "pyvenv.cfg"))
        shutil.copy2(str(host_python_path), str(bin_dir / "python.exe"))
        for extra_name in ("pythonw.exe",):
            cand = host_scripts / extra_name
            if cand.is_file():
                shutil.copy2(str(cand), str(bin_dir / extra_name))
        with os.scandir(str(host_scripts)) as sc_it:
            for ent in sc_it:
                if ent.is_file() and ent.name.lower().endswith(".dll"):
                    shutil.copy2(ent.path, str(bin_dir / ent.name))
    else:
        try:
            raw_base_exe = sys._base_executable
        except AttributeError:
            raw_base_exe = ""
        base_exe = Path(raw_base_exe) if raw_base_exe else Path(sys.executable)
        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        cfg_txt = (
            f"home = {base_exe.parent}\n"
            "include-system-site-packages = false\n"
            f"version = {py_ver}\n"
            f"executable = {base_exe.resolve()}\n"
        )
        (dst_env_dir / "pyvenv.cfg").write_text(cfg_txt, encoding="utf-8")
        dst_py = bin_dir / "python"
        dst_py3 = bin_dir / "python3"
        try:
            os.symlink(str(base_exe), str(dst_py))
            os.symlink("python", str(dst_py3))
        except OSError:
            if dst_py.is_symlink() or dst_py.exists():
                _unlink_reparse_safe(str(dst_py))
            shutil.copy2(str(base_exe), str(dst_py))

    (dst_env_dir / ".yscb_env_meta.json").write_text(
        json.dumps(dict(metadata), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    pth_lines = "".join(f"import site; site.addsitedir({str(sp)!r})\n" for sp in host_site_packages_dirs)
    (site_dir / "_yscb_host_venv.pth").write_text(pth_lines, encoding="utf-8")
    return True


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
