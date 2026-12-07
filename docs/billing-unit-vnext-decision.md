# Billing Unit vNext decision (2026-08-29)

## Decision

Keep the public V1 token columns unchanged. Continue to use
`input_price_per_1m_tokens`, `cached_input_price_per_1m_tokens`, and
`output_price_per_1m_tokens` only for token prices. Extend the internal V2
charge-unit vocabulary additively so later records can express
`per_1m_characters`, `per_1000_pages`, `per_minute`, `per_second`, `per_image`,
`per_request`, and `per_text_input`, plus `per_1m_tokens_per_hour`.
`per_text_input` is reserved
for an explicitly billed text input event inside a longer-lived session and
must not be flattened to `per_request` or a token price. The compound token-hour unit is reserved for prices
that explicitly depend on both stored token quantity and storage duration; it
must not be flattened into either `per_1m_tokens` or `per_hour`.
A future public schema can expose these records through structured pricing
components while retaining the V1 scalar columns as nullable compatibility
fields.

## Per-million-character billing

`per_1m_characters` is reserved for prices billed from the number of input
text characters, such as text-to-speech input. Its numeric quantity semantics
match `per_1m_tokens`: a unit price represents 1,000,000 measured units, so
`billing_quantity` is 1,000,000. The measured unit remains characters. It must
not be converted to tokens or minutes, and it must not populate the V1 token
price columns.

## Gemini 3.6 and 3.7 consumption-option coverage

The public V1 scalar contract continues to describe the current Standard
token prices. Structured V2 PriceRecords cover Standard and Batch across the
2026 introductory and 2027 standard-price periods. Batch context-cache reads
are included as `cached_input` charges on the Batch PriceRecords; their values
are USD 0.0375 per 1M tokens through 2026-12-31 and USD 0.075 starting
2027-01-01. The canonical source field is `batch_cached_input`.

Flex and Priority are intentionally not covered in this hotfix. Although V2
can represent their processing modes and token charges, adding them would
expand the product's currently implemented Standard/Batch coverage and needs a
separate consumer/default-selection decision. Flex currently matches Batch
pricing. Priority is USD 1.35 input, USD 0.135 cached input, and USD 6.75 output
per 1M tokens through 2026-12-31, changing to USD 2.70, USD 0.27, and USD 13.50
on 2027-01-01. Cache-storage, grounding, and other separately billed features
also remain outside the current scalar contract.

The Dataset and pricing pages must therefore be described as Standard plus
Batch coverage, not complete coverage of every Google consumption option.

## Cohere Parse v5

Cohere documents `parse-v5.0` at USD 1.50 per 1,000 pages. The current
canonical V1 model schema requires `pricing.unit = "1M tokens"`, so Parse is
not added to the formal Dataset in this hotfix. No token price field is
populated for it. The official sources are:

- https://docs.cohere.com/changelog/parse
- https://docs.cohere.com/v2/docs/parse
- https://cohere.com/blog/parse

## Voxtral 3 exclusions and Cohere Rerank 5

Mistral documents `voxtral-mini-tts-3-0` at USD 13 per 1 million characters.
It is included in canonical using the `per_1m_characters` unit at USD 13 / 1M
characters; the price is not converted into tokens, requests, or time.
Mistral also documents the distinct `voxtral-mini-tts-realtime-3-0` model ID,
but does not publish a separate official price for it. Its price therefore
remains unproven and it is not added to canonical.

The Mistral Voice Agents API is priced at USD 0.04 per minute when Mistral
Small 4 performs reasoning and USD 0.08 per minute with a larger reasoning
model. These rates describe an end-to-end workflow billing contract, not the
price of one model, so they are not added to the model table.

Official Mistral sources:

- https://mistral.ai/news/voxtral-3
- https://docs.mistral.ai/studio/audio/overview
- https://docs.mistral.ai/studio/audio/text-to-speech/overview

Cohere released `rerank-v5.0-pro` and `rerank-v5.0-fast` on 2026-10-21
with a 32k-token context window and support for more than 100 languages.
Cohere's public pricing page lists only Model Vault instance prices for both
models: Medium at USD 4 per hour or USD 2,500 per month. It does not prove a
direct API per-call price. The instance prices are not converted to a
per-request rate and Rerank 4 pricing is not reused.

`RERANK_5_DIRECT_API_PRICE = NOT PROVEN`

Official Cohere sources:

- https://docs.cohere.com/changelog
- https://cohere.com/pricing

## Gemini Omni Flash

Google released `gemini-omni-1.1-flash` GA on 2026-08-27 and announced that
`gemini-omni-flash-preview` will be deprecated on 2026-09-30. Standard input
is USD 1.50 per 1M text/image/video/audio tokens; output is modality-dependent:
USD 9.00 per 1M text tokens and USD 17.50 per 1M video tokens, with video also
described as approximately USD 0.10 per second at 720p. A single V1
`output_price_per_1m_tokens` value cannot represent that safely, so neither
Omni identity is added to the ordinary token table in this hotfix. Lifecycle
and pricing evidence remain documented here until a structured multi-unit,
multi-modality public contract is adopted.

Official sources: https://ai.google.dev/gemini-api/docs/changelog,
https://ai.google.dev/gemini-api/docs/models/gemini-omni-flash, and
https://ai.google.dev/gemini-api/docs/pricing.

