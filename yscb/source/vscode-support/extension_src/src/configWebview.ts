import * as crypto from "node:crypto";
import { ConfigInspectData, JsonObject, JsonValue } from "./types";
import { extractRpcRawValue, RpcConnectionFsm } from "./rpcClient";
import { execHeadlessYscb } from "./safetyRouter";
import { extractJsonObjectField, readOfflineModuleConfigAndSchema } from "./offlineStore";

export function buildConfigInspectColdArgv(modId: string): string[] {
  return ["--cold", "--json", "config", "inspect", "--", modId];
}

export function buildConfigSetColdArgv(
  modId: string,
  key: string,
  typedValue: JsonValue,
  local: boolean,
): string[] {
  return [
    "--cold",
    "--json",
    "config",
    "set",
    ...(local ? ["--local"] : []),
    "--",
    modId,
    key,
    JSON.stringify(typedValue),
  ];
}

export function buildConfigUnsetLocalColdArgv(modId: string, key: string): string[] {
  return ["--cold", "--json", "config", "unset", "--local", "--", modId, key];
}

export interface HeadlessRunner {
  run: (argv: string[], isSecret?: boolean) => Promise<{ stdout: string; stderr: string }>;
}

export async function loadModuleConfigForGui(opts: {
  modId: string;
  rpc: RpcConnectionFsm;
  realProjectRoot: string;
  realYscbRoot: string;
  loadLocalWhileSleeping?: boolean;
  headless: HeadlessRunner;
}): Promise<{ mode: "online" | "offline" | "cold_local"; data: ConfigInspectData }> {
  if (opts.rpc.getState() === "ONLINE") {
    const reply = await opts.rpc.callTask(
      "core.config.inspect",
      { module: opts.modId },
      { priority: "background", allowConditional: false },
    );
    const rawVal = extractRpcRawValue(reply);
    const dataObj = extractJsonObjectField(rawVal, "data") ?? (rawVal as JsonObject | undefined);
    if (dataObj) {
      return { mode: "online", data: dataObj as unknown as ConfigInspectData };
    }
  }
  if (opts.loadLocalWhileSleeping) {
    const res = await opts.headless.run(buildConfigInspectColdArgv(opts.modId), false);
    const parsed = JSON.parse(res.stdout) as Record<string, unknown>;
    if ("ok" in parsed && parsed.ok !== true) {
      const errObj = parsed.error as Record<string, unknown> | undefined;
      const errMsg = typeof errObj?.message === "string" ? errObj.message : "Cold config inspect failed.";
      throw new Error(errMsg);
    }
    const valObj =
      parsed.value && typeof parsed.value === "object" && !Array.isArray(parsed.value)
        ? (parsed.value as Record<string, unknown>)
        : undefined;
    const payload = (valObj?.data ?? valObj ?? parsed.data ?? parsed) as ConfigInspectData;
    return { mode: "cold_local", data: payload };
  }
  const { schema, projectLayer } = readOfflineModuleConfigAndSchema(
    opts.realProjectRoot,
    opts.realYscbRoot,
    opts.modId,
  );
  return {
    mode: "offline",
    data: {
      module: opts.modId,
      effective: projectLayer,
      schema,
      project_layer: projectLayer,
      local_layer: undefined,
      configured_local_secrets: undefined,
    },
  };
}

export async function saveConfigField(opts: {
  modId: string;
  key: string;
  typedValue: JsonValue;
  local: boolean;
  isSecret: boolean;
  rpc: RpcConnectionFsm;
  headless: HeadlessRunner;
  onStatus?: (msg: string) => void;
  wakeTimeoutMs?: number;
}): Promise<{ skipped?: boolean; transport: "rpc" | "cold_cli" | "none" }> {
  if (opts.isSecret) {
    if (opts.typedValue === "" || opts.typedValue === null) {
      return { skipped: true, transport: "none" };
    }
    if (opts.rpc.getState() !== "ONLINE") {
      opts.onStatus?.("Starting daemon to store secret securely...");
      await opts.headless.run(["--json", "daemon", "start"], false);
      await opts.rpc.waitForOnline(opts.wakeTimeoutMs ?? 10000);
    }
    const reply = await opts.rpc.callTask(
      "core.config.set",
      {
        module: opts.modId,
        key: opts.key,
        value: JSON.stringify(opts.typedValue),
        local: true,
      },
      { priority: "foreground", allowConditional: true },
    );
    extractRpcRawValue(reply);
    return { transport: "rpc" };
  }

  if (opts.rpc.getState() === "ONLINE") {
    const reply = await opts.rpc.callTask(
      "core.config.set",
      {
        module: opts.modId,
        key: opts.key,
        value: JSON.stringify(opts.typedValue),
        local: opts.local,
      },
      { priority: "foreground", allowConditional: true },
    );
    extractRpcRawValue(reply);
    return { transport: "rpc" };
  }

  await opts.headless.run(
    buildConfigSetColdArgv(opts.modId, opts.key, opts.typedValue, opts.local),
    false,
  );
  return { transport: "cold_cli" };
}

