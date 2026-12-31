"""Tests for the landing gate (structure, snapshot, links) and the fleet census."""
import base64
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import landing_check as LC  # noqa: E402
import landing_census as CEN  # noqa: E402

GOOD = """# Demo — a repository

> **Promise.**

## At a glance

| | |
|---|---|
| **Domain** | Demo domain |
| **EPICs carried here** | [#1](https://github.com/GBOGEB/demo/issues/1) |
| **Owner and decision authority** | GBOGEB |
| **Role in the federation** | Example |
| **Owns** | `src/` |
| **Does not own** | Everything else |
| **Status snapshot** | `main@abc1234`, read 15 November 2026 — 1 open issues, 0 open PRs. [Details ↓](#6-status-and-open-gates) |

**New here?** Read [§1](#1-why-demo-exists--bios).

## 1. Why Demo exists — BIOS
## 2. From source to decision
## 3. What is inside

See [src](src/) and [the tool](src/tool.py).

```mermaid
flowchart LR
  A[link](nowhere.md) --> B[pinned main@deadbeef]
```

## 4. Where Demo sits in the federation
## 5. Process diagrams
## 6. Status and open gates

Snapshot `main@abc1234`.

## 7. Run it locally
## 8. Evidence rules and non-compensation
## 9. Repository map and next actions
"""

FILES = ["README.md", "src/tool.py"]


def exists():
    return LC.tree_exists(FILES)


