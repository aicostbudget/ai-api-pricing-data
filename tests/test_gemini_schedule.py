"""Only exact, source-bound schedules may cross the 2027 selection boundary."""
import copy
import unittest

from scripts import source_governance as gov


class GeminiScheduleTests(unittest.TestCase):
    def test_rollover(self):
        artifact = gov.read(gov.ROOT / "data/pricing-v2-preview/generated/model-pricing.v2.json")
        rows = [r for r in artifact["models"] if r["id"] in gov.GEMINI_2027_ROLLOVER]
        self.assertEqual(len(rows), 10)
        self.assertEqual({r["id"] for r in rows if r["defaultSafe"]}, {"gemini-3.6-flash", "gemini-3.8-flash"})
        self.assertEqual(sum(len(r["pricingComponents"]) for r in rows), 288)
        for row in rows:
            gov.guard_projection(row)
            self.assertEqual(gov.GEMINI_2027_ROLLOVER[row["id"]][1], gov.digest(row))
            self.assertEqual(len(row["priceRecords"]), 8)
            for mode in ("standard", "batch", "priority", "flex"):
                pair = [p for p in row["priceRecords"] if p["processingMode"] == mode]
                self.assertEqual(len(pair), 2)
                self.assertEqual(sum(p["effectiveUntil"] == "2026-12-31" for p in pair), 1)
                self.assertEqual(sum(p["effectiveFrom"] == "2027-01-01" for p in pair), 1)
            for key in ("defaultSafe", "selectedBillingPriceRecordId", "bindingStatus", "accessStatus",
                        "verifiedAt", "checkedAt", "sourceRefs", "selectedPriceEffectiveUntil",
                        "billingModelInternalId", "lifecycleStatus", "priceRecords", "pricingComponents"):
                with self.subTest(model=row["id"], key=key), self.assertRaises(ValueError):
                    gov.guard_projection({**row, key: "tampered"})
            changed = copy.deepcopy(row)
            changed["pricingComponents"][0]["amount"] = "999"
            with self.assertRaises(ValueError):
                gov.guard_projection(changed)
