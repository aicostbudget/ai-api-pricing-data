import { readFile, readdir } from "node:fs/promises";
import { join } from "node:path";

const forbidden = new Set(["ai-api-pricing-data-workspace", "typescript", "@anthropic-ai/mcpb", "fflate"]);

export async function verifyStage(root, expected) {
  const installed = new Map();
  async function visit(dir, relative) {
    for (const entry of await readdir(dir, { withFileTypes: true })) {
      const file = join(dir, entry.name);
      const path = relative + entry.name;
      if (entry.isSymbolicLink()) throw new Error("Unexpected MCPB link: " + path);
      if (!entry.isDirectory()) continue;
      const name = path.match(/(?:^|\/)node_modules\/((?:@[^/]+\/)?[^@/][^/]*)$/)?.[1];
      if (name) {
        if (forbidden.has(name)) throw new Error("Non-runtime MCPB dependency: " + path);
        const manifest = join(file, "package.json");
        // Validate the directory contents before reading a possibly linked manifest.
        await visit(file, path + "/");
        const pkg = JSON.parse(await readFile(manifest, "utf8"));
        if (pkg.name !== name) throw new Error("Unexpected MCPB identity: " + path);
        installed.set(path, pkg);
        continue;
      }
      await visit(file, path + "/");
    }
  }
  await visit(root, "");
  const actual = JSON.parse(await readFile(join(root, "package.json"), "utf8"));
  if (JSON.stringify(actual) !== JSON.stringify(expected)) throw new Error("MCPB install changed package.json");
  // Follow only runtime edges, accepting npm's hoisted and nested layouts.
  const seen = new Set();
  function follow(path, pkg) {
    for (const name of Object.keys({ ...pkg.dependencies, ...pkg.optionalDependencies, ...pkg.peerDependencies })) {
      let parent = path;
      let target;
      for (;;) {
        target = (parent ? parent + "/" : "") + "node_modules/" + name;
        if (installed.has(target) || !parent) break;
        parent = parent.slice(0, Math.max(0, parent.lastIndexOf("/node_modules/")));
      }
      if (!installed.has(target) || seen.has(target)) continue;
      seen.add(target);
      follow(target, installed.get(target));
    }
  }
  follow("", expected);
  for (const path of installed.keys()) {
    if (!seen.has(path)) throw new Error("Unreferenced MCPB dependency: " + path);
  }
}