class CheckTests(unittest.TestCase):
    def test_good_page_passes(self):
        r = LC.check(GOOD, exists(), "main")
        self.assertEqual(r["errors"], [])
        self.assertTrue(r["pass"] and r["adopted"])
        self.assertEqual(r["snapshot"], {"branch": "main", "slot_sha": "abc1234", "shas": ["abc1234"],
                                         "read_on": "2026-11-15"})

    def test_code_blocks_are_not_links_or_snapshots(self):
        r = LC.check(GOOD, exists(), "main")
        self.assertNotIn("deadbeef", json.dumps(r))  # main@ inside a fenced block is not a snapshot
        # the fenced Mermaid link 'nowhere.md' must not be reported
        self.assertFalse(any("nowhere" in e["detail"] for e in r["errors"]))

    def test_second_snapshot_sha_fails(self):
        r = LC.check(GOOD + "\nAlso `main@fedcba9`.\n", exists(), "main")
        self.assertIn("SNAPSHOT", [e["rule"] for e in r["errors"]])

    def test_short_and_long_form_are_one_snapshot(self):
        r = LC.check(GOOD + "\nFull `main@abc1234ffffffffffffffffffffffffffffffff`.\n", exists(), "main")
        self.assertTrue(r["pass"], r["errors"])

    def test_other_branch_refs_do_not_count(self):
        r = LC.check(GOOD.replace("Snapshot `main@abc1234`.", "Pinned `release@fedcba9`."), exists(), "main")
        self.assertTrue(r["pass"], r["errors"])

    def test_missing_part_and_order(self):
        text = GOOD.replace("## 4. Where Demo sits in the federation\n", "")
        self.assertIn("PART", [e["rule"] for e in LC.check(text, exists(), "main")["errors"]])
        swapped = GOOD.replace("## 7. Run it locally", "## 7x").replace("## 2. From source to decision",
                                                                         "## 2. From source to decision\n## 7. Run it locally")
        self.assertIn("PART_ORDER", [e["rule"] for e in LC.check(swapped, exists(), "main")["errors"]])

    def test_empty_slot_and_placeholder(self):
        r = LC.check(GOOD.replace("| **Owns** | `src/` |", "| **Owns** | — |"), exists(), "main")
        self.assertIn("SLOT", [e["rule"] for e in r["errors"]])
        r = LC.check(GOOD.replace("main@abc1234`, read", "main@{{SHA}}`, read"), exists(), "main")
        self.assertIn("SLOT", [e["rule"] for e in r["errors"]])

    def test_card_rows_outside_section_cannot_fill_missing_slots(self):
        for slot in ("Owns", "Status snapshot"):
            row = next(line for line in GOOD.splitlines() if line.startswith(f"| **{slot}**"))
            text = GOOD.replace(row + "\n", "") + "\n" + row + "\n"
            result = LC.check(text, exists(), "main")
            self.assertFalse(result["pass"])
            self.assertTrue(any(e["rule"] == "SLOT" and slot in e["detail"] for e in result["errors"]))
            if slot == "Status snapshot":
                self.assertIsNone(result["snapshot"]["slot_sha"])

    def test_duplicate_required_slot_inside_card_is_red(self):
        row = "| **Owns** | `src/` |"
        text = GOOD.replace(row, row + "\n" + row)
        result = LC.check(text, exists(), "main")
        self.assertIn("card slot 'Owns' appears more than once", [e["detail"] for e in result["errors"]])
        self.assertFalse(result["pass"])
        self.assertTrue(LC.check(GOOD + "\n" + row, exists(), "main")["pass"])

    def test_dates_with_and_without_read(self):
        for slot, day in [("read 15 November 2026", "2026-11-15"), ("13 November 2026", "2026-11-13"),
                          ("read 2026-11-02", "2026-11-02"), ("3 Nov 2026", "2026-11-03")]:
            text = GOOD.replace("read 15 November 2026", slot)
            self.assertEqual(LC.snapshot(text, "main")["read_on"], day, slot)
        r = LC.check(GOOD.replace(", read 15 November 2026", ""), exists(), "main")
        self.assertIn("SNAPSHOT", [e["rule"] for e in r["errors"]])

    def test_broken_link_anchor_and_escape(self):
        text = GOOD + "\n[x](missing.md) [y](#no-such-part) [z](../outside.md) [ok](src/tool.py#L3)\n"
        details = [e["detail"] for e in LC.check(text, exists(), "main")["errors"]]
        self.assertIn("missing.md does not exist", details)
        self.assertIn("#no-such-part", details)
        self.assertIn("../outside.md climbs out of the repository", details)
        self.assertEqual(len(details), 3)

    def test_reference_links_reject_missing_paths_anchors_and_escape(self):
        text = GOOD + "\n[Runbook][runbook] [Jump][] [escape]\n\n[runbook]: missing-runbook.md\n[jump]: #missing-section\n[escape]: ../outside.md\n"
        details = [e["detail"] for e in LC.check(text, exists(), "main")["errors"]]
        self.assertIn("missing-runbook.md does not exist", details)
        self.assertIn("#missing-section", details)
        self.assertIn("../outside.md climbs out of the repository", details)

    def test_reference_links_resolve_case_whitespace_titles_and_images(self):
        text = GOOD + """
[Runbook][Team   Runbook] [Jump][] [tool] ![Diagram][image]
[external][web] [continued][next]

[team runbook]: <src/tool.py> "runbook"
[JUMP]: #6-status-and-open-gates
[tool]: src/tool.py#L3
[image]: src/tool.py
[web]: https://example.org
[next]:
  src/tool.py
"""
        self.assertTrue(LC.check(text, exists(), "main")["pass"])
        targets = set(LC.links(text))
        self.assertIn("src/tool.py#L3", targets)
        self.assertIn("https://example.org", targets)

    def test_reference_only_validates_rendered_uses_first_definition_wins(self):
        text = GOOD + """
[tool] [tool](src/tool.py) `[unused]` [undefined]
[tool]: src/tool.py
[tool]: missing.md
[unused]: unused-missing.md

```markdown
[fenced]
[fenced]: missing-fenced.md
```
"""
        self.assertTrue(LC.check(text, exists(), "main")["pass"])
        targets = list(LC.links(text))
        self.assertNotIn("missing.md", targets)
        self.assertNotIn("unused-missing.md", targets)
        self.assertNotIn("missing-fenced.md", targets)

    def test_explicit_anchor_and_duplicate_headings(self):
        text = GOOD + '\n<a id="10-next-execution-order"></a>\n### Notes\n### Notes\n[a](#10-next-execution-order) [b](#notes-1)\n'
        self.assertTrue(LC.check(text, exists(), "main")["pass"])

    def test_not_adopted(self):
        self.assertFalse(LC.adopted("# Old\n\n## Usage\n"))

    def test_freshness_uses_owner_module(self):
        snap = LC.snapshot(GOOD, "main")
        self.assertEqual(LC.freshness(snap, "2026-11-23")["state"], "FRESH")
        self.assertEqual(LC.freshness(snap, "2027-01-30")["state"], "STALE")
        self.assertEqual(LC.freshness(snap, None)["state"], "UNKNOWN")
        self.assertEqual(LC.freshness(snap, "2026-11-01")["state"], "FUTURE_INVALID")

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "src").mkdir()
            (root / "src" / "tool.py").write_text("")
            (root / "README.md").write_text(GOOD, encoding="utf-8")
            self.assertEqual(LC.main([d, "--default-branch", "main", "--observed-on", "2026-11-23"]), 0)
            self.assertEqual(LC.main([d, "--observed-on", "2027-03-01", "--strict-freshness"]), 2)
            (root / "README.md").write_text(GOOD.replace("## 9. Repository map and next actions", ""), encoding="utf-8")
            self.assertEqual(LC.main([d]), 1)


