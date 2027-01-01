import assert from "node:assert/strict";
import { readFileSync, realpathSync } from "node:fs";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";
import { resolve } from "node:path";
import { createRequire } from "node:module";
import ts from "typescript";

const root = fileURLToPath(new URL("../", import.meta.url));
const pricing = "packages/ai-api-pricing", mcp = "packages/mcp-server";
const read = path => readFileSync(resolve(root, path), "utf8").replaceAll("\r\n", "\n");
const json = path => JSON.parse(read(path));
const target = process.argv[2];
assert.ok(["pricing", "mcp"].includes(target));
const lock = json("package-lock.json").packages;
const library = json(pricing + "/package.json"), server = json(mcp + "/package.json");
assert.equal(library.version, "0.2.4");
assert.equal(server.version, "0.3.5");
assert.equal(lock[pricing].version, library.version);
assert.equal(lock[mcp].version, server.version);
for (const pkg of [server, lock[mcp]]) assert.equal(pkg.dependencies["ai-api-pricing"], library.version);
const registry = json(mcp + "/server.json");
assert.equal(registry.version, server.version);
assert.equal(registry.packages[0].identifier, server.name);
assert.equal(registry.packages[0].version, server.version);
assert.equal(json(mcp + "/mcpb/manifest.json").version, server.version);
assert.ok(read(mcp + "/src/server.ts").includes(JSON.stringify(server.version)));

// Refresh these digests only after reviewing a new package snapshot.
function approved(path, hash) {
  const text = read(path).trim();
  assert.equal(createHash("sha256").update(text).digest("hex"), hash, path);
  return text;
}
function generated(path, fields) {
  const body = Object.entries(fields).map(([name,value]) =>
    "export const " + name + " = " + JSON.stringify(value, null, 2) + ";").join("\n");
  assert.ok(read(path).trim().split("\n").slice(1).join("\n") === body, path);
}
// The npm release and Pages have separate, explicitly approved source documents.
const data = JSON.parse(approved("data/snapshots/2026-12-29/prices.json", "ebaa0a1f90689695d940e249ecf163fdf31782ab01fa186a91ed60e813d8fa7a"));
const pagesHash = "565a3b28e878b6f9c26afc65c3d8ab343eb0f55818d833ff912a8dcc3ef0d97e";
const live = JSON.parse(approved("data/snapshots/2026-12-30/prices.json", pagesHash));
const r2Hash = "e69341baabf5d41bd6e837fcf90a2420c2ed98ac3903a0b122104fd6fc7a392c";
const current = JSON.parse(approved("data/snapshots/2027-01-01/prices.json", r2Hash));
const rolloverHash = "c6f92f94fddededa7d678be86f8a69c5ea14c6a96e38f6644739b80bb0ae456f";
const rollover = JSON.parse(approved("api/v1/prices.json", rolloverHash));
approved("data/snapshots/2027-01-01-2/prices.json", rolloverHash);
assert.ok(Date.parse(rollover.generated_at) > Date.parse(current.generated_at));
assert.ok(Date.parse(current.generated_at) > Date.parse(live.generated_at));
const previous = structuredClone(live);
const codestral = doc => doc.models.find(m => m.model_id === "codestral-2508");
assert.equal(codestral(current).status, "retired");
for (const k of ["status","notes"]) codestral(previous)[k] = codestral(current)[k];
previous.generated_at = current.generated_at;
assert.deepEqual(previous, current);

// Only the approved Vertex lifecycle and access correction may differ for this pair.
assert.ok(Date.parse(live.generated_at) > Date.parse(data.generated_at));
const vertexId = "vertex-gemini-3.6-flash";
const vertex = doc => doc.models.find(m => m.model_id === vertexId);
assert.equal(vertex(data).status, "retired");
assert.equal(vertex(live).status, "deprecated");
assert.equal(vertex(live).access_status, "restricted");
assert.equal(vertex(live).binding_status, "unresolved");
const comparable = doc => {
  const { generated_at, ...rest } = structuredClone(doc);
  const model = vertex(rest);
  for (const key of ["status", "lifecycle", "notes", "access_status", "access_checked_at",
    "access_evidence", "binding_status", "binding_evidence"]) delete model[key];
  return rest;
};
assert.deepEqual(comparable(live), comparable(data));
generated(pricing + "/src/generated/bundled.ts", {
  bundledSnapshotGeneratedAt: data.generated_at, "bundledPriceDocument: unknown": data,
});
if (target === "mcp") {
  const events = approved("data/price-change-events/events.jsonl", "23349085a0a09efbee604e73eca1f9ef702104821862b9dcfc8e816748877a2d");
  const pages = JSON.parse(approved(mcp + "/src/generated/model-pages-cache.json", "5042d055a3918e4db998bb5717893ec154c6eb44207f89c36fdc4b5538d319c5"));
  generated(mcp + "/src/generated/bundled-events.ts", {"bundledPriceChangeEvents: unknown[]": events.split("\n").map(line => JSON.parse(line))});
  generated(mcp + "/src/generated/bundled-pages.ts", {bundledModelPagesFetchedAt: pages.fetchedAt, "bundledModelPageUrls: string[]": pages.urls});
  const local = createRequire(resolve(root, mcp, "package.json"));
  assert.equal(realpathSync(local.resolve(library.name)), realpathSync(resolve(root, pricing, library.main)));
}

// Compile into a comparison callback only. Never rebuild a stale package during pack.
function verify(dir, config) {
  const path = resolve(root, dir, config);
  const parsed = ts.getParsedCommandLineOfConfigFile(path, {}, {
    ...ts.sys, onUnRecoverableConfigFileDiagnostic: d => { throw Error(String(d.messageText)); },
  });
  assert.equal(parsed.errors.length, 0);
  const program = ts.createProgram(parsed.fileNames, parsed.options);
  const errors = ts.getPreEmitDiagnostics(program);
  assert.ok(!errors.length, errors[0]?.messageText?.toString());
  let count = 0;
  const result = program.emit(undefined, (file, text) => {
    assert.ok(read(file) === text.replaceAll("\r\n", "\n"), "Stale build: " + file);
    count++;
  });
  assert.ok(count && !result.emitSkipped && !result.diagnostics.length);
}
verify(pricing, "tsconfig.esm.json");
verify(pricing, "tsconfig.cjs.json");
assert.equal(json(pricing + "/dist/cjs/package.json").type, "commonjs");
if (target === "mcp") verify(mcp, "tsconfig.json");
