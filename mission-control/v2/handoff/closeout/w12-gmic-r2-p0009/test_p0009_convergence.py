"""The converged P0009 package keeps one path and one version of each fact (#1234)."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from postmerge_reconcile import HIST, project

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


AUDIT = {row["number"]: row for row in load("POSTMERGE_AUDIT.json")["rows"]}
WITNESS = load("POSTMERGE_WITNESS.json")
SEEN = {row["pr"]: row for row in WITNESS["commit_observations"]}


class Convergence(unittest.TestCase):
    def test_eight_witnesses_are_a_subset_of_the_ten_audited(self):
        self.assertEqual((len(AUDIT), len(SEEN)), (10, 8))
        self.assertEqual(set(AUDIT) - set(SEEN), {1173, 1190})
        self.assertEqual(set(SEEN) - set(AUDIT), set())

    def test_both_files_state_the_same_facts(self):
        for pr, seen in SEEN.items():
            with self.subTest(pr=pr):
                self.assertEqual(seen["head"], AUDIT[pr]["head_sha"])
                self.assertEqual(seen["merge"], AUDIT[pr]["merge_commit_sha"])
                self.assertEqual(seen["approved_reviews_observed"], AUDIT[pr]["approved_review_count"])
        self.assertEqual(load("POSTMERGE_AUDIT.json")["observed_master_sha"], WITNESS["source_head"])
        self.assertEqual(load("POSTMERGE_AUDIT.json")["baseline"]["path"], WITNESS["historical_projection"])

    def test_b34_links_stay_many_to_many(self):
        rows = project(json.loads(HIST.read_text(encoding="utf-8")), WITNESS)["historical_unchanged_46"]
        links = {row["id"]: [x["pr"] for x in row["current_phase_observation"]] for row in rows}
        self.assertEqual(links["B34"], [1175, 1179])
        self.assertEqual(sorted(SEEN[1179]["b_items"]), ["B34", "B38"])

    def test_one_canonical_path_and_one_workflow(self):
        packages = sorted(p.name for p in HERE.parent.glob("*p0009*") if p.is_dir())
        self.assertEqual(packages, [HERE.name])
        flows = sorted(p.name for p in (ROOT / ".github/workflows").glob("gmic-p0009*"))
        self.assertEqual(flows, ["gmic-p0009-postmerge-qa.yml"])

    def test_every_committed_file_is_a_manifest_member(self):
        members = set(load("RELEASE_MANIFEST.json")["files_sha256"])
        present = {p.name for p in HERE.iterdir() if p.is_file()} - {"RELEASE_MANIFEST.json"}
        self.assertEqual(present, members)


if __name__ == "__main__":
    unittest.main()
