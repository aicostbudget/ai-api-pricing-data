import csv
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from scripts.lib import (
    DATA,
    ROOT,
    append_history_if_changed,
    build_dataset,
    csv_rows,
    history_entry,
    comparable_history,
    load_models,
    load_providers,
    utc_now,
    utc_today,
)
from tests.freshness_assertions import assert_evidence_backed_timestamp


def copy_build_fixture(output_root: Path) -> Path:
    output_data = output_root / "data"
    output_data.mkdir(parents=True)
    for filename in ("prices.json", "prices.csv"):
        shutil.copy2(DATA / filename, output_data / filename)
    for dirname in ("history", "snapshots"):
        shutil.copytree(DATA / dirname, output_data / dirname)
    return output_data


def run_isolated_build(output_root: Path, generated_at: str | None = None) -> None:
    command = [sys.executable, "scripts/build.py", "--output-root", str(output_root)]
    if generated_at is not None:
        command.extend(["--generated-at", generated_at])
    subprocess.run(
        command,
        cwd=ROOT,
        check=True,
    )


class DatasetTests(unittest.TestCase):
    def test_counts_and_duplicates(self):
        providers = load_providers()
        models = load_models()
        self.assertEqual(len({item["provider_id"] for item in providers}), len(providers))
        self.assertEqual(len({(item["provider_id"], item["model_id"]) for item in models}), len(models))
        required_providers = {
            "openai", "anthropic", "google-gemini", "xai", "deepseek",
            "mistral-ai", "cohere", "moonshot-ai", "alibaba-qwen", "meta",
            "perplexity", "amazon-nova", "zhipu-ai", "minimax",
        }
        self.assertTrue(required_providers <= {item["provider_id"] for item in providers})
        self.assertTrue(
            {"kimi-k3", "kimi-k2.7-code", "kimi-k2.6"}
            <= {item["model_id"] for item in models if item["provider_id"] == "moonshot-ai"}
        )

    def test_cohere_parse_uses_page_billing_without_token_prices(self):
        by_key = {(model["provider_id"], model["model_id"]): model for model in load_models()}
        parse = by_key[("cohere", "parse-v5.0")]
        self.assertTrue(all(parse["pricing"][field] is None for field in ("unit", "input", "output", "cached_input", "cache_write", "cache_write_1h", "batch_input", "batch_output")))
        self.assertEqual(
            parse["pricing_components"],
            [{
                "id": "document_parsing_pages",
                "component": "document_page",
                "modality": "document",
                "unit": "per_1000_pages",
                "amount": 1.5,
                "currency": "USD",
                "processing_mode": "standard",
                "pricing_status": "current",
                "calculation_default": False,
                "effective_from": "2026-08-27",
                "effective_until": None,
            }],
        )

    def test_verified_additions_and_price_corrections(self):
        by_key = {(model["provider_id"], model["model_id"]): model for model in load_models()}
        expected = {
            ("google-gemini", "gemini-3.6-flash"): (0.75, 0.075, 3.75, 0.375, 1.875, "2026-08-13"),
            ("google-gemini", "gemini-3.7-flash"): (0.75, 0.075, 3.75, 0.375, 1.875, "2026-08-13"),
            ("google-gemini", "gemini-3.8-flash"): (0.75, 0.075, 3.75, 0.375, 1.875, "2026-09-02"),
            ("google-gemini", "gemini-3.5-flash-lite"): (0.3, 0.03, 2.5, 0.15, 1.25, None),
            ("xai", "grok-4.5"): (2.0, 0.3, 6.0, 1.6, 4.8, None),
        }
        for key, values in expected.items():
            row = by_key[key]
            self.assertEqual(
                (
                    row["pricing"]["input"],
                    row["pricing"]["cached_input"],
                    row["pricing"]["output"],
                    row["pricing"]["batch_input"],
                    row["pricing"]["batch_output"],
                    row["effective_from"],
                ),
                values,
            )
            expected_verified_at = {
                "gemini-3.6-flash": "2026-08-29T05:28:25Z",
                "gemini-3.7-flash": "2026-08-29T05:28:25Z",
                "gemini-3.8-flash": "2026-09-03T18:03:16Z",
            }.get(key[1], "2026-08-08T18:00:00Z")
            verified_at = datetime.fromisoformat(row["last_verified_at"].replace("Z", "+00:00"))
            self.assertGreaterEqual(verified_at, datetime.fromisoformat(expected_verified_at.replace("Z", "+00:00")))
            self.assertLessEqual(verified_at, datetime.now(timezone.utc))
            self.assertTrue(row["official_source_url"].startswith("https://"))

        self.assertEqual(
            tuple(by_key[("openai", "gpt-5.6-terra")]["pricing"][field] for field in ("input", "cached_input", "output")),
            (2.0, 0.2, 12.0),
        )
        self.assertEqual(
            tuple(by_key[("openai", "gpt-5.6-luna")]["pricing"][field] for field in ("input", "cached_input", "output")),
            (0.2, 0.02, 1.2),
        )
        self.assertIsNone(by_key[("openai", "gpt-5.6-terra")]["effective_from"])
        self.assertIsNone(by_key[("openai", "gpt-5.6-luna")]["effective_from"])

    def test_gpt_5_6_sol_and_claude_sonnet_5_current_truth(self):
        by_key = {(model["provider_id"], model["model_id"]): model for model in load_models()}
        sol = by_key[("openai", "gpt-5.6-sol")]
        self.assertEqual(
            tuple(sol["pricing"][field] for field in ("input", "cached_input", "cache_write", "output")),
            (5.0, 0.5, 6.25, 30.0),
        )
        self.assertEqual(sol["official_source_url"], "https://developers.openai.com/api/docs/models/gpt-5.6-sol")

        sonnet = by_key[("anthropic", "claude-sonnet-5")]
        self.assertEqual(
            tuple(sonnet["pricing"][field] for field in ("input", "cached_input", "cache_write", "cache_write_1h", "output")),
            (2.0, 0.2, 2.5, 4.0, 10.0),
        )
        self.assertNotIn("2026-08-31", sonnet["notes"])
        self.assertIn("canceled", sonnet["notes"])

    def test_p3_promoted_records_preserve_verified_pricing_semantics(self):
        by_key = {
            f"{model['provider_id']}/{model['model_id']}": model
            for model in load_models()
        }
        expected = {
            "anthropic/claude-fable-5": (10.0, 1.0, 50.0, 12.5, 20.0, 5.0, 25.0),
            "google-gemini/gemini-3.1-flash-lite": (0.25, 0.025, 1.5, None, None, 0.125, 0.75),
            "google-gemini/gemini-3.5-flash": (1.5, 0.15, 9.0, None, None, 0.75, 4.5),
            "openai/gpt-5.4": (2.5, 0.25, 15.0, None, None, 1.25, 7.5),
            "openai/gpt-5.4-nano": (0.2, 0.02, 1.25, None, None, 0.1, 0.625),
            "openai/gpt-5.4-pro": (30.0, None, 180.0, None, None, 15.0, 90.0),
            "openai/gpt-5.5-pro": (30.0, None, 180.0, None, None, 15.0, 90.0),
        }
        expected_verified_at = {
            "anthropic/claude-fable-5": "2026-09-29T11:55:08Z",
            "google-gemini/gemini-3.1-flash-lite": "2026-09-29T11:55:14Z",
            "google-gemini/gemini-3.5-flash": "2026-09-29T11:55:12Z",
            "openai/gpt-5.4": "2026-09-29T11:55:03Z",
            "openai/gpt-5.4-pro": "2026-09-29T11:55:02Z",
            "openai/gpt-5.5-pro": "2026-09-29T11:55:00Z",
        }
        for internal_id, values in expected.items():
            row = by_key[internal_id]
            self.assertEqual(
                tuple(
                    row["pricing"][field]
                    for field in (
                        "input",
                        "cached_input",
                        "output",
                        "cache_write",
                        "cache_write_1h",
                        "batch_input",
                        "batch_output",
                    )
                ),
                values,
                internal_id,
            )
            deprecated_ids = {
                "openai/gpt-5.4-nano",
                "google-gemini/gemini-3.5-flash",
                "google-gemini/gemini-3.7-flash",
            }
            routed_ids = {"google-gemini/gemini-3.5-flash", "google-gemini/gemini-3.7-flash"}  # retired redirect since 2026-11-09
            expected_status = "retired" if internal_id in routed_ids else "deprecated" if internal_id in deprecated_ids else "active"
            self.assertEqual(row["status"], expected_status, internal_id)
            if internal_id == "openai/gpt-5.4-nano":
                self.assertEqual(row["accessed_at"], row["last_verified_at"], internal_id)
                self.assertGreaterEqual(row["last_verified_at"][:10], "2026-10-01", internal_id)
            elif internal_id in routed_ids:
                self.assertEqual(row["accessed_at"], row["last_verified_at"], internal_id)
                self.assertGreaterEqual(row["last_verified_at"][:10], "2026-11-09", internal_id)
            elif internal_id.startswith("google-gemini/gemini-3.") and row["status"] in {"deprecated", "retired"}:
                self.assertEqual(row["accessed_at"], expected_verified_at[internal_id], internal_id)
                self.assertGreaterEqual(row["last_verified_at"][:10], "2026-10-08", internal_id)
            else:
                self.assertEqual(row["accessed_at"], row["last_verified_at"], internal_id)
                assert_evidence_backed_timestamp(self, internal_id, row["last_verified_at"], expected_verified_at[internal_id])
            self.assertEqual(row["effective_from"], "2026-07-03", internal_id)
            self.assertTrue(row["official_source_url"].startswith("https://"), internal_id)
            self.assertTrue(row["notes"], internal_id)

    def test_no_negative_prices_and_sources(self):
        for model in load_models():
            self.assertTrue(model["official_source_url"].startswith("https://"))
            for value in model["pricing"].values():
                if isinstance(value, (int, float)):
                    self.assertGreaterEqual(value, 0)

    def test_claude_opus_5_public_v1_record_is_present(self):
        by_key = {(model["provider_id"], model["model_id"]): model for model in load_models()}
        opus5 = by_key[("anthropic", "claude-opus-5")]
        opus48 = by_key[("anthropic", "claude-opus-4.8")]
        self.assertEqual(opus5["display_name"], "Claude Opus 5")
        self.assertEqual(opus5["status"], "active")
        self.assertEqual(opus5["effective_from"], "2026-07-24")
        self.assertEqual(opus5["pricing"]["input"], 5.0)
        self.assertEqual(opus5["pricing"]["output"], 25.0)
        self.assertEqual(opus5["pricing"]["cached_input"], 0.5)
        self.assertEqual(opus5["pricing"]["cache_write"], 6.25)
        self.assertEqual(opus5["pricing"]["cache_write_1h"], 10.0)
        self.assertEqual(opus5["pricing"]["batch_input"], 2.5)
        self.assertEqual(opus5["pricing"]["batch_output"], 12.5)
        self.assertEqual(opus48["display_name"], "Claude Opus 4.8")
        self.assertEqual(opus48["status"], "active")

    def test_gemini_rollover_snapshot(self):
        from scripts.lib import projected_pricing, project_gemini_rates
        from scripts.export_huggingface_history import scalar_prices
        from copy import deepcopy

        def snapshot(name):
            path = DATA / "snapshots" / name / "prices.json"
            return json.loads(path.read_text(encoding="utf-8"))["models"]

        old = snapshot("2027-01-01")
        new = snapshot("2027-01-01-2")
        expected = deepcopy(old)
        project_gemini_rates(expected, "2027-01-01T12:00:00Z")
        self.assertEqual(expected, new)
        self.assertEqual(sum(a != b for a, b in zip(old, new)), 9)
        for a, b in zip(old, new, strict=True):
            if a == b:
                continue
            for key in ("provider_id", "model_id", "status", "last_verified_at", "official_source_url"):
                self.assertEqual(a[key], b[key])
            for x, y in zip(a["price_records"], b["price_records"], strict=True):
                self.assertEqual(x["charges"], y["charges"])
            rates = projected_pricing(b)
            if "effective_price_ids" in b:
                self.assertEqual(a["pricing"], b["pricing"])
                self.assertEqual(a["price_records"], b["price_records"])
                self.assertEqual(scalar_prices(b)["input_price"], rates["input"])
                broken = deepcopy(b)
                broken["effective_price_ids"]["batch"] = "wrong-period"
                with self.assertRaises(ValueError):
                    projected_pricing(broken)
            elif b["model_id"].endswith("-lite"):
                self.assertGreater(rates["batch_cached_input"], 0)
            else:
                self.assertEqual([rates[k] for k in ("input", "output", "cached_input")], [1.5, 7.5, .15])
            broken = deepcopy(a)
            broken["price_records"] = []
            with self.assertRaises(ValueError):
                project_gemini_rates([broken], "2027-01-01T12:00:00Z")

    def test_json_csv_consistency(self):
        dataset = json.loads((DATA / "prices.json").read_text(encoding="utf-8"))
        self.assertEqual(dataset, build_dataset(dataset["generated_at"]))
        with (DATA / "prices.csv").open(encoding="utf-8", newline="") as handle:
            actual_rows = list(csv.DictReader(handle))
        expected_rows = [{k: "" if v is None else str(v) for k, v in row.items()} for row in csv_rows(build_dataset(dataset["generated_at"])["models"])]
        self.assertEqual(actual_rows, expected_rows)

    def test_generated_at_is_real_utc_and_consistent(self):
        dataset = json.loads((DATA / "prices.json").read_text(encoding="utf-8"))
        meta = json.loads((ROOT / "api" / "v1" / "meta.json").read_text(encoding="utf-8"))
        generated_at = dataset["generated_at"]
        self.assertEqual(generated_at, meta["generated_at"])
        self.assertNotEqual(generated_at, "1970-01-01T00:00:00Z")
        self.assertRegex(generated_at, re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"))
        parsed = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
        self.assertIsNotNone(parsed.tzinfo)
        latest_verified_at = max(
            datetime.fromisoformat(model["last_verified_at"].replace("Z", "+00:00"))
            for model in load_models()
        )
        self.assertGreaterEqual(parsed, latest_verified_at)

    def test_verification_timestamps_are_not_in_the_future(self):
        now = datetime.now(timezone.utc)
        for model in load_models():
            for field in ("accessed_at", "last_verified_at"):
                parsed = datetime.fromisoformat(model[field].replace("Z", "+00:00"))
                self.assertLessEqual(parsed, now, f"{model['provider_id']}/{model['model_id']} {field}")

    def test_api_outputs_parse(self):
        json.loads((ROOT / "api" / "v1" / "prices.json").read_text(encoding="utf-8"))
        json.loads((ROOT / "api" / "v1" / "meta.json").read_text(encoding="utf-8"))
        self.assertTrue((ROOT / "api" / "v1" / "prices.csv").exists())

    def test_api_metadata_product_links_are_canonical(self):
        meta = json.loads((ROOT / "api" / "v1" / "meta.json").read_text(encoding="utf-8"))
        expected = {
            "website": "https://aicostbudget.com/en/datasets/ai-api-pricing",
            "calculator": "https://aicostbudget.com/en/ai-api-cost-calculator",
            "comparison": "https://aicostbudget.com/en/model-pricing-comparison",
            "price_monitor": "https://aicostbudget.com/en/model-price-monitor",
        }
        self.assertEqual({key: meta[key] for key in expected}, expected)
        self.assertTrue(all("utm_" not in url for url in expected.values()))

    def test_build_reproducible(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_root = Path(tmp)
            output_data = copy_build_fixture(output_root)
            before = json.loads((output_data / "prices.json").read_text(encoding="utf-8"))
            run_isolated_build(output_root)
            after = json.loads((output_data / "prices.json").read_text(encoding="utf-8"))
            before["generated_at"] = after["generated_at"]
            self.assertEqual(before, after)

    def test_build_accepts_explicit_generated_at(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_root = Path(tmp)
            output_data = copy_build_fixture(output_root)
            generated_at = "2026-09-29T12:45:00Z"
            run_isolated_build(output_root, generated_at)
            dataset = json.loads((output_data / "prices.json").read_text(encoding="utf-8"))
            metadata = json.loads((output_root / "api/v1/meta.json").read_text(encoding="utf-8"))
            self.assertEqual(dataset["generated_at"], generated_at)
            self.assertEqual(metadata["generated_at"], generated_at)

    def test_build_twice_preserves_history_without_duplicate_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_root = Path(tmp)
            output_data = copy_build_fixture(output_root)

            def line_counts() -> dict[str, int]:
                return {
                    str(path.relative_to(output_data)): len(path.read_text(encoding="utf-8").splitlines())
                    for path in sorted((output_data / "history").glob("*/*.jsonl"))
                }

            before = line_counts()
            run_isolated_build(output_root)
            after_first = line_counts()
            run_isolated_build(output_root)
            after_second = line_counts()
            self.assertTrue(before)
            self.assertEqual(after_first, after_second)
            for key, count in before.items():
                self.assertGreaterEqual(after_first[key], count)

    def test_history_records_are_valid_jsonl_with_required_fields(self):
        required = {
            "recorded_at",
            "provider_id",
            "model_id",
            "pricing",
            "official_source_url",
            "effective_from",
            "last_verified_at",
            "notes",
        }
        history_paths = sorted((DATA / "history").glob("*/*.jsonl"))
        self.assertTrue(history_paths)
        for path in history_paths:
            for line in path.read_text(encoding="utf-8").splitlines():
                record = json.loads(line)
                self.assertFalse(required - record.keys(), path)

    def test_no_semantic_duplicate_history_entries(self):
        for path in sorted((DATA / "history").glob("*/*.jsonl")):
            seen = set()
            for line in path.read_text(encoding="utf-8").splitlines():
                record = json.loads(line)
                key = json.dumps(comparable_history(record), sort_keys=True)
                self.assertNotIn(key, seen, path)
                seen.add(key)

    def test_price_change_adds_history_entry(self):
        model = load_models()[0]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.jsonl"
            first = history_entry(model, utc_now())
            self.assertTrue(append_history_if_changed(path, first))
            self.assertFalse(append_history_if_changed(path, history_entry(model, utc_now())))
            changed_model = json.loads(json.dumps(model))
            changed_model["pricing"]["input"] = 999999
            self.assertTrue(append_history_if_changed(path, history_entry(changed_model, utc_now())))
            self.assertEqual(len(path.read_text(encoding="utf-8").splitlines()), 2)

    def test_build_preserves_old_snapshots_and_uses_utc_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_root = Path(tmp)
            output_data = copy_build_fixture(output_root)
            old_snapshot = output_data / "snapshots" / "1999-12-31"
            marker = old_snapshot / "marker.txt"
            old_snapshot.mkdir(parents=True, exist_ok=True)
            marker.write_text("keep\n", encoding="utf-8")
            run_isolated_build(output_root)
            self.assertTrue(marker.exists())
            today_snapshot = output_data / "snapshots" / utc_today()
            self.assertTrue((today_snapshot / "prices.json").exists())
            self.assertTrue((today_snapshot / "prices.csv").exists())


if __name__ == "__main__":
    unittest.main()
