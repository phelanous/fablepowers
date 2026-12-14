#!/usr/bin/env bash
# Plan-review A/B eval: score the run (tests/evals/lib/abscope.py saves the
# reviewed documents and writes $OUT/metrics.json, or no metrics when the run
# has no arm label). Env: PLUGIN_ROOT, OUT, FIXTURE; the working directory is
# the fixture repo.
set -euo pipefail
"${FABLEPOWERS_PYTHON:-python3}" -I "$PLUGIN_ROOT/tests/evals/lib/abscope.py" score \
  --repo "$PWD" --out "$OUT" --fixture "$FIXTURE"
