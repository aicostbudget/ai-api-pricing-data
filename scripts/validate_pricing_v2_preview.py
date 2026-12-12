from __future__ import annotations

import json
try:
    from lifecycle_authority import load_authority
except ModuleNotFoundError:
    from scripts.lifecycle_authority import load_authority
try:
    from access_metadata import canonical_facts, validate_facts, resolve_authoritative_facts, register_sources, project_facts, resolve_projection_metadata, validate_projected_metadata
except ModuleNotFoundError:
    from scripts.access_metadata import canonical_facts, validate_facts, resolve_authoritative_facts, register_sources, project_facts, resolve_projection_metadata, validate_projected_metadata

import re
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    from pricing_contract import PricingContractError, validate_normalized_region_contract
except ModuleNotFoundError:
    from scripts.pricing_contract import PricingContractError, validate_normalized_region_contract

try:
    from lib import ROOT
except ModuleNotFoundError:
    from scripts.lib import ROOT

PREVIEW = ROOT / "data" / "pricing-v2-preview"

IDENTITY_TYPES = {"canonical_model", "alias", "snapshot", "pinned_id", "historical_reference"}
DISPOSITIONS = {"canonical_identity", "alias", "pinned_id", "snapshot", "historical_reference", "merged_duplicate", "unresolved"}
LIFECYCLE_STATUSES = {"active", "deprecated", "retired", "unknown"}
RELEASE_STAGES = {"stable", "preview", "legacy", "specialized", "unknown"}
VERIFICATION_STATUSES = {"verified", "partially_verified", "unconfirmed_price", "stale", "review_required"}
OFFICIAL_ID_TYPES = {"canonical", "alias", "snapshot", "pinned", "legacy", "historical_reference"}
PROCESSING_MODES = {"standard", "batch", "flex", "priority", "fast", "ultrafast"}
CONTEXT_CLASSES = {"short", "long"}
BUSINESS_CRITICALITIES = {
    "production_default_candidate",
    "production_secondary",
    "non_default_tier",
    "future_effective",
    "historical",
    "retired_redirect",
    "review_only",
}
PRIORITY_CLASSES = {"P0", "P1", "P2", "P3", "not_partial"}
INTEGRATION_ACTIONS = {
    "safe_to_integrate",
    "integrate_with_warning",
    "exclude_from_default",
    "keep_existing_temporarily",
    "blocked",
}
READINESS_STATES = {"ready", "conditional", "blocked"}
PHASE26_FINAL_ACTIONS = {
    "verified_default_safe",
    "verified_non_default",
    "exclude_from_default",
    "review_required",
    "remove_candidate_as_invalid_identity",
}
CHARGE_COMPONENTS = {
    "input",
    "cached_input",
    "cache_write",
    "cache_write_5m",
    "cache_write_1h",
    "cache_write_12h",
    "cache_read",
    "output",
    "storage",
    "request",
    "tool_call",
    "grounding",
    "document_page",
    "session_duration",
}
MODALITIES = {"text", "image", "audio", "video", "document"}
UNITS = {"per_1m_tokens", "per_1m_characters", "per_1m_tokens_per_hour", "per_1k_calls", "per_1000_pages", "per_minute", "per_hour", "per_image", "per_second", "per_request", "per_text_input"}
DECIMAL_STRING = re.compile(r"^(0|[1-9]\d*)(\.\d+)?$")


def fail(message: str) -> None:
    raise SystemExit(f"pricing v2 preview validation failed: {message}")


def validate_charge_unit(unit: Any, pricing_id: str) -> None:
    if unit not in UNITS:
        fail(f"invalid charge unit in {pricing_id}")


def read_json(path: Path) -> Any:
    if not path.exists():
        fail(f"missing {path.relative_to(ROOT)}")
    return json.loads(path.read_text(encoding="utf-8"))


def parse_date(value: str | None, field: str) -> date | None:
    if value is None:
        return None
    try:
        if "T" in value:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
        return date.fromisoformat(value)
    except ValueError:
        fail(f"invalid {field}: {value}")


def parse_timestamp(value: str | None, field: str) -> datetime | None:
    if value is None:
        return None
    if not value.endswith("Z"):
        fail(f"{field} must end with Z: {value}")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        fail(f"invalid {field}: {value}")


def validate_required_fields(items: list[dict[str, Any]], required: set[str], label: str) -> None:
    for item in items:
        missing = required - set(item)
        if missing:
            fail(f"{label} missing fields {sorted(missing)}: {item}")


