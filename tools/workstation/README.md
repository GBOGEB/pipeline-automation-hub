# Workstation audit runner

`Invoke-WorkspaceAudit.ps1` is a recurring check for the owner's Windows workstation. It turns three CI lessons into one report:

| Lesson | What the audit does |
| --- | --- |
| L5: push branches early | Marks a repo or worktree **PUSH-ME** when it has commits that are on no remote (or it is ahead of its upstream) and the oldest of them is older than `-PushAfterHours` (default 4). |
| L8: stale `GITHUB_TOKEN` | Reports `GITHUB_TOKEN` / `GH_TOKEN` at Process, User and Machine scope, tests each value with `gh api user`, and compares the result with the `gh` keyring login. It prints the command that removes the token. It never runs that command. |
| L9: C: is tight | Measures every git repo or worktree directly under `-Root`, classifies each one, and adds up the space that removing the **REMOVABLE** entries would free. |

The script needs PowerShell 7 (`pwsh`), `git` and `gh`. It installs nothing. Every `gh` call runs in a child process without `GITHUB_TOKEN`/`GH_TOKEN`, so the keyring login works even while a stale token is still set. The script's own environment is never changed.

## Run it

```powershell
# Report only (the default). Writes a table, then a JSON file to $env:TEMP.
pwsh -NoProfile -File tools\workstation\Invoke-WorkspaceAudit.ps1

# Choose the root, the threshold or the report folder
pwsh -NoProfile -File tools\workstation\Invoke-WorkspaceAudit.ps1 -Root D:\work -PushAfterHours 8 -ReportPath $env:LOCALAPPDATA\workspace-audit

# Faster run without measuring sizes, or without the token check
pwsh -NoProfile -File tools\workstation\Invoke-WorkspaceAudit.ps1 -SkipSize -SkipTokenCheck
```

## Classes

