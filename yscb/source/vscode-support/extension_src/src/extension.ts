import * as childProcess from "node:child_process";
import * as crypto from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import { StringDecoder } from "node:string_decoder";
import * as vscode from "vscode";
import {
  ContributedViewRuntimeSpec,
  DaemonLogShortcuts,
  DaemonStatusSnapshot,
  JsonObject,
  LocalViewCommand,
  StatusBarBadgeResponse,
  ViewActionSpec,
  ViewNode,
  ViewNodeCommand,
  ViewTreeResponse,
  WorkspaceDiagnosticsResponse,
  WorkspaceManifest,
} from "./types";
import { extractRpcRawValue, RpcConnectionFsm } from "./rpcClient";
import {
  buildCliArgvFromTask,
  buildSanitizedBaseEnv,
  buildSanitizedHumanPtyEnvDelta,
  PythonExecutableResolver,
  resolveCacheWatchTarget,
  resolveSandboxedUri,
  SandboxContext,
  TaskCliIndexCache,
} from "./safetyRouter";
import {
  ActivityRecord,
  ConsolePidTracker,
  formatActivityRecord,
  PerfLogTailer,
  tokenizeConsoleCommand,
} from "./activityConsole";
import {
  extractJsonObjectField,
  findLatestLogUri,
  mergePerfTimings,
  PerfLogCache,
  PerfTimingRow,
  readOfflineJsonFile,
  readOfflineSnapshotUri,
  statOfflineSnapshotKey,
} from "./offlineStore";
import {
  buildDaemonStatusBarState,
  buildGitChangedSectionNode,
  buildNodeContextValue,
  buildWebviewContextAttrs,
  computeNextHiddenModules,
  computeUnackedDaemonErrors,
  DaemonErrorAckState,
  DaemonRefreshTracker,
  formatDaemonErrorsForClipboard,
  GitChangedFileItem,
  insertGitChangedSection,
  isProtectedBuiltinModule,
  isWatchPathExcluded,
  RefreshCoordinator,
  resolveNodeResource,
  sanitizeViewTree,
} from "./viewCoordinator";
import {
  buildContribDashboardHtml,
  buildDaemonDashboardHtml,
  buildDaemonDashboardPayload,
  buildDaemonProfilingHtml,
  DaemonDashboardPayload,
  flattenDashboardNodeIndex,
} from "./dashboardWebview";
import {
  buildConfigWebviewHtml,
  clearLocalSecretField,
  createHeadlessRunnerFromRouter,
  generateCspNonce,
  loadModuleConfigForGui,
  saveConfigField,
  schemaFieldContainsSecret,
} from "./configWebview";

class YscbTreeProvider implements vscode.TreeDataProvider<ViewNode> {
  private readonly emitter = new vscode.EventEmitter<ViewNode | undefined | void>();
  readonly onDidChangeTreeData = this.emitter.event;
  private nodes: ViewNode[] = [];

  constructor(private readonly allowedActionIds: ReadonlySet<string> = new Set()) {}

  setNodes(next: ViewNode[]): void {
    this.nodes = next;
    this.emitter.fire();
  }

  getTreeItem(el: ViewNode): vscode.TreeItem {
    const hasChildren = Array.isArray(el.children) && el.children.length > 0;
    const state = hasChildren
      ? el.expanded
        ? vscode.TreeItemCollapsibleState.Expanded
        : vscode.TreeItemCollapsibleState.Collapsed
      : vscode.TreeItemCollapsibleState.None;
    const item = new vscode.TreeItem(el.label, state);
    item.id = el.id;
    item.description = el.description;
    item.tooltip = el.tooltip || el.description || el.label;
    if (el.icon) {
      const colorMap: Record<string, string> = {
        green: "testing.iconPassed",
        yellow: "list.warningForeground",
        red: "testing.iconFailed",
        blue: "textLink.foreground",
        muted: "disabledForeground",
      };
      const colorId = el.icon_color ? colorMap[el.icon_color] : undefined;
      item.iconPath = colorId
        ? new vscode.ThemeIcon(el.icon, new vscode.ThemeColor(colorId))
        : new vscode.ThemeIcon(el.icon);
    }
    if (el.command) {
      item.command = {
        command: "yscb._dispatchNodeCommand",
        title: el.label,
        arguments: [el.command],
      };
    }
    const ctxVal = buildNodeContextValue(el, this.allowedActionIds);
    if (ctxVal) {
      item.contextValue = ctxVal;
    }
    return item;
  }

  getChildren(element?: ViewNode): ViewNode[] {
    return element ? element.children ?? [] : this.nodes;
  }

  dispose(): void {
    this.emitter.dispose();
  }
}

function sha256File(filePath: string): string | null {
  try {
    return crypto.createHash("sha256").update(fs.readFileSync(filePath)).digest("hex");
  } catch {
    return null;
  }
}

