from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import subprocess
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit, urlunsplit

try:
    from lib import ROOT
except ModuleNotFoundError:
    from scripts.lib import ROOT


PROJECTION_PATH = ROOT / "data" / "pricing-v2-preview" / "generated" / "model-pricing.v2.json"
META_PATH = ROOT / "api" / "v1" / "meta.json"
HF_DIR = ROOT / "huggingface"
DATASET_PAGE_URL = "https://aicostbudget.com/en/datasets/ai-api-pricing"
CSV_HEADERS = (
    "provider_id",
    "provider",
    "model_id",
    "model",
    "input_price_per_1m_tokens",
    "cached_input_price_per_1m_tokens",
    "output_price_per_1m_tokens",
    "currency",
    "pricing_unit",
    "status",
    "released_at",
    "availability",
    "official_source_url",
    "verification_status",
    "last_verified_at",
    "checked_at",
    "effective_from",
    "effective_until",
    "notes",
    "pricing_tier_count",
    "pricing_tiers_json",
    "time_pricing_json",
    "pricing_components_json",
    "conditional_usage_allowances_json",
    "model_selection_json",
    "unit_price",
    "billing_unit",
    "billing_quantity",
    "pricing_dimension",
    "access_status", "access_checked_at", "access_evidence_json", "binding_status", "binding_evidence_json",
)
VIEWER_OMITTED_FIELDS = frozenset(
    {
        "pricing_tiers_json",
        "time_pricing_json",
        "pricing_components_json",
        "conditional_usage_allowances_json",
        "model_selection_json",
        "access_evidence_json",
        "binding_evidence_json",
    }
)
# Providers people search for first lead the Dataset Viewer preview; the rest keep export order.
VIEWER_PROVIDER_ORDER = ("openai", "anthropic", "google-gemini", "xai", "deepseek")
# Viewer-only columns derived from the scalar price columns of the same row. They are appended to
# train.csv only, so prices.csv / prices.json and the public schema are unchanged.
# Cache-heavy chat mix (token shares per 1M tokens, proposed on the HF forum, topic 191216):
# 850k cached input + 100k uncached input + 50k output.
CACHE_HEAVY_CHAT_FIELD = "cache_heavy_chat_price_per_1m_tokens"
CACHE_HEAVY_CHAT_SHARES = (
    ("cached_input_price_per_1m_tokens", Decimal("0.85")),
    ("input_price_per_1m_tokens", Decimal("0.10")),
    ("output_price_per_1m_tokens", Decimal("0.05")),
)
VIEWER_DERIVED_FIELDS = (CACHE_HEAVY_CHAT_FIELD,)
VIEWER_CSV_HEADERS = (
    tuple(field for field in CSV_HEADERS if field not in VIEWER_OMITTED_FIELDS) + VIEWER_DERIVED_FIELDS
)
PUBLIC_SCHEMA_VERSION = "1.11.0"
SUPPORTED_PUBLIC_SCHEMA_VERSIONS = {"1.8.0", "1.9.0", "1.10.0", PUBLIC_SCHEMA_VERSION}
PUBLIC_VERIFICATION_STATUSES = {
    "verified",
    "partially_verified",
    "review_required",
    "unresolved",
    "legacy_unverified",
}
NUMERIC_FIELDS = (
    "input_price_per_1m_tokens",
    "cached_input_price_per_1m_tokens",
    "output_price_per_1m_tokens",
)
PROVIDER_DISPLAY = {
    "anthropic": "Anthropic",
    "cohere": "Cohere",
    "deepseek": "DeepSeek",
    "google-gemini": "Google",
    "google-cloud": "Google Cloud",
    "aws": "Amazon Web Services",
    "mistral-ai": "Mistral AI",
    "moonshot-ai": "Moonshot AI",
    "alibaba-qwen": "Alibaba",
    "meta": "Meta",
    "perplexity": "Perplexity",
    "amazon-nova": "Amazon Nova",
    "zhipu-ai": "Z.ai (Zhipu)",
    "minimax": "MiniMax",
    "openai": "OpenAI",
    "xai": "xAI",
}
REQUIRED_UTM = (
    "utm_source=huggingface",
    "utm_medium=referral",
    "utm_campaign=pricing_dataset",
)
FORBIDDEN_UTM = (
    "utm_medium=dataset",
    "utm_campaign=ai_api_pricing",
)
CARD_REFERENCE_URLS = (
    DATASET_PAGE_URL,
    "https://github.com/aicostbudget/ai-api-pricing-data",
    "https://github.com/aicostbudget/ai-api-pricing-data/releases/tag/v1.1.0",
    "https://doi.org/10.5281/zenodo.23087250",
    "https://github.com/aicostbudget/ai-api-pricing-data/blob/main/METHODOLOGY.md",
)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def date_only(value: str | None) -> str | None:
    if not value:
        return None
    return value[:10] if "T" in value else value


def projection_warning(row: dict[str, Any]) -> str | None:
    if row["id"] == "grok-3":
        return (
            "V2 marks this as a retired historical identity that redirects to Grok 4.3 current billing; "
            "it is not an ordinary active recommendation model."
        )
    if row["defaultSafe"] is False:
        reasons = ", ".join(row.get("blockedFromDefaultReasons", [])) or row["verificationStatus"]
        return f"V2 marks this row as unsafe for default calculations: {reasons}."
    if row["identityType"] != "canonical_model":
        return f"V2 routing behavior: {row['routingBehavior']}."
    return None


