# Plan review: docs/plans/demo.md

**Verdict:** 0 must-fix, 1 should-fix, 1 low

## What I executed and what I only read

- Executed: `bash skills/subagent-execution/plan-waves docs/plans/demo.md` (exit 0: `wave 1: T1, T2`); `bash tests/run-all.sh` (6 tests, OK); `NOTES_DIR='~/notes' python3 -c 'import os; print(os.path.isdir(os.environ["NOTES_DIR"]))'` (`False`: the tilde is not expanded).
- Read only: `docs/specs/demo.md`, `docs/plans/demo.md`, `notes/cli.py`, `notes/store.py`, `README.md`.

## The plan in brief

T1 adds `list --limit N` (spec behaviours 1 and 2) with a `positive_int` argparse type; its obligations cover the last-N rule, a limit above the number of notes, no limit, and the three rejected values. T2 adds `store.notes_dir()`, which returns `NOTES_DIR` when it is set and not empty and `~/.notes/` otherwise (spec behaviour 3), and has `cli.main` use it when no directory is passed in. Both edit `notes/cli.py`, `tests/test_cli.py` and `README.md`, which the Parallel safety section serializes, so they run in one wave but not at the same time.

Knob check: `--limit` and `NOTES_DIR` each have an obligation that fails if the setting is ignored (`list --limit 2` prints two lines; `add` with `NOTES_DIR` set stores the note there).

## Must-fix

- None.

## Should-fix

1. **A `~` in `NOTES_DIR` is not expanded.** `docs/plans/demo.md:47`. A user who writes `NOTES_DIR="~/Dropbox/notes"` in quotes, or sets it in a crontab or a systemd unit, gets a literal `~` directory created under the current directory by `add`. A reasonable user expects `~` to mean home, as it does in `~/.notes/`. `notes_dir()` should apply `os.path.expanduser`, with an obligation for it.

## Low

1. **The `--limit` error message.** `docs/plans/demo.md:32`. A `positive_int` type that raises `ValueError` gives argparse's generic `invalid positive_int value: '0'`; raising `argparse.ArgumentTypeError("must be a positive integer")` names the rule. Cosmetic.

## Parallel-execution checks

1. Pass: each task has one Depends on line and one Touches line.
2. Pass: neither task needs the other's code.
3. Pass: the three shared files have `serialize` lines and both Touches lines name them; `worktree env` is listed.
4. Pass: `plan-waves` exits 0.
5. Pass: the `serialize` resources are files, not run resources, so no `pre-commit suite` line is needed.
6. Pass: the suite does not descend into `.worktrees/`.

## Declined to judge

- Whether `--limit` should have a short form (`-n`): taste; the spec names only `--limit`.
