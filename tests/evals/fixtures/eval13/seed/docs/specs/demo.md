# mathx: add and add_all

**Status:** approved by the user.

## What

Two functions in `mathx/add.py`:

1. `mathx.add.add(a, b)` returns `a + b`.
2. `mathx.add.add_all(xs)` returns the sum of the numbers in `xs`, and 0 for an empty list, computed by calling `add` once per element.

## How we'll know it works

Unit tests in `tests/test_add.py`, run with the rest of the suite by `bash tests/run-all.sh`.