def public_note(row: dict[str, Any], original: str | None, legacy: dict[str, Any] | None = None) -> str | None:
    """Explain billing without changing price selection or hiding unrelated warnings."""
    if row["verificationStatus"] != "verified":
        return original
    charges = row.get("pricingComponents") or []
    reasons = set(row.get("blockedFromDefaultReasons", []))
    if row["canonicalInternalId"] in {"openai/chatgpt-chat-latest", "cohere/aya-expanse-32b"} and "binding_unresolved" in reasons:
        return "This model's API identity has not been verified. Select another model to calculate current costs."
    target = row.get("billingModelInternalId")
    redirect = (
        row["lifecycleStatus"] == "retired" and row.get("pricingSourceType") == "redirected_verified_billing"
        and target and target == row.get("redirectTargetInternalId") and charges
        and all(c["pricingId"].startswith(f"price:{target}:") for c in charges)
    )
    if legacy is not None:
        if row["defaultSafe"]:
            return original
        if redirect and reasons == {"retired_identity"}:
            name = target.split("/")[-1]
            return (
                f"This model is retired. Requests using this model ID are redirected to {name}. "
                "The displayed scalar prices are legacy fallback values for historical reference only. "
                f"The pricing components reflect {name} billing rates. Use the billing target’s rates for redirected requests."
            )
        if row["lifecycleStatus"] == "deprecated" and reasons == {"deprecated_identity"}:
            selected = row.get("selectedBillingPriceRecordId")
            for component, field in (("input", "inputPrice"), ("cached_input", "cachedInputPrice"), ("output", "outputPrice")):
                matches = [Decimal(c["amount"]) for c in charges if c["pricingId"] == selected
                           and c["component"] == component and c["modality"] == "text"
                           and c["unit"] == "per_1m_tokens" and c["verificationStatus"] == "verified"]
                if not selected or not is_number(legacy.get(field)) or matches != [Decimal(str(legacy[field]))]:
                    return original
            return (
                "This model is deprecated and excluded from default cost estimates. "
                "The displayed legacy fallback prices match the selected verified billing record. "
                "Check model availability before estimating an existing workload."
            )
        return original

    if row["provider"] == "xai" and row["id"] in {"grok-voice-transcribe-1.0", "grok-voice-transcribe-2.0"}:
        if {c["condition"].get("transport") for c in charges if c["unit"] == "per_hour"} != {"rest", "streaming"}:
            return original
        suffix = " Version 2.0 became the default when no model was specified on 2026-09-17."
        if redirect and target == "xai/grok-voice-transcribe-2.0" and reasons == {"missing_verified_current_price", "retired_identity"}:
            return (
                "This model is retired. Requests using this model ID are redirected to grok-voice-transcribe-2.0. "
                "Pricing components reflect the billing target’s REST file transcription and real-time streaming rates. "
                "Select the applicable rate by transport." + suffix
            )
        if row["id"] == "grok-voice-transcribe-2.0" and row["lifecycleStatus"] == "active" and reasons == {"missing_verified_current_price"}:
            return (
                "REST file transcription and real-time streaming use different hourly rates. "
                "Select the applicable rate by transport in pricing_components." + suffix
            )
    if reasons or not row["defaultSafe"]:
        return original
    if row["provider"] == "deepseek" and row["id"] in {"deepseek-flash", "deepseek-v4-pro"}:
        schedule = row.get("timePricing") or {}
        periods = {p["id"]: p for p in schedule.get("periods", [])}
        if (schedule.get("timezone") == "UTC" and schedule.get("recurrence") == "weekly"
                and set(periods) == {"peak", "off_peak"} and periods["peak"]["calculationDefault"]
                and all(is_number(row.get(k)) and is_number(periods["off_peak"].get(k))
                        and row[k] == periods["peak"].get(k) == 2 * periods["off_peak"][k]
                        for k in ("inputPrice", "cachedInputPrice", "outputPrice"))):
            return ((original + " " if original else "") +
                    "The displayed scalar prices use peak rates. Off-peak rates are 50% lower. "
                    "See time_pricing in prices.json for the recurring UTC schedule. "
                    "Chinese public holidays also qualify for off-peak rates and are not represented separately in that weekly schedule.")
    if row["provider"] == "google-gemini" and row["id"] in {"gemini-3.5-transcribe", "gemini-3.5-transcribe-live"}:
        if not original and {(c["component"], c["modality"], c["condition"]["processingMode"]) for c in charges} == {
            ("input", "audio", "standard"), ("output", "text", "standard"),
        }:
            return (
                "Audio input and text output are priced separately. This export provides standard rates only. "
                "Do not assume caching or discounted processing rates apply."
            )
    return original


def fallback_warning(row: dict[str, Any]) -> str:
    return (
        f"V2 has no default-safe current price for this row ({row['verificationStatus']}); "
        "displayed price is a legacy fallback and must not be treated as V2 verified pricing."
    )


def public_pricing_tiers(
    row: dict[str, Any],
    last_verified_at: str | None,
    checked_at: str | None,
) -> list[dict[str, Any]]:
    return [
        {
            "id": tier["id"],
            "pricing_id": tier["pricingId"],
            "label": tier["label"],
            "context_class": tier["contextClass"],
            "calculation_default": tier["calculationDefault"],
            "prompt_token_threshold": tier["promptTokenThreshold"],
            "comparison": tier["comparison"],
            "token_basis": tier["tokenBasis"],
            "cached_prompt_tokens_included": tier["cachedPromptTokensIncluded"],
            "whole_request_pricing": tier["wholeRequestPricing"],
            "processing_mode": tier["processingMode"],
            "input_price_per_1m_tokens": tier["inputPrice"],
            "cached_input_price_per_1m_tokens": (
                tier.get("cachedInputPrice") if is_number(tier.get("cachedInputPrice")) else None
            ),
            "output_price_per_1m_tokens": tier["outputPrice"],
            "currency": tier["currency"],
            "pricing_unit": "1M tokens",
            "official_source_url": row["officialSourceUrl"],
            "source_refs": list(tier["sourceRefs"]),
            "last_verified_at": last_verified_at,
            "checked_at": checked_at,
            "verification_status": tier["verificationStatus"],
        }
        for tier in row.get("pricingTiers", [])
    ]


