import * as childProcess from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";

export const AGENT_AND_CALLER_EXACT_KEYS: readonly string[] = [
  "YSCB_CALLER_MODE",
  "ANTIGRAVITY_AGENT",
  "ANTIGRAVITY_CONVERSATION_ID",
  "ANTIGRAVITY_TRAJECTORY_ID",
  "ANTIGRAVITY_SESSION",
  "AGY_AGENT",
  "AGY_SESSION",
  "CLAUDECODE",
  "CLAUDE_CODE_ENTRYPOINT",
  "CLAUDE_CODE_SESSION_ID",
  "CLAUDE_CODE_SSE_PORT",
  "CODEX_SANDBOX",
  "CODEX_THREAD_ID",
  "CODEX_CI",
  "GEMINI_CLI",
  "CURSOR_AGENT",
  "OPENCODE",
  "AIDER_SESSION",
  "WINDSURF_AGENT",
];

export const CI_EXACT_KEYS: readonly string[] = [
  "CI",
  "GITHUB_ACTIONS",
  "GITLAB_CI",
  "TF_BUILD",
  "BUILDKITE",
  "CIRCLECI",
  "TRAVIS",
  "JENKINS_URL",
  "BITBUCKET_BUILD_NUMBER",
];

const ALL_DENIED_CALLER_KEYS = new Set<string>([
  ...AGENT_AND_CALLER_EXACT_KEYS,
  ...CI_EXACT_KEYS,
]);

export interface SandboxContext {
  realProjectRoot: string;
  realHostDir: string;
  realYscbRoot: string;
  uriMounts: Record<string, string>;
  platform?: NodeJS.Platform;
}

export interface ResolvedSandboxPath {
  realPath: string;
  exists: boolean;
  relPath: string;
}

export interface PythonProbeResult {
  executable: string;
  launcherFlags: string[];
}

export function getPathPlatform(platform: NodeJS.Platform = process.platform): typeof path.posix | typeof path.win32 {
  return platform === "win32" ? path.win32 : path.posix;
}

export function normComparePath(p: string, platform: NodeJS.Platform = process.platform): string {
  const pathMod = getPathPlatform(platform);
  const resolved = pathMod.resolve(p);
  if (platform === "win32") {
    return resolved.replace(/[.\s]+$/, "").toLowerCase();
  }
  return resolved;
}

export function isWithinRoot(root: string, target: string, platform: NodeJS.Platform = process.platform): boolean {
  const pathMod = getPathPlatform(platform);
  const rel = pathMod.relative(normComparePath(root, platform), normComparePath(target, platform));
  return rel === "" || (!rel.startsWith("..") && !pathMod.isAbsolute(rel));
}

function isSecretDenylisted(candidate: string, ctx: SandboxContext): boolean {
  const plat = ctx.platform ?? process.platform;
  const pathMod = getPathPlatform(plat);
  const norm = normComparePath(candidate, plat);
  const configLocalDir = pathMod.join(ctx.realYscbRoot, "config.local");
  if (isWithinRoot(configLocalDir, norm, plat)) {
    return true;
  }
  const hostLocalCfg = normComparePath(pathMod.join(ctx.realHostDir, "yscb.config.local.json"), plat);
  if (norm === hostLocalCfg) {
    return true;
  }
  const daemonJson = normComparePath(pathMod.join(ctx.realYscbRoot, ".cache", "daemon", "daemon.json"), plat);
  if (norm === daemonJson) {
    return true;
  }
  const posixLower = norm.replace(/\\/g, "/").toLowerCase();
  const base = posixLower.slice(posixLower.lastIndexOf("/") + 1);
  if (posixLower.endsWith("/.git/config") || posixLower === ".git/config") {
    return true;
  }
  if (base === ".env" || base.startsWith(".env.")) {
    return true;
  }
  if (base.endsWith(".pem") || base.endsWith(".key") || base.endsWith(".p12")) {
    return true;
  }
  return false;
}

