import copy
import unittest
from unittest.mock import patch
from pathlib import Path
from importlib.util import module_from_spec, spec_from_file_location

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/github-actions"
spec = spec_from_file_location("check_ai_prices", EXAMPLE / "check_ai_prices.py")
check = module_from_spec(spec)
spec.loader.exec_module(check)


class TestWatcher(unittest.TestCase):
    def setUp(self):
        self.base = check.read(check.BASE.read_bytes())
        self.model = copy.deepcopy(self.base["model"])
        self.rows = self.model["price_records"]
        self.data = dict(dataset_version="1.0.0", generated_at=self.base["generated_at"],
                         models=[self.model], model_count=1)

    def report(self):
        return check.compare(self.data, self.base)

    def test_manual_read_only_workflow(self):
        workflow = (EXAMPLE / "check-ai-prices.yml").read_text(encoding="utf-8")
        self.assertIn("on:\n  workflow_dispatch:\npermissions:\n  contents: read\njobs:", workflow)
        self.assertIn("persist-credentials: false", workflow)
        self.assertRegex(workflow, r"actions/checkout@[a-f0-9]{40}\s")
        self.assertEqual(workflow.count("uses:"), 1)
        self.assertEqual(workflow.count("run:"), 1)
        self.assertTrue(workflow.endswith("run: python3 -B examples/github-actions/check_ai_prices.py\n"))
        for token in ("secrets.", "write", "schedule:", "pull_request", "push:"):
            self.assertNotIn(token, workflow)

    def test_rates(self):
        self.assertEqual(self.report(), [])
        self.assertEqual(sum(len(r["charges"]) for r in self.rows), 14)
        for record in self.rows:
            for c in record["charges"]:
                for amount in ("0", "999"):
                    with self.subTest(id=c["id"], amount=amount), patch.dict(c, amount=amount):
                        self.assertIn(c["id"], self.report()[0])

    def test_flags(self):
        for key in check.FLAGS:
            with patch.dict(self.model, {key: "retired"}):
                self.assertIn(key, self.report()[0])
        with patch.dict(self.rows[0], calculation_default=False):
            self.assertIn("default", self.report()[0])

    def test_fail_closed(self):
        c = self.rows[0]["charges"][0]
        for target, key, value in [
            (self.data, "generated_at", "2020-01-01T00:00:00Z"),
            (self.data, "dataset_version", "2"),
            (self.data, "model_count", 0),
            (self.model, "provider_id", "other"),
            (self.model, "model_id", "similar"),
            (self.model, "price_records", self.rows[:-1]),
            (self.model, "price_records", self.rows * 2),
            (self.rows[0], "currency", "EUR"),
            (self.rows[0], "tier_selection", {}),
            (self.rows[0], "calculation_default", 1),
            (self.rows[0], "charges", []),
            (c, "amount", None), (c, "amount", "-1"), (c, "amount", "NaN"),
            (c, "component", "output"), (c, "unit", "per_token"),
            (c, "modality", "audio"), (c, "id", "invalid"),
        ]:
            with self.subTest(key=key), patch.dict(target, {key: value}), self.assertRaises(ValueError):
                self.report()
        with self.assertRaises(ValueError):
            check.read('{"amount":"1","amount":"0"}')
        with patch.object(check, "urlopen", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            check.main()


if __name__ == "__main__":
    unittest.main()
