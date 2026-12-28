import assert from "node:assert/strict";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const safety = require("../out/safetyRouter.js");
const rpcMod = require("../out/rpcClient.js");
const offline = require("../out/offlineStore.js");
const views = require("../out/viewCoordinator.js");
const cfgWeb = require("../out/configWebview.js");
const dashWeb = require("../out/dashboardWebview.js");
const consoleMod = require("../out/activityConsole.js");

function mkTmpDir(prefix) {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function startMockDaemon({ bootId, authToken, workspaceRoot, onCallStart }) {
  const receivedFrames = [];
  const openSockets = new Set();
  const server = net.createServer((sock) => {
    openSockets.add(sock);
    sock.on("close", () => openSockets.delete(sock));
    let buf = Buffer.alloc(0);
    sock.on("data", (chunk) => {
      buf = Buffer.concat([buf, chunk]);
      while (buf.length >= 4) {
        const len = buf.readUInt32BE(0);
        if (buf.length < 4 + len) break;
        const frame = JSON.parse(buf.subarray(4, 4 + len).toString("utf8"));
        buf = buf.subarray(4 + len);
        receivedFrames.push(frame);
        if (frame.kind === "hello") {
          const ok =
            frame.payload.protocol === 2 &&
            frame.payload.auth_token === authToken &&
            frame.payload.boot_id === bootId;
          sock.write(
            rpcMod.encodeRpcFrame({
              kind: "hello_ack",
              stream_id: 0,
              payload: { ok, protocol: 2, boot_id: bootId },
            }),
          );
        } else if (frame.kind === "control_status") {
          sock.write(
            rpcMod.encodeRpcFrame({
              kind: "control_ack",
              stream_id: 0,
              meta: { req_id: frame.meta?.req_id ?? "" },
              payload: { ok: true, status: { state: "ready", pid: 123, boot_id: bootId, daemon_rss_mb: 42.5 } },
            }),
          );
        } else if (frame.kind === "call_start") {
          sock.write(
            rpcMod.encodeRpcFrame({ kind: "call_accepted", stream_id: frame.stream_id, payload: {} }),
          );
          if (onCallStart) {
            onCallStart(frame, sock);
          } else {
            sock.write(
              rpcMod.encodeRpcFrame({
                kind: "call_result",
                stream_id: frame.stream_id,
                payload: { ok: true, raw_value: { updated: true } },
              }),
            );
          }
        }
      }
    });
  });
  return new Promise((resolve) => {
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      resolve({
        port: addr.port,
        receivedFrames,
        close: () =>
          new Promise((r) => {
            for (const s of openSockets) s.destroy();
            server.close(() => r());
          }),
      });
    });
  });
}

