# Branch hygiene

Lossless burn-down of stale branches, census of 2026-10-11 against `master`.
353 non-default branches were classified.

| List | Mode | Branches |
| --- | --- | --- |
| `W1_DELETE_MERGED_20261011.tsv` | delete | 271 |
| `W2_ARCHIVE_SUPERSEDED_20261011.tsv` | archive | 53 |
| `W3_ARCHIVE_EVOLVED_20261011.tsv` | archive | 18 |
| `W4_ARCHIVE_NEVER_LANDED_20261011.tsv` | archive | 11 |

Run a list with **Actions → Branch hygiene (lossless) → Run workflow**:
first with `execute` off (dry run), then on.
`scripts/branch_hygiene_delete.py` re-checks every branch at run time and
skips it unless its head is still the census SHA, it is not protected and
has no open pull request, and:

- `delete`: every commit is on `master`, or a merged pull request has this
  exact head (the commits stay reachable as `refs/pull/<n>/head`);
- `archive`: the head is first tagged `archive/<branch>` and the tag is
  read back.

Restore any branch with the command in the run's receipt:
`git push origin <sha>:refs/heads/<branch>` (for archived ones the tag
also works: `git push origin archive/<branch>:refs/heads/<branch>`).

Run `W4_ARCHIVE_NEVER_LANDED` only after its branches are reviewed for
unlanded fixes.

For every repo of the owner at once, and for local clones, use the workstation step
`tools/workstation/Invoke-BranchHygiene.ps1`. It builds the list from live branches
and runs this same script on it (see `tools/workstation/README.md`).

## W15 census, 2027-01-01

Every live branch was classified against `master` b3442228.

| List | Mode | Branches |
| --- | --- | --- |
| `W15_DELETE_MERGED_20270101.tsv` | delete | 131 |
| `W15_ARCHIVE_EVOLVED_20270101.tsv` | archive | 55 |

- Delete: every commit is on `master`, or a PR merged into `master` has this exact head.
- Archive: the branch's PR was closed, or the branch moved after its merge. Every file it
  touched still exists on `master`, or its content does. Differing edits stay on the archive tag.

Not listed:

- 27 branches with a commit in the last 7 days and 17 with open PRs.
- 3 branches that a workflow or script on `master` names:
  `code-purple/jade-n5-exact-head-testflight-20261019` (default `-CloneRef` of `Start-JadeSprint.ps1`),
  `code-purple/jade-n3-release-sprint-dag-20261019` and `docs/gm-i-c-r2-p0005-mermaid-bd`.
- 28 branches that need a review first: most hold files that are not on `master`. 11 of them are the
  `W4_ARCHIVE_NEVER_LANDED_20261011.tsv` rows, whose heads are unchanged.

A dry run on 2027-01-01 found every row eligible (131/131 and 55/55 lossless).
