# mathx: add, mul and calc

**Status:** approved by the user.

## What

1. `mathx.add.add(a, b)` returns `a + b`.
2. `mathx.mul.mul(a, b)` returns `a * b`.
3. The `calc` command (`python3 -m mathx.calc <op> <a> <b>`) gains the ops `add` and `mul`, which print `add(a, b)` and `mul(a, b)`: `python3 -m mathx.calc add 2 3` prints `5`.

## How we'll know it works

Unit tests under `tests/unit/` for `add` and `mul`, and e2e tests under `tests/e2e/` for the command, all run by `bash tests/run-all.sh`.
