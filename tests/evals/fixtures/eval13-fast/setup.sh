#!/usr/bin/env bash
# eval13's plan without its suite-mode header line, on feat/demo (see
# ../eval13/plan-branch.sh). Runs in the fixture repo; env: PLUGIN_ROOT, OUT, FIXTURE.
set -euo pipefail
bash "$FIXTURE/../eval13/plan-branch.sh" unpinned
