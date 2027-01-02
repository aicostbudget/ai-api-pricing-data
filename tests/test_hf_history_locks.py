"""No external calls. Rehearse rollover, interrupted confirmation and rejection paths."""
import copy
import csv
import io
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from scripts import export_huggingface_history as exp
from scripts import hf_history_locks as locks
from scripts import publish_huggingface as hf


class DayLocks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lock = locks.read_lock()
        cls.base = exp.artifact_contents()

    def test_published_selection_and_tamper(self):
        choice = locks.select_days(exp.SNAPSHOTS_DIR, self.lock)
        self.assertIn("2027-01-01", choice)
        self.assertNotIn("2027-01-01-2", choice)
        for field in ("hf_commit", "events_sha256", "days", "snapshots_sha256", "event_count"):
            bad = copy.deepcopy(self.lock)
            del bad["receipts"][0][field]
            with self.assertRaises(ValueError):
                locks.select_days(exp.SNAPSHOTS_DIR, bad)
        with self.assertRaises(ValueError):
            json.loads('{"days": {}, "days": {}}', object_pairs_hook=locks.unique_object)
        with patch.object(locks, "digest", side_effect=[locks.GENESIS, "bad"]):
            with self.assertRaisesRegex(ValueError, "source changed"):
                locks.select_days(exp.SNAPSHOTS_DIR, self.lock)
        with self.assertRaisesRegex(ValueError, "Published rows"):
            locks.verify_rows(self.lock, self.base |
                              {locks.SNAP: self.base[locks.SNAP].replace(",active,", ",retired,", 1)},
                              exp.csv_text, exp.SNAPSHOT_HEADERS, exp.CHANGE_HEADERS)

    def test_unique_keys_and_day_integrity(self):
        for name, text in self.base.items():
            first = next(csv.reader(io.StringIO(text.splitlines()[1])))
            for change in (False, True):
                row = first.copy()
                if change:
                    row[-1] += "changed"
                out = io.StringIO()
                csv.writer(out).writerow(row)
                with self.assertRaisesRegex(ValueError, "Duplicate"):
                    locks.index_rows(text + out.getvalue(), name == locks.SNAP)
        for sid in ("2027-01-01-2", "2027-01-02"):
            with self.assertRaises(ValueError):
                locks.index_rows("snapshot_date,snapshot_id,provider_id,model_id\n"
                                 "2027-01-01,2027-01-01,p,a\n"
                                 f"2027-01-01,{sid},p,b\n", True)

    def test_utc_close_and_sequence(self):
        with patch.object(locks, "datetime") as clock:
            clock.now.return_value = datetime(2027, 1, 2, 23, 59, 59, tzinfo=timezone.utc)
            with self.assertRaises(ValueError):
                locks.check_cutoff("2027-01-03")
            clock.now.return_value = datetime(2027, 1, 3, tzinfo=timezone.utc)
            locks.check_cutoff("2027-01-03")
            clock.now.assert_called_with(timezone.utc)
            original = self.lock["receipts"][0]
            base = dict(receipts=[original], closed_before="2027-01-03")
            ids = list(original["days"]) + ["2027-01-01-2", "2027-01-01-3", "2027-01-01-10",
                                           "2027-01-02", "2027-01-02-2", "2027-01-02-10", "2027-01-03"]
            with patch.object(locks, "snapshot_ids", return_value=ids):
                # The actual resolver returns a numerically sorted sequence.
                selected = locks.select_days(exp.SNAPSHOTS_DIR, base)
                self.assertEqual(selected[-2:], ["2027-01-01", "2027-01-02-10"])
                # Even without a new manual cutoff, Jan 3 closes Jan 2.
                self.assertEqual(locks.select_days(exp.SNAPSHOTS_DIR, dict(base, closed_before="2027-01-02")), selected)
                ids.insert(0, "2026-12-31")
                with self.assertRaisesRegex(ValueError, "backfill"):
                    locks.select_days(exp.SNAPSHOTS_DIR, base)

    def test_following_day_uses_frozen_prices_and_recovers_receipt(self):
        # Exercise the actual Jan 1 revision under a simulated next observation date.
        parent = self.lock["receipts"][0]
        base = dict(receipts=[parent], closed_before="2027-01-03")
        ids = list(parent["days"]) + ["2027-01-02"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ids[-1]).mkdir()
            (root / ids[-1] / "prices.json").write_bytes(
                (exp.SNAPSHOTS_DIR / "2027-01-01-2/prices.json").read_bytes())
            with patch.object(exp, "read_json", side_effect=lambda path:
                              json.loads((path if path.exists() else exp.SNAPSHOTS_DIR / path.parent.name /
                                          "prices.json").read_bytes())):
                rows = exp.build_snapshot_rows(root, events=[], selected=ids)
            new_day = [r for r in rows if r["snapshot_id"] == ids[-1]]
            self.assertEqual(len(new_day), 227)
            self.assertEqual(sum(r["change_vs_previous_snapshot"] == "dataset_revision" for r in new_day), 7)
            self.assertFalse(any(r["price_change_event_id"] for r in new_day))
            # Reuse the pinned genesis rows and events to avoid deriving past facts from future events.
            frozen = list(csv.DictReader(io.StringIO(self.base[locks.SNAP])))[:sum(v[0] for v in parent["days"].values())]
            events = list(csv.DictReader(io.StringIO(self.base[locks.EVENT])))[:parent["event_count"]]
            contents = {locks.SNAP: exp.csv_text(frozen + new_day, exp.SNAPSHOT_HEADERS),
                        locks.EVENT: exp.csv_text(events, exp.CHANGE_HEADERS)}
            with self.assertRaisesRegex(ValueError, "Unconfirmed"):
                locks.require_receipt(contents, base)
            head = "b" * 40

            def fetch(url, timeout):
                if "/api/datasets/" in url:
                    return io.BytesIO(json.dumps({"sha": head}).encode())
                self.assertIn("/resolve/" + head + "/", url)
                return io.BytesIO(contents[url.split("/")[-1]].encode())

            with patch.object(locks, "urlopen", side_effect=fetch):
                def confirm(lock, data):
                    return locks.confirm(lock, head, data, root, exp.csv_text, exp.SNAPSHOT_HEADERS)
                with self.assertRaisesRegex(ValueError, "bytes differ"):
                    confirm(base, {**contents, locks.EVENT: "changed"})
                confirmed = confirm(base, contents)
                self.assertEqual(confirm(confirmed, contents), confirmed)
                self.assertEqual(len(confirmed["receipts"]), 2)
                locks.require_receipt(contents, confirmed)
                locks.verify_rows(confirmed, contents, exp.csv_text, exp.SNAPSHOT_HEADERS, exp.CHANGE_HEADERS)
            with patch.object(locks, "urlopen", return_value=io.BytesIO(b'{"sha":"drift"}')):
                with self.assertRaisesRegex(ValueError, "HEAD changed"):
                    confirm(base, contents)

    def test_refuse_mutation_backfill_or_second_model_on_closed_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote, source = Path(tmp, "remote"), Path(tmp, "candidate")
            for folder in (remote, source):
                folder.mkdir()
                (folder / locks.EVENT).write_text("event_id\ne1\n")
            header = "snapshot_date,snapshot_id,provider_id,model_id\n"
            day = "2027-01-01,2027-01-01,p,a\n"
            (remote / locks.SNAP).write_text(header + day)
            for value in ("", day.replace(",a", ",b"), day + day, day + day.replace(",a", ",b"),
                          day + "2026-12-31,2026-12-31,p,b\n"):
                (source / locks.SNAP).write_text(header + value)
                with self.assertRaises(hf.ValidationFailure):
                    hf.require_history_superset(source, remote)
