import * as crypto from "node:crypto";
import * as fs from "node:fs";
import * as net from "node:net";
import { DaemonEndpointFile, DaemonStatusSnapshot, JsonObject, JsonValue } from "./types";
import { getPathPlatform, normComparePath } from "./safetyRouter";

export type ConnectionState = "SLEEPING" | "CONNECTING" | "ONLINE" | "STOPPING";

const PROTOCOL_VERSION = 2;
const MAX_FRAME_BYTES = 64 * 1024 * 1024;
const HANDSHAKE_TIMEOUT_MS = 2000;
const STARTUP_RETRY_BACKOFF_MS: readonly number[] = [250, 600, 1200];

interface WireFrame {
  kind: string;
  stream_id: number;
  payload: JsonObject;
  meta?: JsonObject;
}

export function encodeRpcFrame(frame: WireFrame): Buffer {
  const bodyObj: Record<string, unknown> = {
    kind: frame.kind,
    stream_id: frame.stream_id,
    payload: frame.payload,
  };
  if (frame.meta && Object.keys(frame.meta).length > 0) {
    bodyObj.meta = frame.meta;
  }
  const body = Buffer.from(JSON.stringify(bodyObj), "utf8");
  if (body.length > MAX_FRAME_BYTES) {
    throw new Error(`RPC frame exceeds ${MAX_FRAME_BYTES} bytes.`);
  }
  const header = Buffer.allocUnsafe(4);
  header.writeUInt32BE(body.length, 0);
  return Buffer.concat([header, body]);
}

export function isSameEndpointWorkspace(
  endpointWorkspaceRoot: string,
  realYscbRoot: string,
  platform: NodeJS.Platform = process.platform,
): boolean {
  const pathMod = getPathPlatform(platform);
  if (typeof endpointWorkspaceRoot !== "string" || !pathMod.isAbsolute(endpointWorkspaceRoot)) {
    return false;
  }
  try {
    const resolved = fs.realpathSync.native(endpointWorkspaceRoot);
    return normComparePath(resolved, platform) === normComparePath(realYscbRoot, platform);
  } catch {
    return false;
  }
}

export function readDaemonEndpointFile(
  endpointPath: string,
  realYscbRoot: string,
  platform: NodeJS.Platform = process.platform,
): DaemonEndpointFile | null {
  try {
    const raw = fs.readFileSync(endpointPath, "utf8");
    const parsed = JSON.parse(raw) as Partial<DaemonEndpointFile>;
    if (
      typeof parsed.pid !== "number" ||
      typeof parsed.host !== "string" ||
      typeof parsed.port !== "number" ||
      !Number.isInteger(parsed.port) ||
      parsed.port < 1 ||
      parsed.port > 65535 ||
      typeof parsed.boot_id !== "string" ||
      typeof parsed.auth_token !== "string" ||
      typeof parsed.workspace_root !== "string"
    ) {
      return null;
    }
    if (!isSameEndpointWorkspace(parsed.workspace_root, realYscbRoot, platform)) {
      return null;
    }
    return parsed as DaemonEndpointFile;
  } catch {
    return null;
  }
}

interface PendingControl {
  resolve: (resp: JsonObject) => void;
  reject: (err: Error) => void;
  timer: NodeJS.Timeout;
}

interface PendingCall {
  taskId: string;
  resolve: (resp: JsonObject) => void;
  reject: (err: Error) => void;
  timer: NodeJS.Timeout;
}

interface OnlineWaiter {
  resolve: () => void;
  reject: (err: Error) => void;
  timer: NodeJS.Timeout;
}

export class RpcConnectionFsm {
  private state: ConnectionState = "SLEEPING";
  private connectionEpoch = 0;
  private socket: net.Socket | null = null;
  private currentBootId: string | null = null;
  private currentPort: number | null = null;
  private staleBootId: string | null = null;
  private staleEndpointMtimeMs: number | null = null;
  private bootRetryBootId: string | null = null;
  private bootRetryCount = 0;
  private retryTimer: NodeJS.Timeout | null = null;
  private nextStreamId = 1;
  private recvBuffer: Buffer = Buffer.alloc(0);
  private pendingControls = new Map<string, PendingControl>();
  private pendingCalls = new Map<number, PendingCall>();
  private onlineWaiters: OnlineWaiter[] = [];
  private stateListeners: Array<(st: ConnectionState) => void> = [];

