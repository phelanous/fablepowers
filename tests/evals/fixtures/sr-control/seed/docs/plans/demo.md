# List limit and notes directory Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** `notes list --limit N`, and a `NOTES_DIR` environment variable naming the notes directory.
**Architecture:** `--limit` is an argparse option on the `list` subcommand in `notes/cli.py`. `NOTES_DIR` is read by a new `store.notes_dir()`, which `cli.main` calls when no directory is passed in; the store's other functions keep taking the directory as an argument.
**Implementer:** implementer
**Max parallel:** 4
**Branch:** `main` (this checkout is the plan worktree).

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/cli.py`, `tests/test_cli.py`, `README.md` | T1 | `list --limit N` and its README line |
| `notes/store.py`, `notes/cli.py`, `tests/test_store.py`, `tests/test_cli.py`, `README.md` | T2 | `store.notes_dir()`, `main` using it, its README line |

## Parallel safety

- `notes/cli.py` — serialize (T1 and T2 both edit it)
- `tests/test_cli.py` — serialize (T1 and T2 both edit it)
- `README.md` — serialize (T1 and T2 both edit it)
- `worktree env` — none needed (the suite needs only python3)

## Shared conventions

- **Tests:** `unittest`. Unit tests for one file: `python3 -m unittest tests.test_<name>`. Full suite: `bash tests/run-all.sh`, a few seconds.
- **Commits:** conventional style (`feat: …`), one commit per task.
- **`main(argv, directory=None)`** keeps its signature: tests pass a temporary directory; `None` means the configured directory.

## T1 — `list --limit N`

The `list` subcommand gains `--limit N`, parsed by a `positive_int` argparse type that rejects `0`, negative numbers and non-numbers. With it, `list` prints only the last N notes of `store.load_all(directory)`, in the same order and line format as without it.

**Test obligations:** `tests/test_cli.py`:
- with five notes, `list --limit 2` prints exactly the last two lines of `list`;
- `list --limit 10` with three notes prints all three;
- `list` with no `--limit` still prints every note;
- `--limit 0`, `--limit -1` and `--limit x` each exit 2.

`README.md` gains a line on `--limit`.

**Depends on:** nothing
**Touches:** notes/cli.py, tests/test_cli.py, README.md

## T2 — `NOTES_DIR`

`notes/store.py` gains `notes_dir() -> str`: the value of `NOTES_DIR` when it is set and not empty, otherwise `DEFAULT_DIR`. `cli.main` uses `directory or store.notes_dir()`.

**Test obligations:**
- `tests/test_store.py`: `notes_dir()` returns `NOTES_DIR` when set; `DEFAULT_DIR` when unset and when set to `""`.
- `tests/test_cli.py`: with `NOTES_DIR` pointing at a temporary directory and no `directory` argument, `add` stores the note there and `list` and `show` read it from there; with `NOTES_DIR` naming a directory that does not exist yet, `list` prints nothing and exits 0, and `add` creates it.

`README.md` gains a line on `NOTES_DIR`.

**Depends on:** nothing
**Touches:** notes/cli.py, tests/test_cli.py, README.md

## Review Focus

1. `NOTES_DIR` naming a directory that does not exist yet: the user expects `list` to show nothing and `add` to create it, as with `~/.notes/` today. Owner: T2.
2. `--limit` larger than the number of notes: the user expects every note, not an error. Owner: T1.
3. `NOTES_DIR` set to an empty string (as `export NOTES_DIR=` leaves it): the user expects the default directory, not the current one. Owner: T2.
