#!/usr/bin/env python3
"""Find merged PRs whose work never reached the default branch.

A stacked PR can be merged into its parent's branch after that parent has already landed. GitHub shows
it as merged, but nothing carries the change on (hub #1329 and #1332, December 2026).

    python scripts/stranded_prs.py GBOGEB/pipeline-automation-hub GBOGEB/gg_MATH --since 2026-10-01

For every PR merged into another branch it prints one state:
  LANDED    a parent PR merged later and reached the default branch
  WAITING   a parent PR is still open
  RELANDED  no parent carried it, but at least 80% of its added lines are on the default branch
  STRANDED  no parent carried it and the lines are not there: replaced, abandoned or lost; a person decides
  UNKNOWN   the answer could not be read (GitHub error, or no text lines to compare)

Read-only. Exit 0: nothing stranded or unknown. Exit 1: at least one STRANDED. Exit 2: at least one
UNKNOWN and none stranded, or nothing could be listed. A failed read is never counted as fine.
"""
from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

Get = Callable[[str], Any]
SHARE = 0.8
MIN_LINE = 12  # shorter lines (braces, blank) match anywhere and prove nothing


class Missing(Exception):
    """GitHub answered 404."""


def gh_get(route: str) -> Any:
    p = subprocess.run(["gh", "api", route], capture_output=True, text=True, encoding="utf-8", check=False)
    if p.returncode == 0:
        return json.loads(p.stdout)
    if "HTTP 404" in p.stderr:
        raise Missing(route)
    raise OSError(f"{route}: {(p.stderr.strip().splitlines() or ['no answer'])[0][:160]}")


def pages(get: Get, route: str) -> list[dict]:
    out: list[dict] = []
    for page in range(1, 100):
        rows = get(f"{route}{'&' if '?' in route else '?'}per_page=100&page={page}")
        out += rows
        if len(rows) < 100:
            return out
    raise OSError(f"{route}: more than 99 pages")


def carrier(get: Get, repo: str, default: str, pr: dict) -> tuple[str | None, str]:
    """Follow the parent branches. (LANDED|WAITING, why), or (None, why) when nothing carries the change on."""
    branch, merged, via, seen = pr["base"]["ref"], pr["merged_at"], [], set()
    owner = repo.split("/")[0]
    while branch != default:
        if branch in seen:
            return None, f"parent branches form a loop at {branch}"
        seen.add(branch)
        parents = pages(get, f"repos/{repo}/pulls?state=all&head={owner}:{quote(branch)}")
        # Strictly later: times have one-second precision, so a tie proves no order. The lines decide then.
        later = sorted((p for p in parents if p["merged_at"] and p["merged_at"] > merged),
                       key=lambda p: p["merged_at"])
        if later:
            via.append(f"#{later[0]['number']}")
            branch, merged = later[0]["base"]["ref"], later[0]["merged_at"]
            continue
        still_open = [p for p in parents if p["state"] == "open"]
        if still_open:
            return "WAITING", f"open parent #{still_open[0]['number']}"
        if not parents:
            return None, f"no PR was ever opened from {branch}"
        last = max(parents, key=lambda p: p["merged_at"] or "")
        return None, (f"parent #{last['number']} had already merged" if last["merged_at"]
                      else f"parent #{last['number']} was closed unmerged")
    return "LANDED", "via " + ", ".join(via)


def lines_on_default(get: Get, repo: str, default: str, number: int) -> tuple[int, int, int, list[str]]:
    """(added lines on the default branch, added lines compared, whole files identical, files not comparable)."""
    found = total = identical = 0
    unproven: list[str] = []
    for f in pages(get, f"repos/{repo}/pulls/{number}/files"):
        if not f.get("patch") and f["status"] != "removed":
            # Binary, renamed or too large for a patch: only the same bytes on the default branch prove it arrived.
            try:
                same = get(f"repos/{repo}/contents/{quote(f['filename'])}?ref={quote(default)}").get("sha") == f["sha"]
            except Missing:
                same = False
            identical += same
            if not same:
                unproven.append(f["filename"])
            continue
        added = {row[1:].strip() for row in (f.get("patch") or "").splitlines() if row.startswith("+")}
        added = {row for row in added if len(row) >= MIN_LINE}
        if not added:
            continue
        total += len(added)
        try:
            blob = get(f"repos/{repo}/contents/{quote(f['filename'])}?ref={quote(default)}")
        except Missing:
            continue
        if blob.get("encoding") != "base64":
            raise OSError(f"{f['filename']}: too large to compare")
        text = base64.b64decode(blob["content"]).decode("utf-8", "replace")
        found += len(added & {row.strip() for row in text.splitlines()})
    return found, total, identical, unproven


def classify(get: Get, repo: str, default: str, pr: dict) -> tuple[str, str]:
    try:
        state, why = carrier(get, repo, default, pr)
        if state:
            return state, why
        found, total, identical, unproven = lines_on_default(get, repo, default, pr["number"])
    except (OSError, Missing) as exc:
        return "UNKNOWN", str(exc)
    why += f"; {found}/{total} added lines on {default}"
    if total and found < SHARE * total:
        return "STRANDED", why
    if unproven:
        return "UNKNOWN", f"{why}; cannot compare {len(unproven)} file(s), first {unproven[0]}"
    if not total and not identical:
        return "UNKNOWN", f"{why}; nothing to compare"
    return "RELANDED", why


def survey(get: Get, repo: str, since: str) -> list[tuple[int, str, str, str]]:
    default = get(f"repos/{repo}")["default_branch"]
    rows = []
    for page in range(1, 100):
        batch = get(f"repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=100&page={page}")
        for pr in batch:
            if pr["merged_at"] and pr["merged_at"] >= since and pr["base"]["ref"] != default:
                rows.append((pr["number"], *classify(get, repo, default, pr), pr["title"]))
        # Sorted by last update, and a PR is never updated before it merged: older pages cannot match.
        if len(batch) < 100 or batch[-1]["updated_at"] < since:
            return rows
    raise OSError(f"{repo}: more than 99 pages of closed PRs")


def main(argv: list[str] | None = None, get: Get = gh_get) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("repos", nargs="+", metavar="OWNER/REPO")
    ap.add_argument("--since", required=True, metavar="YYYY-MM-DD")
    args = ap.parse_args(argv)
    states = set()
    for repo in args.repos:
        try:
            rows = survey(get, repo, args.since)
        except (OSError, Missing) as exc:
            print(f"UNKNOWN   {repo}: {exc}")
            states.add("UNKNOWN")
            continue
        print(f"{repo}: {len(rows)} PR(s) merged into another branch since {args.since}")
        for number, state, why, title in sorted(rows, key=lambda r: (r[1], -r[0])):
            states.add(state)
            print(f"  {state:<9} #{number} {why} | {title[:80]}".encode("ascii", "replace").decode())
    return 1 if "STRANDED" in states else 2 if "UNKNOWN" in states else 0


if __name__ == "__main__":
    sys.exit(main())
