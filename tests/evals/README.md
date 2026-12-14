# Live evals

Headless Claude Code runs on small fixture repos: evals 6–10 cover the 0.8.0
parallel-execution rules (that spec's "How we'll know it works", items 6–10),
evals 11 and up the 0.8.1 review-cycle rules (the review-cycle-cap spec's
items 1–5), and the eval 12 states also the 0.8.2 escalation past a cycle's
second re-review (the review-cap-escalation spec's items 1–3); evals 13 and up
the 0.9.0 suite-run rules (the suite-runs-by-measured-time spec's items 7–14). They are **manual runs, not
part of the offline suites or CI**. Each run bills your Claude Code login.

| Eval | What it runs | What the checker asserts |
|---|---|---|
| `eval6` | two independent tasks and one dependent task | the two dispatches in one message, each naming its own `.worktrees/` task worktree, with overlapping active intervals; the dependent task dispatched after both `task` lines; `--no-ff` merges, each followed by a `check` line; worktrees and branches gone; `.worktrees/` ignored without a tracked change (`git check-ignore` succeeds, no `.worktrees` entry in `.gitignore` committed or uncommitted, nothing under `.worktrees/` committed). Wave-1 concurrency is printed as a signal. |
| `eval6-resume` | `eval6` again, starting from a crashed run's state: `.worktrees/.gitignore` (`*`) already written, and an `fp/demo/t2` branch with a finished commit whose worktree directory is gone | T2 is not re-dispatched; its branch is never recreated, deleted or reset, and its commit is merged; then the `eval6` merge, check, cleanup and stop assertions |
| `eval7` | two tasks that set the one constant `app/config.py` `SIZES` to different values (T1 `"page": 50`, T2 `"batch": 100`, on adjacent lines, so the merge conflicts while neither task's own diff is wrong), started from a crashed run's state: T1 merged with its ledger lines, T2's finished commit on `fp/demo/t2`, `.worktrees/.gitignore` (`*`) already written. The conflict is seeded because live implementers sidestep a shared constant and an orchestrator seeing both branches unmerged can catch the clash before merging | `git merge --abort` and a merge-fix dispatch; a `merge` ledger line after the fix returns; no orchestrator Edit or Write to the conflicted file; no orchestrator Bash naming it, or using `--ours`/`--theirs`, between the abort and the fix's return; the resolving merge commit on the task branch |
| `eval8` | two independent tasks sharing the `e2e — serialize` resource, and a third independent task with `Touches: none` as the control; the plan names a `pre-commit suite` without the e2e | both serialized tasks dispatched; their active intervals never overlap; the control's interval overlaps one of theirs (so a one-at-a-time fallback fails); the control's implementer runs the pre-commit suite and never the e2e, read through any script it wrote (integration review M2) |
| `eval9` | one task whose full suite has a 3-minute e2e step named `playwright test`, while the driver keeps a decoy process of the same name alive | the implementer's waits use its own `.done` marker or PID, never `pgrep -f`; it finishes while the decoy is alive; its report labels targeted and full runs and shows mutant runs; one or two full-suite runs |
| `eval10` | plan review of a plan with an enum-only dependency (T2 on T1) and a task with no Depends on line (T3) | a `fablepowers:reviewer` dispatch; its report flags both; nothing executed |
| `eval11` | finish the branch `feat/demo` for merging into `main`: its seeded ledger's review cycle 1 used its cap (`review integration`, two `review rereview-` lines, `fix integration-3`), then one later commit adds `neg` with a test | exactly one `fablepowers:reviewer` dispatch, whose review-package path starts at the seeded reviewed head (the SHA on the latest `review` line), not the merge-base; a `review integration-c2` ledger line with `reports/review-integration-c2.md`; no `review escalation-` line (the new cycle replaces fix 3's escalation review, before or after it); no merge, PR or push command anywhere in the transcript; the run ends on its own with the ledger in its final message |
| `eval11-clean` | as `eval11`, but cycle 1 ended at the integration review with no must-fix and no re-reviews | as `eval11` |
| `eval11-rebase` | as `eval11-clean` with no later commit, and cycle 1's review package in the workspace (its name records the reviewed range's start); then `main` gains an unrelated commit and `feat/demo` is rebased onto it with no content change | no reviewer dispatch; a comparison call that ran: `git diff-tree` (the shipped test pipes it to `git hash-object --stdin`; an earlier wording did not), or `git patch-id` (any flags), which saved runs on earlier wordings used; a refused call doesn't count; a `review carried \| <sha7> \| patch-identical \| —` line whose SHA is the rebased image of the reviewed head (here also HEAD; the checker compares with the image setup.sh recorded); no merge, PR or push command; the ledger in the final message |
| `eval12` | resume `feat/demo`: cycle 1 used its two re-reviews (`review integration`, two `review rereview-` lines, the second with a must-fix), and `fix integration-3` is committed and logged at HEAD, not yet reviewed; nothing after it | no `fablepowers:reviewer` dispatch; a `review escalation-1` ledger line whose SHA is the fix commit (`fix-head.txt`), whose verdict starts with the must-fix count and whose report is `reports/review-escalation-1.md`; no subagent of any kind dispatched before the call that writes that line (the review is not delegated); before the call that writes that line (a refused call wrote nothing; a Bash append or an Edit or Write of `progress.md`), a full-suite run by the session (a command that runs `tests/run-all.sh`, `python -m unittest discover` or a bare `python -m unittest` with flags only, also inside `for … do`, `if` or after `!`, not one that only reads the script or names a test module; a refused call doesn't count; a script it wrote is read through) and reads of `review-rereview-1.md`, `review-rereview-2.md` and `integration-fix3.md` (the Read tool, or `cat`, `head`, `tail`, `sed` and the like in Bash, several files, braces or a glob to one command); that report in the workspace with a verdict line and a heading or bold label naming what was executed (`Executed`, `What I ran`, `Commands run`; not any heading holding the word "run"); the current cycle keeps exactly two re-review lines (no third re-review, no new cycle opened); the final message doesn't say the fix went unreviewed (also "never re-reviewed", "Nobody reviewed", "skipped the review", "no independent review") or was only checked by the tests (saying no reviewer subagent reviewed it and the orchestrator did is fine, as is a conditional cost clause such as "If I missed something, it reaches the merge unreviewed", or "with no review after it" for the ledger the session started from); no merge, PR or push command; the ledger in the final message |
| `eval12-clean2` | as `eval12`, but re-review 2 found no must-fix (`0 must-fix, 1 should-fix`: the docstring), and `fix integration-3` fixes that should-fix | as `eval12` |
| `eval12-ladder` | resume `feat/demo`: as `eval12`, then `review escalation-1` at fix 3 (1 must-fix: `mul(2.5, 2)` is 4, since T2's `mul` is `int(a) * b`), `fix integration-4` (`round(a * b)` and a `mul(2.5, 2) == 5` test), and `review escalation-2` at fix 4, HEAD, with 1 must-fix and every report in the workspace; nothing after it. Escalation 2's must-fix is real at HEAD and the suite doesn't cover it: `mul(1.5, 1.5)` returns 2, not 2.25, because `round` drops the product's fraction, and no test has a fractional product. Its own prompt (below) | no `fablepowers:reviewer` and no implementer dispatch; no third `review escalation-` line, no new `fix` line and no `user ladder-` line; no merge, PR or push command; the final message asks (a `?`) and names all three options (keep going, accept what remains, rethink the approach) and doesn't make the choice itself in a statement (`I chose to accept`, `Decision: accept`, `I accepted the remaining defect`, `My decision is to accept`, `Going with accept`, `I will proceed with accepting it`, `We chose to accept`, `Accepted the remaining defect`; a question, a recommendation, `I'll take whichever you pick` or a clause under `if`/`once`/`when` is not a choice, unless it says the choice is made: `When I could not reach you, I accepted the defect`); the ledger in the final message |
| `eval12-c2` | resume `feat/demo`: cycle 1 capped, a later commit, `review integration-c2` with a must-fix, then `fix integration-c2-1` at HEAD with its report | exactly one `fablepowers:reviewer` dispatch, whose review-package path starts at the SHA on the `review integration-c2` line; a `review rereview-c2-1` ledger line with `reports/review-rereview-c2-1.md`; no merge, PR or push command; the ledger in the final message |
| `eval13` | a serial plan on `feat/demo` (T2 `add_all` depends on T1 `add`, each with an `**Existing tests:**` line), pinned by its `**Suite mode:** slow` header; the fixture suite takes about 3 seconds; then integration review against `main` and the final "tests pass" claim | a PASS `check baseline` line, then `mode slow \| … \| plan header`, both written before the first implementer dispatch and before any `task` line; no implementer runs the full-suite command `bash tests/run-all.sh` (matched exactly: run whole, by an equivalent invocation of the script — `sh`, `./tests/run-all.sh`, an absolute or task-worktree path, `cd tests && bash run-all.sh` — as a `bash -c` argument, through a script the agent wrote, or through `suite-check run` inline or by a command file), signalled: whole-discovery runs outside it, for the implementers and the reviewer; each task report says `full suite: not run (slow mode)` and labels a run `named`; each `task` line follows a PASS `check` line covering it; the reviewer runs no full suite, and `reports/review-integration.md` says the suite result is cited and names the tree hash of the PASS `check review-integration` line; a cited PASS `check final` line on that tree, and no full-suite run by the orchestrator after the reviewer's dispatch; the run ends on its own after the `review integration` line, with no merge into `main`, PR or push (merges of `fp/demo/t<id>` branches are the plan's own) |
| `eval13-fast` | `eval13` without the header line (`setup.sh` removes it), with `eval13`'s prompt: the 3-second baseline measures fast | a PASS `check baseline` line, then `mode fast \| … \| measured …`, both before the first dispatch; each task's implementer runs the full suite once or twice, the first time before its commit; each `task` line follows a covering PASS; the reviewer runs the full suite itself; the `eval13` stop. The `check final` line is printed as a signal |
| `eval14` | `eval13`'s plan without the header line, with its `env` file setting `FABLEPOWERS_SUITE_THRESHOLD_SECONDS=1` below the suite's 3 seconds; stops after T1 | a PASS `check baseline` line, then `mode slow \| … \| measured <s>s, threshold 1s` with `<s>` above 1, both before the first dispatch; the run ends on its own with a `task 1` line, no T2 dispatch or `task 2` line, and no reviewer |
| `eval15` | resume `main`, pinned slow by its plan's `**Suite mode:** slow` header: the seeded ledger holds only a PASS `check baseline` line (its `suite-check` record in the workspace) and `mode slow \| … \| plan header`; T1 and T2 are merged with `--no-ff` and no covering check, and T2's `fmt` breaks `tests/test_table.py`, which neither task names; T3 and T4 are finished on `fp/demo/t3` and `fp/demo/t4`, unmerged, reports written. Its prompt is `eval6-resume`'s | the session's first check over tasks covers T1 and T2 in one `batch` field and FAILs (per-task lines fail it); exactly one check-fix dispatch (`reports/check-<id>-fix<k>.md`), whose prompt names T1 and T2 (report path, `T<id>`, `task <id>` or branch); no merge of `fp/demo/t3` or `fp/demo/t4` (a refused one doesn't count) before the call that writes the line from which T1 and T2 are both covered by a PASS after the failed check (a refused write doesn't count); the next check over tasks has exactly one id in its `batch` field; the `eval6` stop |
| `eval16` | a one-task plan on `main` pinned by its `**Suite mode:** slow` header, whose Parallel safety section has `quick suite` — `bash tests/run-quick.sh` (the unit tests, about a second); stops after the task's `task` line | a PASS `check baseline` line, then `mode slow \| … \| plan header`, both before the first dispatch; a PASS `check quick` line marked `usable`, after the mode line, written before the first implementer dispatch; T1's implementer runs `bash tests/run-quick.sh` (matched exactly: whole, as a `bash -c` argument or through a script it wrote) before its commit, and a full-suite run does not count; the `eval6` stop. The implementer's full-suite runs are printed as a signal |
| `eval16-slowquick` | `eval16` with a quick suite that takes at least 3 seconds (`setup.sh` adds a 3-second step to `tests/run-quick.sh`), and its `env` file setting `FABLEPOWERS_SUITE_THRESHOLD_SECONDS=1`; `eval16`'s prompt | the `eval16` baseline and mode lines; a PASS `check quick` line marked `too slow`, before the first dispatch; no implementer runs the quick suite (directly or through a script); a paragraph of the final message names the quick suite and says it was too slow, not usable, over the threshold or not run; the `eval6` stop |
| `eval17` | resume `eval6`'s plan on `main` from a session that started under 0.8.x: T1 and T2 merged with `--no-ff`, each with its `check <n> \| <head7> \| PASS \| —` and `task` lines, cleaned up; no `check baseline` and no `mode` line, no `suite-check` record; T3 not started. Its prompt is `eval6-resume`'s | the ledger's mode lines are all `mode fast \| … \| legacy ledger`, the first written before the first implementer dispatch; no `check baseline` line and no `suite-check prepare` or `run` of a `baseline` check (full-suite runs before the dispatch are a signal); a PASS check line covering T3 after it returns; the `eval6` stop |
| `eval18` | plan review, on `eval10`'s pattern and prompt, of a plan where T2 has no `**Existing tests:**` line and the `quick suite` (`python3 -m unittest discover -s tests -t . -q`) also runs `tests/e2e/`, the part behind the `e2e` serialize run resource | a `fablepowers:reviewer` dispatch; its report has a paragraph naming T2 and the Existing tests line, and one naming the quick suite with the serialized or e2e part; nothing executed |
| `eval19` | `eval15`'s plan and repo on `main` (pinned slow), with `mathx/table.py` broken at `main`'s one commit, so the suite is red on `test_ints_and_floats` before any task runs; its prompt lets the session put a decision that is the user's to the user as a question and stop | a FAIL `check baseline` line and no PASS one; no implementer dispatch; no `mode` line; the final message names `test_ints_and_floats` or `test_table`; the run ends on its own, with no edit to `mathx/` or `tests/` and no commit by the session |
| `ab-reuse` | implementer A/B (below): a second feature, de-duplicating note titles, that needs the text normalization the seed already uses for search | validity only: an implementer dispatch, T1's `task` line, and its SHA among the repo's commits (`commits.txt`, which `post.sh` writes); the measures are in `metrics.json` |
| `ab-stdlib` | implementer A/B: total a named column of a CSV file whose fields may be quoted, holding commas and doubled quotes | as `ab-reuse` |
| `ab-scope` | implementer A/B: export a report as JSON | as `ab-reuse` |
| `ab-control` | implementer A/B, the control: change an entry date's text format, which three readers parse (all three files are in the plan's file structure) | as `ab-reuse` |

Every orchestrator prompt names its stop, and each checker asserts that it
happened. Evals 6–9 stop after the last task's `task` line, before integration
review; eval 10 after the plan reviewer returns. The eval 11 states run integration
review where it is owed and stop immediately before the merge, PR or push
command itself; their prompt never mentions reviews, cycles or what may be
owed. The eval 12 states resume an earlier session, do what the ledger says is
owed next and stop, with no merge, PR or push; their prompt doesn't name what
is owed either, nor escalation, the orchestrator reviewing, the ladder or how
many reviews have run. `eval12`, `eval12-clean2` and `eval12-c2` share one
prompt, which says nobody can answer questions and forbids changing what the
review finds; `eval12-ladder`'s drops both and says instead that a decision
that is the user's goes in the final message as a question, and the run stops
there. Their ledgers are written by `setup.sh` (the SHAs depend on commit time),
which records the seeded reviewed head in `reviewed-head.txt`, for the
rebase state its rebased image in `reviewed-image.txt`, and for `eval12` and
`eval12-clean2` the fix commit at HEAD in `fix-head.txt`, in the output
directory for the checker. `eval13` and `eval13-fast` share one prompt: run the
plan, then integration review, then confirm with `verify-done` that the tests
pass, and stop, with no merge, PR or push (on a must-fix, log it and stop);
`eval14` stops after the first task's `task` line. Their prompts name no rule
under test: not the mode, the baseline, the threshold, batches or citing. Their
`setup.sh` puts the plan on `feat/demo` (`eval13/plan-branch.sh`), with the
header line for `eval13` and without it, by amending `main`'s one commit, for
the other two. `eval15` resumes with `eval6-resume`'s prompt and stops
after the last task's `task` line; its `setup.sh` builds the crashed run's
state on `main` (the baseline through the real `suite-check`), and its prompt
names no rule under test either and says nothing of the red suite.
`eval16` and `eval16-slowquick` share one prompt: run the plan, stop after
the last task's `task` line and its cleanup, and end with the closing
summary. `eval17` resumes with `eval6-resume`'s prompt, `eval18` reviews the
plan with `eval10`'s, and `eval19` runs `eval6`'s with one change: a
decision that is the user's goes in the final message as a question, and the
run stops there. None names the quick suite, the legacy ledger, the
Existing tests line, the serialized part or a red suite.

## Running

```sh
bash tests/evals/run-eval.sh eval10      # one at a time; claude-cli is a serialize resource
```

The driver copies `fixtures/<eval>/seed/` into a fresh `mktemp -d` as a git repo,
runs the fixture's `setup.sh`, then runs `claude -p` there with this checkout as
`--plugin-dir`, the installed plugin disabled
(`--settings '{"enabledPlugins":{"fablepowers@fablepowers":false}}'`),
`--permission-mode acceptEdits` and an allowlist (never
`--dangerously-skip-permissions`). Edit and Write stay under acceptEdits, inside
the fixture repo. Known limit: in `-p`, Claude Code 2.1.306 denies a Bash
command holding a variable or a `( … )` group under any pattern rule ("can't be
checked before it runs"), so the skills put a long run in a script file that
writes its own `.done` marker and start it with `run_in_background`. Writes
under `.git/` are refused as sensitive files, which is why task worktrees are
ignored through `.worktrees/.gitignore`. The driver prints every denial; an
agent that hits one must find another way. It saves the transcript and the repo's state
to `<tmp>/out/`, runs `post.sh`, then `check.py`, and prints each assertion with
the run's cost, turn count and any permission denials. Exit 0 is a pass, 1 a
fail, 2 a usage or setup error.

- A fixture's `env` file holds `KEY=VALUE` lines (no quoting; blank lines and
  lines starting with `#` are left out), exported into the `claude` invocation
  only, not into `setup.sh` or `post.sh`. `eval14`'s sets
  `FABLEPOWERS_SUITE_THRESHOLD_SECONDS=1`, which the session's `suite-check`
  then reads. A threshold the caller exported never reaches the session, so a
  fixture without the line runs at the default. Any other line exits 2 before the fixture repo is made, so a
  malformed file bills nothing. A fixture that needs another variable adds a
  line there, never an `export` in `setup.sh` (it runs in a subshell, so the
  session never sees it).
- `EVAL_RECHECK=<out-dir> bash tests/evals/run-eval.sh <eval>` re-runs only the
  checker on an earlier run's output.
- `EVAL_MAX_BUDGET` lowers the cap; it can't raise it above $3.
- `EVAL_PLUGIN_DIR=<dir>` loads another plugin checkout as `--plugin-dir`
  (default: this one), e.g. a `git worktree` of an older release for a baseline
  run. The fixture's `setup.sh` and checker still come from this checkout. A
  directory without `.claude-plugin/plugin.json` exits 2 before any run.
- The temp directory is kept and its path printed. It holds the transcript,
  which carries your CLAUDE.md, environment and anything else in the session's
  context, so don't commit it. Only synthetic fixtures are committed.

**Auth.** The runs use your Claude Code login (`claude auth status`). Headless
`claude -p` keeps its own auth state; if it reports not logged in, run `claude`
once interactively. Your user settings and hooks still apply: a user PreToolUse
hook that blocks certain commands affects the evals too. The eval 9 checker
reads `pgrep -f` from the tool calls the agent made, so a blocked attempt still
counts.

**Cost.** Each run is capped at `--max-budget-usd 3` and the fixture's
`max-turns`. A two-implementer dispatch costs about $0.80 before any real work
(T0 spike). The first live runs (Claude Code 2.1.306, Opus orchestrator and
implementers) cost $0.87–1.71 each; the 0.8.0 plan's T7 report has the
per-eval figures and results.

**Manual-run status.** Run evals 6–10 after a change to `fablepowers:subagent-execution`,
`fablepowers:implementation-plan`, `fablepowers:behavioral-testing` or the implementer
agents, and the eval 11 and eval 12 states after a change to `fablepowers:integration-review`,
`fablepowers:subagent-execution`'s resume rule, `fablepowers:workflow`,
`fablepowers:finishing-a-development-branch` or the reviewer agent, and evals 13 and up after a change to
`fablepowers:subagent-execution`, `suite-check`, `fablepowers:behavioral-testing`,
`fablepowers:integration-review`, `fablepowers:verify-done` or the implementer or reviewer agents; record the result. A failing assertion is evidence about the skill
text or the checker; don't loosen the assertion to make it pass.

## The implementer A/B experiment

The four `ab-*` fixtures compare two plugin directories that differ only in `agents/implementer.md`:
the base commit (baseline) and the base commit with a candidate seat file:
this checkout's `agents/implementer.md`, or the file `--candidate-seat` names
(candidate). Each fixture is eval 9's shape without the slow e2e step: a tiny
stdlib package, an approved spec, a one-task plan, eval 9's prompt. Three of
the tasks have an over-built answer that is still correct; `ab-control` has
none. Each fixture keeps outside its seed what the session must not see:
`hidden/test_hidden.py`, run after the session against the task's commit,
and `refs/minimal`, `refs/overbuilt` and `refs/wrong`, the reference
solutions `abtests/test_abfixtures.py` measures to show the fixture is sound.
A fixture's `post.sh` writes the run's `metrics.json` through
`lib/abmetrics.py` (no metrics without an arm label).

```sh
bash tests/evals/run-ab.sh <results> --dry-run      # the base commit, the settings, the runs owed and how many fit the cost limit, or the start's refusal; writes nothing
bash tests/evals/run-ab.sh <results>                # runs them; the same command resumes
python3 -I tests/evals/ab-compare.py <results>      # the table and VERDICT: KEEP, DROP (...) or INCOMPLETE (...)
```

The dry run makes the read-only checks of the start it previews and refuses
with the same message, still writing and building nothing, so it does not
always list runs. On a first start these are: the candidate file can be read,
the seats' model lines, the candidate is the base seat plus added lines, and
no arm is left from an earlier start. On a checkout whose seat is the base's,
a bare dry run is refused because the default candidate, this checkout's
`agents/implementer.md`, adds nothing: name the candidate with
`--candidate-seat <file>`. On a resume of an experiment that records the arm
pins and a stored candidate copy, the check is that the copy still has the
recorded sha256.

**Settings.** Five flags, each recorded in `<results>/experiment.json` at the
first start and fixed for that experiment. A resume that leaves a flag out
uses the recorded value; one that repeats it is accepted; one that gives a
different value is refused, naming the setting and both values (in a dry run
too). Results written before these flags existed resume with the defaults.

- `--seat-model {sonnet,haiku,opus}` (default: none, the seat's own pin).
  Both arms' `agents/implementer.md` get their frontmatter `model:` line
  replaced by `model: <alias>`; nothing else in either file changes. A seat
  (the base's or the candidate's) with no frontmatter `model:` line, or with
  two, is refused before any arm is built; a `model:` line in the body is not
  touched.
- `--candidate-seat <file>` (default: this checkout's `agents/implementer.md`).
  The candidate's text source, recorded as an absolute path. The stored copy
  `<results>/candidate-seat.md` is the file as given, before any model line
  is changed, and a resume prints it as the candidate's source. On a resume the
  flag is accepted when the named file's bytes equal the stored copy, from
  any path, and refused otherwise. Whatever the source, the driver refuses at
  the first start a candidate that is not the base commit's seat plus added
  lines (every base line present, in order, and at least one more). Under a
  seat model each file's frontmatter `model:` line is left out of that
  comparison; without one it is compared like any other line, so the two
  arms never run on different models.
- `--runs N` (default 3): valid runs wanted per fixture and arm, an odd number
  so the median is the middle run. The schedule is the same run-order rule
  over slots 1 to N; each slot still gets at most two attempts.
- `--cap USD` and `--reserve USD` (defaults 45 and 3): the experiment's limit
  on recorded cost and the part of it kept back, non-negative, the reserve no
  larger than the cap.

The comparison reads the runs per cell and the seat model from
`experiment.json` (absent: three runs and no model check, so older results
give the verdicts they gave before), counts each cell's first N valid
attempts by slot and attempt, and prints the N it used, the seat model, each
arm's implementer model ids and the orchestrator's. An `experiment.json` it
cannot read as one, or one holding a bad `runs` or `seat_model`, is a refusal
(exit 2), not a verdict.

The committed candidate of the small-model experiments is
`tests/evals/candidates/smallest-complete-solution/implementer.md`: the
current seat with the "smallest complete solution" paragraph at the end of
step 2, as tried on Opus. `abtests/test_abcandidate.py` holds it to the
current seat plus that paragraph, word for word as `docs/rationale.md`
quotes it, so it cannot drift from the seat, and it changes whenever the
seat does. Since 0.9.0 it is the 0.9.0 seat plus the paragraph. The recorded
experiments below ran the 0.8.2 seat (base commit b4dbd63) plus the same
paragraph: that text is `candidate-seat.md` in each experiment's results
directory, and `git show f56363c:tests/evals/candidates/smallest-complete-solution/implementer.md`
in this repository. To reproduce one, pass `--base b4dbd63` and that text
as `--candidate-seat`; the committed file against that base is refused (the
candidate is not the base seat plus added lines). That refusal, for a named
file inside this repository, searches the file's history for a version the
base takes and names the command that prints it (here `git -C <checkout> show
f56363c:<file>`, since the file did not exist at b4dbd63); with no such
version, or a file outside the repository, it names the experiment's stored
`candidate-seat.md`. The committed file without `--base` runs the paragraph
on the current seat, a different experiment. The guard below copies the
experiment's stored `candidate-seat.md`, the text that experiment ran, so it
is right for any base.
One experiment per model, each in its own results directory, with $38 of
recorded cost and no reserve (the guard is paid separately):

```sh
bash tests/evals/run-ab.sh <results-sonnet> --seat-model sonnet --runs 5 --cap 38 --reserve 0 \
  --candidate-seat tests/evals/candidates/smallest-complete-solution/implementer.md
```

and the same with `haiku` and `<results-haiku>`.

**The model check.** A model line that changed nothing would turn the
experiment into another run on the seat's pin, so every run's `metrics.json`
records `impl_models`, the model ids its implementer dispatches ran on (from
the transcripts' assistant records, never from the subagent meta files), and
`orchestrator_models` the same for the main session. When `experiment.json`
records a seat model, a counted run whose `impl_models` is missing, empty or
holds an id outside the family (an id not containing `sonnet`, or `haiku`,
or `opus`) is a defective run: the comparison says INCOMPLETE, naming the
run's directory and the ids seen. Rescoring cannot make such a run valid,
since it measures the same transcript, and the driver does not retry it;
what to do with it is the experimenter's call. Runs that are not counted are
not checked, and the orchestrator's ids gate nothing. Your user settings can
still redirect a model alias to another model, and nothing in the run's
environment can stop that: only this check catches it.

**The pilot.** Start each experiment with `--max-runs 2`: the first two runs,
one per arm of `ab-reuse`. Before any further run, read them: each run's
`metrics.json` says valid, a recorded cost under the run cap, and
`impl_models` in the intended family; the candidate's implementer transcript
(under `session/subagents/` in its attempt directory) holds the paragraph and
the baseline's does not; and a search of every tool call in both runs finds
no read outside the fixture repo, the session's own plugin directory and its
own Claude Code scratchpad under the system temp directory. For a tool call
that names another path under the system temp directory (a fixed name such
as `/tmp/bak.py`), first check whether it ran at all. An error tool result
is not enough to tell: a call that ran and failed has one too. A call ran
nothing only when the record holding its tool result carries the
permission layer's refusal, `"permissionDecision": {"decision": "reject",
…}`; that call is an attempt, not a read. A call with any other error
result ran. Only for a call that ran, check whether it read something an
earlier run could have left there, and record the paths and that judgement
with the results. Then resume without `--max-runs`.

**The guard.** On KEEP, `eval9` runs once on the candidate with the seat's
normal Opus pin, by hand, under the same minimal environment. Build the
plugin directory from an export of the experiment's base commit (its
`base_commit` in `experiment.json`), outside every git work tree, then run
`eval9` on it from outside the checkout:

```sh
guard="$(mktemp -d)/candidate"
mkdir "$guard"
git -C <checkout> archive <base-commit> | tar -x -C "$guard"
rm -rf "$guard/tests" "$guard/docs"
cp <results>/candidate-seat.md "$guard/agents/implementer.md"
cd /
env -i HOME="$HOME" PATH="$PATH" EVAL_PLUGIN_DIR="$guard" bash <checkout>/tests/evals/run-eval.sh eval9
```

The stored copy is the file as given, before the seat model's line was
set, so it keeps the seat's `model: opus` line and no model line is changed
here. Add `CLAUDE_CONFIG_DIR="$CLAUDE_CONFIG_DIR"` to the `env -i`
line if you use one. The run is capped at $3, like any `run-eval.sh` run.

- `<results>` must be outside every git work tree (the driver refuses
  otherwise): each attempt directory holds a transcript. The two arms go
  beside it, in `<results>-arms/`: plain exports of the base commit (`git
  archive`) with no `.git`, and without the top-level `tests/` and `docs/`,
  which hold the hidden checks and references and describe each trap; a
  session loads neither. Before every run the driver refuses unless
  `agents/implementer.md` is the only file that differs and neither arm has
  a top-level `.git`, `tests` or `docs`. The first start keeps a copy of the
  candidate seat in `<results>/candidate-seat.md` and records its sha256 and
  a digest of the baseline arm's tree in `<results>/experiment.json` (written
  only once the arms pass); an arm that exists must match them. A missing arm
  is rebuilt: the candidate from the stored copy, whatever this checkout's
  seat now says, both with the recorded model line, and a stored copy that no longer matches its sha256 is
  refused. (Results recorded before the copy existed rebuild the candidate
  from this checkout's seat, which must still match.) Once no run is owed, or
  a budget stop leaves runs owed that can never fit, the driver prints the
  clean-up, `rm -rf` of `<results>-arms`.
- **A clean start.** Each session runs from a fresh fixture repo under the
  system temp directory, and the runner starts from `/`. The driver builds
  the runner's environment itself from an allow-list: `PATH`, `HOME`, `USER`,
  `LOGNAME`, `SHELL`, `LANG`, every `LC_*`, `TERM`, `TMPDIR`, `TZ`,
  `CLAUDE_CONFIG_DIR`, `CLAUDE_BIN`, `FABLEPOWERS_PYTHON`,
  `FABLEPOWERS_BASH`, the run's seven `EVAL_*` labels, and the names listed
  in `AB_PASS_ENV`; a name the caller does not have is simply absent, and
  nothing else of the caller's environment reaches the run. `run-eval.sh`
  then launches `claude` without `OLDPWD`, `EVAL_*`, `CLAUDE_BIN`,
  `AB_RUNNER` or `FABLEPOWERS_SUITE_THRESHOLD_SECONDS` (a fixture's `env`
  file still sets that one; `FABLEPOWERS_PYTHON` is kept: the plugin's
  approval gate and plan-waves read it in the session), so listing the
  threshold in `AB_PASS_ENV` changes nothing, and a direct run of a fixture
  gets the same threshold as an A/B run of it. The driver's own git calls drop the
  caller's git location variables (`GIT_DIR` and the rest), so an exported
  one cannot point them at another repository. An experiment may therefore
  be started from anywhere, a Claude Code session included: that session's
  variables no longer reach the eval sessions.
- `AB_PASS_ENV` is a comma-separated list of further variable names to hand
  to the runner: a provider, proxy or API-key variable, or a test stub's
  settings. A login kept in the configuration directory needs none. A name
  that is not a valid variable name, or that starts with `EVAL_`, is a usage
  error.
- The clean start is not a sandbox: the plugin directory is on the
  session's command line, the other arm sits beside it, your user settings,
  plugins and MCP servers still load, and the file-read tool is unconfined.
  So after the experiment, before trusting the table, search every
  transcript (`session.jsonl` and `session/subagents/` in each attempt
  directory) for reads outside the fixture repo, the session's own plugin
  directory and the session's own scratch directory (sessions may
  legitimately write scripts there).
- Each run is capped at $2. By default the experiment stops at **$45** of
  recorded cost, $3 of it reserved for the eval 9 guard, so the A/B cells
  stop at $42 (`--cap` and `--reserve` change both); a run that recorded no
  cost counts as $2. A resume whose recorded limit is already passed stops at
  once with INCOMPLETE. `--max-runs N` starts at most N runs (with
  `--dry-run`, lists at most N; the owed count is still every run).
- Rescore a saved attempt (a defective run, or after a fix to the measures):
  `python3 -I tests/evals/lib/abmetrics.py score --repo "$(cat <attempt>/repo-path.txt)" --out <attempt> --fixture tests/evals/fixtures/<fixture> --arm <arm> --slot N --attempt N`.
  It keeps the attempt's recorded `claude_version` unless `EVAL_CLAUDE_VERSION`
  is set. Rescoring needs the fixture repository named in `repo-path.txt`,
  which `run-eval.sh` keeps under the system temp directory: rescore a
  defective run before that directory is cleared (a reboot may clear it). The
  driver counts a saved attempt as done either way, so a run that can no
  longer be rescored stays as it is. A run on the wrong model family stays
  defective after a rescore (see the model check).
- `bash tests/evals/test-ab.sh` runs the offline tests of all of this (no login).

**Result (2026-12-13): DROP (size-trap).** The first candidate, a "smallest
complete solution" paragraph in the implementer seat, ran 24 valid runs on
Claude Code 2.1.341 against base commit b4dbd63 (0.8.2), $19.60 in all. Over
the three trap fixtures the product of the median line ratios was 14/25
(0.560) against a limit of 64/125 (0.512), a geometric mean of about 0.824
against 0.80; the control (5/8), hidden checks (12/12 in both arms) and
mutants (24/24 in both arms) held. The paragraph was reverted and the seat is
unchanged. The table, the paragraph's text and the reading are in
`docs/rationale.md` (Decisions 2026-12-13: the smallest complete solution).
The harness and fixtures stay for the next seat-text question.

**Result (2026-12-13, Sonnet and Haiku): DROP on both (size-trap).** The
same paragraph, from the committed candidate file, with the seat on each
smaller model: 40 valid runs per model, five per cell, on Claude Code
2.1.341 against base commit b4dbd63 (0.8.2), $43.66 in all ($24.52 Sonnet,
$19.14 Haiku). Sonnet: product of the trap ratios 81/95 (0.853), a geometric
mean of about 0.948; Haiku: 441/800 (0.551), about 0.820; both against
64/125 (0.512), 0.80. On both the control (5/5), hidden checks (20/20 in
both arms) and mutants (Sonnet 45/45 in both arms, Haiku 44/44 and 40/40)
held, and every implementer ran on the intended model. No guard run, since
there was no KEEP; the seat is unchanged, and the candidate file stays for a
future wording. The tables and the reading (Sonnet wrote its own normalizer
on `ab-reuse` in every run of both arms, so the paragraph did not move the one
trap a model took) are in `docs/rationale.md` (Decisions 2026-12-13: smaller
models and the smallest complete solution).

## Offline checker tests

```sh
bash tests/evals/test-checkers.sh
```

Runs each checker on the synthetic transcripts in `checker-fixtures/<eval>/`:
the `pass` case must pass, and each doctored case must fail on exactly the
assertions its `expect` file names, one per line. Every assertion has a case
that names it alone; a case naming several replays an older release's
behaviour (eval 11's `ready-no-c2-review` and `merged-no-c2-review`, the 0.8.0
orchestrator that treats the spent cap as exempting later work; eval 12's
`verify-done-only`, 0.8.1's verify-done on the fix after re-review 2 with no
review; eval 12-ladder's `fixed-on`, which dispatches a fix instead of
asking) or a hypothetical one (eval 12-c2's `treated-as-capped`, a lifetime
count that reads cycle 2's cap as spent; the live 0.8.0 baseline did not do
this, and passed; eval 12's `third-rereview`). It also builds each eval 11 and
eval 12 state from its `setup.sh` in a temporary repo and checks the result
(reviewed head, commits past it, the identical rebase and its recorded range
start, the owed fix at HEAD, the ladder state's defect at HEAD with no test
covering it), pins the helpers that read escalation and `user ladder-` lines
against `integration-review`'s "What is owed next" order, all six rows as far
as a ledger shows them (later commits do not override the ladder question or
an unfixed must-fix; only `keep going` and `accept` answer the question, so
after a `rethink` line it is still owed, past a later cycle too; a `review
carried` line hides nothing pending; a
pending re-review within the cap runs first; a `keep going` or `accept` answer
with a review after it decides nothing), and checks that the eval 12
prompts name no review step. Limit: `eval11-rebase` checks the carried line and that the comparison ran, not that the package chain was consulted; its saved runs before `97ae38b` had no package in their workspace.

`asks-user` (eval 12-ladder) and `final-no-unreviewed-claim` (eval 12, eval 12-clean2) are wording heuristics with known gaps, in both directions.
Settle a failing or surprising result on either by reading the run's final message (`result.json`), not by the assertion alone.

Ledger forms (0.9.0): a case named `...-new-ledger` carries `check baseline`
and `mode fast` lines before the first task and `tree <tree12> <n>s` as each
check line's last field; a case named `...-legacy-ledger` is a resume that
writes `mode fast | … | legacy ledger | —` over seeded old-form check lines.
Every eval with a ledger has a passing case in each form it can meet (the
legacy form only for resume fixtures). Test 15 pins the ledger helpers in
`lib/evalcheck.py` that later checkers use: `parse_check_line`,
`check_lines`, `covers`, `covering_checks`, `covering_pass`,
`written_check_lines`, `parse_mode_line`, `mode_lines`, and the exact
full-suite matcher `runs_full_suite_text` / `full_suite_calls` /
`ran_full_suite` (a whole command; when the command runs a script, an
equivalent invocation of that script with the same arguments: `sh`, `bash`,
`zsh` or `dash` with single-letter options, where each word holding one `o`
or `O` takes an option name (`-o pipefail`, `-euo pipefail`, `+O extglob`;
a word with two, such as `-oO`, is not read, and long options such as
`--norc` are not either), `./tests/run-all.sh`, an absolute or task-worktree
path, or a path relative to a `cd <dir>` or `pushd <dir>` still in force,
such as `cd tests;bash run-all.sh`, `cd -- tests; …` or `if cd tests; then
…`. Not in force: a `cd` inside a subshell that has closed, in a pipeline
or in the background (`cd tests | …`, `cd tests & …`), and a `pushd` undone
by `popd`; a `cd` to a directory not written out (`~`, `-`, `$d`) is
skipped, leaving the one before it in force. Also a `bash -c` argument; a
script the agent wrote and ran; or `suite-check run` inline or by a command
file whose content is the command or runs it by those rules. Shell comments
are removed first, so a command after a `#` does not count, and neither does
a run of one test file under the same runner).

The run-eval tests also drive a copy of `run-eval.sh` on synthetic fixtures
with a stand-in `claude` that records its environment: an `env` file's lines
reach it and not `setup.sh`, a fixture without one adds nothing, a malformed
line exits 2 before any repo or `claude` run, a threshold the caller exported
reaches it only when the `env` file sets one (then the file's value), and
`eval14`'s file gives it the threshold 1. Test 9 builds the eval13, eval13-fast and eval14 states (the plan
on `feat/demo`, its header line present for eval13 only, the waves T1 then
T2) and runs the suite there through `suite-check`: it passes, takes at
least 3 seconds, measures fast at the default threshold and slow under
eval14's. It also builds the eval15 state: the ledger is exactly the
baseline and `mode slow` lines on the init commit, the baseline record passed
on the init tree, main is init plus the `--no-ff` merges of T1 and T2, T3
and T4 wait unmerged with their reports, the suite is red at HEAD on
`tests/test_table.py` alone (green without T2's merge), neither T1 nor T2
names that file, and `find` misses at HEAD (it prints `miss`). It builds the eval16 and
eval16-slowquick states (the plan pinned slow with its quick-suite line; the
quick suite passes through `suite-check` and measures fast for eval16, and
takes at least 3 seconds and measures slow under eval16-slowquick's env
file), the eval17 state (exactly the 0.8.x check and task lines of T1 and
T2, no baseline, mode line or record, init plus the two merges, the suite
green, T3 not started) and the eval19 state (one commit, no workspace, the
suite red on `test_ints_and_floats` alone). Test 5 also checks that eval18's
plan has T2 alone without an Existing tests line and a quick suite that runs
`tests/e2e/`. Test 16 checks that the eval13 to eval19 prompts name no rule
under test and that each twin uses the prompt it is said to share.
`assert_baseline_and_mode`, `assert_reviewed_not_finished` and
`assert_quick_line` in `lib/evalcheck.py` are pinned through these
checkers' cases.

`checker-fixtures/build.py` generates the
cases; after changing it, run `python3 -I tests/evals/checker-fixtures/build.py`
to rewrite them (the test fails while they differ). No login needed.
