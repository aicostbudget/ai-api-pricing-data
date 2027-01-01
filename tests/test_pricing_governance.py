from __future__ import annotations

import json
import math
import unittest
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PREVIEW = ROOT / "data" / "pricing-v2-preview"
PROJECTION = PREVIEW / "generated" / "model-pricing.v2.json"
WEBSITE_FIXTURE = ROOT / "tests" / "fixtures" / "website-model-pricing.json"
UNBOUND_CHAT = "openai/chatgpt-chat-latest"
PUBLIC_NUMERIC_FIELDS = (
    "input_price_per_1m_tokens",
    "cached_input_price_per_1m_tokens",
    "output_price_per_1m_tokens",
)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class PricingGovernanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.canonical = {
            f"{row['provider_id']}/{row['model_id']}": row
            for row in read_json(ROOT / "data" / "canonical" / "models.json")
        }
        cls.website = {row["id"]: row for row in read_json(WEBSITE_FIXTURE)}
        cls.identities = {
            row["internalId"]: row for row in read_json(PREVIEW / "model-identity-registry.json")
        }
        cls.dispositions = {
            row["candidateId"]: row for row in read_json(PREVIEW / "candidate-disposition-map.json")
        }
        cls.projection_payload = read_json(PROJECTION)
        cls.projection = {
            row["canonicalInternalId"]: row for row in cls.projection_payload["models"]
        }
        cls.hf_payload = read_json(ROOT / "huggingface" / "prices.json")
        cls.hf = {
            f"{row['provider_id']}/{row['model_id']}": row for row in cls.hf_payload["records"]
        }
        phase26 = read_json(PREVIEW / "phase2-6-p0-resolution.json")
        # A frozen Phase 2.6 exclusion is lifted once canonical has verified price records for
        # the model (OpenAI gpt-5 and o3, 2026-11-06).
        later_verified = {
            f"{model['provider_id']}/{model['model_id']}"
            for model in read_json(ROOT / "data" / "canonical" / "models.json")
            if any(record.get("verification_status") == "verified" for record in model.get("price_records") or [])
        }
        cls.excluded_decisions = {
            row["modelInternalId"]: row
            for row in phase26["perModelDecisions"]
            if row["finalAction"] == "exclude_from_default" and row["modelInternalId"] not in later_verified
        }

    def test_all_candidates_and_projection_rows_have_governance(self):
        self.assertEqual(
            set(self.dispositions),
            set(self.identities),
            "ORPHAN_CANDIDATE: disposition coverage differs from normalized identities",
        )
        counts = Counter(row["governanceClass"] for row in self.projection.values())
        self.assertEqual(sum(counts.values()), len(self.projection))
        self.assertEqual(
            set(counts),
            {"VERIFIED_CANONICAL", "VERIFIED_PROJECTION", "PROJECTED_IDENTITY", "HISTORICAL_REFERENCE", "EXCLUDED", "REVIEW_REQUIRED"},
        )
        exposures = Counter(row["publicExposure"] for row in self.projection.values())
        self.assertEqual(sum(exposures.values()), len(self.projection))
        self.assertEqual(set(exposures), {"public", "excluded", "alias_only"})
        for internal_id in ("moonshot-ai/kimi-k3", "moonshot-ai/kimi-k2.7-code", "moonshot-ai/kimi-k2.6"):
            self.assertEqual(self.projection[internal_id]["governanceClass"], "VERIFIED_CANONICAL")
            self.assertEqual(self.projection[internal_id]["publicExposure"], "public")
        for internal_id in (
            "xai/grok-imagine-image-quality",
            "xai/grok-imagine-image-2.0",
        ):
            self.assertEqual(self.projection[internal_id]["publicExposure"], "excluded")
        self.assertEqual(
            self.projection["xai/grok-imagine-image-2.0"]["governanceReason"],
            "internal_structured_pricing_deferred_from_public_dataset",
        )
        # Retired 2026-11-02; the slug bills at grok-imagine-image-2.0.
        self.assertEqual(
            self.projection["xai/grok-imagine-image-quality"]["governanceReason"],
            "retired_identity_redirects_to_current_billing",
        )
        for internal_id, row in self.projection.items():
            self.assertTrue(row["governanceReason"], f"MISSING_GOVERNANCE_REASON: {internal_id}")
            self.assertTrue(row["governanceSourceCandidateIds"], f"MISSING_GOVERNANCE_SOURCE: {internal_id}")

    def test_public_rows_are_traceable_and_match_hugging_face(self):
        expected_rows = [
            f"{row['provider']}/{row['id']}"
            for row in self.projection.values()
            if row["publicExposure"] == "public"
        ]
        expected = set(expected_rows)
        self.assertEqual(set(self.hf), expected, "ORPHAN_PUBLIC_ROW: HF/public projection identity sets differ")
        self.assertEqual(len(expected_rows), len(expected), "DUPLICATE_PUBLIC_IDENTITY: provider/model pair repeated")
        for internal_id, row in self.projection.items():
            if row["publicExposure"] != "public":
                continue
            self.assertNotEqual(row["pricingSourceType"], "none", f"PUBLIC_ROW_WITHOUT_PRICE_SOURCE: {internal_id}")
            self.assertTrue(row["sourceUrls"], f"PUBLIC_ROW_WITHOUT_SOURCE: {internal_id}")

    def test_every_canonical_row_has_explicit_disposition(self):
        for internal_id in sorted(self.canonical):
            disposition = self.dispositions.get(internal_id)
            self.assertIsNotNone(disposition, f"SILENT_CANONICAL_DISAPPEARANCE: {internal_id}")
            if disposition["disposition"] == "merged_duplicate":
                target = disposition["mergeTarget"]
                self.assertIn(target, self.projection, f"MERGE_TARGET_MISSING: {internal_id} -> {target}")
                self.assertEqual(self.projection[target]["publicExposure"], "public")
                continue
            row = self.projection.get(internal_id)
            self.assertIsNotNone(row, f"UNEXPLAINED_CANONICAL_EXCLUSION: {internal_id}")
            self.assertIn(
                row["governanceClass"],
                {"VERIFIED_CANONICAL", "PROJECTED_IDENTITY", "HISTORICAL_REFERENCE", "EXCLUDED", "REVIEW_REQUIRED"},
                f"INVALID_CANONICAL_GOVERNANCE: {internal_id}",
            )

    def test_retired_canonical_rows_use_historical_reference_governance(self):
        retired_rows = [
            row
            for row in self.projection.values()
            if row["identityType"] == "canonical_model"
            and row["lifecycleStatus"] == "retired"
        ]
        self.assertTrue(retired_rows)
        for row in retired_rows:
            self.assertEqual(row["governanceClass"], "HISTORICAL_REFERENCE")
            if row.get("billingModelInternalId"):
                self.assertEqual(row["pricingSourceType"], "redirected_verified_billing")
                self.assertFalse(
                    row["redirectedBilling"]["historicalPriceCurrentCalculationEligible"]
                )

    def test_fallbacks_are_explicit_and_preserve_legacy_values(self):
        fallback_types = {"compatibility_fallback", "legacy_historical_fallback"}
        rows = [row for row in self.projection.values() if row["pricingSourceType"] in fallback_types]
        verified_retirements = {"mistral-ai/codestral-2508", "openai/gpt-5", "openai/gpt-5-mini", "openai/o3"}
        self.assertEqual(
            {row["canonicalInternalId"] for row in rows},
            {"anthropic/claude-opus-4.1", "anthropic/claude-sonnet-4", "openai/gpt-4.1", "openai/gpt-4.1-mini", "openai/gpt-4.1-nano"}
            | verified_retirements | {"xai/grok-build-0.1"},
            "FALLBACK_SET_MISMATCH: expected audited compatibility and retired historical rows",
        )
        for row in rows:
            internal_id = row["canonicalInternalId"]
            public = self.hf[f"{row['provider']}/{row['id']}"]
            if internal_id == "xai/grok-build-0.1":
                self.assertEqual(public["status"], "retired")
                self.assertEqual(public["last_verified_at"], "2026-09-02")
                self.assertEqual(len(public["pricing_tiers"]), 2)
                self.assertEqual(len(public["pricing_components"]), 6)
                continue
            if internal_id in verified_retirements:
                self.assertEqual((row["lifecycleStatus"], row["verificationStatus"]), ("retired", "verified"))
                self.assertFalse(row["defaultSafe"])
                self.assertTrue(all(public[field] is None for field in PUBLIC_NUMERIC_FIELDS))
                canonical = self.canonical[internal_id]
                self.assertEqual(public["last_verified_at"], canonical["last_verified_at"][:10])
                self.assertEqual(
                    {(record["id"], charge["id"], Decimal(charge["amount"])) for record in canonical["price_records"] for charge in record["charges"]},
                    {(item["pricing_id"], item["charge_id"], Decimal(item["amount"])) for item in public["pricing_components"]},
                )
                continue
            legacy = self.website.get(row["id"])
            self.assertIsNotNone(legacy, f"FALLBACK_WITHOUT_LEGACY_ROW: {internal_id}")
            self.assertEqual(public["input_price_per_1m_tokens"], legacy["inputPrice"])
            self.assertTrue(public["official_source_url"], f"FALLBACK_WITHOUT_SOURCE: {internal_id}")
            self.assertEqual(public["verification_status"], row["verificationStatus"])
            self.assertIsNone(public["last_verified_at"], f"FALLBACK_MUST_NOT_FABRICATE_VERIFICATION: {internal_id}")
            self.assertEqual(public["checked_at"], row["checkedAt"][:10])
            self.assertTrue(public["checked_at"], f"FALLBACK_WITHOUT_CHECK_TIMESTAMP: {internal_id}")
            self.assertEqual(public["cached_input_price_per_1m_tokens"], legacy.get("cachedInputPrice"))
            self.assertEqual(public["output_price_per_1m_tokens"], legacy["outputPrice"])
        self.assertIsNone(
            self.hf["openai/gpt-4.1"]["cached_input_price_per_1m_tokens"],
            "GPT_4_1_STALE_CACHE_PRICE_REINTRODUCED: cached input must remain null",
        )

    def test_aliases_and_exclusions_are_machine_governed(self):
        for internal_id, identity in self.identities.items():
            if identity["identityType"] != "alias":
                continue
            target = identity["aliasTargetInternalId"]
            self.assertIn(target, self.identities, f"ALIAS_TARGET_MISSING: {internal_id} -> {target}")
            visited = {internal_id}
            current = target
            while self.identities[current]["identityType"] == "alias":
                self.assertNotIn(current, visited, f"ALIAS_CYCLE: {internal_id} -> {current}")
                visited.add(current)
                current = self.identities[current]["aliasTargetInternalId"]
                self.assertIn(current, self.identities, f"ALIAS_TARGET_MISSING: {internal_id} -> {current}")
            self.assertNotIn(current, visited, f"ALIAS_CYCLE: {internal_id} -> {current}")
            self.assertEqual(self.projection[internal_id]["publicExposure"], "alias_only")
        excluded = {key for key, row in self.projection.items() if row["publicExposure"] == "excluded"}
        contract_deferred = {
            key for key in excluded
            if self.projection[key]["governanceReason"] == "internal_structured_pricing_deferred_from_public_dataset"
        }
        self.assertEqual(contract_deferred, {
            "xai/grok-imagine-image-2.0",
            "xai/grok-imagine-image",
            "openai/gpt-image-2.5-sunburst",
            "openai/gpt-image-2.5-flare",
            "openai/gpt-image-2.6-sunburst",
            "openai/gpt-image-2.6-flare",
            "openai/gpt-image-2",
            "google-gemini/gemini-3.1-flash-image",
            "google-gemini/gemini-3.1-flash-lite-image",
            "google-gemini/gemini-3-pro-image",
            "meta/muse-image-2.0",
            "meta/muse-image-1.0",
            "minimax/image-01",
        })
        lifecycle_only = {
            key for key in excluded
            if self.projection[key]["governanceReason"] == "lifecycle_only_without_public_price"
        }
        self.assertEqual(lifecycle_only, {
            "openai/gpt-5.1",
            "openai/gpt-4o-mini-tts-2025-12-15",
            "openai/gpt-4o-mini-tts-2025-03-20",
            "openai/gpt-5.4-cyber",
            "openai/gpt-5.5-cyber-preview",
            "google-gemini/gemini-2.5-flash-image",
        })
        for internal_id in lifecycle_only:
            self.assertEqual(self.projection[internal_id]["pricingSourceType"], "none")
            self.assertIsNone(self.projection[internal_id]["selectedPriceRecordId"])

        # The 2026-10 shutdown-date conflict resolved on 2026-11-09: deprecated, shutdown 2027-03-15, no price.
        resolved = self.projection["google-gemini/gemini-2.5-flash-image"]
        self.assertEqual(resolved["lifecycleStatus"], "deprecated")
        self.assertEqual(resolved["retirementDate"], "2027-03-15")
        self.assertFalse(resolved["defaultSafe"])
        self.assertNotIn("lifecycleConflict", resolved)
        conflict_only = {key for key in excluded if self.projection[key].get("lifecycleConflict", {}).get("resolution") == "unresolved"}
        self.assertEqual(conflict_only, set())
        retired_redirect = {
            key for key in excluded
            if self.projection[key]["governanceReason"] == "retired_identity_redirects_to_current_billing"
        }
        self.assertEqual(retired_redirect, {"xai/grok-imagine-image-quality"})
        cloud_listings = {
            key for key in excluded
            if self.projection[key]["governanceReason"] == "cloud_platform_listing_deferred_from_public_dataset"
        }
        self.assertEqual(cloud_listings, {
            key for key, row in self.canonical.items() if row.get("hosted_model")
        })
        self.assertEqual(
            excluded - contract_deferred - lifecycle_only - conflict_only - retired_redirect - cloud_listings,
            set(self.excluded_decisions),
            "EXCLUSION_DECISION_DRIFT: non-contract exclusions differ from Phase 2.6",
        )
        for internal_id in excluded:
            self.assertTrue(self.projection[internal_id]["governanceDetails"], f"EXCLUSION_WITHOUT_REASON: {internal_id}")

    def test_verified_projection_requires_official_evidence(self):
        rows = [row for row in self.projection.values() if row["governanceClass"] == "VERIFIED_PROJECTION"]
        self.assertEqual(len(rows), 3, "VERIFIED_PROJECTION_COUNT_MISMATCH")
        for row in rows:
            internal_id = row["canonicalInternalId"]
            self.assertEqual(row["verificationStatus"], "verified", f"PROMOTION_WITHOUT_VERIFICATION: {internal_id}")
            self.assertTrue(row["selectedPriceRecordId"], f"PROMOTION_WITHOUT_PRICE_RECORD: {internal_id}")
            self.assertTrue(row["verifiedAt"], f"PROMOTION_WITHOUT_TIMESTAMP: {internal_id}")
            self.assertTrue(all(url.startswith("https://") for url in row["sourceUrls"]), f"PROMOTION_WITHOUT_OFFICIAL_SOURCE: {internal_id}")

    def test_aya_reference_only(self):
        row = self.projection["cohere/aya-expanse-32b"]
        self.assertEqual((row["bindingStatus"], row["accessStatus"], row["lifecycleStatus"]),
                         ("unresolved", "public", "active"))
        self.assertEqual((row["governanceClass"], row["governanceReason"]),
                         ("REVIEW_REQUIRED", "api_identity_binding_unresolved"))
        self.assertIs(row["defaultSafe"], False)
        self.assertEqual(row["blockedFromDefaultReasons"], ["binding_unresolved"])
        for field in ("inputPrice", "outputPrice", "selectedPriceRecordId", "selectedBillingPriceRecordId"):
            self.assertIsNone(row[field])
        self.assertEqual(len(row["priceRecords"]), 1)
        self.assertCountEqual([(c["component"], c["amount"]) for c in row["pricingComponents"]],
                              [("input", "0.5"), ("output", "1.5")])
        for item in row["priceRecords"] + row["pricingComponents"]:
            self.assertIs(item["calculationDefault"], False)

    def assert_unbound_chat(self, row):
        self.assertEqual(row["canonicalInternalId"], UNBOUND_CHAT)
        self.assertEqual(row["governanceClass"], "REVIEW_REQUIRED")
        self.assertEqual(row["governanceReason"], "api_identity_binding_unresolved")
        self.assertEqual(row["blockedFromDefaultReasons"], ["binding_unresolved"])
        self.assertIs(row["defaultSafe"], False)
        for field in ("selectedPriceRecordId", "selectedBillingPriceRecordId", "selectedBatchPriceRecordId"):
            self.assertIsNone(row[field])
        self.assertEqual(row["verificationStatus"], "verified")
        self.assertEqual(row["verifiedAt"], "2026-07-07T00:00:00Z")
        self.assertEqual(row["checkedAt"], row["verifiedAt"])
        self.assertEqual(row["sourceUrls"], ["https://developers.openai.com/api/docs/pricing"])
        self.assertEqual(row["publicExposure"], "public")
        self.assertEqual(row["pricingSourceType"], "verified_website_seed_price")
        self.assertEqual(row["lifecycleStatus"], "active")
        self.assertEqual(len(row["priceRecords"]), 1)
        self.assertCountEqual(
            [(c["component"], c["amount"]) for c in row["pricingComponents"]],
            [("input", "5"), ("cached_input", "0.5"), ("output", "30")],
        )
        for item in row["priceRecords"] + row["pricingComponents"]:
            self.assertIs(item["calculationDefault"], False)

    def test_unbound_chat_rejects_reselection_and_evidence_drift(self):
        row = self.projection[UNBOUND_CHAT]
        self.assert_unbound_chat(row)
        for field, value in {
            "selectedPriceRecordId": "unexpected", "selectedBillingPriceRecordId": "unexpected",
            "selectedBatchPriceRecordId": "unexpected", "defaultSafe": True,
            "blockedFromDefaultReasons": [], "governanceClass": "VERIFIED_PROJECTION",
            "governanceReason": "", "verifiedAt": None, "checkedAt": None, "sourceUrls": [],
            "verificationStatus": "review_required", "publicExposure": "excluded",
            "lifecycleStatus": "retired", "pricingComponents": [],
        }.items():
            with self.subTest(field=field), self.assertRaises(AssertionError):
                self.assert_unbound_chat({**row, field: value})
        for field in ("priceRecords", "pricingComponents"):
            for index, item in enumerate(row[field]):
                changed = list(row[field])
                changed[index] = dict(item, calculationDefault=True)
                with self.subTest(field=field, index=index), self.assertRaises(AssertionError):
                    self.assert_unbound_chat({**row, field: changed})

    def test_p3_promotes_only_the_approved_canonical_and_projection_models(self):
        promoted = {
            "anthropic/claude-fable-5",
            "google-gemini/gemini-3.1-flash-lite",
            "openai/gpt-5.4",
            "openai/gpt-5.4-nano",
            "openai/gpt-5.4-pro",
            "openai/gpt-5.5-pro",
        }
        protected_projection = {
            "anthropic/claude-mythos-5",
            "google-gemini/gemini-3-flash-preview",
            "google-gemini/gemini-3.1-pro-preview",
            "openai/chatgpt-chat-latest",
        }
        self.assertTrue(promoted.issubset(self.canonical))
        self.assertEqual(
            {internal_id for internal_id in promoted if self.projection[internal_id]["governanceClass"] == "VERIFIED_CANONICAL"},
            promoted,
        )
        self.assertEqual(
            {
                internal_id
                for internal_id, row in self.projection.items()
                if row["governanceClass"] == "VERIFIED_PROJECTION"
            },
            protected_projection - {UNBOUND_CHAT},
        )
        self.assertTrue(all(self.projection[internal_id]["publicExposure"] == "public" for internal_id in promoted))
        self.assertTrue(protected_projection.isdisjoint(self.canonical))
        self.assertEqual(
            {key for key, row in self.projection.items() if row["governanceReason"] == "api_identity_binding_unresolved"},
            {UNBOUND_CHAT, "cohere/aya-expanse-32b"},
        )
        self.assert_unbound_chat(self.projection[UNBOUND_CHAT])
        retired = self.projection["anthropic/claude-opus-4.1"]
        self.assertEqual(retired["lifecycleStatus"], "retired")
        self.assertEqual(retired["governanceClass"], "HISTORICAL_REFERENCE")
        self.assertEqual(retired["publicExposure"], "public")
        self.assertFalse(retired["defaultSafe"])
        self.assertNotIn("anthropic/claude-opus-4.1", self.canonical)

    def test_public_numeric_and_timestamp_semantics(self):
        now = datetime.now(timezone.utc)
        generated_at = parse_timestamp(self.hf_payload["metadata"]["generated_at"])
        verified = []
        for internal_id, row in self.hf.items():
            for field in PUBLIC_NUMERIC_FIELDS:
                value = row[field]
                self.assertTrue(value is None or (isinstance(value, (int, float)) and math.isfinite(value) and value >= 0), f"INVALID_NUMERIC_PRICE: {internal_id} {field}")
            if row["last_verified_at"]:
                timestamp = parse_timestamp(row["last_verified_at"])
