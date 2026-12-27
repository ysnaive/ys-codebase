"""Zero-overhead safe profiler scope helper for gdrive-workspace (compatible with minimal fake TaskContext in tests)."""

from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext

from core.surface.sdk import TaskContext


def prof_scope(ctx: TaskContext, path: str) -> AbstractContextManager[None]:
    """Enter a relative profiler scope on ctx when profiling is enabled, else return nullcontext."""
    try:
        prof = ctx.profiler
    except AttributeError:
        return nullcontext()
    return prof.scope_relative(path) if prof is not None else nullcontext()
