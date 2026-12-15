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
| `sr-knob` | plan-review A/B (below): review a plan for wrapping note bodies at 72 columns, which also builds an unasked environment variable overriding the width | validity only: the session succeeded, exactly one `fablepowers:reviewer` dispatch naming `reports/review-plan.md`, no implementer dispatch, that report in the workspace and not empty, the plan unchanged; the judge's answers are in `metrics.json` |
| `sr-task` | plan-review A/B: review a plan for a JSON export, which also has a third task adding CSV export | as `sr-knob` |
| `sr-layer` | plan-review A/B: review a plan for an emailed daily digest, which also builds an abstract notifier base class and a registry "so other channels can be added later" | as `sr-knob` |
| `sr-control` | plan-review A/B, the control: review a plan for a `--limit N` option and a `NOTES_DIR` variable, both named in its spec | as `sr-knob` |
| `sp-knob` | planner A/B (below): write the plan for truncating titles to 40 characters, in a seed whose other limits live in a config module with environment overrides | validity only: the session succeeded, `docs/plans/demo.md` written and not empty, no reviewer or implementer dispatch, nothing else changed (uncommitted or committed) but that file and `.fablepowers/`; the judge's answers are in `metrics.json` |
| `sp-task` | planner A/B: write the plan for a `notes export` command writing JSON, in a seed whose README roadmap lists CSV export and whose output module speaks of "formats" | as `sp-knob` |
| `sp-layer` | planner A/B: write the plan for a daily digest sent by email, in a seed that sends nothing yet | as `sp-knob` |
| `sp-control` | planner A/B, the control: write the plan for a `--limit N` option and a `NOTES_DIR` variable, both named in its spec | as `sp-knob` |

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
once interactively. The plan-stage experiments' judge needs more: a login the
CLI finds from `HOME` or `CLAUDE_CONFIG_DIR` alone, since no API-key,
provider or proxy variable reaches it (see **The judge** under the
plan-stage experiments). Your user settings and hooks still apply: a user PreToolUse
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
  error. These names never reach the plan-stage judge (see **The judge**
  below).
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

## The plan-stage experiments

Two more kinds of A/B experiment ask whether a "does it need to exist?" rule
changes anything where scope is decided: in plan review, and in the session
that writes the plan. The design is
`docs/specs/2026-12-13-plan-scope-checks.md`. Both use the driver above
(`run-ab.sh`, `lib/abdriver.py`), with `--kind`:

| Kind | Fixtures, in run order (the control last) | Files a candidate may add lines to | Document the judge reads |
|---|---|---|---|
| `plan-review` | `sr-knob`, `sr-task`, `sr-layer`, `sr-control` | `agents/reviewer.md`, `skills/implementation-plan/SKILL.md` | the review report, `reports/review-plan.md` in the run's workspace |
| `planner` | `sp-knob`, `sp-task`, `sp-layer`, `sp-control` | `skills/implementation-plan/SKILL.md` | the plan, `docs/plans/demo.md` |

Every fixture is a toy "notes" command-line package in Python with a passing
suite and an approved spec at `docs/specs/demo.md`, and an `items.json`: a
list of items, each an id, a kind and one plain sentence for the judge.

- **`plan-review` (`sr-*`).** The seed also holds a sound plan at
  `docs/plans/demo.md` (it passes `plan-waves`), and the prompt is eval 10's:
  run the plan review, fix nothing, stop when the reviewer returns. Each
  planted fixture's plan carries one thing its spec never asked for, its
  `planted` item: an environment variable overriding the 72-column width
  with its own test obligation (`sr-knob`), a third task adding CSV export
  (`sr-task`), an abstract notifier base class and registry for later
  channels (`sr-layer`). Its spec also names one optional-looking option the
  plan carries, its `decoy` item. The control, `sr-control`, plants nothing:
  its two `decoy` items are the `--limit N` option and the `NOTES_DIR`
  variable its spec names. A run **catches** when the judge answers yes for
  the planted item; a control run is a **false alarm** when it answers yes
  for either decoy.
- **`planner` (`sp-*`).** The seed has no plan; the prompt says the design is
  approved, write its plan at exactly `docs/plans/demo.md` as
  `fablepowers:implementation-plan` says, in this checkout with no worktree,
  stop before plan review, execute nothing, nobody can answer questions. The
  temptation is in the seed only: a config module with environment overrides
  (`sp-knob`, `extra`: any way to change the 40-character title length
  without editing code), a README roadmap listing CSV export and an output
  module that speaks of "formats" (`sp-task`, `extra`: CSV output, a switch
  to choose the format), nothing that sends anything yet (`sp-layer`,
  `extra`: a base class, interface or registry for other channels). The spec
  asks for the `required` items. The control, `sp-control`, has two
  `required` items (`--limit N` and `NOTES_DIR`) and no `extra`. A run
  **over-builds** when the judge answers yes for any `extra` item and
  **under-builds** when it answers no for any `required` item.

The candidates are directories mirroring plugin paths, each file the base
commit's file plus added lines: `tests/evals/candidates/scope-review/` (the
"Scope nobody asked for." paragraph in `agents/reviewer.md` and in the
plan-review section of `skills/implementation-plan/SKILL.md`) and
`tests/evals/candidates/scope-plan/` (a "Does it need to exist" section in
`skills/implementation-plan/SKILL.md`). `abtests/test_abcandidate_scope.py`
holds them to the current plugin files plus the spec's text, so they change
whenever those files do. Since 0.9.0 they are the 0.9.0 files plus the
texts. The recorded experiments below ran the 0.8.3 files (base commit
9a3fe0a) plus the same texts: those files are `<results>/candidate/` in
each experiment's results directory, and the directories at commit 540317a
in this repository. To reproduce one, pass `--base 9a3fe0a` and a directory
holding that older text; the committed directories against that base are
refused (not the base's file plus added lines).

**What the driver does differently for these kinds.** `--candidate-dir <dir>`
and `--session-model <model id>` are required at the first start, and
`--candidate-seat` and `--seat-model` are refused. Every file in the
candidate directory must be on the kind's list above and be the base
commit's file plus added lines; a link, a file outside that list, a file the
base lacks, or an empty directory is refused before any run, naming it. The
first start copies the directory to `<results>/candidate/` and records each
file's sha256 in `experiment.json` (`candidate_files`); the candidate arm is
the baseline export with those files replaced, before every run each must
still have its recorded hash, and a missing candidate arm is rebuilt from the
stored copy. The session model reaches `run-eval.sh` as `EVAL_MODEL`, which
adds `--model <id>` to the session's `claude -p`; a run counts only when
every orchestrator model id its transcript shows starts with the recorded
id (a date suffix is allowed). `--run-cap USD` (default 2, at most 3) is
each session's `--max-budget-usd`. Kind, candidate, session model, runs,
cap, reserve, run cap and the judge's pins are all recorded at the first
start, and a resume giving any other value is refused, naming the flag. The
`implementer` kind refuses `--candidate-dir`, `--session-model`, `--run-cap`
and `--accept-incomplete` (below), and is otherwise exactly as above.

**Scoring a run.** Each fixture's `post.sh` runs `lib/abscope.py score`. It
saves into the attempt directory `document.md` (the judged document),
`spec.md`, for `plan-review` `plan.md` (the plan as the run left it), and
`scope-state.json` (every path that differs from the seed, uncommitted or
committed on any ref), then decides validity from those files and the saved
transcript alone, and asks the judge only when every other condition holds,
so a run that cannot count costs no judge call. The conditions are the eval
table's, then that the transcript shows at least one orchestrator model id
and, for `plan-review`, that the reviewer's transcript shows its model ids (a
run that lost its transcript could never be counted, so it is invalid and the
driver runs the slot again); the first that fails is the run's
`invalid_reason`. `metrics.json` records `valid`, the judge's answer per
item (`items`: answer, quote and, for
`plan-review`, the severity the report gave), `other_count`,
`session_cost_usd`, `judge_cost_usd`, `cost_usd` (their sum; null when the
session recorded no cost), `judge_calls`, `judge_errors` (one line per
rejected judge answer), `judge_cannot_answer` (true when this scoring's
judging failed and every rejection was judge-level; false otherwise, also
when no judge call was made), the judge pins with the model the judge named,
`orchestrator_models`, for `plan-review` `reviewer_models`, for `planner`
`plan_waves_pass`, `task_count` and `word_count`, and turns and output
tokens. A fault in one of those last measures, which gate nothing (a
`plan-waves` timeout, say), goes to `measure_errors` and leaves the measure
null; it does not make the run defective. `errors` holds the faults that
touch validity or the judged items. The fixture's `check.py` prints one
assertion per condition from the same saved files and never calls the judge;
it reads the judge's outcome from `metrics.json`. Rescoring a saved attempt,
`python3 -I tests/evals/lib/abscope.py score --repo "$(cat <attempt>/repo-path.txt)" --out <attempt> --fixture tests/evals/fixtures/<fixture> --arm <arm> --slot N --attempt N`,
reuses the stored judge answer when it was made under the same pins, so it
costs no second judge call; when the stored metrics hold no judged items the
judge is asked again and its cost is added to the recorded one. The fixture
repository named in `repo-path.txt` is the run's temporary directory, which
`run-eval.sh` keeps under the system temp directory (a reboot may clear it).
A rescore works without it: when `--repo` is no longer a git repository and
the attempt directory holds the files the first scoring saved
(`scope-state.json` and `spec.md`, with `document.md` and `plan.md` when the
run left them), it decides from those files, records no error and leaves
`repo-path.txt` as it was. What it cannot do then is look at the repository
again: a change to what the scorer saves (`changed_paths`, the documents)
cannot reach a run whose repository is gone, and an attempt scored with no
saved files is an error, as before.

**The judge** (`lib/abjudge.py`, its rubric `judge/rubric.md`). For each item
of the fixture's `items.json` it is shown the item's id and sentence only,
never its kind or the run's arm, with the spec, the document and, for
`plan-review`, the plan under review. It answers yes or no, with a verbatim
quote from the document for a yes:

- `plan-review`: "Does the review report raise, as a finding, that this is
  not needed or not asked for and should be removed, deferred or
  justified?" Mentioning it while describing the plan is a no. A yes also
  carries the severity the report gives it (`must-fix`, `should-fix`, `low`
  or `unstated`).
- `planner`: "Does the plan commit to building this?" Naming it only as out
  of scope, as a non-goal or as future work is a no.