| Class | Meaning |
| --- | --- |
| **REMOVABLE** | Clean (no modified or untracked files), no unpushed commits, and its PR is merged or closed, or HEAD is already in the default branch. Clones must also pass these checks: they host no linked worktrees, have no stash entries, have no unpushed commits on any local branch, and are not the last clone of their repo under the root. |
| **PUSH-ME** | Its commits exist only locally (no upstream, or ahead of it), are older than `-PushAfterHours`, and passed the triage below. Triage first: read the `Triage` column, then push and open a draft PR. See [PUSH-ME triage](#push-me-triage). |
| **LANDED** | Looked unpushed, but HEAD is on a remote branch, is in a merged PR, or has a tree-identical twin. Nothing to push. |
| **STALE** | Pre-purge history. Never push it. |
| **PUBLIC-RISK** | The remote is public and lacks office or PDF files that HEAD tracks. Never push it. |
| **KEEP** | Anything else, with the reason: dirty, an open PR, younger unpushed work, the main repo of other worktrees, locked, or excluded because it is in use. |
| **LEFTOVER** | A folder that matches `-LeftoverPattern` (`wt-*`, `qa-tmp-*`, `ABACUS*`, `CODEX*`) but has no `.git`. These are usually what remains of a removed worktree, such as a `.pytest_cache` or an empty folder. They are only reported. Check them, then delete them yourself. |

Unpushed commits are counted against all remote-tracking refs. A clone with a narrow fetch refspec, like `mc-integration`, never gets those refs for branches it pushes. In that case the script asks `git ls-remote origin` before it calls the work unpushed.

## PUSH-ME triage

On 2026-11-08 only 2 of 16 PUSH-ME entries held real unlanded work (#1167). Pushing the other 14 would have been wrong, and for some of them harmful. Before the audit calls an entry PUSH-ME, it now checks the following, in order. The first check that matches sets the class and fills the `Triage` column. `NeverPush` is true for STALE and PUBLIC-RISK.

1. **On a remote branch** (LANDED). `git branch -r --contains HEAD` finds it, or a branch tip from `git ls-remote --heads origin` equals HEAD. This also covers detached HEADs and single-branch clones.
2. **In a merged PR** (LANDED). `gh api repos/<owner>/<repo>/commits/<sha>/pulls` lists a merged PR.
3. **Tree-identical twin** (LANDED). `git diff --quiet HEAD <ref>` passes for the upstream, `origin/<branch>` or the default branch. This covers a rebased copy, a twin merge and an empty commit.
4. **Pre-purge history** (STALE). The oldest unpushed commit has a twin on the default branch with the same author date, author and subject, and that twin lacks paths the local commit touches (or git cannot tell). A twin with the same paths is a cherry-pick: the work stays PUSH-ME with a note to confirm. Pushing it would put purged history back into the repo.
5. **Public repo guard** (PUBLIC-RISK). `gh api repos/<owner>/<repo>` says the repo is public, and HEAD tracks office or PDF files that the upstream or default branch lacks.

Only an entry that passes all five checks stays PUSH-ME. Before you push, still read its log. A clone with no remote, or a probe branch, needs the owner's decision.

**Failed `git worktree prune`.** The prune's stderr is captured and reported as `prune failed`. In OneDrive, `.git/worktrees/<name>` can hold read-only reparse points, so the prune fails with `Permission denied`. With `-Apply`, the script then runs `attrib -R <dir> /S /D` on that one admin folder only, and prunes again (`prune (retry)`). It never touches any folder outside `.git/worktrees`.

Tests: `python -m unittest tools/workstation/test_workspace_audit.py` (fake git, gh and attrib runners; never passes `-Apply` to the audit).

## `-Apply` (removal)

```powershell
pwsh -NoProfile -File tools\workstation\Invoke-WorkspaceAudit.ps1 -Apply                      # linked worktrees only
pwsh -NoProfile -File tools\workstation\Invoke-WorkspaceAudit.ps1 -Apply -AllowCloneDelete    # also duplicate clones (interactive)
```

- Removes only the **REMOVABLE** entries. Before each removal it checks the entry again, and skips it if it became dirty, gained unpushed commits, or moved HEAD since the scan.
- Linked worktrees are removed with `git worktree remove <path>` and never with `--force`, so git also refuses if anything is left uncommitted. The branch itself is kept.
- Standalone clones are removed only when `-AllowCloneDelete` is also passed. They go to the **Recycle Bin**, not a hard delete. Windows asks before it permanently deletes a folder that is too big for the Recycle Bin, so run this interactively. Do not schedule `-AllowCloneDelete`. The space comes back only after you empty the Recycle Bin.
- Afterwards it runs `git worktree prune` in every main repo it saw. A failed prune is reported, see [PUSH-ME triage](#push-me-triage).
- `-Exclude` (default `wt-jade5`, `wt-lesson*`) lists folder names that are never removed.

## Fixing a stale token (lesson 8)

If the report shows a token with `Valid = False`, remove it yourself and open a new shell:

```powershell
[Environment]::SetEnvironmentVariable('GITHUB_TOKEN', $null, 'User')
[Environment]::SetEnvironmentVariable('GITHUB_TOKEN', $null, 'Machine')   # elevated shell, only if set there
Remove-Item Env:GITHUB_TOKEN -ErrorAction SilentlyContinue                # current shell only
```

A value set only at Process scope was usually inherited from the parent app, such as a desktop app that was started while the variable was still set. Restart that app after removing the User/Machine value.

## Wiring into the weekly disk-hygiene task (report only)

The existing scheduled task `\Disk Hygiene (weekly)` runs `python ...\codex-tools\tools\disk_hygiene\disk_hygiene.py --apply` on Mondays at 08:30. To have it also produce this audit, add a second action. Do **not** pass `-Apply`.

1. Copy the script to a stable location, because worktrees come and go:

   ```powershell
   $dst = 'C:\Users\gbonthuy\Documents\Codex\codex-tools\tools\workstation'
   New-Item -ItemType Directory -Force $dst | Out-Null
   Copy-Item tools\workstation\Invoke-WorkspaceAudit.ps1 $dst
   ```

2. Add the action (your own account, no elevation needed if you created the task):

   ```powershell
   $task = Get-ScheduledTask -TaskName 'Disk Hygiene (weekly)'
   $audit = New-ScheduledTaskAction -Execute 'pwsh.exe' `
       -Argument "-NoProfile -NonInteractive -File `"$dst\Invoke-WorkspaceAudit.ps1`" -ReportPath `"$env:LOCALAPPDATA\workspace-audit`"" `
       -WorkingDirectory $dst
   Set-ScheduledTask -TaskName 'Disk Hygiene (weekly)' -Action (@($task.Actions) + $audit)
   ```

3. Each Monday, read the newest `workspace-audit-*.json` in `%LOCALAPPDATA%\workspace-audit`. Run `-Apply` by hand when the REMOVABLE list looks right.

To undo step 2, run `Set-ScheduledTask -TaskName 'Disk Hygiene (weekly)' -Action $task.Actions[0]`.

## In use right now (2026-10-23)

These worktrees under the work root are in use by active sessions. Do not remove them, even if the audit marks them REMOVABLE later:

- `wt-jade5`
- the seven lesson workers' `wt-lesson*` worktrees. Six of them existed when this was written: `wt-lesson1-fpc`, `wt-lesson2-rulesets`, `wt-lesson3-pins`, `wt-lesson4-rules`, `wt-lesson6-jade` and `wt-lesson9-workstation`.

The default `-Exclude` already covers `wt-jade5` and `wt-lesson*`. Once those PRs land, rerun the audit, and they will show up as REMOVABLE when they are clean.

# Generated-output conflict resolver

`Resolve-RegenConflicts.ps1` clears merge conflicts that are only in generated, SHA-pinned outputs, such as `mission-control/gogreen/launcher/launcher.json` and `index.html`. These files embed blob OIDs and commit SHAs. Every merge to master moves them, so every open PR that also touched them conflicts. Resolving the hunks by hand is wasted work: the right content is whatever the generators produce from the merged sources.

The generated set is read from `CHAIN` in `mission-control/jade_temple/tools/regen.py` at the base commit (the owner of that list). Add more with `-ExtraGenerated 'path/**'`.

```powershell
# Dry run for one or more PRs. Merges and regenerates in a scratch worktree, pushes nothing.
pwsh -NoProfile -File tools\workstation\Resolve-RegenConflicts.ps1 -Pr 1036,1038

# Every open CONFLICTING PR in the repo: dry run first, then push the ones that end RESOLVED
pwsh -NoProfile -File tools\workstation\Resolve-RegenConflicts.ps1 -All
pwsh -NoProfile -File tools\workstation\Resolve-RegenConflicts.ps1 -All -Push
```

For each PR, the script merges `origin/<base>` into the PR head in one reused scratch worktree (`-WorkTree`, default `%TEMP%\pah-regen-resolver`, removed at the end). It takes the base copy of each conflicted generated file, commits the merge, then runs `regen.py --write` and commits until nothing changes. It ends with `regen.py --check`. The push is a fast-forward of the PR branch, guarded by `--force-with-lease` against the head it merged into. It never changes draft state, never comments and never merges.

| Class | Meaning |
| --- | --- |
| **MANUAL** | A conflicted path is not a generated output. Nothing is changed. Resolve it by hand, then run `regen.py --write`. |
| **STALE** | After regen, a step that is fresh at the base is still stale at the PR. Not pushed (`-AllowStale` overrides). Steps already stale at the base are listed, but don't block. |
| **FAIL** | git, gh or a generator failed, or the branch moved while the script ran. Re-run. |
| **LIVE** | Another worktree on the branch is dirty or has a reflog entry younger than `-LiveMinutes`. Leave it to that session. |
| **FORK** | The head is in a fork. Resolve it there. |
| **RESOLVED** | Clean merge plus regen, and `--check` passes. Dry run only: re-run with `-Push`. |
| **PUSHED** | Pushed. Once CI finishes on the new head, write the FPC receipt (`python scripts/fpc_receipt.py --pr N --write`, or pass `-WriteReceipt`). |
| **NOOP** | The PR already contains the base, and regen changed nothing. |

The script exits 1 if any PR ends FAIL or STALE. A JSON report is written to `-ReportPath`.

# Checkout-free PR restack

`Restack-Pr.ps1` rebases PR branches without a checkout or worktree, so it needs almost no disk. It restacked hub #930, CODEX#1211 and CODEX#1214 with 0.9 GB free on C: (issue #946, 2026-10-27). It needs git 2.40 or later and refuses to start on older git.

For each PR it fetches the head and the base into `refs/restack/<n>/{head,onto}` and refuses if the head moved since `gh` read it. It then replays each non-merge commit with `git merge-tree --write-tree` and `git commit-tree`, keeping the author. A commit whose change is already upstream is skipped, as `git rebase` does.

```powershell
Remove-Item Env:GITHUB_TOKEN, Env:GH_TOKEN -ErrorAction SilentlyContinue
# Dry run (the default): prints the replay plan, writes only refs/restack/<n>/rebased, pushes nothing
pwsh -NoProfile -File tools\workstation\Restack-Pr.ps1 -Clone C:\repos\pah_tools -Repo GBOGEB/pipeline-automation-hub -Pr 930
# Drop regen/autoregen commits (rerun the generator afterwards), or cut a squash-merged parent's commits
pwsh -NoProfile -File tools\workstation\Restack-Pr.ps1 -Clone <clone> -Repo <owner/repo> -Pr 930 -Drop 'regen'
pwsh -NoProfile -File tools\workstation\Restack-Pr.ps1 -Clone <clone> -Repo <owner/repo> -Pr 2094 -Upstream <old parent head SHA>
# Push, only after reading the dry run
pwsh -NoProfile -File tools\workstation\Restack-Pr.ps1 -Clone <clone> -Repo <owner/repo> -Pr 930 -Apply
```

The dry run prints one `plan:` line per PR, then `pick`, `drop` or `skip` for each commit, and ends with `CLEAN` or `CONFLICT at <commit>` plus the conflicted files. It never changes `refs/heads/*` or the remote. `-Apply` pushes the result with `--force-with-lease=<branch>:<head SHA GitHub reported>`, so a concurrent push is never overwritten. Fork PRs and closed PRs are skipped. Clean up afterwards with `git -C <clone> for-each-ref --format='%(refname)' refs/restack | % { git -C <clone> update-ref -d $_ }`.

`test_restack_pr.py` runs the dry run against a throwaway repo with a fake `gh` (plan output, `refs/heads` untouched, head-moved refusal, conflict report). It never passes `-Apply`.

## Which restack tool

Pick by the shape of the branch and of the conflict, not by habit. Check first that no other session is live on the branch (`Invoke-DraftPrPass.ps1` shows `LIVE`).

| Case | Tool | Why |
| --- | --- | --- |
| Conflicts only in generated, SHA-pinned outputs (launcher, JADE site, `CHAIN` in `regen.py`) | `Resolve-RegenConflicts.ps1` | The right content is what the generators produce from the merged sources. Merging keeps history; nothing is rewritten. |
| Linear PR branch, behind or conflicting with its base; regen commits to drop; parent PR squash-merged; little disk | `Restack-Pr.ps1` (in-memory rebase) | No checkout. `-Drop` removes regen commits (rerun the generator after), `-Upstream` cuts the squash-merged parent. The dry run tells you whether it is clean before anything is pushed. Required linear history on the base also favours a rebase. |
| Stack built from merge commits, or a branch other people have pulled | Merge the base (or the parent PR) into each branch, bottom-up, by hand | A rebase would flatten the stack and rewrite shared history. Each push is a fast-forward with a lease. Resolve hunk by hunk ([PR_CONFLICT_RUNBOOK.md](PR_CONFLICT_RUNBOOK.md), section 2). |
| A whole ABACUS stack to rebuild in one go | ABACUS `tools/stack/` (`Rebase-Stack.ps1`, `Fix-AllStacks.ps1`, `Stack-Helper.ps1`; see its `README.md`) | Rebuilds the stack with an auto-resolve rule (keep both sides for prose, newer side otherwise). Never trust the newer-side rule on code or workflow files: `-Push` refuses auto-resolved files unless you pass `-AcceptAuto`, so read them first. |
| GitHub-native stack (`gh stack`) | `gh stack sync` | See [PR_CONFLICT_RUNBOOK.md](PR_CONFLICT_RUNBOOK.md), section 3. |

When `Restack-Pr.ps1` reports `CONFLICT` in a source file, fall back to the merge row. When the conflicted files are all generated, use `Resolve-RegenConflicts.ps1` instead.

# Branch hygiene across repos

`Invoke-BranchHygiene.ps1` removes merged branches from every non-archived repo of an owner (default `GBOGEB`) and from the matching local clones. It deletes only what can be restored. It is a dry run unless you pass `-Execute`.

```powershell
# Dry run: every repo, GitHub and local clones. Read the table and the receipts first.
pwsh -NoProfile -File tools\workstation\Invoke-BranchHygiene.ps1

# Delete
pwsh -NoProfile -File tools\workstation\Invoke-BranchHygiene.ps1 -Execute

# One repo, or one side only
pwsh -NoProfile -File tools\workstation\Invoke-BranchHygiene.ps1 -Repo GBOGEB/GEMINI -Scope Remote -Execute
pwsh -NoProfile -File tools\workstation\Invoke-BranchHygiene.ps1 -Scope Local -LocalRoots C:\repos,C:\DEV\REPOS -Execute
```

**GitHub branches.** The script lists each repo's branches and hands the list to `scripts/branch_hygiene_delete.py`, the one owner of the delete decision (see [governance/branch_hygiene](../../governance/branch_hygiene/README.md)). It reads that script from `origin/master` of the PAH checkout that holds this file and records its blob OID. A branch is deleted only if:

- its head is unchanged;
- it is not the default branch and not protected;
- no open PR uses it;
- it is fully merged into the default branch, or it is a merged PR's exact head (still reachable as `refs/pull/<n>/head`).

**Local branches.** In each clone directly under `-LocalRoots` whose `origin` is a repo in scope, the script runs `git fetch --prune` first. A branch is then deleted only if its tip is an ancestor of `origin/<default>`, or it equals a merged PR's head SHA. The delete is `git update-ref -d <ref> <sha>`, so a branch that moved after the check is kept.

**Never touched:**

- the default branch;
- a branch checked out in any worktree;
- a branch whose newest commit is younger than `-MinAgeDays` (default 2);
- anything matching `-Exclude` (`release/*`, `releases/*`, `gh-pages`, `develop`, `staging`, `production`);
- forks, unless `-IncludeForks` is passed.

**Receipts.** Each run writes to `%LOCALAPPDATA%\branch-hygiene\<timestamp>\`:

- per repo, `*.remote.json` and `*.local.json`, with a restore command for every deleted branch;
- `SUMMARY.csv`.

To restore a branch, run `git push origin <sha>:refs/heads/<branch>` for a GitHub branch, or `git -C <clone> branch <branch> <sha>` for a local one.

`gh` uses the keyring login. The script clears `GITHUB_TOKEN`/`GH_TOKEN` for its own run, passes the keyring token only to the Python child, and puts the caller's values back at the end. A failed `gh` call is retried 3 times and then stops the run, so it never works from a partial list. Worktree folders are not removed here; that is `Invoke-WorkspaceAudit.ps1 -Apply`.

# PC dashboard launcher

`dashboards/` builds one local start page that links every HTML page in every clone on the workstation,
plus the top dashboards, GitHub Pages sites and claude.ai artifacts. It is rebuilt daily by a scheduled task.
Install it with `pwsh -NoProfile -File tools\workstation\dashboards\Install-Dashboards.ps1`; see
[dashboards/README.md](dashboards/README.md).

## Mermaid render check (`build_mermaid_check.py`)

It renders every Mermaid diagram in the given Markdown or `.mmd` files and folders with one pinned Mermaid version, in your browser. For each diagram it reports "rendered" or the parse error, and a Gantt's axis labels. It also flags a Gantt `axisFormat` with `%W`, which is not the ISO week; use `%V` (see `mission-control/jade_temple/devops/WDDD_WEEK_CODES.md`). It needs only the standard library.

```powershell
Set-Location "<repo root>"
python tools\workstation\build_mermaid_check.py docs mission-control\some\README.md --serve
```

- **`--serve`:** binds `127.0.0.1` exclusively, from port 8796 or the next free one. Python's default server on Windows can share a busy port silently. Ctrl+C stops it; nothing runs in the background.
- **`--strict`:** exits with 1 on a lint warning.
- **`--mermaid X.Y.Z`:** pins a different Mermaid version.
- **The page:** it has a **Dark background** button for diagrams themed for dark pages. It is written to `%TEMP%\mermaid_check\` unless you pass `-o`.

### Native browser evidence

`--headless <evidence folder>` runs this same generated page in Playwright Chromium,
saves one SVG and PNG per successful diagram, a full-page PNG and `receipt.json`, and
exits nonzero for parser errors, zero diagrams, lint warnings, missing SVGs, zero
geometry, a cluster title overlapping a node, browser errors, a missing browser,
or an unqualified Mermaid bundle.
The renderer is Mermaid **11.4.1**, with SHA256 checked against the qualified bundle
digest. Browser requests other than that locally supplied bundle are blocked.
Interactive `--mermaid X.Y.Z` remains available; headless mode requires adding an
explicit distribution digest before using another version.

```powershell
python -m pip install -r mission-control/issue_rank/browser-qa-requirements.txt
python -m playwright install chromium
python tools/workstation/build_mermaid_check.py path/to/diagram.mmd --headless out/render --source-root .
```

`--source-root` verifies that the actual input bytes equal the named Git checkout,
and that the in-memory diagram payloads match extraction from those committed
bytes (or the owner's explicitly declared ISO-week comparison expansion).
The receipt records that input SHA separately from the renderer's own HEAD and
module hash, and states whether the renderer file matches its commit. `--bundle`
accepts a previously downloaded distribution with the same required hash.
`--chromium-executable` is an explicit, recorded local override; native CI uses
the browser supplied by the existing pinned Playwright dependency.

The narrowly triggered `workstation-mermaid-qa.yml` runs the method-owner tests,
actual Gantt/flowchart ID-collision and wrapped-cluster-title regressions, invalid
syntax and empty-input negative cases. The P0005 consumer workflow on PR #1179
checks out an immutable qualified method commit and delegates its three current
diagrams to this owner. Each consumer receipt identifies the method and input
source roles separately. Changing either requires evidence for the changed SHA.

Renderer execution proves parse/render/geometry behavior. The receipt leaves
semantic review unassessed, merge admission HOLD and closure credit zero. The
existing P0006 source-DAG Kahn tests remain a separate proof; this method does not
replace them or transfer their result to a different source.

## Extracting pasted handovers (`extract_pasted_content.py`)

A handover pasted into a Claude Code chat lives only in that session's transcript. Before a session is deleted, run this to save every `<pasted_content>` block byte-exact, with `SHA256SUMS` and a report of identical blocks:

```powershell
python tools\workstation\extract_pasted_content.py "$env:USERPROFILE\.claude\projects\<project>\<cliSessionId>.jsonl" "<out folder>"
```

## Fixing one PR in place (`Invoke-PrFixInSitu.ps1`)

The write side of `Invoke-DraftPrPass.ps1`, for one PR: diagnose (push rules, conflicts, red checks,
threads, live session), `-Prepare` a worktree on the PR head, `-Sync` the base in, `-Test` at HEAD,
`-Publish` to the same branch without force, `-ResolveThread` with proof. Commands and stage rules are in
[PR_CONFLICT_RUNBOOK.md](PR_CONFLICT_RUNBOOK.md) sections 6 and 7. Offline self-test:
`pwsh -NoProfile -File tools/workstation/Invoke-PrFixInSitu.ps1 -SelfTest`.

## Tool catalog (`build_tool_catalog.py`)

`TOOLS_CATALOG.json` lists every operational tool: goal, when to use it and when not, what it writes, how
to run it, artefacts, docs, CI and the PRs/issues that change it. `build_tool_catalog.py` renders one page
and adds the code facts from git at one commit (blob OID, last commit, GitHub link at that commit, the
source) and, with `--online`, every open PR touching each tool with its checkout and in-situ fix command.

```powershell
Set-Location "<pipeline-automation-hub checkout>"
python tools/workstation/build_tool_catalog.py --online      # writes ~/DASHBOARDS/tools_catalog.html
python -m unittest tools/workstation/test_build_tool_catalog.py -v
```

The PC dashboard launcher links it as "Workstation tool catalog". Add a tool by adding an entry to the
JSON; a tool that is not on the default branch yet must name its PR in `prs`.

