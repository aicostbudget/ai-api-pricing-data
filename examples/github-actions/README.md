# Check AI prices in your own repository

Copy this folder to `examples/github-actions/` and copy `check-ai-prices.yml` to
`.github/workflows/` on your default branch. Run **Check AI prices** manually
from Actions or run `python3 -B examples/github-actions/check_ai_prices.py` locally.
Python 3.11+ uses only the standard library. No provider keys or write token required.

The [approved example export](https://github.com/aicostbudget/ai-api-pricing-data/blob/fdcea060ca195067556dc379dbc95dfea9d66a2e/api/v1/prices.json)
supplies Anthropic Claude Haiku 5.5 Standard and Batch, short and long requests,
including cache reads and both write durations where offered. Data by AICostBudget,
CC BY 4.0, extracted fields only. Review the baseline before use. To change the
model, copy the same fields from one reviewed V1 identity, including every price
record. This example requires explicit access and binding states and USD text
token rates per million. Do not approve a new baseline automatically.

The job compares structured charges, lifecycle, access, binding and default flags.
It reports changes without failing the job. A failed fetch, missing identity,
incomplete contract or changed billing conditions stops comparison for review.
It checks the consumed V1 fields, not every model or the legacy pricing summary.
It cannot establish API availability, fresh verification or what a request costs.
Review the [history](https://aicostbudget.com/en/llm-api-price-history) before acting.
