#!/usr/bin/env python3
"""FOCUS5 CI availability probe: is GitHub Actions executing jobs at all?

A pulse taken while Actions refuses every job (billing lock, spending limit,
runner outage) cannot gain run-gate evidence, and its UNKNOWNs say nothing about
the code. This probe reads each repo's most recent completed runs and asks the
one question focus5_pulse already answers per run (``any_job_started``, imported,
not copied: AGENTS.md L4): did any job execute a step?

Per repo:
  AVAILABLE   the newest probed run executed a step
  REFUSED     every probed run has affirmative infrastructure refusal evidence
  RECOVERING  the newest run executed, but refusals sit among the probed runs
  DEGRADED    the newest run was refused, but an older probed run executed
  UNKNOWN     zero-step runs without positive refusal evidence prevent a refusal claim
  UNREADABLE  the session cannot read the repo (never counts as available)
  STALE       the newest meant-to-run run is older than FRESH_DAYS (7): no claim today
  IDLE        no completed run that was meant to execute (skipped etc. are ignored)

Refusal requires an explicit infrastructure annotation on a zero-step run.
Missing, unrelated, or unreadable annotations remain UNKNOWN. Fleet state is REFUSED only if every readable repo is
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


def classify_reason(text: str | None) -> str | None:
    t = (text or "").lower()
    if "billing issue" in t and ("locked" in t or "not started" in t):
        return "BILLING_LOCK"
    if "spending limit" in t and ("reached" in t or "exceeded" in t):
        return "SPENDING_LIMIT"
    if any(phrase in t for phrase in (
        "no hosted runner available", "no runner available",
        "runner is unavailable", "runner unavailable",
        "no runners available",
    )):
        return "RUNNER_UNAVAILABLE"
    return None


def execution_evidence(repo: str, run_id, attempt, lookup) -> tuple[bool | None, list[dict]]:
    """Reuse the shared failure-retention probe, distinguishing real steps from its unknowns.

    Capture the same-attempt job population as the shared probe reads it; a
    conservative True without positive step evidence is not an availability PASS.
    """
    captured = []
    confirmed = False

    def capture(path):
        nonlocal confirmed
        data = lookup(path)
        jobs = data.get("jobs") if isinstance(data, dict) else None
        count = data.get("total_count") if isinstance(data, dict) else None
        if (type(count) is int and count >= 0 and isinstance(jobs, list)
                and all(isinstance(j, dict) and j.get("run_attempt") == attempt for j in jobs)):
            captured.extend(jobs)
            confirmed = confirmed or any(isinstance(j.get("steps"), list) and j["steps"] for j in jobs)
        return data

    started = FP.any_job_started(repo, run_id, attempt, capture)
    if started:
        return (True if confirmed else None), captured
    return False, captured


def refusal_text(repo: str, jobs: list[dict], lookup) -> str | None:
    """Search all captured same-attempt zero-step jobs for affirmative refusal evidence."""
    for job in jobs:
        if type(job.get("id")) is not int:
            continue
        try:
            notes = lookup(f"repos/{repo}/check-runs/{job['id']}/annotations")
        except subprocess.CalledProcessError:
            continue
        if isinstance(notes, list):
            for note in notes:
                if (isinstance(note, dict) and isinstance(note.get("message"), str)
                        and classify_reason(note["message"])):
                    return note["message"]
    return None


def _age_days(ts: str, now: str) -> float:
    f = "%Y-%m-%dT%H:%M:%SZ"
    return (dt.datetime.strptime(now, f) - dt.datetime.strptime(ts, f)).total_seconds() / 86400


def _attempt_timestamp(run: dict) -> str | None:
    """Latest attempt start, never original creation for an unbound rerun."""
    timestamp = run.get("run_started_at")
    if timestamp is None and type(run.get("run_attempt")) is int and run["run_attempt"] == 1:
        timestamp = run.get("created_at")
    if not isinstance(timestamp, str):
        return None
    try:
        dt.datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return timestamp


def probe_repo(repo: str, lookup=FP.gh, probe: int = PROBE, now: str | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        data = lookup(f"repos/{repo}/actions/runs?status=completed&per_page={FETCH}")
    except subprocess.CalledProcessError:
        return {"repo": repo, "state": "UNREADABLE", "probed": 0}
    runs = [r for r in (data or {}).get("workflow_runs") or [] if r.get("conclusion") not in IGNORED]
    # An unbound attempt could be newer than every timestamp we know; keep it
    # in the probe, ahead of dated attempts, instead of claiming freshness.
    runs.sort(key=lambda r: (_attempt_timestamp(r) is None, _attempt_timestamp(r) or ""), reverse=True)
    runs = runs[:probe]
    executed, refused, unknown = [], [], []
    for r in runs:
        attempt = r.get("run_attempt")
        if _attempt_timestamp(r) is None:
            unknown.append(r)
            continue
        try:
            started, jobs = execution_evidence(repo, r["id"], attempt, lookup)
        except subprocess.CalledProcessError:
            unknown.append(r)
            continue
        if type(attempt) is not int or attempt <= 0 or started is None:
            unknown.append(r)
        elif started:
            executed.append(r)
        else:
            text = refusal_text(repo, jobs, lookup)
            if classify_reason(text):
                refused.append((r, text))
            else:
                unknown.append(r)
    if not runs:
        return {"repo": repo, "state": "IDLE", "probed": 0}
    row = {"repo": repo, "probed": len(runs), "executed": len(executed), "refused": len(refused), "unknown": len(unknown),
           "newest_run_at": _attempt_timestamp(runs[0]),
           "last_executed_at": _attempt_timestamp(executed[0]) if executed else None,
           "earliest_refused_in_probe_at": _attempt_timestamp(refused[-1][0]) if refused else None,
           "reason": None, "reason_text": None, "evidence": None}
    if refused:
        r, text = refused[0]
        row.update(reason=classify_reason(text), reason_text=text, evidence=r.get("html_url"))
    newest_ok = runs[0] in executed
    newest_at = row["newest_run_at"]
    if newest_at is None:
        row.update(state="UNKNOWN", newest_age_days=None)
        return row
    row["newest_age_days"] = round(_age_days(newest_at, now), 1)
    if row["newest_age_days"] > FRESH_DAYS:
        row["state"] = "STALE"  # nothing recent ran: says nothing about availability today
        return row
    row["state"] = ("AVAILABLE" if newest_ok and not refused else "RECOVERING" if newest_ok else
                    "UNKNOWN" if unknown else "REFUSED" if not executed else "DEGRADED")
    return row


def fleet_state(rows: list[dict]) -> str:
    readable = [r for r in rows if r["state"] not in ("UNREADABLE", "IDLE", "STALE")]
    if not readable or all(r["state"] == "UNKNOWN" for r in readable):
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
                         "Availability unknown; no infrastructure HOLD may be inferred."),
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
