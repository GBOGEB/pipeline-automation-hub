"""owner_tags.py prints commands only. Followed literally, they must satisfy the pulse's own gate rules."""
import contextlib
import importlib.util
import io
import shlex
import subprocess
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("owner_tags", ROOT / "tools" / "owner_tags.py")
ot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ot)

R, HEAD, PARENT, OLD = "O/R", "a" * 40, "b" * 40, "c" * 40
CODEQL = ".github/workflows/codeql.yml"


class GitHub:
    """The repository as the pulse reads it; `follow` applies printed commands the way git and gh would."""

    def __init__(self, tags=(), alerts=(), scan="success", alerts_error=None):
        self.tags = {n: {"commit": c, "obj": None} for n, c in tags}
        self.releases, self.alerts, self.scan, self.alerts_error = {}, list(alerts), scan, alerts_error

    def __call__(self, path):
        base = path.split("?")[0].removeprefix(f"repos/{R}")
        first = "&page=" not in path or path.endswith("&page=1")
        if base == "":
            return {"default_branch": "main", "owner": {"login": "O", "id": 7}}
        if base == "/commits/main":
            return {"sha": HEAD, "parents": [{"sha": PARENT}]}
        if base == "/branches/main":
            return {"commit": {"sha": HEAD}}
        if base == "/tags":
            return [{"name": n, "commit": {"sha": t["commit"]}} for n, t in self.tags.items()] if first else []
        if base == "/actions/runs":
            return {"total_count": 1, "workflow_runs": [
                {"id": 55, "path": CODEQL, "status": "completed", "conclusion": self.scan, "run_attempt": 1,
                 "created_at": "2027-01-01T00:00:00Z", "run_started_at": "2027-01-01T00:00:00Z",
                 "event": "push", "head_sha": HEAD}]}
        if base == "/code-scanning/analyses":
            return [{"commit_sha": HEAD, "tool": {"name": "CodeQL"}, "analysis_key": CODEQL + ":analyze",
                     "category": "x", "error": "", "rules_count": 9}] if first else []
        if base == "/code-scanning/alerts":
            if self.alerts_error:
                raise subprocess.CalledProcessError(1, ["gh"], stderr=self.alerts_error)
            return self.alerts if first else []
        if base.startswith("/git/ref/tags/"):
            n = base.removeprefix("/git/ref/tags/")
            return {"object": {"type": "tag", "sha": n} if self.tags[n]["obj"] else {"type": "commit"}}
        if base.startswith("/git/tags/"):
            return self.tags[base.removeprefix("/git/tags/")]["obj"]
        if base.startswith("/releases/tags/"):
            n = base.removeprefix("/releases/tags/")
            if n not in self.releases:
                raise subprocess.CalledProcessError(1, ["gh"], stderr="HTTP 404")
            return self.releases[n]
        if base.startswith("/compare/"):
            return {"status": "ahead" if base.split("/")[-1].split("...")[0] in (PARENT, OLD) else "diverged"}
        raise AssertionError(path)

    def follow(self, commands):
        made, pushed = {}, set()
        for c in commands:
            w = shlex.split(c)
            if w[:3] == ["git", "push", "origin"]:
                pushed.add(w[3].removeprefix("refs/tags/"))
            elif w[0] == "git":
                i = w.index("tag")
                assert w[i + 1] == "-s"
                name, sha, rest = w[i + 2], w[i + 3], w[i + 4:]
                email = next(x for x in w if x.startswith("user.email=")).split("=", 1)[1]
                made[name] = {"commit": sha, "obj": {
                    "tag": name, "object": {"sha": sha}, "verification": {"verified": True},
                    "message": "\n\n".join(rest[1::2]), "tagger": {"email": email}}}
            else:
                assert w[:3] == ["gh", "release", "create"]
                self.releases[w[3]] = {"assets": [w[4]], "body": w[w.index("--notes") + 1], "html_url": "u"}
        assert pushed == set(made)
        self.tags.update(made)


def gates(p):
    return {g["id"]: g for g in p["gates"]}