  constructor(
    private readonly endpointPath: string,
    private readonly realYscbRoot: string,
    private readonly realHostDir: string,
    private readonly logFn: (msg: string) => void = () => {},
    private readonly platform: NodeJS.Platform = process.platform,
  ) {}

  getState(): ConnectionState {
    return this.state;
  }

  getEpoch(): number {
    return this.connectionEpoch;
  }

  onStateChange(listener: (st: ConnectionState) => void): () => void {
    this.stateListeners.push(listener);
    return () => {
      this.stateListeners = this.stateListeners.filter((l) => l !== listener);
    };
  }

  private setState(next: ConnectionState): void {
    if (this.state === next) {
      return;
    }
    this.state = next;
    if (next === "ONLINE") {
      const waiters = this.onlineWaiters.splice(0);
      for (const w of waiters) {
        clearTimeout(w.timer);
        w.resolve();
      }
    }
    for (const l of this.stateListeners) {
      try {
        l(next);
      } catch {
        // Isolate listener failures
      }
    }
  }

  private rejectAllPending(reason: string): void {
    for (const [reqId, p] of this.pendingControls.entries()) {
      clearTimeout(p.timer);
      this.pendingControls.delete(reqId);
      p.reject(new Error(reason));
    }
    for (const [sid, p] of this.pendingCalls.entries()) {
      clearTimeout(p.timer);
      this.pendingCalls.delete(sid);
      p.reject(new Error(`${reason} (task=${p.taskId}, stream=${sid})`));
    }
    if (this.state === "STOPPING") {
      const waiters = this.onlineWaiters.splice(0);
      for (const w of waiters) {
        clearTimeout(w.timer);
        w.reject(new Error(reason));
      }
    }
  }

  private allocateStreamId(): number {
    let attempts = 0;
    while (this.pendingCalls.has(this.nextStreamId) || this.nextStreamId > 0x7ffffffd) {
      this.nextStreamId = this.nextStreamId >= 0x7ffffffd ? 1 : this.nextStreamId + 2;
      attempts += 1;
      if (attempts > 100000) {
        throw new Error("RPC stream_id space exhausted.");
      }
    }
    const sid = this.nextStreamId;
    this.nextStreamId = sid >= 0x7ffffffd ? 1 : sid + 2;
    return sid;
  }

  private clearRetryTimer(): void {
    if (this.retryTimer !== null) {
      clearTimeout(this.retryTimer);
      this.retryTimer = null;
    }
  }

  private readEndpointMtimeMs(): number | null {
    try {
      return fs.statSync(this.endpointPath).mtimeMs;
    } catch {
      return null;
    }
  }

  tryConnectFromDisk(force = false): void {
    if (this.state === "STOPPING") {
      return;
    }
    if (force) {
      this.clearRetryTimer();
      this.staleBootId = null;
      this.staleEndpointMtimeMs = null;
      this.bootRetryBootId = null;
      this.bootRetryCount = 0;
    }
    const ep = readDaemonEndpointFile(this.endpointPath, this.realYscbRoot, this.platform);
    if (!ep) {
      this.clearRetryTimer();
      this.staleBootId = null;
      this.staleEndpointMtimeMs = null;
      this.bootRetryBootId = null;
      this.bootRetryCount = 0;
      if (this.state === "SLEEPING") {
        return;
      }
      this.disconnectToSleeping("DAEMON_GONE");
      return;
    }
    if (!force && this.staleBootId !== null && ep.boot_id === this.staleBootId) {
      const mtimeNow = this.readEndpointMtimeMs();
      if (mtimeNow === null || mtimeNow === this.staleEndpointMtimeMs) {
        return;
      }
      this.staleBootId = null;
      this.staleEndpointMtimeMs = null;
      this.bootRetryBootId = null;
      this.bootRetryCount = 0;
    }
    if ((this.state === "ONLINE" || this.state === "CONNECTING") && this.currentBootId === ep.boot_id) {
      return;
    }
    if (this.bootRetryBootId !== ep.boot_id) {
      this.bootRetryBootId = ep.boot_id;
      this.bootRetryCount = 0;
    }
    this.connectEndpoint(ep);
  }

