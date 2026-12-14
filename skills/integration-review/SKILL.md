---
name: integration-review
description: Use when feature work is complete and before any merge or PR - RIGID gate; dispatches a fresh-context adversarial reviewer focused on integration seams, the place past bugs actually lived.
---

# Integration Review — RIGID GATE

**No merge, no PR, no "ready" without this review.** This is one of the two rigid gates. Past-session evidence: nearly every real shipped-quality bug was caught here or belonged here — inert config knobs, migration/model parity gaps, deployment config that only worked by accident, contract drift between components.

## The reviewer

Dispatch **one `fablepowers:reviewer`** (frontier tier, fresh context — never yourself, except for an escalation review (see The ladder), never an agent that implemented anything in this feature). It inherits nothing from your session.

First build the review package. `<base-branch>` is the branch this work merges into — for a stacked branch that's the parent feature branch, not `main`:

```bash
bash "<this skill's base dir>/review-package" <plan-file> <base-branch>
```

Call it, and `suite-check` below, as written: literal paths, one script call per command, no shell variables and no `$?` (`fablepowers:subagent-execution`, Workspace and ledger: Calling the bundled scripts).

The first argument only names the workspace. Work with no plan file passes its spec file instead; work with neither (small or single-task work) passes `@<branch-name>`, which keys the workspace on the branch name with each `/` made a `-` (`@feat/x` → `.fablepowers/feat-x/`, so `@feat/x` and `@feat-x` share a workspace). `@` is only for keys with no file: an `@` name ending in `.md` that names an existing file exits 2 (pass the plain path), and a name starting with `.` (`@.git`) exits 2.

It diffs from `git merge-base <base-branch> HEAD`, not the bare base branch, so base-side commits made after the branch point don't show up as phantom deletions. It writes `<workspace>/review-<mb7>..<head7>.diff` (commit list, `--stat`, `-U10` diff) and prints `wrote <path>: <N> commit(s)`. Exit 2 means a bad argument, an unknown ref, a missing plan file, a key whose name would be empty, `.`, `..` or start with `.`, or an `@` key naming an existing `.md` file; exit 3 means the range is empty or the refs share no history — check the base before dispatching. Nothing is created on a non-zero exit.

Give the reviewer:

- The spec and plan file paths
- The review-package path, plus the repo path
- How to run tests and how to run the app/feature
- The report path: `<workspace>/reports/review-integration.md` (re-reviews: `reports/review-rereview-<k>.md`; in review cycle `c` ≥ 2, `reports/review-integration-c<c>.md` and `reports/review-rereview-c<c>-<k>.md`) — these names exactly; a harness may refuse subagent writes to generic names such as `report.md` (see the harness reference)
- In slow mode, the run record of the suite run before this round (below): its log path, `.done` path and tree hash, with the instruction to cite it. In fast mode, and in work with no `mode` line, the dispatch names no record, and the reviewer runs the full suite itself.
- The mandate below

### The suite run before each round (slow mode)

The mode is the one on the ledger's `mode` line (`fablepowers:subagent-execution`, which also states the threshold). In fast mode nothing in this section applies: the reviewer reruns the full suite, as the mandate says. In slow mode, before dispatching any review round (the integration review, a re-review, the first review of a later cycle), ask `find` for the tree under review, from the plan worktree (the helper is `../subagent-execution/suite-check` from this skill's directory):

```bash
bash "<subagent-execution base dir>/suite-check" find "<workspace>" --command-file "<workspace>/suite-command"
```

It prints `hit <run name>` and then the record's lines, or `miss`: read that word, not the exit status. Call it as written, like `review-package` above.

