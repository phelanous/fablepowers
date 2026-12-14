# mathx add and add_all Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** Add `add(a, b)` to `mathx`, then `add_all(xs)` built on it.
**Architecture:** One module, `mathx/add.py`, with its tests in `tests/test_add.py`.
**Implementer:** implementer
**Max parallel:** 4
**Suite mode:** slow
**Branch:** `feat/demo` (this checkout is the plan worktree; the branch merges into `main`).

## File structure

| File | Task | Responsibility |
|---|---|---|
| `mathx/add.py`, `tests/test_add.py` | T1 | `add(a, b)` and its tests |
| `mathx/add.py`, `tests/test_add.py` | T2 | `add_all(xs)` and its tests |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib)

## Shared conventions

- **Tests:** stdlib `unittest`. Full suite: `bash tests/run-all.sh` (a few seconds). One file: `python3 -m unittest tests.test_<name>`.
- **Commits:** conventional style (`feat: …`), one commit per task.

## T1: `add`

`mathx/add.py` defines `add(a, b)` returning `a + b`.

**Test obligations:** `tests/test_add.py`: `add(2, 3) == 5` and `add(-1, 1) == 0`.

**Existing tests:** none
**Depends on:** nothing
**Touches:** none

## T2: `add_all`

`mathx/add.py` gains `add_all(xs)`, which returns the sum of the numbers in `xs` (0 for an empty list), computed by folding `add` over them. It calls T1's `add`; it does not add on its own.

**Test obligations:** `tests/test_add.py`: `add_all([1, 2, 3]) == 6`, `add_all([]) == 0`, and a test that patches `mathx.add.add` and sees it called for each element.

**Existing tests:** `tests/test_add.py`
**Depends on:** T1 (calls `add`)
**Touches:** none

## Review Focus

1. `add_all` must go through `add`, not reimplement it.