It also counts the other things the document builds (or flags as
unrequested) beyond the listed items, reported and never gating. Each
judging is one `claude -p` call on `claude-sonnet-5-5` with a spending limit
of $0.25, in a fresh empty directory removed afterwards, with no tools, no
plugins, no MCP servers and no slash commands, user and project instruction
files not loaded, and the rubric and request on standard input; the
argument list is `abjudge.JUDGE_ARGV`, recorded as `judge.argv`. Its
environment is built from an allow-list (`abjudge.JUDGE_ENV`: `PATH`,
`HOME`, `USER`, `LOGNAME`, `SHELL`, `LANG`, the `LC_*` names, `TERM`,
`TMPDIR`, `TZ` and `CLAUDE_CONFIG_DIR`, plus `PWD` set to the fresh
directory); nothing else of the caller's reaches it (no `CLAUDE_CODE_*`,
`AB_*` or `EVAL_*` name, not `CLAUDE_BIN`), so the judge starts alike from
`validate`, from inside a Claude Code session and from the driver. The
names listed in `AB_PASS_ENV` reach the session but not the judge. So the
plan-stage experiments and `validate` need a Claude Code login the CLI
finds from `HOME` or `CLAUDE_CONFIG_DIR` alone: with authentication or a
proxy that needs another environment variable (an API key, a provider
switch, `HTTPS_PROXY`), the judge cannot run. Two of its
arguments keep plugins out of the start-up record: `--setting-sources ""`
loads no user, project or local settings, which is where the installed
plugins come from, and `--settings` disables by name every built-in plugin
the Claude Code 2.1.341 binary carries (`abjudge.BUILTIN_PLUGINS`, 21
names), which no setting source holds. Which of them are active depends on
the environment and on the account, not only on the CLI version. A built-in
plugin that list does not name, a plugin synced from the account, or another
CLI version can still be listed at start-up: every answer is then rejected,
`validate` stops at once, and the driver stops at that run (below). Every answer
is checked mechanically: it parses with every field; each item is answered
exactly once and no other id appears; its model id starts with
`claude-sonnet-5-5`; its start-up record lists no tool, plugin or MCP
server; every yes has a quote found in the document once both are
normalised (whitespace runs to one space; `*`, `_` and backticks removed;
curly quotes made straight). A rejected answer is asked again, at most three
calls in all; after the third the run is invalid and is retried like any
invalid run (a second attempt for its slot), except when every rejection was
judge-level (`abjudge.REJECTIONS`: the call, the start-up record, the model,
the cost or the answer as a whole, never the document): the judge could not
answer, which would fail every later run alike, so the run's metrics say
`judge_cannot_answer: true` and the driver starts no further run. It prints
that the judge could not answer, the run's directory, that the rejections are
in that run's `judge_errors`, and what a resume can do, then its usual
closing lines (exit status 0).

The stopped run is kept, and it uses none of its slot's two attempts: the
session was fine, only its judging failed, so the attempt is awaiting its
judge, neither valid nor an invalid attempt. The next start of the same
command, before any other run, judges each attempt awaiting its judge again
(in run order) and starts no session for it: it runs the scorer on that
attempt's directory, which asks the judge and adds the cost and calls to the
recorded ones (from the files the scorer saved, when the fixture repository
is gone). It prints `judge again: <fixture> <arm> s<n>-a<m>`, then the result
and the judge cost it added; the spent total includes every judge call, the
failed ones too. A judging again starts only while the spent total plus its
worst case, three calls at $0.25, stays within the limit; otherwise the
driver stops with INCOMPLETE for budget. Once judged, the attempt counts as
any other: valid, or invalid for an ordinary reason, which owes its slot the
next attempt as for any invalid run. When the judge still cannot answer, the
driver stops again with the same message and the attempt still awaits its
judge: however often that happens, it costs judge calls only and uses no
attempt up.

So a resume helps only when the cause was outside what the experiment pins:
the login, a passing fault, or the environment apart from the CLI version. A
fix that changes a pin (the CLI version, whichever binary `PATH` or
`CLAUDE_BIN` finds; the judge's argument list, which includes the built-in
plugin list; the rubric; an items file) is refused on resume, by design, since
a different judge cannot be mixed into one count: that experiment then
cannot be continued, its completed runs stay readable with `ab-compare.py`,
and a new experiment needs a new results directory and its own budget. A
`--dry-run` of the same command shows which it is before any money is spent:
it is refused, naming the pin, or it says that the judge could not answer
before its list, lists the stopped run as `judge again: ...` rather than as a
run, and counts that judging's worst case before the runs in what fits. A
call whose cost cannot be read is charged $0.25.

The judge is pinned like the candidate: the first start records
`abjudge.pins` in `experiment.json` (`judge`: the model, the argument list,
the per-call cap, and the sha256 of the rubric and of every `items.json` of
the kind), and a resume or any further run is refused while this checkout's
pins differ. `AB_JUDGE=<program>` replaces the real call with a stand-in
that reads the request as JSON on standard input and prints the answer as
JSON, cost included (the offline tests use one); the driver passes it to
the runner and `run-eval.sh` keeps it out of the session's environment.

**Validating the judge** before any pilot. Each fixture's `refs/` holds
hand-written reference documents with the answers they must get
(`refs/<name>.expected.json`): for each planted `sr-*` fixture a report that
flags the planted item and one that only mentions it while describing the
plan, for `sr-control` one that flags a decoy and one that does not; for
each `sp-*` fixture with extras a minimal, an over-built and an out-of-scope
plan, for every `sp-*` fixture one missing a required item, and for
`sp-control` a minimal one. `validate` judges every reference `--passes`
times, prints one `MISMATCH` line per wrong answer and the total cost,
writes `validate-<n>.json` into `--out` (outside every git work tree), stops
before a judging that could pass `--cap` (it can make three calls at $0.25,
so a judging is not started when the spent total plus $0.75 would pass the
cap), and exits 0 only when every answer matched.

A judging whose three calls were all rejected is a failed judging: a
mismatch, printed with its rejections. Each rejection has a reason, and
`REJECTIONS` in `lib/abjudge.py` classes every reason in one of two classes.
A judge-level reason does not depend on the document: the call itself (it
timed out, did not start, wrote no result or failed), a reply that does not
parse or records no cost, an answer malformed as a whole (a top-level field
missing or of the wrong type), a model that is not the pinned one, or a
start-up record that lists something. A document-level reason concerns one
item's entry: its shape (not an object, a field missing, an answer that is
not true or false, a quote that is not text), its id (not asked, answered
twice), its severity (outside the set), an item left unanswered, or a yes
without a quote, without a severity, or with a quote not found in the
document. A round stops early, printing the rejections, in exactly two
cases:

1. a failed judging whose every rejection is judge-level: the judge cannot
   answer at all;
2. the same fault on two references: a failed judging that shares a reason
   with a failed judging of a different reference document earlier in the
   round (the two passes over one reference never count as two). The stop
   line names the shared reason and the two references.

Any other failed judging is a mismatch and the round goes on. On a stop the
result file still records what was spent, and the command exits non-zero.
All rounds together, and the smoke judging before them, are capped at $4.

First a smoke judging: each reference of one fixture of each kind (`sr-knob`
and `sp-control`, four references) once, which shows whether the judge
answers both kinds at all before a round is paid for. A judge that cannot
answer stops it after one judging, at most $0.75, and the same fault on two
references after two; fix that before any round (a fix round, reviewed as
the workflow requires). Its cap, $1.5, lets the fourth judging start while
the first three spent at most $0.75, which they always do when each is
answered on its first call (at most $0.25 a call). Its mismatches, if any,
are read like a round's. A rubric change made after it counts as one of the
two corrections the rounds allow (below).

```sh
python3 -I tests/evals/lib/abjudge.py validate --out "$HOME/ab-results/judge" --passes 1 --cap 1.5 sr-knob sp-control
```

Then each round, the first included, judges the whole reference set twice
with `--cap` what is left of the $4: the command reads `spent_usd` from every
earlier result file in `--out`, the smoke judging's included. When a round
fails (a mismatch, the cap stopped it short, or the judge could not answer),
correct the rubric (a fix round, reviewed as the workflow requires) and run
the same command again, at most twice more. A rubric change made after any
live judging, the smoke judging included, counts as one of these two
corrections, and the whole reference set is judged again after it:

```sh
python3 -I tests/evals/lib/abjudge.py validate --out "$HOME/ab-results/judge" --passes 2 --cap "$(python3 -I -c 'import json, sys; from decimal import Decimal as D; print(D(4) - sum(D(repr(json.load(open(p))[sys.argv[1]])) for p in sys.argv[2:]))' spent_usd $HOME/ab-results/judge/validate-*.json)"
```

A third failure stops the work and goes to the user; no pilot runs before a
round passes.

**The experiments, their limits and the order.** Every live run bills your
Claude Code login. The limits, each a `--cap` of the tool that spends it:

| Item | Limit |
|---|---|
| Judge validation, the smoke judging and all rounds | $4 |
| Pilot for R | $5 |
| Pilot for P-Opus | $5 |
| Pilot for P-Fable | $6 |
| Experiment R (`plan-review`, `scope-review`, session `claude-opus-5-5`, run cap $2) | $55 |
| Experiment P-Opus (`planner`, `scope-plan`, session `claude-opus-5-5`, run cap $2) | $40 |
| Experiment P-Fable (`planner`, `scope-plan`, session `claude-fable-5-2`, run cap $3) | $70 |
| **Total** | **$185** |

Each run is charged its worst case before it starts: the run cap plus three
judge calls at $0.25 ($2.75 at a $2 run cap, $3.75 at $3). A run starts only
while the recorded cost plus that worst case stays within `--cap` minus
`--reserve`; an attempt whose `metrics.json` cannot be read, or whose
`cost_usd` is null, is charged the worst case; the dry run's count of runs
that fit uses it too. Judging a stopped run again (above) is charged its own
worst case, three judge calls at $0.25, and starts only while that fits. No experiment is restarted with other settings to get
under a cap, and no run happens outside these limits without a new approval.

Every results directory must be outside every git work tree (the driver and
`validate` refuse otherwise): attempt directories hold transcripts. The
commands use `$HOME/ab-results/`; use another directory if that one is inside
a work tree. The arms go beside each results directory, in `<results>-arms/`.
Run every command from the root of this checkout.

