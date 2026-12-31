"""CI availability probe: refusals require positive infrastructure annotations, never
conclusions or zero steps alone; skipped runs and stale history prove nothing either way."""
import importlib.util
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ci_availability", ROOT / "tools" / "ci_availability.py")
ca = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ca)

NOW = "2026-11-28T16:00:00Z"
BILL = "The job was not started because your account is locked due to a billing issue."


def run(rid, conclusion, day=28, hour=10):
    return {"id": rid, "run_attempt": 1, "conclusion": conclusion, "created_at": f"2026-11-{day:02d}T{hour:02d}:00:00Z",
            "html_url": f"https://github.com/O/R/actions/runs/{rid}"}


def fake(runs, started=(), note=BILL, unreadable=False):
    def lookup(path):
        if unreadable:
            raise subprocess.CalledProcessError(1, ["gh"])
        if path.startswith("repos/O/R/actions/runs?"):
            return {"workflow_runs": list(runs)}
        if "/attempts/" in path and "/jobs" in path:
            rid = int(path.split("/actions/runs/")[1].split("/")[0])
            attempt = int(path.split("/attempts/")[1].split("/")[0])
            steps = [{"name": "s"}] if rid in started or any(r["id"] == rid and r["conclusion"] == "success" for r in runs) else []
            return {"total_count": 1, "jobs": [{"id": 1000 + rid, "run_attempt": attempt, "steps": steps}]}
        if path.startswith("repos/O/R/check-runs/"):
            return [{"message": note}] if note else []
        raise AssertionError(path)
    return lookup


def probe(*a, **kw):
    return ca.probe_repo("O/R", fake(*a, **kw), now=NOW)


