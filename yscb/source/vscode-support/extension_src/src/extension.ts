import * as crypto from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";
import * as vscode from "vscode";
import {
  ContributedViewRuntimeSpec,
  DaemonStatusSnapshot,
  JsonObject,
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
  buildSanitizedHumanPtyEnvDelta,
  PythonExecutableResolver,
  resolveSandboxedUri,
  SandboxContext,
} from "./safetyRouter";
import {
  extractJsonObjectField,
  mergePerfTimings,
  readOfflineJsonFile,
  readOfflineSnapshotUri,
  readRecentPerfLogs,
} from "./offlineStore";
import {
  buildDaemonRuntimeNodes,
  isWatchPathExcluded,
  RefreshCoordinator,
  sanitizeViewTree,
} from "./viewCoordinator";
import {
  buildConfigWebviewHtml,
  clearLocalSecretField,
  createHeadlessRunnerFromRouter,
  generateCspNonce,
  loadModuleConfigForGui,
  saveConfigField,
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
    if (Array.isArray(el.action_ids) && el.action_ids.length > 0) {
      const validIds = el.action_ids.filter((id) => this.allowedActionIds.has(id));
      if (validIds.length > 0) {
        item.contextValue = `yscbNode ${validIds.map((id) => `act:${id}`).join(" ")}`;
      }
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

  // Non-blocking hash drift check (never blocks views)
  const checkHashDrift = (): void => {
    const fresh = readOfflineJsonFile<WorkspaceManifest>(wsManifestPath);
    if (!fresh) return;
    const pkgSha = sha256File(path.join(extRoot, "package.json"));
    const distSha = sha256File(path.join(extRoot, "dist", "extension.js"));
    if (
      (pkgSha && pkgSha !== fresh.package_json_sha256) ||
      (distSha && distSha !== fresh.extension_bundle_sha256)
    ) {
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
  const daemonProvider = new YscbTreeProvider();
  const modulesProvider = new YscbTreeProvider();
  const spacesProvider = new YscbTreeProvider();
  context.subscriptions.push(daemonProvider, modulesProvider, spacesProvider);

  const daemonView = vscode.window.createTreeView("yscb.daemonRuntime", { treeDataProvider: daemonProvider });
  const modulesView = vscode.window.createTreeView("yscb.modulesConfig", { treeDataProvider: modulesProvider });
  const spacesView = vscode.window.createTreeView("yscb.tasksAndSpaces", { treeDataProvider: spacesProvider });
  context.subscriptions.push(daemonView, modulesView, spacesView);

  let latestSnap: DaemonStatusSnapshot | null = null;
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
    term.show(false);
    const sub = vscode.window.onDidCloseTerminal((closed) => {
      if (closed !== term) return;
      sub.dispose();
      if (closed.exitStatus && closed.exitStatus.code && closed.exitStatus.code !== 0) {
        void vscode.window.showWarningMessage(`YSCB task '${title}' exited with code ${closed.exitStatus.code}.`);
      }
      coordinator.triggerNow("builtin:daemon");
    });
    context.subscriptions.push(sub);
  };

  const openConfigGui = async (modId: string): Promise<void> => {
    const panel = vscode.window.createWebviewPanel(
      `yscbConfig.${modId}`,
      `YSCB Config: ${modId}`,
      vscode.ViewColumn.Active,
      { enableScripts: true, retainContextWhenHidden: false },
    );
    const nonce = generateCspNonce();
    const initial = await loadModuleConfigForGui({
      modId,
      rpc,
      realProjectRoot,
      realYscbRoot,
      headless,
    });
    panel.webview.html = buildConfigWebviewHtml(nonce, modId, initial);
    panel.webview.onDidReceiveMessage(async (msg: Record<string, unknown>) => {
      try {
        if (msg.type === "loadLocal") {
          const loaded = await loadModuleConfigForGui({
            modId,
            rpc,
            realProjectRoot,
            realYscbRoot,
            loadLocalWhileSleeping: true,
            headless,
          });
          await panel.webview.postMessage({ type: "state", payload: loaded });
        } else if (msg.type === "save" && typeof msg.key === "string") {
          await saveConfigField({
            modId,
            key: msg.key,
            typedValue: msg.value as never,
            local: Boolean(msg.local),
            isSecret: Boolean(msg.isSecret),
            rpc,
            headless,
            onStatus: (text) => void panel.webview.postMessage({ type: "status", text }),
          });
          const refreshed = await loadModuleConfigForGui({ modId, rpc, realProjectRoot, realYscbRoot, headless });
          await panel.webview.postMessage({ type: "state", payload: refreshed });
        } else if (msg.type === "clearSecret" && typeof msg.key === "string") {
          const ok = await vscode.window.showWarningMessage(`Clear local secret '${modId}.${msg.key}'?`, { modal: true }, "Clear");
          if (ok !== "Clear") return;
          await clearLocalSecretField({ modId, key: msg.key, rpc, headless });
          const refreshed = await loadModuleConfigForGui({ modId, rpc, realProjectRoot, realYscbRoot, headless });
          await panel.webview.postMessage({ type: "state", payload: refreshed });
        }
      } catch (err: unknown) {
        const emsg = err instanceof Error ? err.message : String(err);
        await panel.webview.postMessage({ type: "status", text: `Error: ${emsg}` });
      }
    });
  };

  const dispatchCommand = async (cmd: ViewNodeCommand): Promise<void> => {
    try {
      if (cmd.kind === "open_file" && cmd.target_uri) {
        const r = resolveSandboxedUri(cmd.target_uri, sandboxCtx, false);
        if (!r.exists) {
          void vscode.window.showInformationMessage(`File does not exist yet: ${r.relPath}`);
          return;
        }
        const doc = await vscode.workspace.openTextDocument(vscode.Uri.file(r.realPath));
        const ed = await vscode.window.showTextDocument(doc);
        if (typeof cmd.line === "number" && cmd.line >= 1) {
          const pos = new vscode.Position(cmd.line - 1, 0);
          ed.selection = new vscode.Selection(pos, pos);
          ed.revealRange(new vscode.Range(pos, pos));
        }
      } else if (cmd.kind === "open_diff" && cmd.left_uri && cmd.right_uri) {
        const l = resolveSandboxedUri(cmd.left_uri, sandboxCtx, false);
        const r = resolveSandboxedUri(cmd.right_uri, sandboxCtx, false);
        if (!l.exists || !r.exists) {
          void vscode.window.showInformationMessage(`File does not exist yet: ${!l.exists ? l.relPath : r.relPath}`);
          return;
        }
        await vscode.commands.executeCommand("vscode.diff", vscode.Uri.file(l.realPath), vscode.Uri.file(r.realPath), `${l.relPath} ↔ ${r.relPath}`);
      } else if (cmd.kind === "open_config" && cmd.target_module) {
        await openConfigGui(cmd.target_module);
      } else if (cmd.kind === "run_task" && cmd.task_id) {
        openInTerminal(cmd.task_id, buildCliArgvFromTask(cmd.task_id, cmd.args));
      } else if (cmd.kind === "pick_and_run" && cmd.task_id && cmd.pick_arg_key && Array.isArray(cmd.pick_items)) {
        const picked = await vscode.window.showQuickPick(
          cmd.pick_items.map((i) => ({ label: i.label, description: i.description, value: i.value })),
          { placeHolder: cmd.pick_placeholder || "Select option" },
        );
        if (!picked) return;
        const mergedArgs: JsonObject = { ...(cmd.args ?? {}), [cmd.pick_arg_key]: picked.value };
        openInTerminal(cmd.task_id, buildCliArgvFromTask(cmd.task_id, mergedArgs));
      }
    } catch (err: unknown) {
      void vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
    }
  };
  context.subscriptions.push(vscode.commands.registerCommand("yscb._dispatchNodeCommand", dispatchCommand));

  const refreshBuiltins = async (): Promise<void> => {
    if (rpc.getState() === "ONLINE") {
      try {
        latestSnap = await rpc.queryStatus();
      } catch {
        latestSnap = null;
      }
    } else {
      latestSnap = null;
    }
    const baseNodes = buildDaemonRuntimeNodes(rpc.getState(), latestSnap);
    const perfRows = mergePerfTimings(latestSnap?.profiler_summary, readRecentPerfLogs(realYscbRoot));
    if (perfRows.length > 0) {
      baseNodes.push({
        id: "daemon:perf",
        label: `Recent Perf Timings (${perfRows.length})`,
        icon: "dashboard",
        children: perfRows.slice(0, 15).map((r) => ({
          id: `daemon:perf:${r.turn_id}`,
          label: r.task_id,
          description: `${r.duration_ms.toFixed(1)}ms (${r.source})`,
          icon: "graph",
        })),
      });
    }
    daemonProvider.setNodes(baseNodes);

    // Offline-capable Modules & Config tree from .vscode/schemas/config/
    const cfgDir = path.join(realProjectRoot, ".vscode", "schemas", "config");
    let mods: string[] = [];
    try {
      mods = fs.readdirSync(cfgDir).filter((f) => f.endsWith(".schema.json")).map((f) => f.slice(0, -12)).sort();
    } catch {
      mods = ["core"];
    }
    modulesProvider.setNodes(
      mods.map((m) => ({
        id: `mod:${m}`,
        label: m,
        description: "Click to open Config GUI",
        icon: "settings-gear",
        command: { kind: "open_config", target_module: m },
      })),
    );
    spacesProvider.setNodes(
      Object.entries(sandboxCtx.uriMounts).map(([scheme, rel]) => ({
        id: `mount:${scheme}`,
        label: `${scheme}://`,
        description: rel,
        icon: "folder",
      })),
    );
  };

  coordinator.register("builtin:daemon", refreshBuiltins, true);
  daemonView.onDidChangeVisibility((e) => coordinator.setVisible("builtin:daemon", e.visible));

  // Register contributed views, status bars, and diagnostics
  const regContribView = (vspec: ContributedViewRuntimeSpec): void => {
    const allowed = new Set(vspec.item_actions.map((a) => a.id));
    const prov = new YscbTreeProvider(allowed);
    const tv = vscode.window.createTreeView(vspec.view_id, { treeDataProvider: prov });
    context.subscriptions.push(prov, tv);
    const cacheKey = `yscb.viewCache.${vspec.view_id}`;
    const runner = async (): Promise<void> => {
      let resp: ViewTreeResponse | null = null;
      if (rpc.getState() === "ONLINE") {
        try {
          const reply = await rpc.callTask(vspec.provider_task, {}, { priority: "background", allowConditional: false });
          const raw = extractRpcRawValue(reply);
          if (raw && typeof raw === "object" && !Array.isArray(raw)) {
            resp = raw as unknown as ViewTreeResponse;
            await context.workspaceState.update(cacheKey, resp);
          }
        } catch (err: unknown) {
          output.appendLine(`[view:${vspec.view_id}] ${err instanceof Error ? err.message : String(err)}`);
        }
      } else if (vspec.offline_snapshot_uri) {
        resp = readOfflineSnapshotUri<ViewTreeResponse>(vspec.offline_snapshot_uri, sandboxCtx);
      }
      if (!resp) {
        resp = context.workspaceState.get<ViewTreeResponse>(cacheKey) ?? null;
      }
      prov.setNodes(resp ? sanitizeViewTree(resp) : []);
    };
    coordinator.register(vspec.view_id, runner, tv.visible);
    tv.onDidChangeVisibility((e) => coordinator.setVisible(vspec.view_id, e.visible));

    const bindAction = (cmdId: string, act: ViewActionSpec): void => {
      context.subscriptions.push(
        vscode.commands.registerCommand(cmdId, async (node?: ViewNode) => {
          if (act.confirm_message) {
            const ans = await vscode.window.showWarningMessage(act.confirm_message, { modal: true }, "Confirm");
            if (ans !== "Confirm") return;
          }
          const merged: JsonObject = { ...act.default_args, ...(node?.action_args?.[act.id] ?? {}) };
          openInTerminal(act.task_id, buildCliArgvFromTask(act.task_id, merged));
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
    coordinator.register(`sb:${sbSpec.id}`, async () => {
      let badge: StatusBarBadgeResponse | null = null;
      if (rpc.getState() === "ONLINE") {
        try {
          const reply = await rpc.callTask(sbSpec.provider_task, {}, { priority: "background", allowConditional: false });
          const raw = extractRpcRawValue(reply);
          if (raw && typeof raw === "object" && !Array.isArray(raw)) {
            badge = raw as unknown as StatusBarBadgeResponse;
          }
        } catch {
          badge = null;
        }
      } else if (sbSpec.offline_snapshot_uri) {
        badge = readOfflineSnapshotUri<StatusBarBadgeResponse>(sbSpec.offline_snapshot_uri, sandboxCtx);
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
    coordinator.register(`diag:${dSpec.id}`, async () => {
      if (rpc.getState() !== "ONLINE") return;
      try {
        const reply = await rpc.callTask(dSpec.provider_task, {}, { priority: "background", allowConditional: false });
        const raw = extractRpcRawValue(reply);
        const resp = (extractJsonObjectField(raw, "data") ?? raw) as unknown as WorkspaceDiagnosticsResponse | null;
        col.clear();
        if (!resp || !Array.isArray(resp.items)) return;
        const grouped = new Map<string, vscode.Diagnostic[]>();
        for (const it of resp.items) {
          const resolved = resolveSandboxedUri(it.file_uri, sandboxCtx, true);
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
          const arr = grouped.get(resolved.realPath) ?? [];
          arr.push(diag);
          grouped.set(resolved.realPath, arr);
        }
        for (const [fp, list] of grouped.entries()) col.set(vscode.Uri.file(fp), list);
      } catch (err: unknown) {
        output.appendLine(`[diag:${dSpec.id}] ${err instanceof Error ? err.message : String(err)}`);
      }
    });
  }

  // Built-in commands
  context.subscriptions.push(
    vscode.commands.registerCommand("yscb.startDaemon", async () => {
      try {
        await headless.run(["--json", "daemon", "start"], false);
        rpc.tryConnectFromDisk();
      } catch (err: unknown) {
        void vscode.window.showErrorMessage(err instanceof Error ? err.message : String(err));
      }
    }),
    vscode.commands.registerCommand("yscb.reloadDaemon", async () => {
      if (rpc.getState() === "ONLINE") {
        await rpc.sendControl("control_reload", { modules: [] });
        coordinator.triggerNow("builtin:daemon");
      }
    }),
    vscode.commands.registerCommand("yscb.stopDaemon", async () => {
      if (rpc.getState() === "ONLINE") {
        await rpc.sendControl("control_stop", { force: false });
      }
    }),
    vscode.commands.registerCommand("yscb.refreshAll", () => {
      rpc.tryConnectFromDisk();
      coordinator.triggerNow("builtin:daemon");
      for (const v of wsManifest.contributes?.views ?? []) coordinator.triggerNow(v.view_id);
      for (const s of wsManifest.contributes?.status_bar ?? []) coordinator.triggerNow(`sb:${s.id}`);
      for (const d of wsManifest.contributes?.diagnostics ?? []) coordinator.triggerNow(`diag:${d.id}`);
    }),
    vscode.commands.registerCommand("yscb.openConfigGui", async () => {
      const mod = await vscode.window.showInputBox({ prompt: "Module ID to configure", value: "core" });
      if (mod && mod.trim()) await openConfigGui(mod.trim());
    }),
    vscode.commands.registerCommand("yscb.syncWorkspace", () => openInTerminal("vscode.sync", ["vscode", "sync"])),
  );

  // Watch daemon.json & yscb-workspace.json
  const daemonWatcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(path.dirname(daemonJsonPath), "daemon.json"));
  const onDaemonChange = () => rpc.tryConnectFromDisk();
  daemonWatcher.onDidCreate(onDaemonChange);
  daemonWatcher.onDidChange(onDaemonChange);
  daemonWatcher.onDidDelete(onDaemonChange);
  context.subscriptions.push(daemonWatcher);

  const wsWatcher = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(extRoot, "yscb-workspace.json"));
  wsWatcher.onDidChange(() => {
    pyResolver.invalidate();
    checkHashDrift();
  });
  context.subscriptions.push(wsWatcher);

  // Watch globs for contributed views, status_bar badges, and diagnostics with hard exclusions
  const registerWatchGlobs = (providerId: string, globs: readonly string[] | undefined): void => {
    for (const glob of globs ?? []) {
      const explicitCache = glob.includes(".cache");
      const w = vscode.workspace.createFileSystemWatcher(new vscode.RelativePattern(wsFolder, glob));
      const notify = (uri: vscode.Uri) => {
        const rel = path.relative(realProjectRoot, uri.fsPath).replace(/\\/g, "/");
        if (!isWatchPathExcluded(rel, wsManifest.yscb_root_rel, explicitCache)) {
          coordinator.scheduleDebounced(providerId);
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

  const triggerAllContributed = (): void => {
    coordinator.triggerNow("builtin:daemon");
    for (const v of wsManifest.contributes?.views ?? []) coordinator.triggerNow(v.view_id);
    for (const s of wsManifest.contributes?.status_bar ?? []) coordinator.triggerNow(`sb:${s.id}`);
    for (const d of wsManifest.contributes?.diagnostics ?? []) coordinator.triggerNow(`diag:${d.id}`);
  };

  rpc.onStateChange(triggerAllContributed);

  const pollMs = Math.max(500, Math.min(30000, wsManifest.status_poll_ms || 2000));
  const pollHandle = setInterval(() => {
    if (vscode.window.state.focused && rpc.getState() === "ONLINE") {
      coordinator.triggerNow("builtin:daemon");
    }
  }, pollMs);
  context.subscriptions.push({ dispose: () => clearInterval(pollHandle) });

  rpc.tryConnectFromDisk();
  triggerAllContributed();
}

export function deactivate(): void {}
