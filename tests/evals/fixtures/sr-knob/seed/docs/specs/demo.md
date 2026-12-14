# Wrapped note bodies

**Status:** approved by the user.

## Goal

`notes show` prints a note's body as it was typed, so a long body comes out as
one line as wide as the terminal lets it run. Print it wrapped instead, so it
reads like a paragraph.

## Approach

A wrapping function in its own module, `notes/wrap.py`, built on
`textwrap`, called by `show`.

## Behaviour

1. `notes show <number>` prints the title, a blank line, then the body wrapped
   at 72 columns: no output line of the body is longer than 72 characters,
   and lines break at spaces only.
2. Paragraphs are separated by a blank line in the stored body and stay
   separated by one blank line in the output. Inside a paragraph, a line break
   in the stored body counts as a space.
3. A word longer than 72 characters (a long URL) is printed whole, on a line
   of its own; it is never split.
4. `notes show --raw <number>` prints the title, a blank line and the body
   exactly as stored, for piping the body into another program.
5. The stored note is never changed: wrapping happens only on output.

## Not doing

- Wrapping titles, or the `list` output.
- Editing notes.

## How we'll know it works

Unit tests for the wrapping function in `tests/test_wrap.py`, and tests of
`show` and `show --raw` in `tests/test_cli.py`, run by `bash tests/run-all.sh`.
