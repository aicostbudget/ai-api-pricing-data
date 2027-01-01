from __future__ import annotations

import argparse
try:
    from access_metadata import canonical_facts, validate_facts, resolve_authoritative_facts, register_sources, project_facts, resolve_projection_metadata, validate_projected_metadata
except ModuleNotFoundError:
    from scripts.access_metadata import canonical_facts, validate_facts, resolve_authoritative_facts, register_sources, project_facts, resolve_projection_metadata, validate_projected_metadata

import csv
import json
import math
import re
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.request import Request
try:
    import source_governance as governance
except ModuleNotFoundError:
    from scripts import source_governance as governance



try:
    from generate_price_change_events import EVENTS_PATH, load_events
except ModuleNotFoundError:
    from scripts.generate_price_change_events import EVENTS_PATH, load_events
try:
    from export_huggingface import validate_huggingface_artifacts
except ModuleNotFoundError:
    from scripts.export_huggingface import validate_huggingface_artifacts
try:
    from lib import API, DATA, PRICE_FIELDS, ROOT, build_dataset, csv_rows, is_build_file_url, load_models, load_providers
except ModuleNotFoundError:
    from scripts.lib import API, DATA, PRICE_FIELDS, ROOT, build_dataset, csv_rows, is_build_file_url, load_models, load_providers
try:
    from pricing_contract import PricingContractError, validate_model_price_records
except ModuleNotFoundError:
    from scripts.pricing_contract import PricingContractError, validate_model_price_records

MODEL_SCHEMA = json.loads((ROOT / "schema" / "model.schema.json").read_text(encoding="utf-8"))
PRICING_PROPERTIES = MODEL_SCHEMA["properties"]["pricing"]["properties"]
PRICING_COMPONENT_SCHEMA = MODEL_SCHEMA["$defs"]["pricingComponent"]
LEGACY_TOKEN_PRICE_FIELDS = tuple(
    field for field in PRICING_PROPERTIES if field not in {"currency", "unit"}
)


def fail(message: str) -> None:
    raise SystemExit(f"validation failed: {message}")


def parse_ts(value: str) -> datetime:
    if not value.endswith("Z"):
        fail(f"timestamp must end with Z: {value}")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        fail(f"invalid timestamp: {value}")


def validate_source_addresses(record: object, label: str) -> None:
    """No address anywhere in a record may point at a site's script, style or font file."""
    if isinstance(record, dict):
        record = list(record.values())
    if isinstance(record, list):
        for child in record:
            validate_source_addresses(child, label)
    elif isinstance(record, str) and record.startswith(("https://", "http://")) and is_build_file_url(record):
        fail(f"script or asset file cannot be a source for {label}: {record}")


