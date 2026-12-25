"""Shared sandbox space configuration helper for AST 2.0 tests."""

from __future__ import annotations

import json
from pathlib import Path


def configure_test_ast_space(yscb_root: Path) -> None:
    """Write standard project/source space and AST contributes into a test sandbox."""
    core_cfg = yscb_root / "config" / "core" / "contribute.json"
    ast_cfg = yscb_root / "config" / "ast" / "contribute.json"
    core_cfg.parent.mkdir(parents=True, exist_ok=True)
    ast_cfg.parent.mkdir(parents=True, exist_ok=True)
    core_cfg.write_text(
        json.dumps(
            {
                "spaces": {
                    "source": {
                        "entries": ["project://"],
                        "include": ["*"],
                        "exclude": [".git", "__pycache__", ".venv", ".agents", ".vscode"],
                        "watch": True,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    ast_cfg.write_text(json.dumps({"spaces": ["project/source"]}), encoding="utf-8")
