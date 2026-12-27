"""Headless-safe ViewProtocol v1 DTO adapter for optional vscode-support integration.

Uses canonical DTOs from ``yscb.vscode_support.sdk`` when ``vscode-support`` is
installed, and falls back to structurally identical frozen dataclasses when
running in headless workspaces without ``vscode-support``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, Literal, Optional, TypeAlias

from core.surface.sdk import SemanticUri
from core.surface.sdk.advanced import JsonValue, TaskId

JsonObject: TypeAlias = Mapping[str, JsonValue]
_EMPTY_JSON_OBJECT: Final[JsonObject] = MappingProxyType({})
_EMPTY_NESTED_ARGS: Final[Mapping[str, JsonObject]] = MappingProxyType({})


def _empty_json_object() -> JsonObject:
    return _EMPTY_JSON_OBJECT


def _empty_nested_args() -> Mapping[str, JsonObject]:
    return _EMPTY_NESTED_ARGS


@dataclass(frozen=True, slots=True)
class _FallbackQuickPickItemSpec:
    """Fallback option entry for pick_and_run quick-pick menus."""

    label: str
    value: str
    description: str = ""


@dataclass(frozen=True, slots=True)
class _FallbackViewNodeCommand:
    """Fallback sandboxed primary click command attached to a ViewNode or StatusBarBadgeResponse."""

    kind: Literal["open_file", "open_diff", "run_task", "pick_and_run", "open_config"]
    target_uri: Optional[SemanticUri] = None
    left_uri: Optional[SemanticUri] = None
    right_uri: Optional[SemanticUri] = None
    line: Optional[int] = None
    preview: bool = False
    task_id: Optional[TaskId] = None
    args: JsonObject = field(default_factory=_empty_json_object)
    pick_placeholder: str = ""
    pick_arg_key: Optional[str] = None
    pick_items: tuple[_FallbackQuickPickItemSpec, ...] = ()
    target_module: Optional[str] = None


@dataclass(frozen=True, slots=True)
class _FallbackViewNode:
    """Fallback recursive tree node DTO for ViewProtocol v1."""

    id: str
    label: str
    description: str = ""
    tooltip: str = ""
    icon: str = ""
    icon_color: Literal["", "green", "yellow", "red", "blue", "muted"] = ""
    expanded: bool = False
    command: Optional[_FallbackViewNodeCommand] = None
    action_ids: tuple[str, ...] = ()
    action_args: Mapping[str, JsonObject] = field(default_factory=_empty_nested_args)
    children: tuple[_FallbackViewNode, ...] = ()
    resource_uri: Optional[SemanticUri] = None
    resource_kind: Literal["", "file", "dir"] = ""


@dataclass(frozen=True, slots=True)
class _FallbackViewMetricItem:
    """Fallback KPI metric tile inside a dashboard ViewHeaderCard."""

    label: str
    value: str
    subtext: str = ""
    tone: Literal["", "green", "yellow", "red", "blue", "muted"] = ""
    tooltip: str = ""


@dataclass(frozen=True, slots=True)
class _FallbackViewHeaderCard:
    """Fallback pinned dashboard summary card rendered above view nodes."""

    title: str
    subtitle: str = ""
    badge: str = ""
    badge_tone: Literal["", "green", "yellow", "red", "blue", "muted"] = ""
    breadcrumb_label: str = ""
    breadcrumb_tooltip: str = ""
    breadcrumb_command: Optional[_FallbackViewNodeCommand] = None
    breadcrumb_resource_uri: Optional[SemanticUri] = None
    progress_done: Optional[int] = None
    progress_total: Optional[int] = None
    progress_label: str = ""
    alert_text: str = ""
    alert_tone: Literal["", "yellow", "red", "blue"] = ""
    metrics: tuple[_FallbackViewMetricItem, ...] = ()
    resource_uri: Optional[SemanticUri] = None
    resource_kind: Literal["", "file", "dir"] = ""
    command: Optional[_FallbackViewNodeCommand] = None
    action_ids: tuple[str, ...] = ()
    action_args: Mapping[str, JsonObject] = field(default_factory=_empty_nested_args)


@dataclass(frozen=True, slots=True)
class _FallbackViewTreeResponse:
    """Fallback root response returned by a views provider_task or offline snapshot."""

    protocol_version: int = 1
    nodes: tuple[_FallbackViewNode, ...] = ()
    empty_message: str = ""
    header_card: Optional[_FallbackViewHeaderCard] = None


@dataclass(frozen=True, slots=True)
class _FallbackStatusBarBadgeResponse:
    """Fallback conditional status bar badge DTO."""

    visible: bool = True
    text: str = ""
    tooltip: str = ""
    severity: Literal["normal", "warning", "error"] = "normal"
    command: Optional[_FallbackViewNodeCommand] = None


@dataclass(frozen=True, slots=True)
class _FallbackWorkspaceDiagnosticItem:
    """Fallback single diagnostic entry projected to VS Code Problems panel."""

    file_uri: SemanticUri
    message: str
    line: int = 1
    column: int = 1
    severity: Literal["error", "warning", "info"] = "error"
    code: str = ""


@dataclass(frozen=True, slots=True)
class _FallbackWorkspaceDiagnosticsResponse:
    """Fallback batch diagnostic snapshot returned by a diagnostics provider_task."""

    items: tuple[_FallbackWorkspaceDiagnosticItem, ...] = ()


try:
    from yscb.vscode_support.sdk import (
        VIEW_PROTOCOL_VERSION,
        QuickPickItemSpec,
        StatusBarBadgeResponse,
        ViewHeaderCard,
        ViewMetricItem,
        ViewNode,
        ViewNodeCommand,
        ViewTreeResponse,
        WorkspaceDiagnosticItem,
        WorkspaceDiagnosticsResponse,
    )

    HAS_VSCODE_SUPPORT_SDK: Final[bool] = True
except ImportError:
    HAS_VSCODE_SUPPORT_SDK = False
    VIEW_PROTOCOL_VERSION = 1
    QuickPickItemSpec = _FallbackQuickPickItemSpec
    StatusBarBadgeResponse = _FallbackStatusBarBadgeResponse
    ViewHeaderCard = _FallbackViewHeaderCard
    ViewMetricItem = _FallbackViewMetricItem
    ViewNode = _FallbackViewNode
    ViewNodeCommand = _FallbackViewNodeCommand
    ViewTreeResponse = _FallbackViewTreeResponse
    WorkspaceDiagnosticItem = _FallbackWorkspaceDiagnosticItem
    WorkspaceDiagnosticsResponse = _FallbackWorkspaceDiagnosticsResponse


__all__ = [
    "HAS_VSCODE_SUPPORT_SDK",
    "VIEW_PROTOCOL_VERSION",
    "QuickPickItemSpec",
    "StatusBarBadgeResponse",
    "ViewHeaderCard",
    "ViewMetricItem",
    "ViewNode",
    "ViewNodeCommand",
    "ViewTreeResponse",
    "WorkspaceDiagnosticItem",
    "WorkspaceDiagnosticsResponse",
]
