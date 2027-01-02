import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from scripts import freshness_queue as q


class QueueTests(unittest.TestCase):
    def test_boundaries(self):
        t = datetime(2027, 1, 1, tzinfo=timezone.utc)
        for hours, exact, later in [(48, "FRESH", "DUE"), (60, "DUE", "WARNING"), (72, "WARNING", "STALE")]:
            now = t + timedelta(hours=hours)
            self.assertEqual(q.age_status("2027-01-01T00:00:00Z", now), exact)
            self.assertEqual(q.age_status("2027-01-01T00:00:00Z", now + timedelta(seconds=1)), later)
        self.assertEqual(q.age_status(None, t), "NOT_PROVEN")
        with self.assertRaises(ValueError):
            q.age_status("2027-01-01T00:00:01Z", t)

    def test_historical_exceptions_are_exact(self):
        records = q.gov.read(q.gov.ROOT / "huggingface/prices.json")["records"]
        rows = {r["canonicalInternalId"]: r for r in q.gov.read(q.gov.ROOT /
                "data/pricing-v2-preview/generated/model-pricing.v2.json")["models"]}
        q.check_undated(records, rows)
        for key in q.UNDATED:
            for field, value in (("defaultSafe", True), ("verifiedAt", "2027-01-01T00:00:00Z"),
                                 ("selectedPriceRecordId", "bad"), ("verifiedSourceRefs", ["bad"])):
                with self.assertRaises(ValueError):
                    q.check_undated(records, {**rows, key: {**rows[key], field: value}})

    @patch("socket.socket.connect", side_effect=AssertionError("network forbidden"))
    def test_offline_inventory(self, connect):
        report = q.scan(datetime.now(timezone.utc))
        self.assertEqual(len(report["items"]), len(q.gov.read(q.gov.ROOT / "data/canonical/models.json")))
        self.assertFalse(connect.called)
        self.assertLess(len(q.summary(report)[0]), 65000)
        for item in report["items"]:
            if not item["sources"] or set(item["sources"].values()) != {"AUTO_ALLOWED"}:
                self.assertFalse(item["auto_collection"])
            if item["lifecycle"] == "retired":
                self.assertEqual(item["action"], "HISTORY")

        defaults = [i for i in report["items"] if i["default_safe"]]
        self.assertTrue(defaults)
        policy = q.gov.Governance()
        for group in report["priority_sources"]:
            url = group["url"]
            self.assertEqual(group["source_id"], policy.sources[url]["sourceId"])
            if url not in policy.grants:
                self.assertIsNone(group["grant_sha256"])
                self.assertIn(group["permission"], ("BLOCKED", "NO_GRANT"))
        for i in defaults:
            local = i["local_contract"]
            self.assertTrue(local["pricing_ids"] and local["components"])
            scope = local["receipt_scope"]
            self.assertEqual(set(scope["required_records"]), set(i["sources"]))
            if not i["records"]:
                self.assertFalse(i["auto_collection"])
                self.assertEqual(len(scope["projection_only"]["charges"]), local["components"])
                self.assertIn(scope["review"], ("IDENTITY_AND_ACCESS", "CANONICAL_CONTRACT"))
            if scope["different_dates"]:
                self.assertFalse(i["auto_collection"])
            if local["gaps"]:
                self.assertFalse(i["auto_collection"])
            for url, purposes in local["evidence"].items():
                groups = [g for g in report["priority_sources"] if g["url"] == url]
                self.assertEqual(len(groups), 1)
                self.assertEqual(groups[0]["purposes"][i["model"]], purposes)
                if groups[0]["permission"] != "AUTO_ALLOWED":
                    self.assertFalse(i["auto_collection"])
        for i in report["projection_only_defaults"]:
            self.assertIn(i, q.summary(report)[0])

    def test_contract_mutations(self):
        from copy import deepcopy
        policy = q.gov.Governance()
        prices, refs = q.freshness_contract.inventory(policy)
        models = q.gov.read(q.gov.ROOT / "data/canonical/models.json")
        rows = q.gov.read(q.gov.ROOT / "data/pricing-v2-preview/generated/model-pricing.v2.json")["models"]
        row = next(r for r in rows if r["defaultSafe"] and r["bindingEvidence"]
                   and any(q.gov.identity(m) == r["canonicalInternalId"] and m.get("price_records") for m in models))
        key = row["canonicalInternalId"]
        model = next(m for m in models if q.gov.identity(m) == key)
        for section, field in (("bindingEvidence", "officialModelId"), ("accessEvidence", "sourceRef"),
                               ("priceRecords", "processingMode"), ("priceRecords", "effectiveUntil"),
                               ("priceRecords", "verifiedAt"), ("priceRecords", "sourceRefs"),
                               ("pricingComponents", "chargeId"), ("pricingComponents", "amount"),
                               (None, "bindingStatus"), (None, "accessStatus"),
                               (None, "pricingComponents"), (None, "priceRecords")):
            with self.subTest(section=section, field=field):
                changed = deepcopy(row)
                target = changed[section][0] if section else changed
                target[field] = [] if isinstance(target.get(field), list) else "wrong"
                with self.assertRaises(ValueError):
                    q.freshness_contract.audit(model, changed, prices[key], refs, policy)
        source = row["priceRecords"][0]["sourceRefs"][0]
        url = next(u for u, ref in refs.items() if ref == source)
        policy.sources[url]["providerId"] = "wrong"
        with self.assertRaises(ValueError):
            q.freshness_contract.audit(model, row, prices[key], refs, policy)

    def test_explicit_deny_is_not_a_missing_grant(self):
        policy = q.gov.Governance()
        url = next(iter(policy.sources))
        policy.grants[url] = {"mode": "BLOCKED"}
        self.assertEqual(q.grant_mode(policy, policy.sources[url]["providerId"], url), "BLOCKED")

    def test_distinct_observations_are_not_rewritten(self):
        model = dict(accessed_at="later", last_verified_at="later", price_records=[
            dict(id="x", pricing_status="current", verified_at="earlier", checked_at="earlier",
                 source_refs=["url"], charges=[dict(id="charge")])])
        audit = dict(binding="approved", access="public", gaps=["timestamp_difference"])
        scope = q.freshness_contract.review_scope(model, {"verifiedAt": "earlier"}, audit)
        self.assertEqual(scope["review"], "TIMESTAMP_CONFLICT")
        self.assertEqual(scope["different_dates"][0]["verified"], "earlier")
        self.assertEqual(scope["model_verified"], "later")
        self.assertEqual(scope["required_records"], {"url": {"x": ["charge"]}})

    def test_projection_only_scope_rejects_mismatched_fallback(self):
        from copy import deepcopy
        model = dict(provider_id="example", model_id="transcribe", input_modality="audio",
                     output_modality="text", pricing=dict(currency="USD", unit="1M tokens", input=2))
        component = dict(calculationDefault=True, amount="2", component="input", currency="USD",
                         unit="per_1m_tokens", modality="audio", condition={"processingMode": "standard"})
        check = q.freshness_contract.check_projection_defaults
        check(model, [component])
        for k, v in dict(amount="1", currency="EUR", modality="text", unit="per_minute",
                         condition={"processingMode": "batch"}, calculationDefault=False).items():
            changed = deepcopy(component)
            changed[k] = v
            with self.subTest(field=k), self.assertRaises(ValueError):
                check(model, [changed])
        with self.assertRaises(ValueError):
            check(model, [component, component])

    def test_peak_contract_cannot_inherit_off_peak(self):
        from copy import deepcopy
        model = dict(provider_id="deepseek", model_id="deepseek-flash",
                     pricing=dict(currency="USD", unit="1M tokens", input=2))
        def rate(period, amount):
            return dict(component="input", currency="USD", unit="per_1m_tokens", modality="text",
                        amount=amount, calculationDefault=period == "peak",
                        condition=dict(processingMode="standard", temporalCondition=dict(
                            periodId=period, timezone="UTC", selectionBasis="request_time")))
        pair = [rate("peak", "2"), rate("off_peak", "1")]
        check = q.freshness_contract.check_projection_defaults
        check(model, pair)
        for field, value in (("timezone", "local"), ("selectionBasis", "month"), ("periodId", "peak")):
            changed = deepcopy(pair)
            changed[1]["condition"]["temporalCondition"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                check(model, changed)
        for bad in (pair[:1], pair + pair[1:], [pair[0], rate("off_peak", "2")]):
            with self.assertRaises(ValueError):
                check(model, bad)
