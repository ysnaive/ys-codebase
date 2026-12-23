"""Public zero-I/O SDK contract for agents-workflow-coding 2.0."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class AwCodingConfig:
    """Configuration contract for software engineering workflow SOP, testing mode, and subagent delegation."""

    subagents: Literal["off", "manual", "auto"] = "auto"
    testing: Literal["on", "off"] = "on"


__all__ = ["AwCodingConfig"]