def validate_preview() -> dict[str, Any]:
    try:
        mini_authority = load_authority()
    except (ValueError, OSError) as exc:
        fail(str(exc))
    identities = read_json(PREVIEW / "model-identity-registry.json")
    dispositions = read_json(PREVIEW / "candidate-disposition-map.json")
    models = read_json(PREVIEW / "models.json")
    prices = read_json(PREVIEW / "prices.json")
    sources = read_json(PREVIEW / "sources.json")
    for rows, field in ((identities, "internalId"), (models, "internalId")):
        target = [row for row in rows if row.get(field) == mini_authority["canonicalInternalId"]]
        if len(target) != 1 or target[0].get("lifecycleStatus") != mini_authority["normalizedLifecycleStatus"]:
            fail("mini lifecycle differs from the independent authority")
    report = read_json(PREVIEW / "convergence-report.json")
    phase2_conflict = read_json(PREVIEW / "phase2-conflict-resolution-report.json")
    phase2_matrix = read_json(PREVIEW / "phase2-evidence-matrix.json")
    phase2_readiness = read_json(PREVIEW / "phase2-cutover-readiness.json")
    phase25_evidence = read_json(PREVIEW / "phase2-5-evidence-completion.json")
    phase25_default_safe = read_json(PREVIEW / "phase2-5-default-safe-report.json")
    phase25_blockers = read_json(PREVIEW / "phase2-5-website-integration-blockers.json")
    phase25_readiness = read_json(PREVIEW / "phase2-5-cutover-readiness.json")
    phase26_resolution = read_json(PREVIEW / "phase2-6-p0-resolution.json")
    phase26_closure = read_json(PREVIEW / "phase2-6-default-safe-closure.json")
    phase26_readiness = read_json(PREVIEW / "phase2-6-cutover-readiness.json")
    phase3_consumer_map = read_json(PREVIEW / "phase3-website-consumer-map.json")
    phase3_ownership = read_json(PREVIEW / "phase3-data-ownership-map.json")
    phase3_projection_contract = read_json(PREVIEW / "phase3-website-projection-contract.json")
    phase3_mapping = read_json(PREVIEW / "phase3-integration-mapping.json")
    phase3_integration_plan = read_json(PREVIEW / "phase3-integration-plan.json")
    phase3_rollback_plan = read_json(PREVIEW / "phase3-rollback-plan.json")
    phase3_testing_plan = read_json(PREVIEW / "phase3-testing-plan.json")
    phase3_readiness = read_json(PREVIEW / "phase3-readiness.json")
    phase35_approval = read_json(PREVIEW / "phase3-5-approval-report.json")
    phase35_scope = read_json(PREVIEW / "phase3-5-implementation-scope.json")
    phase35_risks = read_json(PREVIEW / "phase3-5-risk-register.json")
    phase35_readiness = read_json(PREVIEW / "phase3-5-readiness.json")
    phase4a_projection = read_json(PREVIEW / "generated" / "model-pricing.v2.json")
    canonical_by_id = {
        f"{item['provider_id']}/{item['model_id']}": item
        for item in read_json(ROOT / "data" / "canonical" / "models.json")
    }
    phase4a_report = read_json(PREVIEW / "phase4a-website-projection-report.json")
    phase45_safe_reconciliation = read_json(PREVIEW / "phase4a-5-safe-price-record-reconciliation.json")
    phase45_row_reconciliation = read_json(PREVIEW / "phase4a-5-projection-row-reconciliation.json")
    phase45_unsafe_audit = read_json(PREVIEW / "phase4a-5-unsafe-difference-audit.json")
    phase45_context_audit = read_json(PREVIEW / "phase4a-5-context-window-audit.json")
    projection = read_json(PREVIEW / "generated" / "model-pricing.website-preview.json")
    seed = PREVIEW / "generated" / "seed-pricing.preview.sql"
    if not seed.exists() or not seed.read_text(encoding="utf-8").strip():
        fail("missing generated/seed-pricing.preview.sql")

    validate_required_fields(
        identities,
        {
            "providerId",
            "internalId",
            "displayName",
            "canonicalOfficialId",
            "officialIds",
            "websiteIds",
            "publicDatasetIds",
            "identityType",
            "lifecycleStatus",
            "releaseStage",
            "availability",
            "routingBehavior",
            "routingDetails",
            "aliasTargetInternalId",
            "redirectTargetInternalId",
            "billingModelInternalId",
            "replacementInternalId",
            "deprecationDate",
            "retirementDate",
            "verificationStatus",
            "sourceRefs",
        },
        "identity",
    )
    validate_required_fields(
        dispositions,
        {
            "candidateId",
            "sourceSide",
            "provider",
            "finalInternalId",
            "disposition",
            "mergeTarget",
            "aliasTarget",
            "reason",
            "verificationStatus",
        },
        "candidate disposition",
    )
    validate_required_fields(
        models,
        {
            "providerId",
            "internalId",
            "displayName",
            "canonicalOfficialId",
            "officialIds",
            "lifecycleStatus",
            "releaseStage",
            "availability",
            "routingBehavior",
            "defaultPriceRecordId",
            "verificationStatus",
            "sourceRefs",
        },
        "model",
    )
    validate_required_fields(
        prices,
        {
            "pricingId",
            "modelInternalId",
            "processingMode",
            "contextClass",
            "regionPolicy",
            "promptTokenThreshold",
            "effectiveFrom",
            "effectiveUntil",
            "currency",
            "charges",
            "sourceRefs",
            "billingNote",
            "verificationStatus",
            "calculationDefault",
        },
        "price",
    )
    validate_required_fields(
        sources,
        {
            "sourceId",
            "providerId",
            "url",
            "sourceType",
            "title",
            "checkedAt",
            "verifiedAt",
            "officialProviderDomain",
            "supports",
            "verificationStatus",
        },
        "source",
    )
    validate_required_fields(
        phase2_matrix,
        {
            "pricingId",
            "modelInternalId",
            "verificationStatus",
            "sourceRefs",
            "officialProviderDomain",
            "sourceType",
            "verifiedAt",
            "priceComponents",
            "evidenceCompleteness",
        },
        "phase2 evidence row",
    )
    validate_required_fields(
        phase25_evidence,
        {
            "pricingId",
            "modelInternalId",
            "provider",
            "businessCriticality",
            "priorityClass",
            "beforeEvidenceCompleteness",
            "afterEvidenceCompleteness",
            "beforeVerificationStatus",
            "afterVerificationStatus",
            "sourceRefs",
            "officialEvidence",
            "phase25VerifiedAt",
            "verificationDecision",
            "defaultSafe",
            "currentEffective",
            "currentPrices",
            "blocker",
            "reason",
        },
        "phase2.5 evidence row",
    )
    validate_required_fields(
        phase25_blockers,
        {
            "websiteModelId",
            "usageType",
            "source",
            "canonicalInternalId",
            "selectedPriceRecordId",
            "defaultSafe",
            "evidenceCompleteness",
            "blocker",
            "recommendedIntegrationAction",
        },
        "phase2.5 website blocker row",
    )
    validate_required_fields(
        phase26_resolution.get("perModelDecisions", []),
        {
            "modelInternalId",
            "officialModelExistence",
            "officialModelId",
            "currentAvailability",
            "lifecycleStatus",
            "currentEffectivePricingFound",
            "pricingSourceRefs",
            "modelSourceRefs",
            "verifiedAt",
            "evidenceCompleteness",
            "defaultSafeDecision",
            "blockerReason",
            "finalAction",
        },
        "phase2.6 decision row",
    )
    validate_required_fields(
        phase3_consumer_map.get("consumers", []),
        {
            "consumerId",
            "filePath",
            "usageType",
            "currentDataSource",
            "currentFieldsUsed",
            "currentDefaultModelLogic",
            "currentFallbackLogic",
            "nullHandling",
            "statusHandling",
            "cachedPriceHandling",
            "integrationRisk",
        },
        "phase3 consumer row",
    )
    validate_required_fields(
        phase3_mapping,
        {
            "websiteConsumer",
            "websiteModelId",
            "canonicalInternalId",
            "selectedPriceRecord",
            "defaultSafe",
            "action",
            "migrationRisk",
            "blocker",
        },
        "phase3 integration mapping row",
    )

    identity_ids = [item["internalId"] for item in identities]
    if len(identity_ids) != len(set(identity_ids)):
        fail("duplicate identity internalId")
    model_ids = [item["internalId"] for item in models]
    if len(model_ids) != len(set(model_ids)):
        fail("duplicate model internalId")
    pricing_ids = [item["pricingId"] for item in prices]
    if len(pricing_ids) != len(set(pricing_ids)):
        fail("duplicate pricingId")
    source_ids = [item["sourceId"] for item in sources]
    if len(source_ids) != len(set(source_ids)):
        fail("duplicate sourceId")
    disposition_ids = [item["candidateId"] for item in dispositions]
    if len(disposition_ids) != len(set(disposition_ids)):
        fail("duplicate candidate disposition")

    identity_set = set(identity_ids)
    model_set = set(model_ids)
    model_by_id = {item["internalId"]: item for item in models}
    price_by_id = {item["pricingId"]: item for item in prices}
    source_by_id = {item["sourceId"]: item for item in sources}
    source_set = set(source_by_id)
    disposition_set = set(disposition_ids)

    if "anthropic/claude-sonnet-5-intro" in identity_set:
        fail("claude-sonnet-5-intro must not be modeled as an identity")
    if "anthropic/claude-sonnet-5-intro" in model_set:
        fail("claude-sonnet-5-intro must not be modeled as a canonical model")

    for identity in identities:
        validate_projected_metadata(identity, source_by_id, prices)
        if identity["identityType"] not in IDENTITY_TYPES:
            fail(f"invalid identityType for {identity['internalId']}")
        if identity["lifecycleStatus"] not in LIFECYCLE_STATUSES:
            fail(f"invalid lifecycleStatus for {identity['internalId']}")
        if identity["releaseStage"] not in RELEASE_STAGES:
            fail(f"invalid releaseStage for {identity['internalId']}")
        if identity["verificationStatus"] not in VERIFICATION_STATUSES:
            fail(f"invalid verificationStatus for {identity['internalId']}")
        for ref in identity["sourceRefs"]:
            if ref not in source_set:
                fail(f"identity {identity['internalId']} has orphan sourceRef {ref}")
        for official in identity["officialIds"]:
            if not official.get("id") or official.get("type") not in OFFICIAL_ID_TYPES:
                fail(f"invalid officialId for {identity['internalId']}")
        if identity["aliasTargetInternalId"] and identity["aliasTargetInternalId"] not in identity_set:
            fail(f"invalid alias target for {identity['internalId']}")
        replacement = identity["replacementInternalId"]
        if replacement and replacement not in identity_set:
            canonical_lifecycle = canonical_by_id.get(identity["internalId"], {}).get("lifecycle") or {}
            expected = f"{identity['providerId']}/{canonical_lifecycle.get('replacement_model_id')}"
            if (
                replacement != expected
                or identity["redirectTargetInternalId"] is not None
                or identity["billingModelInternalId"] is not None
                or identity["routingBehavior"] != "direct"
            ):
                fail(f"invalid replacement target for {identity['internalId']}")
        if identity["redirectTargetInternalId"] and identity["redirectTargetInternalId"] not in identity_set:
            fail(f"invalid redirect target for {identity['internalId']}")
        if identity["billingModelInternalId"] and identity["billingModelInternalId"] not in identity_set:
            fail(f"invalid billing model for {identity['internalId']}")
        if identity["internalId"] == "xai/grok-3":
            if identity["replacementInternalId"] is not None:
                fail("grok-3 redirect must not be conflated with replacementInternalId")
            if identity["redirectTargetInternalId"] != "xai/grok-4.3":
                fail("grok-3 missing redirectTargetInternalId")
            if identity["billingModelInternalId"] != "xai/grok-4.3":
                fail("grok-3 missing billingModelInternalId")

    for disposition in dispositions:
        if disposition["disposition"] not in DISPOSITIONS:
            fail(f"invalid disposition for {disposition['candidateId']}")
        if disposition["verificationStatus"] not in VERIFICATION_STATUSES:
            fail(f"invalid disposition verificationStatus for {disposition['candidateId']}")
        if disposition["sourceSide"] not in {"public_only", "website_only", "common"}:
            fail(f"invalid sourceSide for {disposition['candidateId']}")
        if disposition["disposition"] == "merged_duplicate" and not disposition["mergeTarget"]:
            fail(f"merged_duplicate missing mergeTarget for {disposition['candidateId']}")
        if disposition["disposition"] == "alias" and not disposition["aliasTarget"]:
            fail(f"alias missing aliasTarget for {disposition['candidateId']}")
        if disposition["finalInternalId"] not in identity_set:
            fail(f"candidate disposition finalInternalId missing identity: {disposition['candidateId']}")
    sonnet_disposition = next(item for item in dispositions if item["candidateId"] == "anthropic/claude-sonnet-5")
    if sonnet_disposition["disposition"] != "canonical_identity" or sonnet_disposition["mergeTarget"] is not None:
        fail("claude-sonnet-5 must be a direct canonical identity")

    for model in models:
        validate_projected_metadata(model, source_by_id, prices)
        if model["internalId"] not in identity_set:
            fail(f"model without identity {model['internalId']}")
        if model["verificationStatus"] not in VERIFICATION_STATUSES:
            fail(f"invalid model verificationStatus {model['internalId']}")
        for official in model["officialIds"]:
            if not official.get("id") or official.get("type") not in OFFICIAL_ID_TYPES:
                fail(f"invalid model officialIds for {model['internalId']}")
        for ref in model["sourceRefs"]:
            if ref not in source_set:
                fail(f"model {model['internalId']} has orphan sourceRef {ref}")
        cache_eligibility = model.get("cacheEligibility")
        if cache_eligibility is not None:
            required_eligibility_fields = {
                "minimumCacheablePrefixTokens",
                "verificationStatus",
                "checkedAt",
                "verifiedAt",
                "sourceRefs",
            }
            if set(cache_eligibility) != required_eligibility_fields:
                fail(f"invalid cacheEligibility fields for {model['internalId']}")
            minimum_tokens = cache_eligibility["minimumCacheablePrefixTokens"]
            if isinstance(minimum_tokens, bool) or not isinstance(minimum_tokens, int) or minimum_tokens < 0:
                fail(f"invalid minimumCacheablePrefixTokens for {model['internalId']}")
            if cache_eligibility["verificationStatus"] not in VERIFICATION_STATUSES:
                fail(f"invalid cacheEligibility verificationStatus for {model['internalId']}")
            parse_timestamp(cache_eligibility["checkedAt"], f"{model['internalId']} cacheEligibility checkedAt")
            parse_timestamp(cache_eligibility["verifiedAt"], f"{model['internalId']} cacheEligibility verifiedAt")
            eligibility_refs = cache_eligibility["sourceRefs"]
            if not isinstance(eligibility_refs, list) or not eligibility_refs or len(eligibility_refs) != len(set(eligibility_refs)):
                fail(f"invalid cacheEligibility sourceRefs for {model['internalId']}")
            for ref in eligibility_refs:
                source = source_by_id.get(ref)
                if source is None:
                    fail(f"model {model['internalId']} has orphan cacheEligibility sourceRef {ref}")
                if source["providerId"] != model["providerId"]:
                    fail(f"model {model['internalId']} cacheEligibility source provider mismatch")
                if cache_eligibility["verificationStatus"] == "verified" and source["verificationStatus"] != "verified":
                    fail(f"model {model['internalId']} verified cacheEligibility uses unverified source")
        conditional_allowances = model.get("conditionalUsageAllowances")
        if conditional_allowances is not None:
            if not isinstance(conditional_allowances, list) or not conditional_allowances:
                fail(f"invalid conditionalUsageAllowances for {model['internalId']}")
            allowance_ids = set()
            required_allowance_fields = {
                "allowanceId", "offerType", "eligibility", "metric", "allowance",
                "billingPeriod", "usageScope", "duration", "regionSelector", "sourceRefs",
                "verificationStatus", "checkedAt", "verifiedAt", "note",
            }
            for allowance in conditional_allowances:
                if set(allowance) != required_allowance_fields:
                    fail(f"invalid conditional usage allowance fields for {model['internalId']}")
                allowance_id = allowance["allowanceId"]
                if not allowance_id or allowance_id in allowance_ids:
                    fail(f"duplicate conditional usage allowance for {model['internalId']}")
                allowance_ids.add(allowance_id)
                if allowance["offerType"] != "short_term_trial":
                    fail(f"invalid conditional usage allowance offer type for {model['internalId']}")
                eligibility = allowance["eligibility"]
                if set(eligibility) != {"customerStatus", "accountPlan"}:
                    fail(f"invalid conditional usage allowance eligibility for {model['internalId']}")
                if eligibility["customerStatus"] not in {"new_customer", "existing_customer", "any_customer"}:
                    fail(f"invalid conditional usage allowance customer status for {model['internalId']}")
                if eligibility["accountPlan"] not in {"free", "paid", "any"}:
                    fail(f"invalid conditional usage allowance account plan for {model['internalId']}")
                if allowance["metric"] != "document_page" or allowance["billingPeriod"] != "calendar_month":
                    fail(f"invalid conditional usage allowance metric for {model['internalId']}")
                if isinstance(allowance["allowance"], bool) or not isinstance(allowance["allowance"], int) or allowance["allowance"] <= 0:
                    fail(f"invalid conditional usage allowance quantity for {model['internalId']}")
                if allowance["duration"].get("unit") != "month" or allowance["duration"].get("startsOn") != "offer_activation":
                    fail(f"invalid conditional usage allowance duration for {model['internalId']}")
                parse_timestamp(allowance["checkedAt"], f"{model['internalId']} conditional allowance checkedAt")
                parse_timestamp(allowance["verifiedAt"], f"{model['internalId']} conditional allowance verifiedAt")
                for ref in allowance["sourceRefs"]:
                    source = source_by_id.get(ref)
                    if source is None or source["providerId"] != model["providerId"]:
                        fail(f"invalid conditional usage allowance source for {model['internalId']}")
                    if allowance["verificationStatus"] == "verified" and source["verificationStatus"] != "verified":
                        fail(f"verified conditional usage allowance uses unverified source for {model['internalId']}")
        cache_lifetime_modes = model.get("cacheLifetimeModes")
        if cache_lifetime_modes is not None:
            if not isinstance(cache_lifetime_modes, list) or not cache_lifetime_modes:
                fail(f"invalid cacheLifetimeModes for {model['internalId']}")
            seen_components = set()
            model_write_components = {
                charge["component"]
                for price in prices
                if price["modelInternalId"] == model["internalId"]
                for charge in price["charges"]
                if charge["component"] in {"cache_write", "cache_write_5m", "cache_write_1h", "cache_write_12h"}
            }
            for mode in cache_lifetime_modes:
                required_mode_fields = {
                    "activationBehavior", "isDefault", "userSelectable",
                    "cacheWriteComponent", "minimumLifetimeSeconds", "renewalBehavior",
                    "verificationStatus", "checkedAt", "verifiedAt", "sourceRefs",
                }
                if not isinstance(mode, dict) or set(mode) != required_mode_fields:
                    fail(f"invalid cache lifetime mode fields for {model['internalId']}")
                component = mode["cacheWriteComponent"]
                if component not in {"cache_write", "cache_write_5m", "cache_write_1h", "cache_write_12h"}:
                    fail(f"invalid cache lifetime write component for {model['internalId']}")
                if component in seen_components:
                    fail(f"duplicate cache lifetime mode for {model['internalId']}: {component}")
                seen_components.add(component)
                if component not in model_write_components:
                    fail(f"cache lifetime mode lacks matching write price for {model['internalId']}: {component}")
                activation = mode["activationBehavior"]
                if activation not in {"provider_automatic", "request_configured"}:
                    fail(f"invalid cache activation behavior for {model['internalId']}: {component}")
                if not isinstance(mode["userSelectable"], bool) or not isinstance(mode["isDefault"], bool):
                    fail(f"invalid cache selection behavior for {model['internalId']}: {component}")
                if activation == "provider_automatic" and mode["userSelectable"]:
                    fail(f"provider automatic cache mode cannot be user-selectable for {model['internalId']}: {component}")
                duration = mode["minimumLifetimeSeconds"]
                if isinstance(duration, bool) or not isinstance(duration, int) or duration <= 0:
                    fail(f"invalid minimumLifetimeSeconds for {model['internalId']}: {component}")
                expected_duration = {"cache_write_5m": 300, "cache_write_1h": 3600, "cache_write_12h": 43200}.get(component)
                if expected_duration is not None and duration != expected_duration:
                    fail(
                        f"cache lifetime does not match write component for {model['internalId']}: {component}"
                    )
                if mode["renewalBehavior"] != "refresh_on_reuse":
                    fail(f"invalid cache renewal behavior for {model['internalId']}: {component}")
                if mode["verificationStatus"] not in VERIFICATION_STATUSES:
                    fail(f"invalid cache lifetime verificationStatus for {model['internalId']}: {component}")
                parse_timestamp(mode["checkedAt"], f"{model['internalId']} cache lifetime checkedAt")
                parse_timestamp(mode["verifiedAt"], f"{model['internalId']} cache lifetime verifiedAt")
                refs = mode["sourceRefs"]
                if not isinstance(refs, list) or not refs or len(refs) != len(set(refs)):
                    fail(f"invalid cache lifetime sourceRefs for {model['internalId']}: {component}")
                for ref in refs:
                    source = source_by_id.get(ref)
                    if source is None:
                        fail(f"model {model['internalId']} has orphan cache lifetime sourceRef {ref}")
                    if source["providerId"] != model["providerId"]:
                        fail(f"model {model['internalId']} cache lifetime source provider mismatch")
                    if mode["verificationStatus"] == "verified" and source["verificationStatus"] != "verified":
                        fail(f"model {model['internalId']} verified cache lifetime uses unverified source")
            if sum(1 for mode in cache_lifetime_modes if mode["isDefault"]) != 1:
                fail(f"cache lifetime modes require exactly one default for {model['internalId']}")
        default_id = model["defaultPriceRecordId"]
        if default_id is not None:
            if default_id not in price_by_id:
                fail(f"model {model['internalId']} defaultPriceRecordId missing")
            if price_by_id[default_id]["modelInternalId"] != model["internalId"]:
                fail(f"model {model['internalId']} defaultPriceRecordId points to another model")

    for price in prices:
        if price["modelInternalId"] not in model_set:
            fail(f"orphan price {price['pricingId']}")
        if price["processingMode"] not in PROCESSING_MODES:
            fail(f"invalid processingMode {price['pricingId']}")
        if price["contextClass"] not in CONTEXT_CLASSES:
            fail(f"invalid contextClass {price['pricingId']}")
        threshold = price["promptTokenThreshold"]
        if threshold is not None and (
            isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 0
        ):
            fail(f"invalid promptTokenThreshold {price['pricingId']}")
        if price["contextClass"] == "long" and price.get("pricingStatus") is not None and threshold is None:
            fail(f"long-context price missing promptTokenThreshold {price['pricingId']}")
        tier_selection = price.get("tierSelection")
        if tier_selection is not None:
            if threshold is None:
                fail(f"tierSelection requires promptTokenThreshold {price['pricingId']}")
            if set(tier_selection) != {
                "comparison",
                "tokenBasis",
                "cachedPromptTokensIncluded",
                "wholeRequestPricing",
            }:
                fail(f"incomplete tierSelection semantics {price['pricingId']}")
            if tier_selection["comparison"] not in {
                "less_than",
                "less_than_or_equal",
                "greater_than",
                "greater_than_or_equal",
            }:
                fail(f"invalid tier comparison {price['pricingId']}")
            if tier_selection["tokenBasis"] not in {"total_prompt_tokens", "input_tokens"}:
                fail(f"invalid tier token basis {price['pricingId']}")
            if not isinstance(tier_selection["cachedPromptTokensIncluded"], bool):
                fail(f"invalid cached prompt token inclusion {price['pricingId']}")
            if not isinstance(tier_selection["wholeRequestPricing"], bool):
                fail(f"invalid whole-request pricing flag {price['pricingId']}")
        temporal_condition = price.get("temporalCondition")
        if temporal_condition is not None:
            required_temporal = {
                "periodId",
                "timezone",
                "rateEffectiveFrom",
                "scheduleEffectiveFrom",
                "selectionBasis",
                "recurrence",
                "activeWeekdays",
                "timeWindows",
                "allOtherTimes",
                "defaultPeriodId",
                "scheduleSourceRefs",
            }
            if set(temporal_condition) != required_temporal:
                fail(f"incomplete temporal condition {price['pricingId']}")
            if temporal_condition["timezone"] != "UTC":
                fail(f"unsupported temporal timezone {price['pricingId']}")
            if temporal_condition["selectionBasis"] != "request_time":
                fail(f"invalid temporal selection basis {price['pricingId']}")
            if temporal_condition["recurrence"] != "weekly":
                fail(f"invalid temporal recurrence {price['pricingId']}")
            parse_timestamp(temporal_condition["rateEffectiveFrom"], "rateEffectiveFrom")
            if temporal_condition["scheduleEffectiveFrom"] is not None:
                parse_timestamp(temporal_condition["scheduleEffectiveFrom"], "scheduleEffectiveFrom")
            for ref in temporal_condition["scheduleSourceRefs"]:
                if ref not in price["sourceRefs"]:
                    fail(f"temporal schedule source missing from price sourceRefs {price['pricingId']}")
            for window in temporal_condition["timeWindows"]:
                if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", window.get("start", "")):
                    fail(f"invalid temporal start time {price['pricingId']}")
                if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", window.get("end", "")):
                    fail(f"invalid temporal end time {price['pricingId']}")
                if window["start"] >= window["end"]:
                    fail(f"invalid temporal time window {price['pricingId']}")
        if price.get("pricingStatus") not in {None, "current", "future", "historical"}:
            fail(f"invalid pricingStatus {price['pricingId']}")
        if price["currency"] != "USD":
            fail(f"invalid currency {price['pricingId']}")
        if price["verificationStatus"] not in VERIFICATION_STATUSES:
            fail(f"invalid price verificationStatus {price['pricingId']}")
        effective_from = parse_date(price["effectiveFrom"], "effectiveFrom")
        effective_until = parse_date(price["effectiveUntil"], "effectiveUntil")
        if effective_from and effective_until and effective_from >= effective_until:
            fail(f"effectiveFrom must be before effectiveUntil for {price['pricingId']}")
        if not price["sourceRefs"]:
            fail(f"price {price['pricingId']} missing sourceRefs")
        for ref in price["sourceRefs"]:
            if ref not in source_set:
                fail(f"price {price['pricingId']} has orphan sourceRef {ref}")
        try:
            validate_normalized_region_contract(price, known_source_refs=source_set)
        except PricingContractError as exc:
            fail(str(exc))
        if price["verificationStatus"] == "verified":
            verified_sources = [source_by_id[ref] for ref in price["sourceRefs"] if source_by_id[ref]["verificationStatus"] == "verified"]
            if not verified_sources:
                fail(f"verified price {price['pricingId']} has no verified sourceRef")
            for source in verified_sources:
                if not source.get("checkedAt") or not source.get("verifiedAt"):
                    fail(f"verified price {price['pricingId']} uses source without checkedAt/verifiedAt")
                domain = source["officialProviderDomain"]
                if not domain or domain not in urlparse(source["url"]).netloc:
                    fail(f"verified price {price['pricingId']} uses source without official provider domain")
        charge_components = [
            (
                charge.get("component"),
                charge.get("modality"),
                charge.get("unit"),
                charge.get("alternativeGroup"),
                charge.get("optionalFeature"),
            )
            for charge in price["charges"]
        ]
        if len(charge_components) != len(set(charge_components)):
            fail(f"duplicate charge component selector in {price['pricingId']}")
        for charge in price["charges"]:
            if charge.get("component") not in CHARGE_COMPONENTS:
                fail(f"invalid charge component in {price['pricingId']}")
            if charge.get("modality") not in MODALITIES:
                fail(f"invalid charge modality in {price['pricingId']}")
            validate_charge_unit(charge.get("unit"), price["pricingId"])
            amount = charge.get("amount")
            if not isinstance(amount, str) or not DECIMAL_STRING.match(amount):
                fail(f"invalid decimal string in {price['pricingId']}: {amount}")

    current_tier_keys = [
        (
            price["modelInternalId"],
            price["processingMode"],
            price["contextClass"],
            price.get("pricingStatus"),
            price.get("transport"),
            (price.get("temporalCondition") or {}).get("periodId"),
            tuple(sorted((price.get("usageTier") or {}).items())),
            tuple(sorted((price.get("configuration") or {}).items())),
            tuple(
                sorted(
                    (
                        charge["component"],
                        charge["modality"],
                        charge["unit"],
                        charge.get("alternativeGroup") or "",
                        charge.get("optionalFeature") or "",
                    )
                    for charge in price["charges"]
                )
            ),
        )
        for price in prices
        if price.get("pricingStatus") == "current"
    ]
    if len(current_tier_keys) != len(set(current_tier_keys)):
        fail("duplicate current pricing tier for the same model, processing mode, context, and component variant")

    sonnet_standard = [
        price
        for price in prices
        if price["modelInternalId"] == "anthropic/claude-sonnet-5"
        and price["processingMode"] == "standard"
    ]
    if len(sonnet_standard) != 1:
        fail("Claude Sonnet 5 must have exactly one permanent standard PriceRecord")
    sonnet_price = sonnet_standard[0]
    if sonnet_price["pricingId"] != "price:anthropic/claude-sonnet-5:standard:short:current":
        fail("Claude Sonnet 5 must use the current standard PriceRecord ID")
    if sonnet_price["effectiveUntil"] is not None:
        fail("Claude Sonnet 5 permanent standard PriceRecord must not expire")
    sonnet_charges = {charge["component"]: charge["amount"] for charge in sonnet_price["charges"]}
    if sonnet_charges.get("input") != "2" or sonnet_charges.get("output") != "10":
        fail("Claude Sonnet 5 permanent standard prices must remain $2 input and $10 output")
    sonnet_note = sonnet_price.get("billingNote", "")
    if "2026-08-31" in sonnet_note or ("2026-09-01" in sonnet_note and "canceled" not in sonnet_note):
        fail("Claude Sonnet 5 current note must not promise the canceled price increase")

    gemini31_pro = [
        price
        for price in prices
        if price["modelInternalId"] == "google-gemini/gemini-3.1-pro-preview"
        and price["processingMode"] == "standard"
    ]
    if {price["contextClass"] for price in gemini31_pro} != {"short", "long"}:
        fail("Gemini 3.1 Pro Preview must have structured short and long standard PriceRecords")
    for price in gemini31_pro:
        if price["promptTokenThreshold"] != 200000:
            fail(f"Gemini 3.1 Pro Preview threshold missing: {price['pricingId']}")
        components = {charge["component"] for charge in price["charges"]}
        if not {"input", "cached_input", "output"}.issubset(components):
            fail(f"Gemini 3.1 Pro Preview structured price missing components: {price['pricingId']}")
        # Pinned historical fixtures predate tier selection; only current records carry it.
        if price.get("pricingStatus") != "current":
            continue
        expected_comparison = "less_than_or_equal" if price["contextClass"] == "short" else "greater_than"
        selection = price.get("tierSelection") or {}
        if (
            selection.get("comparison") != expected_comparison
            or selection.get("tokenBasis") != "total_prompt_tokens"
            or selection.get("cachedPromptTokensIncluded") is not True
            or selection.get("wholeRequestPricing") is not True
        ):
            fail(f"Gemini 3.1 Pro Preview tier selection must be <= 200k short / > 200k long: {price['pricingId']}")
    if sum(1 for price in gemini31_pro if price["calculationDefault"]) != 1:
        fail("Gemini 3.1 Pro Preview must have exactly one default tier")

    grok43 = [
        price
        for price in prices
        if price["modelInternalId"] == "xai/grok-4.3"
        and price["processingMode"] == "standard"
        and price.get("pricingStatus") == "current"
    ]
    expected_grok43_ids = {
        "price:xai/grok-4.3:standard:short:current",
        "price:xai/grok-4.3:standard:long:current",
    }
    if {price["pricingId"] for price in grok43} != expected_grok43_ids:
        fail("xai/grok-4.3 must have exactly short and long current standard PriceRecords")
    grok43_by_context = {price["contextClass"]: price for price in grok43}
    if set(grok43_by_context) != {"short", "long"}:
        fail("xai/grok-4.3 current standard contexts must be short and long")
    if model_by_id["xai/grok-4.3"]["defaultPriceRecordId"] != "price:xai/grok-4.3:standard:short:current":
        fail("xai/grok-4.3 defaultPriceRecordId must select the short tier")
    expected_grok43 = {
        "short": {
            "threshold": 200000,
            "comparison": "less_than",
            "default": True,
            "charges": {"input": "1.25", "cached_input": "0.2", "output": "2.5"},
        },
        "long": {
            "threshold": 200000,
            "comparison": "greater_than_or_equal",
            "default": False,
            "charges": {"input": "2.5", "cached_input": "0.4", "output": "5"},
        },
    }
    required_grok43_urls = {
        "https://docs.x.ai/developers/pricing",
        "https://docs.x.ai/developers/advanced-api-usage/prompt-caching/usage-and-pricing",
        "https://docs.x.ai/developers/rest-api-reference/inference/models",
        "https://docs.x.ai/developers/models/grok-4.3",
    }
    for context_class, expected in expected_grok43.items():
        price = grok43_by_context[context_class]
        if price["promptTokenThreshold"] != expected["threshold"]:
            fail(f"xai/grok-4.3 {context_class} threshold mismatch")
        selection = price.get("tierSelection")
        if not selection or selection["comparison"] != expected["comparison"]:
            fail(f"xai/grok-4.3 {context_class} threshold inclusivity mismatch")
        if selection["tokenBasis"] != "total_prompt_tokens":
            fail(f"xai/grok-4.3 {context_class} token basis mismatch")
        if selection["cachedPromptTokensIncluded"] is not True:
            fail(f"xai/grok-4.3 {context_class} must count cached prompt tokens")
        if selection["wholeRequestPricing"] is not True:
            fail(f"xai/grok-4.3 {context_class} must use whole-request pricing")
        if price["calculationDefault"] is not expected["default"]:
            fail(f"xai/grok-4.3 {context_class} default-tier mismatch")
        charges = {charge["component"]: charge["amount"] for charge in price["charges"]}
        if charges != expected["charges"]:
            fail(f"xai/grok-4.3 {context_class} charges mismatch")
        if any(charge["unit"] != "per_1m_tokens" for charge in price["charges"]):
            fail(f"xai/grok-4.3 {context_class} charge unit mismatch")
        source_urls = {source_by_id[ref]["url"] for ref in price["sourceRefs"]}
        if source_urls != required_grok43_urls:
            fail(f"xai/grok-4.3 {context_class} provenance must be canonical-only")
        if price.get("sourceDatasetIds") != {
            "publicDatasetIds": ["grok-4.3"],
            "websiteIds": ["grok-4.3"],
        }:
            fail(f"xai/grok-4.3 {context_class} source dataset provenance mismatch")
        for ref in price["sourceRefs"]:
            source = source_by_id[ref]
            if source["url"] in required_grok43_urls:
                if parse_timestamp(source.get("checkedAt"), f"{ref} checkedAt") is None:
                    fail(f"xai/grok-4.3 source missing checkedAt: {ref}")
                if parse_timestamp(source.get("verifiedAt"), f"{ref} verifiedAt") is None:
                    fail(f"xai/grok-4.3 source missing verifiedAt: {ref}")
                minimum_source_time = parse_timestamp("2026-08-15T12:25:26Z", "grok-4.3 baseline")
                if (
                    parse_timestamp(source["checkedAt"], f"{ref} checkedAt") < minimum_source_time
                    or parse_timestamp(source["verifiedAt"], f"{ref} verifiedAt") < minimum_source_time
                ):
                    fail(f"xai/grok-4.3 source timestamp predates canonical verification: {ref}")

    def selected_grok43_context(prompt_tokens: int) -> list[str]:
        selected = []
        for context_class, price in grok43_by_context.items():
            comparison = price["tierSelection"]["comparison"]
            threshold = price["promptTokenThreshold"]
            if comparison == "less_than" and prompt_tokens < threshold:
                selected.append(context_class)
            elif comparison == "greater_than_or_equal" and prompt_tokens >= threshold:
                selected.append(context_class)
        return sorted(selected)

    if selected_grok43_context(199999) != ["short"]:
        fail("xai/grok-4.3 boundary 199999 must select short")
    if selected_grok43_context(200000) != ["long"]:
        fail("xai/grok-4.3 boundary 200000 must select long")
    if selected_grok43_context(200001) != ["long"]:
        fail("xai/grok-4.3 boundary 200001 must select long")

    now = datetime.now(timezone.utc)
    verified_timestamps = []
    for source in sources:
        if not str(source["url"]).startswith("https://"):
            fail(f"source URL must be https: {source['sourceId']}")
        if source["verificationStatus"] not in VERIFICATION_STATUSES:
            fail(f"invalid source verificationStatus {source['sourceId']}")
        if source["officialProviderDomain"] not in urlparse(source["url"]).netloc:
            fail(f"source officialProviderDomain does not match URL: {source['sourceId']}")
        if source["verificationStatus"] == "verified" and (not source["checkedAt"] or not source["verifiedAt"]):
            fail(f"verified source missing checkedAt/verifiedAt: {source['sourceId']}")
        checked_value = source.get("checkedAt")
        verified_value = source.get("verifiedAt")
        checked_at = (
            parse_timestamp(checked_value, f"{source['sourceId']} checkedAt")
            if checked_value and checked_value.endswith("Z")
            else datetime.combine(parse_date(checked_value, "checkedAt"), time.min, tzinfo=timezone.utc)
            if checked_value
            else None
        )
        verified_at = (
            parse_timestamp(verified_value, f"{source['sourceId']} verifiedAt")
            if verified_value and verified_value.endswith("Z")
            else datetime.combine(parse_date(verified_value, "verifiedAt"), time.min, tzinfo=timezone.utc)
            if verified_value
            else None
        )
        if checked_at and checked_at > now:
            fail(f"future checkedAt: {source['sourceId']}")
        if verified_at and verified_at > now:
            fail(f"future verifiedAt: {source['sourceId']}")
        if verified_at:
            verified_timestamps.append(verified_at)
        if not source["supports"]:
            fail(f"source missing supports: {source['sourceId']}")

    generated_at = parse_timestamp(report.get("generatedAt"), "convergence report generatedAt")
    if generated_at is None:
        fail("convergence report missing generatedAt")
    if verified_timestamps and generated_at < max(verified_timestamps):
        fail("convergence report generatedAt precedes the latest verifiedAt")

    matrix_price_ids = [row["pricingId"] for row in phase2_matrix]
    if len(matrix_price_ids) != len(set(matrix_price_ids)):
        fail("duplicate phase2 evidence pricingId")
    if set(matrix_price_ids) != set(pricing_ids):
        fail("phase2 evidence matrix must cover every price exactly once")
    for row in phase2_matrix:
        price = price_by_id[row["pricingId"]]
        if row["modelInternalId"] != price["modelInternalId"]:
            fail(f"phase2 evidence row model mismatch: {row['pricingId']}")
        if row["verificationStatus"] != price["verificationStatus"]:
            fail(f"phase2 evidence row verification mismatch: {row['pricingId']}")
        if row["sourceRefs"] != price["sourceRefs"]:
            fail(f"phase2 evidence row sourceRefs mismatch: {row['pricingId']}")
        if row["evidenceCompleteness"] not in {"complete", "partial", "insufficient"}:
            fail(f"invalid phase2 evidenceCompleteness: {row['pricingId']}")
        if price["verificationStatus"] == "verified" and row["evidenceCompleteness"] != "complete":
            fail(f"verified price lacks complete phase2 evidence: {row['pricingId']}")
        if len(row["priceComponents"]) != len(price["charges"]):
            fail(f"phase2 evidence row charge count mismatch: {row['pricingId']}")
        source_domains = sorted({source_by_id[ref]["officialProviderDomain"] for ref in price["sourceRefs"]})
        if row["officialProviderDomain"] != source_domains:
            fail(f"phase2 evidence row source domain mismatch: {row['pricingId']}")

    phase25_price_ids = [row["pricingId"] for row in phase25_evidence]
    if set(phase25_price_ids) != set(pricing_ids) or len(phase25_price_ids) != len(pricing_ids):
        fail("phase2.5 evidence completion must cover every price exactly once")
    for row in phase25_evidence:
        price = price_by_id[row["pricingId"]]
        if row["modelInternalId"] != price["modelInternalId"]:
            fail(f"phase2.5 evidence model mismatch: {row['pricingId']}")
        if row["businessCriticality"] not in BUSINESS_CRITICALITIES:
            fail(f"invalid phase2.5 businessCriticality: {row['pricingId']}")
        if row["priorityClass"] not in PRIORITY_CLASSES:
            fail(f"invalid phase2.5 priorityClass: {row['pricingId']}")
        if row["beforeEvidenceCompleteness"] not in {"complete", "partial", "insufficient"}:
            fail(f"invalid phase2.5 before evidence: {row['pricingId']}")
        if row["afterEvidenceCompleteness"] not in {"complete", "partial", "insufficient"}:
            fail(f"invalid phase2.5 after evidence: {row['pricingId']}")
        if row["beforeVerificationStatus"] != price["verificationStatus"]:
            fail(f"phase2.5 before verification mismatch: {row['pricingId']}")
        if row["afterVerificationStatus"] not in VERIFICATION_STATUSES:
            fail(f"invalid phase2.5 after verification: {row['pricingId']}")
        if row["afterVerificationStatus"] == "verified" and row["afterEvidenceCompleteness"] != "complete":
            fail(f"phase2.5 verified after state requires complete evidence: {row['pricingId']}")
        if row["verificationDecision"] == "official_verified_in_phase2_5":
            if not row["officialEvidence"] or not row["phase25VerifiedAt"]:
                fail(f"phase2.5 official verification must include evidence and timestamp: {row['pricingId']}")
        if not isinstance(row["defaultSafe"], bool):
            fail(f"phase2.5 defaultSafe must be boolean: {row['pricingId']}")
        if not isinstance(row["blocker"], list):
            fail(f"phase2.5 blocker must be list: {row['pricingId']}")
        if row["priorityClass"] == "P0" and row["businessCriticality"] != "production_default_candidate":
            fail(f"phase2.5 P0 must be production default candidate: {row['pricingId']}")
        if row["defaultSafe"]:
            if row["businessCriticality"] != "production_default_candidate":
                fail(f"phase2.5 defaultSafe outside production default candidate: {row['pricingId']}")
            if row["afterEvidenceCompleteness"] != "complete":
                fail(f"phase2.5 defaultSafe requires complete evidence: {row['pricingId']}")
            if row["afterVerificationStatus"] != "verified":
                fail(f"phase2.5 defaultSafe requires verified after state: {row['pricingId']}")
            if price["processingMode"] != "standard":
                fail(f"phase2.5 defaultSafe requires standard processing: {row['pricingId']}")
            if not any(charge["modality"] == "text" for charge in price["charges"]):
                fail(f"phase2.5 defaultSafe requires text modality: {row['pricingId']}")
            if row["blocker"]:
                fail(f"phase2.5 defaultSafe row must not have blockers: {row['pricingId']}")
    if phase25_default_safe["totalPriceRecords"] != len(prices):
        fail("phase2.5 default-safe total count mismatch")
    if phase25_default_safe["productionDefaultCandidateCount"] != sum(
        1 for row in phase25_evidence if row["businessCriticality"] == "production_default_candidate"
    ):
        fail("phase2.5 production default candidate count mismatch")
    if phase25_default_safe["defaultSafeCount"] != sum(1 for row in phase25_evidence if row["defaultSafe"]):
        fail("phase2.5 defaultSafe count mismatch")
    if phase25_default_safe["defaultUnsafeCount"] != sum(1 for row in phase25_evidence if not row["defaultSafe"]):
        fail("phase2.5 defaultUnsafe count mismatch")
    if phase25_default_safe["P0PartialBefore"] != sum(
        1 for row in phase25_evidence if row["priorityClass"] == "P0" and row["beforeEvidenceCompleteness"] == "partial"
    ):
        fail("phase2.5 P0 before count mismatch")
    if phase25_default_safe["P0PartialAfter"] != sum(
        1 for row in phase25_evidence if row["priorityClass"] == "P0" and row["afterEvidenceCompleteness"] == "partial"
    ):
        fail("phase2.5 P0 after count mismatch")
    for row in phase25_blockers:
        if row["recommendedIntegrationAction"] not in INTEGRATION_ACTIONS:
            fail(f"invalid phase2.5 integration action: {row['websiteModelId']}")
        if row["selectedPriceRecordId"] is not None and row["selectedPriceRecordId"] not in price_by_id:
            fail(f"phase2.5 website blocker selectedPriceRecordId missing: {row['websiteModelId']}")
        if row["evidenceCompleteness"] not in {"complete", "partial", "insufficient"}:
            fail(f"invalid phase2.5 website blocker evidence: {row['websiteModelId']}")
    for field in (
        "identityReadiness",
        "defaultPricingReadiness",
        "secondaryPricingReadiness",
        "provenanceReadiness",
        "websiteCompatibilityReadiness",
        "supabaseProjectionReadiness",
        "regressionReadiness",
    ):
        if phase25_readiness[field] not in READINESS_STATES and phase25_readiness[field] != "pending_runtime_validation":
            fail(f"invalid phase2.5 readiness state: {field}")
    if not isinstance(phase25_readiness["safeToEnterWebsiteIntegrationPlanning"], bool):
        fail("phase2.5 Website Integration Planning flag must be boolean")

    if phase26_closure["defaultCandidatesBefore"] < phase26_closure["defaultCandidatesAfter"]:
        fail("phase2.6 default candidate count regressed")
    if phase26_closure["unsafeBefore"] < phase26_closure["unsafeAfter"]:
        fail("phase2.6 unsafe candidate count regressed")
    if phase26_closure["defaultCandidatesAfter"] != phase25_default_safe["productionDefaultCandidateCount"]:
        fail("phase2.6 default candidates after mismatch")
    if phase26_closure["safeAfter"] != phase25_default_safe["productionDefaultSafeCount"]:
        fail("phase2.6 safe after mismatch")
    if phase26_closure["unsafeAfter"] != phase25_default_safe["productionDefaultUnsafeCount"]:
        fail("phase2.6 unsafe after mismatch")
    if phase26_closure["unsafeAfter"] != 0 or phase26_closure["closureGatePassed"] is not True:
        fail("phase2.6 closure gate must leave zero unsafe production default candidates")
    if phase26_resolution["P0BlockersBefore"] != [
        "cohere/command-a-plus",
        "google-gemini/gemini-3.1-pro-preview",
        "google-gemini/gemini-3.5-flash",
        "openai/gpt-5",
        "openai/o3",
    ]:
        fail("phase2.6 P0 blocker baseline mismatch")
    if phase26_resolution["P0BlockersAfter"] != []:
        fail("phase2.6 P0 blockers after must be empty")
    if phase26_resolution["integrationMappingCount"] != len(phase25_blockers):
        fail("phase2.6 integrationMappingCount must count usage mapping entries")
    for row in phase26_resolution["perModelDecisions"]:
        if row["finalAction"] not in PHASE26_FINAL_ACTIONS:
            fail(f"invalid phase2.6 finalAction: {row['modelInternalId']}")
        for ref in row["pricingSourceRefs"] + row["modelSourceRefs"]:
            if ref not in source_set:
                fail(f"phase2.6 decision has orphan sourceRef {ref}")
    for field in (
        "identityReadiness",
        "defaultPricingReadiness",
        "provenanceReadiness",
        "websiteCompatibilityReadiness",
        "supabaseReadiness",
        "regressionReadiness",
    ):
        if phase26_readiness[field] not in READINESS_STATES:
            fail(f"invalid phase2.6 readiness state: {field}")
    if phase26_readiness["safeToEnterWebsiteIntegrationPlanning"] is not True:
        fail("phase2.6 Website Integration Planning must be enabled only after closure")
    if phase26_readiness["integrationMappingCount"] != len(phase25_blockers):
        fail("phase2.6 readiness integrationMappingCount mismatch")

    if phase3_consumer_map["consumerCount"] != len(phase3_consumer_map["consumers"]):
        fail("phase3 consumer count mismatch")
    required_consumers = {
        "pricing_data_module",
        "api_cost_calculator",
        "homepage_estimator",
        "budget_planner_core",
        "advanced_budget_planner",
        "pricing_table",
        "model_pricing_comparison_page",
        "homepage_price_highlights",
        "token_calculator",
        "prompt_cost_optimizer",
        "batch_token_calculator",
        "supabase_model_prices_seed",
        "sitemap_and_seo_shell",
    }
    if {row["consumerId"] for row in phase3_consumer_map["consumers"]} != required_consumers:
        fail("phase3 consumer map coverage mismatch")
    if "bestFor" not in phase3_ownership["websiteEditorialMetadataOwnedByWebsite"]:
        fail("phase3 ownership must keep bestFor with Website editorial metadata")
    if "pricing" not in phase3_ownership["canonicalPricingFactsOwnedByDataset"]:
        fail("phase3 ownership must keep pricing with canonical dataset")
    if phase3_projection_contract["recommendedMode"] != "repo_local_generated_projection":
        fail("phase3 projection contract must recommend repo-local generated projection")
    for field in ("id", "provider", "model", "inputPrice", "cachedInputPrice", "outputPrice", "status", "defaultSafe", "verificationStatus", "verifiedAt", "officialSourceUrl", "contextWindow"):
        if field not in phase3_projection_contract["requiredFields"]:
            fail(f"phase3 projection contract missing required field {field}")
    if phase3_projection_contract["defaultSafePolicy"]["review_required"] != "display only with warning; no default or recommendation placement":
        fail("phase3 review_required default-safe policy mismatch")
    if len(phase3_mapping) != phase3_readiness["integrationMappingCount"]:
        fail("phase3 integration mapping count mismatch")
    if len(phase3_mapping) != len(phase25_blockers):
        fail("phase3 integration mapping must cover Phase 2.5 usage mappings")
    for row in phase3_mapping:
        if row["action"] not in INTEGRATION_ACTIONS:
            fail(f"invalid phase3 integration action: {row['websiteModelId']}")
        if not isinstance(row["defaultSafe"], bool):
            fail(f"phase3 mapping defaultSafe must be boolean: {row['websiteModelId']}")
    action_counts = {
        action: sum(1 for row in phase3_mapping if row["action"] == action)
        for action in sorted({row["action"] for row in phase3_mapping})
    }
    if phase3_readiness["integrationActionCounts"] != action_counts:
        fail("phase3 action counts mismatch")
    if phase3_readiness["implementationReadiness"] != "blocked":
        fail("phase3 implementation readiness must be blocked")
    if phase3_readiness["planningReadiness"] != "complete":
        fail("phase3 planning readiness must be complete")
    if phase3_readiness["websiteRepoClean"] is not False:
        fail("phase3 must record Website repo dirty status")
    if phase3_integration_plan["runtimePublicApiDependency"] != "not_allowed":
        fail("phase3 must reject production runtime dependency on GitHub Pages")
    if phase3_integration_plan["featureFlag"]["default"] != "off":
        fail("phase3 feature flag must default off")
    if "turn PRICING_V2_ENABLED off" not in phase3_rollback_plan["rollbackSteps"]:
        fail("phase3 rollback plan must include feature flag rollback")
    if "defaultSafe enforcement" not in phase3_testing_plan["requiredTests"]:
        fail("phase3 testing plan must include defaultSafe enforcement")

    approval_names = {row["name"] for row in phase35_approval["approvals"]}
    required_approval_names = {
        "Projection Contract Approval",
        "DefaultSafe Enforcement Approval",
        "Integration Mode Approval",
        "Shadow Mode Approval",
        "Feature Flag Approval",
        "Rollback Approval",
        "Consumer Coverage Approval",
        "Integration Mapping Approval",
        "Temporary Mapping Approval",
        "Warning Mapping Approval",
        "Claude Sonnet 5 Approval",
        "Grok 3 Approval",
        "GPT-4.1 Family Approval",
        "Excluded Default Candidates Approval",
        "Supabase Approval",
        "Migration Sequence Approval",
        "Testing Plan Approval",
    }
    if approval_names != required_approval_names:
        fail("phase3.5 approval coverage mismatch")
    if any(row["status"] != "approved" for row in phase35_approval["approvals"]):
        fail("phase3.5 contains non-approved approval item")
    if phase35_approval["implementationReadiness"] != "ready":
        fail("phase3.5 approval report must be ready")
    if phase35_approval["safeToEnterPhase4Implementation"] is not True:
        fail("phase3.5 must mark Phase 4 implementation entry safe")
    if phase35_approval["phase3PlanningInputs"]["integrationMappingCount"] != len(phase3_mapping):
        fail("phase3.5 integration mapping count mismatch")
    if phase35_approval["phase3PlanningInputs"]["actionCounts"] != action_counts:
        fail("phase3.5 action counts mismatch")
    if len(phase35_approval["temporaryMappingReview"]) != action_counts.get("keep_existing_temporarily", 0):
        fail("phase3.5 temporary mapping review count mismatch")
    for row in phase35_approval["temporaryMappingReview"]:
        for field in ("reason", "owner", "exitCondition", "migrationDestination", "risk"):
            if not row.get(field):
                fail(f"phase3.5 temporary mapping missing {field}: {row}")
    if len(phase35_approval["warningMappingReview"]) != action_counts.get("integrate_with_warning", 0):
        fail("phase3.5 warning mapping review count mismatch")
    if phase35_scope["featureFlag"]["name"] != "PRICING_V2_ENABLED":
        fail("phase3.5 scope feature flag mismatch")
    if phase35_scope["featureFlag"]["default"] != "off":
        fail("phase3.5 feature flag must default off")
    if "runtime GitHub Pages fetch" not in phase35_scope["outOfScope"]:
        fail("phase3.5 scope must reject runtime GitHub Pages fetch")
    if not phase35_risks:
        fail("phase3.5 risk register must not be empty")
    if phase35_readiness["implementationReadiness"] != "ready":
        fail("phase3.5 readiness must be ready")
    if phase35_readiness["safeToCommitPhase35"] is not True:
        fail("phase3.5 must be safe to commit")
    if phase35_readiness["safeToEnterPhase4Implementation"] is not True:
        fail("phase3.5 readiness must allow Phase 4 entry")
    if not all(phase35_readiness["conditionsSatisfied"].values()):
        fail("phase3.5 readiness has unsatisfied conditions")
    if phase4a_projection["schemaVersion"] != "website-pricing-projection-v2.phase4a":
        fail("phase4a projection schema version mismatch")
    if phase4a_projection["noRuntimeNetworkDependency"] is not True:
        fail("phase4a projection must not require runtime network dependency")
    phase4a_required = {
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
    if set(phase4a_projection["requiredFields"]) != phase4a_required:
        fail("phase4a projection required fields mismatch")
    phase4a_rows = phase4a_projection["models"]
    if phase4a_report["projectionModelCount"] != len(phase4a_rows):
        fail("phase4a report projection count mismatch")
    if phase4a_report["defaultSafeModelCount"] != sum(1 for row in phase4a_rows if row["defaultSafe"]):
        fail("phase4a defaultSafe count mismatch")
    if phase4a_report["unsafeIdentityCount"] != sum(1 for row in phase4a_rows if not row["defaultSafe"]):
        fail("phase4a unsafe identity count mismatch")
    for row in phase4a_rows:
        if any(field not in row for field in phase4a_required):
            fail(f"phase4a projection row missing required field: {row.get('id')}")
        context_tokens = row.get("contextWindowTokens")
        if row["contextWindow"] is None and context_tokens is not None:
            fail(f"phase4a contextWindowTokens requires contextWindow: {row['id']}")
        if row["contextWindow"] is not None and (
            not isinstance(context_tokens, int)
            or context_tokens <= 0
            or row.get("contextWindowStatus") != "canonical_verified"
        ):
            fail(f"phase4a verified contextWindow contract mismatch: {row['id']}")
        if row["verificationStatus"] == "review_required" and row["verifiedAt"] is not None:
            fail(f"phase4a review_required row must not have verifiedAt: {row['id']}")
        if row["defaultSafe"] is False and any(row[field] is not None for field in ("inputPrice", "cachedInputPrice", "outputPrice")):
            fail(f"phase4a unsafe row exposes calculation price: {row['id']}")
    phase4a_by_internal_id = {row["canonicalInternalId"]: row for row in phase4a_rows}
    for internal_id in ("openai/gpt-4.1", "openai/gpt-4.1-mini", "openai/gpt-4.1-nano"):
        row = phase4a_by_internal_id[internal_id]
        if row["verificationStatus"] != "review_required" or row["defaultSafe"] is not False:
            fail(f"phase4a GPT-4.1 family safety mismatch: {internal_id}")
    for internal_id in ("cohere/command-a-plus",):
        row = phase4a_by_internal_id[internal_id]
        if row["defaultSafe"] is not False or "excluded_default_candidate" not in row["blockedFromDefaultReasons"]:
            fail(f"phase4a excluded default candidate mismatch: {internal_id}")
    # The December 11 models stay out of defaults in both historical and current snapshots.
    for internal_id in ("openai/gpt-5", "openai/gpt-5-mini", "openai/o3"):
        canonical = canonical_by_id.get(internal_id)
        if canonical is None:
            continue
        row = phase4a_by_internal_id[internal_id]
        blocked = set(row["blockedFromDefaultReasons"])
        if canonical["status"] == "retired":
            if row["lifecycleStatus"] != "retired" or "retired_identity" not in blocked:
                fail(f"phase4a retired default candidate mismatch: {internal_id}")
        elif not blocked & {"deprecated_identity", "excluded_default_candidate"}:
            fail(f"phase4a historical default candidate mismatch: {internal_id}")
        if row["defaultSafe"] is not False:
            fail(f"phase4a unsafe default candidate mismatch: {internal_id}")
    grok3 = phase4a_by_internal_id["xai/grok-3"]
    if grok3["status"] != "retired" or grok3["billingModelInternalId"] != "xai/grok-4.3":
        fail("phase4a grok-3 projection must stay retired with redirected billing")
    if grok3["historicalPrice"]["currentCalculationEligible"] is not False:
        fail("phase4a grok-3 historical price must not be current-calculation eligible")
    safe_stats = phase45_safe_reconciliation["stats"]
    selected_safe_price_ids = {
        row["selectedPriceRecordId"]
        for row in phase4a_rows
        if row["defaultSafe"] and row.get("selectedPriceRecordId") is not None
    }
    selected_safe_price_ids.update(
        record["pricingId"]
        for row in phase4a_rows
        for record in row.get("priceRecords", [])
        if row.get("selectedPriceRecordId") is None
        and any(
            component.get("pricingId") == record["pricingId"]
            and component.get("component") == "output"
            and component.get("modality") == "audio"
            for component in row.get("pricingComponents", [])
        )
        and record.get("calculationDefault") is True
        and record.get("pricingStatus") == "current"
    )
    if safe_stats["mappedToProjection"] != len(selected_safe_price_ids):
        fail("phase4a.5 safe reconciliation must cover unique selected safe PriceRecords")
    if safe_stats["safePriceRecordsInput"] != safe_stats["mappedToProjection"] + safe_stats["omitted"]:
        fail("phase4a.5 safe reconciliation totals must include justified omissions")
    if safe_stats["unexplained"] != 0:
        fail("phase4a.5 safe reconciliation must have zero unexplained rows")
    if len(phase45_safe_reconciliation["rows"]) != safe_stats["safePriceRecordsInput"]:
        fail("phase4a.5 safe reconciliation row count mismatch")
    for row in phase45_safe_reconciliation["rows"]:
        if row["pricingId"] not in price_by_id:
            fail(f"phase4a.5 safe reconciliation unknown pricingId {row['pricingId']}")
        if row["selectedAsCurrentDefault"] == row["omittedFromProjection"]:
            fail(f"phase4a.5 safe PriceRecord must be selected or omitted exactly once: {row['pricingId']}")
        if row["omittedFromProjection"] and row["omissionReason"] != "superseded_by_projection_selection_rule":
            fail(f"phase4a.5 safe PriceRecord has unjustified omission: {row['pricingId']}")
    row_counts = phase45_row_reconciliation["counts"]
    if row_counts["canonical_model"] != len([row for row in phase4a_rows if row["identityType"] == "canonical_model"]):
        fail("phase4a.5 projection canonical row count mismatch")
    if row_counts["alias"] != len([row for row in phase4a_rows if row["identityType"] == "alias"]):
        fail("phase4a.5 projection alias row count mismatch")
    if row_counts["redirecting_identity"] != len([row for row in phase4a_rows if row["identityType"] == "historical_reference"]):
        fail("phase4a.5 projection row reconciliation counts mismatch")
    if sum(row_counts.values()) != len(phase4a_rows):
        fail("phase4a.5 projection row reconciliation total mismatch")
    if len(phase45_row_reconciliation["rows"]) != len(phase4a_rows):
        fail("phase4a.5 projection row reconciliation must cover every row")
    if phase45_unsafe_audit["beforePhase4A5UnsafeDifferenceCount"] != len(phase45_unsafe_audit["unsafeDifferenceRows"]):
        fail("phase4a.5 unsafe audit row count mismatch")
    if phase45_unsafe_audit["currentUnsafeDifferenceCount"] != phase4a_report["parity"]["counts"].get("unsafe_difference", 0):
        fail("phase4a.5 unsafe audit current count mismatch")
    if phase45_unsafe_audit["blockerUnsafeDifferences"]:
        fail("phase4a.5 unsafe audit contains blocker differences")
    for row in phase45_unsafe_audit["unsafeDifferenceRows"]:
        if row["severity"] not in {"informational", "warning", "high", "blocker"}:
            fail(f"phase4a.5 invalid unsafe severity {row['websiteModelId']}")
        if row["recommendedPhase4BAction"] not in {
            "safe_shadow_only",
            "adapter_warning",
            "exclude_from_v2",
            "keep_legacy_temporarily",
            "block_phase4b",
        }:
            fail(f"phase4a.5 invalid Phase 4B action {row['websiteModelId']}")
    if phase45_context_audit["contextWindowRows"] != len(phase4a_rows):
        fail("phase4a.5 context audit row count mismatch")
    projected_context_count = sum(1 for row in phase4a_rows if row["contextWindow"] is not None)
    if phase45_context_audit["verifiedCanonicalContextWindowCount"] != projected_context_count:
        fail("phase4a.5 verified context audit count mismatch")
    if phase45_context_audit["projectedCanonicalMatchCount"] != len(phase4a_rows):
        fail("phase4a.5 context audit must match every canonical projection")

    for row in projection:
        for field in ("id", "provider", "model", "inputPrice", "cachedInputPrice", "outputPrice", "status"):
            if field not in row:
                fail(f"website projection missing {field}")
        if row.get("defaultPriceRecordId") is None:
            if any(row.get(field) is not None for field in ("inputPrice", "cachedInputPrice", "outputPrice")):
                fail(f"projection guessed price without defaultPriceRecordId: {row['id']}")
        elif row["defaultPriceRecordId"] not in price_by_id:
            fail(f"projection points to missing defaultPriceRecordId: {row['id']}")

    if report["candidateUnionCount"] != len(dispositions):
        fail("candidateUnionCount does not match candidate disposition map")
    if report["normalizedCanonicalIdentityCount"] != len(models):
        fail("normalizedCanonicalIdentityCount does not match models")
    if report["duplicateIdentityCount"] != report["candidateUnionCount"] - report["normalizedCanonicalIdentityCount"]:
        fail("duplicateIdentityCount does not match candidateUnionCount - normalizedCanonicalIdentityCount")
    if report["candidateDispositionCounts"] != {
        key: sum(1 for item in dispositions if item["disposition"] == key)
        for key in sorted({item["disposition"] for item in dispositions})
    }:
        fail("candidateDispositionCounts mismatch")
    if report["counts"]["priceRecordCount"] != len(prices):
        fail("report priceRecordCount mismatch")
    if report["counts"]["chargeRecordCount"] != sum(len(item["charges"]) for item in prices):
        fail("report chargeRecordCount mismatch")
    if report["counts"]["sourceRecordCount"] != len(sources):
        fail("report sourceRecordCount mismatch")
    parity = report["websiteCompatibilityPreviewParity"]
    if len(projection) != len(read_json(PREVIEW / "generated" / "model-pricing.website-preview.json")):
        fail("website projection row count mismatch")
    if len(parity["details"]) != len(projection):
        fail("website parity details must cover every projection row")
    for classification in ("exact_parity", "expected_difference", "unresolved_difference"):
        detail_count = sum(1 for item in parity["details"] if item["classification"] == classification)
        bucket = parity[classification]
        if classification == "exact_parity":
            if detail_count != len(bucket):
                fail("exact parity detail count mismatch")
        elif detail_count != len(bucket):
            fail(f"{classification} detail count mismatch")
    if phase2_conflict["unresolvedIdentitiesBefore"] != report["unresolvedIdentities"]:
        fail("phase2 unresolvedIdentitiesBefore mismatch")
    if phase2_conflict["unresolvedIdentitiesAfter"] != report["unresolvedIdentities"]:
        fail("phase2 unresolvedIdentitiesAfter mismatch")
    if phase2_conflict["gpt4_1Family"]["safeDefaultCalculationPrice"] is not False:
        fail("phase2 GPT-4.1 family must not be safe default")
    if phase2_conflict["grok3"]["replacementInternalId"] is not None:
        fail("phase2 Grok 3 must not infer replacement from redirect")
    if phase2_conflict["deepseekAliases"]["target"] != "deepseek/deepseek-v4-flash":
        fail("phase2 DeepSeek alias target mismatch")
    if phase2_readiness["overall"] != "blocked":
        fail("phase2 cutover readiness must remain blocked")
    readiness_counts = phase2_readiness["counts"]
    if readiness_counts["priceRecordCount"] != len(prices):
        fail("phase2 readiness price count mismatch")
    if readiness_counts["chargeRecordCount"] != sum(len(item["charges"]) for item in prices):
        fail("phase2 readiness charge count mismatch")
    if (
        readiness_counts["completeEvidencePriceRecordCount"]
        + readiness_counts["partialEvidencePriceRecordCount"]
        + readiness_counts["insufficientEvidencePriceRecordCount"]
        != len(prices)
    ):
        fail("phase2 readiness evidence counts mismatch")

    return {
        "candidate_count": len(dispositions),
        "identity_count": len(identities),
        "model_count": len(models),
        "price_count": len(prices),
        "charge_count": sum(len(item["charges"]) for item in prices),
        "source_count": len(sources),
    }


def main() -> None:
    counts = validate_preview()
    print(
        "pricing v2 preview validation ok "
        f"candidates={counts['candidate_count']} identities={counts['identity_count']} models={counts['model_count']} "
        f"prices={counts['price_count']} charges={counts['charge_count']} sources={counts['source_count']}"
    )


if __name__ == "__main__":
    main()
