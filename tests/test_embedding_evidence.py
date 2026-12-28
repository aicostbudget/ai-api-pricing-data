import copy
import unittest

from scripts import generate_website_projection_v2 as projection


class EmbeddingEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        artifact = projection.read_json(projection.ARTIFACT)
        cls.rows = {r["provider"] + "/" + r["id"]: r for r in artifact["models"]}
        cls.canonical = {r["provider_id"] + "/" + r["model_id"]: r for r in
                         projection.read_json(projection.ROOT / "data/canonical/models.json")}
        cls.sources = {r["sourceId"]: r for r in projection.read_json(projection.PREVIEW / "sources.json")}
        cls.effective = projection.parse_effective_at(artifact["effectiveAt"])

    def evidence(self, key, row):
        return projection.embedding_evidence(
            key, row["priceRecords"], row["pricingComponents"], self.canonical[key],
            row["sourceRefs"], self.sources, self.effective,
        )

    def test_only_approved_input_models(self):
        expected = {
            "cohere/embed-v5.0-fast",
            "cohere/embed-v5.0-pro",
            "google-gemini/gemini-embedding-001",
            "google-gemini/gemini-embedding-2",
            "mistral-ai/codestral-embed-2505",
            "mistral-ai/mistral-embed-2312",
            "openai/text-embedding-3-large",
            "openai/text-embedding-3-small",
            "openai/text-embedding-ada-002",
        }
        self.assertEqual(expected, projection.EMBEDDING_EVIDENCE_IDS)
        for key in expected:
            row = self.rows[key]
            verified, checked, refs = self.evidence(key, row)
            self.assertEqual((verified, checked, refs, refs), (
                row["verifiedAt"], row["checkedAt"], row["verifiedSourceRefs"], row["checkedSourceRefs"]))
            self.assertFalse(row["defaultSafe"])
            for field in ("selectedPriceRecordId", "selectedBatchPriceRecordId", "selectedBillingPriceRecordId"):
                self.assertIsNone(row[field])

    def test_batch_conflicts_are_rejected(self):
        key = "google-gemini/gemini-embedding-001"
        for field, value in (("verifiedAt", None), ("sourceRefs", []), ("pricingStatus", "future"),
                             ("effectiveUntil", "2020-01-01"), ("processingMode", "priority"),
                             ("checkedAt", "2020-01-01T00:00:00Z")):
            with self.subTest(field=field):
                row = copy.deepcopy(self.rows[key])
                batch = next(r for r in row["priceRecords"] if r["processingMode"] == "batch")
                batch[field] = value
                with self.assertRaises(ValueError):
                    self.evidence(key, row)

    def test_price_mismatch_is_rejected(self):
        key = "cohere/embed-v5.0-fast"
        row = copy.deepcopy(self.rows[key])
        row["pricingComponents"][0]["amount"] = "999999"
        with self.assertRaises(ValueError):
            self.evidence(key, row)
