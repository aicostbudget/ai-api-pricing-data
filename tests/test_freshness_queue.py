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
        for i in defaults:
            local = i["local_contract"]
            self.assertTrue(local["pricing_ids"] and local["components"])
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
