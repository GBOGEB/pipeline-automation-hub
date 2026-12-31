"""Fleet census of root landing pages: structure, snapshot freshness and drift.

One pulse (AGENTS.md L6): each repository's default-branch head SHA is read once,
and the README, the tree used for link checks and the drift comparison all use
that SHA. Verdicts per repository:

  structure   PASS | STRUCTURE_FAIL | NOT_ADOPTED | NO_README | OUT_OF_SCOPE (fork/archived) | UNKNOWN
  freshness   FRESH | STALE | FUTURE_INVALID | UNKNOWN   (owner: federation-atlas/source_freshness.py)
  drift       commits on the default branch since the snapshot SHA (compare API), or UNKNOWN
  refresh_due true if either known clock requires refresh, false only if both are known safe,
              null if the remaining unknown clock prevents a decision

The roster is the canonical TOP21 (mission-control/jade_temple/data/TOP21_PORTFOLIO.json)
plus the landing adopters in LANDING_COHORT.json. Output passes through the private
boundary projection (mission-control/jade_temple/tools/private_boundary.py), so private
repositories appear as statuses and counts only. Advisory: a PASS is page shape and link
integrity, never engineering truth or merge admission.

  python mission-control/landing_gate/landing_census.py --observed-on 2026-11-23 --out out/landing_census.json
"""
from __future__ import annotations

import argparse
import base64
import importlib.util
import json
import os
import sys
from datetime import date
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
MC = HERE.parent
sys.path.insert(0, str(HERE))
import landing_check as LC  # noqa: E402

SCHEMA = "hub.landing_gate.census.v1"
ROSTER = MC / "jade_temple" / "data" / "TOP21_PORTFOLIO.json"
COHORT = HERE / "LANDING_COHORT.json"
API = "https://api.github.com"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _http_get():
    """The DevOps census owns the HTTP client (AGENTS.md L4)."""
    return _load("jade_devops_census", MC / "jade_temple" / "devops" / "census.py").http_get


def _boundary():
    return _load("jade_private_boundary", MC / "jade_temple" / "tools" / "private_boundary.py")


def roster(paths) -> list:
    seen, out = set(), []
    for path in paths:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        rows = doc.get("repositories", [])
        for row in rows:
            name = row.get("repo") or row.get("full_name") or row.get("name") if isinstance(row, dict) else row
            if name and "/" in name and name.lower() not in seen:
                seen.add(name.lower())
                out.append(name)
    return out


class Client:
    def __init__(self, get, token):
        self.get, self.token = get, token
        self.calls = 0

    def json(self, path):
        self.calls += 1
        status, body = self.get(API + path, timeout=30.0, token=self.token)
        if status != 200:
            return status, None
        try:
            return status, json.loads(body.decode("utf-8"))
        except ValueError:
            return status, None


