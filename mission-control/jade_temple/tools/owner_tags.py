#!/usr/bin/env python3
"""Print the commands for the three JADE gates that only the owner's signature can close.

H03 (scope), H07 (security acceptance) and H12 (release) need signed tags on the exact head commit.
This tool reads GitHub live, says what is missing and prints commands for the commit it just read.
It is read-only: it signs, tags, pushes and releases nothing. The statements in the tag messages are
the owner's; edit them before running. The verdicts come from gate_evidence.py, the code the pulse uses.

  python mission-control/jade_temple/tools/owner_tags.py --repo GBOGEB/yaml-grammar
  python mission-control/jade_temple/tools/owner_tags.py --repo GBOGEB/yaml-grammar --release v1.0.0 --asset dist.zip

Run the commands in a clone of that repository. Sign last: any later merge moves the head commit, and
all three gates then need new tags.
"""
from __future__ import annotations

import argparse
import datetime
import importlib.util
import os
import re
import subprocess
from pathlib import Path

TOOLS = Path(__file__).resolve().parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GE = _load("gate_evidence")
FP = _load("focus5_pulse")
# A tag name that is safe in a shell and that git accepts (git refuses "..", "//", "/.", ".lock" and a final "." or "/").
SAFE = re.compile(r"(?!.*(?:\.\.|//|/\.|\.lock(?:/|\Z)|[./]\Z))[A-Za-z0-9][A-Za-z0-9._/-]*\Z")
# AGENTS.md: a stale token in the environment overrides the stored login and returns 401.
CLEAR_TOKENS = {
    "powershell": "Remove-Item Env:GITHUB_TOKEN, Env:GH_TOKEN -ErrorAction SilentlyContinue; ",
    "bash": "unset GITHUB_TOKEN GH_TOKEN; ",
}
MAX_ROLLBACK_LOOKUPS = 10


def tag_commands(owner: dict, tag: str, sha: str, messages: list[str]) -> list[str]:
    email = f"{owner['id']}+{owner['login']}@users.noreply.github.com"
    body = " ".join(f'-m "{m}"' for m in messages)
    return [f'git -c user.name="{owner["login"]}" -c user.email="{email}" tag -s {tag} {sha} {body}',
            f"git push origin refs/tags/{tag}"]


def unused(name: str, tags: list[dict], *reserved: str) -> str:
    """A tag name not taken yet: a rejected tag cannot be repaired by creating the same name again."""
    taken, candidate, n = {t["name"] for t in tags} | set(reserved), name, 2
    while candidate in taken:
        candidate, n = f"{name}-{n}", n + 1
    return candidate


def rollback_tag(repo: str, sha: str, tags: list[dict], lookup) -> str | None:
    """The newest listed tag that GitHub proves older than the head. Archive tags mark dropped branches."""
    names = [t for t in tags if t["commit"]["sha"] != sha and SAFE.match(t["name"])
             and not t["name"].startswith((GE.SCOPE_PREFIX, GE.SECURITY_PREFIX, "archive/"))]
    return next((t["name"] for t in names[:MAX_ROLLBACK_LOOKUPS]
                 if GE._precedes(repo, t["commit"]["sha"], sha, lookup)), None)


