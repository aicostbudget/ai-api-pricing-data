---
pretty_name: "LLM API Pricing Dataset: GPT, Claude, Gemini, Grok, DeepSeek, Qwen token prices"
license: cc-by-4.0
language:
  - en
size_categories:
  - n<1K
tags:
  - llm
  - pricing
  - llm-pricing
  - llm-api-pricing
  - api-pricing
  - ai-api-pricing
  - ai-model-pricing
  - token-pricing
  - token-cost
  - pricing-data
  - openai
  - anthropic
  - gemini
  - gpt
  - claude
  - grok
  - deepseek
  - qwen
  - mistral
  - cohere
  - finops
  - ai-finops
  - tabular
  - batch-pricing
  - prompt-caching
  - cost-estimation
  - mcp
  - json
  - price-tracking
configs:
  - config_name: default
    data_files:
      - split: train
        path: train.csv
---

# LLM API Pricing Dataset

AICostBudget publishes AI API prices from official provider sources across 17 providers and cloud billing scopes, including OpenAI, Anthropic, Google, xAI, DeepSeek, Mistral, Cohere, Moonshot AI, Alibaba Qwen, and Meta. This Hugging Face distribution exports the public Website Pricing V2 projection. The upstream V1 API also tracks historical entries and uses a different coverage definition. The dataset covers token rates and charges per page, character, image, and other units. See `meta.json` for the exact record count, provider count, and generation time of the current export.

| | |
| --- | --- |
| Rows | One row per public record, including deprecated and retired models. See `meta.json` for current coverage. |
| Prices | Input, cached input, and output per 1M tokens in USD, plus non-token units such as pages, characters, and images |
| Beyond list prices | Cache, batch, long-context tiers, multimodal, and time-of-day pricing in `prices.json` / `prices.csv` |
| Evidence | Each row links to an official source and shows when it was checked. The verification date can be blank. Unknown prices stay empty and are never treated as zero. |
| License | CC BY 4.0 (dataset data) · MIT (repository code, SDK & MCP) |

