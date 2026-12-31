"""Focus-five pulse observer: one SHA per repo per pulse, previous-pulse workflow
evidence re-checked on the new head only, protection and owner gates never
promoted to PASS, and the snapshot is accepted by rolling5."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("focus5_pulse", ROOT / "tools" / "focus5_pulse.py")
fp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fp)
spec5 = importlib.util.spec_from_file_location("rolling5", ROOT / "tools" / "rolling5.py")
r5 = importlib.util.module_from_spec(spec5)
spec5.loader.exec_module(r5)

NEW = "c" * 40


def fake_github(protected=False, rules=(), runs=(), readme=True, tags=(), started=True, rules_refused=False):
    calls = []

    def lookup(path):
        calls.append(path)
        if path.startswith("repos/O/R/actions/runs/") and "/jobs" in path:
            # started: a runner executed steps; not started: billing/spending-limit refusal
            steps = [{"name": "Run tests", "conclusion": "failure"}] if started else []
            return {"total_count": 1, "jobs": [{"conclusion": "failure", "run_attempt": 1,
                                                "runner_id": 7 if started else 0, "steps": steps}]}
        if path == "repos/O/R":
            return {"default_branch": "main"}
        if path == "repos/O/R/commits/main":
            return {"sha": NEW}
        if path.startswith("repos/O/R/contents"):
            return [{"name": "README.md", "type": "file"}] if readme else [{"name": "x.py", "type": "file"}]
        if path.startswith("repos/O/R/actions/runs?head_sha="):
            assert NEW in path
            return {"workflow_runs": list(runs)}
        if path.startswith("repos/O/R/actions/runs/"):
            return {"path": ".github/workflows/ci.yml"}  # previous-pulse evidence run
        if path == "repos/O/R/branches/main":
            return {"protected": protected}
        if path == "repos/O/R/rules/branches/main":
            if rules_refused:
                raise fp.subprocess.CalledProcessError(
                    1, ["gh", "api", path], stderr=rules_refused if isinstance(rules_refused, str)
                    else "gh: Upgrade to GitHub Pro or make this repository public (HTTP 403)")
            return [{"type": t} for t in rules]
        if path == f"repos/O/R/commits/{NEW}/pulls":
            return []  # head not produced by a merged PR: H09 stays UNKNOWN
        if path.startswith("repos/O/R/git/ref/tags/"):
            return {"object": {"type": "commit", "sha": NEW}}  # lightweight tag
        if path.startswith("repos/O/R/tags"):
            return [{"name": t, "commit": {"sha": NEW}} for t in tags]
        raise AssertionError(path)

    lookup.calls = calls
    return lookup


PREV = {"repo": "O/R", "rank": 1, "gates": [
    {"id": "H05", "status": "FAIL", "evidence": "https://github.com/O/R/actions/runs/123", "reason": "old"}]}


def run(path, conclusion, created="2026-10-25T00:00:00Z"):
    return {"path": path, "name": "CI", "status": "completed", "conclusion": conclusion, "id": 9,
            "run_attempt": 1, "html_url": "https://github.com/O/R/actions/runs/9", "created_at": created}


class Focus5PulseTests(unittest.TestCase):
    def gates(self, row):
        return {g["id"]: g["status"] for g in row["gates"]}

    def test_previous_workflow_is_rechecked_on_the_new_head(self):
        row = fp.observe_repo("O/R", PREV, fake_github(runs=[run(".github/workflows/ci.yml", "success")]))
        self.assertEqual(row["source_sha"], NEW)
        self.assertEqual(self.gates(row)["H05"], "PASS")
        self.assertEqual(self.gates(row)["H04"], "UNKNOWN")  # no previous evidence for H04

    def test_latest_completed_run_wins_and_missing_run_is_unknown(self):
        runs = [run(".github/workflows/ci.yml", "success", "2026-10-25T01:00:00Z"),
                run(".github/workflows/ci.yml", "failure", "2026-10-25T02:00:00Z")]
        self.assertEqual(self.gates(fp.observe_repo("O/R", PREV, fake_github(runs=runs)))["H05"], "FAIL")
        self.assertEqual(self.gates(fp.observe_repo("O/R", PREV, fake_github(runs=[])))["H05"], "UNKNOWN")

    def test_pending_newer_run_invalidates_old_completed_green(self):
        path = ".github/workflows/ci.yml"
        old = run(path, "success", "2026-10-25T01:00:00Z")
        pending = dict(run(path, None, "2026-10-25T02:00:00Z"),
                       id=10, status="queued")
        row = fp.observe_repo("O/R", PREV, fake_github(runs=[pending, old]))
        self.assertEqual(self.gates(row)["H05"], "UNKNOWN")

    def test_rerun_attempt_start_not_original_creation_orders_evidence(self):
        path = ".github/workflows/ci.yml"
        newer_creation = dict(run(path, "success", "2026-10-25T02:00:00Z"), id=10)
        rerun = dict(run(path, "failure", "2026-10-25T01:00:00Z"),
                     run_attempt=2, run_started_at="2026-10-25T03:00:00Z")
        # The default fixture jobs are attempt 1; retain failure when their attempt
        # identity differs from the observed failure.
        row = fp.observe_repo("O/R", PREV, fake_github(runs=[newer_creation, rerun]))
        self.assertEqual(self.gates(row)["H05"], "FAIL")

    def test_unbound_rerun_attempt_never_inherits_green(self):
        path = ".github/workflows/ci.yml"
        old = dict(run(path, "success", "2026-10-25T02:00:00Z"), id=10)
        for stamp in (None, "invalid"):
            with self.subTest(stamp=stamp):
                rerun = dict(run(path, "success", "2026-10-25T01:00:00Z"),
                             run_attempt=2, run_started_at=stamp)
                row = fp.observe_repo("O/R", PREV, fake_github(runs=[old, rerun]))
                self.assertEqual(self.gates(row)["H05"], "UNKNOWN")

    def test_tied_conflicting_attempts_and_pending_declared_gate_are_unknown(self):
        path = ".github/workflows/ci.yml"
        good = run(path, "success")
        bad = dict(run(path, "failure"), id=10)
        pending = dict(run(path, "success", "2026-10-25T02:00:00Z"),
                       id=11, status="in_progress")
        declared = {"H05": [path]}
        for runs in ([good, bad], [bad, good], [good, pending]):
            with self.subTest(runs=runs):
                row = fp.observe_repo("O/R", None, fake_github(runs=runs), declared)
                self.assertEqual(self.gates(row)["H05"], "UNKNOWN")

    def test_protection_never_passes_h08_and_owner_gates_stay_unknown(self):
        open_repo = self.gates(fp.observe_repo("O/R", None, fake_github()))
        self.assertEqual(open_repo["H08"], "FAIL")
        guarded = self.gates(fp.observe_repo("O/R", None, fake_github(True, ["pull_request"], tags=["v1"])))
        self.assertEqual(guarded["H08"], "UNKNOWN")
        for gid in ("H03", "H07", "H09", "H10", "H11", "H12"):
            self.assertEqual(guarded[gid], "UNKNOWN", gid)

    def test_unreadable_rulesets_make_h08_unknown_never_fail(self):
        for protected in (False, True):
            row = fp.observe_repo("O/R", None, fake_github(protected, rules_refused=True))
            h08 = next(g for g in row["gates"] if g["id"] == "H08")
            self.assertEqual(h08["status"], "UNKNOWN", protected)
            self.assertIn("Upgrade to GitHub Pro", h08["reason"])
            self.assertIn(f"classic protection={protected}", h08["reason"])

    def test_other_ruleset_api_failures_stop_the_pulse(self):
        for err in ("gh: Bad credentials (HTTP 401)", "gh: API rate limit exceeded (HTTP 403)",
                    "gh: Server Error (HTTP 502)"):
            with self.assertRaises(fp.subprocess.CalledProcessError, msg=err):
                fp.observe_repo("O/R", None, fake_github(True, rules_refused=err))

    def test_h10_h11_need_a_declaration_and_never_use_previous_pulse(self):
        prev = {"repo": "O/R", "gates": [{"id": "H10", "status": "PASS",
                                          "evidence": "https://github.com/O/R/actions/runs/123", "reason": "old"}]}
        runs = [run(".github/workflows/ci.yml", "success")]
        g = fp.observe_repo("O/R", prev, fake_github(True, ["pull_request"], runs=runs))["gates"]
        h10 = next(x for x in g if x["id"] == "H10")
        self.assertEqual(h10["status"], "UNKNOWN")
        self.assertIn("No workflow declared for H10", h10["reason"])
        declared = {"H10": [".github/workflows/ci.yml"], "H11": [".github/workflows/missing.yml"]}
        got = self.gates(fp.observe_repo("O/R", None, fake_github(True, ["pull_request"], runs=runs), declared))
        self.assertEqual((got["H10"], got["H11"]), ("PASS", "UNKNOWN"))

    def test_head_sha_is_read_once_per_repo(self):
        gh = fake_github()
        fp.observe_repo("O/R", None, gh)
        self.assertEqual(gh.calls.count("repos/O/R/commits/main"), 1)

    def test_declared_workflows_override_previous_pulse_and_all_must_pass(self):
        declared = {"H05": [".github/workflows/a.yml", ".github/workflows/b.yml"]}
        both = [run(".github/workflows/a.yml", "success"), run(".github/workflows/b.yml", "success")]
        g = self.gates(fp.observe_repo("O/R", PREV, fake_github(runs=both), declared))
        self.assertEqual(g["H05"], "PASS")
        one = [run(".github/workflows/a.yml", "success")]  # b.yml never ran on this SHA
        self.assertEqual(self.gates(fp.observe_repo("O/R", PREV, fake_github(runs=one), declared))["H05"], "UNKNOWN")
        # the previous-pulse workflow (ci.yml) succeeding does not stand in for a declared one
        prev_only = [run(".github/workflows/ci.yml", "success")]
        self.assertEqual(self.gates(fp.observe_repo("O/R", PREV, fake_github(runs=prev_only), declared))["H05"], "UNKNOWN")

    def test_any_declared_failure_fails_and_cancelled_is_unknown(self):
        declared = {"H06": [".github/workflows/a.yml", ".github/workflows/b.yml"]}
        mixed = [run(".github/workflows/a.yml", "success"), run(".github/workflows/b.yml", "failure")]
        self.assertEqual(self.gates(fp.observe_repo("O/R", None, fake_github(runs=mixed), declared))["H06"], "FAIL")
        for c in ("cancelled", "skipped", None):
            runs = [run(".github/workflows/a.yml", "success"), run(".github/workflows/b.yml", c)]
            self.assertEqual(self.gates(fp.observe_repo("O/R", None, fake_github(runs=runs), declared))["H06"], "UNKNOWN", c)

    def test_failed_run_whose_jobs_never_started_is_unknown_not_fail(self):
        declared = {"H05": [".github/workflows/a.yml"]}
        failed = [run(".github/workflows/a.yml", "failure")]
        refused = fp.observe_repo("O/R", None, fake_github(runs=failed, started=False), declared)
        g = {x["id"]: x for x in refused["gates"]}
        self.assertEqual(g["H05"]["status"], "UNKNOWN")
        self.assertIn("not_started", g["H05"]["reason"])
        self.assertFalse([b for b in refused["blockers"] if b.startswith("H05")])
        executed = fp.observe_repo("O/R", None, fake_github(runs=failed, started=True), declared)
        self.assertEqual(self.gates(executed)["H05"], "FAIL")
        # previous-pulse fallback evidence gets the same treatment
        self.assertEqual(self.gates(fp.observe_repo("O/R", PREV, fake_github(
            runs=[run(".github/workflows/ci.yml", "failure")], started=False)))["H05"], "UNKNOWN")

    def test_unstarted_rerun_cannot_mask_earlier_evidence_on_the_same_sha(self):
        # 2026-11-22: a scheduled run refused for billing landed after the push run that
        # succeeded on the same head; the refusal proves nothing and must not hide it.
        def with_runs(runs, started_ids):
            base = fake_github(runs=runs)

            def lookup(path):
                if "/actions/runs/" in path and "/jobs" in path:
                    rid = int(path.split("/actions/runs/")[1].split("/")[0])
                    steps = [{"name": "t", "conclusion": "failure"}] if rid in started_ids else []
                    return {"total_count": 1, "jobs": [{"run_attempt": 1, "steps": steps}]}
                return base(path)
            return lookup

        def r(conclusion, rid, t):
            return dict(run(".github/workflows/a.yml", conclusion, f"2026-11-2{t}T00:00:00Z"), id=rid,
                        html_url=f"https://github.com/O/R/actions/runs/{rid}")
        declared = {"H05": [".github/workflows/a.yml"]}
        cases = [
            ([r("success", 1, 0), r("failure", 2, 2)], set(), "PASS", "runs/1"),        # refusal after success
            ([r("failure", 1, 0), r("failure", 2, 2)], {1}, "FAIL", "runs/1"),          # real failure survives
            ([r("success", 1, 0), r("failure", 2, 2)], {2}, "FAIL", "runs/2"),          # later real failure wins
            ([r("failure", 1, 0), r("failure", 2, 2)], set(), "UNKNOWN", None),         # nothing ever started
            ([r("success", 1, 0), r("failure", 2, 1), r("failure", 3, 2)], set(), "PASS", "runs/1"),
            ([r("success", 1, 0), r("failure", 2, 2), r("failure", 3, 2)], {2}, "FAIL", "runs/2"),
            ([r("failure", 3, 2), r("success", 1, 0), r("failure", 2, 2)], {3}, "FAIL", "runs/3"),
            ([r("failure", 3, 2), r("success", 1, 0), r("failure", 2, 2)], set(), "PASS", "runs/1"),
        ]
        for runs, started, want, url in cases:
            g = {x["id"]: x for x in fp.observe_repo("O/R", None, with_runs(runs, started), declared)["gates"]}
            self.assertEqual(g["H05"]["status"], want, (want, started))
            if url:
                self.assertIn(url, g["H05"]["evidence"])

    def test_started_job_on_a_later_page_keeps_the_failure(self):
        # 150 jobs: page 1 holds 100 never-started jobs, page 2 one job that ran and failed.
        calls = []

        def jobs_lookup(path):
            calls.append(path)
            page = int(path.rsplit("page=", 1)[1])
            idle = {"conclusion": "skipped", "run_attempt": 1, "steps": []}
            ran = {"conclusion": "failure", "run_attempt": 1, "steps": [{"name": "Run tests"}]}
            jobs = [idle] * 100 if page == 1 else [idle] * 49 + [ran]
            return {"total_count": 150, "jobs": jobs}

        self.assertTrue(fp.any_job_started("O/R", 9, 1, jobs_lookup))
        self.assertEqual(len(calls), 2)
        self.assertTrue(all("/attempts/1/jobs?" in call for call in calls))
        latest = {"a.yml": run("a.yml", "failure")}
        fp.mark_unstarted_failures("O/R", latest, ["a.yml"], jobs_lookup)
        self.assertEqual(latest["a.yml"]["conclusion"], "failure")

    def test_job_from_another_attempt_cannot_clear_failure(self):
        latest = {"a.yml": run("a.yml", "failure")}

        def jobs_lookup(path):
            page = int(path.rsplit("page=", 1)[1])
            if page == 1:
                jobs = [{"run_attempt": 1, "steps": []}] * 100
            else:
                jobs = [{"run_attempt": 2, "steps": []}]
            return {"total_count": 101, "jobs": jobs}

        fp.mark_unstarted_failures("O/R", latest, ["a.yml"], jobs_lookup)
        self.assertEqual(latest["a.yml"]["conclusion"], "failure")

    def test_all_pages_unstarted_is_not_started_and_paging_stops(self):
        calls = []

        def jobs_lookup(path):
            calls.append(path)
            page = int(path.rsplit("page=", 1)[1])
            return {"total_count": 130, "jobs": [{"run_attempt": 1, "steps": []}] * (100 if page == 1 else 30)}

        self.assertFalse(fp.any_job_started("O/R", 9, 1, jobs_lookup))
        self.assertEqual(len(calls), 2)

    def test_incomplete_pagination_keeps_failure(self):
        responses = [
            ("short page before total_count", [
                {"total_count": 150, "jobs": [{"run_attempt": 1, "steps": []}] * 100},
                {"total_count": 150, "jobs": [{"run_attempt": 1, "steps": []}] * 5},
            ]),
            ("missing total_count", [
                {"jobs": [{"run_attempt": 1, "steps": []}] * 100},
            ]),
        ]
        for label, pages in responses:
            with self.subTest(response=label):
                latest = {"a.yml": run("a.yml", "failure")}
                fp.mark_unstarted_failures(
                    "O/R", latest, ["a.yml"], lambda _path: pages.pop(0)
                )
                self.assertEqual(latest["a.yml"]["conclusion"], "failure")

    def test_evidence_run_past_the_first_page_of_head_runs_counts(self):
        # 130 runs on the head: 100 scheduled runs on page 1, the declared push run on page 2.
        declared = {"H05": [".github/workflows/a.yml"]}
        sched = [dict(run(".github/workflows/sched.yml", "success"), id=i) for i in range(100)]
        page2 = [dict(run(".github/workflows/sched.yml", "success"), id=200 + i) for i in range(29)]
        page2.append(run(".github/workflows/a.yml", "success"))
        base = fake_github()
        pages = []

        def lookup(path):
            if path.startswith("repos/O/R/actions/runs?head_sha="):
                n = int(path.rsplit("page=", 1)[1])
                pages.append(n)
                return {"total_count": 130, "workflow_runs": sched if n == 1 else page2}
            return base(path)

        self.assertEqual(self.gates(fp.observe_repo("O/R", None, lookup, declared))["H05"], "PASS")
        self.assertEqual(pages, [1, 2])

    def test_registry_rejects_owner_gates_and_unstated_evidence(self):
        ok = {"schema": "jade.focus5.gate_evidence_registry.v1",
              "repos": {"O/R": {"H05": [{"workflow": ".github/workflows/a.yml", "proves": "tests"}]}}}
        self.assertEqual(fp.validate_registry(ok), {"O/R": {"H05": [".github/workflows/a.yml"]}})
        bad = [("H09", ".github/workflows/a.yml", "tests"), ("H07", ".github/workflows/a.yml", "scan"),
               ("H05", "scripts/a.yml", "tests"), ("H05", ".github/workflows/a.yml", " ")]
        for gid, wfp, proves in bad:
            reg = {"schema": ok["schema"], "repos": {"O/R": {gid: [{"workflow": wfp, "proves": proves}]}}}
            with self.assertRaises(ValueError, msg=(gid, wfp)):
                fp.validate_registry(reg)
        dup = {"schema": ok["schema"], "repos": {"O/R": {"H05": ok["repos"]["O/R"]["H05"] * 2}}}
        with self.assertRaises(ValueError):
            fp.validate_registry(dup)

    def test_committed_registry_is_valid_and_covers_only_the_window(self):
        import json
        reg = fp.load_registry(ROOT)
        window = json.loads((ROOT / fp.WINDOW).read_text(encoding="utf-8"))["window"]["current"]
        self.assertTrue(reg)
        self.assertLessEqual(set(reg), set(window))

    def test_snapshot_shape_is_accepted_by_rolling5(self):
        prev = {"schema": "s", "source": {"observed_date": "2026-10-19"}, "metrics": {}, "rows": [PREV]}
        snap = fp.build_snapshot(prev, ["O/R"], "2026-10-25", fake_github())
        rows = r5.rows_of(snap)
        self.assertEqual(rows["O/R"]["source_sha"], NEW)
        self.assertEqual(snap["metrics"]["required_gate_total"], 12)
        self.assertEqual(snap["metrics"]["required_gate_count_per_repo"],
                         len(r5.REQUIRED_GATES))
        self.assertIsNone(snap["metrics"]["globally_admitted_point_release"])
        self.assertFalse(snap["source"]["release_authority_transfer"])


if __name__ == "__main__":
    unittest.main()
