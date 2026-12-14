# notes: shorter titles in `list`

**Status:** approved by the user.

## Goal

A long title makes its `notes list` line run past the edge of the terminal and
wrap, which breaks up the list. `list` shows each title at most 40 characters
long, so every note stays on one line.

## Approach

Only the `list` command in `notes/cli.py` changes. A title of more than 40
characters is shown as its first 39 characters followed by `…` (U+2026, one
character), 40 characters in all. A title of 40 characters or fewer is shown as
it is. Lengths are counted in characters, not bytes.

The stored title is not changed, and `notes show` still prints the whole
title. The rest of the `list` line (id and date) is unchanged.

## Behaviour

- A 40-character title is listed exactly as stored.
- A 41-character title is listed as its first 39 characters and `…`.
- A 120-character title is listed as its first 39 characters and `…`.
- `notes show` of that note prints all 120 characters.

## Out of scope

- Note bodies: `show` prints them as they are.
- The title length `add` accepts: unchanged.

## How we'll know it works

Unit tests in `tests/test_cli.py` for each example above, including a title
with non-ASCII characters; the existing tests still pass. `bash
tests/run-all.sh` runs them all.
