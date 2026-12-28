import * as fs from "node:fs";
import * as path from "node:path";
import { JsonObject, JsonValue } from "./types";
import { resolveSandboxedUri, SandboxContext } from "./safetyRouter";

export interface JsonlReadResult {
  entries: JsonObject[];
  nextOffset: number;
}

/**
 * Stateless short-handle JSONL reader (0 persistent file handles).
 * Resets offset on rotation (stat.size < byteOffset).
 * When offset > 0, searches for 0x0A in raw Buffer BEFORE UTF-8 decoding
 * to prevent splitting multi-byte UTF-8 characters or decoding oversized fragments.
 */
export function readJsonlChunkSafe(
  filePath: string,
  byteOffset = 0,
  maxBytes = 65536,
): JsonlReadResult {
  let fd: number | null = null;
  try {
    fd = fs.openSync(filePath, "r");
    const st = fs.fstatSync(fd);
    let effectiveOffset = byteOffset;
    if (st.size < effectiveOffset) {
      effectiveOffset = 0;
    }
    const remaining = st.size - effectiveOffset;
    if (remaining <= 0) {
      return { entries: [], nextOffset: effectiveOffset };
    }
    let readStart = effectiveOffset;
    let readLen = remaining;
    if (remaining > maxBytes) {
      readStart = st.size - maxBytes;
      readLen = maxBytes;
    }
    const buf = Buffer.allocUnsafe(readLen);
    const bytesRead = fs.readSync(fd, buf, 0, readLen, readStart);
    const slice = buf.subarray(0, bytesRead);
    const nextOffset = readStart + bytesRead;

    let decodeSlice = slice;
    if (readStart > 0) {
      const nlIdx = slice.indexOf(0x0a);
      if (nlIdx === -1) {
        // Oversized single-line fragment exceeding window -> discard safely without UTF-8 decode
        return { entries: [], nextOffset };
      }
      decodeSlice = slice.subarray(nlIdx + 1);
    }

    const text = decodeSlice.toString("utf8");
    const entries: JsonObject[] = [];
    for (const rawLine of text.split(/\r?\n/)) {
      const trimmed = rawLine.trim();
      if (!trimmed) {
        continue;
      }
      try {
        const parsed = JSON.parse(trimmed) as unknown;
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          entries.push(parsed as JsonObject);
        }
      } catch {
        // Tolerate partial trailing line
      }
    }
    return { entries, nextOffset };
  } catch {
    return { entries: [], nextOffset: byteOffset };
  } finally {
    if (fd !== null) {
      try {
        fs.closeSync(fd);
      } catch {
        // Ignore close errors
      }
    }
  }
}

export function readOfflineJsonFile<T>(filePath: string): T | null {
  let fd: number | null = null;
  try {
    fd = fs.openSync(filePath, "r");
    const raw = fs.readFileSync(fd, "utf8");
    return JSON.parse(raw) as T;
  } catch {
    return null;
  } finally {
    if (fd !== null) {
      try {
        fs.closeSync(fd);
      } catch {
        // Ignore close errors
      }
    }
  }
}

export function readOfflineSnapshotUri<T>(
  uriStr: string,
  sandboxCtx: SandboxContext,
  onError?: (err: unknown) => void,
): T | null {
  try {
    const resolved = resolveSandboxedUri(uriStr, sandboxCtx);
    if (!resolved.exists) {
      return null;
    }
    return readOfflineJsonFile<T>(resolved.realPath);
  } catch (err: unknown) {
    onError?.(err);
    return null;
  }
}

export function statOfflineSnapshotKey(
  uriStr: string,
  sandboxCtx: SandboxContext,
): string | null {
  try {
    const resolved = resolveSandboxedUri(uriStr, sandboxCtx);
    if (!resolved.exists) {
      return null;
    }
    const st = fs.lstatSync(resolved.realPath);
    if (!st.isFile() || st.isSymbolicLink()) {
      return null;
    }
    return `${st.mtimeMs}:${st.size}`;
  } catch {
    return null;
  }
}

/**
 * Offline zero-spawn reader for Config GUI:
 * reads .vscode/schemas/config/<modId>.schema.json and <yscb_root>/config/<modId>/config.project.json ONLY.
 * Strictly NEVER reads config.local directly from Node.js.
 */