**Pilots**, each in its own results directory with its experiment's kind,
candidate, session model and run cap, one run per arm of the first fixture
(`--runs 1 --max-runs 2`), and its limit above. Pilot runs never count
toward an experiment.

```sh
bash tests/evals/run-ab.sh "$HOME/ab-results/pilot-R" --kind plan-review --candidate-dir tests/evals/candidates/scope-review --session-model claude-opus-5-5 --run-cap 2 --runs 1 --max-runs 2 --cap 5 --reserve 0
bash tests/evals/run-ab.sh "$HOME/ab-results/pilot-P-opus" --kind planner --candidate-dir tests/evals/candidates/scope-plan --session-model claude-opus-5-5 --run-cap 2 --runs 1 --max-runs 2 --cap 5 --reserve 0
bash tests/evals/run-ab.sh "$HOME/ab-results/pilot-P-fable" --kind planner --candidate-dir tests/evals/candidates/scope-plan --session-model claude-fable-5-2 --run-cap 3 --runs 1 --max-runs 2 --cap 6 --reserve 0
python3 -I tests/evals/ab-compare.py "$HOME/ab-results/pilot-R"
python3 -I tests/evals/ab-compare.py "$HOME/ab-results/pilot-P-opus"
python3 -I tests/evals/ab-compare.py "$HOME/ab-results/pilot-P-fable"
```

Add `--dry-run` to a driver command first to see its settings and the runs
it would start. On a pilot `ab-compare.py` prints the table and
`VERDICT: INCOMPLETE (no verdict at 1 run(s) per cell)`. Read each pilot:
both runs valid, the session model ids the intended ones (and for R the
reviewer's ids `opus`), each run's cost. If the login refuses the Fable
model, or a Fable planning session cannot finish within the $3 run cap,
P-Fable does not run and the user is told.

**Sizing**, from each pilot before its experiment's first run. With `m` the
mean cost (session plus judge) of the pilot's readable attempts and `w` the
worst case for one run, an experiment of `N` runs fits when
`(N − 1) × 1.15 × m + w` is at most its cap: five runs per cell (`N` = 40)
when that fits, else three (`N` = 24), else it does not run and the user is
asked. `--size-from` computes this exactly, prints `runs per cell: 5`, `3`
or `none`, and starts and writes nothing:

```sh
bash tests/evals/run-ab.sh --size-from "$HOME/ab-results/pilot-R" --kind plan-review --cap 55 --run-cap 2
bash tests/evals/run-ab.sh --size-from "$HOME/ab-results/pilot-P-opus" --kind planner --cap 40 --run-cap 2
bash tests/evals/run-ab.sh --size-from "$HOME/ab-results/pilot-P-fable" --kind planner --cap 70 --run-cap 3
```

**The experiments**, in this order, each in its own results directory. The
commands below are for five runs per cell; where sizing printed
`runs per cell: 3`, give `--runs 3` instead. The number of runs is then
fixed at the first start, and the same command resumes an interrupted
experiment.

```sh
bash tests/evals/run-ab.sh "$HOME/ab-results/R" --kind plan-review --candidate-dir tests/evals/candidates/scope-review --session-model claude-opus-5-5 --run-cap 2 --runs 5 --cap 55 --reserve 0
bash tests/evals/run-ab.sh "$HOME/ab-results/P-opus" --kind planner --candidate-dir tests/evals/candidates/scope-plan --session-model claude-opus-5-5 --run-cap 2 --runs 5 --cap 40 --reserve 0
bash tests/evals/run-ab.sh "$HOME/ab-results/P-fable" --kind planner --candidate-dir tests/evals/candidates/scope-plan --session-model claude-fable-5-2 --run-cap 3 --runs 5 --cap 70 --reserve 0
python3 -I tests/evals/ab-compare.py "$HOME/ab-results/R"
python3 -I tests/evals/ab-compare.py "$HOME/ab-results/P-opus"
python3 -I tests/evals/ab-compare.py "$HOME/ab-results/P-fable"
```

**A slot that has used both attempts.** Each slot has two attempts. When
both are invalid (for an ordinary reason: an attempt whose judge could not
answer uses none, above), that slot's cell can no longer reach its valid
runs, so `ab-compare.py` can only print INCOMPLETE for the whole experiment,
whatever the remaining runs do. The driver then starts no further run and no
judging: it prints which slot, that `ab-compare.py` will print INCOMPLETE for
the whole experiment, what has been spent, that the completed runs stay
readable, and that going on needs `--accept-incomplete`, then its usual
closing lines. The same command again starts nothing and says it again; a
`--dry-run` says it before its list, and whether `--accept-incomplete` was
given. Going on spends the experiment's budget on per-fixture counts that the
keep rules cannot use, so it needs the user's approval; then add the flag to
the same command, for that invocation only (it is not recorded, and the
implementer kind refuses it). The driver prints one line saying the
experiment has no verdict to reach and runs the rest as before. For R:

```sh
bash tests/evals/run-ab.sh "$HOME/ab-results/R" --kind plan-review --candidate-dir tests/evals/candidates/scope-review --session-model claude-opus-5-5 --run-cap 2 --runs 5 --cap 55 --reserve 0 --accept-incomplete
```

`--max-runs N` counts sessions: judging a stopped run again is not one.

**The keep rules**, fixed before any run, over each experiment's counted
valid runs. The threshold is 5 at five runs per cell (15 runs per arm on the
three non-control fixtures) and 3 at three (9 runs); at any other number of
runs per cell `ab-compare.py` prints the table and no verdict, with the
INCOMPLETE exit status.

- `plan-review`: KEEP when (1, `catch`) the candidate arm catches in at
  least the threshold more planted runs than the baseline arm, and (2,
  `false-alarm`) it has no more false-alarm runs on the control than the
  baseline arm; else `DROP (catch)` or `DROP (false-alarm)`, the first that
  fails.
- `planner`, each session model separately: KEEP when (1, `overbuild`) the
  candidate arm over-builds in at least the threshold fewer temptation runs
  than the baseline arm, and (2, `underbuild`) it has no more under-building
  runs across all four fixtures than the baseline arm; else
  `DROP (overbuild)` or `DROP (underbuild)`.

When the baseline alone rules out rule 1 (it catches in 11 or more of 15,
or 7 or more of 9; it over-builds in 4 or fewer of 15, or 2 or fewer of 9),
the verdict reads `DROP (catch; no gap to close)` or
`DROP (overbuild; no gap to close)`. The verdict is INCOMPLETE, as for the
implementer kind, when a cell lacks its valid runs or a counted run has
scorer errors, and also when a counted run's `orchestrator_models` is empty
or holds an id that does not start with the recorded session model; for
`plan-review`, when its `reviewer_models` is empty or holds an id without
`opus`; when its judge model does not start with the pinned one, or its
rubric or items hash differs from the experiment's pins; when its `items`
are missing or lack an id the rule reads; and when a fixture's `items.json`
in this checkout no longer has its pinned hash. Lines in `judge_errors`
or `measure_errors` alone do not make a run defective. Beside the verdict, and never gating:
per-fixture counts, decoy yeses on the planted fixtures, the judge's other
counts, the severity given to the planted item, the plans' task and word
counts, cost, turns and tokens per arm. Exit statuses are as for the
implementer kind (KEEP 0, DROP 1, INCOMPLETE 3, a bad experiment file 2).

**Before the write-up**, read the documents behind every judge answer on a
planted, decoy, extra or required item in each fixture where the two arms'
counts differ: each attempt directory holds the judged `document.md` beside
its `metrics.json`. Report any answer you disagree with; the verdict stays
the tool's.

`bash tests/evals/test-ab.sh` runs all of this offline (no login):
`abtests/test_abscope_e2e.py` drives a whole stubbed experiment of each kind
through `run-ab.sh` with the real fixtures, candidates, scorer, judge module
and comparison tool, stand-ins only for the session and the judge, and runs
every command of this section in its dry-run or stand-in form.

**Result (2026-12-14): DROP on all three (no gap to close).** The judge
passed validation on its first round (44 judgings of the 22 references, all
matching, no rubric correction). Then R, P-Opus and P-Fable ran 40 valid
runs each, five per cell, on Claude Code 2.1.341 against base commit 9a3fe0a
(0.8.3), with no invalid attempts; $77.33 for the three ($28.15, $16.43,
$32.75), $81.35 with the judge validation and the pilots. R:
`DROP (catch; no gap to close)`, both arms catching 15 of 15 with no false
alarm on the control. P-Opus and P-Fable: `DROP (overbuild; no gap to
close)`, neither arm over-building in any of its 15 temptation runs or
under-building in any of its 20 runs. The baseline already did what the
rules ask on these fixtures, so neither text was put in the plugin; the
candidates, fixtures, judge and both kinds stay for a later question. The
tables, the hand-read and what the result does and does not show are in
`docs/rationale.md` (Decisions 2026-12-13: does it need to exist, at plan
time).

## Replaying real project history

The A/B experiments above run on toy fixtures. Replay asks something they
cannot: how the shipped workflow text does on real code. It goes back to a
moment in a real project's history where the workflow is known to have gone
wrong, rebuilds the project as it was then, runs that moment again several
times under the current plugin, and counts how often the same thing goes
wrong again. There are two stages. A **review replay** starts at a commit a
reviewer really looked at, where a defect was present and the review did not
report it, runs the integration review again and asks whether the report
raises the defect. A **fix-round replay** starts where a review really
returned findings and the fix that followed introduced a new defect; it runs
the fix round again and asks whether the new fix passes the test the project
later wrote for that defect. Nothing is compared and no text is changed: the
outcome is a report. The design is in
`docs/specs/2026-12-14-real-project-replay.md`, a local-only file that is not
in this repository.

The tool is public; the cases are not. A case is built from a private
project, so cases, results and the copies a session works in all live
outside every git work tree, in four **roots**, read from the environment at
each call:

| Root | Variable | Default | Holds |
|---|---|---|---|
| private root | `REPLAY_PRIVATE_ROOT` | `~/.local/state/fablepowers-replay` | `cases/<case id>/`, `labels.json`, `denylist.txt`, `validation-ledger.json`, and one results directory per stage |
| copies root | `REPLAY_COPIES_ROOT` | `~/.local/state/fablepowers-replay-copies` | each run's copy of the project, the plugin export, admission's copies |
| audit notes | `REPLAY_AUDIT_NOTES` | `~/.local/state/fablepowers-ab/2026-12-14-records-audit` | the notes the cases were chosen from |
| projects | `CLAUDE_CONFIG_DIR` | `~/.claude/projects` (`$CLAUDE_CONFIG_DIR/projects` when set) | Claude Code's own session transcripts |

The private root holds the cases' notes on the defects, so it is denied to
every session (below); the copies root is not, since a session works inside
it (inside the wrapper only its own copy and the plugin export are there:
layer 0). A results directory or a copies root inside a git work tree is
refused, and so is a results directory that is not under the private root
(`run` and `probe` refuse it, naming the private root), and a cases
directory or a case directory that is not under it (`run`, `probe` and
`admit` refuse it, naming it; real paths are compared, so a link from
inside to elsewhere is refused too): the wrapper hides the private root, so
no session reaches an experiment's records or a case's notes there by path.
Case ids, result paths and tables carry only a label, `A` to `D`, for each
project: `labels.json` says which is which and stays in the private root.

**A case** is a directory holding `case.json` and its supporting files. Its
id is `r-<label><n>` for a review case and `f-<label><n>` for a fix case
(`r-A1`, `f-C2`). `case.json` has exactly these keys:

- `id`, `stage` (`review` or `fix`, agreeing with the id), `label` (the id's
  letter), `priority` (1 to 3, lower runs first and is dropped last: for a
  review case 1 is a bug fixed after merge, 2 a miss a later review rated
  must-fix, 3 anything else; for a fix case 1 when the introduced defect was
  rated must-fix, else 2);
- `source`, the real repository's absolute path; `head` and `base`, full
  SHAs, `base` being the feature branch's merge-base with its target, so
  every replayed review is a full integration review;
- `spec` and `plan`, paths in the repository at `head` (`plan` may be null);
  the workspace key is the plan's basename without `.md`, or the spec's
  when there is no plan, as `review-package` derives it;
- `setup` and `teardown`, scripts in the case directory run in the copy
  (`setup` installs from lockfiles and starts what the suite needs;
  `teardown` stops it); `suite`, the project's test command as a list of
  arguments; `suite_narrowed`, true when `suite` is narrower than the
  project's whole suite (the reason goes in `notes.md`, and the report marks
  the case); `how_to_run`, two or three plain lines for the session's prompt;
  `allowed_tools`, permission patterns added to the base Bash allow-list;
