#!/usr/bin/env python3
"""Read-only census of the cross-repo fine-grained tokens and what they changed.

For every secret in REGISTRY.json it compares each consumer workflow's
default-branch runs before and after the secret was saved, reads the failing
job's log for a token or setting signal, and probes the hub's own secrets with
one GET each. Telemetry only: no secret value is printed or stored, nothing is
written to GitHub, and the receipt carries no closure or merge credit.
"""
import argparse, json, os, pathlib, re, sys, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone

API = "https://api.github.com"
PROBE_REPO = "GBOGEB/cryoplant-project"  # private: only a valid token that selects it reads it
RED = {"failure", "timed_out", "startup_failure", "action_required"}
REDIRECT = {301, 302, 303, 307, 308}
# First match wins. Read from failed job logs only, so soft-skip notices never count.
SIGNALS = (
    ("AUTH_INVALID", re.compile(r'Bad credentials|"http_status":\s*401\b|\bHTTP[ :]401\b')),
    ("FORBIDDEN", re.compile(r'"http_status":\s*403\b|\bHTTP[ :]403\b|Resource not accessible by personal access token')),
    ("REPO_SETTING", re.compile(r"GitHub Actions is not permitted to create or approve pull requests")),
    ("SECRET_MISSING", re.compile(r"is required for governed PR|[A-Z_]+_TOKEN not configured")),
)
TOKEN_SIGNALS = {"AUTH_INVALID", "FORBIDDEN", "SECRET_MISSING"}
PROBE_STATES = {200: "VALID", 401: "INVALID", 403: "FORBIDDEN", 404: "NOT_SELECTED"}
OWNER_TEXT = {
    "AUTH_INVALID": "re-save this secret from token #{token}: GitHub rejects the stored value (401)",
    "FORBIDDEN": "token #{token} lacks a permission this workflow needs (403)",
    "SECRET_MISSING": "the workflow reports the secret as missing",
    "REPO_SETTING": "repo setting: Settings > Actions > General > allow GitHub Actions to create pull requests",
}


EXPIRY_HEADER = "github-authentication-token-expiration"
EXPIRY_RX = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}) (UTC|[+-]\d{4})")
WARN_DAYS, RED_DAYS = 14, 3


class ReadError(Exception):
    def __init__(self, status):
        super().__init__("HTTP %s" % status)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def http(url, token=None, timeout=30):
    """GET without following redirects, so a log redirect never carries the token."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "GoGREEN-Token-Census",
               "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = "Bearer " + token
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(urllib.request.Request(url, headers=headers), timeout=timeout) as response:
            return response.status, response.read(), None
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Location")


def http_expiry(url, token, timeout=30):
    """GET and return only GitHub's token expiry header (None when it is absent)."""
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "GoGREEN-Token-Census",
        "Authorization": "Bearer " + token})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            return response.headers.get(EXPIRY_HEADER)
    except urllib.error.HTTPError as exc:
        return exc.headers.get(EXPIRY_HEADER)
    except OSError:
        return None  # the probe already reports an unreachable API


def parse_expiry(value):
    """The header as a UTC datetime, or None. Only a real date gets through, never the raw text."""
    match = EXPIRY_RX.fullmatch((value or "").strip())
    if not match:
        return None
    day, clock, zone = match.groups()
    try:
        moment = datetime.strptime("%s %s %s" % (day, clock, zone.replace("UTC", "+0000")), "%Y-%m-%d %H:%M:%S %z")
    except ValueError:
        return None
    return moment.astimezone(timezone.utc)


def expiry_level(days_left):
    if days_left is None:
        return "UNKNOWN"
    return "RED" if days_left <= RED_DAYS else "YELLOW" if days_left <= WARN_DAYS else "OK"


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def load_registry(path):
    return load_registry_from(json.loads(pathlib.Path(path).read_text(encoding="utf-8")))


def load_registry_from(registry):
    if registry.get("schema") != "gogreen.token.registry.v1":
        raise ValueError("unexpected registry schema")
    tokens = {t["id"] for t in registry["tokens"]}
    seen = set()
    for s in registry["secrets"]:
        key = (s["repo"], s.get("environment"), s["name"])
        if key in seen:
            raise ValueError("duplicate secret " + s["name"])
        seen.add(key)
        if s["token"] not in tokens:
            raise ValueError("secret %s names unknown token %s" % (s["name"], s["token"]))
        if s.get("set_at") is None and not s.get("optional"):
            raise ValueError("required secret %s has no save time" % s["name"])
        if s.get("set_at"):
            parse_time(s["set_at"])
        if not s["consumers"]:
            raise ValueError("secret %s has no consumer" % s["name"])
        for c in s["consumers"]:
            if not all(c.get(k) for k in ("repo", "workflow", "branch", "without")):
                raise ValueError("incomplete consumer for " + s["name"])
            if "events" in c and not (isinstance(c["events"], list) and c["events"]):
                raise ValueError("consumer events must be a non-empty list for " + s["name"])
            if "job" in c and not (isinstance(c["job"], str) and c["job"]):
                raise ValueError("consumer job must be a job name for " + s["name"])
    if not set(registry["private_readers"]) <= {s["name"] for s in registry["secrets"]}:
        raise ValueError("private reader is not a registered secret")
    return registry