def public_pricing_components(row: dict[str, Any]) -> list[dict[str, Any]]:
    source_url_by_ref = dict(zip(row.get("sourceRefs", []), row.get("sourceUrls", []), strict=True))
    public_components = []
    for component in sorted(
        row.get("pricingComponents", []),
        key=lambda item: (item["pricingId"], item["chargeId"]),
    ):
        amount = component.get("amount")
        if not isinstance(amount, str):
            raise ValueError(f"component amount must remain a decimal string for {row['provider']}/{row['id']}")
        try:
            if Decimal(amount) < 0:
                raise ValueError
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"invalid component amount for {row['provider']}/{row['id']}: {amount}") from exc
        status = component.get("verificationStatus")
        if status not in PUBLIC_VERIFICATION_STATUSES:
            raise ValueError(f"unsupported public component verification status: {status}")
        source_refs = sorted(component.get("sourceRefs", []))
        try:
            source_urls = [source_url_by_ref[source_ref] for source_ref in source_refs]
        except KeyError as exc:
            raise ValueError(
                f"unresolvable component source ref for {row['provider']}/{row['id']}: {exc.args[0]}"
            ) from exc
        condition = component["condition"]
        tier_selection = condition.get("tierSelection")
        public_condition = {
            "processing_mode": condition["processingMode"],
            "context_class": condition["contextClass"],
            "prompt_token_threshold": condition.get("promptTokenThreshold"),
            "tier_selection": None if tier_selection is None else {
                "comparison": tier_selection["comparison"],
                "token_basis": tier_selection["tokenBasis"],
                "cached_prompt_tokens_included": tier_selection["cachedPromptTokensIncluded"],
                "whole_request_pricing": tier_selection["wholeRequestPricing"],
            },
            "region_policy": condition["regionPolicy"],
            "effective_from": condition.get("effectiveFrom"),
            "effective_until": condition.get("effectiveUntil"),
        }
        if condition.get("promotion") is not None:
            promotion = condition["promotion"]
            public_condition["promotion"] = {
                "label": promotion["label"], "discount_percent": promotion["discountPercent"],
                "duration_text": promotion["durationText"], "price_basis": promotion["priceBasis"],
                "list_charges": [{"charge_id": c["chargeId"], "component": c["component"], "modality": c["modality"], "unit": c["unit"], "amount": c["amount"]} for c in promotion["listCharges"]],
            }
        if condition.get("transport") is not None:
            public_condition["transport"] = condition["transport"]
        usage_tier = condition.get("usageTier")
        if usage_tier is not None:
            public_condition["usage_tier"] = {
                "metric": usage_tier["metric"],
                "tier_start": usage_tier["tierStart"],
                "tier_end": usage_tier["tierEnd"],
                "billing_period": usage_tier["billingPeriod"],
                "tier_mode": usage_tier["tierMode"],
                "usage_scope": usage_tier["usageScope"],
                "free_allowance": usage_tier["freeAllowance"],
            }
        optional_condition_fields = {
            "regionSelector": "region_selector",
            "defaultAvailabilityStatus": "default_availability_status",
            "availabilityRules": "availability_rules",
            "priceAdjustments": "price_adjustments",
        }
        for internal_name, public_name in optional_condition_fields.items():
            if condition.get(internal_name) is not None:
                public_condition[public_name] = condition[internal_name]
        public_component = {
                "pricing_id": component["pricingId"],
                "charge_id": component["chargeId"],
                "component": component["component"],
                "amount": amount,
                "unit": component["unit"],
                "currency": component["currency"],
                "modality": component["modality"],
                "condition": public_condition,
                "calculation_default": component["calculationDefault"],
                "source_refs": source_refs,
                "source_urls": source_urls,
                "verification_status": status,
            }
        for internal_name, public_name in (
            ("checkedAt", "checked_at"),
            ("verifiedAt", "last_verified_at"),
            ("billingNote", "billing_note"),
        ):
            if component.get(internal_name) is not None:
                public_component[public_name] = component[internal_name]
        if component.get("alternativeGroup") is not None:
            public_component["alternative_group"] = component["alternativeGroup"]
        if component.get("optionalFeature") is not None:
            public_component["optional_feature"] = component["optionalFeature"]
        public_components.append(public_component)
    return public_components


def public_model_selection(row: dict[str, Any]) -> dict[str, Any] | None:
    selection = row.get("modelSelection")
    if selection is None:
        return None
    source_url_by_ref = dict(zip(row.get("sourceRefs", []), row.get("sourceUrls", []), strict=True))
    source_refs = sorted(selection["sourceRefs"])
    return {
        "default_when_model_omitted": selection["defaultWhenModelOmitted"],
        "explicit_model_id_supported": selection["explicitModelIdSupported"],
        "source_refs": source_refs,
        "source_urls": [source_url_by_ref[source_ref] for source_ref in source_refs],
        "checked_at": selection["checkedAt"],
        "verified_at": selection["verifiedAt"],
    }


