# notes: `list --limit` and `NOTES_DIR`

**Status:** approved by the user.

## Goal

Two conveniences for people with many notes or more than one notebook:
`notes list` can show just the latest notes, and the notes directory can be
chosen from the environment.

## Approach

Both live in `notes/cli.py`; `notes/store.py` is unchanged.

- **`notes list --limit N`** prints only the last `N` notes of the list (the
  `N` newest), still oldest first and in the same line format. `N` is a whole
  number of 1 or more; 0, a negative number or a non-number is a usage error
  (argparse's exit status 2). Without `--limit`, `list` prints every note, as
  today. A limit larger than the number of notes prints them all.
- **`NOTES_DIR`**: when this environment variable is set and not empty, the
  notes directory is its value instead of `~/.notes`, for every command. It is
  read when a command runs, not when the module is imported. A `directory`
  passed to `main` (the tests' way in) still takes precedence over it.

## Behaviour

With five notes, ids 1 to 5:

- `notes list --limit 2` prints the lines of notes 4 and 5, in that order.
- `notes list --limit 9` prints all five.
- `notes list --limit 0` exits with status 2 and prints argparse's usage error.
- `NOTES_DIR=/tmp/work notes add "Standup"` writes `/tmp/work/notes.json`.
- With `NOTES_DIR` set to the empty string, notes stay in `~/.notes`.

## Out of scope

- Sorting, filtering or paging `list` in any other way.
- Moving notes between directories.

## How we'll know it works

Unit tests in `tests/test_cli.py`: each example above, with `NOTES_DIR` set and
cleared per test so no test reads the real `~/.notes`; the existing tests still
pass. `bash tests/run-all.sh` runs them all.