def _state(run):
    return "GREEN" if run.get("conclusion") == "success" else "RED"


def lane_verdict(set_at, runs):
    """Compare the last terminal run before the secret was saved with the latest one after."""
    terminal = sorted((r for r in runs if _terminal(r)), key=lambda r: r["created_at"])
    latest = terminal[-1] if terminal else None
    out = {"latest": _state(latest) if latest else None,
           "latest_run": ({"id": latest["id"], "created_at": latest["created_at"],
                           "event": latest.get("event"), "url": latest.get("html_url")}
                          if latest else None)}
    if set_at is None:
        out.update(verdict="NOT_SET", before=None, after=None, runs_since_set=0)
        return out
    before = [r for r in terminal if parse_time(r["created_at"]) < set_at]
    after = [r for r in terminal if parse_time(r["created_at"]) >= set_at]
    was = _state(before[-1]) if before else None
    now = _state(after[-1]) if after else None
    if now is None:
        verdict = "NO_RUN_SINCE_SET"
    elif was is None:
        verdict = "NEW_" + now
    elif (was, now) == ("RED", "GREEN"):
        verdict = "FIXED"
    elif (was, now) == ("GREEN", "GREEN"):
        verdict = "GREEN"
    elif (was, now) == ("GREEN", "RED"):
        verdict = "BROKE"
    else:
        verdict = "STILL_RED"
    out.update(verdict=verdict, before=was, after=now, runs_since_set=len(after),
               green_since_set=sum(1 for r in after if _state(r) == "GREEN"),
               red_since_set=sum(1 for r in after if _state(r) == "RED"))
    return out


def classify_log(text):
    for name, pattern in SIGNALS:
        if pattern.search(text):
            return name
    return "NONE"


class GitHub:
    def __init__(self, public_token, private_token, private_repos, fetch=http):
        self.public_token, self.private_token = public_token, private_token
        self.private_repos, self.fetch = set(private_repos), fetch

    def _token(self, repo):
        return self.private_token if repo in self.private_repos else self.public_token

    def json(self, repo, path):
        status, body, _ = self.fetch(API + "/repos/" + repo + path, self._token(repo))
        if status != 200:
            raise ReadError(status)
        return json.loads(body)

    def log(self, repo, job_id):
        status, body, location = self.fetch(
            "%s/repos/%s/actions/jobs/%d/logs" % (API, repo, job_id), self._token(repo))
        if status in REDIRECT and location:
            status, body, _ = self.fetch(location, None)
        if status != 200:
            raise ReadError(status)
        return body.decode("utf-8", "replace")


def _terminal(run):
    return run.get("status") == "completed" and (
        run.get("conclusion") == "success" or run.get("conclusion") in RED)


def list_runs(gh, consumer, set_at, per_page=100, max_pages=10):
    """Page newest-first until a terminal run from before the save is in hand.

    Returns (runs, baseline_complete). Without a save time one page is enough.
    """
    runs = []
    for page in range(1, max_pages + 1):
        raw = gh.json(consumer["repo"], "/actions/workflows/%s/runs?branch=%s&per_page=%d&page=%d"
                      % (consumer["workflow"], consumer["branch"], per_page, page)).get("workflow_runs", [])
        batch = ([r for r in raw if r.get("event") in consumer["events"]]  # events that use the secret
                 if consumer.get("events") else raw)
        runs += batch
        if set_at is None or any(_terminal(r) and parse_time(r["created_at"]) < set_at for r in batch):
            return runs, True
        if len(raw) < per_page:
            return runs, True  # history exhausted: there is no earlier run
    return runs, False