**Update 2026-11-08: both Omni models added.** The structured contract this
section waited for now exists: canonical `price_records` carry per-modality
charges, and the Website shows them (Gemini Nano Banana 2.1 has used the same
shape since 2026-10-09). `gemini-omni-1.2-flash` (GA 2026-11-05, video output
USD 12.00 per 1M tokens, about USD 0.07 per second at 720p) and
`gemini-omni-1.1-flash` (USD 17.50, about USD 0.10 per second; routed to 1.2
Flash and billed at its rates from 2026-12-03) are added with the V1 output
column holding the text rate (USD 9.00) only, as text/thinking compatibility;
video output is a separate `output`/`video`/`per_1m_tokens` charge, and the
billing note gives Google's per-second estimates. Google bills video by output
tokens (5,792 tokens per second of 720p), so no `per_second` charge is stored.
Token calculators exclude models with video output, as they exclude image
output. `gemini-omni-flash-preview` is shut down and stays out. Audio input is
no longer listed on the pricing page (text / image / video only).

## 2026-12-08 Five-Model Coverage Audit and Gemini 4 Lifecycle / Cache Decision

### Added canonical models
- `minimax/minimax-m4` (`MiniMax-M4`, released `2026-12-03`): `$0.80` input,
  `$0.05` cache read, `$3.10` output per 1M tokens; automatic prefix caching with
  no cache-write charge and no Batch/Priority/long-context tiers; thinking is
  always enabled (default `max`).
- `alibaba-qwen/qwen4-35b-a3b` (`qwen4-35b-a3b`, documented December 2026 without
  an exact day, so `released_at: null`): International (Singapore) `$0.06` input,
  `$0.003` cache hit, `$0.075` 5-minute cache write, `$0.12` 1-hour cache write,
  `$0.36` output per 1M tokens; Batch is Beijing-only.
- `google-gemini/gemini-4-live` (`gemini-4-live`, released `2026-12-02`):
  `131,072` input / `65,536` output tokens, Free tier free, Paid tier `$0.75`
  text input and `$4.50` text output (including thinking and optional audio
  transcription), `$3.00/1M` or `$0.005/min` audio input, `$12.00/1M` or
  `$0.018/min` audio output, `$1.00/1M` or `$0.002/min` image and video input;
  no caching, Batch, Flex, or Priority.

### Deferred models (contract blockers outside data-only release scope)
- **`google-gemini/gemini-4-live-translate`** (`gemini-4-live-translate`,
  released `2026-12-02`): audio-only input (`16,384` tokens, `$3.50/1M` tokens
  or `$0.0053/min`) to audio speech plus text transcript output (`32,768`
  tokens, `$21.00/1M` tokens or `$0.0315/min`, `~$0.0368/min` blended). Because
  every billable charge carries `modality == "audio"` with an `alternative_group`,
  `project_v1_compatibility()` sets `pricing.unit = None`; however
  `pricing_contract.py` forbids coexisting `pricing_components` with
  `price_records`, and `scripts/validate.py` (`L106-116`) rejects `per_1m_tokens`
  records when `pricing.unit` is `None` without `pricing_components`. Requires a
  dedicated validator/code PR before onboarding.
- **Amazon Ergo-1.0** (`amazon.ergo-1.0` / `global.amazon.ergo-1.0` /
  `us.amazon.ergo-1.0`, launched `2026-12-01`, Active, 1M context / `131,072`
  output, text in/out, In-Region unsupported; Global `$1.00` input, `$3.00`
  output, `$0.03` cache read, `$1.25` 30-minute cache write; US `1.10x` at
  `$1.10` / `$3.30` / `$0.033` / `$1.375`; Standard, Flex, and Batch identical).
  Neither `amazon-nova` (scoped in `providers.json` and Website copy to Amazon
  Nova models) nor `aws` (restricted by Website
  `test-aws-textract-onboarding.mjs` from exposing token calculators or
  provider pages) currently accepts non-Nova Amazon Bedrock models. Requires a
  `providers.json` + Website provider-registry PR before onboarding.

### Gemini 4 Argon lifecycle & durable implicit caching
- `google-gemini/gemini-4-argon` is marked `status: "deprecated"`
  (`deprecation_date: "2026-12-01"`, `retirement_date: "2026-12-15"`,
  `replacement_model_id: "gemini-4-carbon"` with automatic routing and Carbon
  billing from `2026-12-15`), while `google-cloud/vertex-gemini-4-argon` stays
  `active` GA (retirement October 13, 2027 or later). `gemini-3.8-live` and
  `gemini-3.8-live-extended-thinking` keep `No shutdown date announced`.
- Gemini API durable implicit caching (since `2026-12-04`) retains RAM-evicted
  prefixes >=4,096 tokens in encrypted SSD storage for up to 12 hours from
  creation at `$0` extra storage fee with the same 95% cache-read discount
  (disabled for approved ZDR projects, active on Interactions API
  `store=False`, recomputing a trailing 2,050-token window). Because this
  retention is implicit and unpriced, no `cache_lifetime_modes` schema expansion
  is added; it is documented in `notes` and `official_source_urls` on
  `gemini-4-argon`, `gemini-4-carbon`, `gemini-4-hydrogen`, and `gemini-4-neon`.

