"""scripts/stranded_prs.py: a PR merged into a branch that had already landed is reported, never assumed fine."""
import base64
import importlib.util
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "stranded_prs", Path(__file__).resolve().parents[2] / "scripts" / "stranded_prs.py")
S = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(S)
R = "GBOGEB/demo"
LINE = "declared evidence line"


def pr(number, base, merged=None, state="closed"):
    return {"number": number, "title": f"t{number}", "state": state, "merged_at": merged,
            "updated_at": "2026-12-30", "base": {"ref": base}}


def fake(closed, parents=None, content=None, patch="+" + LINE + "\n+}", files=None):
    def get(route):
        if route == f"repos/{R}":
            return {"default_branch": "main"}
        if "state=closed" in route:
            return closed
        if "state=all&head=" in route:
            return (parents or {}).get(route.split("head=GBOGEB:")[1].split("&")[0], [])
        if "/files" in route:
            return files or [{"filename": "a.json", "patch": patch, "status": "modified", "sha": "s1"}]
        if "/contents/" in route:
            if content is None:
                raise S.Missing(route)
            if isinstance(content, Exception):
                raise content
            return {"sha": "s1", "encoding": "base64", "content": base64.b64encode(content.encode()).decode()}
        raise AssertionError(route)
    return get


def run(capsys, **kw):
    code = S.main([R, "--since", "2026-12-01"], fake(**kw))
    return code, capsys.readouterr().out


CHILD = pr(2, "parent", "2026-12-29T18:00")


def test_child_merged_after_its_parent_landed_is_stranded(capsys):
    code, out = run(capsys, closed=[CHILD], parents={"parent": [pr(1, "main", "2026-12-28T08:00")]}, content="other")
    assert code == 1 and "STRANDED  #2 parent #1 had already merged; 0/1" in out


def test_same_case_is_relanded_once_the_lines_are_on_main(capsys):
    code, out = run(capsys, closed=[CHILD], parents={"parent": [pr(1, "main", "2026-12-28T08:00")]}, content=LINE)
    assert code == 0 and "RELANDED" in out


def test_parent_that_lands_later_carries_the_child_through_two_levels(capsys):
    parents = {"parent": [pr(3, "grand", "2026-12-29T19:00")], "grand": [pr(4, "main", "2026-12-29T20:00")]}
    code, out = run(capsys, closed=[CHILD], parents=parents)
    assert code == 0 and "LANDED    #2 via #3, #4" in out


def test_a_break_higher_up_the_stack_is_found(capsys):
    parents = {"parent": [pr(3, "grand", "2026-12-29T19:00")], "grand": [pr(4, "main", "2026-12-28T20:00")]}
    code, out = run(capsys, closed=[CHILD], parents=parents)
    assert code == 1 and "parent #4 had already merged" in out


def test_open_parent_waits_and_closed_or_absent_parent_is_stranded(capsys):
    assert run(capsys, closed=[CHILD], parents={"parent": [pr(1, "main", state="open")]})[0] == 0
    for parents, why in (({"parent": [pr(1, "main")]}, "closed unmerged"), ({}, "no PR was ever opened")):
        code, out = run(capsys, closed=[CHILD], parents=parents)
        assert code == 1 and why in out


def test_unreadable_or_uncomparable_is_unknown_never_fine(capsys):
    code, out = run(capsys, closed=[CHILD], content=OSError("HTTP 502"))
    assert code == 2 and "UNKNOWN" in out
    removed = [{"filename": "gone.py", "patch": "-old", "status": "removed", "sha": "s1"}]
    assert run(capsys, closed=[CHILD], files=removed)[0] == 2

    def broken(route):
        raise OSError("HTTP 401")
    assert S.main([R, "--since", "2026-12-01"], broken) == 2


def test_same_second_merge_proves_no_order_so_the_lines_decide(capsys):
    parents = {"parent": [pr(1, "main", CHILD["merged_at"])]}
    assert run(capsys, closed=[CHILD], parents=parents, content="other")[0] == 1
    code, out = run(capsys, closed=[CHILD], parents=parents, content=LINE)
    assert code == 0 and "RELANDED" in out


def test_a_file_without_a_patch_counts_only_when_its_bytes_arrived(capsys):
    text = {"filename": "a.json", "patch": "+" + LINE, "status": "modified", "sha": "s1"}
    for sha, code, state in (("s1", 0, "RELANDED"), ("s2", 2, "UNKNOWN")):
        deck = {"filename": "deck.pptx", "status": "added", "sha": sha}
        for files in ([text, deck], [deck]):
            got, out = run(capsys, closed=[CHILD], files=files, content=LINE)
            assert got == code and state in out
    # Missing text still settles it, whatever the binary says.
    assert run(capsys, closed=[CHILD], files=[text, {**deck, "sha": "s2"}], content="other")[0] == 1


def test_direct_older_and_unmerged_prs_are_not_listed(capsys):
    closed = [pr(5, "main", "2026-12-29"), pr(6, "parent", "2026-11-01"), pr(7, "parent")]
    code, out = run(capsys, closed=closed)
    assert code == 0 and "0 PR(s)" in out


def test_a_loop_of_branches_ends():
    get = fake([], {"parent": [pr(3, "b", "2026-12-29T19:00")], "b": [pr(4, "parent", "2026-12-29T20:00")]})
    assert S.carrier(get, R, "main", CHILD) == (None, "parent branches form a loop at parent")


def test_repo_argument_is_required():
    with pytest.raises(SystemExit):
        S.main(["--since", "2026-12-01"])
