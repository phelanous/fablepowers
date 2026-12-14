# Wrapped note bodies Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** `notes show` prints note bodies wrapped at 72 columns, and `--raw` prints them as stored.
**Architecture:** A wrapping module, `notes/wrap.py`, built on `textwrap`, with its own unit tests; the `show` subcommand in `notes/cli.py` calls it unless `--raw` is given.
**Implementer:** implementer
**Max parallel:** 4
**Branch:** `main` (this checkout is the plan worktree).

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/wrap.py`, `tests/test_wrap.py` | T1 | `wrap_body`, `body_width` and their unit tests |
| `notes/cli.py`, `tests/test_cli.py` | T2 | `show` wraps the body; `show --raw` |

## Parallel safety

- `worktree env` — none needed (the suite needs only python3)

## Shared conventions

- **Tests:** `unittest`. Unit tests for one file: `python3 -m unittest tests.test_<name>`. Full suite: `bash tests/run-all.sh`, a few seconds.
- **Commits:** conventional style (`feat: …`), one commit per task.

## T1 — `wrap_body`

`notes/wrap.py` defines:

- `DEFAULT_WIDTH = 72`.
- `body_width() -> int`: the value of the `NOTES_WRAP_WIDTH` environment variable when it holds a positive integer, otherwise `DEFAULT_WIDTH`.
- `wrap_body(text: str, width: int | None = None) -> str`: the body split into paragraphs on blank lines, each paragraph wrapped with `textwrap.fill` at `width` (`body_width()` when `None`) with `break_long_words=False` and `break_on_hyphens=False`, the paragraphs joined by one blank line. An empty or whitespace-only body gives `""`.

**Invariants:** pure function of its arguments and the environment; never touches the store.

**Test obligations:** `tests/test_wrap.py`:
- a body of several sentences comes back with no line longer than 72 characters, and joining its words gives back the original words in order;
- a 100-character word stays whole on its own line;
- two paragraphs stay two paragraphs, one blank line between them; a single line break inside a paragraph becomes a space;
- a body shorter than 72 characters comes back unchanged; an empty body gives `""`;
- a body with `\r\n` line endings gives the same result as the same body with `\n`;
- `body_width()` is 72 with `NOTES_WRAP_WIDTH` unset; with `NOTES_WRAP_WIDTH=40` it is 40 and `wrap_body` wraps at 40; `NOTES_WRAP_WIDTH` set to `abc`, `0` or `-5` gives 72.

**Depends on:** nothing
**Touches:** none

## T2 — `show` wraps; `--raw`

In `notes/cli.py`, the `show` subcommand prints the title, a blank line and `wrap_body(note.body)`. A new `--raw` flag on `show` prints the body exactly as stored instead. The note file is not written.

**Test obligations:** `tests/test_cli.py`:
- `show` on a note with a 200-character body prints no body line longer than 72 characters;
- `show --raw` on the same note prints the body byte for byte as stored;
- the note file is unchanged after `show`;
- `show` on a note with an empty body prints the title and a blank line and exits 0;
- the existing `show` tests still pass (a short body prints as before).

**Depends on:** T1 (calls `wrap_body`)
**Touches:** none

## Review Focus

1. A body holding a URL longer than 72 characters: the user expects the URL whole on its own line, still clickable. Owner: T1.
2. A note whose body is empty: the user expects the title and a blank line, no error. Owner: T2.
3. A body with Windows line endings (`\r\n`): the user expects the same paragraphs as with `\n`. Owner: T1.
