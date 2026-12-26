"""Historic P0002 vs N+7 readiness comparison is evidence, not release credit."""
import json
import unittest
from pathlib import Path

def _require(condition, message):
    """Preserve evidence validation even under python -O."""
    if not condition:
        raise AssertionError(message)


ROOT = Path(__file__).resolve().parents[1]
OLDER = ROOT / "data/FOCUS5_POINT_RELEASE_NPLUS7.json"
NEWER = ROOT / "data/FOCUS5_POINT_RELEASE_P0002.json"

def reconcile(older, newer):
    ids = {f"H{i:02d}" for i in range(1, 13)}
    out = {}
    for label, data in (("earlier", older), ("later", newer)):
        _require((data["schema"] == "jade.temple.focus5.readonly/1.0"), 'test_focus5_pulse_reconciliation: invariant at source line 14')
        rows = data["rows"]
        _require((len(rows) == 5), 'test_focus5_pulse_reconciliation: invariant at source line 16')
        _require((len({r["repo"] for r in rows}) == 5), 'test_focus5_pulse_reconciliation: invariant at source line 17')
        _require((all({g["id"] for g in r["gates"]} == ids for r in rows)), 'test_focus5_pulse_reconciliation: invariant at source line 18')
        counts = {state: sum(g["status"] == state for r in rows for g in r["gates"])
                  for state in ("PASS", "FAIL", "UNKNOWN")}
        _require((sum(counts.values()) == 60), 'test_focus5_pulse_reconciliation: invariant at source line 21')
        _require((counts == {"PASS": data["metrics"]["passed"], "FAIL": data["metrics"]["failed"], "UNKNOWN": data["metrics"]["unknown"]}), 'test_focus5_pulse_reconciliation: invariant at source line 22')
        out[label] = counts
    return {"before": out["earlier"], "after": out["later"],
            "delta_pass": out["later"]["PASS"] - out["earlier"]["PASS"],
            "delta_fail": out["later"]["FAIL"] - out["earlier"]["FAIL"],
            "release_admitted": False}

class Focus5PulseReconciliation(unittest.TestCase):
    def test_frozen_evidence_delta_never_creates_release(self):
        before = json.loads(OLDER.read_text(encoding="utf-8"))
        after = json.loads(NEWER.read_text(encoding="utf-8"))
        result = reconcile(before, after)
        self.assertEqual(result["before"], {"PASS": 14, "FAIL": 8, "UNKNOWN": 38})
        self.assertEqual(result["after"], {"PASS": 17, "FAIL": 2, "UNKNOWN": 41})
        self.assertEqual((result["delta_pass"], result["delta_fail"]), (3, -6))
        self.assertFalse(result["release_admitted"])
        self.assertEqual(after["workflow"]["merge_admission"], "HOLD")

    def test_fabricated_pass_without_denominator_rejected(self):
        before = json.loads(OLDER.read_text(encoding="utf-8"))
        after = json.loads(NEWER.read_text(encoding="utf-8"))
        after["rows"][0]["gates"].pop()
        with self.assertRaises(AssertionError):
            reconcile(before, after)

if __name__ == "__main__":
    unittest.main()
