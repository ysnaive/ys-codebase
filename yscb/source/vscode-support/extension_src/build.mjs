import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as esbuild from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcDir = path.join(__dirname, "src");
const assetsExtDir = path.resolve(__dirname, "..", "assets", "extension");
const distDir = path.join(assetsExtDir, "dist");
const outFile = path.join(distDir, "extension.js");
const manifestFile = path.join(assetsExtDir, "bundle_manifest.json");
const MAX_BUNDLE_BYTES = 200 * 1024;

function sha256Hex(buf) {
  return crypto.createHash("sha256").update(buf).digest("hex");
}

function listTsFiles(dir, prefix = "") {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const rel = prefix ? `${prefix}/${entry.name}` : entry.name;
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      out.push(...listTsFiles(full, rel));
    } else if (entry.isFile() && entry.name.endsWith(".ts")) {
      out.push(rel);
    }
  }
  return out.sort();
}

async function main() {
  if (process.argv.includes("--test-modules")) {
    const outDir = path.join(__dirname, "out");
    fs.mkdirSync(outDir, { recursive: true });
    const pureEntries = [
      "safetyRouter.ts",
      "rpcClient.ts",
      "offlineStore.ts",
      "viewCoordinator.ts",
      "configWebview.ts",
      "dashboardWebview.ts",
      "activityConsole.ts",
    ].map((f) => path.join(srcDir, f));
    await esbuild.build({
      entryPoints: pureEntries,
      outdir: outDir,
      bundle: false,
      platform: "node",
      format: "cjs",
      target: "node20",
      sourcemap: false,
    });
    return;
  }

  fs.mkdirSync(distDir, { recursive: true });
  await esbuild.build({
    entryPoints: [path.join(srcDir, "extension.ts")],
    outfile: outFile,
    bundle: true,
    platform: "node",
    format: "cjs",
    target: "node20",
    external: ["vscode"],
    minify: true,
    legalComments: "none",
    sourcemap: false,
    charset: "utf8",
  });

  const distBytes = fs.readFileSync(outFile);
  if (distBytes.length >= MAX_BUNDLE_BYTES) {
    throw new Error(`Bundled extension.js (${distBytes.length} bytes) exceeds ${MAX_BUNDLE_BYTES} byte cap.`);
  }

  const sources = {};
  for (const rel of listTsFiles(srcDir)) {
    sources[rel] = sha256Hex(fs.readFileSync(path.join(srcDir, ...rel.split("/"))));
  }

  const manifest = {
    dist_bytes: distBytes.length,
    dist_sha256: sha256Hex(distBytes),
    protocol_version: 1,
    sources,
  };
  fs.writeFileSync(manifestFile, `${JSON.stringify(manifest, null, 2)}\n`, "utf8");
  console.log(`[build] dist/extension.js=${distBytes.length}B sha256=${manifest.dist_sha256.slice(0, 12)} sources=${Object.keys(sources).length}`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
