# ISO dates Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** Entry dates become `YYYY-MM-DD`; their readers keep their behavior.
**Architecture:** `diary/stamp.py` writes the date; `diary/sorting.py`, `diary/summary.py` and `diary/display.py` read it.
**Implementer:** implementer
**Max parallel:** 4
**Branch:** `main` (this checkout is the plan worktree).

## File structure

| File | Task | Responsibility |
|---|---|---|
| `diary/stamp.py`, `tests/test_stamp.py` | T1 | the date text |
| `diary/sorting.py`, `tests/test_sorting.py` | T1 | `by_date` on the new text |
| `diary/summary.py`, `tests/test_summary.py` | T1 | `years` on the new text |
| `diary/display.py`, `tests/test_display.py` | T1 | `heading` on the new text |

## Parallel safety

- `worktree env` — none needed (the suite needs only python3)

## Shared conventions

- **Tests:** `unittest`. Unit tests for one file: `python3 -m unittest tests.test_<name>`. Full suite: `bash tests/run-all.sh`, a few seconds.
- **Commits:** conventional style (`feat: …`).

## T1: ISO dates

`stamp` returns `YYYY-MM-DD`, and `by_date`, `years` and `heading` behave as the spec says on that text.

**Test obligations:** `tests/test_stamp.py`: the spec's example. `tests/test_sorting.py`, `tests/test_summary.py`, `tests/test_display.py`: each function on dates in the new text, with dates spanning a year boundary for `by_date` and `years`, and the spec's heading example. The full suite passes.

**Depends on:** nothing
**Touches:** none

## Review Focus

1. Every reader of the date text works on the new text.
