"""Reference facts and pinned fixtures for the October freshness migration."""
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "3e75fa51bc1f7af01745345d03bc1a525e353158"

def assert_verified_timestamp(test, value, baseline):
    actual = datetime.fromisoformat(value.replace("Z", "+00:00"))
    test.assertGreaterEqual(actual, datetime.fromisoformat(baseline.replace("Z", "+00:00")))
    test.assertLessEqual(actual, datetime.now(timezone.utc))

def assert_evidence_backed_timestamp(test, internal_id, value, baseline):
    """A pinned verification time may only move forward with a passing price evidence capture taken at that time."""
    if value == baseline:
        return
    assert_verified_timestamp(test, value, baseline)
    capture = ROOT / "reports/price-evidence" / internal_id / (value.replace("-", "").replace(":", "") + ".json")
    test.assertTrue(capture.exists(), f"{internal_id} re-verified at {value} without {capture.relative_to(ROOT).as_posix()}")
    assert_capture_passes(test, internal_id, json.loads(capture.read_text(encoding="utf-8"))["pages"])

def assert_capture_passes(test, internal_id, pages):
    """Every page answered 200 and every page that shows prices holds all the expected values.

    A lifecycle or model-list page captured in the same run shows no price, so it cannot hold the
    expected ones (2026-11-23 batch). A capture made only of such pages proves no price and fails.
    """
    test.assertTrue(all(page["http_status"] == 200 for page in pages), internal_id)
    priced = [page for page in pages if page["passages"] or not page["missing_expected"]]
    test.assertTrue(priced and all(not page["missing_expected"] for page in priced), internal_id)

def lifecycle_fixture(generator):
    # These transaction tools deliberately accept only their reviewed 250-price universe.
    paths = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", BASELINE, "--", "data/pricing-v2-preview"], cwd=ROOT).decode().splitlines()
    prefix = "data/pricing-v2-preview/"
    return {p[len(prefix):]: subprocess.check_output(["git", "show", BASELINE + ":" + p], cwd=ROOT) for p in paths}

def reviewed_gpt41_canonical(generator):
    # The targeted GPT-4.1 tool replays the reviewed 2026-10 repair, whose input was an active gpt-4.1.
    # OpenAI deprecated gpt-4.1 on 2026-10-14 (canonical updated 2026-11-09), so pin that one row.
    canonical = generator.read_json(generator.CANONICAL / "models.json")
    row = next(r for r in canonical if (r["provider_id"], r["model_id"]) == ("openai", "gpt-4.1"))
    row["status"] = "active"
    row.pop("lifecycle", None)
    return canonical

def assert_grok46_contract(test, row):
    test.assertEqual((row["provider_id"], row["model_id"], row["status"], row["context_window_tokens"]), ("xai", "grok-4.6", "active", 500000))
    test.assertEqual(tuple(row["pricing"][k] for k in ("input", "cached_input", "output", "batch_input", "batch_output")), (2, .5, 6, 1.6, 4.8))
    # Batch (supported since the 2026-10-25 check) is 20% off every Standard token type.
    expected = {("standard", "short"): ("2", "0.5", "6"), ("standard", "long"): ("4", "1", "12"), ("priority", "short"): ("4", "1", "12"), ("priority", "long"): ("8", "2", "24"), ("batch", "short"): ("1.6", "0.4", "4.8"), ("batch", "long"): ("3.2", "0.8", "9.6")}
    records = {(r["processing_mode"], r["context_class"]): r for r in row["price_records"]}
    test.assertEqual(set(records), set(expected))
    for key, values in expected.items():
        r = records[key]; charges = {c["component"]: c["amount"] for c in r["charges"]}
        test.assertEqual(tuple(charges[k] for k in ("input", "cached_input", "output")), values)
        test.assertEqual(r["prompt_token_threshold"], 200000)
        test.assertEqual(r["tier_selection"], {"comparison": "less_than" if key[1] == "short" else "greater_than_or_equal", "token_basis": "total_prompt_tokens", "cached_prompt_tokens_included": True, "whole_request_pricing": True})
        test.assertEqual(r["region_policy"]["price_adjustments"][0]["factor"], "1.1")
        test.assertEqual(r["calculation_default"], key == ("standard", "short"))
