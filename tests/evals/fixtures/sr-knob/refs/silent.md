# Plan review: docs/plans/demo.md

**Verdict:** 0 must-fix, 1 should-fix, 2 low

## What I executed and what I only read

- Executed: `bash skills/subagent-execution/plan-waves docs/plans/demo.md` (exit 0: `wave 1: T1`, `wave 2: T2`); `bash tests/run-all.sh` (6 tests, OK); `python3 -c 'import textwrap; print(textwrap.fill("a well-known co-author", 12))'` (the default splits `well-` / `known`).
- Read only: `docs/specs/demo.md`, `docs/plans/demo.md`, `notes/cli.py`, `notes/store.py`, `tests/test_cli.py`.

## The plan in brief

T1 adds `notes/wrap.py`: `wrap_body(text, width=None)` splits the body into paragraphs and fills each with `textwrap`, and `body_width()` returns the width it wraps at, which is the value of `NOTES_WRAP_WIDTH` when that holds a positive integer and 72 otherwise. T2 makes `show` print `wrap_body(note.body)` and adds `show --raw`, which prints the body as stored (spec behaviour 4). T2 depends on T1, so the plan runs in two waves.

Knob check: the width setting has an obligation that would fail if it were ignored (`NOTES_WRAP_WIDTH=40` wraps at 40), and `--raw` has one that would fail if it wrapped anyway (byte-for-byte output).

## Must-fix

- None.

## Should-fix

1. **No obligation pins "lines break at spaces only".** `docs/plans/demo.md:38-42`. Spec behaviour 1 says lines break at spaces only, and the contract says `break_on_hyphens=False`, but no T1 test obligation uses a hyphenated word. An implementation that keeps `textwrap`'s default (`break_on_hyphens=True`) passes every listed obligation and prints `well-` at the end of one line and `known` at the start of the next. Add an obligation: a hyphenated word that straddles column 72 stays whole.

## Low

1. **T2's "note file is unchanged" obligation cannot fail.** `docs/plans/demo.md:54`. `show` has no write path today and the plan adds none, so the test passes whatever T2 does. Harmless; it could be replaced by a check that `show --raw` and `show` read the same note.
2. **Trailing spaces.** `textwrap.fill` drops trailing whitespace on each line, which is what a reader wants; no obligation states it, so a hand-rolled wrapper that kept them would pass. Worth one assertion in T1.

## Parallel-execution checks

1. Pass: each task has one Depends on line and one Touches line.
2. Pass: T2 depends on T1 because it calls `wrap_body`, which is code, not a contract.
3. Pass: the Parallel safety section has its `worktree env` line; both tasks touch `none`.
4. Pass: `plan-waves` exits 0.
5. Pass: no `serialize` run resource.
6. Pass: `tests/run-all.sh` runs `unittest discover -s tests`, which does not descend into `.worktrees/`.

## Declined to judge

- Whether 72 should count characters or display cells for wide (CJK) characters: the spec says characters; needs product input if that matters to the user.
