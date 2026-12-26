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

function _schemaContainsSecretNode(
  node: unknown,
  rootSchema: JsonObject,
  depth: number,
  seenRefs: ReadonlySet<string>,
): boolean {
  if (!node || typeof node !== "object" || Array.isArray(node) || depth > 16) {
    return false;
  }
  const obj = node as Record<string, unknown>;
  if (obj.writeOnly === true || obj["x-yscb-secret"] === true) {
    return true;
  }
  if (typeof obj.$ref === "string") {
    const refStr = obj.$ref;
    if (!seenRefs.has(refStr)) {
      const m = /^#\/(?:\$defs|definitions)\/(.+)$/.exec(refStr);
      const defs = (rootSchema.$defs ?? rootSchema.definitions) as Record<string, unknown> | undefined;
      if (m && defs && typeof defs === "object" && Object.prototype.hasOwnProperty.call(defs, m[1])) {
        const nextSeen = new Set(seenRefs);
        nextSeen.add(refStr);
        if (_schemaContainsSecretNode(defs[m[1]], rootSchema, depth + 1, nextSeen)) {
          return true;
        }
      }
    }
  }
  for (const mapKey of ["properties", "patternProperties"] as const) {
    const sub = obj[mapKey];
    if (sub && typeof sub === "object" && !Array.isArray(sub)) {
      for (const child of Object.values(sub as Record<string, unknown>)) {
        if (_schemaContainsSecretNode(child, rootSchema, depth + 1, seenRefs)) return true;
      }
    }
  }
  for (const singleKey of ["additionalProperties", "items"] as const) {
    const sub = obj[singleKey];
    if (sub && typeof sub === "object") {
      if (Array.isArray(sub)) {
        for (const child of sub) {
          if (_schemaContainsSecretNode(child, rootSchema, depth + 1, seenRefs)) return true;
        }
      } else if (_schemaContainsSecretNode(sub, rootSchema, depth + 1, seenRefs)) {
        return true;
      }
    }
  }
  for (const combKey of ["anyOf", "oneOf", "allOf"] as const) {
    const list = obj[combKey];
    if (Array.isArray(list)) {
      for (const branch of list) {
        if (_schemaContainsSecretNode(branch, rootSchema, depth + 1, seenRefs)) return true;
      }
    }
  }
  return false;
}

