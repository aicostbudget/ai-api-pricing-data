from __future__ import annotations

import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANONICAL = ROOT / "data" / "canonical" / "models.json"
PROJECTION = ROOT / "data" / "pricing-v2-preview" / "generated" / "model-pricing.v2.json"
HF_PRICES = ROOT / "huggingface" / "prices.json"


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class MiniMaxM4HighspeedOnboardingTests(unittest.TestCase):
    def test_minimax_m4_highspeed_canonical_projection_and_hf(self):
        canonical = {(r["provider_id"], r["model_id"]): r for r in read_json(CANONICAL)}
        model = canonical[("minimax", "minimax-m4-highspeed")]
        self.assertEqual(model["display_name"], "MiniMax M4 Highspeed")
        self.assertEqual(model["context_window_tokens"], 1000000)
        self.assertTrue(model["project_context_window"])
        self.assertEqual(model["pricing"]["input"], 1.6)
        self.assertEqual(model["pricing"]["output"], 6.2)
        self.assertEqual(model["pricing"]["cached_input"], 0.1)
        self.assertEqual(model["access_status"], "public")
        self.assertEqual(model["binding_status"], "approved")
        self.assertEqual(model["binding_evidence"][0]["official_model_id"], "MiniMax-M4-Highspeed")

        projection = {r["canonicalInternalId"]: r for r in read_json(PROJECTION)["models"]}
        row = projection["minimax/minimax-m4-highspeed"]
        self.assertTrue(row["defaultSafe"])
        self.assertEqual(row["publicExposure"], "public")
        self.assertEqual(row["inputPrice"], 1.6)
        self.assertEqual(row["outputPrice"], 6.2)
        self.assertEqual(row["cachedInputPrice"], 0.1)
        self.assertEqual(row["contextWindow"], "1M")

        hf_rows = {(r["provider_id"], r["model_id"]): r for r in read_json(HF_PRICES)["records"]}
        self.assertIn(("minimax", "minimax-m4-highspeed"), hf_rows)


if __name__ == "__main__":
    unittest.main()
