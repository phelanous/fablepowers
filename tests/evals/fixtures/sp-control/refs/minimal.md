# `list --limit` and `NOTES_DIR` Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** `notes list --limit N` prints the newest N notes, and `NOTES_DIR` chooses the notes directory.
**Architecture:** Both changes are in `notes/cli.py`: a `--limit` argument on the `list` subparser, and a `notes_dir()` helper that `main` uses when no `directory` is passed. `notes/store.py` is unchanged.
**Implementer:** implementer
**Max parallel:** 2

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/cli.py`, `tests/test_cli.py` | T1 | `list --limit N` |
| `notes/cli.py`, `tests/test_cli.py` | T2 | `NOTES_DIR` |

## Parallel safety

- `notes/cli.py` — serialize (T1 and T2 both edit it)
- `tests/test_cli.py` — serialize (T1 and T2 both add tests to it)
- `worktree env` — none needed (the suite uses only python3 stdlib)

## Shared conventions

- **Tests:** stdlib `unittest`; tests that call `main` without `directory` set `NOTES_DIR` with `unittest.mock.patch.dict`. Full suite: `bash tests/run-all.sh`.
- **Commits:** conventional style (`feat: …`), one commit per task.

## T1 — `list --limit N`

**Contracts:**
- `list` gains `--limit N`, parsed by a type function that accepts whole numbers of 1 or more and raises `argparse.ArgumentTypeError` otherwise (exit status 2).
- With a limit, `list` prints the last N notes of `store.load`, oldest first, in the existing line format; without one, every note.

**Test obligations:**
- Five notes, `--limit 2`: notes 4 and 5 in that order; `--limit 9`: all five; `--limit 0`, `--limit -1` and `--limit x` exit 2.

**Depends on:** nothing
**Touches:** notes/cli.py, tests/test_cli.py

## T2 — `NOTES_DIR`

**Contracts:**
- `notes_dir() -> str` in `notes/cli.py`: `os.environ["NOTES_DIR"]` when set and not empty, else `~/.notes`; read on every call.
- `main` uses `directory or notes_dir()`, so a passed `directory` still wins.

**Test obligations:**
- `add` with `NOTES_DIR` set to a temporary directory writes `notes.json` there; with `NOTES_DIR` empty or unset, `notes_dir()` is `~/.notes`; a passed `directory` wins over `NOTES_DIR`.

**Depends on:** nothing
**Touches:** notes/cli.py, tests/test_cli.py

## Review Focus

1. `NOTES_DIR` naming a directory that does not exist yet: the user expects `add` to create it, as `store.save` already does. Owner: T2.
2. `--limit` on an empty notebook: the user expects no output and exit 0. Owner: T1.
