"""Offline freshness census. Never fetch sources, issue receipts or move verification dates."""
from collections import Counter, defaultdict
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path

if __package__:
    from . import source_governance as gov, freshness_contract
else:
    import source_governance as gov, freshness_contract

UNDATED = {
    "anthropic/claude-opus-4.1": ("retired", "partially_verified", "HISTORICAL_REFERENCE"),
    "anthropic/claude-sonnet-4": ("retired", "partially_verified", "HISTORICAL_REFERENCE"),
    "openai/gpt-4.1": ("deprecated", "review_required", "REVIEW_REQUIRED"),
    "openai/gpt-4.1-mini": ("legacy", "review_required", "REVIEW_REQUIRED"),
    "openai/gpt-4.1-nano": ("retired", "review_required", "HISTORICAL_REFERENCE"),
}


def age_status(value, now):
    if not value:
        return "NOT_PROVEN"
    age = now - gov.utc(value)
    gov.require(age >= timedelta(), "future verification timestamp")
    for hours, status in ((48, "FRESH"), (60, "DUE"), (72, "WARNING")):
        if age <= timedelta(hours=hours):
            return status
    return "STALE"


def check_undated(records, rows):
    missing = {}
    for item in records:
        if item.get("last_verified_at") is not None:
            continue
        key = gov.identity(item)
        row = rows.get(key)
        gov.require(key in UNDATED and key not in missing and row and row["defaultSafe"] is False
                    and row["verifiedAt"] is None and not row.get("verifiedSourceRefs")
                    and not row.get("selectedPriceRecordId"), "unsafe undated record: " + key)
        missing[key] = (item["status"], item["verification_status"], row["governanceClass"])
    gov.require(missing == UNDATED, "undated historical contract changed")


def grant_mode(policy, provider, url):
    if policy.grants.get(url, {}).get("mode") == "BLOCKED":
        return "BLOCKED"
    for mode in ("AUTO_ALLOWED", "MANUAL_ONLY"):
        try:
            policy.authorize(provider, url, mode)
            return mode
        except ValueError:
            pass
    return "BLOCKED" if policy.providers[provider]["default"] == "BLOCKED" else "NO_GRANT"


def scan(now):
    policy = gov.Governance()
    models = gov.read(gov.ROOT / "data/canonical/models.json")
    gov.require(models and len({gov.identity(m) for m in models}) == len(models), "empty or duplicate inventory")
    policy.validate(models)
    projection = gov.read(gov.ROOT / "data/pricing-v2-preview/generated/model-pricing.v2.json")
    gov.validate_projection(projection)
    rows = {r["canonicalInternalId"]: r for r in projection["models"]}
    check_undated(gov.read(gov.ROOT / "huggingface/prices.json")["records"], rows)
    batches = defaultdict(list)
    items = []
    prices, refs = freshness_contract.inventory(policy)
    priority = defaultdict(dict)
    canonical = {gov.identity(m) for m in models}
    extra = sorted(k for k, r in rows.items() if r["defaultSafe"] and k not in canonical)
    for m, result in zip(models, policy.report(models), strict=True):
        key = gov.identity(m)
        row = rows.get(key, {})
        status = age_status(m.get("last_verified_at"), now)
        active = m["status"] != "retired"
        records = m.get("price_records") or []
        sources = sorted({url for r in records for url in r.get("source_refs", [])})
        modes = {u: grant_mode(policy, m["provider_id"], u) for u in sources}
        eligible = active and bool(sources) and not policy.eligibility(m) and set(modes.values()) == {"AUTO_ALLOWED"}
        audit = None
        if row.get("defaultSafe"):
            audit = freshness_contract.audit(m, row, prices[key], refs, policy)
            for url, purposes in audit["evidence"].items():
                mode = grant_mode(policy, m["provider_id"], url)
                priority[(m["provider_id"], url, mode)][key] = purposes
                if mode != "AUTO_ALLOWED":
                    eligible = False
            audit["receipt_scope"] = freshness_contract.review_scope(m, row, audit)
            if audit["gaps"] or audit["receipt_scope"]["different_dates"]:
                eligible = False
        deadline = (m.get("lifecycle") or {}).get("retirement_date")
        due = bool(active and deadline and deadline <= (now + timedelta(hours=72)).date().isoformat())
        if active:
            for url in sources:
                batches[(m["provider_id"], url, modes[url])].append(key)
        items.append({**result, "local_contract": audit, "lifecycle": m["status"], "last_verified_at": m.get("last_verified_at"),
                      "age": status, "default_safe": row.get("defaultSafe") is True,
                      "retirement": deadline, "lifecycle_review_due": due, "auto_collection": eligible,
                      "records": len(records), "charges": sum(len(r["charges"]) for r in records),
                      "contract_sha256": gov.contract(m), "sources": modes,
                      "action": "HISTORY" if not active else "BLOCKED" if policy.providers[m["provider_id"]]["default"] == "BLOCKED"
                      else "SOURCE_REVIEW" if not sources else "AUTO_CANDIDATE" if eligible else "MANUAL_REVIEW"})
    items.sort(key=lambda i: (i["action"] == "HISTORY", not i["default_safe"], not i["lifecycle_review_due"], i["last_verified_at"] or "", i["model"]))
    return {"projection_only_defaults": extra,
            "priority_sources": [dict(provider=k[0], url=k[1], permission=k[2], purposes=v,
                                      source_id=policy.sources[k[1]]["sourceId"],
                                      basis=policy.grants.get(k[1], policy.providers[k[0]])["basis"],
                                      grant_sha256=gov.digest(policy.grants[k[1]]) if k[1] in policy.grants else None)
                                 for k, v in sorted(priority.items())],
            "scanned_at": now.isoformat(), "items": items,
            "batches": [dict(provider=k[0], url=k[1], permission=k[2], models=sorted(v)) for k, v in sorted(batches.items())]}


def summary(report):
    items = report["items"]
    queue = [r for r in items if r["action"] != "HISTORY" and
             (r["age"] != "FRESH" or r["lifecycle_review_due"] or (r["default_safe"] and (r["reasons"] or r["local_contract"]["gaps"])))]
    lines = ["# Freshness Report", "", "Offline inventory only. No verification dates were refreshed.",
             f"Models: {len(items)}. Review queue: {len(queue)}. See the run artifact for exact timestamps and source groups.", ""]
    extra = report["projection_only_defaults"]
    lines.append(f"Default quotes in canonical inventory: {sum(i['default_safe'] for i in items)}. "
                 f"Priority source groups: {len(report['priority_sources'])}.")
    modes = Counter(s["permission"] for s in report["priority_sources"])
    reviews = Counter(i["local_contract"]["receipt_scope"]["review"] for i in items if i["default_safe"])
    lines.append("Source permissions: " + json.dumps(modes, sort_keys=True))
    lines.append("Receipt preflight (no new approvals): " + json.dumps(reviews, sort_keys=True))
    lines.extend(f"- {k} | projection-only default | separate evidence required" for k in extra)
    lines.extend(f"- {r['model']} | {r['age']} | {r['action']} | retirement {r['retirement'] or 'unspecified'}"
                 for r in queue)
    return "\n".join(lines) + "\n", bool(queue or extra)


if __name__ == "__main__":
    report = scan(datetime.now(timezone.utc))
    body, needs_review = summary(report)
    Path("freshness-queue.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    Path("freshness-report.md").write_text(body, encoding="utf-8")
    print(Counter(r["age"] for r in report["items"]), Counter(r["action"] for r in report["items"]))
    print("batches", len(report["batches"]))
    import os
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            print("review=" + str(needs_review).lower(), file=out)