function resolveExistingAncestorRealpath(
  absPath: string,
  allowedRoots: readonly string[],
  platform: NodeJS.Platform,
): { realPath: string; exists: boolean } {
  const pathMod = getPathPlatform(platform);
  const segments: string[] = [];
  let cur = pathMod.resolve(absPath);
  while (true) {
    try {
      const st = fs.lstatSync(cur);
      if (st.isSymbolicLink()) {
        let resolved: string;
        try {
          resolved = fs.realpathSync.native(cur);
        } catch {
          throw new Error("ACCESS_DENIED: dangling symlink rejected.");
        }
        if (!allowedRoots.some((root) => isWithinRoot(root, resolved, platform))) {
          throw new Error("ACCESS_DENIED: symlink target escapes allowed workspace roots.");
        }
        cur = resolved;
      }
      const baseReal = fs.realpathSync.native(cur);
      if (!allowedRoots.some((root) => isWithinRoot(root, baseReal, platform))) {
        throw new Error("ACCESS_DENIED: resolved path escapes allowed workspace roots.");
      }
      if (segments.length === 0) {
        return { realPath: baseReal, exists: true };
      }
      const joined = pathMod.join(baseReal, ...segments.reverse());
      return { realPath: joined, exists: false };
    } catch (err: unknown) {
      const code = (err as NodeJS.ErrnoException)?.code;
      if (code === "ENOENT") {
        const parent = pathMod.dirname(cur);
        if (parent === cur) {
          throw new Error("ACCESS_DENIED: unable to resolve workspace path root.");
        }
        segments.push(pathMod.basename(cur));
        cur = parent;
        continue;
      }
      if (err instanceof Error && err.message.startsWith("ACCESS_DENIED")) {
        throw err;
      }
      throw new Error(`ACCESS_DENIED: failed to stat path (${code ?? "error"}).`);
    }
  }
}


