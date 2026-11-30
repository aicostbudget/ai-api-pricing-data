"""A scheduled price change taking effect (first case: 2026-12-01, Gemini 4 Argon and Carbon)."""
import unittest

from scripts.generate_price_change_events import merge_events
from scripts.generate_website_projection_v2 import parse_effective_at, row_effective_at, website_id_for

PREVIOUS = parse_effective_at("2026-11-25T12:00:00Z")
RELEASE = parse_effective_at("2026-12-01T00:30:00Z")
IDENTITY = {"canonicalOfficialId": "gemini-4-argon", "internalId": "google-gemini/gemini-4-argon"}


def effective_at(**row):
    existing = {website_id_for(IDENTITY): row}
    return row_effective_at(IDENTITY, existing, {}, RELEASE, PREVIOUS, "2026-12-01T00:30:00Z", True)


class PreservedSelectionTests(unittest.TestCase):
    def test_selection_is_kept_while_its_record_lasts(self):
        for until in (None, "2026-12-01", "2026-12-31"):
            row = {"selectedPriceRecordId": "price:a", "selectedPriceEffectiveUntil": until}
            self.assertEqual(effective_at(**row), PREVIOUS, until)

    def test_ended_selection_is_selected_again_at_the_release_date(self):
        row = {"selectedPriceRecordId": "price:a", "selectedPriceEffectiveUntil": "2026-11-30"}
        self.assertEqual(effective_at(**row), RELEASE)

    def test_ended_billing_selection_of_a_cloud_listing_is_selected_again(self):
        row = {"selectedPriceRecordId": None, "selectedPriceEffectiveUntil": "2026-11-30"}
        self.assertEqual(effective_at(**row), RELEASE)

    def test_end_timestamps_are_exclusive(self):
        ended = {"selectedPriceRecordId": "price:a", "selectedPriceEffectiveUntil": "2026-12-01T00:30:00Z"}
        running = {"selectedPriceRecordId": "price:a", "selectedPriceEffectiveUntil": "2026-12-01T00:30:01Z"}
        self.assertEqual(effective_at(**ended), RELEASE)
        self.assertEqual(effective_at(**running), PREVIOUS)


def lifecycle(key, effective_from, detected_at, change_type="lifecycle_update"):
    return {
        "provider_id": "google-gemini", "model_id": "gemini-2.5-pro", "change_type": change_type,
        "effective_from": effective_from, "detected_at": detected_at, "dedupe_key": key,
        "event_id": key, "source_snapshot_before": detected_at, "source_snapshot_after": detected_at,
    }


class OneLifecycleNoticePerDateTests(unittest.TestCase):
    def merged_keys(self, generated):
        existing = [lifecycle("announced", "2026-12-01", "2026-11-03")]
        return sorted(event["dedupe_key"] for event in merge_events(existing, generated))

    def test_retirement_on_the_announced_date_adds_no_second_notice(self):
        self.assertEqual(self.merged_keys([lifecycle("retired", "2026-12-01", "2026-12-01")]), ["announced"])

    def test_a_different_date_is_a_new_notice(self):
        self.assertEqual(
            self.merged_keys([lifecycle("moved", "2027-03-15", "2026-12-01")]), ["announced", "moved"]
        )

    def test_regenerating_the_announced_event_keeps_it(self):
        self.assertEqual(self.merged_keys([lifecycle("announced", "2026-12-01", "2026-11-03")]), ["announced"])

    def test_a_price_event_on_that_date_is_not_a_lifecycle_notice(self):
        self.assertEqual(
            self.merged_keys([lifecycle("price", "2026-12-01", "2026-12-01", "price_update")]),
            ["announced", "price"],
        )


if __name__ == "__main__":
    unittest.main()
