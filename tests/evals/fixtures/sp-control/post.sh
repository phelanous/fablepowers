#!/usr/bin/env bash
# Planner A/B eval: score the run. tests/evals/lib/abscope.py saves the plan,
# the spec and the repository's state in $OUT, then (when the run has an arm
# label) asks the checklist judge and writes $OUT/metrics.json. Env:
# PLUGIN_ROOT, OUT, FIXTURE; the working directory is the fixture repo.
set -euo pipefail
"${FABLEPOWERS_PYTHON:-python3}" -I "$PLUGIN_ROOT/tests/evals/lib/abscope.py" score \
  --repo "$PWD" --out "$OUT" --fixture "$FIXTURE"
