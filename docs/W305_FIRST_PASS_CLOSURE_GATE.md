# W305 First-Pass Closure Gate

The historical R3 baseline remains immutable at **25% first-pass closure**. W305 creates a prospective controlled cohort rather than rewriting history.

## Merge-last transaction

```
Prepare
-> canonical self-test PASS
-> mutation/fault proof PASS
-> exact-head CI proof PASS
-> Codex review COMPLETE on exact head
-> zero Codex COMMENTED review bound to exact head
-> FPC Gate PASS
-> merge
```

When the gate is red, its workflow attempts to **disable GitHub auto-merge** on the PR. This provides an enforcement path even when repository administration is unavailable. An owner-side branch rule making `First-Pass Closure Gate / first-pass-closure` required is still recommended for defense in depth.

The gate also re-runs on `pull_request_review` events, so a later Codex finding on the same SHA invalidates a previously green gate.

## PR-body receipt

The receipt binds successful exact-head workflow runs without changing Git content:

```html
<!-- FPC_RECEIPT_V1
{
  "schema": "first_pass_closure/v1",
  "head_sha": "<40-char PR head>",
  "required_runs": [
    {
      "repo": "GBOGEB/pipeline-automation-hub",
      "run_id": 123456789
    }
  ]
}
-->
```

Proof purposes are **not trusted from PR text**. They are derived from the controlled policy's workflow-identity allowlist using repository + workflow name + workflow path.

Every run must be `completed/success` and bind the exact PR head. The allowlisted run set must cover:
- `canonical_self_test`
- `mutation_test`
- `exact_head_ci`

## Consumer PR bootstrap

When a governed consumer PR is the first transaction to add its own proof workflow, the First-Pass Closure Gate still requires the existing allowlisted `First-Pass Closure Proof` on that same exact head. A consumer may therefore include this documentation path in its bounded change set to trigger the already-governed proof workflow. This does **not** weaken the proof identity allowlist and does not make the consumer workflow a substitute for the canonical proof.

After the allowlisted proof succeeds, bind that run in the PR-body receipt, wait for the exact-head Codex review to complete with zero material findings, then let the gate re-evaluate. Merge remains the last event.

### Dynamic dashboard safety

For HTML dashboards that render repository-controlled JSON, values must be inserted as DOM text (`textContent` / `createTextNode`) rather than interpolated into `innerHTML`. A CodeQL DOM-text-reinterpretation finding is a material pre-merge defect: repair it on a new exact head, rerun the allowlisted proof, obtain a clean exact-head review, and re-evaluate the First-Pass Closure Gate before merge.

## Review-clean test

The gate requires:
1. a Codex summary comment authored by `chatgpt-codex-connector`;
2. summary state `Completed`;
3. the exact current head prefix in that summary;
4. no Codex `COMMENTED` review bound to that exact head.

All comment and review pages are traversed; old-head findings do not block a repaired and re-reviewed head.

## Prospective KPI cohort

Next 8 governed primary PRs:
- minimum: **7/8 = 87.5% first-pass clean**
- stretch: **8/8 = 100%**
- post-merge P1/P2 findings: **0**
- repair PRs: **<=1**

Historical 25%, 210 s mean merge lead, and 169 s median remain immutable baselines.

This is process-quality control only. It grants no engineering, R3, runtime-GOLD, GT, procurement, acceptance, or formal credit.


## R5 self-protection hardening

The gate now treats its proof-workflow implementation as part of proof identity. A run is not trusted solely because repository, workflow name and workflow path match the allowlist: the allowlisted workflow content at the candidate head must be byte-identical to the same workflow path at the PR base SHA. A PR therefore cannot rewrite the allowlisted proof workflow and use that rewritten workflow as its own proof.

The workflow also resolves the PR number before fallible checkout/test/evaluation work. The auto-merge hold runs under `always()` whenever the gate is not proven green, including skipped/not-run evaluator states. If the evaluator never emits a receipt, the workflow synthesizes a machine-readable `FAIL_FIRST_PASS_CLOSURE_GATE` receipt before artifact upload.

