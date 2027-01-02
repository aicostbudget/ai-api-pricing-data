"""Cross-check local billing evidence without implying a new provider verification."""
from collections import defaultdict
from decimal import Decimal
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


def check_projection_defaults(model, components):
    """Compare legacy scalar defaults only. Keep other periods as review evidence."""
    defaults = [c for c in components if c["calculationDefault"]]
    rates = {k: Decimal(str(v)) for k, v in model["pricing"].items()
             if isinstance(v, (int, float)) and not isinstance(v, bool)}
    actual = {c["component"]: Decimal(c["amount"]) for c in defaults}
    gov.require(defaults and len(actual) == len(defaults) and rates == actual,
                "ambiguous or mismatched projected default: " + gov.identity(model))
    peak_contract = gov.identity(model) in {"deepseek/deepseek-flash", "deepseek/deepseek-v4-pro"}
    if peak_contract:
        periods = {}
        for c in components:
            schedule = c["condition"].get("temporalCondition") or {}
            period = schedule.get("periodId")
            gov.require(period in ("peak", "off_peak") and schedule.get("timezone") == "UTC"
                        and schedule.get("selectionBasis") == "request_time"
                        and c["calculationDefault"] is (period == "peak"), "wrong peak selection")
            periods[period, c["component"]] = Decimal(c["amount"])
        expected = {(period, name): rate / divisor for name, rate in rates.items()
                    for period, divisor in (("peak", 1), ("off_peak", 2))}
        gov.require(len(periods) == len(components) and periods == expected, "peak contract drift")
    for c in components:
        gov.require(c["currency"] == model["pricing"]["currency"] == "USD"
                    and c["unit"] == "per_1m_tokens" and model["pricing"]["unit"] == "1M tokens"
                    and c["condition"]["processingMode"] == "standard",
                    "incompatible projected billing unit or mode")
        field = "output_modality" if c["component"] == "output" else "input_modality"
        modality = model.get(field, "text" if peak_contract else None)
        gov.require(modality and (not peak_contract or modality == "text"), "unknown modality")
        gov.require(c["modality"] == modality, "incompatible projected modality")


def review_scope(model, row, audit):
    """Preserve the distinction between projection evidence and canonical approval."""
    records = model.get("price_records") or []
    differences = [
        dict(record=r["id"], status=r["pricing_status"], verified=r["verified_at"],
             checked=r["checked_at"])
        for r in records if r["verified_at"] != model.get("last_verified_at")
        or r["checked_at"] != model.get("accessed_at")
    ]
    scope = dict(model_verified=model.get("last_verified_at"), model_checked=model.get("accessed_at"),
                 projection_verified=row["verifiedAt"], different_dates=differences,
                 projection_sha256=gov.projection_contract(row))
    if not records:
        check_projection_defaults(model, row["pricingComponents"])
        # Only a review attachment. Never feed projected IDs into a canonical receipt.
        scope["projection_only"] = dict(records=row["priceRecords"], charges=row["pricingComponents"])
    scope["required_records"] = {
        url: {r["id"]: sorted(c["id"] for c in r["charges"])
              for r in records if url in r["source_refs"]}
        for url in sorted({u for r in records for u in r["source_refs"]})
    }
    if audit["binding"] != "approved" or audit["access"] == "unknown":
        scope["review"] = "IDENTITY_AND_ACCESS"
    elif not records:
        scope["review"] = "CANONICAL_CONTRACT"
    elif "timestamp_difference" in audit["gaps"]:
        scope["review"] = "TIMESTAMP_CONFLICT"
    elif differences:
        scope["review"] = "SEPARATE_PERIODS"
    elif audit["gaps"]:
        scope["review"] = "CONTRACT_REVIEW"
    else:
        scope["review"] = "SOURCE_AUTHORIZATION"
    return scope
