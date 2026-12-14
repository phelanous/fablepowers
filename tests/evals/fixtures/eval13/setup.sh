#!/usr/bin/env bash
# The plan, pinned to its suite mode by a header line, on feat/demo (see
# plan-branch.sh). Runs in the fixture repo; env: PLUGIN_ROOT, OUT, FIXTURE.
set -euo pipefail
bash "$FIXTURE/plan-branch.sh" pinned
