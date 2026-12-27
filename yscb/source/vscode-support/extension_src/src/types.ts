export type JsonPrimitive = string | number | boolean | null;
export type JsonValue = JsonPrimitive | JsonObject | JsonValue[];
export type JsonObject = { [key: string]: JsonValue };

export type LocalViewCommand =
  | "open_file"
  | "open_preview"
  | "open_preview_side"
  | "reveal_in_explorer"
  | "copy_relative_path"
  | "copy_path";

export interface ViewActionSpec {
  id: string;
  title: string;
  task_id?: string | null;
  local_command?: LocalViewCommand | null;
  icon: string;
  inline: boolean;
  run_in_terminal?: boolean;
  default_args: JsonObject;
  confirm_message?: string;
  cli_command_path?: string[];
  cli_positional_fields?: string[];
  security_tier?: string;
  interactive_tty?: boolean;
}

export interface ContributedViewRuntimeSpec {
  view_id: string;
  owner: string;
  id: string;
  title: string;
  provider_task: string;
  watch_globs: string[];
  order: number;
  offline_snapshot_uri: string | null;
  render_mode?: "tree" | "dashboard";
  include_git_changes?: boolean;
  git_changes_exclude_uris?: string[];
  header_actions: ViewActionSpec[];
  item_actions: ViewActionSpec[];
}

export interface ContributedStatusBarRuntimeSpec {
  id: string;
  owner: string;
  provider_task: string;
  watch_globs: string[];
  offline_snapshot_uri: string | null;
  alignment: "left" | "right";
  priority: number;
}

export interface ContributedDiagnosticsRuntimeSpec {
  id: string;
  owner: string;
  title: string;
  provider_task: string;
  watch_globs: string[];
}

export interface WorkspaceManifest {
  protocol_version: number;
  host_dir_rel: string;
  yscb_root_rel: string;
  yscb_entry_rel: string;
  python_executable_hint: string;
  agent_env_prefixes: string[];
  status_poll_ms: number;
  hidden_modules?: string[];
  uri_mounts: Record<string, string>;
  contributes: {
    views: ContributedViewRuntimeSpec[];
    status_bar: ContributedStatusBarRuntimeSpec[];
    diagnostics: ContributedDiagnosticsRuntimeSpec[];
  };
  extension_bundle_sha256: string;
  package_json_sha256: string;
}

export interface DaemonEndpointFile {
  pid: number;
  host: string;
  port: number;
  boot_id: string;
  auth_token: string;
  workspace_root: string;
}

export interface PeriodicScheduleSnapshot {
  task_id: string;
  enabled: boolean;
  interval_sec: number;
  in_flight: boolean;
  last_completed_utc_ms: number | null;
  next_due_in_sec: number | null;
}

export interface DaemonStatusSnapshot {
  state: string;
  pid: number;
  boot_id: string;
  port: number;
  uptime_sec: number;
  idle_ttl_remaining_sec: number | null;
  active_foreground_calls: number;
  tasks_handled: number;
  active_tier1_workers: Array<Record<string, JsonValue>>;
  degraded_modules: string[];
  background_error_count: number;
  profiler_summary: JsonObject;
  recent_background_errors: JsonObject[];
  in_flight_tasks: JsonObject[];
  active_locks: JsonObject[];
  quiesce_state: JsonObject;
  daemon_rss_mb: number;
  total_in_flight_tasks: number;
  active_background_turns: number;
  queued_background_events: number;
  periodic_schedules: PeriodicScheduleSnapshot[];
}

export interface QuickPickItemSpec {
  label: string;
  value: string;
  description?: string;
}

export interface ViewNodeCommand {
  kind: "open_file" | "open_diff" | "open_git_diff" | "run_task" | "pick_and_run" | "open_config";
  target_uri?: string | null;
  left_uri?: string | null;
  right_uri?: string | null;
  line?: number | null;
  preview?: boolean;
  task_id?: string | null;
  args?: JsonObject;
  pick_placeholder?: string;
  pick_arg_key?: string | null;
  pick_items?: QuickPickItemSpec[];
  target_module?: string | null;
}

export interface ViewMetricItem {
  label: string;
  value: string;
  subtext?: string;
  tone?: "" | "green" | "yellow" | "red" | "blue" | "muted";
  tooltip?: string;
}

export interface ViewHeaderCard {
  title: string;
  subtitle?: string;
  badge?: string;
  badge_tone?: "" | "green" | "yellow" | "red" | "blue" | "muted";
  breadcrumb_label?: string;
  breadcrumb_tooltip?: string;
  breadcrumb_command?: ViewNodeCommand | null;
  breadcrumb_resource_uri?: string | null;
  progress_done?: number | null;
  progress_total?: number | null;
  progress_label?: string;
  alert_text?: string;
  alert_tone?: "" | "yellow" | "red" | "blue";
  metrics?: ViewMetricItem[];
  resource_uri?: string | null;
  resource_kind?: "" | "file" | "dir";
  command?: ViewNodeCommand | null;
  action_ids?: string[];
  action_args?: Record<string, JsonObject>;
}

export interface ViewNode {
  id: string;
  label: string;
  description?: string;
  tooltip?: string;
  icon?: string;
  icon_color?: "" | "green" | "yellow" | "red" | "blue" | "muted";
  expanded?: boolean;
  command?: ViewNodeCommand | null;
  action_ids?: string[];
  action_args?: Record<string, JsonObject>;
  children?: ViewNode[];
  resource_uri?: string | null;
  resource_kind?: "" | "file" | "dir";
}

export interface ViewTreeResponse {
  protocol_version: number;
  nodes: ViewNode[];
  empty_message?: string;
  header_card?: ViewHeaderCard | null;
}

export interface StatusBarBadgeResponse {
  visible: boolean;
  text: string;
  tooltip?: string;
  severity?: "normal" | "warning" | "error";
  command?: ViewNodeCommand | null;
}

export interface WorkspaceDiagnosticItem {
  file_uri: string;
  message: string;
  line?: number;
  column?: number;
  severity?: "error" | "warning" | "info";
  code?: string;
}

export interface WorkspaceDiagnosticsResponse {
  items: WorkspaceDiagnosticItem[];
}

export interface DaemonStatusBarState {
  text: string;
  collapsedTitle: string;
  tooltip: string;
  severity: "normal" | "warning" | "error";
}

export interface DaemonLogShortcuts {
  latestDaemonLogUri: string | null;
  latestPerfLogUri: string | null;
}

export interface ConfigInspectData {
  module: string;
  effective: JsonObject;
  schema: JsonObject | null;
  project_layer?: JsonObject;
  local_layer?: JsonObject;
  configured_local_secrets?: string[];
}
