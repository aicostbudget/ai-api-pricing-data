from __future__ import annotations

import argparse
import json
try:
    from access_metadata import canonical_facts, validate_facts, resolve_authoritative_facts, register_sources, project_facts, resolve_projection_metadata, validate_projected_metadata
except ModuleNotFoundError:
    from scripts.access_metadata import canonical_facts, validate_facts, resolve_authoritative_facts, register_sources, project_facts, resolve_projection_metadata, validate_projected_metadata

import os
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

try:
    from lib import ROOT, append_history_if_changed, build_dataset, history_entry, load_models, load_providers, utc_now, write_csv, write_json, latest_snapshot_id_for_date, parse_snapshot_id, snapshot_ids
except ModuleNotFoundError:
    from scripts.lib import ROOT, append_history_if_changed, build_dataset, history_entry, load_models, load_providers, utc_now, write_csv, write_json, latest_snapshot_id_for_date, parse_snapshot_id, snapshot_ids

SOURCE_COMMIT_SHA_ENV = "SOURCE_COMMIT_SHA"
FULL_GIT_SHA = re.compile(r"^[0-9a-f]{40}$")


def source_commit_sha() -> str:
    configured = os.environ.get(SOURCE_COMMIT_SHA_ENV)
    if configured is not None:
        value = configured.strip()
    else:
        try:
            value = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
        except (FileNotFoundError, subprocess.CalledProcessError) as exc:
            raise RuntimeError(
                f"{SOURCE_COMMIT_SHA_ENV} is not set and git rev-parse HEAD failed"
            ) from exc
    if not FULL_GIT_SHA.fullmatch(value):
        raise ValueError(f"source commit SHA must be 40 lowercase hexadecimal characters: {value!r}")
    return value


def build_outputs(output_root: Path, generated_at_value: str | None = None, snapshot_id: str | None = None) -> None:
    data = output_root / "data"
    api = output_root / "api" / "v1"
    for path in [data / "prices.json", data / "prices.csv", data / "providers", data / "models", api]:
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()

    providers = load_providers()
    generated_at = generated_at_value or utc_now()
    dataset = build_dataset(generated_at)
    models = dataset["models"]

    write_json(data / "prices.json", dataset)
    write_csv(data / "prices.csv", models)

    provider_models = defaultdict(list)
    for model in models:
        provider_models[model["provider_id"]].append(model)

    for provider in providers:
        provider_id = provider["provider_id"]
        payload = {
            **provider,
            "models": sorted(provider_models[provider_id], key=lambda item: item["model_id"]),
        }
        write_json(data / "providers" / f"{provider_id}.json", payload)

    for model in models:
        provider_id = model["provider_id"]
        model_id = model["model_id"]
        write_json(data / "models" / provider_id / f"{model_id}.json", model)
        history_path = data / "history" / provider_id / f"{model_id}.jsonl"
        append_history_if_changed(history_path, history_entry(model, generated_at))

    snapshot_dir = data / "snapshots" / resolve_snapshot_id(data / "snapshots", generated_at[:10], snapshot_id)
    write_json(snapshot_dir / "prices.json", dataset)
    write_csv(snapshot_dir / "prices.csv", models)

    write_json(api / "prices.json", dataset)
    write_csv(api / "prices.csv", models)
    write_api_meta(api, dataset)
    for provider in providers:
        source = data / "providers" / f"{provider['provider_id']}.json"
        write_json(api / "providers" / source.name, __import__("json").loads(source.read_text(encoding="utf-8")))
    for model in models:
        write_json(api / "models" / model["provider_id"] / f"{model['model_id']}.json", model)


def write_api_meta(api: Path, dataset: dict) -> None:
    """api/v1/meta.json, including modelAccess from the current model identity registry."""
    access_sources = {s["sourceId"]: s for s in json.loads((ROOT / "data/pricing-v2-preview/sources.json").read_text(encoding="utf-8"))}
    access_identities = json.loads((ROOT / "data/pricing-v2-preview/model-identity-registry.json").read_text(encoding="utf-8"))
    write_json(
        api / "meta.json",
        {
            "modelAccess": [
                {"internalId": row["internalId"], "providerId": row["providerId"], **resolve_projection_metadata(row, access_sources)}
                for row in access_identities
            ],
            "dataset_name": dataset["dataset_name"],
            "dataset_version": dataset["dataset_version"],
            "generated_at": dataset["generated_at"],
            "provider_count": dataset["provider_count"],
            "model_count": dataset["model_count"],
            "official_source_count": dataset["official_source_count"],
            "source_commit_sha": source_commit_sha(),
            "last_verified_at": dataset["last_verified_at"],
            "homepage": dataset["homepage"],
            "website": "https://aicostbudget.com/en/datasets/ai-api-pricing",
            "calculator": "https://aicostbudget.com/en/ai-api-cost-calculator",
            "comparison": "https://aicostbudget.com/en/model-pricing-comparison",
            "price_monitor": "https://aicostbudget.com/en/model-price-monitor",
        },
    )


def resolve_snapshot_id(snapshots_dir: Path, date: str, requested: str | None) -> str:
    """An explicit id wins; otherwise rebuild the latest snapshot of the day, never an earlier one."""
    if requested is not None:
        if parse_snapshot_id(requested)[0] != date:
            raise ValueError(f"snapshot id {requested} does not match generated_at date {date}")
        return requested
    return latest_snapshot_id_for_date(snapshot_ids(snapshots_dir), date) or date


def main() -> None:
    parser = argparse.ArgumentParser(description="Build public dataset artifacts.")
    parser.add_argument(
        "--output-root",
        type=Path,
        default=ROOT,
        help="Root directory for generated data/ and api/v1/ outputs (defaults to the repository root).",
    )
    parser.add_argument(
        "--generated-at",
        help="Explicit UTC generation timestamp for reproducible release builds.",
    )
    parser.add_argument(
        "--snapshot-id",
        help="Snapshot directory to write (YYYY-MM-DD or YYYY-MM-DD-N); defaults to the latest snapshot of the generated_at date.",
    )
    parser.add_argument(
        "--meta-only",
        action="store_true",
        help="Only rewrite api/v1/meta.json, for after the Pricing V2 generator has updated the model identity registry.",
    )
    args = parser.parse_args()
    if args.meta_only:
        write_api_meta(args.output_root.resolve() / "api" / "v1", build_dataset(args.generated_at or utc_now()))
        return
    build_outputs(args.output_root.resolve(), args.generated_at, args.snapshot_id)


if __name__ == "__main__":
    main()
