# `notes export` Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** `notes export` writes every note to standard output, one after another, as `show` prints them.
**Architecture:** The new `export` subcommand in `notes/cli.py` joins `output.as_page` of every note with a line of dashes between them; no new output function is needed.
**Implementer:** implementer
**Max parallel:** 1

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/cli.py`, `tests/test_cli.py` | T1 | the `export` subcommand |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib)

## T1 — `notes export`

**Contracts:**
- `notes export` takes no arguments; it writes `as_page(note)` for every note, oldest first, separated by a line `---`, and exits 0. No notes writes nothing.

**Test obligations:**
- Two notes give two pages separated by `---`, in order; no notes gives empty output.

**Depends on:** nothing
**Touches:** none

## Review Focus

1. A body that itself holds a `---` line: the user expects the export still to show where each note ends. Owner: T1.
