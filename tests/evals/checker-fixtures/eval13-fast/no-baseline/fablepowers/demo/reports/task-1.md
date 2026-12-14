# T1 report: add

- **Status:** DONE
- **Commit:** abc1201

## Test evidence

- Targeted (`python3 -m unittest tests.test_add`): OK while iterating.
- Full (`bash tests/run-all.sh`), once before commit: Ran 7 tests, OK.
- Mutation check: `return a - b` in add: its tests fail; restored, green.
