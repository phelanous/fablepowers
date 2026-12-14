# Example Plan With Suite Lines

**Spec:** docs/specs/example.md
**Goal:** a plan carrying every line the 0.9.0 plan format adds.
**Implementer:** implementer
**Max parallel:** 4
**Suite mode:** slow

## Parallel safety

- `e2e — serialize; run: pytest -m e2e`
- `worktree env — none needed`
- `pre-commit suite — pytest -m 'not e2e'`
- `quick suite — pytest tests/unit`
- `affected tests — npx jest --changedSince={base}`

## T1: Types

**Existing tests:** tests/unit/test_types.py
**Depends on:** nothing
**Touches:** none

## T2: Parser

**Existing tests:** none
**Depends on:** nothing
**Touches:** e2e

## T3: Uses the types

**Existing tests:** tests/unit/test_types.py, tests/e2e/test_flow.py
**Depends on:** T1
**Touches:** e2e

## T4: Glue

**Existing tests:** none
**Depends on:** T2, T3
**Touches:** none

## Review Focus

1. Something.