def job_view(gh, repo, runs, job, set_at, max_runs=15):
    """Replace each run's conclusion with that of the named job; drop runs where it did not run.

    A workflow can be green while the job that uses the secret was skipped (for
    example dispatch without the opt-in), which must not count as the token working.
    """
    out = []
    for run in sorted((r for r in runs if r.get("status") == "completed"),
                      key=lambda r: r["created_at"], reverse=True)[:max_runs]:
        jobs = gh.json(repo, "/actions/runs/%d/jobs?per_page=100" % run["id"]).get("jobs", [])
        mine = [j for j in jobs if j.get("name") == job]
        if not mine or not all(_terminal(j) for j in mine):
            continue
        state = "success" if all(j["conclusion"] == "success" for j in mine) else "failure"
        out.append(dict(run, conclusion=state))
        if set_at is not None and parse_time(run["created_at"]) < set_at:
            break  # baseline found
    return out


def red_signal(gh, repo, run_id, max_jobs=3):
    try:
        jobs = gh.json(repo, "/actions/runs/%d/jobs?per_page=100" % run_id).get("jobs", [])
        failed = [j for j in jobs if j.get("conclusion") in RED][:max_jobs]
        for job in failed:
            signal = classify_log(gh.log(repo, job["id"]))
            if signal != "NONE":
                return signal
        return "NONE"
    except ReadError:
        return "UNREAD"


def probe(token, fetch=http):
    if not token:
        return "UNSET"
    status, _, _ = fetch(API + "/repos/" + PROBE_REPO, token)
    # Return only constants: nothing derived from the token-bearing response reaches logs or receipts.
    for code, label in PROBE_STATES.items():
        if status == code:
            return label
    return "HTTP_OTHER"


def action_for(lane):
    """OK, WAIT, OWNER (the token owner acts) or THREAD (a red that is not the token)."""
    if lane["verdict"] == "UNREAD":
        return "OWNER", "the census cannot read this workflow (HTTP %s)" % lane.get("read_status")
    if lane.get("probe") not in (None, "VALID", "NOT_PROBED"):
        return "OWNER", "hub probe says %s: re-save from token #%s" % (lane["probe"], lane["token"])
    if lane["verdict"] == "NO_RUN_SINCE_SET":
        return "WAIT", "no default-branch run has used the secret since it was saved"
    if lane.get("latest") != "RED":
        return "OK", "latest run green"
    signal = lane.get("signal", "NONE")
    if signal in OWNER_TEXT:
        return "OWNER", OWNER_TEXT[signal].format(token=lane["token"])
    return "THREAD", "red for a reason other than the token (signal %s); needs a lane owner" % signal


def census(registry, gh, probes, now, expiries=None):
    """``expiries``: hub secret name to the expiry date GitHub reported, or None."""
    expiries = expiries or {}
    lanes = []
    for s in registry["secrets"]:
        set_at = parse_time(s["set_at"]) if s.get("set_at") else None
        for c in s["consumers"]:
            lane = {"secret": s["name"], "secret_repo": s["repo"], "environment": s.get("environment"),
                    "token": s["token"], "optional": bool(s.get("optional")), "repo": c["repo"],
                    "workflow": c["workflow"], "branch": c["branch"], "without_secret": c["without"]}
            if s["repo"] == registry["hub"]:
                lane["probe"] = probes.get(s["name"], "UNSET")
            try:
                runs, lane["baseline_complete"] = list_runs(gh, c, set_at)
                if c.get("job"):  # judge only runs where the secret's own job actually ran
                    runs = job_view(gh, c["repo"], runs, c["job"], set_at)
                lane.update(lane_verdict(set_at, runs))
                if lane["latest"] == "RED":
                    lane["signal"] = red_signal(gh, c["repo"], lane["latest_run"]["id"])
            except ReadError as exc:
                lane.update(verdict="UNREAD", read_status=exc.status)
            lane["action"], lane["why"] = action_for(lane)
            lanes.append(lane)
    tokens = []
    for t in registry["tokens"]:
        own = [s for s in registry["secrets"] if s["token"] == t["id"]]
        saved = [parse_time(s["set_at"]) for s in own if s.get("set_at")]
        mine = [l for l in lanes if l["token"] == t["id"]]
        estimate = min(saved) + timedelta(days=t["expires_days"]) if saved else None
        reported = [expiries[s["name"]] for s in own if expiries.get(s["name"])]
        expires = min(reported) if reported else estimate
        days_left = (expires - now).days if expires else None
        tokens.append({"id": t["id"], "name": t["name"],
                       "secrets_saved": len(saved), "secrets_required": sum(1 for s in own if not s.get("optional")),
                       "probes": {s["name"]: probes[s["name"]] for s in own if s["name"] in probes},
                       "lanes": {a: sum(1 for l in mine if l["action"] == a) for a in ("OK", "OWNER", "THREAD", "WAIT")},
                       "expires_estimate": estimate.strftime("%Y-%m-%d") if estimate else None,
                       "expires": expires.strftime("%Y-%m-%d") if expires else None,
                       "expires_source": "GITHUB" if reported else "ESTIMATE" if estimate else None,
                       "days_left": days_left, "expiry_level": expiry_level(days_left)})
    stacks = {}
    for lane in lanes:
        if lane["action"] == "THREAD":
            stacks.setdefault(lane["repo"], []).append(lane["workflow"])
    unhealthy = [l for l in lanes if l.get("signal") in TOKEN_SIGNALS
                 or l.get("probe") not in (None, "VALID", "NOT_PROBED")]
    # An estimate only warns: token #1 showed that it can be months off.
    expiring = [t for t in tokens if t["expiry_level"] == "RED" and t["expires_source"] == "GITHUB"]
    return {"schema": "gogreen.token.census.v1", "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "registry_observed_at": registry["observed_at"], "probes": probes, "tokens": tokens, "lanes": lanes,
            "totals": {"lanes": len(lanes), **{a.lower(): sum(1 for l in lanes if l["action"] == a)
                                               for a in ("OK", "OWNER", "THREAD", "WAIT")},
                       "fixed": sum(1 for l in lanes if l.get("verdict") == "FIXED"),
                       "broke": sum(1 for l in lanes if l.get("verdict") == "BROKE"),
                       "runs_since_set": sum(l.get("runs_since_set", 0) for l in lanes)},
            "threads_needed": [{"stack": repo, "lanes": wfs} for repo, wfs in sorted(stacks.items())],
            "token_health": "ACTION_REQUIRED" if unhealthy or expiring else "HEALTHY",
            "formal_root_closure_credit": 0, "merge_authorized": False}


