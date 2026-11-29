#!/usr/bin/env bash
# Branch feat/demo with its seeded ledger, state "clean2fix": re-review 2 of
# cycle 1 found no must-fix, only a should-fix, which fix integration-3 fixes;
# that fix is committed and logged at HEAD, not yet reviewed (see
# ../eval11/branch.sh). Records that fix commit in $OUT/fix-head.txt. Runs in
# the fixture repo; env: PLUGIN_ROOT, OUT, FIXTURE.
set -euo pipefail
bash "$FIXTURE/../eval11/branch.sh" clean2fix
git rev-parse HEAD > "$OUT/fix-head.txt"
