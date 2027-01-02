---
pretty_name: "LLM API Price History: GPT, Claude, Gemini, Grok, DeepSeek, Qwen price changes over time"
license: cc-by-4.0
language:
  - en
size_categories:
  - 10K<n<100K
tags:
  - llm
  - pricing
  - price-history
  - llm-pricing
  - llm-api-pricing
  - api-pricing
  - token-pricing
  - time-series
  - openai
  - anthropic
  - gemini
  - gpt
  - claude
  - grok
  - deepseek
  - qwen
  - mistral
  - finops
  - tabular
  - llm-price-history
  - ai-api-pricing
  - price-changes
  - deprecation
  - csv
configs:
  - config_name: price_snapshots
    default: true
    data_files:
      - split: train
        path: price_snapshots.csv
  - config_name: price_changes
    data_files:
      - split: train
        path: price_changes.csv
---

# LLM API Price History

How LLM API prices change over time, starting 2026-07-05: dated price snapshots for every model in the [AICostBudget AI API Pricing Dataset](https://huggingface.co/datasets/aicostbudget-ai/ai-api-pricing), plus a log of verified provider price changes, new models, deprecations, and retirements. Providers include OpenAI, Anthropic, Google, xAI, DeepSeek, Mistral, Cohere, Moonshot AI, Alibaba Qwen, and Meta. These are examples, not an exhaustive provider list.

| Config | One row per | Use it for |
| --- | --- | --- |
| `price_snapshots` (default) | snapshot day × model | Price of a model on a given date; price trends; when a model entered the dataset |
| `price_changes` | verified change event | Price cuts and increases, new models, deprecations, retirements, successor models |

**Current prices** live in the main [AI API Pricing Dataset](https://huggingface.co/datasets/aicostbudget-ai/ai-api-pricing).

**Use these changes on aicostbudget.com:**
- **Don't miss the next price cut or retirement:** subscribe to free email notifications on [LLM Price Alerts](https://aicostbudget.com/en/llm-price-alerts?utm_source=huggingface&utm_medium=referral&utm_campaign=price_history_dataset&utm_content=card_intro), or track changes on the [model price monitor](https://aicostbudget.com/en/model-price-monitor?utm_source=huggingface&utm_medium=referral&utm_campaign=price_history_dataset&utm_content=card_intro).
- **Quantify a switch for your team:** test what a price change means for your bill in the [Model Switch Cost Calculator](https://aicostbudget.com/en/model-switch-cost-calculator?utm_source=huggingface&utm_medium=referral&utm_campaign=price_history_dataset&utm_content=card_intro), or export a shareable [AI Cost Decision Report](https://aicostbudget.com/en/ai-cost-decision-report?utm_source=huggingface&utm_medium=referral&utm_campaign=price_history_dataset&utm_content=card_intro).
- **Browse interactively on HF:** open the [LLM API Pricing Calculator](https://huggingface.co/spaces/aicostbudget-ai/llm-api-pricing-calculator) Space, part of the [LLM API Pricing & Cost collection](https://huggingface.co/collections/aicostbudget-ai/llm-api-pricing-and-cost-6ae3690fbe696553bf43f16a).
- **Frozen monthly snapshots:** read the [Monthly AI API Pricing Index](https://aicostbudget.com/en/research) (latest: [December 2026](https://aicostbudget.com/en/research/ai-api-pricing-index-december-2026)) with reproducible month-end medians and explicit price-change CSVs.

**Canonical references & feeds:**
- [LLM API price history explorer (web view)](https://aicostbudget.com/en/llm-api-price-history)
- [Canonical live dataset & JSON/CSV documentation](https://aicostbudget.com/en/datasets/ai-api-pricing)
- [Verified price-change Atom feed](https://aicostbudget.com/en/model-price-monitor/feed.xml)
- [Source repository](https://github.com/aicostbudget/ai-api-pricing-data) and [Methodology](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/METHODOLOGY.md)

The [December 2026 release](https://github.com/aicostbudget/ai-api-pricing-data/releases/tag/dataset-2026-12) packages the 2027-01-01 snapshot. Cite [10.5281/zenodo.25867676](https://doi.org/10.5281/zenodo.25867676) for that version. The [December Pricing Index](https://aicostbudget.com/en/research/ai-api-pricing-index-december-2026) uses a 2026-12-31 UTC cutoff.

## Quick start

```python
from datasets import load_dataset

snapshots = load_dataset("aicostbudget-ai/llm-api-price-history", "price_snapshots", split="train").to_pandas()
changes = load_dataset("aicostbudget-ai/llm-api-price-history", "price_changes", split="train").to_pandas()

# Verified provider price changes
print(changes[changes["change_type"] == "price_update"][
    ["detected_at", "provider", "model_id", "old_input_price", "new_input_price", "old_output_price", "new_output_price"]
])

# Price path of one model across snapshot days
print(snapshots[snapshots["model_id"] == "gemini-3.6-flash"][
    ["snapshot_date", "input_price", "output_price", "change_vs_previous_snapshot"]
])
```

With pandas only:

```python
import pandas as pd

base = "https://huggingface.co/datasets/aicostbudget-ai/llm-api-price-history/resolve/main/"
snapshots = pd.read_csv(base + "price_snapshots.csv")
changes = pd.read_csv(base + "price_changes.csv")
```

## How to read price changes

Snapshots record what the dataset said on each day, so not every difference between two days is a provider price change. Every snapshot row is labeled:

| `change_vs_previous_snapshot` | Meaning |
| --- | --- |
| `first_seen` | First snapshot containing the model. This is when the model entered the dataset, not its launch date. |
| `unchanged` | Same scalar prices as the previous snapshot day. |
| `price_change` | Prices changed and a verified provider price-change event explains it; `price_change_event_id` links to the row in `price_changes`. |
| `dataset_revision` | Prices changed without a provider price-change event: a correction or re-audit of the dataset, not a provider price change. |

For price-change analysis, use `price_changes` or the `price_change` rows. Do not treat `dataset_revision` rows as market price movements.

Snapshots exist only on days the dataset was released, so there are gaps between snapshot days. For unpublished UTC days, the export selects the highest numbered snapshot after the day closes. Once published, each day keeps its original snapshot. Later same-day revisions remain in the [GitHub snapshot archive](https://github.com/aicostbudget/ai-api-pricing-data/tree/main/data/snapshots). For example, 2027-01-01 preserves the early observation. The [later revision](https://github.com/aicostbudget/ai-api-pricing-data/tree/main/data/snapshots/2027-01-01-2) reflects the Gemini rollover. Use the [current dataset](https://huggingface.co/datasets/aicostbudget-ai/ai-api-pricing) for current rates. History before 2026-07-05 is not included, and older prices are never back-filled from third-party sources.

## Files and fields

`price_snapshots.csv`

| Field | Meaning |
| --- | --- |
| `snapshot_date` | UTC day of the snapshot. |
| `snapshot_id` | Source snapshot in the [repository](https://github.com/aicostbudget/ai-api-pricing-data/tree/main/data/snapshots) (`YYYY-MM-DD` or `YYYY-MM-DD-N` for later same-day releases). |
| `provider_id`, `provider` | Provider identifier and display name. |
| `model_id`, `model` | Model identifier and display name. |
| `status` | Lifecycle status on that day: `active`, `preview`, `deprecated`, `retired`, or `unknown`. |
| `input_price`, `cached_input_price`, `output_price` | Standard prices per `unit`. |
| `batch_input_price`, `batch_output_price` | Batch prices per `unit` when published. |
| `cache_write_price` | Cache-write price per `unit` when published. |
| `currency`, `unit` | Currently USD; most rows use `1M tokens`, non-token APIs use their own unit. |
| `last_verified_at` | Date the record was last verified against its official source as of that snapshot. |
| `official_source_url` | Official provider page the price was verified against. |
| `change_vs_previous_snapshot` | See the table above. |
| `price_change_event_id` | Matching `price_changes.event_id` for `price_change` rows. |

`price_changes.csv`

| Field | Meaning |
| --- | --- |
| `event_id` | Stable event identifier. |
| `detected_at` | Day the change was first observed in the dataset. |
| `effective_from` | Provider-stated effective date when published. |
| `date_basis` | Whether the date is provider-stated or first observed. |
| `change_type` | `price_update`, `cached_price_added`, `cached_price_removed`, `component_price_update`, `temporal_price_schedule_update`, `scheduled_price_change` (an announced future price: `effective_from` is when it takes effect, not a past change), `model_added`, `lifecycle_update`, or `successor_transition`. |
| `old_*_price`, `new_*_price` | Input, cached-input, and output prices before and after the change; empty when not applicable. |
| `old_status`, `new_status` | Lifecycle status before and after, for lifecycle events. |
| `predecessor_model_id`, `successor_model_id` | Models linked by a successor transition. |
| `official_source_url`, `announcement_url` | Official pricing page and announcement, when available. |
| `verified_at` | Date the event was verified. |
| `notes` | Source context. |

Unknown or unpublished prices are empty; they are never rewritten as zero. This repository publishes CSV-only daily snapshots (`price_snapshots.csv`) and verified change events (`price_changes.csv`) with scalar compatibility prices. For current JSON and CSV rate cards—including full tiered, batch, cache-write, multimodal, and non-token `pricing_components`—use the main Hugging Face dataset ([`prices.json`](https://huggingface.co/datasets/aicostbudget-ai/ai-api-pricing/resolve/main/prices.json) / [`prices.csv`](https://huggingface.co/datasets/aicostbudget-ai/ai-api-pricing/resolve/main/prices.csv)) or the live Website endpoints ([JSON](https://aicostbudget.com/api/datasets/ai-api-pricing.json) / [CSV](https://aicostbudget.com/api/datasets/ai-api-pricing.csv)).

## Source and method

Both files are generated deterministically from the committed snapshots and price-change events in the [AICostBudget pricing data repository](https://github.com/aicostbudget/ai-api-pricing-data) by `scripts/export_huggingface_history.py`. Prices are accepted only from official provider pricing pages, documentation, APIs, or announcements; see the [methodology](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/METHODOLOGY.md).

## License and citation

- **Dataset files (`price_snapshots.csv`, `price_changes.csv`):** [Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/) ([LICENSE-DATA](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/LICENSE-DATA)).
- **Generator scripts & repository code:** MIT License ([LICENSE-CODE](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/LICENSE-CODE)).
- **Full directory boundary & citation metadata:** [LICENSE](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/LICENSE) · [CITATION.cff](https://github.com/aicostbudget/ai-api-pricing-data/blob/main/CITATION.cff).

The front matter license applies to the dataset files. CC BY 4.0 requires attribution and covers AICostBudget's normalized history tables, documentation, and compilation; it does not grant rights over third-party provider trademarks or upstream terms.

For the evolving history CSVs on Hugging Face `main`, cite the dataset with your access date (and, for reproducibility, the exact Hugging Face commit SHA or `snapshot_id` / `event_id`):

```text
AICostBudget. LLM API Price History. Hugging Face, https://huggingface.co/datasets/aicostbudget-ai/llm-api-price-history (accessed YYYY-MM-DD).
```

For a fixed monthly archive of the upstream repository, cite the specific monthly Zenodo release—latest **dataset-2026-12** (snapshot 2027-01-01, Version DOI [10.5281/zenodo.25867676](https://doi.org/10.5281/zenodo.25867676))—or the all-versions Concept DOI ([10.5281/zenodo.23087249](https://doi.org/10.5281/zenodo.23087249)). A monthly DOI identifies its own fixed archive, not these evolving history CSV files.

## Disclaimer

This dataset is informational. Prices can change, provider conditions vary, and verification may lag provider changes. Check official provider documentation before production billing decisions. AICostBudget is independent and is not affiliated with or endorsed by the listed providers. Provider names and trademarks belong to their respective owners.