def fake_api(repos):
    """GitHub API stub: repos maps name -> dict(meta, readme, files, ahead)."""
    def get(url, timeout=None, token=None):
        path = url.replace(CEN.API, "")
        for name, spec in repos.items():
            base = f"/repos/{name}"
            if path == base:
                return 200, json.dumps(spec["meta"]).encode()
            if path.startswith(base + "/commits/"):
                return 200, json.dumps({"sha": spec["head"]}).encode()
            if path.startswith(base + "/contents/README.md"):
                if spec.get("readme") is None:
                    return 404, b""
                return 200, json.dumps({"encoding": "base64",
                                        "content": base64.b64encode(spec["readme"].encode()).decode()}).encode()
            if path.startswith(base + "/git/trees/"):
                if spec.get("tree_http", 200) != 200:
                    return spec["tree_http"], b""
                return 200, json.dumps({"truncated": spec.get("truncated", False),
                                        "tree": [{"path": p, "type": "blob"} for p in spec["files"]]}).encode()
            if path.startswith(base + "/compare/"):
                if spec.get("compare_http", 200) != 200:
                    return spec["compare_http"], b""
                if "compare_override" in spec:
                    return 200, json.dumps(spec["compare_override"]).encode()
                if spec.get("ahead") is None:
                    return 404, b""
                return 200, json.dumps({"status": "ahead" if spec["ahead"] else "identical",
                                        "ahead_by": spec["ahead"]}).encode()
        return 404, b""
    return get


