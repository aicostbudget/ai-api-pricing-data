"""Frozen HF daily selections. No network access during generation or validation."""
import csv
import hashlib
import io
import json
import re
from collections import defaultdict
from datetime import date, datetime, timezone
from urllib.request import urlopen

if __package__:
    from .lib import ROOT, latest_snapshot_id_for_date, parse_snapshot_id, snapshot_ids
else:
    from lib import ROOT, latest_snapshot_id_for_date, parse_snapshot_id, snapshot_ids

LOCK = ROOT / "scripts/hf-history-snapshot-locks.json"
REPO = "aicostbudget-ai/llm-api-price-history"
GENESIS = "7363f98868639280102a40493fa0d7c918c0dc8e68b79f1f1d18ae6553f73833"
SNAP = "price_snapshots.csv"
EVENT = "price_changes.csv"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate history lock key")
    return result


def read_lock():
    return json.loads(LOCK.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def check_cutoff(value):
    day = date.fromisoformat(value)
    if day.isoformat() != value or day > datetime.now(timezone.utc).date():
        raise ValueError("Invalid or future UTC history cutoff")


def select_days(root, lock):
    # A later snapshot proves the previous UTC day ended. No daily release
    # is required: --close-before can also close the last observation explicitly.
    ids = snapshot_ids(root)
    cutoff = max(lock["closed_before"], parse_snapshot_id(ids[-1])[0] if ids else "")
    check_cutoff(lock["closed_before"])
    check_cutoff(cutoff)
    receipts = lock["receipts"]
    if not receipts or digest(json.dumps(receipts[0], sort_keys=True).encode()) != GENESIS:
        raise ValueError("Published HF baseline changed")
    selected = {}
    commits = set()
    for receipt in receipts:
        head = receipt["hf_commit"]
        if not re.fullmatch("[0-9a-f]{40}", head) or head in commits:
            raise ValueError("Invalid HF receipt identity")
        commits.add(head)
        for sid, (_, source_hash, _) in receipt["days"].items():
            day = parse_snapshot_id(sid)[0]
            if day >= cutoff or day <= max(selected, default=""):
                raise ValueError("Duplicate, open or retroactive locked day")
            if digest((root / sid / "prices.json").read_bytes()) != source_hash:
                raise ValueError(f"Locked source changed: {sid}")
            selected[day] = sid
    for day in sorted({parse_snapshot_id(s)[0] for s in ids} - selected.keys()):
        if day < cutoff:
            if day <= max(selected, default=""):
                raise ValueError("History backfill is forbidden")
            selected[day] = latest_snapshot_id_for_date(ids, day)
    return list(selected.values())


def index_rows(text, snapshots):
    groups = defaultdict(list)
    keys = set()
    daily = {}
    for row in csv.DictReader(io.StringIO(text, newline=""), strict=True):
        if None in row or None in row.values():
            raise ValueError("Malformed history row")
        if snapshots:
            day, sid = row["snapshot_date"], row["snapshot_id"]
            if parse_snapshot_id(sid)[0] != day or daily.setdefault(day, sid) != sid:
                raise ValueError("Conflicting daily snapshot identity")
            key = (day, row["provider_id"], row["model_id"])
            groups[sid].append(row)
        else:
            key = (row["event_id"],)
        if not all(key) or key in keys:
            raise ValueError(f"Duplicate or empty history key: {key}")
        keys.add(key)
    return groups


def file_hashes(contents):
    return {"snapshots_sha256": digest(contents[SNAP].encode()),
            "events_sha256": digest(contents[EVENT].encode())}


def verify_rows(lock, contents, csv_text, headers, event_headers):
    groups = index_rows(contents[SNAP], True)
    index_rows(contents[EVENT], False)
    events = list(csv.DictReader(io.StringIO(contents[EVENT], newline="")))
    frozen = []
    count = 0
    for receipt in lock["receipts"]:
        for sid, (size, _, checksum) in receipt["days"].items():
            rows = groups[sid]
            if not rows or len(rows) != size or digest(csv_text(rows, headers).encode()) != checksum:
                raise ValueError(f"Published rows changed: {sid}")
            frozen.extend(rows)
        end = receipt["event_count"]
        if not count <= end <= len(events) or (not receipt["days"] and end == count):
            raise ValueError("Invalid event receipt")
        count = end
        prefix = {SNAP: csv_text(frozen, headers), EVENT: csv_text(events[:end], event_headers)}
        if any(receipt[k] != v for k, v in file_hashes(prefix).items()):
            raise ValueError("Published HF history changed")


def matches_receipt(remote, lock):
    last = lock["receipts"][-1]
    return all(last[k] == v for k, v in file_hashes(remote).items())


def require_receipt(remote, lock):
    if not matches_receipt(remote, lock):
        raise ValueError("Unconfirmed HF history. Reconcile the published revision before appending.")


def confirm(lock, head, contents, root, csv_text, headers):
    """Read back only the public pinned revision. Never push or auto-approve a new batch."""
    if not re.fullmatch("[0-9a-f]{40}", head):
        raise ValueError("Expected a complete HF commit")

    def current():
        with urlopen(f"https://huggingface.co/api/datasets/{REPO}", timeout=30) as response:
            if json.load(response)["sha"] != head:
                raise ValueError("HF history HEAD changed")

    current()
    for name in (SNAP, EVENT):
        with urlopen(f"https://huggingface.co/datasets/{REPO}/resolve/{head}/{name}", timeout=30) as response:
            if response.read() != contents[name].encode():
                raise ValueError(f"Published bytes differ: {name}")
    current()
    hashes = file_hashes(contents)
    if matches_receipt(contents, lock):
        return lock
    frozen = {sid for receipt in lock["receipts"] for sid in receipt["days"]}
    days = {sid: [len(rows), digest((root / sid / "prices.json").read_bytes()),
                  digest(csv_text(rows, headers).encode())]
            for sid, rows in index_rows(contents[SNAP], True).items() if sid not in frozen}
    event_count = len(list(csv.DictReader(io.StringIO(contents[EVENT], newline=""))))
    receipt = dict(hf_commit=head, days=days, event_count=event_count, **hashes)
    return dict(lock, receipts=[*lock["receipts"], receipt])