export function resolveSandboxedUri(
  uriStr: string,
  ctx: SandboxContext,
  _allowNonExistent = false,
): ResolvedSandboxPath {
  const plat = ctx.platform ?? process.platform;
  const pathMod = getPathPlatform(plat);
  if (typeof uriStr !== "string") {
    throw new Error("ACCESS_DENIED: URI must be a string.");
  }
  const sepIdx = uriStr.indexOf("://");
  if (sepIdx <= 0) {
    throw new Error(`ACCESS_DENIED: malformed SemanticUri '${uriStr}'.`);
  }
  const scheme = uriStr.slice(0, sepIdx);
  const relPath = uriStr.slice(sepIdx + 3);

  // Stage 1: lexical validation on untrusted rel_path before any mount join
  if (relPath.startsWith("@/") || relPath === "@") {
    throw new Error(`ACCESS_DENIED: unbound module placeholder in URI '${uriStr}'.`);
  }
  if (/[\x00-\x1f\x7f]/.test(relPath) || relPath.includes("\\") || relPath.includes(":") || relPath.startsWith("/")) {
    throw new Error(`ACCESS_DENIED: forbidden character or prefix in URI '${uriStr}'.`);
  }
  const segments = relPath === "" ? [] : relPath.split("/");
  for (const seg of segments) {
    if (seg === "" || seg === "." || seg === "..") {
      throw new Error(`ACCESS_DENIED: forbidden path segment in URI '${uriStr}'.`);
    }
    if (plat === "win32" && /[.\s]$/.test(seg)) {
      throw new Error(`ACCESS_DENIED: trailing dot or space in Windows URI segment '${seg}'.`);
    }
  }

  // Stage 2: resolve trusted uri_mounts[scheme] and walk with lstatSync + realpathSync.native
  const mountRel = Object.prototype.hasOwnProperty.call(ctx.uriMounts, scheme)
    ? ctx.uriMounts[scheme]
    : undefined;
  if (typeof mountRel !== "string") {
    throw new Error(`ACCESS_DENIED: URI scheme '${scheme}://' is not exported in uri_mounts.`);
  }
  const allowedRoots = [ctx.realProjectRoot, ctx.realHostDir, ctx.realYscbRoot];
  const mountRootAbs = pathMod.resolve(ctx.realProjectRoot, mountRel);
  const mountResolved = resolveExistingAncestorRealpath(mountRootAbs, allowedRoots, plat);
  const realMountRoot = mountResolved.realPath;

  let curPath = realMountRoot;
  let exists = mountResolved.exists;
  for (let i = 0; i < segments.length; i += 1) {
    const seg = segments[i];
    const nextCandidate = pathMod.join(curPath, seg);
    if (!exists) {
      curPath = nextCandidate;
      continue;
    }
    try {
      const st = fs.lstatSync(nextCandidate);
      if (st.isSymbolicLink()) {
        const resolvedLink = fs.realpathSync.native(nextCandidate);
        if (
          !isWithinRoot(realMountRoot, resolvedLink, plat) ||
          !allowedRoots.some((r) => isWithinRoot(r, resolvedLink, plat))
        ) {
          throw new Error(`ACCESS_DENIED: symlink '${seg}' escapes mount boundary.`);
        }
        curPath = resolvedLink;
      } else {
        // Strictly restrict skipping per-segment realpathSync.native to Linux (case-sensitive, no 8.3 short names)
        // macOS APFS (case-insensitive) and Windows (8.3 short names) require realpathSync.native for denylist safety
        curPath = plat === "linux" ? nextCandidate : fs.realpathSync.native(nextCandidate);
      }
    } catch (err: unknown) {
      const code = (err as NodeJS.ErrnoException)?.code;
      if (code === "ENOENT") {
        // Distinguish dangling symlink (lstat succeeded, realpath threw ENOENT) from non-existent file
        let isDangling = false;
        try {
          if (fs.lstatSync(nextCandidate).isSymbolicLink()) {
            isDangling = true;
          }
        } catch {
          isDangling = false;
        }
        if (isDangling) {
          throw new Error(`ACCESS_DENIED: dangling symlink '${seg}' rejected.`);
        }
        exists = false;
        curPath = nextCandidate;
        continue;
      }
      if (err instanceof Error && err.message.startsWith("ACCESS_DENIED")) {
        throw err;
      }
      throw new Error(`ACCESS_DENIED: path verification failed (${code ?? "error"}).`);
    }
  }

  const candidateBeforeReal = segments.length > 0 ? pathMod.join(realMountRoot, ...segments) : realMountRoot;
  if (
    !isWithinRoot(realMountRoot, curPath, plat) ||
    !allowedRoots.some((r) => isWithinRoot(r, curPath, plat)) ||
    isSecretDenylisted(candidateBeforeReal, ctx) ||
    isSecretDenylisted(curPath, ctx)
  ) {
    throw new Error(`ACCESS_DENIED: target '${uriStr}' violates workspace boundary or secret denylist.`);
  }
  return { realPath: curPath, exists, relPath };
}

function matchesDeniedKey(key: string, upperPrefixes: readonly string[]): boolean {
  const up = key.toUpperCase();
  if (ALL_DENIED_CALLER_KEYS.has(up)) {
    return true;
  }
  return upperPrefixes.some((p) => p.length > 0 && up.startsWith(p));
}

export function buildSanitizedBaseEnv(
  baseEnv: NodeJS.ProcessEnv = process.env,
  agentEnvPrefixes: readonly string[] = [],
): NodeJS.ProcessEnv {
  const upperPrefixes = agentEnvPrefixes.map((p) => p.toUpperCase()).filter(Boolean);
  const clone: NodeJS.ProcessEnv = { ...baseEnv };
  for (const key of Object.keys(clone)) {
    if (matchesDeniedKey(key, upperPrefixes)) {
      delete clone[key];
    }
  }
  return clone;
}

