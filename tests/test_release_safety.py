"""Exercise the release boundary without invoking Git, a remote API or a publisher."""
import io
import os
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from scripts import daily_pricing_release as daily
from scripts import publish_huggingface as hf
from scripts.forward_recovery import RecoveryShellBackend, ReleaseFailure as RecoveryFailure
from tests.test_publish_huggingface import valid_artifacts


class PublicationBoundary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "candidate"
        self.source.mkdir()
        self.remote = valid_artifacts()
        self.write(valid_artifacts(price=4))
        self.head = "a" * 40
        self.reader = Mock(side_effect=lambda *_: self.head)
        self.commit = Mock(return_value="b" * 40)
        self.push = Mock()
        self.log = io.StringIO()

        def checkout(_url, _branch, dest, *_):
            dest.mkdir()
            for name, data in self.remote.items():
                (dest / name).write_bytes(data)

        def changes(dest):
            return tuple(k for k, v in self.remote.items() if (dest / k).read_bytes() != v)

        mocks = patch.multiple(hf, clone_latest=checkout, status_paths=changes,
                               commit_artifacts=self.commit, push_fast_forward=self.push,
                               run_git=Mock(side_effect=AssertionError("unexpected git invocation")))
        mocks.start()
        self.addCleanup(mocks.stop)

    def write(self, files):
        for name, data in files.items():
            (self.source / name).write_bytes(data)

    def publish(self, history=False, **kwargs):
        if history:
            kwargs.update(artifacts=hf.HISTORY_ARTIFACTS, metadata_only_change=lambda *_: False)
        return hf.publish_huggingface(source_dir=self.source, repo_url="unused", token="test",
                                      source_sha="c" * 40, validate_source=lambda _: None,
                                      remote_head_reader=self.reader, output=self.log, **kwargs)

    def preview(self, history=False):
        self.assertEqual(self.publish(history).status, "DRY_RUN_OK")
        self.commit.assert_not_called()
        self.push.assert_not_called()
        return self.log.getvalue().split("HF_PREFLIGHT=")[-1].splitlines()[0]

    def test_exact_approval_once_then_no_op(self):
        receipt = self.preview()
        self.assertEqual(self.publish(dry_run=False, approval=receipt).status, "HF_PUSHED")
        self.remote = valid_artifacts(price=4)
        self.head = "b" * 40
        self.assertEqual(self.publish(dry_run=False, approval=receipt).status, "HF_ALREADY_IN_SYNC")
        self.push.assert_called_once()
        self.commit.assert_called_once()

    def test_approval_scope(self):
        receipt = self.preview()
        for bad in (None, receipt.replace("pricing-", "history-"), receipt + "0"):
            with self.assertRaises(hf.ValidationFailure):
                self.publish(dry_run=False, approval=bad)
        with patch.dict(os.environ, HF_WEBSITE_SHA="different"):
            with self.assertRaises(hf.ValidationFailure):
                self.publish(dry_run=False, approval=receipt)
        self.head = "d" * 40
        with self.assertRaises(hf.ValidationFailure):
            self.publish(dry_run=False, approval=receipt)
        self.head = "a" * 40
        self.write(valid_artifacts(price=8))
        with self.assertRaises(hf.ValidationFailure):
            self.publish(dry_run=False, approval=receipt)
        self.commit.assert_not_called()
        self.push.assert_not_called()

    def test_race_at_push(self):
        receipt = self.preview()
        self.reader.side_effect = [self.head, "e" * 40]
        with self.assertRaises(hf.RemoteChanged):
            self.publish(dry_run=False, approval=receipt)
        self.push.assert_not_called()

    def test_invalid_time_or_rollback(self):
        for stamp in ("2026-10-18T05:29:10+01:00", "bad", "2026-10-18T05:29:11"):
            self.write(valid_artifacts(stamp))
            with self.assertRaises(hf.ValidationFailure):
                self.publish()
        self.write(valid_artifacts())
        self.remote["meta.json"] = b"{}"
        with self.assertRaises(hf.ValidationFailure):
            self.publish()
        self.push.assert_not_called()

    def test_metadata_only(self):
        self.write(valid_artifacts("2026-10-19T04:29:11Z"))
        self.assertEqual(self.publish().status, "HF_ALREADY_IN_SYNC")
        self.commit.assert_not_called()

    def test_history_is_separate_and_append_only(self):
        pricing = self.preview()
        from tests.test_publish_huggingface_history import append_test_day, published_files
        self.remote = published_files()
        self.write(self.remote)
        append_test_day(self.source / "price_snapshots.csv")
        with (self.source / "price_changes.csv").open("ab") as stream:
            stream.write(b"new-event," + self.remote["price_changes.csv"].split(b"\n", 2)[1].split(b",", 1)[1] + b"\n")
        history = self.preview(True)
        with self.assertRaises(hf.ValidationFailure):
            self.publish(True, dry_run=False, approval=pricing)
        self.assertEqual(self.publish(True, dry_run=False, approval=history).status, "HF_PUSHED")
        self.write({hf.HISTORY_ARTIFACTS[0]: b"id,value\n1,3\n"})
        with self.assertRaises(hf.ValidationFailure):
            self.publish(True)
        self.push.assert_called_once()

    def test_recovery_requires_pricing_receipt(self):
        backend = RecoveryShellBackend(Path("."), Path("."), Path("."), "digest")
        state = {"workflow_run_ids": {"publish-huggingface.yml:dry": 12}}
        with patch.object(backend, "_dispatch") as dispatch, patch.object(backend, "_run") as logs:
            for line in ("", "HF_PREFLIGHT=history-" + "0"*64):
                logs.return_value = line
                with self.assertRaises(RecoveryFailure):
                    backend.publish_hf(state, {}, False)
            dispatch.assert_not_called()
            logs.return_value = "HF_PREFLIGHT=pricing-" + "0"*64
            backend.publish_hf(state, {}, False)
            self.assertIn("target=pricing", dispatch.call_args.args[-1])
            self.assertIn("approval=pricing-" + "0"*64, dispatch.call_args.args[-1])


