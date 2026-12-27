"""Public zero-I/O SDK contract facade for vscode-support 2.0 (yscb.vscode_support.sdk)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import re
from types import MappingProxyType
from typing import Annotated, Final, Literal, Optional, TypeAlias

from core.surface.sdk import (
    Empty,
    ExtensionPointSpec,
    HumanRenderable,
    MergeStrategy,
    Option,
    SemanticUri,
    TaskRef,
)
from core.surface.sdk.advanced import JsonValue, TaskId

JsonObject: TypeAlias = Mapping[str, JsonValue]

VIEW_PROTOCOL_VERSION: Final[int] = 1
MAX_VIEW_TREE_DEPTH: Final[int] = 12
MAX_VIEW_TOTAL_NODES: Final[int] = 1000
CONTRIB_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
MODULE_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")


def _empty_json_object() -> JsonObject:
    return MappingProxyType({})


def _empty_nested_args() -> Mapping[str, JsonObject]:
    return MappingProxyType({})


def validate_contrib_identifier(raw: str, *, label: str) -> str:
    """Validate view_id / action_id against strict regex-safe ASCII identifier rules."""
    if type(raw) is not str or CONTRIB_ID_PATTERN.fullmatch(raw) is None:
        raise ValueError(f"{label} must match '^[a-z][a-z0-9_]{{0,63}}$', got {raw!r}.")
    return raw


@dataclass(frozen=True, slots=True)
class VscodeSupportConfig:
    """Workspace configuration schema for module:vscode-support."""

    auto_sync: bool = True
    sync_local_extension: bool = True
    sync_pylance_stubs: bool = True
    status_poll_ms: int = 2000
    hidden_modules: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if type(self.status_poll_ms) is not int or not (500 <= self.status_poll_ms <= 30000):
            raise ValueError("VscodeSupportConfig.status_poll_ms must be an int in [500, 30000].")
        if type(self.hidden_modules) is not tuple:
            raise ValueError("VscodeSupportConfig.hidden_modules must be a tuple of module IDs.")
        normalized: set[str] = set()
        for mod_id in self.hidden_modules:
            if type(mod_id) is not str or MODULE_ID_PATTERN.fullmatch(mod_id) is None:
                raise ValueError(
                    f"VscodeSupportConfig.hidden_modules entry must match '^[a-z][a-z0-9_-]{{0,63}}$', got {mod_id!r}."
                )
            normalized.add(mod_id)
        object.__setattr__(self, "hidden_modules", tuple(sorted(normalized)))


@dataclass(frozen=True, slots=True)
class QuickPickItemSpec:
    """Single option entry for pick_and_run quick-pick menus."""

    label: str
    value: str
    description: str = ""


@dataclass(frozen=True, slots=True)
class ViewActionSpec:
    """Static title-bar or tree-item inline/context action specification."""

    id: str
    title: str
    task_id: Optional[TaskId] = None
    local_command: Optional[
        Literal[
            "open_file",
            "open_preview",
            "open_preview_side",
            "reveal_in_explorer",
            "copy_relative_path",
            "copy_path",
        ]
    ] = None
    icon: str = "play"
    inline: bool = True
    run_in_terminal: bool = False
    default_args: JsonObject = field(default_factory=_empty_json_object)
    confirm_message: Optional[str] = None

    def __post_init__(self) -> None:
        validate_contrib_identifier(self.id, label="ViewActionSpec.id")
        if (self.task_id is None) == (self.local_command is None):
            raise ValueError("ViewActionSpec must specify exactly one of 'task_id' or 'local_command'.")


@dataclass(frozen=True, slots=True)
class ContributedViewSpec:
    """Declarative sidebar collapsible TreeView or compact Dashboard Webview contribution spec."""

    title: str
    provider_task: TaskId
    watch_globs: tuple[str, ...] = ()
    order: int = 100
    offline_snapshot_uri: Optional[SemanticUri] = None
    header_actions: tuple[ViewActionSpec, ...] = ()
    item_actions: tuple[ViewActionSpec, ...] = ()
    render_mode: Literal["tree", "dashboard"] = "tree"
    include_git_changes: bool = False
    git_changes_exclude_uris: tuple[SemanticUri, ...] = ()

    def __post_init__(self) -> None:
        header_ids = tuple(act.id for act in self.header_actions)
        if len(header_ids) != len(set(header_ids)):
            raise ValueError("ContributedViewSpec.header_actions contains duplicate action IDs.")
        item_ids = tuple(act.id for act in self.item_actions)
        if len(item_ids) != len(set(item_ids)):
            raise ValueError("ContributedViewSpec.item_actions contains duplicate action IDs.")
        if self.render_mode not in ("tree", "dashboard"):
            raise ValueError(f"ContributedViewSpec.render_mode must be 'tree' or 'dashboard', got {self.render_mode!r}.")


@dataclass(frozen=True, slots=True)
class ContributedStatusBarSpec:
    """Declarative status bar live capsule badge contribution spec."""

    provider_task: TaskId
    watch_globs: tuple[str, ...] = ()
    offline_snapshot_uri: Optional[SemanticUri] = None
    alignment: Literal["left", "right"] = "left"
    priority: int = 50


@dataclass(frozen=True, slots=True)
class JsonSchemaBindingSpec:
    """Declarative workspace JSON fileMatch-to-Schema binding spec."""

    file_match: tuple[str, ...]
    schema_uri: SemanticUri
    description: str = ""


@dataclass(frozen=True, slots=True)
class ContributedDiagnosticsSpec:
    """Declarative VS Code Problems panel diagnostic provider spec."""

    title: str
    provider_task: TaskId
    watch_globs: tuple[str, ...] = ()


VSCODE_EXTENSION_POINTS: Final[tuple[ExtensionPointSpec[object], ...]] = (
    ExtensionPointSpec(
        name="views",
        payload_type=Mapping[str, ContributedViewSpec],
        merge_strategy=MergeStrategy.MERGE,
        description="Sidebar collapsible TreeViews backed by read-only SAFE background @tasks.",
    ),
    ExtensionPointSpec(
        name="status_bar",
        payload_type=Mapping[str, ContributedStatusBarSpec],
        merge_strategy=MergeStrategy.MERGE,
        description="Status bar live capsule badges backed by read-only SAFE background @tasks.",
    ),
    ExtensionPointSpec(
        name="json_schemas",
        payload_type=Mapping[str, JsonSchemaBindingSpec],
        merge_strategy=MergeStrategy.MERGE,
        description="Custom workspace JSON fileMatch-to-Schema mappings merged into .vscode/settings.json.",
    ),
    ExtensionPointSpec(
        name="diagnostics",
        payload_type=Mapping[str, ContributedDiagnosticsSpec],
        merge_strategy=MergeStrategy.MERGE,
        description="Workspace Problems panel diagnostic providers backed by read-only SAFE @tasks.",
    ),
)


@dataclass(frozen=True, slots=True)
class ViewNodeCommand:
    """Sandboxed primary click command attached to a ViewNode or StatusBarBadgeResponse."""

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
    pick_items: tuple[QuickPickItemSpec, ...] = ()
    target_module: Optional[str] = None


@dataclass(frozen=True, slots=True)
class ViewNode:
    """Recursive tree node DTO for ViewProtocol v1 (capped at MAX_VIEW_TREE_DEPTH = 12)."""

    id: str
    label: str
    description: str = ""
    tooltip: str = ""
    icon: str = ""
    icon_color: Literal["", "green", "yellow", "red", "blue", "muted"] = ""
    expanded: bool = False
    command: Optional[ViewNodeCommand] = None
    action_ids: tuple[str, ...] = ()
    action_args: Mapping[str, JsonObject] = field(default_factory=_empty_nested_args)
    children: tuple[ViewNode, ...] = ()
    resource_uri: Optional[SemanticUri] = None
    resource_kind: Literal["", "file", "dir"] = ""


@dataclass(frozen=True, slots=True)
class ViewMetricItem:
    """Single KPI metric tile displayed inside a dashboard ViewHeaderCard."""

    label: str
    value: str
    subtext: str = ""
    tone: Literal["", "green", "yellow", "red", "blue", "muted"] = ""
    tooltip: str = ""


@dataclass(frozen=True, slots=True)
class ViewHeaderCard:
    """Pinned compact dashboard summary card rendered above view nodes in dashboard mode."""

    title: str
    subtitle: str = ""
    badge: str = ""
    badge_tone: Literal["", "green", "yellow", "red", "blue", "muted"] = ""
    breadcrumb_label: str = ""
    breadcrumb_tooltip: str = ""
    breadcrumb_command: Optional[ViewNodeCommand] = None
    breadcrumb_resource_uri: Optional[SemanticUri] = None
    progress_done: Optional[int] = None
    progress_total: Optional[int] = None
    progress_label: str = ""
    alert_text: str = ""
    alert_tone: Literal["", "yellow", "red", "blue"] = ""
    metrics: tuple[ViewMetricItem, ...] = ()
    resource_uri: Optional[SemanticUri] = None
    resource_kind: Literal["", "file", "dir"] = ""
    command: Optional[ViewNodeCommand] = None
    action_ids: tuple[str, ...] = ()
    action_args: Mapping[str, JsonObject] = field(default_factory=_empty_nested_args)


@dataclass(frozen=True, slots=True)
class ViewTreeResponse:
    """Root response returned by a views provider_task or written to offline_snapshot_uri."""

    protocol_version: int = VIEW_PROTOCOL_VERSION
    nodes: tuple[ViewNode, ...] = ()
    empty_message: str = ""
    header_card: Optional[ViewHeaderCard] = None


@dataclass(frozen=True, slots=True)
class StatusBarBadgeResponse:
    """Response returned by a status_bar provider_task or written to offline_snapshot_uri."""

    visible: bool = True
    text: str = ""
    tooltip: str = ""
    severity: Literal["normal", "warning", "error"] = "normal"
    command: Optional[ViewNodeCommand] = None


@dataclass(frozen=True, slots=True)
class WorkspaceDiagnosticItem:
    """Single diagnostic entry projected to VS Code Problems panel."""

    file_uri: SemanticUri
    message: str
    line: int = 1
    column: int = 1
    severity: Literal["error", "warning", "info"] = "error"
    code: str = ""


@dataclass(frozen=True, slots=True)
class WorkspaceDiagnosticsResponse:
    """Batch diagnostic snapshot returned by a diagnostics provider_task."""

    items: tuple[WorkspaceDiagnosticItem, ...] = ()


@dataclass(frozen=True, slots=True)
class VscodeSyncInput:
    """Input DTO for vscode-support.sync / CLI 'yscb vscode sync'."""

    dry_run: Annotated[bool, Option(summary="Compute desired VS Code projection diff without writing files")] = False


@dataclass(frozen=True, slots=True)
class VscodeProjectionReport(HumanRenderable):
    """Output DTO for vscode-support.status, sync, and revert."""

    ok: bool
    dry_run: bool = False
    status_mode: bool = False
    settings_updated: bool = False
    extension_synced: bool = False
    bridged_sdk_modules: tuple[str, ...] = ()
    projected_schemas: int = 0
    synthesized_views: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def render_text(self) -> str:
        mode = "STATUS" if self.status_mode else ("DRY-RUN" if self.dry_run else "OK")
        lines = [
            f"[{mode}] vscode-support: settings_updated={self.settings_updated}, "
            f"extension_synced={self.extension_synced}, sdks={len(self.bridged_sdk_modules)}, "
            f"schemas={self.projected_schemas}, views={len(self.synthesized_views)}"
        ]
        for n in self.notes:
            lines.append(f"  [INFO] {n}")
        for w in self.warnings:
            lines.append(f"  [WARN] {w}")
        return "\n".join(lines)


VSCODE_STATUS_REF: Final[TaskRef[Empty, VscodeProjectionReport]] = TaskRef(
    task_id=TaskId("vscode-support.status"),
    input_type=Empty,
    output_type=VscodeProjectionReport,
)
VSCODE_SYNC_REF: Final[TaskRef[VscodeSyncInput, VscodeProjectionReport]] = TaskRef(
    task_id=TaskId("vscode-support.sync"),
    input_type=VscodeSyncInput,
    output_type=VscodeProjectionReport,
)
VSCODE_REVERT_REF: Final[TaskRef[Empty, VscodeProjectionReport]] = TaskRef(
    task_id=TaskId("vscode-support.revert"),
    input_type=Empty,
    output_type=VscodeProjectionReport,
)
