import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/hf-contract-republish.yml"


class HfContractRepublishWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = WORKFLOW.read_text(encoding="utf-8")

    def test_runs_only_for_main_pushes_that_touch_hugging_face_artifacts(self):
        self.assertIn("push:\n    branches: [main]\n    paths:\n      - \"huggingface/**\"", self.workflow)
        for trigger in ("pull_request", "schedule:", "workflow_dispatch:"):
            self.assertNotIn(trigger, self.workflow)

    def test_drift_and_network_errors_are_independent_read_only_checks(self):
        for command in ("check_hf_production_parity.py", "check_hf_history_parity.py"):
            self.assertIn("run: python scripts/" + command, self.workflow)
        self.assertIn("if: always()", self.workflow)
        self.assertIn("contents: read", self.workflow)
        for forbidden in ("gh workflow", "publish_huggingface.py", ": write", "continue-on-error",
                          "github.event.head_commit.message", "HF_TOKEN"):
            self.assertNotIn(forbidden, self.workflow)


if __name__ == "__main__":
    unittest.main()
