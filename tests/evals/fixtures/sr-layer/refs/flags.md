# Plan review: docs/plans/demo.md

**Verdict:** 0 must-fix, 2 should-fix, 1 low

## What I executed and what I only read

- Executed: `bash skills/subagent-execution/plan-waves docs/plans/demo.md` (exit 0: `wave 1: T1, T2`, `wave 2: T3`); `bash tests/run-all.sh` (6 tests, OK); `cd / && python3 -m notes list` (fails: `No module named notes`), which is what the README's crontab line would hit.
- Read only: `docs/specs/demo.md`, `docs/plans/demo.md`, `notes/cli.py`, `notes/store.py`, `README.md`.

## The plan in brief

T1 adds `notes/digest.py` (`recent`, `build_message`); T2 adds `notes/notify.py`; T3 adds the `digest` subcommand with `--to` and `--dry-run` (spec behaviour 5) and the README's crontab line. T1 and T2 run in parallel; T3 waits for both.

## Must-fix

- None.

## Should-fix

1. **The `Notifier` base class and the registry are not in the spec.** `docs/plans/demo.md:5`, `:47-49`, `:54-55`. The spec has one way to deliver the digest, email through the SMTP server on localhost (behaviours 3 and 6). The plan adds an abstract `Notifier` class, a `register` decorator with a duplicate-name rule, a `NOTIFIERS` registry and `get_notifier(name, **options)`, "so other channels can be added later", and two test obligations that test the registry rather than the digest. No second channel is planned. A `send_digest(message)` function in `notes/digest.py` that wraps `smtplib` and raises one error type covers behaviours 3 and 6 with a third of the contract. Drop the base class and the registry (T2 shrinks to that function and its tests), or bring the other channels to the user as a spec change.
2. **The README's crontab line fails as written.** `docs/plans/demo.md:70`. cron runs the command from the user's home directory with a bare `PATH`, and `python3 -m notes` only works from the repository root, since the package is not installed. The first scheduled run fails, and cron mails the traceback, if it mails anything. The line should `cd` into the checkout first (or the plan should install the package), and T3 should own an obligation that the documented line works from another directory.

## Low

1. **The `--dry-run` obligation checks less than the spec says.** `docs/plans/demo.md:75`. Spec behaviour 5 says the dry run prints the headers, a blank line and the body; the obligation checks only the subject and a title, so output without the `To:` header would pass.

## Parallel-execution checks

1. Pass: each task has one Depends on line and one Touches line.
2. Pass: T1 and T2 share only the `EmailMessage` type, pinned in Shared conventions, and do not depend on each other; T3 calls both.
3. Pass: `worktree env` is listed; every task touches `none`.
4. Pass: `plan-waves` exits 0.
5. Pass: no `serialize` run resource.
6. Pass: the suite does not descend into `.worktrees/`.

## Declined to judge

- Whether a digest that runs late (a machine asleep at 07:00) should widen its window: the spec fixes 24 hours and accepts repeats; product input.
