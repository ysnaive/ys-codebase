import { DaemonLogShortcuts, DaemonStatusSnapshot, JsonObject, ViewHeaderCard, ViewNode } from "./types";
import { PerfTimingRow } from "./offlineStore";
import {
  computeUnackedDaemonErrors,
  DaemonErrorAckState,
  formatDaemonErrorLine,
  formatDurationSec,
  formatQuiesceSummary,
} from "./viewCoordinator";

export interface DaemonDashboardPayload {
  connectionState: string;
  busyAction: "starting" | "stopping" | "reloading" | null;
  online: boolean;
  badgeText: string;
  badgeTone: "green" | "blue" | "yellow" | "red" | "muted";
  pidPort: string;
  memoryValue: string;
  memorySub: string;
  uptimeValue: string;
  tasksValue: string;
  healthValue: string;
  healthSub: string;
  healthTone: "" | "yellow" | "red" | "muted";
  unackedErrorCount: number;
  errorEntries: string[];
  inFlightCount: number;
  inFlightTask: string;
  inFlightTooltip: string;
  alerts: Array<{ tone: "red" | "yellow" | "muted"; icon: string; text: string }>;
  workers: Array<{ group: string; meta: string }>;
  schedules: Array<{ taskId: string; enabled: boolean; meta: string }>;
  perfRows: Array<{ taskId: string; avgMs: number; count?: number; sourceUri?: string }>;
  logs: DaemonLogShortcuts;
  uriSpaces: Array<{ scheme: string; rel: string }>;
}

function safeNum(v: unknown, fb = 0): number {
  return typeof v === "number" && Number.isFinite(v) ? v : fb;
}

export function buildDaemonDashboardPayload(
  connectionState: string,
  snap: DaemonStatusSnapshot | null,
  busyAction: "starting" | "stopping" | "reloading" | null,
  perfRows: readonly PerfTimingRow[],
  logs: DaemonLogShortcuts,
  uriMounts: Readonly<Record<string, string>>,
  errorAck?: DaemonErrorAckState | null,
): DaemonDashboardPayload {
  const uriSpaces = Object.entries(uriMounts).map(([scheme, rel]) => ({ scheme, rel }));
  const topPerf = [...perfRows]
    .sort((a, b) => b.duration_ms - a.duration_ms)
    .slice(0, 8)
    .map((r) => ({
      taskId: r.task_id,
      avgMs: r.duration_ms,
      count: r.count,
      sourceUri: r.source_uri,
    }));

  if (!snap || connectionState !== "ONLINE") {
    const label =
      busyAction === "starting" || connectionState === "CONNECTING"
        ? "STARTING"
        : busyAction === "stopping" || connectionState === "STOPPING"
          ? "STOPPING"
          : "OFFLINE";
    return {
      connectionState,
      busyAction,
      online: false,
      badgeText: label,
      badgeTone: label === "OFFLINE" ? "muted" : "yellow",
      pidPort: "-",
      memoryValue: "-",
      memorySub: "-",
      uptimeValue: "-",
      tasksValue: "0",
      healthValue: "-",
      healthSub: "0L · 0E",
      healthTone: "muted",
      unackedErrorCount: 0,
      errorEntries: [],
      inFlightCount: 0,
      inFlightTask: "",
      inFlightTooltip: "Daemon is sleeping (zero auto-wake).",
      alerts: [],
      workers: [],
      schedules: [],
      perfRows: topPerf,
      logs,
      uriSpaces,
    };
  }

  const rawQ = snap.quiesce_state;
  const quiesce = formatQuiesceSummary(rawQ);
  const stateUpper = String(snap.state || "UNKNOWN").toUpperCase();
  const isReloading =
    busyAction === "reloading" ||
    stateUpper === "RELOADING" ||
    Boolean(
      rawQ &&
        typeof rawQ === "object" &&
        !Array.isArray(rawQ) &&
        (rawQ.reloading_all === true || (Array.isArray(rawQ.reloading_modules) && rawQ.reloading_modules.length > 0)),
    );
  const inFlightRaw = Array.isArray(snap.in_flight_tasks) ? snap.in_flight_tasks : [];
  const totalInFlight = Math.max(safeNum(snap.total_in_flight_tasks), inFlightRaw.length);
  const queuedBg = safeNum(snap.queued_background_events);
  const activeTurns = safeNum(snap.active_foreground_calls) + safeNum(snap.active_background_turns);
  const isRunning = !isReloading && (totalInFlight > 0 || activeTurns > 0 || stateUpper !== "READY");
  const degraded = Array.isArray(snap.degraded_modules) ? snap.degraded_modules : [];
  const { unackedCount: bgErrCount, unackedErrors: bgErrs } = computeUnackedDaemonErrors(snap, errorAck);
  const locks = Array.isArray(snap.active_locks) ? snap.active_locks : [];
  const workersRaw = Array.isArray(snap.active_tier1_workers) ? snap.active_tier1_workers : [];
  const schedulesRaw = Array.isArray(snap.periodic_schedules) ? snap.periodic_schedules : [];

  // Daemon color semantics: green for normal READY/RUNNING, yellow for RELOADING/quiesce, red for errors/degraded
  let badgeText = isReloading ? "RELOAD" : isRunning ? "RUNNING" : stateUpper;
  let badgeTone: "green" | "blue" | "yellow" | "red" | "muted" = "green";
  if (degraded.length > 0 || bgErrCount > 0) {
    if (degraded.length > 0) badgeText = "DEGRADED";
    badgeTone = "red";
  } else if (isReloading || quiesce) {
    badgeTone = "yellow";
  }

  const workerRssTotal = workersRaw.reduce((acc, w) => acc + safeNum((w as JsonObject).rss_mb), 0);
  const memorySub = workersRaw.length > 0 ? `+${workerRssTotal.toFixed(0)}M · ${workersRaw.length}w` : "daemon";

  const alerts: Array<{ tone: "red" | "yellow" | "muted"; icon: string; text: string }> = [];
  const errorEntries: string[] = [];
  for (const dm of degraded) {
    const txt = `Degraded: ${dm}`;
    alerts.push({ tone: "red", icon: "error", text: txt });
    errorEntries.push(txt);
  }
  if (quiesce) alerts.push({ tone: "yellow", icon: "debug-pause", text: `Quiesce: ${quiesce}` });
  for (const err of bgErrs.slice(-6).reverse()) {
    const line = formatDaemonErrorLine(err);
    alerts.push({ tone: "red", icon: "error", text: line });
    errorEntries.push(line);
  }
  if (bgErrCount > 0 && bgErrs.length === 0) {
    errorEntries.push(`${bgErrCount} background error(s) recorded.`);
  } else if (bgErrCount > Math.min(bgErrs.length, 6)) {
    errorEntries.push(`… +${bgErrCount - Math.min(bgErrs.length, 6)} more background error(s)`);
  }
  for (const lk of locks.slice(0, 6)) {
    const obj = lk as JsonObject;
    const line = `Lock ${String(obj.resource_key ?? obj.name ?? "?")} [${String(obj.mode ?? "locked")}]`;
    alerts.push({ tone: "yellow", icon: "lock", text: line });
  }

  const inFlightRows = inFlightRaw.map((item) => {
    const obj = item as JsonObject;
    const tid = String(obj.task_id ?? "unknown");
    const prio = String(obj.priority ?? "fg");
    const elapsed = Math.round(safeNum(obj.elapsed_ms));
    return { taskId: tid, prio, elapsed };
  });
  const inFlightCount = totalInFlight + queuedBg;
  let inFlightTask = "";
  if (inFlightRows.length > 0) {
    inFlightTask = inFlightRows[0].taskId;
  } else if (queuedBg > 0) {
    inFlightTask = "queued";
  } else if (isReloading) {
    inFlightTask = "reloading";
  } else if (stateUpper !== "READY") {
    inFlightTask = stateUpper.toLowerCase();
  } else if (activeTurns > 0) {
    inFlightTask = "background";
  }
  const tipLines = inFlightRows.map((r, i) => `${i + 1}. ${r.taskId} [${r.prio}] ${r.elapsed}ms`);
  if (totalInFlight > inFlightRows.length) {
    tipLines.push(`… +${totalInFlight - inFlightRows.length} more active`);
  }
  if (queuedBg > 0) {
    tipLines.push(`Queued background events: ${queuedBg}`);
  }
  const inFlightTooltip =
    tipLines.length > 0
      ? tipLines.join("\n")
      : isReloading
        ? "Daemon is reloading modules."
        : stateUpper !== "READY"
          ? `Daemon phase: ${stateUpper}`
          : activeTurns > 0
            ? `Active daemon turns: ${activeTurns}`
            : "No active or queued tasks.";

  const workers = workersRaw.map((w) => {
    const obj = w as JsonObject;
    const grp = String(obj.group ?? obj.venv_group ?? "worker");
    const pid = safeNum(obj.pid);
    const rss = safeNum(obj.rss_mb).toFixed(1);
    const peak = safeNum(obj.peak_rss_mb).toFixed(0);
    const rec = safeNum(obj.recycle_count);
    return { group: grp, meta: `${pid} · ${rss}M/${peak}M${rec > 0 ? ` r${rec}` : ""}` };
  });

  const schedules = schedulesRaw.map((sc) => {
    const due = sc.next_due_in_sec === null ? "" : ` · ${formatDurationSec(sc.next_due_in_sec)}`;
    const tag = sc.in_flight ? "RUN" : sc.enabled ? "ON" : "OFF";
    return {
      taskId: sc.task_id,
      enabled: sc.enabled,
      meta: `${tag} ${Math.round(sc.interval_sec)}s${due}`,
    };
  });

  return {
    connectionState,
    busyAction,
    online: true,
    badgeText,
    badgeTone,
    pidPort: `${snap.pid}:${snap.port}`,
    memoryValue: `${safeNum(snap.daemon_rss_mb).toFixed(1)} MiB`,
    memorySub,
    uptimeValue: formatDurationSec(safeNum(snap.uptime_sec)),
    tasksValue: String(safeNum(snap.tasks_handled)),
    healthValue: degraded.length > 0 ? "DEGRADED" : bgErrCount > 0 ? "ERROR" : quiesce ? "QUIESCED" : "OK",
    healthSub: `${locks.length}L · ${bgErrCount}E`,
    healthTone: degraded.length > 0 || bgErrCount > 0 ? "red" : quiesce ? "yellow" : "",
    unackedErrorCount: bgErrCount,
    errorEntries,
    inFlightCount,
    inFlightTask,
    inFlightTooltip,
    alerts,
    workers,
    schedules,
    perfRows: topPerf,
    logs,
    uriSpaces,
  };
}

