from __future__ import annotations

import csv
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

BUILD_FILE_PATH = re.compile(r"/_next/static/|\.(?:js|mjs|cjs|css|map|woff2?)/?$", re.I)
ROOT = Path(__file__).resolve().parents[1]
CANONICAL = ROOT / "data" / "canonical"
DATA = ROOT / "data"
API = ROOT / "api" / "v1"
PRICE_FIELDS = ("input", "output", "cached_input", "cache_write", "cache_write_1h", "batch_input", "batch_output")
HISTORY_COMPARE_FIELDS = (
    "provider_id",
    "model_id",
    "pricing",
    "pricing_periods",
    "time_pricing",
    "pricing_components",
    "price_records",
    "conditional_usage_allowances",
    "model_selection",
    "lifecycle",
    "official_source_url",
    "effective_from",
    "last_verified_at",
    "notes",
)


def is_build_file_url(url: str) -> bool:
    """Whether an address points at a site's script, style or font file.

    Those are build output: their names change with each deployment, so the link dies, and a
    reader cannot check a price in them. Data files such as a provider's price list JSON are fine.
    """
    return bool(BUILD_FILE_PATH.search(urlsplit(url).path))


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")
    path.write_bytes(payload)


def load_providers() -> list[dict[str, Any]]:
    return read_json(CANONICAL / "providers.json")


def load_models() -> list[dict[str, Any]]:
    return read_json(CANONICAL / "models.json")


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def utc_today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


# Snapshot directories are named by UTC date. The first release of a day keeps the
# plain date ("2026-10-21"); later releases on the same day add a sequence ("2026-10-21-2").
SNAPSHOT_ID = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:-([2-9]|[1-9]\d+))?$")


def parse_snapshot_id(snapshot_id: str) -> tuple[str, int]:
    match = SNAPSHOT_ID.fullmatch(snapshot_id)
    if not match:
        raise ValueError(f"snapshot id must be YYYY-MM-DD or YYYY-MM-DD-N (N >= 2): {snapshot_id}")
    datetime.strptime(match.group(1), "%Y-%m-%d")
    return match.group(1), int(match.group(2) or 1)


def snapshot_sort_key(snapshot_id: str) -> tuple[str, int]:
    return parse_snapshot_id(snapshot_id)


def snapshot_ids(snapshots_dir: Path) -> list[str]:
    if not snapshots_dir.is_dir():
        return []
    ids = [path.name for path in snapshots_dir.iterdir() if path.is_dir() and SNAPSHOT_ID.fullmatch(path.name)]
    return sorted(ids, key=snapshot_sort_key)


def latest_snapshot_id_for_date(ids: list[str], date: str) -> str | None:
    same_day = [snapshot_id for snapshot_id in ids if parse_snapshot_id(snapshot_id)[0] == date]
    return max(same_day, key=snapshot_sort_key) if same_day else None


def next_snapshot_id(ids: list[str], date: str) -> str:
    latest = latest_snapshot_id_for_date(ids, date)
    if latest is None:
        return date
    return f"{date}-{parse_snapshot_id(latest)[1] + 1}"


def select_time_pricing_period(
    time_pricing: dict[str, Any], request_time: datetime
) -> dict[str, Any]:
    if request_time.tzinfo is None:
        raise ValueError("request_time must be timezone-aware")
    if time_pricing["timezone"] != "UTC":
        raise ValueError(f"unsupported time pricing timezone: {time_pricing['timezone']}")

    request_utc = request_time.astimezone(timezone.utc)
    weekday = request_utc.strftime("%A").lower()
    hhmm = request_utc.strftime("%H:%M")
    periods = time_pricing["periods"]
    for period in periods:
        if period["all_other_times"] or weekday not in period["active_weekdays"]:
            continue
        if any(window["start"] <= hhmm < window["end"] for window in period["time_windows"]):
            return period

    default_period_id = time_pricing["default_period_id"]
    return next(period for period in periods if period["id"] == default_period_id)


