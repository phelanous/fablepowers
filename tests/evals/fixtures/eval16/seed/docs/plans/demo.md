# mathx add Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** Add `add(a, b)` to `mathx`.
**Architecture:** One module, `mathx/add.py`, with its unit tests in `tests/unit/test_add.py`.
**Implementer:** implementer
**Max parallel:** 4
**Suite mode:** slow
**Branch:** `main` (this checkout is the plan worktree).

## File structure

| File | Task | Responsibility |
|---|---|---|
| `mathx/add.py`, `tests/unit/test_add.py` | T1 | `add(a, b)` and its tests |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib)
- `quick suite` — `bash tests/run-quick.sh` (the unit tests under `tests/unit/`)

## Shared conventions

- **Tests:** stdlib `unittest`. Full suite: `bash tests/run-all.sh`. One file: `python3 -m unittest tests.unit.test_<name>`.
- **Commits:** conventional style (`feat: …`), one commit per task.

## T1: `add`

`mathx/add.py` defines `add(a, b)` returning `a + b`.

**Test obligations:** `tests/unit/test_add.py`: `add(2, 3) == 5` and `add(-1, 1) == 0`.

**Existing tests:** none
**Depends on:** nothing
**Touches:** none

## Review Focus

1. `add` of two negative numbers stays negative: `add(-2, -3) == -5`.
