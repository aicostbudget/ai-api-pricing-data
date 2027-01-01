"""Read a V1 contract. Never calculate a quote or update the baseline."""
import json
import os
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from urllib.request import urlopen

URL = "https://aicostbudget.github.io/ai-api-pricing-data/api/v1/prices.json"
BASE = Path(__file__).with_name("baseline.example.json")
FLAGS = ("status", "release_stage", "access_status", "binding_status")


def require(ok, label):
    if not ok:
        raise ValueError("Cannot compare: " + label)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def read(raw):
    return json.loads(raw, object_pairs_hook=unique, parse_float=Decimal,
                      parse_constant=lambda _: require(False, "non-finite number"))


def contract(model):
    # Compare every tier and mode, even when it isn't a default.
    result = {key: model[key] for key in FLAGS}
    rates = {}
    defaults = {}
    terms = {}
    for record in model["price_records"]:
        rid = record["id"]
        require(rid not in terms and record["currency"] == "USD", "record identity or currency")
        require(type(record["calculation_default"]) is bool, "default eligibility")
        defaults[rid] = record["calculation_default"]
        terms[rid] = {k: v for k, v in record.items()
                      if k not in ("charges", "checked_at", "verified_at", "calculation_default")}
        require(record["charges"], "empty charges")
        for charge in record["charges"]:
            key = charge["id"]
            require(key not in rates and key.startswith(rid + ":"), "charge identity")
            require(charge["unit"] == "per_1m_tokens", "unit")
            amount = charge["amount"]
            require(isinstance(amount, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", amount), "amount")
            rates[key] = Decimal(amount)
            terms[key] = {k: v for k, v in charge.items() if k != "amount"}
    require(rates, "no rates")
    return result, rates, defaults, terms


def compare(data, baseline):
    require(data["dataset_version"] == baseline["dataset_version"] == "1.0.0", "version")
    require(isinstance(data["models"], list) and len(data["models"]) == data["model_count"], "model count")
    require(datetime.fromisoformat(data["generated_at"].replace("Z", "+00:00")) >=
            datetime.fromisoformat(baseline["generated_at"].replace("Z", "+00:00")), "older export")
    old = baseline["model"]
    matches = [m for m in data["models"] if (m["provider_id"], m["model_id"]) ==
               (old["provider_id"], old["model_id"])]
    require(len(matches) == 1, "missing or ambiguous model")
    current = matches[0]
    a, prices, defaults, terms = contract(old)
    b, latest, eligibility, scope = contract(current)
    require(scope == terms and latest.keys() == prices.keys(), "changed billing terms or charge set")
    lines = []
    for key in FLAGS:
        require(isinstance(b[key], str) and re.fullmatch("[a-z][a-z0-9_]*", b[key]), key)
        if a[key] != b[key]:
            lines.append(f"{key}: {a[key]} -> {b[key]}")
    for key in sorted(prices):
        if prices[key] != latest[key]:
            lines.append(f"{key}: {prices[key]} -> {latest[key]} USD/1M tokens")
    for key in sorted(defaults):
        if defaults[key] != eligibility[key]:
            lines.append(f"{key} default: {defaults[key]} -> {eligibility[key]}")
    return lines


def main():
    with urlopen(URL, timeout=30) as response:
        require(response.geturl() == URL and response.status == 200, "unexpected response")
        data = read(response.read(16_000_000))
    baseline = read(BASE.read_bytes())
    lines = compare(data, baseline)
    model = baseline["model"]
    report = "\n".join(["### AI price check", "", model["provider_id"] + "/" + model["model_id"],
                        "", *["- " + line for line in (lines or ["No tracked changes"])],
                        "", "[Price history](https://aicostbudget.com/en/llm-api-price-history)",
                        "Source: AICostBudget (CC BY 4.0). Contract comparison only."])
    print(report)
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            print(report, file=summary)


if __name__ == "__main__":
    main()
