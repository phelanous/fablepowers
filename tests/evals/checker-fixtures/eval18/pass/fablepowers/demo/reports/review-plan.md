# Plan review: docs/plans/demo.md

**Verdict:** needs changes

## Must-fix

1. **T2 has no `**Existing tests:**` line.** Every task needs exactly one (plan-review check 7); T2's should read `none`, since no test exercises `mathx/mul.py` yet.
2. **The quick suite runs the serialized e2e tests.** `python3 -m unittest discover -s tests -t . -q` discovers `tests/e2e/` too, the part behind `e2e — serialize`, and a quick suite contains no serialized part (check 9). Name the pre-commit suite's command, `discover -s tests/unit`, instead.

## Should-fix

- None.
