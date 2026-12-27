import {
  DaemonLogShortcuts,
  DaemonStatusBarState,
  DaemonStatusSnapshot,
  JsonObject,
  ViewNode,
  ViewTreeResponse,
} from "./types";

export const MAX_CONCURRENT_BG_VIEWS = 4;
export const WATCH_DEBOUNCE_MS = 350;
export const MAX_VIEW_TREE_DEPTH = 12;
export const MAX_VIEW_TOTAL_NODES = 1000;
const MODULE_ID_RE = /^[a-z][a-z0-9_-]{0,63}$/;
const BUILTIN_PROTECTED_MODULES = new Set<string>(["core", "vscode-support"]);

const HARD_EXCLUDED_SEGMENTS = new Set<string>([".git", "node_modules", ".venv", "__pycache__"]);

export function isWatchPathExcluded(relPosixPath: string, yscbRootRel: string, explicitCacheGlob = false): boolean {
  const norm = relPosixPath.replace(/\\/g, "/").replace(/^\/+/, "");
  const segs = norm.split("/");
  for (const seg of segs) {
    if (HARD_EXCLUDED_SEGMENTS.has(seg)) {
      return true;
    }
  }
  if (!explicitCacheGlob) {
    const cleanYscb = yscbRootRel.replace(/\\/g, "/").replace(/^\.\//, "").replace(/\/+$/, "");
    const cachePrefix = cleanYscb && cleanYscb !== "." ? `${cleanYscb}/.cache/` : ".cache/";
    if (norm.startsWith(cachePrefix) || norm.includes("/.cache/")) {
      return true;
    }
  }
  return false;
}

/**
 * Anti-avalanche background refresh coordinator:
 * - 350ms trailing debounce per provider
 * - Visibility gate (marks stale=true without RPC when hidden)
 * - Per-provider single-flight with trailing dirty coalescing
 * - Global concurrency semaphore capped at MAX_CONCURRENT_BG_VIEWS = 4
 */
export class RefreshCoordinator {
  private readonly timers = new Map<string, NodeJS.Timeout>();
  private readonly inFlight = new Set<string>();
  private readonly dirty = new Set<string>();
  private readonly visible = new Map<string, boolean>();
  private readonly stale = new Set<string>();
  private readonly suspended = new Set<string>();
  private readonly runners = new Map<string, () => Promise<void>>();
  private readonly waitQueue: Array<() => void> = [];
  private activeCount = 0;
  private disposed = false;

  constructor(
    private readonly debounceMs = WATCH_DEBOUNCE_MS,
    private readonly maxConcurrent = MAX_CONCURRENT_BG_VIEWS,
  ) {}

  register(providerId: string, runner: () => Promise<void>, initiallyVisible = true): void {
    this.runners.set(providerId, runner);
    this.visible.set(providerId, initiallyVisible);
  }

  setVisible(providerId: string, isVisible: boolean): boolean {
    this.visible.set(providerId, isVisible);
    if (isVisible && this.stale.has(providerId) && !this.suspended.has(providerId)) {
      this.stale.delete(providerId);
      this.triggerNow(providerId);
      return true;
    }
    return false;
  }

  setSuspended(providerId: string, isSuspended: boolean): void {
    if (isSuspended) {
      this.suspended.add(providerId);
      const existing = this.timers.get(providerId);
      if (existing) {
        clearTimeout(existing);
        this.timers.delete(providerId);
      }
      this.dirty.delete(providerId);
      this.stale.delete(providerId);
      return;
    }
    const wasSuspended = this.suspended.delete(providerId);
    if (wasSuspended) {
      if (this.visible.get(providerId) === false) {
        this.stale.add(providerId);
      } else {
        this.triggerNow(providerId);
      }
    }
  }

  scheduleDebounced(providerId: string): void {
    if (this.disposed || this.suspended.has(providerId)) {
      return;
    }
    if (this.visible.get(providerId) === false) {
      this.stale.add(providerId);
      return;
    }
    const existing = this.timers.get(providerId);
    if (existing) {
      clearTimeout(existing);
    }
    const timer = setTimeout(() => {
      this.timers.delete(providerId);
      this.triggerNow(providerId);
    }, this.debounceMs);
    this.timers.set(providerId, timer);
  }

  triggerNow(providerId: string): void {
    if (this.disposed || this.suspended.has(providerId)) {
      return;
    }
    if (this.visible.get(providerId) === false) {
      this.stale.add(providerId);
      return;
    }
    if (this.inFlight.has(providerId)) {
      this.dirty.add(providerId);
      return;
    }
    void this.executeSingleFlight(providerId);
  }

  private acquireSlot(): Promise<void> {
    if (this.activeCount < this.maxConcurrent) {
      this.activeCount += 1;
      return Promise.resolve();
    }
    return new Promise((resolve) => {
      this.waitQueue.push(() => {
        this.activeCount += 1;
        resolve();
      });
    });
  }

  private releaseSlot(): void {
    this.activeCount = Math.max(0, this.activeCount - 1);
    const next = this.waitQueue.shift();
    if (next) {
      next();
    }
  }

  private async executeSingleFlight(providerId: string): Promise<void> {
    const runner = this.runners.get(providerId);
    if (!runner) {
      return;
    }
    this.inFlight.add(providerId);
    try {
      await this.acquireSlot();
      try {
        if (!this.disposed) {
          await runner();
        }
      } catch {
        // Isolate runner exceptions to prevent UnhandledPromiseRejection on fire-and-forget triggers
      } finally {
        this.releaseSlot();
      }
    } finally {
      this.inFlight.delete(providerId);
      if (!this.disposed && !this.suspended.has(providerId) && this.dirty.has(providerId)) {
        this.dirty.delete(providerId);
        if (this.visible.get(providerId) !== false) {
          void this.executeSingleFlight(providerId);
        } else {
          this.stale.add(providerId);
        }
      }
    }
  }

  dispose(): void {
    this.disposed = true;
    for (const t of this.timers.values()) {
      clearTimeout(t);
    }
    this.timers.clear();
    this.dirty.clear();
    this.stale.clear();
  }
}

export function sanitizeViewTree(resp: ViewTreeResponse): ViewNode[] {
  let count = 0;
  function walk(nodes: readonly ViewNode[], depth: number): ViewNode[] {
    if (depth > MAX_VIEW_TREE_DEPTH || count >= MAX_VIEW_TOTAL_NODES) {
      return [];
    }
    const out: ViewNode[] = [];
    for (const n of nodes) {
      if (count >= MAX_VIEW_TOTAL_NODES) {
        break;
      }
      count += 1;
      const children = Array.isArray(n.children) ? walk(n.children, depth + 1) : [];
      out.push({ ...n, children });
    }
    return out;
  }
  return walk(Array.isArray(resp.nodes) ? resp.nodes : [], 1);
}

export interface NodeResourceInfo {
  uri: string;
  kind: "file" | "dir";
  isMarkdown: boolean;
}

export function resolveNodeResource(node: ViewNode | undefined | null): NodeResourceInfo | null {
  if (!node || typeof node !== "object") {
    return null;
  }
  const explicitUri = typeof node.resource_uri === "string" && node.resource_uri.trim() ? node.resource_uri.trim() : null;
  const cmdUri =
    node.command?.kind === "open_file" && typeof node.command.target_uri === "string" && node.command.target_uri.trim()
      ? node.command.target_uri.trim()
      : null;
  const uri = explicitUri ?? cmdUri;
  if (!uri) {
    return null;
  }
  const kind: "file" | "dir" = node.resource_kind === "dir" ? "dir" : "file";
  const isMarkdown = kind === "file" && uri.toLowerCase().endsWith(".md");
  return { uri, kind, isMarkdown };
}

export function buildNodeContextValue(node: ViewNode, allowedActionIds: ReadonlySet<string>): string | undefined {
  const tokens: string[] = [];
  const res = resolveNodeResource(node);
  if (res) {
    tokens.push("res:any", res.kind === "dir" ? "res:dir" : "res:file");
    if (res.isMarkdown) {
      tokens.push("res:md");
    }
  }
  if (Array.isArray(node.action_ids) && node.action_ids.length > 0) {
    for (const id of node.action_ids) {
      if (allowedActionIds.has(id)) {
        tokens.push(`act:${id}`);
      }
    }
  }
  return tokens.length > 0 ? `yscbNode ${tokens.join(" ")}` : undefined;
}

export function buildWebviewContextAttrs(
  viewId: string,
  nodeId: string,
  node: ViewNode,
  allowedActionIds: ReadonlySet<string>,
): Record<string, string | boolean> | null {
  const res = resolveNodeResource(node);
  const validActs = Array.isArray(node.action_ids)
    ? node.action_ids.filter((id) => allowedActionIds.has(id))
    : [];
  if (!res && validActs.length === 0) {
    return null;
  }
  const ctx: Record<string, string | boolean> = {
    webviewSection: "yscbNode",
    preventDefaultContextMenuItems: true,
    yscbViewId: viewId,
    yscbNodeId: nodeId,
  };
  if (res) {
    ctx.yscbResAny = true;
    if (res.kind === "dir") {
      ctx.yscbResDir = true;
    } else {
      ctx.yscbResFile = true;
      if (res.isMarkdown) {
        ctx.yscbResMd = true;
      }
    }
  }
  for (const aid of validActs) {
    ctx[`yscbAct_${aid}`] = true;
  }
  return ctx;
}

/**
 * Tracks Daemon tasks_handled while subtracting background RPCs initiated by this
 * extension itself, preventing 2s self-feedback refresh loops while keeping
 * external CLI/Agent mutations live.
 */
export class DaemonRefreshTracker {
  private lastBootId: string | null = null;
  private lastTasksHandled: number | null = null;
  private selfBudget = 0;
  private inFlightSelf = 0;
  private preAbsorbedInFlight = 0;

  recordSelfDispatch(): void {
    this.selfBudget += 1;
  }

  cancelSelfDispatch(): void {
    if (this.selfBudget > 0) {
      this.selfBudget -= 1;
    }
  }

  beginSelfCall(): void {
    this.inFlightSelf += 1;
  }

  finishSelfCall(counted: boolean): void {
    if (this.inFlightSelf > 0) {
      this.inFlightSelf -= 1;
    }
    if (this.preAbsorbedInFlight > 0) {
      this.preAbsorbedInFlight -= 1;
      return;
    }
    if (counted && this.lastBootId !== null) {
      this.selfBudget += 1;
    }
  }

  reset(): void {
    this.lastBootId = null;
    this.lastTasksHandled = null;
    this.selfBudget = 0;
    this.inFlightSelf = 0;
    this.preAbsorbedInFlight = 0;
  }

  observeSnapshot(bootId: string, tasksHandled: number): boolean {
    if (this.lastBootId === null || this.lastTasksHandled === null) {
      this.lastBootId = bootId;
      this.lastTasksHandled = tasksHandled;
      this.selfBudget = 0;
      this.preAbsorbedInFlight = 0;
      return false;
    }
    if (bootId !== this.lastBootId) {
      this.lastBootId = bootId;
      this.lastTasksHandled = tasksHandled;
      this.selfBudget = 0;
      this.preAbsorbedInFlight = 0;
      return true;
    }
    const delta = Math.max(0, tasksHandled - this.lastTasksHandled);
    this.lastTasksHandled = tasksHandled;
    if (delta === 0) {
      return false;
    }
    const absorbedCompleted = Math.min(delta, this.selfBudget);
    this.selfBudget -= absorbedCompleted;
    let remaining = delta - absorbedCompleted;
    if (remaining > 0) {
      const availableInFlight = Math.max(0, this.inFlightSelf - this.preAbsorbedInFlight);
      const absorbedInFlight = Math.min(remaining, availableInFlight);
      this.preAbsorbedInFlight += absorbedInFlight;
      remaining -= absorbedInFlight;
    }
    return remaining > 0;
  }
}

export interface GitChangedFileItem {
  relPosixPath: string;
  badge: string;
  badgeColor: "" | "green" | "yellow" | "red" | "blue" | "muted";
}

export function isPathUnderAnyPrefix(relPosixPath: string, excludePrefixes: readonly string[]): boolean {
  const norm = relPosixPath.replace(/\\/g, "/").replace(/^\/+/, "");
  for (const rawPref of excludePrefixes) {
    const pref = rawPref.replace(/\\/g, "/").replace(/^\/+/, "").replace(/\/+$/, "");
    if (!pref || pref === ".") {
      continue;
    }
    if (norm === pref || norm.startsWith(`${pref}/`)) {
      return true;
    }
  }
  return false;
}

export function buildGitChangedSectionNode(
  items: readonly GitChangedFileItem[],
  excludePrefixes: readonly string[],
): ViewNode | null {
  const filtered = items
    .filter((it) => it.relPosixPath && !isPathUnderAnyPrefix(it.relPosixPath, excludePrefixes))
    .sort((a, b) => a.relPosixPath.localeCompare(b.relPosixPath));
  if (filtered.length === 0) {
    return null;
  }
  const children: ViewNode[] = filtered.slice(0, 100).map((it) => {
    const slash = it.relPosixPath.lastIndexOf("/");
    const base = slash >= 0 ? it.relPosixPath.slice(slash + 1) : it.relPosixPath;
    const dir = slash >= 0 ? it.relPosixPath.slice(0, slash) : "";
    const uri = `project://${it.relPosixPath}`;
    return {
      id: `yscb:git:file:${it.relPosixPath}`,
      label: `${it.badge}  ${base}`,
      description: dir,
      tooltip: `[${it.badge}] ${it.relPosixPath} (Click for Git Diff)`,
      icon: "diff",
      icon_color: it.badgeColor,
      command: { kind: "open_git_diff", target_uri: uri },
      resource_uri: uri,
      resource_kind: "file",
    };
  });
  if (filtered.length > 100) {
    children.push({
      id: "yscb:git:overflow",
      label: `… and ${filtered.length - 100} more changed file(s)`,
      icon: "ellipsis",
      icon_color: "muted",
    });
  }
  return {
    id: "yscb:git:changed",
    label: `Changed Files (${filtered.length})`,
    icon: "git-branch",
    icon_color: "blue",
    expanded: false,
    children,
  };
}

export function insertGitChangedSection(nodes: readonly ViewNode[], gitNode: ViewNode | null): ViewNode[] {
  if (!gitNode) {
    return [...nodes];
  }
  const out = [...nodes];
  const firstGroupIdx = out.findIndex((n) => Array.isArray(n.children) && n.children.length > 0);
  if (firstGroupIdx >= 0) {
    out.splice(firstGroupIdx, 0, gitNode);
  } else {
    out.push(gitNode);
  }
  return out;
}

export function isProtectedBuiltinModule(modId: string): boolean {
  return BUILTIN_PROTECTED_MODULES.has(modId);
}

export function computeNextHiddenModules(
  current: readonly string[],
  modId: string,
  hide: boolean,
): string[] {
  if (!MODULE_ID_RE.test(modId)) {
    throw new Error(`Invalid module ID: '${modId}'`);
  }
  const next = new Set<string>();
  for (const item of current) {
    if (typeof item === "string" && MODULE_ID_RE.test(item)) {
      next.add(item);
    }
  }
  if (hide) {
    next.add(modId);
  } else {
    next.delete(modId);
  }
  return Array.from(next).sort();
}

export function formatDurationSec(rawSec: number): string {
  const sec = Number.isFinite(rawSec) && rawSec >= 0 ? Math.floor(rawSec) : 0;
  if (sec < 60) {
    return `${sec}s`;
  }
  const mins = Math.floor(sec / 60);
  const remSec = sec % 60;
  if (mins < 60) {
    return remSec > 0 ? `${mins}m ${remSec}s` : `${mins}m`;
  }
  const hrs = Math.floor(mins / 60);
  const remMin = mins % 60;
  return remMin > 0 ? `${hrs}h ${remMin}m` : `${hrs}h`;
}

export function formatQuiesceSummary(rawQ: JsonObject | undefined): string | null {
  if (!rawQ || typeof rawQ !== "object" || Array.isArray(rawQ)) {
    return null;
  }
  const draining = rawQ.draining === true;
  const quiesced = rawQ.quiesced === true;
  const resuming = rawQ.resuming === true;
  const reloadingAll = rawQ.reloading_all === true;
  const relMods = Array.isArray(rawQ.reloading_modules)
    ? rawQ.reloading_modules.map((m) => String(m)).filter((m) => m.length > 0)
    : [];
  const waiters = typeof rawQ.quiesce_waiters === "number" && rawQ.quiesce_waiters > 0 ? rawQ.quiesce_waiters : 0;
  if (!draining && !quiesced && !resuming && !reloadingAll && relMods.length === 0 && waiters === 0) {
    return null;
  }
  const parts: string[] = [];
  if (quiesced) parts.push("quiesced");
  if (draining) parts.push("draining");
  if (resuming) parts.push("resuming");
  if (reloadingAll) parts.push("reloading_all");
  if (relMods.length > 0) parts.push(`reloading=[${relMods.join(", ")}]`);
  if (typeof rawQ.epoch === "number") parts.push(`epoch=${rawQ.epoch}`);
  if (rawQ.leased === true) parts.push("leased");
  if (waiters > 0) parts.push(`waiters=${waiters}`);
  return parts.join(", ");
}

function safeNum(val: unknown, fallback = 0): number {
  return typeof val === "number" && Number.isFinite(val) ? val : fallback;
}

function formatCoarseDurationSec(rawSec: number): string {
  const sec = Number.isFinite(rawSec) && rawSec >= 0 ? Math.floor(rawSec) : 0;
  if (sec < 60) {
    return "<1m";
  }
  const mins = Math.floor(sec / 60);
  if (mins < 60) {
    return `${mins}m`;
  }
  const hrs = Math.floor(mins / 60);
  const remMin = mins % 60;
  return remMin > 0 ? `${hrs}h ${remMin}m` : `${hrs}h`;
}

export function buildDaemonStatusBarState(
  connectionState: string,
  snap: DaemonStatusSnapshot | null,
  busyAction: "starting" | "stopping" | "reloading" | null = null,
): DaemonStatusBarState {
  // Keep status bar text fixed to "YSCB" (only changing icon and background tint) to achieve 0px zero-jitter.
  if (busyAction === "reloading") {
    return {
      text: "$(sync~spin) YSCB",
      collapsedTitle: "Daemon · RELOADING",
      tooltip: "**YS-Codebase Daemon** — Reloading workspace modules...\n\nClick to open the YS-Codebase panel.",
      severity: "normal",
    };
  }
  if (busyAction === "starting" || connectionState === "CONNECTING") {
    return {
      text: "$(sync~spin) YSCB",
      collapsedTitle: "Daemon · STARTING",
      tooltip: "**YS-Codebase Daemon** — Connecting...\n\nClick to open the YS-Codebase panel.",
      severity: "normal",
    };
  }
  if (busyAction === "stopping" || connectionState === "STOPPING") {
    return {
      text: "$(sync~spin) YSCB",
      collapsedTitle: "Daemon · STOPPING",
      tooltip: "**YS-Codebase Daemon** — Stopping...\n\nClick to open the YS-Codebase panel.",
      severity: "warning",
    };
  }
  if (!snap || connectionState !== "ONLINE") {
    return {
      text: "$(circle-slash) YSCB",
      collapsedTitle: "Daemon · OFFLINE",
      tooltip: [
        "**YS-Codebase Daemon** — `OFFLINE`",
        "",
        "Daemon is sleeping (will not auto-wake).",
        "",
        "[$(play) Start Daemon](command:yscb.startDaemon) · [$(output) Latest Log](command:yscb.openLatestDaemonLog)",
      ].join("\n"),
      severity: "normal",
    };
  }

  const rssInt = Math.round(safeNum(snap.daemon_rss_mb));
  const ttlCoarse = snap.idle_ttl_remaining_sec === null ? "exempt" : `~${formatCoarseDurationSec(safeNum(snap.idle_ttl_remaining_sec))}`;
  const uptimeCoarse = formatCoarseDurationSec(safeNum(snap.uptime_sec));
  const degraded = Array.isArray(snap.degraded_modules) ? snap.degraded_modules : [];
  const bgErrs = safeNum(snap.background_error_count);
  const locks = Array.isArray(snap.active_locks) ? snap.active_locks : [];
  const workers = Array.isArray(snap.active_tier1_workers) ? snap.active_tier1_workers : [];
  const inFlightCount = Math.max(
    safeNum(snap.total_in_flight_tasks),
    Array.isArray(snap.in_flight_tasks) ? snap.in_flight_tasks.length : 0,
  );
  const activeTurns = safeNum(snap.active_foreground_calls) + safeNum(snap.active_background_turns);
  const quiesce = formatQuiesceSummary(snap.quiesce_state);
  const rawQ = snap.quiesce_state;
  const stateUpper = String(snap.state || "UNKNOWN").toUpperCase();
  const isReloading =
    stateUpper === "RELOADING" ||
    Boolean(
      rawQ &&
        typeof rawQ === "object" &&
        !Array.isArray(rawQ) &&
        (rawQ.reloading_all === true || (Array.isArray(rawQ.reloading_modules) && rawQ.reloading_modules.length > 0)),
    );
  const isRunning = !isReloading && (inFlightCount > 0 || activeTurns > 0 || stateUpper !== "READY");

  const alerts: string[] = [];
  if (degraded.length > 0) alerts.push(`degraded:${degraded.length}`);
  if (bgErrs > 0) alerts.push(`bgErr:${bgErrs}`);

  let severity: "normal" | "warning" | "error" = "normal";
  let icon = isReloading || isRunning ? "$(sync~spin)" : "$(pulse)";
  if (alerts.length > 0) {
    severity = degraded.length > 0 ? "error" : "warning";
    icon = "$(warning)";
  } else if (quiesce && !isReloading) {
    severity = "warning";
    icon = "$(debug-pause)";
  }

  const text = `${icon} YSCB`;
  const collapsedTitle = isReloading
    ? `Daemon · RELOADING (${rssInt}M)`
    : isRunning
      ? `Daemon · RUNNING (${rssInt}M)`
      : alerts.length > 0
        ? `Daemon · ${stateUpper} (${alerts.join(", ")})`
        : `Daemon · READY (${rssInt}M)`;

  // Use minute/integer-level values in hover tooltip so 2s polling never causes hover popup flicker.
  const stateBadge = isReloading ? "RELOAD" : isRunning ? "RUNNING" : stateUpper;
  const tooltipLines = [
    `**YS-Codebase Daemon** — \`${stateBadge}\``,
    "",
    `- **PID / Port**: \`${snap.pid}\` / \`${snap.port}\``,
    `- **Memory / Uptime**: \`~${rssInt} MiB\` · \`${uptimeCoarse}\``,
    `- **Idle TTL**: \`${ttlCoarse}\``,
    `- **Tasks**: handled \`${safeNum(snap.tasks_handled)}\` · in-flight \`${inFlightCount}\` · workers \`${workers.length}\``,
    `- **Health**: locks \`${locks.length}\` · degraded \`${degraded.length}\` · bg errors \`${bgErrs}\``,
  ];
  if (quiesce) tooltipLines.push(`- **Quiesce**: \`${quiesce}\``);
  tooltipLines.push(
    "",
    "[$(refresh) Reload](command:yscb.reloadDaemon) · [$(debug-stop) Stop](command:yscb.stopDaemon) · [$(output) Daemon Log](command:yscb.openLatestDaemonLog)",
  );
  return { text, collapsedTitle, tooltip: tooltipLines.join("\n"), severity };
}

function buildUriSpacesNode(uriMounts?: Record<string, string>): ViewNode | null {
  if (!uriMounts) {
    return null;
  }
  const entries = Object.entries(uriMounts);
  if (entries.length === 0) {
    return null;
  }
  return {
    id: "daemon:spaces",
    label: `URI Spaces (${entries.length})`,
    icon: "folder-library",
    expanded: false,
    children: entries.map(([scheme, rel]) => ({
      id: `mount:${scheme}`,
      label: `${scheme}://`,
      description: rel,
      tooltip: `${scheme}:// -> ${rel}`,
      icon: "folder",
    })),
  };
}

function buildLogShortcutNodes(logs?: DaemonLogShortcuts): ViewNode | null {
  if (!logs) {
    return null;
  }
  return {
    id: "daemon:logs",
    label: "Logs & Diagnostics",
    icon: "output",
    children: [
      {
        id: "daemon:logs:daemon",
        label: "Latest Daemon Log",
        description: logs.latestDaemonLogUri ? logs.latestDaemonLogUri.split("/").pop() : "No log file yet",
        tooltip: logs.latestDaemonLogUri ?? "No .jsonl files found under cache://logs/daemon/",
        icon: "file-text",
        command: logs.latestDaemonLogUri ? { kind: "open_file", target_uri: logs.latestDaemonLogUri } : null,
      },
      {
        id: "daemon:logs:perf",
        label: "Latest Perf Trace",
        description: logs.latestPerfLogUri ? logs.latestPerfLogUri.split("/").pop() : "No trace file yet",
        tooltip: logs.latestPerfLogUri ?? "No .jsonl files found under cache://logs/perf/",
        icon: "graph-line",
        command: logs.latestPerfLogUri ? { kind: "open_file", target_uri: logs.latestPerfLogUri } : null,
      },
    ],
  };
}

export function buildDaemonRuntimeNodes(
  connectionState: string,
  snap: DaemonStatusSnapshot | null,
  logs?: DaemonLogShortcuts,
  uriMounts?: Record<string, string>,
): ViewNode[] {
  const logNode = buildLogShortcutNodes(logs);
  const spacesNode = buildUriSpacesNode(uriMounts);
  if (!snap || connectionState !== "ONLINE") {
    const offlineNodes: ViewNode[] = [
      {
        id: "daemon:state",
        label: `Daemon: ${connectionState}`,
        description: "Sleeping",
        tooltip: "Click Start Daemon ($(play)) in status bar or title bar to wake.",
        icon: "circle-slash",
        icon_color: "muted",
      },
    ];
    if (logNode) offlineNodes.push(logNode);
    if (spacesNode) offlineNodes.push(spacesNode);
    return offlineNodes;
  }

  const ttlStr = snap.idle_ttl_remaining_sec === null ? "exempt" : `${Math.round(safeNum(snap.idle_ttl_remaining_sec))}s`;
  const inFlight = Array.isArray(snap.in_flight_tasks) ? snap.in_flight_tasks : [];
  const totalInFlight = Math.max(safeNum(snap.total_in_flight_tasks), inFlight.length);
  const overflow = Math.max(0, totalInFlight - inFlight.length);
  const inFlightLabel = overflow > 0
    ? `In-Flight Tasks (${inFlight.length} +${overflow} more)`
    : `In-Flight Tasks (${totalInFlight})`;
  const degraded = Array.isArray(snap.degraded_modules) ? snap.degraded_modules : [];
  const bgErrs = Array.isArray(snap.recent_background_errors) ? snap.recent_background_errors : [];
  const bgErrCount = Math.max(safeNum(snap.background_error_count), bgErrs.length);
  const activeLocks = Array.isArray(snap.active_locks) ? snap.active_locks : [];
  const quiesceSummary = formatQuiesceSummary(snap.quiesce_state);
  const schedules = Array.isArray(snap.periodic_schedules) ? snap.periodic_schedules : [];
  const workers = Array.isArray(snap.active_tier1_workers) ? snap.active_tier1_workers : [];

  const stateUpper = String(snap.state || "UNKNOWN").toUpperCase();
  const isReady = stateUpper === "READY";
  const uptimeStr = formatDurationSec(safeNum(snap.uptime_sec));
  const nodes: ViewNode[] = [
    {
      id: "daemon:state",
      label: `State: ${stateUpper}`,
      description: `${safeNum(snap.daemon_rss_mb).toFixed(1)} MiB · TTL ${ttlStr}`,
      tooltip: `PID ${snap.pid} | Port ${snap.port} | Up ${uptimeStr} | boot_id=${snap.boot_id}`,
      icon: degraded.length > 0 ? "warning" : isReady ? "pass-filled" : "sync",
      icon_color: degraded.length > 0 ? "red" : isReady ? "green" : "yellow",
      expanded: false,
      children: [
        {
          id: "daemon:meta:pid",
          label: `PID ${snap.pid}`,
          description: `Port ${snap.port}`,
          tooltip: `boot_id=${snap.boot_id}`,
          icon: "symbol-numeric",
        },
        {
          id: "daemon:meta:uptime",
          label: `Uptime: ${uptimeStr}`,
          description: `TTL ${ttlStr}`,
          icon: "watch",
        },
        {
          id: "daemon:queues",
          label: `Handled: ${safeNum(snap.tasks_handled)}`,
          description: `fg=${safeNum(snap.active_foreground_calls)} · bg=${safeNum(snap.active_background_turns)} · queued=${safeNum(snap.queued_background_events)}`,
          icon: "pulse",
        },
      ],
    },
  ];

  if (degraded.length > 0) {
    nodes.push({
      id: "daemon:degraded",
      label: `Degraded Modules (${degraded.length})`,
      icon: "error",
      icon_color: "red",
      expanded: true,
      children: degraded.slice(0, 32).map((m) => ({
        id: `daemon:degraded:${m}`,
        label: String(m),
        description: "degraded",
        icon: "warning",
        icon_color: "red",
      })),
    });
  }

  if (quiesceSummary) {
    nodes.push({
      id: "daemon:quiesce",
      label: "Quiesce / Reload",
      description: quiesceSummary,
      icon: "debug-pause",
      icon_color: "yellow",
    });
  }

  if (totalInFlight > 0) {
    nodes.push({
      id: "daemon:inflight",
      label: inFlightLabel,
      icon: "loading~spin",
      icon_color: "blue",
      expanded: true,
      children: inFlight.slice(0, 64).map((t, idx) => {
        const prio = String(t.priority ?? "fg");
        const stage = String(t.stage ?? "running");
        const elapsed = safeNum(t.elapsed_ms);
        const traceId = typeof t.trace_id === "string" && t.trace_id ? t.trace_id : "";
        const callId = typeof t.call_id === "string" && t.call_id ? t.call_id : "";
        return {
          id: `daemon:inflight:${idx}`,
          label: String(t.task_id ?? "task"),
          description: `[${prio}/${stage}] ${elapsed}ms`,
          tooltip: [traceId ? `trace=${traceId}` : "", callId ? `call=${callId}` : ""].filter(Boolean).join(" | ") || undefined,
          icon: "gear",
        };
      }),
    });
  }

  if (activeLocks.length > 0) {
    nodes.push({
      id: "daemon:locks",
      label: `Active Locks (${activeLocks.length})`,
      icon: "lock",
      icon_color: "yellow",
      expanded: true,
      children: activeLocks.slice(0, 32).map((lk, idx) => {
        const rkey = String(lk.resource_key ?? "resource");
        const mode = String(lk.mode ?? "");
        const holder =
          typeof lk.holder_task_id === "string" && lk.holder_task_id
            ? lk.holder_task_id
            : typeof lk.holder_turn_id === "string" && lk.holder_turn_id
              ? lk.holder_turn_id
              : "<none>";
        const heldMs = safeNum(lk.held_ms);
        const fgW = safeNum(lk.foreground_waiters);
        const bgW = safeNum(lk.background_waiters);
        return {
          id: `daemon:lock:${idx}`,
          label: mode ? `${rkey} [${mode}]` : rkey,
          description: `holder=${holder} (${heldMs}ms, fgW=${fgW}, bgW=${bgW})`,
          icon: "lock",
        };
      }),
    });
  }

  if (bgErrCount > 0) {
    nodes.push({
      id: "daemon:bg_errors",
      label: `Background Errors (${bgErrCount})`,
      icon: "warning",
      icon_color: "red",
      expanded: true,
      children: bgErrs.slice(0, 16).map((err, idx) => {
        const code = typeof err.code === "string" ? err.code : "";
        const src = typeof err.source_task === "string" ? err.source_task : "";
        const msg = typeof err.message === "string" && err.message ? err.message : JSON.stringify(err);
        const head = [code, src].filter(Boolean).join(" / ") || "background";
        return {
          id: `daemon:bgerr:${idx}`,
          label: head,
          description: msg,
          tooltip: `[${head}] ${msg}`,
          icon: "error",
          icon_color: "red",
        };
      }),
    });
  }

  if (schedules.length > 0) {
    nodes.push({
      id: "daemon:periodic",
      label: `Periodic Schedules (${schedules.length})`,
      icon: "clock",
      children: schedules.slice(0, 32).map((p) => ({
        id: `daemon:periodic:${p.task_id}`,
        label: p.task_id,
        description: p.enabled
          ? p.in_flight
            ? "running"
            : `due in ${p.next_due_in_sec ?? 0}s (every ${p.interval_sec}s)`
          : "disabled",
        icon: p.enabled ? "history" : "circle-slash",
      })),
    });
  }

  if (workers.length > 0) {
    nodes.push({
      id: "daemon:workers",
      label: `Tier 1 Workers (${workers.length})`,
      icon: "server-process",
      children: workers.slice(0, 32).map((w, idx) => {
        const grp = String(w.group ?? w.venv_group ?? `worker-${idx}`);
        const pidStr = typeof w.pid === "number" ? String(w.pid) : "?";
        const alive = w.alive !== false;
        const rssStr = safeNum(w.rss_mb).toFixed(1);
        const peakStr = safeNum(w.peak_rss_mb).toFixed(1);
        const recycled = safeNum(w.recycle_count);
        const reason = typeof w.last_recycle_reason === "string" ? w.last_recycle_reason : "";
        const recPart = recycled > 0 ? ` | recycled=${recycled}` : "";
        return {
          id: `daemon:worker:${idx}`,
          label: grp,
          description: `PID ${pidStr} | ${alive ? "alive" : "dead"} | RSS ${rssStr} MiB (peak ${peakStr} MiB)${recPart}`,
          tooltip: `baseline=${safeNum(w.baseline_rss_mb).toFixed(1)} MiB${reason ? ` | last_recycle=${reason}` : ""}`,
          icon: "vm",
          icon_color: alive ? "green" : "red",
        };
      }),
    });
  }

  if (logNode) {
    nodes.push(logNode);
  }
  if (spacesNode) {
    nodes.push(spacesNode);
  }
  return nodes;
}
