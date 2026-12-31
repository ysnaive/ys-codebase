"""職責:CLI路由/審批/Help/main門面
信任:子模組驗argv/env/JSON
並發:受控PEP 562按需匯入，匯入零I/O
"""

from importlib import import_module
from operator import attrgetter
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.surface.cli.approval import (
        ApprovalTokenStore,
        PendingApprovalRecord,
        SecurityGateResult,
        compute_approval_args_hash,
        evaluate_security_gate,
    )
    from core.surface.cli.caller_mode import (
        CallerEnvironment,
        CallerMode,
        CliInputStream,
        CliOutputStream,
        detect_caller_environment,
    )
    from core.surface.cli.entrypoint import (
        CORE_BOOTSTRAP_PROTOCOL_VERSION,
        main,
        register_cli_kernel_factory,
    )
    from core.surface.cli.notices import (
        CLI_DEFAULT_PROVIDER_URL,
        CLI_DEFAULT_SELF_UPDATE_URL,
    )
    from core.surface.cli.fast_session import (
        CliDispatcherPort,
        CliKernelFactoryFn,
        CliKernelSession,
        invoke_ephemeral_daemon_rpc_for_entry,
    )
    from core.surface.cli.help_renderer import HelpRenderer, render_task_help
    from core.surface.cli.index import (
        TASKS_INDEX_SCHEMA_VERSION,
        CliArgSpec,
        CliOptionSpec,
        CliSubscriptionSpec,
        IndexedTaskEntry,
        ModuleTasksIndex,
        WorkspaceTasksIndexCache,
    )
    from core.surface.cli.index_compiler import compile_tasks_index
    from core.surface.cli.parser import (
        CliCommandNode,
        CliRouteKind,
        CliRouteResolution,
        GlobalCliFlags,
        build_cli_command_tree,
        cli_redaction_flag_spec,
        extract_global_flags,
        format_canonical_cli_command,
        resolve_cli_invocation,
    )

_LAZY_EXPORTS: MappingProxyType[str, str] = MappingProxyType(
    {
        "ApprovalTokenStore": "core.surface.cli.approval",
        "CLI_DEFAULT_PROVIDER_URL": "core.surface.cli.notices",
        "CLI_DEFAULT_SELF_UPDATE_URL": "core.surface.cli.notices",
        "CORE_BOOTSTRAP_PROTOCOL_VERSION": "core.surface.cli.entrypoint",
        "CallerEnvironment": "core.surface.cli.caller_mode",
        "CallerMode": "core.surface.cli.caller_mode",
        "CliArgSpec": "core.surface.cli.index",
        "CliCommandNode": "core.surface.cli.parser",
        "CliDispatcherPort": "core.surface.cli.fast_session",
        "CliInputStream": "core.surface.cli.caller_mode",
        "CliKernelFactoryFn": "core.surface.cli.fast_session",
        "CliKernelSession": "core.surface.cli.fast_session",
        "CliOptionSpec": "core.surface.cli.index",
        "CliOutputStream": "core.surface.cli.caller_mode",
        "CliRouteKind": "core.surface.cli.parser",
        "CliRouteResolution": "core.surface.cli.parser",
        "CliSubscriptionSpec": "core.surface.cli.index",
        "GlobalCliFlags": "core.surface.cli.parser",
        "HelpRenderer": "core.surface.cli.help_renderer",
        "IndexedTaskEntry": "core.surface.cli.index",
        "ModuleTasksIndex": "core.surface.cli.index",
        "PendingApprovalRecord": "core.surface.cli.approval",
        "SecurityGateResult": "core.surface.cli.approval",
        "TASKS_INDEX_SCHEMA_VERSION": "core.surface.cli.index",
        "WorkspaceTasksIndexCache": "core.surface.cli.index",
        "build_cli_command_tree": "core.surface.cli.parser",
        "cli_redaction_flag_spec": "core.surface.cli.parser",
        "compile_tasks_index": "core.surface.cli.index_compiler",
        "compute_approval_args_hash": "core.surface.cli.approval",
        "detect_caller_environment": "core.surface.cli.caller_mode",
        "evaluate_security_gate": "core.surface.cli.approval",
        "extract_global_flags": "core.surface.cli.parser",
        "format_canonical_cli_command": "core.surface.cli.parser",
        "invoke_ephemeral_daemon_rpc_for_entry": "core.surface.cli.fast_session",
        "main": "core.surface.cli.entrypoint",
        "register_cli_kernel_factory": "core.surface.cli.entrypoint",
        "render_task_help": "core.surface.cli.help_renderer",
        "resolve_cli_invocation": "core.surface.cli.parser",
    }
)


def __getattr__(name: str) -> object:
    """入屬性名->依PEP 562按需載入cli子模組並快取->回屬性值|拋AttributeError"""
    mod_name = _LAZY_EXPORTS.get(name)
    if mod_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    val: object = attrgetter(name)(import_module(mod_name))
    globals()[name] = val
    return val


__all__: tuple[str, ...] = (
    "ApprovalTokenStore",
    "CLI_DEFAULT_PROVIDER_URL",
    "CLI_DEFAULT_SELF_UPDATE_URL",
    "CORE_BOOTSTRAP_PROTOCOL_VERSION",
    "CallerEnvironment",
    "CallerMode",
    "CliArgSpec",
    "CliCommandNode",
    "CliDispatcherPort",
    "CliInputStream",
    "CliKernelFactoryFn",
    "CliKernelSession",
    "CliOptionSpec",
    "CliOutputStream",
    "CliRouteKind",
    "CliRouteResolution",
    "CliSubscriptionSpec",
    "GlobalCliFlags",
    "HelpRenderer",
    "IndexedTaskEntry",
    "ModuleTasksIndex",
    "PendingApprovalRecord",
    "SecurityGateResult",
    "TASKS_INDEX_SCHEMA_VERSION",
    "WorkspaceTasksIndexCache",
    "build_cli_command_tree",
    "cli_redaction_flag_spec",
    "compile_tasks_index",
    "compute_approval_args_hash",
    "detect_caller_environment",
    "evaluate_security_gate",
    "extract_global_flags",
    "format_canonical_cli_command",
    "invoke_ephemeral_daemon_rpc_for_entry",
    "main",
    "register_cli_kernel_factory",
    "render_task_help",
    "resolve_cli_invocation",
)