Policy missing/invalid JSON and unexpected admission exceptions are normalized into deterministic fail receipts rather than escaping the evidence path.

These controls are process-quality protections only. Repository-owner required-status/ruleset enforcement remains the preferred independent defense-in-depth boundary.


## R6 trusted-base controller

R5 demonstrated that byte-binding only the proof workflow is insufficient when the candidate checkout can also replace the evaluator and its tests. R6 moves the promotion decision to a **trusted PR-base controller**.

For ordinary governed PRs:

1. a base-side event (see "Trigger events") resolves the live PR number, head SHA and base SHA without executing candidate content.
2. the gate checks out the exact PR **base SHA** into a separate trusted controller directory;
3. unit tests, policy and `first_pass_closure_gate.py` execute only from that base revision;
4. the candidate exact-head proof run is treated as evidence data;
5. any candidate change to a protected FPC controller path returns `CONTROL_PLANE_CHANGE_REQUIRES_BOOTSTRAP`;
6. the final workflow parses the emitted JSON and requires schema v3, `PASS_FIRST_PASS_CLOSURE_GATE`, `merge_allowed=true`, exact head/base binding, zero exact-head Codex findings and zero authority transfer.

A synthesized FAIL receipt can therefore never satisfy the final job merely because an evaluator process exited zero.

### Controller-maintenance bootstrap

The controller cannot safely certify a PR that changes the controller itself. Such a PR is a bootstrap transaction and is deliberately rejected by the ordinary gate. It requires an independent exact-head code review with zero material findings and must be followed after merge by a distinct non-controller canary PR. The canary must obtain a full trusted-base FPC PASS before W305 #314 can close or the QPS consumer can activate.

The candidate proof workflow now runs on every PR to `master`; it proves candidate behavior but never supplies promotion authority by itself.


## R7 rename and head-status hardening

R6 established trusted-base admission, but its first independent review exposed a protected-path rename escape: GitHub represents a rename with both `filename` and `previous_filename`. Admission must therefore test **both** names against the protected controller set. Moving a protected controller to an unprotected destination is still a controller mutation and requires the bootstrap path.

The trusted controller also publishes the FPC outcome directly on the resolved **PR head SHA** using status context `First-Pass Closure Gate / first-pass-closure`. This is required because the base-side workflow/check-suite identity belongs to a trusted base-side event and is not, by itself, a branch-protection proof on the candidate head.

Head-status lifecycle:

```
PR resolved
-> head status PENDING
-> trusted base checkout/tests/evaluator
-> bound PASS receipt validation
-> receipt artifact upload
-> head status SUCCESS only if all required stages succeeded
-> otherwise head status FAILURE / no success
-> final complete-predicate auto-merge hold
-> fail-closed job
```

Runs are serialized per PR with cancellation of an older in-progress run. This prevents a stale review/edit run from publishing SUCCESS after a newer run has already observed a new finding. The final auto-merge hold is evaluated **after** receipt artifact and head-status publication, so artifact/status failure cannot escape merely because receipt validation itself passed.

Controller-maintenance PRs remain deliberately non-self-certifying. R7 itself must be merged only as an explicit reviewed bootstrap with zero material P1/P2 findings, followed by a distinct non-controller canary. That canary must carry an exact-head proof receipt, clean exact-head review, trusted-base FPC PASS, and the head-bound status success **before** merge.

No R7 bootstrap or canary changes QPS engineering, release, acceptance, runtime-GOLD, or formal credit.


## R8 trigger-head invalidation and owner-admin boundary

The R7 canary exposed two separate classes of risk.

First, a re-evaluation event can arrive for an unchanged PR head and then fail during live PR lookup. If the workflow only learns the head SHA from that fallible lookup, a previously published SUCCESS can remain current even though the new evaluation did not complete. R8 therefore captures the event's PR number and **trigger head SHA before any fallible GitHub API lookup**, immediately publishes PENDING on that trigger head, and only then resolves the live PR. A trigger/live-head mismatch is fail-closed. Manual dispatch requires the caller to supply the expected head SHA for the same reason.

