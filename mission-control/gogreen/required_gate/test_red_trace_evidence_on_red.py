"""Ensure the source-owned RED producer always leaves replayable evidence."""
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/gogreen-red-trace.yml"


class SourceOwnedRedEvidenceTests(unittest.TestCase):
    def test_native_proposal_precedes_failing_offline_guard(self):
        content = WORKFLOW.read_text(encoding="utf-8")
        producer = content.index("- name: Trace master history (GET only)")
        proposal = content.index("- name: Admission ledger drift (trust -> authority, offline proposal)")
        checks = content.index("- name: Offline classification and guard tests (fail closed)")
        upload = content.index("- uses: actions/upload-artifact@")
        self.assertLess(producer, proposal)
        self.assertLess(proposal, checks)
        self.assertLess(checks, upload)
        self.assertIn("if: always()", content[checks:upload])
        self.assertIn("if: always()", content[upload:])

    def test_both_original_unittest_populations_remain_mandatory(self):
        content = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            "python -m unittest discover -s mission-control/gogreen/red_trace -p 'test_*.py' -v",
            content,
        )
        self.assertIn(
            "python -m unittest discover -s mission-control/gogreen/required_gate -p 'test_*.py' -v",
            content,
        )
        self.assertIn("python mission-control/gogreen/required_gate/admission.py --root .", content)
        self.assertIn("python mission-control/gogreen/red_trace/red_trace.py", content)
        self.assertIn("permissions:\n  contents: read\n  actions: read", content)

    def test_live_pass_never_runs_per_pr_or_per_merge(self):
        """One pass costs about 370 to 480 of the 1,000 API calls an hour that the whole repo shares."""
        workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        self.assertEqual(set(workflow[True]), {"pull_request", "schedule", "workflow_dispatch"})
        steps = workflow["jobs"]["ledger"]["steps"]
        skip = "github.event_name != 'pull_request'"
        with_token = [s for s in steps if "GITHUB_TOKEN" in s.get("env", {})]
        self.assertEqual(len(with_token), 2)
        self.assertEqual({s.get("if") for s in with_token}, {skip})
        on_pull_request = [s["name"] for s in steps if "run" in s and s.get("if") != skip]
        self.assertEqual(on_pull_request, ["Install source-owned offline YAML parser",
                                           "Offline classification and guard tests (fail closed)"])
