from __future__ import annotations

import argparse
import re
try:
    from access_metadata import canonical_facts, validate_facts, resolve_authoritative_facts, register_sources, project_facts, resolve_projection_metadata, validate_projected_metadata
except ModuleNotFoundError:
    from scripts.access_metadata import canonical_facts, validate_facts, resolve_authoritative_facts, register_sources, project_facts, resolve_projection_metadata, validate_projected_metadata

import json
import os
import subprocess
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

try:
    from lib import ROOT
except ModuleNotFoundError:
    from scripts.lib import ROOT

PREVIEW = ROOT / "data" / "pricing-v2-preview"
ARTIFACT = PREVIEW / "generated" / "model-pricing.v2.json"
COMPATIBILITY_PREVIEW = PREVIEW / "generated" / "model-pricing.website-preview.json"
CONVERGENCE_REPORT = PREVIEW / "convergence-report.json"
REPORT = PREVIEW / "phase4a-website-projection-report.json"
SAFE_PRICE_RECONCILIATION = PREVIEW / "phase4a-5-safe-price-record-reconciliation.json"
PROJECTION_ROW_RECONCILIATION = PREVIEW / "phase4a-5-projection-row-reconciliation.json"
UNSAFE_DIFFERENCE_AUDIT = PREVIEW / "phase4a-5-unsafe-difference-audit.json"
CONTEXT_WINDOW_AUDIT = PREVIEW / "phase4a-5-context-window-audit.json"

DEFAULT_GENERATED_AT = "2026-08-31T17:11:59Z"
DEFAULT_EFFECTIVE_AT = "2026-08-31T17:11:58Z"
PROJECTION_SCHEMA_VERSION = "website-pricing-projection-v2.phase4a"
WEBSITE_ROW_REQUIRED_FIELDS = ("id", "inputPrice", "cachedInputPrice", "outputPrice")
DEFAULT_SELECTION_RULE = [
    "current_effective_utc",
    "verified",
    "standard",
    "text",
    "default_context_class",
]
GOVERNANCE_CLASSES = {
    "VERIFIED_CANONICAL",
    "VERIFIED_PROJECTION",
    "PROJECTED_IDENTITY",
    "COMPATIBILITY_FALLBACK",
    "HISTORICAL_REFERENCE",
    "EXCLUDED",
    "REVIEW_REQUIRED",
}
PUBLIC_EXPOSURES = {"public", "excluded", "alias_only"}
PRICING_COMPONENTS = {
    "input",
    "cached_input",
    "cache_read",
    "cache_write",
    "cache_write_5m",
    "cache_write_1h",
    "cache_write_12h",
    "output",
    "storage",
    "request",
    "tool_call",
    "grounding",
    "document_page",
    "session_duration",
}


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_website_rows(path: Path) -> list[dict[str, Any]]:
    rows = read_json(path)
    if not isinstance(rows, list):
        raise ValueError(f"Website dataset must be a JSON array: {path}")
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"Website dataset row {index} must be an object: {path}")
        if "cachedInputPrice" not in row:
            row["cachedInputPrice"] = None
        missing = [field for field in WEBSITE_ROW_REQUIRED_FIELDS if field not in row]
        if missing:
            raise ValueError(f"Website dataset row {index} missing required fields {missing}: {path}")
    return rows

def load_governance_inputs() -> tuple[dict[str, str], dict[str, list[str]]]:
    dispositions = read_json(PREVIEW / "candidate-disposition-map.json")
    phase26 = read_json(PREVIEW / "phase2-6-p0-resolution.json")
    # The Phase 2.6 decisions are a frozen audit. A model that later gained verified canonical
    # price records (OpenAI gpt-5 and o3 model pages, 2026-11-06) is no longer excluded by them.
    canonical = read_json(ROOT / "data" / "canonical" / "models.json")
    later_verified = {
        f"{model['provider_id']}/{model['model_id']}"
        for model in canonical
        if any(record.get("verification_status") == "verified" for record in model.get("price_records") or [])
    }
    excluded_reasons = {
        decision["modelInternalId"]: decision["blockerReason"]
        for decision in phase26["perModelDecisions"]
        if decision["finalAction"] == "exclude_from_default"
        and decision["modelInternalId"] not in later_verified
    }
    merged_sources: dict[str, list[str]] = {}
    for disposition in dispositions:
        if disposition["disposition"] != "merged_duplicate":
            continue
        merged_sources.setdefault(disposition["mergeTarget"], []).append(disposition["candidateId"])
    return excluded_reasons, {key: sorted(value) for key, value in merged_sources.items()}


