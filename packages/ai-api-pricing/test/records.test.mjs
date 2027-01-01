import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import * as esm from "../dist/esm/index.js";

const cjs = createRequire(import.meta.url)("../dist/cjs/index.js");
const data = JSON.parse(await readFile(new URL("../../../api/v1/prices.json", import.meta.url)));
const bundledReference = JSON.parse(await readFile(new URL("../../../data/snapshots/2026-12-29/prices.json", import.meta.url)));
const tieredModels = doc => doc.models.filter(m => m.price_records?.some(r => r.context_class === "long"));
const tiered = tieredModels(data);
const live = { fetchImpl: async () => ({ ok: true, json: async () => data }) };
const offline = { fetchImpl: async () => { throw new Error("offline"); } };
const sample = { modelId: "grok-4.7", inputTokens: 200000, outputTokens: 1000 };
const near = (a,b) => assert.ok(Math.abs(a-b) < 1e-10, `${a} vs ${b}`);

for (const [name, lib] of Object.entries({esm, cjs})) {
  for (const [source, options] of Object.entries({ live, bundled: {source:"bundled"}, fallback: offline })) {
    test(`${name} ${source}: all current Standard/Batch boundaries, access and cache reads`, async () => {
      const session = await lib.loadPricingSession(options);
      const catalog = session.catalog;
      assert.equal(catalog.source, source === "live" ? "live" : "bundled");
      const expected = source === "live" ? data : bundledReference;
      assert.equal(catalog.generatedAt, expected.generated_at);
      assert.equal(catalog.models.length, expected.models.length);
      assert.deepEqual(catalog.models.map(m => m.modelId), expected.models.map(m => m.model_id));
      const vertex = catalog.models.find(m => m.modelId === "vertex-gemini-3.6-flash");
      assert.equal(vertex.status, source === "live" ? "deprecated" : "retired");
      if (source === "live") {
        assert.equal(vertex.accessStatus, "restricted");
        assert.equal(vertex.bindingStatus, "unresolved");
      } else {
        assert.equal(vertex.pricingIssue, "Retired model");
      }
      for (const batch of [false, true]) {
        for (const accessAssumption of [undefined, "restricted"]) {
          const workload = { ...sample, modelId: vertex.modelId, batch, accessAssumption };
          assert.throws(() => session.estimate(workload), lib.UnsupportedPricingError);
          assert.throws(() => session.compare([vertex.modelId], workload), lib.UnsupportedPricingError);
        }
      }
      const expectedTiers = tieredModels(expected);
      assert.ok(expectedTiers.length);
      for (const raw of expectedTiers) {
        const model = catalog.models.find(m => m.modelId === raw.model_id);
        if (raw.status !== "retired") assert.equal(model.pricingIssue, undefined, raw.model_id);
        const records = raw.price_records.filter(r => r.pricing_status === "current");
        const standard = records.find(r => r.processing_mode === "standard" && r.context_class === "long");
        for (const batch of [false,true]) {
          const rows = records.filter(r => r.processing_mode === (batch ? "batch" : "standard"));
          const upper = rows.find(r => r.context_class === "long") ?? standard;
          const threshold = upper.prompt_token_threshold;
          for (const n of [threshold-1, threshold, threshold+1]) {
            const long = n > threshold || (n === threshold && upper.tier_selection.comparison === "greater_than_or_equal");
            const row = rows.find(r => r.context_class === (long ? "long" : "short"));
            for (const cached of [0, Math.floor(n/2)]) {
              const estimate = () => session.estimate({modelId:model.modelId,inputTokens:n, outputTokens:1000, cachedInputTokens:cached, batch});
              if (raw.model_id === "vertex-claude-haiku-5-5" && n === 100000 && !batch) {
                assert.throws(estimate, /boundary disputed/);
                continue;
              }
              if (!row || raw.status === "retired" || raw.access_status === "restricted") {
                assert.throws(estimate, lib.UnsupportedPricingError);
                continue;
              }
              const rates = Object.fromEntries(row.charges.map(c => [c.component, Number(c.amount)]));
              const read = rates.cached_input ?? rates.cache_read;
              if (cached && read === undefined) {
                assert.throws(estimate, lib.MissingPriceError);
                continue;
              }
              const result = estimate();
              assert.equal(result.pricesUsed.tierId, row.id);
              near(result.total, ((n-cached)*rates.input + cached*(read ?? 0) + 1000*rates.output)/1e6);
            }
          }
        }
      }
    });
  }
}

