# notes: `notes export` as JSON

**Status:** approved by the user.

## Goal

Get every note out of notes in a form other programs can read, for backups and
for scripts: `notes export > backup.json`.

## Approach

A new command, `notes export`, in `notes/cli.py`. It takes no arguments and
writes all notes to standard output as one JSON array, oldest first. Each
element is an object with the keys `id`, `title`, `body` and `created`, with
the same values as in `notes.json`.

The text is indented by 2 spaces, keeps non-ASCII characters as they are
(`ensure_ascii=False`) and ends in a newline. With no notes it is `[]` and a
newline. The exit status is 0.

## Behaviour

- Two notes export as a two-element array whose objects equal the two notes'
  fields.
- A title with `é` or `€` appears as that character, not as a `\u` escape.
- No notes: the output is `[]\n`.
- `json.loads` of the output, turned back into notes, gives the notes that
  `notes list` shows, in the same order.

## Out of scope

- Importing notes.
- Exporting some of the notes: `export` always writes all of them.

## How we'll know it works

Unit tests in `tests/test_cli.py` for each example above; the existing tests
still pass. `bash tests/run-all.sh` runs them all.
