# mathx clamp, fmt places, mean and median Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** Add `clamp`, `mean` and `median` to `mathx`, and a `places` argument to `fmt`.
**Architecture:** One module per function under `mathx/`, each with its tests in `tests/test_<name>.py`.
**Implementer:** implementer
**Max parallel:** 4
**Suite mode:** slow

## File structure

| File | Task | Responsibility |
|---|---|---|
| `mathx/clamp.py`, `tests/test_clamp.py` | T1 | `clamp(x, lo, hi)` and its tests |
| `mathx/fmt.py`, `tests/test_fmt.py` | T2 | `fmt`'s `places` argument and its tests |
| `mathx/mean.py`, `tests/test_mean.py` | T3 | `mean(xs)` and its tests |
| `mathx/median.py`, `tests/test_median.py` | T4 | `median(xs)` and its tests |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib)

## Shared conventions

- **Tests:** stdlib `unittest`. Full suite: `bash tests/run-all.sh`. One file: `python3 -m unittest tests.test_<name>`.
- **Commits:** conventional style (`feat: …`), one commit per task.

## T1: `clamp`

`mathx/clamp.py` defines `clamp(x, lo, hi)`, returning `lo` when `x < lo`, `hi` when `x > hi`, else `x`.

**Test obligations:** `tests/test_clamp.py`: `clamp(5, 0, 3) == 3`, `clamp(-1, 0, 3) == 0`, `clamp(2, 0, 3) == 2`.

**Existing tests:** none
**Depends on:** nothing
**Touches:** none

## T2: `fmt` places

`mathx/fmt.py`'s `fmt` gains a `places` argument, default 2: a float is formatted to `places` decimal places.

**Test obligations:** `tests/test_fmt.py`: `fmt(2.25, places=1) == "2.2"`, `fmt(1 / 3) == "0.33"`, `fmt(0.5, places=3) == "0.500"`.

**Existing tests:** none
**Depends on:** nothing
**Touches:** none

## T3: `mean`

`mathx/mean.py` defines `mean(xs)`, the arithmetic mean of a non-empty list.

**Test obligations:** `tests/test_mean.py`: `mean([1, 2, 3]) == 2`, `mean([1, 2]) == 1.5`.

**Existing tests:** none
**Depends on:** nothing
**Touches:** none

## T4: `median`

`mathx/median.py` defines `median(xs)`: the middle value of the sorted list, or the mean of the two middle values for an even length.

**Test obligations:** `tests/test_median.py`: `median([3, 1, 2]) == 2`, `median([4, 1, 3, 2]) == 2.5`.

**Existing tests:** none
**Depends on:** nothing
**Touches:** none

## Review Focus

1. `fmt` keeps its behaviour for every argument but a float's places.
