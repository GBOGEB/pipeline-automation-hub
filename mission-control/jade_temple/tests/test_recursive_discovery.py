"""Regression for the supported recursive unittest discovery entry point.

Run from repository root:
    python -m unittest discover -s mission-control/jade_temple -t mission-control
"""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest


class RecursiveDiscoveryTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("yaml"),
                         "the devops suites import PyYAML; the offline sprint venv has none")
    def test_recursive_discovery_reaches_each_suite_without_duplicate_ids(self):
        repo = Path(__file__).resolve().parents[3]
        script = """
import json, unittest
loader = unittest.TestLoader()
suite = loader.discover('mission-control/jade_temple', top_level_dir='mission-control')
def ids(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from ids(test)
        else:
            yield test.id()
print(json.dumps({'errors': loader.errors, 'ids': list(ids(suite))}))
"""
        output = subprocess.check_output([sys.executable, "-c", script],
                                         cwd=repo, text=True)
        result = json.loads(output.splitlines()[-1])
        self.assertEqual(result["errors"], [])
        ids = result["ids"]
        self.assertEqual(len(ids), len(set(ids)))
        for prefix in ("jade_temple.tests.", "jade_temple.devops.tests.",
                       "jade_temple.portfolio_readiness."):
            with self.subTest(prefix=prefix):
                self.assertTrue(any(test.startswith(prefix) for test in ids))
