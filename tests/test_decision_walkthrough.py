import subprocess
import sys
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DecisionWalkthroughTests(unittest.TestCase):
    def test_archived_decisions_cover_pass_fail_and_inconclusive(self):
        result = subprocess.run(
            [sys.executable, "-m", "examples.decision_walkthrough"],
            cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout, (
            "scenario,status,exit_code,blocker_layer,blocker_rate_mrps\n"
            "observed-pass,pass,0,,\n"
            "observed-fail,fail,1,observed,8000\n"
            "reliability-inconclusive,inconclusive,2,reliability,8000\n"
        ))


if __name__ == "__main__":
    unittest.main()
