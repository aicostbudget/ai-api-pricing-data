import json
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import validate


class PublicSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validator = validate.dataset_validator()
        cls.path = validate.API / "prices.json"
        cls.payload = json.loads(cls.path.read_text(encoding="utf-8"))
        cls.model = next(m for m in cls.payload["models"] if m.get("price_records"))

    def check_model(self, model, valid):
        payload = {**self.payload, "models": [model], "model_count": 1}
        if valid:
            validate.validate_instance(self.validator, payload, self.path)
        else:
            with self.assertRaisesRegex(SystemExit, r"prices\.json .*models\[0\]"):
                validate.validate_instance(self.validator, payload, self.path)

    def test_release_evidence_pair(self):
        evidence = {"url": "https://example.org/release", "title": "Release",
                    "source_type": "official_changelog"}
        model = {k: v for k, v in self.model.items() if k not in ("released_at", "release_evidence")}
        dated = dict(model, released_at="2026-01-01")
        for row in (model, dict(model, released_at=None, release_evidence=None),
                    dict(dated, release_evidence=evidence)):
            self.check_model(row, True)
        for row in (dated, dict(dated, release_evidence=None), dict(dated, release_evidence={}),
                    dict(model, released_at=None, release_evidence=evidence)):
            self.check_model(row, False)

    def test_tier_threshold_pair(self):
        tier = {"comparison": "greater_than", "token_basis": "input_tokens",
                "cached_prompt_tokens_included": True, "whole_request_pricing": True}
        record = dict(self.model["price_records"][0], prompt_token_threshold=None)
        record.pop("tier_selection", None)
        threshold = dict(record, prompt_token_threshold=100)
        for row in (record, dict(record, tier_selection=None), dict(threshold, tier_selection=tier)):
            self.check_model(dict(self.model, price_records=[row]), True)
        for row in (threshold, dict(threshold, tier_selection=None), dict(record, tier_selection=tier),
                    dict(threshold, tier_selection={})):
            self.check_model(dict(self.model, price_records=[row]), False)

    def test_invalid_source_and_timestamp(self):
        self.check_model(dict(self.model, official_source_url="no url"), False)
        self.check_model(dict(self.model, last_verified_at="no date"), False)

    def test_missing_format_check_is_fatal(self):
        with patch.dict(self.validator.format_checker.checkers, clear=True):
            with self.assertRaisesRegex(SystemExit, "missing format checks"):
                validate.dataset_validator()

    def test_missing_validator_is_fatal(self):
        with patch.dict("sys.modules", {"jsonschema": None}):
            with self.assertRaisesRegex(SystemExit, "requirements-validation.txt"):
                validate.dataset_validator()

    def test_invalid_pages_export_blocks_validation(self):
        original = Path.read_text

        def read_text(path, *args, **kwargs):
            if path == self.path:
                return json.dumps({**self.payload, "model_count": "invalid"})
            return original(path, *args, **kwargs)

        with patch.object(Path, "read_text", read_text):
            with self.assertRaisesRegex(SystemExit, r"prices\.json .*model_count"):
                validate.validate_outputs()