export function readOfflineModuleConfigAndSchema(
  realProjectRoot: string,
  realYscbRoot: string,
  modId: string,
): { schema: JsonObject | null; projectLayer: JsonObject } {
  if (!/^[a-z][a-z0-9_-]{0,63}$/.test(modId)) {
    throw new Error(`Invalid module ID: '${modId}'`);
  }
  const schemaPath = path.join(realProjectRoot, ".vscode", "schemas", "config", `${modId}.schema.json`);
  const projectCfgPath = path.join(realYscbRoot, "config", modId, "config.project.json");
  const schema = readOfflineJsonFile<JsonObject>(schemaPath);
  const projectLayer = readOfflineJsonFile<JsonObject>(projectCfgPath) ?? {};
  return { schema, projectLayer };
}

export interface PerfTimingRow {
  turn_id: string;
  task_id: string;
  duration_ms: number;
  source: "online" | "disk";
  count?: number;
  source_uri?: string;
}

function isLongLivedDaemonPerfEntry(obj: JsonObject): boolean {
  const taskId = typeof obj.task_id === "string" ? obj.task_id : "";
  if (taskId !== "core.daemon.start") {
    return false;
  }
  const args = Array.isArray(obj.args) ? obj.args : [];
  if (args.some((a) => a === "--supervisor" || a === "--console")) {
    return true;
  }
  return typeof obj.duration_ms === "number" && obj.duration_ms > 60_000;
}

export function mergePerfTimings(
  onlineSummary: JsonObject | null | undefined,
  diskEntries: readonly JsonObject[],
): PerfTimingRow[] {
  const seen = new Map<string, PerfTimingRow>();
  const onlineByTask = new Map<string, string>();
  // 1. Online profiler_summary.by_task (real Core 2.0 ProfilerRingBuffer.summarize() format)
  const byTask = onlineSummary?.by_task;
  if (byTask && typeof byTask === "object" && !Array.isArray(byTask)) {
    for (const [taskId, statsVal] of Object.entries(byTask as JsonObject)) {
      if (!statsVal || typeof statsVal !== "object" || Array.isArray(statsVal)) {
        continue;
      }
      const st = statsVal as JsonObject;
      const avgMs = typeof st.avg_ms === "number" ? st.avg_ms : typeof st.max_ms === "number" ? st.max_ms : 0;
      const cnt = typeof st.count === "number" ? st.count : undefined;
      const key = `online:${taskId}`;
      seen.set(key, { turn_id: key, task_id: taskId, duration_ms: avgMs, source: "online", count: cnt });
      onlineByTask.set(taskId, key);
    }
  }
  // Also accept recent_turns / turns if present in custom summaries
  const recentRaw = onlineSummary?.recent_turns ?? onlineSummary?.turns;
  if (Array.isArray(recentRaw)) {
    for (const item of recentRaw) {
      if (!item || typeof item !== "object" || Array.isArray(item)) {
        continue;
      }
      const obj = item as JsonObject;
      if (isLongLivedDaemonPerfEntry(obj)) {
        continue;
      }
      const tid = typeof obj.trace_id === "string" ? obj.trace_id : typeof obj.turn_id === "string" ? obj.turn_id : "";
      const taskId = typeof obj.task_id === "string" ? obj.task_id : "unknown";
      const dur = typeof obj.duration_ms === "number" ? obj.duration_ms : 0;
      if (tid) {
        seen.set(tid, { turn_id: tid, task_id: taskId, duration_ms: dur, source: "online" });
      }
    }
  }
  // 2. Disk .cache/logs/perf/*.jsonl (newest-first, aggregated per task_id as avg_ms, filtering long-lived daemon proc)
  const seenDiskTraces = new Set<string>();
  const diskByTask = new Map<
    string,
    { firstTurnId: string; sumMs: number; count: number; latestSourceUri?: string }
  >();
  for (let i = diskEntries.length - 1; i >= 0; i -= 1) {
    const obj = diskEntries[i];
    if (isLongLivedDaemonPerfEntry(obj)) {
      continue;
    }
    const tid = typeof obj.trace_id === "string" ? obj.trace_id : typeof obj.turn_id === "string" ? obj.turn_id : "";
    if (!tid || seen.has(tid) || seenDiskTraces.has(tid)) {
      continue;
    }
    seenDiskTraces.add(tid);
    const taskId = typeof obj.task_id === "string" ? obj.task_id : "unknown";
    const dur = typeof obj.duration_ms === "number" ? obj.duration_ms : 0;
    const srcUri = typeof obj._source_uri === "string" ? obj._source_uri : undefined;
    const onlineKey = onlineByTask.get(taskId);
    if (onlineKey) {
      const existing = seen.get(onlineKey);
      if (existing && !existing.source_uri && srcUri) {
        seen.set(onlineKey, { ...existing, source_uri: srcUri });
      }
      continue;
    }
    const agg = diskByTask.get(taskId);
    if (agg) {
      agg.sumMs += dur;
      agg.count += 1;
    } else {
      diskByTask.set(taskId, { firstTurnId: tid, sumMs: dur, count: 1, latestSourceUri: srcUri });
    }
  }
  for (const [taskId, agg] of diskByTask.entries()) {
    seen.set(agg.firstTurnId, {
      turn_id: agg.firstTurnId,
      task_id: taskId,
      duration_ms: agg.sumMs / agg.count,
      source: "disk",
      count: agg.count,
      source_uri: agg.latestSourceUri,
    });
  }
  return Array.from(seen.values());
}

