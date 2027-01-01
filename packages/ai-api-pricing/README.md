# ai-api-pricing

Zero-runtime-dependency TypeScript/JavaScript access to the source-linked [AICostBudget AI API Pricing Dataset](https://aicostbudget.com/en/datasets/ai-api-pricing).

Data, history and issue tracker: [aicostbudget/ai-api-pricing-data on GitHub](https://github.com/aicostbudget/ai-api-pricing-data). Spot a wrong price? [Open an issue](https://github.com/aicostbudget/ai-api-pricing-data/issues) with the official source link.

```bash
npm install ai-api-pricing
```

```js
import { estimateCost } from "ai-api-pricing";
const estimate = await estimateCost({
  modelId: "gpt-4.1", inputTokens: 1_000, outputTokens: 100, requests: 1_000,
});
console.log(estimate.total, estimate.officialSourceUrl, estimate.lastVerifiedAt);
```

The package exports `loadPrices`, `getPrice`, `listModels`, `estimateCost`, and `compareModels`. Live loading uses the GitHub Pages JSON with a 10-second timeout and falls back to the bundled snapshot on transport failures or server errors. Check the returned `source` field to distinguish `live` from `bundled` data. Missing required prices raise a typed `MissingPriceError`; the package never substitutes another rate.

## Migrating to 0.2

Token counts describe one request. For repeated identical requests use `requests` (default 1). Do not pass monthly totals as a single prompt. For mixed request sizes estimate each size separately and sum the results. Input includes cache reads. Use either `cachedInputTokens` per request or `cachedInputRatio` (rounded once over the total). Cache writes and regional surcharges are not estimated.

The default quote uses the published base region for each model. Standard and explicit Batch select separate whole-request tiers. Inspect `pricesUsed.tierId`; a missing eligible tier, a restricted or retired model, and ambiguous contracts cannot be priced. A tier's `cachedInput` can be null. Malformed live data does not trigger a retry with older prices. Offline results reflect the bundled snapshot, not current access guarantees. For a single loaded catalog use `loadPricingSession()` and its ID-based `estimate` and `compare` methods.

## Vertex Gemini Flash price change

Vertex Gemini 3.7 and 3.8 Flash estimates use Global rates. Through December 31, 2026, the estimate assumes you can use the full 50% credit on eligible net spend. Your invoice can be higher. Credits expire 30 days after issuance.

Google gives a January 1, 2027 start date without a settlement time zone. As a precaution, current quotes pause from December 31 at 10:00 UTC until January 1 at 12:00 UTC. At that point Standard and Batch estimates, including cache reads, use the new rates. Historical events keep their original prices.

Check `rateNotice` and `pricingIssue` before using a price. The same safeguards apply offline. Regional surcharges, cache storage and grounding are excluded.

## From price per token to cost per result

A price estimate is the cost of one call. To measure what one *correct* result costs on your models, including retries and reasoning tokens, use the open [LLM cost-per-task benchmark](https://github.com/aicostbudget/llm-cost-per-task-benchmark): 16 tasks with code-only validators, run with your own API keys, priced from this dataset.

## Refresh the bundled snapshot

From the repository root, run:

```bash
npm run refresh-bundle --workspace ai-api-pricing
```

The generator reads the checked-in `api/v1/prices.json`, embeds its `generated_at` value, and rewrites `src/generated/bundled.ts`. Review and commit that generated file with the package change.

## Data license and citation

Code is MIT-licensed. Pricing data is licensed under [CC BY 4.0](../../LICENSE-DATA). Attribution: **AICostBudget AI API Pricing Dataset**, https://aicostbudget.com/en/datasets/ai-api-pricing, DOI [10.5281/zenodo.23087250](https://doi.org/10.5281/zenodo.23087250).

Prices are verified against official provider pages; always confirm before billing decisions.

### Access and packaging

Historical lookup does not imply current eligibility. Retired, existing-users-only and unresolved models cannot be quoted. Only single-model estimates with the exact restricted ID and `accessAssumption: "restricted"` allow a conditional restricted budget. This does not verify account access. Comparisons and price impact never opt in. Live snapshots older than the bundled baseline or containing an invalid generation date are lookup-only. Documents missing the required timestamp are rejected.

Build workspaces explicitly before packing. Prepack checks the approved local snapshots, pinned dependency and compiled output without refreshing files or contacting the network.

## Scoped estimates

An estimate describes one request multiplied by the number of requests. Check the returned assumptions before comparing totals.

- Bedrock Mythos 5.1 and 5.2 are Preview scenarios. Use the exact ID and `accessAssumption` set to `restricted` for one model. Global is the base. `endpoint` accepts `us-geo` for both and `eu-geo` for 5.2. Geo adds 10%.
- Vertex Haiku 5.5 uses Global or `regional` (+10%). At exactly 100,000 prompt tokens, the table and footnote disagree. The estimate fails instead of assigning a tier.
- Vertex Opus 5.5 requires `shortContext` set to true. Use Global or `us-multi` (+10%). EU cache rates conflict and single-region estimates are excluded.
- These cloud scenarios exclude Batch. Include disjoint `cacheWrite5mTokens` and `cacheWrite1hTokens` in total prompt tokens. Omit the cache read ratio when specifying writes.
- Gemini 3.8 Flash TTS and Flash Lite TTS require `modality` set to `text-to-audio` and audio output tokens. Choose `processingMode` from standard, batch, flex or priority. From 2026-12-31 10:00 UTC until 2027-01-01 12:00 UTC pricing is blocked because the billing time zone is uncertain. Gemini 3.5 transcription requires `audio-to-text`. Streaming estimates cover text tokens only.
- DeepSeek Flash and V4 Pro show peak budgets. Kimi K2 and affected OpenAI shutdown windows preserve historical lookup without implying that an endpoint is available. The package does not confirm provider access or issue fresh verification receipts.