test("single request selects the tier before aggregation, including cache and ranking", async () => {
  const price = async overrides => (await esm.estimateCost({...sample,...live,...overrides})).total;
  near(await price({batch:true}), .6496);
  near(await price({batch:true, inputTokens:100000,outputTokens:500,requests:2}), .3248);
  near(await price({batch:true,cachedInputRatio:.75}), .2896);
  near(await price({inputTokens:1,outputTokens:0,requests:2,cachedInputRatio:.5}), .0000025);
  near(await price({requests:0}),0);
  const ranked = await esm.compareModels(["grok-4.7","gpt-5.4"], {...sample,...live});
  assert.deepEqual(ranked.map(r => r.modelId), ["gpt-5.4","grok-4.7"]);
  await assert.rejects(price({cachedInputRatio:.5,cachedInputTokens:1}), esm.InvalidWorkloadError);
  await assert.rejects(price({requests:Number.MAX_SAFE_INTEGER}), esm.InvalidWorkloadError);
});

test("bad online data never becomes a bundled quote", async () => {
  for (const bad of [{}, {models:null}, null]) {
    await assert.rejects(esm.loadPrices({fetchImpl:async()=>new Response(JSON.stringify(bad))}));
  }
  await assert.rejects(esm.loadPrices({fetchImpl:async()=>new Response("bad json")}));
  await assert.rejects(esm.estimateCost({...sample, ...offline,modelId:"unknown-123"}), esm.ModelNotFoundError);
});

const changes = {
  overlap: (r,l) => l.tier_selection.comparison = "less_than_or_equal",
  gap: (r,l) => l.tier_selection.comparison = "greater_than",
  threshold: (r,l) => l.prompt_token_threshold++,
  missingLong: (r,l) => r.price_records.splice(r.price_records.indexOf(l),1),
  missingShort: r => r.price_records = r.price_records.filter(p=>p.context_class!=="short"),
  missingAll: r => delete r.price_records,
  duplicate: (r,l) => r.price_records.push(l),
  invalidBasis: (r,l) => l.tier_selection.token_basis = "output_tokens",
  cacheExcluded: (r,l) => l.tier_selection.cached_prompt_tokens_included = false,
  incremental: (r,l) => l.tier_selection.whole_request_pricing = false,
  unverified: (r,l) => l.verification_status = "unverified",
  unavailable: (r,l) => l.region_policy.availability.default = "unavailable",
  currency: (r,l) => l.currency = "EUR",
  wrongMode: (r,l) => l.processing_mode = "standard",
  wrongUnit: (r,l) => l.charges[0].unit = "per_request",
  duplicateRate: (r,l) => l.charges.push(l.charges[0]),
  mismatchedRegion: (r,l) => l.region_policy.pricing_geography = "unknown",
  wrongCharge: (r,l) => l.charges[0].id = "foreign",
  missingCache: (r,l) => l.charges = l.charges.filter(c=>c.component!=="cached_input"),
  missingOutput: (r,l) => l.charges = l.charges.filter(c=>c.component!=="output"),
  retired: r => r.status = "retired",
  restricted: r => r.access_status = "restricted",
  unresolved: r => r.binding_status = "unresolved",
  conflict: r => r.pricing_tiers = [{id:"bad"}],
};
for (const [name, mutate] of Object.entries(changes)) {
  test("reject " + name, async () => {
    const row = structuredClone(tiered.find(m => m.model_id === sample.modelId));
    mutate(row,row.price_records.find(r=>r.processing_mode==="batch" && r.context_class==="long"));
    const fetchImpl = async () => ({ok:true,json:async()=>({...data,models:[row]})});
    await assert.rejects(esm.estimateCost({...sample,fetchImpl,batch:true,cachedInputTokens:1}),esm.PricingDataError);
  });
}

test("no tier substitute for GPT-5.5 Pro Batch, including a one-token overrun", async () => {
  const request = {...live,modelId:"gpt-5.5-pro",inputTokens:272000,outputTokens:1000,batch:true};
  assert.match((await esm.estimateCost(request)).pricesUsed.tierId, /:batch:short:/);
  await assert.rejects(esm.estimateCost({...request,inputTokens:272001}),esm.UnsupportedPricingError);
});

