#!/usr/bin/env python3
"""Read-only H01-H12 JADE DoV projection; source evidence stays in the existing owners."""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import io
import json
import os
import re
import stat
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_pb = importlib.util.spec_from_file_location("jade_private_boundary", ROOT / "tools" / "private_boundary.py")
PB = importlib.util.module_from_spec(_pb)
_pb.loader.exec_module(PB)
_r5 = importlib.util.spec_from_file_location("jade_rolling5", ROOT / "tools" / "rolling5.py")
ROLLING5 = importlib.util.module_from_spec(_r5)
_r5.loader.exec_module(ROLLING5)
FILES = {
    "actions": "data/GATE12_DOV_ACTIONS.json",
    "focus": "data/FOCUS5_POINT_RELEASE_NPLUS7.json",
    "roster": "data/TOP21_PORTFOLIO.json",
    "dependencies": "data/ROLLING5_POLICY.json",
}
HEAD = re.compile(r"^(?:[0-9a-f]{40}|" + PB.MARK + r")$")  # a private head is PB.MARK (counts only)
STATES = {"PASS", "FAIL", "UNKNOWN"}
COLUMNS = ["rank", "repository", "pillar", "status", "readiness",
           "blocked_by", "owner", "action", "source_sha", "evidence"]


def need(ok: bool, text: str) -> None:
    if not ok:
        raise ValueError("JADE_GATE12_FAIL_CLOSED: " + text)


def read(root: Path, name: str) -> dict:
    return json.loads((root / FILES[name]).read_text(encoding="utf-8"))


def blob_oid(raw: bytes) -> str:
    """Git SHA-1 object identity, not a SHA-256 artifact hash."""
    return hashlib.sha1(b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw).hexdigest()


def canonical(obj: dict, pretty: bool = False) -> bytes:
    args = {"sort_keys": True, "ensure_ascii": True}
    if pretty:
        args["indent"] = 2
    else:
        args["separators"] = (",", ":")
    return (json.dumps(obj, **args) + "\n").encode("utf-8")


def project(root: Path = ROOT) -> dict:
    """The model with private repos projected to counts only (tools/private_boundary.py)."""
    return PB.project(_project(root))


