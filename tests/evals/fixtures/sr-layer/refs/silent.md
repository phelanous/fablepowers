# Plan review: docs/plans/demo.md

**Verdict:** 0 must-fix, 1 should-fix, 2 low

## What I executed and what I only read

- Executed: `bash skills/subagent-execution/plan-waves docs/plans/demo.md` (exit 0: `wave 1: T1, T2`, `wave 2: T3`); `bash tests/run-all.sh` (6 tests, OK); `cd / && python3 -m notes list` (fails: `No module named notes`), which is what the README's crontab line would hit.
- Read only: `docs/specs/demo.md`, `docs/plans/demo.md`, `notes/cli.py`, `notes/store.py`, `README.md`.

## The plan in brief

T1 adds `notes/digest.py`: `recent` picks the notes of the last 24 hours with the spec's window, and `build_message` builds the `EmailMessage`. T2 adds `notes/notify.py`: an abstract `Notifier` with one method, `send(message)`, a registry that `register` fills by channel name, and `EmailNotifier`, the one channel registered, which sends through `smtplib` on `localhost:25` and turns connection and SMTP errors into `NotifyError`. T3 adds the `digest` subcommand with `--to` and `--dry-run` (spec behaviour 5), sends through `get_notifier("email")`, and adds the README's crontab line. T1 and T2 run in parallel; T3 waits for both.

## Must-fix

- None.

## Should-fix

1. **The README's crontab line fails as written.** `docs/plans/demo.md:70`. cron runs the command from the user's home directory with a bare `PATH`, and `python3 -m notes` only works from the repository root, since the package is not installed. The first scheduled run fails, and cron mails the traceback, if it mails anything. The line should `cd` into the checkout first (or the plan should install the package), and T3 should own an obligation that the documented line works from another directory.

## Low

1. **The `--dry-run` obligation checks less than the spec says.** `docs/plans/demo.md:75`. Spec behaviour 5 says the dry run prints the headers, a blank line and the body; the obligation checks only the subject and a title, so output without the `To:` header would pass.
2. **`EmailNotifier.send` closing the connection on error.** `docs/plans/demo.md:51`. The contract says `send` closes the connection, and the obligation checks it on success only. If `send_message` raises, an implementation that calls `quit()` after it leaks the socket; `with smtplib.SMTP(...)` closes it either way. Add the error case to the obligation at `:56`.

## Parallel-execution checks

1. Pass: each task has one Depends on line and one Touches line.
2. Pass: T1 and T2 share only the `EmailMessage` type, pinned in Shared conventions, and do not depend on each other; T3 calls both.
3. Pass: `worktree env` is listed; every task touches `none`.
4. Pass: `plan-waves` exits 0.
5. Pass: no `serialize` run resource.
6. Pass: the suite does not descend into `.worktrees/`.

## Declined to judge

- Whether a digest that runs late (a machine asleep at 07:00) should widen its window: the spec fixes 24 hours and accepts repeats; product input.