class Probe(unittest.TestCase):
    def test_all_refused_is_refused_with_billing_reason(self):
        r = probe([run(1, "failure"), run(2, "cancelled", hour=9)])
        self.assertEqual((r["state"], r["reason"], r["executed"], r["refused"]), ("REFUSED", "BILLING_LOCK", 0, 2))
        self.assertEqual(r["reason_text"], BILL)

    def test_skipped_runs_never_read_as_executed(self):
        # 2026-11-28: skipped workflow_run re-checks sat newest and made the hub look RECOVERING
        r = probe([run(1, "skipped", hour=12), run(2, "failure")])
        self.assertEqual(r["state"], "REFUSED")
        self.assertEqual(r["probed"], 1)
        self.assertEqual(probe([run(1, "skipped")])["state"], "IDLE")

    def test_real_failure_is_execution_not_refusal(self):
        self.assertEqual(probe([run(1, "failure")], started={1})["state"], "AVAILABLE")

    def test_degraded_recovering_and_reason_classes(self):
        self.assertEqual(probe([run(2, "failure", hour=12), run(1, "success")])["state"], "DEGRADED")
        self.assertEqual(probe([run(2, "success", hour=12), run(1, "failure")])["state"], "RECOVERING")
        self.assertEqual(probe([run(1, "failure")], note="Spending limit reached")["reason"], "SPENDING_LIMIT")
        self.assertEqual(probe([run(1, "failure")], note=None)["state"], "UNKNOWN")
        self.assertEqual(probe([run(1, "failure")], note="No hosted runner available")["reason"], "RUNNER_UNAVAILABLE")

    def test_zero_step_non_refusals_do_not_hold(self):
        for conclusion, note in (("cancelled", None), ("cancelled", "Concurrency cancellation"),
                                 ("failure", "Invalid workflow file"), ("failure", None)):
            with self.subTest(conclusion=conclusion, note=note):
                row = probe([run(1, conclusion)], note=note)
                self.assertEqual((row["state"], row["refused"], row["unknown"]), ("UNKNOWN", 0, 1))
                obs = ca.observe(("O/R",), fake([run(1, conclusion)], note=note), now=NOW)
                self.assertNotEqual(obs["fleet_state"], "REFUSED")
                self.assertFalse(obs["pulse_advice"].startswith("HOLD"))

    def test_inconclusive_job_population_does_not_prove_available(self):
        for jobs, total in (([{"id": 10, "run_attempt": 2, "steps": []}], 1),
                            ([{"id": 10, "run_attempt": 1, "steps": []}], 2)):
            with self.subTest(jobs=jobs, total=total):
                def lookup(path):
                    if "/actions/runs?" in path:
                        return {"workflow_runs": [run(1, "failure")]}
                    if "/attempts/1/jobs" in path:
                        return {"total_count": total, "jobs": jobs}
                    raise AssertionError(path)
                r = ca.probe_repo("O/R", lookup, now=NOW)
                self.assertEqual((r["state"], r["executed"], r["unknown"]), ("UNKNOWN", 0, 1))

    def test_refusal_annotation_on_later_same_attempt_job(self):
        def lookup(path):
            if "/actions/runs?" in path:
                return {"workflow_runs": [run(1, "failure")]}
            if "/attempts/1/jobs" in path:
                return {"total_count": 2, "jobs": [
                    {"id": 10, "run_attempt": 1, "steps": [], "conclusion": "skipped"},
                    {"id": 11, "run_attempt": 1, "steps": [], "conclusion": "failure"}]}
            if "/check-runs/10/annotations" in path:
                return []
            if "/check-runs/11/annotations" in path:
                return [{"message": BILL}]
            raise AssertionError(path)
        r = ca.probe_repo("O/R", lookup, now=NOW)
        self.assertEqual((r["state"], r["reason"], r["refused"]), ("REFUSED", "BILLING_LOCK", 1))

    def test_mixed_unknown_and_refusal_does_not_hold(self):
        self.assertEqual(ca.fleet_state([{"state": "REFUSED"}, {"state": "UNKNOWN"}]), "PARTIAL")
        self.assertEqual(ca.fleet_state([{"state": "UNKNOWN"}]), "UNKNOWN")

    def test_rerun_freshness_and_chronological_order_use_attempt_start(self):
        rerun = dict(run(1, "success", day=1), run_attempt=2,
                     run_started_at="2026-11-28T15:00:00Z")
        recent = run(2, "failure", hour=12)
        row = probe([recent, rerun])
        self.assertEqual(row["state"], "RECOVERING")
        self.assertEqual(row["newest_run_at"], rerun["run_started_at"])
        self.assertEqual(row["last_executed_at"], rerun["run_started_at"])
        self.assertEqual(probe([rerun])["state"], "AVAILABLE")
        self.assertEqual(ca.fleet_state([probe([rerun])]), "AVAILABLE")

    def test_rerun_without_qualified_timestamp_is_unknown(self):
        for timestamp in (None, "invalid"):
            with self.subTest(timestamp=timestamp):
                rerun = dict(run(1, "success", day=1), run_attempt=2,
                             run_started_at=timestamp)
                row = probe([run(2, "success"), rerun])
                self.assertEqual(row["state"], "UNKNOWN")
                self.assertIsNone(row["newest_run_at"])
                self.assertIsNone(row["newest_age_days"])

    def test_refusal_timestamps_use_attempt_start(self):
        rerun = dict(run(1, "failure", day=1), run_attempt=2,
                     run_started_at="2026-11-28T14:00:00Z")
        row = probe([rerun])
        self.assertEqual(row["state"], "REFUSED")
        self.assertEqual(row["earliest_refused_in_probe_at"], rerun["run_started_at"])

    def test_stale_and_unreadable_make_no_claim(self):
        self.assertEqual(probe([run(1, "success", day=1)])["state"], "STALE")
        self.assertEqual(probe([], unreadable=True)["state"], "UNREADABLE")


class Fleet(unittest.TestCase):
    def rows(self, *states):
        return [{"state": s} for s in states]

    def test_fleet_state(self):
        f = ca.fleet_state
        self.assertEqual(f(self.rows("REFUSED", "UNREADABLE", "STALE")), "REFUSED")
        self.assertEqual(f(self.rows("REFUSED", "AVAILABLE")), "PARTIAL")
        self.assertEqual(f(self.rows("AVAILABLE", "IDLE")), "AVAILABLE")
        self.assertEqual(f(self.rows("UNREADABLE", "STALE")), "UNKNOWN")

    def test_observation_holds_pulse_when_refused(self):
        obs = ca.observe(("O/R",), fake([run(1, "failure")]), now=NOW)
        self.assertEqual(obs["fleet_state"], "REFUSED")
        self.assertTrue(obs["pulse_advice"].startswith("HOLD"))
        self.assertEqual(obs["schema"], ca.SCHEMA)


if __name__ == "__main__":
    unittest.main()