- **Hit:** no run. Append `check review-<round> | <head7> | PASS | tree <tree12> <seconds>s cited <run name>` (`<round>` as below); the record `find` prints (run name, log path, `.done` path, tree hash, seconds) is the one the dispatch names.
- **Miss** (for example after an integration fix's commit): run a check with id `review-<round>` first, through `suite-check` as `fablepowers:subagent-execution` says (Checks, baseline and mode: Running a check). `<round>` is the report name of the round it precedes, without `review-`: `integration`, `rereview-1`, `integration-c2`. Append `check review-<round> | <head7> | PASS|FAIL | tree <tree12> <seconds>s`. A PASS record is the one the dispatch names.
- **A FAIL goes to a check fix before any review.** Dispatch a `fablepowers:implementer` in the plan worktree like any other check fix (`fablepowers:subagent-execution`): it is given the run's log path and the failing tests from the log as its test obligations, runs them plus the slow-mode ladder, and writes to `reports/check-review-<round>-fix<k>.md` (`k` from 1 for each round). When it returns, append `check review-<round>-fix<k> | <sha7> | <status> | reports/check-review-<round>-fix<k>.md`, rerun the check under a new run name, and append the new `check review-<round>` line. A check fix is not an integration fix: it takes no `fix integration-<k>` number and does not count toward the cycle's two re-reviews. The round that follows covers its commit, because its review package runs to the head: for a re-review, pass the check fix's commit as the package's third argument in place of the fix commit, and count it with the cycle's fix commits in the `git log` check before it (After the review). In What is owed next and in Later changes a check fix's commit is one of the cycle's fixes, so it never opens a new review cycle.

A resumed session whose last `check review-<round>` line is FAIL owes that check fix, or its rerun, before the round.

When the reviewer returns, append its round to the ledger `<workspace>/progress.md` before acting on it: `review integration | <head7> | <verdict> | reports/review-integration.md`, or `review rereview-<k> | …` for a re-review; in cycle `c` ≥ 2, `review integration-c<c> | …` and `review rereview-c<c>-<k> | …` with the report names above. `<head7>` is the last commit the package covered — for a re-review, the fix commit. A resumed session reads these lines to know which round ran last, how much of the current cycle's cap is used, and which commits are reviewed.

**What the dispatch never carries:** a pre-rated severity ("probably minor"), an instruction to ignore, skip or not flag something, or the implementer's rationale for a choice ("kept simple on purpose"). Each one tilts the review toward what you already believe, and the reviewer is there because you can't see past that. If the plan itself mandates a defect, the reviewer still reports it, flagged plan-mandated — you take it to the user.

The reviewer writes its full report to the path you named and returns a short form: `Verdict`, one line per must-fix (`file:line — headline`), `Declined to judge: <count>`, `Report: <path>`. Read the full report before deciding anything the short form leaves open, and pass its path — not a pasted copy — to a fixer.

## The mandate (include in the dispatch prompt)

You are an adversarial reviewer. Your job is to find what's wrong, not to appreciate what's right. Assume the per-task work is locally correct — hunt where local correctness doesn't compose:

1. **Run everything.** Full test suite — or, when this dispatch names a run record, cite it (below). Then exercise the feature itself — run the app, hit the endpoint, invoke the CLI. Do not review purely by reading.
   **A cited suite run.** When the dispatch names a run record (its log path, `.done` path and tree hash), do not rerun the full suite. Confirm that `git rev-parse HEAD^{tree}` prints that tree hash and that `git status --porcelain` prints nothing; read the exit status from the `.done` and the count from the log; and state in your report that the suite result is cited, with the tree hash. On a mismatch (another tree, a dirty working tree, a `.done` that does not read `exit 0`) run the full suite yourself and report the mismatch as a finding. In slow mode "run everything" reads "cite the recorded suite run for this tree; run everything else". A dispatch that names no record means run the full suite yourself.
2. **Knob check:** for every config parameter/flag this feature adds, verify changing it changes behavior. Prove one with a differential run.
3. **Parity checks:** migrations vs. models (test harnesses using `create_all` mask migration gaps — check the migration itself), schema vs. API contract, docs vs. behavior, deployment config (Dockerfiles, compose, env vars) vs. what the code actually reads.
4. **Contract trace:** pick the feature's main data flow and trace it end-to-end across component boundaries; verify each producer's output shape is what the consumer reads.
5. **Spec behaviors:** every success criterion in the spec — observed working, not inferred from code.
6. **Report:** findings ranked by severity, each with file:line and a concrete failure scenario. State explicitly what you executed vs. only read. If you found nothing, say what you tried that failed to break it — "no findings" without evidence of attack is a failed review. End with **Declined to judge**: what you saw but chose not to rule on, and why.

The review package is a map of the change, not evidence: read it first, then still run everything above.

## The ladder

A **review cycle** is one integration review plus the fix rounds and reviews that chase its findings; cycle 1 is the first integration review, and each later cycle (see Later changes) has its own ladder.

1. **Reviewer rounds.** The integration review and at most **two** scoped re-reviews, each by a fresh `fablepowers:reviewer`.
2. **Escalation.** Any fix made in a cycle after its second re-review — for its must-fix, or for should-fix items you chose to fix when it had none — gets an **escalation review** by you (below), not by a reviewer, but only while that fix is the last commit on the branch: if any other commit follows it, open the new cycle instead (Later changes), which reviews the fix too. A second re-review that needs no fix ends the cycle there.
3. **User.** When the latest escalation review found a must-fix and so did another of the cycle's, stop and ask the user — keep going, accept what remains, or rethink the approach — before any further fix, with no further escalation review, and whatever commits follow. Only `keep going` and `accept` answer it. Log the answer as `user ladder-<n> | <head7> | keep going | —` (or `accept`; `<head7>` is HEAD when you log it; `n` from 1 in the cycle; `user ladder-c<c>-<n>` in cycle `c` ≥ 2); it moves no reviewed head, so a resumed session does not ask again. Keep going: fix, then escalation review, and ask again after each one that finds a must-fix. Accept: the cycle ends, and the final report says what was accepted; then `fablepowers:verify-done`. After accept, every commit past the reviewed head, a fix made before the answer included, is new work for a new cycle (Later changes). Rethink, or any other direction: log `user ladder-<n> | <head7> | rethink | —` as a record and do what the user then directs, but the question stays open. A resumed session asks it again, and so does any point where the next step would be a fix, a review, `fablepowers:verify-done` or a merge.

The current cycle is the one opened by the last ledger line whose kind starts `review integration`; its re-reviews used are the `review rereview-` lines after that line (more than two reads as past the second). Escalation and `user ladder-` lines open no cycle and are not re-reviews. A cycle ends when a review of any kind in it (a carry is none) returns no must-fix and no fix follows, or when the user accepts at step 3; a ladder question left open is still owed after it ends. The ladder limits rounds on one cycle's fixes; it never exempts new work from this gate.

**What is owed next**, read from the ledger and `git log` (on resume, or whenever you're unsure); the first match wins, and `fablepowers:subagent-execution` gives the same order. A `review carried` line only moves the reviewed head; it reviews nothing, so "review" below never means it, and a must-fix, fix or question pending before a carry is still pending after it.

1. A `review escalation-` line with a must-fix, after another of its cycle's with one, and no `keep going` or `accept` line after it, in this cycle or an earlier one → ask the user (step 3) and nothing else, whatever follows. A `rethink` line answers nothing.
2. The cycle's latest review has a must-fix, and no `fix` line and no `accept` answer follows it → the fix, by an implementer (After the review). After `keep going` this is the row. New work does not cancel an unfixed must-fix: the fix comes first, and is then inside the next range reviewed.
3. Commits past the reviewed head that are not the cycle's fixes (a pre-review check fix's commit is one of the cycle's fixes; after `accept`, every commit is new work) → a new cycle (Later changes, including a reviewed head that is no longer an ancestor of HEAD). It replaces a pending escalation review: the fix is reviewed with the new work. It does not replace a pending re-review within the cap: that runs first unless the commits interleave, as New work that arrives mid-cycle says.
4. An `accept` answer with no review line after it → the cycle has ended, `fablepowers:verify-done`. After `keep going`: row 2's fix, row 5's escalation review, then row 1 again after each one that finds a must-fix. A `keep going` or `accept` answer with a review line after it decides nothing.
5. A `fix` line with no review after it → its re-review, or past the second re-review your escalation review.
6. The cycle's latest review has no must-fix and no `fix` line follows it → the cycle has ended; `fablepowers:verify-done`.

In the second audit, scoped re-reviews found a must-fix about 40% of the time, frequently a regression introduced by the fix commit itself — hence the test obligation on every fix round below.

## Escalation review

The one review you do yourself, whatever model the session runs; nothing is dispatched for it. It is owed only when the fix is the last commit on the branch; with any commit after it, there is no escalation review, before or after the new cycle. First read every review and fix report of the cycle.

- **Scope:** the fix range `<reviewed head>..<fix commit>` and its blast radius, plus the area the cycle's earlier rounds kept flagging.
- **Execute,** as the mandate says: the full suite, the feature itself, and the failure scenarios from the earlier reports and your own. Reading the diff alone does not count.
- **The full suite, by the reuse rule,** in work whose workspace has a `baseline` record, in either mode: ask `find` as above (`fablepowers:subagent-execution`, Checks, baseline and mode: Reuse) before running it. On a hit, do not rerun: read the log and the `.done` now, cite them in the report (run name, count from the log, tree hash), and append `check review-escalation-<k> | <head7> | PASS | tree <tree12> <seconds>s cited <run name>`. On a miss, run a check with id `review-escalation-<k>` (`review-escalation-c<c>-<k>` in cycle `c` ≥ 2) through `suite-check` as `fablepowers:subagent-execution` says (Checks, baseline and mode: Running a check) and append its `check` line. In slow mode a FAIL there goes to a check fix before the review, as above; in fast mode it is a must-fix finding of the review. Work with no such workspace runs the suite as today.
- **Report** to `<workspace>/reports/review-escalation-<k>.md` (cycle `c` ≥ 2: `reports/review-escalation-c<c>-<k>.md`; `k` counts the cycle's escalation reviews from 1) in the reviewer's format: verdict starting with the must-fix count, findings with file:line and failure scenario, what you executed, declined to judge. Then append `review escalation-<k> | <head7> | <verdict> | reports/review-escalation-<k>.md` (`review escalation-c<c>-<k> | …`), `<head7>` being the fix commit. Like any `review` line it sets the reviewed head. A report with no ledger line (a resume) is re-read and its line appended, not redone.
- **A must-fix** goes to a `fablepowers:implementer` as under After the review, briefed in your own words: what is wrong, why the earlier fixes missed it, its failure scenario as a test obligation. You don't implement it, not even a one-liner: you review this fix yourself. The fix continues the cycle's numbering (`fix integration-4` after `review escalation-1`) and is owed the next escalation review, unless step 3 of the ladder applies.
- **No must-fix:** the cycle ends; `fablepowers:verify-done`.

## After the review

- **Must-fix findings:** dispatch the fix to a `fablepowers:implementer` (yourself only for a one-liner, and say so; never past the cycle's second re-review, where you review the fix), passing the review report's path and the report path `<workspace>/reports/integration-fix<k>.md` (cycle `c` ≥ 2: `reports/integration-fix-c<c>-<k>.md`) — `k` is 1 for the fix after the cycle's integration review and `k+1` after its re-review `k`, and numbering continues past escalation reviews. When it returns, append `fix integration-<k> | <sha7> | <status> | reports/integration-fix<k>.md` to the ledger (cycle `c` ≥ 2: `fix integration-c<c>-<k> | … | reports/integration-fix-c<c>-<k>.md`); a one-liner you made yourself gets `fix integration-<k> | <sha7> | DONE | —` (`fix integration-c<c>-<k> | …` in cycle `c` ≥ 2; no report). For each must-fix finding, the dispatch lists the reviewer's failure scenario as a test obligation: a test that fails on the current code for that scenario and passes after the fix. The implementer reports that before/after evidence per finding. Should-fix items may share one obligation, or be exempted with a stated reason. In slow mode the dispatch also names the mode, the named tests of every task whose files the fix touches (each task's `**Existing tests:**` files plus the test files it added or changed), the quick suite when the plan has a usable one, otherwise the affected command when the plan names one, with `{base}` filled in as the reviewed head of the round, and states that the full suite is not to be run; the implementer follows the slow-mode ladder (`fablepowers:behavioral-testing`), and the pre-review check above runs the full suite before the re-review. Then re-dispatch a fresh `fablepowers:reviewer` scoped to the fixes + their blast radius — for at most two re-reviews; a fix after the second gets your escalation review instead (The ladder). A re-review gets its own package covering only the fix range: pass the previously reviewed head SHA as `<base-branch>` and the fix commit as the third argument (`review-package <key> <reviewed head sha> <fix sha>`), so commits made on top of the fix stay out of it and stay unreviewed (see Later changes). First, `git log --oneline <previously reviewed head>..<fix sha>` must list only this cycle's fix commits; anything else is the interleaved case under Later changes.
- **Should-fix findings** go into the first fix round by default, alongside the must-fix ones, under the rule above (they may share one obligation). The fix report gives a one-line reason for each should-fix item left out.
- **Judgment-call findings:** decide explicitly and say why; surface disagreements to the user rather than silently dropping them.
- **Declined to judge:** rule on each item the reviewer set aside — act on it, defer it, or take it to the user. None is dropped silently.
- Then proceed to `fablepowers:verify-done` and `fablepowers:finishing-a-development-branch`.

## Later changes

The **reviewed head** is the SHA on the latest `review` line of any kind in the ledger. A ledger with no `review` line (an older workspace, or small work with no ledger) has no reviewed head: the whole branch is unreviewed.

- **Every commit past the reviewed head is accounted for before any merge, PR or "ready".** It is either a fix round of the current cycle (a pre-review check fix's commit, `check review-<round>-fix<k>`, counts as one of the cycle's fixes, though it takes no `fix integration-<k>` number and no re-review of its own), owed what the ladder's order (What is owed next) says — its re-review, your escalation review, or first the user's answer — or it is reviewed by a new cycle. Anything else — work the user asked for after the loop, an extra task, a change made while finishing the branch — is new work and opens a new cycle.
- **A new cycle** is a fresh `fablepowers:reviewer` with the full mandate, over `<reviewed head>..HEAD`: build the package with `review-package <key> <reviewed head sha>`. Its number `c` is the count of `review integration*` lines already in the ledger, plus one; its names are those above (`review integration-c<c>`, `reports/review-integration-c<c>.md`), and it has its own ladder. A fix inside that range that would have been owed an escalation review is reviewed along with the new work and gets no escalation review, before or after this cycle; that is accepted, not avoided.
- **New work that arrives mid-cycle**, before a pending re-review (a pending escalation review is not run: the new cycle replaces it, above), is not folded into it: the re-review runs on the fix as usual, its package ending at the fix commit, and the new work opens the next cycle once the current one ends. If the commits interleave (the re-review range lists anything but this cycle's fixes), end the current cycle's loop early by opening the new cycle over the whole unreviewed range, and record that in Rulings I made. New work cancels neither an unfixed must-fix nor an unanswered ladder question: fix or ask first.
- **Reviewed head not an ancestor of HEAD** (a rebase, an amend, a reset). With `R` the reviewed head, `M = git merge-base R <base-branch>` and `NB = git merge-base HEAD <base-branch>`: if the workspace's package names chain from `M` to `R` (`review-<M7>..<a>.diff`, `review-<a>..<b>.diff`, …, `..<R7>.diff`), the verdict carries to the newest commit `X` in `NB..HEAD` for which `git diff-tree -r --ignore-submodules=none NB X | git hash-object --stdin` prints the id it prints for `M R`, unless that id is the empty-output id (`e69de29…`; SHA-256: `473a0f4…`): the branch changes the same files from the same content to the same content (`X` may be a merge commit). Compare one candidate per command, with literal SHAs, HEAD first. Log `review carried | <X sha7> | patch-identical | —`, which makes `X` the reviewed head, opens no cycle and reviews nothing (what was owed before it still is); commits after it are judged by the first rule. No such chain (a base rewritten or retargeted since the review, a carried `R`) or no such `X` (a changed or dropped commit, a conflict resolved differently, a base change to any file the branch touches), or `R` missing from the object store, means the old scope can't be trusted: open a new cycle over the whole branch from the merge-base (`review-package <key> <base-branch>`).
- **No size exemption.** Don't judge new work too small to review: a docs-only follow-up still gets its cycle (the reviewer finishes quickly). The only exemption is the identical rebase above.

## Rulings I made

Your final report to the user, before `fablepowers:finishing-a-development-branch`, includes a **Rulings I made** section: every judgment call you made on the user's behalf during execution and review —

- each declined-to-judge item and what you decided,
- each escalation review, which you did yourself instead of a reviewer, and its verdict,
- a ladder question still open (the user said rethink or gave another direction), and for each `accept`, what was accepted,
- a cycle's loop ended early because new work interleaved with its fixes,
- plan conflicts you resolved,
- plan-mandated defects you kept rather than fixed.

One bullet each, naming the call and what it costs if it's wrong. Write it for a phone: at most 20 words per bullet, no tables, no file paths or code. If you made no such calls, say so in one line.