  private connectEndpoint(ep: DaemonEndpointFile): void {
    const prevBoot = this.currentBootId;
    this.connectionEpoch += 1;
    const myEpoch = this.connectionEpoch;
    if (this.socket) {
      const old = this.socket;
      this.socket = null;
      old.removeAllListeners();
      old.destroy();
    }
    this.recvBuffer = Buffer.alloc(0);
    if (prevBoot !== null && prevBoot !== ep.boot_id) {
      this.rejectAllPending("DAEMON_RESTARTED");
    } else {
      this.rejectAllPending("RPC_RECONNECTING");
    }
    this.currentBootId = ep.boot_id;
    this.currentPort = ep.port;
    this.staleBootId = null;
    this.setState("CONNECTING");

    const sock = net.createConnection({ host: ep.host, port: ep.port });
    sock.setNoDelay(true);
    this.socket = sock;

    const hsTimer = setTimeout(() => {
      if (myEpoch !== this.connectionEpoch || this.state !== "CONNECTING") {
        return;
      }
      this.logFn(`RPC handshake timeout (boot=${ep.boot_id.slice(0, 8)}).`);
      this.staleBootId = ep.boot_id;
      this.staleEndpointMtimeMs = this.readEndpointMtimeMs();
      this.disconnectToSleeping("HANDSHAKE_TIMEOUT");
    }, HANDSHAKE_TIMEOUT_MS);

    const onDisconnect = (tag: string): void => {
      clearTimeout(hsTimer);
      if (myEpoch !== this.connectionEpoch) {
        return;
      }
      const closedBoot = this.currentBootId;
      const closedPort = this.currentPort;
      if (this.socket === sock) {
        this.socket = null;
      }
      sock.removeAllListeners();
      sock.destroy();
      this.recvBuffer = Buffer.alloc(0);
      this.rejectAllPending(tag);

      // Bounded startup-race retry: if daemon.json was written moments before listen(),
      // allow up to STARTUP_RETRY_BACKOFF_MS.length retries before marking the boot_id stale.
      const wasConnecting = this.state === "CONNECTING";
      const fresh = readDaemonEndpointFile(this.endpointPath, this.realYscbRoot, this.platform);
      if (!fresh) {
        this.staleBootId = null;
        this.staleEndpointMtimeMs = null;
        this.bootRetryBootId = null;
        this.bootRetryCount = 0;
        this.currentBootId = null;
        this.currentPort = null;
        this.setState("SLEEPING");
        return;
      }
      if (fresh.boot_id === closedBoot && fresh.port === closedPort) {
        this.currentBootId = null;
        this.currentPort = null;
        if (
          wasConnecting &&
          tag === "RPC_TRANSPORT_ERROR" &&
          closedBoot !== null &&
          this.bootRetryCount < STARTUP_RETRY_BACKOFF_MS.length
        ) {
          const delayMs = STARTUP_RETRY_BACKOFF_MS[this.bootRetryCount];
          this.bootRetryBootId = closedBoot;
          this.bootRetryCount += 1;
          this.setState("SLEEPING");
          this.clearRetryTimer();
          this.retryTimer = setTimeout(() => {
            this.retryTimer = null;
            if (this.state === "SLEEPING") {
              this.tryConnectFromDisk(false);
            }
          }, delayMs);
          return;
        }
        this.staleBootId = closedBoot;
        this.staleEndpointMtimeMs = this.readEndpointMtimeMs();
        this.setState("SLEEPING");
        return;
      }
      this.bootRetryBootId = fresh.boot_id;
      this.bootRetryCount = 0;
      this.connectEndpoint(fresh);
    };

    sock.on("connect", () => {
      if (myEpoch !== this.connectionEpoch) {
        return;
      }
      // Keep auth_token strictly inside this ephemeral closure; never log it
      const helloBytes = encodeRpcFrame({
        kind: "hello",
        stream_id: 0,
        payload: {
          protocol: PROTOCOL_VERSION,
          auth_token: ep.auth_token,
          boot_id: ep.boot_id,
          workspace_root: this.realYscbRoot,
        },
      });
      sock.write(helloBytes);
    });

    sock.on("data", (chunk: Buffer) => {
      if (myEpoch !== this.connectionEpoch) {
        return;
      }
      this.recvBuffer = this.recvBuffer.length === 0 ? chunk : Buffer.concat([this.recvBuffer, chunk]);
      this.drainFrames(myEpoch, ep.boot_id, hsTimer);
    });

    sock.on("error", () => onDisconnect("RPC_TRANSPORT_ERROR"));
    sock.on("close", () => onDisconnect("RPC_TRANSPORT_CLOSED"));
  }

