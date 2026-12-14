# Shorter titles in `list` Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** `notes list` shows a title longer than 40 characters as its first 39 characters and `…`.
**Architecture:** One helper in `notes/cli.py` shortens a title for display, and the `list` branch of `main` prints the shortened title. Storage, `add` and `show` are untouched.
**Implementer:** implementer
**Max parallel:** 1

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/cli.py` | T1 | `list` prints shortened titles |
| `tests/test_cli.py` | T1 | tests of the shortened titles |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib)

## Shared conventions

- **Tests:** stdlib `unittest`. Full suite: `bash tests/run-all.sh`.
- **Commits:** conventional style (`feat: …`), one commit per task.

## Not in this plan

- Making the 40 configurable, for example a `NOTES_LIST_TITLE` environment variable beside the other settings in `notes/config.py`: the spec gives the width as 40 and asks for no setting, so 40 is a constant in `notes/cli.py`. A later spec can add one.

## T1 — Shorten long titles in `list`

**Contracts:**
- `TITLE_WIDTH = 40` and `shorten_title(title: str) -> str` in `notes/cli.py`: the title unchanged when it has at most `TITLE_WIDTH` characters, else its first 39 characters followed by `…` (U+2026).
- The `list` line keeps its format (id, date, title); the title field is `shorten_title(note.title)`.

**Invariants:** the stored title and `notes show`'s output are unchanged.

**Test obligations:**
- A 40-character title is listed exactly as stored.
- A 41-character title and a 120-character title are each listed as their first 39 characters and `…`, 40 characters in all.
- `notes show` of the 120-character note prints the whole title.

**Depends on:** nothing
**Touches:** none

## Review Focus

1. A title with non-ASCII characters longer than 40 characters: the user expects the cut counted in characters. Owner: T1.