def one(repo: str, gh: Client, observed_on, ttl_days: int, drift_limit: int = 100) -> dict:
    row = {"repo": repo, "structure": "UNKNOWN", "freshness": "UNKNOWN", "drift_commits": None,
           "drift": "UNKNOWN", "refresh_due": None, "adopted": None, "errors": [], "error_count": None}
    st, meta = gh.json(f"/repos/{repo}")
    if meta is None:
        row["note"] = f"repo metadata unreadable (HTTP {st})"
        return row
    branch = meta.get("default_branch")
    row.update(default_branch=branch, private=bool(meta.get("private")), fork=bool(meta.get("fork")),
               archived=bool(meta.get("archived")))
    if row["fork"] or row["archived"]:
        row["structure"] = "OUT_OF_SCOPE"
        row["note"] = "fork" if row["fork"] else "archived"
        return row
    st, head = gh.json(f"/repos/{repo}/commits/{quote(branch, safe='')}")
    if head is None:
        row["note"] = f"head unreadable (HTTP {st})"
        return row
    sha = head["sha"]
    row["head_sha"] = sha
    st, readme = gh.json(f"/repos/{repo}/contents/README.md?ref={sha}")
    if st == 404:
        row["structure"] = "NO_README"
        return row
    if readme is None or readme.get("encoding") != "base64":
        row["note"] = f"README unreadable (HTTP {st})"
        return row
    text = base64.b64decode(readme["content"]).decode("utf-8", errors="replace")
    st, tree = gh.json(f"/repos/{repo}/git/trees/{sha}?recursive=1")
    if tree is None or tree.get("truncated"):
        row["note"] = "tree unreadable or truncated; link checks skipped"
        exists = lambda _rel: True  # noqa: E731 - recorded as a note, never as PASS evidence below
        links_checked = False
    else:
        exists = LC.tree_exists(e["path"] for e in tree.get("tree", []) if e.get("type") in ("blob", "commit"))
        links_checked = True
    result = LC.check(text, exists, branch)
    row["links_checked"] = links_checked
    row["snapshot"] = result["snapshot"]
    row["adopted"] = result["adopted"]
    if not result["adopted"]:
        row["structure"] = "NOT_ADOPTED"
        return row
    row["errors"] = result["errors"]
    row["error_count"] = len(result["errors"])
    row["structure"] = "PASS" if result["pass"] and links_checked else (
        "STRUCTURE_FAIL" if not result["pass"] else "UNKNOWN")
    fresh = LC.freshness(result["snapshot"], observed_on, ttl_days)
    row["freshness"] = fresh["state"]
    row["snapshot_age_days"] = fresh["age_days"]
    snap_sha = result["snapshot"]["slot_sha"]
    if snap_sha:
        st, cmp_ = gh.json(f"/repos/{repo}/compare/{snap_sha}...{sha}")
        if cmp_ is None:
            row["drift"] = "SNAPSHOT_UNREACHABLE" if st == 404 else "UNKNOWN"
        elif isinstance(cmp_, dict):
            status, ahead = cmp_.get("status"), cmp_.get("ahead_by")
            if status in ("behind", "diverged"):
                row["drift"] = "DIVERGED"
                if type(ahead) is int and ahead >= 0:
                    row["drift_commits"] = ahead
            elif (status in ("identical", "ahead") and type(ahead) is int
                  and ((status == "identical" and ahead == 0) or (status == "ahead" and ahead > 0))):
                row["drift_commits"] = ahead
                row["drift"] = "CURRENT" if status == "identical" else "BEHIND_HEAD"
    # Kleene OR: proven refresh wins; false requires both clocks known and safe.
    age_due = None if row["freshness"] == "UNKNOWN" else row["freshness"] != "FRESH"
    drift_due = (True if row["drift"] in ("SNAPSHOT_UNREACHABLE", "DIVERGED")
                 else row["drift_commits"] > drift_limit if row["drift_commits"] is not None
                 else None)
    if age_due is True or drift_due is True:
        row["refresh_due"] = True
    elif age_due is False and drift_due is False:
        row["refresh_due"] = False
    return row


def summarise(rows) -> dict:
    count = lambda key, val: sum(1 for r in rows if r.get(key) == val)  # noqa: E731
    adopted = [r for r in rows if r.get("adopted") is True]
    return {
        "repos": len(rows),
        "structure": {k: count("structure", k) for k in
                      ("PASS", "STRUCTURE_FAIL", "NOT_ADOPTED", "NO_README", "OUT_OF_SCOPE", "UNKNOWN")},
        "freshness_of_adopted": {k: sum(1 for r in adopted if r["freshness"] == k)
                                 for k in ("FRESH", "STALE", "FUTURE_INVALID", "UNKNOWN")},
        "refresh_due": sum(1 for r in adopted if r.get("refresh_due") is True),
        "refresh_due_unknown": sum(1 for r in adopted if r.get("refresh_due") is None),
        "max_drift_commits": max((r["drift_commits"] for r in adopted if r.get("drift_commits") is not None),
                                 default=None),
    }