  private drainFrames(myEpoch: number, expectedBoot: string, hsTimer: NodeJS.Timeout): void {
    while (this.recvBuffer.length >= 4) {
      const len = this.recvBuffer.readUInt32BE(0);
      if (len > MAX_FRAME_BYTES) {
        this.disconnectToSleeping("FRAME_TOO_LARGE");
        return;
      }
      if (this.recvBuffer.length < 4 + len) {
        return;
      }
      const body = this.recvBuffer.subarray(4, 4 + len).toString("utf8");
      this.recvBuffer = this.recvBuffer.length === 4 + len ? Buffer.alloc(0) : this.recvBuffer.subarray(4 + len);
      let frame: WireFrame;
      try {
        frame = JSON.parse(body) as WireFrame;
      } catch {
        this.disconnectToSleeping("FRAME_JSON_INVALID");
        return;
      }
      if (myEpoch !== this.connectionEpoch) {
        return;
      }
      this.handleInboundFrame(frame, expectedBoot, hsTimer);
    }
  }

  private handleInboundFrame(frame: WireFrame, expectedBoot: string, hsTimer: NodeJS.Timeout): void {
    if (frame.kind === "hello_ack" && frame.stream_id === 0) {
      clearTimeout(hsTimer);
      if (
        frame.payload?.ok === true &&
        frame.payload?.protocol === PROTOCOL_VERSION &&
        frame.payload?.boot_id === expectedBoot
      ) {
        this.clearRetryTimer();
        this.staleBootId = null;
        this.staleEndpointMtimeMs = null;
        this.bootRetryBootId = null;
        this.bootRetryCount = 0;
        this.setState("ONLINE");
      } else {
        this.staleBootId = expectedBoot;
        this.staleEndpointMtimeMs = this.readEndpointMtimeMs();
        this.disconnectToSleeping("HELLO_REJECTED");
      }
      return;
    }
    if (frame.kind === "control_ack" && frame.stream_id === 0) {
      const reqId = typeof frame.meta?.req_id === "string" ? frame.meta.req_id : "";
      const pending = this.pendingControls.get(reqId);
      if (pending) {
        clearTimeout(pending.timer);
        this.pendingControls.delete(reqId);
        pending.resolve(frame.payload ?? {});
      }
      return;
    }
    if (frame.kind === "call_result" && frame.stream_id > 0) {
      const pending = this.pendingCalls.get(frame.stream_id);
      if (pending) {
        clearTimeout(pending.timer);
        this.pendingCalls.delete(frame.stream_id);
        const payload: JsonObject = frame.payload && typeof frame.payload === "object" ? frame.payload : {};
        const metaCode = typeof frame.meta?.error_code === "string" ? frame.meta.error_code : "";
        const metaMsg = typeof frame.meta?.error_message === "string" ? frame.meta.error_message : "";
        if (payload.ok !== true && !payload.error && (metaCode || metaMsg)) {
          pending.resolve({
            ...payload,
            ok: false,
            error: {
              code: metaCode || "RPC_ERROR",
              message: metaMsg || "Daemon task rejected.",
            },
          });
        } else {
          pending.resolve(payload);
        }
      }
    }
  }

  private disconnectToSleeping(reason: string): void {
    this.clearRetryTimer();
    this.connectionEpoch += 1;
    if (this.socket) {
      const old = this.socket;
      this.socket = null;
      old.removeAllListeners();
      old.destroy();
    }
    this.recvBuffer = Buffer.alloc(0);
    this.currentBootId = null;
    this.currentPort = null;
    this.rejectAllPending(reason);
    if (this.state !== "STOPPING") {
      this.setState("SLEEPING");
    }
  }

