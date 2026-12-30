import test from "node:test";
import assert from "node:assert/strict";
import { mkdir, mkdtemp, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { verifyStage } from "../scripts/verify-stage.mjs";

test("MCPB install isolation", async t => {
  const temp = await mkdtemp(join(tmpdir(), "mcpb-isolation-"));
  t.after(() => rm(temp, { recursive: true, force: true }));
  const expected = { private: true, dependencies: { zod: "4.6.7" } };
  async function stage(name) {
    const dir = join(temp, name);
    const pkg = join(dir, "node_modules", "zod");
    await mkdir(pkg, { recursive: true });
    await writeFile(join(dir, "package.json"), JSON.stringify(expected));
    await writeFile(join(pkg, "package.json"), JSON.stringify({ name: "zod" }));
    return dir;
  }
  await verifyStage(await stage("control"), expected);
  for (const [i, name] of ["ai-api-pricing-data-workspace", "typescript", "@anthropic-ai/mcpb", "fflate"].entries()) {
    const dir = await stage("extra-" + i);
    await mkdir(join(dir, "node_modules", "zod", "node_modules", name), { recursive: true });
    await assert.rejects(verifyStage(dir, expected), /Non-runtime MCPB dependency/);
  }
  const dev = await stage("dev");
  await writeFile(join(dev, "node_modules/zod/package.json"), '{"name":"zod","devDependencies":{"extra":"1"}}');
  await mkdir(join(dev, "node_modules/extra"));
  await writeFile(join(dev, "node_modules/extra/package.json"), '{"name":"extra"}');
  await assert.rejects(verifyStage(dev, expected), /Unreferenced MCPB dependency/);

  const alias = await stage("alias");
  await writeFile(join(alias, "node_modules/zod/package.json"), '{"name":"ai-api-pricing-data-workspace"}');
  await assert.rejects(verifyStage(alias, expected), /Unexpected MCPB identity/);

  const changed = await stage("changed");
  await writeFile(join(changed, "package.json"), '{"private":true,"dependencies":{"ai-api-pricing-data-workspace":"file:../repo"}}');
  await assert.rejects(verifyStage(changed, expected), /install changed package.json/);

  const linked = await stage("linked");
  const outside = await stage("outside");
  await symlink(outside, join(linked, "node_modules/zod/link"), process.platform === "win32" ? "junction" : "dir");
  await assert.rejects(verifyStage(linked, expected), /Unexpected MCPB link/);
});