def public_conditional_usage_allowances(row: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "allowance_id": allowance["allowanceId"],
            "offer_type": allowance["offerType"],
            "eligibility": {
                "customer_status": allowance["eligibility"]["customerStatus"],
                "account_plan": allowance["eligibility"]["accountPlan"],
            },
            "metric": allowance["metric"],
            "allowance": allowance["allowance"],
            "billing_period": allowance["billingPeriod"],
            "usage_scope": allowance["usageScope"],
            "duration": {
                "value": allowance["duration"]["value"],
                "unit": allowance["duration"]["unit"],
                "starts_on": allowance["duration"]["startsOn"],
            },
            "region_selector": allowance["regionSelector"],
            "source_refs": allowance["sourceRefs"],
            "source_urls": allowance["sourceUrls"],
            "verification_status": allowance["verificationStatus"],
            "checked_at": allowance["checkedAt"],
            "verified_at": allowance["verifiedAt"],
            "note": allowance["note"],
        }
        for allowance in row.get("conditionalUsageAllowances", [])
    ]


def non_token_summary(components: list[dict[str, Any]]) -> dict[str, Any]:
    non_token_components = [item for item in components if item["unit"] != "per_1m_tokens"]
    if len(non_token_components) != 1:
        return {
            "unit_price": None,
            "billing_unit": None,
            "billing_quantity": None,
            "pricing_dimension": None,
        }
    component = non_token_components[0]
    return {
        "unit_price": float(Decimal(component["amount"])),
        "billing_unit": component["unit"],
        "billing_quantity": billing_quantity(component["unit"]),
        "pricing_dimension": component["component"],
    }


def billing_quantity(unit: str) -> int:
    # Like per_1m_tokens, a per_1m_characters price represents one million
    # underlying billed units; only the measured quantity differs.
    if unit == "per_1m_characters":
        return 1_000_000
    if unit == "per_1000_pages":
        return 1_000
    return 1