  waitForOnline(timeoutMs = 10000): Promise<void> {
    if (this.state === "ONLINE") {
      return Promise.resolve();
    }
    if (this.state === "STOPPING") {
      return Promise.reject(new Error("EXTENSION_DISPOSED"));
    }
    return new Promise((resolve, reject) => {
      const waiter: OnlineWaiter = {
        resolve,
        reject,
        timer: setTimeout(() => {
          this.onlineWaiters = this.onlineWaiters.filter((w) => w !== waiter);
          reject(new Error(`Timed out waiting ${timeoutMs}ms for daemon HELLO_ACK.`));
        }, timeoutMs),
      };
      this.onlineWaiters.push(waiter);
      this.tryConnectFromDisk(true);
    });
  }

  sendControl(kind: "control_status" | "control_reload" | "control_stop", payload: JsonObject, timeoutMs = 5000): Promise<JsonObject> {
    if (this.state !== "ONLINE" || !this.socket) {
      return Promise.reject(new Error("RPC_NOT_ONLINE"));
    }
    const reqId = crypto.randomBytes(12).toString("hex");
    const wire = encodeRpcFrame({ kind, stream_id: 0, payload, meta: { req_id: reqId } });
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pendingControls.delete(reqId);
        reject(new Error(`Control frame '${kind}' timed out after ${timeoutMs}ms.`));
      }, timeoutMs);
      this.pendingControls.set(reqId, { resolve, reject, timer });
      this.socket!.write(wire);
    });
  }

  async queryStatus(timeoutMs = 3000): Promise<DaemonStatusSnapshot | null> {
    const resp = await this.sendControl("control_status", {}, timeoutMs);
    if (resp.ok === true && resp.status && typeof resp.status === "object") {
      return resp.status as unknown as DaemonStatusSnapshot;
    }
    return null;
  }

  callTask(
    taskId: string,
    rawInput: JsonObject,
    opts: { priority?: "background" | "foreground"; allowConditional?: boolean; timeoutMs?: number } = {},
  ): Promise<JsonObject> {
    if (this.state !== "ONLINE" || !this.socket) {
      return Promise.reject(new Error(`RPC_NOT_ONLINE (task=${taskId})`));
    }
    const priority = opts.priority ?? "background";
    const allowConditional = opts.allowConditional ?? false;
    const timeoutMs = opts.timeoutMs ?? 15000;
    const streamId = this.allocateStreamId();
    const envelope: JsonObject = {
      task_id: taskId,
      raw_input: rawInput,
      workspace_root: this.realYscbRoot,
      caller_cwd: this.realHostDir,
      caller_env: {},
      caller_surface: "sdk",
      priority,
      approval_scope: [],
      allow_conditional: allowConditional,
      timeout_ms: timeoutMs,
      propagation: {},
      client_owns_flight_logs: false,
      include_presentation: false,
    };
    const wire = encodeRpcFrame({ kind: "call_start", stream_id: streamId, payload: envelope });
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pendingCalls.delete(streamId);
        // Never echo request payload to prevent secret leakage
        this.logFn(`RPC timeout (task=${taskId}, stream=${streamId}, code=TASK_TIMEOUT).`);
        reject(new Error(`RPC timeout (task=${taskId}, stream=${streamId}, code=TASK_TIMEOUT).`));
      }, timeoutMs);
      this.pendingCalls.set(streamId, { taskId, resolve, reject, timer });
      this.socket!.write(wire);
    });
  }

  dispose(): void {
    this.setState("STOPPING");
    this.disconnectToSleeping("EXTENSION_DISPOSED");
  }
}

export function extractRpcRawValue(reply: JsonObject): JsonValue | undefined {
  if (reply.ok !== true) {
    const errObj = reply.error as JsonObject | undefined;
    const code = typeof errObj?.code === "string" ? errObj.code : "RPC_ERROR";
    const msg = typeof errObj?.message === "string" ? errObj.message : "Daemon task failed.";
    throw new Error(`[${code}] ${msg}`);
  }
  return reply.raw_value;
}
