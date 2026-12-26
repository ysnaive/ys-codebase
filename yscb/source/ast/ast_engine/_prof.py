"""Zero-overhead safe profiler scope helpers for ast_engine (compatible with minimal fake TaskContext in tests)."""

from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext
from typing import Optional

from core.surface.sdk import TaskContext
from core.surface.sdk.advanced import Profiler


def get_ctx_profiler(ctx: TaskContext) -> Optional[Profiler]:
    """Return ctx.profiler if present on ctx, else None."""
    try:
        return ctx.profiler
    except AttributeError:
        return None


def prof_scope(ctx: TaskContext, path: str) -> AbstractContextManager[None]:
    """Enter a relative profiler scope on ctx when available, or return nullcontext."""
    try:
        prof = ctx.profiler
    except AttributeError:
        return nullcontext()
    return prof.scope_relative(path) if prof is not None else nullcontext()


def prof_scope_opt(profiler: Optional[Profiler], path: str) -> AbstractContextManager[None]:
    """Enter a relative profiler scope on an optional Profiler, or return nullcontext."""
    return profiler.scope_relative(path) if profiler is not None else nullcontext()