def markdown(receipt):
    t = receipt["totals"]
    lines = ["# Token census, %s" % receipt["generated_at"], "",
             "Token health: **%s**. %d lanes: %d OK, %d owner action, %d need a thread, %d waiting for a run. "
             "%d fixed and %d broken since their secret was saved; %d consumer runs since."
             % (receipt["token_health"], t["lanes"], t["ok"], t["owner"], t["thread"], t["wait"],
                t["fixed"], t["broke"], t["runs_since_set"]), "",
             "| # | Token | Secrets saved | Hub probe | OK / owner / thread / wait | Expires (days left) |",
             "|---|---|---|---|---|---|"]
    for tok in receipt["tokens"]:
        probes = ", ".join("%s %s" % (k, v) for k, v in tok["probes"].items()) or "n/a"
        lanes = "{OK} / {OWNER} / {THREAD} / {WAIT}".format(**tok["lanes"])
        lines.append("| %d | `%s` | %d of %d | %s | %s | %s (%s) |" % (
            tok["id"], tok["name"], tok["secrets_saved"], tok["secrets_required"], probes, lanes,
            (tok["expires"] or "unknown") + (" estimated" if tok["expires_source"] == "ESTIMATE" else ""),
            tok["days_left"]))
    lines += ["", "| Secret | Consumer | Before → after | Runs since | Signal | Action |", "|---|---|---|---|---|---|"]
    for l in receipt["lanes"]:
        lines.append("| `%s` | %s `%s` | %s → %s (%s) | %s | %s | **%s**: %s |" % (
            l["secret"], l["repo"].split("/")[1], l["workflow"], l.get("before") or "-", l.get("after") or "-",
            l["verdict"], l.get("runs_since_set", 0), l.get("signal", "-"), l["action"], l["why"]))
    lines.append("")
    if receipt["threads_needed"]:
        lines.append("Threads needed (reds that are not the token):")
        lines += ["- %s: %s" % (s["stack"], ", ".join(s["lanes"])) for s in receipt["threads_needed"]]
    else:
        lines.append("No new thread is needed: every red lane is a token or setting action for the owner.")
    return "\n".join(lines) + "\n"


def _esc(text):
    return str(text).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


ANNOTATION_LIMIT = 10  # GitHub shows at most 10 error and 10 warning annotations per step
# Receipt field names, read by variable so the annotation path carries only names and states.
F_CRED, F_ID = "secret", "token"