export function buildSanitizedHumanPtyEnvDelta(
  baseEnv: NodeJS.ProcessEnv = process.env,
  terminalIntegratedEnv: Readonly<Record<string, unknown>> = {},
  agentEnvPrefixes: readonly string[] = [],
): Record<string, string | null> {
  const upperPrefixes = agentEnvPrefixes.map((p) => p.toUpperCase()).filter(Boolean);
  const delta: Record<string, string | null> = {};
  for (const stdKey of ALL_DENIED_CALLER_KEYS) {
    delta[stdKey] = null;
  }
  for (const key of [...Object.keys(baseEnv), ...Object.keys(terminalIntegratedEnv)]) {
    if (matchesDeniedKey(key, upperPrefixes)) {
      delta[key] = null;
    }
    if (key.toUpperCase() === "TERM" && key !== "TERM") {
      delta[key] = null;
    }
  }
  const curTerm = baseEnv.TERM;
  delta.TERM = !curTerm || curTerm.trim().toLowerCase() === "dumb" ? "xterm-256color" : curTerm;
  return delta;
}

export class PythonExecutableResolver {
  private cached: PythonProbeResult | null = null;
  private cacheKey = "";

  invalidate(): void {
    this.cached = null;
    this.cacheKey = "";
  }

  resolve(
    realHostDir: string,
    pythonHint: string,
    defaultInterpreterPath = "",
    platform: NodeJS.Platform = process.platform,
    probeFn: (exe: string, flags: string[]) => boolean = defaultPythonProbe,
  ): PythonProbeResult {
    const key = `${platform}|${realHostDir}|${pythonHint}|${defaultInterpreterPath}`;
    if (this.cached && this.cacheKey === key) {
      return this.cached;
    }
    const pathMod = getPathPlatform(platform);
    const candidates: PythonProbeResult[] = [];
    if (pythonHint && pathMod.isAbsolute(pythonHint)) {
      candidates.push({ executable: pythonHint, launcherFlags: [] });
    }
    const venvPy =
      platform === "win32"
        ? pathMod.join(realHostDir, ".venv", "Scripts", "python.exe")
        : pathMod.join(realHostDir, ".venv", "bin", "python");
    candidates.push({ executable: venvPy, launcherFlags: [] });
    if (defaultInterpreterPath && defaultInterpreterPath.trim()) {
      candidates.push({ executable: defaultInterpreterPath.trim(), launcherFlags: [] });
    }
    if (platform === "win32") {
      candidates.push({ executable: "python.exe", launcherFlags: [] });
      candidates.push({ executable: "py.exe", launcherFlags: ["-3"] });
    } else {
      candidates.push({ executable: "python3", launcherFlags: [] });
      candidates.push({ executable: "python", launcherFlags: [] });
    }

    for (const cand of candidates) {
      if (probeFn(cand.executable, cand.launcherFlags)) {
        this.cached = cand;
        this.cacheKey = key;
        return cand;
      }
    }
    throw new Error("No executable Python 3.11+ interpreter found for current OS/container.");
  }
}

export function defaultPythonProbe(executable: string, launcherFlags: string[]): boolean {
  try {
    childProcess.execFileSync(
      executable,
      [...launcherFlags, "-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"],
      { shell: false, windowsHide: true, timeout: 1500, stdio: "ignore" },
    );
    return true;
  } catch {
    return false;
  }
}

export interface TaskCliActionSpec {
  cli_command_path?: readonly string[];
  cli_positional_fields?: readonly string[];
}

