import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_json(rel_path: str):
    return json.loads((ROOT / rel_path).read_text(encoding="utf-8"))


class CoverageAudit20261208Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.canonical = {
            (row["provider_id"], row["model_id"]): row
            for row in load_json("data/canonical/models.json")
        }
        cls.v2 = {
            row["canonicalInternalId"]: row
            for row in load_json("data/pricing-v2-preview/generated/model-pricing.v2.json")["models"]
        }
        cls.hf = {
            (row["provider_id"], row["model_id"]): row
            for row in load_json("huggingface/prices.json")["records"]
        }

    def test_minimax_m4_contract(self) -> None:
        model = self.canonical[("minimax", "minimax-m4")]
        self.assertEqual(model["binding_evidence"][0]["official_model_id"], "MiniMax-M4")
        self.assertEqual(model["status"], "active")
        self.assertEqual(model["released_at"], "2026-12-03")
        self.assertEqual(
            (model["pricing"]["input"], model["pricing"]["cached_input"], model["pricing"]["output"]),
            (0.8, 0.05, 3.1),
        )
        self.assertIsNone(model["pricing"]["cache_write"])
        self.assertIsNone(model["pricing"]["batch_input"])

        projected = self.v2["minimax/minimax-m4"]
        self.assertEqual(projected["status"], "latest")
        self.assertTrue(projected["defaultSafe"])
        self.assertEqual((projected["inputPrice"], projected["cachedInputPrice"], projected["outputPrice"]), (0.8, 0.05, 3.1))

    def test_qwen4_35b_a3b_contract(self) -> None:
        model = self.canonical[("alibaba-qwen", "qwen4-35b-a3b")]
        self.assertEqual(model["binding_evidence"][0]["official_model_id"], "qwen4-35b-a3b")
        self.assertEqual(model["status"], "active")
        self.assertIsNone(model["released_at"])
        self.assertEqual(
            (
                model["pricing"]["input"],
                model["pricing"]["cached_input"],
                model["pricing"]["cache_write"],
                model["pricing"]["cache_write_1h"],
                model["pricing"]["output"],
            ),
            (0.06, 0.003, 0.075, 0.12, 0.36),
        )
        self.assertIsNone(model["pricing"]["batch_input"])

        projected = self.v2["alibaba-qwen/qwen4-35b-a3b"]
        self.assertEqual(projected["status"], "latest")
        self.assertTrue(projected["defaultSafe"])
        self.assertEqual(len(projected["pricingComponents"]), 5)

    def test_gemini_4_live_contract(self) -> None:
        model = self.canonical[("google-gemini", "gemini-4-live")]
        self.assertEqual(model["binding_evidence"][0]["official_model_id"], "gemini-4-live")
        self.assertEqual(model["status"], "active")
        self.assertEqual(model["released_at"], "2026-12-02")
        self.assertEqual(model["max_output_tokens"], 65536)
        self.assertEqual((model["pricing"]["input"], model["pricing"]["output"]), (0.75, 4.5))
        self.assertIsNone(model["pricing"]["cached_input"])

        charges = {(ch["component"], ch["modality"], ch["unit"]): ch["amount"] for ch in model["price_records"][0]["charges"] if not ch.get("optional_feature")}
        self.assertEqual(charges[("input", "audio", "per_1m_tokens")], "3")
        self.assertEqual(charges[("input", "audio", "per_minute")], "0.005")
        self.assertEqual(charges[("output", "audio", "per_1m_tokens")], "12")
        self.assertEqual(charges[("output", "audio", "per_minute")], "0.018")
        self.assertEqual(charges[("input", "image", "per_1m_tokens")], "1")
        self.assertEqual(charges[("input", "image", "per_minute")], "0.002")
        self.assertEqual(charges[("input", "video", "per_1m_tokens")], "1")
        self.assertEqual(charges[("input", "video", "per_minute")], "0.002")

    def test_gemini_4_durable_caching_and_argon_vertex_split(self) -> None:
        caching_url = "https://ai.google.dev/gemini-api/docs/caching"
        for model_id in ("gemini-4-argon", "gemini-4-carbon", "gemini-4-hydrogen", "gemini-4-neon"):
            model = self.canonical[("google-gemini", model_id)]
            self.assertIn(caching_url, model["official_source_urls"], model_id)
            self.assertIn("4,096 tokens", model["notes"], model_id)
            self.assertIn("12 hours", model["notes"], model_id)
            self.assertIn("2,050-token", model["notes"], model_id)

        api_argon = self.canonical[("google-gemini", "gemini-4-argon")]
        vertex_argon = self.canonical[("google-cloud", "vertex-gemini-4-argon")]
        self.assertEqual(api_argon["status"], "deprecated")
        self.assertEqual(api_argon["lifecycle"]["retirement_date"], "2026-12-15")
        self.assertEqual(vertex_argon["status"], "active")
        self.assertIsNone(vertex_argon.get("lifecycle"))


if __name__ == "__main__":
    unittest.main()