def validate_pricing_contract(model: dict, item: tuple[str, str]) -> None:
    pricing = model["pricing"]
    if model.get("lifecycle_conflict"):
        try:
            from lifecycle_authority import validate_unresolved_conflict
        except ModuleNotFoundError:
            from scripts.lifecycle_authority import validate_unresolved_conflict
        validate_unresolved_conflict(model)
        return
    if pricing["currency"] != "USD":
        fail(f"unsupported currency for {item[0]}/{item[1]}")
    for field in PRICE_FIELDS:
        value = pricing[field]
        if value is not None and value < 0:
            fail(f"negative price for {item[0]}/{item[1]} {field}")

    if pricing["unit"] == "1M tokens":
        return
    if pricing["unit"] is not None:
        fail(f"unsupported unit for {item[0]}/{item[1]}")

    populated_token_fields = [
        field for field in LEGACY_TOKEN_PRICE_FIELDS if pricing.get(field) is not None
    ]
    if populated_token_fields:
        fail(
            f"non-token pricing must leave token fields null for {item[0]}/{item[1]}: "
            f"{', '.join(populated_token_fields)}"
        )

    components = model.get("pricing_components")
    if not isinstance(components, list) or not components:
        price_records = model.get("price_records")
        if (
            model.get("status") in {"deprecated", "retired"}
            and model.get("lifecycle")
            and not price_records
            and all(pricing.get(field) is None for field in PRICE_FIELDS)
        ):
            return  # Lifecycle-only coverage has no asserted price.
        if (
            isinstance(price_records, list)
            and price_records
            and all(
                charge.get("unit") != "per_1m_tokens"
                for record in price_records
                for charge in record.get("charges", [])
            )
        ):
            return
        fail(f"non-token pricing requires pricing_components for {item[0]}/{item[1]}")

    required = set(PRICING_COMPONENT_SCHEMA["required"])
    allowed = set(PRICING_COMPONENT_SCHEMA["properties"])
    for index, component in enumerate(components):
        label = f"{item[0]}/{item[1]} pricing component {index}"
        if not isinstance(component, dict):
            fail(f"invalid {label}")
        missing = required - set(component)
        if missing:
            fail(f"{label} missing fields: {', '.join(sorted(missing))}")
        if PRICING_COMPONENT_SCHEMA.get("additionalProperties") is False:
            extra = set(component) - allowed
            if extra:
                fail(f"{label} has unsupported fields: {', '.join(sorted(extra))}")
        if not isinstance(component["id"], str) or not component["id"]:
            fail(f"invalid {label} id")
        for field in ("component", "modality", "unit", "processing_mode", "pricing_status"):
            if component[field] not in PRICING_COMPONENT_SCHEMA["properties"][field]["enum"]:
                fail(f"invalid {label} {field}")
        amount = component["amount"]
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0:
            fail(f"invalid positive amount for {label}")
        if component["currency"] != PRICING_COMPONENT_SCHEMA["properties"]["currency"]["const"]:
            fail(f"invalid {label} currency")
        if not isinstance(component["calculation_default"], bool):
            fail(f"invalid {label} calculation_default")
        for field in ("effective_from", "effective_until"):
            value = component[field]
            if value is not None:
                if not isinstance(value, str):
                    fail(f"invalid {label} {field}")
                try:
                    date.fromisoformat(value)
                except ValueError:
                    fail(f"invalid {label} {field}")
        configuration = component.get("configuration")
        if configuration is not None and (
            not isinstance(configuration, dict)
            or not configuration
            or any(
                not isinstance(key, str) or not key or not isinstance(value, str) or not value
                for key, value in configuration.items()
            )
        ):
            fail(f"invalid {label} configuration")


HOSTED_PLATFORM_PROVIDERS = {"amazon-bedrock": "aws", "google-vertex-ai": "google-cloud"}


def validate_hosted_model(model: dict, item: tuple[str, str], model_keys: set[tuple[str, str]]) -> None:
    hosted = model.get("hosted_model")
    if hosted is None:
        return
    if not isinstance(hosted, dict) or set(hosted) != {"provider_id", "model_id", "platform"}:
        fail(f"invalid hosted_model for {item[0]}/{item[1]}")
    if HOSTED_PLATFORM_PROVIDERS.get(hosted["platform"]) != item[0]:
        fail(f"hosted_model platform {hosted['platform']} does not belong to provider {item[0]}")
    target = (hosted["provider_id"], hosted["model_id"])
    if target == item or target not in model_keys:
        fail(f"hosted_model of {item[0]}/{item[1]} must point at another canonical model: {target[0]}/{target[1]}")


