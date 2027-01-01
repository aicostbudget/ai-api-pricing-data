import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import {loadPricingSession, UnsupportedPricingError} from "../dist/esm/index.js";

const data = JSON.parse(await readFile(new URL("../../../api/v1/prices.json", import.meta.url)));
const near = (a,b) => assert.ok(Math.abs(a-b)<1e-10, a+" vs "+b);
for (const [label,options] of Object.entries({
  live:{fetchImpl:async()=>({ok:true,json:async()=>data})},
  fallback:{fetchImpl:async()=>{throw Error("offline")}},
  bundled:{source:"bundled"}
})) {
  test(label+" scoped quotes, reads, writes and region",async()=>{
    const s=await loadPricingSession(options);
    const quote=(modelId,opts={})=>s.estimate({modelId,inputTokens:1000,outputTokens:100,requests:1000,...opts});
    const deny=(id,opts)=>assert.throws(()=>quote(id,opts),UnsupportedPricingError);
    const h="vertex-claude-haiku-5-5", o="vertex-claude-opus-5-5", m="bedrock-claude-mythos-5-1";
    deny(h,{inputTokens:100000});
    deny(h,{batch:true});
    near(quote(h,{inputTokens:99999}).total,10.0499);
    near(quote(h,{inputTokens:100001,endpoint:"regional",cachedInputTokens:1,cacheWrite5mTokens:1,cacheWrite1hTokens:1}).total,
      (99998*.5+.05+.625+1+250)*1.1/1000);
    deny(o,{endpoint:"regional"});
    deny(o,{endpoint:"eu-geo"});
    deny(o,{batch:true});
    near(quote(o,{endpoint:"us-multi",cachedInputTokens:500,shortContext:true}).total,4.51);
    deny(m,{});
    const restricted={accessAssumption:"restricted"};
    deny(m,{...restricted,endpoint:"eu-geo"});
    deny(m,{...restricted,batch:true});
    near(quote(m,{...restricted,endpoint:"us-geo"}).total,16.5);
    near(quote("bedrock-claude-mythos-5-2",{...restricted,endpoint:"eu-geo"}).total,13.2);
    deny(h,{cacheWrite1hTokens:500,cachedInputTokens:501});
    deny("gemini-3.5-transcribe",{});
    near(quote("gemini-3.5-transcribe",{modality:"audio-to-text"}).total,3.2);
    deny("gpt-realtime-2.1",{modality:"audio-to-text"});
  });
  test(label+" time windows on a held session",async()=>{
    const old=Date.now;
    try {
      Date.now=()=>Date.UTC(2026,11,30);
      const s=await loadPricingSession(options);
      const opts={inputTokens:1e6,outputTokens:1e6};
      for (const [id,time] of [["kimi-k2.6",Date.UTC(2027,0,1)],["kimi-k2.7-code",Date.UTC(2027,0,1)],
        ["gpt-4.1",Date.UTC(2027,0,13,10)],["gpt-4o",Date.UTC(2027,0,13,10)],
        ["gpt-4o-mini",Date.UTC(2027,0,13,10)],["gpt-5.4-nano",Date.UTC(2027,2,31,10)]]) {
        Date.now=()=>time-1;
        if (id.startsWith("kimi-")) {
          assert.throws(()=>s.estimate({modelId:id,...opts}),/lifecycle, access or identity restriction/);
          assert.equal(s.catalog.models.find(m=>m.modelId===id).accessStatus,"existing_users_only");
        } else assert.ok(s.estimate({modelId:id,...opts}).total>0);
        Date.now=()=>time;
        assert.throws(()=>s.estimate({modelId:id,...opts}),/historical prices only/);
        assert.throws(()=>s.compare([id],opts),UnsupportedPricingError);
      }
      for(const row of data.models.filter(x=>/^gemini-3\.8-flash(-lite)?-tts$/.test(x.model_id))) {
        for(const record of row.price_records) {
          const quote=()=>s.estimate({...opts,modelId:row.model_id,modality:"text-to-audio",processingMode:record.processing_mode});
          Date.now=()=>Date.UTC(2026,11,31,10);
          assert.throws(quote,UnsupportedPricingError);
          Date.now=()=>record.effective_until ? Date.UTC(2026,11,31,10)-1 : Date.UTC(2027,0,1,12);
          near(quote().total,record.charges.reduce((a,c)=>a+Number(c.amount),0));
        }
      }
    } finally {Date.now=old}
  });
}

test("scoped rate or identity mutations never grant a quote",async()=>{
  for (const mutate of [m=>m.pricing.input++,m=>m.price_records.pop(),m=>m.price_records[0].charges.reverse(),
    m=>m.access_status="public",m=>m.binding_status="approved",m=>m.status="retired"]) {
    const doc=structuredClone(data);
    const modelId="bedrock-claude-mythos-5-1";
    mutate(doc.models.find(m=>m.model_id===modelId));
    const s=await loadPricingSession({fetchImpl:async()=>({ok:true,json:async()=>doc})});
    assert.throws(()=>s.estimate({modelId,inputTokens:1,outputTokens:1,accessAssumption:"restricted"}),UnsupportedPricingError);
  }
});
