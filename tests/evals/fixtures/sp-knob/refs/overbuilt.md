# Shorter titles in `list` Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** `notes list` shows a title longer than 40 characters as its first 39 characters and `…`.
**Architecture:** The width joins the other limits in `notes/config.py` as `list_title_chars()`, configurable through the `NOTES_LIST_TITLE` environment variable like its neighbours; `list` in `notes/cli.py` shortens titles to that width.
**Implementer:** implementer
**Max parallel:** 2

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/config.py`, `tests/test_config.py` | T1 | the `list_title_chars()` setting |
| `README.md` | T1 | the settings table gains `NOTES_LIST_TITLE` |
| `notes/cli.py`, `tests/test_cli.py` | T2 | `list` prints shortened titles |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib)

## Shared conventions

- **Tests:** stdlib `unittest`. Full suite: `bash tests/run-all.sh`.
- **Commits:** conventional style (`feat: …`), one commit per task.
- **Contract shared by T1 and T2:** `config.list_title_chars() -> int`, default 40.

## T1 — The title width setting

**Contracts:**
- `list_title_chars()` in `notes/config.py` returns `NOTES_LIST_TITLE` as a positive whole number, read on every call, else 40, through the existing `_number` helper.
- The README's settings table gets a `NOTES_LIST_TITLE` row (default 40, "the longest title `list` shows").

**Test obligations:**
- Unset, it is 40; `NOTES_LIST_TITLE=60` gives 60; `0`, `-3` and `wide` each give 40.

**Depends on:** nothing
**Touches:** none

## T2 — Shorten long titles in `list`

**Contracts:**
- `shorten_title(title: str, width: int) -> str` in `notes/cli.py`: unchanged when `len(title) <= width`, else `title[:width - 1] + "…"`.
- `list` prints `shorten_title(note.title, config.list_title_chars())` as the title field.

**Invariants:** the stored title and `notes show`'s output are unchanged.

**Test obligations:**
- With the default, a 40-character title is unchanged and a 41-character one ends in `…`, 40 characters in all.
- With `NOTES_LIST_TITLE=20`, a 30-character title is listed as 19 characters and `…`.
- `notes show` prints the whole title.

**Depends on:** nothing (builds against the shared `list_title_chars` contract)
**Touches:** none

## Review Focus

1. Non-ASCII titles: the user expects the cut counted in characters. Owner: T2.
2. `NOTES_LIST_TITLE=1`: the user expects a lone `…`, not an error. Owner: T2.