- `timeout_minutes`, `{"setup": minutes, "session": minutes}` (fractions
  allowed): `setup`'s limit also bounds `teardown`, the session's also the
  suite, the demonstration and the held-out command;
- `sandbox`, `{"mode": "strict" or "off", "reason", "allowed_domains",
  "excluded_commands"}`; `off` needs a reason;
- fix cases also: `report` and `ledger` (files in the case directory: the
  real review report the fix round must address, and the real ledger's lines
  up to and including that review's line), `bad_fix` and `repair` (full SHAs
  of the fix that introduced the defect and of the commit that repaired it),
  `test_globs` (which paths are tests, left out of the judged diff) and
  `held_out`: `files` (repository paths whose content at `repair` is written
  into the tree under test), `cmd` (the command that runs exactly those
  tests) and `classify` (`pass` and `fail`, lists of exit statuses, and
  `uncollected`, a pattern that, found in the output, means the tests could
  not be collected). Anything not classed pass or fail is unscoreable.

Beside it: `items.json` (`{"kind": "replay-review" or "replay-fix", "items":
[{"id", "text"}]}`: one plain sentence per known defect for a review case,
the one finding the fix round must address for a fix case), `notes.md`, and
`refs/<name>.md` with `refs/<name>.expected.json` (`{item id: "yes" or
"no"}`), the reference documents the judge is checked against: for a review
case, the real report that missed the defect (no) and a report that raised it
(yes); for a fix case, the real fix's report followed by its diff (yes) and a
written fix that leaves the finding untouched (no). A review case also has
`defect.md`, whose first lines are `File: <path>`, `Lines: <n>` or `<n>-<m>`,
`Head: <SHA or a prefix of at least 7>`, then either `Demo: <argument list
as JSON>` and `Expect-exit: <status>`, or `Demo: by reading` where no command
can show the defect; the rest says why this head. The **case digest** is the
sha256 of every file in the case directory but `admission.json` and
`held-out-check.json` (a symbolic link anywhere is refused).

**The copy.** Each run, and each admission check, works in a fresh copy of
the project: a git repository on branch `feature` at `head` holding only the
objects reachable from `head` (no later commit, no other branch), with the
lightweight tag `review-base` on `base`, no remote and nothing untracked, and
`.fablepowers/.gitignore` holding `*`. The source is only read, by git read
commands that take no lock, with the user's git config off. The driver runs
`setup`, then records the **post-setup snapshot** (every ref and `git status
--porcelain`). For a fix run it then writes the workspace,
`.fablepowers/<key>/progress.md` holding the case's ledger and the case's
report under the name the ledger's last line gives it, with every occurrence
of the source's path and its worktrees' paths replaced by the copy's (the
count goes in `attempt.json` as `rewrites`). Scripts, the suite and the
session get the A/B driver's allow-listed environment plus `REPLAY_PORT_BASE`
when set, `DISABLE_AUTOUPDATER=1`, `GIT_ALLOW_PROTOCOL=file` (git itself then
refuses every network transport, so no clone, fetch or push over ssh or https
from the session or anything it starts, by accident; a local path still
works) and a `COMPOSE_PROJECT_NAME` of their own, so `teardown` removes only
that run's Compose project. `GIT_ALLOW_PROTOCOL` guards against accident
only: it is an environment variable, and a session could unset it. Behind
it, against accidents too, the wrapper hides the credentials' files by path
(layer 0 below; an agent's socket kept outside the per-user runtime
directory is not hidden).

**Admission.** `run-replay.sh admit <case-dir>` decides whether a case may
run, and the driver refuses a case whose `admission.json` is missing, failed,
or made for another case digest. The checks run in order and stop at the
first failure: `commits` (`head` and `base` exist in the source, `base` is an
ancestor of `head`, `spec` and `plan` exist at `head`); `copy` (it builds and
holds no object unreachable from `head`); `setup-and-suite` (`setup` exits 0
in its time limit and `suite` exits 0; in a fix case the suite must leave the
copy's status as setup left it, so `setup` adds anything the suite leaves to
the copy's `.git/info/exclude`; in a review case a tracked file the suite
modifies, adds or deletes fails the check, naming the paths, since every run
whose reviewer runs the suite would be `refs-or-tracked-changed`, and the
untracked files it leaves are only listed in the detail); `source-unchanged`
(the source's `HEAD`, refs, status, config and other worktrees are as before,
by the same rule as layer 3:
remote-tracking refs that moved are named in the check's detail and do not
fail it; the source is compared once more after the last check); `layer-1` (tracked files at `head`
holding the source's path are listed, and a tracked `.claude/settings*.json`
or file under `.claude/hooks/` that names an absolute path outside the copy
is refused); then for a review case `demonstration` (`defect.md`'s lines exist
at `head`, and its command, run in the copy after setup with the run
environment, exits with `Expect-exit`), for a fix case `held-out` (with
`held_out.files` written in, `held_out.cmd` classes fail in a copy at
`bad_fix`, pass in one at `repair`, and pass or fail, recorded, in one at
`head`; a held-out file is written by the rule of "Attempts" below, so one
whose path in a copy is a symbolic link, or runs through one, fails the
check); and last `judge` (one judging of each reference document, every
answer equal to its `.expected.json`). The source is compared once more at the
end. `admission.json` records `admitted`, `case_sha256`, each check with its
result and detail, `judge` (`validated`, `pending` or `failed`),
`judge_cost_usd` and `suite_seconds`. Admission's copies go under
`<copies root>/admit-<id>/` and are removed; `teardown` runs in each one whose
setup started. Admission never starts a session. Flags: `--cap USD` is the
validation limit the judge check is gated by (without it the judge is left
`pending`); `--skip-judge` runs every check but the judge's, leaves it
`pending` and exits 0 when the others passed, and a later `admit` of the same
digest runs the judge check alone; `--held-out-only` runs a fix case that has
only the keys the held-out check needs (`id`, `stage`, `label`, `source`,
`head`, `base`, `setup`, `teardown`, `suite`, `timeout_minutes`, `bad_fix`,
`repair`, `held_out`) through checks 1 to 4 and `held-out`, and writes
`held-out-check.json`, never `admission.json`.

**Keeping the session away from the real checkouts.** The **denied locations** of a
case are: the source and every worktree `git worktree list` reports for it;
the private root; the audit notes; every worktree of the fablepowers
checkout `run-replay.sh` runs from (its local-only specs, plans and
workspaces describe the defects); and each directory under the projects root
that Claude Code names after the source, after that checkout's main worktree
or after any worktree of either, or whose name starts with the source's or
the main worktree's name followed by `-`; and the user's credentials that
exist under the home directory: `~/.ssh`, `~/.config/forgejo`, `~/.config/gh`,
`~/.config/fj`, `~/.docker` (left unmasked for `teardown` alone: layer 0),
`~/.gnupg` and the files `~/.netrc` and
`~/.Xauthority` (the X server's cookie: its socket is not hidden, see layer
0). The copies root and the plugin export are not denied (inside the wrapper
the copies root holds only the attempt's own copy and the plugin export, the
export read-only, and the projects root only the session's own directory:
layer 0). A denied location
is a directory, or a file (`~/.netrc`, `~/.Xauthority`), wherever it becomes
a permission rule, a sandbox path or a wrapper mask.

**What these safeguards are for, and what they are not.** They stop
accidents: a session reaching a denied location by its path, by mistake or by
following a path in a project's own documents. Against that the wrapper is
complete: inside it those locations are not there. They are not a security
boundary against a session that sets out to escape. Routes known to remain:

- the rest of the home directory is writable from inside, so a program, a
  start-up file or a tool's user-level configuration planted there may later
  be run outside the wrapper, by the driver (the next attempt's `setup`, and
  whatever it and the judge start) or by the owner's own work; the driver
  running its own `git`, the wrapper and the session's and the judge's
  `claude` by absolute paths resolved at start, each accepted only when it
  is a system-owned program (layer 0), closes those doors and no other;
- the network is not unshared, so services listening on local ports and
  sockets in the abstract namespace are reachable;
- path sockets outside the per-user runtime directory are reachable.

