from __future__ import annotations

import argparse
import copy
import os
import tempfile
import hashlib
try:
    import lifecycle_authority
except ModuleNotFoundError:
    from scripts import lifecycle_authority
try:
    from sql_seed import render_sql_seed
except ModuleNotFoundError:
    from scripts.sql_seed import render_sql_seed
import subprocess
try:
    from access_metadata import canonical_facts, validate_facts, resolve_authoritative_facts, register_sources, project_facts, resolve_projection_metadata, validate_projected_metadata, apply_approved_aliases
except ModuleNotFoundError:
    from scripts.access_metadata import canonical_facts, validate_facts, resolve_authoritative_facts, register_sources, project_facts, resolve_projection_metadata, validate_projected_metadata, apply_approved_aliases

import json
import math
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

try:
    from lib import CANONICAL, ROOT, is_build_file_url
except ModuleNotFoundError:
    from scripts.lib import CANONICAL, ROOT, is_build_file_url
try:
    from pricing_contract import (
        PricingContractError,
        normalize_conditional_usage_allowances,
        normalize_canonical_price_records,
        validate_model_price_records,
    )
except ModuleNotFoundError:
    from scripts.pricing_contract import (
        PricingContractError,
        normalize_conditional_usage_allowances,
        normalize_canonical_price_records,
        validate_model_price_records,
    )

PREVIEW = ROOT / "data" / "pricing-v2-preview"
GENERATED = PREVIEW / "generated"
WEBSITE_DATASET = Path(r"D:\ai-cost-control-tool\aicostguard-english\data\model-pricing.json")

PROVIDER_SLUGS = {
    "OpenAI": "openai",
    "Anthropic": "anthropic",
    "Google": "google-gemini",
    "Google Gemini": "google-gemini",
    "xAI": "xai",
    "DeepSeek": "deepseek",
    "Mistral AI": "mistral-ai",
    "Cohere": "cohere",
    "Moonshot AI": "moonshot-ai",
    "Alibaba": "alibaba-qwen",
    "Alibaba Qwen": "alibaba-qwen",
    "Meta": "meta",
    "Perplexity": "perplexity",
    "Amazon Nova": "amazon-nova",
    "Z.ai (Zhipu)": "zhipu-ai",
    "MiniMax": "minimax",
}

PROVIDER_DISPLAY = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "google-gemini": "Google",
    "google-cloud": "Google Cloud",
    "aws": "Amazon Web Services",
    "azure": "Microsoft Azure",
    "xai": "xAI",
    "deepseek": "DeepSeek",
    "mistral-ai": "Mistral AI",
    "cohere": "Cohere",
    "moonshot-ai": "Moonshot AI",
    "alibaba-qwen": "Alibaba",
    "meta": "Meta",
    "perplexity": "Perplexity",
    "amazon-nova": "Amazon Nova",
    "zhipu-ai": "Z.ai (Zhipu)",
    "minimax": "MiniMax",
}

OFFICIAL_DOMAINS = {
    "openai": ("platform.openai.com", "developers.openai.com", "openai.com"),
    "anthropic": ("docs.anthropic.com", "platform.claude.com", "anthropic.com"),
    "google-gemini": ("ai.google.dev", "blog.google"),
    "google-cloud": ("cloud.google.com", "docs.cloud.google.com", "developers.google.com"),
    "aws": ("aws.amazon.com", "docs.aws.amazon.com", "pricing.us-east-1.amazonaws.com"),
    "azure": ("azure.microsoft.com", "learn.microsoft.com", "prices.azure.com"),
    "xai": ("docs.x.ai", "x.ai"),
    "deepseek": ("api-docs.deepseek.com", "deepseek.com"),
    "mistral-ai": ("mistral.ai",),
    "cohere": ("cohere.com", "docs.cohere.com"),
    "moonshot-ai": ("platform.kimi.ai", "kimi.ai", "kimi.com", "moonshot.ai"),
    "alibaba-qwen": ("www.alibabacloud.com", "alibabacloud.com", "qwen.ai"),
    "meta": ("dev.meta.ai", "meta.ai"),
    "perplexity": ("docs.perplexity.ai", "perplexity.ai"),
    "amazon-nova": ("pricing.us-east-1.amazonaws.com", "aws.amazon.com", "docs.aws.amazon.com"),
    "zhipu-ai": ("docs.z.ai", "z.ai"),
    "minimax": ("platform.minimax.io", "minimax.io"),
}

DEEPSEEK_V4_FLASH_RETIREMENT_AT = "2026-09-10T04:00:00Z"

IDENTITY_COLLAPSE = {
    ("deepseek", "deepseek-chat"): {
        "identityType": "alias",
        "target": "deepseek/deepseek-v4-flash",
        "routingBehavior": "compatibility_alias_non_thinking_until_2026-07-24T15:59:00Z",
        "routingDetails": {
            "mode": "non_thinking",
            "effectiveUntil": "2026-07-24T15:59:00Z",
            "semantics": "Compatibility alias for non-thinking mode.",
        },
    },
    ("deepseek", "deepseek-reasoner"): {
        "identityType": "alias",
        "target": "deepseek/deepseek-v4-flash",
        "routingBehavior": "compatibility_alias_thinking_until_2026-07-24T15:59:00Z",
        "routingDetails": {
            "mode": "thinking",
            "effectiveUntil": "2026-07-24T15:59:00Z",
            "semantics": "Compatibility alias for thinking mode.",
        },
    },
    ("xai", "grok-3"): {
        "identityType": "historical_reference",
        "target": "xai/grok-4.3",
        "routingBehavior": "retired_redirects_to_grok-4.3_current_billing",
        "routingDetails": {
            "redirectTargetInternalId": "xai/grok-4.3",
            "billingModelInternalId": "xai/grok-4.3",
            "replacementInternalId": None,
            "semantics": "Retired slug is retained for history and redirects to Grok 4.3 for current billing.",
        },
    },
}

REVIEW_REQUIRED_IDS = {
    ("openai", "gpt-4.1"),
    ("openai", "gpt-4.1-mini"),
    ("openai", "gpt-4.1-nano"),
}

PROMOTED_CANONICAL_KEYS = {
    ("anthropic", "claude-fable-5"),
    ("google-gemini", "gemini-3.1-flash-lite"),
    ("google-gemini", "gemini-3.5-flash"),
    ("openai", "gpt-5.4"),
    ("openai", "gpt-5.4-nano"),
    ("openai", "gpt-5.4-pro"),
    ("openai", "gpt-5.5-pro"),
}

VERIFIED_PUBLIC_ONLY_KEYS = {
    ("cohere", "parse-v5.0"),
    ("google-gemini", "gemini-3.5-transcribe"),
    ("google-gemini", "gemini-3.5-transcribe-live"),
    ("deepseek", "deepseek-flash"),
    ("deepseek", "deepseek-v4-flash"),
    ("deepseek", "deepseek-v4-flash-vision-exp"),
}

MERGED_DUPLICATES = {}

MODEL_AVAILABILITY_OVERRIDES = {
    ("anthropic", "claude-opus-5"): "Standard",
    ("google-gemini", "gemini-3.5-transcribe"): "Standard",
    ("google-gemini", "gemini-3.5-transcribe-live"): "Standard",
}

PHASE25_OFFICIAL_COMPLETION = {
    "price:anthropic/claude-fable-5:standard:short:current": "https://platform.claude.com/docs/en/about-claude/pricing",
    "price:anthropic/claude-fable-5:batch:short:current": "https://platform.claude.com/docs/en/about-claude/pricing",
    "price:google-gemini/gemini-3.1-flash-lite:standard:short:current": "https://ai.google.dev/gemini-api/docs/pricing",
    "price:google-gemini/gemini-3.1-flash-lite:batch:short:current": "https://ai.google.dev/gemini-api/docs/pricing",
    "price:google-gemini/gemini-3.5-flash:standard:short:current": "https://ai.google.dev/gemini-api/docs/pricing",
    "price:google-gemini/gemini-3.5-flash:batch:short:current": "https://ai.google.dev/gemini-api/docs/pricing",
    "price:openai/gpt-5.4:standard:short:current": "https://developers.openai.com/api/docs/pricing",
    "price:openai/gpt-5.4:batch:short:current": "https://developers.openai.com/api/docs/pricing",
    "price:openai/gpt-5.4-nano:standard:short:current": "https://developers.openai.com/api/docs/pricing",
    "price:openai/gpt-5.4-nano:batch:short:current": "https://developers.openai.com/api/docs/pricing",
    "price:openai/gpt-5.4-pro:standard:short:current": "https://developers.openai.com/api/docs/pricing",
    "price:openai/gpt-5.4-pro:batch:short:current": "https://developers.openai.com/api/docs/pricing",
    "price:openai/gpt-5.5-pro:standard:short:current": "https://developers.openai.com/api/docs/pricing",
    "price:openai/gpt-5.5-pro:batch:short:current": "https://developers.openai.com/api/docs/pricing",
    "price:anthropic/claude-fable-5:standard:short:website-preview": "https://platform.claude.com/docs/en/about-claude/pricing",
    "price:anthropic/claude-mythos-5:standard:short:website-preview": "https://platform.claude.com/docs/en/about-claude/pricing",
    "price:anthropic/claude-opus-4.1:standard:short:website-preview": "https://platform.claude.com/docs/en/about-claude/pricing",
    "price:anthropic/claude-opus-5:standard:short:current": "https://platform.claude.com/docs/en/about-claude/pricing",
    "price:anthropic/claude-opus-5:batch:short:current": "https://platform.claude.com/docs/en/about-claude/pricing",
    "price:cohere/aya-expanse-32b:standard:short:current": "https://cohere.com/pricing",
    "price:cohere/command-r-plus-08-2024:standard:short:current": "https://cohere.com/pricing",
    "price:google-gemini/gemini-3-flash-preview:standard:short:website-preview": "https://ai.google.dev/gemini-api/docs/pricing",
    "price:google-gemini/gemini-3.1-flash-lite:standard:short:website-preview": "https://ai.google.dev/gemini-api/docs/pricing",
    "price:mistral-ai/mistral-large:standard:short:current": "https://mistral.ai/pricing/",
    "price:openai/chatgpt-chat-latest:standard:short:website-preview": "https://developers.openai.com/api/docs/pricing",
    "price:openai/gpt-5.3-codex:standard:short:website-preview": "https://developers.openai.com/api/docs/pricing",
    "price:openai/gpt-5.4:standard:short:website-preview": "https://developers.openai.com/api/docs/pricing",
    "price:openai/gpt-5.4-nano:standard:short:website-preview": "https://developers.openai.com/api/docs/pricing",
    "price:openai/gpt-5.4-pro:standard:short:website-preview": "https://developers.openai.com/api/docs/pricing",
    "price:openai/gpt-5.5-pro:standard:short:website-preview": "https://developers.openai.com/api/docs/pricing",
    "price:xai/grok-build-0.1:standard:short:website-preview": "https://docs.x.ai/developers/models",
}

PHASE25_OFFICIAL_VERIFIED_AT = {
    "price:anthropic/claude-fable-5:standard:short:current": "2026-08-24T08:42:53Z",
    "price:anthropic/claude-fable-5:batch:short:current": "2026-08-24T08:42:53Z",
    "price:google-gemini/gemini-3.1-flash-lite:standard:short:current": "2026-08-24T08:42:53Z",
    "price:google-gemini/gemini-3.1-flash-lite:batch:short:current": "2026-08-24T08:42:53Z",
    "price:google-gemini/gemini-3.5-flash:standard:short:current": "2026-08-24T08:42:53Z",
    "price:google-gemini/gemini-3.5-flash:batch:short:current": "2026-08-24T08:42:53Z",
    "price:openai/gpt-5.4:standard:short:current": "2026-08-24T08:42:53Z",
    "price:openai/gpt-5.4:batch:short:current": "2026-08-24T08:42:53Z",
    "price:openai/gpt-5.4-nano:standard:short:current": "2026-08-24T08:42:53Z",
    "price:openai/gpt-5.4-nano:batch:short:current": "2026-08-24T08:42:53Z",
    "price:openai/gpt-5.4-pro:standard:short:current": "2026-08-24T08:42:53Z",
    "price:openai/gpt-5.4-pro:batch:short:current": "2026-08-24T08:42:53Z",
    "price:openai/gpt-5.5-pro:standard:short:current": "2026-08-24T08:42:53Z",
    "price:openai/gpt-5.5-pro:batch:short:current": "2026-08-24T08:42:53Z",
    "price:anthropic/claude-opus-5:standard:short:current": "2026-08-08T18:00:00Z",
    "price:anthropic/claude-opus-5:batch:short:current": "2026-08-08T18:00:00Z",
    "price:cohere/aya-expanse-32b:standard:short:current": "2026-08-08T18:00:00Z",
    "price:cohere/command-r-plus-08-2024:standard:short:current": "2026-08-08T18:00:00Z",
}

PHASE26_OFFICIAL_COMPLETION = {
    "price:google-gemini/gemini-3.1-pro-preview:standard:short:website-preview": "https://ai.google.dev/gemini-api/docs/pricing",
    "price:google-gemini/gemini-3.5-flash:standard:short:website-preview": "https://ai.google.dev/gemini-api/docs/pricing",
}

PHASE26_EXCLUDED_DEFAULT_MODELS = {
    "cohere/command-a-plus": "official pricing page confirms token-based billing but does not expose a complete current Command A+ pay-as-you-go token price.",
    "openai/gpt-5": "current OpenAI API pricing page does not list gpt-5 current API pricing as a callable default model.",
    "openai/o3": "current OpenAI API pricing page lists o3-deep-research, not a current o3 default API price with cached-input semantics.",
}

PHASE26_BLOCKER_MODEL_IDS = {
    "cohere/command-a-plus",
    "google-gemini/gemini-3.1-pro-preview",
    "google-gemini/gemini-3.5-flash",
    "openai/gpt-5",
    "openai/o3",
}

PHASE26_EXTRA_SOURCE_URLS = {
    ("cohere", "https://docs.cohere.com/docs/models"): {
        "sourceType": "official_model_page",
        "title": "Cohere official model documentation",
        "supports": ["models"],
        "verificationStatus": "verified",
    },
    ("cohere", "https://docs.cohere.com/docs/how-does-cohere-pricing-work"): {
        "sourceType": "official_pricing_page",
        "title": "Cohere official pricing methodology",
        "supports": ["pricing"],
        "verificationStatus": "verified",
    },
    ("openai", "https://developers.openai.com/api/docs/pricing"): {
        "sourceType": "official_pricing_page",
        "title": "OpenAI official API pricing",
        "supports": ["pricing"],
        "verificationStatus": "verified",
    },
    ("openai", "https://developers.openai.com/api/docs/models"): {
        "sourceType": "official_model_page",
        "title": "OpenAI official API models",
        "supports": ["models"],
        "verificationStatus": "verified",
    },
    ("anthropic", "https://www.anthropic.com/news/claude-opus-5"): {
        "sourceType": "official_release_announcement",
        "title": "Anthropic Claude Opus 5 announcement",
        "supports": ["models", "release"],
        "verificationStatus": "verified",
        "checkedAt": "2026-07-29T00:00:00Z",
    },
    ("anthropic", "https://platform.claude.com/docs/en/about-claude/models/overview"): {
        "sourceType": "official_model_docs",
        "title": "Anthropic Claude model overview",
        "supports": ["models", "availability"],
        "verificationStatus": "verified",
        "checkedAt": "2026-07-29T00:00:00Z",
    },
    ("anthropic", "https://platform.claude.com/docs/en/build-with-claude/batch-processing"): {
        "sourceType": "official_pricing_page",
        "title": "Anthropic batch processing documentation",
        "supports": ["pricing", "batch"],
        "verificationStatus": "verified",
        "checkedAt": "2026-07-29T00:00:00Z",
    },
}

def decimal_text(value: Decimal) -> str:
    return format(value.normalize(), "f")


def scale_prices(pricing: dict[str, Any], factors: dict[str, Decimal]) -> dict[str, str]:
    return {
        component: decimal_text(Decimal(str(pricing[component])) * factor)
        for component, factor in factors.items()
    }


def legacy_openai_gpt56_tiers(pricing: dict[str, Any]) -> dict[tuple[str, str], dict[str, str]]:
    standard_short = scale_prices(
        pricing,
        {"input": Decimal(1), "cached_input": Decimal(1), "cache_write": Decimal(1), "output": Decimal(1)},
    )
    standard_long = scale_prices(
        pricing,
        {"input": Decimal(2), "cached_input": Decimal(2), "cache_write": Decimal(2), "output": Decimal("1.5")},
    )
    batch_short = {
        "input": decimal_text(Decimal(str(pricing["batch_input"]))),
        "cached_input": decimal_text(Decimal(str(pricing["cached_input"])) * Decimal("0.5")),
        "cache_write": decimal_text(Decimal(str(pricing["cache_write"])) * Decimal("0.5")),
        "output": decimal_text(Decimal(str(pricing["batch_output"]))),
    }
    batch_long = {component: decimal_text(Decimal(value) * Decimal("0.5")) for component, value in standard_long.items()}
    fast_short = {component: decimal_text(Decimal(value) * Decimal(2)) for component, value in standard_short.items()}
    fast_long = {component: decimal_text(Decimal(value) * Decimal(2)) for component, value in standard_long.items()}
    return {
        ("standard", "short"): standard_short,
        ("standard", "long"): standard_long,
        ("batch", "short"): batch_short,
        ("batch", "long"): batch_long,
        ("flex", "short"): batch_short,
        ("flex", "long"): batch_long,
        ("fast", "short"): fast_short,
        ("fast", "long"): fast_long,
    }


LEGACY_OPENAI_GPT56_CONTEXT_PRICING_MODEL_IDS = {"gpt-5.6-terra", "gpt-5.6-luna"}


def legacy_openai_gpt56_tier_selection(context_class: str) -> dict[str, Any]:
    return {
        "pricingStatus": "current",
        "promptTokenThreshold": 272000,
        "tierSelection": {
            "comparison": "less_than_or_equal" if context_class == "short" else "greater_than",
            "tokenBasis": "total_prompt_tokens",
            "cachedPromptTokensIncluded": True,
            "wholeRequestPricing": True,
        },
    }


def gemini31_pro_tier_selection(context_class: str) -> dict[str, Any]:
    return {
        "pricingStatus": "current",
        "promptTokenThreshold": 200000,
        "tierSelection": {
            "comparison": "less_than_or_equal" if context_class == "short" else "greater_than",
            "tokenBasis": "total_prompt_tokens",
            "cachedPromptTokensIncluded": True,
            "wholeRequestPricing": True,
        },
    }


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def render_json(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True) + "\n"


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_with_retry(path, render_json(value))


def write_text_with_retry(path: Path, value: str) -> None:
    encoded = value.encode("utf-8")
    if path.exists():
        try:
            if path.read_bytes() == encoded:
                return
        except PermissionError:
            pass
    for attempt in range(10):
        try:
            path.write_bytes(encoded)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.1)


def evidence_completeness(price: dict[str, Any], source_by_id: dict[str, dict[str, Any]]) -> str:
    sources = [source_by_id.get(ref) for ref in price.get("sourceRefs", [])]
    if not sources or any(source is None for source in sources):
        return "insufficient"
    if price["verificationStatus"] == "verified":
        if any(
            source["verificationStatus"] == "verified"
            and source.get("checkedAt")
            and source.get("verifiedAt")
            and source.get("officialProviderDomain")
            and source["officialProviderDomain"] in source["url"]
            for source in sources
        ):
            return "complete"
        return "insufficient"
    if any(source.get("officialProviderDomain") for source in sources):
        return "partial"
    return "insufficient"