def _project(root: Path = ROOT, focus: dict | None = None) -> dict:
    a, f, roster, p = [read(root, name) for name in ("actions", "focus", "roster", "dependencies")]
    latest = focus is not None
    if latest:
        f = focus
    need(a.get("schema") == "jade.temple.gate12.actions.v1"
         and a.get("merge_admission") == "HOLD"
         and a.get("formal_release_credit") == 0
         and a.get("security_waiver") is False, "unsafe DoV authority")
    need(f.get("schema") == "jade.temple.focus5.readonly/1.0"
         and p.get("schema") == "jade.temple.rolling5.policy/1.0"
         and roster.get("cohort") == "MISSION_SELECTED_TOP21"
         and roster.get("merge_admission") == "HOLD", "source contract")
    ids = [f"H{i:02d}" for i in range(1, 13)]
    definitions = f["requisites"]
    need([x["id"] for x in definitions] == ids
         and [x["id"] for x in a["pillars"]] == ids
         and set(p["gate_prerequisites"]) == set(ids), "canonical H01-H12 mismatch")
    need(len(a.get("acceptance_ladder", [])) == 9
         and a["acceptance_ladder"][-1] == "OWNER_RELEASE_ACCEPTED", "stage contract")
    members = sorted(roster["repositories"], key=lambda r: r["rank"])
    names = [x["repo"] for x in members]
    need(len(members) == 21 and len(set(names)) == 21
         and len({x["rank"] for x in members}) == 21, "Top21 population drift")
    by_repo = {x["repo"]: x for x in f["rows"]}
    observed_count = len(f["rows"])
    need(len(by_repo) == observed_count and set(by_repo) <= set(names)
         and (0 < observed_count <= p["window_size"] if latest else observed_count == 5),
         "focus-five population drift")
    unassessed_count = len(members) - observed_count
    if latest:
        need(f["source"]["focus_repositories"] == observed_count
             and f["metrics"]["required_gate_count_per_repo"] == len(ids)
             and f["metrics"]["required_gate_total"] == observed_count * len(ids)
             and f["metrics"]["top21_master_population"] == len(members)
             and f["metrics"]["top21_unassessed_outside_focus"] == unassessed_count,
             "misstated latest cohort denominator")
    counts = {"PASS": 0, "FAIL": 0, "UNKNOWN": 0}
    for r in f["rows"]:
        need(bool(HEAD.fullmatch(r["source_sha"])), "invalid observed head")
        gs = r["gates"]
        need([g["id"] for g in gs] == ids, "incomplete or reordered gate population")
        for g in gs:
            need(g["status"] in STATES, "invalid evidence state")
            counts[g["status"]] += 1
    need(sum(counts.values()) == observed_count * len(ids)
         and counts["PASS"] == f["metrics"]["passed"]
         and counts["FAIL"] == f["metrics"]["failed"]
         and counts["UNKNOWN"] == f["metrics"]["unknown"], "misstated evidence totals")
    per_gate = {i: {"PASS": 0, "FAIL": 0, "UNKNOWN": 0} for i in ids}
    for r in f["rows"]:
        for g in r["gates"]:
            per_gate[g["id"]][g["status"]] += 1

    tasks, repo_rows = [], []
    for r in members:
        observed = by_repo.get(r["repo"])
        gate_map = {g["id"]: g for g in observed["gates"]} if observed else {}
        local = {"PASS": 0, "FAIL": 0, "UNKNOWN": 0, "UNOBSERVED": 0}
        for pillar in a["pillars"]:
            gid = pillar["id"]
            gate = gate_map.get(gid)
            state = gate["status"] if gate else "UNOBSERVED"
            local[state] += 1
            upstream = [dep for dep in p["gate_prerequisites"][gid]
                        if not gate_map or gate_map[dep]["status"] != "PASS"]
            readiness = ("COMPLETE" if state == "PASS" else
                         "WAIT_DEPENDENCY" if upstream else
                         "FIRST_RED" if state == "FAIL" else "READY")
            evidence = gate.get("evidence") if gate else None
            if not isinstance(evidence, str) or not evidence.startswith("https://github.com/"):
                evidence = None
            tasks.append({
                "rank": r["rank"], "repository": r["repo"],
                "pillar": gid, "status": state, "readiness": readiness,
                "blocked_by": "|".join(upstream), "owner": pillar["owner"],
                "action": pillar["action"],
                "source_sha": observed["source_sha"] if observed else None,
                "evidence": evidence,
                **({"reason": gate.get("reason") if gate else None} if latest else {}),
            })
        repo_rows.append({
            "rank": r["rank"], "repository": r["repo"], "observed": bool(observed),
            "source_sha": observed["source_sha"] if observed else None,
            "gate_counts": local,
        })
    task_states = {k: sum(x["readiness"] == k for x in tasks)
                   for k in ("FIRST_RED", "READY", "WAIT_DEPENDENCY", "COMPLETE")}
    pillars = []
    for item, defn in zip(a["pillars"], definitions):
        pillars.append({
            **item, "label": defn["label"], "phase": defn["phase"],
            "prerequisites": p["gate_prerequisites"][item["id"]],
            "observed_counts": per_gate[item["id"]],
            "unassessed_repos": unassessed_count,
        })
    return {
        "schema": "jade.temple.gate12.dov_projection.v1",
        "authority": {
            "merge_admission": "HOLD", "formal_release_credit": 0,
            "authority_transfer": False, "current_head_recertified": False,
            "owner_release": "WITHHELD",
        },
        "source": {
            "observed_date": f["source"]["observed_date"],
            "observation": "FROZEN_NONATOMIC_FOCUS5",
            "git_blob_oids": {name: blob_oid((root / path).read_bytes())
                              for name, path in FILES.items()},
            "live_current_head": None,
        },
        "metrics": {
            "observed_repositories": observed_count,
            "unassessed_repositories": unassessed_count,
            "top21_repositories": 21,
            "observed_gate_denominator": observed_count * len(ids),
            "portfolio_gate_slots": 252,
            "unassessed_gate_slots": unassessed_count * len(ids),
            "observed_pass": counts["PASS"],
            "observed_fail": counts["FAIL"],
            "observed_unknown": counts["UNKNOWN"],
            "task_readiness": task_states,
        },
        "publication": {
            "source_authored": "REPO_CANDIDATE",
            "static_qa": None, "browser_qa": None,
            "staged_single_publisher": None, "deployed": None,
            "hosted_http_200": None, "served_sha_matches": None,
            "operational_health": None, "rollback_drill": None,
            "owner_release": "HOLD",
            "note": "No hosted, deployment, operational or owner-release proof is inferred from source code.",
        },
        "threshold_policy": a["threshold_policy"],
        "acceptance_ladder": a["acceptance_ladder"],
        "pillars": pillars, "repositories": repo_rows, "queue": tasks,
        "assets": a["assets"],
    }


