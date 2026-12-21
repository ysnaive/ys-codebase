"""職責:CLI路由/審批/Help/main門面
信任:子模組驗argv/env/JSON
並發:匯入零I/O
"""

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
    detect_caller_mode,
)
from core.surface.cli.entrypoint import (
    CLI_DEFAULT_PROVIDER_URL,
    CLI_DEFAULT_SELF_UPDATE_URL,
    CORE_BOOTSTRAP_PROTOCOL_VERSION,
    CliDispatcherPort,
    CliKernelFactoryFn,
    CliKernelSession,
    main,
    register_cli_kernel_factory,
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
    compile_tasks_index,
)
from core.surface.cli.parser import (
    CliCommandNode,
    CliRouteKind,
    CliRouteResolution,
    GlobalCliFlags,
    build_cli_command_tree,
    extract_global_flags,
    resolve_cli_invocation,
)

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
    "compile_tasks_index",
    "compute_approval_args_hash",
    "detect_caller_environment",
    "detect_caller_mode",
    "evaluate_security_gate",
    "extract_global_flags",
    "main",
    "register_cli_kernel_factory",
    "render_task_help",
    "resolve_cli_invocation",
)