Second, repository workflow code cannot by itself prevent a repository owner from manually merging a PR when the branch is not protected by a required status/ruleset. The workflow can publish red, disable auto-merge and preserve evidence, but it cannot make an owner-side manual merge impossible without repository administration.

The hard-barrier contract is therefore split explicitly:

```
R8 repository code
  -> trusted-base evaluation
  -> trigger-head stale-success invalidation
  -> exact-head PASS/FAIL status
  -> auto-merge hold
  -> clean post-bootstrap canary
  -> OWNER/ADMIN REQUIRED-STATUS OR RULESET
  -> manual-bypass-resistant merge barrier
```

The required owner/admin control should require `First-Pass Closure Gate / first-pass-closure` on the PR head and, where GitHub configuration permits, bind the required check/status to the trusted publisher application or an equivalent non-candidate identity. Until that administrative control is installed, the FPC controller is a fail-closed **process controller**, not an unbypassable repository merge lock.

This distinction is non-compensating: a green controller run does not prove the admin barrier exists, and installing a branch rule does not replace exact-head proof/review evidence.


## R9 closing-keyword auto-close guard (2026-11-11)

A merged PR closes every issue its body links with a GitHub closing keyword (`close[sd]`, `fix(e[sd])`,
`resolve[sd]`, any case, optional colon, then `#N`, `owner/repo#N` or an issue URL). GitHub does not read
the sentence: "does not close #308" and "Close #86 only after ..." both close the issue. GBOGEB closes
issues by hand after integrated replay, so an automatic close is a false-complete (DOCX_RTM_Automation
PR 110 closed issue 86 at 3/7 criteria on 2026-11-10).

The trusted controller now fails closed with `PR_BODY_AUTO_CLOSES_ISSUES: <owner/repo#N,...>` when either
source links an issue that the body does not opt in with `AUTO_CLOSE_INTENDED: #N`:

1. `closing_keyword_refs`, a body parser that binds each keyword to the one reference right after it
   ("Closes #1, #2" links #1 only, as on GitHub);
2. GitHub's own `closingIssuesReferences`, which also includes issues linked in the Development sidebar.
   A missing or truncated list fails closed (`CLOSING_ISSUES_REFERENCES_UNAVAILABLE` / `_TRUNCATED`).

The parser is deliberately a superset of GitHub's. It also counts keywords inside task-list items, code
and emphasis. Live cross-check on 2026-11-11: DOCX_RTM_Automation PR 110 (parser and GitHub both
`#86`) and hub PR 1181 (both empty) agree, as do 24 other recent hub PRs. One divergence is known:
in hub PR 1185, GitHub did not link "- [ ] ... then close #1182." inside an unticked task-list item;
the parser does. Over-blocking costs one rewording; under-blocking costs a false-complete.

Before merging any PR (in any repo, gate or not):

```bash
python scripts/fpc_receipt.py --check-closing --repo <owner/name> --pr <N>
```

It prints both views side by side (`parser_only`, `github_only`) and exits 1 when something would
auto-close without an opt-in. `--write`/dry-run receipt generation also notes such links on stderr.

## Filling the receipt

The gate fails on every PR without a receipt, so a red gate that "always fails" must not become background noise. Fill the receipt with `scripts/fpc_receipt.py` instead of copying run ids by hand:

```bash
# 1. push your final head and wait for "First-Pass Closure Proof" to succeed on it
# 2. preview the receipt (default --dry-run; nothing is written)
python scripts/fpc_receipt.py --pr <N>
# 3. replace the template placeholder (or append a section) in the PR body
python scripts/fpc_receipt.py --pr <N> --write
```

The helper uses your existing `gh auth` login, reads the live PR head/base SHA, lists completed/success workflow runs on that exact head, and keeps only runs the gate itself would trust: it imports `allowed_purposes` from `scripts/first_pass_closure_gate.py`, so allowlist identity and candidate-vs-base workflow-content equality are decided by the same code. The newest trusted run per uncovered purpose is bound.

- Exit `0`: all of `canonical_self_test`, `mutation_test`, `exact_head_ci` are covered; the block is validated with the gate's own `parse_receipt` before it is printed or written.
- Exit `1`: coverage is incomplete; the missing purposes are listed on stderr and the PR body is not modified.
- Exit `2`: `gh`/API or policy error.

`--write` is idempotent (re-running on an unchanged head leaves the body untouched) and editing the body re-triggers the gate. Every new push changes the head SHA and makes the receipt stale (`STALE_HEAD`), so re-run the helper after each push. A receipt is necessary but not sufficient: the exact-head Codex review and the protected-path bootstrap rule still apply, and the helper notes on stderr when a PR touches protected controller paths.

## Codex-unavailable waiver

When Codex cannot review a head because its usage limit is reached, the gate fails with `CODEX_REVIEW_NOT_COMPLETED_ON_EXACT_HEAD` although there is no finding to fix. The policy block `codex_unavailable_waiver` lets the owner waive **only the Codex completion requirement** for such a head. It is the in-gate tier of the review-failover design; the ruleset tier (an admin bypass on a soft ruleset) is described in `governance/branch_protection/SOFT_GATE_PROPOSAL.md`.

All conditions are machine-checked by `codex_unavailable_waiver()` in `scripts/first_pass_closure_gate.py`:

1. Codex's own summary comment reports the **code review as `failed` on the exact head**, and a later Codex comment contains the usage-limit phrase. A running or completed review, or a failure for an older head, never qualifies.
2. The label `fpc:codex-unavailable` was applied by a login in `labeler_logins`, **after the head commit's committer date**. A push, rebase or amend gives the head a newer date, so the owner must re-apply the label for that head. Removing the label withdraws the waiver.
3. No changed path matches `forbidden_path_patterns` (workflows, actions, dependabot, CODEOWNERS, SECURITY.md, the quality policy, the gate script). Those always need a real review.
4. No open Codex inline finding of **any** priority on the exact head. A resolved thread does not block.

Unchanged by the waiver: the three exact-head proof runs, the control-plane bootstrap rule, and zero open P0/P1 findings. The pass receipt carries `codex_review_waiver` (who, when, which comments) and `clean_first_pass: false`, so a waived PR never counts toward the prospective cohort in the policy's `prospective_cohort` block.

Owner steps: create the label once (`gh label create fpc:codex-unavailable --color FBCA04 --description "Owner waiver: Codex usage limit reached on this head"`), then add it to a PR whose gate failed with that reason. The gate re-runs on `labeled`.

Control-plane change: this section and the policy block are protected control paths. They merge only as an explicit bootstrap (see "Controller-maintenance bootstrap"), followed by a distinct non-controller canary PR that passes with the waiver.


## R10 trigger events (2026-12-24)

Since 2026-12-02 GitHub blocks `pull_request_target` by default in public repositories, so every such gate run ended in `startup_failure`. The gate no longer uses that event, and the repository keeps GitHub's default protection.

| PR change | Event that re-evaluates the gate |
|---|---|
| New head (opened, pushed, reopened) | `workflow_run` after First-Pass Closure Proof |
| Body receipt, label or ready-for-review | `workflow_run` after First-Pass Closure Recheck (no permissions, no checkout) |
| Codex review with findings | `pull_request_review` |
| Codex review without findings | `issue_comment`, only when its author is `chatgpt-codex-connector[bot]` |
| Manual | `workflow_dispatch` with the expected head SHA |

A new head has no status until the gate runs on it, so it stays blocked by the required context. `issue_comment` carries no head SHA: it is the only trigger that looks the head up before invalidating. If that lookup fails, the job is red and writes no status.

The recheck workflow is a protected control path: an ordinary PR that changes it is rejected. For a fork PR GitHub sends no PR number, so the recheck finds the open PR by its exact head. If that fails, the head gets a failure status. A fork's proof run still does not start the gate; use manual dispatch. Events the gate ignores run in their own concurrency group, so they cannot cancel an evaluation. A fork recheck cannot share its PR's group either, so a run publishes its result only while its own pending mark is still the latest status on the head. A run that fails before it can mark the head always publishes the failure.

`first-pass-closure-proof.yml` is unchanged on purpose. Its bytes are part of proof identity, so changing it would invalidate the proof of every open PR.
