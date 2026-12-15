#!/usr/bin/env bash
# The real-project replay (manual; `run` and `probe` bill your Claude Code
# login, each session capped by --run-cap, at most $15, each stage by --cap).
#
# Usage: bash tests/evals/run-replay.sh admit <case-dir> [--skip-judge] [--held-out-only] [--cap USD]
#        bash tests/evals/run-replay.sh run <results-dir> --stage review|fix --cases <dir>
#          --runs N --cap USD [--run-cap USD] [--slots K] [--max-runs N]
#          [--drop <case id>]... [--base <ref>] [--session-model <model id>]
#          [--dry-run] [--keep-copies] [--no-wrap]
#        bash tests/evals/run-replay.sh probe <results-dir> --cases <dir> --cap USD
#          [--base <ref>] [--session-model <model id>] [--no-wrap]
#        bash tests/evals/run-replay.sh score <attempt-dir>
#        bash tests/evals/run-replay.sh rule <attempt-dir> --source-change owner|session --note <text>
#        bash tests/evals/run-replay.sh report <results-dir>
#        bash tests/evals/run-replay.sh privacy-check --denylist <file> --base <ref> [--also <file>]...
#
# Cases, results and copies live outside every git work tree (the roots are
# REPLAY_PRIVATE_ROOT, REPLAY_COPIES_ROOT and REPLAY_AUDIT_NOTES, by default
# under ~/.local/state). The first start of `run` records its settings in
# <results-dir>/experiment.json; the same command resumes, and a resume giving
# another value is refused. --dry-run lists the settings, the runs owed and
# how many fit under the cap, and writes nothing. The arguments pass through
# to the driver unchanged; everything else is in tests/evals/lib/replay.py.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Interpreter search mirrors run-ab.sh.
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
  echo "run-replay: python3 >= 3.8 not found" >&2
  exit 2
fi

exec "$PY" -I "$SCRIPT_DIR/lib/replay.py" "$@"
