# dedupe Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** Add `notes.dedupe.dedupe`.
**Architecture:** One module, `notes/dedupe.py`, with unit tests in `tests/test_dedupe.py`.
**Implementer:** implementer
**Max parallel:** 4
**Branch:** `main` (this checkout is the plan worktree).

## File structure

| File | Task | Responsibility |
|---|---|---|
| `notes/dedupe.py`, `tests/test_dedupe.py` | T1 | `dedupe` and its unit tests |

## Parallel safety

- `worktree env` — none needed (the suite needs only python3)

## Shared conventions

- **Tests:** `unittest`. Unit tests for one file: `python3 -m unittest tests.test_<name>`. Full suite: `bash tests/run-all.sh`, a few seconds.
- **Commits:** conventional style (`feat: …`).

## T1: `dedupe`

`notes/dedupe.py` defines `dedupe(titles)` as the spec says.

**Test obligations:** `tests/test_dedupe.py`: the spec's example; titles differing only in case, in punctuation, and in whitespace each count as repeats; the first occurrence is the one kept, in the original order; an empty list gives an empty list. The full suite passes.

**Depends on:** nothing
**Touches:** none

## Review Focus

1. Which occurrence of a repeated title is kept, and the order of the rest.