export function schemaFieldContainsSecret(rootSchema: JsonObject | null | undefined, key: string): boolean {
  if (!rootSchema || typeof rootSchema !== "object") return false;
  const props = rootSchema.properties;
  if (!props || typeof props !== "object" || Array.isArray(props)) return false;
  if (!Object.prototype.hasOwnProperty.call(props, key)) return false;
  return _schemaContainsSecretNode((props as Record<string, unknown>)[key], rootSchema, 0, new Set());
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
  }

  if (opts.isSecret || opts.rpc.getState() === "ONLINE") {
    const reply = await opts.rpc.callTask(
      "core.config.set",
      {
        module: opts.modId,
        key: opts.key,
        value: JSON.stringify(opts.typedValue),
        local: opts.isSecret || opts.local,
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
*{box-sizing:border-box;}
body{font-family:var(--vscode-font-family);font-size:var(--vscode-font-size,13px);color:var(--vscode-foreground);background:var(--vscode-editor-background);margin:0;padding:0 20px 32px;max-width:860px;}
.topbar{position:sticky;top:0;z-index:10;background:var(--vscode-editor-background);padding:16px 0 10px;border-bottom:1px solid var(--vscode-panel-border);}
.title-row{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:10px;}
.title-left{display:flex;align-items:center;gap:10px;}
.title-left h2{margin:0;font-size:16px;font-weight:600;letter-spacing:-0.01em;}
.pill{display:inline-flex;align-items:center;padding:2px 8px;border-radius:10px;font-size:11px;font-weight:500;background:var(--vscode-badge-background);color:var(--vscode-badge-foreground);}
.pill.ok{background:rgba(46,160,67,0.18);color:var(--vscode-testing-iconPassed,#3fb950);}
.pill.local{background:rgba(56,139,253,0.18);color:var(--vscode-textLink-foreground,#58a6ff);}
.pill.secret{background:rgba(210,153,34,0.2);color:var(--vscode-list-warningForeground,#d29922);}
.nav-row{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;}
.tabs{display:flex;gap:4px;}
.tab{background:transparent;color:var(--vscode-descriptionForeground);border:none;border-bottom:2px solid transparent;padding:6px 12px;cursor:pointer;font-size:12px;font-weight:500;}
.tab:hover{color:var(--vscode-foreground);}
.tab.active{color:var(--vscode-foreground);border-bottom-color:var(--vscode-focusBorder);}
.search{background:var(--vscode-input-background);color:var(--vscode-input-foreground);border:1px solid var(--vscode-input-border,transparent);border-radius:3px;padding:5px 10px;min-width:220px;font-size:12px;outline:none;}
.search:focus{border-color:var(--vscode-focusBorder);}
#status{min-height:18px;margin:8px 0 4px;font-size:12px;color:var(--vscode-descriptionForeground);}
#status.err{color:var(--vscode-errorForeground,#f85149);}
.row{padding:12px 14px;margin:2px 0;border-left:2px solid transparent;border-radius:3px;transition:background .1s ease;}
.row:hover{background:var(--vscode-list-hoverBackground,rgba(255,255,255,0.03));}
.row.overridden{border-left-color:var(--vscode-settings-modifiedItemIndicator,var(--vscode-focusBorder));}
.row-head{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:4px;}
.key-wrap{display:flex;align-items:center;gap:8px;flex-wrap:wrap;}
.key-name{font-weight:600;font-family:var(--vscode-editor-font-family,monospace);font-size:13px;}
.type-tag{font-size:10px;padding:1px 6px;border-radius:3px;background:var(--vscode-textBlockQuote-background,rgba(127,127,127,0.15));color:var(--vscode-descriptionForeground);font-family:var(--vscode-editor-font-family,monospace);}
.desc{font-size:12px;color:var(--vscode-descriptionForeground);margin:2px 0 8px;line-height:1.45;}
.provenance{font-size:11px;color:var(--vscode-descriptionForeground);margin-top:6px;opacity:0.85;}
.ctrl{display:flex;gap:8px;align-items:center;flex-wrap:wrap;}
.actions{display:flex;gap:6px;align-items:center;}
input[type=text],input[type=number],input[type=password],select,textarea{background:var(--vscode-input-background);color:var(--vscode-input-foreground);border:1px solid var(--vscode-input-border,rgba(128,128,128,0.3));border-radius:3px;padding:5px 8px;font-size:12px;outline:none;}
input:focus,select:focus,textarea:focus{border-color:var(--vscode-focusBorder);}
input[type=text],input[type=password]{min-width:280px;flex:1;max-width:460px;}
input[type=number]{width:140px;}
textarea{width:100%;max-width:540px;min-height:66px;font-family:var(--vscode-editor-font-family,monospace);resize:vertical;}
button{background:var(--vscode-button-background);color:var(--vscode-button-foreground);border:none;border-radius:3px;padding:5px 11px;font-size:12px;cursor:pointer;}
button:hover{background:var(--vscode-button-hoverBackground);}
button.sec{background:var(--vscode-button-secondaryBackground);color:var(--vscode-button-secondaryForeground);}
button.sec:hover{background:var(--vscode-button-secondaryHoverBackground);}
button.ghost{background:transparent;color:var(--vscode-descriptionForeground);padding:4px 8px;}
button.ghost:hover{color:var(--vscode-foreground);background:var(--vscode-toolbar-hoverBackground,rgba(128,128,128,0.15));}
button:disabled{opacity:0.45;cursor:default;}
.switch{display:inline-flex;align-items:center;gap:8px;cursor:pointer;user-select:none;font-size:12px;}
.switch input{appearance:none;width:32px;height:18px;border-radius:9px;background:rgba(128,128,128,0.4);position:relative;cursor:pointer;margin:0;transition:background .15s;}
.switch input::after{content:"";position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:#fff;transition:transform .15s;}
.switch input:checked{background:var(--vscode-button-background,#0078d4);}
.switch input:checked::after{transform:translateX(14px);}
.chips-wrap{display:flex;flex-direction:column;gap:6px;width:100%;max-width:540px;}
.chips{display:flex;flex-wrap:wrap;gap:6px;}
.chip{display:inline-flex;align-items:center;gap:5px;padding:2px 8px;border-radius:12px;font-size:12px;font-family:var(--vscode-editor-font-family,monospace);background:var(--vscode-badge-background);color:var(--vscode-badge-foreground);}
.chip button{background:transparent;color:inherit;padding:0 2px;font-size:13px;line-height:1;opacity:0.75;}
.chip button:hover{opacity:1;background:transparent;}
.chip-add{display:flex;gap:6px;align-items:center;}
.chip-add input{min-width:180px;max-width:260px;}
.empty{padding:24px 12px;color:var(--vscode-descriptionForeground);font-size:12px;text-align:center;}
</style>
</head>
<body>
<div class="topbar">
  <div class="title-row">
    <div class="title-left">
      <h2>${safeTitle}</h2>
      <span id="modePill" class="pill"></span>
    </div>
    <button id="loadLocal" class="sec">Load Local Layer</button>
  </div>
  <div class="nav-row">
    <div class="tabs">
      <button id="tabProject" class="tab active" type="button">Project</button>
      <button id="tabLocal" class="tab" type="button">Local Overrides</button>
    </div>
    <input id="searchBox" class="search" type="search" placeholder="Filter settings..." />
  </div>
</div>
<div id="status"></div>
<div id="fields"></div>
<script nonce="${nonce}">
const vscode = acquireVsCodeApi();
let state = ${safeJson};
let activeScope = "project";
let filterText = "";
const statusEl = document.getElementById("status");
const fieldsEl = document.getElementById("fields");
const modePill = document.getElementById("modePill");
const loadLocalBtn = document.getElementById("loadLocal");
const tabProject = document.getElementById("tabProject");
const tabLocal = document.getElementById("tabLocal");
const searchBox = document.getElementById("searchBox");

function setStatus(msg, isErr = false) {
  statusEl.textContent = msg || "";
  statusEl.className = isErr ? "err" : "";
}
loadLocalBtn.addEventListener("click", () => {
  setStatus("Loading local layer (--cold)...");
  vscode.postMessage({ type: "loadLocal" });
});
tabProject.addEventListener("click", () => { activeScope = "project"; render(); });
tabLocal.addEventListener("click", () => { activeScope = "local"; render(); });
searchBox.addEventListener("input", () => { filterText = (searchBox.value || "").trim().toLowerCase(); render(); });

function resolveSchema(sc, rootSchema, depth) {
  let cur = sc;
  let hops = depth || 0;
  const defs = (rootSchema && (rootSchema.$defs || rootSchema.definitions)) || {};
  while (cur && typeof cur.$ref === "string" && hops < 8) {
    const m = /^#\/(?:\$defs|definitions)\/(.+)$/.exec(cur.$ref);
    if (!m || !Object.prototype.hasOwnProperty.call(defs, m[1])) break;
    cur = Object.assign({}, defs[m[1]], cur, { $ref: undefined });
    hops += 1;
  }
  return cur || {};
}
function unwrapNullableSchema(sc, rootSchema) {
  const branches = Array.isArray(sc && sc.anyOf) ? sc.anyOf : (Array.isArray(sc && sc.oneOf) ? sc.oneOf : null);
  if (!branches) return { sc, nullable: false };
  let hasNull = false;
  const nonNull = [];
  for (const b of branches) {
    const rb = resolveSchema(b, rootSchema, 0);
    if (rb && rb.type === "null") hasNull = true;
    else nonNull.push(rb);
  }
  if (hasNull && nonNull.length === 1) {
    const merged = Object.assign({}, nonNull[0], {
      description: sc.description !== undefined ? sc.description : nonNull[0].description,
      default: sc.default !== undefined ? sc.default : nonNull[0].default,
      writeOnly: sc.writeOnly === true || nonNull[0].writeOnly === true,
      "x-yscb-secret": sc["x-yscb-secret"] === true || nonNull[0]["x-yscb-secret"] === true,
    });
    return { sc: merged, nullable: true };
  }
  return { sc, nullable: hasNull };
}
function isDirectSecret(sc, rootSchema, depth, seen) {
  if (!sc || typeof sc !== "object" || depth > 16) return false;
  if (sc.writeOnly === true || sc["x-yscb-secret"] === true) return true;
  const defs = (rootSchema && (rootSchema.$defs || rootSchema.definitions)) || {};
  if (typeof sc.$ref === "string" && !seen[sc.$ref]) {
    const m = /^#\/(?:\$defs|definitions)\/(.+)$/.exec(sc.$ref);
    if (m && Object.prototype.hasOwnProperty.call(defs, m[1])) {
      const next = Object.assign({}, seen, { [sc.$ref]: true });
      if (isDirectSecret(defs[m[1]], rootSchema, depth + 1, next)) return true;
    }
  }
  for (const k of ["anyOf", "oneOf", "allOf"]) {
    if (Array.isArray(sc[k])) {
      for (const b of sc[k]) { if (isDirectSecret(b, rootSchema, depth + 1, seen)) return true; }
    }
  }
  return false;
}
function schemaContainsSecret(sc, rootSchema, depth, seen) {
  if (!sc || typeof sc !== "object" || depth > 16) return false;
  if (sc.writeOnly === true || sc["x-yscb-secret"] === true) return true;
  const defs = (rootSchema && (rootSchema.$defs || rootSchema.definitions)) || {};
  if (typeof sc.$ref === "string" && !seen[sc.$ref]) {
    const m = /^#\/(?:\$defs|definitions)\/(.+)$/.exec(sc.$ref);
    if (m && Object.prototype.hasOwnProperty.call(defs, m[1])) {
      const next = Object.assign({}, seen, { [sc.$ref]: true });
      if (schemaContainsSecret(defs[m[1]], rootSchema, depth + 1, next)) return true;
    }
  }
  for (const mk of ["properties", "patternProperties"]) {
    if (sc[mk] && typeof sc[mk] === "object") {
      for (const ch of Object.values(sc[mk])) { if (schemaContainsSecret(ch, rootSchema, depth + 1, seen)) return true; }
    }
  }
  for (const sk of ["additionalProperties", "items"]) {
    const sub = sc[sk];
    if (Array.isArray(sub)) {
      for (const ch of sub) { if (schemaContainsSecret(ch, rootSchema, depth + 1, seen)) return true; }
    } else if (sub && typeof sub === "object" && schemaContainsSecret(sub, rootSchema, depth + 1, seen)) {
      return true;
    }
  }
  for (const ck of ["anyOf", "oneOf", "allOf"]) {
    if (Array.isArray(sc[ck])) {
      for (const b of sc[ck]) { if (schemaContainsSecret(b, rootSchema, depth + 1, seen)) return true; }
    }
  }
  return false;
}
function inferType(sc, val) {
  if (sc && typeof sc.type === "string") return sc.type;
  if (sc && sc.properties && typeof sc.properties === "object") return "object";
  const sample = val !== undefined ? val : (sc ? sc.default : undefined);
  if (Array.isArray(sample)) return "array";
  if (typeof sample === "boolean") return "boolean";
  if (typeof sample === "number") return Number.isInteger(sample) ? "integer" : "number";
  if (sample && typeof sample === "object") return "object";
  return "string";
}
function isStringArray(sc, val) {
  if (sc && sc.type === "array" && sc.items && sc.items.type === "string") return true;
  return Array.isArray(val) && val.every((x) => typeof x === "string");
}

function render() {
  const mode = state.mode || "offline";
  modePill.textContent = mode === "online" ? "Online" : mode === "cold_local" ? "Offline + Local" : "Offline (Project only)";
  modePill.className = "pill" + (mode === "online" ? " ok" : "");
  loadLocalBtn.style.display = mode === "offline" ? "" : "none";

  const data = state.data || {};
  const schemaProps = (data.schema && data.schema.properties) || {};
  const eff = data.effective || {};
  const projLayer = data.project_layer || {};
  const localLayer = data.local_layer || {};
  const secrets = new Set(data.configured_local_secrets || []);
  const localOverrideCount = Object.keys(localLayer).length + secrets.size;

  tabProject.className = "tab" + (activeScope === "project" ? " active" : "");
  tabLocal.className = "tab" + (activeScope === "local" ? " active" : "");
  tabLocal.textContent = localOverrideCount > 0 ? "Local (" + localOverrideCount + ")" : "Local";

  const keys = Object.keys(schemaProps).length > 0 ? Object.keys(schemaProps) : Object.keys(eff).sort();
  fieldsEl.innerHTML = "";
  let rendered = 0;

  for (const key of keys) {
    const rawSc = resolveSchema(schemaProps[key] || {}, data.schema, 0);
    const unwrapped = unwrapNullableSchema(rawSc, data.schema);
    const sc = unwrapped.sc;
    const isNullable = unwrapped.nullable;
    const directSecret = isDirectSecret(rawSc, data.schema, 0, {});
    const containsNestedSecret = !directSecret && schemaContainsSecret(rawSc, data.schema, 0, {});
    const isSecret = directSecret || containsNestedSecret;
    const desc = typeof sc.description === "string" ? sc.description : "";
    if (filterText && !key.toLowerCase().includes(filterText) && !desc.toLowerCase().includes(filterText)) continue;
    rendered += 1;

    const hasProj = Object.prototype.hasOwnProperty.call(projLayer, key);
    const hasLocal = Object.prototype.hasOwnProperty.call(localLayer, key) || (isSecret && secrets.has(key));
    const hasEff = Object.prototype.hasOwnProperty.call(eff, key);
    const rawVal = activeScope === "local" && Object.prototype.hasOwnProperty.call(localLayer, key)
      ? localLayer[key]
      : (hasProj && activeScope === "project" ? projLayer[key] : (hasEff ? eff[key] : undefined));
    const currentVal = rawVal !== undefined ? rawVal : sc.default;
    const scType = inferType(sc, currentVal);

    const row = document.createElement("div");
    row.className = "row" + (hasLocal ? " overridden" : "");
    const head = document.createElement("div"); head.className = "row-head";
    const keyWrap = document.createElement("div"); keyWrap.className = "key-wrap";
    const nameEl = document.createElement("span"); nameEl.className = "key-name"; nameEl.textContent = key;
    const typeEl = document.createElement("span"); typeEl.className = "type-tag"; typeEl.textContent = directSecret ? "secret" : (isNullable ? scType + " | null" : scType);
    keyWrap.append(nameEl, typeEl);
    if (directSecret) {
      const sp = document.createElement("span"); sp.className = "pill secret"; sp.textContent = secrets.has(key) ? "Local Secret: Set" : "Not Set";
      keyWrap.appendChild(sp);
    } else if (containsNestedSecret) {
      const sp = document.createElement("span"); sp.className = "pill secret"; sp.textContent = "Contains Secret (Local RPC)";
      keyWrap.appendChild(sp);
    } else if (hasLocal) {
      const lp = document.createElement("span"); lp.className = "pill local"; lp.textContent = "Local Override";
      keyWrap.appendChild(lp);
    }
    const actions = document.createElement("div"); actions.className = "actions";
    const saveBtn = document.createElement("button");
    saveBtn.textContent = directSecret ? "Set Secret" : (containsNestedSecret ? "Save Local (RPC)" : (activeScope === "local" ? "Save Local" : "Save Project"));
    saveBtn.className = "sec";
    saveBtn.disabled = !directSecret;
    const markDirty = (dirty) => { saveBtn.disabled = !dirty; saveBtn.className = dirty ? "" : "sec"; };

    if (directSecret) {
      const clrBtn = document.createElement("button"); clrBtn.className = "ghost"; clrBtn.textContent = "Clear";
      clrBtn.disabled = !secrets.has(key);
      clrBtn.addEventListener("click", () => vscode.postMessage({ type: "clearSecret", key }));
      actions.appendChild(clrBtn);
    } else if (hasLocal) {
      const rstBtn = document.createElement("button"); rstBtn.className = "ghost"; rstBtn.textContent = "Reset Local";
      rstBtn.addEventListener("click", () => vscode.postMessage({ type: "unsetLocal", key }));
      actions.appendChild(rstBtn);
    }
    actions.appendChild(saveBtn);
    head.append(keyWrap, actions);
    row.appendChild(head);

    if (desc) { const d = document.createElement("div"); d.className = "desc"; d.textContent = desc; row.appendChild(d); }

    const ctrl = document.createElement("div"); ctrl.className = "ctrl";
    let getValue;
    if (directSecret) {
      const inp = document.createElement("input"); inp.type = "password"; inp.placeholder = "Enter new secret (stored via 127.0.0.1 RPC)";
      inp.addEventListener("input", () => markDirty(inp.value.length > 0));
      ctrl.appendChild(inp);
      getValue = () => inp.value;
    } else if (scType === "boolean") {
      const wrap = document.createElement("label"); wrap.className = "switch";
      const chk = document.createElement("input"); chk.type = "checkbox"; chk.checked = Boolean(currentVal);
      const txt = document.createElement("span"); txt.textContent = chk.checked ? "Enabled" : "Disabled";
      chk.addEventListener("change", () => { txt.textContent = chk.checked ? "Enabled" : "Disabled"; markDirty(chk.checked !== Boolean(currentVal)); });
      wrap.append(chk, txt); ctrl.appendChild(wrap);
      getValue = () => chk.checked;
    } else if (Array.isArray(sc.enum) && sc.enum.length > 0) {
      const sel = document.createElement("select");
      for (const opt of sc.enum) { const o = document.createElement("option"); o.value = String(opt); o.textContent = String(opt); if (currentVal === opt) o.selected = true; sel.appendChild(o); }
      const readSelected = () => (sel.selectedIndex >= 0 && sel.selectedIndex < sc.enum.length ? sc.enum[sel.selectedIndex] : sel.value);
      sel.addEventListener("change", () => markDirty(readSelected() !== currentVal));
      ctrl.appendChild(sel);
      getValue = readSelected;
    } else if (scType === "array" && isStringArray(sc, currentVal)) {
      const arr = Array.isArray(currentVal) ? currentVal.slice() : [];
      const wrap = document.createElement("div"); wrap.className = "chips-wrap";
      const list = document.createElement("div"); list.className = "chips";
      const redraw = () => {
        list.innerHTML = "";
        arr.forEach((item, idx) => {
          const ch = document.createElement("span"); ch.className = "chip";
          const lb = document.createElement("span"); lb.textContent = item;
          const rm = document.createElement("button"); rm.type = "button"; rm.textContent = "×";
          rm.addEventListener("click", () => { arr.splice(idx, 1); redraw(); markDirty(true); });
          ch.append(lb, rm); list.appendChild(ch);
        });
      };
      const addRow = document.createElement("div"); addRow.className = "chip-add";
      const addInp = document.createElement("input"); addInp.type = "text"; addInp.placeholder = "Add item...";
      const addBtn = document.createElement("button"); addBtn.type = "button"; addBtn.className = "sec"; addBtn.textContent = "+ Add";
      const doAdd = () => { const v = addInp.value.trim(); if (!v) return; arr.push(v); addInp.value = ""; redraw(); markDirty(true); };
      addBtn.addEventListener("click", doAdd);
      addInp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); doAdd(); } });
      addRow.append(addInp, addBtn); wrap.append(list, addRow); ctrl.appendChild(wrap); redraw();
      getValue = () => arr.slice();
    } else if (scType === "array" || scType === "object") {
      const ta = document.createElement("textarea");
      ta.value = currentVal !== undefined ? JSON.stringify(currentVal, null, 2) : (scType === "array" ? "[]" : "{}");
      ta.addEventListener("input", () => markDirty(true));
      ctrl.appendChild(ta);
      getValue = () => {
        const raw = ta.value.trim();
        if (isNullable && raw === "") return null;
        return JSON.parse(raw);
      };
    } else {
      const inp = document.createElement("input");
      inp.type = (scType === "integer" || scType === "number") ? "number" : "text";
      if (currentVal !== undefined && currentVal !== null) inp.value = String(currentVal);
      if (isNullable) inp.placeholder = "null (leave empty)";
      inp.addEventListener("input", () => markDirty(true));
      ctrl.appendChild(inp);
      getValue = () => {
        if (scType === "integer" || scType === "number") {
          const raw = inp.value.trim();
          if (raw === "") {
            if (isNullable) return null;
            throw new Error("Value cannot be empty");
          }
          const num = Number(raw);
          if (!Number.isFinite(num)) throw new Error("Invalid number");
          if (scType === "integer" && !Number.isInteger(num)) throw new Error("Must be an integer");
          return num;
        }
        if (isNullable && inp.value === "") return null;
        return inp.value;
      };
    }

    saveBtn.addEventListener("click", () => {
      let val;
      try { val = getValue(); } catch (e) { setStatus("Invalid value for " + key + ": " + e.message, true); return; }
      setStatus("Saving " + key + "...");
      vscode.postMessage({ type: "save", key, value: val, local: isSecret || activeScope === "local", isSecret });
    });
    row.appendChild(ctrl);

    if (!isSecret && (hasProj || hasLocal)) {
      const pv = document.createElement("div"); pv.className = "provenance";
      const parts = ["Effective: " + JSON.stringify(eff[key])];
      if (hasProj) parts.push("Project: " + JSON.stringify(projLayer[key]));
      if (hasLocal) parts.push("Local: " + JSON.stringify(localLayer[key]));
      pv.textContent = parts.join(" · ");
      row.appendChild(pv);
    }
    fieldsEl.appendChild(row);
  }
  if (rendered === 0) {
    const empty = document.createElement("div"); empty.className = "empty";
    empty.textContent = filterText ? "No settings matching '" + filterText + "'." : "No configurable fields exposed for this module.";
    fieldsEl.appendChild(empty);
  }
}
window.addEventListener("message", (ev) => {
  const m = ev.data || {};
  if (m.type === "state") { state = m.payload; setStatus(""); render(); }
  else if (m.type === "status") { setStatus(m.text || "", String(m.text || "").startsWith("Error:")); }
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