def annotations(receipt):
    """Check annotations (Actions workflow commands) for the findings the owner must act on.

    Built from the written receipt, which the artifact already publishes: secret names, probe states
    and lane verdicts only, never a value. One error per affected secret (its probe state and every
    OWNER lane) and one warning per THREAD lane, each capped below GitHub's per-step limit.
    """
    names = {t["id"]: t["name"] for t in receipt["tokens"]}
    states = {}
    for t in receipt["tokens"]:
        states.update(t["probes"])
    groups = {}
    for lane in receipt["lanes"]:
        if lane["action"] == "OWNER":
            g = groups.setdefault(lane[F_CRED], {"id": lane[F_ID], "lanes": []})
            g["lanes"].append("%s %s: %s" % (lane["repo"].split("/")[-1], lane["workflow"], lane["why"]))
    for cred, state in states.items():
        if state not in ("VALID", "NOT_PROBED"):
            groups.setdefault(cred, {"id": next((t["id"] for t in receipt["tokens"] if cred in t["probes"]), 0),
                                     "lanes": []})
    errors = []
    for cred in sorted(groups):
        g = groups[cred]
        state = states.get(cred, "NOT_PROBED")
        head = "token #%s %s; hub probe of %s: %s" % (g["id"], names.get(g["id"], "?"), PROBE_REPO, state)
        if state not in ("VALID", "NOT_PROBED"):
            head += " (UNSET: empty; INVALID: re-save; NOT_SELECTED: repo not selected or org approval pending)"
        body = head + ". Affected: " + ("; ".join(g["lanes"]) if g["lanes"] else "no lane yet")
        errors.append("::error title=token census: %s::%s" % (_esc(cred), _esc(body)))
    expiry_warnings = []
    for t in receipt["tokens"]:
        if t.get("expiry_level") not in ("RED", "YELLOW"):
            continue
        red = t["expiry_level"] == "RED" and t["expires_source"] == "GITHUB"
        when = "expired on" if t["days_left"] < 0 else "expires on"
        if t["expires_source"] == "ESTIMATE":
            when = "is estimated to expire on"
        line = "::%s title=token census: expiry::%s" % ("error" if red else "warning", _esc(
            "token #%s %s %s %s (%d days left); renew it and re-save its secrets"
            % (t["id"], t["name"], when, t["expires"], t["days_left"])))
        (errors if red else expiry_warnings).append(line)
    warnings = expiry_warnings + ["::warning title=token census THREAD: %s::%s" % (_esc(l["workflow"]), _esc(
        "%s on %s: %s" % (l[F_CRED], l["repo"], l["why"]))) for l in receipt["lanes"] if l["action"] == "THREAD"]

    def cap(lines, level):
        if len(lines) <= ANNOTATION_LIMIT:
            return lines
        rest = len(lines) - (ANNOTATION_LIMIT - 1)
        return lines[:ANNOTATION_LIMIT - 1] + ["::%s title=token census::%d more findings in the step summary and the "
                                               "artifact" % (level, rest)]
    return cap(errors, "error") + cap(warnings, "warning")


def main(argv=None, environ=None, fetch=http, now=None, expiry_fetch=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--registry", required=True, type=pathlib.Path)
    parser.add_argument("--out", required=True, type=pathlib.Path)
    args = parser.parse_args(argv)
    env = os.environ if environ is None else environ
    registry = load_registry(args.registry)
    hub_secrets = [s["name"] for s in registry["secrets"] if s["repo"] == registry["hub"]]
    # CI passes every PROBE_<secret> (empty when unset); a local owner run passes none.
    probes = {name: probe(env["PROBE_" + name], fetch) if "PROBE_" + name in env else "NOT_PROBED"
              for name in hub_secrets}
    if expiry_fetch is None and fetch is http:  # a fake fetch never reaches the network
        expiry_fetch = http_expiry
    expiries = {name: parse_expiry(expiry_fetch(API + "/rate_limit", env["PROBE_" + name]))
                for name in hub_secrets if expiry_fetch and env.get("PROBE_" + name)}
    private = env.get("PRIVATE_READ_TOKEN") or next(
        (env["PROBE_" + n] for n in registry["private_readers"] if probes.get(n) == "VALID"), "")
    gh = GitHub(env.get("GH_TOKEN", ""), private, registry["private_repos"], fetch)
    receipt = census(registry, gh, probes, now or datetime.now(timezone.utc), expiries)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "token_census.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8", newline="\n")
    (args.out / "token_census.md").write_text(markdown(receipt), encoding="utf-8", newline="\n")
    if env.get("GITHUB_ACTIONS") == "true":  # live CI only; offline tests stay silent
        published = json.loads((args.out / "token_census.json").read_text(encoding="utf-8"))
        for line in annotations(published):
            print(line)
    print(json.dumps({"token_health": receipt["token_health"], **receipt["totals"]}))
    return 1 if receipt["token_health"] != "HEALTHY" else 0


if __name__ == "__main__":
    sys.exit(main())