def latest_recorded(root: Path = ROOT) -> dict:
    """Latest hash-verified recorded pulse, never a live-head recertification.

    There is deliberately no fallback to the frozen view on ledger or source
    failure. Canonical rolling5 owns history validation and streak calculation.
    """
    ledger_path = root / ROLLING5.LEDGER
    ledger_raw = ledger_path.read_bytes()
    pairs = ROLLING5.verified_pulses(root, json.loads(ledger_raw))
    pulse, focus = pairs[-1]
    need(pulse["observed_date"] == focus["source"]["observed_date"],
         "latest pulse/snapshot date mismatch")
    model = _project(root, focus=focus)
    history = ROLLING5.project(root)
    need(history["latest_pulse"] == pulse["id"], "latest pulse changed during projection")
    streaks = {row["repo"]: row["streaks"] for row in history["repos"]}
    for task in model["queue"]:
        task["streak"] = streaks.get(task["repository"], {}).get(task["pillar"])
    for row in model["repositories"]:
        row["streaks"] = streaks.get(row["repository"])
    model["race"] = history["race"]
    model["nirvana_ledger"] = history["nirvana_ledger"]
    model["progress_history"] = history["pulse_progress"]
    model["source"].update({
        "observation": "LATEST_RECORDED_PULSE",
        "pulse_id": pulse["id"],
        "snapshot_path": pulse["snapshot"],
        "snapshot_sha256": pulse["snapshot_sha256"],
        "ledger_sha256": hashlib.sha256(ledger_raw).hexdigest(),
    })
    model["source"]["git_blob_oids"]["focus"] = blob_oid((root / pulse["snapshot"]).read_bytes())
    return PB.project(model)


def cohort_slots(view: dict) -> list[str]:
    """Repositories in public slot order: Cohort 01 first. Derived from gate state alone, not canonical rank."""
    rows, tasks = view.get("repositories", []), view.get("queue", [])
    summaries = {row["repository"]: tuple(sorted(
        (task["pillar"], task["status"], task.get("readiness", ""))
        for task in tasks if task["repository"] == row["repository"]))
        for row in rows}
    ordered = sorted(rows, key=lambda row: (
        not row.get("observed", False), summaries[row["repository"]]))
    return [row["repository"] for row in ordered]


def public_projection(model: dict, private_repos=None) -> dict:
    """Anonymous presentation slots only, with no identity mapping exported.

    Assign view-local slots by gate state rather than original roster rank.
    The canonical observation is unchanged. Slot labels are presentation
    identifiers, not a persistent cross-pulse identity or proof of anonymity
    against a reader who already knows the underlying evidence.
    """
    repos = PB.private_repos() if private_repos is None else private_repos
    projected = PB.Boundary(repos).project(model)

    def anonymize(view):
        aliases = {}
        ranks = {}
        for index, repo in enumerate(cohort_slots(view), 1):
            alias = f"Cohort {index:02d}"
            ranks[repo.casefold()] = index
            for name in (repo, repo.split("/", 1)[-1]):
                key = name.casefold()
                need(key not in aliases or aliases[key] == alias, "ambiguous cohort label")
                aliases[key] = alias
        pattern = re.compile("|".join(re.escape(x) for x in sorted(aliases, key=len, reverse=True)), re.I)

        def label(text):
            return pattern.sub(lambda m: aliases[m.group().casefold()], text) if aliases else text

        def scrub(value):
            if isinstance(value, dict):
                out = {}
                identity = value.get("repository", value.get("repo"))
                for key, child in value.items():
                    masked_key = label(key)
                    need(masked_key not in out, "cohort alias key collision")
                    if key == "git_blob_oids":
                        out[masked_key] = {}
                    elif PB.sha_key(key) or key in ("evidence", "snapshot_path"):
                        out[masked_key] = None
                    elif key == "reason":
                        out[masked_key] = "Evidence retained in canonical source" if child else None
                    elif key == "rank" and isinstance(identity, str) and identity.casefold() in ranks:
                        out[masked_key] = ranks[identity.casefold()]
                    elif key == "assets":
                        out[masked_key] = []
                    else:
                        out[masked_key] = scrub(child)
                return out
            if isinstance(value, list):
                return [scrub(child) for child in value]
            if isinstance(value, str):
                need(not re.search(r"https?://|\b[0-9a-f]{40,64}\b", value, re.I),
                     "unclassified public evidence token")
                return label(value)
            return value

        result = scrub(view)
        # No canonical roster ordering survives the public projection.
        if "repositories" in result:
            result["repositories"].sort(key=lambda row: row["rank"])
        if "queue" in result:
            result["queue"].sort(key=lambda row: (row["rank"], row["pillar"]))
        return result

    latest = projected.pop("latest_recorded", None)
    result = anonymize(projected)
    if latest is not None:
        result["latest_recorded"] = anonymize(latest)
    return result