class DailyChannels(unittest.TestCase):
    def test_channel_matrix(self):
        for business in (False, True):
            for channels in ("dataset", "website-dataset", "history"):
                calls = []
                repo = Path("dataset")
                def git(root, op, *args):
                    if op == "show":
                        return "2026-10-18T04:29:11Z" if "--format=%cI" in args else "[]"
                    if op == "rev-parse":
                        return "a"*40
                    if op == "commit":
                        calls.append("website-commit")
                    return ""

                with patch.multiple(daily, git=git, require_checkout=lambda root, _: root,
                                    source_snapshot_id=lambda *_: "snapshot",
                                    classify_changes=lambda *_: [True], command=Mock(),
                                    changed_paths=lambda _: list(daily.WEBSITE_OUTPUTS)):
                    def simulate():
                        return daily.publish_release(
                            repo, Path("web"),
                            lambda *_: SimpleNamespace(website_business_change=business, generated_files=[]),
                            lambda *_: nullcontext((repo, Path("web"))),
                            lambda *_: calls.append("dataset"), lambda *_: calls.append("website"),
                            channels=channels, artifact_check=lambda *_: None)
                    if channels == ("website-dataset" if business else "dataset"):
                        simulate()
                        self.assertEqual(calls, ["website-commit", "website", "dataset"] if business else ["dataset"])
                    else:
                        with self.assertRaisesRegex(daily.ReleaseFailure, "requires channels"):
                            simulate()
                        self.assertEqual(calls, [])

class WorkflowBoundary(unittest.TestCase):
    def test_isolated_targets_and_fail_closed_flags(self):
        path = Path(__file__).resolve().parents[1] / ".github/workflows/publish-huggingface.yml"
        workflow = path.read_text(encoding="utf-8")
        self.assertNotIn(chr(92) + "$" + "{{", workflow)
        self.assertIn("options: [pricing, history]", workflow)
        self.assertIn("default: true", workflow.split("dry_run:", 1)[1].split("permissions:", 1)[0])
        self.assertIn('if [[ "$DRY_RUN" != true ]]', workflow)
        self.assertIn('"$GITHUB_RUN_ATTEMPT" == 1 && -n "$HF_APPROVAL"', workflow)
        for target in ("pricing", "history"):
            command = "python scripts/publish_huggingface.py --target " + target
            steps = [block for block in workflow.split("      - name: ") if command + " --publish" in block]
            self.assertEqual(len(steps), 1)
            preview = command if target == "history" else "python scripts/publish_huggingface.py"
            self.assertIn(f"if: inputs.target == '{target}'\n", steps[0])
            self.assertIn(f"inputs.dry_run == false && '{command} --publish' || '{preview} --dry-run'", steps[0])
            self.assertIn(f"if: inputs.target == '{target}' && inputs.dry_run == false", workflow)
        self.assertEqual(workflow.count(" --publish'"), 2)

    def test_cli_without_mode_is_always_preview(self):
        with patch.dict(os.environ, HF_TOKEN="test"), patch.object(hf, "publish_huggingface") as send:
            for args in ([], ["--dry-run"], ["--target", "history"]):
                with patch("sys.argv", ["publish", *args]):
                    hf.main()
                    self.assertTrue(send.call_args.kwargs["dry_run"])
            with patch.dict(os.environ, HF_APPROVAL="", GITHUB_SHA="a"*40):
                with patch("sys.argv", ["publish", "--publish", "--target", "pricing"]):
                    with self.assertRaises(SystemExit), patch("sys.stderr", io.StringIO()):
                        hf.main()
            self.assertEqual(send.call_count, 3)