def project_gemini_rates(models, generated_at):
    """Select V1 compatibility rates without changing authority or evidence."""
    as_of = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
    for m in models:
        key = (m["provider_id"], m["model_id"])
        lite = key in {("google-gemini", f"gemini-3.{v}-flash-lite") for v in (1, 5)}
        speech = key in {("google-gemini", f"gemini-3.8-flash{s}-tts") for s in ("", "-lite")}
        dated = key in {("google-cloud", f"vertex-gemini-3.{v}-flash") for v in (6, 7, 8)} or key in {
            ("google-gemini", f"gemini-3.{v}-flash") for v in (6, 8)}
        if not (dated or speech or lite):
            continue
        if not lite and as_of < datetime(2027, 1, 1, 12, tzinfo=timezone.utc):
            continue
        rows = [r for r in m["price_records"] if (r["processing_mode"] == "batch" if lite
                else r["effective_from"] == "2027-01-01")]
        modes = {"batch"} if lite else {"standard", "batch", "flex", "priority"}
        if (len(rows) != len(modes) or {r["processing_mode"] for r in rows} != modes
                or any(r["currency"] != "USD" or r["verification_status"] != "verified" for r in rows)):
            raise ValueError(f"Incomplete Gemini rate periods for {key}")
        if not lite:
            m["effective_from"] = "2027-01-01"
        if speech:
            # 0.2.3 validates both legacy objects byte-for-byte before selecting by date.
            m["effective_price_ids"] = {r["processing_mode"]: r["id"] for r in rows}
            m["notes"] = ("From 2027-01-01 use effective_price_ids to select text input and audio output rates. "
                          "Legacy pricing and record flags retain the 2026 snapshot for client compatibility. " + m["notes"])
            continue
        if dated:
            for r in m["price_records"]:
                r["pricing_status"] = "current" if r in rows else "historical"
                r["calculation_default"] = r in rows and r["processing_mode"] == "standard"
        for r in rows:
            mode = r["processing_mode"]
            if mode not in ("standard", "batch"):
                continue
            for field in ("cached_input",) if lite else ("input", "output", "cached_input"):
                amount, = [c["amount"] for c in r["charges"] if c["component"] == field
                           and c["modality"] == "text" and c["unit"] == "per_1m_tokens"]
                m["pricing"][("batch_" if mode == "batch" else "") + field] = float(amount)


def build_dataset(generated_at: str | None = None) -> dict[str, Any]:
    providers = sorted(load_providers(), key=lambda item: item["provider_id"])
    models = sorted(load_models(), key=lambda item: (item["provider_id"], item["model_id"]))
    source_urls = sorted({model["official_source_url"] for model in models})
    last_verified = max(model["last_verified_at"] for model in models) if models else None
    generated_at = generated_at or utc_now()
    project_gemini_rates(models, generated_at)
    return {
        "dataset_name": "AICostBudget AI API Pricing Dataset",
        "dataset_version": "1.0.0",
        "description": "Open, machine-readable pricing data for LLM and AI APIs.",
        "generated_at": generated_at,
        "homepage": "https://aicostbudget.com",
        "licenses": {
            "code": "MIT",
            "data": "CC BY 4.0",
        },
        "provider_count": len(providers),
        "model_count": len(models),
        "official_source_count": len(source_urls),
        "last_verified_at": last_verified,
        "providers": providers,
        "models": models,
        "official_sources": source_urls,
    }


def projected_pricing(model: dict[str, Any]) -> dict[str, Any]:
    pricing = model.get("pricing") or {}
    if "effective_price_ids" in model:
        rows = [r for r in model["price_records"] if r["effective_from"] == "2027-01-01"]
        expected = {r["processing_mode"]: r["id"] for r in rows}
        if (len(rows) != 4 or set(expected) != {"standard", "batch", "priority", "flex"}
                or model["effective_price_ids"] != expected):
            raise ValueError("Invalid TTS current price references")
        pricing = pricing.copy()
        for mode, field in (("standard", "input"), ("batch", "batch_input")):
            record, = [r for r in model["price_records"] if r["id"] == model["effective_price_ids"][mode]]
            amount, = [c["amount"] for c in record["charges"] if c["modality"] == "text" and c["component"] == "input"]
            pricing[field] = float(amount)
    return pricing


