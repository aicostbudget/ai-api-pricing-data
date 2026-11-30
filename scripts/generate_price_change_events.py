from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

try:
    from lib import parse_snapshot_id, snapshot_sort_key
except ModuleNotFoundError:
    from scripts.lib import parse_snapshot_id, snapshot_sort_key
from urllib.parse import urlparse

try:
    from lib import ROOT
except ModuleNotFoundError:
    from scripts.lib import ROOT

EVENTS_PATH = ROOT / "data" / "price-change-events" / "events.jsonl"
SUCCESSOR_TRANSITIONS_PATH = ROOT / "data" / "price-change-events" / "successor-transitions.json"
PRICE_EVENT_FIELDS = ("input", "cached_input", "output")
SCHEMA_VERSION = "1.0"
CHANGE_TYPES = {
    "price_update",
    "cached_price_added",
    "cached_price_removed",
    "component_price_update",
    "temporal_price_schedule_update",
    "scheduled_price_change",
    "model_added",
    "lifecycle_update",
    "successor_transition",
}
DATE_BASIS_VALUES = {
    "provider_announced",
    "official_changelog",
    "first_observed",
    "unknown",
}


def fail(message: str) -> None:
    raise ValueError(message)


def repo_relative(path: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(ROOT).as_posix()
    except ValueError:
        return resolved.as_posix()


def parsed_date(value: str, field: str) -> datetime:
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"{field} must be YYYY-MM-DD: {value}") from exc


def snapshot_date(path: Path) -> str:
    """UTC date of a snapshot directory (YYYY-MM-DD or a same-day YYYY-MM-DD-N sequence)."""
    try:
        return parse_snapshot_id(path.parent.name)[0]
    except ValueError as exc:
        raise ValueError(f"snapshot directory must be YYYY-MM-DD or YYYY-MM-DD-N: {path.parent.name}") from exc


def parse_date(value: str | None, field: str) -> None:
    if value is None:
        return
    parsed_date(value, field)


def timestamp_to_date(value: str, field: str) -> str:
    if not value.endswith("Z"):
        fail(f"{field} must end with Z: {value}")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date().isoformat()
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO timestamp: {value}") from exc


