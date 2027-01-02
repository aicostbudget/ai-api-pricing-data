import csv
import json
import re
import tempfile
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from scripts.export_huggingface import (
    CACHE_HEAVY_CHAT_FIELD,
    CSV_HEADERS,
    VIEWER_DERIVED_FIELDS,
    cache_heavy_chat_price,
    HF_DIR,
    META_PATH,
    PROJECTION_PATH,
    VIEWER_CSV_HEADERS,
    VIEWER_OMITTED_FIELDS,
    artifact_contents,
    build_public_records,
    date_only,
    expected_public_keys,
    parse_date,
    public_pricing_components,
    public_note,
    preserve_existing_generated_at_for_timestamp_only_change,
    validate_dataset_card_urls,
    validate_huggingface_artifacts,
)


class HuggingFaceExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = json.loads((HF_DIR / "prices.json").read_text(encoding="utf-8"))
        cls.metadata = cls.payload["metadata"]
        cls.records = cls.payload["records"]
        cls.projection = json.loads(PROJECTION_PATH.read_text(encoding="utf-8"))
        with (HF_DIR / "prices.csv").open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            cls.prices_csv_headers = tuple(reader.fieldnames or ())
            cls.prices_csv_rows = list(reader)
        with (HF_DIR / "train.csv").open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            cls.train_csv_headers = tuple(reader.fieldnames or ())
            cls.train_csv_rows = list(reader)

    def test_public_billing_notes_roundtrip(self):
        notes = {r["model_id"]: r["notes"] for r in self.records}
        for rows in (self.prices_csv_rows, self.train_csv_rows):
            self.assertEqual({r["model_id"]: r["notes"] for r in rows}, {k: v or "" for k, v in notes.items()})
        for model in ("deepseek-flash", "deepseek-v4-pro"):
            self.assertIn("50% lower", notes[model])
            self.assertIn("Chinese public holidays", notes[model])
        self.assertTrue(notes["deepseek-v4-pro"].startswith("Higher-capability DeepSeek tier"))
        for model in ("gemini-3.5-transcribe", "gemini-3.5-transcribe-live"):
            self.assertIn("Do not assume caching or discounted processing rates apply.", notes[model])
        for model in ("grok-voice-transcribe-1.0", "grok-voice-transcribe-2.0"):
            self.assertIn("REST", notes[model])
            self.assertIn("streaming", notes[model])
        self.assertIn("redirected to grok-voice-transcribe-2.0", notes["grok-voice-transcribe-1.0"])
        for row in self.projection["models"]:
            note = notes.get(row["id"]) or ""
            if "legacy fallback" not in note:
                continue
            if row["pricingSourceType"] == "redirected_verified_billing":
                self.assertIn("redirected to " + row["billingModelInternalId"].split("/")[-1], note)
                self.assertIn("historical reference only", note)
            elif row["id"] in {"kimi-k2.6", "kimi-k2.7-code", "gpt-5.3-codex", "gpt-5.4-nano"}:
                self.assertIn("match the selected verified billing record", note)
            else:
                self.assertIn("must not be treated as V2 verified pricing", note)

    def test_note_guards_preserve_unresolved_warnings(self):
        rows = {r["id"]: r for r in self.projection["models"]}
        row = rows["kimi-k2.6"]
        self.assertEqual(public_note(row, "warning", {"inputPrice": -1}), "warning")
        self.assertEqual(public_note(dict(row, selectedBillingPriceRecordId=None), "warning", {}), "warning")
        for model in ("gemini-2.5-pro", "deepseek-flash", "gemini-3.5-transcribe", "grok-voice-transcribe-1.0"):
            row = rows[model]
            legacy = {} if model == "gemini-2.5-pro" else None
            self.assertEqual(public_note(dict(row, verificationStatus="review_required"), "warning", legacy), "warning")
            self.assertEqual(public_note(dict(row, blockedFromDefaultReasons=["unresolved"]), "warning", legacy), "warning")
        self.assertEqual(public_note(dict(rows["gemini-2.5-pro"], billingModelInternalId="other"), "warning", {}), "warning")
        self.assertEqual(public_note(dict(rows["deepseek-flash"], timePricing=None), "old"), "old")

    def test_export_artifacts_are_internally_consistent(self):
        validate_huggingface_artifacts()
        self.assertEqual(self.metadata["schema_version"], "1.11.0")
        self.assertEqual(self.metadata["last_verified_at"], self.metadata["last_updated"])

    def test_viewer_projection_preserves_rows_identities_providers_and_values(self):
        json_keys = {(row["provider_id"], row["model_id"]) for row in self.records}
        prices_by_key = {
            (row["provider_id"], row["model_id"]): row
            for row in self.prices_csv_rows
        }
        train_by_key = {
            (row["provider_id"], row["model_id"]): row
            for row in self.train_csv_rows
        }

        self.assertEqual(len(self.train_csv_rows), len(self.prices_csv_rows))
        self.assertEqual(len(self.train_csv_rows), len(self.records))
        self.assertEqual(set(train_by_key), set(prices_by_key))
        self.assertEqual(set(train_by_key), json_keys)
        self.assertEqual(
            {row["provider_id"] for row in self.train_csv_rows},
            {row["provider_id"] for row in self.prices_csv_rows},
        )
        self.assertEqual(
            len({row["provider_id"] for row in self.train_csv_rows}),
            self.metadata["provider_count"],
        )
        self.assertIn("xai", {row["provider_id"] for row in self.train_csv_rows})
        self.assertIn("moonshot-ai", {row["provider_id"] for row in self.train_csv_rows})
        for key, train_row in train_by_key.items():
            self.assertEqual(
                {field: value for field, value in train_row.items() if field not in VIEWER_DERIVED_FIELDS},
                {
                    field: prices_by_key[key][field]
                    for field in VIEWER_CSV_HEADERS
                    if field not in VIEWER_DERIVED_FIELDS
                },
                key,
            )

    def test_cache_heavy_chat_price_is_share_weighted_sum_of_row_prices(self):
        self.assertEqual(VIEWER_CSV_HEADERS[-len(VIEWER_DERIVED_FIELDS):], VIEWER_DERIVED_FIELDS)
        self.assertNotIn(CACHE_HEAVY_CHAT_FIELD, CSV_HEADERS)
        self.assertNotIn(CACHE_HEAVY_CHAT_FIELD, self.prices_csv_headers)
        self.assertTrue(all(CACHE_HEAVY_CHAT_FIELD not in record for record in self.records))
        filled = 0
        for row in self.train_csv_rows:
            prices = [
                row["cached_input_price_per_1m_tokens"],
                row["input_price_per_1m_tokens"],
                row["output_price_per_1m_tokens"],
            ]
            value = row[CACHE_HEAVY_CHAT_FIELD]
            key = (row["provider_id"], row["model_id"])
            if row["pricing_unit"] != "1M tokens" or "" in prices:
                self.assertEqual(value, "", key)
                continue
            cached, uncached, output = (Decimal(price) for price in prices)
            expected = cached * Decimal("0.85") + uncached * Decimal("0.10") + output * Decimal("0.05")
            self.assertEqual(Decimal(value), expected.quantize(Decimal("0.000001")), key)
            filled += 1
        self.assertGreater(filled, 50)

    def test_cache_heavy_chat_price_examples(self):
        self.assertEqual(
            cache_heavy_chat_price({
                "pricing_unit": "1M tokens",
                "input_price_per_1m_tokens": 2,
                "cached_input_price_per_1m_tokens": 0.1,
                "output_price_per_1m_tokens": 10,
            }),
            "0.785",
        )
        self.assertEqual(
            cache_heavy_chat_price({
                "pricing_unit": "1M tokens",
                "input_price_per_1m_tokens": 20,
                "cached_input_price_per_1m_tokens": 20,
                "output_price_per_1m_tokens": 20,
            }),
            "20",
        )
        # An unknown cached rate is never read as zero.
        self.assertIsNone(cache_heavy_chat_price({
            "pricing_unit": "1M tokens",
            "input_price_per_1m_tokens": 2,
            "cached_input_price_per_1m_tokens": None,
            "output_price_per_1m_tokens": 10,
        }))
        self.assertIsNone(cache_heavy_chat_price({
            "pricing_unit": None,
            "input_price_per_1m_tokens": 2,
            "cached_input_price_per_1m_tokens": 0.1,
            "output_price_per_1m_tokens": 10,
        }))

    def test_viewer_projection_omits_only_heavy_serialized_fields(self):
        self.assertEqual(self.prices_csv_headers, CSV_HEADERS)
        self.assertEqual(self.train_csv_headers, VIEWER_CSV_HEADERS)
        self.assertEqual(set(CSV_HEADERS) - set(VIEWER_CSV_HEADERS), VIEWER_OMITTED_FIELDS)
        self.assertTrue(VIEWER_OMITTED_FIELDS.isdisjoint(self.train_csv_headers))
        self.assertTrue(VIEWER_OMITTED_FIELDS.issubset(self.prices_csv_headers))
        self.assertIn("pricing_tier_count", self.train_csv_headers)
        self.assertIn("official_source_url", self.train_csv_headers)

    def test_viewer_projection_is_deterministic_and_covers_all_xai_models(self):
        first = artifact_contents(self.payload)["train.csv"]
        second = artifact_contents(self.payload)["train.csv"]
        self.assertEqual(first, second)
        prices_xai = {
            row["model_id"] for row in self.prices_csv_rows if row["provider_id"] == "xai"
        }
        train_xai = {
            row["model_id"] for row in self.train_csv_rows if row["provider_id"] == "xai"
        }
        json_xai = {
            row["model_id"] for row in self.records if row["provider_id"] == "xai"
        }
        self.assertEqual(train_xai, prices_xai)
        self.assertEqual(train_xai, json_xai)
        self.assertEqual(train_xai, {
            "grok-3",
            "grok-4.20-0309-non-reasoning",
            "grok-4.20-0309-reasoning",
            "grok-4.20-multi-agent-0309",
            "grok-4.3",
            "grok-4.5",
            "grok-4.6",
            "grok-4.7",
            "grok-build-0.1",
            "grok-voice-2.0",
            "grok-voice-3.0",
            "grok-voice-transcribe-1.0",
            "grok-voice-transcribe-2.0",
            "tts",
        })

    def test_export_matches_full_public_website_key_set(self):
        actual = {(row["provider_id"], row["model_id"]) for row in self.records}
        self.assertEqual(actual, expected_public_keys(self.projection))
        self.assertEqual(len(actual), len(self.records))
        self.assertEqual(self.metadata["record_count"], len(self.records))
        self.assertEqual(self.metadata["provider_count"], len({row["provider_id"] for row in self.records}))
        self.assertTrue(
            {
                ("moonshot-ai", "kimi-k3"),
                ("moonshot-ai", "kimi-k2.7-code"),
                ("moonshot-ai", "kimi-k2.6"),
            }
            <= actual
        )

    def test_projection_prices_match_and_fallbacks_are_explicit(self):
        projection_by_key = {(row["provider"], row["id"]): row for row in self.projection["models"]}
        fallback_count = 0
        for record in self.records:
            key = (record["provider_id"], record["model_id"])
            projected = projection_by_key[key]
            if projected["inputPrice"] is not None and projected["outputPrice"] is not None:
                self.assertEqual(record["input_price_per_1m_tokens"], projected["inputPrice"], key)
                self.assertEqual(record["cached_input_price_per_1m_tokens"], projected["cachedInputPrice"], key)
                self.assertEqual(record["output_price_per_1m_tokens"], projected["outputPrice"], key)
            elif record["billing_unit"] is not None:
                self.assertIsNone(record["input_price_per_1m_tokens"], key)
                self.assertIsNone(record["cached_input_price_per_1m_tokens"], key)
                self.assertIsNone(record["output_price_per_1m_tokens"], key)
                self.assertIsNone(record["pricing_unit"], key)
                component = next(
                    item
                    for item in projected["pricingComponents"]
                    if item["unit"] == record["billing_unit"]
                    and item["component"] == record["pricing_dimension"]
                )
                self.assertEqual(record["unit_price"], float(component["amount"]), key)
                expected_billing_quantity = {
                    "per_1000_pages": 1000,
                    "per_1m_characters": 1_000_000,
                }.get(component["unit"], 1)
                self.assertEqual(
                    record["billing_quantity"],
                    expected_billing_quantity,
                    key,
                )
            elif (
                projected.get("billingModelInternalId") not in (None, projected["canonicalInternalId"])
                and record["pricing_unit"] == "1M tokens"
                and any(item["unit"] != "per_1m_tokens" for item in record["pricing_components"])
            ):
                # A redirected identity exports its billing target's components (here including cache storage)
                # next to its own legacy fallback token prices.
                target = projected["billingModelInternalId"]
                self.assertTrue(all(item["pricing_id"].startswith(f"price:{target}:") for item in record["pricing_components"]), key)
                fallback_count += 1
                self.assertIn("legacy fallback", record["notes"], key)
                self.assertNotIn("excluded_default_candidate", projected["blockedFromDefaultReasons"], key)
            elif projected["canonicalInternalId"] == "cohere/aya-expanse-32b":
                self.assertIs(projected["defaultSafe"], False)
                self.assertEqual(projected["blockedFromDefaultReasons"], ["binding_unresolved"])
                self.assertIn("API identity has not been verified", record["notes"])
                self.assertEqual(record["binding_status"], "unresolved")
                self.assertEqual(record["access_status"], "public")
                self.assertEqual(record["input_price_per_1m_tokens"], 0.5)
                self.assertIsNone(record["cached_input_price_per_1m_tokens"])
                self.assertEqual(record["output_price_per_1m_tokens"], 1.5)
                self.assertCountEqual([(c["component"], c["amount"], c["calculation_default"])
                                       for c in record["pricing_components"]],
                                      [("input", "0.5", False), ("output", "1.5", False)])
            elif projected["canonicalInternalId"] == "openai/chatgpt-chat-latest":
                self.assertFalse(projected["defaultSafe"])
                self.assertIn("binding_unresolved", projected["blockedFromDefaultReasons"])
                self.assertIn("API identity has not been verified", record["notes"])
                self.assertEqual(len(record["pricing_components"]), 3)
            elif any(
                item.get("condition", {}).get("usage_tier") is not None
                for item in record["pricing_components"]
            ):
                self.assertIsNone(record["unit_price"], key)
                self.assertIsNone(record["pricing_unit"], key)
                self.assertGreater(len(record["pricing_components"]), 1, key)
            elif record["pricing_components"] and any(
                item["unit"] != "per_1m_tokens" for item in record["pricing_components"]
            ):
                self.assertIsNone(record["unit_price"], key)
                self.assertIsNone(record["pricing_unit"], key)
            elif (
                record["pricing_components"]
                and record["pricing_unit"] == "1M tokens"
                and record["input_price_per_1m_tokens"] is None
                and record["output_price_per_1m_tokens"] is None
            ):
                self.assertIsNone(record["input_price_per_1m_tokens"], key)
                self.assertIsNone(record["output_price_per_1m_tokens"], key)
                self.assertTrue(all(item["unit"] == "per_1m_tokens" for item in record["pricing_components"]), key)
                self.assertTrue(projected["blockedFromDefaultReasons"], key)
            else:
                fallback_count += 1
                self.assertIn("legacy fallback", record["notes"], key)
                self.assertNotIn("excluded_default_candidate", projected["blockedFromDefaultReasons"], key)
        self.assertEqual(fallback_count, 16)
        fallback_by_id = {
            record["model_id"]: record
            for record in self.records if "legacy fallback" in (record.get("notes") or "")
        }
        self.assertEqual(set(fallback_by_id), {
            "grok-build-0.1",
            "claude-opus-4.1", "claude-sonnet-4", "deepseek-v4-flash", "gpt-4.1",
            "gpt-4.1-mini", "gpt-4.1-nano", "grok-3", "gpt-5.3-codex", "gpt-5.4-nano",
            "gemini-3.5-flash", "gemini-3.7-flash", "kimi-k2.6", "kimi-k2.7-code",
            "gemini-2.5-flash", "gemini-2.5-pro",
        })
        self.assertEqual(fallback_by_id["deepseek-v4-flash"]["status"], "retired")

    def test_all_record_provenance_matches_projection_semantics(self):
        projection_by_key = {
            (row["provider"], row["id"]): row
            for row in self.projection["models"]
        }
        non_verified = []
        for record in self.records:
            key = (record["provider_id"], record["model_id"])
            projected = projection_by_key[key]
            self.assertEqual(record["official_source_url"], projected["officialSourceUrl"], key)
            self.assertEqual(record["verification_status"], projected["verificationStatus"], key)
            self.assertEqual(record["last_verified_at"], date_only(projected.get("verifiedAt")), key)
            self.assertEqual(record["checked_at"], date_only(projected.get("checkedAt")), key)
            if projected.get("verifiedAt") is None:
                non_verified.append(record)
                self.assertIsNone(record["last_verified_at"], key)
                self.assertIsNotNone(record["checked_at"], key)
        self.assertEqual(len(non_verified), sum(
            row["publicExposure"] == "public" and row.get("verifiedAt") is None
            for row in self.projection["models"]
        ))
        non_verified_ids = {record["model_id"] for record in non_verified}
        # Retired DeepSeek identities billed through deepseek-flash inherit its record-level
        # verification, like grok-3 below.
        for model_id in ("deepseek-v4-flash", "deepseek-v4-flash-vision-exp"):
            projected = projection_by_key[("deepseek", model_id)]
            self.assertEqual(
                projected.get("verifiedAt"),
                next(
                    record["verifiedAt"]
                    for record in projected["priceRecords"]
                    if record["pricingId"] == projected["redirectedBilling"]["currentBillingPriceRecordId"]
                ),
            )
            self.assertNotIn(model_id, non_verified_ids)
        grok3_projection = projection_by_key[("xai", "grok-3")]
        self.assertIsNotNone(grok3_projection.get("verifiedAt"))
        self.assertNotIn("grok-3", non_verified_ids)
        self.assertEqual(
            {record["verification_status"] for record in non_verified},
            {"review_required", "partially_verified"},
        )

    def test_grok_4_3_tiers_match_public_website_projection(self):
        projected = next(row for row in self.projection["models"] if row["id"] == "grok-4.3")
        record = next(row for row in self.records if row["model_id"] == "grok-4.3")
        self.assertEqual(record["pricing_tier_count"], len(projected["pricingTiers"]))
        self.assertEqual(
            {tier["pricing_id"] for tier in record["pricing_tiers"]},
            {tier["pricingId"] for tier in projected["pricingTiers"]},
        )
        with (HF_DIR / "prices.csv").open(encoding="utf-8", newline="") as handle:
            csv_record = next(row for row in csv.DictReader(handle) if row["model_id"] == "grok-4.3")
        self.assertEqual(int(csv_record["pricing_tier_count"]), record["pricing_tier_count"])
        self.assertEqual(csv_record["verification_status"], record["verification_status"])
        self.assertEqual(csv_record["checked_at"], record["checked_at"])
        self.assertEqual(json.loads(csv_record["pricing_tiers_json"]), record["pricing_tiers"])

    def test_all_components_match_projection_and_csv_contract(self):
        projection_by_key = {(row["provider"], row["id"]): row for row in self.projection["models"]}
        component_count = 0
        cache_write_count = 0
        twelve_hour_writes = []
        with (HF_DIR / "prices.csv").open(encoding="utf-8", newline="") as handle:
            csv_rows = {(row["provider_id"], row["model_id"]): row for row in csv.DictReader(handle)}
            headers = list(next(iter(csv_rows.values())).keys())
        legacy_headers = [
            "provider_id", "provider", "model_id", "model", "input_price_per_1m_tokens",
            "cached_input_price_per_1m_tokens", "output_price_per_1m_tokens", "currency",
            "pricing_unit", "status", "released_at", "availability", "official_source_url", "verification_status",
            "last_verified_at", "checked_at", "effective_from", "effective_until", "notes",
            "pricing_tier_count", "pricing_tiers_json",
        ]
        self.assertEqual(headers[:-13], legacy_headers)
        self.assertEqual(
            headers[-13:-5],
            ["time_pricing_json", "pricing_components_json", "conditional_usage_allowances_json", "model_selection_json", "unit_price", "billing_unit", "billing_quantity", "pricing_dimension"],
        )
        for record in self.records:
            key = (record["provider_id"], record["model_id"])
            expected = public_pricing_components(projection_by_key[key])
            self.assertEqual(record["pricing_components"], expected, key)
            self.assertEqual(json.loads(csv_rows[key]["pricing_components_json"]), expected, key)
            component_count += len(expected)
            cache_write_count += sum(item["component"].startswith("cache_write") and item["component"] != "cache_write_12h" for item in expected)
            twelve_hour_writes.extend(item for item in expected if item["component"] == "cache_write_12h")
            for component in expected:
                self.assertIsInstance(component["amount"], str, key)
                self.assertEqual(len(component["source_refs"]), len(component["source_urls"]), key)
                self.assertTrue(all(url.startswith("https://") for url in component["source_urls"]), key)
        self.assertGreater(component_count, 0)
        expected_new_writes = {
            "claude-opus-4.8": ("10", "6.25"),
            "claude-sonnet-4.6": ("6", "3.75"),
            "claude-haiku-4.5": ("2", "1.25"),
        }
        claude_56_writes = {"claude-opus-5-6": ("8", "5"), "claude-sonnet-5-6": ("4", "2.5")}
        for model_id, (one_hour, five_minutes) in {**expected_new_writes, **claude_56_writes}.items():
            record = next(row for row in self.records if row["model_id"] == model_id)
            writes = [item for item in record["pricing_components"] if item["component"].startswith("cache_write")]
            self.assertEqual({item["component"]: item["amount"] for item in writes}, {
                "cache_write_5m": five_minutes, "cache_write_1h": one_hour,
            })
            self.assertEqual(len(writes), 2, model_id)
            self.assertTrue(all(item["unit"] == "per_1m_tokens" for item in writes))
        phase_b_cache_write_count = 0
        for model_id in ("gpt-6-sol", "gpt-6-luna", "gpt-6.1-sol", "gpt-6.1-terra"):
            processing_modes = ("standard", "batch", "flex", "fast", "ultrafast") if model_id == "gpt-6.1-sol" else ("standard", "batch", "flex", "fast")
            expected_phase_b_openai_writes = {
                (processing_mode, context_class)
                for processing_mode in processing_modes
                for context_class in ("short", "long")
            }
            record = next(row for row in self.records if row["model_id"] == model_id)
            writes = [
                item
                for item in record["pricing_components"]
                if item["component"].startswith("cache_write") and item["component"] != "cache_write_12h"
            ]
            self.assertEqual(
                {
                    (
                        item["condition"]["processing_mode"],
                        item["condition"]["context_class"],
                    )
                    for item in writes
                },
                expected_phase_b_openai_writes,
                model_id,
            )
            self.assertEqual(len(writes), len(expected_phase_b_openai_writes), model_id)
            self.assertEqual(len({item["charge_id"] for item in writes}), len(expected_phase_b_openai_writes), model_id)
            phase_b_cache_write_count += len(writes)
        opus_record = next(
            row for row in self.records if row["model_id"] == "claude-opus-5-5"
        )
        opus_writes = [
            item
            for item in opus_record["pricing_components"]
            if item["component"].startswith("cache_write")
        ]
        self.assertEqual(
            {item["component"]: item["amount"] for item in opus_writes},
            {"cache_write_5m": "5", "cache_write_1h": "8"},
        )
        self.assertEqual(len(opus_writes), 2)
        self.assertTrue(
            all(
                item["condition"]["processing_mode"] == "standard"
                and item["condition"]["context_class"] == "short"
                for item in opus_writes
            )
        )
        phase_b_cache_write_count += len(opus_writes)
        self.assertEqual(phase_b_cache_write_count, 36)
        kimi_record = next(row for row in self.records if row["model_id"] == "kimi-k3")
        kimi_writes = [
            item
            for item in kimi_record["pricing_components"]
            if item["component"].startswith("cache_write")
            and item["condition"]["processing_mode"] == "standard"
        ]
        self.assertEqual(
            {item["component"]: item["amount"] for item in kimi_writes},
            {"cache_write_5m": "3", "cache_write_1h": "6"},
        )
        self.assertEqual(len(kimi_writes), 2)
        # K3-series batch jobs also bill cache writes (Batch pricing table, captured 2026-11-04).
        kimi_batch_expected = {
            "kimi-k3": {"cache_write_5m": "1.8", "cache_write_1h": "3.6"},
            "kimi-k3.1-pro": {"cache_write_5m": "1.2", "cache_write_1h": "2.4"},
        }
        kimi_batch_writes = []
        for model_id, expected in kimi_batch_expected.items():
            record = next(row for row in self.records if row["model_id"] == model_id)
            batch_writes = [
                item
                for item in record["pricing_components"]
                if item["component"].startswith("cache_write")
                and item["condition"]["processing_mode"] == "batch"
            ]
            self.assertEqual({item["component"]: item["amount"] for item in batch_writes}, expected, model_id)
            kimi_batch_writes.extend(batch_writes)
        kimi_k31_expected = {
            "kimi-k3.2-flash": {"cache_write_5m": "0.3", "cache_write_1h": "0.6"},
            "kimi-k3.1-pro": {"cache_write_5m": "2", "cache_write_1h": "4"},
            "kimi-k3.1-pro-highspeed": {"cache_write_5m": "4", "cache_write_1h": "8"},
        }
        for model_id, expected in kimi_k31_expected.items():
            record = next(row for row in self.records if row["model_id"] == model_id)
            writes = [
                item
                for item in record["pricing_components"]
                if item["component"].startswith("cache_write")
                and item["condition"]["processing_mode"] == "standard"
            ]
            self.assertEqual({item["component"]: item["amount"] for item in writes}, expected)
            self.assertEqual(len(writes), 2)
            kimi_writes.extend(writes)
        sonnet_55_record = next(
            row for row in self.records if row["model_id"] == "claude-sonnet-5-5"
        )
        sonnet_55_writes = [
            item
            for item in sonnet_55_record["pricing_components"]
            if item["component"].startswith("cache_write")
        ]
        self.assertEqual(
            {item["component"]: item["amount"] for item in sonnet_55_writes},
            {"cache_write_5m": "2.5", "cache_write_1h": "4"},
        )
        self.assertEqual(len(sonnet_55_writes), 2)
        astra = next(row for row in self.records if row["model_id"] == "gpt-6-astra")
        ultrafast_writes = [item for item in astra["pricing_components"]
                           if item["component"] == "cache_write"
                           and item["condition"]["processing_mode"] == "ultrafast"]
        self.assertEqual({item["condition"]["context_class"]: item["amount"] for item in ultrafast_writes},
                         {"short": "75", "long": "150"})
        rosalind = next(row for row in self.records if row["model_id"] == "gpt-6-rosalind")
        rosalind_writes = [item for item in rosalind["pricing_components"]
                           if item["component"] == "cache_write"]
        self.assertEqual({item["condition"]["context_class"]: item["amount"] for item in rosalind_writes},
                         {"short": "12.5", "long": "25"})
        cyber_writes = [item for row in self.records if row["model_id"] in ("gpt-6-cyber", "gpt-5.6-cyber")
                        for item in row["pricing_components"] if item["component"] == "cache_write"]
        self.assertEqual(sorted(item["amount"] for item in cyber_writes), ["15.625", "25"])
        # GPT-6.2 Astra and Sol (released 2026-11-17): ten price records each, one 30-minute write per record.
        gpt_62_writes = [item for row in self.records if row["model_id"] in ("gpt-6.2-astra", "gpt-6.2-sol")
                         for item in row["pricing_components"] if item["component"] == "cache_write"]
        self.assertEqual(len(gpt_62_writes), 20)
        astra_63 = next(row for row in self.records if row["model_id"] == "gpt-6.3-astra")
        astra_63_writes = [
            item for item in astra_63["pricing_components"] if item["component"] == "cache_write"
        ]
        self.assertEqual(len(astra_63_writes), 6)
        self.assertEqual(
            {(item["condition"]["processing_mode"], item["condition"]["context_class"]): item["amount"]
             for item in astra_63_writes},
            {("standard", "short"): "10", ("standard", "long"): "20",
             ("batch", "short"): "5", ("batch", "long"): "10",
             ("fast", "short"): "20", ("fast", "long"): "40"},
        )
        astra_63_12h = [
            item for item in astra_63["pricing_components"] if item["component"] == "cache_write_12h"
        ]
        self.assertEqual(len(astra_63_12h), 6)
        # Qwen4 Max and Qwen4-35B-A3B bill explicit cache creation at 5-minute and 1-hour TTLs.
        qwen4_writes = [item for row in self.records if row["model_id"] == "qwen4-max"
                        for item in row["pricing_components"] if item["component"].startswith("cache_write")]
        self.assertEqual({item["component"]: item["amount"] for item in qwen4_writes},
                         {"cache_write_5m": "1.875", "cache_write_1h": "3"})
        qwen4_35b_writes = [item for row in self.records if row["model_id"] == "qwen4-35b-a3b"
                            for item in row["pricing_components"] if item["component"].startswith("cache_write")]
        self.assertEqual({item["component"]: item["amount"] for item in qwen4_35b_writes},
                         {"cache_write_5m": "0.075", "cache_write_1h": "0.12"})
        # Match the scheduled Gemini matrix only when the canonical source includes it.
        # Retired gemini-4-argon inherits gemini-4-carbon's scheduled matrix via redirectedBilling.
        ids = {"gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen"}
        canonical = json.loads((Path(__file__).resolve().parents[1] / "data/canonical/models.json").read_text(encoding="utf-8"))
        argon_retired = any(m["model_id"] == "gemini-4-argon" and m["status"] == "retired" for m in canonical)
        if argon_retired:
            ids.add("gemini-4-argon")
        gemini_writes = [(row["model_id"], item) for row in self.records if row["model_id"] in ids
                         for item in row["pricing_components"] if item["component"].startswith("cache_write")]
        scheduled = any(r["pricing_status"] == "future" for m in canonical if m["model_id"] in ids
                        for r in m["price_records"])
        gemini_bases = [("gemini-4-neon", Decimal("3")), ("gemini-4-carbon", Decimal("4")), ("gemini-4-hydrogen", Decimal("1.5"))]
        if argon_retired:
            gemini_bases.append(("gemini-4-argon", Decimal("4")))
        expected = {(mid, mode): base * factor for mid, base in gemini_bases
                    for mode, factor in [("standard", Decimal("1.25")), ("flex", Decimal("0.625")), ("priority", Decimal("2.25"))]}
        self.assertEqual(len(gemini_writes), len(expected) if scheduled else 0)
        self.assertEqual({(mid, item["condition"]["processing_mode"]): Decimal(item["amount"])
                          for mid, item in gemini_writes}, expected if scheduled else {})
        for _, item in gemini_writes:
            self.assertEqual(item["condition"]["effective_from"], "2027-01-12")
            self.assertFalse(item["calculation_default"])
        self.assertEqual(
            cache_write_count - phase_b_cache_write_count,
            45 + 4 + 4 + len(expected_new_writes) + 2 * len(claude_56_writes) + len(kimi_writes) + len(kimi_batch_writes) + len(sonnet_55_writes) + len(ultrafast_writes) + len(rosalind_writes) + len(cyber_writes) + len(gpt_62_writes) + len(astra_63_writes) + len(qwen4_writes) + len(qwen4_35b_writes) + len(gemini_writes),
        )
        self.assertEqual(
            cache_write_count,
            45 + 4 + 4 + len(expected_new_writes) + 2 * len(claude_56_writes) + len(kimi_writes) + len(kimi_batch_writes) + len(sonnet_55_writes) + phase_b_cache_write_count + len(ultrafast_writes) + len(rosalind_writes) + len(cyber_writes) + len(gpt_62_writes) + len(astra_63_writes) + len(qwen4_writes) + len(qwen4_35b_writes) + len(gemini_writes),
        )
        # OpenAI 12-hour cache writes: every price record of the eight GPT-5.6+ models, at 2.5x input,
        # plus GPT-6 Rosalind's two Standard records and one Standard record each for GPT-6-Cyber and GPT-5.6 Cyber,
        # plus every price record (10 each) of GPT-6.2 Astra and GPT-6.2 Sol.
        self.assertEqual(len(twelve_hour_writes), 92 + len(astra_63_12h))
        self.assertEqual(len({item["charge_id"] for item in twelve_hour_writes}), 92 + len(astra_63_12h))
        self.assertTrue(all(item["charge_id"].startswith("price:openai/gpt-") for item in twelve_hour_writes))
        self.assertTrue(any(not record["pricing_components"] for record in self.records))

    def test_twelve_cache_pricing_targets_have_component_contract(self):
        target_ids = {
            "gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna", "claude-fable-5", "claude-fable-5-1", "claude-mythos-5-1",
            "claude-haiku-4.5", "claude-opus-4.8", "claude-opus-5",
            "claude-sonnet-4.6", "claude-sonnet-5", "claude-sonnet-5-5",
        }
        by_id = {record["model_id"]: record for record in self.records}
        self.assertEqual(target_ids - set(by_id), set())
        for model_id in target_ids:
            self.assertTrue(any(item["component"].startswith("cache_write") for item in by_id[model_id]["pricing_components"]), model_id)

    def test_parse_v5_uses_page_billing_without_token_prices(self):
        record = next(
            row
            for row in self.records
            if row["provider_id"] == "cohere" and row["model_id"] == "parse-v5.0"
        )
        self.assertIsNone(record["input_price_per_1m_tokens"])
        self.assertIsNone(record["cached_input_price_per_1m_tokens"])
        self.assertIsNone(record["output_price_per_1m_tokens"])
        self.assertIsNone(record["pricing_unit"])
        self.assertEqual(record["unit_price"], 1.5)
        self.assertEqual(record["billing_unit"], "per_1000_pages")
        self.assertEqual(record["billing_quantity"], 1000)
        self.assertEqual(record["pricing_dimension"], "document_page")
        self.assertEqual(len(record["pricing_components"]), 1)
        component = record["pricing_components"][0]
        self.assertEqual(component["component"], "document_page")
        self.assertEqual(component["unit"], "per_1000_pages")
        self.assertEqual(component["amount"], "1.5")

    def test_removing_additive_component_fields_preserves_legacy_record_contract(self):
        legacy_fields = (
            "provider_id",
            "provider",
            "model_id",
            "model",
            "input_price_per_1m_tokens",
            "cached_input_price_per_1m_tokens",
            "output_price_per_1m_tokens",
            "currency",
            "pricing_unit",
            "status",
            "availability",
            "official_source_url",
            "verification_status",
            "last_verified_at",
            "checked_at",
            "effective_from",
            "effective_until",
            "notes",
            "pricing_tier_count",
            "pricing_tiers",
            "time_pricing",
        )
        identities = set()
        for record in self.records:
            baseline = dict(record)
            for field in (
                "access_status", "access_checked_at", "access_evidence", "binding_status", "binding_evidence",
                "released_at",
                "pricing_components",
                "conditional_usage_allowances",
                "model_selection",
                "unit_price",
                "billing_unit",
                "billing_quantity",
                "pricing_dimension",
            ):
                baseline.pop(field, None)
            self.assertEqual(tuple(baseline), legacy_fields)
            identity = (baseline["provider_id"], baseline["model_id"])
            self.assertNotIn(identity, identities)
            identities.add(identity)
        self.assertEqual(len(identities), len(self.records))

    def test_timestamps_preserve_verification_semantics(self):
        pricing_meta = json.loads(META_PATH.read_text(encoding="utf-8"))
        self.assertLessEqual(parse_date(self.metadata["generated_at"]), parse_date(pricing_meta["generated_at"]))
        self.assertEqual(self.metadata["last_updated"], pricing_meta["last_verified_at"])
        generated_at = datetime.fromisoformat(self.metadata["generated_at"].replace("Z", "+00:00"))
        verified = [
            parse_date(row["last_verified_at"])
            for row in self.records
            if row["last_verified_at"]
        ]
        self.assertGreaterEqual(generated_at, max(verified))
        self.assertLessEqual(generated_at, datetime.now(timezone.utc))
        self.assertTrue(all(value <= datetime.now(timezone.utc) for value in verified))
        checked = [parse_date(row["checked_at"]) for row in self.records if row["checked_at"]]
        self.assertGreaterEqual(generated_at, max(checked))

    def test_timestamp_only_regeneration_preserves_existing_generated_at(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            current = json.loads(json.dumps(self.payload))
            (output_dir / "prices.json").write_text(json.dumps(current), encoding="utf-8")
            candidate = json.loads(json.dumps(current))
            candidate["metadata"]["generated_at"] = "2026-08-11T00:00:00Z"
            preserve_existing_generated_at_for_timestamp_only_change(candidate, output_dir)
            self.assertEqual(candidate["metadata"]["generated_at"], current["metadata"]["generated_at"])

            candidate["records"][0]["notes"] += " changed"
            candidate["metadata"]["generated_at"] = "2026-08-11T00:00:00Z"
            preserve_existing_generated_at_for_timestamp_only_change(candidate, output_dir)
            self.assertEqual(candidate["metadata"]["generated_at"], "2026-08-11T00:00:00Z")

    def test_prices_are_finite_non_negative_or_null(self):
        for row in self.records:
            for field in (
                "input_price_per_1m_tokens",
                "cached_input_price_per_1m_tokens",
                "output_price_per_1m_tokens",
            ):
                value = row[field]
                if value is not None:
                    self.assertIsInstance(value, (int, float), (row["provider_id"], row["model_id"], field))
                    self.assertGreaterEqual(value, 0, (row["provider_id"], row["model_id"], field))

    def test_dataset_card_uses_clean_dataset_references_and_fixed_citation(self):
        card = (HF_DIR / "README.md").read_text(encoding="utf-8")
        urls = set(re.findall(r"https://aicostbudget\.com/[^\s)]+", card))
        tracked = "?utm_source=huggingface&utm_medium=referral&utm_campaign=pricing_dataset&utm_content="
        self.assertEqual(urls, {
            "https://aicostbudget.com/en/datasets/ai-api-pricing",
            "https://aicostbudget.com/en/api",
            "https://aicostbudget.com/en/docs/ai-api-pricing-mcp",
            "https://aicostbudget.com/en/research",
            "https://aicostbudget.com/en/research/ai-api-pricing-index-december-2026",
            "https://aicostbudget.com/api/datasets/ai-api-pricing.json",
            "https://aicostbudget.com/api/datasets/ai-api-pricing.csv",
            f"https://aicostbudget.com/en/llm-price-alerts{tracked}card_intro",
            f"https://aicostbudget.com/en/ai-cost-decision-report{tracked}card_intro",
            f"https://aicostbudget.com/en/ai-cost-decision-report{tracked}card_workload",
            f"https://aicostbudget.com/en/model-switch-cost-calculator{tracked}card_intro",
            f"https://aicostbudget.com/en/model-switch-cost-calculator{tracked}card_workload",
            f"https://aicostbudget.com/en/cheapest-llm-api{tracked}card_intro",
        })
        self.assertNotIn("/en/ai-api-cost-calculator", card)
        self.assertNotIn("/en/model-pricing-comparison", card)
        self.assertNotIn("/en/model-price-monitor", card)
        self.assertIn("not a separately curated subset", card)
        self.assertEqual(card.count("## Citation"), 1)
        self.assertIn("@misc{aicostbudget_2026_12", card)
        self.assertIn("10.5281/zenodo.25867676", card)
        self.assertIn("10.5281/zenodo.23087249", card)
        self.assertIn("@misc{aicostbudget_2026_v110", card)
        self.assertIn("10.5281/zenodo.23087250", card)
        self.assertIn("fixed v1.1.0 release", card.lower())
        self.assertIn("blob/main/LICENSE)", card)
        self.assertIn("blob/main/CITATION.cff", card)
        self.assertIn("tree/main/examples/github-actions", card)
        self.assertIn("https://creativecommons.org/licenses/by/4.0/", card)
        validate_dataset_card_urls(card)

    def test_dataset_card_attribution_is_optional_but_complete_when_present(self):
        card = (HF_DIR / "README.md").read_text(encoding="utf-8")
        validate_dataset_card_urls(card)

        complete = card + "\nhttps://aicostbudget.com/en/example?utm_source=huggingface&utm_medium=referral&utm_campaign=pricing_dataset\n"
        validate_dataset_card_urls(complete)

        partial = card + "\nhttps://aicostbudget.com/en/example?utm_source=huggingface\n"
        with self.assertRaisesRegex(ValueError, "attribution URL missing utm_medium=referral"):
            validate_dataset_card_urls(partial)

        legacy = card + "\nhttps://aicostbudget.com/en/example?utm_source=huggingface&utm_medium=dataset&utm_campaign=pricing_dataset\n"
        with self.assertRaisesRegex(ValueError, "legacy utm_medium=dataset"):
            validate_dataset_card_urls(legacy)

        tracked_canonical = card + "\nhttps://aicostbudget.com/en/datasets/ai-api-pricing?utm_source=huggingface&utm_medium=referral&utm_campaign=pricing_dataset\n"
        with self.assertRaisesRegex(ValueError, "reference URL must be clean"):
            validate_dataset_card_urls(tracked_canonical)

        tracked_doi = card + "\nhttps://doi.org/10.5281/zenodo.23087250?utm_source=huggingface&utm_medium=referral&utm_campaign=pricing_dataset\n"
        with self.assertRaisesRegex(ValueError, "reference URL must be clean"):
            validate_dataset_card_urls(tracked_doi)

    def test_distribution_docs_expose_canonical_citation_and_format_semantics(self):
        readme = (HF_DIR.parent / "README.md").read_text(encoding="utf-8")
        card = (HF_DIR / "README.md").read_text(encoding="utf-8")

        self.assertLess(readme.index("## Get the data"), readme.index("## Interactive Tools"))
        access = readme.split("## Get the data", 1)[1].split("\n## ", 1)[0]
        self.assertIn("https://aicostbudget.com/en/datasets/ai-api-pricing", access)
        self.assertIn("api/v1/prices.json", access)
        self.assertIn("api/v1/prices.csv", access)
        self.assertIn("https://huggingface.co/datasets/aicostbudget-ai/ai-api-pricing", access)
        self.assertIn("[model schema](schema/model.schema.json)", access)
        self.assertIn("[pricing contract](docs/pricing-contract.md)", access)
        self.assertIn("## Cite this dataset", readme)
        citation = readme.split("## Cite this dataset", 1)[1].split("\n## ", 1)[0]
        self.assertIn("v1.1.0", citation)
        self.assertIn("https://doi.org/10.5281/zenodo.23087250", citation)
        self.assertIn("https://github.com/aicostbudget/ai-api-pricing-data/releases/tag/v1.1.0", citation)
        self.assertIn("https://aicostbudget.com/en/datasets/ai-api-pricing", citation)
        self.assertIn("fixed release", citation.lower())
        self.assertIn("not the latest", citation.lower())
        self.assertIn("live dataset", citation.lower())
        self.assertIn("access date", citation.lower())

        self.assertIn("[Live dataset and documentation](https://aicostbudget.com/en/datasets/ai-api-pricing)", card)
        self.assertIn("auto-converted Parquet from `train.csv`", card)
        self.assertIn("Viewer and search indexing can lag", card)
        self.assertIn("They are not an independent pricing source", card)
        self.assertIn("model schema", card)
        self.assertIn("pricing contract", card)
        self.assertIn("Canonical live dataset: https://aicostbudget.com/en/datasets/ai-api-pricing", card)
        self.assertIn("[Source repository](https://github.com/aicostbudget/ai-api-pricing-data)", card)
        self.assertIn("GitHub Release: https://github.com/aicostbudget/ai-api-pricing-data/releases/tag/v1.1.0", card)
        self.assertIn("DOI: https://doi.org/10.5281/zenodo.23087250", card)
        self.assertIn("access date", card)
        self.assertIn("each row's `last_verified_at`", card)

    def test_non_legacy_component_record_prefers_selected_price_effective_window(self):
        carbon = next(
            row
            for row in self.projection["models"]
            if row["provider"] == "google-gemini" and row["id"] == "gemini-4-carbon"
        )
        redirected_row = {
            **carbon,
            "id": "gemini-4-argon-redirect-test",
            "canonicalInternalId": "google-gemini/gemini-4-argon-redirect-test",
            "identityType": "historical_reference",
            "lifecycleStatus": "retired",
            "status": "retired",
            "routingBehavior": "retired_redirect",
            "redirectTargetInternalId": "google-gemini/gemini-4-carbon",
            "billingModelInternalId": "google-gemini/gemini-4-carbon",
            "pricingSourceType": "redirected_verified_billing",
            "inputPrice": None,
            "cachedInputPrice": None,
            "outputPrice": None,
        }
        redirected_records = build_public_records({"models": [redirected_row]}, [])
        self.assertEqual(len(redirected_records), 1)
        self.assertEqual(redirected_records[0]["effective_from"], "2026-12-01")
        self.assertEqual(redirected_records[0]["effective_until"], "2027-01-11")

        parse_v5 = next(
            row
            for row in self.projection["models"]
            if row["provider"] == "cohere" and row["id"] == "parse-v5.0"
        )
        fallback_row = {
            **parse_v5,
            "selectedPriceEffectiveFrom": None,
            "selectedPriceEffectiveUntil": None,
        }
        fallback_records = build_public_records({"models": [fallback_row]}, [])
        self.assertEqual(len(fallback_records), 1)
        self.assertEqual(fallback_records[0]["effective_from"], "2026-08-27")
        self.assertIsNone(fallback_records[0]["effective_until"])


if __name__ == "__main__":
    unittest.main()
