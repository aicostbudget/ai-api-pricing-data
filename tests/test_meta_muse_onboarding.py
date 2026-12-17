import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CANONICAL_MODELS = ROOT / "data" / "canonical" / "models.json"
CANONICAL_PROVIDERS = ROOT / "data" / "canonical" / "providers.json"
PROJECTION = ROOT / "data" / "pricing-v2-preview" / "generated" / "model-pricing.v2.json"
HF_EXPORT = ROOT / "huggingface" / "prices.json"
PROVIDER = "meta"

# Standard-mode Model API prices, USD per 1M tokens: (input, cached_input, output).
EXPECTED = {
    "muse-wonder-1.0": ("4", "0.2", "20"),
    "muse-spark-1.3": ("1.25", "0.15", "4.25"),
}
# Muse Image is billed per generated image, not per token.
IMAGE_MODELS = ("muse-image-1.0", "muse-image-2.0")
# Non-token public models: (unit, amount) of their single Standard charge.
NON_TOKEN = {
    "muse-voice-transcribe-1.0": ("session_duration", "audio", "per_hour", "0.18"),
    "sam-3.1": ("input", "image", "per_image", "0.0025"),
}
VIDEO_MODEL = "muse-video-2.0"


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class MetaMuseOnboardingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.providers = {row["provider_id"]: row for row in read_json(CANONICAL_PROVIDERS)}
        cls.canonical = {
            (row["provider_id"], row["model_id"]): row for row in read_json(CANONICAL_MODELS)
        }
        cls.projection = {
            (row["provider"], row["id"]): row for row in read_json(PROJECTION)["models"]
        }
        cls.hf_records = {
            (row["provider_id"], row["model_id"]) for row in read_json(HF_EXPORT)["records"]
        }

    def test_provider_and_models_exist(self):
        provider = self.providers[PROVIDER]
        self.assertEqual(provider["display_name"], "Meta")
        self.assertTrue(provider["pricing_url"].startswith("https://dev.meta.ai/"))
        self.assertEqual(
            {model_id for provider_id, model_id in self.canonical if provider_id == PROVIDER},
            set(EXPECTED) | set(IMAGE_MODELS) | {VIDEO_MODEL, "muse-ember-1.0", "muse-ember-1.1"} | set(NON_TOKEN),
        )

    def test_ember_11_cutover_is_exact_and_flat(self):
        from scripts.pricing_contract import select_price_record

        records = [
            record for record in read_json(PROJECTION.parent.parent / "prices.json")
            if record["modelInternalId"] == "meta/muse-ember-1.1"
        ]
        promo = next(record for record in records if record["pricingStatus"] == "historical")
        self.assertEqual(promo["effectiveFrom"], "2026-12-08")
        self.assertEqual(promo["effectiveUntil"], "2026-12-16T07:59:00Z")
        self.assertEqual(
            {charge["component"]: charge["amount"] for charge in promo["charges"]},
            {"input": "0", "cached_input": "0", "output": "0"},
        )
        for instant, expected in (
            ("2026-12-16T07:59:00Z", ("0.07", "0.002", "0.35")),
            ("2026-12-16T07:59:01Z", ("0.07", "0.002", "0.35")),
        ):
            with self.subTest(instant=instant):
                record = select_price_record(records, processing_mode="standard", prompt_tokens=200001, at=instant)
                charges = {charge["component"]: charge["amount"] for charge in record["charges"]}
                self.assertEqual(charges, dict(zip(("input", "cached_input", "output"), expected)))
        self.assertIn((PROVIDER, "muse-ember-1.1"), self.hf_records)

    def test_voice_transcribe_and_sam_are_public_non_token_prices(self):
        for model_id, expected in NON_TOKEN.items():
            [record] = self.canonical[(PROVIDER, model_id)]["price_records"]
            [charge] = record["charges"]
            self.assertEqual((charge["component"], charge["modality"], charge["unit"], charge["amount"]), expected, model_id)
            self.assertIn((PROVIDER, model_id), self.hf_records)
        # No per-frame unit exists, so SAM's video rate lives in the billing note.
        self.assertIn("$0.20 per 1,000 frames", self.canonical[(PROVIDER, "sam-3.1")]["price_records"][0]["billing_note"])

    def test_muse_image_is_a_flat_per_image_price(self):
        for model_id in IMAGE_MODELS:
            model = self.canonical[(PROVIDER, model_id)]
            self.assertNotIn("price_records", model)
            [component] = model["pricing_components"]
            self.assertEqual((component["component"], component["unit"], component["amount"]), ("output", "per_image", 0.01), model_id)
            self.assertEqual(component["configuration"], {"size": "any"}, model_id)
            # Structured per-image pricing stays out of the public token dataset, like the other image models.
            self.assertNotIn((PROVIDER, model_id), self.hf_records)

    def test_muse_video_2_is_per_second_video_pricing(self):
        model = self.canonical[(PROVIDER, VIDEO_MODEL)]
        self.assertEqual(model["model_category"], "video_generation")
        [record] = model["price_records"]
        charges = {(c["component"], c["modality"], c["unit"], c["amount"]) for c in record["charges"]}
        self.assertEqual(
            charges,
            {
                ("output", "video", "per_second", "0.08"),
                ("input", "video", "per_second", "0.08"),
            },
        )
        self.assertIn((PROVIDER, VIDEO_MODEL), self.hf_records)

    def test_standard_mode_prices_only(self):
        for model_id, values in EXPECTED.items():
            model = self.canonical[(PROVIDER, model_id)]
            self.assertEqual(model["context_window_tokens"], 1048576)
            self.assertEqual(len(model["price_records"]), 1, model_id)
            record = model["price_records"][0]
            self.assertEqual(record["processing_mode"], "standard")
            charges = {c["component"]: c["amount"] for c in record["charges"]}
            self.assertEqual((charges["input"], charges["cached_input"], charges["output"]), values, model_id)
        # Contributor mode trades training use of content for a lower price: noted, never a default row.
        self.assertNotIn((PROVIDER, "muse-spark-1.3-contributor"), self.canonical)
        self.assertIn("Contributor mode", self.canonical[(PROVIDER, "muse-spark-1.3")]["price_records"][0]["billing_note"])

    def test_wonder_is_preview_and_spark_is_active(self):
        wonder = self.canonical[(PROVIDER, "muse-wonder-1.0")]
        self.assertEqual((wonder["status"], wonder["release_stage"]), ("preview", "preview"))
        self.assertIn("South Korea", wonder["notes"])
        self.assertEqual(self.canonical[(PROVIDER, "muse-spark-1.3")]["status"], "active")

    def test_projection_and_hf_export(self):
        for model_id, values in EXPECTED.items():
            row = self.projection[(PROVIDER, model_id)]
            self.assertTrue(row["defaultSafe"], model_id)
            self.assertEqual(
                (row["inputPrice"], row["cachedInputPrice"], row["outputPrice"]),
                tuple(float(value) for value in values),
            )
            self.assertIn((PROVIDER, model_id), self.hf_records)


if __name__ == "__main__":
    unittest.main()