test("restricted, unbound and retired rows remain queryable but never get current quotes", async () => {
  for (const options of [live,offline]) {
    const session = await esm.loadPricingSession(options);
    const catalog = session.catalog;
    for (const model of catalog.models.filter(m => m.status === "retired" || m.bindingStatus === "unresolved" ||
      ["existing_users_only","restricted"].includes(m.accessStatus))) {
      assert.throws(() => session.estimate({...sample,modelId:model.modelId}),esm.UnsupportedPricingError);
    }
  }
});

test("private quote catalog cannot be replaced by legacy or edited objects", async () => {
  for (const lib of [esm,cjs]) {
    assert.equal(lib.estimateFromModel, undefined);
    assert.equal(lib.compareFromCatalog, undefined);
    const session = await lib.loadPricingSession(live);
    const restricted = session.catalog.models.find(m=>m.accessStatus==="restricted");
    const modelId = restricted.modelId;
    Object.assign(restricted,{status:"active",accessStatus:"public",pricingIssue:undefined});
    assert.throws(()=>session.estimate({...sample,modelId,model:restricted}),lib.UnsupportedPricingError);
    assert.throws(()=>session.compare([modelId],{...sample,accessAssumption:"restricted"}),lib.UnsupportedPricingError);
  }
});

test("restricted conditions never override identity, retirement, or existing-user limits", async () => {
  for (const options of [live,offline]) {
    const session = await esm.loadPricingSession(options);
    for (const m of session.catalog.models) {
      const quote = () => session.estimate({...sample,modelId:m.modelId,accessAssumption:"restricted"});
      if (["bedrock-claude-mythos-5-1","bedrock-claude-mythos-5-2"].includes(m.modelId)) {
        assert.equal(m.accessStatus,"restricted");
        assert.equal(quote().accessAssumption,"restricted");
        assert.throws(()=>session.estimate({...sample,modelId:m.modelId}),esm.UnsupportedPricingError);
      } else if (m.accessStatus==="restricted" && m.status==="active" && m.bindingStatus==="approved") {
        assert.equal(quote().accessAssumption,"restricted");
        assert.ok(quote().total>0);
      } else assert.throws(quote,esm.PricingDataError);
    }
    const batch = {...sample,modelId:"claude-mythos-5-1",accessAssumption:"restricted",batch:true};
    near(session.estimate(batch).total,1.025);
    assert.throws(()=>session.estimate({...batch,cachedInputTokens:1}),esm.PricingDataError);
    assert.throws(()=>session.estimate({...batch,modelId:"gpt-6-cyber"}),esm.PricingDataError);
  }
});

for (const [name,mutate] of Object.entries({
  old: d=>d.generated_at="2025-01-01T00:00:00Z",
  undated: d=>delete d.generated_at,
  invalid: d=>d.generated_at="invalid",
  noAccess: (_,r)=>delete r.access_status,
  public: (_,r)=>r.access_status="public",
  noBinding: (_,r)=>delete r.binding_status,
  noProof: (_,r)=>delete r.binding_evidence,
  noAccessProof: (_,r)=>delete r.access_evidence,
  noContract: (_,r)=>delete r.price_records,
  wrongPrice: (_,r)=>r.pricing.input++,
  unverified: (_,r)=>r.price_records[0].verification_status="unknown",
})) {
  test("conditional estimate fails closed: "+name,async()=>{
    const row=structuredClone(data.models.find(r=>r.model_id==="claude-mythos-5-1"));
    const doc={...data,models:[row]};
    mutate(doc,row);
    const pending=esm.loadPricingSession({fetchImpl:async()=>({ok:true,json:async()=>doc})});
    if (name==="undated") return assert.rejects(pending,/missing generated_at/);
    const session=await pending;
    assert.equal(session.catalog.models[0].modelId,row.model_id);
    for (const accessAssumption of [undefined,"restricted"]) {
      assert.throws(()=>session.estimate({...sample,modelId:row.model_id,accessAssumption}),esm.UnsupportedPricingError);
    }
  });
}

test("replaying stripped rows cannot revive denied models or flatten known tiers", async () => {
  const models = structuredClone(data.models.filter(r => tiered.includes(r) || r.status==="retired" ||
    r.binding_status==="unresolved" || ["restricted","existing_users_only"].includes(r.access_status)));
  for (const row of models) {
    row.status="active";
    for (const key of ["access_status","binding_status","price_records","pricing_tiers"]) delete row[key];
  }
  const session=await esm.loadPricingSession({fetchImpl:async()=>({ok:true,json:async()=>({...data,models})})});
  for (const {model_id:modelId} of models) {
    assert.throws(()=>session.estimate({...sample,modelId}),esm.UnsupportedPricingError);
    assert.throws(()=>session.compare([modelId],sample),esm.UnsupportedPricingError);
  }
});