export function activate(context: vscode.ExtensionContext): void {
  const output = vscode.window.createOutputChannel("YS-Codebase");
  context.subscriptions.push(output);

  const extRoot = context.extensionPath;
  const wsManifestPath = path.join(extRoot, "yscb-workspace.json");
  const wsManifest = readOfflineJsonFile<WorkspaceManifest>(wsManifestPath);
  const wsFolder = vscode.workspace.workspaceFolders?.[0];
  if (!wsManifest || !wsFolder) {
    output.appendLine("[yscb] Missing yscb-workspace.json or workspace folder; standing by.");
    return;
  }

  // Non-blocking hash drift check against both startup-loaded hashes and manifest hashes
  const loadedPkgSha = sha256File(path.join(extRoot, "package.json"));
  const loadedDistSha = sha256File(path.join(extRoot, "dist", "extension.js"));
  let lastNotifiedDriftKey = "";
  const checkHashDrift = (preloadedFresh?: WorkspaceManifest | null): void => {
    const fresh = preloadedFresh !== undefined ? preloadedFresh : readOfflineJsonFile<WorkspaceManifest>(wsManifestPath);
    if (!fresh) return;
    const pkgSha = sha256File(path.join(extRoot, "package.json"));
    const distSha = sha256File(path.join(extRoot, "dist", "extension.js"));
    const runtimeDrifted =
      (loadedPkgSha !== null && pkgSha !== null && pkgSha !== loadedPkgSha) ||
      (loadedDistSha !== null && distSha !== null && distSha !== loadedDistSha);
    const manifestDrifted =
      (pkgSha !== null && pkgSha !== fresh.package_json_sha256) ||
      (distSha !== null && distSha !== fresh.extension_bundle_sha256);
    if (runtimeDrifted || manifestDrifted) {
      const driftKey = `${pkgSha ?? ""}:${distSha ?? ""}:${fresh.package_json_sha256}:${fresh.extension_bundle_sha256}`;
      if (driftKey === lastNotifiedDriftKey) return;
      lastNotifiedDriftKey = driftKey;
      output.appendLine("[yscb] Extension manifest or bundle updated on disk; reload window recommended.");
      void vscode.window
        .showInformationMessage("YSCB workspace extension updated. Reload window to apply.", "Reload Window")
        .then((choice) => {
          if (choice === "Reload Window") {
            void vscode.commands.executeCommand("workbench.action.reloadWindow");
          }
        });
    }
  };
  checkHashDrift();

  const realProjectRoot = fs.realpathSync.native(wsFolder.uri.fsPath);
  const realHostDir = fs.realpathSync.native(path.resolve(realProjectRoot, wsManifest.host_dir_rel));
  const realYscbRoot = fs.realpathSync.native(path.resolve(realProjectRoot, wsManifest.yscb_root_rel));
  const realYscbEntryPath = path.resolve(realProjectRoot, wsManifest.yscb_entry_rel);
  const daemonJsonPath = path.join(realYscbRoot, ".cache", "daemon", "daemon.json");
  const sandboxCtx: SandboxContext = {
    realProjectRoot,
    realHostDir,
    realYscbRoot,
    uriMounts: wsManifest.uri_mounts ?? { project: "." },
  };

  const pyResolver = new PythonExecutableResolver();
  const resolvePy = () => {
    const defInterp = vscode.workspace.getConfiguration("python").get<string>("defaultInterpreterPath") ?? "";
    return pyResolver.resolve(realHostDir, wsManifest.python_executable_hint, defInterp);
  };
  const headless = createHeadlessRunnerFromRouter({
    resolvePy,
    realYscbEntryPath,
    realHostDir,
    agentEnvPrefixes: wsManifest.agent_env_prefixes ?? [],
  });
  const rpc = new RpcConnectionFsm(daemonJsonPath, realYscbRoot, realHostDir, (m) => output.appendLine(`[rpc] ${m}`));
  context.subscriptions.push({ dispose: () => rpc.dispose() });

  const coordinator = new RefreshCoordinator();
  context.subscriptions.push({ dispose: () => coordinator.dispose() });
  const refreshTracker = new DaemonRefreshTracker();
  const dashboardNodeIndexes = new Map<string, Map<string, ViewNode>>();
  const resolveCommandNode = (arg: unknown): ViewNode | undefined => {
    if (!arg || typeof arg !== "object") return undefined;
    const rec = arg as Record<string, unknown>;
    if (typeof rec.yscbViewId === "string" && typeof rec.yscbNodeId === "string") {
      return dashboardNodeIndexes.get(rec.yscbViewId)?.get(rec.yscbNodeId);
    }
    if (typeof rec.id === "string" && typeof rec.label === "string") {
      return arg as ViewNode;
    }
    return undefined;
  };

  let daemonWebviewView: vscode.WebviewView | null = null;
  let daemonWebviewReady = false;
  let daemonHovered = false;
  let daemonHoverTimer: NodeJS.Timeout | null = null;
  const setDaemonHoverContext = (active: boolean): void => {
    if (daemonHoverTimer) {
      clearTimeout(daemonHoverTimer);
      daemonHoverTimer = null;
    }
    if (daemonHovered === active) return;
    daemonHovered = active;
    void vscode.commands.executeCommand("setContext", "yscb.daemonHover", active);
  };
  context.subscriptions.push({ dispose: () => setDaemonHoverContext(false) });
  void vscode.commands.executeCommand("setContext", "yscb.daemonHover", false);
  let daemonProfilingView: vscode.WebviewView | null = null;
  let daemonProfilingReady = false;
  let latestDaemonPayload: DaemonDashboardPayload | null = null;
  let lastPostedDaemonJson = "";
  let lastPostedProfilingJson = "";
  const postDaemonPayload = (force = false): void => {
    if (!latestDaemonPayload) return;
    if (daemonWebviewView && daemonWebviewReady) {
      const p = latestDaemonPayload;
      const runtimeKey = JSON.stringify([
        p.online,
        p.pidPort,
        p.uptimeValue,
        p.badgeText,
        p.badgeTone,
        p.memorySub,
        p.memoryValue,
        p.healthSub,
        p.healthTone,
        p.healthValue,
        p.unackedErrorCount,
        p.errorEntries,
        p.tasksValue,
        p.inFlightTask,
        p.inFlightCount,
        p.inFlightTooltip,
      ]);
      if (force || runtimeKey !== lastPostedDaemonJson) {
        lastPostedDaemonJson = runtimeKey;
        void daemonWebviewView.webview.postMessage({ type: "daemonState", payload: latestDaemonPayload });
      }
    }
    if (daemonProfilingView && daemonProfilingReady) {
      const p = latestDaemonPayload;
      const profilingKey = JSON.stringify([
        p.online,
        p.alerts,
        p.workers,
        p.schedules,
        p.perfRows,
        p.logs,
        p.uriSpaces,
      ]);
      if (force || profilingKey !== lastPostedProfilingJson) {
        lastPostedProfilingJson = profilingKey;
        void daemonProfilingView.webview.postMessage({ type: "daemonState", payload: latestDaemonPayload });
      }
    }
  };
  let dispatchCommandRef: (cmd: ViewNodeCommand) => Promise<void> = async () => {};
  let syncDaemonTitleRef = (): void => {};
  let copyDaemonErrorsRef: () => Promise<void> = async () => {};
  let dismissDaemonErrorsRef: () => Promise<void> = async () => {};
  const daemonWebviewProvider: vscode.WebviewViewProvider = {
    resolveWebviewView(webviewView: vscode.WebviewView): void {
      daemonWebviewView = webviewView;
      daemonWebviewReady = false;
      webviewView.webview.options = { enableScripts: true };
      webviewView.webview.html = buildDaemonDashboardHtml(generateCspNonce());
      webviewView.webview.onDidReceiveMessage((msg: Record<string, unknown>) => {
        if (msg?.type === "ready") {
          daemonWebviewReady = true;
          postDaemonPayload(true);
        } else if (msg?.type === "copyDaemonErrors") {
          void copyDaemonErrorsRef();
        } else if (msg?.type === "dismissDaemonErrors") {
          void dismissDaemonErrorsRef();
        } else if (msg?.type === "hover") {
          if (msg.active === true) {
            setDaemonHoverContext(true);
          } else {
            if (daemonHoverTimer) clearTimeout(daemonHoverTimer);
            const delayMs = msg.towardHeader === true ? 2500 : 150;
            daemonHoverTimer = setTimeout(() => {
              daemonHoverTimer = null;
              setDaemonHoverContext(false);
            }, delayMs);
          }
        }
      });
      webviewView.onDidChangeVisibility(() => {
        syncDaemonTitleRef();
        if (webviewView.visible) {
          coordinator.triggerNow("builtin:daemon");
        } else {
          setDaemonHoverContext(false);
        }
      });
      webviewView.onDidDispose(() => {
        setDaemonHoverContext(false);
        if (daemonWebviewView === webviewView) {
          daemonWebviewView = null;
          daemonWebviewReady = false;
        }
      });
      syncDaemonTitleRef();
    },
  };
  const daemonProfilingProvider: vscode.WebviewViewProvider = {
    resolveWebviewView(webviewView: vscode.WebviewView): void {
      daemonProfilingView = webviewView;
      daemonProfilingReady = false;
      webviewView.webview.options = { enableScripts: true };
      webviewView.webview.html = buildDaemonProfilingHtml(generateCspNonce());
      webviewView.webview.onDidReceiveMessage(async (msg: Record<string, unknown>) => {
        if (msg?.type === "ready") {
          daemonProfilingReady = true;
          postDaemonPayload(true);
          coordinator.triggerNow("builtin:daemon");
        } else if (msg?.type === "openUri" && typeof msg.uri === "string") {
          await dispatchCommandRef({ kind: "open_file", target_uri: msg.uri });
        }
      });
      webviewView.onDidChangeVisibility(() => {
        if (webviewView.visible) {
          coordinator.triggerNow("builtin:daemon");
        }
      });
      webviewView.onDidDispose(() => {
        if (daemonProfilingView === webviewView) {
          daemonProfilingView = null;
          daemonProfilingReady = false;
        }
      });
    },
  };
  const modulesProvider = new YscbTreeProvider(new Set(["hide_module", "unhide_module"]));
  context.subscriptions.push(
    vscode.window.registerWebviewViewProvider("yscb.daemonRuntime", daemonWebviewProvider, {
      webviewOptions: { retainContextWhenHidden: false },
    }),
    vscode.window.registerWebviewViewProvider("yscb.daemonProfiling", daemonProfilingProvider, {
      webviewOptions: { retainContextWhenHidden: false },
    }),
    modulesProvider,
  );

  const modulesView = vscode.window.createTreeView("yscb.modulesConfig", { treeDataProvider: modulesProvider });
  const daemonStatusBar = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 100);
  daemonStatusBar.command = "workbench.view.extension.yscb-explorer";
  daemonStatusBar.show();
  context.subscriptions.push(modulesView, daemonStatusBar);

  let daemonBusyAction: "starting" | "stopping" | "reloading" | null = null;
  let hiddenModules = new Set<string>(Array.isArray(wsManifest.hidden_modules) ? wsManifest.hidden_modules : []);
  let lastPersistedHiddenModules = new Set<string>(hiddenModules);
  let hiddenSaveInFlight = 0;
  let hiddenSaveSeq = 0;
  let hiddenSaveChain: Promise<void> = Promise.resolve();
  const perfLogCache = new PerfLogCache(realYscbRoot);
  const taskCliCache = new TaskCliIndexCache(realYscbRoot);
  const contribViewHandles: Array<{
    owner: string;
    viewId: string;
    includeGitChanges: boolean;
    clearView: () => void;
    resetDedup: () => void;
  }> = [];
  const contribStatusHandles: Array<{ owner: string; providerId: string; item: vscode.StatusBarItem }> = [];
  const contribDiagHandles: Array<{ owner: string; providerId: string; col: vscode.DiagnosticCollection }> = [];
  let applyHiddenModules = (): void => {};

  let latestSnap: DaemonStatusSnapshot | null = null;
  const trackedTerminals = new Map<vscode.Terminal, string>();
  context.subscriptions.push(
    vscode.window.onDidCloseTerminal((closed) => {
      const title = trackedTerminals.get(closed);
      if (title === undefined) return;
      trackedTerminals.delete(closed);
      if (closed.exitStatus && closed.exitStatus.code && closed.exitStatus.code !== 0) {
        void vscode.window.showWarningMessage(`YSCB task '${title}' exited with code ${closed.exitStatus.code}.`);
      }
      coordinator.triggerNow("builtin:daemon");
    }),
  );
  const openInTerminal = (title: string, argv: string[]): void => {
    const py = resolvePy();
    const platKey = process.platform === "win32" ? "windows" : process.platform === "darwin" ? "osx" : "linux";
    const termCfg = vscode.workspace.getConfiguration("terminal.integrated").get<Record<string, unknown>>(`env.${platKey}`) ?? {};
    const term = vscode.window.createTerminal({
      name: `YSCB: ${title}`,
      shellPath: py.executable,
      shellArgs: [...py.launcherFlags, realYscbEntryPath, ...argv],
      cwd: realHostDir,
      env: buildSanitizedHumanPtyEnvDelta(process.env, termCfg, wsManifest.agent_env_prefixes ?? []),
    });
    trackedTerminals.set(term, title);
    term.show(false);
  };

  const openConfigGui = async (modId: string): Promise<void> => {
    const panel = vscode.window.createWebviewPanel(
      `yscbConfig.${modId}`,
      `YSCB Config: ${modId}`,
      vscode.ViewColumn.Active,
      { enableScripts: true, retainContextWhenHidden: false },
    );
    let panelDisposed = false;
    panel.onDidDispose(() => {
      panelDisposed = true;
    });
    const postToConfigPanel = (payload: unknown): void => {
      if (!panelDisposed) {
        void panel.webview.postMessage(payload);
      }
    };
    const nonce = generateCspNonce();
    let initial: Awaited<ReturnType<typeof loadModuleConfigForGui>>;
    try {
      initial = await loadModuleConfigForGui({
        modId,
        rpc,
        realProjectRoot,
        realYscbRoot,
        headless,
      });
    } catch (err: unknown) {
      if (!panelDisposed) {
        panel.dispose();
      }
      void vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
      return;
    }
    if (panelDisposed) {
      return;
    }
    let panelLoadedColdLocal = initial.mode === "cold_local";
    let latestSchema = initial.data.schema;
    const syncHiddenIfNeeded = (
      key: string,
      refreshed: Awaited<ReturnType<typeof loadModuleConfigForGui>>,
    ): void => {
      if (modId === "vscode-support" && key === "hidden_modules" && Array.isArray(refreshed.data.effective?.hidden_modules)) {
        hiddenModules = new Set(
          (refreshed.data.effective.hidden_modules as unknown[]).filter((x): x is string => typeof x === "string"),
        );
        lastPersistedHiddenModules = new Set(hiddenModules);
        applyHiddenModules();
      }
    };
    const refreshPanelState = async (loadLocalWhenOffline: boolean): Promise<Awaited<ReturnType<typeof loadModuleConfigForGui>>> => {
      const refreshed = await loadModuleConfigForGui({
        modId,
        rpc,
        realProjectRoot,
        realYscbRoot,
        loadLocalWhileSleeping: (panelLoadedColdLocal || loadLocalWhenOffline) && rpc.getState() !== "ONLINE",
        headless,
      });
      if (refreshed.mode === "cold_local") {
        panelLoadedColdLocal = true;
      }
      if (refreshed.data.schema) {
        latestSchema = refreshed.data.schema;
      }
      return refreshed;
    };
    panel.webview.html = buildConfigWebviewHtml(nonce, modId, initial);
    panel.webview.onDidReceiveMessage(async (msg: Record<string, unknown>) => {
      if (panelDisposed) return;
      try {
        if (msg.type === "loadLocal") {
          panelLoadedColdLocal = true;
          const loaded = await refreshPanelState(true);
          postToConfigPanel({ type: "state", payload: loaded });
        } else if (msg.type === "save" && typeof msg.key === "string") {
          const effectiveSecret = schemaFieldContainsSecret(latestSchema, msg.key) || Boolean(msg.isSecret);
          const effectiveLocal = effectiveSecret || Boolean(msg.local);
          await saveConfigField({
            modId,
            key: msg.key,
            typedValue: msg.value as never,
            local: effectiveLocal,
            isSecret: effectiveSecret,
            rpc,
            headless,
            onStatus: (text) => postToConfigPanel({ type: "status", text }),
          });
          const refreshed = await refreshPanelState(effectiveLocal);
          syncHiddenIfNeeded(msg.key, refreshed);
          postToConfigPanel({ type: "state", payload: refreshed });
        } else if (msg.type === "clearSecret" && typeof msg.key === "string") {
          const ok = await vscode.window.showWarningMessage(`Clear local secret '${modId}.${msg.key}'?`, { modal: true }, "Clear");
          if (ok !== "Clear" || panelDisposed) return;
          await clearLocalSecretField({ modId, key: msg.key, rpc, headless });
          const refreshed = await refreshPanelState(true);
          postToConfigPanel({ type: "state", payload: refreshed });
        } else if (msg.type === "unsetLocal" && typeof msg.key === "string") {
          await clearLocalSecretField({ modId, key: msg.key, rpc, headless });
          const refreshed = await refreshPanelState(true);
          syncHiddenIfNeeded(msg.key, refreshed);
          postToConfigPanel({ type: "state", payload: refreshed });
          postToConfigPanel({ type: "status", text: `Reset '${msg.key}' local override.` });
        }
      } catch (err: unknown) {
        const emsg = err instanceof Error ? err.message : String(err);
        postToConfigPanel({ type: "status", text: `Error: ${emsg}` });
      }
    });
  };

  const executeLocalResourceCommand = async (
    kind: LocalViewCommand,
    targetUri: string | undefined,
    line?: number | null,
  ): Promise<void> => {
    if (!targetUri) return;
    try {
      const r = resolveSandboxedUri(targetUri, sandboxCtx);
      if (!r.exists) {
        void vscode.window.showInformationMessage(`File does not exist yet: ${r.relPath}`);
        return;
      }
      const fileUri = vscode.Uri.file(r.realPath);
      if (kind === "open_file") {
        const doc = await vscode.workspace.openTextDocument(fileUri);
        const ed = await vscode.window.showTextDocument(doc);
        if (typeof line === "number" && line >= 1) {
          const pos = new vscode.Position(line - 1, 0);
          ed.selection = new vscode.Selection(pos, pos);
          ed.revealRange(new vscode.Range(pos, pos));
        }
      } else if (kind === "open_preview") {
        if (r.realPath.toLowerCase().endsWith(".md")) {
          await vscode.commands.executeCommand("markdown.showPreview", fileUri);
        } else {
          const doc = await vscode.workspace.openTextDocument(fileUri);
          await vscode.window.showTextDocument(doc);
        }
      } else if (kind === "open_preview_side") {
        if (r.realPath.toLowerCase().endsWith(".md")) {
          await vscode.commands.executeCommand("markdown.showPreviewToSide", fileUri);
        } else {
          const doc = await vscode.workspace.openTextDocument(fileUri);
          await vscode.window.showTextDocument(doc, vscode.ViewColumn.Beside);
        }
      } else if (kind === "reveal_in_explorer") {
        await vscode.commands.executeCommand("revealInExplorer", fileUri);
      } else if (kind === "copy_relative_path") {
        const rel = path.relative(realProjectRoot, r.realPath).replace(/\\/g, "/");
        await vscode.env.clipboard.writeText(rel || ".");
      } else if (kind === "copy_path") {
        await vscode.env.clipboard.writeText(r.realPath);
      }
    } catch (err: unknown) {
      void vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
    }
  };

  const dispatchCommand = async (cmd: ViewNodeCommand): Promise<void> => {
    try {
      if (cmd.kind === "open_file" && cmd.target_uri) {
        await executeLocalResourceCommand(cmd.preview === true ? "open_preview" : "open_file", cmd.target_uri, cmd.line);
      } else if (cmd.kind === "open_git_diff" && cmd.target_uri) {
        const r = resolveSandboxedUri(cmd.target_uri, sandboxCtx);
        const fileUri = vscode.Uri.file(r.realPath);
        try {
          await vscode.commands.executeCommand("git.openChange", fileUri);
        } catch {
          if (!r.exists) {
            void vscode.window.showInformationMessage(`File does not exist yet: ${r.relPath}`);
            return;
          }
          const doc = await vscode.workspace.openTextDocument(fileUri);
          await vscode.window.showTextDocument(doc);
        }
      } else if (cmd.kind === "open_diff" && cmd.left_uri && cmd.right_uri) {
        const l = resolveSandboxedUri(cmd.left_uri, sandboxCtx);
        const r = resolveSandboxedUri(cmd.right_uri, sandboxCtx);
        if (!l.exists || !r.exists) {
          void vscode.window.showInformationMessage(`File does not exist yet: ${!l.exists ? l.relPath : r.relPath}`);
          return;
        }
        await vscode.commands.executeCommand("vscode.diff", vscode.Uri.file(l.realPath), vscode.Uri.file(r.realPath), `${l.relPath} ↔ ${r.relPath}`);
      } else if (cmd.kind === "open_config" && cmd.target_module) {
        await openConfigGui(cmd.target_module);
      } else if (cmd.kind === "run_task" && cmd.task_id) {
        const cliSpec = taskCliCache.lookup(cmd.task_id);
        openInTerminal(cmd.task_id, buildCliArgvFromTask(cmd.task_id, cmd.args, cliSpec));
      } else if (cmd.kind === "pick_and_run" && cmd.task_id && cmd.pick_arg_key && Array.isArray(cmd.pick_items)) {
        const picked = await vscode.window.showQuickPick(
          cmd.pick_items.map((i) => ({ label: i.label, description: i.description, value: i.value })),
          { placeHolder: cmd.pick_placeholder || "Select option" },
        );
        if (!picked) return;
        const mergedArgs: JsonObject = { ...(cmd.args ?? {}), [cmd.pick_arg_key]: picked.value };
        const cliSpec = taskCliCache.lookup(cmd.task_id);
        openInTerminal(cmd.task_id, buildCliArgvFromTask(cmd.task_id, mergedArgs, cliSpec));
      }
    } catch (err: unknown) {
      void vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
    }
  };
  dispatchCommandRef = dispatchCommand;
  context.subscriptions.push(vscode.commands.registerCommand("yscb._dispatchNodeCommand", dispatchCommand));

  const DAEMON_ERROR_ACK_KEY = "yscb.daemonErrorAck";
  let daemonErrorAck: DaemonErrorAckState | null =
    context.workspaceState.get<DaemonErrorAckState | null>(DAEMON_ERROR_ACK_KEY, null) ?? null;

  let lastStatusBarText = "";
  let lastStatusBarTooltip = "";
  let lastStatusBarSeverity: "normal" | "warning" | "error" | null = null;
  let lastDaemonOnline: boolean | null = null;

  const syncDaemonHeaderTitle = (collapsedTitle: string): void => {
    if (!daemonWebviewView) return;
    daemonWebviewView.description = undefined;
    const desiredTitle = daemonWebviewView.visible ? "Daemon & Runtime" : collapsedTitle;
    if (daemonWebviewView.title !== desiredTitle) {
      daemonWebviewView.title = desiredTitle;
    }
  };
  syncDaemonTitleRef = () => {
    const sb = buildDaemonStatusBarState(rpc.getState(), latestSnap, daemonBusyAction, daemonErrorAck);
    syncDaemonHeaderTitle(sb.collapsedTitle);
  };

  const updateDaemonStatusBar = (): void => {
    const connState = rpc.getState();
    const isOnline = connState === "ONLINE";
    if (lastDaemonOnline !== isOnline) {
      lastDaemonOnline = isOnline;
      void vscode.commands.executeCommand("setContext", "yscb.daemonOnline", isOnline);
    }

    const sb = buildDaemonStatusBarState(connState, latestSnap, daemonBusyAction, daemonErrorAck);
    syncDaemonHeaderTitle(sb.collapsedTitle);
    if (sb.text !== lastStatusBarText) {
      lastStatusBarText = sb.text;
      daemonStatusBar.text = sb.text;
    }
    if (sb.tooltip !== lastStatusBarTooltip) {
      lastStatusBarTooltip = sb.tooltip;
      const md = new vscode.MarkdownString(sb.tooltip, true);
      md.isTrusted = true;
      daemonStatusBar.tooltip = md;
    }
    if (sb.severity !== lastStatusBarSeverity) {
      lastStatusBarSeverity = sb.severity;
      daemonStatusBar.backgroundColor =
        sb.severity === "error"
          ? new vscode.ThemeColor("statusBarItem.errorBackground")
          : sb.severity === "warning"
            ? new vscode.ThemeColor("statusBarItem.warningBackground")
            : undefined;
    }
  };

  const renderModulesTree = (): void => {
    const cfgDir = path.join(realProjectRoot, ".vscode", "schemas", "config");
    const schemaMods = new Set<string>(["core"]);
    try {
      for (const f of fs.readdirSync(cfgDir)) {
        if (f.endsWith(".schema.json")) schemaMods.add(f.slice(0, -12));
      }
    } catch {
      // Keep default core entry
    }
    const contributedOwners = new Set<string>();
    for (const v of wsManifest.contributes?.views ?? []) contributedOwners.add(v.owner);
    for (const s of wsManifest.contributes?.status_bar ?? []) contributedOwners.add(s.owner);
    for (const d of wsManifest.contributes?.diagnostics ?? []) contributedOwners.add(d.owner);

    const allMods = new Set<string>([...schemaMods, ...contributedOwners, ...hiddenModules]);
    const mods = Array.from(allMods).sort();
    modulesProvider.setNodes(
      mods.map((m) => {
        const isProtected = isProtectedBuiltinModule(m);
        const isHidden = !isProtected && hiddenModules.has(m);
        const hasConfig = schemaMods.has(m);
        const canToggleUi = !isProtected && (contributedOwners.has(m) || isHidden);
        return {
          id: `mod:${m}`,
          label: m,
          description: isHidden ? "hidden" : "",
          tooltip: hasConfig ? `Click to open Config GUI for ${m}` : `${m} (UI module)`,
          icon: isHidden ? "eye-closed" : "settings-gear",
          icon_color: isHidden ? "muted" : "",
          command: hasConfig ? { kind: "open_config", target_module: m } : null,
          action_ids: canToggleUi ? [isHidden ? "unhide_module" : "hide_module"] : [],
          action_args: canToggleUi ? { hide_module: { module: m }, unhide_module: { module: m } } : undefined,
        };
      }),
    );
  };

  let builtinTreeInitialized = false;
  let triggerContributedOnly = (): void => {};
  let cachedPerfRows: PerfTimingRow[] = [];
  let cachedLogShortcuts: DaemonLogShortcuts = { latestDaemonLogUri: null, latestPerfLogUri: null };
  const callSelfTrackedTask = async (
    taskId: string,
    args: JsonObject,
    opts: { priority: "background" | "foreground"; allowConditional: boolean },
  ): Promise<JsonObject> => {
    refreshTracker.beginSelfCall();
    let counted = false;
    try {
      const reply = await rpc.callTask(taskId, args, opts);
      counted = true;
      return reply;
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : String(err);
      if (msg.includes("TASK_TIMEOUT")) {
        counted = true;
      }
      throw err;
    } finally {
      refreshTracker.finishSelfCall(counted);
    }
  };
  const refreshBuiltins = async (): Promise<void> => {
    if (rpc.getState() === "ONLINE") {
      try {
        latestSnap = await rpc.queryStatus();
      } catch {
        latestSnap = null;
      }
    } else {
      latestSnap = null;
      refreshTracker.reset();
    }
    if (latestSnap && refreshTracker.observeSnapshot(latestSnap.boot_id, latestSnap.tasks_handled)) {
      triggerContributedOnly();
    }
    updateDaemonStatusBar();
    const profilingVisible = Boolean(daemonProfilingView && daemonProfilingView.visible);
    if (
      !builtinTreeInitialized ||
      (daemonWebviewView && daemonWebviewView.visible) ||
      profilingVisible
    ) {
      builtinTreeInitialized = true;
      if (profilingVisible) {
        const perfScan = perfLogCache.scan();
        cachedLogShortcuts = {
          latestDaemonLogUri: findLatestLogUri(realYscbRoot, "daemon"),
          latestPerfLogUri: perfScan.latestPerfLogUri,
        };
        cachedPerfRows = mergePerfTimings(latestSnap?.profiler_summary, perfScan.entries);
      }
      latestDaemonPayload = buildDaemonDashboardPayload(
        rpc.getState(),
        latestSnap,
        daemonBusyAction,
        cachedPerfRows,
        cachedLogShortcuts,
        sandboxCtx.uriMounts,
        daemonErrorAck,
      );
      postDaemonPayload();
    }
  };

  copyDaemonErrorsRef = async (): Promise<void> => {
    const text = formatDaemonErrorsForClipboard(latestSnap, daemonErrorAck);
    if (!text) return;
    await vscode.env.clipboard.writeText(text);
    vscode.window.setStatusBarMessage("$(check) YSCB Daemon error log copied", 2500);
  };
  dismissDaemonErrorsRef = async (): Promise<void> => {
    if (!latestSnap) return;
    const { rawCount } = computeUnackedDaemonErrors(latestSnap, daemonErrorAck);
    daemonErrorAck = { bootId: latestSnap.boot_id, ackCount: rawCount };
    await context.workspaceState.update(DAEMON_ERROR_ACK_KEY, daemonErrorAck);
    updateDaemonStatusBar();
    latestDaemonPayload = buildDaemonDashboardPayload(
      rpc.getState(),
      latestSnap,
      daemonBusyAction,
      cachedPerfRows,
      cachedLogShortcuts,
      sandboxCtx.uriMounts,
      daemonErrorAck,
    );
    postDaemonPayload(true);
  };

  coordinator.register("builtin:daemon", refreshBuiltins, true);

  // Lazy vscode.git observer (0 subprocesses, 0 Daemon wake) for views opting into include_git_changes
  interface VsGitChange { uri: vscode.Uri; status: number; }
  interface VsGitRepo {
    rootUri: vscode.Uri;
    state: {
      workingTreeChanges: VsGitChange[];
      indexChanges: VsGitChange[];
      mergeChanges: VsGitChange[];
      onDidChange: vscode.Event<void>;
    };
  }
  interface VsGitApi {
    repositories: VsGitRepo[];
    onDidOpenRepository: vscode.Event<VsGitRepo>;
    onDidCloseRepository: vscode.Event<VsGitRepo>;
  }
  let gitApi: VsGitApi | null = null;
  const watchedGitRepos = new WeakSet<VsGitRepo>();
  const notifyGitViews = (): void => {
    for (const h of contribViewHandles) {
      if (h.includeGitChanges) coordinator.scheduleDebounced(h.viewId);
    }
  };
  const attachGitRepo = (repo: VsGitRepo): void => {
    if (watchedGitRepos.has(repo)) return;
    watchedGitRepos.add(repo);
    context.subscriptions.push(repo.state.onDidChange(notifyGitViews));
  };
  const initGitObserver = async (): Promise<void> => {
    const ext = vscode.extensions.getExtension("vscode.git");
    if (!ext) return;
    try {
      const exportsObj = ext.isActive ? ext.exports : await ext.activate();
      const api = exportsObj?.getAPI?.(1) as VsGitApi | undefined;
      if (!api) return;
      gitApi = api;
      for (const r of api.repositories ?? []) attachGitRepo(r);
      context.subscriptions.push(
        api.onDidOpenRepository((r) => {
          attachGitRepo(r);
          notifyGitViews();
        }),
        api.onDidCloseRepository(() => notifyGitViews()),
      );
      notifyGitViews();
    } catch {
      // Non-Git workspace or git extension disabled
    }
  };
  const mapGitStatus = (code: number): { badge: string; badgeColor: "" | "green" | "yellow" | "red" | "blue" | "muted" } => {
    if (code === 7 || code === 1) return { badge: "U", badgeColor: "green" };
    if (code === 6 || code === 2) return { badge: "D", badgeColor: "red" };
    if (code === 3) return { badge: "R", badgeColor: "blue" };
    if (code >= 12 && code <= 16) return { badge: "!", badgeColor: "red" };
    return { badge: "M", badgeColor: "yellow" };
  };
  const collectGitChangedItems = (): GitChangedFileItem[] => {
    if (!gitApi) return [];
    const byRel = new Map<string, GitChangedFileItem>();
    for (const repo of gitApi.repositories ?? []) {
      const all = [
        ...(repo.state.mergeChanges ?? []),
        ...(repo.state.workingTreeChanges ?? []),
        ...(repo.state.indexChanges ?? []),
      ];
      for (const ch of all) {
        if (!ch?.uri?.fsPath) continue;
        const rel = path.relative(realProjectRoot, ch.uri.fsPath).replace(/\\/g, "/");
        if (!rel || rel.startsWith("..") || path.isAbsolute(rel)) continue;
        if (!byRel.has(rel)) {
          const st = mapGitStatus(ch.status);
          byRel.set(rel, { relPosixPath: rel, ...st });
        }
      }
    }
    return Array.from(byRel.values());
  };
  const resolveExcludePrefixes = (uris: readonly string[] | undefined): string[] => {
    const out: string[] = [];
    for (const u of uris ?? []) {
      try {
        const res = resolveSandboxedUri(u, sandboxCtx);
        const rel = path.relative(realProjectRoot, res.realPath).replace(/\\/g, "/");
        if (rel && !rel.startsWith("..")) out.push(rel);
      } catch {
        // Ignore unmapped exclude URI
      }
    }
    return out;
  };

  // Register contributed views, status bars, and diagnostics
  const regContribView = (vspec: ContributedViewRuntimeSpec): void => {
    const allowed = new Set(vspec.item_actions.map((a) => a.id));
    const isDashboard = vspec.render_mode === "dashboard";
    const includeGit = vspec.include_git_changes === true;
    const gitExcludePrefixes = includeGit ? resolveExcludePrefixes(vspec.git_changes_exclude_uris) : [];
    let lastRenderJson: string | null = null;
    let lastDashPayload: Record<string, unknown> | null = null;
    let dashViewRef: vscode.WebviewView | null = null;
    let dashReady = false;
    let treeProv: YscbTreeProvider | null = null;
    let treeViewRef: vscode.TreeView<ViewNode> | null = null;

    const postDashState = (): void => {
      if (dashViewRef && dashReady && lastDashPayload) {
        void dashViewRef.webview.postMessage({ type: "viewState", payload: lastDashPayload });
      }
    };

    if (isDashboard) {
      const dashProvider: vscode.WebviewViewProvider = {
        resolveWebviewView(wv: vscode.WebviewView): void {
          dashViewRef = wv;
          dashReady = false;
          wv.webview.options = { enableScripts: true };
          wv.webview.html = buildContribDashboardHtml(generateCspNonce(), vspec.view_id);
          wv.webview.onDidReceiveMessage(async (msg: Record<string, unknown>) => {
            if (msg?.type === "ready") {
              dashReady = true;
              postDashState();
            } else if (msg?.type === "clickNode" && typeof msg.nodeId === "string") {
              const target = dashboardNodeIndexes.get(vspec.view_id)?.get(msg.nodeId);
              if (target?.command) await dispatchCommand(target.command);
            }
          });
          wv.onDidChangeVisibility(() => {
            coordinator.setVisible(vspec.view_id, wv.visible);
            if (wv.visible) postDashState();
          });
          wv.onDidDispose(() => {
            if (dashViewRef === wv) {
              dashViewRef = null;
              dashReady = false;
              coordinator.setVisible(vspec.view_id, false);
            }
          });
          const flushed = coordinator.setVisible(vspec.view_id, wv.visible);
          if (!flushed && wv.visible && lastDashPayload === null) {
            coordinator.triggerNow(vspec.view_id);
          }
        },
      };
      context.subscriptions.push(
        vscode.window.registerWebviewViewProvider(vspec.view_id, dashProvider, {
          webviewOptions: { retainContextWhenHidden: false },
        }),
      );
    } else {
      treeProv = new YscbTreeProvider(allowed);
      treeViewRef = vscode.window.createTreeView(vspec.view_id, { treeDataProvider: treeProv });
      context.subscriptions.push(treeProv, treeViewRef);
      treeViewRef.onDidChangeVisibility((e) => coordinator.setVisible(vspec.view_id, e.visible));
    }

    contribViewHandles.push({
      owner: vspec.owner,
      viewId: vspec.view_id,
      includeGitChanges: includeGit,
      clearView: () => {
        if (treeProv && treeViewRef) {
          treeProv.setNodes([]);
          treeViewRef.message = undefined;
        } else {
          dashboardNodeIndexes.delete(vspec.view_id);
          lastDashPayload = { header_card: null, nodes: [], empty_message: "", context_map: {} };
          postDashState();
        }
      },
      resetDedup: () => {
        lastRenderJson = null;
      },
    });
    const cacheKey = `yscb.viewCache.${vspec.view_id}`;
    const runner = async (): Promise<void> => {
      let resp: ViewTreeResponse | null = null;
      let fromOnline = false;
      if (rpc.getState() === "ONLINE") {
        try {
          const reply = await callSelfTrackedTask(vspec.provider_task, {}, { priority: "background", allowConditional: false });
          const raw = extractRpcRawValue(reply);
          if (raw && typeof raw === "object" && !Array.isArray(raw)) {
            resp = raw as unknown as ViewTreeResponse;
            fromOnline = true;
          }
        } catch (err: unknown) {
          output.appendLine(`[view:${vspec.view_id}] ${err instanceof Error ? err.message : String(err)}`);
        }
      } else if (vspec.offline_snapshot_uri) {
        resp = readOfflineSnapshotUri<ViewTreeResponse>(vspec.offline_snapshot_uri, sandboxCtx, (m) =>
          output.appendLine(`[view:${vspec.view_id}] ${m}`),
        );
      }
      if (!isProtectedBuiltinModule(vspec.owner) && hiddenModules.has(vspec.owner)) {
        return;
      }
      if (!resp) {
        resp = context.workspaceState.get<ViewTreeResponse>(cacheKey) ?? null;
      }
      const baseNodes = resp ? sanitizeViewTree(resp) : [];
      const mergedNodes = includeGit
        ? insertGitChangedSection(baseNodes, buildGitChangedSectionNode(collectGitChangedItems(), gitExcludePrefixes))
        : baseNodes;
      const renderObj = {
        header_card: resp?.header_card ?? null,
        nodes: mergedNodes,
        empty_message: resp?.empty_message ?? "",
      };
      const serialized = JSON.stringify(renderObj);
      if (serialized === lastRenderJson) {
        return;
      }
      if ((fromOnline || vspec.offline_snapshot_uri) && resp) {
        try {
          await context.workspaceState.update(cacheKey, resp);
        } catch (err: unknown) {
          output.appendLine(`[view:${vspec.view_id}] cache persist failed: ${err instanceof Error ? err.message : String(err)}`);
        }
      }
      lastRenderJson = serialized;
      if (isDashboard) {
        const nodeIndex = flattenDashboardNodeIndex(renderObj.header_card, mergedNodes);
        dashboardNodeIndexes.set(vspec.view_id, nodeIndex);
        const contextMap: Record<string, Record<string, string | boolean>> = {};
        for (const [nid, nd] of nodeIndex.entries()) {
          const attrs = buildWebviewContextAttrs(vspec.view_id, nid, nd, allowed);
          if (attrs) contextMap[nid] = attrs;
        }
        lastDashPayload = { ...renderObj, context_map: contextMap };
        postDashState();
      } else if (treeProv && treeViewRef) {
        treeProv.setNodes(mergedNodes);
        treeViewRef.message = mergedNodes.length === 0 && resp?.empty_message ? resp.empty_message : undefined;
      }
    };
    coordinator.register(vspec.view_id, runner, isDashboard ? false : Boolean(treeViewRef?.visible));

    const bindAction = (cmdId: string, act: ViewActionSpec): void => {
      context.subscriptions.push(
        vscode.commands.registerCommand(cmdId, async (rawArg?: unknown) => {
          const node = resolveCommandNode(rawArg);
          if (act.confirm_message) {
            const ans = await vscode.window.showWarningMessage(act.confirm_message, { modal: true }, "Confirm");
            if (ans !== "Confirm") return;
          }
          const merged: JsonObject = { ...act.default_args, ...(node?.action_args?.[act.id] ?? {}) };
          if (act.local_command) {
            const rawTarget =
              typeof merged.target_uri === "string" && merged.target_uri.trim()
                ? merged.target_uri.trim()
                : resolveNodeResource(node)?.uri;
            const lineNum = typeof merged.line === "number" ? merged.line : node?.command?.line;
            await executeLocalResourceCommand(act.local_command, rawTarget, lineNum);
            return;
          }
          if (!act.task_id) return;
          if (
            act.security_tier === "safe" &&
            !act.interactive_tty &&
            !act.confirm_message &&
            !act.run_in_terminal &&
            rpc.getState() === "ONLINE"
          ) {
            try {
              const reply = await callSelfTrackedTask(act.task_id, merged, {
                priority: "foreground",
                allowConditional: false,
              });
              if (reply.ok !== true) {
                const errObj = reply.error && typeof reply.error === "object" && !Array.isArray(reply.error)
                  ? (reply.error as JsonObject)
                  : null;
                throw new Error(typeof errObj?.message === "string" ? errObj.message : `Action '${act.title}' failed.`);
              }
              coordinator.triggerNow(vspec.view_id);
              for (const d of contribDiagHandles) {
                if (d.owner === vspec.owner) coordinator.triggerNow(d.providerId);
              }
              for (const s of contribStatusHandles) {
                if (s.owner === vspec.owner) coordinator.triggerNow(s.providerId);
              }
              return;
            } catch (err: unknown) {
              void vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
              return;
            }
          }
          openInTerminal(act.task_id, buildCliArgvFromTask(act.task_id, merged, act));
        }),
      );
    };
    for (const a of vspec.header_actions) bindAction(`yscb.action.${vspec.owner}.${vspec.id}.hdr.${a.id}`, a);
    for (const a of vspec.item_actions) bindAction(`yscb.action.${vspec.owner}.${vspec.id}.item.${a.id}`, a);
  };

  for (const vspec of wsManifest.contributes?.views ?? []) regContribView(vspec);

  for (const sbSpec of wsManifest.contributes?.status_bar ?? []) {
    const align = sbSpec.alignment === "right" ? vscode.StatusBarAlignment.Right : vscode.StatusBarAlignment.Left;
    const item = vscode.window.createStatusBarItem(align, sbSpec.priority);
    context.subscriptions.push(item);
    contribStatusHandles.push({ owner: sbSpec.owner, providerId: `sb:${sbSpec.id}`, item });
    coordinator.register(`sb:${sbSpec.id}`, async () => {
      let badge: StatusBarBadgeResponse | null = null;
      if (rpc.getState() === "ONLINE") {
        try {
          const reply = await callSelfTrackedTask(sbSpec.provider_task, {}, { priority: "background", allowConditional: false });
          const raw = extractRpcRawValue(reply);
          if (raw && typeof raw === "object" && !Array.isArray(raw)) {
            badge = raw as unknown as StatusBarBadgeResponse;
          }
        } catch (err: unknown) {
          output.appendLine(`[sb:${sbSpec.id}] ${err instanceof Error ? err.message : String(err)}`);
          badge = null;
        }
      } else if (sbSpec.offline_snapshot_uri) {
        badge = readOfflineSnapshotUri<StatusBarBadgeResponse>(sbSpec.offline_snapshot_uri, sandboxCtx, (m) =>
          output.appendLine(`[sb:${sbSpec.id}] ${m}`),
        );
      }
      if (!isProtectedBuiltinModule(sbSpec.owner) && hiddenModules.has(sbSpec.owner)) {
        item.hide();
        return;
      }
      if (!badge || !badge.visible) {
        item.hide();
        return;
      }
      item.text = badge.text;
      item.tooltip = badge.tooltip;
      item.backgroundColor =
        badge.severity === "error"
          ? new vscode.ThemeColor("statusBarItem.errorBackground")
          : badge.severity === "warning"
            ? new vscode.ThemeColor("statusBarItem.warningBackground")
            : undefined;
      item.command = badge.command ? { command: "yscb._dispatchNodeCommand", title: badge.text, arguments: [badge.command] } : undefined;
      item.show();
    });
  }

  for (const dSpec of wsManifest.contributes?.diagnostics ?? []) {
    const col = vscode.languages.createDiagnosticCollection(`yscb.${dSpec.id}`);
    context.subscriptions.push(col);
    contribDiagHandles.push({ owner: dSpec.owner, providerId: `diag:${dSpec.id}`, col });
    coordinator.register(`diag:${dSpec.id}`, async () => {
      if (rpc.getState() !== "ONLINE") return;
      try {
        const reply = await callSelfTrackedTask(dSpec.provider_task, {}, { priority: "background", allowConditional: false });
        const raw = extractRpcRawValue(reply);
        const resp = (extractJsonObjectField(raw, "data") ?? raw) as unknown as WorkspaceDiagnosticsResponse | null;
        if (!isProtectedBuiltinModule(dSpec.owner) && hiddenModules.has(dSpec.owner)) {
          col.clear();
          return;
        }
        col.clear();
        if (!resp || !Array.isArray(resp.items)) return;
        const grouped = new Map<string, vscode.Diagnostic[]>();
        const resolvedPaths = new Map<string, string | null>();
        for (const it of resp.items) {
          let realPath = resolvedPaths.get(it.file_uri);
          if (realPath === undefined) {
            try {
              realPath = resolveSandboxedUri(it.file_uri, sandboxCtx).realPath;
            } catch (err: unknown) {
              output.appendLine(
                `[diag:${dSpec.id}] Skipped invalid URI '${it.file_uri}': ${err instanceof Error ? err.message : String(err)}`,
              );
              realPath = null;
            }
            resolvedPaths.set(it.file_uri, realPath);
          }
          if (realPath === null) continue;
          const line = Math.max(0, (it.line ?? 1) - 1);
          const colIdx = Math.max(0, (it.column ?? 1) - 1);
          const sev =
            it.severity === "warning"
              ? vscode.DiagnosticSeverity.Warning
              : it.severity === "info"
                ? vscode.DiagnosticSeverity.Information
                : vscode.DiagnosticSeverity.Error;
          const diag = new vscode.Diagnostic(new vscode.Range(line, colIdx, line, colIdx + 1), it.message, sev);
          diag.code = it.code;
          const arr = grouped.get(realPath) ?? [];
          arr.push(diag);
          grouped.set(realPath, arr);
        }
        for (const [fp, list] of grouped.entries()) col.set(vscode.Uri.file(fp), list);
      } catch (err: unknown) {
        output.appendLine(`[diag:${dSpec.id}] ${err instanceof Error ? err.message : String(err)}`);
      }
    });
  }

  applyHiddenModules = (): void => {
    const updatedOwners = new Set<string>();
    for (const h of contribViewHandles) {
      const hidden = !isProtectedBuiltinModule(h.owner) && hiddenModules.has(h.owner);
      if (!updatedOwners.has(h.owner)) {
        updatedOwners.add(h.owner);
        void vscode.commands.executeCommand("setContext", `yscb.hidden.${h.owner}`, hidden);
      }
      coordinator.setSuspended(h.viewId, hidden);
      if (hidden) {
        h.resetDedup();
        h.clearView();
      }
    }
    for (const h of contribStatusHandles) {
      const hidden = !isProtectedBuiltinModule(h.owner) && hiddenModules.has(h.owner);
      coordinator.setSuspended(h.providerId, hidden);
      if (hidden) {
        h.item.hide();
      }
    }
    for (const h of contribDiagHandles) {
      const hidden = !isProtectedBuiltinModule(h.owner) && hiddenModules.has(h.owner);
      coordinator.setSuspended(h.providerId, hidden);
      if (hidden) {
        h.col.clear();
      }
    }
    renderModulesTree();
  };

  const setModuleHidden = (node: ViewNode | undefined, hide: boolean): void => {
    const rawMod =
      (node?.action_args?.[hide ? "hide_module" : "unhide_module"]?.module as string | undefined) ??
      (node?.id?.startsWith("mod:") ? node.id.slice(4) : undefined);
    if (!rawMod || isProtectedBuiltinModule(rawMod)) {
      return;
    }
    let nextHidden: string[];
    try {
      nextHidden = computeNextHiddenModules(Array.from(hiddenModules), rawMod, hide);
    } catch (err: unknown) {
      void vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
      return;
    }
    // Optimistic UI update (0ms latency) with serialized persistence and rollback to last persisted state on error
    hiddenModules = new Set(nextHidden);
    applyHiddenModules();
    const mySeq = ++hiddenSaveSeq;
    hiddenSaveInFlight += 1;
    hiddenSaveChain = hiddenSaveChain
      .then(async () => {
        if (mySeq !== hiddenSaveSeq) {
          return;
        }
        await saveConfigField({
          modId: "vscode-support",
          key: "hidden_modules",
          typedValue: nextHidden,
          local: true,
          isSecret: false,
          rpc,
          headless,
        });
        lastPersistedHiddenModules = new Set(nextHidden);
      })
      .catch((err: unknown) => {
        if (mySeq === hiddenSaveSeq) {
          hiddenModules = new Set(lastPersistedHiddenModules);
          applyHiddenModules();
        }
        void vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        hiddenSaveInFlight = Math.max(0, hiddenSaveInFlight - 1);
      });
  };

  const openLatestLog = async (subdir: "daemon" | "perf"): Promise<void> => {
    const uri = findLatestLogUri(realYscbRoot, subdir);
    if (!uri) {
      void vscode.window.showInformationMessage(`No .jsonl log file found yet under cache://logs/${subdir}/.`);
      return;
    }
    await dispatchCommand({ kind: "open_file", target_uri: uri });
  };

  let consoleTerminal: vscode.Terminal | null = null;
  const openYscbConsole = (): void => {
    if (consoleTerminal) {
      consoleTerminal.show(false);
      return;
    }
    const PROMPT = "\x1b[36myscb>\x1b[0m ";
    const writeEmitter = new vscode.EventEmitter<string>();
    const tailer = new PerfLogTailer(realYscbRoot);
    const pidTracker = new ConsolePidTracker();
    const history: string[] = [];
    let histIdx = 0;
    let inputBuf = "";
    let showEvents = false;
    let activeChild: childProcess.ChildProcess | null = null;
    let queuedActivity: ActivityRecord[] = [];
    let perfWatcher: vscode.FileSystemWatcher | null = null;
    let pollTimer: NodeJS.Timeout | null = null;
    let closed = false;

    const redrawPrompt = (): void => {
      writeEmitter.fire(`\r\x1b[2K${PROMPT}${inputBuf}`);
    };
    const emitExternalRecord = (rec: ActivityRecord): void => {
      if (pidTracker.isSelfPid(rec.pid)) return;
      if (!showEvents && rec.caller_mode === "event") return;
      if (activeChild) {
        queuedActivity.push(rec);
        return;
      }
      writeEmitter.fire(`\r\x1b[2K${formatActivityRecord(rec)}${PROMPT}${inputBuf}`);
    };
    const flushQueuedActivity = (): void => {
      if (queuedActivity.length === 0) return;
      const batch = queuedActivity;
      queuedActivity = [];
      for (const rec of batch) {
        if (!pidTracker.isSelfPid(rec.pid) && (showEvents || rec.caller_mode !== "event")) {
          writeEmitter.fire(formatActivityRecord(rec));
        }
      }
    };
    const pollActivity = (): void => {
      if (closed) return;
      pidTracker.prune();
      for (const rec of tailer.pollNewRecords()) {
        emitExternalRecord(rec);
      }
    };
    const runConsoleLine = (rawLine: string): void => {
      const trimmed = rawLine.trim();
      writeEmitter.fire("\r\n");
      if (!trimmed) {
        writeEmitter.fire(PROMPT);
        return;
      }
      if (history.length === 0 || history[history.length - 1] !== trimmed) {
        history.push(trimmed);
        if (history.length > 100) history.shift();
      }
      histIdx = history.length;
      if (trimmed === "clear" || trimmed === ":clear") {
        writeEmitter.fire(`\x1b[2J\x1b[H${PROMPT}`);
        return;
      }
      if (trimmed === ":events") {
        showEvents = !showEvents;
        writeEmitter.fire(`\x1b[90mBackground [EVENT] logs: ${showEvents ? "ON" : "OFF"}\x1b[0m\r\n${PROMPT}`);
        return;
      }
      if (trimmed === ":help") {
        writeEmitter.fire(
          [
            "\x1b[1mYSCB Console Commands:\x1b[0m",
            "  <mod> <cmd> [args...]   Run any yscb command directly (e.g. 'aw plan status', 'ast grep \"foo\"')",
            "  :events                 Toggle background [EVENT] activity lines (currently " + (showEvents ? "ON" : "OFF") + ")",
            "  clear / :clear / Ctrl+L Clear screen",
            "  Ctrl+C                  Cancel running command or clear line",
            "",
          ].join("\r\n") + PROMPT,
        );
        return;
      }
      const tok = tokenizeConsoleCommand(trimmed);
      if (tok.error) {
        writeEmitter.fire(`\x1b[31m${tok.error}\x1b[0m\r\n${PROMPT}`);
        return;
      }
      if (tok.argv.length === 0) {
        writeEmitter.fire(PROMPT);
        return;
      }
      let py: { executable: string; launcherFlags: string[] };
      try {
        py = resolvePy();
      } catch (err: unknown) {
        writeEmitter.fire(`\x1b[31m${err instanceof Error ? err.message : String(err)}\x1b[0m\r\n${PROMPT}`);
        return;
      }
      const childEnv = buildSanitizedBaseEnv(process.env, wsManifest.agent_env_prefixes ?? []);
      childEnv.TERM = "xterm-256color";
      const child = childProcess.spawn(py.executable, [...py.launcherFlags, realYscbEntryPath, ...tok.argv], {
        cwd: realHostDir,
        shell: false,
        windowsHide: true,
        env: childEnv,
        stdio: ["ignore", "pipe", "pipe"],
      });
      activeChild = child;
      pidTracker.trackStart(child.pid);
      const stdoutDec = new StringDecoder("utf8");
      const stderrDec = new StringDecoder("utf8");
      const emitText = (text: string) => {
        if (!closed && text) writeEmitter.fire(text.replace(/\r?\n/g, "\r\n"));
      };
      child.stdout?.on("data", (buf: Buffer) => emitText(stdoutDec.write(buf)));
      child.stderr?.on("data", (buf: Buffer) => emitText(stderrDec.write(buf)));
      const finishChild = (code: number | null, errMsg?: string) => {
        if (activeChild !== child) return;
        pidTracker.trackExit(child.pid);
        if (closed) {
          activeChild = null;
          return;
        }
        emitText(stdoutDec.end());
        emitText(stderrDec.end());
        if (errMsg) writeEmitter.fire(`\x1b[31m${errMsg}\x1b[0m\r\n`);
        else if (code && code !== 0) writeEmitter.fire(`\x1b[90m[exit ${code}]\x1b[0m\r\n`);
        try {
          pollActivity();
        } finally {
          activeChild = null;
        }
        flushQueuedActivity();
        writeEmitter.fire(PROMPT);
      };
      child.on("error", (e) => finishChild(1, `Spawn error: ${e.message}`));
      child.on("close", (code) => finishChild(code));
    };

    const pty: vscode.Pseudoterminal = {
      onDidWrite: writeEmitter.event,
      open: () => {
        tailer.seedToCurrentEof();
        const perfDir = path.join(realYscbRoot, ".cache", "logs", "perf");
        perfWatcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(perfDir, "*.jsonl"));
        perfWatcher.onDidCreate(pollActivity);
        perfWatcher.onDidChange(pollActivity);
        pollTimer = setInterval(pollActivity, 500);
        writeEmitter.fire(
          `\x1b[1mYS-Codebase Console & Live Activity Stream\x1b[0m \x1b[90m(type '<mod> <cmd>' or ':help')\x1b[0m\r\n${PROMPT}`,
        );
      },
      close: () => {
        closed = true;
        if (pollTimer) clearInterval(pollTimer);
        pollTimer = null;
        perfWatcher?.dispose();
        perfWatcher = null;
        if (activeChild) {
          activeChild.kill();
          activeChild = null;
        }
        writeEmitter.dispose();
        consoleTerminal = null;
      },
      handleInput: (data: string) => {
        if (activeChild) {
          if (data === "\x03") {
            writeEmitter.fire("^C\r\n");
            activeChild.kill("SIGINT");
          }
          return;
        }
        if (data === "\r") {
          const line = inputBuf;
          inputBuf = "";
          runConsoleLine(line);
        } else if (data === "\x03") {
          inputBuf = "";
          writeEmitter.fire(`^C\r\n${PROMPT}`);
        } else if (data === "\x0c") {
          writeEmitter.fire(`\x1b[2J\x1b[H${PROMPT}${inputBuf}`);
        } else if (data === "\x7f" || data === "\b") {
          const chars = Array.from(inputBuf);
          if (chars.length > 0) {
            chars.pop();
            inputBuf = chars.join("");
            redrawPrompt();
          }
        } else if (data === "\x1b[A") {
          if (history.length > 0 && histIdx > 0) {
            histIdx -= 1;
            inputBuf = history[histIdx];
            redrawPrompt();
          }
        } else if (data === "\x1b[B") {
          if (histIdx < history.length - 1) {
            histIdx += 1;
            inputBuf = history[histIdx];
          } else {
            histIdx = history.length;
            inputBuf = "";
          }
          redrawPrompt();
        } else if (!data.startsWith("\x1b")) {
          const clean = data.replace(/[\r\n\x00-\x1f\x7f]/g, "");
          if (clean) {
            inputBuf += clean;
            writeEmitter.fire(clean);
          }
        }
      },
    };
    consoleTerminal = vscode.window.createTerminal({ name: "YSCB Console", pty });
    consoleTerminal.show(false);
  };
  context.subscriptions.push({ dispose: () => consoleTerminal?.dispose() });

  // Built-in commands
  const extractControlError = (resp: JsonObject, fallback: string): string =>
    typeof resp.message === "string"
      ? resp.message
      : typeof resp.error === "string"
        ? resp.error
        : typeof (resp.error as JsonObject | undefined)?.message === "string"
          ? String((resp.error as JsonObject).message)
          : fallback;

  context.subscriptions.push(
    vscode.commands.registerCommand("yscb.startDaemon", async () => {
      if (daemonBusyAction) return;
      daemonBusyAction = "starting";
      updateDaemonStatusBar();
      try {
        await headless.run(["--json", "daemon", "start"], false);
        rpc.tryConnectFromDisk(true);
      } catch (err: unknown) {
        void vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
      } finally {
        daemonBusyAction = null;
        updateDaemonStatusBar();
      }
    }),
    vscode.commands.registerCommand("yscb.reloadDaemon", async () => {
      if (rpc.getState() !== "ONLINE" || daemonBusyAction) return;
      daemonBusyAction = "reloading";
      updateDaemonStatusBar();
      try {
        const resp = await rpc.sendControl("control_reload", { modules: [] });
        if (resp.ok === false) {
          throw new Error(extractControlError(resp, "Daemon reload rejected."));
        }
      } catch (err: unknown) {
        void vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
      } finally {
        daemonBusyAction = null;
        updateDaemonStatusBar();
        coordinator.triggerNow("builtin:daemon");
      }
    }),
    vscode.commands.registerCommand("yscb.stopDaemon", async () => {
      if (rpc.getState() !== "ONLINE" || daemonBusyAction) return;
      daemonBusyAction = "stopping";
      updateDaemonStatusBar();
      try {
        const resp = await rpc.sendControl("control_stop", { force: false });
        if (resp.ok === false) {
          throw new Error(extractControlError(resp, "Daemon stop rejected."));
        }
      } catch (err: unknown) {
        void vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
      } finally {
        daemonBusyAction = null;
        updateDaemonStatusBar();
      }
    }),
    vscode.commands.registerCommand("yscb.refreshAll", () => {
      rpc.tryConnectFromDisk(true);
      triggerAllContributed();
    }),
    vscode.commands.registerCommand("yscb.openConfigGui", async () => {
      const mod = await vscode.window.showInputBox({ prompt: "Module ID to configure", value: "core" });
      if (mod && mod.trim()) await openConfigGui(mod.trim());
    }),
    vscode.commands.registerCommand("yscb.openConsole", openYscbConsole),
    vscode.commands.registerCommand("yscb.syncWorkspace", () => openInTerminal("vscode.sync", ["vscode", "sync"])),
    vscode.commands.registerCommand("yscb.openLatestDaemonLog", () => openLatestLog("daemon")),
    vscode.commands.registerCommand("yscb.copyDaemonErrors", () => copyDaemonErrorsRef()),
    vscode.commands.registerCommand("yscb.dismissDaemonErrors", () => dismissDaemonErrorsRef()),
    vscode.commands.registerCommand("yscb.hideModule", (node?: ViewNode) => setModuleHidden(node, true)),
    vscode.commands.registerCommand("yscb.unhideModule", (node?: ViewNode) => setModuleHidden(node, false)),
    vscode.commands.registerCommand("yscb.node.openInEditor", (rawArg?: unknown) => {
      const node = resolveCommandNode(rawArg);
      return executeLocalResourceCommand("open_file", resolveNodeResource(node)?.uri, node?.command?.line);
    }),
    vscode.commands.registerCommand("yscb.node.openPreview", (rawArg?: unknown) =>
      executeLocalResourceCommand("open_preview", resolveNodeResource(resolveCommandNode(rawArg))?.uri),
    ),
    vscode.commands.registerCommand("yscb.node.openPreviewSide", (rawArg?: unknown) =>
      executeLocalResourceCommand("open_preview_side", resolveNodeResource(resolveCommandNode(rawArg))?.uri),
    ),
    vscode.commands.registerCommand("yscb.node.revealInExplorer", (rawArg?: unknown) =>
      executeLocalResourceCommand("reveal_in_explorer", resolveNodeResource(resolveCommandNode(rawArg))?.uri),
    ),
    vscode.commands.registerCommand("yscb.node.copyRelativePath", (rawArg?: unknown) =>
      executeLocalResourceCommand("copy_relative_path", resolveNodeResource(resolveCommandNode(rawArg))?.uri),
    ),
    vscode.commands.registerCommand("yscb.node.copyPath", (rawArg?: unknown) =>
      executeLocalResourceCommand("copy_path", resolveNodeResource(resolveCommandNode(rawArg))?.uri),
    ),
    vscode.commands.registerCommand("yscb.daemonStatusBarMenu", async () => {
      const online = rpc.getState() === "ONLINE";
      const items: Array<{ label: string; description: string; action: string }> = [
        { label: "$(dashboard) Focus Daemon & Runtime View", description: "Open YS-Codebase sidebar", action: "focus" },
        ...(online
          ? [
              { label: "$(refresh) Reload Daemon", description: "Gracefully reload workspace modules", action: "reload" },
              { label: "$(debug-stop) Stop Daemon", description: "Shut down workspace daemon", action: "stop" },
            ]
          : [{ label: "$(play) Start Daemon", description: "Wake workspace daemon", action: "start" }]),
        { label: "$(sync) Refresh All Views", description: "Re-query daemon and active views", action: "refresh" },
        { label: "$(output) Open Latest Daemon Log", description: "cache://logs/daemon/*.jsonl", action: "daemon_log" },
        { label: "$(graph-line) Open Latest Perf Trace", description: "cache://logs/perf/*.jsonl", action: "perf_log" },
      ];
      const picked = await vscode.window.showQuickPick(items, { placeHolder: `YS-Codebase Daemon (${rpc.getState()})` });
      if (!picked) return;
      if (picked.action === "focus") await vscode.commands.executeCommand("workbench.view.extension.yscb-explorer");
      else if (picked.action === "start") await vscode.commands.executeCommand("yscb.startDaemon");
      else if (picked.action === "reload") await vscode.commands.executeCommand("yscb.reloadDaemon");
      else if (picked.action === "stop") await vscode.commands.executeCommand("yscb.stopDaemon");
      else if (picked.action === "refresh") await vscode.commands.executeCommand("yscb.refreshAll");
      else if (picked.action === "daemon_log") await openLatestLog("daemon");
      else if (picked.action === "perf_log") await openLatestLog("perf");
    }),
  );

  // Watch daemon.json & yscb-workspace.json
  const daemonWatcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(path.dirname(daemonJsonPath), "daemon.json"));
  const onDaemonChange = () => rpc.tryConnectFromDisk();
  daemonWatcher.onDidCreate(onDaemonChange);
  daemonWatcher.onDidChange(onDaemonChange);
  daemonWatcher.onDidDelete(onDaemonChange);
  context.subscriptions.push(daemonWatcher);

  const setsEqual = (a: ReadonlySet<string>, b: ReadonlySet<string>): boolean => {
    if (a.size !== b.size) return false;
    for (const v of a) {
      if (!b.has(v)) return false;
    }
    return true;
  };

  const wsWatcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(extRoot, "yscb-workspace.json"));
  const onWsManifestChange = () => {
    pyResolver.invalidate();
    taskCliCache.invalidate();
    const fresh = readOfflineJsonFile<WorkspaceManifest>(wsManifestPath);
    if (hiddenSaveInFlight === 0 && fresh && Array.isArray(fresh.hidden_modules)) {
      const nextSet = new Set(fresh.hidden_modules.filter((x): x is string => typeof x === "string"));
      lastPersistedHiddenModules = new Set(nextSet);
      if (!setsEqual(hiddenModules, nextSet)) {
        hiddenModules = nextSet;
        applyHiddenModules();
      }
    }
    checkHashDrift(fresh);
  };
  wsWatcher.onDidCreate(onWsManifestChange);
  wsWatcher.onDidChange(onWsManifestChange);
  context.subscriptions.push(wsWatcher);

  const schemaDir = path.join(realProjectRoot, ".vscode", "schemas", "config");
  const schemaWatcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(schemaDir, "*.schema.json"));
  schemaWatcher.onDidCreate(() => renderModulesTree());
  schemaWatcher.onDidDelete(() => renderModulesTree());
  context.subscriptions.push(schemaWatcher);

  // Watch globs for contributed views, status_bar badges, and diagnostics (deduplicated by glob)
  const watchedGlobs = new Map<string, Set<string>>();
  const registerWatchGlobs = (providerId: string, globs: readonly string[] | undefined): void => {
    for (const glob of globs ?? []) {
      let providers = watchedGlobs.get(glob);
      if (providers) {
        providers.add(providerId);
        continue;
      }
      providers = new Set<string>([providerId]);
      watchedGlobs.set(glob, providers);
      const explicitCache = glob.includes(".cache");
      const cacheTarget = explicitCache ? resolveCacheWatchTarget(glob, realYscbRoot) : null;
      const pattern = cacheTarget
        ? new vscode.RelativePattern(cacheTarget.baseDir, cacheTarget.pattern)
        : new vscode.RelativePattern(wsFolder, glob);
      const w = vscode.workspace.createFileSystemWatcher(pattern);
      const notify = (uri: vscode.Uri) => {
        const rel = path.relative(realProjectRoot, uri.fsPath).replace(/\\/g, "/");
        if (!isWatchPathExcluded(rel, wsManifest.yscb_root_rel, explicitCache)) {
          for (const pid of providers!) {
            coordinator.scheduleDebounced(pid);
          }
        }
      };
      w.onDidCreate(notify);
      w.onDidChange(notify);
      w.onDidDelete(notify);
      context.subscriptions.push(w);
    }
  };
  for (const vspec of wsManifest.contributes?.views ?? []) registerWatchGlobs(vspec.view_id, vspec.watch_globs);
  for (const sbSpec of wsManifest.contributes?.status_bar ?? []) registerWatchGlobs(`sb:${sbSpec.id}`, sbSpec.watch_globs);
  for (const dSpec of wsManifest.contributes?.diagnostics ?? []) registerWatchGlobs(`diag:${dSpec.id}`, dSpec.watch_globs);

  const offlineSnapshotWatchers: Array<{
    owner: string;
    providerId: string;
    uri: string;
    realPath: string | null;
    lastStat: string | null;
  }> = [];
  const statCachedSnapshot = (entry: { uri: string; realPath: string | null }): string | null => {
    if (entry.realPath) {
      try {
        const st = fs.lstatSync(entry.realPath);
        if (st.isSymbolicLink()) {
          return statOfflineSnapshotKey(entry.uri, sandboxCtx);
        }
        return st.isFile() ? `${st.mtimeMs}:${st.size}` : null;
      } catch {
        return null;
      }
    }
    return statOfflineSnapshotKey(entry.uri, sandboxCtx);
  };
  const registerOfflineSnapshotWatch = (owner: string, providerId: string, uri: string | null | undefined): void => {
    if (!uri) return;
    let realPath: string | null = null;
    try {
      realPath = resolveSandboxedUri(uri, sandboxCtx).realPath;
    } catch {
      realPath = null;
    }
    const entry = { owner, providerId, uri, realPath, lastStat: statOfflineSnapshotKey(uri, sandboxCtx) };
    offlineSnapshotWatchers.push(entry);
    if (!realPath) return;
    try {
      const w = vscode.workspace.createFileSystemWatcher(
        new vscode.RelativePattern(path.dirname(realPath), path.basename(realPath)),
      );
      const notify = () => {
        entry.lastStat = statCachedSnapshot(entry);
        if (rpc.getState() !== "ONLINE") {
          coordinator.scheduleDebounced(providerId);
        }
      };
      w.onDidCreate(notify);
      w.onDidChange(notify);
      w.onDidDelete(notify);
      context.subscriptions.push(w);
    } catch {
      // Invalid watcher safely ignored; offline polling will still stat it
    }
  };
  for (const vspec of wsManifest.contributes?.views ?? []) {
    registerOfflineSnapshotWatch(vspec.owner, vspec.view_id, vspec.offline_snapshot_uri);
  }
  for (const sbSpec of wsManifest.contributes?.status_bar ?? []) {
    registerOfflineSnapshotWatch(sbSpec.owner, `sb:${sbSpec.id}`, sbSpec.offline_snapshot_uri);
  }

  triggerContributedOnly = (): void => {
    for (const v of wsManifest.contributes?.views ?? []) coordinator.triggerNow(v.view_id);
    for (const s of wsManifest.contributes?.status_bar ?? []) coordinator.triggerNow(`sb:${s.id}`);
    for (const d of wsManifest.contributes?.diagnostics ?? []) coordinator.triggerNow(`diag:${d.id}`);
  };

  const triggerAllContributed = (): void => {
    coordinator.triggerNow("builtin:daemon");
    triggerContributedOnly();
  };

  const reconcileHiddenModulesFromDaemon = async (): Promise<void> => {
    if (hiddenSaveInFlight > 0 || rpc.getState() !== "ONLINE") return;
    const seqBefore = hiddenSaveSeq;
    try {
      const reply = await callSelfTrackedTask(
        "core.config.get",
        { module: "vscode-support", key: "hidden_modules" },
        { priority: "background", allowConditional: false },
      );
      if (hiddenSaveInFlight > 0 || hiddenSaveSeq !== seqBefore) return;
      const raw = extractRpcRawValue(reply);
      const val = extractJsonObjectField(raw, "data")?.value;
      if (Array.isArray(val)) {
        const nextSet = new Set(val.filter((x): x is string => typeof x === "string"));
        lastPersistedHiddenModules = new Set(nextSet);
        if (!setsEqual(hiddenModules, nextSet)) {
          hiddenModules = nextSet;
          applyHiddenModules();
        }
      }
    } catch {
      // Non-critical reconciliation; keep manifest-loaded hiddenModules
    }
  };

  rpc.onStateChange(() => {
    const st = rpc.getState();
    if (
      (daemonBusyAction === "starting" && st === "ONLINE") ||
      (daemonBusyAction === "stopping" && st === "SLEEPING")
    ) {
      daemonBusyAction = null;
    }
    if (st === "CONNECTING") {
      updateDaemonStatusBar();
      return;
    }
    if (st === "ONLINE") {
      void reconcileHiddenModulesFromDaemon();
    }
    triggerAllContributed();
  });

  context.subscriptions.push(
    vscode.window.onDidChangeWindowState((winState) => {
      if (!winState.focused) return;
      rpc.tryConnectFromDisk(false);
      triggerAllContributed();
    }),
  );

  const pollMs = Math.max(500, Math.min(30000, wsManifest.status_poll_ms || 2000));
  let unfocusedTickCount = 0;
  const pollHandle = setInterval(() => {
    const connState = rpc.getState();
    const focused = vscode.window.state.focused;
    if (connState === "ONLINE") {
      if (focused) {
        unfocusedTickCount = 0;
        coordinator.triggerNow("builtin:daemon");
      } else {
        unfocusedTickCount += 1;
        // Keep side-by-side unfocused windows live at reduced cadence (zero Idle TTL pollution)
        if (unfocusedTickCount % 2 === 0) {
          coordinator.triggerNow("builtin:daemon");
        }
      }
      return;
    }
    if (connState === "SLEEPING") {
      if (!focused) {
        unfocusedTickCount += 1;
        if (unfocusedTickCount % 3 !== 0) {
          return;
        }
      } else {
        unfocusedTickCount = 0;
      }
      rpc.tryConnectFromDisk(false);
      for (const snap of offlineSnapshotWatchers) {
        if (!isProtectedBuiltinModule(snap.owner) && hiddenModules.has(snap.owner)) {
          continue;
        }
        const nextStat = statCachedSnapshot(snap);
        if (nextStat !== snap.lastStat) {
          snap.lastStat = nextStat;
          coordinator.triggerNow(snap.providerId);
        }
      }
    }
  }, pollMs);
  context.subscriptions.push({ dispose: () => clearInterval(pollHandle) });

  applyHiddenModules();
  if (contribViewHandles.some((h) => h.includeGitChanges)) {
    void initGitObserver();
  }
  rpc.tryConnectFromDisk();
  triggerAllContributed();
}

export function deactivate(): void {}
