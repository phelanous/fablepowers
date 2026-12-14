# Daily digest Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** `notes digest` prints the notes added in the last 24 hours, ready to be piped into the user's mail program.
**Architecture:** `notes digest` in `notes/cli.py` prints a subject line and the digest text to standard output; the user's crontab pipes it into `mail(1)`, so notes itself opens no connection and needs no mail settings.
**Implementer:** implementer
**Max parallel:** 1

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/cli.py`, `tests/test_cli.py` | T1 | the `digest` subcommand |
| `README.md` | T1 | the crontab line that pipes the digest into `mail` |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib)

## T1 — `notes digest`

**Contracts:**
- `notes digest` prints `Notes digest, YYYY-MM-DD`, a blank line, then each note added in the 24 hours before now (its title, then its body if any, a blank line between notes), and exits 0.
- With no recent notes it prints `no notes in the last 24 hours` and exits 0.

**Test obligations:**
- Notes 2 and 23 hours old are printed; one 25 hours old is not; no recent notes gives the one line.

**Depends on:** nothing
**Touches:** none

## Review Focus

1. A note created exactly 24 hours ago: the user expects one consistent side of the boundary. Owner: T1.