for (const [format, lib] of Object.entries({esm, cjs})) {
  test(format + ": Codestral cutoff applies to existing sessions and replayed catalogs", async () => {
    const original = Date.now;
    const cutoff = Date.parse("2026-12-31T12:00:00Z");
    const id = "codestral-2508";
    const workload = {modelId:id, inputTokens:1000, outputTokens:500, requests:1000};
    try {
      for (const options of [live, offline, {source:"bundled"}]) {
        Date.now = () => cutoff - 1;
        const session = await lib.loadPricingSession(options);
        if (options === live) {
          for (const batch of [false,true]) assert.throws(()=>session.estimate({...workload,batch}), /Retired model/);
        } else {
          near(session.estimate(workload).total, 0.75);
          near(session.estimate({...workload,batch:true}).total, 0.375);
        }
        const historical = await lib.getPrice(id, options);
        const embed = await lib.getPrice("codestral-embed-2505", options);
        session.catalog.models.find(m => m.modelId === id).status = "active";
        for (const delta of [0, 1, 86400000]) {
          Date.now = () => cutoff + delta;
          for (const batch of [false,true]) {
            assert.throws(() => session.estimate({...workload,batch}), /historical prices only/);
            assert.throws(() => session.compare(["gpt-5.4-mini",id], {...workload,batch}), /historical prices only/);
          }
          await assert.rejects(lib.estimateCost({...options,...workload,cachedInputRatio:0.5}), /historical prices only/);
          const fact = await lib.getPrice(id,options);
          assert.deepEqual(fact.pricing,historical.pricing);
          assert.match(fact.pricingIssue,/historical prices only/);
          assert.deepEqual(await lib.getPrice(embed.modelId,options),embed);
        }
      }
      for (const modelId of [id,"codestral-latest","mistral-ai/codestral-2508","codestral-25-08","Codestral"]) {
        const doc = structuredClone(data);
        const row = doc.models.find(m => m.model_id === id);
        row.status = "active";
        row.model_id = modelId;
        delete row.price_records;
        const fetchImpl = async () => ({ok:true,json:async()=>doc});
        await assert.rejects(lib.estimateCost({...workload,modelId,fetchImpl}), /historical prices only/);
      }
    } finally { Date.now = original; }
  });
}

for (const [format, lib] of Object.entries({esm, cjs})) {
  test(format + ": Vertex Flash reselects dated rates in held sessions and ignores replayed snapshots", async () => {
    const clock = Date.now;
    const early = Date.parse("2026-12-31T10:00Z"), late = Date.parse("2027-01-01T12:00Z");
    try {
      for (const options of [live, offline, {source:"bundled"}]) {
        for (const modelId of ["vertex-gemini-3.7-flash","vertex-gemini-3.8-flash"]) {
          Date.now = () => early - 1;
          const session = await lib.loadPricingSession(options);
          const held = session.catalog.models.find(m => m.modelId === modelId);
          const copy = structuredClone(held);
          const workload = {modelId,inputTokens:1000,outputTokens:500,requests:1000};
          for (const time of [early-1,early,late-1,late,late+1]) {
            Date.now = () => time;
            const blocked = time >= early && time < late;
            const factor = time < early ? 1 : 2;
            assert.equal(held.pricing.input,blocked ? null : 0.75*factor);
            assert.equal((await lib.getPrice(modelId,options)).pricing.input,held.pricing.input);
            for (const batch of [false,true]) for (const cachedInputRatio of [0,0.5]) {
              const w = {...workload,batch,cachedInputRatio,model:copy,catalog:session.catalog,...options};
              if (blocked) {
                assert.throws(() => session.estimate(w),lib.UnsupportedPricingError);
                assert.throws(() => session.compare([modelId],w),lib.UnsupportedPricingError);
                await assert.rejects(lib.estimateCost(w),lib.UnsupportedPricingError);
              } else {
                const expected = (cachedInputRatio ? 2.2875 : 2.625)*factor/(batch ? 2 : 1);
                near(session.estimate(w).total,expected);
                near(session.compare([modelId],w)[0].total,expected);
                near((await lib.estimateCost(w)).total,expected);
                assert.match(held.rateNotice,factor === 1 ? /50% promotional credits/ : /without promotional credits/);
              }
            }
          }
        }
      }
    } finally { Date.now = clock; }
  });

  test(format + ": malformed, stale or mismatched Vertex Flash records never fall back to flat rates", async () => {
    const clock = Date.now;
    try {
      Date.now = () => Date.parse("2027-01-03T00:00Z");
      const modelId = "vertex-gemini-3.8-flash";
      const mutations = [
        m => delete m.price_records, m => m.price_records.pop(),
        m => m.price_records[4].effective_from = "2026-12-31",
        m => m.price_records[0].effective_until = "2026-12-30",
        m => m.price_records[5].charges.pop(),
        m => m.price_records[4].charges[0].amount = "0.75",
        m => m.price_records[5].charges[1].unit = "per_hour",
        m => m.price_records[5].processing_mode = "standard",
        m => m.price_records[4].verification_status = "unverified",
        m => m.price_records[4].region_policy.pricing_geography = "regional",
        m => m.price_records[5] = m.price_records[4],
        m => m.provider_id = "google-gemini", m => m.status = "retired",
        m => m.binding_status = "unresolved", (_,d) => d.generated_at = "2020-01-01T00:00Z",
      ];
      for (const mutate of mutations) {
        const d = structuredClone(data);
        mutate(d.models.find(m => m.model_id === modelId),d);
        const session = await lib.loadPricingSession({fetchImpl:async()=>({ok:true,json:async()=>d})});
        const held = session.catalog.models.find(m=>m.modelId===modelId);
        assert.equal(held.pricing.input,null);
        assert.throws(()=>session.estimate({modelId,inputTokens:1,outputTokens:1}),lib.UnsupportedPricingError);
      }
    } finally { Date.now = clock; }
  });
}

