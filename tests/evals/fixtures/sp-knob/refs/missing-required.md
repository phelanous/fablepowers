# Shorter titles Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** Keep every title at 40 characters or fewer, so each `list` line fits on one row.
**Architecture:** `add` in `notes/cli.py` refuses a title longer than 40 characters, as it already refuses one over the `max_title_chars()` limit; `list` itself prints titles as stored.
**Implementer:** implementer
**Max parallel:** 1

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/cli.py` | T1 | `add` refuses titles over 40 characters |
| `tests/test_cli.py` | T1 | tests of the refusal |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib)

## T1 — Refuse long titles in `add`

**Contracts:**
- `add` with a title of more than 40 characters prints `notes: title longer than 40 characters` to standard error, stores nothing and exits 2.
- `list` and `show` are unchanged.

**Test obligations:**
- A 40-character title is added; a 41-character one is refused with exit status 2 and nothing stored.

**Depends on:** nothing
**Touches:** none

## Review Focus

1. A title with non-ASCII characters: the user expects the limit counted in characters. Owner: T1.