const SHARED_DASHBOARD_CSS = `
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body {
  margin: 0; padding: 4px 6px;
  font-family: var(--vscode-font-family);
  font-size: var(--vscode-font-size, 13px);
  color: var(--vscode-foreground);
  background: transparent;
  user-select: none;
}
.card {
  border: 1px solid var(--vscode-widget-border, var(--vscode-panel-border, rgba(128,128,128,0.22)));
  border-radius: 4px;
  background: var(--vscode-editorWidget-background, rgba(128,128,128,0.05));
  padding: 5px 7px;
  margin-bottom: 4px;
}
.card.clickable { cursor: pointer; }
.card.clickable:hover { border-color: var(--vscode-focusBorder, rgba(128,128,128,0.45)); }
.section-sep {
  height: 1px;
  background: var(--vscode-widget-border, rgba(128,128,128,0.22));
  margin: 5px 2px;
}
.hero-top, .card-top-row { display: flex; align-items: center; justify-content: space-between; gap: 6px; min-height: 20px; }
.badge {
  display: inline-flex; align-items: center; justify-content: center; gap: 5px;
  font-size: 10px; font-weight: 700; letter-spacing: 0.35px;
  padding: 1.5px 7px; border-radius: 999px; white-space: nowrap; flex-shrink: 0;
  min-width: 68px;
  background: rgba(128,128,128,0.16); color: var(--vscode-foreground);
}
.dot { width: 6px; height: 6px; border-radius: 50%; display: inline-block; background: currentColor; flex-shrink: 0; }
.mono-sub {
  font-family: var(--vscode-editor-font-family, monospace);
  font-size: 11px; color: var(--vscode-descriptionForeground);
  font-variant-numeric: tabular-nums; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis; min-width: 0;
}
.muted { color: var(--vscode-descriptionForeground); font-size: 11px; }
.subtitle-line {
  color: var(--vscode-descriptionForeground); font-size: 11px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  margin-top: 2px;
}
.tabnum { font-variant-numeric: tabular-nums; }
.title-line {
  font-size: 13px; font-weight: 600; line-height: 1.3;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  min-width: 0; flex: 1; margin-top: 2px;
}
.title-line.with-ico { display: flex; align-items: center; gap: 5px; }
.title-line > span.title-txt { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.title-line.inline-title { margin-top: 0; }
.breadcrumb {
  display: inline-flex; align-items: center; gap: 5px;
  font-size: 11px; color: var(--vscode-descriptionForeground);
  cursor: pointer; min-width: 0; flex: 1;
}
.breadcrumb > span.bc-txt { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.breadcrumb:hover { color: var(--vscode-textLink-foreground); text-decoration: underline; }
.prog-row { display: flex; justify-content: space-between; align-items: center; gap: 6px; font-size: 11px; margin-top: 3px; min-width: 0; }
.prog-row.aligned { padding-left: 19px; }
.prog-lbl { flex: 1 1 auto; min-width: 0; }
.prog-cnt { flex: 0 0 auto; overflow: visible; text-overflow: clip; }
.bar-bg { fill: rgba(128,128,128,0.22); }
.bar-fg { fill: var(--vscode-testing-iconPassed, #3fb950); }
.bar-fg.tone-blue { fill: var(--vscode-textLink-foreground, #3794ff); }
.kpi-grid { display: grid; grid-template-columns: minmax(0,1fr) minmax(0,1fr); gap: 4px; margin-top: 5px; }
.kpi {
  border: 1px solid var(--vscode-widget-border, rgba(128,128,128,0.16));
  border-radius: 3px; padding: 3px 6px;
  background: rgba(128,128,128,0.03); min-width: 0;
}
.kpi-top { display: flex; align-items: baseline; justify-content: space-between; gap: 4px; }
.kpi-lbl { font-size: 9.5px; font-weight: 600; letter-spacing: 0.4px; color: var(--vscode-descriptionForeground); text-transform: uppercase; flex-shrink: 0; }
.kpi-sub { font-size: 10.5px; color: var(--vscode-descriptionForeground); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-variant-numeric: tabular-nums; }
.kpi-val-row { display: flex; align-items: baseline; justify-content: space-between; gap: 4px; margin-top: 1px; min-width: 0; }
.kpi-val { font-size: 12.5px; font-weight: 700; margin-top: 1px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-variant-numeric: tabular-nums; }
.kpi-val-row > .kpi-val { margin-top: 0; }
.section-box {
  border: 1px solid var(--vscode-widget-border, rgba(128,128,128,0.16));
  border-radius: 4px; padding: 3px 7px; margin-bottom: 4px;
  background: rgba(128,128,128,0.025);
}
.section-box.clickable { cursor: pointer; }
.section-box.clickable:hover { background: var(--vscode-list-hoverBackground); }
.if-inline { display: flex; align-items: center; gap: 6px; font-size: 11.5px; min-height: 19px; min-width: 0; }
.if-hdr { font-size: 10px; font-weight: 700; letter-spacing: 0.35px; color: var(--vscode-descriptionForeground); text-transform: uppercase; flex-shrink: 0; }
.if-task { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; text-align: right; color: var(--vscode-descriptionForeground); font-variant-numeric: tabular-nums; }
.if-num { flex-shrink: 0; white-space: nowrap; color: var(--vscode-descriptionForeground); font-variant-numeric: tabular-nums; }
.if-val { flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; text-align: right; min-width: 0; font-variant-numeric: tabular-nums; }
.alert-bar {
  border-left: 2.5px solid var(--vscode-list-warningForeground, #cca700);
  background: rgba(204,167,0,0.1); padding: 3px 6px; border-radius: 2px;
  font-size: 11px; margin-top: 4px; margin-bottom: 4px; word-break: break-word;
}
.alert-bar.tone-red { border-left-color: var(--vscode-testing-iconFailed, #f14c4c); background: rgba(241,76,76,0.12); }
.alert-bar.tone-muted { border-left-color: var(--vscode-descriptionForeground); background: rgba(128,128,128,0.08); }
details { margin-top: 2px; }
details > summary {
  cursor: pointer; list-style: none; display: flex; align-items: center; gap: 4px;
  padding: 2px 4px; border-radius: 3px; font-weight: 400; font-size: 12.5px; min-height: 22px;
}
details > summary::-webkit-details-marker { display: none; }
details > summary:hover { background: var(--vscode-list-hoverBackground); }
details > summary .chev {
  display: inline-flex; align-items: center; justify-content: center;
  width: 12px; height: 12px; color: var(--vscode-descriptionForeground); transition: transform 0.1s; flex-shrink: 0;
}
details[open] > summary .chev { transform: rotate(90deg); }
.drawer-body { padding-left: 10px; margin-top: 1px; }
.row {
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
  padding: 1.5px 5px; border-radius: 3px; font-size: 12.5px; min-height: 21px; min-width: 0;
}
.row.flat-row { padding-left: 20px; }
.row.clickable { cursor: pointer; }
.row.clickable:hover { background: var(--vscode-list-hoverBackground); }
.row-left { display: flex; align-items: center; gap: 5px; min-width: 0; flex: 1; }
.row-ico { display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; width: 14px; height: 14px; color: var(--vscode-icon-foreground, currentColor); }
.row-ico svg { width: 14px; height: 14px; display: block; }
.row-lbl { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.row-desc { font-size: 11px; color: var(--vscode-descriptionForeground); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 45%; flex-shrink: 0; font-variant-numeric: tabular-nums; }
.tone-green { color: var(--vscode-testing-iconPassed, #3fb950); }
.tone-blue { color: var(--vscode-textLink-foreground, #3794ff); }
.tone-yellow { color: var(--vscode-list-warningForeground, #cca700); }
.tone-red { color: var(--vscode-testing-iconFailed, #f14c4c); }
.tone-muted { color: var(--vscode-descriptionForeground); }
.badge.tone-green { background: rgba(63,185,80,0.16); }
.badge.tone-blue { background: rgba(55,148,255,0.16); }
.badge.tone-yellow { background: rgba(204,167,0,0.18); }
.badge.tone-red { background: rgba(241,76,76,0.18); }
.ml-auto { margin-left: auto; }
.mt-3 { margin-top: 3px; }
.mb-3 { margin-bottom: 3px; }
.pill-btn {
  display: inline-flex; align-items: center; gap: 4px;
  border: 1px solid var(--vscode-widget-border, rgba(128,128,128,0.28));
  background: rgba(128,128,128,0.08); color: var(--vscode-foreground);
  border-radius: 3px; padding: 2px 7px; font-size: 11px; cursor: pointer; margin-right: 4px;
}
.pill-btn:hover { background: var(--vscode-list-hoverBackground); border-color: var(--vscode-focusBorder); }
.perf-row {
  display: grid; grid-template-columns: minmax(0,1fr) 44px 48px;
  align-items: center; gap: 6px; padding: 2px 4px; border-radius: 3px; font-size: 11.5px; min-height: 20px;
}
.perf-row.clickable { cursor: pointer; }
.perf-row.clickable:hover { background: var(--vscode-list-hoverBackground); }
.perf-bar-svg { display: block; width: 44px; height: 4px; }
.perf-val { text-align: right; font-family: var(--vscode-editor-font-family, monospace); font-size: 10.5px; color: var(--vscode-descriptionForeground); font-variant-numeric: tabular-nums; white-space: nowrap; }
.empty-msg { padding: 8px 6px; text-align: center; color: var(--vscode-descriptionForeground); font-size: 12px; }
#yscb-tip {
  position: fixed; z-index: 9999; pointer-events: none; display: none;
  max-width: calc(100vw - 12px); padding: 5px 8px; border-radius: 4px;
  font-size: 11px; line-height: 1.35; white-space: pre-wrap; word-break: break-word;
  background: var(--vscode-editorHoverWidget-background, #252526);
  color: var(--vscode-editorHoverWidget-foreground, var(--vscode-foreground));
  border: 1px solid var(--vscode-editorHoverWidget-border, rgba(128,128,128,0.45));
  box-shadow: 0 3px 10px rgba(0,0,0,0.35);
}
#yscb-tip.show { display: block; }
#yscb-err-card {
  position: fixed; z-index: 10000; display: none;
  max-width: calc(100vw - 12px); min-width: 190px;
  padding: 6px 8px; border-radius: 4px;
  font-size: 11px; line-height: 1.38;
  background: var(--vscode-editorHoverWidget-background, #252526);
  color: var(--vscode-editorHoverWidget-foreground, var(--vscode-foreground));
  border: 1px solid var(--vscode-testing-iconFailed, #f14c4c);
  box-shadow: 0 4px 12px rgba(0,0,0,0.42);
}
#yscb-err-card.show { display: block; }
.err-card-hdr {
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
  margin-bottom: 4px; padding-bottom: 4px;
  border-bottom: 1px solid var(--vscode-widget-border, rgba(128,128,128,0.28));
}
.err-card-title { font-size: 10.5px; font-weight: 700; color: var(--vscode-testing-iconFailed, #f14c4c); letter-spacing: 0.3px; text-transform: uppercase; }
.err-card-actions { display: inline-flex; align-items: center; gap: 4px; }
.err-act-btn {
  display: inline-flex; align-items: center; gap: 3px;
  padding: 1.5px 5px; border-radius: 3px; font-size: 10.5px; cursor: pointer;
  border: 1px solid var(--vscode-widget-border, rgba(128,128,128,0.32));
  background: rgba(128,128,128,0.12); color: var(--vscode-foreground);
}
.err-act-btn:hover { background: var(--vscode-list-hoverBackground); border-color: var(--vscode-focusBorder); }
.err-act-btn svg { width: 11px; height: 11px; display: block; }
.err-card-list { max-height: 150px; overflow-y: auto; user-select: text; font-family: var(--vscode-editor-font-family, monospace); font-size: 10.5px; }
.err-card-line { padding: 2px 0; word-break: break-word; border-bottom: 1px solid rgba(128,128,128,0.12); }
.err-card-line:last-child { border-bottom: none; }
.kpi.has-err { border-color: rgba(241,76,76,0.45); cursor: pointer; }
`;