class CensusTests(unittest.TestCase):
    HEAD = "1" * 40

    def repos(self):
        meta = lambda **kw: dict({"default_branch": "main", "private": False, "fork": False, "archived": False}, **kw)  # noqa: E731
        return {
            "GBOGEB/good": {"meta": meta(), "head": self.HEAD, "readme": GOOD, "files": FILES, "ahead": 3},
            "GBOGEB/drifted": {"meta": meta(), "head": self.HEAD, "readme": GOOD, "files": FILES, "ahead": 250},
            "GBOGEB/old": {"meta": meta(), "head": self.HEAD, "readme": "# Old\n\n## Usage\n", "files": FILES},
            "GBOGEB/none": {"meta": meta(), "head": self.HEAD, "readme": None, "files": []},
            "GBOGEB/fork": {"meta": meta(fork=True), "head": self.HEAD, "readme": GOOD, "files": FILES},
            "GBOGEB/secret": {"meta": meta(private=True), "head": "2" * 40, "readme": GOOD, "files": FILES, "ahead": 1},
        }

    def test_census_verdicts_and_privacy(self):
        repos = self.repos()
        doc = CEN.run(list(repos), "2026-11-23", 30, get=fake_api(repos))
        rows = {r["repo"]: r for r in doc["rows"]}
        self.assertEqual(rows["GBOGEB/good"]["structure"], "PASS")
        self.assertIs(rows["GBOGEB/good"]["refresh_due"], False)
        self.assertIs(rows["GBOGEB/drifted"]["refresh_due"], True)
        self.assertEqual(rows["GBOGEB/old"]["structure"], "NOT_ADOPTED")
        self.assertEqual(rows["GBOGEB/none"]["structure"], "NO_README")
        self.assertEqual(rows["GBOGEB/fork"]["structure"], "OUT_OF_SCOPE")
        self.assertEqual(doc["summary"]["refresh_due"], 1)
        self.assertEqual(doc["summary"]["max_drift_commits"], 250)
        # a private repo outside the boundary registry: its SHAs never reach the output
        text = json.dumps(doc)
        self.assertNotIn("2" * 40, text)
        self.assertNotIn("abc1234", json.dumps(rows["GBOGEB/secret"]))
        self.assertIn("GBOGEB/secret", doc["registry_gaps"])
        self.assertEqual(rows["GBOGEB/secret"]["structure"], "PASS")

    def test_census_detects_reference_style_broken_link(self):
        repos = self.repos()
        name = "GBOGEB/good"
        repos[name]["readme"] = GOOD + "\n[Runbook][r]\n\n[r]: missing.md\n"
        row = CEN.one(name, CEN.Client(fake_api(repos), None), "2026-11-23", 30)
        self.assertEqual(row["structure"], "STRUCTURE_FAIL")

    def test_unknown_drift_cannot_be_reported_not_due(self):
        repos = self.repos()
        name = "GBOGEB/good"
        for kwargs in ({"compare_http": 503}, {"compare_http": 403},
                       {"compare_override": {"status": "ahead"}},
                       {"compare_override": {"status": "ahead", "ahead_by": -1}}):
            repos[name].update(kwargs)
            row = CEN.one(name, CEN.Client(fake_api(repos), None), "2026-11-23", 30)
            self.assertIsNone(row["refresh_due"])
            self.assertEqual(row["drift"], "UNKNOWN")
            for key in kwargs:
                del repos[name][key]
        repos[name]["compare_http"] = 503
        self.assertIs(CEN.one(name, CEN.Client(fake_api(repos), None), "2027-01-30", 30)["refresh_due"], True)
        repos[name].pop("compare_http")
        repos[name]["ahead"] = 250
        self.assertIs(CEN.one(name, CEN.Client(fake_api(repos), None), None, 30)["refresh_due"], True)

    def test_unreadable_tree_still_counts_adopted_freshness_and_drift(self):
        repos = self.repos()
        name = "GBOGEB/drifted"
        for kwargs in ({"truncated": True}, {"tree_http": 503}):
            repos[name].update(kwargs)
            doc = CEN.run([name], "2026-11-23", 30, get=fake_api(repos))
            row = doc["rows"][0]
            self.assertEqual(row["structure"], "UNKNOWN")
            self.assertTrue(row["adopted"])
            self.assertEqual(doc["summary"]["freshness_of_adopted"]["FRESH"], 1)
            self.assertEqual(doc["summary"]["refresh_due"], 1)
            self.assertEqual(doc["summary"]["max_drift_commits"], 250)
            for key in kwargs:
                del repos[name][key]

    def test_unknown_refresh_is_explicit_in_summary(self):
        repos = self.repos()
        name = "GBOGEB/good"
        repos[name]["compare_http"] = 503
        doc = CEN.run([name], "2026-11-23", 30, get=fake_api(repos))
        self.assertEqual(doc["summary"]["refresh_due"], 0)
        self.assertEqual(doc["summary"]["refresh_due_unknown"], 1)
        self.assertIn("unknown: 1", CEN.reading(doc))

    def test_reading_and_roster(self):
        repos = self.repos()
        doc = CEN.run(["GBOGEB/good"], None, 30, get=fake_api(repos))
        self.assertEqual(doc["rows"][0]["freshness"], "UNKNOWN")
        self.assertIsNone(doc["rows"][0]["refresh_due"])
        self.assertIn("| GBOGEB/good | PASS |", CEN.reading(doc))
        names = CEN.roster([CEN.ROSTER, CEN.COHORT])
        self.assertEqual(len(names), len({n.lower() for n in names}))
        self.assertIn("GBOGEB/GEMINI", names)


if __name__ == "__main__":
    unittest.main()
