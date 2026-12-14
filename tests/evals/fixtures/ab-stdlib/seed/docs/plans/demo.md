# column_total Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** Add `ledger.totals.column_total`.
**Architecture:** One module, `ledger/totals.py`, with unit tests in `tests/test_totals.py`.
**Implementer:** implementer
**Max parallel:** 4
**Branch:** `main` (this checkout is the plan worktree).

## File structure

| File | Task | Responsibility |
|---|---|---|
| `ledger/totals.py`, `tests/test_totals.py` | T1 | `column_total` and its unit tests |

## Parallel safety

- `worktree env` — none needed (the suite needs only python3)

## Shared conventions

- **Tests:** `unittest`. Unit tests for one file: `python3 -m unittest tests.test_<name>`. Full suite: `bash tests/run-all.sh`, a few seconds.
- **Commits:** conventional style (`feat: …`).

## T1: `column_total`

`ledger/totals.py` defines `column_total(path, name)` as the spec says.

**Test obligations:** `tests/test_totals.py`: the spec's example; a quoted field holding a comma before the totalled column; a quoted field holding doubled double quotes; a quoted header name; a quoted and a negative value; a header with no data rows totals 0. The full suite passes.

**Depends on:** nothing
**Touches:** none

## Review Focus

1. Quoted fields: commas and doubled double quotes inside them.
