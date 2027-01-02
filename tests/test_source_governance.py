import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts import source_governance as g
from scripts.capture_price_evidence import run


class GovernanceTests(unittest.TestCase):
    def setUp(self):
        self.policy = g.Governance()
        self.models = g.read(g.ROOT / "data/canonical/models.json")
        self.model = next(m for m in self.models if m["model_id"] == "sonar")
        self.record = self.model["price_records"][0]
        self.url = self.record["source_refs"][0]
        self.key = g.identity(self.model)
        self.source = self.policy.sources[self.url]
        self.time = self.model["last_verified_at"]
        self.grant = dict(source_id=self.source["sourceId"], mode="AUTO_ALLOWED",
                          storage="HASH_ONLY", public="METADATA_ONLY", basis="https://example.test/permission",
                          reviewer="fixture", reviewed_at="2025-01-01T00:00:00Z", expires_at="2099-01-01T00:00:00Z")
        self.page = dict(url=self.url, source_id=self.source["sourceId"], grant_sha256=g.digest(self.grant),
                         method="AUTO_ALLOWED", capture_sha256="b" * 64, captured_at=self.time,
                         records={self.record["id"]: sorted(c["id"] for c in self.record["charges"])},
                         http_status=200, missing_expected=[])
        self.proof = dict(projection_sha256="a"*64, model=self.key, official_id=self.model["binding_evidence"][0]["official_model_id"],
                          contract_sha256=g.contract(self.model), batch_id="fixture", reviewer="reviewer",
                          captures=[self.page], reviewed_at=self.time, verified_at=self.time, result="verified")

    def approve_fixture(self):
        self.policy.grants[self.url] = self.grant
        self.policy.approved[self.key] = g.digest(self.proof)

    def test_inventory_and_no_live_requests(self):
        self.policy.validate(self.models)
        with patch.object(g, "build_opener") as opener:
            report = list(self.policy.report(self.models))
            self.assertEqual(len(report), len(self.models))
            self.assertFalse(any(row["eligible"] for row in report))
            with self.assertRaises(ValueError):
                run(self.key, [self.url], [], fetcher=Mock(side_effect=AssertionError))
            opener.assert_not_called()

    def test_full_scope_can_pass_only_with_prior_approval(self):
        self.approve_fixture()
        self.assertEqual(self.policy.receipt(self.model, self.proof), {self.url: self.time})
        with TemporaryDirectory() as tmp:
            self.policy.root = Path(tmp)
            folder = self.policy.root / g.GOV / "receipts"
            folder.mkdir(parents=True)
            (folder / (g.digest(self.key) + ".json")).write_text(json.dumps(self.proof), encoding="utf-8")
            self.assertTrue(next(self.policy.report([self.model]))["eligible"])
        self.proof["captures"][0]["capture_sha256"] = "a" * 64
        with self.assertRaisesRegex(ValueError, "unapproved receipt"):
            self.policy.receipt(self.model, self.proof)

    def test_reject_receipt_mutations_even_with_updated_digest(self):
        for target, changes in (
            ("proof", dict(model="other", official_id="other", result="partial", batch_id="",
                           contract_sha256="0" * 64, reviewed_at="2099-01-01T00:00:00Z", captures=[])),
            ("page", dict(http_status=403, missing_expected=["amount"], records={}, source_id="other",
                          captured_at="2026-12-28T01:00:00Z", method="MANUAL_ONLY",
                          url=self.url+"?mirror", passages=["text"], grant_sha256="0"*64)),
        ):
            for field, value in changes.items():
                with self.subTest(field=field):
                    proof = copy.deepcopy(self.proof)
                    (proof if target == "proof" else proof["captures"][0])[field] = value
                    self.policy.grants[self.url] = self.grant
                    self.policy.approved[self.key] = g.digest(proof)
                    with self.assertRaises(ValueError):
                        self.policy.receipt(self.model, proof)

    def test_binding_and_lifecycle_mutations(self):
        for k, v in dict(status="retired", access_status="unknown", binding_status="unresolved",
                         access_evidence=[], binding_evidence=[], price_records=[]).items():
            with self.subTest(field=k):
                self.assertTrue(self.policy.eligibility({**self.model, k: v}))
        self.model["binding_evidence"][0]["official_model_id"] = "other"
        self.assertIn("identity_mismatch", self.policy.eligibility(self.model))

    def test_no_contract_inheritance(self):
        self.approve_fixture()
        self.record["charges"][0]["amount"] = "9999"
        with self.assertRaisesRegex(ValueError, "contract"):
            self.policy.receipt(self.model, self.proof)
        with self.assertRaises(ValueError):
            g.NoRedirect().redirect_request(None)

    def test_wrong_provider_and_expiry(self):
        self.approve_fixture()
        for provider, url in [("aws", self.url), ("perplexity", self.url + ".md")]:
            with self.assertRaises(ValueError):
                self.policy.authorize(provider, url, "AUTO_ALLOWED")
        self.grant["expires_at"] = "2026-01-01T00:00:00Z"
        with self.assertRaises(ValueError):
            self.policy.authorize("perplexity", self.url, "AUTO_ALLOWED")

    def test_shared_source_and_projection_mutations(self):
        self.source["verifiedAt"] = "2026-12-31T12:00:00Z"
        with self.assertRaisesRegex(ValueError, "shared source"):
            self.policy.validate(self.models)
        rows = g.read(g.ROOT / "data/pricing-v2-preview/generated/model-pricing.v2.json")["models"]
        for row in rows:
            g.guard_projection(row)
        row = next(r for r in rows if r["id"] == "gemini-3.5-transcribe")
        for change in ({"verifiedAt": "2026-12-31T12:00:00Z"}, {"bindingStatus": "approved"},
                       {"accessStatus": "public"}, {"officialSourceUrl": "https://example.test/"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                g.guard_projection({**row, **change})

    def test_hash_only_storage_and_public_denial(self):
        self.approve_fixture()
        with TemporaryDirectory() as tmp, patch("scripts.capture_price_evidence.governance.Governance",
                                               return_value=self.policy):
            capture = run(self.key, [self.url], ["$13"], Path(tmp),
                          fetcher=lambda url: (200, "<div>private excerpt $13</div>"))
            saved = (Path(tmp) / capture["path"]).read_text()
            self.assertNotIn("private excerpt", saved)
            self.assertNotIn("$13", saved)
            self.assertIn("text_sha256", saved)
        self.grant["public"] = "NONE"
        self.page["grant_sha256"] = g.digest(self.grant)
        self.approve_fixture()
        with self.assertRaisesRegex(ValueError, "grant mismatch"):
            self.policy.receipt(self.model, self.proof)

    def test_access_does_not_authorize_collection_or_default_quotes(self):
        self.approve_fixture()
        self.grant["mode"] = "MANUAL_ONLY"
        with self.assertRaises(ValueError):
            self.policy.authorize("perplexity", self.url, "AUTO_ALLOWED")
        self.assertEqual(self.policy.authorize("perplexity", self.url, "MANUAL_ONLY"), self.grant)
        self.model["access_evidence"][0]["url"] = "https://other.invalid/"
        self.assertIn("wrong_access_source", self.policy.eligibility(self.model))

    def test_pending_raw_or_staged_evidence_fails_before_git_write(self):
        from scripts import daily_pricing_release as release
        for changes, index in [(["reports/price-evidence/example.json"], ""),
                               (["data/canonical/models.json"], "reports/price-evidence/example.json")]:
            with patch.object(release, "changed_paths", return_value=changes), patch.object(
                    release, "git", return_value=index) as git:
                with self.assertRaisesRegex(release.ReleaseFailure, "Unapproved evidence"):
                    release.working_tree_changes(g.ROOT)
                for call in git.call_args_list:
                    self.assertEqual(call.args[1], "diff")

    def test_archive_and_model_tampering(self):
        with patch.object(g, "archive_hash", return_value="bad"):
            with self.assertRaisesRegex(ValueError, "archive"):
                self.policy.validate(self.models)
        self.model["last_verified_at"] = "2026-12-29T00:00:00Z"
        with self.assertRaisesRegex(ValueError, "missing approved receipt"):
            self.policy.validate(self.models)

    def test_batch_is_atomic_and_requires_one_capture_per_source(self):
        self.approve_fixture()
        other = copy.deepcopy(self.model)
        other["model_id"] = "fixture-two"
        for name in ("binding_evidence", "access_evidence"):
            for evidence in other[name]:
                evidence["official_model_id"] = "fixture-two"
        key = g.identity(other)
        record = other["price_records"][0]
        record["id"] = "fixture-price"
        for charge in record["charges"]:
            charge["id"] += "-two"
        proof = copy.deepcopy(self.proof)
        proof.update(model=key, official_id="fixture-two", contract_sha256=g.contract(other))
        proof["captures"][0]["records"] = {record["id"]: sorted(c["id"] for c in record["charges"])}
        models = {self.key: self.model, key: other}
        for change in ("missing", "extra", "batch", "hash", "scope", "unapproved", "identity"):
            with self.subTest(change=change):
                bad = copy.deepcopy(proof)
                if change == "batch":
                    bad["batch_id"] = "other"
                if change == "hash":
                    bad["captures"][0]["capture_sha256"] = "c" * 64
                if change == "scope":
                    bad["captures"][0]["records"] = self.page["records"]
                if change == "identity":
                    bad["official_id"] = self.proof["official_id"]
                self.policy.approved[key] = g.digest(bad) if change != "unapproved" else "0" * 64
                proofs = {self.key: self.proof, key: bad}
                if change == "missing":
                    del proofs[key]
                if change == "extra":
                    proofs["unexpected"] = bad
                with self.assertRaises(ValueError):
                    self.policy.validate_batch(models, proofs)
                self.assertEqual(self.policy.projection_approvals, {})
        self.policy.approved[key] = g.digest(proof)
        self.policy.validate_batch(models, {self.key: self.proof, key: proof})
        self.assertEqual(set(self.policy.projection_approvals), set(models))
