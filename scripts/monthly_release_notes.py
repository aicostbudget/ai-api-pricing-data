"""Write the GitHub Release notes for one month of the dataset.

Reads the month's entries from data/price-change-events/events.jsonl and the current
api/v1 metadata, and prints Markdown (or writes it with --output). `--check` exits 3 when
the month has no events, so the monthly workflow can skip an empty release.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.update_readme_prices import PROVIDERS, usd as readme_usd  # noqa: E402

PROVIDER_NAMES = {**dict(PROVIDERS), "aws": "AWS", "azure": "Azure", "google-cloud": "Google Cloud"}
EVENTS = "data/price-change-events/events.jsonl"
PRICES = "api/v1/prices.json"
SITE = "https://aicostbudget.com/en"
PRICE_TYPES = {
    "price_update", "component_price_update", "cached_price_added", "cached_price_removed",
    "temporal_price_schedule_update",
}
LIFECYCLE_TYPES = {"lifecycle_update", "successor_transition"}
SCALARS = (("input", "input"), ("cached_input", "cached input"), ("output", "output"))
NO_EVENTS = 3


def usd(value) -> str:
    return "none" if value is None else readme_usd(value)


def month_label(month: str) -> str:
    return date.fromisoformat(f"{month}-01").strftime("%B %Y")


def month_slug(month: str) -> str:
    return month_label(month).lower().replace(" ", "-")


def load_pricing_index_snapshot(website_repo: Path | None, month: str) -> dict | None:
    if website_repo is None:
        return None
    path = website_repo / "src" / "data" / "research" / f"ai-api-pricing-index-{month}.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def format_percent(value: float) -> str:
    return f"{int(value * 100 + 0.5)}%"


def summarize_pricing_index(snapshot: dict) -> dict:
    records = snapshot.get("records") or []
    inputs = [r["input_price_per_1m_tokens"] for r in records if isinstance(r.get("input_price_per_1m_tokens"), (int, float))]
    outputs = [r["output_price_per_1m_tokens"] for r in records if isinstance(r.get("output_price_per_1m_tokens"), (int, float))]
    cache_discounts = [
        1 - r["cached_input_price_per_1m_tokens"] / r["input_price_per_1m_tokens"]
        for r in records
        if isinstance(r.get("input_price_per_1m_tokens"), (int, float))
        and r["input_price_per_1m_tokens"] > 0
        and isinstance(r.get("cached_input_price_per_1m_tokens"), (int, float))
    ]
    batch_discounts = [
        1 - r["batch_input_price_per_1m_tokens"] / r["input_price_per_1m_tokens"]
        for r in records
        if isinstance(r.get("input_price_per_1m_tokens"), (int, float))
        and r["input_price_per_1m_tokens"] > 0
        and isinstance(r.get("batch_input_price_per_1m_tokens"), (int, float))
    ]
    return {
        "record_count": len(records),
        "median_input": median(inputs) if inputs else None,
        "median_output": median(outputs) if outputs else None,
        "median_cache_discount": median(cache_discounts) if cache_discounts else None,
        "median_batch_discount": median(batch_discounts) if batch_discounts else None,
    }


def render_pricing_index_section(month: str, index_snapshot: dict | None, dataset_version: str) -> list[str]:
    label = month_label(month)
    slug = month_slug(month)
    research_url = f"{SITE}/research/ai-api-pricing-index-{slug}"
    csv_url = f"{research_url}/price-changes.csv"
    lines = [f"## AI API Pricing Index — {label}", ""]
    if index_snapshot:
        source_meta = index_snapshot.get("source") or {}
        stats = summarize_pricing_index(index_snapshot)
        headline_parts = []
        if stats["median_input"] is not None:
            headline_parts.append(f"median input {usd(stats['median_input'])}")
        if stats["median_output"] is not None:
            headline_parts.append(f"median output {usd(stats['median_output'])}")
        if stats["median_cache_discount"] is not None:
            headline_parts.append(f"median cache discount {format_percent(stats['median_cache_discount'])}")
        if stats["median_batch_discount"] is not None:
            headline_parts.append(f"median Batch discount {format_percent(stats['median_batch_discount'])}")
        lines += [
            f"- Dataset version: {dataset_version}",
            f"- UTC cutoff: {index_snapshot.get('cutoff_date')}",
            f"- Frozen public records: {stats['record_count']}",
        ]
        if source_meta.get("commit"):
            lines.append(f"- Source commit: `{source_meta['commit']}`")
        if source_meta.get("artifact_commit"):
            lines.append(f"- Artifact commit: `{source_meta['artifact_commit']}`")
        if source_meta.get("website_projection_sha256"):
            lines.append(f"- Website projection SHA-256: `{source_meta['website_projection_sha256']}`")
        if headline_parts:
            lines.append(f"- Headline statistics: {'; '.join(headline_parts)}")
        lines += [
            f"- Research page: {research_url}",
            f"- Explicit price changes CSV: {csv_url}",
            "",
            "Statistics are calculated from the frozen month-end snapshot. Null or non-comparable values are excluded rather than treated as zero.",
            "",
        ]
    else:
        lines += [
            f"- Monthly pricing indexes archive: {SITE}/research",
            f"- Edition URL (once frozen on the website): {research_url}",
            f"- Explicit price changes CSV: {csv_url}",
            "",
        ]
    return lines


def load_events(root: Path, month: str) -> list[dict]:
    lines = (root / EVENTS).read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines if line.strip()]
    selected = [event for event in events if event["detected_at"][:7] == month]
    return sorted(selected, key=lambda event: (event["detected_at"], event["provider_id"], event["model_id"], event["change_type"]))


def names(dataset: dict) -> dict[tuple[str, str], str]:
    return {(model["provider_id"], model["model_id"]): model["display_name"] for model in dataset["models"]}


def provider_link(provider_id: str) -> str:
    name = PROVIDER_NAMES.get(provider_id, provider_id)
    return f"[{name}]({SITE}/providers/{provider_id}-api-pricing)"


def model_name(event: dict, display: dict) -> str:
    return display.get((event["provider_id"], event["model_id"]), event["model_id"])


def source(event: dict) -> str:
    url = event.get("official_source_url")
    return f"[official]({url})" if url else "–"


def scalar_changes(event: dict) -> list[str]:
    old, new = event.get("old_prices") or {}, event.get("new_prices") or {}
    return [f"{label} {usd(old.get(key))} → {usd(new.get(key))}" for key, label in SCALARS if old.get(key) != new.get(key)]


def describe_price(event: dict) -> str:
    kind = event["change_type"]
    if kind == "temporal_price_schedule_update":
        periods = (event.get("new_time_pricing") or {}).get("periods") or []
        return "time-of-day pricing: " + "; ".join(
            f"{period['id']} input {usd(period['pricing'].get('input'))} / output {usd(period['pricing'].get('output'))}"
            for period in periods
        )
    changes = scalar_changes(event)
    for change in event.get("component_changes") or []:
        label = change["component"].replace("_", " ")
        if not any(text.startswith(label) for text in changes):
            changes.append(f"{label} {usd(change.get('old_amount'))} → {usd(change.get('new_amount'))}")
    return "; ".join(changes) or kind.replace("_", " ")


def describe_lifecycle(event: dict, display: dict) -> str:
    if event["change_type"] == "successor_transition":
        predecessor = event.get("predecessor_model_id")
        return f"replaces {display.get((event['provider_id'], predecessor), predecessor)}" if predecessor else "successor model"
    lifecycle = event.get("new_lifecycle") or {}
    old, new = event.get("old_status"), event.get("new_status")
    parts = [f"{old} → {new}" if old and old != new else str(new)]
    for key, label in (("deprecation_date", "deprecated"), ("retirement_date", "retires")):
        if lifecycle.get(key):
            parts.append(f"{label} {lifecycle[key]}")
    replacement = lifecycle.get("replacement_model_id")
    if replacement:
        parts.append(f"replacement {display.get((event['provider_id'], replacement), replacement)}")
    return ", ".join(parts)


def table(header: str, rows: list[str]) -> list[str]:
    columns = header.count("|") - 1
    return [header, "|" + " --- |" * columns, *rows, ""]


def render(
    month: str,
    events: list[dict],
    dataset: dict,
    snapshot: str,
    index_snapshot: dict | None = None,
) -> str:
    display = names(dataset)
    label = month_label(month)
    slug = month_slug(month)
    providers = Counter(event["provider_id"] for event in events)
    price = [event for event in events if event["change_type"] in PRICE_TYPES]
    added = [event for event in events if event["change_type"] == "model_added"]
    lifecycle = [event for event in events if event["change_type"] in LIFECYCLE_TYPES]
    scheduled = [event for event in events if event["change_type"] == "scheduled_price_change"]
    lines = [
        f"## AI API prices in {label}",
        "",
        f"{len(events)} changes across {len(providers)} providers, taken from the dataset's price-change log. "
        "Prices are USD list prices per 1M tokens unless the model's record says otherwise; every row links the provider's own page.",
        "",
    ]
    if price:
        lines += ["### Price changes", ""] + table(
            "| Date | Provider | Model | Change | Source |",
            [f"| {e['detected_at']} | {provider_link(e['provider_id'])} | {model_name(e, display)} | {describe_price(e)} | {source(e)} |" for e in price],
        )
    if scheduled:
        lines += ["### Announced price changes", ""] + table(
            "| Announced | Provider | Model | Takes effect | Change | Source |",
            [f"| {e['detected_at']} | {provider_link(e['provider_id'])} | {model_name(e, display)} | {e['effective_from']} | {describe_price(e)} | {source(e)} |" for e in scheduled],
        )
    if added:
        lines += ["### New models", ""] + table(
            "| Date | Provider | Model | Input / output | Source |",
            [
                f"| {e['detected_at']} | {provider_link(e['provider_id'])} | {model_name(e, display)} | "
                f"{usd((e.get('new_prices') or {}).get('input'))} / {usd((e.get('new_prices') or {}).get('output'))} | {source(e)} |"
                for e in added
            ],
        )
    if lifecycle:
        lines += ["### Deprecations and replacements", ""] + table(
            "| Date | Provider | Model | What changed | Source |",
            [f"| {e['detected_at']} | {provider_link(e['provider_id'])} | {model_name(e, display)} | {describe_lifecycle(e, display)} | {source(e)} |" for e in lifecycle],
        )
    lines += [
        f"Compare current prices: [model price comparison]({SITE}/model-pricing-comparison) · "
        f"[price change monitor]({SITE}/model-price-monitor) · [cost calculator]({SITE}/ai-api-cost-calculator) · "
        f"[monthly pricing index]({SITE}/research/ai-api-pricing-index-{slug})",
        "",
        "## This release",
        "",
        f"- Snapshot `{snapshot}`: {dataset['model_count']} models from {dataset['provider_count']} providers, last verified {dataset['last_verified_at'][:10]}.",
        "- Assets: GitHub Pages V1 and Pricing V2 (Hugging Face) JSON, CSV and metadata, plus `release-manifest.json` and `SHA256SUMS.txt`. "
        "The manifest records the exact Dataset and Website commits.",
        "- Zenodo archives this release under its own DOI version. For live data use the [static API](https://aicostbudget.github.io/ai-api-pricing-data/api/v1/prices.json).",
        "",
    ]
    lines += render_pricing_index_section(month, index_snapshot, str(dataset.get("dataset_version") or "1.0.0"))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--month", required=True, help="YYYY-MM")
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--website-repo", type=Path, help="Optional Website checkout containing frozen monthly pricing index snapshots")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check", action="store_true", help=f"exit {NO_EVENTS} when the month has no events")
    args = parser.parse_args()
    month_label(args.month)
    events = load_events(args.root, args.month)
    if not events:
        print(f"No price-change events in {args.month}", file=sys.stderr)
        sys.exit(NO_EVENTS if args.check else 0)
    if args.check:
        return
    dataset = json.loads((args.root / PRICES).read_text(encoding="utf-8"))
    index_snapshot = load_pricing_index_snapshot(args.website_repo, args.month)
    notes = render(args.month, events, dataset, args.snapshot, index_snapshot=index_snapshot)
    if args.output:
        args.output.write_text(notes, encoding="utf-8", newline="\n")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(notes)


if __name__ == "__main__":
    main()
