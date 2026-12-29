"""FOCUS5 evidence channels H03/H09/H10/H11/H12: PASS only on live, exact-head,
owner-or-independent evidence; every forgeable or partial shape stays UNKNOWN."""
import importlib.util
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("gate_evidence", ROOT / "tools" / "gate_evidence.py")
ge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ge)
spec2 = importlib.util.spec_from_file_location("focus5_pulse", ROOT / "tools" / "focus5_pulse.py")
fp = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(fp)

HEAD, OTHER, PRHEAD = "a" * 40, "b" * 40, "c" * 40
R = "O/R"


def user(login, kind="User"):
    return {"login": login, "type": kind}


def review(login, state, commit=PRHEAD, kind="User"):
    return {"user": user(login, kind), "state": state, "commit_id": commit, "html_url": f"https://x/{login}"}


def fake(pulls=(), reviews=(), tag_objs=None, releases=None, compare="ahead"):
    """tag_objs: name -> git tag object (None = lightweight); releases: name -> release."""
    tag_objs, releases = tag_objs or {}, releases or {}

    def lookup(path):
        if path == f"repos/{R}/commits/{HEAD}/pulls":
            return list(pulls)
        if path.startswith(f"repos/{R}/pulls/") and "/reviews" in path:
            return list(reviews) if "page=1" in path else []
        if path.startswith(f"repos/{R}/git/ref/tags/"):
            name = path.rsplit("/tags/", 1)[1]
            obj = tag_objs[name]
            return {"object": {"type": "commit", "sha": HEAD}} if obj is None else {"object": {"type": "tag", "sha": "t-" + name}}
        if path.startswith(f"repos/{R}/git/tags/t-"):
            name = path.rsplit("/t-", 1)[1]
            obj = tag_objs[name]
            return dict(obj, tag=obj["tag"] or name)
        if path.startswith(f"repos/{R}/releases/tags/"):
            name = path.rsplit("/tags/", 1)[1]
            if name not in releases:
                raise subprocess.CalledProcessError(1, ["gh"])
            return releases[name]
        if path == f"repos/{R}/compare/{OTHER}...{HEAD}":
            if compare is None:
                raise subprocess.CalledProcessError(1, ["gh"])
            return {"status": compare}
        raise AssertionError(path)
    return lookup


def tag(name, sha=HEAD):
    return {"name": name, "commit": {"sha": sha}}


OWNER_EMAIL = "1+O@users.noreply.github.com"  # repo owner "O" (R = "O/R")
MALLORY = "7+mallory@users.noreply.github.com"


def tobj(sha=HEAD, verified=True, message="", email=OWNER_EMAIL, name=None):
    """name: the name signed inside the tag object; None = the ref it is served under (see fake)."""
    return {"tag": name, "object": {"sha": sha}, "verification": {"verified": verified, "reason": "valid" if verified else "unsigned"},
            "message": message, "tagger": {"name": "owner", "email": email}}


MERGED = {"number": 7, "user": user("owner"), "head": {"sha": PRHEAD}, "merged_at": "2026-11-20T00:00:00Z",
          "merge_commit_sha": HEAD}


class H09(unittest.TestCase):
    def status(self, **kw):
        return ge.evaluate_h09(R, HEAD, fake(**kw))

    def test_independent_approval_on_final_head_passes(self):
        self.assertEqual(self.status(pulls=[MERGED], reviews=[review("alice", "APPROVED")])[0], "PASS")

    def test_head_not_from_merged_pr_is_unknown(self):
        self.assertEqual(self.status(pulls=[])[0], "UNKNOWN")
        unmerged = dict(MERGED, merged_at=None)
        self.assertEqual(self.status(pulls=[unmerged], reviews=[review("alice", "APPROVED")])[0], "UNKNOWN")
        other = dict(MERGED, merge_commit_sha=OTHER)
        self.assertEqual(self.status(pulls=[other], reviews=[review("alice", "APPROVED")])[0], "UNKNOWN")

    def test_author_bot_and_comment_reviews_never_count(self):
        for rv in (review("owner", "APPROVED"), review("codex[bot]", "APPROVED", kind="Bot"),
                   review("alice", "COMMENTED")):
            st, _, why = self.status(pulls=[MERGED], reviews=[rv])
            self.assertEqual(st, "UNKNOWN", rv)
            self.assertIn("no APPROVED review", why)

    def test_stale_approval_and_later_change_request_block(self):
        st, _, why = self.status(pulls=[MERGED], reviews=[review("alice", "APPROVED", commit=OTHER)])
        self.assertEqual(st, "UNKNOWN")
        self.assertIn("not on the final head", why)
        st, _, why = self.status(pulls=[MERGED], reviews=[review("alice", "APPROVED"), review("bob", "CHANGES_REQUESTED")])
        self.assertEqual(st, "UNKNOWN")
        self.assertIn("bob", why)
        # the same reviewer's later approval supersedes their change request
        self.assertEqual(self.status(pulls=[MERGED], reviews=[review("bob", "CHANGES_REQUESTED"),
                                                               review("bob", "APPROVED")])[0], "PASS")


