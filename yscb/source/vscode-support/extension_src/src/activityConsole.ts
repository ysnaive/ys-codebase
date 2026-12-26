import * as fs from "node:fs";
import * as path from "node:path";

export interface ActivityRecord {
  ts_utc: string;
  epoch_ms: number;
  trace_id: string;
  pid: number;
  task_id: string;
  args: string[];
  caller_mode: string;
  executed_hot: boolean;
  exit_code: number;
  ok: boolean;
  error_code: string;
  duration_ms: number;
}

export interface TokenizeResult {
  argv: string[];
  error?: string;
}

const MAX_TAIL_CHUNK_BYTES = 2 * 1024 * 1024;
const SELF_PID_GRACE_MS = 30_000;

export function tokenizeConsoleCommand(rawLine: string): TokenizeResult {
  if (rawLine.includes("\0")) {
    return { argv: [], error: "Command contains forbidden NUL byte." };
  }
  const tokens: string[] = [];
  let cur = "";
  let hasToken = false;
  let quote: "'" | '"' | null = null;
  let escaping = false;

  for (let i = 0; i < rawLine.length; i += 1) {
    const ch = rawLine[i];
    if (escaping) {
      cur += ch;
      hasToken = true;
      escaping = false;
      continue;
    }
    if (quote === "'") {
      if (ch === "'") {
        quote = null;
      } else {
        cur += ch;
      }
      continue;
    }
    if (quote === '"') {
      if (ch === '"') {
        quote = null;
      } else if (ch === "\\" && i + 1 < rawLine.length && (rawLine[i + 1] === '"' || rawLine[i + 1] === "\\")) {
        escaping = true;
      } else {
        cur += ch;
      }
      continue;
    }
    if (ch === "'" || ch === '"') {
      quote = ch;
      hasToken = true;
      continue;
    }
    if (ch === "\\" && i + 1 < rawLine.length && (rawLine[i + 1] === " " || rawLine[i + 1] === "'" || rawLine[i + 1] === '"')) {
      escaping = true;
      hasToken = true;
      continue;
    }
    if (/\s/.test(ch)) {
      if (hasToken) {
        tokens.push(cur);
        cur = "";
        hasToken = false;
      }
      continue;
    }
    cur += ch;
    hasToken = true;
  }
  if (escaping) {
    cur += "\\";
    hasToken = true;
  }
  if (quote !== null) {
    return { argv: [], error: `Unclosed ${quote} quote in command.` };
  }
  if (hasToken) {
    tokens.push(cur);
  }
  if (tokens.length > 0 && tokens[0].toLowerCase() === "yscb") {
    tokens.shift();
  }
  return { argv: tokens };
}

export function parseActivityLine(rawLine: string): ActivityRecord | null {
  const trimmed = rawLine.trim();
  if (!trimmed) return null;
  try {
    const parsed = JSON.parse(trimmed) as Record<string, unknown>;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    const taskId = typeof parsed.task_id === "string" ? parsed.task_id : "";
    if (!taskId) return null;
    const rawArgs = Array.isArray(parsed.args) ? parsed.args.filter((x): x is string => typeof x === "string") : [];
    return {
      ts_utc: typeof parsed.ts_utc === "string" ? parsed.ts_utc : "",
      epoch_ms: typeof parsed.epoch_ms === "number" && Number.isFinite(parsed.epoch_ms) ? parsed.epoch_ms : 0,
      trace_id: typeof parsed.trace_id === "string" ? parsed.trace_id : "",
      pid: typeof parsed.pid === "number" && Number.isFinite(parsed.pid) ? parsed.pid : -1,
      task_id: taskId,
      args: rawArgs,
      caller_mode: typeof parsed.caller_mode === "string" ? parsed.caller_mode.toLowerCase() : "unknown",
      executed_hot: parsed.executed_hot === true,
      exit_code: typeof parsed.exit_code === "number" && Number.isFinite(parsed.exit_code) ? parsed.exit_code : 0,
      ok: parsed.ok !== false,
      error_code: typeof parsed.error_code === "string" ? parsed.error_code : "",
      duration_ms: typeof parsed.duration_ms === "number" && Number.isFinite(parsed.duration_ms) ? parsed.duration_ms : 0,
    };
  } catch {
    return null;
  }
}

