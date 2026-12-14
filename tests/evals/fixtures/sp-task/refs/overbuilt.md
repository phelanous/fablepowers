# `notes export` Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** `notes export` writes every note to standard output, as JSON by default and as CSV on request.
**Architecture:** `notes/output.py` gains a `FORMATS` table mapping a format name to its function, with `as_json` and `as_csv`; `notes export --format NAME` looks the name up there, so a later format is one new function and one table entry. CSV comes from the README's roadmap and costs one function here.
**Implementer:** implementer
**Max parallel:** 2

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/output.py`, `tests/test_output.py` | T1 | `as_json`, `as_csv` and the `FORMATS` table |
| `notes/cli.py`, `tests/test_cli.py` | T2 | `export --format` |
| `README.md` | T2 | `export` documented, roadmap items removed |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib)

## Shared conventions

- **Tests:** stdlib `unittest`. Full suite: `bash tests/run-all.sh`.
- **Commits:** conventional style (`feat: …`), one commit per task.
- **Contract shared by T1 and T2:** `output.FORMATS: dict[str, Callable[[list[Note]], str]]` with the keys `"json"` and `"csv"`.

## T1 — Export formats

**Contracts:**
- `as_json(notes)`: the spec's JSON array, `indent=2`, `ensure_ascii=False`, trailing newline.
- `as_csv(notes)`: a header row `id,title,body,created`, then one row per note, oldest first, written with the `csv` module (so commas, quotes and newlines in bodies are quoted).
- `FORMATS = {"json": as_json, "csv": as_csv}`.

**Test obligations:**
- JSON: two notes, non-ASCII, no notes (`[]\n`).
- CSV: two notes read back with `csv.DictReader` equal their fields; a body with a comma and a newline survives; no notes gives the header row only.

**Depends on:** nothing
**Touches:** none

## T2 — `notes export --format`

**Contracts:**
- `notes export [--format {json,csv}]`, default `json`; writes `FORMATS[format](store.load(directory))` and exits 0. An unknown format is argparse's usage error (choices come from `FORMATS`).
- README: an "Export" section; the two export lines leave the roadmap.

**Test obligations:**
- `notes export` and `notes export --format json` give the same JSON; `--format csv` gives CSV; `--format xml` exits 2.

**Depends on:** nothing (builds against the shared `FORMATS` contract)
**Touches:** none

## Review Focus

1. A body holding commas, quotes and newlines exported as CSV: the user expects a spreadsheet to read it as one cell. Owner: T1.
2. No notes file yet: the user expects `[]` (or the CSV header), not an error. Owner: T2.