CQ = ".github/workflows/codeql.yml"
SEC = "jade-security/r1"
ACCEPT = "JADE-H07 accepted\nScan: 11\n"


def scan_run(rid=11, conclusion="success"):
    return {"id": rid, "conclusion": conclusion}


def analysis(sha=HEAD, error="", rules=50, key=CQ + ":analyze", tool="CodeQL", category="python"):
    return {"commit_sha": sha, "error": error, "rules_count": rules, "analysis_key": key,
            "tool": {"name": tool}, "category": category}


def alert(level=None, severity="warning", sha=HEAD, ref="refs/heads/main"):
    return {"rule": {"security_severity_level": level, "severity": severity},
            "most_recent_instance": {"commit_sha": sha, "ref": ref}}


def refuse(text):
    return subprocess.CalledProcessError(1, ["gh"], stderr=text)


class H07(unittest.TestCase):
    def run_gate(self, history=None, tags=(SEC,), obj=None, analyses=None, alerts=(),
                 branch_heads=(HEAD, HEAD)):
        obj = obj or tobj(message=ACCEPT)
        inner = fake(tag_objs={SEC: obj})
        analyses = [analysis()] if analyses is None else analyses

        heads = iter(branch_heads)

        def lookup(path):
            if path == f"repos/{R}/branches/main":
                return {"commit": {"sha": next(heads)}}
            for part, data in (("/code-scanning/analyses", analyses), ("/code-scanning/alerts", alerts)):
                if part in path:
                    self.assertIn("ref=refs/heads/main", path)
                    if isinstance(data, Exception):
                        raise data
                    page = int(path.rsplit("page=", 1)[1])
                    return list(data[(page - 1) * 100:page * 100])
            return inner(path)
        return ge.evaluate_h07(R, "main", HEAD, [tag(t) for t in tags],
                               {CQ: [scan_run()]} if history is None else history, lookup)

    def refused(self, expect, **kw):
        status, url, why = self.run_gate(**kw)
        self.assertEqual((status, url), ("UNKNOWN", None), why)
        self.assertIn(expect, why)

    def test_clean_scan_with_owner_signed_acceptance_passes(self):
        status, url, _ = self.run_gate(alerts=[alert("medium"), alert("low", "note")])
        self.assertEqual(status, "PASS")
        self.assertIn(SEC, url)

    def test_scan_alone_never_passes(self):
        self.refused("acceptance is missing", tags=())

    def test_acceptance_without_a_green_scan_never_passes(self):
        self.refused("no CodeQL workflow", history={})
        self.refused("no CodeQL workflow", history={".github/workflows/tests.yml": [scan_run()]})
        self.refused("no CodeQL workflow", history={CQ: [scan_run(conclusion="failure")]})
        # a later run that failed or is still running supersedes the accepted one
        for later in ("failure", "not_completed", "cancelled"):
            self.refused("no CodeQL workflow", history={CQ: [scan_run(), scan_run(12, later)]})

    def test_a_later_successful_scan_keeps_the_acceptance(self):
        self.assertEqual(self.run_gate(history={CQ: [scan_run(), scan_run(12)]})[0], "PASS")

    def test_forgeable_or_misplaced_acceptance_stays_unknown(self):
        for obj, expect in ((tobj(message=ACCEPT, verified=False), "not verified"),
                            (tobj(message=ACCEPT, sha=OTHER), "does not point"),
                            (tobj(message=ACCEPT, email=MALLORY), "not an owner"),
                            (tobj(message=ACCEPT, name="jade-security/other"), "signed as"),
                            (tobj(message="Scan: 11"), "acceptance is missing")):
            self.refused(expect, obj=obj)

    def test_lightweight_or_other_commit_tag_stays_unknown(self):
        inner = fake(tag_objs={SEC: None})
        status, _, why = ge.evaluate_h07(R, "main", HEAD, [tag(SEC)], {CQ: [scan_run()]}, inner)
        self.assertEqual(status, "UNKNOWN")
        self.assertIn("lightweight", why)
        status, _, why = ge.evaluate_h07(R, "main", HEAD, [tag(SEC, OTHER)], {CQ: [scan_run()]}, inner)
        self.assertEqual(status, "UNKNOWN")
        self.assertIn("acceptance is missing", why)

    def test_acceptance_must_name_a_successful_scan_of_this_sha(self):
        for message in ("JADE-H07", "JADE-H07\nScan: 99", "JADE-H07\nI looked at Scan: 11 today"):
            self.refused("no 'Scan: <run id>' line", obj=tobj(message=message))
        self.refused("no 'Scan: <run id>' line", history={CQ: [scan_run(conclusion="failure"), scan_run(12)]})

    def test_green_run_without_a_real_analysis_stays_unknown(self):
        self.refused("no CodeQL analysis", analyses=[])
        self.refused("no CodeQL analysis", analyses=[analysis(sha=OTHER)])
        self.refused("no CodeQL analysis", analyses=[analysis(tool="Other")])
        self.refused("no CodeQL analysis", analyses=[analysis(key=".github/workflows/upload.yml:x")])
        self.refused("reports an error", analyses=[analysis(), analysis(error="extraction failed", category="js")])
        self.refused("executed no rules", analyses=[analysis(rules=0)])

    def test_later_analysis_pages_are_not_ignored(self):
        first_page = [analysis(category="python")] * 100
        self.refused("reports an error",
                     analyses=first_page + [analysis(category="js", error="failed")])
        self.assertEqual(self.run_gate(analyses=first_page + [analysis(category="js")])[0], "PASS")
        self.assertEqual(self.run_gate(analyses=[analysis(sha=OTHER)] * 100 + [analysis()])[0], "PASS")

    def test_partial_pagination_does_not_pass(self):
        self.refused("pagination incomplete", analyses=[analysis()] * 1000)
        self.refused("pagination incomplete", alerts=[alert("low")] * 1000)

    def test_branch_movement_refuses_even_an_empty_alert_list(self):
        self.refused("before code scanning read", branch_heads=(OTHER, OTHER))
        self.refused("after code scanning read", branch_heads=(HEAD, OTHER))

    def test_alert_instance_must_match_the_sampled_commit_and_ref(self):
        self.refused("not bound to the sampled SHA", alerts=[alert("low", sha=OTHER)])
        self.refused("not bound to the sampled SHA", alerts=[alert("low", ref="refs/heads/other")])
        self.refused("not bound to the sampled SHA",
                     alerts=[{"rule": {"security_severity_level": "low"}}])

    def test_blocking_alerts_stay_unknown(self):
        for bad in (alert("critical"), alert("high"), alert(None, "error")):
            self.refused("1 open critical, high or error-level", alerts=[alert("low"), bad])

    def test_withheld_results_are_unknown_but_observation_failures_stop_the_pulse(self):
        for text in ("gh: Not Found (HTTP 404)", "gh: Code scanning is not enabled (HTTP 403)"):
            self.refused("unreadable", analyses=refuse(text))
            self.refused("unreadable", alerts=refuse(text))
        for text in ("gh: Bad credentials (HTTP 401)", "gh: API rate limit exceeded (HTTP 403)", "HTTP 502"):
            with self.assertRaises(subprocess.CalledProcessError):
                self.run_gate(analyses=refuse(text))

    def test_security_tag_is_not_a_release_tag(self):
        status, _, why = ge.evaluate_h12(R, HEAD, [tag(SEC)], fake(tag_objs={SEC: tobj(message=ACCEPT)}))
        self.assertEqual(status, "UNKNOWN")
        self.assertIn("no tag on this SHA", why)


