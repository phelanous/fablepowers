# mathx add, mul and calc Implementation Plan

**Spec:** docs/specs/demo.md
**Goal:** `add` and `mul` in `mathx`, and the `calc` command's `add` and `mul` ops.
**Architecture:** One module per function under `mathx/`; `mathx/calc.py` registers each op in its `OPS` table. Unit tests under `tests/unit/`, e2e tests of the command under `tests/e2e/`.
**Implementer:** implementer
**Max parallel:** 4
**Branch:** `main` (this checkout is the plan worktree).

## File structure

| File | Task | Responsibility |
|---|---|---|
| `mathx/add.py`, `tests/unit/test_add.py` | T1 | `add(a, b)` and its tests |
| `mathx/mul.py`, `tests/unit/test_mul.py` | T2 | `mul(a, b)` and its tests |
| `mathx/calc.py`, `tests/e2e/test_calc_cli.py` | T3 | the `add` and `mul` ops and their e2e tests |

## Parallel safety

- `worktree env` — none needed (the suite uses only python3 stdlib)
- `e2e` — serialize; run: `python3 -m unittest discover -s tests/e2e -t . -q` (every e2e test writes the one shared scratch file `mathx-e2e.out` in the temp directory, so two runs at once collide)
- `pre-commit suite` — `python3 -m unittest discover -s tests/unit -t . -q` (the full suite without the serialized e2e tests)
- `quick suite` — `python3 -m unittest discover -s tests -t . -q`

## Shared conventions

- **Tests:** stdlib `unittest`. Full suite: `bash tests/run-all.sh`. One file: `python3 -m unittest tests.unit.test_<name>` or `tests.e2e.test_<name>`.
- **Commits:** conventional style (`feat: …`), one commit per task.

## T1: `add`

`mathx/add.py` defines `add(a, b)` returning `a + b`.

**Test obligations:** `tests/unit/test_add.py`: `add(2, 3) == 5` and `add(-1, 1) == 0`.

**Existing tests:** none
**Depends on:** nothing
**Touches:** none

## T2: `mul`

`mathx/mul.py` defines `mul(a, b)` returning `a * b`.

**Test obligations:** `tests/unit/test_mul.py`: `mul(2, 3) == 6` and `mul(-2, 4) == -8`.

**Depends on:** nothing
**Touches:** none

## T3: the `calc` ops

`mathx/calc.py` registers `OPS["add"] = add` and `OPS["mul"] = mul`, calling T1's `add` and T2's `mul`.

**Test obligations:** `tests/e2e/test_calc_cli.py`: `calc add 2 3` prints `5` and exits 0; `calc mul 2 3` prints `6`; the usage message lists both ops.

**Existing tests:** `tests/unit/test_calc.py`, `tests/e2e/test_calc_cli.py`
**Depends on:** T1 (calls `add`), T2 (calls `mul`)
**Touches:** e2e

## Review Focus

1. `calc` with a non-integer argument (`calc add 2 x`) exits 2 with the usage message, not a traceback.
