"""Runtime evidence guards must remain effective when Python optimizes assertions."""
import ast
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = (
    "site/build_dashboard.py", "site/build_green.py", "site/build_burndown.py",
    "tools/eight_point_contract.py", "tools/run_nplus1_browser_qa.py",
    "tools/run_nplus2_browser_qa.py", "tools/run_eight_browser_qa.py",
)


class RuntimeInvariantTests(unittest.TestCase):
    def test_production_validation_not_elided_by_optimization(self):
        for rel in RUNTIME:
            with self.subTest(path=rel):
                tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
                self.assertFalse(any(isinstance(node, ast.Assert) for node in ast.walk(tree)))

    def test_negative_controls_in_optimized_interpreter(self):
        for pattern in ("test_jade_nplus1.py", "test_focus5_pulse_reconciliation.py"):
            with self.subTest(pattern=pattern):
                result = subprocess.run(
                    [sys.executable, "-O", "-m", "unittest", "discover",
                     "-s", str(ROOT / "tests"), "-p", pattern],
                    text=True, capture_output=True, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("Ran ", result.stderr)


if __name__ == "__main__":
    unittest.main()
