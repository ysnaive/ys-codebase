"""Dev 2.0 測試框架三軸正交宣告系統、環境能力門禁與壓測／效能輔助原語。

職責邊界：
- 軸 1（種類與 Explicit 軌道防火牆）：`TestKind` 與 `@logical_test` / `@contract_test` /
  `@e2e_test` / `@stress_test` / `@perf_test` / `@manual_test`。
- 軸 2（環境能力聯集與獨佔鎖串行）：`TestRequirement(IntFlag)`、`@requires`、`@non_parallelizable`
  與 `TestRequirementGate`。
- 軸 3（順序無關分層超時與參數化）：`@test_timeout`、`@parametrize`、`resolve_test_metadata`、
  `StressTestGuard` 與 `PerformanceAssert`。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from enum import Enum, IntFlag
import inspect
import os
from pathlib import Path
import sys
import tempfile
import time
from typing import Callable, Final, Optional, Sequence, TypeVar, overload
import weakref

_T = TypeVar("_T")
_F = TypeVar("_F", bound=Callable[..., object])

DEFAULT_TEST_TIMEOUT_MS: Final[int] = 30_000
DEFAULT_STRESS_TIMEOUT_MS: Final[int] = 60_000


class TestKind(Enum):
    """測試種類分類（對標 YsLib.Testing 軌道防火牆）。"""

    LOGICAL = "Logical"
    CONTRACT = "Contract"
    E2E = "E2E"
    STRESS = "Stress"
    PERFORMANCE = "Performance"
    MANUAL = "Manual"


class TestRequirement(IntFlag):
    """測試環境能力旗標（沿類別 MRO 與覆寫鏈自動取聯集）。"""

    NONE = 0
    WORKSPACE = 1 << 0
    ISOLATED_SANDBOX = 1 << 1
    CLEAN_ROOM = 1 << 2
    SUBPROCESS = 1 << 3
    VENV = 1 << 4
    NETWORK = 1 << 5
    SYMLINK = 1 << 6
    WINDOWS = 1 << 7
    POSIX = 1 << 8


EXCLUSIVE_REQUIREMENTS: Final[TestRequirement] = TestRequirement.CLEAN_ROOM | TestRequirement.VENV
HEAVY_LOGICAL_CONFLICT_REQUIREMENTS: Final[TestRequirement] = (
    TestRequirement.CLEAN_ROOM | TestRequirement.NETWORK | TestRequirement.VENV
)
EXPLICIT_TEST_KINDS: Final[frozenset[TestKind]] = frozenset(
    {TestKind.E2E, TestKind.STRESS, TestKind.PERFORMANCE, TestKind.MANUAL}
)
SERIAL_TEST_KINDS: Final[frozenset[TestKind]] = frozenset(
    {TestKind.STRESS, TestKind.PERFORMANCE, TestKind.MANUAL}
)


@dataclass(frozen=True, slots=True)
class TestMetadata:
    """單一測試方法經三軸解析後之不可變元資料。"""

    kind: TestKind
    explicit: bool
    requirements: TestRequirement
    non_parallelizable: bool
    non_parallelizable_reason: str
    timeout_ms: int
    explicit_reason: str = ""

    @property
    def requirement_names(self) -> tuple[str, ...]:
        """回傳已啟用環境能力旗標之排序名稱清單。"""
        names: list[str] = []
        for flag in TestRequirement:
            if flag != TestRequirement.NONE and (flag in self.requirements):
                if flag.name is not None:
                    names.append(flag.name)
        return tuple(names)


@dataclass(frozen=True, slots=True)
class _KindDecl:
    kind: TestKind
    explicit: bool
    explicit_reason: str = ""
    stress_timeout_ms: Optional[int] = None


@dataclass(frozen=True, slots=True)
class _NonParallelDecl:
    reason: str = ""


@dataclass(frozen=True, slots=True)
class ParametrizeSpec:
    """`@parametrize` 附加於測試方法之延遲展開規格（由基類 `__init_subclass__` 統一展開）。"""

    argnames: tuple[str, ...]
    argvalues: tuple[tuple[object, ...], ...]
    ids: tuple[str, ...]


_KIND_META: weakref.WeakKeyDictionary[object, _KindDecl] = weakref.WeakKeyDictionary()
_REQS_META: weakref.WeakKeyDictionary[object, TestRequirement] = weakref.WeakKeyDictionary()
_NON_PAR_META: weakref.WeakKeyDictionary[object, _NonParallelDecl] = weakref.WeakKeyDictionary()
_TIMEOUT_META: weakref.WeakKeyDictionary[object, int] = weakref.WeakKeyDictionary()
_PARAM_META: weakref.WeakKeyDictionary[object, list[ParametrizeSpec]] = weakref.WeakKeyDictionary()


def _unwrap_chain(obj: object) -> list[object]:
    """沿 `__wrapped__` 鏈展開被標準庫裝飾器（如 `@unittest.skip`）包裝之底層函式。"""
    chain: list[object] = []
    seen: set[int] = set()
    cur: Optional[object] = obj
    for _ in range(16):
        if cur is None or id(cur) in seen:
            break
        seen.add(id(cur))
        chain.append(cur)
        try:
            nxt = inspect.getattr_static(cur, "__wrapped__")
        except AttributeError:
            break
        cur = nxt
    return chain


def copy_test_declarations(src: object, dst: object) -> None:
    """將來源方法（含 `__wrapped__` 鏈）之全部三軸宣告複製至展開後目標方法（確保 `@parametrize` 順序無關）。"""
    for item in reversed(_unwrap_chain(src)):
        kind_decl = _KIND_META.get(item)
        if kind_decl is not None:
            _KIND_META[dst] = kind_decl
        reqs_decl = _REQS_META.get(item)
        if reqs_decl is not None:
            _REQS_META[dst] = _REQS_META.get(dst, TestRequirement.NONE) | reqs_decl
        non_par = _NON_PAR_META.get(item)
        if non_par is not None:
            _NON_PAR_META[dst] = non_par
        tmo = _TIMEOUT_META.get(item)
        if tmo is not None:
            _TIMEOUT_META[dst] = tmo


def get_parametrize_specs(fn: object) -> tuple[ParametrizeSpec, ...]:
    """讀取函式（含 `__wrapped__` 鏈）上累積之 `@parametrize` 展開規格（依外層到內層順序）。"""
    collected: list[ParametrizeSpec] = []
    for item in _unwrap_chain(fn):
        specs = _PARAM_META.get(item)
        if specs:
            collected.extend(reversed(specs))
    return tuple(collected)


def logical_test(target: _T) -> _T:
    """標記測試類別或方法為日常快速邏輯測試（非 Explicit、預設平行）。"""
    _KIND_META[target] = _KindDecl(kind=TestKind.LOGICAL, explicit=False)
    return target


def contract_test(target: _T) -> _T:
    """標記測試類別或方法為契約驗證測試（非 Explicit、預設平行）。"""
    _KIND_META[target] = _KindDecl(kind=TestKind.CONTRACT, explicit=False)
    return target


@overload
def e2e_test(target: _T, *, reason: Optional[str] = None) -> _T: ...
@overload
def e2e_test(target: None = None, *, reason: Optional[str] = None) -> Callable[[_T], _T]: ...


def e2e_test(target: Optional[_T] = None, *, reason: Optional[str] = None) -> _T | Callable[[_T], _T]:
    """標記測試類別或方法為端對端 E2E 軌道（Explicit=True，預設日常跑測排除）。"""
    note = reason if reason is not None else "End-to-end test requires --e2e, --full, or --all-scopes"

    def _apply(obj: _T) -> _T:
        _KIND_META[obj] = _KindDecl(kind=TestKind.E2E, explicit=True, explicit_reason=note)
        return obj

    if target is not None:
        return _apply(target)
    return _apply


@overload
def stress_test(target: _T, *, timeout_ms: int = DEFAULT_STRESS_TIMEOUT_MS, reason: Optional[str] = None) -> _T: ...
@overload
def stress_test(
    target: None = None,
    *,
    timeout_ms: int = DEFAULT_STRESS_TIMEOUT_MS,
    reason: Optional[str] = None,
) -> Callable[[_T], _T]: ...


def stress_test(
    target: Optional[_T] = None,
    *,
    timeout_ms: int = DEFAULT_STRESS_TIMEOUT_MS,
    reason: Optional[str] = None,
) -> _T | Callable[[_T], _T]:
    """標記高壓併發／競態測試（Explicit=True、自動鎖串行、預設超時 60,000ms）。"""
    if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or timeout_ms < 0:
        raise ValueError(f"@stress_test timeout_ms must be non-negative int, got {timeout_ms!r}")
    note = reason if reason is not None else "Stress test requires --stress, --full, or --all-scopes"

    def _apply(obj: _T) -> _T:
        _KIND_META[obj] = _KindDecl(
            kind=TestKind.STRESS,
            explicit=True,
            explicit_reason=note,
            stress_timeout_ms=timeout_ms,
        )
        return obj

    if target is not None:
        return _apply(target)
    return _apply


@overload
def perf_test(target: _T, *, reason: Optional[str] = None) -> _T: ...
@overload
def perf_test(target: None = None, *, reason: Optional[str] = None) -> Callable[[_T], _T]: ...


def perf_test(target: Optional[_T] = None, *, reason: Optional[str] = None) -> _T | Callable[[_T], _T]:
    """標記效能基準測試（Explicit=True、自動鎖串行、--perf 軌道強制 0-skip）。"""
    note = reason if reason is not None else "Performance test requires --perf or --all-scopes"

    def _apply(obj: _T) -> _T:
        _KIND_META[obj] = _KindDecl(kind=TestKind.PERFORMANCE, explicit=True, explicit_reason=note)
        return obj

    if target is not None:
        return _apply(target)
    return _apply


@overload
def manual_test(target: _T, *, reason: Optional[str] = None) -> _T: ...
@overload
def manual_test(target: None = None, *, reason: Optional[str] = None) -> Callable[[_T], _T]: ...


def manual_test(target: Optional[_T] = None, *, reason: Optional[str] = None) -> _T | Callable[[_T], _T]:
    """標記人工／探索驗證測試（Explicit=True、僅 --manual 顯式啟用，--full/--all-scopes 皆排除）。"""
    note = reason if reason is not None else "Manual test requires explicit --manual opt-in"

    def _apply(obj: _T) -> _T:
        _KIND_META[obj] = _KindDecl(kind=TestKind.MANUAL, explicit=True, explicit_reason=note)
        return obj

    if target is not None:
        return _apply(target)
    return _apply


def requires(requirement: TestRequirement) -> Callable[[_T], _T]:
    """宣告測試類別或方法所需環境能力（重複疊加與沿繼承鏈自動取聯集 |=）。"""
    if not isinstance(requirement, TestRequirement):
        raise ValueError(f"@requires expects TestRequirement flag, got {requirement!r}")

    def _apply(obj: _T) -> _T:
        _REQS_META[obj] = _REQS_META.get(obj, TestRequirement.NONE) | requirement
        return obj

    return _apply


@overload
def non_parallelizable(target: _T, *, reason: str = "") -> _T: ...
@overload
def non_parallelizable(target: None = None, *, reason: str = "") -> Callable[[_T], _T]: ...


def non_parallelizable(target: Optional[_T] = None, *, reason: str = "") -> _T | Callable[[_T], _T]:
    """強制測試類別或方法歸入 Serial Phase 單線程循序執行（與裝飾器順序無關）。"""

    def _apply(obj: _T) -> _T:
        _NON_PAR_META[obj] = _NonParallelDecl(reason=reason.strip())
        return obj

    if target is not None:
        return _apply(target)
    return _apply


def test_timeout(timeout_ms: int) -> Callable[[_T], _T]:
    """宣告測試超時預算（毫秒；<= 0 表示明確停用超時，優先級高於 @stress_test 與基類預設）。"""
    if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int):
        raise ValueError(f"@test_timeout requires int milliseconds, got {timeout_ms!r}")

    def _apply(obj: _T) -> _T:
        _TIMEOUT_META[obj] = timeout_ms
        return obj

    return _apply


def parametrize(
    argnames: str | Sequence[str],
    argvalues: Sequence[object],
    *,
    ids: Optional[Sequence[str]] = None,
) -> Callable[[_F], _F]:
    """純標準庫輕量參數化裝飾器（延遲於 LogicalTestFixture.__init_subclass__ 展開為 test_<name>[<id>]）。"""
    if isinstance(argnames, str):
        parsed_names = tuple(part.strip() for part in argnames.split(",") if part.strip())
    else:
        parsed_names = tuple(str(part).strip() for part in argnames if str(part).strip())
    if not parsed_names:
        raise ValueError("@parametrize requires at least one parameter name.")
    rows: list[tuple[object, ...]] = []
    for raw_val in argvalues:
        if len(parsed_names) == 1:
            rows.append((raw_val,))
        else:
            if not isinstance(raw_val, (tuple, list)) or len(raw_val) != len(parsed_names):
                raise ValueError(
                    f"@parametrize expected {len(parsed_names)}-item sequence for {parsed_names}, got {raw_val!r}"
                )
            rows.append(tuple(raw_val))
    if not rows:
        raise ValueError("@parametrize argvalues must be non-empty.")
    if ids is not None:
        clean_ids = tuple(str(item) for item in ids)
        if len(clean_ids) != len(rows):
            raise ValueError(f"@parametrize ids length ({len(clean_ids)}) must match argvalues ({len(rows)}).")
    else:
        clean_ids = tuple(
            "-".join(str(v) for v in row) if len(row) > 1 else str(row[0])
            for row in rows
        )
    spec = ParametrizeSpec(argnames=parsed_names, argvalues=tuple(rows), ids=clean_ids)

    def _apply(fn: _F) -> _F:
        _PARAM_META.setdefault(fn, []).append(spec)
        return fn

    return _apply


def _iter_overridden_methods(cls: type[object], method_name: str) -> list[object]:
    """依 MRO 由最外層子類到基類收集所有定義 `method_name` 之函式物件（含 `__wrapped__` 鏈）。"""
    seen_ids: set[int] = set()
    methods: list[object] = []
    for base in cls.__mro__:
        try:
            raw = inspect.getattr_static(base, method_name)
        except AttributeError:
            continue
        if isinstance(raw, (staticmethod, classmethod)):
            raw = raw.__func__
        for unwrapped in _unwrap_chain(raw):
            obj_id = id(unwrapped)
            if obj_id not in seen_ids:
                seen_ids.add(obj_id)
                methods.append(unwrapped)
    return methods


def resolve_test_metadata(
    cls: type[object],
    method_name: str,
    *,
    default_timeout_ms: int = DEFAULT_TEST_TIMEOUT_MS,
) -> TestMetadata:
    """依 YsLib 三軸優先規則解析單一測試方法之完整不可變元資料（裝飾器順序無關）。"""
    methods = _iter_overridden_methods(cls, method_name)
    mro = cls.__mro__

    # 軸 1：種類與 Explicit（方法覆寫鏈最近宣告 > 類別 MRO 最近宣告 > 預設 Logical）
    method_kind: Optional[_KindDecl] = next((_KIND_META[m] for m in methods if m in _KIND_META), None)
    class_kind: Optional[_KindDecl] = next((_KIND_META[c] for c in mro if c in _KIND_META), None)
    eff_kind_decl = method_kind or class_kind or _KindDecl(kind=TestKind.LOGICAL, explicit=False)

    # 軸 2：環境能力沿類別 MRO 與方法覆寫鏈取聯集；獨佔能力、串行軌道或 @non_parallelizable 自動鎖串行
    reqs = TestRequirement.NONE
    for base in mro:
        reqs |= _REQS_META.get(base, TestRequirement.NONE)
    for fn in methods:
        reqs |= _REQS_META.get(fn, TestRequirement.NONE)

    non_par_decl: Optional[_NonParallelDecl] = next(
        (_NON_PAR_META[m] for m in methods if m in _NON_PAR_META),
        None,
    ) or next((_NON_PAR_META[c] for c in mro if c in _NON_PAR_META), None)
    is_non_par = non_par_decl is not None
    non_par_reason = non_par_decl.reason if non_par_decl is not None else ""
    if eff_kind_decl.kind in SERIAL_TEST_KINDS:
        is_non_par = True
        if not non_par_reason:
            non_par_reason = f"{eff_kind_decl.kind.value} track runs serially"
    if bool(reqs & EXCLUSIVE_REQUIREMENTS):
        is_non_par = True
        if not non_par_reason:
            non_par_reason = "Exclusive TestRequirement forces serial execution"

    # 軸 3：分層超時優先鏈（方法 @test_timeout > 方法 @stress_test > 類別 @test_timeout > 類別 @stress_test > 預設）
    method_tmo = next((_TIMEOUT_META[m] for m in methods if m in _TIMEOUT_META), None)
    class_tmo = next((_TIMEOUT_META[c] for c in mro if c in _TIMEOUT_META), None)
    method_stress_tmo = method_kind.stress_timeout_ms if (method_kind and method_kind.stress_timeout_ms is not None) else None
    class_stress_tmo = class_kind.stress_timeout_ms if (class_kind and class_kind.stress_timeout_ms is not None) else None

    if method_tmo is not None:
        resolved_tmo = 0 if method_tmo <= 0 else method_tmo
    elif method_stress_tmo is not None:
        resolved_tmo = 0 if method_stress_tmo <= 0 else method_stress_tmo
    elif class_tmo is not None:
        resolved_tmo = 0 if class_tmo <= 0 else class_tmo
    elif class_stress_tmo is not None:
        resolved_tmo = 0 if class_stress_tmo <= 0 else class_stress_tmo
    else:
        resolved_tmo = 0 if default_timeout_ms <= 0 else default_timeout_ms

    return TestMetadata(
        kind=eff_kind_decl.kind,
        explicit=eff_kind_decl.explicit,
        requirements=reqs,
        non_parallelizable=is_non_par,
        non_parallelizable_reason=non_par_reason,
        timeout_ms=resolved_tmo,
        explicit_reason=eff_kind_decl.explicit_reason,
    )


def _probe_symlink_capability(probe_dir: Optional[Path]) -> bool:
    """實測當前 OS 與權限是否允許建立一般檔案符號連結。"""
    base_dir = probe_dir if (probe_dir is not None and probe_dir.is_dir()) else None
    with tempfile.TemporaryDirectory(prefix="yscb_sym_probe_", dir=str(base_dir) if base_dir else None) as td:
        root = Path(td)
        target = root / "target.txt"
        link = root / "link.txt"
        target.write_text("ok", encoding="utf-8")
        try:
            os.symlink(str(target), str(link))
            return link.is_symlink()
        except OSError:
            return False


class TestRequirementGate:
    """環境能力門禁判定器（區分架構衝突 FAIL 與環境不足 SKIP）。"""

    @staticmethod
    def evaluate(
        meta: TestMetadata,
        *,
        network_enabled: bool = False,
        probe_dir: Optional[Path] = None,
        venv_ready: Optional[bool] = None,
    ) -> tuple[str, str]:
        """評估單測三軸元資料，回傳 ('OK', '')、('FAIL', reason) 或 ('SKIP', reason)。"""
        reqs = meta.requirements
        if meta.kind == TestKind.LOGICAL and bool(reqs & HEAVY_LOGICAL_CONFLICT_REQUIREMENTS):
            conflict_names = [
                f.name for f in TestRequirement
                if f != TestRequirement.NONE and (f in (reqs & HEAVY_LOGICAL_CONFLICT_REQUIREMENTS)) and f.name
            ]
            return (
                "FAIL",
                f"Logical test declares incompatible heavy requirements: {', '.join(conflict_names)}. "
                "Mark as @e2e_test / @stress_test / @manual_test instead.",
            )
        if TestRequirement.WINDOWS in reqs and sys.platform != "win32":
            return ("SKIP", "Requires Windows host OS (TestRequirement.WINDOWS)")
        if TestRequirement.POSIX in reqs and sys.platform == "win32":
            return ("SKIP", "Requires POSIX host OS (TestRequirement.POSIX)")
        if TestRequirement.NETWORK in reqs and not network_enabled:
            return ("SKIP", "Requires network access; re-run with --network")
        if TestRequirement.VENV in reqs:
            is_venv_active = venv_ready if venv_ready is not None else (sys.prefix != sys.base_prefix)
            if not is_venv_active:
                return ("SKIP", "No Tier 1 venv provisioned for this test run (TestRequirement.VENV)")
        if TestRequirement.SYMLINK in reqs and not _probe_symlink_capability(probe_dir):
            return ("SKIP", "Host lacks filesystem symlink creation privilege (TestRequirement.SYMLINK)")
        return ("OK", "")


class StressTestGuard:
    """高壓併發執行守衛（集中收斂多執行緒異常並附帶執行緒／迭代座標）。"""

    def run_concurrent(
        self,
        fn: Callable[[int, int], None],
        *,
        workers: int = 4,
        iterations: int = 10,
    ) -> None:
        """以 `workers` 個執行緒各執行 `iterations` 次 `fn(worker_idx, iter_idx)`；任一失敗彙總拋出 AssertionError。"""
        if workers < 1 or iterations < 1:
            raise ValueError(f"StressTestGuard requires workers >= 1 and iterations >= 1, got ({workers}, {iterations})")

        def _run_worker(worker_idx: int) -> Optional[str]:
            for iter_idx in range(iterations):
                try:
                    fn(worker_idx, iter_idx)
                except BaseException as exc:
                    return f"worker={worker_idx}, iter={iter_idx}: {type(exc).__name__}: {exc}"
            return None

        failures: list[str] = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_run_worker, w) for w in range(workers)]
            for fut in futures:
                err_msg = fut.result()
                if err_msg is not None:
                    failures.append(err_msg)
        if failures:
            raise AssertionError(
                f"StressTestGuard caught {len(failures)} worker failure(s):\n" + "\n".join(f"  - {m}" for m in failures)
            )


class PerformanceAssert:
    """效能基準量測與預算斷言工具（純標準庫 time.perf_counter）。"""

    @staticmethod
    def measure_ms(fn: Callable[[], object], *, warmup: int = 1, iterations: int = 1) -> tuple[float, ...]:
        """先執行 `warmup` 次暖機，再量測 `iterations` 次 `fn()` 耗時（毫秒）。"""
        if warmup < 0 or iterations < 1:
            raise ValueError(f"Invalid warmup={warmup} or iterations={iterations}")
        for _ in range(warmup):
            fn()
        samples: list[float] = []
        for _ in range(iterations):
            t0 = time.perf_counter()
            fn()
            samples.append(round((time.perf_counter() - t0) * 1000.0, 3))
        return tuple(samples)

    @staticmethod
    def assert_faster_than(elapsed_ms: float, budget_ms: float, label: str = "") -> None:
        """斷言單次耗時 `elapsed_ms <= budget_ms`，超標即拋 AssertionError。"""
        if elapsed_ms > budget_ms:
            prefix = f"[{label}] " if label else ""
            raise AssertionError(f"{prefix}Elapsed {elapsed_ms:.3f}ms exceeded budget {budget_ms:.3f}ms")

    @staticmethod
    def assert_p95_under(samples_ms: Sequence[float], budget_ms: float, label: str = "") -> float:
        """計算樣本 P95 耗時並斷言不超過 `budget_ms`，回傳 P95 值。"""
        if not samples_ms:
            raise ValueError("PerformanceAssert.assert_p95_under requires non-empty samples")
        ordered = sorted(float(x) for x in samples_ms)
        idx = min(len(ordered) - 1, max(0, int((len(ordered) - 1) * 0.95 + 0.999999)))
        p95 = ordered[idx]
        if p95 > budget_ms:
            prefix = f"[{label}] " if label else ""
            raise AssertionError(f"{prefix}P95 {p95:.3f}ms exceeded budget {budget_ms:.3f}ms (samples={len(ordered)})")
        return p95