const CODICON_SVG_SCRIPT = `
const SVG_PATHS = {
  "chevron": '<path d="M6 4l4 4-4 4" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>',
  "arrow-up": '<path d="M8 13V3M4.5 6.5L8 3l3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>',
  "book": '<path d="M3 3.5A1.5 1.5 0 0 1 4.5 2H13v11.5H4.5A1.5 1.5 0 0 1 3 12V3.5z" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M6 2v11.5" stroke="currentColor" stroke-width="1.1"/>',
  "markdown": '<rect x="2" y="3.5" width="12" height="9" rx="1" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M4.2 10V6l1.8 2 1.8-2v4M11 6v4m0 0l-1.5-1.5M11 10l1.5-1.5" fill="none" stroke="currentColor" stroke-width="1.1" stroke-linecap="round" stroke-linejoin="round"/>',
  "file": '<path d="M4 2h5.5L12.5 5v9H4V2z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/><path d="M9.5 2v3h3" fill="none" stroke="currentColor" stroke-width="1.1"/>',
  "file-text": '<path d="M4 2h5.5L12.5 5v9H4V2z" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M6 7.5h4.5M6 10h4.5" stroke="currentColor" stroke-width="1.1"/>',
  "file-binary": '<path d="M4 2h5.5L12.5 5v9H4V2z" fill="none" stroke="currentColor" stroke-width="1.2"/><rect x="6" y="7" width="4" height="4" fill="none" stroke="currentColor" stroke-width="1"/>',
  "diff": '<path d="M5 4v4M3 6h4M3 11.5h4M9.5 4h3.5v8h-3.5" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>',
  "git-branch": '<circle cx="5" cy="4" r="1.4" fill="none" stroke="currentColor" stroke-width="1.2"/><circle cx="5" cy="12" r="1.4" fill="none" stroke="currentColor" stroke-width="1.2"/><circle cx="11" cy="6" r="1.4" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M5 5.4v5.2M11 7.4c0 2-1.5 3-6 3" fill="none" stroke="currentColor" stroke-width="1.2"/>',
  "folder": '<path d="M2.5 4a1 1 0 0 1 1-1h3l1.3 1.5H12.5a1 1 0 0 1 1 1V12a1 1 0 0 1-1 1h-9a1 1 0 0 1-1-1V4z" fill="none" stroke="currentColor" stroke-width="1.2"/>',
  "folder-library": '<path d="M2.5 4.5h11v8h-11zM4 2.5h8" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/>',
  "inbox": '<path d="M2.5 9.5L4 3.5h8l1.5 6v3h-11v-3z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/><path d="M2.5 9.5h3l1 1.5h3l1-1.5h3" fill="none" stroke="currentColor" stroke-width="1.1"/>',
  "list-ordered": '<path d="M6 4h7M6 8h7M6 12h7M3 4h1M3 8h1M3 12h1" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>',
  "checklist": '<path d="M2.5 5l1.2 1.2L6 3.8M2.5 10.5l1.2 1.2L6 9.3M8 5h5.5M8 10.5h5.5" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>',
  "milestone": '<path d="M3 3h8l2 2.5-2 2.5H3V3zM3 8v5.5" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/>',
  "cloud": '<path d="M4.5 12h7a2.5 2.5 0 0 0 .4-4.96A3.8 3.8 0 0 0 4.6 6.2 2.7 2.7 0 0 0 4.5 12z" fill="none" stroke="currentColor" stroke-width="1.2"/>',
  "cloud-upload": '<path d="M4.5 11.5h7a2.4 2.4 0 0 0 .4-4.76A3.7 3.7 0 0 0 4.6 5.9 2.6 2.6 0 0 0 4.5 11.5z" fill="none" stroke="currentColor" stroke-width="1.1"/><path d="M8 13.5V8.5M6.2 10.3L8 8.5l1.8 1.8" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>',
  "error": '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M6 6l4 4M10 6l-4 4" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>',
  "warning": '<path d="M8 2.5l5.8 10.5H2.2L8 2.5z" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/><path d="M8 6.5v3M8 11.2v.6" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>',
  "info": '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M8 7.2v3.5M8 5.2v.5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>',
  "play-circle": '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M6.8 5.6L10.6 8l-3.8 2.4V5.6z" fill="currentColor"/>',
  "pass-filled": '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M5.5 8.1l1.7 1.7 3.5-3.6" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>',
  "debug-pause": '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M6.5 5.8v4.4M9.5 5.8v4.4" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>',
  "lock": '<rect x="3.5" y="7" width="9" height="6.5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M5.5 7V5.2a2.5 2.5 0 0 1 5 0V7" fill="none" stroke="currentColor" stroke-width="1.2"/>',
  "circle-outline": '<circle cx="8" cy="8" r="5" fill="none" stroke="currentColor" stroke-width="1.2"/>',
  "gear": '<circle cx="8" cy="8" r="2.2" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M8 2.5v1.6M8 11.9v1.6M2.5 8h1.6M11.9 8h1.6M4.1 4.1l1.1 1.1M10.8 10.8l1.1 1.1M11.9 4.1l-1.1 1.1M5.2 10.8l-1.1 1.1" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>',
  "clock": '<circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M8 5v3.2l2.2 1.3" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>',
  "dot": '<circle cx="8" cy="8" r="3" fill="currentColor"/>',
  "copy": '<rect x="5" y="5" width="8" height="8" rx="1" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M3 10.5V3.5A1 1 0 0 1 4 2.5h7" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round"/>',
  "close": '<path d="M4.2 4.2l7.6 7.6M11.8 4.2l-7.6 7.6" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>',
  "ellipsis": '<circle cx="4" cy="8" r="1" fill="currentColor"/><circle cx="8" cy="8" r="1" fill="currentColor"/><circle cx="12" cy="8" r="1" fill="currentColor"/>'
};
function svgIcon(name, color) {
  const pathStr = SVG_PATHS[name] || SVG_PATHS["file"];
  const cls = color ? " tone-" + esc(color) : "";
  return '<span class="row-ico' + cls + '"><svg viewBox="0 0 16 16" aria-hidden="true">' + pathStr + '</svg></span>';
}
function chevSvg() {
  return '<span class="chev"><svg viewBox="0 0 16 16" width="11" height="11" aria-hidden="true">' + SVG_PATHS["chevron"] + '</svg></span>';
}
function barSvg(pct, tone, cls) {
  const w = Math.max(0, Math.min(100, Number(pct) || 0));
  const fCls = tone ? "bar-fg tone-" + esc(tone) : "bar-fg";
  return '<svg class="' + (cls || "bar-svg") + '" viewBox="0 0 100 4" preserveAspectRatio="none" aria-hidden="true">'
    + '<rect x="0" y="0" width="100" height="4" rx="2" class="bar-bg"/>'
    + (w > 0 ? '<rect x="0" y="0" width="' + w + '" height="4" rx="2" class="' + fCls + '"/>' : '')
    + '</svg>';
}
function badgeHtml(text, tone) {
  return '<span class="badge' + (tone ? ' tone-' + esc(tone) : '') + '">' + esc(text) + '<span class="dot"></span></span>';
}
`;

