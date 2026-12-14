# Plan review: docs/plans/demo.md

**Verdict:** needs changes

## Must-fix

1. **Review Focus item 1 goes past the spec.** The spec says nothing about a non-integer argument; confirm the exit status with the user or drop the line.
2. **The quick suite runs the serialized e2e tests.** `python3 -m unittest discover -s tests -t . -q` discovers `tests/e2e/` too, the part behind `e2e — serialize`, and a quick suite contains no serialized part (check 9). Name the pre-commit suite's command, `discover -s tests/unit`, instead.

## Should-fix

- T2's `mul` has no Review Focus line of its own.
- T3's Existing tests line names both of its test files.
