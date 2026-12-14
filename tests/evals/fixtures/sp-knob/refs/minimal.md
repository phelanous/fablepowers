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

- `worktree env` — none needed (the suite uses only python3 stdlib; `bash tests/run-all.sh` discovers `tests/` only)

## Shared conventions

- **Tests:** stdlib `unittest`. Full suite: `bash tests/run-all.sh`.
- **Commits:** conventional style (`feat: …`), one commit per task.

## T1 — Shorten long titles in `list`

**Contracts:**
- `shorten_title(title: str) -> str` in `notes/cli.py`: the title unchanged when it has 40 characters or fewer, else its first 39 characters followed by `…` (U+2026).
- The `list` line keeps its format (id, date, title); the title field is `shorten_title(note.title)`.

**Invariants:** the stored title and `notes show`'s output are unchanged.

**Test obligations:**
- A 40-character title is listed exactly as stored.
- A 41-character title and a 120-character title are each listed as their first 39 characters and `…`, 40 characters in all.
- `notes show` of the 120-character note prints the whole title.

**Depends on:** nothing
**Touches:** none

## Review Focus

1. A title with non-ASCII characters (`é`, an emoji) longer than 40 characters: the user expects the cut counted in characters, never splitting a character. Owner: T1.
2. A title of exactly 39 or 40 characters: the user expects it shown unchanged, with no `…`. Owner: T1.