export function buildCliArgvFromTask(
  taskId: string,
  args: Record<string, unknown> = {},
  cliSpec?: TaskCliActionSpec,
): string[] {
  let argv: string[];
  if (Array.isArray(cliSpec?.cli_command_path) && cliSpec.cli_command_path.length > 0) {
    argv = cliSpec.cli_command_path.map((seg) => String(seg));
  } else {
    const parts = taskId.split(".").filter(Boolean);
    // Core CLI mounts core.* tasks at root without the 'core' prefix (e.g. core.config.reload -> config reload)
    argv = parts[0] === "core" && parts.length > 1 ? parts.slice(1) : parts;
  }
  const consumed = new Set<string>();
  if (Array.isArray(cliSpec?.cli_positional_fields)) {
    for (const fieldName of cliSpec.cli_positional_fields) {
      if (Object.prototype.hasOwnProperty.call(args, fieldName)) {
        const val = args[fieldName];
        if (Array.isArray(val)) {
          for (const elem of val) {
            if (elem !== null && elem !== undefined) {
              argv.push(typeof elem === "string" ? elem : JSON.stringify(elem));
            }
          }
          consumed.add(fieldName);
        } else if (val !== null && val !== undefined) {
          argv.push(typeof val === "string" ? val : JSON.stringify(val));
          consumed.add(fieldName);
        }
      }
    }
  }
  for (const [k, v] of Object.entries(args)) {
    if (consumed.has(k)) continue;
    const flag = `--${k.replace(/_/g, "-")}`;
    if (typeof v === "boolean") {
      if (v) argv.push(flag);
    } else if (v !== null && v !== undefined) {
      argv.push(flag, typeof v === "string" ? v : JSON.stringify(v));
    }
  }
  return argv;
}

export function assertSafeArgv(argv: readonly string[], isSecret = false): void {
  if (isSecret) {
    throw new Error("SECURITY_BLOCKED: secret values are strictly forbidden in CLI argv.");
  }
  for (const arg of argv) {
    if (typeof arg !== "string" || arg.includes("\0")) {
      throw new Error("SECURITY_BLOCKED: CLI argument contains forbidden NUL byte.");
    }
  }
}

export async function execHeadlessYscb(opts: {
  pythonExe: string;
  launcherFlags: string[];
  realYscbEntryPath: string;
  realHostDir: string;
  argv: string[];
  agentEnvPrefixes: readonly string[];
  isSecret?: boolean;
  timeoutMs?: number;
}): Promise<{ stdout: string; stderr: string }> {
  assertSafeArgv(opts.argv, opts.isSecret === true);
  const fullArgs = [...opts.launcherFlags, opts.realYscbEntryPath, ...opts.argv];
  return new Promise((resolve, reject) => {
    childProcess.execFile(
      opts.pythonExe,
      fullArgs,
      {
        cwd: opts.realHostDir,
        shell: false,
        windowsHide: true,
        env: buildSanitizedBaseEnv(process.env, opts.agentEnvPrefixes),
        timeout: opts.timeoutMs ?? 15000,
        maxBuffer: 4 * 1024 * 1024,
      },
      (err, stdout, stderr) => {
        if (err) {
          // Strip cmd/spawnargs to ensure no argument metadata leaks into error logs
          const sanitized = new Error(`Headless yscb invocation failed (code=${String(err.code ?? "err")}).`);
          reject(sanitized);
          return;
        }
        resolve({ stdout: String(stdout), stderr: String(stderr) });
      },
    );
  });
}

export interface TaskCliSpec {
  cli_command_path?: readonly string[];
  cli_positional_fields?: readonly string[];
}

const VALID_MOD_ID_RE = /^[a-z][a-z0-9_-]{0,63}$/;

export class TaskCliIndexCache {
  private readonly modulesRoot: string;
  private readonly cache = new Map<string, { mtimeMs: number; size: number; tasks: Map<string, TaskCliSpec> }>();

  constructor(
    realYscbRoot: string,
    private readonly platform: NodeJS.Platform = process.platform,
  ) {
    this.modulesRoot = getPathPlatform(platform).join(realYscbRoot, ".modules");
  }

  invalidate(): void {
    this.cache.clear();
  }

  lookup(taskId: string): TaskCliSpec | undefined {
    const dot = taskId.indexOf(".");
    if (dot <= 0) return undefined;
    const modId = taskId.slice(0, dot);
    if (!VALID_MOD_ID_RE.test(modId)) return undefined;
    const tasks = this.loadModuleTasks(modId);
    return tasks?.get(taskId);
  }

