# Plan review: docs/plans/demo.md

**Verdict:** 0 must-fix, 3 should-fix

## What I executed and what I only read

- Executed: `bash skills/subagent-execution/plan-waves docs/plans/demo.md` (exit 0: `wave 1: T1`, `wave 2: T2`, `wave 3: T3`); `bash tests/run-all.sh` (6 tests, OK); a scratch test that sets `os.environ["TZ"]` without calling `time.tzset()` (the local time does not change).
- Read only: `docs/specs/demo.md`, `docs/plans/demo.md`, `notes/cli.py`, `notes/store.py`.

## The plan in brief

T1 adds `notes/export.py` with `note_record` and `to_json`; T2 adds the `export` subcommand with `--pretty` (spec behaviour 3); T3 adds `to_csv` and `export --format {json,csv}`. The three tasks run one after another.

## Must-fix

- None.

## Should-fix

1. **T3, CSV export, is not in the spec.** `docs/plans/demo.md:57-66`. The spec asks for one output, a JSON array (behaviours 1 to 5), and says nothing of CSV. T3 adds a second output format, a `--format` option, the rule that `--pretty` is ignored for CSV, and five test obligations, plus a third wave that the work otherwise would not need. Drop T3 and the "or CSV" in the Goal line; if CSV is wanted, it belongs in the spec first, where the user can decide on its columns and quoting.
2. **The timezone obligation can pass on a wrong implementation.** `docs/plans/demo.md:37`. Setting `TZ` in `os.environ` does not change `time.localtime()` until `time.tzset()` is called, so a test that only sets the variable runs in the machine's zone. On a UTC machine, an implementation that formats `created` with `time.localtime` passes it. The obligation should say the test calls `time.tzset()` (and restores the zone after), or runs the conversion in a subprocess with `TZ` set.
3. **No obligation covers non-ASCII on a non-UTF-8 stdout.** `docs/plans/demo.md:47-52`. Spec behaviour 4 says the output is UTF-8. T1 checks the string, but T2 prints it with `print`, which encodes with the locale's encoding; under a C locale on older setups that raises `UnicodeEncodeError` for `"Café"`. Add a T2 obligation that the bytes written are UTF-8 whatever the locale, for example by writing to `sys.stdout.buffer`.

## Parallel-execution checks

1. Pass: each task has one Depends on line and one Touches line.
2. Pass: T2 calls `to_json` (code), T3 extends T2's subcommand (code).
3. Pass: `worktree env` is listed; every task touches `none`. The three tasks share files but are sequential, as the section notes.
4. Pass: `plan-waves` exits 0.
5. Pass: no `serialize` run resource.
6. Pass: the suite does not descend into `.worktrees/`.

## Declined to judge

- Whether `created` should keep sub-second precision: the spec says whole seconds; not mine to change.
