import json
import copy
import unittest

from scripts.generate_pricing_v2_preview import (
    canonical_evidence_url_aliases,
    reconcile_existing_sources,
    refresh_verified_record_sources,
    reverification_evidence_urls,
    source_id,
    transition_is_effective,
)


class SourceReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.openai_url = "https://developers.openai.com/api/docs/guides/fast-mode"
        self.anthropic_url = "https://platform.claude.com/docs/en/build-with-claude/prompt-caching"
        self.gemini_url = "https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash-tts"
        self.existing = [
            {
                "sourceId": source_id("openai", self.openai_url),
                "providerId": "openai",
                "url": self.openai_url,
                "sourceType": "official_pricing_page",
                "title": "OpenAI official source",
                "accessedAt": "2026-09-04T17:34:11Z",
                "checkedAt": "2026-09-04T17:34:11Z",
                "verifiedAt": "2026-08-25T15:02:22Z",
                "officialProviderDomain": "developers.openai.com",
                "supports": ["pricing"],
                "verificationStatus": "verified",
            },
            {
                "sourceId": source_id("anthropic", self.anthropic_url),
                "providerId": "anthropic",
                "url": self.anthropic_url,
                "sourceType": "official_model_docs",
                "title": "Anthropic Prompt Caching",
                "accessedAt": "2026-09-06T23:26:10Z",
                "checkedAt": "2026-09-06T23:26:10Z",
                "verifiedAt": "2026-09-06T23:26:10Z",
                "officialProviderDomain": "platform.claude.com",
                "supports": ["cache_eligibility", "cache_lifetime", "cache_mode", "models"],
                "verificationStatus": "verified",
            },
        ]
        self.derived = {
            self.openai_url: {
                **{key: value for key, value in self.existing[0].items() if key != "sourceId"},
                "accessedAt": "2026-09-23T00:00:00Z",
                "checkedAt": "2026-09-23T00:00:00Z",
            },
            self.anthropic_url: {
                **{key: value for key, value in self.existing[1].items() if key != "sourceId"},
                "sourceType": "official_pricing_page",
                "title": "Anthropic official source",
                "accessedAt": "2026-09-23T00:00:00Z",
                "checkedAt": "2026-09-23T00:00:00Z",
                "supports": ["pricing"],
            },
            self.gemini_url: {
                "providerId": "google-gemini",
                "url": self.gemini_url,
                "sourceType": "official_model_docs",
                "title": "Google official source",
                "accessedAt": "2026-09-24T14:27:54Z",
                "checkedAt": "2026-09-24T14:27:54Z",
                "verifiedAt": "2026-09-24T14:27:54Z",
                "officialProviderDomain": "ai.google.dev",
                "supports": ["pricing"],
                "verificationStatus": "verified",
            },
        }

    def test_existing_metadata_is_preserved_and_new_source_is_added(self):
        reconciled = reconcile_existing_sources(self.derived, self.existing)
        for existing in self.existing:
            self.assertEqual(
                reconciled[existing["url"]],
                {key: value for key, value in existing.items() if key != "sourceId"},
            )
        self.assertEqual(reconciled[self.gemini_url], self.derived[self.gemini_url])
        self.assertEqual(set(reconciled), {self.openai_url, self.anthropic_url, self.gemini_url})

    def test_reconciliation_is_deterministic(self):
        first = reconcile_existing_sources(self.derived, self.existing)
        next_registry = [
            {"sourceId": source_id(source["providerId"], url), **source}
            for url, source in sorted(first.items())
        ]
        second = reconcile_existing_sources(copy.deepcopy(self.derived), next_registry)
        self.assertEqual(second, first)

    def test_duplicate_url_and_identity_mismatch_fail(self):
        with self.assertRaisesRegex(ValueError, "duplicate URL"):
            reconcile_existing_sources({}, [self.existing[0], copy.deepcopy(self.existing[0])])
        invalid = copy.deepcopy(self.existing[0])
        invalid["sourceId"] = "source:openai:wrong"
        with self.assertRaisesRegex(ValueError, "identity mismatch"):
            reconcile_existing_sources({}, [invalid])

    def test_explicit_record_refresh_updates_only_its_source_timestamps(self):
        public_by_key = {
            ("openai", "gpt-test"): {
                "provider_id": "openai",
                "model_id": "gpt-test",
                "official_source_url": self.openai_url,
                "official_source_urls": [self.openai_url],
                "accessed_at": "2026-09-29T12:00:00Z",
                "last_verified_at": "2026-09-29T11:59:00Z",
            }
        }
        reconciled = reconcile_existing_sources(self.derived, self.existing)
        refreshed = refresh_verified_record_sources(
            reconciled,
            public_by_key,
            [("openai", "gpt-test")],
            {("openai", "gpt-test"): {self.openai_url: "2026-09-29T11:59:00Z"}},
        )
        self.assertEqual(refreshed[self.openai_url]["accessedAt"], "2026-09-29T11:59:00Z")
        self.assertEqual(refreshed[self.openai_url]["checkedAt"], "2026-09-29T11:59:00Z")
        self.assertEqual(refreshed[self.openai_url]["verifiedAt"], "2026-09-29T11:59:00Z")
        self.assertEqual(refreshed[self.anthropic_url], reconciled[self.anthropic_url])

    def test_record_refresh_skips_listed_pages_that_were_not_fetched(self):
        blog = "https://openai.com/index/gpt-test/"
        public_by_key = {
            ("openai", "gpt-test"): {
                "provider_id": "openai",
                "model_id": "gpt-test",
                "official_source_url": self.openai_url,
                "official_source_urls": [self.openai_url, blog],
                "accessed_at": "2026-09-29T12:00:00Z",
                "last_verified_at": "2026-09-29T11:59:00Z",
            }
        }
        reconciled = reconcile_existing_sources(self.derived, self.existing)
        old_blog = {"providerId": "openai", "url": blog, "verifiedAt": "2026-09-01T00:00:00Z",
                    "accessedAt": "2026-09-01T00:00:00Z", "checkedAt": "2026-09-01T00:00:00Z"}
        reconciled[blog] = dict(old_blog)
        refreshed = refresh_verified_record_sources(
            reconciled, public_by_key, [("openai", "gpt-test")],
            {("openai", "gpt-test"): {self.openai_url: "2026-09-29T11:59:00Z"}},
        )
        self.assertEqual(refreshed[self.openai_url]["verifiedAt"], "2026-09-29T11:59:00Z")
        self.assertEqual(refreshed[blog], old_blog)

    def test_no_date_or_missing_file_can_confer_approval(self):
        key = ("openai", "gpt-test")
        public = {key: {"provider_id": key[0], "model_id": key[1],
                        "official_source_url": self.openai_url, "official_source_urls": [self.openai_url],
                        "last_verified_at": "2026-09-29T11:59:00Z", "accessed_at": "2026-09-29T12:00:00Z"}}
        with self.assertRaisesRegex(ValueError, "approved receipt"):
            reverification_evidence_urls(public, [key])
        with self.assertRaisesRegex(ValueError, "approved source scope"):
            refresh_verified_record_sources({}, public, [key])

    def test_mirror_mapping_is_not_permission(self):
        for url in ("https://aistudio.google.com/docs/pricing.md",
                    "https://ai.google.dev/gemini-api/docs/pricing.md"):
            self.assertIn("https://ai.google.dev/gemini-api/docs/pricing", canonical_evidence_url_aliases(url))
        self.assertNotIn("https://ai.google.dev/gemini-api/docs/pricing",
                         canonical_evidence_url_aliases("https://unrelated.example/docs/pricing.md"))
        self.assertEqual(
            canonical_evidence_url_aliases("https://aistudio.google.com/docs/changelog.md"),
            {
                "https://aistudio.google.com/docs/changelog.md",
                "https://ai.google.dev/gemini-api/docs/changelog",
            },
        )
        self.assertTrue(
            transition_is_effective(
                {"effectiveFrom": "2026-12-15"},
                max("2026-12-14T05:13:54Z", "2026-12-15T03:06:33Z"),
            )
        )

    def test_explicit_record_refresh_rejects_unknown_record(self):
        with self.assertRaisesRegex(ValueError, "Unknown canonical source refresh record"):
            refresh_verified_record_sources({}, {}, [("openai", "missing")])


if __name__ == "__main__":
    unittest.main()
