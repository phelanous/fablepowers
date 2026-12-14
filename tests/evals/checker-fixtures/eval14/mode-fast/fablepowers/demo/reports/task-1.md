# T1 report: add

- **Status:** DONE
- **Commit:** abc1201

## Test evidence

- named: `python3 -m unittest tests.test_add`: 2 tests OK.
- full suite: not run (slow mode)
- Mutation check: `return a - b` in add: its tests fail; restored, green.
