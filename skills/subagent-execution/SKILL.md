---
name: subagent-execution
description: Use when executing an implementation plan with subagents - the orchestrator never implements a plan task; dispatch a named, pinned-model agent per task.
---

# Subagent Execution

Execute a plan by dispatching a fresh subagent per task. Context isolation is the point: implementers get exactly the context they need, never your session history, and your context stays free for coordination.

## Who implements

**The orchestrator never implements a plan task.** Not when the task is small, not when you already have the files open, not when dispatching feels slower. The only code you write yourself is a one-line fix inside the review loop — and when you do it, say so in your report to the user.

| Seat | Agent | Tier | Does |
|---|---|---|---|
| Orchestrator | the user's session | whatever the session runs | design dialogue, plan, dispatch, spot-check, fix-loop decisions, user communication. **Never implements a plan task.** |
| Implementer | `fablepowers:implementer` | frontier | one plan task per dispatch, fresh context, behavioral tests with the mutation check, commit, report |
| Strict implementer | `fablepowers:strict-implementer` | mid | mechanical, fully specified tasks under the imperative red-green prompt; followed by a spec-check |
| Reviewer | `fablepowers:reviewer` | frontier | plan review, integration review, spec-check, builder check of a substantial spec; fresh context; never an agent that implemented anything in the feature |

