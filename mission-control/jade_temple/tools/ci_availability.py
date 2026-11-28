#!/usr/bin/env python3
"""FOCUS5 CI availability probe: is GitHub Actions executing jobs at all?

A pulse taken while Actions refuses every job (billing lock, spending limit,
runner outage) cannot gain run-gate evidence, and its UNKNOWNs say nothing about
the code. This probe reads each repo's most recent completed runs and asks the
one question focus5_pulse already answers per run (``any_job_started``, imported,
not copied: AGENTS.md L4): did any job execute a step?

Per repo:
  AVAILABLE   the newest probed run executed a step
  REFUSED     every probed run was refused (no job executed a step)
  RECOVERING  the newest run executed, but refusals sit among the probed runs
  DEGRADED    the newest run was refused, but an older probed run executed
  UNREADABLE  the session cannot read the repo (never counts as available)
  STALE       the newest meant-to-run run is older than FRESH_DAYS (7): no claim today
  IDLE        no completed run that was meant to execute (skipped etc. are ignored)

Refusal reasons come from the first refused job's check-run annotation
(``billing issue`` -> BILLING_LOCK, ``spending limit`` -> SPENDING_LIMIT, else
RUNNER_UNAVAILABLE). Fleet state is REFUSED only if every readable repo is
REFUSED or DEGRADED; one AVAILABLE repo makes it PARTIAL.

Read-only. Writes data/CI_AVAILABILITY.json only with --write.

  python tools/ci_availability.py                 # print the table
  python tools/ci_availability.py --write         # and record the observation
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = "data/CI_AVAILABILITY.json"
SCHEMA = "jade.focus5.ci_availability.v1"
DEFAULT_REPOS = ("GBOGEB/pipeline-automation-hub", "GBOGEB/cryoplant-project", "GBOGEB/gg_MATH",
                 "GBOGEB/DOCX_RTM_Automation", "GBOGEB/yaml-grammar")
PROBE = 12
FETCH = 60
FRESH_DAYS = 7
IGNORED = ("skipped", "action_required", "stale")

_fp = importlib.util.spec_from_file_location("focus5_pulse", Path(__file__).resolve().parent / "focus5_pulse.py")
FP = importlib.util.module_from_spec(_fp)
_fp.loader.exec_module(FP)


def classify_reason(text: str | None) -> str:
    t = (text or "").lower()
    if "billing" in t:
        return "BILLING_LOCK"
    if "spending limit" in t:
        return "SPENDING_LIMIT"
    return "RUNNER_UNAVAILABLE"


def refusal_text(repo: str, run_id, run_attempt, lookup) -> str | None:
    data = lookup(f"repos/{repo}/actions/runs/{run_id}/attempts/{run_attempt}/jobs?per_page=1")
    jobs = (data or {}).get("jobs") or []
    if not jobs:
        return None
    notes = lookup(f"repos/{repo}/check-runs/{jobs[0]['id']}/annotations")
    return (notes[0].get("message") if isinstance(notes, list) and notes else None)


def _age_days(ts: str, now: str) -> float:
    f = "%Y-%m-%dT%H:%M:%SZ"
    return (dt.datetime.strptime(now, f) - dt.datetime.strptime(ts, f)).total_seconds() / 86400


def probe_repo(repo: str, lookup=FP.gh, probe: int = PROBE, now: str | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        data = lookup(f"repos/{repo}/actions/runs?status=completed&per_page={FETCH}")
    except subprocess.CalledProcessError:
        return {"repo": repo, "state": "UNREADABLE", "probed": 0}
    runs = sorted((data or {}).get("workflow_runs") or [], key=lambda r: r["created_at"], reverse=True)
    runs = [r for r in runs if r.get("conclusion") not in IGNORED][:probe]
    executed, refused = [], []
    for r in runs:
        c = r.get("conclusion")
        if c in IGNORED:
            continue  # skipped/action_required/stale: no job was meant to run; proves neither way
        # success/neutral come only from executed steps; a failure, cancel or timeout may be a refusal
        started = c in ("success", "neutral") or FP.any_job_started(repo, r["id"], r.get("run_attempt"), lookup)
        (executed if started else refused).append(r)
    if not runs:
        return {"repo": repo, "state": "IDLE", "probed": 0}
    row = {"repo": repo, "probed": len(runs), "executed": len(executed), "refused": len(refused),
           "newest_run_at": runs[0]["created_at"],
           "last_executed_at": executed[0]["created_at"] if executed else None,
           "earliest_refused_in_probe_at": refused[-1]["created_at"] if refused else None,
           "reason": None, "reason_text": None, "evidence": None}
    if refused:
        r = refused[0]
        text = refusal_text(repo, r["id"], r.get("run_attempt") or 1, lookup)
        row.update(reason=classify_reason(text), reason_text=text, evidence=r.get("html_url"))
    newest_ok = runs[0] in executed
    row["newest_age_days"] = round(_age_days(runs[0]["created_at"], now), 1)
    if row["newest_age_days"] > FRESH_DAYS:
        row["state"] = "STALE"  # nothing recent ran: says nothing about availability today
        return row
    row["state"] = ("AVAILABLE" if newest_ok and not refused else "RECOVERING" if newest_ok else
                    "REFUSED" if not executed else "DEGRADED")
    return row


def fleet_state(rows: list[dict]) -> str:
    readable = [r for r in rows if r["state"] not in ("UNREADABLE", "IDLE", "STALE")]
    if not readable:
        return "UNKNOWN"
    if all(r["state"] in ("REFUSED", "DEGRADED") for r in readable):
        return "REFUSED"
    if all(r["state"] == "AVAILABLE" for r in readable):
        return "AVAILABLE"
    return "PARTIAL"


def observe(repos=DEFAULT_REPOS, lookup=FP.gh, now: str | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = [probe_repo(r, lookup, now=now) for r in repos]
    reasons = sorted({r["reason"] for r in rows if r.get("reason")})
    state = fleet_state(rows)
    return {
        "schema": SCHEMA,
        "observed_at": now,
        "fleet_state": state,
        "reasons": reasons,
        "pulse_advice": ("HOLD: Actions is refusing jobs; a pulse now can gain no run-gate evidence. "
                         "Clear the refusal (see reasons), then pulse." if state == "REFUSED" else
                         "Pulse allowed; repos not AVAILABLE keep their last started evidence." if state == "PARTIAL" else
                         "Pulse allowed." if state == "AVAILABLE" else
                         "No readable repo; availability unknown, do not infer either way."),
        "unreadable": [r["repo"] for r in rows if r["state"] == "UNREADABLE"],
        "repos": rows,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", action="append", help="repo to probe (default: the FOCUS5 window)")
    ap.add_argument("--write", action="store_true", help=f"record the observation to {OUT}")
    a = ap.parse_args(argv)
    obs = observe(tuple(a.repo) if a.repo else DEFAULT_REPOS)
    for r in obs["repos"]:
        print(f"{r['state']:<11} {r['repo']:<38} executed={r.get('executed', '-')}/{r['probed']} "
              f"last_executed={r.get('last_executed_at') or '-'} reason={r.get('reason') or '-'}")
    print(f"FLEET {obs['fleet_state']}: {obs['pulse_advice']}")
    if a.write:
        (ROOT / OUT).write_text(json.dumps(obs, indent=2) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
