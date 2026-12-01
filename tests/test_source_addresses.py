import unittest

from scripts.generate_pricing_v2_preview import reconcile_existing_sources, source_id
from scripts.lib import load_models
from scripts.validate import validate_source_addresses

# The address Mistral OCR 4.0 cited from 2026-10-09; it stopped resolving when the docs site redeployed.
DEAD_CHUNK = "https://docs.mistral.ai/_next/static/chunks/2894-55d10a7699b0ed26.js?dpl=dpl_CvrtyjMnMmsSXH8BWZNzFedusSRV"


class SourceAddressTests(unittest.TestCase):
    def test_build_files_are_rejected_wherever_they_appear(self):
        for url in (
            DEAD_CHUNK,
            "https://example.com/assets/pricing.JS",
            "https://example.com/assets/pricing.mjs#table",
            "https://example.com/site.css?v=2",
            "https://example.com/_next/static/media/prices.json",
        ):
            for record in (
                {"official_source_url": url},
                {"official_source_urls": ["https://example.com/pricing", url]},
                {"pricing_components": [{"source_refs": [url]}]},
            ):
                with self.subTest(record=record), self.assertRaisesRegex(SystemExit, "cannot be a source"):
                    validate_source_addresses(record, "example/model")

    def test_pages_and_data_files_are_accepted(self):
        validate_source_addresses({
            "official_source_urls": [
                "https://docs.mistral.ai/models/ocr-4-0",
                "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/index.json",
                "https://example.com/docs/node.js/pricing",
                "https://example.com/pricing?script=app.js",
            ],
            "notes": "A retired source was a file ending in .js, which prose may say.",
        }, "example/model")

    def test_a_build_file_is_not_carried_over_in_the_source_registry(self):
        existing = [
            {"sourceId": source_id("mistral-ai", url), "providerId": "mistral-ai", "url": url}
            for url in (DEAD_CHUNK, "https://docs.mistral.ai/models/ocr-4-0")
        ]
        self.assertEqual(list(reconcile_existing_sources({}, existing)), ["https://docs.mistral.ai/models/ocr-4-0"])

    def test_no_canonical_record_cites_a_build_file(self):
        for model in load_models():
            validate_source_addresses(model, f"{model['provider_id']}/{model['model_id']}")


if __name__ == "__main__":
    unittest.main()
