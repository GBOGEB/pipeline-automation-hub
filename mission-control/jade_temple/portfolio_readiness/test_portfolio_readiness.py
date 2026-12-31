"""Adversarial, offline acceptance tests for the JADE portfolio consumer.

Synthetic observations exercise evidence boundaries. Integration cases call the
real source owners against the checked-in, hash-bound JADE history.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import portfolio_readiness as portfolio
import root_next_control as root_control


BASE_SHA = "897298dc3ed1a45607121b205617d4c103e7b226"
OTHER_SHA = "d" * 40
AS_OF = "2026-11-09T11:00:00Z"
AT = datetime(2026, 11, 9, 11, tzinfo=timezone.utc)


def observation(*rows, frontier=None):
    return {
        "schema": "jade.portfolio-observation.v1",
        "captured_at": "2026-11-09T10:00:00Z",
        "repos": list(rows),
        "frontier": frontier or [],
    }


def task(identity="A", repo="GBOGEB/ABACUS", cluster="source", **changes):
    value = {
        "id": identity,
        "cluster": cluster,
        "title": "Repair an observed defect",
        "intent": "Preserve evidence while fixing the source",
        "target_repo": repo,
        "state": "READY",
        "phase": "P0_CONTROL",
        "crew": "BUILDER",
        "source_sha": BASE_SHA,
        "t0_ref": f"https://github.com/{repo}/issues/12",
        "dov": ["Exact-source regression passes, including failure path"],
        "dod": ["Independent review and owner acceptance recorded"],
        "touch_paths": ["README.md"],
        "write_pr": True,
        "depends_on": [],
    }
    value.update(changes)
    return value


def plan(*tasks, **changes):
    value = {
        "schema": "jade.portfolio-plan.v1",
        "clusters": [{"id": c, "title": c} for c in sorted({t["cluster"] for t in tasks})],
        "tasks": list(tasks),
        "max_parallel": 2,
        "per_cluster": 1,
        "open_stack": 0,
    }
    value.update(changes)
    return value


def issue_snapshot():
    repo = "GBOGEB/ABACUS"
    return {
        "schema": "jade.issue-rank.snapshot.v2", "owner": "GBOGEB",
        "fetched_at": "2026-11-09T10:00:00Z",
        "repos": {repo: {
            "private": False, "default_branch": "main", "head_sha": OTHER_SHA,
            "prs": [], "issues": [{
                "repo": repo, "number": 1, "type": "Issue", "title": "[P0] Synthetic issue",
                "url": "https://github.com/GBOGEB/ABACUS/issues/1",
                "created_at": "2026-11-09T08:00:00Z", "updated_at": "2026-11-09T08:00:00Z",
                "labels": [], "assignees": [], "comments": [], "refs_in": [],
                "body": "## DOV\n- [ ] Exact-head tests\n## DOD\n- [ ] Owner acceptance",
            }],
        }},
    }


def root_item(repo="GBOGEB/pipeline-automation-hub", **changes):
    value = {
        "root_id": "HUB-ROOT-9-001",
        "repo": repo,
        "root_source": {"path": "README.md", "line": 90, "blob_sha": "a" * 40},
        "kind": "library", "owner": "Hub owner",
        "issue_pr": ["https://github.com/GBOGEB/pipeline-automation-hub/issues/372"],
        "prerequisites": ["ISSUE:336"], "next_action": "Prove exact-head admission",
        "gates": {},
    }
    value.update(changes)
    return value


class RootNextControlSafetyTests(unittest.TestCase):
    def test_dynamic_root_consumer_and_repeat_runner_have_source_hashes(self):
        model = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA,
                                  plan=plan(task()))
        for name in ("root_next_control.py", "repeat_main_proof.py"):
            path = "mission-control/jade_temple/portfolio_readiness/" + name
            self.assertIn(path, model["source_hashes"])
            self.assertEqual(model["source_hashes"][path]["sha256"],
                             hashlib.sha256((HERE / name).read_bytes()).hexdigest())

    def test_legacy_previous_without_root_field_is_comparable(self):
        original = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA,
                                     plan=plan(task()))
        old = copy.deepcopy(original)
        old.pop("root_next_control")
        new = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA,
                                plan=plan(task()), previous=old)
        self.assertTrue(new["delta"]["basis_comparable"])
        self.assertFalse(new["delta"]["material_change"])

    def test_observation_declared_private_repo_hides_its_root_rows(self):
        repo = "GBOGEB/synthetic-private"
        out = portfolio.project(
            as_of=AS_OF, source_sha=BASE_SHA, plan=plan(task()),
            observation=observation({"repo": repo, "private": True}),
            root_next={"schema": root_control.SCHEMA,
                       "items": [root_item(repo=repo, root_id="SECRET-ROOT-1", issue_pr=[])]})
        self.assertEqual(out["root_next_control"]["items"], [])
        self.assertEqual(out["root_next_control"]["private_aggregate"], 1)
        self.assertNotIn("SECRET-ROOT-1", json.dumps(out))

    def test_changed_root_id_or_readme_blob_is_not_comparable(self):
        original = portfolio.project(
            as_of=AS_OF, source_sha=BASE_SHA, plan=plan(task()),
            root_next={"schema": root_control.SCHEMA, "items": [root_item()]})
        changed_id = portfolio.project(
            as_of=AS_OF, source_sha=BASE_SHA, plan=plan(task()),
            root_next={"schema": root_control.SCHEMA,
                       "items": [root_item(root_id="HUB-ROOT-9-002")]},
            previous=original)
        self.assertFalse(changed_id["delta"]["basis_comparable"])
        changed_blob = portfolio.project(
            as_of=AS_OF, source_sha=BASE_SHA, plan=plan(task()),
            root_next={"schema": root_control.SCHEMA,
                       "items": [root_item(root_source={
                           "path": "README.md", "line": 90, "blob_sha": "c" * 40})]},
            previous=original)
        self.assertFalse(changed_blob["delta"]["basis_comparable"])
        self.assertTrue(changed_blob["delta"]["material_change"])

    def test_same_root_identity_still_comparable_if_gate_evidence_changes(self):
        original = portfolio.project(
            as_of=AS_OF, source_sha=BASE_SHA, plan=plan(task()),
            root_next={"schema": root_control.SCHEMA, "items": [root_item()]})
        with_evidence = root_item(gates={
            "native": {"decision": "PASS", "head_sha": "b" * 40,
                       "receipt_url": "https://github.com/GBOGEB/pipeline-automation-hub/actions/runs/42"}})
        new = portfolio.project(
            as_of=AS_OF, source_sha=BASE_SHA, plan=plan(task()),
            root_next={"schema": root_control.SCHEMA, "items": [with_evidence]},
            previous=original)
        self.assertTrue(new["delta"]["basis_comparable"])
        self.assertTrue(new["delta"]["material_change"])
        self.assertEqual(new["root_next_control"]["closure_verified"], 0)

    def test_no_input_is_not_a_zero_closure_achievement(self):
        out = root_control.project(None)
        self.assertEqual(out["status"], "NOT_SUPPLIED")
        self.assertEqual(out["closure_verified"], 0)

    def test_open_gates_are_not_credited_as_closure(self):
        data = {"schema": root_control.SCHEMA, "items": [root_item()]}
        result = root_control.project(data)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["closure_verified"], 0)
        self.assertEqual(result["items"][0]["status"], "PROOF_REQUIRED")
        self.assertIn("control", result["items"][0]["pending_gates"])

    def test_invalid_github_urls_cannot_launder_gate_pass(self):
        bad = (
            "https://github.com/", "https://github.com/GBOGEB/pipeline-automation-hub",
            "https://github.com/GBOGEB/pipeline-automation-hub/settings",
            "https://github.com/GBOGEB/pipeline-automation-hub/actions",
            "https://github.com/GBOGEB/pipeline-automation-hub/actions/runs/not-a-run",
            "https://github.com/GBOGEB/pipeline-automation-hub/issues/not-a-number",
            "https://github.com/GBOGEB/pipeline-automation-hub/blob/main/README.md",
            "https://github.com/GBOGEB/pipeline-automation-hub/wiki/Proof",
            "https://github.com/GBOGEB/pipeline-automation-hub/actions/runs/42/redirect",
            "https://github.com/GBOGEB/pipeline-automation-hub/issues/372?fake=1",
        )
        for uri in bad:
            with self.subTest(uri=uri):
                self.assertIsNone(root_control.link(uri))
                with self.assertRaisesRegex(ValueError, "PASS needs exact SHA"):
                    root_control.project({"schema": root_control.SCHEMA, "items": [
                        root_item(gates={"native": {"decision": "PASS",
                                                   "head_sha": "a" * 40,
                                                   "receipt_url": uri}})]})
                with self.assertRaisesRegex(ValueError, "canonical GitHub issues"):
                    root_control.project({"schema": root_control.SCHEMA, "items": [
                        root_item(issue_pr=[uri])]})

    def test_attributable_github_object_links_remain_candidates_only(self):
        owner = "https://github.com/GBOGEB/pipeline-automation-hub"
        good = (
            owner + "/issues/372",
            owner + "/pull/1284",
            owner + "/actions/runs/44878733289",
            owner + "/actions/runs/44878733289/artifacts/14697455294",
            owner + "/blob/" + "a" * 40 + "/README.md",
            owner + "/commit/" + "a" * 40,
            owner + "/releases/tag/v1.2.3",
        )
        for uri in good:
            with self.subTest(uri=uri):
                self.assertEqual(root_control.link(uri), uri)
                projected = root_control.project({"schema": root_control.SCHEMA, "items": [
                    root_item(gates={"native": {"decision": "PASS", "head_sha": "a" * 40,
                                               "receipt_url": uri}})]})
                self.assertEqual(projected["closure_verified"], 0)
                self.assertEqual(projected["gate_deficits"]["control"], 1)
        self.assertEqual(root_control.link(owner + "/issues/372", issue_pr=True),
                         owner + "/issues/372")
        self.assertIsNone(root_control.link(owner + "/actions/runs/42", issue_pr=True))

    def test_dot_segments_and_encoded_normalizations_are_not_evidence(self):
        base = "https://github.com/GBOGEB/pipeline-automation-hub"
        sha = "a" * 40
        invalid = (
            base + "/blob/" + sha + "/../settings",
            base + "/blob/" + sha + "/%2e%2e/settings",
            base + "/blob/" + sha + "/%2E%2E/settings",
            base + "/blob/" + sha + "/./README.md",
            base + "/blob/" + sha + "/%2e/README.md",
            base + "/releases/tag/../settings",
            base + "/releases/tag/%2e%2e/settings",
            base + "/blob/" + sha + "/dir//README.md",
            base + "/blob/" + sha + "/dir%2fREADME.md",
            base + "/issues/372#fragment",
        )
        for uri in invalid:
            with self.subTest(uri=uri):
                self.assertIsNone(root_control.link(uri))
                with self.assertRaisesRegex(ValueError, "PASS needs exact SHA"):
                    root_control.project({"schema": root_control.SCHEMA, "items": [
                        root_item(gates={"native": {"decision": "PASS",
                                                   "head_sha": sha,
                                                   "receipt_url": uri}})]})
        self.assertIsNotNone(root_control.link(base + "/blob/" + sha + "/README.md"))
        self.assertIsNotNone(root_control.link(base + "/actions/runs/44888310041"))

    def test_redacted_private_cohort_same_count_is_not_comparable(self):
        private_repo = "GBOGEB/cryoplant-project"
        def private_item(root_id, blob):
            return root_item(repo=private_repo, root_id=root_id,
                             root_source={"path": "README.md", "line": 1, "blob_sha": blob},
                             owner="PRIVATE_PERSON", next_action="PRIVATE_ACTION")
        original = portfolio.project(
            as_of=AS_OF, source_sha=BASE_SHA, plan=plan(task()),
            root_next={"schema": root_control.SCHEMA,
                       "items": [private_item("PRIVATE-A", "a" * 40)]})
        changed = portfolio.project(
            as_of=AS_OF, source_sha=BASE_SHA, plan=plan(task()),
            root_next={"schema": root_control.SCHEMA,
                       "items": [private_item("PRIVATE-B", "b" * 40)]},
            previous=original)
        self.assertEqual(original["root_next_control"]["private_aggregate"], 1)
        self.assertEqual(changed["root_next_control"]["private_aggregate"], 1)
        self.assertFalse(changed["delta"]["basis_comparable"])
        self.assertIsNone(changed["delta"]["material_change"])
        self.assertEqual(changed["delta"]["notification"],
                         "COMPARABILITY_WITHHELD_PRIVATE_ROOT_COHORT")
        self.assertNotIn("PRIVATE-A", json.dumps(original))
        self.assertNotIn("PRIVATE-B", json.dumps(changed))
        self.assertEqual(changed["root_next_control"]["closure_verified"], 0)
        unchanged = portfolio.project(
            as_of=AS_OF, source_sha=BASE_SHA, plan=plan(task()),
            root_next={"schema": root_control.SCHEMA,
                       "items": [private_item("PRIVATE-A", "a" * 40)]},
            previous=original)
        self.assertFalse(unchanged["delta"]["basis_comparable"])
        self.assertNotEqual(unchanged["delta"]["notification"], "NO_UPDATE")

    def test_even_all_declared_passes_cannot_self_certify_control(self):
        gates = {key: {"decision": "PASS", "head_sha": "b" * 40,
                       "receipt_url": "https://github.com/GBOGEB/pipeline-automation-hub/actions/runs/42"}
                 for key in root_control.KINDS["library"]}
        out = root_control.project({"schema": root_control.SCHEMA,
                                    "items": [root_item(gates=gates)]})
        self.assertEqual(out["items"][0]["status"], "EVIDENCE_CANDIDATE_UNVERIFIED")
        self.assertFalse(out["items"][0]["closure_verified"])
        self.assertEqual(out["closure_verified"], 0)
        self.assertEqual(out["merge_admission"], "WITHHELD")

    def test_na_requires_reason_owner_receipt_and_cannot_erase_control(self):
        gates = {"release": {"decision": "NOT_APPLICABLE"}}
        with self.assertRaises(ValueError):
            root_control.project({"schema": root_control.SCHEMA,
                                  "items": [root_item(gates=gates)]})
        gates = {"control": {"decision": "NOT_APPLICABLE", "reason": "no hosting",
                             "decision_owner": "X",
                             "receipt_url": "https://github.com/GBOGEB/pipeline-automation-hub/issues/372"}}
        with self.assertRaises(ValueError):
            root_control.project({"schema": root_control.SCHEMA,
                                  "items": [root_item(gates=gates)]})

    def test_private_repository_aliases_cannot_leak_public_root_fields(self):
        variants = ("GBOGEB/Cryoplant-project", "GBOGEB/CRYOPLANT-PROJECT",
                    "GBOGEB/cryoplant-project")
        entries = [root_item(repo=repo, root_id=f"PRIVATE-{i}",
                             owner=f"PRIVATE_OWNER_{i}",
                             next_action=f"SECRET_ACTION_{i}",
                             prerequisites=[f"SECRET_DEP_{i}"],
                             root_source={"path": "PRIVATE_README.md",
                                          "line": i + 1, "blob_sha": "f" * 40})
                   for i, repo in enumerate(variants)]
        doc = {"schema": root_control.SCHEMA, "items": entries}
        out = root_control.project(doc, {"GBOGEB/cryoplant-project"})
        self.assertEqual((out["total"], out["private_aggregate"], out["items"]),
                         (3, 3, []))
        encoded = json.dumps(out)
        for i in range(3):
            self.assertNotIn(f"PRIVATE_OWNER_{i}", encoded)
            self.assertNotIn(f"SECRET_ACTION_{i}", encoded)
            self.assertNotIn(f"SECRET_DEP_{i}", encoded)
            self.assertNotIn(f"PRIVATE-{i}", encoded)
        self.assertNotIn("PRIVATE_README.md", encoded)
        self.assertEqual(out["gate_deficits"], {"PRIVATE_OWNER_VERIFICATION": 3})

    def test_private_owner_sources_not_leaked(self):
        secret = root_item(repo="GBOGEB/cryoplant-project",
                           next_action="PRIVATE CONTROL TEXT",
                           owner="PRIVATE PERSON",
                           issue_pr=["https://github.com/GBOGEB/cryoplant-project/issues/1"])
        out = root_control.project({"schema": root_control.SCHEMA, "items": [secret]},
                                   {"GBOGEB/cryoplant-project"})
        self.assertEqual(out["private_aggregate"], 1)
        self.assertEqual(out["items"], [])
        self.assertNotIn("PRIVATE CONTROL TEXT", json.dumps(out))
        self.assertNotIn("PRIVATE PERSON", json.dumps(out))

    def test_duplicate_ids_and_untrusted_root_source_fail(self):
        row = root_item()
        with self.assertRaises(ValueError):
            root_control.project({"schema": root_control.SCHEMA, "items": [row, row]})
        with self.assertRaises(ValueError):
            root_control.project({"schema": root_control.SCHEMA,
                                  "items": [root_item(root_source={"path": "docs/README.md",
                                                                    "line": 1,
                                                                    "blob_sha": "a" * 40})]})

    def test_root_gate_deficits_are_visible_but_not_credited_in_html(self):
        model = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA,
                                  plan=plan(task()),
                                  root_next={"schema": root_control.SCHEMA,
                                             "items": [root_item()]})
        page = portfolio.artifacts(model)["index.html"].decode()
        self.assertIn('id="root-control-summary"', page)
        self.assertIn('id="root-control-table"', page)
        self.assertIn("rootCtl.closure_verified", page)
        self.assertIn("EVIDENCE CANDIDATE; UNVERIFIED", page)
        self.assertEqual(model["root_next_control"]["closure_verified"], 0)

    def test_repeat_main_uses_git_readable_temp_and_cleans_on_success(self):
        import repeat_main_proof as proof
        pinned = "a" * 40
        with tempfile.TemporaryDirectory() as outer:
            scratch = Path(outer)
            out = scratch / "receipt.json"
            seen = []
            def fake(args, cwd):
                if args[:3] == ["git", "cat-file", "-t"]:
                    return SimpleNamespace(returncode=0, stdout="commit\n", stderr="")
                if args[:3] == ["git", "worktree", "add"]:
                    work = Path(args[4])
                    self.assertEqual(work.parent.parent, scratch)
                    self.assertTrue(work.parent.is_dir())
                    self.assertEqual(work.parent.name[:20], "jade-hub-main-proof-")
                    seen.append(work.parent)
                    (work / "tests").mkdir(parents=True)
                    (work / "tests" / "test_main_pipeline_e2e.py").write_text("# suite", encoding="utf-8", newline="\n")
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                if args[:3] == ["git", "rev-parse", "HEAD"]:
                    return SimpleNamespace(returncode=0, stdout=pinned + "\n", stderr="")
                if args[:3] == ["git", "rev-parse", "HEAD:README.md"]:
                    return SimpleNamespace(returncode=0, stdout=pinned + "\n", stderr="")
                if args[:3] == ["git", "worktree", "remove"]:
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                self.assertEqual(args[1:4], ["-m", "unittest", "-v"])
                return SimpleNamespace(returncode=0, stdout="",
                                       stderr="Ran 3 tests in 0.010s\n\nOK\n")
            with mock.patch.object(proof, "command", side_effect=fake):
                with mock.patch.object(proof.tempfile, "gettempdir", return_value=str(scratch)):
                    passed, rec = proof.execute(portfolio.REPO, pinned, out)
            self.assertTrue(passed)
            self.assertEqual(rec["status"], "PASS_NATIVE_REPEAT")
            self.assertTrue(seen)
            self.assertFalse(seen[0].exists())
            self.assertTrue(out.exists())

    def test_worktree_remove_failure_still_deletes_scratch(self):
        import repeat_main_proof as proof
        pinned = "a" * 40
        with tempfile.TemporaryDirectory() as outer:
            scratch = Path(outer)
            attempts = []
            def fake(args, cwd):
                if args[:3] == ["git", "cat-file", "-t"]:
                    return SimpleNamespace(returncode=0, stdout="commit\n", stderr="")
                if args[:3] == ["git", "worktree", "add"]:
                    root = Path(args[4])
                    attempts.append(root.parent)
                    (root / "tests").mkdir(parents=True)
                    (root / "tests" / "test_main_pipeline_e2e.py").write_text("# suite", encoding="utf-8", newline="\n")
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                if args[:3] == ["git", "rev-parse", "HEAD"]:
                    return SimpleNamespace(returncode=0, stdout=pinned + "\n", stderr="")
                if args[:3] == ["git", "rev-parse", "HEAD:README.md"]:
                    return SimpleNamespace(returncode=0, stdout=pinned + "\n", stderr="")
                if args[:3] == ["git", "worktree", "remove"]:
                    return SimpleNamespace(returncode=1, stdout="", stderr="LOCKED")
                self.assertEqual(args[1:4], ["-m", "unittest", "-v"])
                return SimpleNamespace(returncode=0, stdout="",
                                       stderr="Ran 3 tests in 0.010s\n\nOK\n")
            with mock.patch.object(proof, "command", side_effect=fake):
                with mock.patch.object(proof.tempfile, "gettempdir", return_value=str(scratch)):
                    with self.assertRaisesRegex(RuntimeError, "git worktree remove failed"):
                        proof.execute(portfolio.REPO, pinned, scratch / "receipt.json")
            self.assertEqual(len(attempts), 1)
            self.assertFalse(attempts[0].exists())

    def test_primary_failure_not_masked_and_cleanup_attempted(self):
        import repeat_main_proof as proof
        pinned = "a" * 40
        with tempfile.TemporaryDirectory() as outer:
            scratch = Path(outer)
            actions = []
            def fake(args, cwd):
                if args[:3] == ["git", "cat-file", "-t"]:
                    return SimpleNamespace(returncode=0, stdout="commit\n", stderr="")
                if args[:3] == ["git", "worktree", "add"]:
                    root = Path(args[4])
                    actions.append(root.parent)
                    (root / "tests").mkdir(parents=True)
                    (root / "tests" / "test_main_pipeline_e2e.py").write_text("# suite", encoding="utf-8", newline="\n")
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                if args[:3] == ["git", "rev-parse", "HEAD"]:
                    return SimpleNamespace(returncode=1, stdout="", stderr="SOURCE_MISMATCH")
                if args[:3] == ["git", "worktree", "remove"]:
                    actions.append("REMOVE_ATTEMPTED")
                    return SimpleNamespace(returncode=1, stdout="", stderr="LOCKED")
                self.fail("unexpected command in primary-failure test")
            with mock.patch.object(proof, "command", side_effect=fake):
                with mock.patch.object(proof.tempfile, "gettempdir", return_value=str(scratch)):
                    with self.assertRaisesRegex(RuntimeError, "source worktree head mismatch") as ctx:
                        proof.execute(portfolio.REPO, pinned, scratch / "receipt.json")
            self.assertIn("REMOVE_ATTEMPTED", actions)
            self.assertFalse(actions[0].exists())
            self.assertIn("LOCKED", " ".join(getattr(ctx.exception, "__notes__", [])))

    def test_repeat_main_cleans_git_readable_temp_on_checkout_failure(self):
        import repeat_main_proof as proof
        pinned = "a" * 40
        with tempfile.TemporaryDirectory() as outer:
            scratch = Path(outer)
            worktree_path = []
            def fake(args, cwd):
                if args[:3] == ["git", "cat-file", "-t"]:
                    return SimpleNamespace(returncode=0, stdout="commit\n", stderr="")
                if args[:3] == ["git", "worktree", "add"]:
                    worktree_path.append(Path(args[4]).parent)
                    return SimpleNamespace(returncode=1, stdout="", stderr="denied")
                if args[:3] == ["git", "worktree", "list"]:
                    return SimpleNamespace(returncode=0, stdout="worktree " + str(portfolio.REPO) + "\n", stderr="")
                self.fail("unexpected subprocess after failed checkout")
            with mock.patch.object(proof, "command", side_effect=fake):
                with mock.patch.object(proof.tempfile, "gettempdir", return_value=str(scratch)):
                    with self.assertRaisesRegex(RuntimeError, "detached source worktree failed"):
                        proof.execute(portfolio.REPO, pinned, scratch / "receipt.json")
            self.assertEqual(len(worktree_path), 1)
            self.assertFalse(worktree_path[0].exists())

    def test_partially_registered_worktree_is_deregistered_after_checkout_failure(self):
        # git worktree add can exit 1 (failing post-checkout hook) after registering the entry.
        import repeat_main_proof as proof
        pinned = "a" * 40
        with tempfile.TemporaryDirectory() as outer:
            scratch = Path(outer)
            calls, added = [], []
            def fake(args, cwd):
                calls.append(args[:3])
                if args[:3] == ["git", "cat-file", "-t"]:
                    return SimpleNamespace(returncode=0, stdout="commit\n", stderr="")
                if args[:3] == ["git", "worktree", "add"]:
                    added.append(Path(args[4]))
                    added[0].mkdir(parents=True)
                    return SimpleNamespace(returncode=1, stdout="", stderr="post-checkout hook failed")
                if args[:3] == ["git", "worktree", "list"]:
                    listing = "worktree " + str(portfolio.REPO) + "\n\nworktree " + added[0].as_posix() + "\n"
                    return SimpleNamespace(returncode=0, stdout=listing, stderr="")
                if args[:3] == ["git", "worktree", "remove"]:
                    self.assertEqual(Path(args[-1]), added[0])
                    return SimpleNamespace(returncode=0, stdout="", stderr="")
                self.fail(f"unexpected subprocess {args}")
            with mock.patch.object(proof, "command", side_effect=fake):
                with mock.patch.object(proof.tempfile, "gettempdir", return_value=str(scratch)):
                    with self.assertRaisesRegex(RuntimeError, "detached source worktree failed"):
                        proof.execute(portfolio.REPO, pinned, scratch / "receipt.json")
            self.assertIn(["git", "worktree", "remove"], calls)
            self.assertFalse(added[0].parent.exists())

    def test_pinned_main_repeat_rejects_floating_ref_and_existing_receipt(self):
        import repeat_main_proof as proof
        with tempfile.TemporaryDirectory() as tmp:
            receipt = Path(tmp) / "repeat.json"
            with self.assertRaisesRegex(ValueError, "exact 40-hex"):
                proof.execute(portfolio.REPO, "master", receipt)
            receipt.write_text("must not overwrite", encoding="utf-8", newline="\n")
            with self.assertRaisesRegex(ValueError, "must not already exist"):
                proof.execute(portfolio.REPO, "a" * 40, receipt)

    def test_repeat_suite_contract_does_not_infer_control(self):
        import repeat_main_proof as proof
        self.assertEqual(proof.EXPECTED_CASES, 3)
        self.assertEqual(proof.SUITE, "tests.test_main_pipeline_e2e")
        self.assertEqual(proof.RECEIPT_SCHEMA, "jade.main-pipeline-repeat.v1")
        source = (HERE / "repeat_main_proof.py").read_text(encoding="utf-8")
        self.assertIn('"control_qualified": False', source)
        self.assertIn('"release_qualified": False', source)
        self.assertIn('"merge_admission": "WITHHELD"', source)

    def test_real_main_repeat_candidate_is_source_bound_but_not_verified(self):
        doc = json.loads((HERE / "root_next_pilot_hub.json").read_text(encoding="utf-8"))
        out = root_control.project(doc)
        self.assertEqual((out["total"], out["closure_verified"]), (2, 0))
        self.assertEqual(sum(r["gate_candidates"] for r in out["items"]), 3)
        self.assertEqual(sum(len(r["pending_gates"]) for r in out["items"]), 13)
        main = out["items"][0]
        self.assertEqual(main["root_id"], "HUB-README-117-MAIN-PIPELINE")
        native = main["evidence_candidates"]["native"]
        self.assertEqual(native["head_sha"], doc["source_commit"])
        self.assertEqual(native["verification"], "OWNER_INDEPENDENT_DOV_PENDING")
        self.assertEqual(
            native["receipt_url"],
            "https://github.com/GBOGEB/pipeline-automation-hub/actions/runs/"
            "44878223386/artifacts/14696623268")
        self.assertFalse(main["closure_verified"])
        self.assertNotIn("native", main["pending_gates"])
        self.assertIn("control", main["pending_gates"])
        self.assertEqual(len(out["items"][1]["pending_gates"]), 7)

    def test_gate_evidence_projection_never_exposes_untrusted_extra_fields(self):
        doc = {"schema": root_control.SCHEMA, "items": [root_item(gates={
            "native": {"decision": "PASS", "head_sha": "b" * 40,
                       "receipt_url":
                           "https://github.com/GBOGEB/pipeline-automation-hub/actions/runs/42",
                       "secret_untrusted_extra": "DO_NOT_EXPORT"}})]}
        out = root_control.project(doc)
        self.assertNotIn("DO_NOT_EXPORT", json.dumps(out))
        self.assertEqual(out["items"][0]["evidence_candidates"]["native"]["verification"],
                         "OWNER_INDEPENDENT_DOV_PENDING")
        self.assertEqual(out["closure_verified"], 0)

    def test_hub_real_readme_pilot_is_attributable_but_not_closed(self):
        doc = json.loads((HERE / "root_next_pilot_hub.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["source_scope"], "HUB_README_PILOT_ONLY")
        self.assertEqual(len(doc["items"]), 2)
        # Verify the historical pilot against its pinned commit, not today's
        # evolving README. Do not silently refresh evidence or closure credit.
        import subprocess
        source = doc["source_commit"] + ":README.md"
        blob = subprocess.check_output(
            ["git", "-C", str(portfolio.REPO), "rev-parse", source],
            text=True).strip()
        self.assertEqual(blob, doc["source_blob_sha"])
        readme = subprocess.check_output(
            ["git", "-C", str(portfolio.REPO), "show", source],
            text=True, encoding="utf-8").splitlines()
        self.assertIn("two-phase pipeline", readme[116])
        self.assertIn("Excel schedule/data table engine", readme[169])
        for item in doc["items"]:
            self.assertEqual(item["root_source"]["blob_sha"], doc["source_blob_sha"])
            self.assertEqual(item["repo"], "GBOGEB/pipeline-automation-hub")
        out = root_control.project(doc)
        self.assertEqual((out["total"], out["actionable"], out["closure_verified"]),
                         (2, 2, 0))
        self.assertEqual(out["gate_deficits"]["control"], 2)
        self.assertTrue(all(it["status"] == "PROOF_REQUIRED" for it in out["items"]))

    def test_mismatched_pilot_cohort_blob_fails_closed(self):
        doc = json.loads((HERE / "root_next_pilot_hub.json").read_text(encoding="utf-8"))
        doc["items"][0]["root_source"]["blob_sha"] = "f" * 40
        with self.assertRaisesRegex(ValueError, "conflicts with cohort"):
            root_control.project(doc)
        doc["items"][0]["root_source"]["blob_sha"] = doc["source_blob_sha"]
        doc["source_commit"] = "BAD"
        with self.assertRaisesRegex(ValueError, "cohort source commit"):
            root_control.project(doc)

    def test_portfolio_integration_emits_bounded_artifact(self):
        input_doc = {"schema": root_control.SCHEMA, "items": [root_item()]}
        model = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA,
                                  plan=plan(task()), root_next=input_doc)
        self.assertEqual(model["root_next_control"]["total"], 1)
        self.assertEqual(model["root_next_control"]["closure_verified"], 0)
        files = portfolio.artifacts(model)
        self.assertIn("root_next_control.json", files)
        self.assertEqual(json.loads(files["root_next_control.json"])["total"], 1)


class ObservationBoundaryTests(unittest.TestCase):
    def test_no_observation_and_zero_checks_are_distinct(self):
        missing = portfolio.observations(None, AT, set())
        empty = portfolio.observations(observation({
            "repo": "GBOGEB/ABACUS", "head_sha": OTHER_SHA,
            "check_counts": {"success": 0, "failure": 0},
        }), AT, set())
        self.assertEqual("NOT_SUPPLIED", missing["status"])
        self.assertEqual([], missing["repos"])
        self.assertEqual(0, empty["repos"][0]["check_counts"]["success"])
        self.assertEqual("NOT_REQUALIFIED", empty["repos"][0]["current_qualification"])
        self.assertFalse(empty["full_census"])

    def test_omitted_check_counts_stay_null(self):
        result = portfolio.observations(observation({"repo": "GBOGEB/ABACUS"}), AT, set())
        self.assertIsNone(result["repos"][0]["check_counts"])
        self.assertFalse(result["repos"][0]["check_collection_complete"])

    def test_bad_counts_fail_instead_of_becoming_zero(self):
        for counts in ({"success": -1}, {"failure": True}, {"success": 0.5}, {"unknown_metric": 2}):
            with self.subTest(counts=counts), self.assertRaises(ValueError):
                portfolio.observations(observation({"repo": "GBOGEB/ABACUS", "check_counts": counts}), AT, set())

    def test_duplicate_repositories_and_future_receipts_are_rejected(self):
        row = {"repo": "GBOGEB/ABACUS"}
        with self.assertRaises(ValueError):
            portfolio.observations(observation(row, row), AT, set())
        future = observation(row)
        future["captured_at"] = "2026-11-10T10:00:00Z"
        with self.assertRaises(ValueError):
            portfolio.observations(future, AT, set())
        with self.assertRaises(ValueError):
            portfolio.observations(observation({**row, "observed_at": "2026-11-09T10:00:01Z"}), AT, set())

    def test_unknown_frontier_repository_is_rejected(self):
        with self.assertRaises(ValueError):
            portfolio.observations(observation({"repo": "GBOGEB/ABACUS"}, frontier=[
                {"repository": "GBOGEB/CODEX", "head_sha": OTHER_SHA}
            ]), AT, set())

    def test_malformed_or_floating_head_is_rejected(self):
        for sha in ("main", "abcd123", "G" * 40, 12):
            with self.subTest(sha=sha), self.assertRaises(ValueError):
                portfolio.observations(observation({"repo": "GBOGEB/ABACUS", "head_sha": sha}), AT, set())

    def test_private_raw_evidence_does_not_escape_observation(self):
        marker = "PRIVATE_RAW_PAYLOAD_NEVER_PUBLISH"
        result = portfolio.observations(observation({
            "repo": "GBOGEB/synthetic-private", "private": True, "head_sha": OTHER_SHA,
            "raw_body": marker, "comments": [marker], "check_counts": {"failure": 4},
            "source_urls": [f"https://github.com/GBOGEB/synthetic-private/commit/{OTHER_SHA}"],
        }), AT, set())
        encoded = json.dumps(result)
        self.assertNotIn(marker, encoded)
        self.assertNotIn(OTHER_SHA, encoded)
        self.assertNotIn("/commit/", encoded)
        self.assertEqual("UNKNOWN_PRIVATE_OWNER", result["repos"][0]["current_qualification"])

    def test_public_raw_bodies_are_not_forwarded(self):
        result = portfolio.observations(observation({
            "repo": "GBOGEB/ABACUS", "body": "RAW_BODY_MARKER", "comments": ["RAW_COMMENT_MARKER"],
        }), AT, set())
        self.assertNotIn("RAW_BODY_MARKER", json.dumps(result))
        self.assertNotIn("RAW_COMMENT_MARKER", json.dumps(result))

    def test_release_metadata_does_not_smuggle_raw_bodies(self):
        result = portfolio.observations(observation({
            "repo": "GBOGEB/ABACUS", "latest_release": {
                "tag_name": "v0.1.0", "body": "RAW_RELEASE_BODY_MARKER",
                "comments": ["RAW_RELEASE_COMMENT_MARKER"],
            },
        }), AT, set())
        self.assertFalse("RAW_RELEASE_BODY_MARKER" in json.dumps(result), "raw release body leaked")
        self.assertFalse("RAW_RELEASE_COMMENT_MARKER" in json.dumps(result), "raw release comments leaked")

    def test_unsafe_or_malformed_links_are_removed_without_crashing(self):
        for url in ("javascript:alert(1)", "data:text/html,hello", "http://github.com/GBOGEB/ABACUS",
                    "https://github.com.evil.example/GBOGEB/ABACUS", "https://user@github.com/GBOGEB/ABACUS",
                    "https://github.com:bad/GBOGEB/ABACUS", "https://[broken", "https://github.com:999999/x"):
            with self.subTest(url=url):
                self.assertIsNone(portfolio.safe_url(url))
        self.assertEqual("https://github.com/GBOGEB/ABACUS/pull/12",
                         portfolio.safe_url("https://github.com/GBOGEB/ABACUS/pull/12"))


class ProposalSafetyTests(unittest.TestCase):
    def test_every_task_requires_explicit_dov_and_dod(self):
        for key in ("dov", "dod"):
            for value in (None, [], [""], "PASS"):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    portfolio.proposal(plan(task(**{key: value})), BASE_SHA, set())

    def test_proposal_cannot_claim_done_or_running(self):
        for state in ("DONE", "RUNNING", "PASS"):
            with self.subTest(state=state), self.assertRaises(ValueError):
                portfolio.proposal(plan(task(state=state)), BASE_SHA, set())

    def test_cycles_and_unknown_dependencies_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "cycle"):
            portfolio.proposal(plan(task("A", depends_on=["B"]), task("B", depends_on=["A"])), BASE_SHA, set())
        with self.assertRaisesRegex(ValueError, "unknown"):
            portfolio.proposal(plan(task(depends_on=["MISSING"])), BASE_SHA, set())

    def test_kahn_waves_keep_required_sequential_work_separate(self):
        result = portfolio.proposal(plan(task("A"), task("B", depends_on=["A"]),
                                         task("C", repo="GBOGEB/CODEX", cluster="other")), BASE_SHA, set())
        self.assertEqual([["A", "C"], ["B"]], result["waves"])
        self.assertIn({"id": "B", "reason": "DEPENDENCY_NOT_DONE"}, result["matrix"]["held"])
        self.assertFalse(result["matrix"]["authority"]["dispatch_performed"])

    def test_only_two_disjoint_candidates_can_enter_one_pulse(self):
        tasks = [task(str(i), repo=f"GBOGEB/repo-{i}", cluster=f"c{i}") for i in range(4)]
        result = portfolio.proposal(plan(*tasks), BASE_SHA, set())
        self.assertEqual(2, len(result["matrix"]["on"]))
        self.assertEqual(2, sum(row["reason"] == "PARALLEL_CAP" for row in result["matrix"]["held"]))
        self.assertTrue(all(row["dispatch"] == "CANDIDATE_NOT_LAUNCHED" for row in result["matrix"]["on"]))
        for cap in (0, 3, True):
            with self.subTest(cap=cap), self.assertRaises(ValueError):
                portfolio.proposal(plan(*tasks, max_parallel=cap), BASE_SHA, set())

    def test_same_filename_in_distinct_repositories_is_disjoint(self):
        result = portfolio.proposal(plan(task("A"), task("B", repo="GBOGEB/CODEX", cluster="other")), BASE_SHA, set())
        self.assertEqual({"A", "B"}, {row["id"] for row in result["matrix"]["on"]})

    def test_same_repository_path_collision_is_held(self):
        result = portfolio.proposal(plan(task("A"), task("B", cluster="other")), BASE_SHA, set())
        self.assertEqual(["A"], [row["id"] for row in result["matrix"]["on"]])
        self.assertIn({"id": "B", "reason": "OVERLAPPING_PATHS"}, result["matrix"]["held"])

    def test_path_aliases_cannot_dodge_overlap(self):
        for path in ("./README.md", "a/../README.md", "/README.md", "a//b", "a\\b"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                portfolio.proposal(plan(task(touch_paths=[path])), BASE_SHA, set())

    def test_wrong_planning_source_holds_task_without_dispatch(self):
        result = portfolio.proposal(plan(task(source_sha=OTHER_SHA)), BASE_SHA, set())
        self.assertEqual([], result["matrix"]["on"])
        self.assertIn({"id": "A", "reason": "STALE_SOURCE_SHA"}, result["matrix"]["held"])

    def test_private_task_raw_fields_are_not_a_public_escape_hatch(self):
        private = "GBOGEB/synthetic-private"
        value = plan(task(repo=private, target_head_sha=OTHER_SHA, raw_body="PRIVATE_TASK_RAW_PAYLOAD"))
        result = portfolio.proposal(value, BASE_SHA, {private})
        rendered = json.dumps(result)
        self.assertFalse("PRIVATE_TASK_RAW_PAYLOAD" in rendered, "private task payload leaked")
        self.assertFalse(OTHER_SHA in rendered, "private target head leaked")
        self.assertFalse(f"https://github.com/{private}/" in rendered, "private source link leaked")


class CanonicalIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA)

    def test_canonical_owner_projections_are_used_and_remain_historical(self):
        actual = self.baseline
        boundary = portfolio.owner("private_boundary")
        self.assertEqual(boundary.project(portfolio.owner("gate12").project(portfolio.JADE)), actual["gate12_frozen"])
        self.assertEqual(boundary.project(portfolio.owner("rolling5").project(portfolio.JADE)), actual["rolling5_historical"])
        self.assertEqual(["P0001", "P0002", "P0003", "P0004", "P0005"], [r["id"] for r in actual["history"]])
        self.assertEqual("2026-11-04", actual["history"][-1]["observed_date"])
        self.assertTrue(all(not row["current_native_qualification"] for row in actual["history"]))
        self.assertIsNone(actual["authority"]["live_weighted_closure_rate"])
        self.assertIsNone(actual["authority"]["current_point_release_readiness"])
        self.assertEqual("HOLD", actual["authority"]["merge_admission"])
        self.assertFalse(actual["watch"]["enabled"])

    def test_source_match_does_not_promote_historical_green_to_current_pass(self):
        historic = next(row for row in self.baseline["source_comparisons"] if row["historical_sha"])
        result = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA, observation=observation({
            "repo": historic["repository"], "head_sha": historic["historical_sha"],
            "check_counts": {"success": 58, "failure": 0}, "check_collection_complete": True,
        }))
        row = next(r for r in result["source_comparisons"] if r["repository"] == historic["repository"])
        self.assertEqual("SOURCE_MATCH_ONLY", row["source_comparison"])
        self.assertIsNone(row["current_gate_pass"])
        self.assertIsNone(result["authority"]["current_point_release_readiness"])

    def test_new_source_head_invalidates_historical_identity(self):
        historic = next(row for row in self.baseline["source_comparisons"] if row["historical_sha"])
        result = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA, observation=observation({
            "repo": historic["repository"], "head_sha": OTHER_SHA,
        }))
        row = next(r for r in result["source_comparisons"] if r["repository"] == historic["repository"])
        self.assertEqual("SOURCE_CHANGED", row["source_comparison"])
        self.assertIsNone(row["current_gate_pass"])

    def test_transitive_inputs_are_hashed_and_drift_is_reported(self):
        hashes = portfolio.source_hashes(portfolio.JADE)
        for rel in portfolio.TRANSITIVE_INPUTS:
            self.assertIn(rel, hashes, rel + " must be bound to the baseline")
        tampered = copy.deepcopy(hashes)
        victim = "mission-control/issue_rank/title_taxonomy.py"
        tampered[victim]["git_blob_oid"] = "0" * 40
        binding = portfolio.baseline_binding(BASE_SHA, tampered)
        if binding["status"] != "UNRESOLVED_BASELINE":  # the planning commit may be absent from a shallow clone
            self.assertEqual("BASELINE_INPUT_DRIFT", binding["status"])
            self.assertIn(victim, binding["mismatches"])

    def test_transitive_inputs_cover_owner_imports(self):
        """Every sibling module an owner imports from its own directory is bound."""
        import ast
        covered = set(portfolio.OWNERS.values()) | set(portfolio.TRANSITIVE_INPUTS)
        for name, rel in portfolio.OWNERS.items():
            path = portfolio.REPO / rel
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                modules = ([a.name for a in node.names] if isinstance(node, ast.Import)
                           else [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level
                           else [])
                for module in modules:
                    sibling = path.parent / (module.split(".")[0] + ".py")
                    if sibling.exists():
                        relative = sibling.relative_to(portfolio.REPO).as_posix()
                        self.assertIn(relative, covered, f"{name} imports {module}; bind {relative}")

    def test_render_time_alone_is_no_update(self):
        first = copy.deepcopy(self.baseline)
        result = portfolio.project(as_of="2026-11-09T12:00:00Z", source_sha=BASE_SHA, previous=first)
        self.assertEqual("NO_UPDATE", result["delta"]["notification"])
        self.assertFalse(result["delta"]["material_change"])
        self.assertTrue(result["delta"]["basis_comparable"])

    def test_canonical_issue_snapshot_is_projected_without_inventing_population_credit(self):
        result = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA, issue_snapshot=issue_snapshot())
        self.assertEqual("SOURCE_OWNER_PROJECTION", result["issues"]["status"])
        self.assertEqual(1, result["issues"]["public_open_items"])
        self.assertFalse(result["issues"]["full_population_qualified"])
        self.assertEqual("GBOGEB/ABACUS#1", result["issues"]["model"]["items"][0]["key"])
        self.assertIsNone(result["authority"]["live_weighted_closure_rate"])

    def test_issue_and_repository_observations_cannot_form_a_mixed_source_pulse(self):
        snap = issue_snapshot()
        same = observation({"repo": "GBOGEB/ABACUS", "head_sha": OTHER_SHA})
        result = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA, issue_snapshot=snap, observation=same)
        self.assertEqual(1, result["issues"]["public_open_items"])
        wrong = observation({"repo": "GBOGEB/ABACUS", "head_sha": "e" * 40})
        with self.assertRaisesRegex(ValueError, "MIXED_PULSE"):
            portfolio.project(as_of=AS_OF, source_sha=BASE_SHA, issue_snapshot=snap, observation=wrong)

    def test_unchanged_issue_snapshot_does_not_notify_for_derived_age_alone(self):
        snap = issue_snapshot()
        first = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA, issue_snapshot=snap)
        later = portfolio.project(as_of="2026-11-09T12:00:00Z", source_sha=BASE_SHA,
                                  issue_snapshot=snap, previous=first)
        self.assertEqual("NO_UPDATE", later["delta"]["notification"])

    def test_changed_planning_sha_is_not_a_no_update(self):
        result = portfolio.project(as_of="2026-11-09T12:00:00Z", source_sha=OTHER_SHA,
                                   previous=copy.deepcopy(self.baseline))
        self.assertFalse(result["delta"]["basis_comparable"])
        self.assertNotEqual("NO_UPDATE", result["delta"]["notification"])

    def test_previous_snapshot_schema_and_time_must_be_compatible(self):
        for changes in ({"schema": "arbitrary"}, {"as_of": "2026-11-10T00:00:00Z"}):
            prior = copy.deepcopy(self.baseline)
            prior.update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                portfolio.project(as_of=AS_OF, source_sha=BASE_SHA, previous=prior)

    def test_hash_bound_history_rejects_modified_snapshot_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "data").mkdir()
            gates = [{"id": f"H{i:02d}", "status": "UNKNOWN"} for i in range(1, 13)]
            snapshot = {"schema": "jade.temple.focus5.readonly/1.0", "source": {"observed_date": "2026-11-04"},
                        "rows": [{"rank": 1, "repo": "GBOGEB/synthetic", "source_sha": BASE_SHA, "gates": gates}],
                        "metrics": {"passed": 0, "failed": 0, "unknown": 12, "required_gate_count_per_repo": 12,
                                    "required_gate_total": 12}}
            data = json.dumps(snapshot).encode()
            (root / "data/pulse.json").write_bytes(data)
            ledger = {"schema": "jade.temple.rolling5.pulses/1.0", "pulses": [{
                "id": "P1", "observed_date": "2026-11-04", "snapshot": "data/pulse.json",
                "snapshot_sha256": hashlib.sha256(data).hexdigest(),
            }]}
            (root / "data/ROLLING5_PULSES.json").write_text(json.dumps(ledger), encoding="utf-8", newline="\n")
            self.assertEqual("P1", portfolio.history_view(root, AT)[0]["id"])
            (root / "data/pulse.json").write_bytes(data + b"\n")
            with self.assertRaisesRegex(ValueError, "snapshot drift"):
                portfolio.history_view(root, AT)

    def test_public_model_does_not_leak_newly_declared_private_repository_evidence(self):
        private = "GBOGEB/synthetic-private"
        result = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA,
                                   observation=observation({"repo": private, "private": True, "head_sha": OTHER_SHA}),
                                   plan=plan(task(repo=private, target_head_sha=OTHER_SHA,
                                                  raw_body="PRIVATE_TASK_RAW_PAYLOAD")))
        text = json.dumps(result)
        self.assertFalse(OTHER_SHA in text, "private target head leaked into full model")
        self.assertFalse("PRIVATE_TASK_RAW_PAYLOAD" in text, "private payload leaked into full model")
        self.assertFalse(f"https://github.com/{private}/" in text, "private link leaked into full model")


class DashboardBoundaryTests(unittest.TestCase):
    def test_html_payloads_do_not_create_nodes_or_event_handlers(self):
        payload = '<img src=x onerror="window.PORTFOLIO_ATTACK=1">'
        value = plan(task(title=payload, intent='</script><script>window.PORTFOLIO_ATTACK=1</script>'))
        result = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA, plan=value,
                                   observation=observation({"repo": "GBOGEB/ABACUS"}, frontier=[{
                                       "repository": "GBOGEB/ABACUS", "id": "P1", "status": payload,
                                       "url": "javascript:alert(1)", "blocker": payload,
                                   }]))
        page = portfolio.artifacts(result)["index.html"].decode()

        class Inspector(HTMLParser):
            unsafe = []

            def handle_starttag(self, tag, attrs):
                for key, val in attrs:
                    if key.startswith("on") or (key in {"href", "src"} and val and val.startswith("javascript:")):
                        self.unsafe.append((tag, key, val))
                if tag == "img":
                    self.unsafe.append((tag, attrs))

        inspector = Inspector()
        inspector.feed(page)
        self.assertEqual([], inspector.unsafe)
        self.assertNotIn('<script>window.PORTFOLIO_ATTACK=1</script>', page)

    def test_reader_burndown_cannot_claim_native_completion(self):
        result = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA,
                                   plan=plan(task()))
        page = portfolio.artifacts(result)["index.html"].decode()
        self.assertIn("Action burndown · review annotations", page)
        self.assertIn("Export review JSON", page)
        self.assertIn("UNVERIFIED_LOCAL_READER_ANNOTATIONS", page)
        self.assertIn("not_an_execution_receipt:true", page)
        self.assertIn("not_an_issue_closure:true", page)
        self.assertIn("formal_credit_delta:0", page)
        self.assertIn("DOV/DOD: NOT ESTABLISHED", page)
        self.assertIn("NOT_READY", page)
        self.assertIn("0 verified completion credits", page)

    def test_reader_review_key_changes_with_plan_criteria(self):
        original = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA,
                                     plan=plan(task()))
        revised = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA,
                                    plan=plan(task(dov=["New source-bound criterion"])))
        self.assertNotEqual(original["plan"]["source_digest"],
                            revised["plan"]["source_digest"])
        page = portfolio.artifacts(revised)["index.html"].decode()
        self.assertIn("m.plan.source_digest||'no-plan-source'", page)
        self.assertIn("m.issues.source_digest||'no-issue-source'", page)

    def test_dashboard_has_keyboard_tabs_and_missing_concurrency_guard(self):
        model = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA,
                                  plan=plan(task()))
        page = portfolio.artifacts(model)["index.html"].decode()
        for tab in ("portfolio", "frontier", "clusters", "history", "sources"):
            self.assertIn(f'id="{tab}-tab"', page)
            self.assertIn(f'aria-labelledby="{tab}-tab"', page)
        for key in ("Home", "End", "ArrowRight", "ArrowLeft"):
            self.assertIn("event.key==='" + key + "'", page)
        self.assertIn("m.plan.matrix?.concurrency?.max_parallel", page)
        self.assertNotIn("m.plan.matrix?.concurrency.max_parallel", page)

    def test_browser_receipt_handles_callable_and_string_versions(self):
        source = (HERE / "run_browser_qa.py").read_text(encoding="utf-8")
        self.assertIn("browser_version() if callable(browser_version) else browser_version",
                      source)
        self.assertIn('hostile["plan"]["matrix"] = {"on": [], "held": []}', source)

    def test_reader_ranking_is_derived_from_canonical_issue_model(self):
        result = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA,
                                   plan=plan(task()), issue_snapshot=issue_snapshot())
        page = portfolio.artifacts(result)["index.html"].decode()
        self.assertIn("issueLane(i)", page)
        self.assertIn("issueTable()", page)
        self.assertIn("ck.total?ck.done+'/'+ck.total", page)
        self.assertIn("0/0 · undefined", page)
        self.assertEqual(1, result["issues"]["public_open_items"])
        self.assertFalse(result["issues"]["full_population_qualified"])

    def test_csv_formula_and_mermaid_label_injection_are_neutralized(self):
        value = plan(task(title='=HYPERLINK("https://evil.example")', intent="@command"))
        result = portfolio.project(as_of=AS_OF, source_sha=BASE_SHA, plan=value)
        files = portfolio.artifacts(result)
        import csv
        import io
        row = next(csv.DictReader(io.StringIO(files["action_queue.csv"].decode())))
        self.assertTrue(row["title"].startswith("'="))
        self.assertTrue(row["intent"].startswith("'@"))
        self.assertNotIn('"https://evil.example"', files["execution_dag.mmd"].decode())


if __name__ == "__main__":
    unittest.main()