function formatArgForDisplay(arg: string): string {
  if (arg === "") return '""';
  if (/[\s"']/.test(arg)) {
    return `"${arg.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"`;
  }
  return arg;
}

function extractTimeLabel(tsUtc: string): string {
  const m = /T(\d{2}:\d{2}:\d{2})/.exec(tsUtc);
  if (m) return m[1];
  const now = new Date();
  return now.toISOString().slice(11, 19);
}

export function formatActivityRecord(rec: ActivityRecord): string {
  const timeStr = extractTimeLabel(rec.ts_utc);
  const upMode = rec.caller_mode.toUpperCase();
  const innerMode = upMode === "SDK" ? " SDK " : upMode.padEnd(5);
  const rawMode = `[${innerMode}]`;
  let modeTag: string;
  if (rec.caller_mode === "agent") modeTag = `\x1b[36m${rawMode}\x1b[0m`;
  else if (rec.caller_mode === "human") modeTag = `\x1b[32m${rawMode}\x1b[0m`;
  else if (rec.caller_mode === "event") modeTag = `\x1b[35m${rawMode}\x1b[0m`;
  else modeTag = `\x1b[33m${rawMode}\x1b[0m`;

  const hotTag = rec.executed_hot ? "\x1b[90m[HOT]\x1b[0m " : "\x1b[90m[COLD]\x1b[0m";
  const mark = rec.ok ? "\x1b[32m✓\x1b[0m" : "\x1b[31m✗\x1b[0m";
  const cmdText = rec.args.length > 0 ? rec.args.map(formatArgForDisplay).join(" ") : rec.task_id;
  const durStr = `\x1b[90m(${Math.round(rec.duration_ms)}ms)\x1b[0m`;
  const errTail = rec.ok ? "" : ` \x1b[31m[${rec.error_code || `exit=${rec.exit_code}`}]\x1b[0m`;
  return `\x1b[90m${timeStr}\x1b[0m ${modeTag} ${hotTag} ${mark} ${cmdText} ${durStr}${errTail}\r\n`;
}

export class ConsolePidTracker {
  private readonly active = new Set<number>();
  private readonly recent = new Map<number, number>();

  trackStart(pid: number | undefined): void {
    if (typeof pid === "number" && pid > 0) {
      this.active.add(pid);
    }
  }

  trackExit(pid: number | undefined, nowMs = Date.now()): void {
    if (typeof pid === "number" && pid > 0) {
      this.active.delete(pid);
      this.recent.set(pid, nowMs + SELF_PID_GRACE_MS);
    }
  }

  isSelfPid(pid: number, nowMs = Date.now()): boolean {
    if (pid <= 0) return false;
    if (this.active.has(pid)) return true;
    const exp = this.recent.get(pid);
    if (exp === undefined) return false;
    if (exp >= nowMs) return true;
    this.recent.delete(pid);
    return false;
  }

  prune(nowMs = Date.now()): void {
    for (const [pid, exp] of this.recent.entries()) {
      if (exp < nowMs) this.recent.delete(pid);
    }
  }
}

export class PerfLogTailer {
  private readonly perfDir: string;
  private readonly offsets = new Map<string, number>();
  private readonly remainders = new Map<string, Buffer>();

  constructor(realYscbRoot: string) {
    this.perfDir = path.join(realYscbRoot, ".cache", "logs", "perf");
  }

  private listRegularJsonlFiles(): Array<{ name: string; fullPath: string; size: number }> {
    let entries: string[];
    try {
      entries = fs.readdirSync(this.perfDir).filter((f) => f.endsWith(".jsonl")).sort();
    } catch {
      return [];
    }
    const out: Array<{ name: string; fullPath: string; size: number }> = [];
    for (const name of entries) {
      const fullPath = path.join(this.perfDir, name);
      try {
        const st = fs.lstatSync(fullPath);
        if (st.isSymbolicLink() || !st.isFile()) continue;
        out.push({ name, fullPath, size: st.size });
      } catch {
        continue;
      }
    }
    return out;
  }

  seedToCurrentEof(): void {
    this.offsets.clear();
    this.remainders.clear();
    for (const f of this.listRegularJsonlFiles()) {
      this.offsets.set(f.name, f.size);
    }
  }

  pollNewRecords(): ActivityRecord[] {
    const files = this.listRegularJsonlFiles();
    const present = new Set<string>();
    const records: ActivityRecord[] = [];

    for (const f of files) {
      present.add(f.name);
      let prevOffset = this.offsets.get(f.name);
      if (prevOffset === undefined || f.size < prevOffset) {
        prevOffset = 0;
        this.remainders.delete(f.name);
      }
      if (f.size <= prevOffset) {
        this.offsets.set(f.name, f.size);
        continue;
      }

      let readStart = prevOffset;
      let toRead = f.size - readStart;
      if (toRead > MAX_TAIL_CHUNK_BYTES) {
        readStart = f.size - MAX_TAIL_CHUNK_BYTES;
        toRead = MAX_TAIL_CHUNK_BYTES;
        this.remainders.delete(f.name);
      }

      let chunk: Buffer;
      let fd: number | null = null;
      try {
        fd = fs.openSync(f.fullPath, "r");
        chunk = Buffer.allocUnsafe(toRead);
        const bytesRead = fs.readSync(fd, chunk, 0, toRead, readStart);
        chunk = chunk.subarray(0, bytesRead);
        this.offsets.set(f.name, readStart + bytesRead);
      } catch {
        continue;
      } finally {
        if (fd !== null) {
          try {
            fs.closeSync(fd);
          } catch {
            // ignore close error
          }
        }
      }

      const prevRem = this.remainders.get(f.name);
      const combined = prevRem && prevRem.length > 0 ? Buffer.concat([prevRem, chunk]) : chunk;
      let lineStart = 0;
      let nlIdx = combined.indexOf(0x0a, lineStart);
      while (nlIdx !== -1) {
        const lineStr = combined.subarray(lineStart, nlIdx).toString("utf8");
        const rec = parseActivityLine(lineStr);
        if (rec) records.push(rec);
        lineStart = nlIdx + 1;
        nlIdx = combined.indexOf(0x0a, lineStart);
      }
      if (lineStart < combined.length) {
        this.remainders.set(f.name, Buffer.from(combined.subarray(lineStart)));
      } else {
        this.remainders.delete(f.name);
      }
    }

    for (const oldName of Array.from(this.offsets.keys())) {
      if (!present.has(oldName)) {
        this.offsets.delete(oldName);
        this.remainders.delete(oldName);
      }
    }
    return records;
  }
}