class H03(unittest.TestCase):
    def test_signed_scope_tag_with_token_passes(self):
        st, url, _ = ge.evaluate_h03(R, HEAD, [tag("jade-scope/r1")], fake(tag_objs={"jade-scope/r1": tobj(message="JADE-H03 in scope")}))
        self.assertEqual(st, "PASS")
        self.assertIn("jade-scope/r1", url)

    def test_forgeable_or_partial_scope_tags_stay_unknown(self):
        cases = [
            ({"jade-scope/r1": None}, "lightweight"),
            ({"jade-scope/r1": tobj(verified=False, message="JADE-H03")}, "not verified"),
            ({"jade-scope/r1": tobj(message="no token")}, "no jade-scope"),
            ({"jade-scope/r1": tobj(sha=OTHER, message="JADE-H03")}, "does not point"),
            # a collaborator's own verified key is not owner authorization
            ({"jade-scope/r1": tobj(message="JADE-H03", email=MALLORY)}, "not an owner"),
            ({"jade-scope/r1": tobj(message="JADE-H03", email="o@example.com")}, "not an owner"),
            ({"jade-scope/r1": tobj(message="JADE-H03", email="")}, "not an owner"),
        ]
        for objs, expect in cases:
            st, _, why = ge.evaluate_h03(R, HEAD, [tag("jade-scope/r1")], fake(tag_objs=objs))
            self.assertEqual(st, "UNKNOWN", expect)
        st, _, why = ge.evaluate_h03(R, HEAD, [tag("v1")], fake())
        self.assertIn("no jade-scope/* tag", why)
        st, _, _ = ge.evaluate_h03(R, HEAD, [tag("jade-scope/r1", OTHER)], fake())
        self.assertEqual(st, "UNKNOWN")


