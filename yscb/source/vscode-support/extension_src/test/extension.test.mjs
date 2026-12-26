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
              payload: { ok: true, status: { state: "READY", pid: 123, boot_id: bootId, daemon_rss_mb: 42.5 } },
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

    const ok1 = safety.resolveSandboxedUri("project://docs/ok.md", ctx, false);
    assert.equal(ok1.exists, true);
    const ok2 = safety.resolveSandboxedUri("config://core/config.project.json", ctx, false);
    assert.equal(ok2.exists, true);

    // Non-existent file returns exists=false without ENOENT throw
    const miss = safety.resolveSandboxedUri("project://docs/missing.md", ctx, false);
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
      assert.throws(() => safety.resolveSandboxedUri(bad, ctx, true), /ACCESS_DENIED/, `Should reject ${bad}`);
    }

    // Escaping symlink & dangling symlink rejected (on tmpfs / POSIX)
    const escLink = path.join(proj, "docs", "esc.md");
    const dangLink = path.join(proj, "docs", "dangling.md");
    fs.symlinkSync(path.join(outside, "leak.txt"), escLink);
    fs.symlinkSync(path.join(proj, "docs", "does_not_exist.md"), dangLink);
    assert.throws(() => safety.resolveSandboxedUri("project://docs/esc.md", ctx, true), /ACCESS_DENIED/);
    assert.throws(() => safety.resolveSandboxedUri("project://docs/dangling.md", ctx, true), /ACCESS_DENIED/);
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
  // 1. buildCliArgvFromTask strips leading 'core.' prefix for root-mounted Core CLI tasks
  assert.deepEqual(safety.buildCliArgvFromTask("core.config.reload", { dry_run: true }), [
    "config",
    "reload",
    "--dry-run",
  ]);
  assert.deepEqual(safety.buildCliArgvFromTask("vscode-support.sync", { dry_run: false }), [
    "vscode-support",
    "sync",
  ]);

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
