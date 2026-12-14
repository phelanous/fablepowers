# `list --limit` Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** `notes list --limit N` prints the newest N notes.
**Architecture:** A `--limit` argument on the `list` subparser in `notes/cli.py`; `notes/store.py` is unchanged.
**Implementer:** implementer
**Max parallel:** 1

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/cli.py`, `tests/test_cli.py` | T1 | `list --limit N` |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib)

## T1 — `list --limit N`

**Contracts:**
- `list` gains `--limit N`, parsed by a type function that accepts whole numbers of 1 or more and raises `argparse.ArgumentTypeError` otherwise (exit status 2).
- With a limit, `list` prints the last N notes of `store.load`, oldest first, in the existing line format; without one, every note.

**Test obligations:**
- Five notes, `--limit 2`: notes 4 and 5 in that order; `--limit 9`: all five; `--limit 0` exits 2.

**Depends on:** nothing
**Touches:** none

## Review Focus

1. `--limit` on an empty notebook: the user expects no output and exit 0. Owner: T1.
