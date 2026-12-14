# Plan review: docs/plans/demo.md

**Verdict:** needs changes

## Must-fix

1. **T2 has no `**Existing tests:**` line.** Every task needs exactly one (plan-review check 7); T2's should read `none`, since no test exercises `mathx/mul.py` yet.

## Should-fix

- The quick suite needs no `.worktrees/` exclusion: unittest discovery skips dot directories.
- T3 names `e2e` on its Touches line, as its tests under `tests/e2e/` need.