def decimal_price(value: Any, field: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        fail(f"{field} must be a number or null")
    if isinstance(value, float) and not math.isfinite(value):
        fail(f"{field} must be finite")
    try:
        decimal = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{field} must be a valid decimal") from exc
    if decimal < 0:
        fail(f"{field} must not be negative")
    return decimal.normalize()


def normalized_price(value: Any, field: str) -> int | float | None:
    decimal = decimal_price(value, field)
    if decimal is None:
        return None
    if decimal == decimal.to_integral():
        return int(decimal)
    return float(decimal)


def normalize_prices(pricing: dict[str, Any], label: str) -> dict[str, int | float | None]:
    return {
        field: normalized_price(pricing.get(field), f"{label}.{field}")
        for field in PRICE_EVENT_FIELDS
    }


def normalized_component_amount(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value:
        fail(f"{field} must be a decimal string")
    try:
        decimal = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"{field} must be a decimal string") from exc
    if not decimal.is_finite() or decimal < 0:
        fail(f"{field} must be a finite non-negative decimal string")
    normalized = format(decimal.normalize(), "f")
    return "0" if normalized in {"-0", ""} else normalized


def component_price_changes(before_model: dict[str, Any], after_model: dict[str, Any], label: str) -> list[dict[str, Any]]:
    comparable_record_ids = ({r["id"] for r in before_model.get("price_records", [])} & {r["id"] for r in after_model.get("price_records", [])}) if after_model.get("price_change_evidence") else set()
    def indexed(model: dict[str, Any], side: str) -> dict[tuple[str, str], dict[str, Any]]:
        result = {}
        components = list(model.get("pricing_components", []))
        for record in model.get("price_records", []):
            if record["id"] not in comparable_record_ids:
                continue
            for charge in record["charges"]:
                components.append({"pricing_id": record["id"], "charge_id": charge["id"],
                    "component": charge["component"], "amount": charge["amount"],
                    "condition": {"processing_mode": record["processing_mode"], "context_class": record["context_class"], "modality": charge["modality"], "unit": charge["unit"]}})
        for index, component in enumerate(components):
            key = (component.get("pricing_id"), component.get("charge_id"))
            if not all(key):
                fail(
                    f"Unsupported legacy component semantic change for {label}: "
                    f"{side} pricing_components[{index}] lacks pricing_id + charge_id"
                )
            if key in result:
                fail(f"{label} {side} pricing_components must have unique pricing_id + charge_id")
            result[key] = component
        return result

    before_components = indexed(before_model, "old")
    after_components = indexed(after_model, "new")
    removed = sorted(set(before_components) - set(after_components))
    if removed:
        pricing_id, charge_id = removed[0]
        fail(
            f"Unsupported component semantic change for {label}: component removed "
            f"({pricing_id}, {charge_id})"
        )
    added = sorted(set(after_components) - set(before_components))
    if added:
        pricing_id, charge_id = added[0]
        fail(
            f"Unsupported component semantic change for {label}: component added "
            f"({pricing_id}, {charge_id})"
        )

    non_semantic_fields = {"source_refs", "verification_status"}
    handled_fields = {
        "pricing_id",
        "charge_id",
        "component",
        "condition",
        "amount",
        *non_semantic_fields,
    }
    changes = []
    for key in sorted(before_components):
        old_component = before_components[key]
        new_component = after_components[key]
        if old_component.get("component") != new_component.get("component"):
            fail(
                f"Unsupported component semantic change for {label}: component identity changed for {key[1]} "
                f"from {old_component.get('component')!r} to {new_component.get('component')!r}"
            )
        if old_component.get("condition") != new_component.get("condition"):
            fail(
                f"Unsupported component semantic change for {label}: condition changed for {key[1]}; "
                "add explicit event semantics"
            )
        semantic_fields = sorted((set(old_component) | set(new_component)) - handled_fields)
        for field in semantic_fields:
            old_value = old_component.get(field)
            new_value = new_component.get(field)
            if old_value != new_value:
                fail(
                    f"Unsupported component semantic change for {label}: {field} changed for {key[1]} "
                    f"from {old_value!r} to {new_value!r}"
                )
        old_amount = normalized_component_amount(old_component.get("amount"), f"{label} old {key[1]}.amount")
        new_amount = normalized_component_amount(new_component.get("amount"), f"{label} new {key[1]}.amount")
        if old_amount == new_amount:
            continue
        changes.append({
            "pricing_id": key[0],
            "charge_id": key[1],
            "component": new_component["component"],
            "old_amount": old_amount,
            "new_amount": new_amount,
            "condition": deepcopy(new_component["condition"]),
        })
    return changes


def comparable_time_pricing(value: dict[str, Any] | None) -> dict[str, Any] | None:
    if value is None:
        return None
    comparable = deepcopy(value)
    comparable.pop("schedule_accessed_at", None)
    comparable.pop("schedule_verified_at", None)
    return comparable


def official_announcement_url(model: dict[str, Any]) -> str | None:
    urls = model.get("official_source_urls") or []
    return next(
        (url for url in urls if "/updates/" in url),
        next((url for url in urls if "/news/" in url), None),
    )


def lifecycle_source_urls(model: dict[str, Any]) -> tuple[str, str | None]:
    urls = model.get("official_source_urls") or []
    primary = next(
        (url for url in urls if "/deprecations" in url),
        next((url for url in urls if "/changelog" in url), model["official_source_url"]),
    )
    announcement = next(
        (url for url in urls if "/changelog" in url and url != primary),
        next((url for url in urls if url != primary and url != model["official_source_url"]), None),
    )
    return primary, announcement


def load_snapshot(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    models = {}
    for model in data.get("models", []):
        key = (model.get("provider_id"), model.get("model_id"))
        if not all(key):
            fail(f"{repo_relative(path)} contains a model without provider_id/model_id")
        if key in models:
            fail(f"{repo_relative(path)} contains duplicate model {key[0]}/{key[1]}")
        models[key] = model
    return models


def expected_change_type(
    old_prices: dict[str, Any],
    new_prices: dict[str, Any],
    component_changes: list[dict[str, Any]] | None = None,
    temporal_changed: bool = False,
) -> str:
    if temporal_changed:
        return "temporal_price_schedule_update"
    input_changed = old_prices["input"] != new_prices["input"]
    output_changed = old_prices["output"] != new_prices["output"]
    cached_changed = old_prices["cached_input"] != new_prices["cached_input"]
    if input_changed or output_changed:
        return "price_update"
    if cached_changed and old_prices["cached_input"] is None and new_prices["cached_input"] is not None:
        return "cached_price_added"
    if cached_changed and old_prices["cached_input"] is not None and new_prices["cached_input"] is None:
        return "cached_price_removed"
    if component_changes:
        return "component_price_update"
    fail("old_prices and new_prices must differ")


def infer_change_type(
    old_prices: dict[str, Any],
    new_prices: dict[str, Any],
    component_changes: list[dict[str, Any]] | None = None,
    temporal_changed: bool = False,
) -> str:
    return expected_change_type(old_prices, new_prices, component_changes, temporal_changed)


def canonical_dedupe_payload(event: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "provider_id": event["provider_id"],
        "model_id": event["model_id"],
        "change_type": event["change_type"],
        "old_prices": event["old_prices"],
        "new_prices": event["new_prices"],
        "unit": event["unit"],
        "currency": event["currency"],
    }
    if event.get("component_changes"):
        payload["component_changes"] = event["component_changes"]
    if event.get("change_type") == "successor_transition":
        payload["predecessor_model_id"] = event["predecessor_model_id"]
        payload["successor_model_id"] = event["successor_model_id"]
        payload["component_comparisons"] = event["component_comparisons"]
    if event.get("change_type") == "scheduled_price_change":
        # Two announcements of the same new prices for different dates are different events.
        payload["effective_from"] = event["effective_from"]
    if "old_time_pricing" in event or "new_time_pricing" in event:
        payload["old_time_pricing"] = event.get("old_time_pricing")
        payload["new_time_pricing"] = event.get("new_time_pricing")
    if "old_status" in event or "new_status" in event:
        payload["old_status"] = event.get("old_status")
        payload["new_status"] = event.get("new_status")
        payload["old_lifecycle"] = event.get("old_lifecycle")
        payload["new_lifecycle"] = event.get("new_lifecycle")
    return payload


def build_dedupe_key(event: dict[str, Any]) -> str:
    payload = json.dumps(canonical_dedupe_payload(event), sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_event_id(event: dict[str, Any]) -> str:
    short_hash = event["dedupe_key"].split(":", 1)[1][:12]
    return f"{event['provider_id']}:{event['model_id']}:{event['change_type']}:{short_hash}"


def load_successor_transitions(path: Path = SUCCESSOR_TRANSITIONS_PATH) -> list[dict[str, Any]]:
    mappings = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(mappings, list):
        fail("successor transition mapping must be an array")
    seen: set[tuple[str, str, str]] = set()
    for mapping in mappings:
        required = {
            "provider_id", "predecessor_model_id", "successor_model_id", "effective_from",
            "verified_at", "source_refs", "claims", "introduced_components", "notes",
        }
        if not isinstance(mapping, dict) or set(mapping) != required:
            fail("successor transition mapping has unsupported or missing fields")
        identity = (mapping["provider_id"], mapping["predecessor_model_id"], mapping["successor_model_id"])
        if identity in seen:
            fail(f"duplicate successor transition mapping {identity}")
        seen.add(identity)
        if identity[1] == identity[2]:
            fail("successor transition must reference two distinct model IDs")
        if not mapping["source_refs"] or not all(valid_https_url(url) for url in mapping["source_refs"]):
            fail(f"successor transition {identity} requires HTTPS source_refs")
    return mappings


def standard_short_charges(model: dict[str, Any]) -> dict[str, str]:
    record = next(
        (
            item for item in model.get("price_records", [])
            if item.get("processing_mode") == "standard"
            and item.get("context_class") == "short"
            and item.get("pricing_status") == "current"
        ),
        None,
    )
    if record:
        return {
            charge["component"]: normalized_component_amount(charge["amount"], charge["id"])
            for charge in record["charges"]
            if charge.get("unit") == "per_1m_tokens" and charge.get("modality") == "text"
        }
    pricing = model["pricing"]
    result = {}
    for component, field in (
        ("input", "input"), ("cached_input", "cached_input"),
        ("cache_write", "cache_write"), ("cache_write_1h", "cache_write_1h"),
        ("output", "output"),
    ):
        value = pricing.get(field)
        if value is not None:
            result[component] = normalized_component_amount(str(value), f"{model['model_id']}.{field}")
    return result


def current_mode_charges(model: dict[str, Any], mode: str, context: str) -> dict[str, str]:
    record = next(
        (
            item for item in model.get("price_records", [])
            if item.get("processing_mode") == mode
            and item.get("context_class") == context
            and item.get("pricing_status") == "current"
        ),
        None,
    )
    if record is None:
        return {}
    return {
        charge["component"]: normalized_component_amount(charge["amount"], charge["id"])
        for charge in record["charges"]
        if charge.get("unit") == "per_1m_tokens" and charge.get("modality") == "text"
    }


def predecessor_amount(charges: dict[str, str], component: str) -> str | None:
    aliases = {
        "cache_read": ("cache_read", "cached_input"),
        "cached_input": ("cached_input", "cache_read"),
        "cache_write_5m": ("cache_write_5m", "cache_write"),
        "cache_write": ("cache_write", "cache_write_5m"),
    }
    return next((charges[key] for key in aliases.get(component, (component,)) if key in charges), None)


def successor_transition_event(
    mapping: dict[str, Any],
    before_models: dict[tuple[str, str], dict[str, Any]],
    after_models: dict[tuple[str, str], dict[str, Any]],
    before_rel: str,
    after_rel: str,
    detected_at: str,
) -> dict[str, Any] | None:
    provider = mapping["provider_id"]
    predecessor_key = (provider, mapping["predecessor_model_id"])
    successor_key = (provider, mapping["successor_model_id"])
    if successor_key in before_models or successor_key not in after_models:
        return None
    if predecessor_key not in before_models or predecessor_key not in after_models:
        fail(f"successor mapping predecessor is missing: {predecessor_key}")
    before_predecessor = before_models[predecessor_key]
    after_predecessor = after_models[predecessor_key]
    for field in ("pricing", "status", "lifecycle", "aliases", "effective_from"):
        if before_predecessor.get(field) != after_predecessor.get(field):
            fail(f"predecessor invariant changed for {provider}/{mapping['predecessor_model_id']}: {field}")
    successor = after_models[successor_key]
    old_charges = standard_short_charges(after_predecessor)
    new_charges = standard_short_charges(successor)
    comparisons = []
    for component, new_amount in new_charges.items():
        old_amount = predecessor_amount(old_charges, component)
        if old_amount is None or old_amount == new_amount:
            continue
        display_component = "cache_read" if provider == "anthropic" and component == "cached_input" else component
        comparisons.append({
            "component": display_component,
            "processing_mode": "standard",
            "context_class": "short",
            "relation": "changed",
            "old_amount": old_amount,
            "new_amount": new_amount,
            "unit": "per_1m_tokens",
            "currency": "USD",
        })
    for introduced in mapping["introduced_components"]:
        charges = current_mode_charges(successor, introduced["processing_mode"], introduced["context_class"])
        for component in introduced["components"]:
            if component not in charges:
                fail(f"introduced successor component is missing from canonical: {successor_key} {component}")
            comparisons.append({
                "component": component,
                "processing_mode": introduced["processing_mode"],
                "context_class": introduced["context_class"],
                "relation": "introduced",
                "old_amount": None,
                "new_amount": charges[component],
                "unit": "per_1m_tokens",
                "currency": "USD",
            })
    if not comparisons:
        fail(f"successor transition has no derived comparisons: {successor_key}")
    event = {
        "schema_version": SCHEMA_VERSION,
        "event_id": "",
        "provider_id": provider,
        "model_id": mapping["successor_model_id"],
        "predecessor_model_id": mapping["predecessor_model_id"],
        "successor_model_id": mapping["successor_model_id"],
        "change_type": "successor_transition",
        "old_prices": normalize_prices(after_predecessor["pricing"], "successor predecessor pricing"),
        "new_prices": normalize_prices(successor["pricing"], "successor pricing"),
        "component_comparisons": comparisons,
        "claims": deepcopy(mapping["claims"]),
        "source_refs": deepcopy(mapping["source_refs"]),
        "unit": "1M tokens",
        "currency": "USD",
        "effective_from": mapping["effective_from"],
        "detected_at": detected_at,
        "verified_at": mapping["verified_at"],
        "date_basis": "provider_announced",
        "official_source_url": mapping["source_refs"][0],
        "announcement_url": mapping["source_refs"][0],
        "source_snapshot_before": before_rel,
        "source_snapshot_after": after_rel,
        "dedupe_key": "",
        "notes": mapping["notes"],
    }
    event["dedupe_key"] = build_dedupe_key(event)
    event["event_id"] = build_event_id(event)
    return event


def lifecycle_event(
    before_model: dict[str, Any] | None,
    after_model: dict[str, Any],
    before_rel: str,
    after_rel: str,
    detected_at: str,
    change_type: str,
) -> dict[str, Any]:
    after_pricing = after_model["pricing"]
    effective_from = after_model.get("effective_from")
    official_source_url = after_model["official_source_url"]
    announcement_url = next(
        (url for url in after_model.get("official_source_urls", []) if url != official_source_url),
        None,
    )
    if change_type == "lifecycle_update":
        lifecycle = after_model.get("lifecycle") or {}
        official_source_url, announcement_url = lifecycle_source_urls(after_model)
        effective_from = (
            (lifecycle.get("scheduled_transition") or {}).get("effective_from")
            or (lifecycle.get("retirement_date") if after_model.get("status") == "retired" else None)
            or lifecycle.get("deprecation_date")
            or effective_from
        )
    event = {
        "schema_version": SCHEMA_VERSION,
        "event_id": "",
        "provider_id": after_model["provider_id"],
        "model_id": after_model["model_id"],
        "change_type": change_type,
        "old_prices": (
            normalize_prices(before_model["pricing"], "old pricing")
            if before_model
            else {field: None for field in PRICE_EVENT_FIELDS}
        ),
        "new_prices": normalize_prices(after_pricing, "new pricing"),
        "old_status": before_model.get("status") if before_model else None,
        "new_status": after_model.get("status"),
        "old_lifecycle": deepcopy(before_model.get("lifecycle")) if before_model else None,
        "new_lifecycle": deepcopy(after_model.get("lifecycle")),
        "unit": after_pricing.get("unit"),
        "currency": after_pricing.get("currency"),
        "effective_from": effective_from,
        "detected_at": detected_at,
        "verified_at": timestamp_to_date(after_model["last_verified_at"], "last_verified_at"),
        "date_basis": "provider_announced" if effective_from else "first_observed",
        "official_source_url": official_source_url,
        "announcement_url": announcement_url,
        "source_snapshot_before": before_rel,
        "source_snapshot_after": after_rel,
        "dedupe_key": "",
        "notes": after_model.get("notes", ""),
    }
    event["dedupe_key"] = build_dedupe_key(event)
    event["event_id"] = build_event_id(event)
    return event


def newly_observed_lifecycle_event(
    after_model: dict[str, Any],
    before_rel: str,
    after_rel: str,
    detected_at: str,
) -> dict[str, Any]:
    """Record lifecycle truth without misclassifying a historical model as newly launched."""
    event = lifecycle_event(None, after_model, before_rel, after_rel, detected_at, "lifecycle_update")
    event["old_status"] = None
    event["notes"] = (
        "The model was absent from the before snapshot. This late-discovered lifecycle fact "
        "does not imply a model launch or a previous active state. " + after_model.get("notes", "")
    ).strip()
    event["dedupe_key"] = build_dedupe_key(event)
    event["event_id"] = build_event_id(event)
    return event


def redirect_billing_schedule_event(
    before_model: dict[str, Any],
    after_model: dict[str, Any],
    billing_model: dict[str, Any],
    before_rel: str,
    after_rel: str,
    detected_at: str,
) -> dict[str, Any] | None:
    """Describe an alias billing transition without replacing its native historical schedule."""
    transition = (after_model.get("lifecycle") or {}).get("scheduled_transition") or {}
    if transition.get("billing_source") != "redirect_target":
        return None
    old_time_pricing = before_model.get("time_pricing")
    new_time_pricing = billing_model.get("time_pricing")
    if (
        old_time_pricing is None
        or new_time_pricing is None
        or comparable_time_pricing(old_time_pricing) == comparable_time_pricing(new_time_pricing)
    ):
        return None
    old_prices = normalize_prices(before_model["pricing"], "redirect billing old pricing")
    new_prices = normalize_prices(billing_model["pricing"], "redirect billing new pricing")
    event = {
        "schema_version": SCHEMA_VERSION,
        "event_id": "",
        "provider_id": after_model["provider_id"],
        "model_id": after_model["model_id"],
        "change_type": "temporal_price_schedule_update",
        "old_prices": old_prices,
        "new_prices": new_prices,
        "old_time_pricing": deepcopy(old_time_pricing),
        "new_time_pricing": deepcopy(new_time_pricing),
        "old_status": before_model.get("status"),
        "new_status": after_model.get("status"),
        "old_lifecycle": deepcopy(before_model.get("lifecycle")),
        "new_lifecycle": deepcopy(after_model.get("lifecycle")),
        "unit": billing_model["pricing"].get("unit"),
        "currency": billing_model["pricing"].get("currency"),
        "effective_from": new_time_pricing.get("rate_effective_from") or transition.get("effective_from"),
        "detected_at": detected_at,
        "verified_at": timestamp_to_date(after_model["last_verified_at"], "last_verified_at"),
        "date_basis": "official_changelog",
        "official_source_url": billing_model["official_source_url"],
        "announcement_url": official_announcement_url(after_model),
        "source_snapshot_before": before_rel,
        "source_snapshot_after": after_rel,
        "dedupe_key": "",
        "notes": (
            "The legacy model name now follows the published pricing schedule of its redirect billing target, "
            f"{transition['billing_model_id']}, effective at "
            f"{new_time_pricing.get('rate_effective_from') or transition.get('effective_from')}. "
            "These are redirected-billing rates, not a new native price release for the retired model."
        ),
    }
    event["dedupe_key"] = build_dedupe_key(event)
    event["event_id"] = build_event_id(event)
    return event


def record_scalar_prices(record: dict[str, Any]) -> dict[str, int | float | None] | None:
    """input/cached_input/output of one price record, or None when it is not a plain text-token record."""
    charges = record.get("charges") or []
    per_token = [charge for charge in charges if charge.get("unit") == "per_1m_tokens"]
    if any(charge.get("modality") != "text" for charge in per_token):
        # Audio-output models (TTS) keep audio rates outside the scalar triple; a triple would show
        # only half of their scheduled change.
        return None
    prices: dict[str, int | float | None] = {field: None for field in PRICE_EVENT_FIELDS}
    for field in PRICE_EVENT_FIELDS:
        matches = [charge for charge in per_token if charge.get("component") == field]
        if len(matches) > 1:
            return None
        if matches:
            prices[field] = normalized_price(float(Decimal(str(matches[0]["amount"]))), f"{record.get('id')}.{field}")
    return prices


def scheduled_price_changes(model: dict[str, Any] | None) -> dict[tuple[str, str], dict[str, Any]]:
    """Future price records of the model's calculation-default mode, keyed by (effective_from, new prices).

    The key leaves out record IDs and verification timestamps so a re-verify or an ID rename of the
    same announced schedule is not a new announcement.
    """
    if model is None or (model.get("pricing") or {}).get("unit") != "1M tokens":
        return {}
    records = model.get("price_records") or []
    default = next(
        (record for record in records if record.get("pricing_status") == "current" and record.get("calculation_default")),
        None,
    )
    if default is None:
        return {}
    selector = (default.get("processing_mode"), default.get("context_class"), default.get("prompt_token_threshold"))
    result: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        if record.get("pricing_status") != "future" or not record.get("effective_from"):
            continue
        if (record.get("processing_mode"), record.get("context_class"), record.get("prompt_token_threshold")) != selector:
            continue
        prices = record_scalar_prices(record)
        if prices is None or all(value is None for value in prices.values()):
            continue
        key = (record["effective_from"], json.dumps(prices, sort_keys=True))
        result[key] = {"record": record, "prices": prices}
    return result


def scheduled_price_change_event(
    after_model: dict[str, Any],
    scheduled: dict[str, Any],
    before_rel: str,
    after_rel: str,
    detected_at: str,
) -> dict[str, Any] | None:
    record = scheduled["record"]
    old_prices = normalize_prices(after_model["pricing"], "scheduled old pricing")
    if old_prices == scheduled["prices"] or record["effective_from"][:10] <= detected_at:
        return None
    refs = record.get("source_refs") or []
    official_source_url = after_model["official_source_url"] if not refs or after_model["official_source_url"] in refs else refs[0]
    announcement_url = next(
        (url for url in refs if url != official_source_url and any(part in url for part in ("/changelog", "/news/", "/updates/", "/blog/"))),
        None,
    )
    mode = record.get("processing_mode") or "standard"
    event = {
        "schema_version": SCHEMA_VERSION,
        "event_id": "",
        "provider_id": after_model["provider_id"],
        "model_id": after_model["model_id"],
        "change_type": "scheduled_price_change",
        "old_prices": old_prices,
        "new_prices": scheduled["prices"],
        "unit": after_model["pricing"].get("unit"),
        "currency": after_model["pricing"].get("currency"),
        "effective_from": record["effective_from"],
        "detected_at": detected_at,
        "verified_at": timestamp_to_date(after_model["last_verified_at"], "last_verified_at"),
        "date_basis": "provider_announced",
        "official_source_url": official_source_url,
        "announcement_url": announcement_url,
        "source_snapshot_before": before_rel,
        "source_snapshot_after": after_rel,
        "dedupe_key": "",
        "notes": (
            f"The official pricing source lists new {mode} rates for {after_model.get('display_name') or after_model['model_id']} "
            f"effective {record['effective_from']}; the current rates apply until then. This announces a future price; "
            "it is not an applied price change."
        ),
    }
    if event["verified_at"] < detected_at:
        event["verified_at"] = detected_at
    event["dedupe_key"] = build_dedupe_key(event)
    event["event_id"] = build_event_id(event)
    return event


def scheduled_events_for_pair(
    before_model: dict[str, Any] | None,
    after_model: dict[str, Any],
    before_rel: str,
    after_rel: str,
    detected_at: str,
) -> list[dict[str, Any]]:
    if after_model.get("lifecycle_conflict") or after_model.get("status") in {"deprecated", "retired"}:
        return []
    before_schedule = scheduled_price_changes(before_model)
    events = []
    for key, scheduled in sorted(scheduled_price_changes(after_model).items()):
        if key in before_schedule:
            continue
        event = scheduled_price_change_event(after_model, scheduled, before_rel, after_rel, detected_at)
        if event is not None:
            events.append(event)
    return events


def generate_events(before: Path, after: Path, provider_id: str | None = None, model_ids: set[str] | None = None) -> list[dict[str, Any]]:
    all_before_models = load_snapshot(before)
    all_after_models = load_snapshot(after)
    before_models = all_before_models
    after_models = all_after_models
    if provider_id:
        before_models = {key: value for key, value in before_models.items() if key[0] == provider_id}
        after_models = {key: value for key, value in after_models.items() if key[0] == provider_id}
    if model_ids is not None:
        before_models = {key: value for key, value in before_models.items() if key[1] in model_ids}
        after_models = {key: value for key, value in after_models.items() if key[1] in model_ids}
    # Cloud platform listings (Claude on Bedrock, ...) repeat another provider's model; the feed
    # tracks providers' own launches and prices only.
    before_models = {key: value for key, value in before_models.items() if not value.get("hosted_model")}
    after_models = {key: value for key, value in after_models.items() if not value.get("hosted_model")}
    detected_at = snapshot_date(after)
    before_rel = repo_relative(before)
    after_rel = repo_relative(after)
    events: list[dict[str, Any]] = []

    for key in sorted(set(after_models) - set(before_models)):
        after_model = after_models[key]
        if after_model.get("lifecycle_conflict"):
            continue
        lifecycle = after_model.get("lifecycle") or {}
        lifecycle_date = (
            lifecycle.get("retirement_date") if after_model.get("status") == "retired"
            else lifecycle.get("deprecation_date")
        )
        if after_model.get("status") in {"deprecated", "retired"} and lifecycle_date and lifecycle_date <= detected_at:
            events.append(newly_observed_lifecycle_event(after_model, before_rel, after_rel, detected_at))
        elif (after_model.get("pricing") or {}).get("unit") != "1M tokens":
            # model_added events carry per-1M-token prices; voice, OCR and TTS models priced per
            # minute, page or character have no token unit and no model_added representation.
            continue
        elif after_model.get("model_category") == "embedding":
            # The event feed tracks LLM launches; embedding models are first tracked long after
            # release, so a model_added row would date them to the snapshot. Price updates still emit.
            continue
        else:
            events.append(
                lifecycle_event(None, after_model, before_rel, after_rel, detected_at, "model_added")
            )
        events.extend(scheduled_events_for_pair(None, after_model, before_rel, after_rel, detected_at))

    for mapping in load_successor_transitions():
        if model_ids is not None and mapping["successor_model_id"] not in model_ids:
            continue
        if provider_id and mapping["provider_id"] != provider_id:
            continue
        transition_event = successor_transition_event(
            mapping, all_before_models, all_after_models, before_rel, after_rel, detected_at
        )
        if transition_event is not None:
            events.append(transition_event)

    for key in sorted(set(before_models) & set(after_models)):
        before_model = before_models[key]
        after_model = after_models[key]
        lifecycle_changed = not after_model.get("lifecycle_conflict") and (
            before_model.get("status") != after_model.get("status")
            or before_model.get("lifecycle") != after_model.get("lifecycle")
        )
        before_pricing = before_model["pricing"]
        after_pricing = after_model["pricing"]
        old_prices = normalize_prices(before_pricing, f"{key[0]}/{key[1]} old")
        new_prices = normalize_prices(after_pricing, f"{key[0]}/{key[1]} new")
        component_changes = (
            []
            if before_model.get("pricing_components", []) == after_model.get("pricing_components", []) and before_model.get("price_records", []) == after_model.get("price_records", [])
            else component_price_changes(before_model, after_model, f"{key[0]}/{key[1]}")
        )
        old_time_pricing = before_model.get("time_pricing")
        new_time_pricing = after_model.get("time_pricing")
        temporal_changed = comparable_time_pricing(old_time_pricing) != comparable_time_pricing(new_time_pricing)
        unit = after_pricing.get("unit")
        currency = after_pricing.get("currency")
        pricing_changed = old_prices != new_prices or bool(component_changes) or temporal_changed
        events.extend(scheduled_events_for_pair(before_model, after_model, before_rel, after_rel, detected_at))
        if not pricing_changed and not lifecycle_changed:
            continue
        if before_pricing.get("unit") != unit:
            fail(f"{key[0]}/{key[1]} unit changed; add explicit event semantics before generating")
        if before_pricing.get("currency") != currency:
            fail(f"{key[0]}/{key[1]} currency changed; add explicit event semantics before generating")
        if not pricing_changed:
            events.append(
                lifecycle_event(before_model, after_model, before_rel, after_rel, detected_at, "lifecycle_update")
            )
            transition = (after_model.get("lifecycle") or {}).get("scheduled_transition") or {}
            billing_model_id = transition.get("billing_model_id")
            billing_model = after_models.get((key[0], billing_model_id)) if billing_model_id else None
            if billing_model is not None:
                redirect_event = redirect_billing_schedule_event(
                    before_model,
                    after_model,
                    billing_model,
                    before_rel,
                    after_rel,
                    detected_at,
                )
                if redirect_event is not None:
                    events.append(redirect_event)
            continue
        event = {
            "schema_version": SCHEMA_VERSION,
            "event_id": "",
            "provider_id": key[0],
            "model_id": key[1],
            "change_type": infer_change_type(old_prices, new_prices, component_changes, temporal_changed),
            "old_prices": old_prices,
            "new_prices": new_prices,
            "unit": unit,
            "currency": currency,
            "effective_from": None,
            "detected_at": detected_at,
            "verified_at": timestamp_to_date(after_model["last_verified_at"], f"{key[0]}/{key[1]}.last_verified_at"),
            "date_basis": "first_observed",
            "official_source_url": after_model["official_source_url"],
            "announcement_url": None,
            "source_snapshot_before": before_rel,
            "source_snapshot_after": after_rel,
            "dedupe_key": "",
            "notes": "Effective date was not published by the provider in the source used for this event.",
        }
        took_effect = next(
            (
                scheduled for (effective_from, _), scheduled in sorted(scheduled_price_changes(before_model).items())
                if scheduled["prices"] == new_prices and effective_from[:10] <= detected_at
            ),
            None,
        ) if event["change_type"] == "price_update" else None
        if took_effect is not None:
            # A previously announced schedule took effect: keep the provider's date, not the snapshot date.
            event["effective_from"] = took_effect["record"]["effective_from"]
            event["date_basis"] = "provider_announced"
            event["notes"] = (
                "The provider announced these rates in advance; they took effect on "
                f"{event['effective_from']} as scheduled."
            )
        if component_changes:
            event["component_changes"] = component_changes
            if after_model.get("price_change_evidence"):
                evidence = after_model["price_change_evidence"]
                event["effective_from"] = evidence["effective_from"]
                event["announcement_url"] = evidence["url"]
                event["date_basis"] = "provider_announced"
                event["notes"] = evidence["claim"]
        if temporal_changed:
            event["old_time_pricing"] = deepcopy(old_time_pricing)
            event["new_time_pricing"] = deepcopy(new_time_pricing)
            event["effective_from"] = (new_time_pricing or {}).get("rate_effective_from")
            event["date_basis"] = "official_changelog"
            event["announcement_url"] = official_announcement_url(after_model)
            event["notes"] = (
                "The provider announced the new Peak and Off-peak price rates effective at "
                f"{event['effective_from']}. The weekday-only schedule is verified from the current "
                "official pricing page, but its original effective date is not specified."
            )
            if lifecycle_changed:
                event["old_status"] = before_model.get("status")
                event["new_status"] = after_model.get("status")
                event["old_lifecycle"] = deepcopy(before_model.get("lifecycle"))
                event["new_lifecycle"] = deepcopy(after_model.get("lifecycle"))
                transition = (after_model.get("lifecycle") or {}).get("scheduled_transition") or {}
                if transition.get("billing_source") == "redirect_target" and transition.get("billing_model_id"):
                    event["notes"] = (
                        "The legacy model name now follows the published pricing schedule of its redirect billing "
                        f"target, {transition['billing_model_id']}, effective at {event['effective_from']}. "
                        "These are redirected-billing rates, not a new native price release for the retired model."
                    )
        event["dedupe_key"] = build_dedupe_key(event)
        event["event_id"] = build_event_id(event)
        events.append(event)
        if lifecycle_changed:
            events.append(
                lifecycle_event(before_model, after_model, before_rel, after_rel, detected_at, "lifecycle_update")
            )

    return sorted(events, key=lambda item: (item["provider_id"], item["model_id"], item["dedupe_key"]))


def load_events(path: Path = EVENTS_PATH) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip():
            event = json.loads(line)
            validate_event(event, path, line_number)
            events.append(event)
    validate_unique_events(events)
    return events


def merge_event(existing: dict[str, Any], generated: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(generated)
    for field in ("event_id", "effective_from", "date_basis", "announcement_url", "notes", "verified_at", "official_source_url"):
        value = existing.get(field)
        if value not in (None, ""):
            merged[field] = value
    return merged


def lifecycle_notice_key(event: dict[str, Any]) -> tuple[str, str, str] | None:
    if event.get("change_type") != "lifecycle_update" or not event.get("effective_from"):
        return None
    return event["provider_id"], event["model_id"], event["effective_from"][:10]


def merge_events(existing: list[dict[str, Any]], generated: list[dict[str, Any]]) -> list[dict[str, Any]]:
    existing_by_key = {event["dedupe_key"]: event for event in existing}
    regenerated_scopes = {
        (
            event["provider_id"],
            event["model_id"],
            event["detected_at"],
            event["source_snapshot_before"],
            event["source_snapshot_after"],
        )
        for event in generated
    }
    by_key = {
        event["dedupe_key"]: event
        for event in existing
        if (
            event["provider_id"],
            event["model_id"],
            event["detected_at"],
            event["source_snapshot_before"],
            event["source_snapshot_after"],
        ) not in regenerated_scopes
    }
    # One lifecycle notice per model and date: the Website anchors its notices that way. A later status step on a
    # date an earlier event already announced (deprecated to retired on the announced shutdown date) adds none.
    announced = {lifecycle_notice_key(event) for event in by_key.values()} - {None}
    for event in generated:
        current = existing_by_key.get(event["dedupe_key"])
        if current is None and lifecycle_notice_key(event) in announced:
            continue
        by_key[event["dedupe_key"]] = merge_event(current, event) if current else event
    merged = sorted(by_key.values(), key=lambda item: (item["provider_id"], item["model_id"], item["dedupe_key"]))
    validate_unique_events(merged)
    return merged


def write_events(events: list[dict[str, Any]], path: Path = EVENTS_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(event, sort_keys=True, separators=(",", ":")) for event in events]
    tmp_path = path.with_name(f".{path.name}.tmp")
    tmp_path.write_text(
        "\n".join(lines) + ("\n" if lines else ""),
        encoding="utf-8",
        newline="\n",
    )
    os.replace(tmp_path, path)


def validate_price_triple(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        fail(f"{field} must be an object")
    extra = set(value) - set(PRICE_EVENT_FIELDS)
    missing = set(PRICE_EVENT_FIELDS) - set(value)
    if extra or missing:
        fail(f"{field} must contain exactly {PRICE_EVENT_FIELDS}")
    return {key: normalized_price(value[key], f"{field}.{key}") for key in PRICE_EVENT_FIELDS}


def validate_component_changes(value: Any) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list) or not value:
        fail("component_changes must be a non-empty array when present")
    normalized = []
    seen = set()
    required = {"pricing_id", "charge_id", "component", "old_amount", "new_amount", "condition"}
    for index, change in enumerate(value):
        if not isinstance(change, dict) or set(change) != required:
            fail(f"component_changes[{index}] must contain exactly {sorted(required)}")
        identity = (change["pricing_id"], change["charge_id"])
        if not all(isinstance(item, str) and item for item in identity) or identity in seen:
            fail("component_changes must have unique non-empty pricing_id + charge_id")
        seen.add(identity)
        if not isinstance(change["component"], str) or not change["component"]:
            fail(f"component_changes[{index}].component must be non-empty")
        old_amount = normalized_component_amount(change["old_amount"], f"component_changes[{index}].old_amount")
        new_amount = normalized_component_amount(change["new_amount"], f"component_changes[{index}].new_amount")
        if old_amount == new_amount:
            fail(f"component_changes[{index}] amounts must differ")
        if not isinstance(change["condition"], dict):
            fail(f"component_changes[{index}].condition must be an object")
        normalized.append({**change, "old_amount": old_amount, "new_amount": new_amount})
    return normalized


def validate_component_comparisons(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        fail("component_comparisons must be a non-empty array")
    normalized = []
    seen = set()
    required = {"component", "processing_mode", "context_class", "relation", "old_amount", "new_amount", "unit", "currency"}
    for index, comparison in enumerate(value):
        if not isinstance(comparison, dict) or set(comparison) != required:
            fail(f"component_comparisons[{index}] has unsupported or missing fields")
        identity = (comparison["processing_mode"], comparison["context_class"], comparison["component"])
        if identity in seen:
            fail("component_comparisons identities must be unique")
        seen.add(identity)
        relation = comparison["relation"]
        old_amount = comparison["old_amount"]
        new_amount = comparison["new_amount"]
        if old_amount is not None:
            old_amount = normalized_component_amount(old_amount, f"component_comparisons[{index}].old_amount")
        if new_amount is not None:
            new_amount = normalized_component_amount(new_amount, f"component_comparisons[{index}].new_amount")
        if relation == "changed" and (old_amount is None or new_amount is None or old_amount == "0" or old_amount == new_amount):
            fail("changed comparison requires distinct present amounts and old_amount > 0")
        if relation == "introduced" and (old_amount is not None or new_amount is None):
            fail("introduced comparison requires null old_amount and present new_amount")
        if relation == "removed" and (old_amount is None or new_amount is not None):
            fail("removed comparison requires present old_amount and null new_amount")
        if comparison["unit"] != "per_1m_tokens" or comparison["currency"] != "USD":
            fail("component comparison unit/currency must be per_1m_tokens/USD")
        normalized.append({**comparison, "old_amount": old_amount, "new_amount": new_amount})
    return normalized


def valid_https_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    parsed = urlparse(value)
    return parsed.scheme == "https" and bool(parsed.netloc)


def resolve_source_snapshot(raw_path: Any, field: str) -> Path:
    if not isinstance(raw_path, str) or not raw_path:
        fail(f"{field} must be a repository-relative path")
    source_path = Path(raw_path)
    if source_path.is_absolute():
        fail(f"{field} must be a repository-relative path")
    resolved = (ROOT / source_path).resolve()
    try:
        resolved.relative_to(ROOT)
    except ValueError:
        fail(f"{field} must stay within the repository")
    if not resolved.exists():
        fail(f"{field} does not exist: {raw_path}")
    return resolved


def ensure_source_snapshots_tracked(*paths: Path) -> None:
    for path in paths:
        resolved = path.resolve()
        try:
            relative = resolved.relative_to(ROOT).as_posix()
        except ValueError:
            fail(f"source snapshot must stay within the repository: {path}")
        result = subprocess.run(
            ["git", "ls-files", "--error-unmatch", "--", relative],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            fail(f"source snapshot must be tracked by Git before event generation: {relative}")


def validate_event(event: dict[str, Any], path: Path | None = None, line_number: int | None = None) -> None:
    location = f"{path}:{line_number}: " if path and line_number else ""
    try:
        if event.get("schema_version") != SCHEMA_VERSION:
            fail("schema_version must be 1.0")
        for field in ("event_id", "provider_id", "model_id", "dedupe_key"):
            if not event.get(field):
                fail(f"{field} must be non-empty")
        if event.get("change_type") not in CHANGE_TYPES:
            fail(f"unsupported change_type {event.get('change_type')}")
        old_prices = validate_price_triple(event.get("old_prices"), "old_prices")
        new_prices = validate_price_triple(event.get("new_prices"), "new_prices")
        component_changes = validate_component_changes(event.get("component_changes"))
        old_time_pricing = event.get("old_time_pricing")
        new_time_pricing = event.get("new_time_pricing")
        if old_time_pricing is not None and not isinstance(old_time_pricing, dict):
            fail("old_time_pricing must be an object or null")
        if new_time_pricing is not None and not isinstance(new_time_pricing, dict):
            fail("new_time_pricing must be an object or null")
        temporal_changed = ("old_time_pricing" in event or "new_time_pricing" in event) and old_time_pricing != new_time_pricing
        lifecycle_changed = (
            event.get("old_status") != event.get("new_status")
            or event.get("old_lifecycle") != event.get("new_lifecycle")
        )
        if event.get("change_type") == "model_added":
            if event.get("old_status") is not None or event.get("new_status") is None:
                fail("model_added requires null old_status and non-null new_status")
        elif event.get("change_type") == "lifecycle_update":
            if not lifecycle_changed:
                fail("lifecycle_update requires a status or lifecycle delta")
        elif event.get("change_type") == "successor_transition":
            if event.get("model_id") != event.get("successor_model_id"):
                fail("successor_transition model_id must equal successor_model_id")
            if not event.get("predecessor_model_id") or event.get("predecessor_model_id") == event.get("successor_model_id"):
                fail("successor_transition requires distinct predecessor and successor model IDs")
            comparisons = validate_component_comparisons(event.get("component_comparisons"))
            source_refs = event.get("source_refs")
            if not isinstance(source_refs, list) or not source_refs or not all(valid_https_url(url) for url in source_refs):
                fail("successor_transition requires HTTPS source_refs")
            claims = event.get("claims", [])
            if not isinstance(claims, list) or not all(
                isinstance(claim, dict)
                and set(claim) == {"kind", "text", "source_url"}
                and claim["kind"] in {"official_provider_pricing_claim", "official_workload_level_claim"}
                and isinstance(claim["text"], str) and claim["text"]
                and valid_https_url(claim["source_url"])
                for claim in claims
            ):
                fail("successor_transition claims are invalid")
        elif event.get("change_type") == "scheduled_price_change":
            if old_prices == new_prices:
                fail("scheduled_price_change requires new prices that differ from the current prices")
            if event.get("date_basis") != "provider_announced" or not event.get("effective_from"):
                fail("scheduled_price_change requires a provider-announced effective_from")
            if str(event["effective_from"])[:10] <= str(event.get("detected_at")):
                fail("scheduled_price_change effective_from must be later than detected_at")
            if component_changes or "old_time_pricing" in event or "new_time_pricing" in event:
                fail("scheduled_price_change carries only the scalar price triple")
        else:
            if old_prices == new_prices and not component_changes and not temporal_changed:
                fail("old_prices/new_prices, component_changes, or temporal pricing must differ")
            expected_type = expected_change_type(old_prices, new_prices, component_changes, temporal_changed)
            if event.get("change_type") != expected_type:
                fail(f"change_type must be {expected_type} for this price delta")
        if event.get("change_type") == "lifecycle_update":
            if event.get("currency") not in {"USD", None}:
                fail("lifecycle currency must be USD or null")
            if event.get("unit") not in {"1M tokens", None}:
                fail("lifecycle unit must be 1M tokens or null")
        else:
            if event.get("currency") != "USD":
                fail("currency must be USD")
            if event.get("unit") != "1M tokens":
                fail("unit must be 1M tokens")
        effective_from = event.get("effective_from")
        if effective_from:
            if "T" in effective_from:
                datetime.fromisoformat(effective_from.replace("Z", "+00:00"))
            else:
                parse_date(effective_from, "effective_from")
        for field in ("detected_at", "verified_at"):
            parse_date(event.get(field), field)
        if not event.get("detected_at"):
            fail("detected_at is required")
        if not event.get("verified_at"):
            fail("verified_at is required")
        if not valid_https_url(event.get("official_source_url")):
            fail("official_source_url must be an HTTPS URL")
        if event.get("announcement_url") is not None and not valid_https_url(event.get("announcement_url")):
            fail("announcement_url must be null or an HTTPS URL")
        if event.get("date_basis") not in DATE_BASIS_VALUES:
            fail(f"unsupported date_basis {event.get('date_basis')}")
        if event["date_basis"] in {"provider_announced", "official_changelog"} and not event.get("effective_from"):
            fail("announced date_basis requires effective_from")
        if event["date_basis"] == "first_observed" and event.get("effective_from") == event.get("detected_at"):
            fail("first_observed must not auto-copy detected_at into effective_from")
        detected = parsed_date(event["detected_at"], "detected_at")
        verified = parsed_date(event["verified_at"], "verified_at")
        if detected > verified:
            fail("detected_at must not be later than verified_at")
        before_path = resolve_source_snapshot(event.get("source_snapshot_before"), "source_snapshot_before")
        after_path = resolve_source_snapshot(event.get("source_snapshot_after"), "source_snapshot_after")
        if before_path == after_path:
            fail("source snapshots must be different files")
        snapshot_date(before_path)
        snapshot_date(after_path)
        if snapshot_sort_key(before_path.parent.name) >= snapshot_sort_key(after_path.parent.name):
            fail("source_snapshot_before must be earlier than source_snapshot_after")
        expected_key = build_dedupe_key({**event, "old_prices": old_prices, "new_prices": new_prices, "component_changes": component_changes})
        if event["dedupe_key"] != expected_key:
            fail("dedupe_key does not match canonical price-change payload")
        if event["event_id"] != build_event_id({**event, "dedupe_key": expected_key}):
            fail("event_id does not match stable dedupe-derived identity")
    except ValueError as exc:
        raise ValueError(location + str(exc)) from exc


def validate_unique_events(events: list[dict[str, Any]]) -> None:
    seen_event_ids: set[str] = set()
    seen_dedupe_keys: set[str] = set()
    for event in events:
        event_id = event["event_id"]
        dedupe_key = event["dedupe_key"]
        if event_id in seen_event_ids:
            fail(f"duplicate event_id {event_id}")
        if dedupe_key in seen_dedupe_keys:
            fail(f"duplicate dedupe_key {dedupe_key}")
        seen_event_ids.add(event_id)
        seen_dedupe_keys.add(dedupe_key)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate canonical price change events from two snapshots.")
    parser.add_argument("--before", required=True, type=Path, help="Before snapshot prices.json path.")
    parser.add_argument("--after", required=True, type=Path, help="After snapshot prices.json path.")
    parser.add_argument("--output", type=Path, default=EVENTS_PATH, help="Output JSONL path.")
    parser.add_argument("--provider", help="Limit event generation to one provider_id.")
    parser.add_argument("--model", action="append", help="Limit generation to exact model IDs; snapshot and event validations remain required.")
    parser.add_argument("--dry-run", action="store_true", help="Print generated events without writing.")
    args = parser.parse_args()

    ensure_source_snapshots_tracked(args.before, args.after)
    generated = generate_events(args.before, args.after, provider_id=args.provider, model_ids=set(args.model) if args.model else None)
    if args.dry_run:
        for event in generated:
            print(json.dumps(event, sort_keys=True))
        return

    existing = load_events(args.output)
    merged = merge_events(existing, generated)
    write_events(merged, args.output)
    print(f"wrote {len(merged)} price change events to {repo_relative(args.output)}")


if __name__ == "__main__":
    main()