def plan(repo: str, date: str, lookup=FP.gh, release: str | None = None, asset: str | None = None) -> dict:
    meta = lookup(f"repos/{repo}")
    branch, owner = meta["default_branch"], meta["owner"]
    head = lookup(f"repos/{repo}/commits/{branch}")
    sha = head["sha"]
    tags = GE.list_tags(repo, lookup)
    history = FP.ordered_attempts(FP.head_runs(repo, sha, lookup))
    stamp, short = f"{date}-{sha[:8]}", sha[:8]
    gates = []

    status, _, reason = GE.evaluate_h03(repo, sha, tags, lookup)
    gates.append({"id": "H03", "status": status, "reason": reason, "commands": [] if status == "PASS" else tag_commands(
        owner, unused(f"{GE.SCOPE_PREFIX}{stamp}", tags), sha,
        [GE.SCOPE_TOKEN, f"I accept the scope of {repo} at commit {short}."])})

    status, _, reason = GE.evaluate_h07(repo, branch, sha, tags, history, lookup)
    commands = []
    if status != "PASS":
        scan = next(((p, r) for p, runs in sorted(history.items()) if GE.CODEQL_RX.search(p)
                     for r in runs[-1:] if r.get("conclusion") == "success"), None)
        problem = GE._scan_problem(repo, branch, sha, scan[0], lookup) if scan else None
        if problem:  # never offer an acceptance that could not count, or that hides an open alert
            reason = f"Do not sign yet: {problem}"
        elif scan:
            commands = tag_commands(owner, unused(f"{GE.SECURITY_PREFIX}{stamp}", tags), sha, [
                GE.SECURITY_TOKEN, f"Scan: {scan[1]['id']}",
                f"I accept the security state of {repo} at commit {short}."])
    gates.append({"id": "H07", "status": status, "reason": reason, "commands": commands})

    status, _, reason = GE.evaluate_h12(repo, sha, tags, lookup)
    commands = []
    if status != "PASS":
        if not (release and asset):
            reason += ". Add --release <tag> --asset <file> to get the commands"
        elif any(t["name"] == release for t in tags):
            reason = f"Tag {release} already exists; choose a new one"
        else:
            back = rollback_tag(repo, sha, tags, lookup)
            if back is None:
                parents = head.get("parents") or []
                if not parents:
                    raise ValueError("the head commit has no parent to roll back to")
                back = unused(f"rollback-{parents[0]['sha'][:8]}", tags, release)
                commands += tag_commands(owner, back, parents[0]["sha"], [f"Rollback point before {release}"])
            commands += tag_commands(owner, release, sha, [f"Release {release} of {repo}"])
            commands.append(f'gh release create {release} "{asset}" --repo {repo} --verify-tag --title "{release}" '
                            f'--notes "Rollback: {back}"')
    gates.append({"id": "H12", "status": status, "reason": reason, "commands": commands})
    return {"repo": repo, "branch": branch, "sha": sha, "gates": gates}


def render(p: dict, shell: str = "bash") -> str:
    def line(command: str) -> str:
        return (CLEAR_TOKENS[shell] if command.startswith(("gh ", "git push ")) else "") + command

    out = [f"# {p['repo']} {p['branch']} {p['sha']}",
           "# Read-only: nothing was signed or pushed. Edit the statements, then run in a clone of this repo.",
           f"# Commands are for {shell}. If a push fails, repeat only the push: the tag already exists locally.",
           f"git fetch origin {p['branch']}"]
    for g in p["gates"]:
        reason = g["reason"].encode("ascii", "replace").decode("ascii")  # comment only; commands stay verbatim
        out += ["", f"# {g['id']} {g['status']}: {reason}", *map(line, g["commands"])]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", required=True, help="OWNER/REPO")
    ap.add_argument("--release", help="new release tag for H12, for example v1.0.0")
    ap.add_argument("--asset", help="file to attach to the release")
    ap.add_argument("--shell", choices=sorted(CLEAR_TOKENS), default="powershell" if os.name == "nt" else "bash",
                    help="shell the commands are written for")
    ap.add_argument("--date", default=datetime.date.today().isoformat())
    a = ap.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", a.repo):
        ap.error("--repo must be OWNER/REPO")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a.date):
        ap.error("--date must be YYYY-MM-DD")
    if a.release and (not SAFE.match(a.release) or a.release.startswith((GE.SCOPE_PREFIX, GE.SECURITY_PREFIX))):
        ap.error("--release must be a plain tag name")
    if a.asset and not re.fullmatch(r"(?!-)[A-Za-z0-9 ._,:()/\\+-]*[A-Za-z0-9)]", a.asset):
        ap.error("--asset may use only ASCII letters, digits, spaces and ._,:()/\\+-; rename or copy the file first")
    try:
        print(render(plan(a.repo, a.date, release=a.release, asset=a.asset), a.shell))
    except subprocess.CalledProcessError as exc:
        print(f"GitHub could not be read: {' '.join(str(exc.stderr or exc).split())[:200]}")
        print("If this is a 401, a stale token may be set. Clear it and retry: " + CLEAR_TOKENS[a.shell].rstrip("; "))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