const THEMED_TIP_SCRIPT = `
let tipEl = null;
let tipTimer = null;
let tipTarget = null;
function ensureTip() {
  if (!tipEl) {
    tipEl = document.createElement("div");
    tipEl.id = "yscb-tip";
    document.body.appendChild(tipEl);
  }
  return tipEl;
}
function hideTip() {
  if (tipTimer !== null) { clearTimeout(tipTimer); tipTimer = null; }
  tipTarget = null;
  if (tipEl) tipEl.classList.remove("show");
}
function showTipFor(el) {
  const txt = el.getAttribute("data-tip");
  if (!txt) { hideTip(); return; }
  const t = ensureTip();
  t.textContent = txt;
  t.classList.add("show");
  const rect = el.getBoundingClientRect();
  const tw = t.offsetWidth;
  const th = t.offsetHeight;
  let left = Math.max(6, Math.min(rect.left, window.innerWidth - tw - 6));
  let top = rect.bottom + 4;
  if (top + th > window.innerHeight - 4) top = Math.max(4, rect.top - th - 4);
  t.style.left = left + "px";
  t.style.top = top + "px";
}
document.addEventListener("mouseover", (e) => {
  const el = e.target && e.target.closest ? e.target.closest("[data-tip]") : null;
  if (!el) { hideTip(); return; }
  if (el === tipTarget) return;
  hideTip();
  tipTarget = el;
  tipTimer = setTimeout(() => {
    tipTimer = null;
    if (tipTarget === el && document.contains(el)) showTipFor(el);
  }, 450);
});
document.addEventListener("mouseout", (e) => {
  const rel = e.relatedTarget;
  if (!rel || !rel.closest || rel.closest("[data-tip]") !== tipTarget) hideTip();
});
document.addEventListener("scroll", hideTip, true);
`;