export async function clearLocalSecretField(opts: {
  modId: string;
  key: string;
  rpc: RpcConnectionFsm;
  headless: HeadlessRunner;
}): Promise<{ transport: "rpc" | "cold_cli" }> {
  if (opts.rpc.getState() === "ONLINE") {
    const reply = await opts.rpc.callTask(
      "core.config.unset",
      { module: opts.modId, key: opts.key, local: true },
      { priority: "foreground", allowConditional: true },
    );
    extractRpcRawValue(reply);
    return { transport: "rpc" };
  }
  await opts.headless.run(buildConfigUnsetLocalColdArgv(opts.modId, opts.key), false);
  return { transport: "cold_cli" };
}

export function generateCspNonce(): string {
  return crypto.randomBytes(16).toString("base64url");
}

export function buildConfigWebviewHtml(nonce: string, modId: string, initialPayload: Record<string, unknown>): string {
  const safeJson = JSON.stringify(initialPayload).replace(/</g, "\\u003c").replace(/>/g, "\\u003e");
  const safeTitle = modId.replace(/[<>&"']/g, "");
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'nonce-${nonce}'; style-src 'nonce-${nonce}';" />
<title>YSCB Config: ${safeTitle}</title>
<style nonce="${nonce}">
body{font-family:var(--vscode-font-family);color:var(--vscode-foreground);padding:12px 16px;}
.hdr{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--vscode-panel-border);padding-bottom:8px;margin-bottom:12px;}
.row{margin:10px 0;padding:8px;border:1px solid var(--vscode-panel-border);border-radius:4px;}
.row label{font-weight:600;display:block;margin-bottom:4px;}
.meta{font-size:12px;opacity:.8;margin-bottom:6px;}
.ctrl{display:flex;gap:8px;align-items:center;flex-wrap:wrap;}
input[type=text],input[type=number],input[type=password],select{background:var(--vscode-input-background);color:var(--vscode-input-foreground);border:1px solid var(--vscode-input-border);padding:4px 8px;min-width:220px;}
button{background:var(--vscode-button-background);color:var(--vscode-button-foreground);border:none;padding:5px 10px;cursor:pointer;}
button.sec{background:var(--vscode-button-secondaryBackground);color:var(--vscode-button-secondaryForeground);}
#status{margin:8px 0;font-size:12px;color:var(--vscode-descriptionForeground);}
</style>
</head>
<body>
<div class="hdr"><h3>Module Config: ${safeTitle}</h3><button id="loadLocal" class="sec">Load Local Layer</button></div>
<div id="status"></div>
<div id="fields"></div>
<script nonce="${nonce}">
const vscode = acquireVsCodeApi();
let state = ${safeJson};
const statusEl = document.getElementById("status");
const fieldsEl = document.getElementById("fields");
document.getElementById("loadLocal").addEventListener("click", () => {
  statusEl.textContent = "Loading local layer (--cold)...";
  vscode.postMessage({ type: "loadLocal" });
});
function render() {
  statusEl.textContent = "Mode: " + state.mode;
  const props = (state.data && state.data.schema && state.data.schema.properties) || {};
  const eff = (state.data && state.data.effective) || {};
  const projLayer = (state.data && state.data.project_layer) || {};
  const localLayer = (state.data && state.data.local_layer) || null;
  const secrets = new Set((state.data && state.data.configured_local_secrets) || []);
  fieldsEl.innerHTML = "";
  for (const [key, sc] of Object.entries(props)) {
    const isSecret = sc && (sc.writeOnly === true || sc["x-yscb-secret"] === true);
    const scType = sc && typeof sc.type === "string" ? sc.type : "";
    const row = document.createElement("div");
    row.className = "row";
    const lbl = document.createElement("label");
    lbl.textContent = key + (isSecret ? " [Local Secret]" : "");
    row.appendChild(lbl);
    const meta = document.createElement("div");
    meta.className = "meta";
    if (isSecret) {
      meta.textContent = secrets.has(key) ? "Local layer: configured (hidden)" : "Local layer: not configured";
    } else {
      const parts = ["Effective: " + JSON.stringify(eff[key])];
      if (Object.prototype.hasOwnProperty.call(projLayer, key)) parts.push("Project: " + JSON.stringify(projLayer[key]));
      if (localLayer && Object.prototype.hasOwnProperty.call(localLayer, key)) parts.push("Local: " + JSON.stringify(localLayer[key]));
      meta.textContent = parts.join(" | ");
    }
    row.appendChild(meta);
    const ctrl = document.createElement("div");
    ctrl.className = "ctrl";
    let inp;
    if (scType === "boolean") {
      inp = document.createElement("select");
      for (const v of ["true","false"]) { const o = document.createElement("option"); o.value = v; o.textContent = v; if (String(eff[key]) === v) o.selected = true; inp.appendChild(o); }
    } else {
      inp = document.createElement("input");
      inp.type = isSecret ? "password" : (scType === "integer" || scType === "number" ? "number" : "text");
      if (!isSecret && eff[key] !== undefined) inp.value = typeof eff[key] === "string" ? eff[key] : JSON.stringify(eff[key]);
      if (isSecret) inp.placeholder = "Leave blank to keep unchanged";
    }
    ctrl.appendChild(inp);
    const layerSel = document.createElement("select");
    const optLocal = document.createElement("option"); optLocal.value = "local"; optLocal.textContent = "Local";
    if (!isSecret) { const optProj = document.createElement("option"); optProj.value = "project"; optProj.textContent = "Project"; layerSel.appendChild(optProj); }
    layerSel.appendChild(optLocal);
    if (isSecret) layerSel.disabled = true;
    ctrl.appendChild(layerSel);
    const saveBtn = document.createElement("button"); saveBtn.textContent = "Save";
    saveBtn.addEventListener("click", () => {
      let val = inp.value;
      if (scType === "boolean") val = val === "true";
      else if (scType === "integer" || scType === "number") val = Number(val);
      else if (scType === "array" || scType === "object") {
        try { val = JSON.parse(val); } catch (e) { statusEl.textContent = "Invalid JSON for " + key + ": " + e.message; return; }
      }
      vscode.postMessage({ type: "save", key, value: val, local: isSecret || layerSel.value === "local", isSecret });
    });
    ctrl.appendChild(saveBtn);
    if (isSecret) {
      const clrBtn = document.createElement("button"); clrBtn.className = "sec"; clrBtn.textContent = "Clear Local Secret";
      clrBtn.addEventListener("click", () => vscode.postMessage({ type: "clearSecret", key }));
      ctrl.appendChild(clrBtn);
    }
    row.appendChild(ctrl);
    fieldsEl.appendChild(row);
  }
}
window.addEventListener("message", (ev) => {
  const m = ev.data || {};
  if (m.type === "state") { state = m.payload; render(); }
  else if (m.type === "status") { statusEl.textContent = m.text || ""; }
});
render();
</script>
</body>
</html>`;
}

export function createHeadlessRunnerFromRouter(opts: {
  resolvePy: () => { executable: string; launcherFlags: string[] };
  realYscbEntryPath: string;
  realHostDir: string;
  agentEnvPrefixes: readonly string[];
}): HeadlessRunner {
  return {
    run: (argv: string[], isSecret = false) => {
      const py = opts.resolvePy();
      return execHeadlessYscb({
        pythonExe: py.executable,
        launcherFlags: py.launcherFlags,
        realYscbEntryPath: opts.realYscbEntryPath,
        realHostDir: opts.realHostDir,
        argv,
        agentEnvPrefixes: opts.agentEnvPrefixes,
        isSecret,
      });
    },
  };
}
