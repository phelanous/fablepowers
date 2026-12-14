#!/usr/bin/env bash
# The implementer A/B experiment (manual; bills your Claude Code login through
# run-eval.sh, each run capped at $2, the whole experiment at $45 of recorded
# cost with $3 of it reserved for the eval 9 guard).
#
# Usage: bash tests/evals/run-ab.sh <results-dir> [--dry-run] [--max-runs N] [--base <ref>]
#
# The results directory must be outside every git work tree: it holds the
# transcripts. The arms (plain exports of the base commit, no git, tests or
# docs) go beside it, in <results-dir>-arms/. The same command resumes an
# interrupted experiment. --dry-run lists the runs owed and how many fit under
# the cost limit, and writes nothing. Everything else is in
# tests/evals/lib/abdriver.py.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Interpreter search mirrors run-eval.sh.
usable() {
  [[ -n "$1" && -f "$1" && -x "$1" ]] \
    && "$1" -I -c 'import sys; sys.exit(sys.version_info < (3, 8))' </dev/null >/dev/null 2>&1
}
if [[ -n "${FABLEPOWERS_PYTHON:-}" ]]; then
  candidates=("$FABLEPOWERS_PYTHON")
else
  candidates=()
  p="$(command -v python3 2>/dev/null)" && candidates+=("$p")
  candidates+=(/usr/bin/python3 /usr/local/bin/python3 /opt/homebrew/bin/python3)
fi
PY=""
for c in "${candidates[@]}"; do
  if usable "$c"; then PY="$c"; break; fi
done
if [[ -z "$PY" ]]; then
  echo "run-ab: python3 >= 3.8 not found" >&2
  exit 2
fi

exec "$PY" -I "$SCRIPT_DIR/lib/abdriver.py" "$@"