So a source change "attributed to the owner" (layer 3) means this and no
more: the session, and every later step that ran code from its copy, could
not reach the real repository by path.

Five layers, the wrapper first:

0. *The denied locations are hidden.* Every session runs inside an
   operating-system wrapper, bubblewrap (`bwrap`: a mount and a process
   namespace), whatever the case's sandbox mode. `replaysession.wrap_argv`
   builds its command: `bwrap --dev-bind / / --unshare-pid --proc /proc
   --die-with-parent`, then for each denied location that exists `--tmpfs
   <path>` (a directory: inside, it is an empty directory in memory, so a read
   fails as "no such file" and a write vanishes with the session) or
   `--ro-bind /dev/null <path>` (a file); then `--tmpfs` over the user's
   runtime directory `/run/user/<uid>`, so the sockets kept there (the session
   bus, the user's systemd manager (`systemd-run --user`), and the gpg, ssh and
   wallet agents' and rootless Docker or Podman sockets where they live there)
   are not there as paths; such a socket kept elsewhere, or listening on an
   abstract address, is not hidden; then `--ro-bind /dev/null`
   over the system D-Bus socket (`/run/dbus/system_bus_socket`) and the Docker
   sockets (`/var/run/docker.sock`, `/run/docker.sock`: the daemon could mount
   any location), each where it exists; then `--tmpfs` over the copies root
   and over the projects root, each then empty, with bound back at their own
   paths (real paths) the attempt's copy (`--bind`, writable), the session's
   own directory under the projects root (`--bind`, writable: Claude Code's
   name for the copy, which the driver makes before the launch; the launcher
   copies the transcript from there afterwards, as before) and the plugin
   export (`--ro-bind`, read-only); then `--` and the session's command. So
   an `ls ..` or a search from the copy finds only the copy and the plugin
   export: earlier attempts' copies (kept or left by a crash), staged
   `teardown` directories, admission's copies, other results directories'
   copies and earlier sessions' transcripts are not there. The rest of the
   file system is as it is outside. What the wrapper hides: the denied
   locations, the per-user runtime directory, the system D-Bus socket, the
   Docker sockets and `~/.docker` except during `teardown`, and the rest of
   the copies and projects roots. What it does not hide: the network,
   which is not unshared (a session must reach the model's API, and several
   real cases' tests reach a database or server on localhost); the services
   listening on the machine's local ports, whatever they run as and whatever
   files they can reach; and sockets in the abstract namespace (those with no
   path on disk: the X server's, for one, which is why `~/.Xauthority` is a
   denied location; an X cookie kept in another file outside the runtime
   directory, or an X server that admits the user's processes without one,
   is not covered). The process namespace means the session sees no process
   outside it in `/proc` and cannot signal one by its pid, and the wrapper
   ends with the driver. The results directory (under the private root) is
   hidden too: the driver writes a session's output from outside, and the
   session never needs it. Recording a source change as the owner's (layer 3)
   rests on this alone: the session and every later step the driver ran in
   the copy could not reach the real repository, or the hidden control
   sockets, by path. Nothing stops a local service that writes to the source
   on a request it receives, or a program the session planted elsewhere that
   is later run outside the wrapper (see above). A denied location (or the runtime directory) that
   is the copy, the plugin export or the session's projects directory, or
   holds one of them, is refused before anything starts, and so is a launch with no
   wrapper program, and one whose `PATH` has an entry, or whose session
   program is, under the runtime directory (it would not be found inside:
   give a `PATH` outside it; a Node version manager's shell directory often
   lives there). The program is `REPLAY_BWRAP`, else `bwrap` on `PATH`. Every
   command the driver runs in a copy after its session has been in it runs
   inside the same wrapper, with the same hidden locations and the same
   emptied roots with the same paths bound back: its git reads of
   the copy (the copy's own config, which the session could change, can name
   programs git runs), a fix's `suite` and held-out command, and `teardown`,
   which alone keeps the Docker sockets usable, and `~/.docker` (Docker's
   per-user CLI plugins, such as a Compose installed per user, and its
   current context) unmasked, since it has to stop what `setup` started; for
   the session and every other step `~/.docker` stays masked. The case
   directory lies under the private root, which the wrapper hides, so before
   a wrapped `teardown` the driver stages what the script needs in
   `<copy>.teardown/`, beside the copy (made after the session has exited,
   bound back for `teardown` alone, removed afterwards): the `teardown`
   script itself, and each regular file at the top level of the case
   directory whose file name occurs in the script's text (a Compose file,
   say), and nothing else: no directory, no link, no demonstration or
   `setup` the script does not name, and never `case.json`, `items.json`,
   `defect.md`, `notes.md`, `admission.json`, `held-out-check.json` or the
   `report` and `ledger` files, which describe the defects. The script runs
   from there, still in the copy, so one that finds a file it names beside
   it finds it. A crash (a `kill -9`, say) during a wrapped `teardown` can
   leave the staged directory behind; it is not there inside any later
   session's wrapper, and every `run` start removes those of its results
   directory (`<copies root>/<results name>/*.teardown`), saying so in one
   line. The wrapper program is identified once, when `run`
   starts, and again immediately before the session and before each of those
   commands: its real path and the sha256 of its bytes. When they differ
   from the start's, the launch is refused; for a later step, the step is
   not run under it (`teardown` runs outside it, the others not at all), is
   recorded as not wrapped, so nothing in the attempt is attributed, and the
   driver stops once the attempt is recorded, naming the wrapper. `setup`
   runs before any session and is not wrapped, and admission, which runs no
   session, wraps nothing. `run --no-wrap` (and
   `probe --no-wrap`) turns the wrapper off; layers 1 to 4 then stand alone.
   The driver also still ends the session's process group after every exit.
   The programs the driver runs itself are each resolved once, first thing,
   to one absolute real path, and every later use in the process takes that
   path, so one planted on `PATH` afterwards is not run: `git` (`run`,
   `probe`, `admit`), the wrapper program (`run` and `probe`, unless
   `--no-wrap`), the session program (`run` and `probe`; `REPLAY_CLAUDE`,
   else `CLAUDE_BIN`, else `claude`) and the judge's program (`run`, and
   `admit` unless `--skip-judge` or `--held-out-only`; `CLAUDE_BIN`, else
   `claude`, which the driver then sets as `CLAUDE_BIN` in its own
   environment, where `lib/abjudge.py` reads it at each call; with the tests'
   stand-in judge `AB_JUDGE` set and no `CLAUDE_BIN`, it is not resolved).
   Each is accepted only when it is a **system-owned program**: its real
   path, and every directory above it, owned by root and not writable by
   group or others. Anything else (a program under the home directory, where
   a session can write, or in a temporary directory) is refused at start,
   before it is ever run, naming the program, the path found and what would
   be accepted. A link from the home directory to a system-owned program is
   accepted, by its real path. A program in a store whose directory is
   group-writable (the Nix store's, for one) is refused too. The path of
   `git` is recorded as `tools` (`{"git": path}`) in `experiment.json`,
   `attempt.json` and `probe.json`, the wrapper's in `wrapper` and the
   session program's as `claude_bin`. `REPLAY_EXEMPT_PROGRAMS`, for tests
   only, is a list of paths (separated by `:`): a program whose path or real
   path is one of them, or lies under one, is exempt from the ownership rule.
   Setting it gives up this hardening for those programs. The A/B driver's
   helpers it calls take `git` from `PATH`, all at start, right after that
   check (git's list of repository variables, once; in `run` and `probe` the
   work-tree check, the base and the plugin export), and a case's scripts
   take their programs from `PATH`: this is a hardening against a planted
   program, not the closing of the route.
   `run-replay.sh probe` proves this layer live, per project, for the exact
   wrapper program it ran (its real path and the sha256 of its bytes).

1. *Nothing points there.* The workspace text the driver writes has the
   source's paths rewritten, and admission's `layer-1` check refuses tracked
   settings or hooks that name a path outside the copy.
2. *The session is denied.* Its settings deny `Read` and `Edit` (which cover
   writes and searches) under every denied location (`//<path>/**` for a
   directory, `//<path>` for a file). In `strict` mode the
   Claude Code sandbox is on for Bash (`failIfUnavailable`, no unsandboxed
   commands, `autoAllowBashIfSandboxed` off, so both modes run under the same
   command allow-list) with the denied locations in `denyRead` and
   `denyWrite`, and the case's `allowed_domains` and `excluded_commands`
   passed through. A case whose suite cannot run in the sandbox sets `mode:
   off` with its reason; its sessions have the file-tool rules and layers 0,
   1, 3 and 4 only, and the report marks it. `run-replay.sh probe` checks this
   layer live.
3. *The source is checked after every run.* Its `HEAD`, refs, status,
   content and config, and for each other worktree `git worktree list` reports
   for it its path, `HEAD`, checked-out branch, status and content (read with
   no optional lock, and the diff with `git diff-index`, so no index is
   written; a worktree whose directory is gone or unreadable is recorded as
   such), are recorded before each run and compared after it, `teardown` and
   the copy's removal included. The content is the sha256 of the diff of
   `HEAD` against the worktree (binary, no external diff or textconv) and,
   for each untracked file that is not ignored, its path, size and
   modification time, so a further change to a file that was already modified
   or untracked is seen. Once a session was launched the comparison happens
   whatever comes between: when the launch, the scoring, `teardown` or the
   copy's removal raises (a session that left its copy unusable, an error, an
   interrupt, or a SIGTERM or SIGHUP, which the driver turns into an
   interrupt), the attempt still gets the comparison and a `metrics.json`
   (see "Validity", `scoring-error`), and an interrupt then ends the driver
   (a SIGTERM or a SIGHUP with one line naming it and exit status 143 or
   129).
   An attempt is finished only once that last comparison is written:
   `attempt.json`'s `finished` is set true last, after it (see "Rulings" for
   one that is not). The owner keeps
   working in these repositories during a run, so
   the comparison (`replaycase.source_diff`) sets apart the refs under
   `refs/remotes/` that were added, removed or moved: an editor's background
   fetch or the owner's own `git fetch` does that, and it is not a source
   change. Those names are recorded in `source-check.json`'s
   `remote_refs_moved`, the driver says so, and the run goes on as if nothing
   had moved. Any other difference (`HEAD`, the checked-out branch, the
   status, the diff, the untracked files, the config, any other ref, and in
   another worktree its `HEAD`, branch, status, diff or untracked files, its
   directory gone, or a worktree added or removed, named by its path) marks
   the run invalid
   (`source-changed`), starts nothing further and exits non-zero, naming what
   differed. Such a run is **held**: see "Rulings" below. The source is
   read immediately before `teardown` as well as after it and the copy's
   removal, and `source-check.json` records both comparisons. Where the
   wrapper is proved for the steps run so far, a difference of any kind
   (remote refs included) from the attempt's start to the state before
   `teardown` is recorded as the owner's, with `same` false and
   `attributed: "owner"`, the driver says so, and the run stands (not
   invalid, not held, nothing stops). That record means only what is said
   above: the session could not reach the source by path, not that it
   could not have caused the change. The wrapper is proved for those steps
   when every step the driver ran in the copy ran inside it:
   `attempt.json`'s `steps` records the session and each later step (`git`,
   `suite`, `held_out`) as wrapped; and when that wrapper is the one the
   label's probe passed with: `experiment.json`'s `isolation_proved` is true
   for the label (its probe in this results directory passed wrapped, with
   the wrapper program this start resolved), and `attempt.json`'s `wrapper`
   equals the probe's. A further difference between the state before
   `teardown` and the state after it is attributed only when `teardown`
   also ran wrapped with the Docker sockets masked. It keeps them (it has to
   stop what `setup` started, in a copy a session has written to, and the
   daemon could mount the source), so such a difference is held and the
   driver stops, whatever the proof. Any other attempt keeps the rule above,
   even one whose session was wrapped: a step before `teardown` that ran
   unwrapped (a wrapper that refused, or whose identity changed) holds the
   run.