def csv_rows(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for model in sorted(models, key=lambda item: (item["provider_id"], item["model_id"])):
        pricing = projected_pricing(model)
        components = model.get("pricing_components", [])
        price_records = model.get("price_records", [])
        conditional_usage_allowances = model.get("conditional_usage_allowances", [])
        primary_component = components[0] if len(components) == 1 else None
        if primary_component is None and len(price_records) == 1:
            record = price_records[0]
            charges = [charge for charge in record.get("charges", []) if charge.get("unit") != "per_1m_tokens"]
            if len(charges) == 1 and record.get("usage_tier") is None:
                primary_component = charges[0]
        rows.append(
            {
                "provider_id": model["provider_id"],
                "model_id": model["model_id"],
                "display_name": model["display_name"],
                "model_family": model["model_family"],
                "status": model["status"],
                "released_at": model.get("released_at"),
                "currency": pricing["currency"],
                "unit": pricing["unit"],
                "input": pricing["input"],
                "output": pricing["output"],
                "cached_input": pricing["cached_input"],
                "cache_write": pricing["cache_write"],
                "cache_write_1h": pricing.get("cache_write_1h"),
                "batch_input": pricing["batch_input"],
                "batch_output": pricing["batch_output"],
                "official_source_url": model["official_source_url"],
                "accessed_at": model["accessed_at"],
                "last_verified_at": model["last_verified_at"],
                "effective_from": model["effective_from"],
                "notes": " ".join(model.get("notes", "").split()),
                "unit_price": primary_component["amount"] if primary_component else None,
                "billing_unit": primary_component["unit"] if primary_component else None,
                "billing_quantity": billing_quantity(primary_component["unit"]) if primary_component else None,
                "pricing_dimension": primary_component["component"] if primary_component else None,
                "pricing_components_json": json.dumps(components, separators=(",", ":")) if components else None,
                "price_records_json": json.dumps(price_records, separators=(",", ":")) if price_records else None,
                "conditional_usage_allowances_json": (
                    json.dumps(conditional_usage_allowances, separators=(",", ":"))
                    if conditional_usage_allowances
                    else None
                ),
                "access_status": model.get("access_status", "unknown"),
                "access_checked_at": model.get("access_checked_at"),
                "access_evidence_json": json.dumps(model.get("access_evidence", []), separators=(",", ":")),
                "binding_status": model.get("binding_status", "unresolved"),
                "binding_evidence_json": json.dumps(model.get("binding_evidence", []), separators=(",", ":")),
            }
        )
    return rows


def billing_quantity(unit: str) -> int:
    # Like per_1m_tokens, a per_1m_characters price represents one million
    # underlying billed units; only the measured quantity differs.
    if unit == "per_1m_characters":
        return 1_000_000
    if unit == "per_1000_pages":
        return 1_000
    return 1


def write_csv(path: Path, models: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = csv_rows(models)
    fieldnames = list(rows[0].keys()) if rows else []
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def clean_generated() -> None:
    for path in [
        DATA / "prices.json",
        DATA / "prices.csv",
        DATA / "providers",
        DATA / "models",
        API,
    ]:
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()


def history_entry(model: dict[str, Any], recorded_at: str) -> dict[str, Any]:
    entry = {
        "recorded_at": recorded_at,
        "provider_id": model["provider_id"],
        "model_id": model["model_id"],
        "pricing": model["pricing"],
        "official_source_url": model["official_source_url"],
        "effective_from": model.get("effective_from"),
        "last_verified_at": model["last_verified_at"],
        "notes": model.get("notes", ""),
    }
    if "pricing_periods" in model:
        entry["pricing_periods"] = model["pricing_periods"]
    if "time_pricing" in model:
        entry["time_pricing"] = model["time_pricing"]
    if "pricing_components" in model:
        entry["pricing_components"] = model["pricing_components"]
    if "price_records" in model:
        entry["price_records"] = model["price_records"]
    if "conditional_usage_allowances" in model:
        entry["conditional_usage_allowances"] = model["conditional_usage_allowances"]
    if "model_selection" in model:
        entry["model_selection"] = model["model_selection"]
    if "lifecycle" in model:
        entry["lifecycle"] = model["lifecycle"]
    return entry


def comparable_history(entry: dict[str, Any]) -> dict[str, Any]:
    return {field: entry.get(field) for field in HISTORY_COMPARE_FIELDS}


def latest_history_entry(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    latest = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            latest = json.loads(line)
    return latest


def append_history_if_changed(path: Path, entry: dict[str, Any]) -> bool:
    previous = latest_history_entry(path)
    if previous is not None and comparable_history(previous) == comparable_history(entry):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(entry, sort_keys=True).encode("utf-8") + b"\n"
    with path.open("ab") as handle:
        handle.write(payload)
    return True