**Go beyond the raw CSV on aicostbudget.com:**
- **Free email alerts for price drops & retirements:** subscribe on [LLM Price Alerts](https://aicostbudget.com/en/llm-price-alerts?utm_source=huggingface&utm_medium=referral&utm_campaign=pricing_dataset&utm_content=card_intro) instead of polling this repository.
- **Shareable cost decision report & model switch math:** factor in retries and task success rates with the [AI Cost Decision Report](https://aicostbudget.com/en/ai-cost-decision-report?utm_source=huggingface&utm_medium=referral&utm_campaign=pricing_dataset&utm_content=card_intro) or the [Model Switch Cost Calculator](https://aicostbudget.com/en/model-switch-cost-calculator?utm_source=huggingface&utm_medium=referral&utm_campaign=pricing_dataset&utm_content=card_intro).
- **Live rankings:** see the [cheapest LLM APIs right now](https://aicostbudget.com/en/cheapest-llm-api?utm_source=huggingface&utm_medium=referral&utm_campaign=pricing_dataset&utm_content=card_intro).

- [Live dataset and documentation](https://aicostbudget.com/en/datasets/ai-api-pricing)
- [Monthly AI API Pricing Index (frozen snapshots & price-change CSVs)](https://aicostbudget.com/en/research) — latest: [December 2026](https://aicostbudget.com/en/research/ai-api-pricing-index-december-2026)
- [Source repository](https://github.com/aicostbudget/ai-api-pricing-data)
- [Fixed v1.1.0 release (snapshot 2026-09-30)](https://github.com/aicostbudget/ai-api-pricing-data/releases/tag/v1.1.0)
- [Version DOI](https://doi.org/10.5281/zenodo.23087250)
- [Methodology](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/METHODOLOGY.md)
- [Price history: dated snapshots and verified price changes](https://huggingface.co/datasets/aicostbudget-ai/llm-api-price-history)
- [LLM API Pricing Calculator Space](https://huggingface.co/spaces/aicostbudget-ai/llm-api-pricing-calculator) and the [LLM API Pricing & Cost collection](https://huggingface.co/collections/aicostbudget-ai/llm-api-pricing-and-cost-6ae3690fbe696553bf43f16a)

Prices change frequently. Verify production billing decisions against the provider pricing page, contract, billing dashboard, and invoice.

The [December 2026 release](https://github.com/aicostbudget/ai-api-pricing-data/releases/tag/dataset-2026-12) packages the 2027-01-01 snapshot. Cite [10.5281/zenodo.25867676](https://doi.org/10.5281/zenodo.25867676) for that version. The [December Pricing Index](https://aicostbudget.com/en/research/ai-api-pricing-index-december-2026) uses a 2026-12-31 UTC cutoff.

## Quick start

```python
import pandas as pd

url = (
    "https://huggingface.co/datasets/"
    "aicostbudget-ai/ai-api-pricing/resolve/main/train.csv"
)

pricing = pd.read_csv(url)

# Inspect a rate card, including its evidence and lifecycle.
rows = pricing.loc[
    (pricing.provider_id == "openai") & (pricing.model_id == "gpt-5.4-mini"),
    ["model", "status", "last_verified_at", "official_source_url"],
]
print(rows.to_string(index=False))
```

Use this sample for lookup only. A nonempty rate can belong to a retired or restricted model. For quotes, use the SDK or MCP with per-request token counts. Check `records[].pricing_components` in `prices.json` for each billing unit. Summary units and notes can differ from Website exports.

With Hugging Face Datasets:

```python
from datasets import load_dataset

pricing = load_dataset(
    "aicostbudget-ai/ai-api-pricing",
    split="train",
)

print(pricing)
print(pricing[0])
```

The `train` split is the current published pricing snapshot. It is not intended as model-training supervision data.

To inspect conditional rates such as batch processing or cache-write TTLs directly from `prices.json` using only the Python standard library:

```python
import json
from urllib.request import urlopen

url = (
    "https://huggingface.co/datasets/"
    "aicostbudget-ai/ai-api-pricing/resolve/main/prices.json"
)
with urlopen(url) as response:
    payload = json.load(response)

model = next(
    row for row in payload["records"]
    if row["provider_id"] == "openai" and row["model_id"] == "gpt-6-astra"
)
batch_rates = [
    (c["component"], c["condition"]["context_class"], c["amount"], c["unit"])
    for c in model["pricing_components"]
    if c["condition"]["processing_mode"] == "batch"
]
print(payload["metadata"]["last_verified_at"], model["model"], batch_rates[:3])
```

Format guide: use `train.csv` for the Dataset Viewer, quick tabular lookups, and the derived `cache_heavy_chat_price_per_1m_tokens` column; use `prices.json` or `prices.csv` (or the matching Website `/api/datasets/ai-api-pricing.json` / `.csv` endpoints) when you need full `pricing_components`, tiers, temporal schedules, or access metadata; use GitHub Pages `/api/v1` for the wider V1 compatibility catalog consumed by the npm SDK and MCP server.

## Use it from code or an AI assistant

- **Static JSON API (no key):** browse copy-ready curl, Python, and JavaScript endpoint examples in the [Static JSON API quickstart](https://aicostbudget.com/en/api).
- **JavaScript / TypeScript:** `npm install ai-api-pricing` looks up prices, lists models, and estimates or compares workload costs. Check the source URL, verification date and fallback indicator before relying on a quote. ([npm package](https://www.npmjs.com/package/ai-api-pricing))
- **AI assistants (MCP):** `npx -y ai-api-pricing-mcp` runs a read-only MCP server with tools for model prices, filtered model lists, monthly cost estimates, comparisons, and recent price changes. It is listed in the official MCP Registry as `io.github.aicostbudget/ai-api-pricing-mcp` and on [Glama](https://glama.ai/mcp/servers/aicostbudget/ai-api-pricing-data). ([MCP server docs](https://aicostbudget.com/en/docs/ai-api-pricing-mcp) · [npm package](https://www.npmjs.com/package/ai-api-pricing-mcp))
- **CI price checks (GitHub Actions):** run scheduled diff or threshold checks against the dataset using the workflow examples in [examples/github-actions/](https://github.com/aicostbudget/ai-api-pricing-data/tree/main/examples/github-actions).

Both npm packages read the GitHub Pages `/api/v1` compatibility projection described in the technical notes below. Source code: [packages/](https://github.com/aicostbudget/ai-api-pricing-data/tree/main/packages).

## Compare pricing with your workload

The [Model Switch Cost Calculator](https://aicostbudget.com/en/model-switch-cost-calculator?utm_source=huggingface&utm_medium=referral&utm_campaign=pricing_dataset&utm_content=card_workload) compares API costs for two models based on your input and output tokens, monthly request volume, and assumed success rates. It estimates monthly spending, cost per successful task, and the break-even success rate for a model switch.

Need a self-contained summary for an engineering RFC, PR, or budget review? Build and export an [AI Cost Decision Report](https://aicostbudget.com/en/ai-cost-decision-report?utm_source=huggingface&utm_medium=referral&utm_campaign=pricing_dataset&utm_content=card_workload) locally in your browser (verifiable via CLI against this dataset).

The results depend on your inputs and assumptions. The tool does not benchmark model quality, measure actual success rates, automate routing, or guarantee savings.

To measure success rates on your own models, use the open [LLM cost-per-task benchmark](https://github.com/aicostbudget/llm-cost-per-task-benchmark): 16 tasks with code-only validators, run with your own API keys and priced from this dataset.

## Published files

- `train.csv`: a lightweight CSV projection consumed by the Hugging Face Dataset Viewer
- `prices.csv`: the complete normalized CSV download
- `prices.json`: metadata plus the complete public Website record set
- `meta.json`: generation time, verification date, and coverage counts for this export

Download them from the [Hugging Face files](https://huggingface.co/datasets/aicostbudget-ai/ai-api-pricing/tree/main), or use the live dataset's [public JSON](https://aicostbudget.com/api/datasets/ai-api-pricing.json) and [public CSV](https://aicostbudget.com/api/datasets/ai-api-pricing.csv) downloads.

```text
https://huggingface.co/datasets/aicostbudget-ai/ai-api-pricing/resolve/main/train.csv
https://huggingface.co/datasets/aicostbudget-ai/ai-api-pricing/resolve/main/prices.csv
https://huggingface.co/datasets/aicostbudget-ai/ai-api-pricing/resolve/main/prices.json
https://huggingface.co/datasets/aicostbudget-ai/ai-api-pricing/resolve/main/meta.json
```

`train.csv` lists the most-searched providers first and intentionally omits the large serialized `pricing_tiers_json`, `time_pricing_json`, `pricing_components_json`, `conditional_usage_allowances_json`, `model_selection_json`, `access_evidence_json`, and `binding_evidence_json` columns for Dataset Viewer usability. It preserves every exported model and all other CSV fields, and appends one derived column, `cache_heavy_chat_price_per_1m_tokens` (see Fields). Complete tier, time, component, conditional allowance, transport, alternative-measurement, optional-feature, model-selection, and access-evidence details remain available in `prices.csv` and `prices.json`. Schema 1.8.0 keeps eligibility-scoped short-term allowances separate from standard paid usage tiers.

Unknown or unavailable prices are `null` in JSON and empty in CSV; they are never rewritten as zero.

Hugging Face generates the Dataset Viewer and auto-converted Parquet from `train.csv` as convenience views. They are not an independent pricing source. Viewer and search indexing can lag behind the raw published artifacts, so use `prices.json`, `prices.csv`, and `meta.json` for the corresponding published version when displayed counts or dates differ.

## Fields

| Field | Meaning |
| --- | --- |
| `provider_id` | Stable provider identifier. |
| `provider` | Human-readable provider name. |
| `model_id` | Stable public model identifier. |
| `model` | Human-readable model name. |
| `input_price_per_1m_tokens` | Standard input-token price per 1M tokens. |
| `cached_input_price_per_1m_tokens` | Compatibility/default cached-input or read-like scalar when available; provider cache semantics can differ. |
| `output_price_per_1m_tokens` | Standard output-token price per 1M tokens. |
| `currency` | Pricing currency; current records use USD. |
| `pricing_unit` | Unit for the scalar token-price summary. This field may contain `1M tokens` even when a record also includes storage, duration, or other billing units. The Website export may leave it empty for mixed billing. Use `pricing_components` in `prices.json` for each charge’s unit and conditions. |
| `status` | Public lifecycle/status label from the Website projection or marked fallback. |
| `released_at` | Official model release date when verified; `null` / empty when unpublished. |
| `availability` | Public availability label. |
| `official_source_url` | Provider source used by the verified pricing pipeline. |
| `verification_status` | Canonical record status such as `verified`, `review_required`, or `partially_verified`. |
| `last_verified_at` | Date the price was verified against its source, when available. Rebuilding the export does not refresh this date. |
| `checked_at` | Date the source was checked, kept separate from verification. |
| `effective_from` | Provider-stated effective date when available. |
| `effective_until` | End date when a selected price record has one. |
| `notes` | Billing conditions, source context, lifecycle warnings, and legacy fallback explanations. For redirected model IDs, distinguish historical summary prices from the billing target’s rates. Exclusion from default estimates does not necessarily mean that a billing rate is unverified. |
| `pricing_tier_count` | Number of structured context-dependent pricing tiers. |
| `pricing_tiers` | JSON-only structured tier records, including thresholds and source references. |
| `pricing_tiers_json` | CSV-only lossless JSON serialization of `pricing_tiers`; `[]` when no tiers apply. |
| `time_pricing` / `time_pricing_json` | Structured request-time pricing schedule (e.g., recurring UTC peak/off-peak windows); `null` when no temporal pricing applies. |
| `pricing_components` | JSON-only full conditional pricing representation: component, decimal-string amount, conditions, effective range, source IDs and URLs, and verification status; `[]` when none apply. |
| `pricing_components_json` | CSV column containing the same `pricing_components` array as compact deterministic JSON; `[]` when none apply. |
| `conditional_usage_allowances` / `*_json` | Eligibility-scoped short-term or free-tier allowances kept separate from standard paid usage tiers (`[]` when none apply). |
| `model_selection` / `model_selection_json` | Verified default-model and explicit model-ID support metadata; `null` when not published. |
| `unit_price`, `billing_unit`, `billing_quantity`, `pricing_dimension` | Flat primary non-token pricing summary (e.g., `per_1000_pages` for `document_page`, `per_1m_characters`); `null` / empty for token-only or multi-component rows. |
| `access_status`, `access_checked_at`, `access_evidence` / `*_json` | Independent official API access classification (`public`, `existing_users_only`, `invite_only`, `restricted`, `unknown`), check timestamp, and evidence array. |
| `binding_status`, `binding_evidence` / `*_json` | Independent identity-binding review status (`approved` or `unresolved`) and supporting evidence array. |
| `cache_heavy_chat_price_per_1m_tokens` | `train.csv` only. Effective price per 1M tokens of a cache-heavy chat mix, computed from the same row; empty when any of the three prices is unknown. See below. |

### Effective price for a cache-heavy chat workload

List prices alone mislead for chat apps that resend a long cached prompt. `train.csv` adds one derived column, `cache_heavy_chat_price_per_1m_tokens`, for a fixed mix of 1M tokens:

| Share | Tokens | Rate used |
| --- | --- | --- |
| 85% | 850,000 cached input | `cached_input_price_per_1m_tokens` |
| 10% | 100,000 uncached input | `input_price_per_1m_tokens` |
| 5% | 50,000 output | `output_price_per_1m_tokens` |

`cache_heavy_chat_price_per_1m_tokens = 0.85 × cached input + 0.10 × input + 0.05 × output`, rounded to 6 decimals. Example: $2 input, $0.10 cached input and $10 output give $0.785.

You can recompute every value from the three price columns of the same row. It uses the row's scalar (default-tier) rates only and ignores cache-write charges, long-context tiers, batch and off-peak rates. It is empty when the cached-input price or any other rate is unknown, never computed as if the missing rate were zero. The mix was proposed on the [Hugging Face forum](https://discuss.huggingface.co/t/open-llm-api-price-history-3-months-of-verified-price-changes-dataset-calculator-space/191216). Batch-only and off-peak mixes will follow once batch and peak rates are structured columns. The column is not in `prices.csv` or `prices.json`, so the public schema version is unchanged.

The scalar input, cached-input, and output fields remain the compatibility/default pricing view. They are not deprecated. `pricing_components` represents conditions and units that one scalar cannot: context thresholds, batch and processing modes, cache writes, multimodal usage, tiered pricing, and non-token services. The [pricing contract](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/docs/pricing-contract.md) defines the full structure. For structured pricing details, see the repository's [model schema](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/schema/model.schema.json).

Access Policy V1 adds optional, independent access and identity-binding metadata. JSON exposes `access_status`, `access_checked_at`, official `access_evidence`, `binding_status`, and `binding_evidence`. CSV appends five columns after all existing columns: `access_status`, `access_checked_at`, `access_evidence_json`, `binding_status`, and `binding_evidence_json`. Consumers using named columns remain compatible; consumers assuming a fixed column count must accept these additions. Access verification timestamps are separate from price freshness. Access restrictions do not filter this factual pricing export. Older pinned exports without access metadata retain their original JSON and CSV contract when reproduced.

## Freshness semantics

- `generated_at` is the artifact generation timestamp for this export.
- `last_verified_at` belongs to each record and means the price was verified against its source.
- `checked_at` records a source check that may not have reached verified status.
- `review_required` and `partially_verified` records keep `last_verified_at` empty; neither `checked_at` nor `generated_at` is substituted.
- Rebuilding this distribution does not rewrite record verification dates.
- Validation requires `generated_at >= max(last_verified_at)` and `generated_at >= max(checked_at)`, and rejects future timestamps.

For current coverage and timestamps, inspect `meta.json`. The source repository also contains schema checks, price validation, history, snapshots, and freshness workflows.

## Technical notes: how this export is built

This Hugging Face dataset is the machine-readable distribution of the public AI API pricing records published by AICostBudget. It is not a separately curated subset: `train.csv`, `prices.csv`, and `prices.json` are generated from the same Pricing V2 public projection used by the AICostBudget Dataset page and download APIs. The Hugging Face dataset mirrors that Pricing V2 public projection; GitHub Pages `/api/v1` is a separate compatibility projection and may have a different record count by design.

The export is deterministic:

1. Start from the checked-in Pricing V2 Website projection.
2. Exclude compatibility aliases because they are not independent public pricing rows.
3. Exclude rows marked `excluded_default_candidate` by the verified pricing pipeline.
4. Preserve Website legacy fallback rows only when the public Pricing Table adapter still exposes them, including the warning that they are not default-safe verified prices.
5. Export exactly the resulting public Website key set; no provider, family, or status-specific allowlist is maintained for Hugging Face.

The canonical provider and pricing facts live in the [AICostBudget pricing data repository](https://github.com/aicostbudget/ai-api-pricing-data). Website-owned legacy display metadata is used only for explicitly marked fallback rows. The exporter does not fetch or guess prices.

## Methodology and contributions

- [Methodology](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/METHODOLOGY.md)
- [Contributing](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/CONTRIBUTING.md)
- [License overview](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/LICENSE)
- [Data license (CC BY 4.0)](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/LICENSE-DATA)
- [Code license (MIT)](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/LICENSE-CODE)
- [Citation metadata (`CITATION.cff`)](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/CITATION.cff)

Dataset data is licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) ([LICENSE-DATA](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/LICENSE-DATA)); repository code, schemas, packages, and tests are licensed under MIT ([LICENSE-CODE](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/LICENSE-CODE)); see [LICENSE](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/LICENSE) for the exact directory boundary. The front matter license applies to the dataset data. CC BY 4.0 requires attribution and covers AICostBudget's normalized structure, documentation, and compilation; it does not grant rights over third-party provider trademarks or upstream terms.

Prices are accepted from official provider pricing pages, documentation, APIs, or announcements. Third-party aggregators and search snippets are not final price evidence.

## Citation

For reproducible analysis, cite the specific Zenodo archive you used — latest monthly release **dataset-2026-12** (packaging the 2027-01-01 snapshot) — or the all-versions Concept DOI ([10.5281/zenodo.23087249](https://doi.org/10.5281/zenodo.23087249), which resolves to the latest Zenodo deposit). Machine-readable citation metadata is published in [CITATION.cff](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/CITATION.cff).

```text
AICostBudget. AICostBudget AI API Pricing Dataset, dataset-2026-12, snapshot 2027-01-01.
Version DOI: 10.5281/zenodo.25867676
Concept DOI (all versions): 10.5281/zenodo.23087249
GitHub Release: https://github.com/aicostbudget/ai-api-pricing-data/releases/tag/dataset-2026-12
Canonical live dataset: https://aicostbudget.com/en/datasets/ai-api-pricing
```

```bibtex
@misc{aicostbudget_2026_12,
  author = {{AICostBudget}},
  title = {AICostBudget AI API Pricing Dataset},
  year = {2027},
  version = {dataset-2026-12},
  doi = {10.5281/zenodo.25867676},
  url = {https://doi.org/10.5281/zenodo.25867676},
  note = {Snapshot 2027-01-01; Concept DOI: 10.5281/zenodo.23087249}
}
```

For the earlier frozen **v1.1.0** release (fixed v1.1.0 release, snapshot 2026-09-30):

```text
AICostBudget. AICostBudget AI API Pricing Dataset, v1.1.0, snapshot 2026-09-30.
Version DOI: 10.5281/zenodo.23087250
DOI: https://doi.org/10.5281/zenodo.23087250
GitHub Release: https://github.com/aicostbudget/ai-api-pricing-data/releases/tag/v1.1.0
Canonical live dataset: https://aicostbudget.com/en/datasets/ai-api-pricing
```

```bibtex
@misc{aicostbudget_2026_v110,
  author = {{AICostBudget}},
  title = {AICostBudget AI API Pricing Dataset},
  year = {2026},
  version = {1.1.0},
  doi = {10.5281/zenodo.23087250},
  url = {https://doi.org/10.5281/zenodo.23087250},
  note = {Snapshot 2026-09-30}
}
```

Each version DOI identifies that fixed release, not the latest dataset. The live dataset and Hugging Face `main` can change after any archived snapshot; for latest operational use, cite the live dataset with your access date and inspect `meta.json` for export generation and aggregate verification timestamps. Record-level verification remains in each row's `last_verified_at`; do not replace it with the access date or `generated_at`.

## Disclaimer

This dataset is informational. Prices can change, provider conditions vary, and verification timestamps may lag provider changes. Check official provider documentation before production billing decisions. AICostBudget is independent and is not affiliated with or endorsed by the listed providers. Provider names and trademarks belong to their respective owners.

If this dataset saves you time, consider liking it on Hugging Face so you can find future pricing updates more easily.
