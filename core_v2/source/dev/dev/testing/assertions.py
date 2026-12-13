"""Dev 2.0 強型別測試斷言輔助工具集（純標準庫 + Core SDK 門面）。

職責邊界：提供 `TaskOutcome`、`YscbError`、`CliRunResult` 與 `@dataclass` 欄位級差異
斷言，零宿主 I/O、零 `Any`、零規則豁免。
"""

from __future__ import annotations

from contextlib import contextmanager
import dataclasses
from typing import Callable, Iterator, Optional, Sequence, TypeVar, cast
import unittest

from core.surface.sdk import ErrorCode, TaskOutcome, YscbError
from core.surface.sdk.advanced import ErrorDetail

from .sandbox import CliRunResult

_T = TypeVar("_T")


def assert_outcome_ok(
    case: unittest.TestCase,
    outcome: TaskOutcome[_T],
    msg: str = "",
) -> _T:
    """斷言 `TaskOutcome` 成功並解包回傳結果值（允許合法回傳 `None` 之任務；失敗時附完整 ErrorCode 與訊息）。"""
    if not outcome.ok:
        err_desc = (
            f"{outcome.error.code.value}: {outcome.error.message}"
            if outcome.error is not None
            else "outcome.ok=False without error detail"
        )
        prefix = f"{msg}: " if msg else ""
        case.fail(f"{prefix}Expected TaskOutcome.ok=True, got failure ({err_desc})")
    return cast(_T, outcome.value)


def assert_outcome_error(
    case: unittest.TestCase,
    outcome: TaskOutcome[object],
    expected_code: Optional[ErrorCode] = None,
    *,
    contains: Optional[str] = None,
    msg: str = "",
) -> ErrorDetail:
    """斷言 `TaskOutcome` 失敗並選配檢核 `ErrorCode` 與錯誤訊息子字串，回傳 `ErrorDetail`。"""
    prefix = f"{msg}: " if msg else ""
    if outcome.ok or outcome.error is None:
        case.fail(f"{prefix}Expected TaskOutcome failure, got ok={outcome.ok!r} value={outcome.value!r}")
    err = outcome.error
    if expected_code is not None and err.code != expected_code:
        case.fail(
            f"{prefix}Expected ErrorCode.{expected_code.name}, got ErrorCode.{err.code.name} ({err.message})"
        )
    if contains is not None and contains not in err.message:
        case.fail(
            f"{prefix}Expected error message to contain {contains!r}, got {err.message!r}"
        )
    return err


def assert_yscb_error(
    case: unittest.TestCase,
    fn: Callable[[], object],
    expected_code: Optional[ErrorCode] = None,
    *,
    contains: Optional[str] = None,
) -> YscbError:
    """執行 `fn()` 並斷言拋出 `YscbError`（選配檢核 `ErrorCode` 與訊息子字串）。"""
    try:
        res = fn()
    except YscbError as exc:
        if expected_code is not None and exc.detail.code != expected_code:
            case.fail(
                f"Expected YscbError({expected_code.value}), got {exc.detail.code.value}: {exc.detail.message}"
            )
        if contains is not None and contains not in exc.detail.message:
            case.fail(f"Expected YscbError message containing {contains!r}, got {exc.detail.message!r}")
        return exc
    case.fail(f"Expected YscbError to be raised, but callable returned {res!r}")


@contextmanager
def assert_raises_yscb_error(
    case: unittest.TestCase,
    expected_code: Optional[ErrorCode] = None,
    *,
    contains: Optional[str] = None,
) -> Iterator[list[YscbError]]:
    """上下文管理器版 `YscbError` 斷言，捕捉之例外實例存入回傳清單索引 0。"""
    captured: list[YscbError] = []
    try:
        yield captured
    except YscbError as exc:
        if expected_code is not None and exc.detail.code != expected_code:
            case.fail(
                f"Expected YscbError({expected_code.value}), got {exc.detail.code.value}: {exc.detail.message}"
            )
        if contains is not None and contains not in exc.detail.message:
            case.fail(f"Expected YscbError message containing {contains!r}, got {exc.detail.message!r}")
        captured.append(exc)
        return
    case.fail("Expected YscbError inside context block, but no YscbError was raised.")


def assert_cli_ok(
    case: unittest.TestCase,
    result: CliRunResult,
    *,
    stdout_contains: Optional[str] = None,
    msg: str = "",
) -> CliRunResult:
    """斷言 CLI 子行程以退出碼 0 成功結束（未超時），並選配驗證 stdout 內容。"""
    prefix = f"{msg}: " if msg else ""
    if result.timed_out or result.returncode != 0:
        case.fail(
            f"{prefix}CLI command failed (rc={result.returncode}, timed_out={result.timed_out})\n"
            f"argv: {result.argv}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    if stdout_contains is not None and stdout_contains not in result.stdout:
        case.fail(
            f"{prefix}Expected CLI stdout to contain {stdout_contains!r}\nstdout:\n{result.stdout}"
        )
    return result


def assert_cli_fail(
    case: unittest.TestCase,
    result: CliRunResult,
    *,
    expected_exit: Optional[int] = None,
    stderr_contains: Optional[str] = None,
    msg: str = "",
) -> CliRunResult:
    """斷言 CLI 子行程回傳非零退出碼，並選配驗證精確退出碼與 stderr 內容。"""
    prefix = f"{msg}: " if msg else ""
    if result.returncode == 0 and not result.timed_out:
        case.fail(f"{prefix}Expected non-zero CLI exit code, got 0\nargv: {result.argv}\nstdout:\n{result.stdout}")
    if expected_exit is not None and result.returncode != expected_exit:
        case.fail(
            f"{prefix}Expected CLI exit code {expected_exit}, got {result.returncode}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    if stderr_contains is not None and stderr_contains not in result.stderr:
        case.fail(
            f"{prefix}Expected CLI stderr to contain {stderr_contains!r}\nstderr:\n{result.stderr}"
        )
    return result


def assert_dataclass_equal(
    case: unittest.TestCase,
    actual: object,
    expected: object,
    *,
    ignore_fields: Sequence[str] = (),
    msg: str = "",
) -> None:
    """逐欄位比對兩個同型 `@dataclass` 實例並輸出結構化欄位差異清單。"""
    prefix = f"{msg}: " if msg else ""
    if not dataclasses.is_dataclass(actual) or not dataclasses.is_dataclass(expected):
        case.fail(f"{prefix}assert_dataclass_equal requires two dataclass instances.")
    if type(actual) is not type(expected):
        case.fail(f"{prefix}Dataclass type mismatch: actual={type(actual).__name__}, expected={type(expected).__name__}")
    ignored = frozenset(ignore_fields)
    diffs: list[str] = []
    for fld in dataclasses.fields(actual):
        if fld.name in ignored:
            continue
        act_val = object.__getattribute__(actual, fld.name)
        exp_val = object.__getattribute__(expected, fld.name)
        if act_val != exp_val:
            diffs.append(f"  - {fld.name}: actual={act_val!r} != expected={exp_val!r}")
    if diffs:
        case.fail(f"{prefix}{type(actual).__name__} field mismatch:\n" + "\n".join(diffs))
