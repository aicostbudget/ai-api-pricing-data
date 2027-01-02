import json
import unittest

from scripts import update_readme_prices as readme


def model(provider, model_id, input_price, output_price, status="active", unit="1M tokens"):
    return {
        "provider_id": provider, "model_id": model_id, "display_name": model_id.upper(), "status": status,
        "access_status": "public", "binding_status": "approved",
        "price_records": [{
            "processing_mode": "standard", "pricing_status": "current", "currency": "USD",
            "calculation_default": True, "verification_status": "verified", "context_class": "short",
            "verified_at": "2026-10-25T00:00:00Z", "source_refs": ["https://example.org/pricing"],
            "charges": [{"component": side, "amount": amount, "modality": "text", "unit": "per_1m_tokens"}
                        for side, amount in (("input", input_price), ("output", output_price))],
        }],
        "pricing": {"unit": unit, "currency": "USD", "input": input_price, "output": output_price},
    }


class ReadmePriceTableTests(unittest.TestCase):
    def test_committed_readme_matches_published_prices(self):
        dataset = json.loads((readme.ROOT / "api/v1/prices.json").read_text(encoding="utf-8"))
        text = (readme.ROOT / "README.md").read_text(encoding="utf-8")
        self.assertEqual(readme.updated_readme(text, dataset), text, "run python scripts/update_readme_prices.py")
        self.assertNotIn("utm_", readme.render(dataset))

    def test_range_uses_active_token_priced_models_only(self):
        dataset = {"model_count": 5, "last_verified_at": "2026-10-30T08:35:21Z", "models": [
            model("openai", "cheap", 0.1, 0.5),
            model("openai", "dear", 30, 180),
            model("openai", "retired", 0.01, 0.02, status="retired"),
            model("openai", "tts", 1, 2, unit="1M characters"),
            model("openai", "embed", 0.02, None),
        ]}
        table = readme.render(dataset)
        self.assertIn("| 4 / 5 | 2 | [CHEAP]", table)
        self.assertIn("$0.10 / $0.50 | [DEAR]", table)
        self.assertNotIn("RETIRED", table)
        self.assertNotIn("TTS", table)
        self.assertIn("Most recent price verification: **2026-10-30**", table)
        self.assertNotIn("Anthropic", table)

    def test_single_model_provider_does_not_repeat_itself(self):
        table = readme.render({"model_count": 1, "last_verified_at": "2026-10-30T00:00:00Z", "models": [model("meta", "muse", 1.25, 4.25)]})
        self.assertIn("| 1 / 1 | 1 |", table)
        self.assertIn("| same model |", table)

    def test_non_comparable_and_cloud_providers_remain_visible(self):
        tiered = model("xai", "grok-tiered", 2, 10)
        tiered["price_records"][0]["prompt_token_threshold"] = 128000
        time_based = model("deepseek", "deepseek-chat", 0.3, 1.2)
        time_based["price_records"] = []
        time_based["time_pricing"] = {"timezone": "UTC", "windows": []}
        cloud_active = model("aws", "bedrock-claude", 3, 15)
        cloud_dep = model("google-cloud", "vertex-old", 1, 5, status="deprecated")
        dataset = {
            "model_count": 4,
            "provider_count": 4,
            "last_verified_at": "2027-01-01T00:00:00Z",
            "models": [tiered, time_based, cloud_active, cloud_dep],
        }
        table = readme.render(dataset)
        self.assertIn("| [xAI](https://aicostbudget.com/en/providers/xai-api-pricing) | 1 / 1 | 0 | Tiered long-context — see [xai.json]", table)
        self.assertIn("| [DeepSeek](https://aicostbudget.com/en/providers/deepseek-api-pricing) | 1 / 1 | 0 | Peak/off-peak time pricing — see [deepseek.json]", table)
        self.assertIn("Cloud hosts also tracked in V1: AWS (1/1 active), Google Cloud (0/1 active) — 1 active / 2 total cloud-hosted models", table)
        self.assertNotIn("utm_", table)

    def test_rank_requires_explicit_comparable_rates(self):
        for level, key, value in [
            (0, "access_status", "restricted"), (0, "binding_status", "unresolved"),
            (0, "price_records", None), (1, "calculation_default", False),
            (1, "processing_mode", "batch"), (1, "verification_status", "review_required"),
            (1, "context_class", "long"), (1, "prompt_token_threshold", 100000), (2, "modality", "audio"),
            (1, "verified_at", None), (1, "source_refs", []), (2, "amount", "unknown"),
            (2, "amount", "0.001"), (2, "unit", "per_character"),
        ]:
            with self.subTest(key=key):
                row = model("openai", "sample", 1, 2)
                rate = row["price_records"][0]
                (row, rate, rate["charges"][0])[level][key] = value
                self.assertFalse(readme.token_priced(row))

    def test_missing_access_and_ambiguous_defaults_fail_closed(self):
        row = model("openai", "sample", 1, 2)
        del row["access_status"]
        self.assertFalse(readme.token_priced(row))
        row["access_status"] = "public"
        row["price_records"] *= 2
        self.assertFalse(readme.token_priced(row))

    def test_usd_keeps_significant_decimals(self):
        self.assertEqual(readme.usd(0.125), "$0.125")
        self.assertEqual(readme.usd(0.005), "$0.005")
        self.assertEqual(readme.usd(2), "$2.00")
        self.assertEqual(readme.usd(1250), "$1,250.00")

    def test_missing_markers_fail(self):
        with self.assertRaisesRegex(ValueError, "markers"):
            readme.updated_readme("# no table\n", {"model_count": 0, "last_verified_at": "x", "models": []})


if __name__ == "__main__":
    unittest.main()
