# Exporting notes as JSON

**Status:** approved by the user.

## Goal

Get every note out of the notebook in one machine-readable document, for a
backup or for another tool to read, without copying files out of `~/.notes/`
by hand.

## Approach

A new `notes export` subcommand that writes the notes to stdout as JSON. The
conversion from notes to JSON lives in its own module, `notes/export.py`, so
it is tested apart from the command line.

## Behaviour

1. `notes export` writes one JSON array to stdout, one object per note,
   oldest first (the order of `notes list`), and exits 0.
2. Each object has exactly four keys: `number` (an integer), `title`, `body`,
   and `created`, the creation time in UTC as ISO 8601 with a `Z` suffix and
   whole seconds, for example `"2026-12-01T09:30:00Z"`.
3. By default the array is written on one line. `notes export --pretty`
   indents it by two spaces, for reading it by eye.
4. Text is written as UTF-8; a title or body in any language comes back
   exactly as stored when the output is read with `json.loads`.
5. With no notes (or no notes directory yet) the output is `[]`.

## Not doing

- Importing notes.
- Exporting a single note.

## How we'll know it works

Unit tests for the conversion in `tests/test_export.py`, and tests of the
subcommand in `tests/test_cli.py`, run by `bash tests/run-all.sh`.
