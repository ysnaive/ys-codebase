"""Dev 2.0 模組腳手架引擎（純 ScopedVfs、零裸檔案 I/O）。

職責邊界：驗證模組識別符並於 module.source://<name>/ 建立符合 Core 2.0 規範之最小標準骨架。
"""

from __future__ import annotations

import json
import re
from typing import Final

from core.surface.sdk import ErrorCode, TaskContext, YscbError
from core.surface.sdk.advanced import ModuleId

from .models import CreateModuleInput, CreateModuleOutput

_RESERVED_MODULE_IDS: Final[frozenset[str]] = frozenset({"core", "locks", "wheels", "daemon", "project", "logs"})
_MODULE_CLASS_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"[-_]+")


def _to_pascal_case(module_id: str) -> str:
    """將合法模組 ID（如 my_tool）轉為 PascalCase 類別名稱（如 MyToolModule）。"""
    parts = [part for part in _MODULE_CLASS_SPLIT_RE.split(module_id) if part]
    stem = "".join(part[0].upper() + part[1:] for part in parts)
    return f"{stem}Module"


def _render_module_entry(module_id: str, description: str) -> str:
    """產生符合 Core 2.0 純 SDK 規範之 module_entry.py 範本文字。"""
    class_name = _to_pascal_case(module_id)
    safe_desc = json.dumps(description, ensure_ascii=False)
    return (
        f'"""YS-Codebase 2.0 module entry for {module_id}."""\n'
        "\n"
        "from __future__ import annotations\n"
        "\n"
        "from dataclasses import dataclass\n"
        "\n"
        "from core.surface.sdk import Module, SecurityTier, TaskContext, task\n"
        "\n"
        "\n"
        "@dataclass(frozen=True, slots=True)\n"
        "class StatusOutput:\n"
        '    """Status output DTO."""\n'
        "\n"
        "    module_id: str\n"
        "    ok: bool = True\n"
        "\n"
        "    def render_text(self) -> str:\n"
        '        """Render human-readable module status."""\n'
        '        return f"[{self.module_id}] ok={self.ok}"\n'
        "\n"
        "\n"
        f"class {class_name}(Module):\n"
        f'    """Declarative Core 2.0 module for {module_id}."""\n'
        "\n"
        f'    id = "{module_id}"\n'
        f"    description = {safe_desc}\n"
        "\n"
        "    @task(\n"
        '        cli=("status",),\n'
        '        summary="Show module readiness status",\n'
        "        security=SecurityTier.SAFE,\n"
        "    )\n"
        "    def status(self, ctx: TaskContext) -> StatusOutput:\n"
        '        """Return module readiness status."""\n'
        "        _ = ctx\n"
        "        return StatusOutput(module_id=self.id, ok=True)\n"
    )


def _render_module_readme(module_id: str, description: str) -> str:
    """產生符合下游視角規範之最小模組 README.md 範本。"""
    return (
        f"# `{module_id}`\n"
        "\n"
        f"{description}\n"
        "\n"
        "## Quick Start\n"
        "\n"
        "```bash\n"
        f"python yscb.py {module_id} status\n"
        "```\n"
    )


def create_module_scaffold(ctx: TaskContext, req: CreateModuleInput) -> CreateModuleOutput:
    """入 TaskContext 與 CreateModuleInput -> 驗證名稱並寫入 2.0 骨架至 module.source://<name>/ -> 回 CreateModuleOutput。"""
    raw_name = req.name.strip()
    try:
        mid = ModuleId(raw_name)
    except ValueError as exc:
        raise YscbError(
            ErrorCode.CODEC_VALIDATION_FAILED,
            f"Invalid module name '{req.name}': {exc}",
            remediation="Use a lowercase module ID starting with a letter (e.g. 'my_tool' or 'my-tool').",
        ) from exc
    if mid.value in _RESERVED_MODULE_IDS:
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Module name '{mid.value}' is reserved and cannot be scaffolded.",
        )
    source_root = f"module.source://{mid.value}"
    if ctx.vfs.exists(source_root):
        raise YscbError(
            ErrorCode.BUSINESS_FAILURE,
            f"Module source directory already exists: {source_root}",
            remediation="Choose a different module name or remove the existing directory first.",
        )

    description = req.desc.strip() or f"YS-Codebase 2.0 module: {mid.value}"
    manifest_doc = {
        "schema_version": 2,
        "id": mid.value,
        "version": "0.1.0.0",
        "description": description,
        "entry": "module_entry.py",
        "dependencies": {
            "core": ">=2.0.0.0",
        },
        "optional": {},
        "pip_dependencies": {},
        "eager_warmup": False,
        "onboarding": [f"yscb {mid.value} status"],
    }
    ignore_text = (
        "# Ignored build/cache artifacts\n"
        "__pycache__/\n"
        "*.pyc\n"
        "*.pyo\n"
        ".DS_Store\n"
        ".pytest_cache/\n"
        "*.egg-info/\n"
    )

    files_to_write: tuple[tuple[str, str], ...] = (
        ("manifest.json", json.dumps(manifest_doc, indent=2, ensure_ascii=False) + "\n"),
        ("README.md", _render_module_readme(mid.value, description)),
        ("module_entry.py", _render_module_entry(mid.value, description)),
        ("configurable/config.project.json.tmpl", "{}\n"),
        (".yscbignore", ignore_text),
        ("tests/__init__.py", f'"""Tests for {mid.value}."""\n'),
    )
    ctx.vfs.mkdir(source_root, parents=True)
    ctx.vfs.mkdir(f"{source_root}/configurable", parents=True)
    ctx.vfs.mkdir(f"{source_root}/tests", parents=True)
    for rel_path, content in files_to_write:
        target_uri = f"{source_root}/{rel_path}"
        if rel_path == "manifest.json":
            ctx.vfs.write_text_through_readonly(target_uri, content)
        else:
            ctx.vfs.write_text(target_uri, content)

    return CreateModuleOutput(
        module_id=mid.value,
        version="0.1.0.0",
        source_uri=source_root,
        created_files=tuple(rel for rel, _ in files_to_write),
    )