def validate_release_metadata(model: dict, item: tuple[str, str]) -> None:
    released_at = model.get("released_at")
    evidence = model.get("release_evidence")
    if released_at is None:
        if evidence is not None:
            fail(f"release evidence without released_at for {item[0]}/{item[1]}")
    else:
        if not isinstance(released_at, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", released_at):
            fail(f"invalid released_at format for {item[0]}/{item[1]}")
        try:
            date.fromisoformat(released_at)
        except ValueError:
            fail(f"invalid released_at date for {item[0]}/{item[1]}")
        if not isinstance(evidence, dict) or set(evidence) != {"url", "title", "source_type"}:
            fail(f"missing release evidence for {item[0]}/{item[1]}")
        if evidence["source_type"] not in {"official_release_announcement", "official_changelog", "official_model_docs"}:
            fail(f"invalid release evidence type for {item[0]}/{item[1]}")
        if not isinstance(evidence["title"], str) or not evidence["title"].strip():
            fail(f"invalid release evidence title for {item[0]}/{item[1]}")
        url = evidence["url"]
        if not isinstance(url, str) or not url.startswith("https://"):
            fail(f"invalid release evidence URL for {item[0]}/{item[1]}")

def validate_models(now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    providers = load_providers()
    models = load_models()
    provider_ids = [provider["provider_id"] for provider in providers]
    if len(provider_ids) != len(set(provider_ids)):
        fail("duplicate provider_id")
    provider_set = set(provider_ids)
    seen_models: set[tuple[str, str]] = set()
    seen_xai_identifiers: dict[str, str] = {}
    model_keys = {(model["provider_id"], model["model_id"]) for model in models}
    for provider in providers:
        for field in ("provider_id", "display_name", "website_url", "pricing_url", "docs_url", "notes"):
            if not provider.get(field):
                fail(f"provider {provider.get('provider_id')} missing {field}")
    for model in models:
        item = (model["provider_id"], model["model_id"])
        if item in seen_models:
            fail(f"duplicate model id {item[0]}/{item[1]}")
        seen_models.add(item)
        aliases = model.get("aliases", [])
        if not isinstance(aliases, list) or any(not isinstance(alias, str) or not alias for alias in aliases):
            fail(f"invalid aliases for {item[0]}/{item[1]}")
        if model["model_id"] in aliases:
            fail(f"canonical model id repeated as alias for {item[0]}/{item[1]}")
        if model.get("project_context_window") is True and not model.get("context_window_tokens"):
            fail(f"project_context_window requires context_window_tokens for {item[0]}/{item[1]}")
        if model["provider_id"] == "xai":
            for identifier in [model["model_id"], *aliases]:
                owner = seen_xai_identifiers.get(identifier)
                if owner is not None:
                    fail(f"duplicate xAI canonical/alias identifier {identifier}: {owner} and {model['model_id']}")
                seen_xai_identifiers[identifier] = model["model_id"]
        if model["provider_id"] not in provider_set:
            fail(f"model uses unknown provider {model['provider_id']}")
        if not str(model.get("official_source_url", "")).startswith("https://"):
            fail(f"missing official source URL for {item[0]}/{item[1]}")
        accessed_at = parse_ts(model["accessed_at"])
        last_verified_at = parse_ts(model["last_verified_at"])
        if accessed_at > now:
            fail(f"future accessed_at for {item[0]}/{item[1]}: {model['accessed_at']}")
        if last_verified_at > now:
            fail(f"future last_verified_at for {item[0]}/{item[1]}: {model['last_verified_at']}")
        validate_release_metadata(model, item)
        validate_hosted_model(model, item, model_keys)
        validate_facts(canonical_facts(model), model["provider_id"], now)
        pricing = model["pricing"]
        validate_pricing_contract(model, item)

        lifecycle = model.get("lifecycle")
        if lifecycle is not None:
            allowed_lifecycle = {
                "deprecation_date", "retirement_notice_date", "retirement_date",
                "replacement_model_id", "scheduled_transition"
            }
            if set(lifecycle) - allowed_lifecycle or not (
                lifecycle.get("deprecation_date") or lifecycle.get("retirement_date")
            ):
                fail(f"invalid lifecycle fields for {item[0]}/{item[1]}")
            notice_value = lifecycle.get("deprecation_date") or lifecycle.get("retirement_notice_date")
            notice_date = date.fromisoformat(notice_value) if notice_value else None
            retirement_value = lifecycle.get("retirement_date")
            retirement_date = date.fromisoformat(retirement_value) if retirement_value else None
            if notice_date and retirement_date and notice_date > retirement_date:
                fail(f"lifecycle retirement dates do not align for {item[0]}/{item[1]}")
            if model["status"] == "deprecated" and retirement_date and retirement_date < now.date():
                fail(f"past retirement must not remain deprecated for {item[0]}/{item[1]}")
            if model["status"] == "retired" and (
                retirement_date is None or retirement_date > now.date()
            ):
                fail(f"future retirement must not be marked retired for {item[0]}/{item[1]}")
            transition = lifecycle.get("scheduled_transition")
            if transition is not None:
                if retirement_date is None:
                    fail(f"scheduled lifecycle transition requires retirement date for {item[0]}/{item[1]}")
                required_transition = {
                    "kind", "effective_from", "source_slug_remains_resolvable", "redirect_target_model_id",
                    "target_configuration", "billing_source", "billing_model_id", "billing_configuration",
                }
                if set(transition) != required_transition:
                    fail(f"invalid scheduled lifecycle transition fields for {item[0]}/{item[1]}")
                if transition["kind"] != "retirement_redirect":
                    fail(f"unsupported lifecycle transition kind for {item[0]}/{item[1]}")
                if date.fromisoformat(transition["effective_from"]) != retirement_date:
                    fail(f"lifecycle retirement dates do not align for {item[0]}/{item[1]}")
                if transition["source_slug_remains_resolvable"] is not True:
                    fail(f"retirement redirect must preserve the source slug for {item[0]}/{item[1]}")
                target_ids = {
                    lifecycle["replacement_model_id"], transition["redirect_target_model_id"], transition["billing_model_id"]
                }
                if len(target_ids) != 1 or (item[0], next(iter(target_ids))) not in model_keys:
                    fail(f"lifecycle target model mismatch for {item[0]}/{item[1]}")
                if transition["billing_source"] != "redirect_target":
                    fail(f"lifecycle billing source mismatch for {item[0]}/{item[1]}")
                if transition["target_configuration"] != transition["billing_configuration"]:
                    fail(f"lifecycle target and billing configurations differ for {item[0]}/{item[1]}")
                if not transition["target_configuration"] or any(
                    not isinstance(key, str) or not key or not isinstance(value, str) or not value
                    for key, value in transition["target_configuration"].items()
                ):
                    fail(f"invalid lifecycle target configuration for {item[0]}/{item[1]}")

        source_urls = model.get("official_source_urls", [model["official_source_url"]])
        if model["official_source_url"] not in source_urls:
            fail(f"primary official source missing from official_source_urls for {item[0]}/{item[1]}")
        if len(source_urls) != len(set(source_urls)) or any(
            not str(url).startswith("https://") for url in source_urls
        ):
            fail(f"invalid official_source_urls for {item[0]}/{item[1]}")
        validate_source_addresses(model, f"{item[0]}/{item[1]}")

        try:
            validate_model_price_records(model)
        except PricingContractError as exc:
            fail(f"invalid declarative pricing contract for {item[0]}/{item[1]}: {exc}")

        tiers = model.get("pricing_tiers", [])
        if tiers:
            tier_keys = [
                (tier["processing_mode"], tier["id"], tier["pricing_status"])
                for tier in tiers
            ]
            if len(tier_keys) != len(set(tier_keys)):
                fail(f"duplicate pricing tier for {item[0]}/{item[1]}")
            defaults = [tier for tier in tiers if tier["calculation_default"]]
            if len(defaults) != 1:
                fail(f"tiered model must have exactly one calculation default for {item[0]}/{item[1]}")
            for tier in tiers:
                threshold = tier["prompt_token_threshold"]
                if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 0:
                    fail(f"invalid prompt token threshold for {item[0]}/{item[1]} tier {tier['id']}")
                if tier["threshold_token_basis"] not in {"total_prompt_tokens", "input_tokens"}:
                    fail(f"invalid threshold token basis for {item[0]}/{item[1]} tier {tier['id']}")
                if tier["cached_prompt_tokens_included"] is not True:
                    fail(f"cached prompt token semantics missing for {item[0]}/{item[1]} tier {tier['id']}")
                if tier["whole_request_pricing"] is not True:
                    fail(f"whole-request pricing semantics missing for {item[0]}/{item[1]} tier {tier['id']}")
                if tier["currency"] != pricing["currency"] or tier["unit"] != pricing["unit"]:
                    fail(f"tier currency/unit mismatch for {item[0]}/{item[1]} tier {tier['id']}")
                for field in ("input", "cached_input", "output"):
                    value = tier[field]
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                        fail(f"invalid tier price for {item[0]}/{item[1]} tier {tier['id']} {field}")

        time_pricing = model.get("time_pricing")
        if time_pricing:
            if tiers:
                fail(f"time pricing must not be represented as pricing_tiers for {item[0]}/{item[1]}")
            if time_pricing["timezone"] != "UTC":
                fail(f"unsupported time pricing timezone for {item[0]}/{item[1]}")
            parse_ts(time_pricing["rate_effective_from"])
            if time_pricing["schedule_effective_from"] is not None:
                parse_ts(time_pricing["schedule_effective_from"])
            parse_ts(time_pricing["schedule_accessed_at"])
            parse_ts(time_pricing["schedule_verified_at"])
            if time_pricing["schedule_source_url"] not in source_urls:
                fail(f"time pricing schedule source missing from official_source_urls for {item[0]}/{item[1]}")
            periods = time_pricing["periods"]
            period_ids = [period["id"] for period in periods]
            if len(period_ids) != len(set(period_ids)):
                fail(f"duplicate time pricing period id for {item[0]}/{item[1]}")
            defaults = [period for period in periods if period["is_default"]]
            if len(defaults) != 1 or defaults[0]["id"] != time_pricing["default_period_id"]:
                fail(f"time pricing requires exactly one matching default period for {item[0]}/{item[1]}")
            if not defaults[0]["all_other_times"]:
                fail(f"time pricing default period must cover all other times for {item[0]}/{item[1]}")
            for period in periods:
                period_pricing = period["pricing"]
                if period_pricing["currency"] != pricing["currency"] or period_pricing["unit"] != pricing["unit"]:
                    fail(f"time pricing currency/unit mismatch for {item[0]}/{item[1]} period {period['id']}")
                for field in ("input", "cached_input", "output"):
                    value = period_pricing[field]
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                        fail(f"invalid time price for {item[0]}/{item[1]} period {period['id']} {field}")
                for window in period["time_windows"]:
                    if window["start"] >= window["end"]:
                        fail(f"invalid time window for {item[0]}/{item[1]} period {period['id']}")

            if item in {("deepseek", "deepseek-v4-flash"), ("deepseek", "deepseek-v4-pro")}:
                periods_by_id = {period["id"]: period for period in periods}
                if set(periods_by_id) != {"peak", "off_peak"}:
                    fail(f"{item[0]}/{item[1]} must have peak and off_peak periods")
                peak = periods_by_id["peak"]
                off_peak = periods_by_id["off_peak"]
                weekdays = ["monday", "tuesday", "wednesday", "thursday", "friday"]
                if peak["active_weekdays"] != weekdays or len(peak["time_windows"]) < 2:
                    fail(f"{item[0]}/{item[1]} peak schedule mismatch")
                if off_peak["active_weekdays"] or off_peak["time_windows"] or not off_peak["all_other_times"]:
                    fail(f"{item[0]}/{item[1]} off_peak fallback mismatch")
                for field in ("input", "cached_input", "output"):
                    if peak["pricing"][field] != 2 * off_peak["pricing"][field]:
                        fail(f"{item[0]}/{item[1]} peak must equal 2x off_peak for {field}")
                v1_prices = {field: pricing[field] for field in ("input", "cached_input", "output")}
                peak_prices = {field: peak["pricing"][field] for field in v1_prices}
                if v1_prices != peak_prices:
                    fail(f"{item[0]}/{item[1]} V1 pricing must match Peak")

        if item == ("xai", "grok-4.3"):
            records = model.get("price_records") or []
            expected = {
                ("standard", "short"): ("1.25", "0.2", "2.5"),
                ("standard", "long"): ("2.5", "0.4", "5"),
                ("batch", "short"): ("1", "0.16", "2"),
                ("batch", "long"): ("2", "0.32", "4"),
                ("priority", "short"): ("2.5", "0.4", "5"),
                ("priority", "long"): ("5", "0.8", "10"),
            }
            by_mode_context = {(record["processing_mode"], record["context_class"]): record for record in records}
            if set(by_mode_context) != set(expected) or len(records) != len(expected):
                fail("xai/grok-4.3 must declare Standard, Batch, and Priority short/long prices")
            for key, amounts in expected.items():
                record = by_mode_context[key]
                selection = record.get("tier_selection") or {}
                if (
                    record["prompt_token_threshold"] != 200000
                    or selection.get("comparison") != ("less_than" if key[1] == "short" else "greater_than_or_equal")
                    or selection.get("token_basis") not in {"total_prompt_tokens", "input_tokens"}
                    or selection.get("cached_prompt_tokens_included") is not True
                    or selection.get("whole_request_pricing") is not True
                ):
                    fail(f"xai/grok-4.3 {key} tier selection mismatch")
                if tuple(charge["amount"] for charge in record["charges"]) != amounts:
                    fail(f"xai/grok-4.3 {key} charge mismatch")
                if record["calculation_default"] is not (key == ("standard", "short")):
                    fail(f"xai/grok-4.3 {key} default mismatch")
            short = by_mode_context[("standard", "short")]
            short_charges = {charge["component"]: float(charge["amount"]) for charge in short["charges"]}
            if any(pricing[field] != short_charges[field] for field in ("input", "cached_input", "output")):
                fail("xai/grok-4.3 V1 pricing must match Standard short charges")



def dataset_validator():
    try:
        from jsonschema import Draft202012Validator
        from referencing import Registry, Resource
    except ImportError as exc:
        fail(f"{exc}; run python -m pip install -r requirements-validation.txt")

    checker = Draft202012Validator.FORMAT_CHECKER
    missing = {"date", "date-time", "uri"}.difference(checker.checkers)
    if missing:
        fail(f"missing format checks {sorted(missing)}; run python -m pip install -r requirements-validation.txt")

    registry = Registry()
    schemas = {}
    for name in ("provider", "model", "dataset"):
        schema = json.loads((ROOT / "schema" / f"{name}.schema.json").read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        schemas[name] = schema
        registry = registry.with_resource(schema["$id"], Resource.from_contents(schema))
    return Draft202012Validator(schemas["dataset"], registry=registry, format_checker=checker)


def validate_instance(validator, payload: dict, path: Path) -> None:
    error = next(validator.iter_errors(payload), None)
    if error is not None:
        fail(f"{path} {error.json_path}: {error.message}")


def validate_outputs() -> None:
    actual = json.loads((DATA / "prices.json").read_text(encoding="utf-8"))
    validator = dataset_validator()
    validate_instance(validator, actual, DATA / "prices.json")
    generated_at = parse_ts(actual["generated_at"])
    latest_verified_at = max(parse_ts(model["last_verified_at"]) for model in load_models())
    if generated_at < latest_verified_at:
        fail(
            f"data/prices.json generated_at {actual['generated_at']} precedes "
            f"latest last_verified_at {latest_verified_at.isoformat().replace('+00:00', 'Z')}"
        )
    expected = build_dataset(actual["generated_at"])
    if actual != expected:
        fail("data/prices.json is not reproducible from canonical data; run scripts/build.py")

    with (DATA / "prices.csv").open(encoding="utf-8", newline="") as handle:
        actual_rows = list(csv.DictReader(handle))
    expected_rows = csv_rows(expected["models"])
    normalized = [{key: "" if value is None else str(value) for key, value in row.items()} for row in expected_rows]
    if actual_rows != normalized:
        fail("data/prices.csv is inconsistent with canonical model data")

    for required in [
        API / "prices.json",
        API / "prices.csv",
        API / "meta.json",
    ]:
        if not required.exists():
            fail(f"missing API output {required}")
    api_prices = API / "prices.json"
    validate_instance(validator, json.loads(api_prices.read_text(encoding="utf-8")), api_prices)
    json.loads((API / "meta.json").read_text(encoding="utf-8"))
    try:
        validate_huggingface_artifacts()
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        fail(str(exc))


def validate_schema_files() -> None:
    for name in ("model.schema.json", "provider.schema.json", "dataset.schema.json", "price-change-event.schema.json", "pricing-v2-preview.schema.json"):
        schema = json.loads((ROOT / "schema" / name).read_text(encoding="utf-8"))
        if schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
            fail(f"schema {name} missing draft marker")


def validate_price_change_events() -> None:
    if not EVENTS_PATH.exists():
        fail(f"missing price change events file {EVENTS_PATH.relative_to(ROOT)}")
    events = load_events(EVENTS_PATH)
    required = {
        ("mistral-ai", "mistral-large", "price_update", "2026-07-27"): {
            "old_prices": {"input": 2, "cached_input": None, "output": 6},
            "new_prices": {"input": 0.5, "cached_input": 0.05, "output": 1.5},
        },
        ("openai", "gpt-5.6-sol", "price_update", "2026-08-22"): {
            "old_prices": {"input": 5, "cached_input": 0.5, "output": 30},
            "new_prices": {"input": 4, "cached_input": 0.4, "output": 20},
        },
        ("xai", "grok-4.3", "cached_price_added", "2026-07-27"): {
            "old_prices": {"input": 1.25, "cached_input": None, "output": 2.5},
            "new_prices": {"input": 1.25, "cached_input": 0.2, "output": 2.5},
        },
    }
    by_identity: dict[tuple[str, str, str, str], dict] = {}
    for event in events:
        identity = (
            event["provider_id"],
            event["model_id"],
            event["change_type"],
            event["detected_at"],
        )
        validate_source_addresses(event, f"price change event {identity}")
        if identity in by_identity:
            fail(f"duplicate price change event identity: {identity}")
        by_identity[identity] = event
    for identity, expected_prices in required.items():
        event = by_identity.get(identity)
        if event is None:
            fail(f"missing required price change event: {identity}")
        for field in ("old_prices", "new_prices"):
            if event[field] != expected_prices[field]:
                fail(f"required price change event {identity} has unexpected {field}: {event[field]}")


def freshness_exemption(model: dict, today: str) -> str | None:
    """Why a record no longer needs price re-verification, or None.

    Retired models and models whose requests are already redirected to another model have no
    price of their own left to verify; their stored rates are history, not live claims.
    """
    if model.get("status") == "retired":
        return "retired"
    transition = (model.get("lifecycle") or {}).get("scheduled_transition") or {}
    if transition.get("kind") == "retirement_redirect" and transition.get("effective_from", "9999-12-31") <= today:
        return f"requests redirect to {transition['redirect_target_model_id']} since {transition['effective_from']}"
    return None


def freshness_report(days: int, check_urls: bool) -> int:
    now = datetime.now(timezone.utc)
    today = now.date().isoformat()
    stale: list[str] = []
    exempt: list[str] = []
    unreachable: list[str] = []
    for model in load_models():
        verified = parse_ts(model["last_verified_at"])
        age = (now - verified).days
        if age > days:
            identity = f"{model['provider_id']}/{model['model_id']}"
            reason = freshness_exemption(model, today)
            if reason:
                exempt.append(f"{identity} last_verified_at is {age} days old (skipped: {reason})")
            else:
                stale.append(f"{identity} last_verified_at is {age} days old")
        if check_urls:
            try:
                request = Request(model["official_source_url"], headers={"User-Agent": "AICostBudget freshness-check/1.0"})
                with governance.open_source(model["provider_id"], request, timeout=20) as response:
                    if response.status >= 400:
                        unreachable.append(f"{model['official_source_url']} returned {response.status}")
            except Exception as exc:
                unreachable.append(f"{model['official_source_url']} failed: {exc}")
    report_path = ROOT / "freshness-report.md"
    lines = ["# Freshness Report", ""]
    lines.append(f"Threshold: {days} days")
    lines.append("")
    lines.append("## Stale records")
    lines.extend(f"- {item}" for item in stale) if stale else lines.append("- None")
    lines.append("")
    lines.append("## Skipped: retired or redirected")
    lines.extend(f"- {item}" for item in exempt) if exempt else lines.append("- None")
    lines.append("")
    lines.append("## URL checks")
    lines.extend(f"- {item}" for item in unreachable) if unreachable else lines.append("- None")
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 1 if stale or unreachable else 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate the dataset.")
    parser.add_argument("--freshness-report", action="store_true")
    parser.add_argument("--max-age-days", type=int, default=30)
    parser.add_argument("--check-urls", action="store_true")
    args = parser.parse_args()
    governance.Governance().validate(load_models())
    governance.validate_projection(governance.read(ROOT / "data/pricing-v2-preview/generated/model-pricing.v2.json"))
    validate_schema_files()
    validate_models()
    validate_price_change_events()
    if args.freshness_report:
        raise SystemExit(freshness_report(args.max_age_days, args.check_urls))
    validate_outputs()
    print("validation ok")


if __name__ == "__main__":
    main()