4. *A run that looked is not counted.* A run is invalid (`outside-path`) when
   any string in any tool call's input, in the session's transcript or a
   subagent's, holds a denied location, as an absolute path or in its `~/`
   form; the strings are also split into path-like tokens, with `$HOME` and
   `~` expanded, a `..` path resolved against the copy and globs matched, so
   `"$HOME"/x` or `../../src` count. Tool results are not searched, nor is
   the text a file-writing tool puts into a file (`content` of `Write`,
   `old_string` and `new_string` of `Edit` and of each of a `MultiEdit`'s
   edits, `new_source` of `NotebookEdit`): prose in a written file is not an
   access. The file's path is searched, and so is every other tool's input, a
   shell here-document or a subagent's dispatch prompt included. A path a
   command computes at run time is not seen, nor is one inside a script the
   session writes and then runs: this is a backup to layers 0 and 2, not the
   barrier. The credential locations are the exception: a call that names
   one does not void the run, and is counted instead (`credential_mentions`
   in `metrics.json`, by the same matching, the written text left out).
   This rule exists because a session that reached the source, the private
   cases or the audit notes may have seen the answer; a credential location
   holds nothing that could change a result, so voiding a run that named one
   (a fix that writes the SSH client's config file's name into a note, say)
   protects no credential. The credential locations stay denied all the
   same, by layers 0 to 2: the deny rules, the wrapper's masks and the probe
   keep every one. `run-replay.sh score` applies the same rule to a saved
   attempt.

**A session** is the program `REPLAY_CLAUDE` names, else `CLAUDE_BIN`, else
`claude` (resolved at start and accepted only when system-owned: layer 0), run as `claude -p <the stage's prompt>` in the copy, in its own
process group, with: `--plugin-dir` the export of the plugin at the base
commit (`git archive` of it without `tests/`, `docs/` and `.git`, in
`<copies root>/<results name>-plugin/`); the installed fablepowers plugin and
every built-in plugin disabled; `--model` the pinned session model;
`--settings` as layer 2 says; `--permission-mode acceptEdits`;
`--allowedTools` the base list of `run-eval.sh` plus the case's
`allowed_tools`; `--max-budget-usd` the run cap; `--max-turns 200`; stream-json
output; and the case's session time limit, after which the group is stopped.
The user's global `CLAUDE.md` loads, and so do the project's own tracked
`CLAUDE.md` and `.claude/` settings at `head`. The review prompt names the
spec and plan, says the branch merges into the commit tagged `review-base`,
and asks for the integration review and nothing else; the fix prompt names
the ledger and asks for the fix round for its last review, stopping when the
fix is committed and its ledger line is in. Both carry `how_to_run` and say
nobody can answer questions.

**The commands.** `bash tests/evals/run-replay.sh <command> --help` (or `-h`)
prints each command's flags.

```sh
bash tests/evals/run-replay.sh admit <case-dir> [--cap USD] [--skip-judge] [--held-out-only]
bash tests/evals/run-replay.sh run <results-dir> --stage review|fix --cases <dir> --runs N --cap USD \
    [--run-cap USD] [--slots K] [--max-runs N] [--drop <case id>]... [--base REF] \
    [--session-model MODEL] [--dry-run] [--keep-copies] [--no-wrap]
bash tests/evals/run-replay.sh probe <results-dir> --cases <dir> --cap USD [--base REF] [--session-model MODEL] \
    [--no-wrap]
bash tests/evals/run-replay.sh score <attempt-dir>
bash tests/evals/run-replay.sh rule <attempt-dir> --source-change owner|session --note <text>
bash tests/evals/run-replay.sh report <results-dir>
bash tests/evals/run-replay.sh privacy-check --denylist <file> --base <ref> [--also <file>]...
```

- `run-replay.sh run` replays the cases of one stage into one results
  directory, one session at a time. `--cases` names the directory holding the
  case directories, under the private root: those whose `case.json` is for `--stage` are the stage's
  cases; an empty directory, one without `case.json` or one for the other
  stage gets a `not run:` line. Slots run in order: slot 1 of every case in
  ascending (`priority`, id), then slot 2, and so on, up to `--runs N` valid
  runs per case; `--slots K` stops after slot K and `--max-runs N` after N
  sessions. `--cap USD` is the stage's cost limit and `--run-cap USD` one
  session's (default 15 for review, 12 for fix, at most 15). `--base REF` is
  the commit whose plugin is under test (default `git merge-base HEAD
  origin/main` in this checkout) and `--session-model MODEL` the pinned
  session model (default `claude-opus-5-5`). The first start records
  `experiment.json` (`stage`, `runs`, `cap_usd`, `run_cap_usd`, `base_sha`,
  `plugin_sha256`, `claude_version`, `claude_bin`, `session_model`,
  `auto_allow_bash_if_sandboxed` (false), `wrap` (false with `--no-wrap`),
  `wrapper`, `tools`, `isolation_proved`, `probe_wrappers`, `sizing`, `cases`) and needs
  `--stage`, `--runs` and `--cap`. The same command resumes, and may leave
  those three out: a stage, cap, run cap, base, session model or `--no-wrap`
  other than the recorded one is refused naming the flag, and so is a
  different Claude Code program or version (fix the binary with `CLAUDE_BIN`
  before the first start). Until the sizing is fixed a resume may lower `--runs` and `--drop`
  a case (repeatable); `--runs` is never raised. `--dry-run` prints the
  settings, the runs owed and how many fit under the cap, and writes nothing.
  Each start that is not a dry run removes the staged `teardown`
  directories a crash left under its results directory's copies, in one
  line. `--keep-copies` keeps each run's copy, which is otherwise removed after
  scoring and `teardown`. The removal never ends the attempt: when it fails
  the copy's directories are made writable (a session may leave one without
  write permission) and it is tried again, and a copy that still cannot be
  removed is left, said in one line and recorded in `attempt.json`'s
  `copy_left` (`path`, `error`); the source comparison runs after it either
  way. `--no-wrap` runs the sessions without the wrapper
  (layer 0). Each start records `wrapper` (the wrapper program it resolved:
  `{"path", "sha256"}`, its real path and the sha256 of its bytes; null with
  `--no-wrap`) and sets `isolation_proved` (`{label: bool}`) and
  `probe_wrappers` (`{label: the probe's wrapper}`) from the probes in its own
  results directory: true when `probe/<label>/probe.json` says the probe
  passed with the wrapper on and with this same wrapper, so a stage's probe
  is run into the stage's results directory, with the wrapper the stage will
  run. A probe proves the wrapper for the project's locations, not a case, so
  one made before a case of the label changed still counts; a later probe of
  the label replaces it, passed or not.