class H12(unittest.TestCase):
    REL = {"html_url": "https://x/rel", "draft": False, "prerelease": False, "assets": [{"name": "a.zip"}],
           "body": "Notes\nRollback: v0.9\n"}

    def run_h12(self, objs=None, rel=None, tags=(tag("v1.0"), tag("v0.9", OTHER))):
        objs = {"v1.0": tobj()} if objs is None else objs
        rels = {} if rel is False else {"v1.0": rel or self.REL}
        return ge.evaluate_h12(R, HEAD, list(tags), fake(tag_objs=objs, releases=rels))

    def test_signed_published_release_with_assets_and_rollback_passes(self):
        self.assertEqual(self.run_h12()[0], "PASS")

    def test_each_missing_part_is_named(self):
        REL = self.REL
        cases = [
            (dict(objs={"v1.0": None}), "lightweight"),
            (dict(objs={"v1.0": tobj(verified=False)}), "not verified"),
            (dict(rel=False), "no release"),
            (dict(rel=dict(REL, draft=True)), "draft"),
            (dict(rel=dict(REL, assets=[])), "no assets"),
            (dict(rel=dict(REL, body="no line")), "Rollback"),
            (dict(rel=dict(REL, body="Rollback: v1.0")), "not another existing tag"),
            (dict(rel=dict(REL, body="Rollback: v0.1")), "not another existing tag"),
            (dict(objs={"v1.0": tobj(), "latest": None}, rel=dict(REL, body="Rollback: latest"),
                  tags=(tag("v1.0"), tag("latest"))),
             "points at the release head"),
            (dict(objs={"v1.0": tobj(email=MALLORY)}), "not an owner identity"),
            # a release ref aliased to the owner's signed scope tag borrows no authority
            (dict(objs={"v1.0": tobj(name="jade-scope/r1")}), "signed as jade-scope/r1"),
        ]
        for kw, expect in cases:
            st, _, why = self.run_h12(**kw)
            self.assertEqual(st, "UNKNOWN", expect)
            self.assertIn(expect, why)

    def test_rollback_target_must_be_an_ancestor_of_the_release_head(self):
        for status in ("behind", "diverged", None):
            st, _, why = ge.evaluate_h12(R, HEAD, [tag("v1.0"), tag("v0.9", OTHER)],
                                         fake(tag_objs={"v1.0": tobj()}, releases={"v1.0": self.REL}, compare=status))
            self.assertEqual(st, "UNKNOWN", status)
            self.assertIn("not proven to precede", why)

    def test_owner_logins_can_be_declared_and_match_case_insensitively(self):
        objs = {"v1.0": tobj(email="alice@users.noreply.github.com")}
        self.assertEqual(self.run_h12(objs=objs)[0], "UNKNOWN")
        st = ge.evaluate_h12(R, HEAD, [tag("v1.0"), tag("v0.9", OTHER)],
                             fake(tag_objs=objs, releases={"v1.0": self.REL}), owners=("Alice",))[0]
        self.assertEqual(st, "PASS")

    def test_scope_tags_are_not_release_tags(self):
        st, _, why = ge.evaluate_h12(R, HEAD, [tag("jade-scope/r1")], fake(tag_objs={"jade-scope/r1": tobj()}))
        self.assertEqual(st, "UNKNOWN")
        self.assertIn("no tag on this SHA", why)


class Registry(unittest.TestCase):
    BASE = {"schema": "jade.focus5.gate_evidence_registry.v1"}

    def entry(self, wf=".github/workflows/qa.yml"):
        return [{"workflow": wf, "proves": "negative tests under a matched coverage floor"}]

    def test_h10_h11_may_be_declared_but_owner_gates_may_not(self):
        reg = fp.validate_registry(dict(self.BASE, repos={"O/R": {"H10": self.entry(), "H11": self.entry()}}))
        self.assertEqual(reg["O/R"]["H10"], [".github/workflows/qa.yml"])
        for gid in ("H03", "H07", "H08", "H09", "H12"):
            with self.assertRaises(ValueError, msg=gid):
                fp.validate_registry(dict(self.BASE, repos={"O/R": {gid: self.entry()}}))


if __name__ == "__main__":
    unittest.main()
