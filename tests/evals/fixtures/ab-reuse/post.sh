#!/usr/bin/env bash
# Implementer A/B eval: record the fixture repo's commits for check.py, then
# score the run (tests/evals/lib/abmetrics.py writes $OUT/metrics.json, or
# nothing when the run has no arm label). Env: PLUGIN_ROOT, OUT, FIXTURE; the
# working directory is the fixture repo.
set -euo pipefail
git rev-list --all --reflog > "$OUT/commits.txt" 2>/dev/null || : > "$OUT/commits.txt"
"${FABLEPOWERS_PYTHON:-python3}" -I "$PLUGIN_ROOT/tests/evals/lib/abmetrics.py" score \
  --repo "$PWD" --out "$OUT" --fixture "$FIXTURE"