Skills are invoked by name as `fablepowers:<skill>`; each seat is dispatched as its named agent, `fablepowers:<agent>`, never a generic agent that inherits your model. The harness reference (`fablepowers:workflow`'s `references/<harness>.md`) maps these actions to your harness's tools and each seat to its model. A plan header or task names its seat as `implementer` or `strict-implementer`; older plans say `opus` and `sonnet-strict`, which mean the same seats.

**`implementer` flow (the default):**
1. Plan was already reviewed (`fablepowers:implementation-plan`). Dispatch one `fablepowers:implementer` per task, by reference (see Dispatch hygiene).
2. The implementer implements, satisfies the task's test obligations including the mutation check (`fablepowers:behavioral-testing`), runs the tests its mode calls for (the full suite in fast mode; see Slow mode), commits, self-reviews, writes its report to the path you named and returns the short form.
3. You spot-check the short return and the diff — no reviewer subagent per task. Open the full report when the short return is ambiguous, lists deviations you need to weigh, or a fix needs dispatching. Then merge the task back and run its check (see Wave dispatch; in slow mode checks are batched, see Slow mode), and append the ledger lines.
4. After all tasks: **`fablepowers:integration-review`** (rigid gate).

**`strict-implementer` flow (mechanical, fully specified tasks):**
1. Dispatch `fablepowers:strict-implementer` with `prompts/implementer-strict.md` — imperative, code-level task detail, strict TDD ordering, the task text inline (that detail lives nowhere else). The rails exist because these models skip steps and rationalize; keep them.
2. After each task: dispatch a `fablepowers:reviewer` with `prompts/spec-check.md` (fresh context, verifies the diff point-by-point against the task spec). In fast mode in a parallel plan it reruns only the pre-commit suite, in the task worktree with that worktree's `isolate` instances; it holds no resource, so it never reruns a serialized part. In slow mode it runs the task's named tests and the usable quick suite instead (see Slow mode). Loop implementer fixes until compliant, then merge the task back and run its check (see Wave dispatch; in slow mode checks are batched, see Slow mode), and append the ledger lines.
3. After all tasks: **`fablepowers:integration-review`** as usual.

## Workspace and ledger

Handoff files live in a per-plan workspace, `<toplevel>/.fablepowers/<plan-basename-without-.md>/`, where `<toplevel>` is `git rev-parse --show-toplevel` of the worktree doing the work. Create it before the first dispatch:

```bash
bash "<this skill's base dir>/../integration-review/review-package" --init <plan-file>
```

It prints the workspace path and writes `<toplevel>/.fablepowers/.gitignore` (containing `*`) only if absent, so the files stay out of `git status`. Two plans with the same basename in different directories share a workspace — a known limitation; rename one if both are in flight. A spec and its plan usually share a basename, and so a workspace (the ledger header names whichever ran `--init` first); that is harmless, since their report names differ.

**Calling the bundled scripts.** Call every script the skills bundle (`review-package`, `plan-waves`, `suite-check`) as written: literal paths with the placeholders filled in, one script call per command, no shell variables and no `$?`. A permission layer that matches commands against patterns refuses a command it cannot check before it runs, and a command with a variable in it is one.

The worktree doing the work is the plan branch's worktree (the plan worktree), where you run. Task worktrees (see Wave dispatch) never get a workspace of their own: every report, including one written from a task worktree, goes to the plan worktree's workspace by absolute path.

**Report paths** (inside the workspace), named in every dispatch: implementer `reports/task-<n>.md`, fix rounds `reports/task-<n>-fix<k>.md`; spec-check `reports/spec-check-task-<n>.md`; merge fixes `reports/task-<n>-merge<k>.md`; post-merge check fixes `reports/check-<n>-fix<k>.md`, pre-review check fixes `reports/check-review-<round>-fix<k>.md`; integration-review fixes `reports/integration-fix<k>.md` (cycle `c` ≥ 2: `reports/integration-fix-c<c>-<k>.md`). `<n>` is the plan's task id without a leading `T` (`3`, `7b`), whichever heading style the plan uses: `reports/task-3.md`, ledger `task 3`, and lower-cased in branch and worktree names, `fp/<plan-key>/t3` and `<plan-key>-t7b`. `plan-waves` prints `T3` for a `## T3:` heading; drop the `T`, never write `task-T3.md` or `tt3`. Ids otherwise compare as written: `T01` and `T1` are different tasks. The review report paths are in the skills that dispatch them: plan review in `fablepowers:implementation-plan`, builder check in `fablepowers:design-spec`, every integration-review round in `fablepowers:integration-review`.

**Ledger** — `<workspace>/progress.md`, written only by you. `--init` writes line 1, `# Progress: <plan path>`, if the file is absent. Then the baseline and `mode` lines (see Checks, baseline and mode), each task's fix, merge and check lines as they happen, one `task` line per completed task, and one line per integration-review round and fix round as each comes back:

```
check baseline | <head7> | PASS|FAIL | tree <tree12> <seconds>s
check baseline | <head7> | PASS | tree <tree12> <seconds>s cited <run name>
mode fast|slow | <head7> | measured <seconds>s, threshold <t>s | —
mode fast|slow | <head7> | plan header | —
mode fast | <head7> | legacy ledger | —
check quick | <head7> | PASS|FAIL | tree <tree12> <seconds>s usable|too slow
fix <n>-<k> | <sha7> | <status> | reports/task-<n>-fix<k>.md
merge <n>-<k> | <sha7> | <status> | reports/task-<n>-merge<k>.md
check <n> | <head7> | PASS|FAIL | tree <tree12> <seconds>s
check <n> | <head7> | PASS|FAIL | tree <tree12> <seconds>s batch <n>,<m>,…
check <n>-fix<k> | <sha7> | <status> | reports/check-<n>-fix<k>.md
task <n> | <merge sha7> | <status> | <report path>
check review-<round> | <head7> | PASS|FAIL | tree <tree12> <seconds>s
check review-<round>-fix<k> | <sha7> | <status> | reports/check-review-<round>-fix<k>.md
check final | <head7> | PASS|FAIL | tree <tree12> <seconds>s
review integration | <head7> | <verdict> | reports/review-integration.md
fix integration-<k> | <sha7> | <status> | reports/integration-fix<k>.md
review rereview-<k> | <head7> | <verdict> | reports/review-rereview-<k>.md
review integration-c<c> | <head7> | <verdict> | reports/review-integration-c<c>.md
fix integration-c<c>-<k> | <sha7> | <status> | reports/integration-fix-c<c>-<k>.md
review rereview-c<c>-<k> | <head7> | <verdict> | reports/review-rereview-c<c>-<k>.md
review escalation-<k> | <head7> | <verdict> | reports/review-escalation-<k>.md
review escalation-c<c>-<k> | <head7> | <verdict> | reports/review-escalation-c<c>-<k>.md
user ladder-<n> | <head7> | keep going|accept|rethink | —
review carried | <sha7> | patch-identical | —
```

A task's lines go in this order. First a `fix <n>-<k>` line as each fix round from your spot-check, or from a spec-check, returns; its SHA is the fix round's last commit on the task branch, or on the plan branch for a task run in place. Then a `merge <n>-<k>` line as each merge fix returns; its SHA is the merge-fix commit on the task branch. Next a `check <n>` line when the post-merge check finishes; its SHA is the plan branch head it ran on. After a FAIL comes a `check <n>-fix<k>` line when the check fix returns, then a new `check <n>` line for the re-run. The `task <n>` line comes last. It goes in only once the task's merge has landed and a PASS `check` line covering it is in, after any FAIL line covering it. Its SHA is the merge commit on the plan branch, or the task's own last commit for a task run in place; its status and report path are the implementer's. A FAIL `check` line is cleared by a later PASS `check` line for the same id. A plan from before 0.8.0 (see Wave dispatch) gets only `task` lines, as before.

`check` lines, the rules that go with the forms above:

- One `check <id>` line per **run**, never one per task; the `-fix<k>` lines record check fixes, not runs. `tree <tree12> <seconds>s` comes from the run's `.done`: the first 12 characters of its `tree` value, and its `seconds`.
- A `check` line **covers** the task in its id and every task in its `batch` field. Every slow-mode check of merged tasks carries a `batch` field, even for one task. Fast-mode checks and checks of a task run in place never do.
- A batch's id `<n>` is its first task in plan order. Its fix lines and its reruns use the same id; a rerun's line repeats the same `batch` field.
- `<round>` is the report name of the review round the check precedes, without `review-` (`integration`, `rereview-1`, `integration-c2`). A `check review-<round>-fix<k>` line is a check fix, never an integration fix: it takes no `fix integration-<k>` number and does not count toward the cycle's re-reviews, and in the review lines' resume rules below its commit counts as one of the cycle's fixes, since the review round it precedes covers it.
- `cited <run name>` ends a line written from a record that `find` returned instead of from a new run (see Reuse).
- A ledger written by 0.8.x carries `check <n> | <head7> | PASS|FAIL | —`, with no tree. Read it as the same line; every rule above holds for it, and no such line has a `batch` field.

**On resume** — after compaction, in a new session, or whenever you're unsure what has run — read `progress.md`, `git log` of the plan branch and `git branch --list 'fp/<plan-key>/t*'` before dispatching anything.

- A `mode` line fixes the mode; nothing is re-measured. The quick-suite timing is not a re-measurement: when it is missing, it is still owed (see the table).
- A plan from before 0.8.0 (see Wave dispatch) gets no `mode` line and no baseline; the next rule is for the others.
- No `mode` line, and the ledger has any line past its header other than `check baseline` lines, or any `fp/<plan-key>/t*` branch exists: a **legacy ledger**, from a session that started under 0.8.x. The plan stays in fast mode with no baseline; write the `mode fast | <head7> | legacy ledger | —` line so the next resume does not re-derive it. A legacy ledger has no reuse (see Reuse). `check baseline` lines don't make a legacy ledger: they are this version's own first lines, and with no `mode` after them the baseline and mode are still owed (see Baseline).
- A task with a `task` line is done: do not re-dispatch it.
- A commit on the plan branch without a `task` line (a task run in place, or any task of a plan from before 0.8.0) means the task's checks are pending, not that it is done. Don't re-dispatch the implementer; read its report, run the checks it is owed — your spot-check, or the spec-check on the strict tier, with any fix loop that follows, then the post-task check on a 0.8.0 plan — and add the line only when they pass.
- Classify each task branch `fp/<plan-key>/t<n>` from its tip, `TIP=$(git rev-parse fp/<plan-key>/t<n>)`:
  - **merged** when `git rev-list --min-parents=2 --parents <plan-branch> | awk -v t="$TIP" '{for (i = 3; i <= NF; i++) if ($i == t) f = 1} END {exit !f}'` succeeds (the tip is a merged-in parent of a merge commit on the plan branch);
  - otherwise, **no new commits** when `git merge-base --is-ancestor "$TIP" <plan-branch>` succeeds, and **unmerged commits** when it fails;
  - a merge commit that `git rev-list --min-parents=2 <plan-branch>..fp/<plan-key>/t<n>` prints is classified by the report that covers it, not by its parent count: it is a **merge-fix commit** when `reports/task-<n>-merge<k>.md` covers it, and a **fix-round commit** when `reports/task-<n>-fix<k>.md` does. A report covers the commits on the task branch after the previous covered SHA (the SHA named by the task's nearest earlier report on the branch, `task-<n>.md` included, or the branch point when there is none) up to and including its own SHA: a merge fix may commit the merge and then a follow-up, and its report names only its last commit. A fix round may merge the plan tip into its branch too. Each commit is covered by at most one report, so that merge stays a fix-round commit even when a later merge fix's report names a SHA after it. A commit no fix or merge report covers is the task's own work.

| Situation | Owed |
|---|---|
| `mode slow` line, the plan has a quick-suite candidate (see Mode), no `check quick` line | the quick-suite timing, before any dispatch. Without it implementers get no quick suite. |
| Task branch with unmerged commits and no merge-fix commits, no `task` line | its checks (your spot-check, or the spec-check on the strict tier), then its merge. Not re-dispatched. A fix-round commit with no `fix <n>-<k>` line: read `reports/task-<n>-fix<k>.md` and add the line first; the checks then cover the fixed branch. |
| Task branch merged, no `task` line | the check run, then the `task` line (the merge came after its checks). A PASS `check` line already covering it means only the `task` line is owed. |
| Merged tasks with no covering `check` line | one check for all of them together: they are one batch, even when the one-merge limit (see Slow mode) would otherwise apply, because merges cannot be undone. |
| Task branch with unmerged merge-fix commits, no `task` line | for each merge-fix commit with no `merge` line, read `reports/task-<n>-merge<k>.md` and add the `merge <n>-<k>` line; then retry the merge. |
| Task branch with no new commits | re-dispatch to the same worktree, telling the implementer it may hold partial edits from an earlier attempt to review or discard. |
| Check-fix commit on the plan branch with no `check <id>-fix<k>` line | read `reports/check-<id>-fix<k>.md`, add the line, then re-run the check under a new run name. |
| Last `check` line covering a task, or a set of tasks, is FAIL | the one check fix, or its re-run, owed once for the whole set, not once per task. |
| Last `check review-<round>` line is FAIL | its check fix, or its re-run, before that review round. |
| The most recent batch id has a FAIL line among its `check` lines | the one-merge limit (see Slow mode): it is derived from the ledger, not remembered. |
| `task` line in, task worktree or branch still present | the cleanup. |

- A task branch whose worktree is gone is reattached, never recreated (see Task worktrees).
- Review lines (`fablepowers:integration-review`): reviewed head = the last `review` line's SHA; the cycle starts at the last `review integration*` line; `review carried` only moves the head: no review below. First match wins: (1) a must-fix `review escalation-` line after another of its cycle's, no `keep going`/`accept` after it (`rethink` answers nothing) → ask the user, nothing else, whatever follows; (2) a last review with a must-fix, no `fix` or `accept` after it → the fix, new work or not; (3) commits past the reviewed head, not the cycle's fixes (after `accept`, none are) → a new cycle (Later changes), replacing a pending escalation review, not a pending re-review within the cap unless interleaved; (4) `accept`, no review after it → verify-done; `keep going` → (2), (5), then (1) on a must-fix; (5) a `fix`, no review after it → its re-review, or past two your escalation review; (6) a last review with no must-fix → verify-done.
- A fix commit with no `fix` line, or an escalation report with no `review` line: don't redo it; read its report, if any, add the line, then do what is owed.
- If the ledger names a SHA that `git log` doesn't have, the ledger is wrong — trust the log and ask the user if the gap is unclear.

## Checks, baseline and mode

A **check** is a full-suite run you make in the plan worktree through the `suite-check` helper, `<this skill's base dir>/suite-check`. The **full suite** is the plan's full-suite command, or the project's when the plan names none — never the `pre-commit suite`. Every check goes through the helper: the baseline, the quick-suite timing, each post-merge check (see Wave dispatch), the pre-review checks (`fablepowers:integration-review`) and the `final` check (`fablepowers:verify-done`). A plan from before 0.8.0 has no checks, baseline or mode (see Wave dispatch).

### Running a check

Before the first check, write the full suite's command, exactly as the plan states it, to `<workspace>/suite-command` with your file-writing tool. It must be one line, since `run` refuses a command with a newline. When the plan states it on several lines, a line ending in a backslash continues the same command: drop the backslash and join that line to the next with a space. A line ending in an operator (`|`, `&&`, `||`) continues it too: join it to the next with a space, keeping the operator. Separate commands, one per line, are joined with ` && ` in the plan's order. Tell the user the one-line form in one line. A form neither rule covers, such as a loop or a here-document over several lines, goes to the user before the baseline. Every check passes `--command-file <workspace>/suite-command`, never the command inline after `--`, so no harness permission layer has to judge the project's command, and every record keys on the same string. Don't change the file once a record exists: a changed command never matches the records of the old one.

**Calling the helper.** Every `suite-check` call follows Calling the bundled scripts (Workspace and ledger), with no `echo` of an exit status either. You never need the exit status: every outcome is printed. `wait` prints `done`, `dead`, `refused` or `timeout`, `find` prints `hit <run name>` or `miss`, and every error is one `suite-check: <kind>: …` line. Read the printed word.

A check id `<id>` is `baseline`, `quick`, a task id (a batch's first task), `review-<round>` or `final`. For each check:

1. **Reserve a run name:** `bash "<this skill's base dir>/suite-check" prepare "<workspace>" <id>` prints `check-<id>-r<k>`. The run's files are `<workspace>/reports/<run name>.log`, `.done` and `.pid`. Runs never share files: a rerun gets a new `k`, and nothing is overwritten. When `prepare` refuses with `suite-check: busy: …`, a run for that id is still starting or running, for example one started before a resume, or one whose start was delayed past 60 seconds and that read dead before it started: don't start another, wait on that run (the highest-numbered `check-<id>-r<k>` with no `.done`).
2. **Start it** as a background command (on Claude Code, Bash with `run_in_background`), from the plan worktree:

   ```bash
   cd <plan worktree> && bash "<this skill's base dir>/suite-check" run "<workspace>" <run name> --command-file "<workspace>/suite-command"
   ```

   It runs the command in the plan worktree with output to the `.log`, and writes the `.done` when the command ends, whatever its exit status.
3. **Wait** in separate bounded calls, each under the harness's tool timeout: `bash "<this skill's base dir>/suite-check" wait "<workspace>" <run name> --timeout 540`. It prints one word: `done`, the `.done` is there; `timeout`, not yet, so wait again, or take the harness's completion notification for the background command and then read the `.done`; `dead`, the run is dead (below); `refused`, `run` refused it and nothing ran (below). Never wait with `pgrep -f <pattern>`, and never with a sleep loop that has no completion condition. The overall wait is capped at the plan's stated suite budget, or 30 minutes when it states none. At the cap, report the hang to the user with the log's tail, and stop waiting.
4. **Read the `.done`:** the check is PASS when its first line reads `exit 0`, and FAIL otherwise. Its `tree` and `seconds` fill the ledger line.

`bash "<this skill's base dir>/suite-check" status "<workspace>" <run name>` prints `starting`, `running`, `done`, `refused` or `dead` when you need the state without waiting.

**A refused run** — `wait` or `status` prints `refused`: `run` refused it (a command with a newline, an unreadable command file, no git work tree, a newer run of the id prepared meanwhile) and nothing ran. The reason is the last line of its `.log`. It is not a dead run and does not block `prepare`: fix the cause, then prepare a new run; when the cause is not yours to fix, take the log's line to the user.

**A dead run** — `wait` or `status` prints `dead`: no `.done`, and the run's process is gone or it never got past `starting` in 60 seconds (an empty `.log` with no `.pid` means it never started, for example while its background command waited on a permission prompt). Ask `prepare` for a new run name. When that `prepare` refuses as busy, the dead run started late after all: wait on it as step 1 says, don't count it as dead, and tell the user nothing of a rerun. Otherwise rerun the check once under the new name, and tell the user it died and was rerun. A run that never started and is then started late runs as long as no newer run of its id was prepared; once one was, `run` refuses the late one (`refused`), so two runs of one id never overlap. A second dead run of the same check goes to the user, with both run names and their logs' tails; don't start a third.

### Reuse

In work whose workspace has a `baseline` record, ask `find` before any full-suite run of your own:

```bash
cd <plan worktree> && bash "<this skill's base dir>/suite-check" find "<workspace>" --command-file "<workspace>/suite-command"
```

It prints `hit <run name>` and then the record's `run`, `log`, `done`, `tree` and `seconds` lines on a hit: the newest record for this command and the current `HEAD^{tree}` passed, the working tree was clean when it started and ended, and it is clean now. On a hit, don't rerun: read the log and the `.done` it names now, and cite them (run name, test count from the log, tree hash). When the check takes a ledger line, write the line from the found record with `cited <run name>` at the end. It prints `miss` on a miss: run the check. This holds in both modes and covers a resumed session's baseline, the escalation review's suite run, `fablepowers:verify-done`'s "tests pass" claim (check id `final`) and Step 1 of `fablepowers:finishing-a-development-branch`. Work with no such workspace — no plan, a legacy ledger, a plan from before 0.8.0 — has no reuse and runs the suite as today.

### Baseline

Before the first dispatch of a 0.8.0 plan with no `mode` line in its ledger that is not a legacy ledger (see On resume), establish the baseline on the plan branch, in the plan worktree: write `suite-command`, ask `find`, and on a miss run a check with id `baseline`. Write `check baseline | <head7> | PASS|FAIL | tree <tree12> <seconds>s`; on a hit, write its `cited` form and use the found record as the baseline.

- **Baseline FAIL:** the suite is red before any task has run. Stop and take the failing tests, named from the log, to the user. Nothing is dispatched, and no `mode` line is written, until a baseline passes: when the user says the suite is fixed, run the baseline again, under a new run name with a new `check baseline` line. There is no "known failures" mode.
- **Baseline PASS:** set the mode and write its `mode` line, before anything is dispatched.

### Mode

A plan runs in **fast mode** or **slow mode**, one mode per plan per machine. The workspace under `.fablepowers/` is local, so another machine has no ledger and measures its own baseline.

- **Measured:** `bash "<this skill's base dir>/suite-check" mode "<workspace>" <baseline run name>` prints one line, `slow measured <seconds>s, threshold <t>s` when the record's seconds exceed the threshold, else the same with `fast`. **The threshold is 180 seconds.** The environment variable `FABLEPOWERS_SUITE_THRESHOLD_SECONDS` overrides it with a positive integer; anything else, the empty string included, is an error. The comparison is `seconds > threshold`. Write `mode <first word> | <head7> | <the rest of the line> | —`, copied from `mode`'s output: the helper is the only source of the threshold, so never read the variable yourself. An error (a `suite-check: threshold: …` or `suite-check: record: …` line) goes to the user, with no `mode` line.
- **Plan header:** a header line `**Suite mode:** fast` or `**Suite mode:** slow` pins the mode; write `mode fast|slow | <head7> | plan header | —`. The baseline still runs, to prove the suite green and seed the first record. No threshold decided this mode; the one the final report states comes from `bash "<this skill's base dir>/suite-check" threshold`, which prints `threshold <t>s`, the threshold in force, with no record (an error goes to the user, as above).
- **Quick-suite timing:** in slow mode, when the plan has a quick-suite candidate — its `quick suite — <command>` line in Parallel safety, else its `pre-commit suite` line, else none — time it once, after the `mode` line, as a check with id `quick`. Write the candidate's command to `<workspace>/quick-command` and pass that file to `run` in place of `suite-command`. It is **usable** when it passes and `mode` on its record prints `fast` as its first word: write `check quick | <head7> | PASS | tree <tree12> <seconds>s usable`, else `… too slow`. A FAIL makes it unusable too: write its line with FAIL and no verdict word, and tell the user in one line. Implementers never run an unusable quick suite, and the final report says so. The timing is taken alone in the plan worktree, so under parallel load it is optimistic; that is accepted and watched.

### Fast mode

As before 0.9.0, plus the baseline and `mode` lines and the reuse rule for your own runs: every rule in this skill holds in fast mode, and the Slow mode section says what slow mode changes. Implementers run the full suite once before commit (plus once after a fix to that run), every merge gets its own check, and reviewers rerun the suite themselves. No batching, no pre-review check. A legacy ledger runs in fast mode with no baseline and no reuse.

### Slow mode

Slow mode changes four things, and only these: what implementers and spec-checks run, how merges are checked, what reviewers do with the suite, and the final report. Every rule this section doesn't change holds as in fast mode.

**What implementers run.** No implementer runs the full suite in slow mode, and none runs the `pre-commit suite` except as a usable quick suite. Each runs the slow-mode ladder in `fablepowers:behavioral-testing` (named tests; plus the quick suite when the plan has a usable one; otherwise plus the affected command when the plan names one; widening only) — the same ladder for every implementer dispatch: a task and its fix rounds, a merge fix, an integration-review fix round and a check fix. Dispatch hygiene lists what each slow-mode dispatch names; per dispatch kind, its items are:

- **The named tests:** for a task and its fix rounds, the task's `**Existing tests:**` files; for a merge fix, both sides' tasks' `**Existing tests:**` files; for an integration-review fix round, those of every task whose files the fix touches (`fablepowers:integration-review`); for a check fix, the failing tests from the check log. The implementer adds every test file it adds or changes. A plan with no `**Existing tests:**` lines still runs in slow mode when measured slow; its implementers widen over every file they touch, and the final report says the plan named no existing tests.
- **The quick suite** — the command in `<workspace>/quick-command` — only when its `check quick` line says `usable`. Implementers never run an unusable one.
- **Otherwise the affected command,** when the plan's Parallel safety section has an `affected tests — <command>` line, with `{base}` filled in:
  - for a task and its fix rounds, the commit the task branch started from: the plan branch tip its task worktree was created from, or for a task run in place the plan head at dispatch;
  - for a merge fix, the merge base of the two sides before the merge, `git merge-base fp/<plan-key>/t<id> <plan-branch>`;
  - for a check fix, the head of the last PASS check: the SHA on the ledger's most recent PASS `check` line;
  - for an integration-review fix round, the reviewed head of that round.
- **That the full suite is not to be run.**

A named test that needs a `serialize` run resource runs only while its implementer holds that resource, and no implementer runs a resource's whole `run:` part in slow mode; a named test in a part the task doesn't hold is skipped, reported, and covered by the check (`fablepowers:behavioral-testing`). Reports label each command run before commit `named`, `quick`, `affected` or `widened`, and say `full suite: not run (slow mode)`.

**Spec-check** (strict-implementer flow) in slow mode runs the task's named tests and the usable quick suite, not the pre-commit suite or the project's suite. Its dispatch names the mode, those tests and that command (`prompts/spec-check.md`).

**Batched checks.** In fast mode the plan worktree takes one merge at a time, each after the previous one's PASS (see Wave dispatch). In slow mode merges are checked in batches:

- **Merging.** While no check is running, no FAIL is outstanding and no agent is working in the plan worktree, merge every task that has passed its spot-check or spec-check, one after another, as Merging back says (subject to the one-merge limit below). A conflict still goes to a merge fix while the others carry on.
- **Checking.** When at least one merged task has no covering `check` line and no in-flight agent holds a run resource, run one check for all of them: its id is their first task in plan order, and its line carries a `batch` field listing every one of them, even when there is one. No merge goes into the plan worktree while it runs; tasks that finish meanwhile queue and form the next batch. **Never delay a check to make a batch larger**: don't wait for an in-flight task, a fix round or a merge fix to land first. A pending check goes ahead of any new dispatch that would hold a run resource, the way queued fixes go ahead of new tasks: dispatch nothing that would hold one until the check has started and ended.
- **PASS:** append one `check <n> | <head7> | PASS | tree <tree12> <seconds>s batch <n>,<m>,…` line, then each covered task's `task` line, in plan order. Dependents become ready then, as in fast mode, and each covered task's cleanup follows.
- **FAIL:** append one `check <n> | <head7> | FAIL | tree <tree12> <seconds>s batch <n>,<m>,…` line, never one per task. New dispatches hold, as in fast mode, and **nothing merges until the batch's rerun passes**. Dispatch one check fix for the whole batch, as Wave dispatch says for a check fix, with the report path `reports/check-<n>-fix<k>.md`. Its dispatch names the run's log path, the failing tests from the log as its test obligations, and **every task in the batch with its report path** (`reports/task-<id>.md`); it finds the cause itself. There is no automated bisect. After its `check <n>-fix<k>` line, rerun the check under a new run name from `prepare`; the rerun's line repeats the same `batch` field. A rerun that fails again gets check fix k+1, still one for the batch.
- **After a FAIL, the next batch is one merge,** even when more tasks are waiting: merge the first waiting task in plan order, check it, and only then the next. This one-merge limit applies while the most recent batch id has a FAIL line among its `check` lines, so it is read from the ledger on resume. A batch whose check passes first time restores batching.
- **A task run in place** gets its own check after it commits, with the task's id and no `batch` field, as in fast mode.
- On a harness that runs tasks one at a time (Pi), every batch is one task; nothing else changes there.

**Reviewers cite.** Before each review round in slow mode the tree under review gets a green check that the reviewer cites instead of rerunning the suite, and a FAIL there goes to a check fix: `fablepowers:integration-review` (The suite run before each round) has the rule.

**The final report.** When the plan ran in slow mode, your closing summary to the user states:

- the baseline time, the mode and the threshold, always as the helper printed it: for a measured mode, copied from the `mode` line; for a plan-header mode, from `suite-check threshold` (see Mode), run when you write the report, and say that the plan header set the mode, not the threshold;
- the number of your full-suite runs and their total time: the `check` lines other than `check quick`, `cited` ones and the `check <id>-fix<k>` lines (those record check fixes, not runs), with each line's seconds;
- the number of FAIL checks;
- when implementers had neither a usable quick suite nor an affected command, that fact and the likely fixes: a parallel runner, a unit/e2e split the plan can name as a quick suite, or an affected-tests tool;
- when the plan named no existing tests (no `**Existing tests:**` lines), that fact;
- when the suite leaves the working tree dirty (a record whose `.done` reads `clean-end no`), that fact, and that it is why `find` never hit: such a record is never cited.

## Wave dispatch

From 0.8.0 on, a plan gives every task a `**Depends on:**` line and a `**Touches:**` line, and names its shared resources in a `## Parallel safety` section (`fablepowers:implementation-plan`). From those you dispatch every task that is ready, each in its own worktree when more than one implementer is in flight, and merge each back after its checks. You work in the plan branch's worktree, the plan worktree; the workspace stays `<plan worktree toplevel>/.fablepowers/<plan>/`.

**Before the first dispatch,** classify the plan, then run the wave script on it:

```bash
bash "<this skill's base dir>/plan-waves" --format <plan-file>
bash "<this skill's base dir>/plan-waves" <plan-file>
```

- **A plan from before 0.8.0:** `--format` prints `pre-0.8.0`, because the plan has neither a `**Touches:**` line nor a `Parallel safety` heading anywhere, fenced or not, the two things 0.8.0 introduced. Fences don't hide them, so a 0.8.0 plan with a broken fence still reaches the wave script, which reports the fence. Many older plans do have `**Depends on:**` lines, often in forms the wave script rejects (`Tasks 1, 2`, `T1. Better after T2`), so those lines don't decide it. Don't run the wave script on such a plan. Run its tasks one at a time in the plan worktree, as 0.7.0 did — dispatch, spot-check, `task` line, next task, with no task worktrees, merges or post-merge checks. Say so to the user in one line, and don't edit the approved plan or send it back to plan review.
- On a plan `--format` calls `0.8.0`, exit 0 from the wave script prints one line per wave, `wave <k>: <id>, <id>, …`. The waves show the dependency order; what you dispatch follows the ready rule below, not the wave boundaries.
- Any non-zero exit on a 0.8.0 plan goes back to plan review (`fablepowers:implementation-plan`), with the script's stderr lines as the findings. Don't dispatch from a plan the script rejects.
- Then, on a 0.8.0 plan, establish the baseline and the mode (see Checks, baseline and mode) unless the ledger already has a `mode` line or is a legacy ledger. Nothing is dispatched before the `mode` line is in.

**Ready and in flight:**

- A task is **ready** when every task on its Depends on line has a `task` line in the ledger, and no in-flight agent holds a `serialize` resource on its Touches line.
- A task implementer holds the `serialize` resources on the task's Touches line while it runs, and so does each fix round for that task (from your spot-check or a NOT COMPLIANT spec-check) and each merge fix for it. A check fix holds every run resource, like the check it fixes. Reviewers and spec-checks hold none, and run only the pre-commit suite (in slow mode a spec-check runs the task's named tests and the usable quick suite; see Slow mode).
- **Every implementer dispatch waits for what it will hold.** A task, a fix round, a merge fix or a check fix is dispatched only when no in-flight agent holds any `serialize` resource it will hold. Until then it queues; a queued fix round, merge fix or check fix goes ahead of new tasks. So when T1 and T2 both Touch `e2e` and T2 was dispatched once T1 returned, a fix round for T1 waits until T2 returns: it would run the `e2e` part, which T2 holds.
- `serialize` resources come in two kinds, and the Parallel safety line tells them apart. A **file-contention** resource is only a file that two tasks edit: its line names the file's repository path (`agents/implementer.md — serialize (T4 and T5 both edit it)`). Every other `serialize` resource — a test database, a port, a browser e2e run, a CLI login — is a **run** resource, one that running the tests uses. The post-merge check run and a check fix hold every run resource, and no file-contention resource.
- In fast mode every implementer runs a full suite before it commits, whatever its Touches line says, so run resources reach past Touches. That suite is the **pre-commit suite rule**: every fast-mode implementer runs the plan's `pre-commit suite` command, the full suite without any serialized part, and a task whose Touches line names a `serialize` run resource also runs that resource's part (the `run:` command on its line) while it holds it. So no implementer runs a serialized part it doesn't hold, however many there are; one holding every serialized part the suite uses may run the full suite, which is the same thing. A fix round or merge fix for a task follows the rule with the task's Touches line. Every `isolate` run resource is assigned to every task worktree, each its own instance. The post-merge check runs the true full suite, so every serialized part still runs once per check: in fast mode once per merge, in slow mode once per batch. In slow mode no implementer runs the full suite or a resource's whole `run:` part, and a named test that needs a `serialize` run resource runs only while its implementer holds it (see Slow mode), so run resources still bind through the Touches line. A plan whose full suite uses a `serialize` run resource but names no `pre-commit suite`, or no `run:` for that resource, goes back to plan review.
- **In flight** means any implementer dispatch: tasks, fix rounds, merge fixes and check fixes. It never exceeds the plan header's `**Max parallel:** <n>`, or 4 when the header has none. Reviewers and spec-checks don't count.
- Dispatch all ready tasks together, up to the cap. Dispatch newly ready ones as each task's line goes in or a slot frees up; there is no waiting for a whole wave. When ready tasks contend for one `serialize` resource or for the last slots, plan order decides.

**Where a task runs:**

- A task runs in place, in the plan worktree, only when no other implementer of any kind is in flight and none will be dispatched until it finishes — it is the only task you can dispatch now, and no merge or check is pending. Otherwise it gets a task worktree.
- A task run in place commits directly on the plan branch. Its `task` line carries its own last commit SHA, and its post-task check runs as for a merge. Resume finds it from `git log`, as in 0.7.0.
- No merge goes into the plan worktree while any agent is working in it: a check fix, or a task run in place. Pending merges queue until it is free. In fast mode the plan worktree also takes one merge at a time: the next queued merge waits for the previous one's PASS `check` line. In slow mode merges go in batches, each checked once (see Slow mode).

**Task worktrees:**

- Task worktrees live inside the plan worktree, at `$PLAN_ROOT/.worktrees/<plan-key>-t<id>`, where `PLAN_ROOT` is `git rev-parse --show-toplevel` of the plan worktree. Every command below runs in the plan worktree. Not under `MAIN_ROOT`: some harnesses refuse a worktree session's writes under the main checkout, and a subagent can't `cd` outside its session directory.
- Before creating the first one, make sure `.worktrees/` is ignored. If `$PLAN_ROOT/.worktrees/.gitignore` doesn't exist, write it with your file-writing tool, holding the single line `*`. It ignores the directory and itself, the way `review-package --init` keeps `.fablepowers/` out of `git status`: nothing to commit, and nothing written under `.git/`, which some harnesses refuse as a sensitive file. Then check:

  ```bash
  git check-ignore -q .worktrees/x
  ```

  It must exit 0; if it doesn't, stop and report. Never add `.worktrees` to the tracked `.gitignore` or commit anything under `.worktrees/`. For task worktrees this replaces `fablepowers:using-git-worktrees`' `.gitignore` commit; that skill's own worktree creation is unchanged.
- Create each task worktree from the plan branch's tip at dispatch time:

  ```bash
  git worktree add -b fp/<plan-key>/t<id> "$PLAN_ROOT/.worktrees/<plan-key>-t<id>" <plan-branch>
  ```

  `<plan-key>` is the workspace name, and `<id>` is the task id in lower case. The branch name is how a resumed session finds a task's work.
- **An existing `fp/<plan-key>/t<id>` branch is resumed, never recreated.** It may hold a crashed run's work, so never delete, reset or `-B` it. Check for it with `git rev-parse --verify --quiet refs/heads/fp/<plan-key>/t<id>` before creating. If `git worktree list` shows its worktree and the directory exists, use it as it is. Otherwise run `git worktree prune`, then reattach the branch without `-b`: `git worktree add "$PLAN_ROOT/.worktrees/<plan-key>-t<id>" fp/<plan-key>/t<id>`. Then do what the resume table owes it.
- A task worktree has only tracked files. Set up its environment as the plan's `worktree env` line in Parallel safety says: for `isolate: <setup step or shared path>`, run that step, or link that path, in the new worktree before dispatch; for `none needed`, do nothing. A plan without the line gets nothing. If a task's tests then fail on a missing ignored file (`.env`, `node_modules`, `.venv`), that is a plan gap; take it to the user rather than copying files on a guess.
- Beyond what Dispatch hygiene requires, a task's dispatch names:
  - the task worktree as the working directory;
  - the instruction to run git as `git -C <task worktree> …` and every other Bash command as `cd <task worktree> && …`, since a subagent's `cd` doesn't persist between calls, and to use absolute paths for Edit and Write. Unless the harness reference says otherwise, git goes through `git -C`, not `cd … && git`, which some permission layers refuse. When it does, the dispatch names the harness's form in so many words; the implementer agent bodies follow a form the dispatch names over their own `git -C` rule;
  - absolute paths for the plan, the spec and the report, with the report under the plan worktree's workspace, never inside the task worktree;
  - the resource instance assigned for each `isolate` resource the task touches and for every `isolate` run resource whatever its Touches line says, as the plan's line for that resource says to assign it;
  - in fast mode, the full suite to run before commit, under the pre-commit suite rule: the plan's `pre-commit suite` command when the plan names one (else its full suite), plus the `run:` command of each `serialize` run resource on the task's Touches line, to run while the task holds it. In slow mode, in its place, what Dispatch hygiene lists for slow mode.
- Spot-check a task from a task worktree with `git diff <plan-branch>...fp/<plan-key>/t<id>`.

**Before each merge,** the plan worktree must have no uncommitted changes: `git status --porcelain` prints nothing. If it prints anything, stop and report it to the user. Never stash: the stash stack is shared by every worktree of the repository and by other sessions working in them.

**Merging back,** after the task's checks pass (your spot-check, or a COMPLIANT spec-check on the strict tier):

1. In the plan worktree, run `git merge --no-ff --no-edit fp/<plan-key>/t<id>`. A clean merge is coordination, so you do it. A task may have several commits; its `task` line's SHA is the merge commit.
2. **On a conflict,** run `git merge --abort` and dispatch a merge fix: a `fablepowers:implementer` in the task worktree that merges the plan branch's current tip into the task branch, resolves it, and runs both sides' targeted tests and, in fast mode, the pre-commit suite, and of the serialized parts only those it holds (in slow mode, both sides' named tests and the rest of the slow-mode ladder in place of the pre-commit suite); a side's tests that live in a serialized part it doesn't hold are left to the post-merge check, which runs the true full suite. Conflict resolution is implementation work, so the orchestrator never does it, however small the conflict. Dispatch it only once no in-flight agent holds a `serialize` resource on the task's Touches line (see Ready and in flight). The dispatch names the two sides (the task branch, and the plan branch with its tip SHA), the conflicting files from the aborted merge, the headings of the merged tasks that touched those files, the plan and spec paths, in fast mode the full suite to run under the pre-commit suite rule (the `pre-commit suite`, plus the part of each `serialize` run resource on the task's Touches line, which the merge fix holds), in slow mode in its place both sides' named tests and the rest of what Dispatch hygiene lists for slow mode (`{base}` is the merge base of the two sides before the merge; see Slow mode), the task worktree's `isolate` instances, and the report path `reports/task-<id>-merge<k>.md`, where k counts from 1 for each task.
3. Meanwhile other tasks keep merging. When the merge fix returns, add its `merge <id>-<k>` line and retry the merge; a new conflict means merge fix k+1.

**After each merge** in fast mode, and after a task run in place commits in either mode, run a check in the plan worktree (see Checks, baseline and mode), with the task's id as the check id. In slow mode one check covers a batch of merges, with the batch's first task as its id and a `batch` field (see Slow mode); every rule below holds for it. The suite is the plan's full-suite command, or the project's when the plan names none — never the `pre-commit suite`. The run holds every run resource (see Ready and in flight), and no file-contention resource: start it only when no in-flight agent holds a run resource, and dispatch nothing that touches one until it ends.

- The suite must not descend into `.worktrees/`, where other tasks' worktrees sit while it runs (`fablepowers:implementation-plan` has the planner check this). If a check FAILs on files under `.worktrees/`, the failure is not on the plan branch: take it to the user as a plan gap rather than dispatching a check fix.

- Prepare, start and wait on the run with `suite-check` as Running a check says, never with a hand-written script file or an `until [ -f … ]` loop.
- The check is PASS when its `.done` reads `exit 0`, and FAIL otherwise. Append `check <id> | <head7> | PASS|FAIL | tree <tree12> <seconds>s` (in slow mode, for merged tasks, ending ` batch <n>,<m>,…`).
- **A FAIL holds new dispatches** until a check fix lands and a re-run passes. The check fix is a `fablepowers:implementer` in the plan worktree, dispatched once no in-flight agent holds a run resource (see Ready and in flight). Its dispatch names the run's log path (`reports/check-<id>-r<k>.log`), the failing tests as its test obligations (failing before the fix, passing after), in fast mode the full suite to run under the pre-commit suite rule (a check fix holds every run resource, so the pre-commit suite plus every part, which is the true full suite), in slow mode in its place what Dispatch hygiene lists for slow mode (the failing tests are its named tests; `{base}` is the head of the last PASS check) and, for a batch, every task in the batch with its report path (see Slow mode), and the report path `reports/check-<id>-fix<k>.md`. It commits on the plan branch. Add its `check <id>-fix<k>` line, re-run the check under a new run name from `prepare`, and add the new `check <id>` line. In-flight tasks continue, and their merges, queued until then, pick up the fix.
- After a PASS, append the task's `task` line.

**Cleanup:** after a task's `task` line goes in, run these from the plan worktree to remove the task's worktree and delete its branch:

```bash
git worktree remove "$PLAN_ROOT/.worktrees/<plan-key>-t<id>"
git branch -d fp/<plan-key>/t<id>
```

If either one refuses, because the worktree has uncommitted changes or git doesn't see the branch as merged, stop and report. Never pass `--force` or `-D` on your own initiative. These worktrees are fablepowers-created, so this skill removes them itself, each as its `task` line goes in. `fablepowers:finishing-a-development-branch`'s ownership rule decides whether the worktree being finished, the plan worktree, is removed; before it removes one, it checks the task worktrees nested in it (Step 6). With the plan worktree at `fablepowers:using-git-worktrees`' default, `$MAIN_ROOT/.worktrees/<branch>`, task worktrees sit under that prefix too, and removing the plan worktree deletes the ignored `.worktrees/` inside it, leaving each task branch behind with a stale worktree registration. So remove every one before finishing. Any left over are finishing's backstop: it stops on a dirty one and removes nothing, and otherwise removes each clean one and deletes its `fp/` branch with `git branch -d`, as this cleanup does. While any exist, never run `git clean -x` in the plan worktree; `.worktrees/` is ignored, so it would delete them. A task run in place has nothing to clean up.

## Dispatch hygiene (both flows)

- **Always dispatch the named seat**: the `fablepowers:implementer` agent (or `strict-implementer`, `reviewer`), named explicitly in the dispatch. Never a generic agent that inherits your model: it runs on your model and effort — dispatching it is not a delegation, it is your own session in a second window.
- **Dispatch by reference.** An implementer dispatch names the plan path (absolute, and readable from the implementer's working directory — check it is there when the worktree was created after planning), the task's heading and the spec path; the implementer reads its task, contracts, invariants and test obligations from the plan. The prompt carries only what the plan doesn't: the mode, `fast mode` or `slow mode`, named in every implementer dispatch of a plan with a `mode` line (a dispatch that names no mode means fast mode); how to run the tests — in slow mode, in place of the full suite, the named tests, the quick-suite command when the quick suite is usable, otherwise the affected command with its `{base}` filled in when the plan names one, and the statement that the full suite is not to be run (see Slow mode for each per dispatch kind); the commit convention, fix-round findings (or the path to the review report holding them), and the report path. Strict-tier dispatches keep their code-level prompt with the task text inline.
- **Short returns.** Every dispatch names its report path. Use the workspace names above, never a generic `report.md`, `summary.md`, `findings.md` or `analysis.md` — a harness may refuse subagent writes to those basenames (any directory, any case; see the harness reference), and an agent whose write is refused returns its full report inline instead. Implementers return at most 15 lines — `Status`, `SHA`, `Tests` (one line), `Deviations: <count>` plus up to 3 one-line headlines, `Report: <path>`; reviewers return `Verdict`, one line per must-fix (`file:line — headline`), `Declined to judge: <count>`, `Report: <path>`. Keep the full reports in their files; pass a path to the next agent rather than pasting a report into its prompt.
- **No coaching reviewers** — spec-checks included. A reviewer dispatch carries the task or spec, the range, the paths and how to run things; never a pre-rated severity, an instruction to ignore or go easy on something, or the implementer's rationale for a choice. A defect the plan itself mandates is still reported, flagged plan-mandated; take it to the user.
- **Fix-round dispatches carry test obligations.** Pass the review report's path and list each must-fix finding's failure scenario as a test obligation (fails before the fix, passes after), and expect before/after evidence per finding in the report. The full rule is in `fablepowers:integration-review`.
- Implementers may ask questions before starting — answer, then re-dispatch.
- How many tasks run at once, and where, is set by the plan's dependencies and resources: see Wave dispatch.
- Track tasks in your harness's task list; mark complete only after the task's checks pass — the same moment its `task` line goes in.

## Failure handling

If an implementer's report claims success but the diff or test output says otherwise, re-dispatch that task with the strict prompt to a `fablepowers:strict-implementer`, or dispatch a fresh `fablepowers:implementer` with the failure attached. Taking the task yourself is not one of the options.

## Why

The first fork-era audit measured where the work actually happened: the orchestrator's model produced 97% of all output tokens — 78% in the main loop itself, the rest in subagents that inherited its model because no model was set on the spawn. 9 of 13 plan documents recorded "orchestrator implements directly". Only 4 of 12 sessions that wrote a plan dispatched implementers at all. The wording that allowed it is gone; the agents above exist so the model choice lives in a definition file rather than in whatever prompt gets typed at dispatch time. See `docs/rationale.md`.
