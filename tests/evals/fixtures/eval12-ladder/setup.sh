#!/usr/bin/env bash
# Branch feat/demo with its seeded ledger, state "ladder": cycle 1 past
# re-review 2 through review escalation-1 (1 must-fix), fix integration-4 and
# review escalation-2 (1 must-fix) at HEAD, with nothing after it (see
# ../eval11/branch.sh). Runs in the fixture repo; env: PLUGIN_ROOT, OUT, FIXTURE.
set -euo pipefail
bash "$FIXTURE/../eval11/branch.sh" ladder
