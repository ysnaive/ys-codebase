import { DaemonStatusSnapshot, ViewNode, ViewTreeResponse } from "./types";

export const MAX_CONCURRENT_BG_VIEWS = 4;
export const WATCH_DEBOUNCE_MS = 350;
export const MAX_VIEW_TREE_DEPTH = 12;
export const MAX_VIEW_TOTAL_NODES = 1000;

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

  setVisible(providerId: string, isVisible: boolean): void {
    this.visible.set(providerId, isVisible);
    if (isVisible && this.stale.has(providerId)) {
      this.stale.delete(providerId);
      this.triggerNow(providerId);
    }
  }

  scheduleDebounced(providerId: string): void {
    if (this.disposed) {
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
    if (this.disposed) {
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
      } finally {
        this.releaseSlot();
      }
    } finally {
      this.inFlight.delete(providerId);
      if (!this.disposed && this.dirty.has(providerId)) {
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

export function buildDaemonRuntimeNodes(
  connectionState: string,
  snap: DaemonStatusSnapshot | null,
): ViewNode[] {
  if (!snap || connectionState !== "ONLINE") {
    return [
      {
        id: "daemon:state",
        label: `Daemon: ${connectionState}`,
        description: "Click Start Daemon in title bar to wake",
        icon: "circle-slash",
        icon_color: "muted",
      },
    ];
  }
  const ttlStr = snap.idle_ttl_remaining_sec === null ? "exempt" : `${Math.round(snap.idle_ttl_remaining_sec)}s`;
  const overflow = Math.max(0, snap.total_in_flight_tasks - snap.in_flight_tasks.length);
  const inFlightLabel = overflow > 0
    ? `In-Flight Tasks (${snap.in_flight_tasks.length} +${overflow} more)`
    : `In-Flight Tasks (${snap.total_in_flight_tasks})`;
  const nodes: ViewNode[] = [
    {
      id: "daemon:state",
      label: `State: ${snap.state}`,
      description: `PID ${snap.pid} | RSS ${snap.daemon_rss_mb.toFixed(1)} MiB | TTL ${ttlStr}`,
      icon: snap.state === "READY" ? "pass-filled" : "sync",
      icon_color: snap.state === "READY" ? "green" : "yellow",
    },
    {
      id: "daemon:queues",
      label: `Handled: ${snap.tasks_handled}`,
      description: `fg=${snap.active_foreground_calls} bg=${snap.active_background_turns} queued=${snap.queued_background_events}`,
      icon: "pulse",
    },
    {
      id: "daemon:inflight",
      label: inFlightLabel,
      icon: "loading",
      expanded: snap.in_flight_tasks.length > 0,
      children: snap.in_flight_tasks.map((t, idx) => ({
        id: `daemon:inflight:${idx}`,
        label: String(t.task_id ?? "task"),
        description: `${String(t.stage ?? "")} (${String(t.elapsed_ms ?? 0)}ms)`,
        icon: "gear",
      })),
    },
    {
      id: "daemon:periodic",
      label: `Periodic Schedules (${snap.periodic_schedules.length})`,
      icon: "clock",
      children: snap.periodic_schedules.map((p) => ({
        id: `daemon:periodic:${p.task_id}`,
        label: p.task_id,
        description: p.enabled
          ? p.in_flight
            ? "running"
            : `due in ${p.next_due_in_sec ?? 0}s (every ${p.interval_sec}s)`
          : "disabled",
        icon: p.enabled ? "history" : "circle-slash",
      })),
    },
    {
      id: "daemon:workers",
      label: `Tier 1 Workers (${snap.active_tier1_workers.length})`,
      icon: "server-process",
      children: snap.active_tier1_workers.map((w, idx) => ({
        id: `daemon:worker:${idx}`,
        label: String(w.venv_group ?? w.group ?? `worker-${idx}`),
        description: `PID ${String(w.pid ?? "?")} | RSS ${String(w.rss_mb ?? "?")} MiB`,
        icon: "vm",
      })),
    },
  ];
  return nodes;
}
