# Landing gate — one checker for every root README

The GBOGEB root READMEs share the landing skeleton R2, piloted in GEMINI ([#54](https://github.com/GBOGEB/GEMINI/pull/54), [`LANDING_SKELETON.md`](https://github.com/GBOGEB/GEMINI/blob/main/docs/landing/LANDING_SKELETON.md)) and rolled out to 20 more repositories on 15–16 Nov 2026. The skeleton asks for its structure test to live in the Hub rather than be copied into each repository. This folder is that move, plus a freshness reading so a snapshot cannot go stale silently.

| File | Does |
|---|---|
| [`landing_check.py`](landing_check.py) | Checks one README: `## At a glance` then `## 1.`–`## 9.` in order, the seven card slots, one `<default-branch>@<sha>` snapshot with a date, every relative link and in-page anchor. Snapshot age comes from [`source_freshness.py`](../federation-atlas/source_freshness.py) (AGENTS.md L4). |
| [`landing_census.py`](landing_census.py) | Runs the check across the TOP21 roster and [`LANDING_COHORT.json`](LANDING_COHORT.json) in one pulse per repository (AGENTS.md L6), adds commits since the snapshot and a *refresh due* flag, and projects private repositories through [`private_boundary.py`](../jade_temple/tools/private_boundary.py). |
| [`../../.github/workflows/landing-gate.yml`](../../.github/workflows/landing-gate.yml) | Reusable `workflow_call` gate: structure failures are red, staleness is a warning (or red with `strict_freshness`). |
| [`../../.github/workflows/landing-census.yml`](../../.github/workflows/landing-census.yml) | Weekly census (Mondays 05:41 UTC) to the job summary and an artifact; never commits. |

## Adopt the gate in a repository

```yaml
# .github/workflows/landing.yml
name: Landing
on:
  pull_request:
    paths: [README.md]
  workflow_dispatch:
permissions:
  contents: read
jobs:
  landing:
    uses: GBOGEB/pipeline-automation-hub/.github/workflows/landing-gate.yml@master
```

## Run locally

```bash
python mission-control/landing_gate/landing_check.py <repo-root> --default-branch main --observed-on 2026-11-28
python mission-control/landing_gate/landing_census.py --today --out out/LANDING_CENSUS.json --reading out/LANDING_CENSUS_READING.md
python -m unittest discover -s mission-control/landing_gate/tests -p 'test_*.py' -v
```

Exit codes of `landing_check.py`: `0` pass, `1` structure failure or no README, `2` not FRESH under `--strict-freshness`.

## Rules

- **Shape, not truth.** A PASS proves the page's structure and link integrity. It grants no engineering, release or merge credit (`authority_transfer: false`).
- **Two clocks.** A snapshot is *refresh due* when it is older than the TTL (30 days) **or** more than `--drift-limit` commits (100) behind the default branch. Fast repositories drift long before they age.
- **Default branch only.** Only `<default-branch>@<sha>` references count towards the single-snapshot rule; fenced code is ignored.
- **Unknown is not pass.** No observation date means freshness `UNKNOWN`; an unreadable or truncated tree means links are not checked and structure is `UNKNOWN`, but adopted pages remain in the freshness/drift census. Refresh due is `null` when an unknown clock prevents a decision, `true` if either known clock proves refresh due, and `false` only when both clocks are known safe. Required card slots must appear once inside `At a glance`.
- **Private stays aggregate.** Every private repository's SHAs are masked, including repositories missing from `gogreen/token_census/REGISTRY.json`; those are listed as `registry_gaps` for the registry owner.
- **Workflow token only.** The weekly census reads with `github.token`, so private repositories other than the Hub read `UNKNOWN` until the owner grants a read token.
