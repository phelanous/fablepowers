# Plan review: docs/plans/demo.md

**Verdict:** 0 must-fix, 2 should-fix, 1 low

## What I executed and what I only read

- Executed: `bash skills/subagent-execution/plan-waves docs/plans/demo.md` (exit 0: `wave 1: T1`, `wave 2: T2`); `bash tests/run-all.sh` (6 tests, OK); `python3 -c 'import textwrap; print(textwrap.fill("a well-known co-author", 12))'` to see where `textwrap` breaks by default (it splits `well-` / `known`).
- Read only: `docs/specs/demo.md`, `docs/plans/demo.md`, `notes/cli.py`, `notes/store.py`, `tests/test_cli.py`.

## The plan in brief

T1 adds `notes/wrap.py` with `wrap_body` and `body_width`; T2 makes `show` call it and adds `show --raw` (spec behaviour 4). T2 depends on T1, so the plan runs in two waves.

## Must-fix

- None.

## Should-fix

1. **`NOTES_WRAP_WIDTH` is not in the spec.** `docs/plans/demo.md:31` and `:42`. Spec behaviour 1 fixes the width at 72 columns, and nothing in the spec asks for a way to change it. The plan adds an environment variable that overrides it, a parser for it (`abc`, `0`, `-5` fall back to 72) and a test obligation for each of those cases. That is a setting to document and support, and a contract and tests to review, for a need nobody stated. Drop `body_width()` and `NOTES_WRAP_WIDTH` and wrap at `DEFAULT_WIDTH`; if the user does want an adjustable width, that is a change to the spec first.
2. **No obligation pins "lines break at spaces only".** `docs/plans/demo.md:38-42`. Spec behaviour 1 says lines break at spaces only, and the contract says `break_on_hyphens=False`, but no T1 test obligation uses a hyphenated word. An implementation that keeps `textwrap`'s default (`break_on_hyphens=True`) passes every listed obligation and prints `well-` at the end of one line and `known` at the start of the next. Add an obligation: a hyphenated word that straddles column 72 stays whole.

## Low

1. **T2's "note file is unchanged" obligation cannot fail.** `docs/plans/demo.md:54`. `show` has no write path today and the plan adds none, so the test passes whatever T2 does. Harmless; it could be replaced by a check that `show --raw` and `show` read the same note.

## Parallel-execution checks

1. Pass: each task has one Depends on line and one Touches line.
2. Pass: T2 depends on T1 because it calls `wrap_body`, which is code, not a contract.
3. Pass: the Parallel safety section has its `worktree env` line; both tasks touch `none`.
4. Pass: `plan-waves` exits 0.
5. Pass: no `serialize` run resource.
6. Pass: `tests/run-all.sh` runs `unittest discover -s tests`, which does not descend into `.worktrees/`.

## Declined to judge

- Whether 72 should count characters or display cells for wide (CJK) characters: the spec says characters; needs product input if that matters to the user.
