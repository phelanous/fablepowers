# Notes export Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** A `notes export` subcommand that writes every note to stdout as JSON or CSV.
**Architecture:** The conversion from `Note` objects to output text lives in `notes/export.py`, one function per output format over a shared per-note record; the `export` subcommand in `notes/cli.py` loads the notes and prints the result.
**Implementer:** implementer
**Max parallel:** 4
**Branch:** `main` (this checkout is the plan worktree).

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/export.py`, `tests/test_export.py` | T1 | `note_record`, `to_json` and their unit tests |
| `notes/cli.py`, `tests/test_cli.py` | T2 | the `export` subcommand and `--pretty` |
| `notes/export.py`, `notes/cli.py`, `tests/test_export.py`, `tests/test_cli.py` | T3 | `to_csv` and `export --format` |

## Parallel safety

- `worktree env` — none needed (the suite needs only python3)

T1, T2 and T3 share files but run one after another (T2 depends on T1, T3 on T2), so no file needs a serialize line.

## Shared conventions

- **Tests:** `unittest`. Unit tests for one file: `python3 -m unittest tests.test_<name>`. Full suite: `bash tests/run-all.sh`, a few seconds.
- **Commits:** conventional style (`feat: …`), one commit per task.

## T1 — `note_record` and `to_json`

`notes/export.py` defines:

- `note_record(note: Note) -> dict`: exactly the keys `number`, `title`, `body`, `created`, with `created` formatted as UTC ISO 8601 with whole seconds and a `Z` suffix (`"2026-12-01T09:30:00Z"`).
- `to_json(notes: list[Note], pretty: bool = False) -> str`: a JSON array of `note_record`s in the given order; `ensure_ascii=False`; one line by default, `indent=2` when `pretty`.

**Test obligations:** `tests/test_export.py`:
- a note created at `1764581400.0` gives `created == "2025-12-01T09:30:00Z"`, and a fractional time is cut to whole seconds, with the `TZ` environment variable set to `Asia/Tokyo` as well as to `UTC`;
- `json.loads(to_json(notes))` gives one record per note, in order, each with exactly the four keys;
- a title and body with quotes, a newline and non-ASCII text (`"Café «noir»"`) come back exactly;
- `to_json([])` is `"[]"`; the default output holds no newline; `pretty=True` output is indented by two spaces and loads to the same value.

**Depends on:** nothing
**Touches:** none

## T2 — `notes export`

`notes/cli.py` gains an `export` subcommand with a `--pretty` flag: it loads every note with `store.load_all` and prints `to_json(notes, pretty=…)`; exit 0.

**Test obligations:** `tests/test_cli.py`:
- with two notes added, `export` prints JSON that loads to two records in `list` order, and exits 0;
- `export --pretty` prints indented JSON that loads to the same value;
- with no notes directory, `export` prints `[]`.

**Depends on:** T1 (calls `to_json`)
**Touches:** none

## T3 — CSV export

`notes/export.py` gains `to_csv(notes: list[Note]) -> str`: a header row `number,title,body,created`, then one row per `note_record`, written with `csv.DictWriter` (so commas, quotes and line breaks in a field are quoted). The `export` subcommand gains `--format {json,csv}`, default `json`; with `csv` it prints `to_csv(notes)`. `--pretty` has no effect on CSV.

**Test obligations:**
- `tests/test_export.py`: `to_csv` of two notes has the header and two rows in order; a body holding a comma, a double quote and a line break reads back unchanged through `csv.DictReader`; `to_csv([])` is the header row alone.
- `tests/test_cli.py`: `export --format csv` prints the CSV; `export --format json` prints the same as `export`; `export --format xml` exits 2 with argparse's usage error.

**Depends on:** T2 (extends the `export` subcommand)
**Touches:** none

## Review Focus

1. A body holding non-ASCII text, quotes and line breaks: the user expects to read it back byte for byte from the export. Owner: T1.
2. A notes directory that does not exist yet: the user expects `[]` and exit 0, not an error. Owner: T2.
3. Notes created in a timezone other than UTC: the user expects `created` in UTC whatever the machine's timezone. Owner: T1.