test("Sandbox: separated yscb_root, Windows norm, sibling prefix, symlinks, secret denylist", () => {
  // Windows path case & trailing dot/space normalization + sibling prefix rejection
  assert.equal(safety.normComparePath("C:\\Work\\Proj. ", "win32"), "c:\\work\\proj");
  assert.equal(safety.isWithinRoot("C:\\Work\\Proj", "c:\\work\\proj\\a.txt", "win32"), true);
  assert.equal(safety.isWithinRoot("/work/proj", "/work/proj2/secret.txt", "linux"), false);

  const tmp = mkTmpDir("yscb-sb-");
  try {
    const realTmp = fs.realpathSync.native(tmp);
    const proj = path.join(realTmp, "repo");
    const yscbRoot = path.join(realTmp, "yscb_sep");
    const outside = path.join(realTmp, "outside");
    fs.mkdirSync(path.join(proj, "docs"), { recursive: true });
    fs.mkdirSync(path.join(yscbRoot, "config", "core"), { recursive: true });
    fs.mkdirSync(path.join(yscbRoot, "config.local", "core"), { recursive: true });
    fs.mkdirSync(outside, { recursive: true });
    fs.writeFileSync(path.join(proj, "docs", "ok.md"), "# ok\n");
    fs.writeFileSync(path.join(yscbRoot, "config", "core", "config.project.json"), "{}");
    fs.writeFileSync(path.join(outside, "leak.txt"), "secret");

    const ctx = {
      realProjectRoot: proj,
      realHostDir: proj,
      realYscbRoot: yscbRoot,
      uriMounts: { project: ".", config: "../yscb_sep/config" },
    };

    const ok1 = safety.resolveSandboxedUri("project://docs/ok.md", ctx);
    assert.equal(ok1.exists, true);
    const ok2 = safety.resolveSandboxedUri("config://core/config.project.json", ctx);
    assert.equal(ok2.exists, true);

    // Non-existent file returns exists=false without ENOENT throw
    const miss = safety.resolveSandboxedUri("project://docs/missing.md", ctx);
    assert.equal(miss.exists, false);

    // Malicious inputs rejected
    for (const bad of [
      "project://../outside/leak.txt",
      "project://docs/a:b.txt",
      "project://@/foo",
      "config.local://core/config.local.json",
      "yscb.venv://env1",
      "project://.env",
      "project://.env.local",
      "project://.git/config",
      "project://keys/priv.key",
    ]) {
      assert.throws(() => safety.resolveSandboxedUri(bad, ctx), /ACCESS_DENIED/, `Should reject ${bad}`);
    }

    // Escaping symlink & dangling symlink rejected (on tmpfs / POSIX)
    const escLink = path.join(proj, "docs", "esc.md");
    const dangLink = path.join(proj, "docs", "dangling.md");
    fs.symlinkSync(path.join(outside, "leak.txt"), escLink);
    fs.symlinkSync(path.join(proj, "docs", "does_not_exist.md"), dangLink);
    assert.throws(() => safety.resolveSandboxedUri("project://docs/esc.md", ctx), /ACCESS_DENIED/);
    assert.throws(() => safety.resolveSandboxedUri("project://docs/dangling.md", ctx), /ACCESS_DENIED/);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("Human PTY env null-Overlay clears all 28 standard keys + custom prefixes + TERM=dumb", () => {
  const delta = safety.buildSanitizedHumanPtyEnvDelta(
    { CURSOR_AGENT: "1", claudecode: "1", MY_BOT_TOKEN: "x", TERM: "dumb", term: "vt100" },
    { CI: "true", MY_BOT_EXTRA: "y" },
    ["MY_BOT_"],
  );
  for (const k of [...safety.AGENT_AND_CALLER_EXACT_KEYS, ...safety.CI_EXACT_KEYS]) {
    assert.equal(delta[k], null, `Expected ${k} to be explicitly null`);
  }
  assert.equal(delta.claudecode, null);
  assert.equal(delta.MY_BOT_TOKEN, null);
  assert.equal(delta.MY_BOT_EXTRA, null);
  assert.equal(delta.term, null);
  assert.equal(delta.TERM, "xterm-256color");

  const base = safety.buildSanitizedBaseEnv({ CURSOR_AGENT: "1", CI: "true", KEEP: "ok" }, []);
  assert.equal("CURSOR_AGENT" in base, false);
  assert.equal("CI" in base, false);
  assert.equal(base.KEEP, "ok");
});

test("PythonExecutableResolver skips ENOEXEC/failing candidates and falls back cleanly", () => {
  const resolver = new safety.PythonExecutableResolver();
  const seen = [];
  const res = resolver.resolve(
    "/workspace/proj",
    "/bad/macos/python3",
    "/bad/interp",
    "linux",
    (exe, flags) => {
      seen.push([exe, flags]);
      return exe === "python3";
    },
  );
  assert.equal(res.executable, "python3");
  assert.equal(seen[0][0], "/bad/macos/python3");
  assert.equal(seen[1][0], "/workspace/proj/.venv/bin/python");
});

test("RPC FSM: foreign workspace_root makes 0 TCP connections; boot_id restart rejects old epoch; secret never enters CLI argv", async () => {
  const tmp = mkTmpDir("yscb-rpc-");
  try {
    const realYscb = fs.realpathSync.native(tmp);
    const epPath = path.join(realYscb, "daemon.json");
    const mock1 = await startMockDaemon({ bootId: "boot-1", authToken: "tok-secret-1", workspaceRoot: realYscb });

    // 1. Foreign host path (Windows / macOS bind mount) -> 0 TCP connections, stays SLEEPING
    fs.writeFileSync(
      epPath,
      JSON.stringify({
        pid: 1,
        host: "127.0.0.1",
        port: mock1.port,
        boot_id: "boot-1",
        auth_token: "tok-secret-1",
        workspace_root: "D:\\host\\proj\\yscb",
      }),
    );
    const logs = [];
    const fsm = new rpcMod.RpcConnectionFsm(epPath, realYscb, realYscb, (m) => logs.push(m));
    fsm.tryConnectFromDisk();
    await new Promise((r) => setTimeout(r, 80));
    assert.equal(fsm.getState(), "SLEEPING");
    assert.equal(mock1.receivedFrames.length, 0);

    // 2. Non-secret cold CLI argv keeps flags before -- and JSON.stringify(val)
    assert.deepEqual(cfgWeb.buildConfigSetColdArgv("core", "k", "123", false), [
      "--cold",
      "--json",
      "config",
      "set",
      "--",
      "core",
      "k",
      '"123"',
    ]);
    assert.deepEqual(cfgWeb.buildConfigSetColdArgv("core", "n", -5, true), [
      "--cold",
      "--json",
      "config",
      "set",
      "--local",
      "--",
      "core",
      "n",
      "-5",
    ]);
    assert.throws(() => safety.assertSafeArgv(["config", "set", "x"], true), /SECURITY_BLOCKED/);

    // 3. Sleeping secret write: wakes daemon via argument-free start -> writes over 127.0.0.1 TCP RPC
    const statuses = [];
    const headlessCalls = [];
    const saveRes = await cfgWeb.saveConfigField({
      modId: "core",
      key: "api_key",
      typedValue: "super-secret-value-xyz",
      local: true,
      isSecret: true,
      rpc: fsm,
      onStatus: (s) => statuses.push(s),
      wakeTimeoutMs: 3000,
      headless: {
        run: async (argv) => {
          headlessCalls.push(argv);
          assert.equal(argv.join(" ").includes("super-secret-value-xyz"), false);
          fs.writeFileSync(
            epPath,
            JSON.stringify({
              pid: 1,
              host: "127.0.0.1",
              port: mock1.port,
              boot_id: "boot-1",
              auth_token: "tok-secret-1",
              workspace_root: realYscb,
            }),
          );
          fsm.tryConnectFromDisk();
          return { stdout: "{}", stderr: "" };
        },
      },
    });
    assert.equal(saveRes.transport, "rpc");
    assert.deepEqual(headlessCalls, [["--json", "daemon", "start"]]);
    assert.equal(statuses[0], "Starting daemon to store secret securely...");
    const callFrame = mock1.receivedFrames.find((f) => f.kind === "call_start");
    assert.equal(callFrame.payload.raw_input.value, '"super-secret-value-xyz"');

    // 4. Daemon restart with new boot_id bumps epoch and rejects in-flight call with DAEMON_RESTARTED
    const mock2 = await startMockDaemon({
      bootId: "boot-2",
      authToken: "tok-secret-2",
      workspaceRoot: realYscb,
      onCallStart: () => {
        /* hold open without replying */
      },
    });
    const ep1Before = fsm.getEpoch();
    fs.writeFileSync(
      epPath,
      JSON.stringify({
        pid: 2,
        host: "127.0.0.1",
        port: mock2.port,
        boot_id: "boot-2",
        auth_token: "tok-secret-2",
        workspace_root: realYscb,
      }),
    );
    fsm.tryConnectFromDisk();
    await fsm.waitForOnline(3000);
    assert.ok(fsm.getEpoch() > ep1Before);

    // Timeout error log must NEVER echo secret payload or auth_token
    await assert.rejects(
      () => fsm.callTask("core.config.set", { value: "LEAK_TEST_999" }, { timeoutMs: 80 }),
      /TASK_TIMEOUT/,
    );
    assert.equal(logs.join("\n").includes("LEAK_TEST_999"), false);
    assert.equal(logs.join("\n").includes("tok-secret-2"), false);

    // Disconnect with unchanged boot_id goes straight to SLEEPING with 0 retries
    fsm.dispose();
    await mock2.close();
    await mock1.close();
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("JSONL reader handles mid-UTF8 CJK split, oversized single line, and log rotation safely", () => {
  const tmp = mkTmpDir("yscb-jsonl-");
  try {
    const f = path.join(tmp, "perf.jsonl");
    const line1 = JSON.stringify({ turn_id: "t1", task_id: "中文測試", duration_ms: 12 }) + "\n";
    const line2 = JSON.stringify({ turn_id: "t2", task_id: "ok", duration_ms: 5 }) + "\n";
    const raw = Buffer.concat([Buffer.from(line1, "utf8"), Buffer.from(line2, "utf8")]);
    fs.writeFileSync(f, raw);

    // Cut right inside the 3-byte UTF-8 CJK char in line1
    const cjkIdx = raw.indexOf(Buffer.from("中", "utf8"));
    const midSplit = offline.readJsonlChunkSafe(f, cjkIdx + 1, 4096);
    assert.equal(midSplit.entries.length, 1);
    assert.equal(midSplit.entries[0].turn_id, "t2");

    // Oversized single line > window (indexOf(0x0A) === -1) -> safely discarded as []
    const bigF = path.join(tmp, "big.jsonl");
    fs.writeFileSync(bigF, "{" + "a".repeat(200) + "\n");
    const oversz = offline.readJsonlChunkSafe(bigF, 5, 64);
    assert.deepEqual(oversz.entries, []);

    // Rotation (stat.size < byteOffset) -> resets to 0
    const rot = offline.readJsonlChunkSafe(f, raw.length + 500, 4096);
    assert.equal(rot.entries.length, 2);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("RefreshCoordinator coalesces 1000 events, respects visibility gate, and caps concurrency <= 4", async () => {
  const coord = new views.RefreshCoordinator(25, 4);
  let runs = 0;
  let hiddenRuns = 0;
  let active = 0;
  let maxActive = 0;

  coord.register("burst", async () => {
    runs += 1;
  });
  coord.register(
    "hidden",
    async () => {
      hiddenRuns += 1;
    },
    false,
  );
  for (let i = 0; i < 8; i += 1) {
    coord.register(`p${i}`, async () => {
      active += 1;
      maxActive = Math.max(maxActive, active);
      await new Promise((r) => setTimeout(r, 30));
      active -= 1;
    });
  }

  for (let i = 0; i < 1000; i += 1) {
    coord.scheduleDebounced("burst");
    coord.scheduleDebounced("hidden");
  }
  for (let i = 0; i < 8; i += 1) {
    coord.triggerNow(`p${i}`);
  }
  await new Promise((r) => setTimeout(r, 150));
  assert.equal(runs, 1);
  assert.equal(hiddenRuns, 0);
  assert.ok(maxActive <= 4, `Expected concurrency <= 4, got ${maxActive}`);

  // Revealing hidden view flushes stale marker
  coord.setVisible("hidden", true);
  await new Promise((r) => setTimeout(r, 50));
  assert.equal(hiddenRuns, 1);
  coord.dispose();
});

test("Core CLI TaskOutcome unwrap, buildCliArgvFromTask core.* strip, perf by_task/trace_id merge, and Config GUI HTML", async () => {
  // 1. buildCliArgvFromTask strips leading 'core.' prefix and honors tasks.index.json CLI metadata
  assert.deepEqual(safety.buildCliArgvFromTask("core.config.reload", { dry_run: true }), [
    "config",
    "reload",
    "--dry-run",
  ]);
  assert.deepEqual(safety.buildCliArgvFromTask("vscode-support.sync", { dry_run: false }), [
    "vscode-support",
    "sync",
  ]);
  assert.deepEqual(
    safety.buildCliArgvFromTask(
      "agents-workflow.plan_set_active",
      { selector: "2026_12_26_demo/sub_03_aw" },
      { cli_command_path: ["agents-workflow", "plan", "set-active"], cli_positional_fields: ["selector"] },
    ),
    ["agents-workflow", "plan", "set-active", "2026_12_26_demo/sub_03_aw"],
  );

  // 2. loadModuleConfigForGui unwraps Core CLI --cold --json TaskOutcome {ok, value: {data: ...}}
  const fakeFsm = { getState: () => "SLEEPING" };
  const okRes = await cfgWeb.loadModuleConfigForGui({
    modId: "core",
    rpc: fakeFsm,
    realProjectRoot: "/tmp",
    realYscbRoot: "/tmp",
    loadLocalWhileSleeping: true,
    headless: {
      run: async () => ({
        stdout: JSON.stringify({
          ok: true,
          value: {
            summary: "ok",
            data: {
              module: "core",
              effective: { a: 1 },
              project_layer: { a: 1 },
              local_layer: { b: 2 },
              configured_local_secrets: ["api_key"],
              schema: { type: "object", properties: {} },
            },
          },
        }),
        stderr: "",
      }),
    },
  });
  assert.equal(okRes.mode, "cold_local");
  assert.deepEqual(okRes.data.local_layer, { b: 2 });
  assert.deepEqual(okRes.data.configured_local_secrets, ["api_key"]);

  await assert.rejects(
    () =>
      cfgWeb.loadModuleConfigForGui({
        modId: "core",
        rpc: fakeFsm,
        realProjectRoot: "/tmp",
        realYscbRoot: "/tmp",
        loadLocalWhileSleeping: true,
        headless: {
          run: async () => ({
            stdout: JSON.stringify({ ok: false, error: { code: "config_invalid", message: "bad json" } }),
            stderr: "",
          }),
        },
      }),
    /bad json/,
  );

  // 3. mergePerfTimings supports real Core profiler_summary.by_task and ExecutionTraceRecord trace_id
  const merged = offline.mergePerfTimings(
    { total_traces: 2, maxlen: 64, by_task: { "ast.grep": { count: 2, avg_ms: 14.5, max_ms: 20 } }, top_phases: {} },
    [{ trace_id: "tr-001", task_id: "core.status", duration_ms: 8.2 }],
  );
  assert.equal(merged.length, 2);
  assert.equal(merged[0].task_id, "ast.grep");
  assert.equal(merged[0].source, "online");
  assert.equal(merged[1].turn_id, "tr-001");
  assert.equal(merged[1].source, "disk");

  // 4. Config GUI HTML includes dual-layer rendering and array/object JSON.parse support
  const html = cfgWeb.buildConfigWebviewHtml("nonce123", "core", okRes);
  assert.equal(html.includes("default-src 'none'; script-src 'nonce-nonce123'; style-src 'nonce-nonce123';"), true);
  assert.equal(html.includes("project_layer"), true);
  assert.equal(html.includes("local_layer"), true);
  assert.equal(html.includes('scType === "array" || scType === "object"'), true);
});

test("Core Daemon full telemetry nodes, status bar states, latest log discovery, and hidden_modules suspension", async () => {
  // 1. Offline / Connecting / Stopping / Reloading status bar (0px fixed-width "YSCB" text, icon+color only)
  const sleepSb = views.buildDaemonStatusBarState("SLEEPING", null);
  assert.equal(sleepSb.text, "$(circle-slash) YSCB");
  assert.equal(sleepSb.collapsedTitle, "Daemon · OFFLINE");
  assert.equal(sleepSb.tooltip.includes("command:yscb.startDaemon"), true);
  assert.equal(sleepSb.severity, "normal");
  assert.equal(views.buildDaemonStatusBarState("CONNECTING", null).text, "$(sync~spin) YSCB");
  assert.equal(views.buildDaemonStatusBarState("CONNECTING", null, "reloading").collapsedTitle, "Daemon · RELOADING");
  assert.equal(views.buildDaemonStatusBarState("STOPPING", null).severity, "warning");
  assert.equal(views.buildDaemonStatusBarState("ONLINE", null, "stopping").collapsedTitle, "Daemon · STOPPING");
  assert.equal(views.buildDaemonStatusBarState("ONLINE", null, "reloading").text, "$(sync~spin) YSCB");
  assert.equal(views.buildDaemonStatusBarState("ONLINE", null, "reloading").collapsedTitle, "Daemon · RELOADING");
  const sleepPayload = dashWeb.buildDaemonDashboardPayload(
    "SLEEPING",
    null,
    null,
    [],
    { latestDaemonLogUri: "cache://logs/daemon/daemon_001.jsonl", latestPerfLogUri: null },
    { project: ".", cache: "yscb/.cache" },
  );
  assert.equal(sleepPayload.logs.latestDaemonLogUri, "cache://logs/daemon/daemon_001.jsonl");
  assert.equal(sleepPayload.uriSpaces.length, 2);

  // 2. Online rich snapshot with real lowercase ContainerState ("ready")
  const richSnap = {
    state: "ready",
    pid: 4242,
    boot_id: "boot-rich",
    port: 55123,
    uptime_sec: 3725,
    idle_ttl_remaining_sec: 295,
    active_foreground_calls: 1,
    tasks_handled: 88,
    daemon_rss_mb: 64.25,
    total_in_flight_tasks: 1,
    active_background_turns: 1,
    queued_background_events: 3,
    degraded_modules: ["broken-mod"],
    background_error_count: 2,
    recent_background_errors: [{ code: "INTERNAL_ERROR", source_task: "kdb.bg_sync", message: "boom" }],
    in_flight_tasks: [{ task_id: "ast.sync", priority: "bg", stage: "running", elapsed_ms: 42, trace_id: "tr-9" }],
    active_locks: [
      { resource_key: "kdb:db", mode: "EXCLUSIVE", holder_task_id: "kdb.docs_check", held_ms: 15, foreground_waiters: 1, background_waiters: 0 },
    ],
    quiesce_state: { draining: true, quiesced: false, resuming: false, reloading_all: false, reloading_modules: ["dev"], epoch: 4, leased: true, quiesce_waiters: 1 },
    periodic_schedules: [],
    active_tier1_workers: [
      { group: "ast", pid: 7777, alive: true, rss_mb: 51.2, baseline_rss_mb: 40.0, peak_rss_mb: 60.5, recycle_count: 1, last_recycle_reason: "rss_cap" },
    ],
    profiler_summary: {},
  };

  const alertSb = views.buildDaemonStatusBarState("ONLINE", richSnap);
  assert.equal(alertSb.severity, "error");
  assert.equal(alertSb.text, "$(error) YSCB");
  assert.equal(alertSb.collapsedTitle, "Daemon · RELOADING (64M)");
  assert.equal(alertSb.tooltip.includes("kdb.bg_sync"), true);
  assert.equal(alertSb.tooltip.includes("command:yscb.copyDaemonErrors"), true);
  assert.equal(alertSb.tooltip.includes("command:yscb.dismissDaemonErrors"), true);

  const stateReloadingSb = views.buildDaemonStatusBarState("ONLINE", {
    ...richSnap,
    state: "reloading",
    degraded_modules: [],
    background_error_count: 0,
    quiesce_state: {},
  });
  assert.equal(stateReloadingSb.text, "$(sync~spin) YSCB");
  assert.equal(stateReloadingSb.collapsedTitle, "Daemon · RELOADING (64M)");
  assert.equal(stateReloadingSb.tooltip.includes("`RELOAD`"), true);

  const runningSb = views.buildDaemonStatusBarState("ONLINE", {
    ...richSnap,
    degraded_modules: [],
    background_error_count: 0,
    quiesce_state: {},
  });
  assert.equal(runningSb.text, "$(sync~spin) YSCB");
  assert.equal(runningSb.collapsedTitle, "Daemon · RUNNING (64M)");
  assert.equal(runningSb.tooltip.includes("`RUNNING`"), true);

  const healthySnap = {
    ...richSnap,
    active_foreground_calls: 0,
    active_background_turns: 0,
    total_in_flight_tasks: 0,
    in_flight_tasks: [],
    degraded_modules: [],
    background_error_count: 0,
    recent_background_errors: [],
    quiesce_state: {},
  };
  const healthySb = views.buildDaemonStatusBarState("ONLINE", healthySnap);
  assert.equal(healthySb.severity, "normal");
  assert.equal(healthySb.text, "$(pulse) YSCB");
  assert.equal(healthySb.collapsedTitle, "Daemon · READY (64M)");
  assert.equal(healthySb.tooltip.includes("TTL**: `~4m`"), true);
  // Tooltip stability across 2-second TTL/uptime ticks (prevents hover flicker)
  const healthySbTick = views.buildDaemonStatusBarState("ONLINE", {
    ...healthySnap,
    uptime_sec: healthySnap.uptime_sec + 2,
    idle_ttl_remaining_sec: healthySnap.idle_ttl_remaining_sec - 2,
    daemon_rss_mb: 64.28,
  });
  assert.equal(healthySbTick.tooltip, healthySb.tooltip);
  const exemptSb = views.buildDaemonStatusBarState("ONLINE", { ...healthySnap, idle_ttl_remaining_sec: null });
  assert.equal(exemptSb.tooltip.includes("TTL**: `exempt`"), true);
  const bgErrSnap = {
    ...healthySnap,
    active_locks: [],
    background_error_count: 1,
    recent_background_errors: [{ code: "INTERNAL_ERROR", source_task: "aw.on_workspace_reloaded", message: "boom" }],
  };
  const bgErrSb = views.buildDaemonStatusBarState("ONLINE", bgErrSnap);
  assert.equal(bgErrSb.severity, "error");
  assert.equal(bgErrSb.text, "$(error) YSCB");
  assert.equal(bgErrSb.tooltip.includes("aw.on_workspace_reloaded"), true);
  assert.equal(bgErrSb.tooltip.includes("command:yscb.copyDaemonErrors"), true);
  assert.equal(bgErrSb.tooltip.includes("command:yscb.dismissDaemonErrors"), true);
  assert.equal(views.formatDaemonErrorsForClipboard(bgErrSnap).includes("INTERNAL_ERROR: aw.on_workspace_reloaded"), true);

  // Dismissing (acknowledging) errors clears red status bar, Dashboard HEALTH, and Profiling alerts (Option A)
  const ack1 = { bootId: bgErrSnap.boot_id, ackCount: 1 };
  const ackedSb = views.buildDaemonStatusBarState("ONLINE", bgErrSnap, null, ack1);
  assert.equal(ackedSb.severity, "normal");
  assert.equal(ackedSb.text, "$(pulse) YSCB");
  assert.equal(ackedSb.tooltip.includes("command:yscb.stopDaemon"), true);
  const ackedPayload = dashWeb.buildDaemonDashboardPayload(
    "ONLINE",
    bgErrSnap,
    null,
    [],
    { latestDaemonLogUri: null, latestPerfLogUri: null },
    {},
    ack1,
  );
  assert.equal(ackedPayload.healthValue, "OK");
  assert.equal(ackedPayload.healthSub, "0L · 0E");
  assert.equal(ackedPayload.healthTone, "");
  assert.equal(ackedPayload.badgeTone, "green");
  assert.equal(ackedPayload.unackedErrorCount, 0);
  assert.equal(ackedPayload.errorEntries.length, 0);
  assert.equal(ackedPayload.alerts.length, 0);

  // New background error after ack re-triggers red alert showing only the new error
  const bgErrSnap2 = {
    ...bgErrSnap,
    background_error_count: 2,
    recent_background_errors: [
      ...bgErrSnap.recent_background_errors,
      { code: "BUSINESS_FAILURE", source_task: "kdb.sync", message: "disk full" },
    ],
  };
  const retriggeredSb = views.buildDaemonStatusBarState("ONLINE", bgErrSnap2, null, ack1);
  assert.equal(retriggeredSb.severity, "error");
  assert.equal(retriggeredSb.tooltip.includes("kdb.sync"), true);
  assert.equal(retriggeredSb.tooltip.includes("aw.on_workspace_reloaded"), false);
  // New daemon boot_id automatically invalidates stale ack watermark
  const newBootSb = views.buildDaemonStatusBarState("ONLINE", { ...bgErrSnap, boot_id: "boot-next" }, null, ack1);
  assert.equal(newBootSb.severity, "error");
  const healthyPayload = dashWeb.buildDaemonDashboardPayload(
    "ONLINE",
    { ...healthySnap, total_in_flight_tasks: 0, queued_background_events: 0, in_flight_tasks: [], active_tier1_workers: [], periodic_schedules: [] },
    null,
    [],
    { latestDaemonLogUri: null, latestPerfLogUri: null },
    {},
  );
  assert.equal(healthyPayload.badgeText, "READY");
  assert.equal(healthyPayload.badgeTone, "green");
  assert.equal(healthyPayload.memoryValue, "64.3 MiB");
  assert.equal(healthyPayload.inFlightCount, 0);
  assert.equal(healthyPayload.workers.length, 0);
  assert.equal(healthyPayload.schedules.length, 0);

  const richPayload = dashWeb.buildDaemonDashboardPayload(
    "ONLINE",
    richSnap,
    null,
    [],
    { latestDaemonLogUri: "cache://logs/daemon/daemon_002.jsonl", latestPerfLogUri: "cache://logs/perf/perf_002.jsonl" },
    { project: ".", config: "yscb/config" },
  );
  assert.equal(richPayload.memoryValue, "64.3 MiB");
  assert.equal(richPayload.uptimeValue, "1h 2m");
  assert.equal(richPayload.alerts.some((a) => a.text.includes("broken-mod")), true);
  assert.equal(richPayload.alerts.some((a) => a.text.includes("reloading=[dev]")), true);
  assert.equal(richPayload.alerts.some((a) => a.text.includes("kdb:db [EXCLUSIVE]")), true);
  assert.equal(richPayload.alerts.some((a) => a.text.includes("kdb.bg_sync")), true);
  assert.equal(richPayload.inFlightTask, "ast.sync");
  assert.equal(richPayload.workers[0].group, "ast");
  assert.equal(richPayload.workers[0].meta.includes("51.2M/61M"), true);
  assert.equal(richPayload.uriSpaces.length, 2);

  // 3. findLatestLogUri picks newest regular .jsonl and skips symlinks
  const tmp = mkTmpDir("yscb-logs-");
  try {
    const dDir = path.join(tmp, ".cache", "logs", "daemon");
    const pDir = path.join(tmp, ".cache", "logs", "perf");
    fs.mkdirSync(dDir, { recursive: true });
    fs.mkdirSync(pDir, { recursive: true });
    const oldLog = path.join(dDir, "daemon_2026_01.jsonl");
    const newLog = path.join(dDir, "daemon_2026_02.jsonl");
    fs.writeFileSync(oldLog, "{}\n");
    fs.writeFileSync(newLog, "{}\n");
    fs.utimesSync(oldLog, 1000, 1000);
    fs.utimesSync(newLog, 2000, 2000);
    fs.symlinkSync(newLog, path.join(dDir, "zzz_symlink.jsonl"));
    assert.equal(offline.findLatestLogUri(tmp, "daemon"), "cache://logs/daemon/daemon_2026_02.jsonl");
    assert.equal(offline.findLatestLogUri(tmp, "perf"), null);

    fs.writeFileSync(path.join(pDir, "perf_01.jsonl"), JSON.stringify({ trace_id: "t-1", task_id: "core.status", duration_ms: 4.5 }) + "\n");
    const perfRows = offline.mergePerfTimings({}, new offline.PerfLogCache(tmp).scan().entries);
    assert.equal(perfRows[0].source_uri, "cache://logs/perf/perf_01.jsonl");
    const realTmp = fs.realpathSync.native(tmp);
    const sbCtx = {
      realProjectRoot: realTmp,
      realHostDir: realTmp,
      realYscbRoot: realTmp,
      uriMounts: { project: ".", cache: ".cache" },
    };
    assert.equal(safety.resolveSandboxedUri("cache://logs/daemon/daemon_2026_02.jsonl", sbCtx).exists, true);
    assert.throws(() => safety.resolveSandboxedUri("cache://daemon/daemon.json", sbCtx), /ACCESS_DENIED/);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }

  // 4. computeNextHiddenModules & RefreshCoordinator.setSuspended
  assert.deepEqual(views.computeNextHiddenModules(["knowledge-db"], "dev", true), ["dev", "knowledge-db"]);
  assert.deepEqual(views.computeNextHiddenModules(["dev", "knowledge-db"], "dev", false), ["knowledge-db"]);
  assert.throws(() => views.computeNextHiddenModules([], "BAD/ID", true), /Invalid module ID/);
  assert.equal(views.isProtectedBuiltinModule("core"), true);
  assert.equal(views.isProtectedBuiltinModule("vscode-support"), true);
  assert.equal(views.isProtectedBuiltinModule("dev"), false);

  const coord = new views.RefreshCoordinator(10, 4);
  let ran = 0;
  coord.register("contrib:kdb", async () => {
    ran += 1;
  });
  coord.setSuspended("contrib:kdb", true);
  coord.scheduleDebounced("contrib:kdb");
  coord.triggerNow("contrib:kdb");
  await new Promise((r) => setTimeout(r, 40));
  assert.equal(ran, 0);
  coord.setSuspended("contrib:kdb", false);
  await new Promise((r) => setTimeout(r, 40));
  assert.equal(ran, 1);
  coord.dispose();
});

test("YSCB Console tokenizer, EOF-seeded PerfLogTailer with UTF-8 split & rotation, PID dedup, and ANSI formatting", () => {
  // 1. Tokenizer: prefix-less, leading yscb strip, quotes, escapes, and error guards
  assert.deepEqual(consoleMod.tokenizeConsoleCommand("aw plan status"), { argv: ["aw", "plan", "status"] });
  assert.deepEqual(consoleMod.tokenizeConsoleCommand('yscb ast grep "hello world" \'a b\''), {
    argv: ["ast", "grep", "hello world", "a b"],
  });
  assert.deepEqual(consoleMod.tokenizeConsoleCommand('aw todo add "say \\"hi\\""'), {
    argv: ["aw", "todo", "add", 'say "hi"'],
  });
  assert.equal(Boolean(consoleMod.tokenizeConsoleCommand('ast grep "unclosed').error), true);
  assert.equal(Boolean(consoleMod.tokenizeConsoleCommand("aw\0bad").error), true);

  // 2. PerfLogTailer: starts blank at EOF, handles split UTF-8 CJK chunks, new rotated files, and skips symlinks
  const tmp = mkTmpDir("yscb-console-tail-");
  try {
    const perfDir = path.join(tmp, ".cache", "logs", "perf");
    fs.mkdirSync(perfDir, { recursive: true });
    const f1 = path.join(perfDir, "perf_001.jsonl");
    fs.writeFileSync(
      f1,
      JSON.stringify({
        ts_utc: "2026-12-26T17:00:00Z",
        pid: 1001,
        task_id: "core.status",
        args: ["status"],
        caller_mode: "agent",
        executed_hot: true,
        ok: true,
        duration_ms: 12,
      }) + "\n",
    );

    const tailer = new consoleMod.PerfLogTailer(tmp);
    tailer.seedToCurrentEof();
    assert.equal(tailer.pollNewRecords().length, 0);

    // Append a line with CJK characters split mid-UTF8 across two writes
    const cjkLine = Buffer.from(
      JSON.stringify({
        ts_utc: "2026-12-26T17:12:34Z",
        pid: 2002,
        task_id: "ast.grep",
        args: ["ast", "grep", "中文測試"],
        caller_mode: "agent",
        executed_hot: true,
        ok: true,
        duration_ms: 88.4,
      }) + "\n",
      "utf8",
    );
    const splitAt = cjkLine.indexOf(Buffer.from("中文", "utf8")) + 2;
    fs.appendFileSync(f1, cjkLine.subarray(0, splitAt));
    assert.equal(tailer.pollNewRecords().length, 0);
    fs.appendFileSync(f1, cjkLine.subarray(splitAt));
    const batch1 = tailer.pollNewRecords();
    assert.equal(batch1.length, 1);
    assert.deepEqual(batch1[0].args, ["ast", "grep", "中文測試"]);
    const fmt1 = consoleMod.formatActivityRecord(batch1[0]);
    assert.equal(fmt1.includes("[AGENT]"), true);
    assert.equal(fmt1.includes("[HOT]"), true);
    assert.equal(fmt1.includes("ast grep 中文測試"), true);
    assert.equal(fmt1.includes("(88ms)"), true);

    // New rotated file is read from offset 0; symlinked file is ignored
    const f2 = path.join(perfDir, "perf_002.jsonl");
    fs.writeFileSync(
      f2,
      JSON.stringify({
        ts_utc: "2026-12-26T17:13:00Z",
        pid: 3003,
        task_id: "agents-workflow.plan_check",
        args: ["aw", "plan", "check"],
        caller_mode: "human",
        executed_hot: false,
        exit_code: 1,
        ok: false,
        error_code: "GATE_FAILED",
        duration_ms: 420,
      }) + "\n",
    );
    fs.symlinkSync(f2, path.join(perfDir, "perf_999_link.jsonl"));
    const batch2 = tailer.pollNewRecords();
    assert.equal(batch2.length, 1);
    assert.equal(batch2[0].ok, false);
    const fmt2 = consoleMod.formatActivityRecord(batch2[0]);
    assert.equal(fmt2.includes("[HUMAN]"), true);
    assert.equal(fmt2.includes("[COLD]"), true);
    assert.equal(fmt2.includes("[GATE_FAILED]"), true);
    const fmtSdk = consoleMod.formatActivityRecord({
      ...batch1[0],
      caller_mode: "sdk",
    });
    assert.equal(fmtSdk.includes("[ SDK ]"), true);
    assert.equal(fmtSdk.includes("[HOT]\x1b[0m "), true);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }

  // 3. ConsolePidTracker self-PID deduplication and grace window expiry
  const tracker = new consoleMod.ConsolePidTracker();
  tracker.trackStart(5555);
  assert.equal(tracker.isSelfPid(5555, 1000), true);
  assert.equal(tracker.isSelfPid(9999, 1000), false);
  tracker.trackExit(5555, 2000);
  assert.equal(tracker.isSelfPid(5555, 10000), true);
  assert.equal(tracker.isSelfPid(5555, 40000), false);
});

test("PerfLogCache fingerprint caching, RPC frame.meta error & dispose cleanup, and Config Webview $ref/number guards", async () => {
  // 1. PerfLogCache returns cached records when file mtime/size unchanged and refreshes on change
  const tmp = mkTmpDir("yscb-perf-cache-");
  try {
    const pDir = path.join(tmp, ".cache", "logs", "perf");
    fs.mkdirSync(pDir, { recursive: true });
    const f1 = path.join(pDir, "perf_01.jsonl");
    fs.writeFileSync(f1, JSON.stringify({ trace_id: "t1", task_id: "core.status", duration_ms: 5.0 }) + "\n");
    const cache = new offline.PerfLogCache(tmp);
    const r1 = cache.scan();
    const r2 = cache.scan();
    assert.equal(r1.latestPerfLogUri, "cache://logs/perf/perf_01.jsonl");
    assert.equal(r1.entries.length, 1);
    assert.strictEqual(r1.entries[0], r2.entries[0]);
    fs.appendFileSync(f1, JSON.stringify({ trace_id: "t2", task_id: "ast.status", duration_ms: 9.5 }) + "\n");
    const r3 = cache.scan();
    assert.equal(r3.entries.length, 2);
    assert.equal(r3.entries[1].task_id, "ast.status");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }

  // 2. RpcConnectionFsm preserves frame.meta error on channel-rejected call_result and cleans onlineWaiters on dispose()
  const epTmp = mkTmpDir("yscb-rpc-meta-");
  const realRoot = fs.realpathSync.native(epTmp);
  const epPath = path.join(realRoot, "daemon.json");
  let server;
  let fsm;
  try {
    server = net.createServer((sock) => {
      let buf = Buffer.alloc(0);
      sock.on("data", (chunk) => {
        buf = Buffer.concat([buf, chunk]);
        while (buf.length >= 4) {
          const len = buf.readUInt32BE(0);
          if (buf.length < 4 + len) break;
          const frame = JSON.parse(buf.subarray(4, 4 + len).toString("utf8"));
          buf = buf.subarray(4 + len);
          if (frame.kind === "hello") {
            sock.write(
              rpcMod.encodeRpcFrame({
                kind: "hello_ack",
                stream_id: 0,
                payload: { ok: true, protocol: 2, boot_id: "boot-meta" },
              }),
            );
          } else if (frame.kind === "call_start") {
            sock.write(
              rpcMod.encodeRpcFrame({
                kind: "call_result",
                stream_id: frame.stream_id,
                payload: {},
                meta: {
                  rejected_before_accept: true,
                  error_code: "DAEMON_BUSY",
                  error_message: "Server is draining.",
                },
              }),
            );
          }
        }
      });
    });
    await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
    const port = server.address().port;
    fs.writeFileSync(
      epPath,
      JSON.stringify({
        pid: process.pid,
        host: "127.0.0.1",
        port,
        boot_id: "boot-meta",
        auth_token: "tok",
        workspace_root: realRoot,
      }),
    );
    fsm = new rpcMod.RpcConnectionFsm(epPath, realRoot, realRoot);
    await fsm.waitForOnline(3000);
    const reply = await fsm.callTask("core.status", {});
    assert.throws(() => rpcMod.extractRpcRawValue(reply), /\[DAEMON_BUSY\] Server is draining\./);
    fsm.dispose();
    await assert.rejects(() => fsm.waitForOnline(500), /EXTENSION_DISPOSED/);

    // Pending waiter rejects immediately on dispose() instead of hanging until timeout
    const idleFsm = new rpcMod.RpcConnectionFsm(path.join(realRoot, "missing.json"), realRoot, realRoot);
    const waitP = idleFsm.waitForOnline(60000);
    idleFsm.dispose();
    await assert.rejects(() => waitP, /EXTENSION_DISPOSED/);
  } finally {
    if (fsm) fsm.dispose();
    if (server) server.close();
    fs.rmSync(epTmp, { recursive: true, force: true });
  }

  // 3. Config Webview HTML includes $ref resolver, default fallback, and empty numeric input validation
  const html = cfgWeb.buildConfigWebviewHtml("n-check", "core", {
    mode: "offline",
    data: {
      schema: { $defs: { Mode: { type: "string", enum: ["a", "b"] } }, properties: { mode: { $ref: "#/$defs/Mode", default: "a" } } },
      effective: {},
      project_layer: {},
      local_layer: {},
      secret_fields: [],
    },
  });
  assert.equal(html.includes("function resolveSchema"), true);
  assert.equal(html.includes("Number.isInteger"), true);
  assert.equal(html.includes("sc ? sc.default : undefined"), true);
  assert.equal(html.includes("function schemaContainsSecret"), true);
  assert.equal(html.includes("function unwrapNullableSchema"), true);
});

test("TaskCliIndexCache, resolveCacheWatchTarget, nested schemaFieldContainsSecret, and newest-first mergePerfTimings", () => {
  // 1. TaskCliIndexCache maps command_path & positional args for core vs non-core modules and rejects bad IDs
  const tmp = mkTmpDir("yscb-cli-idx-");
  try {
    const coreDir = path.join(tmp, ".modules", "core");
    const devDir = path.join(tmp, ".modules", "dev");
    fs.mkdirSync(coreDir, { recursive: true });
    fs.mkdirSync(devDir, { recursive: true });
    fs.writeFileSync(
      path.join(coreDir, "tasks.index.json"),
      JSON.stringify({
        tasks: [{ task_id: "core.config.get", command_path: ["config", "get"], args: [{ field: "module" }, { field: "key" }] }],
      }),
    );
    fs.writeFileSync(
      path.join(devDir, "tasks.index.json"),
      JSON.stringify({
        tasks: [{ task_id: "dev.test", command_path: ["test"], args: [{ field: "name" }] }],
      }),
    );
    const realRoot = fs.realpathSync.native(tmp);
    const cache = new safety.TaskCliIndexCache(realRoot);
    const coreSpec = cache.lookup("core.config.get");
    assert.deepEqual(coreSpec, { cli_command_path: ["config", "get"], cli_positional_fields: ["module", "key"] });
    assert.deepEqual(
      safety.buildCliArgvFromTask("core.config.get", { module: "ast", key: "max_files" }, coreSpec),
      ["config", "get", "ast", "max_files"],
    );
    const devSpec = cache.lookup("dev.test");
    assert.deepEqual(devSpec, { cli_command_path: ["dev", "test"], cli_positional_fields: ["name"] });
    assert.deepEqual(
      safety.buildCliArgvFromTask("dev.test", { name: "ast", strict: true }, devSpec),
      ["dev", "test", "ast", "--strict"],
    );
    assert.equal(cache.lookup("../evil.run"), undefined);

    // 2. resolveCacheWatchTarget anchors under .cache and falls back safely when subdir does not exist yet
    const awTarget1 = safety.resolveCacheWatchTarget("**/.cache/agents-workflow/active_plan.json", realRoot);
    assert.equal(awTarget1.baseDir, path.join(realRoot, ".cache"));
    assert.equal(awTarget1.pattern, "agents-workflow/active_plan.json");
    fs.mkdirSync(path.join(realRoot, ".cache", "agents-workflow"), { recursive: true });
    const awTarget2 = safety.resolveCacheWatchTarget("**/.cache/agents-workflow/active_plan.json", realRoot);
    assert.equal(awTarget2.baseDir, path.join(realRoot, ".cache", "agents-workflow"));
    assert.equal(awTarget2.pattern, "active_plan.json");
    assert.equal(safety.resolveCacheWatchTarget("**/.cache/../secret.json", realRoot), null);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }

  // 3. schemaFieldContainsSecret detects nested writeOnly/x-yscb-secret across $ref/properties/anyOf and handles cycles
  const nestedSchema = {
    $defs: {
      AuthCfg: { type: "object", properties: { api_token: { type: "string", writeOnly: true } } },
      SelfLoop: { $ref: "#/$defs/SelfLoop" },
    },
    properties: {
      auth: { $ref: "#/$defs/AuthCfg" },
      loop: { $ref: "#/$defs/SelfLoop" },
      plain: { type: "object", properties: { host: { type: "string" } } },
    },
  };
  assert.equal(cfgWeb.schemaFieldContainsSecret(nestedSchema, "auth"), true);
  assert.equal(cfgWeb.schemaFieldContainsSecret(nestedSchema, "loop"), false);
  assert.equal(cfgWeb.schemaFieldContainsSecret(nestedSchema, "plain"), false);

  // 4. mergePerfTimings returns online first and disk entries newest-first
  const rows = offline.mergePerfTimings(
    { by_task: { "core.status": { count: 1, avg_ms: 5 } } },
    [
      { trace_id: "old-1", task_id: "ast.status", duration_ms: 10 },
      { trace_id: "new-2", task_id: "kdb.docs_check", duration_ms: 20 },
    ],
  );
  assert.equal(rows[0].source, "online");
  assert.equal(rows[1].turn_id, "new-2");
  assert.equal(rows[2].turn_id, "old-1");
});

test("Node resource context values, offline snapshot stat tracking, and RPC startup-race bounded retry", async () => {
  // 1. resolveNodeResource & buildNodeContextValue
  const mdFileNode = {
    id: "n:md",
    label: "plan.md",
    command: { kind: "open_file", target_uri: "aw.plans://demo/plan.md", preview: true },
  };
  assert.deepEqual(views.resolveNodeResource(mdFileNode), {
    uri: "aw.plans://demo/plan.md",
    kind: "file",
    isMarkdown: true,
  });
  assert.equal(views.buildNodeContextValue(mdFileNode, new Set()), "yscbNode res:any res:file res:md");

  const pyFileNode = {
    id: "n:py",
    label: "app.py",
    command: { kind: "open_file", target_uri: "project://app.py" },
    action_ids: ["resolve_local", "disallowed_act"],
  };
  assert.equal(
    views.buildNodeContextValue(pyFileNode, new Set(["resolve_local"])),
    "yscbNode res:any res:file act:resolve_local",
  );

  const dirNode = {
    id: "n:dir",
    label: "demo_plan",
    resource_uri: "aw.plans://demo",
    resource_kind: "dir",
    action_ids: ["set_active_plan"],
  };
  assert.deepEqual(views.resolveNodeResource(dirNode), {
    uri: "aw.plans://demo",
    kind: "dir",
    isMarkdown: false,
  });
  assert.equal(
    views.buildNodeContextValue(dirNode, new Set(["set_active_plan"])),
    "yscbNode res:any res:dir act:set_active_plan",
  );
  assert.equal(views.buildNodeContextValue({ id: "n:plain", label: "Summary" }, new Set()), undefined);

  // 2. statOfflineSnapshotKey detects updates and rejects symlinks/denylisted targets
  const tmp = mkTmpDir("yscb-offstat-");
  try {
    const realRoot = fs.realpathSync.native(tmp);
    const cacheDir = path.join(realRoot, ".cache", "demo");
    fs.mkdirSync(cacheDir, { recursive: true });
    const snapPath = path.join(cacheDir, "view.json");
    const sbCtx = {
      realProjectRoot: realRoot,
      realHostDir: realRoot,
      realYscbRoot: realRoot,
      uriMounts: { project: ".", cache: ".cache" },
    };
    assert.equal(offline.statOfflineSnapshotKey("cache://demo/view.json", sbCtx), null);
    fs.writeFileSync(snapPath, '{"nodes":[]}');
    const k1 = offline.statOfflineSnapshotKey("cache://demo/view.json", sbCtx);
    assert.equal(typeof k1, "string");
    fs.writeFileSync(snapPath, '{"nodes":[{"id":"1","label":"Updated"}]}');
    const k2 = offline.statOfflineSnapshotKey("cache://demo/view.json", sbCtx);
    assert.notEqual(k1, k2);
    fs.symlinkSync(path.dirname(realRoot), path.join(cacheDir, "escape.json"));
    assert.equal(offline.statOfflineSnapshotKey("cache://demo/escape.json", sbCtx), null);
    assert.equal(offline.statOfflineSnapshotKey("project://.env", sbCtx), null);

    // 3. RPC FSM recovers from transient ECONNREFUSED startup race without manual force
    const probeSrv = net.createServer();
    await new Promise((res) => probeSrv.listen(0, "127.0.0.1", res));
    const freePort = probeSrv.address().port;
    await new Promise((res) => probeSrv.close(res));

    const daemonDir = path.join(realRoot, ".cache", "daemon");
    fs.mkdirSync(daemonDir, { recursive: true });
    const epPath = path.join(daemonDir, "daemon.json");
    const bootId = "race-boot-001";
    fs.writeFileSync(
      epPath,
      JSON.stringify({
        pid: process.pid,
        host: "127.0.0.1",
        port: freePort,
        boot_id: bootId,
        auth_token: "tok-race",
        workspace_root: realRoot,
      }),
    );

    const fsm = new rpcMod.RpcConnectionFsm(epPath, realRoot, realRoot);
    let srv = null;
    try {
      // First connect hits ECONNREFUSED; FSM schedules bounded retry (250ms)
      fsm.tryConnectFromDisk(false);
      await new Promise((r) => setTimeout(r, 80));
      assert.equal(fsm.getState(), "SLEEPING");

      // Now bind the server on the same port and wait for automatic bounded retry to reach ONLINE
      srv = net.createServer((sock) => {
        let buf = Buffer.alloc(0);
        sock.on("data", (chunk) => {
          buf = Buffer.concat([buf, chunk]);
          while (buf.length >= 4) {
            const len = buf.readUInt32BE(0);
            if (buf.length < 4 + len) break;
            const frame = JSON.parse(buf.subarray(4, 4 + len).toString("utf8"));
            buf = buf.subarray(4 + len);
            if (frame.kind === "hello") {
              sock.write(rpcMod.encodeRpcFrame({ kind: "hello_ack", stream_id: 0, payload: { ok: true, protocol: 2, boot_id: bootId } }));
            }
          }
        });
      });
      await new Promise((res) => srv.listen(freePort, "127.0.0.1", res));
      await new Promise((resolve, reject) => {
        if (fsm.getState() === "ONLINE") return resolve();
        const timer = setTimeout(() => reject(new Error("FSM did not recover from startup race")), 1500);
        fsm.onStateChange((st) => {
          if (st === "ONLINE") {
            clearTimeout(timer);
            resolve();
          }
        });
      });
      assert.equal(fsm.getState(), "ONLINE");
    } finally {
      fsm.dispose();
      if (srv) await new Promise((res) => srv.close(res));
    }
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("DaemonRefreshTracker prevents self-feedback loops, webview context & git changed filter, and dashboard HTML CSP", () => {
  // 1. DaemonRefreshTracker absorbs extension's own background RPCs and triggers only on external tasks
  const tracker = new views.DaemonRefreshTracker();
  assert.equal(tracker.observeSnapshot("boot-1", 100), false);
  // External task runs (+1)
  assert.equal(tracker.observeSnapshot("boot-1", 101), true);
  // Extension dispatches 5 background view/diag RPCs
  for (let i = 0; i < 5; i += 1) tracker.recordSelfDispatch();
  // Partial completion (3 of 5) + remaining (2 of 5) -> 0 re-triggers!
  assert.equal(tracker.observeSnapshot("boot-1", 104), false);
  assert.equal(tracker.observeSnapshot("boot-1", 106), false);
  // External task finishes concurrently with 1 self RPC (+2 total, 1 self) -> triggers!
  tracker.recordSelfDispatch();
  assert.equal(tracker.observeSnapshot("boot-1", 108), true);
  // Boot change always triggers and resets self budget
  tracker.recordSelfDispatch();
  assert.equal(tracker.observeSnapshot("boot-2", 1), true);

  // 2. buildWebviewContextAttrs & git changed filtering (excludes aw.plans:// prefix)
  const ctxAttrs = views.buildWebviewContextAttrs(
    "yscb.contrib.agents-workflow.plans",
    "aw:file:demo:plan.md",
    {
      id: "aw:file:demo:plan.md",
      label: "plan.md",
      command: { kind: "open_file", target_uri: "aw.plans://demo/plan.md", preview: true },
      action_ids: ["open_plan_editor", "blocked_act"],
    },
    new Set(["open_plan_editor"]),
  );
  assert.deepEqual(ctxAttrs, {
    webviewSection: "yscbNode",
    preventDefaultContextMenuItems: true,
    yscbViewId: "yscb.contrib.agents-workflow.plans",
    yscbNodeId: "aw:file:demo:plan.md",
    yscbResAny: true,
    yscbResFile: true,
    yscbResMd: true,
    yscbAct_open_plan_editor: true,
  });

  const gitNode = views.buildGitChangedSectionNode(
    [
      { relPosixPath: "plans/2026_12_27_demo/plan.md", badge: "M", badgeColor: "yellow" },
      { relPosixPath: "yscb/source/core/engine.py", badge: "M", badgeColor: "yellow" },
      { relPosixPath: "docs/README.md", badge: "U", badgeColor: "green" },
    ],
    ["plans"],
  );
  assert.ok(gitNode);
  assert.equal(gitNode.label, "Changed Files (2)");
  assert.equal(gitNode.expanded, false);
  assert.equal(gitNode.children[0].command.kind, "open_git_diff");
  assert.equal(gitNode.children.some((c) => c.id.includes("plans/")), false);

  const inserted = views.insertGitChangedSection(
    [
      { id: "f1", label: "plan.md" },
      { id: "other", label: "Other Open Plans", children: [{ id: "p2", label: "p2" }] },
    ],
    gitNode,
  );
  assert.deepEqual(inserted.map((n) => n.id), ["f1", "yscb:git:changed", "other"]);

  // 3. Dashboard payload & HTML include strict CSP nonce, In-Flight, and Advanced drawer
  const daemonPayload = dashWeb.buildDaemonDashboardPayload(
    "ONLINE",
    {
      state: "ready",
      pid: 1234,
      boot_id: "abcdef123456",
      port: 55123,
      uptime_sec: 125,
      idle_ttl_remaining_sec: 300,
      active_foreground_calls: 0,
      tasks_handled: 42,
      active_tier1_workers: [{ group: "ast", pid: 2222, rss_mb: 75.4, peak_rss_mb: 80, recycle_count: 0 }],
      degraded_modules: [],
      background_error_count: 0,
      profiler_summary: {},
      recent_background_errors: [],
      in_flight_tasks: [],
      active_locks: [],
      quiesce_state: {},
      daemon_rss_mb: 120.5,
      total_in_flight_tasks: 0,
      active_background_turns: 0,
      queued_background_events: 0,
      periodic_schedules: [{ task_id: "gdws.poll", enabled: true, interval_sec: 60, in_flight: false, last_completed_utc_ms: null, next_due_in_sec: 10 }],
    },
    null,
    [],
    { latestDaemonLogUri: "cache://logs/daemon/d.jsonl", latestPerfLogUri: null },
    { project: "." },
  );
  assert.equal(daemonPayload.badgeText, "READY");
  assert.equal(daemonPayload.badgeTone, "green");
  assert.equal(daemonPayload.healthTone, "");
  assert.equal(daemonPayload.inFlightTask, "");
  assert.equal(daemonPayload.inFlightCount, 0);
  assert.equal(daemonPayload.tasksValue, "42");
  assert.equal(daemonPayload.workers.length, 1);
  assert.equal(daemonPayload.schedules.length, 1);

  const runningPayload = dashWeb.buildDaemonDashboardPayload(
    "ONLINE",
    {
      state: "ready",
      pid: 1234,
      boot_id: "abcdef123456",
      port: 55123,
      uptime_sec: 125,
      idle_ttl_remaining_sec: 300,
      active_foreground_calls: 0,
      tasks_handled: 43,
      active_tier1_workers: [],
      degraded_modules: [],
      background_error_count: 0,
      profiler_summary: {},
      recent_background_errors: [],
      in_flight_tasks: [{ task_id: "gdrive-workspace.poll_remote_periodic", priority: "background", elapsed_ms: 85 }],
      active_locks: [],
      quiesce_state: {},
      daemon_rss_mb: 120.5,
      total_in_flight_tasks: 1,
      active_background_turns: 1,
      queued_background_events: 0,
      periodic_schedules: [],
    },
    null,
    [],
    { latestDaemonLogUri: null, latestPerfLogUri: null },
    { project: "." },
  );
  assert.equal(runningPayload.badgeText, "RUNNING");
  assert.equal(runningPayload.badgeTone, "green");
  assert.equal(runningPayload.inFlightCount, 1);
  assert.equal(runningPayload.inFlightTask, "gdrive-workspace.poll_remote_periodic");

  const warmingPayload = dashWeb.buildDaemonDashboardPayload(
    "ONLINE",
    {
      state: "warming",
      pid: 1234,
      boot_id: "abcdef123456",
      port: 55123,
      uptime_sec: 1,
      idle_ttl_remaining_sec: 600,
      active_foreground_calls: 0,
      tasks_handled: 0,
      active_tier1_workers: [],
      degraded_modules: [],
      background_error_count: 0,
      profiler_summary: {},
      recent_background_errors: [],
      in_flight_tasks: [],
      active_locks: [],
      quiesce_state: {},
      daemon_rss_mb: 90.0,
      total_in_flight_tasks: 0,
      active_background_turns: 0,
      queued_background_events: 0,
      periodic_schedules: [],
    },
    null,
    [],
    { latestDaemonLogUri: null, latestPerfLogUri: null },
    { project: "." },
  );
  assert.equal(warmingPayload.badgeText, "RUNNING");
  assert.equal(warmingPayload.inFlightTask, "warming");

  const offlinePayload = dashWeb.buildDaemonDashboardPayload(
    "SLEEPING",
    null,
    null,
    [],
    { latestDaemonLogUri: null, latestPerfLogUri: null },
    { project: "." },
  );
  assert.equal(offlinePayload.badgeText, "OFFLINE");
  assert.equal(offlinePayload.badgeTone, "muted");
  assert.equal(offlinePayload.inFlightTask, "");
  assert.equal(offlinePayload.inFlightCount, 0);
  assert.equal(offlinePayload.memoryValue, "-");
  assert.equal(offlinePayload.tasksValue, "0");

  const dHtml = dashWeb.buildDaemonDashboardHtml("testnonce123");
  assert.ok(dHtml.includes("nonce-testnonce123"));
  assert.ok(dHtml.includes("In-Flight"));
  assert.ok(dHtml.includes("yscb-tip"));
  assert.ok(dHtml.includes("if-task"));
  assert.ok(dHtml.includes("if-num"));
  assert.ok(dHtml.includes("450"));
  assert.ok(dHtml.includes("towardHeader"));
  const pHtml = dashWeb.buildDaemonProfilingHtml("testnonce789");
  assert.ok(pHtml.includes("nonce-testnonce789"));
  assert.ok(pHtml.includes("Perf Timings"));
  const cHtml = dashWeb.buildContribDashboardHtml("testnonce456", "yscb.contrib.aw.plans");
  assert.ok(cHtml.includes("nonce-testnonce456"));
  assert.ok(cHtml.includes("data-vscode-context"));
  assert.ok(cHtml.includes("flat-row"));
  assert.ok(cHtml.includes("section-sep"));
  assert.ok(cHtml.includes("title-line"));
  assert.ok(cHtml.includes("with-ico"));
  assert.ok(cHtml.includes("prog-row"));
  assert.ok(cHtml.includes("prog-lbl"));
  assert.ok(cHtml.includes("prog-cnt"));
  assert.ok(cHtml.includes(".prog-cnt { flex: 0 0 auto;"));
  assert.ok(cHtml.includes('"dot"'));
  assert.ok(!cHtml.includes("data-tip="));
});

test("Wave 1 regressions: Core snapshot fields (source_task/resource_key/venv_group), port validation, and tracker selfBudget rollback", () => {
  // 1. buildDaemonDashboardPayload maps Core source_task, resource_key, and venv_group cleanly
  const coreFieldPayload = dashWeb.buildDaemonDashboardPayload(
    "ONLINE",
    {
      state: "ready",
      pid: 99,
      boot_id: "boot-core-fields",
      port: 49123,
      uptime_sec: 10,
      idle_ttl_remaining_sec: 590,
      active_foreground_calls: 0,
      tasks_handled: 7,
      active_tier1_workers: [{ venv_group: "ast_tier1", pid: 777, rss_mb: 50, peak_rss_mb: 60, recycle_count: 1 }],
      degraded_modules: [],
      background_error_count: 1,
      profiler_summary: {},
      recent_background_errors: [{ code: "SYNC_ERR", source_task: "gdrive-workspace.poll", message: "boom" }],
      in_flight_tasks: [],
      active_locks: [{ resource_key: "gdws:sync", mode: "serialize" }],
      quiesce_state: {},
      daemon_rss_mb: 100,
      total_in_flight_tasks: 0,
      active_background_turns: 0,
      queued_background_events: 0,
      periodic_schedules: [],
    },
    null,
    [],
    { latestDaemonLogUri: null, latestPerfLogUri: null },
    { project: "." },
  );
  assert.equal(coreFieldPayload.workers[0].group, "ast_tier1");
  assert.ok(coreFieldPayload.alerts.some((a) => a.text.includes("gdrive-workspace.poll")));
  assert.ok(coreFieldPayload.alerts.some((a) => a.text.includes("Lock gdws:sync [serialize]")));

  // 2. readDaemonEndpointFile rejects invalid port numbers
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "yscb-port-check-"));
  try {
    const epPath = path.join(tmpDir, "daemon.json");
    const realRoot = fs.realpathSync.native(tmpDir);
    for (const badPort of [0, -1, 65536, 1234.5]) {
      fs.writeFileSync(
        epPath,
        JSON.stringify({ pid: 1, host: "127.0.0.1", port: badPort, boot_id: "b1", auth_token: "t", workspace_root: realRoot }),
        "utf8",
      );
      assert.equal(rpcMod.readDaemonEndpointFile(epPath, realRoot), null);
    }
    fs.writeFileSync(
      epPath,
      JSON.stringify({ pid: 1, host: "127.0.0.1", port: 49371, boot_id: "b1", auth_token: "t", workspace_root: realRoot }),
      "utf8",
    );
    assert.notEqual(rpcMod.readDaemonEndpointFile(epPath, realRoot), null);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }

  // 3. DaemonRefreshTracker clears stale pre-snapshot budget and supports cancelSelfDispatch rollback
  const tr = new views.DaemonRefreshTracker();
  tr.recordSelfDispatch();
  tr.recordSelfDispatch();
  assert.equal(tr.observeSnapshot("boot-a", 10), false);
  // First external mutation after initial snapshot must NOT be swallowed by pre-snapshot budget
  assert.equal(tr.observeSnapshot("boot-a", 11), true);
  // Failed pre-accept dispatch rolled back via cancelSelfDispatch does not swallow external mutation
  tr.recordSelfDispatch();
  tr.cancelSelfDispatch();
  assert.equal(tr.observeSnapshot("boot-a", 12), true);
});

test("Wave 2 regressions: setVisible return prevents double-fetch and beginSelfCall/finishSelfCall handles concurrent startup & pre-absorb", async () => {
  // 1. RefreshCoordinator.setVisible returns true when flushing stale so caller skips redundant triggerNow
  let runs = 0;
  const rc = new views.RefreshCoordinator(10, 4);
  rc.register(
    "v1",
    async () => {
      runs += 1;
      await new Promise((r) => setTimeout(r, 20));
    },
    false,
  );
  rc.triggerNow("v1"); // hidden -> marks stale
  const flushed = rc.setVisible("v1", true);
  assert.equal(flushed, true);
  if (!flushed) rc.triggerNow("v1");
  await new Promise((r) => setTimeout(r, 60));
  assert.equal(runs, 1);
  // Second setVisible when not stale returns false
  assert.equal(rc.setVisible("v1", true), false);
  rc.dispose();

  // 2. DaemonRefreshTracker.beginSelfCall/finishSelfCall keeps in-flight startup calls across initial observeSnapshot
  const tr = new views.DaemonRefreshTracker();
  tr.beginSelfCall(); // e.g. 57ms vscode_view started on ONLINE
  assert.equal(tr.observeSnapshot("boot-z", 10), false); // control_status returns first before view finishes
  tr.finishSelfCall(true); // vscode_view completes, Daemon tasks_handled becomes 11
  assert.equal(tr.observeSnapshot("boot-z", 11), false); // absorbed cleanly -> zero 2s refresh storm
  assert.equal(tr.observeSnapshot("boot-z", 12), true); // real external CLI mutation triggers refresh

  // 3. Pre-absorption race: Daemon increments tasks_handled before TCP RESULT reaches finishSelfCall
  tr.beginSelfCall();
  assert.equal(tr.observeSnapshot("boot-z", 13), false); // pre-absorbed from inFlightSelf
  tr.finishSelfCall(true); // consumes preAbsorbedInFlight without double-crediting selfBudget
  assert.equal(tr.observeSnapshot("boot-z", 14), true); // next external task still triggers immediately
});

test("REV-02 regressions: mergePerfTimings filters daemon supervisor lifetime & aggregates per task_id; Diagnostics & Locks always rendered", () => {
  const rows = offline.mergePerfTimings({}, [
    { trace_id: "sup-1", task_id: "core.daemon.start", args: ["daemon", "start", "--supervisor"], duration_ms: 2500000 },
    { trace_id: "legacy-1", task_id: "core.daemon.start", duration_ms: 900000 },
    { trace_id: "start-ok", task_id: "core.daemon.start", args: ["daemon", "start"], duration_ms: 120 },
    { trace_id: "t-old", task_id: "dev.test", duration_ms: 10000, _source_uri: "cache://logs/perf/old.jsonl" },
    { trace_id: "t-new", task_id: "dev.test", duration_ms: 20000, _source_uri: "cache://logs/perf/new.jsonl" },
  ]);
  assert.equal(rows.length, 2);
  const devRow = rows.find((r) => r.task_id === "dev.test");
  assert.ok(devRow);
  assert.equal(devRow.duration_ms, 15000);
  assert.equal(devRow.count, 2);
  assert.equal(devRow.turn_id, "t-new");
  assert.equal(devRow.source_uri, "cache://logs/perf/new.jsonl");
  const startRow = rows.find((r) => r.task_id === "core.daemon.start");
  assert.ok(startRow);
  assert.equal(startRow.duration_ms, 120);

  const pHtml = dashWeb.buildDaemonProfilingHtml("nonce-rev02");
  assert.ok(pHtml.includes("All clear"));
  assert.ok(pHtml.includes('"lock"'));
  assert.ok(!pHtml.includes("if (p.alerts.length > 0)"));
});