def queue_csv(queue: list[dict], columns: list[str]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows([task.get(col) or "" for col in columns] for task in queue)
    return buf.getvalue().encode("utf-8")


def operator_outputs(root: Path = ROOT) -> dict[str, bytes]:
    """The identified view for the operator: real repository names, evidence and reasons, plus the slot key.

    It reads the same canonical model as the public page, so private run, issue and commit
    identifiers stay masked here too (tools/private_boundary.py). It is never a committed output.
    """
    baseline = project(root)
    latest = latest_recorded(root)
    key = [{"view": name, "cohort": f"Cohort {index:02d}", "repository": repo}
           for name, view in (("baseline", baseline), ("latest_recorded", latest))
           for index, repo in enumerate(cohort_slots(view), 1)]
    columns = COLUMNS + ["reason"]
    return {
        "gate12_operator.json": canonical(dict(baseline, latest_recorded=latest, cohort_key=key), pretty=True),
        "gate12_operator_key.csv": queue_csv(key, ["view", "cohort", "repository"]),
        "gate12_operator_baseline.csv": queue_csv(baseline["queue"], columns),
        "gate12_operator_latest.csv": queue_csv(latest["queue"], columns),
    }


def write_operator(folder: Path, root: Path = ROOT) -> list[Path]:
    """Write only to a trusted, operator-controlled folder outside the checkout."""
    folder = folder.resolve()
    source = root.resolve()
    here = next((p for p in (source, *source.parents) if (p / ".git").exists()), None)
    need(here is not None, "cannot establish the public repository boundary")
    need(folder != here and here not in folder.parents, "the operator view must be written outside this public repository")
    files = operator_outputs(root)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    targets = [folder / name for name in files]

    # Validate the entire destination set before writing any identified data.
    # lstat also detects dangling links; reject special files and hard links.
    for target in targets:
        try:
            info = target.lstat()
        except FileNotFoundError:
            continue
        reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not reparse,
             "unsafe operator output destination: " + target.name)

    # Never open an existing output pathname for writing. A same-directory
    # temporary file plus atomic replacement also avoids following a target
    # symlink introduced between preflight and replacement. The parent folder
    # itself must remain under the operator's control throughout the export.
    for target, raw in zip(targets, files.values()):
        fd, name = tempfile.mkstemp(prefix=".gate12-", dir=folder)
        temporary = Path(name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return targets

def outputs(root: Path = ROOT) -> dict[str, bytes]:
    view = project(root)
    view["latest_recorded"] = latest_recorded(root)
    view = public_projection(view)
    compact = canonical(view).decode("ascii").rstrip("\n")
    return {
        "gate12_data.json": canonical(view, pretty=True),
        "gate12_data.js": ("window.JADE_GATE12=" + compact + ";\n").encode("ascii"),
        "gate12_bd_queue.csv": queue_csv(view["queue"], COLUMNS),
        "gate12_latest_queue.csv": queue_csv(view["latest_recorded"]["queue"], COLUMNS + ["reason"]),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--write", action="store_true")
    group.add_argument("--operator", type=Path, metavar="FOLDER",
                       help="write the identified operator view to a folder outside this repository")
    args = parser.parse_args()
    if args.operator:
        for path in write_operator(args.operator):
            print("JADE_GATE12_OPERATOR", path.name)
        return
    for rel, raw in outputs().items():
        target = ROOT / "site" / rel
        if args.check:
            need(target.is_file() and target.read_bytes() == raw, "generated drift " + rel)
        else:
            target.write_bytes(raw)
    print("JADE_GATE12_" + ("PARITY_OK" if args.check else "WRITTEN"))


if __name__ == "__main__":
    main()