for (const lib of [esm, cjs]) {
  test("Gemini API held quotes, old Pages, offline and Batch cache contracts", async () => {
    const clock = Date.now;
    const early = Date.parse("2026-12-31T10:00Z"), late = Date.parse("2027-01-01T12:00Z");
    const old = JSON.parse(await readFile(new URL("../../../data/snapshots/2027-01-01/prices.json", import.meta.url)));
    try {
      for (const options of [live, offline, {fetchImpl:async () => ({ok:true,json:async()=>old})}]) {
        Date.now = () => early - 1;
        const s = await lib.loadPricingSession(options);
        for (const modelId of ["gemini-3.6-flash", "gemini-3.8-flash"]) {
          const held = s.catalog.models.find(m => m.modelId === modelId);
          for (const time of [early-1,early,late-1,late,late+1]) {
            Date.now = () => time;
            const blocked = time >= early && time < late;
            assert.equal(held.pricing.input, blocked ? null : time < early ? .75 : 1.5);
            for (const batch of [false,true]) for (const cachedInputRatio of [0,.5,1]) {
              const w = {modelId,inputTokens:1000,outputTokens:100,requests:1000,batch,cachedInputRatio};
              if (blocked) {
                assert.throws(() => s.estimate(w),lib.UnsupportedPricingError);
                assert.throws(() => s.compare([modelId],w),lib.UnsupportedPricingError);
              } else {
                const expected = (2.25-1.35*cachedInputRatio)*(batch ? .5 : 1)*(time < early ? .5 : 1);
                near(s.estimate(w).total,expected);
                near(s.compare([modelId],w)[0].total,expected);
              }
            }
          }
        }
        for (const [modelId,total] of [["gemini-3.1-flash-lite",.14375],["gemini-3.5-flash-lite",.2075]]) {
          near(s.estimate({modelId,inputTokens:1000,outputTokens:100,requests:1000,batch:true,cachedInputRatio:.5}).total,total);
        }
      }
      for (const modelId of ["gemini-3.6-flash","gemini-3.8-flash","gemini-3.1-flash-lite","gemini-3.5-flash-lite"]) {
        for (const mutate of [m=>delete m.price_records,m=>m.price_records.pop(),
          m=>m.price_records[0].charges[0].amount="0",m=>m.price_records[0].charges[0].unit="per_hour",
          m=>m.provider_id="google-cloud",m=>m.price_records.push(m.price_records[0])]) {
          const m=structuredClone(data.models.find(r=>r.model_id===modelId));
          mutate(m);
          const s=await lib.loadPricingSession({fetchImpl:async()=>({ok:true,json:async()=>({...data,models:[m]})})});
          assert.throws(()=>s.estimate({modelId,inputTokens:1000,outputTokens:100,batch:true,cachedInputRatio:.5}));
        }
      }
    } finally { Date.now=clock; }
  });
}
