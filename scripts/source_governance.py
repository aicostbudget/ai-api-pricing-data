"""Default-deny collection, evidence admission and price verification. No network on import."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
GOV = Path("data/governance")
REGISTRY = Path("data/pricing-v2-preview/sources.json")
ARCHIVE = Path("reports/price-evidence")
RECEIPT_FIELDS = {"projection_sha256", "model", "official_id", "contract_sha256", "batch_id", "reviewed_at",
                               "verified_at", "reviewer", "captures", "result"}
CAPTURE_FIELDS = {"url", "source_id", "capture_sha256", "captured_at", "method", "grant_sha256",
                                  "records", "http_status", "missing_expected"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def utc(value):
    require(isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value), "UTC timestamp required")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def scope(source):
    return {k: source[k] for k in ("sourceId", "providerId", "url", "sourceType", "supports")}


def archive_hash(root):
    folder = root / ARCHIVE
    require(folder.is_dir() and not folder.is_symlink(), "invalid archive")
    entries = {}
    for path in sorted(folder.rglob("*")):
        require(not path.is_symlink(), "linked evidence")
        if path.is_file():
            entries[path.relative_to(folder).as_posix()] = sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    return digest(entries)


def identity(model):
    return model["provider_id"] + "/" + model["model_id"]


def contract(model):
    # Include access, binding, region, every charge and all dated records.
    return digest(model)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("unapproved redirect")


def open_source(provider, request, timeout):
    Governance().authorize(provider, request.full_url, "AUTO_ALLOWED")
    return build_opener(NoRedirect()).open(request, timeout=timeout)


class Governance:
    def __init__(self, root=ROOT):
        self.root = root
        policy = read(root / GOV / "source-policies.json")
        require(set(policy) == {"providers", "grants", "approved_receipts"}, "unknown policy fields")
        self.providers = policy["providers"]
        self.grants = policy["grants"]
        self.approved = policy["approved_receipts"]
        self.projection_approvals = {}
        self.sources = {}
        for source in read(root / REGISTRY):
            url = source["url"]
            require(url not in self.sources and urlsplit(url).scheme == "https", "invalid source")
            self.sources[url] = source
        require(len(self.sources) == len({s["sourceId"] for s in self.sources.values()}), "duplicate source ID")
        require(set(self.providers) == {s["providerId"] for s in self.sources.values()}, "provider coverage")
        for provider, entry in self.providers.items():
            require(set(entry) == {"default", "scope_sha256", "basis"} and entry["basis"], "invalid provider policy")
            items = [scope(s) for s in self.sources.values() if s["providerId"] == provider]
            require(entry["scope_sha256"] == digest(items) and entry["default"] in ("MANUAL_ONLY", "BLOCKED"),
                    "unreviewed registry scope: " + provider)
        for url, grant in self.grants.items():
            require(set(grant) == {"source_id", "mode", "storage", "public", "basis", "reviewer",
                                   "reviewed_at", "expires_at"}, "invalid grant schema")
            require(url in self.sources and grant["source_id"] == self.sources[url]["sourceId"], "unknown grant")
            require(grant["mode"] in ("AUTO_ALLOWED", "MANUAL_ONLY", "BLOCKED"), "unknown mode")
            require(grant["storage"] == "HASH_ONLY" and grant["public"] in ("NONE", "METADATA_ONLY"),
                    "unsafe storage or redistribution")
            require(grant["basis"].startswith("https://") and grant["reviewer"].strip(), "authorization basis")
            require(utc(grant["reviewed_at"]) < utc(grant["expires_at"]), "invalid review interval")

    def authorize(self, provider, url, method, at=None):
        source = self.sources.get(url)
        require(source and source["providerId"] == provider and "pricing" in source["supports"], "wrong pricing source")
        grant = self.grants.get(url)
        require(self.providers[provider]["default"] != "BLOCKED" and grant and
                method in ("AUTO_ALLOWED", "MANUAL_ONLY") and grant["mode"] == method, "no collection grant")
        now = datetime.now(timezone.utc)
        require(utc(grant["reviewed_at"]) <= (at or now) <= now < utc(grant["expires_at"]), "expired or future authorization")
        return grant

    def eligibility(self, model):
        reasons = []
        if model.get("status") not in ("active", "preview"):
            reasons.append("lifecycle_review")
        if model.get("binding_status") != "approved" or not model.get("binding_evidence"):
            reasons.append("binding_review")
        if model.get("access_status") not in ("public", "restricted", "existing_users_only") or not model.get("access_evidence"):
            reasons.append("access_review")
        ids = [{e.get("official_model_id") for e in (model.get(k) or [])} for k in ("binding_evidence", "access_evidence")]
        if not ids[0] or ids[0] != ids[1] or len(ids[0]) != 1 or not all(ids[0]):
            reasons.append("identity_mismatch")
        for purpose in ("access", "binding"):
            for evidence in model.get(purpose + "_evidence") or []:
                source = self.sources.get(evidence.get("url"), {})
                if source.get("providerId") != model["provider_id"] or purpose not in source.get("supports", []):
                    reasons.append("wrong_" + purpose + "_source")
        records = model.get("price_records", [])
        if not records or any(not r.get("charges") or not r.get("source_refs") for r in records):
            reasons.append("incomplete_contract")
        return reasons

    def receipt(self, model, proof):
        key = identity(model)
        require(not self.eligibility(model), "identity, access, lifecycle or contract blocked: " + key)
        require(set(proof) == RECEIPT_FIELDS, "unexpected receipt fields")
        require(proof["model"] == key and proof["official_id"] == model["binding_evidence"][0]["official_model_id"]
                and proof["contract_sha256"] == contract(model), "wrong model or contract")
        require(proof["result"] == "verified" and re.fullmatch(r"[a-zA-Z0-9._-]{1,80}", proof["reviewer"]) and
                re.fullmatch(r"[a-zA-Z0-9_-]+", proof["batch_id"]), "missing review")
        stamp = utc(proof["verified_at"])
        require(stamp == utc(model["last_verified_at"]) <= utc(proof["reviewed_at"]) <= datetime.now(timezone.utc),
                "verification time mismatch")
        needed = {}
        for record in model["price_records"]:
            require(record["verification_status"] == "verified" and utc(record["verified_at"]) == stamp
                    and utc(record["checked_at"]) == utc(model["accessed_at"]), "partial or mixed record timestamps")
            for url in record["source_refs"]:
                needed.setdefault(url, {})[record["id"]] = sorted(c["id"] for c in record["charges"])
        seen = {}
        for page in proof["captures"]:
            require(set(page) == CAPTURE_FIELDS, "unsafe capture metadata")
            url = page["url"]
            at = utc(page["captured_at"])
            grant = self.authorize(model["provider_id"], url, page["method"], at)
            require(grant["public"] == "METADATA_ONLY" and page["grant_sha256"] == digest(grant)
                    and grant["source_id"] == page["source_id"], "grant mismatch")
            require(page["http_status"] == 200 and page["missing_expected"] == [] and
                    re.fullmatch("[0-9a-f]{64}", page["capture_sha256"]), "capture failed")
            require(at <= stamp and stamp == utc(model["accessed_at"]), "unbound capture time")
            require(url not in seen and url in needed and page["records"] == needed[url], "charge scope mismatch")
            seen[url] = page["captured_at"]
        require(seen and max(utc(at) for at in seen.values()) == stamp, "latest capture mismatch")
        require(set(seen) == set(needed), "missing required evidence")
        require(self.approved.get(key) == digest(proof), "unapproved receipt")
        require(re.fullmatch("[0-9a-f]{64}", proof["projection_sha256"]), "missing projection approval")
        self.projection_approvals[key] = proof["projection_sha256"]
        return seen

    def approved_urls(self, model):
        key = identity(model)
        require(key in self.approved, "missing approved receipt: " + key)
        path = self.root / GOV / "receipts" / (digest(key) + ".json")
        require(path.is_file() and not path.is_symlink(), "missing or linked receipt")
        return self.receipt(model, read(path))

    def report(self, models):
        for model in models:
            reasons = self.eligibility(model)
            for url in {u for r in model.get("price_records", []) for u in r["source_refs"]}:
                try:
                    self.authorize(model["provider_id"], url, "AUTO_ALLOWED")
                except ValueError:
                    reasons.append("no_auto_grant")
                    break
            if identity(model) not in self.approved:
                reasons.append("no_receipt")
            else:
                try:
                    self.approved_urls(model)
                except ValueError:
                    reasons.append("receipt_not_current")
            yield {"model": identity(model), "reasons": sorted(set(reasons)), "eligible": not reasons}

    def validate(self, models):
        baseline = read(self.root / GOV / "legacy-evidence.json")
        require(archive_hash(self.root) == baseline["archive"], "public evidence archive changed")
        keys = {identity(m): m for m in models}
        require(set(self.approved) <= keys.keys(), "unknown receipt model")
        receipts = self.root / GOV / "receipts"
        require({p.name for p in (self.root / GOV).iterdir()} <=
                {"receipts", "legacy-evidence.json", "source-policies.json"}, "unexpected governance file")
        require(not (self.root / GOV).is_symlink(), "linked governance directory")
        require(not receipts.is_symlink() and
                {p.name for p in receipts.glob("*")} == {digest(key) + ".json" for key in self.approved},
                "unexpected public receipt")
        allowed_dates = {}
        for model in models:
            key = identity(model)
            if baseline["models"].get(key) != legacy_price(model):
                # A separately reviewed receipt can precede its target canonical edit.
                # It does not confer any rights on the pre-edit model.
                for url, at in self.approved_urls(model).items():
                    allowed_dates.setdefault(url, set()).add(at)
        for key in self.approved:
            path = receipts / (digest(key) + ".json")
            require(not path.is_symlink() and path.is_file(), "linked approval")
            proof = read(path)
            require(proof.get("model") == key and digest(proof) == self.approved[key], "unapproved metadata")
            require(set(proof) == RECEIPT_FIELDS and all(set(page) == CAPTURE_FIELDS for page in proof["captures"]),
                    "unapproved receipt fields")
            # A pending timestamp-only verification must match the exact proposed
            # model. No free-form payloads, price edits or guessed identities.
            if legacy_price(keys[key]) == baseline["models"].get(key):
                stamp = proof["verified_at"]
                model = keys[key]
                records = [dict(r, verified_at=stamp, checked_at=stamp) for r in model.get("price_records", [])]
                proposed = dict(model, last_verified_at=stamp, accessed_at=stamp, price_records=records)
                self.receipt(proposed, proof)
        for url, source in self.sources.items():
            if baseline["sources"].get(source["sourceId"]) != observation(source):
                dates = {source.get(k) for k in ("verifiedAt", "checkedAt", "accessedAt")}
                require(len(dates) == 1 and dates <= allowed_dates.get(url, set()),
                        "unapproved shared source refresh: " + url)


def observation(source):
    return digest([source.get(k) for k in ("verifiedAt", "checkedAt", "accessedAt", "verificationStatus")])


def legacy_price(model):
    # Existing observations are grandfathered only for unchanged prices and provenance.
    return digest({k: model.get(k) for k in ("provider_id", "model_id", "pricing", "price_records",
                                           "last_verified_at", "accessed_at", "official_source_url",
                                           "official_source_urls")})


def projection_contract(row):
    return digest({k: row.get(k) for k in (
        "defaultSafe", "bindingStatus", "accessStatus", "verificationStatus",
        "sourceRefs", "officialSourceUrl", "id", "canonicalInternalId", "billingModelInternalId", "aliasTargetInternalId",
        "selectedPriceRecordId", "selectedBillingPriceRecordId", "selectedBatchPriceRecordId",
        "inputPrice", "outputPrice", "cachedInputPrice", "batchInputPrice", "batchOutputPrice",
        "priceRecords", "pricingComponents", "pricingTiers", "verifiedAt", "checkedAt",
        "verifiedSourceRefs", "checkedSourceRefs")})


def validate_projection(artifact):
    baseline = read(ROOT / GOV / "legacy-evidence.json")["projection"]
    for row in artifact["models"]:
        guard_projection(row, baseline)


def guard_projection(row, baseline=None):
    if baseline is None:
        baseline = read(ROOT / GOV / "legacy-evidence.json")["projection"]
    if baseline.get(row["id"]) == projection_contract(row):
        return
    if not row.get("verifiedAt") and not row.get("checkedAt") and not row.get("defaultSafe"):
        require(not row.get("verifiedSourceRefs") and not row.get("checkedSourceRefs"), "undated refs")
        return
    governance = Governance()
    models = read(ROOT / "data/canonical/models.json")
    key = row["canonicalInternalId"]
    model = next((m for m in models if identity(m) == key), None)
    require(model and not row.get("aliasTargetInternalId") and row.get("billingModelInternalId") in (None, key),
            "no inherited verification: " + key)
    require(row.get("bindingStatus") == model.get("binding_status") == "approved"
            and row.get("accessStatus") == model.get("access_status"), "projection identity mismatch")
    urls = governance.approved_urls(model)
    require(governance.projection_approvals[key] == projection_contract(row), "projection contract changed")
    refs = {governance.sources[url]["sourceId"] for url in urls}
    require(row["verifiedAt"] == model["last_verified_at"] and row["checkedAt"] == model["accessed_at"]
            and all(row.get(k) and set(row[k]) <= refs for k in ("verifiedSourceRefs", "checkedSourceRefs")),
            "unapproved projection evidence: " + key)


if __name__ == "__main__":
    governance = Governance()
    models = read(ROOT / "data/canonical/models.json")
    governance.validate(models)
    print(json.dumps(list(governance.report(models)), indent=2))
