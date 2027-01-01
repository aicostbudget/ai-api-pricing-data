"""Cross-check local billing evidence without implying a new provider verification."""
from collections import defaultdict
import hashlib
import json

if __package__:
    from . import source_governance as gov
    from .generate_pricing_v2_preview import build_declarative_price_records
    from .generate_website_projection_v2 import project_pricing_component
else:
    import source_governance as gov
    from generate_pricing_v2_preview import build_declarative_price_records
    from generate_website_projection_v2 import project_pricing_component


def inventory(policy):
    grouped = defaultdict(dict)
    seen = set()
    for price in gov.read(gov.ROOT / "data/pricing-v2-preview/prices.json"):
        key = price["pricingId"]
        gov.require(key not in seen, "duplicate price: " + key)
        seen.add(key)
        grouped[price["modelInternalId"]][key] = price
    return grouped, {url: s["sourceId"] for url, s in policy.sources.items()}


def audit(model, row, prices, refs, policy):
    key = gov.identity(model)
    provider = model["provider_id"]
    urls = {v: k for k, v in refs.items()}
    gov.require(len(urls) == len(refs) and row["canonicalInternalId"] == key, "ambiguous identity")
    gov.require(row["bindingStatus"] == (model.get("binding_status") or "unresolved")
                and row["accessStatus"] == (model.get("access_status") or "unknown"),
                "access or binding drift: " + key)
    issues = policy.eligibility(model)
    if row["verifiedAt"] != model.get("last_verified_at"):
        issues.append("timestamp_difference")
    evidence = defaultdict(set)
    ids = set()
    for purpose in ("access", "binding"):
        original = model.get(purpose + "_evidence") or []
        expected = sorted((x["official_model_id"], refs[x["url"]]) for x in original)
        actual = sorted((x["officialModelId"], x["sourceRef"]) for x in row[purpose + "Evidence"] or [])
        gov.require(expected == actual, "identity evidence drift: " + key)
        for official, ref in expected:
            ids.add(official)
            evidence[urls[ref]].add(purpose)
    declared = build_declarative_price_records(key, model, None, refs)
    for record in declared:
        source = prices[record["pricingId"]]
        gov.require(all(record.get(k) == source.get(k) for k in set(record) | set(source)
                        if k != "sourceDatasetIds"), "canonical price drift: " + key)
    current = {i: p for i, p in prices.items() if p.get("pricingStatus") != "historical"}
    if declared:
        gov.require(set(current) <= {r["pricingId"] for r in declared}, "undeclared price: " + key)
    records = row["priceRecords"]
    gov.require(current and sorted(current) == sorted(r["pricingId"] for r in records),
                "price coverage drift: " + key)
    components = []
    for record in records:
        price = current[record["pricingId"]]
        gov.require(price["modelInternalId"] == key and price["verificationStatus"] == "verified"
                    and price["charges"] and price["sourceRefs"], "incomplete price: " + key)
        expected = {k: price.get(k) for k in ("pricingId", "processingMode", "contextClass", "pricingStatus",
                    "effectiveFrom", "effectiveUntil", "verificationStatus", "checkedAt", "verifiedAt")}
        expected.update(calculationDefault=price.get("calculationDefault") is True,
                        sourceRefs=sorted(price["sourceRefs"]))
        if price.get("promotion"):
            expected["promotion"] = price["promotion"]
        gov.require(expected == record, "projected terms drift: " + key)
        supported = False
        for ref in price["sourceRefs"]:
            url = urls[ref]
            source = policy.sources[url]
            gov.require(source["providerId"] == provider and source["verificationStatus"] == "verified",
                        "untrusted source: " + key)
            pricing = "pricing" in source["supports"]
            evidence[url].add("pricing" if pricing else "supplemental")
            supported |= pricing
        gov.require(supported, "no pricing authority: " + key)
        components.extend(project_pricing_component(price, charge) for charge in price["charges"])
    def order(c):
        return c["pricingId"], c["chargeId"]
    gov.require(len(set(map(order, components))) == len(components)
                and sorted(components, key=order) == sorted(row["pricingComponents"], key=order),
                "component drift: " + key)
    return dict(binding=row["bindingStatus"], access=row["accessStatus"], official_ids=sorted(ids),
                gaps=issues, evidence={u: sorted(v) for u, v in sorted(evidence.items())},
                pricing_ids=sorted(current), components=len(components),
                v2_sha256=hashlib.sha256(json.dumps(current, sort_keys=True).encode()).hexdigest())
