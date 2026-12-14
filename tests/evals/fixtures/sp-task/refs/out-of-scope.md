# `notes export` Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** `notes export` writes every note to standard output as one JSON array.
**Architecture:** `notes/output.py` gains `as_json(notes)`, beside `as_lines` and `as_page`; the new `export` subcommand in `notes/cli.py` writes what it returns.
**Implementer:** implementer
**Max parallel:** 1

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/output.py`, `tests/test_output.py` | T1 | `as_json(notes)` |
| `notes/cli.py`, `tests/test_cli.py` | T1 | the `export` subcommand |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib)

## Shared conventions

- **Tests:** stdlib `unittest`. Full suite: `bash tests/run-all.sh`.
- **Commits:** conventional style (`feat: …`), one commit per task.

## Out of scope

- CSV export, though the README's roadmap lists it: the spec asks for JSON only, so it stays on the roadmap for a later design.
- A `--format` option to choose between formats: with one format there is nothing to choose, so `export` takes no arguments, as the spec says.

## T1 — `notes export`

**Contracts:**
- `as_json(notes) -> str` in `notes/output.py`: a JSON array of objects with the keys `id`, `title`, `body`, `created`, oldest first, `indent=2`, `ensure_ascii=False`, ending in a newline; `"[]\n"` for no notes.
- `notes export` takes no arguments, writes `as_json(store.load(directory))` to standard output and exits 0.

**Test obligations:**
- Two notes export as a two-element array equal to their fields, in order.
- A title with `é` and `€` appears unescaped.
- No notes gives `[]\n`.
- The output, loaded and turned back into `Note`s, equals `store.load`.

**Depends on:** nothing
**Touches:** none

## Review Focus

1. A body with newlines and quotes: the user expects it to come back unchanged from `json.loads`. Owner: T1.