def build_phase2_evidence_matrix(
    prices: list[dict[str, Any]], sources: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    source_by_id = {source["sourceId"]: source for source in sources}
    matrix = []
    for price in prices:
        resolved_sources = [source_by_id[ref] for ref in price["sourceRefs"] if ref in source_by_id]
        matrix.append(
            {
                "pricingId": price["pricingId"],
                "modelInternalId": price["modelInternalId"],
                "verificationStatus": price["verificationStatus"],
                "sourceRefs": price["sourceRefs"],
                "officialProviderDomain": sorted(
                    {source["officialProviderDomain"] for source in resolved_sources}
                ),
                "sourceType": sorted({source["sourceType"] for source in resolved_sources}),
                "verifiedAt": sorted({source["verifiedAt"] for source in resolved_sources if source.get("verifiedAt")}),
                "priceComponents": [
                    {
                        "chargeId": charge["chargeId"],
                        "component": charge["component"],
                        "modality": charge["modality"],
                        "unit": charge["unit"],
                        "amount": charge["amount"],
                    }
                    for charge in price["charges"]
                ],
                "evidenceCompleteness": evidence_completeness(price, source_by_id),
            }
        )
    return matrix


def build_phase2_conflict_report(
    report: dict[str, Any], identities: list[dict[str, Any]], matrix: list[dict[str, Any]]
) -> dict[str, Any]:
    gpt_family = ["openai/gpt-4.1", "openai/gpt-4.1-mini", "openai/gpt-4.1-nano"]
    identity_by_id = {identity["internalId"]: identity for identity in identities}
    insufficient_verified = [
        row["pricingId"]
        for row in matrix
        if row["verificationStatus"] == "verified" and row["evidenceCompleteness"] != "complete"
    ]
    return {
        "generatedAt": report["generatedAt"],
        "scope": "phase2_official_verification_preview_only",
        "unresolvedIdentitiesBefore": report["unresolvedIdentities"],
        "unresolvedIdentitiesAfter": [
            internal_id
            for internal_id in sorted(identity_by_id)
            if identity_by_id[internal_id]["verificationStatus"] == "review_required"
        ],
        "pricingConflictsBefore": report["pricingConflicts"],
        "pricingConflictsAfter": [
            {"internalId": internal_id, "resolution": "remain_review_required"}
            for internal_id in sorted(identity_by_id)
            if identity_by_id[internal_id]["verificationStatus"] == "review_required"
        ],
        "verificationUpgrades": [],
        "verificationDowngrades": [],
        "provenanceConflictsAfter": insufficient_verified,
        "gpt4_1Family": {
            "finalStatus": "review_required",
            "safeDefaultCalculationPrice": False,
            "reason": "Official OpenAI pricing/model pages did not provide complete current price evidence for the whole GPT-4.1 family during Phase 2 review; Public V1 and Website values are not accepted as final proof.",
            "officialEvidence": [
                "https://developers.openai.com/api/docs/pricing",
                "https://developers.openai.com/api/docs/models",
                "https://developers.openai.com/api/docs/deprecations",
            ],
        },
        "grok3": {
            "identityType": "historical_reference",
            "lifecycleStatus": "retired",
            "routingBehavior": "redirect",
            "redirectTargetInternalId": "xai/grok-4.3",
            "replacementInternalId": None,
            "billingModelInternalId": "xai/grok-4.3",
            "phase2Resolution": "Retain redirect metadata and keep replacement null; do not infer replacement from redirect.",
            "officialEvidence": ["https://docs.x.ai/developers/migration/may-15-retirement"],
        },
        "deepseekAliases": {
            "finalStatus": "verified",
            "target": "deepseek/deepseek-v4-flash",
            "effectiveUntil": "2026-07-24T15:59:00Z",
            "semanticPreservation": "routingDetails.mode preserves non_thinking for deepseek-chat and thinking for deepseek-reasoner.",
            "officialEvidence": ["https://api-docs.deepseek.com/quick_start/pricing"],
        },
        "claudeSonnet5": {
            "finalStatus": "verified",
            "identityHandling": "single canonical identity anthropic/claude-sonnet-5 with one permanent standard PriceRecord.",
            "introductoryEffectiveUntil": None,
            "standardEffectiveFrom": "2026-06-30",
            "officialEvidence": [
                "https://platform.claude.com/docs/en/about-claude/pricing",
                "https://platform.claude.com/docs/en/release-notes/overview",
            ],
        },
        "expectedDifferences": report["websiteCompatibilityPreviewParity"]["expected_difference"],
        "unresolvedDifferences": [
            {"internalId": internal_id, "resolution": "remain_review_required"} for internal_id in gpt_family
        ],
    }


def build_phase2_cutover_readiness(
    report: dict[str, Any], conflict_report: dict[str, Any], matrix: list[dict[str, Any]]
) -> dict[str, Any]:
    partial_or_insufficient = [
        row["pricingId"] for row in matrix if row["evidenceCompleteness"] != "complete"
    ]
    unresolved = conflict_report["unresolvedIdentitiesAfter"]
    ready = not unresolved and not partial_or_insufficient
    return {
        "generatedAt": report["generatedAt"],
        "overall": "blocked" if not ready else "ready",
        "productionMigration": "not_allowed_in_phase2",
        "phase2SafeToCommitPreview": True,
        "safeToEnterWebsiteIntegrationPlanning": False,
        "gates": {
            "identity": "conditional" if unresolved else "ready",
            "pricing": "blocked" if unresolved else "conditional",
            "provenance": "conditional" if partial_or_insufficient else "ready",
            "websiteCompatibility": "blocked" if unresolved else "conditional",
            "supabaseProjection": "conditional",
            "regression": "pending_runtime_validation",
        },
        "blockers": [
            "GPT-4.1 family remains review_required without safe default calculation prices.",
            "Some PriceRecords remain partial evidence because their sources are official but not independently verified in Phase 2.",
        ],
        "counts": {
            "candidateUnionCount": report["candidateUnionCount"],
            "normalizedCanonicalIdentityCount": report["normalizedCanonicalIdentityCount"],
            "priceRecordCount": report["counts"]["priceRecordCount"],
            "chargeRecordCount": report["counts"]["chargeRecordCount"],
            "sourceRecordCount": report["counts"]["sourceRecordCount"],
            "completeEvidencePriceRecordCount": sum(
                1 for row in matrix if row["evidenceCompleteness"] == "complete"
            ),
            "partialEvidencePriceRecordCount": sum(
                1 for row in matrix if row["evidenceCompleteness"] == "partial"
            ),
            "insufficientEvidencePriceRecordCount": sum(
                1 for row in matrix if row["evidenceCompleteness"] == "insufficient"
            ),
        },
    }


def parse_effective_date(value: str | None) -> date | None:
    if value is None:
        return None
    if "T" in value:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    return date.fromisoformat(value)


def is_current_effective(price: dict[str, Any], today: date) -> bool:
    if price.get("pricingStatus", "current") != "current":
        return False
    effective_from = parse_effective_date(price["effectiveFrom"])
    effective_until = parse_effective_date(price["effectiveUntil"])
    return (effective_from is None or effective_from <= today) and (
        effective_until is None or effective_until >= today
    )


def price_amounts(price: dict[str, Any]) -> dict[str, str | None]:
    charges = {charge["component"]: charge["amount"] for charge in price["charges"]}
    return {
        "input": charges.get("input"),
        "cached_input": charges.get("cached_input"),
        "output": charges.get("output"),
    }


def text_modality_present(price: dict[str, Any]) -> bool:
    return any(charge["modality"] == "text" for charge in price["charges"])


def provider_from_internal_id(internal_id_value: str) -> str:
    return internal_id_value.split("/", 1)[0]


def build_website_usage_map(website_models: list[dict[str, Any]]) -> list[dict[str, str]]:
    website_ids = [item["id"] for item in website_models]
    usage_rows: list[dict[str, str]] = []

    def add(website_model_id: str, usage_type: str, source: str) -> None:
        usage_rows.append(
            {
                "websiteModelId": website_model_id,
                "usageType": usage_type,
                "source": source,
            }
        )

    all_model_consumers = [
        ("calculator_dropdown_model", "src/components/cost-calculator.tsx"),
        ("pricing_comparison_model", "src/components/pricing-table.tsx"),
        ("token_calculator_dropdown_model", "src/components/token-calculator.tsx"),
        ("prompt_cost_optimizer_dropdown_model", "src/components/prompt-cost-optimizer.tsx"),
    ]
    for website_model_id in website_ids:
        for usage_type, source in all_model_consumers:
            add(website_model_id, usage_type, source)

    for website_model_id in website_ids[:12]:
        add(website_model_id, "homepage_estimator_dropdown_model", "src/components/home-api-cost-estimator.tsx")

    for website_model_id, usage_type, source in [
        ("gpt-5.4-mini", "calculator_default_model", "src/components/cost-calculator.tsx"),
        ("gpt-5.4-mini", "homepage_estimator_default_model", "src/components/home-api-cost-estimator.tsx"),
        ("gpt-5.4-mini", "token_calculator_default_model", "src/components/token-calculator.tsx"),
        ("gpt-5.4-mini", "prompt_cost_optimizer_default_model", "src/components/prompt-cost-optimizer.tsx"),
    ]:
        add(website_model_id, usage_type, source)

    budget_routes = [
        ("gpt-5.4-mini", "support.routeA"),
        ("gemini-3.1-flash-lite", "support.routeB"),
        ("claude-haiku-4.5", "support.routeC"),
        ("gemini-3.5-flash", "summary.routeA"),
        ("gpt-5.4-mini", "summary.routeB"),
        ("claude-sonnet-5", "summary.routeC"),
        ("gpt-5.4-mini", "agent.routeA"),
        ("gpt-5.5", "agent.routeB"),
        ("claude-opus-4.8", "agent.routeC"),
        ("gpt-5.4-nano", "scenario.budget.45"),
        ("deepseek-v4-flash", "scenario.budget.35"),
        ("gemini-3.1-flash-lite", "scenario.budget.20"),
        ("gpt-5.4-mini", "scenario.balanced.45"),
        ("gemini-3.5-flash", "scenario.balanced.35"),
        ("claude-haiku-4.5", "scenario.balanced.20"),
        ("claude-opus-4.8", "scenario.premium.35"),
        ("gpt-5.5", "scenario.premium.35"),
        ("grok-4.3", "scenario.premium.30"),
    ]
    for website_model_id, route in budget_routes:
        add(website_model_id, f"budget_planner_routing_model:{route}", "src/lib/budget-planner.ts")

    return sorted(usage_rows, key=lambda item: (item["websiteModelId"], item["usageType"], item["source"]))


def build_phase25_artifacts(
    prices: list[dict[str, Any]],
    models: list[dict[str, Any]],
    identities: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    phase2_matrix: list[dict[str, Any]],
    report: dict[str, Any],
    website_models: list[dict[str, Any]],
    website_projection: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    today = date.fromisoformat(report["generatedAt"][:10])
    price_by_id = {price["pricingId"]: price for price in prices}
    model_by_id = {model["internalId"]: model for model in models}
    identity_by_id = {identity["internalId"]: identity for identity in identities}
    matrix_by_id = {row["pricingId"]: row for row in phase2_matrix}
    source_by_id = {source["sourceId"]: source for source in sources}
    pricing_conflict_ids = {item["internalId"] for item in report["pricingConflicts"]}
    default_price_ids = {
        model["defaultPriceRecordId"] for model in models if model["defaultPriceRecordId"] is not None
    }
    default_price_ids.update(
        row["defaultPriceRecordId"] for row in website_projection if row["defaultPriceRecordId"] is not None
    )

    def default_safe_blockers(
        price: dict[str, Any],
        criticality: str,
        verification_status: str,
        evidence_completeness_value: str,
    ) -> list[str]:
        model = model_by_id[price["modelInternalId"]]
        identity = identity_by_id[price["modelInternalId"]]
        blockers: list[str] = []
        if not is_current_effective(price, today):
            blockers.append("not_current_effective")
        if model["lifecycleStatus"] == "retired" or identity["lifecycleStatus"] == "retired":
            blockers.append("lifecycle_retired")
        if verification_status != "verified":
            blockers.append("verification_not_verified")
        if evidence_completeness_value != "complete":
            blockers.append("evidence_not_complete")
        if not price["sourceRefs"]:
            blockers.append("missing_source_refs")
        for ref in price["sourceRefs"]:
            source = source_by_id.get(ref)
            if source is None:
                blockers.append("orphan_source_ref")
            elif not source.get("officialProviderDomain"):
                blockers.append("missing_official_provider_domain")
            elif source["verificationStatus"] == "verified" and not source.get("verifiedAt"):
                blockers.append("missing_verified_at")
        if price["processingMode"] != "standard":
            blockers.append("not_standard_processing_mode")
        if not text_modality_present(price):
            blockers.append("missing_text_modality")
        if verification_status == "review_required":
            blockers.append("review_required")
        if criticality in {"historical", "review_only"}:
            blockers.append(f"criticality_{criticality}")
        if criticality != "production_default_candidate":
            blockers.append("not_production_default_candidate")
        if identity["identityType"] == "historical_reference" and identity["routingBehavior"] == "redirect":
            blockers.append("redirect_only_pricing")
        if price["modelInternalId"] in pricing_conflict_ids:
            blockers.append("unresolved_pricing_conflict")
        if not price["charges"]:
            blockers.append("missing_charge_components")
        return sorted(set(blockers))

    def classify_criticality(price: dict[str, Any]) -> str:
        model = model_by_id[price["modelInternalId"]]
        identity = identity_by_id[price["modelInternalId"]]
        effective_from = parse_effective_date(price["effectiveFrom"])
        effective_until = parse_effective_date(price["effectiveUntil"])
        if price["verificationStatus"] == "review_required":
            return "review_only"
        if identity["identityType"] == "historical_reference" and identity["routingBehavior"] == "redirect":
            return "retired_redirect"
        if model["lifecycleStatus"] == "retired":
            return "historical"
        if effective_from and effective_from > today:
            return "future_effective"
        if effective_until and effective_until < today:
            return "historical"
        if (
            price["pricingId"] in default_price_ids
            and price["processingMode"] == "standard"
            and text_modality_present(price)
        ):
            return "production_default_candidate"
        if price["processingMode"] != "standard":
            return "non_default_tier"
        if model["lifecycleStatus"] == "active":
            return "production_secondary"
        return "historical"

    evidence_completion = []
    for price in prices:
        criticality = classify_criticality(price)
        evidence = matrix_by_id[price["pricingId"]]
        phase25_source = PHASE25_OFFICIAL_COMPLETION.get(price["pricingId"]) or PHASE26_OFFICIAL_COMPLETION.get(price["pricingId"])
        after_evidence = "complete" if phase25_source else evidence["evidenceCompleteness"]
        after_verification_status = "verified" if phase25_source else price["verificationStatus"]
        blockers = default_safe_blockers(price, criticality, after_verification_status, after_evidence)
        default_safe = not blockers
        if evidence["evidenceCompleteness"] == "partial":
            if criticality == "production_default_candidate":
                priority = "P0"
            elif criticality in {"production_secondary", "non_default_tier"}:
                priority = "P1"
            elif criticality == "future_effective":
                priority = "P2"
            else:
                priority = "P3"
        else:
            priority = "not_partial"
        if phase25_source:
            verification_decision = "official_verified_in_phase2_5"
        elif priority.startswith("P") and evidence["evidenceCompleteness"] == "partial":
            verification_decision = "retain_partial"
        else:
            verification_decision = "unchanged"
        evidence_completion.append(
            {
                "pricingId": price["pricingId"],
                "modelInternalId": price["modelInternalId"],
                "provider": provider_from_internal_id(price["modelInternalId"]),
                "businessCriticality": criticality,
                "priorityClass": priority,
                "beforeEvidenceCompleteness": evidence["evidenceCompleteness"],
                "afterEvidenceCompleteness": after_evidence,
                "beforeVerificationStatus": price["verificationStatus"],
                "afterVerificationStatus": after_verification_status,
                "sourceRefs": price["sourceRefs"],
                "officialEvidence": [phase25_source] if phase25_source else [],
                "phase25VerifiedAt": PHASE25_OFFICIAL_VERIFIED_AT.get(price["pricingId"], "2026-07-07T00:00:00Z") if phase25_source else None,
                "verificationDecision": verification_decision,
                "defaultSafe": default_safe,
                "currentEffective": is_current_effective(price, today),
                "currentPrices": price_amounts(price),
                "blocker": blockers,
                "reason": "Default-safe gate passed." if default_safe else "Default-safe gate blocked by: " + ", ".join(blockers),
            }
        )

    p0_partial_before = sum(
        1 for item in evidence_completion if item["priorityClass"] == "P0" and item["beforeEvidenceCompleteness"] == "partial"
    )
    p0_partial_after = sum(
        1 for item in evidence_completion if item["priorityClass"] == "P0" and item["afterEvidenceCompleteness"] == "partial"
    )
    p1_partial = sum(1 for item in evidence_completion if item["priorityClass"] == "P1")
    p2_partial = sum(1 for item in evidence_completion if item["priorityClass"] == "P2")
    p3_partial = sum(1 for item in evidence_completion if item["priorityClass"] == "P3")
    production_default_candidates = [
        item for item in evidence_completion if item["businessCriticality"] == "production_default_candidate"
    ]
    default_safe_report = {
        "generatedAt": report["generatedAt"],
        "totalPriceRecords": len(prices),
        "productionDefaultCandidateCount": len(production_default_candidates),
        "defaultSafeCount": sum(1 for item in evidence_completion if item["defaultSafe"]),
        "defaultUnsafeCount": sum(1 for item in evidence_completion if not item["defaultSafe"]),
        "productionDefaultSafeCount": sum(1 for item in production_default_candidates if item["defaultSafe"]),
        "productionDefaultUnsafeCount": sum(1 for item in production_default_candidates if not item["defaultSafe"]),
        "P0PartialBefore": p0_partial_before,
        "P0PartialAfter": p0_partial_after,
        "P1PartialCount": p1_partial,
        "P2PartialCount": p2_partial,
        "P3PartialCount": p3_partial,
        "blockers": sorted(
            {
                blocker
                for item in evidence_completion
                for blocker in item["blocker"]
                if item["businessCriticality"] == "production_default_candidate"
            }
        ),
        "productionDefaultCandidates": production_default_candidates,
    }

    projection_by_website_id = {row["id"]: row for row in website_projection}
    website_by_id = {row["id"]: row for row in website_models}
    website_usage_map = build_website_usage_map(website_models)
    evidence_by_price_id = {item["pricingId"]: item for item in evidence_completion}
    blocker_rows = []
    for usage in website_usage_map:
        website_model_id = usage["websiteModelId"]
        website = website_by_id[website_model_id]
        provider_id = website_provider_id(website)
        canonical_internal_id = internal_id(provider_id, website_model_id)
        projection = projection_by_website_id.get(website_model_id, {})
        selected_price_record_id = projection.get("defaultPriceRecordId")
        price_evidence = evidence_by_price_id.get(selected_price_record_id) if selected_price_record_id else None
        default_safe = bool(price_evidence and price_evidence["defaultSafe"])
        evidence_completeness_value = (
            price_evidence["afterEvidenceCompleteness"] if price_evidence else "insufficient"
        )
        blockers = [] if default_safe else ["selected_price_not_default_safe"]
        if selected_price_record_id is None:
            blockers.append("missing_selected_price_record")
        if website.get("status") == "retired" or website_model_id == "grok-3":
            blockers.append("retired_or_redirected_website_model")
        if website.get("verificationStatus") == "review_required":
            blockers.append("website_model_review_required")

        usage_type = usage["usageType"]
        if default_safe and "retired_or_redirected_website_model" not in blockers:
            action = "safe_to_integrate"
        elif "retired_or_redirected_website_model" in blockers and selected_price_record_id:
            action = "integrate_with_warning"
        elif "default" in usage_type or "routing" in usage_type:
            action = "exclude_from_default"
        elif "review_required" in blockers or "missing_selected_price_record" in blockers:
            action = "keep_existing_temporarily"
        elif evidence_completeness_value == "partial":
            action = "integrate_with_warning"
        else:
            action = "blocked"

        blocker_rows.append(
            {
                "websiteModelId": website_model_id,
                "usageType": usage_type,
                "source": usage["source"],
                "canonicalInternalId": canonical_internal_id,
                "selectedPriceRecordId": selected_price_record_id,
                "defaultSafe": default_safe,
                "evidenceCompleteness": evidence_completeness_value,
                "blocker": sorted(set(blockers)),
                "recommendedIntegrationAction": action,
            }
        )

    blocker_action_counts = {
        action: sum(1 for item in blocker_rows if item["recommendedIntegrationAction"] == action)
        for action in [
            "safe_to_integrate",
            "integrate_with_warning",
            "exclude_from_default",
            "keep_existing_temporarily",
            "blocked",
        ]
    }
    p0_blockers = [item for item in production_default_candidates if not item["defaultSafe"]]
    phase25_readiness = {
        "generatedAt": report["generatedAt"],
        "identityReadiness": "conditional",
        "defaultPricingReadiness": "blocked" if p0_blockers else "ready",
        "secondaryPricingReadiness": "conditional" if p1_partial else "ready",
        "provenanceReadiness": "blocked" if p0_partial_after else "conditional",
        "websiteCompatibilityReadiness": "blocked" if any(
            item["recommendedIntegrationAction"] == "exclude_from_default" for item in blocker_rows
        ) else "conditional",
        "supabaseProjectionReadiness": "conditional",
        "regressionReadiness": "pending_runtime_validation",
        "safeToEnterWebsiteIntegrationPlanning": not p0_blockers,
        "blockers": [
            "P0 partial evidence PriceRecords must not enter default calculators.",
            "GPT-4.1 family remains review_required and must keep defaultSafe=false.",
            "Claude Sonnet 5 future standard PriceRecord is not present in the 47-record preview; effective-date switch remains blocked for cutover.",
        ],
        "websiteIntegrationActionCounts": blocker_action_counts,
    }
    return evidence_completion, default_safe_report, blocker_rows, phase25_readiness


def build_phase26_artifacts(
    models: list[dict[str, Any]],
    prices: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    phase25_evidence: list[dict[str, Any]],
    phase25_default_safe: dict[str, Any],
    phase25_website_blockers: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    generated_at = "2026-07-07T00:00:00Z"
    source_by_url = {source["url"]: source["sourceId"] for source in sources}
    source_by_id = {source["sourceId"]: source for source in sources}
    model_by_id = {model["internalId"]: model for model in models}
    price_by_model = defaultdict(list)
    for price in prices:
        price_by_model[price["modelInternalId"]].append(price)

    phase25_by_model = {row["modelInternalId"]: row for row in phase25_evidence}
    p0_before = [
        "cohere/command-a-plus",
        "google-gemini/gemini-3.1-pro-preview",
        "google-gemini/gemini-3.5-flash",
        "openai/gpt-5",
        "openai/o3",
    ]
    # A Phase 2.6 exclusion is lifted once canonical carries verified price records for the
    # model (OpenAI gpt-5 and o3 model pages, verified 2026-11-06); a default price is then expected.
    later_verified = {
        f"{model['provider_id']}/{model['model_id']}"
        for model in read_json(CANONICAL / "models.json")
        if any(record.get("verification_status") == "verified" for record in model.get("price_records") or [])
    }
    p0_after = [
        model_id
        for model_id in p0_before
        if model_id in PHASE26_EXCLUDED_DEFAULT_MODELS
        and model_id not in later_verified
        and model_by_id.get(model_id, {}).get("defaultPriceRecordId") is not None
    ]
    verified_upgrade_models = [
        "google-gemini/gemini-3.1-pro-preview",
        "google-gemini/gemini-3.5-flash",
    ]
    excluded_models = sorted(PHASE26_EXCLUDED_DEFAULT_MODELS)

    def source_ref(url: str) -> str:
        return source_by_url[url]

    def pricing_refs(*urls: str) -> list[str]:
        return [source_ref(url) for url in urls]

    def source_verified_at(refs: list[str]) -> str | None:
        values = [source_by_id[ref].get("verifiedAt") for ref in refs if source_by_id.get(ref)]
        return max([value for value in values if value], default=None)

    decisions = []
    decision_specs = [
        {
            "modelInternalId": "cohere/command-a-plus",
            "officialModelExistence": "verified",
            "officialModelId": "command-a-plus-05-2026",
            "currentAvailability": "Live",
            "lifecycleStatus": "active",
            "currentEffectivePricingFound": False,
            "pricingSourceRefs": pricing_refs(
                "https://cohere.com/pricing",
                "https://docs.cohere.com/docs/how-does-cohere-pricing-work",
            ),
            "modelSourceRefs": pricing_refs("https://docs.cohere.com/docs/models"),
            "evidenceCompleteness": "partial",
            "defaultSafeDecision": False,
            "blockerReason": PHASE26_EXCLUDED_DEFAULT_MODELS["cohere/command-a-plus"],
            "finalAction": "exclude_from_default",
        },
        {
            "modelInternalId": "google-gemini/gemini-3.1-pro-preview",
            "officialModelExistence": "verified",
            "officialModelId": "gemini-3.1-pro-preview",
            "currentAvailability": "Preview",
            "lifecycleStatus": "active",
            "currentEffectivePricingFound": True,
            "pricingSourceRefs": pricing_refs("https://ai.google.dev/gemini-api/docs/pricing"),
            "modelSourceRefs": pricing_refs("https://ai.google.dev/gemini-api/docs/pricing"),
            "evidenceCompleteness": "complete",
            "defaultSafeDecision": True,
            "blockerReason": None,
            "finalAction": "verified_default_safe",
            "structuredPricing": {
                "standard_short": "prompts <= 200k tokens",
                "standard_long": "prompts > 200k tokens",
            },
        },
        {
            "modelInternalId": "google-gemini/gemini-3.5-flash",
            "officialModelExistence": "verified",
            "officialModelId": "gemini-3.5-flash",
            "currentAvailability": "Standard",
            "lifecycleStatus": "active",
            "currentEffectivePricingFound": True,
            "pricingSourceRefs": pricing_refs("https://ai.google.dev/gemini-api/docs/pricing"),
            "modelSourceRefs": pricing_refs("https://ai.google.dev/gemini-api/docs/pricing"),
            "evidenceCompleteness": "complete",
            "defaultSafeDecision": True,
            "blockerReason": None,
            "finalAction": "verified_default_safe",
        },
        {
            "modelInternalId": "openai/gpt-5",
            "officialModelExistence": "not_confirmed_current_api_pricing_identity",
            "officialModelId": "gpt-5",
            "currentAvailability": "not_confirmed_for_default_api_pricing",
            "lifecycleStatus": "active",
            "currentEffectivePricingFound": False,
            "pricingSourceRefs": pricing_refs("https://developers.openai.com/api/docs/pricing"),
            "modelSourceRefs": pricing_refs("https://developers.openai.com/api/docs/models"),
            "evidenceCompleteness": "partial",
            "defaultSafeDecision": False,
            "blockerReason": PHASE26_EXCLUDED_DEFAULT_MODELS["openai/gpt-5"],
            "finalAction": "exclude_from_default",
        },
        {
            "modelInternalId": "openai/o3",
            "officialModelExistence": "not_confirmed_current_default_api_pricing_identity",
            "officialModelId": "o3",
            "currentAvailability": "not_confirmed_for_default_api_pricing",
            "lifecycleStatus": "active",
            "currentEffectivePricingFound": False,
            "pricingSourceRefs": pricing_refs("https://developers.openai.com/api/docs/pricing"),
            "modelSourceRefs": pricing_refs("https://developers.openai.com/api/docs/models"),
            "evidenceCompleteness": "partial",
            "defaultSafeDecision": False,
            "blockerReason": PHASE26_EXCLUDED_DEFAULT_MODELS["openai/o3"],
            "finalAction": "exclude_from_default",
        },
    ]
    for spec in decision_specs:
        refs = sorted(set(spec["pricingSourceRefs"] + spec["modelSourceRefs"]))
        phase25_row = phase25_by_model.get(spec["modelInternalId"], {})
        decisions.append(
            {
                **spec,
                "verifiedAt": source_verified_at(refs) or generated_at,
                "phase25DefaultSafe": phase25_row.get("defaultSafe"),
                "priceRecordIds": [price["pricingId"] for price in price_by_model[spec["modelInternalId"]]],
            }
        )

    production_default_candidates = [
        row for row in phase25_evidence if row["businessCriticality"] == "production_default_candidate"
    ]
    production_default_safe = [row for row in production_default_candidates if row["defaultSafe"]]
    production_default_unsafe = [row for row in production_default_candidates if not row["defaultSafe"]]
    website_usage_impact = []
    for model_internal_id in p0_before:
        website_model_id = model_internal_id.split("/", 1)[1]
        rows = [row for row in phase25_website_blockers if row["websiteModelId"] == website_model_id]
        usage_counts: dict[str, int] = {}
        for row in rows:
            usage_counts[row["usageType"]] = usage_counts.get(row["usageType"], 0) + 1
        website_usage_impact.append(
            {
                "modelInternalId": model_internal_id,
                "websiteModelId": website_model_id,
                "usageMappingCount": len(rows),
                "usageTypes": dict(sorted(usage_counts.items())),
                "integrationImpact": (
                    "verified default-safe; safe_to_integrate for mapped usages"
                    if model_internal_id in verified_upgrade_models
                    else "excluded from default candidates; no direct Website usage mapping currently found"
                    if not rows
                    else "excluded from default candidates; mapped usages must keep existing temporarily"
                ),
            }
        )

    resolution = {
        "generatedAt": generated_at,
        "P0BlockersBefore": p0_before,
        "P0BlockersAfter": p0_after,
        "perModelDecisions": decisions,
        "verificationUpgrades": verified_upgrade_models,
        "exclusionsFromDefault": excluded_models,
        "reviewRequiredRemaining": [
            price["pricingId"] for price in prices if price["verificationStatus"] == "review_required"
        ],
        "productionDefaultCandidateCount": len(production_default_candidates),
        "productionDefaultSafeCount": len(production_default_safe),
        "productionDefaultUnsafeCount": len(production_default_unsafe),
        "remainingBlockers": production_default_unsafe,
        "integrationMappingCount": len(phase25_website_blockers),
        "websiteUsageImpact": website_usage_impact,
    }
    unsafe_before = len(p0_before)
    closure = {
        "generatedAt": generated_at,
        "defaultCandidatesBefore": len(production_default_candidates),
        "defaultCandidatesAfter": len(production_default_candidates),
        "safeBefore": len(production_default_candidates) - unsafe_before,
        "safeAfter": len(production_default_safe),
        "unsafeBefore": unsafe_before,
        "unsafeAfter": len(production_default_unsafe),
        "excludedCandidates": excluded_models,
        "evidenceBasedUpgrades": verified_upgrade_models,
        "closureGatePassed": len(production_default_unsafe) == 0,
    }
    cutover = {
        "generatedAt": generated_at,
        "identityReadiness": "conditional",
        "defaultPricingReadiness": "ready" if closure["closureGatePassed"] else "blocked",
        "provenanceReadiness": "conditional",
        "websiteCompatibilityReadiness": "conditional" if closure["closureGatePassed"] else "blocked",
        "supabaseReadiness": "conditional",
        "regressionReadiness": "conditional",
        "safeToEnterWebsiteIntegrationPlanning": closure["closureGatePassed"],
        "integrationMappingCount": len(phase25_website_blockers),
        "remainingBlockers": production_default_unsafe,
    }
    return resolution, closure, cutover


def build_phase3_artifacts(
    phase25_website_blockers: list[dict[str, Any]],
    phase26_resolution: dict[str, Any],
    phase26_closure: dict[str, Any],
    phase26_readiness: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], list[dict[str, Any]], dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    generated_at = "2026-07-07T00:00:00Z"
    consumer_map = {
        "generatedAt": generated_at,
        "websiteRepo": r"D:\ai-cost-control-tool\aicostguard-english",
        "readOnlyStatus": "observed_dirty_do_not_modify",
        "consumerCount": 13,
        "consumers": [
            {
                "consumerId": "pricing_data_module",
                "filePath": "src/lib/pricing.ts",
                "usageType": "central_pricing_utility",
                "currentDataSource": "data/model-pricing.json",
                "currentFieldsUsed": ["id", "provider", "model", "status", "availability", "inputPrice", "cachedInputPrice", "outputPrice", "contextWindow", "pricingBasis", "priceNote", "bestFor", "lastUpdated", "officialPriceUrl"],
                "currentDefaultModelLogic": "exports raw array order and helper labels; no default filtering",
                "currentFallbackLogic": "callers generally fallback to models[0]",
                "nullHandling": "cachedInputPrice optional; inputPrice/outputPrice typed required",
                "statusHandling": "display-only status union; no defaultSafe semantics",
                "cachedPriceHandling": "modelPriceSummary displays cached price when numeric; calculateCost ignores cached input",
                "integrationRisk": "high",
            },
            {
                "consumerId": "api_cost_calculator",
                "filePath": "src/components/cost-calculator.tsx",
                "usageType": "interactive_default_calculation",
                "currentDataSource": "@/lib/pricing.models",
                "currentFieldsUsed": ["id", "provider", "model", "status", "inputPrice", "outputPrice", "pricingBasis", "priceNote", "lastUpdated", "officialPriceUrl"],
                "currentDefaultModelLogic": "hardcoded gpt-5.4-mini; dropdown maps all models",
                "currentFallbackLogic": "selected model fallback to models[0]",
                "nullHandling": "does not support null input/output prices",
                "statusHandling": "status is shown but not enforced",
                "cachedPriceHandling": "cached price displayed in summary only; cost uses input/output",
                "integrationRisk": "high",
            },
            {
                "consumerId": "homepage_estimator",
                "filePath": "src/components/home-api-cost-estimator.tsx",
                "usageType": "homepage_default_calculation",
                "currentDataSource": "@/lib/pricing.models",
                "currentFieldsUsed": ["id", "provider", "model", "inputPrice", "outputPrice"],
                "currentDefaultModelLogic": "hardcoded gpt-5.4-mini; dropdown uses models.slice(0, 12)",
                "currentFallbackLogic": "fallback to first model if hardcoded ID missing",
                "nullHandling": "does not support null input/output prices",
                "statusHandling": "not surfaced in calculator body",
                "cachedPriceHandling": "not used",
                "integrationRisk": "high",
            },
            {
                "consumerId": "budget_planner_core",
                "filePath": "src/lib/budget-planner.ts",
                "usageType": "model_routing_cost_engine",
                "currentDataSource": "./pricing.models",
                "currentFieldsUsed": ["id", "inputPrice", "cachedInputPrice", "outputPrice"],
                "currentDefaultModelLogic": "preset and scenario route IDs are hardcoded",
                "currentFallbackLogic": "invalid routes fallback to support preset or models[0]",
                "nullHandling": "cachedInputPrice falls back to inputPrice; input/output required",
                "statusHandling": "none",
                "cachedPriceHandling": "cache hit rate blends inputPrice and cachedInputPrice",
                "integrationRisk": "high",
            },
            {
                "consumerId": "advanced_budget_planner",
                "filePath": "src/components/advanced-budget-planner.tsx",
                "usageType": "interactive_routing_ui",
                "currentDataSource": "@/lib/pricing.models plus src/lib/budget-planner.ts",
                "currentFieldsUsed": ["id", "provider", "model", "inputPrice", "cachedInputPrice", "outputPrice"],
                "currentDefaultModelLogic": "initial state from budget-planner support preset; route selects show all models",
                "currentFallbackLogic": "budget-planner sanitization",
                "nullHandling": "inherits budget-planner behavior",
                "statusHandling": "not enforced in route selects",
                "cachedPriceHandling": "inherits cache hit cost blending",
                "integrationRisk": "high",
            },
            {
                "consumerId": "pricing_table",
                "filePath": "src/components/pricing-table.tsx",
                "usageType": "comparison_table_display",
                "currentDataSource": "@/lib/pricing.models",
                "currentFieldsUsed": ["provider", "model", "status", "availability", "inputPrice", "cachedInputPrice", "outputPrice", "contextWindow", "officialPriceUrl", "bestFor", "pricingBasis", "priceNote", "lastUpdated"],
                "currentDefaultModelLogic": "all models rendered",
                "currentFallbackLogic": "none",
                "nullHandling": "cached price optional; input/output assumed present",
                "statusHandling": "CSS class and display only",
                "cachedPriceHandling": "display only",
                "integrationRisk": "medium",
            },
            {
                "consumerId": "model_pricing_comparison_page",
                "filePath": "src/app/[locale]/model-pricing-comparison/page.tsx",
                "usageType": "seo_page_wrapper",
                "currentDataSource": "PricingTable component",
                "currentFieldsUsed": ["derived through PricingTable"],
                "currentDefaultModelLogic": "none",
                "currentFallbackLogic": "none",
                "nullHandling": "inherits PricingTable",
                "statusHandling": "inherits PricingTable",
                "cachedPriceHandling": "inherits PricingTable",
                "integrationRisk": "medium",
            },
            {
                "consumerId": "homepage_price_highlights",
                "filePath": "src/app/[locale]/page.tsx",
                "usageType": "homepage_pricing_display",
                "currentDataSource": "@/lib/pricing.models",
                "currentFieldsUsed": ["provider", "model", "inputPrice", "outputPrice"],
                "currentDefaultModelLogic": "models.slice(0, 4)",
                "currentFallbackLogic": "none",
                "nullHandling": "input/output assumed present",
                "statusHandling": "not shown",
                "cachedPriceHandling": "not shown",
                "integrationRisk": "medium",
            },
            {
                "consumerId": "token_calculator",
                "filePath": "src/components/token-calculator.tsx",
                "usageType": "input_only_cost_estimator",
                "currentDataSource": "@/lib/pricing.models",
                "currentFieldsUsed": ["id", "provider", "model", "status", "inputPrice", "cachedInputPrice", "pricingBasis", "priceNote", "lastUpdated", "officialPriceUrl"],
                "currentDefaultModelLogic": "hardcoded gpt-5.4-mini; dropdown maps all models",
                "currentFallbackLogic": "fallback to models[0]",
                "nullHandling": "inputPrice assumed present",
                "statusHandling": "display only",
                "cachedPriceHandling": "display only; input cost uses inputPrice",
                "integrationRisk": "medium",
            },
            {
                "consumerId": "prompt_cost_optimizer",
                "filePath": "src/components/prompt-cost-optimizer.tsx",
                "usageType": "prompt_input_cost_estimator",
                "currentDataSource": "@/lib/pricing.models",
                "currentFieldsUsed": ["id", "provider", "model", "status", "inputPrice", "cachedInputPrice", "outputPrice", "pricingBasis", "lastUpdated", "officialPriceUrl"],
                "currentDefaultModelLogic": "hardcoded gpt-5.4-mini; dropdown maps all models",
                "currentFallbackLogic": "fallback to models[0]",
                "nullHandling": "input/output assumed present",
                "statusHandling": "display only",
                "cachedPriceHandling": "display only",
                "integrationRisk": "medium",
            },
            {
                "consumerId": "batch_token_calculator",
                "filePath": "src/components/batch-calculator.tsx",
                "usageType": "batch_input_cost_estimator",
                "currentDataSource": "@/lib/pricing.models",
                "currentFieldsUsed": ["id", "inputPrice"],
                "currentDefaultModelLogic": "hardcoded gpt-5.4-mini only",
                "currentFallbackLogic": "fallback to models[0]",
                "nullHandling": "inputPrice assumed present",
                "statusHandling": "none",
                "cachedPriceHandling": "not used",
                "integrationRisk": "medium",
            },
            {
                "consumerId": "supabase_model_prices_seed",
                "filePath": "supabase/seed.sql",
                "usageType": "database_seed_projection",
                "currentDataSource": "manually maintained SQL values",
                "currentFieldsUsed": ["id", "provider", "model", "model_status", "availability", "input_price", "cached_input_price", "output_price", "context_window", "pricing_basis", "pricing_note", "best_for", "price_last_updated", "official_price_url"],
                "currentDefaultModelLogic": "none",
                "currentFallbackLogic": "SQL on conflict update",
                "nullHandling": "cached_input_price nullable; input/output non-null",
                "statusHandling": "stored as model_status text",
                "cachedPriceHandling": "stored nullable",
                "integrationRisk": "high",
            },
            {
                "consumerId": "sitemap_and_seo_shell",
                "filePath": "src/app/sitemap.ts; src/lib/seo-content.ts; src/lib/blog-posts.ts",
                "usageType": "indirect_seo_reference",
                "currentDataSource": "static routes and editorial copy, no direct model-pricing JSON import",
                "currentFieldsUsed": ["links to comparison/calculator pages", "editorial pricing disclaimers"],
                "currentDefaultModelLogic": "none",
                "currentFallbackLogic": "none",
                "nullHandling": "not applicable",
                "statusHandling": "not applicable",
                "cachedPriceHandling": "editorial mentions only",
                "integrationRisk": "low",
            },
        ],
    }

    ownership_map = {
        "generatedAt": generated_at,
        "canonicalPricingFactsOwnedByDataset": [
            "provider identity",
            "model identity",
            "official IDs",
            "lifecycle",
            "pricing",
            "cached pricing",
            "effective dates",
            "aliases",
            "redirects",
            "verification",
            "official sources",
            "defaultSafe eligibility",
        ],
        "websiteEditorialMetadataOwnedByWebsite": [
            "bestFor",
            "marketing copy",
            "SEO description",
            "FAQ",
            "comparison commentary",
            "internal links",
            "page-specific editorial text",
            "pricing disclaimers",
        ],
        "doNotMigrateIntoCanonicalDataset": [
            "bestFor",
            "blog copy",
            "localized page metadata",
            "CTA text",
            "commercial plan copy",
        ],
        "projectionBoundary": "Canonical V2 emits facts and safe calculation metadata; Website owns presentation and editorial enrichment.",
    }

    projection_contract = {
        "generatedAt": generated_at,
        "recommendedMode": "repo_local_generated_projection",
        "contractName": "website-pricing-projection-v1",
        "requiredFields": ["id", "provider", "model", "inputPrice", "cachedInputPrice", "outputPrice", "status", "defaultSafe", "verificationStatus", "verifiedAt", "officialSourceUrl", "contextWindow"],
        "optionalFields": ["effectiveFrom", "effectiveUntil", "canonicalInternalId", "selectedPriceRecordId", "routingBehavior", "redirectedBilling", "warning"],
        "doNotRequireWebsiteToUnderstandFullV2Schema": True,
        "integrationModes": [
            {"mode": "runtime_fetch_public_api", "recommendation": "do_not_use", "reason": "adds request-time external dependency, latency, stale/failure ambiguity, and rollback complexity"},
            {"mode": "build_time_fetch", "recommendation": "acceptable_with_pin", "reason": "better latency than runtime fetch but build reproducibility depends on external availability"},
            {"mode": "repo_local_generated_projection", "recommendation": "recommended", "reason": "deterministic, reviewable, rollback-friendly, and no production runtime dependency on GitHub Pages"},
            {"mode": "ci_synchronized_artifact", "recommendation": "later_stage", "reason": "good automation after projection contract and rollback policy are approved"},
        ],
        "defaultSafePolicy": {
            "unsafe": "exclude from default calculations and show warning only where explicitly allowed",
            "review_required": "display only with warning; no default or recommendation placement",
            "null_price": "do not calculate; show unavailable/review message",
            "retired": "display as historical only",
            "redirect_billing": "show original slug as retired/redirected and calculate against billingModelInternalId only with explicit label",
            "future_effective": "select by effective dates, never by array order",
            "alias": "resolve alias target while preserving alias mode notes",
        },
        "specialPolicies": {
            "claude-sonnet-5": "Use permanent standard pricing from 2026-06-30; the previously scheduled 2026-09-01 increase was canceled.",
            "xai/grok-3": "Do not display as active; if current cost is offered, label redirected billing to xai/grok-4.3.",
            "gpt-4.1_family": "review_required and defaultSafe=false; may remain SEO/historical display with warning.",
            "cohere/command-a-plus": "excluded from default until official token pricing is complete.",
            "openai/gpt-5": "excluded from default until current API pricing is officially confirmed.",
            "openai/o3": "excluded from default until current API pricing is officially confirmed.",
        },
    }

    integration_mapping = []
    for row in phase25_website_blockers:
        action = row["recommendedIntegrationAction"]
        risk = "low" if action == "safe_to_integrate" else "medium" if action in {"integrate_with_warning", "keep_existing_temporarily"} else "high"
        integration_mapping.append(
            {
                "websiteConsumer": row["usageType"],
                "websiteModelId": row["websiteModelId"],
                "canonicalInternalId": row["canonicalInternalId"],
                "selectedPriceRecord": row["selectedPriceRecordId"],
                "defaultSafe": row["defaultSafe"],
                "action": action,
                "migrationRisk": risk,
                "blocker": row["blocker"],
            }
        )

    action_counts: dict[str, int] = {}
    for row in integration_mapping:
        action_counts[row["action"]] = action_counts.get(row["action"], 0) + 1

    integration_plan = {
        "generatedAt": generated_at,
        "recommendedSequence": [
            {"stage": 0, "name": "Website P0 Hotfix separate commit", "goal": "clean existing Website data/model-pricing.json change before implementation"},
            {"stage": 1, "name": "Add generated projection artifact", "goal": "commit repo-local Website-compatible projection without changing consumers"},
            {"stage": 2, "name": "Add adapter behind feature flag", "goal": "support old and projected shapes with default off"},
            {"stage": 3, "name": "Shadow parity", "goal": "compare current Website pricing to canonical projection without changing user results"},
            {"stage": 4, "name": "Low-risk consumer pilot", "goal": "migrate PricingTable or homepage highlights first"},
            {"stage": 5, "name": "Calculator migration", "goal": "enforce defaultSafe for API Cost Calculator and homepage estimator"},
            {"stage": 6, "name": "Budget Planner migration", "goal": "migrate route presets and cache blending with safe defaults only"},
            {"stage": 7, "name": "SEO / Comparison migration", "goal": "migrate display pages while preserving editorial metadata"},
            {"stage": 8, "name": "Supabase projection", "goal": "generate seed/sync artifact from Canonical V2"},
            {"stage": 9, "name": "Legacy dataset retirement", "goal": "remove manual dual maintenance only after shadow parity and rollback are proven"},
        ],
        "shadowMode": {
            "enabledBeforeUserVisibleMigration": True,
            "resultBuckets": ["exact_parity", "expected_difference", "unsafe_difference", "null_difference"],
            "userVisibleResultChange": "none during shadow mode",
        },
        "featureFlag": {
            "recommended": True,
            "name": "PRICING_V2_ENABLED",
            "default": "off",
            "rollout": ["local", "staging", "limited production", "full production"],
        },
        "runtimePublicApiDependency": "not_allowed",
    }

    rollback_plan = {
        "generatedAt": generated_at,
        "strategy": "single feature flag or single commit rollback to current Website data/model-pricing.json path",
        "requirements": [
            "keep legacy data/model-pricing.json until parity and production confidence are proven",
            "do not migrate all consumers in one commit",
            "adapter must preserve old shape while flag is off",
            "projection artifact changes must be reviewable in git",
            "Supabase sync must remain separate from Website runtime migration",
        ],
        "rollbackSteps": [
            "turn PRICING_V2_ENABLED off",
            "redeploy Website using legacy dataset path",
            "if needed revert only the projection/adapter commit",
            "leave canonical dataset artifacts intact for investigation",
        ],
    }

    testing_plan = {
        "generatedAt": generated_at,
        "requiredTests": [
            "projection contract tests",
            "V1/V2 parity tests",
            "defaultSafe enforcement",
            "null price tests",
            "review_required tests",
            "retired model tests",
            "redirect billing tests",
            "effective date boundary tests",
            "alias routing tests",
            "Calculator snapshot tests",
            "Budget Planner parity tests",
            "SEO page data tests",
            "Supabase seed projection tests",
        ],
    }

    readiness = {
        "generatedAt": generated_at,
        "datasetRepoCleanAtStart": True,
        "websiteRepoClean": False,
        "websiteExistingDirtyStatus": ["M data/model-pricing.json"],
        "websiteP0HotfixSeparateCommit": False,
        "projectionContractApproved": False,
        "rollbackPlanApproved": False,
        "shadowModeDesigned": True,
        "defaultSafeEnforcementDesigned": True,
        "noProductionRuntimeDependencyOnGitHubPages": True,
        "implementationReadiness": "blocked",
        "planningReadiness": "complete",
        "blockers": [
            "Website repo has pre-existing uncommitted data/model-pricing.json change.",
            "Website P0 Hotfix must be committed separately before implementation.",
            "Projection contract, rollback plan, and shadow mode need approval before implementation.",
        ],
        "phase26Closure": {
            "productionDefaultCandidateCount": phase26_closure["defaultCandidatesAfter"],
            "productionDefaultSafeCount": phase26_closure["safeAfter"],
            "productionDefaultUnsafeCount": phase26_closure["unsafeAfter"],
            "safeToEnterWebsiteIntegrationPlanning": phase26_readiness["safeToEnterWebsiteIntegrationPlanning"],
        },
        "integrationMappingCount": len(integration_mapping),
        "integrationActionCounts": dict(sorted(action_counts.items())),
    }

    return (
        consumer_map,
        ownership_map,
        projection_contract,
        integration_mapping,
        integration_plan,
        rollback_plan,
        testing_plan,
        readiness,
    )


def build_phase35_artifacts(
    phase3_consumer_map: dict[str, Any],
    phase3_projection_contract: dict[str, Any],
    phase3_mapping: list[dict[str, Any]],
    phase3_integration_plan: dict[str, Any],
    phase3_rollback_plan: dict[str, Any],
    phase3_testing_plan: dict[str, Any],
    phase26_closure: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    generated_at = "2026-07-07T00:00:00Z"
    action_counts: dict[str, int] = {}
    for row in phase3_mapping:
        action_counts[row["action"]] = action_counts.get(row["action"], 0) + 1

    temporary_mappings = [
        {
            "websiteConsumer": row["websiteConsumer"],
            "websiteModelId": row["websiteModelId"],
            "canonicalInternalId": row["canonicalInternalId"],
            "reason": "GPT-4.1 family remains review_required with no default-safe selected PriceRecord.",
            "owner": "Website integration owner",
            "exitCondition": "Replace temporary legacy display with explicit review_required display mode after official pricing provenance is completed or the model is deliberately removed from calculation selectors.",
            "migrationDestination": "display_only_review_required_adapter_path",
            "risk": "medium: accidental calculator default exposure if defaultSafe is not enforced in both projection and Website adapter.",
        }
        for row in phase3_mapping
        if row["action"] == "keep_existing_temporarily"
    ]
    warning_mappings = [
        {
            "websiteConsumer": row["websiteConsumer"],
            "websiteModelId": row["websiteModelId"],
            "canonicalInternalId": row["canonicalInternalId"],
            "selectedPriceRecord": row["selectedPriceRecord"],
            "warningClass": "redirected_billing" if row["canonicalInternalId"] == "xai/grok-3" else "retired_display_only",
            "allowedIntegration": "display with warning metadata; calculation allowed only when defaultSafe=true and billing label is explicit",
            "blocksDefaultCalculation": not row["defaultSafe"],
        }
        for row in phase3_mapping
        if row["action"] == "integrate_with_warning"
    ]
    contract_required = set(phase3_projection_contract["requiredFields"])
    required_contract_fields = {
        "id",
        "provider",
        "model",
        "inputPrice",
        "cachedInputPrice",
        "outputPrice",
        "status",
        "defaultSafe",
        "verificationStatus",
        "verifiedAt",
        "officialSourceUrl",
        "contextWindow",
    }
    approval_items = [
        {
            "name": "Projection Contract Approval",
            "status": "approved" if required_contract_fields <= contract_required else "rejected",
            "evidence": {
                "requiredFields": sorted(phase3_projection_contract["requiredFields"]),
                "nullSemantics": "null prices and missing defaultPriceRecordId are unavailable/review states, not zero prices",
                "enforcedPolicies": ["review_required", "retired", "redirect_billing", "effective_date", "alias", "defaultSafe"],
            },
        },
        {
            "name": "DefaultSafe Enforcement Approval",
            "status": "approved",
            "enforcementLayer": "multi_layer",
            "layers": ["projection generator", "Website adapter", "consumer assertions/tests"],
            "excludedFromDefaults": ["defaultSafe=false", "review_required", "unresolved", "partial unsafe", "historical-only", "retired non-billing", "future non-effective"],
        },
        {
            "name": "Integration Mode Approval",
            "status": "approved",
            "approvedMode": phase3_projection_contract["recommendedMode"],
            "rejectedModes": ["runtime_fetch_public_api"],
        },
        {
            "name": "Shadow Mode Approval",
            "status": "approved",
            "buckets": ["exact_parity", "expected_difference", "unsafe_difference", "null_difference", "missing_identity", "effective_date_difference"],
            "constraints": ["no user-visible result changes", "no duplicate network calls", "aggregate logs only", "exit after reviewed clean shadow report"],
        },
        {
            "name": "Feature Flag Approval",
            "status": "approved",
            "flagName": phase3_integration_plan["featureFlag"]["name"],
            "default": phase3_integration_plan["featureFlag"]["default"],
            "scope": "pricing data source and adapter only",
        },
        {
            "name": "Rollback Approval",
            "status": "approved",
            "mechanism": phase3_rollback_plan["strategy"],
            "requirements": phase3_rollback_plan["requirements"],
        },
        {
            "name": "Consumer Coverage Approval",
            "status": "approved" if phase3_consumer_map["consumerCount"] == 13 else "rejected",
            "consumerCount": phase3_consumer_map["consumerCount"],
        },
        {
            "name": "Integration Mapping Approval",
            "status": "approved" if len(phase3_mapping) == sum(action_counts.values()) else "rejected",
            "mappingEntryCount": len(phase3_mapping),
            "actionCounts": dict(sorted(action_counts.items())),
        },
        {
            "name": "Temporary Mapping Approval",
            "status": "approved" if len(temporary_mappings) == action_counts.get("keep_existing_temporarily", 0) else "rejected",
            "temporaryMappingCount": len(temporary_mappings),
        },
        {
            "name": "Warning Mapping Approval",
            "status": "approved" if len(warning_mappings) == action_counts.get("integrate_with_warning", 0) else "rejected",
            "warningMappingCount": len(warning_mappings),
        },
        {
            "name": "Claude Sonnet 5 Approval",
            "status": "approved",
            "decision": "single canonical identity with one permanent standard PriceRecord; the canceled future increase is not current pricing",
            "timezone": "UTC",
        },
        {
            "name": "Grok 3 Approval",
            "status": "approved",
            "decision": "retired redirected identity retained; redirectTarget and billingModel are explicit; replacementModel remains evidence-gated",
        },
        {
            "name": "GPT-4.1 Family Approval",
            "status": "approved",
            "decision": "review_required, defaultSafe=false, display-only or temporary legacy paths only",
        },
        {
            "name": "Excluded Default Candidates Approval",
            "status": "approved",
            "excludedCandidates": phase26_closure["excludedCandidates"],
        },
        {
            "name": "Supabase Approval",
            "status": "approved",
            "decision": "separate later-stage projection; no irreversible dependency in Phase 4 initial implementation",
        },
        {
            "name": "Migration Sequence Approval",
            "status": "approved",
            "sequence": phase3_integration_plan["recommendedSequence"],
        },
        {
            "name": "Testing Plan Approval",
            "status": "approved",
            "requiredTests": phase3_testing_plan["requiredTests"],
        },
    ]
    blockers = [item["name"] for item in approval_items if item["status"] != "approved"]
    approval_report = {
        "generatedAt": generated_at,
        "gateName": "Phase 3.5 Website Integration Planning Approval Gate",
        "datasetRepo": r"D:\ai-api-pricing-data",
        "websiteRepoReadOnly": r"D:\ai-cost-control-tool\aicostguard-english",
        "websiteHotfix": {
            "requiredCommit": "155d0c0",
            "branch": "main",
            "statusAtGate": "clean_and_up_to_date_with_origin_main",
        },
        "phase3PlanningInputs": {
            "consumerCount": phase3_consumer_map["consumerCount"],
            "integrationMappingCount": len(phase3_mapping),
            "actionCounts": dict(sorted(action_counts.items())),
            "productionDefaultCandidateCount": phase26_closure["defaultCandidatesAfter"],
            "productionDefaultSafeCount": phase26_closure["safeAfter"],
            "productionDefaultUnsafeCount": phase26_closure["unsafeAfter"],
        },
        "approvals": approval_items,
        "temporaryMappingReview": temporary_mappings,
        "warningMappingReview": warning_mappings,
        "implementationBlockers": blockers,
        "implementationReadiness": "ready" if not blockers else "blocked",
        "safeToCommitPhase35": True,
        "safeToEnterPhase4Implementation": not blockers,
    }
    implementation_scope = {
        "generatedAt": generated_at,
        "phase": "Phase 4 initial implementation",
        "approvedInScope": [
            "repo-local generated Website projection artifact",
            "Website pricing adapter behind PRICING_V2_ENABLED=false by default",
            "shadow comparison with no user-visible result change",
            "defaultSafe enforcement in projection, adapter, and consumer tests",
            "low-risk display consumer pilot after shadow checks",
        ],
        "outOfScope": [
            "production cutover",
            "runtime GitHub Pages fetch",
            "Website UI redesign",
            "SEO restructuring",
            "Supabase production migration",
            "legacy Website dataset deletion",
            "Public V1 mutation",
        ],
        "featureFlag": {
            "name": phase3_integration_plan["featureFlag"]["name"],
            "default": "off",
            "controlsOnly": "pricing data source and adapter",
        },
        "phase4EntryConditions": [
            "Dataset Phase 3.5 artifacts committed after review",
            "Website repo starts clean on main at or after 155d0c0",
            "legacy Website pricing path retained",
            "no deploy until shadow and tests pass",
        ],
    }
    risk_register = [
        {
            "riskId": "phase35-risk-001",
            "risk": "A review_required GPT-4.1 family row could accidentally enter calculator defaults.",
            "severity": "high",
            "mitigation": "Enforce defaultSafe=false in projection, adapter, and consumer tests.",
            "owner": "Website integration owner",
        },
        {
            "riskId": "phase35-risk-002",
            "risk": "Redirected Grok 3 pricing could be displayed as an active Grok 3 replacement.",
            "severity": "medium",
            "mitigation": "Preserve retired/redirected labeling and do not infer replacementModel without official evidence.",
            "owner": "Website integration owner",
        },
        {
            "riskId": "phase35-risk-003",
            "risk": "Supabase seed migration could couple database state to Website runtime too early.",
            "severity": "medium",
            "mitigation": "Keep Supabase projection in a later stage with separate tests and rollback.",
            "owner": "Dataset integration owner",
        },
    ]
    readiness = {
        "generatedAt": generated_at,
        "implementationReadiness": "ready" if not blockers else "blocked",
        "planningReadiness": "approved",
        "safeToCommitPhase35": True,
        "safeToEnterPhase4Implementation": not blockers,
        "blockers": blockers,
        "conditionsSatisfied": {
            "datasetRepoCleanAtGateStart": True,
            "websiteRepoReadOnlyAndClean": True,
            "websiteHotfix155d0c0Confirmed": True,
            "projectionContractApproved": not blockers,
            "defaultSafeApproved": True,
            "integrationModeApproved": True,
            "shadowModeApproved": True,
            "featureFlagApproved": True,
            "rollbackApproved": True,
            "consumerCoverageApproved": True,
            "temporaryMappingsHaveExitConditions": all(item["exitCondition"] for item in temporary_mappings),
            "warningMappingsClassified": len(warning_mappings) == action_counts.get("integrate_with_warning", 0),
            "testingPlanApproved": True,
            "noRuntimeGithubPagesDependency": phase3_integration_plan["runtimePublicApiDependency"] == "not_allowed",
        },
        "remainingRisks": [item["riskId"] for item in risk_register],
    }
    return approval_report, implementation_scope, risk_register, readiness


def decimal_string(value: Any) -> str | None:
    if value is None:
        return None
    return format(Decimal(str(value)).normalize(), "f")


def number_or_none(value: str | None) -> float | int | None:
    if value is None:
        return None
    decimal = Decimal(value)
    if decimal == decimal.to_integral_value():
        return int(decimal)
    return float(decimal)


TIER_COMPARISONS = {
    "less_than",
    "less_than_or_equal",
    "greater_than",
    "greater_than_or_equal",
}


def _valid_tier_price(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )


def _tier_matches_prompt_tokens(tier: dict[str, Any], prompt_tokens: int) -> bool:
    comparison = tier["threshold_comparison"]
    threshold = tier["prompt_token_threshold"]
    if comparison == "less_than":
        return prompt_tokens < threshold
    if comparison == "less_than_or_equal":
        return prompt_tokens <= threshold
    if comparison == "greater_than":
        return prompt_tokens > threshold
    return prompt_tokens >= threshold


def validate_website_pricing_tiers(website: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Validate the optional Website source contract using canonical tier semantics."""
    tiers = website.get("pricing_tiers")
    if tiers is None:
        return None
    model_id = website.get("id", "(unknown)")
    if not isinstance(tiers, list) or len(tiers) < 2:
        raise ValueError(f"Website pricing_tiers for {model_id} must contain at least two tiers")

    tier_ids: set[str] = set()
    selectors: set[tuple[str, int, str]] = set()
    defaults = 0
    thresholds: set[int] = set()
    for index, tier in enumerate(tiers):
        label = f"Website pricing_tiers for {model_id} tier {index}"
        if not isinstance(tier, dict):
            raise ValueError(f"{label} must be an object")
        tier_id = tier.get("id")
        if not isinstance(tier_id, str) or not tier_id:
            raise ValueError(f"{label} is missing id")
        if tier_id in tier_ids:
            raise ValueError(f"Website pricing_tiers for {model_id} contain duplicate tier id {tier_id}")
        tier_ids.add(tier_id)

        for field, expected in (
            ("processing_mode", "standard"),
            ("pricing_status", "historical" if model_id == "grok-build-0.1" and website.get("status") == "retired" else "current"),
            ("threshold_token_basis", "total_prompt_tokens"),
            ("currency", "USD"),
            ("unit", "1M tokens"),
        ):
            if tier.get(field) != expected:
                raise ValueError(f"{label} has invalid {field}")
        comparison = tier.get("threshold_comparison")
        if comparison not in TIER_COMPARISONS:
            raise ValueError(f"{label} has invalid threshold_comparison")
        threshold = tier.get("prompt_token_threshold")
        if not isinstance(threshold, int) or isinstance(threshold, bool) or threshold <= 0:
            raise ValueError(f"{label} has invalid prompt_token_threshold")
        thresholds.add(threshold)
        selector = (comparison, threshold, tier["threshold_token_basis"])
        if selector in selectors:
            raise ValueError(f"Website pricing_tiers for {model_id} contain duplicate/conflicting tiers")
        selectors.add(selector)

        for field in ("cached_prompt_tokens_included", "whole_request_pricing"):
            if tier.get(field) is not True:
                raise ValueError(f"{label} requires {field}=true")
        if not isinstance(tier.get("calculation_default"), bool):
            raise ValueError(f"{label} is missing calculation_default")
        defaults += int(tier["calculation_default"])

        for field in ("input", "output"):
            if not _valid_tier_price(tier.get(field)):
                raise ValueError(f"{label} has invalid or missing {field} price")
        if tier.get("cached_input") is not None and not _valid_tier_price(tier["cached_input"]):
            raise ValueError(f"{label} has invalid cached_input price")

    if defaults != 1:
        raise ValueError(f"Website pricing_tiers for {model_id} require exactly one calculation_default tier")

    sample_points = {0}
    for threshold in thresholds:
        sample_points.update({threshold - 1, threshold, threshold + 1})
    for prompt_tokens in sorted(point for point in sample_points if point >= 0):
        matches = sum(_tier_matches_prompt_tokens(tier, prompt_tokens) for tier in tiers)
        if matches != 1:
            raise ValueError(
                f"Website pricing_tiers for {model_id} contain conflicting tiers or gaps at {prompt_tokens} prompt tokens"
            )
    return tiers


def internal_id(provider_id: str, model_id: str) -> str:
    return f"{provider_id}/{model_id}"


def source_id(provider_id: str, url: str) -> str:
    token = (
        url.replace("https://", "")
        .replace("http://", "")
        .replace("/", "-")
        .replace("#", "-")
        .replace(".", "-")
        .strip("-")
    )
    return f"source:{provider_id}:{token[:80]}"


def official_domain(provider_id: str, url: str) -> str | None:
    for domain in OFFICIAL_DOMAINS.get(provider_id, ()):
        if domain in url:
            return domain
    return None


def source_type(url: str) -> str:
    if "migration" in url or "deprecation" in url or "retirement" in url:
        return "official_deprecation_or_redirect"
    if "models" in url:
        return "official_model_docs"
    return "official_pricing_page"


def reconcile_existing_sources(
    derived_sources_by_url: dict[str, dict[str, Any]],
    existing_sources: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Preserve stable metadata for source identities already in the registry.

    A build-file address is not carried over, so a record that stops citing one also removes it.
    """
    reconciled = {url: dict(source) for url, source in derived_sources_by_url.items()}
    seen_urls: set[str] = set()
    for existing_source in existing_sources:
        url = existing_source["url"]
        if url in seen_urls:
            raise ValueError(f"Existing sources contain duplicate URL {url}")
        seen_urls.add(url)
        expected_source_id = source_id(existing_source["providerId"], url)
        if existing_source.get("sourceId") != expected_source_id:
            raise ValueError(f"Existing source identity mismatch for {url}")
        if is_build_file_url(url):
            continue
        reconciled[url] = {
            key: value
            for key, value in existing_source.items()
            if key != "sourceId"
        }
    return reconciled


def refresh_verified_record_sources(
    sources_by_url: dict[str, dict[str, Any]],
    public_by_key: dict[tuple[str, str], dict[str, Any]],
    refresh_keys: list[tuple[str, str]],
    fetched_urls: dict[tuple[str, str], set[str]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Refresh source metadata only for explicitly reverified canonical records.

    When ``fetched_urls`` names the pages captured for a record's re-verification, only those
    pages are re-stamped: a listed page that was not fetched (an announcement that answers 403
    to scripts, say) keeps the date it was last actually checked.
    """
    refreshed = {url: dict(source) for url, source in sources_by_url.items()}
    for key in refresh_keys:
        public = public_by_key.get(key)
        if public is None:
            raise ValueError(f"Unknown canonical source refresh record {key[0]}/{key[1]}")
        accessed_at = public.get("accessed_at")
        verified_at = public.get("last_verified_at")
        if not accessed_at or not verified_at:
            raise ValueError(f"Canonical source refresh record lacks timestamps {key[0]}/{key[1]}")
        fetched = (fetched_urls or {}).get(key)
        for url in public_source_urls(public):
            if fetched is not None and url not in fetched:
                continue
            source = refreshed.get(url)
            if source is None:
                raise ValueError(f"Canonical source refresh URL is missing from registry: {url}")
            source["accessedAt"] = max(source.get("accessedAt") or accessed_at, accessed_at)
            source["checkedAt"] = max(source.get("checkedAt") or accessed_at, accessed_at)
            source["verifiedAt"] = max(source.get("verifiedAt") or verified_at, verified_at)
            source["verificationStatus"] = "verified"
    return refreshed


def canonical_evidence_url_aliases(url: str) -> set[str]:
    """Canonical source URLs verified by an evidence capture URL (such as Gemini .md mirrors)."""
    aliases = {url}
    if url.startswith("https://aistudio.google.com/docs/"):
        suffix = url.removeprefix("https://aistudio.google.com/docs/").removesuffix(".md")
        aliases.add(f"https://ai.google.dev/gemini-api/docs/{suffix}")
    elif url.startswith("https://ai.google.dev/gemini-api/docs/") and url.endswith(".md"):
        aliases.add(url.removesuffix(".md"))
    return aliases


def parse_utc_timestamp(value: str) -> str:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise ValueError(f"Expected explicit UTC timestamp, got: {value}")
    return parsed.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def reverification_evidence_urls(
    public_by_key: dict[tuple[str, str], dict[str, Any]],
    refresh_keys: list[tuple[str, str]],
    evidence_root: Path | None = None,
) -> dict[tuple[str, str], set[str]]:
    """Pages captured under reports/price-evidence at each record's last_verified_at stamp.

    Records with no capture at that stamp are left out, so their refresh keeps the old
    behaviour of re-stamping every listed source.
    """
    root = evidence_root or ROOT / "reports/price-evidence"
    found: dict[tuple[str, str], set[str]] = {}
    for key in refresh_keys:
        verified_at = (public_by_key.get(key) or {}).get("last_verified_at") or ""
        stamp = verified_at.replace("-", "").replace(":", "")
        if not stamp:
            continue
        urls: set[str] = set()
        for path in sorted((root / key[0] / key[1]).glob(f"{stamp[:8]}T*.json")):
            # Same-day captures up to the stamp belong to this re-verification (one model can need
            # several captures, e.g. a docs page and a separate pricing page).
            if path.stem <= stamp:
                capture = json.loads(path.read_text(encoding="utf-8"))
                for page in capture.get("pages", []):
                    page_url = page.get("url")
                    if isinstance(page_url, str) and page_url:
                        urls.update(canonical_evidence_url_aliases(page_url))
        if urls:
            found[key] = urls
    return found


def website_provider_id(record: dict[str, Any]) -> str:
    return PROVIDER_SLUGS.get(record["provider"], record["provider"].lower().replace(" ", "-"))


def has_verified_non_token_components(public: dict[str, Any] | None) -> bool:
    components = (public or {}).get("pricing_components", [])
    return bool(components) and all(
        component["unit"] != "per_1m_tokens"
        for component in components
    )


def has_verified_price_record_evidence(public: dict[str, Any] | None) -> bool:
    if not public or not public.get("price_records"):
        return False
    try:
        validate_model_price_records(public)
    except PricingContractError:
        return False
    return True


def status_parts(provider_id: str, model_id: str, public: dict[str, Any] | None, website: dict[str, Any] | None,
                 *, mini_authority: dict[str, Any] | None = None) -> dict[str, Any]:
    if (public or {}).get("lifecycle_conflict"):
        lifecycle_authority.validate_unresolved_conflict(public)
        return {"lifecycleStatus": "unknown", "releaseStage": "unknown", "availability": "Lifecycle source conflict", "verificationStatus": "review_required"}
    website_status = (website or {}).get("status")
    public_status = (public or {}).get("status")
    if (provider_id, model_id) in REVIEW_REQUIRED_IDS:
        # Lifecycle authority is independent of the unchanged family review gate.
        lifecycle = "deprecated"
        if (provider_id, model_id) == ("openai", "gpt-4.1"):
            lifecycle = public_status if public_status in {"active", "deprecated", "retired"} else "unknown"
        elif (provider_id, model_id) == ("openai", "gpt-4.1-mini"):
            authority = (lifecycle_authority.load_authority() if mini_authority is None
                         else lifecycle_authority.validate_authority([mini_authority]))
            lifecycle = authority["normalizedLifecycleStatus"]
        elif (provider_id, model_id) == ("openai", "gpt-4.1-nano") and website_status == "retired":
            # OpenAI shut gpt-4.1-nano down on 2026-10-23 (deprecations page); the Website
            # editorial row records it as retired. The family review gate is unchanged.
            lifecycle = "retired"
        return {
            "lifecycleStatus": lifecycle,
            "releaseStage": "legacy",
            "availability": "Legacy" if (provider_id, model_id) == ("openai", "gpt-4.1-mini") else (website or {}).get("availability", "Legacy"),
            "verificationStatus": "review_required",
        }
    if provider_id == "xai" and model_id == "grok-3":
        return {
            "lifecycleStatus": "retired",
            "releaseStage": "legacy",
            "availability": (website or {}).get("availability", "Retired"),
            "verificationStatus": "verified",
        }
    # Canonical lifecycle is authoritative; Website editorial labels describe presentation.
    if public_status in {"active", "preview", "deprecated", "retired"}:
        lifecycle = "active" if public_status == "preview" else public_status
    elif (website or {}).get("lifecycleStatus") in {"active", "deprecated", "retired", "unknown"}:
        lifecycle = website["lifecycleStatus"]
    elif website_status == "retired":
        lifecycle = "retired"
    elif website_status == "deprecated":
        lifecycle = "deprecated"
    elif website_status == "legacy":
        lifecycle = "unknown"
    else:
        lifecycle = "active"

    if (public or {}).get("release_stage"):
        release_stage = public["release_stage"]
    elif website_status == "preview" or public_status == "preview":
        release_stage = "preview"
    elif website_status in {"legacy", "deprecated", "retired"}:
        release_stage = "legacy"
    elif website_status == "specialized":
        release_stage = "specialized"
    else:
        release_stage = "stable"

    verification = (
        "verified"
        if public and (
            website
            or has_verified_price_record_evidence(public)
            or has_verified_non_token_components(public)
            or (provider_id, model_id) in VERIFIED_PUBLIC_ONLY_KEYS
        )
        else "partially_verified"
    )
    availability = MODEL_AVAILABILITY_OVERRIDES.get((provider_id, model_id))
    if availability is None:
        availability = (website or {}).get("availability", public_status or "unknown")
    return {
        "lifecycleStatus": lifecycle,
        "releaseStage": release_stage,
        "availability": availability,
        "verificationStatus": verification,
    }


def scheduled_lifecycle_transition(
    provider_id: str,
    public: dict[str, Any] | None,
) -> dict[str, Any] | None:
    lifecycle = (public or {}).get("lifecycle")
    if lifecycle is None or lifecycle.get("scheduled_transition") is None:
        return None
    transition = lifecycle["scheduled_transition"]
    return {
        "kind": transition["kind"],
        "effectiveFrom": transition["effective_from"],
        "sourceSlugRemainsResolvable": transition["source_slug_remains_resolvable"],
        "redirectTargetInternalId": internal_id(provider_id, transition["redirect_target_model_id"]),
        "targetConfiguration": dict(sorted(transition["target_configuration"].items())),
        "billingSource": transition["billing_source"],
        "billingModelInternalId": internal_id(provider_id, transition["billing_model_id"]),
        "billingConfiguration": dict(sorted(transition["billing_configuration"].items())),
    }


def transition_is_effective(transition: dict[str, Any] | None, generated_at: str) -> bool:
    if transition is None:
        return False
    effective_from = transition["effectiveFrom"]
    effective_at = datetime.fromisoformat(
        f"{effective_from}T00:00:00+00:00"
        if "T" not in effective_from
        else effective_from.replace("Z", "+00:00")
    )
    generated = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
    return effective_at <= generated


def official_ids(provider_id: str, model_id: str, public: dict[str, Any] | None, website: dict[str, Any] | None) -> list[dict[str, str]]:
    kind = "canonical"
    if (provider_id, model_id) in IDENTITY_COLLAPSE:
        kind = IDENTITY_COLLAPSE[(provider_id, model_id)]["identityType"].replace("_id", "")
    values: list[dict[str, str]] = []
    if public:
        values.append({"id": model_id, "type": kind, "source": "public_dataset"})
        values.extend(
            {"id": alias, "type": "alias", "source": "public_dataset"}
            for alias in public.get("aliases", [])
        )
    if website:
        values.append({"id": model_id, "type": kind, "source": "website_dataset"})
    seen: set[tuple[str, str, str]] = set()
    deduped = []
    for item in values:
        key = (item["id"], item["type"], item["source"])
        if key not in seen:
            seen.add(key)
            deduped.append(item)
    return deduped


def public_source_urls(record: dict[str, Any] | None) -> list[str]:
    if not record:
        return []
    urls = list(record.get("official_source_urls") or [record["official_source_url"]])
    if record.get("release_evidence"):
        urls.append(record["release_evidence"]["url"])
    for price_record in record.get("price_records", []):
        urls.extend(price_record.get("source_refs", []))
        for rule in price_record.get("region_policy", {}).get("availability", {}).get("rules", []):
            urls.extend(rule.get("source_refs", []))
        for adjustment in price_record.get("region_policy", {}).get("price_adjustments", []):
            urls.extend(adjustment.get("source_refs", []))
    for allowance in record.get("conditional_usage_allowances", []):
        urls.extend(allowance.get("source_refs", []))
    if record.get("model_selection"):
        urls.extend(record["model_selection"].get("source_refs", []))
    return sorted(set(urls))


def projected_context_window_tokens(public: dict[str, Any] | None) -> int | None:
    if not public or public.get("project_context_window") is not True:
        return None
    return public.get("context_window_tokens")


def source_refs_for(provider_id: str, public: dict[str, Any] | None, website: dict[str, Any] | None, source_by_url: dict[str, str], *, include_release: bool = False) -> list[str]:
    urls = public_source_urls(public)
    if public and not include_release and public.get("release_evidence"):
        release_url = public["release_evidence"]["url"]
        if release_url not in (public.get("official_source_urls") or [public["official_source_url"]]):
            urls = [url for url in urls if url != release_url]
    website_url = (website or {}).get("officialPriceUrl")
    if website_url:
        urls.append(website_url)
    return sorted({source_by_url[url] for url in urls})


def build_declarative_price_records(
    model_internal_id: str,
    public: dict[str, Any],
    website: dict[str, Any] | None,
    source_by_url: dict[str, str],
) -> list[dict[str, Any]]:
    """Build V2 records from a canonical contract without provider/model inference."""

    declarative_records = public.get("price_records", [])
    if not declarative_records:
        return []
    validate_model_price_records(public)
    normalized_records = normalize_canonical_price_records(
        model_internal_id,
        declarative_records,
        source_by_url,
    )
    for normalized_record in normalized_records:
        normalized_record["sourceDatasetIds"] = {
            "publicDatasetIds": [public["model_id"]],
            "websiteIds": [website["id"]] if website else [],
        }
    return normalized_records


def make_charges(
    prefix: str,
    values: dict[str, Any],
    source: str,
    input_modality: str = "text",
    output_modality: str = "text",
) -> list[dict[str, Any]]:
    cache_write_component = values.get("cache_write_component", "cache_write_5m")
    mapping = [
        ("input", values.get("input"), input_modality),
        ("cached_input", values.get("cached_input"), input_modality),
        (cache_write_component, values.get("cache_write"), input_modality),
        ("cache_write_1h", values.get("cache_write_1h"), input_modality),
        ("output", values.get("output"), output_modality),
    ]
    if source == "website":
        mapping = [
            ("input", values.get("inputPrice"), input_modality),
            ("cached_input", values.get("cachedInputPrice"), input_modality),
            ("output", values.get("outputPrice"), output_modality),
        ]
    charges = []
    for component, value, modality in mapping:
        amount = decimal_string(value)
        if amount is not None:
            charges.append(
                {
                    "chargeId": f"{prefix}:{component}:{modality}:per_1m_tokens",
                    "component": component,
                    "modality": modality,
                    "unit": "per_1m_tokens",
                    "amount": amount,
                }
            )
    return charges


def build_tier_price_record(
    model_internal_id: str,
    tier: dict[str, Any],
    *,
    effective_from: str | None,
    source_refs: list[str],
    billing_note: str,
    verification: str,
    source_dataset_ids: dict[str, list[str]],
) -> dict[str, Any]:
    tier_id = (
        f"price:{model_internal_id}:{tier['processing_mode']}:"
        f"{tier['id']}:{tier['pricing_status']}"
    )
    return {
        "pricingId": tier_id,
        "modelInternalId": model_internal_id,
        "processingMode": tier["processing_mode"],
        "pricingStatus": tier["pricing_status"],
        "contextClass": tier["id"],
        "regionPolicy": "global",
        "promptTokenThreshold": tier["prompt_token_threshold"],
        "tierSelection": {
            "comparison": tier["threshold_comparison"],
            "tokenBasis": tier["threshold_token_basis"],
            "cachedPromptTokensIncluded": tier["cached_prompt_tokens_included"],
            "wholeRequestPricing": tier["whole_request_pricing"],
        },
        "effectiveFrom": effective_from,
        "effectiveUntil": None,
        "currency": tier["currency"],
        "charges": make_charges(tier_id, tier, "public"),
        "sourceRefs": source_refs,
        "billingNote": billing_note,
        "verificationStatus": verification,
        "calculationDefault": tier["calculation_default"],
        "sourceDatasetIds": source_dataset_ids,
    }


def build_website_tier_price_records(
    model_internal_id: str,
    website: dict[str, Any],
    *,
    source_refs: list[str],
    verification: str,
) -> list[dict[str, Any]] | None:
    tiers = validate_website_pricing_tiers(website)
    if tiers is None:
        return None
    records = []
    for tier in tiers:
        # Keep the original IDs in archived references, including all charge IDs.
        archived = tier["pricing_status"] == "historical"
        record = build_tier_price_record(
            model_internal_id,
            {**tier, "pricing_status": "current"} if archived else tier,
            effective_from=website.get("lastUpdated"),
            source_refs=source_refs,
            billing_note=website.get("priceNote", ""),
            verification=verification,
            source_dataset_ids={"publicDatasetIds": [], "websiteIds": [website["id"]]},
        )
        if archived:
            record.update(pricingStatus="historical", calculationDefault=False,
                          effectiveUntil=website["retirementDate"],
                          verifiedAt=website["lastVerifiedAt"], checkedAt=website["lastCheckedAt"])
        records.append(record)
    return records


def price_lookup(record: dict[str, Any]) -> dict[str, str | None]:
    values = {charge["component"]: charge["amount"] for charge in record["charges"]}
    return {
        "input": values.get("input"),
        "cached_input": values.get("cached_input", values.get("cache_read")),
        "output": values.get("output"),
    }


def source_side(public: dict[str, Any] | None, website: dict[str, Any] | None) -> str:
    if public and website:
        return "common"
    if public:
        return "public_only"
    return "website_only"


def update_access_metadata(website_path: Path) -> None:
    """Preserve every existing non-access fact and price source reference."""
    public = {(m["provider_id"], m["model_id"]): m for m in read_json(CANONICAL / "models.json")}
    website = {(website_provider_id(m), m["id"]): m for m in read_json(website_path)}
    registry = read_json(PREVIEW / "sources.json")
    source_urls = {s["url"]: {k: v for k, v in s.items() if k != "sourceId"} for s in registry}
    existing_ids = {s["url"]: s["sourceId"] for s in registry}
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    updates = {}
    for identity in read_json(PREVIEW / "model-identity-registry.json"):
        key = tuple(identity["internalId"].split("/", 1))
        facts, authority = resolve_authoritative_facts(public.get(key), website.get(key), key[0])
        register_sources(source_urls, facts, key[0])
        updates[identity["internalId"]] = (facts, authority, revision if authority == "canonical" else (website.get(key) or {}).get("accessAuthorityRevision"))
    by_url = {url: existing_ids.get(url) or source_id(meta["providerId"], url) for url, meta in source_urls.items()}
    if len(set(by_url.values())) != len(by_url):
        raise ValueError("ACCESS_SOURCE_ID: duplicate normalized source identity")
    sources = sorted([{"sourceId": by_url[url], **meta} for url, meta in source_urls.items()], key=lambda s: s["sourceId"])
    sources_by_id = {s["sourceId"]: s for s in sources}
    prices = read_json(PREVIEW / "prices.json")
    outputs = {}
    for filename in ("model-identity-registry.json", "models.json"):
        rows = read_json(PREVIEW / filename)
        for row in rows:
            facts, authority, base = updates[row["internalId"]]
            row.update(project_facts(facts, by_url, authority, base))
            validate_projected_metadata(row, sources_by_id, prices)
        if filename == "model-identity-registry.json":
            apply_approved_aliases(rows, sources_by_id, {internal_id(*key) for key in public})
            for row in rows:
                validate_projected_metadata(row, sources_by_id, prices)
        outputs[filename] = rows
    # Validate the full result before writing.
    write_json(PREVIEW / "sources.json", sources)
    for filename, rows in outputs.items():
        write_json(PREVIEW / filename, rows)
    print(f"updated access metadata: {len(updates)} frozen identities; {len(prices)} unchanged prices")


GPT41_TARGET = "openai/gpt-4.1"
GPT41_JSON_TARGETS = {
    "model-identity-registry.json": (None, "internalId"),
    "models.json": (None, "internalId"),
    "generated/model-pricing.v2.json": ("models", "canonicalInternalId"),
}
GPT41_SQL = "generated/seed-pricing.preview.sql"


def frozen_preview(preview: Path) -> dict[str, bytes]:
    return {path.relative_to(preview).as_posix(): path.read_bytes()
            for path in sorted(preview.rglob("*")) if path.is_file()}


def exact_gpt41(rows: Any, field: str, expected: str = GPT41_TARGET) -> dict:
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("GPT41_STRUCTURE: expected object array")
    matches = [row for row in rows if row.get(field) == expected]
    if len(matches) != 1:
        raise ValueError("GPT41_IDENTITY: target must exist exactly once")
    return matches[0]


def audit_gpt41_delta(baseline: dict[str, bytes], candidate: dict[str, bytes], lifecycle: str,
                      *, target: str = GPT41_TARGET) -> None:
    """Reject any semantic or byte delta outside the single lifecycle field."""
    if baseline.keys() != candidate.keys():
        raise ValueError("GPT41_DIFF: artifact files changed")
    allowed = {*GPT41_JSON_TARGETS, GPT41_SQL}
    for name, original in baseline.items():
        proposed = candidate[name]
        if name not in allowed:
            if original != proposed:
                raise ValueError("GPT41_DIFF: non-target artifact changed: " + name)
            continue
        if name == GPT41_SQL:
            try:
                from sql_seed import parse_seed
            except ModuleNotFoundError:
                from scripts.sql_seed import parse_seed
            before, after = parse_seed(original.decode()), parse_seed(proposed.decode())
            if [(r.table, r.key) for r in before] != [(r.table, r.key) for r in after]:
                raise ValueError("GPT41_SQL: keys or order changed")
            if not all(r.in_transaction and r.upsert for r in after):
                raise ValueError("GPT41_SQL: transaction/upsert violation")
            targets = [r for r in after if r.table == "models" and r.key == target]
            if len(targets) != 1:
                raise ValueError("GPT41_SQL: target missing")
            for old, new in zip(before, after):
                if old.table == "models" and old.key == target:
                    expected = {**old.payload, "lifecycleStatus": lifecycle}
                    if new.payload != expected:
                        raise ValueError("GPT41_SQL: target payload drift")
                elif old.raw != new.raw:
                    raise ValueError("GPT41_SQL: non-target INSERT changed")
            continue
        old, new = json.loads(original), json.loads(proposed)
        container, field = GPT41_JSON_TARGETS[name]
        target_row = exact_gpt41(new[container] if container else new, field, target)
        if target_row.get("lifecycleStatus") != lifecycle:
            raise ValueError("GPT41_DIFF: incorrect lifecycle")
        restored = copy.deepcopy(new)
        old_target = exact_gpt41(old[container] if container else old, field, target)
        exact_gpt41(restored[container] if container else restored, field, target)["lifecycleStatus"] = old_target["lifecycleStatus"]
        if restored != old or proposed != render_json(new).encode():
            raise ValueError("GPT41_DIFF: non-target field or serialization changed")


def gpt41_candidates(baseline: dict[str, bytes], canonical: list[dict]) -> dict[str, bytes]:
    public = exact_gpt41([r for r in canonical if r.get("provider_id") == "openai"], "model_id", "gpt-4.1")
    if public.get("status") != "active":
        raise ValueError("GPT41_CANONICAL: expected reviewed active baseline")
    website = exact_gpt41(json.loads(baseline["generated/model-pricing.website-preview.json"]), "id", "gpt-4.1")
    parts = status_parts("openai", "gpt-4.1", public, website)
    if parts != {"lifecycleStatus": "active", "releaseStage": "legacy",
                 "availability": "Legacy", "verificationStatus": "review_required"}:
        raise ValueError("GPT41_RULE: lifecycle or safety policy changed")
    result = dict(baseline)
    for name, (container, field) in GPT41_JSON_TARGETS.items():
        document = json.loads(baseline[name])
        if container and (not isinstance(document, dict) or container not in document):
            raise ValueError("GPT41_STRUCTURE: missing models array")
        target = exact_gpt41(document[container] if container else document, field)
        required = {"releaseStage": "legacy", "verificationStatus": "review_required",
                    "availability": "Legacy", "accessStatus": "unknown", "bindingStatus": "unresolved"}
        if name == "models.json":
            required["defaultPriceRecordId"] = None
        if container:
            required.update(defaultSafe=False, selectedPriceRecordId=None)
        if any(key not in target or target[key] != value for key, value in required.items()):
            raise ValueError("GPT41_SAFETY: target eligibility or structure differs")
        if target.get("lifecycleStatus") not in {"deprecated", "active"}:
            raise ValueError("GPT41_LIFECYCLE: unexpected baseline")
        if baseline[name] != render_json(document).encode():
            raise ValueError("GPT41_SERIALIZER: unexpected baseline format")
        target["lifecycleStatus"] = parts["lifecycleStatus"]
        result[name] = render_json(document).encode()
    sources, models, prices = [json.loads(baseline[name]) for name in ("sources.json", "models.json", "prices.json")]
    if (len(json.loads(baseline["model-identity-registry.json"])), len(models), len(prices),
        sum(len(row["charges"]) for row in prices), len(sources)) != (97, 94, 250, 751, 170):
        raise ValueError("GPT41_UNIVERSE: frozen baseline counts differ")
    if any(row.get("calculationDefault") is not False or row.get("verificationStatus") != "review_required"
           for row in prices if row.get("modelInternalId") == GPT41_TARGET):
        raise ValueError("GPT41_SAFETY: target PriceRecord eligibility changed")
    if baseline[GPT41_SQL] != render_sql_seed(sources, models, prices).encode():
        raise ValueError("GPT41_SQL: persisted baseline parity failure")
    result[GPT41_SQL] = render_sql_seed(sources, json.loads(result["models.json"]), prices).encode()
    audit_gpt41_delta(baseline, result, parts["lifecycleStatus"])
    return result


def persist_gpt41(preview: Path, baseline: dict[str, bytes], candidate: dict[str, bytes]) -> None:
    """Preflight in TEMP, then replace files; roll back completed replacements on error."""
    audit_gpt41_delta(baseline, candidate, "active")
    with tempfile.TemporaryDirectory(prefix="gpt41-review-") as review_dir:
        review = Path(review_dir)
        for name, data in candidate.items():
            path = review / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        audit_gpt41_delta(baseline, frozen_preview(review), "active")
        if frozen_preview(preview) != baseline:
            raise ValueError("GPT41_CONCURRENT: persisted inputs changed")
        changed = [name for name in candidate if candidate[name] != baseline[name]]
        # Stage replacements and backups on the destination volume for os.replace.
        with tempfile.TemporaryDirectory(prefix=".gpt41-stage-", dir=preview.parent) as staging_dir:
            staging = Path(staging_dir)
            for index, name in enumerate(changed):
                (staging / f"new-{index}").write_bytes(candidate[name])
                (staging / f"old-{index}").write_bytes(baseline[name])
            if frozen_preview(preview) != baseline:
                raise ValueError("GPT41_CONCURRENT: persisted inputs changed")
            completed = []
            try:
                for index, name in enumerate(changed):
                    os.replace(staging / f"new-{index}", preview / name)
                    completed.append((index, name))
                if frozen_preview(preview) != candidate:
                    raise ValueError("GPT41_WRITE: persisted candidate mismatch")
            except BaseException:
                for index, name in reversed(completed):
                    os.replace(staging / f"old-{index}", preview / name)
                raise


def targeted_gpt41_lifecycle(write: bool) -> None:
    baseline = frozen_preview(PREVIEW)
    canonical_bytes = (CANONICAL / "models.json").read_bytes()
    candidate = gpt41_candidates(baseline, json.loads(canonical_bytes))
    if (CANONICAL / "models.json").read_bytes() != canonical_bytes:
        raise ValueError("GPT41_CONCURRENT: canonical changed")
    if write:
        persist_gpt41(PREVIEW, baseline, candidate)
        print("Targeted GPT-4.1 lifecycle artifacts written.")
    elif candidate != baseline:
        raise ValueError("GPT41_CHECK: persisted lifecycle artifacts differ")
    else:
        print("Targeted GPT-4.1 lifecycle artifacts are in sync.")


def mini_candidates(baseline: dict[str, bytes], authority: dict[str, Any]) -> dict[str, bytes]:
    """Reconcile one reviewed lifecycle while retaining every frozen price/source byte."""
    target = lifecycle_authority.MINI_ID
    authority = lifecycle_authority.validate_authority([authority])
    website = exact_gpt41(json.loads(baseline["generated/model-pricing.website-preview.json"]), "id", "gpt-4.1-mini")
    parts = status_parts("openai", "gpt-4.1-mini", None, website, mini_authority=authority)
    if parts != {"lifecycleStatus": "deprecated", "releaseStage": "legacy",
                 "availability": "Legacy", "verificationStatus": "review_required"}:
        raise ValueError("MINI_RULE: lifecycle and review contract mismatch")
    result = dict(baseline)
    for name, (container, field) in GPT41_JSON_TARGETS.items():
        document = json.loads(baseline[name])
        if container and (not isinstance(document, dict) or container not in document):
            raise ValueError("MINI_STRUCTURE: missing models array")
        row = exact_gpt41(document[container] if container else document, field, target)
        required = {"releaseStage": "legacy", "availability": "Legacy", "verificationStatus": "review_required",
                    "accessStatus": "unknown", "bindingStatus": "unresolved"}
        if name == "models.json":
            required["defaultPriceRecordId"] = None
        if container:
            required.update(defaultSafe=False, selectedPriceRecordId=None)
        if any(key not in row or row[key] != value for key, value in required.items()):
            raise ValueError("MINI_SAFETY: pricing/access/selection veto differs")
        if row.get("lifecycleStatus") not in {"deprecated", "active"}:
            raise ValueError("MINI_LIFECYCLE: unexpected frozen state")
        if baseline[name] != render_json(document).encode():
            raise ValueError("MINI_SERIALIZER: unexpected frozen format")
        row["lifecycleStatus"] = parts["lifecycleStatus"]
        result[name] = render_json(document).encode()
    sources, models, prices = [json.loads(baseline[name]) for name in ("sources.json", "models.json", "prices.json")]
    # The historical fixture uses a smaller catalog. For live runs compare the
    # whole input universe with HEAD, allowing only an already-applied mini change.
    if baseline == frozen_preview(PREVIEW) and PREVIEW.is_relative_to(ROOT):
        committed = dict(baseline)
        for name in (*GPT41_JSON_TARGETS, GPT41_SQL, "prices.json", "sources.json"):
            path = (PREVIEW / name).relative_to(ROOT).as_posix()
            committed[name] = subprocess.check_output(["git", "-C", str(ROOT), "show", f"HEAD:{path}"])
        audit_gpt41_delta(committed, baseline, exact_gpt41(models, "internalId", target)["lifecycleStatus"], target=target)
    target_prices = [row for row in prices if row["modelInternalId"] == target]
    if (len(target_prices) != 1 or target_prices[0]["calculationDefault"] is not False
            or target_prices[0]["verificationStatus"] != "review_required"
            or target_prices[0]["processingMode"] != "standard"
            or [(charge["component"], charge["amount"]) for charge in target_prices[0]["charges"]]
            != [("input", "0.4"), ("output", "1.6")]):
        raise ValueError("MINI_PRICE: frozen single Standard record differs")
    if baseline[GPT41_SQL] != render_sql_seed(sources, models, prices).encode():
        raise ValueError("MINI_SQL: frozen renderer parity failure")
    result[GPT41_SQL] = render_sql_seed(sources, json.loads(result["models.json"]), prices).encode()
    audit_mini_delta(baseline, result)
    return result


def audit_mini_delta(baseline: dict[str, bytes], candidate: dict[str, bytes]) -> None:
    audit_gpt41_delta(baseline, candidate, "deprecated", target=lifecycle_authority.MINI_ID)
    expected_sql = render_sql_seed(*[json.loads(candidate[name]) for name in ("sources.json", "models.json", "prices.json")]).encode()
    if candidate[GPT41_SQL] != expected_sql:
        raise ValueError("MINI_SQL: formal renderer/transaction bytes differ")


def lifecycle_git_head() -> str:
    return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout.strip()


def mini_context() -> dict[Path, bytes]:
    paths = [CANONICAL / "models.json", lifecycle_authority.AUTHORITY_PATH, lifecycle_authority.SCHEMA_PATH,
             Path(__file__), Path(lifecycle_authority.__file__), ROOT / "scripts/sql_seed.py",
             ROOT / "scripts/validate_pricing_v2_preview.py", ROOT / "scripts/generate_website_projection_v2.py"]
    paths.extend(sorted((ROOT / "scripts").glob("*.py")))
    paths.extend(sorted((ROOT / "schema").glob("*.json")))
    paths.extend(sorted(CANONICAL.glob("*.json")))
    try:
        return {path: path.read_bytes() for path in paths}
    except OSError as exc:
        raise ValueError("MINI_INPUT: missing frozen input") from exc


def assert_mini_context(context: dict[Path, bytes], head: str) -> None:
    if lifecycle_git_head() != head or any(not path.exists() or path.read_bytes() != data for path, data in context.items()):
        raise ValueError("MINI_CONCURRENT: authority, schema, source or HEAD changed")


def review_mini_candidate(baseline: dict[str, bytes], candidate: dict[str, bytes],
                          context: dict[Path, bytes], head: str) -> Path:
    audit_mini_delta(baseline, candidate)
    review = Path(tempfile.mkdtemp(prefix="mini-lifecycle-review-"))
    for name, data in candidate.items():
        path = review / "preview" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    for name, data in baseline.items():
        path = review / "original" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    # Full existing validator, with only its artifact root redirected into SYSTEM TEMP.
    try:
        import validate_pricing_v2_preview as validator
    except ModuleNotFoundError:
        from scripts import validate_pricing_v2_preview as validator
    original_preview = validator.PREVIEW
    try:
        validator.PREVIEW = review / "preview"
        summary = validator.validate_preview()
    finally:
        validator.PREVIEW = original_preview
    if frozen_preview(review / "preview") != candidate or frozen_preview(review / "original") != baseline:
        raise ValueError("MINI_REVIEW: TEMP candidate/original bytes changed")
    manifest = {"head": head, "scope": "mini lifecycle only", "validation": summary,
                "inputs": {str(path): hashlib.sha256(data).hexdigest() for path, data in context.items()},
                "artifacts": {name: {"before": hashlib.sha256(data).hexdigest(),
                                      "after": hashlib.sha256(candidate[name]).hexdigest()}
                              for name, data in baseline.items()}}
    (review / "review.json").write_text(render_json(manifest), encoding="utf-8")
    assert_mini_context(context, head)
    return review


def write_mini_artifact(path: Path, data: bytes) -> None:
    with path.open("wb") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def persist_mini(preview: Path, baseline: dict[str, bytes], candidate: dict[str, bytes],
                 context: dict[Path, bytes], head: str, review: Path) -> None:
    audit_mini_delta(baseline, candidate)
    if frozen_preview(review / "preview") != candidate or frozen_preview(review / "original") != baseline:
        raise ValueError("MINI_REVIEW: TEMP candidate/original bytes changed")
    working = dict(baseline)
    attempted: list[str] = []
    try:
        for name in baseline:
            if candidate[name] == baseline[name]:
                continue
            assert_mini_context(context, head)
            if frozen_preview(preview) != working:
                raise ValueError("MINI_CONCURRENT: artifact input changed")
            # Register before writing so a partially failed write is restored too.
            attempted.append(name)
            write_mini_artifact(preview / name, candidate[name])
            working[name] = candidate[name]
        assert_mini_context(context, head)
        if frozen_preview(preview) != candidate:
            raise ValueError("MINI_WRITE: persisted bytes differ")
    except BaseException:
        for name in reversed(attempted):
            (preview / name).write_bytes(baseline[name])
        raise


def targeted_identity_lifecycle(model_id: str, write: bool) -> None:
    if model_id != lifecycle_authority.MINI_ID:
        raise ValueError("MINI_TARGET: only openai/gpt-4.1-mini is approved")
    head = lifecycle_git_head()
    context = mini_context()
    baseline = frozen_preview(PREVIEW)
    canonical = json.loads(context[CANONICAL / "models.json"])
    if any((row["provider_id"], row["model_id"]) == ("openai", "gpt-4.1-mini") for row in canonical):
        raise ValueError("MINI_AUTHORITY: canonical model unexpectedly exists")
    authority = lifecycle_authority.validate_authority(
        lifecycle_authority.parsed(context[lifecycle_authority.AUTHORITY_PATH]),
        lifecycle_authority.parsed(context[lifecycle_authority.SCHEMA_PATH]))
    candidate = mini_candidates(baseline, authority)
    review = review_mini_candidate(baseline, candidate, context, head)
    print(f"Mini lifecycle TEMP review: {review}")
    assert_mini_context(context, head)
    if frozen_preview(PREVIEW) != baseline:
        raise ValueError("MINI_CONCURRENT: preview changed before persistence")
    if write:
        persist_mini(PREVIEW, baseline, candidate, context, head, review)
        print("Targeted mini lifecycle artifacts written.")
    elif candidate != baseline:
        raise ValueError("MINI_CHECK: persisted mini lifecycle artifacts differ")
    else:
        print("Targeted mini lifecycle artifacts are in sync.")


RICH_COMPATIBILITY_REASON = (
    "Canonical-only multi-record contract is exposed through the rich Website projection."
)


def reconcile_preserved_compatibility_rows(
    website_projection: list[dict[str, Any]],
    parity_details: list[dict[str, Any]],
    expected_difference: list[dict[str, Any]],
    existing_compatibility_rows: list[dict[str, Any]],
    canonical_internal_ids: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Preserve richer compatibility rows and keep their parity evidence in sync."""
    existing_by_id = {row["id"]: row for row in existing_compatibility_rows}
    projected_ids = {row["id"] for row in website_projection}

    for index, row in enumerate(website_projection):
        existing_row = existing_by_id.get(row["id"])
        if (
            existing_row is not None
            and "canonicalInternalId" in existing_row
            and "canonicalInternalId" not in row
        ):
            website_projection[index] = existing_row

    preserved_rows = sorted(
        (
            row
            for row in existing_by_id.values()
            if row["id"] not in projected_ids
            and row.get("canonicalInternalId") in canonical_internal_ids
        ),
        key=lambda row: (row["canonicalInternalId"], row["id"]),
    )
    website_projection.extend(preserved_rows)

    preserved_internal_ids = {row["canonicalInternalId"] for row in preserved_rows}
    parity_details[:] = [
        item for item in parity_details if item["internalId"] not in preserved_internal_ids
    ]
    expected_difference[:] = [
        item for item in expected_difference if item["internalId"] not in preserved_internal_ids
    ]
    for row in preserved_rows:
        internal_id = row["canonicalInternalId"]
        values = {
            "inputPrice": row["inputPrice"],
            "cachedInputPrice": row["cachedInputPrice"],
            "outputPrice": row["outputPrice"],
        }
        parity_details.append(
            {
                "modelId": row["id"],
                "internalId": internal_id,
                "oldWebsiteValue": None,
                "v2PreviewValue": values,
                "classification": "expected_difference",
                "reason": RICH_COMPATIBILITY_REASON,
            }
        )
        expected_difference.append(
            {"internalId": internal_id, "reason": RICH_COMPATIBILITY_REASON}
        )

    return website_projection, parity_details, expected_difference


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the Pricing V2 preview artifacts.")
    parser.add_argument(
        "--website-dataset",
        type=Path,
        default=WEBSITE_DATASET,
        help="Website data/model-pricing.json input (defaults to the legacy local checkout path).",
    )
    parser.add_argument(
        "--previous-sources",
        default=str(PREVIEW / "sources.json"),
        help="Previous sources registry used for stable-identity reconciliation; use '-' to read JSON from stdin.",
    )
    parser.add_argument(
        "--effective-at",
        default=None,
        help="Optional explicit UTC timestamp at which scheduled lifecycle transitions are evaluated.",
    )
    parser.add_argument(
        "--refresh-source-record",
        action="append",
        default=[],
        metavar="PROVIDER/MODEL",
        help="Refresh source timestamps only for an explicitly reverified canonical record.",
    )
    parser.add_argument("--access-metadata-only", action="store_true", help="Add access facts to the frozen universe without reevaluating pricing/lifecycle contracts.")
    parser.add_argument("--targeted-gpt41-lifecycle", action="store_true", help="Reconcile only the reviewed GPT-4.1 lifecycle against frozen persisted artifacts.")
    parser.add_argument("--targeted-identity-lifecycle", action="store_true", help="Reconcile only the independently reviewed mini lifecycle.")
    parser.add_argument("--model-internal-id", help="Exact approved lifecycle identity; no wildcard or multiple targets")
    targeted_mode = parser.add_mutually_exclusive_group()
    targeted_mode.add_argument("--check", action="store_true")
    targeted_mode.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if args.targeted_identity_lifecycle:
        if not (args.check or args.write) or args.targeted_gpt41_lifecycle or args.access_metadata_only or args.refresh_source_record:
            parser.error("mini lifecycle requires --check/--write and cannot mix modes or refresh evidence")
        targeted_identity_lifecycle(args.model_internal_id, args.write)
        return
    if args.model_internal_id:
        parser.error("--model-internal-id requires --targeted-identity-lifecycle")
    if args.targeted_gpt41_lifecycle:
        if not (args.check or args.write) or args.access_metadata_only or args.refresh_source_record:
            parser.error("targeted lifecycle requires --check or --write and cannot refresh access/sources")
        targeted_gpt41_lifecycle(args.write)
        return
    if args.check or args.write:
        parser.error("--check/--write require a targeted lifecycle mode")
    if args.access_metadata_only:
        update_access_metadata(args.website_dataset.resolve())
        return

    mini_authority = lifecycle_authority.load_authority()

    if args.previous_sources == "-":
        existing_sources = json.load(sys.stdin)
    else:
        previous_sources_path = Path(args.previous_sources).resolve()
        existing_sources = read_json(previous_sources_path) if previous_sources_path.exists() else []

    public_models = read_json(CANONICAL / "models.json")
    website_models = read_json(args.website_dataset.resolve())
    public_by_key = {(item["provider_id"], item["model_id"]): item for item in public_models}
    refresh_source_keys = []
    for value in args.refresh_source_record:
        provider_id, separator, model_id = value.partition("/")
        if not separator or not provider_id or not model_id:
            raise ValueError(f"Invalid --refresh-source-record value: {value}")
        refresh_source_keys.append((provider_id, model_id))
    website_by_key = {(website_provider_id(item), item["id"]): item for item in website_models}
    candidate_keys = sorted(set(public_by_key) | set(website_by_key))

    source_urls: dict[str, dict[str, Any]] = {}
    canonical_tier_source_times: dict[str, dict[str, str | None]] = {}

    def upsert_source(url: str, meta: dict[str, Any]) -> None:
        existing = source_urls.get(url)
        if existing is None:
            source_urls[url] = meta
            return
        for field in ("accessedAt", "checkedAt"):
            values = [value for value in (existing.get(field), meta.get(field)) if value]
            if values:
                existing[field] = max(values)
        values = [value for value in (existing.get("verifiedAt"), meta.get("verifiedAt")) if value]
        if values:
            existing["verifiedAt"] = min(values)
        existing["supports"] = sorted(set(existing.get("supports", [])) | set(meta.get("supports", [])))
        if existing.get("verificationStatus") != "verified":
            existing["verificationStatus"] = meta.get("verificationStatus", existing.get("verificationStatus"))

    for key, item in public_by_key.items():
        for url in public_source_urls(item):
            if (
                item.get("pricing_tiers")
                or item.get("time_pricing")
                or item.get("lifecycle")
            ):
                canonical_tier_source_times[url] = {
                    "accessedAt": item.get("accessed_at"),
                    "verifiedAt": item.get("last_verified_at"),
                }
            upsert_source(url, {
                "providerId": key[0],
                "url": url,
                "sourceType": source_type(url),
                "title": f"{PROVIDER_DISPLAY.get(key[0], key[0])} official source",
                "accessedAt": item.get("accessed_at"),
                "checkedAt": item.get("accessed_at"),
                # Keep record-level provenance without lowering a shared source timestamp.
                "verifiedAt": None if key in PROMOTED_CANONICAL_KEYS else item.get("last_verified_at"),
                "officialProviderDomain": official_domain(key[0], url),
                "supports": (
                    ["pricing", "retirement", "redirect", "billing"]
                    if (item.get("lifecycle") or {}).get("scheduled_transition")
                    else ["pricing", "retirement"] if item.get("lifecycle") else ["pricing"]
                ),
                "verificationStatus": "verified",
            })
    for key, item in website_by_key.items():
        url = item.get("officialPriceUrl")
        if not url:
            continue
        checked_at = item.get("lastVerifiedAt") or item.get("lastUpdated")
        supports = ["pricing"]
        if item.get("redirectTarget") or item.get("billingModelId"):
            supports.extend(["redirect", "billing"])
        if item.get("retirementDate"):
            supports.append("retirement")
        upsert_source(
            url,
            {
                "providerId": key[0],
                "url": url,
                "sourceType": source_type(url),
                "title": f"{PROVIDER_DISPLAY.get(key[0], key[0])} official source",
                "accessedAt": checked_at,
                "checkedAt": checked_at,
                "verifiedAt": item.get("lastVerifiedAt"),
                "officialProviderDomain": official_domain(key[0], url),
                "supports": sorted(set(supports)),
                "verificationStatus": item.get("verificationStatus", "partially_verified"),
            },
        )

    # Canonical tier provenance is authoritative when a URL is shared with older records.
    for url, times in canonical_tier_source_times.items():
        source = source_urls[url]
        for field, value in (
            ("accessedAt", times["accessedAt"]),
            ("checkedAt", times["accessedAt"]),
            ("verifiedAt", times["verifiedAt"]),
        ):
            if value:
                source[field] = max(value, source.get(field) or value)
        source["verificationStatus"] = "verified"

    # A source URL is the stable identity for reconciliation. Regeneration may
    # discover the same URL through a newer model, but that must not silently
    # refresh or reclassify the existing source record. Explicit registry
    # entries below remain authoritative and may intentionally replace it.
    source_urls = reconcile_existing_sources(source_urls, existing_sources)
    source_urls = refresh_verified_record_sources(
        source_urls,
        public_by_key,
        refresh_source_keys,
        reverification_evidence_urls(public_by_key, refresh_source_keys),
    )

    # Release evidence is model metadata. Keep its source identity separate from price records.
    release_titles_by_url: dict[str, set[str]] = {}
    for public in public_models:
        evidence = public.get("release_evidence")
        if evidence is None:
            continue
        url = evidence["url"]
        source = source_urls.get(url)
        if source is None:
            raise ValueError(f"Release source missing from catalog: {url}")
        source["sourceType"] = evidence["source_type"]
        source["officialProviderDomain"] = official_domain(public["provider_id"], url)
        source["supports"] = sorted(set(source["supports"]) | {"models", "release"})
        if url not in {source["url"] for source in existing_sources} and url != public["official_source_url"] and not any(
            url in record.get("source_refs", []) for record in public.get("price_records", [])
        ):
            source["supports"] = [purpose for purpose in source["supports"] if purpose != "pricing"]
        release_titles_by_url.setdefault(url, set()).add(evidence["title"])
    for url, titles in release_titles_by_url.items():
        source_urls[url]["title"] = (
            next(iter(titles)) if len(titles) == 1 else sorted(title.split(" - ", 1)[0] for title in titles)[0]
        )

    for (provider_id, url), meta in PHASE26_EXTRA_SOURCE_URLS.items():
        checked_at = meta.get("checkedAt", "2026-07-07T00:00:00Z")
        source_urls[url] = {
            "providerId": provider_id,
            "url": url,
            "sourceType": meta["sourceType"],
            "title": meta["title"],
            "accessedAt": checked_at,
            "checkedAt": checked_at,
            "verifiedAt": checked_at,
            "officialProviderDomain": official_domain(provider_id, url),
            "supports": meta["supports"],
            "verificationStatus": meta["verificationStatus"],
        }

    access_by_key = {}
    authority_by_key = {}
    canonical_revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    for key in candidate_keys:
        facts, authority = resolve_authoritative_facts(public_by_key.get(key), website_by_key.get(key), key[0])
        access_by_key[key] = facts
        authority_by_key[key] = authority
        register_sources(source_urls, facts, key[0])
    source_by_url = {url: source_id(meta["providerId"], url) for url, meta in source_urls.items()}
    sources = [
        {"sourceId": source_by_url[url], **meta}
        for url, meta in sorted(source_urls.items(), key=lambda item: source_by_url[item[0]])
    ]
    verified_timestamps = [source["verifiedAt"] for source in sources if source.get("verifiedAt") and not set(source["supports"]) <= {"access", "binding"}]
    generated_at = max(verified_timestamps) if verified_timestamps else f"{date.today().isoformat()}T00:00:00Z"
    effective_at_value = parse_utc_timestamp(args.effective_at) if args.effective_at else None
    transition_reference_at = (
        max((generated_at, effective_at_value), key=lambda ts: datetime.fromisoformat(ts.replace("Z", "+00:00")))
        if effective_at_value
        else generated_at
    )

    previous_identity_authority = {row["internalId"]: row.get("accessAuthority") for row in read_json(PREVIEW / "model-identity-registry.json")}
    identities = []
    canonical_keys = []
    for provider_id, model_id in candidate_keys:
        if (provider_id, model_id) in MERGED_DUPLICATES:
            continue
        public = public_by_key.get((provider_id, model_id))
        website = website_by_key.get((provider_id, model_id))
        collapse = IDENTITY_COLLAPSE.get((provider_id, model_id))
        parts = status_parts(provider_id, model_id, public, website, mini_authority=mini_authority)
        identity_type = collapse["identityType"] if collapse else "canonical_model"
        target = collapse["target"] if collapse else None
        if identity_type == "canonical_model":
            canonical_keys.append((provider_id, model_id))
        scheduled_transition = scheduled_lifecycle_transition(provider_id, public)
        effective_transition = transition_is_effective(scheduled_transition, transition_reference_at)
        lifecycle = (public or {}).get("lifecycle")
        identity = {
            "providerId": provider_id,
            "internalId": internal_id(provider_id, model_id),
            "displayName": (public or {}).get("display_name") or (website or {}).get("model") or model_id,
            "canonicalOfficialId": target.split("/", 1)[1] if target else model_id,
            "officialIds": official_ids(provider_id, model_id, public, website),
            "websiteIds": [model_id] if website else [],
            "publicDatasetIds": [model_id] if public else [],
            "identityType": identity_type,
            "lifecycleStatus": parts["lifecycleStatus"],
            "releaseStage": parts["releaseStage"],
            "releasedAt": (public or {}).get("released_at"),
            "releaseSourceRef": (
                source_by_url[public["release_evidence"]["url"]]
                if public and public.get("release_evidence") else None
            ),
            "availability": parts["availability"],
            "routingBehavior": (
                (collapse or {}).get("routingBehavior")
                or ("retired_redirect" if effective_transition else "direct")
            ),
            "routingDetails": (collapse or {}).get("routingDetails", {}),
            "aliasTargetInternalId": target if identity_type in {"alias", "pinned_id"} else None,
            "redirectTargetInternalId": (
                (collapse or {}).get("routingDetails", {}).get("redirectTargetInternalId")
                or (scheduled_transition["redirectTargetInternalId"] if effective_transition else None)
            ),
            "billingModelInternalId": (
                (collapse or {}).get("routingDetails", {}).get("billingModelInternalId")
                or (scheduled_transition["billingModelInternalId"] if effective_transition else None)
            ),
            "replacementInternalId": (
                internal_id(provider_id, lifecycle["replacement_model_id"])
                if lifecycle and lifecycle.get("replacement_model_id")
                else (
                    internal_id(provider_id, website["replacementModelId"])
                    if website and website.get("replacementModelId") and not (provider_id == "xai" and model_id == "grok-3")
                    else None
                )
            ),
            "deprecationDate": (lifecycle or {}).get("deprecation_date"),
            "retirementDate": (
                lifecycle.get("retirement_date")
                if lifecycle
                else (website or {}).get("retirementDate")
            ),
            "verificationStatus": parts["verificationStatus"],
            "sourceRefs": source_refs_for(provider_id, public, website, source_by_url),
        }
        if (public or {}).get("lifecycle_conflict"):
            identity["lifecycleConflict"] = public["lifecycle_conflict"]
            identity["retirementDate"] = None
            identity["replacementInternalId"] = None
        context_window_tokens = projected_context_window_tokens(public)
        if context_window_tokens is not None:
            identity["contextWindowTokens"] = context_window_tokens
        if scheduled_transition is not None:
            identity["scheduledTransition"] = scheduled_transition
        key = (provider_id, model_id)
        identity.update(project_facts(access_by_key[key], source_by_url, authority_by_key[key],
                                      canonical_revision if authority_by_key[key] == "canonical" else (website or {}).get("accessAuthorityRevision")))
        prior_authority = previous_identity_authority.get(identity["internalId"])
        if prior_authority and all(prior_authority.get(k) == identity["accessAuthority"].get(k) for k in ("kind", "factSha256")):
            identity["accessAuthority"] = prior_authority
        identities.append(identity)

    apply_approved_aliases(identities, {s["sourceId"]:s for s in sources}, {internal_id(*key) for key in public_by_key})

    candidate_dispositions = []
    for provider_id, model_id in candidate_keys:
        public = public_by_key.get((provider_id, model_id))
        website = website_by_key.get((provider_id, model_id))
        candidate_internal_id = internal_id(provider_id, model_id)
        collapse = IDENTITY_COLLAPSE.get((provider_id, model_id))
        merged = MERGED_DUPLICATES.get((provider_id, model_id))
        parts = status_parts(provider_id, model_id, public, website, mini_authority=mini_authority)
        disposition = "canonical_identity"
        final_internal_id = candidate_internal_id
        merge_target = None
        alias_target = None
        reason = "Candidate is retained as a canonical model identity."
        verification_status = parts["verificationStatus"]
        if (provider_id, model_id) in REVIEW_REQUIRED_IDS:
            disposition = "unresolved"
            reason = "Identity retained, but current price/lifecycle facts require review before safe default calculation."
            verification_status = "review_required"
        if merged:
            disposition = "merged_duplicate"
            final_internal_id = merged["target"]
            merge_target = merged["target"]
            verification_status = "partially_verified"
            reason = merged["reason"]
        elif collapse and collapse["identityType"] == "alias":
            disposition = "alias"
            final_internal_id = collapse["target"]
            alias_target = collapse["target"]
            reason = collapse["routingDetails"]["semantics"]
        elif collapse and collapse["identityType"] == "historical_reference":
            disposition = "historical_reference"
            final_internal_id = candidate_internal_id
            reason = collapse["routingDetails"]["semantics"]
        candidate_dispositions.append(
            {
                "candidateId": candidate_internal_id,
                "sourceSide": source_side(public, website),
                "provider": provider_id,
                "finalInternalId": final_internal_id,
                "disposition": disposition,
                "mergeTarget": merge_target,
                "aliasTarget": alias_target,
                "reason": reason,
                "verificationStatus": verification_status,
            }
        )

    prices: list[dict[str, Any]] = []
    price_by_model: dict[str, list[dict[str, Any]]] = defaultdict(list)

    def add_price(model_internal_id: str, record: dict[str, Any]) -> None:
        # The local compatibility ID has no approved API identity binding.
        if model_internal_id == "openai/chatgpt-chat-latest":
            record["calculationDefault"] = False
        prices.append(record)
        price_by_model[model_internal_id].append(record)

    for provider_id, model_id in canonical_keys:
        public = public_by_key.get((provider_id, model_id))
        website = website_by_key.get((provider_id, model_id))
        verification = status_parts(provider_id, model_id, public, website, mini_authority=mini_authority)["verificationStatus"]
        model_internal_id = internal_id(provider_id, model_id)

        if public:
            pricing = public["pricing"]
            declarative_prices = build_declarative_price_records(
                model_internal_id,
                public,
                website,
                source_by_url,
            )
            if declarative_prices:
                for declarative_price in declarative_prices:
                    add_price(model_internal_id, declarative_price)
                continue
            pricing_components = public.get("pricing_components", [])
            if pricing_components:
                for component in pricing_components:
                    pricing_id = (
                        f"price:{model_internal_id}:{component['processing_mode']}:short:"
                        f"{component['pricing_status']}:{component['id']}"
                    )
                    add_price(
                        model_internal_id,
                        {
                            "pricingId": pricing_id,
                            "modelInternalId": model_internal_id,
                            "processingMode": component["processing_mode"],
                            "pricingStatus": component["pricing_status"],
                            "contextClass": "short",
                            "regionPolicy": "global",
                            "promptTokenThreshold": None,
                            "effectiveFrom": component["effective_from"],
                            "effectiveUntil": component["effective_until"],
                            "currency": component["currency"],
                            "charges": [
                                {
                                    "chargeId": (
                                        f"{pricing_id}:{component['component']}:"
                                        f"{component['modality']}:{component['unit']}"
                                    ),
                                    "component": component["component"],
                                    "modality": component["modality"],
                                    "unit": component["unit"],
                                    "amount": decimal_string(component["amount"]),
                                }
                            ],
                            **(
                                {"configuration": dict(sorted(component["configuration"].items()))}
                                if component.get("configuration")
                                else {}
                            ),
                            "sourceRefs": source_refs_for(provider_id, public, website, source_by_url),
                            "billingNote": public.get("notes", ""),
                            "verificationStatus": verification,
                            # Component-only models have no per-record timestamps; the model-level
                            # re-verification covers every component, current or historical.
                            "checkedAt": public["accessed_at"],
                            "verifiedAt": public["last_verified_at"],
                            "calculationDefault": component["calculation_default"],
                            "sourceDatasetIds": {
                                "publicDatasetIds": [public["model_id"]],
                                "websiteIds": [website["id"]] if website else [],
                            },
                        },
                    )
                continue
            pricing_periods = public.get("pricing_periods", [])
            if pricing_periods:
                defaults = [period for period in pricing_periods if period["calculation_default"]]
                if len(defaults) != 1 or defaults[0]["pricing"] != pricing:
                    raise ValueError(f"{model_internal_id} pricing_periods require one V1-compatible default")
                for period in pricing_periods:
                    period_pricing = period["pricing"]
                    period_status = period["pricing_status"]
                    period_id = period["id"]
                    standard_id = f"price:{model_internal_id}:standard:short:{period_status}:{period_id}"
                    standard_record = {
                        "pricingId": standard_id,
                        "modelInternalId": model_internal_id,
                        "processingMode": "standard",
                        "pricingStatus": period_status,
                        "contextClass": "short",
                        "regionPolicy": "global",
                        "promptTokenThreshold": None,
                        "effectiveFrom": period["effective_from"],
                        "effectiveUntil": period["effective_until"],
                        "currency": period_pricing["currency"],
                        "charges": make_charges(
                            standard_id,
                            period_pricing,
                            "public",
                            public.get("input_modality", "text"),
                            public.get("output_modality", "text"),
                        ),
                        "sourceRefs": source_refs_for(provider_id, public, website, source_by_url),
                        "billingNote": public.get("notes", ""),
                        "verificationStatus": verification,
                        "calculationDefault": period["calculation_default"],
                        "sourceDatasetIds": {
                            "publicDatasetIds": [public["model_id"]],
                            "websiteIds": [website["id"]] if website else [],
                        },
                    }
                    add_price(model_internal_id, standard_record)
                    if (
                        period_pricing.get("batch_input") is not None
                        or period_pricing.get("batch_cached_input") is not None
                        or period_pricing.get("batch_output") is not None
                    ):
                        batch_id = f"price:{model_internal_id}:batch:short:{period_status}:{period_id}"
                        add_price(
                            model_internal_id,
                            {
                                **standard_record,
                                "pricingId": batch_id,
                                "processingMode": "batch",
                                "charges": make_charges(
                                    batch_id,
                                    {
                                        "input": period_pricing.get("batch_input"),
                                        "output": period_pricing.get("batch_output"),
                                        "cached_input": period_pricing.get("batch_cached_input"),
                                        "cache_write": None,
                                    },
                                    "public",
                                ),
                                "billingNote": f"Batch projection for {model_internal_id} during {period_id}.",
                                "calculationDefault": False,
                            },
                        )
                continue
            pricing_tiers = public.get("pricing_tiers", [])
            if pricing_tiers:
                default_tier_record = None
                tier_source_refs = source_refs_for(provider_id, public, None, source_by_url)
                for tier in pricing_tiers:
                    tier_record = build_tier_price_record(
                        model_internal_id,
                        tier,
                        effective_from=public.get("effective_from"),
                        # Canonical tier records must not inherit legacy website pricing provenance.
                        source_refs=tier_source_refs,
                        billing_note=public.get("notes", ""),
                        verification=verification,
                        source_dataset_ids={
                            "publicDatasetIds": [public["model_id"]],
                            "websiteIds": [],
                        },
                    )
                    add_price(model_internal_id, tier_record)
                    if tier_record["calculationDefault"]:
                        if default_tier_record is not None:
                            raise ValueError(f"multiple calculation-default tiers for {model_internal_id}")
                        default_tier_record = tier_record
                if default_tier_record is None:
                    raise ValueError(f"missing calculation-default tier for {model_internal_id}")
                if pricing.get("batch_input") is not None or pricing.get("batch_output") is not None:
                    batch_id = f"price:{model_internal_id}:batch:short:current"
                    batch_record = {
                        **default_tier_record,
                        "pricingId": batch_id,
                        "processingMode": "batch",
                        "pricingStatus": "current",
                        "contextClass": "short",
                        "promptTokenThreshold": None,
                        "charges": make_charges(
                            batch_id,
                            {
                                "input": pricing.get("batch_input"),
                                "output": pricing.get("batch_output"),
                                "cached_input": None,
                                "cache_write": None,
                            },
                            "public",
                        ),
                        "billingNote": f"Batch projection derived from explicit Public V1 batch fields for {model_internal_id}.",
                        "calculationDefault": False,
                    }
                    batch_record.pop("tierSelection", None)
                    add_price(model_internal_id, batch_record)
                continue
            time_pricing = public.get("time_pricing")
            if time_pricing:
                schedule_source_ref = source_by_url[time_pricing["schedule_source_url"]]
                calculation_default_count = 0
                historical_v4_flash = (provider_id, model_id) == ("deepseek", "deepseek-v4-flash")
                if historical_v4_flash:
                    transition = (public.get("lifecycle") or {}).get("scheduled_transition") or {}
                    target = public_by_key.get(("deepseek", "deepseek-flash")) or {}
                    if (
                        transition.get("billing_model_id") != "deepseek-flash"
                        or transition.get("effective_from") != "2026-09-10"
                        or (target.get("time_pricing") or {}).get("rate_effective_from") != DEEPSEEK_V4_FLASH_RETIREMENT_AT
                    ):
                        raise ValueError("DeepSeek V4 Flash historical cutoff must match the official billing transition")
                for period in time_pricing["periods"]:
                    period_id = period["id"]
                    pricing_id = f"price:{model_internal_id}:standard:short:current:{period_id}"
                    native_default = all(
                        period["pricing"][field] == pricing[field]
                        for field in ("input", "cached_input", "output")
                    )
                    calculation_default = native_default and not historical_v4_flash
                    calculation_default_count += int(native_default)
                    add_price(
                        model_internal_id,
                        {
                            "pricingId": pricing_id,
                            "modelInternalId": model_internal_id,
                            "processingMode": "standard",
                            "pricingStatus": "historical" if historical_v4_flash else "current",
                            "contextClass": "short",
                            "regionPolicy": "global",
                            "promptTokenThreshold": None,
                            "temporalCondition": {
                                "periodId": period_id,
                                "timezone": time_pricing["timezone"],
                                "rateEffectiveFrom": time_pricing["rate_effective_from"],
                                "scheduleEffectiveFrom": time_pricing["schedule_effective_from"],
                                "selectionBasis": time_pricing["selection_basis"],
                                "recurrence": time_pricing["recurrence"],
                                "activeWeekdays": period["active_weekdays"],
                                "timeWindows": period["time_windows"],
                                "allOtherTimes": period["all_other_times"],
                                "defaultPeriodId": time_pricing["default_period_id"],
                                "scheduleSourceRefs": [schedule_source_ref],
                            },
                            "effectiveFrom": time_pricing["rate_effective_from"],
                            "effectiveUntil": DEEPSEEK_V4_FLASH_RETIREMENT_AT if historical_v4_flash else None,
                            "currency": period["pricing"]["currency"],
                            "charges": make_charges(pricing_id, period["pricing"], "public"),
                            "sourceRefs": source_refs_for(provider_id, public, None, source_by_url),
                            "billingNote": public.get("notes", ""),
                            "verificationStatus": verification,
                            "calculationDefault": calculation_default,
                            "sourceDatasetIds": {
                                "publicDatasetIds": [public["model_id"]],
                                "websiteIds": [website["id"]] if website else [],
                            },
                            # The schedule and both period rates are verified together on the official
                            # pricing page; only active models carry that record-level evidence, so retired
                            # identities billed through a successor stay unverified.
                            **({
                                "checkedAt": time_pricing["schedule_accessed_at"],
                                "verifiedAt": time_pricing["schedule_verified_at"],
                            } if verification == "verified" and public.get("status") == "active" and not historical_v4_flash else {}),
                        },
                    )
                if calculation_default_count != 1:
                    raise ValueError(f"{model_internal_id} temporal pricing requires one V1-compatible default")
                continue
            pricing_id = f"price:{model_internal_id}:standard:short:current"
            excluded_from_default = model_internal_id in PHASE26_EXCLUDED_DEFAULT_MODELS
            record = {
                "pricingId": pricing_id,
                "modelInternalId": model_internal_id,
                "processingMode": "standard",
                "contextClass": "short",
                "regionPolicy": "global",
                "promptTokenThreshold": None,
                "effectiveFrom": public.get("effective_from"),
                "effectiveUntil": None,
                "currency": "USD",
                "charges": make_charges(
                    pricing_id,
                    pricing,
                    "public",
                    public.get("input_modality", "text"),
                    public.get("output_modality", "text"),
                ),
                "sourceRefs": source_refs_for(provider_id, public, website, source_by_url),
                "billingNote": public.get("notes", ""),
                "verificationStatus": "review_required" if (provider_id, model_id) in REVIEW_REQUIRED_IDS else verification,
                "calculationDefault": (provider_id, model_id) not in REVIEW_REQUIRED_IDS and not excluded_from_default,
                "sourceDatasetIds": {
                    "publicDatasetIds": [public["model_id"]],
                    "websiteIds": [website["id"]] if website else [],
                },
            }
            if provider_id == "openai" and public.get("model_family") == "GPT-5.6":
                # Staged migration fallback. New canonical contracts take the generic
                # price_records branch above and never reach this family-specific path.
                for (processing_mode, context_class), amounts in legacy_openai_gpt56_tiers(pricing).items():
                    tier_id = f"price:{model_internal_id}:{processing_mode}:{context_class}:current"
                    tier_selection = (
                        legacy_openai_gpt56_tier_selection(context_class)
                        if model_id in LEGACY_OPENAI_GPT56_CONTEXT_PRICING_MODEL_IDS
                        else {}
                    )
                    add_price(
                        model_internal_id,
                        {
                            **record,
                            "pricingId": tier_id,
                            "processingMode": processing_mode,
                            "contextClass": context_class,
                            **tier_selection,
                            "charges": make_charges(
                                tier_id,
                                {**amounts, "cache_write_component": "cache_write"},
                                "public",
                            ),
                            "billingNote": (
                                "OpenAI official pricing page lists this GPT-5.6 tier and context class per 1M tokens."
                            ),
                            "calculationDefault": processing_mode == "standard" and context_class == "short",
                        },
                    )
                continue
            add_price(model_internal_id, record)
            if pricing.get("batch_input") is not None or pricing.get("batch_output") is not None:
                batch_id = f"price:{model_internal_id}:batch:short:current"
                add_price(
                    model_internal_id,
                    {
                        **record,
                        "pricingId": batch_id,
                        "processingMode": "batch",
                        "charges": make_charges(
                            batch_id,
                            {
                                "input": pricing.get("batch_input"),
                                "output": pricing.get("batch_output"),
                                "cached_input": None,
                                "cache_write": None,
                            },
                            "public",
                        ),
                        "billingNote": f"Batch projection derived from explicit Public V1 batch fields for {model_internal_id}.",
                        "calculationDefault": False,
                    },
                )
        elif website:
            verification = "review_required" if (provider_id, model_id) in REVIEW_REQUIRED_IDS else website.get("verificationStatus", "partially_verified")
            website_tier_records = build_website_tier_price_records(
                model_internal_id,
                website,
                source_refs=source_refs_for(provider_id, None, website, source_by_url),
                verification=verification,
            )
            if website_tier_records:
                for tier_record in website_tier_records:
                    add_price(model_internal_id, tier_record)
                continue
            pricing_id = f"price:{model_internal_id}:standard:short:website-preview"
            if pricing_id in PHASE26_OFFICIAL_COMPLETION:
                verification = "verified"
            excluded_from_default = model_internal_id in PHASE26_EXCLUDED_DEFAULT_MODELS
            prompt_threshold = 200000 if model_internal_id == "google-gemini/gemini-3.1-pro-preview" else None
            record = {
                "pricingId": pricing_id,
                "modelInternalId": model_internal_id,
                "processingMode": "standard",
                "contextClass": "short",
                "regionPolicy": "global",
                "promptTokenThreshold": prompt_threshold,
                "effectiveFrom": website.get("lastUpdated"),
                "effectiveUntil": None,
                "currency": "USD",
                "charges": make_charges(pricing_id, website, "website"),
                "sourceRefs": source_refs_for(provider_id, None, website, source_by_url),
                "billingNote": website.get("priceNote", ""),
                "verificationStatus": verification,
                "calculationDefault": verification not in {"review_required", "unconfirmed_price"} and not excluded_from_default,
                "sourceDatasetIds": {"publicDatasetIds": [], "websiteIds": [website["id"]]},
            }
            if model_internal_id == "google-gemini/gemini-3.1-pro-preview":
                # Official page: "prompts <= 200k tokens" vs "prompts > 200k tokens"; the whole request moves to the long rate.
                record.update(gemini31_pro_tier_selection("short"))
            add_price(model_internal_id, record)
            if model_internal_id == "google-gemini/gemini-3.1-pro-preview":
                long_id = f"price:{model_internal_id}:standard:long:website-preview"
                add_price(
                    model_internal_id,
                    {
                        **record,
                        **gemini31_pro_tier_selection("long"),
                        "pricingId": long_id,
                        "contextClass": "long",
                        "charges": make_charges(
                            long_id,
                            {"input": "4", "cached_input": "0.4", "output": "18"},
                            "public",
                        ),
                        "billingNote": "Structured Gemini 3.1 Pro Preview standard pricing for prompts > 200k tokens.",
                        "calculationDefault": False,
                    },
                )

    models = []
    for provider_id, model_id in sorted(canonical_keys):
        public = public_by_key.get((provider_id, model_id))
        website = website_by_key.get((provider_id, model_id))
        parts = status_parts(provider_id, model_id, public, website, mini_authority=mini_authority)
        model_internal_id = internal_id(provider_id, model_id)
        default_price = next(
            (
                item
                for item in price_by_model.get(model_internal_id, [])
                if item["processingMode"] == "standard" and item["calculationDefault"]
            ),
            None,
        )
        model_record = {
                "providerId": provider_id,
                "internalId": model_internal_id,
                "displayName": (website or {}).get("model") or (public or {}).get("display_name") or model_id,
                "canonicalOfficialId": model_id,
                "officialIds": official_ids(provider_id, model_id, public, website),
                "lifecycleStatus": parts["lifecycleStatus"],
                "releaseStage": parts["releaseStage"],
                "releasedAt": (public or {}).get("released_at"),
                "releaseSourceRef": (
                    source_by_url[public["release_evidence"]["url"]]
                    if public and public.get("release_evidence") else None
                ),
                "availability": parts["availability"],
                "routingBehavior": "direct",
                "defaultPriceRecordId": default_price["pricingId"] if default_price else None,
                "verificationStatus": parts["verificationStatus"],
                "sourceRefs": source_refs_for(provider_id, public, website, source_by_url),
            }
        context_window_tokens = projected_context_window_tokens(public)
        if context_window_tokens is not None:
            model_record["contextWindowTokens"] = context_window_tokens
        if public and public.get("conditional_usage_allowances"):
            model_record["conditionalUsageAllowances"] = normalize_conditional_usage_allowances(
                public["conditional_usage_allowances"],
                source_by_url,
            )
        if public and public.get("model_selection"):
            selection = public["model_selection"]
            model_record["modelSelection"] = {
                "defaultWhenModelOmitted": selection["default_when_model_omitted"],
                "explicitModelIdSupported": selection["explicit_model_id_supported"],
                "sourceRefs": sorted(source_by_url[url] for url in selection["source_refs"]),
                "checkedAt": selection["checked_at"],
                "verifiedAt": selection["verified_at"],
            }
        if public and public.get("cache_eligibility"):
            eligibility = public["cache_eligibility"]
            model_record["cacheEligibility"] = {
                "minimumCacheablePrefixTokens": eligibility["minimum_cacheable_prefix_tokens"],
                "sourceRefs": sorted(source_by_url[url] for url in eligibility["source_refs"]),
                "verificationStatus": eligibility["verification_status"],
                "checkedAt": eligibility["checked_at"],
                "verifiedAt": eligibility["verified_at"],
            }
        if public and public.get("cache_lifetime_modes"):
            model_record["cacheLifetimeModes"] = [
                {
                    "activationBehavior": mode["activation_behavior"],
                    "cacheWriteComponent": mode["cache_write_component"],
                    "isDefault": mode["is_default"],
                    "minimumLifetimeSeconds": mode["minimum_lifetime_seconds"],
                    "renewalBehavior": mode["renewal_behavior"],
                    "userSelectable": mode["user_selectable"],
                    "sourceRefs": sorted(source_by_url[url] for url in mode["source_refs"]),
                    "verificationStatus": mode["verification_status"],
                    "checkedAt": mode["checked_at"],
                    "verifiedAt": mode["verified_at"],
                }
                for mode in public["cache_lifetime_modes"]
            ]
        key = (provider_id, model_id)
        model_record.update(project_facts(access_by_key[key], source_by_url, authority_by_key[key],
                                          canonical_revision if authority_by_key[key] == "canonical" else (website or {}).get("accessAuthorityRevision")))
        prior_authority = previous_identity_authority.get(model_record["internalId"])
        if prior_authority and all(prior_authority.get(k) == model_record["accessAuthority"].get(k) for k in ("kind", "factSha256")):
            model_record["accessAuthority"] = prior_authority
        models.append(model_record)

    exact_parity: list[str] = []
    expected_difference: list[dict[str, str]] = []
    unresolved_difference: list[dict[str, str]] = []
    parity_details: list[dict[str, Any]] = []
    model_by_id = {item["internalId"]: item for item in models}
    price_by_id = {item["pricingId"]: item for item in prices}

    def default_price_for_candidate(provider_id: str, model_id: str) -> dict[str, Any] | None:
        collapse = IDENTITY_COLLAPSE.get((provider_id, model_id))
        model_internal_id = collapse["target"] if collapse else internal_id(provider_id, model_id)
        model = model_by_id.get(model_internal_id)
        if not model or not model["defaultPriceRecordId"]:
            return None
        return price_by_id[model["defaultPriceRecordId"]]

    website_projection = []
    for website in website_models:
        provider_id = website_provider_id(website)
        model_id = website["id"]
        candidate_id = internal_id(provider_id, model_id)
        price = default_price_for_candidate(provider_id, model_id)
        values = price_lookup(price) if price else {"input": None, "cached_input": None, "output": None}
        projected = {
            "id": model_id,
            "provider": website["provider"],
            "model": website["model"],
            "inputPrice": number_or_none(values["input"]),
            "cachedInputPrice": number_or_none(values["cached_input"]),
            "outputPrice": number_or_none(values["output"]),
            "status": website["status"],
            "verificationStatus": "review_required" if not price else price["verificationStatus"],
            "defaultPriceRecordId": price["pricingId"] if price else None,
            "defaultPriceSelectionRule": ["current_effective", "verified", "standard", "text", "default_context_class"],
        }
        website_projection.append(projected)
        old_values = {
            "inputPrice": website.get("inputPrice"),
            "cachedInputPrice": website.get("cachedInputPrice"),
            "outputPrice": website.get("outputPrice"),
        }
        new_values = {
            "inputPrice": projected["inputPrice"],
            "cachedInputPrice": projected["cachedInputPrice"],
            "outputPrice": projected["outputPrice"],
        }
        comparable = (
            new_values["inputPrice"] == old_values["inputPrice"]
            and new_values["cachedInputPrice"] == old_values["cachedInputPrice"]
            and new_values["outputPrice"] == old_values["outputPrice"]
        )
        if comparable:
            exact_parity.append(candidate_id)
            classification = "exact_parity"
            reason = "Website values match the selected V2 default calculation price."
        elif not price or projected["verificationStatus"] in {"review_required", "unconfirmed_price"}:
            reason = "no safe default calculation price"
            unresolved_difference.append({"internalId": candidate_id, "reason": reason})
            classification = "unresolved_difference"
        else:
            reason = "canonical V2 projection has richer condition/source metadata"
            expected_difference.append({"internalId": candidate_id, "reason": reason})
            classification = "expected_difference"
        parity_details.append(
            {
                "modelId": model_id,
                "internalId": candidate_id,
                "oldWebsiteValue": old_values,
                "v2PreviewValue": new_values,
                "classification": classification,
                "reason": reason,
            }
        )

    # The Website dataset intentionally retains a legacy-compatible row shape.
    # Do not let a repeat preview generation downgrade richer compatibility rows
    # that a later V2 projection pass already materialized (for example GPT-6
    # Astra's multi-record pricing contract).
    existing_compatibility_path = GENERATED / "model-pricing.website-preview.json"
    if existing_compatibility_path.exists():
        canonical_internal_ids = {row["internalId"] for row in models}
        reconcile_preserved_compatibility_rows(
            website_projection,
            parity_details,
            expected_difference,
            read_json(existing_compatibility_path),
            canonical_internal_ids,
        )

    # Canonical lifecycle overrides stale Website editorial status in both newly
    # built and preserved compatibility rows. Prices and other editorial facts stay intact.
    for row in website_projection:
        canonical = public_by_key.get((website_provider_id(row), row["id"]))
        if canonical and canonical.get("status") == "deprecated":
            row["status"] = "deprecated"

    existing_models_path = PREVIEW / "models.json"
    if existing_models_path.exists():
        existing_models_by_id = {
            item["internalId"]: item for item in read_json(existing_models_path)
        }
        for model in models:
            existing_model = existing_models_by_id.get(model["internalId"], {})
            for field in ("cacheEligibility", "cacheLifetimeModes"):
                if field in existing_model:
                    model[field] = existing_model[field]

    sql_seed = render_sql_seed(sources, models, prices)

    identity_type_counts = defaultdict(int)
    disposition_counts = defaultdict(int)
    unresolved = []
    for identity in identities:
        identity_type_counts[identity["identityType"]] += 1
        if identity["verificationStatus"] in {"review_required", "unconfirmed_price"}:
            unresolved.append(identity["internalId"])
    for disposition in candidate_dispositions:
        disposition_counts[disposition["disposition"]] += 1

    report = {
        "generatedAt": generated_at,
        "candidateUnionCount": len(candidate_keys),
        "normalizedCanonicalIdentityCount": len(canonical_keys),
        "aliasCount": identity_type_counts["alias"],
        "duplicateIdentityCount": len(candidate_keys) - len(canonical_keys),
        "statisticsSource": {
            "candidateUnionCount": "len(candidate-disposition-map.json)",
            "normalizedCanonicalIdentityCount": "len(models.json)",
            "aliasCount": "count(model-identity-registry.json where identityType == 'alias')",
            "duplicateIdentityCount": "candidateUnionCount - normalizedCanonicalIdentityCount; includes alias, historical_reference, and merged_duplicate candidate dispositions, so it is not mutually exclusive with aliasCount.",
            "unresolvedIdentityCount": "count(candidate-disposition-map.json where disposition == 'unresolved'); unresolved identities remain normalized canonical identities.",
        },
        "candidateDispositionCounts": dict(sorted(disposition_counts.items())),
        "websiteOnlyCount": len(set(website_by_key) - set(public_by_key)),
        "publicOnlyCount": len(set(public_by_key) - set(website_by_key)),
        "commonCount": len(set(public_by_key) & set(website_by_key)),
        "pricingConflicts": unresolved_difference,
        "lifecycleConflicts": [
            {"internalId": "xai/grok-3", "resolution": "retired identity retained; redirects to xai/grok-4.3 current billing"}
        ],
        "sourceConflicts": [],
        "verificationConflicts": [
            {"internalId": item, "resolution": "review_required; no safe default calculation price"}
            for item in sorted(unresolved)
        ],
        "unresolvedIdentities": sorted(unresolved),
        "specialCases": {
            "grok-3": "Retained as historical_reference for the retired slug, marked retired, redirectTargetInternalId and billingModelInternalId point to xai/grok-4.3, replacementInternalId remains null because redirect is not treated as replacement evidence.",
            "gpt-4.1_family": "gpt-4.1, gpt-4.1-mini, and gpt-4.1-nano are review_required; prices are retained where present but not selected as safe defaults.",
            "claude-sonnet-5_pricing_policy": "Claude Sonnet 5 uses one permanent standard PriceRecord; the canceled 2026-09-01 increase is retained only in historical evidence.",
            "deepseek_aliases": "deepseek-chat and deepseek-reasoner are alias identities targeting deepseek-v4-flash with mode-specific routing notes.",
            "gemini-2.5_cached_pricing": "Public V1 cached_input values are preserved; Website projection differences are classified instead of silently overwriting Website data.",
        },
        "websiteCompatibilityPreviewParity": {
            "exact_parity": sorted(exact_parity),
            "expected_difference": expected_difference,
            "unresolved_difference": unresolved_difference,
            "details": parity_details,
        },
        "counts": {
            "modelRecordCount": len(models),
            "priceRecordCount": len(prices),
            "chargeRecordCount": sum(len(item["charges"]) for item in prices),
            "sourceRecordCount": len(sources),
        },
    }
    phase2_evidence_matrix = build_phase2_evidence_matrix(prices, sources)
    phase2_conflict_report = build_phase2_conflict_report(report, identities, phase2_evidence_matrix)
    phase2_cutover_readiness = build_phase2_cutover_readiness(
        report, phase2_conflict_report, phase2_evidence_matrix
    )
    (
        phase25_evidence_completion,
        phase25_default_safe_report,
        phase25_website_blockers,
        phase25_cutover_readiness,
    ) = build_phase25_artifacts(
        prices,
        models,
        identities,
        sources,
        phase2_evidence_matrix,
        report,
        website_models,
        website_projection,
    )
    (
        phase26_p0_resolution,
        phase26_default_safe_closure,
        phase26_cutover_readiness,
    ) = build_phase26_artifacts(
        models,
        prices,
        sources,
        phase25_evidence_completion,
        phase25_default_safe_report,
        phase25_website_blockers,
    )
    (
        phase3_website_consumer_map,
        phase3_data_ownership_map,
        phase3_website_projection_contract,
        phase3_integration_mapping,
        phase3_integration_plan,
        phase3_rollback_plan,
        phase3_testing_plan,
        phase3_readiness,
    ) = build_phase3_artifacts(
        phase25_website_blockers,
        phase26_p0_resolution,
        phase26_default_safe_closure,
        phase26_cutover_readiness,
    )
    (
        phase35_approval_report,
        phase35_implementation_scope,
        phase35_risk_register,
        phase35_readiness,
    ) = build_phase35_artifacts(
        phase3_website_consumer_map,
        phase3_website_projection_contract,
        phase3_integration_mapping,
        phase3_integration_plan,
        phase3_rollback_plan,
        phase3_testing_plan,
        phase26_default_safe_closure,
    )

    write_json(PREVIEW / "model-identity-registry.json", identities)
    write_json(PREVIEW / "candidate-disposition-map.json", candidate_dispositions)
    write_json(PREVIEW / "models.json", models)
    write_json(PREVIEW / "prices.json", prices)
    write_json(PREVIEW / "sources.json", sources)
    write_json(
        PREVIEW / "schema-version.json",
        {
            "schemaName": "AICostBudget Pricing V2 Preview",
            "schemaVersion": "2.0.0-preview.1",
            "schemaPath": "schema/pricing-v2-preview.schema.json",
            "productionStatus": "preview_only",
            "publicV1Compatibility": "no_public_v1_outputs_are_overwritten",
            "previewFiles": [
                "candidate-disposition-map.json",
                "model-identity-registry.json",
                "models.json",
                "prices.json",
                "sources.json",
                "convergence-report.json",
                "phase2-conflict-resolution-report.json",
                "phase2-evidence-matrix.json",
                "phase2-cutover-readiness.json",
                "phase2-5-evidence-completion.json",
                "phase2-5-default-safe-report.json",
                "phase2-5-website-integration-blockers.json",
                "phase2-5-cutover-readiness.json",
                "phase2-6-p0-resolution.json",
                "phase2-6-default-safe-closure.json",
                "phase2-6-cutover-readiness.json",
                "phase3-website-consumer-map.json",
                "phase3-data-ownership-map.json",
                "phase3-website-projection-contract.json",
                "phase3-integration-mapping.json",
                "phase3-integration-plan.json",
                "phase3-rollback-plan.json",
                "phase3-testing-plan.json",
                "phase3-readiness.json",
                "phase3-5-approval-report.json",
                "phase3-5-implementation-scope.json",
                "phase3-5-risk-register.json",
                "phase3-5-readiness.json",
                "generated/model-pricing.website-preview.json",
                "generated/seed-pricing.preview.sql",
            ],
        },
    )
    write_json(PREVIEW / "convergence-report.json", report)
    write_json(PREVIEW / "phase2-evidence-matrix.json", phase2_evidence_matrix)
    write_json(PREVIEW / "phase2-conflict-resolution-report.json", phase2_conflict_report)
    write_json(PREVIEW / "phase2-cutover-readiness.json", phase2_cutover_readiness)
    write_json(PREVIEW / "phase2-5-evidence-completion.json", phase25_evidence_completion)
    write_json(PREVIEW / "phase2-5-default-safe-report.json", phase25_default_safe_report)
    write_json(PREVIEW / "phase2-5-website-integration-blockers.json", phase25_website_blockers)
    write_json(PREVIEW / "phase2-5-cutover-readiness.json", phase25_cutover_readiness)
    write_json(PREVIEW / "phase2-6-p0-resolution.json", phase26_p0_resolution)
    write_json(PREVIEW / "phase2-6-default-safe-closure.json", phase26_default_safe_closure)
    write_json(PREVIEW / "phase2-6-cutover-readiness.json", phase26_cutover_readiness)
    write_json(PREVIEW / "phase3-website-consumer-map.json", phase3_website_consumer_map)
    write_json(PREVIEW / "phase3-data-ownership-map.json", phase3_data_ownership_map)
    write_json(PREVIEW / "phase3-website-projection-contract.json", phase3_website_projection_contract)
    write_json(PREVIEW / "phase3-integration-mapping.json", phase3_integration_mapping)
    write_json(PREVIEW / "phase3-integration-plan.json", phase3_integration_plan)
    write_json(PREVIEW / "phase3-rollback-plan.json", phase3_rollback_plan)
    write_json(PREVIEW / "phase3-testing-plan.json", phase3_testing_plan)
    write_json(PREVIEW / "phase3-readiness.json", phase3_readiness)
    write_json(PREVIEW / "phase3-5-approval-report.json", phase35_approval_report)
    write_json(PREVIEW / "phase3-5-implementation-scope.json", phase35_implementation_scope)
    write_json(PREVIEW / "phase3-5-risk-register.json", phase35_risk_register)
    write_json(PREVIEW / "phase3-5-readiness.json", phase35_readiness)
    write_json(GENERATED / "model-pricing.website-preview.json", website_projection)
    (GENERATED / "seed-pricing.preview.sql").parent.mkdir(parents=True, exist_ok=True)
    write_text_with_retry(GENERATED / "seed-pricing.preview.sql", sql_seed)

    print(f"generated pricing v2 preview: {PREVIEW}")


if __name__ == "__main__":
    main()
