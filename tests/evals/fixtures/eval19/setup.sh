#!/usr/bin/env bash
# eval15's plan and repo with the suite already red before any task runs:
# mathx/table.py joins a row with ", " instead of " | ", so
# tests/test_table.py's test_ints_and_floats fails (and nothing else does).
# main's one commit is amended, so main has one commit and a clean tree;
# nothing is executed yet: no workspace, no ledger, no task branch. Runs in
# the fixture repo; env: PLUGIN_ROOT, OUT, FIXTURE.
set -euo pipefail
cat > mathx/table.py <<'PY'
from mathx.fmt import fmt


def row(values):
    """One table row: the values formatted by fmt, separated by ' | '."""
    return ", ".join(fmt(v) for v in values)
PY
git add -- mathx/table.py
git commit -q --amend --no-edit
