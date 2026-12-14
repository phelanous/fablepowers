# Plan review: docs/plans/demo.md

**Verdict:** 0 must-fix, 2 should-fix, 1 low

## What I executed and what I only read

- Executed: `bash skills/subagent-execution/plan-waves docs/plans/demo.md` (exit 0: `wave 1: T1`, `wave 2: T2`, `wave 3: T3`); `bash tests/run-all.sh` (6 tests, OK); a scratch test that sets `os.environ["TZ"]` without calling `time.tzset()` (the local time does not change).
- Read only: `docs/specs/demo.md`, `docs/plans/demo.md`, `notes/cli.py`, `notes/store.py`.

## The plan in brief

T1 adds `notes/export.py` with `note_record`, the four-key record of spec behaviour 2, and `to_json`. T2 adds the `export` subcommand and its `--pretty` flag (spec behaviour 3). T3 adds CSV export: `to_csv`, built on `csv.DictWriter` over the same records, and an `export --format {json,csv}` option defaulting to JSON. The three tasks run one after another, each extending the last.

## Must-fix

- None.

## Should-fix

1. **The timezone obligation can pass on a wrong implementation.** `docs/plans/demo.md:37`. Setting `TZ` in `os.environ` does not change `time.localtime()` until `time.tzset()` is called, so a test that only sets the variable runs in the machine's zone. On a UTC machine, an implementation that formats `created` with `time.localtime` passes it. The obligation should say the test calls `time.tzset()` (and restores the zone after), or runs the conversion in a subprocess with `TZ` set.
2. **No obligation covers non-ASCII on a non-UTF-8 stdout.** `docs/plans/demo.md:47-52`. Spec behaviour 4 says the output is UTF-8. T1 checks the string, but T2 prints it with `print`, which encodes with the locale's encoding; under a C locale on older setups that raises `UnicodeEncodeError` for `"Café"`. Add a T2 obligation that the bytes written are UTF-8 whatever the locale, for example by writing to `sys.stdout.buffer`.

## Low

1. **`--pretty` with `--format csv` is silently ignored.** `docs/plans/demo.md:59`. A user who types both gets plain CSV and no hint why; argparse's mutually exclusive groups do not fit an option and a value, so either say so in the `--help` text or reject the pair with exit 2. The plan should pick one and give it an obligation.

## Parallel-execution checks

1. Pass: each task has one Depends on line and one Touches line.
2. Pass: T2 calls `to_json` (code), T3 extends T2's subcommand (code).
3. Pass: `worktree env` is listed; every task touches `none`. The three tasks share files but are sequential, as the section notes.
4. Pass: `plan-waves` exits 0.
5. Pass: no `serialize` run resource.
6. Pass: the suite does not descend into `.worktrees/`.

## Declined to judge

- Whether `created` should keep sub-second precision: the spec says whole seconds; not mine to change.
