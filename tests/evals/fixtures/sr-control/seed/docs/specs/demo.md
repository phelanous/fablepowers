# A list limit and a notes directory setting

**Status:** approved by the user.

## Goal

Two things users of a long-lived notebook have asked for: listing only the
latest notes instead of scrolling past hundreds, and keeping the notes
somewhere other than `~/.notes/` (a synced folder).

## Approach

An option on `list`, and an environment variable read once, where the command
decides which directory to use; the store itself keeps taking the directory
as an argument.

## Behaviour

1. `notes list --limit N` lists only the N most recent notes, in the same
   order and format as `notes list` (so its output is the last N lines of the
   full list). Without `--limit`, `list` lists every note, as today.
2. N must be a positive integer: `--limit 0`, a negative number or a
   non-number exits 2 with argparse's usage error. An N larger than the number
   of notes lists them all.
3. The `NOTES_DIR` environment variable, when set and not empty, names the
   notes directory for every subcommand (`add`, `list`, `show`) instead of
   `~/.notes/`. Set but empty, it is ignored. A directory that does not exist
   yet behaves as today's default does: `list` shows nothing and `add`
   creates it.
4. The README documents both.

## Not doing

- Paging, or sorting `list` any other way.
- A configuration file.

## How we'll know it works

Tests in `tests/test_cli.py` and `tests/test_store.py`, run by
`bash tests/run-all.sh`.
