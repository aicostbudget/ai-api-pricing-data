import test from "node:test";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

test("stdio: offline request boundaries, ranking, access and impact", async t => {
  const cli = process.env.PRICING_TEST_CLI ?? fileURLToPath(new URL("../dist/cli.js", import.meta.url));
  const offline = "globalThis.fetch=async()=>{throw new Error('test offline')}";
  const client = new Client({name:"pricing-regression",version:"1.0.0"});
  await client.connect(new StdioClientTransport({
    command:process.execPath, args:["--import", "data:text/javascript,"+encodeURIComponent(offline), cli],
  }));
  t.after(() => client.close());
  const call = (name, args) => client.callTool({name, arguments:args});
  assert.equal((await client.listTools()).tools.length, 6);
  const base = await call("get_model_price", { model: "kimi-k2.7-code" });
  assert.equal(base.structuredContent.bundled_fallback, true);
  assert.equal(base.structuredContent.data.model.modelId, "kimi-k2.7-code");
  const fast = await call("get_model_price", { model: "kimi-k2.7-code-highspeed" });
  assert.equal(fast.isError, true);
  assert.equal(fast.structuredContent, undefined);
  assert.match(fast.content[0].text, /Highspeed requires separate Fast pricing/);
  assert.doesNotMatch(fast.content[0].text, /0\.95|0\.57|"pricing"/);
  const model = "grok-4.7";
  const single = {model,input_tokens_per_request:200000,output_tokens_per_request:1000,requests_per_month:1};
  const conditional = {...single,model:"claude-mythos-5-1",access_assumption:"restricted"};
  const allowed = await call("estimate_monthly_cost",conditional);
  assert.equal(allowed.structuredContent.data.estimate.accessAssumption,"restricted");
  assert.match(allowed.content[0].text,/Conditional budget/);
  assert.equal((await call("estimate_monthly_cost",{...single,model:conditional.model})).isError,true);
  assert.equal((await call("estimate_monthly_cost",{...conditional,model:"grok-build-0.1"})).isError,true);
  assert.equal((await call("compare_models",{...conditional,models:[conditional.model]})).isError,true);
  assert.equal((await call("get_price_impact",conditional)).isError,true);
  const split = {model,input_tokens_per_request:100000,output_tokens_per_request:500,requests_per_month:2};
  const near = (x,y) => assert.ok(Math.abs(x-y)<1e-10, `${x} vs ${y}`);
  const info = (await call("get_model_price",{model})).structuredContent;
  assert.equal(info.bundled_fallback,true);
  assert.equal(info.data.model.pricingTiers.length,4);
  for (const [args,expected] of [[single,.6496],[split,.3248],[{...single,cached_input_ratio:.75},.2896]]) {
    const result = await call("estimate_monthly_cost",{...args,use_batch:true});
    near(result.structuredContent.data.estimate.total,expected);
  }
  for (const [args,first] of [[single,"gpt-5.4"],[split,model]]) {
    const {model: id,...workload} = args;
    const result = await call("compare_models",{...workload,models:[id,"gpt-5.4"]});
    assert.equal(result.structuredContent.data.comparisons[0].modelId,first);
    const batch = await call("compare_models",{...workload,models:[id],use_batch:true});
    near(batch.structuredContent.data.comparisons[0].total,args === single ? .6496 : .3248);
  }
  for (const args of [{model:"gemini-2.5-pro"},{model:"gpt-6-rosalind"},{model:"grok-4.7-unknown"},
    {model:"gpt-5.5-pro",input_tokens_per_request:272001,use_batch:true}]) {
    assert.equal((await call("estimate_monthly_cost",{...single,...args})).isError,true);
  }
  assert.equal((await call("get_price_impact",single)).isError,true);
  near((await call("get_price_impact",split)).structuredContent.data.current_monthly_usd,.406);
});