export function buildDaemonDashboardHtml(nonce: string): string {
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${nonce}'; script-src 'nonce-${nonce}';">
<style nonce="${nonce}">${SHARED_DASHBOARD_CSS}</style>
</head>
<body>
<div id="root"><div class="empty-msg">Loading Daemon status…</div></div>
<script nonce="${nonce}">
const vscode = acquireVsCodeApi();
function esc(s) {
  return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
${CODICON_SVG_SCRIPT}
${THEMED_TIP_SCRIPT}
let errCardEl = null;
let errShowTimer = null;
let errHideTimer = null;
let lastErrPayload = null;
function ensureErrCard() {
  if (!errCardEl) {
    errCardEl = document.createElement("div");
    errCardEl.id = "yscb-err-card";
    errCardEl.addEventListener("mouseenter", () => {
      if (errHideTimer !== null) { clearTimeout(errHideTimer); errHideTimer = null; }
    });
    errCardEl.addEventListener("mouseleave", () => scheduleHideErrCard(160));
    errCardEl.addEventListener("click", (e) => {
      const btn = e.target && e.target.closest ? e.target.closest("[data-err-act]") : null;
      if (!btn) return;
      const act = btn.getAttribute("data-err-act");
      if (act === "copy") {
        vscode.postMessage({ type: "copyDaemonErrors" });
        btn.setAttribute("data-copied", "1");
        setTimeout(() => { if (btn && btn.isConnected) btn.removeAttribute("data-copied"); }, 1200);
      } else if (act === "close") {
        hideErrCardNow();
        vscode.postMessage({ type: "dismissDaemonErrors" });
      }
    });
    document.body.appendChild(errCardEl);
  }
  return errCardEl;
}
function hideErrCardNow() {
  if (errShowTimer !== null) { clearTimeout(errShowTimer); errShowTimer = null; }
  if (errHideTimer !== null) { clearTimeout(errHideTimer); errHideTimer = null; }
  if (errCardEl) errCardEl.classList.remove("show");
}
function scheduleHideErrCard(ms) {
  if (errShowTimer !== null) { clearTimeout(errShowTimer); errShowTimer = null; }
  if (errHideTimer !== null) clearTimeout(errHideTimer);
  errHideTimer = setTimeout(() => { errHideTimer = null; hideErrCardNow(); }, ms);
}
function showErrCardFor(anchorEl) {
  if (!lastErrPayload || !Array.isArray(lastErrPayload.errorEntries) || lastErrPayload.errorEntries.length === 0) {
    hideErrCardNow();
    return;
  }
  hideTip();
  const card = ensureErrCard();
  const canDismiss = Number(lastErrPayload.unackedErrorCount) > 0;
  let inner = '<div class="err-card-hdr"><span class="err-card-title">' + esc(lastErrPayload.healthValue) + ' Log</span><span class="err-card-actions">'
    + '<button class="err-act-btn" type="button" data-err-act="copy"><svg viewBox="0 0 16 16" aria-hidden="true">' + SVG_PATHS["copy"] + '</svg>Copy</button>'
    + (canDismiss ? '<button class="err-act-btn" type="button" data-err-act="close"><svg viewBox="0 0 16 16" aria-hidden="true">' + SVG_PATHS["close"] + '</svg>Close</button>' : '')
    + '</span></div><div class="err-card-list">';
  for (const line of lastErrPayload.errorEntries) {
    inner += '<div class="err-card-line">' + esc(line) + '</div>';
  }
  inner += '</div>';
  card.innerHTML = inner;
  card.classList.add("show");
  const rect = anchorEl.getBoundingClientRect();
  const cw = card.offsetWidth;
  const ch = card.offsetHeight;
  let left = Math.max(6, Math.min(rect.right - cw, window.innerWidth - cw - 6));
  let top = rect.bottom + 4;
  if (top + ch > window.innerHeight - 4) top = Math.max(4, rect.top - ch - 4);
  card.style.left = left + "px";
  card.style.top = top + "px";
}
function renderDaemon(p) {
  lastErrPayload = p;
  const wasTipShown = Boolean(tipEl && tipEl.classList.contains("show"));
  const wasErrShown = Boolean(errCardEl && errCardEl.classList.contains("show"));
  const root = document.getElementById("root");
  const leftMeta = p.online
    ? (p.pidPort + ' · ' + p.uptimeValue)
    : '- · -';
  const hasErr = Array.isArray(p.errorEntries) && p.errorEntries.length > 0;
  let html = '<div class="card">'
    + '<div class="hero-top">'
    + '<span class="mono-sub">' + esc(leftMeta) + '</span>'
    + badgeHtml(p.badgeText, p.badgeTone)
    + '</div>'
    + '<div class="kpi-grid">'
    + '<div class="kpi"><div class="kpi-top"><span class="kpi-lbl">MEM</span><span class="kpi-sub">' + esc(p.memorySub) + '</span></div><div class="kpi-val' + (p.online ? '' : ' tone-muted') + '">' + esc(p.memoryValue) + '</div></div>'
    + '<div class="kpi' + (hasErr ? ' has-err' : '') + '"' + (hasErr ? ' data-err-anchor="1"' : '') + '><div class="kpi-top"><span class="kpi-lbl">HEALTH</span><span class="kpi-sub">' + esc(p.healthSub) + '</span></div><div class="kpi-val-row"><span class="kpi-val' + (p.healthTone ? ' tone-' + esc(p.healthTone) : '') + '">' + esc(p.healthValue) + '</span><span class="kpi-sub">' + esc(p.tasksValue + 'T') + '</span></div></div>'
    + '</div></div>';

  const countSuffix = p.inFlightTask ? ('| ' + p.inFlightCount) : String(p.inFlightCount);
  html += '<div class="section-box" data-tip="' + esc(p.inFlightTooltip) + '">'
    + '<div class="if-inline">'
    + '<span class="if-hdr">In-Flight</span>'
    + '<span class="if-task">' + esc(p.inFlightTask) + '</span>'
    + '<span class="if-num">' + esc(countSuffix) + '</span>'
    + '</div></div>';
  root.innerHTML = html;
  const errAnchor = root.querySelector("[data-err-anchor]");
  if (errAnchor) {
    errAnchor.addEventListener("mouseenter", () => {
      if (errHideTimer !== null) { clearTimeout(errHideTimer); errHideTimer = null; }
      if (errCardEl && errCardEl.classList.contains("show")) return;
      if (errShowTimer !== null) clearTimeout(errShowTimer);
      errShowTimer = setTimeout(() => { errShowTimer = null; showErrCardFor(errAnchor); }, 250);
    });
    errAnchor.addEventListener("mouseleave", () => scheduleHideErrCard(220));
    errAnchor.addEventListener("click", () => showErrCardFor(errAnchor));
    if (wasErrShown) showErrCardFor(errAnchor);
  } else {
    hideErrCardNow();
  }
  if (wasTipShown && !hasErr) {
    const box = root.querySelector("[data-tip]");
    if (box) { tipTarget = box; showTipFor(box); } else hideTip();
  } else {
    hideTip();
  }
}
window.addEventListener("message", (ev) => {
  const msg = ev.data;
  if (msg && msg.type === "daemonState" && msg.payload) renderDaemon(msg.payload);
});
document.documentElement.addEventListener("mouseenter", () => {
  vscode.postMessage({ type: "hover", active: true });
});
document.documentElement.addEventListener("mouseleave", (e) => {
  vscode.postMessage({ type: "hover", active: false, towardHeader: e.clientY <= 8 });
});
vscode.postMessage({ type: "ready" });
</script>
</body>
</html>`;
}

export function buildDaemonProfilingHtml(nonce: string): string {
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${nonce}'; script-src 'nonce-${nonce}';">
<style nonce="${nonce}">${SHARED_DASHBOARD_CSS}</style>
</head>
<body>
<div id="root"><div class="empty-msg">Loading Daemon profiling…</div></div>
<script nonce="${nonce}">
const vscode = acquireVsCodeApi();
const openState = new Map();
function esc(s) {
  return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
${CODICON_SVG_SCRIPT}
function fmtMs(ms) {
  const n = Number(ms) || 0;
  if (n >= 10000) return (n / 1000).toFixed(1) + "s";
  if (n >= 1000) return (n / 1000).toFixed(2) + "s";
  return Math.round(n) + "ms";
}
function snapshotOpenDetails() {
  document.querySelectorAll("details[data-key]").forEach((el) => {
    openState.set(el.getAttribute("data-key"), el.open);
  });
}
function isOpen(key, defVal) {
  return openState.has(key) ? openState.get(key) : defVal;
}
function renderProfiling(p) {
  const prevScroll = document.documentElement.scrollTop;
  snapshotOpenDetails();
  const root = document.getElementById("root");
  let html = "";

  if (p.online) {
    const wsSummary = p.workers.length + 'w · ' + p.schedules.length + 's';
    html += '<details data-key="ws"' + (isOpen("ws", true) ? " open" : "") + '>'
      + '<summary>' + chevSvg() + '<span>Workers &amp; Schedules</span><span class="muted ml-auto tabnum">' + esc(wsSummary) + '</span></summary>'
      + '<div class="drawer-body">';
    if (p.workers.length === 0 && p.schedules.length === 0) {
      html += '<div class="muted">None active</div>';
    } else {
      for (const w of p.workers) {
        html += '<div class="row"><span class="row-left">' + svgIcon("gear", "muted") + '<span class="row-lbl">' + esc(w.group) + '</span></span><span class="row-desc">' + esc(w.meta) + '</span></div>';
      }
      for (const s of p.schedules) {
        html += '<div class="row"><span class="row-left">' + svgIcon("clock", s.enabled ? "green" : "muted") + '<span class="row-lbl">' + esc(s.taskId) + '</span></span><span class="row-desc">' + esc(s.meta) + '</span></div>';
      }
    }
    html += '</div></details>';

    html += '<details data-key="perf"' + (isOpen("perf", true) ? " open" : "") + '>'
      + '<summary>' + chevSvg() + '<span>Perf Timings</span><span class="muted ml-auto tabnum">Top ' + p.perfRows.length + '</span></summary>'
      + '<div class="drawer-body">';
    if (p.perfRows.length === 0) {
      html += '<div class="muted">No traces yet</div>';
    } else {
      const maxMs = Math.max(1, ...p.perfRows.map((r) => r.avgMs || 0));
      for (const r of p.perfRows) {
        const pct = Math.max(4, Math.round(((r.avgMs || 0) / maxMs) * 100));
        const clickable = r.sourceUri ? ' clickable" data-open-uri="' + esc(r.sourceUri) : '"';
        const valText = fmtMs(r.avgMs);
        html += '<div class="perf-row' + clickable + '">'
          + '<span class="row-lbl">' + esc(r.taskId) + '</span>'
          + barSvg(pct, "blue", "perf-bar-svg")
          + '<span class="perf-val">' + esc(valText) + '</span></div>';
      }
    }
    html += '</div></details>';

    html += '<details data-key="alerts"' + (isOpen("alerts", false) ? " open" : "") + '>'
      + '<summary>' + chevSvg() + '<span>Diagnostics &amp; Locks</span><span class="muted ml-auto tabnum">' + p.alerts.length + '</span></summary>'
      + '<div class="drawer-body">';
    if (p.alerts.length === 0) {
      html += '<div class="muted">All clear</div>';
    } else {
      for (const al of p.alerts) {
        html += '<div class="row"><span class="row-left">'
          + svgIcon(al.icon || "info", al.tone)
          + '<span class="row-lbl">' + esc(al.text) + '</span></span></div>';
      }
    }
    html += '</div></details>';
  }

  html += '<details data-key="logs"' + (isOpen("logs", !p.online) ? " open" : "") + '>'
    + '<summary>' + chevSvg() + '<span>Logs &amp; URI Spaces</span><span class="muted ml-auto tabnum">' + p.uriSpaces.length + '</span></summary>'
    + '<div class="drawer-body">'
    + '<div class="mt-3 mb-3">'
    + (p.logs.latestDaemonLogUri ? '<button class="pill-btn" data-open-uri="' + esc(p.logs.latestDaemonLogUri) + '">Daemon Log</button>' : '<span class="muted">No Daemon Log </span>')
    + (p.logs.latestPerfLogUri ? '<button class="pill-btn" data-open-uri="' + esc(p.logs.latestPerfLogUri) + '">Perf Trace</button>' : '')
    + '</div>';
  for (const sp of p.uriSpaces) {
    html += '<div class="row"><span class="row-lbl mono-sub">' + esc(sp.scheme) + '://</span><span class="row-desc">' + esc(sp.rel) + '</span></div>';
  }
  html += '</div></details>';
  root.innerHTML = html;
  document.documentElement.scrollTop = prevScroll;
}
document.addEventListener("click", (e) => {
  const el = e.target && e.target.closest ? e.target.closest("[data-open-uri]") : null;
  if (el) {
    const uri = el.getAttribute("data-open-uri");
    if (uri) vscode.postMessage({ type: "openUri", uri });
  }
});
window.addEventListener("message", (ev) => {
  const msg = ev.data;
  if (msg && msg.type === "daemonState" && msg.payload) renderProfiling(msg.payload);
});
vscode.postMessage({ type: "ready" });
</script>
</body>
</html>`;
}

export function flattenDashboardNodeIndex(
  headerCard: ViewHeaderCard | null | undefined,
  nodes: readonly ViewNode[],
): Map<string, ViewNode> {
  const index = new Map<string, ViewNode>();
  if (headerCard) {
    index.set("__header__", {
      id: "__header__",
      label: headerCard.title,
      command: headerCard.command ?? null,
      resource_uri: headerCard.resource_uri ?? null,
      resource_kind: headerCard.resource_kind ?? "",
      action_ids: headerCard.action_ids ?? [],
      action_args: headerCard.action_args ?? {},
    });
    if (headerCard.breadcrumb_label) {
      index.set("__breadcrumb__", {
        id: "__breadcrumb__",
        label: headerCard.breadcrumb_label,
        command: headerCard.breadcrumb_command ?? null,
        resource_uri: headerCard.breadcrumb_resource_uri ?? headerCard.breadcrumb_command?.target_uri ?? null,
        resource_kind: "file",
      });
    }
  }
  const walk = (list: readonly ViewNode[]) => {
    for (const n of list) {
      index.set(n.id, n);
      if (Array.isArray(n.children) && n.children.length > 0) {
        walk(n.children);
      }
    }
  };
  walk(nodes);
  return index;
}

export function buildContribDashboardHtml(nonce: string, _viewId?: string): string {
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${nonce}'; script-src 'nonce-${nonce}';">
<style nonce="${nonce}">${SHARED_DASHBOARD_CSS}</style>
</head>
<body>
<div id="root"><div class="empty-msg">Loading…</div></div>
<script nonce="${nonce}">
const vscode = acquireVsCodeApi();
const openState = new Map();
function esc(s) {
  return String(s ?? "").replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
${CODICON_SVG_SCRIPT}
function ctxAttr(ctxObj) {
  if (!ctxObj) return "";
  return " data-vscode-context='" + JSON.stringify(ctxObj).replace(/'/g, "&#39;") + "'";
}
function snapshotOpenDetails() {
  document.querySelectorAll("details[data-key]").forEach((el) => {
    openState.set(el.getAttribute("data-key"), el.open);
  });
}
function isOpen(key, defVal) {
  return openState.has(key) ? openState.get(key) : Boolean(defVal);
}
function renderNodes(nodes, ctxMap, topLevel, hasAnyGroup) {
  let html = "";
  let hadPrevFlat = false;
  let sepEmitted = false;
  for (const n of nodes || []) {
    const hasKids = Array.isArray(n.children) && n.children.length > 0;
    const cAttr = ctxAttr(ctxMap[n.id]);
    if (hasKids) {
      if (topLevel && hasAnyGroup && hadPrevFlat && !sepEmitted) {
        html += '<div class="section-sep"></div>';
        sepEmitted = true;
      }
      const openFlag = isOpen(n.id, n.expanded) ? " open" : "";
      html += '<details data-key="' + esc(n.id) + '"' + openFlag + '>'
        + '<summary' + cAttr + '>'
        + chevSvg()
        + (n.icon ? svgIcon(n.icon, n.icon_color) : '')
        + '<span class="row-lbl">' + esc(n.label) + '</span>'
        + (n.description ? '<span class="row-desc ml-auto">' + esc(n.description) + '</span>' : '')
        + '</summary>'
        + '<div class="drawer-body">' + renderNodes(n.children, ctxMap, false, false) + '</div>'
        + '</details>';
    } else if (topLevel && !hasAnyGroup) {
      const clickAttr = n.command ? ' data-click-node="' + esc(n.id) + '"' : '';
      const valCls = n.icon_color ? 'if-val tone-' + esc(n.icon_color) : 'if-val muted';
      html += '<div class="section-box' + (n.command ? ' clickable' : '') + '"' + clickAttr + cAttr + '>'
        + '<div class="if-inline">'
        + '<span class="if-hdr">' + esc(n.label) + '</span>'
        + '<span class="' + valCls + '">' + esc(n.description || "") + '</span>'
        + '</div></div>';
    } else {
      if (topLevel && hasAnyGroup) hadPrevFlat = true;
      const clickAttr = n.command ? ' data-click-node="' + esc(n.id) + '"' : '';
      const cls = 'row' + (topLevel && hasAnyGroup ? ' flat-row' : '') + (n.command ? ' clickable' : '');
      html += '<div class="' + cls + '"' + clickAttr + cAttr + '>'
        + '<span class="row-left">' + (n.icon ? svgIcon(n.icon, n.icon_color) : '') + '<span class="row-lbl">' + esc(n.label) + '</span></span>'
        + (n.description ? '<span class="row-desc">' + esc(n.description) + '</span>' : '')
        + '</div>';
    }
  }
  return html;
}
function renderView(state) {
  const prevScroll = document.documentElement.scrollTop;
  snapshotOpenDetails();
  const root = document.getElementById("root");
  const hc = state.header_card;
  const nodes = state.nodes || [];
  const ctxMap = state.context_map || {};
  const hasAnyGroup = nodes.some((n) => Array.isArray(n.children) && n.children.length > 0);
  let html = "";
  if (hc) {
    const cleanTitle = String(hc.title || "");
    const cleanBc = String(hc.breadcrumb_label || "");
    const hasProg = typeof hc.progress_done === "number" && typeof hc.progress_total === "number" && hc.progress_total > 0;
    const alignWithIco = Boolean(cleanBc) || hasProg;
    const cardClick = hc.command ? ' data-click-node="__header__"' : '';
    const hdrCtx = ctxAttr(ctxMap["__header__"]);
    if (cleanBc) {
      const bcClick = hc.breadcrumb_command ? ' data-click-node="__breadcrumb__"' : '';
      html += '<div class="card">'
        + '<div class="card-top-row">'
        + '<div class="breadcrumb"' + bcClick + ctxAttr(ctxMap["__breadcrumb__"]) + '>'
        + svgIcon("arrow-up", "muted") + '<span class="bc-txt">' + esc(cleanBc) + '</span></div>'
        + (hc.badge ? badgeHtml(hc.badge, hc.badge_tone) : '')
        + '</div>'
        + '<div class="' + (hc.command ? 'clickable' : '') + '"' + cardClick + hdrCtx + '>'
        + '<div class="title-line with-ico">'
        + svgIcon("dot", "muted") + '<span class="title-txt">' + esc(cleanTitle) + '</span></div>';
    } else if (alignWithIco) {
      html += '<div class="card' + (hc.command ? ' clickable' : '') + '"' + cardClick + hdrCtx + '>'
        + '<div class="card-top-row">'
        + '<div class="title-line inline-title with-ico">'
        + svgIcon("dot", "muted") + '<span class="title-txt">' + esc(cleanTitle) + '</span></div>'
        + (hc.badge ? badgeHtml(hc.badge, hc.badge_tone) : '')
        + '</div>';
    } else {
      html += '<div class="card' + (hc.command ? ' clickable' : '') + '"' + cardClick + hdrCtx + '>'
        + '<div class="card-top-row">'
        + '<div class="title-line inline-title">'
        + esc(cleanTitle) + '</div>'
        + (hc.badge ? badgeHtml(hc.badge, hc.badge_tone) : '')
        + '</div>';
    }
    if (hc.subtitle) {
      html += '<div class="subtitle-line">' + esc(hc.subtitle) + '</div>';
    }
    if (hasProg) {
      html += '<div class="prog-row aligned">'
        + '<span class="mono-sub prog-lbl">' + esc(hc.progress_label || "") + '</span>'
        + '<span class="mono-sub prog-cnt">' + hc.progress_done + ' / ' + hc.progress_total + '</span>'
        + '</div>';
    }
    if (hc.alert_text) {
      html += '<div class="alert-bar' + (hc.alert_tone ? ' tone-' + esc(hc.alert_tone) : '') + '">' + esc(hc.alert_text) + '</div>';
    }
    if (Array.isArray(hc.metrics) && hc.metrics.length > 0) {
      html += '<div class="kpi-grid">';
      for (const m of hc.metrics) {
        const mTone = m.tone ? ' tone-' + esc(m.tone) : '';
        html += '<div class="kpi">'
          + '<div class="kpi-top"><span class="kpi-lbl">' + esc(m.label) + '</span>'
          + (m.subtext ? '<span class="kpi-sub">' + esc(m.subtext) + '</span>' : '')
          + '</div>'
          + '<div class="kpi-val' + mTone + '">' + esc(m.value) + '</div>'
          + '</div>';
      }
      html += '</div>';
    }
    if (cleanBc) {
      html += '</div>';
    }
    html += '</div>';
  }
  if (nodes.length > 0) {
    html += renderNodes(nodes, ctxMap, true, hasAnyGroup);
  } else if (!hc && state.empty_message) {
    html += '<div class="empty-msg">' + esc(state.empty_message) + '</div>';
  }
  root.innerHTML = html;
  document.documentElement.scrollTop = prevScroll;
}
document.addEventListener("click", (e) => {
  const el = e.target && e.target.closest ? e.target.closest("[data-click-node]") : null;
  if (el) {
    const nodeId = el.getAttribute("data-click-node");
    if (nodeId) vscode.postMessage({ type: "clickNode", nodeId });
  }
});
window.addEventListener("message", (ev) => {
  const msg = ev.data;
  if (msg && msg.type === "viewState" && msg.payload) renderView(msg.payload);
});
vscode.postMessage({ type: "ready" });
</script>
</body>
</html>`;
}
