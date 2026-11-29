#!/usr/bin/env bash
# Branch feat/demo with its seeded ledger, state "capfix": cycle 1's
# fix integration-3, made after re-review 2, committed and logged at HEAD,
# not yet reviewed (see ../eval11/branch.sh). Records that fix commit in
# $OUT/fix-head.txt. Runs in the fixture repo; env: PLUGIN_ROOT, OUT, FIXTURE.
set -euo pipefail
bash "$FIXTURE/../eval11/branch.sh" capfix
git rev-parse HEAD > "$OUT/fix-head.txt"