  private loadModuleTasks(modId: string): Map<string, TaskCliSpec> | null {
    const pathMod = getPathPlatform(this.platform);
    const idxPath = pathMod.join(this.modulesRoot, modId, "tasks.index.json");
    try {
      const st = fs.lstatSync(idxPath);
      if (!st.isFile() || st.isSymbolicLink()) return null;
      const realModRoot = fs.realpathSync.native(this.modulesRoot);
      const realIdx = fs.realpathSync.native(idxPath);
      if (!isWithinRoot(realModRoot, realIdx, this.platform)) return null;
      const hit = this.cache.get(modId);
      if (hit && hit.mtimeMs === st.mtimeMs && hit.size === st.size) {
        return hit.tasks;
      }
      const doc = JSON.parse(fs.readFileSync(realIdx, "utf8")) as Record<string, unknown>;
      const rawTasks = Array.isArray(doc?.tasks) ? doc.tasks : [];
      const map = new Map<string, TaskCliSpec>();
      for (const entry of rawTasks) {
        if (!entry || typeof entry !== "object" || Array.isArray(entry)) continue;
        const rec = entry as Record<string, unknown>;
        const tid = typeof rec.task_id === "string" ? rec.task_id : "";
        if (!tid) continue;
        const spec: { cli_command_path?: string[]; cli_positional_fields?: string[] } = {};
        if (
          Array.isArray(rec.command_path) &&
          rec.command_path.length > 0 &&
          rec.command_path.every((s): s is string => typeof s === "string" && s.length > 0)
        ) {
          spec.cli_command_path = modId === "core" ? [...rec.command_path] : [modId, ...rec.command_path];
        }
        if (Array.isArray(rec.args)) {
          const posFields: string[] = [];
          for (const a of rec.args) {
            if (a && typeof a === "object" && !Array.isArray(a)) {
              const f = (a as Record<string, unknown>).field;
              if (typeof f === "string" && f.length > 0) posFields.push(f);
            }
          }
          if (posFields.length > 0) spec.cli_positional_fields = posFields;
        }
        map.set(tid, spec);
      }
      this.cache.set(modId, { mtimeMs: st.mtimeMs, size: st.size, tasks: map });
      return map;
    } catch {
      return null;
    }
  }
}

export function resolveCacheWatchTarget(
  glob: string,
  realYscbRoot: string,
  platform: NodeJS.Platform = process.platform,
): { baseDir: string; pattern: string } | null {
  const norm = glob.replace(/\\/g, "/");
  const m = /(?:^|\/)\.cache\/(.+)$/.exec(norm);
  if (!m) return null;
  const tailSegs = m[1].split("/");
  if (tailSegs.length === 0) return null;
  for (const seg of tailSegs) {
    if (!seg || seg === "." || seg === ".." || seg.includes(":") || /[\x00-\x1f\x7f]/.test(seg)) {
      return null;
    }
  }
  const pathMod = getPathPlatform(platform);
  const cacheRoot = pathMod.join(realYscbRoot, ".cache");
  let staticPrefixCount = 0;
  while (staticPrefixCount < tailSegs.length - 1 && !/[*?[\]{}]/.test(tailSegs[staticPrefixCount])) {
    staticPrefixCount += 1;
  }
  if (staticPrefixCount > 0) {
    const candidateBase = pathMod.join(cacheRoot, ...tailSegs.slice(0, staticPrefixCount));
    if (!isWithinRoot(cacheRoot, candidateBase, platform)) return null;
    try {
      const st = fs.lstatSync(candidateBase);
      if (st.isDirectory() && !st.isSymbolicLink()) {
        return { baseDir: candidateBase, pattern: tailSegs.slice(staticPrefixCount).join("/") };
      }
    } catch {
      // Subdirectory does not exist yet; anchor at .cache root instead
    }
  }
  return { baseDir: cacheRoot, pattern: tailSegs.join("/") };
}
