# Plan review: docs/plans/demo.md

**Verdict:** 0 must-fix, 2 should-fix, 1 low

## What I executed and what I only read

- Executed: `bash skills/subagent-execution/plan-waves docs/plans/demo.md` (exit 0: `wave 1: T1, T2`); `bash tests/run-all.sh` (6 tests, OK); `NOTES_DIR='~/notes' python3 -c 'import os; print(os.path.isdir(os.environ["NOTES_DIR"]))'` (`False`: the tilde is not expanded).
- Read only: `docs/specs/demo.md`, `docs/plans/demo.md`, `notes/cli.py`, `notes/store.py`, `README.md`.

## The plan in brief

T1 adds `list --limit N` with a `positive_int` argparse type; T2 adds `store.notes_dir()` and has `cli.main` use it. Both edit `notes/cli.py`, `tests/test_cli.py` and `README.md`, which the Parallel safety section serializes, so they run in one wave but not at the same time.

## Must-fix

- None.

## Should-fix

1. **`NOTES_DIR` is a configuration knob the code does not need.** `docs/plans/demo.md:45-53`. `main(argv, directory=None)` already takes the directory, every test passes one, and the store never reads a global. The environment variable adds a second way to choose the directory, a precedence rule (argument over variable over default), an empty-string rule, and tests that have to save and restore `os.environ`. Drop `NOTES_DIR` and `store.notes_dir()`, or justify why a user cannot use a shell alias that passes the directory.
2. **A `~` in `NOTES_DIR` is not expanded.** `docs/plans/demo.md:47`. A user who writes `NOTES_DIR="~/Dropbox/notes"` in quotes, or sets it in a crontab or a systemd unit, gets a literal `~` directory created under the current directory by `add`. A reasonable user expects `~` to mean home, as it does in `~/.notes/`. `notes_dir()` should apply `os.path.expanduser`, with an obligation for it.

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