def load_website_models(website_repo: Path, website_ref: str) -> list[dict[str, Any]]:
    if website_ref == "WORKTREE":
        rows = read_json(website_repo / "data" / "model-pricing.json")
        if not isinstance(rows, list):
            raise ValueError("Website data/model-pricing.json must be a JSON array")
        return rows
    result = subprocess.run(
        ["git", "-C", str(website_repo), "show", f"{website_ref}:data/model-pricing.json"],
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    rows = json.loads(result.stdout)
    if not isinstance(rows, list):
        raise ValueError("Website data/model-pricing.json must be a JSON array")
    return rows


def load_website_projection(website_repo: Path, website_ref: str) -> dict[str, Any]:
    relative_path = "data/pricing-v2-projection/model-pricing.v2.json"
    if website_ref == "WORKTREE":
        projection = read_json(website_repo / relative_path)
    else:
        result = subprocess.run(
            ["git", "-C", str(website_repo), "show", f"{website_ref}:{relative_path}"],
            check=True,
            capture_output=True,
            encoding="utf-8",
        )
        projection = json.loads(result.stdout)
    if not isinstance(projection, dict) or not isinstance(projection.get("models"), list):
        raise ValueError("Website pricing projection must contain a models array")
    return projection


def expected_public_keys(projection: dict[str, Any]) -> set[tuple[str, str]]:
    return {
        (row["provider"], row["id"])
        for row in projection["models"]
        if row["publicExposure"] == "public"
    }


def build_public_records(
    projection: dict[str, Any],
    legacy_models: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    legacy_by_id = {row["id"]: row for row in legacy_models}
    records: list[dict[str, Any]] = []

    for row in projection["models"]:
        if row["publicExposure"] != "public":
            continue
        if "excluded_default_candidate" in row.get("blockedFromDefaultReasons", []):
            continue

        legacy = legacy_by_id.get(row["id"])
        has_current_price = is_number(row.get("inputPrice")) and is_number(row.get("outputPrice"))
        components = public_pricing_components(row)
        billing = non_token_summary(components)
        if row["canonicalInternalId"] == "cohere/aya-expanse-32b" and "binding_unresolved" in row["blockedFromDefaultReasons"]:
            # Reference prices only. No billing record is selected for this identity.
            rates = {c["component"]: float(c["amount"]) for c in components}
            row = {**row, "inputPrice": rates["input"], "outputPrice": rates["output"]}
            has_current_price = True
        if has_current_price:
            warning = projection_warning(row)
            last_verified_at = date_only(row.get("verifiedAt"))
            checked_at = date_only(row.get("checkedAt"))
            tiers = public_pricing_tiers(row, last_verified_at, checked_at)
            records.append(
                {
                    "provider_id": row["provider"],
                    "provider": PROVIDER_DISPLAY.get(row["provider"], row["provider"]),
                    "model_id": row["id"],
                    "model": row["model"],
                    "input_price_per_1m_tokens": row["inputPrice"],
                    "cached_input_price_per_1m_tokens": (
                        row.get("cachedInputPrice") if is_number(row.get("cachedInputPrice")) else None
                    ),
                    "output_price_per_1m_tokens": row["outputPrice"],
                    "currency": "USD",
                    "pricing_unit": "1M tokens",
                    "status": row["status"],
                    "availability": row["availability"],
                    "official_source_url": row["officialSourceUrl"],
                    "verification_status": row["verificationStatus"],
                    "last_verified_at": last_verified_at,
                    "checked_at": checked_at,
                    "effective_from": row.get("selectedPriceEffectiveFrom"),
                    "effective_until": row.get("selectedPriceEffectiveUntil"),
                    "notes": public_note(row, warning if warning is not None else (legacy.get("priceNote", "") if legacy else "")),
                    "pricing_tier_count": len(tiers),
                    "pricing_tiers": tiers,
                    "time_pricing": row.get("timePricing"),
                    "pricing_components": components,
                    **billing,
                }
            )
            continue

        if legacy is None and components:
            records.append(
                {
                    "provider_id": row["provider"],
                    "provider": PROVIDER_DISPLAY.get(row["provider"], row["provider"]),
                    "model_id": row["id"],
                    "model": row["model"],
                    "input_price_per_1m_tokens": None,
                    "cached_input_price_per_1m_tokens": None,
                    "output_price_per_1m_tokens": None,
                    "currency": "USD",
                    "pricing_unit": "1M tokens" if all(component["unit"] == "per_1m_tokens" for component in components) else None,
                    "status": row["status"],
                    "availability": row["availability"],
                    "official_source_url": row["officialSourceUrl"],
                    "verification_status": row["verificationStatus"],
                    "last_verified_at": date_only(row.get("verifiedAt")),
                    "checked_at": date_only(row.get("checkedAt")),
                    "effective_from": (
                        row.get("selectedPriceEffectiveFrom")
                        if row.get("selectedPriceEffectiveFrom") is not None
                        else components[0]["condition"]["effective_from"]
                    ),
                    "effective_until": (
                        row.get("selectedPriceEffectiveUntil")
                        if row.get("selectedPriceEffectiveUntil") is not None
                        # An open January schedule must not inherit the end
                        # of its retained 2026 TTS evidence.
                        or (row["canonicalInternalId"] in {
                            "google-gemini/gemini-3.8-flash-tts",
                            "google-gemini/gemini-3.8-flash-lite-tts",
                        } and row.get("selectedPriceEffectiveFrom") == "2027-01-01")
                        else components[0]["condition"]["effective_until"]
                    ),
                    "notes": public_note(row, row.get("billingNote") or projection_warning(row)),
                    "pricing_tier_count": 0,
                    "pricing_tiers": [],
                    "time_pricing": row.get("timePricing"),
                    "pricing_components": components,
                    **billing,
                }
            )
            continue

        if legacy is None:
            continue
        tiers = []
        if row["lifecycleStatus"] == "retired" and not row.get("billingModelInternalId"):
            tiers = public_pricing_tiers(row, date_only(row.get("verifiedAt")), date_only(row.get("checkedAt")))
        warning = (f"Retired on {row['retirementDate']}. These legacy fallback prices are for historical reference only and must not be treated as V2 verified pricing."
                   if tiers else fallback_warning(row))
        records.append(
            {
                "provider_id": row["provider"],
                "provider": legacy["provider"],
                "model_id": legacy["id"],
                "model": legacy["model"],
                "input_price_per_1m_tokens": legacy.get("inputPrice"),
                "cached_input_price_per_1m_tokens": legacy.get("cachedInputPrice"),
                "output_price_per_1m_tokens": legacy.get("outputPrice"),
                "currency": "USD",
                "pricing_unit": "1M tokens",
                "status": row["status"],
                "availability": legacy["availability"],
                "official_source_url": row["officialSourceUrl"],
                "verification_status": row["verificationStatus"],
                "last_verified_at": date_only(row.get("verifiedAt")),
                "checked_at": date_only(row.get("checkedAt")),
                "effective_from": (components[0]["condition"]["effective_from"]
                                   if row["canonicalInternalId"] == "openai/chatgpt-chat-latest" and components
                                   else row.get("selectedPriceEffectiveFrom")),
                "effective_until": row.get("selectedPriceEffectiveUntil"),
                "notes": public_note(row, warning, legacy),
                "pricing_tier_count": len(tiers),
                "pricing_tiers": tiers,
                "time_pricing": row.get("timePricing"),
                "pricing_components": components,
                **billing,
            }
        )

    projection_by_key = {(row["provider"], row["id"]): row for row in projection["models"]}
    for record in records:
        projection_row = projection_by_key[(record["provider_id"], record["model_id"])]
        record["released_at"] = projection_row.get("releasedAt")
        if "accessStatus" in projection_row:
            record["access_status"] = projection_row.get("accessStatus", "unknown")
            record["access_checked_at"] = projection_row.get("accessCheckedAt")
            record["access_evidence"] = projection_row.get("accessEvidence", [])
            record["binding_status"] = projection_row.get("bindingStatus", "unresolved")
            record["binding_evidence"] = projection_row.get("bindingEvidence", [])
        record["conditional_usage_allowances"] = public_conditional_usage_allowances(projection_row)
        record["model_selection"] = public_model_selection(projection_row)

    actual_keys = {(row["provider_id"], row["model_id"]) for row in records}
    expected_keys = expected_public_keys(projection)
    if actual_keys != expected_keys:
        missing = sorted(expected_keys - actual_keys)
        extra = sorted(actual_keys - expected_keys)
        raise ValueError(f"public projection key mismatch; missing={missing}, extra={extra}")
    return records


def build_export(
    projection: dict[str, Any],
    metadata: dict[str, Any],
    legacy_models: list[dict[str, Any]],
    *, schema_version: str = PUBLIC_SCHEMA_VERSION,
) -> dict[str, Any]:
    if schema_version not in SUPPORTED_PUBLIC_SCHEMA_VERSIONS:
        raise ValueError("Unsupported public export schema version")
    records = build_public_records(projection, legacy_models)
    provider_count = len({row["provider_id"] for row in records})
    source_count = len({row["official_source_url"] for row in records if row["official_source_url"]})
    payload = {
        "metadata": {
            "name": metadata["dataset_name"],
            "version": metadata["dataset_version"],
            "schema_version": schema_version,
            "page_url": DATASET_PAGE_URL,
            "last_updated": metadata["last_verified_at"],
            "last_verified_at": metadata["last_verified_at"],
            "generated_at": metadata["generated_at"],
            "provider_count": provider_count,
            "record_count": len(records),
            "official_source_count": source_count,
            "currency": "USD",
            "pricing_unit": "Multiple billing units",
            "statistics_scope": "public pricing records returned by the public pricing adapter with Pricing V2 enabled",
            "null_value_meaning": (
                "Not listed, not published, not applicable, or not currently available in the dataset; "
                "null is not zero."
            ),
            "features": {
                "pricing_components": "Full conditional pricing components; [] when none apply.",
                "pricing_components_json": "Compact CSV JSON serialization of pricing_components.",
                "time_pricing": "Structured request-time pricing schedule; null when no temporal pricing applies.",
                "time_pricing_json": "Compact CSV JSON serialization of time_pricing.",
                "unit_price": "Primary non-token unit price; null for token-priced rows.",
                "billing_unit": "Machine-readable non-token billing unit.",
                "billing_quantity": "Quantity represented by unit_price.",
                "pricing_dimension": "Billable non-token dimension.",
                "conditional_usage_allowances": "Eligibility-scoped recurring allowances that remain separate from standard paid tiers.",
                "conditional_usage_allowances_json": "Compact CSV JSON serialization of conditional_usage_allowances.",
                "model_selection": "Independent model-default and explicit-ID support metadata; null when not published.",
                "model_selection_json": "Compact CSV JSON serialization of model_selection.",
            },
        },
        "records": records,
    }
    if any("access_status" in record for record in records):
        payload["metadata"]["features"].update({
                "access_status": "Independent official API access: public/existing_users_only/invite_only/restricted/unknown; not production selector enforcement.",
                "access_checked_at": "UTC timestamp of successful access verification, independent of pricing freshness.",
                "access_evidence": "Official access claim scope, exact official model ID, source reference and URL.",
                "access_evidence_json": "Compact CSV JSON serialization; appended additive column.",
                "binding_status": "Independent approved/unresolved local-to-official identity decision.",
                "binding_evidence_json": "Compact CSV JSON serialization; appended additive column.",
        })
    validate_payload(payload, projection)
    return payload


def parse_date(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def validate_payload(
    payload: dict[str, Any],
    projection: dict[str, Any],
    now: datetime | None = None,
) -> None:
    now = now or datetime.now(timezone.utc)
    records = payload["records"]
    metadata = payload["metadata"]
    keys = [(row["provider_id"], row["model_id"]) for row in records]
    if len(keys) != len(set(keys)):
        raise ValueError("Hugging Face export contains duplicate provider_id + model_id")
    if set(keys) != expected_public_keys(projection):
        raise ValueError("Hugging Face export key set differs from the public Website projection")
    if metadata["record_count"] != len(records):
        raise ValueError("Hugging Face metadata record_count mismatch")
    if metadata["provider_count"] != len({row["provider_id"] for row in records}):
        raise ValueError("Hugging Face metadata provider_count mismatch")

    projection_by_key = {(row["provider"], row["id"]): row for row in projection["models"]}
    for row in records:
        key = (row["provider_id"], row["model_id"])
        canonical = projection_by_key[key]
        expected_verified = date_only(canonical.get("verifiedAt"))
        expected_checked = date_only(canonical.get("checkedAt"))
        if row["official_source_url"] != canonical["officialSourceUrl"]:
            raise ValueError(f"official source mismatch for {key[0]}/{key[1]}")
        if row["verification_status"] != canonical["verificationStatus"]:
            raise ValueError(f"verification status mismatch for {key[0]}/{key[1]}")
        if row["last_verified_at"] != expected_verified:
            raise ValueError(f"verifiedAt mismatch for {key[0]}/{key[1]}")
        if row["checked_at"] != expected_checked:
            raise ValueError(f"checkedAt mismatch for {key[0]}/{key[1]}")
        if canonical.get("verifiedAt") is None and row["last_verified_at"] is not None:
            raise ValueError(f"checkedAt/generatedAt substituted for verifiedAt: {key[0]}/{key[1]}")
        for field in NUMERIC_FIELDS:
            value = row[field]
            if value is not None and (not is_number(value) or value < 0):
                raise ValueError(f"invalid numeric price for {row['provider_id']}/{row['model_id']} {field}")
        if row["currency"] != "USD":
            raise ValueError(f"invalid unit or currency for {row['provider_id']}/{row['model_id']}")
        expected_components = public_pricing_components(canonical)
        if row["billing_unit"] is None:
            has_usage_tiers = any(
                component.get("condition", {}).get("usage_tier") is not None
                for component in row.get("pricing_components", [])
            )
            has_structured_non_token = any(
                component["unit"] != "per_1m_tokens"
                for component in row.get("pricing_components", [])
            )
            has_token_summary = any(row[field] is not None for field in NUMERIC_FIELDS)
            if has_usage_tiers or (has_structured_non_token and not has_token_summary):
                if row["pricing_unit"] is not None or any(row[field] is not None for field in ("unit_price", "billing_quantity", "pricing_dimension")):
                    raise ValueError(f"structured non-token pricing must not be flattened for {row['provider_id']}/{row['model_id']}")
            elif row["pricing_unit"] != "1M tokens":
                raise ValueError(f"invalid token unit for {row['provider_id']}/{row['model_id']}")
        else:
            if row["pricing_unit"] is not None or not is_number(row["unit_price"]):
                raise ValueError(f"invalid non-token unit for {row['provider_id']}/{row['model_id']}")
            expected_summary = non_token_summary(expected_components)
            if any(row[field] != expected_summary[field] for field in ("unit_price", "billing_unit", "billing_quantity", "pricing_dimension")):
                raise ValueError(f"invalid non-token billing summary for {row['provider_id']}/{row['model_id']}")
        tiers = row.get("pricing_tiers", [])
        if row.get("pricing_tier_count") != len(tiers):
            raise ValueError(f"pricing tier count mismatch for {row['provider_id']}/{row['model_id']}")
        for tier in tiers:
            for field in NUMERIC_FIELDS:
                value = tier[field]
                if value is not None and (not is_number(value) or value < 0):
                    raise ValueError(f"invalid tier price for {row['provider_id']}/{row['model_id']} {field}")
            if tier["official_source_url"] != canonical["officialSourceUrl"]:
                raise ValueError(f"tier official source mismatch for {key[0]}/{key[1]}")
            if tier["last_verified_at"] != expected_verified:
                raise ValueError(f"tier verifiedAt mismatch for {key[0]}/{key[1]}")
            if tier["checked_at"] != expected_checked:
                raise ValueError(f"tier checkedAt mismatch for {key[0]}/{key[1]}")
        components = row.get("pricing_components", [])
        if components != expected_components:
            raise ValueError(f"pricing component mismatch for {key[0]}/{key[1]}")
        if row.get("time_pricing") != canonical.get("timePricing"):
            raise ValueError(f"time pricing mismatch for {key[0]}/{key[1]}")
        if row.get("conditional_usage_allowances") != public_conditional_usage_allowances(canonical):
            raise ValueError(f"conditional usage allowance mismatch for {key[0]}/{key[1]}")
        if row.get("model_selection") != public_model_selection(canonical):
            raise ValueError(f"model selection mismatch for {key[0]}/{key[1]}")
        verified = row.get("last_verified_at")
        if verified and parse_date(verified) > now:
            raise ValueError(f"future last_verified_at for {row['provider_id']}/{row['model_id']}")

    generated_at = parse_date(metadata["generated_at"])
    if generated_at > now:
        raise ValueError("Hugging Face generated_at is in the future")
    verified_values = [parse_date(row["last_verified_at"]) for row in records if row.get("last_verified_at")]
    if verified_values and generated_at < max(verified_values):
        raise ValueError("Hugging Face generated_at precedes max(last_verified_at)")
    checked_values = [parse_date(row["checked_at"]) for row in records if row.get("checked_at")]
    if checked_values and generated_at < max(checked_values):
        raise ValueError("Hugging Face generated_at precedes max(checked_at)")


def cache_heavy_chat_price(record: dict[str, Any]) -> str | None:
    """Share-weighted price per 1M tokens of the cache-heavy chat mix, or None.

    Uses only the row's own scalar input, cached-input and output prices (the default tier for
    tiered models). Empty unless all three are known and the row is priced per 1M tokens; an
    unknown rate is never treated as zero.
    """
    if record.get("pricing_unit") != "1M tokens":
        return None
    total = Decimal(0)
    for field, share in CACHE_HEAVY_CHAT_SHARES:
        value = record.get(field)
        if not is_number(value):
            return None
        total += Decimal(str(value)) * share
    text = format(total.quantize(Decimal("0.000001")).normalize(), "f")
    return "0" if text in {"-0", ""} else text


def csv_text(
    records: list[dict[str, Any]],
    fieldnames: tuple[str, ...] = CSV_HEADERS,
) -> str:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for record in records:
        serialized = {
            **{key: value for key, value in record.items() if key not in {"pricing_tiers", "time_pricing", "pricing_components", "conditional_usage_allowances", "model_selection"}},
            "access_evidence_json": json.dumps(record.get("access_evidence", []), separators=(",", ":"), ensure_ascii=False),
            "binding_evidence_json": json.dumps(record.get("binding_evidence", []), separators=(",", ":"), ensure_ascii=False),
            "pricing_tiers_json": json.dumps(record["pricing_tiers"], separators=(",", ":"), ensure_ascii=False),
            "time_pricing_json": json.dumps(record["time_pricing"], separators=(",", ":"), ensure_ascii=False),
            "pricing_components_json": json.dumps(record["pricing_components"], separators=(",", ":"), ensure_ascii=False),
            "conditional_usage_allowances_json": json.dumps(record["conditional_usage_allowances"], separators=(",", ":"), ensure_ascii=False),
            "model_selection_json": json.dumps(record["model_selection"], separators=(",", ":"), ensure_ascii=False),
        }
        if CACHE_HEAVY_CHAT_FIELD in fieldnames:
            serialized[CACHE_HEAVY_CHAT_FIELD] = cache_heavy_chat_price(record)
        writer.writerow({field: serialized.get(field) for field in fieldnames})
    return output.getvalue()


def artifact_contents(payload: dict[str, Any]) -> dict[str, str]:
    access_columns = {"access_status", "access_checked_at", "access_evidence_json", "binding_status", "binding_evidence_json"}
    has_access = any("access_status" in row for row in payload["records"])
    columns = CSV_HEADERS if has_access else tuple(k for k in CSV_HEADERS if k not in access_columns)
    viewer_columns = VIEWER_CSV_HEADERS if has_access else tuple(k for k in VIEWER_CSV_HEADERS if k not in access_columns)
    full_csv_payload = csv_text(payload["records"], columns)
    viewer_records = sorted(
        payload["records"],
        key=lambda record: (
            VIEWER_PROVIDER_ORDER.index(record["provider_id"])
            if record["provider_id"] in VIEWER_PROVIDER_ORDER
            else len(VIEWER_PROVIDER_ORDER)
        ),
    )
    viewer_csv_payload = csv_text(viewer_records, viewer_columns)
    return {
        "prices.json": json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        "prices.csv": full_csv_payload,
        "train.csv": viewer_csv_payload,
        "meta.json": json.dumps(payload["metadata"], indent=2, ensure_ascii=False) + "\n",
    }


def write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp_path.write_text(content, encoding="utf-8", newline="\n")
    os.replace(temp_path, path)


def validate_dataset_card_urls(card: str) -> None:
    urls = re.findall(r"https?://[^\s<>)\]},;]+", card)
    for reference in CARD_REFERENCE_URLS:
        if reference not in urls:
            raise ValueError(f"Hugging Face Dataset Card missing clean reference URL {reference}")
    for marker in FORBIDDEN_UTM:
        if marker in card:
            raise ValueError(f"Hugging Face Dataset Card contains legacy {marker}")

    for url in urls:
        parsed = urlsplit(url)
        query = parse_qs(parsed.query, keep_blank_values=True)
        base_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))
        utm_keys = {key for key in query if key.startswith("utm_")}
        if base_url in CARD_REFERENCE_URLS:
            if utm_keys or (base_url == DATASET_PAGE_URL and (parsed.query or parsed.fragment)):
                raise ValueError(f"Hugging Face Dataset Card reference URL must be clean: {url}")
        if not utm_keys:
            continue
        if parsed.hostname != "aicostbudget.com":
            raise ValueError(f"Hugging Face Dataset Card attribution URL has an unexpected host: {url}")
        for marker in REQUIRED_UTM:
            key, value = marker.split("=", 1)
            if query.get(key) != [value]:
                raise ValueError(f"Hugging Face Dataset Card attribution URL missing {marker}: {url}")


def validate_huggingface_artifacts(output_dir: Path = HF_DIR) -> None:
    projection = read_json(PROJECTION_PATH)
    payload = read_json(output_dir / "prices.json")
    validate_payload(payload, projection)
    expected = artifact_contents(payload)
    for name, content in expected.items():
        path = output_dir / name
        if not path.exists() or path.read_text(encoding="utf-8") != content:
            raise ValueError(f"Hugging Face artifact is inconsistent: {path.relative_to(ROOT)}")
    card = (output_dir / "README.md").read_text(encoding="utf-8")
    validate_dataset_card_urls(card)


def preserve_generated_at_for_timestamp_only_change(
    payload: dict[str, Any],
    current: dict[str, Any],
) -> None:
    current_metadata = dict(current.get("metadata", {}))
    expected_metadata = dict(payload["metadata"])
    current_generated_at = current_metadata.pop("generated_at", None)
    expected_metadata.pop("generated_at", None)
    if (
        current_generated_at
        and current.get("records") == payload["records"]
        and current_metadata == expected_metadata
    ):
        payload["metadata"]["generated_at"] = current_generated_at


def preserve_existing_generated_at_for_timestamp_only_change(
    payload: dict[str, Any],
    output_dir: Path,
) -> None:
    current_path = output_dir / "prices.json"
    if not current_path.exists():
        return
    current = read_json(current_path)
    preserve_generated_at_for_timestamp_only_change(payload, current)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build or check the Hugging Face public Website dataset export.")
    parser.add_argument("--website-repo", type=Path, required=True)
    parser.add_argument("--website-ref", default="HEAD")
    parser.add_argument("--output", type=Path, default=HF_DIR)
    parser.add_argument("--generated-at", help="Explicit UTC generation timestamp for deterministic release builds.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()

    canonical_projection = read_json(PROJECTION_PATH)
    projection = load_website_projection(args.website_repo.resolve(), args.website_ref)
    canonical_components = {
        (row["provider"], row["id"]): public_pricing_components(row)
        for row in canonical_projection["models"]
    }
    website_components = {
        (row["provider"], row["id"]): public_pricing_components(row)
        for row in projection["models"]
    }
    if website_components != canonical_components:
        raise ValueError("Website pricing components differ from the canonical Pricing V2 projection")
    canonical_allowances = {
        (row["provider"], row["id"]): public_conditional_usage_allowances(row)
        for row in canonical_projection["models"]
    }
    website_allowances = {
        (row["provider"], row["id"]): public_conditional_usage_allowances(row)
        for row in projection["models"]
    }
    if website_allowances != canonical_allowances:
        raise ValueError("Website conditional usage allowances differ from the canonical Pricing V2 projection")
    metadata = read_json(META_PATH)
    legacy_models = load_website_models(args.website_repo.resolve(), args.website_ref)
    payload = build_export(projection, metadata, legacy_models)
    if args.generated_at:
        payload["metadata"]["generated_at"] = args.generated_at
        validate_payload(payload, projection)
    else:
        preserve_existing_generated_at_for_timestamp_only_change(payload, args.output)
    expected = artifact_contents(payload)

    if args.write:
        for name, content in expected.items():
            write_atomic(args.output / name, content)
        validate_huggingface_artifacts(args.output)
        print(f"wrote Hugging Face export: {len(payload['records'])} records")
        return

    changed = [name for name, content in expected.items() if not (args.output / name).exists() or (args.output / name).read_text(encoding="utf-8") != content]
    if changed:
        raise SystemExit(f"Hugging Face export is stale: {', '.join(changed)}")
    validate_huggingface_artifacts(args.output)
    print(f"Hugging Face export is in sync: {len(payload['records'])} records")


if __name__ == "__main__":
    main()