def atomic_write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, indent=2, sort_keys=True) + "\n"
    temp_path = path.with_name(f"{path.name}.tmp")
    temp_path.write_text(payload, encoding="utf-8", newline="\n")
    try:
        os.replace(temp_path, path)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def parse_effective_at(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def parse_decimal(value: str | None) -> int | float | None:
    if value is None:
        return None
    decimal = Decimal(value)
    if decimal == decimal.to_integral_value():
        return int(decimal)
    return float(decimal)


def source_timestamp(source: dict[str, Any], field: str) -> str | None:
    value = source.get(field)
    return value if isinstance(value, str) and value else None


def latest_timestamp(values: list[str | None]) -> str | None:
    present = sorted(value for value in values if value)
    return present[-1] if present else None


def source_refs_at_timestamp(
    refs: list[str],
    sources_by_id: dict[str, dict[str, Any]],
    field: str,
    timestamp: str | None,
) -> list[str]:
    if timestamp is None:
        return []
    return sorted(
        ref
        for ref in refs
        if ref in sources_by_id and source_timestamp(sources_by_id[ref], field) == timestamp
    )


def current_effective(price: dict[str, Any], effective_at: datetime) -> bool:
    if price.get("pricingStatus", "current") not in {"current", "future"}:
        return False
    if price["effectiveFrom"]:
        start = price["effectiveFrom"]
        if "T" in start:
            if effective_at < parse_effective_at(start):
                return False
        elif effective_at.date() < datetime.fromisoformat(start).date():
            return False
    if price["effectiveUntil"]:
        end = price["effectiveUntil"]
        if "T" in end:
            if effective_at >= parse_effective_at(end):
                return False
        elif effective_at.date() > datetime.fromisoformat(end).date():
            return False
    return True


def charge_amount(
    price: dict[str, Any] | None,
    component: str,
    modality: str = "text",
    allow_single_modality_fallback: bool = True,
) -> int | float | None:
    if price is None:
        return None
    components = {component}
    if component == "cached_input":
        components.add("cache_read")
    candidates = [
        charge
        for charge in price["charges"]
        if charge["component"] in components
        and charge["unit"] == "per_1m_tokens"
        and charge.get("alternativeGroup") is None
        and charge.get("optionalFeature") is None
    ]
    exact = next((charge for charge in candidates if charge["modality"] == modality), None)
    if exact is not None:
        return parse_decimal(exact["amount"])
    if allow_single_modality_fallback and len(candidates) == 1:
        return parse_decimal(candidates[0]["amount"])
    return None


def has_text_input_output(price: dict[str, Any]) -> bool:
    return (
        charge_amount(price, "input") is not None
        and charge_amount(price, "output", allow_single_modality_fallback=False) is not None
    )


def select_price(
    prices_by_model: dict[str, list[dict[str, Any]]],
    model_internal_id: str,
    effective_at: datetime,
    verified_price_by_id: dict[str, dict[str, Any]],
    processing_mode: str = "standard",
) -> dict[str, Any] | None:
    candidates = [
        price
        for price in prices_by_model.get(model_internal_id, [])
        if price["processingMode"] == processing_mode
        and price["contextClass"] == "short"
        and (price["verificationStatus"] == "verified" or price["pricingId"] in verified_price_by_id)
        and current_effective(price, effective_at)
        and has_text_input_output(price)
    ]
    candidates.sort(
        key=lambda price: (
            price["effectiveFrom"] or "0000-00-00",
            price["calculationDefault"],
            price["pricingId"],
        ),
        reverse=True,
    )
    return candidates[0] if candidates else None


def select_structured_price(
    prices_by_model: dict[str, list[dict[str, Any]]],
    model_internal_id: str,
    effective_at: datetime,
    verified_price_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    candidates = [
        price
        for price in prices_by_model.get(model_internal_id, [])
        if price["processingMode"] == "standard"
        and (price["verificationStatus"] == "verified" or price["pricingId"] in verified_price_by_id)
        and current_effective(price, effective_at)
        # Structured: a non-token unit, or token-priced non-text output (TTS audio) the text scalars can't hold.
        and any(
            charge["unit"] != "per_1m_tokens" or (charge["component"] == "output" and charge["modality"] != "text")
            for charge in price["charges"]
        )
    ]
    candidates.sort(
        key=lambda price: (price["effectiveFrom"] or "0000-00-00", price["pricingId"]),
        reverse=True,
    )
    return candidates[0] if candidates else None


def display_status(
    identity: dict[str, Any],
    model: dict[str, Any] | None,
    website_row: dict[str, Any] | None,
) -> str:
    if identity.get("lifecycleConflict"):
        return "legacy"
    lifecycle = identity["lifecycleStatus"]
    release = identity["releaseStage"]
    if lifecycle == "retired":
        return "retired"
    if lifecycle == "deprecated":
        return "legacy"
    if release == "preview":
        return "preview"
    if release == "specialized":
        return "specialized"
    if model and model.get("availability") == "Limited availability":
        return "limited"
    if website_row and website_row.get("status") == "active":
        return "active"
    return "latest"


def source_urls(source_refs: list[str], sources_by_id: dict[str, dict[str, Any]]) -> list[str]:
    return [sources_by_id[source_ref]["url"] for source_ref in source_refs if source_ref in sources_by_id]


def project_cache_eligibility(
    model: dict[str, Any] | None,
    sources_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    eligibility = (model or {}).get("cacheEligibility")
    if eligibility is None:
        return None

    required = {
        "minimumCacheablePrefixTokens",
        "verificationStatus",
        "checkedAt",
        "verifiedAt",
        "sourceRefs",
    }
    if set(eligibility) != required:
        raise ValueError(f"cacheEligibility has unsupported fields: {(model or {}).get('internalId')}")
    minimum_tokens = eligibility["minimumCacheablePrefixTokens"]
    if isinstance(minimum_tokens, bool) or not isinstance(minimum_tokens, int) or minimum_tokens < 0:
        raise ValueError(f"cacheEligibility minimum must be a non-negative integer: {(model or {}).get('internalId')}")
    refs = sorted(eligibility["sourceRefs"])
    if not refs or len(refs) != len(set(refs)) or any(ref not in sources_by_id for ref in refs):
        raise ValueError(f"cacheEligibility requires known unique source refs: {(model or {}).get('internalId')}")
    if any(sources_by_id[ref]["providerId"] != (model or {}).get("providerId") for ref in refs):
        raise ValueError(f"cacheEligibility source provider mismatch: {(model or {}).get('internalId')}")
    if eligibility["verificationStatus"] == "verified" and any(
        sources_by_id[ref]["verificationStatus"] != "verified" for ref in refs
    ):
        raise ValueError(f"verified cacheEligibility requires verified sources: {(model or {}).get('internalId')}")
    urls = source_urls(refs, sources_by_id)
    if any(not url.startswith("https://") for url in urls):
        raise ValueError(f"cacheEligibility requires public HTTPS sources: {(model or {}).get('internalId')}")
    parse_effective_at(eligibility["checkedAt"])
    parse_effective_at(eligibility["verifiedAt"])
    return {
        **eligibility,
        "sourceRefs": refs,
        "sourceUrls": urls,
    }


def project_conditional_usage_allowances(
    model: dict[str, Any] | None,
    sources_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]] | None:
    allowances = (model or {}).get("conditionalUsageAllowances")
    if allowances is None:
        return None
    if not isinstance(allowances, list) or not allowances:
        raise ValueError(f"conditionalUsageAllowances must be a non-empty array: {(model or {}).get('internalId')}")
    projected = []
    for allowance in allowances:
        refs = sorted(allowance["sourceRefs"])
        if not refs or len(refs) != len(set(refs)) or any(ref not in sources_by_id for ref in refs):
            raise ValueError(f"conditional usage allowance requires known unique source refs: {(model or {}).get('internalId')}")
        if any(sources_by_id[ref]["providerId"] != (model or {}).get("providerId") for ref in refs):
            raise ValueError(f"conditional usage allowance source provider mismatch: {(model or {}).get('internalId')}")
        urls = source_urls(refs, sources_by_id)
        if any(not url.startswith("https://") for url in urls):
            raise ValueError(f"conditional usage allowance requires public HTTPS sources: {(model or {}).get('internalId')}")
        parse_effective_at(allowance["checkedAt"])
        parse_effective_at(allowance["verifiedAt"])
        projected.append({**allowance, "sourceRefs": refs, "sourceUrls": urls})
    return projected


def project_cache_lifetime_modes(
    model: dict[str, Any] | None,
    sources_by_id: dict[str, dict[str, Any]],
    available_write_components: set[str] | None = None,
) -> list[dict[str, Any]] | None:
    modes = (model or {}).get("cacheLifetimeModes")
    if modes is None:
        return None
    if not isinstance(modes, list) or not modes:
        raise ValueError(f"cacheLifetimeModes must be a non-empty array: {(model or {}).get('internalId')}")
    projected = []
    seen_components = set()
    required = {
        "activationBehavior", "isDefault", "userSelectable",
        "cacheWriteComponent", "minimumLifetimeSeconds", "renewalBehavior",
        "verificationStatus", "checkedAt", "verifiedAt", "sourceRefs",
    }
    for mode in modes:
        if not isinstance(mode, dict) or set(mode) != required:
            raise ValueError(f"cacheLifetimeModes has unsupported fields: {(model or {}).get('internalId')}")
        component = mode["cacheWriteComponent"]
        if component not in {"cache_write", "cache_write_5m", "cache_write_1h", "cache_write_12h"} or component in seen_components:
            raise ValueError(f"cacheLifetimeModes component is invalid or duplicated: {(model or {}).get('internalId')}")
        seen_components.add(component)
        activation = mode["activationBehavior"]
        if activation not in {"provider_automatic", "request_configured"}:
            raise ValueError(f"cache activation behavior is invalid: {(model or {}).get('internalId')}")
        if not isinstance(mode["userSelectable"], bool) or not isinstance(mode["isDefault"], bool):
            raise ValueError(f"cache selection behavior is invalid: {(model or {}).get('internalId')}")
        if activation == "provider_automatic" and mode["userSelectable"]:
            raise ValueError(f"provider automatic cache mode cannot be user-selectable: {(model or {}).get('internalId')}")
        duration = mode["minimumLifetimeSeconds"]
        if isinstance(duration, bool) or not isinstance(duration, int) or duration <= 0:
            raise ValueError(f"cache lifetime must be a positive integer: {(model or {}).get('internalId')}")
        expected_duration = {"cache_write_5m": 300, "cache_write_1h": 3600, "cache_write_12h": 43200}.get(component)
        if expected_duration is not None and duration != expected_duration:
            raise ValueError(f"cache lifetime does not match write component: {(model or {}).get('internalId')}")
        if mode["renewalBehavior"] != "refresh_on_reuse" or mode["verificationStatus"] != "verified":
            raise ValueError(f"cache lifetime renewal/evidence is not verified: {(model or {}).get('internalId')}")
        refs = sorted(mode["sourceRefs"])
        if not refs or len(refs) != len(set(refs)) or any(ref not in sources_by_id for ref in refs):
            raise ValueError(f"cache lifetime requires known unique source refs: {(model or {}).get('internalId')}")
        if any(sources_by_id[ref]["providerId"] != (model or {}).get("providerId") for ref in refs):
            raise ValueError(f"cache lifetime source provider mismatch: {(model or {}).get('internalId')}")
        if any(sources_by_id[ref]["verificationStatus"] != "verified" for ref in refs):
            raise ValueError(f"verified cache lifetime requires verified sources: {(model or {}).get('internalId')}")
        urls = source_urls(refs, sources_by_id)
        if any(not url.startswith("https://") for url in urls):
            raise ValueError(f"cache lifetime requires public HTTPS sources: {(model or {}).get('internalId')}")
        parse_effective_at(mode["checkedAt"])
        parse_effective_at(mode["verifiedAt"])
        if available_write_components is None or component in available_write_components:
            projected.append({**mode, "sourceRefs": refs, "sourceUrls": urls})
    if projected and sum(1 for mode in projected if mode["isDefault"]) != 1:
        raise ValueError(f"projected cache modes require exactly one default: {(model or {}).get('internalId')}")
    return projected or None

def source_evidence_role(source: dict[str, Any]) -> str:
    """Classify official evidence by purpose, never by lexical URL order."""
    path_tokens = {
        token
        for token in urlsplit(source.get("url", "")).path.lower().replace(".", "-").split("/")
        if token
    }
    source_type = source.get("sourceType")
    supports = set(source.get("supports", []))
    if "model-vault" in path_tokens and path_tokens & {"pricing", "pricing-md", "prices"}:
        # Instance deployment tariffs are distinct from public API model prices.
        return "deployment_pricing"
    if path_tokens & {"pricing", "pricing-md", "prices"}:
        return "direct_pricing"
    if source_type in {"official_model_page", "official_model_docs"} or "reference" in path_tokens:
        return "model_detail"
    if path_tokens & {"changelog", "release", "releases", "release-notes"}:
        return "release_note"
    if path_tokens & {"blog", "news", "announcement", "announcements"}:
        return "announcement"
    if "pricing" in supports:
        return "pricing_support"
    return "general_documentation"


SOURCE_EVIDENCE_PRIORITY = {
    "direct_pricing": 5,
    "model_detail": 4,
    "deployment_pricing": 3,
    "pricing_support": 3,
    "release_note": 2,
    "announcement": 1,
    "general_documentation": 0,
}


def select_official_source_url(
    refs: list[str],
    sources_by_id: dict[str, dict[str, Any]],
    *,
    existing_url: str | None,
    price_source_refs: list[str],
    public_official_url: str | None,
    website_official_url: str | None,
) -> str | None:
    candidates = [sources_by_id[ref] for ref in refs if ref in sources_by_id]
    urls = {source["url"] for source in candidates}
    if existing_url in urls:
        return existing_url
    if not candidates:
        return None

    price_refs = set(price_source_refs)

    def semantic_score(source: dict[str, Any]) -> tuple[int, int, int, int, int, str, str]:
        return (
            int(source.get("sourceId") in price_refs),
            SOURCE_EVIDENCE_PRIORITY[source_evidence_role(source)],
            int(source.get("url") == public_official_url),
            int(source.get("url") == website_official_url),
            # A page bound to this model beats a catalog page several models share
            # (Alibaba's model-pricing overview vs each model's own page).
            int("binding" in source.get("supports", [])),
            source_timestamp(source, "verifiedAt") or "",
            source_timestamp(source, "checkedAt") or "",
        )

    best_score = max(semantic_score(source) for source in candidates)
    winners = [source for source in candidates if semantic_score(source) == best_score]
    winner_urls = {source["url"] for source in winners}
    if len(winner_urls) != 1:
        raise ValueError(
            "ambiguous official source candidates without semantic priority: "
            + ", ".join(sorted(winner_urls))
        )
    return winners[0]["url"]


def price_source_refs(identity: dict[str, Any], price: dict[str, Any] | None) -> list[str]:
    refs = list(identity.get("sourceRefs", []))
    if price is not None:
        refs.extend(price.get("sourceRefs", []))
    return sorted(set(refs))


def format_context_window(tokens: int) -> str:
    if tokens % 1_000_000 == 0:
        return f"{tokens // 1_000_000}M"
    if tokens % 1_000 == 0:
        return f"{tokens // 1_000}K"
    return f"{tokens:,}"


def website_id_for(identity: dict[str, Any]) -> str:
    website_ids = identity.get("websiteIds") or []
    return website_ids[0] if website_ids else identity["canonicalOfficialId"]


def legacy_grok_history(website_rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    grok = next((row for row in website_rows if row.get("id") == "grok-3"), None)
    if not grok:
        return None
    return {
        "inputPrice": grok.get("historicalInputPrice"),
        "cachedInputPrice": None,
        "outputPrice": grok.get("historicalOutputPrice"),
        "contextWindow": grok.get("historicalContextWindow"),
        "pricingBasis": grok.get("historicalPricingBasis"),
        "source": "read_only_website_legacy_metadata",
        "currentCalculationEligible": False,
    }


def public_dataset_v15_compatible(row: dict[str, Any]) -> bool:
    components = row.get("pricingComponents", [])
    if any(component.get("condition", {}).get("configuration") is not None for component in components):
        return False
    return True


_HOSTED_LISTING_CACHE: dict[tuple[str, int], frozenset[str]] = {}


def hosted_listing_ids() -> frozenset[str]:
    """Canonical rows that are a cloud platform's listing of another provider's model."""
    path = ROOT / "data" / "canonical" / "models.json"
    key = (str(path), path.stat().st_mtime_ns)
    if key not in _HOSTED_LISTING_CACHE:
        _HOSTED_LISTING_CACHE.clear()
        _HOSTED_LISTING_CACHE[key] = frozenset(
            f"{model['provider_id']}/{model['model_id']}"
            for model in read_json(path)
            if model.get("hosted_model")
        )
    return _HOSTED_LISTING_CACHE[key]


def governance_metadata(
    identity: dict[str, Any],
    row: dict[str, Any],
    website_row: dict[str, Any] | None,
    excluded_reasons: dict[str, str],
    merged_sources: dict[str, list[str]],
) -> dict[str, Any]:
    internal_id = identity["internalId"]
    source_candidates = [internal_id, *merged_sources.get(internal_id, [])]
    details = None

    if internal_id in hosted_listing_ids():
        retired = identity["lifecycleStatus"] == "retired"
        governance_class = "HISTORICAL_REFERENCE" if retired else "PROJECTED_IDENTITY"
        reason = "cloud_platform_listing_deferred_from_public_dataset"
        details = (
            "Retired cloud platform listing of another provider's model; its last published rates are kept as a "
            "historical reference."
            if retired else
            "Cloud platform listing of another provider's model; compared on the Website, not a separate public model."
        )
        pricing_source = "canonical_verified_structured_price"
        public_exposure = "excluded"
    elif internal_id in excluded_reasons:
        governance_class = "EXCLUDED"
        reason = "official_price_incomplete_excluded_from_public_projection"
        details = excluded_reasons[internal_id]
        pricing_source = "none"
        public_exposure = "excluded"
    elif (
        row.get("pricingComponents")
        and not public_dataset_v15_compatible(row)
        and identity["lifecycleStatus"] == "retired"
        and identity.get("billingModelInternalId")
    ):
        # A retired slug that redirects bills at its target, like retired token models; its own
        # configuration-priced components stay deferred from the public Dataset 1.5 contract.
        governance_class = "HISTORICAL_REFERENCE"
        reason = "retired_identity_redirects_to_current_billing"
        details = identity.get("routingDetails", {}).get("semantics") or (
            "Retired slug billed at its redirect target; its configuration-priced components cannot be "
            "represented losslessly by the current public Dataset 1.5 contract."
        )
        pricing_source = "redirected_verified_billing"
        public_exposure = "excluded"
    elif row.get("pricingComponents") and not public_dataset_v15_compatible(row):
        governance_class = "PROJECTED_IDENTITY"
        reason = "internal_structured_pricing_deferred_from_public_dataset"
        details = "Structured pricing cannot be represented losslessly by the current public Dataset 1.5 contract."
        pricing_source = "canonical_verified_structured_price"
        public_exposure = "excluded"
    elif identity["identityType"] == "alias":
        governance_class = "PROJECTED_IDENTITY"
        reason = "compatibility_alias_not_public_distribution"
        details = identity.get("routingDetails", {}).get("semantics")
        pricing_source = "target_projection"
        public_exposure = "alias_only"
    elif (
        identity["lifecycleStatus"] in {"deprecated", "retired"}
        and not row.get("pricingComponents")
        and not row.get("selectedPriceRecordId")
        and website_row is None
    ):
        governance_class = "HISTORICAL_REFERENCE" if identity["lifecycleStatus"] == "retired" else "EXCLUDED"
        reason = "lifecycle_only_without_public_price"
        details = "Official lifecycle evidence is retained without a verified public price."
        pricing_source = "none"
        public_exposure = "excluded"
    elif identity["identityType"] == "historical_reference" or identity["lifecycleStatus"] == "retired":
        governance_class = "HISTORICAL_REFERENCE"
        if identity.get("billingModelInternalId"):
            reason = "retired_identity_redirects_to_current_billing"
            pricing_source = "redirected_verified_billing"
        elif (identity.get("publicDatasetIds") and row.get("pricingComponents")
              and row.get("priceRecords") and all(r.get("pricingStatus") == "historical"
              and r.get("verificationStatus") == "verified" for r in row["priceRecords"])):
            reason = "retired_identity_retained_with_verified_native_history"
            pricing_source = "canonical_verified_structured_price"
        else:
            reason = "retired_identity_retained_with_legacy_historical_price"
            pricing_source = "legacy_historical_fallback"
        details = identity.get("routingDetails", {}).get("semantics")
        public_exposure = "public" if identity.get("publicDatasetIds") or website_row is not None else "excluded"
    elif "review_required" in row["blockedFromDefaultReasons"]:
        governance_class = "REVIEW_REQUIRED"
        reason = "verified_price_unresolved_legacy_compatibility_retained"
        pricing_source = "compatibility_fallback" if website_row is not None else "none"
        public_exposure = "public" if website_row is not None else "excluded"
    elif merged_sources.get(internal_id):
        governance_class = "PROJECTED_IDENTITY"
        reason = "canonical_price_record_merged_into_public_identity"
        pricing_source = "canonical_merged_price_record"
        public_exposure = "public"
    elif row["defaultSafe"] and identity.get("publicDatasetIds"):
        governance_class = "VERIFIED_CANONICAL"
        reason = "canonical_verified_direct_public_projection"
        pricing_source = "canonical_verified_price"
        public_exposure = "public"
    elif row["defaultSafe"]:
        governance_class = "VERIFIED_PROJECTION"
        reason = "official_evidence_verified_projection_pending_canonical_review"
        pricing_source = "verified_website_seed_price"
        public_exposure = "public"
    elif row.get("pricingComponents") and identity["verificationStatus"] == "verified":
        governance_class = "VERIFIED_CANONICAL"
        reason = "canonical_verified_non_token_public_projection"
        pricing_source = "canonical_verified_structured_price"
        public_exposure = "public"
    elif website_row is not None:
        governance_class = "COMPATIBILITY_FALLBACK"
        reason = "explicit_legacy_compatibility_fallback"
        pricing_source = "compatibility_fallback"
        public_exposure = "public"
    else:
        governance_class = "REVIEW_REQUIRED"
        reason = "unresolved_without_public_price"
        pricing_source = "none"
        public_exposure = "excluded"

    return {
        "governanceClass": governance_class,
        "governanceReason": reason,
        "governanceDetails": details,
        "governanceSourceCandidateIds": sorted(set(source_candidates)),
        "pricingSourceType": pricing_source,
        "publicExposure": public_exposure,
    }

def project_canonical_tier(record: dict[str, Any]) -> dict[str, Any]:
    input_price = charge_amount(record, "input")
    cached_input_price = charge_amount(record, "cached_input")
    output_price = charge_amount(record, "output")

    if input_price is None or output_price is None:
        raise ValueError(
            f"canonical tier record {record.get('pricingId', '(unknown)')} "
            "requires input and output charges"
        )

    context_class = record["contextClass"]

    context_class = record["contextClass"]

    context_class = record["contextClass"]

    context_class = record["contextClass"]

    tier = {
        "id": record["pricingId"],
        "pricingId": record["pricingId"],
        "label": context_class[:1].upper() + context_class[1:] + " context",
        "contextClass": context_class,
        "calculationDefault": record.get("calculationDefault") is True,
        "promptTokenThreshold": record["promptTokenThreshold"],
        "comparison": record["tierSelection"]["comparison"],
        "tokenBasis": record["tierSelection"]["tokenBasis"],
        "cachedPromptTokensIncluded": record["tierSelection"]["cachedPromptTokensIncluded"],
        "wholeRequestPricing": record["tierSelection"]["wholeRequestPricing"],
        "processingMode": record["processingMode"],
        "currency": record["currency"],
        "unit": "per_1m_tokens",
        "inputPrice": input_price,
    }

    if cached_input_price is not None:
        tier["cachedInputPrice"] = cached_input_price

    tier["outputPrice"] = output_price
    tier["sourceRefs"] = sorted(record["sourceRefs"])
    tier["verificationStatus"] = record["verificationStatus"]

    return tier


def build_canonical_pricing_tiers(
    model_prices: list[dict[str, Any]],
) -> list[dict[str, Any]] | None:
    tier_records = [
        record
        for record in model_prices
        if record.get("tierSelection")
        and record.get("processingMode") == "standard"
        and record.get("pricingStatus") == "current"
        and record.get("verificationStatus") == "verified"
    ]

    if not tier_records:
        return None

    tiers = [project_canonical_tier(record) for record in tier_records]

    default_tiers = [tier for tier in tiers if tier["calculationDefault"]]
    if len(default_tiers) != 1:
        model_internal_id = tier_records[0].get("modelInternalId", "(unknown)")
        raise ValueError(
            f"{model_internal_id} canonical tiers require exactly one "
            "calculationDefault tier"
        )

    tiers.sort(key=lambda tier: tier["pricingId"])
    return tiers


def project_pricing_component(record: dict[str, Any], charge: dict[str, Any]) -> dict[str, Any]:
    component = charge["component"]
    if component not in PRICING_COMPONENTS:
        raise ValueError(
            f"canonical price record {record.get('pricingId', '(unknown)')} "
            f"has unsupported component {component}"
        )

    tier_selection = record.get("tierSelection")
    condition = {
        "processingMode": record["processingMode"],
        "contextClass": record["contextClass"],
        "promptTokenThreshold": record["promptTokenThreshold"],
        "tierSelection": {
            "comparison": tier_selection["comparison"],
            "tokenBasis": tier_selection["tokenBasis"],
            "cachedPromptTokensIncluded": tier_selection["cachedPromptTokensIncluded"],
            "wholeRequestPricing": tier_selection["wholeRequestPricing"],
        } if tier_selection else None,
        "regionPolicy": record["regionPolicy"],
        "effectiveFrom": record["effectiveFrom"],
        "effectiveUntil": record["effectiveUntil"],
    }
    if record.get("promotion") is not None:
        condition["promotion"] = record["promotion"]
    if record.get("temporalCondition") is not None:
        condition["temporalCondition"] = record["temporalCondition"]
    if record.get("usageTier") is not None:
        condition["usageTier"] = record["usageTier"]
    if record.get("configuration") is not None:
        condition["configuration"] = record["configuration"]
    if record.get("transport") is not None:
        condition["transport"] = record["transport"]
    for field in (
        "regionSelector",
        "defaultAvailabilityStatus",
        "availabilityRules",
        "priceAdjustments",
    ):
        if record.get(field) is not None:
            condition[field] = record[field]

    projected = {
        "pricingId": record["pricingId"],
        "chargeId": charge["chargeId"],
        "component": component,
        "amount": charge["amount"],
        "unit": charge["unit"],
        "currency": record["currency"],
        "modality": charge["modality"],
        "condition": condition,
        "calculationDefault": record.get("calculationDefault") is True,
        "sourceRefs": sorted(record["sourceRefs"]),
        "verificationStatus": record["verificationStatus"],
    }
    # Preserve record-level evidence for the new mode without changing legacy
    # component shapes or implying that their pricing has been reverified.
    if record["processingMode"] == "ultrafast" or record.get("pricingStatus") == "historical":
        for field in ("checkedAt", "verifiedAt", "billingNote"):
            if record.get(field) is not None:
                projected[field] = record[field]
    elif "BILLING PRECISION UNCONFIRMED" in record.get("billingNote", ""):
        # Keep an explicit published-rate precision caveat with its public charge.
        projected["billingNote"] = record["billingNote"]
    if charge.get("alternativeGroup") is not None:
        projected["alternativeGroup"] = charge["alternativeGroup"]
    if charge.get("optionalFeature") is not None:
        projected["optionalFeature"] = charge["optionalFeature"]
    return projected


def build_time_pricing(model_prices: list[dict[str, Any]]) -> dict[str, Any] | None:
    temporal_records = [
        record
        for record in model_prices
        if record.get("temporalCondition")
        and record.get("processingMode") == "standard"
        and record.get("contextClass") == "short"
        and record.get("pricingStatus") == "current"
        and record.get("verificationStatus") == "verified"
    ]
    if not temporal_records:
        return None

    periods = []
    for record in sorted(temporal_records, key=lambda item: item["temporalCondition"]["periodId"]):
        condition = record["temporalCondition"]
        periods.append(
            {
                "id": condition["periodId"],
                "pricingId": record["pricingId"],
                "calculationDefault": record.get("calculationDefault") is True,
                "activeWeekdays": condition["activeWeekdays"],
                "timeWindows": condition["timeWindows"],
                "allOtherTimes": condition["allOtherTimes"],
                "inputPrice": charge_amount(record, "input"),
                "cachedInputPrice": charge_amount(record, "cached_input"),
                "outputPrice": charge_amount(record, "output"),
                "currency": record["currency"],
                "unit": "per_1m_tokens",
                "sourceRefs": sorted(record["sourceRefs"]),
                "verificationStatus": record["verificationStatus"],
            }
        )

    first = temporal_records[0]["temporalCondition"]
    return {
        "timezone": first["timezone"],
        "rateEffectiveFrom": first["rateEffectiveFrom"],
        "scheduleEffectiveFrom": first["scheduleEffectiveFrom"],
        "selectionBasis": first["selectionBasis"],
        "recurrence": first["recurrence"],
        "defaultPeriodId": first["defaultPeriodId"],
        "scheduleSourceRefs": first["scheduleSourceRefs"],
        "periods": periods,
    }


def retained_gemini_period(record: dict[str, Any]) -> bool:
    # Preserve the paired evidence for consumers comparing both schedules.
    # This never makes an expired record eligible for current selection.
    return (record.get("effectiveUntil") == "2026-12-31"
            and record.get("pricingStatus") == "current"
            and re.fullmatch(
                r"price:(?:google-cloud/vertex-gemini-3\.[678]-flash|"
                r"google-gemini/gemini-3\.[68]-flash):(?:standard|batch|flex|priority):short:current:introductory_2026"
                r"|price:google-gemini/gemini-3\.8-flash(?:-lite)?-tts:(?:standard|batch|flex|priority):current",
                record["pricingId"]) is not None)


def build_pricing_components(
    model_prices: list[dict[str, Any]],
    effective_at: datetime,
    verified_price_by_id: dict[str, dict[str, Any]],
    *, display_historical: bool = False,
) -> list[dict[str, Any]] | None:
    eligible_records = [
        record
        for record in model_prices
        if (record.get("pricingStatus") != "historical" or (display_historical and record.get("calculationDefault") is not True))
        and (
            record.get("verificationStatus") == "verified"
            or record.get("pricingId") in verified_price_by_id
        )
        and (record.get("pricingStatus") == "future" or current_effective(record, effective_at)
             or retained_gemini_period(record)
             or (display_historical and record.get("pricingStatus") == "historical"))
    ]

    components: list[dict[str, Any]] = []
    seen_charge_ids: set[str] = set()
    for record in sorted(eligible_records, key=lambda item: item["pricingId"]):
        record_components: set[tuple[str, str, str, str | None, str | None]] = set()
        for charge in sorted(record["charges"], key=lambda item: item["chargeId"]):
            charge_id = charge["chargeId"]
            component = charge["component"]
            component_key = (
                component,
                charge["modality"],
                charge["unit"],
                charge.get("alternativeGroup"),
                charge.get("optionalFeature"),
            )
            if charge_id in seen_charge_ids:
                raise ValueError(f"duplicate canonical chargeId in Website projection: {charge_id}")
            if component_key in record_components:
                raise ValueError(
                    f"canonical price record {record['pricingId']} contains duplicate component {component} "
                    f"for selector {component_key[1:]}"
                )
            seen_charge_ids.add(charge_id)
            record_components.add(component_key)
            projected = project_pricing_component(record, charge)
            if record["verificationStatus"] != "verified":
                projected["verificationStatus"] = "verified"
            components.append(projected)

    return components or None


def build_price_records(
    model_prices: list[dict[str, Any]],
    effective_at: datetime,
    verified_price_by_id: dict[str, dict[str, Any]],
    *, display_historical: bool = False,
) -> list[dict[str, Any]] | None:
    eligible_records = [
        record
        for record in model_prices
        if (record.get("pricingStatus") != "historical" or (display_historical and record.get("calculationDefault") is not True))
        and (
            record.get("verificationStatus") == "verified"
            or record.get("pricingId") in verified_price_by_id
        )
        and (record.get("pricingStatus") == "future" or current_effective(record, effective_at)
             or retained_gemini_period(record)
             or (display_historical and record.get("pricingStatus") == "historical"))
    ]
    records = [
        {
            "pricingId": record["pricingId"],
            **({"promotion": record["promotion"]} if record.get("promotion") else {}),
            "processingMode": record.get("processingMode"),
            "contextClass": record.get("contextClass"),
            "pricingStatus": record.get("pricingStatus"),
            "calculationDefault": record.get("calculationDefault") is True,
            "effectiveFrom": record.get("effectiveFrom"),
            "effectiveUntil": record.get("effectiveUntil"),
            "sourceRefs": sorted(record["sourceRefs"]),
            "verificationStatus": record["verificationStatus"],
            "checkedAt": record.get("checkedAt"),
            "verifiedAt": record.get("verifiedAt"),
        }
        for record in sorted(eligible_records, key=lambda item: item["pricingId"])
    ]
    return records or None


def website_price_matches(
    website_row: dict[str, Any] | None,
    selected_price: dict[str, Any] | None,
) -> bool:
    if not website_row or not selected_price or website_row.get("verificationStatus") != "verified":
        return False
    for website_field, component in (("inputPrice", "input"), ("outputPrice", "output")):
        value = website_row.get(website_field)
        if value is None or parse_decimal(str(value)) != charge_amount(selected_price, component):
            return False
    cached = website_row.get("cachedInputPrice")
    return cached is None or parse_decimal(str(cached)) == charge_amount(selected_price, "cached_input")


def public_non_token_prices_match(
    public_record: dict[str, Any] | None,
    projected_components: list[dict[str, Any]] | None,
) -> bool:
    public_components = (public_record or {}).get("pricing_components") or []
    if not public_components or not projected_components:
        return False
    expected = sorted(
        (
            component["component"],
            component["modality"],
            component["unit"],
            parse_decimal(str(component["amount"])),
            component.get("processing_mode"),
            component.get("effective_from"),
            component.get("effective_until"),
        )
        for component in public_components
    )
    actual = sorted(
        (
            component["component"],
            component["modality"],
            component["unit"],
            parse_decimal(str(component["amount"])),
            component["condition"].get("processingMode"),
            component["condition"].get("effectiveFrom"),
            component["condition"].get("effectiveUntil"),
        )
        for component in projected_components
    )
    return expected == actual


def refs_for_url(
    refs: list[str],
    sources_by_id: dict[str, dict[str, Any]],
    url: str | None,
) -> list[str]:
    if not url:
        return []
    return sorted(ref for ref in refs if ref in sources_by_id and sources_by_id[ref].get("url") == url)


def resolve_generated_at(
    explicit_value: str | None,
    existing_projection: dict[str, Any] | None,
    rows: list[dict[str, Any]],
) -> str:
    if explicit_value:
        return explicit_value
    existing_value = (existing_projection or {}).get("generatedAt")
    if isinstance(existing_value, str) and existing_value:
        return existing_value
    # A non-default record (e.g. a Fast row verified later) can be newer than its row.
    timestamps = [
        item[field]
        for row in rows
        for item in (row, *(row.get("priceRecords") or []))
        for field in ("checkedAt", "verifiedAt")
        if isinstance(item.get(field), str) and item[field]
    ]
    if not timestamps:
        return DEFAULT_GENERATED_AT
    return max(parse_effective_at(value) for value in timestamps).isoformat().replace("+00:00", "Z")


def selection_ended(effective_until: str | None, effective_at: datetime) -> bool:
    """True when a price record's last day (or end timestamp) lies before the given moment."""
    if not effective_until:
        return False
    if "T" in effective_until:
        return effective_at >= parse_effective_at(effective_until)
    return effective_at.date() > datetime.fromisoformat(effective_until).date()


def row_effective_at(
    identity: dict[str, Any],
    existing_projection_by_id: dict[str, dict[str, Any]],
    public_verification_by_internal_id: dict[str, dict[str, Any]],
    requested_effective_at: datetime,
    existing_effective_at: datetime,
    generated_at_value: str,
    preserve_existing_selections: bool,
) -> datetime:
    if not preserve_existing_selections:
        return requested_effective_at

    existing_row = existing_projection_by_id.get(website_id_for(identity))
    if existing_row is None:
        return requested_effective_at
    # A preserved selection holds only while its record does. Once the record has ended (a scheduled price
    # change took effect), select again at the release date. Cloud platform listings have no selected price
    # record but do select a billing record, so this comes before the selected-price check.
    if selection_ended(existing_row.get("selectedPriceEffectiveUntil"), requested_effective_at):
        return requested_effective_at
    if existing_row.get("selectedPriceRecordId") is not None:
        return existing_effective_at

    public_record = public_verification_by_internal_id.get(identity["internalId"], {})
    effective_from = public_record.get("effective_from")
    newly_verified = public_record.get("last_verified_at") == generated_at_value
    if newly_verified and effective_from:
        record_effective_at = parse_effective_at(effective_from)
        if existing_effective_at < record_effective_at <= requested_effective_at:
            return requested_effective_at
    return existing_effective_at


# These input-only models have evidence but no selectable text or structured default.
EMBEDDING_EVIDENCE_IDS = frozenset({
    "cohere/embed-v5.0-fast",
    "cohere/embed-v5.0-pro",
    "google-gemini/gemini-embedding-001",
    "google-gemini/gemini-embedding-2",
    "mistral-ai/codestral-embed-2505",
    "mistral-ai/mistral-embed-2312",
    "openai/text-embedding-3-large",
    "openai/text-embedding-3-small",
    "openai/text-embedding-ada-002",
})


def embedding_evidence(model_id, records, components, canonical, refs, sources, effective_at):
    """Require one observation shared by every published mode, without selecting a price."""
    def reject():
        raise ValueError(f"inconsistent embedding evidence: {model_id}")

    if not canonical or not records or not components:
        reject()
    source_records = {r["id"]: r for r in canonical.get("price_records", [])
                      if r["pricing_status"] != "historical"}
    if set(source_records) != {r["pricingId"] for r in records}:
        reject()
    if any(c["unit"] != "per_1m_tokens" or c["component"] not in {"input", "cached_input"}
           for c in components):
        reject()
    expected = {(r["id"], c["id"], c["component"], c["modality"], c["unit"], r["currency"], parse_decimal(str(c["amount"])))
                for r in source_records.values() for c in r["charges"]}
    actual = {(c["pricingId"], c["chargeId"], c["component"], c["modality"], c["unit"], c["currency"], parse_decimal(str(c["amount"])))
              for c in components}
    if expected != actual or len(actual) != len(components):
        reject()
    observations = set()
    for record in records:
        source = source_records[record["pricingId"]]
        links = tuple(sorted(record["sourceRefs"]))
        if (record["pricingStatus"] != "current" or source["pricing_status"] != "current"
                or not current_effective(record, effective_at)
                or record["processingMode"] not in {"standard", "batch"}
                or record["effectiveFrom"] != source["effective_from"]
                or record["effectiveUntil"] != source["effective_until"]
                or record["verificationStatus"] != "verified" or source["verification_status"] != "verified"
                or record["processingMode"] != source["processing_mode"]
                or not links or not set(links).issubset(refs)
                or {sources[ref]["url"] for ref in links} != set(source["source_refs"])
                or not record.get("verifiedAt") or not record.get("checkedAt")
                or record["verifiedAt"] != source["verified_at"]
                or record["checkedAt"] != source["checked_at"]):
            reject()
        observations.add((record["verifiedAt"], record["checkedAt"], links))
    if len(observations) != 1:
        reject()
    verified, checked, links = observations.pop()
    if verified != canonical["last_verified_at"] or checked != canonical["accessed_at"]:
        reject()
    return verified, checked, list(links)


try:
    import source_governance as governance
except ModuleNotFoundError:
    from scripts import source_governance as governance

def projection_row(
    identity: dict[str, Any],
    model_by_id: dict[str, dict[str, Any]],
    prices_by_model: dict[str, list[dict[str, Any]]],
    sources_by_id: dict[str, dict[str, Any]],
    verified_price_by_id: dict[str, dict[str, Any]],
    public_verification_by_internal_id: dict[str, dict[str, Any]],
    existing_projection_by_id: dict[str, dict[str, Any]],
    effective_at: datetime,
    website_rows: list[dict[str, Any]],
    excluded_reasons: dict[str, str],
    merged_sources: dict[str, list[str]],
) -> dict[str, Any]:
    model = model_by_id.get(identity["internalId"])
    website_id = website_id_for(identity)
    website_row = next((row for row in website_rows if row.get("id") == website_id), None)
    existing_row = existing_projection_by_id.get(website_id)
    target_internal_id = (
        identity.get("billingModelInternalId")
        or identity.get("aliasTargetInternalId")
        or identity["internalId"]
    )
    inactive_alias = identity["identityType"] == "alias" and identity["lifecycleStatus"] in {"deprecated", "retired"}
    if inactive_alias:
        target_internal_id = identity["internalId"]
    selected_price = select_price(prices_by_model, target_internal_id, effective_at, verified_price_by_id)
    selected_batch_price = select_price(
        prices_by_model,
        target_internal_id,
        effective_at,
        verified_price_by_id,
        processing_mode="batch",
    )
    selected_billing_price = select_structured_price(
        prices_by_model,
        target_internal_id,
        effective_at,
        verified_price_by_id,
    )
    # Retired native prices may be shown as history, never selected for billing.
    display_historical = identity["lifecycleStatus"] == "retired" and target_internal_id == identity["internalId"]
    pricing_components = build_pricing_components(
        prices_by_model.get(target_internal_id, []), effective_at, verified_price_by_id,
        display_historical=display_historical,
    )
    price_records = build_price_records(
        prices_by_model.get(target_internal_id, []), effective_at, verified_price_by_id,
        display_historical=display_historical,
    )
    blocked_reasons: list[str] = []
    if identity["internalId"] in excluded_reasons:
        blocked_reasons.append("excluded_default_candidate")
    if identity["internalId"] in hosted_listing_ids():
        blocked_reasons.append("cloud_platform_listing")
    if identity["verificationStatus"] == "review_required":
        blocked_reasons.append("review_required")
    if identity["identityType"] == "historical_reference" and not identity.get("billingModelInternalId"):
        blocked_reasons.append("historical_only")
    if identity["lifecycleStatus"] == "retired":
        blocked_reasons.append("retired_identity")
    if identity["lifecycleStatus"] == "deprecated":
        blocked_reasons.append("deprecated_identity")
    if inactive_alias:
        blocked_reasons.append("inactive_alias")
    if selected_price is None:
        blocked_reasons.append("missing_verified_current_price")
    default_safe = not blocked_reasons
    refs = price_source_refs(identity, selected_price or selected_billing_price)
    if identity.get("billingModelInternalId"):
        # Redirected identities expose every billing component of the target.
        # Their row-level provenance must include every component source ref.
        refs = sorted(set(refs) | {
            ref for component in (pricing_components or []) for ref in (component.get("sourceRefs") or [])
        })
    urls = source_urls(refs, sources_by_id)
    selected_evidence = selected_price or selected_billing_price or {}
    selected_price_source_refs = selected_evidence.get("sourceRefs", [])
    public_verification = public_verification_by_internal_id.get(target_internal_id)
    public_official_url = (public_verification or {}).get("official_source_url")
    website_official_url = (website_row or {}).get("officialPriceUrl")
    website_matches = website_price_matches(website_row, selected_price)
    website_url_refs = refs_for_url(refs, sources_by_id, website_official_url)
    website_source_refs = website_url_refs if website_matches else []
    website_verified_at = (
        (website_row or {}).get("lastVerifiedAt") or (website_row or {}).get("verifiedAt")
    ) if website_source_refs else None
    website_checked_at = (
        (website_row or {}).get("lastCheckedAt") or (website_row or {}).get("checkedAt")
    ) if website_source_refs else None
    verified_at = None
    verified_source_refs: list[str] = []
    public_source_refs: list[str] = []
    public_price_matches = False
    if default_safe and selected_price:
        verified_evidence = verified_price_by_id.get(selected_price["pricingId"], {})
        verified_at = verified_evidence.get("phase25VerifiedAt")
        if verified_at is None:
            public_source_refs = sorted(
                ref
                for ref in refs
                if ref in sources_by_id
                and public_verification
                and sources_by_id[ref].get("url") == public_verification.get("official_source_url")
            )
            public_prices = public_verification.get("pricing", {}) if public_verification else {}
            public_input = public_prices.get("input")
            public_output = public_prices.get("output")
            selected_input = charge_amount(selected_price, "input")
            selected_output = charge_amount(selected_price, "output")
            public_price_matches = (
                public_verification is not None
                and public_input is not None
                and parse_decimal(str(public_input)) == selected_input
                and (
                    (public_output is None and selected_output is None)
                    or (
                        public_output is not None
                        and parse_decimal(str(public_output)) == selected_output
                    )
                )
                and (
                    public_prices.get("cached_input") is None
                    or parse_decimal(str(public_prices.get("cached_input"))) == charge_amount(selected_price, "cached_input")
                )
            )
            public_verified_at = (
                public_verification.get("last_verified_at")
                if public_price_matches and public_source_refs
                else None
            )
            if public_verified_at is not None and (
                not existing_row
                or not existing_row.get("verifiedAt")
                or public_verified_at > existing_row["verifiedAt"]
            ):
                verified_at = public_verified_at
                verified_source_refs = public_source_refs
            elif (
                existing_row
                and existing_row.get("selectedPriceRecordId") == selected_price["pricingId"]
                and existing_row.get("verifiedAt")
            ):
                verified_at = existing_row["verifiedAt"]
                existing_verified_refs = existing_row.get("verifiedSourceRefs", [])
                verified_source_refs = sorted(ref for ref in existing_verified_refs if ref in refs)
            elif website_verified_at is not None:
                verified_at = website_verified_at
                verified_source_refs = website_source_refs
        if verified_at is None:
            verified_at = latest_timestamp(
                [source_timestamp(sources_by_id[ref], "verifiedAt") for ref in refs if ref in sources_by_id]
            )
            verified_source_refs = source_refs_at_timestamp(
                refs, sources_by_id, "verifiedAt", verified_at
            )
        elif not verified_source_refs:
            verified_source_refs = sorted(
                ref for ref in verified_evidence.get("sourceRefs", []) if ref in refs
            )
    elif selected_billing_price and pricing_components and identity["verificationStatus"] == "verified":
        verified_at = latest_timestamp(
            [source_timestamp(sources_by_id[ref], "verifiedAt") for ref in refs if ref in sources_by_id]
        )
        verified_source_refs = source_refs_at_timestamp(
            refs, sources_by_id, "verifiedAt", verified_at
        )
        public_source_refs = sorted(
            ref
            for ref in refs
            if ref in sources_by_id
            and public_verification
            and sources_by_id[ref].get("url") == public_verification.get("official_source_url")
        )
        public_price_matches = public_non_token_prices_match(public_verification, pricing_components)
        # A shared URL observation cannot reverify every model that cites it.
        if selected_billing_price.get("verifiedAt"):
            verified_at = selected_billing_price["verifiedAt"]
            verified_source_refs = sorted(selected_billing_price["sourceRefs"])
        elif public_price_matches and public_source_refs:
            verified_at = public_verification.get("last_verified_at")
            verified_source_refs = public_source_refs
        elif existing_row and existing_row.get("selectedBillingPriceRecordId") == selected_billing_price["pricingId"]:
            verified_at = existing_row.get("verifiedAt")
            verified_source_refs = sorted(ref for ref in existing_row.get("verifiedSourceRefs", []) if ref in refs)
    elif display_historical and public_non_token_prices_match(public_verification, pricing_components):
        # Record-level history verification is independent of shared URL timestamps.
        public_source_refs = refs_for_url(refs, sources_by_id, public_official_url)
        public_price_matches = bool(public_source_refs)
        if public_price_matches:
            verified_at = public_verification.get("last_verified_at")
            verified_source_refs = public_source_refs
    selected_pricing_id = (selected_price or {}).get("pricingId")
    existing_price_matches = (
        (existing_row or {}).get("selectedPriceRecordId") == selected_pricing_id
    )
    inactive_alias_billing_matches = (
        identity["identityType"] == "alias"
        and identity["lifecycleStatus"] in {"deprecated", "retired"}
        and (existing_row or {}).get("selectedBillingPriceRecordId") == selected_pricing_id
    )
    both_without_selected_price = (
        selected_pricing_id is None
        and (existing_row or {}).get("selectedPriceRecordId") is None
    )
    non_default_safe_existing_unselected = (
        not default_safe
        and (existing_row or {}).get("selectedPriceRecordId") is None
    )
    public_checked_at = (
        public_verification.get("accessed_at")
        if public_price_matches and public_source_refs
        else None
    )
    if public_checked_at is not None and (
        not existing_row
        or not existing_row.get("checkedAt")
        or public_checked_at > existing_row["checkedAt"]
    ):
        checked_at = public_checked_at
        checked_source_refs = public_source_refs
    elif (
        existing_row
        and (
            existing_price_matches
            or inactive_alias_billing_matches
            or both_without_selected_price
            or non_default_safe_existing_unselected
        )
        and existing_row.get("checkedAt")
    ):
        checked_at = existing_row["checkedAt"]
        checked_source_refs = sorted(
            ref for ref in existing_row.get("checkedSourceRefs", []) if ref in refs
        )
        if not checked_source_refs:
            checked_source_refs = sorted(
                ref for ref in (selected_price or {}).get("sourceRefs", refs) if ref in refs
            )
    elif website_checked_at is not None:
        checked_at = website_checked_at
        checked_source_refs = website_source_refs
    else:
        checked_at = latest_timestamp(
            [source_timestamp(sources_by_id[ref], "checkedAt") for ref in refs if ref in sources_by_id]
        )
        checked_source_refs = source_refs_at_timestamp(refs, sources_by_id, "checkedAt", checked_at)
    authoritative_price = selected_price or selected_billing_price
    if authoritative_price and authoritative_price.get("verificationStatus") == "verified":
        if authoritative_price.get("verifiedAt"):
            verified_at = authoritative_price["verifiedAt"]
            verified_source_refs = sorted(authoritative_price["sourceRefs"])
        if authoritative_price.get("checkedAt"):
            checked_at = authoritative_price["checkedAt"]
            checked_source_refs = sorted(authoritative_price["sourceRefs"])
    # Preserve a prior row-level observation when its underlying record evidence
    # is unchanged; neither a shared URL refresh nor an older record date replaces it.
    previous_record = next((r for r in (existing_row or {}).get("priceRecords", [])
                            if authoritative_price and r["pricingId"] == authoritative_price["pricingId"]), None)
    if previous_record and previous_record.get("verifiedAt") == authoritative_price.get("verifiedAt"):
        if existing_row.get("verifiedAt") and (not verified_at or existing_row["verifiedAt"] > verified_at):
            verified_at = existing_row["verifiedAt"]
            verified_source_refs = sorted(ref for ref in existing_row.get("verifiedSourceRefs", []) if ref in refs)
        if existing_row.get("checkedAt") and (not checked_at or existing_row["checkedAt"] > checked_at):
            checked_at = existing_row["checkedAt"]
            checked_source_refs = sorted(ref for ref in existing_row.get("checkedSourceRefs", []) if ref in refs)
    # Strict V2-only audits intentionally supply no public evidence map.
    if (public_verification_by_internal_id and identity["internalId"] in EMBEDDING_EVIDENCE_IDS
            and identity["identityType"] == "canonical_model"
            and identity["lifecycleStatus"] == "active"
            and identity["verificationStatus"] == "verified"
            and not identity.get("billingModelInternalId") and not identity.get("aliasTargetInternalId")
            and not default_safe and not authoritative_price and not selected_batch_price):
        verified_at, checked_at, verified_source_refs = embedding_evidence(
            identity["internalId"], price_records, pricing_components, public_verification, refs, sources_by_id, effective_at,
        )
        for field, stamp in (("verifiedAt", verified_at), ("checkedAt", checked_at)):
            prior = (existing_row or {}).get(field)
            if prior and parse_effective_at(prior) > parse_effective_at(stamp):
                raise ValueError(f"embedding evidence would regress {field}: {identity['internalId']}")
        checked_source_refs = list(verified_source_refs)
    context_window_tokens = (model or {}).get("contextWindowTokens")
    cache_eligibility = project_cache_eligibility(model, sources_by_id)
    conditional_usage_allowances = project_conditional_usage_allowances(model, sources_by_id)
    cache_lifetime_modes = project_cache_lifetime_modes(
        model,
        sources_by_id,
        {
            component["component"] for component in (pricing_components or [])
            if component["component"] in {"cache_write", "cache_write_5m", "cache_write_1h", "cache_write_12h"}
        },
    )
    row = {
        "id": website_id_for(identity),
        "provider": identity["providerId"],
        "model": identity["displayName"],
        "inputPrice": charge_amount(selected_price, "input") if default_safe else None,
        "cachedInputPrice": charge_amount(selected_price, "cached_input") if default_safe else None,
        "outputPrice": charge_amount(selected_price, "output") if default_safe else None,
        "batchInputPrice": charge_amount(selected_batch_price, "input") if default_safe else None,
        "batchOutputPrice": charge_amount(selected_batch_price, "output") if default_safe else None,
        "status": display_status(identity, model, website_row),
        "defaultSafe": default_safe,
        "verificationStatus": "verified" if default_safe else identity["verificationStatus"],
        "verifiedAt": verified_at,
        "checkedAt": checked_at,
        "verifiedSourceRefs": verified_source_refs,
        "checkedSourceRefs": checked_source_refs,
        "officialSourceUrl": select_official_source_url(
            refs,
            sources_by_id,
            existing_url=(
                (existing_row or {}).get("officialSourceUrl")
                or (website_official_url if website_url_refs else None)
            ),
            price_source_refs=selected_price_source_refs,
            public_official_url=public_official_url,
            website_official_url=website_official_url,
        ),
        "contextWindow": format_context_window(context_window_tokens) if context_window_tokens is not None else None,
        "contextWindowStatus": "canonical_verified" if context_window_tokens is not None else "unknown_not_guessed",
        "canonicalInternalId": identity["internalId"],
        "identityType": identity["identityType"],
        "lifecycleStatus": identity["lifecycleStatus"],
        "deprecationDate": identity.get("deprecationDate"),
        "retirementDate": identity.get("retirementDate"),
        "releaseStage": identity["releaseStage"],
        "releasedAt": identity.get("releasedAt"),
        "releaseSourceRef": identity.get("releaseSourceRef"),
        "releaseSourceUrl": (
            sources_by_id[identity["releaseSourceRef"]]["url"]
            if identity.get("releaseSourceRef") else None
        ),
        "availability": identity["availability"],
        "routingBehavior": identity["routingBehavior"],
        "routingDetails": identity["routingDetails"],
        "aliasTargetInternalId": identity.get("aliasTargetInternalId"),
        "redirectTargetInternalId": identity.get("redirectTargetInternalId"),
        "billingModelInternalId": identity.get("billingModelInternalId"),
        "replacementInternalId": identity.get("replacementInternalId"),
        "selectedPriceRecordId": selected_price["pricingId"] if selected_price and default_safe else None,
        "selectedBatchPriceRecordId": selected_batch_price["pricingId"] if selected_batch_price and default_safe else None,
        "selectedBillingPriceRecordId": (selected_price or selected_billing_price)["pricingId"] if (selected_price or selected_billing_price) else None,
        "selectedPriceEffectiveFrom": (selected_price or selected_billing_price)["effectiveFrom"] if (selected_price or selected_billing_price) else None,
        "selectedPriceEffectiveUntil": (selected_price or selected_billing_price)["effectiveUntil"] if (selected_price or selected_billing_price) else None,
        "defaultPriceSelectionRule": DEFAULT_SELECTION_RULE,
        "blockedFromDefaultReasons": sorted(set(blocked_reasons)),
        "sourceRefs": refs,
        "sourceUrls": urls,
    }
    if existing_row and existing_row.get("lifecycleStatus") == identity["lifecycleStatus"]:
        row["status"] = existing_row["status"]
    # Explicit canonical deprecation overrides preserved Website editorial status.
    # Historical identities without a canonical declaration keep their prior mapping.
    canonical = public_verification_by_internal_id.get(identity["internalId"], {})
    if canonical.get("status") == "deprecated":
        row["status"] = "deprecated"
    if context_window_tokens is not None:
        row["contextWindowTokens"] = context_window_tokens
    if cache_eligibility is not None:
        row["cacheEligibility"] = cache_eligibility
    if conditional_usage_allowances is not None:
        row["conditionalUsageAllowances"] = conditional_usage_allowances
    if model and model.get("modelSelection") is not None:
        row["modelSelection"] = model["modelSelection"]
    if cache_lifetime_modes is not None:
        row["cacheLifetimeModes"] = cache_lifetime_modes
    if identity.get("scheduledTransition") is not None:
        row["scheduledTransition"] = identity["scheduledTransition"]
    if identity.get("billingModelInternalId"):
        row["redirectedBilling"] = {
            "redirectTargetInternalId": identity.get("redirectTargetInternalId"),
            "billingModelInternalId": identity.get("billingModelInternalId"),
            "currentBillingPriceRecordId": selected_price["pricingId"] if selected_price else None,
            "historicalPriceCurrentCalculationEligible": False,
        }
    if identity["internalId"] == "xai/grok-3":
        row["historicalPrice"] = legacy_grok_history(website_rows)
    if pricing_components:
        row["pricingComponents"] = pricing_components
    if price_records:
        row["priceRecords"] = price_records
    if (
        selected_billing_price
        and selected_price is None
        and any(component["component"] == "session_duration" for component in pricing_components)
    ):
        row["billingNote"] = selected_billing_price.get("billingNote")
    if identity["identityType"] == "alias":
        row["alias"] = {
            "targetInternalId": identity.get("aliasTargetInternalId"),
            "routingBehavior": identity["routingBehavior"],
            "routingDetails": identity["routingDetails"],
        }
    validate_projected_metadata(identity, sources_by_id, [])
    row.update(resolve_projection_metadata(identity, sources_by_id))
    row.update(governance_metadata(identity, row, website_row, excluded_reasons, merged_sources))
    # Preserve the published 9544380f reason list only for this unpriced,
    # already blocked row. Never change selection or lifecycle decisions.
    if (
        identity["internalId"] == "openai/gpt-4.1-mini"
        and identity["lifecycleStatus"] == "deprecated"
        and row["defaultSafe"] is False
        and not any(row.get(key) for key in (
            "selectedPriceRecordId", "selectedBillingPriceRecordId", "selectedBatchPriceRecordId"
        ))
        and row["blockedFromDefaultReasons"] == [
            "deprecated_identity", "missing_verified_current_price", "review_required"
        ]
    ):
        row["blockedFromDefaultReasons"].remove("deprecated_identity")
    # Resolve evidence first. A matching public rate does not authorize this local ID.
    if identity["internalId"] in {"openai/chatgpt-chat-latest", "cohere/aya-expanse-32b"}:
        row.update(defaultSafe=False, inputPrice=None, cachedInputPrice=None, outputPrice=None,
                   selectedPriceRecordId=None, selectedBillingPriceRecordId=None,
                   selectedPriceEffectiveFrom=None, selectedPriceEffectiveUntil=None)
        if identity["internalId"] == "cohere/aya-expanse-32b":
            for item in row["priceRecords"] + row["pricingComponents"]:
                item["calculationDefault"] = False
        row["blockedFromDefaultReasons"].append("binding_unresolved")
        row.update(governanceClass="REVIEW_REQUIRED", governanceReason="api_identity_binding_unresolved")

    model_prices = prices_by_model.get(identity["internalId"], [])
    pricing_tiers = build_canonical_pricing_tiers(model_prices)
    # Archived Website tiers are display evidence, never a current price selection.
    if display_historical and identity["internalId"] == "xai/grok-build-0.1":
        archived = [p for p in model_prices if p.get("tierSelection") and p["processingMode"] == "standard"]
        if len(archived) != 2 or not all(
            p["pricingStatus"] == "historical" and not p["calculationDefault"]
            and p["verificationStatus"] == "verified" for p in archived
        ):
            raise ValueError(f"Incomplete archived tiers for {identity['internalId']}")
        pricing_tiers = [project_canonical_tier(p) for p in sorted(archived, key=lambda p: p["pricingId"])]
        row.update(verificationStatus="verified", verifiedAt=archived[0]["verifiedAt"], checkedAt=archived[0]["checkedAt"],
                   verifiedSourceRefs=sorted(archived[0]["sourceRefs"]), checkedSourceRefs=sorted(archived[0]["sourceRefs"]),
                   selectedPriceEffectiveFrom=archived[0]["effectiveFrom"], selectedPriceEffectiveUntil=identity["retirementDate"])
    if pricing_tiers:
        row["pricingTiers"] = pricing_tiers

    time_pricing = build_time_pricing(prices_by_model.get(target_internal_id, []))
    if time_pricing:
        row["timePricing"] = time_pricing


    if identity.get("lifecycleConflict"):
        row["lifecycleConflict"] = identity["lifecycleConflict"]
        row["governanceDetails"] = identity["lifecycleConflict"]["authority_analysis"]
        row["availability"] = "Lifecycle source conflict"
    return row


def parity_report(artifact_rows: list[dict[str, Any]], website_rows: list[dict[str, Any]]) -> dict[str, Any]:
    artifact_by_id = {row["id"]: row for row in artifact_rows}
    details = []
    for old in sorted(website_rows, key=lambda row: row["id"]):
        new = artifact_by_id.get(old["id"])
        if new is None:
            classification = "missing_identity"
            reason = "Website model is not present in the Phase 4A projection."
            new_values = None
        else:
            old_values = (old.get("inputPrice"), old.get("cachedInputPrice"), old.get("outputPrice"))
            new_values_tuple = (new.get("inputPrice"), new.get("cachedInputPrice"), new.get("outputPrice"))
            if new["defaultSafe"] is False:
                classification = "unsafe_difference"
                reason = "Projection blocks this row from default calculations."
            elif old_values == new_values_tuple:
                classification = "exact_parity"
                reason = "Legacy Website values match current projection values."
            elif any(value is None for value in new_values_tuple):
                classification = "null_difference"
                reason = "Projection has no current calculation price."
            elif new.get("selectedPriceEffectiveFrom") or new.get("selectedPriceEffectiveUntil"):
                classification = "effective_date_difference"
                reason = "Projection uses effective-date selection."
            else:
                classification = "expected_difference"
                reason = "Projection uses canonical verified pricing."
            new_values = {
                "inputPrice": new.get("inputPrice"),
                "cachedInputPrice": new.get("cachedInputPrice"),
                "outputPrice": new.get("outputPrice"),
            }
        details.append(
            {
                "modelId": old["id"],
                "classification": classification,
                "reason": reason,
                "website": {
                    "inputPrice": old.get("inputPrice"),
                    "cachedInputPrice": old.get("cachedInputPrice"),
                    "outputPrice": old.get("outputPrice"),
                },
                "projection": new_values,
            }
        )
    counts: dict[str, int] = {}
    for item in details:
        counts[item["classification"]] = counts.get(item["classification"], 0) + 1
    return {
        "websiteModelCount": len(website_rows),
        "projectionModelCount": len(artifact_rows),
        "counts": dict(sorted(counts.items())),
        "details": details,
    }


def load_safe_price_rows() -> list[dict[str, Any]]:
    report = read_json(PREVIEW / "phase2-5-default-safe-report.json")
    return [
        row
        for row in report["productionDefaultCandidates"]
        if row["defaultSafe"] is True
    ]


def load_verified_price_rows() -> list[dict[str, Any]]:
    report = read_json(PREVIEW / "phase2-5-evidence-completion.json")
    return [
        row
        for row in report
        if row["afterVerificationStatus"] == "verified"
        and row["afterEvidenceCompleteness"] == "complete"
    ]


def target_internal_id_for_projection(row: dict[str, Any]) -> str:
    return row.get("billingModelInternalId") or row.get("aliasTargetInternalId") or row["canonicalInternalId"]


def exposure_policy_for(row: dict[str, Any]) -> str:
    if row["defaultSafe"]:
        return "shadow_only"
    if "review_required" in row["blockedFromDefaultReasons"]:
        return "legacy_fallback"
    if row["lifecycleStatus"] == "retired":
        return "warning_only"
    if "excluded_default_candidate" in row["blockedFromDefaultReasons"]:
        return "excluded"
    return "identity_display_only"


def usage_rows_for(model_id: str, phase3_mapping: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in phase3_mapping if row["websiteModelId"] == model_id]


def usage_summary(model_id: str, phase3_mapping: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = usage_rows_for(model_id, phase3_mapping)
    summary = []
    for row in rows:
        consumer = row["websiteConsumer"]
        summary.append(
            {
                "consumer": consumer,
                "usageType": row["websiteConsumer"],
                "defaultPath": consumer.endswith("_default_model") or consumer.startswith("budget_planner_routing_model:"),
                "manualSelectable": "dropdown" in consumer or consumer == "pricing_comparison_model",
                "displayOnly": consumer == "pricing_comparison_model",
                "seoOnly": False,
            }
        )
    return summary


def build_strict_verification_rows(
    identities: list[dict[str, Any]],
    models: list[dict[str, Any]],
    prices_by_model: dict[str, list[dict[str, Any]]],
    sources_by_id: dict[str, dict[str, Any]],
    effective_at: datetime,
    website_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    excluded_reasons, merged_sources = load_governance_inputs()
    model_by_id = {model["internalId"]: model for model in models}
    rows = [
        projection_row(
            identity,
            model_by_id,
            prices_by_model,
            sources_by_id,
            {},
            {},
            {},
            effective_at,
            website_rows,
            excluded_reasons,
            merged_sources,
        )
        for identity in identities
    ]
    rows.sort(key=lambda row: (row["provider"], row["id"], row["canonicalInternalId"]))
    return rows


def build_phase45_audits(
    artifact: dict[str, Any],
    report: dict[str, Any],
    *,
    website_dataset: Path,
) -> dict[str, Any]:
    identities = read_json(PREVIEW / "model-identity-registry.json")
    models = read_json(PREVIEW / "models.json")
    prices = read_json(PREVIEW / "prices.json")
    sources = read_json(PREVIEW / "sources.json")
    dispositions = read_json(PREVIEW / "candidate-disposition-map.json")
    phase3_mapping = read_json(PREVIEW / "phase3-integration-mapping.json")
    website_rows = read_website_rows(website_dataset)
    safe_rows = load_safe_price_rows()
    safe_price_by_id = {row["pricingId"]: row for row in safe_rows}
    price_by_id = {row["pricingId"]: row for row in prices}
    prices_by_model: dict[str, list[dict[str, Any]]] = {}
    for price in prices:
        prices_by_model.setdefault(price["modelInternalId"], []).append(price)
    source_by_id = {source["sourceId"]: source for source in sources}
    projection_rows = artifact["models"]
    projection_by_internal_id = {row["canonicalInternalId"]: row for row in projection_rows}
    projection_by_selected_price = {}
    for row in projection_rows:
        selected_ids = set()
        if row["defaultSafe"] and row.get("selectedPriceRecordId"):
            selected_ids.add(row["selectedPriceRecordId"])
        # Non-token audio defaults have no scalar selectedPriceRecordId.
        if row.get("selectedPriceRecordId") is None and row["lifecycleStatus"] not in {"deprecated", "retired"}:
            selected_ids.update(record["pricingId"] for record in row.get("priceRecords", [])
                if record.get("calculationDefault") is True and record.get("pricingStatus") == "current"
                and any(c.get("pricingId") == record["pricingId"] and c.get("component") == "output"
                        and c.get("modality") == "audio" for c in row.get("pricingComponents", [])))
        for pricing_id in selected_ids:
            projection_by_selected_price.setdefault(pricing_id, []).append(row)
    # Phase 2.5 lists the original defaults. Include their exact scheduled
    # successors in the audit without deleting the superseded input rows.
    for model in ("gemini-3.6-flash", "gemini-3.8-flash"):
        prefix = f"price:google-gemini/{model}:standard:short:"
        successor = prefix + "future:standard_2027"
        if successor in projection_by_selected_price and successor not in safe_price_by_id:
            predecessor = safe_price_by_id[prefix + "current:introductory_2026"]
            price = price_by_id[successor]
            if (price["modelInternalId"] != predecessor["modelInternalId"]
                    or price["effectiveFrom"] != "2027-01-01"
                    or price["verificationStatus"] != "verified"):
                raise ValueError(f"Unverified scheduled successor: {successor}")
            safe_rows.append(price)
    safe_reconciliation_rows = []
    for safe in safe_rows:
        price = price_by_id[safe["pricingId"]]
        matched_rows = projection_by_selected_price.get(safe["pricingId"], [])
        canonical_row = projection_by_internal_id.get(safe["modelInternalId"])
        omitted = not matched_rows
        omission_reason = None
        if omitted:
            if canonical_row is None:
                omission_reason = "model_identity_not_projected"
            elif not canonical_row["defaultSafe"] or canonical_row.get("selectedBillingPriceRecordId") != safe["pricingId"]:
                omission_reason = "superseded_by_projection_selection_rule"
            else:
                omission_reason = "unclassified"
        safe_reconciliation_rows.append(
            {
                "pricingId": safe["pricingId"],
                "modelInternalId": safe["modelInternalId"],
                "processingMode": price["processingMode"],
                "contextClass": price["contextClass"],
                "promptTokenThreshold": price["promptTokenThreshold"],
                "effectiveFrom": price["effectiveFrom"],
                "effectiveUntil": price["effectiveUntil"],
                "projectionRowId": canonical_row["id"] if canonical_row else None,
                "projectionRowIds": [row["id"] for row in matched_rows],
                "selectedAsCurrentDefault": bool(matched_rows),
                "mergedWithOtherPriceRecord": False,
                "mergeReason": None,
                "omittedFromProjection": omitted,
                "omissionReason": omission_reason,
            }
        )
    safe_stats = {
        "safePriceRecordsInput": len(safe_rows),
        "mappedToProjection": sum(1 for row in safe_reconciliation_rows if row["selectedAsCurrentDefault"]),
        "mergedIntoSameIdentity": sum(1 for row in safe_reconciliation_rows if row["mergedWithOtherPriceRecord"]),
        "futureNonEffective": sum(1 for row in safe_reconciliation_rows if row["omissionReason"] == "future_non_effective"),
        "omitted": sum(1 for row in safe_reconciliation_rows if row["omittedFromProjection"]),
        "unexplained": sum(1 for row in safe_reconciliation_rows if row["omissionReason"] == "unclassified"),
    }
    safe_reconciliation = {
        "generatedAt": artifact["generatedAt"],
        "stats": safe_stats,
        "rows": safe_reconciliation_rows,
    }

    row_reconciliation_rows = []
    for row in projection_rows:
        identity_type = row["identityType"]
        if identity_type == "historical_reference" and row.get("redirectTargetInternalId"):
            classification = "redirecting_identity"
        elif identity_type in {"canonical_model", "alias", "historical_reference"}:
            classification = identity_type
        else:
            classification = "other"
        row_reconciliation_rows.append(
            {
                "projectionRowId": row["id"],
                "canonicalInternalId": row["canonicalInternalId"],
                "sourceIdentityType": identity_type,
                "classification": classification,
                "aliasTargetInternalId": row.get("aliasTargetInternalId"),
                "redirectTargetInternalId": row.get("redirectTargetInternalId"),
                "billingModelInternalId": row.get("billingModelInternalId"),
                "status": row["status"],
                "defaultSafe": row["defaultSafe"],
                "reason": "canonical model row" if classification == "canonical_model" else "alias or redirect identity retained for compatibility",
            }
        )
    row_counts = {
        key: sum(1 for row in row_reconciliation_rows if row["classification"] == key)
        for key in ("canonical_model", "alias", "historical_reference", "redirecting_identity", "other")
    }
    row_reconciliation = {
        "generatedAt": artifact["generatedAt"],
        "normalizedCanonicalIdentities": len(models),
        "projectionRows": len(projection_rows),
        "counts": row_counts,
        "formula": " + ".join(
            f"{count} {key}" for key, count in row_counts.items() if count
        ) + f" = {len(projection_rows)} projection rows",
        "rows": row_reconciliation_rows,
    }

    strict_rows = build_strict_verification_rows(
        identities,
        models,
        prices_by_model,
        source_by_id,
        parse_effective_at(artifact["effectiveAt"]),
        website_rows,
    )
    strict_parity = parity_report(strict_rows, website_rows)
    current_unsafe_details = [item for item in report["parity"]["details"] if item["classification"] == "unsafe_difference"]
    strict_unsafe_details = [item for item in strict_parity["details"] if item["classification"] == "unsafe_difference"]
    unsafe_rows = []
    current_unsafe_ids = {item["modelId"] for item in current_unsafe_details}
    artifact_by_id = {row["id"]: row for row in projection_rows}
    website_by_id = {row["id"]: row for row in website_rows}
    for detail in strict_unsafe_details:
        projected = artifact_by_id.get(detail["modelId"])
        old = website_by_id[detail["modelId"]]
        usages = usage_summary(detail["modelId"], phase3_mapping)
        resolved_by_fix = detail["modelId"] not in current_unsafe_ids
        if resolved_by_fix:
            severity = "informational"
            action = "safe_shadow_only"
            reason = "Phase 4A.5 maps the Phase 2.5/2.6 approved safe PriceRecord into the projection."
        elif projected and "review_required" in projected["blockedFromDefaultReasons"]:
            severity = "warning"
            action = "keep_legacy_temporarily"
            reason = "Review-required pricing remains unsafe for v2 defaults."
        elif projected and projected["lifecycleStatus"] == "retired":
            severity = "warning"
            action = "adapter_warning"
            reason = "Retired model is display-only or warning-only in v2."
        else:
            severity = "warning"
            action = "adapter_warning"
            reason = "Projection blocks this legacy Website price from v2 defaults."
        unsafe_rows.append(
            {
                "websiteModelId": detail["modelId"],
                "canonicalInternalId": projected["canonicalInternalId"] if projected else None,
                "websiteOldPrice": detail["website"],
                "projectionPrice": detail["projection"] if not resolved_by_fix else {
                    "inputPrice": projected["inputPrice"],
                    "cachedInputPrice": projected["cachedInputPrice"],
                    "outputPrice": projected["outputPrice"],
                },
                "websiteOldStatus": old.get("status"),
                "projectionStatus": projected["status"] if projected else None,
                "defaultSafe": projected["defaultSafe"] if projected else False,
                "verificationStatus": projected["verificationStatus"] if projected else "missing",
                "differenceReason": reason,
                "websiteConsumerUsage": usages,
                "calculatorExposure": any("calculator" in usage["consumer"] or "homepage_estimator" in usage["consumer"] for usage in usages),
                "defaultRecommendationExposure": any(usage["defaultPath"] for usage in usages),
                "severity": severity,
                "recommendedPhase4BAction": action,
                "resolvedByPhase4A5": resolved_by_fix,
            }
        )
    unsafe_summary = {
        severity: sum(1 for row in unsafe_rows if row["severity"] == severity)
        for severity in ("informational", "warning", "high", "blocker")
    }
    null_difference_rows = []
    for detail in report["parity"]["details"]:
        if detail["classification"] != "null_difference":
            continue
        projected = artifact_by_id[detail["modelId"]]
        old = website_by_id[detail["modelId"]]
        null_difference_rows.append(
            {
                "websiteModelId": detail["modelId"],
                "canonicalInternalId": projected["canonicalInternalId"],
                "whyProjectionNull": "cachedInputPrice is null because the canonical selected PriceRecord has no verified cached_input charge.",
                "websiteHasOldPrice": old.get("inputPrice") is not None or old.get("outputPrice") is not None,
                "oldPriceVerified": old.get("verificationStatus") == "verified",
                "shouldContinueLegacyTemporarily": False,
                "shouldWarning": projected["id"] == "grok-3",
                "shouldExclude": False,
            }
        )
    unsafe_audit = {
        "generatedAt": artifact["generatedAt"],
        "beforePhase4A5UnsafeDifferenceCount": len(strict_unsafe_details),
        "currentUnsafeDifferenceCount": len(current_unsafe_details),
        "severitySummary": unsafe_summary,
        "blockerUnsafeDifferences": [row for row in unsafe_rows if row["severity"] == "blocker"],
        "unsafeDifferenceRows": unsafe_rows,
        "nullDifferenceRows": null_difference_rows,
    }

    canonical_context_keys = {"contextWindow", "context_window", "contextWindowTokens", "context_window_tokens"}
    context_rows = []
    model_by_id = {model["internalId"]: model for model in models}
    identity_by_id = {identity["internalId"]: identity for identity in identities}
    for row in projection_rows:
        model = model_by_id.get(row["canonicalInternalId"], {})
        identity = identity_by_id.get(row["canonicalInternalId"], {})
        canonical_value = None
        for container in (model, identity):
            for key in canonical_context_keys:
                if key in container and container[key] is not None:
                    canonical_value = container[key]
        context_rows.append(
            {
                "modelInternalId": row["canonicalInternalId"],
                "canonicalContextWindow": canonical_value,
                "canonicalVerificationStatus": "verified" if canonical_value is not None else "not_present",
                "officialSourceAvailable": bool(row["sourceRefs"]),
                "projectedContextWindow": row["contextWindow"],
                "reason": ("Projected from the opt-in verified canonical V2 context-window field." if canonical_value is not None else "Canonical V2 has no verified context-window field for this identity; projection leaves null rather than copying Website editorial text."),
            }
        )
    context_audit = {
        "generatedAt": artifact["generatedAt"],
        "contextWindowRows": len(context_rows),
        "verifiedCanonicalContextWindowCount": sum(1 for row in context_rows if row["canonicalContextWindow"] is not None),
        "projectedNullCount": sum(1 for row in context_rows if row["projectedContextWindow"] is None),
        "projectedCanonicalMatchCount": sum(1 for row in context_rows if (row["canonicalContextWindow"] is None and row["projectedContextWindow"] is None) or (row["canonicalContextWindow"] is not None and row["projectedContextWindow"] == format_context_window(row["canonicalContextWindow"]))),
        "rows": context_rows,
    }

    default_safe_review = []
    for row in projection_rows:
        if not row["defaultSafe"]:
            continue
        price_id = row["selectedPriceRecordId"]
        price = price_by_id[price_id]
        safe = safe_price_by_id.get(price_id)
        default_safe_review.append(
            {
                "projectionRowId": row["id"],
                "canonicalInternalId": row["canonicalInternalId"],
                "selectedPriceRecordId": price_id,
                "currentEffective": current_effective(price, parse_effective_at(artifact["effectiveAt"])),
                "verified": row["verificationStatus"] == "verified" and row["verifiedAt"] is not None,
                "completeEvidence": bool(safe is None or safe["afterEvidenceCompleteness"] == "complete"),
                "standardDefaultSemantics": price["processingMode"] == "standard" and price["contextClass"] == "short",
                "textCompatible": has_text_input_output(price),
                "noUnresolvedConflict": "review_required" not in row["blockedFromDefaultReasons"],
                "noFutureOnlyPrice": current_effective(price, parse_effective_at(artifact["effectiveAt"])),
                "noHistoricalOnlyPrice": not (row["identityType"] == "historical_reference" and not row.get("billingModelInternalId")),
            }
        )
    unsafe_null_policy = [
        {
            "projectionRowId": row["id"],
            "canonicalInternalId": row["canonicalInternalId"],
            "defaultSafe": row["defaultSafe"],
            "hasNullPrice": row["inputPrice"] is None or row["outputPrice"] is None,
            "phase4BPolicy": exposure_policy_for(row),
        }
        for row in projection_rows
        if not row["defaultSafe"] or row["inputPrice"] is None or row["outputPrice"] is None
    ]
    consumer_exposure = [
        {
            "projectionRowId": row["id"],
            "canonicalInternalId": row["canonicalInternalId"],
            "defaultSafe": row["defaultSafe"],
            "policy": exposure_policy_for(row),
            "usages": usage_summary(row["id"], phase3_mapping),
        }
        for row in projection_rows
    ]

    readiness = {
        "safeToEnterPhase4B": (
            safe_stats["unexplained"] == 0
            and len(row_reconciliation_rows) == len(projection_rows)
            and len(unsafe_audit["blockerUnsafeDifferences"]) == 0
            and context_audit["projectedCanonicalMatchCount"] == context_audit["contextWindowRows"]
            and all(all(value is True for key, value in item.items() if key not in {"projectionRowId", "canonicalInternalId", "selectedPriceRecordId"}) for item in default_safe_review)
            and all(item["phase4BPolicy"] != "shadow_only" or item["defaultSafe"] for item in unsafe_null_policy)
        ),
        "defaultSafeReview": default_safe_review,
        "unsafeNullRowPolicies": unsafe_null_policy,
        "websiteConsumerExposure": consumer_exposure,
        "dispositionCounts": {
            key: sum(1 for item in dispositions if item["disposition"] == key)
            for key in sorted({item["disposition"] for item in dispositions})
        },
    }
    return {
        "safe_reconciliation": safe_reconciliation,
        "row_reconciliation": row_reconciliation,
        "unsafe_audit": unsafe_audit,
        "context_audit": context_audit,
        "phase45_readiness": readiness,
    }


def build_projection(
    effective_at_value: str = DEFAULT_EFFECTIVE_AT,
    *,
    website_dataset: Path,
    generated_at_value: str | None = None,
    existing_artifact: Path | None = ARTIFACT,
    existing_projection_data: dict[str, Any] | None = None,
    preserve_existing_selections: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    schema_version = read_json(PREVIEW / "schema-version.json")
    identities = read_json(PREVIEW / "model-identity-registry.json")
    models = read_json(PREVIEW / "models.json")
    prices = read_json(PREVIEW / "prices.json")
    sources = read_json(PREVIEW / "sources.json")
    contract = read_json(PREVIEW / "phase3-website-projection-contract.json")
    phase35 = read_json(PREVIEW / "phase3-5-readiness.json")
    website_rows = read_website_rows(website_dataset)
    verified_price_by_id = {row["pricingId"]: row for row in load_verified_price_rows()}
    excluded_reasons, merged_sources = load_governance_inputs()
    effective_at = parse_effective_at(effective_at_value)
    model_by_id = {model["internalId"]: model for model in models}
    prices_by_model: dict[str, list[dict[str, Any]]] = {}
    for price in prices:
        prices_by_model.setdefault(price["modelInternalId"], []).append(price)
    sources_by_id = {source["sourceId"]: source for source in sources}
    public_dataset = read_json(ROOT / "data" / "prices.json")
    public_verification_by_internal_id = {
        f"{row['provider_id']}/{row['model_id']}": row
        for row in public_dataset["models"]
    }
    existing_projection_by_id: dict[str, dict[str, Any]] = {}
    existing_projection: dict[str, Any] | None = None
    if existing_projection_data is not None:
        existing_projection = existing_projection_data
        existing_projection_by_id = {
            row["id"]: row for row in existing_projection.get("models", [])
        }
    elif existing_artifact is not None and existing_artifact.exists():
        existing_projection = read_json(existing_artifact)
        existing_projection_by_id = {
            row["id"]: row for row in existing_projection.get("models", [])
        }
    resolved_generated_at = resolve_generated_at(generated_at_value, existing_projection, [])
    existing_effective_at = parse_effective_at(
        (existing_projection or {}).get("effectiveAt", effective_at_value)
    )
    rows = [
        projection_row(
            identity,
            model_by_id,
            prices_by_model,
            sources_by_id,
            verified_price_by_id,
            public_verification_by_internal_id,
            existing_projection_by_id,
            row_effective_at(
                identity,
                existing_projection_by_id,
                public_verification_by_internal_id,
                effective_at,
                existing_effective_at,
                resolved_generated_at,
                preserve_existing_selections,
            ),
            website_rows,
            excluded_reasons,
            merged_sources,
        )
        for identity in identities
    ]
    rows.sort(key=lambda row: (row["provider"], row["id"], row["canonicalInternalId"]))
    generated_at = resolve_generated_at(generated_at_value, existing_projection, rows)
    artifact = {
        "schemaVersion": PROJECTION_SCHEMA_VERSION,
        "generatedAt": generated_at,
        "generatedAtPolicy": "UTC artifact generation timestamp injected by the generation pipeline",
        "effectiveAt": effective_at.isoformat().replace("+00:00", "Z"),
        "effectiveTimezone": "UTC",
        "sourceDatasetVersion": schema_version["schemaVersion"],
        "sourceDatasetSchema": schema_version["schemaName"],
        "contractName": contract["contractName"],
        "requiredFields": contract["requiredFields"],
        "defaultSafePolicy": contract["defaultSafePolicy"],
        "noRuntimeNetworkDependency": True,
        "failureBehavior": {
            "atomicWrite": True,
            "overwritePreviousValidArtifactOnFailure": False,
            "nonZeroExitOnFailure": True,
            "partialJson": "not_written",
            "publicV1Mutation": "forbidden",
        },
        "governancePolicy": {
            "version": "pricing-governance-v1",
            "classes": sorted(GOVERNANCE_CLASSES),
            "publicExposures": sorted(PUBLIC_EXPOSURES),
            "sourceArtifacts": [
                "candidate-disposition-map.json",
                "phase2-6-p0-resolution.json",
            ],
        },
        "models": rows,
    }
    report = {
        "generatedAt": generated_at,
        "phase": "Phase 4A Production-Ready Website Projection",
        "artifactPath": str(ARTIFACT.relative_to(ROOT)).replace("\\", "/"),
        "projectionModelCount": len(rows),
        "defaultSafeModelCount": sum(1 for row in rows if row["defaultSafe"]),
        "unsafeIdentityCount": sum(1 for row in rows if not row["defaultSafe"]),
        "nullPriceCount": sum(1 for row in rows if row["inputPrice"] is None or row["outputPrice"] is None),
        "phase35Readiness": phase35["implementationReadiness"],
        "runtimeNetworkDependency": "none",
        "parity": parity_report(rows, website_rows),
        "governanceClassCounts": {
            governance_class: sum(1 for row in rows if row["governanceClass"] == governance_class)
            for governance_class in sorted(GOVERNANCE_CLASSES)
        },
    }
    validate_projection(artifact, report)
    return artifact, report


def validate_projection(artifact: dict[str, Any], report: dict[str, Any]) -> None:
    generated_at = parse_effective_at(artifact["generatedAt"])
    required = set(artifact["requiredFields"])
    for row in artifact["models"]:
        missing = sorted(field for field in required if field not in row)
        if missing:
            raise ValueError(f"projection row {row.get('id')} missing required fields {missing}")
        context_window_tokens = row.get("contextWindowTokens")
        if row["contextWindow"] is None and context_window_tokens is not None:
            raise ValueError(f"contextWindowTokens must not exist without contextWindow: {row['id']}")
        if row["contextWindow"] is not None and (
            not isinstance(context_window_tokens, int)
            or context_window_tokens <= 0
            or row["contextWindow"] != format_context_window(context_window_tokens)
            or row["contextWindowStatus"] != "canonical_verified"
        ):
            raise ValueError(f"contextWindow must match verified canonical tokens: {row['id']}")
        cache_eligibility = row.get("cacheEligibility")
        if cache_eligibility is not None:
            if set(cache_eligibility) != {
                "minimumCacheablePrefixTokens",
                "verificationStatus",
                "checkedAt",
                "verifiedAt",
                "sourceRefs",
                "sourceUrls",
            }:
                raise ValueError(f"projection cacheEligibility has unsupported fields: {row['id']}")
            minimum_tokens = cache_eligibility["minimumCacheablePrefixTokens"]
            if isinstance(minimum_tokens, bool) or not isinstance(minimum_tokens, int) or minimum_tokens < 0:
                raise ValueError(f"projection cacheEligibility minimum is invalid: {row['id']}")
            if cache_eligibility["verificationStatus"] != "verified":
                raise ValueError(f"projection cacheEligibility must be verified: {row['id']}")
            if not cache_eligibility["sourceRefs"] or len(cache_eligibility["sourceRefs"]) != len(cache_eligibility["sourceUrls"]):
                raise ValueError(f"projection cacheEligibility source mapping is invalid: {row['id']}")
            if any(not url.startswith("https://") for url in cache_eligibility["sourceUrls"]):
                raise ValueError(f"projection cacheEligibility source URL is invalid: {row['id']}")
            for timestamp_field in ("checkedAt", "verifiedAt"):
                if generated_at < parse_effective_at(cache_eligibility[timestamp_field]):
                    raise ValueError(f"projection generatedAt precedes cacheEligibility {timestamp_field}: {row['id']}")
        conditional_allowances = row.get("conditionalUsageAllowances")
        if conditional_allowances is not None:
            if not isinstance(conditional_allowances, list) or not conditional_allowances:
                raise ValueError(f"projection conditionalUsageAllowances is invalid: {row['id']}")
            for allowance in conditional_allowances:
                if allowance["offerType"] != "short_term_trial" or allowance["metric"] != "document_page":
                    raise ValueError(f"projection conditional usage allowance contract is invalid: {row['id']}")
                if allowance["verificationStatus"] != "verified":
                    raise ValueError(f"projection conditional usage allowance must be verified: {row['id']}")
                if not allowance["sourceRefs"] or len(allowance["sourceRefs"]) != len(allowance["sourceUrls"]):
                    raise ValueError(f"projection conditional usage allowance source mapping is invalid: {row['id']}")
                for timestamp_field in ("checkedAt", "verifiedAt"):
                    if generated_at < parse_effective_at(allowance[timestamp_field]):
                        raise ValueError(f"projection generatedAt precedes conditional allowance {timestamp_field}: {row['id']}")
        cache_lifetime_modes = row.get("cacheLifetimeModes")
        if cache_lifetime_modes is not None:
            if not isinstance(cache_lifetime_modes, list) or not cache_lifetime_modes:
                raise ValueError(f"projection cacheLifetimeModes is invalid: {row['id']}")
            write_components = {
                component["component"] for component in row.get("pricingComponents", [])
                if component["component"] in {"cache_write", "cache_write_5m", "cache_write_1h", "cache_write_12h"}
            }
            seen_components = set()
            for mode in cache_lifetime_modes:
                if set(mode) != {
                    "activationBehavior", "isDefault", "userSelectable",
                    "cacheWriteComponent", "minimumLifetimeSeconds", "renewalBehavior",
                    "verificationStatus", "checkedAt", "verifiedAt", "sourceRefs", "sourceUrls",
                }:
                    raise ValueError(f"projection cache lifetime mode has unsupported fields: {row['id']}")
                component = mode["cacheWriteComponent"]
                if component in seen_components or component not in write_components:
                    raise ValueError(f"projection cache lifetime mode lacks unique write component: {row['id']}")
                seen_components.add(component)
                activation = mode["activationBehavior"]
                if activation not in {"provider_automatic", "request_configured"}:
                    raise ValueError(f"projection cache activation behavior is invalid: {row['id']}")
                if not isinstance(mode["userSelectable"], bool) or not isinstance(mode["isDefault"], bool):
                    raise ValueError(f"projection cache selection behavior is invalid: {row['id']}")
                if activation == "provider_automatic" and mode["userSelectable"]:
                    raise ValueError(f"projection provider automatic cache mode cannot be user-selectable: {row['id']}")
                duration = mode["minimumLifetimeSeconds"]
                if isinstance(duration, bool) or not isinstance(duration, int) or duration <= 0:
                    raise ValueError(f"projection cache lifetime duration is invalid: {row['id']}")
                expected_duration = {"cache_write_5m": 300, "cache_write_1h": 3600, "cache_write_12h": 43200}.get(component)
                if expected_duration is not None and duration != expected_duration:
                    raise ValueError(f"projection cache lifetime does not match write component: {row['id']}")
                if mode["renewalBehavior"] != "refresh_on_reuse" or mode["verificationStatus"] != "verified":
                    raise ValueError(f"projection cache lifetime renewal/evidence is invalid: {row['id']}")
                if not mode["sourceRefs"] or len(mode["sourceRefs"]) != len(mode["sourceUrls"]):
                    raise ValueError(f"projection cache lifetime source mapping is invalid: {row['id']}")
                if any(not url.startswith("https://") for url in mode["sourceUrls"]):
                    raise ValueError(f"projection cache lifetime source URL is invalid: {row['id']}")
                for timestamp_field in ("checkedAt", "verifiedAt"):
                    if generated_at < parse_effective_at(mode[timestamp_field]):
                        raise ValueError(f"projection generatedAt precedes cache lifetime {timestamp_field}: {row['id']}")
            if sum(1 for mode in cache_lifetime_modes if mode["isDefault"]) != 1:
                raise ValueError(f"projection cache lifetime modes require exactly one default: {row['id']}")
        if row["verificationStatus"] in {"review_required", "unconfirmed_price"} and row["verifiedAt"] is not None:
            raise ValueError(f"review/unconfirmed row must not have verifiedAt: {row['id']}")
        for timestamp_field, source_refs_field in (
            ("verifiedAt", "verifiedSourceRefs"),
            ("checkedAt", "checkedSourceRefs"),
        ):
            timestamp = row[timestamp_field]
            source_refs = row[source_refs_field]
            if timestamp is not None and generated_at < parse_effective_at(timestamp):
                raise ValueError(
                    f"projection generatedAt precedes {timestamp_field}: {row['id']}"
                )
            if timestamp is None and source_refs:
                raise ValueError(
                    f"projection row {row['id']} has {source_refs_field} without {timestamp_field}"
                )
            if timestamp is not None and not source_refs:
                raise ValueError(
                    f"projection row {row['id']} has {timestamp_field} without {source_refs_field}"
                )
            if any(ref not in row["sourceRefs"] for ref in source_refs):
                raise ValueError(
                    f"projection row {row['id']} has unrelated {source_refs_field}"
                )
        if row["defaultSafe"] is False and any(row[field] is not None for field in ("inputPrice", "cachedInputPrice", "outputPrice")):
            raise ValueError(f"unsafe row exposes calculation price: {row['id']}")
        if row["governanceClass"] not in GOVERNANCE_CLASSES:
            raise ValueError(f"invalid governance class: {row['id']}")
        if row["publicExposure"] not in PUBLIC_EXPOSURES:
            raise ValueError(f"invalid public exposure: {row['id']}")
        if row["publicExposure"] == "excluded" and row["defaultSafe"]:
            raise ValueError(f"excluded row cannot be default-safe: {row['id']}")
        if row["publicExposure"] == "alias_only" and row["identityType"] != "alias":
            raise ValueError(f"alias-only exposure requires alias identity: {row['id']}")
        if "priceRecords" in row:
            validate_price_records(row, generated_at)
        if "pricingComponents" in row:
            validate_pricing_components(row)
    by_internal_id = {row["canonicalInternalId"]: row for row in artifact["models"]}
    grok = by_internal_id["xai/grok-3"]
    if grok["status"] == "latest" or grok["lifecycleStatus"] != "retired":
        raise ValueError("grok-3 must project as retired")
    if grok["redirectedBilling"]["billingModelInternalId"] != "xai/grok-4.3":
        raise ValueError("grok-3 billing model mismatch")
    if grok["historicalPrice"]["currentCalculationEligible"] is not False:
        raise ValueError("grok-3 historical price must be isolated")
    if artifact["noRuntimeNetworkDependency"] is not True:
        raise ValueError("projection must not require runtime network dependency")
    if report["projectionModelCount"] != len(artifact["models"]):
        raise ValueError("projection report count mismatch")


def validate_price_records(row: dict[str, Any], generated_at: datetime) -> None:
    records = row["priceRecords"]
    if not isinstance(records, list) or not records:
        raise ValueError(f"projection row {row['id']} has invalid priceRecords")
    required = {
        "pricingId", "processingMode", "contextClass", "pricingStatus",
        "calculationDefault", "effectiveFrom", "effectiveUntil", "sourceRefs",
        "verificationStatus", "checkedAt", "verifiedAt",
    }
    pricing_ids = [record.get("pricingId") for record in records]
    if len(pricing_ids) != len(set(pricing_ids)):
        raise ValueError(f"projection row {row['id']} has duplicate priceRecords")
    for record in records:
        if set(record) - {"promotion"} != required:
            raise ValueError(f"projection row {row['id']} priceRecord has unsupported fields")
        if not record["sourceRefs"]:
            raise ValueError(f"projection row {row['id']} priceRecord has no sourceRefs")
        for timestamp_field in ("checkedAt", "verifiedAt"):
            timestamp = record[timestamp_field]
            if timestamp is not None and generated_at < parse_effective_at(timestamp):
                raise ValueError(
                    f"projection generatedAt precedes priceRecord {timestamp_field}: {row['id']}"
                )
    selected_id = row.get("selectedPriceRecordId")
    if selected_id is not None and pricing_ids.count(selected_id) != 1:
        raise ValueError(f"projection row {row['id']} selected priceRecord is not unique")
    for component in row.get("pricingComponents", []):
        if pricing_ids.count(component["pricingId"]) != 1:
            raise ValueError(
                f"projection row {row['id']} component lacks one priceRecord: {component['chargeId']}"
            )


def validate_pricing_components(row: dict[str, Any]) -> None:
    components = row["pricingComponents"]
    if not isinstance(components, list) or not components:
        raise ValueError(f"projection row {row['id']} has invalid pricingComponents")

    expected_order = sorted(
        components,
        key=lambda item: (item.get("pricingId", ""), item.get("chargeId", "")),
    )
    if components != expected_order:
        raise ValueError(f"projection row {row['id']} pricingComponents are not deterministic")

    charge_ids: set[str] = set()
    for component in components:
        charge_id = component.get("chargeId")
        if not isinstance(charge_id, str) or not charge_id:
            raise ValueError(f"projection row {row['id']} component is missing chargeId")
        if charge_id in charge_ids:
            raise ValueError(f"projection row {row['id']} has duplicate chargeId {charge_id}")
        charge_ids.add(charge_id)

        if component.get("component") not in PRICING_COMPONENTS:
            raise ValueError(f"projection row {row['id']} has invalid component")
        amount = component.get("amount")
        try:
            parsed_amount = Decimal(amount) if isinstance(amount, str) else None
            if parsed_amount is None or not parsed_amount.is_finite() or parsed_amount < 0:
                raise ValueError
        except Exception as error:
            raise ValueError(
                f"projection row {row['id']} component {charge_id} has invalid amount"
            ) from error
        for field in ("pricingId", "unit", "currency", "modality"):
            if not isinstance(component.get(field), str) or not component[field]:
                raise ValueError(
                    f"projection row {row['id']} component {charge_id} is missing {field}"
                )
        condition = component.get("condition")
        if not isinstance(condition, dict):
            raise ValueError(
                f"projection row {row['id']} component {charge_id} is missing condition"
            )
        for field in ("processingMode", "contextClass", "regionPolicy"):
            if not isinstance(condition.get(field), str) or not condition[field]:
                raise ValueError(
                    f"projection row {row['id']} component {charge_id} condition is missing {field}"
                )
        if not isinstance(component.get("sourceRefs"), list) or not component["sourceRefs"]:
            raise ValueError(
                f"projection row {row['id']} component {charge_id} is missing sourceRefs"
            )


def sync_complex_contract_compatibility_preview(artifact: dict[str, Any]) -> None:
    compatibility_rows = read_json(COMPATIBILITY_PREVIEW)
    convergence = read_json(CONVERGENCE_REPORT)
    convergence["generatedAt"] = artifact["generatedAt"]
    convergence["counts"]["sourceRecordCount"] = len(read_json(PREVIEW / "sources.json"))
    parity = convergence["websiteCompatibilityPreviewParity"]
    rows_by_id = {row["id"]: row for row in compatibility_rows}
    details_by_internal_id = {row["internalId"]: row for row in parity["details"]}
    expected_by_internal_id = {row["internalId"]: row for row in parity["expected_difference"]}

    for row in artifact["models"]:
        components = row.get("pricingComponents", [])
        processing_modes = {component["condition"]["processingMode"] for component in components}
        context_classes = {component["condition"]["contextClass"] for component in components}
        existing = rows_by_id.get(row["id"])
        if (
            len(processing_modes) <= 1
            or len(context_classes) <= 1
            or (existing is not None and "canonicalInternalId" not in existing)
        ):
            continue

        compatibility_row = {
            **row,
            "defaultPriceRecordId": row["selectedPriceRecordId"],
        }

        if existing is None:
            compatibility_rows.append(compatibility_row)
        else:
            compatibility_rows[compatibility_rows.index(existing)] = compatibility_row
        rows_by_id[row["id"]] = compatibility_row

        internal_id = row["canonicalInternalId"]
        reason = "Canonical-only multi-record contract is exposed through the rich Website projection."
        if internal_id not in details_by_internal_id:
            detail = {
                "modelId": row["id"],
                "internalId": internal_id,
                "oldWebsiteValue": None,
                "v2PreviewValue": {
                    "inputPrice": row["inputPrice"],
                    "cachedInputPrice": row["cachedInputPrice"],
                    "outputPrice": row["outputPrice"],
                },
                "classification": "expected_difference",
                "reason": reason,
            }
            parity["details"].append(detail)
            details_by_internal_id[internal_id] = detail
        if internal_id not in expected_by_internal_id:
            item = {"internalId": internal_id, "reason": reason}
            parity["expected_difference"].append(item)
            expected_by_internal_id[internal_id] = item

    atomic_write_json(COMPATIBILITY_PREVIEW, compatibility_rows)
    atomic_write_json(CONVERGENCE_REPORT, convergence)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the Phase 4A Website pricing projection.")
    parser.add_argument("--effective-at", default=DEFAULT_EFFECTIVE_AT)
    parser.add_argument("--generated-at")
    parser.add_argument("--website-dataset", type=Path, required=True)
    parser.add_argument("--artifact", type=Path, default=ARTIFACT)
    parser.add_argument("--existing-artifact", type=Path)
    parser.add_argument(
        "--existing-artifact-git-ref",
        help="Read the existing projection baseline from this local Git ref instead of the worktree artifact.",
    )
    parser.add_argument(
        "--preserve-existing-selections",
        action="store_true",
        help="Keep existing rows on the prior artifact effectiveAt while evaluating newly verified canonical additions at --effective-at.",
    )
    parser.add_argument("--report", type=Path, default=REPORT)
    args = parser.parse_args()
    if args.existing_artifact is not None and args.existing_artifact_git_ref:
        parser.error("--existing-artifact and --existing-artifact-git-ref are mutually exclusive")
    existing_projection_data = None
    if args.existing_artifact_git_ref:
        artifact_relative = args.artifact.resolve().relative_to(ROOT).as_posix()
        completed = subprocess.run(
            ["git", "show", f"{args.existing_artifact_git_ref}:{artifact_relative}"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            encoding="utf-8",
        )
        existing_projection_data = json.loads(completed.stdout)
        existing_artifact = None
    else:
        existing_artifact = args.existing_artifact if args.existing_artifact is not None else args.artifact
    artifact, report = build_projection(
        args.effective_at,
        website_dataset=args.website_dataset,
        generated_at_value=args.generated_at,
        existing_artifact=existing_artifact,
        existing_projection_data=existing_projection_data,
        preserve_existing_selections=args.preserve_existing_selections,
    )
    audits = build_phase45_audits(artifact, report, website_dataset=args.website_dataset)
    # Historical simulations can select other effective dates. Check every
    # row before writing any public artifact, including custom output paths.
    governance.validate_projection(artifact)
    atomic_write_json(args.artifact, artifact)
    atomic_write_json(args.report, report)
    atomic_write_json(SAFE_PRICE_RECONCILIATION, audits["safe_reconciliation"])
    atomic_write_json(PROJECTION_ROW_RECONCILIATION, audits["row_reconciliation"])
    atomic_write_json(UNSAFE_DIFFERENCE_AUDIT, audits["unsafe_audit"])
    atomic_write_json(CONTEXT_WINDOW_AUDIT, audits["context_audit"])
    sync_complex_contract_compatibility_preview(artifact)
    print(f"generated website projection: {args.artifact}")
    print(f"generated projection report: {args.report}")


if __name__ == "__main__":
    main()