class OwnerTags(unittest.TestCase):
    def plan(self, api, **kw):
        return gates(ot.plan(R, "2027-01-01", lookup=api, **({"release": "v1.0.0", "asset": "a b.zip"} | kw)))

    def test_following_the_commands_closes_all_three_gates(self):
        for tags, rollback in (((), "rollback-bbbbbbbb"), ((("v0.9.0", OLD),), "v0.9.0")):
            with self.subTest(tags=tags):
                api = GitHub(tags)
                before = self.plan(api)
                self.assertEqual({g["status"] for g in before.values()}, {"UNKNOWN"})
                api.follow([c for g in before.values() for c in g["commands"]])
                after = self.plan(api)
                self.assertEqual({k: g["status"] for k, g in after.items()}, dict.fromkeys(("H03", "H07", "H12"), "PASS"))
                self.assertEqual([c for g in after.values() for c in g["commands"]], [])
                self.assertEqual(api.releases["v1.0.0"]["body"], f"Rollback: {rollback}")

    def test_rejected_tags_from_an_earlier_attempt_get_a_new_name(self):
        stamp = "2027-01-01-aaaaaaaa"
        api = GitHub([(f"jade-scope/{stamp}", HEAD), (f"jade-security/{stamp}", HEAD), (f"jade-scope/{stamp}-2", HEAD)])
        before = self.plan(api)  # all three are lightweight, so the scorer rejects them
        self.assertIn(f" tag -s jade-scope/{stamp}-3 ", before["H03"]["commands"][0])
        self.assertIn(f" tag -s jade-security/{stamp}-2 ", before["H07"]["commands"][0])
        api.follow([c for g in before.values() for c in g["commands"]])
        self.assertEqual({g["status"] for g in self.plan(api).values()}, {"PASS"})

    def test_no_security_acceptance_is_offered_unless_the_scan_is_clean_and_readable(self):
        high = {"rule": {"security_severity_level": "high"}}
        for api, why in ((GitHub(alerts=[high]), "Do not sign yet: 1 open"),
                         (GitHub(alerts_error="HTTP 403: no access"), "Do not sign yet: code scanning results unreadable"),
                         (GitHub(scan="failure"), "no CodeQL workflow")):
            with self.subTest(why=why):
                g = self.plan(api)["H07"]
                self.assertEqual(g["commands"], [])
                self.assertIn(why, g["reason"])

    def test_rollback_skips_archive_unsafe_and_unrelated_tags(self):
        api = GitHub([("archive/x", OLD), ("v$(id)", OLD), ("side", "d" * 40), ("v0.1.0", OLD)])
        self.assertIn('"Rollback: v0.1.0"', self.plan(api)["H12"]["commands"][-1])

    def test_release_name_is_reserved_when_a_rollback_tag_is_made(self):
        api = GitHub()
        name = "rollback-bbbbbbbb"
        api.follow([c for g in self.plan(api, release=name).values() for c in g["commands"]])
        self.assertEqual(api.releases[name]["body"], f"Rollback: {name}-2")
        self.assertEqual(self.plan(api, release=name)["H12"]["status"], "PASS")

    def test_every_gh_and_push_command_clears_stale_tokens_first(self):
        """AGENTS.md: a stale token would fail the release after the tags are already pushed."""
        p = ot.plan(R, "2027-01-01", lookup=GitHub(), release="v1.0.0", asset="a.zip")
        for shell, prefix in (("bash", "unset GITHUB_TOKEN GH_TOKEN; "), ("powershell", "Remove-Item Env:GITHUB_TOKEN, Env:GH_TOKEN ")):
            lines = [x for x in ot.render(p, shell).splitlines() if "git push " in x or "gh release " in x]
            self.assertEqual(len(lines), 5)
            self.assertTrue(all(x.startswith(prefix) for x in lines), lines)

    def test_names_git_would_refuse_are_rejected(self):
        for name in ("v1..2", "v1.", "v1/", "a//b", "a/.b", "v1.lock", "a b"):
            self.assertIsNone(ot.SAFE.match(name), name)
        for name in ("v1.0.0", "release/2027-01", "v1.0.0-rc.1"):
            self.assertIsNotNone(ot.SAFE.match(name), name)

    def test_release_needs_a_new_name_and_an_asset(self):
        self.assertEqual(self.plan(GitHub(), asset=None)["H12"]["commands"], [])
        g = self.plan(GitHub([("v1.0.0", OLD)]))["H12"]
        self.assertEqual((g["commands"], "already exists" in g["reason"]), ([], True))

    def test_cli_rejects_unsafe_input_and_reports_an_unreadable_repo(self):
        for extra in (["--release", "v1;rm"], ["--release", "jade-scope/x"], ["--release", "-d"],
                      ["--asset", 'a"b'], ["--asset", "$(id)"], ["--asset", "r\u00e9sum\u00e9.zip"], ["--asset=-x.zip"],
                      ["--asset", "a.zip#label"], ["--asset", "dir\\"], ["--date", "today"]):
            with self.subTest(extra=extra), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                ot.main(["--repo", R, *extra])
        out = io.StringIO()
        fail = subprocess.CalledProcessError(1, ["gh"], stderr="HTTP 401")
        with mock.patch.object(ot, "plan", side_effect=fail), contextlib.redirect_stdout(out):
            self.assertEqual(ot.main(["--repo", R]), 1)
        self.assertIn("HTTP 401", out.getvalue())
        self.assertIn("stale token", out.getvalue())

    def test_reasons_are_ascii_for_the_windows_console(self):
        text = ot.render({"repo": R, "branch": "main", "sha": HEAD,
                          "gates": [{"id": "H03", "status": "UNKNOWN", "reason": "caf\u00e9 \u2192", "commands": []}]})
        self.assertTrue(text.isascii())


if __name__ == "__main__":
    unittest.main()
