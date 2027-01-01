# ai-api-pricing-mcp

Read-only MCP server for the source-linked [AICostBudget AI API Pricing Dataset](https://aicostbudget.com/en/datasets/ai-api-pricing). It exposes model prices, filtered model lists, monthly cost estimates, comparisons, and price-change events. Every successful result includes official provider source URL(s), a verification date, and an AICostBudget page link.

Data, history and issue tracker: [aicostbudget/ai-api-pricing-data on GitHub](https://github.com/aicostbudget/ai-api-pricing-data). Spot a wrong price? [Open an issue](https://github.com/aicostbudget/ai-api-pricing-data/issues) with the official source link.

The server writes no files, collects no telemetry, and uses only these public endpoints at runtime:

- `https://aicostbudget.github.io/ai-api-pricing-data/api/v1/prices.json`
- `https://raw.githubusercontent.com/aicostbudget/ai-api-pricing-data/main/data/price-change-events/events.jsonl`
- `https://aicostbudget.com/sitemap.xml`

If the pricing service is unreachable or price-change loading fails, the response explicitly reports that the bundled fallback was used. Model-page links are emitted only when present in the sitemap; otherwise the server links to `https://aicostbudget.com/en/models`.

## Upgrading to 0.3

This server pins ai-api-pricing 0.2.4. Use exact model IDs or exact display names for costs. Estimates and comparisons select the rate from one request before multiplying by monthly volume. Both accept `use_batch` and `cached_input_ratio`. List filters apply to base prices. Historical events cannot price a different long-context rate. Refresh the bundled data explicitly before packing. Use `npm run refresh-bundles -- --offline` in this package to retain cached page links without fetching the sitemap.

From December 31, 2026 at 12:00 UTC, Codestral 25.08 rates are available for historical reference only. The server blocks new estimates, comparisons and price impact calculations for this model. Codestral Embed is unaffected.

## Vertex Gemini Flash price change

Vertex Gemini 3.7 and 3.8 Flash estimates use Global rates. Through December 31, 2026, the estimate assumes you can use the full 50% credit on eligible net spend. Your invoice can be higher. Credits expire 30 days after issuance.

Gemini API 3.6 and 3.8 Flash use dated rates online and offline. Gemini 3.1 and 3.5 Flash-Lite support Batch cache reads. Google gives a January 1, 2027 start date without a settlement time zone. As a precaution, current quotes pause from December 31 at 10:00 UTC until January 1 at 12:00 UTC. At that point Standard and Batch estimates, including cache reads, use the new rates. Historical events keep their original prices.

Check `rateNotice` and `pricingIssue` before using a price. The same safeguards apply offline. Regional surcharges, cache storage and grounding are excluded.

## Run

Node.js 18 or newer is required.

```bash
npx -y ai-api-pricing-mcp
```

## Claude Desktop

Add this entry under `mcpServers` in `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "ai-api-pricing": {
      "command": "npx",
      "args": ["-y", "ai-api-pricing-mcp"]
    }
  }
}
```

Restart Claude Desktop after saving the file.

## Install in Claude Desktop (MCPB)

For version 0.3.5, use `npx -y ai-api-pricing-mcp@0.3.5`. Desktop bundles are published separately. Check the filename before installing: the 0.2.0 and 0.1.0 bundles lack newer safeguards.

For bundled versions, the maintainer creates the GitHub Release and attaches `ai-api-pricing-mcp-<version>.mcpb`. Download the bundle from [GitHub Releases](https://github.com/aicostbudget/ai-api-pricing-data/releases), then double-click it or drag it into **Claude Desktop → Settings → Extensions** to install it.

## Claude Code

```bash
claude mcp add ai-api-pricing -- npx -y ai-api-pricing-mcp
```

## Cursor

Create `.cursor/mcp.json` in a project, or `~/.cursor/mcp.json` for global use:

```json
{
  "mcpServers": {
    "ai-api-pricing": {
      "command": "npx",
      "args": ["-y", "ai-api-pricing-mcp"]
    }
  }
}
```

## VS Code

Create `.vscode/mcp.json`:

```json
{
  "servers": {
    "ai-api-pricing": {
      "type": "stdio",
      "command": "npx",
      "args": ["-y", "ai-api-pricing-mcp"]
    }
  }
}
```

## Tools

- `get_model_price({ model })`
- `list_models({ provider?, max_input_price?, max_output_price? })`
- `estimate_monthly_cost({ model, input_tokens_per_request, output_tokens_per_request, requests_per_month, cached_input_ratio?, short_context?, endpoint?, processing_mode?, modality?, cache_write_5m_tokens?, cache_write_1h_tokens?, use_batch?, access_assumption? })`
- `compare_models({ models, input_tokens_per_request, output_tokens_per_request, requests_per_month, cached_input_ratio?, short_context?, endpoint?, processing_mode?, modality?, cache_write_5m_tokens?, cache_write_1h_tokens?, use_batch? })`
- `price_changes({ since?, provider? })`
- `get_price_impact({ model, input_tokens_per_request, output_tokens_per_request, requests_per_month, cached_input_ratio?, since?, include_scheduled?, endpoint?, processing_mode?, modality?, use_batch?, cache_write_5m_tokens?, cache_write_1h_tokens? })`

`get_price_impact` prices every recorded same-model price change against your workload: the monthly cost before and after each change, the difference, and whether the change is already in effect or only announced. It uses the standard per-1M-token rates in the price-change events. When an event lacks a price your workload needs, that change is listed as not priced with the reason, and a net total over the changes in effect is given only when none of them was left out and each change starts from the price the previous one set. It refuses workloads that the catalog prices from a different tier (for example a long-context tier), and models billed by time of day are not priced. Changes before the first event in the feed are not covered; the result states the feed's start date.

Model matching accepts exact IDs and display names. A fuzzy query that matches multiple models returns an explicit “Did you mean” list instead of silently choosing one. Cost estimates refuse missing required prices; they never substitute a standard, cache, or batch rate.

## Demo transcript

```text
User: Get the price of gpt-4.1.
Assistant → get_model_price: GPT-4.1; input 2, cached input 0.5, output 8 USD per 1M tokens; official source and verified date included.

User: List OpenAI models with input price at most $2 per million tokens.
Assistant → list_models: Matching model IDs and source-linked rates.

User: Estimate 1,000 monthly requests with 1,000 input and 100 output tokens on gpt-4.1.
Assistant → estimate_monthly_cost: $2.80 before taxes, contracts, credits, or provider rounding.

User: Compare gpt-4.1 and claude-haiku-5-5 for that workload.
Assistant → compare_models: Results sorted from lowest to highest estimated total.

User: Show OpenAI price changes since 2026-01-01.
Assistant → price_changes: Up to 20 newest matching events with source URLs and the price monitor link.

User: What did the recorded price changes do to that gpt-4.1 workload?
Assistant → get_price_impact: Each change in effect or announced, with the monthly cost before and after, and a net total only when every change in effect could be priced.
```

## Troubleshooting

- **Client cannot start `npx`:** install Node.js 18+ and ensure `node` and `npx` are on the client application's PATH.
- **First launch is slow:** `npx` may need to download the package once. Corporate proxies must allow the npm registry and the three documented runtime URLs.
- **Bundled fallback appears:** the pricing endpoint timed out, was unreachable, or returned a server error. Invalid live pricing is rejected. The response remains usable but may be older; inspect its verification date.
- **Missing-price error:** the requested cache, batch, input, or output rate is not present. Change the workload only if that matches the real provider billing mode; the server will not guess.
- **A model links to `/en/models`:** the model-specific URL was absent from the current sitemap and the index link is intentional.

### Access and packaging

Historical lookup does not imply current eligibility. Retired, existing-users-only and unresolved models cannot be quoted. Only single-model estimates with the exact restricted ID and `access_assumption: "restricted"` allow a conditional restricted budget. This does not verify account access. Comparisons and price impact never opt in. Live snapshots older than the bundled baseline or containing an invalid generation date are lookup-only. Documents missing the required timestamp are rejected.

Build workspaces explicitly before packing. Prepack checks the approved local snapshots, pinned dependency and compiled output without refreshing files or contacting the network.

## Scoped estimates

An estimate describes one request multiplied by the number of requests. Check the returned assumptions before comparing totals.

- Bedrock Mythos 5.1 and 5.2 are Preview scenarios. Use the exact ID and `access_assumption` set to `restricted` for one model. Global is the base. `endpoint` accepts `us-geo` for both and `eu-geo` for 5.2. Geo adds 10%.
- Vertex Haiku 5.5 uses Global or `regional` (+10%). At exactly 100,000 prompt tokens, the table and footnote disagree. The estimate fails instead of assigning a tier.
- Vertex Opus 5.5 requires `short_context` set to true. Use Global or `us-multi` (+10%). EU cache rates conflict and single-region estimates are excluded.
- These cloud scenarios exclude Batch. Include disjoint `cache_write_5m_tokens` and `cache_write_1h_tokens` in total prompt tokens. Omit the cache read ratio when specifying writes.
- Gemini 3.8 Flash TTS and Flash Lite TTS require `modality` set to `text-to-audio` and audio output tokens. Choose `processing_mode` from standard, batch, flex or priority. From 2026-12-31 10:00 UTC until 2027-01-01 12:00 UTC pricing is blocked because the billing time zone is uncertain. Gemini 3.5 transcription requires `audio-to-text`. Streaming estimates cover text tokens only.
- DeepSeek Flash and V4 Pro show peak budgets. Kimi K2 and affected OpenAI shutdown windows preserve historical lookup without implying that an endpoint is available. The package does not confirm provider access or issue fresh verification receipts.

Price impact accepts only standard Global text rates. Comparisons cannot opt into restricted access.