def reading(doc) -> str:
    s = doc["summary"]
    lines = [f"# Landing census — observed {doc['observed_on'] or 'UNKNOWN'}", "",
             f"Roster: {s['repos']} repositories (TOP21 + landing cohort). TTL {doc['ttl_days']} days. "
             "Advisory: page shape and link integrity only.", "",
             "| Repository | Structure | Errors | Snapshot date | Freshness | Commits since snapshot | Refresh due |",
             "|---|---|---|---|---|---|---|"]
    for r in doc["rows"]:
        snap = r.get("snapshot") or {}
        drift = r["drift_commits"] if r.get("drift_commits") is not None else r.get("drift", "UNKNOWN")
        lines.append(f"| {r['repo']} | {r['structure']}{' (' + r['note'] + ')' if r.get('note') else ''} | "
                     f"{r['error_count'] if r['error_count'] is not None else '—'} | {snap.get('read_on') or '—'} | "
                     f"{r['freshness']} | {drift} | {'yes' if r.get('refresh_due') else ('no' if r.get('refresh_due') is False else '—')} |")
    lines += ["", f"Structure: {json.dumps(s['structure'])}. Freshness of adopted pages: "
                  f"{json.dumps(s['freshness_of_adopted'])}. Refresh due: {s['refresh_due']}; unknown: {s['refresh_due_unknown']}. Largest drift: {s['max_drift_commits']} commits "
                  f"(limit {doc['drift_limit']})."]
    if doc.get("registry_gaps"):
        lines += ["", f"Private by the API but absent from `gogreen/token_census/REGISTRY.json` (masked here anyway; "
                      f"registry owner to add): {', '.join(doc['registry_gaps'])}."]
    return "\n".join(lines) + "\n"


def run(repos, observed_on, ttl_days, get=None, token=None, drift_limit: int = 100) -> dict:
    gh = Client(get or _http_get(), token)
    rows = [one(r, gh, observed_on, ttl_days, drift_limit) for r in repos]
    doc = {"schema": SCHEMA, "skeleton": LC.SKELETON_REF, "observed_on": observed_on, "ttl_days": ttl_days,
           "drift_limit": drift_limit, "authority_transfer": False, "formal_credit_delta": 0, "api_calls": gh.calls,
           "rows": rows, "summary": summarise(rows)}
    pb = _boundary()
    registered = {n.lower() for n in pb.private_repos()}
    private_rows = [r for r in rows if r.get("private")]
    # private by the API but missing from the boundary registry: mask their SHAs too, and report the gap
    doc["registry_gaps"] = sorted(r["repo"] for r in private_rows if r["repo"].lower() not in registered)
    extra = set()
    for r in private_rows:
        snap = r.get("snapshot") or {}
        extra.update(s for s in [r.get("head_sha"), snap.get("slot_sha"), *snap.get("shas", [])] if s)
    return pb.project(doc, extra_shas=tuple(sorted(extra)))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--roster", action="append", type=Path, help="roster JSON (repeatable); default TOP21 + cohort")
    ap.add_argument("--only", default="", help="comma-separated owner/name subset")
    ap.add_argument("--observed-on", default=None, help="YYYY-MM-DD; without it freshness is UNKNOWN")
    ap.add_argument("--today", action="store_true", help="use today's UTC date as --observed-on")
    ap.add_argument("--ttl-days", type=int, default=LC.DEFAULT_TTL_DAYS)
    ap.add_argument("--drift-limit", type=int, default=100, help="commits since snapshot before a refresh is due")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--reading", type=Path, default=None, help="write the Markdown reading here")
    args = ap.parse_args(argv)
    observed = date.today().isoformat() if args.today else args.observed_on
    repos = roster(args.roster or [ROSTER, COHORT])
    if args.only:
        wanted = {x.strip().lower() for x in args.only.split(",") if x.strip()}
        repos = [r for r in repos if r.lower() in wanted]
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    doc = run(repos, observed, args.ttl_days, token=token, drift_limit=args.drift_limit)
    text = json.dumps(doc, indent=2, sort_keys=True) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8", newline="\n")
    if args.reading:
        args.reading.parent.mkdir(parents=True, exist_ok=True)
        args.reading.write_text(reading(doc), encoding="utf-8", newline="\n")
    if not args.out:
        sys.stdout.write(text)
    print(reading(doc) if args.out else "", file=sys.stderr, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
