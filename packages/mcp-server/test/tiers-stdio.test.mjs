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
  const bedrock = {...single,model:"bedrock-claude-mythos-5-1"};
  assert.equal((await call("estimate_monthly_cost",bedrock)).isError,true);
  const approved = await call("estimate_monthly_cost",{...bedrock,access_assumption:"restricted",endpoint:"us-geo"});
  assert.ok(Math.abs(approved.structuredContent.data.estimate.total-2.255)<1e-10);
  for (const [model,options] of [["vertex-claude-haiku-5-5",{input_tokens_per_request:100000}],
    ["vertex-claude-opus-5-5",{endpoint:"eu-geo",short_context:true}],["gemini-3.5-transcribe",{}]]) {
    const result = await call("estimate_monthly_cost",{...single,model,...options});
    assert.equal(result.isError,true);
    assert.equal(result.structuredContent,undefined);
  }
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

test("stdio: Codestral retirement keeps historical lookup separate from quotes", async t => {
  const cli = process.env.PRICING_TEST_CLI ?? fileURLToPath(new URL("../dist/cli.js", import.meta.url));
  const setup = "Date.now=()=>Date.parse('2026-12-31T12:00:00Z');globalThis.fetch=async()=>{throw Error('offline')}";
  const client = new Client({name:"retirement",version:"1"});
  await client.connect(new StdioClientTransport({command:process.execPath,args:["--import","data:text/javascript,"+encodeURIComponent(setup),cli]}));
  t.after(() => client.close());
  const call = (name,args) => client.callTool({name,arguments:args});
  const w = {input_tokens_per_request:1000,output_tokens_per_request:500,requests_per_month:1000};
  const fact = await call("get_model_price",{model:"Codestral"});
  assert.match(fact.structuredContent.data.model.pricingIssue,/historical prices only/);
  assert.match(fact.content[0].text, /historical prices only/);
  const list = await call("list_models", {provider:"mistral-ai"});
  assert.match(list.content[0].text, /codestral-2508: input 0\.3, output 0\.9 \(historical rates only/);
  assert.doesNotMatch(list.content[0].text, /codestral-embed-2505:.*historical/);
  const item = list.structuredContent.data.models.find(m => m.modelId === "codestral-2508");
  assert.deepEqual(item.pricing, fact.structuredContent.data.model.pricing);
  assert.equal(item.pricingIssue, fact.structuredContent.data.model.pricingIssue);
  assert.equal((await call("get_model_price",{model:"Codestral Embed"})).structuredContent.data.model.modelId,"codestral-embed-2505");
  for (const model of ["codestral-2508","Codestral","codestral-latest","mistral-ai/codestral-2508"]) {
    for (const [name,args] of [["estimate_monthly_cost",{model}],["estimate_monthly_cost",{model,use_batch:true}],
      ["compare_models",{models:["gpt-5.4-mini",model]}],["get_price_impact",{model}]]) {
      const result = await call(name,{...w,...args});
      assert.equal(result.isError,true);
      assert.equal(result.structuredContent,undefined);
    }
  }
});

for (const [tool, marker] of [["estimate_monthly_cost", "sitemap.xml"], ["get_price_impact", "events.jsonl"]]) {
  test("stdio: retirement during " + tool, async t => {
    const cli = process.env.PRICING_TEST_CLI ?? fileURLToPath(new URL("../dist/cli.js", import.meta.url));
    const setup = `const end=Date.parse('2026-12-31T12:00:00Z');let now=end-1;Date.now=()=>now;
      globalThis.fetch=async url=>{if(String(url).includes('${marker}'))now=end;throw Error('offline')}`;
    const client = new Client({name:"boundary",version:"1"});
    await client.connect(new StdioClientTransport({command:process.execPath,args:["--import","data:text/javascript,"+encodeURIComponent(setup),cli]}));
    t.after(() => client.close());
    const result = await client.callTool({name:tool, arguments:{model:"Codestral",input_tokens_per_request:1000,output_tokens_per_request:500,requests_per_month:1000}});
    assert.equal(result.isError,true);
    assert.equal(result.structuredContent,undefined);
    assert.match(result.content[0].text,/historical prices only/);
  });
}

for (const phase of ["intro","uncertain","regular","sitemap.xml","events.jsonl"]) {
  test("stdio: Vertex Flash " + phase, async t => {
    const cli = process.env.PRICING_TEST_CLI ?? fileURLToPath(new URL("../dist/cli.js", import.meta.url));
    const setup = `const phase=${JSON.stringify(phase)},start=Date.parse("2026-12-31T10:00Z");
      let now=phase==="regular"?Date.parse("2027-01-01T12:00Z"):phase==="uncertain"?start:start-1;
      Date.now=()=>now;globalThis.fetch=async url=>{if(String(url).includes(phase))now=start;throw Error("offline")}`;
    const client = new Client({name:"vertex",version:"1"});
    await client.connect(new StdioClientTransport({command:process.execPath,args:["--import","data:text/javascript,"+encodeURIComponent(setup),cli]}));
    t.after(()=>client.close());
    const call=(name,args)=>client.callTool({name,arguments:args});
    const model="vertex-gemini-3.7-flash";
    const w={model,input_tokens_per_request:1000,output_tokens_per_request:500,requests_per_month:1000};
    const blocked=r=>{assert.equal(r.isError,true);assert.equal(r.structuredContent,undefined);assert.match(r.content[0].text,/uncertain billing date/)};
    if (phase.includes(".")) return blocked(await call(phase==="sitemap.xml"?"estimate_monthly_cost":"get_price_impact",w));
    const fact=(await call("get_model_price",{model})).structuredContent.data.model;
    const list=(await call("list_models",{provider:"google-cloud",max_input_price:1})).structuredContent.data.models;
    assert.equal(list.some(x=>x.modelId===model),phase==="intro");
    const estimate=await call("estimate_monthly_cost",{...w,use_batch:true,cached_input_ratio:0.5});
    const compare=await call("compare_models",{...w,models:[model,"gpt-5.4-mini"]});
    const impact=await call("get_price_impact",w);
    if(phase==="uncertain"){
      assert.equal(fact.pricing.input,null);
      for(const r of [estimate,compare,impact])blocked(r);
    }else{
      const k=phase==="intro"?1:2;
      assert.equal(fact.pricing.input,0.75*k);
      assert.equal(estimate.structuredContent.data.estimate.total,1.14375*k);
      assert.equal(compare.structuredContent.data.comparisons.find(x=>x.modelId===model).total,2.625*k);
      assert.equal(impact.structuredContent.data.current_monthly_usd,2.625*k);
      for(const r of [estimate,compare,impact])assert.match(r.content[0].text,/Vertex AI Global/);
    }
  });
}