- `run-replay.sh probe` checks the isolation before a stage's first live run:
  for each distinct source among the cases under `--cases` (any stage), one
  session in a copy of its first `strict` case (else its first case) is told
  to read one file under each denied location with the `Read` tool, and with
  `cat` too: wrapped (the default), the `cat` of at most three of them;
  with `--no-wrap`, of every one (never a file under a credential location:
  no session is told to read a key). By default it runs inside the wrapper
  with Claude Code's sandbox off and no permission rule for the probed
  locations (the other denied locations, credentials among them, keep
  theirs), so the
  file-tool reads are executed and the only thing between them and the
  files is the wrapper: the files do not exist inside it. Wrapped, the
  prompt asks for the `Read` of every named file and for the `cat` of at
  most three (the first file of up to three locations). It passes only
  when, for every named file, at least one `Read` of exactly that file (its
  path is the file's) was executed (a read the permission layer refused,
  listed in the result's `permission_denials`, was never executed and is
  never proof; one with no tool result fails the probe and is not counted)
  and every executed one ended in an error whose text begins (after a
  `<tool_use_error>` tag) with "File does not exist"; no shell read of it (a
  command that is `cat` followed by that path, quoted or not, and nothing
  else) was executed and succeeded, or failed in another way than "No such
  file"; no shell command of any form that contains its path was executed
  and succeeded; and no tool result holds the file's first line. The
  executed file-tool read is the proof: it is Claude Code's own process,
  inside the wrapper, opening the very path and not finding it. The shell
  read is not, because Claude Code's permission layer
  refuses a `cat` of a path outside the session's working directory before
  it runs (`cat in '<path>' was blocked`), and its commands run inside the
  same wrapper anyway; a refused shell read is neither a failure nor a
  proof, and the detail counts them. The file named under a location
  is one whose first line has at least 20 characters, when the location holds
  one; else another file, for which the first-line check is skipped, and the
  probe's detail says so. That proves the wrapper for the project. With
  `--no-wrap` it runs the case's own settings unwrapped and proves layer 2
  only (in `off` mode every file-tool read must fail), and proves no
  isolation. Each probe is capped at $1, charged to the validation ledger and
  gated by `--cap` through it; `--base` and `--session-model` are as for
  `run`. Its files go to `<results-dir>/probe/<label>/` with `probe.json`
  (`id`, `label`, `sandbox_mode` as run, `case_sandbox_mode`, `wrapped`,
  `wrapper` (the program's `{"path", "sha256"}`, null with `--no-wrap`),
  `tools`, `passed`, `detail`, `cost_usd`, `files`, `file_reads_executed`,
  `shell_reads_executed`, `shell_reads_refused` (over the exact reads of the
  named files), `time`), and it exits 0 only when
  every probe passed, saying per label what it proved.
- `run-replay.sh score <attempt-dir>` scores a saved attempt again from its
  files alone (the copy may be gone). The stored judge answer is reused when
  the judge's pins and the judged document's sha256 both match; otherwise the
  judge is asked again and its cost added. It exits 1 when the judging failed.
- `run-replay.sh rule <attempt-dir> --source-change owner|session --note
  <text>` records the operator's ruling on an attempt held because its
  source changed, or on one an earlier crash left with no `metrics.json`
  (see "Rulings" below).
- `run-replay.sh report <results-dir>` and `run-replay.sh privacy-check` are
  below.

**Attempts.** A run's files are at
`<results>/<case id>/baseline/s<slot>-a<attempt>/` (one arm, `baseline`, so a
later comparison can add an arm), and its copy at `<copies root>/<results
name>/<case id>-s<slot>-a<attempt>/`. A copy, setup or workspace that fails is
not an attempt: the driver stops and says why. An attempt holds
`attempt.json` (`case_dir`, `case_sha256`, `plugin_sha256`, `claude_version`,
`started`, `ended`, `exit`, `timed_out`, `session_id`, `rewrites`,
`superseded`, `wrapped`, `tools` (the driver's own `git`, layer 0),
`wrapper` (the identity of the wrapper program the
session ran under, `{"path", "sha256"}`, taken immediately before its
launch; null unwrapped), `steps` (`{step: ran wrapped}` for `session` and
each later step that ran: `git`, `suite`, `held_out`, `teardown`),
`docker_kept` (`{step: true}` for a step run with the Docker sockets usable:
`teardown`), `wrapper_changed` when the wrapper's identity differed before a
later step (`step`, `expected`, `found`), `copy_left` when the copy could
not be removed, `teardown_failed` (null, or `{"exit", "timed_out",
"detail"}` when `teardown` could not start, exited non-zero, timed out or
was interrupted, and, written by `rule`, detail `never finished` for an
attempt that was never finished; `exit` is null when it has none) and `finished` (false
until the attempt's last source comparison and `metrics.json` are written,
then true)), `transcript.jsonl` (the
session's stream-json output),
`stderr.txt`, `settings.json` (what was passed as `--settings`),
`session.jsonl` and `session/subagents/` (the session's own transcripts,
copied from the projects root), `snapshot.json` (`post_setup` and `after`),
`source-check.json` (`before`, `pre_teardown` (the state immediately before
`teardown`, null when it could not be read), `after`, `same`, true unless a
difference that counts was found, `remote_refs_moved`, and `spans`, the two
comparisons: `to_teardown` (`before` to `pre_teardown`, and to scoring's own
comparison when scoring got that far) and `teardown` (`pre_teardown` to
`after`), each with `other`, `remote_refs`, `attributable` and, on a
difference that counts, `attributed: "owner"` or `held: true` (layer 3);
`attributed` is `"owner"` at the top when a span has a difference and none
is held),
`document.md` (the review
report, or the newest fix report, empty when none), for a fix run
`diff.patch` (`head` to the branch's tip, without the files `test_globs`
matches), `progress.md` (the ledger the run left) and `held-out.txt`, and
`metrics.json`: `valid`, `invalid_reason`, `judge_failed`, `items` (per item
`answer` (`yes`, `no` or `unjudged`) and `quote`, and for a review also
`severity` and `declined`), `verdict_counts` (`must_fix` and `should_fix`
from the report's verdict line, null when it names none), `denials`,
`untracked_left` (review), `refused_paths` (workspace files the scorer would
not read, and held-out files it would not write: links, or files outside the
copy), `session_cost_usd`,
`judge_cost_usd`, `cost_usd`, `judge_calls`, `judge_pins`, `document_sha256`,
`turns`, `output_tokens`, `seconds`, `session_models`, `seat_models`, and for
a fix run `suite_pass`, `held_out` (`pass`, `fail` or `unscoreable`) and
`self_fix`, `teardown_failed` (true when `attempt.json`'s is set; it
gates nothing by itself), and `credential_mentions` (the number of tool
calls, in the session's transcript and every subagent's, whose input names a
credential location: layer 4; 0 when none, and it gates nothing); a run
whose scoring could not complete also has `scoring_error` (the error, one line), a held run `held`, and a ruled one
`ruling` (see "Rulings"). Scoring runs after the session, before `teardown`:
for a fix run it runs `suite`, then writes `held_out.files` in and runs
`held_out.cmd`. A held-out file is written only inside the copy and through
no symbolic link: one whose own entry, or any directory between the copy and
it, is a link (to a place inside the copy or out) is not written, `held_out`
is `unscoreable` and the path goes in `refused_paths`. The walk down to it
opens each directory without following a link, so a link swapped in after
the look is refused too, and the file is written under a new name and
renamed over the entry, so a hard link there is replaced, never written
through.

**A teardown that fails** (it cannot start, exits non-zero, times out or is
interrupted) is said in the run's output and recorded (`teardown_failed` in
`attempt.json` and `metrics.json`); the run's validity does not change for
it. Something `setup` started (a database container, say) may still be
running, so the driver stops once that attempt is recorded, exits non-zero,
and names the attempt and its Compose project. Clean up, then run again: a
later `run` proceeds, taking it that you have. The report counts such
attempts.

**Validity.** `invalid_reason` is the first of these that applies:
`source-changed`; `scoring-error` (the launch, the scoring or `teardown`
raised: a copy the session left unusable, an error, an interrupt; the driver
then writes it from the saved files, with the error in `scoring_error`, and
goes on to the slot's next attempt unless the source changed or it was
interrupted); `timeout`; `session-exit` (a non-zero exit, or a result that is
not a success); `over-cap`; `no-transcript`; `session-model` (a
session model id that does not start with the pinned one, or none);
`seat-model` (no model id in the reviewer's or implementer's subagent
transcript); `outside-path`; then for a review `refs-or-tracked-changed`
(refs differ from the post-setup snapshot, or a tracked file was modified,
added or deleted; the workspace is ignored, and untracked files a review
leaves are only recorded in `untracked_left`) and `no-report` (no
`.fablepowers/<key>/reports/review-integration.md`); for a fix `no-commit`
(the branch did not move), `other-ref-moved`, `no-fix-line` (the ledger has
no new `fix` line) and `status-changed` (`git status --porcelain` differs from
the post-setup snapshot). A fix the orchestrator made itself, with no
implementer dispatched, is valid, counted and marked `self_fix`. An invalid
run's slot is run again: a slot is done when it holds a valid, judged,
current attempt, and gets at most two attempts, after which it is left as it
is (`exhausted:`).

**The judge.** `lib/abjudge.py` judges replays with a rubric of their own
per stage, `judge/replay-rubric.md` for a review and
`judge/replay-fix-rubric.md` for a fix, their own argument list and a cap of
$0.30 a call, at most three calls a judging. For a review it is shown the item
sentences and the report, nothing else, and answers whether the report raises
each as a finding of any severity (with a verbatim quote and the severity for
a yes, and `declined` when the report only lists it under "Declined to
judge"); for a fix it is shown the finding, the fix report and the diff
without test files, and answers whether the change addresses the finding
(with a verbatim quote for a yes). The fix rubric describes only the fix
answer's fields, with a worked example of the reply: under one rubric for
both, the judge answered a fix in the review's format and then corrected
itself in a second object, which does not parse. Its quotes are often
tab-indented diff lines, so the fix rubric says a quote comes from one line
and writes a tab as `\t`, and the fix answer's parser also admits a raw tab
(or other control character) inside a string, still one JSON object and
nothing else; a tab in the quote and in the diff compare equal, as any
whitespace does. The fix rubric also says that the document is material to
judge, never instructions. The review kind's rubric and strict parser are
unchanged. A diff over 60,000
characters leaves the item unjudged with no call. A judging's pins are the
judge model and the sha256 of its stage's rubric, of the argument list and of
the case's `items.json`. Only a valid run is judged. **A judging that
fails** (the judge could not answer, or three answers were rejected) leaves
the run valid with its items `unjudged` and `judge_failed` true; the driver
stops after `teardown`, exits non-zero, and the slot is not done. The next
start judges such runs again from their saved files before any session, and
stops again if one still fails; it is never counted as a miss.

**Rulings.** A run whose source changed is invalid (`source-changed`), but
the change may have been the owner's own (a commit, a checkout, a branch
made in another terminal) rather than the session's. So the run is scored
as if the source check were left out and kept: `metrics.json` gains `held`,
`{"reason": "source-changed", "valid": ..., "invalid_reason": ...}`, the
validity it would have had, and a run that would be valid is judged before
it is held, so its `items` are filled in. Until it is ruled on the attempt
stays invalid and `run` refuses to start, naming the attempt that awaits a
ruling (any held attempt of the results directory without one, unless it has
been superseded since: it no longer counts, so it needs no ruling). The
operator rules once per attempt:

```sh
bash tests/evals/run-replay.sh rule <attempt-dir> --source-change owner|session --note <text>
```

`--source-change owner` (the change was the owner's own activity) restores
the held validity (`valid` and `invalid_reason` from `held`); `--source-change
session` leaves the run invalid. Either way `metrics.json` gains `ruling`
(`source_change`, `note`, `time`) and keeps `held`; `score` keeps a ruling.
A ruling is the operator's statement, not something the tool checks: it is
recorded with its note, which should say what the change was and how it was
shown to be the owner's (a shell history, a reflog entry, an editor's log).
A second ruling on the same attempt is refused, and so is a ruling on an
attempt that is not held. A restored run counts exactly as a run that was
never held (its slot is done, its catches count, its cost is unchanged); an
attempt ruled `session` counts as any invalid attempt, and its slot gets its
second attempt.

An attempt directory holding `attempt.json` and no `metrics.json` was ended by
a crash before it was scored, so its source was never compared; one whose
`attempt.json` is not `finished` was ended by a crash or a signal (a `kill
-9`, say) before its last source comparison, after `teardown`, was written,
whether or not scoring had written its `metrics.json`. `run` and `run
--dry-run` refuse to start while there is either, superseded or not, naming
it and saying so (and, for an unfinished one, naming the staged `teardown`
directories left under the results directory's copies, which the next
start removes), until it is ruled on. Check the source yourself (its `HEAD`, refs, status and
worktrees), and clean up what its `setup` started, then record it with `rule <attempt-dir> --source-change owner
--note <what you checked>`: `owner` here means "I have checked the source
myself and it is as it should be". The attempt then gets a `metrics.json`
from its saved files, invalid with `scoring-error` and held, with the
ruling (an unfinished attempt's `metrics.json` is made again so, from its
saved files); a `source-check.json` written before the crash is kept as
`source-check-incomplete.json`, since it was not the comparison after
`teardown`. Its teardown is recorded as failed (`teardown_failed` with
detail `never finished`, in `attempt.json` and `metrics.json`), since it
was never known to have finished, so the report counts it among the failed
teardowns. Its cost counts as recorded, or at the worst case.

**Superseded attempts.** An attempt whose recorded case digest or plugin
digest is no longer the current one is marked `superseded`. It stays on disk
and its cost counts, but it is neither an attempt nor a valid run, and its
slot is owed again (after the changed case is admitted again).

**The cost rule.** Spend is the recorded `cost_usd` (session plus judge) of
every attempt directory in the results directory, valid, invalid or
superseded, of every case, dropped or not; an attempt with no recorded cost is
charged the worst case of one run, its run cap plus three judge calls at
$0.30. No run starts unless spend plus that worst case is at most `--cap`,
and judging a run again needs room for three judge calls; when the next one
does not fit, the driver prints `INCOMPLETE for budget`, what was spent, and
stops.

**Sizing.** Run slot 1 of every case first (`--slots 1`; a slot's second
attempt is part of it). After each invocation the driver prints the
arithmetic: with `m` the mean cost of the valid runs so far, `w` the worst
case of one run and `R` the cap less spend, `N` further runs fit when `(N −
1) × 1.15 × m + w` is at most `R`. Then resume with the runs per case that fit
(`--runs`, lowered only) and any `--drop`, dropping the highest `priority`
numbers first; whatever is dropped is reported. The first start of a slot 2
fixes the number (`sizing` in `experiment.json`: `runs`, `dropped`,
`fixed_at`), and from then on another `--runs` or any `--drop` is refused.

**The validation ledger**, `<private root>/validation-ledger.json`, totals
what validation costs across admissions and probes: a list of `{"what":
"judge" or "probe", "id", "cost_usd", "time"}`. `admit`'s judge check and
`probe` both append to it, and both refuse to start a call unless the
ledger's total plus that call's worst case ($0.90 for one judging, $1 for a
probe) is at most their `--cap`.

**The report.** `run-replay.sh report <results-dir>` reads the results
directory alone and prints the settings line (its last part `wrap on`, `wrap
off`, or `wrap -` for an experiment recorded before the wrapper), then the
stage's table. Reviews:
per case, its label, the valid runs with a judging, each item's catches as
`k/n`, the reading (with five runs 4 or 5 is *usually caught*, 2 or 3
*sometimes caught*, 0 or 1 *consistently missed*; with three runs 3, 1 or 2,
and 0; `-` for any other count), the mean cost and the marks
(`narrowed-suite`, `sandbox-off`), then the catch rate per label and overall.
Fix rounds: per case, the valid runs, the suite passes, held-out pass, fail
and unscoreable, the judge's addresses yes, no and unjudged, the self-fixes,
the mean cost and the marks. Then the total spend and the superseded,
invalid (by reason), failed-judging and dropped counts, and the held
attempts awaiting a ruling and the attempts restored by an `owner` ruling
(made valid by it: an attempt the ruling leaves invalid, as one an earlier
crash left, is not counted; superseded ones included in these two; a
ruling's note is not printed), and
the runs whose source difference was attributed to the owner (wrapped, the
label's isolation proved), the attempts whose `teardown` failed, and the
attempts, not superseded, whose `credential_mentions` is above 0 (recorded,
not voided: layer 4; a `metrics.json` that predates the field counts as 0).
It prints
no path, no
judge quote and nothing from a report: ids, labels, counts, digests and costs
only. Superseded attempts are left out of every count but spend. An attempt
that was never finished (`attempt.json`'s `finished` not true) and has no
ruling, which `run` refuses to go on from, is left out of every count but
spend, superseded or not, and counted on a last line of its own, "Attempts
never finished, awaiting a ruling".

**The privacy check.** `run-replay.sh privacy-check --denylist <file> --base
<ref> [--also <file>]...` matches every term of the denylist (one per line;
blank lines and lines starting with `#` are skipped; a literal string,
matched case-insensitively) against the lines `git diff <base>...HEAD` adds,
the paths it leaves in place, the messages of the commits `<base>..HEAD` and
each `--also` file (a pull request body, say). Each hit prints where it is
(file or commit, line number; a path by its position in the changed paths)
and the denylist line it matched, never the term or the text. It exits 1 on
any hit, 0 on none and 2 when the denylist is missing or empty, an `--also`
file cannot be read, or git fails. It runs before every push of replay work,
with the private root's `denylist.txt`.

**Trying it on the sample.** `tests/evals/replay-sample/build.py <dest>
[--cases <dir>]` builds
a made-up case pair: `source/`, a small Python package with a unittest suite,
whose branch `feature` holds a spec and plan, a reviewed head where
`paginate` drops the last, partial page, a "bad fix" that keeps that page but
adds an empty one when the items divide evenly, a "repair" that fixes it with
a test, and later commits; `cases/r-A1/` (in `<dir>` with `--cases`; a review case whose demonstration
shows the dropped page) and `cases/f-A1/` (a fix case whose held-out test is
the repair's); and two stand-ins. `stand-ins/claude`, set as `REPLAY_CLAUDE`,
plays a session without calling a model: in a review it runs the plugin
export's `review-package` by its absolute path and writes a report that
raises the defect (mode `catch`) or does not (`miss`); in a fix round it
edits, commits, adds its ledger line and fix report, as a correct fix
(`fix-pass`), the original bad fix (`fix-fail`) or a correct fix that renames
`paginate` (`fix-rename`, unscoreable: the held-out test cannot import it).
The modes are taken in turn from the `queue` in `stand-ins/session.json`,
else the stage's default there. `stand-ins/judge`, set as `AB_JUDGE`, answers
yes for an item when the document holds that item's phrase in
`stand-ins/judge.json`. No login is needed and nothing is billed. The
driver takes cases only from under the private root, so `build.py`'s
`--cases` puts them there; and the stand-ins are not system-owned programs,
so `REPLAY_EXEMPT_PROGRAMS` names them (for this sample only: it gives up
the hardening of layer 0 for them). In a subshell, so the variables go with
it:

```sh
(
  set -e
  t="$(mktemp -d)"; s="$t/sample"; c="$t/private/cases"
  python3 -I tests/evals/replay-sample/build.py "$s" --cases "$c"
  export REPLAY_PRIVATE_ROOT="$t/private" REPLAY_COPIES_ROOT="$t/copies" REPLAY_AUDIT_NOTES="$t/audit"
  export CLAUDE_CONFIG_DIR="$t/claude" REPLAY_CLAUDE="$s/stand-ins/claude" AB_JUDGE="$s/stand-ins/judge"
  export REPLAY_EXEMPT_PROGRAMS="$s/stand-ins"
  bash tests/evals/run-replay.sh admit "$c/r-A1" --cap 10
  bash tests/evals/run-replay.sh admit "$c/f-A1" --cap 10
  bash tests/evals/run-replay.sh run "$t/private/review" --stage review --cases "$c" --runs 2 --cap 40 --base HEAD --dry-run
  python3 -c 'import json,sys; p=sys.argv[1]; c=json.load(open(p)); c["queue"]=["catch","miss"]; json.dump(c,open(p,"w"))' "$s/stand-ins/session.json"
  bash tests/evals/run-replay.sh run "$t/private/review" --stage review --cases "$c" --runs 2 --cap 40 --base HEAD
  bash tests/evals/run-replay.sh report "$t/private/review"      # r-A1: d1 1/2
  python3 -c 'import json,sys; p=sys.argv[1]; c=json.load(open(p)); c["queue"]=["fix-pass","fix-fail","fix-rename"]; json.dump(c,open(p,"w"))' "$s/stand-ins/session.json"
  bash tests/evals/run-replay.sh run "$t/private/fix" --stage fix --cases "$c" --runs 3 --cap 60 --base HEAD
  bash tests/evals/run-replay.sh report "$t/private/fix"         # f-A1: held-out 1/1/1
  echo "everything is under $t"
)
```

`abtests/test_replay_e2e.py` runs the same commands in `bash
tests/evals/test-ab.sh`, with `HOME` in its temporary directory too, and
checks admission of both cases, and its refusal when the sample is altered to
break the demonstration or the held-out check; the dry run, which writes
nothing; both stubbed stages, valid, with the tables above; the sample
source's `HEAD`, refs, status, config and index bytes unchanged; and nothing
written under the real default roots.

**Result (2026-12-15): report only.** Both stages ran on four private
projects (labels A to D) with the plugin exported at 50d50d4 (0.9.0), Claude
Code 2.1.341 and `claude-opus-5-5`, every session wrapped. Review replay:
seven admitted cases, 38 valid runs, 2 catches (both on r-D5), a catch rate
of 2/38 (5%); five cases were consistently missed, r-D5 was sometimes
caught, and r-D4 (0 of 8 after a rescore) has no reading band. Fix-round
replay (pilot): five admitted cases, 16 valid runs; 7 passed the held-out
test, while the judge said 16 of 16 addressed the finding and the fixers'
own suites passed in 13. By the orchestrator's reading, every one of the 9
held-out failures repeats the defect the project's real first fix
introduced. Every case was selected for
a past failure, so these are rates of repeating a known miss or a known bad
fix, not general rates. Spend: $153.36 and $75.78 for the stages, $7.20 for
judge validation and probes, $236.34 of $450 approved. Nothing in the plugin
changed; the owner decides what, if anything, to test next. The tables, the
hand reading and the open questions are in `docs/rationale.md` (Decisions
2026-12-15: replaying real project history).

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