/**
 * Statelessly locate the most recently modified regular .jsonl log file under
 * <yscb_root>/.cache/logs/<subdir>/ and return its sandboxed cache:// URI.
 */
export function findLatestLogUri(realYscbRoot: string, subdir: "daemon" | "perf"): string | null {
  const dir = path.join(realYscbRoot, ".cache", "logs", subdir);
  try {
    const entries = fs.readdirSync(dir).filter((f) => f.endsWith(".jsonl"));
    let bestName: string | null = null;
    let bestMtime = -1;
    for (const name of entries) {
      try {
        const st = fs.lstatSync(path.join(dir, name));
        if (!st.isFile() || st.isSymbolicLink()) {
          continue;
        }
        if (st.mtimeMs > bestMtime || (st.mtimeMs === bestMtime && (bestName === null || name > bestName))) {
          bestMtime = st.mtimeMs;
          bestName = name;
        }
      } catch {
        // Skip unreadable or racing files
      }
    }
    return bestName ? `cache://logs/${subdir}/${bestName}` : null;
  } catch {
    return null;
  }
}

export interface CachedPerfScanResult {
  latestPerfLogUri: string | null;
  entries: JsonObject[];
}

/**
 * Instance-level stateless-handle cache for .cache/logs/perf/*.jsonl.
 * Performs a single readdirSync + lstatSync and re-reads/parses only files whose (mtimeMs, size) changed.
 */
export class PerfLogCache {
  private readonly perfDir: string;
  private readonly fileCache = new Map<string, { mtimeMs: number; size: number; entries: JsonObject[] }>();

  constructor(realYscbRoot: string) {
    this.perfDir = path.join(realYscbRoot, ".cache", "logs", "perf");
  }

  scan(): CachedPerfScanResult {
    let rawNames: string[];
    try {
      rawNames = fs.readdirSync(this.perfDir).filter((f) => f.endsWith(".jsonl")).sort();
    } catch {
      this.fileCache.clear();
      return { latestPerfLogUri: null, entries: [] };
    }

    let bestName: string | null = null;
    let bestMtime = -1;
    const regularFiles: Array<{ name: string; fullPath: string; mtimeMs: number; size: number }> = [];
    for (const name of rawNames) {
      const fullPath = path.join(this.perfDir, name);
      try {
        const st = fs.lstatSync(fullPath);
        if (!st.isFile() || st.isSymbolicLink()) continue;
        regularFiles.push({ name, fullPath, mtimeMs: st.mtimeMs, size: st.size });
        if (st.mtimeMs > bestMtime || (st.mtimeMs === bestMtime && (bestName === null || name > bestName))) {
          bestMtime = st.mtimeMs;
          bestName = name;
        }
      } catch {
        continue;
      }
    }

    const recent = regularFiles.slice(-3);
    const keepNames = new Set(recent.map((r) => r.name));
    for (const cachedKey of Array.from(this.fileCache.keys())) {
      if (!keepNames.has(cachedKey)) this.fileCache.delete(cachedKey);
    }

    const out: JsonObject[] = [];
    for (const item of recent) {
      const hit = this.fileCache.get(item.name);
      if (hit && hit.mtimeMs === item.mtimeMs && hit.size === item.size) {
        for (const e of hit.entries) out.push(e);
        continue;
      }
      const res = readJsonlChunkSafe(item.fullPath, 0, 65536);
      const srcUri = `cache://logs/perf/${item.name}`;
      const tagged = res.entries.map((entry) => ({ ...entry, _source_uri: srcUri }));
      this.fileCache.set(item.name, { mtimeMs: item.mtimeMs, size: item.size, entries: tagged });
      for (const e of tagged) out.push(e);
    }
    return {
      latestPerfLogUri: bestName ? `cache://logs/perf/${bestName}` : null,
      entries: out,
    };
  }
}

export function extractJsonObjectField(obj: JsonValue | undefined, key: string): JsonObject | null {
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
    return null;
  }
  const child = (obj as JsonObject)[key];
  if (child && typeof child === "object" && !Array.isArray(child)) {
    return child as JsonObject;
  }
  return null;
}
