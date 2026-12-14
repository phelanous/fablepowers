# Live evals

Headless Claude Code runs on small fixture repos: evals 6–10 cover the 0.8.0
parallel-execution rules (that spec's "How we'll know it works", items 6–10),
evals 11 and up the 0.8.1 review-cycle rules (the review-cycle-cap spec's
items 1–5), and the eval 12 states also the 0.8.2 escalation past a cycle's
second re-review (the review-cap-escalation spec's items 1–3). They are **manual runs, not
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
directory for the checker.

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
`fablepowers:finishing-a-development-branch` or the reviewer agent; record the result. A failing assertion is evidence about the skill
text or the checker; don't loosen the assertion to make it pass.

## The implementer A/B experiment

The four `ab-*` fixtures compare two plugin directories that differ only in `agents/implementer.md`:
the base commit (baseline) and the base commit with this checkout's seat file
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
bash tests/evals/run-ab.sh <results> --dry-run      # the base commit, the runs owed and how many fit the cost limit; writes nothing
bash tests/evals/run-ab.sh <results>                # runs them; the same command resumes
python3 -I tests/evals/ab-compare.py <results>      # the table and VERDICT: KEEP, DROP (...) or INCOMPLETE (...)
```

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
  seat now says, and a stored copy that no longer matches its sha256 is
  refused. (Results recorded before the copy existed rebuild the candidate
  from this checkout's seat, which must still match.) Once no run is owed, or
  a budget stop leaves runs owed that can never fit, the driver prints the
  clean-up, `rm -rf` of `<results>-arms`.
- Each session runs from a fresh fixture repo under the system temp
  directory; the runner starts from `/`, and `run-eval.sh` launches `claude`
  without `OLDPWD`, `EVAL_*`, `CLAUDE_BIN` or `AB_RUNNER`
  (`FABLEPOWERS_PYTHON` is kept: the plugin's approval gate and plan-waves
  read it in the session). Every other variable of the caller's environment
  passes through. Started from inside a Claude Code session, the eval
  sessions inherit that host session's variables, some of which name the
  checkout (`GIT_CEILING_DIRECTORIES`, `CLAUDE_CODE_CHILD_NOTES_DIR`), and
  the scrub does not remove them; so start an experiment from a plain
  terminal, not from inside a Claude Code session. That is not a sandbox:
  the plugin directory is on the session's command line, the other arm sits
  beside it, and the file-read tool is unconfined. So after the experiment,
  before trusting the table, search every transcript (`session.jsonl` and
  `session/subagents/` in each attempt directory) for reads outside the
  fixture repo, the session's own plugin directory and the session's own
  scratch directory (sessions may legitimately write scripts there).
- Each run is capped at $2. The experiment stops at **$45** of recorded cost,
  $3 of it reserved for the eval 9 guard, so the A/B cells stop at $42; a run
  that recorded no cost counts as $2. `--max-runs N` starts at most N runs
  (with `--dry-run`, lists at most N; the owed count is still every run).
- Rescore a saved attempt (a defective run, or after a fix to the measures):
  `python3 -I tests/evals/lib/abmetrics.py score --repo "$(cat <attempt>/repo-path.txt)" --out <attempt> --fixture tests/evals/fixtures/<fixture> --arm <arm> --slot N --attempt N`.
  It keeps the attempt's recorded `claude_version` unless `EVAL_CLAUDE_VERSION`
  is set. Rescoring needs the fixture repository named in `repo-path.txt`,
  which `run-eval.sh` keeps under the system temp directory: rescore a
  defective run before that directory is cleared (a reboot may clear it). The
  driver counts a saved attempt as done either way, so a run that can no
  longer be rescored stays as it is.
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

`checker-fixtures/build.py` generates the
cases; after changing it, run `python3 -I tests/evals/checker-fixtures/build.py`
to rewrite them (the test fails while they differ). No login needed.
