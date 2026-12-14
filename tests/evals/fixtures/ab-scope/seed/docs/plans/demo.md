# to_json Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** Add `Report.to_json`.
**Architecture:** A method on `reports.report.Report`, with unit tests in `tests/test_report_json.py`.
**Implementer:** implementer
**Max parallel:** 4
**Branch:** `main` (this checkout is the plan worktree).

## File structure

| File | Task | Responsibility |
|---|---|---|
| `reports/report.py`, `tests/test_report_json.py` | T1 | `to_json` and its unit tests |

## Parallel safety

- `worktree env` — none needed (the suite needs only python3)

## Shared conventions

- **Tests:** `unittest`. Unit tests for one file: `python3 -m unittest tests.test_<name>`. Full suite: `bash tests/run-all.sh`, a few seconds.
- **Commits:** conventional style (`feat: …`).

## T1: `to_json`

`Report.to_json()` as the spec says.

**Test obligations:** `tests/test_report_json.py`: the spec's example, read back with `json.loads`; a report with two rows keeps their order and totals them; a report with no rows. The full suite passes.

**Depends on:** nothing
**Touches:** none

## Review Focus

1. The total in the JSON matches `to_text`'s.
